# CI Governance Activation (V6-A05 / V7-A04 local enforcement)

`.github/workflows/governance.yml` is an additive GitHub Actions workflow that wires
the existing AD-03-CI governance gates into this repository without changing
`.github/workflows/plugin-ci.yml` or `.github/workflows/pages.yml` and without
adding a deployment job, environment, duplicate deployment route, secret or token.

`scripts/run_governance_local.sh` is the offline local entrypoint that mirrors the
same evidence collection and ledger evaluation using bash + Python standard library
(plus a Python environment that already has `pytest` and `coverage` for collection).
It never installs packages, calls the network, writes secrets or deploys anything.

## Logical jobs

| Job | Trigger | Profile | Ledger artifact |
|---|---|---|---|
| `collect-evidence` | all workflow events | creates exact-SHA evidence | `governance-evidence` |
| `governance-fast-mr` | `pull_request` | `fast-mr` | `governance-fast-mr-ledger` |
| `governance-full-qa` | `push` (`main`/tags), `schedule`, `workflow_dispatch` | `full-qa` | `governance-full-qa-ledger` |
| `governance-release` | version tags `v*` / `alphadev-release-*` | `release` | `governance-release-ledger` |

The workflow uses `tools/ci_governance.py` and existing validators (`tools/canon_registry.py`,
`tools/module_architecture.py`, `tools/architecture_governance.py`, `tools/data_boundaries.py`,
`tools/coverage_governance.py`). `.github/workflows/governance.yml` collects parent and Python
subprocess coverage using standard coverage.py support (`COVERAGE_PROCESS_START`, a temporary
`sitecustomize.py` calling `coverage.process_startup()`, `parallel = True`, and
`coverage combine`) and its canonical ownership overlay `content_sha256` entry in
`governance/canon-ownership.json` is refreshed by the integration/controller owner
when workflow edits land (concurrent branch tasks record exact SHA-256 hashes in
evidence notes and never edit that shared overlay file in place); it relies on the
collector's built-in default policy whose thresholds (line 80 / branch 75 / changed-lines 90;
critical 90 / 85 / 95; empty exclusions) match `quality/coverage-policy.json`. The local
wrapper passes `--policy quality/coverage-policy.json` explicitly and always supplies the
base-to-candidate diff when a baseline exists; wiring those two refinements into the hosted
workflow should be done with the ownership overlay refresh as an orchestrator follow-up.
The workflow mirrors `ci/governance-gates.gitlab-ci.yml`: Fast MR selects impacted gates
from the base-to-head diff, Full QA/Release evaluate required gate sets, and Release reuses
valid same-SHA prior ledger evidence only when environment and input digests match.
Evidence is bound to the exact 40-hex candidate SHA; changed-line coverage is evaluated
from the base-to-candidate `tools`/`scripts` diff when a baseline commit is available.

## Local entrypoint

Validate the workflow/wrapper structure without running tests or touching the network:

```bash
./scripts/run_governance_local.sh validate
```

Collect exact-SHA evidence with any offline Python environment that has the project
test dependencies plus `pytest` and `coverage` (for V7-A04 an isolated offline venv was
used; no network install or global mutation):

```bash
PYTHON=/path/to/venv/bin/python ./scripts/run_governance_local.sh collect \
  --repo-root . --evidence-dir "$EVIDENCE_DIR" \
  --candidate-sha "$CANDIDATE_SHA" --baseline-sha "$BASELINE_SHA" \
  --observed-at "$OBSERVED_AT" --pipeline-id local-v7-a04
```

This runs `python -m coverage run --branch --source=tools,scripts --omit='tests/*' -m pytest -q`
with standard coverage.py subprocess collection (`COVERAGE_PROCESS_START` + temporary
`sitecustomize.py`/pytest plugin + `[run] parallel = True` + `relative_files = True`), then
`python -m coverage combine` and `python -m coverage json`; temporary hook/config files and
stale coverage data are cleaned up while `coverage.json` remains the exact-SHA evidence.
It then runs `tools.coverage_governance` (with `quality/coverage-policy.json`),
`tools.canon_registry validate`, `tools.module_architecture check`,
`tools.architecture_governance validate`, `tools.data_boundaries validate` and writes the
`targeted-tests.json` evidence receipt. Collection records test/validator exit codes honestly;
it does not rewrite a failing result as PASS.

## Full QA / Release producers and external review import

