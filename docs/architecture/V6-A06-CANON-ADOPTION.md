# V6-A06 — Canon Ownership Resolution & AlphaDev Engineering Profile Adoption

- **Task:** V6-A06 Canon Ownership & Project Adoption (AlphaDev V6)
- **Worktree / branch:** isolated worktree `codex/v6-a06-canon-adoption-20261224`
- **Base HEAD:** `5e779c62327ca91f290ea2e43f6b77c1a6c14ee4`
- **Status:** `LOCAL_PASS` for overlay/registry tests, adopted profile validation, render-context metadata and read-only external dry-runs. **Not platform/CI/runtime qualification**; full `NOT_QUALIFIED` qualification state is unchanged.
- **Scope owned here:** new `governance/**`; files created by `tools.project_standard adopt`; `tools/canon_registry.py`; `tests/unit/test_canon_registry.py`; this report. No external worktree, shared canonical docs, backlog/gates/evidence index, Factory code, prompt registry, existing `AGENTS.md`, `architecture/module-boundaries.json`, `architecture/solid-policy.json`, `database/alphadev/**`, `.github/workflows/**`, `contracts/*.schema.json`, or existing scripts/tools were modified.

## 1. Ownership overlay (`alphadev.canon-ownership/1`)

Files:

| File | Purpose |
|---|---|
| `governance/canon-ownership.schema.json` | Versioned JSON Schema for the ownership overlay: entry paths, owner/consumer statuses, bound source SHA-256, evidence refs and optional rationale. |
| `governance/canon-ownership.json` | Curated overlay for all 84 discovered real records in this repository, generated from repository ownership maps and actual code consumers. |
| `governance/gap06-integration.json` | Machine-readable metadata-only GAP-06 integration artifact/commands for A05/A08; shared prompt registry and Factory code untouched. |
| `tools/canon_registry.py` | Optional overlay loading/validation/merge (`ownership_overlay` API, CLI auto-detect `governance/canon-ownership.json`, `--ownership-overlay`, `--no-ownership-overlay`, `--expected-overlay-sha256`), provenance/hash binding, stale/conflict/unknown-path validation and resolved metadata in receipts. |
| `tests/unit/test_canon_registry.py` | Added overlay merge, unresolved metadata, stale/hash/conflict/invalid overlay, CLI, real overlay, adoption idempotency and profile-validation tests. |

**Resolution basis (no invented owners):**

- Bounded-context owners come from `architecture/module-boundaries.json` (`owned_paths` / `owned_module_patterns`): `shared_contracts` owns `contracts/**`; `engineering_governance` owns `architecture/**`, tools such as `tools.canon_registry`, `tools.ci_governance`, `tools.module_architecture`, `tools.solid_governance`, `tools.data_boundaries`, `tools.database_governance`; `platform_composition` owns `AGENTS.md`, `.github/workflows/**`, `tools.project_standard`; `alpha_wiki_knowledge` owns `assets/**`, `.alpha-wiki/config.yaml`, `references/{overlays,presets}/**`; `agent_factory` owns `factory/harness/**`.
- PostgreSQL module schema/migration owners use exact declared role owners from `database/alphadev/ownership.json` (`alphadev_core`, `alphadev_governance`, `alphadev_factory`, `alphadev_context`, `alphadev_knowledge`, `alphadev_quality`, `alphadev_analytics`, `alphadev_integrations`). Shared roles/grants DDL is attributed to the database governance design context `engineering_governance` because no per-module role owns global grants.
- Consumers are actual code/config paths that read/produce the contract (for example `contracts/engineering-quality.schema.json` consumers: `tools/governance_data.py`, `scripts/alphadev_console.py`, `scripts/alphadev_analytics.py`, `scripts/operator_dashboard.py`, `tools/project_standard.py`; `contracts/engineering-profile.schema.json`: `tools/project_standard.py`, `factory/src/agent_factory/governance_context.py`, `tools/governance_qualification.py`; `contracts/canon-registry.schema.json`: `tools/canon_registry.py`, `tools/project_standard.py`, `tools/ci_governance.py`, qualification harnesses).
- No active API/event contracts exist beyond JSON schemas; there is no event-schema/event-consumer record to map, so event consumer mappings remain absent/`UNRESOLVED` by policy. Overlay schema supports explicit `UNKNOWN`/`UNRESOLVED` and tests enforce they are preserved.
- `architecture/{module-boundaries,solid-policy,dependency-baseline,profile}.json` were added to canon discovery as JSON-compatible policy records (`yaml_policy` policy bucket; no schema enum change) so their ownership is really resolved rather than invented.

