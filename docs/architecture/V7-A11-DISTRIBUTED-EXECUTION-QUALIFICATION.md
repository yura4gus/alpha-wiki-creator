# V7-A11 Distributed Execution Qualification Report (DE-01–DE-08)

Date: 2026-12-25
Repository source SHA: `3885218752300b204392df0502a4f6394c97bb9b`
Verdict: **BLOCKED_AUTH / DISTRIBUTED_QUALIFICATION_NOT_GRANTED**

## Scope and authority

This report covers the DE-01–DE-08 subtasks of V7-A11: authorized iMac execution-node access,
runtime qualification, Agent Factory execution-node port/adapter, Git/context continuity, bounded
delegation contracts, Console monitoring, distributed performance measurement and independent
qualification. Existing authorities are unchanged: Git for code/contracts, X-Plan for tasks,
Agent Factory/Temporal for orchestration, AlphaWiki for knowledge/provenance, independent
acceptance mandatory. No new orchestration server or second registry was introduced.

Evidence root: `docs/operations/evidence/imac-execution-node-de-20261225/`.
Earlier probe `docs/operations/evidence/imac-execution-node-20261225/` copied credentials from the
MacBook Pro to the node; it is retained as historical provenance only and marked
**SUPERSEDED / NOT_ACCEPTED** under the current rule (no copying authentication tokens or private
keys between machines). All copied credentials were removed from the node.

## Implementation files

- `factory/src/agent_factory/execution_node.py` — stdlib execution-node port/contracts, bounded
  delegation/ownership/source-SHA validation, `NodeSnapshot`, `TaskAssignment`, `SyncResult`.
- `factory/src/agent_factory/execution_node_ssh.py` — SSH/tmux adapter behind the port; fixed
  remote scripts over SSH stdin; isolated Git worktrees; dispatch/heartbeat/status/logs/cancel/
  collect/context-verify/Git bundle sync+export; duplicate/scope/stale checks.
- `scripts/alphadev_imac.py` — sole authorized CLI wrapper exposed to OpenCode permissions;
  subcommands status/doctor/heartbeat/git/task/context/monitoring; no arbitrary remote shell.
- `factory/src/agent_factory/models.py`, `client.py`, `activities.py` — bounded delegation fields
  on `TaskSpec`, batch validation and exact-source pin check.
- `scripts/alphadev_console.py`, `contracts/console-view-model.schema.json`, `console/app.js` —
  execution-node and active/recent run tables inside existing Overview and Agents screens.
- `architecture/module-boundaries.json`, `architecture/dependency-baseline.json` — new modules
  registered; 115 modules / 193 edges / 0 violations (baseline refreshed; zero debt).
- Global local configuration (not tracked): `~/.config/opencode/opencode.json` scoped permissions
  with verified original backup; `~/.config/opencode/AGENTS.md` (and mirrored Codex/Claude global
  instructions) contains the authorized distributed-execution block and wrapper boundary.

## DE-01–DE-08 qualification status

| Subtask | Status | Evidence summary |
|---|---|---|
| DE-01 | **PASS (scoped)** | Original config backup hash-verified; 7 rules: deny raw ssh/scp/sftp/rsync/mosh, allow only validated wrapper. OpenCode no-`--auto` session executed allowed wrapper and was denied direct ssh (`opencode-de01-*`). |
| DE-02 | **PARTIAL / BLOCKED_AUTH** | Toolchain/resource inventory and heartbeat verified; native Codex ChatGPT login succeeded, but model quota exhausted; OpenCode unauthenticated, free HTTP 429; Temporal worker not running (credentials removed). |
| DE-03 | **PARTIAL** | Port/adapter + tests + deterministic live smoke/cancel/duplicate/stale PASS; Temporal integration NOT qualified (0 pollers; old copied-key run superseded). |
| DE-04 | **PASS (sync/context)** | Verified bundle sync `269eff6→3885218`, 7/7 context hashes MATCH remote, governance context binding `acb-fb996d60aa645432` digest `881ea0307315c488…`, 53 sources. |
| DE-05 | **CONTRACT PASS / LIVE BLOCKED_AUTH** | TaskSpec delegation contract + rejection tests PASS; live parent-child model run not possible without remote model auth. |
| DE-06 | **PARTIAL (UI PASS)** | Console schema/collector/UI execution nodes in Overview+Agents; 0 schema errors; browser QA PASS with 4-screen nav preserved; manual snapshot, no continuous worker monitoring. |
| DE-07 | **NOT_RUN / INSUFFICIENT_EVIDENCE** | No conforming A/B accepted-task benchmark; control-plane timings only; no efficiency/throughput claim. |
| DE-08 | **NOT_GRANTED** | Mandatory scenarios blocked; statuses recorded honestly in `de08-qualification.json`. |

