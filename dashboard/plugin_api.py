"""Quality router API, mounted by Hermes at /api/plugins/quality-router/.

Default profile only. Reads state.db read-only; writes only via store.py.
Sibling modules are loaded by path, with no sys.path change.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import sqlite3
import sys
import time
from pathlib import Path
from threading import Lock

from hermes_constants import get_hermes_home

try:
    from fastapi import APIRouter, Request
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import JSONResponse
    from starlette.requests import ClientDisconnect
except Exception:  # pragma: no cover
    APIRouter = None

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = "_quality_router_api_" + hashlib.sha256(str(ROOT).encode()).hexdigest()
_PACKAGE_LOCK = Lock()
SLOTS = ("claude", "fable", "gpt", "session")
MAX_SID = 200
MAX_EVENTS = 12
MAX_MODE_BODY = 4 * 1024


class ApiError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def _sibling(name):
    # Load the package by path so custom can share its role definitions.
    with _PACKAGE_LOCK:
        if PACKAGE not in sys.modules:
            spec = importlib.util.spec_from_file_location(PACKAGE, ROOT / "__init__.py")
            package = importlib.util.module_from_spec(spec)
            sys.modules[PACKAGE] = package
            try:
                spec.loader.exec_module(package)
            except BaseException:
                sys.modules.pop(PACKAGE, None)
                raise
    return importlib.import_module(f"{PACKAGE}.{name}")


def _is_default():
    try:
        from hermes_constants import get_default_hermes_root
        return Path(get_hermes_home()).resolve() == Path(get_default_hermes_root()).resolve()
    except Exception:
        return False


def _state_db():
    p = Path(get_hermes_home()) / "state.db"
    return sqlite3.connect(f"{p.as_uri()}?mode=ro", uri=True, timeout=5)


def _check(sid):
    if not _is_default():
        raise ApiError(404, "Default profile only")
    if not isinstance(sid, str) or not sid.strip() or len(sid) > MAX_SID:
        raise ApiError(400, "Missing session")
    try:
        sid.encode("utf-8")
    except UnicodeEncodeError:
        raise ApiError(400, "Invalid session") from None
    try:
        db = _state_db()
        try:
            found = db.execute("select 1 from sessions where id=?", (sid,)).fetchone()
        finally:
            db.close()
    except sqlite3.Error:
        found = None
    if not found:
        raise ApiError(404, "Unknown session")
    return sid


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _usage():
    out = {k: {"used": None, "reset": None} for k in SLOTS}
    out["openrouter"] = {"used": None, "limit": 25}
    try:
        snap = _sibling("meters").snapshot()
        for k in SLOTS:
            s = snap.get(k) or {}
            out[k] = {"used": _num(s.get("used")), "reset": _num(s.get("reset"))}
        o = snap.get("openrouter") or {}
        out["openrouter"] = {"used": _num(o.get("used")), "limit": _num(o.get("limit")) or 25}
    except Exception:
        pass
    return out


def _sample_time():
    """Timestamp of the latest meter sample, from meters.json, or None."""
    try:
        with open(_sibling("meters")._data_dir() / "meters.json", "rb") as f:
            at = json.loads(f.read(1 << 20)).get("at")
        return _num(at)
    except Exception:
        return None


def _runs(sid):
    try:
        db = _state_db()
        try:
            rows = db.execute(
                "select started_at, ended_at, api_call_count, model, billing_provider, cost_status,"
                " estimated_cost_usd, actual_cost_usd from sessions where source='subagent'"
                " and parent_session_id=? order by started_at desc limit ?", (sid, MAX_EVENTS)).fetchall()
        finally:
            db.close()
    except sqlite3.Error:
        return []
    out = []
    for start, end, calls, model, billing, cost_status, est, act in rows:
        paid = billing == "openrouter"
        cost = _num(act if act is not None else est) if paid else None
        n = calls or 0
        out.append({"at": start, "requested": None, "chosen": None, "model": model,
                    "status": ("ran" if n else "unavailable") if end else "running",
                    "reason": f"{n} API call{'' if n == 1 else 's'}" + (f", cost status: {cost_status}" if paid and cost_status else ""),
                    "cost": cost})
    return out


def _routing():
    # A bad custom config must not fall back to stock routing or allow a write.
    custom = _sibling("custom").dashboard_info()
    if custom is None:
        return _sibling("spend").metered_enabled(), None
    return custom["metered_enabled"], custom["roles"]


def _view(sid, store, metered, roles):
    key = store.custom_id(sid) if roles is not None else sid
    c = store.current(key)
    evs = sorted(store.events(key, MAX_EVENTS) + _runs(sid), key=lambda e: e["at"] or 0, reverse=True)[:MAX_EVENTS]
    view = {"sid": sid, "selected": c["selected"], "effective": c["effective"],
            "subscriptions_only": c["pinned_subs"], "metered_enabled": metered,
            "reason": c["reason"], "events": evs}
    if roles is None:
        view.update(subscriptions_only=not metered or c["pinned_subs"], usage=_usage(), updated=_sample_time())
    else:
        view.update(roles=roles, usage={}, updated=None)
    return view


def status(sid):
    sid = _check(sid)
    return _view(sid, _sibling("store"), *_routing())


def set_mode(body):
    if not isinstance(body, dict):
        raise ApiError(400, "Invalid body")
    fields = {"selected", "subscriptions_only"}
    if body.keys() - (fields | {"sid"}) or not fields.intersection(body):
        raise ApiError(400, "Invalid preference fields")
    sid, sel, subs = body.get("sid"), body.get("selected"), body.get("subscriptions_only")
    if "subscriptions_only" in body and type(subs) is not bool:
        raise ApiError(400, "Subscriptions only must be a boolean")
    if "selected" in body and (not isinstance(sel, str) or sel not in ("auto", "everyday", "professional", "exceptional")):
        raise ApiError(400, "Invalid mode")
    sid = _check(sid)
    metered, roles = _routing()
    store = _sibling("store")
    key = store.custom_id(sid) if roles is not None else sid
    if not metered:
        subs = None  # The profile disallows changes to the stored spending preference.
    if sel is not None or subs is not None:
        store.set_mode(key, sel, subs)
    return _view(sid, store, metered, roles)


if APIRouter is not None:
    router = APIRouter()
    _H = {"Cache-Control": "no-store"}

    def _reply(fn):
        try:
            return JSONResponse(fn(), headers=_H)
        except ApiError as e:
            return JSONResponse({"error": e.message}, status_code=e.code, headers=_H)
        except Exception:
            return JSONResponse({"error": "Unavailable"}, status_code=500, headers=_H)

    @router.get("/status")
    def get_status(sid: str = ""):
        return _reply(lambda: status(sid))

    def _unique_object(pairs):
        fields = {}
        for key, value in pairs:
            if key in fields:
                raise ValueError("Duplicate JSON key")
            fields[key] = value
        return fields

    @router.post("/mode")
    async def post_mode(request: Request):
        media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
        if media_type != "application/json":
            return JSONResponse({"error": "Expected application/json"}, status_code=415, headers=_H)
        raw = bytearray()
        try:
            async for chunk in request.stream():
                if len(raw) + len(chunk) > MAX_MODE_BODY:
                    return JSONResponse({"error": "Body exceeds 4 KiB"}, status_code=413, headers=_H)
                raw.extend(chunk)
            body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        except (ValueError, RecursionError, ClientDisconnect):
            return JSONResponse({"error": "Invalid JSON body"}, status_code=400, headers=_H)
        return await run_in_threadpool(_reply, lambda: set_mode(body))
