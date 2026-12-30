# Runtime Registry

Operational map for the existing execution environment. Private project/service IDs and credentials stay in the private operator records; no secrets are stored here. Verify all state live at startup (see [`STARTUP.md`](STARTUP.md)).

## Services and endpoints

| Component | Location / endpoint | Version / current contract | Read-only verification | Current state (2026-12-23) |
|---|---|---|---|---|
| Alpha-Wiki Creator | `https://github.com/yura4gus/alpha-wiki-creator`; local repo `/Users/yuragus/Documents/GitLab/alpha-wiki-creator` | release `v0.8.2` (`dc9f768`); local main contains V4/V5 + V6 + V7 service connectivity/tool decisions/SOLID/coverage/independent QA through `92b6f63` + docs (verify live HEAD with `git log -1`; ahead of local `origin/main` `9815492`; not pushed) | `git status -sb`, `git log -1`, `gh release view v0.8.2` | Working tree clean; architecture debt **0**; V7 durable receipts in `docs/operations/evidence/v7/`; final verdict `NOT_QUALIFIED / INSUFFICIENT_EVIDENCE`; admission NOT GRANTED; no push |
| OpenFlowKit | npm `openflowkit@0.3.0`; local branch `codex/openflowkit-scip-20261223`; docs `docs/alphawiki-openflowkit-v1/` | baseline discovery/Canvas/drift; active SCIP work uncommitted in isolated worktree | `scripts/openflowkit_smoke.sh` in an isolated output dir; read worktree status | A2 work in progress; do not treat uncommitted files as accepted |
| SpannerCG upstream | `https://github.com/cloudspannerecosystem/spannercg`; npm `@google-cloud/spannercg` | released `0.1.19`; upstream main `e647ecc`; PR #39 open head `91d6bff3…` | read-only `git ls-remote`/npm metadata; never mutate real graph without owner approval | Upstream fix unreleased; stateless sync defect unresolved in released version |
| SCIP | `@sourcegraph/scip-typescript@0.6.2`; `scip-python@0.6.8`; `scip-go@0.2.10`; artifact/format in `docs/engineering/code-intelligence/` (X2B) | references/definitions/implementations/imports; no complete call graph | read-only SCIP verification scripts/mocks in isolated fixtures; see `docs/operations/CODE_INTELLIGENCE.md` | Native SCIP qualified for deterministic fixture; real merged artifact missing Import roles (CG-04) |
| Temporal Cloud | namespace `alpha-dev.n3kw9`; address `alpha-dev.n3kw9.tmprl.cloud:7233`; TLS | CLI `temporal 1.10.1`; queues `factory-code`, `factory-coordinator`, `session-manager`, `bsc-batch` | load env from `~/.config/temporal-mcp/.env` (0600, never print); `temporal task-queue describe --address … --namespace … --tls --task-queue <name> --task-queue-type workflow` | Key `ACTIVE` expires `2027-03-23T09:47:31Z`; V6-A04 read-only probe: pollers `0` for all queues; EX-02 runtime refresh blocked |
| Railway control plane | project `agent-factory-control`, environment `pilot`; private operator record `~/.config/alpha-wiki-factory/railway-agent-factory-control-20261124.md` | services `agent-factory-runtime` (queue `factory-code`, `factory-coordinator`; `/data`) and `agent-factory-harness` (`session-manager`; `/api/agents` on private port 8000) | Railway CLI `status`, service list/deployment status (read-only); no public domains | V6-A04: workspace plan **PRO** (`isTrialing=false`, `hasExhaustedFreePlan=false`, billing not blocker); runtime deployment **CRASHED** with stale expired `TEMPORAL_API_KEY` while variable store has active key; harness restart loop; AWS-like/harness URL unreachable; owner-authorized same-image redeploy/rebuild required; no mutations |
| Agent Factory | `factory/`; docs `factory/README.md`, `factory/HARNESS.md`, `factory/RAILWAY.md`; OpenCode model `opencode-go/deepseek-v4.1-flash` | TaskWorkflow (Temporal), BatchWorkflow (`bsc-batch` deferred), Harness coordinator/API | read configured queue/state; no task run without selected issue and valid auth | Execution blocked by AW-01/AW-02; task spec prepared for A4 |
| Authorized remote execution node (iMac) | SSH alias `imac` in home config; execution-node adapter `factory/src/agent_factory/execution_node_ssh.py`; wrapper `~/.local/bin/alphadev-imac` -> `scripts/alphadev_imac.py`; synced bare repo `~/.local/share/alphadev-imac/repos/alpha-wiki-creator.git`; heartbeat tmux `alphadev-imac-heartbeat` | scoped OpenCode permissions (7 rules: raw ssh/scp/sftp/rsync/mosh denied; wrapper allow); `alphadev-imac status/doctor/git/task/context/monitoring`; no arbitrary remote shell; direct SSH adapter only (Temporal worker not running) | bounded `alphadev-imac doctor --json` / `status --json`; task status/logs/cancel; context verify; Console execution-node block from snapshot | Live 2026-12-25 at code `3885218`: SSH PASS, direct executor ready, worker readiness false, 0 Temporal pollers; deterministic remote smoke PASSED/cancel/duplicate/stale verified; native Codex ChatGPT logged in but quota exhausted, OpenCode unauthenticated (no copied credentials); evidence `docs/operations/evidence/imac-execution-node-de-20261225/`; previous `imac-execution-node-20261225` superseded/not accepted; host `/usr/bin` Xcode wrappers in `~/.local/bin`; global V7/Railway blockers unchanged |
| Harness² | profile `4prime-x2b`; `scripts/harness2_alpha_wiki.py`; X2B `tools/harness2/bin/x2b` | offline profile/doctor check; live auth requires SSH transport/Vault | offline `make check`/profile check; `x2b auth status --json` | Offline profile `39/39` PASS; live auth `BLOCKED` (`SSH_TRANSPORT_UNAVAILABLE`); no live verification |
| ITSPlan / X-Plan | UI `https://plan.value8.dev`; API `https://plan-api.value8.dev` | API 1.15.0 / OpenAPI 3.0.3 / 450 paths; existing macOS Keychain credential `service=dev.value8.plan.4prime`, account `itsaplan`; workspace `ratexai` projects `DB`, `H2REC`, `TD`, `X2B`; no 4Prime project | read-only GET via existing credential (never print token); `docs/json`, `/projects`, board; write/custom-field/webhook/Git/agent-run requires explicit owner GO | V6-A09 read-only auth verified; X2B-69 id 637 Todo col 7; MR !449 open draft; no writes; `xplan_reconcile` NO_CHANGE/NOT_ACCEPTED/writes=false; API writes disabled |
| GitLab | `https://gitlab.com/x2b-group/x2b-project` (`88226300`), `4prime-app` (`88405238`), `4prime-design-system` (`88405273`), `4prime-site` (`90487606`) | project auth via private `~/.config/glab-cli-x2b/config.yml` (user `x2b-4prime`); default glab account has no access | `GLAB_CONFIG_DIR=~/.config/glab-cli-x2b glab api projects/<id>`; `glab mr view` | GitLab read/create verified (MR !25 created; MR !429/!449 read); `4prime-app` has 0 open issues |
| GitHub | `https://github.com/yura4gus/alpha-wiki-creator` | `gh auth status` account `yura4gus` | `gh release view v0.8.2` | Release present; local main contains governance foundation through `d15bc5b` (not pushed); verify live HEAD |
| Engineering Governance Core (local tools) | `contracts/*.schema.json`; `tools/{architecture_governance,database_governance,canon_registry,coverage_governance,governance_data,module_architecture,data_boundaries,release_bom,solid_governance,project_standard,ci_governance,context_continuity,architecture_qualification,governance_qualification,governance_store,repo_extraction,platform_assemble,xplan_reconcile,xplan_planner,qualification_common,release_policy,service_topology,tool_decisions}.py`; `scripts/{alphadev_console.py,run_governance_local.sh}`; `console/`; `architecture/`; `database/alphadev/`; `release/`; `governance/`; `docs/architecture/{AD,V6,V7}-*.md`; durable `docs/operations/evidence/v7/` | `alphadev.*` schemas incl. architecture, database-governance, canon-registry, coverage-receipt, governance-telemetry, module-architecture, data-ownership, release-bom, solid-engineering-policy, engineering-profile, ci-governance, agent-context-binding, console-view-model, independent-qualification, governance-qualification, repository-extraction, platform-integration, xplan-sync, service-connectivity, tool-decision | targeted `python3 -m unittest tests.unit.test_<module> -q`; `python3 -m tools.module_architecture check --json`; `python3 -m tools.architecture_governance validate --repo . --profile architecture/profile.json`; `python3 -m tools.service_topology collect`; `python3 -m tools.governance_qualification qualify --root . --out <path>` | **V7 LOCAL_PASS components / zero architecture debt**; 110 modules / 188 edges / 0 violations / 0 cycles; canon 91 records PASS; service connectivity 20 services/40 links displayed in Console; tool decision register 29 entries; durable V7 receipts PASS/stale-honest; final verdict `NOT_QUALIFIED` + `INSUFFICIENT_EVIDENCE`; 43/43 + 23/23 negative controls rejected; runtime/live DB/full coverage/hosted CI/QUAL-13 `NOT_RUN/UNKNOWN/BLOCKED` |
| OpenCode | `/Users/yuragus/.opencode/bin/opencode`; config `~/.config/opencode/opencode.json` | `opencode v2.3.0`; paid model `opencode-go/deepseek-v4.1-flash` | `opencode --version`; config key names only | Available for local agent sessions; provider calls not used in preflight |
| Local tools | macOS arm64; Node `v25.6.1`; Python 3.12+/3.15; `uv`, `jq`, `curl`, `git`, `glab 1.92.1`, `railway 5.90.2`, `gh` | use project-local `.venv`/isolated worktrees | version commands only | Docker Desktop metadata filesystem currently read-only (blocks Omni) |
| External compute (`rx-back`) | SSH alias `rx-back` → configured direct root host; systemd unit `alpha-wiki-batch-worker`; env `/etc/alpha-wiki/factory.env` | external `bsc-batch` worker; no Railway poller by design | `ssh -o ConnectTimeout=10 rx-back true` (bounded); `systemctl status` only after reachable | SSH times out during banner exchange; not updated; BSC deferred |

