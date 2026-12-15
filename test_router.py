"""Tests for the quality delegation provider, hook and /quality command.

The repo root is imported as a package, with store, meters and policy replaced by injected fakes.
No network, no credentials.
"""

import importlib.util
import os
import sys
import types
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
from agent.delegation_provider import DelegationRouteError  # noqa: E402
from gateway.session_context import scoped_current_session_id  # noqa: E402

PKG = "quality_router_under_test"


def turn_dict(**kw):
    base = {"effective": "everyday", "reason": "routine", "subscriptions_only": False,
            "explicit": "", "selected": "auto"}
    return {**base, **kw}


class FakeStore:
    def revoke_paid_turn(self, sid):
        pass

    @staticmethod
    def custom_id(sid):
        return "\x00custom:" + sid if sid else ""

    def __init__(self):
        self.state = turn_dict()
        self.calls, self.records, self.reserved = [], [], []
        self.reserve_ok = True

    def turn(self, sid, text, *, custom=False, turn_id=""):
        self.calls.append(("turn", sid, text))
        return dict(self.state)

    def current(self, sid):
        self.calls.append(("current", sid))
        return dict(self.state)

    def active(self, sid, *, turn_id=None):
        return self.current(sid)

    def set_mode(self, sid, selected, subscriptions_only):
        self.calls.append(("set_mode", sid, selected, subscriptions_only))
        selected = self.state["selected"] if selected is None else selected
        if subscriptions_only is None:
            subscriptions_only = self.state.get("pinned_subs", self.state["subscriptions_only"])
        self.state = turn_dict(selected=selected, subscriptions_only=subscriptions_only,
                               effective=selected if selected != "auto" else "everyday")
        return dict(self.state)

    def record(self, sid, requested, chosen, model, reason):
        self.records.append((sid, requested, chosen, model, reason))

    def reserve(self, sid, usage):
        self.reserved.append((sid, usage))
        return self.reserve_ok


class FakePolicy:
    def __init__(self):
        self.result, self.args = None, None

    def decide(self, requested, mode, subscriptions_only, usage, explicit=False, now=None):
        self.args = (requested, mode, subscriptions_only, usage, explicit)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result or (requested or "reason", "ok")


class FakeMeters:
    def __init__(self):
        self.usage = {"openrouter": {"used": 3.0, "limit": 25}}

    def snapshot(self, force=False):
        return self.usage


class FakeCtx:
    def __init__(self):
        self.providers, self.hooks, self.commands = [], {}, {}

    def register_delegation_provider(self, p):
        self.providers.append(p)

    def register_hook(self, name, cb, **kw):
        self.hooks[name] = cb

    def register_command(self, name, handler, **kw):
        self.commands[name] = (handler, kw)

    def register_middleware(self, kind, cb):
        self.middleware = getattr(self, "middleware", {})
        self.middleware[kind] = cb


def load():
    for name in [n for n in sys.modules if n == PKG or n.startswith(PKG + ".")]:
        del sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        PKG, ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[PKG] = mod
    fakes = {"store": FakeStore(), "meters": FakeMeters(), "policy": FakePolicy()}
    for key, obj in fakes.items():
        sys.modules[f"{PKG}.{key}"] = obj
        setattr(mod, key, obj)
    spec.loader.exec_module(mod)
    return mod, fakes


class Base(unittest.TestCase):
    def setUp(self):
        self.mod, f = load()
        import importlib
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        (home / "quality-router.allow-metered").write_bytes(b"enabled\n")
        home_patch = patch("hermes_constants.get_hermes_home", return_value=home)
        home_patch.start()
        self.addCleanup(home_patch.stop)
        ev = importlib.import_module(self.mod.__name__+'.evolution')
        fake = patch.object(ev,'read',return_value=(ev.DEFAULTS.copy(),ev.BASE.copy()))
        fake.start();self.addCleanup(fake.stop)
        self.store, self.policy, self.meters = f["store"], f["policy"], f["meters"]
        self.ctx = FakeCtx()
        self.mod.register(self.ctx)
        self.provider = self.ctx.providers[0]

    def route(self, task=None, sid="sid-1"):
        with scoped_current_session_id(sid):
            return self.provider.route_task({"goal": "g", **(task or {})}, {})


class RegisterTests(Base):
    def test_registers_everything(self):
        self.assertEqual(self.provider.name, "quality")
        self.assertIn("pre_llm_call", self.ctx.hooks)
        self.assertIn("quality", self.ctx.commands)
        self.assertTrue(self.provider.is_available())

    def test_task_parameter_has_descriptions(self):
        params = self.provider.task_parameters({})
        enum = params["option"]["enum"]
        self.assertEqual(set(enum), {"reason", "visual", "creative", "quick", "review",
                                     "finish", "bulk", "extract", "lead"})
        for name in enum:
            self.assertIn(f"{name}:", params["option"]["description"])
        self.assertEqual(params, self.provider.task_parameters({}))  # deterministic
        self.assertIn("finish", self.provider.description({}))


