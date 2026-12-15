"""Durable per-chat routing state, decision events and OpenRouter reservations.

SQLite under get_hermes_home()/plugin-data/quality-router. Stores pinned
preferences, the last turn's routing result, decisions and reservations only:
never message text.
"""

from __future__ import annotations

import importlib
import importlib.util
import math
import os
import re
import sqlite3
import sys
import time
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from types import MappingProxyType

from hermes_constants import get_hermes_home

MODES = ("auto", "everyday", "professional", "exceptional")
TIERS = MODES[1:]
HOLD_SECONDS = 15 * 60
LIMIT_USD = 25
KEEP_EVENTS = 200

# SQLite remembers routing history, not permission to spend after a restart. A paid
# snapshot also needs a matching successful turn from this process and profile.
_paid_turns = OrderedDict()
_paid_lock = Lock()
_MAX_PAID_TURNS = 1024

_SCHEMA = """
create table if not exists chats (sid text primary key, selected text not null, subs integer not null, updated real not null,
  last_effective text, last_subs integer, last_explicit text, last_reason text);
create table if not exists active (sid text primary key, effective text not null, subs integer not null,
  explicit text not null, at real not null);
create table if not exists events (id integer primary key autoincrement, sid text not null, at real not null,
  requested text, chosen text, model text, reason text);
create index if not exists events_sid on events (sid, at);
create table if not exists reservations (id integer primary key autoincrement, sid text not null, expires real not null);
"""

_CONDUIT = re.compile(r"(?:(?<=\s)|^)\[Conduit:.*\]\s*\Z", re.I | re.S)
_QUOTED = re.compile(r"`[^`]*`|\"[^\"]*\"|“[^”]*”|'[^'\n]{3,}'")
_LEAD = r"(?:^|[.!?\n]\s*)(?:(?:please|kindly|and|now|then)[ ,]+)*(?:(?:can|could|would) you[ ,]+(?:please[ ,]+)?)?"
_USE = _LEAD + r"(?:use|give (?:this|it) to) "
_ROUTES = (("finish", "fable"), ("review", "opus"), ("creative", "sonnet"), ("quick", "haiku"),
           ("visual", "terra"), ("reason", "sol"), ("lead", "astra"), ("bulk", "deepseek(?: flash)?"),
           ("extract", "gemini neon"))
_ROUTE_RX = [(r, re.compile(_USE + n + r"\b", re.I)) for r, n in _ROUTES]
_SECOND_OPINION = ("review", re.compile(_LEAD + r"get (?:me )?a second opinion\b", re.I))
_ROUTE_RX.append(_SECOND_OPINION)
_ROLE_RX = [(role, re.compile(_USE + rf"(?:(?:the )?{role} role|option {role})\b", re.I))
            for role, _ in _ROUTES] + [_SECOND_OPINION]
_SUBS_RX = re.compile(_LEAD + r"(?:use |keep (?:this |it )?)?subscriptions?[ -]only\b", re.I)
_CHEAP_RX = re.compile(_LEAD + r"keep (?:this|it) cheap\b", re.I)
_ALL_OUT_RX = re.compile(_LEAD + r"go all out\b", re.I)
_BUILD_RX = re.compile(
    r"\b(?:(?:build|create|make|develop|write|set up)\b[^.?!\n]{0,25}\b(?:dashboards?|web ?sites?|web ?apps?|apps?|"
    r"applications?|plugins?|scripts?|tools?|bots?|servers?|databases?|landing pages?|components?|pages?)|"
    r"(?:fix|debug|patch)\b[^.?!\n]{0,25}\b(?:bugs?|errors?|crash(?:es)?|issues?|tests?|builds?|code))\b", re.I)
_TIER_REASON = {"everyday": "Everyday chosen", "professional": "Professional chosen", "exceptional": "Exceptional chosen"}


def custom_id(sid):
    """Never transfer the stock budget's chat permission to uncapped custom routes."""
    return "\x00custom:" + sid if sid else ""


def _dir() -> Path:
    d = Path(get_hermes_home()) / "plugin-data" / "quality-router"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(d, 0o700)
    return d


def _connect() -> sqlite3.Connection:
    path = _dir() / "state.sqlite"
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    os.close(fd)
    os.chmod(path, 0o600)
    db = sqlite3.connect(path, timeout=30, isolation_level=None)
    db.execute("pragma busy_timeout=30000")
    db.executescript(_SCHEMA)
    for suffix in ("-wal", "-shm"):
        p = Path(str(path) + suffix)
        if p.exists():
            os.chmod(p, 0o600)
    return db


