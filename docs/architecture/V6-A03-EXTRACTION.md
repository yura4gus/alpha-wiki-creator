# V6-A03 — First-Wave Physical Repository Extraction (Local Candidates)

- **Task:** V6-A03 Physical Multi-repository Extraction (AlphaDev V6)
- **Branch:** `codex/v6-a03-extraction-20261224`
- **Base:** `5e779c62327ca91f290ea2e43f6b77c1a6c14ee4`
- **Status:** `LOCAL_CANDIDATES_PREPARED` — four local extraction candidates created and verified outside the repo; **no remote GitLab repository, push, MR, package publication, network call or secret access was performed**.
- **Evidence root (local, sanitized):** `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v6-a03-extraction-evidence-20261224/`
- **Scope:** first physical wave only — `alphadev-contracts`, `alphadev-agent-factory`, `alphadev-governance`, `alphadev-platform`. Remaining modules (`core`, `context`, `knowledge`, `quality`, `analytics`, `console`, `integrations`) stay co-located for later waves.

This document records local extraction decisions, candidate layout/SHA/digest provenance, offline verification results with honest `PARTIAL`/`NOT_RUN` blockers, and the exact owner-authorized publication plan. It does not claim remote creation, platform release acceptance, CI/Stage/Production readiness or `CONTROLLED_OPERATIONAL_READY`.

## 1. New files in this repository

No existing source module, `tools/release_bom.py`, `architecture/module-boundaries.json`, `architecture/dependency-baseline.json`, canonical doc, backlog/gate or evidence index was modified.

| New file | Purpose |
|---|---|
| `tools/repo_extraction.py` | Stdlib-only deterministic local extraction tool: path-filtered history extraction, candidate-only overlay/relocation commit, source-immutability/history/content/refs/object-store verification, deterministic `git archive` tar.gz artifacts and receipts. |
| `contracts/repository-extraction.schema.json` | Machine contract (`alphadev.repository-extraction-receipt/1`, `...-manifest/1`, `alphadev.extraction-artifact/1`, spec). |
| `tests/unit/test_repo_extraction.py` | 14 stdlib `unittest` tests covering spec safety, history/content/source preservation, relocation, overlay conflicts, determinism, tamper detection, artifacts and CLI exit codes. |
| `tests/fixtures/repo_extraction/**` | Sample extraction spec + candidate overlay fixture. |
| `docs/architecture/V6-A03-EXTRACTION.md` | This evidence/decision and publication-plan document. |

Tool commands:

```bash
python3 -m tools.repo_extraction extract --repo-root . --spec <spec.json> --target <new-dir> --observed-at 2026-12-24T00:00:00Z
python3 -m tools.repo_extraction verify  --repo-root . --spec <spec.json> --target <existing-dir> --observed-at 2026-12-24T00:00:00Z
python3 -m tools.repo_extraction overlay --target <existing-dir> --overlay-dir <dir> --message "<msg>" --observed-at 2026-12-24T00:00:00Z
python3 -m tools.repo_extraction artifact --repo <candidate> --commit HEAD --artifact-path <out.tar.gz> --observed-at 2026-12-24T00:00:00Z
```

The tool never creates remotes, pushes, calls the network, reads credentials or mutates the source repo. It removes clone `origin`, prunes all non-candidate refs/reflogs and removes partial-clone `.promisor` pack markers before `repack -Ad`/`prune`, then checks `git fsck --unreachable --no-reflogs` is empty and the original source revision object is absent.

## 2. First-wave candidate inventory

All paths are under the evidence root; `candidate/<repo>` is the only branch, `git status` is clean and `git fsck --strict` reports no errors. Artifacts are deterministic local `git archive` tarballs (not published, not signed).

