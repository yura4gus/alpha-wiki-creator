# V6-A12 — Independent Final Qualification Report

- **Task:** V6-A12 Independent Final Qualification (AlphaDev V6)
- **Independent agent:** V6-A12 (separate from V6-A01…A11 authors)
- **Worktree / branch:** `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v6-a12-final-qa-20261224` / `codex/v6-a12-final-qa-20261224`
- **Evaluated base HEAD:** `e15224dc37c55b7893102b2de795bdd1758692fe` (`chore: register platform assembler in architecture boundaries`)
- **Worktree state at qualification:** clean (`dirty_entry_count=0`); 234 commits; all required ancestors present (`dbbcb71`, `d15bc5b`, `909fd24`, `5e779c6`, `53e20de`); 71/71 baseline test files preserved (0 changed/missing); 16 adopted files unchanged since `97b37ad`; 76 base test `.py` files unchanged by Git diff.
- **Mode:** read-only independent verification; no network, credentials, live API/DB/Railway/Temporal/X-Plan/GitLab calls, no remote pushes/deploys, no writes to existing source/policy/canonical files. Only this new report was added; external evidence is outside the repository.
- **Sanitized evidence root:** `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v6-a12-final-qa-evidence-20261224/`
- **Fixed harness timestamp for deterministic receipts:** `2026-12-24T00:00:00Z`; live probes were not re-executed (V6-A04/A09 evidence verified from prior read-only receipts).

## 0. Final verdict (derived from evidence)

| Field | Result |
|---|---|
| **Independent final verdict** | **`NOT_QUALIFIED`** — `LOCAL_GOVERNANCE_COMPONENTS_FAIL / FULL_ENGINEERING_QUALIFICATION_NOT_ACHIEVED` (`qualification_state=GOVERNANCE_QUALIFICATION_NOT_ACHIEVED`, `status=COMPLETED_WITH_FINDINGS`) |
| **Local governance controls at HEAD** | **FAIL** (primary 48-check rerun: 36 PASS / 2 FAIL / 3 PARTIAL / 5 NOT_RUN / 1 UNKNOWN / 1 BLOCKED; 43/43 negative controls rejected; 10 blockers) |
| **Full engineering qualification** | **NOT ACHIEVED / INSUFFICIENT EVIDENCE** (live runtime, live DB catalog, real project acceptance, longitudinal QUAL-05..13, independent acceptance absent) |
| **`CONTROLLED_OPERATIONAL_READY`** | **NOT ACHIEVED** |
| **Release admission** | **`LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED`** (11-component candidate BOM exists; BOM validator FAIL/REJECTED on database matrix; 7/11 co-located; no remote/publish/deploy) |
| **Architecture qualification** | **`NOT_QUALIFIED` / `LOCAL_GOVERNANCE_COMPONENT_FAIL / ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED`** | Independent 41-check rerun: 30 PASS / 2 FAIL / 3 PARTIAL / 4 NOT_RUN / 1 UNKNOWN / 1 BLOCKED; 23/23 negative controls rejected; 8 blockers incl. `ARCH-DEBT-01` FAIL; baseline tests fail on stale architecture profile/overlay (see §2/§11). Module ratchet PASS 0 debt, but real architecture profile has 1 unmapped module and SOLID embedded profile has 5 unresolved findings. |

The expected V6 result is **not** a PASS. In addition to the pre-existing platform/runtime/live/acceptance blockers, independent rerun at exact HEAD `e15224d` found **current-HEAD local regressions** introduced after the V5 qualification: the architecture profile fixture and SOLID embedded profile do not map the new `tools/platform_assemble.py` (and SOLID profile also lacks 3 other V6 tools), the canon ownership overlay is stale for 2 files changed in `e15224d`, and several qualification/console tests still assert the pre-V6 state. These are reported honestly, not waived.

## 1. Preservation, history and regression results

### 1.1 Repository preservation (PASS)

- Exact HEAD `e15224dc37c55b7893102b2de795bdd1758692fe` on `codex/v6-a12-final-qa-20261224`; worktree clean.
- Required ancestors `dbbcb718…`, `d15bc5b0…`, `909fd241…`, `5e779c62…`, `53e20de9…` are ancestors of HEAD.
- Base test files preserved: Git diff of all 76 base test `.py` paths is empty; harness reports 71/71 baseline test files preserved, 96 test files at HEAD.
- 16 adopted files (`alphadev.yaml`, `.alphadev/manifest.json`, `agents/roles.json`, `architecture/profile.json`, `architecture/boundaries.md`, `ci/gates.json`, `contracts/README.md`, `contracts/templates/*`, `database/*` generated, `quality/*`) present and unchanged since adoption commit `97b37ad`; `.alphadev/manifest.json` status `MATCH`.
- Evidence: `git/git-preservation.txt`.

### 1.2 Regression suites (independent rerun; no installs/network)

Environment: offline venv `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v6-a05-coverage-ci-evidence-20261224/venv312/bin/python` (Python 3.12.13, pytest 9.2.0, PyYAML 6.0.5, click 8.5.1, coverage 7.13.4); system `python3` 3.15.2 (no pytest/PyYAML/click); `/usr/bin/python3` 3.9.6 (PyYAML 6.0.3); `/opt/homebrew/bin/python3.11` available but not needed for final runs. No packages installed.

| Suite / command (evidence file) | Collected / result | Failures / notes |
|---|---|---|
| Architecture + SOLID + qualification (`test_module_architecture`, `test_architecture_governance`, `test_solid_governance`, `test_v6_a02_architecture_debt`, `test_architecture_qualification`) — `regression/arch-solid-qualification-pytest-summary.txt` | **78 collected: 76 passed, 2 failed, 45 subtests passed** | `test_architecture_governance::test_real_alphadev_repository_read_only_evaluation` expects profile PASS; actual PARTIAL 1 `UNMAPPED_MODULE` (`tools/platform_assemble.py`). `test_architecture_qualification::test_current_repo_verdict_never_falsely_passes` asserts no `ARCH-DEBT-01` blocker; actual blocker present from the same profile gap. `test_v6_a02_architecture_debt` (6 tests) and `test_solid_governance` passed. |
| Canon + project standard (`test_canon_registry`, `test_project_standard`) — `regression/canon-project-standard-pytest-summary.txt` | **57 collected: 56 passed, 1 failed, 5 subtests passed** | `test_canon_registry::test_real_repository_ownership_overlay_schema_and_resolution` expects overlay `stale=0`; actual `stale=2` (see §5). |
| Release BOM + extraction + platform (`test_repo_extraction`, `test_release_bom`, `test_platform_release`) — `regression/release-bom-extraction-pytest.txt` (47 tests) | **47 passed** | Matches V6-A11 recorded 47 tests. |
| SQL/data boundaries/governance store (`test_data_boundaries`, `test_database_governance`, `test_governance_store`) — `sql/*.txt`, `regression/sql-release-summary.txt` | **32 passed** (combined SQL+release 79 passed, 29 subtests passed) | Disposable PostgreSQL only; no live DB. |
| Context/Factory/X-Plan (`test_governance_context`, `test_context_continuity`, `test_factory_context_integration`, `test_xplan_reconcile`, `test_xplan_dry_run`, `test_worktree_snapshot`) — `factory/context-xplan-pytest-summary.txt` | **41 passed** | 22 A08/context tests + 9 reconcile + 7 dry-run + 3 worktree snapshot; previously NOT_RUN regressions now run and pass. |
| Console/CI/coverage (`test_alphadev_console`, `test_governance_data`, `test_ci_governance`, `test_coverage_governance`, `test_coverage_governance_v6`) — `xplan-console/console-ci-coverage-pytest-summary.txt` | **102 collected: 101 passed, 1 failed** | `test_alphadev_console::test_collect_local_real_repository_validators_and_source_links` expects `architecture_governance=FAIL` with >=5 violations and old baseline findings; actual current HEAD is PARTIAL 1 violation / solid PARTIAL 5 / zero baseline debt. Collector tests 25+22=47 passed. |
| Governance qualification unit suite (`test_governance_qualification`) — `regression/governance-qualification-unit-pytest-summary.txt` | **10 collected: 7 passed, 3 failed** | 3 failures are stale pre-V6 expectations: expects architecture PASS, `INSUFFICIENT_EVIDENCE`/local-components-PASS verdict and old text rendering; actual current state is `LOCAL_GOVERNANCE_COMPONENTS_FAIL` / `GOVERNANCE_QUALIFICATION_NOT_ACHIEVED` due the profile/overlay regressions. |
| Document/wiki/AgentOps/prompt regressions (23 files) — `regression/document-wiki-prompt-pytest.txt` | **149 passed** | Confirms V6-A02 document refactor regression coverage (document worker, AgentOps, ingest, lint, wiki engine, status, prompt library). |
| Factory candidate adapter tests (`factory/tests/test_xplan_adapter.py --noconftest`) — `factory/factory-xplan-adapter-noconftest.txt` | **7 collected: 6 passed, 1 failed (env)** | 6 planner/binding tests pass; `test_task_spec_requires_approval_and_carries_binding` imports `agent_factory.client` → missing `temporalio`; factory `conftest.py` itself requires `temporalio` (full factory pytest NOT_RUN). |
| Full root suite (`pytest`) | **NOT_RUN** | Not rerun in V6-A12 (prior V6-A05 full run at old SHA `ea7b69c` took 897s: 755 collected, 751 passed, 4 failed, 0 skipped). Current targeted suites already expose additional failures above; full-suite count is not qualification evidence. |

