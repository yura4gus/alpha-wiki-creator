# V6-A04 — Existing Runtime Recovery State & Owner Action Plan

- **Task:** V6-A04 Existing Runtime Recovery (AlphaDev V6)
- **Branch / worktree:** `codex/v6-a04-runtime-20261224` at `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v6-a04-runtime-20261224`
- **Base HEAD:** `5e779c62327ca91f290ea2e43f6b77c1a6c14ee4` (`docs: record final independent governance qualification verdict and evidence`)
- **Probe window (UTC):** `2026-12-24T11:30:11Z` → `2026-12-24T11:31:28Z` (live values are point-in-time; credential metadata re-read at `2026-12-24T11:33Z`)
- **Mode:** Read-only. No Railway/Temporal mutations, no redeploy/restart, no credential rotation, no billing change, no project/service/volume creation, no production/Stage/DB writes, no secrets printed.
- **Evidence:** `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v6-a04-runtime-evidence-20261224/runtime-status-receipt.json` (schema `alphadev.v6-a04-runtime-status-receipt/v1`, receipt SHA-256 `fd79aaca78aae6edd1bfc2f8bf6c32aea05b7575e20811a7feb42b1492893760`, file SHA-256 `4c2911f97018f459f6e8668b94d54e0026d3ea0630df1067d972bbf9f6a90082`, plus `runtime-status-receipt.sha256`). Evidence is sanitized and untracked; private operator identifiers stay in the private operator record/evidence, not this report.
- **Terminal status:** **`BLOCKED_OWNER_ACTION_REQUIRED`** — live read-only evidence captured; minimal technical repair identified as an owner-authorized same-image redeploy; not executed.

## 1. Verdict

| Field | Result |
|---|---|
| Runtime state | **`BLOCKED_EX02`** — no Temporal pollers on any queue; runtime container `CRASHED`; harness `/api/agents` refuses connections |
| Verification status | **`BLOCKED_WITH_LIVE_READ_ONLY_EVIDENCE`** — probes executed; recovery/redeploy NOT_RUN |
| Primary blocker class | **`DEPLOYMENT_ENV_STALE_CREDENTIAL`** (EX-02 external dependency / credential propagation): deployed container env still carries an expired Temporal JWT despite the service variable store containing the active rotated key |
| Secondary finding | **`DEPLOYMENT_IMAGE_SOURCE_METADATA_MISMATCH`**: container env `FACTORY_SOURCE_SHA=a560442…`; service variable `FACTORY_SOURCE_SHA=4a7d018…`; images were not rebuilt after the later variable update |
| Billing blocker observed | **false** — workspace API reports `plan=PRO`, `isTrialing=false`, `trialDaysRemaining=0`, `hasExhaustedFreePlan=false`; active billing period `2026-12-07`–`2027-01-07`; current usage `$154.500849…`; no billing error on read-only checks |
| Network blocker observed | **false** — Temporal Cloud returns application-level `Unauthenticated: Jwt is expired`; Railway control-plane/SSH works; harness port refusal is caused by process exit, not firewall |
| Service-config blocker observed | **false** — existing project/env, two services, start commands, queues, `/data` volume mount and `PORT=8000` are present and consistent with `factory/RAILWAY.md` |
| Image missing / pull failure observed | **false** — both deployment image digests exist in Railway deployment metadata and images started |
| Mutations performed | **none** |
| Minimal technical repair | Owner-authorized **same-image redeploy** of both existing services (no rebuild, no new service) to refresh deployment-scoped env from the already-updated variables |
| Code rebuild needed for runtime recovery | **false** (for poller/API recovery); **recommended** before provenance-sensitive acceptance because service `FACTORY_SOURCE_SHA` (`4a7d018`) does not match the deployed image tree (`a560442`) |
| Owner action required | **true** — any redeploy/restart/variable write is a Railway control-plane mutation; also Harness² live auth and live Omni recovery require owner action |

## 2. Live read-only reconciliation

### 2.1 Local repository and tooling