| Repo (component / version) | Local candidate path | Candidate HEAD SHA | Artifact & digest | Source commits (simplified / full / preserved / candidate total) | Source files (source / preserved / total) |
|---|---|---|---|---|---:|
| `alphadev-contracts` (`contracts` / `1.0.0`) | `candidate-alphadev-contracts` | `892d73a9aa10ffa61355e1002725dd8f83f375ed` | `artifacts/contracts.tar.gz` · `sha256:bbfd913159921441f8ae95678c10e6358181dd117ecbda60ef0878a145a2ea57` | 17 / 17 / 17 / 18 (1 overlay) | 17 / 17 / 25 |
| `alphadev-agent-factory` (`agent_factory` / `0.1.0`) | `candidate-alphadev-agent-factory` | `d3e2f9a64fd240e72fcff236781834a1663078f9` | `artifacts/agent_factory.tar.gz` · `sha256:9dfcaadc4cd6b8df30ff4dd5881bed3d9f65e54f624675065df09c0a1f0d7652` | 26 / 32 / 29 / 30 (1 overlay) | 90 / 86 / 94 (4 explicit packaging overrides) |
| `alphadev-governance` (`governance` / `0.1.0`) | `candidate-alphadev-governance` | `d2e8db29e097985d92c61c67b4a2d60f5a6013a7` | `artifacts/governance.tar.gz` · `sha256:5ad711db14de710db904c5a2d78b1b1d8308839b05a9c4940bbd930383dda461` | 20 / 22 / 20 / 21 (1 overlay) | 248 / 248 / 256 |
| `alphadev-platform` (`platform` / `0.1.0`) | `candidate-alphadev-platform` | `4ba3360384de976132618ee23a14bbfb649a3c1d` (release metadata commit P2; component code commit P1 `4ed843495700ebfd79cbacf819f251d2ebaffa92`) | `artifacts/platform.tar.gz` (built from P1) · `sha256:4e10e3e5225971e4499c73bc4055db86bf75d211ad29ebfb5ef3a6e5c692fe28` | 3 / 5 / 3 / 4 (2 overlays) | 19 / 19 / 34 |

Verification receipts: `receipts/<repo>-extraction.json` (PASS `EXTRACTION_CANDIDATE_PRESERVED`) and `receipts/<repo>-verification.json` (PASS `CANDIDATE_VERIFIED`, independent read-only re-check). All four report `history_preserved=true`, `commit_messages_preserved=true`, `source_unchanged=true`, `candidate_refs_clean=true`, `candidate_working_tree_clean=true`, `candidate_old_source_commit_absent=true`, `candidate_object_store_clean=true` (0 unreachable objects) and 0 content mismatches / 0 missing source files.

### 2.1 History preservation verification

- `git filter-branch --prune-empty --index-filter` preserves rewritten commits that change the selected path set; path-relevant merges may remain and path-empty merges may be pruned. Receipts align every preserved candidate commit to the source's path-filtered full-history order with matching subjects and separately verify every commit from simplified `git log -- <paths>` is retained.
- Pruned path-empty merges (recorded in receipts, no content loss): factory 3 (`3443f2f8`, `54d238fc`, `6b1d2733` — release/PR merges whose selected-path tree equals a parent); governance/platform 2 (`475e7a0e`, `d8a0ea3c` — early wiki-creator history merges).
- Source files are compared by Git blob SHA-1 to the final candidate tree; only declared relocation/overlay paths differ. Candidate evidence mapping (`commit_mapping`, `relocated_files`, `overlay_modified_source_files`) is in each extraction receipt.

### 2.2 Prior factory candidate reconciliation

- Prior V5 evidence candidate `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v5-ad-03-multirepo-evidence-20261223/candidate-alphadev-agent-factory` (`e4c7f0f67662524c92ecdb80a9facf87c2df8b9f`): independently re-verified — 25/25 source commits preserved at old source revision `12f5796f...`, 89/89 files content-preserved, branch-only refs, old tip absent, source unchanged (`receipts/prior-factory-candidate-verification.json`).
- Additional hygiene finding on the old candidate: it inherited the source partial clone's `.promisor` pack marker, leaving 2,314 unreachable source object lines in `git fsck --unreachable`; history/content verification still passed. The updated candidate fixes this by removing promisor markers and repacking/pruning (`git fsck --strict` empty, 0 unreachable).
- Delta `12f5796..5e779c6` on `factory/`: one commit `36b844d` (`feat: add canon-aware context assembly and continuity binding (AD-04/05 V4)`) adding `factory/src/agent_factory/governance_context.py` and updating `activities.py`, `models.py`, `xplan.py`; current base has 26 simplified commits / 32 full-history commits touching `factory/`. The updated candidate preserves all 26 simplified commits (29 incl. path-relevant merges) plus the candidate overlay.

