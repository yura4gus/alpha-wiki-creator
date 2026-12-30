# V6-A10 — AlphaDev Console Live Local Integration

- **Task:** V6-A10 AlphaDev Dashboard Live Integration (isolated worktree `codex/v6-a10-console-live-20261224`)
- **Base:** `5e779c62327ca91f290ea2e43f6b77c1a6c14ee4`
- **Status:** `IMPLEMENTED_LOCAL_PASS` (local read-only collection, renderer, UI QA and tests only; not a qualification, platform release or production acceptance result)
- **Owned files:** `scripts/alphadev_console.py`, `console/app.js`, `console/index.html`, `console/styles.css`, `tests/unit/test_alphadev_console.py`, this report. Existing contract schema `contracts/console-view-model.schema.json` is unchanged; output remains valid `alphadev.console-view-model/1`.

## What changed

### 1. Read-only local collector (`collect-local`)

`python3 scripts/alphadev_console.py collect-local --repo-root . [--artifacts-dir DIR ...] [--output PATH]`

- Resolves actual Git `HEAD`/branch/dirty state read-only (`git --no-optional-locks`, `GIT_OPTIONAL_LOCKS=0`); writes nothing to the repository; `--output` is refused inside the repository root.
- Reads repository sources at the exact snapshot: `architecture/module-boundaries.json`, `architecture/solid-policy.json`, `architecture/dependency-baseline.json`, `database/alphadev/ownership.json`, SQL migrations, `contracts/*` via the real `tools.canon_registry` discovery/validation subprocess, `AGENTS.md`, `docs/operations/EVIDENCE_INDEX.json`, `READINESS_GATES.md`, `RUNTIME_REGISTRY.md`, backlog/active projects.
- Runs existing local validators read-only with fixed `--observed-at` (`tools.module_architecture check`, `tools.architecture_governance validate` with the AlphaDev qualification profile, `tools.solid_governance check --profile library`, `tools.canon_registry discover/validate`, `tools.data_boundaries validate`); failures/unavailable tools become explicit `NOT_RUN/UNKNOWN/PARTIAL`, never PASS.
- Discovers real local evidence artifacts read-only from `EVIDENCE_INDEX.json` or explicit `--artifacts-dir`/flags: analytics snapshot (`EV-A07-3-NATIVE-TELEMETRY`), real module-scoped coverage receipt (`EV-AD06-COVERAGE-V4`), final governance qualification receipt (`EV-AD08-QA-V4`), X-Plan board snapshot (`EV-XPLAN-BOARD-SNAPSHOT-20261223`), data-boundaries replay receipt (`EV-AD01-DATA-BOUNDARIES-V5`), quality receipts under `docs/operations/quality` if present. Artifact parsing is bounded (64 MiB/file, max 200 files/dir scan).
- Deterministic reference `as_of`: explicit `--as-of` or latest of HEAD commit time and discovered content timestamps; no wall-clock timestamp is emitted. Inputs/outputs are byte-deterministic for unchanged repository/artifacts.
- Every record carries provenance (source IDs, source paths, evidence refs, exact source/candidate SHA or `UNKNOWN`, content digests, observed_at, freshness) and drill-down references; stale/wrong-SHA evidence is marked STALE with original status/percentages preserved in notes.

### 2. New real local data mapped into the existing console schema

Using existing `entity_row` extensions (no schema change):

