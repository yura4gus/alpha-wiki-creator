# AlphaDev V8 Local Platform Release Candidate (2026-12-28)

- **Release id:** `alphadev-v8-local-candidate-2026.12.28`
- **Status:** `LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED`
- **Source:** `alpha-wiki-creator` @ `5ce73277286c7ffcd2ca8f742c92832ce67bf248` (`main`)
- **Candidate SHA (platform):** `8f81e15ead7072652f7c932d4c6e446f5be37a8f`
- **Evidence root:** `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v8-bom-rebuild-20261228/`
- **Fresh extraction candidates:** `contracts` `509857ec…` (v1.0.0), `governance` `fac67661…` (v0.1.0), `agent_factory` `89e2e3bb…` (v0.1.0), `platform` `8f81e15e…` (v0.1.0); seven `0.8.2` components remain declared co-located source slices.
- **Database compatibility:** actual `database/alphadev` migration revision **2** (9 migrations through `analytics/migrations/0002_governance_read_model.sql`); `tools/release_policy.py` default matrix is `[2]` (the prior external X2B `[44,45]` matrix was the false rejection cause).
- **BOM validation:** `DRAFT_VALID`, 0 findings, artifacts 11/11 verified, receipt SHA-256 `d233c95f96df8f6a1258751157d409d6c824acc1affbe743007345f695991fb1`; integration receipt: `PARTIAL / LOCAL_CANDIDATE_ASSEMBLED`, reproducibility two rebuilds all 11 identical, failures `[]`; admission `LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED`.
- **Remaining blockers:** 7/11 components co-located; runtime/live DB/live CI/full current-HEAD coverage/independent Harness² acceptance NOT_RUN; remote publication/push/package publication not performed. Local candidate evidence is not platform acceptance or production readiness.

---

# Historical V6-A11 record (superseded for current `release/` files by the V8 rebuild above)

# AlphaDev V6-A11 Local Platform Release Candidate

- **Release id:** `alphadev-v6-a11-local-candidate-2026.12.24`
- **Status:** `LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED`
- **Source repository / commit:** `alpha-wiki-creator` @ `53e20de9f85f3313f8a805ceca89bd032d95464f`
- **Source branch:** `codex/v6-a11-release-bom-20261224`
- **Evidence root (local, sanitized):** `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v6-a11-release-bom-evidence-20261224/`
- **Scope:** local first-wave extraction candidates, a populated 11-component draft BOM, a platform integration receipt, cross-component checks and prepared deployment/rollback procedures. No remote repository creation, push, package publication, network call or Stage/Production action occurred.

Validation in this directory is local candidate evidence only. It is **not** platform acceptance, CI/Stage/Production qualification, deployment approval or production readiness. `UNKNOWN`/`NOT_RUN` is never `PASS`.

## Files

| Path | Purpose |
|---|---|
| `candidate-manifest.json` | Reproducibility/candidate manifest: exact source/component SHAs, declared co-located source slices, dependency pins, versions, local test entrypoints and database revision. |
| `release-bom.candidate.json` | Populated `alphadev.release-bom/1` draft candidate with all 11 canonical components pinned to exact versions, git SHAs, sha256 artifact digests, contract/database compatibility and integration-receipt binding (`acceptance.status=NOT_RUN`, `integration_receipt.status=UNKNOWN`). |
| `integration-receipt.json` | `alphadev.platform-integration/1` receipt binding source/component SHAs, artifact digests, contract pins, migration revision, executed checks, reproducibility result, failures/NOT_RUN items and the admission decision. |
| `README.md` | This operator summary, deployment/rollback procedure and reproducibility commands. |

New tooling/contracts are `tools/platform_assemble.py`, `contracts/platform-integration.schema.json`, `tests/unit/test_platform_release.py` and `docs/architecture/V6-A11-RELEASE-BOM.md`.

## Populated candidate components

Artifacts are generated outside the repo under `<evidence-root>/artifacts/`; `artifact_file` in the BOM is relative to that artifact root.

