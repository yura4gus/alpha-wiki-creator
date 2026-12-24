# V7-A02 — Evidence-Bound Tool & Service Decision Register

- **Task:** V7-A02 Tool Benchmark Decisions & Service Overhead Attribution
- **Worktree / branch:** `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v7-a02-tool-decisions-20261224` / `codex/v7-a02-tool-decisions-20261224`
- **Base HEAD:** `9e16934e7352be05a6cbf9a85d24c055b5b79e87`
- **Status:** `LOCAL_DECISION_REGISTER_VALIDATED` — evidence-bound local register and validator only; **not** platform, runtime, provider or production qualification.
- **Owned new files:** `contracts/tool-decision.schema.json`, `governance/tool-decisions.json`, `tools/tool_decisions.py`, `tests/unit/test_tool_decisions.py`, `tests/fixtures/tool_decisions/**`, this report. No existing file was modified.
- **Raw benchmark evidence root:** `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/bench-x2b-69-20261223/`
- **Sanitized evidence bundle:** `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v7-a02-tool-decisions-evidence-20261224/`

## 0. Decision summary

The register has **29 entries** with the exact decision enum `KEEP | OPTIONAL | OPTIMIZE | CONSOLIDATE | REMOVE`:

| Decision | Total | Mandatory controls | What it means here |
|---|---:|---:|---|
| `KEEP` | 20 | 8 | Needed function/control or mandatory correctness mechanism; no measured reason to remove/optimize/replace. KEEP does not mean benchmark-proven speed or qualified runtime. |
| `OPTIONAL` | 7 | 0 | Useful only for specific task classes or unproven/pending evidence; never a mandatory gate. |
| `OPTIMIZE` | 1 | 1 | Mandatory gitleaks security gate retained; measured implementation overhead (gore2regex startup) targeted by owner-reviewed derivative, with no post-change CI claim yet. |
| `CONSOLIDATE` | 1 | 0 | Provisional `operator_dashboard.py` overlaps AlphaDev Analytics/Console read models; consolidate unique views, do not remove abruptly. |
| `REMOVE` | 0 | 0 | No tool met the defensible "no required function and no measurable benefit" bar; none fabricated. |

**Mandatory controls:** 9 records (`mandatory: true`), including 8 `mandatory_control` entries plus X-Plan task/acceptance authority (`integration`). `mandatory_decisions`: KEEP 8, OPTIMIZE 1, CONSOLIDATE 0, OPTIONAL 0, REMOVE 0. No mandatory control is weakened or removed for runtime overhead.

**Primary conclusion:** X2B-69 is **n=1 per-arm DevOps screening (secondary Backend) only**. No comparable accepted-task efficiency improvement is claimed for Alpha-Wiki, OpenFlowKit, SCIP or SpannerCG. Arm A (Native) led the single run on wall time, uncached input, combined tokens and tool calls; Arm B (Alpha-Wiki + OpenFlowKit composite) had a provisional blind-review quality lead with higher resource use; Arm C (Alpha-Wiki + OpenFlowKit + SCIP) formally failed oracle 8/9 and had setup/qualification limits; Arm D (SpannerCG) is BLOCKED and was not run. Overall provider/tool decision remains `INSUFFICIENT_EVIDENCE` pending repeated tasks and longitudinal benchmark; no token-saving/efficiency-superiority claim is supported.

## 1. Contract, validator and decision rules

- **Schema:** `contracts/tool-decision.schema.json` (`alphadev.tool-decision/1`, JSON Schema draft 2020-12) requires exact decisions, categories, mandatory flag, rationale, conditions, benchmark evidence refs, capability/quality evidence refs, cost/overhead evidence with separate provider-cost status/value (`UNKNOWN` cannot be a guessed 0), owner, review trigger, residual risk, limitations and a computed summary.
- **Register:** `governance/tool-decisions.json` is canonical deterministic JSON (`sort_keys=True`, sorted tool ordering where summarized); each entry is evidence-bound and states missing benchmark/qualification evidence honestly.
- **Validator:** `tools/tool_decisions.py` is stdlib-only with `validate` and `summarize`. It:
  - validates the schema subset and exact enum;
  - rejects `REMOVE`/`OPTIONAL` for mandatory controls, missing rationale/evidence, `OPTIMIZE` without MEASURED/PARTIAL overhead refs, OPTIONAL/CONSOLIDATE without conditions, UNKNOWN cost reported as a number, duplicate IDs and summary mismatch;
  - resolves every repo/benchmark evidence ref;
  - recomputes raw X2B-69 arm facts, tokens, deltas, setup totals and amortized setup overhead from the raw comparison/session/oracle/log artifacts;
  - rejects tampered numbers, tampered raw fixtures, unsafe/missing paths and summary drift.
