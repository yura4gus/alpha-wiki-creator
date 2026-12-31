# Agent Ops Automation Runbook — Deterministic Waits, Mailboxes and Session Wake Rules

Status: operational runbook (non-canonical; X-Plan remains sole task authority and `docs/roadmap-execution.md` remains the only active product roadmap).
Scope: multi-session / multi-agent coordination inside AlphaDev and `alpha-wiki-creator` authority only.

## 1. Provenance and hard boundaries

- Pattern source: knowledge transfer from Coordinator `ses_d5b2c6e1affeH74Px9wanYuaTd`, playbook
  `/Users/yuragus/r31-reports/evidence/fbo-v4-20261225/reports/DEV_AUTOMATION_PLAYBOOK_FOR_ALPHADEV_OPS_20261231.md`
  with verified sha256 `eef69746735dc135a21b4115c89efd8577e47599d6820fa97dbd008134b2ab28` (`28717` bytes, mode `0600`).
- **Knowledge transfer grants NO new permissions.** Never touch external X2B Stage/DB/containers/Vault/runners/protected branches, arbiter (`EA`) files, ledgers or counters; never copy tokens/keys between machines; never modify other agents' git worktrees.
- **Never restart OpenCode service, shared proxies or other coordinators' daemons/watchers** (for example `supervisor_daemon.py` PID 67252, `ea_trigger_watch.py`, HTTP proxy PID 82457). Our helpers run only inside our own worktrees or explicitly owned AlphaDev temp/evidence directories.
- **Reuse authorities, do not build a parallel framework:**
  - X-Plan/ITSPlan = sole writable task/backlog authority (writes only with explicit owner authorization). Local JSON mailboxes are coordination envelopes, never a second backlog or task state store.
  - Temporal = durable workflow state for Factory tasks. `TaskWorkflow` / `BatchWorkflow` executions keep using Temporal histories and Factory receipts; do not move Factory workflow state into file mailboxes.
  - Agent Factory = AgentID and assignment ownership; Git/CI = code/pipeline evidence; Alpha-Wiki = memory; Harness² = independent verification only.
- Small stdlib-only helper module: `tools/agent_ops_bridge.py` (CLI `python -m tools.agent_ops_bridge`). It performs **zero network calls and zero subprocess execution** and never spawns or resumes LLM sessions by itself.

## 2. Core principle and four layers (adapted to AlphaDev)

LLMs make judgments, write code and verify evidence; deterministic non-LLM processes do waiting, deduplication, atomic file writes, cursors and wake-ups.

1. **Durable file envelopes** for cross-session handoffs outside Temporal: JSON files written atomically in mode `0600` referenced by `{path, sha256, bytes, mode}` (`file_ref` / `verify_file_ref`). Never overwrite immutable message/evidence files (default `overwrite=False` uses `os.link` atomic non-overwrite); timestamp names uniquely and archive superseded receipts rather than editing history.
2. **Deterministic Python waiters/watchers**: bounded file waits (`wait_for_files` / `watch-files`) with strict wall-clock deadlines and `fcntl.flock(LOCK_EX | LOCK_NB)` single-instance guard (`exclusive_flock`). Duplicate watcher with same `--lock-file` exits `0` immediately (`reason: duplicate_instance_skipped`).
3. **Harness `<background-result>` wake-ups (0 LLM tokens while waiting)**:
   - Run bounded watcher with `shell(command="python3 -u -m tools.agent_ops_bridge watch-files ...", background=True)` and **immediately end your model turn**.
   - Do **not** poll the background shell output file in a model loop. On process exit the OpenCode harness injects `<background-result kind="shell" ...>` into the session and resumes the model with the exact stdout (single-line JSON summary with `reason`, `matched`, `elapsed_seconds`, and `file` sha256 ref on match).
   - Same rule for `subagent`: child notifications arrive on child idle; never fan out duplicate writers on the same worktree or file.
   - Give watchers a `stop_file` (`exit 3`) or bounded deadline (`exit 2`) so abandoned watchers terminate cleanly instead of running forever. Do not rely on killing PIDs blindly.

