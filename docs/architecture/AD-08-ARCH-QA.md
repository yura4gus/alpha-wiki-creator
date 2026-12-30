# AD-08-ARCH-QA — Independent Modular Architecture Qualification (V5)

- **Task:** AD-08-ARCH-QA V5 (independent QA; no implementation edits)
- **Branch:** `codex/v5-ad-08-arch-qa-20261224`
- **Base commit:** `d15bc5b0407399d4ebbd8f1eb9821b9f9b983952` (`dbbcb71822effe3149379c2e00f9b9238343a04a` preserved in history)
- **Status:** harness `IMPLEMENTED_LOCAL_PASS` (16/16 targeted tests); independent qualification verdict **`NOT_QUALIFIED`** / **`LOCAL_GOVERNANCE_COMPONENT_PARTIAL / ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED`** (local controls pass; `test_module_architecture` baseline test fails only on the intentionally unmapped new harness tool until orchestrator policy registration)
- **Scope:** independent read-only qualification of integrated V4/V5 governance tools on top of the preserved foundation. This document is a qualification report, **not** architecture compliance, a SOLID score, platform acceptance or production readiness. The exact evaluated commit SHA and observed UTC timestamp are bound in the evidence receipt `source_sha` / `observed_at`; no external network, credentials, X-Plan/Stage/DB/remote writes were used.

## 1. Executive verdict (fail-closed)

| Field | Result |
|---|---|
| `verdict` | **`NOT_QUALIFIED`** |
| `qualification_state` | **`ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED`** |
| `verdict_detail` | **`LOCAL_GOVERNANCE_COMPONENT_PARTIAL / ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED`** (clean tree, baseline tests + replay run; local controls pass, `test_module_architecture` fails only on new unmapped harness module; becomes PASS after orchestrator registers it) |
| Architecture compliance claimed | **false** |
| Platform qualification claimed | **false** |
| Runtime operational claimed | **false** |
| SOLID compliance percentage | **null** (not fabricated) |
| Architecture qualification achieved | **false** |
| Platform qualification achieved | **false** |

**Why not qualified:** existing architecture debt is real (6 baseline dependency findings; real AlphaDev architecture validator still FAILs with 5 violations), a hidden dynamic coupling remains outside the static graph, the live runtime is BLOCKED (EX-02), live project architecture/runtime acceptance is not established, real full-project coverage is NOT_RUN, no real assembled platform release candidate/BOM exists, SOLID adapter-contract and compaction-staleness gates are not integrated, and QUAL-13 independent acceptance is NOT_RUN. No PASS-like claim is accepted from pipelines, docs, folder names, repository count or test counts.

**What did pass locally:** the V4/V5 governance validators and the new qualification harness work locally with deterministic, schema-valid receipts and **23/23 independent negative controls rejected**; the new targeted test module passes **16/16**. Before adding this task's new tool, all 8 applicable existing governance test modules passed on base `d15bc5b` (146 tests, 1 skipped due optional PyYAML under system Python 3.15.2; 25 passed of 26 in canon registry). On the task commit, **7/8 modules pass** and `test_module_architecture` fails **one** test (`test_checked_in_baseline_matches_current_policy_and_prevents_new_debt`) solely because the new harness module `tools/architecture_qualification` is intentionally unmapped in `architecture/module-boundaries.json` until the orchestrator integrates it; no existing test file was changed and the failure clears when policy registration is integrated. The disposable PostgreSQL replay passes (21 checks, 12 cross-module write/base-read attempts denied, cluster cleaned up). Real canon discovery is idempotent (70 records; owner/consumers explicit UNKNOWN/UNRESOLVED). Draft/RC fixture BOM validation and synthetic coverage fixture parsing behave as specified. This local component scope is reported separately and never converted into architecture/platform qualification.

## 2. Preservation and historical baseline reconciliation

- Required history is present and ancestors of HEAD: `dbbcb71`, `109e579`, `cbd1a9e`, `e824f52`, `de1aba7`, `7db4db2`, `3680b0c`, `cf07d04`, `21befc7`, `156878d`, `d15bc5b`, `36bf4bb` (12/12 verified by git object + `merge-base --is-ancestor`).
- Existing tests at base `dbbcb71`: **71 test files**, all still present at HEAD with **0 missing, 0 changed** blob hashes. Foundation test modules present.
- Re-run applicable existing unit tests (clean exact SHA bound in receipt; system Python 3.15.2):
  - Clean base before adding unmapped harness tool: all 8 modules **PASS** — `test_module_architecture` 17, `test_architecture_governance` 18, `test_database_governance` 15, `test_canon_registry` 26 (skipped=1; PyYAML optional under 3.15.2), `test_coverage_governance` 25, `test_data_boundaries` 11, `test_governance_data` 11, `test_release_bom` 23 = **146 tests, 145 passed + 1 skipped, 0 failed** (saved pre-task evidence outputs).
  - Final post-commit clean run (harness receipt): `test_module_architecture` **17 tests, 1 failure** (`test_checked_in_baseline_matches_current_policy_and_prevents_new_debt`, expected `UNMAPPED_MODULE` for new harness tool pending orchestrator registration); the other 7 modules PASS with identical counts/skip = **146 tests, 144 passed + 1 skipped + 1 failed**. Failure is reported, not hidden or waived; existing test files remain byte-identical.