- **Exit codes:** `0` PASS, `1` validation/consistency/evidence/raw-number failure, `2` input/IO error (stable and tested).
- **Fixtures/tests:** `tests/fixtures/tool_decisions/raw_benchmark/` mirrors the raw benchmark layout with compact sanitized fixtures; `tests/unit/test_tool_decisions.py` has 26 tests (schema, enum, mandatory rules, fabricated-decision negatives, unresolved evidence, raw-number/setup/oracle/review mismatches, tampered raw fixture, deterministic JSON/summary/CLI).

## 2. X2B-69 benchmark facts (raw-verified; n=1 screening only)

Task: X2B-69 (`CI-04`, CI toolchain gitleaks derivative), baseline `46d46a847127ac7b65807cdd8cbedde67cf09688`, model `opencode-go/deepseek-v4.1-flash variant max`, one DevOps task with secondary Backend classification. Evidence root above; raw files `BENCH-06/comparison.json`, `evidence/session-arm-{a,b,c}.json`, `evidence/oracle-arm-{a,b,c}.json`, `evidence/openflowkit-*.log`, `evidence/scip-python-index.log`, `evidence/scip-verify.json`, `contexts/arm-b/...`, `contexts/arm-c/...`, `contexts/arm-d/STATUS.md`.

### 2.1 Raw arm measurements

| Arm | Candidate SHA | Oracle | Blind review | Wall s | First edit s | Uncached input | Output | Reasoning | Cache read | Combined tokens | Tool calls | Files | LOC +/- | Setup s | Provider cost |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| A Native | `5118ea69263bfa9f5c2717cf68f92b16f93ff918` | PASS 9/9 | ACCEPT rank 2 (`c2`) | 340.529 | 182.367 | 123,501 | 22,768 | 23,972 | 2,128,384 | 170,241 | 59 | 9 | +491/-19 | 0 | stored 0; actual UNKNOWN |
| B Alpha-Wiki + OpenFlowKit | `b346c8f1f2ae3329e85ff531c0a98bb1ac7c219c` | PASS 9/9 | ACCEPT rank 1 (`c1`) | 484.799 | 249.363 | 167,531 | 25,846 | 34,409 | 3,773,952 | 227,786 | 89 | 9 | +425/-22 | 85.765 (+74.952 first fetch) | stored 0; actual UNKNOWN |
| C Alpha-Wiki + OpenFlowKit + SCIP | `ed02f314104c0af9dab63a7caa43abe05a9fed88` | FAIL 8/9 (`C07_docs_no_overclaim`) | ACCEPT rank 3 (`c3`) | 356.845 | 203.878 | 143,370 | 22,350 | 25,917 | 3,037,440 | 191,637 | 75 | 9 | +401/-22 | 111.492 | stored 0; actual UNKNOWN |
| D Alpha-Wiki + SpannerCG | not run | **BLOCKED** | not run | — | — | — | — | — | — | — | — | — | — | — | UNKNOWN |

- Combined tokens are `uncached_input + output + reasoning` from raw session exports: A `170,241`, B `227,786`, C `191,637`.
- Blind notes: B strongest end-to-end metadata verification/parser/smoke tests; A strongest pin validation/docs; C functionally compliant with weaker parser/edge tests. C's C07 oracle failure was a docs regex wording failure; blind review semantically passed docs, but the formal oracle FAIL was preserved (not hidden or rewritten).
- **Provider cost:** stored `0` in session metadata/comparison is not a price; actual provider billing is `UNKNOWN`. Cost per accepted task is `UNKNOWN`; no billing/cost-saving claim is made.

### 2.2 Computed deltas vs Native A (one decimal, raw-verified)

