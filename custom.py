"""Validate opt-in worker routes without resolving endpoints or credentials."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

# Hermes provider IDs include native IDs, custom:<slug> and IDs like anthropic@azure.
_PROVIDER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(?:[:@][A-Za-z0-9][A-Za-z0-9._-]*)?")
_FIELDS = {"provider", "model", "billing", "reasoning_effort"}
_BILLING = ("subscription", "local", "metered")
_PATH = "delegation.backends.quality"


@dataclass(frozen=True)
class Worker:
    provider: str
    model: str
    billing: str
    reasoning_effort: str | bool | None = None

    def route(self, label: str) -> dict:
        route = {"provider": self.provider, "model": self.model, "label": label,
                 "fallback_providers": []}
        if self.reasoning_effort is not None:
            route["reasoning_effort"] = self.reasoning_effort
        return route


@dataclass(frozen=True)
class CustomRoutes:
    roles: Mapping[str, Worker]
    allow_metered: bool

    def eligible(self, *, subscriptions_only: bool) -> dict[str, Worker]:
        return {name: worker for name, worker in self.roles.items()
                if worker.billing != "metered" or (self.allow_metered and not subscriptions_only)}


def parse(delegation: Mapping) -> CustomRoutes | None:
    """Read the delegation section. Omission selects stock; malformed custom config never does."""
    from . import ROUTES

    if not isinstance(delegation, Mapping):
        raise ValueError("delegation must be a mapping.")
    backends = delegation.get("backends", {})
    if not isinstance(backends, Mapping):
        raise ValueError("delegation.backends must be a mapping.")
    if "quality" not in backends:
        return None
    settings = backends["quality"]
    if not isinstance(settings, Mapping):
        raise ValueError(f"{_PATH} must be a mapping.")
    if "routes" not in settings:
        raise ValueError(f"{_PATH}.routes is required. Remove the quality block to use the preset.")
    # Hermes expands environment references before handing us delegation settings.
    # Inspect the unexpanded block for interpolation, never exposing the value.
    from hermes_cli.config import read_raw_config_readonly
    try:
        raw = read_raw_config_readonly().get("delegation", {}).get("backends", {}).get("quality", {})
        interpolated = "${" in str(raw) or "${" in str(settings)
    except Exception:
        raise ValueError(f"Cannot validate the literal {_PATH} settings.") from None
    if interpolated:
        raise ValueError(f"{_PATH} requires literal IDs, not environment variable references. Set key_env in your Hermes provider for credentials.")
    entries = settings["routes"]
    if not isinstance(entries, Mapping) or "reason" not in entries:
        raise ValueError(f"{_PATH}.routes must be a mapping with a reason route.")
    if any(name not in ROUTES for name in entries):
        raise ValueError(f"{_PATH}.routes may only use these roles: {', '.join(ROUTES)}.")
    allow = settings.get("allow_metered", False)
    if not isinstance(allow, bool):
        raise ValueError(f"{_PATH}.allow_metered must be true or false.")
    return CustomRoutes({name: _worker(name, entries[name]) for name in ROUTES if name in entries}, allow)


def _worker(role: str, entry: object) -> Worker:
    from hermes_constants import parse_reasoning_effort

    path = f"{_PATH}.routes.{role}"
    if not isinstance(entry, Mapping) or entry.keys() - _FIELDS:
        raise ValueError(f"{path} accepts only provider, model, billing and optional reasoning_effort. "
                         "Configure endpoints and credentials in Hermes provider settings.")
    provider, model, billing = (entry.get(field) for field in ("provider", "model", "billing"))
    if (not isinstance(provider, str) or not _PROVIDER_ID.fullmatch(provider)
            or provider.lower() in ("auto", "custom")):
        raise ValueError(f"{path}.provider must be an explicit Hermes provider ID (use a named provider for custom endpoints).")
    if (not isinstance(model, str) or not model or model != model.strip()
            or not model.isprintable()):
        raise ValueError(f"{path}.model must be a non-empty, printable model ID.")
    if not isinstance(billing, str) or billing not in _BILLING:
        raise ValueError(f"{path}.billing must be subscription, local or metered.")
    # `openai` is also a legacy OpenRouter alias in Hermes.
    if provider.lower() in ("openrouter", "openai") and billing != "metered":
        raise ValueError(f"{path}.billing must be metered for OpenRouter.")
    effort = entry.get("reasoning_effort")
    if "reasoning_effort" in entry and (
            (not isinstance(effort, str) and effort is not False) or parse_reasoning_effort(effort) is None):
        raise ValueError(f"{path}.reasoning_effort must be a Hermes reasoning level or disabled.")
    return Worker(provider, model, billing, effort)


def load_config() -> CustomRoutes | None:
    """Read this profile's routing through the documented read-only Hermes config API."""
    from hermes_cli.config import load_config_readonly

    return parse(load_config_readonly().get("delegation", {}))


def dashboard_info() -> dict | None:
    """None for stock; otherwise profile opt-in and explicit role-to-model labels only.

    Does not expose credentials, enforce chat preferences, or probe usage. Invalid
    configuration raises ValueError rather than presenting the stock routes.
    """
    config = load_config()
    if config is None:
        return None
    return {"metered_enabled": config.allow_metered,
            "roles": {name: worker.model for name, worker in config.roles.items()}}