## 3. Candidate scope, public interfaces and dependencies

### 3.1 `alphadev-contracts`

- Layout: `schemas/*.schema.json` (all 17 shared public schemas extracted from `contracts/`), `manifest.json` (schema ids, source paths, consumers, raw sha256), `VERSION` `1.0.0`, `EXTRACTION-MANIFEST.json`, `README.md`, `tests/test_contract_schemas.py`, `run-tests.sh`.
- No runtime library/service; schemas are not vendored into consumers. Version `1.0.0` matches the proposed BOM matrix `>=1.0.0 <2.0.0`; exact contract version/range remains owner confirmation.
- Test runner: stdlib-only JSON/draft-2020-12 `$schema`/unique `$id`/internal `$ref`/required-property/manifest-digest/layout checks. No `jsonschema` dependency available offline; this is structural contract integrity, not full JSON-Schema instance validation.

### 3.2 `alphadev-agent-factory`

- Source `factory/` subtree relocated to candidate root; independent root package layout (`pyproject.toml`, `uv.lock`, `src/agent_factory`, `tests/`, `harness/`, `docker/`, `deploy/`, `scripts/`). `agent-factory==0.1.0`; dependency `temporalio>=1.9`; optional `harness` extra `temporal-agent-harness[ui]==0.11.0`.
- Candidate-only packaging overrides (recorded in receipt, source modules untouched): `Dockerfile` (build context candidate root, no monorepo `COPY factory/tools/.alpha-wiki/AGENTS.md`; `SOURCE_SHA` required build arg), `deploy/systemd/alpha-wiki-batch-worker.service` (`/opt/alpha-wiki-factory/current`), `deploy/factory.env.example` (external plugin-root note), `scripts/railway_deploy.sh` (root parent path). Historical deploy prose in `deploy/README.md`/`RAILWAY.md` still references the monorepo checkout and must be reconciled after an authorized remote exists.
- Explicit contracts pin: `contracts.pin.json` — `alphadev-contracts ==1.0.0`, candidate SHA `892d73a9...`, artifact digest `sha256:bbfd9131...`, required schema `agent-context-binding.schema.json` digest.
- Public interfaces retained: `agent_factory.TaskSpec/Decision/Config/connect`, `client.start_task`, batch/harness packages, receipt/telemetry/acceptance contracts. Hidden runtime coupling remains and is documented in `EXTRACTION-NOTES.md`: `xplan._planner` loads `tools/xplan_dry_run.py` by path; `activities.py` invokes `.alpha-wiki/run.py`; `governance_context.py` optionally loads `tools/prompt_library.py`/wiki context. These are governance/context boundaries requiring explicit ports/pins before runtime qualification; no monorepo internals are copied into the factory candidate.
- Independent test entry: `PYTHONPATH=src python3 -m unittest tests/test_extraction_layout.py -q` (stdlib-only layout/manifest/import tests).

### 3.3 `alphadev-governance`

