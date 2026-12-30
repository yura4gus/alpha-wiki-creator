# Operational Startup

This is the startup entrypoint for operating Alpha-Wiki on real engineering work.
It continues [`docs/roadmap-execution.md`](../roadmap-execution.md) sections 33–34 and does not create a new architecture or roadmap.

## Reading order

1. [`AGENTS.md`](../../AGENTS.md)
2. [`wiki/graph/context_brief.md`](../../wiki/graph/context_brief.md)
3. [`.alpha-wiki/config.yaml`](../../.alpha-wiki/config.yaml)
4. [`docs/roadmap-execution.md`](../roadmap-execution.md) — current authority (§33–34)
5. [`docs/alphawiki-openflowkit-v1/README.md`](../alphawiki-openflowkit-v1/README.md)
6. [`docs/alphawiki-openflowkit-v1/SPEC.md`](../alphawiki-openflowkit-v1/SPEC.md)
7. [`references/concept.md`](../../references/concept.md)
8. [`docs/quickstart.md`](../quickstart.md)
9. Operational entrypoints: [RUNTIME_REGISTRY.md](RUNTIME_REGISTRY.md), [ACTIVE_PROJECTS.md](ACTIVE_PROJECTS.md), [ENGINEERING_BACKLOG.md](ENGINEERING_BACKLOG.md), [READINESS_GATES.md](READINESS_GATES.md), [CODE_INTELLIGENCE.md](CODE_INTELLIGENCE.md), [EVIDENCE_INDEX.json](EVIDENCE_INDEX.json)
10. Engineering Governance Core & modular architecture (V4/V5): `docs/roadmap-execution.md` §34.14, `architecture/module-boundaries.json`, `docs/architecture/AD-*.md`, `database/alphadev/README.md`, `contracts/*.schema.json` (`engineering-architecture`, `database-governance`, `canon-registry`, `coverage-receipt`, `governance-telemetry`, `module-architecture`, `data-ownership`, `release-bom`, `solid-engineering-policy`, `engineering-profile`, `ci-governance`, `agent-context-binding`, `console-view-model`, `independent-qualification`, `governance-qualification`), and `tools/{architecture_governance,database_governance,canon_registry,coverage_governance,governance_data,module_architecture,data_boundaries,release_bom,solid_governance,project_standard,ci_governance,context_continuity,architecture_qualification,governance_qualification}.py` + `scripts/alphadev_console.py`.
11. V6 self-governance/operational qualification: `docs/roadmap-execution.md` §34.15, `docs/architecture/V6-A02-ARCH-DEBT.md` … `V6-A12-FINAL-QUALIFICATION.md`, `alphadev.yaml`, `governance/canon-ownership.json`, `release/{README.md,release-bom.candidate.json,integration-receipt.json}`, `docs/operations/EVIDENCE_INDEX.json`.
12. V7 service connectivity/tool decisions/efficiency qualification: `docs/roadmap-execution.md` §34.16, `docs/architecture/V7-A01-SERVICE-CONNECTIVITY.md` … `V7-A10-INDEPENDENT-QUALIFICATION.md`, `governance/tool-decisions.json`, `docs/operations/evidence/v7/` durable receipts (`service-connectivity.json`, `governance-qualification.json`, `architecture-qualification.json`, collector coverage), `contracts/service-connectivity.schema.json`, `contracts/tool-decision.schema.json`; V7-A11 distributed execution DE-01–DE-08 evidence `docs/operations/evidence/imac-execution-node-de-20261225/` and report `docs/architecture/V7-A11-DISTRIBUTED-EXECUTION-QUALIFICATION.md`.

## Startup preflight

Run one bounded read-only preflight before starting work. Do not reconfigure a working service, create Railway projects/environments/deployments, change global CLI settings, or print credentials.

| # | Check | Read-only probe / source | Expected evidence |
|---|---|---|---|
| 1 | Repository availability | `git -C . remote -v`, `git status -sb`; read [`ACTIVE_PROJECTS.md`](ACTIVE_PROJECTS.md) | repo paths, remotes, dirty state |
| 2 | Current branches and protected main SHA | `git rev-parse HEAD`, `git branch -r`; GitLab API via approved `GLAB_CONFIG_DIR` | current SHAs and MR branches |
| 3 | Existing worktrees | `git worktree list` | ownership/isolation of active worktrees |
| 4 | `AGENTS.md` | read repository `AGENTS.md` and X2B `AGENTS.md` | version/instruction contract |
| 5 | Alpha-Wiki configuration | `.alpha-wiki/config.yaml`, `tools.doctor`/`tools.status` as applicable | config validity and known gaps |
| 6 | ITSPlan read access | `https://plan.value8.dev` browser read-only or `plan-api.value8.dev` with approved credential | accessible projects/issues or `BLOCKED_AUTH` |
| 7 | Railway execution availability | Railway CLI read-only status/service list using private operator record | service/deployment state or `BLOCKED_EXTERNAL` |
| 8 | Temporal namespace/task queue | read-only `temporal task-queue describe` with existing env (never print key) | pollers per queue |
| 9 | Agent Factory availability | read `factory/README.md`, inspect configured services; no run without issue/task | ready/degraded state |
| 10 | OpenCode model availability | `opencode --version`, configured models; no provider calls | model/config availability |
| 11 | Harness² profile | `x2b doctor`, `x2b auth status`, profile check; no writes | offline PASS vs blocked auth |
| 12 | GitLab/GitHub authentication | `glab auth status`, `gh auth status` (masked); use project-specific config | authenticated account/project access |
| 13 | Existing evidence storage | list evidence roots from [`EVIDENCE_INDEX.json`](EVIDENCE_INDEX.json) | readable manifests/evidence paths |
| 14 | Current Code Intelligence status | MR/pipeline readback, `spannercg` version/status (read-only), no graph mutation | candidate SHA, graph status, hold flags |
| 15 | Existing release restrictions | protected tags/release policies, `X2B_CI_DELIVERY_HOLD`/`X2B_FULL_PRODUCT_RELEASE`, owner rules | blocked actions and approvals |