CLI contract for `watch-files`:
- exit `0`: `matched: true` (event observed and sha256-pinned) **or** `duplicate_instance_skipped` (lock already held).
- exit `2`: `deadline_exceeded` — stdout still contains full JSON summary.
- exit `3`: `stop_file` reached.
- Always pass `--log-file` (or read stderr) and inspect `predicate_errors`: predicate/stat exceptions are logged visibly to stderr and optional `0600` log file, never silently swallowed in an empty `except: sleep` loop.

## 3. OpenCode session idle checks and non-interrupting sends

### 3.1 Prefer native harness messaging from inside a session
When already inside an OpenCode session with tools, use native `tools.opencode.session.prompt`:
- Target BUSY or state uncertain → **always** `queue: true` (non-interrupting queued delivery — never abort a running model/tool turn or an active execution window). Safe default when in doubt.
- Wake IDLE session only when `queue` resume behavior is genuinely needed **and** target is verified IDLE (3.2).

### 3.2 IDLE predicate before waking or `resume=True`
Never guess idle from `session_v2.idle_outcome` or `job.status` alone — during this project those columns lagged resumed subagent sessions by many minutes (sessions showed `idle_outcome=failed` while actively running tools).
- Fetch recent messages (`GET /api/session/<sid>/message?limit=5` via `opencode api get` with list argv, or read-only SQLite `session_message` as cross-check).
- Sort explicitly by `(m.get("time") or {}).get("created") or 0` (or `time_created` fallback). Never trust returned order (`is_idle_messages` does this and unwraps nested `data`).
- IDLE iff last message `type == "idle"` OR `finish == "stop"`, AND `retry` is falsy, AND `type != "compaction"`. Empty message list is not IDLE.

### 3.3 Verified delivery, dedup tags, cursors and bounded recovery
- Every cross-session prompt gets a unique dedup tag (e.g. `[[ALPHA_OPS_<hex>]]`) so auto-wakes can be recognized and not repeated.
- Advance cursor (`save_cursor`, atomic `0600`) **only after verified delivery** (`mid` present via `GET /api/session/<sid>/message/<mid>` or `/inbox`, or verified row in SQLite after send). If using raw CLI `opencode api post` with `{"id": mid, "text": text, "delivery": "steer", "resume": ...}`, sleep ~0.8s and verify `mid` on readback.
- Inbox-signature wake (`inbox_signature` = sha256 of sorted unread IDs + count; `should_wake_for_inbox` + `record_inbox_wake`): wake an IDLE non-arbiter session with unread items at most once per distinct signature. Strict reviewer/arbiters own their own triggers — never direct-prompt a role whose governance policy assigns a dedicated watcher.
- Bounded crash recovery (`should_recover_failure` / `record_failure_resume`): only `outcome == "failed"` AND IDLE, never when `retry` or `compaction` active, at most **2 resumes per failure timestamp marker**. Preserve partial work on disk; prompt continuation explicitly says never to duplicate side effects already completed.

## 4. Idempotency, single-fire claims and runner contracts

- **Idempotency first:** check existing result receipts/output files at start AND before executing. `claim_once` (`O_CREAT | O_EXCL`, mode `0600`) creates its claim marker **ONLY AFTER** `validate()` passes all assertions — a failed assertion never leaves a burnt marker blocking later valid runs. `already_done` callback short-circuits before marker creation.
- **Check real tool commands, not read file contents:** before prompting an executor for a single-use action check recent tool parts with `command_already_seen(parts, needle)` (reads only `state.input.command` strings, including nested `data.state.input.command`). Reading an approval script containing `--execute` must never count as having executed it. Include in execution prompts: *"If this exact approved run has ALREADY started/completed, do NOT run a second time — report the existing receipt ref."*
- **Read payload contract before writing a runner:** inspect `sys.argv` (`cfg` index!), required env names, `CFG[...]` keys, stdout markers (`__..._JSON__`) and exit semantics. Payload exiting `0` with `"status": "FAIL"` must be classified FAIL by parsed status, transport code and lock state — never by rc alone. Match real transport return attributes (`Completed.code` vs `.returncode`).
- **Avoid circular sha pins:** never embed a receipt hash inside a script whose own hash goes into that receipt. Wrapper verifies `sha256(__file__)` against external receipt's `wrapper_sha256` (`verify_script_self_hash` / CLI `self-hash`).
- **Offline runner tests:** `py_compile` catches syntax only. Execute runner logic offline (`runpy.run_path` or direct function call) with mocked transport returning the **real** return type/attributes before any review or live window.

