# V7-A10 — Independent Service Integration & Efficiency Qualification

- **Task:** V7-A10 Independent Service Integration & Efficiency Qualification
- **Independent agent:** V7-A10 (read-only independent QA; separate from V6/V7 implementation authors)
- **Worktree / branch:** `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v7-a10-independent-qa-20261224` / `codex/v7-a10-independent-qa-20261224`
- **Evaluated base HEAD:** `9e16934e7352be05a6cbf9a85d24c055b5b79e87` (`test: reconcile final harness expectations with V6 release candidate and manifest`), tree `09a94e8646c855f7ebcde1bad9051d5fc87fd566`; clean worktree (`dirty_entry_count=0`). This report is a new docs-only commit on top of the evaluated base; no existing implementation, tests, contracts, policies, canonical docs, backlog, gates or evidence index was modified.
- **Mode:** read-only local verification; no network, credentials, live APIs/DB/Railway/Temporal/X-Plan/GitLab/Harness² calls, no remote pushes/deploys, no live/Stage/Production writes. Only prior read-only live evidence receipts were hash-verified locally.
- **Sanitized evidence root:** `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v7-a10-independent-qualification-evidence-20261224/`
- **Deterministic receipt timestamp:** `2026-12-24T00:00:00Z` for harness/CI/reconcile tools; console `as_of` is derived from evaluated HEAD commit time (`2026-12-24T14:13:17Z`). Live status evidence is historical V6-A04/A09 (not re-probed).
- **Environment:** offline Python 3.12.13 venv (`/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v6-a05-coverage-ci-evidence-20261224/venv312/bin/python`; pytest 9.2.0, PyYAML 6.0.5, click 8.5.1, coverage 7.13.4), Node v25.6.1, Chrome 159.0.8154.113, PostgreSQL 15.17 (Homebrew). No packages installed.

## 0. Final verdict (derived from evidence)

| Field | Result |
|---|---|
| **Independent final verdict** | **`NOT_QUALIFIED`** — local governance/architecture component controls PASS, but full engineering/platform/operational qualification **NOT ACHIEVED** (governance `INSUFFICIENT_EVIDENCE`; architecture `ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED`) |
| **Governance 48-check rerun (fresh at HEAD)** | **`NOT_QUALIFIED / LOCAL_GOVERNANCE_COMPONENTS_PASS / FULL_ENGINEERING_QUALIFICATION_INSUFFICIENT_EVIDENCE`**; **39 PASS / 1 FAIL / 1 PARTIAL / 5 NOT_RUN / 1 UNKNOWN / 1 BLOCKED**; **43/43 negative controls rejected**; 9 blockers; receipt sha256 `4231d51f447ac2f34267ecbaf10c210b058d82b5d0194234be8103ddbcb9c9a0` |
| **Architecture 41-check rerun (fresh at HEAD)** | **`NOT_QUALIFIED / LOCAL_GOVERNANCE_COMPONENT_PASS / ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED`**; **33 PASS / 0 FAIL / 2 PARTIAL / 4 NOT_RUN / 1 UNKNOWN / 1 BLOCKED**; **23/23 negative controls rejected**; 7 blockers; receipt sha256 `8609c0069b42a49440263f6f21050c18bcaa6b3d1131dd651d3a6c7f61c0f868` |
| **E2E-01…E2E-12** | **0 integrated live E2E PASS**; 10 local-only `PARTIAL` (component/fixture PASS, live NOT_RUN/BLOCKED), 1 `BLOCKED` (E2E-09 runtime), 1 `NOT_RUN` (E2E-10 optional-tool fallback drill) |
| **Runtime recovery** | **`BLOCKED_OWNER_ACTION_REQUIRED` / `BLOCKED_EX02`** — prior live read-only receipt verified (`4c2911f9…` file, `fd79aaca…` canonical receipt); all 4 Temporal queues 0 pollers; Railway runtime CRASHED/harness restart-loop on stale expired container key; Harness² SSH/Vault blocked; recovery NOT_RUN |
| **Context continuity** | Local component/fixture PASS (44 tests incl. compaction/handoff/resume/acceptance-bypass/real-repo; real delta `75509bf→9e16934` STALE/invalidation receipt); live runtime/Temporal handoff NOT_RUN; QUAL-07/08/09 NOT_RUN |
| **Efficiency benchmark (X2B-69)** | Recomputed n=1 screening only: quality lead **B**, resource lead **A**, overall provider decision **`INSUFFICIENT_EVIDENCE`**; provider cost **UNKNOWN** (stored 0 not actual); **no comparable accepted-task efficiency improvement proven**; all savings/superiority/$0-cost claims rejected |
| **Console** | Local `PASS` (18 tests + telemetry suite; deterministic collect-local `1f192ebe…`; schema 0 errors; source links resolve; desktop/mobile Chrome QA + 10 PNGs; no scoring/leaderboard); live APIs `UNKNOWN/NOT_RUN`; mixed stale data + stale V4 blocker rows finding |
| **Release candidate** | `alphadev-v6-a11-local-candidate-2026.12.24`; source `53e20de9…` (13 commits behind evaluated HEAD), platform candidate `87917eef…`; BOM sha256 `e2008f85…`; integration receipt sha256 `33557691…`; **BOM validator `FAIL / REJECTED`** sole `INCOMPATIBLE_DATABASE_REVISION`; artifact verification 11/11 PASS; **admission `LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED`** |
| **Release admission** | **NOT GRANTED** |
| **`CONTROLLED_OPERATIONAL_READY`** | **NOT ACHIEVED** |

`UNKNOWN`, `NOT_RUN`, `PARTIAL`, `STALE`, `BLOCKED` and `FAIL` are preserved as such; local component/fixture PASS is not integrated/live E2E PASS, platform qualification, release admission or production readiness.

## 1. Baseline preservation and platform candidate identity

### 1.1 Baseline identity (PASS)

- Branch `codex/v7-a10-independent-qa-20261224`, HEAD `9e16934e7352be05a6cbf9a85d24c055b5b79e87`, tree `09a94e8646c855f7ebcde1bad9051d5fc87fd566`, clean worktree. No base file modified by V7-A10; only this new report is added.
- Architecture harness preservation: 71/71 baseline test files at base preserved, 96 test files at HEAD, 0 changed/missing, dirty entries 0, all required commits present/ancestors, foundation test modules present.
- Key evaluated-base file hashes: `release/release-bom.candidate.json` `e2008f850d3e6a5c02164bd72228acc09190a668c58196595bb03295f3b63fed`; `release/integration-receipt.json` `335576916a8aaf46d6a1417bfcb05b6ac84f8e33df9068cb939dfefd5c454959`; `release/candidate-manifest.json` `57146ccd2341eafdba786eb34e814d41a1076d72c9d654de731e2618337c09e5`; `AGENTS.md` `5b079aeb…`; `architecture/module-boundaries.json` `800aa174…`; `architecture/dependency-baseline.json` `713b532f…`; `architecture/solid-policy.json` `d27e8321…`; `governance/canon-ownership.json` `02c5eb17…`; `tools/governance_qualification.py` `dc3d7800…`; `tools/architecture_qualification.py` `fabf841b…` (full list: `git/key-file-sha256.txt`).
- Local tests re-executed read-only at HEAD: **370 passed, 42 subtests passed** across X-Plan/context/canon/SQL/CI/qualification-harness/release-BOM/console-data/document-worker suites (plus factory adapter 6 passed / 1 env-failed on missing `temporalio`, factory pytest collection rc=4 due missing `temporalio`).