Record the result as one verdict: `READY`, `DEGRADED`, `BLOCKED_AUTH`, `BLOCKED_EXTERNAL`, or `BLOCKED_CONFIGURATION`. Record blockers with an Exception Gate receipt (roadmap §34.4, classes `EX-01`–`EX-08`).

## Known state as of 2026-12-24 (V6 reconciliation)

These are verified facts, not future assumptions; re-check live at every startup.

- Temporal Cloud key is active (`exp=2027-03-23T09:47:31Z`); all 4 queues have **0 pollers** (V6-A04 read-only probe). Never print the key.
- Railway workspace is **plan PRO / billing is not the blocker** (`isTrialing=false`, `hasExhaustedFreePlan=false`; prior expired-trial message not reproduced read-only). Existing `agent-factory-runtime` deployment is **CRASHED** since 2026-11-24T22:51Z and `agent-factory-harness` restarts; deployed container env still holds an **expired** `TEMPORAL_API_KEY` (exp 2026-12-15) while the variable store holds the active key; `FACTORY_SOURCE_SHA` mismatch (`a560442…` vs `4a7d018…`). Owner-authorized same-image redeploy/rebuild required; Harness `/api/agents` unreachable. Blocker: **EX-02 / NEEDS_OWNER**.
- V6-A04 diagnostic/receipt: `docs/architecture/V6-A04-RUNTIME.md`, `v6-a04-runtime-evidence-20261224/runtime-status-receipt.json` (file sha256 `4c2911f9…`).
- Local Docker/Spanner Omni metadata is read-only/Omni containers exited; live Omni recovery is not verified. Current blocker: **EX-02 EXTERNAL_DEPENDENCY**.
- X-Plan/ITSPlan **read-only API auth via existing macOS Keychain works** (V6-A09: API 1.15.0, OpenAPI 3.0.3, 450 paths; `/projects` returns `DB`, `H2REC`, `TD`, `X2B`); earlier `/docs` 401 was unauthenticated access. **No write authorization** for tasks/custom fields/webhooks/Git/agent runs; no 4Prime project exists; X2B-69 is id 637 Todo; MR `!449` open draft (`0e2d9c58…`) conflicts with X2B-69 (`EX-04`). Readback is not write/reconciliation approval.
- `rx-back` SSH is unreachable (`Connection timed out during banner exchange`); BSC is deferred and not on the critical path.
- OpenFlowKit/SCIP branch `codex/openflowkit-scip-20261223` is an uncommitted working branch; do not treat uncommitted files as accepted evidence.
- V6 local state: architecture debt eliminated (**106 modules / 180 edges / 0 violations / 0 cycles**); 89 canon records validated with PyYAML; 16 managed files adopted; disposable PG replay 21/21 PASS; 4 first-wave local extraction candidates; real 11-component local platform BOM assembled but validator rejects sole `INCOMPATIBLE_DATABASE_REVISION` (revision 2 vs proposed matrix [44,45]); admission `NOT_GRANTED`; collector coverage 96.29%/94.44% PASS at prior SHA, full root coverage 71.57%/64.47% FAIL and STALE vs current HEAD; hosted CI NOT_RUN.
- Post-integration independent qualifiers on clean main (V7 durable receipts under `docs/operations/evidence/v7/` at `92b6f63`): governance `NOT_QUALIFIED / INSUFFICIENT_EVIDENCE` (local components PASS, 38 PASS/0 FAIL/1 PARTIAL/6 NOT_RUN/2 UNKNOWN/1 BLOCKED, 43/43 negative controls rejected, 9 blockers); architecture `NOT_QUALIFIED / ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED` (33 PASS/0 FAIL/1 PARTIAL/4 NOT_RUN/2 UNKNOWN/1 BLOCKED, 23/23 negative controls rejected, 7 blockers); `CONTROLLED_OPERATIONAL_READY` **NOT ACHIEVED**; release admission **NOT GRANTED**.
- V7 state: **115 modules / 193 edges / 0 architecture violations / 0 cycles**; canon **93 records / 0 violations**; service connectivity snapshot **20 services / 40 links** (current durable snapshot: readiness UNKNOWN 10 / DEGRADED 8 / READY 1 / NOT_RUN 1; 20 PASS / 9 PARTIAL / 10 UNKNOWN / 1 NOT_RUN links, 0 E2E PASS) derived from Runtime Registry/contracts/release/evidence (no second registry); tool decisions **29 entries** (KEEP 20 incl. 8 mandatory, OPTIONAL 7, OPTIMIZE 1, CONSOLIDATE 1, REMOVE 0); collector coverage **96.29% line / 94.44% branch PASS** at `92b6f63`; full root coverage at `9e16934` **69.51%/62.67% FAIL** (3 Python-3.11 env failures verified under 3.12; 36 unauthorized exclusions); hosted CI **NOT_RUN**; Factory/X2B/4Prime coverage **NOT_RUN**.
- Host restart cleaned ephemeral operator temp evidence; historical temp paths in reports are stale and missing evidence is `UNKNOWN/NOT_RUN`. Durable V7 receipts are committed under `docs/operations/evidence/v7/`; prefer durable/committed evidence for new qualifications.
- V7-A11 distributed execution (iMac) DE-01–DE-08 (2026-12-25): code `3885218`; execution-node port/SSH adapter + `alphadev-imac` wrapper; OpenCode scoped permissions (raw ssh/scp/sftp/rsync/mosh denied; wrapper allow) with verified backup; global AGENTS discovery; Git bundle sync `269eff6→3885218` + 7/7 context hashes + binding `acb-fb996d60aa645432`; deterministic remote smoke/cancel/duplicate/stale PASS; Console Overview/Agents execution nodes PASS (schema 0 errors); **remote model/Temporal BLOCKED_AUTH** (no credential copying; copied credentials removed; native Codex ChatGPT quota exhausted; OpenCode unauthenticated; Temporal pollers 0); DE-07 NOT_RUN; DE-08 `DISTRIBUTED_QUALIFICATION_NOT_GRANTED`; evidence `docs/operations/evidence/imac-execution-node-de-20261225/`, report `docs/architecture/V7-A11-DISTRIBUTED-EXECUTION-QUALIFICATION.md`; old `imac-execution-node-20261225` superseded/not accepted; V7 verdict/admission unchanged.
- `docs/roadmap-execution.md` §34.16 records V7 service connectivity, tool decisions, SOLID/coverage work and independent service/efficiency qualification.
- 4Prime MR `!25` is a delivered candidate (`a6d4bbf…`, pipeline `3238884646` success) awaiting independent review/acceptance; issue source is docs backlog fallback because no 4Prime ITSPlan project exists.

