"""Synthetic tests for the offline classifier benchmark."""

import hashlib
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

from evaluation import score


class MetricsTests(unittest.TestCase):
    def test_confusion_metrics_and_family_consistency(self):
        rows = [
            ('everyday', 'everyday', 'a'),
            ('professional', 'everyday', 'a'),
            ('everyday', 'professional', 'b'),
            ('professional', 'exceptional', 'b'),
            ('exceptional', 'exceptional', 'single'),
        ]
        actual = score.metrics(rows)
        self.assertEqual(actual['n'], 5)
        self.assertEqual(actual['matrix'], [[1, 1, 0], [1, 0, 1], [0, 0, 1]])
        self.assertEqual((actual['under'], actual['over']), (1, 2))
        self.assertAlmostEqual(actual['accuracy'], 2 / 5)
        self.assertAlmostEqual(actual['macro_f1'], (1 / 2 + 2 / 3) / 3)
        self.assertEqual(actual['per_tier']['exceptional'], {
            'precision': 1 / 2, 'recall': 1, 'f1': 2 / 3, 'support': 1,
        })
        self.assertEqual(actual['consistency'], {'n': 2, 'consistent': 1, 'rate': 1 / 2})

    def test_empty_subset_and_missing_tiers(self):
        actual = score.metrics([])
        self.assertEqual(actual['n'], 0)
        self.assertIsNone(actual['accuracy'])
        self.assertIsNone(actual['macro_f1'])
        self.assertIsNone(actual['consistency']['rate'])
        self.assertEqual(score.metrics([('everyday', 'everyday', 'a')])['macro_f1'], 1 / 3)


def row(id, family, prompt, label='everyday', *, ambiguous=False, split='dev'):
    return dict(id=id, family=family, prompt=prompt, label=label, ambiguous=ambiguous,
                tags=['synthetic'], split=split, provenance={'source': 'fictional'})


class ToyPolicy:
    def __init__(self, predicted, model_prefix):
        self.predicted = predicted
        self.classified = []
        self.decisions = []
        self.MODELS = {tier: f'{model_prefix}-{tier}' for tier in score.TIERS}

    def classify(self, prompt):
        self.classified.append(prompt)
        return self.predicted[prompt], 'toy classification'

    def decide(self, requested, tier, subscriptions_only, usage, *, explicit, now):
        self.decisions.append((requested, tier, subscriptions_only, usage, explicit, now))
        return tier, 'toy decision'


class EvaluationTests(unittest.TestCase):
    def test_paired_scoring_reuses_each_prediction_and_routes_it_once(self):
        dev = [row('d1', 'A', 'Practice one', 'professional', ambiguous=True),
               row('d2', 'A', 'Practice two', 'professional'), row('d3', 'B', 'Practice three')]
        final = [row('f1', 'C', 'Toy prompt one', split='final'),
                 row('f2', ' c ', 'Toy prompt two', ambiguous=True, split='final'),
                 row('f3', 'D', 'Toy prompt three', 'exceptional', split='final')]
        prompts = [r['prompt'] for r in final]
        original = ToyPolicy(dict(zip(prompts, ['professional', 'professional', 'exceptional'])), 'orig')
        revised = ToyPolicy(dict(zip(prompts, ['everyday'] * 3)), 'rev')
        report = score.evaluate(final, dev, original, revised)
        self.assertEqual(original.classified, prompts)
        self.assertEqual(revised.classified, prompts)
        self.assertEqual(report['majority_tier'], 'professional')
        self.assertEqual([(r['id'], r['gold']) for r in report['predictions']],
                         [('f1', 'everyday'), ('f2', 'everyday'), ('f3', 'exceptional')])
        self.assertEqual(report['predictions'][-1]['predictions'], {
            'original': 'exceptional', 'majority': 'professional', 'revised': 'everyday',
        })
        self.assertEqual(report['classifiers']['original']['consistency']['n'], 1)
        self.assertEqual(report['classifiers']['original']['clear_only']['n'], 2)
        self.assertEqual(report['classifiers']['original']['clear_only']['accuracy'], 1 / 2)
        self.assertEqual(report['route_mix']['majority']['models'], {'orig-professional': 3})
        self.assertEqual(report['route_mix']['original']['routes'], {'professional': 2, 'exceptional': 1})
        self.assertEqual(report['route_mix']['revised']['models'], {'rev-everyday': 3})
        self.assertEqual(len(original.decisions), 6)
        self.assertEqual(len(revised.decisions), 3)
        for requested, tier, subs, usage, explicit, now in original.decisions + revised.decisions:
            self.assertEqual((requested, subs, explicit, now), ('finish', True, False, 1000000))
            self.assertEqual(usage, {name: {'used': 40, 'reset': 1259200}
                                     for name in ('gpt', 'claude', 'session', 'fable')})
        delta = report['accuracy_delta_revised_minus_original']
        self.assertEqual(delta['estimate'], 1 / 3)
        self.assertEqual(delta['interval'], [-1, 1])
        self.assertEqual(delta, score.family_bootstrap(report['predictions']))

    def test_majority_ties_follow_tier_order(self):
        self.assertEqual(score.majority_tier([{'label': 'exceptional'}, {'label': 'professional'}]),
                         'professional')