## 5. Path, shell, git and worktree hygiene

- Use `Path(p).is_file()`, never bare `.exists()`, on file paths: `Path("").exists()` is `True` because it resolves to `.` (directory) and `read_text()` then fails with `Is a directory: '.'`. `file_ref` enforces `.is_file()` and raises `ValueError` cleanly.
- `min_mtime` in `watch-files` skips old files (`st.st_mtime` check) without reading them; skip `*.sha256` sidecars; never recursive-glob `**` across huge trees (`node_modules`, `/Users/yuragus/r31-reports`) — list only specific known directories. Inspect producer handoff schema keys once synchronously before launching a background loop — never guess keys inside a loop.
- Never call `write` tool and a dependent `shell` run of that new file in the same parallel tool batch. Write file → separate later call `py_compile` / test → run.
- Never backticks or `$()` inside double-quoted `python -c "..."` (shell substitution corrupts code). Put scripts in files or heredocs; avoid backslash-quote inside single-quoted Python strings (use raw triple-double-quoted strings). Write test code as files, not `class`/`def` after `;`.
- Git safety:
  - Never reset/stash/checkout/overwrite another agent's worktree or shared checkout. One writer per worktree and one writer per shared file per wave.
  - Read-only git on others' worktrees: `GIT_OPTIONAL_LOCKS=0` so `git status`/`diff` never create `.git/index.lock`. (Avoid bare `python3` on hosts where Homebrew Python 3.15 has broken `pyexpat`; use repo `.venv/bin/python`.)
  - Check `git remote -v` before pushing; push explicit `src:refs/heads/...` refspec, never bare `--tags`. Do not assume `origin` points to the expected host, and verify credential identity if multiple accounts exist (this repo required account `yura4gus` while default active `gh` account was `Binibit-Labs`; use scoped per-command credentials without mutating global active account or printing tokens).

## 6. Single-writer governance, locks and lifecycle honesty

- Single-writer maps: shared mutable canonical state has exactly one writer role per wave (AlphaDev controller model). Non-writers send proposal text/files to the writer. Cross-check hashes on disk rather than prose summaries: agents can write stale pins or times in prose templates while underlying JSON receipts are exact.
- Exclusive runtime executor and serial windows: privileged/deploy/DB/runtime actions belong to explicitly authorized roles and approved runbooks only. Serialise windows with OS `flock` inside approved helpers (`flock` lock file stays persistent `0600`, never unlinked on exit — unlinking breaks inode mutual exclusion), one non-overlapping window at a time, readback that prior lock is released. Bridges/watchers never execute privileged Stage/DB/deploy steps — they only observe local files and assemble messages for authorized roles.
- Single-use approvals: consumed once execution window/lock is entered per approval terms; no blind retries on ambiguity. Root-cause from raw bytes offline locally before spending live single-use attempts.
- Secret hygiene: private mailboxes/scripts/receipts `0600` (directories containing sensitive material `0700`); never pass tokens in argv (`ps` visible — pass via env/stdin/curl `--config -`), redact tokens in logs, never write credentials into Git receipts or cross-machine copies.
- Lifecycle & metric honesty (AlphaDev binding):
  - `LOCAL_PASS != CI_PASS != MERGED != DEPLOYED != RUNTIME_VERIFIED != ACCEPTED`. R1 package release never implies R2 deployed runtime or R3 operational acceptance (`CONTROLLED_OPERATIONAL_READY`). Never conflate checkpoint `ACCEPTED_FOR_CHECKPOINT` with release acceptance.
  - `UNKNOWN` is not zero, `NOT_RUN` is not PASS, `STALE` receipt is not current; every receipt binds exact 40-hex SHA (and baseline SHA where applicable) and fresh UTC timestamp. Use **explicit reference clocks** in time-dependent tests instead of hardcoded timestamps compared to real `now` (avoid date-expiring fixtures).
  - SLO/budget numbers label targets vs measured; provider cost stays `UNKNOWN` without billed provenance. Never weaken tests, thresholds or exclusions to manufacture PASS.