| Area | View model location | Real local facts (current base) |
|---|---|---|
| Repository/module ownership | `code.repositories_commits.repositories` (`repository_inventory`, `bounded_context`) + `repositories_commits.measurements` | 97 modules, 11 bounded contexts, 169 internal edges, 7 external deps, 11 proposed-only target repos, physical split `false`; ownership from module policy |
| Architecture / SOLID | `code.architecture_solid` items/findings via telemetry `architecture_checks` | `module_architecture_ratchet` PASS ratchet with 6 baselined findings visible, 0 new; `architecture_governance` FAIL with 5 real violations at clean HEAD (2 cycles + 3 forbidden imports; 6 while dirty adds provenance warning); `solid_governance_static_ratchet` PASS at clean HEAD with 5 baselined legacy findings, qualitative review `NOT_RUN`, no compliance percentage/compliance key |
| Canon / API contract revisions | `overview.governance.canons`, `code.contracts` | 48 canon/ADR/policy records (YAML policy syntax checks BLOCKED when PyYAML absent — explicit, not PASS); 18 JSON Schema/coverage-policy contract refs + 18 content-addressed revisions (`content_sha256`); owners/consumers UNKNOWN/UNRESOLVED; no OpenAPI files found; API diff `NOT_RUN` |
| SQL boundaries / drift / migrations | `code.sql` items/measurements | `data_boundaries_static` EXPECTED PASS 12/12 NO_DRIFT at HEAD; 8 migrations listed with forward/rollback/destructive UNKNOWN and rollback NOT_RUN; runtime schema catalog `NOT_RUN/UNKNOWN` (no live DB probe); replay receipt PASS 21/21 at historical SHA `fe3963…` marked STALE/wrong-SHA, not current candidate credit |
| Coverage | `code.coverage` + receipts/rows | Real `alpha-wiki-coverage-governance-module.coverage-receipt.json` (`cr-d7796b9899310bd2`): line 1533/2187 = 70.1%, branch 762/1258 = 60.57%, changed-lines/function NOT_RUN/UNKNOWN, gate FAIL, bound to historical SHA `9a7872d…` (≠ HEAD) → STALE/wrong-SHA, `candidate_match=false`, not current PASS credit; weighted counts never averaged; full-project coverage explicitly NOT_RUN |
| Governance qualification / evidence | `overview.metrics`, `overview.acceptance.records`, `overview.blockers`, `code.ci_mr_evidence.evidence` | Final receipt verdict `NOT_QUALIFIED` / `LOCAL_GOVERNANCE_COMPONENTS_PASS / FULL_ENGINEERING_QUALIFICATION_INSUFFICIENT_EVIDENCE` (35/48 PASS, 2 FAIL, 1 PARTIAL, 8 NOT_RUN, 1 UNKNOWN, 1 BLOCKED; 12 blockers) marked STALE (bound SHA `e3a2751…` ≠ HEAD); 55 evidence-index entries with PRESENT/MISSING path status |
| Tasks / runtime | project rows (`task_snapshot`, runtime fields), overview metrics/gates/blockers | X-Plan board snapshot 64 tasks (Done 37, In Progress 12, Todo 9, Backlog 6), board states explicitly not verified acceptance; live runtime `BLOCKED` (EX-02 evidence), live probe `NOT_RUN`; live ITSPlan/X-Plan API `BLOCKED` (EX-01/401), snapshot-only |
| Agents / roles / teams | `agents.rows` (`role_assignment` separate from `agent` rows via analytics snapshot), `agents.measurements` | Real local analytics snapshot supplies persistent agent rows; 8 ownership roles AD-01..AD-08 parsed from `AGENTS.md` with agent/team bindings and task links explicitly `UNKNOWN`; no scoring/ranking/leaderboard; product costs/tokens preserved as in analytics snapshot |

### 3. Frontend and server

- Four screens retained: Overview / Code / Agents / Models. Shadcn-inspired Indigo light/dark tokens unchanged; compact typography.
- New/extended rows and drawers render: repository/module ownership, architecture/SOLID check metadata (`profile`, `scope`, `baseline_status`, `principle`, severity/validation), contract types/revisions/content SHA, SQL drift/validation/notes, coverage `candidate_match`/freshness, project task-snapshot board states (not acceptance), qualification acceptance record, blocker owner/required action, evidence index entries, declared-role rows separate from agent rows.
- Every row opens the evidence drawer with provenance (source IDs/paths, evidence refs, SHA/source/candidate, freshness, stale/candidate-match, content digests) and drill-down references.
- Loading/empty/error/stale/UNKNOWN/NOT_RUN/PARTIAL/DISCONNECTED/INVALID states remain explicit; NOT_RUN/UNKNOWN never show as zero/PASS.
- `serve --repo-root PATH` adds an allowlisted read-only `/api/source?path=…` endpoint for repository files referenced by the view model; only resolved regular files inside the repo and present in drill-down references are served; `/api/view-model` advertises `X-Console-Source-Links: enabled`. Without `--repo-root`, the endpoint is 404 and the flag is absent. External evidence paths remain provenance refs (never relative links).
- Loopback-only server, GET/HEAD allowlist, CSP headers, traversal rejection, no `innerHTML`/HTML sinks, no external URLs/fetch targets, single `/api/view-model` fetch. `serve`/`render` behavior and schema unchanged.