## Rules

- Use existing execution environment: Railway, Temporal, ITSPlan, Agent Factory, OpenCode, Agent Harness, Harness², Document Worker.
- Do not create new infrastructure, databases, orchestration services, duplicate knowledge stores, or duplicate product issues/MRs.
- Use isolated worktrees for writers; one owner per shared file; never force-push or merge without explicit owner acceptance.
- Report every task in the format: `Task ID | Project | Status | Source SHA | Candidate SHA | MR | Pipeline | Evidence path | Started UTC | Finished UTC | Next action`.
- Gate status vocabulary: `NOT_RUN`, `RUNNING`, `PASS`, `FAIL`, `BLOCKED`, `NOT_APPLICABLE` (with scope justification).


## AlphaDev V1 final startup checks

Before execution, reconcile actual state: Git HEAD/remote HEAD/uncommitted changes/worktrees/branches;
open MR/PR; active and stopped agent sessions; current X-Plan backlog/roadmap/milestones; runtime
health; QUAL/readiness gates; latest confirmed engineering receipts. Verify four critical points:
(1) actual X-Plan extension/API capabilities, (2) reuse of existing LVH CI standard, (3) working
Factory/Temporal/Harness²/Document Worker/PostgreSQL/GitLab/GitHub/runtime availability,
(4) current QUAL/MR/unfinished task states. Historic PASS is not current runtime PASS. Final master
spec: `docs/roadmap-execution.md` §34.13; backlog Track H: `docs/operations/ENGINEERING_BACKLOG.md`.

## V8 closure update (2026-12-30)

X-Plan/ITSPlan read auth is verified with `x-api-key` (API 2.2.0; projects DB/H2REC/TD/X2B; no 4Prime X-Plan project; 4Prime mapping still owner-gated). X2B board has 64 issues; `X2B-69` is Done and MR `!449` is closed (not merged), so the earlier open-draft conflict is obsolete. No X-Plan writes are authorized. Fresh local probes are in `docs/operations/evidence/v8-closure-20261230/`; current candidate work is on branch `codex/v8-operational-recovery-20261228`; no new infrastructure.