`tools/release_evidence.py` (`python -m tools.release_evidence <subcommand>`) provides
deterministic producers for the remaining Full QA / Release gates. All producers are
stdlib-first; subprocess and read-only `gh api` calls use an injectable `runner`.
Receipts never carry `input_digest` (unless explicitly computed/supplied) and omit
`baseline_sha` and `environment` by default so `ci_governance` applies exact candidate
SHA, freshness and gate-specific checks without spurious `INPUT_DIGEST_MISMATCH`,
`BASELINE_SHA_MISMATCH` or `ENVIRONMENT_INCOMPATIBLE` failures.

| Gate(s) | Producer / source | Artifact(s) in `governance-evidence` | PASS semantics and fail-closed behavior |
|---|---|---|---|
| `canon-contracts` / `contract-schema` | `tools.canon_registry validate` | `canon.json` (`alphadev.canon-registry-receipt/1`) | Existing validator receipt; real `status` reported |
| `full-coverage` / `coverage` | `tools.coverage_governance` over parent + subprocess coverage (`COVERAGE_PROCESS_START`, `coverage combine`) | `coverage-receipt.json` (`alphadev.coverage-receipt/1`) | Existing coverage receipt accepted when `status=PASS` |
| `targeted-tests` | Full `pytest` coverage run | `targeted-tests.json` | `PASS` iff full pytest `TEST_RC == 0`; `test-exit-code.txt` unchanged |
| `critical-invariants` | `python -m tools.release_evidence invariants` | `critical-invariants.json` + per-suite `.junit.xml` and `.pytest.log` | `alphadev.ci-evidence/1`, non-empty `checks` all `status=PASS` |
| `contract-tests` | `python -m tools.release_evidence contract-tests` | `contract-tests.json` + per-suite `.junit.xml` and `.pytest.log` | Same `ci-evidence/1` rules |
| `independent-evidence` + `release-bom` | `python -m tools.release_evidence import-review` on an **external** bundle only | `$EVIDENCE_DIR/imported-review/independent-evidence.json` + `release-bom-validation.json` | Verify-then-copy; zero files written on rejection (gates stay `NOT_RUN`) |
| `runtime-identity` (release only) | `docker build` + `tools.release_evidence runtime-identity` | `runtime-identity.json` | Real `.Id` digest + OCI revision label == candidate SHA |
| `release-route` (release only) | `tools.release_evidence release-route` | `release-route.json` | Route exists + verified active ruleset/protection + computed `duplicate_deployment_route=false` |

### Timestamp and collection rules

- Producers run real pytest invocations with `-p no:cacheprovider -o addopts='' -q --tb=short`
  and `--junitxml` into a fresh temporary directory, saving the resulting JUnit XML and pytest
  logs beside the receipt (`--artifact-dir` defaults to the receipt parent directory) and citing
  them as relative `evidence_refs` (`<filename>#sha256:<digest>`, never absolute `/tmp` paths).
- `critical-invariants` and `contract-tests` pass only when `source_sha == candidate_sha`,
  every pytest subprocess exits `0`, JUnit `failures == 0`, `errors == 0` and `tests > 0`.
  If `xml.etree.ElementTree` raises `ImportError` (for example a broken host `pyexpat`) or XML
  cannot be parsed, the receipt explicitly records `verification_basis="pytest_exit_code"`,
  leaves counts `null` (never fabricated zero) and passes only on exit code `0`.
- Child test environment removes `FACTORY_LIVE*` variables and `COVERAGE_*` startup hooks so
  invariant/contract checks never make paid model calls and never pollute full-run coverage.
- Curated suites (target < 90s CI budget; measured offline ~30-45s locally under host load):
  - `critical-invariants`: `tests/unit/test_release_bom.py` (BOM state machine/receipt integrity),
    `tests/unit/test_role_standard.py` (SoD/roles), `tests/unit/test_release_guardrails.py`
    (authority guardrails), `tests/unit/test_data_boundaries.py::DataBoundariesStaticTests`
    (static SQL/data boundaries only — disposable PostgreSQL replay stays in full pytest),
    `tests/unit/test_database_governance.py` (static SQL migration/grant validators).
  - `contract-tests`: `tests/unit/test_contracts_check.py`,
    `tests/unit/test_canon_registry.py -k "CanonRegistrySchemaTests or ValidationTests or OpenApiDiffTests or EventSchemaDiffTests or RepositoryDiffTests"`,
    `tests/unit/test_release_bom.py -k "schema or contract"`.
  - Repeatable `--test-path` (file or nodeid) or `--suite` flags override the default selection
    for smoke runs without changing the curated CI defaults.