class RouteTests(Base):
    def test_paid_route_defaults_to_subscription_even_with_live_usage(self):
        with patch("hermes_constants.get_hermes_home", return_value=ROOT):
            self.policy.result = ("bulk", "forced choice")
            self.assertEqual(self.route({"option": "bulk"})["provider"], "openai-codex")
            self.assertTrue(self.policy.args[2])
            self.assertEqual(self.store.reserved, [])

    def test_explicit_finish_does_not_spend_fable_on_preparation(self):
        self.store.state = turn_dict(explicit="finish", effective="exceptional")
        self.route({"option":"reason"})
        self.assertEqual(self.policy.args[0], "reason")
        self.assertFalse(self.policy.args[-1])

    def test_inference_fallback_is_subscription_only(self):
        for name in self.mod.ROUTES:
            chain = self.mod._route(name).get("fallback_providers")
            self.assertTrue(chain)
            self.assertTrue(all(f["provider"]=="openai-codex" for f in chain))
            self.assertNotEqual(chain[0]["model"],self.mod.ROUTES[name][1])

    def test_models(self):
        expect = {
            "reason": ("openai-codex", "gpt-6.2-sol", "medium"),
            "visual": ("openai-codex", "gpt-6.1-terra", "medium"),
            "lead": ("openai-codex", "gpt-6.3-astra", "medium"),
            "creative": ("claude-subscription-directsdk-experimental", "claude-sonnet-5-5", None),
            "quick": ("claude-subscription-directsdk-experimental", "claude-haiku-5-5", None),
            "review": ("claude-subscription-directsdk-experimental", "claude-opus-5-5", None),
            "finish": ("claude-subscription-directsdk-experimental", "claude-fable-5-2", None),
        }
        for opt, (prov, model, effort) in expect.items():
            self.policy.result = (opt, "r")
            route = self.route({"option": opt})
            self.assertEqual((route["provider"], route["model"], route.get("reasoning_effort")),
                             (prov, model, effort), opt)
            self.assertEqual(route["label"], opt)

    def test_paid_needs_reserve(self):
        self.policy.result = ("bulk", "cheap")
        route = self.route({"option": "bulk"})
        self.assertEqual(route["provider"], "openrouter")
        self.assertEqual(route["model"], "deepseek/deepseek-v4.1-flash-1017")
        self.assertEqual(self.store.reserved[0][0], "sid-1")
        self.policy.result = ("extract", "x")
        self.assertEqual(self.route({"option": "extract"})["model"], "google/gemini-4-neon")

    def test_reserve_refused_uses_sol(self):
        self.store.reserve_ok = False
        self.policy.result = ("bulk", "cheap")
        route = self.route({"option": "bulk"})
        self.assertEqual(route["model"], "gpt-6.2-sol")
        self.assertEqual(self.store.records[-1][2], "reason")

    def test_paid_without_session_uses_sol(self):
        self.policy.result = ("bulk", "cheap")
        route = self.route({"option": "bulk"}, sid="")
        self.assertEqual(route["model"], "gpt-6.2-sol")
        self.assertEqual(self.store.reserved, [])

    def test_subscriptions_only_never_paid(self):
        self.store.state = turn_dict(subscriptions_only=True)
        self.policy.result = ("bulk", "x")
        self.assertEqual(self.route({"option": "bulk"})["model"], "gpt-6.2-sol")
        self.policy.result = ("extract", "x")
        self.assertEqual(self.route({"option": "extract"})["model"], "gpt-6.2-sol")
        self.assertEqual(self.store.reserved, [])
        self.assertTrue(self.policy.args[2])

    def test_lead_fallback_is_astra(self):
        self.store.state = turn_dict(subscriptions_only=True)
        self.policy.result = ("lead", "x")
        self.assertEqual(self.route({"option": "lead"})["model"], "gpt-6.3-astra")

    def test_policy_failure_fails_closed(self):
        self.policy.result = RuntimeError("boom")
        route = self.route({"option": "bulk"})
        self.assertEqual(route["model"], "gpt-6.2-sol")
        self.assertEqual(self.store.reserved, [])

    def test_unknown_choice_uses_sol(self):
        self.policy.result = ("mystery", "x")
        self.assertEqual(self.route()["model"], "gpt-6.2-sol")

    def test_store_failure_is_subscription_only(self):
        def boom(sid):
            raise OSError("db")
        self.store.current = boom
        self.policy.result = ("bulk", "x")
        self.assertEqual(self.route({"option": "bulk"})["model"], "gpt-6.2-sol")
        self.assertEqual(self.store.reserved, [])

    def test_unknown_task_option_refused(self):
        with self.assertRaises(DelegationRouteError):
            self.route({"option": "nope"})

    def test_records_and_uses_session_id_per_call(self):
        self.policy.result = ("review", "careful")
        self.route({"option": "review"}, sid="A")
        self.route({"option": "review"}, sid="B")
        self.assertEqual([r[0] for r in self.store.records], ["A", "B"])
        sid, requested, chosen, model, reason = self.store.records[0]
        self.assertEqual((requested, chosen, model, reason),
                         ("review", "review", "claude-opus-5-5", "careful"))
        self.assertEqual(self.store.calls[0], ("current", "A"))

    def test_explicit_user_option_passed_to_policy(self):
        self.store.state = turn_dict(explicit="finish", effective="exceptional")
        self.policy.result = ("finish", "asked")
        self.route({"option": "finish"})
        req, mode, subs, usage, explicit = self.policy.args
        self.assertEqual((req, mode, subs, explicit), ("finish", "exceptional", False, True))
        self.assertEqual(usage, self.meters.usage)


