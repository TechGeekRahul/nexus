# ADR 0008: Labelled-question scorecard

The quality gate grades `evals/datasets/qa.jsonl` with the ask agent. Each question either names the quote that must be cited or expects the answer `insufficient evidence`. The corpus is those quotes, each wrapped as untrusted text. The stand-in model returns the labelled quote and nothing else, so the run does not need an API key.

Citation accuracy is the share of questions whose citation is that quote and that source. Abstention accuracy is the share of questions with no quote that stay unanswered. `evals/thresholds.yaml` holds the minimums. `make eval` writes `evals/reports/<timestamp>.md` and exits 1 when a score is underneath its minimum. CI runs the same command.

An external judge such as DeepEval is not part of this gate. Those scores need a live model, and this gate has to be the same on every pull request.
