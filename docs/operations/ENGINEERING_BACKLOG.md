# Engineering Backlog

This backlog refines [`docs/roadmap-execution.md`](../roadmap-execution.md) §33–34. It is an index over existing tasks/evidence, not a new task registry or orchestration service. Status values describe the task-state model without collapsing execution, verification, release, or knowledge states.

## Track A/B — Operational Readiness (AW)

| ID | Task | Status (2026-12-23) | Evidence / current state | Definition of Done / next action |
|---|---|---|---|---|
| AW-01 | Railway runtime recovery | **PARTIAL / RECOVERED 2026-12-28** | Existing `agent-factory-harness` service redeployed in place (same existing service/image, no new infra): deployment SUCCESS, 1/1 replica, logs `Session manager worker ready`, `GET /api/agents 200 OK`, no Jwt/auth errors; runtime deployment SUCCESS; secret variable matches local active key; evidence `EV-V8-OPERATIONAL-RECOVERY` | `bsc-batch` pollers remain 0; deployed image source still old `4a7d018`; live end-to-end qualification at current SHA pending |
| AW-02 | Temporal worker qualification | **PARTIAL** | 2026-12-28 SDK probe: `factory-code` 1/1, `factory-coordinator` 1/1, `session-manager` 1/1 (wf/activity), `bsc-batch` 0/0; API-key auth connected; Cloud admin CLI OAuth expired; historical workflows COMPLETED | Live workflow run at current SHA and `bsc-batch` poller qualification pending; no duplicate workflow check at new run pending |
| AW-03 | Factory API qualification | **PARTIAL** | After redeploy: post-redeploy logs show `GET /api/agents HTTP/1.1 200 OK` repeatedly; check `EV-V8-OPERATIONAL-RECOVERY` | Typed submit/status/approve/cancel via live Cloud Console/API still needs one recorded end-to-end receipt; Console remains private/domainless |
| AW-04 | ITSPlan authentication | **AUTHENTICATED_READ_ONLY_VERIFIED (2026-12-30)** | API 2.2.0 verified with `x-api-key` from existing Keychain credential (never logged); `/settings/version` 200, `/projects` 200 with DB/H2REC/TD/X2B, `/projects/ratexai.X2B` 200, `/docs` 200; Bearer/no auth 401 (wrong scheme); UI root 307->/login; 4Prime project absent; no bearer adapter in repo (existing CLI uses x-api-key); writes 0; evidence `EV-V8-CLOSURE-XPLAN-AUTH`; prior 401 claim marked superseded | Snapshot/reconciliation verified; 4Prime X-Plan project mapping requires owner confirmation; writes only after separate explicit authorization |
| AW-05 | Git integration | **PARTIAL** | GitLab API via private `glab-cli-x2b` config works; MR !25 created; MR !429/!449 read; exact SHA binding verified in A1/A4 | Branch/MR discovery and exact SHA binding documented in `RUNTIME_REGISTRY.md`/`ACTIVE_PROJECTS.md`; full qualification recorded |
| AW-06 | Harness² live qualification | **PARTIAL / BLOCKED_AUTH** | 2026-12-28 `x2b auth status`: Timeweb server PASS, approved SSH transport PASS, Docker/Compose PASS, Vault CA PASS; Vault identity BLOCKED (`no scoped Vault AppRole or token in approved local custody`); no live task verification | Supply/restore scoped Vault identity in approved custody; run independent Harness² acceptance on exact candidate SHA with evidence receipt |
| AW-07 | Document Worker qualification | **PARTIAL** | Canonical governance check PASS and lint 0/0 on current docs; prior documented stale-plan rejection/idempotency tests exist | Run/record stale-plan rejection + idempotent update qualification on current configuration; evidence path |
| AW-08 | Context startup | **PARTIAL / IN_PROGRESS** | This canonical entrypoint set created and linked from AGENTS.md/roadmap; startup preflight result pending | New agent can run preflight and recover current project context from linked entrypoints; startup manifest evidence |
| AW-09 | Task reconciliation | **READ_ONLY_RECONCILED / NO WRITES** | Authenticated X2B snapshot complete 64/64 (board + limit=500 + cursor `startingAfter` scan; default 50 misses 14); X2B-69 Done 2026-12-25 (no explicit acceptance -> `GATE_PENDING`, 0 planned writes); GitLab MR !449 closed not merged 2026-12-25 so prior EX-04 open-draft conflict is obsolete; open MR !543; 3 open GitLab issues; 4Prime X-Plan project absent; proposed AD/QUAL mapping needs owner; 0 X-Plan writes; evidence `EV-V8-CLOSURE-XPLAN-SNAPSHOT`, `EV-V8-CLOSURE-XPLAN-RECONCILIATION` | Owner confirmation of AD/QUAL and 4Prime X-Plan mapping; no duplicate issues; writes only after explicit authorization |
| AW-10 | Goal decomposition | **NOT_RUN** | No accepted real task executed through end-to-end decomposition yet; A3 in progress | Business goal converted to dependency-aware backlog for a real issue; acceptance/evidence linked |
| AW-11 | Parallel execution | **PARTIAL** | Multiple isolated worktrees/writers used for A1–A4 and V3 A1–A9; disjoint ownership enforced; no formal end-to-end parallel program yet | Multiple agents complete real tasks in parallel without conflicts; ownership/merge evidence recorded |
| AW-12 | Session recovery | **PARTIAL** | A1 and A4 resumed after internal subagent/tool errors from preserved worktrees/evidence without full redo; no formal receipt yet | Interrupted task resumes without duplicate implementation; recovery receipt and timeline recorded |
| AW-13 | Knowledge feedback | **PARTIAL / LIVE_BLOCKED** | A4 verified-knowledge payload prepared in evidence; wiki update not yet ingested/applied; V8 current-SHA live telemetry/knowledge feedback NOT_RUN_SOURCE_TASK_ABSENT (0 quality receipts, no accepted task; `EV-V8-TELEMETRY-KNOWLEDGE`) | Accepted result updates wiki/backlog via Document Worker; stale plan rejection/idempotency PASS; requires accepted real task at exact SHA |
| AW-14 | Process improvement | **NOT_RUN** | No measured improvement of a real engineering process yet | Measured improvement with before/after evidence (e.g. CI pipeline duration on X2B-69 or real 4Prime flow) |
| AW-15 | Operational release | **NOT_RUN** | Startup → execution → acceptance → knowledge loop not yet completed end-to-end | All applicable gates and DoD evidence accepted; release candidate/operational readiness decision recorded |

## Track C — SpannerCG / SCIP V3 (CG)

Source evidence root: `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/spannercg-v3-evidence-20261223/`.

| ID | Source / commit | Action | Status (2026-12-23) | Definition of Done / next action |
|---|---|---|---|---|
| CG-01 | V3 A2, `bc34a7333` | Recover Docker/Omni and run `real-omni-recovery.mjs` | **BLOCKED** (EX-02) | `A2/real-omni/real-omni-report.json` status BLOCKED (Docker VM read-only); A1 also blocked same gate | Repair local Docker/Omni on healthy isolated volume; live recovery PASS; preserve graph/state |
| CG-02 | V3 A3, `7aa227fd` | Collect E1–E10 performance profiles | **DONE** (report exists; gate `SCIP_INCREMENTAL_QUALIFIED`; caveat shared-host load) | `A3/PROFILING_AND_INCREMENTAL_REPORT.md`; 26/26 tests; unresolved classification 21,968 rows (88.6% external, 11.2% internal binding, 0.1% real unresolved) | Final indexing report filed/linked; no full-suite rerun without code change |
| CG-03 | V3 A4, `4b856b29c` | Integrate Compact MCP V3 | **INTEGRATED / CI_FAILED** | `A4/REPORT.md`: 24/24 tests, recall 33/41, tokens 10,018 vs 174,978 (−94.27%), MCP E2E P95 216.88 ms, FAST guard PASS; integrated into MR !429 candidate `3eb6be4e5…`; evidence `spannercg-v3-evidence-20261223/integration-20261223T1709Z` | Pipeline `3240302500` failed `validate` (2/145 tests): 4 new V3 test files missing from TI gate groups/units manifest; register and rerun; review after green |
| CG-04 | V3 A5 | Close `Import-role` discrepancy | **OPEN / PARTIAL** | `A5/REPORT.md`: direct SCIP fixture PASS `NATIVE_SCIP_QUALIFIED`; real merged artifact encodes 0 Import roles → `NATIVE_SCIP_NOT_QUALIFIED` for artifact; A5 snapshot uncommitted | Produce/repair artifact with real SCIP Import roles; real artifact verify PASS (`NATIVE_SCIP_QUALIFIED`) |
| CG-05 | V3 A1 | Separate references from proven calls | **EVIDENCE_READY / TESTS_PENDING** | `A1/CAPABILITY_QUALIFICATION_REPORT.md`: SpannerCG converts SCIP references/callback arguments to `calls` edges; direct SCIP has no full call graph; semantic risk reproduced | Add/record semantic regression tests that distinguish references from calls; downstream must not treat all calls as proven |
| CG-06 | V3 A7, `d8ff0aad6` | Repeat V3 benchmark | **PARTIAL / BLOCKED_BUDGET** | `A7/PHASE0_REPORT.md`: 22 deterministic ops, 4 configs, 3 repeats, Phase 1 24-session plan + budget gate prepared; 0 LLM sessions; no budget approval; 4Prime lacks SCIP artifact | Owner budget approval + frozen 4Prime data/prompts; run V3 benchmark at exact SHA/equal conditions; report exact evidence |
| CG-07 | MR !429 | Converge V2/V3 changes | **PUSHED / CI_FAILED** | Candidate `3eb6be4e51b6a5ece469f28116cfc82d1279d0c0` pushed fast-forward (no force) from `7f554ac69…`; integrated A2 `bc34a7333`, A3 `7aa227fd` (10 commits), A7 `d8ff0aad6`, A4 `4b856b29c`; 34 changed files under `scripts/ci/**`; targeted tests 229+4+13 pass; MR !429 open draft no conflicts; pipeline `3240302500` FAILED: `security:source` success, `validate` failed on 2/145 tests due unregistered V3 test files (`spannercg-integrity-v3.test.mjs`, `spannercg-mcp-v3.test.mjs`, `spannercg-scip-incremental.test.mjs`, `spannercg-v3-bench/test_v3_bench.test.mjs`); A5 snapshot excluded | Register 4 new test files in Test Intelligence gate groups/units manifest; resolve conflicts with live main `ecc47160`; rerun exact candidate CI; no live CI sync; no merge |
| CG-08 | V3 A9 | Update 25 technical debts | **PARTIAL / CI_FAILED** | `A9/tech_debt_register.json`: 25 entries (13 adoption-blocker, 4 must-fix, 3 deferred, 2 upstream limitation, 2 accepted limitation, 1 perf improvement); provisional pending Wave 2; integration candidate `3eb6be4e5…` pipeline `3240302500` failed TI registry checks | Update closed/open debt IDs after pipeline fix/review; ownership/next action per debt |
| CG-09 | V3 A6 | Verify API → Worker → Verifier on actual graph | **PARTIAL** | `A6/USE_CASE_QUALIFICATION.md`: UC05 archived SpannerCG 9/9 anchors, 6/6 edges; SCIP 8/9 anchors (non-code missing), 6/6 edges; live Omni unavailable; real graph `fc8350126` baseline unpublised | Verify anchored API→Worker→Verifier chain on live/actual graph after recovery/republish; exact source verification |
| CG-10 | Adoption decision | Choose Native / SCIP / Optional Graph | **NOT_DECIDED / INSUFFICIENT_EVIDENCE** | `A9/adoption_decision_and_gates.json`: `v3Decision=INSUFFICIENT_EVIDENCE`, provisional `SELECT_NATIVE_BASELINE`; upstream PR #39 open; no accepted real tasks; no cost/task evidence | Apply decision rules after A1/A2/A3/A4 + A5 benchmark; record chosen option and gates; no sunk-cost selection |

