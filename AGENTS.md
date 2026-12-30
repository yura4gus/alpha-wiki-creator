# alpha-wiki-creator Agent Instructions

Alpha-Wiki plugin repository and release-hardening workspace.

This repository uses Alpha-Wiki as its durable markdown memory layer.

- **Preset:** software-project
- **Overlay:** none
- **Wiki dir:** `wiki/`

## Start Here

1. Read `wiki/graph/context_brief.md` before substantial project work.
2. Use the wiki to recover project purpose, boundaries, contracts, decisions, risks, and gaps.
3. Cite source wiki pages when an answer or implementation decision depends on project memory.
4. Run `python3 .alpha-wiki/run.py -m tools.status --wiki-dir wiki` when the current state is unclear.
5. For operational work, read [`docs/operations/STARTUP.md`](docs/operations/STARTUP.md) and the operations entrypoints it links.

## Operational Entrypoints

These operational docs are maintained in place; link to them instead of copying their status tables into instructions:

- [`docs/operations/STARTUP.md`](docs/operations/STARTUP.md) — startup reading order and read-only preflight.
- [`docs/operations/RUNTIME_REGISTRY.md`](docs/operations/RUNTIME_REGISTRY.md) — services, endpoints, versions and verification commands; private IDs stay in private operator records.
- [`docs/operations/ACTIVE_PROJECTS.md`](docs/operations/ACTIVE_PROJECTS.md) — current projects, repositories, baselines and backlogs.
- [`docs/operations/ENGINEERING_BACKLOG.md`](docs/operations/ENGINEERING_BACKLOG.md) — AW/CG open tasks and product programs.
- [`docs/operations/READINESS_GATES.md`](docs/operations/READINESS_GATES.md) — operational readiness, G01–G15 gate ledger and exceptions.
- [`docs/operations/CODE_INTELLIGENCE.md`](docs/operations/CODE_INTELLIGENCE.md) — Native / SCIP / SpannerCG capabilities, metrics and limits.
- [`docs/operations/EVIDENCE_INDEX.json`](docs/operations/EVIDENCE_INDEX.json) — evidence paths, SHA/MR/pipeline references.
- [`docs/operations/BENCHMARK_PROTOCOL.md`](docs/operations/BENCHMARK_PROTOCOL.md) — real engineering A/B/C/D benchmark protocol and metrics.
- [`docs/operations/CONTROL_CENTER.md`](docs/operations/CONTROL_CENTER.md) — AlphaDev V1: X-Plan as operator control plane, AlphaDev Analytics (4 screens), metrics and telemetry contract.
- [`docs/operations/QUALITY_METRICS.md`](docs/operations/QUALITY_METRICS.md) — Quality First weights, Q01–Q15 metrics, critical rejection and verdict rules.
- [`docs/operations/LONGITUDINAL_BENCHMARK.md`](docs/operations/LONGITUDINAL_BENCHMARK.md) — six-session quality/context benchmark protocol.
- [`contracts/engineering-quality.schema.json`](contracts/engineering-quality.schema.json) — machine-readable quality receipt schema.

`docs/roadmap-execution.md` remains the only active roadmap; these files report operational state and backlog within roadmap §33–34.

## AlphaDev V1 Execution Contract

AlphaDev V1 is the final consolidated engineering platform specification (owner correction 2026-12-23; see `docs/roadmap-execution.md` §34.13). It supersedes prior AlphaDev master prompts while preserving existing task IDs, research, evidence and backlog entries.

