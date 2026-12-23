# AlphaDev Modular PostgreSQL Data Boundaries (AD-01-DATA-BOUNDARIES)

Status: **design + local replay-verified schema; not applied to any existing PostgreSQL database or production system.**

This directory owns the logical/physical PostgreSQL model for AlphaDev engineering data. It defines eight module-owned schemas, one NOLOGIN runtime role per module, versioned per-module migrations, and least-privilege grants. The machine-readable ownership matrix is [`ownership.json`](ownership.json); its contract is [`contracts/data-ownership.schema.json`](../../contracts/data-ownership.schema.json); the architecture decision record is [`docs/architecture/AD-01-DATA-BOUNDARIES.md`](../../docs/architecture/AD-01-DATA-BOUNDARIES.md).

**Task authority:** X-Plan / ITSPlan remains the only writable task, backlog, roadmap and acceptance control plane. `core.external_task_refs` stores stable external references and observation timestamps only. No task lifecycle, backlog ordering, assignee or board state is duplicated here.

## 1. Existing AlphaDev data ownership inventory (read-only evidence)

Observed from repository code, contracts and prior audit evidence on 2026-12-23/24. No live database was probed or mutated while producing this design; local PostgreSQL was not assumed running.

| Existing source | Current owner / access | Data held today | Target module boundary |
|---|---|---|---|
| Alpha-Wiki markdown wiki (`wiki/**/*.md`, `wiki/log.md`) and canonical docs (`AGENTS.md`, `docs/roadmap-execution.md`, `docs/operations/*`) | Alpha-Wiki + Document Worker; file-based source of truth | Architecture memory, decisions, standards, operational state | `knowledge.documents`, `knowledge.revisions`, `knowledge.provenance`; standards/gates/contracts also map to `governance.canons` / `governance.contracts` |
| JSON contracts and quality receipts (`contracts/*.schema.json`, `alpha-wiki.engineering-quality.v1` receipts) | Repository + `contracts/engineering-quality.schema.json` | Schema definitions, quality receipts (currently 0 real receipts) | `governance.contracts`, `governance.contract_revisions`; `quality.quality_receipts`, `quality.metric_results`, `quality.critical_gate_results` |
| Evidence index and receipts (`docs/operations/EVIDENCE_INDEX.json`, local evidence directories) | Repository/operator temp evidence, read-only | Evidence paths, SHA-256 digests, gate/acceptance references | `governance.evidence_refs`, `governance.checks`, `governance.exceptions`; `quality.acceptance_evidence` |
| OpenCode local SQLite (`~/.local/share/opencode/opencode.db`) and Codex local state/rollouts | Local read-only SQLite/JSONL collectors (`scripts/alphadev_analytics.py`) | Sessions, parent/child links, models, token/cost telemetry, jobs | `integrations.ingestion_events` + cursors as ingest boundary; `factory.sessions`, `factory.model_profiles`, `context.checkpoints`; `analytics` projections |
| Normalized analytics snapshot (`alphadev-analytics.snapshot/v1`, JSON) | `scripts/alphadev_analytics.py`, local file | Projects, tasks snapshot, runs, sessions, models, commits, MRs/pipelines, quality summary | `analytics.project_metrics`, `analytics.projection_state`; external task refs in `core.external_task_refs` |
| X-Plan / ITSPlan live board and snapshots | External control plane, read-only integration | Tasks, columns, assignees, roadmap/backlog (authority remains X-Plan) | `core.external_task_refs` (stable refs only); `integrations.external_bindings` for external binding metadata |
| Agent Factory receipts and Temporal workflows (`factory/src/agent_factory/receipts.py`, `agent-factory.receipt/1`) | Factory code + filesystem state (local receipts absent; runtime blocked EX-02) | Workflow/task receipts, runs, review/acceptance steps | `factory.runs`, `factory.sessions`, `factory.acceptance_refs`; `quality` receipts for verification outcomes |
| Git repositories / worktrees / GitLab/GitHub MRs and pipelines | Git + read-only hosting APIs | Exact SHAs, commits, MR/pipeline status, repository identity | `core.repositories`, `context.git_cursors`, `governance.evidence_refs`, `factory.runs.base_sha/head_sha` |
| Provisional operator dashboard (`scripts/operator_dashboard.py`) | Local read-only prototype | JSON operator view/telemetry projection | Replaced as a read model by `analytics` projections; no duplicate task manager |
| Prior X2B V45/V46/Writer Guard evidence (read-only external facts) | X2B release evidence in operator temp dirs; not copied, not verified live here | X2B Stage schema 45/45 baseline, V46 checkpoint/restore and Writer Guard fencing evidence, existing `@4prime/persistence` is product/financial storage | **Not reused as engineering analytics storage.** Its lessons (immutable migrations, pre-migration checkpoint, writer fencing, restore proof) inform the backup/recovery notes below; no X2B/4Prime database verification or migration execution is claimed |

