"""Cached usage meters for subscriptions and the OpenRouter key. Stores numbers only."""
import fcntl
import json
import os
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from .spend import metered_enabled

TTL = 300  # seconds a complete snapshot is served
FAIL_TTL = 60  # seconds an incomplete snapshot is served
LOCK_WAIT = 5.0  # longest wait for another refresher
BUDGET = 25
CLAUDE = "claude-subscription-directsdk-experimental"
CODEX = "openai-codex"
URL = "https://openrouter.ai/api/v1/key"
NULL = {"used": None, "reset": None}


def _now():
    return time.time()


def _data_dir():
    from hermes_constants import get_hermes_home
    return Path(get_hermes_home()) / "plugin-data" / "quality-router"


def _fetch_usage(provider):
    from agent.account_usage import fetch_account_usage
    return fetch_account_usage(provider)


def _resolve(requested):
    from agent.secret_scope import get_secret
    return {"api_key": get_secret("OPENROUTER_API_KEY")} if requested == "openrouter" else {}


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _openrouter():
    """Return {used, limit}. The key stays in memory and is never logged or stored."""
    unknown = {"used": None, "limit": BUDGET}
    if not metered_enabled():
        return unknown
    try:
        key = (_resolve("openrouter") or {}).get("api_key")
        if not key:
            return unknown
        req = urllib.request.Request(URL, headers={"Authorization": "Bearer " + key}, method="GET")
        opener = urllib.request.build_opener(_NoRedirect())
        with opener.open(req, timeout=10) as resp:
            data = (json.loads(resp.read()) or {}).get("data") or {}
        used, left = _num(data.get("usage_monthly")), _num(data.get("limit_remaining"))
        if used is None:
            return unknown
        limit = BUDGET if left is None else min(BUDGET, used + left)
        return {"used": used, "limit": limit}
    except urllib.error.HTTPError as error:
        error.close()
        return unknown
    except Exception:
        return unknown


def _windows(provider, labels):
    out = {k: dict(NULL) for k in labels.values()}
    try:
        snap = _fetch_usage(provider)
        for w in getattr(snap, "windows", None) or []:
            key = labels.get(getattr(w, "label", None))
            if key:
                when = getattr(w, "reset_at", None)
                out[key] = {"used": _num(w.used_percent), "reset": int(when.timestamp()) if when else None}
    except Exception:
        pass
    return out


def _refresh():
    u = {"claude": dict(NULL), "fable": dict(NULL), "session": dict(NULL), "gpt": dict(NULL)}
    u.update(_windows(CLAUDE, {"Current session": "session", "Current week": "claude", "Fable week": "fable"}))
    u.update(_windows(CODEX, {"Weekly": "gpt"}))
    u["openrouter"] = {"used": None, "limit": BUDGET}
    if metered_enabled():
        try:
            u["openrouter"] = _openrouter()
        except Exception:
            pass
    return u


def _complete(u):
    keys = ("claude", "fable", "session", "gpt")
    if metered_enabled():
        keys += ("openrouter",)
    return all(u[k]["used"] is not None for k in keys)


def _empty():
    u = {k: dict(NULL) for k in ("claude", "fable", "session", "gpt")}
    u["openrouter"] = {"used": None, "limit": BUDGET}
    return u


def _read(path, now):
    try:
        rec = json.loads(path.read_text())
        age = now - rec["at"]
        ttl = TTL if rec["complete"] else FAIL_TTL
        if 0 <= age < ttl and set(rec["usage"]) == set(_empty()):
            enabled = metered_enabled()
            if enabled and rec.get("metered_enabled") is False:
                return None  # opted in since this sample; get the key meter
            usage = rec["usage"]
            if not enabled:
                usage["openrouter"] = _empty()["openrouter"]
            return usage
    except Exception:
        pass
    return None


def _write(path, rec):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".meters-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(rec, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def snapshot(force=False):
    """Return usage for claude, fable, gpt, session and openrouter. Never serves stale data."""
    try:
        d = _data_dir()
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)
        path = d / "meters.json"
        if not force:
            hit = _read(path, _now())
            if hit:
                return hit
        fd = os.open(d / "meters.lock", os.O_CREAT | os.O_RDWR, 0o600)
    except Exception:
        return _empty()
    try:
        deadline = time.monotonic() + LOCK_WAIT
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    return _empty()
                time.sleep(0.05)
        hit = None if force else _read(path, _now())  # another process may have refreshed
        if hit:
            return hit
        enabled = metered_enabled()
        usage = _refresh()
        if not metered_enabled():
            usage["openrouter"] = _empty()["openrouter"]
        try:
            _write(path, {"at": _now(), "complete": _complete(usage), "usage": usage,
                          "metered_enabled": enabled})
        except Exception:
            pass
        return usage
    finally:
        os.close(fd)
