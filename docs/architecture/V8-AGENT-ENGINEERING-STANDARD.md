# AlphaDev V8 — Unified Agentic Engineering Standard

Status: canonical standard, 2026-12-28. This document records the L1/L2/L3
standard and delegates machine-readable data to `agents/roles.json`
(`tools/role_standard.py`) and `agents/model-registry.json`. It extends the
existing V4–V7 contracts; it does not replace X-Plan, Agent Factory, Temporal,
Alpha-Wiki, Git/CI or the project-standard schemas.

## Responsibility levels

| Level | Name | Responsibility | Default model profile |
|---|---|---|---|
| L1 | Engineering Execution | Bounded implementation, fixes, tests, migrations and concrete file changes; self-check only | `execution` (efficient coding) |
| L2 | Engineering Specialists | Module analysis, review, integration, documentation, release preparation and context reconciliation | `specialist` / `knowledge` |
| L3 | Engineering Intelligence | Goals, decomposition, architecture, critical decisions, coordination and independent acceptance | `orchestration` (frontier) |

The level is responsibility, not a fixed model class. The concrete model
registry is versioned separately and currently `TARGET_UNQUALIFIED`: routing is
a policy hypothesis to qualify, not a proven ranking.

## Routing and escalation

Route by **task class → responsibility level → risk/complexity → context
requirement → capability → runtime**. L1 handles concrete bug fixes, unit
tests, approved API implementation and single-module docs. L2 handles large
repository analysis, long-context documentation, cross-module integration,
code/contract/security review and release preparation. L3 handles architecture,
complex financial invariants, roadmap management and critical independent
review. Deterministic tools (Git, SQL, CI, linters, coverage, contract
validators) require no LLM.

Escalate L1 → L2 → L3 only for a recorded reason: acceptance/review failure,
repeated defect, architectural uncertainty, high risk, missing capability,
context-quality failure or an independent-review request. Escalation evidence
is stored with the task/run; frontier models are not the default for mechanical
work.

## Role, team and model contract

- `agents/roles.json` holds the canonical `responsibility_levels`, 30-role
  `role_library`, five `team_profiles`, `model_policy`, 15-stage `lifecycle` and
  `separation_of_duties`. Its existing nine-project-role `roles` array remains
  for the V4/V5 project-standard contract. `tools/role_standard.py` plus
  `tools/project_standard.py` are the only generators; project-standard
  validation fails on `ROLES_PROFILE_DRIFT` if the JSON is independently edited.
- `agents/model-registry.json` holds candidate model classes per profile and
  qualification status; it is generated from `tools/role_standard.py`,
  managed in the project-standard manifest, and validated as
  `TARGET_UNQUALIFIED`. Never infer qualification from inclusion; the separate
  OpenCode routing adapter consumes concrete candidates from it without
  changing qualification status.
- Prompts are versioned in `references/prompts/registry.json`; prompts and role
  profiles are pinned by Git, never duplicated in a second role library.
- Teams are assembled dynamically by project profile, risk and scope. Small
  fixes use an implementation agent plus an independent reviewer; financial
  releases add contract/security review, merge, release, deployment and
  acceptance roles.
- **Policy propagation and routing:** `TaskSpec.model_policy` is an optional
  selection object (`profile`, `level`, `task_class`, `escalation_reason`,
  `policy_status`). Canon-aware context assembly records it in the context
  binding/receipt (`model_policy`) and renders a Model policy section; old
  bindings without the optional field remain valid, and omitted input stays
  `NOT_RUN`. For task execution, `factory/src/agent_factory/model_routing.py`
  validates the task class/level/profile against `agents/roles.json`, requires
  a non-empty `escalation_reason` for escalations, resolves the first concrete
  candidate from `agents/model-registry.json`, injects/verifies `-m <model>` on
  OpenCode argv, and records a `model_routing` receipt entry. Candidate
  qualification status is carried as `TARGET_UNQUALIFIED` and never upgraded by
  routing; profiles with only placeholder candidates (for example current L3
  orchestration and long-context knowledge) fail closed with `NO_ROUTABLE_MODEL`.
  This executes policy selection through the existing OpenCode adapter, not a
  new provider client or model-performance qualification.

## Separation of duties

| Action | Actor | Mandatory precondition |
|---|---|---|
| Implement | Execution agent | Bounded scope and ownership |
| Review | Reviewer | Independent from author; exact candidate SHA |
| Approve | Independent reviewer | Exact candidate SHA |
| Merge | Merge owner / CI | Required approvals and gates |
| Build | CI | Reproducible artifact |
| Release | Release engineer | Release contract and BOM |
| Deploy | Authorized operator / CI | Approved environment and artifact |
| Accept | QA / product owner | Verified outcome |
| Rollback | Authorized operator | Runbook and recovery evidence |

A reviewer never silently edits the candidate. A new commit invalidates prior
approval applicability. An author does not approve their own critical work.
Merge/deploy roles cannot widen permissions or bypass branch protection.

## Lifecycle

Requirements → architecture/plan → context/assignment → implementation → local
verification → merge request → independent review → CI qualification → merge →
release candidate → stage deployment → product acceptance → production release →
post-deployment verification → accept and learn.

Research and non-release tasks use the matching short profile and do not pass
through MR/merge/production stages. CI PASS, merge, deployment and product
acceptance remain separate evidence surfaces.

## Authority

| Domain | Canonical owner |
|---|---|
| Projects, requirements, roadmap, backlog, final task status | X-Plan / ITSPlan |
| Standards, role definitions, prompts, model policy, API/SQL/event contracts | Git |
| Agent identity/team membership, assignment | Agent Factory + X-Plan link |
| Durable workflow state | Temporal |
| Runtime sessions | OpenCode / Codex / selected harness |
| Engineering memory | Alpha-Wiki |
| Source code and commits | GitLab / GitHub |
| Pipeline and test artifacts | CI/CD |
| Release artifacts | Artifact registry |
| Independent acceptance evidence | Harness² |
| Monitoring | AlphaDev Analytics (read-only projection) |

No SQL read model, dashboard, wiki or snapshot is a second backlog or task manager.

## AlphaDev Analytics

The four existing screens remain **Overview, Agents, Code, Models**. The
projection adds responsibility-level distribution (L1/L2/L3), lifecycle state
(implementation, review, CI, merge, release, deployment), model-profile
allocation and outcome metrics. It shows only observed evidence; `UNKNOWN` is
not zero, usage is not double-counted across parent/child sessions, coverage is
bound to exact SHA and primary acceptance evidence is drillable. Scoring agent
rankings is deferred until the source metrics are qualified. Recording or
passing a model policy is not routing execution or performance qualification.

## Backlog alignment

Use existing AD workstreams (AD-01…AD-08) rather than a new program. Record
AD-01-OWNERSHIP, AD-02-ROLE, AD-02-TEAM, AD-02-MODEL, AD-03-KIT, AD-03-RELEASE,
AD-04-EXEC, AD-04-ESC, AD-05-CONTEXT, AD-06-QUAL, AD-07-DATA, AD-07-UI and
AD-08-E2E in X-Plan only after matching equivalent existing tasks. This
repository's `docs/operations/ENGINEERING_BACKLOG.md` indexes the local state;
it is not an X-Plan write.