### 1.2 Platform candidate identity (V6-A11 local candidate; not admitted)

| Field | Value |
|---|---|
| Release ID | `alphadev-v6-a11-local-candidate-2026.12.24` |
| BOM source SHA | `53e20de9f85f3313f8a805ceca89bd032d95464f` (ancestor of evaluated HEAD, **13 commits behind** `9e16934…`) |
| Platform candidate SHA | `87917eef51ebf3bcab28ffc366002a55d54098f5` |
| BOM sha256 | `e2008f850d3e6a5c02164bd72228acc09190a668c58196595bb03295f3b63fed` |
| Integration receipt sha256 | `335576916a8aaf46d6a1417bfcb05b6ac84f8e33df9068cb939dfefd5c454959` |
| Candidate manifest sha256 | `57146ccd2341eafdba786eb34e814d41a1076d72c9d654de731e2618337c09e5` |
| Schema validation (independent, Draft 2020-12) | candidate BOM vs `contracts/release-bom.schema.json`: **0 errors**; integration receipt vs `contracts/platform-integration.schema.json`: **0 errors** |
| BOM validator (`--mode draft --artifact-root <V6-A11 artifacts> --source-sha 53e20de…`) | **`status=FAIL`, `verdict=REJECTED`, `acceptance_status=NOT_RUN`**; sole finding `INCOMPATIBLE_DATABASE_REVISION` (`database_revision 2 is outside supported matrix [44, 45]`); artifact verification **11/11 PASS** |
| Independent artifact digest recomputation | **11/11** rebuilt/candidate artifact sha256 values match BOM component digests |
| Extracted candidates (4) | `contracts` `047b09df…`, `governance` `4f13648e…`, `agent_factory` `4720ebbc…`, `platform` `87917eef…`; each clean, 0 remotes, single `candidate/*` ref, `git fsck --strict` 0 errors, HEAD matches BOM (`integration/extracted-candidate-hygiene.txt`) |
| Co-located components (7) | `core`, `context`, `knowledge`, `quality`, `analytics`, `console`, `integrations` — source slices at `53e20de…`, not independent repos/artifacts |
| Integration receipt | `status=PARTIAL`, `verdict=LOCAL_CANDIDATE_ASSEMBLED`, `admission_decision=LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED`; reproducibility two rebuilds identical; 13 NOT_RUN items; claims all false (`remote_repository_created`, `remote_push_performed`, `package_published`, `platform_release_qualified`, `production_ready`) |
| Evidence | `e2e/e2e-11-bom-validation.json`, `e2e/e2e-11-release-schema-validation.txt`, `integration/extracted-candidate-hygiene.txt`, `git/key-file-sha256.txt` |

## 2. Required service integration matrix

Full machine receipt: `integration/service-integration-matrix.json`. Local vs live distinction is explicit; no live external service was queried by V7-A10.

| Service | Verified status | Evidence / key commands & SHAs | Owner blockers |
|---|---|---|---|
| **Agent Factory / runtime** | Local component PASS / **live BLOCKED (EX-02)** | Factory candidate `4720ebbc…`; adapter tests 6 pass / 1 env-fail (`temporalio` missing), full collection rc=4; local context/factory tests 44 pass; runtime deployment CRASHED per verified V6-A04 receipt (`4c2911f9…`/`fd79aaca…`) | Owner-authorized Railway redeploy/rebuild, stale expired container Temporal key, source SHA metadata mismatch, offline deps missing; full harness/Temporal tests NOT_RUN |
| **Temporal queues** | **BLOCKED — 0 pollers** | Prior read-only probe verified by hash: `factory-code`, `factory-coordinator`, `session-manager`, `bsc-batch` workflow+activity `poller_count=0`, backlog 0 (2026-12-24T11:30Z); local CLI 1.10.1 | Restore pollers >0; live workflow recovery/idempotency NOT_RUN; AW-02/G13 BLOCKED |
| **Railway** | **BLOCKED_OWNER_ACTION_REQUIRED** (pilot runtime CRASHED / harness restart-loop) | Prior read-only probe: deployments from 2026-11-24, container env expired key `exp 2026-12-15` vs service variable active `exp 2027-03-23`, billing PRO not blocker, no mutations; CLI 5.90.2 | Owner GO for same-image redeploy/rebuild; provenance alignment; no production env touched |
| **Harness²** | **BLOCKED_AUTH** (`SSH_TRANSPORT_UNAVAILABLE`, Vault identity BLOCKED); offline profile check exit 0 | Prior V6-A04 read-only evidence (`x2b auth status` rc 2 BLOCKED; profile check 39/39 per report) | Restore approved SSH control master + scoped Vault identity; live acceptance NOT_RUN |
| **X-Plan / ITSPlan** | Read-only verified prior / **WRITES_BLOCKED** | Prior A09 manifest 10/10 hashes verified (API 1.15.0/450 paths, X2B-69 id 637 Todo, MR !449 open draft, no 4Prime project); fresh local reconcile `xrec-d4147c716396e2e8` NO_CHANGE/NOT_ACCEPTED, planned writes 0, network/writes false; 19 X-Plan tests pass | Write/reconciliation authorization absent; 4Prime project absent; X2B-69/MR !449 EX-04 duplicate conflict; custom fields/webhooks/Git config owner gates; AD-G2 planned |
| **PostgreSQL / read model** | Local static PASS 12/12 + **disposable PG replay PASS 21/21** / **live BLOCKED_NOT_RUN** | Exact HEAD 9e16934; 8 schemas/37 tables/15 views/8 roles; cross-module write denials, idempotency, deferred acceptance constraint, read-model consistency, cleanup PASS; 32 SQL tests + 13 subtests pass; temp cluster removed | `OWNER_DSN_AUTHORIZATION_REQUIRED`; no live catalog/DSN/migration application; live validation UNKNOWN/NOT_RUN |
| **GitLab / GitHub / CI** | Local CI governance PASS / **hosted CI NOT_RUN / live APIs NOT_RUN** | 73 CI/coverage tests pass; `ci_governance evaluate` honest NOT_RUN (fast-mr 2 required NOT_RUN; full-qa 9 required NOT_RUN; release 12 required NOT_RUN); `.github/workflows/governance.yml` sha256 `48cc7385…` valid 4 jobs, no deploy/secrets/push; prior GitLab MR !449 `0e2d9c58…` pipeline `3238237214` success (historical) | Branch/repo not pushed, hosted pipeline not wired/executed; live GitLab/GitHub probes not re-run; no remote repo/push/MR creation allowed |
| **OpenCode / Codex** | Local tooling present / live orchestration NOT_RUN | `opencode v2.3.0`, `codex-cli 0.164.0`, Node v25.6.1; prior A07.3 analytics snapshot local read model; full console/analytics tests pass | Runtime execution blocked EX-02; live session/Task binding NOT_RUN; model comparison INSUFFICIENT_EVIDENCE (n=1) |
| **AlphaWiki / Document Worker** | **Local PASS** | `document_worker check` PASS rc=0; wiki lint dry-run rc=0; `project_standard validate` PASS rc=0; 53 document-worker/lint tests pass at clean HEAD | GAP-06 shared prompt-registry integration pending; live knowledge feedback from accepted real task not run (AW-07/AW-13) |
| **Console** | **Local PASS / live APIs UNKNOWN / mixed stale data** | 42 console/telemetry/analytics tests pass; deterministic `collect-local` sha256 `1f192ebe…` binding HEAD 9e16934; schema/validate 0 errors; loopback allowlist/source fetch 200/traversal 404; Chrome 159 desktop/mobile QA + 10 PNGs; source links 91/91 + 110/110 resolve; no scoring/leaderboard | Live adapters/APIs NOT_RUN/UNKNOWN; coverage receipt STALE, quality receipt NOT_RUN; stale V4 blocker rows persist; screenshots/fixtures not acceptance evidence |
| **Multi-repo / Release BOM** | **LOCAL_CANDIDATE_ASSEMBLED / BOM VALIDATOR REJECTED / ADMISSION NOT GRANTED** | BOM sha `e2008f85…`, integration receipt sha `33557691…`; validator FAIL/REJECTED sole DB matrix mismatch; artifacts 11/11 PASS & recomputed digests 11/11 match; 4 extracted clean + 7 co-located; 47 release tests + 16 subtests pass; 2 rebuilds identical | Reconcile DB matrix [44,45] vs revision 2; extract 7 components; candidate source 13 commits behind HEAD; independent acceptance; no remote/push/publish/deploy |