**Resolution counts (real repository discovery with overlay):**

- Records: **84** (`yaml_policy` 45, `json_schema` 18, `sql_schema` 3, `migration` 8, `adr` 7, `agents_standard` 1, `coverage_policy` 2). Overlay entries: **84** (all discovered records covered).
- Owner: **77 EXPLICIT / 7 UNKNOWN** (`owner_unknown = 7`). The 7 unknown owners are exactly `docs/ADR-001`…`docs/ADR-007`; no owner metadata exists for them in the ADRs or ownership maps.
- Consumers: **50 EXPLICIT / 34 UNRESOLVED** (`consumers_unresolved = 34`): 24 legacy `assets/frontmatter/*.yaml` templates (no current code loader), 2 `.github/workflows/*.yml` (consumed by external GitHub Actions only), 1 reusable `ci/governance-gates.gitlab-ci.yml` template (not yet included by any project pipeline), and 7 ADRs.
- Owner distribution: `alpha_wiki_knowledge` 37, `shared_contracts` 17, `engineering_governance` 9, `platform_composition` 5, seven PostgreSQL module roles 7, `agent_factory` 1, `UNKNOWN` 7.

**Overlay merge/provenance semantics:**

- `discover_repository(..., ownership_overlay=path|mapping|"auto")` merges resolved owner/consumers; `ownership_overlay=None|False` preserves legacy source-only behavior exactly (existing tests still pass). CLI `discover`/`validate`/`verify` default to auto-detecting `governance/canon-ownership.json`; `--no-ownership-overlay` disables it.
- Every overlay entry binds `content_sha256` to the discovered source content. Each matched record receives a verifiable evidence reference `governance/canon-ownership.json@<sha256>`. Validation/verification receipts expose resolved `owner`, `consumers`, `consumers_status`, `ownership_source` and `ownership_overlay_ref` in `checks`; `summary.ownership_overlay` records schema/version/path/SHA-256/blob SHA/commit SHA, entry/applied/stale/conflict/unknown-path counts, and error/receipt codes.
- Fail-closed codes: `OWNERSHIP_OVERLAY_STALE`, `OWNERSHIP_OVERLAY_UNKNOWN_PATH`, `OWNERSHIP_OVERLAY_CONFLICT` (source-explicit metadata wins, conflict reported), `OWNERSHIP_OVERLAY_HASH_MISMATCH`, `OWNERSHIP_OVERLAY_HASH_INVALID`, `OWNERSHIP_OVERLAY_INVALID`, `OWNERSHIP_OVERLAY_SCHEMA_INVALID`, `OWNERSHIP_OVERLAY_DUPLICATE_PATH`, `OWNERSHIP_OVERLAY_MISSING`.
- Source-explicit metadata is never silently overwritten; unresolved entries remain `UNKNOWN`/`UNRESOLVED` and are counted in every discovery/validation receipt.

## 2. AlphaDev self-adoption (`project_standard`)

Ran the existing mechanism only (no validator edits):

