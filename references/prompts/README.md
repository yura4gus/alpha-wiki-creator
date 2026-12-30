# Lifecycle Prompt Library Index

Read-only index for the eight AlphaDev lifecycle stages (`startup`, `plan`,
`implement`, `review`, `test`, `release`, `handoff`, `recover`). It references
existing authoritative files, commands, skills and code-owned prompts by
repository-relative path and SHA-256. It does not store or copy prompt bodies.

## Layout

| Path | Role |
|---|---|
| `registry.json` | Versioned index, schema `alphadev.prompt-registry/1`, `version: 1`. |
| `stages/plan.md`, `stages/implement.md`, `stages/test.md`, `stages/recover.md` | Thin wrappers added only where no canonical lifecycle prompt existed. |
| `tools/prompt_library.py` | Stdlib-only read-only verifier and bundle resolver. |
| `tests/unit/test_prompt_library.py` | Schema, hash, stale/missing source, secret, duplication and reviewer parity tests. |

`startup`, `review`, `release` and `handoff` point directly to existing
authoritative sources (for review, the `PROMPT` constant in
`factory/src/agent_factory/reviewer.py`). Review semantics stay in code; the
constant is extracted through `ast` and parity-checked without importing or
editing the reviewer.

## Stage coverage

| Stage | Primary source | Kind |
|---|---|---|
| `startup` | `docs/operations/STARTUP.md` | existing operational entrypoint |
| `plan` | `references/prompts/stages/plan.md` | thin wrapper |
| `implement` | `references/prompts/stages/implement.md` | thin wrapper |
| `review` | `factory/src/agent_factory/reviewer.py::PROMPT` | code-owned prompt constant |
| `test` | `references/prompts/stages/test.md` | thin wrapper |
| `release` | `skills/release-check/SKILL.md` | existing skill |
| `handoff` | `skills/handoff/SKILL.md` | existing skill |
| `recover` | `references/prompts/stages/recover.md` | thin wrapper |

Each entry also pins supporting files in `supports`. Every source carries
`path`, `sha256`, `source_type` and `description`; a code-owned source also
carries `selector`.

## Hash and version rules

- File sources hash raw file bytes. Selector sources hash the exact UTF-8
  string value of the named top-level Python constant.
- `version` is an integer per registry and per entry; bump the affected entry
  when its prompt or role contract changes.
- Update a source's `sha256` deliberately in the same change when its canonical
  file changes. `verify` reports `CHANGED` for stale pins and `MISSING`,
  `MISSING_SELECTOR` or `INVALID` as distinct failures; `resolve` refuses
  stages whose verification failed.
- Registry strings are single-line metadata descriptions/pointers only. Prompt
  bodies, long snippets, absolute host paths and credential-shaped values are
  not stored. Wrappers are concise and link shared contracts instead of copying
  Alpha-Wiki skills or X2B standards.

## Prompt bundle metadata

`resolve --stage <stage>` renders `alphadev.prompt-bundle/1` with the fixed
assembly slot order:

1. `Base prompt` — resolved primary and supporting source pointers (no bodies).
2. `Project Standard` — pointer to `AGENTS.md` and approved standard files.
3. `Task Specification` — pointer to `TaskSpec` or X-Plan issue binding.
4. `Alpha-Wiki context` — pointer to `wiki/graph/context_brief.md` and task context.
5. `Repo state` — pointer to pinned SHA, branch/worktree and deterministic facts.
6. `Acceptance criteria` — pointer to criteria, `test_command` and `owned_paths`.

Callers may append repo-relative pointers per slot. The resolver rejects
absolute host paths, parent traversal, control characters and credential-shaped
values. It performs no file writes, no network calls, no model calls and does
not read environment values into output.

## Usage

From the repository root:

```bash
python3 -m tools.prompt_library list
python3 -m tools.prompt_library list --json
python3 -m tools.prompt_library get --stage implement
python3 -m tools.prompt_library verify
python3 -m tools.prompt_library verify --stage review
python3 -m tools.prompt_library resolve --stage plan \
  --task-spec "X-Plan issue binding" \
  --acceptance-criteria "frozen acceptance criteria"
```

Exit codes: `0` verified/rendered, `1` failed verification or invalid input
registry/pointer, `2` CLI usage error. Python API: `load_registry`,
`verify_registry`, `verify_stage`, `verify_source`, `list_stages`, `get_stage`,
`resolve_stage` (alias `render_bundle`) and `sanitize_pointer`.

## Gaps and next integration points

Tracked in `registry.json` `gaps`:

- `GAP-01`–`GAP-04` (`MITIGATED`): no canonical lifecycle prompt existed for
  `plan`, `implement`, `test`, `recover`; thin wrappers reference existing
  contracts instead of duplicating them.
- `GAP-05` (`OPEN`): review prompt is code-owned; only `PROMPT` is indexed.
- `GAP-06` (`OPEN`): unified Project Standard (AD-02) is undefined; `AGENTS.md`
  is the baseline pointer.
- `GAP-07`/`GAP-08` (`OPEN`): Factory `build_context` (AD-04.3) is not yet wired
  to this resolver, and X-Plan task/acceptance binding (AD-04.4) is not yet
  propagated into `TaskSpec`.

Next integration points: Factory context assembly should call
`resolve_stage(prompt_stage, root=plugin_root)` and record the registry/stage
version and source hashes in `ContextResult.sources`; X-Plan binding should
supply the Task Specification and Acceptance criteria slots read-only.
