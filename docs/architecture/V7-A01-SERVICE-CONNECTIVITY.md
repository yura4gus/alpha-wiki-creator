# V7-A01 — Service Connectivity Contract, Derived Collector & Console Integration

- **Task:** V7-A01 Service Connectivity Contract & Console Integration (AlphaDev V7)
- **Worktree / branch:** `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v7-a01-service-connectivity-20261224` / `codex/v7-a01-service-connectivity-20261224`
- **Base HEAD:** `9e16934e7352be05a6cbf9a85d24c055b5b79e87`
- **Status:** `IMPLEMENTED_LOCAL_PASS / ARCHITECTURE_MODULE_REGISTRATION_PENDING` — schema, collector, executable link tests and Console view pass targeted tests; existing Console real-repository validator test fails only on the orchestrator-owned module mapping/baseline for new `tools/service_topology.py`. No live runtime/E2E qualification, release admission, network call or deployment is claimed.
- **Owned files:** `contracts/service-connectivity.schema.json`, `tools/service_topology.py`, `tests/unit/test_service_topology.py`, `tests/fixtures/service_connectivity/**`, `scripts/alphadev_console.py`, `contracts/console-view-model.schema.json`, `console/app.js`, `tests/unit/test_alphadev_console.py`, this report.
- **Sanitized external evidence root:** `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v7-a01-service-connectivity-evidence-20261224/`
- **Fixed sample timestamp:** `2026-12-24T15:00:00Z` (deterministic CLI `--observed-at`; no wall-clock timestamp in generated output).

## 1. Contract

`contracts/service-connectivity.schema.json` (`alphadev.service-connectivity/1`, JSON Schema draft 2020-12) defines derived records only; there is no manual status file, YAML/DB registry or duplicated service state:

- Top level: `schema`, `observed_at`, `candidate_sha`, `repository`, `sources[]`, `services[]`, `summary`, `validation`, `notes[]`.
- Service record: `id`, `name`, `component`, `required`, `repository_ref`, `git_sha`, `artifact_digest`, `contracts.{provided,consumed}[]`, `dependencies[]`, `runtime.{health,readiness,observed_at}`, `performance.{latency_p50_ms,latency_p95_ms,error_rate,recovery_time_ms}`, `qualification.{static,local_integration,live_integration,end_to_end}`, `evidence_refs[]`, `source_refs[]`, optional provenance/notes/mapping metadata.
- Dependency record: `service_id`, `required`, `kind` (`runtime|build|data|verification|control_plane|operational`), `connectivity` (`PASS|PARTIAL|BLOCKED|NOT_RUN|UNKNOWN|FAIL`), exact `evidence_ref`/`evidence_refs`, `reason`, `owner`, `observed_at`, and `verification {kind, ref, status, reason, owner}`. Every required link either references an executable local test/check (`tests.unit.test_service_topology.ServiceTopologyTests.<method>`) or carries an explicit BLOCKED/NOT_RUN reason and owner.
- Enums: readiness `READY|DEGRADED|BLOCKED|UNKNOWN|NOT_RUN`; qualification `PASS|PARTIAL|FAIL|NOT_RUN|BLOCKED|UNKNOWN`; freshness `CURRENT|STALE|HISTORICAL|UNKNOWN`.
- Performance fields stay `null` with `measurement_status=NOT_RUN` because no real latency/error/recovery measurement exists in local evidence. No contract field fabricates operational numbers.

## 2. Derived collector (`tools/service_topology.py`)

Stdlib-only Python 3.15 API + CLI (`collect`, `validate`, `list-services`; API aliases `collect`/`validate`). Reads existing sources read-only and never calls the network, credentials or writes the repository; only explicit `--output`/`--out` is written. It does not create a second registry: service records are derived on every invocation.

Sources parsed/used:

