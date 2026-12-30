# V6-A09 — X-Plan Operational Integration (Read-Only Reconciliation & Authorization-Safe Sync)

- **Task:** AlphaDev V6 `V6-A09` — X-Plan Operational Integration (AW-04/AW-09/AD-G1 reconciliation context)
- **Status:** `LOCAL_PASS / LIVE_READ_ONLY_VERIFIED / WRITES_BLOCKED`
- **Base / branch:** `5e779c62327ca91f290ea2e43f6b77c1a6c14ee4` on isolated branch `codex/v6-a09-xplan-20261224`
- **Scope:** read-only live X-Plan/GitLab verification using existing approved credentials; X2B-69/MR !449 reconciliation; 4Prime owner-mapping blocker; new read-only reconciliation tool, JSON Schema contract, fixtures and unit tests; Factory task-binding compatibility fragment; sanitized evidence.
- **No external writes:** only GET requests were issued to `plan-api.value8.dev` and GitLab. No POST/PATCH/PUT/DELETE, no task/issue/MR/board mutation, no duplicate task/MR, no Stage/production change. Credentials were never printed, logged or copied into evidence/report.
- **Owned new files:** `tools/xplan_reconcile.py`, `contracts/xplan-sync.schema.json`, `tests/unit/test_xplan_reconcile.py`, `tests/fixtures/xplan_reconcile/*.json`, `docs/architecture/V6-A09-XPLAN-OPERATIONAL.md`. No existing repository files were modified.

## 1. Live X-Plan authentication and read-only readback

| Check (2026-12-24 UTC) | Result |
|---|---|
| Keychain credential `service=dev.value8.plan.4prime`, `account=itsaplan` | Present (`returncode=0`); value never read into evidence/report |
| `GET /settings/version` | `200`, API `1.15.0` |
| `GET /docs/json` | `200`, OpenAPI `3.0.3`, `info.version=1.15.0`, **450 paths**; live bytes SHA-256 `1c6af902…` |
| `GET /projects` | `200`, 4 projects: `ratexai.DB`, `ratexai.H2REC`, `ratexai.TD`, `ratexai.X2B`; **no 4Prime project** |
| `GET /projects/ratexai.X2B` | `200`; 5 columns (Backlog 6, Todo 7, In Progress 8, Done 9, Canceled 10), 20 labels, **0 custom fields** |
| `GET /projects/ratexai.X2B/issues/board` | `200`, **64 issues**; sanitized snapshot SHA-256 `f8f99cf5…` |
| X2B-69 live issue | `id=637`, `identifier=X2B-69`, `projectId=2`, `columnId=7` (`Todo`/`unstarted`), `updatedAt=2026-11-20T23:09:07.414Z`; type/assignee/delegate null; labels/fieldValues/links/development/checklists/subtasks empty |
| `GET /projects/ratexai.X2B/custom-fields` | `200 []` (0) |
| `GET /projects/ratexai.X2B/webhooks` | `200 []` (0) |
| `GET /projects/ratexai.X2B/settings/git` | `200`, `enabled=false`, `repositories=[]` (0) |
| `GET /projects/ratexai.X2B/agent-runs/queue` | `200`, `total=0`, items 0 |
| `GET /issues/637/agent-runs` | `200`, items 0 |
| `GET /projects/ratexai.X2B/initiatives`; `/cycles` | `200`, total 0; `[]` (0) |

**Auth reconciliation:** live authenticated read-only API access works through the existing macOS Keychain credential. Historical `GET /docs` HTTP 401 was the unauthenticated probe, not proof that read API access is impossible; `AW-04`/`READINESS_GATES` text was not edited here (shared docs owned elsewhere). **Write/reconciliation execution authorization remains absent and was not attempted.** The API key is owner-level with no documented read-only scopes; read-only `tools/xplan_reconcile.py` uses snapshots/JSON only and has no network import or call path. Tracked docs should distinguish `READ_AUTH_AVAILABLE_VIA_KEYCHAIN` from `WRITE_AUTH_NOT_GRANTED`.

Evidence: `v6-a09-xplan-evidence-20261224/xplan-live-auth-readonly.json`, `xplan-snapshot-probe.json`, `xplan-live-snapshot-20261224.json`; prior audit evidence `alphadev-a07-1-xplan-audit-20261223/{REPORT.md,capability-matrix.json}`.

## 2. X2B-69 vs MR !449 reconciliation (unresolved)

