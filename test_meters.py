import fcntl
import json
import os
import stat
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from test_api import load

meters = load()._sibling("meters")

T0 = 1_800_000_000
SECRET = "fixture-" + "not-a-real-credential"


def win(label, used, reset=T0 + 1000):
    when = datetime.fromtimestamp(reset, timezone.utc) if reset else None
    return SimpleNamespace(label=label, used_percent=used, reset_at=when)


def fake_fetch_factory(calls):
    def fake(provider):
        calls.append(provider)
        if provider == "openai-codex":
            return SimpleNamespace(windows=[win("Weekly", 40.0)])
        if provider == "claude-subscription-directsdk-experimental":
            return SimpleNamespace(windows=[
                win("Current session", 10.0, T0 + 500),
                win("Current week", 50.0, T0 + 2000),
                win("Fable week", 20.0, T0 + 3000),
            ])
        raise AssertionError(provider)
    return fake


class MeterCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name) / "plugin-data" / "quality-router"
        self.clock = [T0]
        self.calls = []
        self.or_calls = []
        self.or_result = {"used": 3.5, "limit": 25}
        patches = [
            mock.patch.object(meters, "metered_enabled", return_value=True),
            mock.patch.object(meters, "_data_dir", lambda: self.dir),
            mock.patch.object(meters, "_now", lambda: self.clock[0]),
            mock.patch.object(meters, "_fetch_usage", fake_fetch_factory(self.calls)),
            mock.patch.object(meters, "_openrouter", self._or),
            mock.patch.object(meters, "LOCK_WAIT", 0.2),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def _or(self):
        self.or_calls.append(1)
        if isinstance(self.or_result, Exception):
            raise self.or_result
        return self.or_result


class SnapshotTests(MeterCase):
    def test_removing_opt_in_masks_cached_meter_and_only_refreshes_subscriptions(self):
        self.assertEqual(meters.snapshot()["openrouter"]["used"], 3.5)
        with mock.patch.object(meters, "metered_enabled", return_value=False):
            self.assertIsNone(meters.snapshot()["openrouter"]["used"])
            self.assertGreater(meters.snapshot(force=True)["claude"]["used"], 0)
            self.assertEqual(self.or_calls, [1])

    def test_shape_and_values(self):
        s = meters.snapshot()
        self.assertEqual(set(s), {"claude", "fable", "gpt", "session", "openrouter"})
        self.assertEqual(s["claude"], {"used": 50.0, "reset": T0 + 2000})
        self.assertEqual(s["fable"], {"used": 20.0, "reset": T0 + 3000})
        self.assertEqual(s["session"], {"used": 10.0, "reset": T0 + 500})
        self.assertEqual(s["gpt"], {"used": 40.0, "reset": T0 + 1000})
        self.assertEqual(s["openrouter"], {"used": 3.5, "limit": 25})
        self.assertEqual(sorted(self.calls), ["claude-subscription-directsdk-experimental", "openai-codex"])

    def test_cache_for_five_minutes(self):
        meters.snapshot()
        self.clock[0] = T0 + 299
        meters.snapshot()
        self.assertEqual(len(self.calls), 2)
        self.clock[0] = T0 + 301
        meters.snapshot()
        self.assertEqual(len(self.calls), 4)

    def test_force_refreshes(self):
        meters.snapshot()
        meters.snapshot(force=True)
        self.assertEqual(len(self.calls), 4)

    def test_cache_file_private_atomic_no_secrets(self):
        meters.snapshot()
        f = self.dir / "meters.json"
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.dir.stat().st_mode), 0o700)
        json.loads(f.read_text())
        leftovers = [p.name for p in self.dir.iterdir() if p.name not in ("meters.json", "meters.lock")]
        self.assertEqual(leftovers, [])

    def test_missing_readings_are_null(self):
        with mock.patch.object(meters, "_fetch_usage", lambda p: SimpleNamespace(windows=[win("Weekly", None, None)])):
            s = meters.snapshot()
        self.assertEqual(s["gpt"], {"used": None, "reset": None})
        self.assertEqual(s["claude"], {"used": None, "reset": None})
        self.assertEqual(s["fable"], {"used": None, "reset": None})

    def test_provider_failure_only_nulls_that_provider(self):
        def fake(provider):
            if provider == "openai-codex":
                raise RuntimeError("boom")
            return fake_fetch_factory([])(provider)
        with mock.patch.object(meters, "_fetch_usage", fake):
            s = meters.snapshot()
        self.assertEqual(s["gpt"], {"used": None, "reset": None})
        self.assertEqual(s["claude"]["used"], 50.0)

    def test_none_snapshot_is_null(self):
        with mock.patch.object(meters, "_fetch_usage", lambda p: None):
            s = meters.snapshot()
        self.assertIsNone(s["claude"]["used"])

    def test_never_serves_stale_on_failure(self):
        meters.snapshot()
        self.clock[0] = T0 + 1000
        with mock.patch.object(meters, "_fetch_usage", mock.Mock(side_effect=RuntimeError("down"))):
            self.or_result = RuntimeError("down")
            s = meters.snapshot()
        self.assertIsNone(s["claude"]["used"])
        self.assertIsNone(s["gpt"]["used"])
        self.assertIsNone(s["openrouter"]["used"])
        self.assertEqual(s["openrouter"]["limit"], 25)

    def test_failed_snapshot_retries_soon_but_not_every_call(self):
        self.or_result = RuntimeError("down")
        meters.snapshot()
        n = len(self.or_calls)
        meters.snapshot()
        self.assertEqual(len(self.or_calls), n)
        self.clock[0] = T0 + 120
        self.or_result = {"used": 1.0, "limit": 25}
        self.assertEqual(meters.snapshot()["openrouter"]["used"], 1.0)

    def test_corrupt_or_future_cache_is_ignored(self):
        self.dir.mkdir(parents=True)
        (self.dir / "meters.json").write_text("{nope")
        self.assertEqual(meters.snapshot()["claude"]["used"], 50.0)
        (self.dir / "meters.json").write_text(json.dumps({"at": T0 + 99999, "usage": {"claude": {"used": 1, "reset": 1}}}))
        self.calls.clear()
        self.assertEqual(meters.snapshot()["claude"]["used"], 50.0)
        self.assertTrue(self.calls)


