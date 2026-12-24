# V6-A02 — Architecture Debt Elimination Report

- **Task:** V6-A02 Architecture Debt Elimination (AlphaDev V6)
- **Worktree branch:** `codex/v6-a02-arch-debt-20261224`
- **Base HEAD:** `5e779c62327ca91f290ea2e43f6b77c1a6c14ee4`
- **Scope:** eliminate AlphaDev's own architecture debt without weakening validators or hiding dependencies; external systems/network/credentials/live DB/X-Plan were read-only and untouched.
- **Status:** **LOCAL_ARCHITECTURE_DEBT_ELIMINATED** with executable evidence; this is not a SOLID score, platform qualification, runtime readiness or production acceptance.

## 1. Reconciled architecture finding ledger

Three independent sources were reconciled before changing code:

| Source | Before | Exact findings |
|---|---:|---|
| `tools.module_architecture` baseline (`architecture/dependency-baseline.json`) | **6** | `cycle:context\|alpha_wiki_knowledge,engineering_governance`; `cycle:module\|tools.document_maintenance,tools.document_worker`; `edge\|tools._agentops->tools.wiki_engine\|FORBIDDEN_CROSS_CONTEXT`; `edge\|tools.document_maintenance->tools._models\|FORBIDDEN_CROSS_CONTEXT`; `edge\|tools.document_maintenance->tools.lint\|FORBIDDEN_CROSS_CONTEXT`; `edge\|tools.document_maintenance->tools.wiki_engine\|FORBIDDEN_CROSS_CONTEXT` |
| `tools.architecture_governance validate` real profile (`tests/fixtures/architecture_governance/alphadev-profile.json`) | **5** | 2 `CIRCULAR_DEPENDENCY`: `factory/src/agent_factory/harness/__init__.py ↔ coordinator.py`, `tools/document_maintenance.py ↔ tools/document_worker.py`; 3 `FORBIDDEN_DEPENDENCY`: `tools/release_smoke.py:13/14/15 → scripts.bootstrap/scripts.install_codex/scripts.interview` (application → composition) |
| Hidden runtime coupling scan | **1** | `agent_factory.xplan._planner` loaded `tools/xplan_dry_run.py` by file path via `importlib.util.spec_from_file_location`; invisible to the static graph |

**Deduplication:** 12 raw findings across the three sources reduce to **11 unique finding instances** after deduplicating the `document_maintenance ↔ document_worker` cycle (reported by both module and architecture validators). By root cause: 2 circular dependencies, 4 governance→wiki forbidden edges (which also caused the 1 context cycle), 3 release-smoke application→composition imports (one factual classification issue), and 1 hidden dynamic planner loader.

**After:**

| Check | Before | After |
|---|---:|---:|
| Module/context policy violations | 6 | **0** |
| Module import cycles | 1 | **0** |
| Bounded-context cycles | 1 | **0** |
| `architecture_governance` real-profile violations | 5 | **0** (clean worktree; `PASS`) |
| Hidden dynamic xplan loader | 1 | **0** |
| `dependency-baseline.json` entries | 6 | **0** |
| Embedded SOLID adoption baseline violations | 5 | **0** |

Module inventory moved from 97 modules / 169 edges to 102 modules / 176 edges because shared primitives/ports were explicitly extracted and mapped; every module maps to exactly one bounded context and all internal imports resolve.

## 2. Real fixes implemented

### 2.1 Cycle 1 — `document_maintenance` ↔ `document_worker`

- Extracted shared path/git/policy/journal/atomic-write primitives into `tools/document_governance_core.py` (engineering_governance).
- `tools/document_worker.py` and `tools/document_maintenance.py` now both depend downward on the core module; `document_worker` keeps one-way lazy imports for higher-level maintenance operations; `document_maintenance` no longer imports `document_worker`.
- Existing public APIs (`load_policy`, `check_document_governance`, `record_change`, `plan_maintenance`, `apply_maintenance`, `hierarchy_findings`, `_safe`, `_atomic_text`, CLI commands) are preserved by re-exports and unchanged behavior; existing tests remain unchanged.

### 2.2 Cycle 2 — `agent_factory.harness.__init__` ↔ `coordinator.py`

- `coordinator.py` imports the required tool functions from `.tools` directly instead of `from . import tools`, which had resolved to the harness package initializer and created a package↔coordinator cycle.
- Public harness exports (`FactoryCoordinatorAgent`, tool surface, models) are unchanged.

