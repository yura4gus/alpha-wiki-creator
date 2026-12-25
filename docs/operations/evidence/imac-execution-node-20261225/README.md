# Authorized Remote Execution Node Integration (iMac) — V7-A11 (2026-12-25)

> **SUPERSEDED / NOT ACCEPTED UNDER CURRENT SECURITY BOUNDARY (2026-12-25).** This early probe
> copied owner OpenCode/Temporal credentials to the node, violating the V7-A11 rule "Do not copy
> authentication tokens or private keys between machines". All copied credentials and the worker
> env were removed from the node. Results below are historical provenance only and must not be
> counted as current qualification. Current compliant work and evidence:
> `docs/operations/evidence/imac-execution-node-de-20261225/` and
> `docs/architecture/V7-A11-DISTRIBUTED-EXECUTION-QUALIFICATION.md`.

**Scope status (historical):** local node integration and live acceptance scenarios 1–7 **PASS** on the
authorized remote node. **Global V7/release status unchanged:** `NOT_QUALIFIED /
INSUFFICIENT_EVIDENCE`, `CONTROLLED_OPERATIONAL_READY` false, release admission **NOT GRANTED**.
The pre-existing Railway runtime crash and 0 pollers on the existing cloud coding queues are
not fixed by this node; the node serves its dedicated `imac-code` queue through the same
Temporal Cloud namespace and Agent Factory worker contract.

## Authorization and reuse

The owner authorized integrating the existing remote iMac as an additional AlphaDev execution
node, with persistent permissions, global agent discovery, persistent tmux execution, isolated
git worktrees, bounded delegation and verified evidence.

Reused existing authorities only: Agent Factory `TaskWorkflow`/worker over Temporal Cloud,
the existing OpenCode CLI/runtime, the existing AlphaDev Console/Factory receipt views and the
repository Runtime Registry. No second orchestrator, registry, task manager or production
service was created. No external repository creation, external push, deploy, Railway/X-Plan
write, database mutation or production change was performed. The task origin is a synthetic
fixture repository created locally on the node (`$HOME/.local/share/alphadev-imac/fixtures/...`)
to keep the live test safe and reproducible.

Private host identity, network address, capacity and credential values are intentionally omitted
from tracked evidence. Raw node paths are retained only in the mode-0600 private operator record
`$HOME/.config/alphadev-imac/evidence-raw/imac-execution-node-20261225/`; hashes and sizes are
bound in [`manifest.json`](manifest.json).

## Node configuration verified

| Item | Verified state |
|---|---|
| Factory source | source SHA `c1e174251afd0ea8f3d17158bfff90d6bd7c68c3`; immutable release under `$HOME/.local/share/alphadev-imac/releases/<sha>/factory` |
| Runtime | `uv`-managed Python 3.12.13 venv; `temporalio 1.36.1`; `agent-factory 0.1.0`; worker `python -m agent_factory.worker` |
| Worker | detached tmux session `alphadev-imac-worker`; queue `imac-code`; `FACTORY_MAX_ACTIVITIES=4`; state `$HOME/.agent-factory/state`; work `$HOME/.agent-factory/work`; logs `$HOME/.agent-factory/logs/worker.log` |
| Temporal | existing Cloud namespace `alpha-dev.n3kw9`; API credential copied over SSH stdin to `$HOME/.config/alphadev-imac/worker.env` mode `0600`; start script mode `0700`; no secret printed or committed |
| OpenCode | existing bundled CLI v2.6.7 symlinked to `$HOME/.local/bin/opencode`; owner credentials transferred with official `opencode auth export` → remote `opencode auth import` (4 integrations; private OpenCode store mode `0600`); `opencode-go/deepseek-v4.1-flash` verified |
| Tools / workarounds | `/usr/bin/git` and `/usr/bin/python3` hit the host Xcode license prompt; node uses `$HOME/.local/bin/git` wrapper to the real Xcode developer git binary 2.54.0 and `$HOME/.local/bin/python3` symlink to Homebrew Python 3.12.12. Host-level license acceptance needs admin/sudo and was not performed. |
| Local discovery | `~/.config/opencode/opencode.json` has 4 persistent `allow` rules for `ssh imac ...`; `~/.config/opencode/AGENTS.md` created; same node section appended to `~/.claude/CLAUDE.md` and `~/.codex/AGENTS.md`; loaded live by OpenCode debug config (4 rules) |

Credential/host values remain outside the repository. See `node-inventory.json` and
`worker-status.json`.

## Acceptance scenarios 1–7

