# AD-03-CI — Reusable CI Engineering Governance Gates

- **Task:** AlphaDev V4 `AD-03-CI` (DevOps/CI)
- **Status:** `IMPLEMENTED_LOCAL_PASS` (local validator/evaluator tests and local plan); **not** CI/Stage/Production acceptance and **not** applied to any live GitLab project
- **Base:** `d15bc5b0407399d4ebbd8f1eb9821b9f9b983952` on branch `codex/v5-ad-03-ci-20261224` (isolated worktree)
- **Date:** 2026-12-24
- **Contract:** [`contracts/ci-governance.schema.json`](../../contracts/ci-governance.schema.json)
- **Validator/evaluator:** [`tools/ci_governance.py`](../../tools/ci_governance.py) (stdlib-only Python 3.15 API/CLI; no network/secrets)
- **Reusable GitLab template:** [`ci/governance-gates.gitlab-ci.yml`](../../ci/governance-gates.gitlab-ci.yml)
- **Tests/fixtures:** [`tests/unit/test_ci_governance.py`](../../tests/unit/test_ci_governance.py), `tests/fixtures/ci_governance/`

No remote calls, pushes, GitLab/Railway/remote pipeline changes, runner changes, credential access or deployment actions were performed. This repository continues to use its existing GitHub Actions pipeline unchanged; the GitLab template is additive/reusable for connected GitLab projects.

## 1. Purpose and scope

Provide one reusable, fail-closed CI gate planner/evaluator for Fast MR, Full QA and Release profiles, reusing existing AlphaDev validators and CI/CD routes rather than creating another job runner or task/backlog system.

- **Existing flow reuse:** `Validate → Test → Build → Verify` plus existing protected manual deploy routes. No deployment job, environment, service, runner or alternate release route is created by this task.
- **Preserved gates:** existing X2B/4Prime CI, secret scanning/source security, financial/domain invariants, architecture, database and coverage gates stay authoritative. The template only consumes their receipts/evidence or runs approved lightweight configured commands.
- **Evaluation vs acceptance:** a ledger `PASS` means all required gates passed evaluation for the exact candidate SHA in the given environment. It is not independent acceptance, merge approval, deployment approval, stage/production verification or platform qualification. `UNKNOWN`/`NOT_RUN` are never `PASS`; `LOCAL_PASS` is not production `PASS`.
- **No duplicate state:** the schema/ledger is a versioned receipt, not a new task manager, roadmap, backlog or analytics database.

## 2. Gate model and profiles

Gate statuses: `PASS`, `FAIL`, `PARTIAL`, `BLOCKED`, `NOT_RUN`, `UNKNOWN`.
Ledger exit codes: `0` all required gates `PASS`; `1` any required gate not `PASS` (or a global integrity blocker); `2` config/input/CLI error (no ledger PASS emitted).

| Gate id | Title | Accepted evidence |
|---|---|---|
| `contract-schema` | Targeted YAML/schema validation | `canon-registry-receipt/1` (`validate`/`verify`) or `ci-evidence/1:contract-schema` or configured command |
| `contract-compatibility` | Contract diff/compatibility | non-breaking `canon-registry-receipt/1` `diff` (`diff.breaking=false`) or `ci-evidence/1` or configured command |
| `architecture-dependency` | Architecture dependency rules | `engineering-architecture/1` receipt (`PASS`) or configured command |
| `module-boundary` | Module boundary ratchet | `module-architecture-receipt/v1` (`check` `PASS`, clean worktree) or configured command |
| `database-migration` | SQL migration/schema governance | `database-governance/1` receipt or `data-boundaries.receipt/v1` (`PASS`, exact source SHA) or configured command |
| `targeted-tests` | Targeted tests | `ci-evidence/1:targeted-tests` (PASS checks) or configured command |
| `coverage` | Changed/targeted coverage | `coverage-receipt/1` (`PASS`, verified, no regression) or configured command |
| `canon-contracts` | Full canon/contract validation | `canon-registry-receipt/1` (`validate`/`verify` `PASS`) |
| `critical-invariants` | Critical invariants | `ci-evidence/1:critical-invariants` (non-empty PASS checks) or configured command |
| `full-coverage` | Full coverage governance | `coverage-receipt/1` (`PASS`, verified, no regression, exact SHA/baseline) |
| `contract-tests` | Contract tests | `ci-evidence/1:contract-tests` (PASS checks) or configured command |
| `independent-evidence` | Independent verification evidence | `ci-evidence/1:independent-evidence` with `independent=true` + reviewer, or configured command |
| `release-bom` | Release BOM contract validation | `release-bom-validation/1` `mode=release_candidate`, `RELEASE_CANDIDATE_VALID`, acceptance `PASS`, exact candidate SHA |
| `schema-compatibility` | Release schema compatibility | non-breaking `canon-registry-receipt/1` `diff` bound to baseline/candidate or `ci-evidence/1` or configured command |
| `runtime-identity` | Runtime identity evidence | `ci-evidence/1:runtime-identity` with image + sha256 digest |
| `release-route` | Authorized release route | `ci-evidence/1:release-route` (`authorized=true`, `protected=true`, `duplicate_deployment_route=false`) |
| `governance-telemetry` | Optional telemetry snapshot integrity | `alphadev.governance-telemetry/1` with matching candidate filter and zero stale/invalid/wrong/candidate/unknown records |

