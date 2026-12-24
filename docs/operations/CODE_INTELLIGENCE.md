# Code Intelligence

Operational status of native discovery, SCIP and SpannerCG in Alpha-Wiki. This is a capability map and decision record, not a new architecture or second memory system. Canonical sprint tasks remain in [`docs/roadmap-execution.md`](../roadmap-execution.md) §33–34 and [`ENGINEERING_BACKLOG.md`](ENGINEERING_BACKLOG.md).

## Roles and boundaries

| Layer | Responsibility | Boundary / rule |
|---|---|---|
| Alpha-Wiki | Requirements, ADRs, verified knowledge, project context | Does not replace source code or tests; no second architecture map |
| OpenFlowKit | Architecture discovery, Canvas, drift detection, evidence contracts | Existing 0.3.0 contract preserved; no duplicate discovered model |
| Native search | Base lexical/discovery search and known-file reads | Always available fallback; FAST must not call a graph |
| SCIP | Exact compiler-provided symbols, definitions, references, implementations, imports, cross-file navigation | Provides references, not a proven complete call graph; every reference needs provenance + exact SHA |
| SpannerCG | Optional relationship graph, graph queries, compact MCP adapter | Optional only; not admitted to real execution until integrity is proven; no mandatory cloud graph DB |
| Agent Factory / Harness² / CI | Execution, independent verification, evidence | Read-only over architecture/knowledge authorities; no hidden graph writes |

Routing policy: **FAST** uses native search/direct reads with `0` graph calls; **SMART** uses targeted Alpha-Wiki + OpenFlowKit + SCIP; **DEEP** adds requirements/ADRs/dependency analysis/SCIP and optional SpannerCG only after integrity qualification. No step may treat graph edges as proof of runtime correctness.

## Verified capabilities and metrics

| Capability | Evidence | Current status |
|---|---|---|
| OpenFlowKit 0.3.0 baseline | `scripts/openflowkit_smoke.sh`; V2/V3 evidence; Canvas/drift/evidence tests | Baseline preserved; discovery uses 92 imports historically; existing evidence contracts pass in frozen snapshots |
| OpenFlowKit × SCIP (A2) | Commit `fe86ac5…` (`ec9dbd3…` source binding); `scripts/scip_lookup.py`, `scripts/architecture_routing.py`, updated pilot/smoke/factory integration; tests `test_scip_lookup.py`, `test_architecture_routing.py`, `test_openflowkit_pilot.py`; durable evidence `docs/operations/evidence/a2-native-openflowkit-scip-20261225/` | **DONE — `NATIVE_SCIP_QUALIFIED`** on deterministic fixture (critical anchor recall/precision 11/11; definitions/symbol/references/implementations/imports/navigation verified; `full_call_graph=false`); FAST/SMART graph calls 0; DEEP optional SpannerCG unavailable falls back (`EX-05`); OpenFlowKit baseline unchanged; 18+24+20 tests reported PASS (real run requires Python >=3.12 env); real merged SCIP artifact Import-role gap remains `EX-06` and SpannerCG stays optional |
| Direct SCIP fixture (V3 A5) | `spannercg-v3-evidence-20261223/A5/REPORT.md`; fixture `tiny.scip`; 18 new tests; full snapshot suite 429 passed | Direct lookup supports definitions/symbol identity/references/implementations/imports/navigation; **fixture `NATIVE_SCIP_QUALIFIED`** |
| Direct SCIP real artifact (V3 A5) | A5 report: real merged artifact encodes `0` SCIP Import roles; A5 attaches `NATIVE_SCIP_NOT_QUALIFIED` for that artifact; explicit `EX-06` | **NOT QUALIFIED** until real artifact has verified Import roles; do not claim import-role support |
| SCIP TypeScript/Python/Go + incremental (V3 A3) | `A3/PROFILING_AND_INCREMENTAL_REPORT.md`, commit `7aa227fd…`, 26/26 tests, E1–E10 profiles | `SCIP_INCREMENTAL_QUALIFIED` on fixed corpus; shared-host timings; unresolved 21,968 rows mostly external/binding; real graph not republished |
| Isolated SCIP accuracy (V2 A7) | `spannercg-v2-evidence-20261222/A7`; merged artifact 252,940,175 bytes, 4,544 docs | **89.4%** compiler-verified relationships, **90.2%** resolved references, critical anchors 57/57, relations 50/50, entrypoints 19/19; isolated snapshot only |
| Real X2B local graph (baseline) | `spannercg.json`; `fc8350126`; 4,556 files / 77,512 nodes / 295,614 edges | **45.0%** compiler-verified / **59.7%** references resolved; real graph unchanged; not republished with V2/V3 artifact |
| Compact MCP V3 (A4) | `A4/REPORT.md`, commit `4b856b29c` (local only); 24/24 tests; 34-query dataset | 10,018 est tokens vs upstream 174,978 (**−94.27%**); recall **33/41** vs 28/41; mandatory anchors 102/102; warm MCP E2E P95 **216.88 ms**; FAST graph calls 0; local pass, integration pending |
| SpannerCG V2 integrity (A1 2026-12-23) | `spannercg-v2-evidence-20261223/A1/acceptance-evidence.json`, SHA256SUMS | All code/integrity criteria PASS (14/14, 20/20, canonical 100%, anchors 100%, duplicate route 0, incremental equivalence, interrupted recovery, fresh install, SHA binding, recall 28/41 equal, tokens −94.5%, warm P95 880 ms); **blocked on real Omni recovery EX-02** |
| SpannerCG V3 integrity/recovery (A2) | `A2/REPORT.md`, commit `bc34a7333`, 49/49 tests | `GRAPH_INTEGRITY_FAIL` only because disposable Omni recovery blocked by Docker read-only; code checks pass; no live recovery |
| V3 use cases (A6) | `A6/USE_CASE_QUALIFICATION.md`, `qualification-results.json`; 12 UCs across X2B/4Prime | X2B native/source checks 100%; SCIP passes some UCs, misses non-code/heuristic edges on UC04/05/06/08; 4Prime has no SCIP artifact/graph; overall many `INSUFFICIENT_EVIDENCE`; no live SpannerCG queries |
| V3 benchmark (A7) | `A7/PHASE0_REPORT.md`, commit `d8ff0aad6`; 22 deterministic ops × 4 configs | Phase 0 DONE; Phase 1 LLM screening NOT RUN, `INSUFFICIENT_EVIDENCE`, budget/auth/4Prime artifact blockers; no 216-run matrix |
| V3 adoption (A9) | `A9/adoption_decision_and_gates.json`, `tech_debt_register.json` | `v3Decision = INSUFFICIENT_EVIDENCE`; provisional `SELECT_NATIVE_BASELINE`; 25 debt entries; no cloud/shared graph resources; upstream PR #39 open |