- **X-Plan / ITSPlan is the Engineering Control Center** (projects, roadmap, goals/milestones, tasks, agents, execution, acceptance, blockers, delivery). Do not create a second task manager, roadmap manager or backlog.
- **AlphaDev Analytics is Engineering Intelligence (P1)**: Overview, Code, Agents, Models; quality is cross-cutting; reuse existing PostgreSQL/backend/API/CLI read models; no new analytics DB/service/broker without proven need. `scripts/operator_dashboard.py` is a provisional local analytics prototype, not a control plane.
- **Execution principle:** `STANDARDIZE → REUSE → SIMPLIFY → INTEGRATE → VERIFY`; **Quality First** applies (Q01–Q15, weights in `docs/operations/QUALITY_METRICS.md`, critical violations reject regardless of score).
- **Engineering flow:** Setup → Plan → Context → Execute → Verify → Deliver → Accept & Learn.
- **Ownership directions:** AD-01 Architecture, AD-02 Standards, AD-03 DevOps/CI, AD-04 Agent Engineering, AD-05 Knowledge, AD-06 Quality & Performance, AD-07 Product & Data (X-Plan Native + AlphaDev Analytics), AD-08 Independent QA.
- **Runtime:** use existing Alpha-Wiki, Agent Factory, Agent Ops, OpenFlowKit, Harness², Temporal, Document Worker, X-Plan, OpenCode/Codex, GitLab/GitHub, PostgreSQL, Railway, native Git/search; SCIP optional and SpannerCG optional only after integrity qualification. No duplicate infrastructure or second sources of truth.
- **Status/reporting:** task lifecycle `BACKLOG/READY/IN_PROGRESS/IN_REVIEW/VERIFIED/ACCEPTED/BLOCKED`; verification `NOT_RUN/LOCAL_PASS/CI_PASS/STAGE_PASS/PRODUCTION_PASS/UNKNOWN/STALE`; never conflate agent completion/CI pass/merge with acceptance or production; `UNKNOWN` is not zero; LOC/commits/tokens/agents are not quality proof.

## Engineering Governance Core & Modular Architecture Canon (V4/V5)

AlphaDev applies this canon to itself and managed projects. Canonical scope/status:
`docs/roadmap-execution.md` §34.14, `docs/operations/ENGINEERING_BACKLOG.md` Track I,
`docs/operations/READINESS_GATES.md` GOV gates, `architecture/module-boundaries.json`,
`database/alphadev/README.md`. Git is authoritative for canons/contracts/SQL design; X-Plan
remains sole task authority; AlphaWiki indexes/retrieves versioned context; PostgreSQL stores
normalized facts/receipts; AlphaDev Console is read-only. No new infrastructure/DB/service/repo
is created without proven necessity and required admission.

### Architecture

1. Follow the approved project architecture profile; Hexagonal/Clean Architecture is the default backend profile, with lighter profiles for frontend, documentation and utility repositories.
2. Keep domain independent of database, HTTP, Temporal, providers and other infrastructure; express application use cases through explicit ports; implement external integrations in adapters; compose/inject in bootstrap roots.
3. Preserve bounded contexts and module ownership; do not bypass public module contracts, introduce circular dependencies, or create unnecessary microservices/shared packages.
4. Enforce dependency direction and boundaries with executable architecture tests and an explicit baseline ratchet; existing debt stays visible and new unauthorized violations fail.
5. Proposed target repositories (`alphadev-platform`, `alphadev-contracts`, `alphadev-core`, `alphadev-governance`, `alphadev-agent-factory`, `alphadev-context`, `alpha-wiki-creator`, `alphadev-quality`, `alphadev-analytics`, `alphadev-console`, `alphadev-integrations`) are logical targets until ownership/contracts and owner approval exist; no physical split or remote creation by implication.

### SOLID

6. S — maintain single responsibility and high cohesion; one primary reason to change per module/class.
7. O — extend behavior through stable abstractions/extension points where justified, without rewriting core policy.
8. L — implementations of one interface preserve its declared behavioral contract; verify with shared adapter contract tests.
9. I — keep interfaces focused on consumer requirements; split oversized abstractions.
10. D — business logic depends on abstractions, not concrete infrastructure; wiring belongs in composition roots.
11. Also apply DRY without a giant shared library, KISS, YAGNI, separation of concerns, high cohesion/low coupling. Separate deterministic checks from qualitative review; never fabricate a SOLID compliance percentage.

### Database

