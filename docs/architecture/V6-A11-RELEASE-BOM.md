# V6-A11 — AlphaDev Platform Release BOM Assembly

- **Task:** V6-A11 Assemble AlphaDev Platform Release BOM (AlphaDev V6)
- **Worktree / branch:** isolated `codex/v6-a11-release-bom-20261224` (base HEAD `53e20de9f85f3313f8a805ceca89bd032d95464f`, `chore: refresh canon ownership overlay after V6 integrations`)
- **Status:** `LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED` — local extraction candidates and a populated 11-component draft BOM plus integration receipt exist; no remote repository, push, MR, package publication, network call, credential access or Stage/Production/DB mutation was performed.
- **Sanitized local evidence root:** `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v6-a11-release-bom-evidence-20261224/`
- **Repo release paths:** `release/candidate-manifest.json`, `release/release-bom.candidate.json`, `release/integration-receipt.json`, `release/README.md`
- **Tooling/contracts added:** `tools/platform_assemble.py`, `contracts/platform-integration.schema.json`, `tests/unit/test_platform_release.py`, this document. No existing tool, validator, architecture policy/baseline, canonical doc, backlog/gate or evidence index was edited.
- **Fixed observed timestamp for deterministic receipts/artifacts:** `2026-12-24T00:00:00Z`.

Local candidate validation is not platform acceptance, CI/Stage/Production qualification, deployment approval or production readiness. `UNKNOWN`/`NOT_RUN` is never `PASS`.

## 1. Fresh first-wave extraction candidates

`tools.release_bom.py` was reused for BOM contract validation/extraction planning; `tools.repo_extraction.py` was reused for fresh local git extraction, overlays, verification, deterministic artifacts and receipts. No prior V6-A03 candidate SHA was reused. All four candidates were freshly extracted from current source at **`53e20de9f85f3313f8a805ceca89bd032d95464f`** (includes current zero architecture debt / 105 modules, adopted profile, governance read-model migration 0002, V6-A02/A06/A08/A09 changes, and the 19 source contract schemas). Specs and candidate-only overlays are preserved under `<evidence-root>/specs/` and `<evidence-root>/overlays/`.

| Component / repo | Version | Candidate HEAD SHA | Artifact (deterministic tar.gz) | SHA-256 digest | History preserved (simplified / full / candidate commits) | Source files (source / preserved / candidate) |
|---|---|---|---|---|---|---|
| `contracts` / `alphadev-contracts` | `1.0.0` | `047b09df8785b81d849058b2c003a58452bd90d3` | `contracts.tar.gz` | `sha256:b21308c7154e150c561e3bf0b45ab1f67eec9a0eab0ade7740f6d3c1d6d72174` | 20 / 20 / 21 (1 overlay) | 22 / 22 / 31 |
| `governance` / `alphadev-governance` | `0.1.0` | `4f13648ea10218cde0a62a303db206d0f77f0137` | `governance.tar.gz` | `sha256:3b086d317388704b7523058bd3b9de0b58fc5fa00bc5be24d00fb29f99268b5d` | 28 / 30 / 29 (1 overlay, 2 path-empty merges pruned) | 251 / 251 / 259 |
| `agent_factory` / `alphadev-agent-factory` | `0.1.0` | `4720ebbc05fa3f1d4d226cffdf05b7b322c42d0a` | `agent_factory.tar.gz` | `sha256:3a55c88e1e7da29bf2b2a12a900a3fe9a18cd48b58f5986685d354b06d34c0b3` | 28 / 34 / 32 (31 preserved incl. path-relevant merges + 1 overlay, 3 pruned) | 91 / 87 / 95 (4 explicit packaging overrides) |
| `platform` / `alphadev-platform` | `0.1.0` | `87917eef51ebf3bcab28ffc366002a55d54098f5` | `platform.tar.gz` | `sha256:8c34db96a469b540c5c437f30e996e49c46a0d829d89e9a457a8b2925058d12b` | 3 / 5 / 4 (1 overlay, 2 pruned) | 19 / 19 / 30 |

All four extraction receipts are `PASS / EXTRACTION_CANDIDATE_PRESERVED`; independent `tools.repo_extraction verify` receipts are `PASS / CANDIDATE_VERIFIED`. Each candidate has only `refs/heads/candidate/<repo>`, no remotes, clean working tree, unchanged source, preserved messages/content, absent old source tip and clean `git fsck --strict` with 0 unreachable objects.

