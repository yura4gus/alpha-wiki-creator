# Control Center CC-01 Discovery & CLI MVP Report

Date: 2026-12-23. Scope: CC-LEAD discovery + local CLI MVP in isolated worktree branch `codex/control-center-mvp-20261223` (based on local `main` `9764d0d`). This report records verified local source availability and reuse decisions; it does not add services, a database, remote API calls, credentials or mock data. Live qualification of remote sources remains a later phase (CC-15/CC-16 in [`CONTROL_CENTER.md`](CONTROL_CENTER.md)).

## 1. Existing UI / API reuse map

| Existing component | Location / contract | Reuse assessment |
|---|---|---|
| Agent Factory Harness Console / API | External package `temporal-agent-harness[ui]==0.11.0` started by `factory/src/agent_factory/launcher.py` (`--harness`, localhost:8000). Documented routes: `GET /api/agents`, `POST /api/sessions`, `POST /api/chat`; coordinator handlers `submit_task`, `get_status`, `approve_task`, `cancel_task`. Wire models in `factory/src/agent_factory/harness/models.py`; registry `factory/harness/agents.toml`; schema `factory/harness/FactoryCoordinatorAgent.schema.json`. | Not reused as a backend in the MVP: no built-in console auth and live runtime is blocked by EX-02 (`factory/README.md`, `factory/HARNESS.md`, `STARTUP.md`). No HTTP call made. Keep as a future read-only adapter behind its private API only after runtime recovery. |
| Agent Factory durable receipts | `factory/src/agent_factory/receipts.py`: schema `agent-factory.receipt/1`, path `$FACTORY_STATE_DIR/receipts/<workflow_id>.json`, entries/metrics/terminal status/digest. `factory/src/agent_factory/xplan.py` has read-only `status_view` over receipts and snapshot schema `agent-factory.xplan-snapshot/1`; `factory/src/agent_factory/telemetry.py` parses OpenCode `--format json` token/cost events without a provider client; `factory/src/agent_factory/launcher.py` exposes `status`/`receipt`; `factory/src/agent_factory/acceptance.py` is read-only acceptance projection. | Reuse as schema/contract reference only. The dashboard stays stdlib-only and reads local receipt JSON directly, avoiding imports of the factory package/extra dependencies. Do not claim a factory task receipt exists unless a real receipt file is present. |
| Alpha-Wiki operational sources | `docs/operations/STARTUP.md`, `RUNTIME_REGISTRY.md`, `ACTIVE_PROJECTS.md`, `ENGINEERING_BACKLOG.md`, `READINESS_GATES.md`, `CODE_INTELLIGENCE.md`, `EVIDENCE_INDEX.json`, `BENCHMARK_PROTOCOL.md`, `docs/roadmap-execution.md` §33–34. Helpers: `tools/status.py` (wiki health only), `tools/xplan_dry_run.py` (read-only transition planner), `scripts/harness2_alpha_wiki.py` and `scripts/openflowkit_pilot.py` (offline replay/pilot, not dashboards). | Parsed directly as the authoritative local sources. No existing control-center UI/code was found in the repository; `CONTROL_CENTER.md` was plan-only before this MVP. |
| OpenCode local state | `~/.local/share/opencode/opencode.db` (SQLite, WAL). Verified read-only schema includes `session_v2` (`id`, `parent_id`, `title`, `directory`, `agent`, `model`, `cost`, `tokens_*`, `time_created`, `time_updated`, `time_archived`), `job` (`id`, `session_id`, `child_session_id`, `kind`, `title`, `status`, `time_created`, `time_updated`), legacy `session`, and large `session_message` (449k rows). `~/.local/share/opencode/log/opencode.log` and `snapshot/` also exist. | Reused via a read-only SQLite URI (`mode=ro`, `PRAGMA query_only=ON`). MVP reads `session_v2`/legacy `session` and `job status='running'` only; it does not scan `session_message` or logs, and does not print shell-job titles/commands. Live OpenCode API/server state is `UNKNOWN` (not queried). |
| Git / worktrees | Local repositories listed in [`EVIDENCE_INDEX.json`](EVIDENCE_INDEX.json) and [`ACTIVE_PROJECTS.md`](ACTIVE_PROJECTS.md); read-only `git` commands with `GIT_OPTIONAL_LOCKS=0` and `--no-optional-locks`. | Reused for commits, branches, dirty/untracked counts, diff LOC and worktree inventory. No fetch, checkout, reset or writes. Workspace `$W/work` worktrees are bounded to 12 entries; the large shared X2B worktree inventory is not expanded. |