class MemoryDirectory:
    def __init__(self, dev, final):
        def jsonl(rows):
            return ''.join(json.dumps(r) + '\n' for r in rows).encode()

        self.files = {'dev.jsonl': jsonl(dev), 'final.jsonl': jsonl(final)}
        self.files['locks.json'] = json.dumps({
            name: hashlib.sha256(self.files[name + '.jsonl']).hexdigest()
            for name in ('dev', 'final')
        }).encode()
        self.reads = []

    def __truediv__(self, name):
        def read_bytes():
            self.reads.append(name)
            if name not in self.files:
                raise FileNotFoundError(name)
            return self.files[name]

        return SimpleNamespace(read_bytes=read_bytes)


class InputTests(unittest.TestCase):
    def setUp(self):
        self.dev = [row('d1', 'A', 'Practice one')]
        self.final = [row('f1', 'B', 'Toy prompt', split='final')]

    def test_cli_default_reads_only_dev_and_prints_deterministic_json(self):
        directory = MemoryDirectory(self.dev, self.final)
        del directory.files['final.jsonl']
        original = ToyPolicy({'Practice one': 'everyday'}, 'orig')
        revised = ToyPolicy({'Practice one': 'professional'}, 'rev')
        outputs = []
        for arguments in ([], ['--split', 'dev']):
            with (patch.object(score, 'DATA_DIR', directory),
                  patch.object(score, '_load_policies', return_value=(original, revised)),
                  redirect_stdout(io.StringIO()) as stdout):
                score.main(arguments)
            outputs.append(stdout.getvalue())
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(json.loads(outputs[0])['split'], 'dev')
        self.assertEqual(directory.reads, ['locks.json', 'dev.jsonl'] * 2)

    def test_cli_final_validates_both_splits_and_scores_final_only(self):
        directory = MemoryDirectory(self.dev, self.final)
        original = ToyPolicy({'Toy prompt': 'everyday'}, 'orig')
        revised = ToyPolicy({'Toy prompt': 'professional'}, 'rev')
        with (patch.object(score, 'DATA_DIR', directory),
              patch.object(score, '_load_policies', return_value=(original, revised)),
              redirect_stdout(io.StringIO()) as stdout):
            score.main(['--split', 'final'])
        parsed = json.loads(stdout.getvalue())
        self.assertEqual(parsed['split'], 'final')
        self.assertEqual([r['id'] for r in parsed['predictions']], ['f1'])
        self.assertEqual(directory.reads, ['locks.json', 'dev.jsonl', 'final.jsonl'])

    def test_final_requires_unabbreviated_opt_in(self):
        directory = MemoryDirectory(self.dev, self.final)
        with (patch.object(score, 'DATA_DIR', directory),
              patch.object(score, '_load_policies'),
              redirect_stderr(io.StringIO()),
              self.assertRaises(SystemExit) as exc):
            score.main(['--spl', 'final'])
        self.assertEqual(exc.exception.code, 2)
        self.assertEqual(directory.reads, [])

    def test_bad_digest_aborts_before_policy_load(self):
        directory = MemoryDirectory(self.dev, self.final)
        directory.files['dev.jsonl'] = b'not valid JSON either'
        with (patch.object(score, 'DATA_DIR', directory),
              patch.object(score, '_load_policies') as load_policies,
              redirect_stdout(io.StringIO()) as stdout,
              redirect_stderr(io.StringIO()) as stderr,
              self.assertRaises(SystemExit) as exc):
            score.main([])
        load_policies.assert_not_called()
        self.assertEqual(exc.exception.code, 2)
        self.assertEqual(stdout.getvalue(), '')
        self.assertIn('dev.jsonl: SHA-256 mismatch', stderr.getvalue())

    def test_hashed_rows_still_require_valid_schema(self):
        for field, value in [('label', 'Everyday'), ('ambiguous', 0), ('family', ' '),
                             ('id', []), ('split', 'final'), ('tags', [1]), ('prompt', None)]:
            with self.subTest(field=field):
                directory = MemoryDirectory([dict(self.dev[0], **{field: value})], self.final)
                with self.assertRaisesRegex(ValueError, rf'dev\.jsonl:1: .*{field}'):
                    score.load_inputs(directory, 'dev')

    def test_final_rejects_each_kind_of_cross_split_overlap(self):
        for key, value in [('id', 'd1'), ('family', ' ａ '), ('prompt', '  PRACTICE\tONE ')]:
            with self.subTest(key=key):
                directory = MemoryDirectory(self.dev, [dict(self.final[0], **{key: value})])
                with self.assertRaisesRegex(ValueError, rf'overlap.*{key}'):
                    score.load_inputs(directory, 'final')

    def test_unverified_baseline_is_not_compiled(self):
        directory = MemoryDirectory(self.dev, self.final)
        directory.files['baseline.py'] = b'not valid Python either'
        with self.assertRaisesRegex(ValueError, r'baseline\.py: SHA-256 mismatch'):
            score._load_baseline(directory)

    def test_verified_baseline_executes_the_bytes_that_were_hashed(self):
        directory = MemoryDirectory(self.dev, self.final)
        source = b'def classify(text):\n    return ("everyday", text)\n'
        directory.files['baseline.py'] = source
        with patch.object(score, 'BASELINE_SHA256', hashlib.sha256(source).hexdigest()):
            self.assertEqual(score._load_baseline(directory).classify('Toy'), ('everyday', 'Toy'))
        self.assertEqual(directory.reads, ['baseline.py'])
