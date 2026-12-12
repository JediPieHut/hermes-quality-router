import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_router import load


class Weekly(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = patch("hermes_constants.get_hermes_home", return_value=Path(tmp.name))
        p.start()
        self.addCleanup(p.stop)
        self.marker = Path(tmp.name) / "quality-router.allow-metered"
        self.marker.write_bytes(b"enabled\n")
        pkg, _ = load()
        self.w = __import__(pkg.__name__ + ".weekly", fromlist=["weekly"])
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
        with patch.object(self.w.requests, "post") as post:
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