## 2. Verified local data sources

`$TMP` is `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode`; `$W` is `$TMP/post-v46-acceptance-20261223`. Values below were observed read-only during discovery; live state must be re-read at every run.

| Source | Exact path / schema | Observed status |
|---|---|---|
| Evidence index | `docs/operations/EVIDENCE_INDEX.json`; schema `alpha-wiki.operations.evidence-index/v1`; `temp_root`, `repositories[]`, `entries[]` (21 entries at read; fields `id`, `kind`, `project`, `status`, `evidence_path`, `key_files`, optional `mr`, `pipeline`, SHAs). | Readable (`OK`). |
| Backlog | `docs/operations/ENGINEERING_BACKLOG.md`; Markdown tables for AW, CG, product programs, BENCH, CC. Parsed 49 tasks and 4 product programs; statuses include `BLOCKED`, `NOT_RUN`, `PARTIAL`, `IN_PROGRESS`, `LOCAL_PASS`, `OPEN`, `NOT_DECIDED`. | Readable (`OK`). |
| Readiness gates | `docs/operations/READINESS_GATES.md`; 11 criteria rows, 15 gates `G01`–`G15`, 6 open exception rows (`EX-01`, `EX-02`, `EX-04`). | Readable (`OK`). |
| X-Plan board snapshot | `$W/xplan/board-after-engineering-context-sync.json`; JSON list of 64 `X2B-*` tasks with `identifier`, `title`, `column:{name,stateType}`, `archived`, `updatedAt`, assignee/parent fields. Counts: Done 37, In Progress 12, Todo 9, Backlog 6; latest task `updatedAt` `2026-12-23T16:38:56.320Z`. | Verified local snapshot (`OK`). Live ITSPlan API remains `BLOCKED_AUTH` / HTTP 401 per `READINESS_GATES.md`; not queried. |
| Workspace receipts | `$W/receipts/**/*.json` (32 JSON receipt files contain blocker fields at discovery); observed schemas include `x2b.post-v46.*`, per-track receipts, with `status`, `track`, `generated_at_utc`/`recorded_at_utc`, `blockers`, `remaining_blockers`, `blockers_summary`, `next_actions`. `$W/receipts/RESULTS_REPORT_20261223.md` exists. | Readable; bounded scan extracts 231 unique receipt blockers (default project X2B, overridable by receipt/item `project`). |
| Exception receipts | 6 JSON files: `$W/../a4-4prime-real-task-20261223/evidence/exception-receipt-ex02.json`; `$TMP/spannercg-v2-evidence-20261223/A1/exception-receipt-EX02-live-omni-recovery.json`; `$TMP/spannercg-v3-evidence-20261223/A8/exception-receipt-{EX01,EX02-4prime,EX02-agent-factory,EX04-x2b69-mr449}.json`. Schemas `alpha-wiki.exception-receipt/1` and `x2b.exception-receipt/v1`; fields vary between `exception_class`/`class_id`, `component`, `task_id`/`task_run_id`, `disposition`, `failed_gate`, `root_cause` (not emitted by CLI), `owner_action`, `evidence_reference`/`observed_evidence`. | Readable. Output emits only sanitized summary fields (no root cause/PII). |
| CI/deploy snapshots | `$W/pipeline.json` (`id 3237228430`, `success`, ref `backend-v1.0.19`, sha `011aa204…`, finished `2026-12-23T05:27:41.937Z`); `$W/deploy_job.json` (`id 19244795041`, `deploy:backend`, `success`, finished `2026-12-23T05:27:40.366Z`); `$W/hold.json` (`X2B_CI_DELIVERY_HOLD=1`); `$W/a4-4prime-real-task-20261223/evidence/ci-pipeline.json` (`id 3238884646`, success, sha `a6d4bbf…`, finished `2026-12-23T13:18:19.226Z`); `evidence-manifest.json` decision `4PRIME_REAL_TASK_READY_FOR_REVIEW`. | Evidence snapshots only. Live GitLab/GitHub/Railway CI/deploy state is `UNKNOWN` (no API calls). |
| Benchmark | `docs/operations/BENCHMARK_PROTOCOL.md`: `Runs: NOT RUN`; backlog: BENCH-00 `IN PROGRESS`, BENCH-01..03/05..07 `NOT_RUN`, BENCH-04 `BLOCKED` (EX-02). No protocol benchmark receipts under `$W`. Old files `$TMP/spannercg-bench-20261222/summary-arm-{a,b}.json`, `$TMP/bench-arm-*.log`, `$TMP/bench-B1.jsonl` exist from 2026-12-22 but are not registered as BENCH-00..07 receipts in `EVIDENCE_INDEX.json` and are not counted. | `NOT_RUN`; receipt files would override if later placed under the evidence root (`benchmark/`, `benchmarks/` or `receipts/*benchmark*.json`). |
| Git repositories/worktrees | `alpha-wiki-creator` `/Users/yuragus/Documents/GitLab/alpha-wiki-creator` (initial local main `9764d0d`; later read-only observation showed concurrent main advancement to `973046b`); linked worktrees `openflowkit-scip-20261223/worktree` (`0a96847`, dirty), `spannercg-v3-a5-awc-20261223/worktree` (`0a96847`, dirty), this branch `control-center-mvp-20261223` (`9764d0d` base); X2B shared checkout `/Users/yuragus/Documents/GitLab/4prime` (`main ce25f36`, dirty, mixed remotes); 8 `$W/work` worktrees; 4Prime evidence clones `$W` sibling `a4-4prime-real-task-20261223/{app (fix/cards-flow-node-overflow-20261223 a6d4bbf),design-system (5be006b),site (6fa923c)}`; AI-Infra local repo `/Users/yuragus/Documents/GitLab/ai-infra-market` (`main ffc9f00`, clean, no remote). | Verified locally by read-only git. Project registry for AI-Infra remains unverified in `ACTIVE_PROJECTS.md`; the local repo is shown as discovered with `UNKNOWN` task source. |
| OpenCode local DB | `~/.local/share/opencode/opencode.db`; at discovery 2,276+ `session_v2` rows (growing live), 11 running `subagent` jobs and 2 running `shell` jobs; `session` legacy 36 rows. | Readable via `mode=ro`. `RUNNING` derives from local running jobs; other sessions `IDLE`/`ARCHIVED`. Live API `UNKNOWN`. Cost shown as stored sum; `0.0` may mean provider cost was not recorded. |

