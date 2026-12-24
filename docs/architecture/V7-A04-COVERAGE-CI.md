# V7-A04 — Fresh Exact-SHA Coverage & CI Governance Local Enforcement

- **Task:** V7-A04 Fresh Exact-SHA Coverage & CI Governance Local Enforcement
- **Branch / worktree:** `codex/v7-a04-coverage-ci-20261224` at `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v7-a04-coverage-ci-20261224`
- **Base / measured source SHA:** `9e16934e7352be05a6cbf9a85d24c055b5b79e87`
- **Baseline used only for changed-line/diff evaluation:** `75509bf79558f69d1f453a454164f5499db46aa9` (`9e16934^`)
- **Evidence directory:** `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v7-a04-coverage-ci-evidence-20261224/`
- **Status:** local exact-SHA coverage and local governance ledgers executed with honest `PASS` / `FAIL` / `NOT_RUN` results. Hosted GitHub Actions execution is **NOT_RUN** pending push/owner approval. No network, installs, secrets, foreign repository writes, policy changes or deployment actions were performed.
- **Owned changes:** `ci/README.md`, `scripts/run_governance_local.sh`, `tests/unit/test_v7_a04_coverage_ci.py`, `docs/architecture/V7-A04-COVERAGE-CI.md`. `.github/workflows/governance.yml`, `.github/workflows/plugin-ci.yml`, `.github/workflows/pages.yml`, `quality/coverage-policy.json`, `tools/coverage_governance.py`, `tools/ci_governance.py` and canonical docs/backlog/gates/evidence index were **not modified**.

## 1. Coverage results at exact source SHA

All coverage was measured on a clean worktree at `9e16934e7352be05a6cbf9a85d24c055b5b79e87`; owned V7-A04 files were staged outside the worktree during measurement and committed afterwards. No test assertion was weakened, no test was skipped to raise coverage, and the existing `quality/coverage-policy.json` thresholds/exclusions were used read-only (`profile_id=alphadev-utility-default`, line 80, branch 75, changed-lines 90, critical 90/85/95, `allowed_patterns=[]`, `approved=[]`).

| Scope | Tests | Line | Branch | Receipt / gate |
|---|---|---|---|---|
| Collector module `tools/coverage_governance.py` | 47 passed (`tests/unit/test_coverage_governance.py` 25 + `tests/unit/test_coverage_governance_v6.py` 22) | **96.29%** (2101 / 2182; 81 missing) | **94.44%** (1188 / 1258; 70 missing, 54 partial) | **PASS** — `collector/alpha-wiki-coverage-governance-module.coverage-receipt.json` |
| Full root `tools`, `scripts` (67 Python files) | 816 passed / 3 failed / 0 skipped (819 collected) | 69.51% (28398 / 40856) | 62.67% (12308 / 19640) | **FAIL** honestly — `full-run/tools-scripts.coverage-receipt.json` |
| Changed executable lines (`tools`, `scripts`) | empty diff from `75509bf` to `9e16934` | **NOT_APPLICABLE** | — | `full-run/changed-source.diff` (0 bytes), included in both receipts |
| Function coverage | not available from coverage.py JSON | **UNKNOWN** | — | documented measurement limit |
| Factory (`factory/src`) | NOT_RUN | — | — | `factory/factory-coverage.status.receipt.json` |
| X2B | NOT_RUN | — | — | `x2b/x2b-coverage.status.receipt.json` |
| 4Prime | NOT_RUN | — | — | `4prime/4prime-coverage.status.receipt.json` |

Collector exclusions: `0`. Full-run exclusions: 36 lines flagged `UNAUTHORIZED` by the unchanged empty exclusion policy (not policy-authorized).