No tests were modified or weakened by V6-A12. Full commands and raw outputs are under the evidence root.

## 2. Architecture debt, SOLID and qualitative review

### 2.1 Deterministic checks (independent)

| Check | Result |
|---|---|
| `python3 -m tools.module_architecture check --root . --policy architecture/module-boundaries.json --baseline architecture/dependency-baseline.json --json` | **PASS** — 106 modules, 180 edges, 0 violations, 0 module cycles, 0 context cycles, 0 unresolved imports, baseline 0, current 0, new 0, resolved 0, policy digest matches (`2cfae004a01c7b4b0f6c44aeee2f7a4ec6e2545fe6fa0d16185197335305de3f`), `solid_compliance_percentage=null`; `baseline_violations=[]`. |
| `python3 -m tools.module_architecture inventory …` | **INVENTORY** — 106 modules, 180 edges, 10 external deps, 0 violations/cycles; inventory snapshot matches baseline module count 106. |
| `python3 -m tools.architecture_governance validate --repo . --profile tests/fixtures/architecture_governance/alphadev-profile.json --format json` | **PARTIAL (not PASS)** — 1 violation: `UNMAPPED_MODULE` `tools/platform_assemble.py` (file_count 106, edge_count 218, source clean, 0 cycles, 0 forbidden imports). The profile fixture was updated by `b5f47d7` for earlier V6 tools but not for V6-A11's new `tools/platform_assemble.py`; `e15224d` registered it in `module-boundaries.json`/`dependency-baseline.json` only. |
| `python3 -m tools.architecture_governance validate --profile architecture/profile.json` (adopted generic profile) | **FAIL** — 7 violations (4 unmapped repo support files `.alpha-wiki/run.py`, `.codex/hooks/...`, `assets/...`; 3 `release_smoke.py` application→composition because generic profile maps all `tools/**` to application). This generic profile is not the qualification profile; recorded for completeness. |
| `python3 -m tools.solid_governance check --root . --profile library --observed-at 2026-12-24T13:10:00Z --format json` | **PARTIAL (not PASS)** — 5 unresolved findings (`UNMAPPED_MODULE`/`UNMAPPED_TARGET` for `tools/governance_store.py`, `tools/platform_assemble.py`, `tools/repo_extraction.py`, `tools/xplan_reconcile.py`); embedded `library` profile is stale and misses the 4 V6 tools. Baseline 0, ratchet new 0, policy digest matches embedded baseline (`60dd6b4d…`), `solid_compliance_percentage=null`, qualitative review remains `REVIEW_REQUIRED`. |
| Dynamic loader scan | **Factory `xplan.py` clean** (`TransitionPlanner` port in `xplan_port.py`, explicit CLI adapter; no `spec_from_file_location`/`exec_module`). **Two hidden file-path loaders remain elsewhere:** `tools/xplan_reconcile.py:730-770` loads `xplan_dry_run.py` via `importlib.util.spec_from_file_location` with a `click` stub when click is absent; `factory/src/agent_factory/governance_context.py:408-425` loads `tools/prompt_library.py` by file path from `plugin_root`. The existing harness dynamic scan checks only `factory/src/agent_factory/xplan.py`, so its `module_architecture.dynamic_coupling=PASS` is scope-limited and does not contradict this finding. |

Evidence: `architecture/*.json`, `architecture/dynamic-loader-scan.txt`.

### 2.2 Bounded independent qualitative SOLID/SRP/ISP/DIP review (not a compliance score)

Scope reviewed (read-only, line-numbered source): `tools/document_governance_core.py` (324), `tools/document_primitives.py` (382), `tools/document_validation.py` (305), `tools/document_worker.py`/`document_maintenance.py` (275/430), `factory/src/agent_factory/xplan_port.py` (17), `factory/src/agent_factory/xplan.py` (490), `tools/xplan_planner.py` (124), `tools/xplan_reconcile.py` (1599), `tools/governance_store.py` (1338), `tools/platform_assemble.py` (1229), `tools/governance_qualification.py` (5619), `tools/architecture_qualification.py` (3658), `tools/canon_registry.py` (6340), `tools/project_standard.py` (4452), `tools/solid_governance.py` (2691).

Positive observations:

- **ISP/DIP improvement in Factory:** `xplan_port.TransitionPlanner` is a single-method `Protocol` (`plan_transition(binding, observed, event)`); `tools/xplan_planner.py` is a pure stdlib deterministic implementation with an `XPlanDryRunPlanner` adapter; `factory/src/agent_factory/xplan.py` injects the port or uses an explicit CLI command adapter. This removes the previous file-path coupling from Factory's static graph and is a genuine dependency-direction improvement.
- **Cycle removal / downward primitives:** `document_governance_core.py` is shared by `document_worker.py` and `document_maintenance.py`; `document_primitives.py` and `document_validation.py` live in engineering governance and are consumed by Alpha-Wiki facades, removing the previous governance→wiki static edges and module cycle. Public APIs are preserved by re-exports; 149 related tests pass.
- **Pure structural validation:** `document_validation.py` functions (`check_broken_wikilinks`, `check_missing_reverse_links`, `check_orphans`, `check_required_frontmatter`, `check_duplicate_slugs`, `check_dependency_rules`, `check_cluster_links`, `check_agentops_state`) are small, deterministic, mostly stateless functions returning typed `LintFinding` objects.
- **Composition reuse:** `platform_assemble.py` delegates BOM validation to `tools.release_bom.validate_bom_file` and extracted artifact creation to `tools.repo_extraction.build_artifact`; no second BOM validator was introduced. `governance_store.py` uses the existing `analytics` tables/views and least-privilege grants; no new tables/roles were added.
- **No fabricated SOLID percentage:** policy and receipts keep `solid_compliance_percentage=null` and `solid_compliance_claimed=false`; static checks are explicitly limited.

Findings (bounded review; no critical security/correctness defect proven, but major maintainability/coupling findings remain — **Q03/Q04 qualitative review is not PASS**):

| Severity | Principle | Finding | Location / follow-up |
|---|---|---|---|
| **Major** | SRP / testability | `governance_qualification.py` is a 5,619-line monolith mixing schema validation, git helpers, fixture construction, 11 check families, evidence verification, rendering and CLI; several expectations are hard-coded to the V5 repository state and already fail at HEAD (architecture PASS, old verdict detail, release candidate NOT_RUN). `architecture_qualification.py` (3,658 lines) similarly assumes `ARCH-DEBT-01` absent and fails its current-repo test. | Split check families into modules/plugins and derive expected state from measured receipts; update expectations under owner review, not by weakening fail-closed checks. |
| **Major** | DIP / hidden coupling | `xplan_reconcile._load_plan_transition` uses `importlib.util.spec_from_file_location` plus `sys.modules["click"]` stubbing to load `xplan_dry_run.py` by path; `governance_context._load_prompt_library` loads `prompt_library.py` from `plugin_root` by path. Both are invisible to the static graph and bypass explicit ports. | Inject the planner/prompt-library ports or use a documented package/CLI contract; remove dynamic path loading before extraction/runtime qualification. |
| **Major** | Config/domain coupling | `release_bom.py` hard-codes compatibility matrix `[44, 45]`, rejecting AlphaDev's actual migration revision `2`; blocks BOM draft validation (sole finding). | Owner/controller reconcile compatibility matrix/contract with AlphaDev revision 2 under review; do not fake revision or weaken validator. |
| **Major** | SRP | `xplan_reconcile.py` (1,599 lines) mixes snapshot/binding normalization, acceptance-gate evaluation, planner loading, conflict detection, reconciliation, native binding creation and CLI. `governance_store.py` (1,338 lines) mixes projection/domain metric computation with PostgreSQL SQL string generation, `psql` subprocess execution and CLI (no repository port; SQL escaping helpers mitigate but do not replace parameterized/port boundaries). `platform_assemble.py` (1,229 lines) mixes tar/gzip artifact building, git hygiene, manifest/BOM assembly, contract pins, DB migration digesting, test execution, reproducibility and receipt emission (acceptable as composition root short-term, high SRP risk). `canon_registry.py` (6,340) and `project_standard.py` (4,452) are also monoliths. | Extract cohesive collaborators/adapters per bounded responsibility; keep CLI/composition thin. |
| **Medium** | DIP / global state | `document_primitives.py` holds mutable module-global `_refresh_provider` (provider registry) alongside parsing models and file-writing graph rebuilders; behavior depends on import order/monkeypatch state. `document_governance_core.py` combines policy parsing, git subprocess change collection, path safety, atomic writes and journal helpers with concrete `yaml`/`subprocess`/filesystem dependencies (cohesive low-level utility, but no interface boundary). `document_worker.py` keeps lazy imports of `document_maintenance` for hierarchy/plan/apply; static cycle is gone but runtime coupling remains one-way. | Prefer explicit provider/context injection; document compatibility rationale; consider splitting persistence/graph-rebuild helpers when extracted. |
| **Medium** | ISP/contract robustness | `TransitionPlanner` Protocol is focused (good ISP), but `xplan._invoke_planner` accepts `Any`/callable duck-typing and only checks `mode == "dry_run"`; returned mapping fields are not schema-validated at the port boundary. `runtime_checkable` checks method presence only, not signature/semantics. | Validate port output against a versioned planner schema/contract tests; keep adapter contract cases explicit. |
| **Minor** | Cohesion | `document_validation.py` imports concrete helpers from `document_primitives` (no port abstraction); acceptable for pure deterministic document checks. `document_governance_core.py`/`document_primitives.py` naming/structure is clear; no duplicate implementation of removed cycle modules was found. | No immediate change required; monitor for future duplication. |

