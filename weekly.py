"""Weekly, data-only OpenRouter selection. No model gets a tool or a real conversation."""

import fcntl
import http.client
import json
import os
import secrets
import statistics
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import datetime, timezone
from threading import Lock

from . import budget, or_catalog
from .evolution import BASE, DEFAULTS, directory, valid
from .meters import OPENROUTER_BASE, _open_lock, _openrouter, _openrouter_key, _read_http
from .spend import metered_enabled

API = OPENROUTER_BASE + "/"
LIMIT = 0.50
CATALOG_BYTES = 8 * 1024 * 1024
RESPONSE_BYTES = 1024 * 1024
mutex = Lock()


class Stop(Exception):
    pass


def atomic(path, value):
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(value, f, sort_keys=True, allow_nan=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def saved(path):
    return json.loads(path.read_text()) if path.exists() else {}


def debit(week, amount, *, incurred=False):
    path = directory() / "research-spend.json"
    with mutex:
        old = saved(path)
        total = amount + (old["reserved"] if old.get("week") == week else 0)
        if not 0 < total < float("inf") or (not incurred and total > LIMIT):
            raise Stop("Weekly test allowance reached")
        atomic(path, {"week": week, "reserved": total})


def credit(key):
    data = _openrouter(key)
    return data["used"], data["limit"]


def post(key, payload):
    if not metered_enabled():
        raise Stop("Metered OpenRouter access is disabled for this profile")
    req = urllib.request.Request(
        API + "chat/completions",
        data=json.dumps(payload, allow_nan=False).encode(),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        method="POST",
    )
    return json.loads(_read_http(req, limit=RESPONSE_BYTES, timeout=20))


def call(key, model, rates, payload, week):
    body = dict(
        payload,
        model=model,
        max_tokens=900,
        provider={
            "data_collection": "deny",
            "allow_fallbacks": True,
            "max_price": {"prompt": rates[0], "completion": rates[1]},
        },
    )
    size = len(json.dumps(body).encode())
    if size > 11000:
        raise ValueError("payload too large")
    cost = ((size + 1200) * rates[0] + 900 * rates[1]) / 1e6

    def weekly_usage():
        used, limit = credit(key)
        return {"used": used, "limit": min(limit, budget.CAP) - 1}

    hold = budget.reserve(cost, read_usage=weekly_usage)
    if hold is None:
        raise Stop("Could not reserve OpenRouter budget for the test")
    try:
        debit(week, cost)
        result = post(key, body)
        usage = result.get("usage") if isinstance(result, dict) else None
        billed = usage.get("cost") if isinstance(usage, dict) else None
        if not isinstance(billed, (int, float)) or isinstance(billed, bool) or not 0 <= billed < float("inf"):
            raise Stop("The reported test cost is missing or invalid")
        if billed > cost:
            # The excess has already been billed; persist it even beyond the cap.
            debit(week, billed - cost, incurred=True)
            raise Stop("The reported test cost is above the estimate")
        if result.get("model") != model:
            raise ValueError("model mismatch")
        return result
    finally:
        budget.release(hold)


def fetch(path):
    req = urllib.request.Request(API + path, method="GET")
    limit = CATALOG_BYTES if path == "models" else RESPONSE_BYTES
    return json.loads(_read_http(req, limit=limit, timeout=20), strict=False)["data"]


def health(model):
    try:
        eps = fetch("models/" + model + "/endpoints")["endpoints"]
        return any(
            e.get("status") == 0
            and (e.get("uptime_last_1d") or 0) >= 99
            and "tools" in (e.get("supported_parameters") or [])
            and e.get("context_length", 0) >= 65536
            for e in eps
        )
    except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError, AttributeError):
        return False


def probe(key, role, model, rates, week):
    from .or_probes import case, follow_up, score

    stats = {"passed": 0, "ms": 0, "healthy": health(model), "cost": 0.0, "errors": []}
    times = []
    for variant in range(3):
        try:
            payload, expected = case(role, variant)
            start = time.monotonic()
            response = call(key, model, rates, payload, week)
            times.append(time.monotonic() - start)
            stats["cost"] += response["usage"]["cost"]
            if not score(response, expected):
                stats["errors"].append("case-" + str(variant))
                continue
            stats["passed"] += 1
            if variant == 0:
                nonce = "PASS-" + secrets.token_hex(4)
                result = call(
                    key, model, rates, follow_up(payload, response, nonce), week
                )
                stats["cost"] += result["usage"]["cost"]
                msg = result["choices"][0]["message"]
                if not msg.get("tool_calls") and msg["content"].strip() == nonce:
                    stats["passed"] += 1
                else:
                    stats["errors"].append("follow-up")
        except Stop:
            raise
        except (
            OSError, http.client.HTTPException,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
        ) as exc:
            stats["errors"].append(type(exc).__name__)
    if times:
        stats["ms"] = round(1000 * statistics.median(times))
    return stats


