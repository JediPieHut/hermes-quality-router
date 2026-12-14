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

_QUOTED = re.compile(r"```.*?```|`[^`]*`|\"[^\"]*\"|“[^“”]*”|‘[^‘’]*’|(?<!\w)'[^']*'(?!\w)", re.S)
_NEW_SENTENCE = re.compile(r"\s+[A-Z]")
_NEW_CLAUSE = re.compile(r"\s+(?:then|but|instead|just)\b", re.I)
_CONDUIT = re.compile(r"\bconduit\b", re.I)
_CONDUIT_HEADER = re.compile(r"^[\s>*-]*conduit(?:\s+instructions)?\s*:", re.I)
_LEAD = r"(?:(?:please|kindly|now|then|and|can you|could you|would you|will you|i want you to|let'?s)\s+)*"
_FABLE = re.compile(r"^\W*" + _LEAD + r"(?:use|run|switch to|go with|route (?:this )?to|send (?:this )?to|ask|try)\s+(?:the\s+)?fable\b", re.I)
_PREFIX = re.compile(r"^[\s>*-]*" + _LEAD + r"(?:just\s+)?", re.I)
_CLAUSE = re.compile(r";|(?:,\s*|\s+)(?:and then|but|instead,?(?! of\b))\s+|,\s*(?=(?:then|just)\b)", re.I)
_DEEP_ACTION = r"(?:audit|analy[sz]e|diagnose|debug|investigate|troubleshoot|reconcile|refactor|implement|deploy)"
_COORD = re.compile(
    r"(?:[:,]\s*|\s+and\s+)(?=(?:(?:now|then|please)\s+)?(?:write|draft|rewrite|design|build|compare|verify|test|"
    + _DEEP_ACTION + r")\s)", re.I)
_INTENT = re.compile(r"\b(?:please|(?:can|could|will|would|should) (?:you|we|i)|"
                     r"(?:i|we)(?: (?:need|want|meant|could use)|(?:'d| would) (?:like|appreciate))|"
                     r"you to|help (?:me|us))\b", re.I)
_HOW_TO = re.compile(r"^how (?:do|can|should) (?:i|we)\b", re.I)
_RESTRICTIVE = re.compile(r"^(?:do not|don'?t) (?:just|only|merely)\b", re.I)
_RULED_OUT = re.compile(
    r"^(?:(?:i(?:'m| am)\s+)?not(?! (?:sure|certain)\b)|no(?!,)|never|"
    r"(?:i |we )?(?:do not|don'?t)|skip|rather than|instead of)\b", re.I)
_LEADING_LIMIT = re.compile(r"^(?:without|rather than|instead of)\b", re.I)
_LIMIT = re.compile(r"\b(?:without|rather than|instead of|except|not (?:a|an|the|to|\w+ing)|no need to|"
                    r"do not|don'?t|does not|doesn'?t|did not|didn'?t|never)\b", re.I)
_FACT = re.compile(
    r"^(?:what|who|where|when|which|is|are|does|do|why|how (?:many|much|long|old|far|do|does))\b|"
    r"^(?:define|explain (?:the meaning of|what))\b", re.I)
_LOOKUP = re.compile(r"\b(?:spell|pronounce|define|meaning of|what (?:is|are|does|do)|"
                     r"what [^,;?!]{1,60}\bmeans?)\b", re.I)
_ROUTINE = re.compile(
    r"^(?:lowercase|uppercase|capitalize|spell)\b|"
    r"^(?:fix|correct|remove|change|update|edit)\s+(?:(?:the|a|an|one|this)\s+)?"
    r"(?:typos?|spelling|punctuation|capitalization|dates?|titles?|headings?)\b|"
    r"^(?:translate|format)\b[^,;]{0,60}\b(?:titles?|headings?|dates?)\b", re.I)
_CREATE_ACTION = r"(?:write|draft|rewrite|compose|deliver|produce|create|prepare|give me|pitch)"
_CODE_ACTION = r"(?:fix|repair|add|update|change|set up|generate|translate|optimi[sz]e|port|test)"
_REQUEST = re.compile(r"\b(?:" + _CREATE_ACTION + "|" + _CODE_ACTION + r"|"
    r"(?:i |we )?need|build|make|design|devise|give|review|verify|summari[sz]e|"
    r"help(?: (?:me|us))?(?: with)?|polish|plan|outline|work out|figure out|"
    r"put together|schedule|specify|evaluate|compare|use)\b", re.I)
_GOVERNOR = re.compile(r"(?:(?:i |we )?need|help|use)\b", re.I)
_EMBEDDED = re.compile(r"\bto (?=(?:" + _CREATE_ACTION + "|" + _CODE_ACTION + "|" + _DEEP_ACTION + r")\b)", re.I)
_PRO_ACTION = re.compile(r"\b" + _DEEP_ACTION + r"\b", re.I)
_PRO_INFLECTED = re.compile(r"\b(?:analy[sz]|audit|debugg|diagnos|investigat|implement|refactor|deploy)"
                           r"(?:e?d|ing)\b", re.I)