**Qualitative verdict:** no SOLID compliance percentage is claimed; static checks are not proof of SOLID/SRP/ISP/DIP. Bounded review identifies major maintainability/coupling findings above; full real-project qualitative review remains `REVIEW_REQUIRED / NOT_RUN` for qualification.

## 3. Physical repository extraction (V6-A03 / fresh V6-A11)

### 3.1 Candidates (independent hygiene verification)

All 8 local candidate repositories (4 V6-A03 at source `5e779c6`, 4 fresh V6-A11 at source `53e20de`) were checked read-only: clean worktree, single `refs/heads/candidate/<repo>` ref, **0 remotes**, `git fsck --strict` 0 error lines, 0 unreachable objects, old source tip object absent. Receipts: A11 extraction `PASS / EXTRACTION_CANDIDATE_PRESERVED`, verification `PASS / CANDIDATE_VERIFIED`, `history_preserved=true`, messages/content preserved, source unchanged; A03 receipts likewise `PASS / CANDIDATE_VERIFIED`.

| Wave / component | Candidate HEAD SHA | Commits | Artifact | SHA-256 digest | Hygiene |
|---|---|---:|---|---|---|
| A03 `contracts` | `892d73a9aa10ffa61355e1002725dd8f83f375ed` | 18 | `contracts.tar.gz` | `sha256:bbfd913159921441f8ae95678c10e6358181dd117ecbda60ef0878a145a2ea57` | clean/no remotes/0 unreachable/old tip absent |
| A03 `governance` | `d2e8db29e097985d92c61c67b4a2d60f5a6013a7` | 21 | `governance.tar.gz` | `sha256:5ad711db14de710db904c5a2d78b1b1d8308839b05a9c4940bbd930383dda461` | same |
| A03 `agent_factory` | `d3e2f9a64fd240e72fcff236781834a1663078f9` | 30 | `agent_factory.tar.gz` | `sha256:9dfcaadc4cd6b8df30ff4dd5881bed3d9f65e54f624675065df09c0a1f0d7652` | same |
| A03 `platform` | `4ba3360384de976132618ee23a14bbfb649a3c1d` (P1 code `4ed84349…`) | 5 | `platform.tar.gz` | `sha256:4e10e3e5225971e4499c73bc4055db86bf75d211ad29ebfb5ef3a6e5c692fe28` | same |
| A11 `contracts` | `047b09df8785b81d849058b2c003a58452bd90d3` | 21 | `contracts.tar.gz` | `sha256:b21308c7154e150c561e3bf0b45ab1f67eec9a0eab0ade7740f6d3c1d6d72174` | same; 20 schemas (19 source + platform overlay) |
| A11 `governance` | `4f13648ea10218cde0a62a303db206d0f77f0137` | 29 | `governance.tar.gz` | `sha256:3b086d317388704b7523058bd3b9de0b58fc5fa00bc5be24d00fb29f99268b5d` | same; 8-module package scope |
| A11 `agent_factory` | `4720ebbc05fa3f1d4d226cffdf05b7b322c42d0a` | 32 | `agent_factory.tar.gz` | `sha256:3a55c88e1e7da29bf2b2a12a900a3fe9a18cd48b58f5986685d354b06d34c0b3` | same; offline wheel/sdist build recorded |
| A11 `platform` | `87917eef51ebf3bcab28ffc366002a55d54098f5` | 4 | `platform.tar.gz` | `sha256:8c34db96a469b540c5c437f30e996e49c46a0d829d89e9a457a8b2925058d12b` | same |

Recorded candidate tests (receipts inspected): contracts 4 OK; governance 139 run / 0 failures / 1 skipped (PyYAML) / 31 explicitly excluded `NOT_RUN_DEPENDENCY_OR_MONOREPO_SNAPSHOT`; factory layout 3 OK, stdlib imports OK, offline wheel/sdist built reproducibly, frozen offline sync **NOT_RUN** (`temporalio==1.36.1` absent from cache), full harness/Temporal/Docker **NOT_RUN**; platform 26 run / 0 failures / 1 skipped / 1 explicit monorepo extraction-plan test excluded. New repo release/extraction tests 47 passed. Evidence: `extraction/candidate-hygiene-independent.txt`, `release-bom-extraction-pytest.txt`.

### 3.2 BOM validator and admission (independent)

- Candidate BOM: `release/release-bom.candidate.json` (`alphadev.release-bom/1`, `release_id=alphadev-v6-a11-local-candidate-2026.12.24`, source `53e20de9f85f3313f8a805ceca89bd032d95464f`, candidate/platform SHA `87917eef…`, BOM sha256 `e2008f85…`, integration receipt sha256 `33557691…`).
- Independent `tools.release_bom validate --mode draft --artifact-root <A11>/artifacts --source-sha 53e20de…` → **`status=FAIL`, `verdict=REJECTED`, `acceptance_status=NOT_RUN`; sole finding `INCOMPATIBLE_DATABASE_REVISION` (`database_revision 2 is outside supported matrix [44, 45]`); `artifact_verification=PASS`, 11/11 artifact checks PASS.** No other findings.
- Independent artifact rebuild (`tools.platform_assemble build-artifacts` into V6-A12 evidence dir, fixed `--observed-at 2026-12-24T00:00:00Z`) → **11/11 rebuilt artifact digests match BOM**; recorded two-rebuild reproducibility `all_artifacts_identical=true`, `rebuild_count=2`.
- Integration receipt (`release/integration-receipt.json`, `alphadev.platform-integration/1`): 11 components bound; source SHA binding PASS; component SHAs/versions PASS; contract pins PASS (governance 20 schemas, factory 1, platform 3; contracts 1.0.0 at `047b09df…`); exact dependency pins and acyclic graph PASS; database revision 2 / 9 migrations through `analytics/migrations/0002_governance_read_model.sql` PASS locally (no live DB); 4 extracted + **7 co-located** (`core`, `context`, `knowledge`, `quality`, `analytics`, `console`, `integrations`); 13 NOT_RUN items; admission decision **`LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED`**; claims `remote_repository_created=false`, `remote_push_performed=false`, `package_published=false`, `platform_release_qualified=false`, `production_ready=false`.
- Candidate source SHA `53e20de` is 2 commits behind evaluated HEAD `e15224d`; HEAD's only change after V6-A11 release commit is architecture boundary registration (`e15224d`), which itself caused the profile/overlay regressions in §2/§5.
- No remote repositories, pushes, package publication or deployments were created/performed; candidate remotes are 0.

## 4. Coverage and CI governance (V6-A05)