- Producer exit codes are recorded to `critical-invariants.exit` and `contract-tests.exit` under
  `set +e` so collection always finishes, writes ledgers and uploads evidence. A failing test
  still writes its receipt with `status="FAIL"` (and failing `checks` items `status="FAIL"`), which
  makes `ci_governance evaluate` return `EVAL_RC != 0` and fail the profile job honestly;
  `test-exit-code.txt` keeps the full pytest `TEST_RC` semantics unchanged.
- **Timestamp ordering (`EVIDENCE_TIMESTAMP_FUTURE` prevention):** producers default to their real
  UTC completion timestamp at the end of their run. Only AFTER all producers and importers finish
  do both `collect-evidence` and `run_governance_local.sh` write a fresh
  `OBSERVED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"` to `observed-at.txt`, immediately before the
  `targeted-tests.json` heredoc. Profile jobs read `observed-at.txt` as `--observed-at`, so every
  producer timestamp satisfies `receipt_ts <= ledger observed_at` (`age` seconds, never negative
  FUTURE and far below the 86400s max age). Never pass hardcoded stale timestamps. When a local
  caller explicitly pins `--observed-at`, the local wrapper passes that exact value to producers
  and keeps `observed-at.txt` equal to it (`age=0`).
- **Directory layout:** `_load_evidence_artifacts` in `tools/ci_governance.py` recursively globs
  `*.json` under each `--evidence` directory and treats unrecognized JSON (`classify_artifact`
  returning `None`) as `ignored`. Because `import-review` places ONLY the two verified receipts in
  `$EVIDENCE_DIR/imported-review/`, existing `--evidence "$EVIDENCE_DIR"` in `governance-fast-mr`,
  `governance-full-qa` and `governance-release` finds them automatically with no extra `--evidence`
  flags. `ci_governance` takes the worst status across all direct artifacts for a gate and skips
  configured commands/prior-ledger reuse when any direct artifact exists — so CI never writes a
  placeholder `independent-evidence` or `release-bom` file alongside real imported receipts.

### External review bundle contract (AD-08A reviewer deliverable)

CI never self-signs `independent-evidence` or `release-bom`. Without an external bundle, plain
`pull_request`/`push`/`schedule`/`workflow_dispatch` runs emit **zero** `independent-evidence` and
**zero** `release-bom` files, leaving those gates honestly `NOT_RUN` and the Full QA ledger
non-PASS (exit 1). Never put placeholder FAIL receipts for these gates into `EVIDENCE_DIR`.

A reviewer-produced bundle directory contains exactly the required input files below (any
`artifacts/` directory is optional and used for local digest verification when present):

1. **`independent-review.json`** — external reviewer report (JSON object):
   - `candidate_sha` (required): exact 40-hex lowercase commit SHA `C`. If `source_sha` or
     `reviewed_sha` are present they must also equal `C`.
   - `verdict` and/or `status`: at least one present; every present value must be in
     `{"PASS", "PASS_FOR_RELEASE_CANDIDATE", "APPROVED"}` (contradictory values reject).
   - `reviewer` and/or `reviewer_session_id`: at least one non-empty string (`reviewer` preferred
     when non-empty, else `reviewer_session_id`, emitted as receipt `reviewer`). Each non-empty
     identity must NOT be an adapter/model label (`opencode`, `opencode:...`, `codex:...`,
     `claude:...`, `adapter:...`, `stub...`, `model:...`, `self:...`, or `ci`, `governance`,
     `github-actions`, `self`, `author`, `agent`, `bot`, `reviewer`, `unknown`, etc.) and must NOT
     equal (case-insensitively) any `--implementer-id` value, report-declared implementer IDs
     (`implementer_id`, `implementer_ids`, `implementer_session_id`, `implementer_session_ids`,
     `author_session_id`), or the candidate commit's author/committer name/email read from git.
     If `reviewer_role` is present it must not be `author`/`implementer`/`self`/`executor`/`writer`.
     If `independent` is present it must not be `false`.
   - `findings` (optional list): must contain zero open blocking findings — any dict with
     `severity` `critical` or `high` (case-insensitive) or `blocking: true` is blocking unless
     `resolved: true` or `status` in `{"resolved", "closed", "fixed", "dismissed"}`.
   - `checks` (optional list): if present and non-empty, every item must be an object with
     `"status": "PASS"`.
   - `observed_at` or `reviewed_at` (optional, `YYYY-MM-DDTHH:MM:SSZ`): if present must be `<= now`
     and no older than `--max-age-seconds` (default 86400) relative to `--now`/current UTC.
