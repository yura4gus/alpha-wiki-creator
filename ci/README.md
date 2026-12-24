# CI Governance Activation (V6-A05)

`.github/workflows/governance.yml` is an additive GitHub Actions workflow that wires
the existing AD-03-CI governance gates into this repository without changing
`.github/workflows/plugin-ci.yml` or `.github/workflows/pages.yml` and without
adding a deployment job, environment, duplicate deployment route, secret or token.

## Logical jobs

| Job | Trigger | Profile | Ledger artifact |
|---|---|---|---|
| `collect-evidence` | all workflow events | creates exact-SHA evidence | `governance-evidence` |
| `governance-fast-mr` | `pull_request` | `fast-mr` | `governance-fast-mr-ledger` |
| `governance-full-qa` | `push` (`main`/tags), `schedule`, `workflow_dispatch` | `full-qa` | `governance-full-qa-ledger` |
| `governance-release` | version tags `v*` / `alphadev-release-*` | `release` | `governance-release-ledger` |

The workflow uses `tools/ci_governance.py` and existing validators (`tools/canon_registry.py`,
`tools/module_architecture.py`, `tools/architecture_governance.py`, `tools/data_boundaries.py`,
`tools/coverage_governance.py`). It mirrors `ci/governance-gates.gitlab-ci.yml`:
Fast MR selects impacted gates from the base-to-head diff, Full QA/Release evaluate
required gate sets, and Release reuses valid same-SHA prior ledger evidence only when
environment and input digests match.

## Local entrypoint

The collection and evaluation commands can be run locally with any Python 3.12
environment that has the locked dev dependencies installed (for this task an isolated
venv under the evidence directory was used, with existing local coverage.py supplied
read-only for measurement; no network install/global mutation):

```bash
# Native coverage + real validator receipts (evidence outside the repo):
python -m coverage run --branch --source=tools,scripts --omit='tests/*' -m pytest -q
python -m coverage json -o "$EVIDENCE_DIR/coverage.json"
python -m tools.coverage_governance --report "$EVIDENCE_DIR/coverage.json" \
  --project-id alpha-wiki-creator --repository-id alpha-wiki-creator \
  --source-sha "$CANDIDATE_SHA" --observed-at "$OBSERVED_AT" \
  --output "$EVIDENCE_DIR/coverage-receipt.json"

# Fast MR / Full QA / Release ledgers:
python3 -m tools.ci_governance evaluate --repo-root . --profile fast-mr \
  --environment ci --baseline-sha "$BASE_SHA" --candidate-sha "$CANDIDATE_SHA" \
  --evidence "$EVIDENCE_DIR" --output governance-ledgers/fast-mr-ledger.json
python3 -m tools.ci_governance evaluate --repo-root . --profile full-qa \
  --environment ci --candidate-sha "$CANDIDATE_SHA" \
  --evidence "$EVIDENCE_DIR" --output governance-ledgers/full-qa-ledger.json
python3 -m tools.ci_governance evaluate --repo-root . --profile release \
  --environment ci --candidate-sha "$CANDIDATE_SHA" \
  --evidence "$EVIDENCE_DIR" --output governance-ledgers/release-ledger.json
```

## Honest scope

- Hosted GitHub Actions execution is `NOT_RUN` until the branch is pushed/approved;
  local YAML validation and local entrypoint runs are component evidence only.
- `full-qa` and `release` remain fail-closed until real independent-evidence,
  critical-invariants, contract-tests, release BOM, runtime identity and release-route
  evidence exist. Missing evidence is `NOT_RUN`, never `PASS`.
- Existing baseline architecture findings and any failing pre-existing tests are
  surfaced in the ledger, not waived by this workflow.
