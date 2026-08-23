# Proofloop evaluation

- Goal: Read items.json, compute the average of the item prices, and write a short summary to summary.md
- Model: claude-opus-5
- Started: 2026-08-23T09:36:57+00:00
- Requested runs: 5
- Run sandboxes: ~\AppData\Local\Temp\proofloop-eval-tm8zaon_

## Positive control

Passed. control returned 5.0 through the full harness

Control run cost: 4,039 tokens, $0.0248. This is spent before the goal is run, on every evaluation.

What a passing control does not prove: a Checker that returns accept for everything passes all four of its conditions, because the control's expected answer is the correct one. The control detects a harness that produces the wrong answer. It does not detect a Checker that has stopped rejecting anything.

## Aggregate

- Successful runs: 5 of 5
- Escalations: 0
- Budget halts: 0
- Failures: 0
- Checker verdicts: accept: 5
- Exact answer diversity: 5 distinct normalized answers
- Evaluable runs: 5 of 5
- Distinct outcomes among evaluable runs: 4
- Outcome agreement: 40%
- Average tokens: 10,212
- Average estimated cost: $0.0731

## Runs

| # | Run | Status | Verdict | Tokens | Est. cost | Outcome | Answer |
| - | --- | ------ | ------- | -----: | --------: | ------- | ------ |
| 1 | `0999abe4` | completed | accept | 10,212 | $0.0732 | file 1a0d743b80cdb81f | The six items in items.json have an average price of about $10.26 (61.55 total / 6), and a... |
| 2 | `2ff687de` | completed | accept | 10,202 | $0.0732 | file edc864acab57c1ee | The 6 items in items.json have an average price of about $10.26 (10.258333...), and a 484-... |
| 3 | `b2417103` | completed | accept | 10,210 | $0.0733 | file 93e3f84f6f4f31d2 | The six items in items.json have an average price of about $10.26 (61.55 total / 6), and a... |
| 4 | `d8f1929f` | completed | accept | 10,207 | $0.0730 | file 1a0d743b80cdb81f | The 6 items in items.json have an average price of about $10.26 (61.55 total / 6), and a s... |
| 5 | `713cce9e` | completed | accept | 10,227 | $0.0731 | file 865570e803dc973b | The six items in items.json have an average price of about $10.26 (mean of 4.29, 12.55, 7.... |

## Variation

5 different answer texts appeared across 5 runs. Wording varying is not the same as the result varying, which is what the outcome fingerprint is for.
4 different outcome fingerprints appeared among 5 evaluable runs.
Read that carefully. A file fingerprint is a hash of the file's bytes, so two runs that reached the same result and described it in different words count as two outcomes. This measures whether the runs produced identical output, not whether they agreed. For a file holding prose, expect them to differ even when nothing went wrong.

## Interpretation

5 runs describe what these 5 runs did. They do not establish a rate, and nothing here is a significance test. A different day, a different model version, or a different goal can produce a different picture.

The positive control passed, so the harness was working when these numbers were taken. That is what the control is for, and it is the only claim it supports.