- Evidence root: `.../v6-a05-coverage-ci-evidence-20261224/`; candidate commit `ea7b69c7d03ec01af923882128143f7316398175` (worktree commit; **not an ancestor of HEAD**, re-applied as `b40c3c1`; workflow/coverage tool/test file contents are identical to HEAD, but evidence exact-SHA binding is to `ea7b69c`).
- Collector module coverage receipt: `tools/coverage_governance.py` **2101/2182 = 96.29% line**, **1188/1258 = 94.44% branch**, gate PASS, 47 tests passed, coverage.py 7.13.4 — bound to `ea7b69c`, therefore **STALE relative to HEAD `e15224d`**; collector file is unchanged since `ea7b69c`, but exact-SHA evidence for HEAD was not produced. Fresh independent rerun of collector tests at HEAD: **47/47 pass** (25 existing + 22 V6 tests).
- Full root coverage receipt (`tools`, `scripts`, 59 files): **26035/36375 = 71.57% line**, **11382/17656 = 64.47% branch**, gate **FAIL** (below 80/75; 26 unauthorized excluded lines), 755 collected / 751 passed / 4 failed / 0 skipped at `ea7b69c`; **STALE relative to HEAD** and not current coverage.
- Factory coverage: **NOT_RUN** (offline `uv sync` blocked by missing `temporalio==1.36.1`, harness extra absent). X2B coverage: **NOT_RUN** (read-only probe found no native report; external CI not accessed). 4Prime coverage: **NOT_RUN** (no coverage config/report in accessible checkouts; site checkout absent). No fabricated reports.
- Evidence manifest: 67/67 artifact digests/sizes match recorded manifest.
- `.github/workflows/governance.yml` exists (sha256 `48cc738510d9b334a04344dfa32ceb4ca80e3f92217712ee009f6822421c452d`, 4 jobs `collect-evidence`, `governance-fast-mr`, `governance-full-qa`, `governance-release`; triggers PR/push/schedule/dispatch; no deploy job, no environment, no secrets, no push/railway/curl); YAML parses with `/usr/bin/python3` PyYAML; existing `plugin-ci.yml`/`pages.yml` hashes unchanged vs base `5e779c6`. **Hosted CI execution is NOT_RUN / not wired to a pushed pipeline**; prior local `ci_governance` ledgers honestly FAIL (Fast MR 2 failed/1 passed; Full QA 2 failed/4 not-run/3 passed; Release 3 failed/7 not-run/3 passed without prior ledger) and `timing_projection` values are design budgets only.
- Evidence: `coverage-ci` checks in `harness` receipt, `xplan-console/console-ci-coverage-pytest-summary.txt`, `sql`/`regression` logs; raw A05 evidence files.

## 5. Canon ownership and project adoption (V6-A06)

### 5.1 Real canon validation/verify with `/usr/bin/python3` (PyYAML 6.0.3)

- `discover`: 89 records (`yaml_policy` 46, `json_schema` 21, `sql_schema` 3, `migration` 9, `adr` 7, `agents_standard` 1, `coverage_policy` 2); tracked 89/untracked 0; file hashes verified 89/89; idempotent; skipped secret-like 0, too-large 0.
- `validate --repo .` (with overlay) → **FAIL**, 2 violations `OWNERSHIP_OVERLAY_STALE`:
  - `architecture/dependency-baseline.json` expected `c23b451f…` vs actual `713b532f…`;
  - `architecture/module-boundaries.json` expected `a6d9052f…` vs actual `800aa174…`.
  - Summary: records_checked 89; overlay entries 88, applied 86, stale 2, unknown_paths 0, conflicts 0; owner_resolved 79 / owner_unknown 10; consumers_resolved 51 / consumers_unresolved 38; errors 2.
- `verify --registry <discover output>` → **FAIL** with same 2 stale violations; evidence refs checked 175.
- `validate --no-ownership-overlay` → **PASS** 0 violations (89 records, owners/consumers all UNKNOWN/UNRESOLVED) — proves the failure is the stale overlay, not malformed records.
- Overlay schema/validity itself is valid (`valid=true`, schema `alphadev.canon-ownership/1`), 88 entries; 7 owner-unknown entries are ADRs; current overlay sha256 `9f99280d9aca6df28e466e53e8fb37fb552f91d2cf96bf6c8919db5c86ef094b` (blob `1f561431…`). The 2 stale entries were changed by `e15224d` after the last overlay refresh (`53e20de`); controller must refresh the overlay under review.
- Previous V6-A06 evidence at `664420e` had 84 records/84 entries, 0 stale, 77/7 owners, 50/34 consumers, PASS; current HEAD has 89 records/88 entries and 2 stale. No live/Stage/DB writes.

### 5.2 Adoption, GAP-06 and negative fixtures

- `tools.project_standard validate --target .` → **PASS**, findings `[]`; manifest 16 managed (15 generated + 1 preserved `AGENTS.md`, status MATCH), 15 canon refs, 6 gates, 9 roles; profile `utility`, mode `existing-project-incremental`; `alphadev.yaml` sha256 `89f65b46…`, manifest sha256 `40e30361…`.
- `tools.project_standard render-context --target .` → **PASS**, `alphadev.project-context/1`, canonical refs/hashes resolved (architecture profile `29b50126…`, coverage policy `eea3ab78…`).
- GAP-06: `governance/gap06-integration.json` status `LOCAL_METADATA_READY`, metadata-only; 5/6 artifact hashes match current files, but its `governance/canon-ownership.json` reference is stale (`79c92879…`, 84 entries vs current `9f99280d…`, 88 entries); prompt registry and Factory files were not modified; GAP-06 shared prompt-registry integration remains pending owner.
- Breaking API/event negative fixtures rejected: evidence receipts show OpenAPI breaking diff FAIL with 10 violations (`API_PATH_REMOVED`, `API_OPERATION_REMOVED`, `API_REQUEST_REQUIRED_FIELD_ADDED`, `API_RESPONSE_REMOVED`, `API_REQUIRED_PARAMETER_REMOVED`, etc.), event breaking diff FAIL with 3 violations (`EVENT_SCHEMA_TYPE_CHANGED`, `EVENT_ENUM_VALUE_REMOVED`, `EVENT_REQUIRED_PROPERTY_ADDED`), invalid YAML FAIL `YAML_DUPLICATE_KEY`; harness negative controls `nc.breaking_api_change` and `nc.breaking_event_schema` rejected. Additive OpenAPI diff PASS (11 additive/0 breaking), compatible event diff PASS.
- Remaining unresolved ownership: 10 records with UNKNOWN owner (7 ADRs + 3 newer records), 38 records with UNRESOLVED consumers; no individual human/team owner metadata exists in repo; overlay must be refreshed for the 2 stale architecture files.
- Evidence: `canon-adoption/canon-*.json`, `project-standard-*.json`.

## 6. SQL, disposable replay and live DB (V6-A07)

- `tools.data_boundaries validate --root . --format json` at HEAD → **PASS** 12/12 checks, 0 violations; 8 schemas, 37 tables, 15 views, 8 NOLOGIN roles, task authority X-PLAN, writable_tables=[].
- `tools.data_boundaries replay --root . --temp-root <short approved temp>` at HEAD → **PASS** 21/21 checks, 0 violations; 11 SQL files applied (2 role/schema files, 9 module migrations, 1 grant file); 12 cross-module write/base-read denials PASS; idempotent upserts, deferred acceptance constraint, analytics read-model consistency PASS; disposable cluster removed, no existing server/network listener. (First attempt using a deep evidence temp path failed with `PG_CTL_START_FAILED` because Unix socket path exceeded 103 bytes — environment path length, rerun with short temp root PASS; record both honestly.)
- `test_governance_store.py` → **6/6 PASS** including disposable PostgreSQL persistence/read-model tests; full SQL group 32 passed.
- A07 evidence at source `5382d10` (not HEAD): `database/alphadev/**` has **empty Git diff** from `5382d10` to HEAD `e15224d`, so schema/migrations content is unchanged; exact-SHA evidence binding is historical. Catalog fingerprint `b0778cc47d42d142d76efa96728806b2261b0c13a1062f6f0c52c1fa545fa0af` matches expected/reproduced/observed disposable catalogs (37 tables, 239 constraints, 21 indexes, 2 functions, 2 triggers, 83 grants); migration replay PASS 12 files; upgrade compatibility 0001→0002 PASS adds 2 indexes; drift negative fixtures PASS; static parser diagnostic records 89 known normalization differences; `probe_live_catalog` window-function SQL defect recorded as tool defect.
- Live X2B/live catalog: **`BLOCKED` / `NOT_RUN`** — `OWNER_DSN_AUTHORIZATION_REQUIRED`; no connection attempt, no read of X2B tables/secrets, no migration execution; no live DB access claimed. Disposable local PostgreSQL only.
- Evidence: `sql/data-boundaries-static.json`, `sql/data-boundaries-replay.json`, `sql/governance-store-pytest.txt`, A07 receipts.

## 7. Factory/context integration and runtime (V6-A02 / A08 / A04)