No existing AlphaDev engineering analytics PostgreSQL read model was found in this repository. No live PostgreSQL cluster was connected to, and no customer/financial data is included in this directory.

## 2. Module order and migration policy

Deterministic migration order is declared in `ownership.json`:

1. `core` — project, repository and external X-Plan reference identity
2. `governance` — canons, contracts, revisions, consumers, checks, exceptions, evidence refs
3. `factory` — agents, roles, teams, model profiles, runs, sessions, acceptance refs
4. `context` — checkpoints, context snapshots, git cursors
5. `knowledge` — documents, revisions, provenance, known errors
6. `quality` — quality receipts, Q01–Q15 metrics, critical gates, tests, coverage, acceptance evidence
7. `analytics` — read-model projections and consistency view
8. `integrations` — external bindings, webhook events, idempotent ingestion events, cursors

Policy:

- Module migration files live at `<module>/migrations/NNNN_<slug>.sql` (pattern `^[a-z_]+/migrations/[0-9]{4}_[a-z0-9_]+\.sql$`).
- Prefixes start at `0001` and are contiguous within each module; no duplicate prefixes or duplicate table/view/function definitions.
- Each file is applied in one transaction (`psql --single-transaction`); files must not contain `BEGIN`/`COMMIT`/`ROLLBACK`.
- Every DDL object must be explicitly schema-qualified with the owning module's schema; cross-schema DDL is forbidden.
- Apply order: `roles/*.sql` sorted → all module migrations in `module_order` then numeric prefix → `grants/*.sql` sorted. Grants are applied after migrations so views and functions exist.
- `roles/0001_roles.sql` creates exactly eight NOLOGIN module roles; `roles/0002_schemas.sql` creates exactly eight schemas and revokes `public` access.

## 3. Ownership matrix

| Module | Schema | Runtime role | Owned tables (migrations) | Read-only analytics views (`SELECT` to `alphadev_analytics`) | Write restrictions |
|---|---|---|---|---|---|
| core | `core` | `alphadev_core` | `core.projects`, `core.repositories`, `core.external_task_refs` (`core/migrations/0001_init.sql`) | `core.v_analytics_projects`, `core.v_analytics_task_refs` | Only `alphadev_core` DML; external X-Plan refs contain no writable task state |
| governance | `governance` | `alphadev_governance` | `governance.canons`, `governance.contracts`, `governance.contract_revisions`, `governance.consumers`, `governance.checks`, `governance.exceptions`, `governance.evidence_refs` (`governance/migrations/0001_init.sql`) | `governance.v_analytics_canons`, `governance.v_analytics_evidence_refs` | Only `alphadev_governance` DML |
| factory | `factory` | `alphadev_factory` | `factory.model_profiles`, `factory.roles`, `factory.agents`, `factory.teams`, `factory.team_members`, `factory.runs`, `factory.sessions`, `factory.acceptance_refs` (`factory/migrations/0001_init.sql`) | `factory.v_analytics_agents`, `factory.v_analytics_runs`, `factory.v_analytics_sessions` | Only `alphadev_factory` DML; acceptance refs point to quality receipt IDs without cross-module write |
| context | `context` | `alphadev_context` | `context.checkpoints`, `context.context_snapshots`, `context.git_cursors` (`context/migrations/0001_init.sql`) | `context.v_analytics_checkpoints`, `context.v_analytics_snapshots` | Only `alphadev_context` DML; metadata + digests, not raw context content |
| knowledge | `knowledge` | `alphadev_knowledge` | `knowledge.documents`, `knowledge.revisions`, `knowledge.provenance`, `knowledge.known_errors` (`knowledge/migrations/0001_init.sql`) | `knowledge.v_analytics_documents`, `knowledge.v_analytics_known_errors` | Only `alphadev_knowledge` DML |
| quality | `quality` | `alphadev_quality` | `quality.quality_receipts`, `quality.metric_results`, `quality.critical_gate_results`, `quality.test_runs`, `quality.coverage_reports`, `quality.acceptance_evidence` (`quality/migrations/0001_init.sql`) | `quality.v_analytics_receipts`, `quality.v_analytics_test_runs` | Only `alphadev_quality` DML; deferred acceptance trigger enforces critical rejection |
| analytics | `analytics` | `alphadev_analytics` | `analytics.projection_state`, `analytics.project_metrics` (`analytics/migrations/0001_init.sql`) | `analytics.v_project_metric_consistency` (self read-only view) | Writes only `analytics` projection tables; source modules only via granted views; `refresh_project_metrics(text)` function |
| integrations | `integrations` | `alphadev_integrations` | `integrations.external_bindings`, `integrations.webhook_events`, `integrations.ingestion_events`, `integrations.ingestion_cursors` (`integrations/migrations/0001_init.sql`) | `integrations.v_analytics_cursor_health` | Only `alphadev_integrations` DML; payloads referenced by digest |