- Included modules (kept at source `tools/*.py` paths for CLI/import compatibility): `architecture_governance`, `canon_registry`, `database_governance`, `data_boundaries`, `coverage_governance`, `module_architecture`, `solid_governance`, `ci_governance`. Internal dependency: `solid_governance` → `architecture_governance`, `module_architecture`; all others stdlib-only (PyYAML optional for YAML input). No factory/console/wiki/quality-qualification internals.
- Bundled policy/data: `architecture/{module-boundaries,dependency-baseline,solid-policy}.json` (snapshot of monorepo governance policy for included tools/tests; **not** a new candidate boundary baseline — do not claim module-architecture check PASS for the candidate until policy/baseline are re-established under review), `database/alphadev/**`, `docs/architecture/AD-01-DATA-BOUNDARIES.md`, `ci/governance-gates.gitlab-ci.yml`, selected original tests/fixtures and shared `tests/fixtures/release_bom/**` test data consumed by `ci_governance` tests (release-BOM tool stays in platform).
- Excluded and kept co-located: document/AgentOps/prompt/xplan governance (`document_worker`, `document_maintenance`, `_agentops`, `backlog`, `handoff`, `orchestrate`, `prompt_library`, `xplan_dry_run`) due existing governance→wiki imports/cycle and pending AgentOps ownership; `project_standard` (platform composition/deferred); quality qualification harnesses; analytics/console/factory/context/wiki internals.
- Explicit contracts pin: `contracts.pin.json` pins `alphadev-contracts ==1.0.0` with candidate SHA, artifact digest and all 17 schema sha256 digests; schemas are not vendored. Test runner creates a temporary `contracts` symlink from `ALPHADEV_CONTRACTS_ROOT`/sibling candidate and removes it.
- Independent test entry: `./scripts/run_governance_tests.sh` (stdlib; PyYAML optional).

### 3.4 `alphadev-platform`

- Source paths: `tools/release_bom.py` (unchanged validator/extraction helper), its unit tests/fixtures, `docs/architecture/AD-03-MULTIREPO.md`. Overlay: `pyproject.toml` (`alphadev-platform==0.1.0`, stdlib, optional PyYAML), `tools/platform_release.py` (thin composition verifier reusing `tools.release_bom.validate_bom_file` without duplicating validation logic), `contracts.pin.json`, tests/runner, `ci/templates/release-bom.gitlab-ci.yml`, `ci/templates/component-verification.gitlab-ci.yml`, `ci/templates/README.md`, wave manifests and local draft BOM.
- Component dependencies (exact pins, acyclic): `contracts` none; `governance ==contracts==1.0.0`; `agent_factory ==contracts==1.0.0`; `platform ==contracts==1.0.0, governance==0.1.0, agent_factory==0.1.0`. `contracts` pinned `1.0.0`; `governance`/`agent_factory`/`platform` `0.1.0`.
- Local draft Release BOM (`release-bom.local-draft.json`): pins the four first-wave components with real local candidate SHA/digest; `candidate_sha=null`, `database_revision=null`, `compatibility.contract_version=1.0.0`, `integration_receipt.status=NOT_RUN`, `acceptance.status=NOT_RUN` (draft-valid only). It is not a release candidate; seven remaining components stay co-located and are not fabricated in the draft BOM.
- Platform self-reference note: `platform.git_sha` is P1 (`4ed843495700ebfd79cbacf819f251d2ebaffa92`), the code/template commit from which `platform.tar.gz` is built; P2 (`4ba33603...`, candidate HEAD) is the release-metadata commit adding the draft BOM/manifests. Both are recorded in `manifests/extraction-wave.json`, `manifests/components.lock.json` and evidence receipts. Other component SHAs/digests are their candidate HEADs.
- Composition wrapper command: `python3 -m tools.platform_release verify --lock manifests/components.lock.json --bom release-bom.local-draft.json --repo-root . --artifact-root <evidence>/artifacts --observed-at 2026-12-24T00:00:00Z`.

No circular package/component dependencies exist; contracts is layer 0 with no dependencies.

## 4. Executed local verification (fixed `--observed-at 2026-12-24T00:00:00Z`)

