"""Custom routing contracts, with no live credentials or inference."""

import importlib
import os
from unittest.mock import patch

from test_router import Base, DelegationRouteError, turn_dict


def worker(provider="custom:my-server", model="work/model:v2", billing="local", **extra):
    return dict(provider=provider, model=model, billing=billing, **extra)


def deleg(routes, **settings):
    return {"backends": {"quality": {"routes": routes, **settings}},
            "fallback_providers": [{"provider": "openai-codex", "model": "never"}]}


class CustomRoutingTests(Base):
    def test_openrouter_cannot_be_declared_non_metered(self):
        for provider in ("openrouter", "OpenRouter", "openai"):
            for billing in ("subscription", "local"):
                with self.subTest(provider=provider, billing=billing):
                    with self.assertRaisesRegex(DelegationRouteError, "metered"):
                        self.run_route(deleg({"reason": worker(provider, "vendor/model", billing)}))

    def run_route(self, config, option=None, sid="chat"):
        from gateway.session_context import scoped_current_session_id

        with scoped_current_session_id(sid), patch.object(
            self.meters, "snapshot", side_effect=AssertionError("no quota probes")
        ) as snapshot:
            try:
                return self.provider.route_task({"option": option}, config)
            finally:
                snapshot.assert_not_called()
                self.assertIsNone(self.policy.args)
                self.assertFalse(self.store.reserved)

    def test_native_named_route_does_not_inherit_fallback_or_send_keys(self):
        config = deleg({"reason": worker(reasoning_effort="high"), "visual": worker("google", "vision-4", "subscription")})
        self.assertEqual(self.run_route(config), {
            "provider": "custom:my-server", "model": "work/model:v2", "reasoning_effort": "high",
            "label": "reason", "fallback_providers": [],
        })
        self.assertEqual(self.run_route(config, "visual")["model"], "vision-4")
        self.assertEqual(self.run_route(config, "finish")["label"], "reason")
        self.assertEqual(self.store.records[-1][1:4], ("finish", "reason", "work/model:v2"))

    def test_all_roles_obey_billing_not_stock_role_names(self):
        for role in self.mod.ROUTES:
            if role == "reason":
                continue
            with self.subTest(role=role):
                config = deleg({"reason": worker(), role: worker("openrouter", "my/paid-model", "metered")}, allow_metered=True)
                self.assertEqual(self.run_route(config, role), {
                    "provider": "openrouter", "model": "my/paid-model", "label": role, "fallback_providers": [],
                })
                self.store.state = turn_dict(subscriptions_only=True)
                self.assertEqual(self.run_route(config, role)["label"], "reason")
                self.store.state = turn_dict()
                self.assertEqual(self.run_route(config, role, sid="")["label"], "reason")
        config = deleg({"reason": worker(), "bulk": worker(model="free/local")})
        self.assertEqual(self.run_route(config, "bulk")["model"], "free/local")

    def test_legacy_marker_does_not_enable_custom_metering(self):
        self.assertTrue(self.mod.metered_enabled())  # Base supplies the stock marker
        config = deleg({"reason": worker(), "quick": worker("gemini", "flash", "metered")})
        self.assertEqual(self.run_route(config, "quick")["label"], "reason")

    def test_metered_reason_can_run_only_with_profile_and_chat_permission(self):
        config = deleg({"reason": worker("openrouter", "vendor/model", "metered")}, allow_metered=True)
        self.assertEqual(self.run_route(config, "finish")["model"], "vendor/model")
        self.store.state = turn_dict(subscriptions_only=True)
        with self.assertRaisesRegex(DelegationRouteError, "metered"):
            self.run_route(config)
        self.store.state = turn_dict()
        with self.assertRaisesRegex(DelegationRouteError, "metered"):
            self.run_route(deleg({"reason": worker("openrouter", "vendor/model", "metered")}))

    def test_scoped_chat_is_trusted_even_when_cli_also_exports_its_id(self):
        config = deleg({"reason": worker("openrouter", "vendor/model", "metered")}, allow_metered=True)
        with patch.dict(os.environ, {"HERMES_SESSION_ID": "cli-chat"}):
            wrap = self.ctx.middleware["tool_execution"]
            args = {"tasks": []}
            def dispatch(payload):
                self.assertIs(payload, args)
                return self.run_route(config, sid="cli-chat")
            route = wrap(tool_name="delegate_task", args=args, next_call=dispatch, session_id="cli-chat")
            self.assertEqual(route["model"], "vendor/model")
            # The same exported ID is insufficient after the tool call returns.
            with self.assertRaisesRegex(DelegationRouteError, "metered"):
                self.provider.route_task({}, config)
            with self.assertRaisesRegex(DelegationRouteError, "metered"):
                self.run_route(config, sid="")

    def test_explicit_incomplete_config_never_uses_stock(self):
        for settings in ({}, {"allow_metered": False}, {"route": {}}):
            with self.assertRaises(DelegationRouteError):
                self.provider.route_task({}, {"backends": {"quality": settings}})

    def test_invalid_config_fails_closed_without_echoing_secrets(self):
        bad = [None, [], {}, {"quick": worker()}, {"Reason": worker()},
               {"reason": worker(), "mystery": worker()}, {"reason": None},
               {"reason": worker(base_url="https://example.invalid/v1")},
               {"reason": worker(api_key="do-not-echo")}, {"reason": worker(fallback_providers=[])},
               {"reason": worker(provider="auto")}, {"reason": worker(provider="https://example.com/v1")},
               {"reason": worker(model="bad\noutput")}, {"reason": worker(billing="paid")},
               {"reason": worker(billing={})}, {"reason": worker(reasoning_effort="extreme")},
               {"reason": worker(reasoning_effort=True)}]
        for routes in bad:
            with self.subTest(routes=routes):
                with self.assertRaises(DelegationRouteError) as ctx:
                    self.run_route(deleg(routes))
                self.assertNotIn("do-not-echo", str(ctx.exception))
        with self.assertRaisesRegex(DelegationRouteError, "allow_metered"):
            self.run_route(deleg({"reason": worker()}, allow_metered="true"))

    def test_hermes_resolves_credentials_for_the_named_route_only(self):
        from agent.subagents.routes import _route_to_task_route
        from hermes_cli.runtime_provider import frozen_runtime_config

        config = deleg({"reason": worker()})
        route = self.run_route(config)
        endpoint = "http://127.0.0.1:8000/v1"
        profile = {"model": {"provider": "openai-codex", "default": "parent-model"},
                   "providers": {"my-server": {"base_url": endpoint, "model": "other-model"}}}
        with frozen_runtime_config(profile):
            child = _route_to_task_route(route, None, {}, config, "quality")
        self.assertEqual(child.creds["provider"], "custom:my-server")
        self.assertEqual(child.creds["base_url"], endpoint)
        self.assertEqual(child.creds["model"], "work/model:v2")
        self.assertEqual(child.routing_cfg["fallback_providers"], [])

    def test_unknown_provider_is_refused_by_hermes_without_substituting_a_model(self):
        from agent.subagents.routes import _route_to_task_route
        from hermes_cli.runtime_provider import frozen_runtime_config

        config = deleg({"reason": worker("custom:missing")})
        route = self.run_route(config)
        with frozen_runtime_config({}), self.assertRaisesRegex(ValueError, "Cannot resolve delegation provider"):
            _route_to_task_route(route, None, {}, config, "quality")


