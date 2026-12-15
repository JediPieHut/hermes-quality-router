"""Quality router: delegation backend ``quality``, a ``pre_llm_call`` hint and ``/quality``.

Policy, state and meters live in sibling modules (``policy``, ``store``, ``meters``), imported
lazily. Session identity always comes
from the hook's ``session_id`` or the gateway session context at call time, never from globals.
"""

from __future__ import annotations

from contextvars import ContextVar
import logging
from typing import Any, Mapping

from . import custom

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
    "finish": (CLAUDE, "claude-fable-5-2", None, "Exceptional concepts and final prose from a short brief. No routine research."),
    "bulk": (OPENROUTER, "deepseek/deepseek-v4.1-flash-1017", None, "High-volume public text work; no private inputs."),
    "extract": (OPENROUTER, "google/gemini-4-neon", None, "Bounded, complex public extraction; prefer bulk for simpler work."),
    "lead": (CODEX, "gpt-6.3-astra", "medium", "Independent technical judgment when the default route is insufficient."),
}


def metered_enabled() -> bool:
    from .spend import metered_enabled as enabled

    return enabled()


# CLI sessions may also export their ID process-wide. Only trust that value
# when the tool call itself supplies it, not in an unrelated worker thread.
_dispatch_id = ContextVar("quality_router_dispatch", default=None)
_dispatch_turn_id = ContextVar("quality_router_dispatch_turn", default="")


def _scope_dispatch(tool_name, args, next_call, session_id="", turn_id="", **_):
    if tool_name != "delegate_task":
        return next_call(args)
    token = _dispatch_id.set(session_id or "")
    turn_token = _dispatch_turn_id.set(turn_id or "")
    try:
        return next_call(args)
    finally:
        _dispatch_turn_id.reset(turn_token)
        _dispatch_id.reset(token)


def _session_id() -> str:
    dispatch = _dispatch_id.get()
    if dispatch is not None:
        return dispatch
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