| Item | Observed value (command exit code) |
|---|---|
| Worktree HEAD / branch | `5e779c62327ca91f290ea2e43f6b77c1a6c14ee4` on `codex/v6-a04-runtime-20261224` (clean at probe start; `git rev-parse HEAD` rc 0) |
| Shared checkout (`/Users/yuragus/Documents/GitLab/alpha-wiki-creator`) | HEAD `5e779c6…`; `main...origin/main [ahead 56]`; clean (`git status -sb`) |
| Tool versions | `temporal 1.10.1 (Server 1.32.2, UI 2.56.4)`, `railway 5.90.2`, `opencode v2.3.0`, `codex-cli 0.164.0`, `Python 3.15.2`, `uv 0.11.32`, `Node v25.6.1`, `glab 1.92.1`, `gh 2.100.0`, `Docker 29.9.2`, `sqlite3 3.51.0`, `git 2.50.1` |
| Shared X2B checkout read-only | `/Users/yuragus/Documents/GitLab/4prime` remains dirty at `ce25f36d…` as before; no files modified by probes |

### 2.2 Temporal Cloud queues

Environment loaded from `~/.config/temporal-mcp/.env` (0600; key never printed). Local key metadata: JWT present, `exp_utc=2027-03-23T09:47:31Z`, `expired=false`. Command template (exact commands and timestamps per queue in receipt):

```bash
temporal task-queue describe --address alpha-dev.n3kw9.tmprl.cloud:7233 \
  --namespace alpha-dev.n3kw9 --tls --api-key "$TEMPORAL_API_KEY" \
  --task-queue <queue> --task-queue-type <workflow|activity>
```

| Queue | Workflow rc / pollers / backlog | Activity rc / pollers / backlog | Result |
|---|---|---|---|
| `factory-code` | 0 / 0 / 0 | 0 / 0 / 0 | **0 pollers** |
| `factory-coordinator` | 0 / 0 / 0 | 0 / 0 / 0 | **0 pollers** |
| `session-manager` | 0 / 0 / 0 | 0 / 0 / 0 | **0 pollers** |
| `bsc-batch` | 0 / 0 / 0 | 0 / 0 / 0 | **0 pollers** (external worker/deferred by design; no Railway poller) |

Temporal Cloud authentication and network path succeed from the local host; all required runtime queues lack pollers.

### 2.3 Railway control plane and deployments

Private operator record `~/.config/alpha-wiki-factory/railway-agent-factory-control-20261124.md` was read only to target the existing project/environment/services; UUIDs are excluded from this tracked report.

