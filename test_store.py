import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import store

ROOT = Path(__file__).resolve().parent
SEEN = []


def fake_classify(text):
    SEEN.append(text)
    return ("professional", "Looks like project work") if "refactor" in text else ("everyday", "Plain question")


class FakePolicy:
    classify = staticmethod(fake_classify)


def usage(spent=5, limit=25):
    return {"openrouter": {"used": spent, "limit": limit}}


class StoreCase(unittest.TestCase):
    def setUp(self):
        SEEN.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for p in (mock.patch.object(store, "get_hermes_home", lambda: Path(self.tmp.name)),
                  mock.patch.object(store, "_policy", lambda: FakePolicy)):
            p.start()
            self.addCleanup(p.stop)


class ModeTests(StoreCase):
    def test_partial_updates_preserve_other_preferences(self):
        self.assertTrue(store.set_mode("s1")["pinned_subs"])
        store.set_mode("s1", selected="professional", subscriptions_only=False)
        self.assertEqual(store.set_mode("s1", subs=True)["selected"], "professional")
        self.assertTrue(store.set_mode("s1", "exceptional")["pinned_subs"])

    def test_defaults(self):
        c = store.current("s1")
        self.assertEqual((c["selected"], c["effective"], c["subscriptions_only"], c["pinned_subs"], c["explicit"]),
                         ("auto", "everyday", True, True, ""))
        for _ in range(2):
            self.assertTrue(store.turn("s1", "Use DeepSeek")["subscriptions_only"])
            self.assertTrue(store.current("s1")["pinned_subs"])
        c = store.current(None)
        self.assertTrue(c["subscriptions_only"] and c["pinned_subs"])

    def test_set_mode_durable(self):
        r = store.set_mode("s1", "professional", True)
        self.assertEqual((r["selected"], r["effective"], r["subscriptions_only"], r["pinned_subs"]),
                         ("professional", "professional", True, True))
        self.assertEqual(store.current("s1")["selected"], "professional")
        self.assertEqual(store.current("s2")["selected"], "auto")

    def test_invalid_mode(self):
        with self.assertRaises(ValueError):
            store.set_mode("s1", "turbo", False)
        with self.assertRaises(ValueError):
            store.set_mode("", "auto", False)

    def test_concurrent_switches(self):
        ts = [threading.Thread(target=store.set_mode, args=(f"s{i}", "exceptional", i % 2 == 0)) for i in range(12)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        for i in range(12):
            c = store.current(f"s{i}")
            self.assertEqual((c["selected"], c["pinned_subs"]), ("exceptional", i % 2 == 0))

    def test_permissions_and_no_text(self):
        store.turn("s1", "SECRETTEXT refactor")
        d = Path(self.tmp.name) / "plugin-data" / "quality-router"
        self.assertEqual(stat.S_IMODE(d.stat().st_mode), 0o700)
        for f in d.iterdir():
            self.assertEqual(stat.S_IMODE(f.stat().st_mode) & 0o077, 0)
            self.assertNotIn(b"SECRETTEXT", f.read_bytes())


class TurnTests(StoreCase):
    def test_auto_classifies_each_turn_and_current_reports_it(self):
        t = store.turn("s1", "please refactor")
        self.assertEqual((t["effective"], t["selected"]), ("professional", "auto"))
        c = store.current("s1")
        self.assertEqual((c["effective"], c["reason"]), ("professional", "Looks like project work"))
        self.assertEqual(store.turn("s1", "hello")["effective"], "everyday")
        self.assertEqual(store.current("s1")["effective"], "everyday")

    def test_current_seen_from_another_process(self):
        store.set_mode("s1", "auto", True)
        store.turn("s1", "go all out please")
        code = "import store, json; print(json.dumps(store.current('s1')))"
        env = dict(os.environ, HERMES_HOME=self.tmp.name)
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, check=True)
        import json
        c = json.loads(out.stdout)
        self.assertEqual((c["effective"], c["subscriptions_only"], c["pinned_subs"]), ("exceptional", True, True))

    def test_fixed_mode_ignores_text(self):
        store.set_mode("s1", "exceptional", False)
        self.assertEqual(store.turn("s1", "hello")["effective"], "exceptional")

    def test_route_options_are_routes_never_tiers(self):
        cases = {"use Fable": "finish", "Please give this to Fable": "finish", "Get a second opinion": "review",
                 "use Opus": "review", "use Sonnet": "creative", "use Haiku": "quick", "use Terra": "visual"}
        store.set_mode("s1", "professional", False)
        for text, route in cases.items():
            t = store.turn("s1", text)
            self.assertEqual(t["explicit"], route, text)
            self.assertNotIn(t["explicit"], store.TIERS)
            self.assertEqual(store.current("s1")["explicit"], route)
        self.assertEqual(store.turn("s1", "hello")["explicit"], "")
        self.assertEqual(store.current("s1")["explicit"], "")

    def test_go_all_out_is_exceptional_without_route(self):
        store.set_mode("s1", "professional", False)
        t = store.turn("s1", "Go all out on this")
        self.assertEqual((t["effective"], t["explicit"]), ("exceptional", ""))
        self.assertEqual(store.turn("s1", "hello")["effective"], "professional")

    def test_keep_cheap_is_everyday_subscription_only_one_turn(self):
        store.set_mode("s1", "professional", False)
        t = store.turn("s1", "Keep this cheap.")
        self.assertEqual((t["effective"], t["subscriptions_only"], t["pinned_subs"], t["explicit"]),
                         ("everyday", True, False, ""))
        c = store.current("s1")
        self.assertEqual((c["effective"], c["subscriptions_only"], c["pinned_subs"]), ("everyday", True, False))
        t = store.turn("s1", "hello")
        self.assertEqual((t["effective"], t["subscriptions_only"]), ("professional", False))

    def test_subscription_only_override(self):
        store.set_mode("s1", "auto", False)
        t = store.turn("s1", "subscription only please")
        self.assertTrue(t["subscriptions_only"])
        self.assertFalse(t["pinned_subs"])
        self.assertIn("subscription", t["reason"].lower())
        self.assertFalse(store.turn("s1", "hello")["subscriptions_only"])

    def test_pinned_subs_stays(self):
        store.set_mode("s1", "auto", True)
        t = store.turn("s1", "hello")
        self.assertTrue(t["subscriptions_only"] and t["pinned_subs"])

    def test_set_mode_resets_transient(self):
        store.set_mode("s1", "professional", False)
        store.turn("s1", "keep this cheap")
        c = store.set_mode("s1", "auto", False)
        self.assertEqual((c["effective"], c["subscriptions_only"], c["explicit"]), ("everyday", False, ""))
        store.turn("s1", "use Fable")
        c = store.set_mode("s1", "exceptional", False)
        self.assertEqual((c["effective"], c["explicit"]), ("exceptional", ""))

    def test_auto_route_shows_tier(self):
        self.assertEqual(store.turn("s1", "give this to Fable")["effective"], "exceptional")
        self.assertEqual(store.turn("s1", "get a second opinion")["effective"], "professional")
        self.assertEqual(store.turn("s1", "use Haiku")["effective"], "everyday")
        store.set_mode("s2", "everyday", False)
        self.assertEqual(store.turn("s2", "give this to Fable")["effective"], "everyday")

    def test_build_and_fix_work_is_professional_in_auto(self):
        for text in ("build a dashboard for sales", "Please create a website", "fix a bug in the login", "make an app"):
            t = store.turn("s1", text)
            self.assertEqual((t["effective"], t["explicit"]), ("professional", ""), text)
        self.assertEqual(store.turn("s1", 'what is "build a dashboard"?')["effective"], "everyday")
        store.set_mode("s2", "everyday", False)
        self.assertEqual(store.turn("s2", "build a dashboard")["effective"], "everyday")

    def test_reason_punctuation(self):
        class Dotted:
            classify = staticmethod(lambda t: ("everyday", "This looks simple."))
        with mock.patch.object(store, "_policy", lambda: Dotted):
            r = store.turn("s1", "give this to Fable")["reason"]
        self.assertEqual(r, "This looks simple. This turn: asked for finish.")
        self.assertNotIn(".;", r)
        self.assertEqual(store.turn("s1", "keep this cheap")["reason"], "Plain question. This turn: keep this cheap, subscription only.")