- **Historical “49-test baseline” reconciliation:** verified in `docs/audit-verified-inventory.md` as **“49 test files”** (2026-04-30 audit; “Verified test files: 49”), not 49 runnable tests. Commit `1e2e18dceb21939977bb65792cb67ae12ac0a72b` has exactly 49 test files; base `dbbcb71` has 71; HEAD before this task had 79 (+1 new qualification test = 80). **No runnable 49-test baseline exists or was invented (explicit `runnable_49_test_suite_found=false`).** Separate “49/49 tests PASS” entries in `docs/operations/CODE_INTELLIGENCE.md` / `EVIDENCE_INDEX.json` refer to SpannerCG V3 A2 fixture tests, not this baseline.

## 3. Architecture reality (not folder names)

### 3.1 Measured module graph and ratchet

Before snapshot (`architecture/dependency-baseline.json#inventory_snapshot`): 89 modules, 164 module edges, 6 violations, 1 module cycle, 1 context cycle. Measured after adding this task's tool: **90 modules, 164 edges, 7 violations** (the 6 baseline findings remain visible + new `module|tools.architecture_qualification|UNMAPPED_MODULE` pending orchestrator policy registration), cycles unchanged 1/1.

Baseline debt verified present (6/6 expected keys):
1. module cycle `tools.document_maintenance ↔ tools.document_worker`
2. context cycle `alpha_wiki_knowledge ↔ engineering_governance`
3–6. forbidden cross-context edges: `tools._agentops → tools.wiki_engine`, `tools.document_maintenance → tools._models`, `tools.document_maintenance → tools.lint`, `tools.document_maintenance → tools.wiki_engine`.

- Real ratchet check with the existing baseline: **FAIL** on this branch solely because the new harness module `tools.architecture_qualification` is not registered in `architecture/module-boundaries.json` (independent QA does not edit policy; orchestrator integration follow-up `INTEGRATION-01`). Baseline debt itself is unchanged.
- Synthetic clean-baseline ratchet controls reject new forbidden dependency, module cycle and unmapped module fixtures (`FAIL`, exit 1) — 3/3 rejected.
- **Hidden coupling:** `factory/src/agent_factory/xplan.py:323` `_planner` loads `tools/xplan_dry_run.py` by file path via `importlib.util.spec_from_file_location`; the static module graph has **no** `agent_factory.xplan → tools.xplan_dry_run` edge. Recorded as explicit high risk `RISK-ARCH-02` / blocker `ARCH-DEBT-02`; not ignored.
- No SOLID compliance percentage is claimed (`module_architecture` claims `solid_compliance_percentage=null`).

### 3.2 Architecture governance validator

- Isolated temp-git fixture controls: valid hexagonal **PASS**; approved scoped exception **PASS** (1 exception applied); forbidden import **FAIL** `FORBIDDEN_DEPENDENCY`; circular dependency **FAIL** `CIRCULAR_DEPENDENCY`; infrastructure leak **FAIL** `DOMAIN_IO_LEAK`/`DOMAIN_LAYER_LEAK`; expired and out-of-scope exceptions **FAIL** (do not suppress); invalid profile **REJECT** (exit 2 `ProfileError`).
- Real AlphaDev repository with `tests/fixtures/architecture_governance/alphadev-profile.json`: **FAIL, 5 violations** on clean SHA — 2 `CIRCULAR_DEPENDENCY` (`factory/src/agent_factory/harness/__init__.py ↔ coordinator.py`; `tools/document_maintenance.py ↔ tools/document_worker.py`) and 3 `FORBIDDEN_DEPENDENCY` (`tools/release_smoke.py` application imports composition `scripts.*`). Not architecture compliance.
- External projects (prior evidence only; not re-probed independently; no network): X2B native repo architecture check evidence **PASS** (`ARCHITECTURE_BOUNDARIES=PASS`, `APPLICATION_LAYERS=PASS`, existing debt=0) but the generic AlphaDev probe on the dirty shared checkout is **PARTIAL** (2559 findings: 721 `UNMAPPED_MODULE`, 1837 `UNMAPPED_TARGET`, 1 `SOURCE_WORKTREE_DIRTY`) — evidence-only, not an architecture PASS. 4Prime generic probe is **FAIL diagnostic** (551 findings: 376 `FORBIDDEN_DEPENDENCY`, 174 `FORBIDDEN_BOUNDARY`, 1 dirty) under an **assumed** frontend layering profile, **not approved canon**; no canonical 4Prime FAIL/PASS is claimed.
- SOLID V5 adapter contract tooling is **not integrated** at base `d15bc5b`; adapter-contract tests are `NOT_RUN`/follow-up, not faked.

