# V6-A07 — SQL Architecture & Live Schema Governance

- **Task:** AlphaDev V6 `V6-A07` (SQL Architecture & Live Schema Governance)
- **Status:** `IMPLEMENTED_LOCAL_PASS` for governance read-model persistence and disposable PostgreSQL catalog evidence; real X2B/live catalog **`NOT_RUN/BLOCKED`** (owner DSN authorization required); **no existing database was connected to, started, reset, or mutated**
- **Scope:** governance telemetry read-model persistence adapter on existing `database/alphadev/**` schema, disposable replay/catalog fingerprint evidence, drift negative controls, upgrade compatibility, X2B read-only catalog request and migration adoption plan
- **Contracts / sources:** `contracts/governance-telemetry.schema.json`, `contracts/data-ownership.schema.json`, `contracts/database-governance.schema.json`, `database/alphadev/ownership.json`, `tools/governance_store.py`, `docs/architecture/AD-01-DATA-BOUNDARIES.md`
- **Evidence directory:** `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v6-a07-sql-live-evidence-20261224/` (includes `evidence-summary.json`, catalog snapshots/receipts, drift fixtures, runtime/X2B blocker JSON, and `generate_evidence.py`)

## Implementation

### Governance read-model persistence (`tools/governance_store.py`)

The adapter uses the existing `analytics` module-owned tables (no new tables, views, roles, or grants were added):

- `analytics.projection_state`: one deterministic row (`projector_name = 'governance_telemetry'`) upserted on the primary key. `source_status` JSONB stores `schema`, `model_digest`, `provenance`, and the validated `alphadev.governance-telemetry/1` read model. `status` maps integrity `OK/ISSUES/UNKNOWN` to `OK/PARTIAL/UNKNOWN`; `watermark_at`/`updated_at` use model `as_of` when present.
- `analytics.project_metrics`: per-project governance summary metrics upserted on `(project_id, metric_id)` with stale `governance_*` rows pruned inside the same transaction. Metrics include entity counts, source/evidence/gate counts, coverage percentages (never averaged), task outcomes, and contracts/canons counts. `UNKNOWN/NOT_RUN/NOT_APPLICABLE` values remain `NULL` (never zero). Provenance records `model_digest`, filters, source IDs/SHAs, entity counts, evidence refs, registered/unregistered projects, and display-to-core project id mapping.

Display telemetry project ids resolve to registered `core.projects` ids by exact `project_id`, exact `project_key` (`X2B` → `x2b`), or case-insensitive equivalents; unresolved projects stay visible in the persisted model/provenance and are listed in `unregistered_projects` without fabricated `project_metrics` rows (preserving the `analytics.project_metrics -> core.projects` FK and module boundary). The adapter never writes source module tables; it reads `core.v_analytics_projects` only through its granted analytics view.

Stable read API/SQL for Console/Dashboard:

- `read_projection`, `read_model`, `read_summary(global | project)`, `read_project_metrics(project)`, `verify_read_model_consistency`
- `PsqlClient` uses only stdlib + optional `psql`; read calls set `default_transaction_read_only = on`; credentials/DSN are never stored or printed; errors are sanitized.
- CLI: `python3 -m tools.governance_store {ingest,show,summary,metrics,verify}` with explicit connection arguments.

### SQL migration

- Added `database/alphadev/analytics/migrations/0002_governance_read_model.sql`: two non-unique supporting indexes (`projection_state_status_updated_idx`, `project_metrics_metric_status_idx`) for governance read queries. Existing `0001_init.sql` files, grants, and roles were not modified; `database/alphadev/ownership.json` only registers the new migration path.
- This deliberately preserves the existing schema counts checked by `tests/unit/test_data_boundaries.py` (37 tables, 15 views, 8 roles, 83 grants) and least-privilege ACLs.

## Verification (local disposable PostgreSQL 15.17 only)