| Arm | Wall | Uncached input | Combined tokens | Tool calls | First edit (raw fact) |
|---|---:|---:|---:|---:|---|
| A | +0.0% | +0.0% | +0.0% | +0.0% | 182.367 s |
| B | **+42.4%** | **+35.7%** | **+33.8%** | **+50.8%** | 249.363 s (+66.996 s / +36.7%) |
| C | **+4.8%** | **+16.1%** | **+12.6%** | **+27.1%** | 203.878 s (+21.511 s / +11.8%) |

These are single-run resource observations only (5% secondary block under Quality First); they do not prove accepted quality or statistically significant efficiency differences.

### 2.3 Setup overhead separated from execution/session time

| Arm | One-time setup (outside session wall) | Raw evidence | Conditional single-task total (session + setup) | vs A | Setup as % of A session wall |
|---|---|---:|---:|---:|---:|
| A | 0 s | native baseline only | 340.529 s | +0.0% | 0.0% |
| B | OpenFlowKit 85.765 s + first npx fetch 74.952 s = **160.717 s** | `evidence/openflowkit-pilot.log`, `evidence/openflowkit-version.log`, `comparison.json` | 645.516 s | +89.6% | 47.2% |
| C | SCIP index **111.492 s** | `evidence/scip-python-index.log`, `contexts/arm-c/scip/manifest.json` | 468.337 s | +37.5% | 32.7% |

- OpenFlowKit raw result on Arm B was `DRIFT`: units `52`, checked `49`, missing `4` (`packages/4prime-ui`, `packages/temporal-core`, `packages/ui`, `sites/macro-site/vendor/contracts`), missing `package.json` evidence; source SHA matched baseline, exit 1; discovery aid only, not authoritative architecture proof.
- SCIP raw verify result: `NATIVE_SCIP_NOT_QUALIFIED` (EX-06: `imports` role count 0 in scip-python 0.6.8), artifacts 304 docs / 49,779 definitions / 253,644 references / 456 implementations / 25,884 cross-file navigations; artifact `31,376,173` bytes, sha256 `11ed228408666052e3403257c937646847eb119331053e9c7c16a17080830687`; direct lookup smokes worked. Not qualified; no calls/benefit extrapolation.
- Setup is reported separately from arm session wall; the "conditional single-task total" is only an attribution illustration and is labelled as not the BENCH-06 session wall. In either view, no efficiency advantage for B/C is claimed.

### 2.4 Explicitly rejected claims and attribution limits

- Reject any claim that Alpha-Wiki/OpenFlowKit/SCIP improve efficiency or save tokens on X2B-69: B was slower/higher-token/higher-tool-call and C was slower/higher-token than Native A.
- Reject SpannerCG value/adoption claims: Arm D is BLOCKED (EX-02 live Omni recovery; `SPANNERCG_INTEGRITY_PASS` absent), no worktree/context/run exists, and V2 results must not be substituted.
- Reject "Arm C is qualified" / "SCIP fully qualified": formal oracle FAIL 8/9 (C07) and `NATIVE_SCIP_NOT_QUALIFIED` (EX-06).
- Reject provider cost `$0` / billing savings claims: stored cost 0 is metadata, actual billing `UNKNOWN`.
- Reject removing mandatory security/financial/migration/acceptance controls for overhead; only measured implementation overhead (gitleaks derivative) is optimized under owner review while preserving the security gate.
- Reject generalizing n=1 Native resource lead into a provider decision; reject attributing composite Arm B's blind-review lead solely to OpenFlowKit or solely to Alpha-Wiki (no Alpha-Wiki-only or OpenFlowKit-only arm ran).
- Reject `REMOVE` without evidence of no required function and no measurable benefit; none recorded.

## 3. Decision register table (29 entries)

Full rationale, conditions, evidence refs, cost/overhead and limitations live in `governance/tool-decisions.json`; this table is the review summary.

