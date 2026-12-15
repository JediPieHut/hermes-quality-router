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
        self.custom = mock.Mock()
        self.custom.dashboard_info.return_value = None
        import store
        self.store = store
        meters = mock.Mock(_data_dir=lambda: self.home, snapshot=lambda force=False: {"claude": {"used": 5, "reset": 9}, "openrouter": {"used": 3, "limit": 25}})
        for p in (mock.patch.object(self.api, "get_hermes_home", lambda: self.home),
                  mock.patch.object(self.api, "_is_default", lambda: True),
                  mock.patch.object(self.api, "_sibling", lambda n: {
                      "meters": meters, "store": self.store, "custom": self.custom,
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

    def test_custom_status_shows_configured_roles_without_stock_usage(self):
        roles = {"quick": "ollama/qwen-local", "finish": "vendor/large-v2"}
        self.custom.dashboard_info.return_value = {"metered_enabled": False, "roles": roles}
        self.store.set_mode(self.store.custom_id("s1"), "auto", False)
        self.store.record(self.store.custom_id("s1"), "auto", "quick", "ollama/qwen-local", "Quick")
        with mock.patch.object(self.api, "_sibling", wraps=self.api._sibling) as sibling:
            r = self.api.status("s1")
        self.assertEqual(r["roles"], roles)
        self.assertFalse(r["metered_enabled"])
        self.assertFalse(r["subscriptions_only"])  # profile-wide ban is not the chat preference
        self.assertEqual(r["usage"], {})
        self.assertIsNone(r["updated"])
        self.assertEqual(r["events"][0]["model"], "ollama/qwen-local")
        self.assertNotIn(mock.call("meters"), sibling.call_args_list)
        self.assertNotIn(mock.call("spend"), sibling.call_args_list)

    def test_dashboard_loads_real_custom_helper_with_simulated_hermes_config(self):
        api = load()
        config = {"delegation": {"backends": {"quality": {"routes": {
            "reason": {"provider": "custom:local-server", "model": "model/local-v1", "billing": "local"},
        }}}}}
        with mock.patch("hermes_cli.config.load_config_readonly", return_value=config):
            self.assertEqual(api._sibling("custom").dashboard_info(), {
                "metered_enabled": False, "roles": {"reason": "model/local-v1"},
            })

    def test_dashboard_isolates_stock_and_custom_consent(self):
        self.store.set_mode("s1", "auto", False)
        self.custom.dashboard_info.return_value = {"metered_enabled": True, "roles": {"reason": "m"}}
        self.assertTrue(self.api.status("s1")["subscriptions_only"])
        self.api.set_mode({"sid": "s1", "selected": "professional", "subscriptions_only": False})
        self.assertFalse(self.api.status("s1")["subscriptions_only"])
        self.assertEqual(self.store.current("s1")["selected"], "auto")

    def test_custom_metered_config_controls_mode_write(self):
        for enabled, pinned in ((False, False), (False, True), (True, True)):
            with self.subTest(enabled=enabled, pinned=pinned):
                self.custom.dashboard_info.reset_mock()
                self.custom.dashboard_info.return_value = {"metered_enabled": enabled, "roles": {}}
                self.allow_metered = not enabled  # stock settings give the opposite answer
                self.store.set_mode(self.store.custom_id("s1"), "auto", pinned)
                with mock.patch.object(self.api, "_sibling", wraps=self.api._sibling) as sibling:
                    r = self.api.set_mode({"sid": "s1", "selected": "exceptional", "subscriptions_only": not pinned})
                expected = not pinned if enabled else pinned
                self.assertEqual((r["selected"], r["metered_enabled"], r["subscriptions_only"]), ("exceptional", enabled, expected))
                self.assertEqual(self.store.current(self.store.custom_id("s1"))["pinned_subs"], expected)
                self.assertEqual(r["roles"], {})
                self.custom.dashboard_info.assert_called_once_with()
                self.assertNotIn(mock.call("meters"), sibling.call_args_list)
                self.assertNotIn(mock.call("spend"), sibling.call_args_list)

    def test_invalid_custom_config_refuses_status_and_mode_without_writing(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        app = FastAPI()
        app.include_router(self.api.router)
        self.custom.dashboard_info.side_effect = ValueError("bad private config")
        self.store.set_mode("s1", "auto", True)
        with TestClient(app) as client, mock.patch.object(self.api, "_sibling", wraps=self.api._sibling) as sibling:
            for r in (client.get("/status?sid=s1"), client.post("/mode", json={"sid": "s1", "selected": "exceptional", "subscriptions_only": False})):
                self.assertEqual(r.status_code, 500)
                self.assertEqual(r.json(), {"error": "Unavailable"})
            self.assertNotIn(mock.call("meters"), sibling.call_args_list)
            self.assertNotIn(mock.call("spend"), sibling.call_args_list)
        c = self.store.current("s1")
        self.assertEqual((c["selected"], c["pinned_subs"]), ("auto", True))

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

    def test_two_clients_preserve_unedited_preferences(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        app = FastAPI()
        app.include_router(self.api.router)
        for custom in (False, True):
            with self.subTest(custom=custom), TestClient(app) as first, TestClient(app) as second:
                self.custom.dashboard_info.return_value = {"metered_enabled": True, "roles": {}} if custom else None
                key = self.store.custom_id("s1") if custom else "s1"
                self.store.set_mode(key, "auto", False)
                self.assertEqual(first.get("/status?sid=s1").json()["selected"], "auto")
                self.assertFalse(second.get("/status?sid=s1").json()["subscriptions_only"])
                result = first.post("/mode", json={"sid": "s1", "selected": "exceptional"})
                self.assertEqual(result.status_code, 200, result.text)
                result = second.post("/mode", json={"sid": "s1", "subscriptions_only": True})
                self.assertEqual(result.status_code, 200, result.text)
                state = first.get("/status?sid=s1").json()
                self.assertEqual((state["selected"], state["subscriptions_only"]), ("exceptional", True))

    def test_mode_requires_json_content_type(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        app = FastAPI()
        app.include_router(self.api.router)
        body = b'{"sid":"s1","selected":"everyday","subscriptions_only":false}'
        with TestClient(app) as client, mock.patch.object(self.store, "set_mode") as write:
            for headers in ({}, {"Content-Type": "text/plain"}):
                result = client.post("/mode", content=body, headers=headers)
                self.assertEqual(result.status_code, 415, result.text)
            write.assert_not_called()

    def test_mode_limit_stops_reading_as_soon_as_stream_exceeds_4k(self):
        import asyncio
        from fastapi import FastAPI

        app = FastAPI()
        app.include_router(self.api.router)
        body = b'{"sid":"s1","selected":"everyday","subscriptions_only":false}'
        messages = iter([
            {"type": "http.request", "body": body.ljust(4096), "more_body": True},
            {"type": "http.request", "body": b" ", "more_body": True},
            {"type": "http.request", "body": b" ", "more_body": False},
        ])
        sent = []
        read = []

        async def receive():
            msg = next(messages)
            read.append(msg)
            return msg

        async def send(msg):
            sent.append(msg)

        scope = {"type": "http", "method": "POST", "path": "/mode", "query_string": b"",
                 "headers": [(b"content-type", b"application/json")]}
        with mock.patch.object(self.store, "set_mode") as write:
            asyncio.run(app(scope, receive, send))
            self.assertEqual(sent[0]["status"], 413)
            self.assertEqual(len(read), 2)
            write.assert_not_called()

    def test_mode_strict_wire_schema(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        app = FastAPI()
        app.include_router(self.api.router)
        with TestClient(app) as client, mock.patch.object(self.store, "set_mode") as write:
            for body in (b'{"sid":"s1","selected":"auto","selected":"everyday","subscriptions_only":true}',
                         b'{"sid":"s1","selected":null}', b'{"sid":"s1","subscriptions_only":1}',
                         b'{"sid":"s1","selected":[]}', b'{"sid":"s1"}',
                         b'{"sid":" ","selected":"auto"}', br'{"sid":"\ud800","selected":"auto"}',
                         b'{"sid":true,"selected":"auto"}', b'{"sid":"","selected":"auto"}',
                         b'{"sid":"s1","selected":"auto","subscriptions_only":false,"extra":true}',
                         b'{"sid":"s1","selected":"auto","subscriptions_only":null}',
                         b'{"sid":"s1","selected":"auto","subscriptions_only":false}oops',
                         b'{"sid":"s1","selected":"auto","persistent":false}'):
                with self.subTest(body=body):
                    result = client.post("/mode", content=body, headers={"Content-Type": "application/json"})
                    self.assertEqual(result.status_code, 400, result.text)
            write.assert_not_called()

    def test_mode_accepts_exactly_4k_with_json_parameters(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        app = FastAPI()
        app.include_router(self.api.router)
        body = b'{"sid":"s1","selected":"everyday","subscriptions_only":false}'.ljust(4096)
        with TestClient(app) as client:
            result = client.post("/mode", content=body, headers={"Content-Type": "Application/JSON; charset=utf-8"})
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()["selected"], "everyday")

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