## Repository remotes

Verified with `git remote -v` on the local shared checkout `/Users/yuragus/Documents/GitLab/4prime` (dirty; do not modify its working tree directly):

- `gitlab`, `x2b`, `glab-origin` → `x2b-group/x2b-project` (`git@gitlab.com:x2b-group/x2b-project.git` or `https://gitlab.com/x2b-group/x2b-project.git`)
- `origin` → `x2b-group/4prime-app` (`git@gitlab-x2b:x2b-group/4prime-app.git`)
- `value8` → `https://value8.dev/x2b-platform/x2b-monorepo.git`

Alpha-Wiki Creator remote: `origin` → `https://github.com/yura4gus/alpha-wiki-creator.git`.

## Secret and safety rules

- Never print, commit, put in argv, or paste credentials/keys/tokens into evidence or reports.
- Do not add private project/service IDs to tracked files; keep them in private operator records.
- Do not create new Railway projects/environments/deployments, do not enable live graph sync, and do not modify ITSPlan/BSC/production/financial systems without explicit owner approval.
- Use isolated worktrees for every writer; do not refresh shared remote refs independently from parallel subagents without controller coordination.

## V8 operational recovery probe (2026-12-28)

Latest sanitized read-only probe/action record: `docs/operations/evidence/v8-recovery/operational-recovery.json`.
Service names only; private IDs/credentials remain in operator records.

