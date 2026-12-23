# AD-01-MODULAR — Bounded Contexts & Repository Decomposition (V5)

- **Task:** AD-01-MODULAR V5 (extends the V4 architecture wave; bounded contexts and repository decomposition).
- **Branch:** `codex/v5-ad-01-modular-20261223`; **base commit:** `dbbcb71822effe3149379c2e00f9b9238343a04a`.
- **Scope:** static inventory of `tools/`, `scripts/`, `factory/src/` plus repository inventory of `factory/tests/`, `tests/`, `contracts/`, `skills/`, `commands/`, `assets/`, `references/`, `wiki/`, `docs/`, `.github/workflows/`, `architecture/`, and root packaging; external/connected repositories inspected only via existing docs.
- **Status:** **LOCAL IMPLEMENTATION PASS** for the dependency policy, AST tooling, baseline, fixtures, tests and this report. **All repository extractions are `proposed_not_created`**; no physical repository split, push, external write, network call or credential access was performed.
- **Authority:** `docs/roadmap-execution.md` §34.12–34.13; `AGENTS.md` AlphaDev V1 contract. This document is a proposed architecture decision and measured baseline, **not** an architecture compliance PASS, a SOLID score or a runtime qualification result.

## 1. Method and measured artifacts

The executable source of truth is stdlib-only `tools/module_architecture.py`, driven by `architecture/module-boundaries.json` and `architecture/dependency-baseline.json`, with the machine contract `contracts/module-architecture.schema.json`. It parses Python AST imports (including imports nested inside functions/classes), resolves relative and absolute internal imports, records internal edges and lazy edges, lists entry points, aggregates third-party/stdlib dependencies, computes strongly connected components (Tarjan) for module and bounded-context cycles, evaluates layer/allowlist/explicit-prefix rules, and ratchets against the measured baseline.

No network, secrets, credential reads, external writes or repository creation occurred. `scripts/operator_dashboard.py` remains a provisional read-only analytics prototype; it is not a control plane or console.

## 2. Current repository inventory

### 2.1 Python source graph (measured)