- **A02 planner port:** `factory/src/agent_factory/xplan.py` has no `spec_from_file_location`/`exec_module`; `xplan_port.TransitionPlanner` Protocol is implemented by `tools.xplan_planner.XPlanDryRunPlanner`; `propose_transition` injects planner or uses explicit CLI adapter; 6/6 `test_v6_a02_architecture_debt` pass (including default CLI adapter parity and injected planner); `test_xplan_dry_run` 7 + `test_xplan_reconcile` 9 pass. Factory adapter tests: 6/7 pass, 1 blocked by missing `temporalio` (`agent_factory.client` import); full factory pytest collection blocked by `factory/tests/conftest.py` importing `temporalio`.
- **A08 continuity:** `test_governance_context` 7, `test_context_continuity` 10, `test_factory_context_integration` 5 pass (22 total); binding receipt, stale delta/reconciliation, compaction/resume, acceptance-gate bypass block, historical wiki non-authoritative, real-Git scenario covered; `worktree_snapshot` 3 pass. Factory harness/Temporal/live/Docker tests **NOT_RUN** (missing `pydantic`/`temporal_agent_harness`/`temporalio`, no Temporal server/network).
- **A04 runtime (prior read-only evidence verified, not re-probed):** receipt file sha256 matches recorded `4c2911f9…`; receipt_sha256 `fd79aaca…`; verdict `BLOCKED_OWNER_ACTION_REQUIRED` / `BLOCKED_EX02` / `BLOCKED_WITH_LIVE_READ_ONLY_EVIDENCE`; Railway runtime deployment **CRASHED**, harness deployment SUCCESS but container PID 1 restart loop; container env `TEMPORAL_API_KEY` expired (`exp 2026-12-15T20:35:25Z`) while service variable store has active rotated key (`exp 2027-03-23T09:47:31Z`); `FACTORY_SOURCE_SHA` container `a560442…` vs service variable `4a7d018…` metadata mismatch; Temporal queues `factory-code`, `factory-coordinator`, `session-manager`, `bsc-batch` all **0 pollers** (workflow+activity); billing blocker ruled out (`plan=PRO`, `isTrialing=false`, `hasExhaustedFreePlan=false`); Harness² auth **BLOCKED** (`SSH_TRANSPORT_UNAVAILABLE`, vault identity `BLOCKED`), offline profile check 39/39; no mutations performed. **Live runtime remains BLOCKED; owner-authorized redeploy/credential/metadata action required; no runtime qualification.**
- Evidence: `factory/*.txt`, A04 receipt JSON.

## 8. X-Plan read-only evidence and Console (V6-A09 / A10)

### 8.1 A09 X-Plan operational (historical read-only live evidence verified)

- Evidence manifest 10/10 file digests match; probe window `2026-12-24T11:17:18Z`–`11:26:39Z`, base `5e779c6` (pre-HEAD; historical).
- Live read-only auth via Keychain (`key_present=true`, rc 0; value never logged): `GET /settings/version` 200 API **1.15.0**; `/docs/json` 200 OpenAPI **3.0.3**, 450 paths, sha256 `1c6af902…`; `/projects` 200: `ratexai.DB`, `ratexai.H2REC`, `ratexai.TD`, `ratexai.X2B` — **no 4Prime project**; X2B project 5 columns, 20 labels, 0 custom fields; board 64 issues snapshot sha256 `f8f99cf5…`; X2B-69 id 637 `columnId=7` (Todo/unstarted), `updatedAt=2026-11-20T23:09:07.414Z`, no type/assignee/delegate/labels/field values/links/development; 0 custom fields/webhooks/agent-runs/Git settings enabled=false.
- GitLab read-only: MR **!449** `state=opened`, `draft=true`, source `fix/x2b-69-gitleaks-derivative-20261223` → `main`, head `0e2d9c5880893287169c7056af706976309dd437`, pipeline `3238237214` `success`, `has_conflicts=false`, `merge_status=unchecked`; 4prime-app open issues 0. X2B-69/MR !449 remains **EX-04 conflict/unresolved**; no duplicate task/MR.
- Reconciliation receipt `xrec-d4147c716396e2e8`: `NO_CHANGE`, acceptance `NOT_ACCEPTED`, `planned_write_count=0`, `writes_performed=false`, `network_used=false`, `live_calls_performed=false`; even authorized-flag run has `planned_writes=[]`. **Write/reconciliation execution authorization absent (owner gate); no writes performed.**
- Unit tests: `test_xplan_reconcile` 9 pass at HEAD (mapping/idempotency/Factory fragment/board-Done≠accepted/STALE_SHA/SKIP_CONFLICT/authorized dry-run payload/no-network/no-default-write).
- Evidence: A09 evidence JSONs; `factory/context-xplan-pytest-summary.txt`.

### 8.2 A10 Console live local integration

- Prior evidence at commit `1765a5b` (historical; 18 tests OK there, screenshots desktop 1440×1100 + mobile 390×844, 10 PNG files valid; browser QA headless Chrome loopback only; source links 82 relative + 99 evidence refs resolved, 0 broken, 2 external missing provenance refs; deterministic repeat sha `57aca6a5…`; schema 0 errors). This evidence is **STALE relative to HEAD `e15224d`** (facts then: 97 modules/6 baseline/5 arch violations/48 canon/8 migrations; now 106 modules/0 baseline/1 arch unmapped/89 canon/9 migrations).
- Current HEAD console tests: **17/18 pass, 1 failed** (`test_collect_local_real_repository_validators_and_source_links` asserts old `architecture_governance=FAIL` >=5 violations and baseline findings; actual PARTIAL 1 violation / solid PARTIAL 5 / zero baseline debt).
- Fresh independent `collect-local --repo-root . --no-evidence-index` at HEAD twice: byte-identical sha256 `43298d62f4ca50634c3e84da7b897f8607263baf566aea75295e7fabbda3c635`; `validate_view_model` errors `[]`; schema valid; dataset label binds exact HEAD; sources: `governance_telemetry OK/CURRENT`, `analytics_snapshot MISSING`, `coverage_receipt NOT_RUN`, `quality_receipt NOT_RUN`; architecture items: `module_architecture_ratchet PASS 0`, `architecture_governance PARTIAL 1`, `solid_governance_static_ratchet PARTIAL 5`, findings 6 (5 `SOLID_SOC_UNMAPPED` + 1 layer unmapped), no SOLID compliance percentage. Honest states preserved; no fabricated PASS/zero.
- Evidence: `xplan-console/local-view-model-head*.json`, `determinism-head.txt`, A10 evidence notes/screenshots.

## 9. Release BOM candidate identity and checks (V6-A11)

- **Release ID:** `alphadev-v6-a11-local-candidate-2026.12.24`
- **Source SHA bound by candidate:** `53e20de9f85f3313f8a805ceca89bd032d95464f`; **platform/candidate SHA:** `87917eef51ebf3bcab28ffc366002a55d54098f5`; **evaluated HEAD:** `e15224d…` (2 commits later; only boundary registration changed).
- **Artifacts / BOM digests:** `release/release-bom.candidate.json` sha256 `e2008f850d3e6a5c02164bd72228acc09190a668c58196595bb03295f3b63fed`; `release/integration-receipt.json` sha256 `335576916a8aaf46d6a1417bfcb05b6ac84f8e33df9068cb939dfefd5c454959`; `release/candidate-manifest.json` sha256 `57146ccd…`; `tools/platform_assemble.py` sha256 `ce20b132…`; `contracts/platform-integration.schema.json` sha256 `8d93d142…`.
- **11 components (4 extracted + 7 co-located):**

| Component | Version | Git SHA | Artifact digest |
|---|---|---|---|
| `agent_factory` | `0.1.0` | `4720ebbc05fa3f1d4d226cffdf05b7b322c42d0a` | `sha256:3a55c88e1e7da29bf2b2a12a900a3fe9a18cd48b58f5986685d354b06d34c0b3` |
| `analytics` (co-located) | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `sha256:10cdaf00e253504557940003b219ec255ef0df4ef5c32d2ca644b4ea9fa7fa15` |
| `console` (co-located) | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `sha256:8ca46d28cb3050b7d50a49b5e700dc0631a58f3af2c0a3c0e8b423b8bc61508a` |
| `context` (co-located) | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `sha256:f5b8f8b22a646c71e26b17dd2ceebd63668c49520309d15b69343a2b1c0cede9` |
| `contracts` | `1.0.0` | `047b09df8785b81d849058b2c003a58452bd90d3` | `sha256:b21308c7154e150c561e3bf0b45ab1f67eec9a0eab0ade7740f6d3c1d6d72174` |
| `core` (co-located) | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `sha256:d619a6f66732643de8becd02f14fdccd7865b8cd053884a2ff4eb73b99561e72` |
| `governance` | `0.1.0` | `4f13648ea10218cde0a62a303db206d0f77f0137` | `sha256:3b086d317388704b7523058bd3b9de0b58fc5fa00bc5be24d00fb29f99268b5d` |
| `integrations` (co-located) | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `sha256:567b578c014619584a985d95d540bd5043fb158de94c284e5cf4f5aa93e3fcac` |
| `knowledge` (co-located) | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `sha256:7159dd3d771672a988d6a094391fc4b983c87fa5c23034257542efaf30173c67` |
| `platform` | `0.1.0` | `87917eef51ebf3bcab28ffc366002a55d54098f5` | `sha256:8c34db96a469b540c5c437f30e996e49c46a0d829d89e9a457a8b2925058d12b` |
| `quality` (co-located) | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `sha256:5aa03b801c9d13fcd732a29b1f3accb8aaedcf64d6533b46c42aaee50f47683b` |

