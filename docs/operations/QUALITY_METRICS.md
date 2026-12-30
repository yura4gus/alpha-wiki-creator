# Alpha-Wiki Quality Metrics (Quality First)

Date: 2026-12-23. Status: **methodology correction; not a qualification result**.
This contract refines [`docs/roadmap-execution.md`](../roadmap-execution.md) §33–34,
[`BENCHMARK_PROTOCOL.md`](BENCHMARK_PROTOCOL.md) and [`READINESS_GATES.md`](READINESS_GATES.md).
Speed, tokens, tool calls, LOC and cost are secondary indicators; accepted result quality,
context retention and reaching the original engineering goal are primary.

## Acceptance weights (100 points)

| Weight block | Weight | Member metrics |
|---|---:|---|
| Task accuracy & goal completion | **25%** | Q01 Task Accuracy, Q12 Goal Completion |
| Code & architecture quality | **20%** | Q03 Code Quality, Q04 Architecture Compliance, Q05 Code Conciseness, Q14 Technical Debt Delta |
| Context retention & application | **20%** | Q07 Context Retention, Q08 Context Accuracy, Q11 Knowledge Reuse, Q15 Engineering Continuity |
| Product & business-process quality | **15%** | Q06 Product Quality, Q10 Regression Prevention |
| Rework minimization | **10%** | Q02 First-Pass Acceptance, Q09 Iteration Count |
| Autonomy & engineering discipline | **5%** | Q13 Operator Intervention |
| Speed & resource consumption | **5%** | Duration, uncached/cached/total tokens, tool calls, actual cost if available; secondary |

**95% of the assessment is quality, context, outcome and discipline; only 5% is speed/resources.**
Higher resource consumption is allowed when it is evidenced to improve accepted quality.

## Quality metrics

| ID | Metric | Acceptance criterion / measurement |
|---|---|---|
| Q01 | Task Accuracy | All mandatory requirements satisfied; acceptance oracle/checklist PASS |
| Q02 | First-Pass Acceptance | Accepted on first full verification without substantive rework |
| Q03 | Code Quality | Independent review without critical/blocker findings; severity findings recorded |
| Q04 | Architecture Compliance | Existing architectural contracts/boundaries preserved; no unapproved layer bypass |
| Q05 | Code Conciseness | No unnecessary abstractions, duplication or dead code; justified LOC vs task |
| Q06 | Product Quality | Real business scenario works end-to-end where applicable; no hand-wavy claim |
| Q07 | Context Retention | Critical decisions/constraints survive across sessions without manual recap |
| Q08 | Context Accuracy | Current verified facts/SHAs used; stale or superseded facts not applied |
| Q09 | Iteration Count | Minimum post-review correction cycles; rework iterations counted, not hidden |
| Q10 | Regression Prevention | Existing functionality and mandatory tests remain intact; regression count = 0 |
| Q11 | Knowledge Reuse | Existing decisions/patterns/receipts reused instead of re-investigated or duplicated |
| Q12 | Goal Completion | Original business/engineering goal achieved, not merely local diff delivered |
| Q13 | Operator Intervention | Minimal repeated explanations/owner interventions; count and reasons recorded |
| Q14 | Technical Debt Delta | No unjustified new debt; new/updated debt IDs and owners recorded |
| Q15 | Engineering Continuity | A new agent/session continues from prior state without losing progress or repeating work |

Priority KPI set: **Q02 First-Pass Acceptance, Q07 Context Retention, Q09 Iteration Count, Q12 Goal Completion**.

## Critical / automatic rejection

The following exclude a result from acceptance regardless of weighted score or speed:
financial integrity, security, architectural integrity, mandatory acceptance criteria, exact
SHA/evidence integrity, mandatory tests, required independent review, production authorization,
critical false-safe, unauthorized external effects. An owner may change task scope but cannot
turn an unverified fact into verified evidence.

## Verdict rules

- Report **quality verdict** and **resource verdict separately**; do not let wall-clock or
  token counts override a quality difference, and do not claim quality from LOC alone.