## Product programs

| Program | Task source | Current objective | Next action |
|---|---|---|---|
| **X2B FBO / V46** | ITSPlan workspace `ratexai.X2B` (browser read-only) + expected context files under `$W` (not found locally — verify) | Real complex financial release management; do not modify financial production runtime | Resolve `$W` context paths; read X2B board; select unowned current issue without duplicating existing MRs |
| **X2B CI/CD** | Issue `X2B-69` (Todo); Draft MR `!449` head `0e2d9c58…`, pipeline `3238237214` success | CI toolchain derivative/security:source speedup; owner digest `X2B_CI_TOOLCHAIN_IMAGE` provisioning pending | Review/dispose MR !449 against X2B-69 requirements; no duplicate MR; provision digest only with owner GO |
| **4Prime** | `docs/CARDS_FLOW_MIGRATION.md` backlog (fallback; no ITSPlan project); MR `!25` candidate `a6d4bbf…`, pipeline `3238884646` success | Frontend/product engineering: onboarding, design-system reuse, RU/EN parity, API contracts, browser QA | Independent review/acceptance of MR !25; owner creates 4Prime ITSPlan project/issues for true ITSPlan-backed acceptance |
| **AI Infrastructure Platform** | Existing AI Hardware V3/CMS/SEO/configurator backlog (not yet inventoried here) | Universal applicability of the engineering system | Verify repository/project registry and existing backlog before selecting a task; do not create a parallel backlog |

## Track E — Real Engineering Benchmark (BENCH)

Protocol: [`BENCHMARK_PROTOCOL.md`](BENCHMARK_PROTOCOL.md). Source session: `ses_d6759af04ffekF92Xynw4uwC13`. Arms run in isolated worktrees; no live MR/ITSPlan writes; D requires SpannerCG integrity PASS (currently blocked EX-02).

| ID | Task | Status (2026-12-23) | Definition of Done / next action |
|---|---|---|---|
| BENCH-00 | Task extraction, selection, baseline freeze, arm contexts and acceptance oracle | **DONE — BENCH_READY** | `bench-x2b-69-20261223/BENCH-00/report.md`; X2B-69 Todo verified; baseline `46d46a84…`; worktrees arm-a/b/c; oracle 3/9 baseline vs 9/9 oracle-ref; model `opencode-go/deepseek-v4.1-flash` variant max; cap 45 min / 1.5M tokens / 200 tool calls |
| BENCH-01 | Native control arm A | **DONE — Oracle PASS 9/9; review ACCEPT #2** | Candidate `5118ea69…`; worktree clean; tests 58+30+65+48 PASS; 340.5 s, 123,501 uncached input, 59 tool calls; evidence `evidence/oracle-arm-a.json` |
| BENCH-02 | Alpha-Wiki Core / OpenFlowKit arm B | **DONE — Oracle PASS 9/9; review ACCEPT #1** | Candidate `b346c8f1…`; tests 54+30+65+48 PASS; 484.8 s (+42.4%), 167,531 uncached input (+35.7%), 89 tool calls; setup 85.8 s; evidence `evidence/oracle-arm-b.json` |
| BENCH-03 | Alpha-Wiki + SCIP arm C | **DONE — Oracle FAIL 8/9 (C07 docs); review ACCEPT #3** | Candidate `ed02f314…`; tests 54+30+65+48 PASS; 356.8 s, 143,370 uncached input, 75 tool calls; SCIP lookup-only limitation; setup 111.5 s; evidence `evidence/oracle-arm-c.json` |
| BENCH-04 | Alpha-Wiki + SpannerCG V3 arm D | **BLOCKED** (EX-02) | Not admitted until `SPANNERCG_INTEGRITY_PASS`; no worktree/runs; never substitute V2 results |
| BENCH-05 | Independent blind review / acceptance | **DONE** | Anonymized c1/c2/c3 reviewed; all ACCEPT, no blockers; ranking c1(B)>c2(A)>c3(C); minor findings only; evidence review bundle |
| BENCH-06 | Comparison / economics | **DONE** | [`BENCHMARK_RESULTS_X2B-69.md`](BENCHMARK_RESULTS_X2B-69.md); decision `RETAIN_NATIVE_BASELINE` for this task class; n=1 screening only; provider cost UNKNOWN |
| BENCH-07 | Integration of accepted best solution | **DEFERRED / NEEDS_OWNER** | Live Draft MR !449 exists as hidden oracle reference; do not duplicate MR/provision digest; owner review pending; candidates retained in evidence |

## Track F — Engineering Control Center (CC)

Plan: [`CONTROL_CENTER.md`](CONTROL_CENTER.md). MVP is a local CLI + JSON dashboard over existing sources; no new infrastructure/DB/web service in MVP.

| ID | Module | MVP | Status (2026-12-23) | Definition of Done |
|---|---|---|---|---|
| CC-01 | Architecture / existing UI/API discovery | YES | **DONE** | `docs/operations/CONTROL_CENTER_MVP.md`; reuse map and verified source paths; no new service/task registry |
| CC-02 | Normalized local snapshot/data contract | YES | **MVP_LOCAL** | deterministic `--json` schema implemented (`scripts/operator_dashboard.py`); missing sources -> `UNKNOWN`; no persistent DB |
| CC-03 | OpenCode local/read-only collector | YES | **MVP_LOCAL / live API UNKNOWN** | read-only SQLite snapshot: 2,280 sessions, 12 running jobs, tokens/cost stored; shell commands omitted; live OpenCode API not queried |
| CC-04 | Git / GitLab / GitHub collector | YES (git; APIs if authorized) | **MVP_LOCAL / live APIs UNKNOWN** | local git works (9 repos, status/diff/LOC/commits); GitLab/GitHub live APIs not queried; evidence CI snapshots read |
| CC-05 | ITSPlan / X-Plan collector | YES (verified snapshots/read-only) | **MVP_LOCAL / live API UNKNOWN** | verified X-Plan snapshot: 64 tasks (Backlog 6, Todo 9, In Progress 12, Done 37); ITSPlan API 401 -> `UNKNOWN`; no writes |
| CC-06 | Temporal / Agent Factory collector | YES (live if available) | **NOT_CONNECTED / UNKNOWN** | live Factory/Temporal APIs not queried; explicit `UNKNOWN`; runtime blockers documented |
| CC-07 | Deployment collector (Railway/GitLab) | LATER | **NOT_RUN** | evidence-only deployment snapshot; live Railway/GitLab readback deferred |
| CC-08 | Release blocker aggregator | YES | **MVP_LOCAL** | aggregates `READINESS_GATES` exceptions, `EVIDENCE_INDEX`, exception receipts and bounded `$W/receipts`; dedupe by theme/ID/issue/MR; many owners/deps `UNKNOWN` |
| CC-09 | CLI / JSON dashboard interface | YES | **DONE_MVP** | `scripts/operator_dashboard.py`; `--project`, `--json`, `--evidence-root`, optional `--watch`; deterministic sorted JSON; 8/8 tests PASS; no network/writes/secrets |
| CC-10 | Overview view | CLI first | **DONE_MVP** | project cards for 4 projects; local metrics + explicit `UNKNOWN`; cost caveat (stored cost may be 0/unreported) |
| CC-11 | Agent & task drill-down | YES CLI | **DONE_MVP (local)** | active agents/sessions, parent/child, model, tokens, task table; evidence links; live API `UNKNOWN` |
| CC-12 | Code & release monitor | YES CLI | **MVP_LOCAL / live deploy UNKNOWN** | git activity + evidence CI snapshots; live pipelines/deployments `UNKNOWN` |
| CC-13 | Roadmap / milestone monitor | YES | **MVP_LOCAL** | gates G01–G15 (15) + criteria (11) from canonical docs; X-Plan tasks/milestones; no duplicate roadmap |
| CC-14 | Benchmark & economics view | YES if receipts exist | **UI_READY / NOT_RUN** | displays `NOT_RUN` until benchmark receipts exist; old non-protocol artifacts ignored |
| CC-15 | Live qualification / reconciliation | LATER | **NOT_RUN** | live APIs remain `UNKNOWN`; no mock claims |
| CC-16 | Operator controls | LATER | **NOT_RUN** | deferred; must use existing APIs only |


## Track G — Quality First Engineering Qualification (QUAL)

Weights/metrics: [`QUALITY_METRICS.md`](QUALITY_METRICS.md); longitudinal protocol:
[`LONGITUDINAL_BENCHMARK.md`](LONGITUDINAL_BENCHMARK.md); schema:
`contracts/engineering-quality.schema.json`. Status 2026-12-23: methodology correction, not a
completed qualification result.