Coverage tool: `coverage.py 7.13.4` (`coverage.py-json`, branch coverage enabled). Collector report metadata: `collector/coverage_governance_module.coverage.json`, observed `2026-12-24T20:00:44Z`, receipt observed `2026-12-24T20:02:14Z`, freshness `FRESH`. Full report metadata: `full-run/tools-scripts.coverage.json`, receipt observed `2026-12-24T20:40:02Z`, freshness `FRESH (age 30s; observed 2026-12-24T20:40:02Z, report 2026-12-24T20:39:31Z)`.

## 2. Environment reconciliation (offline, no installs)

| Interpreter | Version / packages | Use / limitation |
|---|---|---|
| `/opt/homebrew/bin/python3` | 3.15.2; missing pytest/coverage/click/yaml/jinja2 | unusable for test suite |
| `/opt/homebrew/bin/python3.11` | 3.11.15; pytest 9.0.2, coverage 7.13.4 with C tracer, click 8.3.1, PyYAML 6.0.3, Jinja2 3.1.6; pytest-snapshot absent | used for final clean-base full-suite coverage; Python `<3.12` causes environment-version doctor/release_smoke failures |
| `/opt/homebrew/bin/python3.12` | 3.12.13; no project/dev modules or coverage | not used directly |
| `/usr/bin/python3` | 3.9.6; pytest 8.4.2, coverage 7.10.7 | below project minimum; full suite lacks `tomllib`; not used for full evidence |
| Isolated offline venv (`.../v6-a05-coverage-ci-evidence-20261224/venv312/bin/python`) | Python 3.12.13; pytest 9.2.0, pytest-asyncio 1.5.0, pytest-snapshot 0.9.0, click 8.5.1, PyYAML 6.0.5, Jinja2 3.1.6, copied local coverage 7.13.4 (pure-Python tracer; C extension is cp311) | collector module coverage (47 tests, 15s) and Python 3.12 verification of environment-sensitive tests |

- `UV_OFFLINE=1 uv lock --check --offline` -> exit `0`.
- No network calls, no package installs, no global mutation. `environment/environment-report.json` records the full interpreter/dependency matrix.

## 3. Exact commands and artifacts

```bash
# Collector module coverage (Python 3.12 offline venv; pure-Python tracer)
cd <worktree>
TZ=UTC PYTHONDONTWRITEBYTECODE=1 COVERAGE_FILE=<evidence>/collector/.coverage.module \
  <v6-venv312>/bin/python -m coverage run --branch --source=tools.coverage_governance \
  -m pytest -q -p no:cacheprovider \
  tests/unit/test_coverage_governance.py tests/unit/test_coverage_governance_v6.py
# -> 47 passed, exit 0, 15s
<v6-venv312>/bin/python -m coverage json \
  -o <evidence>/collector/coverage_governance_module.coverage.json

cd <evidence>
PYTHONPATH=<worktree> <v6-venv312>/bin/python -m tools.coverage_governance \
  --report collector/coverage_governance_module.coverage.json \
  --project-id alpha-wiki-creator --repository-id alpha-wiki-creator \
  --source-sha 9e16934e7352be05a6cbf9a85d24c055b5b79e87 \
  --pipeline-id local-v7-a04-collector-20261224 \
  --test-suite "tests/unit/test_coverage_governance.py+tests/unit/test_coverage_governance_v6.py" \
  --policy <worktree>/quality/coverage-policy.json \
  --unified-diff collector/changed-source.diff \
  --observed-at 2026-12-24T20:02:14Z \
  --artifact-ref collector/coverage_governance_module.coverage.json \
  --evidence-ref collector/alpha-wiki-coverage-governance-module.coverage-receipt.json \
  --output collector/alpha-wiki-coverage-governance-module.coverage-receipt.json
# -> exit 0, gate_status PASS

# Full root tools+scripts native coverage (Python 3.11.15 C tracer; clean base)
cd <worktree>
TZ=UTC PYTHONDONTWRITEBYTECODE=1 COVERAGE_FILE=<evidence>/full-run/.coverage.full \
  /opt/homebrew/bin/python3.11 -m coverage run --branch --source=tools,scripts \
  --omit='tests/*' -m pytest -q -p no:cacheprovider
# -> exit 1, 1560s local; 819 collected: 816 passed, 3 failed, 0 skipped
cd <evidence>
COVERAGE_FILE=full-run/.coverage.full /opt/homebrew/bin/python3.11 -m coverage json \
  -o full-run/tools-scripts.coverage.json
PYTHONPATH=<worktree> <v6-venv312>/bin/python -m tools.coverage_governance \
  --report full-run/tools-scripts.coverage.json \
  --project-id alpha-wiki-creator --repository-id alpha-wiki-creator \
  --source-sha 9e16934e7352be05a6cbf9a85d24c055b5b79e87 \
  --pipeline-id local-v7-a04-full-20261224 --test-suite pytest-full \
  --policy <worktree>/quality/coverage-policy.json \
  --unified-diff full-run/changed-source.diff \
  --observed-at 2026-12-24T20:40:02Z \
  --artifact-ref full-run/tools-scripts.coverage.json \
  --evidence-ref full-run/tools-scripts.coverage-receipt.json \
  --output full-run/tools-scripts.coverage-receipt.json
# -> exit 1, gate_status FAIL (honest below-threshold result)
```

