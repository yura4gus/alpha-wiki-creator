# Factory handoff — Agent Factory V1 / V8 completion candidate (2026-12-30)

- **From:** Outgoing coordinator session `ses_e20211640ffeItSuKOEpCZzBeU` (handoff
  confirmed 2026-12-30T18:27:21Z).
- **To:** Incoming controller session `ses_d5dc0ee22ffe0SXs9MZL2nBRgC` — single
  integration writer and single writer of shared canonical/backlog files for
  this track.
- **Status:** `NOT_ACCEPTED / RELEASE_ADMISSION_NOT_GRANTED`;
  `CONTROLLED_OPERATIONAL_READY = false`.
- **Plan and review evidence (this branch, durable):**
  - `docs/operations/evidence/factory-v1-completion-20261230/subagent-dispatch-plan.json`
  - `docs/operations/evidence/factory-v1-completion-20261230/controller-review.json`
  - `docs/operations/evidence/v8-checkpoint2/` (outgoing dirty docs and untracked
    receipts preserved byte-identically in commit `26c237ab4f355722a6a42757a002380050ec56ae`).
- Private Railway IDs, API keys and credentials live in the private operator
  record (`~/.config/alpha-wiki-factory/`, Keychain), never in this repository.

## 1. Three distinct release states (never conflate)