## 3. Live / UNKNOWN / blocked matrix

| Area | MVP status |
|---|---|
| Git local activity, branches, worktrees, diff LOC | Live local read-only. |
| OpenCode sessions / running jobs | Local read-only SQLite snapshot; live OpenCode API `UNKNOWN`. |
| X-Plan tasks | Verified local board snapshot; live ITSPlan API blocked auth, not queried (`UNKNOWN` for live writes/readback). |
| Backlog / gates / evidence index / receipts | Readable local docs/evidence; latest live status is the snapshot timestamp only. |
| Release blockers | Aggregated locally from gates exceptions, exception receipts, `EVIDENCE_INDEX.json`, and bounded `$W/receipts` blocker fields; deduped. 6 gate exceptions map to 6 normalized blockers plus 4 evidence-index gaps and 231 receipt blockers at discovery (`241` total; project matching includes `ALL` blockers). |
| CI/CD pipelines / deployments | Local evidence snapshots only; live APIs `UNKNOWN`; no claim of live verification. |
| Agent Factory / Harness / Temporal | Live APIs/queues `UNKNOWN`; known runtime blocker EX-02 recorded from docs/evidence only. |
| Benchmark | `NOT_RUN` (no protocol receipts); shows receipt results when such files exist. |
| Costs/tokens | Local OpenCode DB stored values only; provider cost may be unreported (`0.0*` note). No fabricated metrics. |

## 4. CLI MVP contract

Command:

```bash
python3 scripts/operator_dashboard.py [--project all|X2B|4Prime|Alpha-Wiki|AI-Infra] \
  [--json] [--evidence-root PATH] [--watch SECONDS]
```

Optional `--repo-root PATH` is also accepted for pointing at another checkout or isolated tests. Default evidence root is `$W` (`post-v46-acceptance-20261223`) resolved from `EVIDENCE_INDEX.json.temp_root`; passing `--evidence-root` overrides the workspace and limits receipt scanning to that explicit root (plus repo docs from `--repo-root`). `--watch N` is plain terminal polling; no cache or files are written.

