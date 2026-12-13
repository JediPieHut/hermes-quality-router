"""Synthetic tests for the sealed benchmark archive audit."""

import hashlib
import json
import sys
import unittest
from pathlib import PurePosixPath
from types import SimpleNamespace
from unittest.mock import patch

from evaluation import check, score
from test_score import ToyPolicy, row


class MemoryPath:
    def __init__(self, files, name=PurePosixPath('.')):
        self.files = files
        self.name = name

    def __truediv__(self, part):
        return MemoryPath(self.files, self.name / part)

    def __fspath__(self):
        return str(self.name)

    def read_bytes(self):
        return self.files[str(self.name)]


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.dev = [row('d', 'practice', 'Stack the red blocks.')]
        self.final = [row('f', 'held-out', 'Sort the yellow blocks.', ambiguous=True, split='final')]
        self.files = {'policy.py': b'frozen candidate', 'evaluation/score.py': b'frozen scorer'}
        self.root = MemoryPath(self.files)
        self.store('evaluation/freeze.json', {
            name: self.digest(name) for name in ('policy.py', 'evaluation/score.py')
        } | {'note': 'other entries do not change the required pins'})
        self.store('evaluation/probes.json', [{'prompt': 'Put away the green blocks.'}])
        self.write_rows()
        for split, rows in (('dev', self.dev), ('final', self.final)):
            predicted = {r['prompt']: 'everyday' for r in rows}
            report = score.evaluate(rows, self.dev, ToyPolicy(predicted, 'old'),
                                    ToyPolicy(predicted, 'new'))
            self.store(f'evaluation/results/{split}.json', report | {'split': split})
        self.store('evaluation/results/decisions.json', {'mismatches': []})

    def digest(self, name):
        return hashlib.sha256(self.files[name]).hexdigest()

    def store(self, name, data):
        self.files[name] = json.dumps(data).encode()

    def write_rows(self):
        for split, rows in (('dev', self.dev), ('final', self.final)):
            self.files[f'evaluation/{split}.jsonl'] = ''.join(json.dumps(r) + '\n' for r in rows).encode()
        self.store('evaluation/locks.json', {
            split: self.digest(f'evaluation/{split}.jsonl') for split in ('dev', 'final')
        })

    def check_archive(self):
        check.check_archive(self.root, expected_counts={'dev': 1, 'final': 1})

    def test_only_dev_and_decisions_are_executed(self):
        expected = [
            ('evaluation.score', '--split', 'dev'),
            ('evaluation.decisions',),
        ]
        stdout = [self.files[f'evaluation/results/{name}.json'] for name in ('dev', 'decisions')]
        with (patch.object(score, 'evaluate', side_effect=AssertionError('audit must not classify')),
              patch.object(score, '_load_policies', side_effect=AssertionError('do not load policy in audit')),
              patch('subprocess.run', side_effect=[SimpleNamespace(stdout=output) for output in stdout]) as run):
            self.check_archive()
        self.assertEqual([call.args[0] for call in run.call_args_list], [
            [sys.executable, '-BS', '-m', *args] for args in expected
        ])

    def test_frozen_sources_must_match(self):
        for name in ('policy.py', 'evaluation/score.py'):
            with self.subTest(name=name):
                original = self.files[name]
                self.files[name] += b' changed'
                with self.assertRaisesRegex(ValueError, rf'{name}: SHA-256 mismatch'):
                    self.check_archive()
                self.files[name] = original

    def test_counts_and_dataset_digests_are_checked(self):
        with self.assertRaisesRegex(ValueError, r'dev.*expected 60.*got 1'):
            check.check_archive(self.root)
        self.files['evaluation/final.jsonl'] += b'\n'
        with self.assertRaisesRegex(ValueError, r'final\.jsonl: SHA-256 mismatch'):
            self.check_archive()

    def test_normalized_within_split_duplicates_and_probe_leaks_are_rejected(self):
        self.dev.append(row('d2', 'practice', '  STACK\tTHE RED BLOCKS.'))
        self.write_rows()
        with self.assertRaisesRegex(ValueError, r'duplicate normalized prompt'):
            check.check_archive(self.root, expected_counts={'dev': 2, 'final': 1})
        self.dev.pop()
        self.final[0]['prompt'] = ' PUT AWAY THE GREEN BLOCKS. '
        self.write_rows()
        with self.assertRaisesRegex(ValueError, r'probe.*overlap'):
            self.check_archive()

    def test_saved_final_metadata_and_metrics_are_recomputed(self):
        name = 'evaluation/results/final.json'
        original = self.files[name]
        for field in ('id', 'family', 'gold', 'ambiguous', 'metrics', 'interval'):
            with self.subTest(field=field):
                report = json.loads(original)
                if field == 'metrics':
                    report['classifiers']['original']['clear_only']['n'] = 1
                elif field == 'interval':
                    report['accuracy_delta_revised_minus_original']['interval'][0] = 1
                else:
                    report['predictions'][0][field] = 1  # ambiguous True is not the integer 1
                self.store(name, report)
                with self.assertRaisesRegex(ValueError, r'final\.json'):
                    self.check_archive()

    def test_reproduced_cli_outputs_must_match_the_archive(self):
        dev = self.files['evaluation/results/dev.json']
        for stdout, expected in (([b'{}'], 'dev'), ([dev, b'{}'], 'decisions')):
            with self.subTest(expected=expected):
                with patch('subprocess.run', side_effect=[SimpleNamespace(stdout=out) for out in stdout]):
                    with self.assertRaisesRegex(ValueError, rf'{expected}\.json.*CLI'):
                        self.check_archive()
