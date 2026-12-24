# V6-A08 — Factory & Context Continuity Integration

- **Task:** AlphaDev V6-A08 (Factory & Context Continuity Integration)
- **Status:** `IMPLEMENTED_LOCAL_PASS` — local offline code/tests only; not CI, Stage, production or runtime acceptance
- **Branch / base:** `codex/v6-a08-factory-continuity-20261224` from `5e779c62327ca91f290ea2e43f6b77c1a6c14ee4`
- **Scope:** Factory `build_context`/`TaskWorkflow` binding receipt integration, harness model/schema parity, stable repository identity for continuity propagation, integrated real-Git scenarios, and local regression coverage
- **No external writes:** no live X-Plan/Temporal/Railway writes, no network, no secrets or env values; tests use temporary local Git repositories and a minimal unavailable-`temporalio` stub

## Factory integration

- `factory/src/agent_factory/activities.py::build_context` returns the existing `ContextResult` plus `binding_receipt` in enriched mode. Legacy TaskSpecs without optional AD-04/05 inputs still return the original minimal context (`AGENTS.md` + `wiki/graph/context_brief.md` + `context_files`) with `binding=None`, `binding_receipt=None`.
- `factory/src/agent_factory/models.py`:
  - `ContextResult.binding_receipt` (default `None`) is appended for old serialized activity payload compatibility.
  - `TaskResult.context_binding` (default `None`) carries the binding receipt for callers/read models without changing existing fields.
- `factory/src/agent_factory/workflows.py`: `TaskWorkflow` records `entries.context = {"sources": ctx.sources, "binding": receipt}` for enriched runs and sets `TaskResult.context_binding`. Pre-V6 history payloads without `binding_receipt` retain the exact legacy `{"sources": ...}` context entry.
- `factory/src/agent_factory/governance_context.py`:
  - `binding_receipt()` produces `alphadev.agent-context-binding-receipt/1`: deterministic `binding_id`/`binding_digest` (matching `tools.context_continuity.create_checkpoint`), identity (`agent_id`, `role_id`, `team_id`, `task_id`, `run_id`, `session_id`, `parent_session_id`), prompt stage/bundle, project standard/profile, task spec summary (owned paths, task brief, test command/profile input), acceptance/required tests, authorization, pinned canon/contract/OpenAPI/event/SQL/architecture/coverage refs, historical wiki status, freshness, verification and source count. Bodies/secrets are not copied.
  - Repository identity now prefers the stable task-specified `TaskSpec.repo` over the worker-local bare cache path, so bindings created by `build_context` match checkpoint/handoff/delta repo identity for deterministic propagation.
  - Rendered context includes all bounded canon/contract/SQL/architecture/coverage refs and authorization scope; earlier truncating slices were removed.
  - Source roles are recorded from specific contract/OpenAPI/event/SQL/architecture/coverage discovery before generic canon aliases.
- `factory/src/agent_factory/harness/models.py` and `factory/harness/FactoryCoordinatorAgent.schema.json` now mirror all optional `TaskSpec` fields (prompt stage, task brief, project profile, acceptance/required tests, canon refs, authorization, agent/role/team/run/session/parent-session IDs, checkpoint/handoff refs, candidate SHA) with the same defaults and coordinator wire schema.

## Continuity surfaces verified

- Stale contract/OpenAPI, canon/docs, project standard (`AGENTS.md`), SQL, architecture, coverage-policy and wiki deltas mark context `STALE`, require `RECONCILIATION_REQUIRED` for writes, and expose required dependency/compatibility checks.
- `propagate_delta` / `affected_bindings` record affected agent/task/run/session identities and per-entry invalidation/checks, including bindings created by `build_context` with stable repo identity.
- Compaction/session replacement preserves persistent identity and revisions through checkpoints/handoffs; the effective session changes explicitly.
- Pending acceptance gates cannot be passed by restart/compaction/override (`ACCEPTANCE_GATE_BYPASS_BLOCKED` / `ACCEPTANCE_GATE_PENDING`); acceptance requires explicit approver, evidence refs and exact SHA.
- Historical Alpha-Wiki context remains `HISTORICAL_NON_AUTHORITATIVE`, `STALE` and after current Git canon; wiki-only deltas do not propagate as affected agents.
- Actual `tools.prompt_library.py` registry verification/stage resolution is exercised against the seeded Git repository and matches binding pointers/registry metadata.

## Verification (local)

```bash
python3 -m unittest tests.unit.test_governance_context \
  tests.unit.test_context_continuity \
  tests.unit.test_factory_context_integration -v
# Ran 22 tests ... OK (7 existing governance context + 10 existing continuity + 5 new integration)
```

Previously NOT_RUN regressions run via the existing offline venv (no packages installed, no network):

```bash
/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v6-a05-coverage-ci-evidence-20261224/venv312/bin/python \
  -m pytest tests/unit/test_xplan_dry_run.py tests/unit/test_worktree_snapshot.py -q
# 10 tests passed (7 xplan dry-run + 3 worktree snapshot)
```

System Python lacks `pytest`, `click`, `pydantic` and `temporalio`; those dependencies were not installed. The existing offline venv supplied `pytest 9.2.0` and `click 8.5.1` for the two previously NOT_RUN regressions. Factory harness tests requiring `pydantic`/`temporal_agent_harness` remain NOT_RUN; harness model/coordinator schema parity is covered by stdlib AST/JSON assertions in the new test.

## Evidence

- `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v6-a08-factory-continuity-evidence-20261224/`
  - `environment.json` — environment/offline dependency checks
  - `system-unittest-output.txt` — 22-test unittest result
  - `legacy-pytest-regressions.txt` — previously NOT_RUN regression output
  - `real-repo-scenario.json` — sanitized seeded-current-repo binding/checkpoint/handoff/resume/delta/propagation/gate summary
  - `git-diff-stat.txt`, `changed-files.txt`, `commit-info.json`

## Files changed

- `factory/src/agent_factory/activities.py`
- `factory/src/agent_factory/governance_context.py`
- `factory/src/agent_factory/models.py`
- `factory/src/agent_factory/workflows.py`
- `factory/src/agent_factory/harness/models.py`
- `factory/harness/FactoryCoordinatorAgent.schema.json`
- `tests/unit/test_factory_context_integration.py`
- `docs/architecture/V6-A08-FACTORY-CONTINUITY.md`

## Remaining gaps / runtime NOT_RUN

- `tools/context_continuity.py` remains unmodified and already enforces resume/reconciliation/acceptance gates; no live Temporal worker, X-Plan API, Railway, PostgreSQL or Harness² runtime was started or written.
- Factory workflow still does not automatically detect upstream branch deltas during a running task or persist a propagation listener; propagation/reconciliation was exercised through the actual continuity library in controlled local scenarios.
- `factory/tests/test_harness_units.py` and Temporal workflow end-to-end tests remain NOT_RUN (missing `pydantic`/`temporal_agent_harness` and live Temporal server); the in-process workflow test covers real `TaskWorkflow._run` with minimal SDK stubbing.
- No remote repositories, CI pipelines, Stage/Production resources, secrets or evidence indexes were touched.