| Field | Observed value |
|---|---|
| Project / environment | `agent-factory-control` / `pilot` (production environment exists; not accessed) |
| Services | `agent-factory-runtime` (queue `factory-code`, `factory-coordinator`; volume `/data`; no public domain), `agent-factory-harness` (queue `session-manager`; `/api/agents` on port `8000`; no public domain) |
| `agent-factory-runtime` latest deployment | Status **`CRASHED`**, `deploymentStopped=true`, `createdAt=2026-11-24T22:51:06.476Z`, instance status `CRASHED`, image digest `sha256:40b58f7202d718268a1e29d1bed42b236a5106b229e1d4282860396ff162dd29`; service replicas `running=0, crashed=1`; volume `agent-factory-runtime-volume` mounted `/data`, `READY`, size `1108.508672 MB` of `50000 MB` |
| `agent-factory-harness` latest deployment | CLI status **`SUCCESS`** with `deploymentStopped=false`, `createdAt=2026-11-24T22:51:09.498Z`, present instance status `RUNNING`, image digest `sha256:4ef9b207e163538f96af23b8896bec406697744f518a3f92669d2597d20df7af`; service replicas `running=1, crashed=0` — but container PID 1 restarts continuously because Temporal auth fails |
| Deployment history check | Latest deployments are dated `2026-11-24T22:51Z`; no deployment created after the `2026-12-23` key rotation was found (list verified; history digest for runtime also used by `2026-11-24T22:29:53Z` deployment) |
| Service variables (store) | `TEMPORAL_ADDRESS=alpha-dev.n3kw9.tmprl.cloud:7233`, `TEMPORAL_NAMESPACE=alpha-dev.n3kw9`, `TEMPORAL_TLS=true` on both; `TEMPORAL_API_KEY` present on both, length 404, **equals local rotated key**, decoded `exp_utc=2027-03-23T09:47:31Z`, **expired=false**; `FACTORY_SOURCE_SHA=4a7d018afaf277fa49c3744c16581ccce186ff52` on both; runtime `FACTORY_TASK_QUEUE=factory-code`, `FACTORY_HARNESS_TASK_QUEUE=factory-coordinator`, `FACTORY_STATE_DIR=/data/state`; harness `PORT=8000`, `FACTORY_STATE_DIR=/tmp/harness-state`; `OPENCODE_AUTH_EXPORT_B64` present on runtime (secret not printed) |
| Container env snapshot (read-only metadata probe via Railway SSH on harness) | `TEMPORAL_API_KEY` JWT `exp_utc=2026-12-15T20:35:25Z`, **`expired=true`**; `FACTORY_SOURCE_SHA=a560442b921225fb3df74475ce3d324e5fcf019a`; `PORT=8000`; `FACTORY_HARNESS_TASK_QUEUE=factory-coordinator`; no secret printed |
| Runtime container | SSH rc 1: `Your service's container is not running (status: exited). Deploy or restart your service, then try again.` |
| Harness container | SSH reachable; PID 1 `temporal-agent-harness dev /app/factory/harness/agents.toml --host 0.0.0.0 --port 8000`, elapsed `00:01` (restarting) |
| Container logs | Runtime: `Status { code: Unauthenticated, message: "Jwt is expired", ... error="invalid_token" }` at `2026-12-24T04:18:51 GMT`; `factory runtime: a worker exited (status 1); stopping the container`. Harness: repeated `error: cannot reach a Temporal server at alpha-dev.n3kw9.tmprl.cloud:7233` / `Unauthenticated, message: "Jwt is expired"` at `2026-12-24T11:30:32Z`–`11:30:35Z` |
| Harness API `/api/agents` | Local `curl http://127.0.0.1:8000/api/agents` rc 7 / HTTP `000` (connection refused); from harness container `127.0.0.1:8000` rc 7 / HTTP `000`; runtime→private DNS `http://agent-factory-harness.railway.internal:8000/api/agents` rc 1 (container exited). No HTTP 200. Only local/private endpoints probed; no external scan. |
| Billing / plan (read-only API) | `plan=PRO`, `subscriptionModel=TEAM`, `isTrialing=false`, `trialDaysRemaining=0`, `hasExhaustedFreePlan=false`, `creditBalance=0`; usage command rc 0 (`currentUsageDollars=154.500849…`, billing period ends `2027-01-07T18:36:48+00:00`) |

The historical `Your trial has expired. Please select a plan to continue using Railway.` message in prior ops notes was **not** reproduced by current read-only probes; billing mutation behavior was not tested because no mutation was executed. Current evidence does not indicate a billing/trial block, but owner-authorized redeploy must still handle that message as a stop condition if it appears.

### 2.4 Harness² and local Docker/Omni metadata