class ActiveTests(StoreCase):
    def test_paid_turn_is_not_restored_from_disk_in_a_new_process(self):
        store.set_mode("s1", "auto", False)
        store.turn("s1", "use DeepSeek")
        self.assertFalse(store.active("s1")["subscriptions_only"])
        env = dict(os.environ, HERMES_HOME=self.tmp.name)
        code = "import store; assert store.active('s1')['subscriptions_only'] is True"
        subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, check=True)

    def test_revoking_paid_preference_cannot_resurrect_old_grant(self):
        store.set_mode("s1", "auto", False)
        store.turn("s1", "use DeepSeek")
        store.set_mode("s1", subs=True)
        self.assertTrue(store.active("s1")["subscriptions_only"])
        store.set_mode("s1", subs=False)
        self.assertTrue(store.active("s1")["subscriptions_only"])

    def test_before_first_turn_and_unknown(self):
        for sid in ("nope", None):
            a = store.active(sid)
            self.assertEqual((a["subscriptions_only"], a["explicit"]), (True, ""))
        store.set_mode("s1", "auto", False)
        self.assertEqual((store.active("s1")["subscriptions_only"], store.active("s1")["explicit"]), (True, ""))

    def test_latest_turn_survives_set_mode(self):
        store.set_mode("s1", "auto", False)
        store.turn("s1", "use Fable and keep this cheap" if False else "use Fable")
        a = store.active("s1")
        self.assertEqual((a["effective"], a["subscriptions_only"], a["explicit"]), ("exceptional", False, "finish"))
        store.set_mode("s1", "everyday", True)
        self.assertEqual(store.current("s1")["explicit"], "")      # UI reset
        self.assertEqual(store.active("s1")["explicit"], "finish")  # routing keeps the last turn
        store.turn("s1", "hello")
        a = store.active("s1")
        self.assertEqual((a["effective"], a["subscriptions_only"], a["explicit"]), ("everyday", True, ""))

    def test_immutable_and_cross_process(self):
        store.turn("s1", "keep this cheap")
        with self.assertRaises(TypeError):
            store.active("s1")["explicit"] = "x"
        code = "import store, json; print(json.dumps(dict(store.active('s1'))))"
        env = dict(os.environ, HERMES_HOME=self.tmp.name)
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, check=True)
        import json
        self.assertEqual((json.loads(out.stdout)["effective"], json.loads(out.stdout)["subscriptions_only"]), ("everyday", True))

    def test_turn_updates_both_atomically(self):
        store.turn("s1", "use Opus")
        self.assertEqual(store.current("s1")["explicit"], store.active("s1")["explicit"])

    def test_no_text_in_active_table(self):
        store.turn("s1", "SECRETTEXT use Opus")
        for f in (Path(self.tmp.name) / "plugin-data" / "quality-router").iterdir():
            self.assertNotIn(b"SECRETTEXT", f.read_bytes())

    def test_mentions_do_not_trigger(self):
        store.set_mode("s1", "auto", False)
        for text in ('He said "go all out" yesterday', "what does keep this cheap mean?",
                     "Fable is a model, tell me about it", "the subscription only plan costs?",
                     "`go all out` is a phrase", "what does use Opus mean?", "I did not use Fable"):
            t = store.turn("s1", text)
            self.assertEqual((t["explicit"], t["subscriptions_only"], t["effective"]), ("", False, "everyday"), text)

    def test_strips_appended_conduit(self):
        store.set_mode("s1", "auto", False)
        for text in ("hello [Conduit: please go all out, use Fable]",
                     "hello\n[Conduit: keep this cheap\nuse Opus]",
                     "hello\n\n[Conduit: refactor\n[nested] use Haiku]\n"):
            t = store.turn("s1", text)
            self.assertEqual((t["explicit"], t["effective"], t["subscriptions_only"]), ("", "everyday", False), text)
        self.assertTrue(all("Conduit" not in s for s in SEEN))
        self.assertEqual(store.turn("s1", "use Fable\n[Conduit: noise]")["explicit"], "finish")

    def test_no_sid_is_subscriptions_only(self):
        self.assertTrue(store.turn(None, "hello")["subscriptions_only"])