| Component | Version | Git SHA | Artifact | SHA-256 digest | Co-located | Dependencies |
|---|---|---|---|---|---|---:|---|
| `contracts` | `1.0.0` | `047b09df8785b81d849058b2c003a58452bd90d3` | `contracts.tar.gz` | `sha256:b21308c7154e150c561e3bf0b45ab1f67eec9a0eab0ade7740f6d3c1d6d72174` | no | — |
| `governance` | `0.1.0` | `4f13648ea10218cde0a62a303db206d0f77f0137` | `governance.tar.gz` | `sha256:3b086d317388704b7523058bd3b9de0b58fc5fa00bc5be24d00fb29f99268b5d` | no | `contracts ==1.0.0` |
| `agent_factory` | `0.1.0` | `4720ebbc05fa3f1d4d226cffdf05b7b322c42d0a` | `agent_factory.tar.gz` | `sha256:3a55c88e1e7da29bf2b2a12a900a3fe9a18cd48b58f5986685d354b06d34c0b3` | no | `contracts ==1.0.0` |
| `platform` | `0.1.0` | `87917eef51ebf3bcab28ffc366002a55d54098f5` | `platform.tar.gz` | `sha256:8c34db96a469b540c5c437f30e996e49c46a0d829d89e9a457a8b2925058d12b` | no | all other 10 components at exact pins |
| `core` | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `core.tar.gz` | `sha256:d619a6f66732643de8becd02f14fdccd7865b8cd053884a2ff4eb73b99561e72` | **yes** | `contracts ==1.0.0` |
| `context` | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `context.tar.gz` | `sha256:f5b8f8b22a646c71e26b17dd2ceebd63668c49520309d15b69343a2b1c0cede9` | **yes** | `contracts ==1.0.0`, `knowledge ==0.8.2` |
| `knowledge` | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `knowledge.tar.gz` | `sha256:7159dd3d771672a988d6a094391fc4b983c87fa5c23034257542efaf30173c67` | **yes** | `contracts ==1.0.0` |
| `quality` | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `quality.tar.gz` | `sha256:5aa03b801c9d13fcd732a29b1f3accb8aaedcf64d6533b46c42aaee50f47683b` | **yes** | `contracts ==1.0.0`, `governance ==0.1.0` |
| `analytics` | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `analytics.tar.gz` | `sha256:10cdaf00e253504557940003b219ec255ef0df4ef5c32d2ca644b4ea9fa7fa15` | **yes** | `contracts ==1.0.0` |
| `console` | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `console.tar.gz` | `sha256:8ca46d28cb3050b7d50a49b5e700dc0631a58f3af2c0a3c0e8b423b8bc61508a` | **yes** | `contracts ==1.0.0`, `analytics ==0.8.2` |
| `integrations` | `0.8.2` | `53e20de9f85f3313f8a805ceca89bd032d95464f` | `integrations.tar.gz` | `sha256:567b578c014619584a985d95d540bd5043fb158de94c284e5cf4f5aa93e3fcac` | **yes** | `contracts ==1.0.0` |

`candidate_sha` and `platform.git_sha` are the platform candidate code/template commit `87917eef…`. Co-located components share the source SHA because they are not yet independently extracted; their artifacts are deterministic declared source slices, not independently versioned packages. Version `0.8.2` is the `alpha-wiki-creator` package version.

## Contract, database and BOM validation result

- `compatibility.contract_version` = `1.0.0` matches `contracts.version`; `contracts` manifest has 20 schemas (19 from source `53e20de` plus the candidate-overlay `platform-integration.schema.json` added by this task).
- `compatibility.database_revision` = **2**: all 9 `database/alphadev` module migrations are present and digest-verified in the governance candidate/source through `database/alphadev/analytics/migrations/0002_governance_read_model.sql`; ownership matrix SHA-256 is recorded in the integration receipt.
- **BOM validation (`tools.release_bom validate --mode draft --artifact-root <evidence>/artifacts --source-sha 53e20de…`):** `status=FAIL`, `verdict=REJECTED`, **sole finding** `INCOMPATIBLE_DATABASE_REVISION` (`database_revision 2 is outside supported matrix [44, 45]`). Artifact verification is `PASS` for 11/11 artifacts; no other findings exist. `tools/release_bom.py` was not edited (ownership boundary), so this candidate is **not** `DRAFT_VALID` or a release candidate until the owner/controller reconciles the proposed database matrix with AlphaDev's own migration set.
- **Integration receipt (`release/integration-receipt.json`):** `status=PARTIAL`, `verdict=LOCAL_CANDIDATE_ASSEMBLED`, `admission_decision=LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED`. Local checks PASS for source/component SHAs, package versions, contract pins, dependency graph (exact pins, acyclic), SQL migrations, 11/11 artifact digests, two-rebuild reproducibility and independent component test entrypoints; 7 co-located components and external runtime/coverage/qualification items remain `PARTIAL`/`NOT_RUN`.