- `docs/operations/RUNTIME_REGISTRY.md#services-and-endpoints` markdown table rows (15 rows parsed in current repo).
- `architecture/module-boundaries.json` bounded contexts/runtime service ids; `database/alphadev/ownership.json` + migration files.
- `contracts/*.schema.json` (21 files including new schema; 40 schema identifiers discovered) and literal contract references in mapped source paths (per-service `consumed`/`provided`).
- `release/candidate-manifest.json`, `release/release-bom.candidate.json`, `release/integration-receipt.json` for exact component pins, artifact digests, dependency graph PASS and component tests.
- `docs/operations/EVIDENCE_INDEX.json` symbolic evidence lookup (no absolute path in output) for runtime receipt (`EV-V6-A04-RUNTIME`), read-only X-Plan/GitLab evidence (`EV-V6-A09-XPLAN-OPERATIONAL`), SQL/live-DB evidence (`EV-V6-A07-SQL-LIVE`) and qualification receipts (`EV-V6-A12-FINAL-QA`, `EV-V6-POST-INTEGRATION-VERIFY`).
- Read-only local Git probe (`git --no-optional-locks` `rev-parse`/`status`) for exact HEAD/dirty state and `local-probe:git.readonly` link verification.

Determinism and safety:

- `--observed-at` fixes freshness; without it the tool uses Git HEAD commit time, never wall clock. Repeated collection bytes are identical (unit test).
- Missing/invalid evidence degrades to `UNKNOWN`/`NOT_RUN`/`MISSING`; no fabricated PASS. Performance values remain null.
- Evidence bound to a different SHA or older than `max_age_seconds` is marked `STALE`/`candidate_match=false` while preserving original derived statuses (not current-HEAD credit). Real sample marks runtime/qualification/SQL/co-located release rows stale.
- `validate` rejects missing required catalog service/link, dangling/self/duplicate links, duplicate service ids, invalid enums/qualifications/readiness/connectivity/performance, verification/connectivity mismatch, missing source/evidence refs and forbidden scoring keys.

## 3. Service catalog and dependency graph

20 services derived from the catalog mappings plus current source/evidence (18 required, 2 optional: `github`, `codex`):

`contracts`, `governance`, `agent-factory`, `temporal`, `railway`, `harness2`, `x-plan`, `postgresql`, `git`, `gitlab`, `github`, `alpha-wiki`, `document-worker`, `console`, `analytics`, `ci`, `opencode`, `codex`, `platform`, `multi-repo`.

40 dependency links (39 required). Release-pinned build links verified by BOM `dependency_graph`/`contract_pins` evidence; local Git links verified by the read-only local probe; external links trace to exact evidence refs and blockers.

### Current derived snapshot (`observed_at=2026-12-24T15:00:00Z`)

| Metric | Value |
|---|---|
| Services (required) | 20 (18) |
| Links (required) | 40 (39) |
| Link connectivity | **20 PASS**, **14 PARTIAL**, **5 BLOCKED**, **1 NOT_RUN**, 0 UNKNOWN, 0 FAIL |
| Service readiness | **1 READY** (`git`), **13 DEGRADED**, **4 BLOCKED**, **1 NOT_RUN** (`ci`), **1 UNKNOWN** (`github`) |
| End-to-end PASS | 0 services/links (never claimed) |

Key blockers (derived, not text-only status tables):

| Area | Evidence record | Current derived result |
|---|---|---|
| Agent Factory / Temporal / Railway | Runtime receipt (`EV-V6-A04-RUNTIME`) bound to earlier SHA `5e779c6…` (stale) | Temporal API reachable but all 4 queues **0 pollers**; Railway `agent-factory-runtime` deployment **CRASHED**; harness restart loop/API refused; Agent Factory runtime/live/e2e **BLOCKED** (EX-02 owner-authorized redeploy) |
| Harness² | Runtime receipt checks | Offline profile `39/39` exit 0 (`local_integration=PASS`); live auth **BLOCKED** `SSH_TRANSPORT_UNAVAILABLE`; live/e2e `BLOCKED`; `platform->harness2` BLOCKED owner `Owner/DevOps` |
| PostgreSQL | SQL summary + blocker (`EV-V6-A07-SQL-LIVE`) source SHA `5382d10…` stale | Disposable local replay PASS at historical SHA → `local_integration=PARTIAL`; live catalog `BLOCKED` `OWNER_DSN_AUTHORIZATION_REQUIRED`; `governance/platform->postgresql` BLOCKED owner `Owner/Data` |
| X-Plan / ITSPlan | Live read-only auth evidence `2026-12-24T11:17:18Z` + reconciliation receipts | Read-only API auth verified; write/reconciliation authorization absent; `live_integration=PARTIAL`, `end_to_end=BLOCKED`; `x-plan->gitlab` PARTIAL, `platform->x-plan` PARTIAL owner `Owner/Operations` |
| GitLab / GitHub | GitLab read-only probes returncode 0; no GitHub probe | GitLab `live_integration=PARTIAL` read-only; GitHub `NOT_RUN`/`UNKNOWN`; CI→GitHub NOT_RUN owner `Owner/Operations` |
| CI | Workflow config present; final qualification coverage_ci checks | Hosted CI NOT_RUN/not wired; `local_integration=PARTIAL`, readiness `NOT_RUN` |
| Release / Platform / Multi-repo | Release candidate manifest/BOM/integration receipt source SHA `53e20de…`, candidate `87917eef…` | Local candidate assembled, 7/11 co-located, BOM database-matrix validation blocked, admission **NOT_GRANTED**; release build dependency pins PASS within cited candidate scope; not runtime/deployment |
| Console / Analytics | Release co-located pins `53e20de…` vs current HEAD `9e16934…` | Correctly marked **STALE/wrong-SHA** (`candidate_match=false`); original local readiness preserved; no live APIs queried |
| Git | Local read-only probe | `READY`, current SHA `9e16934…`; 9 link edges PASS scoped to local probe only |

