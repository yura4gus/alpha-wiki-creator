# Lifecycle Prompt — Recover

Thin stage wrapper for the `recover` prompt bundle. Durable state lives in
Temporal/Factory receipts, the origin branch `factory/<task_id>` and pushed
checkpoints; reuse the existing recovery contracts instead of adding a service.

## Purpose

Restore an interrupted or failed task/worktree from durable evidence without
repeating confirmed side effects or losing acceptance context.

## Inputs (project slots)

- Base prompt: this wrapper plus registry supports.
- Project Standard: `AGENTS.md` and Factory recovery contracts.
- Task Specification: `task_id`, workflow id and original acceptance criteria.
- Alpha-Wiki context: pinned task context file and relevant wiki pages.
- Repo state: receipt entries, pushed checkpoint SHAs (`Factory-Step` trailers),
  origin branch, approval state and worktree state.
- Acceptance criteria: remaining gates and evidence required to close the task.

## Contract

- Inspect durable state first: receipt under `FACTORY_STATE_DIR`, workflow status,
  pending approval, step trailers, origin branch and worktree state.
- Reuse existing checkpoint, heartbeat, cancel and recovery semantics from
  `factory/README.md` (Recovery and idempotency) and `factory/HARNESS.md`
  (Troubleshooting); do not rerun a confirmed step or duplicate a PR/transition.
- Keep approval authority with the operator; report approval waits as waiting, not
  failure.
- Separate recovered, still blocked (`EX-*` / `NEEDS_OWNER`) and failed states.
  Preserve exact errors; never print credentials, tokens or env values.
- Do not introduce a new service, database, queue or lock; no force-push.

## Forbidden actions

- No fabricated runtime recovery or acceptance evidence.
- No unapproved external side effects, credential disclosure or nested subagents.

## Output

Recovery verdict, evidence paths/SHAs, reused versus rerun steps, remaining blocker
and one next action.

## References

- `factory/README.md`
- `factory/HARNESS.md`