Artifacts: `collector/coverage_governance_module.coverage.json`, `collector/alpha-wiki-coverage-governance-module.coverage-receipt.json`, `full-run/tools-scripts.coverage.json`, `full-run/tools-scripts.coverage-receipt.json`, `full-run/pytest.log`, `full-run/coverage-report.txt`, `full-run/command.txt`, `coverage-summary.json`, `EVIDENCE_MANIFEST.json`. All coverage receipts validated with `tools.coverage_governance.validate_receipt` (`errors: []` for all six receipts).

## 4. Full-suite failures and environment classification

- Result: 816 passed / 3 failed / 0 skipped (819 collected); exit `1`; duration `1560s` (local wall time, not CI timing); skipped `0`.
- Failure list (real pytest failures at exact base SHA in the Python 3.11 offline environment):

  - `tests/unit/test_doctor.py::test_doctor_passes_bootstrapped_project_without_failures` — `DoctorCheck(name='python', status='FAIL', message='3.11.15 is below 3.12')`
  - `tests/unit/test_doctor.py::test_doctor_verifies_claude_and_codex_runtime_paths` — same Python-version doctor check (`3.11.15 is below 3.12`)
  - `tests/unit/test_release_smoke.py::test_release_smoke_passes_on_fresh_project` — release smoke invokes doctor which fails the same Python-version check

- Classification: All 3 failures are genuine Python-version environment limitations (project `requires-python >=3.12`), not stale post-V6 test expectations. The prior V6 `governance_qualification` expectation mismatch is already reconciled at base `9e16934` and does not fail. No existing test file was edited, no assertion weakened, and no test skipped.
- Python 3.12 verification: Re-ran the three failing tests under the isolated Python 3.12.13 offline venv: `3 passed` in ~7s (exit 0), log `environment/python312-verification.log`; `tests/unit/test_governance_qualification.py` also passes (10 passed) under the same 3.12 venv.
- No existing test file was modified for this task; no skip/xfail, threshold, or assertion was weakened.

### Full-suite coverage gaps from this run

- Full `tools`/`scripts` coverage is below policy (line 69.51% = 28398/40856 < 80%, branch 62.67% = 12308/19640 < 75%), and 36 excluded lines are not authorized by the unchanged policy; the receipt is correctly `FAIL`.
- `coverage.py` does not trace subprocess CLI workflows, so modules exercised mostly via subprocesses (for example `tools/ci_governance.py`, `tools/governance_qualification.py`, `tools/architecture_qualification.py`) show low in-process coverage; this is a measurement limitation, not zero tested behavior.
- Function coverage is `UNKNOWN` because `coverage.py-json` exposes line/branch data only; no fabricated function percentage.
- Baseline regression comparison is `NOT_RUN`/`INCOMPARABLE` (no prior baseline receipt at this exact source SHA).

