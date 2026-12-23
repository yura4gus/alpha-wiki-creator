# Runtime Registry

Operational map for the existing execution environment. Private project/service IDs and credentials stay in the private operator records; no secrets are stored here. Verify all state live at startup (see [`STARTUP.md`](STARTUP.md)).

## Services and endpoints

| Component | Location / endpoint | Version / current contract | Read-only verification | Current state (2026-12-23) |
|---|---|---|---|---|
| Alpha-Wiki Creator | `https://github.com/yura4gus/alpha-wiki-creator`; local repo `/Users/yuragus/Documents/GitLab/alpha-wiki-creator` | release `v0.8.2` (`dc9f768`); local main contains V4/V5 governance foundation through `d15bc5b` (plus boundary registrations; verify live HEAD with `git log -1`; ahead of local `origin/main` `9815492`; not pushed) | `git status -sb`, `git log -1`, `gh release view v0.8.2` | Working tree clean; governance foundation integrated locally; wave-2 sessions in isolated worktrees; no push |
| OpenFlowKit | npm `openflowkit@0.3.0`; local branch `codex/openflowkit-scip-20261223`; docs `docs/alphawiki-openflowkit-v1/` | baseline discovery/Canvas/drift; active SCIP work uncommitted in isolated worktree | `scripts/openflowkit_smoke.sh` in an isolated output dir; read worktree status | A2 work in progress; do not treat uncommitted files as accepted |
| SpannerCG upstream | `https://github.com/cloudspannerecosystem/spannercg`; npm `@google-cloud/spannercg` | released `0.1.19`; upstream main `e647ecc`; PR #39 open head `91d6bff3…` | read-only `git ls-remote`/npm metadata; never mutate real graph without owner approval | Upstream fix unreleased; stateless sync defect unresolved in released version |
| SCIP | `@sourcegraph/scip-typescript@0.6.2`; `scip-python@0.6.8`; `scip-go@0.2.10`; artifact/format in `docs/engineering/code-intelligence/` (X2B) | references/definitions/implementations/imports; no complete call graph | read-only SCIP verification scripts/mocks in isolated fixtures; see `docs/operations/CODE_INTELLIGENCE.md` | Native SCIP qualified for deterministic fixture; real merged artifact missing Import roles (CG-04) |
| Temporal Cloud | namespace `alpha-dev.n3kw9`; address `alpha-dev.n3kw9.tmprl.cloud:7233`; TLS | CLI `temporal 1.10.1`; queues `factory-code`, `factory-coordinator`, `session-manager`, `bsc-batch` | load env from `~/.config/temporal-mcp/.env` (0600, never print); `temporal task-queue describe --address … --namespace … --tls --task-queue <name> --task-queue-type workflow` | Key `ACTIVE` expires `2027-03-23T09:47:31Z`; pollers `0` for all queues; EX-02 runtime refresh blocked |
| Railway control plane | project `agent-factory-control`, environment `pilot`; private operator record `~/.config/alpha-wiki-factory/railway-agent-factory-control-20261124.md` | services `agent-factory-runtime` (queue `factory-code`, `factory-coordinator`; `/data`) and `agent-factory-harness` (`session-manager`; `/api/agents` on private port 8000) | Railway CLI `status`, service list/deployment status (read-only); no public domains | Services exist, private, no public domains; trial expired → crash-loop with old key, no redeploy; EX-02 |
| Agent Factory | `factory/`; docs `factory/README.md`, `factory/HARNESS.md`, `factory/RAILWAY.md`; OpenCode model `opencode-go/deepseek-v4.1-flash` | TaskWorkflow (Temporal), BatchWorkflow (`bsc-batch` deferred), Harness coordinator/API | read configured queue/state; no task run without selected issue and valid auth | Execution blocked by AW-01/AW-02; task spec prepared for A4 |
| Harness² | profile `4prime-x2b`; `scripts/harness2_alpha_wiki.py`; X2B `tools/harness2/bin/x2b` | offline profile/doctor check; live auth requires SSH transport/Vault | offline `make check`/profile check; `x2b auth status --json` | Offline profile `39/39` PASS; live auth `BLOCKED` (`SSH_TRANSPORT_UNAVAILABLE`); no live verification |
| ITSPlan | UI `https://plan.value8.dev`; API `https://plan-api.value8.dev` | API `/docs` 401, `/openapi.json` 404; browser session GET-only readback; workspace `ratexai` (projects `DB`, `H2REC`, `TD`, `X2B`); no 4Prime project | authenticated API read with approved key (none in repo); browser read-only; never unsafe PATCH | `BLOCKED_AUTH` for programmatic API; browser readback only; writes disabled/no conditional update |
| GitLab | `https://gitlab.com/x2b-group/x2b-project` (`88226300`), `4prime-app` (`88405238`), `4prime-design-system` (`88405273`), `4prime-site` (`90487606`) | project auth via private `~/.config/glab-cli-x2b/config.yml` (user `x2b-4prime`); default glab account has no access | `GLAB_CONFIG_DIR=~/.config/glab-cli-x2b glab api projects/<id>`; `glab mr view` | GitLab read/create verified (MR !25 created; MR !429/!449 read); `4prime-app` has 0 open issues |
| GitHub | `https://github.com/yura4gus/alpha-wiki-creator` | `gh auth status` account `yura4gus` | `gh release view v0.8.2` | Release present; local main contains governance foundation through `d15bc5b` (not pushed); verify live HEAD |
| Engineering Governance Core (local tools) | `contracts/*.schema.json`; `tools/{architecture_governance,database_governance,canon_registry,coverage_governance,governance_data,module_architecture,data_boundaries,release_bom}.py`; `architecture/`; `database/alphadev/`; `docs/architecture/AD-*.md` | schemas `alphadev.engineering-architecture/1`, `database-governance/1`, `canon-registry/1`, `coverage-receipt/1`, `governance-telemetry/1`, `module-architecture-policy/v1`, `data-ownership/1`, `release-bom/1` | targeted `python3 -m unittest tests.unit.test_<module> -q`; `python3 -m tools.<module> --help`; `python3 tools/data_boundaries.py validate --root .`; `python3 -m tools.module_architecture check --json` | **LOCAL_PASS/PARTIAL components**; 89 modules/164 edges/6 baseline violations visible; disposable PG replay PASS; real project coverage/live DB/CI/release candidate/runtime `NOT_RUN/UNKNOWN`; wave-2 tools pending integration |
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