- **Dependency graph:** exact pins, acyclic (`platform` depends on all 10; others on `contracts`/`knowledge`/`governance`/`analytics`); `compatibility.contract_version=1.0.0`; DB revision 2; acceptance status `NOT_RUN`; integration receipt status `UNKNOWN` (draft permitted).
- **BOM validator result:** FAIL/REJECTED solely `INCOMPATIBLE_DATABASE_REVISION`; artifact verification 11/11 PASS. Owner/controller must reconcile `tools/release_bom.py` matrix `[44,45]` with AlphaDev revision 2; V6-A12 did not edit the validator.
- **Admission:** `LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED`. No fake 11-repo completion; no remote/push/deploy.
- Evidence: `release-bom/independent-bom-validation.json`, `release-bom/independent-artifact-build.json`, `release-bom/independent-artifacts/`, A11 receipts.

## 10. Updated 48-check governance qualification matrix (independent rerun)

Primary rerun: `tools.governance_qualification qualify --root . --observed-at 2026-12-24T00:00:00Z --out <evidence>/harness/governance-qualification-e15224d-venv312.json` using the offline Python 3.12 venv (so context regression tests run and pass; fixed observed_at matches V6 evidence convention). Result: **verdict `NOT_QUALIFIED`**, **verdict_detail `LOCAL_GOVERNANCE_COMPONENTS_FAIL / FULL_ENGINEERING_QUALIFICATION_NOT_ACHIEVED`**, `qualification_state=GOVERNANCE_QUALIFICATION_NOT_ACHIEVED`, `status=COMPLETED_WITH_FINDINGS`, local governance components **FAIL**, **48 checks: 36 PASS / 2 FAIL / 3 PARTIAL / 5 NOT_RUN / 1 UNKNOWN / 1 BLOCKED**, **43/43 negative controls rejected**, 10 blockers, 7 risks, receipt schema PASS.

Comparison run with system `python3` 3.15.2 at observed_at `2026-12-24T13:10:00Z` (`harness/governance-qualification-e15224d.json`): **34 PASS / 3 FAIL / 3 PARTIAL / 6 NOT_RUN / 1 UNKNOWN / 1 BLOCKED**, **42/43 negative controls rejected** (`nc.coverage_regression` baseline fixture freshness >24h at 13:10; and `context_continuity.existing_regression_tests` NOT_RUN because system Python lacks pytest/click). Same verdict (`NOT_QUALIFIED / GOVERNANCE_QUALIFICATION_NOT_ACHIEVED`). The difference is environment/time only; primary matrix above is the more complete run.

### 10.1 Non-PASS checks (primary run)

| Check | Status | Finding |
|---|---|---|
| `canon.validation_real_repo` | **FAIL** | Real canon validation fails with 2 `OWNERSHIP_OVERLAY_STALE` entries (`architecture/dependency-baseline.json`, `architecture/module-boundaries.json`) at HEAD `e15224d`. |
| `architecture.alphadev_baseline` | **PARTIAL** | Profile validation PARTIAL; 1 `UNMAPPED_MODULE` `tools/platform_assemble.py` (profile fixture stale after V6-A11). |
| `solid.real_repo_probe` | **PARTIAL** | Library probe PARTIAL; 5 unresolved `UNMAPPED_MODULE`/`UNMAPPED_TARGET` findings from stale embedded profile; baseline new 0; `solid_compliance_percentage=null`. |
| `release_bom.real_platform_candidate` | **PARTIAL** | Real candidate `release/release-bom.candidate.json` found but not independently qualified; BOM validator FAIL/REJECTED; 7 co-located. |
| `contracts.live_projects_unknown` | **UNKNOWN** | X2B/4Prime live contracts not re-verified live (read-only prior evidence only). |
| `database.x2b_probe_evidence` | **NOT_RUN** | Prior read-only X2B probe only; live catalog/DSN absent; live DB validation UNKNOWN/NOT_RUN. |
| `coverage.missing_report_and_real_project` | **NOT_RUN** | No current-HEAD real native full-project coverage report tracked. |
| `coverage.module_scoped_evidence` | **FAIL** | Harness still cites old V4 module-scoped 70.1%/60.57% at SHA `9a7872d…` → gate FAIL (not current full coverage; V6-A05 has newer 96.29%/94.44% at stale `ea7b69c`, full 71.57%/64.47% FAIL). |
| `console.ui_evidence_boundaries` | **NOT_RUN** | Prior evidence screenshots present; live APIs not qualification evidence; harness notes mobile/small-viewport QA NOT_RUN (A10 evidence contains mobile screenshots but is historical/stale). |
| `preservation.baseline_test_suites` | **NOT_RUN** | Harness intentionally does not convert test counts into qualification; independent regression results are in §1. |
| `runtime.live_environment` | **BLOCKED** | Prior M0/EX-02 evidence: Railway crash-loop, Temporal 0 pollers, Harness API refused; not re-probed (no network). |
| `independent_acceptance.qualification_gates` | **NOT_RUN** | QUAL-05..13, G01–G15, independent acceptance not completed; CONTROLLED_OPERATIONAL_READY NOT ACHIEVED. |

All other 36 checks PASS, including `preservation.*` (required commits, ancestors, clean tree, 71 base tests preserved), `canon.discovery_real_repo` (89 records), `canon.secret_large_skips`, OpenAPI additive/event compatible controls, `project_profile.real_repo` (adopted profile PASS), project standard fixtures, database fixtures/static/replay (21/21), architecture valid fixture/exception controls, `module_architecture.baseline_debt`/`ratchet` (zero debt, 106 modules) and `dynamic_coupling` (factory xplan only; see §2 hidden loader caveat), SOLID policy/fixture/adapter controls, coverage fixture/changed-lines controls, context binding/compaction/regression tests, console fixture/stale/missing/loopback controls, release BOM draft/RC fixture controls, evidence valid manifest control, negative controls all rejected, receipt schema.

### 10.2 Changes vs V5 48-check baseline (explained)

- `architecture.alphadev_baseline`: V5 FAIL (5 legacy violations) → now **PARTIAL** (legacy debt eliminated; 1 new unmapped `tools/platform_assemble.py`). Module ratchet improved from 6 baseline findings/1 new unmapped in V5 to **0 baseline / 0 new / 0 cycles**.
- `solid.real_repo_probe`: V5 PASS (5 baselined legacy findings visible) → now **PARTIAL** (embedded profile stale for 4 V6 tools → 5 unresolved findings; ratchet new 0).
- `canon.validation_real_repo`: V5 PASS (77 records, owners/consumers all UNKNOWN) → now **FAIL** (89 records, adopted overlay resolves 79 owners/51 consumers but 2 stale entries after `e15224d`).
- `project_profile.real_repo`: V5 NOT_RUN (no adoption) → now **PASS** (adopted `alphadev.yaml`/manifest validate/render PASS).
- `context_continuity.existing_regression_tests`: V5 NOT_RUN (system Python missing pytest/click) → now **PASS** (offline venv runs tests; system-python run still NOT_RUN).
- `release_bom.real_platform_candidate`: V5 NOT_RUN → now **PARTIAL** (real populated candidate exists but validator rejects DB matrix and 7/11 co-located; harness blocker text `RELEASE-01` still describes no candidate, a stale harness message).
- `coverage.module_scoped_evidence`: remains FAIL; harness cites V4 receipt 70.1%/60.57% at old SHA, not V6-A05's 96.29%/94.44% (also stale at `ea7b69c`) and not current full coverage (71.57%/64.47% FAIL at `ea7b69c`).
- `negative_controls`: 43/43 rejected in primary run; `preservation.baseline_tests_preserved` reports 71 base/96 HEAD test files.

## 11. Negative controls and fail-closed controls

