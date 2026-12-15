"""Cached usage meters for subscriptions and the OpenRouter key. Stores numbers only."""
import fcntl
import json
import os
import re
import stat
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
OPENROUTER_BASE = "https://openrouter.ai/api/v1"
URL = OPENROUTER_BASE + "/key"
_BEARER = re.compile(r"[A-Za-z0-9._~+/-]+=*")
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


def _openrouter_key():
    key = (_resolve("openrouter") or {}).get("api_key")
    return key if isinstance(key, str) and _BEARER.fullmatch(key) else None


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def http_error_302(self, req, fp, code, msg, headers):
        # Fall through to the default error handler without parsing Location.
        return None

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def _read_http(req, *, limit, timeout):
    """Read at most limit + 1 bytes without following or draining redirects."""
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as response:
            if not 200 <= response.status < 300:
                raise ValueError("Unexpected HTTP status")
            raw = response.read(limit + 1)
    except urllib.error.HTTPError as error:
        error.close()
        raise
    if len(raw) > limit:
        raise ValueError("HTTP response too large")
    return raw


def _openrouter(key=None):
    """Return {used, limit}. The key stays in memory and is never logged or stored."""
    unknown = {"used": None, "limit": BUDGET}
    if not metered_enabled():
        return unknown
    try:
        key = _openrouter_key() if key is None else key
        if not isinstance(key, str) or not _BEARER.fullmatch(key):
            return unknown
        req = urllib.request.Request(URL, headers={"Authorization": "Bearer " + key}, method="GET")
        raw = _read_http(req, limit=64 * 1024, timeout=10)
        data = (json.loads(raw) or {}).get("data") or {}
        used = _num(data.get("usage_monthly"))
        if used is None or not 0 <= used < float("inf"):
            return unknown
        remaining = data.get("limit_remaining")
        left = _num(remaining)
        if remaining is not None and (left is None or not 0 <= left < float("inf")):
            return unknown
        limit = BUDGET if left is None else min(BUDGET, used + left)
        return {"used": used, "limit": limit}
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


def _open_lock(path):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid():
            raise OSError("Unsafe quality-router lock file")
        os.fchmod(fd, 0o600)
        return fd
    except BaseException:
        os.close(fd)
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
        fd = _open_lock(d / "meters.lock")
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
