"""Pure routing policy: classify a request, then decide which route to use."""
import math
import re
import time

MODELS = {
    "reason": "Sol", "visual": "Terra", "creative": "Sonnet", "quick": "Haiku",
    "review": "Opus", "finish": "Fable", "bulk": "OpenRouter bulk",
    "extract": "OpenRouter extraction", "lead": "Astra",
}
TIERS = ("everyday", "professional", "exceptional")
FALLBACK = "reason"
CLAUDE = ("creative", "quick", "review", "finish")  # Sonnet, Haiku, Opus, Fable
GPT = ("visual", "lead")  # Sol is the fallback and is never gated
PAID = ("bulk", "extract")
BUDGET, RESERVE = 25.0, 1.0
RELIEF_WEEK = 12 * 3600
RELIEF_SESSION = 15 * 60

_QUOTED = re.compile(r"```.*?```|`[^`]*`|\"[^\"]*\"|\u201c[^\u201d]*\u201d|(?<!\w)'[^']*'(?!\w)", re.S)
_NEG = re.compile(r"^(?:not|no|never|without|nothing|neither|nor|don'?t|doesn'?t|didn'?t|isn'?t|aren'?t|wasn'?t|won'?t)$", re.I)
_LEAD = r"(?:(?:please|kindly|now|then|and|can you|could you|would you|will you|i want you to|let'?s)\s+)*"
_FABLE = re.compile(r"^\W*" + _LEAD + r"(?:use|run|switch to|go with|route (?:this )?to|send (?:this )?to|ask|try)\s+(?:the\s+)?fable\b", re.I)
_EX = re.compile(
    r"\b(?:flagship|high[- ]stakes|go all out|all[- ]out (?:effort|push)|mission[- ]critical|"
    r"business strateg(?:y|ies)|investor (?:pitch|deck|update)|pitch(?: deck)? to investors|"
    r"(?:important|crucial|critical|dream) (?:job )?application)\b", re.I)
_PRO = re.compile(
    r"\b(?:code|coding|script|function|bug|debug|refactor|implement|repo|unit tests?|api|sql|regex|"
    r"analy[sz]e|analysis|report|spec|architecture|design doc|business plan|project plan|project work|"
    r"professional|deploy)\b|"
    r"\b(?:write|draft|compose)\b[^.?!]{0,30}\b(?:story|essay|article|chapter|blog post|speech|screenplay|"
    r"newsletter|proposal|cover letter|novel)\b", re.I)


def _sentences(text):
    text = _QUOTED.sub(" ", text or "")
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p for p in parts if p.strip() and not re.search(r"\bconduit\b", p, re.I)]


def _hit(pattern, sentence):
    for m in pattern.finditer(sentence):
        if not any(_NEG.match(w) for w in sentence[:m.start()].split()[-4:]):
            return True
    return False


def classify(text, *, stock_aliases=True):
    """Return (tier, reason). Quoted text, negated phrases and Conduit lines are ignored."""
    sents = _sentences(text)
    if any((stock_aliases and _FABLE.search(s)) or _hit(_EX, s) for s in sents):
        why = ("Auto picked Exceptional. The worker depends on availability." if stock_aliases
               else "Auto picked Exceptional. Worker roles come from your configuration.")
        return "exceptional", why
    if any(_hit(_PRO, s) for s in sents):
        return "professional", "This looks like code, analysis or substantial drafting."
    return "everyday", "This looks like a simple everyday request."


def _level(slot, now, session=False):
    """Return (level 0-3, exhausted, unknown). Bad, missing or stale readings are unknown at level 2."""
    slot = slot or {}
    used, reset = slot.get("used"), slot.get("reset")
    if isinstance(used, bool) or not isinstance(used, (int, float)) or not math.isfinite(used) or used < 0:
        return 2, False, True
    if reset is not None and (isinstance(reset, bool) or not isinstance(reset, (int, float)) or reset <= now):
        return 2, False, True  # window has rolled over or the reset time is bad
    if used >= 100:
        return 3, True, False
    level = 3 if used >= 90 else 2 if used >= 80 else 1 if used >= 65 else 0
    if level and reset is not None:
        left = reset - now
        if (session and left <= RELIEF_SESSION) or (not session and used < 90 and left <= RELIEF_WEEK):
            level -= 1
    return level, False, False