Current-source updates carried into overlays/pins:

- **Contracts (20 schemas):** fresh source has 19 schemas (including V6-A03 `repository-extraction.schema.json` and V6-A09 `xplan-sync.schema.json`) plus candidate-overlay `platform-integration.schema.json` committed by V6-A11. `VERSION`=`1.0.0`; `manifest.json` records title/`$id`/consumers/sha256 for all 20.
- **Governance:** unchanged V6-A03 eight-module package scope (`architecture_governance`, `canon_registry`, `database_governance`, `data_boundaries`, `coverage_governance`, `module_architecture`, `solid_governance`, `ci_governance`), freshly extracted with current zero-debt `architecture/*` snapshot, `database/alphadev/**` including `analytics/migrations/0002_governance_read_model.sql`, updated `contracts.pin.json` requiring all 20 contracts schemas, and updated candidate test runner. 11 additional governance-context modules (document/AgentOps/prompt/X-Plan) remain co-located pending an explicit next-wave scope/ownership decision; this is recorded rather than claimed extracted.
- **Agent Factory:** current V6 changes included (`xplan_port.py` explicit planner port, V6-A08 context/continuity updates, harness model/schema parity). `contracts.pin.json` pins `contracts 1.0.0` at `047b09df…` / digest above and the `agent-context-binding.schema.json` digest. Offline `uv build --offline` built reproducible sdist/wheel (`agent_factory-0.1.0.tar.gz` `sha256:4ddeae3612000658a7c839a6f4a41b41347834e2f7dd972f3b1c27202948b6bc`; `.whl` `sha256:1a6ebe00dd0cd42e59d5e8b7e107d335453630d0c33961c281174fe056889a6f`); not published/signed. `uv sync --offline --frozen --dev` is **NOT_RUN/blocked**: offline cache lacks lock-pinned `temporalio==1.36.1`.
- **Platform:** unchanged `tools/release_bom.py` plus tests/fixtures/AD-03 doc and candidate-only composition helper/CI templates; `contracts.pin.json` pins contracts `1.0.0`, `release-bom.schema.json`, `ci-governance.schema.json`, `platform-integration.schema.json`.

## 2. Populated platform candidate BOM

BOM path: `release/release-bom.candidate.json` (`alphadev.release-bom/1`, `release_id=alphadev-v6-a11-local-candidate-2026.12.24`); source manifest: `release/candidate-manifest.json`; integration receipt: `release/integration-receipt.json` (`alphadev.platform-integration/1`). The BOM pins all 11 canonical components to exact SemVer, exact 40-hex git SHA, sha256 artifact digest and exact `==X.Y.Z` dependency pins; no component field is null.

| Component | Version | Git SHA | Artifact digest | Composition status |
|---|---|---|---|---|
| `contracts` | `1.0.0` | `047b09df8785b81d849058b2c003a58452bd90d3` | `sha256:b21308c7154e150c561e3bf0b45ab1f67eec9a0eab0ade7740f6d3c1d6d72174` | extracted candidate |
| `governance` | `0.1.0` | `4f13648ea10218cde0a62a303db206d0f77f0137` | `sha256:3b086d317388704b7523058bd3b9de0b58fc5fa00bc5be24d00fb29f99268b5d` | extracted candidate |
| `agent_factory` | `0.1.0` | `4720ebbc05fa3f1d4d226cffdf05b7b322c42d0a` | `sha256:3a55c88e1e7da29bf2b2a12a900a3fe9a18cd48b58f5986685d354b06d34c0b3` | extracted candidate |
| `platform` | `0.1.0` | `87917eef51ebf3bcab28ffc366002a55d54098f5` | `sha256:8c34db96a469b540c5c437f30e996e49c46a0d829d89e9a457a8b2925058d12b` | extracted candidate; `candidate_sha` |
| `core` | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `sha256:d619a6f66732643de8becd02f14fdccd7865b8cd053884a2ff4eb73b99561e72` | co-located source slice |
| `context` | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `sha256:f5b8f8b22a646c71e26b17dd2ceebd63668c49520309d15b69343a2b1c0cede9` | co-located source slice |
| `knowledge` | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `sha256:7159dd3d771672a988d6a094391fc4b983c87fa5c23034257542efaf30173c67` | co-located source slice |
| `quality` | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `sha256:5aa03b801c9d13fcd732a29b1f3accb8aaedcf64d6533b46c42aaee50f47683b` | co-located source slice |
| `analytics` | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `sha256:10cdaf00e253504557940003b219ec255ef0df4ef5c32d2ca644b4ea9fa7fa15` | co-located source slice |
| `console` | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `sha256:8ca46d28cb3050b7d50a49b5e700dc0631a58f3af2c0a3c0e8b423b8bc61508a` | co-located source slice |
| `integrations` | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `sha256:567b578c014619584a985d95d540bd5043fb158de94c284e5cf4f5aa93e3fcac` | co-located source slice |