- Quota and host capacity: OpenCode Go monthly/5-hour limits and host sleep interrupted sessions/tests during AlphaDev work. Pause fan-out on repeated `provider.go-limit` errors instead of retry storms; wrap multi-minute local verification runs in `caffeinate -i` on macOS and use locked `uv` environments (`uv sync --dev --locked` matching CI Python version) so Python 3.12 vs 3.14 differences and time-bomb sleeps are caught before tag/push.

## 7. CI and release pipeline lessons (apply within repo authority)

- Measure actual CI runners/slots and wall times from job APIs rather than labels. Stagger non-urgent heavy branch/tag pushes and keep release tags clean (`plugin-ci` on `v*` plugin tags vs `alphadev-release-*` platform release lane). Never edit CI YAML mid-campaign to silence a failing job.
- GitLab-specific lessons apply only to GitLab repos when authorized: `workflow.auto_cancel` can cancel release campaign jobs on new `main` commits — retry canceled jobs on the same pipeline ID (preserves exact SHA) and do not edit CI config mid-campaign; disk preflight before multi-GB dind pulls (preserve cache volumes; remove only stale buildx builder containers for stale DNS when authorized). Pausing a runner does not stop cloud billing — honor owner budget/no-deletion rulings immediately and persist `0600` decision receipts.
- Docker label formats with hyphenated keys: never Go-template dot-paths like `.Networks.x2b-pilot-v5-net` — use `{{json .NetworkSettings.Networks}}` plus `json.loads`. Never `env -i` stripping `SSH_AUTH_SOCK` when SSH agent auth is needed.

## 8. Post-compaction recovery and ready-to-use commands

After `type == "compaction"` re-read authoritative files on disk (pinned path + sha256) and verify them (`verify-ref`) rather than trusting summary prose. Keep static per-role boundary/pin packets `0600` for recurring roles where appropriate (never a parallel task database).

Reusable commands from repo root with project Python:

```bash
# 1. Bounded single-instance local watcher (run via shell(background=True), then END model turn)
.venv/bin/python -m tools.agent_ops_bridge watch-files \
  --path /path/to/events/verdict-<id>.json \
  --min-mtime "$(python3 -c 'import time; print(time.time()-5)')" \
  --timeout-seconds 1500 --poll-seconds 2 \
  --lock-file /path/to/watcher-state/my-verdict.lock \
  --stop-file /path/to/watcher-state/stop.flag \
  --log-file /path/to/watcher-state/watch.log

# 2. Atomic immutable 0600 envelope write (prints sha256 ref; refuses overwrite without --overwrite)
.venv/bin/python -m tools.agent_ops_bridge put-json \
  --target /path/to/mailbox/msg-20261231T120000Z.json --json-file /path/to/payload.json

# 3. Verify a hash-pinned file reference on read (post-compaction / pre-execution)
.venv/bin/python -m tools.agent_ops_bridge verify-ref --ref-json /path/to/ref.json --require-private-mode

# 4. Wrapper self-hash check against external approval receipt field (no circular pin)
.venv/bin/python -m tools.agent_ops_bridge self-hash \
  --script /path/to/wrapper.py --expected-sha256 "<wrapper_sha256_from_receipt>"
```

Tests: `tests/unit/test_agent_ops_bridge.py` — all offline in `tmp_path` (mode checks, non-overwrite atomicity, claim-after-validation, flock cross-process exclusion, command-vs-read disambiguation, idle/retry/compaction rules, inbox dedup and bounded recovery cursors, bounded watch deadlines/stop-file/logged predicate errors, CLI exit codes).