`ci-evidence/1` is a documented generic receipt shape for gates without a dedicated existing validator. Tests use clearly labelled synthetic fixture shapes for those gates; existing-validator receipts are produced by running the real local validator CLIs against a deterministic synthetic fixture repository.

### Profiles

| Profile | Selection | Required gates | Optional |
|---|---|---|---|
| `fast-mr` | Changed-file impact detection from `git diff baseline..candidate` | Only gates matched by changed paths (`contracts/policies/*.yaml/*.yml` → contract schema/compat; Python/TS/JS/architecture → architecture; tools/scripts/factory src/architecture policy → module boundary; database/migrations/SQL → database; tests/source → targeted tests/coverage) | None |
| `full-qa` | All Full QA gates | `canon-contracts`, `architecture-dependency`, `module-boundary`, `database-migration`, `critical-invariants`, `full-coverage`, `contract-tests`, `independent-evidence`, `release-bom` | `governance-telemetry` |
| `release` | All Release gates | Full QA required set + `schema-compatibility`, `runtime-identity`, `release-route` | `governance-telemetry` |

Fast MR does not run unrelated full checks: only matched gates are selected/evaluated. Full QA and Release never create deployment jobs; existing X2B/4Prime protected manual deployment routes remain the only deploy routes.

### Release evidence reuse and fail-closed rules

Release can reuse valid `PASS` gate evidence from prior ledgers (`--prior-ledger`) or direct receipts without rerunning all tests. Reuse requires **all**:

1. Exact candidate SHA match in the prior ledger and gate entry.
2. Compatible environment (same environment by default; explicit `compatible_environments` config required for cross-environment reuse).
3. Identical current gate `input_digest` (sha256 over sorted matched input paths + file content digests + input glob specification). Changed inputs force rerun; with a configured command the gate reruns, otherwise the gate is `NOT_RUN` with `INPUT_DIGEST_MISMATCH_REQUIRES_RERUN`.
4. Fresh evidence within the configured maximum age (`--max-evidence-age-seconds` / gate config; default 86400s); missing/future/stale timestamps fail.
5. Prior gate status was `PASS` with non-empty `evidence_refs` and a valid input digest.

Additional fail-closed behavior:

- Wrong/missing/unresolved source SHA → `EVIDENCE_SHA_MISMATCH` / `EVIDENCE_SOURCE_SHA_UNRESOLVED` `FAIL`.
- Missing/incompatible baseline for baseline-requiring gates → `FAIL` (`BASELINE_SHA_REQUIRED` / `BASELINE_SHA_MISSING` / `BASELINE_SHA_MISMATCH`).
- Incompatible environment → `BLOCKED` (`ENVIRONMENT_INCOMPATIBLE`).
- Draft-mode BOM validation receipt (`mode=draft`) is rejected for `release-bom` (`DRAFT_BOM_NOT_RELEASE_CANDIDATE`).
- Any supplied receipt mapped to a gate with a failure/contradictory status fails that gate (no "pick any PASS" bypass).
- Dirty tracked worktree adds a global `TRACKED_WORKTREE_MODIFIED` blocker and prevents `PASS`.
- Malformed/missing evidence file, invalid config, unknown profile, candidate SHA mismatch with git HEAD, prior ledger in non-release profile or missing prior ledger → exit `2` config/input error.

## 3. Evaluator/CLI and contract surface

CLI (`python3 -m tools.ci_governance`):

```bash
# Plan selected gates/missing evidence only; never reports PASS (exit 0).
python3 -m tools.ci_governance plan --repo-root . --profile fast-mr \
  --baseline-sha <40-hex> --candidate-sha <40-hex> --observed-at 2026-12-24T00:00:00Z

# Evaluate from receipts/artifacts and/or configured commands.
python3 -m tools.ci_governance evaluate --repo-root . --profile full-qa \
  --baseline-sha <40-hex> --candidate-sha <40-hex> --environment ci \
  --evidence governance-evidence/ --config ci/governance-gates.json \
  --observed-at 2026-12-24T00:00:00Z --output governance-ledgers/full-qa-ledger.json

# Release reuse same candidate SHA + compatible environment + unchanged input digest.
python3 -m tools.ci_governance evaluate --repo-root . --profile release \
  --baseline-sha <40-hex> --candidate-sha <40-hex> --environment ci \
  --evidence governance-evidence/ --prior-ledger governance-ledgers/full-qa-ledger.json \
  --observed-at 2026-12-24T01:00:00Z
```