### 2.3 Governance → Alpha-Wiki forbidden edges

- Extracted shared markdown/document models, parsing, graph builders and context-brief builders into `tools/document_primitives.py` (engineering_governance).
- Extracted pure structural lint checks, AgentOps state checks and config loading into `tools/document_validation.py` (engineering_governance).
- `tools/_agentops.py` now imports `parse_page` from governance primitives; `tools/document_maintenance.py` uses governance validation and primitives; `tools/wiki_engine.py` and `tools/lint.py` remain public Alpha-Wiki surfaces as re-exporting facades (allowed direction: `alpha_wiki_knowledge → engineering_governance`).
- The document-graph refresh uses an explicit governance refresh port in `tools/document_primitives.py`; `wiki_engine` registers itself as provider at import (allowed `wiki → governance` direction) while governance uses the shared implementation when no provider is registered. This preserves existing behavior and runtime override/monkeypatch compatibility without any governance → wiki static import.
- Result: no governance → alpha_wiki_knowledge edges, no context cycle, no module cycle.

### 2.4 `release_smoke` application → composition findings

- `tools/release_smoke.py` is a composition root that composes Alpha-Wiki tools and operational scripts; the module architecture policy already classified it as `platform_composition` (layer 3).
- The architecture profile fixture (`tests/fixtures/architecture_governance/alphadev-profile.json`) and the embedded library profile in `architecture/solid-policy.json` were corrected to map `tools/release_smoke.py` to **composition** and all other `tools/*.py` modules explicitly to **application**. No validator rule was weakened or bypassed, and no exception was added.
- Embedded SOLID adoption baseline was cleared and its policy digest refreshed to the corrected profile.

### 2.5 Hidden dynamic X-Plan planner loader

- Added explicit application port `factory/src/agent_factory/xplan_port.py` (`TransitionPlanner` Protocol with `plan_transition(binding, observed, event)`).
- `tools/xplan_planner.py` now owns the pure, stdlib-only planner logic and provides `XPlanDryRunPlanner` adapter plus an explicit command-line adapter contract (`python -m tools.xplan_planner <input>`). `tools/xplan_dry_run.py` re-exports `plan_transition`/adapter and preserves the existing click CLI.
- `factory/src/agent_factory/xplan.py`:
  - removed `importlib.util` / `spec_from_file_location` file-path loading;
  - `propose_transition(binding, event, plugin_root=".", planner=None)` accepts an injected `TransitionPlanner` (or callable) and validates dry-run mode;
  - default behavior for existing callers/CLI uses an explicit command adapter (`_CliTransitionPlanner`) invoking the documented `tools.xplan_planner` command in `plugin_root`, preserving existing X-Plan dry-run receipts and `--plugin-root` CLI compatibility.
- Added `tests/unit/test_v6_a02_architecture_debt.py` covering zero-debt graph, legacy cycle/forbidden edge absence, profile classification, no dynamic loader, planner port injection and planner compatibility/default adapter parity.

### 2.6 Baselines, policies, harnesses and tests

- Mapped new modules (`tools.document_governance_core`, `tools.document_primitives`, `tools.document_validation`, `tools.xplan_planner`; `agent_factory.xplan_port` via existing `agent_factory.*`) in `architecture/module-boundaries.json`.
- Re-generated `architecture/dependency-baseline.json` with **0 violations**, digest updated, module/context cycles 0.
- Updated architecture qualification harnesses/tests (`tools/architecture_qualification.py`, `tools/governance_qualification.py`, `tests/unit/test_architecture_qualification.py`, `tests/unit/test_governance_qualification.py`, `tests/unit/test_module_architecture.py`, `tests/unit/test_architecture_governance.py`, `tests/unit/test_solid_governance.py`) to enforce and report the zero-debt baseline dynamically; debt/dynamic-loader blockers now appear only when measured checks actually fail, and new checks fail closed on any violation/cycle/dynamic loader recurrence.
- No existing test at base `dbbcb71` was modified; `tests/unit/test_document_worker.py` remains byte-identical, preserving the qualification preservation check.

## 3. Validation commands and results

Run from the isolated worktree after the final commit (clean tree; sanitized evidence under `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v6-a02-arch-debt-evidence-20261224/`):

