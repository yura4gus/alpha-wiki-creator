# AD-07-UI — AlphaDev Governance Console View Model & Four-Screen UI (V4)

- **Task:** AD-07-UI (AlphaDev Analytics minimal read-only console, P1)
- **Owner:** AD-07 Product & Data Engineer
- **Status:** `IMPLEMENTED_LOCAL_PASS` (isolated worktree local implementation/tests only; **not** an AlphaDev Analytics or platform qualification result)
- **Branch:** `codex/v5-ad-07-ui-20261224`; **base:** `d15bc5b`
- **Scope:** deterministic read-only console view model (`alphadev.console-view-model/1`), stdlib-only renderer and loopback static server, dependency-free static UI (Overview/Code/Agents/Models, Shadcn-inspired tokens, Indigo primary, light/dark, compact desktop-first, progressive evidence drill-down), focused unit/integration tests, synthetic fixtures.
- **Non-scope / unchanged:** no existing dashboard/collector edits, no X-Plan/task/backlog/gate/evidence-index writes, no live network/API calls, no new service/database/broker/dependency, no scoring/ranking/leaderboard, no production claims.

## Files

| File | Role |
|---|---|
| `contracts/console-view-model.schema.json` | `alphadev.console-view-model/1` JSON Schema 2020-12 contract (measurement/provenance/drill-down envelope, four screens, governance blocks, states). |
| `scripts/alphadev_console.py` | Stdlib-only Python 3.15 CLI (`render`, `serve`) and loopback HTTP server. |
| `console/index.html` | Semantic static shell: four-screen nav, theme toggle, explicit loading/error status, sources panel, evidence `<dialog>` drawer, CSP meta; no inline JS/CSS or external URLs. |
| `console/app.js` | Vanilla JS fetch of `/api/view-model`; safe DOM construction (`textContent`, no HTML sinks), URL validation (`http/https` only), localStorage theme, hash navigation, progressive `<details>` disclosures, evidence drawer, explicit states. |
| `console/styles.css` | Shadcn-inspired CSS variables, Indigo primary (`#4f46e5`), light/dark tokens, compact desktop-first layout, responsive breakpoints, reduced-motion support. |
| `tests/unit/test_alphadev_console.py` | 13 stdlib `unittest` tests + minimal JSON Schema validator, CLI, HTTP server, security and static asset checks. |
| `tests/fixtures/console_ui/**` | Clearly labeled synthetic fixtures: analytics snapshot, coverage receipts A/B/NOT_RUN, quality receipt; no real telemetry. |
| `docs/architecture/AD-07-UI.md` | This report. |

## View model contract and states

`alphadev.console-view-model/1` top-level: `schema`, `dataset_label`, `as_of`, `state`, `connection`, `filters`, `sources`, `navigation`, `quality`, `overview`, `code`, `agents`, `models`, `notes`.

- **Inputs:** governance telemetry read model (`alphadev.governance-telemetry/1`, output of `tools/governance_data.py`), optional analytics snapshot (`alphadev-analytics.snapshot/v1`), optional coverage receipts (`alphadev.coverage-receipt/1`), optional quality receipts (`alpha-wiki.engineering-quality.v1`). Input SHA-256 digests, observed time, declared SHAs or explicit `UNKNOWN`, and computed freshness are recorded per source.
- **States:** measurement status `VALUE/PARTIAL/PASS/FAIL/UNKNOWN/NOT_RUN/NOT_APPLICABLE/STALE/BLOCKED/DISCONNECTED/INVALID`; screen/nav state `OK/PARTIAL/UNKNOWN/NOT_RUN/STALE/DISCONNECTED/INVALID`. `connection.status` is always `DISCONNECTED` (static read-only snapshot; no live APIs).
  - No inputs: screens `DISCONNECTED`, quality/coverage `NOT_RUN`, null values, no numeric zero fabricated.
  - Missing paths: source `MISSING`, dependent states `UNKNOWN`/`PARTIAL`; malformed/wrong-schema inputs: source `INVALID`, dependent states `INVALID`/`UNKNOWN`, exit code 1 (`render`) while still emitting the explicit view model.
  - Stale/wrong-SHA records: provenance freshness `STALE`, `candidate_match=false`, `current_pass_eligible=false`, gates `current_candidate_pass=false`; stale measurements are demoted to `STALE` with original status retained in notes/display; not current PASS credit.
- **Provenance/drill-down:** every measurement carries `provenance` (`source_ids`, `source_paths`, `evidence_refs`, `source_shas`, `candidate_shas`, observed time, normalized freshness, stale, candidate_match, digests, sha_status) and a `drilldown` with `summary` + references (`source_file`, `contract`, `canon`, `sha`, `rule`, `artifact`, `evidence`, `task`, `session`, `agent_run`, `model`, `commit`, `merge_request`, `pipeline`, `review`, `gate`, `record`). Entity rows carry the same provenance + drill-down pair.
- **No scoring fields:** schema and renderer do not emit `rank`, `ranking`, `score`, `quality_score`, `composite_score`, `overall_score`, `agent_score` or `leaderboard` keys; supplied source `rank`/`quality_score` (fixture) are stripped.

