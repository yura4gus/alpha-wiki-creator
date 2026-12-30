# AD-03-MULTIREPO — Multi-Repository CI/CD & Platform Release (Proposed)

- **Status:** PROPOSAL + LOCAL VALIDATION (`IMPLEMENTED_LOCAL_PASS`, not CI/Stage/Production acceptance)
- **Owner:** AD-03 DevOps Engineer
- **Base:** `dbbcb71` on branch `codex/v5-ad-03-multirepo-20261223` (isolated worktree)
- **Date:** 2026-12-24
- **Scope:** proposed GitLab group `alphadev`, 11 proposed repositories, extraction candidates, release BOM contract (`alphadev.release-bom/1`), validation tool/CLI, existing CI/CD reuse and rollback policy.

**No `alphadev-*` repository was created. No remote calls, pushes, MR changes, GitLab settings, runners, variables, Railway services or package publications were made.** Every remote/owner action below is pending explicit owner approval.

## 1. Strategy and constraints

- GitLab is the CI/CD and code-review system of record; GitHub stays a compatible mirror/adapter surface for the existing `alpha-wiki-creator` repository until owner migration.
- Reuse existing CI/CD and runtime assets: X2B `ci/module` R30.2, X2B `scripts/ci/source-security.py`/config/rule tests, X2B `ci/common.gitlab-ci.yml`, and the existing 4Prime app/site/design-system `.gitlab-ci.yml` pipelines. Existing runner tag `x2b-railway-ci` and existing Railway/Temporal/PostgreSQL topology stay unchanged.
- No new orchestration system, runner, event broker, database, queue, task manager, roadmap or backlog is introduced. `X-Plan` remains the operator control plane.
- **LVH reference remains unresolved:** the AD-02/AD-03 audit found no LVH artifact in X2B, 4Prime, Alpha-Wiki or evidence roots. The concrete reusable baseline is the X2B CI module plus 4Prime pipelines. Owner must name LVH or confirm X2B assets are the intended reuse base.
- Each component has one owner and one source of truth. Contract schemas live in `alphadev-contracts`; runtime/context/governance/quality/analytics/agent-factory code moves only after extraction review; `alpha-wiki-creator` retains its existing name until owner decides on a group move/alias.
- Release BOM validation is a contract gate only. It is not independent acceptance, deployment approval or platform qualification; component pipeline green, `LOCAL_PASS`, `CI_PASS`, merge and BOM `PASS` never imply `ACCEPTED` or production readiness. `UNKNOWN` is never PASS.

## 2. Proposed GitLab group and repository map

Target GitLab group: **`alphadev`** (proposed, not created). All 11 repositories below are proposals; source paths are actual paths in this repository at the base SHA and may overlap at documentation/test boundaries that must be resolved before extraction.

