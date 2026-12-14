# What Auto got right

The frozen candidate matched 61 of 120 labels, up from 46. It corrected 17 requests and lost two that the original got right. Both accuracy and macro-F1 improved on both splits, so the candidate met the [retention rule](protocol.md). The recommendation is to keep the experiment on this branch, not replace the default. It still missed 59 requests and became less consistent across paraphrases.

The original and revised policies each classified every final request once. [Reproduction steps and definitions](README.md) · [Final data](final.jsonl) · [Machine-readable results](results/final.json)

## Final test

120 requests in 90 families. The most common development label was Everyday. The constant predictor always returns it.

| Classifier | Correct | Accuracy | Macro-F1 | Under | Over | Pairs agreeing | Both correct |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Original | 46/120 | 38.3% | 0.259 | 74 | 0 | 28/30 | 11/30 |
| Always Everyday | 40/120 | 33.3% | 0.167 | 80 | 0 | 30/30 | 10/30 |
| Revised | 61/120 | 50.8% | 0.466 | 59 | 0 | 22/30 | 11/30 |

Accuracy rose 12.5 percentage points. The paired 95% family bootstrap interval was +5.8 to +19.8 points. Excluding the three flagged requests leaves 117. Accuracy and macro-F1 were 37.6% and 0.258 for the original, 32.5% and 0.163 for the constant, 49.6% and 0.455 for the revision.

P / R means precision / recall. No classifier over-routed here. That does not establish a zero over-routing rate elsewhere. The revised policy chose Exceptional only ten times. It got those ten right but missed the other 30.

| Label (n) | Original P / R | Always Everyday P / R | Revised P / R |
| --- | ---: | ---: | ---: |
| Everyday (40) | 35.4% / 100.0% | 33.3% / 100.0% | 41.2% / 100.0% |
| Professional (40) | 85.7% / 15.0% | 0.0% / 0.0% | 84.6% / 27.5% |
| Exceptional (40) | 0.0% / 0.0% | 0.0% / 0.0% | 100.0% / 25.0% |

Confusion matrices: read each row across as the number predicted Everyday / Professional / Exceptional.

| Actual label | Original E / P / X | Always Everyday E / P / X | Revised E / P / X |
| --- | ---: | ---: | ---: |
| Everyday | 40 / 0 / 0 | 40 / 0 / 0 | 40 / 0 / 0 |
| Professional | 34 / 6 / 0 | 40 / 0 / 0 | 29 / 11 / 0 |
| Exceptional | 39 / 1 / 0 | 40 / 0 / 0 | 28 / 2 / 10 |

### Where the rules broke

The revised classifier looks for a requested action and its object. It discounts incidental vocabulary, quoted instructions and work the user ruled out. On the contact-sheet pair, it recognised “Make a command-line utility” but missed “Build a CLI”. Both versions originally went to Everyday. Only the first wording quoted here moved to Professional.

Both regressions went from Professional to Everyday. Find the full prompts by ID in [final.jsonl](final.jsonl):

- `672bba7a8b7c5a3717a56c63`: a library sampling plan. The original matched “report” in “how to report uncertainty”. The revision missed the planning work and dropped that incidental signal.
- `a4967a1a70d53371952403d7`: a tested R join for a train timetable. “Report rows” triggered the old rule. The new rules missed “tested R join” and did not recognise the verification work. Its paraphrase explicitly asked for an R script and stayed Professional.

Matching both wordings matters. The original often agreed with itself by returning Everyday twice. The revision split more pairs without increasing the number where it got both right.

## Development

[60 requests](dev.jsonl) in 42 families. [Predictions and full metrics](results/dev.json). These results describe the examples used to develop the rules.