Live GitLab read-only probe (`~/.config/glab-cli-x2b`; token not logged; 2026-12-24T11:17:40Z):

| Field | Value |
|---|---|
| Project | `x2b-group/x2b-project` (`88226300`) |
| MR `!449` | `state=opened`, `draft=true`, source `fix/x2b-69-gitleaks-derivative-20261223` → `main` |
| Head SHA | `0e2d9c5880893287169c7056af706976309dd437` |
| Pipeline | `3238237214` `success`, same SHA |
| Updated | `2026-12-23T10:18:07.983Z`; `has_conflicts=false`, `merge_status=unchecked` |
| Open MRs in project | 7 (includes `!449` and `!429` head `3eb6be4e51b6a5ece469f28116cfc82d1279d0c0`) |
| 4Prime app open issues | 0 (`projects/88405238/issues?state=opened`) |

**State:** `SKIP_CONFLICT` / `EX-04` remains unresolved. X2B-69 is a real current Todo issue already covered by an in-flight open Draft MR `!449`; creating another task, implementation or MR would duplicate work. The X-Plan card has no native MR/development link (`development=[]`; Git integration disabled), so the card cannot show `!449` natively. No duplicate task/MR and no X-Plan write was made.

**Owner action:** review/dispose MR `!449` (`0e2d9c58…`, pipeline `3238237214` green) against X2B-69; if accepted, provision `X2B_CI_TOOLCHAIN_IMAGE` digest and authorize the protected merge path; if rework/supersede is wanted, authorize a distinct bounded issue/branch. Do not apply an unsafe X-Plan PATCH.

## 3. 4Prime missing X-Plan project (owner mapping required)

Live `/projects` exposes only `ratexai.{DB,H2REC,TD,X2B}`; `4prime-app` has 0 open GitLab issues; prior A07.1/A8 audit also found 0 4Prime X-Plan projects. No project/issue was created.

Precise owner decision needed (not created, not confirmed):

| Field | Needed owner mapping |
|---|---|
| Workspace/team | Existing workspace `ratexai` / team `RateXAI Labs` (`team id=1`, verify in owner UI) |
| Proposed project key | `4PRIME` (owner-confirmed) |
| Proposed project ref | `ratexai.4PRIME` (owner-confirmed) |
| Required columns | Backlog/Todo/In Progress/Done/Canceled (or owner-approved mapping); acceptance stays explicit evidence, not Done |
| Repositories | `4prime-app` (`88405238`), `4prime-design-system` (`88405273`), `4prime-site` (`90487606`) |
| Bounded issues | Owner creates/exposes issues for MR `!25` / `4PRIME-BACKLOG-CARDSFLOW-LAYOUT` scope; no duplicate backlog |

Until owner mapping exists, 4Prime remains `EX-02 / BLOCK` for "real ITSPlan-backed acceptance"; the historical docs fallback (`!25`) is not an ITSPlan-accepted issue.

## 4. Native X-Plan capability reconciliation and binding gaps

Verified against A07.1 audit (AD-G1 PASS audit) and live readback:

| Domain | Audit / live status | Gap for Factory execution bound to native task IDs |
|---|---|---|
| Projects/teams/workspaces | Supported; workspace `ratexai`, team `RateXAI Labs`, 4 projects | 4Prime project absent; owner mapping needed |
| Tasks/issues/columns/types/labels | Supported; 5 columns, 20 labels, X2B-69 id 637 Todo | No native `READY/IN_REVIEW/VERIFIED/ACCEPTED/BLOCKED`; X2B-69 has no type/labels/assignee/delegate |
| Custom fields | API available (12 types); X2B has **0 configured** | No native execution session, engineering flow, MR/CI URL, acceptance verdict/receipt, Alpha-Wiki link or next-action field; requires owner-approved field schema/writes |
| Agent runs / execution sessions | Native agent-run API available; X2B queue 0, X2B-69 runs 0, 10 external Grok agents exist | AlphaDev/Factory agent/model identity not provisioned as native agent/delegate; no native binding id field; external run/session must be stored in approved custom field/comment or registered agent-run after owner approval |
| Development/source links (GitLab MR/CI) | API supports development items; **blocked config**: `settings/git.enabled=false`, 0 repositories/connections, `development=[]` | Native MR/CI card unavailable until owner connects GitLab `x2b-group/x2b-project` (`88226300`); interim evidence refs/URLs require owner-approved field/comment |
| Webhooks | API + 11 event types exist; X2B **0 configured**; signature header/algorithm UNKNOWN | Polling/snapshots remain the read path; no webhook consumer/signature verification until owner test |
| Actions/extensions | Schema hooks/actions CRUD; X2B 0 actions; loaded extensions/license UNKNOWN; Pro banner | Do not depend on extension card UI |
| Source docs/checklists/links/comments/attachments | Supported; X2B-69 all empty | Usable after owner-approved writes; no Alpha-Wiki-specific native field |
| MCP | Endpoint exists; GET 405; POST not probed | UNKNOWN; not required for this contract |