| Probe | Command result |
|---|---|
| Harness² auth | `cd /Users/yuragus/Documents/GitLab/4prime && ./tools/harness2/bin/x2b auth status --json` → rc 2, `status=BLOCKED`, `error.code=SSH_TRANSPORT_UNAVAILABLE` (`no live approved SSH control master`); checks: `auth.timeweb.server=PASS`, `auth.ssh.transport=BLOCKED`, `auth.docker=PASS`, `auth.vault.ca=PASS`, `auth.vault.identity=BLOCKED` (`AUTH_REQUIRED`, no scoped Vault AppRole/token) |
| Harness² doctor | `./tools/harness2/bin/x2b doctor --json` → rc 0, `status=PASS`; checks include `doctor.ssh=WARN`; local toolchain ready, Stage access still requires SSH/CA/identity path |
| Harness² profile | `x2b` has no `profile` subcommand; read-only profile `tools/harness2/4prime-x2b.profile.json` (`4prime-x2b`, v1.0.0, schema `x2b.harness2.profile/v1`, engine `harness2 0.1.0` pin `6868817…`); offline check `~/.local/share/uv/tools/harness2/bin/python check.py` (cwd `tools/harness2`, `PYTHONDONTWRITEBYTECODE=1`) → rc 0, **`status: ok (39/39)`** |
| Live Harness² acceptance | **NOT_RUN** — auth BLOCKED; needs owner SSH control master/Vault identity, then independent verification on exact candidate SHA |
| Docker daemon | `docker ps` rc 0: `x2b-pg-v8` Up 19h, `d4-bff-pg` healthy, `d4-bff-redis` healthy; `docker info` rc 0 `29.9.2 Docker Desktop` |
| Omni metadata | `docker ps -a` rc 0: Omni containers exited — `a1-omni-20261223`/publish/edge Exited (255), 19h; `spannercg-omni-x2b`/publish/edge Exited (137/143), 22h. Image `us-docker.pkg.dev/spanner-omni/images/spanner-omni:2026.r4-lts.1` digest `sha256:22ece4b77a8de04b47d9506b9c09e675d909a184e1cf98a20cc41bf2259aef48` (created `2026-10-22T06:42:02Z`). Volumes `spannercg-omni-x2b` (created `2026-12-22T18:15:04Z`) and `a1-omni-20261223-data` (created `2026-12-23T13:30:03Z`) local driver, metadata readable. No live Omni recovery performed; Docker/Omni metadata read-only only. |

## 3. Precise blocker diagnosis

**Root cause: stale deployment-scoped environment snapshot with an expired Temporal API key; the service variable store has the rotated active key but no deployment was created/refreshed after the rotation.**

Evidence chain:
1. Local rotated key works against Temporal Cloud (`rc=0`, queues describe succeeds) and its JWT `exp=2027-03-23T09:47:31Z` (`expired=false`).
2. Railway service variable store on both services contains the **same** key (`equals_local_rotated_key=true`, `exp=2027-03-23T09:47:31Z`, `expired=false`).
3. Both active deployments were created `2026-11-24T22:51Z`, before the key rotation (`~/.config/temporal-mcp/.env` mtime `2026-12-23 12:47:49 MSK`).
4. A read-only metadata check inside the reachable harness container shows its process env still holds a **different** key with `exp=2026-12-15T20:35:25Z` (`expired=true`); logs show Temporal rejecting it with `Unauthenticated: Jwt is expired` and runtime exiting status 1.
5. Therefore billing, network, missing image and service topology are **not** the current blocker. Updating Railway variables with `--skip-deploys` (documented in `factory/RAILWAY.md`) updated the variable store but did not refresh the existing deployment's container environment.
6. Secondary provenance finding: the container env has `FACTORY_SOURCE_SHA=a560442…` while the service variable is `4a7d018…` (merge commit after `a560442`; tree diff includes telemetry/docs changes). Same-image redeploy would fix auth polling but would label old image with newer source SHA unless the variable is aligned or the image is rebuilt from the accepted source SHA.

**Exact deployment/image identity (live):** project `agent-factory-control`, environment `pilot`, services `agent-factory-runtime` and `agent-factory-harness`; runtime deployment `CRASHED` at `2026-11-24T22:51:06.476Z` digest `sha256:40b58f7202d718268a1e29d1bed42b236a5106b229e1d4282860396ff162dd29`; harness deployment `SUCCESS` (container crash-looping) at `2026-11-24T22:51:09.498Z` digest `sha256:4ef9b207e163538f96af23b8896bec406697744f518a3f92669d2597d20df7af`. Exact private UUIDs are in the private operator record and untracked evidence.

**Required decision:** a same-image redeploy (`railway redeploy` default: existing image as-is, no rebuild) is the minimal technical repair and requires **owner authorization** because it mutates Railway state. No non-mutating operation can refresh the deployment env. If Railway refuses the mutation with the historical trial/billing message, stop and escalate to owner (do not change billing or retry blindly). For provenance-clean acceptance, owner should instead deploy an accepted exact source SHA via `factory/scripts/railway_deploy.sh` (new image build from that checkout) after CI/acceptance.

