# AD-02-STD — Unified Engineering Standard & Project Bootstrap (V4)

- **Task:** AlphaDev V4 `AD-02-STD` (Standards Engineer).
- **Status:** `IMPLEMENTED_LOCAL_PASS` (targeted stdlib tests + read-only current-repo probe; not applied to any real project).
- **Branch / base:** `codex/v5-ad-02-std-20261224` on base `d15bc5b`.
- **Contract:** `contracts/engineering-profile.schema.json` (`alphadev.engineering-profile/1`).
- **Tool / CLI:** `tools/project_standard.py` (`python3 -m tools.project_standard`).
- **Owned files:** this document, the schema, the tool, `tests/unit/test_project_standard.py`, `tests/fixtures/project_standard/**`.
  Existing files (`AGENTS.md`, `docs/roadmap-execution.md`, backlog/gates/evidence index, `scripts/bootstrap.py`,
  shared `references/prompts/registry.json`, CLI templates) were **not modified**.

## 1. Purpose and contract

AD-02-STD implements one minimal, versioned project standard and an idempotent bootstrap/adoption path.
The candidate manifest is **`alphadev.yaml`** with schema `alphadev.engineering-profile/1`. It is emitted as
deterministic JSON-compatible YAML (valid YAML 1.2, parseable with stdlib tools such as
`tools.canon_registry`/`tools.release_bom` without requiring PyYAML); the parser also accepts the safe
block-style YAML subset used by hand-edited profiles.

Machine-readable profile sections (schema-enforced):

| Section | Contract |
|---|---|
| `standard` | Standard ID `AD-02-STD`, version, SemVer. |
| `bootstrap` | Explicit `new-project` vs `existing-project-incremental` policies; `overwrite_existing: false`, `delete_existing: false`, `preserve_existing_files: true`, `require_explicit_write: true`, `unknown_paths: report`, managed manifest `.alphadev/manifest.json`. |
| `project` | Stable `id`/`repository_id`, name, description, engineering `profile` (`backend-hexagonal`, `frontend`, `documentation`, `utility`, `public-web`). |
| `authority` | Git authoritative for code/contracts/profile/SQL; **X-Plan / ITSPlan only task authority** (`duplicate_task_manager: false`); source rules; canon revision policy. |
| `architecture` | `architecture/profile.json` reference, architecture profile (`backend-hexagonal`, `frontend`, `documentation`, `utility`), boundaries doc, overlay mapping against `references/overlays/*`, rules. |
| `canon_bindings` | Stable IDs, relative `path`, `version`, `required`, `kind` (agents, architecture, contracts, DB design/migrations, coverage, tests, CI gates, roles). |
| `contracts` | Git authority, `alphadev.canon-registry/1`; API/event format, status `draft|active`, nullable active paths, draft templates, breaking-change/naming rules. |
| `database` | Applicability, engine, `generic-postgres|financial-postgres|none`, migrations dir, design refs, migration rules (pattern, zero-pad, contiguous/order/unique, transaction wrapper, destructive approvals), rules, validator command. |
| `quality` | Default thresholds line **80**, branch **75**, changed-line **90**, regression `false`; stricter critical thresholds (90/85/95); quality/coverage receipt schemas; coverage policy ref; legacy adoption mode. |
| `testing` | Required test/verification commands, test plan ref, rules (temp dirs, no network/secrets, exact evidence). |
| `coverage` | `alphadev.coverage-receipt/1`, policy ref, native report formats, required metrics, changed-lines source, exact SHA, missing data `UNKNOWN`, report/validation commands. |
| `security` | No secrets in repository, secret scan required, no network in tests, provider-call policy, rules. |
| `ci` | GitLab-first flow `validate -> test -> build -> verify -> deploy-manual-protected -> receipt`; gate config `ci/gates.json`; six governance gate commands; one build per exact SHA; manual/protected deploy only; no duplicate deploy routes. |
| `acceptance` | X-Plan task authority; lifecycle/verification vocabularies; engineering quality receipt schema; exact-SHA evidence rules (`UNKNOWN` is not zero, surfaces separate). |
| `roles` | Exactly nine role mappings with stable IDs, responsibility, required flag, mandatory profiles and `agents/roles.json#<id>` refs. |

Generated defaults vs incremental adoption are separate blocks in `bootstrap` and `quality.legacy_adoption`:
new projects use profile defaults immediately (`legacy_adoption.applicable: false`); existing projects use
incremental adoption (`applicable/allow_existing_debt/baseline_required: true`, new/changed lines still gated
at 90%). Existing files and manifests are never overwritten or deleted.

## 2. Profiles, architecture compatibility and overlay mapping

Engineering profile → architecture-governance profile → primary overlay concepts:

