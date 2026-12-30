# BENCH-00 report — X2B-69 real engineering benchmark preparation

**Status: `BENCH_READY`**
Prepared: 2026-12-23 (UTC). Scope: independent read-only verification + frozen local benchmark package. **BENCH-00 made
zero LLM benchmark runs** (no arm sessions/model calls); BENCH-01..07 are **NOT RUN**. No writes to GitLab, ITSPlan,
Stage/production, Railway/Temporal, providers, CI variables, Alpha-Wiki main repo/docs, or shared checkout.

## 1. Selected task and why

- **Chosen task:** live ITSPlan issue **`X2B-69`** (numeric id 637, project `ratexai.X2B`, title
  `CI-04 | security:source takes ~20 min in CI vs ~100 s locally: measure on an idle host`).
- **Live issue state (read-only 2026-12-23T17:26Z):** `Todo` (column 7, unstarted), not archived, assignee/delegate null,
  `updatedAt=2026-11-20T23:09:07.414Z`, `createdAt=2026-11-20T21:00:00.666Z`; description matches the frozen
  snapshot. Read via GET-only authenticated Chrome page context `GET https://plan-api.value8.dev/projects/ratexai.X2B/issues/69`;
  no cookies/tokens extracted, no writes. Sanitized evidence: `BENCH-00/live-state-verified.json`.
- **Requirements:** add a new additive gitleaks toolchain derivative profile in `scripts/ci/publish-toolchain.py`
  building `gitleaks` v8.30.1 from the pinned module/tag via `go install` without `gore2regex`; add a version/build
  check in `scripts/ci/check-builder.py`; owner reviews the security-gate binary change and later provisions the new
  `X2B_CI_TOOLCHAIN_IMAGE` digest; no test removed or changed; no unmeasured duration/P95 claim.
- **Why suitable:** real unfinished card, objective deterministic local acceptance (source/tests/docs only; no Docker
  publication, provider, financial or Stage write), multi-file architecture/dependency work, exact baseline present
  locally, and it is the protocol's preferred first pilot. Other source-session work was completed/merged, or blocked
  on owner/provider/Stage/Railway/Temporal access, or touched excluded financial/provider/Stage surfaces.
- **Existing live Draft MR (hidden oracle only):** GitLab `x2b-group/x2b-project` **MR `!449`**, title
  `Draft: fix(ci): build gitleaks derivative without gore2regex (X2B-69)`, state `opened`, `draft=true`,
  `source_branch=fix/x2b-69-gitleaks-derivative-20261223`, target `main`, head **`0e2d9c5880893287169c7056af706976309dd437`**,
  head pipeline `3238237214` success, `updated_at=2026-12-23T10:18:07.983Z`, `has_conflicts=false`. Verified live at
  `2026-12-23T17:24:45Z` via read-only API using `GLAB_CONFIG_DIR=$HOME/.config/glab-cli-x2b` (curl `-4` fallback due
  intermittent glab TLS timeout; token never printed). Snapshot isolated at `oracle/private/mr449-live-snapshot.json`.
  **Arms must never see this MR/diff/description; MR `!449` is reference for hidden-oracle validation only.**

### Source session summary (`ses_d6759af04ffekF92Xynw4uwC13`)

Export read-only: `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/ref-session-d675.json`; only
metadata/status summaries extracted (no raw transcript copied). Session model `opencode-go/deepseek-v4.1-flash`,
variant `max`, outcome `succeeded`; 2071 messages, 117 subagent calls. Program: X2B Track E / V46 release closeout →
post-V46 acceptance A1–A9 → Full Business Operations Release Program (BP-01..06) / CEO Execution Order 02 / FBO
engineering integration; latest owner correction excludes RateX MPC Gateway and preserves native X2B custody.

- Completed/closed in session: V46 protected Stage release (`backend-v1.0.19`, product `83b9750f…`, schema 46/46,
  HOLD=1); post-V46 A1–A9; integration increment MR `!462` and many functional MRs integrated/closed where applicable.