### Screen data mapping

| Screen | Blocks / data |
|---|---|
| **Overview** | Overview metrics, projects (telemetry + analytics union), cross-cutting quality (verdicts, Q01–Q15, critical gates, receipts), engineering health (data integrity, gate counts, SQL/architecture summaries), governance subsection (canons, contracts, SQL, architecture, continuity, independent acceptance, gates), agent execution, acceptance, blockers (failing/blocked gates, rejected results, grouped integrity issues, architecture ERROR findings, analytics unavailable sources), coverage summary, notes. |
| **Code** | Code activity metrics, repositories/commits with exact SHA + file/LOC/category breakdowns, API/event contracts registry (refs/revisions/consumers/lineage), SQL schema observations/migrations/drift, architecture & SOLID findings (SOLID qualitative `NOT_RUN`, no compliance %), test coverage (line/branch/function/changed-line/regression), CI/MR/evidence links. |
| **Agents** | Agent metrics, persistent rows keyed by AgentID (`agent_key`), RoleID, TeamID (`UNKNOWN` if unrecorded), current task/task class, runs/sessions, model profiles, Git branch/SHA (`UNKNOWN` if absent), context freshness + checkpoint/compaction (`UNKNOWN` if unrecorded), owned/consumed contracts (only when explicitly linked, otherwise `UNKNOWN`), project-scoped applicable canons, task-linked violations (`UNKNOWN` if unlinked), quality links by task/session id, evidence links. |
| **Models** | Model/usage/cost metrics (tokens input/output/reasoning/cache, provider cost vs `UNKNOWN`), provider/model/version/reasoning profile rows with roles/task classes, per-profile usage/cost/outcome/quality/first-pass/rework/context measurements explicitly `UNKNOWN` unless source attributes them (aggregate usage never reassigned), benchmark comparison datasets with `sufficient_evidence` gating (`n>=2` per arm, >=2 arms, non-insufficient quality/resource verdicts → `COMPARABLE`, else `INSUFFICIENT_EVIDENCE`), no ranking, cross-cutting quality block. |

### Coverage aggregation

- Governance telemetry coverage rows are shown as reported (preserve `VALUE/PARTIAL/UNKNOWN/NOT_RUN`, covered/total/percent, current vs non-current counts).
- Coverage receipts aggregate per project by **weighted counts** `percent = sum(covered)/sum(total)*100` (rounded 2dp), never by averaging percentages; partial/missing/not-run receipts make the row `PARTIAL`/`NOT_RUN` and never zero-filled. Regression flags derive from receipt `regression_flag` with `NOT_RUN`/missing preserved.

## CLI and server

```bash
python3 scripts/alphadev_console.py render \
  [--telemetry PATH] [--analytics PATH] \
  [--coverage-receipt PATH ...] [--quality-receipt PATH ...] \
  [--as-of ISO] [--max-age-seconds N] [--dataset-label TEXT] \
  [--output PATH]

python3 scripts/alphadev_console.py serve \
  --view-model PATH [--host 127.0.0.1|localhost|::1] [--port PORT] [--console-dir DIR]
```

- `render`: deterministic JSON (`sort_keys=True`, indent 2, no wall-clock timestamp; `as_of` from explicit flag/telemetry/observed inputs). Inputs and receipt flags are path-sorted, so argument order does not change bytes. Missing inputs are explicit states and exit 0; any provided invalid input exits 1 with the view model still emitted; usage/output/overwrite-source errors exit 2. Only `--output` is written, atomically (`.tmp` then replace); `--output` equal to an input path is refused.
- `serve`: binds loopback only (rejects `0.0.0.0`/non-loopback with exit 2), serves allowlisted static files `/`, `/index.html`, `/app.js`, `/styles.css` (Cache-Control `no-cache`) and `/api/view-model` (Cache-Control `no-store`), GET/HEAD only (other methods 405), `nosniff`/`X-Frame-Options`/`Referrer-Policy` + CSP headers, 404 for everything else, rejects encoded/raw traversal and encoded slashes/null bytes. No outbound network calls; no writes. `--view-model` accepts a JSON file or directory (`view-model.json` or exactly one JSON file).

## Backend tests, static checks and evidence

Run:

```bash
python3 -m unittest tests.unit.test_alphadev_console -q   # 13 tests PASS (LOCAL)
node --check console/app.js                               # PASS (syntax only)
python3 tools/governance_data.py tests/fixtures/governance_telemetry --as-of 2026-12-23T21:00:00Z --candidate-sha 1111111111111111111111111111111111111111 --json > /tmp/telemetry.json
python3 scripts/alphadev_console.py render --telemetry /tmp/telemetry.json \
  --analytics tests/fixtures/console_ui/analytics-snapshot.json \
  --coverage-receipt tests/fixtures/console_ui/coverage-receipt-a.json \
  --coverage-receipt tests/fixtures/console_ui/coverage-receipt-b.json \
  --quality-receipt tests/fixtures/console_ui/quality-receipt.json \
  --dataset-label "SYNTHETIC FIXTURE (not real project telemetry)" --output view-model.json
```

