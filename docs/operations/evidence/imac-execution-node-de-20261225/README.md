# V7-A11 Distributed Execution Evidence (iMac node, DE-01–DE-08)

Date: 2026-12-25
Code source SHA: `3885218752300b204392df0502a4f6394c97bb9b`
Scope: **BLOCKED_AUTH / DISTRIBUTED_QUALIFICATION_NOT_GRANTED**

## Security boundary and remediation

This sprint began after an earlier probe under `docs/operations/evidence/imac-execution-node-20261225/`.
That probe copied owner OpenCode/Temporal credentials to the node and is **SUPERSEDED / NOT_ACCEPTED**
under the current rule: do not copy authentication tokens or private keys between machines. The copied
Temporal env/worker and all imported OpenCode credentials were removed from the node; the old remote
worker process and env file no longer exist, and `opencode auth list` returns no authenticated
integrations. Only a native device-auth Codex login (new ChatGPT credential issued to the node, mode
0600) remains, and it is usage-limited. No credential value is stored in this repository, logs or
tracked host inventory.

## DE task results

| Task | Status | Verified outcome |
|---|---|---|
| DE-01 Autonomous access | **PASS (scoped)** | Original OpenCode config backup hash-verified (`45363011746d106f…`); 7 persistent permission rules installed: deny raw `ssh/scp/sftp/rsync/mosh`, allow only validated `alphadev-imac` wrapper. OpenCode headless session without `--auto` ran allowed wrapper (`ses_d535228aaffed4aB1fUWCjgLJ5`, exit 0) and was denied direct `ssh` (`ses_d5352076dffeHd6AEBPMgBdyxS`, permission rejected). Global OpenCode/Codex/Claude instructions include the authorized node block and wrapper boundary. See `de01-permissions.json`, `opencode-de01-*`. |
| DE-02 Runtime/toolchain | **PARTIAL / BLOCKED_AUTH** | Tools verified: Codex 0.147.0, tmux 3.7b, OpenCode 2.6.7, Python 3.12.12, git 2.54.0, Node 25.5.0; 10 CPU / 16 GiB / ~97 GiB free; tmux heartbeat `alphadev-imac-heartbeat` active; direct executor ready. Codex logged in natively with ChatGPT (no copied token) but `gpt-5.6-sol` returns usage-limit error (retry later Dec 26); OpenCode has zero authenticated integrations and free model returns HTTP 429. Temporal worker readiness false (credentials removed). See `de02-node-inventory.json`. |
| DE-03 Factory execution node | **PARTIAL** | Added stdlib `execution_node.py` port/validation and `execution_node_ssh.py` adapter; CLI `scripts/alphadev_imac.py` (wrapper boundary). Live deterministic qualification at code SHA: `imac-direct-smoke-c-20261225c` PASSED (9 remote tests), `imac-direct-cancel-b-20261225c` CANCELED with process killed, duplicate rejected `DUPLICATE_RUN`, stale SHA rejected `STALE_SOURCE_SHA`; isolated worktrees + detached tmux. **Not** Temporal integration: remote Temporal pollers 0 and old Temporal evidence superseded. See `de03-adapter-evidence.json`, `de03-adapter-timings.json`. |
| DE-04 Git/context continuity | **PASS (sync/context)** | Current source SHA `3885218…` synced via verified Git bundle over SSH stdin; remote bare `main` fast-forwarded from `269eff6…`; `context verify` matched all 7 canonical files; existing `governance_context.resolve_context` produced binding `acb-fb996d60aa645432` / digest `881ea0307315c488…` with 53 sources at exact SHA. See `de04-git-context.json`. |
| DE-05 Bounded delegation | **CONTRACT PASS / LIVE BLOCKED_AUTH** | Extended `TaskSpec` with `source_sha`, `execution_node`, parent IDs, depth/max depth, result destination; validation rejects depth overflow, missing parent/agent/acceptance, local-node delegated target, cycles, duplicate/ownership conflicts; unit tests PASS. Live parent-child model delegation did not run because remote model auth is blocked. See `de05-delegation-contract.json`. |
| DE-06 Monitoring | **PARTIAL (UI PASS)** | Extended existing Console schema/collector/JS with execution nodes inside Overview and Agents (no new navigation). Local collector validation: 0 schema errors; MacBook Pro + iMac nodes; separate SSH/worker/capacity states; real recorded runs shown. Browser QA verified Overview/Agents contain execution nodes + Active/Recent runs, four nav screens preserved, 0 JS errors. No continuous live worker monitoring (worker not running). See `de06-console-validation.json`, `de06-browser-qa.json`; canonical view-model snapshot is `execution-nodes.json` in this evidence directory (the `de06-execution-nodes.json` sibling copy is not used). |
| DE-07 Performance | **NOT_RUN / INSUFFICIENT_EVIDENCE** | No compliant A/B accepted-task benchmark: remote model auth/quota blocks both arms from being comparable. Only control-plane timings measured (doctor median 0.664 s, status 0.658 s, Git sync 11.933 s, deterministic smoke 1.112 s, sleep 6.157 s for 6 s). No throughput/efficiency claim. See `de07-benchmark.json`. |
| DE-08 Independent qualification | **NOT_GRANTED** | `SSH_ACCESS_PASS=PASS`, `REMOTE_DETERMINISTIC_EXECUTION_PASS=PASS`, `REMOTE_EXECUTION_PASS=BLOCKED_AUTH`, `DISTRIBUTED_DELEGATION_PASS=BLOCKED_AUTH`, `FACTORY_INTEGRATION_PASS=PARTIAL`, `TEMPORAL_INTEGRATION_PASS=BLOCKED`, `MONITORING_PASS=PARTIAL`, `DISTRIBUTED_QUALIFICATION_PASS=NOT_GRANTED`. Scenario matrix 1–12 and exact identities in `de08-qualification.json`; formal report `docs/architecture/V7-A11-DISTRIBUTED-EXECUTION-QUALIFICATION.md`. |

## Remaining blockers / owner decisions

1. **Remote model authentication (blocking scenarios 1-ish, 2–4, live 6–7, DE-07):** either log in OpenCode natively on iMac, authorize a remote-only provider/API key, or wait for/authorize the native Codex ChatGPT quota. Do not copy tokens from the MacBook Pro.
2. **Temporal integration:** requires remote worker credentials issued/authorized for the node (distinct from local secret) or owner-authorized restore of a node-local Temporal worker; existing Railway runtime crash and 0 pollers on existing queues remain.
3. **Benchmark after auth:** run matched A/B accepted-task pairs over identical repo SHA/task/model/budget; no efficiency claims until then.
4. **Host tooling:** `/usr/bin/git` and `/usr/bin/python3` Xcode license prompt remains; user-level wrappers documented, system license acceptance requires owner/admin and was not performed.
5. The prior copied-credential evidence directory is retained only as historical provenance and marked superseded; it grants no current qualification.