## Executed local checks

| Check | Result |
|---|---|
| `contracts` candidate `./run-tests.sh` | **PASS** 4 tests |
| `governance` candidate `./scripts/run_governance_tests.sh` | **PASS** 139 run, 0 failures/errors, 1 skipped (PyYAML), 31 explicitly excluded (`NOT_RUN_DEPENDENCY_OR_MONOREPO_SNAPSHOT`: 23 `ci_governance` integration tests requiring platform `tools.release_bom`, 8 monorepo/V6-overlay/profile snapshot tests) |
| `agent_factory` candidate layout test + stdlib imports | **PASS** 3 tests; imports incl. `xplan_port` OK |
| Factory offline wheel/sdist build (`uv build --offline`) | **PASS** reproducible `agent_factory-0.1.0.tar.gz` (`sha256:4ddeae…`) and `.whl` (`sha256:1a6ebe…`) across two builds; not published/signed |
| Factory frozen offline sync / full harness+live tests / Docker build | **NOT_RUN** — offline cache lacks lock-pinned `temporalio==1.36.1` wheel; no network/Temporal/Docker build performed |
| `platform` candidate `./scripts/run_platform_tests.sh` | **PASS** 26 run, 0 failures/errors, 1 skipped, 1 explicitly excluded monorepo extraction-plan test |
| Extraction receipts/verification for 4 candidates | **PASS** `EXTRACTION_CANDIDATE_PRESERVED`/`CANDIDATE_VERIFIED`; source unchanged, history/content preserved, only candidate branch, no remotes, clean trees, `git fsck --strict` clean, 0 unreachable objects, old source tips absent |
| Artifact digest verification | **PASS** 11/11 BOM digests match local artifact bytes |
| Reproducibility | **PASS** two independent rebuilds per component produce identical digests for all 11 artifacts |
| `python3 -m unittest tests.unit.test_platform_release -q` | **PASS** 10 tests; combined with existing release-BOM/extraction tests 47 tests OK (see `<evidence>/test-results/repo-new-release-bom-extraction-tests.txt`) |

## Reproducibility manifest / commands

Run from the source worktree with `EV=/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v6-a11-release-bom-evidence-20261224` and fixed `--observed-at 2026-12-24T00:00:00Z`:

```bash
# Fresh extraction specs/overlays (preserved under $EV/specs and $EV/overlays)
python3 -m tools.repo_extraction extract --repo-root . --spec "$EV/specs/alphadev-contracts.json" \
  --target "$EV/candidate-alphadev-contracts" --observed-at 2026-12-24T00:00:00Z
python3 -m tools.repo_extraction extract --repo-root . --spec "$EV/specs/alphadev-governance.json" \
  --target "$EV/candidate-alphadev-governance" --observed-at 2026-12-24T00:00:00Z
python3 -m tools.repo_extraction extract --repo-root . --spec "$EV/specs/alphadev-agent-factory.json" \
  --target "$EV/candidate-alphadev-agent-factory" --observed-at 2026-12-24T00:00:00Z
python3 -m tools.repo_extraction extract --repo-root . --spec "$EV/specs/alphadev-platform.json" \
  --target "$EV/candidate-alphadev-platform" --observed-at 2026-12-24T00:00:00Z
# Artifacts (extracted: repo_extraction.build_artifact; co-located: deterministic git archive slices)
python3 -m tools.platform_assemble build-artifacts --manifest release/candidate-manifest.json \
  --evidence-root "$EV" --artifact-root "$EV/artifacts" --source-repo . \
  --observed-at 2026-12-24T00:00:00Z --output "$EV/receipts/artifact-build-batch.json"
# Populated BOM + validation receipt
python3 -m tools.platform_assemble assemble-bom --manifest release/candidate-manifest.json \
  --evidence-root "$EV" --artifact-root "$EV/artifacts" --source-repo . \
  --bom-output release/release-bom.candidate.json \
  --validation-output "$EV/receipts/release-bom-candidate-validation.json" \
  --observed-at 2026-12-24T00:00:00Z
# Integration receipt (includes component tests and two-rebuild reproducibility)
python3 -m tools.platform_assemble verify --manifest release/candidate-manifest.json \
  --bom release/release-bom.candidate.json --evidence-root "$EV" --artifact-root "$EV/artifacts" \
  --source-repo . --observed-at 2026-12-24T00:00:00Z --output release/integration-receipt.json
```