- **Governance harness:** **43/43 negative controls rejected** (primary venv312 run), including all required cases: invalid YAML (JSON-compatible + real PyYAML), breaking OpenAPI diff, breaking event schema, stale generated client/reference, public-web SEO role missing, missing SQL constraint, incompatible migration, schema drift, destructive unapproved migration, unauthorized cross-module grant, missing migration file, writable X-Plan state, forbidden domain dependency, circular dependency, infrastructure leak, expired/out-of-scope exceptions, invalid profile, SOLID forbidden import/incompatible adapter, coverage below policy/unauthorized exclusion/regression/critical module/test-counts-only, stale contract after compaction, acceptance bypass blocked, changed SQL/architecture/coverage invalidation, invalid BOM/unpinned dependency, wrong candidate SHA/source SHA, stale/unpinned RC BOM, evidence missing/stale/wrong-SHA/tampered/pipeline-only/docs-folder/missing-ref. (System-python run at 13:10 had 42/43 solely because coverage fixture report freshness expired at that clock time; see §10.)
- **Architecture qualification harness (independent rerun at HEAD, `--observed-at 2026-12-24T00:00:00Z`, offline venv312):** exit 1; **verdict `NOT_QUALIFIED`**, `verdict_detail=LOCAL_GOVERNANCE_COMPONENT_FAIL / ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED`, `status=COMPLETED_WITH_FINDINGS`; **41 checks: 30 PASS / 2 FAIL / 3 PARTIAL / 4 NOT_RUN / 1 UNKNOWN / 1 BLOCKED**; **23/23 negative controls rejected**; 8 blockers (`EX-02-RUNTIME`, `LIVE-PROJECTS-01`, `COVERAGE-01`, `RELEASE-01`, `ACCEPTANCE-01`, `SOLID-01`, `CONTEXT-01`, `ARCH-DEBT-01` FAIL). Its retained baseline-test failures are `test_architecture_governance` (18 tests run, 1 failed: real profile PARTIAL 1 unmapped) and `test_canon_registry` (34 tests run, 1 failed: overlay stale 2); non-PASS checks also include `architecture_governance.alphadev_baseline` PARTIAL 1, `release_bom.real_platform_candidate` PARTIAL (candidate found, not qualified), `coverage.real_project` NOT_RUN, `runtime.live_environment` BLOCKED, and prior external X2B/4Prime architecture evidence PARTIAL/UNKNOWN (not re-run). Receipt: `harness/architecture-qualification-e15224d.json`.
- **Breaking API/event fixtures:** direct receipts FAIL with 10 OpenAPI breaking violations and 3 event breaking violations; invalid YAML FAIL `YAML_DUPLICATE_KEY`; no false-safe PASS observed.

## 12. GOV-G1–G11 proposed statuses (report only; canonical gates not edited)

| Gate | Proposed status at HEAD `e15224d` | Evidence / reason |
|---|---|---|
| GOV-G1 canon/contract registry | **LOCAL_PARTIAL / STALE_OVERLAY (validation FAIL)** | 89 records discovered/verified; breaking/additive/event/YAML negative controls PASS; canon validation FAIL with 2 `OWNERSHIP_OVERLAY_STALE`; 10 owners UNKNOWN, 38 consumers UNRESOLVED; GAP-06 overlay hash stale; CI enforcement not wired. |
| GOV-G2 architecture dependency rules | **LOCAL_PARTIAL / PROFILE_MAPPING_GAP** | Module ratchet PASS 0 violations/0 cycles/0 new over 106 modules; architecture_governance real profile PARTIAL 1 `UNMAPPED_MODULE` (`tools/platform_assemble.py`); adopted generic profile FAIL 7; hidden dynamic loaders remain in xplan_reconcile/governance_context. |
| GOV-G3 SQL DB governance | **LOCAL_STATIC_PASS / LIVE_NOT_RUN** | Static PASS 12/12; disposable replay PASS 21/21; governance_store 6/6; catalog fingerprint PASS on disposable cluster (A07 source `5382d10`; DB files unchanged to HEAD); live X2B catalog BLOCKED `OWNER_DSN_AUTHORIZATION_REQUIRED`. |
| GOV-G4 module PostgreSQL boundaries | **LOCAL_DISPOSABLE_REPLAY_PASS / LIVE_NOT_RUN** | 8 schemas/37 tables/15 views/8 roles; replay 21/21 PASS including 12 cross-module denials, idempotency, deferred acceptance, analytics consistency; no live DB mutation. |
| GOV-G5 coverage | **LOCAL_COLLECTOR_PASS / STALE_AT_HEAD / FULL_COVERAGE_FAIL / HOSTED_CI_NOT_RUN** | Collector 47 tests pass; V6-A05 collector receipt 96.29%/94.44% PASS at stale `ea7b69c`; full tools/scripts 71.57%/64.47% FAIL at `ea7b69c`; Factory/X2B/4Prime NOT_RUN; workflow valid but hosted CI NOT_RUN. |
| GOV-G6 governance telemetry read model | **LOCAL_PASS / LIVE_ADAPTER_NOT_RUN** | `test_governance_data` 11 pass; governance_store persistence/read-model 6 pass on disposable PostgreSQL; no live DB/API/UI adapter; read model console collector works deterministically locally. |
| GOV-G7 bounded contexts / extraction | **LOCAL_RATCHET_PASS / LOCAL_CANDIDATES_ONLY / 7_COLOCATED** | 106 modules/180 edges/0 cycles/0 violations; A03/A11 4 extracted candidates clean/history preserved/no remotes; 7 components remain co-located; no remote repo creation/push. |
| GOV-G8 release BOM | **LOCAL_CANDIDATE_ASSEMBLED / VALIDATOR_BLOCKED / ADMISSION_NOT_GRANTED** | 11-component populated candidate; artifacts 11/11 PASS and independent rebuild 11/11 match; reproducibility PASS; contract pins/DB rev 2 PASS; BOM validator FAIL/REJECTED sole `INCOMPATIBLE_DATABASE_REVISION`; admission NOT_GRANTED. |
| GOV-G9 standard/CI/context/console | **LOCAL_PARTIAL / HEAD_REGRESSIONS / LIVE_ADOPTION_NOT_RUN** | Project standard validate/render PASS; context/xplan tests 41 pass; console fresh collect deterministic/schema valid; 1 console test fails stale assertion; SOLID/arch profile stale; canon overlay stale; hosted CI not run; external adoption dry-run only. |
| GOV-G10 independent architecture qualification | **LOCAL_HARNESS_PARTIAL / NOT_QUALIFIED** | Independent 41-check rerun: 30 PASS/2 FAIL/3 PARTIAL/4 NOT_RUN/1 UNKNOWN/1 BLOCKED, 23/23 negative controls rejected, 8 blockers incl. `ARCH-DEBT-01` FAIL; baseline tests fail on profile gap and stale overlay; verdict `NOT_QUALIFIED / ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED`; real full coverage/release/runtime not qualified. |
| GOV-G11 final governance qualification | **LOCAL_COMPONENTS_FAIL / NOT_QUALIFIED** | Independent rerun: 36 PASS/2 FAIL/3 PARTIAL/5 NOT_RUN/1 UNKNOWN/1 BLOCKED, 43/43 negative controls, 10 blockers, verdict `NOT_QUALIFIED / GOVERNANCE_QUALIFICATION_NOT_ACHIEVED`; full engineering qualification not achieved; QUAL-13 not accepted. |

## 13. QUAL-05–13 proposed statuses (report only; canonical backlog not edited)

| ID | Proposed status | Reason |
|---|---|---|
| QUAL-05 First-pass acceptance tracking | **CONTRACT_READY / IMPLEMENTATION_PENDING / NOT_RUN** | Quality receipt schema/fields exist; no quality receipts collected; analytics snapshot quality receipts 0; no real acceptance/rework tracking evidence. |
| QUAL-06 Rework iteration tracking | **CONTRACT_READY / IMPLEMENTATION_PENDING / NOT_RUN** | Q09 definition/schema only; no tracked rework iterations from real task cycles. |
| QUAL-07 Multi-session context benchmark | **PLAN_READY / NOT_RUN** | Longitudinal plan exists; no S1–S6 sessions executed; live Stage/MR blocked; owner/budget approval absent. |
| QUAL-08 Preserve architecture decisions | **PLANNED / NOT_RUN** | No multi-session architecture retention probes executed. |
| QUAL-09 Prevent repeated errors | **PLANNED / NOT_RUN** | No known-error/regression recurrence probes executed. |
| QUAL-10 X2B end-to-end business acceptance | **CHAIN_SELECTED / NOT_RUN** | X2B-69 is Todo; MR !449 open draft (EX-04); no accepted real X2B task; Stage/prod HOLD; no live acceptance. |
| QUAL-11 4Prime end-to-end product acceptance | **CHAIN_SELECTED / NOT_RUN** | No 4Prime X-Plan project; MR !25 independent review pending; Stage/prod blocked; no product acceptance. |
| QUAL-12 X-Plan integration + Analytics/Quality in Control Center | **PARTIAL (read-only/local only)** | Live read-only X-Plan/GitLab evidence and local console/analytics exist; write/reconciliation auth absent (owner gate); hosted CI/live APIs not wired; console evidence stale vs HEAD and no live acceptance. |
| QUAL-13 Independent final qualification | **NOT_QUALIFIED / NOT_ACCEPTED** | This V6-A12 independent qualification finds `NOT_QUALIFIED / GOVERNANCE_QUALIFICATION_NOT_ACHIEVED`; local governance components FAIL at HEAD plus platform/runtime/live/acceptance blockers; QUAL-13 acceptance not obtained. |