- **Read-only / offline**: no HTTP requests, no writes to repos/docs/evidence/DB; Git uses `GIT_OPTIONAL_LOCKS=0` and `--no-optional-locks`; SQLite uses `mode=ro` + `query_only`.
- **Sources section**: every source row has `id`, `kind`, `path`, `status` (`OK`, `MISSING`, `ERROR`, `PARTIAL`, `UNAVAILABLE`, `UNKNOWN`) and `detail`. Missing/broken sources never fail the command; dependent values are `UNKNOWN`.
- **JSON schema** (`alpha-wiki.operator-dashboard/1`): sorted deterministic output with top-level keys `schema`, `project_filter`, `projects` (overview cards), `agents`, `tasks`, `code`, `ci_cd`, `blockers`, `timeline`, `benchmark`, `sources`. No volatile wall-clock timestamp is generated; identical inputs produce identical JSON.
- **Project filter**: filters cards, repositories, sessions/jobs, project task rows/programs and timelines; `ALL`-project blockers (e.g. Railway/Temporal global exceptions) remain visible in every project view; multi-project blockers match each listed project.
- **Blockers**: fields include `blocker_id`, `title`, `project`, `projects`, `owner`, `exception_class`, `exception_name`, `exception_ids`, `disposition`, `component`, `failed_gate`, `dependency`, `age` (`UNKNOWN`; no fabricated age), `recorded_at`, `evidence_refs`, `next_action`, `sources`, `issues`, `mrs`. Dedupe uses theme/exception ID/issue/MR/normalized title, not evidence filenames; multi-theme umbrella index entries are skipped to avoid merging distinct blockers. The human view shows the first 15 and directs to `--json` for the rest.
- **Bounded evidence scanning**: default scans `$W/receipts` (all JSON, max 300 files, 4 levels, 1.5 MiB/file) and `exception-receipt*.json` under evidence roots referenced by `EVIDENCE_INDEX.json` (max 80 files per root); explicit `--evidence-root` scans its `receipts/` and direct receipt/exception files. Unreadable/malformed files increment errors and never abort the run.
- **Human output**: concise tables for Sources, Overview, Active Agents/Sessions, Tasks/Milestones/Roadmap/Gates G01–G15, Code Activity & CI/CD, Release Blockers, Activity/Evidence Timeline and Benchmark.

Delivered modules vs CC backlog: CC-01 report (this file), CC-02 normalized JSON contract, CC-03 OpenCode local read-only collector, CC-04 git local collector (GitLab/GitHub APIs remain `UNKNOWN`), CC-05 X-Plan snapshot/backlog collector, CC-06 explicit `UNKNOWN` for live Factory/Temporal, CC-07 local deployment evidence/`UNKNOWN` only, CC-08 blocker aggregator, CC-09 CLI/JSON, CC-10 overview cards, CC-11 agent/task drill-down in CLI/JSON, CC-12 code/CI/release view, CC-13 roadmap/gates/milestones, CC-14 benchmark `NOT_RUN`/receipt view. CC-15 live qualification and CC-16 operator controls remain deferred; canonical backlog/plan docs were not edited in this isolated branch.

## 5. Tests and verification

`tests/unit/test_operator_dashboard.py` uses only stdlib `unittest` (pytest-compatible) with temporary fixtures: deterministic JSON, project filters, missing sources → `UNKNOWN`, blocker aggregation/dedupe across docs/index/receipts, git diff stats, OpenCode shell-command omission, benchmark `NOT_RUN` vs receipt, CLI deterministic `--json` and absent evidence root.

```bash
python3 -m unittest tests.unit.test_operator_dashboard -v   # 8 tests PASS
```

No full suite was run (out of scope for this bounded task). The system Python 3.15.2 has no `pytest` installed; the test file can also be collected by the repository's pytest environment.

## 6. Gaps / residual UNKNOWN

- Live ITSPlan, GitLab/GitHub, Railway, Temporal and Agent Factory APIs were not called; they remain `UNKNOWN` until authorized read-only adapters/credentials exist (CC-15).
- OpenCode live API/session server state is not queried; local DB is a point-in-time read-only snapshot and may change during a run. Shell-job titles/commands are intentionally omitted.
- Receipt blocker strings often lack structured owner/dependency/next-action fields; the dashboard marks missing values `UNKNOWN` rather than inferring them. Some receipt blockers are track-level notes, not gate-blocking exceptions; `sources` distinguishes `readiness_gates`, `exception_receipt`, `evidence_index`, `receipt`.
- CI/CD/deployment entries are local evidence snapshots; live pipeline/deployment status and live release hold remain `UNKNOWN`.
- Cost is the stored `session.cost` sum from the local OpenCode DB; `0.0` may mean unreported provider cost. Benchmark protocol runs are `NOT_RUN`; BENCH-00 freeze is in progress.
- Main checkout advanced concurrently to `973046b` after this branch was created from `9764d0d`; the isolated branch was not rebased, and no canonical operational docs/backlog rows were updated.
- Browser UI/SSE/event ledger and operator controls are later-phase items; no cache/snapshot file is persisted by the MVP (no local snapshot cache CC-02 beyond the deterministic in-memory JSON output).