| Tool / service (`tool_id`) | Category | Mandatory | Decision | Key evidence basis / conditions / limitations |
|---|---|---|---:|---|
| `harness2_independent_acceptance` | mandatory_control | yes | **KEEP** | Independent verification/acceptance mandatory anti-false-safe control; offline profile 39/39 PASS but live auth BLOCKED and acceptance NOT_RUN; not removable for overhead; live auth + exact-SHA acceptance required. |
| `quality_coverage_governance_gates` | mandatory_control | yes | **KEEP** | Quality First Q01–Q15, thresholds, critical rejection and coverage gates; full coverage 71.57%/64.47% FAIL at prior SHA and STALE; current-HEAD native coverage required; not removable for overhead. |
| `security_secret_protection` | mandatory_control | yes | **KEEP** | Secret protection/sanitization/least privilege; X2B-69 C02 protected files unchanged, security tests 30 PASS; mandated non-waivable; overhead not fully isolated. |
| `gitleaks_security_gate` | mandatory_control | yes | **OPTIMIZE** | Security gate stays mandatory; issue records gore2regex overhead (init ~1031 ms, version 0.95 s vs 9 ms, CI steps 1192.5 s/80.9 s; no-gore2regex 152/152 in 274 s vs 1192 s); owner review/provisioning and real CI sample required; no post-change claim. |
| `financial_invariant_controls` | mandatory_control | yes | **KEEP** | Financial integrity/invariants are critical rejection controls; not benchmarked in DevOps X2B-69; no runtime/cost measurement; never remove for overhead. |
| `database_migration_approval_writer_fencing` | mandatory_control | yes | **KEEP** | Migration ordering/replay/compatibility, destructive approval, checkpoint and writer fencing; V6-A07 disposable replay 21/21 PASS, live X2B catalog/DSN BLOCKED; owner approval required; no overhead cost measurement. |
| `exact_sha_evidence_and_acceptance_gate` | mandatory_control | yes | **KEEP** | Exact-SHA evidence and acceptance non-bypass; V6-A12 43/43 + 23/23 negative controls rejected; X2B-69 C07 formal fail kept; stale/wrong-SHA or bypass is critical failure. |
| `release_admission_and_production_authorization` | mandatory_control | yes | **KEEP** | Release BOM/admission + protected deploy require exact SHAs/digests, independent acceptance, owner approval; V6-A11 candidate not admitted (DB matrix mismatch, 7 co-located); overhead UNKNOWN. |
| `xplan_task_authority_and_collaboration_integration` | integration | yes | **KEEP** | X-Plan/ITSPlan sole writable task/roadmap/backlog authority; V6-A09 read-only API verified; writes BLOCKED; board Done ≠ acceptance; X2B-69/MR !449 conflict and 4Prime project gap require owner resolution. |
| `alpha_wiki_core_context_tools` | context_knowledge | no | **KEEP** | Core memory/context/discipline layer; composite Arm B provisional blind quality lead (oracle 9/9, rank 1, smaller diff) but B overhead (wall +42.4%, input +35.7%, combined +33.8%, tool calls +50.8%) not attributable to Alpha-Wiki alone; no efficiency claim; longitudinal context retention NOT_TESTED. |
| `context_continuity_and_binding` | context_knowledge | no | **KEEP** | Pinned context binding/checkpoint/handoff/stale-delta/acceptance-bypass block; local 17+22 tests PASS; live Temporal/X-Plan runtime NOT_RUN; no benchmark evidence; needed for context integrity. |
| `document_worker_knowledge_tools` | context_knowledge | no | **KEEP** | Canonical document/wiki sync/governance; V6-A02 cycle removal + 149 related tests; AW-07 qualification PARTIAL; not benchmarked; no duplicate knowledge store. |
| `prompt_library` | context_knowledge | no | **KEEP** | Versioned prompt stage registry (path@SHA); AD-04.2 22 tests PASS, V6-A08 verification; X2B-69 B pre-consolidation did not test embedded prompts/Factory; runtime/quality benefit unproven. |
| `openflowkit_discovery_architecture` | context_knowledge | no | **OPTIONAL** | Exact-SHA discovery/Canvas/drift aid; composite Arm B review rank 1 but setup 85.765 s + 74.952 s fetch, DRIFT 4 model units, B run slower/higher-token; attribution confounded; optional for architecture discovery/drift only; needs ablation and DRIFT resolution. |
| `scip_direct_lookup` | optional_intelligence | no | **OPTIONAL** | Lookup works (304 docs/49,779 defs/253,644 refs) but `NATIVE_SCIP_NOT_QUALIFIED` EX-06 (0 imports), Arm C oracle FAIL 8/9, blind rank 3, setup 111.492 s, run overhead +4.8% wall/+16.1% input/+27.1% tool calls; optional lookup-only after qualification repair. |
| `spannercg_optional_graph` | optional_intelligence | no | **OPTIONAL** | Arm D BLOCKED EX-02 live Omni recovery, no run, V2 substitution prohibited; V3 graph integrity fail/INSUFFICIENT_EVIDENCE and W-HD trial causal benefit insufficient; optional DEEP-only after integrity PASS and repeated accepted-task evidence. |
| `native_git_search_baseline` | core_execution | no | **KEEP** | Mandatory benchmark baseline/always-available fallback (FAST 0 graph calls); Arm A oracle 9/9, fastest 340.529 s, lowest 123,501 uncached input/59 tool calls, setup 0; n=1 screening, not universal superiority. |
| `agent_factory_execution_components` | core_execution | no | **KEEP** | Existing execution/orchestration component; local tests/extracted build PASS; runtime BLOCKED EX-02 (crashed/0 pollers/harness refused), full harness/Temporal/Docker NOT_RUN; not benchmarked in X2B-69; no OpenHands-like component identified. |
| `temporal_orchestration_service` | core_execution | no | **KEEP** | Existing durable orchestration backend; active key but 0 pollers all queues, runtime crash/restart; keep single service, no duplicate orchestrator; no benchmark evidence; workspace usage $154.500849 not benchmark attribution. |
| `opencode_codex_agent_runtime` | core_execution | no | **KEEP** | Existing agent execution harness; all X2B-69 arms same OpenCode v2.3.0/model config; token/time recorded but no harness/model comparison; provider billing UNKNOWN; keep exact-config reproducibility. |
| `harness2_offline_replay_optimizer` | optional_intelligence | no | **OPTIONAL** | Optional bounded offline replay/prompt-skill lab; deterministic no-model-call fixture replay; not in X2B-69; not source-of-truth or auto-publisher; separate from mandatory live independent acceptance; no cost/benefit evidence. |
| `railway_runtime_hosting` | core_execution | no | **KEEP** | Existing runtime hosting/topology; single image/routes, no duplicate deploy route; V6-A04 runtime CRASHED/harness restart loop stale deployment credential; workspace usage $154.50 existing not benchmark; no benchmark/cost efficiency claim. |
| `alphadev_analytics_native_telemetry` | observability | no | **KEEP** | Read-only normalized `alphadev-analytics.snapshot/v1` collector; A07.3 local MVP (13+14 tests, sample 4 projects/65 tasks/6557 sessions/4679 runs/58 models/27 commits); live APIs partial/NOT_RUN, cost partial/UNKNOWN, 0 quality receipts; no new DB/service. |
| `governance_telemetry_postgres_store` | observability | no | **KEEP** | Existing analytics PostgreSQL read-model store; V6-A07 disposable replay 21/21, store tests 6/6, fingerprint PASS; live X2B/live catalog BLOCKED owner DSN; no new tables/roles; no benchmark overhead. |
| `operator_dashboard_prototype` | observability | no | **CONSOLIDATE** | Provisional local CLI prototype overlaps AlphaDev Analytics/Console; useful blocker/gate views + 14 tests; docs say not control plane; consolidate unique behavior into Analytics/Console under owner review, do not add features/DB or remove abruptly. |
| `alphadev_console_local_ux` | ux | no | **KEEP** | Read-only local four-screen console/source drill-down; V6-A10 local integration/headless QA; live external APIs UNKNOWN/NOT_RUN; V6-A12 stale test/evidence at older HEAD; keep local read-only, refresh tests/live read-only APIs, no second Control Center. |
| `agent_factory_harness_console_external` | ux | no | **OPTIONAL** | External `temporal-agent-harness[ui]` UI/API; not reused due no console auth + runtime blocked; future private read-only adapter only after recovery/auth review; no benchmark/qualification evidence. |
| `cmux_operator_view` | ux | no | **OPTIONAL** | Manual visual terminal shell/operator view only; not persistent state/task authority; roadmap keeps optional/manual with no reliable automation CLI; no measured benefit/evidence. |
| `agentops_optional_markdown_backlog` | integration | no | **OPTIONAL** | Optional AgentOps markdown backlog for standalone projects; must not replace X-Plan/external tracker; not used in AlphaDev where X-Plan is sole authority; no benchmark/benefit evidence. |