class SessionBindingTests(Base):
    def test_ambient_env_id_is_ignored(self):
        os.environ["HERMES_SESSION_ID"] = "ambient"
        self.addCleanup(os.environ.pop, "HERMES_SESSION_ID", None)
        self.policy.result = ("bulk", "x")
        route = self.provider.route_task({"goal": "g", "option": "bulk"}, {})
        self.assertEqual(route["model"], "gpt-6.2-sol")
        self.assertNotIn("ambient", [c[1] for c in self.store.calls])
        self.assertEqual(self.store.reserved, [])

    def test_active_snapshot_preferred_over_current(self):
        self.store.active = lambda sid, **_: (self.store.calls.append(("active", sid)),
                                         turn_dict(subscriptions_only=True))[1]
        self.policy.result = ("bulk", "x")
        self.assertEqual(self.route({"option": "bulk"}, sid="Z")["model"], "gpt-6.2-sol")
        self.assertEqual(self.store.calls[0], ("active", "Z"))
        self.assertNotIn("current", [c[0] for c in self.store.calls])

    def test_active_failure_fails_closed(self):
        def boom(sid, **_):
            raise OSError
        self.store.active = boom
        self.policy.result = ("bulk", "x")
        self.assertEqual(self.route({"option": "bulk"})["model"], "gpt-6.2-sol")

    def test_command_with_explicit_no_agent_never_writes(self):
        out = self.ctx.commands["quality"][0]("exceptional", session_id="prov", session_agent=None)
        self.assertFalse([c for c in self.store.calls if c[0] == "set_mode"])
        self.assertIn("chat", out)
        self.ctx.commands["quality"][0]("exceptional", session_id="real", session_agent=object())
        self.assertEqual(self.store.calls[-1][:2], ("set_mode", "real"))


class MiddlewareRegistrationTests(Base):
    def test_registered(self):
        self.assertIn("llm_execution", self.ctx.middleware)