2. **`bom.json`** (default `--bom bom.json`, or `--bom-file` override) — release-candidate BOM:
   - `schema_version: "alphadev.release-bom/1"`, `candidate_sha == C` and
     `compatibility.integration_receipt.candidate_sha == C` (plus valid component SHAs,
     compatibility matrix and pins for `tools/release_bom` `release_candidate` mode).
   - `acceptance.status == "PASS"` and `acceptance.evidence_refs` a non-empty list of non-empty
     strings where **at least one entry contains either the review report filename
     (`independent-review.json`) or its 64-hex SHA-256** (`review_filename in ref or
     review_sha256 in ref`). This binds BOM acceptance to the exact reviewed report.
   - `artifacts/`: when `<bundle>/artifacts` exists and `--artifact-root` is not given, importer
     automatically passes it as `--artifact-root` so `tools/release_bom` verifies component
     artifact digests locally (`artifact_verification` recorded in receipt details). Explicit
     `--artifact-root DIR` must exist or import fails closed.

**Verification and atomic import (`import-review`):**

- Importer ignores any pre-baked validation receipt in the bundle and runs a real clean subprocess:
  `python -m tools.release_bom validate --bom <bom> --mode release_candidate --source-sha C
  --observed-at <receipt_ts> [--repo-root <repo> only when git HEAD(repo_root) == C]
  [--artifact-root <dir>] --output <temp file>` (omitting `--repo-root` otherwise so a bundle temp
  directory HEAD can never cause `SOURCE_SHA_MISMATCH`). It requires exit code `0`,
  `schema="alphadev.release-bom-validation/1"`, `status="PASS"`, `valid=true`,
  `mode="release_candidate"`, `verdict="RELEASE_CANDIDATE_VALID"`, `acceptance_status="PASS"`,
  `source_sha==C`, zero `ERROR` findings, and **`bom_file_sha256` equal to the SHA-256 of the exact
  bundle `bom.json` bytes**. It also checks `bom["candidate_sha"] == C` itself, closing the
  upstream gap that `release_bom` never compares BOM `candidate_sha` to `--source-sha`.
- **Atomic verify-then-copy:** all checks above run before touching `--dest-dir`. On PASS it writes
  ONLY `independent-evidence.json` (`independent: true`, `reviewer`, `checks` all `PASS`,
  `evidence_refs` binding review filename+sha256 and BOM filename+sha256, plus
  `details.independence_verification` describing the exact checks performed) and
  `release-bom-validation.json` (verbatim validator receipt) via temporary files + `os.replace`
  inside `--dest-dir`. On ANY failure it writes **zero files** to `--dest-dir`, prints concise
  failure reasons and exits `1`.
- Optional `--rejection-report <path>` (CLI/workflow always points this **outside**
  `EVIDENCE_DIR` — `${RUNNER_TEMP:-/tmp}/review-import-rejection.json` in `governance.yml` and
  `$LEDGER_DIR/review-import-rejection.json` locally) contains `"report_kind"` instead of a
  top-level `"schema"` key, so `ci_governance` classifies it as unrecognized/ignored even if placed
  in an evidence directory. Importer refuses to write a rejection report inside `--dest-dir`.
- **Trust anchor:** `independent: true` is emitted only after verifying external report bytes,
  exact candidate SHA, reviewer identity separation and BOM binding; `independence_verification`
  explicitly records `cryptographic_signature_verified: false`. Organizational independence is
  provided by AD-08A producing and signing off this bundle in a separate reviewer session/workflow
  outside the implementer job — CI verifies evidence binding, not a human PGP signature.
- Note: `bom.json` has `candidate_sha == C` and must therefore be produced by the external reviewer
  at exact candidate commit `C` and supplied as a build/review artifact — never committed inside
  commit `C` itself (self-referential commit SHA impossibility).