| # | Proposed repo | BOM component | Phase | Action | Actual AlphaDev source paths (current repo) | Notes / dependencies |
|---:|---|---|---:|---|---|---|
| 1 | `alphadev-contracts` | `contracts` | 1 | EXTRACT | `contracts/` | Versioned JSON schemas (quality, analytics, release BOM); no executable runtime. |
| 2 | `alphadev-platform` | `platform` | 1 | EXTRACT | `AGENTS.md`, `.github/workflows/`, `docs/roadmap-execution.md`, `docs/architecture/`, `docs/operations/{STARTUP,RUNTIME_REGISTRY,ACTIVE_PROJECTS,ENGINEERING_BACKLOG,READINESS_GATES,CODE_INTELLIGENCE}.md`, `docs/operations/EVIDENCE_INDEX.json`, `tools/release_bom.py`, `tests/unit/test_release_bom.py`, `tests/fixtures/release_bom/` | Platform CI/release contracts and operational entrypoints; future `ci/templates/`, `releases/`. Owns no deployment jobs or new orchestrator. Depends on contracts/core/governance/factory/context/knowledge/quality/analytics/console/integrations. |
| 3 | `alphadev-agent-factory` | `agent_factory` | 2 | EXTRACT_PROOF | `factory/` | Self-contained package (`pyproject.toml`, `uv.lock`, tests, Dockerfile, Railway deploy scripts). Bounded local extraction proof target; depends on contracts/core/context. |
| 4 | `alpha-wiki-creator` | `knowledge` | 2 | RETAIN_AND_PACKAGE | `skills/`, `commands/`, `references/`, `assets/`, `.claude-plugin/`, `.codex-plugin/`, `.claude/`, `.codex/`, `wiki/`, `raw/`, `README.md`, `CHANGELOG.md`, `LICENSE`, `pyproject.toml`, `uv.lock` | Existing repo keeps its name for compatibility; plugin/knowledge authoring and wiki memory remain here. GitLab group move/alias pending owner. Depends on contracts. |
| 5 | `alphadev-context` | `context` | 2 | EXTRACT | `tools/{wiki_engine,wiki_search,status,ingest_pipeline,lint,doctor,render_dot,render_html,render_mermaid,orchestrate,handoff,prompt_library,worktree_snapshot,_agentops}.py`, `scripts/{bootstrap,bootstrap_cli,install_codex,install_opencode,add_entity_type,interview}.py`, `.alpha-wiki/` | Alpha-Wiki context/memory engine, retrieval, renderers, runtime bootstrap/config. Depends on contracts/knowledge; consumes knowledge templates. |
| 6 | `alphadev-core` | `core` | 3 | EXTRACT | `tools/{__init__,_models,classify}.py`, `scripts/__init__.py`, `tests/__init__.py`, `tests/conftest.py` | Shared deterministic types/classifier scaffolding; future `core/`. Must not duplicate modules owned by governance/context/quality/analytics. Depends on contracts. |
| 7 | `alphadev-governance` | `governance` | 3 | EXTRACT | `tools/{document_worker,document_maintenance,backlog,contracts_check,claims_check,contradiction_detector,project_audit,init_audit,security,review,rollup}.py` | Document governance, backlog sync, review/rollup, claims/contracts/security checks. Depends on contracts/core. |
| 8 | `alphadev-quality` | `quality` | 3 | EXTRACT | `tools/{release_audit,release_check,release_smoke}.py`, `tests/unit/test_{release_audit,release_guardrails,release_smoke,audit_docs}.py`, `docs/operations/{QUALITY_METRICS,BENCHMARK_PROTOCOL,LONGITUDINAL_BENCHMARK,BENCHMARK_RESULTS_X2B-69}.md` | Quality gates, release audit/smoke and benchmark contracts; schemas remain in contracts. Depends on contracts/core/governance. |
| 9 | `alphadev-analytics` | `analytics` | 3 | EXTRACT | `scripts/{alphadev_analytics,operator_dashboard}.py`, `tests/unit/test_{alphadev_analytics,operator_dashboard}.py` | Existing read model + provisional local dashboard; future `analytics/`. Consumes contracts SQL/read models; no new analytics DB/service/broker. Depends on contracts/core. |
| 10 | `alphadev-integrations` | `integrations` | 4 | EXTRACT | `tools/{_env,xplan_dry_run}.py`, `scripts/{harness2_alpha_wiki,openflowkit_pilot}.py`, `scripts/openflowkit_smoke.sh` | X-Plan/Harness²/OpenFlowKit/Railway/provider adapters; factory/deploy and `factory/scripts/railway_deploy.sh` stay with `alphadev-agent-factory` until phase 2 completes, then may move here. Depends on contracts/core. No new orchestration system. |
| 11 | `alphadev-console` | `console` | 5 | FUTURE | `docs/operations/{CONTROL_CENTER,CONTROL_CENTER_MVP}.md` (spec references only) | No console source exists yet; future `console/` path absent. Standalone console deferred P2; Analytics MVP pages may stay in analytics until UI extraction. Depends on contracts/analytics. |

Canonical component ids (all 11 are mandatory in release-candidate BOMs; a component that does not ship must carry forward its prior exact version/SHA/digest rather than be omitted):

`contracts`, `core`, `governance`, `agent_factory`, `context`, `knowledge`, `quality`, `analytics`, `console`, `integrations`, `platform`.

### 2.1 Local extraction candidates and order

`python3 -m tools.release_bom plan-extraction --repo-root .` emits a read-only JSON plan (`alphadev.multi-repo-extraction-plan/1`) containing the repo -> component map, candidate paths, commits touching each path (`git log --format=%H`), unique commit count, action, phase/order and notes. It only runs local read-only git commands and re-checks HEAD/status before returning; it never creates repositories or rewrites history.

