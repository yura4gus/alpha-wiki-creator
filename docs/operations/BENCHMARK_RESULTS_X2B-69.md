# Benchmark Result — X2B-69 (First Pilot)

Date: 2026-12-23. Protocol: [`BENCHMARK_PROTOCOL.md`](BENCHMARK_PROTOCOL.md).
Task: real ITSPlan X2B-69 (`CI-04`, CI toolchain gitleaks derivative), baseline
`46d46a847127ac7b65807cdd8cbedde67cf09688`, model `opencode-go/deepseek-v4.1-flash`
variant `max`. **n=1 per arm — screening evidence, not statistical proof.**

## Results

| Arm | Candidate | Oracle | Blind review | Wall s | First edit s | Uncached input | Output | Reasoning | Cache read | Tool calls | Files | LOC +/- |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| A — Native Control | `5118ea69` | PASS 9/9 | ACCEPT #2 | **340.5** | **182.4** | **123,501** | 22,768 | 23,972 | 2,128,384 | **59** | 9 | +491/-19 |
| B — Alpha-Wiki + OpenFlowKit | `b346c8f1` | PASS 9/9 | ACCEPT #1 | 484.8 | 249.4 | 167,531 | 25,846 | 34,409 | 3,773,952 | 89 | 9 | +425/-22 |
| C — Alpha-Wiki + OpenFlowKit + SCIP | `ed02f314` | FAIL 8/9 | ACCEPT #3 | 356.8 | 203.9 | 143,370 | 22,350 | 25,917 | 3,037,440 | 75 | 9 | +401/-22 |

- **Delta vs A:** B — wall +42.4%, uncached input +35.7%, combined tokens +33.8%, tool calls +50.8%; C — wall +4.8%, uncached input +16.1%, combined +12.6%, tool calls +27.1%.
- **Oracle:** A/B 9/9 PASS; C 8/9 FAIL only `C07_docs_no_overclaim` (regex did not recognize C's wording; blind review semantically passed docs). Formal oracle FAIL kept.
- **Blind review:** all three `ACCEPT`; no blocker. Ranking: c1=Arm B (strongest end-to-end metadata verification/parser), c2=Arm A (strong pin validation), c3=Arm C (functionally compliant, minor parser/test gaps). Minor findings only.
- **Setup overhead (one-time):** A 0; B OpenFlowKit 85.8 s (+ ~75 s first fetch), `DRIFT` on 4 model units missing `package.json` (source SHA exact; discovery aid only); C SCIP 111.5 s, `NATIVE_SCIP_NOT_QUALIFIED` (imports role absent in scip-python 0.6.8), lookup-only.
- **Provider cost:** stored `0` in session metadata; actual billing `UNKNOWN` (not fabricated). No external effects; all worktrees isolated; no live MR/ITSPlan/Stage/Docker/registry/network actions.

## Decision

- **For this task class: `RETAIN_NATIVE_BASELINE`.** Arm A matched correctness (oracle 9/9) and was fastest and cheapest by tokens/tool calls; B passed but paid a cost without measured efficiency gain; C did not improve efficiency and failed one oracle gate.
- Alpha-Wiki/OpenFlowKit/SCIP remain optional; SpannerCG Arm D remains **BLOCKED** (`EX-02` live Omni recovery; no V2 substitution).
- **BENCH-07 deferred:** live Draft MR `!449` already exists (hidden oracle reference, owner review pending); do not create a duplicate MR or provision `X2B_CI_TOOLCHAIN_IMAGE` from benchmark. Reconcile only after owner disposition.
- Next: repeat protocol on three different real tasks; include SCIP/SpannerCG arms only when exact-SHA and integrity gates are admitted.

## Evidence

Root: `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/bench-x2b-69-20261223/`:
`BENCH-00/report.md`, `BENCH-06/report.md`, `BENCH-06/comparison.json`, `evidence/oracle-arm-{a,b,c}.json`, `evidence/session-arm-{a,b,c}.json`, `task-brief.md`, `contexts/`, `worktrees/`, `oracle/`.


## Quality First reassessment (2026-12-23)

Original measurements above are preserved unchanged. Under the Quality First weights
([`QUALITY_METRICS.md`](QUALITY_METRICS.md)) the resource delta is only the 5% secondary block;
quality/context/outcome/discipline represent 95%.

| Criterion | Native A | Alpha-Wiki + OpenFlowKit B | Alpha-Wiki + OpenFlowKit + SCIP C |
|---|---|---|---|
| Task accuracy (oracle) | 9/9 | 9/9 | 8/9 (`C07` docs regex only) |
| Independent blind review | ACCEPT #2 | **ACCEPT #1** | ACCEPT #3 |
| Robustness / parser strictness | Good | **Best** | Below B (parser `any`, `-ldflags`, thinner edge tests) |
| Added / deleted LOC | +491 / −19 | **+425 / −22** | +401 / −22 |
| Context retention across sessions | NOT_TESTED | NOT_TESTED | NOT_TESTED |
| Rework iterations after review | NOT_MEASURED (single pass) | NOT_MEASURED (single pass) | NOT_MEASURED (single pass + oracle doc fail) |
| Long-term quality / regression | NOT_TESTED | NOT_TESTED | NOT_TESTED |
| Wall-clock (secondary 5%) | **340.5 s** | 484.8 s | 356.8 s |
| Uncached input (secondary) | **123,501** | 167,531 | 143,370 |

- **Quality verdict (preliminary):** Arm B leads quality implementation (oracle pass, blind
  review #1, smaller diff than A, strongest metadata/parser robustness). Arm A is #2 quality,
  Arm C #3 (oracle docs failure + weaker robustness). Context retention, rework and long-term
  quality are unmeasured — final quality advantage is not proven from one task.
- **Resource verdict:** Arm A leads speed/tokens/tool calls; C second; B third. Provider cost
  is `UNKNOWN`.
- **Combined decision:** do not declare Native the best engineering solution from wall-clock/
  token metrics alone. `RETAIN_NATIVE_BASELINE` from the earlier resource-oriented reading is
  superseded for quality assessment: X2B-69 is provisional **quality lead B**, resource lead A,
  and **overall provider decision remains `INSUFFICIENT_EVIDENCE` pending longitudinal
  multi-session benchmark** ([`LONGITUDINAL_BENCHMARK.md`](LONGITUDINAL_BENCHMARK.md)).
- **Tracks:** QUAL-03 reassessment done; QUAL-04 rubric defined in `QUALITY_METRICS.md`;
  QUAL-05/06 tracking contract defined in schema; QUAL-07..11/13 not run.