| Command | Result |
|---|---|
| `python3 -m tools.architecture_governance validate --repo . --profile tests/fixtures/architecture_governance/alphadev-profile.json --format text` | **PASS** on clean tree: files=102, edges=211, violations=0, suppressed=0 (a dirty worktree reports only non-waivable `SOURCE_WORKTREE_DIRTY` provenance as `PARTIAL`, never an architecture violation) |
| `python3 -m tools.module_architecture inventory --root . --policy architecture/module-boundaries.json --json` | **INVENTORY**: 102 modules, 176 edges, 0 violations, 0 module cycles, 0 context cycles, 0 unresolved imports |
| `python3 -m tools.module_architecture check --root . --policy architecture/module-boundaries.json --baseline architecture/dependency-baseline.json --json` | **PASS**: baseline=0, current=0, new=0, resolved=0, digest match |
| `/opt/homebrew/bin/python3.11 -m tools.solid_governance check --root . --profile library --observed-at 2026-12-24T00:00:00Z` | **PASS**: 0 findings, baseline=0, ratchet ok, `solid_compliance_percentage=null` |
| `/opt/homebrew/bin/python3.11 -m pytest -q tests/unit/test_module_architecture.py tests/unit/test_architecture_governance.py tests/unit/test_architecture_qualification.py tests/unit/test_v6_a02_architecture_debt.py tests/unit/test_solid_governance.py` | **PASS**: 78 tests (17 + 18 + 16 + 6 + 21; results in evidence `pytest-architecture.txt`) |
| `/opt/homebrew/bin/python3.11 -m pytest -q` over document/AgentOps/ingest/add_entity_type/wiki_engine/lint/graph/status/xplan tests | **PASS**: 144 tests (results in evidence `pytest-document-xplan.txt`) |
| `/opt/homebrew/bin/python3.11 -m pytest -q tests/unit/test_governance_qualification.py` | **PASS**: 10 tests (results in evidence `pytest-governance-qualification.txt`) |
| `PYTHONPATH=/opt/homebrew/lib/python3.11/site-packages /opt/homebrew/bin/python3.12 -m pytest -q tests/unit/test_release_smoke.py` | **PASS**: 1 test (results in evidence `pytest-release-smoke.txt`) |
| Manual factory X-Plan adapter tests with available Python 3.11 (no temporalio) | 6/7 planner/binding tests PASS (plus `test_xplan_is_read_only` contract PASS); `test_task_spec_requires_approval_and_carries_binding` **NOT_RUN** because `agent_factory.client` imports unavailable `temporalio`; factory pytest collection also **NOT_RUN** for the same reason |

Environment notes:
- System `/opt/homebrew/bin/python3` is 3.15.2 without pytest/PyYAML/click; `/usr/bin/python3` is 3.9.6 (below project minimum); `/opt/homebrew/bin/python3.11` has pytest/PyYAML/click but fails Alpha-Wiki doctor's `>=3.12` minimum check; `/opt/homebrew/bin/python3.12` lacks site packages.
- No packages were installed and no network was used. Python 3.12 was exercised for stdlib/unittest architecture and X-Plan tests; the release-smoke test required Python `>=3.12` plus PyYAML/click/jinja2, so it was attempted with `/opt/homebrew/bin/python3.12` plus the already-installed Python 3.11 pure-Python site-packages path without installing anything; any residual limitation is recorded in the evidence summary.

## 4. Remaining gaps / notes

- `tools/governance_qualification.py` and `tools/architecture_qualification.py` still correctly report `NOT_QUALIFIED` overall because runtime (EX-02), live projects/X-Plan, real full coverage, release candidate/BOM, SOLID qualitative review, context runtime and independent acceptance remain out of scope/blocked. Zero architecture debt is not platform qualification.
- `architecture/solid-policy.json` top-level `status` remains the historical proposed-target label (its embedded profile and adoption baseline were corrected); no compliance percentage is claimed.
- The explicit CLI adapter in Agent Factory remains an external command contract (not Python import/file loading) for standalone Factory CLI/integration compatibility; injected `TransitionPlanner` is the preferred self-contained path for extracted deployments. Future runtime/tool access must keep the port contract explicit and tested.
- Factory live harness/temporal tests and full repository coverage remain NOT_RUN in this environment; no claims are inferred from passing unit tests.