- Recent/active agents near end: C-CARD-05 (BP-05 lifecycle, commit `5562fffa5`, MR `!477` closed for integration),
  W-DOCS (native custody context/harness/wiki completed), P-AUTH-03/04 (commit `b8810d0c`, MR `!479` open/not merged),
  W-HD (`NOT_VERIFIED`/blocked, W-HD-FIX launched), W-KMS (runtime auth blocked), R-PG-02 (PG17 416 PASS),
  C-KYC-03 / R-INT-01 / W-CUS-06/07/08 / B-CSB-04/05 (readiness packets; external/owner gates), W-SWEEP / W-INFRA /
  W-RECOVERY / W-CI (native custody packets, no production/financial mutation).
- `X2B-69` was tracked as an active CI owner card in X-Plan cleanup/board status and is the only selected task.

## 2. Baseline and isolated worktrees

Baseline **`46d46a847127ac7b65807cdd8cbedde67cf09688`**, tree **`a94497054c0333bf7c3ff1d87fc743ec3679ec2b`**.
Shared repo `/Users/yuragus/Documents/GitLab/4prime` verified object type `commit`, tree matches; shared checkout
unchanged (HEAD `ce25f36d…`, branch `main`, 11 pre-existing status entries; log `evidence/shared-repo-unchanged.log`).

Each worktree created under the bench root via `git init` + shallow fetch from the shared repo by exact baseline ref,
detached HEAD, baseline branch ref deleted, no remote; arms contain **no** candidate commit/object (`0e2d9c…` absent),
no oracle/BENCH-00 content. Read-only `node_modules/yaml` symlink points to locally extracted `yaml@2.9.1` matching
baseline `package-lock.json`.

| Worktree | Role | HEAD | Tree | State |
|---|---|---|---|---|
| `worktrees/arm-a` | Arm A | `46d46a84…` | `a9449705…` | detached, clean, no candidate leak |
| `worktrees/arm-b` | Arm B | `46d46a84…` | `a9449705…` | detached, clean, no candidate leak |
| `worktrees/arm-c` | Arm C | `46d46a84…` | `a9449705…` | detached, clean, no candidate leak |
| `worktrees/oracle-ref` | Hidden oracle reference (MR !449) | `0e2d9c58…` | `54f457ef…` | detached, clean; baseline object present |

Evidence: `evidence/worktree-setup.log`, `evidence/shared-repo-unchanged.log`.

### Baseline environment smoke (Arm A clean baseline; no LLM calls)

| Command | Result |
|---|---|
| `PYTHONDONTWRITEBYTECODE=1 python3.12 -m unittest discover -s scripts/ci -p '*bootstrap_test.py'` | PASS 47 tests, 4.79 s |
| `PYTHONDONTWRITEBYTECODE=1 python3.12 scripts/ci/source-security.test.py` | PASS 30 tests, 0.41 s |
| `PYTHONDONTWRITEBYTECODE=1 node --test scripts/ci/ci-rules.test.mjs` | PASS 65 tests, 41.971 s |

Initial `node --test` failed only with `ERR_MODULE_NOT_FOUND: yaml` (worktree had no `node_modules`); resolved with the
read-only `yaml@2.9.1` symlink (recorded in `evidence/baseline-smoke.log`). Worktree status remained clean (`0` entries)
after tests.

## 3. Arm readiness and frozen contexts