| Check / command | Result | Evidence |
|---|---|---|
| `python3 -m unittest tests.unit.test_repo_extraction -q` (system Python 3.15.2, stdlib) | **PASS** 14 tests | `test-results/repo-extraction-tooling-tests.txt` |
| `python3 -m json.tool contracts/repository-extraction.schema.json` | **PASS** valid JSON, internal refs tested | tooling tests |
| Contracts `./run-tests.sh` | **PASS** 4 tests | `test-results/contracts-candidate-tests.txt` |
| Factory candidate layout `PYTHONPATH=src python3 -m unittest tests/test_extraction_layout.py -q` | **PASS** 3 tests | `test-results/factory-candidate-layout-test.txt` |
| Factory system-Python stdlib imports (`agent_factory`, `models`, `receipts`, `governance_context`, `xplan`, `config`) | **PASS** | `test-results/factory-system-import.txt` |
| Factory `UV_PROJECT_ENVIRONMENT=<evidence>/venvs/factory-base uv sync --offline --frozen --dev` | **NOT_RUN** — offline cache lacks lock-pinned `temporalio==1.36.1` wheel (cache only has `temporalio 1.38.0`); no network | `test-results/factory-offline-sync.txt` |
| Factory `uv build --offline --out-dir artifacts/factory-build` | **PASS** local sdist+wheel built (`agent_factory-0.1.0.tar.gz`, `agent_factory-0.1.0-py3-none-any.whl`); not published/signed | `test-results/factory-offline-build.txt` |
| Factory cached-only venv (`temporalio 1.38.0`, `pytest 9.2.0`, `pytest-asyncio 1.5.0`; not frozen lock) subset of 103 tests | **PARTIAL** 101 passed, 2 failed — both `test_xplan_adapter.py` cases fail because `tools/xplan_dry_run.py` is absent (documents hidden planner path coupling) | `test-results/factory-candidate-pytest-cached-subset.txt` |
| Factory harness extra / full pytest / Temporal-server tests | **NOT_RUN** — offline cache lacks `pydantic`, `temporal-agent-harness==0.11.0`; no Temporal CLI/server/network; live tests require opt-in flags | — |
| Factory Docker build | **NOT_RUN** — Docker CLI present but build requires network apt/curl/OpenCode install and base image/registry; not attempted under no-network rule | — |
| Governance `./scripts/run_governance_tests.sh` | **PASS** 134 tests, 0 failures/errors, 1 skipped (PyYAML-dependent real-YAML parser test; system Python lacks PyYAML), 28 explicitly excluded: 5 monorepo-snapshot tests + 23 `ci_governance` integration tests whose fixture invokes platform-owned `tools.release_bom` | `test-results/governance-candidate-tests.txt` |
| Platform `./scripts/run_platform_tests.sh` | **PASS** 26 tests, 0 failures/errors, 1 explicitly excluded monorepo-snapshot extraction-plan test (`test_extraction_plan_is_read_only_and_complete`) | `test-results/platform-candidate-tests.txt` |
| Platform `python3 -m tools.release_bom validate --bom release-bom.local-draft.json --mode draft --repo-root . --artifact-root <evidence>/artifacts --observed-at ...` | **PASS** `DRAFT_VALID`, 0 findings, `artifact_verification=PASS` 4/4 artifacts, source SHA = platform candidate HEAD | `receipts/release-bom-local-draft-validation.json` |
| Platform `python3 -m tools.platform_release verify ...` | **PASS** `DRAFT_LOCAL_WAVE_VALID`, BOM/lock match, 0 cycles | `receipts/platform-wave-verification.json` |
| Template YAML parse (Ruby stdlib Psych, offline) | **PASS** 3 templates parsed (`release-bom`, `component-verification`, governance `governance-gates`) | `test-results/yaml-template-parse.txt` |
| `python3 -m tools.repo_extraction verify` all 4 candidates | **PASS** (see §2; zero unreachable objects, clean refs/tree, content preserved) | `receipts/<repo>-verification.json` |
| `git fsck --strict --no-progress` all 4 candidates | **PASS** no output/errors; source clone objects pruned | — |
| `python3 -m tools.module_architecture check --json` | **FAIL (expected mapping action)** — 98 modules, 1 new `module\|tools.repo_extraction\|UNMAPPED_MODULE` because this task is not permitted to edit architecture policy/baseline; controller must map `tools.repo_extraction` under an owning context and refresh baseline under review | `verification/module-architecture-check-after-new-tool.json` |

