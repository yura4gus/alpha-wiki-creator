# AD-04-AD-05-CONTEXT — Canon-Aware Context Assembly & Continuity Binding (V4)

- **Task:** AlphaDev V4 `AD-04` / `AD-05` (Agent Engineering + Knowledge continuity)
- **Status:** `IMPLEMENTED_LOCAL_PASS` — local offline code/tests only; not runtime, CI, Stage or Production acceptance
- **Base / branch:** `d15bc5b` on isolated branch `codex/v5-ad-04-05-context-20261224`
- **Scope:** versioned context-binding contract, deterministic Git-pinned context resolution, optional `TaskSpec` context inputs, read-only X-Plan acceptance propagation, checkpoint/handoff/delta/resume continuity, focused unit tests with temporary Git repositories
- **No external writes:** no live X-Plan calls/writes, no network, no secrets/env capture, no repository clones or remote pushes; tests use local temporary Git repos only

## Contract

- `contracts/agent-context-binding.schema.json` — `alphadev.agent-context-binding/1`:
  - persistent identity: `agent_id`, `role_id`, `team_id`, `task_id`, `run_id`, `session_id`, `parent_session_id` (plus identity status/source)
  - exact `repo`, `base_sha`, nullable `candidate_sha`
  - `project_profile`, `prompt_stage`, `prompt_bundle`, `project_standard`
  - `canon_refs` with `id`/`path`/`sha256`/`version`/`source_ref` (`path@SHA#sha256`), no bodies
  - `contract_revisions` (`openapi`, `events` + revision digest), `sql_schema_revision`, `architecture_profile_revision`, `coverage_policy_revision`
  - `required_tests`, `acceptance_criteria`, `authorization`, `checkpoint_handoff_ref`
  - `unresolved_governance_violations`, `alpha_wiki_context`, `repo_state`, `freshness`, `verification`, `sources`
- Missing canon/category references are explicit `UNKNOWN` with `NOT_RUN` verification details; no revision/hash/path is fabricated.
- Historical Alpha-Wiki entries are always `authority=HISTORICAL_NON_AUTHORITATIVE`, `freshness=STALE`, `authoritative=false`; `freshness.policy=current_git_canon_authoritative`.
- Source metadata carries paths, Git SHA, SHA-256 and provenance only; file bodies are never serialized into bindings.

## Context assembly

`factory/src/agent_factory/governance_context.py` (stdlib only, no Temporal import):

- Reads repository objects at an exact pinned SHA with local `git ls-tree`/`git cat-file`/`git show` only; optional `repo_path`/`plugin_root`; no network.
- Prompt stage bundle: optionally uses `tools.prompt_library` when importable (dynamic import, no static Factory→tools edge), otherwise the registry fallback at `references/prompts/registry.json` at the pinned SHA. Verifies registry/source hashes (including Python constants by selector) and emits pointers/slots/gaps metadata; missing/invalid registry is `UNKNOWN`/`INVALID` with `NOT_RUN`/`FAIL`, not fabricated.
- Project standard: `AGENTS.md` + optional `alphadev.yaml`/profile metadata (sanitized attributes).
- Discovery at pinned SHA: Git canonical docs, `contracts/**` refs, OpenAPI/event contracts, SQL schema/migrations/functions, architecture policy/baseline/profile JSON, coverage policy/config; computes per-category revision digests and records baseline governance violations.
- Task spec: identity, owned paths, test command/required tests, brief, acceptance criteria, authorization, project profile, checkpoint/handoff refs, canonical doc refs.
- Renders the six assembly slots + governance refs in order: Base prompt → Project Standard → Task Specification → Acceptance criteria → Alpha-Wiki context (historical/stale) → Repo state → Governance refs & revisions → Sources.
- Sanitizes credential-shaped content (`sk-*`, `ghp_*`, `xox*`, `KEY=value`, private keys, bearer/basic tokens, URL credentials), strips control bytes and bounds all excerpts/rendered output; never reads environment values.
- Returns `{binding, rendered, sources}`; `validate_binding()` checks shape, hashes/source refs, freshness/wiki semantics, exact `binding_id` and absence of secret-shaped content.

`factory/src/agent_factory/activities.py::build_context` enhancement:

- Legacy TaskSpecs with no new context fields keep the original minimal pinned body/sources (`AGENTS.md` + `wiki/graph/context_brief.md` + `context_files`).
- Populated optional fields trigger the canon-aware resolver: writes `<work_root>/<task_id>/context.md`, returns sources with Git path/hashes and `ContextResult.binding`.
- No `workflows.py` changes; existing receipt flow remains compatible (`ctx.sources` still recorded).

`factory/src/agent_factory/models.py` optional fields (defaults preserve constructors): `prompt_stage`, `task_brief`, `project_profile`, `acceptance_criteria`, `required_tests`, `canon_refs`, `authorization`, `agent_id`, `role_id`, `team_id`, `run_id`, `session_id`, `parent_session_id`, `checkpoint_ref`, `handoff_ref`, `candidate_sha`; `ContextResult.binding` optional.

`factory/src/agent_factory/xplan.py`: optional `issue.acceptance_criteria` (or camelCase) validation/preservation into `requirements` and TaskSpec `acceptance_criteria` when present; snapshot/dry-run/read-only behavior unchanged, no new X-Plan writes.