No service or dependency link claims live end-to-end verification or release admission. PASS links are explicitly scoped in `reason` to (a) read-only local Git probe or (b) release candidate BOM/contract pin at the cited source SHA.

## 4. Executable link tests and fixtures

`tests/unit/test_service_topology.py` (12 tests) + `tests/fixtures/service_connectivity/` synthetic fixture repo (87 files, sanitized values, no private IDs/secrets) prove:

- Schema contract validity and deterministic/idempotent collection bytes; no absolute paths or secret patterns in service output.
- Required services and all required dependency edges present, unique and traceable; every link has executable local test/check ref (resolved to real `ServiceTopologyTests` methods) or explicit BLOCKED/NOT_RUN reason/owner.
- Evidence-derived runtime blockers, release BOM links, SQL/DB blocker, control-plane read-only evidence, Harness² verification evidence and local Git probe behavior.
- Missing evidence (and missing release files) stays UNKNOWN/NOT_RUN, never PASS; no source/release pin fabricated.
- Negative fixtures reject missing required dependency, missing service/dangling target, duplicate service id, duplicate dependency link, bad qualification/readiness/connectivity/performance/verification mismatch.
- CLI `collect`/`validate`/`list-services`, deterministic stdout/file parity, explicit `--output` only, read-only repository guardrails, exit codes, real-repository structural trace (no absolute paths).

The test classes referenced by `verification.ref` in generated records:

- `test_local_git_links_use_readonly_probe`
- `test_runtime_links_stay_blocked_and_reasons_present`
- `test_verification_links_trace_to_harness2_evidence`
- `test_control_plane_links_trace_to_live_readonly_evidence`
- `test_data_store_links_trace_to_sql_evidence_and_blocker`
- `test_release_links_trace_to_bom_and_integration`

Live E2E remains NOT_RUN/BLOCKED with owner/evidence reasons in the derived records; this wave did not run live runtime, API, database or deployment probes.

## 5. Console integration

`contracts/console-view-model.schema.json` adds required `services` (`$defs/services_block`) while preserving the four primary screens (`Overview`, `Code`, `Agents`, `Models`):

- `scripts/alphadev_console.py` `collect-local` runs the derived collector read-only at the deterministic reference timestamp and emits `services` with summary measurements, service rows, flattened dependency link rows, provenance, drilldown refs and notes. Missing service data yields explicit `NOT_RUN` (null counts, never zero). Invalid/degraded service data yields `INVALID`/`PARTIAL`.
- Each service/link row carries provenance (source IDs/paths, evidence refs, exact SHAs/`UNKNOWN`, freshness, `candidate_match`, content digests) and drill-down references; STALE/wrong-SHA rows preserve original statuses in notes but are flagged `STALE`/`WRONG_SHA`.
- Performance stays explicit null/UNKNOWN (measurement_status NOT_RUN); no synthetic latency/error/recovery numbers. No scoring/ranking keys added.
- `console/app.js` renders a **Service connectivity** section on Overview (existing Indigo light/dark tokens, compact tables, evidence drawer). It shows summary metric cards, services table (component/required, runtime readiness/health, qualification static/local/live/e2e, Git SHA/artifact, dependency counts, freshness/wrong-SHA), and a progressive-disclosure `Dependency links & executable verification` table with connectivity, verification ref/status, evidence ref, freshness and reason; each row opens the evidence drawer with service/link provenance, source/evidence refs, contracts, null performance fields, qualification statuses and dependency detail. No `innerHTML`/HTML injection; UI assets retain no external URLs or hardcoded demo values.
- Loopback `/api/view-model` serves the new block and `/api/source` allowlisted source drill-down still resolves registry/release files and rejects traversal.

