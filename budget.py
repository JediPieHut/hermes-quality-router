"""Per-inference OpenRouter spend guard (``llm_execution`` middleware).

Only OpenRouter requests tagged by this delegation backend are guarded. Each request is bounded
(4096 output tokens, capped input), priced pessimistically, and reserved under a file lock
against live usage plus other in-flight reservations. Declining RETURNS None without calling
``next_call`` (raising would fail open); core treats None as an invalid response and falls back.
Reservation files hold one number: no payloads, secrets or logs.
"""

from __future__ import annotations

import fcntl
import json
import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .evolution import BASE as PRICES, read as read_routes
from .spend import metered_enabled

CAP, MAX_OUT, MAX_IN, OVERHEAD, TTL = 25.0, 4096, 120_000, 4000, 900


def prices():
    return {**PRICES, **read_routes()[1]}


_OUT_KEYS = ("max_tokens", "max_completion_tokens", "max_output_tokens")


def _dir() -> Path:
    from hermes_constants import get_hermes_home
    d = Path(get_hermes_home()) / "plugin-data" / "quality-router" / "reservations"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def estimate(model: str, payload_bytes: int) -> float:
    rate_in, rate_out = prices()[model]
    return (payload_bytes + OVERHEAD) * rate_in / 1e6 + MAX_OUT * rate_out / 1e6


def cost_of(request: dict) -> float:
    size = len(json.dumps(request, default=str, ensure_ascii=False).encode("utf-8"))
    return float("inf") if size + OVERHEAD > MAX_IN else estimate(request["model"], size)


def bounded(request: dict) -> dict:
    out = dict(request)
    present = [k for k in _OUT_KEYS if k in out]
    for key in present:
        out[key] = min(int(out[key]), MAX_OUT)
    if not present:
        out["max_output_tokens" if "input" in out else "max_tokens"] = MAX_OUT
    return out


@contextmanager
def _locked(d: Path):
    fd = os.open(d / "lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # closing drops the lock


def reserve(cost: float, used: float = 0.0, limit: float = CAP):
    """Path of a new reservation, or None when usage + in-flight + cost would pass the cap."""
    try:
        d, now = _dir(), time.time()
        with _locked(d):
            held = 0.0
            for p in d.glob("*.res"):
                try:
                    if now - p.stat().st_mtime > TTL:
                        p.unlink()
                    else:
                        held += float(p.read_text())
                except (OSError, ValueError):
                    held += CAP  # unreadable reservation: assume the worst
            if not used + held + cost <= min(limit, CAP):
                return None
            tmp, final = d / f"{uuid.uuid4().hex}.tmp", d / f"{uuid.uuid4().hex}.res"
            tmp.write_text(repr(float(cost)))
            os.replace(tmp, final)
            return final
    except Exception:
        return None


def release(path) -> None:
    try:
        Path(path).unlink()
    except OSError:
        pass


def guard(request=None, next_call=None, provider="", model="", **_):
    route_field = "_quality_router_worker"
    if not isinstance(request, dict) or route_field not in request:
        return next_call(request)
    request = dict(request)
    expected = request.pop(route_field)
    if provider != "openrouter":  # Subscription fallback after a failed worker.
        return next_call(request)
    hold = None
    try:
        from . import meters
        if not metered_enabled() or model != expected or request.get("model") != model:
            return None
        known = prices()
        if model not in known:
            return None
        reading = meters._openrouter()
        used, limit = float(reading["used"]), float(reading["limit"])
        req = bounded(request)
        cost = cost_of(req)
        # OpenRouter rejects more expensive endpoints rather than exceeding the estimate.
        extra = dict(req.get('extra_body') or {})
        route = dict(extra.get('provider') or {})
        prompt, completion = known[model]
        route.update(data_collection='deny',max_price={'prompt':prompt,'completion':completion})
        extra['provider'] = route
        req['extra_body'] = extra
        if cost == float("inf") or used < 0 or limit <= 0:
            return None
        hold = reserve(cost, used, limit)
        if hold is None:
            return None
    except Exception:
        return None
    try:
        return next_call(req) if metered_enabled() else None
    finally:
        release(hold)
