import importlib
import sys
import tempfile
from types import ModuleType
import unittest
from email.message import Message
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.response import addinfourl

ROOT = Path(__file__).resolve().parent
PACKAGE = ModuleType("_quality_router_weekly_tests")
PACKAGE.__path__ = [str(ROOT)]
sys.modules[PACKAGE.__name__] = PACKAGE


def response(stream, status=200, location=None):
    headers = Message()
    if location is not None:
        headers["Location"] = location
    result = addinfourl(stream, headers, "https://openrouter.ai/", status)
    result.msg = "Fixture"
    return result


class Weekly(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = patch("hermes_constants.get_hermes_home", return_value=Path(tmp.name))
        p.start()
        self.addCleanup(p.stop)
        self.marker = Path(tmp.name) / "quality-router.allow-metered"
        self.marker.write_bytes(b"enabled\n")
        self.w = importlib.import_module(PACKAGE.__name__ + ".weekly")
        self.old = "google/gemini-4-neon"
        self.new = "qwen/new"
        self.cat = {self.old: {"rates": [3, 15]}, self.new: {"rates": [0.5, 2]}}
        self.a = {"passed": 4, "ms": 2000, "healthy": True}
        self.b = {"passed": 4, "ms": 2200, "healthy": True}

    def choose(self, prev=None):
        return self.w.decide(
            self.old, {self.old: self.a, self.new: self.b}, self.cat, prev, 110
        )

    def test_main_without_opt_in_stops_before_credentials_or_state(self):
        self.marker.unlink()
        with patch("agent.secret_scope.get_secret") as resolve, \
             patch.object(self.w, "refresh") as refresh:
            with self.assertRaisesRegex(self.w.Stop, "disabled"):
                self.w.main()
            resolve.assert_not_called()
            refresh.assert_not_called()
            self.assertFalse(self.w.directory().exists())

    def test_no_key_means_no_probes(self):
        with patch("agent.secret_scope.get_secret", return_value=None), patch.object(self.w,"refresh") as refresh:
            with self.assertRaises(self.w.Stop):
                self.w.main()
            refresh.assert_not_called()

    def test_probe_post_rechecks_opt_in_after_job_started(self):
        self.marker.unlink()
        with patch.object(self.w, "_read_http") as post:
            with self.assertRaisesRegex(self.w.Stop, "disabled"):
                self.w.post("unused fake key", {})
            post.assert_not_called()

    def test_wait_for_independent_repeat(self):
        keep, pending = self.choose()
        self.assertEqual(keep, self.old)
        self.assertEqual(pending["model"], self.new)
        self.assertEqual(self.choose(pending)[0], self.old)
        pending["week"] = 109
        self.assertEqual(self.choose(pending)[0], self.new)
        pending["week"] = 108
        self.assertEqual(self.choose(pending)[0], self.old)

    def test_no_regression(self):
        for k, v in [("healthy", False), ("passed", 3), ("ms", 4500)]:
            with self.subTest(k=k):
                self.b.update(healthy=True, passed=4, ms=2200)
                self.b[k] = v
                self.assertEqual(self.choose(), (self.old, None))

    def test_margin_and_outage(self):
        self.cat[self.new]["rates"] = [2.95, 14.7]
        self.assertEqual(self.choose(), (self.old, None))
        self.a["passed"] = 1
        self.assertEqual(self.choose()[1]["model"], self.new)

    def test_two_live_snapshots_and_crash(self):
        w = self.w
        catalog = {m: {"rates": list(r), "created": 1} for m, r in w.BASE.items()}
        catalog.update(
            {f"qwen/test-{i}": {"rates": [0.02, 0.08], "created": i} for i in range(32)}
        )
        with (
            patch.object(w, "fetch", return_value=[]),
            patch.object(w.or_catalog, "parse", return_value=catalog),
            patch.object(
                w, "probe", return_value=dict(self.a, cost=0.0001)
            ) as simulate,
        ):
            folder = w.directory()
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / "routes.json"
            w.refresh("test", 1)
            self.assertEqual(w.saved(path)["roles"], w.DEFAULTS)
            simulate.reset_mock()
            w.refresh("test", 1)
            simulate.assert_not_called()
            w.refresh("test", 2)
            self.assertTrue(w.saved(path)["roles"]["bulk"].startswith("qwen/"))
            self.assertEqual(
                w.saved(folder / "routes.previous.json")["roles"], w.DEFAULTS
            )
            before = path.read_bytes()
            simulate.side_effect = w.Stop("interrupted")
            with self.assertRaises(w.Stop):
                w.refresh("test", 3)
            self.assertEqual(path.read_bytes(), before)

    def test_weekly_http_bounds_every_body(self):
        cases = (
            (lambda: self.w.fetch("models"), b'{"data":[]}', 8 * 1024 * 1024),
            (lambda: self.w.fetch("models/qwen/test/endpoints"), b'{"data":{}}', 1024 * 1024),
            (lambda: self.w.post("fixture-key", {}), b'{"choices":[]}', 1024 * 1024),
        )
        for send, body, limit in cases:
            with self.subTest(body=body, limit=limit):
                seen = []
                raw = body.ljust(limit + 1, b" ")

                class Body(BytesIO):
                    def read(self, size=-1):
                        seen.append(size)
                        return super().read(size)

                stream = Body(raw)
                with patch("urllib.request.HTTPSHandler.https_open", return_value=response(stream)):
                    with self.assertRaisesRegex(ValueError, "too large"):
                        send()
                self.assertEqual(seen, [limit + 1])
                self.assertTrue(stream.closed)

    def test_weekly_http_rejects_redirect_without_reading_or_sending_again(self):
        for status in (301, 302, 303, 307, 308):
            for location in ("/other", "https://other.invalid/result", "https://[broken.invalid"):
                for path, send in (("models", lambda: self.w.fetch("models")),
                                   ("chat/completions", lambda: self.w.post("fixture-key", {}))):
                    with self.subTest(status=status, location=location, path=path):
                        seen = []

                        class Body(BytesIO):
                            def read(self, *args):
                                raise AssertionError("redirect body must not be read")

                        stream = Body()

                        def respond(handler, req):
                            seen.append(req.full_url)
                            return response(stream, status, location)

                        with patch("urllib.request.HTTPSHandler.https_open", respond):
                            with self.assertRaises(HTTPError):
                                send()
                        self.assertEqual(seen, [self.w.API + path])
                        self.assertTrue(stream.closed)

    def test_weekly_http_reads_valid_responses_at_the_limit(self):
        catalog = b'{"data":[{"id":"model\x01"}]}'.ljust(8 * 1024 * 1024, b" ")
        streams = [BytesIO(catalog), BytesIO(b'{"choices":[]}')]
        seen = []

        def respond(handler, req):
            seen.append((req.full_url, req.get_method(), req.get_header("Authorization")))
            return response(streams[len(seen) - 1])

        with patch("urllib.request.HTTPSHandler.https_open", respond):
            self.assertEqual(self.w.fetch("models"), [{"id": "model\x01"}])
            self.assertEqual(self.w.post("fixture-key", {}), {"choices": []})
        self.assertEqual(seen, [(self.w.API + "models", "GET", None),
                                (self.w.API + "chat/completions", "POST", "Bearer fixture-key")])
        self.assertTrue(all(stream.closed for stream in streams))

    def test_weekly_debit_records_billed_excess_even_over_cap(self):
        w = self.w
        folder = w.directory()
        folder.mkdir(parents=True)
        w.debit(10, w.LIMIT - 0.01)

        def billed(key, body):
            reserved = w.saved(folder / "research-spend.json")["reserved"]
            self.assertGreater(reserved, w.LIMIT - 0.01)  # Charged before sending.
            return {"model": self.new, "usage": {"cost": 0.02}}

        with (patch.object(w, "credit", return_value=(0, 25)),
              patch.object(w, "post", side_effect=billed) as post):
            with self.assertRaises(w.Stop):
                w.call("fixture-key", self.new, [0.2, 0.9], {"messages": []}, 10)
            self.assertAlmostEqual(w.saved(folder / "research-spend.json")["reserved"], w.LIMIT + 0.01)
            with self.assertRaises(w.Stop):
                w.call("fixture-key", self.new, [0.2, 0.9], {"messages": []}, 10)
            post.assert_called_once()

    def test_weekly_debit_keeps_estimate_if_billed_less(self):
        w = self.w
        folder = w.directory()
        folder.mkdir(parents=True)
        before = []

        def billed(key, body):
            before.append(w.saved(folder / "research-spend.json")["reserved"])
            return {"model": self.new, "usage": {"cost": 0}}

        with (patch.object(w, "credit", return_value=(0, 25)),
              patch.object(w, "post", side_effect=billed)):
            w.call("fixture-key", self.new, [0.2, 0.9], {"messages": []}, 10)
        self.assertGreater(before[0], 0)
        self.assertEqual(w.saved(folder / "research-spend.json")["reserved"], before[0])

    def test_weekly_main_rejects_symlink_lock_before_refresh(self):
        folder = self.w.directory()
        folder.mkdir(parents=True)
        target = folder / "target"
        target.write_text("unchanged")
        (folder / "weekly.lock").symlink_to(target)
        with (patch("agent.secret_scope.get_secret", return_value="fixture-key"),
              patch("hermes_cli.runtime_provider.resolve_runtime_provider", return_value={"api_key": "fixture-key"}),
              patch.object(self.w, "refresh") as refresh):
            with self.assertRaises(OSError):
                self.w.main()
        refresh.assert_not_called()
        self.assertEqual(target.read_text(), "unchanged")

    def test_usage_read_waits_for_budget_admission(self):
        w = self.w
        with patch.object(w.budget, "reserve", return_value=None), patch.object(w, "credit", return_value=(0, 25)) as credit:
            with self.assertRaises(w.Stop):
                w.call("fixture-key", self.new, [0.2, 0.9], {"messages": []}, 10)
            credit.assert_not_called()

    def test_probe_checks_usage_for_the_key_it_will_send(self):
        w = self.w
        with (patch.object(w, "credit", return_value=(24.99, 25)) as credit,
              patch.object(w, "post") as post):
            with self.assertRaises(w.Stop):
                w.call("fixture-key", self.new, [0.2, 0.9], {"messages": []}, 10)
        credit.assert_called_once_with("fixture-key")
        post.assert_not_called()

    def test_weekly_limit(self):
        w = self.w
        with (
            tempfile.TemporaryDirectory() as t,
            patch.object(w, "directory", return_value=Path(t)),
        ):
            w.debit(25, 0.32)
            with self.assertRaises(w.Stop):
                w.debit(25, 0.19)
            w.debit(26, 0.2)

    def test_no_live_request_without_available_budget(self):
        w = self.w
        with (
            patch.object(w, "credit", return_value=(24.99, 25)),
            patch.object(w, "post") as api,
        ):
            with self.assertRaises(w.Stop):
                w.call("x", self.new, [0.2, 0.9], {"messages": []}, 10)
            api.assert_not_called()