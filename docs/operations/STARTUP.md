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

## Known state as of 2026-12-23

These are verified facts, not future assumptions; re-check live at every startup.

- Temporal Cloud key was rotated; local `~/.config/temporal-mcp/.env` and Railway variables were updated (key expiry `2027-03-23T09:47:31Z`). Never print the key.
- Railway returns `Your trial has expired. Please select a plan to continue using Railway.`; services were not refreshed to the new key, pollers are `0`, and Harness `/api/agents` refused connections. Current blocker: **EX-02 EXTERNAL_DEPENDENCY / NEEDS_OWNER**.
- Local Docker/Spanner Omni metadata storage is read-only; live Omni recovery is not verified. Current blocker: **EX-02 EXTERNAL_DEPENDENCY**.
- ITSPlan API returns `401 Authentication required` without an approved credential; a browser GET-only readback sees workspace `ratexai` projects `DB`, `H2REC`, `TD`, `X2B`; no 4Prime project exists there.
- `rx-back` SSH is unreachable (`Connection timed out during banner exchange`); BSC is deferred and not on the critical path.
- OpenFlowKit/SCIP branch `codex/openflowkit-scip-20261223` is an uncommitted working branch; do not treat uncommitted files as accepted evidence.
- X2B `X2B-69` is open in `Todo`; Draft MR `!449` already implements it (`head 0e2d9c58…`, pipeline `3238237214` success). Avoid a duplicate implementation; owner review/provisioning is required.
- `docs/roadmap-execution.md` §34.14 records V4/V5 governance foundation, wave-2 integration and final
  independent governance qualification (local commits only, not pushed): architecture/db/canon/coverage/
  telemetry validators, module boundary ratchet, module-owned PostgreSQL design with disposable replay,
  release BOM/local extraction proof, SOLID/standard/CI/context/console, architecture qualification and
  final QA harness. Local component/regression checks PASS; final independent verdict is
  `NOT_QUALIFIED / INSUFFICIENT_EVIDENCE`; runtime/owner blockers remain NOT_RUN/BLOCKED.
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