12. Design domain model, invariants, ERD and SQL schema before dependent implementation; Git owns versioned SQL/migration contracts.
13. Each module owns its logical schema, migrations and roles; do not write another module's owned tables without an explicitly approved contract/API/event path.
14. Validate migration ordering/replay, upgrade compatibility, expected/reproduced/observed schema, catalog fingerprints, constraints/indexes/functions/grants and runtime drift.
15. Preserve transaction boundaries, financial/domain invariants and least-privilege grants; one PostgreSQL cluster initially; no production/stage mutation without owner authorization and recovery plan.

### Contracts

16. Version public API, event and package contracts in Git; use OpenAPI/JSON Schema/AsyncAPI or project-approved equivalents and keep source vs generated artifacts explicit.
17. Detect breaking changes against the correct target baseline before integration; require consumer/provider compatibility tests and notify affected agents/tasks.
18. Preserve contract/canon revisions during checkpoints and compaction; reject stale or incompatible execution context until reconciled.
19. Keep X-Plan as the only writable task authority; local schemas store external references, not a second task/backlog manager.

### Quality

20. Execute applicable architecture, contract, invariant and coverage tests; collect real native coverage (line/branch/changed-line) with exact SHA and provenance.
21. Do not infer coverage from passing tests, fabricate numbers, weaken tests or manipulate exclusions to satisfy gates; critical modules use stricter policy.
22. Preserve exact source/candidate SHA and evidence refs; `UNKNOWN` is not zero, `NOT_RUN` is not PASS, a historical PASS is not current evidence.
23. Critical architecture/quality changes require independent review/acceptance; no platform qualification from individual component pipelines or documentation alone.

### Repository discipline

24. Preserve existing Git history, uncommitted work, worktrees and prior evidence; never force-push/reset/overwrite active work.
25. Use isolated worktrees and explicit file ownership; one writer per shared file per wave; controller integrates shared canonical files.
26. Pin cross-repository/package dependencies; verify compatibility with a versioned Release BOM and exact artifact digests before platform release.
27. Prepare local extraction candidates and history-preservation proofs before repository extraction; no remote repository creation/push/protected merge without admission.
28. Exceptions must be explicit, versioned, scoped, approved, owned and time-bounded; expired/out-of-scope exceptions do not suppress failures.
29. Do not declare completion or qualification without executable evidence, exact SHA, tests/receipts and an honest list of gaps/blockers.

## AlphaDev V6 — Self-Governance & Operational Readiness (2026-12-24)

V6 applies the governance tools to AlphaDev itself; scope/state: `docs/roadmap-execution.md`
§34.15, `docs/operations/ENGINEERING_BACKLOG.md` Track I (V6), `docs/operations/READINESS_GATES.md`
V6 reconciliation.

- Keep the architecture baseline at **zero violations/cycles**; no hidden dynamic loader may bypass
  explicit ports/contracts. Re-run `module_architecture check`, `architecture_governance validate`
  and `solid_governance check` for changes.
- First-wave extracted repositories (`alphadev-contracts`, `alphadev-agent-factory`,
  `alphadev-governance`, `alphadev-platform`) are local candidates only until authorized remote
  creation/push; remaining components stay co-located and must be marked as such in BOMs.
- Real coverage/CI evidence must bind exact SHA; stale receipts are not current. Never weaken
  thresholds/exclusions or treat local full-suite coverage failure as PASS.
- Runtime/Temporal/Railway/Harness², live database catalog/migrations, X-Plan writes, remote
  push/MR and deployment require explicit owner authorization; read-only probes must not print
  secrets. X-Plan remains the only writable task authority.
- Release BOM/admission requires exact component SHAs/digests, resolved compatibility matrix,
  real integration receipt and independent acceptance; a local candidate is not release admission.
- Update existing GOV-G1–G11 and QUAL-05–13 statuses; `CONTROLLED_OPERATIONAL_READY` stays false
  until mandatory gates pass independently.

## AlphaDev V7 — Service Connectivity, Tool Decisions & Efficiency Qualification (2026-12-25)

V7 extends V6 with service integration and evidence-bound efficiency; canonical results:
`docs/roadmap-execution.md` §34.16, `docs/operations/ENGINEERING_BACKLOG.md` Track I (V7),
`docs/operations/READINESS_GATES.md` V7 reconciliation, `docs/operations/evidence/v7/`.