`tools.platform_assemble` delegates BOM validation to `tools.release_bom.validate_bom_file` and extracted artifact creation to `tools.repo_extraction.build_artifact`; it does not duplicate BOM rules.

## Deployment procedure (prepared, NOT executed)

1. Do not admit this candidate: resolve blockers in the final section, reconcile the `release_bom` database matrix with the owner, and re-run `tools.platform_assemble verify` on the exact source/component SHAs with all checks PASS and a valid `release_candidate` BOM.
2. Require owner/AD-08 independent acceptance evidence for the exact candidate and component SHAs; component pipelines/merge/local tests never substitute for acceptance.
3. Build/publish immutable artifacts once per exact SHA to the owner-approved registry; verify sha256 digests against the BOM before any deployment. Do not rebuild from mutable refs.
4. Use only existing manual protected deployment routes (Railway/X2B/4Prime); no new orchestrator, deploy job, environment or service. Record deployment/readback receipt separately from this local evidence.
5. For database changes: no live migration is authorized here. Obtain owner DSN/change control, verify exact baseline/catalog, take checkpoint, fence writers and apply `--single-transaction` migrations through 0002 only after approval.

## Rollback procedure (prepared, NOT executed)

1. Admission failure/mismatch: stop before publication/deploy; keep exact source `53e20de…` and local candidate dirs intact; no remote rollback exists because no remote action was performed.
2. Published release rollback (future): issue a new BOM pinning the previous accepted exact component versions/SHAs/digests, verify with `release_bom --mode release_candidate`, then deploy only through existing manual protected rollback routes. Never rewrite protected history.
3. Tooling/contract rollback: revert new `tools/platform_assemble.py`/`contracts/platform-integration.schema.json`/release files via a reviewed MR; breaking `alphadev.release-bom/1` or contract changes require a new major version, not silent edits.
4. Extraction rollback: stop extraction/publication, revert extraction MRs; the source monorepo remains authoritative and previous components stay pinned at prior exact versions. Archive local candidate directories only with explicit cleanup; no source history rewrite.

## Blockers / required for full 11-component platform acceptance

- **Co-located components (7/11):** `core`, `context`, `knowledge`, `quality`, `analytics`, `console`, `integrations` remain in `alpha-wiki-creator`; each needs an owned independent extraction candidate/repository/artifact and tests before a release candidate can pin separate commits and artifacts.
- **BOM compatibility matrix:** existing `tools/release_bom.py` allows database revisions `[44, 45]` and rejects actual AlphaDev migration revision `2` (through 0002). Owner/controller must reconcile the matrix/contract or add the intended AlphaDev revision; this task was not permitted to edit the existing validator.
- **Runtime/DB/coverage/qualification NOT_RUN:** runtime EX-02 (0 Temporal pollers, runtime container blocked, owner redeploy required), no live PostgreSQL catalog/DSN authorization/migration execution, no real full-project native coverage/QUAL-05..13 evidence, no independent AD-08/QUAL-13 acceptance, no remote repository/artifact/package publication.
- **Factory:** frozen offline sync blocked by missing cached `temporalio==1.36.1`; full harness/Temporal tests and Docker build not run; external plugin-root/planner adapter pins remain runtime integration work.
- **Governance:** 8 additional V6 governance modules (document/AgentOps/prompt/xplan) remain co-located pending scope decision; 31 candidate tests are explicitly excluded (`NOT_RUN`, never converted to PASS); one PyYAML test skipped without PyYAML.
- **New tooling registration:** `tools/platform_assemble.py` is a new module not yet mapped in `architecture/module-boundaries.json`/baseline (not edited per ownership); `contracts/platform-integration.schema.json` is new and must be ingested/registered by the controller.
- **No admission:** `LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED`; full 11-component platform acceptance requires all above evidence and owner release approval.