def _run(fn):
    db = _connect()
    try:
        db.execute("begin immediate")
        try:
            out = fn(db)
            db.execute("commit")
            return out
        except BaseException:
            db.execute("rollback")
            raise
    finally:
        db.close()


def _policy():
    if __package__:
        return importlib.import_module(".policy", __package__)
    name = "_qr_policy"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("policy.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        try:
            spec.loader.exec_module(mod)
        except BaseException:
            sys.modules.pop(name, None)
            raise
    return sys.modules[name]


def _view(selected, pinned_subs, effective, reason, subs=None, explicit=""):
    return {"effective": effective, "reason": reason, "subscriptions_only": bool(pinned_subs if subs is None else subs),
            "explicit": explicit, "selected": selected, "pinned_subs": bool(pinned_subs)}


def _row(sid, db=None):
    """(selected, pinned_subs, last) where last is the persisted last turn, or None."""
    if not sid:
        return "auto", True, None
    if db is None:
        db = _connect()
        try:
            return _row(sid, db)
        finally:
            db.close()
    r = db.execute("select selected, subs, last_effective, last_subs, last_explicit, last_reason"
                   " from chats where sid=?", (sid,)).fetchone()
    if not r:
        return "auto", True, None
    return r[0], bool(r[1]), (r[2:] if r[2] else None)


def current(sid) -> dict:
    return _current_view(*_row(sid))


def _current_view(selected, pinned, last):
    if last:
        return _view(selected, pinned, last[0], last[3], bool(last[1]), last[2] or "")
    if selected == "auto":
        return _view(selected, pinned, "everyday", "Auto picks on each turn")
    return _view(selected, pinned, selected, _TIER_REASON[selected])


def set_mode(sid, selected=None, subs=None, *, subscriptions_only=None) -> dict:
    """Set preferences; None leaves the corresponding preference unchanged."""
    if not isinstance(sid, str) or not sid or (selected is not None and selected not in MODES):
        raise ValueError("invalid mode change")
    if subscriptions_only is not None:
        if subs is not None:
            raise TypeError("specify only one of subs and subscriptions_only")
        subs = subscriptions_only
    subs = None if subs is None else int(bool(subs))
    if selected is None and subs is None:
        return current(sid)
    def go(db):
        saved = db.execute(
            "insert into chats (sid, selected, subs, updated) values (?,?,?,?) on conflict(sid) do update set"
            " selected=coalesce(?, chats.selected), subs=coalesce(?, chats.subs), updated=excluded.updated,"
            " last_effective=null, last_subs=null, last_explicit=null, last_reason=null returning selected, subs",
            (sid, selected or "auto", 1 if subs is None else subs, time.time(), selected, subs)).fetchone()
        if subs == 1:
            db.execute("update active set subs=1 where sid=?", (sid,))
        return _current_view(*saved, None)
    return _run(go)


def revoke_paid_turn(sid):
    with _paid_lock:
        _paid_turns.pop((get_hermes_home(), sid), None)


def turn(sid, text, *, custom=False, turn_id="") -> dict:
    has_text = isinstance(text, str) and bool(text.strip())
    if not sid:
        return _classify_turn(sid, text, "auto", True, custom=custom) if has_text else current(sid)
    key, pending = (get_hermes_home(), sid), object()
    with _paid_lock:
        _paid_turns[key] = pending
        _paid_turns.move_to_end(key)
        if len(_paid_turns) > _MAX_PAID_TURNS:
            _paid_turns.popitem(last=False)

    def go(db):
        selected, pinned, _ = _row(sid, db)
        now = time.time()
        if has_text:
            state = _classify_turn(sid, text, selected, pinned, custom=custom)
            db.execute(
                "insert into chats (sid, selected, subs, updated, last_effective, last_subs, last_explicit, last_reason)"
                " values (?,?,?,?,?,?,?,?) on conflict(sid) do update set last_effective=excluded.last_effective,"
                " last_subs=excluded.last_subs, last_explicit=excluded.last_explicit, last_reason=excluded.last_reason",
                (sid, selected, int(pinned), now, state["effective"], int(state["subscriptions_only"]),
                 state["explicit"], state["reason"][:300]))
        else:
            state = {**_current_view(selected, pinned, None), "subscriptions_only": True}
        db.execute("insert or replace into active values (?,?,?,?,?)",
                   (sid, state["effective"], int(state["subscriptions_only"]), state["explicit"], now))
        return state, now

    granted_at = None
    try:
        state, at = _run(go)
        if not state["subscriptions_only"]:
            granted_at = at
        return state
    finally:
        with _paid_lock:
            if _paid_turns.get(key) is pending:
                if granted_at is None:
                    _paid_turns.pop(key)
                else:
                    _paid_turns[key] = (granted_at, turn_id)


def _classify_turn(sid, text, selected, pinned, *, custom):
    raw = _CONDUIT.sub("", text or "", count=1)
    clean = _QUOTED.sub(" ", raw)
    route = next((r for r, rx in (_ROLE_RX if custom else _ROUTE_RX) if rx.search(clean)), "")
    one_subs, cheap, all_out = (bool(rx.search(clean)) for rx in (_SUBS_RX, _CHEAP_RX, _ALL_OUT_RX))
    auto = selected == "auto"
    if auto:
        policy = _policy()
        eff, reason = policy.classify(raw, stock_aliases=False) if custom else policy.classify(raw)
        if eff == "everyday" and _BUILD_RX.search(clean):
            eff, reason = "professional", "This looks like building or fixing software."
    else:
        eff, reason = selected, _TIER_REASON[selected]
    notes = []
    if cheap:
        eff, one_subs = "everyday", True
        notes.append("keep this cheap, subscription only")
    elif all_out:
        eff = "exceptional"
        notes.append("go all out")
    elif auto and route == "finish":
        eff = "exceptional"
    elif auto and route == "review" and eff == "everyday":
        eff = "professional"
    if route:
        notes.append("asked for " + route)
    if one_subs and not cheap:
        notes.append("subscription only")
    if notes:
        reason = reason.rstrip()
        reason += ("" if reason[-1:] in ".!?" else ".") + " This turn: " + ", ".join(notes) + "."
    subs = pinned or one_subs or not sid
    return _view(selected, pinned or not sid, eff, reason, subs, route)


def active(sid, *, turn_id=None) -> MappingProxyType:
    """Latest turn state; dispatches must also match the turn that granted spend."""
    r = None
    if sid:
        db = _connect()
        try:
            r = db.execute("select effective, subs, explicit, at from active where sid=?", (sid,)).fetchone()
        finally:
            db.close()
    e, subs, route, at = r if r else ("everyday", 1, "", None)
    if not subs:
        with _paid_lock:
            grant = _paid_turns.get((get_hermes_home(), sid))
            if not isinstance(grant, tuple) or grant[0] != at or (turn_id is not None and grant[1] != turn_id):
                e, subs, route = "everyday", 1, ""
    return MappingProxyType({"effective": e, "subscriptions_only": bool(subs), "explicit": route})


def record(sid, requested, chosen, model, reason) -> None:
    if not sid:
        return

    def go(db):
        db.execute("insert into events (sid, at, requested, chosen, model, reason) values (?,?,?,?,?,?)",
                   (sid, time.time(), requested, chosen, model, str(reason or "")[:200]))
        db.execute("delete from events where sid=? and id not in (select id from events where sid=?"
                   " order by id desc limit ?)", (sid, sid, KEEP_EVENTS))
    _run(go)


def events(sid, limit=12) -> list:
    db = _connect()
    try:
        rows = db.execute("select at, requested, chosen, model, reason from events where sid=?"
                          " order by at desc, id desc limit ?", (sid, limit)).fetchall()
    finally:
        db.close()
    return [{"at": r[0], "requested": r[1], "chosen": r[2], "model": r[3], "status": "decision",
             "reason": r[4], "cost": None} for r in rows]


def _finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def reserve(sid, usage) -> bool:
    try:
        used, limit = usage["openrouter"]["used"], usage["openrouter"].get("limit", LIMIT_USD)
    except (KeyError, TypeError, AttributeError):
        return False
    if not sid or not _finite(used) or used < 0 or not _finite(limit) or limit <= 0:
        return False
    limit = min(limit, LIMIT_USD)

    def go(db):
        now = time.time()
        db.execute("delete from reservations where expires<=?", (now,))
        out = db.execute("select count(*) from reservations").fetchone()[0]
        if used + out + 1 > limit:
            return False
        db.execute("insert into reservations (sid, expires) values (?,?)", (sid, now + HOLD_SECONDS))
        return True
    return _run(go)
