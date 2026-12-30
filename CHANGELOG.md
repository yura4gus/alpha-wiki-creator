# Changelog

All notable Alpha-Wiki release changes are recorded here.

## [Unreleased]

- Add deterministic `BatchWorkflow` execution for allowlisted Python/Bash/Rust
  units with frozen manifests, durable checkpoints, DQ and duplicate protection.
- Add OpenCode JSON token/cost telemetry to step and review metrics.
- Deploy the optional factory control plane on Railway with a private Harness
  API/Console and external `bsc-batch` compute.
- Add remote acceptance gates and a read-only ITSPlan binding adapter.
- Deploy the pilot control plane on Railway and prove paid remote coding,
  BSC 0029 read-only batch, restart recovery and token/cost telemetry.


## [0.9.0] - 2026-12-30

### Agent Factory V1 completion hardening and V8 runtime alignment

- Upgrade Factory harness extra pin to Temporal Agent Kit `0.17.0` (`temporal-agent-kit[ui]==0.17.0`)
  and keep coordinator schema lock current with additive optional fields only.
- Add policy-driven OpenCode model routing with required escalation reasons and model routing receipts.
- Fix batch cancellation acknowledgement: `cancel_batch` waits a bounded workflow result and requires
  `CANCELED` plus a matching durable receipt (`AD-04A`).
- Enforce separation of duties and exact candidate binding on new `TaskWorkflow` histories: actor identity
  keys (`agent_id`/`session_id`/`run_id`, never `role_id`), independent reviewer session identity and role
  validation, identified independent approver, exact 40-hex reviewed candidate SHA, single-use decision,
  invalidation on candidate change and audit receipt entries (`review_audit`, `approval_audit`).
- Load role policy through a workflow activity and gate new behavior with `workflow.patched` so pre-SoD
  histories replay under legacy semantics.
- Propagate `candidate_sha` and role/actor fields through `TaskApproval`, harness `approve_task`,
  CLI `decide` and remote acceptance; fix launcher `--approve-by` to bind the reviewed candidate SHA and
  handle rejected approvals without crashing the follow loop.

### Governance, coverage and release smoke

- Collect Python subprocess coverage in hosted and local collection (`COVERAGE_PROCESS_START`,
  `sitecustomize` startup hook, `parallel` mode and `coverage combine`), preserving unchanged thresholds
  (`line 80 / branch 75 / changed-lines 90`) and zero unauthorized exclusions.
- Add real `critical-invariants` and `contract-tests` pytest/JUnit evidence producers and strict
  verify-then-copy external review/BOM import (`tools/release_evidence.py`); CI never self-signs
  `independent-evidence` or release-candidate acceptance. Restrict platform `governance:release` to
  `alphadev-release-*` tags so plugin `v*` tags stay on the plugin release lane.
- Record `Version`, `Source SHA` and clean-tree provenance in lifecycle smoke, add clean wheel/sdist
  isolated venv smoke (`tools.release_smoke artifacts`), and make `release_audit` fail closed on stale
  smoke versions or invalid/non-ancestor source SHAs.

## [0.8.2] - 2026-11-24

### Agent Factory V1

- Add the optional Temporal Agent Factory V1 with real OpenCode CLI execution,
  checkpoint recovery, durable approval, frozen receipts and three-task isolation.
- Route every model call through OpenCode, require a paid review model by default,
  and fail closed on empty, malformed or failed reviews.
- Read Harness² and OpenFlowKit receipts without running them and keep xPlan
  transition planning read-only.
- Add one-command local startup, workflow status, a factory CI job and the live
  CLI/review/launcher acceptance suites.

### Temporal Agent Harness

- Add the optional Temporal Agent Harness 0.11.0 coordination layer:
  `FactoryCoordinatorAgent` typed submit/status/approve/cancel, the native
  Session Manager/API/Console, and `launcher up --harness`.
- Prove three real OpenCode tasks through the Harness coordinator with live
  review, durable approval, worker/session restart and no duplicate workflows.