- **Dependency graph:** acyclic exact pins: `core`→`contracts`; `governance`→`contracts`; `agent_factory`→`contracts`; `knowledge`→`contracts`; `context`→`contracts`,`knowledge`; `quality`→`contracts`,`governance`; `analytics`→`contracts`; `console`→`contracts`,`analytics`; `integrations`→`contracts`; `platform`→all other 10 components.
- **Contract version:** `compatibility.contract_version=1.0.0` matches `contracts.version`; candidate contract pins for governance (20 schemas), agent_factory (1), platform (3) were verified against the extracted contracts candidate schema bytes.
- **Database revision:** `compatibility.database_revision=2`; `database/alphadev/ownership.json` + 9 module migration files were digest-verified through `database/alphadev/analytics/migrations/0002_governance_read_model.sql` (contiguous per module, module order declared in ownership, governance candidate bytes match source). No live DB was touched.
- **Co-located markers:** the seven non-extracted components are explicitly marked `co_located=true` in the integration receipt with declared source paths; their artifacts are deterministic path-filtered `git archive` slices at `53e20de…` for pinning/digest verification, not independently built/distributed packages. Their version `0.8.2` is the `alpha-wiki-creator` package version.
- **Acceptance status:** `acceptance.status=NOT_RUN` with existing repo evidence refs; `compatibility.integration_receipt.status=UNKNOWN` (draft-permitted; full platform integration/acceptance is not PASS).
- **BOM contract validation (existing validator, unchanged):**
  - Command result: `status=FAIL`, `verdict=REJECTED`, **sole finding** `INCOMPATIBLE_DATABASE_REVISION` (`database_revision 2 is outside supported matrix [44, 45]`); all other draft rules pass; `evidence.artifact_verification=PASS`, 11/11 artifact checks PASS.
  - Raw receipts: `<evidence-root>/receipts/release-bom-candidate-validation.json` and CLI duplicate `release-bom-candidate-cli-validation.json`.
  - Because `tools/release_bom.py` is an existing tool outside permitted edits, this candidate is **not** `DRAFT_VALID`, `RELEASE_CANDIDATE_VALID` or accepted; the proposed matrix (`44..45`) must be reconciled with AlphaDev's own database revision `2` by the owner/controller. No fake revision (`44`/`45`) or null was written to hide the mismatch.

## 3. Integration receipt and cross-component checks

Receipt: `release/integration-receipt.json` (`alphadev.platform-integration/1`), schema `contracts/platform-integration.schema.json`. It binds exact `source_sha=53e20de…`, `candidate_sha=87917eef…` (platform candidate commit), all 11 component SHAs/digests, versions, dependencies, contract pins, database migrations, executed checks, failures/NOT_RUN lists, reproducibility digests and non-claims. Tool: `tools/platform_assemble.py` composes `tools.release_bom.validate_bom_file` and `tools.repo_extraction.build_artifact`; it does not implement a second BOM validator.