## 5. Read-only/idempotent reconciliation contract (V6-A09)

Implemented in `tools/xplan_reconcile.py` (`alphadev.xplan-reconciliation/1`) and `contracts/xplan-sync.schema.json` (plus `alphadev.xplan-native-binding/1`):

- **Inputs:** read-only snapshot JSON (`issues` list, raw board list, single issue or `agent-factory.xplan-snapshot/1` shape; columns as list or semantic map) and local AlphaDev binding/evidence records (including Factory-bound document input). No live API calls are made by the tool.
- **Mapping:** native issue → deterministic AlphaDev `task_id` (`x2b-69`, same normalization as `agent_factory.xplan.task_id_for`) and `workflow_id` (`task-x2b-69`), carrying `run_id`, `session_id`, `evidence_refs`, optional `candidate_sha`; unmatched snapshot issues are counted (`unmapped_native_count`), never created.
- **Idempotency / no duplicate task:** exact duplicate bindings are deduplicated (`bindings_deduplicated`); conflicting bindings for the same native issue/task, duplicate snapshot issues or revision mismatch yield `SKIP_CONFLICT` with no plan/write; missing issue yields `UNKNOWN` and no creation path exists; deterministic `receipt_id` excludes `generated_at`.
- **Board Done ≠ accepted:** acceptance is `ACCEPTED` only with explicit fields: `verdict=ACCEPT`, `accepted_by`, `accepted_at`, exact `git_sha` (40-hex), `required_delivery_level` 1–6, `verified_delivery_level ≥ required`, `review.verdict=ACCEPT`, `review.git_sha == git_sha`, `review.evidence_ref`, non-empty `evidence_refs`. A native `Done` column without these remains `acceptance.status=NOT_ACCEPTED`, `board_done_without_acceptance=true`, decision `GATE_PENDING`; a valid acceptance is still separate from the board column.
- **Diff decisions:** `NO_CHANGE`, `PROPOSE`, `GATE_PENDING`, `NEEDS_OWNER`, `REWORK` via existing `tools/xplan_dry_run.plan_transition` (unchanged; loaded read-only with a click shim only when `click` is absent); `SKIP_CONFLICT` on manual revision/duplicate conflict; `STALE_SHA` when `candidate_sha`/`event.git_sha`/`review.git_sha` do not match acceptance SHA; `UNKNOWN` when snapshot/binding/column data is missing.
- **Authorization-safe planned writes:** default output has `planned_writes=[]` and `planned_write=null` even for `PROPOSE`. Only explicit `--authorize-planned-writes` emits dry-run payloads (`dry_run=true`, `executed=false`, `network=false`, `method=PATCH`, `path=/issues/<numeric id>`, body `{"columnId": target}`, expected `updatedAt`/`columnId` preconditions, authorization audit fields). No `POST`/create path, no network module import, no execution path; schema enforces `writes_performed=false`, `network_used=false`, `live_calls_performed=false`.
- **CLI:**
  ```bash
  python3 -m tools.xplan_reconcile reconcile <snapshot.json> --bindings <bindings.json> \
      [--authorize-planned-writes --authorized-by <owner>] [--out <file>]
  python3 -m tools.xplan_reconcile bind <snapshot.json> --identifier X2B-69 \
      [--run-id ...] [--session-id ...] [--evidence-ref ...]
  ```

## 6. Factory task-binding compatibility (A08/adapters)

`tools/xplan_reconcile.py bind` / `make_native_binding()` emits `alphadev.xplan-native-binding/1` containing:

- `project`, `native` (`issue_id`, `identifier`, `updated_at`, `column_id`, `column_name`, `board_status`, `board_done`);
- `alphadev` (`task_id`, `workflow_id`, `run_id`, `session_id`, `evidence_refs`);
- `factory_task_spec_fragment`: only `{task_id, xplan: {binding, observed}}`, where `binding.issue`, `binding.columns` (`BACKLOG/TODO/IN_PROGRESS/DONE/CANCELED/REWORK`), `run_id`, `required_delivery_level`, `worker` and `observed` match the existing `agent_factory.xplan`/`TaskSpec.xplan` shape;
- `approved_by` (null unless supplied in snapshot), `read_only=true`, `writes_performed=false`, `network_used=false`.

A08/adapters can merge `factory_task_spec_fragment` into a `TaskSpec` (without editing `factory/src/agent_factory/xplan.py`), or pass Factory-bound JSON directly as `--bindings` input to `reconcile` (tested). `approved_by` remains null for X2B-69; no unapproved task was submitted.

## 7. Verification and evidence

- `python3 -m unittest tests.unit.test_xplan_reconcile -q` → **9 tests OK** (mapping/idempotency/dedupe; Factory fragment; Factory-bound input; board Done≠accepted incl. incomplete fields; STALE_SHA; SKIP_CONFLICT/UNKNOWN; authorized dry-run payload; existing planner reuse; no-network/no-default-write incl. CLI subprocess).
- Test schema validator checks both dict outputs and fixtures against `contracts/xplan-sync.schema.json`; network targets (`socket.socket`, `urllib.request.urlopen`) patched to fail if touched; source has no network module imports; CLI run proves no filesystem writes unless `--out`.
- Existing `tests/unit/test_xplan_dry_run.py` was not modified/run here (system Python lacks `pytest`/`click`); `tools/xplan_dry_run.py` is unchanged and its planner is invoked lazily.
- Live reconciliation of sanitized 64-issue snapshot with X2B-69 binding (`run_id=v6-a09-xplan-20261224`, candidate SHA `0e2d9c58…`): receipt `xrec-d4147c716396e2e8`, `NO_CHANGE`, `acceptance=NOT_ACCEPTED`, `planned_write_count=0`, `writes_performed=false`, `network_used=false`; authorized flag run still produced `planned_writes=[]` because no transition/acceptance exists.
- Sanitized evidence directory: `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v6-a09-xplan-evidence-20261224/`
  - `xplan-live-auth-readonly.json`, `xplan-snapshot-probe.json`, `xplan-live-snapshot-20261224.json`
  - `gitlab-live-readonly.json`, `owner-blockers-20261224.json`
  - `xplan-live-bindings-X2B-69.json`, `xplan-native-binding-X2B-69.json`
  - `xplan-reconciliation-live-X2B-69.json`, `xplan-reconciliation-live-X2B-69-authorized-flag.json`
  - `evidence-manifest.json` (SHA-256 list; no tokens/cookies/secrets)
- Unit-test output saved as `unit-test-output.txt`; no live tokens in any evidence file.

## 8. Blockers / gaps / follow-up owners

| ID | Status | Owner action |
|---|---|---|
| `EX-04` X2B-69 vs MR `!449` | **BLOCK / unresolved** | Review/dispose `!449`; provision digest or assign distinct issue; no duplicate task/MR |
| `EX-02` 4Prime X-Plan project absent | **BLOCK / NEEDS_OWNER** | Confirm/create `ratexai.4PRIME` (or owner mapping) with bounded issues; no creation before auth |
| Write/reconciliation execution auth | **BLOCKED_FOR_WRITES** | Read auth works via Keychain; any write/custom-field/webhook/Git config requires explicit owner GO and separate executor; this tool never executes |
| Native evidence fields | **GAP** | Owner approves custom fields (`engineering_flow`, `execution_session`, `assigned_agent`, `mr_url`, `ci_status/url`, `acceptance_verdict/receipt_url`, `knowledge_update_url`, `next_action`) and/or GitLab connection; A07.3/A07.4 follow-up |
| Module architecture registration | **GAP (ownership)** | Orchestrator/AD-01 should map `tools.xplan_reconcile` in `architecture/module-boundaries.json`; no existing shared file edited here |
| Shared docs status refresh | **PENDING (ownership)** | Controller should update `ACTIVE_PROJECTS.md`, `RUNTIME_REGISTRY.md`, `READINESS_GATES.md`, `ENGINEERING_BACKLOG.md` to note read-auth availability vs write block and V6-A09 contract; no existing file touched |
| Factory worker/runtime | **BLOCKED (EX-02)** | 0 pollers / Railway trial expired unchanged; A02/A08 own Factory files, no Factory edits here; live execution/agent-run binding not tested |