| Classifier | Correct | Accuracy | Macro-F1 | Under | Over | Pairs agreeing | Both correct |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Original | 25/60 | 41.7% | 0.223 | 35 | 0 | 17/18 | 6/18 |
| Always Everyday | 24/60 | 40.0% | 0.190 | 36 | 0 | 18/18 | 6/18 |
| Revised | 54/60 | 90.0% | 0.892 | 6 | 0 | 14/18 | 13/18 |

Accuracy rose 48.3 points (paired 95% interval +34.4 to +63.1). Excluding two flagged requests leaves 58. Accuracy and macro-F1 were 41.4% and 0.223 for the original, 39.7% and 0.189 for the constant, 89.7% and 0.889 for the revision.

| Label (n) | Original P / R | Always Everyday P / R | Revised P / R |
| --- | ---: | ---: | ---: |
| Everyday (24) | 41.4% / 100.0% | 40.0% / 100.0% | 80.0% / 100.0% |
| Professional (22) | 50.0% / 4.5% | 0.0% / 0.0% | 100.0% / 90.9% |
| Exceptional (14) | 0.0% / 0.0% | 0.0% / 0.0% | 100.0% / 71.4% |

| Actual label | Original E / P / X | Always Everyday E / P / X | Revised E / P / X |
| --- | ---: | ---: | ---: |
| Everyday | 24 / 0 / 0 | 24 / 0 / 0 | 24 / 0 / 0 |
| Professional | 21 / 1 / 0 | 22 / 0 / 0 | 2 / 20 / 0 |
| Exceptional | 13 / 1 / 0 | 14 / 0 / 0 | 4 / 0 / 10 |

### What changed before the freeze

The first revision got 53/60. An independent Opus review found that relying on the opening verb missed ordinary requests. Sol changed how the rules handle conversational phrasing, technical failures and work after a small edit. The next revision reached 54/60. A further pass generalised the action checks without changing that score.

The reviewer challenged the fix with variations outside the benchmark. A separate check on nine problem cases recovered four. Five still fell to Everyday: “Clean up this Python code.”, “Convert this Python script to JavaScript.”, “Why does my function return None?”, “This is our flagship launch, write the announcement.” and “I'm preparing my investor pitch, can you help?” The review did not clear the candidate for release.

The [six known pairs](probes.json) went from six flips to none. All 12 revised predictions matched their proposed labels. These were selected failures, not part of either score. The gap between 90.0% in development and 50.8% on the final set shows why these checks cannot stand in for unseen requests. Wording, task mix and deliberate class balance all limit what this experiment can tell us about real traffic.

## Subscription decisions

[48 preset scenarios](results/decisions.json) met the same literal expectations on both versions, plus two separate stock alias checks. At 82% GPT usage with healthy Claude meters, Professional reasoning went to Sonnet with 43,201 seconds left and Sol with 43,200. The matrix also checks the session boundary, missing and expired readings, exhaustion, the reserve and explicit overrides. Naming a metered role could not bypass subscriptions only.

The decision rules were unchanged. One existing limitation remains: a named Astra request with exhausted GPT can fall back to Sol on the same subscription. With both subscriptions exhausted the policy still returns Sol and warns neither has room. A route label cannot guarantee capacity.

## Model mix and cost

Each prediction gets one simulated `finish` request with healthy meters and subscriptions only. This deliberately exercises the tier gate. It does not estimate how often a coordinator would request that role.

| Split and classifier | reason / Sol | review / Opus | finish / Fable |
| --- | ---: | ---: | ---: |
| Final, original | 113 | 7 | 0 |
| Final, always Everyday | 120 | 0 | 0 |
| Final, revised | 97 | 13 | 10 |
| Development, original | 58 | 2 | 0 |
| Development, always Everyday | 60 | 0 | 0 |
| Development, revised | 30 | 20 | 10 |

The revision would use specialist subscriptions more often in this scenario. The benchmark sent no requests to models. There are no measured token volumes for comparable answers or applicable dated prices here. Cash savings are unmeasured, and subscription capacity has no assigned cash value. Nothing in these scores measures answer quality.