_TEST_WORK = re.compile(r"\b(?:and|then) (?:add|run|write)\b[^,;]{0,30}\btests?\b", re.I)
_CODE = re.compile(r"\b(?:code|script|function|bug|repo|api|sql|regex|parser|unit tests?|ci)\b", re.I)
_LANGUAGE = re.compile(r"\b(?:python|ruby|javascript|typescript|java|rust|golang|php|bash|swift|kotlin)\b", re.I)
_CODE_WORK = re.compile(r"^" + _CODE_ACTION + r"\b", re.I)
_TARGET = re.compile(r"^\s+(?:for|to|in)\s+", re.I)
_FAILURE = re.compile(r"\b(?:crash(?:es|ed|ing)?|fails?|failed|failing|throws?|threw|hangs?|"
                      r"freezes?|drops?)\b", re.I)
_PRO_SCOPE = re.compile(
    r"^(?:map out|look into)\b|"
    r"^(?:compare|evaluate|test)\b[^,;]{0,100}\b(?:against|versus|with|for)\b|"
    r"^verify\b[^,;]{0,100}\bagainst\b|"
    r"^(?:plan|schedule|specify|design|devise|build)\b[^,;]{0,100}\b(?:so|how to|account(?:s|ing)? for|"
    r"that (?:handles?|respects?|distinguishes?)|to \w+ whether)\b", re.I)
_LEGACY_PRIORITY = re.compile(r"^(?:(?:this is|it is)\s+(?:(?:a|an|the)\s+)?)?"
                              r"(?:flagship|high[- ]stakes|go all out)\b", re.I)
_EX = re.compile(
    r"\b(?:flagship|high[- ]stakes|go all out|all[- ]out (?:effort|push)|mission[- ]critical|"
    r"business strateg(?:y|ies)|investor (?:pitch|deck|update)|"
    r"(?:important|crucial|critical|dream) (?:job )?application)\b", re.I)
_PITCH_TO_INVESTORS = re.compile(r"\bpitch(?: deck)? to investors\b", re.I)
_PRO_ARTIFACT = re.compile(
    r"\b(?:code|coding|script|function|bug|repo|api|sql|regex|analysis|report|spec|architecture|"
    r"polic(?:y|ies)|process(?:es)?|procedures?|workflows?|"
    r"strateg(?:y|ies)|migrations?|protocols?|tests?|verification|utilit(?:y|ies)|tools?|"
    r"diagnostic\w*|troubleshooting|outlines?|story|essay|article|chapter|blog post|speech|screenplay|"
    r"newsletter|proposal|cover letter|novel)\b", re.I)
_STRUCTURE = re.compile(r"\b(?:plans?|checklists?|rules?)\b", re.I)
_PROJECT_PLAN = re.compile(r"\b(?:project|test|business|rollback) plans?\b", re.I)
_CREATE = re.compile(r"^" + _CREATE_ACTION + r"\s+", re.I)
_ASSEMBLE = re.compile(r"^(?:put together|build|make|design|devise)\b", re.I)
_SUBJECT_END = re.compile(r"[,.:;]|\s+(?:for|to|of|in|with|on|about|that|which|who)\s+", re.I)
_STAKE_AUDIENCE = re.compile(r"^\s+for\s+(?:(?:a|an|the|my|our|your|their)\s+)?", re.I)
_READY = re.compile(r"\b(?:final|finished|fully formed|[\w-]{1,24}-ready|ready-to-[\w-]{1,24})\b", re.I)
_PROVISIONAL = re.compile(r"\b(?:outline|initial|rough|options|prototype|first draft)\b", re.I)
_TECHNICAL = re.compile(r"\b(?:code|function|bug|tests?|migrations?|architecture|integration|plans?|"
                        r"implementation|settings|procedures?|checklists?|reports?|summar(?:y|ies))\b", re.I)
_SMALL = re.compile(r"\b(?:sentence|typo|spelling|punctuation|one line|quick)\b", re.I)
_CREATIVE = re.compile(r"\b(?:concept|pitch|speech|story|statement|performance|creative work)\b", re.I)
_BRIEF = re.compile(r"\b(?:must|should|has to|needs to|audience|readers?|listeners?|viewers?)\b", re.I)
_CONSEQUENCE = re.compile(r"\b(?:will|must) (?:decide|determine)\b", re.I)


def _sentences(text):
    # Keep a sentence boundary when sentence-ending quoted material is followed
    # by a new sentence, but never expose words inside the quote as instructions.
    text = text or ""
    def mask(match):
        ending = match[0][-2:-1]
        if ending in (".", "?", "!") and _NEW_SENTENCE.match(text, match.end()):
            return ". "
        if ending == "," and _NEW_CLAUSE.match(text, match.end()):
            return ", "
        return " "

    text = _QUOTED.sub(mask, text)
    return [part for line in text.splitlines() if not _CONDUIT_HEADER.match(line)
            for part in re.split(r"(?<=[.!?])\s+", line)
            if part.strip() and not _CONDUIT.search(part)]