1. Dry-run receipt (`adopt-dry-run-alpha-wiki.json`): `PLANNED`, planned 15 creates, 1 preserved `AGENTS.md` (SHA-256 recorded), 0 conflicts, 15 `UNKNOWN` paths.
2. Applied receipt (`adopt-write-alpha-wiki.json`): `APPLIED`, created **16** files — `alphadev.yaml`, `.alphadev/manifest.json`, `agents/roles.json`, `architecture/profile.json`, `architecture/boundaries.md`, `ci/gates.json`, `contracts/README.md`, `contracts/templates/openapi.yaml.template`, `contracts/templates/event.schema.json.template`, `database/README.md`, `database/domain-model.md`, `database/erd.md`, `database/migrations/README.md`, `database/schema.sql.template`, `quality/coverage-policy.json`, `quality/test-plan.json`. `AGENTS.md` preserved with original SHA-256; zero existing files overwritten.
3. `python3 -m tools.project_standard validate --target .` → **PASS**, findings `[]`; profile `utility`, mode `existing-project-incremental`, manifest 15 generated + 1 preserved (`MATCH`), 15 canon bindings, 6 gates, 9 roles.
4. `python3 -m tools.project_standard render-context --target .` → `alphadev.project-context/1`, `profile_ref` `alphadev.yaml` SHA-256 `89f65b…`, `manifest_ref` `.alphadev/manifest.json` SHA-256 `40e303…`, `architecture_ref` `architecture/profile.json` (`utility`) SHA-256 `29b501…`, coverage policy SHA-256 `eea3ab…`, 15 canon refs with file SHA-256, 6 gates, 9 roles.
5. Re-run `adopt --write` is idempotent (`UNCHANGED`, `created: []`, byte-identical files); dry-run after adoption plans no creates/conflicts. Generated draft API/event/database skeletons are explicitly draft templates, not active contracts.
6. Preserved existing owned files verified by clean `git diff`: `AGENTS.md`, `architecture/module-boundaries.json`, `architecture/solid-policy.json`, `database/alphadev/**`, `.github/workflows/**`, existing contracts/scripts/tools.

**Adoption limitations:** profile `utility` has `database.applicable=false` (existing `database/alphadev/**` design is preserved and independently validated by `tools.data_boundaries`/`tools.database_governance`, not converted into an applicable profile gate; changing database profile/dir needs controller/owner decision). Existing `AGENTS.md` is the Alpha-Wiki/AlphaDev contract and the generated `AGENTS.md` variant was intentionally not applied. New `governance/**` path is not yet registered in `architecture/module-boundaries.json` (shared file not edited here).

## 3. GAP-06 prompt/context linkage (metadata only)

`references/prompts/registry.json` and `factory/src/agent_factory/**` were **not modified** (other agents own them). New `governance/gap06-integration.json` (`alphadev.gap06-integration/1`, status `LOCAL_METADATA_READY`) provides machine-readable profile/manifest/architecture/coverage/overlay refs + SHA-256 and commands for A05/A08. Existing `factory/src/agent_factory/governance_context.py` already reads `alphadev.yaml` at a pinned SHA; `tools.project_standard render-context` resolves canonical profile refs/hashes. GAP-06 remains pending shared prompt-registry/Factory integration by their owners; no runtime/CI integration is claimed.

## 4. External read-only dry-runs (X2B / 4Prime)

Only `tools.project_standard.adopt` dry-run (`write=False`) was executed; no external file, branch, index or remote was modified (`git status` head/dirty counts identical before/after; `.alphadev` absent). No network used.

