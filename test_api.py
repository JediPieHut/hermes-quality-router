import importlib.util
import sqlite3
import threading
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent


def load():
    spec = importlib.util.spec_from_file_location("qr_plugin_api_test", ROOT / "dashboard" / "plugin_api.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class FakePolicy:
    classify = staticmethod(lambda text: ("everyday", "Plain question"))


class ApiCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        db = sqlite3.connect(self.home / "state.db")
        db.execute("create table sessions (id text primary key, source text, parent_session_id text, started_at real,"
                   " ended_at real, api_call_count int, model text, billing_provider text, cost_status text,"
                   " estimated_cost_usd real, actual_cost_usd real)")
        rows = [("s1", "desktop", None, 1, None, 0, None, None, None, None, None),
                ("w1", "subagent", "s1", 100, 160, 3, "deepseek-flash", "openrouter", "actual", 0.1, 0.02),
                ("w2", "subagent", "s1", 200, None, 1, "sol", "subscription", "included", 0.5, None),
                ("w3", "subagent", "other", 300, 310, 1, "x", "openrouter", "actual", 1, 1),
                ("w4", "subagent", "s1", 50, 60, 0, "idle", "openrouter", None, None, None)]
        db.executemany("insert into sessions values (?,?,?,?,?,?,?,?,?,?,?)", rows)
        db.commit()
        db.close()
        self.api = load()
        self.allow_metered = True
        import store
        self.store = store
        meters = mock.Mock(_data_dir=lambda: self.home, snapshot=lambda force=False: {"claude": {"used": 5, "reset": 9}, "openrouter": {"used": 3, "limit": 25}})
        for p in (mock.patch.object(self.api, "get_hermes_home", lambda: self.home),
                  mock.patch.object(self.api, "_is_default", lambda: True),
                  mock.patch.object(self.api, "_sibling", lambda n: {
                      "meters": meters, "store": self.store,
                      "spend": mock.Mock(metered_enabled=lambda: self.allow_metered),
                  }[n]),
                  mock.patch.object(store, "get_hermes_home", lambda: self.home),
                  mock.patch.object(store, "_policy", lambda: FakePolicy)):
            p.start()
            self.addCleanup(p.stop)


class ApiTests(ApiCase):
    def test_status_shape_and_runs(self):
        self.store.record("s1", "auto", "everyday", "Haiku", "Quick")
        r = self.api.status("s1")
        self.assertEqual(set(r), {"sid", "selected", "effective", "subscriptions_only", "metered_enabled", "reason", "usage", "events", "updated"})
        self.assertEqual(r["usage"]["claude"]["used"], 5)
        self.assertIsNone(r["usage"]["gpt"]["used"])
        by = {(e["status"], e["model"]): e for e in r["events"]}
        self.assertEqual(by[("decision", "Haiku")]["cost"], None)
        self.assertEqual(by[("ran", "deepseek-flash")]["cost"], 0.02)
        self.assertEqual(by[("running", "sol")]["cost"], None)  # not openrouter
        self.assertEqual(by[("unavailable", "idle")]["cost"], None)
        self.assertEqual(len(r["events"]), 4)  # other session's worker excluded
        self.assertEqual([e["at"] for e in r["events"]], sorted((e["at"] for e in r["events"]), reverse=True))

    def test_updated_is_meter_sample_time(self):
        (self.home / "meters.json").write_text('{"at": 777.5, "usage": {}}')
        self.store.set_mode("s1", "auto", False)
        with mock.patch.object(self.api.time, "time", return_value=4242.0):
            self.assertEqual(self.api.status("s1")["updated"], 777.5)

    def test_updated_null_without_sample(self):
        self.assertIsNone(self.api.status("s1")["updated"])
        (self.home / "meters.json").write_text("not json")
        self.assertIsNone(self.api.status("s1")["updated"])
        (self.home / "meters.json").write_text('{"at": "x"}')
        self.assertIsNone(self.api.status("s1")["updated"])

    def test_pinned_subs_displayed_and_transient_in_reason(self):
        self.store.set_mode("s1", "professional", False)
        self.store.turn("s1", "keep this cheap")
        r = self.api.status("s1")
        self.assertFalse(r["subscriptions_only"])
        self.assertEqual(r["effective"], "everyday")
        self.assertIn("subscription", r["reason"].lower())

    def test_unopted_mode_changes_cannot_clear_pinned_subscriptions(self):
        self.allow_metered = False
        self.store.set_mode("s1", "auto", True)
        r = self.api.set_mode({"sid": "s1", "selected": "exceptional", "subscriptions_only": False})
        self.assertEqual((r["selected"], r["subscriptions_only"], r["metered_enabled"]), ("exceptional", True, False))
        self.assertTrue(self.store.current("s1")["pinned_subs"])

    def test_post_runs_in_worker_thread(self):
        try:
            from fastapi import FastAPI
            from fastapi.testclient import TestClient
        except Exception:
            self.skipTest("fastapi test client unavailable")
        seen = []
        real = self.api.set_mode
        def spy(body):
            seen.append(threading.current_thread())
            return real(body)
        app = FastAPI()
        app.include_router(self.api.router)
        with mock.patch.object(self.api, "set_mode", spy):
            r = TestClient(app).post("/mode", json={"sid": "s1", "selected": "auto", "subscriptions_only": True})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["subscriptions_only"])
        self.assertEqual(len(seen), 1)
        self.assertNotEqual(seen[0].name, "MainThread")
        self.assertFalse(r.headers.get("x-fail"))

    def test_unknown_session(self):
        with self.assertRaises(self.api.ApiError) as c:
            self.api.status("nope")
        self.assertEqual(c.exception.code, 404)
        with self.assertRaises(self.api.ApiError):
            self.api.set_mode({"sid": "nope", "selected": "auto", "subscriptions_only": False})

    def test_non_default_profile_refused(self):
        with mock.patch.object(self.api, "_is_default", lambda: False):
            with self.assertRaises(self.api.ApiError) as c:
                self.api.status("s1")
        self.assertEqual(c.exception.code, 404)

    def test_set_mode(self):
        r = self.api.set_mode({"sid": "s1", "selected": "exceptional", "subscriptions_only": True})
        self.assertEqual((r["selected"], r["subscriptions_only"]), ("exceptional", True))
        self.assertEqual(self.api.status("s1")["selected"], "exceptional")

    def test_set_mode_validation(self):
        for body in ({"sid": "s1", "selected": "bad", "subscriptions_only": False},
                     {"sid": "s1", "selected": "auto", "subscriptions_only": "yes"},
                     {"selected": "auto", "subscriptions_only": False}, []):
            with self.assertRaises(self.api.ApiError) as c:
                self.api.set_mode(body)
            self.assertEqual(c.exception.code, 400)

    def test_events_capped_at_12(self):
        for i in range(20):
            self.store.record("s1", "auto", "everyday", "Haiku", "Quick")
        self.assertEqual(len(self.api.status("s1")["events"]), 12)

    def test_meters_failure_gives_nulls(self):
        sibling = self.api._sibling
        def faulty(name):
            if name == "meters":
                raise ImportError
            return sibling(name)
        with mock.patch.object(self.api, "_sibling", faulty):
            u = self.api.status("s1")["usage"]
        self.assertIsNone(u["claude"]["used"])
        self.assertEqual(u["openrouter"], {"used": None, "limit": 25})


if __name__ == "__main__":
    unittest.main()