## SpannerCG 0.1.19 constraints

- Upstream `@google-cloud/spannercg@0.1.19` has a stateless-sync data-loss defect: exits 0/healthy while dropping nodes/edges when SCIP/extractor fingerprints change. V2 reproduces and patches locally (upstream PR #39 plus local interrupted-recovery follow-up `327bab914`), but no released version contains the fix. `X2B_SPANNERCG_SYNC` must remain disabled.
- SpannerCG overwrites/converts SCIP references into `calls` edges (including callback arguments); do not read `calls` as proven runtime calls without source verification. Treat heuristic provenance explicitly.
- Candidate graph/atomic switch is not supported in 0.1.19; recovery is via preserved snapshot + verified restore.
- Local isolated Omni/Docker metadata filesystem is read-only; live recovery cannot be claimed. Real graph and cloud resources are untouched.

## Decision and qualification rules

Provider decision vocabulary (roadmap §34 / A9): `SELECT_NATIVE_BASELINE`, `SELECT_DIRECT_SCIP`, `SELECT_SPANNERCG_DEEP_ONLY`, `SELECT_ADAPTIVE_SPANNERCG`, `REJECT_SPANNERCG`, `INSUFFICIENT_EVIDENCE`. Current provisional operating default is native baseline; SpannerCG is optional and **not admitted** to real-task execution until `SPANNERCG_INTEGRITY_PASS` (and any required benchmark/security gates) is evidenced.

Do not rerun full 49-integrity, 429-Python or other full suites without changed code or need to confirm an integrated candidate. Use targeted checks and link existing evidence via [`EVIDENCE_INDEX.json`](EVIDENCE_INDEX.json).


## Final AlphaDev V1 optional-track rule

Native Git/search is the default. Mandatory qualification compares Native (A) vs AlphaDev Core (B:
Alpha-Wiki + Agent Factory + OpenFlowKit + embedded prompts). SCIP (C) and SpannerCG (D) are
optional; D requires `SPANNERCG_INTEGRITY_PASS`. Neither C nor D blocks AlphaDev Core qualification,
X-Plan Native integration or AlphaDev Analytics. Provider adoption must be justified first by
accepted engineering quality, not token/time savings alone.
