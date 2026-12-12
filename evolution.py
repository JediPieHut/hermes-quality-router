"""Read the weekly OpenRouter results at dispatch, not at plugin import."""

import json
import math
import re
import time
from pathlib import Path

DEFAULTS = {
    "bulk": "deepseek/deepseek-v4.1-flash-1017",
    "extract": "google/gemini-4-neon",
}
CEILINGS = {"bulk": (0.35, 1.5), "extract": (3.0, 15.0)}
BASE = {DEFAULTS["bulk"]: (0.30, 1.2), DEFAULTS["extract"]: (3.0, 15.0)}


def directory():
    from hermes_constants import get_hermes_home

    return Path(get_hermes_home()) / "plugin-data" / "quality-router"


def valid(model, rates, role="extract"):
    return (
        isinstance(model, str)
        and re.fullmatch(
            r"[a-z0-9][a-z0-9_-]{0,62}/[a-zA-Z0-9][a-zA-Z0-9._-]{0,126}", model
        )
        and model.split("/")[0] not in ("openrouter", "anthropic", "openai")
        and isinstance(rates, (tuple, list))
        and len(rates) == 2
        and all(
            type(n) in (float, int) and math.isfinite(n) and 0 < n <= cap
            for n, cap in zip(rates, CEILINGS[role])
        )
    )


def read():
    try:
        d = json.loads((directory() / "routes.json").read_text())
        if d["v"] != 1 or not 0 <= time.time() - d["checked"] < 15 * 86400:
            return {}, {}
        rates = {k: tuple(v) for k, v in d["prices"].items() if valid(k, v)}
        return {
            r: m
            for r, m in d["roles"].items()
            if r in DEFAULTS and valid(m, rates.get(m), r)
        }, rates
    except FileNotFoundError:
        return DEFAULTS.copy(), BASE.copy()
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return {}, {}