## Continuity model

`tools/context_continuity.py` (stdlib only, no Factory imports, no writes):

- `validate_binding` — structural + pinned-Git source verification receipt (`alphadev.context-validation-receipt/1`); verifies exact base SHA and source blob hashes, wiki non-authoritative state, canonical freshness and no secrets.
- `create_checkpoint` / `validate_checkpoint` — deterministic `alphadev.context-checkpoint/1` with `cp-<16hex>` ID, sealed SHA-256 digest, exact `base_sha`/`candidate_sha`, frozen revision snapshot, acceptance gate and unresolved violations.
- `create_handoff` / `validate_handoff` — deterministic `alphadev.context-handoff/1` preserving checkpoint revisions and acceptance gate; validator rejects digested tampering or gate alteration.
- `detect_delta` — classifies changes between exact commits: OpenAPI, event contracts, YAML canons, SQL/migrations/functions, domain invariants, architecture rules, `AGENTS.md`, coverage policy, contracts, prompt registry, acceptance tests, wiki context, canon docs; returns invalidated components, required checks and scope.
- `resume` — compares checkpoint/handoff revisions with current repo delta and/or supplied binding:
  - matching revision after compaction/restart → `PASS`/`RESUME`, effective revisions/contract revision preserved;
  - changed API/SQL/architecture/coverage/prompt/acceptance/canon → `context_status=STALE`, invalidated components/required checks (`consumer_compatibility_check`, `sql_dependency_check`, `architecture_dependency_check`, etc.);
  - writes/integration/acceptance intents without reconciliation → `BLOCKED`/`RECONCILIATION_REQUIRED`; read/continue → `RECONCILE_REQUIRED`;
  - `reconcile(source, new_binding, repo, head_sha)` produces a sealed `RECONCILED` receipt; resume with matching binding + receipt transitions to `PASS` and adopts the new exact contract revision;
  - pending acceptance gates cannot be upgraded by compaction/session restart/`acceptance_override`; attempts are `BLOCKED` with `ACCEPTANCE_GATE_BYPASS_BLOCKED`; acceptance must be recorded explicitly with `record_acceptance(..., accepted_by, evidence_refs, git_sha)` matching candidate/base SHA.
- `affected_bindings` / `propagate_delta` — deterministic propagation receipt listing affected agent/task/run/session identities with reasons/checks (global canon changes reach all same-repo agents, including architecture policy changes).
- Optional stdlib CLI: `checkpoint`, `handoff`, `validate`, `delta`, `reconcile`, `resume`, `propagate`.

## Verification

```bash
python3 -m unittest tests.unit.test_governance_context -q   # 7 tests OK
python3 -m unittest tests.unit.test_context_continuity -q    # 10 tests OK
```

- All 17 new tests use only `unittest`/stdlib, temporary Git repositories, exact SHAs, deterministic receipts and a minimal `temporalio` stub for the `build_context` activity test (system Python has no `temporalio`; pure resolver has no Temporal dependency).
- Existing root tests `tests/unit/test_xplan_dry_run.py` and `tests/unit/test_worktree_snapshot.py` are **NOT_RUN/skipped** in this environment because system Python lacks `pytest` and `click` (no packages installed; no network). Their source files are unchanged.
- Existing factory test suite is **NOT_RUN** (missing `temporalio`/`pytest`, plus `temporal_agent_harness` extra).
- `tools.module_architecture check` reports only the expected new `UNMAPPED_MODULE` for `tools.context_continuity` until the orchestrator maps it to `context_continuity` in `architecture/module-boundaries.json`; no new Factory import edge from `governance_context.py` (stdlib/dynamic only).
- Sanitized evidence: `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v5-ad-04-05-context-evidence-20261224/` (sample binding, delta/resume/reconciliation receipts, test outputs). No live X-Plan, network or secrets used.

## Gaps / follow-up integration points

- Orchestrator/AD-01 must map `tools.context_continuity` in `architecture/module-boundaries.json` and refresh module architecture receipts/baseline under review; module policy was not edited here due exclusive file ownership.
- `factory/src/agent_factory/harness/models.py` and `factory/harness/FactoryCoordinatorAgent.schema.json` must mirror the new optional `TaskSpec` fields in a follow-up owner change (outside this task's file ownership); without it, the existing offline harness schema-sync test would need that mirror update.
- `workflows.py` currently records `ctx.sources` only; optional future integration can persist `ctx.binding`/binding digest in receipts/analytics once the orchestrator updates receipt schema/read models (no contract break introduced here).
- Project Standard remains candidate `AGENTS.md` + optional `alphadev.yaml`; AD-02 has not approved `alphadev.yaml` as a global standard, so resolver supports it only when present and records explicit missing refs otherwise.
- Live prompt/plugin resolution across separate task repo and plugin repo uses local `plugin_root` Git HEAD only when the task repo lacks the registry; live remote X-Plan issue snapshot export/submit binding remains read-only/offline (no API calls).
- Runtime (Temporal worker/Railway/X-Plan/Harness²/PostgreSQL) and longitudinal quality/recovery acceptance remain `NOT_RUN`; this task proves local deterministic context/continuity behavior only.