class LockTests(MeterCase):
    def test_refuses_linked_or_nonregular_lock_files(self):
        self.dir.mkdir(parents=True)
        target = self.dir / "target"
        target.write_text("unchanged")
        target.chmod(0o644)
        lock = self.dir / "meters.lock"
        for kind in ("symlink", "hardlink", "fifo"):
            with self.subTest(kind=kind):
                if kind == "symlink":
                    lock.symlink_to(target)
                elif kind == "hardlink":
                    os.link(target, lock)
                else:
                    os.mkfifo(lock)
                try:
                    self.assertEqual(meters.snapshot(force=True), meters._empty())
                    self.assertEqual(self.calls, [])
                    self.assertEqual(target.read_text(), "unchanged")
                    self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)
                finally:
                    lock.unlink()

    def hold(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.dir / "meters.lock", os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.addCleanup(os.close, fd)

    def test_contended_lock_is_bounded_and_returns_nulls(self):
        self.hold()
        start = time.monotonic()
        s = meters.snapshot()
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(self.calls, [])
        self.assertIsNone(s["claude"]["used"])
        self.assertIsNone(s["gpt"]["used"])

    def test_fresh_cache_served_without_lock(self):
        meters.snapshot()
        self.calls.clear()
        self.hold()
        self.assertEqual(meters.snapshot()["claude"]["used"], 50.0)
        self.assertEqual(self.calls, [])

    def test_stale_cache_not_served_when_lock_busy(self):
        meters.snapshot()
        self.clock[0] = T0 + 1000
        self.hold()
        self.assertIsNone(meters.snapshot()["claude"]["used"])


class OpenRouterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        home = Path(self.tmp.name)
        (home / "quality-router.allow-metered").write_bytes(b"enabled\n")
        p = mock.patch("hermes_constants.get_hermes_home", return_value=home)
        p.start()
        self.addCleanup(p.stop)

    def test_no_opt_in_does_not_resolve_credentials_or_send(self):
        with tempfile.TemporaryDirectory() as home, \
             mock.patch("hermes_constants.get_hermes_home", return_value=Path(home)), \
             mock.patch.object(meters, "_resolve") as resolve, \
             mock.patch("urllib.request.OpenerDirector.open") as urlopen:
            self.assertEqual(meters._openrouter(), {"used": None, "limit": 25})
            resolve.assert_not_called()
            urlopen.assert_not_called()

    def test_marker_requires_exact_token_in_a_regular_non_symlink_file(self):
        with tempfile.TemporaryDirectory() as home, \
             mock.patch("hermes_constants.get_hermes_home", return_value=Path(home)):
            marker = Path(home) / "quality-router.allow-metered"
            marker.write_bytes(b"enabled\nextra")
            self.assertFalse(meters.metered_enabled())
            other = Path(home) / "elsewhere"
            other.write_bytes(b"enabled\n")
            marker.unlink()
            marker.symlink_to(other)
            self.assertFalse(meters.metered_enabled())

    def test_refuses_usage_redirects(self):
        from email.message import Message
        from io import BytesIO
        from urllib.response import addinfourl

        class RedirectResponse(addinfourl):
            msg = "Redirect"

        for status in (301, 302, 303, 307, 308):
            for target in ("/other", "https://other.invalid/usage"):
                with self.subTest(status=status, target=target):
                    seen = []

                    def respond(handler, req):
                        seen.append(req.full_url)
                        headers = Message()
                        headers["Location"] = target
                        return RedirectResponse(BytesIO(), headers, req.full_url, status)

                    with mock.patch.object(meters, "_resolve", return_value={"api_key": SECRET}), \
                            mock.patch("urllib.request.HTTPSHandler.https_open", respond):
                        result = meters._openrouter()
                    self.assertEqual(seen, [meters.URL])
                    self.assertEqual(result, {"used": None, "limit": meters.BUDGET})

    def fake_urlopen(self, payload, seen):
        class Resp:
            status = 200

            def __enter__(s):
                return s
            def __exit__(s, *a):
                return False
            def read(s, size):
                return json.dumps(payload).encode()
        def opener(req, timeout=None):
            seen.append((req.full_url, dict(req.header_items()), req.get_method(), timeout))
            return Resp()
        return opener

    def run_or(self, payload, resolved=None):
        seen = []
        res = resolved if resolved is not None else {"api_key": SECRET}
        with mock.patch.object(meters, "_resolve", lambda requested: res), \
                mock.patch("urllib.request.OpenerDirector.open", side_effect=self.fake_urlopen(payload, seen)):
            return meters._openrouter(), seen

    def test_rejects_oversized_usage_even_if_json_is_valid(self):
        from io import BytesIO

        raw = b'{"data":{"usage_monthly":1}}' + b" " * (64 * 1024)
        seen = []

        class Response(BytesIO):
            status = 200

            def read(self, size=-1):
                seen.append(size)
                return super().read(size)

        response = Response(raw)
        with mock.patch.object(meters, "_resolve", return_value={"api_key": SECRET}), \
                mock.patch("urllib.request.OpenerDirector.open", return_value=response):
            self.assertEqual(meters._openrouter(), {"used": None, "limit": meters.BUDGET})
        self.assertEqual(seen, [64 * 1024 + 1])
        self.assertTrue(response.closed)

    def test_reads_usage_and_builds_request(self):
        out, seen = self.run_or({"data": {"usage_monthly": 4.2, "limit_remaining": 30}})
        self.assertEqual(out, {"used": 4.2, "limit": 25})
        url, headers, method, timeout = seen[0]
        self.assertEqual(url, "https://openrouter.ai/api/v1/key")
        self.assertEqual(method, "GET")
        self.assertEqual(headers.get("Authorization"), "Bearer " + SECRET)
        self.assertTrue(timeout)

    def test_limit_remaining_can_lower_limit(self):
        out, _ = self.run_or({"data": {"usage_monthly": 4.0, "limit_remaining": 2.0}})
        self.assertEqual(out, {"used": 4.0, "limit": 6.0})

    def test_null_limit_remaining_keeps_budget(self):
        out, _ = self.run_or({"data": {"usage_monthly": 1, "limit_remaining": None}})
        self.assertEqual(out, {"used": 1.0, "limit": 25})

    def test_invalid_quota_numbers_are_unknown(self):
        for data in ({"usage_monthly": -1}, {"usage_monthly": float("inf")},
                     {"usage_monthly": 1, "limit_remaining": float("nan")},
                     {"usage_monthly": 1, "limit_remaining": "10"}):
            with self.subTest(data=data):
                out, _ = self.run_or({"data": data})
                self.assertEqual(out, {"used": None, "limit": meters.BUDGET})

    def test_missing_usage_is_unknown(self):
        out, _ = self.run_or({"data": {}})
        self.assertEqual(out, {"used": None, "limit": 25})

    def test_no_key_is_unknown_without_request(self):
        out, seen = self.run_or({"data": {"usage_monthly": 1}}, resolved={"api_key": ""})
        self.assertEqual(out, {"used": None, "limit": 25})
        self.assertEqual(seen, [])

    def test_errors_do_not_leak_key(self):
        def boom(req, timeout=None):
            raise OSError("failed with " + SECRET)
        with mock.patch.object(meters, "_resolve", lambda requested: {"api_key": SECRET}), \
                mock.patch("urllib.request.OpenerDirector.open", side_effect=boom):
            out = meters._openrouter()
        self.assertEqual(out, {"used": None, "limit": 25})

    def test_key_requested_for_openrouter(self):
        asked = []
        with mock.patch.object(meters, "_resolve", lambda requested: asked.append(requested) or {"api_key": ""}):
            meters._openrouter()
        self.assertEqual(asked, ["openrouter"])


if __name__ == "__main__":
    unittest.main()