## 6. Commands and verification

```bash
python3 -m unittest tests.unit.test_service_topology -v          # 12 tests OK
python3 -m unittest tests.unit.test_alphadev_console -v          # 21/22 OK; see blocker below
node --check console/app.js                                      # exit 0
python3 -m tools.service_topology collect --repo-root . \
  --observed-at 2026-12-24T15:00:00Z --output "$EV/service-connectivity.json"
python3 -m tools.service_topology validate --input "$EV/service-connectivity.json"
python3 scripts/alphadev_console.py collect-local --repo-root . \
  --as-of 2026-12-24T15:00:00Z --output "$EV/console-view-model.json"
```

Evidence files under `$EV` (`/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v7-a01-service-connectivity-evidence-20261224/`):

- `service-connectivity.json` — sanitized derived connectivity document (no absolute paths/secrets; `validation.status=PASS`), `service-connectivity.validation.json`, `service-catalog.json`.
- `console-view-model.json` — real local read-only view model with generated `services` block; `schema-validation.json` shows 0 service schema errors, 0 console schema errors, `validate_view_model=[]`.
- `loopback-check.json` — loopback server served `/api/view-model` (`services.state=PARTIAL`, 20 services/40 links, `X-Console-Source-Links: enabled`), static assets, allowlisted source files and 404 traversal rejection.
- `browser-dom-check.json` + `overview-service-connectivity.png` — headless Chrome DOM check confirms rendered Overview Service connectivity section/tables; desktop light screenshot saved. Dark theme tokens preserved in CSS (static checks); no dark screenshot was taken.
- `test-service-topology.txt`, `test-console-service.txt`, `test-alphadev-console-full.txt`, `node-check.txt`, `notes.md`.

## 7. Known gaps / blockers (honest)

- **Architecture module registration pending (orchestrator-owned):** new `tools/service_topology.py` is not mapped in `architecture/module-boundaries.json`/profile/baseline. `python3 -m tools.module_architecture check` reports FAIL with exactly 1 new `UNMAPPED_MODULE` (`tools.service_topology`); `tools.architecture_governance validate --profile tests/fixtures/architecture_governance/alphadev-profile.json` returns PARTIAL with unresolved `tools/service_topology.py` target/module. Consequently existing `test_collect_local_real_repository_validators_and_source_links` fails its `module_architecture_ratchet == PASS` assertion; all other 21 console tests pass. No policy/baseline file was edited per ownership; orchestrator must register the module and refresh baseline/canon overlay.
- Live runtime/E2E remains **BLOCKED/NOT_RUN**: Railway runtime CRASHED/0 Temporal pollers EX-02, Harness² live auth BLOCKED, live PostgreSQL/DSN blocked, X-Plan writes not authorized, hosted CI not run, no live GitHub probe. Evidence receipts for runtime/qualification/SQL/release are historical/wrong-SHA relative to current HEAD and are surfaced STALE, not current qualification credit.
- Release admission remains **NOT_GRANTED**; 7/11 components co-located; BOM validator database-matrix mismatch unresolved by owner/controller.
- Performance metrics (latency/error/recovery) are not measured; no synthetic values were introduced. Live API/DB/network probes were not performed.
- `contracts/service-connectivity.schema.json` canon registration and ownership overlay refresh are left to orchestrator/controller (canonical ownership files were not edited).
- Service connectivity document `sources`/link `reason` texts are deterministic and sanitized; external evidence paths remain logical `EVIDENCE_INDEX:<id>:<file>` references in the document and console `services` block (existing Console model may retain external evidence artifact paths in other existing fields by design).