- Keep `TaskWorkflow.decide` as the only approval authority; no second queue.
- Support Temporal Cloud through the SDK `TEMPORAL_*` profile and API key; local
  loopback addresses stay plaintext even when a Cloud key is present.

### OpenFlowKit and Harness²

- Add the optional source-pinned OpenFlowKit discovery, Canvas and drift pilot.
- Add an isolated Alpha-Wiki Harness² evidence replay with challenge and holdout cases.
- Add xPlan dry-run transition planning, revision conflict detection and stale review checks.
- Exercise the published OpenFlowKit parser and a real topology drift fixture in plugin CI.

### Claude Hooks

- Fix Claude hook routing for paths with spaces, bound SessionEnd, and refresh
  the graph under a lock after successive source writes.
- Add an opt-in upgrade that replaces only the known legacy post-write script
  and preserves custom settings.

## [0.8.1] - 2026-10-29

### Codex Hook Repair

- Add explicit runtime-only `--refresh-hooks` for configured Codex adapters with
  known legacy checksums, including the observed `datetime.UTC` import failure
  on macOS Python 3.9. Preserve custom scripts, routing, schema and project memory.
- Check configured hook interpreters, arguments and advisory failures in doctor;
  do not substitute the doctor's Python or execute unknown shell wrappers.
- Skip graph refresh for simple read-only wiki commands. Bound session-end checks
  to fit older three-second routing; new routing allows ten seconds.
- Cover five lifecycle events, malformed payloads, stale worktrees, runtime launch
  failures, explicit upgrade, zero-write preview and repeat safety.

### OpenCode v2 Installation

- Publish the existing native skill/command adapter and checksum-managed installer.
  Add `doctor --platform opencode` with installed-file integrity checks.
- Install 16 skills and commands without modifying user config, models,
  permissions or adding event-hook automation.

## [0.8.0] - 2026-10-20

### Engineering Writing (WF-004 Follow-Up)

- Apply one compact engineering-writing standard to all 16 skills, generated
  project instructions and bounded helper prompts on Claude and Codex.
- Prefer short statements, scoped tables and interface/flow notation. Preserve
  requirements, exceptions, diagnostics, uncertainty and source references.
  Compaction is reviewed maintenance, not automatic shortening or a new gate.
- No new AgentOps implementation or status migration is included. Existing
  optional workflows remain compatible; their shared writing guidance agrees.

### Graph Pilot Corrections (GPH-001.2)

- Fix Mermaid labeled directed-edge syntax verified by the real Mermaid parser,
  not just export-file existence.
- Share ownership grouping between Mermaid and DOT: follow explicit ownership
  chains to a service or standalone module root, retain cross-group links,
  avoid duplicate assignment and terminate safely on cycles.
- Classify existing security-memory pages as black evidence in exports and
  new default Obsidian settings. Existing user graph configuration is preserved.
- Verify the actual 31-page Alpha-Wiki corpus with browser-rendered diagrams,
  static HTML links and desktop/mobile screenshots. No Node/browser dependency
  is added to the product runtime.

### Folder Navigation (GPH-001.1)

- Treat _index.md as a linkable folder catalog with explicit title/unique slug,
  not as an instance of its enclosing entity type. Keep broken-link, duplicate,
  orphan, dependency and typed reverse-link validation.
- Share navigation handling across lint/status/review. Catalogs do not require
  cluster ownership and do not count as substantive entity coverage or mixed
  service-cluster evidence. Rendering preserves catalog nodes and typed links.
- Resolve vault-relative catalog paths (including Obsidian display labels and
  an optional .md suffix) to stable slugs in lint, typed edges and HTML without
  conflating multiple _index files. General wikilink parsing is unchanged.
- Add cross-platform runtime and deterministic export regressions. No AgentOps
  enum migration or automatic user-page rewrite is included.

### Single Contract And Config Schema (GOV-004)

- Fresh init generates one Alpha-Wiki contract in AGENTS.md and a minimal
  .claude/CLAUDE.md import adapter, not a duplicate root CLAUDE.md.