## 3. E2E-01…E2E-12 receipts and status map

Full machine receipt with commands/evidence/preconditions: `e2e/e2e-summary.json`. **No integrated live E2E PASS was executed or claimed; live scenarios requiring runtime/DB/X-Plan/CI/hosted deployments remain BLOCKED/NOT_RUN.**

| ID | Scenario | Status | Local component result (evidence) | Integrated live E2E / missing preconditions |
|---|---|---|---|---|
| **E2E-01** | X-Plan task → accepted engineering result | **PARTIAL** | Local reconcile `xrec-d4147c716396e2e8` NO_CHANGE/NOT_ACCEPTED, writes=false, planned_writes=0; 19 X-Plan tests pass; prior A09 manifest 10/10 hashes verified; canon PASS; mapped QUAL-10/11/13, GOV-G1/G2/G7/G9/G11, AD-G2/AW-09 (`e2e/e2e-01-*`) | **NOT_RUN/BLOCKED**: X2B-69 Todo covered by MR !449 (EX-04); no 4Prime project; X-Plan write auth absent; no accepted real task |
| **E2E-02** | Agent session interruption/recovery | **PARTIAL** | 44 context/continuity/factory/prompt tests pass; factory adapter 6/7 (1 env-fail missing temporalio), full collection rc=4; mapped AD-04/05, GOV-G9, AW-12 (`e2e/tests/e2e-02-*`) | **BLOCKED/NOT_RUN**: 0 Temporal pollers, runtime CRASHED/restart-loop, temporalio/harness deps absent; no live interrupted session recovery |
| **E2E-03** | Context compaction/handoff | **PARTIAL** | Compaction/handoff/resume/acceptance-bypass tests pass; real repo delta `75509bf→9e16934` STALE rc=1 invalidates acceptance/architecture/canon/tests; mapped AD-04/05, QUAL-08/09 (`e2e/e2e-03-context-delta.json`) | **NOT_RUN**: QUAL-07/08/09 longitudinal S1–S6 not run; live runtime handoff not run |
| **E2E-04** | API contract change during active execution | **PARTIAL** | Canon discover 89, validate/verify PASS 0 violations; OpenAPI breaking FAIL 10 violations / additive PASS 11; event breaking FAIL 3 / compatible PASS; 34 canon tests pass; changed-API invalidation test pass; mapped AD-02-CONTRACT/AD-04/05/GOV-G1/G9 (`e2e/e2e-04-*`) | **NOT_RUN**: no live active execution/consumer; live X2B/4Prime contract compat not live-verified |
| **E2E-05** | SQL schema change + migration validation | **PARTIAL** | Static 12/12 PASS at exact HEAD; disposable PG replay 21/21 PASS (cross-module denials/idempotency/constraints/read-model/cleanup); 32 tests + 13 subtests pass; first replay attempt failed `TEMP_ROOT_INVALID` (temp dir must pre-exist), rerun PASS; mapped AD-01-DB/DATA-BOUNDARIES, GOV-G3/G4 (`e2e/e2e-05-*`) | **NOT_RUN/BLOCKED**: live DB catalog/DSN/migration `OWNER_DSN_AUTHORIZATION_REQUIRED`; no live/stage/prod DB |
| **E2E-06** | CI failure + controlled rework | **PARTIAL** | 73 CI/coverage tests pass; CI evaluate fast-mr 2 required NOT_RUN, full-qa 9 required NOT_RUN, release 12 required NOT_RUN; workflow `48cc7385…` valid 4 jobs no deploy/secrets/push; mapped AD-03-CI, QUAL-06, GOV-G5/G9 (`e2e/e2e-06-*`, `integration/github-workflow-check.json`) | **NOT_RUN**: hosted CI not wired/executed; no real CI failure→rework cycle; QUAL-06 rework tracking NOT_RUN; current-HEAD full coverage absent |
| **E2E-07** | Independent acceptance rejection | **PARTIAL** | 26 harness tests + 13 subtests pass; governance 43/43 and architecture 23/23 negative controls rejected; acceptance-bypass block test pass; both verdicts `NOT_QUALIFIED`; mapped AD-08/QUAL-13 (`e2e/tests/e2e-07-*`, `harness/*`) | **NOT_RUN**: no independent acceptance / QUAL-13 PASS; release admission not granted |
| **E2E-08** | Duplicate workflow/task update prevention | **PARTIAL** | Repeat reconcile byte-identical `xrec-d4147c716396e2e8`; planned_writes=0/writes/network/live false; `--authorize-planned-writes` still dry-run only planned_writes=[]; tests cover dedupe/SKIP_CONFLICT/STALE_SHA/board-Done≠accepted/no-create; mapped X-Plan reconcile/AD-07-XPLAN (`e2e/e2e-08-*`) | **NOT_RUN/BLOCKED**: X-Plan writes unauthorized; live Temporal workflow-id dedupe test NOT_RUN (0 pollers, temporalio absent) |
| **E2E-09** | Required service outage + recovery | **BLOCKED** | Prior V6-A04 receipt file sha `4c2911f9…` matches sidecar, canonical `fd79aaca…`; verdict `BLOCKED_OWNER_ACTION_REQUIRED`/`BLOCKED_EX02`; all 4 queues workflow+activity pollers 0 backlog 0; Railway pilot runtime CRASHED/harness restart-loop stale expired container key, service variable active; Harness² auth blocked; no mutations; mapped EX-02/AW-01/02/03/G13 (`e2e/e2e-09-runtime-summary.json`) | **BLOCKED**: owner-authorized redeploy/credential/provenance action required; recovery NOT_RUN |
| **E2E-10** | Optional intelligence tool unavailable (SCIP/SpannerCG/OpenFlowKit) | **NOT_RUN** | Prior evidence read-only verified: SCIP `NATIVE_SCIP_NOT_QUALIFIED` (imports role absent, lookup-only worked, 111.492s); OpenFlowKit DRIFT on 4 model units (85.765s + 74.952s fetch; discovery aid only); SpannerCG arm D NOT_ADMITTED/BLOCKED (EX-02); analytics missing-source UNKNOWN/fallback tests pass; no dedicated SCIP/SpannerCG/OpenFlowKit outage fallback test found; mapped G03/G04/G05/CG-01/CG-10 (`e2e/e2e-10-optional-intelligence-summary.json`) | **NOT_RUN/BLOCKED**: no SPANNERCG integrity pass/live Omni; no live optional-tool outage fallback drill; G05 provider selection INSUFFICIENT_EVIDENCE |
| **E2E-11** | Cross-repository contract incompatibility | **PARTIAL** | BOM schema 0 errors, receipt schema 0 errors; BOM validator FAIL/REJECTED sole `INCOMPATIBLE_DATABASE_REVISION` (rev 2 vs [44,45]); artifact checks 11/11 PASS + independent digest recomputation 11/11 match; 4 extracted candidates clean/no remotes/fsck 0; 7 co-located; 47 tests + 16 subtests pass; admission `LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED`; mapped contracts/BOM/GOV-G8 (`e2e/e2e-11-*`) | **NOT_RUN/RELEASE ADMISSION NOT GRANTED**: DB matrix mismatch; 7 co-located; candidate source 13 commits behind HEAD; 13 NOT_RUN items; no remote/publish/deploy/live acceptance |
| **E2E-12** | Monitoring data consistency/freshness | **PARTIAL** | 42 console/telemetry/analytics tests pass; deterministic view model sha `1f192ebe…` bound HEAD; schema/validate 0 errors; source links 91/91 source_file + 110/110 evidence relative resolve; loopback 200/CSP/traversal 404; Chrome 159 desktop 1440×1100 + mobile 390×844 (10 valid PNGs), drawer/source fetch 200, light/dark toggle, mobile overflow false; no scoring/leaderboard; states NOT_RUN/UNKNOWN/STALE/BLOCKED visible; stale V4 blocker rows finding; mapped GOV-G6/AD-G4/QUAL-12 (`console/*`) | **NOT_RUN/UNKNOWN**: no live source adapters/APIs; coverage/qualification receipts STALE, quality receipt NOT_RUN; no current-HEAD fresh qualification/coverage indexed; freshness SLO/live consistency NOT_RUN |