| Engineering profile | Architecture profile | Overlay mapping (`architecture.overlay_mapping` / `architecture/boundaries.md`) |
|---|---|---|
| `backend-hexagonal` | `backend-hexagonal` | `references/overlays/hexagonal.yaml` dirs `core/{entities,value-objects,aggregates,domain-events}`, `ports/{inbound,outbound}`, `adapters/{inbound,outbound}`, `application`, `composition`, plus `domain/**`, `src/**` compatibility; optional `clean.yaml` / `ddd.yaml` refinements. |
| `frontend` | `frontend` | `references/overlays/hexagonal.yaml` concepts mapped under `src/` (`src/domain`, `src/application|features`, `src/ports`, `src/adapters|data|lib`, `src/app|main.*|index.*`). |
| `public-web` | `frontend` | Same as `frontend`, plus mandatory **Growth/SEO** role, SEO mandate section and `seo-check` required command. |
| `documentation` | `documentation` | No forced code overlay; `docs/**` application, `scripts/**` composition; optional layered/hexagonal concepts only if tooling grows. |
| `utility` | `utility` | `tools/**` application, `factory/**` adapters, `scripts/**` composition; conceptual `clean.yaml`/`hexagonal.yaml` refs. |

Generated `architecture/profile.json` is validated with `tools.architecture_governance.validate_profile`
(`record_type: profile`, `alphadev.engineering-architecture/1`, blocking enforcement, forbidden cycles,
domain isolation, explicit forbidden boundaries for hexagonal profiles). Dashed layer paths are accepted by
the existing governance validator without adding a new layout.

## 3. Roles

`tests`/generated `agents/roles.json` and `alphadev.yaml roles` map exactly nine roles:

Product, Engineering, Database, Architecture, DevOps, Security, QA, AI/Knowledge, Growth/SEO.

Eight roles are required for every profile. `growth-seo` is optional for non-public profiles
(`mandatory_for_profiles: ["public-web"]`) and **mandatory (`required: true`)** for `public-web`; validation
enforces both the profile entry and `agents/roles.json` (`PUBLIC_WEB_SEO_ROLE_REQUIRED`).

## 4. Generated artifacts (fresh `init`)

`tools.project_standard.init_project` writes only into a fresh directory (or an existing one containing only
`.git`), deterministic content, mode `new-project`:

| Artifact | Purpose |
|---|---|
| `alphadev.yaml` | Machine profile (`alphadev.engineering-profile/1`, JSON-compatible YAML). |
| `AGENTS.md` | Baseline contract: authority/source rules, modular architecture & SOLID canon, database, contracts, quality/coverage, security, CI gates, roles, acceptance/evidence, adoption rules (SEO mandate for public-web). |
| `architecture/profile.json` | Compatible architecture governance profile. |
| `architecture/boundaries.md` | Layer map, allowed directions, forbidden boundaries, overlay mapping, validation commands. |
| `contracts/README.md`, `contracts/templates/openapi.yaml.template`, `contracts/templates/event.schema.json.template` | Draft-only contract guide/templates marked `DRAFT`/`TODO`; no fake active `contracts/openapi.yaml` is generated (`status: draft`, active paths `null`). |
| `database/README.md`, `database/domain-model.md`, `database/erd.md`, `database/schema.sql.template`, `database/migrations/README.md` | Draft domain/ERD/SQL design skeleton references and migration policy; no fake schema/migrations. |
| `quality/coverage-policy.json`, `quality/test-plan.json` | Coverage policy compatible with `coverage_governance` (80/75/90 thresholds) and required commands/test rules. |
| `ci/gates.json` | CI governance gate config (Validate→Test→Build→Verify→manual protected Deploy→Receipt), integration commands only. |
| `agents/roles.json` | Nine role profiles. |
| `.alphadev/manifest.json` | `alphadev.project-standard-manifest/1` with SHA-256 of all generated files and managed/preserved status. |

`adopt` (existing projects) scans existing manifests first and by default emits
`alphadev.project-standard-adoption-plan/1` without writes. With explicit `--write`, it creates only missing
managed artifacts, never overwrites/deletes existing files, preserves dirty/tracked/untracked work and reports
`delta.planned_creates`, `preserved_existing`, `conflicts` and `unknown_paths` (preserved existing managed paths
and detected existing manifests with conformance `UNKNOWN`). Repeated `init`/`adopt` compares the manifest and
file hashes and returns `UNCHANGED` with no writes or duplicates; drift is reported/conflicted, never silently
overwritten.

## 5. Validation, render-context and integration plan