Tests cover: schema/field validation and mutation rejection; governance fixture states (`FAIL/BLOCKED/NOT_RUN/UNKNOWN/PASS`, PASS-with-null preserved); weighted coverage (19/30 = 63.33% not 70%; 5/10 = 50% not 66.67%; NOT_RUN receipt nulls); missing/invalid inputs (`DISCONNECTED`/`UNKNOWN`/`NOT_RUN`/`INVALID`, no fake zeros); stale/wrong-SHA preservation and demotion; analytics fixture code/agents/models with n=1 `INSUFFICIENT_EVIDENCE`, n=2 `COMPARABLE`, partial-zero preservation, rank/score stripping; quality receipt and missing-quality states; CLI determinism/exit codes/output-overwrite guard; HTTP server assets/API/404/405/HEAD/traversal/loopback-only checks via urllib + ephemeral port; CLI serve startup; static frontend contracts (four screens, theme toggle/localStorage, evidence dialog, CSP, no unsafe HTML sinks, relative fetch only, no demo constants, Indigo/dark tokens); secrets/outbound-network scan; `node --check`.

Evidence directory: `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v5-ad-07-ui-evidence-20261224/` contains:
- `fixture-governance-telemetry.json` — synthetic governance telemetry generated from `tests/fixtures/governance_telemetry` (`as_of=2026-12-23T21:00:00Z`, candidate `1111…`).
- `fixture-view-model.json` — synthetic repo fixture render, labeled `SYNTHETIC REPOSITORY FIXTURES - NOT REAL PROJECT TELEMETRY`.
- `real-source-view-model.json` — read-only integration from local real `snapshot-unfiltered.json` (`alphadev-analytics.snapshot/v1`) plus synthetic coverage/quality receipts; sanitized copy (local paths `$TMP`/`$HOME`, session IDs redacted) labeled `REAL LOCAL ANALYTICS SNAPSHOT (read-only) + SYNTHETIC RECEIPTS - NOT QUALIFICATION EVIDENCE`.
- `test-output.txt` — exact unittest/static/schema command results.
- `screenshot-overview-light.png`, `screenshot-overview-dark.png`, `screenshot-code-light.png`, `screenshot-agents-light.png`, `screenshot-models-light.png`, `screenshot-evidence-drawer.png` — local Chrome screenshots of the fixture view model served on `127.0.0.1:8777` (no external network; server stopped and tab closed after capture).
- `notes.md` — evidence summary, sanitization and limitations.

Browser QA: fixture view model rendered in connected local Chrome at desktop viewport (1848×846), DOM snapshot confirmed title/nav/screens, light/dark theme toggle and evidence drawer worked; screenshots captured. Mobile/responsive visual QA remains NOT_RUN.

## Gaps / follow-up integration points

- **Live connections:** X-Plan/ITSPlan, GitLab/GitHub, Railway, Temporal, Agent Factory and provider billing APIs remain `UNKNOWN`; the view model is a read-only snapshot renderer. No live filtering server; global filters are displayed from supplied snapshots only.
- **Attribution limits:** per-profile token/cost/quality attribution is `UNKNOWN` unless the analytics snapshot carries explicit per-profile data; agent→contract/canon/violation links are only marked `VALUE` when explicit identifiers match, otherwise `UNKNOWN` (never fabricated). TeamID, checkpoint and compaction are `UNKNOWN` unless present in source records.
- **Integration:** `scripts/alphadev_console.py` is a new `scripts.*` module not yet mapped in architecture/module policy or backlog/gates/evidence index; orchestrator must integrate docs/backlog/gates. Default `console/` path resolves from the script location; deployment must serve static assets from the repo console directory.
- **Fixtures:** all `tests/fixtures/console_ui/**` files are synthetic and must not be cited as real coverage/quality/analytics evidence. The real-source sample uses a local point-in-time snapshot (`snapshot-unfiltered.json`, 2026-12-23T20:06:10Z) with synthetic receipts appended; it demonstrates ingestion/bounds, not live freshness or project acceptance.
- **UI limits:** desktop-first; responsive breakpoints basic; no charts (intentional: tables/metric cards first, no decorative charts/artificial readiness percentages); browser visual QA was captured at desktop viewport only (mobile/small viewport screenshots not run).
- **Output size:** large snapshots are bounded (100 rows/category, reference/evidence caps); real snapshot view model is still multi-MB because every metric retains full provenance/drill-down; future read-model pagination or endpoint-split can be added if the API grows beyond local use.