## 4. Runtime recovery and context continuity evidence

### 4.1 Runtime recovery (BLOCKED, no live recovery)

- Verified prior V6-A04 read-only receipt without network: file sha256 `4c2911f97018f459f6e8668b94d54e0026d3ea0630df1067d972bbf9f6a90082` matches `runtime-status-receipt.sha256`; canonical receipt sha256 `fd79aaca78aae6edd1bfc2f8bf6c32aea05b7575e20811a7feb42b1492893760`; probe window 2026-12-24T11:30–11:33Z; base `822feecc…`/`5e779c6` V6 evidence.
- Verdict: `BLOCKED_OWNER_ACTION_REQUIRED` / `runtime_state=BLOCKED_EX02` / verification `BLOCKED_WITH_LIVE_READ_ONLY_EVIDENCE`; primary blocker `DEPLOYMENT_ENV_STALE_CREDENTIAL (EX-02)`, secondary `DEPLOYMENT_IMAGE_SOURCE_METADATA_MISMATCH`; billing blocker observed false (plan PRO, not trialing).
- Queues: `factory-code`, `factory-coordinator`, `session-manager`, `bsc-batch` all workflow+activity `poller_count=0`, `backlog_count=0`. Railway pilot runtime deployment CRASHED, harness deployment SUCCESS but PID1 restart-loop because container env holds expired Temporal JWT (`exp 2026-12-15`) while service variable store holds active rotated key (`exp 2027-03-23`). Harness `/api/agents` refused (rc 7); Harness² auth exit 2 `BLOCKED SSH_TRANSPORT_UNAVAILABLE`, vault identity BLOCKED; offline profile check exit 0 (39/39 in V6-A04 report); Omni containers exited/read-only metadata.
- No mutation performed (no redeploy/restart/variable write/credential rotation/billing change/new service); recovery plan remains owner-authorized same-image redeploy/rebuild + post-redeploy poller/API verification + Harness² SSH/Vault restoration. E2E-09 live recovery is **NOT_RUN/BLOCKED**.

### 4.2 Context continuity evidence (local PASS, runtime NOT_RUN)

- 44 tests passed across `test_governance_context` (7), `test_context_continuity` (10), `test_factory_context_integration` (5), `test_prompt_library` (22), covering exact-SHA binding, historical wiki non-authoritative, checkpoint/handoff determinism/tamper rejection, resume-after-compaction, changed API/SQL/architecture invalidation, acceptance-bypass block, handoff-resume revision/gate preservation, real-repository binding/continuity/compaction/handoff, secret sanitization.
- Real-repo delta receipt `75509bf→9e16934` (`e2e/e2e-03-context-delta.json`): status `STALE`, exit 1; changes `.alphadev/manifest.json` (other), `tests/unit/test_architecture_qualification.py` and `test_governance_qualification.py` (acceptance_tests/architecture_rules); invalidates `acceptance_criteria`, `architecture_profile_revision`, `canon_refs`, `required_tests`; `requires_reconciliation=true`; digest `2a5340e0…`.
- Factory adapter compatibility: 6 passed / 1 failed only at `agent_factory.client` import (`ModuleNotFoundError: temporalio`); factory pytest conftest collection rc=4 due `temporalio`. Live Factory/Temporal/X-Plan handoff/compaction/notification remains **NOT_RUN**; QUAL-07/08/09 unchained.

