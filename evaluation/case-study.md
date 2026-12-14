# Routing case study

One held-out pair is revealing. "Build a CLI for turning a directory of photos into a contact sheet." and "Make a command-line utility that generates a contact sheet from a folder of photos" ask for the same job. Both require handling of rotation and unreadable files, plus repeatable tests, so both belong in Professional.

Hermes Quality Router Auto chose Everyday twice. The revised rules recognise requested actions and deliverables in context. They send the second to Professional, but the first still goes to Everyday.

I set the benchmark requirements. AI agents implemented them, wrote the synthetic prompts and labelled them, and a separate blind AI review followed. Six handpicked pairs flagged flips. They are examples, not an estimate.

After 60 development requests, the policy was frozen and tested once on 120 unseen English requests, 40 per tier. Tier matches rose from 46 to 61 of 120. The revision fixed 17 and lost 2.

Paraphrase agreement fell from 28 to 22 of 30 pairs. Pairs with both versions right stayed at 11.

No model answers, money or production accuracy were measured.

I kept the revised rules on a separate branch. If I ask for the same thing twice in different words, I want the same mode both times. On that test the original did better.

[See the results and both regressions](results.md) · [Run the offline checks](README.md) · [Read the labelled requests](final.jsonl)

**Project status, 14 December 2026:** [Hermes Quality Router](https://github.com/JediPieHut/hermes-quality-router) is an independent plugin. [NousResearch/hermes-agent#168765](https://github.com/NousResearch/hermes-agent/pull/168765) is an open catalogue submission, not an accepted upstream contribution. It does not submit this experiment.
