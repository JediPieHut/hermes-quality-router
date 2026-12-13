"""Deterministic offline benchmark for the routing classifier."""

import argparse
import hashlib
import json
import random
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from types import ModuleType

DATA_DIR = Path(__file__).resolve().parent
BASELINE_SHA256 = 'ec203853bf054a36e79918fd344732892c85c91b738266009f6d092e45d6ad36'
SPLITS = ('dev', 'final')

BOOTSTRAP_SEED = 8498
BOOTSTRAP_RESAMPLES = 10_000
CONFIDENCE = 0.95

TIERS = ('everyday', 'professional', 'exceptional')


def _ratio(num, den):
    return num / den if den else 0.0


def metrics(rows):
    """Score (gold, prediction, normalized family) triples in TIERS order."""
    matrix = [[0] * len(TIERS) for _ in TIERS]
    families = defaultdict(list)
    for gold, pred, family in rows:
        matrix[TIERS.index(gold)][TIERS.index(pred)] += 1
        families[family].append(pred)

    per_tier = {}
    for i, tier in enumerate(TIERS):
        tp = matrix[i][i]
        support = sum(matrix[i])
        predicted = sum(row[i] for row in matrix)
        per_tier[tier] = {
            'precision': _ratio(tp, predicted),
            'recall': _ratio(tp, support),
            'f1': _ratio(2 * tp, support + predicted),
            'support': support,
        }

    n = sum(row['support'] for row in per_tier.values())
    eligible = [preds for preds in families.values() if len(preds) > 1]
    consistent = sum(len(set(preds)) == 1 for preds in eligible)
    return {
        'n': n,
        'accuracy': sum(matrix[i][i] for i in range(len(TIERS))) / n if n else None,
        'macro_f1': sum(row['f1'] for row in per_tier.values()) / len(TIERS) if n else None,
        'per_tier': per_tier,
        'matrix': matrix,
        'under': sum(count for i, row in enumerate(matrix) for j, count in enumerate(row) if j < i),
        'over': sum(count for i, row in enumerate(matrix) for j, count in enumerate(row) if j > i),
        'consistency': {
            'n': len(eligible),
            'consistent': consistent,
            'rate': consistent / len(eligible) if eligible else None,
        },
    }


def _normalize(text):
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())


def majority_tier(dev_rows):
    counts = Counter(row['label'] for row in dev_rows)
    return max(TIERS, key=counts.__getitem__)  # max keeps the first tier on ties


def _percentile(samples, fraction):
    index = (len(samples) - 1) * fraction
    lower = int(index)
    upper = min(lower + 1, len(samples) - 1)
    return samples[lower] + (index - lower) * (samples[upper] - samples[lower])


def family_bootstrap(predictions):
    """Resample paired families, retaining every row in each sampled family."""
    sizes, deltas = Counter(), Counter()
    for row in predictions:
        key = _normalize(row['family'])
        gold, preds = row['gold'], row['predictions']
        sizes[key] += 1
        deltas[key] += (preds['revised'] == gold) - (preds['original'] == gold)

    groups = [(sizes[key], deltas[key]) for key in sorted(sizes)]
    rng = random.Random(BOOTSTRAP_SEED)
    samples = []
    for _ in range(BOOTSTRAP_RESAMPLES):
        size = delta = 0
        for _ in groups:
            count, difference = rng.choice(groups)
            size += count
            delta += difference
        samples.append(delta / size)
    samples.sort()
    tail = (1 - CONFIDENCE) / 2
    return {
        'estimate': sum(deltas.values()) / sum(sizes.values()),
        'interval': [_percentile(samples, tail), _percentile(samples, 1 - tail)],
        'confidence': CONFIDENCE,
        'seed': BOOTSTRAP_SEED,
        'resamples': BOOTSTRAP_RESAMPLES,
        'n_families': len(groups),
    }


def _route_mix(policy, tiers):
    routes, models = Counter(), Counter()
    for tier in tiers:
        usage = {key: {'used': 40, 'reset': 1259200}
                 for key in ('gpt', 'claude', 'session', 'fable')}
        route, _ = policy.decide('finish', tier, True, usage, explicit=False, now=1000000)
        routes[route] += 1
        models[policy.MODELS[route]] += 1
    return {'routes': dict(routes), 'models': dict(models)}