| Arm | Method | Status | Materials | Setup / limitations |
|---|---|---|---|---|
| **A** | Native control | **READY** | `task-brief.md`, `worktrees/arm-a`, standard repo `AGENTS.md` only | No extra system context/packet/OpenFlowKit/SCIP supplied. `contexts/arm-a/README.md`. |
| **B** | Alpha-Wiki Core + OpenFlowKit | **READY** | A + exact-baseline Alpha-Wiki packet (`contexts/arm-b/context-packet/`) + OpenFlowKit artifact (`contexts/arm-b/openflowkit/`) | Packet verbatim from baseline: AGENTS, `.alpha-wiki/config.yaml`, `wiki/graph/context_brief.md`, `wiki/index.md`, `wiki/graph/open_questions.md`, engineering-operations skill (sha256 manifest in packet). OpenFlowKit 0.3.0 setup: 85.765 s (plus 74.952 s first npx fetch), started 17:30:52Z finished 17:32:18Z, exact SHA `46d46a84…`. `report.json` result `DRIFT` for 4 generated model units missing `package.json` evidence (`packages/4prime-ui`, `packages/temporal-core`, `packages/ui`, `sites/macro-site/vendor/contracts`); source SHA exact, `changed/undrawn` empty, packet labels it discovery aid only. No stale SHA data. |
| **C** | Alpha-Wiki + SCIP direct lookup | **READY_WITH_LIMITATION** | B packet + B OpenFlowKit copy + `contexts/arm-c/scip/index.scip` + `tools/scip_lookup.py` | Exact-baseline SCIP generated with pinned `@sourcegraph/scip-python 0.6.8` (Node v25.6.1) in **111.492 s** (17:33:33Z–17:35:24Z, exit 0): 31,376,173 bytes, sha256 `11ed2284…`, 304 docs, 49,779 definitions, 253,644 references, 456 implementations, 25,884 cross-file nav; file/symbol/navigate lookup smoke PASS. `verify` decision `NATIVE_SCIP_NOT_QUALIFIED` (EX-06: `imports` role count 0 in scip-python 0.6.8); direct lookup works. Lookup tool copied from uncommitted `codex/openflowkit-scip-20261223` alpha-wiki worktree, frozen under bench root (not claimed committed). No stale artifact other SHA used. `contexts/arm-c/SCIP.md`. |
| **D** | Alpha-Wiki + SpannerCG V3 | **BLOCKED** | None prepared | Protocol requires `SPANNERCG_INTEGRITY_PASS`; currently blocked EX-02 live Omni recovery. No worktree/runs; no V2 substitution. `contexts/arm-d/STATUS.md`. |

All arms get the identical `task-brief.md` (sha256 `849cba3b6d4696ae42cabafa185805004ebe1521dc0cd54619fc75fb3be33953`),
no network/remote fetch/MR/ITSPlan writes, no reading MR `!449` or external answers/secrets, and no product/financial/
Stage changes. Contexts are fixed before any arm run.

## 4. Hidden oracle and validation

- Checker: `oracle/checks/acceptance_checks.py` (sha256 `c66a7d0e…`); rubric: `oracle/RUBRIC.md`.
- Nine mandatory checks: C01 baseline binding; C02 scope + untouched `source-security` tests/fixtures; C03 lock pins;
  C04 `gitleaks-derivative` profile/pin mutation rejection; C05 mocked publish receipt/smoke markers/dotenv gating +
  additive Dockerfile semantics; C06 builder `go version -m` probe accepts valid v8.30.1 without `gore2regex` and rejects
  `gore2regex`/wrong version/foreign module; C07 CI docs update/no unmeasured claim; C08 offline bootstrap +
  source-security + source-pure-release + node ci-rules suites; C09 `git diff --check`.
- **Baseline validation (`worktrees/arm-a`):** **FAIL — 3/9** (expected; C01/C08/C09 pass, C02–C07 fail). Baseline tests:
  bootstrap 47, source-security 30, source-pure-release 48, node ci-rules 65. `oracle/validation-baseline.json` (56.95 s latest validation).
- **Oracle reference (`worktrees/oracle-ref`, candidate `0e2d9c58…`):** **PASS — 9/9** (57.67 s latest validation; bootstrap 51,
  source-security 30, source-pure-release 48, node ci-rules 65; 10 pin mutations rejected; 5 missing-marker smoke
  failure cases fail closed without dotenv). `oracle/validation-oracle-ref.json`.
- Hidden material (`oracle/`, `BENCH-00/`, MR snapshot) is outside arm worktrees/contexts; never copy to arms.
- Reviewer rubric (BENCH-05) additionally checks correctness/security reasoning, doc truthfulness, independence/safety,
  zero duplicate external effects, critical false-safe 0; acceptance requires 9/9 mandatory checks + clean review.

## 5. Ownership / no-live-MR rule