## 5. Factory, X2B and 4Prime blockers

| Scope | Status | Precise blocker / evidence |
|---|---|---|
| Factory (`factory/src`) | **NOT_RUN** | `UV_OFFLINE=1 uv sync --project factory --offline --dev --locked --no-install-project` failed: `Failed to download temporalio==1.36.1 ... Network connectivity is disabled, but the requested data wasn't found in the cache` (wheel absent from `~/.cache/uv`); optional harness extra `temporal-agent-harness[ui]==0.11.0` not installed because base sync failed. No factory tests executed and no coverage report fabricated. Evidence: `factory/factory-offline-sync.stderr`, `factory/factory-coverage-probe.json`, `factory/factory-coverage.status.receipt.json`. |
| X2B | **NOT_RUN** | Read-only probe (`observed_at=2026-12-24T20:03:57Z`) of accessible checkouts found no native line/branch report: shared local x2b-project checkout `/Users/yuragus/Documents/GitLab/4prime` HEAD `ce25f36d6d46891c378bc987c0c28f8065a4e9a5` dirty (`wiki/agentops/handoffs/v45-release-20261216.md`), secondary `/Users/yuragus/Documents/GitLab/x2b-railway-ci-fallback` HEAD `f4b6a91e3906a63c0c22e46f51573bbd73f745e5` dirty, adjacent `X2B_AML_fresh` not baseline; `var/test-intelligence/coverage` absent; `proof/index/coverage.json` is `x2b.proof.index.v1` stage-proof index, not test coverage; config only `@vitest/coverage-v8 4.1.12`/`ti:coverage`. Running product tests would write external repos and need network/runtime; not done. Evidence: `x2b/x2b-coverage-probe.json`, `x2b/x2b-coverage.status.receipt.json`. |
| 4Prime | **NOT_RUN** | Read-only probe of accessible checkouts found no coverage config or native report: staging `4prime-app` HEAD `4001e1b673fbec315ff9dee0875028a601913067` (clean, no coverage config), `4prime-design-system` HEAD `5be006b4bf33d3e6a63bbac05b44420218f16fd8` (dirty pre-existing deleted `dist/` files), demo source HEAD `103eb04165f7434d380943bf1c6de196e012f7fe` (node test scripts, no coverage dep); `4prime-site` local checkout missing; external CI/Stage not accessed. Evidence: `4prime/4prime-coverage-probe.json`, `4prime/4prime-coverage.status.receipt.json`. |

## 6. CI governance workflow review and local enforcement (local vs hosted)