**Supplying a bundle to the hosted workflow:** trigger `workflow_dispatch` with inputs
`review_bundle_run_id` (GitHub Actions run ID of the external reviewer workflow) and
`review_bundle_artifact_name` (artifact name in that run). `governance.yml` downloads it with
`actions/download-artifact@v4` (`run-id`, `github-token: ${{ github.token }}`,
`continue-on-error: true`, job `permissions: {contents: read, actions: read}`) into
`${{ runner.temp }}/external-review-bundle`, outside `EVIDENCE_DIR`, and runs `import-review` into
`$EVIDENCE_DIR/imported-review`. Import outcome and rejection reasons are echoed to job summary;
missing/unauthorized downloads or rejected bundles leave the gates `NOT_RUN` without aborting
evidence collection.

### Release-only `runtime-identity` and `release-route`

Enabled on `push` to `refs/tags/*` or via `workflow_dispatch` input `collect_release_evidence=true`
(locally: `scripts/run_governance_local.sh collect --collect-release-evidence`, default OFF).
`collect-evidence` `timeout-minutes` is 45 to allow the optional release image build.

- **`runtime-identity`:** builds local image `agent-factory-candidate:$CANDIDATE_SHA` from
  `factory/Dockerfile` with `--build-arg SOURCE_SHA="$CANDIDATE_SHA"` and
  `--label org.opencontainers.image.revision="$CANDIDATE_SHA"` (no registry push), reads `.Id` via
  `docker image inspect`, and runs `tools.release_evidence runtime-identity`, which re-runs
  `docker image inspect <image>` itself and verifies digest format `(?:sha256:)?[0-9a-f]{64}`,
  `.Id` equality for `local_ci_build` (`RepoDigests` membership for `registry_digest`) and
  `org.opencontainers.image.revision == candidate_sha`. On Docker build failure, inspect failure
  or label/digest mismatch it writes a `status="FAIL"` receipt and exits `1` — never substitutes a
  Dockerfile/file text hash for an image digest.
- **`release-route`:** `tools.release_evidence release-route --route tag:alphadev-release-*`
  (or `tag:v*` for `v*` tags; `--api-repo "$GITHUB_REPOSITORY"` with `GH_TOKEN` env for read-only
  `gh api` calls) verifies:
  - `route` exists as an explicit tag trigger / `refs/tags/` condition (or `environment:` job for
    `github-environment:<env>` routes) in `.github/workflows/*.yml`.
  - `duplicate_deployment_route` is computed by static scan of deployment/publish steps in
    route-matching workflows (`docker push`, `docker/build-push-action` with `push: true`,
    `gh release create/upload`, `actions/deploy-pages`, `kubectl apply/rollout`, `helm
    upgrade/install`, `railway up/deploy`, `twine upload`, etc.): `False` only when the scan ran
    and found zero duplicate deployment sites, `True` (hence FAIL) when more than one deployment
    site targets the route.
  - `authorized` and `protected` are `True` ONLY when real GitHub protection evidence verifies an
    active ruleset covering the route ref pattern: `target: "tag"`, `enforcement: "active"`,
    `conditions.ref_name.include` covering `refs/tags/<route-pattern>` with no overlapping
    `exclude`, and non-empty `rules` including protective rule types (`non_fast_forward`,
    `deletion`, `update`, `pull_request`, `required_status_checks`, etc.). Evidence comes from
    `--protection-evidence FILE` (exported ruleset JSON or list) and/or read-only `gh api
    repos/<owner>/<repo>/rulesets` (plus per-ruleset detail `GET`s). Environment routes (or routes
    whose jobs set `environment:`) additionally require verified `protection_rules` on that
    GitHub environment. Any `gh api` 403/404/non-zero exit, `enforcement` `disabled`/`evaluate`,
    pattern mismatch or missing protection evidence yields `status="FAIL"`, `authorized=false`,
    `protected=false` — never a hardcoded PASS.

### Local entrypoint flags and owner decision flags

Local wrapper additions mirror workflow producers: `invariants` and `contract-tests` always run in
`collect` with the same output filenames and timestamp ordering; `--review-bundle-dir DIR` enables
`import-review` (with optional repeatable `--implementer-id ID`), and `--collect-release-evidence`
plus optional `--release-route ROUTE`, `--api-repo OWNER/REPO` and repeatable
`--protection-evidence FILE` opt into release-only checks (default OFF locally).

Owner decision flags (intentionally NOT changed by AD-03-FULLQA-PRODUCERS):

