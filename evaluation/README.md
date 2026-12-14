# Reproduce the routing evaluation

[Case study](case-study.md) · [Results and errors](results.md) · [Rubric and decision rule](protocol.md)

Run these commands from the repository root with Python 3.14. The evaluation uses the standard library and local policy files. It needs no Hermes profile, network access or API key. It never runs a worker.

```sh
python3 -BS -m evaluation.check
```

CI checks the saved final report against `evaluation/results/final.sha256` and runs this command. It verifies source and data hashes, checks for overlap and repeats the development and decision runs. It recomputes the final metrics from the saved predictions without classifying the final requests again.

```sh
python3 -BS -m unittest test_score test_archive test_decisions test_policy test_auto
```

To replay the six known pairs separately, the two columns below show original and revised tiers in [probe order](probes.json). Compare each adjacent pair.

```sh
python3 -BS -c 'import json, policy; from evaluation import baseline; rows = json.load(open("evaluation/probes.json")); print(*[(baseline.classify(r["prompt"])[0], policy.classify(r["prompt"])[0]) for r in rows], sep="\n")'
```

To inspect the individual reports, run the following separately. Each writes JSON to standard output.

```sh
python3 -BS -m evaluation.score --split dev
```

```sh
python3 -BS -m evaluation.decisions
```

For an independent replay of the published experiment only:

```sh
python3 -BS -m evaluation.score --split final
```

The hashes detect accidental changes. They cannot authenticate the archive if someone replaces both the files and their checksums. Compare with a trusted Git revision.

This branch includes the final set. It cannot serve as an unseen test for the next change. Keep the candidate and results together at the frozen revision or move them to a versioned archive before changing the policy. Make a fresh split for the next experiment. Do not refresh the pins to make an old score pass.

For the full plugin and Desktop suites, see [Contributing](../CONTRIBUTING.md#run-the-tests). Those suites need Hermes source and test dependencies. The benchmark does not.

## Where the labels came from

A separate Sol agent wrote 180 fictional English requests against the rubric. It chose different tasks for each split, with short requests, unrelated meanings of keywords, quoted instructions, negations and mixed tasks. No real conversations or customer records went into the files. A family groups requests with the same job and constraints. One pair varies source punctuation, so the exact answer can differ even though the task calls for the same tier.

| Split | Everyday | Professional | Exceptional | Pairs | Singletons | Flagged requests |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Development](dev.jsonl) | 24 | 22 | 14 | 18 | 24 | 2 |
| [Final](final.jsonl) | 40 | 40 | 40 | 30 | 60 | 3 |

The author chose the balance deliberately. To reconstruct the blind review order, combine both files, keep only `id` and `prompt`, sort by ID and shuffle with `random.Random(20261214).shuffle(rows)`. An independent Opus agent saw that shuffled list and the rubric, without the split, author labels, policy or predictions.

Both agents chose the same tier on all 180 requests. There were no tier disagreements to settle. The author flagged five borderline requests and the reviewer flagged two of those five. The files retain both judgements and a note on each flagged case. Agreement between two AI agents using one rubric is not independent human validation. Clear wording and shared assumptions may make these cases easier than real requests.

The custodian held the labelled final file outside the implementation checkout. Commit `ba4d53b` records [both checksums](locks.json) and only the development prompts. Commit `e62d3e4` freezes [the candidate, scorer and development evidence](freeze.json). Its direct child `3d79f78` adds the final data, predictions and result digest. This was process separation on the same host, not a security boundary. The [12 diagnostic prompts](probes.json) are separate from both splits.

## Reading the numbers

Each prediction counts once. Rows in the matrices are labels, columns are predictions. The order is Everyday, Professional, Exceptional. Predicting a lower tier counts as one under-route, even if the prediction missed by two tiers. A higher tier counts as one over-route.

Precision divides correct predictions of a tier by all predictions of that tier. Recall divides them by the number labelled with that tier. Macro-F1 averages the three tier F1 scores equally. A zero denominator gives zero. `clear_only` removes flagged requests without refitting the majority baseline.

Consistency is the fraction of multi-request families where every prediction matched the others. A constant predictor always agrees with itself, even when it is wrong. The paired bootstrap draws whole families with replacement 10,000 times using seed 8498. Each draw keeps both policies on the same requests. The interval uses the 2.5th and 97.5th percentiles of the change in request-level accuracy.

[Decision inputs and outputs](results/decisions.json) cover hypothetical meter values and permissions, including paid roles that would be eligible in a different configuration. These are pure function calls. A returned route is a choice, not proof of remaining quota, successful dispatch or answer quality.