- **Service connectivity** is a machine-readable projection derived automatically from existing
  `RUNTIME_REGISTRY.md`, contracts, architecture/ownership, release BOM/candidate manifest and
  evidence/qualification receipts (`contracts/service-connectivity.schema.json`,
  `tools/service_topology.py`); do not create or hand-maintain a second independent registry.
  Console renders the generated connectivity/readiness/qualification/evidence drill-down; missing,
  stale or wrong-SHA evidence stays `UNKNOWN/NOT_RUN/STALE`, never PASS.
- **Tool decisions** use `KEEP | OPTIMIZE | OPTIONAL | CONSOLIDATE | REMOVE` grounded in raw
  benchmark/capability evidence (`governance/tool-decisions.json`); mandatory safety, financial
  invariant and independent acceptance controls are evaluated on correctness/overhead and never
  removed solely for runtime cost. No efficiency improvement claim without comparable accepted-task
  measurements; provider cost remains `UNKNOWN` unless billed provenance exists.
- **Execution waves:** Wave 0 fresh backup/baseline → service topology/architecture → runtime/CI/BOM
  → Factory/Context/X-Plan → telemetry/console → efficiency benchmark → integrated release BOM →
  independent acceptance. Live runtime/database/X-Plan/CI actions require explicit owner approval.
- **Evidence durability:** receipts/reports needed for qualification must be committed under
  `docs/operations/evidence/` or existing durable stores; ephemeral temp paths are provenance only
  and may be cleaned by host restart. A missing receipt is `UNKNOWN/NOT_RUN`, never reconstructed as
  PASS.
- **Acceptance:** V7 checklist items require executable/live receipts; local fixtures/screenshots/
  component tests alone do not grant release admission or `CONTROLLED_OPERATIONAL_READY`.
- **Remote execution node (V7-A11 DE-01–DE-08, 2026-12-25):** authorized remote iMac integrated
  behind the execution-node port/SSH adapter (`factory/src/agent_factory/execution_node.py`,
  `execution_node_ssh.py`, `scripts/alphadev_imac.py` wrapper); scoped OpenCode persistent
  permissions with hash-verified config backup, global AGENTS discovery, verified Git bundle
  source/context continuity (`3885218…`), bounded delegation contract and execution-node tables in
  existing Console Overview/Agents verified. Remote model and Temporal qualification remains
  `BLOCKED_AUTH`: no credential copying; copied credentials were removed; native Codex login quota
  exhausted; OpenCode unauthenticated; remote Temporal pollers 0. Evidence:
  `docs/operations/evidence/imac-execution-node-de-20261225/`; report:
  `docs/architecture/V7-A11-DISTRIBUTED-EXECUTION-QUALIFICATION.md`; earlier credential-copy evidence
  directory is superseded/not accepted. V7/release verdict unchanged.

## AlphaDev V8 — Unified Agentic Engineering Standard (2026-12-28)

V8 formalizes the three responsibility levels without replacing the existing V4–V7 contracts:

- **L1 Engineering Execution** — bounded implementation, fixes, tests and concrete file changes; `execution` model profile, efficient/coding models by default.
- **L2 Engineering Specialists** — module analysis, review, integration, long-context knowledge work, documentation, release preparation; `specialist` or `knowledge` profile.
- **L3 Engineering Intelligence** — goals, roadmap decomposition, architecture, critical review and independent acceptance; `orchestration`/frontier profile only with a reason.

Canonical role/team/model data is `agents/roles.json` (responsibility levels, role library, team profiles, model policy, lifecycle and separation of duties), generated by `tools/role_standard.py`; concrete candidate model classes are in `agents/model-registry.json` and are `TARGET_UNQUALIFIED`, not a proven ranking. A project's nine mandatory functional roles remain in the same `agents/roles.json#roles` list; do not create a parallel role YAML or a second task/roadmap system.