Honest limits: candidate tests are local/offline component evidence only. `governance` unit tests performed model/contract validation without live PostgreSQL mutation (test `data_boundaries` replay uses its disposable temp cluster only if available); no network, no credentials, no CI pipeline, no Stage/Production or release qualification. Excluded tests are printed explicitly by the runners, never silently converted to PASS.

## 5. Authorized GitLab publication plan (prepared, NOT executed)

**Gate:** do not run any step below until the owner explicitly authorizes the `alphadev` group, private visibility, repository creation, package/artifact registry decision, contract version `1.0.0`/compatibility matrix and protected-settings policy. No GitLab API, push, MR, runner or variable change was made by V6-A03. The plan reuses existing runner tag `x2b-railway-ci` and existing secret/pinning policies; creates no new runner/service/DB/broker.

1. **Owner review of evidence:** read `REPORT.md`, four extraction/verification receipts, draft BOM validation receipt and candidate branch trees at exact SHAs in §2. Confirm no secrets, license/README ownership and local artifact digests.
2. **Create group (owner/admin, once):**
   ```bash
   glab api --method POST groups -f name=alphadev -f path=alphadev -f visibility=private -f description="AlphaDev platform components"
   ```
3. **Create four empty private projects (owner/admin, once each; no initialize README, no mirror):**
   ```bash
   for repo in alphadev-contracts alphadev-agent-factory alphadev-governance alphadev-platform; do
     glab api --method POST groups/alphadev/projects \
       -f name="$repo" -f path="$repo" -f visibility=private \
       -f initialize_with_readme=false -f default_branch=main
   done
   ```
4. **Publish reviewed candidate histories to the new empty repos only (owner-approved credential; no force, no existing repo):**
   ```bash
   # per repo, after clone/URL owner confirmation; exact candidate branch -> initial main of the NEW repo
   git -C <evidence>/candidate-<repo> remote add origin <owner-supplied alphadev/<repo> remote URL>
   git -C <evidence>/candidate-<repo> push -u origin candidate/<repo>:refs/heads/main
   ```
   Publish order: `alphadev-contracts` → `alphadev-governance` / `alphadev-agent-factory` → `alphadev-platform`. Exact refs/SHAs to publish: contracts `892d73a9...`, agent factory `d3e2f9a6...`, governance `d2e8db29...`, platform `4ba33603...`. Never rewrite the source monorepo or force-push another repo. The original monorepo remains intact and authoritative during transition.
5. **Apply protections/settings per repo after initial push (owner/admin; settings only, no pipeline modification from this task):** default branch `main`, require MR + independent approval + successful pipeline, no direct push/force/delete; protect tags `v*`/`alphadev-release-*` (maintainers/release role only); protected/masked variables only; no secrets in repo/logs/receipts; existing Railway/X2B/4Prime routes remain sole deployment routes; packages/artifact registry publication only after owner chooses registry (no publish job added here).
6. **CI integration via reviewed MRs (later, not done):**
   - `alphadev-contracts`: run `./run-tests.sh` in MR/full pipeline.
   - `alphadev-governance`: pin/install `alphadev-contracts==1.0.0` artifact/source; run `./scripts/run_governance_tests.sh`; include existing `ci/governance-gates.gitlab-ci.yml` additively only where approved.
   - `alphadev-agent-factory`: frozen `uv sync` + pytest with pinned Python/uv/Temporal CLI in owner-approved CI; fix/port `xplan`/context/plugin_root couplings before runtime claims; build image only in authorized CI.
   - `alphadev-platform`: publish/verify local artifacts under owner-approved artifact store; validate `release-bom.local-draft.json`/later real release candidate using `tools.release_bom`; add templates by MR using existing `x2b-railway-ci` tag. Release-candidate BOM needs real built artifacts, exact 11-component pins, integration receipt PASS, acceptance PASS + evidence; local draft is not publication approval.