| Check | Result | Evidence |
|---|---|---|
| `tools/data_boundaries.py validate --root .` | PASS (12/12 checks, 0 violations) | `data-boundaries-static.json` |
| `tools/data_boundaries.py replay --root . --temp-root <approved>` | PASS (21/21 checks, 0 violations; 11 SQL files applied, 12 cross-module denials, deferred constraint/idempotency/consistency PASS, cluster removed) | `data-boundaries-replay.json` |
| `python3 -m unittest tests.unit.test_governance_store -v` | PASS (6/6 tests, including real disposable PostgreSQL persistence) | `governance-store-tests.json` |
| Governance store double ingest | PASS: 1 projection row, 35 project metrics, no duplicates; model, digest (`055ed50080b558ec9f0b047bd8a4601302cdc1dc019f73450311c21010338751`), provenance, metrics read back identical after second ingest; consistency view 0 mismatches after `analytics.refresh_project_metrics('x2b')` | `governance-store-tests.json` |
| Cross-module write denial | PASS: core/governance/factory writes to analytics denied; analytics writes to governance/quality denied; analytics base-table `core.projects` read denied; granted analytics views and own tables readable | `governance-store-tests.json` |
| Unregistered project handling | PASS: model persisted, 0 fabricated metrics, provenance lists unregistered project; invalid model rejected without changing persisted projection | `governance-store-tests.json` |

## Catalog fingerprint and schema governance (disposable cluster)

All catalog work used fresh disposable clusters created with `initdb`/`pg_ctl` under the approved temp directory, Unix socket only (`listen_addresses = ''`), then stopped and removed. No existing cluster was connected to.

- **Fingerprint algorithm:** `alphadev.postgres-catalog/1`, SHA-256 via `tools/database_governance.py::normalize_catalog/catalog_fingerprint`.
- **Schema version label:** `0002` (latest analytics migration in this change set).
- **Expected snapshot / reproduced / observed:** all three normalized disposable catalogs match: fingerprint `b0778cc47d42d142d76efa96728806b2261b0c13a1062f6f0c52c1fa545fa0af`, counts `37` tables, `239` constraints, `21` indexes, `2` functions, `2` triggers, `83` grants; `evaluate_governance` receipt status **PASS**, all match flags `true` (`catalog-governance-receipt.json`). `expected` is the pinned normalized snapshot from disposable replay A; `reproduced` is an independent fresh disposable replay B; `observed` is a direct read-only query export of B (disposable only; **not** X2B/live). Snapshots/raw exports are saved alongside the receipt.
- **Migration replay (static SQL):** `migration-replay-receipt.json` status **PASS**, 12 ordered SQL files (2 role files, 9 module migrations, 1 grant file), 0 violations. The generic profile was adapted only to set `require_transaction_wrapper=false`, matching the repository's declared `psql --single-transaction` per-file policy (`migration_policy.transaction_mode`), not the default BEGIN/COMMIT-inside-file style.
- **Upgrade compatibility (0001 base → 0002):** `upgrade-compatibility.json` status **PASS**, 0 violation codes; adds exactly `analytics.project_metrics.project_metrics_metric_status_idx` and `analytics.projection_state.projection_state_status_updated_idx` (indexes 19 → 21), no removals or type changes.
- **Drift negative fixtures:** `drift-negative-fixtures.json` status **PASS** (both cases detected with status `FAIL`):
  - removed `quality.quality_receipts.quality_receipts_sha_unique` → `SCHEMA_DRIFT_CONSTRAINT_MISSING`, fingerprint changed;
  - changed `analytics.project_metrics.metric_id` type `text → integer` → `SCHEMA_DRIFT_COLUMN_TYPE`, fingerprint changed.
- **Static SQL parser diagnostic:** `catalog-static-parser-diagnostic.json` records 89 non-drift parser-normalization differences between the SQL-parser expected catalog (fingerprint `73044538f7ac4f7e43838732b7a82fed80a966ba62e5c3e0bfd1636310334888`, 230 constraints) and the live PostgreSQL catalog (239 constraints): 77 constraint expression differences (`IN (...)` vs `= ANY (ARRAY[...]::text)`/casts), 9 inline `DEFAULT ... CHECK (...)` constraints omitted by the static parser, and 3 expression/partial unique index normalization differences. These are tool limitations recorded for follow-up, not schema drift; the pinned-snapshot receipt above is the PASS comparison.
- **Existing live probe defect:** `tools/database_governance.py::probe_live_catalog` fails on PostgreSQL 15 with `aggregate function calls cannot contain window function calls` because `_LIVE_CATALOG_SQL_TEMPLATE` places `row_number()` inside `json_agg()` (`tool-live-probe-disposable-smoke.json`, status UNKNOWN/psql_failed). It was not modified (shared existing tool). The full 8-schema export worked around the query bug by moving `row_number()` into a subquery, then used the existing normalization/fingerprint/comparison functions.