def _record(store, sid, requested, route, reason):
    try:
        store.record(sid, requested, route["label"], route["model"], reason)
    except Exception:
        logger.warning("quality: could not record route", exc_info=True)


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
            return "Match worker roles to the task, with per-chat controls for metered routes."

        def task_parameters(self, config: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
            lines = ["Which worker role runs this subagent. Omit for the usual route.",
                     *(f"{name}: {info[3]}" for name, info in ROUTES.items())]
            return {PARAMETER: {"type": "string", "enum": list(ROUTES), "description": "\n".join(lines)}}

        def description(self, config: Mapping[str, Any]) -> str:
            return ("Set `option` per task. For exceptional work, use the `finish` role if eligible "
                    "for a final pass, and preserve what it verified.")

        def route_task(self, task: Mapping[str, Any], config: Mapping[str, Any]) -> dict[str, Any]:
            from . import store

            asked = str(task.get(PARAMETER) or "")
            if asked and asked not in ROUTES:
                raise DelegationRouteError(f"Unknown option {asked!r}. Choose one of: {', '.join(ROUTES)}.")
            try:
                configured = custom.parse(config)
            except ValueError as exc:
                raise DelegationRouteError(str(exc)) from exc
            sid = _session_id()
            if configured is not None:
                sid = store.custom_id(sid)
            try:
                state = store.active(sid, turn_id=_dispatch_turn_id.get())
            except Exception:
                logger.warning("quality: store unavailable; subscriptions only", exc_info=True)
                state = {"effective": "everyday", "subscriptions_only": True, "explicit": ""}
            explicit = state.get("explicit") or ""
            requested = asked or explicit or FALLBACK
            if configured is not None:
                eligible = configured.eligible(subscriptions_only=bool(state.get("subscriptions_only")) or not sid)
                if requested in eligible:
                    chosen, reason = requested, "Used the configured worker."
                elif FALLBACK in eligible:
                    chosen = FALLBACK
                    unavailable = ("metered and not allowed in this chat" if requested in configured.roles
                                   else "not configured")
                    reason = f"The requested worker is {unavailable}. Used the configured reason worker instead."
                else:
                    raise DelegationRouteError(
                        "No eligible worker for this request: the configured reason route is metered. "
                        "Choose an eligible role, configure a non-metered reason route, or enable metered routing "
                        "both for this profile (delegation.backends.quality.allow_metered: true) and this chat (/quality metered)."
                    )
                route = eligible[chosen].route(chosen)
                _record(store, sid, requested, route, reason)
                return route

            from . import meters, policy

            subs = bool(state.get("subscriptions_only")) or not sid or not metered_enabled()
            try:
                usage = meters.snapshot() or {}
                chosen, reason = policy.decide(requested, state.get("effective") or "everyday", subs, usage,
                                               explicit=bool(explicit and explicit == requested))
            except Exception:
                logger.warning("quality: policy failed; using the subscription default", exc_info=True)
                usage, chosen, reason = {}, FALLBACK, "Routing policy unavailable. Used the default subscription model."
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
            _record(store, sid, requested, route, reason)
            return route

    return QualityDelegationProvider


def _pre_llm_call(session_id: str = "", user_message: Any = None, platform: str = "",
                  parent_session_id: str = "", turn_id: str = "", **_: Any):
    if not session_id or parent_session_id or str(platform or "").lower() == "cron":
        return None
    from . import store

    store.revoke_paid_turn(session_id)
    store.revoke_paid_turn(store.custom_id(session_id))
    try:
        configured = custom.load_config()
    except ValueError as exc:
        logger.warning("quality: %s", exc)
        return {"context": "Quality worker configuration is invalid. Do not delegate until it is fixed."}
    try:
        is_custom = configured is not None
        sid = store.custom_id(session_id) if is_custom else session_id
        state = store.turn(sid, user_message, custom=is_custom, turn_id=turn_id)
    except Exception:
        logger.debug("quality: turn hook skipped", exc_info=True)
        return None
    if not isinstance(user_message, str) or not user_message.strip():
        return None
    level = state.get("effective") or "everyday"
    if configured is not None:
        return {"context": _custom_hint(configured, state, level)}
    parts = [f"Quality mode: {level} ({state.get('reason') or 'auto'}).",
             "Delegate only substantial work, choosing delegate_task option by task (reason, visual, "
             "creative, quick, review, lead); skip delegation for simple work."]
    subs = state.get("subscriptions_only") or not metered_enabled()
    if state.get("explicit") in ROUTES and not (subs and _is_paid(state["explicit"])):
        parts.append(f"Requested specialist: delegate the relevant deliverable to option {state['explicit']}.")
    if level == "exceptional" and state.get("explicit") in (None, "", "finish"):
        parts.append("For a substantial deliverable, send one compact evidence brief to `finish` for final original output, not tools or prep. Keep its verified wording preserved. Check which worker actually ran.")
    elif level == "professional":
        parts.append("Offload implementation to reason. Use review for an independent critique when material. Test the result.")
    if subs:
        parts.append("Subscriptions only: no paid options (bulk, extract).")
    else:
        parts.append("bulk and extract incur charges. Use only for bounded, public text.")
    return {"context": " ".join(parts)}


def _custom_hint(configured: custom.CustomRoutes, state: Mapping[str, Any], level: str) -> str:
    subs = bool(state.get("subscriptions_only"))
    roles = configured.eligible(subscriptions_only=subs)
    parts = [f"Quality mode: {level} ({state.get('reason') or 'auto'})."]
    if not roles:
        parts.append("No eligible configured workers; do not delegate.")
    else:
        parts.append(f"Delegate only substantial work. Eligible delegate_task options: {', '.join(roles)}.")
        if FALLBACK not in roles:
            parts.append("Choose an eligible option explicitly; the default worker is unavailable.")
        explicit = state.get("explicit")
        if explicit in roles:
            parts.append(f"Requested specialist: delegate the relevant deliverable to option {explicit}.")
        if level == "exceptional" and "finish" in roles and explicit in (None, "", "finish"):
            parts.append("Use `finish` for a substantial final deliverable, not tools or prep. Preserve its verified wording.")
        elif level == "professional" and "review" in roles:
            parts.append("Use `review` for an independent critique when material. Test the result.")
    if subs:
        parts.append("Subscriptions only: local workers are allowed; metered workers are not.")
    elif not configured.allow_metered:
        parts.append("Metered workers are disabled for this profile.")
    elif any(worker.billing == "metered" for worker in roles.values()):
        paid = ", ".join(name for name, worker in roles.items() if worker.billing == "metered")
        parts.append(f"Metered workers can incur charges: {paid}. This router does not cap their spend.")
    return " ".join(parts)


def _status(state: Mapping[str, Any], enabled: bool, configured: custom.CustomRoutes | None) -> str:
    blocked = bool(state.get("subscriptions_only")) or not enabled
    subs = "subscriptions only" if blocked else "metered allowed"
    if configured is not None:
        eligible = configured.eligible(subscriptions_only=blocked)
        if not eligible:
            subs += "; no eligible configured workers"
        elif blocked and any(worker.billing == "local" for worker in eligible.values()):
            subs += " (local workers also allowed)"
        if eligible and FALLBACK not in eligible:
            subs += "; choose an eligible role explicitly (the default worker is unavailable)"
        if not enabled:
            subs += "; metered routing disabled for this profile"
    return (f"Quality: {state.get('selected') or 'auto'} (now {state.get('effective') or 'everyday'}), "
            f"{subs}.")


_UNSET = object()


def _command(raw_args: str = "", session_id: str = "", session_agent: Any = _UNSET, **_: Any) -> str:
    sid = session_id or _session_id()
    word = (raw_args or "").strip().lower()
    if word and word not in MODES + ("subscriptions", "metered"):
        return USAGE
    if not sid or (word and session_agent is None):  # explicit no agent: the id is provisional
        return "Open a chat before using /quality."
    from . import store

    try:
        configured = custom.load_config()
        enabled = configured.allow_metered if configured is not None else metered_enabled()
        if word == "metered" and not enabled:
            hint = ("Set delegation.backends.quality.allow_metered: true to allow it for this profile."
                    if configured is not None else "Only a local operator can enable it for this profile.")
            return f"Metered routing is disabled for this profile. {hint}"
        if configured is not None:
            sid = store.custom_id(sid)
        if not word:
            return f"{_status(store.current(sid), enabled, configured)}\n{USAGE}"
        selected = word if word in MODES else None
        subs = None if word in MODES else word == "subscriptions"
        return _status(store.set_mode(sid, selected, subs), enabled, configured) + " Changes apply starting with your next message."
    except Exception:
        logger.warning("quality: command failed", exc_info=True)
        return "Quality command failed. Check your settings and try again."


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
    ctx.register_middleware("tool_execution", _scope_dispatch)
    ctx.register_delegation_provider(provider)
    ctx.register_hook("pre_llm_call", _pre_llm_call)
    ctx.register_command("quality", _command,
                         description="Show or change this chat's quality mode and metered routing preference. Changes apply next message.",
                         args_hint="[auto|everyday|professional|exceptional|subscriptions|metered]")