| Check | Result | Evidence |
|---|---|---|
| Source SHA / component SHAs / package versions | **PASS** 11 components bound; contracts `VERSION=1.0.0`; governance/platform/factory pyproject `0.1.0`; co-located source pyproject `0.8.2` | `release/integration-receipt.json`; manifest |
| Candidate hygiene (no remotes, branch-only refs, clean tree, `git fsck --strict`, old source tip absent) | **PASS** 4/4 extracted candidates; artifacts reproducible | `<evidence>/receipts/*-extraction.json`, `*-verification.json`, `test-results/*-git-hygiene.txt` |
| Contract pins vs extracted contracts candidate | **PASS** governance 20 schemas, factory 1, platform 3; `contracts.pin.json` SHAs/digests match contracts `047b09df…` and artifact digest | integration receipt `contract_pins` |
| Dependency pins / cycle check | **PASS** exact `==X.Y.Z`, all 11 components, acyclic | integration receipt `dependency_graph` |
| SQL migration revision compatibility | **PASS** local self-schema through 0002 (9 module migrations; roles/grants untouched); **blocked** at BOM validator matrix (44/45) | integration receipt `database_migrations`, `database` |
| Artifact digest verification | **PASS** 11/11 BOM digests match local artifact bytes under `<evidence>/artifacts/` | BOM validation receipt `artifact_checks` |
| Reproducibility | **PASS** two independent offline rebuilds per component into fresh temp dirs match BOM digests for all 11 artifacts | integration receipt `reproducibility` (`rebuild_count=2`) |
| Contracts candidate test entry | **PASS** `./run-tests.sh` → 4 tests OK | `<evidence>/test-results/contracts-candidate-tests.txt` |
| Governance candidate test entry | **PASS** 139 run, 0 failures/errors, 1 skipped (PyYAML), 31 explicitly excluded `NOT_RUN_DEPENDENCY_OR_MONOREPO_SNAPSHOT` (23 `ci_governance` integration tests require platform `tools.release_bom`; 8 monorepo/V6-overlay/profile snapshot tests) | `<evidence>/test-results/governance-candidate-tests.txt` |
| Factory candidate tests/imports/build | **PASS** layout 3 tests OK; stdlib imports including `xplan_port` OK; offline wheel/sdist built twice with identical digests; **NOT_RUN**: frozen offline sync (`temporalio==1.36.1` missing from cache), full harness/Temporal/live tests, Docker build | `<evidence>/test-results/factory-*`, `artifacts/factory-build/` |
| Platform candidate test entry | **PASS** 26 run, 0 failures/errors, 1 skipped, 1 explicit monorepo extraction-plan test excluded | `<evidence>/test-results/platform-candidate-tests.txt` |
| New unit tests (`tests.unit.test_platform_release`) | **PASS** 10 tests: integration schema validation/negative tamper, BOM completeness/refs, validator matrix finding, manifest checks, tool slice determinism, dependency cycle/pin detection, DB revision 0002, BOM object+artifact validation, CLI exit code 2 (combined run with existing release-BOM/extraction tests: 47 tests OK) | `<evidence>/test-results/repo-new-release-bom-extraction-tests.txt` |
| New tool architecture registration | **PENDING OWNERSHIP** `tools/platform_assemble.py` is a new module not mapped in `architecture/module-boundaries.json`/baseline; not edited per ownership, controller must register/refresh baseline under review | report only |

Raw command/result files are under `<evidence-root>/test-results/`, receipts under `<evidence-root>/receipts/`, source state under `<evidence-root>/source-state.json`, and the machine-readable evidence inventory under `<evidence-root>/WAVE-MANIFEST.json`.

## 4. New repo files (exclusive ownership; no existing files modified)

- `contracts/platform-integration.schema.json` — `alphadev.platform-integration/1` receipt contract (source/component SHAs, artifact/dependencies/pins, database migrations, checks/failures/not_run, reproducibility, admission decision, false non-claim flags).
- `tools/platform_assemble.py` — stdlib-only assembly/verification CLI reusing `tools.release_bom` and `tools.repo_extraction`; builds co-located source-slice artifacts deterministically, assembles BOM, validates via existing validator, checks contracts/pins/dependencies/SQL migrations/hygiene/tests/reproducibility and emits integration receipt.
- `release/candidate-manifest.json`, `release/release-bom.candidate.json`, `release/integration-receipt.json`, `release/README.md` — candidate manifest/BOM/receipt and operator deployment/rollback/reproducibility guide.
- `tests/unit/test_platform_release.py` — 10 tests for schema, real BOM/receipt, validator behavior and tool.
- `docs/architecture/V6-A11-RELEASE-BOM.md` — this report.

Excluded and kept co-located: `core`, `context`, `knowledge`, `quality`, `analytics`, `console`, `integrations` (7 components). Their artifacts are declared source slices from `53e20de…` and must become independent future extraction candidates before full 11-component platform acceptance.

## 5. Deployment / rollback procedures and reproducibility manifest (prepared, not executed)

Reproducibility: fixed `--observed-at 2026-12-24T00:00:00Z`; specs/overlays under `<evidence>/specs`, `<evidence>/overlays`; artifact build via `tools.repo_extraction.build_artifact` (extracted candidates) and deterministic `git archive` path slices (co-located) via `tools.platform_assemble build-artifacts`; BOM assembled with `assemble-bom`; integration verification with `verify` (runs component tests and two-rebuild reproducibility). Exact commands are in `release/README.md` and `<evidence>/reproducibility.md` (if present) / receipts. All 11 artifact digests are reproducible across two independent builds; no network or package publication occurred.