## 4. Mandatory controls vs optional intelligence: overhead attribution

**Mandatory controls are not optional tools.** They are retained on correctness/legal/safety grounds; their overhead is measured/attributed for optimization, not for removal:

- **Gitleaks security gate (OPTIMIZE, mandatory):** the only measured implementation-overhead optimization target. Raw issue brief records gore2regex startup cost and pre-change no-gore2regex result (152/152 checks in 274 s vs 1192 s), but the benchmark arms only produced local source/tests/docs; owner review, MR !449 disposition and successor `X2B_CI_TOOLCHAIN_IMAGE` provisioning plus a real CI sample are required before claiming any post-change duration or P95 improvement.
- **Security/secret protection, Quality/coverage governance, financial invariants, migration approval/writer fencing, exact-SHA/evidence/acceptance gate, release admission/production authorization, Harness² independent acceptance, X-Plan authority:** mandatory controls; no isolated overhead benchmark exists (mostly `UNKNOWN`/`PARTIAL`); emission/CI/validation time is not a reason to remove or weaken them. Existing evidence only shows local/control correctness (e.g., baseline security test 30 tests 0.41 s, 21/21 SQL replay, 43/43 + 23/23 negative controls, offline Harness² 39/39, X-Plan read-only reconciliation), not runtime cost.
- **Optional intelligence / context tools:** OpenFlowKit, SCIP and SpannerCG are optional task-class aids; Alpha-Wiki Core is required context memory but is not sold as a token-saving optimization. Measured X2B-69 overhead is attributed to composite arms only:
  - OpenFlowKit setup 85.765 s (+74.952 s fetch) and DRIFT on 4 model units; Arm B composite session overhead +42.4% wall / +35.7% input / +33.8% combined / +50.8% tool calls; no OpenFlowKit-only attribution.
  - SCIP setup 111.492 s; Arm C composite overhead +4.8% wall / +16.1% input / +12.6% combined / +27.1% tool calls; oracle FAIL 8/9 + not qualified; no efficiency gain.
  - SpannerCG Arm D not run; no overhead/value measurement; prior non-benchmark V3 evidence cannot substitute for the benchmark.
  - Other non-benchmarked components (Agent Factory, Temporal, Railway, Document Worker, prompt library, telemetry/analytics/console, optional views) have `UNKNOWN` or `PARTIAL` overhead evidence; no fabricated cost or benefit.