## 4. Owner-authorized recovery and verification plan

All commands below are **NOT_RUN** now; they require explicit owner GO. Set selectors from the private operator record in the operator shell; never echo/commit secrets.

```bash
export RAILWAY_PROJECT_ID=<from private operator record>
export RAILWAY_ENVIRONMENT_ID=<from private operator record>
export RAILWAY_RUNTIME_SERVICE=agent-factory-runtime
export RAILWAY_HARNESS_SERVICE=agent-factory-harness
```

### 4.1 Preflight (read-only)
1. `railway status -p "$RAILWAY_PROJECT_ID" -e "$RAILWAY_ENVIRONMENT_ID" --json`; confirm pilot only and deployment statuses.
2. Re-read service variable metadata without printing secrets; confirm `TEMPORAL_API_KEY` matches active local key and `exp=2027-03-23T09:47:31Z`; confirm Temporal queues still report 0 pollers and harness API refuses connections.
3. Record `git rev-parse HEAD` of the accepted deploy checkout; record exact image/source choice before any mutation.

### 4.2 Owner-authorized credential placement (only if variable metadata is stale)
```bash
set -a; . ~/.config/temporal-mcp/.env; set +a   # 0600; never echo/print key
printf '%s' "$TEMPORAL_API_KEY" | railway variable set TEMPORAL_API_KEY --stdin --skip-deploys \
  -p "$RAILWAY_PROJECT_ID" -e "$RAILWAY_ENVIRONMENT_ID" -s "$RAILWAY_RUNTIME_SERVICE"
printf '%s' "$TEMPORAL_API_KEY" | railway variable set TEMPORAL_API_KEY --stdin --skip-deploys \
  -p "$RAILWAY_PROJECT_ID" -e "$RAILWAY_ENVIRONMENT_ID" -s "$RAILWAY_HARNESS_SERVICE"
```
Current variable metadata already matches the active key; execute only if re-check shows drift. Never place the key in argv, logs, files or commits.

### 4.3 Owner-authorized same-image redeploy (minimal recovery)
```bash
railway redeploy -p "$RAILWAY_PROJECT_ID" -e "$RAILWAY_ENVIRONMENT_ID" \
  -s "$RAILWAY_RUNTIME_SERVICE" --yes --json
railway redeploy -p "$RAILWAY_PROJECT_ID" -e "$RAILWAY_ENVIRONMENT_ID" \
  -s "$RAILWAY_HARNESS_SERVICE" --yes --json
```
- No rebuild/new service/volume. Expect new deployment `SUCCESS`, runtime replicas `running=1, crashed=0`, harness stays up and PID 1 elapsed time grows past `00:01`.
- If CLI returns trial/billing error, stop; do not change billing or recreate infrastructure.
- For provenance-clean deployment use the accepted exact source SHA checkout with `FACTORY_SOURCE_SHA=<accepted sha>` and `factory/scripts/railway_deploy.sh` instead; that rebuilds a new image and is a larger owner-approved change.

### 4.4 Post-redeploy verification (read-only)
1. **Container env metadata (secret-free):** rerun the metadata-only Railway SSH probe used in evidence; expect `TEMPORAL_API_KEY exp_utc=2027-03-23T09:47:31Z`, `expired=false`; `FACTORY_SOURCE_SHA` equal to chosen image source; harness `PORT=8000`.
2. **Temporal pollers:** repeat `task-queue describe` workflow+activity for all queues; expect **`factory-code` ≥1 + ≥1**, **`factory-coordinator` ≥1 + ≥1**, **`session-manager` ≥1 + ≥1**; `bsc-batch` remains **0 Railway pollers by design** (external worker host `rx-back` currently unreachable/deferred). Wait up to 5 minutes for stale poller expiry; poller identities must be remote (not local Mac).
3. **Harness API:** from harness container `curl -fsS -m 8 -o /dev/null -w "%{http_code}" http://127.0.0.1:8000/api/agents` and from runtime `http://agent-factory-harness.railway.internal:8000/api/agents`; expect **HTTP 200** both, no public domain added.
4. **Logs/session:** `railway logs --lines 40` on both services: no `Unauthenticated`, `Jwt is expired`, or `factory runtime: a worker exited (status 1)`; logs show workers ready; `session-manager` workflow is adopted rather than recreated.
5. **No side effects:** no new services/volumes/domains; production environment untouched; receipts/volume state unchanged except normal runtime additions.