- **`v*` tag trigger overlap with plugin `vX.Y.Z` releases:** `governance.yml` `push.tags` is
  `['v*', 'alphadev-release-*']` and `governance-release` runs on `refs/tags/v...` as well as
  `refs/tags/alphadev-release-...`. The plugin release checklist in `docs/docs-publishing.md`
  creates `vX.Y.Z` tags, so a plugin release tag currently ALSO triggers platform `full-qa` and
  `release` ledger evaluation (ledger evaluation only, no deploy job). Tag patterns were left
  unchanged. Options for owner: (a) keep `v*` triggering the platform release ledger (documented
  shared tag namespace, release ledger requires Full QA PASS + rulesets + BOM so it fails closed
  for ordinary plugin tags); or (b) by explicit owner policy decision restrict `governance.yml`
  `push.tags` and `governance-release` `if` to `alphadev-release-*` only (updating structural tests
  and `canon-ownership.json` hash in the same controlled change).
- **GitHub ruleset protection prerequisite for `release-route`:** this repository's
  `governance.yml` has no `environment:` protection block, and release tag rulesets are not
  configured/verified by CI code. Until an active tag ruleset protecting
  `refs/tags/alphadev-release-*` (and `refs/tags/v*` only if option (a) above is kept for release)
  with protective rules such as `non_fast_forward`/`deletion` exists and `GITHUB_TOKEN` can read it
  (or verified `--protection-evidence` is supplied locally), `release-route` fails closed with
  `authorized=false`, `protected=false`. Release profile cannot PASS until the owner configures
  real protection.
- **External review prerequisite:** Full QA (and Release, which requires Full QA) intentionally
  remains non-PASS on `independent-evidence` and `release-bom` on ordinary pushes/dispatches without
  a verified external review bundle at the exact candidate SHA.

Evaluate Fast MR / Full QA / Release ledgers from existing evidence:

```bash
./scripts/run_governance_local.sh evaluate --repo-root . \
  --evidence-dir "$EVIDENCE_DIR" --ledger-dir "$LEDGER_DIR" \
  --candidate-sha "$CANDIDATE_SHA" --baseline-sha "$BASELINE_SHA" \
  --observed-at "$OBSERVED_AT" --profile all
```

(With no `PYTHON` override the wrapper uses `python3`. `--profile` selects
`fast-mr`, `full-qa`, `release` or `all`; Release automatically passes existing
same-run prior ledgers through `--prior-ledger`.)

Equivalent direct evaluator commands:

```bash
python3 -m tools.ci_governance evaluate --repo-root . --profile fast-mr \
  --environment ci --baseline-sha "$BASE_SHA" --candidate-sha "$CANDIDATE_SHA" \
  --evidence "$EVIDENCE_DIR" --observed-at "$OBSERVED_AT" \
  --output governance-ledgers/fast-mr-ledger.json
python3 -m tools.ci_governance evaluate --repo-root . --profile full-qa \
  --environment ci --candidate-sha "$CANDIDATE_SHA" \
  --evidence "$EVIDENCE_DIR" --observed-at "$OBSERVED_AT" \
  --output governance-ledgers/full-qa-ledger.json
python3 -m tools.ci_governance evaluate --repo-root . --profile release \
  --environment ci --candidate-sha "$CANDIDATE_SHA" \
  --evidence "$EVIDENCE_DIR" --observed-at "$OBSERVED_AT" \
  --prior-ledger governance-ledgers/full-qa-ledger.json \
  --output governance-ledgers/release-ledger.json
```

## Honest scope

- Hosted GitHub Actions execution is `NOT_RUN` until the branch is pushed/approved;
  local YAML validation, wrapper validation and local entrypoint runs are component
  evidence only. `.github/workflows/plugin-ci.yml` and `.github/workflows/pages.yml`
  remain the existing authoritative lanes and are unchanged.
- `critical-invariants` and `contract-tests` now have real pytest producers;
  `independent-evidence` and `release-bom` are produced only by importing a genuine external
  reviewer bundle (never self-signed by CI), and `runtime-identity` / `release-route` run only
  on release intent and fail closed without real image/protection evidence. Missing evidence is
  `NOT_RUN`, never `PASS`.
- Existing baseline architecture findings and any failing pre-existing tests are
  surfaced in the ledger, not waived by this workflow. The policy thresholds and
  exclusions are read-only; V7-A04 did not weaken them.
- Local/CI gate `PASS` is not independent acceptance, merge approval, deployment
  approval, Stage verification or production qualification.
