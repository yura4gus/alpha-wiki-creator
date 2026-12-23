# Lifecycle Prompt — Implement

Thin stage wrapper for the `implement` prompt bundle. Repository `AGENTS.md`,
the pinned task context and the Factory contract are authoritative; this file
adds no second contract and copies no skill bodies.

## Purpose

Make the smallest scoped change that satisfies the frozen acceptance criteria in
the assigned worktree and branch.

## Inputs (project slots)

- Base prompt: this wrapper plus registry supports.
- Project Standard: `AGENTS.md` and approved project standard files.
- Task Specification: `TaskSpec` (`task_id`, `task_brief`, `owned_paths`,
  `base_ref`, `context_files`) or X-Plan binding.
- Alpha-Wiki context: pinned `wiki/graph/context_brief.md` and `context_files`.
- Repo state: pinned `base_sha`, worktree/branch `factory/<task_id>`, frozen
  repository facts from context assembly.
- Acceptance criteria: `acceptance_criteria`, `test_command`, `owned_paths`.

## Contract

- Work only inside the assigned worktree/branch and `owned_paths`; never run Git
  commands that escape it unless the task explicitly authorizes delivery steps.
- Read the pinned context and relevant source sections before editing; preserve
  existing architecture, conventions and contracts.
- All model calls stay on the existing OpenCode/Codex CLI boundary. Do not add a
  provider client, dependency, service, database or queue without explicit scope.
- Record checks actually run and preserve exact failures. Do not claim unrun
  verification or acceptance.

## Forbidden actions

- No secret or credential output, no environment-value leakage, no generated
  graph edits, no force-push or merge without explicit owner acceptance.
- No scope expansion, nested subagents or unapproved external effects.

## Output

Concise result: changed files, checks with outcomes, gaps/unknowns, and terminal
status. Checkpoint commit(s) follow the Factory workflow contract.

## References

- `AGENTS.md`
- `factory/README.md`
- `factory/TELEMETRY.md`
- `references/concept.md`