def _worst(usage, keys, now):
    level, out, unk = 0, False, False
    for k in keys:
        lv, ex, un = _level(usage.get(k), now, session=(k == "session"))
        level, out, unk = max(level, lv), out or ex, unk or un
    return level, out, unk


def _keys(route):
    return ("gpt",) if route in GPT else ("claude", "session") + (("fable",) if route == "finish" else ())


def _allowed(route, tier, usage, explicit, now):
    """Return (ok, why) for one non-paid route. why completes 'because ...'."""
    if route == "reason":
        return True, ""
    level, exhausted, unknown = _worst(usage, _keys(route), now)
    if exhausted:
        return False, "usage is exhausted"
    if explicit:
        return True, ""
    if route == "finish" and tier != "exceptional" or route == "review" and tier == "everyday":
        return False, "this work does not call for it"
    if route in ("review", "finish") and unknown:
        return False, "usage data is missing"
    if level >= 3:
        return False, "usage is at 90% or more"
    if route == "quick":
        bad = level >= 1
    elif route == "creative":
        bad = level >= 2 or (level >= 1 and tier == "everyday")
    else:
        bad = level >= 2 and tier != "exceptional"
    return (False, "usage is high") if bad else (True, "")


def _finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _paid_ok(usage, subscriptions_only):
    if subscriptions_only:
        return False, "subscriptions only is on"
    o = usage.get("openrouter") or {}
    used, limit = o.get("used"), o.get("limit")
    if not _finite(used) or used < 0 or (limit is not None and (not _finite(limit) or limit <= 0)):
        return False, "OpenRouter usage is unknown"
    cap = BUDGET if limit is None else min(BUDGET, limit)
    if used >= cap - RESERVE:
        return False, "the OpenRouter budget reserve is reached"
    return True, ""


def _healthy(usage, now):
    for k in ("claude", "session"):
        u = (usage.get(k) or {}).get("used")
        lv, ex, unk = _level(usage.get(k), now)
        if unk or ex or lv or u >= 65:
            return False
    return True


def decide(requested, mode, subscriptions_only, usage, explicit=False, now=None):
    """Return (route, reason). requested is a route key, mode the effective tier."""
    now = time.time() if now is None else now
    usage = usage or {}
    route, why = _decide(requested, mode, subscriptions_only, usage, explicit, now)
    if route == FALLBACK and _worst(usage, ("claude", "session"), now)[1] and _worst(usage, ("gpt",), now)[1]:
        why = "Claude and GPT usage are both exhausted, so no subscription has room left."
    return route, why


def _decide(requested, mode, subscriptions_only, usage, explicit, now):
    route = str(requested or "").strip().lower()
    route = route if route in MODELS else next((k for k, v in MODELS.items() if v.lower() == route), FALLBACK)
    tier = mode if mode in TIERS else "everyday"
    if route in PAID:
        ok, why = _paid_ok(usage, subscriptions_only)
        if ok:
            return route, "The OpenRouter budget has room."
        return FALLBACK, "Paid routes are off because %s, so Sol is used." % why
    if route == FALLBACK and not explicit and tier != "exceptional":
        lv, ex, unk = _worst(usage, ("gpt",), now)
        if (ex or (lv >= 2 and not unk)) and _healthy(usage, now):
            return ("quick" if tier == "everyday" else "creative"), \
                "GPT usage is high and Claude has plenty of room, so Claude takes this."
    chain = [route] + (["review"] if route == "finish" else []) + ([] if route == FALLBACK else [FALLBACK])
    first_why = ""
    for r in chain:
        ok, why = _allowed(r, tier, usage, explicit and r == route, now)
        if ok:
            if r == route:
                return r, "Used because you asked for it." if explicit and r != FALLBACK else "The route suits this %s work." % tier
            return r, "%s is unavailable because %s, so %s is used." % (MODELS[route], first_why, MODELS[r])
        first_why = first_why or why
    return FALLBACK, first_why