def _clauses(sentence):
    # Contrast can reopen a request; coordination alone cannot end a negation.
    for clause in _CLAUSE.split(" ".join(sentence.replace("’", "'").split())):
        clause = clause.lstrip(", ")
        scoped = _PREFIX.sub("", clause, count=1)
        if _LEADING_LIMIT.match(scoped) or _RESTRICTIVE.match(scoped):
            clause = clause.partition(",")[2].lstrip()
            scoped = _PREFIX.sub("", clause, count=1)
        if not scoped or _RULED_OUT.match(scoped):
            continue
        for request in _COORD.split(_LIMIT.split(clause, maxsplit=1)[0]):
            yield request.strip()


def _action(clause, intent):
    """Find a directive, including an action governed by an expressed request."""
    lead = _PREFIX.match(clause)
    start = lead.end() if lead else 0
    request = _REQUEST.match(clause, start)
    if (not request and intent) or (request and _GOVERNOR.match(clause, start)):
        embedded = _EMBEDDED.search(clause, start)
        if embedded:
            return clause[embedded.end():]
    if not request and intent and not _PRO_ACTION.match(clause, start):
        request = _REQUEST.search(clause, max(start, intent.end()))
        if request:
            return clause[request.start():]
    return clause[start:]


def _exceptional(clause, subject, context, detailed_brief):
    if _TECHNICAL.search(subject) or _PROVISIONAL.search(subject) or _SMALL.search(subject):
        return False
    if _LEGACY_PRIORITY.match(clause):
        return True
    if not _CREATE.match(clause):
        return clause.lower().startswith(("help ", "polish ", "review ")) and bool(_EX.search(subject))
    if _EX.search(subject):
        return True
    audience = _STAKE_AUDIENCE.match(context)
    if audience and _EX.match(context, audience.end()):
        return True
    pitch = _PITCH_TO_INVESTORS.search(subject + context)
    if pitch and pitch.start() < len(subject):
        return True
    if _CREATIVE.search(subject) and _CONSEQUENCE.search(clause):
        return True
    return bool(_READY.search(subject) and (_CREATIVE.search(subject) or detailed_brief))


def classify(text, *, stock_aliases=True):
    """Return (tier, reason). Quoted text, negated phrases and Conduit lines are ignored."""
    sents = _sentences(text)
    exceptional = stock_aliases and any(_FABLE.search(s) for s in sents)
    clauses = [clause for sentence in sents for clause in _clauses(sentence)]
    detailed_brief = any(_BRIEF.search(clause) for clause in clauses)
    professional = False
    for clause in clauses:
        if exceptional:
            break
        intent = _INTENT.search(clause) or _HOW_TO.match(clause)
        action = _action(clause, intent)
        if _ROUTINE.match(action) or _LOOKUP.search(action):
            continue
        technical = _CODE.search(clause)
        factual = _FACT.match(clause)
        if technical and _FAILURE.search(clause) and (not factual or re.match(r"^why\b", clause, re.I)):
            professional = True
        if factual and not intent:
            continue
        if (_PRO_ACTION.match(action) or _TEST_WORK.search(clause) or
            (intent and (_PRO_ACTION.search(clause) or _PRO_INFLECTED.search(clause)))):
            professional = True
        if _PRO_SCOPE.search(action):
            professional = True
        request = _REQUEST.match(action)
        if technical and _LANGUAGE.search(clause) and (intent or request or re.match(r"^an?\s", clause, re.I)):
            professional = True
        # Match the requested artifact, not topics named in its purpose or context.
        payload = action[request.end():] if request else action
        boundary = _SUBJECT_END.search(payload)
        subject, context = (payload[:boundary.start()], payload[boundary.start():]) if boundary else (payload, "")
        if _CODE_WORK.match(action) and (_CODE.search(subject) or (_TARGET.match(context) and _CODE.search(context))):
            professional = True
        if (_exceptional(action, subject, context, detailed_brief) or
            (action != clause and _LEGACY_PRIORITY.match(clause) and not _TECHNICAL.search(subject))):
            exceptional = True
        elif request:
            structure = _STRUCTURE.search(subject)
            if _PRO_ARTIFACT.search(subject) or _PROJECT_PLAN.search(subject) or (structure and (
                _STRUCTURE.search(subject, structure.end()) or (detailed_brief and len(clause.split()) >= 12)
            )):
                professional = True
            elif _PROJECT_PLAN.search(context) and (_CREATE.match(action) or _ASSEMBLE.match(action)):
                professional = True
    if exceptional:
        why = ("Auto picked Exceptional. The worker depends on availability." if stock_aliases
               else "Auto picked Exceptional. Worker roles come from your configuration.")
        return "exceptional", why
    if professional:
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