- Full init/upgrade preserves existing instructions, config, wiki content,
  graph snapshots, hooks, routing, CI and Obsidian files. Protected conflicts
  require explicit merge. Runtime-only upgrade remains intentionally separate.
- Config owns entity types and wiki location, with legacy path metadata fallback.
  Schema evolution validates paths/duplicates before writing, appends to config
  and the journal, and rolls back its writes on ordinary write failures.
  It never rewrites agent instructions; it is not crash-atomic across files.
- Fresh/brownfield Claude/Codex regression cases cover dry-run, repeat safety,
  custom wiki paths and unchanged product dependencies. Native CLI contract
  discovery is verified separately; older Claude requires launch from repo root.
- This GOV slice contains no AgentOps/status-enum migration. The separate GPH
  slices above add navigation handling without resetting user schemas.

## [0.7.1] - 2026-10-19

### Configured Hook Recovery (UPG-001)

- Runtime-only upgrade restores missing bundled hooks only when existing
  Claude/Codex project routing references them. Existing hooks, settings and
  user documents are preserved; no unconfigured hooks are installed.
- Dry-run lists actual pending writes without creating files. Identical runtime
  files are not rewritten on repeated upgrades. Hook recovery preserves occupied
  paths/symlinks and refuses malformed routing before any writes.

## [0.7.0] - 2026-10-19

### Reliable Engineering Lifecycle

- Added source-pinned document_worker plan/apply, conservative compaction,
  recoverable transactions, stale/concurrent-input rejection and no-op
  checkpoints. The agent supplies reviewed edits and owns final acceptance.
- Paired canonical changes with the project journal through optional configured
  governance, pre-commit/CI checks and advisory lifecycle hooks. Idle hooks no
  longer append technical heartbeat records.
- Repeated ingest preserves the existing source owner and curated page;
  changed source hashes invalidate path-only resume assumptions.
- Interrupted ingest captures one pending page before writing, finalizes its
  index/journal/graph before checkpointing, and refuses stale or concurrently
  edited recovery inputs. A later batch failure no longer strands prior pages.
- New source bindings are repository-relative. Legacy moved/external bindings
  become explicit maintenance gaps instead of blocking unrelated governance.
  Reimports deduplicate by transaction identity rather than historical slug.
- Source builds explicitly exclude local recovery payloads, including ignored
  maintenance proposals/checkpoints. A clean-copy canary regression covers this.
- Added status/review --read-only with fresh in-memory graph/question counts
  and rejection of saved output in strict read-only mode.
- Consolidated one product roadmap, task-first instructions and scoped delivery
  evidence. Wiki readiness, package publication and production remain distinct.
- Retained the 0.6.2 isolated runtime, runtime-only upgrade, existing CLAUDE.md
  generation, page-schema behavior and optional AgentOps enums. The additive
  document_governance policy does not migrate entity types or session statuses.
- No daemon, server, Temporal, model SDK, implicit transcript ingestion or HTTP
  service added. Live Claude collaboration remains unverified after the
  configured provider returned HTTP 402; fixture/runtime evidence is separate.

## [0.6.2] - 2026-10-18

### Runtime Fixes

- Added `.alpha-wiki/run.py` and an isolated dependency environment under
  `.alpha-wiki/runtime/.venv`. Product manifests, lockfiles, and virtualenvs
  remain unchanged; fresh projects no longer get a root Python project solely
  for wiki dependencies.
- Unified generated Claude/Codex hooks, commands, skills, and CI on the launcher.
  Prepared runtimes work without `uv`; manifest changes trigger an isolated
  resync. Setup failures preserve diagnostics and return actionable repairs.
- Added `scripts.bootstrap_cli --runtime-only` for existing wikis, preserving
  schema, agent contracts, wiki files, CI settings, and hook routing.
- Fixed target-project doctor incorrectly requiring the plugin-only bootstrap
  module, and added isolated-runtime health and stale-directory hook checks.
- Made Claude graph refresh handle absolute file paths and complete the rebuild
  before returning from the hook.