- **Railway project `agent-factory-control` / environment `pilot`:** both services
  `agent-factory-runtime` and `agent-factory-harness` deployment `SUCCESS`, replicas 1/1. Existing
  `agent-factory-harness` was redeployed in place (no new service/infrastructure); logs show
  `Session manager worker ready`, `Connected to existing session manager`, `GET /api/agents 200 OK`
  and no Jwt/unauthenticated lines in the filtered window. Deployed image source is still the old
  v0.8.2 pilot source (`4a7d018…`); Kit 0.17.0 rollout needs image rebuild/push/redeploy.
- **Temporal Cloud:** API-key SDK connection works; pollers `factory-code` 1/1,
  `factory-coordinator` 1/1, `session-manager` 1/1, `bsc-batch` 0/0, `agent-kit-registry` 0/0
  (old 0.11 harness still serving `SessionManagerWorkflow`). `TEMPORAL_API_KEY` matches local
  active key in both service stores; Cloud admin CLI OAuth session expired.
- **Harness²:** Timeweb/SSH/Docker/Vault CA PASS; scoped Vault identity missing (BLOCKED_AUTH).
- **X-Plan:** Keychain present but API `/settings/version` and `/projects` 401; browser login
  required; no writes. **Execution node iMac:** SSH_PASS/direct_executor_ready/OpenCode+Codex auth
  present; Temporal worker absent. **PostgreSQL:** no authorized live DSN/catalog probe; local
  default endpoint not running. **bsc-batch:** 0 pollers; `rx-back` not restored per restriction.

## V8 closure read-only probe (2026-12-30)

- **X-Plan / ITSPlan:** API `2.2.0` verified with `x-api-key` (Keychain credential, never printed); `/projects` returns `DB`, `H2REC`, `TD`, `X2B`; X2B board returns 64 issues (`boardRev` 1580); `X2B-69` is Done (2026-12-25), MR `!449` is closed (not merged), GitLab open MR !543 only; no 4Prime X-Plan project. No X-Plan writes. Evidence: `docs/operations/evidence/v8-closure-20261230/xplan-*.json`.
- **Railway:** existing services `agent-factory-harness` and `agent-factory-runtime` both `SUCCESS`, 1/1 replicas; Harness deployment created 2026-12-28T15:26:52Z still old pilot source; no new infrastructure or deployment performed in closure pass.
- **Temporal:** `factory-code`, `factory-coordinator`, `session-manager` workflow/activity pollers 1/1; `agent-kit-registry` 0/0; `bsc-batch` 0/0.
- **iMac execution node:** wrapper status SSH_PASS, direct_executor_ready=true, OpenCode authenticated (1 integration), Codex logged_in; Temporal worker tmux session absent; heartbeat 2026-12-30T14:39:13Z.