Order and phases are declared in `tools/release_bom.py:REPO_PLAN`:

1. Phase 1 — contracts baseline then platform release/CI contracts (`alphadev-contracts`, `alphadev-platform`).
2. Phase 2 — self-contained factory extraction proof, retained knowledge repo, context engine (`alphadev-agent-factory`, `alpha-wiki-creator`, `alphadev-context`).
3. Phase 3 — core scaffolding, governance, quality, analytics (`alphadev-core`, `alphadev-governance`, `alphadev-quality`, `alphadev-analytics`).
4. Phase 4 — integrations (`alphadev-integrations`).
5. Phase 5 — console UI when implemented (`alphadev-console`, currently FUTURE; plan emits only spec references).

Extraction execution rule: create a temporary clone with `git clone --no-hardlinks`, rewrite only the candidate branch with `git filter-branch --prune-empty --subdirectory-filter <path>` (or an equivalent reviewed git-built-in method), verify commit count/messages/tree against the source path, then push to a **new** proposed repo only after owner approval. Never rewrite `main` or shared history; never force-push existing repos.

**Bounded local proof (executed):** `factory/` -> `alphadev-agent-factory` was cloned to the temporary evidence directory and filtered with `git filter-branch --prune-empty --subdirectory-filter factory -- candidate/alphadev-agent-factory`. The candidate preserved all 25 commits touching `factory/` and their commit messages; the source worktree HEAD/branch/status were unchanged before and after. Candidate receipt: `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v5-ad-03-multirepo-evidence-20261223/extraction-candidate.json`. This proof creates no remote repository and publishes nothing.

Rollback for an extraction: keep the original monorepo paths intact during the transition; if the extracted repo fails review/build, stop publishing it, pin the previous exact component version/SHA/digest (carry-forward) or revert the extraction MR, and archive/hide the empty/experimental repo only through owner admin action. No history rewrite of the source repo; original commit SHAs remain valid.

## 3. Existing CI/CD, MR and recovery context preserved

Reusable existing assets (read-only audit references; no live calls made in this task):

| Asset | Existing location (audited 2026-12-23) | Reuse decision |
|---|---|---|
| X2B CI module R30.2 + adapter/rules tests | X2B `ci/module/`, `scripts/ci/{ci-rules.mjs,ci-config.mjs,effective-config.test.mjs,release-tag-identity.mjs}` | Pattern for pinned config/rule selectors/tests; not copied blindly into 4Prime repos. |
| X2B source security | X2B `scripts/ci/source-security.py`, `SOURCE_SECURITY.md` | Keep/reuse fail-closed secret/source admission policy in every repo; no secret values in logs/receipts/argv. |
| X2B common runner/templates | X2B `ci/common.gitlab-ci.yml`; runner tag `x2b-railway-ci` | Reuse existing tag/infra only; no new runner or deployment route. |
| 4Prime pipelines | `4prime-app/.gitlab-ci.yml` (`static`, `gitleaks`, `browser:tests`, build/deploy), `4prime-site/.gitlab-ci.yml` (validate/build/test/package/manual deploy/verify/receipt), `4prime-design-system/.gitlab-ci.yml` (drift gate) | Preserve existing jobs/deploy lines; add only a BOM validation job proposal where needed. |
| Agent Factory runtime | `factory/Dockerfile`, `factory/RAILWAY.md`, `factory/deploy/`, Railway services `agent-factory-runtime`, `agent-factory-harness` | Keep existing single image/topology; no duplicate deployment route or service. |
| Alpha-Wiki CI | `.github/workflows/plugin-ci.yml` | Existing plugin CI remains; GitLab-first CI is a proposal for extracted/platform repos, GitHub adapter only if needed. |

Existing recovery context that must not be duplicated or overwritten by AD-03:

- X2B merge requests `!429` (Draft/open, conflicts/failed pipeline) and `!449` (X2B-69 CI toolchain image/digest, Draft/open, pipeline success) remain owned by their existing authors; do not create duplicate MRs or duplicate toolchain work.
- 4Prime MR `!25` candidate and pipelines remain existing review/acceptance work; 4Prime repos currently have `only_allow_merge_if_pipeline_succeeds=false`, no protected tags, and design-system lacks an explicit runner tag.
- X2B runner capacity/variable cleanup (stale `X2B_V46_*`/V45 variables, paused/stale runners) is an owner/admin action from the A6 receipt; no runner changes here.
- Existing Railway trial expiry / Temporal pollers 0 / Harness auth blocked / ITSPlan API 401 remain open blockers; AD-03 does not claim runtime restoration.

## 4. Unified CI flow, profiles and CI integration template

GitLab-first unified flow (one build artifact per exact SHA; deployment only through existing manual protected routes):

```
Validate -> Test -> Build -> Verify -> (manual, protected) Deploy -> Receipt
```

| Profile | Trigger (proposed) | Jobs allowed | Deployments |
|---|---|---|---|
| Fast MR | Merge request event | BOM contract parse/validate (draft), lint/format/secret scan, targeted unit/contract/rule tests, changed-component checks | None |
| Full QA | Default branch / release candidate MR / scheduled qualification | Full unit/integration/security/architecture tests, one reproducible build per SHA, artifact digest generation/verification, BOM release-candidate validation | None |
| Deploy / Release | Protected tag/release or manual pipeline on protected ref | Consume already-built exact-SHA artifacts and release BOM receipt; existing manual deploy/verify routes only | Existing protected deploy jobs only; no duplicate deploy job |

CI integration design (proposal only; do **not** modify existing pipelines from this task):

- Add one `release-bom:validate` job to an existing validate/check/test stage of an existing GitLab CI file, reusing the existing `x2b-railway-ci` runner tag and a pinned Python image. Do not add runners, stages, deploy jobs, publish jobs or environment routes.
- MR pipelines run `--mode draft`; protected tag/release pipelines run `--mode release_candidate` with a protected `RELEASE_BOM_ARTIFACT_ROOT` and `GIT_DEPTH: "0"` (exact source SHA and optional plan/extraction history). The job emits `release-bom-receipt.json` as an artifact even on failure (`when: always`).
- `GIT_DEPTH: "0"` is only needed for release-tag/source history; shallow MR pipelines may use the default after confirming exact `CI_COMMIT_SHA` binding. No secret values are passed to the validator; it only reads local files/git.
- CI variable names below are proposals; protected/group variables and artifact store require owner/admin provisioning. Do not put credentials in repo variables or receipt output.

```yaml
# PROPOSAL ONLY (not applied). Add this single validation job to an existing
# GitLab CI validate/check stage; keep existing deploy/publish jobs untouched.
release-bom:validate:
  stage: check
  image: python:3.12-slim-bookworm
  tags: [x2b-railway-ci]
  variables:
    GIT_DEPTH: "0"
    RELEASE_BOM_PATH: release-bom.json
    RELEASE_BOM_MODE: draft        # protected tag pipeline: release_candidate
    # RELEASE_BOM_ARTIFACT_ROOT is a protected/group variable pointing at built artifacts
  rules:
    - if: '$CI_PIPELINE_SOURCE == "merge_request_event"'
    - if: '$CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH'
    - if: '$CI_COMMIT_TAG'
  script:
    - |
      set -eu
      if [ -n "${RELEASE_BOM_ARTIFACT_ROOT:-}" ]; then
        python3 -m tools.release_bom validate \
          --bom "$RELEASE_BOM_PATH" --mode "$RELEASE_BOM_MODE" \
          --repo-root . --artifact-root "$RELEASE_BOM_ARTIFACT_ROOT" \
          --observed-at "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
          > release-bom-receipt.json
      else
        python3 -m tools.release_bom validate \
          --bom "$RELEASE_BOM_PATH" --mode "$RELEASE_BOM_MODE" \
          --repo-root . \
          --observed-at "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
          > release-bom-receipt.json
      fi
  artifacts:
    when: always
    paths: [release-bom-receipt.json]
    expire_in: 30 days
```

Machine-readable local/CI validation command (exit `0` valid, `1` rejected, `2` input/usage/precondition error; deterministic sorted JSON receipt with exact `source_sha`, UTC `observed_at`, `status`, sorted `findings` and `evidence`):

