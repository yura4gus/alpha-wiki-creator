# AD-07-UI Console Fixtures (SYNTHETIC — NOT REAL EVIDENCE)

All JSON files in this directory are **synthetic test fixtures** for
`scripts/alphadev_console.py` and `tests/unit/test_alphadev_console.py`.
They are not real project telemetry, quality, coverage, acceptance or benchmark
evidence and must not be cited as qualification evidence.

- `analytics-snapshot.json` — small synthetic `alphadev-analytics.snapshot/v1`
  fixture covering projects, tasks, agent runs/sessions, model profiles,
  commits, MRs, pipelines, acceptance evidence, metrics (incl. `PARTIAL` with
  zero, `UNKNOWN`, `NOT_RUN`) and an n=1 benchmark dataset
  (`INSUFFICIENT_EVIDENCE`, with `rank` present in input to prove it is
  stripped from the console view model).
- `coverage-receipt-a.json`, `coverage-receipt-b.json` — synthetic
  `alphadev.coverage-receipt/1` receipts generated with
  `tools/coverage_governance.py` from synthetic coverage reports:
  lines 9/10 and 10/20 (weighted 19/30 = 63.33%, never averaged to 70%),
  branches 3/4 and 2/6 (weighted 5/10 = 50%, never averaged to 66.67%),
  changed lines 1/2 and 2/2 (weighted 3/4 = 75%). Receipt gate status is FAIL
  for the changed-line/line thresholds, kept as source data.
- `coverage-receipt-not-run.json` — synthetic `NOT_RUN` coverage receipt with
  null counts (must remain `NOT_RUN`/null, never zero).
- `quality-receipt.json` — synthetic copy of the governance telemetry
  `alpha-wiki.engineering-quality.v1` fixture, including source `quality_score`
  and `rank` fields to prove the console strips scoring/ranking fields.