## 4. Database ownership, contracts, coverage and release BOM

### 4.1 Database ownership

- Static validation **PASS**: 12/12 checks, 0 violations; 8 module schemas/roles, 8 module migration files + 2 role files + 1 grant file; 37 tables, 15 views. Ownership schema/ERD/docs consistent and least-privilege grants enforced statically.
- X-Plan task authority: `task_authority.system=X-PLAN`, `writable_tables=[]`, `sql.xplan_task_authority=PASS` — **no writable X-Plan task tables**; `core.external_task_refs` stores external references only.
- Disposable PostgreSQL replay (isolated short-path temp cluster, auto-cleaned): **PASS**, 21/21 checks; **12 cross-module write/base-read attempts denied** with permission errors; idempotent upserts deferred constraint and read-model consistency checks PASS; cleanup removed=true, no existing server used, no TCP listener. Temp cluster directory removed; no leftover `advpg-*`.
- Negative controls: unauthorized cross-module grant → FAIL `CROSS_MODULE_WRITE_GRANT`; missing `context/migrations/0001_init.sql` → FAIL `MISSING_MIGRATION_FILE`; writable X-Plan task state column → FAIL `XPLAN_WRITABLE_STATE_COLUMNS`.

### 4.2 Contract/canon registry

- Real repo discovery executed twice with byte-identical output (idempotent), **70 records**, owner/consumer metadata explicitly **UNKNOWN/UNRESOLVED** for all discovered contracts (gaps reported, not fabricated). Prior external X2B discovery used a **dirty local checkout** with untracked files (ce25f36d…) and was **not re-run**; limitation recorded.
- Negative controls: invalid OpenAPI (semantic-invalid fixture discovered/validated) → FAIL `OPENAPI_*`; invalid JSON-compatible YAML duplicate keys → FAIL `YAML_DUPLICATE_KEY` (optional real-YAML invalid rejected with `YAML_INVALID` via `/usr/bin/python3` PyYAML 6.0.3); breaking OpenAPI diff → FAIL `API_PATH_REMOVED` + others; stale content reference → verify FAIL `SOURCE_CONTENT_CHANGED` + `STALE_REFERENCE`.
- Real YAML syntax validation via PyYAML is optional (system `python3` 3.15.2 lacks `yaml`); the JSON-compatible YAML control runs with stdlib everywhere.

### 4.3 Coverage governance

- Fixture parsing: coverage.py JSON (80.0%, 12/15), Cobertura XML (83.33%, 5/6), LCOV (75.0%, 6/8) parsed with weighted values; all explicitly labelled `TEST-FIXTURE-NOT-REAL-COVERAGE`, not project coverage.
- Test-counts-only fixture **rejected as coverage**: status `UNKNOWN`, `percentage=null`, `numerator=null`, `denominator=null` (not converted to PASS/zero).
- Real project coverage: **NOT_RUN** — no real native full-project coverage report exists on the current exact SHA (0 tracked real coverage artifacts); cannot be inferred from tests or fixtures. Blocker `COVERAGE-01`.

### 4.4 Release BOM

- Draft fixture BOM → **PASS `DRAFT_VALID`**, `acceptance_status=NOT_RUN` (contract validation only).
- Release-candidate fixture BOM → **PASS `RELEASE_CANDIDATE_VALID`**, 11/11 synthetic artifact digests PASS — **fixture only**.
- Invalid fixture BOM → **FAIL `REJECTED`** with `INVALID_GIT_SHA`, `UNPINNED_DEPENDENCY`.
- Real assembled platform release BOM/artifacts/integration receipt: **none found** → `real_platform_candidate` **NOT_RUN**; platform qualification **NOT_RUN** (blocker `RELEASE-01`).

## 5. Independent negative controls (23/23 rejected)