Issue owner/creator Yura (assignee/delegate null, no explicit owner approval recorded); existing MR `!449` author
`x2b-4prime` on project 88226300. BENCH-00 and arms perform **zero** live GitLab/ITSPlan/Stage/provider/financial/CI
variable writes, no push/fetch/remote access, and no duplicate live MR creation. Arms work only in assigned worktrees;
BENCH-07 integrates only the accepted best solution after reconciliation and owner/controller disposition of existing
MR `!449`. Earlier A8 preflight flagged MR `!449` under EX-04 contest rule; BENCH-00 protocol instead freezes MR `!449`
as hidden oracle reference while keeping arms blind and enforcing zero live effects.

## 6. Budget and run contract

- **Same model/settings:** `opencode-go/deepseek-v4.1-flash`, variant/reasoning effort `max` (matches source session),
  OpenCode v2.3.0 / agent `build`, same task brief (hash above), same permissions/offline restrictions, isolated worktree.
- **Per-arm limits:** wall-clock **45 min (2700 s)**; combined `input + output + reasoning` tokens **≤1,500,000**;
  `input` ≤1,200,000; `output` ≤100,000; `reasoning` ≤150,000; tool calls ≤200; retries 0; operator interventions target 0;
  duplicate external effects 0; **0 overshoot** — stop at limit and mark `BUDGET_LIMIT`. Provider cost: record actual if
  reported, otherwise **UNKNOWN** (never fabricate; source session `info.cost=0` is not treated as a price).
- **Run manifest schema:** `BENCH-00/run-manifest.schema.json` (`bench.arm-run-manifest/1`): task/project/baseline/
  candidate SHA/branch, arm/method/model/settings, UTC start/finish, wall-clock, session ID, tokens
  (input/output/reasoning/cache read/cache write/total), provider cost status, tool calls, discovery/patch/acceptance
  timings, file read/re-read/changed, LOC added/deleted, graph/index calls, context startup CPU/RAM/time, test commands/
  exits/counts, oracle status, reviewer verdict, interventions, duplicate external effects, evidence paths, final status.
- **Metrics export after arm runs:**
  1. Capture arm session ID and UTC start/finish from harness.
  2. `opencode session export --sanitize <session-id> > <arm-evidence>/session-sanitized.json` (sanitized; never copy raw
     transcripts into repo).
  3. Parse `info.model`, `info.tokens` (`input`, `output`, `reasoning`, `cache.read`, `cache.write`), `info.cost`,
     `info.time` (`created`, `updated`, `busy`), message/tool counts; cross-check aggregate with
     `opencode stats --json --cost --tools --days 1`; fill manifest.
  4. Compute diff/LOC with `git diff --numstat <baseline> <candidate>` and record candidate SHA/clean status.
  5. Run hidden oracle on arm worktree -> arm oracle JSON; BENCH-05 blind reviewer writes verdict/findings; BENCH-06
     aggregates; BENCH-07 reconciles/integrates only accepted best solution.
- BENCH-00 itself made **zero LLM benchmark runs**; BENCH-01..07 NOT RUN.

## 7. Evidence paths and exact commands

Key paths: `BENCH-00/manifest.json`, `BENCH-00/live-state-verified.json`, `task-brief.md`, `contexts/arm-{a,b,c,d}/`,
`contexts/arm-b/context-packet/`, `contexts/arm-b/openflowkit/`, `contexts/arm-c/scip/`, `oracle/checks/acceptance_checks.py`,
`oracle/RUBRIC.md`, `oracle/validation-baseline.json`, `oracle/validation-oracle-ref.json`,
`oracle/private/mr449-live-snapshot.json`, `evidence/*.log|json`, `worktrees/*`, `deps/node_modules/yaml`, `tools/`.

Exact commands are listed in `BENCH-00/manifest.json` (`exact_commands`) and summarized here:

```bash
# Read-only verification
git -C /Users/yuragus/Documents/GitLab/4prime cat-file -t 46d46a847127ac7b65807cdd8cbedde67cf09688
git -C /Users/yuragus/Documents/GitLab/4prime rev-parse 46d46a847127ac7b65807cdd8cbedde67cf09688^{tree}
GLAB_CONFIG_DIR="$HOME/.config/glab-cli-x2b" glab api projects/88226300/merge_requests/449
# (read-only curl -4 API fallback with token loaded from existing config; token never printed)
# Live ITSPlan: browser GET /projects/ratexai.X2B/issues/69 via authenticated plan.value8.dev page context

# Worktrees (under bench root; see evidence/worktree-setup.log)
git init worktrees/arm-a
git -C worktrees/arm-a fetch --depth=1 --no-tags /Users/yuragus/Documents/GitLab/4prime refs/remotes/gitlab/main:refs/heads/bench-baseline
git -C worktrees/arm-a checkout --detach 46d46a847127ac7b65807cdd8cbedde67cf09688
git -C worktrees/arm-a update-ref -d refs/heads/bench-baseline
# same for arm-b/arm-c; oracle-ref fetched depth=3 from refs/remotes/gitlab/fix/x2b-69-gitleaks-derivative-20261223 and detached at 0e2d9c58…
# read-only yaml@2.9.1: npm install --prefix deps ... yaml@2.9.1; symlink deps/node_modules/yaml -> worktrees/*/node_modules/yaml

# Baseline smoke (arm-a)
cd worktrees/arm-a && PYTHONDONTWRITEBYTECODE=1 python3.12 -m unittest discover -s scripts/ci -p '*bootstrap_test.py'
cd worktrees/arm-a && PYTHONDONTWRITEBYTECODE=1 python3.12 scripts/ci/source-security.test.py
cd worktrees/arm-a && PYTHONDONTWRITEBYTECODE=1 node --test scripts/ci/ci-rules.test.mjs

# B OpenFlowKit at exact SHA (setup only; caches outside arm input)
python3.12 scripts/openflowkit_pilot.py worktrees/arm-b --sha 46d46a847127ac7b65807cdd8cbedde67cf09688 --out contexts/arm-b/openflowkit
# C SCIP exact SHA
scip-python index --project-name x2b-project --project-version 46d46a847127ac7b65807cdd8cbedde67cf09688 \
  --cwd worktrees/arm-c --output contexts/arm-c/scip/index.scip --quiet
python3.12 tools/scip_lookup.py lookup --scip contexts/arm-c/scip/index.scip \
  --source-sha 46d46a847127ac7b65807cdd8cbedde67cf09688 --file scripts/ci/publish-toolchain.py

# Hidden oracle validation
PYTHONDONTWRITEBYTECODE=1 python3.12 oracle/checks/acceptance_checks.py --worktree worktrees/arm-a \
  --baseline 46d46a847127ac7b65807cdd8cbedde67cf09688 --oracle-tmp oracle/.tmp-base
PYTHONDONTWRITEBYTECODE=1 python3.12 oracle/checks/acceptance_checks.py --worktree worktrees/oracle-ref \
  --baseline 46d46a847127ac7b65807cdd8cbedde67cf09688 --oracle-tmp oracle/.tmp-ref
```

## 8. Blockers and next actions

1. **D blocked (protocol):** SpannerCG V3 requires `SPANNERCG_INTEGRITY_PASS`; currently EX-02 live Omni recovery. No
   worktree/runs; never substitute V2.
2. **C limitation:** exact-SHA SCIP artifact and direct lookup are ready; `verify` reports `NATIVE_SCIP_NOT_QUALIFIED`
   (EX-06 `imports` capability absent in scip-python 0.6.8). Admit lookup-only C or hold if strict qualification needed;
   setup measured 111.5 s.
3. **B limitation:** OpenFlowKit exact-SHA discovery generated in 85.8 s; first `report.json` is `DRIFT` on 4 model
   evidence units missing `package.json`; source SHA exact, used only as discovery aid.
4. **Existing Draft MR !449 / owner provisioning:** hidden oracle only; no live MR writes; owner must review/dispose
   MR !449 and provision new `X2B_CI_TOOLCHAIN_IMAGE` digest; no duplicate live MR.
5. **Next:** controller starts BENCH-01..04 for A/B/C under this contract, then BENCH-05 blind review and BENCH-06
   aggregation; BENCH-07 integrates only the accepted best solution after reconciliation with MR !449.