## Commands and verification

```bash
# Existing render/serve behavior + all console tests (18 tests)
python3 -m unittest tests.unit.test_alphadev_console -q

# Syntax/static checks
node --check console/app.js
python3 -m py_compile scripts/alphadev_console.py

# Real clean-HEAD local view model (evidence directory outside repo)
python3 scripts/alphadev_console.py collect-local --repo-root . \
  --output "$TMP/v6-a10-console-live-evidence-20261224/local-view-model.json"

# Serve real model loopback with allowlisted source drill-down
python3 scripts/alphadev_console.py serve \
  --view-model "$TMP/v6-a10-console-live-evidence-20261224/local-view-model.json" \
  --host 127.0.0.1 --port 8781 --repo-root .
```

Test coverage added: local collector determinism/schema/provenance/source links; missing/empty/invalid/stale/wrong-SHA coverage and receipt handling; weighted coverage aggregation (66.67%/50%/changed-line 66.67%, never averaged); qualification/X-Plan/replay/evidence artifacts; project/runtime/roles/evidence rows; repository write guardrails and bad usage; real-repository validator integration (modules/architecture/SOLID/canon/SQL/runtime); server `--repo-root` allowlist/traversal/no-fallback; static frontend contracts and `node --check`.

## Local facts / limitations (honest)

- Local collector results are local read-only component/evidence facts at the recorded snapshot; they are not CI/Stage/production, live API, platform release or independent qualification PASS.
- Exact clean HEAD facts are in the evidence view model/notes (the committed report cannot embed its own commit SHA without changing it): repository at clean HEAD, validators run read-only at HEAD; dirty worktree runs add a provenance warning and turn SOLID ratchet PARTIAL/FAIL-closed.
- No live X-Plan/ITSPlan, GitLab, GitHub, Railway, Temporal, Agent Factory, Harness², PostgreSQL or provider billing APIs were queried (no network/secrets). Live runtime is `BLOCKED` from local evidence; live probes and runtime DB drift remain `NOT_RUN/UNKNOWN`.
- Coverage receipt and governance qualification receipt are real prior artifacts bound to older SHAs (`9a7872d…`, `e3a2751…`) and are therefore STALE/wrong-SHA for current HEAD; original FAIL/NOT_QUALIFIED findings and percentages remain visible as historical evidence, not current PASS credit. Full-project coverage is `NOT_RUN`.
- Analytics snapshot is a real point-in-time local collection (OpenCode/Codex/X-Plan/benchmark evidence) without a single declared candidate SHA; it is not bound current-HEAD acceptance. Per-profile cost/usage and model comparisons remain UNKNOWN/NOT_RUN/INSUFFICIENT_EVIDENCE as reported by that snapshot.
- No approved root `alphadev.yaml` profile exists; architecture validator uses the profile recorded by the independent qualification harness (`tests/fixtures/architecture_governance/alphadev-profile.json`), with this limitation noted in the view model. No SOLID compliance percentage is computed.
- YAML canon validation is BLOCKED (40 records) because the system Python runtime lacks PyYAML; 37 JSON/SQL/ADR/standard records validate PASS. No silent PASS.
- Canon owners/consumers are UNKNOWN/UNRESOLVED and versions undeclared (`UNKNOWN`); contract revisions are content-hash observations at HEAD, not a semantic API diff (`NOT_RUN`).
- External evidence artifacts live outside the repository and are shown as provenance refs; repo-relative source links were verified against the repository by tests. `--output` is refused inside the repo root to keep collection read-only.

## Evidence and browser QA

Local evidence root: `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v6-a10-console-live-evidence-20261224/` (outside repo; real local view model, test outputs, schema validation, source-link check, `notes.md`, desktop/mobile screenshots, headless Chrome notes).

Browser QA: executed locally with Chrome headless (version 159) against the loopback server only, desktop (1440×1100) and mobile (390×844) viewports for Overview/Code/Agents/Models and the evidence drawer; no external network used. The connected browser tool surface was not available in this subagent; headless Chrome loopback screenshots/DOM checks are recorded and any unverified visual detail is stated in the evidence notes.