Role files: `roles/0001_roles.sql`, `roles/0002_schemas.sql`; grant file: `grants/0001_module_grants.sql`. There are no cross-module `INSERT`/`UPDATE`/`DELETE` grants and no `PUBLIC` grants. Analytics receives `USAGE` on source schemas and `SELECT` on module-owned `v_analytics_*` views only; base tables remain ungranted.

## 4. ERD

```mermaid
erDiagram
    core_projects ||--o{ core_repositories : owns
    core_projects ||--o{ core_external_task_refs : references
    core_projects ||--o{ governance_exceptions : tracks
    governance_canons ||--o{ governance_contracts : defines
    governance_contracts ||--o{ governance_contract_revisions : versions
    governance_contracts ||--o{ governance_consumers : consumed_by
    governance_canons ||--o{ governance_checks : checked_by
    governance_contracts ||--o{ governance_checks : checked_by
    core_external_task_refs ||--o{ governance_evidence_refs : references
    core_projects ||--o{ factory_agents : has
    core_projects ||--o{ factory_teams : has
    factory_teams ||--o{ factory_team_members : contains
    factory_agents ||--o{ factory_team_members : joins
    factory_roles ||--o{ factory_team_members : grants
    core_projects ||--o{ factory_runs : runs
    core_external_task_refs ||--o{ factory_runs : external_task
    factory_agents ||--o{ factory_runs : executes
    factory_runs ||--o{ factory_sessions : has
    factory_sessions ||--o{ factory_sessions : parent_of
    factory_model_profiles ||--o{ factory_sessions : model
    core_projects ||--o{ factory_acceptance_refs : records
    factory_runs ||--o{ factory_acceptance_refs : references
    core_repositories ||--o{ context_checkpoints : checkpoints
    factory_runs ||--o{ context_checkpoints : checkpoints
    factory_sessions ||--o{ context_checkpoints : checkpoints
    core_external_task_refs ||--o{ context_context_snapshots : snapshots
    factory_runs ||--o{ context_context_snapshots : snapshots
    core_repositories ||--o{ context_git_cursors : observes
    core_projects ||--o{ knowledge_documents : owns
    knowledge_documents ||--o{ knowledge_revisions : revises
    knowledge_revisions ||--o{ knowledge_provenance : provenance
    core_projects ||--o{ knowledge_known_errors : tracks
    core_projects ||--o{ quality_quality_receipts : assesses
    core_external_task_refs ||--o{ quality_quality_receipts : assesses
    factory_runs ||--o{ quality_quality_receipts : run
    quality_quality_receipts ||--o{ quality_metric_results : metrics
    quality_quality_receipts ||--o{ quality_critical_gate_results : gates
    core_projects ||--o{ quality_test_runs : tests
    factory_runs ||--o{ quality_test_runs : run
    core_projects ||--o{ quality_coverage_reports : coverage
    quality_quality_receipts ||--o{ quality_acceptance_evidence : evidence
    core_projects ||--o{ analytics_project_metrics : projects
    core_projects ||--o{ integrations_external_bindings : binds
    core_projects ||--o{ integrations_ingestion_events : receives
    integrations_ingestion_events ||--o{ integrations_ingestion_cursors : cursor
```