| Level / state | Meaning | Current verified state |
|---|---|---|
| Historical source release `v0.8.2` | Plugin + `agent_factory` package source released in GitHub release `v0.8.2` (`dc9f768`, PRs #3/#4/#5/#6 merged; assets: plugin wheel/tar, `agent_factory-0.1.0` wheel/tar, `SHA256SUMS.txt`) | Released 2026-11-24. P1/P2 deferrals (`FACT-007..009`, cmux, full browser UI) were non-blocking then. Does **not** include V8 Kit 0.17/routing/SoD work. |
| **R1** — installable package/plugin release | Versioned, reproducibly built plugin + Factory wheel/sdist artifacts with fresh version-bound smoke, metadata, BOM and CI pass at exact SHA | **NOT RELEASED** for current candidate. `pyproject.toml` still `0.8.2` (`README.md` still says `v0.8.1`); `factory/pyproject.toml` still `0.1.0` despite Kit `0.17.0`, routing and SoD changes. |
| **R2** — deployed runtime verification at exact source SHA | Existing Railway control plane running image built from candidate SHA with verified Temporal queues, typed API lifecycle and restart/no-duplicate receipts | **STALE PILOT IMAGE**: Railway `agent-factory-harness` and `agent-factory-runtime` run `SUCCESS` (1/1) from source `4a7d018` (Kit 0.11 era). Pollers `factory-code` 1/1, `factory-coordinator` 1/1, `session-manager` 1/1; `agent-kit-registry` 0/0; `bsc-batch` 0 Railway pollers (intended on Railway; external compute owns it — `factory/RAILWAY.md`); `GET /api/agents` 200. |
| **R3** — independent operational/product acceptance | Independent review, Harness² live verification, accepted real X2B/4Prime tasks, QUAL/longitudinal gates, knowledge feedback | **`NOT_ACCEPTED`**. `CONTROLLED_OPERATIONAL_READY` stays `false`. Checkpoint-1 review (`independent-review-checkpoint1.json` at `f63cb71` + `$defs` fix `a2b4bd7`) is `ACCEPTED_FOR_CHECKPOINT`, explicitly **not** release acceptance. |

R1 or R2 completion never implies R3. `UNKNOWN` is not zero; `NOT_RUN` is not PASS;
CI pass or merge is not acceptance.

## 2. Ownership, handoff and non-negotiable boundaries

- **Single writer:** incoming controller `ses_d5dc0ee22ffe0SXs9MZL2nBRgC` owns
  integration and shared docs (`ENGINEERING_BACKLOG.md`, `EVIDENCE_INDEX.json`,
  `READINESS_GATES.md`, `wave-a-dispatch.json`, roadmap/canonical docs).
- Outgoing coordinator `ses_e20211640ffeItSuKOEpCZzBeU` committed to no
  cherry-picks/merges/shared-doc edits at 18:27:21Z. The user subsequently asked
  that session to `возобнови агентов`; it resumed AD-03B, AD-03C, AD-03D and AD-06
  in their **existing** sessions/worktrees. Those children belong to the outgoing
  session's subagent tree, so completion notifications go to that session; it was
  instructed (queued, non-interrupting) only to report terminal child inventory
  and remain idle. Controller must cross-check `session_message`/`session_part`,
  OS processes and worktree mtimes because `session_v2.idle_outcome` and `job`
  rows lag subagent resumes.
- Shared checkout `/Users/yuragus/Documents/GitLab/alpha-wiki-creator` is on
  `codex/v8-operational-recovery-20261228` (`efa2b3f`, 4 commits ahead of
  `origin` `2d94ce0`, unpushed) and remains dirty with outgoing files. Do **not**
  reset, stash, revert or overwrite it. Integration is assembled in clean
  isolated worktree `factory-v1-integration-worktree` on branch
  `codex/factory-v1-wave-a-integration-20261230`.
- **Authorities:** X-Plan/ITSPlan = sole task/backlog authority (read-only auth
  verified with `x-api-key` on API 2.2.0; 4 projects `DB/H2REC/TD/X2B`; **zero
  writes**). Agent Factory = AgentID/assignment. Temporal = durable workflow
  state. Git/GitHub CI = code/pipeline evidence. Alpha-Wiki = memory. Harness² =
  independent verification only (never execution). No second task/backlog or
  analytics DB is created.
- **Owner gates (explicit GO required):** any `git push`, PR merge, tag/release
  publication, Railway build/push/redeploy, live DB migration or X-Plan write.
  Never copy tokens/private keys between machines; iMac credential-copy evidence
  remains `SUPERSEDED / NOT_ACCEPTED`.

## 3. Wave A task state at handoff (2026-12-30 ~18:46Z)

| ID | Backlog row | Session | Branch / commit | State and notes |
|---|---|---|---|---|
| AD-04A | `AD-04A-FACTORY-CANCEL` | `ses_d385d8624ffeDmqnC117Nlr0Je` | `3c1d884` → integrated `efa2b3f` | Done. `cancel_batch` waits bounded result and verifies `CANCELED` + receipt. PR #10 plugin-ci failure addressed locally, unpushed. |
| AD-04B | `AD-04B-SOD-ENFORCEMENT` | `ses_d385d8623ffeZm4vZxz3Su8LXa` | `882d14a` (base `2d94ce0`) → cherry-picked `d32e498` on integration branch | Child finished clean (`72 passed, 1 skipped`, harness integration 1 passed). Controller review found 6 residual SoD/determinism/launcher/harness gaps → follow-up `AD-04B-2` dispatched (see below). |
| AD-01A | `AD-01A-OWNERSHIP` | `ses_d385d847dffelpWTx238fDMjS4` | integrated `624cfbe` | Done. `agents/**` + V8 artifacts mapped; canon overlay updated. |
| AD-03A | `AD-03A-COVERAGE-MEASURE` | `ses_d385d847dffd9fmAjTKfsX0mcL` | integrated `6f4b269` | Done. Baseline at `98154928` line 83.48% / branch 74.15% (2 old exclusions, FAIL honest); subprocess experiment gains documented. |
| AD-03B | `AD-03B-COVERAGE-WAVE2` | resumed `ses_d37d63738ffewbmBFpTztvtSPH` | `1ec5d2d` (base `2d94ce0`) | Finished 18:41Z `succeeded`, clean. 4 new test files only (+5730 lines); focused scripts 70.15→95.23% line, 60.83→88.89% branch in-process; 152 passed focused. Cherry-picked to integration `86119f6`; controller verification running. |
| AD-03C | `AD-03C-COVERAGE-WAVE2` | resumed `ses_d37d63738ffd1BqwEpEei0WeFM` | `9ed9c27` (base `2d94ce0`) and still active at 18:45Z | Do not cherry-pick while session active; collect final commit SHA after idle. 4 new test files (`test_ad03c_wave2_*.py`) so far. |
| AD-03D | `AD-03D` (subprocess coverage row tracked in `wave-a-dispatch.json`) | resumed `ses_d37d63733ffePvsa1Vmeoil9vq` | `c3e6fc1` (base `6f4b269`), full-coverage run in progress | Full `coverage.py` subprocess (`COVERAGE_PROCESS_START` + `sitecustomize` + `parallel=True` + `combine`) collection running (`pytest.log` progressing). Queued controller note warns `ad03d-before-c3e6fc1` ran in branch worktree (not clean base `6f4b269`); clean base/after worktrees required for honest delta. Also touches `governance/canon-ownership.json` (`content_sha256` for `governance.yml`) — reconcile with AD-01A. |
| AD-06 env | `AD-06A/06B-BENCH-ENV` | resumed `ses_d37d63732ffe1uRbbb35FQ7jYn` | worktrees only, no commits | Completed 18:37Z. 4 worktrees clean, `node_modules` lockfile-verified: X2B `37b5c771897865d369301c026f1ed98dfb97d7e5`, 4Prime `65a5fb24...` (see full SHA in AD-06 report). Baseline tests PASS; `CARD_ISSUANCE` currently excluded → 404 `ORDER_NOT_FOUND` confirmed on X2B baseline. 0 model runs executed. Report: `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v8-checkpoint2-ad06-report.json` (copy durable summary into evidence before temp cleanup). |
| AD-07A | `AD-07A-XPLAN-RECONCILE` | `ses_d385d823fffe183Df4x8NOUzAT` | integrated `4dad572` | Done. 9 pagination tests; 64 X2B issues classified; X2B-69 Done/`GATE_PENDING`; 0 writes. |
| AD-08A | `AD-08A-INDEPENDENT-QA` | not started (new independent session required) | must target final integrated candidate SHA | Planned after Wave A commits + P0 fixes; must be distinct from implementers. |

### Provider quota interruption note
At 18:33–18:34Z AD-03B/03C/03D/AD-06 failed with `OpenCode Go weekly usage limit
reached` on `deepseek-v4.1-flash`. After the user's resume request they ran again
(assistant messages show a different `credentialID` and continued progress).
Before any large parallel fan-out, confirm quota/credential policy (`OD-7`).

## 4. Release blockers and structural gaps (verified in code)

1. **Hosted CI at `2d94ce0` (PR #10 draft, unpushed local ahead 4):**
   - Push plugin-ci run `52777405910` PASS; PR plugin-ci run `52777411665` FAIL
     only Factory cancellation (fixed at `efa2b3f`, unpushed/unrerun).
   - Governance Fast-MR run `52777411737`: 6/7 PASS including hosted
     `contract-compatibility` PASS (70 additive / 0 breaking, `d433f67`) and
     `database-migration` PASS; **coverage FAIL** at
     `line 70.55% / branch 63.50% / changed 68.84%` vs policy `80 / 75 / 90`
     (deficits on hosted denominators: 4306 lines, 2514 branches, 8599 changed
     lines), exclusions 0 PASS. `full-qa` and `release` were skipped on PR.
   - `test_workflows.py::test_three_concurrent_tasks_with_disjoint_ownership`
     (`elapsed < 9.0`) flaked twice on clean `efa2b3f` under concurrent full
     coverage load (9.41s, 11.19s), then passed on `d32e498` (`19 passed, 1 skipped`
     with `test_harness_integration.py`, 77.2s). Do not weaken the bound; verify
     on a quiet runner and consider separate load-flake follow-up if it recurs.
2. **Governance Full-QA / Release ledgers (`tools/ci_governance.py`, `.github/workflows/governance.yml`):**
   - `FULL_QA_REQUIRED` (9): `canon-contracts`, `architecture-dependency`,
     `module-boundary`, `database-migration` and `full-coverage` **already have
     producers** in `collect-evidence` (`canon.json` maps `operation=validate` to
     `canon-contracts` + `contract-schema`; `architecture.json`, `module.json`,
     `data-boundaries.json`, `coverage-receipt.json` schema
     `alphadev.coverage-receipt/1` matches `full-coverage` once tests/coverage PASS).
   - Missing **real** Full-QA producers: `critical-invariants`
     (`alphadev.ci-evidence/1` `gate_id=critical-invariants`, non-empty all-PASS
     `checks`), `contract-tests` (`gate_id=contract-tests`, non-empty PASS
     `checks`), `independent-evidence` (`independent=true` + non-empty `reviewer`
     — **must come from a genuine independent reviewer, never self-generated by
     CI**), and `release-bom` (`alphadev.release-bom-validation/1` with
     `mode="release_candidate"`, `status="PASS"`, `verdict="RELEASE_CANDIDATE_VALID"`,
     `acceptance_status="PASS"`, `source_sha == candidate`).
   - `RELEASE_REQUIRED` adds 3 gates on top of Full-QA: `schema-compatibility`
     (already mapped from `canon_registry diff-repo` `operation="diff"`, needs
     `baseline_sha`), `runtime-identity` (`alphadev.ci-evidence/1`,
     `details.runtime_identity.image` + sha256 `digest` of a **real** built image
     bound to candidate SHA) and `release-route` (`details.release_route.route`,
     `authorized=true`, `protected=true`, `duplicate_deployment_route=false`).
   - **Timestamp/digest traps:** `_evaluate_artifact` fails `EVIDENCE_TIMESTAMP_FUTURE`
     when a receipt's `observed_at_utc` is later than ledger `--observed-at`
     (`observed-at.txt`), fails `EVIDENCE_STALE` past `max_age` (default 86400s),
     fails `EVIDENCE_SHA_MISMATCH` / `BASELINE_SHA_MISMATCH`, and checks
     `input_digest` **only if present** in `ci-evidence` (omit optional
     `input_digest` unless computed with `ci_governance` exact gate inputs).
     Update `observed-at.txt` **after** all producer steps finish. `environment`
     is `ci` in workflow; omit or set compatible `environment` on receipts.
   - **Self-referential BOM trap:** `release_bom validate` binds receipt
     `source_sha` to `--source-sha` or `git HEAD`, and never compares it to
     `bom.candidate_sha` (`ci_governance` also does not cross-check them). Build
     release BOM **in CI at exact checkout `github.sha`** with
     `bom.candidate_sha == github.sha`, `--source-sha "$CANDIDATE_SHA"` (omit
     `--repo-root` or keep HEAD == candidate), and add validator cross-check
     `candidate_sha == source_sha` hardening with tests (never weaken checks).
   - `governance-full-qa` runs on non-PR `push` (therefore also on tag push);
     `governance-release` runs on tag push `v*` / `alphadev-release-*` and needs
     a real Full-QA pass in the same run (or valid `--prior-ledger` matching
     input digest, environment and freshness).

3. **Release BOM `release_candidate` preconditions (`tools/release_bom.py`):**
   - All 11 `CANONICAL_COMPONENTS` required with pinned semver `version`, exact
     40-hex `git_sha`, `sha256:<64hex>` `artifact_digest`, `dependencies`, and
     `--artifact-root` verification (otherwise `ARTIFACT_VERIFICATION_NOT_RUN`
     WARN — supply `--artifact-root` and real durable artifact files so
     `artifact_verification` is real).
   - `compatibility.integration_receipt.status == "PASS"` bound to exact
     `candidate_sha` and all 11 `component_shas` matching BOM `git_sha`s.
   - `acceptance.status == "PASS"` with non-empty `evidence_refs` — must point to
     a **real independent reviewer PASS receipt** for that exact SHA.
   - Current committed BOM (`release/release-bom.candidate.json`) is draft
     `alphadev-v8-local-candidate-2026.12.28` at old `candidate_sha 8f81e15`,
     `DRAFT_VALID` only, `integration_receipt` `UNKNOWN` (`PARTIAL` integration
     receipt), `acceptance` `NOT_RUN`, `agent_factory` component test ran only 1
     test, 7/11 components co-located with `NOT_RUN` tests, artifacts bound to an
     ephemeral temp path. Cannot be reused for current SHA.

4. **Factory SoD / runtime residuals (`AD-04B` → `AD-04B-2` in progress):**
   - Session `ses_d37bce46cffeV1Bh28rbRYgcdb`, worktree `ad04b2-sod-hardening`,
     base `d32e498`. Fixes role-in-actor-keys confusion, V8 reviewer adapter-label
     fail-open + missing structured reviewer session identity from
     `opencode_review`, missing implementer identity fail-open, mutable
     `load_role_policy` filesystem read inside workflow (move to activity for
     deterministic replay), `launcher.py --approve-by` missing-SHA crash loop,
     and `TaskApproval`/`approve_task`/`acceptance_remote.py` propagation.
   - `agents/roles.json` `role_library` permissions use `"review"` (no role has
     `"approve"` key even though `separation_of_duties` lists `action: "approve"`);
     do not silently rewrite schema — track as policy-contract note.

5. **Package/version/smoke gaps (`tools/release_audit.py`, `docs/docs-publishing.md`):**
   - `pyproject.toml` `0.8.2` vs `README.md` `v0.8.1`; `CHANGELOG.md` `[Unreleased]`
     contains old pilot bullets and no candidate version section; plugin
     manifests/marketplace versions must stay in sync (verify all plugin
     manifest files before bump).
   - `factory/pyproject.toml` `0.1.0` stale; `factory/RELEASE.md` still describes
     `v0.8.2`.
   - Latest smoke doc is dated `2026-09-10` with `0.6.0` header; `release_audit`
     can return READY without proving a fresh version-bound candidate smoke.
     Require fresh clean-install wheel/sdist smoke recording exact version,
     wheel/sdist SHA-256 and exit code 0 (`claude plugin validate` where
     applicable) and `factory` wheel/sdist import/CLI smoke.
   - `tools/release_policy.py` code default `SUPPORTED_DATABASE_REVISIONS = (2,)`
     is correct; module docstring still mentions `(44, 45)` — fix docstring only.

6. **Remote acceptance scope vs owner deferrals (`factory/acceptance.py`):**
   - Historical 16 remote gates (`factory/ACCEPTANCE-PR-PLAN.md`,
     `factory/REMOTE-ACCEPTANCE.md`) include BSC canary gates while owner
     direction defers BSC and `rx-back`. Never edit `agent_factory.acceptance`
     evaluator rules to bypass this. Obtain explicit owner release-target
     applicability decision (`OD-1`) and record which gates are in scope vs
     formally excluded by owner waiver (scoped, versioned, time-bounded
     exception per Governance Rule 28 — evaluator itself stays unchanged).

7. **iMac execution node (`DE-01..08`):**
   - Latest rollout-readiness probe (2026-12-30): SSH PASS via validated
     `alphadev-imac` wrapper only (direct `ssh`/`scp` denied), direct executor
     ready, Codex logged in, OpenCode reported authenticated (1 integration),
     heartbeat present; Temporal worker tmux absent; user notes subscription
     quota exhausted. Model capacity must be proven by a bounded live task, never
     assumed; no credential copying.

## 5. Historical 2026-11-25 pilot items — preserved dispositions

- **Completed then (still true at `4a7d018` pilot scope):** private Railway
  `agent-factory-runtime` + `agent-factory-harness` (no public domains,
  persistent `/data`, restart `ALWAYS`); `factory-code`/`factory-coordinator`
  pollers; frozen-manifest `BatchWorkflow` with checkpoints/DQ/duplicate/crash
  recovery; paid OpenCode review + JSON token/cost telemetry; remote coding task
  `task-railway-final-20261124T225707Z` reached `PR_OPEN` with `APPROVE` and
  approval; BSC read-only job on external `bsc-batch` passed 25/25 DQ checks and
  restart preserved progress; snapshot-fed read-only ITSPlan adapter.
- **ITSPlan 401 / invisible project (then) → superseded for X2B read:** now
  `AUTHENTICATED_READ_ONLY_VERIFIED` with `x-api-key` (wrong Bearer scheme 401s);
  4Prime X-Plan project still absent; writes still disabled and unauthorized.
- **BSC canary #2 `BLOCKED_BY_VERIFIED_DEPENDENCY` (`MISSING-1..6`, `BSC_V1 = NO`):**
  still open/deferred under owner restriction (`rx-back` not restored); Railway
  `bsc-batch` pollers intentionally 0. Needs `OD-1` scope ruling.
- **Console has no public auth → keep private/domainless** (unchanged policy).
- **Railway pilot no hard cgroup CPU/RAM limit (1 replica + bounded activities):**
  still applies; do not size based on cgroup assumptions.
- **Real `gh` PR path on authorized sandbox repo:** not re-proven at current SHA
  (`PR_OPEN` local evidence used local git PR adapter unless `pr_backend=gh` with
  authorized sandbox is run).
- **cmux:** remains manual/deferred.
- **Contracts unchanged:** `TaskWorkflow` owns coding execution/review/approval/PR;
  `BatchWorkflow` owns deterministic units and never calls a model; X-Plan writes
  disabled by default (`xplan` dry-run only unless separately authorized); one
  task = one worktree; one unit = one checkpoint fence; no provider HTTP client in
  Factory (all models via OpenCode); no private host/IP/credential in repo.
- **Risks carried forward:** Harness/Agent Kit pre-1.0 (now `0.17.0`); old Temporal
  pollers linger ~5 minutes after redeploy (and legacy `session-manager` workflow
  pollers must be drained/migrated to `AgentKitRegistry`); Temporal Cloud API key
  rotation required on expiry via private env file; macOS cannot enforce
  `RLIMIT_AS` (Linux external compute can); plugin `update` caches by version
  string — every plugin release **must** bump `version` (README release rule).

## 6. Execution sequence to release (summary — machine details in dispatch JSON)

1. **Finish Wave A in isolated worktrees (no push):** collect terminal clean
   commits from AD-03C and AD-03D; finish `AD-04B-2`; integrate sequentially into
   `codex/factory-v1-wave-a-integration-20261230` (`factory-v1-integration-worktree`)
   with tests per cherry-pick. Preserve `26c237a` docs snapshot and update backlog,
   evidence index, readiness gates and `wave-a-dispatch.json` single-writer only
   in Git (leave shared checkout dirty files untouched until explicit owner
   reconciliation).
2. **Wave B (P0 local/CI closure on integration SHA):**
   - Measure merged full coverage (with AD-03D subprocess integration) on a clean
     quiet worktree; dispatch bounded coverage wave 3 on top uncovered modules
     only if `80/75/90` not met; never add exclusions or weaken thresholds.
   - Implement Full-QA/Release real evidence producers (`AD-03-FULLQA-PRODUCERS`)
     after AD-03D merges (owns `.github/workflows/governance.yml` and
     `scripts/run_governance_local.sh` then, plus a new producer module + tests).
     `independent-evidence` and release acceptance must be imported from genuine
     external independent review, never self-signed by CI.
   - Version bump (`OD-2`) + fresh version-bound smoke + reproducible Factory and
     plugin wheel/sdist builds + `release_audit` + `claude plugin validate` +
     `tools/release_policy.py` docstring cleanup (`AD-03-PKG-RELEASE`).
3. **Wave C (release candidate assembly and independent review):**
   - Clean rebuild of integration artifacts + real 11-component test matrix and
     integration receipt (`PASS` only if real tests PASS on exact SHA; co-located
     components tested from monorepo and labelled co-located honestly).
   - `AD-08A-INDEPENDENT-QA` independent reviewer session on exact candidate SHA
     (new session, not an implementer; runs SoD negative controls, verifies merge
     identity, coverage/BOM/CI receipts). Any subsequent code change invalidates
     review and requires re-review.
   - After genuine independent PASS + integration PASS, generate
     `release_candidate` BOM in CI/build workspace at exact candidate SHA and
     validate (`RELEASE_CANDIDATE_VALID`, `acceptance_status=PASS`, artifact-root
     digest checks run); produce `independent-evidence` and `release-bom` receipts
     from those real artifacts for Full-QA/release ledgers.
   - Non-PR branch push (`OD-3`) to exercise hosted `governance-full-qa` before any
     release tag; tag/release only with explicit `OD-3` GO.
4. **Wave D (R2 Railway runtime rollout — owner-gated `OD-4`):**
   - Rebuild/redeploy **existing** `agent-factory-runtime` and
     `agent-factory-harness` only from merged candidate SHA; keep Console private;
     preserve previous image `4a7d018` rollback path.
   - Drain/migrate `session-manager` → `AgentKitRegistry`; verify pollers
     (`factory-code` 1/1, `factory-coordinator` 1/1, `agent-kit-registry` present,
     Railway `bsc-batch` 0); capture image digest + source SHA for
     `runtime-identity` receipt (only after real image exists).
   - Typed submit/status/approve/cancel/receipt E2E on exact SHA; worker restart
     without duplicate effects; SoD negative control on live API (self-approval
     and wrong-SHA rejected); X-Plan dry-run binding only.
5. **Wave E (R3 independent operational acceptance — owner-gated `OD-5`, `OD-6`):**
   - Supply scoped Vault identity for Harness² live auth (`AW-06`), live read-only
     DSN if required, benchmark model-run budget authorization (`AD-06-QUAL`
     X2B S10-17 and 4Prime 4P-B Native vs AlphaDev arms on prepared clean
     worktrees — environment is ready, model runs 0 so far), and explicit X-Plan
     mapping/write approval if tasks must be recorded in X-Plan.
   - Run real accepted X2B/4Prime tasks with independent review/Harness²
     acceptance, then knowledge feedback via Document Worker (`AW-13`), telemetry
     correlation (`AD-07-DATA`), QUAL and longitudinal requirements, and record
     release readiness decision in `READINESS_GATES.md` / X-Plan (with approved
     write auth). Only then may `CONTROLLED_OPERATIONAL_READY` change.
