"""Offline policy contract matrix; run with python3 -BS -m evaluation.decisions."""

import json
from collections import Counter
from copy import deepcopy

import policy
from . import baseline


NOW = 1_000_000  # Synthetic epoch seconds; never read the real clock.
MODELS = {  # Preset roles from GUIDE.md, independent of both implementations.
    'reason': 'Sol', 'visual': 'Terra', 'creative': 'Sonnet', 'quick': 'Haiku',
    'review': 'Opus', 'finish': 'Fable', 'lead': 'Astra',
    'bulk': 'OpenRouter bulk', 'extract': 'OpenRouter extraction',
}


def slot(used, seconds_left=172_800):
    return {'used': used, 'reset': NOW + seconds_left}


def readings(**overrides):
    return {
        'gpt': slot(15), 'claude': slot(20), 'session': slot(25, 7_200),
        'fable': slot(30), 'openrouter': {'used': 5, 'limit': 25}, **overrides,
    }


def case(id_, requested, mode, expected, usage, *, explicit=False, subs=True, because=None):
    return id_, dict(requested=requested, mode=mode, subscriptions_only=subs,
                     usage=usage, explicit=explicit, now=NOW), expected, because


# Expected routes are literal for both versions, not sampled from the original.
CASES = (
    # GUIDE.md: conserve GPT at 82% far from reset, not near it.
    case('gpt-82-far', 'reason', 'professional', 'creative', readings(gpt=slot(82))),
    case('gpt-82-near', 'reason', 'professional', 'reason', readings(gpt=slot(82, 43_199))),
    case('gpt-82-at-12h', 'reason', 'professional', 'reason', readings(gpt=slot(82, 43_200))),
    case('gpt-82-outside-12h', 'reason', 'professional', 'creative', readings(gpt=slot(82, 43_201))),
    case('gpt-82-everyday', 'reason', 'everyday', 'quick', readings(gpt=slot(82))),
    case('gpt-82-exceptional', 'reason', 'exceptional', 'reason', readings(gpt=slot(82))),
    case('named-sol-at-82', 'Sol', 'professional', 'reason', readings(gpt=slot(82)), explicit=True),
    case('claude-not-healthy-at-65', 'reason', 'professional', 'reason', readings(gpt=slot(82), claude=slot(65))),
    case('claude-session-not-healthy-at-65', 'reason', 'professional', 'reason',
         readings(gpt=slot(82), session=slot(65, 600))),
    # Inclusive percentage thresholds, with cases on either side.
    case('claude-below-65', 'quick', 'everyday', 'quick', readings(claude=slot(64.99))),
    case('claude-at-65', 'quick', 'everyday', 'reason', readings(claude=slot(65))),
    case('claude-above-65', 'quick', 'everyday', 'reason', readings(claude=slot(65.01))),
    case('gpt-below-80', 'reason', 'professional', 'reason', readings(gpt=slot(79.99))),
    case('gpt-at-80', 'reason', 'professional', 'creative', readings(gpt=slot(80))),
    case('gpt-above-80', 'reason', 'professional', 'creative', readings(gpt=slot(80.01))),
    case('claude-below-80', 'review', 'professional', 'review', readings(claude=slot(79.99))),
    case('claude-at-80', 'review', 'professional', 'reason', readings(claude=slot(80))),
    case('claude-above-80', 'review', 'professional', 'reason', readings(claude=slot(80.01))),
    case('weekly-below-90', 'finish', 'exceptional', 'finish', readings(claude=slot(89.99, 600))),
    case('weekly-at-90', 'finish', 'exceptional', 'reason', readings(claude=slot(90, 600))),
    case('weekly-above-90', 'finish', 'exceptional', 'reason', readings(claude=slot(90.01, 600))),
    # A session can ease at 90%; a weekly window cannot.
    case('session-inside-15m', 'review', 'exceptional', 'review', readings(session=slot(90, 899))),
    case('session-at-15m', 'review', 'exceptional', 'review', readings(session=slot(90, 900))),
    case('session-outside-15m', 'review', 'exceptional', 'reason', readings(session=slot(90, 901))),
    case('session-below-90-outside-15m', 'review', 'exceptional', 'review', readings(session=slot(89.99, 901))),
    case('session-above-90-outside-15m', 'review', 'exceptional', 'reason', readings(session=slot(90.01, 901))),
    # Elapsed readings are unknown, not reset to 0% or treated as current exhaustion.
    case('session-reset-now', 'review', 'exceptional', 'reason', readings(session=slot(100, 0)),
         because='usage data is missing'),
    case('gpt-reset-elapsed', 'reason', 'professional', 'reason', readings(gpt=slot(100, -1))),
    case('gpt-reset-in-one-second', 'reason', 'professional', 'creative', readings(gpt=slot(100, 1))),
    case('missing-gpt', 'reason', 'professional', 'reason', readings(gpt={})),
    case('missing-all', 'review', 'professional', 'reason', {}, because='usage data is missing'),
    case('missing-claude-session', 'reason', 'professional', 'reason', readings(gpt=slot(82), session={})),
    case('missing-fable', 'finish', 'exceptional', 'review', readings(fable={}),
         because='usage data is missing'),
    # Explicit names bypass soft limits but not an exhausted specialist or paid gate.
    case('named-terra-under-pressure', 'Terra', 'professional', 'visual', readings(gpt=slot(95)), explicit=True),
    case('named-haiku-below-100', 'Haiku', 'everyday', 'quick', readings(session=slot(99.99, 1)), explicit=True),
    case('named-haiku-at-100', 'Haiku', 'everyday', 'reason', readings(session=slot(100, 1)),
         explicit=True, because='usage is exhausted'),
    case('named-fable-exhausted', 'Fable', 'exceptional', 'review', readings(fable=slot(100, 1)),
         explicit=True, because='usage is exhausted'),
    case('named-opus-weekly-exhausted', 'Opus', 'professional', 'reason', readings(claude=slot(100, 1)),
         explicit=True, because='usage is exhausted'),
    case('named-astra-exhausted', 'Astra', 'exceptional', 'reason', readings(gpt=slot(100, 1)),
         explicit=True, because='usage is exhausted'),
    # Sol is the fallback route label even when the decision says it cannot run.
    case('both-subscriptions-exhausted', 'reason', 'professional', 'reason',
         readings(gpt=slot(100), claude=slot(100)), because='no subscription has room left'),
    case('named-bulk-subscriptions-only', 'OpenRouter bulk', 'everyday', 'reason', readings(),
         explicit=True, because='subscriptions only'),
    case('named-extract-subscriptions-only', 'OpenRouter extraction', 'professional', 'reason', readings(),
         explicit=True, because='subscriptions only'),
    # Pure eligibility decisions only; these cases never dispatch paid work.
    case('paid-below-reserve', 'bulk', 'everyday', 'bulk', readings(openrouter={'used': 23.99, 'limit': 30}), subs=False),
    case('paid-at-reserve', 'bulk', 'everyday', 'reason', readings(openrouter={'used': 24, 'limit': 30}),
         subs=False, explicit=True, because='budget reserve'),
    case('paid-above-reserve', 'bulk', 'everyday', 'reason', readings(openrouter={'used': 24.01, 'limit': 30}),
         subs=False, because='budget reserve'),
    case('paid-below-lower-key-reserve', 'extract', 'professional', 'extract',
         readings(openrouter={'used': 8.99, 'limit': 10}), subs=False),
    case('paid-at-lower-key-reserve', 'extract', 'professional', 'reason',
         readings(openrouter={'used': 9, 'limit': 10}), subs=False, because='budget reserve'),
    case('paid-meter-missing', 'extract', 'professional', 'reason', readings(openrouter={}),
         subs=False, explicit=True, because='usage is unknown'),
)

