"""Local admission control for tagged Quality Router OpenRouter requests.

Each request is bounded and priced pessimistically. Admission sums reported usage,
active holds and unsettled estimates under a file lock. Unsettled costs may be
counted twice until reporting catches up. The lag window is local policy, not a
provider guarantee or hard cap. Active holds never expire by age because work
could still be running; interrupted processes may leave an orphaned hold.
Reservation files store only estimated costs.
A declined request returns None without invoking the downstream call.
"""

from __future__ import annotations

import fcntl
import json
import math
import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .evolution import read as read_routes
from .spend import metered_enabled

CAP, MAX_OUT, MAX_IN, OVERHEAD, TTL = 25.0, 4096, 120_000, 4000, 900


def prices():
    return read_routes()[1]


_OUT_KEYS = ("max_tokens", "max_completion_tokens", "max_output_tokens")


def _dir() -> Path:
    from hermes_constants import get_hermes_home
    d = Path(get_hermes_home()) / "plugin-data" / "quality-router" / "reservations"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def estimate(model: str, payload_bytes: int) -> float:
    return _estimate(prices()[model], payload_bytes)


def _estimate(rates, payload_bytes):
    rate_in, rate_out = rates
    return (payload_bytes + OVERHEAD) * rate_in / 1e6 + MAX_OUT * rate_out / 1e6


def cost_of(request: dict, rates=None) -> float:
    size = len(json.dumps(request, default=str, ensure_ascii=False).encode("utf-8"))
    if size + OVERHEAD > MAX_IN:
        return float("inf")
    return _estimate(prices()[request["model"]] if rates is None else rates, size)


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


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def reserve(cost: float, used: float = 0.0, limit: float = CAP, *, read_usage=None):
    """Reserve locally; middleware samples the meter inside the admission lock."""
    try:
        if not _finite(cost) or cost < 0:
            return None
        d = _dir()
        with _locked(d):
            # Measure age when the read starts, not when a slow meter responds.
            now = time.time()
            if not _finite(now):
                return None
            if read_usage is not None:
                reading = read_usage()
                used, limit = reading["used"], reading["limit"]
            if not (_finite(used) and _finite(limit)) or used < 0 or limit <= 0:
                return None
            held = 0.0
            for p in d.iterdir():
                if p.suffix not in (".res", ".unsettled"):
                    continue
                if p.suffix == ".unsettled" and now - p.stat().st_mtime > TTL:
                    p.unlink()
                    continue
                amount = float(p.read_text())
                if not _finite(amount) or amount < 0:
                    return None
                held += amount
            if not used + held + cost <= min(limit, CAP):
                return None
            tmp = d / f"{uuid.uuid4().hex}.tmp"
            tmp.write_text(repr(float(cost)))
            final = tmp.with_suffix(".res")
            os.replace(tmp, final)
            return final
    except Exception:
        return None


def release(path) -> None:
    """Mark completion, not billing: keep the estimate for TTL from this point."""
    try:
        p = Path(path)
        with _locked(p.parent):
            now = time.time()
            if _finite(now):
                os.utime(p, (now, now))
                p.replace(p.with_suffix(".unsettled"))
    except (OSError, OverflowError, TypeError, ValueError):
        pass  # A failed transition leaves the active hold in place.


def guard(request=None, next_call=None, provider="", model="", **_):
    route_field = "_quality_router_worker"
    if not isinstance(request, dict) or route_field not in request:
        return next_call(request)
    request = dict(request)
    expected = request.pop(route_field)
    if provider != "openrouter":  # Subscription fallback after a failed worker.
        return next_call(request)
    try:
        from . import meters
        if not metered_enabled() or model != expected or request.get("model") != model:
            return None
        rates = prices().get(model)
        if rates is None:
            return None
        req = bounded(request)
        # Use the same price snapshot for the estimate and provider price ceiling.
        extra = dict(req.get("extra_body") or {})
        route = dict(extra.get("provider") or {})
        prompt, completion = rates
        route.update(data_collection="deny", max_price={"prompt": prompt, "completion": completion})
        extra["provider"] = route
        req["extra_body"] = extra
        hold = reserve(cost_of(req, rates), read_usage=meters._openrouter)
        if hold is None:
            return None
    except Exception:
        return None
    if not metered_enabled():
        # Consent was withdrawn after admission; no inference was attempted.
        try:
            with _locked(hold.parent):
                hold.unlink()
        except OSError:
            pass
        return None
    try:
        return next_call(req)
    finally:
        release(hold)
