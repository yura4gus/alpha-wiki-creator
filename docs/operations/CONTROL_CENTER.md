# Engineering Control Center (Operator Dashboard)

Purpose: give the operator one controlled view of progress, results, facts, logs, agents, files, tasks, milestones, roadmap, code changes, commits, deployments, statuses and aggregated release blockers across projects. This is an operator surface over existing authorities, not a new task manager, memory store or heavy observability stack.

## Strategic correction — AlphaDev V1 (2026-12-23)

Two interfaces with separate responsibilities:

- **X-Plan / ITSPlan — Engineering Control Center:** projects, roadmap, goals/milestones,
  tasks, agent assignment/execution, context references, code changes (branch/worktree/commit/MR),
  quality/CI/Harness²/independent review, acceptance criteria/results, blockers, recovery/handoff,
  release candidate/deployment/smoke. X-Plan is the primary operator control plane; do not build
  a second task manager, roadmap or backlog. Integrate only via verified X-Plan APIs/custom fields/
  webhooks/extensions; audit capability before changing X-Plan.
- **AlphaDev Analytics — Engineering Intelligence:** analytics over the same unified engineering
  data. Four screens: **Overview** (accepted tasks, first-pass acceptance, completed agent runs,
  commits, tokens), **Code** (commits/MR/files/LOC/complexity/duplication/architecture violations/
  review findings/regressions), **Agents** (active/completed agents, sessions, subagents, accepted
  tasks, recovery, context retention, rework), **Models** (exact provider/model/version/reasoning
  profile, task class, input/output/reasoning/cache tokens, provider cost with `UNKNOWN`, quality/
  acceptance/rework). Quality is a cross-cutting dimension, not an isolated metric. Unified filters:
  project, period, model, task class. UI target: Shadcn UI, Indigo, light/dark, compact typography,
  progressive disclosure; simple tables first.
- **Unified engineering data:** Alpha-Wiki (knowledge), Agent Factory (execution), Harness²
  (verification), OpenFlowKit (workflows/discovery), Temporal (orchestration), Document Worker
  (synchronization), GitLab/GitHub/OpenCode/Codex/PostgreSQL/Railway feed both interfaces. Do not
  duplicate sources; reuse existing PostgreSQL/backend/API/CLI read models; no new analytics DB, event
  broker or microservice without proven need. Data lineage:
  `Project → Task → Agent Run → Session → Model → Commit → MR/CI → Acceptance/Evidence`.
  Deduplicate parent/child receipts; preserve provenance/freshness/exact SHA/evidence; `UNKNOWN`
  is never zero; do not double-count usage; distinguish unique agents vs runs vs sessions vs accepted
  tasks; LOC/commits/tokens are not quality.

Priorities: P0 Unified Engineering Standard (AD-01..06), X-Plan Native Integration, System
Qualification QUAL-05..13; P1 AlphaDev Analytics MVP (A07.3–A07.7) and Model Performance by task
class; P2 standalone full Control Center deferred until demonstrated necessary.
The current `scripts/operator_dashboard.py` CLI is a **provisional local read-only telemetry/analytics
prototype**, not a competing control plane; it may feed AlphaDev Analytics until replaced by the
approved four-screen interface. A07.3 adds `contracts/alphadev-analytics.schema.json` and
`scripts/alphadev_analytics.py` (stdlib-only read-only normalized snapshot `alphadev-analytics.snapshot/v1`)
as the telemetry read model for the four screens; live API adapters and quality receipts remain partial/NOT_RUN.
A07.6 adds a read-only governance console `scripts/alphadev_console.py` + `console/`
(`contracts/console-view-model.schema.json`, Overview/Code/Agents/Models + governance drill-down/Indigo
light-dark/loopback server); it consumes normalized telemetry/analytics artifacts, keeps
UNKNOWN/NOT_RUN/STALE explicit, and is not yet wired to live X-Plan/GitLab/Railway/billing APIs.
V6-A10 adds read-only `collect-local` wiring real local validators/repo/canon/SQL/coverage/
qualification data + allowlisted `/api/source` drill-down (18 tests, headless desktop/mobile QA);
live external APIs remain UNKNOWN and synthetic fixtures are explicitly not qualification evidence.
V7-A01 adds a generated **Service connectivity** view in Overview: service records/dependencies derived
from Runtime Registry/contracts/release/evidence (`contracts/service-connectivity.schema.json`,
`tools/service_topology.py`), with runtime/readiness, qualification states, performance `null`s and
evidence drill-down; no separate manual registry; missing/stale evidence stays `UNKNOWN/NOT_RUN/STALE`.