### Scope And Evidence

- Added subprocess tests for fresh/brownfield lifecycle, both hook adapters,
  packaged Codex bootstrap, custom wiki directories, spaces, upgrades, inherited
  product environment settings, and a product environment without `click`.
- Schema behavior, `CLAUDE.md` generation, and existing AgentOps contracts remain
  compatible with 0.6.1. No document worker, schema migration, or new AgentOps
  fields/statuses are included in this release.
- Automated tools/hooks are verified separately from live Claude/Codex model
  sessions. See the release smoke evidence for actual validation results.

## [0.6.1] - 2026-10-15

### Changed

- Applied WF-004 and REL-003 to all 16 skills: result-first answers, targeted
  evidence, checks tied to acceptance, and release blockers backed by existing
  requirements and observed failures.
- Corrected Claude command wrappers for read-only A-G audits, conditional
  ingest/query execution, and explicitly scoped helper creation.
- Kept actual signing/authentication requirements while removing invented
  secrets, approval chains, universal strict mode, and default agent counts.
- Preserved reviewed document bytes and SHA when preparing a requested candidate.

### Fixed

- Codex hooks recover from stale session directories and handle runtime launch
  errors and timeouts without failing every tool call.

### Validation And Scope

- Added 12 sanitized workflow replay cases and plugin/fallback preservation tests.
- Canonical schema migration, document-worker automation, and further AgentOps
  state changes remain separate work and are not included in this patch release.
- Live Claude model replay remains unverified after an expired OAuth session;
  Claude command/skill instructions were tested through independent simulations.

## [0.6.0] - 2026-09-10

Codex parity and optional AgentOps milestone. Alpha-Wiki keeps the same
markdown-first lifecycle while adding one namespaced Codex plugin surface,
project hooks, native subagent guidance, and an opt-in execution control layer.

### Codex adaptation

- Added a native Codex plugin manifest, namespaced `$alpha-wiki:*` workflows, and a personal marketplace install/upgrade path.
- Made the namespaced plugin the default Codex surface; standalone fallback skills are opt-in and managed duplicates can be removed safely from `~/.agents/skills`.
- Excluded Claude `commands/` from the Codex package so Codex does not auto-migrate them into duplicate skill entries.
- Added generated `AGENTS.md`, project `.codex/hooks.json`, and a Codex hook adapter for context loading, graph refresh, generated-file warnings, and bounded session-end lint.
- Added `scripts.bootstrap_cli` so a plugin-driven Codex init can bootstrap a fresh target before project-local tools exist.
- Expanded `doctor` and release smoke coverage to verify the complete skill package, plugin packaging, marketplace registration, Codex project instructions, and project hooks.
- Added native `.codex/agents/*.toml` output guidance to `spawn-agent`.
- Added a native Codex subagent orchestration contract, `SubagentStart` context
  injection, pinned snapshot/evidence rules, and bounded fan-out guidance across
  every skill.
- Expanded `spawn-agent` with `create-profile`, `run-now`, and `run-parallel`
  modes without adding another command to the public skill surface.
- Verified the current local package with `202 passed`, release smoke `PASS`, and release audit `READY`.

### Optional AgentOps v0.2

- Added four opt-in workflows: `orchestrate`, `backlog`, `handoff`, and
  `release-check`, bringing the package to 12 core and 4 optional skills.
- Added namespaced Markdown entities for orchestrator, tracks, eight role
  declarations, sessions, summarized handoffs, decisions, backlog items, and
  project releases under `wiki/agentops/`.
- Added one-file-per-task backlog filtering and dependency validation, pinned
  session evidence, concise handoffs, AgentOps rollups, and deterministic
  `GREEN`/`WARNING`/`BLOCKED` project release checks.
- Kept normal Alpha-Wiki init unchanged: AgentOps is created only by explicit
  `tools.orchestrate init` or the corresponding skill workflow.

### Release hardening

- Excluded `.claude/worktrees/**` and `.codex/worktrees/**` from init source
  discovery so agent worktree mirrors do not inflate the ingest plan.