- `validate --target DIR` validates `alphadev.yaml` against the schema constraints and cross-checks:
  required canon paths/hashes, `architecture/profile.json` (compatibility + profile/project/repository match),
  contract draft/active path rules and DRAFT/TODO markers, database design refs/migrations dir, coverage
  policy (`coverage_governance.normalize_policy` when available + threshold equality), test plan equality,
  CI gate config equality/commands/conditions, roles profile equality, and manifest hash status. It emits
  `alphadev.project-standard-validation/1` with exact Git HEAD SHA (or `UNKNOWN`), no absolute paths and no
  file contents/secrets.
- `render-context --target DIR` first requires a valid profile and emits `alphadev.project-context/1`
  containing only: profile ref/SHA-256, manifest ref/SHA-256, architecture ref/SHA-256, canon refs/SHA-256,
  required gates/commands, nine roles, quality/acceptance refs and repository Git state. It includes no
  repository dump, file bodies, descriptions or secrets and fails closed on validation failure/secret-like
  output.
- Integration plan gates reference all existing validators exactly:
  - `python3 -m tools.architecture_governance validate --repo . --profile architecture/profile.json --format json`
  - `python3 -m tools.canon_registry validate --repo .`
  - `python3 -m tools.database_governance validate --profile <generic-postgres|financial-postgres> --migrations-dir database/migrations --repo .` (applicable only when DB profile is enabled)
  - `python3 -m tools.coverage_governance --project-id <id> --repository-id <repo> --source-sha "$ALPHADEV_SOURCE_SHA" --policy quality/coverage-policy.json --repo-root . --report coverage.json`
  - `python3 -m tools.module_architecture check --root . --policy architecture/module-boundaries.json --baseline architecture/dependency-baseline.json --json` (conditional on existing policy/baseline)
  - `python3 -m tools.release_bom validate --bom release-bom.json --mode draft --repo-root .` (conditional on release BOM)
  Generation never executes these commands; missing evidence remains `NOT_RUN`/`UNKNOWN`.

## 6. GAP-06 resolution and integration points

GAP-06 in `references/prompts/registry.json` recorded that the Unified Project Standard was undefined and
`AGENTS.md` was only a baseline pointer. AD-02-STD resolves this at implementation level with an explicit
binding chain: `alphadev.yaml` + `.alphadev/manifest.json` → `render-context` profile/canon/gate/role refs.
Follow-up integration (not changed here due exclusive file ownership): update shared prompt registry GAP-06
status/mitigation to reference `alphadev.yaml` + `tools.project_standard render-context`, and wire Agent
Factory context assembly (GAP-07) to consume `alphadev.project-context/1`.

## 7. Verification (targeted only)

```bash
python3 -m unittest tests.unit.test_project_standard -q
# 23 tests OK (temp dirs only; no network/secrets; no writes to actual repo)
```

Coverage includes schema contract/mode flags, generated-profile validation against a stdlib JSON Schema
subset checker, fresh backend init artifacts/canons/roles/gates, repeat init idempotency, public-web mandatory SEO role, adoption dry-run/no-write/delta/UNKNOWN paths, adopt `--write`
preserving tracked dirty/untracked files byte-for-byte, incompatible existing architecture profile preserved
and flagged, invalid profiles/malformed YAML rejection, render-context exact Git SHA/ref hashes/no dump/no
secrets/determinism, CLI exit codes, architecture profile compatibility and canon registry validation on a
temp Git repo.

Read-only current-repo probe (no writes to actual repo; target HEAD
`6696a829bb39ffcbdf867322679a5a003a2ef90a`, clean before/after):
evidence in `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v5-ad-02-std-evidence-20261224/`
(`SUMMARY.md`, `adopt-dry-run-alpha-wiki.json`, `validate-alpha-wiki.json`, target HEAD before/after, clean
status before/after). Adopt dry-run returned `PLANNED`, 14 manifests detected, 15 planned creates, existing
`AGENTS.md` preserved, 14 `UNKNOWN` paths, module-architecture gate applicable; validate returned `FAIL` only
because `alphadev.yaml`/manifest do not exist yet; target status/HEAD unchanged.

## 8. Gaps / follow-up

- Not applied to real repositories: future adoption MRs per project require owner review; existing project
  commands/manifests remain `UNKNOWN` until owner confirmation.
- Module architecture policy/baseline and release BOM are conditional gates; projects opt in by adding those
  existing files.
- Draft API/event/SQL templates are not contracts; completion/review/activation is project work.
- Shared prompt registry/GAP-06 metadata and Factory context assembly wiring remain controlled integration
  points outside this task's exclusive file ownership.
- Full repository test suite was intentionally not run because the new tool is not yet mapped in the existing
  module-architecture policy; targeted stdlib tests and cross-validator checks were run.