## Quality First primary screen (owner correction 2026-12-23)

The primary operator view is **Engineering Quality Center**, not activity or token spend:
Goal completion, First-pass acceptance, Context retention, Code quality, Rework iterations,
Product quality, Regression rate, Operator interventions. Activity/resource cards (agents,
commits, LOC +/−, deployments, tokens, cost, duration) are secondary. All quality values must
link to task ID, project, source/candidate SHA, session ID, independent review receipt and
evidence path; missing data is `UNKNOWN` or `NOT_RUN`. Metric definitions/weights are in
[`QUALITY_METRICS.md`](QUALITY_METRICS.md); machine contract
`contracts/engineering-quality.schema.json`. QUAL-12 tracks implementation.

## Scope and principles

- **Reuse existing sources**: OpenCode sessions/events, ITSPlan/X-Plan, GitLab/GitHub, Agent Factory/Temporal, Railway, Harness², Alpha-Wiki/Document Worker, SCIP/SpannerCG index metrics, and existing evidence roots/receipts.
- **No new infrastructure first**: start with a local command-line dashboard reading existing repositories, evidence JSON/Markdown and read-only APIs; no new database, cloud service, or mandatory web app in MVP.
- **No mock data**: unknown/missing values display `UNKNOWN` with source status; never fabricate live readiness, costs or counts.
- **Do not mix activity and outcome**: LOC/commits/files are activity; roadmap progress is accepted results and closed mandatory gates.
- **Ownership**: read-only aggregation; operator controls (create/stop agents, assign tasks) are deferred to a later phase and must use existing APIs.

## Sources and data mapping

| Module | Current source candidates | MVP if live source unavailable |
|---|---|---|
| Projects overview | `docs/operations/ACTIVE_PROJECTS.md`, repo registry, GitLab/GitHub project metadata | show configured projects + `UNKNOWN` |
| Active agents / sessions | OpenCode evidence/API/session export or read-only local DB; runtime agent receipts | list known local subagent/controller records; `UNKNOWN` for live API |
| Tasks / milestones | X-Plan board snapshots (`post-v46-acceptance-20261223/xplan/board-after-engineering-context-sync.json`), ITSPlan readback, `docs/operations/ENGINEERING_BACKLOG.md`, receipts | parse backlog/receipts; `UNKNOWN` for live writes/API |
| Code activity | `git status`, worktrees, `git diff --numstat`, `git log`, branches/MR refs in known repos | exact git-local metrics |
| CI/CD / deployments | GitLab pipelines/MRs, Railway status/logs via read-only API/CLI | `UNKNOWN` or last evidence timestamp |
| Release blockers | `READINESS_GATES.md`, evidence receipts (`status`/`blockers`/`exception`), MR/pipeline states | aggregate local evidence; `UNKNOWN` for unreachable live source |
| Roadmap / gates | `docs/roadmap-execution.md` §33–34, `READINESS_GATES.md`, `EVIDENCE_INDEX.json` | parse gate tables/evidence index |
| Logs / activity timeline | evidence receipts, commit messages, session tool traces, pipeline/deploy events | aggregate local timestamps/events |
| Knowledge / docs | `wiki/log.md`, docs/operations, Document Worker receipts | git log/changed docs summary |
| Benchmark | `docs/operations/BENCHMARK_PROTOCOL.md` and benchmark receipts | show `NOT RUN`/result files if present |
| Costs / tokens | OpenCode session metrics, benchmark receipts, provider usage if available | `UNKNOWN` if not recorded |