- Refreshed the repository's own scope, security memory, graph, HTML output,
  and fresh-install evidence; wiki review is `READY` with zero structural
  findings.

## [0.5.0] - 2026-07-10

Stabilization + dogfood milestone: Alpha-Wiki is now positioned for daily real-project use. No new large features; no memory-architecture redesign; no breaking changes to existing skills.

### Added

- **Warning-only scope enforcement in ingest** (`tools/ingest_pipeline.scope_warnings`): closes the v0.3 tail. `/alpha-wiki:ingest` now surfaces a non-blocking `## Scope Warnings` section when a source matches an out-of-scope module recorded in the source manifest (e.g. Launchpad when scope is Web Wallet). Never blocks ingest.
- Regression guards: `tests/unit/test_ingest_scope.py` and a doc-drift guard (`test_no_stale_skill_count_or_beta_release_references`) that fails on stale "11 skills" text, a missing `audit-project` surface, or an old beta tag advertised as the latest release.

### Changed

- **README Release Status** refreshed: v0.5.0, 12-skill surface, current gates (was stale at v0.2.0-beta.1 / "129 passed"). Repositioned from "public beta" to "stable milestone for daily project use, not v1.0".
- Version bump `0.4.0` -> `0.5.0`.

### Verified (dogfood)

- Ran the read-only delivery audit against the real Zamio / ZamWallet workspace (two GitLab repos: `wallet-trade-v2`, `zamwallet-web`). Multi-repo git inventory, all 17 sections, always-present security section, and provider/business-coverage tables all rendered correctly; no target-project writes. Full suite green; release audit READY; version metadata aligned across all manifests.

## [0.4.0] - 2026-07-10

### Added

- **`/alpha-wiki:audit-project`** — a read-only delivery-readiness audit skill (the 12th) backed by `tools/project_audit.py`. It standardizes the delivery-audit process so any Claude/Codex session can start or end with an evidence-first project status report spanning git, docs, tests, deploy, security, providers, and tech debt.
- The deterministic backend guarantees report **structure and invariants**: all 17 sections in order, the exact status-label legend (🟢 🟡 ⚪ 🔴 🔵), an always-present Security Review section for software projects, provider-coverage and SDK+backend business-case tables, a read-only git inventory per repository (multi-repo aware), and `not confirmed` defaults for every unproven cell (no invented readiness or blockers).
- `docs/project-audit.md` explaining when and how to run the audit at session start/end, plus the read-only guarantee and the relationship to `receiving-code-review` (keep it separate; the audit references it, does not replace it).
- Tests: `tests/unit/test_project_audit.py` (17-section structure/order, verbatim status labels, security always present, provider/business tables, missing-evidence = `not confirmed`, multi-repo git blocks, read-only git inventory on a real temp repo, CLI).

### Changed

- Command/skill surface is now **12** (added `audit-project`): updated `release_audit` gate, marketplace description, README, CLAUDE.md, and the Codex adapter skill set.
- Version bump `0.3.0` -> `0.4.0`.

## [0.3.0] - 2026-07-10

Operational-hardening release driven by the first real-world use (Zamio / ZamWallet workspace), where `init` proposed 253 candidate files dominated by `repos/*/vendor/**` noise. No breaking changes to existing skills or wiki architecture.

### Added