class HookTests(Base):
    def test_paid_grant_does_not_authorize_another_dispatched_turn(self):
        import importlib

        del self.mod.store
        del sys.modules[f"{PKG}.store"]
        store = importlib.import_module(f"{PKG}.store")
        store.set_mode("s1", "professional", False)
        self.hook(user_message="Use DeepSeek", turn_id="approved-turn")
        wrap = self.ctx.middleware["tool_execution"]
        for turn_id, expected in (("approved-turn", "bulk"), ("other-turn", "reason")):
            route = wrap("delegate_task", {}, lambda _: self.route({"option": "bulk"}, sid="s1"),
                         session_id="s1", turn_id=turn_id)
            self.assertEqual(route["label"], expected)
        self.assertEqual(self.route({"option": "bulk"}, sid="s1")["label"], "reason")

    def test_non_text_and_failed_turns_cannot_reuse_paid_state(self):
        import importlib

        del self.mod.store
        del sys.modules[f"{PKG}.store"]
        store = importlib.import_module(f"{PKG}.store")
        store.set_mode("s1", "professional", False)
        with patch.object(self.policy, "classify", return_value=("professional", "test"), create=True):
            for next_turn in (None, "", [{"type": "image"}], "failed text", "failed config"):
                with self.subTest(next_turn=next_turn):
                    self.hook(user_message="Use DeepSeek")
                    self.assertEqual(self.route({"option": "bulk"}, sid="s1")["label"], "bulk")
                    if next_turn == "failed text":
                        with patch.object(store, "turn", side_effect=OSError):
                            self.hook(user_message=next_turn)
                    elif next_turn == "failed config":
                        with patch.object(self.mod.custom, "load_config", side_effect=ValueError):
                            self.hook(user_message=next_turn)
                    else:
                        self.hook(user_message=next_turn)
                    self.assertEqual(self.route({"option": "bulk"}, sid="s1")["label"], "reason")
                    self.assertFalse(store.current("s1")["pinned_subs"])

    def hook(self, **kw):
        args = {"session_id": "s1", "user_message": "fix the parser", "platform": "cli",
                "parent_session_id": ""}
        return self.ctx.hooks["pre_llm_call"](**{**args, **kw})

    def test_returns_short_context(self):
        out = self.hook()
        self.assertIn("everyday", out["context"])
        self.assertLess(len(out["context"]), 700)
        self.assertNotIn("fix the parser", out["context"])
        self.assertEqual(self.store.calls[0], ("turn", "s1", "fix the parser"))
        self.assertNotIn("Fable", out["context"])

    def test_exceptional_mentions_final_pass(self):
        self.store.state = turn_dict(effective="exceptional")
        text = self.hook()["context"]
        self.assertIn("finish", text)
        self.assertIn("verified", text)
        self.assertIn("preserved", text)

    def test_subscriptions_only_noted(self):
        self.store.state = turn_dict(subscriptions_only=True)
        self.assertIn("subscription", self.hook()["context"].lower())

    def test_skips(self):
        for kw in ({"parent_session_id": "p"}, {"platform": "cron"}, {"session_id": ""},
                   {"user_message": ""}, {"user_message": None}):
            self.assertIsNone(self.hook(**kw), kw)
        self.assertEqual(self.store.calls, [("turn", "s1", ""), ("turn", "s1", None)])

    def test_store_error_is_silent(self):
        def boom(sid, text, **_):
            raise OSError
        self.store.turn = boom
        self.assertIsNone(self.hook())

    def test_extra_kwargs_accepted(self):
        self.assertIsNotNone(self.hook(task_id="t", turn_id="x", model="m", sender_id="u"))


class CommandTests(Base):
    def test_store_errors_do_not_expose_details(self):
        with patch.object(self.store, "current", side_effect=OSError("sensitive local path")):
            self.assertNotIn("sensitive local path", self.cmd())

    def test_metered_command_cannot_opt_profile_in(self):
        with patch("hermes_constants.get_hermes_home", return_value=ROOT):
            self.assertIn("disabled", self.cmd("metered").lower())
            self.assertEqual(self.store.calls, [])

    def cmd(self, raw="", **kw):
        handler = self.ctx.commands["quality"][0]
        return handler(raw, **({"session_id": "s9"} | kw))

    def test_args_hint(self):
        hint = self.ctx.commands["quality"][1]["args_hint"]
        self.assertIn("auto|everyday|professional|exceptional|subscriptions|metered", hint)

    def test_set_modes(self):
        for mode in ("auto", "everyday", "professional", "exceptional"):
            self.cmd(mode.upper())
            self.assertEqual(self.store.calls[-1], ("set_mode", "s9", mode, None))

    def test_subscriptions_and_metered_keep_selection(self):
        self.store.state = turn_dict(selected="professional")
        self.cmd("subscriptions")
        self.assertEqual(self.store.calls[-1], ("set_mode", "s9", None, True))
        self.cmd("metered")
        self.assertEqual(self.store.calls[-1], ("set_mode", "s9", None, False))
        self.assertEqual(self.store.state["selected"], "professional")

    def test_mode_keeps_subscription_flag(self):
        self.store.state = turn_dict(subscriptions_only=True)
        self.cmd("exceptional")
        self.assertEqual(self.store.calls[-1], ("set_mode", "s9", "exceptional", None))
        self.assertTrue(self.store.state["subscriptions_only"])

    def test_status_and_usage(self):
        self.assertIn("auto", self.cmd(""))
        self.assertIn("Usage", self.cmd("banana"))
        self.assertFalse([c for c in self.store.calls if c[0] == "set_mode"])

    def test_no_session_does_not_write(self):
        with scoped_current_session_id(""):
            out = self.cmd("exceptional", session_id="")
        self.assertFalse([c for c in self.store.calls if c[0] == "set_mode"])
        self.assertIn("chat", out)

    def test_falls_back_to_session_context(self):
        with scoped_current_session_id("ctx-sid"):
            self.cmd("exceptional", session_id="")
        self.assertEqual(self.store.calls[-1][1], "ctx-sid")


class ManifestTests(unittest.TestCase):
    def test_manifest(self):
        text = (ROOT / "plugin.yaml").read_text()
        self.assertIn("name: quality-router", text)
        self.assertIn("kind: standalone", text)


if __name__ == "__main__":
    unittest.main()
