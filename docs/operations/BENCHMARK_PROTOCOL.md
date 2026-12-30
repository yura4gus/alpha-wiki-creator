# Real Engineering Benchmark Protocol

Purpose: measure whether the Alpha-Wiki engineering system improves real development outcomes versus ordinary agent methods. This refines roadmap §33–34 and [`CODE_INTELLIGENCE.md`](CODE_INTELLIGENCE.md); it is not a new architecture.

## Quality First correction (2026-12-23)

Owner methodology correction: Alpha-Wiki is an engineering memory/discipline/quality system,
not a token-saving tool. The assessment weights are: task accuracy & goal completion 25%,
code & architecture quality 20%, context retention/application 20%, product/business quality
15%, rework minimization 10%, autonomy/discipline 5%, speed/resources 5%. **95% is quality,
context and outcome; only 5% is speed/resources.** Critical failures (financial integrity,
security, architecture, mandatory acceptance, SHA/evidence integrity, mandatory tests,
required independent review, production authorization, critical false-safe, unauthorized
external effects) reject regardless of score.

Primary metrics Q01–Q15 and verdict rules are in [`QUALITY_METRICS.md`](QUALITY_METRICS.md);
machine contract: [`contracts/engineering-quality.schema.json`](../../contracts/engineering-quality.schema.json).
Multi-session quality validation is in [`LONGITUDINAL_BENCHMARK.md`](LONGITUDINAL_BENCHMARK.md).
Report quality verdict and resource verdict separately; n=1 speed/token advantages must not
override quality/review results. Higher resource usage is allowed when it demonstrably raises
accepted quality. This correction is methodology, not a completed qualification result.

## Current state

- Methodology: prepared in this document.
- Source session: `ses_d6759af04ffekF92Xynw4uwC13` (X2B FBO / business-operations execution context).
- Task selection / freeze: **BENCH-00 to confirm and freeze**; candidate is live X2B issue `X2B-69` (CI/CD `security:source` toolchain derivative, baseline `46d46a847127ac7b65807cdd8cbedde67cf09688`). BENCH-00 must verify the live issue/MR state and confirm the task is still suitable before arms run.
- First pilot measurements **COMPLETE** (2026-12-23): X2B-69 A/B/C run; A PASS 9/9, B PASS 9/9, C FAIL 8/9 (C07 docs wording); blind review all ACCEPT, ranking B>A>C; Quality First reassessment in [`BENCHMARK_RESULTS_X2B-69.md`](BENCHMARK_RESULTS_X2B-69.md) separates quality lead (B) from resource lead (A); overall provider decision requires longitudinal benchmark. SpannerCG arm D is **NOT ADMITTED** until `SPANNERCG_INTEGRITY_PASS` (blocked EX-02).

## Task selection

Pick one real, unfinished engineering task from the source session/program with:
- objective acceptance criteria and runnable checks;
- architecture/dependency investigation, multi-file implementation and tests;
- a frozen baseline SHA and no need for production/financial/provider writes;
- no live MR/ITSPlan/deployment side effects from benchmark sessions.

Priority candidates from the X2B program: partner API → ledger → worker → verifier change; FBO business-process defect; API contract with regression tests; CI/CD optimization (`X2B-69`); bounded backend/custody/card defect. Prefer `X2B-69` for the first clean pilot because its acceptance is deterministic and local; confirm ownership and freeze the task brief.

## Arms

| Arm | Method | Materials |
|---|---|---|
| A — Native control | Ordinary agent: native OpenCode, `rg`/`grep`, Git, direct file reads, standard `AGENTS.md` | Baseline worktree + task brief only |
| B — Alpha-Wiki Core | A + Alpha-Wiki project memory, OpenFlowKit discovery/architecture context and engineering rules | Frozen source-bound context packet (exact SHA) |
| C — Alpha-Wiki + SCIP | B + direct SCIP symbol/reference lookup for the exact baseline SHA | Frozen SCIP artifact + lookup tool |
| D — Alpha-Wiki + SpannerCG V3 | C + Compact MCP and qualified graph | **NOT ADMITTED** until integrity/recovery PASS; never substitute V2 results |

All arms get: same model (`opencode-go/deepseek-v4.1-flash`), reasoning effort, target SHA, task brief, acceptance criteria, resource limits, isolated worktree, no access to each other's outputs, no live MR creation or remote fetch, and no solution material from any existing MR. Arm contexts must be prepared by BENCH-00 and fixed before runs.