Deployment (only after admission granted by owner/AD-08; **not executed**):

1. Resolve blockers (§6), reconcile database compatibility matrix/contract, re-extract remaining 7 components, produce new populated BOM and valid `release_candidate` validation with artifact digests.
2. Obtain independent acceptance evidence for exact candidate/component SHAs; local component tests/merge do not substitute.
3. Build/publish immutable artifacts once per exact SHA to an owner-approved registry; verify sha256 against BOM before deployment.
4. Deploy only through existing manual protected Railway/X2B/4Prime routes; no new orchestrator/service/runner/deploy route. Database migration application requires owner approval, authorized DSN/catalog baseline, checkpoint, writer fencing and single-transaction execution.

Rollback (**not executed**):

1. On admission/validation failure, stop before publish/deploy; keep source commit and candidate dirs; no remote action occurred.
2. Future published release rollback: issue a new BOM pinning previous accepted exact component versions/SHAs/digests, validate in `release_candidate` mode, then use only existing manual protected rollback routes; never force-push or rewrite history.
3. Tooling/contract rollback via reviewed revert MR; breaking contract changes require new major version/`$id`; extraction rollback preserves the source monorepo as authoritative and stops further waves.

## 6. Admission decision and required blockers

**Exact decision:** `LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED`.

Why not admitted:

- **7/11 components co-located** (`core`, `context`, `knowledge`, `quality`, `analytics`, `console`, `integrations`) — no independent repositories/artifacts; their current artifacts are source slices only. Full 11-component acceptance requires independent extraction candidates/SHAs/artifacts/tests and owner review for each.
- **Existing BOM validator matrix mismatch:** actual `database/alphadev` migration revision is 2 (through analytics 0002), but unchanged `tools/release_bom.py` matrix allows `[44, 45]`; draft BOM validation is `FAIL/REJECTED` with only `INCOMPATIBLE_DATABASE_REVISION`. Owner/controller must reconcile matrix/contract (tool edit was out of scope).
- **Runtime/live/qualification NOT_RUN:** runtime EX-02 (Temporal pollers 0, runtime container blocked, owner redeploy required), live PostgreSQL catalog/DSN/migration authorization absent, real full-project coverage and QUAL-05..13 evidence absent, independent AD-08/QUAL-13 acceptance absent, remote repo/push/package publication/deployment not performed.
- **Factory full runtime/build gaps:** offline frozen sync blocked by missing lock-pinned `temporalio==1.36.1`; full harness/Temporal/live tests and Docker build NOT_RUN; external planner/context plugin-root pins remain integration work.
- **Governance scope/exclusions:** 11 V6 governance modules remain co-located pending scope decision; 31 candidate tests explicitly excluded (`NOT_RUN` never converted to PASS); 1 PyYAML test skipped without PyYAML.
- **Ownership registration pending:** new `tools/platform_assemble.py` module mapping/baseline and new `contracts/platform-integration.schema.json` canon registration are left to controller/orchestrator per ownership.

## 7. Sources read (read-only)

`AGENTS.md`; `docs/roadmap-execution.md` §34.14; `docs/architecture/{V6-A02-ARCH-DEBT,V6-A03-EXTRACTION,V6-A06-CANON-ADOPTION,V6-A07-SQL-LIVE,V6-A04-RUNTIME,V6-A08-FACTORY-CONTINUITY,V6-A09-XPLAN-OPERATIONAL,V6-A10-CONSOLE-LIVE,AD-01-DATA-BOUNDARIES,AD-03-MULTIREPO}.md` (V6-A05 standalone doc absent; current V6-A05 CI commit `b40c3c1`/workflow was read); `contracts/{release-bom,repository-extraction}.schema.json`; `tools/{release_bom,repo_extraction,module_architecture,database_governance,data_boundaries}.py`; `architecture/{module-boundaries,dependency-baseline,profile,solid-policy}.json`; `alphadev.yaml`; `.alphadev/manifest.json`; `governance/canon-ownership.json`; `database/alphadev/ownership.json` and migrations through `analytics/migrations/0002_governance_read_model.sql`; prior evidence `v5-ad-03-multirepo-evidence-20261223/` and `v6-a03-extraction-evidence-20261224/` (specs/manifests only, no stale SHAs reused); current main state at `53e20de…`.