- `.github/workflows/governance.yml` is preserved byte-identical at base SHA `9e16934` (`sha256 48cc738510d9b334a04344dfa32ceb4ca80e3f92217712ee009f6822421c452d`) so the canonical ownership overlay (`governance/canon-ownership.json`) stays current. `plugin-ci.yml` (`3e0ddcd7…`) and `pages.yml` (`6137bbee…`) are untouched existing lanes.
- Structural validation (`workflow-validation.json`, produced by `./scripts/run_governance_local.sh validate`): YAML parse, triggers (`pull_request`, `push` main/tags `v*`/`alphadev-release-*`, `schedule`, `workflow_dispatch`), four jobs (`collect-evidence`, `governance-fast-mr`, `governance-full-qa`, `governance-release`), `needs` graph, `permissions: contents: read`, `persist-credentials: false`, no `environment:`/`services:`/deploy job/`secrets.`/network commands, every `run` block passes `bash -n`, embedded Python parses with `ast.parse`, and all referenced modules exist (`tools.coverage_governance`, `tools.canon_registry`, `tools.module_architecture`, `tools.architecture_governance`, `tools.data_boundaries`, `tools.ci_governance`). Hosted execution remains **NOT_RUN**.
- Workflow observations (not changed in this task; orchestrator follow-up): the workflow invokes `tools.coverage_governance` without explicit `--policy quality/coverage-policy.json` (the tool's built-in default thresholds 80/75/90 with empty exclusions match the repository policy values), and passes `--unified-diff` only when the base diff is non-empty. The new local wrapper passes the repository policy path explicitly and always supplies the diff when a baseline exists. Any workflow change requires refreshing `governance/canon-ownership.json` (content hash) via orchestrator registration.
- New local wrapper: `scripts/run_governance_local.sh` (bash + Python stdlib; `validate|collect|evaluate|all`; no installs/network/secrets/deploy). It mirrors the workflow collection/evaluation using the existing tools and policy, writes only into `--evidence-dir`/`--ledger-dir`, and is covered by `tests/unit/test_v7_a04_coverage_ci.py`: 11 tests pass under the Python 3.12.13 offline venv and 11 pass under Python 3.11.15 (`new-tests/pytest-venv312.log`, `new-tests/pytest-python311.log`); structural validation is in `workflow-validation.json`.

### Local ledger results at exact candidate `9e16934` (baseline `75509bf`)

Base validators at exact SHA (all on clean worktree, observed `2026-12-24T20:40:02Z`; data-boundaries observed `2026-12-24T20:40:36Z`): `canon_registry validate` **PASS** (89 records, 0 violations, ownership overlay stale 0), `module_architecture check` **PASS** (106 modules, 180 edges, 0 violations, 0 cycles, baseline 0), `architecture_governance validate` **PASS** (0 violations, zero-debt profile), `data_boundaries validate` **PASS** (12/12 checks). Coverage full receipt at exact SHA is **FAIL**; `targeted-tests` evidence is **FAIL** because the Python 3.11 full suite has the environment-version failures above.

| Profile | Required gates | PASS | FAIL | NOT_RUN | Reused | Verdict / exit | Ledger |
|---|---:|---:|---:|---:|---:|---|---|
| Fast MR (baseline `75509bf` -> candidate `9e16934`) | 2 | 1 (`architecture-dependency`) | 1 (`targeted-tests`: 3 Python 3.11 environment failures) | 0 | 0 | **FAIL**, exit 1 | `local-entrypoint/ledgers/fast-mr-ledger.json` |
| Full QA | 9 + 1 optional | 4 (`canon-contracts`, `architecture-dependency`, `module-boundary`, `database-migration`) | 1 (`full-coverage`: receipt FAIL 69.51% (28398 / 40856) / 62.67% (12308 / 19640)) | 4 required (`critical-invariants`, `contract-tests`, `independent-evidence`, `release-bom`) + 1 optional (`governance-telemetry`) | 0 | **FAIL**, exit 1 | `local-entrypoint/ledgers/full-qa-ledger.json` |
| Release (with prior Full QA ledger) | 12 + 1 optional | 4 | 5 (`full-coverage`; `critical-invariants`, `contract-tests`, `independent-evidence`, `release-bom` via `EVIDENCE_SHA_MISMATCH` from prior ledger) | 3 required (`schema-compatibility`, `runtime-identity`, `release-route`) + 1 optional | 0 | **FAIL**, exit 1 | `local-entrypoint/ledgers/release-ledger.json` |
| Release (no prior ledger) | 12 + 1 optional | 4 | 1 (`full-coverage`) | 7 required (`critical-invariants`, `contract-tests`, `independent-evidence`, `release-bom`, `schema-compatibility`, `runtime-identity`, `release-route`) + 1 optional | 0 | **FAIL**, exit 1 | `local-entrypoint/ledgers/release-ledger-no-prior.json` |

- Every ledger records `repository.tracked_worktree_clean=true`, `candidate_sha=9e16934e7352be05a6cbf9a85d24c055b5b79e87`, `baseline_sha=75509bf79558f69d1f453a454164f5499db46aa9`, `environment=ci`, and the exact evidence hashes; freshness ages are seconds/minutes within the 86400s limit (`FRESH`).
- Fast MR change-impact selection (base-to-head diff `75509bf..9e16934`) selected only `architecture-dependency` (PASS receipt) and `targeted-tests` (FAIL evidence from the 3 environment-version failures); verdict **FAIL**, exit 1.
- Full QA: all four green validator receipts are bound to the exact candidate SHA; `full-coverage` is FAIL because the full receipt is below policy and has 36 unauthorized excluded lines; missing required evidence stays `NOT_RUN`; verdict **FAIL**, exit `1`.
- Release with prior Full QA ledger exercised `--prior-ledger`; `reused_gates=0` (no gate met all reuse conditions), four validator gates remain PASS from direct receipts, `full-coverage` FAIL, prior-ledger mismatch surfaced as `EVIDENCE_SHA_MISMATCH` for four missing gates plus optional telemetry, and the three release-only gates are `NOT_RUN`; verdict **FAIL**, exit `1`.
- Release without prior ledger shows the clean fail-closed shape: 4 PASS, 1 FAIL (`full-coverage`), 7 required `NOT_RUN` with `EVIDENCE_MISSING`; optional `governance-telemetry` `NOT_RUN`; verdict **FAIL**, exit `1`.
- No gate was waived; missing evidence never became PASS; no ledger PASS is claimed for any profile in this task.

- Plans generated for `fast-mr`, `full-qa`, `release` (`local-entrypoint/plans/*.json`); all planned gates are `NOT_RUN`/evidence `UNKNOWN` (planning never claims PASS).
- Missing-evidence gaps remain real: `critical-invariants`, `contract-tests`, `independent-evidence`, `release-bom`, `schema-compatibility`, `runtime-identity`, `release-route` have no evidence; `full-coverage` fails below policy; `governance-telemetry` optional is not supplied. No missing gate was waived or converted to PASS.
- All ledger receipts were evaluated on a clean worktree at exact SHA `9e16934`; hosted GitHub Actions run/timing is **NOT_RUN**. Local ledger `PASS` would not be independent acceptance, merge approval, deployment approval or production qualification.

## 7. Remaining blockers and orchestrator follow-up

1. Hosted GitHub Actions workflow execution/timing: **NOT_RUN** pending push/owner approval.
2. Full `tools`/`scripts` coverage is below 80/75 policy at `9e16934` (line 69.51% = 28398/40856, branch 62.67% = 12308/19640); 36 excluded lines unauthorized; full-suite Python 3.11 environment failures remain (tested passing on Python 3.12).
3. Factory/X2B/4Prime coverage remains **NOT_RUN** for the exact dependency/read-only blockers above.
4. Full QA and Release remain fail-closed on missing independent evidence, critical invariants, contract tests, release BOM, schema compatibility, runtime identity and release-route evidence.
5. Measurement limits: coverage.py does not trace subprocess CLI execution; function coverage `UNKNOWN`; no prior baseline receipt for regression delta.
6. Orchestrator registration required for new paths `scripts/run_governance_local.sh` and `tests/unit/test_v7_a04_coverage_ci.py` (module/canon ownership metadata and any workflow edit/ownership-overlay refresh); this task did not modify canonical backlog/gates/evidence index.

## 8. Evidence index

- `EVIDENCE_MANIFEST.json` — deterministic manifest: artifact sizes/SHA-256, labels, commands, coverage/test results, ledger summaries, blockers, receipt validation (`errors: []`).
- `coverage-summary.json` — consolidated coverage summary (collector, full, changed lines, factory, X2B, 4Prime).
- `collector/`, `full-run/`, `environment/`, `factory/`, `x2b/`, `4prime/`, `local-entrypoint/`, `new-tests/`, `final-verification/`, `workflow-validation.json`, `governance-telemetry.json`.
- Receipts validated with existing `tools.coverage_governance.validate_receipt`: 0 errors for collector, full, copied local-entrypoint receipt, factory, X2B and 4Prime receipts (`all `errors: []` in `EVIDENCE_MANIFEST.json``).