## 5. Updated Governance and Architecture qualification summaries

Both harnesses were rerun fresh on clean evaluated HEAD `9e16934e7352be05a6cbf9a85d24c055b5b79e87` with fixed `--observed-at 2026-12-24T00:00:00Z`, offline venv312 on PATH (Python 3.12.13), exit code 1 (fail-closed `NOT_QUALIFIED`), no network/external writes/secrets (`environment` fields record `network_used=false`, `external_writes_performed=false`, `secrets_used=false`). Receipt schema validation was not separately needed; receipts carry internal schema/record type and generated harness checks.

### 5.1 Governance 48-check governance qualification (fresh rerun)

Command: `PATH=<venv312>/bin:$PATH python -m tools.governance_qualification qualify --root . --observed-at 2026-12-24T00:00:00Z --out harness/governance-qualification-9e16934.json`

- Receipt: `harness/governance-qualification-9e16934.json`, 164,842 bytes, sha256 `4231d51f447ac2f34267ecbaf10c210b058d82b5d0194234be8103ddbcb9c9a0`; rc=1; 87 recorded commands.
- Verdict: **`NOT_QUALIFIED`**; `verdict_detail=LOCAL_GOVERNANCE_COMPONENTS_PASS / FULL_ENGINEERING_QUALIFICATION_INSUFFICIENT_EVIDENCE`; `qualification_state=INSUFFICIENT_EVIDENCE`; `status=COMPLETED_WITH_FINDINGS`; `source_sha=9e16934…`.
- Local governance component: `status=PASS`, 31/31 control checks, **43/43 negative controls rejected** (all required cases incl. invalid YAML, breaking OpenAPI/event, stale client, missing SQL constraint, incompatible migration, schema drift, destructive migration, unauthorized grant, writable X-Plan state, forbidden/cycle dependency, infrastructure leak, expired exceptions, invalid profile, SOLID violations, coverage below policy/unauthorized exclusion/regression/critical/test-counts-only, stale contract after compaction, acceptance bypass, changed SQL/architecture/coverage invalidation, invalid/unpinned BOM, wrong candidate/source SHA, stale RC BOM, evidence missing/stale/wrong-SHA/tampered/pipeline-only/docs-folder/missing-ref); disposable replay PASS.
- Checks: 48 = **39 PASS / 1 FAIL / 1 PARTIAL / 5 NOT_RUN / 1 UNKNOWN / 1 BLOCKED**; 9 blockers, 7 risks.
- **Non-PASS checks:**
  - `coverage.module_scoped_evidence` **FAIL** — harness still cites old V4 module-scoped 70.1% line / 60.57% branch at stale SHA `9a7872d…` → gate FAIL; not current full-project coverage.
  - `release_bom.real_platform_candidate` **PARTIAL** — candidate BOM exists but not independently qualified (DB matrix rejection; 7 co-located).
  - `contracts.live_projects_unknown` **UNKNOWN** — X2B/4Prime contracts not live-verified.
  - `database.x2b_probe_evidence` **NOT_RUN** — prior read-only X2B static probe only; no live catalog/DSN.
  - `coverage.missing_report_and_real_project` **NOT_RUN** — no native full-project coverage report at current SHA.
  - `console.ui_evidence_boundaries` **NOT_RUN** — harness notes prior screenshots local/historical and mobile/live APIs not qualification evidence.
  - `preservation.baseline_test_suites` **NOT_RUN** — harness intentionally does not convert test counts into qualification.
  - `runtime.live_environment` **BLOCKED** — EX-02 prior M0/V6-A04 evidence not re-probed.
  - `independent_acceptance.qualification_gates` **NOT_RUN** — QUAL-05..13/G01–G15/independent acceptance incomplete.
- Blockers: `RUNTIME-01` BLOCKED, `LIVE-PROJECTS-01` BLOCKED, `COVERAGE-01` FAIL, `DB-LIVE-01` NOT_RUN, `SOLID-01` NOT_RUN, `CONTEXT-01` NOT_RUN, `UI-01` NOT_RUN, `RELEASE-01` NOT_RUN, `ACCEPTANCE-01` NOT_RUN.
- **Harness finding:** blocker `RELEASE-01` text is stale — it says "no real assembled platform candidate/BOM" while the real candidate exists (`release_bom.real_platform_candidate=PARTIAL`); harness expectations/messages need owner/controller reconciliation without weakening fail-closed behavior. Also `context_continuity.existing_regression_tests` now PASSes under venv312 (39 PASS vs V6 post-integration system-Python 38 PASS where it was NOT_RUN).

### 5.2 Architecture 41-check independent qualification (fresh rerun)

Command: `PATH=<venv312>/bin:$PATH python -m tools.architecture_qualification qualify --root . --observed-at 2026-12-24T00:00:00Z --out harness/architecture-qualification-9e16934.json`

- Receipt: `harness/architecture-qualification-9e16934.json`, 91,776 bytes, sha256 `8609c0069b42a49440263f6f21050c18bcaa6b3d1131dd651d3a6c7f61c0f868`; rc=1; 54 recorded commands.
- Verdict: **`NOT_QUALIFIED`**; `verdict_detail=LOCAL_GOVERNANCE_COMPONENT_PASS / ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED`; `qualification_state=ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED`; `status=COMPLETED_WITH_FINDINGS`; `source_sha=9e16934…`.
- Local governance component: `status=PASS`, baseline test modules 8/8 passed, **23/23 negative controls rejected**, replay PASS; preservation 71 base test files preserved (96 at HEAD), dirty 0.
- Checks: 41 = **33 PASS / 0 FAIL / 2 PARTIAL / 4 NOT_RUN / 1 UNKNOWN / 1 BLOCKED**; 7 blockers, 9 risks.
- **Non-PASS checks:**
  - `release_bom.real_platform_candidate` **PARTIAL** — candidate found but not independently qualified.
  - `external_projects.x2b_architecture_evidence` **PARTIAL** — prior evidence X2B native PASS evidence-only / generic probe PARTIAL (2559 findings), not re-run.
  - `external_projects.4prime_architecture_evidence` **UNKNOWN** — prior assumed-profile FAIL diagnostic (551 findings), not approved canon, not rechecked.
  - `coverage.real_project` **NOT_RUN** — no real native full-project coverage report; synthetic fixtures rejected.
  - `runtime.live_environment` **BLOCKED** — EX-02 prior M0 evidence not re-probed.
  - `solid.adapter_contracts` **NOT_RUN** — baseline harness revision does not execute SOLID tools/tests (verified separately by V7-A10: `test_solid_governance` etc. pass in governance/harness suites; qualitative review still pending).
  - `context_continuity.compaction_staleness` **NOT_RUN** — baseline harness revision does not execute context continuity tooling (verified separately by V7-A10: 44 tests pass).
  - `independent_acceptance.qualification_gates` **NOT_RUN** — QUAL-13/G01–G15/M5 not achieved.
