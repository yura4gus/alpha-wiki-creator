---
source_files:
- references/hooks-design.md
- docs/alphawiki-openflowkit-v1/SPEC.md
- docs/alphawiki-openflowkit-v1/architecture/document-maintenance-contract.ofk
- docs/quickstart.md
- tools/document_maintenance.py
- scripts/openflowkit_pilot.py
- scripts/harness2_alpha_wiki.py
- references/agentops-control-layer.md
- skills/doctor/SKILL.md
- skills/orchestrate/SKILL.md
---
# Alpha-Wiki Product Roadmap And Backlog

Status: canonical development roadmap

Updated: 2026-12-28

Alpha-Wiki is repo-native Markdown memory for AI agents and teams. This file is
the single maintained roadmap and backlog for the Alpha-Wiki product. Dated
plans, audits, case logs, and research notes are evidence for this roadmap, not
competing execution plans.

The [current integration wave](#xplan-harness-alpha-wiki) covers xPlan,
Harness², and Claude hook reliability. The [architecture pilot](#openflowkit-pilot)
adds source-pinned discovery, Canvas, and drift checks.

## 1. Product Boundary

Alpha-Wiki core remains deliberately small:

```text
repository sources
-> maintained Markdown memory
-> deterministic lifecycle tools
-> agent-readable context
-> human-readable docs and lightweight graph
```

Core scope:

- install, init, doctor, ingest, query, lint, status, review, rollup, and render;
- product, architecture, feature, API, code, integration, decision, risk, and
  release memory;
- Claude Code and Codex adapters;
- deterministic graph, HTML, contract, provenance, release, and document checks;
- an optional lightweight AgentOps namespace that is never required for first
  value.

Not core scope:

- RAG, embeddings, SaaS UI, remote control plane, or enterprise workflow engine;
- automatic owner approval, ratification, merge, runtime, staging, or production
  authorization;
- a second issue tracker or a full copy of Spec Kit artifacts;
- a large standalone AgentOps product, universal team-role catalog, or mandatory
  multi-agent execution.

## 2. Authority And Planning Rules

1. `wiki/specs/alpha-wiki-product-spec.md` defines product behavior.
2. This file defines priority, dependency order, and task state.
3. `wiki/log.md` records accepted changes to canonical documents.
4. `CHANGELOG.md` records package and release changes.
5. Dated plans and audits provide evidence. They do not override this roadmap.
6. Source code and tests prove observed behavior. Accepted contracts define
   intended behavior. Wiki pages orient the agent but do not manufacture owner
   decisions or runtime evidence.
7. Update an existing canonical document before creating another one.
8. Use `wiki/agentops/` backlog entities only for an explicitly activated,
   multi-track execution wave. Planning alone stays in this file.

### Engineering Delivery Ownership

The R4 request consolidates earlier R2/R3 work here, not in another plan. The
goal is verified user outcomes; Alpha-Wiki observes and reconciles existing
engineering systems rather than replacing them.

| Concern | Authoritative source |
|---|---|
| Product intent and accepted decisions | Existing canonical specifications and ADRs. |
| Priorities, dependencies, execution state | This roadmap, or the observed project's existing tracker. |
| HTTP/event/data interfaces | Versioned contract or generation source in its owning repository. |
| Configuration and deployment intent | Application schema or existing infrastructure/GitOps repository. |
| Implementation and quality | Exact code snapshot, applicable tests, independent review, CI. |
| What actually runs | Identified build/deployment plus runtime and business-scenario observations. |
| Maintained memory and package history | Wiki journal; package changelog, tags and releases respectively. |

YAML is a serialization format, not an authority class. Discover OpenAPI,
JSON Schema/config, AsyncAPI/events, GraphQL/Protobuf, and Helm/GitOps by their
actual purpose. Reuse the owning toolchain and accepted format/version. Review
compatibility against an identified accepted revision before testing actual
consumers. Existing `tools/contracts_check.py` checks wiki structure; it does
not validate HTTP implementations or resolve semantic truth.

Use `references/concept.md` (Delivery Evidence And Contract Ownership) for the
shared Claude/Codex evidence contract. No mandatory provider split, new service,
tracker, approval chain, schema migration, or deployment follows from R4.

### Shortest Sufficient Path To Release

Choose the smallest complete change that meets the requested outcome. Reuse
existing tools and configuration. Add a mode, dependency, provider, service,
configuration option, or approval step only when the task or existing project
contract requires it.

Use these release rules:

1. State the release scope and required outcome before selecting checks.
2. Check the changed behavior and affected shared paths. A documentation edit
   needs document/link checks; a runtime or packaging change needs the relevant
   executable lifecycle and release checks. Reuse current results against the
   same unchanged inputs; rerun after relevant changes or new failure evidence.
3. For Alpha-Wiki package publication, the minimal evidence is a reviewable
   change, aligned version/changelog, relevant passing tests and smoke, the
   existing package audit, and verification that public installation uses the
   published source. Existing branch protection and repository rules still apply.
4. Treat static docs deployment as a separate outcome. A Pages outage blocks
   docs deployment; it blocks package publication only when the task or an
   existing project rule explicitly requires that dependency.
5. Label a release blocker only when an applicable mandatory step is prevented.
   Give its requirement source, failure evidence, affected step, and smallest
   corrective action. Use a command error, path, or existing CI link; do not add
   another report template or receipt service. Unchecked behavior is unverified,
   not proof of failure.
6. Do not invent signing keys, certificates, tokens, new secrets, extra votes,
   security ceremonies, or approval chains. Use existing authentication and
   publishing mechanisms. Diagnose actual permission errors without exposing
   secret values. If signing is already required, cite the existing requirement.
7. Cosmetic changes, speculative hardening, optional integrations, new config
   systems, and extra dashboards stay outside the current release scope unless
   they resolve an observed acceptance failure.
8. Continue independent work when one external action is unavailable. Existing
   user authorization carries across steps; request only a missing decision that
   materially changes scope or authority.
9. Stop when the applicable acceptance checks pass. Report the result, decisive
   evidence, and any remaining required action briefly.

### Caveman Research And Adoption

Reviewed on 2026-10-15 at upstream commit
`d262ab3882952a59312ff3537cd86d894523c5ab`.

Adopt three practices in existing Alpha-Wiki skills:

- Lead with the result, use the user's language, and remove repeated narrative.
  Preserve exact commands, paths, numbers, errors, negation, and evidence limits.
- Read relevant sections and summarize noisy output while retaining access to
  originals. A summary must preserve the exit code, failures, skipped checks,
  and decisive diagnostics; reopen the original when needed.
- Reuse current verification and stop after the required outcome is proven.
  Do not extend a completed fix with unrelated cleanup or speculative controls.

Canonical specifications, contracts, and source evidence retain complete,
readable language. Reduced token count is a hypothesis to measure against normal
concise operation; upstream savings are not Alpha-Wiki measurements.

The current upstream repository also includes proxy, cloud, routing, and output
compression components. This plan adopts writing and execution practices only.
It does not install those components, add accounts/secrets, or introduce a new
runtime dependency. Existing `doctor`, lint, and release tools remain the
execution path. Any later code reuse must respect the upstream license.

Sources: [Caveman README](https://github.com/juliusbrussee/caveman/blob/d262ab3882952a59312ff3537cd86d894523c5ab/README.md),
[voice rules](https://github.com/juliusbrussee/caveman/blob/d262ab3882952a59312ff3537cd86d894523c5ab/skills/caveman/SKILL.md),
[lean-build](https://github.com/juliusbrussee/caveman/blob/d262ab3882952a59312ff3537cd86d894523c5ab/skills/lean-build/SKILL.md),
[verify-and-stop](https://github.com/juliusbrussee/caveman/blob/d262ab3882952a59312ff3537cd86d894523c5ab/skills/verify-and-stop/SKILL.md).

## 3. Standard Backlog Model

### Priority

| Priority | Meaning |
|---|---|
| P0 | Blocks the next maintenance release or can make normal use unsafe. |
| P1 | Required for a credible v1.0 candidate or for reliable real-project use. |
| P2 | Valuable after pilots; must not delay the current release. |
| P3 | Research candidate with no delivery commitment. |

### Status

| Status | Meaning |
|---|---|
| DONE | Acceptance verified for the stated task scope; publication is required only for a publication task. |
| IN_REVIEW | Implemented locally or partially, but not yet accepted/published. |
| READY | Agreed and sufficiently specified to execute. |
| BLOCKED | Cannot progress without a named external action or accepted dependency. |
| CANDIDATE | Useful proposal; needs evidence or a scope decision before execution. |
| DEFERRED | Explicitly outside the current delivery horizon. |
| REJECTED | Conflicts with the product boundary or duplicates another system. |

### Required Task Fields

Every executable task must have:

- stable ID and domain;
- user or product outcome;
- bounded scope and explicit non-scope;
- implementation subtasks;
- acceptance criteria;
- verification evidence;
- dependencies and owner;
- priority, status, and release target.
- required final environment and evidence level; actual demonstrated level and
  earliest unmet applicable transition.

An implementation, a passing import, `--help`, a CI badge, a wiki status, and an
owner vote are different evidence types. None substitutes for another.

Keep task status separate from delivery evidence. L1 SPEC_READY, L2
CODE_VERIFIED, L3 INTEGRATION_VERIFIED, L4 MERGED_BUILD, L5 DEPLOYED_VERIFIED,
and L6 PROD_ACCEPTED use the definitions in `references/concept.md`. A local
document pilot can close at L2; a production feature requiring a live business
journey cannot close at L2 or from a health probe alone. Record NOT_APPLICABLE
for irrelevant stages, UNVERIFIED for unchecked behavior, and FAILED for an
observed failed check. BLOCKED additionally needs the mandatory gate, failure
evidence, impact, owner, minimum fix and clearing condition. These labels do
not migrate existing task enums or optional AgentOps statuses.

## 4. Consolidated Decision Ledger

| Topic | State | Consolidated decision |
|---|---|---|
| Repo-native Markdown memory | ACCEPTED | Plain files remain the primary memory and review surface. |
| Karpathy core operations | ACCEPTED | `ingest`, `query`, and `lint` remain the conceptual center. |
| Graph semantics | ACCEPTED | Typed links form clusters; color labels node role, not cluster membership. |
| Canonical document lifecycle | IN_REVIEW | Finite canon, one ownership parent, separate evidence/candidates/projections; local worker plans source deltas, applies reviewed edits, preserves normative sections during compaction, journals and checkpoints. Not published in 0.6.2. |
| Claude and Codex | ACCEPTED | Both are supported; platform differences must remain explicit. |
| Agent task priority | ACCEPTED | The requested deliverable overrides generic skill choreography. A skill mention does not imply fan-out. |
| Concise communication | ACCEPTED | Result first, exact technical facts, bounded context, and a short verification result. Apply through WF-004; token savings remain unmeasured. |
| Proportionate release checks | ACCEPTED | Use applicable existing requirements, prove blockers, and stop after sufficient verification. Do not invent signing, secrets, approvals, or speculative release gates. Implement alignment through REL-003. |
| Wiki authority | ACCEPTED | Wiki is orientation and maintained memory; exact source, Git snapshot, runtime, and owner authority outrank stale summaries. |
| Native subagents | ACCEPTED | Use only for independent material scopes with a pinned snapshot, bounded permissions, one writer, and controller synthesis. |
| Model routing | CANDIDATE | Lower-cost models may handle narrow mechanical/read-heavy work when the runtime supports explicit selection; decisive security, authority, and release judgments stay with the controller. |
| Optional AgentOps | ACCEPTED | Keep the lightweight namespaced control layer optional and outside first-run. |
| Standalone enterprise AgentOps | REJECTED | The old multi-repo, many-role product plan is not the Alpha-Wiki roadmap. |
| Spec Kit source adapter | CANDIDATE | Consider a read-only source adapter after the maintenance release and real-project pilots. |
| Spec Kit workflow clone | REJECTED | Do not reproduce specify/plan/tasks/implement/converge inside Alpha-Wiki. |
| Semantic search / embeddings | DEFERRED | Revisit only after file search and optional BM25 fail at measured scale. |
| Hosted/SaaS product | REJECTED for current scope | No evidence justifies moving the memory source of truth out of the repo. |

## 5. Observations Converted Into Requirements

| Observation | Product requirement | Backlog link |
|---|---|---|
| A bare `spawn-agent` mention caused premature parallel wiki review. | Delegation requires explicit mode plus independent scope; the controller continues the user's main deliverable. | WF-001 |
| Helpers found useful facts but delayed the primary task. | Fan-out is optional optimization, not a mandatory phase; wait only when the next decision needs the result. | WF-001, WF-003 |
| A stale wiki page can conflict with exact versioned sources. | Expose the gap and provenance; never stop the task merely to make wiki and source agree. | EVI-001 |
| Existing target repos may not contain `click`, Jinja2, or PyYAML. | Alpha-Wiki tools run from one declared runtime without modifying target dependencies. | RUN-001 |
| In-process smoke and `--help` did not prove target execution. | Release smoke must use separate processes and brownfield dependency fixtures. | QA-002 |
| Generic 17-section audit output conflicted with a requested A-G report. | User output contract and strict read-only permissions override a default report skeleton. | WF-002 |
| Untracked or missing sources were treated too confidently. | Attribute every snapshot to a repository and label unversioned material as candidate/unknown. | EVI-002 |
| CI, owner acceptance, merge, runtime, and production were conflated. | Store and report these gates separately. | EVI-001 |
| Session-end hooks appended technical heartbeat noise. | Hooks report maintenance gaps; only meaningful document changes enter the global log. | DOC-001 |
| Dated plans accumulated and competed for priority. | One canonical roadmap; supporting documents are labelled historical, research, or case evidence. | GOV-002 |
| Repeated narrative and broad output can consume context without improving the result. | Result-first answers, targeted reads, source-preserving output summaries, and a clear stop condition. | WF-004 |
| Speculative hardening can grow a release into extra config, secrets, signatures, and approvals. | Every mandatory release condition must trace to the task, existing repository rules, or an observed failure of a required step. | REL-003 |

## 6. Domain Map

| Domain | Prefix | Outcome | Current focus |
|---|---|---|---|
| Governance and scope | GOV | One product boundary, roadmap, and canonical document set. | Reconcile the dirty baseline and retire competing priority claims. |
| Runtime and installation | RUN | Tools start reliably without contaminating target dependencies. | Dependency-aware launcher and executable diagnostics. |
| Document and memory lifecycle | DOC | Memory stays compact, current, traceable, and non-duplicative. | Accept and publish document worker behavior. |
| Agent workflow | WF | Agents follow the task, use context efficiently, and delegate only when useful. | Task-first skill contracts and adaptive output. |
| Evidence and trust | EVI | Statuses and claims remain source-backed and authority-aware. | Gate vocabulary, provenance, freshness, unknowns. |
| Graph and presentation | GPH | Humans and agents can orient quickly without graph complexity. | Real-project cluster QA and artifact consistency. |
| Quality and pilots | QA | Release claims are backed by isolated and real-project evidence. | Case replays, subprocess smoke, 15-minute pilot. |
| Packaging and release | REL | Public source, tag, installed plugin, docs, and tested SHA agree. | Compatible maintenance release. |
| Upgrade safety | UPG | Updates preserve user-owned files and expose active version/path. | Managed-file inspection and repeatability. |
| Optional integrations | INT | External processes contribute sources without taking over Alpha-Wiki. | Spec Kit adapter decision after pilots. |
| Optional AgentOps | AOP | Multi-track execution state remains bounded and optional. | Compatibility/status hardening only. |

## 7. Delivery Waves

```text
Wave 0: reconcile baseline and canonical plan
  -> Wave 1: runtime + task-first behavior + evidence fixes
  -> Wave 2: isolated proof + public maintenance release
  -> Wave 3: real-project pilots and v1.0 quality
  -> Wave 4: optional integrations selected from evidence
```

No Wave 3 or Wave 4 item may become a maintenance-release blocker unless a
pilot exposes a data-loss, security, install, or core lifecycle failure.

## 8. Wave 0 - Baseline And Governance

| ID | P | Status | Outcome | Subtasks | Acceptance / evidence | Depends |
|---|---|---|---|---|---|---|
| GOV-001 | P0 | DONE | Isolate a reviewable 0.7 delivery boundary. | Candidate codex/release-0.7.0 starts at published 36df49e; both worker modules, additive governance, ingest recovery, read-only reports and necessary adapters/tests are included. | Local L2: 288 tests, smoke/audit and archive checks pass. All 380 preserved primary files are unchanged. Entity schema, AgentOps and runtime-only upgrade remain compatible; see section 20. | None |
| GOV-002 | P0 | IN_REVIEW | Make this file the only active roadmap. | Replace legacy mixed Alpha-Wiki/AgentOps phases; update docs index and product links; mark dated plans as supporting evidence; keep rejected work out of active tasks. | Document worker passes; docs index names one canonical roadmap; no second active priority list. | GOV-001 for commit |
| DOC-001 | P0 | IN_REVIEW | Enforce finite canonical documents and bidirectional change records. | Fix NUL-delimited Git paths and custom wiki/index slugs; validate record/check, explicit registration, ownership hierarchy, and meaningful journal records. | Regression tests and cross-platform lifecycle must pass on the current implementation. Existing broad worktree remains unpublished; no new release authorized by this task. | GOV-001 |
| GOV-003 | P1 | READY | Define idea-to-task promotion without document proliferation. | Keep hypotheses in this roadmap; require owner/outcome/acceptance/dependency before READY; create AgentOps task files only for an activated wave. | No one-file-per-idea backlog; active wave can be projected deterministically when needed. | GOV-002 |
| OPS-001 | P0 | IN_REVIEW | Attribute hosted CI and Pages correctly. | New 12fd58d plugin-ci run 39271869745 and docs-pages 39271869737 failed before execution. Check annotation confirms GitHub account billing lock; main is unprotected. | Hosted results are not green. Existing local/package publication succeeded independently under actual branch rules. Owner must restore GitHub Actions billing to rerun hosted CI/docs deployment. | GOV-001 |
| GOV-004 | P1 | DONE | Finish the single-contract/config-schema migration. | Published in v0.8.0 at 7854cb5: one maintained AGENTS.md, a native Claude import adapter, config-backed type evolution and preservation of existing user files. | Clean public checkout: 354 tests, smoke PASS, audit READY; installed Codex package verified. See sections 22 and 26 for native discovery, Claude startup limitation and release evidence. No new AgentOps behavior is included. | Published 0.7.1 base |

## 9. Wave 1 - Runtime, Workflow, And Trust

### Runtime And Installation

| ID | P | Status | Outcome | Subtasks | Acceptance / evidence | Depends |
|---|---|---|---|---|---|---|
| RUN-001 | P0 | DONE | One dependency-aware launcher for project tools. | Published separately as 0.6.2 at 36df49e; remote main verified at that SHA on 2026-10-18. This dirty primary checkout remains on 0.6.1 plus pending work; do not confuse it with the released tree. | Release-specific public/install proof belongs to 0.6.2. The document worker and pending schema/AgentOps work were excluded. | GOV-001 |
| RUN-002 | P0 | DONE | Keep selected 0.7 hooks operational through runtime changes. | Retained stale-cwd behavior and runtime-only upgrade; actual fresh/brownfield hooks pass. Restored four already-configured but absent primary Claude scripts from published assets without overwriting settings. | Primary doctor: 27 pass, 1 optional workflow warning, 0 fail; SessionEnd exits 0. Runtime-only repair of missing configured scripts remains a measured follow-on under UPG-001. | RUN-001 |
| RUN-003 | P1 | CANDIDATE | Machine-readable runtime and capability inspection. | Report package version, runtime path, active skill surface, config, hooks, managed files, and supported features through existing doctor/install interfaces. | JSON or structured output is stable and does not add a broad management command family. | RUN-001 |

### Task-First Agent Workflow

| ID | P | Status | Outcome | Subtasks | Acceptance / evidence | Depends |
|---|---|---|---|---|---|---|
| WF-001 | P0 | READY | Skills assist the task instead of replacing it with wiki work. | Remove conflicting default modes/counts; bare skill mention does not imply fan-out; stale wiki becomes a gap; controller continues independent work. | Ratification replay starts candidate/source work and does not launch unsolicited parallel wiki audits. | GOV-001 |
| WF-002 | P1 | IN_REVIEW | Audit and review adapt to the user's output and write contract. | Added explicit status/review `--read-only`, fresh in-memory counts, no `--out`, and prepared-runtime/bytecode guidance for both platforms. | Local no-write regressions cover missing/stale graph and CLI subprocesses. Full A-G model replay remains unverified; required L2. | WF-001 |
| WF-003 | P1 | READY | Native subagents are economical, bounded, and reusable. | Pin one snapshot per repo; label repository on every receipt; avoid repeated remote polling; reuse coherent workers; choose model only after scope; controller verifies decisive evidence. | One-worker, explicit parallel, stale snapshot, partial result, and unavailable worker cases pass. | WF-001, EVI-002 |
| WF-004 | P1 | DONE | Keep communication and context proportional to the task. | Published in v0.6.1 at 89f77f2: 16 skills, shared references, generated contract, and affected Claude wrappers. | Public clone: 204 tests, smoke PASS, audit READY; installed Codex 0.6.1 skill copies matched release. Token savings unmeasured; live Claude model replay remains unverified after OAuth expiry. | Broader dispatch cases remain under WF-001 |

### Evidence And Status

| ID | P | Status | Outcome | Subtasks | Acceptance / evidence | Depends |
|---|---|---|---|---|---|---|
| EVI-001 | P0 | IN_REVIEW | Separate execution progress from acceptance and release authority. | Shared evidence levels L1-L6 and scope-specific DoD accepted in product/concept/roadmap; distinguish UNKNOWN/UNVERIFIED/FAILED from real blockers. Optional AgentOps migrations remain separate. | Required L2 for instruction replays. No production or owner acceptance inferred from local checks. Broad model replay remains unverified. | GOV-001 |
| EVI-002 | P1 | IN_REVIEW | Every delivery conclusion has attributable provenance. | Shared contract identifies repository, SHA/worktree, source/generator, consumers, accepted prior revision, compatibility, checks, time, and applicable artifact/environment/runtime. | Local repository/remote and GitLab access inspected; multi-repo A-G replay still unverified. Required L2 for evidence extraction, not L6 deployment. | EVI-001 |
| EVI-003 | P1 | CANDIDATE | Surface memory quality without semantic overclaims. | Consolidate provenance, freshness, open-question owner/timebox, source drift, and contract links in status/review. | Deterministic fields only; reports explain limits and do not claim semantic truth resolution. | EVI-001, pilots |

## 10. Wave 2 - Integrated Proof And Maintenance Release

| ID | P | Status | Outcome | Subtasks | Acceptance / evidence | Depends |
|---|---|---|---|---|---|---|
| QA-001 | P0 | IN_REVIEW | Replay task, permission and evidence failures. | Twelve held-out native Codex response replays were compared with existing expectations; all matched. Backend no-write/recovery/upgrade tests pass in subprocesses. | L2 for observed Codex responses and deterministic backends only. Real external operations were not executed by the replay; live Claude remains under WF-003.1. | RUN-001, WF-001, EVI-001 |
| QA-002 | P0 | DONE | Verify selected 0.7 fresh/brownfield lifecycle in separate processes. | Clean public clone at 12fd58d: 288 passed in 66.07s; four isolated Claude/Codex scenarios cover runtime, maintenance, hooks, graphs/HTML and product environment preservation. | Local/runtime L2 plus published-source verification accepted for this release. External-corpus and production integration remain outside scope. | RUN-001, DOC-001 scoped 0.7 implementation |
| QA-003 | P1 | READY | Prove graph and HTML remain useful on real data. | Mixed-role cluster snapshot; orphan detection; relative HTML links; source-owned service/module/feature/contract grouping; Obsidian vault instructions. | Deterministic graph agrees with frontmatter; no color-only clustering or graph-root confusion. | QA-002 |
| REL-001 | P0 | DONE | Publish the accepted 0.7 package. | Source commit 12fd58df2043ecccca8f7553c9c6dbe32e7299a4 pushed normally to GitHub main; annotated v0.7.0 and public release/source artifact published. | L4 package evidence: clean public clone 288 tests, smoke PASS, audit READY; artifact uploaded and public source/install verified. Hosted CI billing failure remains separately reported. | GOV-001, scoped QA-001/QA-002, actual repository rules |
| REL-002 | P0 | DONE | Verify public 0.7 installation and active Codex discovery. | Codex installed 0.7.0+codex.local-20261019144933, enabled, one 16-skill surface; fresh CLI session read the new ingest skill. Claude package updated 0.5.0 to 0.7.0; its existing disabled preference was preserved. | Installed files match public 12fd58d. Both adapters pass fresh/brownfield runtime fixtures. This is not a live Claude model-cycle claim; existing desktop sessions still require restart. | REL-001 |
| REL-003 | P1 | DONE | Align release guidance with the shortest sufficient path. | Published in v0.6.1 at 89f77f2; actual signing/auth requirements remain applicable, optional findings retain their scope. | Public clone and Codex installation verified; backend verdicts retained. CI/Pages jobs for that SHA did not start because GitHub reported a billing lock; live Claude model replay was not verified. | None |

## 11. Wave 3 - Pilots And v1.0 Quality

| ID | P | Status | Outcome | Acceptance trigger | Depends |
|---|---|---|---|---|---|
| PILOT-001 | P1 | READY | Measure first useful memory on one greenfield and one brownfield project. | Both reach install -> init -> doctor -> ingest one source -> query -> status -> HTML in under 15 minutes or produce classified friction. | REL-002 |
| PILOT-002 | P1 | READY | Measure agent onboarding quality. | New agent answers purpose, scope, modules, contracts, risks, forbidden changes, status, and next action with citations and bounded context. | PILOT-001 |
| DOC-002 | P1 | IN_REVIEW | Maintain source-bound documents incrementally and compact redundant prose without erasing evidence. | Local plan/apply, bounded batches, source/config/document hashes, cooperative writer lock, resumable transactions, no-op checkpoints, four-layer guidance, and source drift notices. Verify unit regressions, fresh/brownfield Claude/Codex subprocess flows, and a self-pilot. The large screenshot corpus remains uninspected; external-corpus compaction is unverified. | DOC-001, RUN-001; external pilot before wider rollout |
| DOC-002.1 | P1 | DONE | Prove a closed-loop local worker job on the existing retrieval/health domain. | Pilot A closed by the Codex controller on 2026-10-19 at L2: three source-bound pages reviewed/applied/journaled, graph reconciled, cited retrieval and zero-job/no-op verified. Recovery/compaction/stale-input tests and four isolated platform/runtime scenarios pass. See section 18 for evidence and limits; live Claude remains a separate Pilot C failure. | Local acceptance only; DOC-002, publication and external-corpus acceptance are not implied |
| DOC-002.2 | P1 | DONE | Reconcile ingest memory without expanding the canonical set. | Source-reviewed existing ingest page applied through pinned worker transactions; per-page recovery, portable bindings, reimport identity and controller acceptance are documented. | Local L2: cited retrieval, governance/lint and no-op pass; selected plan has zero jobs. Four bound pages are current, 34 inventory documents remain unchecked. | DOC-002.1 |
| EVI-002.1 | P1 | IN_REVIEW | Trace one real interface from requirement through executing implementation. | Pilot B uses this repository, as selected by the user. Inspect real contracts and reuse validators; verify an existing CLI operation locally. No HTTP service or OpenAPI source exists here, so HTTP/deployed conformance is NOT_APPLICABLE to this scope, not manufactured proof. Required L2 for local CLI behavior; real HTTP L3+ requires a service-bearing scope. | EVI-001, EVI-002 |
| WF-003.1 | P1 | BLOCKED | Prove one bounded live Claude/Codex implementation and review cycle. | Pilot C's actual Claude call failed on 2026-10-19: `API Error: 402 insufficient balance, please top up at /panel`. Existing CLI authentication was inspected; no source proposal was produced. Required live writer step cannot run through the configured provider. Operator restores existing provider access, then controller retries the same bounded test task. Required L2; all local work continues independently. | WF-003, QA-002; configured Claude provider must accept the live request |
| DOC-003 | P2 | CANDIDATE | Catch up registered maintenance scopes without idle model calls. | Pilot D: reuse hook/source-drift primitives; inspect missed events, multiple worktrees, interruption/recovery, and idle NO_CHANGE. Current worker is request-driven, not a session-discovery daemon. Add only minimal local recoverable state after an observed need; no server or Temporal. | DOC-002, scoped pilot authorization |
| EVI-004 | P1 | CANDIDATE | Add alias/glossary support only for observed rename/synonym failures. | At least two pilot failures come from unresolved aliases; deterministic lookup solves them. | PILOT-002 |
| EVI-005 | P2 | CANDIDATE | Add small/medium/large context profiles. | Measured context cost or truncation harms onboarding; profiles preserve answer quality. | PILOT-002 |
| UPG-001 | P1 | DONE | Recover missing configured hooks without overwriting user hooks. | Published 0.7.1 at 45b590c from the isolated codex/upg-001-hook-recovery branch; existing hooks are not overwritten and unchanged runtime files are not rewritten. | Clean public clone: 309 tests, smoke PASS, audit READY; downloaded source checksum verified. Installed/enabled Codex 0.7.1+codex.local-20261019163734 has 16 skills and matching runtime assets. Broader modified-managed-tool detection remains outside this bounded acceptance. See section 21. | RUN-001, REL-002 |
| GPH-001 | P1 | IN_REVIEW | Close remaining graph quality gaps from real projects. | Local folder-navigation slice GPH-001.1 is implemented separately below. Mixed-color export regressions pass; broader real-project layout/readability acceptance is still pending. | PILOT-001 |
| GPH-001.1 | P1 | DONE | Formalize folder navigation without weakening entity checks. | Published in v0.8.0 at 7854cb5: keep _index.md searchable/linkable/exported, require title/unique slug, preserve entity/link/dependency validation, and resolve vault-relative catalog paths to stable graph identities. | Clean public checkout: 354 tests; release/install evidence in section 26. Broader visual evidence is separate in section 24. | GOV-004 |
| GPH-001.2 | P1 | DONE | Verify real graph rendering and correct observed export defects. | Published in v0.8.0 at 7854cb5: repair Mermaid arrows, group explicit ownership under services or standalone modules, and align security-document colors. | Clean public checkout: 354 tests. Real Mermaid/Graphviz pilot retains 31 nodes/57 edges; desktop/mobile HTML links pass; see sections 24 and 26. No live Obsidian UI or external-project acceptance is implied. | GOV-004, GPH-001.1 |
| V1-001 | P1 | READY | Decide v1.0 from evidence, not feature count. | Two pilots pass core journey; release/install receipts are repeatable; docs are honest; no open P0. | All Wave 3 P1 required items |

## 12. Wave 4 - Optional Integrations

| ID | P | Status | Outcome | Start condition | Non-scope |
|---|---|---|---|---|---|
| INT-001 | P2 | CANDIDATE | Detect `.specify/` and `specs/` as an external source family. | Maintenance release stable plus one real project using both products. | Never edit Spec Kit sources or mirror every task. |
| INT-002 | P2 | CANDIDATE | Project one active feature into concise linked memory. | INT-001 proves source versions/digests and idempotency. | No Spec Kit workflow engine inside Alpha-Wiki. |
| INT-003 | P3 | DEFERRED | Optional explicit Spec Kit sync extension. | Two successful combined pilots and demonstrated demand. | No silent writes or mandatory AgentOps. |
| AOP-001 | P2 | CANDIDATE | Harden optional AgentOps status/evidence compatibility. | A real multi-track Alpha-Wiki project uses the namespace. | Not part of first-run or core v1.0 gate. |
| AOP-002 | P3 | DEFERRED | Additional orchestration roles/templates. | Repeated real demand that native subagents plus current control layer cannot meet. | No universal nine-role team by default. |

## 13. Hypothesis Ledger

| ID | Hypothesis | Validation | Decision rule | State |
|---|---|---|---|---|
| H-001 | Task-first skill contracts reduce detours and total context. | Replay the ratification, Work 3, and A-G audit cases; compare tool calls, elapsed steps, and deliverable fidelity. | Adopt if correctness is retained with fewer irrelevant reads/fan-outs. | testing planned |
| H-002 | A deterministic document worker prevents standards drift without process overhead. | Run in fresh/brownfield pilots; measure false positives and extra operator steps. | Keep blocking pre-commit/CI only if false positives stay low and recovery is clear. | local implementation |
| H-003 | Explicit provenance/freshness fields improve trust more than semantic contradiction tooling. | Ask agents to resolve stale/conflicting cases with and without fields. | Promote EVI-003 if answers become more accurate and source-backed. | candidate |
| H-004 | Lower-cost subagents reduce cost for bounded work without weakening decisions. | Use only runtime-supported explicit model selection on extraction/comparison fixtures; controller verifies outputs. | Document profiles only if quality and savings are measurable. | candidate |
| H-005 | Context budget profiles improve multi-agent onboarding. | Measure token use, truncation, and answer completeness on pilot wikis. | Implement EVI-005 only after observed need. | candidate |
| H-006 | A read-only Spec Kit adapter reduces duplicate reading and preserves cross-feature memory. | One combined project, one active feature, repeated ingest, source drift. | Start INT-002 only if summary remains concise and idempotent. | deferred until pilots |
| H-007 | BM25 is needed before embeddings. | Measure file search miss rate on large real wikis. | Add BM25 only after repeatable search failures; embeddings require a separate decision. | deferred |
| H-008 | Result-first communication and proportionate checks reduce context and release effort without losing correctness. | Compare WF-004/REL-003 replays against ordinary concise behavior: input/output tokens where available, tool calls, acceptance accuracy, and invented blockers. | Adopt instructions when exact facts and real failures remain visible, unsupported blockers disappear, and work is measurably reduced. No fixed saving percentage promised. | evaluation planned |

## 14. Deferred And Rejected Inventory

Deferred until a measured trigger:

- PDF/DOCX/web ingestion;
- BM25 and embeddings;
- multi-project memory;
- richer semantic contradiction analysis;
- hosted docs beyond static deployment;
- broader agent/platform catalogs;
- automatic model routing;
- advanced graph UI.

Rejected from the Alpha-Wiki core roadmap:

- SaaS knowledge platform;
- enterprise knowledge graph;
- autonomous daemon that edits standards without an explicit task;
- duplicate task tracker for every external task;
- full codebase parser;
- full Spec Kit or Superpowers clone;
- owner votes, ratification, merge, or production authorization inferred from
  wiki, CI, or agent output.

## 15. Legacy Roadmap Disposition

| Previous area | Disposition |
|---|---|
| Phase 0 audit | Completed historically; current regression facts live in tests and this backlog. |
| Phase 1a Alpha-Wiki hardening | Mostly delivered; remaining runtime/workflow/release work is normalized into Waves 0-2. |
| Phase 1b standalone AgentOps MVP | Superseded by the optional lightweight AgentOps boundary; not active. |
| Phase 2 Alpha-Wiki/AgentOps integration | Reduced to optional AOP candidates after core pilots. |
| Phase 3 Superpowers integration | Historical/optional; not an active Alpha-Wiki dependency. |
| Phase 4 automation | Core hook/CI work retained under RUN, DOC, QA, and REL. |
| Phase 5 packaging | Current release tasks retained under REL and UPG. |
| Phase 6 advanced | Moved to the hypothesis/deferred inventory with evidence triggers. |

## 16. Promotion And Completion Policy

Idea flow:

```text
observation -> hypothesis -> candidate -> ready task -> active wave
-> verified implementation -> accepted/public state -> done
```

Rules:

1. Observations do not become tasks until they have an outcome and evidence gap.
2. Candidates do not enter an active wave without acceptance and dependencies.
3. A task becomes DONE only when its acceptance evidence exists at the required
   state: local, merged, public, installed, or runtime.
4. Documentation changes update this file and `wiki/log.md`; do not create a new
   roadmap for each review.
5. When a wave needs parallel execution, project only that wave into the optional
   AgentOps backlog with the same IDs. The controller remains the owner of shared
   files, gates, and synthesis.
6. Close or reclassify tasks after every release and pilot. Do not preserve stale
   READY items merely because they were once proposed.

## 17. Immediate Execution Order

1. Preserve the dirty primary checkout. Its published runtime baseline is
   0.6.2 at 36df49e; reconcile release-only differences separately, not by
   overwriting pending migration or AgentOps changes.
2. Preserve DOC-002.1's verified local acceptance and source-pinned checkpoints.
   Do not repeat completed work unless its relevant inputs change. DOC-001 and
   DOC-002 still require acceptance of their wider unpublished delivery scope.
3. GOV-001's selected 0.7 boundary is now locally verified; use section 20 for
   current release execution. Wider unfinished schema/AgentOps work is excluded.
4. DOC-002.2 is locally complete. Preserve its checkpoints; execute the remaining
   publication/install acceptance. Section 19 keeps the task contracts, not a
   competing current-state report.
5. Resume WF-003.1 after the operator restores existing Claude provider access.
   Continue independent work in the meantime. Inspect any later supplied HTTP
   project or external corpus before extending its pilot claims.
6. Release, push, plugin installation,
   schema migration, and AgentOps publication require their own authorized scope.
7. Consider an existing scheduler only after the explicit maintenance run is
   useful. A server/API/Temporal adapter needs a demonstrated durable-execution
   requirement; none is required for this implementation.

### DOC-002.1 - Closed-Loop Worker Contract And Pilot A

Status: DONE for the bounded local Codex-controller pilot on 2026-10-19.
Owner: the executing controller; product owner: Alpha-Wiki maintainer. The
requirements below remain the acceptance contract. Results and limits are in
section 18; this is not acceptance of all DOC-002 or live Claude behavior.

Historical planning baseline on 2026-10-19: the existing ingest-page maintenance
plan has zero pending jobs, one source-bound document, and 37 unmapped canonical
documents. That is bounded coverage, not proof that the complete wiki is fresh.
The previous 2026-10-18 implementation run recorded 274 passing tests and a
passing release smoke; those runs are historical evidence, not a new test run
for this planning edit.

The outcome is a completed user request, not successful invocation of a helper.
The current `plan/apply` backend supplies important deterministic stages, but
does not independently interpret a user request, author reviewed semantic
changes, run all job acceptance checks, or close the owning task. Treat that
controller/worker integration as an agent-owned workflow, not an autonomous
backend. This local pilot verified that workflow; publication and wider
operating cases remain distinct. Product requirements are maintained in
`wiki/specs/alpha-wiki-product-spec.md` (Closed-Loop Worker Outcome).

#### User Stories And Acceptance Cases

| ID | User story | Observable acceptance |
|---|---|---|
| US-DOC-01 | As a project owner, I want to submit a document-maintenance task once and receive a checked outcome without manually coordinating every tool. | Given explicit scope, sources, permissions, and acceptance, one existing Claude/Codex workflow carries the job through its applicable stages and reports DONE, NO_CHANGE, NEEDS_INPUT, or FAILED with evidence. It does not stop at a plan, proposed text, or `apply` exit code. |
| US-DOC-02 | As a developer, I want a changed specification to remain consistent with the wiki and linked project entities. | Given an authorized change to a canonical source, update its existing owner first, pin the resulting source, then refresh dependent wiki pages and generated graph/context. If synchronization fails, the overall job remains unfinished even when the source edit succeeded. Raw evidence is never rewritten. |
| US-DOC-03 | As an operator with an overgrown corpus, I want repeated explanations consolidated without losing requirements or generating more standards. | Given a bounded set of existing documents, classify canon/evidence/candidates/generated views, identify actual redundancy, and compact reviewed prose in place. Preserve requirements, contracts, decisions, risks, open questions, provenance, identity, and hierarchy. Do not manufacture a new research report or claim semantic completeness from a size reduction. |
| US-DOC-04 | As an operator, I want a meaningful shared history instead of technical heartbeat noise. | Actual canonical edits receive one concise attributable project-journal record per coherent batch. Use CHANGELOG.md only for a package/release behavior change when applicable. A query or unchanged rerun creates no document-change entry. The record identifies affected documents, reason, and source evidence. |
| US-DOC-05 | As a user, I want interrupted work to resume without losing human edits or duplicating output. | Stop the job after an intermediate write or before final validation, then resume from its recorded step. Preserve completed work, detect changed inputs/concurrent edits, avoid repeated journal entries, and never mark the overall task DONE while synchronization or required checks remain incomplete. |
| US-DOC-06 | As a new agent or engineer, I want to find the current answer and its authoritative source quickly. | After the job, retrieve the changed facts through targeted query and the current brief; follow valid ownership/cross-links to sources. Separate accepted facts, local implementation, published behavior, and unresolved gaps. Zero pending work for selected pages must not imply freshness for unbound documents. |
| US-DOC-07 | As a user asking only for an audit or answer, I want the workflow to respect read-only scope. | A strict read-only request produces an answer and evidence without repository writes, log entries, graph refreshes, task-state edits, or implicit import. Use suitable read-only tools; do not invoke a write-producing backend merely because it is normally part of maintenance. |

#### Closed-Loop Job Contract

Reuse the existing skill/controller entry point and backend operations. Do not
add another public command family, server, scheduler, model SDK, or AgentOps
control plane merely to demonstrate a worker. A worker may be one agent using
deterministic tools; the pilot does not require multiple agents.

At intake, bind a task reference (the existing backlog subtask is sufficient),
the requested outcome, repository and allowed paths, input evidence, write
permissions, applicable acceptance checks, and a stop condition. An explicit
task is sufficient authorization within its scope; ask only for a missing
decision, source, or permission that actually prevents completion.

One user-visible run carries these internal stages:

1. Inspect the scoped inputs and recover an existing pending job if present.
2. Resolve the current canonical owner, provenance, hierarchy, and dependencies.
3. Prepare and review the smallest edits that satisfy the requested outcome.
4. Apply authorized source-owner edits first when required; then re-plan and
   apply dependent projections against the resulting hashes. Do not place a
   changing owner and its dependent in the same stale-input batch.
5. Record actual document changes and refresh the applicable wiki, index if
   navigation changed, typed links, graph, brief, and open questions. Refresh
   static exports only if they are part of the task's declared output.
6. Verify the requested result through relevant structural checks and retrieval.
   Pre-existing unrelated gaps remain visible without hijacking the task.
7. Persist the minimal successful job outcome and update the owning backlog
   subtask when it is part of the write scope. Only then report completion.
8. Return a concise result: outcome, changed paths, decisive checks, unresolved
   gaps, and any next required action. Do not produce another standalone report.

The journal records meaningful changes, while checkpoints record technical
progress; neither substitutes for checking the user's outcome. Reuse local
worker state and the existing backlog/journal rather than inventing a second
task tracker. A successful batch checkpoint is not proof that the whole job is
complete. Determinism means pinned inputs, explicit transitions and permissions,
repeat-safe effects, and reproducible checks; LLM wording and semantic judgment
are not guaranteed to be deterministic.

Intended job outcomes (not a migration of AgentOps status enums): DONE means all
applicable acceptance passed; NO_CHANGE means the same acceptance passed and
needed no content edits; NEEDS_INPUT identifies the exact missing prerequisite; FAILED
records the failing step and recovery action. An interrupted job remains pending
at its last durable step. Partial progress, an open transaction, unresolved
in-scope acceptance, or a plan alone is never DONE.

#### Pilot Workers And Owned Scope

Pilot A is one maintenance worker/controller job in this repository. Its source
pages remain the existing three-page domain:

- `wiki/specs/alpha-wiki-query-operation.md`
- `wiki/specs/alpha-wiki-status-operation.md`
- `wiki/specs/alpha-wiki-review-operation.md`

Pilot B now names the R4 contract-lifecycle pilot, not the earlier proposed
external-document batch. The user selected this local repository on 2026-10-19.
Use its real CLI/file interfaces; an HTTP endpoint/OpenAPI/deployment is absent.
Do not add a server just to satisfy that example. An external large-corpus
document test remains a separate DOC-002 follow-on, with no inspected corpus yet.

Pilot C is the bounded live cross-agent cycle under WF-003.1. Pilot D remains
the optional catch-up/recovery/idle experiment under DOC-003. Pilots validate
user outcomes, not headcount. Query/status/review pages remain Pilot A's corpus;
their user-facing operations are also checked for the requested write contract.

If the pilot exposes missing job-level coordination, adjust the existing shared
ingest/controller instructions, affected Claude wrapper, and focused regression
tests only as needed. Add a narrowly scoped backend change only for an observed
acceptance failure. Keep source-page review, source-owner edits, and tool-runtime
changes attributable; do not hide schema migration or AgentOps work inside this
pilot. Pilot A exposed the strict read-only gap and verified the bounded local
fix; later runs must assess their own inputs rather than generalizing that proof.

Subtasks, in order:

1. Inspect each page's existing provenance against its command, skill, and
   backend (`tools/wiki_search.py`, `tools/status.py`, `tools/review.py`). Read
   only relevant shared helpers. Distinguish current local behavior, accepted
   requirements, and published 0.6.2 behavior.
2. Add verified repository-relative `source_files` to these existing pages.
   Preserve stable slugs, ownership, and status. Register this metadata change
   in the project journal; do not infer source authority from filenames alone.
3. Align the existing worker/controller entry point with the intake, closure,
   evidence, and recovery contract above. Prefer existing skill orchestration;
   do not create a new provider runner just to automate a sequence the active
   agent can execute. Identify any remaining real runtime capability gap.
4. Plan one bounded worker batch. Review requirements, output sections,
   source-page versus generated-artifact mutability, and source-drift limits.
   Apply only evidence-backed corrections. Compact only demonstrated redundant
   prose; do not force a token-reduction target or change protected requirements
   through compact mode.
5. Verify document governance, lint, status/review, targeted retrieval, and
   graph/context consistency. Replay apply without changes and confirm no
   additional page, journal entry, or changed checkpoint. Reuse previous
   runtime tests unless relevant code or execution inputs change.
6. Close the overall scoped job only after its acceptance checks pass. Record
   the bounded result in the existing task and meaningful journal, keeping
   unresolved source gaps explicit. Do not mark parent tasks DONE solely
   because this pilot passes.

#### Definition Of Done

- A single invocation of the existing Claude/Codex workflow has carried the
  bounded job from intake to checked outcome, without operator hand-running
  the normal plan/edit/apply/journal/refresh/check sequence. A genuine ambiguity
  may end in NEEDS_INPUT, but that is not successful task completion.
- Each applicable user story above has a concrete acceptance result and source
  evidence. Claude and Codex behavior are checked separately; simulated workflow
  or subprocess tests are not described as live model-session proof.
- All three selected pages have checked source bindings and one clear existing
  ownership parent; references resolve without ownership cycles.
- Selected pages reflect reviewed source behavior. `date_updated` changes only
  after substantive review, never as a bulk freshness reset.
- No new canonical document, source-evidence rewrite, dependency injection,
  unrelated migration, or AgentOps change occurs.
- Actual edits have matching journal records. Generated graph/context files
  are rebuilt by tools, not hand-edited.
- The requested facts can be retrieved with citations. Required in-scope checks
  pass before the task is closed; baseline or unrelated findings are separately
  attributed. A checked source edit with failed wiki synchronization is partial
  progress, not DONE.
- A second apply is unchanged, and a fresh plan for the selected pages has zero
  pending jobs. Unmapped or stale documents outside the batch remain visible.
- Resume after interruption without duplicate edits or logs; reject observed
  stale sources and concurrent human changes without overwriting them. A
  repeat of the completed job creates no new canonical document or log entry.
- The final result names completed scope, actual writes, checks, and remaining
  gaps. The owning subtask reflects that result; no broader completion is
  inferred. Commit, push, release, and deployment are required only when the
  requested outcome includes them and authorization exists.
- Local implementation, published package, and installed plugin capabilities
  remain separately labelled.

Pilot acceptance order: normal changed-input run; checked no-change run;
interruption and recovery; stale/concurrent-input refusal; strict read-only
request; cited retrieval and remaining-gap check. Exercise both fresh and
existing-project Claude/Codex execution where the changed workflow requires it.

Follow-on order: select one explicitly supplied external corpus and validate
DOC-002 on it; review GOV-001's focused delivery boundary; verify UPG-001 and
QA-002 for that boundary; then execute REL-001/REL-002 only when publication and
installation are requested. Missing external paths do not block the local pilot
or unrelated work. The external pilot is not retroactively a gate for 0.6.2.

Apply the release rules above throughout execution. WF-004 and REL-003 were
published in 0.6.1; keep their behavior while reviewing further changes. They
add no prerequisite service, new secret, approval flow, or benchmark campaign
to publishing the existing compatible fixes.

The next release is a maintenance release only if the accepted diff remains
backward-compatible. The version is chosen from actual scope during REL-001; this
roadmap does not pre-authorize a tag, merge, or publication.

## 18. R4 Local Verification - 2026-10-19

Owner: Alpha-Wiki maintainer, with the current Codex controller executing the
authorized local work. This is acceptance evidence in the existing roadmap,
not a new report or tracker. Published package and installed-plugin state are
not changed by this local result.

### Baseline And Source Authority

- Primary checkout: `89f77f2d7cfc17da90090dec894c85ce5a461379`, dirty, behind
  `origin/main` by one commit. Remote main was read directly at
  `36df49efb6b14a07734e4336978ae0b60bba17a2` (published 0.6.2).
- Origin is `https://github.com/yura4gus/alpha-wiki-creator.git`. GitLab
  `value8.dev` authentication succeeds as `George_Gus`; accessible project
  search did not locate Alpha-Wiki. Existing GitLab processes can be reused
  after identifying the owning project; no mirror, CI project, or remote was
  invented. That absence does not block the local pilot.
- Installed Codex package remains `0.6.2+codex.local-20261018153031`, 16 skills,
  plugin-only. New worker/read-only/evidence instructions remain unpublished.
- Pre-R4 work was preserved in `/tmp/alpha-wiki-before-r4-20261019.tar.gz`.
  Comparison found no unexpected changes to existing files; both raw evidence
  files and the previously dirty HTML snapshots were preserved.

### Pilot Results

| Scope | Required / observed evidence | Result and limits |
|---|---|---|
| A: DOC-002.1 | L2 local document acceptance / L2 verified | Current Codex job completed intake, source review/binding, bounded plan/apply, journal/graph refresh, lint/governance, cited retrieval and no-op. Three existing operation pages changed; no new canonical page. |
| B: EVI-002.1 | Local CLI L2 / L2 verified; HTTP and deployment NOT_APPLICABLE here | User selected this repository. Existing status/review CLI plus Markdown/file inputs are the actual interface; command/skill/backend ownership is pinned by the Pilot A plan. Compared the published 0.6.2 backend: defaults still refresh graph; new `--read-only` is additive. Existing default and new failure-path/subprocess tests pass. No production HTTP endpoint, OpenAPI source, accepted API migration, or deployed service was fabricated. Original HTTP integration remains unverified outside this scope. |
| C: WF-003.1 | Live writer/reviewer cycle L2 / not attained | Claude Code 2.1.220 reports authenticated, but the configured provider rejected the bounded test-source request with HTTP 402. No implementation, review/fix cycle or live Claude completion is claimed. Restore existing provider access and rerun; do not add secrets or billing controls to Alpha-Wiki. |
| D: DOC-003 | Optional catch-up/recovery/idle experiment / not run | Request-driven source-drift/recovery primitives exist. Session discovery, periodic catch-up and multi-worktree coordination are not implemented by this pass. No daemon, scheduler or Temporal added. |

### Reproducible Acceptance Evidence

- `.venv/bin/python -m pytest`: **283 passed in 196.21s**. This includes
  `tests/unit/test_document_worker.py` for protected compaction, interruption,
  recovery, stale/config/concurrent changes and no-op; and
  `tests/integration/test_isolated_runtime.py` for fresh/brownfield projects
  under Claude and Codex adapters. Product dependencies remain untouched.
  These subprocess flows are not live model-session evidence.
- `tests/unit/test_read_only_reports.py`: nine new cases cover absent/stale
  graph, current edge/question counts, rejection of `--read-only --out`, and
  status/review/query subprocesses with zero target changes.
- Primary prepared-runtime status/review/query were also executed with
  `PYTHONDONTWRITEBYTECODE=1`. Before/after comparison of 4,778 filesystem
  entries, including file content and modification times, found zero target
  mutations. Query `strict zero-write` retrieved all three updated operation
  pages with line citations. Status/review reported 31 pages and 57 edges;
  review had zero errors/warnings and wiki-quality READY.
- Generated maintenance evidence: `.alpha-wiki/maintenance/r4-operations-plan.json`
  and `r4-operations-edits.json`. The plan pins config, source and document
  hashes. Replay returns `status=unchanged`; pages, graph, journal and checkpoint
  remain unchanged. A fresh plan for these three pages has zero jobs/deferred
  work and no hierarchy/source gaps. State/proposals remain local ignored
  artifacts, not another canonical specification.
- `tools.document_worker check`: PASS. `tools.lint --dry-run`: zero errors and
  warnings. Four edited skills pass the skill frontmatter validator.
- `tools.release_smoke`: PASS, including Mermaid/DOT/HTML exports.
  `tools.release_audit --root .`: READY, 8 pass, 0 warn/fail, **local metadata
  version 0.6.1**. This checks the dirty local package layout, not publication
  of the pending worker changes.
- `tools.doctor --platform both --refresh`: 26 pass, 2 warn, 0 fail. The
  primary checkout lacks installed Claude hook scripts and generated wiki
  CI workflows; isolated generated-project hook execution passes. Those
  warnings do not prove live-provider access or block this local document job.

### Remaining Scope And Next Slice

Only four canonical documents currently have source bindings; 34 inventory
documents remain unmapped. One previously bound ingest page became pending
after its skill/quickstart sources changed outside Pilot A. This bounded result
does not establish whole-wiki freshness or external-corpus compaction quality.

EVI-001/EVI-002 retain IN_REVIEW: the shared instructions and ownership model
are consolidated, but broad multi-repo/model replays are not complete.
EVI-002.1 retains IN_REVIEW for the original HTTP contract-lifecycle outcome;
the selected local CLI sub-scope is verified. QA-002's local subprocess proof
does not accept the broad unpublished migration or authorize publication.

Next executable slice: under GOV-001, isolate a reviewable maintenance boundary
against published 0.6.2 while preserving schema/AgentOps work, then execute the
applicable existing release checks only when publication is requested. In
parallel, the operator can restore the configured Claude provider for WF-003.1.
GitLab CI adoption needs a verified owning-project path, not a new control plane.

## 19. Next Task Specifications

Specified on 2026-10-19. This section refines existing backlog items; it does not
start their implementation, authorize publication, or change their status by
description alone. Section 18 remains the previous execution evidence.

### Shared Execution Contract

- Product owner: Alpha-Wiki maintainer. Executor: the active controller;
  independent reviewers receive bounded read-only scopes when useful.
- Intake records the requested outcome, source repository/snapshot, allowed
  paths, accepted constraints, final environment, and required evidence level.
  Reuse the current runtime, task IDs, source bindings, journal, and checkpoints.
- A task closes only after the outcome, applicable checks, canonical/wiki
  synchronization, and concise evidence are complete. Preserve interrupted
  transactions and concurrent human changes; checked no-change creates no
  document journal entry. Update this roadmap's task row, not a second tracker.
- The DoD for this specification pass is unambiguous inputs, scope/non-scope,
  steps, acceptance, dependencies, and owner for each next task. An implementation
  task's L2 or higher acceptance is not satisfied merely by writing this section.
- Use existing tests proportional to the changed surface. A fixture replay is
  not a live model, deployed API, public-install, or production proof. Record
  missing decisions as NEEDS_INPUT/UNVERIFIED unless a mandatory action has an
  observed failure. Do not invent credentials, approvals, or infrastructure.

### GOV-001 - Isolate The Next Reviewable Delivery Boundary

**User story:** As the maintainer, I can review and release one coherent change
without losing pending work or accidentally shipping schema/AgentOps changes.

**Target:** Local preparation, L2. Existing status remains IN_REVIEW.
**Inputs:** Dirty primary checkout, published 0.6.2 reference, current tests and
the existing preservation evidence. Inspect any suitable managed worktree before
creating another. Pin repository/SHA plus dirty digest before classification.

**Steps:** Compare actual files/hunks with 0.6.2; classify released runtime,
document maintenance, shared instructions, schema migration, optional AgentOps,
and generated snapshots. Trace imports, templates, bootstrap and test dependencies.
Select the smallest functional slice and retain excluded changes in the original
checkout and a recoverable backup. Record the inclusion/exclusion rationale here.

**DoD:** The selected tree can be reproduced from the published base, contains
every required dependency, passes its relevant tests/smoke/audit, and preserves
unrelated work byte-for-byte. No staged-file surprise or unrelated generated
output enters the slice. If worker code needs pending schema/bootstrap changes,
identify that dependency and resolve the boundary explicitly; do not promise
independence or copy a broken subset. Commit/push/tag/install are not this task.

### DOC-002.2 - Bring Existing Ingest Memory Current

**User story:** As an agent resuming work, I retrieve the current import and
maintenance workflow, rather than instructions already superseded by source edits.

**Target:** This repository, L2. READY; can run independently of release preparation.
**Inputs/scope:** `wiki/specs/alpha-wiki-ingest-operation.md` and its existing
`source_files`. Read current pending state; the previous count is evidence, not
a reason to skip fresh planning. Source owners are read-only in this task.

**Steps:** Review the actual skill, worker, import pipeline and quickstart;
plan the existing page; prepare the smallest reviewed replacement; apply;
run governance/lint and a cited query for closed-loop task acceptance. Inspect
the remaining coverage report without adding guessed or self-referential sources.

**DoD:** The page distinguishes import from refresh, controller task acceptance
from apply checkpoints, and local capability from public 0.6.2. Identity,
ownership, status and provenance survive. Journal and generated views match
actual edits; replay is unchanged and the selected fresh plan has zero jobs.
Unmapped documents remain explicitly unchecked; authoritative root documents
are not assigned fabricated source bindings to improve a percentage. No new
canonical page, raw rewrite, bulk date reset, runtime or provider change.

### QA-001 With WF-001/WF-002/EVI-001/EVI-002 - Replay Task And Evidence Rules

**User story:** As an operator, my requested deliverable and permissions survive
skill invocation, stale memory, delegation, and incomplete external evidence.

**Target:** L2 local regression evidence. QA-001 remains READY; linked items
retain their existing state until their own acceptance is proved.
**Inputs:** Existing case evidence, shared skills/references, current test
fixtures, and a pinned snapshot. Do not manufacture owner votes or service state.

**Cases:** Ratification plus bare spawn-agent mention does not launch unsolicited
wiki auditors; stale wiki routes to current sources without replacing the task;
an A-G no-write audit preserves its output contract and target files; an explicit
bounded helper has one owner and no nested fan-out; unversioned sources remain
candidates; passing CI is not merge, ratification, deployment or production.

**Steps:** Reuse existing deterministic tests, add only missing behavior cases,
and inspect affected Claude wrappers and Codex skills. For semantic instruction
behavior, run a bounded native-provider replay when available; do not substitute
keyword assertions for an observed model outcome. Controller checks final facts.

**DoD:** Each case records expected/actual outcome, writes, snapshot, diagnostics,
and terminal result. Fix only demonstrated discrepancies and rerun affected
checks. Label static/fixture and live-provider evidence separately. A missing
live replay stays unverified and does not block independent backend work.

### WF-003.1 - Finish The Live Cross-Agent Cycle

**User story:** As a maintainer, I can distinguish real independent implementation
and review from one agent simulating both roles.

**Target:** One isolated local change, L2. BLOCKED by the recorded provider 402
until existing access works; operator owns access, controller owns the pilot.
**Inputs:** A pinned implementation, one bounded regression-test task, existing
Claude/Codex adapters and credentials. Do not change billing, tokens, or providers.

**Steps:** Check the configured access once; Claude produces the scoped change;
Codex reviews its exact snapshot; Claude resolves actionable findings if any;
controller runs final tests and reconciles the owning task. Invalidate stale
approval after source changes. No artificial bug is required to force a fix cycle.

**DoD:** Evidence attributes each actual provider step, diff, finding/disposition
and final checked snapshot. Zero actionable findings is valid. Another provider
failure retains the exact error and unfinished scope; no fake implementation,
role switch, retry loop, merge or deployment is claimed.

### EVI-002.1 And OPS-001 - Bind Real Contracts And Hosted Processes

**User story:** As a developer, I can trace an actual interface and its CI results
to the owning repository without confusing a local check with a deployed service.

**Target:** Local CLI L2 is already verified. HTTP integration needs an explicitly
selected service/operation and L3 evidence; deployment levels apply only when
requested. Existing task states remain unchanged by this specification.
**Inputs:** Current Alpha-Wiki origin remains GitHub. GitLab work needs the
verified `value8.dev` group/project path; authenticated access alone is not a
project mapping. A service-bearing repository is required for the HTTP variant.

**Steps:** Read existing contract/generation sources, owner, consumers and
accepted prior revision. Reuse its validator and compatibility/consumer tests;
query existing MR/CI jobs read-only with exact SHA. Run against the actual
implementation in the authorized environment. Synchronize only the useful
contract summary and evidence into existing memory.

**DoD:** CLI, HTTP, CI, artifact, deployment and business acceptance are separately
labelled. HTTP proof includes actual request/auth/error/response and applicable
consumer results, not just schema validation or health 200. No fabricated server,
OpenAPI migration, GitLab mirror/project, new pipeline or remote change. An
unidentified project/operation is NEEDS_INPUT, not a global release blocker.

### REL-001/REL-002 And UPG-001 - Publish And Prove The Accepted Slice

**User story:** As a user, updating Alpha-Wiki loads the tested skills/tools and
preserves my project documents, settings and product dependencies.

**Target:** Published artifact and clean install, L4 for this package; a hosted
service deployment or L6 is not applicable. Execute only after publication is
requested and GOV-001's slice plus applicable checks are accepted.

**Steps:** Choose version from actual compatibility; align existing metadata and
changelog; use normal repository review/push rules; verify the exact public
revision in a clean clone and isolated Claude/Codex fresh/brownfield installs.
Inspect active version/path and one skill surface; test one maintained-document
operation, hook behavior, graph/HTML and repeat upgrade. Keep Pages separate.

**DoD:** Source, version, tag/artifact and installed runtime identify the accepted
release. Modified user-owned files are preserved or explicitly surfaced, and
no product dependency changes or duplicate fallback skills appear. Record
real CI/auth failures with their own scope. Do not require a live Claude model
or docs deployment for package publication unless an applicable release
requirement makes that evidence mandatory. No force push or unsolicited install.

### DOC-003 - Candidate For One-Shot Catch-Up, Not A New Service

**User story:** As an operator, I can catch missed source changes and resume a
bounded maintenance job without a model running while nothing changed.

**Target:** P2 CANDIDATE; specification only, not a commitment to a daemon.
**Start condition:** An observed missed-event/repeated-maintenance case and an
explicitly selected repository/worktree. Reuse existing plan/apply first.

**Proposed first slice:** One explicit local scan of registered source bindings;
pin repository/worktree/source identity; report bounded pending jobs; invoke
reviewed writing only within the authorized task; finish the shared closed loop.
Multiple worktrees have separate input snapshots and must not share stale
approval/checkpoints. Test recovery and contention before scheduling anything.

**DoD for a later implementation:** Changed-source, missed-hook, interrupted,
concurrent-edit and two-worktree cases pass; idle repetition has zero model
calls, canonical writes, journal entries or report proliferation. Source/event
discovery is read-only and allowlisted; do not scan all home directories or
ingest private transcripts implicitly. No server, API, broker, Temporal, mandatory
scheduler or new tracker. Session discovery and scheduling remain separate
future scope unless the pilot demonstrates a need.

### Dispatch Order

1. GOV-001 reviewable boundary; DOC-002.2 may run independently with disjoint writes.
2. QA-001 and linked WF/EVI cases on the selected snapshot. Keep EVI-002.1's
   local proof; extend to GitLab/HTTP only after the required target is identified.
3. Resume WF-003.1 when configured provider access works. It does not block
   unrelated local maintenance or automatically become a package-release gate.
4. REL-001/REL-002/UPG-001 only after a publication request and applicable checks.
5. DOC-003 only after its measured start condition; it must not delay that release.

GOV-001 was the first implementation entry point for this specification.
Its selected 0.7 result and next release action are maintained in section 20.

## 20. Release 0.7 Execution

Observed on 2026-10-19. This execution receipt supersedes the earlier
primary-checkout planning state for the selected release only. Wider pending
schema/AgentOps work remains preserved, not accepted by implication.

### Boundary And Authority

- Source base: published 0.6.2 at 36df49efb6b14a07734e4336978ae0b60bba17a2.
  Candidate branch: codex/release-0.7.0 in a dedicated managed worktree.
- Primary checkout remains at 89f77f2 with its unfinished work. Backup:
  /tmp/alpha-wiki-before-release-070-20261019.tar.gz. Comparison found all 380
  non-cache baseline files unchanged, including raw sources and dirty HTML.
- Included: both document-worker modules; source-binding/ownership policy;
  source-pinned maintenance/recovery/compaction; portable, resumable ingest;
  strict read-only status/review; necessary bootstrap/preset/hook/CI/installer
  integration, source memory, tests and aligned 0.7.0 metadata.
- Excluded: AgentOps fields/status changes, entity-schema migration, removal of
  CLAUDE.md generation, evolution-helper changes, unrelated navigation-schema
  exemptions, dated research additions and existing dirty HTML snapshots.
  Additive document_governance does not alter entity_types/cross_ref_rules.
- Published runtime launcher, bootstrap --runtime-only and its preservation
  tests are retained. Existing configs opt into maintenance explicitly; no
  full bootstrap is required to replace user schema.

### Verification And Findings

- Final local suite: 288 passed. Fresh/brownfield Claude/Codex subprocess
  scenarios cover actual isolated runtime, hooks, source maintenance, rendering
  and repeat upgrades without changing product dependencies.
- The partial-ingest failure reproduced in normal and resume modes. Per-page
  pending finalization now precedes completion checkpoints; crash retries and
  stale/concurrent refusal have focused regressions.
- Independent review identified relocated absolute bindings and historical
  slug deduplication. New relative bindings, explicit legacy gaps and transaction
  identities were implemented; relocation and retire/reimport governance tests
  pass. These findings are resolved by runtime evidence, not waived.
- Package inspection found private ignored maintenance payloads in source
  builds. Explicit source-distribution exclusions and a clean-copy canary
  regression now prevent them. Both 0.7 build formats are produced; the Git
  source/plugin remains the supported complete bootstrap distribution.
- Smoke PASS; release audit READY, 8 pass/0 warn/0 fail; Claude manifest
  validation PASS. Mermaid/DOT/HTML exports are exercised by smoke/tests.
- Strict status/review/query comparison covered 1,518 target entries with zero
  mutations. Four bound documents have zero pending jobs; 34 canonical inventory
  documents remain unchecked, not declared fresh. Cited ingest retrieval passes.
- Twelve native Codex responses to existing case inputs matched held-out
  expectations: bounded docs, supplied research, mandatory test/signing failure,
  authorized publication, access denial, optional Pages/hooks, ratification
  without automatic fan-out, A-G read-only provenance, missing click and wiki
  versus runtime authority. The replay did not execute external scenario
  commands or prove real production behavior. Live Claude remains unaccepted:
  one availability call returned API Error: 402 insufficient balance.
- GitHub main is unprotected and has no required-check protection. The latest
  inspected check at 36df49e never started: "The job was not started because
  your account is locked due to a billing issue." Local checks are not labelled
  hosted CI; current provider/billing configuration is not changed.

### Publication And Installation

- Accepted package source: 12fd58df2043ecccca8f7553c9c6dbe32e7299a4, normal
  GitHub main push. Annotated tag v0.7.0 resolves to that exact commit.
- Public release: https://github.com/yura4gus/alpha-wiki-creator/releases/tag/v0.7.0.
  Complete source asset alpha_wiki-0.7.0.tar.gz is uploaded with SHA-256
  bea030de5bc4ff635890d8a4feb64a1ca30f0f7e5a3e71e51228f65f1e606b43.
- A new public GitHub clone resolved to 12fd58d; uv sync --dev --locked installed
  0.7.0. Its full suite passed: 288 tests in 66.07s. Smoke PASS, audit READY,
  and governance against the 0.6.2 source base PASS.
- Codex manager/cache version: 0.7.0+codex.local-20261019144933, enabled.
  Sixteen adapted skills, no commands/ or standalone duplicate surface.
  Tools/assets/references/quickstart match published source bytes. A fresh
  ephemeral native CLI session discovered the exact cached ingest skill and
  quoted its closed-loop acceptance instruction; this was not inferred from
  a repository README. Existing desktop sessions must restart to reload.
- Claude user package updated from 0.5.0 to 0.7.0. Enabled=false was preserved.
  Cached tool/skill/assets match public source; no billing/auth/provider route
  was changed. A live Claude model implementation remains unverified (402).
- The package update exposed four configured but missing primary Claude hook
  scripts. Only those absent files were restored from published assets;
  settings and unfinished source work were preserved. Actual SessionEnd
  returned 0; primary doctor now reports 27 pass/1 warn/0 fail. Its remaining
  warning concerns absent optional generated wiki workflows, not plugin failure.
- New hosted plugin-ci and docs-pages runs are 39271869745 and 39271869737.
  GitHub again reports jobs did not start because the account is locked for
  billing. These are failed/unavailable hosted gates, not local test failures
  or CI success. Restore existing Actions billing and rerun; no new secrets,
  GitLab mirror, signature or approval flow is introduced.
- This post-publication receipt is documentation only. It does not move the
  existing release tag or change the accepted 0.7 code, package or skill content.

### 0.8 Boundary

DOC-003 remains P2 CANDIDATE. Existing plan/apply already supports an explicit
bounded one-shot catch-up; no new scheduler/server is justified by this release.
PILOT-001/PILOT-002 remain the wider real-project adoption target. The published
0.7 upgrade does not restore absent scripts even when existing Alpha-Wiki routing
explicitly names them. Its bounded UPG-001 follow-on is now implemented locally
on codex/upg-001-hook-recovery, based on 919be6c, without changing the dirty primary
checkout. Recovery creates only missing bundled hook paths referenced by the
existing Claude/Codex project configuration. Existing custom or stale scripts,
settings, schema, wiki and product dependencies remain unchanged. Symlinks and
occupied paths are preserved and reported; malformed routing fails before writes.
Unit checks cover selective restoration, unconfigured scripts, custom files,
invalid routing and occupied/symlink paths. Four fresh/brownfield Claude/Codex
subprocess cases verify zero-write dry-run, repeat-run content/mode/mtime identity
and actual recovered hook execution, including custom wiki paths and spaces.
This is local runtime evidence, not a live Claude model-cycle result. The change
was initially local-only; the authorized 0.7.1 publishing pass is tracked below.

Native Codex also warned that the existing four defaultPrompt entries exceed
its supported maximum of three. Skill discovery/execution still succeeds;
metadata cleanup is a non-blocking follow-on, not a reason to retag 0.7.
Other unrelated local MCP startup warnings are not Alpha-Wiki release gates.
No 0.8 feature or release is claimed from these observations. External HTTP
integration still requires its owning service/operation; it is not a synthetic
gate for the completed CLI/package release.

## 21. Release 0.7.1 - UPG-001

The user authorized commit, normal push, a GitHub release and Codex plugin
upgrade on 2026-10-19. The candidate branch is codex/upg-001-hook-recovery,
based on public main at 919be6c. The dirty primary remains on 89f77f2 with all
unfinished changes preserved; no rebase, reset or runtime-only upgrade is run
against that authoring checkout.

Scope: selective recovery of missing configured bundled hooks, no overwrite of
existing hooks or routing, zero-write dry-run, and repeat upgrades that preserve
unchanged contents/modes/mtimes. Version metadata and public instructions align
at 0.7.1. No schema, AgentOps, server, provider or billing changes are included.

Publication and installation verified on 2026-10-19:

- Source commit: 45b590c64dbb7eb6ba807d22601e30fa03e15177, pushed normally to
  GitHub main. Annotated v0.7.1 resolves to that exact source. The prior v0.7.0
  tag is unchanged. Public release:
  https://github.com/yura4gus/alpha-wiki-creator/releases/tag/v0.7.1.
- Local full suite: 309 passed in 69.97s. A clean public clone at the same SHA
  installed with uv sync --dev --locked and passed 309 tests in 63.74s. Four
  fresh/brownfield Claude/Codex subprocess scenarios executed recovered hooks;
  dry-run, repeat safety, custom-file preservation and failure cases passed.
  Public smoke PASS, audit READY (8 pass, 0 fail), governance PASS; local lint
  and diff check passed. No live Claude model-cycle claim is made.
- Uploaded/downloaded source asset: alpha_wiki-0.7.1.tar.gz, SHA-256
  4e4c9579109198315504f81d7414c0d7a327e2d466c91a300c2be052c5234fad.
  Bootstrap assets are present; private maintenance/runtime payloads are absent.
- Codex installed and enabled: 0.7.1+codex.local-20261019163734. Sixteen adapted
  skills, no standalone duplicates and no commands/ surface. The manager and
  active cache match 110 public source runtime/assets/reference/quickstart files.
  The installed isolated runtime executes the updated bootstrap CLI. Existing
  desktop sessions must restart to reload; no existing product is auto-upgraded.
- The primary checkout remains unchanged. Claude global installation, provider
  access, billing and unrelated unfinished work were not modified by this pass.
- At verification, main plugin-ci 39286767077, docs-pages 39286766854 and tag
  plugin-ci 39286975758 were queued, not passed. Earlier billing failures remain
  historical evidence, not an invented result for these runs. Hosted CI/Pages
  completion is unverified and separate from the tested package publication.

This post-publication receipt changes documentation only; it does not move the
release tag or change the accepted code, metadata, packaged skills or artifact.

## 22. GOV-004 Contract And Schema Verification

The user authorized the bounded migration on 2026-10-19, not publication.
Implementation is isolated on codex/gov-004-contract-schema, based on 39a1854,
in the attached alpha-wiki-upg-001 worktree. The primary main and all its
unfinished changes remain intact. All 370 tracked/untracked nonignored primary
paths match their start-of-task content/mode snapshot; no files were added there.
This is local L2 acceptance, not a new public version or installed plugin.

Delivered behavior:

- AGENTS.md is the maintained Alpha-Wiki operating contract. Fresh init no
  longer generates a duplicate root CLAUDE.md. A minimal .claude/CLAUDE.md
  imports @../AGENTS.md through Claude's native memory mechanism.
- Full init/upgrade preserves existing user contracts, config bytes, wiki
  content, graph snapshots, hook scripts/routing, CI and Obsidian settings.
  Missing adapters are created; occupied adapters and incomplete AGENTS files
  require explicit merge and a doctor follow-up. Existing user CLAUDE files
  are not deleted or treated as obsolete instructions.
- Config owns entity_types, cross_ref_rules and schema_evolve_mode. Fresh
  setup persists wiki_dir and the chosen evolution mode. Existing YAML is
  reused, never reset to a preset; legacy path metadata remains a read-only
  fallback. Missing evolution mode means gated, not inferred auto permission.
- Type addition validates names, fields, duplicate directories, containment
  and symlinks before writing. It updates config/directory/journal, preserving
  unrelated values and instruction files. Ordinary write failure rolls back
  its own writes and new empty directories; abrupt termination is not a
  multi-file atomic transaction. Explicit schema edits can reformat YAML.
- Shared init/evolve/doctor guidance, command routing, conceptual docs and
  migration instructions agree. Generic templates use the target project's
  existing tracker, not this plugin repository's roadmap.
- Runtime-only UPG-001 remains separate; managed backends can update without
  modifying product dependency manifests. No AgentOps enum/session migration,
  navigation schema, new server, Temporal, global setting or provider change
  is included.

Verification:

- Final complete suite: 336 passed in 86.26s. Four fresh/brownfield Claude/Codex
  subprocess cases verify dry-run, repeat setup, custom wiki paths, user-file
  preservation and config evolution. Existing isolated-runtime and configured
  hook-recovery tests also pass. Earlier intermediate failures were corrected,
  not ignored.
- Executable release_smoke: PASS; doctor 26 pass/2 warn/0 fail in its isolated
  fixture, ingest/query/status/review and worker checks pass, Mermaid/DOT/HTML
  exist. Local evidence: /tmp/alpha-wiki-gov004.r0jPNd/final-smoke.
- Package audit READY (8 pass/0 fail); lint 0 errors/0 warnings; governance
  and diff check pass. Source archive includes both contract templates, the
  import adapter and schema helper, and excludes private maintenance/runtime
  payloads. The artifact retains 0.7.1 metadata for local verification only.
- Native Codex CLI 0.162.1 returned the already-loaded context markers from
  nested src directories in fresh and existing fixture projects, with no
  file-reading tools. Result markers: GOV004_CODEX_FRESH_6E91 and
  GOV004_CODEX_BROWNFIELD_6E91.
- Native Claude 2.1.220 /context and InstructionsLoaded receipts prove AGENTS
  import from both repository roots, including coexistence with a user root
  CLAUDE.md. Session IDs c83ed7d3-051e-42bd-aeb5-842a5b3b85a4 and
  ee44374b-2e64-428f-a216-e3ca76821845; load_reason=include, parent is the
  adapter. This discovery check needs no model/provider request.
- That Claude version skipped the parent import when launched from a nested
  directory. Supported guidance is to launch at repo root and verify /context;
  no silent global trust change is made. Native discovery is not evidence of
  the wider live writer/reviewer pilot, which remains a separate task.

The authoring worktree doctor has zero failures but five setup warnings:
unprepared isolated runtime, missing optional Obsidian settings, Claude hooks,
Claude routing and generated wiki CI. Those source-worktree setup warnings do
not negate the fresh/brownfield runtime tests. Status still reports 25 aged
pages, four pending bound documents and 34 unbound canonical inventory entries;
this task does not refresh unrelated evidence or dates to hide those gaps.
No commit, push, tag, package publication or global plugin reinstall is made.

## 23. GPH-001.1 Recovery And Revalidation

The previous candidate directory was absent when continuation began. Its branch
still pointed at 39a1854; uncommitted work was not available from Git alone.
Recovered the existing source artifact from
/tmp/alpha-wiki-gph001.VrBt88/final-dist/alpha_wiki-0.7.1.tar.gz, SHA-256
0d527166456f72e48ef41130588a577b1d6860234369022c73e3fe7c68bd0240.
Archive paths and links were checked before extraction into a fresh managed
worktree. Only the known generated root CLAUDE.md was removed there to recover
the prior single-contract state. No primary user file was changed.

Active candidate: /Users/yuragus/.codex/worktrees/alpha-wiki-gph-pilot/alpha-wiki-creator,
branch codex/gov-004-contract-schema, base 39a1854. The archive contains the
GOV-004 and GPH-001.1 code, their tests and earlier journal entries, but predates
the last GPH-001.1 documentation receipt. This section reconstructs acceptance;
it does not claim byte-for-byte recovery of the missing final receipt or private
maintenance state. Recovery baseline independently passed 348 tests in 87.62s.

GPH-001.1 preserves folder catalogs as scanned/linkable/exported pages with
explicit title/unique slug, without exempting neighbor entities or weakening
broken-link, duplicate, orphan, dependency and reverse-link checks. Vault-relative
catalog paths resolve to stable slugs in lint, edges and HTML. The local scope
is complete. Those tests did not prove real Mermaid parseability; the next
pilot found and corrected that separate defect rather than reusing a file-only
PASS as visual evidence.

## 24. GPH-001.2 Real Graph Pilot

User story: an operator inspecting this repository sees its actual maintained
ownership, colors and labels, without fabricated service pages or extra specs.
Scope is the existing 31-page Alpha-Wiki memory, rendered from isolated copies;
primary sources, old user snapshots and global installations remain unchanged.

Observed and fixed:

- Mermaid 12.2.0 rejected the generated labeled edges: the old --| syntax was
  not a valid directed link. The exporter now uses -->| and the actual parser
  plus renderer accept the full graph.
- Export grouping previously recognized service roots only. This corpus has
  one green module root, not a documented red service. Shared Mermaid/DOT
  grouping follows explicit ownership chains to a service or module root,
  keeps cross-links, assigns a node to at most one unambiguous root, and safely
  leaves rootless cycles or ambiguous owners outside a chosen group.
- Seven security-memory pages were grey despite being evidence documents.
  They now use the black document role, including the default Obsidian color
  query. Existing user graph settings are not overwritten; merge deliberately.
- No node, source page, ownership claim or service was invented for the pilot.
  The actual graph remains one cluster because current documents describe one
  runtime owner. More visual clusters require real ownership subdivisions.

Evidence and acceptance:

- Final complete suite: 352 passed in 95.56s, including fresh/brownfield
  Claude/Codex runtime cases. New regressions cover module roots, transitive
  ownership, ambiguous owners, cycles, directed syntax and security colors.
- Real browser-rendered Graphviz DOT: 31 nodes, 57 edges, one ownership
  cluster, zero overlapping node boxes. Mermaid: parse/render PASS, 31 nodes.
  Before/after screenshots were inspected; the one-root graph remains dense.
  Do not interpret node-box checks as proof of zero edge/label crossings.
- HTML at 1280 and 390 px: 33 links resolve locally, no horizontal overflow.
  No hosted deploy or live Obsidian force-layout session is claimed.
- Visual-only tools were installed outside the repo: @viz-js/viz 3.31.0,
  Mermaid 12.2.0 and playwright-core 1.64.1, using an existing local Chromium.
  Product manifests, lockfiles and runtime dependencies were not changed.
- Release smoke PASS (doctor 26 pass/2 warn/0 fail); package audit READY,
  8 pass/0 fail; lint zero errors/warnings. Governance and diff check pass.
  These are local results, not public publishing receipts.
- Reviewed recovered lint/status/review bindings through source-pinned
  document_worker plan/apply. Only lint needed new prose; unchanged projections
  were checked without synthetic edits. Replay is unchanged and the selected
  three-document plan has zero jobs. Two unrelated jobs, 33 unbound inventory
  entries and 24 aged pages remain visible, not globally accepted.
- Evidence copies, tool versions and screenshots are retained outside temporary
  worktrees at /Users/yuragus/.codex/alpha-wiki-recovery/graph-pilot-20261019.TbH2XE.
  A private source/state archive is saved alongside them after final checks;
  it is not a public release artifact and must not be uploaded as one.

GPH-001 remains IN_REVIEW for wider adoption and live Obsidian/multi-project
readability. GOV-004 and both bounded GPH slices are local candidate work only.
AgentOps code/status changes are excluded. Version metadata and the installed
plugin remain 0.7.1; no commit, push, tag, deploy or reinstall is performed.
The next release-assembly scope can be GOV-004 plus GPH-001.1/GPH-001.2 without
AgentOps. External corpus compaction and live writer/reviewer pilots retain
their separate acceptance; they are not implied by this graph pilot.

## 25. Local 0.8.0 Candidate

Date: 2026-10-20. Branch: codex/release-0.8.0, base 39a1854.
Purpose: assemble the accepted GOV/GPH slices and the requested WF-004 writing
follow-up. Scope is local verification, not publication or a global upgrade.

| Slice | Delivered behavior | Boundary |
|---|---|---|
| GOV-004 | One AGENTS contract, native Claude import, config-owned schema, safe existing-project migration | Preserve user instructions/settings; runtime-only upgrade stays separate |
| GPH-001.1/2 | Linkable catalogs, valid Mermaid edges, shared ownership grouping, security document colors | No invented ownership or automatic overwrite of user Obsidian settings |
| WF-004 follow-up | Short technical statements and compact document structure across 16 skills, startup template and bounded helper prompts | Preserve normative meaning, exceptions, uncertainty and references; no personal caveman dependency |

Writing shape: purpose/scope, behavior/interface, acceptance/evidence, gaps,
sources. Use only applicable sections and retain the configured schema. Link
shared context; maintain the existing document owner. Review redundancy once,
not a repeated word-count loop. No automatic prose rewriter or measured token
saving is claimed. See references/concept.md (Engineering Writing).

Verification:

- Complete working-source suite: 354 passed in 236.46s. Clean source-archive
  suite: 354 passed in 214.55s. The archive has aligned 0.8.0 metadata.
- Fresh/brownfield Claude/Codex subprocess cases verify isolated runtime,
  dry-run, replay, user-file preservation, hooks and unchanged product manifests.
- Native plugin managers installed the archive into temporary CLAUDE_CONFIG_DIR
  and CODEX_HOME profiles. Claude reports 0.8.0; Codex reports
  0.8.0+codex.local-20261019214031. Both cached packages expose 16 skills and
  bootstrap the shared writing contract without a product pyproject.toml.
- Clean-archive release_smoke PASS (doctor 26 pass/2 warn/0 fail); release_audit
  READY (8 pass/0 fail). Lint/governance pass. These prove installation and
  deterministic behavior, not live-model compliance with writing style.
- Reviewed five existing source-bound pages through worker plan/apply. Only
  ingest needed new prose; replay is unchanged, and the selected queue is empty.
  33 unbound inventory entries and 24 aged pages remain explicit coverage gaps.
- The previous real 31-node graph pilot remains applicable: render code and
  graph inputs are unchanged. It does not prove live Obsidian layout acceptance.

No new AgentOps backend, schema/status migration, server or Temporal is included.
The four existing optional skills receive only shared writing guidance; their
workflow behavior stays unchanged. Primary unfinished work is preserved outside
this candidate. Public main and global plugin stay at 0.7.1. No commit, push,
tag, deploy or public release was requested or performed in this pass.

## 26. Release 0.8.0 Execution

Date: 2026-10-20. The user authorized commit, push, release and Codex upgrade
after the local candidate acceptance above. Release source is
7854cb573dc6af0372b732e90828eeb1fd5b5f5e; annotated tag v0.8.0 points to it.
The later documentation receipt does not move that tag.

Release: https://github.com/yura4gus/alpha-wiki-creator/releases/tag/v0.8.0

| Check | Observed result |
|---|---|
| Source publication | Normal fast-forward push to public main using yura4gus; clean GitHub checkout contains 7854cb5 |
| Full tests | Working source 354 passed in 173.69s; public checkout 354 passed in 192.38s |
| Lifecycle | Public and installed-package release_smoke PASS; graph/HTML exports, ingest/query/status/review and document journal checks pass |
| Package audit | READY, 8 pass, 0 warn, 0 fail |
| Published artifact | alpha_wiki-0.8.0.tar.gz downloaded from the Release matches the local source build; private maintenance state excluded |
| Codex installation | Enabled alpha-wiki@plugins-cli, version 0.8.0+codex.local-20261019220334, 16 skills; zero managed standalone/legacy duplicates |
| Installed bytes | All 16 transformed skills plus tools/assets/references match public release code in the stable plugin directory and native cache |
| Actual project launcher | Fresh installed-package project: Codex doctor 25 pass, 0 warn, 0 fail; dependencies isolated outside the product environment |
| Preservation | All 370 primary tracked/untracked nonignored paths retain their original content/modes; primary branch remains parked at 39a1854 with unfinished work |

Source artifact SHA-256:
15e23d15b421078b603d90ca507255c624e3a655fcc5392c58fbb27e6810771d.
Private primary/plugin backups and verification evidence are retained outside
the repository under the local Alpha-Wiki recovery directory, never uploaded.

Hosted checks remain separate. plugin-ci run 39331604931 and docs-pages run
39331604929 did not execute: "The job was not started because your account is
locked due to a billing issue." Pages deploy was skipped. These are not green
CI/deployment receipts; the repository main branch is unprotected. The owner
must restore GitHub Actions billing before rerunning hosted checks.

The release includes GOV-004, GPH-001.1/2 and WF-004 writing guidance, not new
AgentOps behavior. Existing project runtimes, user contracts and Obsidian
settings were not globally migrated. Start a new Codex task for the updated
skills. Ratex pilot, external-corpus adoption, live-model writing compliance
and live Obsidian layout remain separate work; no Ratex pilot began here.


## 27. Release 0.8.1 - Codex Hook Repair

Date: 2026-10-29. Isolated branch: `fix/codex-hook-upgrade-081`, base `48b0889`.
The dirty primary checkout is outside this release boundary.

Observed failure: project hook routing invokes macOS Python 3.9.6; the legacy
Core adapter imports `datetime.UTC`, so both tool hooks exit 1 before dispatch.
The global caveman hook exits 0. Updating the global Alpha-Wiki package alone
preserves this existing adapter and therefore does not repair the project.

| Task | Result | Acceptance |
| --- | --- | --- |
| HOOK-001 | Reproduce the Python 3.9 import failure and retain the exact legacy fixture | Before repair: exit 1; after repair: five lifecycle events start on system Python |
| HOOK-002 | Explicit checksum-based configured-adapter refresh | Preview writes nothing; custom hooks/routing stay unchanged; repeat writes nothing |
| HOOK-003 | Doctor uses actual configured interpreter and arguments | Import errors and advisory failures fail; custom wrappers are reported without execution |
| HOOK-004 | Bound maintenance and avoid read-only refresh | Read commands do no graph work; wiki writes still refresh; session-end fits old routing |
| HOOK-005 | Native OpenCode v2 installer and integrity checks | 16 skills/commands, repeat safety and user-modification preservation |
| HOOK-006 | Publish and upgrade Codex, Claude and OpenCode | Record source/tag/Release, local gates and installed versions after execution |

All HOOK-001 through HOOK-006 tasks are DONE within the acceptance below.
No hosted CI or live-agent reasoning acceptance is inferred from local tests.

Local acceptance before publication:

- Full suite: 402 tests passed. Final changed-scope rerun: 91 passed.
- Release smoke PASS: fresh Claude/Codex doctor, ingest/query/status/review,
  canonical document worker and Mermaid/DOT/HTML exports.
- Release audit READY: 8 pass, 0 warn, 0 fail. Wiki lint: 0 errors, 0 warnings.
  Claude marketplace validation and skill frontmatter validation passed.
- The reported Core worktree now reports doctor 21 pass, 3 warnings, 0 failures;
  warnings concern pre-existing Claude import, optional governance and wiki links.
- Five Core worktrees passed all five configured lifecycle commands under system
  Python 3.9.6. SessionEnd took 1.29-1.76 seconds within existing three-second
  routing. Read-only wiki calls left generated graph bytes unchanged.
- Main Core runtime is updated with its existing wiki-engine rstrip customization
  merged explicitly. Original managed files are backed up outside the checkout.
  Product configuration, source wiki, raw evidence and hook routing are preserved.
- GitHub's prior plugin-ci run 39332542573 never started its steps: annotation
  states “The job was not started because your account is locked due to a billing
  issue.” Local acceptance does not claim hosted CI/Pages success.


Publication and installation receipt:

- Fix commit `97ff78d35658bc65f8beb1d017d42dd021883cb7`; PR #2 merged into public
  main as `6ea1555f411e8d2ca4d31c69eced1ea25517b63a`.
- Annotated tag `v0.8.1` points to that merge. GitHub Release published on
  2026-10-29 with source distribution and wheel:
  https://github.com/yura4gus/alpha-wiki-creator/releases/tag/v0.8.1
- Downloaded source archive SHA-256 matches the local build:
  `2d02bd76da8afd89659f5efa30398df3c2499d90ae709b1e559f6a20b95df18d`.
  Its clean extraction passed the same 91 changed-scope tests.
- Codex `alpha-wiki@plugins-cli` is installed/enabled at
  `0.8.1+codex.local-20261029134737`, with 16 skills and no managed standalone
  duplicates. Installed doctor reports 21 pass, 3 warnings, 0 failures for the
  originally reported Core worktree.
- Claude `alpha-wiki@alpha` is installed/enabled at `0.8.1`; its cache records
  source merge `6ea1555f411e8d2ca4d31c69eced1ea25517b63a` and 16 skills.
- OpenCode v2.1.4 has Alpha-Wiki 0.8.1 with 16 native skills and 16 commands;
  integrity checks pass and a repeated installation plans zero writes. Installed
  doctor reports 17 pass, 2 warnings, 0 failures for the same Core worktree.
- Main Core also passed all five actual lifecycle commands, with SessionEnd at
  1.26 seconds. An isolated real wiki write rebuilt the graph; read-only calls
  left graph bytes unchanged. All six observed UTC-regression copies are repaired.
- The repository's own Codex adapter is synchronized with the released asset.
  Four local Claude session scripts were missing in the linked release checkout
  when Claude reused primary local settings; restore the bundled scripts without
  changing routing. These repository adapters do not change the release assets.
- Installation backups: `~/.codex/backups/alpha-wiki-before-081-20261029`.
  Project runtime originals: `/tmp/alpha-wiki-081-project-backups`.
- Current PR CI also failed before any step: run 40884991421 has the same billing
  lock annotation. Source/Release/client rollout is complete; GitHub Actions and
  Pages remain externally blocked by the account billing state. Restart existing
  agent sessions to load updated skill instructions.

<a id="xplan-harness-alpha-wiki"></a>

## 28. xPlan + Harness² + Alpha-Wiki

Date: 2026-11-07. Integration baseline: public main `d34c302`, Alpha-Wiki
0.8.1. Claude's candidate repair and the integration pilot have separate
acceptance. See section 27 for the released Codex repair and its evidence.

### Existing Adoption

- xPlan already tracks engineering work for [RateXAI H2REC](https://plan.value8.dev/ratexai/H2REC)
  and [4prime X2B](https://plan.value8.dev/ratexai/X2B). Authenticated readback
  confirmed both projects and their columns. H2REC has a dedicated Blocked
  column. X2B represents blockers without that column. The visible project
  list had no dedicated Alpha-Wiki board. This file remains the Alpha-Wiki
  product backlog while an authorized pilot target is identified.
- Installed Google Research [Harness²](https://github.com/google-research/harness2/tree/6868817518876de8fd170c6a8354daca273b6191)
  is pinned to `6868817518876de8fd170c6a8354daca273b6191`. Offline checks
  passed for the RateXAI profile (5 projects, 17 tracks, 6 cases) and 4prime
  profile (3 fixtures). The RateXAI November 6 checkpoint records six Codex
  evidence scenarios with holdouts and a separate OpenCode HTTP 429.
  These are profile and evidence-replay results. The Alpha-Wiki integration
  still needs its own qualification.
- Alpha-Wiki already has bounded source-drift maintenance under DOC-002.
  Keep the optional [AgentOps boundary](../references/agentops-control-layer.md).
  Existing project skills provide pilot inputs, including RateXAI's
  `ratexai-harness` and 4prime's `x2b-harness`.

### Proposed Pilot Contract

| Authority | Owns |
|---|---|
| xPlan | Operational issue identity, assignee, priority, dependencies, and workflow state. Use the project's actual columns and API permission scope. |
| Alpha-Wiki | Canonical project context, accepted decisions, reviewed document changes, provenance, and the journal. |
| Harness² | Agent-quality experiments. Compare a pinned baseline and candidate on the same failure, then validate the candidate on a separate holdout before adopting a versioned change. |
| Git, CI, runtime, and reviewer | Evidence for the exact implementation, build, deployment, and acceptance scopes. The controller accepts the task against its applicable gates. |

Run one vertical pilot on an existing bounded issue. Start from owner intent,
source and acceptance criteria. Bind the xPlan project ref and issue ID to a
repository, SHA or worktree snapshot, scope, evidence level, and run ID.
Execution returns evidence and remaining work. A context worker runs
`document_worker plan` on affected sources and produces a reviewed patch or
`NO_CHANGE`. A reviewer checks provenance, scope and acceptance independently.
The controller approves the wiki apply and the allowed xPlan transition.
Review the readback in both systems and keep the same issue on reopen.

Keep process state distinct from evidence. An issue can be in progress while
its review is pending or a release gate is blocked. Keep unfinished work in
the actual board's mapped column and record the gate, evidence, owner and next
action. Mark Done only after applicable acceptance. Record canceled work
through the board's cancellation path.

### Backlog

Target: local maintenance candidate for CLAUDE-001 and one opt-in integration
pilot for H2-001 through H2-005. Pilot closure requires L3 against the selected
xPlan project and repository. Production rollout is outside this wave.

| ID | P | Status | Owner | Outcome and bounded implementation | Acceptance and current evidence | Depends |
|---|---|---|---|---|---|---|
| CLAUDE-001 | P0 | IN_REVIEW | Runtime maintainer | Register shared routing for this repository. Preserve custom settings. Repair legacy post-write debounce and bound `SessionEnd`. Update doctor and recovery guidance. | Local L2. Claude Code 2.1.314 dispatched all four configured events with status 0 in an isolated project with a spaced path and custom wiki directory. A local model fixture drove Write and the graph reflected it. Configured-command tests cover rapid edits and the upgrade. Installed brownfield settings and live client worktree-switch behavior require a separate acceptance run. | HOOK-002, HOOK-003 |
| H2-001 | P0 | IN_REVIEW | Integration owner | Select one authorized xPlan project and one bounded issue. Pin the public API version, project ref, column map and scoped access. Compare xPlan's existing agent schedules and workflows before adding worker orchestration. | L3 readback of issue identity, revision, assignee, dependencies and mapped states. Record the pilot target and required write authority. Current evidence is authenticated read-only discovery. | [xPlan API 1.10.0](https://plan-api.value8.dev/docs) |
| H2-002 | P1 | IN_REVIEW | Harness and skill maintainer | Exercise existing query, doctor, orchestrate and ingest skills against one known failure and a held-out case. Keep the same task and evaluator across baseline and candidate. Review one instruction or tool change per experiment. | L2 reproducible evidence for startup recovery, task continuation, correct completion and preservation of failed or skipped gates. Record harness and skill versions, results, regressions and human review. Cross-platform receipts stay separate. | QA-001, CLAUDE-001 |
| H2-003 | P1 | CANDIDATE | Context worker and reviewer | Reuse `document_worker plan/apply` for one source-bound scope. The worker proposes a bounded change or `NO_CHANGE`. The reviewer checks sources and required gates. | L3 with the same issue and run ID. Show stale-source refusal, interrupted apply recovery, journal and cited readback, then idle replay with no write. | DOC-002, H2-001 |
| H2-004 | P0 | IN_REVIEW | Sync worker owner | Start with dry-run readback using documented xPlan routes. Record issue revision, source SHA, run and transition. Check the current issue before applying an approved transition. Reconcile after retry, duplicate input or partial failure without creating another issue. | L3 replay exercises duplicate delivery, a conflicting manual change and a failure between wiki apply and tracker write. Confirm readback before retrying an unknown write outcome. Leave accepted wiki changes traceable if the tracker write fails. | H2-001, H2-003 |
| H2-005 | P0 | IN_REVIEW | Controller and QA | Run one complete issue through planning, execution, independent review, memory maintenance, synchronization and reopen. Keep provider and release gates with their existing owners. | L3 linked receipts from xPlan, Git, Harness² and Alpha-Wiki. Exercise accepted, unfinished and reopened work. Report missing receipts by step. | H2-003, H2-004 |

xPlan API 1.10.0 documents `GET /sync/rev` as change markers. The documented
`PATCH /issues/{issueId}` exposes no conditional revision or `If-Match`
parameter. Use change markers to trigger readback. Keep automatic transitions
in dry-run until the pilot proves a conflict-safe write mechanism that protects
manual changes. Until then, the controller reconciles differences and applies
the reviewed status in xPlan.

Use existing xPlan workers or schedules when they meet the pilot contract.
Claude and Codex hooks remain deterministic lifecycle handlers. xPlan Git
webhooks and agent scheduling have separate routes, credentials, and acceptance.
The pilot does not require always-on model calls, a second tracker, a new
service, or a new Alpha-Wiki schema.

### First H2REC Pilot

Execute H2-001 (binding), H2-004 (read-only dry-run), CLAUDE-001 (focused PR),
and H2-005 (one task through reconciliation) in that order. H2-003 supplies
the reviewed context update. Keep the deterministic task quality gate and
cross-client skill parity under H2-003 and H2-002 after the first accepted
closure. Run the Harness² evaluation under H2-002 independently of closure.
Sprint observation and multi-host workers remain deferred.

- **H2-001 — pilot binding complete.** Use existing H2REC-3, “Triage protected
  CI failures.” Authenticated readback pinned the original criteria, issue ID
  47, revision `2026-11-06T14:27:18.927Z`, and the actual board columns.
  The board returned zero agent schedules. Agent workflows returned HTTP 403.
  The issue has no assignee. The local CI evidence worker owns triage. GitLab
  owners retain protected CI and remediation authority. The run records all
  three repositories and SHAs. The primary Data Platform worktree is clean
  at `44a0fbbc1b960e776a690a5fff0ec8b957b45b3a` for both base and result.
- **H2-004 — read-only dry-run passed.** `tools.xplan_dry_run` produced nine
  receipts. The live card proposed Todo → In Progress at startup and
  `NEEDS_OWNER` at reconciliation. Repeat returned `NO_CHANGE`. Replays
  returned `SKIP_CONFLICT` for a manual edit, `STALE_SHA` for an outdated
  review, and `REWORK` for the bound worker. Only the positive synthetic
  acceptance case proposed Done. Final live readback matched the original
  Todo column and revision. Write-side acceptance remains pending.
- **CLAUDE-001 — draft review.** [PR #3](https://github.com/yura4gus/alpha-wiki-creator/pull/3)
  carries the Claude-only release candidate. All 404 local tests passed.
  Native fresh and brownfield probes passed all four hooks. The brownfield
  upgrade preserved custom settings. GitHub Actions failed before running
  its steps because the account is locked for billing.
- **H2-005 — reached reconciliation, delivery gate pending.** Protected
  GitLab checks on the pinned Core and Flink SHAs failed with
  `runner_system_failure`. Data Platform job `119021` failed in dependency
  setup while reaching Debian, before the pytest step. The separate Codex
  review corroborated triage from the supplied evidence. Rerun each protected
  check on its pinned SHA after the runner and CI image owners resolve these
  failures. No live transition is proposed at reconciliation.
- **H2-002 — measured Codex experiment.** One live Harness² Infrastructure
  challenge used the same model, evaluator and recursion budget. The injected
  baseline scored 6/7, the candidate scored 7/7, and reference and candidate
  scored 5/5 on a separate holdout. Candidate status is `READY_FOR_REVIEW`.
  One sample supports review of the candidate, with adoption and cross-client
  parity still pending.

<a id="openflowkit-pilot"></a>

## 29. Alpha-Wiki Architecture and OpenFlowKit Pilot

The [supplied OpenFlowKit specification](alphawiki-openflowkit-v1/SPEC.md) is
proposal evidence. This section owns the execution backlog and actual receipts.
The [pilot runbook](alphawiki-openflowkit-v1/README.md) owns commands. Keep the
existing H2 and Claude tracks in section 28. The Claude-only PR and the
OpenFlowKit release candidate have separate review and acceptance.

Alpha-Wiki retains accepted contracts and the typed wiki graph. xPlan retains
operational task state. OpenFlowKit reads pinned source and renders proposed
views. Git, CI and runtime observations supply delivery evidence. The
Alpha-Wiki Harness² profile runs isolated candidate and holdout exercises.
cmux stays optional as an operator view.

| ID | P | Status | Owner | Scope and acceptance |
|---|---|---|---|---|
| CAN-001 | P0 | IN_REVIEW | Architecture | macOS discovery and offline render passed with OpenFlowKit CLI 0.3.0 on clean Alpha-Wiki `d34c302040c86e0c72780f12d97052a70c76557b`. The snapshot exposed two manifest units, zero discovered service relations, and 92 resolved imports across 40 mapped files. CLI render, conversion and document reopen passed. |
| CAN-002 | P0 | IN_REVIEW | Architecture and QA | Baseline static drift passed. An isolated commit added two Compose services. Drift returned exit 1 and cited `compose.yaml:2` and `:6`. The repo-specific discovery remains a draft. Promote only after source review. |
| CAN-003 | P0 | IN_REVIEW | Alpha-Wiki maintainer | The curated AgentOps state view binds accepted ADR-007 and the observed path resolver to the pinned source. Existing graph and supplied cross-system views have distinct scopes. |
| CAN-004 | P1 | IN_REVIEW | Reviewer | A real OpenFlowKit MCP call passed in an isolated native Claude session with a local model fixture. A separate live Claude reviewer flagged the injected xPlan write edge and cited the exact ADR and code. The preferred OpenCode Go reviewer is pending: V4 Flash returned `provider.no-route` and V4.1 Flash returned HTTP 429 `Go usage limit exceeded`. |
| CAN-005 | P1 | IN_REVIEW | Integration owner | Read-only H2REC-34 overlay pins issue revision, view hash and Git SHA. The live readback returned `NO_CHANGE`; the manual-edit fixture returned `SKIP_CONFLICT`. The local overlay has no xPlan write path. |
| CAN-006 | P1 | IN_REVIEW | Engineering | Exercised the source-bound document maintenance data contract on pinned `7e867e2`. Validated and reopened the curated view. Static discovery reports manifest units. Source hashes detect document drift independently of topology. |
| CAN-007 | P2 | DEFERRED | Operations | Optional cmux result and internal view after pilot acceptance. Keep the projection local and task authority in xPlan. |

The CAN-006 [document maintenance view](alphawiki-openflowkit-v1/architecture/document-maintenance-contract.ofk)
grounds nine data flows in the quickstart contract and the maintenance worker.
On `7e867e2`, discovery found two manifest units and zero service relations.
The repository map resolved 92 imports across 43 files. A single bound
Markdown source edit in a detached fixture left static drift at `PASS`.
The worker rejected the old hash without writing. A fresh plan applied one
edit and one journal record. The identical replay returned `unchanged` and
the next plan returned zero jobs. A reviewed no-change input updated only the
checkpoint. Independent Claude review rejected the injected stale-checkpoint
claim. Follow-up review confirmed all nine flows. The view separates
conditional writes from the checkpoint.

The pinned Alpha-Wiki Harness² replay passed one injected unsupported edge
and two independent holdouts using the real engine and deterministic executor.
The holdouts cover stale source and a supported edge. The result qualifies
the replay and its candidate rule. Live model quality and reviewed adoption
retain separate acceptance under H2-002.

Release candidate 0.8.2 adds a separate CI job for strict validation, offline
render, and a deliberate drift fixture. The package version describes a
candidate until PR review, applicable CI, and publication evidence are present.

Hosted [PR #4 CI attempt 2](https://github.com/yura4gus/alpha-wiki-creator/actions/runs/42502281089/attempts/2)
again stopped before either job ran. GitHub reported the account billing lock.

<a id="agent-factory-v1"></a>

## 30. Agent Factory V1 (Temporal)

Date: 2026-11-15. Execution baseline `fd73821`; verified factory code
`2f9a9dd023286df1fa8a5cb6e5181a8826f60b98` on local branch
`codex/agent-factory-v1`. This section owns the delivery receipt; the package
runbook is [factory/README.md](../factory/README.md) and the release/rollback
record is [factory/RELEASE.md](../factory/RELEASE.md).

The factory keeps the authorities from sections 28–29. Temporal owns durable
execution; xPlan owns issue state (dry-run readback only); Alpha-Wiki supplies
pinned context; OpenCode supplies every model call; Harness² and OpenFlowKit
remain offline receipt producers; Git and the PR adapter supply delivery
evidence. No worker writes wiki, xPlan, Harness² or OpenFlowKit state.

| ID | P | Status | Owner | Scope and acceptance |
|---|---|---|---|---|
| FACT-001 | P0 | DONE | Runtime | One real `opencode run --auto` task on an auto-created local origin. Two steps edited a failing Python project, the real unittest command passed, both checkpoint commits were pushed, live DeepSeek review returned `APPROVE`, and the workflow ended `PR_OPEN`. |
| FACT-002 | P0 | DONE | Runtime | Recovery on the real CLI. A worker killed during step 1 (`exit 137`) was replaced by a fresh work root; step 0 was reused from origin, step 1 ran once, no duplicate commit appeared, and Temporal `Replayer` accepted the history. Cancellation killed the CLI process group and froze a `CANCELED` receipt. A post-push failure retried without a second model call. |
| FACT-003 | P0 | DONE | Reviewer | Live independent review through OpenCode `opencode-go/deepseek-v4.1-flash` (paid): clean diff approved, scope creep rejected, receipt stores `diff_sha256` and `prompt_sha256`. Nonzero exit, malformed JSON, empty findings, empty diff or failed tests never approve. |
| FACT-004 | P0 | DONE | Integration | Receipts from the existing Harness² replay and OpenFlowKit pilot are read, hash-pinned and passed to review/xPlan without running either tool. A live run recorded Harness² `PASS` (3/3 holdouts) and OpenFlowKit `PASS` on `d34c302040c86e0c72780f12d97052a70c76557b`, then xPlan returned `NO_CHANGE` with five evidence refs. |
| FACT-005 | P0 | DONE | Runtime | `agent_factory.launcher up` starts Temporal when absent, runs the worker, admits tasks, applies an explicit `--approve-by` decision and reports state, review, receipt and measured step/test/wall time. The dev server stops with the command; the receipt remains readable. cmux stays a manual view with no execution authority. |
| FACT-006 | P0 | DONE | Release | Factory CI job installs the `harness` extra and passed on Ubuntu with the Temporal CLI. PRs #4/#5/#6/#3 merged in order with `test`, `openflowkit` and `factory` green; v0.8.2 is published. |
| FACT-007 | P1 | DEFERRED | Integration | xPlan write-back needs a conflict-safe conditional write. Keep dry-run until a conditional revision/`If-Match` path is proven. |
| FACT-008 | P1 | DEFERRED | Skills | Versioned GitLab skills registry. Not part of V1; no parallel delivery path was added. |
| FACT-009 | P2 | DEFERRED | Operations | 50–100 workers after load tests. V1 covers three concurrent isolated tasks only. |

### Verification

- Offline factory suite: 41 passed, 11 live tests skipped.
- Live CLI suite: 5 passed in about 130–138 s (success, crash, cancel, retry
  reuse, three concurrent tasks). Concurrency measured 15.8 s for three real
  tasks; each branch changed only its owned directory and each PR number/head
  was distinct.
- Live review suite: 4 passed. Synthetic diffs only; the paid model rejected a
  `deploy/` file outside the owned `app/` path.
- Launcher suite: one command started Temporal, completed an approval, and
  `status` read the frozen receipt after the server stopped.
- Integration run: `PR_OPEN`; receipt `evidence` status `PASS`; step/test
  metrics present; xPlan dry-run `NO_CHANGE`. No duplicate commits, PRs or
  branches were observed and no repository corruption was reported.
- Measured time is stored per step/test and as workflow wall time. OpenCode CLI
  exposes no token/cost figure to this adapter, so none is claimed.
- Real evidence hashes from the integration run: Harness² evaluation
  `b4e66b1fbc2ab96cddf425546a16b2370ef94b4e09bb1d39c53ce27dfaec1908`;
  OpenFlowKit report
  `af7d7084570104ec0accb0e950812e0a02e677598a635bbeb9264bd756345310`.

### Release state

`RELEASED IN v0.8.2`. PRs #4, #5, #6 and #3 merged with green hosted checks;
the factory wheel/sdist ship with the v0.8.2 Release. Temporal Cloud
`alpha-dev.n3kw9` carried one dev smoke workflow; the API key stays outside the
repository. No production deployment, automatic merge or xPlan write was
performed. Remaining P1/P2 work is listed in section 31. Rollback is removal of
the optional `factory/` package; no plugin manifest, hook, skill or wiki schema
changes with it.

<a id="temporal-agent-harness-v1"></a>

## 31. Temporal Agent Harness Integration

Date: 2026-11-16. Worktree `alpha-wiki-agent-factory-20261114`, branch
`codex/agent-factory-v1`, base `56e421d` (PR #6 stacked on PR #5). This section
owns the Harness delivery receipt; the package runbook is
[factory/HARNESS.md](../factory/HARNESS.md) and the release record is
[factory/RELEASE.md](../factory/RELEASE.md).

The Harness is a coordination surface, not a second executor. The existing
`TaskWorkflow` keeps pin → context → OpenCode steps → tests → review → approval
→ PR → xPlan dry-run → receipt. Harness sessions carry typed messages and tool
events; `TaskWorkflow.decide` remains the only approval authority. Every model
call still runs through the OpenCode CLI.

| ID | P | Status | Evidence |
|---|---|---|---|
| AH-01 | P0 | DONE | `temporal-agent-harness[ui]==0.11.0` is an optional extra with exact pin and regenerated `uv.lock`; base install imports no harness or pydantic. |
| AH-02 | P0 | DONE | `FactoryCoordinatorAgent` tools use the existing `validate_batch` + `start_task` path; one `task-<id>` workflow, `REJECT_DUPLICATE` + `FAIL`. |
| AH-03 | P0 | DONE | Typed `submit_task`, `get_status`, `approve_task`, `cancel_task`; approve reaches `TaskWorkflow.decide`, cancel reaches the workflow cancellation path. |
| AH-04 | P0 | DONE | Native session manager/API/console; `/api/agents` ready, doctor all OK; `tests/test_harness_console_live.py` created a session, submitted, observed approval and read `PR_OPEN` over HTTP; browser UI is manual. |
| AH-05 | P0 | DONE | Coordinator and factory workers stopped and recreated; same agent workflow id, new `AgentClient`, unchanged receipt digest; duplicate submit rejected. |
| AH-06 | P0 | DONE | `launcher up --harness` starts Temporal, console/API, coordinator and factory worker, records `stack.json`, and stops process groups; `--task` optional. |
| AH-07 | P0 | DONE | Three real OpenCode tasks through the coordinator in 31.2 s, three live reviews, three PRs, one approval by `harness-operator`, restart/reconnect, no duplicate commits or PRs. |
| AH-08 | P1 | DEFERRED | cmux remains a manual operator view; no reliable automation CLI is assumed. |
| AH-09 | P1 | DEFERRED | Cost telemetry is elapsed time only; OpenCode exposes no per-run token/cost value to this adapter. |
| AH-10 | P1 | DONE | Tests, runbook and factory CI job updated; PR #6 merged after #4/#5 with `factory`, `test` and `openflowkit` green; artifacts ship with v0.8.2. |

### Verification

- Offline suite with the harness extra: 80 passed, 15 skipped.
- Full live run (CLI, review, launcher, harness, Cloud): 94 passed, 1 skipped.
  The skip is the older live review test without its dedicated flag.
- `tests/test_harness_integration.py`: 11.3 s; typed submit/status/approve/cancel,
  no Harness approval events, coordinator restart, duplicate rejection.
- `tests/test_harness_live.py`: 31.2 s; three real OpenCode tasks, three live
  reviews, three PRs, approval by `harness-operator`, both workers restarted,
  new `AgentClient` reconnected, receipt digests unchanged.
- `FACTORY_LIVE_HARNESS_STACK=1`: console, coordinator and factory worker start
  and stop cleanly; `/api/agents` and task-queue pollers ready.
- Console API: `tests/test_harness_console_live.py` (5.5 s) created a real
  session, submitted a task, observed `AWAITING_APPROVAL`, approved it through
  the Console, and read `PR_OPEN` with a frozen receipt. The browser UI is
  manual, not a separate automated test.
- Cloud: `alpha-dev.n3kw9` fake-agent workflow `task-cloud-smoke-2b6483cc18`
  reached `PR_OPEN`; receipt digest
  `b949325b6835e7950aa380d5ff378e0cc9198c0ec5fdaed7ee95aa9fff894774`;
  duplicate start rejected; no API key in receipt, PR registry or history.
- Local loopback stays plaintext even when `TEMPORAL_API_KEY` is exported;
  explicit local address wins over a Cloud profile. The Cloud test proves the
  exception: a non-loopback target keeps namespace/key/TLS.

### Boundaries and gaps

- No Harness approval queue: Harness tool approvals are skipped, and the
  Console's `approve_task` forwards to the existing workflow Update.
- No model calls, provider SDK or credentials were added by the Harness layer.
- The console is a loopback-only operator surface without authentication.
- Harness 0.11.0 is pre-1.0; upstream releases are marked pre-release. Upgrade
  by re-pinning, regenerating the schema and rerunning the DoD tests.
- cmux, cost telemetry and a full browser submit/approve acceptance remain P1.

Release state: `RELEASED IN v0.8.2`. Hosted CI passed for #4, #5, #6 and #3; the
factory wheel/sdist are attached to the v0.8.2 Release. No production
deployment, automatic merge or xPlan write was performed. Remaining P1/P2:
cmux automation, cost/token telemetry, full browser UI automation, xPlan
write-back, GitLab skills registry and 50–100 worker scale.

<a id="remote-factory-sprint-20261125"></a>

## 32. Remote Agent Factory Execution Sprint

Date: 2026-11-25. Baseline release `v0.8.2` (`dc9f768`). Railway is the
lightweight control plane; dedicated servers provide external compute; Temporal
Cloud `alpha-dev.n3kw9` is the durable execution backend. Private project,
service, volume and credential identifiers stay in the operator record
`~/.config/alpha-wiki-factory/railway-agent-factory-control-20261124.md`, not
in this repository.

| Component | Placement |
|---|---|
| ITSPlan / xPlan | Existing Railway deployment (read-only binding) |
| Harness coordinator, API/Console | Railway, private, no public domain |
| Coding worker | Railway, `factory-code` |
| Batch worker | External compute, `bsc-batch` |
| OpenCode | Pinned v2.3.0 inside the Railway runtime, paid model |
| Temporal | Existing Cloud namespace `alpha-dev.n3kw9` |

### Gates

| Gate | Status | Evidence |
|---|---|---|
| `RAILWAY_FACTORY_DEPLOYED` | PASS | Two pilot services, one replica each, persistent `/data` volume, restart `ALWAYS`; no public domains. |
| `RAILWAY_OPENCODE_READY` | PASS | OpenCode 2.3.0, paid `opencode-go/deepseek-v4.1-flash`, `HOME=/data/home`, private loopback/serve; no competing compute-host server. |
| `TEMPORAL_POLLERS_ACTIVE` | PASS | Exactly one workflow+activity poller each on `factory-code` and `factory-coordinator`; one external `bsc-batch` poller. |
| `ITSPLAN_TASK_BINDING_PASS` | BLOCKED | `plan-api.value8.dev` returns 401 and the ITSPlan Railway project is not visible to the authorized account. Adapter is snapshot-fed and read-only; no write path. |
| `REMOTE_CODING_E2E_PASS` | PASS | Railway task `task-railway-final-20261124T225707Z` on deployment `4a7d018`: paid model, tests pass, independent review `APPROVE`, approval by `railway-operator`, `PR_OPEN`, receipt digest `7eaf596a…8f4e`. |
| `EXTERNAL_BATCH_WORKER_PASS` | PASS | `bsc-batch` poller on external compute; A2 `BatchWorkflow` completed. |
| `RESTART_RECOVERY_PASS` | PASS | Remote batch worker restarted during a slow unit; workflow `batch-acc-restart-20261124T223613Z-b05727`, receipt `ee27bc29…dca5a`, effects `u0,u1`, no duplicate. |
| `MAC_INDEPENDENCE_PASS` | PASS | Remote runs completed with zero local factory/temporal worker processes; Mac only submitted and read back. |
| `REMOTE_FACTORY_READY` | PASS | Railway services healthy, private API, durable state, tested restart/rollback. |
| `REMOTE_OPENCODE_PASS` | PASS | Paid DeepSeek coding and independent review on the Railway runtime. |
| `DETERMINISTIC_BATCH_PASS` | PASS | A2 workflow tests plus real BSC job; no model in batch/recovery. |
| `BSC_0029_CANARY_PASS` | PASS (read-only) | Smallest approved job `JOB-0029-01` through A2: 25/25 DQ checks, outputs read back, receipt `70c8b091…baaa`. Full canary #2 remains BLOCKED on MISSING-1..6. |
| `CHECKPOINT_RESUME_PASS` | PASS | A2 crash/resume test reuses only fenced completed units; remote restart kept `u0` checkpoint and completed `u1` once. |
| `DQ_READBACK_PASS` | PASS | DQ report hash and all declared outputs read back; 25 checks, 0 fail, `READY`. |
| `ZERO_DUPLICATE_EFFECTS` | PASS | Duplicate BSC submit rejected, one `Factory-Step`/PR per coding task, restart effects exactly `u0,u1`. |
| `TELEMETRY_VERIFIED` | PASS | Final task receipt step telemetry 37,355 tokens and review telemetry 22,755 tokens; cost reported `0.0`; missing fields `UNAVAILABLE`. |

### BSC status

- A3 certification matrix: 55 cells, 0 certificate PASS, G1–G21 coverage/DQ
  gaps, revised gap envelope 4,476,880; FINAL-RECOVERY scope 19,715,703.
- A-04 orphan inventory: 25 unreferenced attempt objects, bytes
  `UNKNOWN_NOT_ZERO`; 49 CH UNKNOWN-role rows are named public tables;
  no deletions.
- Canary #2 is `BLOCKED_BY_VERIFIED_DEPENDENCY`: owner GO, executor identity,
  multi-file COW writer, key-sort fix, DQ NULL confirmation and immutable pack
  provenance remain missing. `BSC_V1 = NO`.

### Gaps

- ITSPlan API authorization and project visibility are the only binding blocker.
- Full BSC canary/write path remains blocked; read-only 0029 pack is proven.
- Console is private, no public authentication layer by design.
- Railway offers no hard cgroup limit in the pilot; one replica and
  `FACTORY_MAX_ACTIVITIES=4` bound execution.
- macOS cannot enforce `RLIMIT_AS`; Linux external compute enforces it.
- No new tag was created for this pilot; the accepted candidate is the merged
  main SHA and the recorded Railway deployment.

<a id="revised-code-intelligence-20261223"></a>

## 33. Revised Code Intelligence Qualification And Real Engineering Pilots

Date: 2026-12-23. Owner direction: stop infrastructure development. Railway,
Temporal, ITSPlan, OpenCode and Agent Harness are treated as an already
configured contour; BSC is deferred from the critical path. Prior SpannerCG V2
work remains on Draft MR `!429` (branch `codex/spannercg-code-intelligence-20261222`,
candidate `6a21419dba9869f68d935d324a21e46d6f452b89`); its A1–A10 reports are
historical evidence, not proof of current state. Live MR, issue, credential,
graph and service state must be verified at the start of every task.

### 33.1 Current Priorities

| Component | Decision |
|---|---|
| Alpha-Wiki Core | Keep |
| Railway / Temporal | Use existing deployment |
| ITSPlan / API | Use existing configuration |
| Agent Factory / OpenCode | Run real tasks |
| OpenFlowKit | Develop natively |
| SCIP | Qualify |
| SpannerCG V2 | Prove integrity and utility |
| Harness² | Verify on real development |
| X2B | P0 target project |
| 4Prime | P0 target project |
| BSC V1 Certification | DEFERRED |

### 33.2 SpannerCG Role And Qualification

SpannerCG must not become a new central system. Its role is to improve code
search, dependency and impact-analysis accuracy. The architecture layers are:

| Layer | Responsibility |
|---|---|
| Alpha-Wiki | Requirements, ADRs, verified knowledge |
| OpenFlowKit | Architecture, discovery, impact analysis |
| Native search | Base search |
| SCIP | Precise symbols and references |
| SpannerCG | Optional relationship graph |
| Agent Factory / Harness² / CI | Execution, verification, evidence |

Qualify SpannerCG inside X2B first; do not port it wholesale into Alpha-Wiki
before results are proven:

| Qualification level | What must be proven |
|---|---|
| Integrity | The graph matches the source code |
| Utility | The graph helps an agent solve tasks more accurately and faster |
| Economics | Token/time savings justify infrastructure complexity |

### 33.3 Next Engineering Sprint

#### A1 — SpannerCG V2 Integrity & Recovery (P0)

Repository: `x2b-group/x2b-project`. Source track: MR `!429`, candidate
`6a21419d`. Do not recreate the existing implementation; verify current state
and close remaining defects.

Tasks:

- canonical source paths;
- SCIP indexing for TypeScript, Python and Go;
- duplicate route disambiguation;
- mandatory source anchors;
- incremental indexing;
- snapshot integrity;
- stateless sync;
- interrupted indexing recovery;
- compact MCP ranking;
- bounded continuation;
- check upstream fix PR #39.

Acceptance:

| Check | Requirement |
|---|---|
| Synthetic scenarios | 14/14 PASS |
| Consecutive sync | 20/20 PASS |
| Canonical paths | 100% |
| Mandatory anchors | 100% |
| Unexplained lost relationships | 0 |
| Incremental vs clean full index | Equivalence |
| Interrupted recovery | PASS |
| Fresh installation | PASS |
| Exact source SHA binding | PASS |
| Warm MCP P95 | <= 2 seconds |

Save verifiable graph snapshots, digests, symbol/edge statistics and comparison
results. Outcome: `SPANNERCG_INTEGRITY_PASS` or a list of concrete defects with
reproducible tests.

#### A2 — Native OpenFlowKit × SCIP (P0)

Repository: `yura4gus/alpha-wiki-creator`.

Code zones: `scripts/openflowkit_pilot.py`, `scripts/openflowkit_smoke.sh`,
`docs/alphawiki-openflowkit-v1/`, `factory/src/agent_factory/integrations.py`.

Tasks:

1. Extend existing discovery with precise SCIP references.
2. Verify direct SCIP lookup without SpannerCG and Omni.
3. Connect SpannerCG as an optional provider if it adds value.
4. Preserve Architecture Canvas, drift detection and existing evidence contracts.
5. Implement minimal adaptive routing:

| Mode | Tools |
|---|---|
| FAST | Native search, known files |
| SMART | Alpha-Wiki + OpenFlowKit + SCIP |
| DEEP | Requirements, ADRs, dependencies, SCIP, SpannerCG if needed |

Acceptance:

- FAST graph calls = 0.
- Critical anchor recall >= 95%.
- No mandatory cloud graph database.
- Work continues when SpannerCG is unavailable.
- Existing OpenFlowKit baseline does not degrade.
- No second architecture map or memory system.

#### A3 — X2B Real Engineering Pilot (P0)

Apply the whole system to one real engineering task in X2B using the existing
ITSPlan, GitLab, Railway Factory and Temporal. Verify live service
authorization and MR state at start; do not restore old reports as current
facts.

Candidate task areas: CI/CD and release acceleration (dependency analysis,
pipeline impact, redundant-check removal); Ledger/Custody contracts (precise
source references, architectural integrity); backend release verification
(link requirements, code, tests and runtime evidence). Pick the first pilot
from a current unclosed ITSPlan issue for CI/CD optimization or release
verification; do not intervene in financial operations. Context (verify live):
X2B Backend V46 has an accepted Stage release, PostgreSQL 46/46, protected
release `backend-v1.0.19`; acceleration goals Full QA <= 15 minutes P95 and
Fast MR <= 5 minutes.

Acceptance:

- real issue from ITSPlan;
- Agent Factory execution on Railway;
- exact references to affected files and symbols;
- verified dependency impact;
- real GitLab MR;
- independent review;
- CI acceptance for the exact SHA;
- token and time measurement;
- frozen receipt;
- Alpha-Wiki update after result acceptance;
- do not modify the financial production runtime during agent-system qualification.

#### A4 — 4Prime Real Engineering Pilot (P0)

Prove applicability on a frontend product, not only backend. Choose a current
backlog issue from: onboarding and screen transitions; design system and
component reuse; RU/EN parity; API integration contracts; browser regression QA.

Tasks:

1. Locate implementation through Alpha-Wiki, OpenFlowKit and SCIP.
2. Determine affected components, routes and API contracts.
3. Prepare a minimal diff.
4. Run unit, integration and applicable browser tests.
5. Create a real MR through Agent Factory.
6. Verify the preview deployment if it is part of the task.
7. Write verified knowledge back to Alpha-Wiki.

Acceptance:

- real functional task, not a synthetic fixture;
- no regression of existing user scenarios;
- RU/EN parity;
- mobile and desktop QA;
- GitLab CI PASS;
- evidence matches the exact application version;
- no false claims about working financial integrations.

#### A5 — Independent Benchmark & System Integrity (P0)

This track does not develop SpannerCG; it independently verifies whether the
system needs it. Compare three configurations:

| Configuration | Composition |
|---|---|
| A — Baseline | Alpha-Wiki + OpenFlowKit + Native Search |
| B — SCIP | Baseline + SCIP |
| C — Graph | Baseline + SCIP + SpannerCG |

Use identical models, source SHA, requirements, budgets and evaluation
criteria. Benchmark: 2 FAST tasks, 2 SMART tasks, 2 DEEP tasks, 3
configurations = 18 initial runs. Include real engineering tasks from X2B and
4Prime.

| Metric | Target |
|---|---|
| Critical recall | >= 95% |
| Mandatory anchors | 100% |
| Critical false-safe | 0 |
| SMART/DEEP input tokens | >= 15% reduction |
| Discovery time | >= 15% reduction |
| Engineering correctness | No regression |
| FAST graph calls | 0 |
| Duplicate effects | 0 |

Decision rule: if SCIP delivers the SpannerCG result with lower complexity, use
SCIP; if SpannerCG materially improves complex tasks, include it only for DEEP;
if neither improves baseline, keep both optional; if integrity is unproven,
SpannerCG is not admitted to production use.

#### A6 — Master Integration & Release (P0)

Close one engineering lifecycle across the existing system:

| Stage | Component |
|---|---|
| 01. What to change? | ITSPlan / Alpha-Wiki |
| 02. Why? | ADR / Business Context |
| 03. Where is implementation? | OpenFlowKit / SCIP |
| 04. What is affected? | Dependency Analysis |
| 05. How to execute? | AgentOps / OpenCode / Temporal |
| 06. How to prove? | Harness² / Tests / CI |
| 07. What works? | Runtime Evidence |
| 08. What to remember? | Alpha-Wiki / Document Worker |

Tasks: reuse existing Railway, Temporal and ITSPlan settings; verify their
availability with one startup preflight without reconfiguration; combine A1–A5
results; close existing roadmap H2 and CAN items using actual evidence; run
integration QA; prepare the next release candidate; update existing Railway
deployments after release gates pass.

### 33.4 Execution Order

Wave 1 — Qualification and start of real work: A1 SpannerCG Integrity; A2
OpenFlowKit + SCIP; A3 X2B real task on current baseline; A4 4Prime real task
on current baseline.

Wave 2 — Comparison: A5 independent benchmark; compare X2B and 4Prime results;
decide whether SpannerCG is needed.

Wave 3 — Release: A6 integration, regression QA, release; update the existing
control plane.

### 33.5 Final Release Gates

- [ ] `SPANNERCG_INTEGRITY_QUALIFIED`
- [ ] `CODE_INTELLIGENCE_PROVIDER_SELECTED`
- [ ] `X2B_REAL_TASK_DELIVERED`
- [ ] `4PRIME_REAL_TASK_DELIVERED`
- [ ] `ENGINEERING_LIFECYCLE_E2E_PASS`
- [ ] `INDEPENDENT_BENCHMARK_COMPLETE`
- [ ] `VERIFIED_KNOWLEDGE_UPDATE_PASS`
- [ ] `RAILWAY_RUNTIME_REGRESSION_PASS`
- [ ] `RELEASE_CANDIDATE_ACCEPTED`

BSC V1 is outside this release scope. Preserve all BatchWorkflow, checkpoint,
DQ and certification-matrix work for a future return to that track. The main
outcome of the sprint is not the number of components built, but two actually
completed engineering tasks with proven integrity, measured effectiveness and
a clear decision on SpannerCG's role.

<a id="engineering-qualification-20261223"></a>

## 34. Engineering Qualification & Real Delivery (Owner Revision)

Date: 2026-12-23. This owner revision refines section 33; where they
conflict, this section wins. The infrastructure stage is complete within the
current scope. Railway, Temporal, ITSPlan, Agent Factory, OpenCode and Agent
Harness are an existing execution environment, not deliverables. The sprint
must prove that the combined engineering system delivers real changes faster,
more accurately and with less repeated work.

### 34.1 Scope Freeze

| Decision | Components |
|---|---|
| USE_EXISTING | Alpha-Wiki Core, Railway control plane, Agent Factory, Temporal, ITSPlan/API, OpenCode, Agent Harness, Harness², GitLab/GitHub integrations, native hooks, Document Worker |
| QUALIFY | OpenFlowKit discovery, SCIP TypeScript/Python/Go, SpannerCG V2, Compact MCP, source-bound references, dependency analysis, adaptive discovery, engineering lifecycle, real-task effectiveness |
| DEFERRED | BSC V1 Certification, new BatchWorkflow capabilities, Shared Cloud Spanner, new orchestration services, new knowledge databases, mass Wiki migration, full expensive benchmark |
| NO-GO | New mandatory infrastructure services or databases; new engineering platform |

Preserve existing BSC artifacts, checkpoints, DQ and certification matrix. BSC
is not on this sprint's critical path. Every historical baseline value
(Alpha-Wiki release/main, X2B MR/pipeline, benchmark numbers, CI status) must
be re-verified in startup preflight before use.

### 34.2 A1–A6 Sprint Tasks

The task definitions in section 33 remain the work breakdown, with these owner
revisions:

- **A1 — SpannerCG V2 Integrity & Recovery:** also prove real Omni recovery
  (previous valid snapshot, candidate snapshot, SHA-256 digests, corruption
  detection, controlled rollback, fresh installation); compact MCP recall must
  not be lower than upstream on the original 34-query set; duplicate production
  entrypoint errors = 0; stale graph must never be served as current; decision
  is `SPANNERCG_INTEGRITY_PASS` or `SPANNERCG_INTEGRITY_FAIL`; stateless sync
  stays disabled until a specific pinned fix is qualified.
- **A2 — Native OpenFlowKit × SCIP:** document existing capability discovery;
  direct SCIP lookup covers definitions, symbol identity, references,
  implementations, import relationships, cross-file navigation and canonical
  paths; do not claim a full call graph where SCIP only provides references;
  every new source reference carries provenance and exact SHA; configuration
  stays backward compatible; decision is `NATIVE_SCIP_QUALIFIED` or
  `NATIVE_SCIP_NOT_QUALIFIED`; SpannerCG stays optional until A5.
- **A3 — X2B Real Engineering Pilot:** choose a real current ITSPlan issue in
  order: release verification, CI/CD optimization, test dependency analysis,
  engineering evidence quality, Ledger/Custody contract verification without
  financial writes; never synthesize an issue or pick an already completed
  task; never alter mandatory financial safety tests; record frozen
  requirements, issue ID, run ID, exact baseline/candidate SHA, evidence
  manifest, token/time metrics, independent review, CI on exact SHA, ITSPlan
  reconciliation proposal/readback (no unsafe PATCH; conflict yields
  `SKIP_CONFLICT`/`STALE_SHA`), and verified-knowledge payload; final state is
  `X2B_REAL_TASK_ACCEPTED`, `X2B_REAL_TASK_READY_FOR_REVIEW`, or a concrete
  BLOCKED/FAIL.
- **A4 — 4Prime Real Engineering Pilot:** choose a bounded real current
  ITSPlan issue with an objectively verifiable user outcome (onboarding,
  navigation, design-system reuse, RU/EN parity, API integration contract,
  browser regression); do not perform a full redesign; freeze issue and
  acceptance; deliver actual functional improvement with unit/integration and
  applicable browser tests, RU/EN parity, mobile/desktop QA, design-system
  reuse, real GitLab MR, exact SHA, required CI, preview evidence if in scope,
  independent review, token/time receipts, ITSPlan reconciliation and
  verified-knowledge payload; final state is `4PRIME_REAL_TASK_ACCEPTED`,
  `4PRIME_REAL_TASK_READY_FOR_REVIEW`, or concrete BLOCKED/FAIL.
- **A5 — Independent Qualification & Benchmark:** start in Wave 2 after Wave 1
  results; independent evaluator does not develop evaluated Code Intelligence
  components. Phase 0 is deterministic qualification (existing 34 MCP queries,
  critical anchor dataset, duplicate-route regression, canonical path tests,
  architecture drift fixtures, Harness² challenge/holdout, stale evidence
  tests). Phase 1 bounded screening is 2 FAST + 2 SMART + 2 DEEP tasks across
  X2B and 4Prime x 3 configurations (A baseline, B SCIP, C SCIP+SpannerCG) x 1
  repetition = 18 sessions; real tasks in isolated worktrees with frozen
  pre-task SHA; benchmark sessions do not create live MRs, deployments or
  ITSPlan writes; calibration first, then explicit token budget with headroom
  before each run. Phase 2 targeted confirmation only if screening shows
  additional benefit. Provider decision: `SELECT_NATIVE_SCIP`,
  `SELECT_SCIP_WITH_OPTIONAL_GRAPH`, `RETAIN_NATIVE_BASELINE`,
  `REJECT_UNSAFE_PROVIDER` or `INSUFFICIENT_EVIDENCE`.
- **A6 — Master Integration, Lifecycle & Release:** master agent owns the
  common startup preflight, baseline pinning, issue selection, task ownership,
  isolated worktrees, coordination of A1–A5, duplicate-implementation
  prevention, evidence verification, Exception Gate management, roadmap
  updates, H2/CAN acceptance, integration QA, release candidate, runtime
  regression check and rollout/rollback plan. The eight lifecycle stages
  (Requirements, Context, Implementation discovery, Impact, Execution,
  Verification, Runtime evidence, Verified knowledge) are a contract, not
  eight mandatory tool calls. Update existing Railway deployments only after
  applicable release approval.

### 34.3 Task State Model

Do not create a new task registry or state machine. Map this logical model to
existing ITSPlan and Temporal contracts; keep task, execution, verification
and release states separate:

| Entity | States |
|---|---|
| Task | TODO, READY, IN_PROGRESS, VERIFYING, READY_FOR_REVIEW, ACCEPTED, DONE, BLOCKED, NEEDS_OWNER, REWORK_REQUIRED, CANCELLED, DEFERRED |
| Agent execution | QUEUED, RUNNING, SUCCEEDED, FAILED, CANCELLED |
| Verification | NOT_RUN, RUNNING, PASS, FAIL, BLOCKED |
| Release | DRAFT, QUALIFIED, APPROVED, DEPLOYED, VERIFIED |
| Knowledge | PROPOSED, VERIFIED, SUPERSEDED, STALE |

Invariants: a running agent is not `IN_PROGRESS` without a confirmed run; a
completed agent run is not `DONE`; a successful MR pipeline is not runtime
`PASS`; `READY_FOR_REVIEW` is not `ACCEPTED`; `ACCEPTED` is not `DEPLOYED`;
`DEPLOYED` is not `VERIFIED`; an exception is not `PASS`; missing evidence is
not success. ITSPlan reconciliation stays read-only if conditional
revision/`If-Match` update is unavailable; propose state, read back, return
`SKIP_CONFLICT` on conflict and `STALE_SHA` on stale SHA; never perform an
unsafe automatic PATCH.

### 34.4 Exception Gate

Exception classes: `EX-01 AUTH_REQUIRED`, `EX-02 EXTERNAL_DEPENDENCY`,
`EX-03 BUDGET_LIMIT`, `EX-04 STALE_OR_CONFLICT`,
`EX-05 OPTIONAL_PROVIDER_UNAVAILABLE`, `EX-06 VERIFICATION_FAILED`,
`EX-07 INTEGRITY_VIOLATION`, `EX-08 SAFETY_OR_PERMISSION`.

Every exception receipt records: exception ID, task ID, run ID, component,
exact SHA, failed gate, root cause, evidence reference, impact, retry
eligibility, fallback, owner action, resolution criteria, expiration/review
point and final disposition. Allowed dispositions: `RETRY` only for
reproducibly transient failure; `FALLBACK` only if mandatory guarantees stay
intact; `NEEDS_OWNER` for authorization/budget/owner decision; `BLOCK` where
continuation would violate integrity, security or mandatory acceptance;
`DEFER` only for optional capability; `REWORK` for implementation candidate
defects. Non-waivable gates: financial safety, secret protection, exact SHA
binding, evidence integrity, mandatory tests, required independent review,
production authorization, critical false-safe and unauthorized external
effects. Owner may change task scope but cannot turn an unverified fact into
verified evidence.

### 34.5 Definition Of Done

Capability DoD: existing implementation checked; purpose documented; source
provenance verified; deterministic regression PASS; accuracy targets met;
integrity PASS; fallback PASS; performance measured; security checked;
additional utility established or capability kept optional; evidence saved;
existing roadmap updated.

Real-task DoD: real issue; frozen requirements; acceptance criteria; exact
baseline SHA; agent execution receipt; actual implementation diff; verified
impact; required tests PASS; independent review accepted; required CI PASS on
exact SHA; applicable runtime/preview evidence; no unauthorized effects;
token/time metrics; evidence manifest; verified knowledge update;
reconciliation receipt; required owner acceptance. If any mandatory criterion
is open, the task is not DONE.

Sprint DoD: Code Intelligence integrity decision; native SCIP qualification
decision; provider selection decision; X2B real task accepted; 4Prime real
task accepted; engineering lifecycle E2E PASS; independent benchmark
completed; verified knowledge update PASS; existing runtime regression PASS;
release candidate accepted; existing roadmap updated; all exceptions
classified. BSC V1 is outside sprint DoD.

### 34.6 Final Qualification Gates And KPI

| Gate | Requirement | Gate | Requirement |
|---|---|---|---|
| G01 | `STARTUP_PREFLIGHT_COMPLETE` | G09 | `ENGINEERING_LIFECYCLE_E2E_PASS` |
| G02 | `CANONICAL_BASELINE_VERIFIED` | G10 | `INDEPENDENT_BENCHMARK_COMPLETE` |
| G03 | `SPANNERCG_INTEGRITY_QUALIFIED` | G11 | `VERIFIED_KNOWLEDGE_UPDATE_PASS` |
| G04 | `NATIVE_SCIP_QUALIFIED` | G12 | `ITSPLAN_RECONCILIATION_PASS` |
| G05 | `CODE_INTELLIGENCE_PROVIDER_SELECTED` | G13 | `RAILWAY_RUNTIME_REGRESSION_PASS` |
| G06 | `X2B_REAL_TASK_DELIVERED` | G14 | `INTEGRATION_QA_PASS` |
| G07 | `4PRIME_REAL_TASK_DELIVERED` | G15 | `RELEASE_CANDIDATE_ACCEPTED` |
| G08 | `INDEPENDENT_REVIEW_ACCEPTED` | | |

Gate statuses: `NOT_RUN`, `RUNNING`, `PASS`, `FAIL`, `BLOCKED`,
`NOT_APPLICABLE` (requires scope justification). A SpannerCG `FAIL` is not
rewritten as `PASS`; G05 may still pass with a proven safe native/SCIP
provider.

KPI targets: real engineering tasks accepted 2/2; mandatory source anchors
100%; critical recall >= 95%; precision >= 90%; critical false-safe 0;
unexplained graph loss 0; SMART/DEEP uncached tokens reduction >= 15%;
SMART/DEEP discovery time reduction >= 15%; FAST regression <= 5%; FAST graph
calls 0; duplicate external effects 0; token budget overshoot 0; new mandatory
services 0; new mandatory databases 0.

### 34.7 Execution Waves, Benchmark Measurement And Final Report

Wave 0: master startup preflight, actual baselines, issue selection, roadmap
and ownership, frozen acceptance. Wave 1: parallel A1 SpannerCG integrity, A2
native SCIP, A3 X2B real task on existing safe baseline, A4 4Prime real task on
existing safe baseline; A3/A4 do not wait for SpannerCG. Wave 2: A5
deterministic qualification, bounded screening, provider comparison,
economics, provider selection. Wave 3: A6 consolidation, lifecycle evidence,
Document Worker, ITSPlan reconciliation, integration QA, release candidate.
Wave 4: release only after applicable gates and owner approval; no Shared
Cloud Spanner and no automatic live graph sync.

Benchmark measurement includes uncached/cached/total input tokens,
output/reasoning tokens, actual provider cost if available, discovery and
end-to-end duration, time to first relevant path, tool calls, graph calls,
source files read, critical-anchor recall, precision, correctness, rework,
review findings, critical false-safe, index refresh cost and infrastructure
overhead. Bounded screening acceptance: critical recall >= 95%, mandatory
anchors 100%, precision >= 90%, critical false-safe 0, FAST graph calls 0,
FAST regression <= 5%, SMART/DEEP uncached input reduction >= 15%, SMART/DEEP
discovery time reduction >= 15%, total input regression <= 5%, engineering
correctness not worse, duplicate external effects 0, token budget overshoot 0;
report separately by project, model and task category. 18 sessions are
screening, not final statistical proof.

Master final report sections: startup baseline; existing capabilities reused;
new capabilities qualified; SpannerCG integrity results; SCIP accuracy
results; X2B real delivery; 4Prime real delivery; independent benchmark;
token/time/cost comparison; Harness² verification results; engineering
lifecycle evidence; verified knowledge updates; ITSPlan reconciliation;
exceptions; remaining technical debt; existing roadmap delta; release gate
ledger; final decisions. Final decision vocabulary:
`NATIVE_ENGINEERING_GO`; `SCIP_GO`/`SCIP_OPTIONAL`/`SCIP_NO_GO`;
`SPANNERCG_DEEP_ONLY_GO`/`SPANNERCG_OPTIONAL`/`SPANNERCG_NO_GO`;
`X2B_DELIVERY_ACCEPTED`/`BLOCKED`; `4PRIME_DELIVERY_ACCEPTED`/`BLOCKED`;
`RELEASE_CANDIDATE_GO`/`HOLD`; `PUBLIC_RELEASE_GO`/`HOLD`.

The principal sprint result is two accepted real engineering tasks with proven
correctness and measurable effectiveness, plus verified knowledge accumulated
so the next agent can perform similar work faster. Infrastructure is not a
deliverable.

### 34.8 Operational Readiness Entrypoints And Backlog

Date: 2026-12-23. Owner scope: continue §33–34 into operation; do not start a
new architecture or repeat completed research. The compact operational
entrypoints are maintained in `docs/operations/` and linked from `AGENTS.md`,
`docs/README.md` and this section:

| Entrypoint | Purpose |
|---|---|
| `docs/operations/STARTUP.md` | reading order, 15-point read-only startup preflight, verdicts and known blockers |
| `docs/operations/RUNTIME_REGISTRY.md` | services, endpoints, versions, remote names and verification commands; private IDs stay in private operator records |
| `docs/operations/ACTIVE_PROJECTS.md` | active projects, repositories, verified baselines, backlogs and issue-selection constraints |
| `docs/operations/ENGINEERING_BACKLOG.md` | AW-01–AW-15, CG-01–CG-10 and product programs X2B, 4Prime, AI Infrastructure |
| `docs/operations/READINESS_GATES.md` | `CONTROLLED_OPERATIONAL_READY` criteria, G01–G15 ledger and open Exception receipts |
| `docs/operations/CODE_INTELLIGENCE.md` | Native / SCIP / SpannerCG capabilities, metrics, limitations and provider-decision rule |
| `docs/operations/EVIDENCE_INDEX.json` | machine-readable evidence references: paths, source/candidate SHAs, MR, pipeline and reports |

Tracks: **Track A — Runtime** (AW-01–AW-07: Railway, Temporal, Agent Factory,
ITSPlan, Git/GitHub/GitLab, Harness², Document Worker; live checks are not
replaced by offline smoke). **Track B — Engineering Intelligence** (AW-08–AW-14:
context startup, goal decomposition, dependency planning, parallel execution,
duplicate prevention, session recovery, knowledge feedback, measured process
improvement on real product tasks). **Track C — SpannerCG / SCIP** (CG-01–CG-10
from V3 evidence root `spannercg-v3-evidence-20261223/`: real Omni recovery,
indexing profiles, Compact MCP V3 integration, Import-role discrepancy,
reference-vs-call semantics, benchmark, MR `!429` convergence, 25-debt update,
API→Worker→Verifier anchors, adoption decision). **Track D — Real Projects**
(current programs X2B FBO/V46, X2B CI/CD, 4Prime product engineering, AI
Infrastructure Platform; use existing backlogs and `FBO_ENGINEERING_EXECUTION_CONTEXT_20261223.md`
plus `board-after-engineering-context-sync.json` when their `$W` paths are
resolved; do not create duplicate issues, branches or MRs).

Current verified facts (2026-12-23; re-check live at startup): Temporal Cloud
key rotated with expiry `2027-03-23T09:47:31Z`, but Railway trial expired blocks
runtime refresh and all field queues have 0 pollers (EX-02); local Docker/Omni
metadata storage is read-only so A1/CG-01 live recovery is BLOCKED EX-02; A1
code/integrity checks pass and MR `!429` head `7f554ac69` has conflicts cleared
with pipeline `3239420834` pending; A4 MR `!25` on `4prime-app` (`a6d4bbf`,
pipeline `3238884646` success) is `READY_FOR_REVIEW` with a docs-backlog issue
fallback because no 4Prime ITSPlan project exists; ITSPlan API returns 401 and
X2B-69 is covered by open Draft MR `!449` (`0e2d9c58`, pipeline `3238237214`
success), so duplicate implementation is blocked (EX-04); V3 A2/A3/A4/A5/A7/A9
evidence gives `GRAPH_INTEGRITY_FAIL` (Omni blocked), `SCIP_INCREMENTAL_QUALIFIED`,
`COMPACT_MCP_QUALIFIED` local commit `4b856b29c`, `NATIVE_SCIP_QUALIFIED` fixture
but real artifact missing Import roles, Phase 0 deterministic benchmark only,
and adoption `INSUFFICIENT_EVIDENCE` / provisional `SELECT_NATIVE_BASELINE`.

`CONTROLLED_OPERATIONAL_READY` requires evidence for all eleven items:
reproducible startup; working runtime; real task intake; current-context
recovery; goal and dependency decomposition; parallel execution; independent
acceptance; recovery after interruption; verified knowledge update; backlog
synchronization; and at least one measured engineering-process improvement
(see `docs/operations/STARTUP.md` and `READINESS_GATES.md`). Report each result
as: `Task ID | Project | Status |
Source SHA | Candidate SHA | MR | Pipeline | Evidence path | Started UTC |
Finished UTC | Next action`. Do not create separate long reports where a
structured receipt is sufficient. The main outcome is an operable Alpha-Wiki
governing real engineering delivery.

### 34.9 Performance Benchmark And Engineering Control Center

Date: 2026-12-23. Two parallel tracks extend §33–34 without a new architecture:

- **Track E — Real Engineering Benchmark:** protocol in
  `docs/operations/BENCHMARK_PROTOCOL.md`, backlog `BENCH-00`–`BENCH-07` in
  `docs/operations/ENGINEERING_BACKLOG.md`. Compare ordinary agent development
  (native OpenCode/rg/git) with Alpha-Wiki Core/OpenFlowKit, direct SCIP and
  SpannerCG on one real unfinished engineering task from the X2B execution
  context (`ses_d6759af04ffekF92Xynw4uwC13`), using identical model, settings,
  frozen baseline SHA, acceptance criteria and isolated worktrees; no live
  MR/ITSPlan writes; SpannerCG arm D is inadmissible until integrity PASS
  (currently EX-02). First pilot is one task/four arms; then reproduce on three
  tasks. Measure outcome/cost/time/correctness, not only MCP latency; report
  exact provider token/cost data or `UNKNOWN`.
- **Track F — Engineering Control Center:** plan in
  `docs/operations/CONTROL_CENTER.md`, backlog `CC-01`–`CC-16`. Operator
  dashboard over existing authorities (OpenCode, Agent Factory/Temporal,
  ITSPlan/X-Plan, GitLab/GitHub, Railway, Harness², Alpha-Wiki, evidence
  receipts); MVP is a local command/JSON dashboard without a new task manager,
  memory store, heavy service or mock data. Missing/unreachable live sources
  display `UNKNOWN`; activity metrics (LOC, commits, files) are not proof of
  effectiveness.

### 34.10 First Real Benchmark Result (X2B-69)

Date: 2026-12-23. First protocol pilot on live ITSPlan `X2B-69` (baseline
`46d46a847127ac7b65807cdd8cbedde67cf09688`, model
`opencode-go/deepseek-v4.1-flash` variant `max`, n=1 per arm; screening only).
Full report: `docs/operations/BENCHMARK_RESULTS_X2B-69.md`.

| Arm | Oracle | Blind review | Wall s | Uncached input | Tool calls |
|---|---:|---|---:|---:|---:|
| A Native Control | PASS 9/9 | ACCEPT #2 | 340.5 | 123,501 | 59 |
| B Alpha-Wiki + OpenFlowKit | PASS 9/9 | ACCEPT #1 | 484.8 | 167,531 | 89 |
| C Alpha-Wiki + OpenFlowKit + SCIP | FAIL 8/9 (C07 docs wording) | ACCEPT #3 | 356.8 | 143,370 | 75 |

Decision for this task class: `RETAIN_NATIVE_BASELINE`; Alpha-Wiki/OpenFlowKit/
SCIP remain optional; SpannerCG arm D blocked EX-02. BENCH-07 deferred pending
owner disposition of existing Draft MR `!449`; do not duplicate MR or provision
CI digest from benchmark. Repeat on three different real tasks before
generalizing; n=1 is not statistical proof and provider cost is `UNKNOWN`.


### 34.11 Quality First Methodology Correction

Date: 2026-12-23. Owner correction: Alpha-Wiki is an engineering memory, discipline and
quality system, not a token-saving tool. Speed, tokens, tool calls and cost are secondary;
95% of qualification weight is task accuracy/goal completion (25%), code/architecture quality
(20%), context retention/application (20%), product/business quality (15%), rework
minimization (10%) and autonomy/discipline (5%); speed/resources are 5%. Critical failures in
financial integrity, security, architecture, mandatory acceptance, exact SHA/evidence
integrity, mandatory tests, required independent review, production authorization, critical
false-safe or unauthorized external effects reject regardless of score.

New canonical contracts: `docs/operations/QUALITY_METRICS.md` (Q01–Q15, weights, critical
rejection, verdict rules), `docs/operations/LONGITUDINAL_BENCHMARK.md` (six-session
architecture→implementation→requirements-change→agent-switch/recovery→QA→release acceptance),
`contracts/engineering-quality.schema.json`. Backlog `QUAL-01`–`QUAL-13` is recorded in
`docs/operations/ENGINEERING_BACKLOG.md`.

X2B-69 original measurements are preserved unchanged; reassessment in
`docs/operations/BENCHMARK_RESULTS_X2B-69.md` separates preliminary quality lead (B:
Alpha-Wiki + OpenFlowKit — oracle 9/9, blind review #1, +425/−22 LOC vs Native +491/−19) from
resource lead (A: Native — fastest/lowest tokens). The previous resource-oriented
`RETAIN_NATIVE_BASELINE` reading is superseded for quality assessment; overall provider
selection is `INSUFFICIENT_EVIDENCE` pending the longitudinal benchmark. No longitudinal,
quality-goal or final qualification result is claimed; the methodology update itself is not
evidence of improved quality.


### 34.12 AlphaDev V1 — X-Plan Native & Engineering Analytics (Owner Correction)

Date: 2026-12-23. Product architecture correction: **X-Plan / ITSPlan is the Engineering Control
Center** (projects, roadmap, goals/milestones, tasks, agent assignment/execution/sessions/subagents,
context references, code changes, quality/CI/Harness²/review, acceptance, blockers, recovery/handoff,
release/deployment/smoke); **AlphaDev Analytics is the Engineering Intelligence interface** for
development quality, code analytics, agent analytics, model performance and resource usage. Do not
build a second task manager, backlog, roadmap or analytics database/microservice without proven
need; do not modify X-Plan without confirmed capability and authority. Existing CLI dashboard
`scripts/operator_dashboard.py` is a provisional local telemetry/analytics prototype; standalone
full Control Center is deferred P2.

Priorities: **P0** Unified Engineering Standard (AD-01–AD-06), X-Plan Native Integration
(A07.1/A07.2), System Qualification QUAL-05–13; **P1** AlphaDev Analytics MVP (A07.3–A07.7:
Overview, Code, Agents, Models; quality cross-cutting; Shadcn/Indigo light/dark progressive
disclosure) and Model Performance by task class (Backend, Financial, Frontend, Architecture,
Refactoring, DevOps, Code review, Long-running); **P2** standalone Control Center deferred.

Unified engineering data lineage: Project → Task → Agent Run → Session → Model → Commit → MR/CI →
Acceptance/Evidence. Sources: GitLab/GitHub/Git, OpenCode/Codex, Agent Factory/Temporal, X-Plan,
Harness², Alpha-Wiki/Document Worker, CI artifacts, Railway, provider usage/billing. Reuse existing
PostgreSQL/backend/API/CLI read models; dedupe parent/child usage; preserve provenance/freshness/
exact SHA/evidence; `UNKNOWN` is not zero; separate unique agents, agent runs, sessions and accepted
tasks; LOC/commits/tokens are not quality. Model-performance conclusions require repeated comparable
tasks, not one experiment.

Backlog: `docs/operations/ENGINEERING_BACKLOG.md` Track H (AD-01–AD-08, A07.1–A07.7); QUAL-12 scope
revised to X-Plan integration + basic AlphaDev Analytics. DoD: unified standard connects to real
projects; X-Plan manages tasks and shows engineering execution; Factory/Alpha-Wiki/Harness²/CI/CD
work together; AlphaDev Analytics collects real code/agent/model/quality metrics; QUAL-05–13 closed
with evidence on X2B and 4Prime; X-Plan capability verified before integration; standalone Control
Center deferred. This is a plan/strategy correction, not a qualification result.


### 34.13 Final AlphaDev V1 — Unified Engineering Platform Master Specification

Date: 2026-12-23. This final consolidated master specification replaces the previous two AlphaDev master prompts while preserving existing task IDs, research results, engineering artifacts, evidence, roadmap and backlog. Execution principle: **STANDARDIZE → REUSE → SIMPLIFY → INTEGRATE → VERIFY**; **Quality First**.

**Target:** `Controlled Operational Ready` proven on real engineering (X2B and 4Prime), not a new infrastructure program.

#### Architecture and interfaces

- **AlphaDev** — unified engineering platform/standard/integration layer.
- **X-Plan / ITSPlan — Engineering Operations (P0 primary control plane):** projects, goals, roadmap, milestones, tasks, agent assignment, execution/sessions/subagents, context refs, branch/worktree/commits/MR, CI/tests/Harness²/independent review, acceptance, blockers, recovery/handoff, release/deployment/smoke. No second task manager/roadmap/backlog; extend only through verified X-Plan APIs/custom fields/webhooks/extensions.
- **AlphaDev Analytics — Engineering Intelligence (P1):** minimal read-only analytics MVP with four screens: **Overview** (projects, unique agents, runs, completed/accepted tasks, first-pass acceptance, commits, MR, deployments, tokens, cost, trend), **Code** (commits/files/LOC by category incl. generated/lockfiles, MR lifecycle, review, tests, complexity/duplication, architecture compliance, regressions), **Agents** (active/unique agents, completed runs, sessions/subagents, accepted tasks, first-pass/rework, recovery, context continuity, trends), **Models** (provider, exact model ID/version/reasoning profile, role, task class, tokens input/output/cache/reasoning, actual cost, accepted outcomes, quality/first-pass/rework/context/model comparison). Global filters: project, repository, period, model, agent role, task class, engineering mode. UI target: Shadcn UI, Indigo, light/dark, compact desktop-first typography, progressive disclosure, explicit loading/empty/stale/error/disconnected states; no decorative charts/artificial readiness percentages. Each metric drills to primary evidence.
- **Existing stack reused:** Alpha-Wiki (memory/context/rules), Agent Factory (agent creation/assignment/execution), Agent Ops (lifecycle/monitoring/recovery where present), OpenFlowKit (engineering workflows), Harness² (independent verification/acceptance), Document Worker (knowledge synchronization), Temporal (reliable orchestration/recovery), OpenCode/Codex (execution), GitLab/GitHub (code/MR/CI), PostgreSQL (existing data/read models), Railway (existing runtime/deploy), native Git/search (default code discovery), SCIP (optional), SpannerCG (optional only after integrity qualification). No separate interface per internal component; no new event broker/warehouse/microservices/DB without proven need.

#### Unified engineering flow

`1. Setup (AlphaDev standard) → 2. Plan (X-Plan: goal/roadmap/task/acceptance) → 3. Context (Alpha-Wiki rules/knowledge/architecture decisions) → 4. Execute (Factory/OFK/Temporal agents/subagents/code/checkpoints) → 5. Verify (tests/CI/Harness²/independent review) → 6. Deliver (MR/merge/approved deployment) → 7. Accept & Learn (X-Plan acceptance + Alpha-Wiki knowledge feedback)`.

#### Responsible directions (preserve IDs; sub-tasks in backlog)

| ID | Owner | Scope |
|---|---|---|
| AD-01 | Architecture Lead | component/runtime/API/repository/read-model audit; remove duplicate responsibility/state; unified identity of project/task/agent/session/model/evidence; restore required runtime integrations; update canonical architecture/roadmap/backlog |
| AD-02 | Standards Engineer | unified minimal project setup (audit existing manifests first; proposed `alphadev.yaml` example with version/project/profile/git/planning/standard/quality is unapproved until compared to existing contracts); AGENTS.md baseline; code/architecture/Git conventions; quality/agent profiles; idempotent bootstrap/conformance |
| AD-03 | DevOps Engineer | audit/reuse existing LVH CI templates; central versioned GitLab CI (GitHub Actions compatible adapter only if needed); unified CI flow Validate→Test→Build→Deploy→Verify; Fast MR/Full QA/Deploy profiles; one reproducible build artifact per exact SHA; preserve security/financial/architecture gates; no duplicate deployment routes; never local PASS claimed as production PASS |
| AD-04 | Agent Engineer | audit existing Factory/Agent Ops/OFK/Temporal; centralized versioned prompt library (`startup/plan/implement/review/test/release/handoff/recover`); automatic context assembly (Base prompt + Project Standard + Task Spec + relevant Alpha-Wiki context + repo state + acceptance criteria); X-Plan task binding; parent/child sessions; worktree/branch ownership; checkpoints/heartbeat/cancel/recovery; automatic execution evidence; no conflicting duplicate agents |
| AD-05 | Knowledge Engineer | Alpha-Wiki canonical memory; context accuracy/staleness/source SHA; architecture decision retention; multi-session handoff; known-error registry/prevention; knowledge feedback after accepted result; project isolation; no assumptions as verified facts; no wholesale memory dump per session |
| AD-06 | Quality & Performance Engineer | Harness² independent verification; Quality First weights (25/20/20/15/10/5/5), critical rejection; complete QUAL-05–13; A Native vs B AlphaDev Core mandatory, C +SCIP and D +SpannerCG optional after qualification; longitudinal six-session benchmark; model performance by task class separate from system comparison; preserve X2B-69 as screening only; never change acceptance criteria after results |
| AD-07 | Product & Data Engineer | X-Plan native capability audit/integration; native telemetry; AlphaDev Analytics four screens; data lineage, dedupe/provenance/freshness/exact SHA/evidence isolation; `UNKNOWN` not zero; no double-count parent/child usage; distinct unique agents/runs/sessions/accepted tasks; model attribution; A07.1–A07.7 |
| AD-08 | Independent QA Lead | M0 runtime/integration qualification; system acceptance scenarios; verify Factory/Agent Ops/Temporal/X-Plan/Harness²/Document Worker/PostgreSQL/GitLab/GitHub/CI availability; independent exact-SHA acceptance; component vs integrated vs operational readiness distinct; complete QUAL-12/13 |

#### Milestones

M0 Baseline & Runtime (status reconciliation, active workstreams, runtime restore, X-Plan/Factory/Temporal/Harness² verification, source SHA/evidence) → M1 Unified Engineering Standard (project setup/AGENTS/code/CI/prompts/quality profiles) → M2 Integrated Projects (X2B, 4Prime, X-Plan task binding, Factory execution, native telemetry) → M3 Quality Qualification (QUAL-05/06 instrumentation, QUAL-07–09 multi-session, QUAL-10/11 product acceptance, independent benchmark, knowledge feedback, recovery) → M4 Engineering Analytics (Overview/Code/Agents/Models, historical backfill, quality metrics, data integrity QA; may run parallel after telemetry) → M5 Controlled Operational Ready (QUAL-12/13 acceptance, full engineering flow, independent system qualification, roadmap/backlog actualization). Do not mix AlphaDev Core readiness with optional analytics/code-intelligence readiness.

#### Lifecycle and reporting

Task lifecycle: `BACKLOG / READY / IN_PROGRESS / IN_REVIEW / VERIFIED / ACCEPTED / BLOCKED`; verification states: `NOT_RUN / LOCAL_PASS / CI_PASS / STAGE_PASS / PRODUCTION_PASS / UNKNOWN / STALE`. Agent run completion ≠ task completion; CI_PASS ≠ ACCEPTED; merge ≠ production acceptance. Report task ID, project, owner, status, source/candidate SHA, agent/session, MR, CI, acceptance, evidence, blocker, next action; milestone objective/outcomes/accepted/remaining/dependencies/blockers/next; benchmark task class/mode/model/SHA/acceptance/quality/context/rework/resources/review/evidence. No long duplicate reports; use X-Plan/backlog/evidence index; no progress solely by closed task count, commits/LOC/agents/tokens.

#### Final DoD (Controlled Operational Ready)

Unified standard connects real projects (one setup/flow/code rules/CI/prompts/minimal config); working Agent Factory/Agent Ops/OpenFlowKit/Temporal with automatic task binding and recovery; Alpha-Wiki current context, architecture decisions, multi-session continuity, knowledge feedback, known-error prevention; working Harness² independent acceptance, first-pass/rework tracking, real multi-session benchmarks, X2B business acceptance, 4Prime product acceptance, QUAL-05–13 evidence; X-Plan primary operator control plane with tasks linked to agents/code/verifications and blockers with owners/next actions; no second task manager; real analytics data for projects/agents/git/models/quality with correct aggregation/evidence navigation/basic AlphaDev Analytics MVP. This is a plan/contract correction, not evidence of achieved qualification; current gates remain as recorded in `docs/operations/READINESS_GATES.md`.


### 34.14 Engineering Governance Core & Modular Architecture (V4/V5)

Date: 2026-12-24. V4 (Engineering Governance Core) and V5 (Modular Architecture & SOLID) extend
§34.11–34.13 without replacing them: preserve all existing task IDs, audits, evidence, commits and
runtime blockers; no new remote repositories, production/Stage/DB mutations or task manager.
Execution principle remains **STANDARDIZE → REUSE → SIMPLIFY → INTEGRATE → VERIFY** and Quality First.
AlphaDev applies the same canon to itself (`AGENTS.md` Engineering Governance Core & Modular
Architecture Canon) and managed projects.

#### Logical architecture and sources of truth

- **Git** owns versioned canons/policies, OpenAPI/event contracts, architecture rules, SQL design/migrations and ADRs.
- **X-Plan/ITSPlan** remains the only writable task/backlog authority; local schemas store external refs only.
- **AlphaWiki** indexes/retrieves versioned context with source SHA/hash; retrieved historical content cannot silently override current Git canon.
- **PostgreSQL** stores normalized module-owned facts/receipts: schemas `core`, `governance`, `factory`, `context`, `knowledge`, `quality`, `analytics`, `integrations`; one cluster initially; cross-module writes restricted by roles/grants.
- **Engineering Governance Core** is a logical layer over existing components: canon/contract registry, architecture/SOLID checks, SQL/migration/drift checks, coverage governance, context binding/continuity, independent gates and release BOM. No separate microservice per module.
- **Target 11 GitLab repositories** (`alphadev-platform`, `alphadev-contracts`, `alphadev-core`, `alphadev-governance`, `alphadev-agent-factory`, `alphadev-context`, `alpha-wiki-creator`, `alphadev-quality`, `alphadev-analytics`, `alphadev-console`, `alphadev-integrations`) are proposed logical targets only; physical extraction follows ownership/contracts/admission (M0–M5 mapping: inventory/preservation → boundaries → public contracts → internal isolation → repository extraction → platform integration). No repo created or pushed.
- **Release BOM** pins component versions/Git SHAs/artifact digests/contract/database revisions/acceptance evidence; individual component pipelines are not platform qualification.

#### Implemented local foundation (integrated on `main`)

| Task | Integrated commit | Capability / verified local result | Honest gaps |
|---|---|---|---|
| AD-01-ARCH V4 | `cbd1a9e` | `tools/architecture_governance.py`, schema/profiles (`backend-hexagonal` default + frontend/docs/utility), AST/Python+JS import graph, cycles/layer/domain-leak checks, scoped exceptions, exact SHA receipts; 18 tests PASS | AlphaDev utility baseline FAILs with existing debt (module cycles `document_maintenance↔document_worker`, `harness/__init__↔coordinator`; `release_smoke.py` imports `scripts.*`); X2B native check PASS but generic probe PARTIAL; 4Prime probe FAIL under assumed profile (not approved canon) |
| AD-01-DB V4 | `e824f52` | `tools/database_governance.py`, generic/financial profiles, migration ordering/compatibility, expected/reproduced/observed catalog fingerprint + drift, destructive-approval policy, financial writer/RLS/grant checks; 15 tests PASS | X2B static probe only: registry `97ec13a3…` PG46/source44, manifest `d8999daa…`, 46 SQL files hashes match; 24 wrapped/22 unwrapped, 82 destructive static findings, 62 parse warnings; no live/reproduced catalog/DSN → live `NOT_RUN/UNKNOWN`; V46 not executed |
| AD-02-CONTRACT V4 | `3680b0c` | `tools/canon_registry.py`, `alphadev.canon-registry/1`, deterministic discovery/validation, OpenAPI breaking/additive diff, event schema compat, stale refs, exception lifecycle; 26 tests PASS (system Python skips one PyYAML case; 26/26 with runtime PyYAML) | AlphaWiki sample 51 records (39 yaml, 4 JSON Schema, 7 ADR, 1 AGENTS); owners/consumers default UNKNOWN/UNRESOLVED; YAML validation requires PyYAML runtime; X2B/4Prime probes read-only only (X2B checkout dirty); CI enforcement/telemetry wiring pending |
| AD-06-COVERAGE V4 | `109e579` | `tools/coverage_governance.py`, `alphadev.coverage-receipt/1`, coverage.py JSON/Cobertura/LCOV parsing, line/branch/changed-line, exact/stale SHA, dedupe, weighted aggregation, thresholds 80/75/90, regression/critical/exclusions; 25 tests PASS | Real module-scoped coverage of `tools/coverage_governance.py`: line 70.1% (1533/2187), branch 60.57% (762/1258) → gate FAIL honestly; full AlphaDev/X2B/4Prime coverage NOT_RUN; CI wiring pending |
| AD-07-DATA V4 | `36bf4bb` | `tools/governance_data.py`, `alphadev.governance-telemetry/1` normalized read model (canon/contract/architecture/schema/migration/coverage/governance/evidence), provenance/dedupe/freshness/stale-candidate handling, raw future-scoring inputs only; 11 tests PASS | Synthetic fixtures only; no PostgreSQL persistence/API/UI/live adapters yet; no quality/coverage real receipts; no scoring/ranking implemented |
| AD-01-MODULAR V5 | `7db4db2` (+ boundary mapping `21befc7`, `156878d`, `d15bc5b`) | `tools/module_architecture.py`, bounded contexts/ownership map, target 11-repo map proposed-only, measured dependency graph/ratchet; 17 tests PASS; current inventory 89 Python modules, 164 internal edges, 7 third-party deps; baseline 6 violations (1 module cycle `document_maintenance↔document_worker`, 1 context cycle governance↔wiki, 4 forbidden cross-context edges), 0 new; `solid_compliance_percentage=null` | Existing debt visible; governance↔wiki cycle and hidden Factory `xplan._planner` file-path load block extraction; target repos not created; AD-02-SOLID wave in progress |
| AD-01-DATA-BOUNDARIES V5 | `de1aba7` | `database/alphadev/**`: 8 module schemas, 37 tables, 15 read-only views, 8 NOLOGIN roles, ownership matrix/ERD, migrations/grants; `tools/data_boundaries.py`; 11 tests PASS; disposable PostgreSQL 15.17 replay PASS 21/21 (12 cross-module writes/reads denied, idempotency/deferred acceptance integrity/analytics projection checks), temp cluster removed | Not applied to Stage/production/existing DB; live backfill/migration runner integration and backup/restore execution pending; target PostgreSQL 15+ verified later |
| AD-03-MULTIREPO V5 | `cf07d04` | `tools/release_bom.py`, `alphadev.release-bom/1` draft/RC validation, component/contract/database compatibility, artifact digest verification, stale receipt rejection, plan-extraction; 23 tests PASS; local `factory/` extraction candidate in temp preserved 25/25 commits, main untouched | Remote repos/protections/packages/push pending owner; LVH pointer unresolved; compatibility matrix/fixture artifacts synthetic; real assembled platform candidate and integration receipt NOT_RUN |

#### Wave 2 integrated (isolated worktrees from `d15bc5b`, reviewed and merged locally)

| Task | Session | Integrated commit | Capability / verified local result | Honest gaps |
|---|---|---|---|---|
| AD-02-SOLID V5 | `ses_d5b1be1d5ffeWztciu8rLv6f3J` | `c4726a4` (+ boundary `8e50a88`) | `tools/solid_governance.py`, `architecture/solid-policy.json`, schema, 21 tests PASS; 11 principles, 5 profiles; deterministic checks reuse architecture/module validators; behavioral adapter contract suite proves compatible PASS/incompatible FAIL; baseline ratchet; `solid_compliance_percentage=null`; architecture-only repo probe PASS with 5 baselined legacy findings | Static checks cannot prove full SOLID/SRP/OCP/design semantics; qualitative review required separately; ISP/LSP static coverage limited; frontend TS/JS adapter checks rely on architecture/contract suite; module policy baseline still 6 existing violations; no X2B/4Prime probe |
| AD-02-STD V4 | `ses_d5b1be146ffe19Z2kpdYTNjFru` | `2ab7b5d` (+ boundary `c30c9c7`) | `contracts/engineering-profile.schema.json`, `tools/project_standard.py`, 23 tests PASS; fresh `init` generates 16 managed artifacts + `.alphadev/manifest.json`, 15 canon bindings, 9 roles, SEO mandatory for public-web; idempotent `init`/`adopt`; existing-project adoption dry-run preserves all files and reports delta/UNKNOWN; `render-context` resolves GAP-06 | Actual AlphaDev adoption dry-run planned 15 creates/1 preserved/14 UNKNOWN (read-only; not applied); generated API/event skeletons are clearly draft templates, not accepted contracts; per-project adoption/MRs remain project work |
| AD-03-CI V4 | `ses_d5b1be102ffeeWXtgFpVYi18B7` | `9b31965` (+ boundary `de270a5`) | `contracts/ci-governance.schema.json`, `tools/ci_governance.py`, `ci/governance-gates.gitlab-ci.yml`, 26 tests PASS; Fast MR/Full QA/Release gate plans, fail-closed statuses, evidence reuse for exact SHA + compatible env + unchanged input digest, stale/wrong-SHA/regression blockers; template YAML parse OK | No existing GitHub/GitLab pipeline modified; current-repo plans without wired evidence all `NOT_RUN/UNKNOWN` (Fast MR 7, Full QA 9 required, Release 12 required missing evidence); no live CI/runtime timing measured, timing fields are design budgets |
| AD-04/05 V4 | `ses_d5b1be046ffe06BBpoVn1Vtfde` | `36b844d` (+ boundary `8e50a88`) | `contracts/agent-context-binding.schema.json`, `factory/src/agent_factory/governance_context.py`, `tools/context_continuity.py`, 17 tests PASS; canon-aware `build_context` preserved legacy mode + enriched Base/Project Standard/Task/Acceptance/Wiki/Repo/Governance sources; exact SHA/path hash binding; checkpoints/handoffs, delta invalidation, reconciliation, acceptance-bypass block, stale contract detection; historical wiki marked non-authoritative | Existing `test_xplan_dry_run`/`test_worktree_snapshot` regressions NOT_RUN because system Python lacks pytest/click (no installs); Harness coordinator models mirror TaskSpec optional fields pending; workflow records sources only; live X-Plan/Temporal/runtime not tested; no secrets/network |
| AD-07-UI V4 | `ses_d5b1bdff1ffe8LCPsgGUca2v0N` | `7c0a562` (+ boundary `995362d`) | `contracts/console-view-model.schema.json`, `scripts/alphadev_console.py`, `console/{index.html,app.js,styles.css}`, 13 tests PASS + `node --check`; four screens Overview/Code/Agents/Models + governance drill-down; Shadcn-inspired Indigo light/dark; loopback-only server; unknown/stale/NOT_RUN/disconnected states; weighted coverage; no scoring/leaderboard; browser screenshots captured from loopback fixture server | Fixture and real-source samples include synthetic receipts and are not qualification evidence; live X-Plan/GitLab/Railway/Temporal/billing APIs not queried; per-profile cost/quality attribution UNKNOWN unless source-attributed; no pagination, mobile visual QA NOT_RUN; real UI/API adoption pending |
| AD-08-ARCH-QA V5 | `ses_d5b1bdfefffeLwLRoRLwTNJgpa` | `a781070` (+ boundary `a17ae7e`, harness reconcile `8619add`) | `contracts/independent-qualification.schema.json`, `tools/architecture_qualification.py`, 16 tests PASS; independent verdict **`NOT_QUALIFIED` / `ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED`**; 23/23 negative controls rejected; historical 49-test-file baseline reconciled (commit `1e2e18d…`, no runnable 49-test suite invented); preservation 12/12 commits, 71 base test files preserved; DB disposable replay PASS; 6 baseline architecture findings + dynamic `xplan` loader documented; real full coverage/release candidate/runtime NOT_RUN | Existing architecture debt remains unresolved; local governance component PASS (after boundary registration) is not architecture/platform qualification; final independent QUAL-13/AD-08 qualification still NOT_RUN; runtime EX-02/ITSPlan/live project evidence blocked; SOLID/context checks recorded NOT_RUN in this baseline harness revision (verified separately by their own tests) |

| AD-08-QA V4 | `ses_d5af64720ffeo3aOk0QsPTmqEK` | `55c07ae` (+ integration `e3a2751`) | `contracts/governance-qualification.schema.json`, `tools/governance_qualification.py`, 10 tests PASS; independent final verdict **`NOT_QUALIFIED` / `INSUFFICIENT_EVIDENCE`**; local governance components PASS; 48 checks = 35 PASS / 2 FAIL / 1 PARTIAL / 8 NOT_RUN / 1 UNKNOWN / 1 BLOCKED; **43/43 negative controls rejected** including all 12 required cases; receipt schema 0 errors, deterministic; exact integrated receipt `qualification-receipt-integrated.json` sha256 `4199e77b…` | 12 open blockers remain (runtime EX-02, live projects/EX-01, real full coverage/module-scoped FAIL, architecture debt 6 baseline + 5 validator findings, hidden xplan loader, live DB catalog, SOLID qualitative/real-project review, context runtime + missing deps regressions, real profile adoption, console live APIs/mobile QA, real release BOM/RC, QUAL-05..13/final acceptance); local components PASS is not qualification |

Integration regression after wave 2 + final QA: **299 tests** (289 governance/regression tests + 10 final-QA harness tests; 1 skip) across architecture, database, canon, coverage, governance data, module architecture, data boundaries, release BOM, CI governance, project standard, SOLID, context/continuity, console, architecture qualification, final governance qualification, analytics and operator dashboard; `module_architecture check` baseline 6 existing violations / 0 new across **97 modules**; `document_worker check` and `prompt_library verify` PASS after doc updates. Final independent verdict remains **`NOT_QUALIFIED` / `INSUFFICIENT_EVIDENCE`** with 12 blockers; `CONTROLLED_OPERATIONAL_READY` **NOT ACHIEVED**. This is local component/regression evidence only—not CI/Stage/Production, platform release or independent acceptance PASS.

#### Gates / blockers

- Local governance validators are component/local evidence only; `CONTROLLED_OPERATIONAL_READY` is
  **NOT ACHIEVED** and architecture/platform qualification is **NOT RUN/INSUFFICIENT_EVIDENCE** until
  wave-2 integration, independent qualification and real project evidence complete.
- Existing debt remains open: AlphaDev governance↔wiki coupling, `document_maintenance↔document_worker`
  cycle, hidden Factory planner file-path coupling, no full project coverage receipts, missing
  event contracts/owners/consumers metadata, OpenAPI version drift in X2B, no live DB catalog.
- Owner/runtime blockers unchanged: Railway/Temporal EX-02 (0 pollers), Harness²/Omni, ITSPlan API
  401 EX-01, no 4Prime ITSPlan project, X2B-69/MR !449, MR !429 conflicts/failed validate,
  4Prime MR !25 review, V46 signed inputs, LVH unresolved. No live resources modified.
- Priority order: P0 integrate wave 2 + fix/qualify governance gates + real coverage/SQL/contract
  receipts + independent architecture/quality qualification; P1 AlphaDev Console/analytics views;
  P2 agent performance scoring/adaptive routing (collect raw data only now).


### 34.15 AlphaDev V6 — Self-Governance, Modular Extraction & Operational Qualification

Date: 2026-12-24. Baseline: local `main` `5e779c6` (56 ahead of `origin/main` `9815492`).
Mission: apply V4/V5 governance to AlphaDev itself, eliminate architecture debt, prepare physical
extraction, restore/qualify existing runtime/integrations, collect real coverage, wire CI/console,
assemble a real Release BOM and run independent qualification. V6 preserves all earlier IDs/commits/
evidence and maps to Track I / GOV-G1–G11 / QUAL-05–13. Local baseline backup verified:
`/Users/yuragus/Documents/GitLab/alpha-wiki-creator-backup-5e779c6.bundle` (2,591,538 bytes; restore
HEAD matches `5e779c6…`). No push/remote mutation performed.

#### V6 execution results (integrated locally on `main`)

| Task | Session | Commit / result | Evidence / honest gaps |
|---|---|---|---|
| V6-A01 Baseline | Orchestrator | bundle verify + restore PASS; receipt hash verified | `v6-a01-baseline-20261224/`; remote push NOT_RUN |
| V6-A02 Architecture Debt | `ses_d583c4267ffeUpY0v00P3OsP1F` | `4673840` (+ profile map `b5f47d7`); unique findings **11→0**; cycles **2→0**; forbidden imports **3→0**; hidden dynamic planner loader removed; module baseline empty; 106 modules/180 edges/0 violations/0 cycles | Architecture/SOLID/Factory/document/lint regressions PASS; `docs/architecture/V6-A02-ARCH-DEBT.md`; qualitative SOLID review remains |
| V6-A03 Extraction | `ses_d583c4155ffes5H6asyFxIwRHz` | `248c9b4`; first-wave local candidates contracts/factory/governance/platform; history/content/fsck verified; factory offline sdist/wheel reproducible; governance 134 tests / 31 excluded; platform 26 tests | `docs/architecture/V6-A03-EXTRACTION.md`; frozen factory sync NOT_RUN (`temporalio==1.36.1` cache); no remote repos; draft 4/11 BOM |
| V6-A04 Runtime | `ses_d583c4154ffeGExvXmpCtx8GNS` | `3318381`; read-only status `BLOCKED_OWNER_ACTION_REQUIRED`: Temporal 0 pollers; Railway billing PRO ruled out; runtime deployment CRASHED stale expired key while variable store holds active key; harness restart loop; Harness² SSH/Vault blocked | `docs/architecture/V6-A04-RUNTIME.md`; owner-authorized same-image redeploy/rebuild needed; no mutations |
| V6-A05 Coverage/CI | `ses_d583c4152ffe1V5zOs71j65GaO` | `b40c3c1`; 22 new tests; collector coverage **96.29% line / 94.44% branch PASS** (47 tests); full root 71.57%/64.47% **FAIL** (751 pass/4 env failures); `.github/workflows/governance.yml` added | `docs/architecture/V6-A05` evidence `v6-a05-coverage-ci-evidence-20261224/`; evidence at `5e779c6`/`ea7b69c` now STALE vs current HEAD; Factory/X2B/4Prime coverage NOT_RUN; hosted CI NOT_RUN |
| V6-A06 Canon Adoption | `ses_d583c4150ffevxRFPEQFdTq6WS` | `97b37ad`; ownership overlay + GAP-06 metadata; 16 managed files adopted (`alphadev.yaml`, manifest, roles, architecture profile, ci gates, quality); validate/adopt idempotent; overlay later refreshed to 89 records | 7 ADR owners / 38 consumers unresolved; X2B/4Prime dry-run only; `docs/architecture/V6-A06-CANON-ADOPTION.md`; adopted profile later aligned via `4556173` |
| V6-A07 SQL Live | `ses_d583c411fffeDDURo7gNPK0FoN` | `1776f68` (+ map `c16abf9`); governance store + migration 0002; disposable PG replay **21/21 PASS**; double-ingest persistence 1 projection + 35 metrics no dupes; catalog fingerprint `b0778cc4…`; drift/upgrade negatives PASS | real X2B live catalog `NOT_RUN/OWNER_DSN_AUTHORIZATION_REQUIRED`; existing PG15 probe defect/89 parser gaps documented; `docs/architecture/V6-A07-SQL-LIVE.md` |
| V6-A08 Factory Continuity | `ses_d583c3eabffe1ndwEWtvAYNMr3` | `fda2f33`; binding receipt/workflow context/identity/harness schema sync; 22 tests PASS; offline pytest legacy xplan/worktree 10 PASS, prompt_library 22 PASS | runtime/live Temporal/X-Plan NOT_RUN; harness unit tests need pydantic/temporal_agent_harness; later dynamic prompt_library path loader removed in `4556173`; `docs/architecture/V6-A08-FACTORY-CONTINUITY.md` |
| V6-A09 X-Plan | `ses_d583c3eaaffePtHHOjVW4HK2SA` | `cf92ef5` (+ map `795e185`); live read-only API verified via existing Keychain (v1.15.0/OpenAPI 3.0.3/450 paths); X2B-69 id 637 Todo; MR !449 open draft pipeline success; 4Prime no project; reconciliation NO_CHANGE/NOT_ACCEPTED/writes=false; 9 tests PASS | write/custom-field/webhook/Git/agent-run authorization absent/owner gate; no writes; later dynamic planner loader removed in `4556173`; `docs/architecture/V6-A09-XPLAN-OPERATIONAL.md` |
| V6-A10 Console Live | `ses_d583c3ea8ffeW2i0DAjkvLOeY5` | `fda4bb9` (+ tests dynamic `30804a6`, later post-A02 expectation fix `92bb7af`); real local collector/validator data + source endpoint; 18 tests PASS, `node --check`, schema 0 errors, 82 links resolve; headless Chrome desktop/mobile screenshots | live X-Plan/GitLab/Railway/Temporal/billing UNKNOWN; synthetic fixtures labeled; fresh local data at current HEAD yields honest states; `docs/architecture/V6-A10-CONSOLE-LIVE.md` |
| V6-A11 Release BOM | `ses_d57fb1685ffeMIaTKrmJpyqKvR` | `f72b8b6` (+ map `e15224d`, overlay `3ad5827`); fresh 4 candidates from `53e20de`; populated 11-component BOM (4 extracted + 7 co-located slices); DB revision 2/9 migrations; exact pins acyclic; artifacts **11/11 PASS**, two-rebuild determinism PASS; `release/` files + `tools/platform_assemble.py` + 10 tests PASS | BOM validator rejects sole `INCOMPATIBLE_DATABASE_REVISION` (2 vs proposed matrix [44,45]); `LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED`; 7 co-located; runtime/live DB/coverage/qualification NOT_RUN; `docs/architecture/V6-A11-RELEASE-BOM.md` |
| V6-A12 Final QA | `ses_d57d59aedffe7NIe2AYGgUKiEM` | `f776ec3` report at evaluated base `e15224d`; independent verdict **`NOT_QUALIFIED` / `GOVERNANCE_QUALIFICATION_NOT_ACHIEVED`**; 48-check matrix noted stale overlay/profile gaps at that SHA, BOM rejection, runtime/live/coverage gaps | Independent findings triggered post-integration fixes: profile/SOLID mapping, overlay refreshes, elimination of remaining dynamic loaders, SOLID digest, console test expectation; see post-integration rerun below; `docs/architecture/V6-A12-FINAL-QUALIFICATION.md` |

#### Post-V6-A12 controller integration fixes (after evaluated `e15224d`)

- `4556173` — removed remaining hidden dynamic loaders: `tools/xplan_reconcile.py` uses explicit
  `tools.xplan_dry_run` import (stub-click retry), `factory/.../governance_context.py` uses explicit
  `tools.prompt_library` package import with local AST fallback; aligned `architecture/profile.json`,
  `.alphadev/manifest.json` hashes, architecture fixture profile and SOLID embedded profile module
  mapping.
- `35f8aea` — refreshed SOLID embedded baseline digest after profile mapping; `solid_governance`
  library probe now PASS with 0 findings; `solid_compliance_percentage` stays null.
- `3ad5827` / `df1a82d` — refreshed canon ownership overlay to 89 records with matching hashes;
  `canon_registry validate/verify` PASS 89 records / 0 violations with PyYAML.
- `92bb7af` — updated console real-repo expectations for zero-debt architecture/PASS SOLID; console
  tests 18/18 PASS.
- Post-integration harness rerun on clean `main` (`v6-final-post-integration-evidence-20261224/`):
  - Governance 48-check: `NOT_QUALIFIED / INSUFFICIENT_EVIDENCE`, **local governance components PASS**,
    **38 PASS / 1 FAIL / 6 NOT_RUN / 1 PARTIAL / 1 UNKNOWN / 1 BLOCKED**, 43/43 negative controls
    rejected, 9 blockers; receipt sha256 `44abfe24…`.
  - Architecture 41-check: `NOT_QUALIFIED / ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED`, local component
    PASS, **33 PASS / 0 FAIL / 4 NOT_RUN / 2 PARTIAL / 1 UNKNOWN / 1 BLOCKED**, 23/23 negative controls
    rejected, 7 blockers; receipt sha256 `29c9237d…`.
  - `module_architecture check`: PASS 106 modules / 180 edges / 0 cycles / 0 baseline / 0 new;
    `architecture_governance` fixture + adopted profiles PASS 0 violations; `solid_governance` PASS
    0 findings; `project_standard validate` PASS; `data_boundaries` static PASS; `canon_registry`
    PASS 89; `test_platform_release` 10 PASS; no hidden dynamic loaders.

#### Remaining V6 blockers / final verdict

- **V6 complete locally but not operationally qualified.** Final status remains
  `LOCAL_GOVERNANCE_COMPONENTS_PASS / FULL_ENGINEERING_QUALIFICATION_INSUFFICIENT_EVIDENCE`;
  `CONTROLLED_OPERATIONAL_READY` **NOT ACHIEVED**; release admission **NOT GRANTED**.
- Physical extraction: only 4/11 components extracted locally; 7 components (`core`, `context`,
  `knowledge`, `quality`, `analytics`, `console`, `integrations`) remain co-located; no remote
  GitLab repos/push/package publication/deploy.
- Release BOM: real local candidate assembled with 11/11 artifact digest verification and
  reproducibility; BOM validator still rejects sole `INCOMPATIBLE_DATABASE_REVISION` (AlphaDev DB
  revision 2 vs proposed matrix [44,45]) until owner/controller compatibility decision; 7 co-located
  components; admission NOT GRANTED.
- Runtime EX-02: owner-authorized same-image redeploy/rebuild needed (deployment stale env key;
  Temporal 0 pollers; Harness² SSH/Vault blocked); billing PRO ruled out. Live DB catalog/DSN and
  migrations not authorized; X-Plan writes/custom fields/webhooks/Git/agent-run and 4Prime project
  need owner approval; X2B-69/MR !449 unresolved.
- Coverage/CI: collector passes 96.29/94.44 at prior SHA; full root coverage 71.57/64.47 FAIL and now
  STALE vs current HEAD; Factory/X2B/4Prime coverage NOT_RUN; governance workflow file added but
  hosted GitHub Actions not run/wired; CI ledgers fail due missing evidence.
- Independent acceptance: QUAL-05..13 longitudinal/live-project qualification not run; SOLID
  qualitative review completed only as bounded independent findings with major SRP/DIP/dynamic
  architecture issues still to resolve; no real platform deployment or independent AD-08/QUAL-13
  PASS; no claimed production acceptance.
- Immediate next owner/engineering actions: reconcile release BOM DB matrix (AlphaDev revision 2);
  extract remaining 7 components; authorize runtime redeploy and live DB/X-Plan scope; produce fresh
  exact-SHA full coverage and wire CI; clear remaining SOLID qualitative findings; then run fresh
  independent qualification and QUAL-05..13 on approved X2B/4Prime tasks.


### 34.16 AlphaDev V7 — Service Connectivity, Tool Decisions & Efficiency Qualification

Date: 2026-12-25. Baseline `main` `9e16934e7352be05a6cbf9a85d24c055b5b79e87` (preserved; local backup
`/Users/yuragus/Documents/GitLab/alpha-wiki-creator-backup-9e16934.bundle`, 2,961,845 bytes, restore
HEAD verified). V7 adds service connectivity, evidence-bound tool decisions, SOLID follow-through,
fresh coverage/CI verification and independent service/efficiency qualification. No remote push or
live runtime/DB/X-Plan writes performed.

| Task | Commit / result | Summary / gaps |
|---|---|---|
| V7-A00 Baseline preservation | Wave 0 complete (`v7-a00` backup) | Verified local Git bundle + restore clone; push NOT_RUN |
| V7-A01 Service Connectivity | `d15f6d8` | `contracts/service-connectivity.schema.json` + `tools/service_topology.py` deriving 20 services/40 links from Runtime Registry/contracts/release/evidence (not a second registry); Console Overview adds Service connectivity panel + source drill-down; 16 new tests + 18 Console tests pass; post-restart durable snapshot in `docs/operations/evidence/v7/service-connectivity.json`: readiness UNKNOWN 10 / DEGRADED 8 / READY 1 / NOT_RUN 1; links PASS 20 / PARTIAL 9 / UNKNOWN 10 / NOT_RUN 1; end-to-end PASS 0; pre-restart snapshot had 4 BLOCKED/1 NOT_RUN readiness and 5 BLOCKED/1 NOT_RUN links (EX-02/owner gates) |
| V7-A02 Tool decisions | `f2ef977` | `contracts/tool-decision.schema.json`, `governance/tool-decisions.json` (29 entries), `tools/tool_decisions.py`, 26 tests PASS; decisions: KEEP 20 (8 mandatory), OPTIONAL 7, OPTIMIZE 1 (gitleaks derivative under owner review), CONSOLIDATE 1 (`operator_dashboard_prototype`), REMOVE 0; mandatory controls 9 retained for correctness/overhead; benchmark X2B-69 n=1: A wall 340.529s / uncached 123,501 / oracle 9/9 / blind #2; B 484.799s (+42.37%) / 167,531 (+35.65%) / oracle 9/9 / blind #1 / setup 85.765s+74.952s; C 356.845s (+4.79%) / 143,370 (+16.09%) / oracle 8/9 / blind #3 / setup 111.492s; D blocked; cost UNKNOWN (stored 0 not actual); quality lead B preliminary, resource lead A, overall `INSUFFICIENT_EVIDENCE`; no efficiency improvement proven |
| V7-A03 SOLID remediation | `554c221` (+ profile registration `6d4813f`/`1f9df31`) | Shared stdlib `tools/qualification_common.py` + `tools/release_policy.py`; planner port receipt validation (`xplan_port.py`/`xplan_planner.py`); dynamic click-stub loader removed from `xplan_reconcile.py`; explicit WikiRefreshProvider facade; owned files 15,999→15,363 lines; 92 targeted tests PASS; architecture/main SOLID PASS 0 findings; residual large-module/port-validation/global-provider gaps documented honestly, no SOLID score fabricated |
| V7-A04 Fresh coverage & CI | `e1ce258` | At exact `9e16934`: collector 47 tests, line 2101/2182=96.29%, branch 1188/1258=94.44% PASS; full root 67 files/819 tests (816 pass, 3 Python-3.11 env failures verified passing under 3.12), line 28398/40856=69.51%, branch 12308/19640=62.67% FAIL honestly; 36 unauthorized exclusions; Factory/X2B/4Prime NOT_RUN; `.github/workflows/governance.yml` valid unchanged; new local wrapper `scripts/run_governance_local.sh` + 11 tests; local Fast MR/Full QA/Release ledgers fail-closed; hosted GitHub Actions NOT_RUN; durable `92b6f63` collector coverage regenerated line 96.29%/branch 94.44% PASS |
| V7-A10 Independent service/efficiency QA | `ab131c2` | Report `docs/architecture/V7-A10-INDEPENDENT-QUALIFICATION.md` at `9e16934`: verdict `NOT_QUALIFIED`; governance 48-check 39 PASS/1 FAIL/1 PARTIAL/5 NOT_RUN/1 UNKNOWN/1 BLOCKED, 43/43 negatives, 9 blockers; architecture 41-check 33 PASS/0 FAIL/2 PARTIAL/4 NOT_RUN/1 UNKNOWN/1 BLOCKED, 23/23 negatives, 7 blockers; E2E-01..12: 0 integrated live PASS, 10 local-only PARTIAL, E2E-09 BLOCKED, E2E-10 NOT_RUN; BOM candidate identity `alphadev-v6-a11-local-candidate-2026.12.24` source `53e20de` candidate `87917eef…`, BOM sha256 `e2008f85…`, integration receipt sha256 `33557691…`, validator FAIL sole DB revision matrix mismatch, artifacts 11/11 PASS; release admission `LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED`; no efficiency improvement claim; console desktop/mobile QA and source links PASS with stale-blocker finding |
| V7-A11 Distributed execution (iMac) DE-01–DE-08 | `3885218` + evidence commit | Direct execution-node port/SSH adapter (`execution_node.py`, `execution_node_ssh.py`, wrapper `scripts/alphadev_imac.py`); scoped OpenCode persistent permissions + verified original backup (`de01-permissions.json`); global AGENTS discovery; exact Git bundle sync `269eff6→3885218` + context hashes 7/7 MATCH + binding `acb-fb996d60aa645432`; bounded delegation TaskSpec contract/tests; execution-node monitoring in Console Overview/Agents (schema 0 errors, browser QA PASS); deterministic remote smoke `imac-direct-smoke-c-20261225c` PASSED, cancellation `CANCELED`, duplicate `DUPLICATE_RUN`, stale `STALE_SOURCE_SHA`, SSH-disconnect detached tmux PASS; **remote model/Temporal integration BLOCKED_AUTH** (copied credentials removed per security rule; Codex native ChatGPT quota exhausted; OpenCode unauthenticated; Temporal pollers 0); DE-07 benchmark NOT_RUN/INSUFFICIENT_EVIDENCE; DE-08 `DISTRIBUTED_QUALIFICATION_NOT_GRANTED`; evidence `docs/operations/evidence/imac-execution-node-de-20261225/`, report `docs/architecture/V7-A11-DISTRIBUTED-EXECUTION-QUALIFICATION.md`; previous `imac-execution-node-20261225` copied-credential evidence superseded/not accepted |
| Console/harness freshness fixes | `9b14869` + tests `92b6f63` | Console prefers latest valid qualification receipt from index (no stale V4 blockers), stale profile message fixed; release blocker text in governance/architecture harnesses updated to real candidate/admission state; qualification tests tolerate missing cleaned temp evidence as UNKNOWN |

#### V7 post-integration durable verification (source SHA `92b6f63`)

Host restart cleaned ephemeral operator temp evidence during V7; required receipts are now committed in
`docs/operations/evidence/v7/` and missing external evidence is reported as `UNKNOWN/NOT_RUN`.

- **Governance 48-check:** `NOT_QUALIFIED / INSUFFICIENT_EVIDENCE`; local components **PASS**;
  **38 PASS / 0 FAIL / 1 PARTIAL / 6 NOT_RUN / 2 UNKNOWN / 1 BLOCKED**; **43/43 negative controls
  rejected**; 9 blockers; receipt `governance-qualification.json` (sha256 `2db91cb7…`).
- **Architecture 41-check:** `NOT_QUALIFIED / ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED`; local
  component **PASS**; **33 PASS / 0 FAIL / 1 PARTIAL / 4 NOT_RUN / 2 UNKNOWN / 1 BLOCKED**;
  **23/23 negative controls rejected**; 7 blockers; receipt `architecture-qualification.json`.
- **Architecture baseline:** 110 modules, 188 edges, 0 baseline/current violations, 0 cycles;
  architecture fixture + adopted profile PASS 0; SOLID library PASS 0 findings; canon 91 records /
  0 violations; project_standard PASS MATCH; data_boundaries static PASS; tool decisions PASS;
  servicetopology and console tests PASS.
- **V7 16-item acceptance checklist:** **0/16 fully accepted**; local partial evidence exists for
  service links, ownership, physical boundaries, SOLID/static checks, current-HEAD collector
  coverage and Console; live runtime/Temporal/Harness², X-Plan writes, live DB catalog, full
  coverage/CI hosted run, real admitted BOM, QUAL-05–13 and independent E2E acceptance remain
  NOT_RUN/BLOCKED. `CONTROLLED_OPERATIONAL_READY` NOT ACHIEVED; release admission NOT GRANTED.

#### Remaining V7 blockers

- Runtime EX-02 owner redeploy/rebuild (Railway runtime CRASHED/stale env key, Temporal 0 pollers,
  Harness² SSH/Vault blocked) and live X-Plan write/4Prime project/X2B-69 MR !449 owner decisions.
- 7/11 components co-located; Release BOM DB compatibility matrix mismatch (revision 2 vs [44,45]);
  candidate source 13 commits behind V7 baseline; real cross-repo lifecycle not admitted.
- Live PostgreSQL catalog/DSN and migrations not authorized; full current-HEAD root coverage
  (69.51%/62.67% FAIL at `9e16934`, now stale) and hosted CI not run; Factory/X2B/4Prime coverage
  NOT_RUN.
- E2E-09 outage recovery and E2E-10 optional-tool-unavailable fallback not qualified; no accepted
  real task-for-task efficiency measurement (X2B-69 n=1 screening only; provider cost UNKNOWN).
- SOLID qualitative residual issues (large harness modules, port validation propagation, provider/
  context coupling) and stale evidence-index temp references (durable V7 evidence now committed;
  historical temp receipts missing after host restart) remain. No `CONTROLLED_OPERATIONAL_READY`
  or efficiency-improvement claim.

## 35. AlphaDev V8 — Unified Agentic Engineering Standard (2026-12-28)

Status: **CONTRACT_RECORDED / LOCAL_ONLY**; runtime qualification, benchmark
evidence, X-Plan binding and end-to-end acceptance remain open. No X-Plan write,
deployment or merge was performed by recording this contract.

V8 extends the existing V4–V7 engineering canon without replacing X-Plan,
Agent Factory, Temporal, Alpha-Wiki memory, Git/CI or the project-standard
schema. Canonical data lives in `agents/roles.json` (generated from
`tools/role_standard.py`), with candidate model classes separately versioned in
`agents/model-registry.json` as `TARGET_UNQUALIFIED`.

- **Responsibility levels:** L1 Engineering Execution (`execution` model
  profile; bounded implementation, fixes, tests, migrations, docs); L2
  Engineering Specialists (`specialist`/`knowledge`; analysis, review,
  integration, release preparation, context reconciliation); L3 Engineering
  Intelligence (`orchestration`; goals, roadmap decomposition, architecture,
  critical review, independent acceptance). Frontier models are not the default
  for mechanical work.
- **Role library and teams:** the existing nine project roles remain in
  `agents/roles.json#roles`; the V8 role library adds 30 roles and five team
  profiles (small-fix, backend-engineering, feature-delivery,
  financial-release, research) with explicit permissions and escalation paths.
  Teams are assembled by scope/risk rather than cloning roles per harness.
- **Separation of duties:** implementation, independent review/approval on the
  exact candidate SHA, merge, release, deployment, acceptance and rollback are
  distinct actors and permissions. A new commit invalidates prior approval;
  no self-approval, gate bypass or deployment-permission expansion.
- **Lifecycle:** requirements → architecture/plan → context/assignment →
  implementation → local verification → merge request → independent review →
  CI qualification → merge → release candidate → stage deployment → product
  acceptance → production release → post-deploy verification → accept and
  learn. Research/non-release work uses the short profile.
- **Escalation:** route by task class, risk, context need and capability;
  escalation requires recorded evidence (review failure, repeated defect,
  architectural uncertainty, high risk, capability/context failure or
  independent-review requirement).
- **Backlog alignment:** use existing AD workstreams AD-01…AD-08; no new
  program or task authority was created. Local rows in
  `docs/operations/ENGINEERING_BACKLOG.md` (`Track AD-V8`) must be matched to
  equivalent X-Plan tasks before any X-Plan mutation.
- **Policy propagation:** optional `TaskSpec.model_policy` passes selection
  metadata (`profile`, `level`, `task_class`, `escalation_reason`,
  `policy_status`) into the canon-aware context binding/receipt and rendered
  context; omitted input remains `NOT_RUN`. This is policy carriage, not
  provider routing implementation or performance qualification.
- **Validation:** generated-only role/model JSON is guarded by drift checks;
  `tools/role_standard.py` contract validation + focused tests;
  `tools.project_standard validate --target .`; prompt registry verification;
  module architecture ownership baseline; document governance log.

## 36. AlphaDev V8 Operational Recovery & Engineering Qualification (2026-12-28)

Status: **PARTIAL / RECOVERY_AND_LOCAL_QUALIFICATION**; `CONTROLLED_OPERATIONAL_READY`
NOT ACHIEVED; release admission NOT GRANTED. Baseline `7c62a63` preserved;
local integration commits: `62330d3` (Temporal Agent Kit 0.17.0 + policy-driven
OpenCode model routing), `5ce7327` (BOM database matrix revision 2),
`429bd56` (fresh 11-component BOM rebuild), `b89c366`/`91fd59c` (durable
evidence and local coverage receipt), `026b773` (hosted CI portability:
PostgreSQL binary exposure + explicit git identity in extraction fixtures),
`e5c76b8` (governance evidence timestamp ordering). Branch
`codex/v8-operational-recovery-20261228` was pushed and draft PR #10 opened;
hosted CI was executed at `026b773` and re-run at `5ee86f3`. No X-Plan write,
deployment of the new Kit image, or production action was performed.

- **Operational recovery (Railway/Temporal existing services):** `agent-factory-harness`
  redeployed in place (existing service, same source image; no new service or
  infrastructure). Post-redeploy logs show `Session manager worker ready`,
  `Connected to existing session manager`, and `GET /api/agents 200 OK`, with
  no Jwt/unauthenticated error lines. Temporal SDK API-key readback: pollers
  `factory-code` 1/1, `factory-coordinator` 1/1, `session-manager` 1/1,
  `bsc-batch` 0/0. Secret parity verified: `TEMPORAL_API_KEY` matches the local
  active key in both service variable stores; Cloud admin CLI OAuth login is
  expired. Evidence: `docs/operations/evidence/v8-recovery/operational-recovery.json`
  (`EV-V8-OPERATIONAL-RECOVERY`).
- **Other auth probes:** Harness² `x2b auth status` has Timeweb/SSH/Docker/Vault
  CA PASS and `auth.vault.identity` BLOCKED (no scoped AppRole/token in approved
  local custody); X-Plan Keychain credential present but API `/settings/version`
  and `/projects` return 401, browser redirects to login, writes 0; iMac execution
  node wrapper reports SSH_PASS, direct_executor_ready, OpenCode authenticated
  and Codex logged in, but Temporal worker tmux absent; local PostgreSQL not
  running/no authorized live DSN. `bsc-batch` remains 0 pollers and `rx-back`
  was not restored per restriction.
- **Temporal Agent Kit upgrade:** optional harness extra migrated from
  `temporal-agent-harness[ui]==0.11.0` to `temporal-agent-kit[ui]==0.17.0`
  (renamed package), lockfile regenerated, imports/plugin/launcher updated;
  coordinator schema generation is byte-identical
  (`7c10b9c9…`). Full offline Factory/Harness suite PASS (live-flag tests
  skipped), live local Harness Console HTTP test PASS, and submit/status/
  approve/cancel/restart workflow tests PASS. Railway deployed image still
  carries old 0.11.0 source (`4a7d018…`); kit rollout needs image
  rebuild/push/redeploy. Evidence: `docs/operations/evidence/v8-recovery/kit-upgrade.json`
  (`EV-V8-KIT-ROUTING`).
- **Actual model routing:** `factory/src/agent_factory/model_routing.py`
  resolves policy from generated `agents/roles.json` + `agents/model-registry.json`,
  enforces task class/level/profile and mandatory non-empty `escalation_reason`
  on escalation, injects or verifies OpenCode `-m <model>`, records the
  `model_routing` receipt entry, and fails closed when only placeholder candidates
  exist (L3 orchestration and long-context knowledge). Live local real OpenCode
  task with omitted `-m` in TaskSpec reached `PR_OPEN` with routing-injected
  `opencode-go/deepseek-v4.1-flash` and valid receipt. Candidate qualification
  stays `TARGET_UNQUALIFIED`; no performance ranking is claimed.
- **Release engineering:** fixed the deterministic false rejection by aligning
  `tools/release_policy.py` default database compatibility with actual AlphaDev
  migration revision 2 (validator semantics unchanged; external `[44,45]` policy
  remains testable via explicit override). Fresh 11-component BOM rebuilt from
  source `5ce7327` with fresh `contracts`/`governance`/`agent_factory`/`platform`
  candidates and 7 declared co-located slices; validator `PASS / DRAFT_VALID`,
  0 findings, artifacts 11/11 PASS, two-rebuild reproducibility all 11 PASS;
  integration receipt `PARTIAL / LOCAL_CANDIDATE_ASSEMBLED`, failures `[]`,
  admission `LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED`.
  Evidence: `docs/operations/evidence/v8-recovery/release-bom-v8.json`
  (`EV-V8-RELEASE-BOM`), `release/` files.
- **Fresh local coverage (2026-12-28):** clean `b89c366` full root pytest suite
  PASS (2 skipped ephemeral-benchmark tests); `coverage_governance` receipt
  `cr-f1f3a2c22e5f6afa` status FAIL: line 70.1% (31656/45158), branch 63.3%
  (13720/21676), 60 unauthorized exclusion lines; thresholds unchanged. Evidence:
  `docs/operations/evidence/v8-recovery/coverage-receipt.json` (`EV-V8-COVERAGE`).
- **Hosted CI and portability (2026-12-28):** branch
  `codex/v8-operational-recovery-20261228` pushed; draft PR #10 opened. CI
  portability fix `026b773` exposes installed PostgreSQL binaries (or installs
  `postgresql`) before pytest so disposable replay tests run on hosted runners,
  and gives extraction-test fixture commits explicit git author/committer
  identity; no assertions or coverage thresholds were weakened. Hosted result
  at `026b773`: `plugin-ci` PASS on both push (run 52338533830) and PR (run
  52338545943) with factory/openflowkit/test success and pytest exit 0;
  `governance` run 52338545860 collected evidence successfully, then
  `fast-mr` failed (full-qa/release skipped). Hosted coverage receipt
  `cr-ac19ace6a99cddee` status FAIL: line 69.15% (31226/45158), branch 62.65%
  (13579/21676), changed-lines 67.26% partial (27053/40224), 60 unauthorized
  exclusion lines in 15 files; thresholds unchanged. Fast-MR gate outcomes:
  contract-schema PASS, contract-compatibility NOT_RUN (required evidence
  missing), architecture-dependency PASS, module-boundary PASS,
  database-migration FAIL `EVIDENCE_TIMESTAMP_FUTURE` (workflow ordering bug
  fixed in `e5c76b8`, verified PASS in final re-run at `5ee86f3`), targeted-tests
  PASS, coverage FAIL. Evidence: `docs/operations/evidence/v8-recovery/hosted-ci.json`
  (`EV-V8-HOSTED-CI`) plus hosted coverage/ledger receipts. Final hosted re-run
  at `5ee86f3`: plugin-ci PASS on push run 52340558311 and PR run 52340567969;
  governance run 52340567776 collect-evidence success, fast-mr failure limited
  to coverage (receipt `cr-c774dc9298167c05`, line 69.15% / branch 62.65% /
  changed 67.26%, 60 unauthorized exclusions) and required contract-compatibility
  evidence missing; database-migration PASS verified the timestamp fix;
  full-qa/release skipped.
- **V8 requested deliverable status (honest, as of 2026-12-28):**

| Deliverable | Status | Evidence |
|---|---|---|
| Canonical backlog | UPDATED LOCAL / NO X-PLAN WRITE | `docs/operations/ENGINEERING_BACKLOG.md`, `EV-V8-XPLAN-RECONCILIATION` |
| Hosted CI + fresh coverage receipts | plugin-ci PASS at `5ee86f3` (and `026b773`); governance fast-mr FAIL only coverage + required contract-compatibility evidence missing; local coverage FAIL | `EV-V8-HOSTED-CI`, `EV-V8-COVERAGE` |
| Live runtime/auth receipts | PARTIAL_RECOVERED (Harness API 200, 3 queues 1/1, bsc-batch 0/0; Harness² Vault BLOCKED; X-Plan 401; iMac ready/no worker; live DB NOT_RUN) | `EV-V8-OPERATIONAL-RECOVERY`, `EV-V8-POSTGRES-READONLY` |
| Factory/Harness compatibility | LOCAL_VERIFIED_DEPLOYMENT_PENDING (Kit 0.17.0, schema identical, suite + live console PASS; Railway image still 0.11.0 source) | `EV-V8-KIT-ROUTING` |
| Model routing/escalation | LOCAL_VERIFIED_TARGET_UNQUALIFIED (OpenCode `-m` injection/fail-closed/escalation reason; live local PR_OPEN smoke) | `EV-V8-KIT-ROUTING` |
| Native vs AlphaDev qualification report | NOT_RUN_BLOCKED; null scores/ranking/leads | `EV-V8-NATIVE-QUALIFICATION` |
| X-Plan reconciliation receipt | BLOCKED_AUTH_NOT_RUN; snapshot absent, 0 payloads, 0 writes | `EV-V8-XPLAN-RECONCILIATION` |
| Live telemetry/knowledge feedback receipts | NOT_RUN_SOURCE_TASK_ABSENT; 0 quality receipts, 0 Document Worker updates | `EV-V8-TELEMETRY-KNOWLEDGE` |
| Release BOM validation receipt | DRAFT_VALID local candidate 11/11 artifacts + reproducibility PASS; NOT ADMITTED (7 co-located slices, live DB/coverage/independent acceptance NOT_RUN) | `EV-V8-RELEASE-BOM` |
| Independent E2E acceptance verdict | **NOT_ACCEPTED / BLOCKED**; `CONTROLLED_OPERATIONAL_READY` false; `RELEASE_ADMISSION_NOT_GRANTED` | `EV-V8-INDEPENDENT-E2E` |

- **Still open (blocking final qualification):** X-Plan API auth/readback and
  4Prime X-Plan project mapping; real bounded X2B/4Prime Native-baseline vs
  AlphaDev Core benchmark; Harness² live independent acceptance; Document Worker
  knowledge feedback from accepted task; coverage threshold remediation and
  unauthorized-exclusion review; hosted governance required evidence gaps
  (contract-compatibility) and re-run after `e5c76b8`; live PostgreSQL
  catalog/migration readback; 7 co-located components extraction; deployment of
  Kit/routing image; bsc-batch external worker decision (without restoring
  rx-back).

## 37. AlphaDev V8 Execution Correction Closure — First Checkpoint (2026-12-30)

Status: **PARTIAL / COORDINATED_EXECUTION_IN_PROGRESS**; `CONTROLLED_OPERATIONAL_READY`
NOT ACHIEVED; release admission NOT GRANTED. This section continues §36 without
replacing prior evidence or creating a new backlog/framework. Detailed durable
evidence is under `docs/operations/evidence/v8-closure-20261230/`.

### Baseline pin and active execution sessions

- Repository `/Users/yuragus/Documents/GitLab/alpha-wiki-creator`; branch
  `codex/v8-operational-recovery-20261228`; PR #10 open draft (base `main`).
  `origin/main` local PR base `98154928b8f6517ec06f4a8732bbb41a4850919a`;
  merge-base with branch = base; baseline pin evidence
  `docs/operations/evidence/v8-closure-20261230/baseline-pin.json`.
- Closure commits integrated after `2663eb4`: `f440456` (AD-03B scripts
  coverage), `29a13ef` (AD-03C tools coverage), `d433f67` (AD-02 contract
  compatibility diff-repo + CI wiring), `ac61252` (remaining canon_registry
  pragma coverage), `f63cb71` (coverage policy/Python-only diff/portable PG
  test temp paths), `a2b4bd7` (`$defs`/definitions fail-closed compatibility
  fix). Current code candidate for this checkpoint:
  `a2b4bd76afaad8ec89bbd7a6a0efa62f797c80ac`.
- Actual owner sessions and bounded ownership:
  - Coordinator L3 `ses_e20211640ffeItSuKOEpCZzBeU`: integration, canonical
    docs/evidence, worktree coordination; one writer per shared file.
  - AD-01 audit `ses_d38b9db92ffesLPOG3hVvzP5Q5` (read-only): architecture,
    SOLID classification, separation-of-duties review.
  - AD-03 coverage audit `ses_d38b9d8daffeaLO3cOV4OIT6Vk` (read-only): gap and
    remediation matrix, changed-lines integrity.
  - AD-02/03 contracts audit `ses_d38b9d8daffdZs1igL6j6i6YMB` (read-only):
    CI contract evidence gap and TaskSpec/FactoryTaskSpec compatibility.
  - AD-04/06 runtime/task audit `ses_d38b9d8daffcEFFFBebmyjPeVN` (read-only):
    rollout readiness, bounded real task candidates.
  - AD-02 implementation `ses_d38b3af33ffeBoP9n6xy1jo1N2` (worktree
    `ad02-contract-compat`, branch `codex/ad02-contract-compat-20261230`,
    commit `4ad3e19`): `tools/canon_registry.py`, `tools/ci_governance.py`,
    `.github/workflows/governance.yml`, `scripts/run_governance_local.sh`,
    tests, canon workflow hash.
  - AD-03B implementation `ses_d38b3af2effe9uXM7H3tUwIJ8M` (worktree
    `ad03b-scripts-coverage`, branch `codex/ad03b-scripts-coverage-20261230`,
    commit `e2cbca4`): five owned scripts + `tests/unit/test_ad03b_script_coverage.py`.
  - AD-03C implementation `ses_d38b3af2bffereFLxXXeJcKZiD` (worktree
    `ad03c-tools-coverage`, branch `codex/ad03c-tools-coverage-20261230`,
    commit `8110fb8`): nine owned tools (not `canon_registry.py`) +
    `tests/unit/test_ad03c_tools_coverage.py`.
  - AD-08 independent review `ses_d38957ac9ffe5HBKt3xDQXLEAq`: independent
    read-only verification of closure commits/evidence at `f63cb71`.
- Isolated benchmark native worktrees prepared:
  `bench-x2b-s10-17-native` at `37b5c771897865d369301c026f1ed98dfb97d7e5`
  and `bench-4prime-4pb-native` at `65a5fb24575fae3d6eabbe26d5a1b45500edfbc6`.

### X-Plan authentication, snapshot and read-only reconciliation

- Auth recovered: API `2.2.0` with `x-api-key` from the existing Keychain
  credential (`service=dev.value8.plan.4prime`, account `itsaplan`; value never
  logged). `GET /settings/version`, `/projects` (4 projects: `ratexai.DB`,
  `ratexai.H2REC`, `ratexai.TD`, `ratexai.X2B`), `/projects/ratexai.X2B` and
  `/docs` return 200; `Authorization: Bearer` and no-auth return 401; UI root
  redirects 307 to `/login`. The repository has no live Bearer adapter;
  `scripts/alphadev_analytics.py` uses the existing `itsaplan-4prime` CLI which
  sends `x-api-key`. Evidence: `EV-V8-CLOSURE-XPLAN-AUTH`;
  prior `v8-recovery/xplan-auth.json` marked superseded.
- Authenticated X2B snapshot: 64 issues (`boardRev` 1580), columns observed in
  live issue rows Backlog 6 / Todo 7 / In Progress 8 / Done 9; states Backlog 5,
  Todo 8, In Progress 13, Done 38; default `/issues` page returns 50 and omits
  14; `limit=500` and documented cursor scan (`sort=created&dir=asc&limit=25`
  with `startingAfter`) return the same 64 unique ids as `/issues/board`; zero
  duplicate ids/identifiers/titles. `X2B-69` id 637 is Done (2026-12-25);
  `completedAt` 2026-12-25T14:05:31.584Z. Evidence:
  `EV-V8-CLOSURE-XPLAN-SNAPSHOT` (sanitized; descriptions/user IDs/secrets
  omitted).
- Read-only reconciliation: X2B-69 binding (`x2b-69`) yields `GATE_PENDING`
  (`Done` without explicit acceptance evidence is not accepted), 0 planned
  writes, `writes_performed=false`, `network_used=false`, 63 unmapped native
  issues. GitLab readback: MR `!449` is **closed** (not merged) on 2026-12-25
  (pipeline `3238237214` success), so prior EX-04 open-draft conflict is
  obsolete; only open MR is `!543`; GitLab open issues are 3 (iids 14, 10, 2).
  No 4Prime X-Plan project exists; AlphaDev/4Prime project mapping and AD/QUAL
  mapping proposals remain owner-confirmed only; no duplicate issue/MR and zero
  X-Plan writes. Evidence: `EV-V8-CLOSURE-XPLAN-RECONCILIATION`.

### Contract compatibility implementation

- Added `tools.canon_registry diff-repo` reusing existing compatibility diff
  functions for OpenAPI/event/JSON Schema/AsyncAPI; it binds explicit baseline
  and candidate SHAs, handles added/changed/deleted/renamed/mixed contracts,
  fails closed on breaking changes/deletions, and emits either a canon
  `operation=diff` receipt or documented `alphadev.ci-evidence/1` derived from
  real per-file diff receipts. Wired into `.github/workflows/governance.yml`
  collect step and `scripts/run_governance_local.sh`.
- Local real evidence at candidate `a2b4bd7` vs baseline `98154928`: status
  `PASS`, `operation=diff`, 23 contract files, 70 additive changes (22
  `CONTRACT_FILE_ADDED` + 48 `EVENT_OPTIONAL_PROPERTY_ADDED`, including
  FactoryCoordinatorAgent `$defs` after the `a2b4bd7` fail-closed fix), 0 breaking,
  0 violations; local `ci_governance` Fast-MR evaluation
  shows `contract-compatibility` `PASS` with empty blockers and exact SHA
  binding. Tests include positive/negative controls for breaking/deleted/renamed
  contracts and gate acceptance/rejection. Hosted rerun pending push.
  Evidence: `EV-V8-CLOSURE-CONTRACT-COMPATIBILITY`.
- TaskSpec / FactoryTaskSpec / model-policy compatibility: added defaulted
  fields only; schema `$defs.FactoryTaskSpec` diff is additive; targeted root
  and Factory tests PASS (governance context, role standard, model routing,
  harness units/contracts).

### Coverage measurement integrity and remediation

- Measurement integrity verdict: the ~89% changed-lines scope is legitimate for
  this long-lived PR (124 commits ahead of old `origin/main`; 44 changed
  tools/scripts files: 35 added/9 modified; 40,224 changed executable lines of
  45,158). Historical hosted `5ee86f3` is diagnosis only; baseline coverage
  receipt is absent (regression NOT_RUN/NOT_APPLICABLE; no baseline invented);
  local 3.14 vs hosted 3.12 differs 0.95pp line/0.65pp branch; critical-path
  patterns have no matches. Evidence: `EV-V8-CLOSURE-COVERAGE-INTEGRITY`.
- M0 fixes in `f63cb71`: explicit `quality/coverage-policy.json` in hosted
  collection; changed-lines diff filtered to Python `tools/**`/`scripts/**`
  (removes two shell UNKNOWNs); portable PG test temp dirs.
- Unauthorized exclusion remediation: all 60 historical exclusion lines from 15
  files (26 `# pragma: no cover` directives) removed in `f440456`, `29a13ef`,
  `ac61252`; scripts/tools now contain zero pragma directives and focused
  fault-injection/import-mode tests cover the previously excluded branches.
  Evidence: `EV-V8-CLOSURE-COVERAGE-REMEDIATION`.
- Fresh local candidate coverage at `a2b4bd7`: receipt `cr-d1abee54a83899a5` status `FAIL`: line 70.56% (32155/45574), branch 63.46% (13867/21852), changed-lines 68.85% VALUE (27980/40639, 43 Python files), exclusions 0; baseline_delta NOT_RUN (no baseline receipt); line/branch/changed-line thresholds FAIL; exclusion_policy PASS; full pytest exit 0.
- Threshold gaps remain open (historical hosted: line 69.15% vs 80% needs
  ~4,901 lines; branch 62.65% vs 75% needs ~2,678 branches; changed-lines 67.26%
  vs 90% needs ~9,149 lines). Per-file remediation matrix and waves are in
  `coverage-remediation-matrix-20261230.json`; thresholds/tests were not
  weakened.

### QUAL-01..13, runtime readiness, benchmark selection and knowledge

- QUAL matrix reconciled in `EV-V8-CLOSURE-QUAL-MATRIX`: QUAL-01..04 DONE local;
  QUAL-05/06 contract-ready/implementation pending/NOT_RUN; QUAL-07 plan
  ready/NOT_RUN; QUAL-08/09 planned/NOT_RUN; QUAL-10/11 chain selected/NOT_RUN;
  QUAL-12 partial (X-Plan read auth verified, local analytics/console; no live
  writes/receipts); QUAL-13 NOT_QUALIFIED/NOT_RUN.
- Runtime readiness: fresh read-only probes show Railway existing services
  `agent-factory-harness` and `agent-factory-runtime` SUCCESS 1/1; Harness
  deployment remains 2026-12-28 old pilot image; Temporal pollers
  `factory-code`, `factory-coordinator`, `session-manager` 1/1,
  `agent-kit-registry` 0/0, `bsc-batch` 0/0; iMac `SSH_PASS`,
  `direct_executor_ready=true`, OpenCode authenticated (1 integration), Codex
  logged-in, Temporal worker tmux absent. Kit 0.17.0 remains local-verified but
  not deployed; rollback plan prepared; owner authorization required before any
  image build/push/redeploy. Evidence: `EV-V8-CLOSURE-RUNTIME-READINESS`.
- Selected bounded real benchmark tasks: X2B S10-17 tenant-scoped issuance order
  readback (X2B-129 parent; baseline `37b5c7718`) and 4Prime 4P-B four AddFunds
  order-branch parity mismatches (baseline `65a5fb24`); frozen acceptance
  criteria, isolated native worktrees prepared; dependency/oracle setup and
  A/B/C/D model runs not started; no scores/ranking fabricated. Evidence:
  `EV-V8-CLOSURE-BENCHMARK-SELECTION`.
- Knowledge/context: existing governance_context/context_continuity/
  document_worker tooling tests PASS, document governance check PASS, wiki lint
  0/0; provenance refs frozen for selected tasks; no accepted real task yet so
  Document Worker feedback remains NOT_RUN (0 updates; no new registry).
  Evidence: `EV-V8-CLOSURE-KNOWLEDGE`.

### Independent review and owner dependencies

- AD-08 independent review: AD-08 L3 reviewer session `ses_d38957ac9ffe5HBKt3xDQXLEAq` independently reviewed code at
  `f63cb71`: verdict **ACCEPTED_FOR_CHECKPOINT** (not release/final acceptance); 121
targeted tests PASS; pragma exclusion count 0; contract gate PASS with negative
  controls fail-closed; evidence honesty accepted. Medium findings: dirty
tree during review addressed by committing docs/evidence; root-`$defs` fail-open
  inherited by `diff-repo` fixed in `a2b4bd7` with `$defs`/`definitions`
  traversal and regression tests, and contract evidence regenerated (70 additive
  changes, 0 breaking); follow-up review of `a2b4bd7` confirmed the finding
  RESOLVED (71 tests PASS; synthetic `$defs` breaking change fails closed).
  Evidence: `EV-V8-CLOSURE-INDEPENDENT-REVIEW`.
- Explicit owner dependencies: merge/accept PR #10 and authorize Railway image
  rebuild/redeploy (existing services only); supply/confirm 4Prime X-Plan
  project mapping; Harness² scoped Vault identity; live PostgreSQL read-only
  DSN/target authorization; benchmark run budget/authorization and dependency
  installation; decision on TaskWorkflow separation-of-duties runtime
  enforcement and V8 artifact ownership registration; major coverage remediation
  or subprocess-coverage harness decision. `rx-back` remains unrestored; BSC is
  outside the X2B/4Prime critical path.
