# Active Projects

Existing projects and programs only; do not create new test projects or duplicate product backlogs. Verify branches, SHAs, MRs and issue availability live at startup.

| Project | Repositories / projects | Verified baseline (2026-12-23) | Active goals / backlog source |
|---|---|---|---|
| **Alpha-Wiki Creator** | `yura4gus/alpha-wiki-creator`; local `/Users/yuragus/Documents/GitLab/alpha-wiki-creator` | `v0.8.2` release; local main contains V4/V5 + V6 + V7 through `92b6f63` + docs (verify live HEAD; ahead of local `origin/main` `9815492`, not pushed); clean; architecture debt **0**; final independent verdict `NOT_QUALIFIED / INSUFFICIENT_EVIDENCE`; release admission **NOT GRANTED** | Operational readiness docs and backlog in [`ENGINEERING_BACKLOG.md`](ENGINEERING_BACKLOG.md) Track H/I (incl. V6/V7); roadmap §33–34 including §34.14–34.16; governance architecture in `docs/architecture/{AD,V6,V7}-*.md`, `architecture/`, `database/alphadev/`, `release/`, `governance/`, `docs/operations/evidence/v7/`, `docs/operations/evidence/imac-execution-node-de-20261225/, `docs/architecture/V7-A11-DISTRIBUTED-EXECUTION-QUALIFICATION.md``, `tools/`, `console/`, `alphadev.yaml` |
| **X2B** | `x2b-group/x2b-project` project `88226300`; MR `!429` SpannerCG V2/V3; MR `!449` X2B-69 CI toolchain; issue `X2B-69` | Observed local shared checkout `/Users/yuragus/Documents/GitLab/4prime` = `ce25f36d` (dirty, do not modify; behind prior verified live main `ecc47160` by 112 commits; local `gitlab/main` `46d46a84`); prior verified live/main evidence: MR !429 candidate `3eb6be4e5…` had conflicts + pipeline `3240302500` failed validate (4 unregistered V3 test files), MR !449 head `0e2d9c58…` pipeline `3238237214` success; X2B-69 `Todo`; live remote state `UNKNOWN` (no fetch) | X2B FBO/V46 (source context paths expected under `$W`, not found locally); X2B CI/CD X2B-69; Code Intelligence CG-01–CG-10; SQL governance profile/evidence; no duplicate MR for X2B-69; owner review/provisioning required |
| **4Prime** | `4prime-app` (`88405238`), `4prime-design-system` (`88405273`), `4prime-site` (`90487606`) | Verified main SHAs by A4/evidence: app `65a5fb24575fae3d6eabbe26d5a1b45500edfbc6`; design system `5be006b4bf33d3e6a63bbac05b44420218f16fd8`; site `6fa923cd4c36bcc766fcadddf0bb7a7b8ef40ef1` (local site checkout not found); local staging app checkout behind at `4001e1b6`; design-system dirty with pre-existing deleted `dist/` files; MR !25 candidate `a6d4bbf…` evidence-only, pipeline `3238884646` success; live remote state `UNKNOWN`; no 4Prime ITSPlan project | Review/accept MR !25 (`docs/CARDS_FLOW_MIGRATION.md` fallback issue `4PRIME-BACKLOG-CARDSFLOW-LAYOUT`); product backlog scope: onboarding/navigation, design-system reuse, RU/EN parity, API contracts, browser QA; do not claim financial integration status without runtime evidence |
| **AI Infrastructure Platform** | Backlog/project not yet inventoried in this repo session | Unverified; inspect existing ITSPlan/GitLab/project registry at startup; do not invent URL/project | AI Hardware V3, CMS, SEO, configurator backlog as applicable |

## X2B engineering context paths

The owner-provided X2B context paths were not found by bounded local search on 2026-12-23:

- `$W/proposals/track-r/FBO_ENGINEERING_EXECUTION_CONTEXT_20261223.md`
- `$W/xplan/board-after-engineering-context-sync.json`

Resolve `$W` from the active X2B operator workspace and record the actual path in this file during startup. Do not create a duplicate backlog for running product agents; Alpha-Wiki manages/synchronizes existing tasks.

## Current issue-selection constraints

- **X2B-69** is a real `Todo` issue with requirements for `scripts/ci/publish-toolchain.py`, `scripts/ci/check-builder.py`, and a new `X2B_CI_TOOLCHAIN_IMAGE` digest. It is already represented by open Draft MR `!449`; creating another implementation would duplicate work (EX-04 `STALE_OR_CONFLICT`). Owner must review MR `!449` and provision the digest or assign a distinct issue.
- **4Prime**: no ITSPlan project/issue exists in the accessible workspace and 0 open GitLab issues; historical MR `!25` is a docs-backlog fallback, not an ITSPlan-accepted issue. Owner must create/expose the 4Prime ITSPlan project and bounded issues before claiming “real ITSPlan issue” acceptance.
- **ITSPlan/X-Plan programmatic access:** read-only API verified via existing macOS Keychain credential (V6-A09, service `dev.value8.plan.4prime`, account `itsaplan`; never print token): API 1.15.0, OpenAPI 3.0.3, 450 paths, workspace `ratexai` projects `DB`, `H2REC`, `TD`, `X2B`; 4Prime project absent; X2B-69 id 637 Todo; **write/custom-field/webhook/Git/agent-run actions still require explicit owner authorization**; no writes performed. Treat readback as not write/reconciliation approval.
- **Production/financial restriction**: no financial production runtime changes or operations during qualification; no production/stage deploy without required owner approval.


## AlphaDev V1 connected-project naming

Final product architecture names the engineering platform **AlphaDev** (existing repository remains
`alpha-wiki-creator`). Connected target projects in the final specification: **X2B**, **4Prime**,
**AlphaDev**, **AI Infrastructure**. X-Plan is the operator control plane; AlphaDev Analytics is the
P1 analytics interface. No duplicate backlogs or task managers are created.