- **Provider cost:** all X2B-69 entry cost records remain `UNKNOWN` with `provider_cost_usd: null`; stored 0 is preserved only as raw metadata and never treated as a price.

## 5. Uncertainty, blockers and review triggers

### 5.1 Evidence/uncertainty gaps

1. **n=1 screening only:** single DevOps task, one model/config (`opencode-go/deepseek-v4.1-flash variant max`); no statistical significance, no P95/SLO claim, no longitudinal context retention/rework/long-term quality. Repeat protocol on at least three different real tasks across task classes (Backend, Financial, Frontend, Architecture, Refactoring, DevOps) and run longitudinal six-session chains.
2. **Composite-arm attribution:** B = Alpha-Wiki + OpenFlowKit; C = B + SCIP; no Alpha-Wiki-only, OpenFlowKit-only or SCIP-only arm. Next measurement: ablation arms with identical task/model/worktree/isolation and separate setup vs execution time; include independent blind oracle/review; record actual provider billing.
3. **Provider cost/billing missing:** stored cost 0 in sessions/comparison; actual cost `UNKNOWN`; obtain provider billing receipts and cost per accepted task before any economics decision.
4. **SpannerCG gate:** Arm D BLOCKED by EX-02 live Omni recovery / no `SPANNERCG_INTEGRITY_PASS`; do not substitute V2; after integrity/recovery PASS, run Arm D under identical protocol.
5. **SCIP qualification gap:** real artifacts lack SCIP `Import` role (EX-06); direct lookup works but qualification is `NATIVE_SCIP_NOT_QUALIFIED`; fix artifact/roles before claiming `NATIVE_SCIP_QUALIFIED`; treat references as references, not proven call graph.
6. **OpenFlowKit DRIFT:** 4 model units missing `package.json` evidence; resolve/scope drift and measure setup amortization/large repo behavior; keep discovery as evidence-bounded aid.
7. **Mandatory/runtime blockers (unchanged):** runtime EX-02 (Temporal 0 pollers, Railway crash/restart, stale deployed credential, Harness² SSH/Vault auth blocked); live Omni recovery; live X2B DB catalog/DSN authorization; X2B-69/MR !449 conflict and 4Prime X-Plan project absence; write/reconciliation auth absent; current-HEAD full coverage/hosted CI NOT_RUN; release admission NOT_GRANTED; `CONTROLLED_OPERATIONAL_READY` NOT ACHIEVED.
8. **New-file governance follow-up (not modified here):** this task only added new files. The new module `tools/tool_decisions.py` must be mapped in `architecture/module-boundaries.json` / profile and baseline by the controller/AD-01; the new contract/canon/report may also update canon ownership/discovery hashes under the controller's process. No existing shared file was edited to preserve ownership.

