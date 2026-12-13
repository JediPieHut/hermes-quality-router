"""Verify the frozen benchmark archive without reclassifying the final set.

This pins the archived candidate. Keep it on an immutable tag or under versioned
archive paths when changing the live policy; use a new holdout for future tuning
and evaluation rather than updating this freeze in place.
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path


COUNTS = {'dev': 60, 'final': 120}
PINS = (
    'policy.py', 'evaluation/score.py', 'evaluation/decisions.py', 'evaluation/check.py',
    'evaluation/probes.json', 'evaluation/locks.json', 'test_auto.py',
    'evaluation/results/dev.json', 'evaluation/results/decisions.json',
)
CLASSIFIERS = ('original', 'majority', 'revised')
# Expected outcomes for the archived subscription-only, non-explicit finish request.
FINISH_SCENARIO = {
    'everyday': ('reason', 'Sol'),
    'professional': ('review', 'Opus'),
    'exceptional': ('finish', 'Fable'),
}


def _unique_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f'freeze.json: duplicate key {key!r}')
        obj[key] = value
    return obj


def _check_freeze(root):
    freeze = json.loads((root / 'evaluation/freeze.json').read_bytes(), object_pairs_hook=_unique_keys)
    if not isinstance(freeze, dict):
        raise ValueError('freeze.json: expected a flat object with file digests')
    for name in PINS:
        expected = freeze.get(name)
        if not isinstance(expected, str) or not re.fullmatch(r'[0-9a-f]{64}', expected):
            raise ValueError(f'freeze.json: invalid or missing SHA-256 for {name}')
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f'{name}: SHA-256 mismatch against freeze.json')


def _read_json(directory, name, score):
    return score._parse_json((directory / name).read_bytes(), name)


def _same_json(actual, expected):
    # Python equality silently equates True with 1; keep JSON types distinct.
    return json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)


def _check_prompts(splits, probes, normalize):
    if (not isinstance(probes, list) or not probes or any(
            not isinstance(probe, dict) or not isinstance(probe.get('prompt'), str)
            or not normalize(probe['prompt']) for probe in probes)):
        raise ValueError('probes.json: expected a nonempty list of records with prompts')
    excluded = {normalize(probe['prompt']) for probe in probes}
    seen = set()
    for split, rows in splits.items():
        for row in rows:
            prompt = normalize(row['prompt'])
            if prompt in excluded:
                raise ValueError(f'{split}.jsonl: probe prompt overlap at {row["id"]!r}')
            if prompt in seen:
                raise ValueError(f'{split}.jsonl: duplicate normalized prompt at {row["id"]!r}')
            seen.add(prompt)


def _audit_report(report, split, rows, majority, score):
    name = f'results/{split}.json'

    def require(ok, detail):
        if not ok:
            raise ValueError(f'{name}: {detail}')

    require(isinstance(report, dict) and report.get('split') == split, 'wrong split')
    require(report.get('tiers') == list(score.TIERS), 'wrong tier order')
    require(report.get('majority_tier') == majority, 'wrong dev majority tier')
    saved = report.get('predictions')
    require(isinstance(saved, list) and len(saved) == len(rows), 'wrong prediction count')
    for record, row in zip(saved, rows):
        require(isinstance(record, dict), 'prediction is not an object')
        for field in ('id', 'family', 'gold', 'ambiguous'):
            source = 'label' if field == 'gold' else field
            require(_same_json(record.get(field), row[source]),
                    f'prediction {row["id"]!r} has mismatched {field}')
        tiers = record.get('predictions')
        require(isinstance(tiers, dict) and set(tiers) == set(CLASSIFIERS)
                and all(tier in score.TIERS for tier in tiers.values()),
                f'prediction {row["id"]!r} has invalid classifier tiers')
        require(tiers['majority'] == majority, f'prediction {row["id"]!r} disagrees with dev majority')

    recomputed, route_mix = {}, {}
    for name_ in CLASSIFIERS:
        triples = [(r['gold'], r['predictions'][name_], score._normalize(r['family'])) for r in saved]
        recomputed[name_] = score.metrics(triples)
        recomputed[name_]['clear_only'] = score.metrics(
            triple for r, triple in zip(saved, triples) if not r['ambiguous'])
        counts = Counter(pred for _, pred, _ in triples)
        route_mix[name_] = {
            'routes': {FINISH_SCENARIO[tier][0]: count for tier, count in counts.items()},
            'models': {FINISH_SCENARIO[tier][1]: count for tier, count in counts.items()},
        }
    require(_same_json(report.get('classifiers'), recomputed), 'classifier metrics do not match predictions')
    require(_same_json(report.get('accuracy_delta_revised_minus_original'), score.family_bootstrap(saved)),
            'paired bootstrap does not match predictions')
    require(_same_json(report.get('route_mix'), route_mix), 'route mix does not match saved tiers')


def _run_cli(root, score, *args):
    try:
        result = subprocess.run([sys.executable, '-BS', '-m', *args], cwd=root,
                                capture_output=True, timeout=60, check=True)
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode('utf-8', errors='replace').strip()
        raise ValueError(f'{args[0]} CLI failed (exit {exc.returncode}): {detail}') from exc
    return score._parse_json(result.stdout, f'{args[0]} CLI output')


def check_archive(root, expected_counts=COUNTS):
    _check_freeze(root)
    from . import score

    directory = root / 'evaluation'
    dev, final = score.load_inputs(directory, 'final')  # Validate both locks. No inference.
    splits = {'dev': dev, 'final': final}
    for split, rows in splits.items():
        expected = expected_counts[split]
        if len(rows) != expected:
            raise ValueError(f'{split}.jsonl: expected {expected} rows, got {len(rows)}')
    _check_prompts(splits, _read_json(directory, 'probes.json', score), score._normalize)
    majority = score.majority_tier(dev)
    reports = {}
    for split, rows in splits.items():
        reports[split] = _read_json(directory, f'results/{split}.json', score)
        _audit_report(reports[split], split, rows, majority, score)

    expected = _read_json(directory, 'results/decisions.json', score)
    for name, saved, args in (
        ('dev', reports['dev'], ('evaluation.score', '--split', 'dev')),
        ('decisions', expected, ('evaluation.decisions',)),
    ):
        if not _same_json(_run_cli(root, score, *args), saved):
            raise ValueError(f'results/{name}.json does not match deterministic CLI output')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        check_archive(Path(__file__).resolve().parents[1])
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f'archive check failed: {exc}\n')
    print('Archive verified: dev reproduced, final predictions audited, decisions reproduced.')


if __name__ == '__main__':
    main()