- **Authority:** Git owns standards, role definitions, prompts, contracts and model policy; X-Plan/ITSPlan owns backlog and task state; Agent Factory owns AgentID/assignment; Temporal owns durable workflow state; Alpha-Wiki owns engineering memory; CI owns pipeline evidence; release/acceptance evidence is separate.
- **Separation of duties:** implementation, independent review, approval (exact candidate SHA), merge, release, deployment, acceptance and rollback are distinct actors/permissions. Reviewer changes require a new independent review. No self-approval, no bypassing required checks, no expanding deployment permissions.
- **Lifecycle:** requirements → architecture/plan → context/assignment → implementation → local verification → merge request → independent review → CI qualification → merge → release candidate → stage deployment → product acceptance → production release → post-deploy verification → accept-and-learn. Use the short profile for tasks that do not need release.
- **Runtime and verification:** OpenCode-first through the adapter; Codex remains an optional execution runtime. Harness² is an independent verification/acceptance harness (read-only evidence), not an execution runtime. Deterministic tooling (Git, SQL, CI, linters, coverage, contract validators) runs without an LLM where possible. Model escalation requires evidence (risk, complexity, repeated defect, capability/context failure or review finding).
- **Model-policy propagation:** optional `TaskSpec.model_policy` (`profile`, `level`, `task_class`, `escalation_reason`, `policy_status`) is normalized into the canon-aware context binding/receipt and rendered context; absence preserves legacy `NOT_RUN` behavior. This carries/receipts policy selection only — provider routing is not implemented by writing a model registry.
- **Detailed contract:** `docs/architecture/V8-AGENT-ENGINEERING-STANDARD.md`; backlog entries use existing `AD-*` workstreams and remain local until recorded in X-Plan.

## Mutability

- `raw/**` is source evidence. Do not rewrite it during normal agent work.
- `wiki/**` except `wiki/graph/**` is maintained markdown memory.
- `wiki/graph/**` is generated by deterministic tools. Never hand-edit it.
- `.alpha-wiki/config.yaml` is the only page-schema and cross-reference source of truth.
- `AGENTS.md` is the only human-readable project agent contract. Change it deliberately.
- `.claude/**` and `.codex/**` are optional runtime adapters, not competing project contracts.
- Preserve bidirectional wikilinks and run lint after wiki edits.

## Canonical Documents

- Maintain product specifications, contracts, decisions, and standards in place. Search the configured canonical set before creating another document.
- Use `docs/roadmap-execution.md` as the only active product roadmap and backlog. Dated plans and audits are supporting evidence, not competing priorities.
- A canonical document change and its `wiki/log.md` record are one change. Neither may claim the other changed when it did not.
- Create a new canonical document only when no existing document can own the lifecycle. Register it through ingest or an explicit `document-register` entry.
- Keep research, raw evidence, and temporary analysis outside the canonical set until accepted. Do not promote dated working notes into standards by implication.
- Before commit, run `python3 .alpha-wiki/run.py -m tools.document_worker check --root . --config .alpha-wiki/config.yaml`.
- Keep canonical documents, immutable evidence, working candidates, and generated views distinct. Wiki summarizes canonical sources; it does not create a second specification.
- Use `belongs_to` for one ownership parent, not for every dependency. Keep cross-links and decision authority separate from that hierarchy.
- For existing-document maintenance, use `document_worker plan`; bind repository sources through `source_file` or `source_files`. Prepare bounded reviewed JSON edits and run `document_worker apply`. See `docs/quickstart.md` (Maintain Existing Documents).
- Compaction removes redundant prose, not requirements, contracts, risks, open questions, or provenance. Resume an interrupted apply with the same plan and edits; never discard its pending transaction to claim success.
- Hooks and status checks do not imply a continuously running author. Do not launch an LLM from every tool hook or rewrite unchanged documents.
- The controller verifies the full requested outcome, governance/lint and cited retrieval before closing the task. A checkpoint alone is not acceptance.

## Engineering Writing

- Use short technical statements; remove filler and duplicate explanations.
- Keep purpose/scope, behavior/interface, acceptance/evidence, gaps and sources
  only where useful. Preserve required schema sections and frontmatter.
- Prefer compact tables or flow/code notation when clearer than prose. Link
  shared context instead of copying it. Maintain existing document owners.
