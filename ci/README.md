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
`coverage combine`) and its canonical ownership overlay content hash is kept current in
`governance/canon-ownership.json`; it relies on the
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
- `full-qa` and `release` remain fail-closed until real independent-evidence,
  critical-invariants, contract-tests, release BOM, runtime identity and release-route
  evidence exist. Missing evidence is `NOT_RUN`, never `PASS`.
- Existing baseline architecture findings and any failing pre-existing tests are
  surfaced in the ledger, not waived by this workflow. The policy thresholds and
  exclusions are read-only; V7-A04 did not weaken them.
- Local/CI gate `PASS` is not independent acceptance, merge approval, deployment
  approval, Stage verification or production qualification.