```bash
# Draft BOM (nulls allowed; NOT_RUN/UNKNOWN statuses only)
python3 -m tools.release_bom validate \
  --bom tests/fixtures/release_bom/draft_bom.json --mode draft \
  --repo-root . --observed-at 2026-12-24T00:00:00Z

# Release candidate (all components pinned + compatibility + receipt + evidence + artifacts)
python3 -m tools.release_bom validate \
  --bom tests/fixtures/release_bom/release_candidate_bom.json \
  --mode release_candidate --repo-root . \
  --artifact-root tests/fixtures/release_bom/artifacts \
  --observed-at 2026-12-24T00:00:00Z

# Read-only extraction plan
python3 -m tools.release_bom plan-extraction --repo-root . --observed-at 2026-12-24T00:00:00Z

# Bounded extraction proof in a temporary target (never the source repo)
python3 -m tools.release_bom extract-candidate --repo-root . --path factory \
  --repo-name alphadev-agent-factory --target /tmp/alphadev-agent-factory-proof \
  --observed-at 2026-12-24T00:00:00Z
```

## 5. Release BOM contract — `alphadev.release-bom/1`

Schema: [`contracts/release-bom.schema.json`](../../contracts/release-bom.schema.json). Validator: `tools/release_bom.py` (stdlib-only Python 3.15; optional PyYAML for `.yaml`/`.yml` with graceful exit-2 fallback when absent).

| Field | Draft | Release candidate |
|---|---|---|
| `schema_version` | const `alphadev.release-bom/1` | same |
| `release_id` | non-empty `[A-Za-z0-9][A-Za-z0-9._-]*` | same |
| `candidate_sha` | 40-hex lowercase or `null` | required exact 40-hex commit SHA |
| `components` | subset allowed, or all 11; each entry requires `version`, `git_sha`, `artifact_digest`, `dependencies` (values nullable except dependencies object) | all 11 canonical components required; `version` exact SemVer, `git_sha` exact 40-hex lowercase, `artifact_digest` `sha256:<64 hex>`; `dependencies` map of `component -> ==X.Y.Z`; optional `artifact_file` relative path |
| `compatibility.contract_version` | SemVer or `null` | required; must be in proposed matrix `>=1.0.0 <2.0.0` and equal `contracts` component version |
| `compatibility.database_revision` | positive integer or `null` | required; proposed matrix `44` or `45` (owner confirmation pending) |
| `compatibility.integration_receipt` | `null` or object; status `NOT_RUN`/`UNKNOWN` only | required; `receipt_id`, `evidence_ref`, `status: PASS`, exact `candidate_sha` matching top-level `candidate_sha`, `component_shas` containing exact 40-hex SHA for every component matching `components.<id>.git_sha` |
| `acceptance.status` | `NOT_RUN` or `UNKNOWN` only | required `PASS` (`NOT_RUN`/`UNKNOWN`/`PARTIAL`/`FAIL` rejected) |
| `acceptance.evidence_refs` | list (may be empty) | required non-empty list of non-empty strings |

Validation behavior implemented and covered by tests:

