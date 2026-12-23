# Longitudinal Engineering Benchmark

Date: 2026-12-23. Status: **protocol prepared; runs NOT_RUN**. This extends
[`BENCHMARK_PROTOCOL.md`](BENCHMARK_PROTOCOL.md) and
[`QUALITY_METRICS.md`](QUALITY_METRICS.md). A single isolated task cannot prove
long-term quality, context retention or engineering continuity.

## Objective

Compare Native, Alpha-Wiki Core, Alpha-Wiki + SCIP and Alpha-Wiki + SpannerCG
(only after `SPANNERCG_INTEGRITY_PASS`) across a connected development sequence
with changing requirements, agent handoff, independent QA and release acceptance.
Primary outcome is quality/goal completion/context retention; speed/resources are
secondary 5%.

## Session sequence (same story, cumulative evidence)

| Session | Stage | Required output |
|---|---|---|
| S1 | Architecture study | Context, constraints, dependencies, implementation plan, open questions |
| S2 | Feature implementation | Code, tests, architectural decisions, evidence manifest |
| S3 | Requirements change | New task built on accepted S1/S2 decisions; no lost prior context |
| S4 | Agent switch & recovery | New independent agent/session continues without manual recap or repeated discovery |
| S5 | Integration & independent QA | Whole feature integrated; independent review/QA; regressions checked |
| S6 | Release acceptance | Original business/engineering goal verified with runtime/preview evidence |

Each session starts from the accepted previous candidate SHA, freezes a fresh task
brief, records session ID and candidate SHA, and writes session evidence. S4 must
test handoff without the operator re-explaining context; the handoff artifact is
limited to the existing Alpha-Wiki/Decision/Evidence path for Alpha-Wiki arms and
the repo's normal state for Native (no extra manual context).

## Arms

| Arm | Materials |
|---|---|
| A Native | Native OpenCode, rg/git/read, standard AGENTS.md; only repo state carries continuity |
| B Alpha-Wiki Core | A + Alpha-Wiki project memory, OpenFlowKit discovery and context/rules |
| C Alpha-Wiki + SCIP | B + exact-SHA direct SCIP lookup |
| D Alpha-Wiki + SpannerCG | C + qualified Compact MCP/graph; **only after G03 PASS**, no V2 substitution |

Same model, settings, task sequence, baseline SHA, budgets, acceptance oracle and
isolation rules as [`BENCHMARK_PROTOCOL.md`](BENCHMARK_PROTOCOL.md). No live MR /
ITSPlan / Stage / provider writes during benchmark; no cross-arm solution leakage.

## Candidate programs

| Project | Program | What is tested |
|---|---|---|
| X2B | FBO / Ledger / Partner API | Financial integrity and architectural discipline |
| X2B | API → Worker → Verifier | Complex cross-service dependency continuity |
| 4Prime | Onboarding → CardsFlow → API | Product quality and end-to-end user journeys |
| Alpha-Wiki | Control Center V2 | Long-term development, memory and engineering continuity |

Use existing real tasks/backlogs; do not invent synthetic issues or duplicate live MRs.

## Measurements

Primary: all Q01–Q15 from [`QUALITY_METRICS.md`](QUALITY_METRICS.md), per session and
cumulative: requirement coverage, first-pass acceptance, code quality/review findings,
architecture compliance, duplication/unnecessary complexity, context retention/accuracy,
rework iterations, regression count, knowledge reuse, operator interventions, technical
debt delta, business goal completion, engineering continuity.

Secondary (5%): wall-clock, discovery time, uncached/cached/total tokens, tool calls,
actual provider cost if available. Record setup/index overhead separately.

## Procedure and evidence

1. **QUAL-00/07** controller freezes the connected task chain, baseline SHA, acceptance
   oracles and arm isolation before any run; verify real issues and ownership.
2. Run each arm through S1–S6 sequentially; fail-closed on budget/context/AST/evidence
   exceptions; never carry a solution between arms.
3. Independent reviewer evaluates Q03/Q04/Q05 without arm identity; QA checks Q06/Q10;
   context probes at S4 validate Q07/Q08/Q11/Q15; operator intervention log Q13.
4. Record each session in `bench.arm-run-manifest` style + `engineering-quality` schema
   receipt (`contracts/engineering-quality.schema.json`); aggregate cumulative result per arm.
5. Report quality verdict and resource verdict separately; any critical failure rejects
   regardless of score; insufficient evidence stays `INSUFFICIENT_EVIDENCE`.

## Backlog mapping

`QUAL-07` multi-session context benchmark, `QUAL-08` architecture decision retention,
`QUAL-09` repeated-error prevention, `QUAL-10` X2B end-to-end business acceptance,
`QUAL-11` 4Prime end-to-end product acceptance, `QUAL-13` independent final qualification.
Current state: **NOT_RUN** — methodology/contracts only; no longitudinal runs claimed.
