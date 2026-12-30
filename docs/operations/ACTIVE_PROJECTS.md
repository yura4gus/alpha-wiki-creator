# Active Projects

Existing projects and programs only; do not create new test projects or duplicate product backlogs. Verify branches, SHAs, MRs and issue availability live at startup.

| Project | Repositories / projects | Verified baseline (2026-12-23) | Active goals / backlog source |
|---|---|---|---|
| **Alpha-Wiki Creator** | `yura4gus/alpha-wiki-creator`; local `/Users/yuragus/Documents/GitLab/alpha-wiki-creator` | `v0.8.2` release; local main contains V4/V5 + V6 + V7 through `92b6f63` + docs (verify live HEAD; ahead of local `origin/main` `9815492`, not pushed); clean; architecture debt **0**; final independent verdict `NOT_QUALIFIED / INSUFFICIENT_EVIDENCE`; release admission **NOT GRANTED** | Operational readiness docs and backlog in [`ENGINEERING_BACKLOG.md`](ENGINEERING_BACKLOG.md) Track H/I (incl. V6/V7); roadmap §33–34 including §34.14–34.16; governance architecture in `docs/architecture/{AD,V6,V7}-*.md`, `architecture/`, `database/alphadev/`, `release/`, `governance/`, `docs/operations/evidence/v7/`, `docs/operations/evidence/imac-execution-node-de-20261225/, `docs/architecture/V7-A11-DISTRIBUTED-EXECUTION-QUALIFICATION.md``, `tools/`, `console/`, `alphadev.yaml` |
| **X2B** | `x2b-group/x2b-project` project `88226300`; MR !449 (closed, not merged, 2026-12-25); open MR !543; issue `X2B-69` Done; `X2B-129` FBO-C open parent for S10-17 | Local shared checkout `/Users/yuragus/Documents/GitLab/4prime` = `37b5c7718` clean (do not modify); local `gitlab/main` = `01be96cf2`; prior deployed Stage product source `49a2b222` (read-only historical); live X-Plan board snapshot 2026-12-30: 64 issues (Backlog 5, Todo 8, In Progress 13, Done 38), `X2B-69` id 637 Done 2026-12-25; GitLab open issues 3 (iids 14, 10, 2), open MR !543 | X2B FBO/V46; selected bounded task S10-17 tenant-scoped issuance order readback (baseline `37b5c7718`); X2B CI/CD; no duplicate MR; owner review/provisioning required; see `docs/operations/evidence/v8-closure-20261230/` |
| **4Prime** | `4prime-app` (`88405238`), `4prime-design-system` (`88405273`), `4prime-site` (`90487606`) | Verified main SHAs by A4/evidence: app `65a5fb24575fae3d6eabbe26d5a1b45500edfbc6`; design system `5be006b4bf33d3e6a63bbac05b44420218f16fd8`; site `6fa923cd4c36bcc766fcadddf0bb7a7b8ef40ef1` (local site checkout not found); local staging app checkout behind at `4001e1b6`; design-system dirty with pre-existing deleted `dist/` files; MR !25 candidate `a6d4bbf…` evidence-only, pipeline `3238884646` success; live remote state `UNKNOWN`; no 4Prime ITSPlan project | Review/accept MR !25 (`docs/CARDS_FLOW_MIGRATION.md` fallback issue `4PRIME-BACKLOG-CARDSFLOW-LAYOUT`); product backlog scope: onboarding/navigation, design-system reuse, RU/EN parity, API contracts, browser QA; do not claim financial integration status without runtime evidence |
| **AI Infrastructure Platform** | Backlog/project not yet inventoried in this repo session | Unverified; inspect existing ITSPlan/GitLab/project registry at startup; do not invent URL/project | AI Hardware V3, CMS, SEO, configurator backlog as applicable |

## X2B engineering context paths

The owner-provided X2B context paths were not found by bounded local search on 2026-12-23:

- `$W/proposals/track-r/FBO_ENGINEERING_EXECUTION_CONTEXT_20261223.md`
- `$W/xplan/board-after-engineering-context-sync.json`

Resolve `$W` from the active X2B operator workspace and record the actual path in this file during startup. Do not create a duplicate backlog for running product agents; Alpha-Wiki manages/synchronizes existing tasks.

## Current issue-selection constraints

- **X2B-69 (2026-12-30 readback):** X-Plan board shows `X2B-69` id 637 in Done (completed 2026-12-25); GitLab MR `!449` is **closed** (not merged; closed 2026-12-25T09:17:48Z; pipeline `3238237214` success). Prior open-draft conflict EX-04 is resolved; no duplicate MR created. If rework is required, owner must authorize a distinct bounded issue/MR. Verified snapshot: `docs/operations/evidence/v8-closure-20261230/xplan-x2b-snapshot-20261230.json`.
- **4Prime**: no ITSPlan project/issue exists in the accessible workspace and 0 open GitLab issues; historical MR `!25` is a docs-backlog fallback, not an ITSPlan-accepted issue. Owner must create/expose the 4Prime ITSPlan project and bounded issues before claiming “real ITSPlan issue” acceptance.
- **ITSPlan/X-Plan programmatic access (2026-12-30 verified):** API 2.2.0 via `x-api-key` using existing macOS Keychain credential (`service=dev.value8.plan.4prime`, account `itsaplan`; never print token); `GET /projects` returns `ratexai.{DB,H2REC,TD,X2B}`; 4Prime project absent; X2B board 64 issues; 4Prime project mapping needs owner confirmation. **Write/custom-field/webhook/Git/agent-run actions still require explicit owner authorization**; no writes performed. Evidence `docs/operations/evidence/v8-closure-20261230/xplan-auth-verified.json` and reconciliation report.
- **Production/financial restriction**: no financial production runtime changes or operations during qualification; no production/stage deploy without required owner approval.


## AlphaDev V1 connected-project naming

Final product architecture names the engineering platform **AlphaDev** (existing repository remains
`alpha-wiki-creator`). Connected target projects in the final specification: **X2B**, **4Prime**,
**AlphaDev**, **AI Infrastructure**. X-Plan is the operator control plane; AlphaDev Analytics is the
P1 analytics interface. No duplicate backlogs or task managers are created.