## Scenario acceptance (DE-08)

1. OpenCode launches remote agent without manual SSH confirmation — **PARTIAL**: scoped wrapper
   command launch PASS; remote model agent blocked by auth/quota.
2. Remote agent completes real engineering task — **BLOCKED_AUTH**.
3. Remote agent delegates bounded subtask — **BLOCKED_AUTH** (contract tests PASS).
4. Multiple agents concurrently in isolated worktrees — **NOT_RUN** (single deterministic tasks
   passed in isolated worktrees; no compliant concurrent model run).
5. SSH disconnect survival — **PASS** (detached tmux runs survive separate one-shot SSH calls).
6. Logs/exit status/commits/evidence retrieval — **PARTIAL** (logs/status/state/evidence PASS;
   no model-authored commit collected in a compliant run).
7. Node/agent/task statuses in existing monitoring — **PARTIAL** (Console shows both nodes and
   real recorded runs; live worker readiness false; snapshot manual).
8. Duplicate launch rejected/reconciled — **PASS** (`DUPLICATE_RUN`).
9. Cancellation reaches remote process — **PASS** (`CANCELED`, `process_killed=true`).
10. Stale source SHA rejected — **PASS** (`STALE_SOURCE_SHA`).
11. Unauthorized scope rejected — **PASS** (direct ssh denied; wrapper no arbitrary shell; scope
    validation tests).
12. Resource limits and delegation depth enforced — **PASS_CONTRACT** (contract/tests; live
    saturation benchmark NOT_RUN).

## Exact identities

- Code / remote synced SHA: `3885218752300b204392df0502a4f6394c97bb9b`
- OpenCode allowed session: `ses_d535228aaffed4aB1fUWCjgLJ5`; denied direct-ssh session:
  `ses_d5352076dffeHd6AEBPMgBdyxS`
- Deterministic remote smoke: `imac-direct-smoke-c-20261225c` (PASSED, 9 tests)
- Monitoring run: `imac-direct-monitor-a-20261225c` (RUNNING in snapshot, then CANCELED)
- Cancellation run: `imac-direct-cancel-b-20261225c` (CANCELED, `process_killed=true`)
- Context binding: `acb-fb996d60aa645432` / digest `881ea0307315c488…`
- Temporal remote queue `imac-code`: 0 workflow / 0 activity pollers after remediation

## Blockers and required owner action

- **Remote model auth/quota** (`BLOCKED_AUTH`): authenticate OpenCode natively on iMac or provide
  a remote-only authorized provider credential, or authorize/wait for native Codex ChatGPT quota.
  Do not copy tokens/private keys from the MacBook Pro.
- **Node-local Temporal auth** (`BLOCKED`): issue/authorize a distinct node credential or approve
  a node-local worker arrangement; existing Railway runtime crash and stale env remain.
- **DE-07 benchmark**: execute after remote model auth with matched A/B tasks over identical
  source SHA/task/model/budget; until then `NOT_RUN / INSUFFICIENT_EVIDENCE`.
- **Host Xcode license**: `/usr/bin/git` and `/usr/bin/python3` fail license prompt; user-level
  wrappers used; no system/admin change performed.
- Overall V7 remains `NOT_QUALIFIED / INSUFFICIENT_EVIDENCE`; `CONTROLLED_OPERATIONAL_READY`
  false; release admission NOT GRANTED.