- Values: `PASS`, `PARTIAL`, `FAIL`, `UNKNOWN`, `NOT_RUN`; missing evidence is `UNKNOWN`.
- Critical failure → `REJECT` regardless of weighted score.
- Weighted score is computed only over measured blocks; if key quality metrics are `UNKNOWN`
  or `NOT_RUN`, verdict is `INSUFFICIENT_EVIDENCE` (not `PASS`).
- Independent code-quality rubric: critical = blocker (must fix); major = rework required;
  minor = acceptable with recorded follow-up. `Q03 PASS` requires zero critical and zero
  unresolved major findings.
- First-pass acceptance = accepted at first complete review/verification without substantive
  code changes; a review-driven fix increments Q09 and resets Q02 to rework until re-review.
- Identity basis for every score: task ID, project, source SHA, candidate SHA, session ID(s),
  independent reviewer ID, evidence path(s), UTC timestamp.
- Machine-readable contract: [`contracts/engineering-quality.schema.json`](../contracts/engineering-quality.schema.json).

## Measurement sources

| Source | Used for |
|---|---|
| Task brief + frozen acceptance oracle/tests | Q01, Q10 |
| Independent blind review | Q03, Q04, Q05, Q14 |
| Session exports / handoff receipts / context probes | Q07, Q08, Q11, Q15 |
| Git diff/LOC/duplication + architecture checks | Q04, Q05, Q14 |
| Workflow/review history | Q02, Q09 |
| Product/business E2E receipts | Q06, Q10, Q12 |
| Operator intervention log | Q13 |
| Session metrics / wall-clock | Speed/resources block only |

## Current qualification state

No longitudinal multi-session qualification has been completed yet. X2B-69 is a single-session
screening; its Quality First reassessment is in [`BENCHMARK_RESULTS_X2B-69.md`](BENCHMARK_RESULTS_X2B-69.md).
Longitudinal protocol: [`LONGITUDINAL_BENCHMARK.md`](LONGITUDINAL_BENCHMARK.md).


## AlphaDev Analytics application

Quality metrics Q01–Q15 are cross-cutting across AlphaDev Analytics screens (Overview, Code, Agents,
Models). Every score must link to task ID, project, source/candidate SHA, session ID, independent
reviewer and evidence. Overview shows accepted tasks, first-pass acceptance, completed runs, commits
and tokens; Code shows code quality/complexity/duplication/architecture/review/regressions; Agents
shows agent runs/sessions/subagents/recovery/context retention/rework; Models compares providers/
models/reasoning profiles by task class (Backend, Financial, Frontend, Architecture, Refactoring,
DevOps, Code review, Long-running). Track unique agents, agent runs, sessions and accepted tasks
separately; never infer quality from LOC, commit count or token spend. Model-performance conclusions
require repeated comparable tasks, not one experiment.


## Final AlphaDev V1 benchmark rules

- Mandatory base comparison: **A Native engineering** vs **B AlphaDev Core** (Alpha-Wiki + Agent
  Factory + OpenFlowKit + embedded prompts). **C = B + SCIP** and **D = B + SpannerCG** are optional
  experiments; D requires `SPANNERCG_INTEGRITY_PASS`. C/D do not block AlphaDev Core qualification.
- Same real task, source SHA, model/reasoning profile, mandatory project rules, acceptance criteria,
  isolated worktrees, comparable resource limits, independent blind review and acceptance oracle.
  Acceptance criteria must not change after results are seen.
- Primary: requirement accuracy, first-pass acceptance, code/architecture quality, conciseness,
  product acceptance, context retention, rework cycles, regression prevention, known-error recurrence,
  operator interventions, goal completion, technical debt delta, engineering continuity.
- Secondary (5%): wall time, active time, input/output/reasoning/cache tokens, tool calls, CPU/RAM,
  actual billed cost, cost per accepted outcome. Provider-unreported cost = `UNKNOWN`.
- Preserve X2B-69 as a single screening experiment; repeat across real task classes. Model
  performance comparison is separate from Native vs AlphaDev comparison; never mix model and system
  effects or rank models on incomparable tasks.