Measured after adding `tools/module_architecture.py` on base `dbbcb71` (the 81 pre-existing modules under the scope roots plus this task's tool):

| Metric | Measured value |
|---|---:|
| Scope roots | `tools`, `scripts`, `factory/src` |
| Python files / modules | **82** |
| Packages (`__init__.py` modules) | **5** (`tools`, `scripts`, `agent_factory`, `agent_factory.batch`, `agent_factory.harness`) |
| Modules with entry point (`__main__` guard / `__main__.py`) | **44** |
| Unique directed internal module edges | **164** |
| Internal import occurrences (alias/location entries) | **395** |
| Edges containing at least one lazy (function/class-local) import | **23** of 164 |
| Third-party dependencies | **7** (`click`, `yaml`, `temporalio`, `temporal_agent_harness`, `harness2`, `jinja2`, `pydantic`) |
| Third-party import occurrences | **83** |
| Stdlib dependencies | **36** distinct top-level names |
| Unresolved internal imports | **0** |
| Module import cycles | **1** (`tools.document_maintenance` ↔ `tools.document_worker`) |
| Bounded-context dependency cycles | **1** (`alpha_wiki_knowledge` ↔ `engineering_governance`) |
| Policy violations / baseline debt | **6** (4 forbidden cross-context edges + 1 module cycle + 1 context cycle) |
| Total Python lines in scope | **28,583** |

Third-party dependencies by occurrence/importer count:

| Dependency | Occurrences | Importing modules | Notes |
|---|---:|---:|---|
| `click` | 27 | 27 | CLI decorators in Alpha-Wiki/governance/quality tools |
| `yaml` | 10 | 10 | wiki/config/document governance |
| `temporalio` | 33 | 15 | Agent Factory runtime/batch/harness |
| `temporal_agent_harness` | 6 | 3 | Optional Factory harness extra |
| `harness2` | 5 | 1 | Optional offline verification adapter |
| `jinja2` | 1 | 1 | `scripts.bootstrap` template rendering |
| `pydantic` | 1 | 1 | Factory harness wire models |

Bounded-context distribution of the 82 modules:

| Context | Modules | Entry points | Lines | Presence | Notes |
|---|---:|---:|---:|---|---|
| `platform_composition` | 7 | 2 | 987 | partial | `tools`/`scripts` package markers, `bootstrap`, `bootstrap_cli`, `interview`, `release_smoke`, unused `tools._env` |
| `shared_contracts` | 0 | 0 | 0 | partial | 3 JSON schemas in `contracts/`; no Python SDK/runtime |
| `core_services` | 0 | 0 | 0 | absent | no core service/package exists |
| `engineering_governance` | 9 | 7 | 4,620 | present | Document Worker/maintenance, prompt library, X-Plan planner, AgentOps tools, module architecture |
| `agent_factory` | 37 | 9 | 6,798 | present | self-contained `agent_factory` package including batch/harness/adapters |
| `context_continuity` | 1 | 1 | 135 | partial | `tools.worktree_snapshot` only; context assembly not wired |
| `alpha_wiki_knowledge` | 20 | 17 | 5,066 | present | existing Alpha-Wiki engine/lint/ingest/status/review/render/security/project audit |
| `quality_intelligence` | 3 | 3 | 546 | partial | release check/audit and offline Harness² replay script; zero quality receipts |
| `analytics` | 2 | 2 | 9,737 | partial | large provisional CLI prototype (4,226L) and snapshot collector (5,511L) |
| `console` | 0 | 0 | 0 | absent | deferred P2; no console UI/service |
| `integrations` | 3 | 3 | 694 | partial | OpenFlowKit pilot and Codex/OpenCode installers; factory adapters co-located |

Coupling hubs (most imported modules): `tools.wiki_engine` (15 importers), `tools._models` (13), `agent_factory.batch.models` (10), `agent_factory.connection`/`models` (7 each), `agent_factory.config`/`receipts`, `tools._agentops`, `tools.document_maintenance` (6 each).

### 2.2 Packaging, tests, assets and CI (repository inventory)

| Path group | Files | Python files | Notes |
|---|---:|---:|---|
| `tools/` | 34 | 34 | 33 pre-existing + `tools/module_architecture.py` |
| `scripts/` | 12 | 11 | 2 large analytics scripts; 11 Python modules + `openflowkit_smoke.sh` |
| `factory/src/` | 37 | 37 | all mapped to `agent_factory` |
| `factory/tests/` | 26 | 26 | pytest suite under `factory/pyproject.toml` (`pythonpath = ["src"]`) |
| `factory/` packaging/deploy/harness | 11 | 0 | `pyproject.toml`, Dockerfile, deploy, docker, harness configs |
| `tests/` | 107 | 92 | includes 62 files under `tests/unit/` and `tests/fixtures/module_architecture/**` |
| `contracts/` | 3 | 0 | engineering-quality, alphadev-analytics, module-architecture schemas |
| `skills/` + `commands/` | 32 | 0 | Alpha-Wiki plugin user surface |
| `assets/` + `references/` | 80 | 2 | templates, frontmatter, hooks, presets/overlays, prompt registry; runtime hook scripts |
| `wiki/` | 76 | 0 | maintained markdown memory/generated graph views |
| `docs/` | 60 | 0 | includes this report; operational docs/roadmap/prior audits |
| `.github/workflows/` | 2 | 0 | `plugin-ci.yml`, `pages.yml` |
| `architecture/` | 2 | 0 | `module-boundaries.json`, `dependency-baseline.json` |
| root config/launcher (`pyproject.toml`, `AGENTS.md`, `.alpha-wiki/config.yaml`, `.alpha-wiki/run.py`) | 4 | 1 | launcher is `python3 .alpha-wiki/run.py` |

Path-group counts are measured snapshots in `architecture/dependency-baseline.json` (`inventory_snapshot.path_groups`); docs/report text itself is counted in the baseline snapshot but not used for ratchet identity.

- **Root packaging:** `pyproject.toml` declares `alpha-wiki 0.8.2`, `requires-python >=3.12`, dependencies `jinja2>=3.1`, `pyyaml>=6.0`, `click>=8.1`, hatchling wheel packages `["tools", "scripts"]`, pytest `testpaths = ["tests"]`.
- **Factory packaging:** `factory/pyproject.toml` declares `agent-factory 0.1.0`, `requires-python >=3.12`, dependency `temporalio>=1.9`, optional `harness = ["temporal-agent-harness[ui]==0.11.0"]`, hatchling wheel package `src/agent_factory`, pytest `pythonpath = ["src"]`.
- **Tests:** existing root suite runs via pytest (CI `uv sync --dev`; coverage source `tools`, `scripts`); factory suite runs in CI under `factory/` with `--extra harness` and Temporal CLI installed. This task adds stdlib `unittest` coverage `tests/unit/test_module_architecture.py` and fixtures under `tests/fixtures/module_architecture/`.
- **CI:** `.github/workflows/plugin-ci.yml` runs Python 3.12 root pytest+cov, `tools.document_worker check`, OpenFlowKit smoke (Node 22), and factory pytest with harness extra. `pages.yml` handles docs pages. CI was not run here (no network).
- **Public interfaces:** Alpha-Wiki CLI modules `python -m tools.{doctor,lint,ingest_pipeline,status,review,rollup,wiki_search,render_*,project_audit,claims_check,contracts_check,contradiction_detector,security}` and skill/command surface; governance `document_worker {plan,apply,check,record}`, prompt library CLI/JSON (`alphadev.prompt-registry/1`), `tools.xplan_dry_run.plan_transition`, AgentOps backlog/handoff/orchestrate CLIs, `tools.module_architecture {inventory,check,baseline}`; Agent Factory wheel APIs (`TaskSpec`, `Decision`, `Config`, `connect`, `client`, `batch`, `harness`) and schemas `agent-factory.receipt/1`, `agent-factory.opencode-telemetry/1`, `agent-factory.remote-acceptance-bundle/1`; analytics CLI/snapshot `alphadev-analytics.snapshot/v1` and `alpha-wiki.operator-dashboard/1`; shared schemas in `contracts/`.

### 2.3 Runtime services and active Git repositories

| Item | Observed/current status | Notes |
|---|---|---|
| Local CLI/library tools | present | No long-running local core or console service exists; entry points listed in receipt (`entrypoints`, 44). |
| Temporal Cloud / Factory worker runtime | external; documented blocked in prior audit | `temporalio` imported by 15 factory modules; prior M0 audit: queues 0 pollers, expired JWT/EX-02. Not re-probed here. |
| Railway deployment | external | `factory/Dockerfile`, `factory/deploy`, `factory/RAILWAY.md`; no deploy/write performed. |
| Harness² | external optional package | `scripts/harness2_alpha_wiki.py`; prior audit: not installed in system Python, live auth blocked. No quality receipts exist. |
| X-Plan / ITSPlan | external primary control plane | read-only snapshot planner `tools/xplan_dry_run.py`; factory `xplan.py` is read-only; prior audit: API auth blocker EX-01, no writes. |
| OpenFlowKit / SCIP / SpannerCG | optional external tools | `scripts/openflowkit_pilot.py` pinned `openflowkit@0.3.0`; prior audit notes uncommitted A2 work in other worktrees; untouched here. |
| PostgreSQL | external existing read model | no engineering analytics schema or new DB in this repo; reuse existing read models only. |
| `alphadev-core` service | absent | no implementation; deliberately kept uncreated. |
| `alphadev-console` service/UI | absent/deferred P2 | X-Plan is the control plane; operator dashboard CLI is provisional analytics prototype, not console. |
| Active local repository | this worktree | `alpha-wiki-creator` at base `dbbcb71` + this task's uncommitted change set; branch `codex/v5-ad-01-modular-20261223`. |
| Connected external projects | read-only context | `docs/operations/ACTIVE_PROJECTS.md` names `yura4gus/alpha-wiki-creator`, `x2b-group/x2b-project`, `4prime-app`, `4prime-design-system`, `4prime-site`; not modified or live-verified here. |

## 3. Bounded contexts and responsibility matrix

| Context ID | Target repo | Layer | Presence | Responsibility / current implementation |
|---|---|---:|---|---|
| `platform_composition` | `alphadev-platform` | 3 | partial | bootstrap/interview, fresh-project release smoke, root packaging/workflows; no unified AlphaDev CLI/standard (`alphadev.yaml` unapproved). |
| `shared_contracts` | `alphadev-contracts` | 0 | partial | versioned JSON schemas (`engineering-quality`, `alphadev-analytics`, `module-architecture`); no Python SDK/runtime. |
| `core_services` | `alphadev-core` | 1 | absent | proposed shared identity/SHA/evidence/lineage primitives; no package/service exists; do not create empty repo. |
| `engineering_governance` | `alphadev-governance` | 2 | present | Document Worker/maintenance, prompt library/registry, X-Plan dry-run planner, AgentOps markdown tools, architecture ratchet tooling. |
| `agent_factory` | `alphadev-agent-factory` | 2 | present | Temporal task/batch runtime, workers, receipts, review/acceptance, telemetry parser, harness coordinator; integration adapters co-located. |
| `context_continuity` | `alphadev-context` | 2 | partial | only `tools.worktree_snapshot`; automatic task context assembly/session continuity not wired. |
| `alpha_wiki_knowledge` | `alpha-wiki-creator` | 2 | present | existing Alpha-Wiki memory engine, schema/config, lint/ingest/status/review/rollup/render/search, plugin skills/commands/assets/wiki. |
| `quality_intelligence` | `alphadev-quality` | 2 | partial | release check/audit and offline Harness² replay adapter; quality schema exists, zero receipts, no live Harness². |
| `analytics` | `alphadev-analytics` | 2 | partial | stdlib-only normalized snapshot collector and provisional operator dashboard CLI prototype; no analytics UI/service/DB. |
| `console` | `alphadev-console` | 3 | absent | deferred P2; no UI/service; must not duplicate X-Plan control plane. |
| `integrations` | `alphadev-integrations` | 2 | partial | OpenFlowKit pilot and Codex/OpenCode installers; future extraction of co-located factory adapter candidates. |

### 3.1 Responsibility / ownership matrix

| Component / asset | Current paths | Owning context (provisional) | Runtime/status | Ownership notes |
|---|---|---|---|---|
| Alpha-Wiki memory/plugin core | `tools/{wiki_engine,_models,lint,ingest_pipeline,doctor,status,review,rollup,wiki_search,render_*,claims_check,contracts_check,contradiction_detector,security,project_audit}.py`, `scripts/add_entity_type.py`, `wiki/**`, `skills/**`, `commands/**`, `assets/**`, references presets/overlays/examples | `alpha_wiki_knowledge` | available local tools | Existing published plugin/repository surface (`alpha-wiki-creator` stays); direct imports into governance are allowed, opposite direction is baseline debt. |
| Document Worker / canonical governance | `tools/document_worker.py`, `tools/document_maintenance.py`, `.alpha-wiki/config.yaml` | `engineering_governance` | available local CLI | Shares wiki log/lint with lazy imports; participates in module cycle and governance → wiki debt. |
| Prompt library + architecture policy | `tools/prompt_library.py`, `tools/module_architecture.py`, `references/prompts/registry.json`, `architecture/**`, `contracts/module-architecture.schema.json` | `engineering_governance` | available local CLI | Prompt bundle is metadata/pointers only; Factory context build not wired (GAP-07). Architecture tool is a local ratchet, not a compliance score. |
| AgentOps optional markdown layer | `tools/_agentops.py`, `tools/backlog.py`, `tools/handoff.py`, `tools/orchestrate.py`, `tools/release_check.py` | `engineering_governance` (provisional; alternate `context_continuity`) | tools present; `wiki/agentops` absent in this repo | Must not become a second task/backlog authority versus X-Plan. |
| Agent Factory runtime package | `factory/src/agent_factory/**`, `factory/tests/**`, `factory/pyproject.toml`, `factory/Dockerfile`, `factory/harness/**`, `factory/deploy/**` | `agent_factory` | code present; runtime blocked per prior audit | Self-contained hatchling package; zero static Python imports into `tools/`/`scripts/`; hidden dynamic file load of `tools/xplan_dry_run.py` in `factory.xplan`. |
| Factory adapter/review/telemetry candidates | `factory/src/agent_factory/{xplan,integrations,prs,gitops,telemetry,acceptance,reviewer}.py` | `agent_factory` today; future `integrations`/`quality_intelligence`/`analytics` candidates | co-located | Do not split into contexts before port/contract extraction; extracting now would create cycles. |
| Shared contracts | `contracts/*.schema.json` | `shared_contracts` | schema files only | Consumed by quality, analytics, architecture tooling; no runtime service. |
| Core identity/SHA/evidence | none | `core_services` | absent | Unified identity gaps remain; extract only after duplication proven. |
| Context/continuity | `tools/worktree_snapshot.py` | `context_continuity` | snapshot primitive | Automatic context assembly missing; AgentOps state is provisional in governance. |
| Analytics read model + dashboard prototype | `scripts/operator_dashboard.py`, `scripts/alphadev_analytics.py` | `analytics` | local CLI prototype/collector | No analytics DB/UI/service; live APIs partial/UNKNOWN; not console/control plane. |
| Console / Control Center UI | none | `console` | absent/deferred P2 | No standalone UI/service created. |
| External integrations/pilots | `scripts/openflowkit_pilot.py`, `scripts/install_codex.py`, `scripts/install_opencode.py` | `integrations` | standalone scripts | Requires network/npx only when invoked; not run here; factory adapters still co-located. |
| Tests / CI | `tests/**`, `factory/tests/**`, `.github/workflows/**` | cross-cutting; owned by providing repo | local suites + GitHub Actions | Not a bounded context; plugin-ci tests Python 3.12 root+factory. |
| External runtime/control planes | docs/ops references | external services | documented; not re-probed | X-Plan/Temporal/Railway/Harness²/OpenFlowKit/PostgreSQL/GitLab/GitHub remain external; no new service/DB/broker. |

## 4. Actual vs target dependency graph

**Actual measured cross-context module edges: 32 unique module pairs.** Of these, **28 are permitted by the target policy** and **4 are baseline debt**; the bidirectional governance ↔ wiki dependency creates the single context-level SCC.

| Source context | Target context | Unique module edges | Policy result |
|---|---|---:|---|
| `alpha_wiki_knowledge` | `engineering_governance` | 9 | allowed (wiki may use governance Document Worker/AgentOps) |
| `engineering_governance` | `alpha_wiki_knowledge` | **4** | **FORBIDDEN_CROSS_CONTEXT (baseline)** |
| `engineering_governance` | `context_continuity` | 1 | allowed (`orchestrate` → `worktree_snapshot`) |
| `platform_composition` | `alpha_wiki_knowledge` | 10 | allowed (composition layer) |
| `platform_composition` | `engineering_governance` | 2 | allowed |
| `platform_composition` | `integrations` | 1 | allowed (`release_smoke` → `install_codex`) |
| `quality_intelligence` | `alpha_wiki_knowledge` | 2 | allowed (release check reads wiki lint/models) |
| `quality_intelligence` | `engineering_governance` | 3 | allowed (release check reads AgentOps tools) |
| `agent_factory`, `context_continuity`, `analytics`, `integrations`, `console` | other contexts | 0 | no cross-context static edges; factory hidden dynamic load noted below |

Baseline debt (6 entries in `architecture/dependency-baseline.json`; all visible in every receipt):

| Violation key | Rule(s) | Finding |
|---|---|---|
| `edge\|tools._agentops->tools.wiki_engine\|FORBIDDEN_CROSS_CONTEXT` | `FORBIDDEN_CROSS_CONTEXT` | Governance AgentOps storage depends on Alpha-Wiki `wiki_engine`. |
| `edge\|tools.document_maintenance->tools._models\|FORBIDDEN_CROSS_CONTEXT` | `FORBIDDEN_CROSS_CONTEXT` | Governance document maintenance lazily imports wiki models. |
| `edge\|tools.document_maintenance->tools.lint\|FORBIDDEN_CROSS_CONTEXT` | `FORBIDDEN_CROSS_CONTEXT` | Governance document maintenance lazily imports wiki lint. |
| `edge\|tools.document_maintenance->tools.wiki_engine\|FORBIDDEN_CROSS_CONTEXT` | `FORBIDDEN_CROSS_CONTEXT` | Governance document maintenance imports wiki parsing helpers. |
| `cycle:module\|tools.document_maintenance,tools.document_worker` | `MODULE_CYCLE` | `document_maintenance` imports `document_worker` at top level; `document_worker` imports `document_maintenance` lazily inside functions. Captured because AST scanning includes nested imports. |
| `cycle:context\|alpha_wiki_knowledge,engineering_governance` | `CONTEXT_CYCLE` | 9 allowed wiki → governance edges plus 4 forbidden governance → wiki edges form a bounded-context cycle. |

**Hidden/runtime coupling not represented as an AST import edge:**

- `factory/src/agent_factory/xplan.py` (`_planner`, around lines 323–330) loads `tools/xplan_dry_run.py` by file path with `importlib.util.spec_from_file_location`. This is a runtime coupling from Agent Factory to governance code that static import policy cannot see; it must become a versioned contract/port before extracting `alphadev-agent-factory` or `alphadev-governance`.
- `factory/src/agent_factory/integrations.py` documents paths/receipts from Alpha-Wiki/Harness²/OpenFlowKit/X-Plan and reads files/receipts, without Python imports; it is a co-located adapter candidate, not a separate context today.

**Target graph:** all contexts depend only on self, lower layers, and declared peers; the target context graph has no cycle. Existing baseline debt must be removed or explicitly re-baselined under review; no new module/context cycles are allowed.

## 5. Executable dependency policy and baseline ratchet

`architecture/module-boundaries.json` is the single local enforcement policy:

- **Layers:** `0 shared_contracts` (foundational, no runtime imports), `1 core_services`, `2` domain contexts (`engineering_governance`, `agent_factory`, `context_continuity`, `alpha_wiki_knowledge`, `quality_intelligence`, `analytics`, `integrations`), `3` composition/console (`platform_composition`, `console`). Import direction must be same or lower layer (`target.layer <= source.layer`).
- **Allowed peers (self implicit):**
  - `shared_contracts`: none; `core_services`: `shared_contracts`.
  - `platform_composition`, `console`: all contexts (composition layer).
  - `engineering_governance`: `shared_contracts`, `core_services`, `context_continuity`.
  - `agent_factory`: `shared_contracts`, `core_services`.
  - `context_continuity`: `shared_contracts`, `core_services`.
  - `alpha_wiki_knowledge`: `shared_contracts`, `core_services`, `context_continuity`, `engineering_governance`.
  - `quality_intelligence`: `shared_contracts`, `core_services`, `engineering_governance`, `agent_factory`, `context_continuity`, `alpha_wiki_knowledge`, `integrations`.
  - `analytics`, `integrations`: `shared_contracts`, `core_services`.
- **Explicit isolation rules (no current matching edges):** `NO_WIKI_TO_FACTORY` (wiki → `agent_factory`), `NO_FACTORY_TO_WIKI_GOVERNANCE` (factory → `tools`/`scripts`), `NO_ANALYTICS_TO_FACTORY_RUNTIME` (analytics → `agent_factory`).
- **Cycle rule:** no new module import cycles or bounded-context dependency cycles; the one module cycle and one context cycle are recorded as baseline debt. Rule IDs: `FORBIDDEN_CROSS_CONTEXT`, `LAYER_VIOLATION`, `MODULE_CYCLE`, `CONTEXT_CYCLE`, `UNMAPPED_MODULE`, `AMBIGUOUS_MODULE_OWNERSHIP`, `UNRESOLVED_INTERNAL_IMPORT`.
- **Ownership:** every scanned module must match exactly one context's `owned_module_patterns`; unmapped/ambiguous modules are violations.
- **Baseline ratchet:** `architecture/dependency-baseline.json` stores `policy_digest_sha256` (enforcement-view canonical digest), inventory snapshot and 6 violation entries. `check` fails on any new violation key or enforcement-policy digest mismatch; existing baseline debt remains visible; resolved entries are reported; missing baseline fails closed. `--ignore-policy-digest` exists only for explicit transitional review, not for CI.
- **No fabricated metrics:** receipts set `claims.architecture_compliance_claimed = false` and `claims.solid_compliance_percentage = null`; `status_scope = "dependency-policy-ratchet-only"`. `check PASS` means only “no new unauthorized dependency key beyond baseline for this policy digest”.

Commands:

```bash
python3 -m tools.module_architecture inventory --json
python3 -m tools.module_architecture check --json
python3 -m tools.module_architecture baseline --output architecture/dependency-baseline.json --json
```

Importable API: `load_policy`, `policy_digest`, `build_graph`, `evaluate_policy`, `build_baseline_document`, `compare_to_baseline`, `inventory_repository`, `check_repository`, `write_baseline`, `main`.

## 6. Target 11-repository map (all proposed; NOT created)

**Every target repository is proposed/not created by this task. `alpha-wiki-creator` exists today as the current repository, but its target boundary/scope is proposed.** No repository was created, renamed, pushed, or physically split. Factory adapters remain co-located until ports exist.

| Repository | Status / exists today | Extraction order / phase | Source paths today | Responsibility | Public contracts | Depends on repos |
|---|---|---|---|---|---|---|
| `alphadev-contracts` | `proposed_not_created` / false | 1 / phase 1 | `contracts/**` | Versioned shared schemas (quality, analytics, module architecture; future shared identity/evidence) | 3 JSON schemas under `contracts/` | none (layer 0) |
| `alphadev-agent-factory` | `proposed_not_created` / false | 2 / phase 2 | `factory/src/agent_factory/**`, `factory/tests/**`, `factory/pyproject.toml`, `factory/Dockerfile`, `factory/deploy/**`, `factory/docker/**`, `factory/harness/**`, `factory/*.md` | Temporal task/batch workflows, workers/launcher, receipts, review/acceptance, telemetry, harness, co-located boundaries | wheel `agent-factory`; `TaskSpec`/`Decision`/`Config`/`connect`; `client`; `batch`; `harness`; receipt/telemetry/acceptance schemas | `alphadev-contracts`; future `alphadev-core` only if proven |
| `alpha-wiki-creator` | `existing_repository_target_scope_proposed` / true | 3 / phase 3 | tools wiki subset (19 modules), `scripts/add_entity_type.py`, `skills/**`, `commands/**`, `assets/**`, `wiki/**`, `.alpha-wiki/config.yaml`, references presets/overlays/examples | Alpha-Wiki memory engine, schema/config, ingest/lint/status/review/rollup/render/search, plugin surface, knowledge | CLI modules, `.alpha-wiki/config.yaml` schema, skill/command surface, generated graph files | `alphadev-contracts`; future `alphadev-core`; `alphadev-governance`; future `alphadev-context` |
| `alphadev-governance` | `proposed_not_created` / false | 4 / phase 3 | `tools/{document_worker,document_maintenance,prompt_library,xplan_dry_run,_agentops,backlog,handoff,orchestrate,module_architecture}.py`, `architecture/**`, `references/prompts/**` | Canonical doc governance, prompt registry, X-Plan dry-run planner, AgentOps markdown state, architecture ratchet | document_worker CLI/journal; prompt schemas; `plan_transition`; module architecture receipt/baseline/policy; AgentOps entity schemas | `alphadev-contracts`; future `alphadev-core`; `alphadev-context` |
| `alphadev-quality` | `proposed_not_created` / false | 5 / phase 4 | `tools/release_check.py`, `tools/release_audit.py`, `scripts/harness2_alpha_wiki.py`, consumes `contracts/engineering-quality.schema.json` | Release checks/audits, Harness² offline adapter, quality receipt consumer, future independent verification/benchmarks | engineering quality schema consumer; release CLI outputs; Harness² replay CLI | `alphadev-contracts`; future `alphadev-core`; `alphadev-governance`; `alphadev-context`; `alpha-wiki-creator`; `alphadev-integrations` |
| `alphadev-analytics` | `proposed_not_created` / false | 6 / phase 4 | `scripts/operator_dashboard.py`, `scripts/alphadev_analytics.py`, consumes `contracts/alphadev-analytics.schema.json` | Read-only telemetry snapshot read model and provisional dashboard CLI; future four screens (P1) | `alphadev-analytics.snapshot/v1`; dashboard CLI/JSON; analytics schema consumer | `alphadev-contracts`; future `alphadev-core` |
| `alphadev-integrations` | `proposed_not_created` / false | 7 / phase 4 | `scripts/openflowkit_pilot.py`, `scripts/install_codex.py`, `scripts/install_opencode.py`; co-located factory candidates `{xplan,integrations,prs,gitops,telemetry}.py` (owned by factory until extracted) | External pilots/installers and future adapter ports (OpenFlowKit, Codex/OpenCode, X-Plan, Git/GitHub, Temporal/Railway/PostgreSQL) | pilot/installer CLIs; future ports/contracts; factory adapter boundaries not stable yet | `alphadev-contracts`; future `alphadev-core`; `alphadev-agent-factory` until ports extracted |
| `alphadev-context` | `proposed_not_created` / false | 8 / phase 4 | `tools/worktree_snapshot.py` | Reproducible snapshots, future task-bound context assembly, session/handoff continuity | `build_snapshot`/`WorktreeSnapshot`, snapshot CLI; future context assembly contract (absent) | `alphadev-contracts`; future `alphadev-core`; `alpha-wiki-creator` read-only context via contract |
| `alphadev-platform` | `proposed_not_created` / false | 9 / phase 5 | `pyproject.toml`, `scripts/{bootstrap,bootstrap_cli,interview}.py`, `tools/release_smoke.py`, `tools/_env.py`, `tools/__init__.py`, `.github/workflows/**`, `.alpha-wiki/run.py` | Composition root: plugin bootstrap/install, release smoke, root packaging/workflows, future AlphaDev CLI/config | bootstrap/bootstrap_cli, `InterviewConfig`, release smoke CLI; future `alphadev.yaml` (unapproved) | all contexts/repos (composition layer) |
| `alphadev-core` | `proposed_not_created` / false | 10 / phase 5 (deferred) | none (absent) | Proposed shared identity/exact-SHA/evidence/lineage primitives only when duplication is proven | none yet | `alphadev-contracts` |
| `alphadev-console` | `proposed_not_created` / false | 11 / phase 5 (deferred P2) | none (absent) | Deferred standalone Control Center UI if proven necessary; no service today | none yet | `alphadev-contracts`, `alphadev-analytics` |

### 6.1 Keep-co-located/extract-later rationale and primary risks

| Repository | Keep co-located / extract-later rationale | Primary risks |
|---|---|---|
| `alphadev-contracts` | Schema-only, lowest risk; extract first only after versioning/ownership approval. No Python service. | Schema drift, relative path breakage, no runtime JSON-Schema validator dependency. |
| `alphadev-agent-factory` | Already has own pyproject/tests/Docker/worker and zero static Python imports to tools/scripts; earliest runtime extraction candidate. Keep adapter/reviewer/telemetry/acceptance co-located until ports exist. | Hidden `xplan._planner` file-path load of `tools/xplan_dry_run.py`; co-located adapter contexts; EX-02 runtime blocked; temporalio version coupling. |
| `alpha-wiki-creator` | Existing published repo (v0.8.2); keep plugin namespace/assets/launcher and wiki knowledge intact. Remove governance back-imports before extracting governance. | Governance ↔ wiki cycle/debt; stale wiki pages; launcher/assets coupling; Python 3.12 declared vs local 3.15.2. |
| `alphadev-governance` | Must break 4 governance → wiki edges and document_maintenance ↔ document_worker cycle first; AgentOps ownership (governance vs context) unresolved. | Baseline module/context cycles, AgentOps/X-Plan backlog duplication, prompt bundle not wired (GAP-07). |
| `alphadev-quality` | Release checks read wiki/AgentOps layouts directly; extract after stable contracts and real quality receipts exist. Keep Harness² external/optional. | Zero quality receipts -> NOT_RUN; Harness² auth/package blockers; release checks coupled to repo layout; avoid quality PASS overclaims. |
| `alphadev-analytics` | Snapshot contract/read model still evolving; keep local stdlib scripts in monorepo; no new analytics DB/broker/service. | 9,737 lines in two scripts; live APIs partial/UNKNOWN; provenance/dedupe; dashboard could be mistaken for control plane. |
| `alphadev-integrations` | Extract after factory ports/contracts; standalone pilots/installers tied to plugin asset layout; copying factory adapters now would create a cycle. | Co-located factory candidates depend on factory models; dynamic path load; external tool drift; no network/secrets/writes. |
| `alphadev-context` | Only snapshot primitive exists; don't create a tiny repo before AD-04/05 task-bound context assembly contract exists. | Context assembly missing (GAP-07); session/handoff state duplication; orchestrate depends on snapshot. |
| `alphadev-platform` | Extract last: bootstrap imports wiki doctor/document maintenance; release_smoke composes 9 contexts; moving early breaks plugin install paths. | Composition coupling, root packaging/launcher relocation, no unified AlphaDev CLI/standard yet. |
| `alphadev-core` | Keep absent; no implementation exists and primitives are duplicated in wiki/factory/analytics. Extract only after shared contract + two consumers prove need. | Empty service repo/duplicate state; unified identity gaps remain. |
| `alphadev-console` | Keep absent/deferred P2; X-Plan is control plane; operator_dashboard is provisional analytics prototype. Create only after approved need. | Would duplicate X-Plan/analytics surfaces; no code exists; risk of fabricated readiness claims. |

## 7. Extraction phases and order

| Phase | Status | Repositories / actions | Preconditions / exit criteria |
|---|---|---|---|
| **0** — ratchet in monorepo | `LOCAL_ENFORCEMENT_ACTIVE` | No repo creation. Inventory, policy, baseline and `tools/module_architecture.py` enforced in this repo. | Base `dbbcb71`; `inventory`/`check`/`baseline` and unit tests pass; debt visible in baseline. |
| **1** — contracts first | `PROPOSED_NOT_STARTED` | `alphadev-contracts` (order 1): version/move JSON schemas with contract tests; update consumers by versioned reference. | Schema ownership/versioning approval (AD-02/AD-07); consumers do not rely on relative monorepo leakage. |
| **2** — self-contained runtime | `PROPOSED_NOT_STARTED` | `alphadev-agent-factory` (order 2): replace file-path planner load with contract/port; keep adapter/reviewer/telemetry/acceptance co-located until ports; extract package/pyproject/tests/Docker only after owner approval. | Phase 1 done; zero file-path coupling to tools/scripts; standalone build/tests pass. |
| **3** — wiki/governance decoupling | `PROPOSED_NOT_STARTED` | Keep existing `alpha-wiki-creator` repo (order 3); extract `alphadev-governance` (order 4). Break 4 governance → wiki edges and document_maintenance ↔ document_worker cycle; decide AgentOps ownership. | Phases 1–2; debt plan accepted; no governance ↔ wiki context cycle; no plugin publish/split without approval. |
| **4** — read models and edges | `PROPOSED_NOT_STARTED` | `alphadev-quality` (5), `alphadev-analytics` (6), `alphadev-integrations` (7), `alphadev-context` (8). Define quality receipt producer/consumer, stable analytics snapshot/read model, integration ports and context assembly contract. | Phases 1–3; no duplicate state/control plane; each boundary has stable contract/tests and no new cycles. |
| **5** — composition and deferred | `PROPOSED_NOT_STARTED` | `alphadev-platform` (9) last; `alphadev-core` (10) and `alphadev-console` (11) remain deliberately uncreated until proven/approved. | Prior phases; explicit owner approval for any repo creation; AD-02 standard decisions. |

All phases set `physical_repo_creation = false`; no phase was executed beyond phase 0 local enforcement.

## 8. Migration risks

| ID | Risk | Impact | Mitigation | Contexts |
|---|---|---|---|---|
| RISK-01 | Governance ↔ Alpha-Wiki coupling / duplicate knowledge state | Governance cannot extract cleanly while document_maintenance imports wiki engine/lint and Wiki tools import Document Worker/AgentOps. | Keep debt visible in baseline; decouple via contracts/ports; break module cycle before split. | governance, wiki |
| RISK-02 | Hidden Factory → Wiki file-path coupling | Static graph looks isolated but `xplan._planner` loads `tools/xplan_dry_run.py` by path. | Replace with versioned contract/port + contract test before factory extraction. | factory, governance, integrations |
| RISK-03 | Factory co-locates integration/quality/analytics concerns | Naive split creates circular context dependencies. | Keep co-located until ports/models contract; extract adapters later. | factory, integrations, quality, analytics |
| RISK-04 | Absent core/console invite premature infrastructure | Empty core/console repos or services duplicate responsibility/states and violate P2 deferral. | Keep absent; require proven need + owner approval + contracts first. | core, console |
| RISK-05 | Composition/bootstrap coupling | `bootstrap` and `release_smoke` span wiki/governance/integrations; early extraction breaks plugin install paths. | Extract platform last; keep launcher/assets in existing repo. | platform, wiki, governance, integrations |
| RISK-06 | Concurrent V5 modules become unmapped/new violations | Ratchet fails on new modules/edges; integration must classify deliberately. | Map every new Python module in policy, fix violations or explicitly refresh baseline under review; never bypass policy. | governance, platform |
| RISK-07 | Quality/runtime evidence remains UNKNOWN/blocked | Architecture report could be mistaken for runtime qualification; prior audit records EX-02 pollers 0, Harness² BLOCKED_AUTH, zero quality receipts. | Scope claims to local inventory/ratchet; never convert UNKNOWN/NOT_RUN to PASS or fabricate SOLID percentages. | quality, factory, console |

## 9. ADR — AD-01-MODULAR-001

**Title:** Bounded-context boundary policy and measured decomposition order for AlphaDev in `alpha-wiki-creator`.

**Status:** Accepted for local enforcement (phase 0); target repository extraction proposed/not created.

**Context:** The existing monorepo bundles an Alpha-Wiki plugin/knowledge engine, governance/document tooling, a self-contained Agent Factory package, analytics prototypes, contracts and small adapters. Measured graph: 82 modules, 164 internal edges, 44 entry points, 7 third-party dependencies, 1 module cycle, 1 bounded-context cycle, 6 baselined policy violations. `alpha-wiki-creator` is the only existing repository; ten target repositories do not exist. Prior audit recorded runtime blockers (EX-02) and zero quality receipts; no live validation is claimed here.

**Decision:**

1. Treat the 11 bounded contexts in `architecture/module-boundaries.json` as the target model, enforced by layer/allowlist/explicit-prefix/cycle rules and a measured baseline ratchet in `tools/module_architecture.py`.
2. Keep existing code and the published `alpha-wiki-creator` plugin surface in place; extract repositories only in the phased order in §7, after contracts/ports remove existing cycles and hidden coupling.
3. Keep `alphadev-contracts`, `alphadev-agent-factory`, `alpha-wiki-creator`, `alphadev-governance`, `alphadev-quality`, `alphadev-analytics`, `alphadev-platform`, `alphadev-integrations`, `alphadev-context` as the proposed 11-repo map; keep `alphadev-core` and `alphadev-console` deliberately absent/deferred until proven/approved.
4. Make every existing violation visible as baseline debt; reject new unauthorized violations/digest drift; never claim SOLID/architecture compliance from docs or a ratchet PASS.

**Consequences:**

- Positive: deterministic local graph/ratchet; explicit ownership for every module; safe incremental extraction; no new service/DB/secret/network dependency; no premature repo/plugin split.
- Negative/constraints: governance → wiki debt and the module cycle remain until scheduled decoupling; new modules (including concurrent V5 tools) must be mapped; dynamic path coupling needs a manual contract fix; ratchet PASS is limited to dependency policy.

**Alternatives rejected:** big-bang physical repository split (breaks plugin/runtime paths before contracts exist); microservice/DB per context (violates REUSE/SIMPLIFY/no new infrastructure); creating empty `alphadev-core`/`alphadev-console` repos (fake progress); moving Alpha-Wiki out of its existing published repository (disruptive without boundary proof); inventing a SOLID percentage (no measured basis).

**Validation:** see §10; rerun `inventory`, `check`, baseline refresh and `python3 -m unittest tests.unit.test_module_architecture -q`.

## 10. Verification evidence and commands

Local verification commands and expected/actual outcomes (run in this isolated worktree):

```bash
python3 -m unittest tests.unit.test_module_architecture -q
python3 -m tools.module_architecture inventory --json
python3 -m tools.module_architecture check --json
python3 -m tools.module_architecture baseline --output architecture/dependency-baseline.json --json
python3 -m json.tool contracts/module-architecture.schema.json >/dev/null
python3 -m json.tool architecture/module-boundaries.json >/dev/null
python3 -m json.tool architecture/dependency-baseline.json >/dev/null
```

- Unit tests: **17 tests PASS** (`tests/unit/test_module_architecture.py`; stdlib unittest, temp git repos for exact SHA/dirty/ratchet; fixtures for forbidden cross-context dependency, module cycle, cross-boundary + layer violation, unmapped module, clean baseline).
- Check: `status=PASS`, baseline violation count **6**, current violation count **6**, new **0**, resolved **0**, unchanged **6**, policy digest match true, all 6 checks PASS; baseline debt remains listed in `violations`.
- Sanitized generated evidence root (operator temp; no secrets/absolute repo paths in receipts): `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v5-ad-01-modular-evidence-20261223/`
  - `inventory.json` / `current-graph.json` — sanitized measured graph receipt (82 modules, 164 edges, 44 entry points, 7 external deps, cycles, violations, repository inventory).
  - `check.json` — sanitized check receipt with baseline comparison (`PASS`, 0 new violations, 6 baselined debt items, exact Git SHA).
  - `check-output.txt` — human-readable check summary; `verification-results.txt` — command/test outputs.
- Contract/policy/baseline JSON validated with `python3 -m json.tool`; schema cross-references tested in unit suite.

## 11. Gaps, open questions and next integration points

1. **Concurrent V5 files:** other subagents are creating `tools/architecture_governance.py`, `tools/canon_registry.py`, etc. They are not present in this worktree/base and are not edited or depended on. On integration, each new Python module must be assigned to a bounded context in `architecture/module-boundaries.json`; `check` will fail closed on unmapped/new forbidden edges until deliberately mapped/resolved or baseline-refreshed under review.
2. **Governance/wiki cycle:** resolve `document_maintenance` ↔ `document_worker` and the 4 governance → wiki imports before extracting `alphadev-governance`; decide whether AgentOps file state belongs to governance or context/continuity.
3. **Factory dynamic coupling:** replace `factory.xplan._planner` file-path loading of `tools/xplan_dry_run.py` with an explicit contract/port before extracting `alphadev-agent-factory`; then extract co-located adapters/quality/analytics pieces only after ports exist.
4. **Core/console absence:** do not create `alphadev-core` or `alphadev-console` repos/services yet; core needs proven identity/evidence duplication; console is P2 deferred and X-Plan remains control plane.
5. **Runtime/quality evidence:** prior blockers remain (EX-02 Temporal pollers/Railway/Omni, Harness² BLOCKED_AUTH, X-Plan API auth EX-01, zero quality receipts). This local `check PASS` is only a dependency-policy ratchet result and does not change those gates.
6. **Physical extraction:** no repository creation, push, network, secrets or external writes were performed; each phase requires explicit owner approval and CI/contract tests before any repository split.