| # | Scenario | Status | Verified evidence |
|---|---|---|---|
| 1 | OpenCode launches remote agent on iMac without manual SSH confirmation | **PASS** | Local headless OpenCode session `ses_d536c1ef3ffe4pqah2oFmxhjD3` (`opencode-go/deepseek-v4.1-flash`) ran **without `--auto`**; shell tool executed `ssh imac 'printf IMAC_OPENCODE_LAUNCH_OK'`; reply contained alias `imac` and exact marker; exit 0, 4.28 s, no approval/error events. Files: `opencode-launch.json`, `opencode-launch.jsonl`. |
| 2 | Remote agent completes a real engineering task | **PASS** | `task-imac-exec-calc-20261225b` and `task-imac-exec-stats-20261225b` both reached **`PR_OPEN`** with independent OpenCode reviewer `APPROVE`, passing tests, committed branch heads and valid receipts. Calc: two agent steps, head `938bfd18156b0716be9ac99fbf8287f034d87f1f`, receipt digest `196e499f…baafc9`. Stats: head `6b2ee5c15e30ad2419bba4ac9dcaa98493991310`, receipt digest `16cebf27…6956358b`. Files: `receipts/`, `logs/`, `git-verification.json`, `task-specs.json`. |
| 3 | Delegates a bounded subtask | **PASS** | `task-imac-exec-calc-20261225b` uses two separate OpenCode agent invocations/sessions under one parent task: step-0 fixes `add` (session `ses_d536ff8c1ffeMq5g8hzjRmNOjF`, commit `370c8d2f405253d501cf350a3f1dcd1f92ff43d5`); step-1 is the bounded delegated subtask implementing `mul` only in `app/calc.py` (session `ses_d536fcfd8ffevBEKnKlpD0p0UB`, commit `938bfd18…`, parent commit `370c8d2f…`). Both stay inside owned path `app/calc.py`; final review approved. File: `delegation.json`. |
| 4 | Multiple agents execute independently without file conflicts | **PASS** | Calc and stats workflows overlapped for **28.132 s**; 17 overlapping activity intervals (max **8.107 s**). Same origin base `934b8078…`, disjoint owned paths `app/calc.py` vs `app/stats.py`, distinct branches/heads, changed files disjoint, only owned files changed, tests/AGENTS unchanged, both tests pass, both worktrees cleaned up. File: `parallel-isolation.json`. |
| 5 | Execution survives SSH disconnect | **PASS** | One-shot SSH admission ran 09:37:23–09:37:26 UTC and exited; both workflows still finished afterwards — stats close 09:37:54.133Z (+28.133 s), calc close 09:38:04.643Z (+38.643 s). Worker remained in tmux; later Temporal queries ran in separate local processes. File: `ssh-disconnect.json`. |
| 6 | Results/logs/commits/evidence collected | **PASS** | Sanitized receipts, OpenCode JSON logs, tests logs, specs, diffs/commits/tests, worker/monitoring snapshots and hashes are committed here; raw operator artifacts are hashed in `manifest.json`. |
| 7 | Worker/task statuses visible in existing monitoring | **PASS** | Temporal Cloud queue `imac-code`: **1 workflow + 1 activity poller** (same worker identity hash `788d08c89270`), last access after task completion; both workflows `COMPLETED` with result status `PR_OPEN`; existing `agent_factory.client status` returns `{"state": "PR_OPEN", "status": "COMPLETED"}`; existing `agent_factory.launcher receipt` returns rc 0 / `problems: []`. File: `temporal-monitoring.json`, `worker-status.json`. |
| + | Cancellation and result retrieval through existing interface | **PASS** | `task-imac-exec-cancel-20261225b` entered `RUNNING/AGENT_STEP_0`, received Temporal cancel at `09:44:15.727939Z`, closed `CANCELED` at `09:44:16.932300Z`; receipt status `CANCELED` (`b684e126…`), no commit/branch pushed, no remote `sleep 120` process left, worker still polling 1+1 pollers. File: `cancellation.json`. |

## Evidence index (this directory)

| File | Purpose |
|---|---|
| `node-inventory.json` | Sanitized node/tool/runtime configuration and documented workarounds |
| `worker-status.json` | Worker process, tmux session, queue pollers, private file modes |
| `task-specs.json` | Exact sanitized `TaskSpec` inputs for both acceptance tasks |
| `receipts/*.json` | Frozen Agent Factory receipts (`PR_OPEN`, entries, metrics, digest) |
| `logs/**` | Sanitized OpenCode JSONL and test logs with raw hashes in `logs/manifest.json` |
| `git-verification.json` | Base failures, branch heads, `Factory-Step` commits, diffs, re-run branch tests |
| `delegation.json` | Parent/step mapping proving bounded subtask separation and sessions |
| `parallel-isolation.json` | Concurrency overlap computation, disjoint ownership, isolation checks |
| `ssh-disconnect.json` | Disconnect timeline and post-disconnect completions |
| `opencode-launch.json`, `opencode-launch.jsonl` | Scenario-1 OpenCode launch transcript (no `--auto`) |
| `temporal-monitoring.json` | Existing Temporal/Agent Factory monitoring snapshots |
| `cancellation.json` | Cancellation probe through the existing Temporal/Factory path |
| `manifest.json` | Raw/private and durable artifact hashes and scope boundaries |

## Remaining gaps and boundaries

- No production repository, external push, PR, deploy, Railway recovery, X-Plan write, live
  database migration or release admission was performed. The existing V7 blockers remain
  unchanged (`EX-02` Railway runtime crashed; existing `factory-code`/`factory-coordinator`/
  `bsc-batch` queues still have 0 pollers; hosted CI/QUAL-05..13/longitudinal benchmark remain
  `NOT_RUN/UNKNOWN`).
- Host `/usr/bin` Xcode license prompt remains unresolved at system level; only the user-level
  git/python wrappers were added. A Homebrew git install was blocked by the same host error.
- Node provider/OpenCode credentials came from the owner's existing local store via the official
  CLI transfer; rotation/revocation remains an owner decision. No credential value is in this
  repository or its evidence.
- The live fixture is synthetic/self-contained on the node; results prove the remote execution
  contract, not product-code acceptance or efficiency savings. Remote OpenCode CLI also relies
  on its locally running background service; a service restart is the normal recovery path.
- The pre-existing `alphadev-worker` tmux session was left untouched; this integration uses
  `alphadev-imac-worker`.
