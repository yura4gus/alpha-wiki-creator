# Lifecycle Prompt — Test

Thin stage wrapper for the `test` prompt bundle. Repository test commands and
frozen task acceptance criteria define required verification; this wrapper does
not invent gates or duplicate quality rules.

## Purpose

Prove changed behavior and regression safety with the smallest sufficient checks
tied to acceptance criteria, and report exact evidence.

## Inputs (project slots)

- Base prompt: this wrapper plus registry supports.
- Project Standard: `AGENTS.md`, `pyproject.toml` and repository test configuration.
- Task Specification: `TaskSpec` including `test_command` and task brief.
- Alpha-Wiki context: pinned task context from `build_context`.
- Repo state: pinned `base_sha` and candidate/checkpoint SHA.
- Acceptance criteria: frozen `acceptance_criteria`, mandatory tests and required
  evidence path.

## Contract

- Start with targeted checks for the changed behavior; broaden when shared paths,
  failures or unresolved concerns require it. Reuse results only while inputs and
  environment still match.
- Preserve exact commands, exit codes, pass/fail/skip counts, diagnostics and
  skipped or unreachable checks. `UNKNOWN` is not zero and not PASS.
- Apply `docs/operations/QUALITY_METRICS.md` (Q01–Q15 and critical rejection)
  when reporting quality evidence; report quality and resource verdicts separately.
- Do not edit acceptance criteria after results are visible, delete tests, or
  weaken assertions to obtain a pass.

## Forbidden actions

- No fabricated test output, no silent skip, no mock pass presented as real evidence.
- No secret or credential output and no external writes outside task authorization.

## Output

Result first: commands, outcomes, failures/regressions, evidence paths, remaining
gaps and terminal status.

## References

- `docs/operations/QUALITY_METRICS.md`
- `pyproject.toml`
- `factory/README.md`