- Blockers: `EX-02-RUNTIME` BLOCKED, `LIVE-PROJECTS-01` BLOCKED, `COVERAGE-01` NOT_RUN, `RELEASE-01` NOT_RUN, `ACCEPTANCE-01` NOT_RUN, `SOLID-01` NOT_RUN, `CONTEXT-01` NOT_RUN.
- **Harness finding:** blocker `RELEASE-01` text ("synthetic draft/RC fixtures only; no real assembled platform candidate") is stale given the real candidate (rejected/not qualified); `LIVE-PROJECTS-01` retains old "ITSPlan API 401" wording although V6-A09 read-only keychain auth worked and read-only snapshot/manifest verified. Report honestly, no harness edits made.
- Local qualification harness unit tests: **26 passed + 13 subtests** (`e2e/tests/e2e-07-qualification-harness-unit-pytest.txt`), confirming post-integration expectations reconciled.

## 6. Efficiency benchmark verification — X2B-69 screening (raw recomputation)

Raw evidence root: `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/bench-x2b-69-20261223/`; machine receipt `efficiency/efficiency-verification.json`, human summary `efficiency/efficiency-summary.md`. Raw session/oracle/log/diff files hash-listed in receipt; no raw numbers accepted from memory or summaries without recomputation.

| Arm | Session | Wall s | Uncached input | Output | Reasoning | Cache read | Combined | Tool calls | LOC +/- | Oracle | Blind review |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|---|
| A Native | `ses_d5bfa234cffeve3NU0D1aQjq9b` | 340.529 | 123,501 | 22,768 | 23,972 | 2,128,384 | 170,241 | 59 | +491/-19 | PASS 9/9 | ACCEPT #2 |
| B Alpha-Wiki+OpenFlowKit | `ses_d5bfa2293ffeufJCh19UJvmBTf` | 484.799 | 167,531 | 25,846 | 34,409 | 3,773,952 | 227,786 | 89 | +425/-22 | PASS 9/9 | ACCEPT #1 |
| C Alpha-Wiki+OpenFlowKit+SCIP | `ses_d5bfa228effe3ytZEji2dTMPU8` | 356.845 | 143,370 | 22,350 | 25,917 | 3,037,440 | 191,637 | 75 | +401/-22 | FAIL 8/9 (C07) | ACCEPT #3 |

- **Comparability verified:** single task X2B-69, baseline `46d46a847127ac7b65807cdd8cbedde67cf09688`, same task brief sha256 `849cba3b6d4696ae42cabafa185805004ebe1521dc0cd54619fc75fb3be33953`, same model `opencode-go/deepseek-v4.1-flash` variant `max`, n=1 per arm screening only, task class DevOps (secondary Backend per A07.3 snapshot-summary.json); worktrees clean, 0 remotes, other candidate commits absent. Session token sums per message equal aggregate `info.tokens`; tool counts and LOC match BENCH-06; oracle candidate heads/trees match worktrees.
- **Recomputed deltas vs A:** B wall +42.37% (reported +42.4), uncached input +35.65% (+35.7), combined tokens +33.80% (+33.8), tool calls +50.85% (+50.8), output +13.52%, reasoning +43.54%, cache read +77.32%. C wall +4.79% (+4.8), uncached +16.09% (+16.1), combined +12.57% (+12.6), tool calls +27.12% (+27.1), output -1.84%, reasoning +8.11%. `time_to_first_edit` reported values reconcile to first edit/write tool `ran` timestamps (A 182.367s, B 249.363s, C 203.878s; `created` = 167.495/234.876/188.924s).
- **Service/setup overhead separate:** one-time setup completed before arm sessions (sessions started 17:49:37Z): A 0s; B OpenFlowKit 85.765s + first npm fetch 74.952s; C SCIP 111.492s. If combined with session wall (not included today): B 570.564s (+67.55% vs A) excl. first fetch or 645.516s incl. (+89.56%); C 468.337s (+37.53%). OpenFlowKit result DRIFT on 4 model units (discovery aid only); SCIP verify `NATIVE_SCIP_NOT_QUALIFIED` lookup-only; SpannerCG arm D not admitted (EX-02).
- **Oracle/blind review provenance:** A/B PASS 9/9; C FAIL 8/9 only `C07_docs_no_overclaim`; baseline validation FAIL 3/9; oracle-ref PASS 9/9. Blind mapping c1=B/c2=A/c3=C verified by HEAD/tree and byte-identical `candidate.diff` vs arm worktrees (c1 `7fe4c2ca…`, c2 `61a489be…`, c3 `1dd3df50…`). Verdicts/ranks exist only in BENCH-06 comparison/report (no separate reviewer transcript found in benchmark root; noted as provenance limitation). Objective diff features corroborate ranking: c1 strict single-module check/no `any()`/no `-ldflags`; c2 `any()` extra-key tolerance; c3 `any()` + `-ldflags` forced version + fewer assertions.
- **Cost provenance:** raw session `info.cost=0` and message cost sum 0; no provider billing record exists → actual provider cost **`UNKNOWN`**; stored 0 is not actual price. No cost savings or cost-per-accepted-outcome claim is possible.
- **Decision:** quality lead **B** (preliminary; context retention/rework/long-term quality NOT_TESTED); resource lead **A** (lowest wall, uncached/combined tokens, tool calls); overall provider decision **`INSUFFICIENT_EVIDENCE`** pending longitudinal multi-session benchmark; `RETAIN_NATIVE_BASELINE` resource reading is superseded for quality assessment. **Rejected claims:** B faster/cheaper/superior; C efficiency improvement; provider cost $0/cheaper; statistical/general superiority from n=1; setup cost included in session wall or zero. **No comparable accepted-task efficiency improvement is proven.**

## 7. Console verification (loopback local only)

Evidence: `console/notes.md`, `console/facts.txt`, `console/browser-qa.json`, `console/browser-qa.txt`, `console/source-links.txt`, `console/screenshots/` (10 PNGs), `console/serve.log`, `console/static-checks.txt`, `console/test-output.txt`.