## CLI MVP

Command shape (implementation may refine names after source discovery):

```bash
python3 scripts/operator_dashboard.py [--project all|X2B|4Prime|Alpha-Wiki|AI-Infra] \
  [--sources docs/operations/...] [--json] [--watch SECONDS]
```

Sections:
1. Overview: project cards, active agents, running/accepted/blocked tasks, commits, deployments, LOC +/-, blockers, cost.
2. Agents: agent/session ID, project, parent, model, status, current action, worktree/branch/SHA, tokens/cost, files/commits/LOC, latest evidence link.
3. Tasks & roadmap: task state (`TODO/READY/IN_PROGRESS/VERIFYING/READY_FOR_REVIEW/ACCEPTED/DONE/BLOCKED/NEEDS_OWNER/REWORK_REQUIRED/DEFERRED`), milestones, gates G01–G15, roadmap progress, critical path.
4. Code & CI/CD: commits, file creates/modifies/deletes, MRs/pipelines, deployments, runtime status.
5. Release blockers: aggregated blocker ID, project, owner, dependency, age, evidence reference, next action; exception class/disposition.
6. Activity & logs: chronological event stream with source/timestamp/evidence; no fake events.
7. Benchmark & economics: per-arm metrics and decisions from benchmark receipts.

Provide `--json` for machine consumption and deterministic sorting; optional `--watch` refresh is plain terminal polling (not a new service). A browser UI/SSE/event ledger can be a later phase only after MVP proves sources and contract.

## Minimal telemetry contract (if an event ledger is later added)

Event fields: `event_id`, `event_type`, `occurred_at` (UTC), `source`, `project_id`, `goal_id`, `milestone_id`, `task_id`, `agent_id`, `session_id`, `parent_session_id`, `workflow_id`, `repository`, `commit_sha`, `correlation_id`, `evidence_uri`, `payload`.

Event families: agent (created/started/heartbeat/completed/failed/resumed), task (created/assigned/started/blocked/completed/accepted/reopened), file (created/modified/deleted), git (commit.created/mr.opened/mr.merged), CI (pipeline.started/completed/test.failed), deploy (started/succeeded/failed/rolled_back), roadmap (milestone.created/completed), knowledge (document.created/knowledge.updated/rule.violated), release (gate.passed/failed/blocker.opened/closed), performance (usage.recorded/benchmark.completed/index.updated).

Invariants: idempotent event IDs/dedupe, source timestamp preserved, missing data is explicit, aggregates recomputable from raw records, no secrets/PII in events or dashboard output.

## Modules and backlog

| ID | Module | MVP? | Definition of Done |
|---|---|---|---|
| CC-01 | Architecture & existing UI/API discovery | YES | report of existing Factory UI/API, OpenCode/Git/evidence sources; reuse decisions |
| CC-02 | Data model / local snapshot cache | YES | normalized local output/snapshot contract (no new server DB) |
| CC-03 | OpenCode collector | YES (local/read-only) | sessions/agents/tokens/tool actions with source/status |
| CC-04 | Git/GitLab/GitHub collector | YES (git local; APIs when authorized) | commits/LOC/files/branches/MRs with exact SHAs |
| CC-05 | ITSPlan/X-Plan collector | YES (snapshots/read-only) | tasks/projects/milestones from verified snapshots; `UNKNOWN` if API 401 |
| CC-06 | Temporal / Agent Factory collector | YES (when live) | workflow/queue/agent state or explicit blocker |
| CC-07 | Deployment collector | LATER | Railway/GitLab deployment status readback |
| CC-08 | Release blocker aggregator | YES | deduped blockers with owner/evidence/next action |
| CC-09 | Dashboard CLI / JSON API | YES | `--project`, `--json`, deterministic output, tests |
| CC-10 | Overview UI | CLI first | all project cards from real/`UNKNOWN` data |
| CC-11 | Agent/task drill-down | YES CLI | session/task/worktree/MR/evidence links |
| CC-12 | Code & release monitor | YES CLI | git stats and blocker/gate view |
| CC-13 | Roadmap/milestone monitor | YES | gates/progress from canonical docs; no duplicate roadmap |
| CC-14 | Benchmark & economics | YES if receipts exist | arm comparison and `NOT RUN` state |
| CC-15 | Live qualification / reconciliation | LATER | reconciled with primary sources, no mock claims |
| CC-16 | Operator controls | LATER | create/stop agents/tasks via existing APIs only |