| Target | Observed state | Dry-run result / blockers |
|---|---|---|
| X2B `x2b-project` (`/Users/…/GitLab/4prime`) | HEAD `ce25f36d…`, dirty (11 status lines), live/main remote `UNKNOWN`, prior verified live main `ecc47160`; profile probe `utility` | `PLANNED`: 15 planned creates, 1 preserved `AGENTS.md`, 0 conflicts, 37 unknown paths. Not applied; dirty/provisional baseline, no remote fetch, owner decision/review pending, existing X2B security/financial jobs remain authoritative. |
| 4Prime `4prime-app` (local staging clone) | HEAD `4001e1b6…` clean, behind verified main `65a5fb24`; profile probe `frontend` | `PLANNED`: 16 planned creates, 0 preserved, 0 conflicts, 3 unknown paths. Not applied; owner approval absent, checkout behind verified baseline, no network verification. |
| 4Prime `4prime-design-system` (local staging clone) | HEAD `5be006b4…`; dirty with pre-existing deleted `dist/4prime.css`, `dist/4prime.min.css`, `dist/tokens.json`; profile probe `frontend` | `PLANNED`: 16 planned creates, 0 preserved, 0 conflicts, 4 unknown paths. Not applied; dirty worktree/owner approval absent. |
| 4Prime `4prime-site` | No local checkout found; prior verified main `6fa923cd…` recorded in `docs/operations/ACTIVE_PROJECTS.md` | **`NOT_RUN` / local_checkout_not_found**: no network fetch performed, so no plan fabricated. |

## 5. Validation, tests and evidence

Evidence directory: `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v6-a06-canon-adoption-evidence-20261224/` (sanitized JSON receipts, no secrets/paths where avoidable).

- `python3 -m unittest tests.unit.test_canon_registry -q` (system Python 3.15.2, no PyYAML): **34 tests OK (1 skipped: optional PyYAML parser test)**.
- Prepared runtime Python (3.14.4 + PyYAML 6.0.3) same module: **34 tests OK (0 skipped)**.
- Real validation with PyYAML runtime: `python3 -m tools.canon_registry validate --repo . --observed-at 2026-12-24T00:00:00Z` → **PASS**, 84 records, 0 violations; overlay applied 84, stale 0, conflicts 0, unknown_paths 0, `owner_resolved=77`, `owner_unknown=7`, `consumers_resolved=50`, `consumers_unresolved=34`.
- Real validation with system Python (no PyYAML): **BLOCKED** (exit 2), 40 `DEPENDENCY_MISSING` errors for non-JSON YAML policies; JSON/JSON-subset and overlay validation still work. This is the documented optional dependency behavior, not PASS.
- Negative controls verified in unit tests and CLI: breaking OpenAPI diff rejected (`FAIL`, exit 1, `API_PATH_REMOVED` et al.), breaking event-schema diff rejected, invalid real/JSON YAML duplicate keys rejected, stale source/reference rejected, stale/tampered overlay evidence rejected (`STALE_REFERENCE`), overlay hash mismatch/invalid expected digest rejected, overlay stale/conflict/unknown-path rejected, malformed overlay rejected as `OWNERSHIP_OVERLAY_INVALID`.
- `python3 -m unittest tests.unit.test_project_standard -q`: **23 tests OK**.
- `python3 -m tools.project_standard validate --target .` **PASS**; `render-context` returns `alphadev.project-context/1` with canonical refs/hashes.
- Adoption idempotency/profile validation covered by new tests.

**Known blockers / integration notes (honest gaps):**

1. Existing AD-08 qualification harness expects the pre-adoption repository state (`alphadev.yaml`/manifest absent). After this commit, those old assertions in `tests/unit/test_governance_qualification.py` are stale and must be updated by their owner/controller; this task did not edit that file or `tools/governance_qualification.py`. Local canon/profile checks themselves pass.
2. Overlay resolves only documented logical/context/module-role ownership; no individual human/team owners exist in repository metadata. 7 ADR owners and 34 consumer mappings remain explicitly `UNKNOWN`/`UNRESOLVED`.
3. No live CI/GitLab/GitHub/Railway/Temporal/X-Plan/Stage/DB actions were performed. Existing architecture baseline debt (6 violations) remains unchanged and `solid_compliance_percentage` remains `null`.
4. External adoption (X2B/4Prime) is dry-run only and `NOT_RUN` for `4prime-site`; no external repository, MR, pipeline or credential was touched.
5. A05/A08 must consume the new metadata (`alphadev.yaml`, manifest, `render-context`, overlay, `governance/gap06-integration.json`) in their own code/registry updates; GAP-06 is not claimed fully closed in shared prompt linkage.