Python API: `plan_gates(...)`, `evaluate_gates(...)`, `compute_input_digest(...)`, `classify_artifact(...)`, `load_config(...)` in `tools.ci_governance`.

Ledger fields include deterministic schema/version, profile, observed UTC timestamp, environment, scope disclaimer, config digest, repository candidate/baseline origins and changed files, per-gate required flag, status, evidence-bound source/baseline SHAs, expected candidate/baseline SHAs, current input digest, observed timestamp, environment, reuse flag/source, execution mode/command result hashes, evidence refs, sanitized artifact refs, receipt schemas, blockers, freshness, projection seconds, next action, summary counts, verdict/status, exit code, global blockers, ordered action plan, timing projection and recognized/ignored artifacts. Absolute host paths and raw command outputs are not emitted.

`plan` output schema `alphadev.ci-governance-plan/1` reports selected/required/optional gates and expected evidence as `status=NOT_RUN`, `evidence_status=UNKNOWN`, `verdict=NOT_RUN`, `exit_code=0`, `note` warning not to report PASS. Config schema `alphadev.ci-governance-config/1` supports environment, max age, compatible environments, per-gate required/inputs/commands/timeouts and optional timing projection overrides. Required gates cannot be demoted to optional by config.

### Input digest and freshness

Input digests are deterministic sha256 values over sorted configured input globs and matched repository file hashes (`tools/ci_governance.py:compute_input_digest`). Default globs are gate-specific; projects can override inputs per gate in config. Evidence timestamps are validated as UTC `YYYY-MM-DDTHH:MM:SSZ`; age is computed against `--observed-at` (fixed timestamp makes CLI/default output byte-identical for deterministic tests).

## 4. Reusable GitLab CI template

`ci/governance-gates.gitlab-ci.yml` is a reusable include:

- Declares additive stages `validate`, `test`, `build`, `verify` and hidden base `.governance-gates-base` using pinned `python:3.12-slim-bookworm` and existing `x2b-railway-ci` runner tag (documented override for projects whose existing runner tag differs; no new runner).
- Jobs/rules: `governance:fast-mr` (MR events, stage `validate`), `governance:full-qa` (tags/default branch/schedule, stage `verify`), `governance:release` (protected release tag rules `v*`/`alphadev-release-*`, stage `verify`, consumes Full QA ledger artifact for `--prior-ledger` reuse).
- Each job invokes `python3 -m tools.ci_governance evaluate ...` on existing evidence directory/config commands, emits `governance-ledgers/*-ledger.json` artifacts with `when: always` and 30-day expiry; `GIT_DEPTH: "0"` for exact baseline/candidate diff.
- No deployment job, `environment:` block, service, deploy script, credentials, tokens, secrets, network command or new runner is defined. Existing X2B/4Prime CI/security/financial gates and protected manual deployment routes remain authoritative.
- If a project has no receipt evidence and no configured commands, jobs fail closed with `NOT_RUN` required gates rather than claiming PASS.

YAML validation: template was parsed as valid YAML (Ruby Psych local check) and tests use a stdlib-only structural read-only validator (no PyYAML requirement; system Python has no PyYAML).

## 5. Local evaluation plan for current AlphaDev repository

**Measured facts (after the AD-03-CI commit; candidate = final task commit on `codex/v5-ad-03-ci-20261224`, baseline = `d15bc5b0407399d4ebbd8f1eb9821b9f9b983952`):**

Executed read-only `plan` commands with fixed `--observed-at 2026-12-24T00:00:00Z`; saved sanitized outputs under:

`/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v5-ad-03-ci-evidence-20261224/`

- `plan-fast-mr.json`: Fast MR selected **7 required** gates from this task's changed paths: `contract-schema`, `contract-compatibility`, `architecture-dependency`, `module-boundary`, `database-migration`, `targeted-tests`, `coverage` (the added fixture SQL under `tests/fixtures/ci_governance/repo/migrations/` matches the conservative SQL/ migration impact rule). All selected gates are `NOT_RUN` / evidence `UNKNOWN`; missing required evidence count 7. No PASS claimed.
- `plan-full-qa.json`: Full QA selected **10** gates (9 required + optional `governance-telemetry`); all `NOT_RUN` / `UNKNOWN`, missing required evidence 9, no PASS claimed.
- `plan-release.json`: Release selected **13** gates (12 required + optional `governance-telemetry`); all `NOT_RUN` / `UNKNOWN`, missing required evidence 12, no PASS claimed.
- `evaluate-release-no-evidence.json`: release evaluation with no evidence returns `verdict=NOT_RUN`, 12 required `NOT_RUN` with `EVIDENCE_MISSING`, exit `1`; never PASS.
- `verification.txt`: exact commands and outputs (tests, plan/evaluate, JSON/YAML structural checks).

