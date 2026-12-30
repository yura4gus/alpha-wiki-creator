# Lifecycle Prompt — Plan

Thin stage wrapper for the `plan` prompt bundle. X-Plan owns task state and
dependencies; Alpha-Wiki `orchestrate`/`backlog` and the subagent contract own
their workflows. Load those sources from the registry; do not copy them here.

## Purpose

Turn an owner goal or X-Plan task into a bounded, acceptance-ready plan with
owners, dependencies, write scopes and evidence paths.

## Inputs (project slots)

- Base prompt: this wrapper plus registry supports.
- Project Standard: `AGENTS.md` and approved project standard files.
- Task Specification: X-Plan binding or task brief (goal, constraints, owned paths).
- Alpha-Wiki context: `wiki/graph/context_brief.md` and task-relevant pages.
- Repo state: pinned base SHA, branch/worktree, dirty state or worktree digest.
- Acceptance criteria: frozen criteria, verification commands, evidence path.

## Contract

- Use the existing tracker (X-Plan or repository backlog); do not create a second
  task manager, roadmap or backlog.
- Split only independent work into tracks or steps; assign one owner, disjoint
  write scopes and dependencies per unit.
- Map each requirement to a concrete acceptance check and evidence path. Keep
  unknowns `UNKNOWN`; never invent gates, secrets, approvals or evidence.
- Read-only unless the task explicitly authorizes writes.

## Forbidden actions

- No nested delegation, shared-remote refresh or unapproved external writes.
- No fabricated acceptance, runtime PASS or owner approval.

## Output

One bounded plan: objective, scope/non-scope, tracks/steps, owners, dependencies,
write ownership, acceptance mapping, risks, and a single next action.

## References

- `skills/orchestrate/SKILL.md`
- `skills/backlog/SKILL.md`
- `references/codex-subagent-orchestration.md`
- `references/concept.md`