## Metrics

Record with source, timestamp, project/task/agent/session IDs and evidence reference where applicable:
- wall-clock; discovery time; time to first correct patch; time to acceptance;
- uncached/cached/total input tokens; output/reasoning tokens; actual provider cost if available;
- tool calls; files read; files re-read; files changed; added/deleted LOC;
- graph/index calls and indexing/startup CPU/RAM/time overhead;
- correctness: required tests, acceptance criteria, hidden-oracle checks, review findings, rework count, critical false-safe;
- operator interventions; final status; duplicate external effects (must be 0).

Activity metrics (LOC/commits/files) are not effectiveness proof; the primary outcome is accepted result per cost/time with correctness and no regression.

## Procedure

1. **BENCH-00** independent controller extracts/verifies active tasks from the source session, selects and freezes task, baseline SHA, task brief, acceptance oracle, contexts and isolated worktrees; records ownership and no-live-MR rule.
2. **BENCH-01..04** run in parallel per admitted arm, same model/settings; each produces diff/commit, test output, evidence manifest, and final status. D is skipped/blocked until CG-01 integrity PASS.
3. **BENCH-05** blind review evaluates each candidate against the frozen acceptance oracle without knowing arm identity; records pass/fail and rework findings.
4. **BENCH-06** aggregates comparison metrics, correctness, token/time/cost and decision; **BENCH-07** integrates only the accepted best solution after reconciliation, never duplicate live MRs.
5. Start with one task (first pilot). Later reproduce on three different real engineering tasks; report separately by project, model and task category.

## Acceptance and decision

- All mandatory anchors/criteria: 100%; critical false-safe: 0; duplicate external effects: 0; token/time budget overshoot: 0.
- Report exact values; missing provider token/cost data is `UNKNOWN`, never fabricated.
- Do not claim statistical significance or P95 SLO from a single run.
- Provider/tool decision follows [`CODE_INTELLIGENCE.md`](CODE_INTELLIGENCE.md): native baseline, direct SCIP, SpannerCG deep-only/optional, or reject unsafe/insufficient evidence.

## Evidence contract

Each run writes a manifest under a benchmark evidence root (outside repo): task ID, project, baseline SHA, candidate SHA/branch, arm, model/config, started/finished UTC, session ID, token/time/cost metrics, changed files/LOC, test/oracle results, reviewer verdict, evidence paths, final status. Results schema will be finalized by BENCH-00 and linked from [`EVIDENCE_INDEX.json`](EVIDENCE_INDEX.json).


## AlphaDev Analytics ingestion

Benchmark receipts must map into AlphaDev Analytics unified lineage: project, task class, exact
provider/model/version/reasoning profile, source/candidate SHA, acceptance outcome, quality metrics,
usage tokens/cache/reasoning and provider cost (`UNKNOWN` if unreported). Parent/child sessions and
usage receipts are deduplicated; unique agents, agent runs, sessions and accepted tasks are separate
counts. X2B-69 (Native / Alpha-Wiki+OFK / +SCIP) is the first real dataset; it is a single
screening experiment and cannot establish a general model-performance conclusion.


## Final AlphaDev V1 arm definitions (2026-12-23 consolidation)

| Arm | Composition | Admission |
|---|---|---|
| A — Native engineering | Native OpenCode/Codex, rg/git/direct reads, repo AGENTS.md | Mandatory baseline |
| B — AlphaDev Core | Alpha-Wiki + Agent Factory + OpenFlowKit + embedded prompts + AlphaDev project rules/context | Mandatory base comparison |
| C — AlphaDev Core + SCIP | B + direct SCIP lookup for exact SHA | Optional; does not block core qualification |
| D — AlphaDev Core + SpannerCG | B/C + qualified Compact MCP/graph | Optional; only after `SPANNERCG_INTEGRITY_PASS`; no V2 substitution |

All arms: identical real task, source SHA, model/reasoning profile, mandatory project rules,
acceptance criteria, isolated worktrees, comparable resource limits, independent blind review and
acceptance oracle. Do not change acceptance criteria after results. X2B-69 historical measurements
remain the first screening experiment (its B label was Alpha-Wiki + OpenFlowKit before the final
AlphaDev Core composition was consolidated); preserve them unchanged. Model-performance evaluation
is tracked separately from Native-vs-AlphaDev system comparison. Full longitudinal protocol:
[`LONGITUDINAL_BENCHMARK.md`](LONGITUDINAL_BENCHMARK.md).