- Preserve requirements, exceptions, exact diagnostics, identifiers, units,
  uncertainty and provenance. Never shorten away an unresolved question.
- Review authorized edits once for redundancy and meaning. Do not rewrite
  unchanged files, frozen evidence or historical records merely to shorten them.
- Give helpers bounded context and this writing standard; require result,
  evidence, checks, gaps and terminal status, not raw transcripts.

## Agent Workflows

Claude uses `/alpha-wiki:<operation>`; Codex uses
`$alpha-wiki:<operation>`. Both follow this contract and the same config.
Claude loads it through the native `.claude/CLAUDE.md` import adapter.

Return the result and decisive evidence concisely in the user's language.
Read relevant sources, preserve exact diagnostics, and stop when acceptance
passes. Reuse checks while their inputs match. Release blockers require an
applicable requirement, observed failure, affected step, and corrective action.
Use existing release rules; do not invent secrets, signing, or approval chains.

Preferred plugin invocations use the `alpha-wiki` namespace:

- `$alpha-wiki:init`
- `$alpha-wiki:doctor`
- `$alpha-wiki:ingest`
- `$alpha-wiki:query`
- `$alpha-wiki:lint`
- `$alpha-wiki:evolve`
- `$alpha-wiki:status`
- `$alpha-wiki:spawn-agent`
- `$alpha-wiki:render`
- `$alpha-wiki:review`
- `$alpha-wiki:rollup`
- `$alpha-wiki:audit-project`
- `$alpha-wiki:orchestrate`
- `$alpha-wiki:backlog`
- `$alpha-wiki:handoff`
- `$alpha-wiki:release-check`


Standalone compatibility skills use `$alpha-wiki-<operation>` only when the
plugin surface is unavailable. Do not install both surfaces together.

Project-local deterministic tools remain the source of truth:

```bash
python3 .alpha-wiki/run.py -m tools.doctor --project-dir . --platform codex --refresh
python3 .alpha-wiki/run.py -m tools.status --wiki-dir wiki
python3 .alpha-wiki/run.py -m tools.lint --wiki-dir wiki --config .alpha-wiki/config.yaml --dry-run
```

The launcher keeps dependencies in `.alpha-wiki/runtime/.venv`, outside the
product environment. First setup or a changed runtime manifest needs `uv`;
a prepared runtime can be reused without `uv`. Product manifests stay unchanged.

Codex project hooks are defined in `.codex/hooks.json`. Review and trust them with `/hooks` after init or an Alpha-Wiki upgrade.

## Native Subagents

Use Codex native subagents only for independent, material scopes:

- Prefer read-only exploration, audit, source analysis, and summarization.
- Choose the smallest useful number of independent subagents; one helper is valid.
- The controller records one pinned repository/SHA snapshot before fan-out; for
  dirty worktrees use `python3 .alpha-wiki/run.py -m tools.worktree_snapshot --root . --json-output`.
- Give every subagent a bounded scope, explicit non-scope, permissions, evidence format, and terminal status.
- Do not let subagents independently refresh shared remote refs or create nested subagents.
- Parallel writers must have disjoint files; a shared file has one writer per wave.
- Wait for every agent to reach a terminal state, then deduplicate and synthesize in the main task.
- Keep deterministic `doctor`, `lint`, `status`, `render`, and `rollup` backends in the main task.

Follow `references/codex-subagent-orchestration.md` when it is available.

## Optional AgentOps

Use `$alpha-wiki:orchestrate` only when the user asks for controlled,
multi-track delivery. AgentOps state lives under `wiki/agentops/`; it is not
part of normal initialization or the first-run path. The controller owns the
plan, deterministic checks, conflict resolution, and final synthesis. Native
subagents receive bounded scopes and write summarized session evidence rather
than raw logs.

Follow `references/agentops-control-layer.md` when AgentOps is enabled.

## Shared Contract

Read `.alpha-wiki/config.yaml` for the authoritative page schema and cross-reference rules. This `AGENTS.md` is the shared human-readable operating contract for every supported agent runtime.