- **Init source curation** (`tools/init_audit.py`): expanded default folder exclusions (`vendor`, `node_modules`, `.next`, `coverage`, `.cache`, `tmp`, `logs`, build/dist/target, and more); per-file classification into operational categories (canonical, adr, architecture, api-contract, security, release, product, impl-notes, third-party, generated, duplicate, unknown); third-party/licensing and lockfile detection; duplicate/source-of-truth resolution (prefer a repo's own `docs/` over workspace mirrors); and a focused `batch1_plan` that prefers durable memory and drops noise.
- **Scope control**: `InitScope` (active / out-of-scope / deferred / source-of-truth notes / human decisions) recorded in a restructured `raw/docs/source-manifest.md` with explicit sections, so agents don't reconstruct corpus logic from chat history.
- **Security memory** (`tools/security.py`): deterministic `scaffold_security_pages` (7 minimal, non-hallucinated placeholder pages), capture detection, and `security_release_blockers`. `/alpha-wiki:review` now reports `## Scope`, `## Security Memory`, and `## Release Readiness` (NOT READY when scope is unrecorded, security memory is incomplete, or structural errors remain).
- **Agent-start guidance**: README "Daily agent start" now lists the six questions a new agent must answer (active scope, out-of-scope, canons, frozen areas, pre-coding gates, next safe action).
- **spawn-agent contract**: generated prompts must carry active scope, out-of-scope/deferred modules, and security constraints as hard limits.
- **Tests**: `tests/unit/test_init_source_filtering.py` and `tests/unit/test_security_memory.py` (vendor exclusion, classification, duplicate/source-of-truth, scope recording, Batch 1 excludes noise, security placeholders, review security/scope sections, lint safety), plus a spawn-agent scope/security guardrail.

### Changed

- Version bump `0.2.1` -> `0.3.0`.

## [0.2.1] - 2026-07-10

### Added

- Version-drift guardrail test (`tests/unit/test_release_guardrails.py`) that fails when `plugin.json`, `marketplace.json`, and `pyproject.toml` versions disagree, or when the reinstall docs, release checklist, or the 11 expected skills go missing. Prevents the 0.1.0 stale-plugin class of bug from recurring.
- README "Daily agent start" and "Recommended lifecycle" guidance so Alpha-Wiki is used as the first context source before Claude/Codex begins coding.
- spawn-agent "Generated Agent Prompt Contract" section documenting the seven required elements of a bounded subagent prompt (scope, constraints, context, forbidden actions, gates, output format, handoff).

### Changed

- Version bump `0.2.0` -> `0.2.1` (operational-hardening release; no behavior or schema changes).

## [0.2.0] - 2026-07-10

### Fixed

- Made the clustered-lifecycle rollup integration test deterministic by pinning the rollup period to the activity window instead of depending on the wall-clock date the suite runs on.

### Changed

- Bumped plugin, marketplace, and package version to `0.2.0` so `claude plugin update` reliably detects and pulls the release. Version was stuck at `0.1.0` across 39 commits, which caused installs to serve a stale build without the `doctor`, `review`, and `rollup` skills.
- Scoped Obsidian graph colors to wiki paths and made the wiki folder the Obsidian vault root.
- Hardened static HTML export links and the release-process audit path.

## [0.1.0] - 2026-05-05

### Added

- Claude Code plugin surface with 11 operations: `init`, `doctor`, `ingest`, `query`, `lint`, `evolve`, `status`, `spawn-agent`, `render`, `review`, and `rollup`.
- Codex adapter installer that writes prefixed `$alpha-wiki-*` skills.
- Init source corpus audit that discovers existing project documents, proposes raw placement, target wiki slots, and gradual ingest batches.
- Deterministic wiki engine for markdown/frontmatter parsing, graph rebuilds, context brief generation, and open-question extraction.
- Deterministic lifecycle tools for doctor, ingest, query, lint, status, review, rollup, Mermaid/DOT graph export, static HTML export, release audit, and fresh-install smoke.
- Deterministic sanity-check tools for contracts, claims, and explicit contradictions.
- Beta hardening docs with small API, code, and feature contract examples.
- Obsidian graph semantics where colors represent node roles and clusters are formed by typed links such as `belongs_to`, `service`, `implements`, and `affects`.
- Release documentation: quickstart, platform compatibility matrix, final-release hardening plan, lifecycle automation audit, and release readiness audit.

### Release Notes

- Claude Code is the primary supported runtime.
- Codex is supported through the adapter and deterministic tools; Codex hook parity is not included.
- Gemini is not packaged or supported in this release.
- Deterministic contract/claim checks cover contract ownership/consumers, claim provenance/freshness, and explicit contradiction links. They are not semantic truth resolution.