Existing G01–G15/AD-G/M0–M5 ledger statuses remain unchanged; `CONTROLLED_OPERATIONAL_READY` remains **NOT ACHIEVED**.

## 14. Remaining blockers and required actions

1. **7/11 components co-located** (`core`, `context`, `knowledge`, `quality`, `analytics`, `console`, `integrations`) — no independent extraction candidates/repos/artifacts/test entrypoints; full 11-component acceptance requires next-wave extraction and owner review.
2. **BOM validator database matrix mismatch** — `tools/release_bom.py` allows `[44,45]`; AlphaDev actual revision 2; BOM draft validation FAIL/REJECTED sole `INCOMPATIBLE_DATABASE_REVISION`; owner/controller must reconcile matrix/contract (do not fake revision).
3. **Current-HEAD architecture profile/SOLID profile regression** — `tests/fixtures/architecture_governance/alphadev-profile.json` and embedded `architecture/solid-policy.json` `library` profile do not map `tools/platform_assemble.py` (and solid misses `governance_store.py`, `repo_extraction.py`, `xplan_reconcile.py`); real profile PARTIAL 1, solid PARTIAL 5, two architecture tests fail; controller must refresh profiles/baseline under review without weakening validators.
4. **Current-HEAD canon ownership overlay stale** — 2 entries (`architecture/dependency-baseline.json`, `architecture/module-boundaries.json`) changed by `e15224d`; canon validate/verify FAIL; refresh `governance/canon-ownership.json` (and GAP-06 metadata) under owner review; 10 owners UNKNOWN, 38 consumers UNRESOLVED remain honest.
5. **Hidden dynamic loaders** — `tools/xplan_reconcile.py` path-loads `xplan_dry_run.py`; `factory/src/agent_factory/governance_context.py` path-loads `prompt_library.py`; replace with explicit ports/contracts; harness dynamic scan is factory-xplan-only.
6. **Runtime EX-02** — Railway runtime CRASHED stale env key, harness restart loop, Temporal queues 0 pollers, Harness² SSH/Vault blocked; owner-authorized same-image redeploy/credential/provenance action required; live runtime qualification BLOCKED/NOT_RUN.
7. **Live DB catalog/X2B DB** — `OWNER_DSN_AUTHORIZATION_REQUIRED`; no live catalog, migration application or X2B DB validation; disposable local evidence only.
8. **Coverage/CI stale/incomplete** — V6-A05 receipts bound to `ea7b69c` (not HEAD `e15224d`); full root coverage 71.57%/64.47% FAIL at old SHA; Factory/X2B/4Prime NOT_RUN; hosted CI NOT_RUN/not wired; fresh current-HEAD coverage not run.
9. **Live project/acceptance/longitudinal gaps** — QUAL-05..13 not run; X2B-69/MR !449 conflict EX-04; 4Prime no X-Plan project EX-02; ITSPlan write auth owner gate; MR !25 review pending; G01–G15/AD-G/M0–M5 unsatisfied.
10. **Independent acceptance / release admission** — no AD-08/QUAL-13 acceptance for exact candidate; release admission `LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED`; no remote repo/push/package publication/deploy; no platform qualification or CONTROLLED_OPERATIONAL_READY.
11. **Factory offline/full gaps** — lock-pinned `temporalio==1.36.1` absent from offline cache; full factory harness/Temporal/Docker tests NOT_RUN; factory adapter 1 env-fail; governance candidate 31 tests excluded NOT_RUN; 1 PyYAML test skipped.
12. **Test expectation reconciliation** — `test_architecture_governance`, `test_architecture_qualification`, `test_canon_registry`, `test_alphadev_console`, `test_governance_qualification` (3 tests) fail due stale pre-V6 expectations or current profile/overlay state; update tests/harness expectations under owner review while keeping fail-closed checks; no tests modified by V6-A12.
13. **SOLID qualitative review** — bounded review found major SRP/DIP/maintainability findings in monolith modules and hidden dynamic coupling; full real-project qualitative review remains REVIEW_REQUIRED/NOT_RUN; no compliance percentage claimed.

## 15. Evidence index (external, sanitized)

All paths under `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v6-a12-final-qa-evidence-20261224/`:

- `git/git-preservation.txt` — HEAD/branch/ancestors/base/adopted files/candidate remotes.
- `regression/` — `arch-solid-qualification-pytest-summary.txt`, `canon-project-standard-pytest-summary.txt`, `release-bom-extraction-pytest.txt`, `sql-release-summary.txt`, `document-wiki-prompt-pytest.txt`, `governance-qualification-unit-pytest-summary.txt`.
- `architecture/` — `module-architecture-check.json`, `module-architecture-inventory.json`, `architecture-governance-alphadev.json`, `architecture-governance-adopted-profile.json`, `solid-governance-check.json`, `dynamic-loader-scan.txt`.
- `extraction/candidate-hygiene-independent.txt`.
- `release-bom/` — `independent-bom-validation.json`, `independent-artifact-build.json`, `independent-artifacts/` (11 rebuilt tarballs).
- `coverage-ci` checks are recorded in `harness/governance-matrix-summary.json` and raw A05 evidence path; workflow validation files in A05 evidence.
- `canon-adoption/` — `canon-discover-system-python.json`, `canon-validate-system-python.json`, `canon-verify-system-python.json`, `canon-validate-no-overlay-system-python.json`, `project-standard-validate.json`, `project-standard-render-context.json`.
- `sql/` — `data-boundaries-static.json`, `data-boundaries-replay.json`, `data-boundaries-replay.stderr` (initial deep-temp path failure), `governance-store-pytest.txt`, `data-boundaries-db-governance-pytest.txt`.
- `factory/` — `context-xplan-pytest-summary.txt`, `factory-xplan-adapter-noconftest.txt`, `factory-xplan-adapter-pytest.txt` (conftest temporalio error).
- `xplan-console/` — `local-view-model-head.json`, `local-view-model-head-repeat.json`, `determinism-head.txt`, `collect-head.stderr`, `console-ci-coverage-pytest-summary.txt`.
- `harness/` — `governance-qualification-e15224d-venv312.json` (primary), `governance-qualification-e15224d.json` (system Python), `governance-matrix-summary.json`, `architecture-qualification-e15224d.json` (independent architecture qualification run; see §13 note), stdout/stderr/rc files.
- Prior evidence verified read-only: `v6-a03-extraction-evidence-20261224/`, `v6-a04-runtime-evidence-20261224/`, `v6-a05-coverage-ci-evidence-20261224/`, `v6-a06-canon-adoption-evidence-20261224/`, `v6-a07-sql-live-evidence-20261224/`, `v6-a08-factory-continuity-evidence-20261224/`, `v6-a09-xplan-evidence-20261224/`, `v6-a10-console-live-evidence-20261224/`, `v6-a11-release-bom-evidence-20261224/`.

## 16. Sources read (read-only)

`AGENTS.md`; `docs/roadmap-execution.md` §34.14; `docs/operations/{READINESS_GATES,ENGINEERING_BACKLOG,QUALITY_METRICS,EVIDENCE_INDEX.json}`; `architecture/{module-boundaries,dependency-baseline,solid-policy,profile}.json`; `governance/{canon-ownership.json,canon-ownership.schema.json,gap06-integration.json}`; `alphadev.yaml`; `.alphadev/manifest.json`; `release/{README.md,candidate-manifest.json,release-bom.candidate.json,integration-receipt.json}`; `database/alphadev/**`; `docs/architecture/V6-A02..A11` and predecessor AD-*/V4/V5 docs; existing tools/tests/fixtures (`tools/governance_qualification.py`, `tools/architecture_qualification.py`, `tools/solid_governance.py`, `tools/module_architecture.py`, `tools/architecture_governance.py`, `tools/canon_registry.py`, `tools/project_standard.py`, `tools/data_boundaries.py`, `tools/database_governance.py`, `tools/governance_store.py`, `tools/release_bom.py`, `tools/repo_extraction.py`, `tools/platform_assemble.py`, `tools/xplan_*`, `tools/document_*`, `factory/src/agent_factory/*`); prior V6-A01…A11 evidence receipts.

## 17. Non-claims

This report is independent local evidence at exact HEAD `e15224dc37c55b7893102b2de795bdd1758692fe`; it does not modify implementation, tests, contracts, docs/policy/baselines, canonical backlog/gates, or the evidence index. It is not CI/Stage/Production qualification, platform release acceptance, runtime/DB verification, or `CONTROLLED_OPERATIONAL_READY`. No network, credentials, live APIs, remote repositories, pushes, package publication, deployment or live DB access were used. `UNKNOWN`/`NOT_RUN`/`PARTIAL`/`STALE` are preserved as such; local component passes are not converted into qualification.