# Custom routing does not call decide; only the classifier has a stock alias switch.
# Test that switch directly, separate from the decision counts. No model sees this text.
ALIAS_CHECKS = (
    ('stock-fable-alias', {'text': 'Use Fable', 'stock_aliases': True}, 'exceptional', None),
    ('custom-fable-alias-disabled', {'text': 'Use Fable', 'stock_aliases': False}, 'everyday', None),
)


def evaluate():
    versions = {'baseline': baseline, 'revised': policy}
    counts = {name: {'route_counts': Counter(), 'model_counts': Counter()} for name in versions}
    mismatches = []

    def compare(rows, *, classify=False):
        results = []
        for id_, inputs, expected, because in rows:
            actuals = {}
            for version, module in versions.items():
                if classify:
                    tier, reason = module.classify(**inputs)
                    actual = tier
                    outcome = {'tier': tier, 'expected_tier': expected}
                else:
                    route, reason = module.decide(**deepcopy(inputs))
                    actual = route
                    model = MODELS.get(route, '<unknown>')
                    counts[version]['route_counts'][route] += 1
                    counts[version]['model_counts'][model] += 1
                    outcome = {'route': route, 'expected_route': expected, 'model': model}
                outcome.update(reason=reason, expected_reason_contains=because)
                if actual != expected or not reason.strip() or (because and because not in reason):
                    mismatches.append({'id': id_, 'version': version})
                actuals[version] = outcome
            results.append({'id': id_, 'inputs': inputs, 'results': actuals})
        return results

    return {'cases': compare(CASES), 'alias_checks': compare(ALIAS_CHECKS, classify=True),
            'versions': counts, 'mismatches': mismatches}


def main():
    report = evaluate()
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
    return int(bool(report['mismatches']))


if __name__ == '__main__':
    raise SystemExit(main())
