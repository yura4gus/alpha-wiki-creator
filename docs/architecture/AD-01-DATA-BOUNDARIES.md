# AD-01-DATA-BOUNDARIES — Modular PostgreSQL Architecture & Data Ownership

- **Task:** AlphaDev V5 `AD-01-DATA-BOUNDARIES` (AD-01 Architecture Lead)
- **Status:** `IMPLEMENTED_LOCAL_PASS` design and local disposable replay validation; **not applied to any existing database or production system**
- **Scope:** logical/physical PostgreSQL model for AlphaDev engineering data, eight module schemas, module-owned migrations, least-privilege roles/grants, static validator and disposable replay
- **Machine-readable contract:** `contracts/data-ownership.schema.json`
- **Ownership matrix and ERD:** `database/alphadev/ownership.json`, `database/alphadev/README.md`
- **Validator/replay:** `tools/data_boundaries.py`

## Context

AlphaDev data currently lives across file and read-only sources: Alpha-Wiki markdown and canonical docs, JSON contracts and quality receipts, `docs/operations/EVIDENCE_INDEX.json`, OpenCode/Codex local SQLite telemetry read by `scripts/alphadev_analytics.py`, normalized `alphadev-analytics.snapshot/v1` JSON, read-only X-Plan snapshots/live API, Agent Factory JSON receipts, and Git/GitLab/GitHub metadata. `scripts/operator_dashboard.py` is a provisional read-only prototype. No engineering analytics PostgreSQL schema exists in this repository, and no existing PostgreSQL database was connected to or mutated to produce this design.

Prior X2B V45/V46/Writer Guard evidence was reviewed read-only as external facts: X2B has product/financial PostgreSQL persistence (schema lineage 44, Stage baseline 45/45 with V46 checkpoint/restore and Writer Guard evidence) that is **not** engineering analytics storage and was **not verified live or modified** here. Its operational lessons (immutable ordered migrations, pre-migration checkpoint, writer fencing, restore validation) are reflected in the backup/recovery notes without copying any customer or financial data.

## Decisions

1. **Eight module-owned schemas.** `core`, `governance`, `factory`, `context`, `knowledge`, `quality`, `analytics`, `integrations` are declared in deterministic order `core → governance → factory → context → knowledge → quality → analytics → integrations`. Each schema has exactly one runtime role (`alphadev_<module>`), NOLOGIN/NOSUPERUSER, with explicit grants applied after all migrations.
2. **X-Plan remains task authority.** No tasks/backlog/roadmap tables are created. `core.external_task_refs` stores stable external references (`provider`, workspace/project keys, external task ID, identifier, board ref, observed_at) only; task lifecycle columns are forbidden by validator rules.
3. **Minimal tangible tables with real constraints.** Ownership lists 37 tables and 15 views across the eight schemas with primary keys, foreign keys to stable identity columns in earlier modules, unique keys, `CHECK` constraints (statuses, exact SHA formats, non-blank text, time order, test totals, coverage bounds, `UNKNOWN` values null) and indexes.
4. **Transaction-sensitive integrity.** `quality.quality_receipts` and `quality.critical_gate_results` carry `DEFERRABLE INITIALLY DEFERRED` constraint triggers: an `overall_verdict = 'ACCEPT'` receipt cannot commit unless all 10 critical gates exist and none is `FAIL`. `factory.sessions.parent_session_id` is a deferred self-FK so parent/child rows can be inserted in one transaction.
5. **Idempotency constraints.** `integrations.ingestion_events` is unique on `(source_kind, source_event_id)` and `idempotency_key`; `integrations.webhook_events` on `(provider, delivery_id)`; `integrations.ingestion_cursors` on `(source_kind, cursor_key)`; `analytics.project_metrics` on `(project_id, metric_id)`; plus quality receipt digest, factory session source, and git cursor unique keys.
6. **No cross-module DML.** Runtime roles receive DML only on their own schema tables. Analytics receives `USAGE` on source schemas and `SELECT` only on module-owned `v_analytics_*` views (source base tables are not granted). `analytics.refresh_project_metrics(text)` computes projections through granted views into `analytics.project_metrics`; `analytics.v_project_metric_consistency` checks projected counts against source views. `PUBLIC` is revoked from all module schemas, tables and functions.
7. **Deterministic migration structure.** Module migrations follow `<module>/migrations/NNNN_slug.sql` with contiguous prefixes starting at `0001`; each file is applied in a single transaction by the deployment/admin principal; cross-schema DDL, transaction control and dangerous SQL constructs are rejected by static checks.
8. **No existing server access.** Replay creates a brand-new disposable PostgreSQL cluster via local `initdb`/`pg_ctl` under an explicit temp directory, configures `listen_addresses = ''` with a Unix socket only, applies roles/migrations/grants, runs idempotency, cross-module denial, deferred-constraint and projection-consistency checks, then stops and deletes the cluster even on failure. Missing binaries return `NOT_RUN`, never `PASS`.

## Architecture summary

- **Ownership matrix / ERD:** see `database/alphadev/README.md` and `database/alphadev/ownership.json`.
- **Roles and grants:** `database/alphadev/roles/0001_roles.sql`, `roles/0002_schemas.sql`, `grants/0001_module_grants.sql`.
- **Migrations:** `database/alphadev/<module>/migrations/0001_init.sql` for all eight modules.
- **Static validator:** checks ownership JSON Schema, required modules/tables/columns, migration naming/order/duplicates, DDL schema ownership, primary/unique keys, idempotency and deferred constraints, grants (rejecting cross-module writes, base-table reads by analytics, PUBLIC grants, broad grants), README/ERD matrix consistency, and secret-like material.
- **Receipt:** `alphadev.data-boundaries.receipt/v1` contains exact 40-hex `source_sha` / `baseline_sha`, UTC `observed_at_utc`, project/repository, status `PASS/FAIL/PARTIAL/BLOCKED/NOT_RUN/UNKNOWN`, checks, violations, evidence, and disposable replay metadata. CLI exit codes: `0` PASS, `1` FAIL, `2` other non-PASS.

## Verification

```bash
python3 tools/data_boundaries.py validate --root .
python3 tools/data_boundaries.py replay --root . --temp-root /private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode
python3 -m unittest tests.unit.test_data_boundaries -q
```

Sanitized sample receipt: `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v5-ad-01-data-boundaries-evidence-20261223/receipt.json` (local disposable replay; no existing X2B/4Prime database verification and no production migration execution).

## Risks / gaps / next integration points

- **Not applied anywhere:** schema design and replay proof only; production/stage application requires owner approval, a real migration runner integration, backup/checkpoint and readback plan.
- **No live data backfill:** mapping existing markdown/SQLite/JSON receipts into these tables is not implemented; AD-07 analytics ingestion should use `integrations.ingestion_events` with idempotency keys and provenance, and AD-05 knowledge ingestion should bind Document Worker revisions.
- **Analytics read-model scope:** only four project metrics are projected in this first slice; the broader Overview/Code/Agents/Models read models remain AD-07 work.
- **Cross-module references:** FKs only target earlier stable identity tables; `factory.acceptance_refs.receipt_id` remains a stable text reference to avoid a circular module dependency with `quality`, and must be validated by ingestion logic.
- **PostgreSQL feature baseline:** requires PostgreSQL 15+ (`UNIQUE NULLS NOT DISTINCT`, constraint triggers); deployment must confirm the target server version before any apply.
- **No X2B/4Prime DB claims:** no connection to existing clusters was made; X2B V45/V46/Writer Guard facts are prior read-only evidence only.