class CustomSurfacesTests(Base):
    def profile(self, config):
        return patch("hermes_cli.config.load_config_readonly", return_value={"delegation": config})

    def real_store(self):
        # Don't replace the module's fakes in sys.modules (other tests load the same test package).
        import policy
        import store
        from hermes_constants import get_hermes_home

        for p in (patch.object(self.mod, "store", store),
                  patch.object(store, "get_hermes_home", get_hermes_home),
                  patch.object(store, "_policy", return_value=policy)):
            p.start()
            self.addCleanup(p.stop)
        return store

    def test_explicit_worker_matching_uses_roles_not_stock_model_names(self):
        store = self.real_store()
        routes = {"reason": worker(), "finish": worker(model="my-finish")}
        hook = self.ctx.hooks["pre_llm_call"]
        with self.profile(deleg(routes)):
            hook(session_id="chat", user_message="Use Fable.")
            self.assertEqual(store.active(store.custom_id("chat"))["explicit"], "")
            self.assertEqual(store.active(store.custom_id("chat"))["effective"], "everyday")
            hook(session_id="chat", user_message="Use the finish role.")
            self.assertEqual(store.active(store.custom_id("chat"))["explicit"], "finish")
            self.assertEqual(store.active(store.custom_id("chat"))["effective"], "exceptional")

    def test_openrouter_only_profile_onboards_existing_chat(self):
        store = self.real_store()
        config = deleg({"reason": worker("openrouter", "my/model", "metered")}, allow_metered=True)
        cmd = self.ctx.commands["quality"][0]
        hook = self.ctx.hooks["pre_llm_call"]
        from gateway.session_context import scoped_current_session_id

        with self.profile(config), scoped_current_session_id("chat"):
            self.assertIn("No eligible", hook(session_id="chat", user_message="Build a plugin.")["context"])
            with self.assertRaises(DelegationRouteError):
                self.provider.route_task({}, config)
            self.assertIn("metered allowed", cmd("metered", session_id="chat", session_agent=object()))
            self.assertTrue(store.active(store.custom_id("chat"))["subscriptions_only"])  # changes next user turn
            self.assertIn("does not cap", hook(session_id="chat", user_message="Build a plugin.")["context"])
            self.assertEqual(self.provider.route_task({}, config)["model"], "my/model")
            hook(session_id="chat", user_message="Subscriptions only.")
            with self.assertRaises(DelegationRouteError):
                self.provider.route_task({}, config)

    def test_stock_metered_consent_never_transfers_to_custom(self):
        from gateway.session_context import scoped_current_session_id
        store = self.real_store()
        store.set_mode("chat", "auto", False)
        store.turn("chat", "Existing permission for stock")
        config = deleg({"reason": worker("openrouter", "my/model", "metered")}, allow_metered=True)
        with self.profile(config), scoped_current_session_id("chat"):
            with self.assertRaises(DelegationRouteError):
                self.provider.route_task({}, config)
            self.ctx.hooks["pre_llm_call"](session_id="chat", user_message="Fix this bug")
            with self.assertRaises(DelegationRouteError):
                self.provider.route_task({}, config)
            self.assertIn("no eligible", self.ctx.commands["quality"][0]("", session_id="chat"))

    def test_interpolated_model_never_reaches_metadata_or_route(self):
        for ref in ("${EXAMPLE_API_KEY}", "vendor/${env:EXAMPLE_API_KEY}"):
            raw = deleg({"reason": worker(model=ref)})
            resolved = deleg({"reason": worker(model="private-value")})
            with patch("hermes_cli.config.read_raw_config_readonly", return_value={"delegation": raw}), self.profile(resolved):
                with self.assertRaises(ValueError):
                    self.mod.custom.dashboard_info()
                with self.assertRaises(DelegationRouteError):
                    self.provider.route_task({}, resolved)
                self.assertEqual(self.store.records, [])

    def test_dashboard_contract(self):
        custom = importlib.import_module(self.mod.__name__ + ".custom")
        with self.profile({}):
            self.assertIsNone(custom.dashboard_info())
        with self.profile(deleg({"reason": worker(), "quick": worker("openrouter", "vendor/model", "metered")}, allow_metered=True)):
            self.assertEqual(custom.dashboard_info(), {"metered_enabled": True,
                                                        "roles": {"reason": "work/model:v2", "quick": "vendor/model"}})
        with self.profile(deleg({})), self.assertRaises(ValueError):
            custom.dashboard_info()

    def test_command_opt_in_works_without_stock_marker_or_quota_probes(self):
        cmd = self.ctx.commands["quality"][0]
        routes = {"reason": worker("openrouter", "my/model", "metered")}
        with self.profile(deleg(routes)), patch.object(self.mod, "metered_enabled", side_effect=AssertionError):
            self.assertIn("disabled", cmd("metered", session_id="chat"))
            self.assertEqual(self.store.calls, [])
        with self.profile(deleg(routes, allow_metered=True)), patch.object(self.mod, "metered_enabled", side_effect=AssertionError):
            self.assertIn("metered allowed", cmd("metered", session_id="chat"))
            self.assertEqual(self.store.calls[-1], ("set_mode", self.store.custom_id("chat"), None, False))
            self.assertIn("subscriptions only", cmd("subscriptions", session_id="chat"))
            self.assertIn("no eligible", cmd("", session_id="chat"))

    def test_hints_and_role_descriptions_match_custom_eligibility(self):
        config = deleg({"reason": worker(), "visual": worker(), "quick": worker("gemini", "flash", "metered"),
                        "finish": worker("openrouter", "my/finish", "metered")}, allow_metered=True)
        self.store.state = turn_dict(effective="exceptional", subscriptions_only=True, explicit="quick")
        with self.profile(config):
            hint = self.ctx.hooks["pre_llm_call"](session_id="chat", user_message="A flagship pitch")["context"]
        self.assertIn("visual", hint)
        self.assertIn("subscriptions only", hint.lower())
        for text in ("Requested specialist", "`finish`", "OpenRouter", "Sol", "Fable"):
            self.assertNotIn(text, hint)
        desc = self.provider.task_parameters(config)["option"]["description"]
        for text in ("OpenRouter", "Sol", "Fable", "Astra", "Weekly-tested"):
            self.assertNotIn(text, desc)