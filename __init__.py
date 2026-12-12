"""Quality router: delegation backend ``quality``, a ``pre_llm_call`` hint and ``/quality``.

Policy, state and meters live in sibling modules (``policy``, ``store``, ``meters``), imported
lazily. Session identity always comes
from the hook's ``session_id`` or the gateway session context at call time, never from globals.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping

logger = logging.getLogger(__name__)

BACKEND = "quality"
PARAMETER = "option"
MODES = ("auto", "everyday", "professional", "exceptional")
USAGE = "Usage: /quality [auto|everyday|professional|exceptional|subscriptions|metered]"
CODEX, CLAUDE, OPENROUTER = "openai-codex", "claude-subscription-directsdk-experimental", "openrouter"
FALLBACK = "reason"

# option: (provider, model, reasoning effort, description). Only openrouter spends money.
ROUTES = {
    "reason": (CODEX, "gpt-6.2-sol", "medium", "Default thinker: analysis, planning, debugging, code changes."),
    "visual": (CODEX, "gpt-6.1-terra", "medium", "Screenshots, UI, layout and other visual checks."),
    "creative": (CLAUDE, "claude-sonnet-5-5", None, "Writing, naming, copy and open-ended ideas."),
    "quick": (CLAUDE, "claude-haiku-5-5", None, "Small, fast lookups and trivial edits."),
    "review": (CLAUDE, "claude-opus-5-5", None, "Careful second-opinion review of finished work."),
    "finish": (CLAUDE, "claude-fable-5-2", None, "Fable 5.2: exceptional concepts and final prose from a short brief. No routine research."),
    "bulk": (OPENROUTER, "deepseek/deepseek-v4.1-flash-1017", None, "Weekly-tested model for high-volume public text work. Metered, no private inputs."),
    "extract": (OPENROUTER, "google/gemini-4-neon", None, "Weekly-tested model for bounded, complex public extraction only. Metered; prefer bulk."),
    "lead": (CODEX, "gpt-6.3-astra", "medium", "Astra independent technical judgement when Sol is insufficient."),
}


def _mods():
    from . import meters, policy, store
    return store, meters, policy


def metered_enabled() -> bool:
    from .spend import metered_enabled as enabled

    return enabled()


def _session_id() -> str:
    try:
        import os
        from gateway.session_context import get_session_env
        # Ignore ambiguous process-wide IDs rather than inherit a chat's spend permission.
        ambient = os.getenv("HERMES_SESSION_ID")
        sid = get_session_env("HERMES_SESSION_ID")
        return str(sid) if sid and sid not in (ambient, os.getenv("HERMES_SESSION_ID")) else ""
    except Exception:
        return ""


def _route(option: str, named: bool = False) -> dict[str, Any]:
    provider, model, effort, _ = ROUTES[option]
    if provider == OPENROUTER:
        from .evolution import read
        roles, prices = read()
        model = (model if model in prices else None) if named else roles.get(option)
        if not model:
            return _route(FALLBACK)
    route = {"provider": provider, "model": model, "label": option}
    if provider == OPENROUTER:
        # Per-child transport kwarg. The middleware consumes it before the SDK call.
        route["request_overrides"] = {"_quality_router_worker": model}
    if effort:
        route["reasoning_effort"] = effort
    fallback = "lead" if option == "reason" else "reason"
    route["fallback_providers"] = [{"provider": CODEX, "model": ROUTES[fallback][1]}]
    return route


def _is_paid(option: str) -> bool:
    return ROUTES[option][0] == OPENROUTER


def _provider_class():
    from agent.delegation_provider import DelegationProvider, DelegationRouteError

    class QualityDelegationProvider(DelegationProvider):
        @property
        def name(self) -> str:
            return BACKEND

        @property
        def display_name(self) -> str:
            return "Quality router"

        @property
        def summary(self) -> str:
            return "Use subscription models first, with optional metered workers for bulk tasks."

        def task_parameters(self, config: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
            lines = ["Which model runs this subagent. Omit for the usual route.",
                     *(f"{name}: {info[3]}" for name, info in ROUTES.items())]
            return {PARAMETER: {"type": "string", "enum": list(ROUTES), "description": "\n".join(lines)}}

        def description(self, config: Mapping[str, Any]) -> str:
            return ("Set `option` per task. For exceptional work, finish with a `finish` task that "
                    "verifies the result, and keep what it verified.")

        def route_task(self, task: Mapping[str, Any], config: Mapping[str, Any]) -> dict[str, Any]:
            asked = str(task.get(PARAMETER) or "")
            if asked and asked not in ROUTES:
                raise DelegationRouteError(f"Unknown option {asked!r}; use one of: {', '.join(ROUTES)}.")
            sid = _session_id()
            store, meters, policy = _mods()
            try:
                state = (getattr(store, "active", None) or store.current)(sid)  # immutable turn snapshot
            except Exception:
                logger.warning("quality: store unavailable; subscriptions only", exc_info=True)
                state = {"effective": "everyday", "subscriptions_only": True, "explicit": ""}
            subs = bool(state.get("subscriptions_only")) or not sid or not metered_enabled()
            explicit = state.get("explicit") or ""
            requested = asked or explicit or FALLBACK
            try:
                usage = meters.snapshot() or {}
                chosen, reason = policy.decide(requested, state.get("effective") or "everyday", subs, usage,
                                               explicit=bool(explicit and explicit == requested))
            except Exception:
                logger.warning("quality: policy failed; using the subscription default", exc_info=True)
                usage, chosen, reason = {}, FALLBACK, "Policy unavailable; used the default subscription model."
            if chosen not in ROUTES:
                chosen, reason = FALLBACK, "Unknown route; used the default subscription model."
            if _is_paid(chosen):
                ok = False
                if not subs and metered_enabled():
                    try:
                        ok = store.reserve(sid, usage) is True
                    except Exception:
                        ok = False
                if not ok:
                    chosen, reason = FALLBACK, "Paid route unavailable; used the default subscription model."
            if subs and _is_paid(chosen):  # belt and braces: never paid when subscriptions only
                chosen = FALLBACK
            route = _route(chosen, named=explicit == chosen)
            if chosen != route['label']:
                chosen, reason = route['label'], 'No current, priced OpenRouter route. Using Sol.'
            try:
                store.record(sid, requested, chosen, route["model"], reason)
            except Exception:
                logger.warning("quality: could not record route", exc_info=True)
            return route

    return QualityDelegationProvider


def _pre_llm_call(session_id: str = "", user_message: Any = None, platform: str = "",
                  parent_session_id: str = "", **_: Any):
    if not session_id or parent_session_id or str(platform or "").lower() == "cron":
        return None
    if not isinstance(user_message, str) or not user_message.strip():
        return None
    try:
        store, _m, _p = _mods()
        state = store.turn(session_id, user_message)
    except Exception:
        logger.debug("quality: turn hook skipped", exc_info=True)
        return None
    level = state.get("effective") or "everyday"
    parts = [f"Quality mode: {level} ({state.get('reason') or 'auto'}).",
             "Delegate only substantial work, choosing delegate_task option by task (reason, visual, "
             "creative, quick, review, lead); skip delegation for simple work."]
    subs = state.get("subscriptions_only") or not metered_enabled()
    if state.get("explicit") in ROUTES and not (subs and _is_paid(state["explicit"])):
        parts.append(f"Requested specialist: delegate the relevant deliverable to option {state['explicit']}.")
    if level == "exceptional" and state.get("explicit") in (None, "", "finish"):
        parts.append("For a substantial deliverable, send one compact evidence brief to `finish` for final original output, not tools or prep. Keep its verified wording preserved. Check actual model before crediting Fable.")
    elif level == "professional":
        parts.append("Offload implementation to reason. Use review for an independent critique when material. Test the result.")
    if subs:
        parts.append("Subscriptions only: no paid options (bulk, extract).")
    else:
        parts.append("bulk and extract incur charges. Use only for bounded, public text.")
    return {"context": " ".join(parts)}


def _status(state: Mapping[str, Any]) -> str:
    subs = "subscriptions only" if state.get("subscriptions_only") or not metered_enabled() else "metered allowed"
    return (f"Quality: {state.get('selected') or 'auto'} (now {state.get('effective') or 'everyday'}), "
            f"{subs}.")


_UNSET = object()


def _command(raw_args: str = "", session_id: str = "", session_agent: Any = _UNSET, **_: Any) -> str:
    sid = session_id or _session_id()
    word = (raw_args or "").strip().lower()
    if word and word not in MODES + ("subscriptions", "metered"):
        return USAGE
    if not sid or (word and session_agent is None):  # explicit no agent: the id is provisional
        return "Open a chat first: /quality applies to one chat."
    if word == "metered" and not metered_enabled():
        return "Metered routing is disabled for this profile. Only a local operator can enable it."
    store, _m, _p = _mods()
    try:
        state = store.current(sid)
        if not word:
            return f"{_status(state)}\n{USAGE}"
        selected = word if word in MODES else (state.get("selected") or "auto")
        subs = bool(state.get("pinned_subs", state.get("subscriptions_only"))) if word in MODES else word == "subscriptions"
        return _status(store.set_mode(sid, selected, subs)) + " Applies from your next message."
    except Exception as exc:
        return f"Quality not changed: {exc}"


def register(ctx) -> None:
    if not callable(getattr(ctx, "register_middleware", None)):
        logger.warning("quality-router needs Hermes llm_execution middleware support.")
        return
    try:
        provider = _provider_class()()
    except ModuleNotFoundError as exc:
        if exc.name != "agent.delegation_provider":
            raise
        logger.warning("quality-router needs a Hermes core with pluggable delegation providers.")
        return
    from . import budget
    ctx.register_middleware("llm_execution", budget.guard)
    ctx.register_delegation_provider(provider)
    ctx.register_hook("pre_llm_call", _pre_llm_call)
    ctx.register_command("quality", _command,
                         description="Show or set this chat's quality mode (applies next message)",
                         args_hint="[auto|everyday|professional|exceptional|subscriptions|metered]")