- Duplicate component/JSON keys (`DUPLICATE_COMPONENT`/`DUPLICATE_KEY`), unknown components/fields, missing fields/components, invalid types/formats are rejected.
- Versions must be strict SemVer; dependency pins must be exact `==X.Y.Z`. `latest`, ranges (`^`, `~`, `>=`, `*`), bare versions, URLs and branch refs are rejected as unpinned. Dependency pin mismatches and component dependency cycles (including self-cycles) are rejected; dependencies must target known components.
- Contract version and database revision are checked against the proposed compatibility matrix; contract version must match the `contracts` component pin.
- Release-candidate integration receipt must be `PASS`, bind the exact candidate SHA and every component SHA; missing/mismatched/stale receipt SHAs are rejected (`STALE_INTEGRATION_RECEIPT_SHA`).
- Draft BOMs may carry nulls, but neither `acceptance.status` nor `integration_receipt.status` may claim more than `NOT_RUN`/`UNKNOWN` (`DRAFT_STATUS_NOT_ALLOWED` otherwise).
- With `--artifact-root`, each non-null digest is verified against local bytes using the component's `artifact_file` or convention `<component>.tar.gz` (then `.tgz`, `.zip`, `.whl`, `.artifact`, `<component>`). Missing files (`ARTIFACT_MISSING`), mismatches (`ARTIFACT_DIGEST_MISMATCH`), unsafe paths and missing artifact root cause `FAIL` (never `PASS`). Without `--artifact-root`, receipt evidence records `artifact_verification: "NOT_RUN"` and a warning so artifact verification is not implied.
- Exact source SHA is bound from `--repo-root` `git rev-parse HEAD` (read-only local git; `--repo-root` defaults to `.` when `--source-sha` is omitted), or from `--source-sha` (verified against `--repo-root` HEAD when that is also provided). Unavailable/invalid source SHA is `NOT_RUN` exit `2`; mismatch is `FAIL` exit `1`.
- Receipts always include `schema: alphadev.release-bom-validation/1`, `status` (`PASS`/`FAIL`/`NOT_RUN`), `verdict` (`DRAFT_VALID`/`RELEASE_CANDIDATE_VALID`/`REJECTED`/`INPUT_ERROR`), `scope` disclaimer, `source_sha` + origin, UTC `observed_at`, `bom_sha256`, sorted `findings` and `evidence` (component summary, artifact checks, matrix). `valid`/`PASS` means contract validation only; `platform_release_qualified` is never claimed.
- YAML input is parsed only if PyYAML is importable; JSON content in `.yaml` still works without PyYAML; otherwise `YAML_UNAVAILABLE` returns deterministic JSON receipt `status: NOT_RUN`, exit `2`.
- The validator performs no network calls, reads no credentials and never mutates BOM/source files. No secrets appear in receipts.

## 6. Package publishing and pinning strategy (proposed, not executed)

- **One immutable package per component version:** SemVer `X.Y.Z`, source-tagged `vX.Y.Z`, built once from the exact pinned commit; artifact digest recorded in the release BOM. No mutable `latest` dist-tags, ranges, branch refs or rebuild-from-different-SHA substitutions.
- **Registry decision pending owner:** reuse an existing package channel (GitLab Package Registry for the proposed `alphadev` group, existing PyPI/npm/GitHub release for `alpha-wiki-creator`, or another owner-approved registry). Do not create a new registry/service or publish anything from this task. Until decided, existing Alpha-Wiki release assets stay where they are; new repos build local/CI artifacts and record sha256 digests.
- **Exact pins only:** component `dependencies` must be `==X.Y.Z`; cross-component compatibility is validated against the BOM matrix (`contracts`/`core`/`context`/`governance`/`quality`/`analytics`/`integrations`/`console`/`platform` pin exact versions, `agent_factory` pins Python package versions, `knowledge` pins existing Alpha-Wiki plugin release). Lockfiles (`uv.lock`, `package-lock.json`) remain per-repo and are verified with frozen installs in the owning repo's CI.
- **Release flow:** protected tag -> Full QA -> one build per exact SHA -> digest compute -> release BOM candidate -> `release-bom:validate --mode release_candidate` -> independent acceptance/owner approval -> publish immutable versioned artifacts -> record receipt in existing evidence index. Publishing jobs are owner-provisioned later and must not duplicate existing deployment jobs.
- **Carry-forward:** a component not changed for a release is pinned to its last accepted exact version/SHA/digest; omission is invalid in release-candidate mode.

## 7. Protected branch, tag and release policy (proposed, owner/admin actions pending)

Apply identically to all 11 proposed repos after owner approves group/repo creation:

| Control | Proposal | Owner/admin action |
|---|---|---|
| Default branch `main` | Require MR, no direct pushes, no force push/delete, protected branch; existing repos preserve current branch names/settings | Pending GitLab admin per repo |
| Merge checks | Require successful pipeline, resolved discussions, at least one independent reviewer approval; no merge==acceptance | Pending project settings |
| Protected tags | `v*` and `alphadev-release-*` create/delete limited to maintainers/Release managers; no one else can create release tags | Pending repository settings |
| Protected environments/release | Manual protected deploy only; existing Railway/X2B/4Prime deployment routes remain; no duplicate deploy jobs | Pending owner/admin |
| Secrets/variables | Protected + masked group/project variables; no secrets in repo/logs/receipts/argv; provider canon remains X2B for X2B and secret-free static builds for 4Prime | Pending owner/admin |
| Release gate | `release-bom:validate --mode release_candidate` PASS + exact SHA receipt + artifact digest verification + independent review/acceptance evidence; otherwise HOLD | Pending controller/QA process |

