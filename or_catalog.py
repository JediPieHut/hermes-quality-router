"""Parse OpenRouter's decoded model list for weekly challenger selection."""

import re
from decimal import Decimal, InvalidOperation

_ID = re.compile(
    r"[a-z0-9]+(?:[._-][a-z0-9]+)*/[a-z0-9]+(?:[._-][a-z0-9]+)*",
    re.ASCII | re.IGNORECASE,
)
_EXCLUDED = re.compile(
    r"(?:^|[._-])(?:auto|free|preview|latest|experimental|alpha|beta|deprecated|router)"
    r"[0-9]*(?:$|[._-])",
    re.ASCII | re.IGNORECASE,
)
_BLOCKED_VENDORS = {"anthropic", "openai", "openrouter", "router"}
_MAJOR_VENDORS = {
    "amazon",
    "baidu",
    "cohere",
    "deepseek",
    "google",
    "ibm-granite",
    "meta-llama",
    "microsoft",
    "minimax",
    "mistralai",
    "moonshotai",
    "nvidia",
    "qwen",
    "stepfun",
    "tencent",
    "x-ai",
    "xiaomi",
    "z-ai",
}
_CAPS = {"bulk": (0.35, 1.5), "extract": (3, 15)}


def _vendor(model_id):
    return model_id.split("/", 1)[0].lower()


def _price(value):
    if type(value) not in (str, int, float):
        raise ValueError("Invalid token price")
    price = Decimal(str(value))
    if not price.is_finite() or price < 0:
        raise ValueError("Invalid token price")
    return price


def _rates(pricing):
    if not isinstance(pricing, dict) or not isinstance(
        pricing.get("overrides", []), list
    ):
        return None

    try:
        # Keep the highest per-token price in each direction across all windows.
        prompt = output = Decimal(0)
        for window in (pricing, *pricing.get("overrides", [])):
            if (
                not isinstance(window, dict)
                or window.get("tiers") not in (None, [])
                or _price(window.get("request", 0)) != 0
            ):
                return None
            window_prompt = _price(window.get("prompt"))
            completion = _price(window.get("completion"))
            reasoning = _price(window.get("internal_reasoning", 0))
            if not (
                0 < window_prompt <= Decimal("0.0001")
                and 0 < completion <= Decimal("0.0005")
                and reasoning <= Decimal("0.0005")
            ):
                return None
            # Every window must have positive rates representable as floats.
            if not float(window_prompt) or not float(completion):
                return None
            prompt = max(prompt, window_prompt)
            output = max(output, completion, reasoning)
        return [float(prompt.scaleb(6)), float(output.scaleb(6))]
    except (InvalidOperation, ValueError):
        return None


def parse(rows: list) -> dict:
    """Return eligible models keyed by ID, with conservative USD per million rates."""
    catalog = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        model_id = row.get("id")
        if not isinstance(model_id, str) or not _ID.fullmatch(model_id):
            continue
        vendor, slug = model_id.lower().split("/")
        if (
            vendor in _BLOCKED_VENDORS
            or _EXCLUDED.search(slug)
            or _EXCLUDED.search(vendor)
        ):
            continue
        parameters = row.get("supported_parameters")
        if (
            not isinstance(parameters, list)
            or "tools" not in parameters
            or "tool_choice" not in parameters
            or not any(
                name in parameters for name in ("max_tokens", "max_completion_tokens")
            )
        ):
            continue
        architecture = row.get("architecture")
        if not isinstance(architecture, dict):
            continue
        inputs = architecture.get("input_modalities")
        if (
            not isinstance(inputs, list)
            or "text" not in inputs
            or architecture.get("output_modalities") != ["text"]
        ):
            continue
        context, created = row.get("context_length"), row.get("created")
        if (
            type(context) is not int
            or context < 65536
            or type(created) is not int
            or created < 0
            or "expiration_date" not in row
            or row["expiration_date"] is not None
            or row.get("tiers") not in (None, [])
        ):
            continue
        rates = _rates(row.get("pricing"))
        if rates is not None:
            catalog[model_id] = {
                "id": model_id,
                "created": created,
                "rates": rates,
                "context": context,
            }
    return catalog


def shortlist(catalog: dict, role: str, incumbent: str, week: int) -> list:
    """Choose one recent, one low-cost and one rotating challenger."""
    if role not in _CAPS:
        raise ValueError(f"Unknown role: {role}")
    max_input, max_output = _CAPS[role]
    remaining = {
        model_id
        for model_id, model in catalog.items()
        if model_id != incumbent
        and model["rates"][0] <= max_input
        and model["rates"][1] <= max_output
    }
    selected = []
    vendors = set()
    for slot in range(3):
        if not remaining:
            break
        pool = {
            model_id for model_id in remaining if _vendor(model_id) not in vendors
        } or remaining
        pool = {
            model_id for model_id in pool if _vendor(model_id) in _MAJOR_VENDORS
        } or pool
        if slot == 0:
            pick = min(
                pool, key=lambda model_id: (-catalog[model_id]["created"], model_id)
            )
        elif slot == 1:
            pick = min(
                pool, key=lambda model_id: (sum(catalog[model_id]["rates"]), model_id)
            )
        else:
            by_vendor = {}
            for model_id in sorted(pool):
                by_vendor.setdefault(_vendor(model_id), []).append(model_id)
            vendor_cycle, vendor_index = divmod(week, len(by_vendor))
            options = by_vendor[sorted(by_vendor)[vendor_index]]
            pick = options[vendor_cycle % len(options)]
        selected.append(pick)
        remaining.remove(pick)
        vendors.add(_vendor(pick))
    return selected