| Control area | Fixtures / temp cases | Gate result |
|---|---|---|
| Architecture governance (6) | forbidden dependency, circular dependency, infrastructure leak, expired exception, out-of-scope exception, invalid profile | FAIL/REJECT with expected codes |
| Module architecture (3) | forbidden dependency, module cycle, unmapped module (clean baseline ratchet) | FAIL with expected new key |
| Database boundaries (3) | unauthorized cross-module grant, missing migration, writable X-Plan task state | FAIL with expected codes |
| Canon registry (4) | invalid OpenAPI, invalid YAML duplicate, breaking OpenAPI diff, stale reference | FAIL with expected codes |
| Coverage (1) | test-counts-only report | UNKNOWN / null percentages (not accepted) |
| Release BOM (1) | invalid BOM SHA + unpinned dependency | FAIL REJECTED |
| Evidence verifier (5) | missing file, stale timestamp, wrong SHA, pipeline-only platform PASS claim, docs/folder/repo-count architecture PASS claim | REJECTED with expected codes |
| Evidence verifier positive control | valid fresh exact-SHA independent component manifest | ACCEPTED |

Additional tests verify tampered evidence digest rejected, malformed/missing manifest input errors (exit 2), wrong explicit `--source-sha` rejected (exit 2), non-Git root rejected, no repo writes outside explicit `--out`/temp, deterministic identical receipts across repeated runs, and no secret canary leakage.

## 6. Blockers and remaining critical path

| Blocker | Status | Required action |
|---|---|---|
| `ARCH-DEBT-01` existing 6 baseline findings / real validator FAIL | FAIL | Architecture Lead reduces debt via approved refactor; keep ratchet visible; never treat ratchet PASS as compliance |
| `ARCH-DEBT-02` hidden dynamic loader `agent_factory.xplan._planner → tools/xplan_dry_run.py` | FAIL | Replace file-path load with explicit port/contract before extraction |
| `EX-02-RUNTIME` Railway/Temporal/Factory/Harness blocked | BLOCKED | Owner restores runtime (activate plan, redeploy, pollers > 0, `/api/agents` 200); then rerun runtime qualification |
| `LIVE-PROJECTS-01` live projects / ITSPlan auth / 4Prime missing project; external probes partial/diagnostic | BLOCKED | Owner provisions scoped read access, resolves X2B-69/MR !449, creates 4Prime project/issues; approve profiles; rerun probes |
| `COVERAGE-01` real full-project coverage absent | NOT_RUN | AD-06/CI runs native full coverage with exact SHA and ingests receipts; no inferred/fabricated coverage |
| `RELEASE-01` no real assembled platform candidate/BOM | NOT_RUN | AD-03/AD-08 assemble real exact-SHA BOM/artifacts after component qualification and independent acceptance |
| `ACCEPTANCE-01` QUAL-13 / M5 not run | NOT_RUN | Complete real-project acceptance, longitudinal evidence, independent review and exact-SHA acceptance |
| `SOLID-01` adapter contract tool not integrated | NOT_RUN | Integrate approved adapter contract tests; qualitative SOLID review separate |
| `CONTEXT-01` compaction staleness enforcement not integrated | NOT_RUN | AD-04/AD-05 integrate contract freshness across checkpoints/compaction |
| `INTEGRATION-01` new harness module unmapped in module policy | NOT_RUN | Orchestrator registers `tools.architecture_qualification` in `engineering_governance` policy and refreshes shared indexes/docs |

Key risks: baseline debt misread as compliance; hidden dynamic coupling breaking extraction; external probes misused as canon; runtime unverified; synthetic coverage/fixture RC misread as real; owner/consumer metadata and dirty X2B discovery; unmapped harness module; missing SOLID/compaction gates.

## 7. Owned files and evidence

Owned new files only (no existing implementation/docs/fixtures/validators edited):
- `contracts/independent-qualification.schema.json` — versioned fail-closed contract (qualification receipt, evidence manifest, evidence verification receipt)
- `tools/architecture_qualification.py` — read-only independent harness/CLI (`qualify`, `verify-evidence`)
- `tests/unit/test_architecture_qualification.py` — 16 targeted tests
- `tests/fixtures/architecture_qualification/**` — synthetic evidence/claim/BOM fixtures + README
- `docs/architecture/AD-08-ARCH-QA.md` — this report

External sanitized evidence directory (`$OPENCODE_TEMP/v5-ad-08-arch-qa-evidence-20261224/`):
- `qualification-receipt.json` — full deterministic receipt (`source_sha`, `observed_at`, commands, checks, negative controls, blockers, risks, evidence refs)
- `qualification-summary.txt` — human-readable receipt rendering
- `baseline-tests/unit-*.txt` — applicable existing test outputs
- `evidence-verifications/*.json` — positive and negative manifest verification receipts
- `unit-test-architecture_qualification.txt` — final targeted harness test run output

No hosted CI/Stage/production or external provider was queried; no remote repos/branches/commits were created; no network or secrets were used.