def decide(old, results, catalog, pending, week):
    # Cost of a normalised 8:1 input/output workload. Do not select solely on speed.
    def price(m):
        i, o = catalog[m]["rates"]
        return 8 * i + o

    base = results.get(old, {"passed": 0, "ms": 0})
    winners = []
    for model, r in results.items():
        if (
            model == old
            or not r["healthy"]
            or r["passed"] != 4
            or not 0 < r["ms"] <= 12000
        ):
            continue
        if base["passed"] >= 3 and r["ms"] > max(1500, 1.5 * base["ms"]):
            continue
        if old in catalog:
            if base["passed"] == 4 and price(model) > 0.8 * price(old):
                continue
            if base["passed"] < 4 and price(model) > price(old):
                continue
        winners.append(model)
    if not winners:
        return old, None
    best = min(winners, key=lambda m: (price(m), results[m]["ms"], m))
    if pending and pending.get("model") == best and pending.get("week") == week - 1:
        return best, None
    return old, {"model": best, "week": week}


def refresh(key, week):
    if not metered_enabled():
        raise Stop("Metered OpenRouter access is disabled for this profile")
    folder = directory()
    path = folder / "routes.json"
    old = saved(path)
    if old.get("week") == week:
        return "This week’s OpenRouter check is already complete."
    rows = fetch("models")
    catalog = or_catalog.parse(rows)
    if len(catalog) < 30:
        raise Stop("Incomplete OpenRouter catalogue")
    roles = old.get("roles", DEFAULTS).copy()
    last_good = old.get("last_good", DEFAULTS).copy()
    prices = old.get("prices", dict(BASE)).copy()
    pend = {}
    audit = {}
    notes = []
    prior = old.get("catalog", {})
    changes = {
        "added": sorted(catalog.keys() - prior.keys()) if prior else [],
        "removed": sorted(prior.keys() - catalog.keys()),
        "changed": sorted(
            m for m in catalog.keys() & prior.keys() if catalog[m] != prior[m]
        ),
    }
    for role in DEFAULTS:
        incumbent = roles.get(role) or last_good[role]
        eligible = {m: v for m, v in catalog.items() if valid(m, v["rates"], role)}
        prev = old.get("pending", {}).get(role)
        # Spend slots on new or repriced models rather than repeating last week's losers.
        last = old.get("results", {}).get(role, {})
        unseen = {
            m: v for m, v in eligible.items() if m not in last or prior.get(m) != v
        }
        pool = or_catalog.shortlist(
            unseen if len(unseen) >= 3 else eligible, role, incumbent, week
        )
        changed = [
            m
            for m in changes["added"] + changes["changed"]
            if m in eligible and m != incumbent
        ]
        if changed and not set(changed).intersection(pool):
            pick = or_catalog.shortlist(
                {m: eligible[m] for m in changed}, role, incumbent, week
            )[0]
            pool = [pick] + pool[:2]
        if prev and prev["model"] in eligible and prev["model"] not in pool:
            pool = pool[:2] + [prev["model"]]
        if incumbent in eligible:
            pool.insert(0, incumbent)
        if not pool:
            raise Stop("No eligible models")

        def measure(m, role=role, eligible=eligible):
            return probe(key, role, m, eligible[m]["rates"], week)

        with ThreadPoolExecutor(max_workers=3) as executor:
            futures = {m: executor.submit(copy_context().run, measure, m) for m in pool}
            results = {m: future.result() for m, future in futures.items()}
        if not any(r["passed"] for r in results.values()):
            raise Stop("No successful " + role + " benchmark")
        audit[role] = results
        chosen, next_pick = decide(incumbent, results, eligible, prev, week)
        if next_pick:
            pend[role] = next_pick
        if chosen not in eligible:
            chosen = None
        # A first dead week uses Sol, keeping the previous ID for recovery and comparisons.
        if chosen == incumbent and chosen and results[chosen]["passed"] == 0:
            chosen = None
        roles[role] = chosen
        if chosen:
            last_good[role] = chosen
            prices[chosen] = eligible[chosen]["rates"]
        if DEFAULTS[role] in eligible:
            prices[DEFAULTS[role]] = eligible[DEFAULTS[role]]["rates"]
        else:
            prices.pop(DEFAULTS[role], None)
        if chosen != old.get("roles", DEFAULTS).get(role):
            notes.append(
                f"{role}: {incumbent} → {chosen or 'Sol (subscription fallback)'}"
            )
        elif next_pick:
            notes.append(
                f"{role}: {next_pick['model']} won the first round. Retesting next week."
            )
    doc = {
        "v": 1,
        "week": week,
        "checked": time.time(),
        "roles": roles,
        "last_good": last_good,
        "prices": prices,
        "pending": pend,
        "catalog": catalog,
        "changes": changes,
        "results": audit,
        "scanned": len(rows),
        "reserved": saved(folder / "research-spend.json").get("reserved"),
    }
    if old:
        atomic(folder / "routes.previous.json", old)
    atomic(folder / f"check-{week}.json", doc)
    atomic(path, doc)
    total = sum(r["cost"] for group in audit.values() for r in group.values())
    return (
        f"OpenRouter: checked {len(rows)} models, tested {sum(map(len, audit.values()))} role matches. Recorded test cost ${total:.4f}.\n"
        + ("\n".join(notes) or "No route changes.")
    )


def main():
    if not metered_enabled():
        raise Stop("Metered OpenRouter access is disabled for this profile")
    folder = directory()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    week = (datetime.now(timezone.utc).date().toordinal() - 1) // 7
    with os.fdopen(_open_lock(folder / "weekly.lock"), "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        key = _openrouter_key()
        if not key:
            raise Stop("OPENROUTER_API_KEY is not available in this profile")
        print(refresh(key, week))