## Runtime inspection and X2B/live status

- Local PostgreSQL binaries observed: `psql`/`initdb`/`pg_ctl`/`postgres` **15.17 (Homebrew)** at `/opt/homebrew/bin`. No authorized AlphaDev database/DSN exists; no local AlphaDev catalog was available. Snapshot observed no authorized socket/DSN; Homebrew data directories (`@15`, `@16`, `@17`) were inspected read-only (PG_VERSION present, no postmaster.pid) and not started/mutated. Any other ephemeral postgres processes seen during inspection were not connected to (`pg-runtime-inspection.json`).
- **Real X2B live catalog: `BLOCKED` / `NOT_RUN`.** Exact blocker: `OWNER_DSN_AUTHORIZATION_REQUIRED` — no owner-authorized read-only DSN or catalog snapshot for X2B Stage/Production was supplied. No connection attempt, no read of X2B tables/customer data/secrets, and no migration execution on X2B. See `x2b-live-catalog-blocker.json`.
- **X2B read-only catalog snapshot request:** owner supplies a read-only role/DSN (pg_catalog metadata only; no table row SELECT; `default_transaction_read_only=on`, short statement timeout). Plan: record exact X2B commit/registry sha256 and manifest hashes; export metadata via psql; normalize/fingerprint with `tools/database_governance.py`; compare to approved X2B expected catalog/registry baseline; keep Stage/Production unchanged. Because `probe_live_catalog` has the defect above, fix or use the documented equivalent read-only export query before authorized probing.
- **X2B migration adoption plan:** X2B product/financial persistence is not AlphaDev engineering analytics storage. Keep AlphaDev's eight module schemas in a dedicated AlphaDev PostgreSQL database/cluster unless the owner explicitly approves another topology. Do not apply AlphaDev migrations to X2B Stage/Production from this task. Any later X2B change requires separate change control: exact baseline SHA, read-only snapshot first, explicit approval/profile mapping for the financial-governance gaps (22 unwrapped transaction files, 82 destructive static findings, approved critical-object mapping), verified backup/checkpoint, writer fencing, single-lock `--single-transaction` application, and readback validation. V46 remains unexecuted by this task.

## Gaps / follow-up (not claimed as PASS)

1. **External live catalog NOT_RUN/BLOCKED:** X2B Stage/Production catalog fingerprints remain unknown until owner/DSN authorization and approved baseline are provided.
2. **Existing tool defects:** `probe_live_catalog` window-function SQL bug and static SQL parser normalization gaps (89 items) require separate owner-approved fixes; this task used a read-only export workaround and recorded the exact limitations.
3. **Architecture boundary registration pending:** `tools/governance_store.py` is a new module; `architecture/module-boundaries.json`/`architecture/dependency-baseline.json` were intentionally not edited (outside V6-A07 owned files). `python3 -m tools.module_architecture check` currently reports 1 new `UNMAPPED_MODULE` violation (`module|tools.governance_store|UNMAPPED_MODULE`); controller/integration must register it under the analytics context and refresh the baseline as done for prior wave modules.
4. **Read-model shape:** governance entities are persisted as a validated JSONB document with per-project summary metrics rather than new normalized per-entity tables; no new schema objects were added to preserve the existing ownership/test baseline. If normalized entity-level SQL queries are later required, an owner-approved migration + ownership/grants/README/test update is needed.
5. **No production/Stage execution:** all persistence/catalog evidence is disposable cluster local (`LOCAL_PASS`); no CI/Stage/Production claim.