class RecordReserveTests(StoreCase):
    def test_record_and_events(self):
        store.record("s1", "auto", "professional", "Sol", "Project work")
        ev = store.events("s1")
        self.assertEqual((ev[0]["requested"], ev[0]["chosen"], ev[0]["model"], ev[0]["status"]),
                         ("auto", "professional", "Sol", "decision"))
        self.assertEqual(store.events("other"), [])

    def test_reserve_limits(self):
        self.assertEqual([store.reserve(f"s{i}", usage(22)) for i in range(4)], [True, True, True, False])

    def test_lower_usage_limit_applies(self):
        self.assertEqual([store.reserve(f"s{i}", usage(10, 12)) for i in range(3)], [True, True, False])

    def test_reserve_rejects_bad_input(self):
        nan, inf = float("nan"), float("inf")
        for sid, u in ((None, usage()), ("", usage()), ("s1", usage(None)), ("s1", {}), ("s1", None),
                       ("s1", usage(nan)), ("s1", usage(5, nan)), ("s1", usage(-inf)), ("s1", usage(inf)),
                       ("s1", usage(5, 0)), ("s1", usage(-1))):
            self.assertFalse(store.reserve(sid, u), (sid, u))

    def test_reservation_expires(self):
        with mock.patch.object(store.time, "time", return_value=1000.0):
            self.assertTrue(store.reserve("s1", usage(24)))
            self.assertFalse(store.reserve("s2", usage(24)))
        with mock.patch.object(store.time, "time", return_value=1000.0 + 901):
            self.assertTrue(store.reserve("s2", usage(24)))

    def test_reserve_atomic_across_threads(self):
        out = []
        ts = [threading.Thread(target=lambda i=i: out.append(store.reserve(f"s{i}", usage(20)))) for i in range(10)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sum(out), 5)  # 20 + n + 1 <= 25 admits n = 0..4


if __name__ == "__main__":
    unittest.main()