7. **Post-publish read-only verification:** fresh clone each new repo, verify exact SHA, `git fsck`, candidate tests/contract pin checks, artifact sha256 matches BOM; record receipts in existing evidence index through normal reviewed process.
8. **Rollback:** stop publication on any mismatch/review failure; keep monorepo paths/SHAs unchanged; archive/hide empty experimental repos only via owner admin action; never rewrite source history or force-push existing repos. Contract breaking changes require a new major version/`$id`; tool/CI rollback via revert MR only.

## 6. Blockers, gaps and next actions

- **Remote/owner actions not executed:** no GitLab group/repos, protections, pushes, MRs, runners, variables, package/artifact publishing or Railway/Temporal/PostgreSQL changes.
- **Architecture policy mapping:** new `tools/repo_extraction.py` is intentionally not registered in `architecture/module-boundaries.json`/baseline by this task (ownership restriction); `module_architecture check` currently reports 1 new `UNMAPPED_MODULE` for it. Controller must assign it to an owning context (e.g. platform/governance tooling) and refresh baseline under review; do not treat check as PASS before then.
- **Factory offline/runtime blockers:** lock-exact offline sync blocked (`temporalio==1.36.1` not in uv cache; cached 1.38.0 only); `pydantic`/`temporal-agent-harness==0.11.0`/Temporal CLI unavailable; full pytest, harness extra and Docker build `NOT_RUN`; 2 xplan adapter tests fail in independent candidate due hidden `tools/xplan_dry_run.py` file-path load; `activities.py`/`governance_context.py` external plugin-root/context dependencies remain; historical deploy README/RAILWAY paths stale; runtime EX-02/Temporal pollers etc untouched.
- **Governance scope/gaps:** document/AgentOps/prompt/xplan governance remains co-located (governance→wiki debt/cycle); `ci_governance` 23 integration tests require platform-owned `tools.release_bom`; 5 monorepo-snapshot tests excluded with explicit `NOT_RUN_DEPENDENCY_OR_MONOREPO_SNAPSHOT`; 1 PyYAML test skipped; monorepo policy/baseline snapshot needs re-baselining for extracted layout; no live DB mutation.
- **Contracts limitations:** schema-only package; structural stdlib contract tests only (no `jsonschema` library offline); compatibility range/version and future additive/breaking process need owner/AD-02 confirmation.
- **Platform/BOM honesty:** draft BOM only (4 of 11 components pinned; 7 co-located/omitted; `candidate_sha`/`database_revision` null; integration receipt/acceptance `NOT_RUN`); platform P1 vs P2 metadata commit distinction; local tarballs are deterministic source archives, not signed/published release artifacts; CI templates are proposals only; remaining platform scope (`AGENTS.md`, root packaging/bootstrap/`project_standard`, operational docs/workflows, seven remaining components) stays co-located.
- **Evidence/commit provenance:** candidates generated from base `5e779c62...` with fixed observed-at `2026-12-24T00:00:00Z`; receipts include local target paths and candidate labels only (no secrets/credentials). Candidate repos live outside this worktree under the evidence root; this repo commit contains only the new tooling/schema/tests/fixtures/doc above.

## 7. Sources read (read-only)

`AGENTS.md`; `docs/roadmap-execution.md` §34.14; `docs/architecture/{AD-01-MODULAR,AD-03-MULTIREPO}.md`; `architecture/{module-boundaries,dependency-baseline,solid-policy}.json`; `contracts/{module-architecture,release-bom}.schema.json`; `tools/{module_architecture,release_bom,project_standard,architecture_governance,canon_registry,database_governance,data_boundaries,coverage_governance,solid_governance,ci_governance}.py`; `factory/{pyproject.toml,Dockerfile,deploy/**,docker/**,scripts/**,tests/**,src/agent_factory/**}`; `database/alphadev/**`; `ci/governance-gates.gitlab-ci.yml`; prior V5 evidence `v5-ad-03-multirepo-evidence-20261223/` including `candidate-alphadev-agent-factory/`.