**Not claimed:** No live CI pipeline, GitLab project, runner, deployment, production, independent review or qualification PASS was produced for the current repository. Existing repo-wide blockers/gaps remain (e.g., current canon/module state is not evaluated by `plan`; new `tools/ci_governance.py` is not yet mapped in `architecture/module-boundaries.json`; no live X2B/4Prime pipeline run). Missing evidence is honestly `NOT_RUN`/`UNKNOWN`, not zero/PASS.

### Timing projections vs measured facts

- `timing_projection` in plans/ledgers is explicitly labelled `design_budget_projection_not_measured`: per-gate design budgets sum to projections (Fast MR selected gates 15+20+25+20+30+30+25 = 165s; Full QA required 9 gates = 250s plus optional 10s; Release required 12 gates = 295s plus optional 10s before reuse). These are **not measured CI runtimes** and no remote runner timing was observed.
- The only measured timing fact recorded in `verification.txt` is local unit test command wall time on this workstation for this task; it is not CI/stage timing evidence.

## 6. Verification evidence (local)

Commands executed in the isolated worktree (results recorded in evidence `verification.txt`):

```bash
python3 -m json.tool contracts/ci-governance.schema.json >/dev/null
python3 -m unittest tests.unit.test_ci_governance -q      # 26 tests PASS
python3 -m tools.ci_governance plan --repo-root . --profile fast-mr \
  --baseline-sha d15bc5b0407399d4ebbd8f1eb9821b9f9b983952 \
  --candidate-sha <task-commit-sha> --environment ci \
  --observed-at 2026-12-24T00:00:00Z --output <evidence>/plan-fast-mr.json
python3 -m tools.ci_governance plan --repo-root . --profile full-qa ...   # same pattern
python3 -m tools.ci_governance plan --repo-root . --profile release ...   # same pattern
python3 -m tools.ci_governance evaluate --repo-root . --profile release \
  --baseline-sha d15bc5b0407399d4ebbd8f1eb9821b9f9b983952 \
  --candidate-sha <task-commit-sha> --environment ci \
  --observed-at 2026-12-24T00:00:00Z --output <evidence>/evaluate-release-no-evidence.json
```

Test coverage in `tests/unit/test_ci_governance.py` (26 tests): schema constants/refs, template structure/no deploy/no secrets, no network imports, deterministic CLI/output files with fixed observed-at, exact exit codes 0/1/2, Fast MR change-impact mapping (SQL-only, source-only, contract-only), full QA/release positive complete receipt sets using real validator CLIs (`architecture_governance`, `module_architecture`, `canon_registry`, `database_governance`, `coverage_governance`, `release_bom`, `governance_data`), release same-SHA evidence reuse without command execution, changed-input forced rerun with command and `NOT_RUN` without command, environment mismatch blocking reuse, missing/stale/wrong-SHA evidence, wrong-SHA/stale prior ledger, draft BOM rejection, invalid contract/architecture/migration/coverage regression blockers, independent evidence/runtime identity/release route validation, governance telemetry acceptance, config errors and required-gate demotion rejection.

All fixture repository data/receipts are synthetic test fixtures clearly labeled in `tests/fixtures/ci_governance/README.md`; no fabricated real-project PASS is stored.

## 7. Gaps and next integration points

1. **Module policy mapping:** new `tools/ci_governance.py` is intentionally unmapped in `architecture/module-boundaries.json` in this isolated task; orchestrator must assign it to a bounded context and refresh baseline under review before repo-wide module checks PASS.
2. **Template adoption:** no existing GitLab or GitHub pipeline files were modified; owner/controller must include the template in connected GitLab projects, pin the ref, ensure existing stages/runner tag alignment, supply protected evidence paths/config, and preserve existing X2B/4Prime security/financial/deploy jobs.
3. **Evidence producers:** existing validators must emit/provide receipts into the configured evidence location (or projects add reviewed lightweight configured commands). Fast MR selected gates require both changed-path mapping and available targeted evidence; missing evidence fails closed as `NOT_RUN`.
4. **Independent evidence:** `independent-evidence` relies on a documented `ci-evidence/1` receipt (or configured verifier command); no independent reviewer/QA acceptance is claimed here. `runtime-identity` and `release-route` similarly require explicit evidence; no deployment authorization was granted.
5. **Governance telemetry:** accepted only as an optional read-model integrity snapshot gate; it cannot substitute for required validator receipts or independent acceptance.
6. **Live validation pending:** no GitLab pipeline execution, runner provisioning, remote API call, Railway deployment, stage/production smoke or performance measurement was performed; real CI timing/resource behavior remains unmeasured.