- Tests: `pytest -o addopts="" -q tests/unit/test_governance_data.py tests/unit/test_alphadev_console.py tests/unit/test_alphadev_analytics.py` → **42 passed** (console 18, governance_data 11, analytics 13); `node --check console/app.js` PASS; `py_compile` PASS.
- Real local collection at clean HEAD: deterministic `collect-local` twice byte-identical sha256 `1f192ebe038f56f9f22fcf1fc39c0e3dee8c8cf5f4b4cec4499eb787ea38165a` (8,040,359 bytes); Draft 2020-12 schema validation 0 errors; `validate_view_model` 0 errors; dataset label `REAL LOCAL REPOSITORY SNAPSHOT alpha-wiki-creator@9e16934e7352 (clean) — read-only local evidence; live APIs NOT queried`; `as_of=2026-12-24T14:13:17Z`; overall `PARTIAL` and all nav states `PARTIAL`.
- Source-linked drill-down: `serve --host 127.0.0.1 --port 8791 --repo-root .`; GET `/` 200, `/api/view-model` 200 with `X-Console-Source-Links: enabled` and CSP; `/api/source?path=architecture%2Fmodule-boundaries.json` 200 `text/plain` `X-Source-Path`, `AGENTS.md` 200, `docs/operations/READINESS_GATES.md` 200, traversal `..%2F..%2Fetc%2Fpasswd` 404; recursive refs **91/91 source_file** and **110/110 evidence relative** links resolve; external provenance refs 124 (123 exist, 1 missing `quality` path), 5 labelled `EXTERNAL-EVIDENCE`. Browser CDP: Code drawer opened for `Repository/ownership alpha-wiki-creator`, provenance shown, relative source links rendered `/api/source?path=...`, in-page fetch 200 `text/plain` `x-source-path=architecture/module-boundaries.json`.
- UI/accessibility/responsiveness: Chrome 159 headless loopback only; 1440×1100 desktop screenshots Overview/Code/Agents/Models light + Overview dark + Code drawer; 390×844 mobile Overview/Code/Agents/Models light + Code drawer; 10 PNGs valid dimensions; light/dark toggle light→dark→light verified; mobile `scrollWidth=clientWidth=390` no horizontal overflow; skip link/main landmark/dialog semantics in DOM; external resource refs only `styles.css`/`app.js`; no scoring/leaderboard visible or key hits; `NOT_RUN`, `UNKNOWN`, `STALE`, `BLOCKED` states visible; dataset label visible and no synthetic label in real view model.
- Data freshness/staleness at current HEAD: `governance_telemetry OK/CURRENT`, `analytics_snapshot OK/CURRENT` (2026-12-23T20:06:10Z point-in-time), `coverage_receipt STALE`, `quality_receipt NOT_RUN/UNKNOWN`; architecture checks all PASS 0 findings (zero debt); SQL static PASS/CURRENT, historical replay receipt STALE, runtime catalog NOT_RUN/UNKNOWN; runtime `BLOCKED`, live probe `NOT_RUN`; governance_qualification metric `NOT_QUALIFIED` marked **STALE** (old V4 35/48); acceptance records include X2B benchmark arms with no acceptance + AD-08-QA historical receipt STALE.
- **Finding:** blocker list still renders historical V4 blockers with stale text (`ARCH-DEBT-01` 6 baseline findings/FAIL, `STD-01` profile not adopted, `RELEASE-01` no real BOM) while current local checks show architecture PASS/0 findings, project profile adopted and real local BOM candidate exists; the source receipt is marked STALE on the metric/acceptance record but individual blocker rows retain stale wording. Treat as a console data-consistency/usability gap, not current facts.
- Limits: no live APIs/adapters; no current-HEAD fresh qualification/coverage receipt indexed; screenshots/fixtures are local UX evidence only, not acceptance evidence; live external APIs remain `UNKNOWN/NOT_RUN`.

## 8. Remaining blockers and required actions

1. **Release admission / BOM:** reconcile `tools/release_bom.py` DB compatibility matrix `[44,45]` with AlphaDev revision `2`; extract remaining 7 co-located components; re-baseline candidate source to a later accepted SHA (current `53e20de` is 13 commits behind evaluated HEAD); independent acceptance; no remote repo/push/package publication/deploy.
2. **Runtime EX-02:** owner-authorized Railway same-image redeploy or rebuild from accepted SHA, refresh stale expired container credential, align `FACTORY_SOURCE_SHA`, restore Temporal pollers (>0) on `factory-code`/`factory-coordinator`/`session-manager`, restore Harness `/api/agents` 200; Harness² SSH control master + scoped Vault identity; live Omni recovery. Live runtime/recovery E2E **NOT_RUN**.
3. **Live DB:** `OWNER_DSN_AUTHORIZATION_REQUIRED` for X2B/AlphaDev catalog/DSN; live migration/catalog/drift validation not run; Stage/Production untouched.
4. **Coverage/CI:** no current-HEAD real full-project coverage (old module-scoped 70.1%/60.57% FAIL at `9a7872d`; full root 71.57%/64.47% FAIL at prior `ea7b69c` STALE); hosted CI not wired/run; CI evaluate ledgers all NOT_RUN; FACTORY/X2B/4Prime coverage NOT_RUN.
5. **Live projects/acceptance:** X-Plan write/reconciliation authorization absent; 4Prime X-Plan project absent; X2B-69/MR !449 conflict EX-04; no accepted real task delivery; QUAL-10/11/12 partial/not_run; G01–G15/AD-G/M0–M5 unsatisfied.
6. **Longitudinal/independent acceptance:** QUAL-05..13 not run/accepted; QUAL-13 independent final acceptance not obtained; `CONTROLLED_OPERATIONAL_READY` NOT ACHIEVED.
7. **Factory/live integration deps:** lock-pinned `temporalio==1.36.1` absent offline cache; full Factory/Temporal/Harness tests and Docker build NOT_RUN; governance candidate/tests exclusions remain.
8. **Harness/console stale data/messages:** governance/architecture harness blocker texts for `RELEASE-01` stale; governance `coverage.module_scoped_evidence` FAIL; console stale V4 blocker rows; refresh/align expectations and evidence index under owner review without weakening fail-closed gates.
9. **SOLID qualitative/context runtime:** bounded V6 qualitative SRP/DIP findings remain; real-project qualitative review and live context runtime NOT_RUN; architecture harness baseline revision does not execute SOLID/context tools (verified separately by tests only).
10. **Optional intelligence tools:** SpannerCG arm D blocked (EX-02/integrity), SCIP `NATIVE_SCIP_NOT_QUALIFIED` (lookup-only), OpenFlowKit DRIFT; no dedicated optional-tool outage fallback qualification; provider G05 `INSUFFICIENT_EVIDENCE`.
11. **Efficiency evidence:** n=1 screening only, provider cost UNKNOWN, no comparable accepted-task efficiency improvement proven; repeat protocol across tasks/task classes and longitudinal benchmark needed before any efficiency/superiority claim.
12. **External architecture evidence:** X2B generic probe PARTIAL and 4Prime assumed-profile FAIL diagnostic not approved canon/rechecked; live external contract/architecture probes NOT_RUN.

