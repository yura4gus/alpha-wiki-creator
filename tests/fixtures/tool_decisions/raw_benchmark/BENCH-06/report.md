# BENCH-06 — X2B-69 real engineering benchmark comparison

Generated: 2026-12-23T18:08:44Z

Task: X2B-69, baseline `46d46a84…`, model `opencode-go/deepseek-v4.1-flash variant max`, n=1 per arm (screening only).

| Arm | Blind label | Candidate | Oracle | Wall s | Time to first edit s | Uncached input | Output | Reasoning | Cache read | Tool calls | Files | LOC +/- |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| arm-a | c2 | `5118ea69` | PASS 9/9 | 340.529 | 182.367 | 123,501 | 22,768 | 23,972 | 2,128,384 | 59 | 9 | +491/-19 |
| arm-b | c1 | `b346c8f1` | PASS 9/9 | 484.799 | 249.363 | 167,531 | 25,846 | 34,409 | 3,773,952 | 89 | 9 | +425/-22 |
| arm-c | c3 | `ed02f314` | FAIL 8/9 | 356.845 | 203.878 | 143,370 | 22,350 | 25,917 | 3,037,440 | 75 | 9 | +401/-22 |

## Delta vs Arm A

| Arm | Wall | Uncached input | Combined tokens | Tool calls |
|---|---:|---:|---:|---:|
| arm-a | +0.0% | +0.0% | +0.0% | +0.0% |
| arm-b | +42.4% | +35.7% | +33.8% | +50.8% |
| arm-c | +4.8% | +16.1% | +12.6% | +27.1% |

## Blind review

Reviewer verdicts: c1 (arm-b) ACCEPT rank 1; c2 (arm-a) ACCEPT rank 2; c3 (arm-c) ACCEPT rank 3. All functionally compliant; no blocker.

## Decision

- RETAIN_NATIVE_BASELINE for this task class.
- Alpha-Wiki/OpenFlowKit/SCIP remain optional; no measured efficiency gain on this task; SpannerCG D not admitted (EX-02 integrity); reproduce on 3 different tasks before generalizing.
- Integration: BENCH-07 deferred: live MR !449 already exists as hidden oracle / owner review pending; do not create duplicate MR or provision X2B_CI_TOOLCHAIN_IMAGE in benchmark.

## Caveats

- n=1 per arm; screening only, not statistical proof
- provider cost unknown; stored cost 0
- time-to-first-edit is first edit/write tool timestamp, not formal discovery benchmark
- OpenFlowKit report DRIFT for 4 model units; SCIP lookup limitation imports role absent
- oracle C07 regex failed docs wording while blind review passed docs semantically; formal oracle FAIL kept