### 4.5 Controlled non-production Temporal workflow lifecycle
Use the existing deterministic local Temporal dev server / model-free tests; no paid model calls, no production/Stage data:
```bash
cd factory
uv sync --python 3.12
uv run --extra harness pytest \
  tests/test_workflows.py::test_replay_has_no_duplicate_side_effects \
  tests/test_workflows.py::test_crash_recovers_from_pushed_checkpoint \
  tests/test_workflows.py::test_cancel_kills_agent_and_finalizes -q
uv run --extra harness pytest tests/test_harness_integration.py -q
```
Expected: retry reuses pushed step (one commit per step, `metrics.step-0.reused=true`), crash recovery rebuilds from last checkpoint with no duplicate commits/PRs, cancellation kills the agent process and finalizes `CANCELED` with no PR, coordinator submit/status/approve/cancel/restart/reconnect stays durable; workflow histories replay deterministically. Optional dev-namespace Cloud smoke after explicit owner GO (no paid model; API key not printed and absent from receipts/history):
```bash
set -a; . ~/.config/temporal-mcp/.env; set +a
cd factory && FACTORY_LIVE_CLOUD=1 uv run --extra harness pytest tests/test_cloud_connection.py -q
```
Expected: unique `cloud-smoke-*` queue/task in `alpha-dev.n3kw9` reaches `PR_OPEN`, duplicate workflow id rejected, receipt validated, API key absent from history/receipt/registry; no production/Stage writes.

### 4.6 Harness² acceptance
- Current offline profile check passes **39/39**; keep as read-only baseline.
- Owner restores approved SSH control master and scoped Vault identity in local custody (no secrets in repo); rerun `./tools/harness2/bin/x2b auth status --json` and require `auth.ssh.transport=PASS`, `auth.vault.identity=PASS`, no `SSH_TRANSPORT_UNAVAILABLE`.
- Re-run `x2b doctor --json` and profile `check.py`; then run bounded independent verification on an exact candidate SHA (e.g., evidence candidate) and store `evaluation.json` outside the repository; `PASS`/`DRIFT`/`UNKNOWN` remain distinct. Live acceptance is **NOT_RUN** now because auth is BLOCKED.

## 5. Commands NOT_RUN (reasons)

| Check / command | Reason |
|---|---|
| `railway redeploy`, `railway restart`, `railway up`, `railway variable set` | Mutating Railway control-plane actions; owner authorization required; explicitly excluded from this task |
| Any Railway production environment or non-pilot project write | Out of scope; production/Stage protected; read-only pilot targeting only |
| Temporal workflow start / smoke / cancel / reset / schedule on `alpha-dev.n3kw9` | Mutating namespace action; runtime has 0 pollers and stale deployed credential; owner-authorized recovery plan only |
| Harness² live auth, live independent acceptance | `x2b auth status` BLOCKED (`SSH_TRANSPORT_UNAVAILABLE`, Vault identity `BLOCKED`); no approved SSH control master/identity in local custody |
| Live Omni recovery / SpannerCG graph mutation | Read-only Docker metadata only; Omni containers exited; recovery requires owner authorization and isolated volume work |
| Credential rotation, billing changes, new project/service recreation | Explicitly forbidden by V6-A04 scope |
| External network scans, ITSPlan/X-Plan writes, 4Prime/X2B repo writes | Out of scope / read-only constraint |

No `tools/runtime_probe.py` was added; the ephemeral worktree retains the existing 97-module governance baseline, and the reproducible probe is captured in the sanitized evidence receipt instead.