## 9. Evidence index and commands

All paths under `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v7-a10-independent-qualification-evidence-20261224/` (hash manifest `report/evidence-manifest.json`):

- `git/baseline-identity.txt`, `git/key-file-sha256.txt` — evaluated base identity and key hashes.
- `harness/governance-qualification-9e16934.json` (+ `.rc`, stdout/stderr) — **sha256 `4231d51f447ac2f34267ecbaf10c210b058d82b5d0194234be8103ddbcb9c9a0`**, rc 1.
- `harness/architecture-qualification-9e16934.json` (+ `.rc`, stdout/stderr) — **sha256 `8609c0069b42a49440263f6f21050c18bcaa6b3d1131dd651d3a6c7f61c0f868`**, rc 1.
- `e2e/e2e-summary.json` — complete scenario map/preconditions/commands; per-scenario receipts under `e2e/` and `e2e/tests/` (pytest outputs: xplan 19, context/prompt/factory 44, canon 34, SQL 32+13 subtests, CI/coverage 73, harness unit 26+13 subtests, release BOM/extraction/platform 47+16 subtests, console/telemetry/analytics 42; document-worker/lint 53 under `integration/`).
- `e2e/e2e-01-08-*`, `e2e-03-context-delta.json`, `e2e/e2e-04-*`, `e2e/e2e-05-data-boundaries-{static,replay}.json`, `e2e/e2e-06-ci-*.json`, `e2e/e2e-09-runtime-summary.json`, `e2e/e2e-10-optional-intelligence-summary.json`, `e2e/e2e-11-bom-validation.json`, `e2e/e2e-11-release-schema-validation.txt`.
- `efficiency/efficiency-verification.json`, `efficiency/efficiency-summary.md`, `efficiency/verify_benchmark.py` — raw benchmark recomputation/rejections.
- `console/` — `notes.md`, `facts.txt`, `local-view-model.json`, `local-view-model-repeat.json`, `determinism.txt`, `source-links.txt`, `browser-qa.json`, `browser-qa.txt`, `cdp_check.mjs`, `screenshots/` (10 PNGs), `serve.log`, `view-model.headers`, `static-checks.txt`, `test-output.txt`.
- `integration/service-integration-matrix.json`, `local-tool-versions.txt`, `alpha-wiki-docworker-local.txt`, `document-worker-tests.txt`, `ci-files-sha256.txt`, `github-workflow-check.json`, `extracted-candidate-hygiene.txt`, `local-repo-state.txt`.

Key exact commands (from evaluated base worktree, venv312 on PATH, `observed_at=2026-12-24T00:00:00Z`):

```bash
python -m tools.governance_qualification qualify --root . --observed-at 2026-12-24T00:00:00Z --out <EV>/harness/governance-qualification-9e16934.json
python -m tools.architecture_qualification qualify --root . --observed-at 2026-12-24T00:00:00Z --out <EV>/harness/architecture-qualification-9e16934.json
python -m tools.canon_registry discover|validate|verify --repo . --observed-at 2026-12-24T00:00:00Z
python -m tools.canon_registry diff --kind openapi|event_schema --baseline <fixture> --target <fixture> --observed-at 2026-12-24T00:00:00Z
python -m tools.data_boundaries validate|replay --root . --format json [--temp-root <existing short temp dir>]
python -m tools.ci_governance evaluate --profile fast-mr|full-qa|release --repo-root . --observed-at 2026-12-24T00:00:00Z --output <EV>/e2e/e2e-06-ci-<profile>.json
python -m tools.xplan_reconcile reconcile <snapshot> --bindings <bindings> --generated-at 2026-12-24T00:00:00Z [--authorize-planned-writes ...]
python -m tools.release_bom validate --bom release/release-bom.candidate.json --mode draft --artifact-root <V6-A11 artifacts> --source-sha 53e20de9f85f3313f8a805ceca89bd032d95464f --observed-at 2026-12-24T00:00:00Z
python -m tools.context_continuity delta --repo . --old 75509bf79558f69d1f453a454164f5499db46aa9 --new 9e16934e7352be05a6cbf9a85d24c055b5b79e87
python -m pytest -o addopts="" -q <targeted test groups listed in e2e/e2e-summary.json>
python scripts/alphadev_console.py collect-local --repo-root . --output <EV>/console/local-view-model.json
python scripts/alphadev_console.py serve --view-model <EV>/console/local-view-model.json --host 127.0.0.1 --port 8791 --repo-root .
# headless Chrome 159 via CDP against loopback 127.0.0.1:8791 only; screenshots/DOM saved under console/
```

## 10. Non-claims and sources read

This is independent local evidence at evaluated base HEAD `9e16934e7352be05a6cbf9a85d24c055b5b79e87`; it does not modify implementation, tests, contracts, docs/policy/canonical backlog/gates/evidence-index (only this new report was added), and it is not CI/Stage/Production qualification, runtime/DB verification, platform release acceptance, independent QUAL-13 acceptance or `CONTROLLED_OPERATIONAL_READY`. No network, credentials, live APIs, remote repositories, pushes, package publication, deployment or live DB access were used by V7-A10; prior live evidence was verified read-only by hash. Local component/fixture passes are not converted into qualification.

Sources read (read-only): `AGENTS.md` (V4/V5/V6 canon), `docs/roadmap-execution.md` §34.14–34.15, `docs/operations/{READINESS_GATES,ENGINEERING_BACKLOG,QUALITY_METRICS,LONGITUDINAL_BENCHMARK,BENCHMARK_PROTOCOL,EVIDENCE_INDEX.json,BENCHMARK_RESULTS_X2B-69}.md`/json, `docs/architecture/V6-A{04,09,10,11,12}-*.md`, prior evidence dirs `v6-*`, `v5-ad-08-qa-v4-*`, `bench-x2b-69-20261223/`, `a07-3-native-telemetry-20261223-evidence/`, `release/{release-bom.candidate.json,integration-receipt.json,candidate-manifest.json}`, `contracts/*.schema.json`, `tools/{governance_qualification,architecture_qualification,governance_data,ci_governance,coverage_governance,release_bom,platform_assemble,xplan_reconcile,data_boundaries,context_continuity,canon_registry}.py`, `console/{index.html,app.js,styles.css}`, `scripts/alphadev_console.py`, tests and fixtures, `.github/workflows/governance.yml`, `ci/gates.json`.