### 5.2 Next measurements required

- Repeat X2B-69-style protocol on 3+ distinct real tasks; include provider billing, startup/setup overhead separately, execution wall/tokens/tool calls, oracle + independent blind review, and rework count.
- Run longitudinal QUAL-07..13 six-session chain; measure context retention, first-pass acceptance, rework, regression prevention, knowledge reuse and goal completion; keep quality/resource verdicts separate.
- Run ablations: Native, Alpha-Wiki-only, Alpha-Wiki+OpenFlowKit, +SCIP after qualification, +SpannerCG after integrity PASS; report by task class/model/profile.
- Measure mandatory-control overhead separately (CI scan wall, coverage collection, validation gates, acceptance) without weakening correctness; only then consider optimization beyond gitleaks.
- Re-review each entry on its `review_trigger`; update register/version deterministically and preserve old evidence as historical.

## 6. Validation and evidence

Commands run from the isolated worktree (Python 3.15.2, stdlib only):

```bash
python3 -m tools.tool_decisions validate --json
# PASS; 29 entries; 0 errors; 0 warnings

python3 -m tools.tool_decisions validate --json \
  --benchmark-root tests/fixtures/tool_decisions/raw_benchmark
# PASS against compact fixture mirror

python3 -m tools.tool_decisions summarize --json
# deterministic summary; KEEP 20 / OPTIONAL 7 / OPTIMIZE 1 / CONSOLIDATE 1 / REMOVE 0

python3 -m unittest tests.unit.test_tool_decisions -v
# 26 tests OK

python3 -m unittest tests.unit.test_tool_decisions -q
# 26 tests OK
```

- Raw input evidence: `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/bench-x2b-69-20261223/` (`BENCH-06/comparison.json`, `BENCH-06/report.md`, `BENCH-00/report.md`, `BENCH-00/manifest.json`, `task-brief.md`, `evidence/session-arm-{a,b,c}.json`, `evidence/oracle-arm-{a,b,c}.json`, `evidence/openflowkit-pilot.log`, `evidence/openflowkit-version.log`, `evidence/scip-python-index.log`, `evidence/scip-verify.json`, `evidence/scip-lookup-{symbol,file}.json`, `contexts/arm-b/...`, `contexts/arm-c/...`, `contexts/arm-d/STATUS.md`).
- Sanitized evidence bundle: `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v7-a02-tool-decisions-evidence-20261224/` contains `benchmark-facts.json`, `validation-receipt.json`, `summary.json`, `tests.txt`, `commands.txt`, sanitized raw excerpts and `evidence-manifest.json` (SHA-256 provenance; no raw transcripts/secrets).
- Repository contract/register: `contracts/tool-decision.schema.json`, `governance/tool-decisions.json`, `tools/tool_decisions.py`, `tests/unit/test_tool_decisions.py`, `tests/fixtures/tool_decisions/raw_benchmark/**`.

**Terminal status:** `LOCAL_DECISION_REGISTER_VALIDATED` — honest evidence-bound decisions recorded; mandatory controls retained; X2B-69 remains n=1 screening; no comparable accepted-task efficiency improvement or provider-cost claim is made.