def evaluate(rows, dev_rows, original, revised):
    """Evaluate validated rows; use only dev labels to derive the majority tier."""
    majority = majority_tier(dev_rows)
    predictions = []
    for row in rows:
        orig, _ = original.classify(row['prompt'])
        rev, _ = revised.classify(row['prompt'])
        if orig not in TIERS or rev not in TIERS:
            raise ValueError(f"invalid predicted tier for {row['id']!r}")
        predictions.append({
            'id': row['id'], 'family': row['family'], 'gold': row['label'],
            'ambiguous': row['ambiguous'],
            'predictions': {'original': orig, 'majority': majority, 'revised': rev},
        })

    classifiers, route_mix = {}, {}
    for name, policy in [('original', original), ('majority', original), ('revised', revised)]:
        triples = [(r['gold'], r['predictions'][name], _normalize(r['family'])) for r in predictions]
        classifiers[name] = metrics(triples)
        classifiers[name]['clear_only'] = metrics(
            triple for r, triple in zip(predictions, triples) if not r['ambiguous'])
        route_mix[name] = _route_mix(policy, (r['predictions'][name] for r in predictions))

    return {
        'tiers': list(TIERS),
        'majority_tier': majority,
        'predictions': predictions,
        'classifiers': classifiers,
        'route_mix': route_mix,
        'accuracy_delta_revised_minus_original': family_bootstrap(predictions),
    }


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate JSON key {key!r}')
        result[key] = value
    return result


def _reject_constant(token):
    raise ValueError(f'invalid JSON constant {token!r}')


def _parse_json(raw, location):
    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_keys,
                          parse_constant=_reject_constant)
    except ValueError as exc:
        raise ValueError(f'{location}: {exc}') from exc


def _checked_bytes(directory, name, expected):
    raw = (directory / name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f'{name}: SHA-256 mismatch')
    return raw


def _read_split(directory, split, digest):
    name = f'{split}.jsonl'
    raw = _checked_bytes(directory, name, digest)
    rows, ids = [], set()
    for number, line in enumerate(raw.splitlines(), start=1):
        location = f'{name}:{number}'
        row = _parse_json(line, location)
        if not isinstance(row, dict):
            raise ValueError(f'{location}: expected a JSON object')
        for field in ('id', 'family', 'prompt'):
            value = row.get(field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f'{location}: {field} must be a nonblank string')
        if row.get('label') not in TIERS:
            raise ValueError(f'{location}: label must be one of {TIERS}')
        if not isinstance(row.get('ambiguous'), bool):
            raise ValueError(f'{location}: ambiguous must be a boolean')
        tags = row.get('tags')
        if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
            raise ValueError(f'{location}: tags must be a list of strings')
        if row.get('split') != split:
            raise ValueError(f'{location}: split must be {split!r}')
        if row['id'] in ids:
            raise ValueError(f'{location}: duplicate id')
        ids.add(row['id'])
        rows.append(row)
    if not rows:
        raise ValueError(f'{name}: expected at least one row')
    return rows


def load_inputs(directory, split):
    """Return (dev rows, selected rows) after verifying integrity and schema."""
    if split not in SPLITS:
        raise ValueError(f'unknown split {split!r}')
    locks = _parse_json((directory / 'locks.json').read_bytes(), 'locks.json')
    if (not isinstance(locks, dict) or set(locks) != set(SPLITS)
            or any(not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest)
                   for digest in locks.values())):
        raise ValueError('locks.json: expected dev and final SHA-256 hex digests')
    dev = _read_split(directory, 'dev', locks['dev'])
    if split == 'dev':
        return dev, dev
    final = _read_split(directory, 'final', locks['final'])
    for field in ('id', 'prompt', 'family'):
        if field == 'id':
            dev_values = {row[field] for row in dev}
            final_values = {row[field] for row in final}
        else:
            dev_values = {_normalize(row[field]) for row in dev}
            final_values = {_normalize(row[field]) for row in final}
        if dev_values & final_values:
            raise ValueError(f'dev/final overlap in {field}')
    return dev, final


def _load_baseline(directory):
    source = _checked_bytes(directory, 'baseline.py', BASELINE_SHA256)
    # Execute exactly the verified source bytes, not a second read or a .pyc.
    module = ModuleType('evaluation.baseline')
    module.__file__ = str(directory / 'baseline.py')
    exec(compile(source, module.__file__, 'exec', dont_inherit=True), vars(module))
    return module


def _load_policies(directory):
    original = _load_baseline(directory)
    import policy as revised

    if tuple(original.TIERS) != TIERS or tuple(revised.TIERS) != TIERS:
        raise ValueError('policy tier order does not match the benchmark')
    return original, revised


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--split', choices=SPLITS, default='dev',
                        help='which split to score (default: dev)')
    args = parser.parse_args(argv)
    try:
        dev, rows = load_inputs(DATA_DIR, args.split)
        original, revised = _load_policies(DATA_DIR)
        report = evaluate(rows, dev, original, revised)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    report['split'] = args.split
    print(json.dumps(report, sort_keys=True, separators=(',', ':'), allow_nan=False))


if __name__ == '__main__':
    main()