## 8. Rollback procedure

1. **Contract/tool rollback:** revert the offending validator/schema/doc change through a new revert MR; never rewrite protected history. `alphadev.release-bom/1` schema semantics are immutable; breaking changes require a new schema version, keeping the previous validator able to reject unsupported versions.
2. **Release rollback:** issue a new BOM that pins the previous accepted exact component versions/SHAs/digests (no mutable tags/rebuilds), re-run `validate --mode release_candidate` with exact source SHA and artifacts, then use only existing platform deploy/rollback routes. Previous receipts/evidence remain immutable.
3. **Extraction rollback:** source repository history and paths are never rewritten; if an extracted repo fails, stop further extraction phases, pin carry-forward versions of the affected components from the monorepo, revert the extraction MR, and leave the original repo as the source of truth. Hide/archive the experimental repo only with owner admin action.
4. **CI template rollback:** remove/disable only the added `release-bom:validate` job/CI snippet; existing test/security/build/deploy jobs and their receipts remain unchanged. No remote rollback was executed in this task.

## 9. Local verification and evidence

Executed in isolated worktree (local only; no remote calls, pushes or external writes):

```bash
python3 -m unittest tests.unit.test_release_bom -q
# 23 tests ... OK (local Python 3.15.2, stdlib-only)
```

Sanitized evidence (outside repo): `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v5-ad-03-multirepo-evidence-20261223/` — `REPORT.md`, `plan-extraction.json`, `extraction-candidate.json`, `validation-draft-receipt.json`, `validation-rc-fixture-receipt.json`, `tests-results.txt`, `source-state.json`.

## 10. Gaps, risks and pending owner/remote actions

- **Not created / not applied:** GitLab group `alphadev`, 11 repos, protected settings, package publication, CI edits, runners, variables, Railway/Temporal/PostgreSQL changes, MR dispositions. All pending owner approval.
- **LVH pointer unresolved:** owner must name LVH repo/path or confirm X2B CI module/scripts + 4Prime pipelines are the reuse base.
- **Compatibility matrix is proposed:** contract range `>=1.0.0 <2.0.0` and database revisions `{44,45}` need owner/architecture confirmation (44 matches X2B live schema baseline; 45 is proposed).
- **No real release artifacts:** fixture BOM versions/SHAs/digests are synthetic test data; a real release-candidate BOM requires actual component commits, built artifacts and digests plus independent acceptance evidence.
- **Early-stage repos:** `alphadev-console` has no source yet; `alphadev-contracts`/`core`/`context`/`governance`/`quality`/`analytics`/`integrations` boundaries need per-file review before extraction; overlapping docs/tests must be resolved first.
- **Existing recovery context:** MR `!429` conflicts/failing pipeline, MR `!449` X2B-69 digest, MR `!25` independent review, 4Prime `only_allow_merge_if_pipeline_succeeds=false`/no protected tags, X2B runner capacity/stale variables, Railway trial expiry, Temporal pollers 0, Harness auth/SSH blocked, ITSPlan API 401 remain with their existing owners.
- **Document governance:** this new doc and contract were not registered in `wiki/` or shared operations/backlog/gates/evidence index because those files are outside this task's exclusive ownership; controller/owner should ingest/register if accepted.
- **Not platform acceptance:** local tests and BOM validation pass prove only local implementation/contract behavior, not CI/Stage/Production readiness or `CONTROLLED_OPERATIONAL_READY`.

## 11. Sources read (read-only)

`AGENTS.md`; `docs/roadmap-execution.md` §34.12–34.13; `docs/operations/{ACTIVE_PROJECTS,READINESS_GATES,RUNTIME_REGISTRY,ENGINEERING_BACKLOG}.md`; prior audits `alphadev-standard-audit-20261223/REPORT.md` and `alphadev-architecture-runtime-20261223/REPORT.md` (read-only); `factory/{README,RELEASE,RAILWAY}.md`, `factory/Dockerfile`, `factory/pyproject.toml`; `.github/workflows/plugin-ci.yml`; `contracts/*.schema.json`; `pyproject.toml`; repository layout.
