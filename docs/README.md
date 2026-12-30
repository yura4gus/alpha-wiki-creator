# Documentation Index

This folder contains the current Alpha-Wiki design and release package. The
active AgentOps design is the small optional control layer in ADR-007; older
standalone AgentOps/Superpowers documents are historical context.

For first-run use, start with [`quickstart.md`](quickstart.md). The `superpowers/` folder is historical design archive and future context, not part of the Alpha-Wiki beta first-run path.

## Architecture Set

- [`00-architecture.md`](00-architecture.md) — ecosystem boundaries, ownership, plugin topology, integration matrix
- [`01-alpha-wiki.md`](01-alpha-wiki.md) — Alpha-Wiki product specification and Phase 1a requirements
- [`02-agentops.md`](02-agentops.md) — historical standalone AgentOps proposal, superseded for the v0.2 control-layer scope
- [`03-superpowers-adapter.md`](03-superpowers-adapter.md) — optional Superpowers adapter contract
- [`04-state-backend-contract.md`](04-state-backend-contract.md) — state backend abstraction for AgentOps

## Execution

- [0.8.0 release scope](../CHANGELOG.md#080---2026-10-20) — GOV-004, GPH and compact engineering writing; no new AgentOps implementation
- [GOV-004 contract/schema migration](quickstart.md#contract-and-schema-migration-unreleased-gov-004) — single-contract setup from 0.8.0; existing user instructions are preserved

- [`audit-verified-inventory.md`](audit-verified-inventory.md) — Phase 0 verified repository inventory and review/rollup decision
- [`roadmap-execution.md`](roadmap-execution.md) — the only active Alpha-Wiki product roadmap and backlog
- [0.7 release execution](roadmap-execution.md#20-release-07-execution) — scoped implementation, verification and publication/install receipts
- [`implementation-plan-2026-04-30.md`](implementation-plan-2026-04-30.md) — historical plan; priorities incorporated into the canonical roadmap
- [`quickstart.md`](quickstart.md) — 10-minute install, bootstrap, ingest, query, and status path
- [`codex-adapter.md`](codex-adapter.md) — OpenAI Codex CLI install and Alpha-Wiki skill mapping
- [`examples/codex-parallel-audit-prompt.md`](examples/codex-parallel-audit-prompt.md) — bounded native Codex audit fan-out and synthesis prompt card
- [`best-practices-gap-analysis-2026-04-30.md`](best-practices-gap-analysis-2026-04-30.md) — operator and AI ergonomics gap scan
- [`karpathy-llm-wiki-compliance-audit-2026-05-01.md`](karpathy-llm-wiki-compliance-audit-2026-05-01.md) — Phase 0 audit against the Karpathy LLM-Wiki core
- [`final-release-hardening-plan.md`](final-release-hardening-plan.md) — consolidated key improvements required for final release
- [`alpha-wiki-lifecycle-automation-audit-2026-05-01.md`](alpha-wiki-lifecycle-automation-audit-2026-05-01.md) — end-to-end lifecycle automation and closure audit
- [`platform-compatibility-matrix.md`](platform-compatibility-matrix.md) — Claude/Codex/Gemini support matrix and release language
- [`final-release-readiness-audit-2026-05-04.md`](final-release-readiness-audit-2026-05-04.md) — deterministic final-release readiness audit and blocking gaps
- [`release-smoke-2026-05-05.md`](release-smoke-2026-05-05.md) — fresh-project Claude/Codex release smoke evidence
- [`generated-artifacts-policy.md`](generated-artifacts-policy.md) — tracked/generated graph and HTML snapshot policy
- [`docs-publishing.md`](docs-publishing.md) — GitHub Pages deployment and generated HTML publishing note
- [`examples/`](examples/) — small API, code, and feature contract examples

## Operations

- [`operations/STARTUP.md`](operations/STARTUP.md) — startup reading order and read-only preflight
- [`operations/RUNTIME_REGISTRY.md`](operations/RUNTIME_REGISTRY.md) — services, endpoints, versions, verification commands
- [`operations/ACTIVE_PROJECTS.md`](operations/ACTIVE_PROJECTS.md) — projects, repositories, baselines, backlogs
- [`operations/ENGINEERING_BACKLOG.md`](operations/ENGINEERING_BACKLOG.md) — AW/CG backlog and product programs
- [`operations/READINESS_GATES.md`](operations/READINESS_GATES.md) — operational readiness, G01–G15 gate ledger, exceptions
- [`operations/CODE_INTELLIGENCE.md`](operations/CODE_INTELLIGENCE.md) — Native / SCIP / SpannerCG capabilities and limits
- [`operations/EVIDENCE_INDEX.json`](operations/EVIDENCE_INDEX.json) — evidence references, SHAs, MRs, pipelines
- [`operations/BENCHMARK_PROTOCOL.md`](operations/BENCHMARK_PROTOCOL.md) — real engineering benchmark protocol and metrics
- [`operations/CONTROL_CENTER.md`](operations/CONTROL_CENTER.md) — AlphaDev V1 X-Plan Native control plane + AlphaDev Analytics plan
- [`operations/QUALITY_METRICS.md`](operations/QUALITY_METRICS.md) — Quality First weights, metrics and verdict contract
- [`operations/LONGITUDINAL_BENCHMARK.md`](operations/LONGITUDINAL_BENCHMARK.md) — multi-session quality benchmark protocol
- [`architecture/V8-AGENT-ENGINEERING-STANDARD.md`](architecture/V8-AGENT-ENGINEERING-STANDARD.md) — AlphaDev V8 L1/L2/L3 role library, teams, model policy, lifecycle and separation of duties

## ADRs

- [`ADR-001-alpha-wiki-agentops-boundary.md`](ADR-001-alpha-wiki-agentops-boundary.md)
- [`ADR-002-superpowers-adapter-not-fork.md`](ADR-002-superpowers-adapter-not-fork.md)
- [`ADR-003-no-embeddings-mvp.md`](ADR-003-no-embeddings-mvp.md)
- [`ADR-004-state-backend-abstraction.md`](ADR-004-state-backend-abstraction.md)
- [`ADR-005-marketplace-topology-deferred.md`](ADR-005-marketplace-topology-deferred.md)
- [`ADR-006-spawn-agent-boundary.md`](ADR-006-spawn-agent-boundary.md)
- [`ADR-007-optional-agentops-control-layer.md`](ADR-007-optional-agentops-control-layer.md) — active optional AgentOps boundary

## Supporting Material

- [`_references.md`](_references.md) — source links and references for the design package
- [`files.zip`](files.zip) — original uploaded document bundle kept as historical source material; it is release noise and can be removed in a later cleanup if no longer needed
- [`superpowers/`](superpowers/) — archived earlier design and implementation-plan materials, not first-run docs