Cross-module foreign keys use stable identity columns declared in earlier migrations (`core.projects`, `core.repositories`, `core.external_task_refs`, `factory.runs`, `factory.sessions`) with `ON DELETE RESTRICT` or `SET NULL`. No module has direct write privileges on another module's tables. Analytics computes projections only from granted views.

### Transaction-sensitive and idempotency constraints

- `quality.quality_receipts` and `quality.critical_gate_results` have `DEFERRABLE INITIALLY DEFERRED` constraint triggers: an `overall_verdict = 'ACCEPT'` receipt cannot commit unless all 10 critical gates exist and none is `FAIL` (Quality First critical rejection).
- `factory.sessions.parent_session_id` is a deferred self-FK, so parent/child rows can be inserted in one transaction regardless of row order.
- Idempotency: `integrations.webhook_events` `UNIQUE (provider, delivery_id)`; `integrations.ingestion_events` `UNIQUE (source_kind, source_event_id)` and `UNIQUE (idempotency_key)`; `integrations.ingestion_cursors` `UNIQUE (source_kind, cursor_key)`; `analytics.project_metrics` PK `(project_id, metric_id)`; `quality.quality_receipts` `UNIQUE (receipt_sha256)`; `factory.sessions` `UNIQUE (provider, source_session_id)`; `context.git_cursors` `UNIQUE (repository_id, ref_name, observed_sha)`.
- `UNKNOWN`/`NOT_RUN`/`NOT_APPLICABLE` rows in `quality.metric_results` and `analytics.project_metrics` must have null values (`UNKNOWN` is not zero).
- SHA-40/SHA-256 format checks, status enum checks, non-blank text checks, time-order checks, test total balance, and coverage bounds are enforced with `CHECK` constraints.

## 5. Roles and grants model

- Runtime roles: `alphadev_core`, `alphadev_governance`, `alphadev_factory`, `alphadev_context`, `alphadev_knowledge`, `alphadev_quality`, `alphadev_analytics`, `alphadev_integrations`. All are `NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT`; deployment maps service logins to these privilege principals.
- DDL is applied by the deployment/admin principal (cluster bootstrap superuser in disposable replay). Runtime roles never receive `CREATE` on schemas.
- Each module role receives `USAGE` on its own schema and `SELECT, INSERT, UPDATE, DELETE` only on its own schema tables, plus `SELECT` on its own views and needed function `EXECUTE`.
- `alphadev_analytics` receives `USAGE` on source schemas and `SELECT` only on `v_analytics_*` views plus DML on `analytics.project_metrics` / `analytics.projection_state`; it has no grant on source base tables and no cross-module write grant.
- `PUBLIC` is revoked from all module schemas, tables and functions; function `EXECUTE` is granted explicitly.

## 6. Backup and recovery notes

- **Status:** design only; nothing in this directory has been applied to production, stage, or any existing PostgreSQL cluster. No RPO/RTO is claimed for production.
- **Pre-migration:** deployment owners must take a verified backup/checkpoint and catalog checksum before applying any migration; migrations are forward-only and immutable once applied.
- **Writer fencing:** follow the X2B V45/V46 Writer Guard precedent (exact evidence facts only; no X2B data copied): fence writers before migration, hold a single lock, take a checkpoint, run migrations, and read back the schema/row state before releasing. Do not run destructive rollback automatically.
- **Restore validation:** restore into an isolated cluster, then verify roles, schemas, tables, constraints, views, grants and the analytics consistency view. This repository's `tools/data_boundaries.py replay` performs the equivalent validation from an empty disposable cluster.
- **Replay only:** local verification uses a temporary cluster created by `initdb`/`pg_ctl` under an explicit temp directory, Unix socket only, no network listener, and deletes the cluster afterwards. It never connects to an existing server.
- **Migrations:** add new files as `NNNN_<slug>.sql` in the owning module, update `ownership.json`, run static validation, then run disposable replay. Never edit an applied migration in place.

## 7. Local verification

```bash
python3 tools/data_boundaries.py validate --root .
python3 tools/data_boundaries.py replay --root . --temp-root /private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode
python3 -m unittest tests.unit.test_data_boundaries -q
```

`replay` exits `0` on `PASS`, `1` on `FAIL`, and `2` for `NOT_RUN`/`PARTIAL`/`BLOCKED`/`UNKNOWN` (for example when `initdb`/`pg_ctl`/`psql` are unavailable).
