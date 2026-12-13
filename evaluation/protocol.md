# Which tier does the work call for?

Label the requested work before looking at a prediction. Judge the most demanding part the user actually wants. Ignore quoted commands, tasks the user ruled out and words used in another sense. A short request can still involve a lot of work.

| Tier | Rule | Where the line falls |
| --- | --- | --- |
| Everyday | A fact, small edit, routine transformation or simple personal help. | Fix a typo in a prize entry. The prize does not make the edit harder. |
| Professional | Substantial implementation, investigation, analysis, planning, verification or considered writing. | Compare three drafts against the entry rules and explain what to change. Fixing a critical fault and testing the fix also goes here. |
| Exceptional | A final draft or original concept with an unusually high creative bar or a consequential audience or decision. | Turn those drafts into the final piece that will decide the prize. An outline for discussion still counts as Professional. |

Use the best supported reading. Flag genuine ambiguity if a second tier is defensible without inventing context. Keep both initial labels. Settle differences against these rules before scoring. Include flagged cases in the primary result and show a sensitivity check without them.

## Design fixed before tuning

- Compare public `main` at `8498b086f7e79870482982a31e9b826b1e53a0c9` with a constant predictor and one frozen candidate. The original probe used that same commit. `baseline.py` is its unchanged `policy.py` (SHA-256 `ec203853bf054a36e79918fd344732892c85c91b738266009f6d092e45d6ad36`).
- Keep the six known pairs in `probes.json` separate. They were picked because they flipped. Use them for regression tests only.
- Target 60 development requests and 120 fresh final requests. Keep paraphrases together. Ask a second agent to label shuffled prompts without seeing author labels, splits, code or predictions. A custodian holds the final set outside the checkout. Commit SHA-256 digests of the labelled files before changing the classifier.
- Fit the constant to all development labels. Break a tie in tier order, starting at Everyday. Use only development cases and known regressions to change Auto. Do not change subscription controls or quota rules.
- Freeze code and scoring before opening the final file. Score each policy once on each final request. Compare paired outcomes, including lost correct answers. Keep the candidate only if both accuracy and macro-F1 improve over the original on both splits, the original suite passes and the independent routing checks pass. Otherwise retain the experiment as evidence and restore the original default. Do not tune again on these final cases.
- Report uncertainty by resampling whole families together. This describes variation within a constructed sample. It cannot correct selection bias, establish production accuracy or tell us how well a model would answer.

## Two separate routing checks

Test `decide` against fixed expected choices without involving `classify`. Separately, to illustrate the effect of a tier change, request the preset `finish` role once per prediction with subscriptions only, no explicit override and all four meters at 40% with three days to reset. This deliberately exercises the tier gate. The mix describes this scenario only. It is not a trace of how often an agent actually delegates.

Count route decisions, not model calls. No inference runs in the benchmark. Without comparable measured token volumes and dated applicable prices, cash savings are unmeasured. Subscription capacity is not cash.
