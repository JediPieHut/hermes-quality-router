import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch


MODULE = 'evaluation.decisions'
ROOT = Path(__file__).resolve().parent


class DecisionMatrixTests(unittest.TestCase):
    def run_matrix(self, seed):
        return subprocess.run(
            [sys.executable, '-BS', '-m', MODULE], cwd=ROOT,
            env={**os.environ, 'PYTHONHASHSEED': seed}, capture_output=True,
            text=True, check=False,
        )

    def test_cli_is_deterministic_and_passes_both_versions(self):
        first = self.run_matrix('1')
        self.assertEqual(first.returncode, 0, first.stderr or first.stdout)
        second = self.run_matrix('2')
        self.assertEqual(second.returncode, 0, second.stderr or second.stdout)
        self.assertEqual(first.stdout, second.stdout)
        report = json.loads(first.stdout)
        self.assertEqual(report['mismatches'], [])

        cases = {case['id']: case for case in report['cases']}
        self.assertEqual(len(cases), len(report['cases']))
        for name, cfg in report['versions'].items():
            with self.subTest(version=name):
                self.assertEqual(cases['gpt-82-far']['results'][name]['route'], 'creative')
                self.assertEqual(cases['gpt-82-near']['results'][name]['route'], 'reason')
                self.assertEqual(cases['named-fable-exhausted']['results'][name]['route'], 'review')
                routes, models = Counter(), Counter()
                for case in cases.values():
                    result = case['results'][name]
                    self.assertEqual(result['route'], result['expected_route'], case['id'])
                    self.assertTrue(result['reason'].strip(), case['id'])
                    routes[result['route']] += 1
                    models[result['model']] += 1
                self.assertEqual(cfg['route_counts'], routes)
                self.assertEqual(cfg['model_counts'], models)
                for case_id in ('named-bulk-subscriptions-only', 'named-extract-subscriptions-only'):
                    result = cases[case_id]['results'][name]
                    self.assertEqual(result['route'], 'reason')
                    self.assertIn('subscriptions only', result['reason'])
                aliases = {case['id']: case['results'][name] for case in report['alias_checks']}
                self.assertEqual(aliases['stock-fable-alias']['tier'], 'exceptional')
                self.assertEqual(aliases['custom-fable-alias-disabled']['tier'], 'everyday')
        self.assertEqual(set(report['versions']), {'baseline', 'revised'})

    def test_wrong_route_is_reported_and_fails_for_either_version(self):
        self.assertIsNotNone(importlib.util.find_spec(MODULE), 'decision matrix is missing')
        from evaluation import baseline, decisions
        import policy

        for version, module in [('baseline', baseline), ('revised', policy)]:
            with self.subTest(version=version), contextlib.redirect_stdout(io.StringIO()) as out:
                real_decide = module.decide

                def wrong_near(**inputs):
                    if inputs['usage'].get('gpt') == {'used': 82, 'reset': 1_043_199}:
                        return 'visual', 'Injected wrong route for the near-reset case.'
                    return real_decide(**inputs)

                with patch.object(module, 'decide', side_effect=wrong_near):
                    self.assertEqual(decisions.main(), 1)
                report = json.loads(out.getvalue())
                self.assertEqual(report['mismatches'], [{'id': 'gpt-82-near', 'version': version}])
                result = next(c for c in report['cases'] if c['id'] == 'gpt-82-near')['results'][version]
                self.assertEqual(result['expected_route'], 'reason')
                self.assertEqual(result['route'], 'visual')