| ID | Task | Status | Definition of Done / evidence |
|---|---|---|---|
| QUAL-01 | Revise `BENCHMARK_PROTOCOL.md` for Quality First | **DONE** | weights, secondary resources, quality/resource split, links to quality metrics/longitudinal |
| QUAL-02 | Update `READINESS_GATES.md` | **DONE** | Quality First acceptance + automatic rejection + longitudinal NOT_RUN |
| QUAL-03 | Recalculate X2B-69 without speed priority | **DONE** | reassessment in `BENCHMARK_RESULTS_X2B-69.md`; original measurements unchanged; quality lead B, resource lead A, overall insufficient evidence |
| QUAL-04 | Independent code-quality rubric | **DONE** | Q03/Q04/Q05/Q14 rubric & verdict rules in `QUALITY_METRICS.md`; critical/major/minor definitions |
| QUAL-05 | First-pass acceptance tracking | **CONTRACT_READY / IMPLEMENTATION_PENDING** | Q02 definition + schema fields; dashboard/collector integration pending (QUAL-12) |
| QUAL-06 | Rework iteration tracking | **CONTRACT_READY / IMPLEMENTATION_PENDING** | Q09 definition + schema fields; dashboard/collector integration pending |
| QUAL-07 | Multi-session context benchmark | **PLAN_READY / NOT_RUN** | protocol `LONGITUDINAL_BENCHMARK.md`; task-chain plan `alphadev-longitudinal-plan-20261223`: X2B `x2b-fbo-release-gate-integrity` base `ecc47160…` (tasks #11/#13/#12), 4Prime `4prime-visual-parity-browser-qa` base `65a5fb24…` (CardTopup/Funding/History/Pay/parity); local isolated S1–S6 runnable, live Stage/MR integration blocked; owner/budget approval needed before runs |
| QUAL-08 | Preserve architecture decisions | **PLANNED / NOT_RUN** | chains define S1 architecture→S3 requirements change→S4 agent-switch context probes; no runs yet |
| QUAL-09 | Prevent repeated errors | **PLANNED / NOT_RUN** | S4/S5 include known-finding/regression probes on X2B #12 recovery and 4Prime parity; no runs yet |
| QUAL-10 | X2B end-to-end business acceptance | **CHAIN_SELECTED / NOT_RUN** | `x2b-fbo-release-gate-integrity`: GitLab work items #11/#13/#12, base `ecc47160…`, S1–S6; live Stage/production blocked (HOLD=1, Prod NO-GO, owner GO required), local S1–S5/S6 fixture available |
| QUAL-11 | 4Prime end-to-end product acceptance | **CHAIN_SELECTED / NOT_RUN** | `4prime-visual-parity-browser-qa`: base `65a5fb24…`, design system `5be006b4…`; CardTopup/Funding/History/Pay visual parity; MR !25 overlap and Draft MR !16 HOLD block live MR integration; local worktrees runnable; live Stage/prod blocked |
| QUAL-12 | X-Plan integration and basic AlphaDev Analytics; Quality Metrics in Control Center | **PARTIAL — scope revised** | Quality Overview MVP implemented in `82b5703`/`e9e2190` (14/14 tests); under AlphaDev V1 scope now also X-Plan Native integration + four-screen AlphaDev Analytics (A07.1–A07.7); existing CLI is provisional analytics prototype |
| QUAL-13 | Independent final qualification | **NOT_RUN** | quality verdict + resource verdict + gate ledger; no single-benchmark overclaim |


## Track H — AlphaDev V1: X-Plan Native & Engineering Analytics

Strategy: X-Plan/ITSPlan is the primary Engineering Control Center; AlphaDev Analytics is the P1
Engineering Intelligence interface; existing infrastructure feeds both; no new task manager/roadmap/
backlog or analytics database/service without proven need. Scope IDs preserved; no parallel backlog.

| ID | Task | Priority | Status (2026-12-23) | Scope / DoD |
|---|---|---|---|---|
| AD-01 | Architecture consolidation | P0 | **AUDIT_DONE / RUNTIME_BLOCKED** | `alphadev-architecture-runtime-20261223`: runtime EX-02 pollers 0/harness refused; local tooling OK; competing state across X-Plan/snapshots/docs backlog/X2B wiki/agentops/dashboard/session stores; reusable X2B Postgres/Fastify product read models but no engineering analytics read model; no new DB/service needed; next reconcile baselines/X-Plan authority |
| AD-02 | Unified project setup & code standard | P0 | **AUDIT_DONE / IMPLEMENTATION_PENDING** | Audit `alphadev-standard-audit-20261223`: X2B strongest baseline (`AGENTS.md`, `docs/ENGINEERING_STANDARDS.md`, CI lanes); 4Prime repos lack shared AGENTS/prompts/evidence wiring; 17 gaps/10 component recommendations; no unapproved `alphadev.yaml` until manifests compared |
| AD-03 | Unified DevOps & CI/CD (reuse LVH) | P0 | **AUDIT_DONE / LVH_UNRESOLVED** | Zero LVH artifacts found in X2B/4Prime/Alpha-Wiki/evidence; owner clarification required; reuse candidate X2B `ci/module` R30.2 + `scripts/ci` + 4Prime pipelines; 4prime-app/design-system/site have `pipeline_succeeds=false`, no protected tags; no new infra |
| AD-04 | Agent engineering | P0 | **AUDIT_DONE / IMPLEMENTATION_PARTIAL** | Audit `alphadev-agent-engineering-20261223`: 45 capabilities (30 VERIFIED, 8 NOT_FOUND, 5 CONTRACT_ONLY, 2 UNKNOWN); Factory core verified; Agent Ops runtime NOT_FOUND; context assembly PARTIAL; X-Plan live binding UNKNOWN/offline verified; worktree/recovery VERIFIED; runtime EX-02 pollers 0. **AD-04.2 prompt library index DONE** in `0d98060` (8 stages, registry path@SHA, tools/prompt_library.py, 22 tests); context assembly/X-Plan binding pending AD-04.3/4 |
| AD-05 | Knowledge | P0 | PARTIAL | Alpha-Wiki/Document Worker/context retention; QUAL-05–09 longitudinal evidence |
| AD-06 | Quality | P0 | IN_PROGRESS | Harness² + QUAL-05..11; longitudinal task-chain plan DONE (`alphadev-longitudinal-plan-20261223`), chains selected for X2B/4Prime, runs NOT_RUN; quality reviews/acceptance not yet executed |
| AD-07 | Product & Analytics | P1 | IN_PROGRESS | A07.1 X-Plan audit DONE; analytics telemetry/source audit DONE; **A07.3 normalized telemetry collector DONE local** (`0529c04`/`b6f006d`, 13 tests + 14 dashboard); sample snapshot 4 projects/65 tasks/6557 sessions/4679 runs/58 models/27 commits; `0` quality receipts; A07.4 model analytics can consume snapshot; A07.6 UI pending |
| AD-08 | Independent QA | P0/P1 | **M0_AUDIT_DONE / QA_NOT_RUN** | M0 runtime baseline audit confirms BLOCKED: Railway EX-02 crash-loop expired JWT, Harness² SSH/Vault unavailable, X-Plan writes owner gate, MR !429 conflicts/failed, 4Prime X-Plan project absent; QUAL-12/13 qualification NOT_RUN |

### AD-07 subagents

| ID | Task | Status | Session / outcome |
|---|---|---|---|
| A07.1 | X-Plan capability audit (API/custom fields/webhooks/extensions) | **DONE** | `ses_d5ba13e01ffeEb7WAPZNcEbE9j`; report `alphadev-a07-1-xplan-audit-20261223/REPORT.md`: API 1.15.0 OpenAPI 3.0.3 450 paths verified via authenticated GET; native projects/issues/comments/attachments/links/checklists/custom-field API/webhooks/actions/agents/agent-run APIs present; X2B has 0 custom fields/webhooks/actions/agent runs/Git connections; X2B-69 card lacks MR/agent/execution/flow/evidence/next-action links; write approval + Git repo connect + webhook/license decisions needed |
| A07.2 | X-Plan agent integration (tasks↔sessions/results) | NOT_RUN | depends A07.1; no unverified X-Plan writes |
| A07.3 | Native telemetry (Git/CI/Factory/OpenCode/Codex) | **DONE — local MVP** | commit `0529c04` (from `b6f006d`): `contracts/alphadev-analytics.schema.json`, `scripts/alphadev_analytics.py`, 13 analytics tests + 14 dashboard tests PASS; sample snapshot `a07-3-native-telemetry-20261223-evidence/`; OpenCode legacy dupes dropped 36; parent/child own usage; Codex threads token_used excluded; cost $168.328961 partial (309/2310) + UNKNOWN; quality receipts 0 -> NOT_RUN; X2B-69 benchmark ingested n=1 DevOps; source gaps documented |
| A07.4 | Model usage analytics (tokens/models/reasoning/cost) | **PARTIAL — snapshot metrics ready** | collector exposes provider/model/version/reasoning profile/task class/token/cache/cost fields and X2B-69 benchmark dataset; UI/model-performance views and quality receipts still pending A07.6/A07.7 |
| A07.5 | Engineering quality analytics (first-pass/rework/code quality) | **PARTIAL — collector scaffold** | quality receipt input supported, 0 verified receipts; Q01–Q15 remain NOT_RUN/UNKNOWN; quality/resource verdicts separate |
| A07.6 | Analytics UI (4 screens) | NOT_RUN | P1 after data audit/schema; reuse existing dashboard/read model |
| A07.7 | Data integrity QA (dedupe/completeness/source reconciliation) | NOT_RUN | after A07.3–A07.5 |

Longitudinal task-chain selection (QUAL-07..11 prep): `ses_d5ba13e00ffep23ldjOgY3Jkw9` — IN_PROGRESS.
Unified standard audit (AD-02/AD-03): `ses_d5ba13e00ffdBB2FDDEMNuiADW` — **DONE**; report/hashes in `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/alphadev-standard-audit-20261223/`; minimal package: thin standard core in Alpha-Wiki + per-project AGENTS/profiles, GitLab-first CI reuse, prompt index, quality/evidence receipt, owner/admin branch protection settings.


### Track H final master-spec dispatch (2026-12-23)

Final master spec (roadmap §34.13) supersedes prior master prompts; existing IDs/evidence preserved.
Current active read-only audits:

| Direction | Active session(s) | Status / next |
|---|---|---|
| AD-01 Architecture / AD-08 M0 runtime baseline | `ses_d5b9ddf15ffetZdRi1bQiZsJvL` | **DONE (audit) / BLOCKED (runtime)**; report `alphadev-architecture-runtime-20261223/{REPORT.md,responsibility-matrix.json,runtime-baseline.json}`: EX-02 all 4 queues 0 pollers, harness refused; OpenCode 2,302 sessions, 13 current + 5 stale jobs (A2/A3/A4 duplicate/Wave0); X-Plan live read-only, 0 custom fields/webhooks/actions/Git connections/agent runs; no 4Prime project; X2B live main `ecc47160`, MR !429 conflicts+failed; no engineering analytics read model; stale docs baselines need reconcile |
| AD-02 Standards / AD-03 DevOps & CI | `ses_d5ba13e00ffdBB2FDDEMNuiADW` | IN_PROGRESS: unified project setup + LVH/GitLab CI reuse audit |
| AD-04 Agent Engineering | `ses_d5b9ddf13ffeAjAFDRGxecW8m6` (audit DONE); `ses_d5b92d7c5ffe4xlD161qu7vw33` (AD-04.2 DONE) | audit DONE; prompt library index DONE `0d98060` (8 stages, 22 tests, wrappers for 4 missing stages, gaps GAP-05..08); context assembly/X-Plan binding pending |
| AD-05 Knowledge | — (queued after audits) | plans for context retention/known-error/knowledge feedback; QUAL-08/09 |
| AD-06 Quality | `ses_d5ba13e00ffep23ldjOgY3Jkw9` (longitudinal task-chain selection) | **DONE (plan) / runs NOT_RUN**; X2B `x2b-fbo-release-gate-integrity` base `ecc47160…`; 4Prime `4prime-visual-parity-browser-qa` base `65a5fb24…`; S1–S6 defined; owner/budget approval needed; live Stage/MR integration blocked |
| AD-07 X-Plan Native + Analytics | `ses_d5ba13e01ffeEb7WAPZNcEbE9j` (A07.1 DONE), `ses_d5ba13e01ffdLuF52I2DOXnj1C` (audit DONE), `ses_d5b94c854ffe0XJ4l2pWEG7BR8` (A07.3 DONE) | A07.1/analytics audit/A07.3 collector DONE; A07.2/A07.6/A07.7 pending; no X-Plan writes |
| AD-08 Independent QA | baseline session above; final qualification queued | QUAL-13 NOT_RUN |

Rules: no duplicate task manager/backlog/roadmap; no second analytics DB/service; no X-Plan/Stage/
provider writes from audits; `UNKNOWN` not zero; preserve historical X2B-69 results; P0 standard +
integration + X-Plan Native + quality qualification + native telemetry; P1 Analytics/Model
Intelligence; P2 standalone Control Center deferred.

## Track I — Engineering Governance Core & Modular Architecture (GOV, V4/V5)

V4/V5 follow-up implementations extend Track H without replacing earlier task IDs/statuses;
scope/architecture/gates are in `docs/roadmap-execution.md` §34.14 and AGENTS.md canon. All commits
are local on `main` (not pushed); remote/live/production actions remain owner-gated.

| ID | Task | Status (2026-12-24) | Evidence / outcome |
|---|---|---|---|
| GOV-00 | V4 baseline reconciliation (read-only) | **DONE** | `ses_d5b583194ffeRctT5FVPZrhOMY`; `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v4-baseline-reconciliation-20261223/{REPORT.md,baseline.json}`: AlphaDev `dbbcb71` clean; X2B checkout `ce25f36d` dirty vs prior live `ecc47160` (remote UNKNOWN); 4Prime app `65a5fb24`/design-system `5be006b4`, site local UNKNOWN; no live DB/coverage; stale docs aligned in this record |
| AD-01-ARCH V4 | Architecture governance profiles/validator | **DONE local** | `ses_d5b5832e9ffe9fqyLfbgBnog7B`; `cbd1a9e`; `contracts/engineering-architecture.schema.json`, `tools/architecture_governance.py`, 18 tests PASS; real AlphaDev baseline FAIL (existing cycles/leak), X2B native PASS/generic PARTIAL, 4Prime probe diagnostic FAIL; evidence `v4-ad-01-arch-evidence-20261223/` |
| AD-01-DB V4 | SQL migration/schema/drift governance | **DONE local / live NOT_RUN** | `ses_d5b5832dcffexaGER4uMM4ncly`; `e824f52`; `contracts/database-governance.schema.json`, `tools/database_governance.py`, 15 tests PASS; X2B static probe registry `97ec13a3…` PG46/source44, manifest `d8999daa…`, 46 SQL hashes match, 24 wrapped/22 unwrapped, 82 destructive static findings; no live catalog/DSN; evidence `v4-ad-01-db-evidence-20261223/` |
| AD-02-CONTRACT V4 | Git-native canon & contract registry | **DONE local / integration pending** | `ses_d5b5832ceffeceBHK1G4CR0D7n`; `3680b0c`; `contracts/canon-registry.schema.json`, `tools/canon_registry.py`, 26 tests PASS (1 skip system PyYAML; 26/26 runtime PyYAML); AlphaWiki 51 records, owners/consumers UNKNOWN/UNRESOLVED; X2B/4Prime read-only samples; evidence `v4-ad-02-contract-evidence-20261223/` |
| AD-06-COVERAGE V4 | Coverage collector/governance | **DONE local / real project coverage NOT_RUN** | `ses_d5b5832cdffeRGRz7UQFVyShS7`; `109e579`; `contracts/coverage-receipt.schema.json`, `tools/coverage_governance.py`, 25 tests PASS; module-scoped actual coverage of tool 70.1% line/60.57% branch gate FAIL honestly; full AlphaDev/X2B/4Prime NOT_RUN; evidence `v4-ad-06-coverage-evidence-20261223/` |
| AD-07-DATA V4 | Governance telemetry read model | **DONE local / fixture only** | `ses_d5b583197ffe2U1apbPdZjhVY7`; `36bf4bb`; `contracts/governance-telemetry.schema.json`, `tools/governance_data.py`, 11 tests PASS; provenance/dedupe/freshness/stale handling, raw scoring inputs only, no scoring; synthetic sample evidence `v4-ad-07-data-evidence-20261223/`; DB/API/UI wiring pending |
| AD-01-MODULAR V5 | Bounded contexts/repository decomposition | **DONE local / repos not created** | `ses_d5b51a0baffeiLzBcvIvTg3Fh8`; `7db4db2` (+ `21befc7`,`156878d`,`d15bc5b`); `contracts/module-architecture.schema.json`, `architecture/{module-boundaries,dependency-baseline}.json`, `tools/module_architecture.py`, 17 tests PASS; inventory now 89 modules/164 edges/7 external deps/6 baseline violations; target 11 repos proposed; risks governance↔wiki cycle + hidden Factory planner file load; evidence `v5-ad-01-modular-evidence-20261223/` |
| AD-01-DATA-BOUNDARIES V5 | Modular PostgreSQL architecture/ownership | **DONE local / not applied live** | `ses_d5b519e1fffeliqftAa7DMzddB`; `de1aba7`; `contracts/data-ownership.schema.json`, `database/alphadev/**`, `tools/data_boundaries.py`, 11 tests PASS; 8 schemas/37 tables/15 views/8 roles; disposable PG 15.17 replay 21/21 PASS incl. 12 cross-module denials, idempotency, deferred acceptance integrity, analytics projection; temp cluster removed; evidence `v5-ad-01-data-boundaries-evidence-20261223/receipt.json` |
| AD-03-MULTIREPO V5 | Multi-repo release BOM/extraction | **DONE local validator / platform candidate NOT_RUN** | `ses_d5b519e1dffe7iTchJCRqGscoY`; `cf07d04`; `contracts/release-bom.schema.json`, `tools/release_bom.py`, 23 tests PASS; draft/RC fixtures validate, invalid cases reject; local extraction proof `factory/` → `candidate-alphadev-agent-factory` 25/25 commits preserved, main untouched; no remote repos/push; evidence `v5-ad-03-multirepo-evidence-20261223/` |
| AD-02-SOLID V5 | SOLID/Hexagonal policy + adapter contracts | **DONE local / qualitative review pending** | `ses_d5b1be1d5ffeWztciu8rLv6f3J`; `c4726a4` (+ boundary `8e50a88`); `contracts/solid-engineering-policy.schema.json`, `architecture/solid-policy.json`, `tools/solid_governance.py`, 21 tests PASS; 11 principles/5 profiles, deterministic checks reuse architecture/module validators, behavioral adapter suite PASS/FAIL, baseline ratchet, `solid_compliance_percentage=null`; architecture-only probe PASS with 5 legacy findings visible; static limits/qualitative review separate; evidence `v5-ad-02-solid-evidence-20261224/` |
| AD-02-STD V4 | Project setup/bootstrap/adoption standard | **DONE local / adoption not applied** | `ses_d5b1be146ffe19Z2kpdYTNjFru`; `2ab7b5d` (+ boundary `c30c9c7`); `contracts/engineering-profile.schema.json`, `tools/project_standard.py`, 23 tests PASS; fresh init 16 artifacts + manifest, 15 canon bindings, 9 roles, SEO mandatory public-web; idempotent init/adopt preserve existing files; GAP-06 resolved by profile+manifest+render-context; real repo adopt dry-run planned 15 creates/1 preserved/14 UNKNOWN, no writes; evidence `v5-ad-02-std-evidence-20261224/` |
| AD-03-CI V4 | Governance gates in existing CI | **DONE local / CI adoption NOT_RUN** | `ses_d5b1be102ffeeWXtgFpVYi18B7`; `9b31965` (+ boundary `de270a5`); `contracts/ci-governance.schema.json`, `tools/ci_governance.py`, `ci/governance-gates.gitlab-ci.yml`, 26 tests PASS; Fast MR/Full QA/Release, change-impact, fail-closed gates, exact-SHA/input-digest evidence reuse, stale/wrong-SHA/regression blockers; template YAML parse OK; existing pipelines untouched; current repo plans `NOT_RUN/UNKNOWN` missing evidence (7/9/12 required); timing design budgets only; evidence `v5-ad-03-ci-evidence-20261224/` |
| AD-04/05 V4 | Canon-aware context assembly/continuity | **DONE local / runtime NOT_RUN** | `ses_d5b1be046ffe06BBpoVn1Vtfde`; `36b844d` (+ boundary `8e50a88`); `contracts/agent-context-binding.schema.json`, `factory/src/agent_factory/governance_context.py`, `tools/context_continuity.py`, 17 tests PASS; exact SHA/path hashes, prompt/project/task/acceptance/wiki/repo/governance context, checkpoint/handoff, Git delta invalidation/reconciliation, acceptance-bypass block, historical wiki non-authoritative; compatibility preserved; existing xplan/worktree regressions NOT_RUN (missing pytest/click); harness coordinator models optional fields follow-up; evidence `v5-ad-04-05-context-evidence-20261224/` |
| AD-07-UI V4 | AlphaDev Console four screens/governance views | **DONE local / live APIs NOT_RUN** | `ses_d5b1bdff1ffe8LCPsgGUca2v0N`; `7c0a562` (+ boundary `995362d`); `contracts/console-view-model.schema.json`, `scripts/alphadev_console.py`, `console/{index.html,app.js,styles.css}`, 13 tests PASS + `node --check`; Overview/Code/Agents/Models + governance drill-down, Shadcn-inspired Indigo light/dark, loopback-only server, explicit UNKNOWN/NOT_RUN/PARTIAL/STALE/DISCONNECTED states, weighted coverage, no scoring/leaderboard; real-source sample + synthetic receipts labeled not qualification; screenshots captured; live APIs/filter backend/mobile QA NOT_RUN; evidence `v5-ad-07-ui-evidence-20261224/` |
| AD-08-ARCH-QA V5 | Independent architecture qualification | **DONE local harness / NOT_QUALIFIED** | `ses_d5b1bdfefffeLwLRoRLwTNJgpa`; `a781070` (+ boundary `a17ae7e`, harness reconcile `8619add`); `contracts/independent-qualification.schema.json`, `tools/architecture_qualification.py`, 16 tests PASS; verdict **`NOT_QUALIFIED` / `ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED`**; 23/23 negative controls rejected; 12/12 commits preserved, 71 base test files preserved; historical 49-test-file baseline reconciled to commit `1e2e18d…` (no runnable 49-test suite invented); 6 baseline debt keys + hidden xplan dynamic loader; DB replay PASS; real full coverage/release candidate/runtime NOT_RUN; evidence `v5-ad-08-arch-qa-evidence-20261224/` |
| AD-08-QA V4 | Independent final governance qualification | **DONE local harness / INSUFFICIENT_EVIDENCE** | `ses_d5af64720ffeo3aOk0QsPTmqEK`; `55c07ae` (+ integration `e3a2751`); `contracts/governance-qualification.schema.json`, `tools/governance_qualification.py`, 10 tests PASS; verdict **`NOT_QUALIFIED` / `INSUFFICIENT_EVIDENCE`**, local governance components PASS; 48 checks (35 PASS/2 FAIL/1 PARTIAL/8 NOT_RUN/1 UNKNOWN/1 BLOCKED), 43/43 negative controls rejected incl. all 12 required cases; exact integrated receipt sha256 `4199e77b…`; 12 blockers remain (EX-02 runtime, live projects/EX-01, real coverage, architecture debt/hidden loader, live DB catalog, SOLID/context real review, profile adoption, console live APIs/mobile QA, real release BOM, QUAL-05..13); evidence `v5-ad-08-qa-v4-evidence-20261224/` |

Baseline reconciliation doc alignment and this Track I are documentation changes, not qualification
results. Wave-2 modules plus final independent QA harness are integrated locally: **299 tests**
(289 governance/regression + 10 final QA harness, 1 skip), module ratchet 6 existing violations / 0 new
across 97 modules. Final independent QA verdict: **`NOT_QUALIFIED` / `INSUFFICIENT_EVIDENCE`**
(`LOCAL_GOVERNANCE_COMPONENTS_PASS / FULL_ENGINEERING_QUALIFICATION_INSUFFICIENT_EVIDENCE`), 12 open
blockers; `CONTROLLED_OPERATIONAL_READY` NOT ACHIEVED and QUAL-13 acceptance not obtained. All prior
owner/runtime blockers (EX-01/EX-02, MRs, V46, LVH, full coverage, live DB catalog, no real platform
BOM candidate) remain open.

### V6 campaign — Self-Governance, Modular Extraction & Operational Qualification

Baseline `5e779c6` preserved; detailed results/remaining blockers in roadmap §34.15 and
`docs/architecture/V6-*.md`. All changes are local; no push/remote repo/Stage/Production/DB writes.

| ID | Task | Status (2026-12-24) | Commit / evidence |
|---|---|---|---|
| V6-A01 | Baseline preservation/backup | **DONE** | verified Git bundle `/Users/yuragus/Documents/GitLab/alpha-wiki-creator-backup-5e779c6.bundle`; restore HEAD matches; `v6-a01-baseline-20261224/`; push NOT_RUN |
| V6-A02 | Architecture debt elimination | **DONE — zero debt** | `4673840` (+ `b5f47d7`); unique findings 11→0, cycles 2→0, forbidden 3→0, hidden planner dynamic loader eliminated; 106 modules/180 edges/0 violations/0 cycles; architecture + adopted profile PASS; `docs/architecture/V6-A02-ARCH-DEBT.md` |
| V6-A03 | Physical repository extraction | **DONE local candidates / remote NOT_RUN** | `248c9b4` (+ map `14cf5c7`); 4 first-wave extracted candidates, history/fsck/artifacts/tests verified; 7 components remain co-located; `docs/architecture/V6-A03-EXTRACTION.md`; draft 4/11 BOM |
| V6-A04 | Runtime recovery | **BLOCKED_OWNER_ACTION_REQUIRED (EX-02)** | `3318381`; read-only probe: Railway billing PRO/not blocker; deployment CRASHED with stale expired Temporal key while variable store active, harness restart loop, 0 pollers; Harness² SSH/Vault blocked; same-image redeploy/rebuild owner action; `docs/architecture/V6-A04-RUNTIME.md` |
| V6-A05 | Real coverage & CI enforcement | **PARTIAL / local PASS + full coverage FAIL / hosted CI NOT_RUN** | `b40c3c1`; 22 new tests; collector 96.29% line/94.44% branch PASS; full root 71.57%/64.47% FAIL (4 env/pre-existing failures); `.github/workflows/governance.yml` added valid; Factory/X2B/4Prime NOT_RUN; evidence now STALE vs later HEAD; `v6-a05-coverage-ci-evidence-20261224/` |
| V6-A06 | Canon ownership & project adoption | **DONE local / some metadata UNRESOLVED** | `97b37ad` (+ integration fixes `3cfe024`,`32f74c4`,`7cfe3fe`); 16 managed files adopted, validate/render PASS; ownership overlay later 89 records all hashes valid, 7 ADR owners/38 consumers explicit unresolved; X2B/4Prime dry-run only; `docs/architecture/V6-A06-CANON-ADOPTION.md` |
| V6-A07 | SQL ownership/live catalog & read-model persistence | **DONE disposable PG / live DB BLOCKED** | `1776f68` (+ map `c16abf9`); governance_store + migration 0002; replay 21/21 PASS; idempotent persistence 1 projection+35 metrics; catalog fingerprint `b0778cc4…`; real X2B/live catalog NOT_RUN owner DSN; `docs/architecture/V6-A07-SQL-LIVE.md` |
| V6-A08 | Factory/context continuity | **DONE local / runtime NOT_RUN** | `fda2f33`; binding receipt, identity/harness sync, context continuity; 22 tests + offline pytest legacy 10 + prompt_library 22 PASS; live Temporal/X-Plan/Harness² NOT_RUN; `docs/architecture/V6-A08-FACTORY-CONTINUITY.md` |
| V6-A09 | X-Plan operational integration | **DONE read-only / write auth owner gate** | `cf92ef5` (+ map `795e185`); live GET API v1.15.0/450 paths verified via existing Keychain; X2B-69 Todo, MR !449 open/draft, 4Prime no project; reconciliation NO_CHANGE/NOT_ACCEPTED/writes=false; 9 tests PASS; `docs/architecture/V6-A09-XPLAN-OPERATIONAL.md` |
| V6-A10 | Dashboard live data | **DONE local / live APIs UNKNOWN** | `fda4bb9` (+ test sync `30804a6`, `92bb7af`); real local collector/validators/source endpoint; 18 tests PASS, schema/links pass, headless Chrome desktop/mobile screenshots; live APIs UNKNOWN; `docs/architecture/V6-A10-CONSOLE-LIVE.md` |
| V6-A11 | Platform Release BOM assembly | **LOCAL_CANDIDATE_ASSEMBLED / ADMISSION NOT GRANTED** | `f72b8b6` (+ map `e15224d`, overlay `3ad5827`); 4 fresh extracted candidates from `53e20de` + 7 co-located slices; 11-component populated BOM exact pins/digests/DB rev2; artifact/reproducibility 11/11 PASS; validator sole `INCOMPATIBLE_DATABASE_REVISION` matrix [44,45] vs 2; 7 co-located; `docs/architecture/V6-A11-RELEASE-BOM.md` |
| V6-A12 | Independent final qualification | **DONE — NOT_QUALIFIED** | `f776ec3` at evaluated base `e15224d`; verdict `NOT_QUALIFIED / GOVERNANCE_QUALIFICATION_NOT_ACHIEVED`; findings fixed post-integration (`4556173`,`35f8aea`,`df1a82d`,`92bb7af`); post-integration rerun on clean main: governance 38 PASS/1 FAIL/6 NOT_RUN/1 PARTIAL/1 UNKNOWN/1 BLOCKED, local PASS, 43/43 negatives, 9 blockers, verdict `NOT_QUALIFIED / INSUFFICIENT_EVIDENCE`; architecture 33 PASS/0 FAIL/4 NOT_RUN/2 PARTIAL/1 UNKNOWN/1 BLOCKED, 23/23 negatives, 7 blockers; evidence `v6-final-post-integration-evidence-20261224/`, report `docs/architecture/V6-A12-FINAL-QUALIFICATION.md` |

**V6 final status:** architecture debt is eliminated (zero baseline/current/cycles/forbidden/hidden
dynamic loaders); canon/project/SQL/context/console/exit locks are locally verified with exact
evidence. `CONTROLLED_OPERATIONAL_READY` remains **NOT ACHIEVED**, release admission **NOT GRANTED**;
remaining blockers: 7 co-located components, BOM DB matrix mismatch, runtime EX-02 owner redeploy,
live DB catalog/DSN, current-HEAD full coverage/CI hosted run, SOLID qualitative review/DIP gaps,
X-Plan write authorization/4Prime project/X2B-69 MR conflict, real longitudinal QUAL-05..13/QUAL-13
acceptance. No platform PASS is claimed from local component tests.

### V7 campaign — Service Connectivity, Tool Decisions & Efficiency Qualification

Baseline `9e16934` preserved (Git bundle `alpha-wiki-creator-backup-9e16934.bundle` verified).
Details/blockers: roadmap §34.16, `docs/architecture/V7-*.md`, durable receipts
`docs/operations/evidence/v7/`. Host restart cleaned ephemeral temp evidence during the campaign;
missing external evidence is `UNKNOWN/NOT_RUN`, durable receipts were regenerated at clean
`92b6f63` where required.

| ID | Task | Status (2026-12-25) | Commit / outcome |
|---|---|---|---|
| V7-A00 | Wave 0 preservation | **DONE** | verified bundle 2,961,845 bytes; restore clone HEAD matches `9e16934`; no push |
| V7-A01 | Service connectivity contract/collector/Console | **DONE local / live E2E blocked** | `d15f6d8`; `contracts/service-connectivity.schema.json`, `tools/service_topology.py`, Console Service connectivity panel; 20 services/40 links derived from existing sources (no second registry); 16 new + 18 Console tests PASS; durable snapshot in `docs/operations/evidence/v7/service-connectivity.json` shows post-cleanup UNKNOWN/DEGRADED statuses, 0 e2e PASS; live blockers EX-02/owner gates |
| V7-A02 | Tool decisions after benchmark | **DONE local** | `f2ef977`; `contracts/tool-decision.schema.json`, `governance/tool-decisions.json` (29 entries), `tools/tool_decisions.py`, 26 tests PASS; KEEP 20 (8 mandatory), OPTIONAL 7, OPTIMIZE 1, CONSOLIDATE 1, REMOVE 0; mandatory controls 9; X2B-69 n=1 facts verified, no efficiency improvement claim; provider cost UNKNOWN |
| V7-A03 | Residual SOLID remediation | **DONE bounded / residual documented** | `554c221` (+ profile registration `6d4813f`/`1f9df31`); shared `qualification_common.py`/`release_policy.py`, planner port validation, explicit WikiRefreshProvider facade, dynamic loader removed; −636 lines in owned files; 92 targeted tests PASS; no SOLID score; residual monolith/port/global-provider gaps documented |
| V7-A04 | Fresh coverage & CI local enforcement | **PARTIAL / full coverage FAIL / hosted CI NOT_RUN** | `e1ce258`; at `9e16934`: collector 96.29% line/94.44% branch PASS (47 tests); full root 819 tests (816 pass/3 Python-3.11 env fail verified passing under 3.12), line 69.51%/branch 62.67% FAIL honestly, 36 unauthorized exclusions; Factory/X2B/4Prime NOT_RUN; `scripts/run_governance_local.sh` + 11 tests; local Fast MR/Full QA/Release ledgers fail-closed; hosted GitHub Actions NOT_RUN; durable `92b6f63` collector coverage receipt PASS in `docs/operations/evidence/v7/` |
| V7-A10 | Independent service integration & efficiency QA | **DONE — NOT_QUALIFIED** | `ab131c2` report at `9e16934`; E2E-01..12 0 integrated live PASS (10 local PARTIAL, E2E-09 BLOCKED, E2E-10 NOT_RUN); governance 48-check/architecture 41-check with 43/43 + 23/23 negative controls rejected; BOM candidate identity verified, artifacts 11/11 PASS, validator sole DB matrix mismatch, admission NOT GRANTED; efficiency raw recomputation rejects unsupported savings; Console desktop/mobile/source-link QA PASS with stale-blocker finding fixed in `9b14869` |
| V7-A11 | Distributed execution (iMac) DE-01–DE-08 | **PARTIAL / BLOCKED_AUTH — NOT_GRANTED** | `3885218`; scoped OpenCode permissions (7 rules; original config backup hash-verified) with allowed wrapper session `ses_d535228aaffed4aB1fUWCjgLJ5` and denied direct-ssh session `ses_d5352076dffeHd6AEBPMgBdyxS`; execution-node port/SSH adapter + bounded delegation TaskSpec tests PASS; exact Git bundle sync to `3885218` + 7/7 context hashes + binding `acb-fb996d60aa645432`; Console execution nodes in Overview/Agents (0 schema errors, browser QA PASS); deterministic remote smoke `imac-direct-smoke-c-20261225c` PASSED, detached sleep PASS, cancel `imac-direct-cancel-b-20261225c` CANCELED `process_killed=true`, duplicate `DUPLICATE_RUN`, stale `STALE_SOURCE_SHA`; **blocked**: remote OpenCode unauthenticated/free 429, native Codex ChatGPT quota exhausted, copied Temporal/OpenCode credentials removed, Temporal pollers 0; DE-07 benchmark NOT_RUN; DE-08 `DISTRIBUTED_QUALIFICATION_NOT_GRANTED`; evidence `docs/operations/evidence/imac-execution-node-de-20261225/`; old credential-copy evidence superseded/not accepted; overall V7/release verdict unchanged |

**V7 post-integration durable verification (`92b6f63`, committed evidence):**
- Governance 48-check: `NOT_QUALIFIED / INSUFFICIENT_EVIDENCE`; local components **PASS**; 38 PASS /
  0 FAIL / 1 PARTIAL / 6 NOT_RUN / 2 UNKNOWN / 1 BLOCKED; 43/43 negative controls rejected; 9 blockers.
- Architecture 41-check: `NOT_QUALIFIED / ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED`; local component
  **PASS**; 33 PASS / 0 FAIL / 1 PARTIAL / 4 NOT_RUN / 2 UNKNOWN / 1 BLOCKED; 23/23 negative controls
  rejected; 7 blockers.
- Baseline: 110 modules / 188 edges / 0 violations / 0 cycles; architecture fixture + adopted
  profile PASS; SOLID PASS 0 findings; canon 91 records / 0 violations; project_standard PASS;
  tool_decisions PASS; collector coverage PASS 96.29/94.44.
- **V7 16-item acceptance checklist: 0/16 fully accepted**; local partial evidence exists for
  service links/ownership/SOLID/collector coverage/Console; live runtime/Temporal/Harness², X-Plan
  writes/4Prime, live DB catalog, full current-HEAD coverage + hosted CI, real admitted BOM,
  QUAL-05..13 and independent E2E remain `NOT_RUN/BLOCKED`. `CONTROLLED_OPERATIONAL_READY` NOT
  ACHIEVED; release admission NOT GRANTED; no proven engineering efficiency improvement.

## Track AD-V8 — Unified Agentic Engineering Standard

Local contract recorded in `agents/roles.json`, `agents/model-registry.json`,
`tools/role_standard.py`, `docs/architecture/V8-AGENT-ENGINEERING-STANDARD.md`
and `AGENTS.md`. No X-Plan issue was created or changed; map each row to the
existing equivalent X-Plan task before writing.

| ID | Priority | State | Scope | Acceptance |
|---|---|---|---|---|
| AD-01-OWNERSHIP | P0 | CONTRACT_RECORDED / RUNTIME_ENFORCEMENT_GAP | Canonical domain model, responsibility levels, separation of duties and authority table | Role/owner contract in `role_standard.py`; V8 30 roles/5 teams/15 lifecycle/9 SoD validated; AD-01 audit found TaskWorkflow review/approval paths do not enforce actor independence or exact candidate-SHA approval (pre-existing runtime gap; acceptance-bundle independent check only); agents/** ownership still implicit in module-boundaries/canon ownership |
| AD-02-ROLE | P0 | CONTRACT_RECORDED / LOCAL_VERIFIED | Extend existing role library with leadership, execution, context and verification roles | `agents/roles.json.role_library` 30 unique roles; existing 9 project roles preserved; generated-only drift guard |
| AD-02-TEAM | P0 | CONTRACT_RECORDED / LOCAL_VERIFIED | Standard team profiles by risk/scope | `team_profiles` valid against role library; no parallel team YAML |
| AD-02-MODEL | P0 | CONTRACT_RECORDED / LOCAL_VERIFIED | L1/L2/L3 model routing policy; actual OpenCode adapter routing and escalation enforcement | `model_policy` + generated `agents/model-registry.json` (`TARGET_UNQUALIFIED`, frontier not default); `TaskSpec.model_policy` → binding/receipt/rendered context AND `factory/src/agent_factory/model_routing.py` injects/verifies OpenCode `-m`, requires `escalation_reason` on escalation, records `model_routing` receipt, fails closed for placeholder-only profiles; live local real OpenCode smoke PR_OPEN (EV-V8-KIT-ROUTING); model qualification remains TARGET_UNQUALIFIED |
| AD-03-KIT | P0 | LOCAL_VERIFIED / DEPLOYMENT_PENDING | Upgrade harness to Temporal Agent Kit 0.17.0 and qualify compatibility | `temporal-agent-kit[ui]==0.17.0` in pyproject/uv.lock; imports/plugin renamed; schema byte-identical; full offline Factory/Harness suite PASS; live local Console HTTP test PASS; submit/status/approve/cancel/restart tests PASS; old TaskWorkflow histories unchanged; Railway image still old 0.11.0 source pending rebuild/push/redeploy; old `session-manager` workflow replaced by `AgentKitRegistry` on rollout |
| AD-03-RELEASE | P0 | PARTIAL / BOM_REBUILT | Merge/release/deploy/rollback lifecycle, BOM compatibility and reproducibility | Default DB matrix corrected to revision 2; fresh 11-component BOM local DRAFT_VALID artifacts 11/11 + reproducibility PASS; admission `LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED`; branch/PR #10; hosted at 2d94ce0: push plugin-ci run 52777405910 PASS; PR plugin-ci run 52777411665 FAIL only factory cancellation regression (AD-04A P0); governance run 52777411737 fast-mr 6/7 PASS with **contract-compatibility HOSTED PASS** (70 additive/0 breaking) and coverage only remaining FAIL (line 70.55%, branch 63.50%, changed 68.84%, exclusions 0 PASS; EV-V8-CHECKPOINT2-HOSTED-CI); full-qa/release skipped; threshold remediation + independent acceptance NOT_RUN |
| AD-04-EXEC | P0 | PARTIAL | OpenCode-first execution and bounded delegation | Existing Factory/V7 execution-node contracts reused |
| AD-04-ESC | P0 | CONTRACT_RECORDED / RUNTIME_ENFORCEMENT_GAP | Evidence-based escalation and independent reviewers | Escalation triggers recorded; model_routing rejects escalated profile/level without non-empty escalation_reason and records reason in receipt; AD-01 audit: acceptance-bundle validation checks reviewer independence, but live TaskWorkflow decide/review has no actor-independence or exact candidate-SHA binding (runtime gap) |
| AD-05-CONTEXT | P0 | PARTIAL | Hierarchical L1/L2/L3 context assembly | Existing context/governance_context/context_continuity/document_worker tooling tests PASS; canonical docs + provenance refs frozen for selected tasks (EV-V8-CLOSURE-KNOWLEDGE); no accepted real task yet so Document Worker feedback NOT_RUN (0 updates); no new knowledge registry |
| AD-06-QUAL | P0 | SELECTED / WORKTREES_PREPARED / NOT_STARTED | Quality-first comparative benchmark Native baseline vs AlphaDev Core (SCIP/SpannerCG optional arms) | X-Plan auth recovered; selected bounded X2B S10-17 (baseline 37b5c7718) and 4Prime 4P-B (baseline 65a5fb24) with frozen criteria and isolated native worktrees; QUAL-01..13 matrix reconciled (EV-V8-CLOSURE-QUAL-MATRIX); model runs/dependency setup not started; no scores/ranking; owner budget/run authorization open |
| AD-07-DATA | P0 | PARTIAL | Correlate role/team/model/run/attempt/receipt | Existing analytics read model; no double-counted usage; UNKNOWN not zero |
| AD-07-UI | P1 | BACKLOG | L1/L2/L3 and lifecycle analytics view | Extend existing four-screen Console; read-only; no new task manager |
| AD-08-E2E | P0 | BLOCKED | Independent full-flow acceptance on real X2B/4Prime tasks | X-Plan read auth recovered and snapshot reconciled (no writes); Harness² live Vault identity missing; runtime old image; no accepted real task/knowledge feedback; V8 verdict `EV-V8-INDEPENDENT-E2E` **NOT_ACCEPTED / BLOCKED**, `CONTROLLED_OPERATIONAL_READY` false, release admission NOT_GRANTED; independent review of closure checkpoint pending |

Status note (2026-12-28, V8 operational recovery + hosted CI update): the rows above are
local Git/evidence records; X-Plan remains the sole backlog/task authority and no X-Plan
issue/roadmap/assignment/status write was performed. V8 integration commit `7c62a63` was
preserved and followed by local recovery/qualification work plus CI portability fixes
(`62330d3` Kit/routing, `5ce7327` release matrix, `429bd56` BOM rebuild, `b89c366` evidence,
`91fd59c` coverage evidence, `026b773` hosted-test portability, `e5c76b8` governance evidence
timestamp ordering). Existing Railway harness redeployed and `/api/agents` 200; Temporal
pollers active for factory-code/factory-coordinator/session-manager; Kit 0.17.0 migration and
model routing locally verified including a real OpenCode PR_OPEN smoke; fresh 11-component BOM
rebuilt with revision-2 matrix and reproducibility PASS (evidence `EV-V8-OPERATIONAL-RECOVERY`,
`EV-V8-KIT-ROUTING`, `EV-V8-RELEASE-BOM`). Branch `codex/v8-operational-recovery-20261228`
pushed and draft PR #10 opened; hosted CI at `026b773` proved the pytest portability fix
(both plugin-ci push/PR runs PASS) and final re-run at `5ee86f3` confirmed plugin-ci PASS on
push/PR (factory/openflowkit/test; pytest exit 0) and governance collect-evidence success with
fast-mr FAIL limited to coverage (line 69.15%, branch 62.65%, changed 67.26%, 60 unauthorized
exclusion lines) and required contract-compatibility evidence missing; database-migration PASS
confirmed the `e5c76b8` timestamp-ordering fix; full-qa/release skipped. Fresh local coverage at `b89c366` was also FAIL (line 70.1%, branch
63.3%, 60 unauthorized exclusions; `EV-V8-COVERAGE`); thresholds not weakened.
Still NOT proven/blocked: bsc-batch poller/worker (rx-back not restored by restriction),
Harness² live Vault identity, X-Plan API 401/no 4Prime project, live DB catalog/DSN, real
X2B/4Prime Native-vs-AlphaDev qualification (`EV-V8-NATIVE-QUALIFICATION` NOT_RUN_BLOCKED),
X-Plan reconciliation (`EV-V8-XPLAN-RECONCILIATION` BLOCKED_AUTH_NOT_RUN), live telemetry/
knowledge feedback from accepted task (`EV-V8-TELEMETRY-KNOWLEDGE` NOT_RUN_SOURCE_TASK_ABSENT),
and independent E2E acceptance (`EV-V8-INDEPENDENT-E2E` NOT_ACCEPTED/BLOCKED). Hosted CI and
fresh coverage receipts are `EV-V8-HOSTED-CI`; live PostgreSQL probe `EV-V8-POSTGRES-READONLY`
NOT_RUN_OWNER_DSN_REQUIRED. Model candidates remain `TARGET_UNQUALIFIED`; routing execution
does not imply qualification. No `CONTROLLED_OPERATIONAL_READY` or release admission is claimed.


### Checkpoint 2 — Wave A execution tasks (2026-12-30)

| ID | Priority | State | Scope | Acceptance / current note |
|---|---|---|---|---|
| AD-04A-FACTORY-CANCEL | P0 | COMPLETED / LOCAL_VERIFIED (commit `efa2b3f`) | Fix Factory cancellation regression `test_batch_harness.py:182` expected CANCELED got RUNNING; reproducible stale receipt/RUNNING race fixed by bounded result wait + terminal CANCELED/receipt validation; timeout/repeat-cancel/recovery tests | Session `ses_d385d8624ffeDmqnC117Nlr0Je`; integrated commit `efa2b3f`; pre-fix 1/12 fail reproduced, post-fix 20/20 pass; 8 new +42 batch tests PASS; synthetic merge tree identical to tested head; full factory suite two unrelated test_workflows flakes to monitor; hosted PR PASS pending |
| AD-04B-SOD-ENFORCEMENT | P0 | COMPLETED / INTEGRATED IN CONTROLLER BRANCH (`882d14a` -> `d32e498`) + follow-up `AD-04B-2` | Runtime SoD enforcement in TaskWorkflow: independent reviewer/approver identity, exact candidate SHA, missing identity/SHA rejection, invalidation on new candidate, replay compatibility | Source commit `882d14a` (session `ses_d385d8623ffeZm4vZxz3Su8LXa`); controller integration commit `d32e498`; controller review found 6 residual fail-open/determinism/launcher/harness gaps and dispatched `AD-04B-2` (closed — see below); not yet pushed to PR #10 |
| AD-01A-OWNERSHIP | P0 | COMPLETED / LOCAL_VERIFIED (commit `624cfbe`) | Resolve ownership for `agents/**` + V8 artifacts; define actor identity/candidate SHA binding policy for AD-04B | Session `ses_d385d847dffelpWTx238fDMjS4`; integrated `624cfbe`; ownership/canon validation PASS; 111+26 tests PASS; AD-04B contract recommendation adopted |
| AD-03A-COVERAGE-MEASURE | P0 | COMPLETED / LOCAL_VERIFIED (commit `6f4b269`) | Actual baseline coverage receipt; controlled subprocess coverage experiment; rank TOP uncovered modules | Session `ses_d385d847dffd9fmAjTKfsX0mcL`; integrated `6f4b269`; baseline receipt cr-3bd8ee4dd5571781 line 83.48%/branch 74.15% FAIL honest (411 tests pass, 2 old exclusions); subprocess experiment gains +366/+790/+412 lines; top gaps ranked; AD-03D dispatched for standard coverage.py integration |
| AD-03B-COVERAGE-WAVE2 | P0 | COMPLETED / INTEGRATED IN CONTROLLER BRANCH (`1ec5d2d` -> `86119f6`) | Scripts coverage expansion on high-impact scripts using remediation matrix; meaningful tests; measure deltas | Resumed session `ses_d37d63738ffewbmBFpTztvtSPH`; source commit `1ec5d2d` (4 new test files only, 0 tracked changes); focused 7 scripts line 70.15->95.23%, branch 60.83->88.89% (in-process focused numbers); controller check 202 passed exit 0; global changed-lines still <90 pending Wave 3 |
| AD-03C-COVERAGE-WAVE2 | P0 | COMPLETED / INTEGRATED IN CONTROLLER BRANCH (`9ed9c27` -> `1a238e5`) | Tools coverage expansion on high-impact tools; meaningful tests; measure deltas | Resumed session `ses_d37d63738ffd1BqwEpEei0WeFM`; source commit `9ed9c27` (4 new test files only); focused agent subset 226 passed, 7 tools line 43.41->97.29%, branch 41.73->94.66%; integrated in controller branch `1a238e5` |
| AD-06A/06B-BENCH-ENV | P0 | ENV_QUALIFIED / 4 WORKTREES READY / MODEL RUNS NOT_RUN (0) | Install dependencies via lockfiles; verify baseline tests; prepare equivalent Native/AlphaDev worktrees for X2B S10-17 and 4Prime 4P-B | Resumed session `ses_d37d63732ffe1uRbbb35FQ7jYn` completed; clean worktrees at X2B `37b5c771897865d369301c026f1ed98dfb97d7e5` and 4Prime `65a5fb24575fae3d6eabbe26d5a1b45500edfbc6`, `npm ls` lockfiles OK, baseline tests PASS; X2B baseline `CARD_ISSUANCE` exclusion -> 404 `ORDER_NOT_FOUND` confirmed; durable report `docs/operations/evidence/v8-checkpoint2/ad06-bench-env-qualification.json`; model runs need owner budget OD-5 |
| AD-07A-XPLAN-RECONCILE | P1 | COMPLETED / LOCAL_VERIFIED (commit `4dad572`) | Pagination regression coverage; classify 63 unmapped X2B native issues; mapping proposals; preserve X2B-69 GATE_PENDING; zero writes | Session `ses_d385d823fffe183Df4x8NOUzAT`; integrated `4dad572`; 9 pagination tests + 9 xplan tests PASS; classification 15 existing/37 historical/5 irrelevant/4 ambiguous/3 mapping_required; 6 proposals owner-approval required; 0 writes |
| AD-08A-INDEPENDENT-QA | P0 | PLANNED / AFTER CANDIDATE FREEZE AND OD-2 | Independent verification of hosted CI, contract compatibility PASS, coverage failure, Factory cancellation, exact SHA/merge identity, SoD negative controls, benchmark isolation | Fresh independent reviewer session (distinct from all implementers) on exact frozen candidate SHA; must emit external review bundle contract in `ci/README.md` and `ad03-fullqa-producers-notes.json` (`independent-review.json` + `bom.json` with `candidate_sha==C` and `acceptance.status=PASS` bound to review sha256) for `tools.release_evidence import-review`; any post-review commit invalidates review |
| AD-03D-SUBPROCESS-COVERAGE | P0 | COMPLETED / INTEGRATED IN CONTROLLER BRANCH (`c3e6fc1`+`ee502b2` -> `43da413`+`9137133`) | Standard coverage.py subprocess coverage in hosted/local collection and honest full-suite measurement | Sessions `ses_d384a051bffeExyPKraaK1Apo1` (failed initial) and resumed `ses_d37d63733ffePvsa1Vmeoil9vq`; same-clean-tree A/B at `c3e6fc1`: line 70.57->80.63% PASS, branch 63.50->69.48% FAIL, changed 68.87->80.07% FAIL, exclusions 0, pytest 964 passed/2 skipped exit 0, combine exit 0; receipts in `docs/operations/evidence/v8-checkpoint2/ad03d-subprocess-coverage.json` (`EV-V8-CHECKPOINT2-AD03D-SUBPROCESS`); hosted run NOT_RUN pending OD-3 |
| AD-04B-2-SOD-HARDENING | P0 | COMPLETED / INTEGRATED IN CONTROLLER BRANCH (`184c4a3`+`af03085`, closeout `b732307`) | Controller-review SoD remediation of AD-04B: role_id not actor key, fail-closed role review with real OpenCode reviewer session_id + reviewer_role_id, implementer identity required on patched approvals, role policy loaded via activity for deterministic replay, launcher auto-approve SHA/catch fix, TaskApproval/acceptance_remote propagation | Subagent session `ses_d37bce46cffeV1Bh28rbRYgcdb`, source `c891b0e`+`e7235fe`, base `d32e498`; full offline Factory at agent head 264 passed/16 skipped exit 0; controller closeout `b732307` regenerated `FactoryCoordinatorAgent.schema.json` (+42/-0 lines) and restored strict schema equality; post-merge Factory offline on `dd14900` 264 passed/16 skipped exit 0; evidence `ad04b2-sod-hardening.json` |
| AD-03-PKG-RELEASE | P0 | TOOLING COMPLETED / INTEGRATED; VERSION BUMP PENDING OWNER OD-2 | Version alignment, fresh version-bound smoke, release_audit fail-closed on stale smoke, reproducible wheel/sdist smoke | Tooling integrated (`c30bc03`+`1c23448` -> `a428001`+`809de35`; session `ses_d37aaa874ffeVw86MT74S0yLPs`): `tools/release_smoke.py` records Version/Source SHA/dirty and provides real `uv build` + 3 clean-venv wheel smokes (plugin wheel; factory base without `temporal_agent_kit`; factory `[harness]` with Kit `0.17.0`) — real run 17/17 checks PASS (offline cache missed -> online fallback honestly recorded); `release_audit` `_smoke_check` strengthened (version match, 40hex Source SHA existing commit & ancestor of HEAD, original phrases kept). Evidence `ad03-package-smoke-tooling.json`. Version bump (`pyproject`, plugin/codex/marketplace versions, `factory/pyproject`, `CHANGELOG`, README release line) awaits OD-2 and must be followed by fresh post-bump smoke via `document_worker` for canonical files |
| AD-03-FULLQA-PRODUCERS | P0 | IMPLEMENTED / INTEGRATED LOCALLY; HOSTED FULL-QA NOT_RUN (OD-3) | Real producers for missing Full-QA gates and strict external review import, without self-signed CI PASS | Subagent session `ses_d37668356ffejsLF8PkoKUV8Ns`, source `6158b01`+`bbaebbd` -> `4e5a3b4`+`0fd9cb8`; controller profile/mapping/manifest follow-ups `fb325eb`/`6232430`/`ac7ab32`. New `tools/release_evidence.py` (`invariants`, `contract-tests` real pytest/JUnit receipts ~31s total curated runtime PASS; `import-review` verify-then-copy zero-file-on-rejection importer; `runtime-identity` real docker inspect `.Id`/label check; `release-route` real ruleset/static-duplicate verification failing closed on 403/404). Workflow/local wrapper parity; Full-QA/release required profiles unchanged (9/12). Honest design: plain PR/push full-qa leaves `independent-evidence` and `release-bom` NOT_RUN until genuine external review bundle supplied via `workflow_dispatch` inputs |
| AD-03E-WAVE3-COVERAGE | P0 | COMPLETED / INTEGRATED LOCALLY; FINAL FULL RECEIPT RUNNING | Close remaining changed-lines coverage gap (<90%) via NEW test files only, zero exclusions/threshold changes | Two disjoint L1 subagents completed from base `ac7ab32`: Wave 3A session `ses_d37346cbfffeKZI6GQjdNsOAY2` source `499ed5d`+`24a402b` -> integration `ea89ac3`+`b32cde5` (net +1740 target lines executed; `database_governance` line-only 66.43->99.65%/branch 54.18->95.41%, `canon_registry` 70.88->98.51%/95.98%); Wave 3B session `ses_d37346cbfffdZK3rvDMQRYTRkN` source `aa68094`+`f8c9b21` -> integration `c5db182`+`95be46c` (net +1174 target lines executed; 3 modules combined line 69.74->97.64%/branch 61.23->94.18%). Combined 15-file cross-pollution check **552 passed, 40 subtests passed, exit 0**; frozen 71 `dbbcb71` files byte-identical (`missing=[]`, `changed=[]`); 0 exclusions; thresholds unchanged. Evidence `wave3-a-coverage.json` and `wave3-b-coverage.json` |
| AD-03-LOCAL-FULLQA-REHEARSAL | P0 | LOCAL_VERIFIED (exact SHA `d0e4818`): FAST-MR 7/7 PASS, COVERAGE PASS, FULL-QA 7/9 PASS (2 external-review gates NOT_RUN) | Full clean collect + local rehearsal of `ci_governance` (`--environment ci`) before hosted runs | Clean exact-SHA `d0e48188422a6f9346197041232e6461d2cb7e42` collect: full `pytest` exit **0**, coverage receipt `status=PASS`/`gate_status=PASS`/`VERIFIED` with line **93.32%**, branch **87.16%**, changed-lines **94.22%**, exclusions **0**; all deterministic validators exit 0; new producers `critical-invariants` (85 tests) and `contract-tests` (27 tests) exit 0 PASS (fixed macOS bash 3.2 `set -u` empty-array bug in `d0e4818` with `/bin/bash -u` regression test). Real evaluator: `fast-mr` **verdict PASS exit 0 (7/7 PASS)**; `full-qa` **7/9 required PASS** and only `independent-evidence` + `release-bom` `NOT_RUN` (`EVIDENCE_MISSING` — by design until genuine external AD-08A review bundle). Durable receipts and ledgers committed under `docs/operations/evidence/factory-v1-completion-20261230/exact-sha-d0e48188422a/` (`EV-FACTORY-V1-FULLQA-LOCAL-MEASUREMENT`). Hosted Actions NOT_RUN (OD-3); release admission still NOT GRANTED |
| R1-GITHUB-RELEASE-V0_9_0 | P0 | PUBLISHED (R1 GitHub package release verified): tag `v0.9.0` -> `7fc1c346`, GitHub Release Latest | Plugin `0.9.0` + Factory `0.2.0` wheel/sdist packages with `SHA256SUMS.txt` | Owner OD-1/OD-2 and explicit full GO on GitHub releases; hosted `plugin-ci` **SUCCESS** on tag run `52964460641` and branch run `52964448956` at exact `7fc1c346` (`test`/`openflowkit`/`factory` all PASS; `governance` not triggered on `v*` tag); 5 assets sha256-verified via API; local locked Python 3.12.13 full suite **1585 passed, 0 failed, exit 0**. Evidence `EV-FACTORY-V1-RELEASE-V0_9_0` (`docs/operations/evidence/factory-v1-completion-20261230/release-v0.9.0/`). Scope R1 only: Railway R2 not rolled out (image `4a7d018`), R3 `CONTROLLED_OPERATIONAL_READY` false, PR #10 head `2d94ce0` untouched |

Status note (2026-12-30, V8 execution correction closure checkpoint): branch
`codex/v8-operational-recovery-20261228` advanced from `2663eb4` with integrated
commits `f440456` (AD-03B scripts exclusion coverage), `29a13ef` (AD-03C tools
exclusion coverage), `d433f67` (AD-02 canon_registry `diff-repo` real
contract-compatibility evidence + CI wiring), `ac61252` (remaining
canon_registry pragma coverage) and `f63cb71` (coverage policy/Python-only diff
and portable PG test temp paths). X-Plan API 2.2.0 authenticated read with
`x-api-key` produced a complete sanitized X2B snapshot (64/64 issues, boardRev
1580; default 50 misses 14; cursor/limit scans match), X2B-69 Done, MR !449
closed not merged, 4Prime X-Plan project absent, zero writes; reconciliation
receipt is GATE_PENDING/0 planned writes. All 60 historical unauthorized
exclusion lines (15 files / 26 pragma directives) are removed and covered by
focused tests; contract compatibility gate is locally PASS with real canon diff
receipt bound to baseline `98154928` and candidate `f63cb71`; runtime readiness
checked read-only (Railway services SUCCESS, Temporal 3 queues 1/1, iMac
SSH/OpenCode/Codex ready but Temporal worker absent); benchmark task specs
frozen for X2B S10-17 and 4Prime 4P-B with isolated native worktrees, model runs
not yet started. Hosted rerun/fresh coverage thresholds, full SoD runtime
enforcement, 4Prime X-Plan mapping, live deployment authorization, Harness²
Vault identity, live DB, accepted-task knowledge feedback and independent
E2E acceptance remain open. `CONTROLLED_OPERATIONAL_READY` NOT ACHIEVED;
release admission NOT GRANTED. Evidence: `docs/operations/evidence/v8-closure-20261230/`.