## Operator acceptance (MVP)

- Projects come from real configured sources or explicit `UNKNOWN`.
- Active agents and parent/child sessions visible where source is available.
- Tasks synchronized from verified X-Plan/backlog snapshot or explicitly `UNKNOWN`.
- Commits/files/LOC verified from Git.
- Pipelines/deployments shown or explicitly `UNKNOWN`/`BLOCKED`.
- Release blockers aggregated per project with evidence.
- Milestones linked to accepted tasks; timeline available.
- Benchmark shows real results or `NOT RUN`.
- Missing data is `UNKNOWN`; re-import does not duplicate events.
- Command runs locally without new services and without secrets.

Current state (2026-12-23): **CLI MVP + Quality First overview IMPLEMENTED** — Quality First view added in commit `82b5703` (cherry-picked from `e9e2190`), tests 14/14 PASS; no real quality receipts under `docs/operations/quality` yet, so cards show `NOT_RUN` until longitudinal/quality receipts exist. Base CLI MVP was committed in `76b6b8e` (`feat: add read-only control center CLI MVP and CC-01 discovery`, cherry-picked from `f21f84e`). Implementation map: [`CONTROL_CENTER_MVP.md`](CONTROL_CENTER_MVP.md). Commands: `python3 scripts/operator_dashboard.py [--project all|X2B|4Prime|Alpha-Wiki|AI-Infra] [--json]`. Unit tests: `python3 -m unittest tests.unit.test_operator_dashboard -v` → **8/8 PASS**. Sample local run read 2,280 OpenCode sessions (12 running jobs), 64 X-Plan tasks, 15 gates, 6 exceptions and 4 projects; live ITSPlan/GitHub/GitLab/Railway/Temporal/Factory APIs remain `UNKNOWN`/`BLOCKED` and are reported explicitly. Next: reconcile CC backlog statuses, add optional read-only live collectors when authorized, and connect benchmark receipts after BENCH-00 arms.


## Final AlphaDev V1 master specification consolidation (2026-12-23)

This final master spec replaces prior AlphaDev master prompts while preserving task IDs/evidence.
Architecture: **AlphaDev** unified engineering platform; **X-Plan** Engineering Operations (P0);
**AlphaDev Analytics** Engineering Intelligence (P1); existing stack under one unified standard:
Alpha-Wiki memory, Agent Factory execution, Agent Ops lifecycle, OpenFlowKit workflows, Harness²
verification, Document Worker sync, Temporal orchestration, GitLab/GitHub/OpenCode/Codex/
PostgreSQL/Railway/native Git; SCIP optional; SpannerCG optional after integrity. No separate UI per
internal component; no new task manager, roadmap, backlog, analytics DB/broker/service.

Engineering flow: Setup (AlphaDev standard) → Plan (X-Plan) → Context (Alpha-Wiki) → Execute
(Factory/OFK/Temporal) → Verify (CI/Harness²) → Deliver (MR/merge/approved deployment) → Accept &
Learn (X-Plan/Alpha-Wiki). Lead directions AD-01..AD-08 and milestones M0..M5 are recorded in
`docs/roadmap-execution.md` §34.13 and `docs/operations/ENGINEERING_BACKLOG.md` Track H. The current
`scripts/operator_dashboard.py` remains a provisional local read-only telemetry/analytics prototype;
AlphaDev Analytics is P1 and standalone Control Center is P2 deferred. Quality First weights/Q01–Q15
apply across all screens and acceptance; `UNKNOWN` is never zero and every metric links to evidence.
