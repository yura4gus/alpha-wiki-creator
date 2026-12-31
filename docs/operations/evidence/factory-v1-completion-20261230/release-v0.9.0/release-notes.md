# Alpha-Wiki v0.9.0

Agent Factory V1 hardening: runtime separation of duties, Temporal Agent Kit `0.17.0`,
deterministic cancellation and governance/release-smoke verification improvements.

## Highlights

- **Agent Factory V1 separation of duties** — new `TaskWorkflow` histories enforce
  independent reviewer/approver actor identity (`agent_id`/`session_id`/`run_id`, never role
  labels), exact 40-hex reviewed candidate SHA binding, V8 reviewer role validation with a real
  OpenCode reviewer session ID, single-use decision, invalidation on candidate change and
  `review_audit` / `approval_audit` receipt entries.
- **Deterministic replay and policy loading** — role policy is loaded via a workflow activity;
  new SoD behavior is gated by `workflow.patched` so pre-SoD histories replay unchanged.
- **Approval and launcher propagation** — `TaskApproval` and harness `approve_task` carry
  explicit `candidate_sha`/role/actor fields; coordinator schema regenerated with additive
  optional fields only; `launcher --approve-by` binds the reviewed candidate SHA and handles
  rejected decisions without crashing the follow loop.
- **Batch cancellation** — `cancel_batch` waits a bounded workflow result and requires
  `CANCELED` plus a matching durable receipt (`AD-04A`).
- **Temporal Agent Kit 0.17.0 and model routing** — Factory harness extra pinned to
  `temporal-agent-kit[ui]==0.17.0` (up from Agent Harness `0.11.0`), with policy-driven OpenCode
  model routing and required escalation reasons.
- **Coverage and CI evidence governance** — standard coverage.py Python subprocess collection
  and `coverage combine`; real `critical-invariants` and `contract-tests` pytest/JUnit evidence
  producers; strict verify-then-copy external review-bundle import (`tools/release_evidence.py`)
  so CI never self-signs independent evidence or release-candidate acceptance. Platform
  `governance:release` now runs only on `alphadev-release-*` tags (plugin `v*` tags use the
  plugin CI lane).
- **Release smoke integrity** — lifecycle smoke records package version, exact source commit
  SHA and clean-tree flag, adds clean wheel/sdist isolated venv smoke, and `release_audit`
  fails closed on stale smoke versions or invalid/non-ancestor source SHAs.

## Packages

- Alpha-Wiki plugin package: `alpha-wiki==0.9.0` (plugin surfaces `.claude-plugin` and
  `.codex-plugin` at `0.9.0`; marketplace metadata `0.9.0`).
- Optional Agent Factory package: `agent-factory==0.2.0` (`harness` extra pins
  `temporal-agent-kit[ui]==0.17.0`), Python `>=3.12`.

## Hosted CI verification

Both hosted `plugin-ci` workflows at exact release commit
`7fc1c346353644982741774a167e0af071635f12` completed **`success`** with all three jobs
(`test`, `openflowkit`, `factory`) passing on Python 3.12:

- Tag run ([`v0.9.0` push #52964460641](https://github.com/yura4gus/alpha-wiki-creator/actions/runs/52964460641)): `test` PASS, `openflowkit` PASS, `factory` PASS.
- Branch run ([push #52964448956](https://github.com/yura4gus/alpha-wiki-creator/actions/runs/52964448956)): `test` PASS, `openflowkit` PASS, `factory` PASS.

Per platform tag policy, the `v0.9.0` tag runs the plugin CI lane and does not trigger
platform `governance` release ledgers.

## Local verification

- Locked Python `3.12.13` (`uv sync --dev --locked` environment: `coverage 7.13.5`,
  `pytest 9.0.3`) full suite `pytest --cov=tools --cov=scripts --cov-report=term-missing`:
  **1585 passed, 2 skipped, 0 failed, 0 errors, exit 0** (`114` subtests passed; `2` skips are
  ephemeral evidence opt-ins). Tested code trees `tools/`, `scripts/` and `tests/` are identical
  to this release commit.
- Local full governance collect at `d0e4818` (identical `tools/`/`scripts/` trees): coverage
  receipt PASS `VERIFIED` — line **93.32%**, branch **87.16%**, changed lines **94.22%**, exclusions
  **0**; local `ci_governance` rehearsal: `fast-mr` **7/7 PASS**, `full-qa` **7/9 PASS** with
  `independent-evidence`/`release-bom` intentionally NOT signed by CI without external review.
- Factory offline suite on identical `factory/src` and `factory/tests` trees: **264 passed,
  16 skipped, 0 failed, exit 0** (`FACTORY_LIVE_*` flags unset).
- `tools.release_audit`: **READY** (`8` PASS, `0` WARN, `0` FAIL) with fresh version-bound
  lifecycle smoke; `claude plugin validate .`: **PASS**.
- Release wheels/sdists below were built from clean `git archive` export of tag commit
  `7fc1c346353644982741774a167e0af071635f12` and verified in fresh isolated Python 3.12 venvs
  (plugin `0.9.0`; factory base `0.2.0` without `temporal_agent_kit`; factory `[harness]` with
  `temporal-agent-kit==0.17.0`).

## Install

```bash
uv sync --dev
uv sync --project factory --extra harness   # optional Agent Kit coordinator/Console layer
```

Plugin users: see `README.md` Updating section (bump version required for plain `claude plugin update`).
Factory runbook: `factory/README.md`, `factory/HARNESS.md`; handoff: `factory/HANDOFF.md`.

## Artifacts

`SHA256SUMS.txt` covers both package distributions:

- `alpha_wiki-0.9.0-py3-none-any.whl`
- `alpha_wiki-0.9.0.tar.gz`
- `agent_factory-0.2.0-py3-none-any.whl`
- `agent_factory-0.2.0.tar.gz`
- `SHA256SUMS.txt`

## Scope notes

- This is an **R1 package release** (plugin + Factory packages). The Agent Factory package is
  optional and contains no provider HTTP SDK (models go through OpenCode).
- Temporal Agent Kit remains pre-1.0 and is pinned to `0.17.0`.
- **No Railway deployment or production runtime cutover was performed** for this package
  release (deployed pilot image remains unchanged). Harness² live acceptance, X-Plan writes and
  full operational acceptance (`CONTROLLED_OPERATIONAL_READY`) are outside this release and
  remain unverified/unperformed.
