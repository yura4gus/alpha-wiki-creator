# AD-02-SOLID — Hexagonal Architecture & SOLID Governance (V5)

- **Task:** `AD-02-SOLID` V5 (Standards Engineer; extends the V4/V5 integrated foundation).
- **Branch:** `codex/v5-ad-02-solid-20261224`; **base commit:** `d15bc5b0407399d4ebbd8f1eb9821b9f9b983952`.
- **Status:** **`IMPLEMENTED_LOCAL_PASS`** for policy/schema/tool/tests/fixtures and local read-only probes. **No SOLID compliance percentage is computed; `solid_compliance_percentage` is always `null`.** The full repository probe is reported `FAIL` because the new tool module is not yet registered in the shared `architecture/module-boundaries.json` policy (exclusive ownership: not edited here).
- **Scope:** stdlib-only SOLID/engineering policy profiles, static architecture/SOLID composition checks, behavioral adapter contract suite runner, scoped exception lifecycle, measured adoption baseline ratchet, targeted tests/fixtures and this report.
- **Authority:** `docs/roadmap-execution.md` §34.12–34.13; `AGENTS.md` AlphaDev V1 contract and engineering governance canon. This is a local policy/tooling result, not an architecture compliance PASS, independent review, CI/stage/production acceptance or runtime qualification.

## 1. Artifacts

| Artifact | Purpose |
|---|---|
| `contracts/solid-engineering-policy.schema.json` | Versioned JSON Schema for policy, five profiles, adoption baseline, static check receipt and behavioral contract receipt. Forces `solid_compliance_percentage` to `null`. |
| `architecture/solid-policy.json` | Measured SOLID policy: `backend-hexagonal` default plus `frontend`, `library`, `infrastructure`, `documentation`; deterministic rules, qualitative review catalog, embedded legacy adoption baseline for the `library` profile. |
| `tools/solid_governance.py` | Stdlib-only Python 3.15 API/CLI; composes `tools.architecture_governance` and `tools.module_architecture`, adds focused Python AST checks and `ContractSuite` behavioral runner. |
| `tests/unit/test_solid_governance.py` | 21 targeted stdlib `unittest` tests (fixtures in temp git repos for exact SHA/ratchet/determinism). |
| `tests/fixtures/solid_governance/**` | Hexagonal pass/fail fixtures: valid, forbidden domain import, cycle, fat/split interfaces, registered/unregistered/incomplete adapters, compatible/incompatible behavioral adapters, module-boundary debt. |
| `docs/architecture/AD-02-SOLID.md` | This decision/traceability report. |

No existing file, `architecture/module-boundaries.json`, `architecture/dependency-baseline.json`, shared docs, backlog/gates/evidence index or Factory code was modified. No network, secrets, external writes, repository creation or X-Plan/Stage/DB writes were performed.

## 2. Policy model

- **Profiles (all five required):**
  - `backend-hexagonal` (default): `domain`, `application`, `ports`, `adapters`, `composition`; domain isolation, forbidden I/O imports/boundaries, cycle forbid, Python adapter/interface checks enabled.
  - `frontend`: TS/JS hex layers under `src/`; framework/platform isolation via `architecture_governance`; Python static adapter checks disabled with explicit rationale (frontend runner owns TS/JS contracts).
  - `library`: utility/monorepo profile matching tools (`application`), embedded Factory adapters (`adapters`) and scripts (`composition`) plus optional `src` hex layers; adapter checks enabled; carries the measured embedded legacy baseline for this repository.
  - `infrastructure`: ports/adapters/infrastructure/composition with provider isolation; adapter checks enabled.
  - `documentation`: docs/optional Python tooling only; no adapter contract; SOLID is mainly qualitative; no Python files yields `NOT_RUN`.
- **Principles covered:** `SRP`, `OCP`, `LSP`, `ISP`, `DIP` plus `DRY`, `KISS`, `YAGNI`, `SoC`, `HIGH_COHESION`, `LOW_COUPLING`. Every principle has a deterministic-scope statement and a qualitative-scope statement.
- **Explicit split:** each profile lists `deterministic_rules` (stable `rule_id`, principle, check family, blocking flag) and `qualitative_review_item_ids` referencing the 11-item `qualitative_review_items` catalog. Receipts return qualitative items separately with `status: REVIEW_REQUIRED`; they are never counted as PASS evidence.
- **No fabricated score:** policy, receipts, contract receipts and schema pin `solid_compliance_percentage: null` and `solid_compliance_claimed: false`; `validate_policy` rejects any non-null percentage or claimed flag.

## 3. Deterministic checks and reuse

`tools.solid_governance` does not duplicate existing validators; it composes them and maps their findings to SOLID principles:

| Rule family | Reused/added check | Principle mapping |
|---|---|---|
| `SOLID_DIP_LAYER_DEPENDENCY` | `architecture_governance` `FORBIDDEN_DEPENDENCY` (layer/allowed-dependency direction) | `DIP` |
| `SOLID_DIP_INFRASTRUCTURE_LEAK` | `architecture_governance` `FORBIDDEN_IMPORT`, `DOMAIN_IO_LEAK`, `DOMAIN_LAYER_LEAK` (domain isolation + infra import leakage) | `DIP` |
| `SOLID_SOC_FORBIDDEN_BOUNDARY` | `architecture_governance` `FORBIDDEN_BOUNDARY` | `SoC` |
| `SOLID_LOW_COUPLING_CYCLE` | `architecture_governance` `CIRCULAR_DEPENDENCY`/`CIRCULAR_LAYER_DEPENDENCY`; `module_architecture` `MODULE_CYCLE`/`CONTEXT_CYCLE` | `LOW_COUPLING` |
| `SOLID_SOC_UNMAPPED`, `SOLID_DIP_UNRESOLVED_IMPORT` | `architecture_governance` unmapped/ambiguous/unresolved/parse findings; `module_architecture` unmapped/ambiguous/unresolved/unresolved internal imports | `SoC`/`DIP` unresolved, never PASS |
| `SOLID_PROVENANCE_UNKNOWN` | `architecture_governance` SHA/state/no-source findings + exact Git provenance | `PROVENANCE`; dirty/non-git/no-source never PASS |
| `SOLID_SOC_MODULE_BOUNDARY`, `SOLID_PROVENANCE_BASELINE` | `module_architecture.check_repository` (bounded-context policy, layer violations, existing baseline ratchet) | `SoC`/`PROVENANCE` |
| `SOLID_ISP_FAT_INTERFACE` | Focused Python AST: Protocol/ABC interface classes in port layer; public method count compared with `thresholds.isp_max_port_methods` | `ISP` surface-size indicator |
| `SOLID_LSP_ADAPTER_PORT_METHODS` | Focused Python AST: adapter class inheriting a port must define every port method name | `LSP` partial (names only) |
| `SOLID_DIP_ADAPTER_REGISTRATION` | Focused Python AST: port-implementing adapter class must be referenced in composition-layer files | `DIP` |
| `SOLID_DIP_PORT_WITHOUT_ADAPTER` | Focused Python AST: port interface with no discovered adapter implementation | `DIP` unresolved |
| `SOLID_LSP_BEHAVIORAL_CONTRACT` | `ContractSuite` / `run_adapter_contracts` declared capabilities and behavioral cases; optional composition into `check_repository(contract_results=...)` | `LSP` / OCP regression signal |
| `SOLID_OCP_EXTENSION_ADAPTER` | Deterministic partial support via DIP/registration rules plus the extension fixture; OCP remains a qualitative review item | `OCP` partial |

### 3.1 Exceptions and adoption baseline

- Profile `exceptions` use the existing architecture exception shape validated by `architecture_governance.validate_profile`: `id`, `owner`, `reason`, `scope` (`path`, `rule`, optional `specifier`), `expires_at` (timezone-aware UTC), `approval_ref`. Validation reuses existing profile exception semantics.
- Only active, in-scope, approved exceptions suppress matching SOLID findings; suppressed findings are listed in `exceptions.suppressed_findings`. Expired exceptions leave findings active and set `exceptions_lifecycle=FAIL`; out-of-scope/unused active exceptions leave findings active and mark `exceptions_lifecycle=PARTIAL` (overall `FAIL` when the finding remains). Non-waivable architecture codes (unmapped/unresolved/provenance/parse) keep their `architecture_governance` non-waivable status.
- SOLID exceptions do **not** suppress `module_architecture` findings; bounded-context debt remains governed by the existing module policy digest/baseline.
- **Adoption baseline:** `check_repository` compares error findings against an explicit `--baseline` JSON or the policy-embedded `adoption_baseline` (profile-scoped; only `library` embedded today). Existing error debt remains visible with `baseline_status="baselined"`; new error keys or policy-digest/profile mismatches fail closed (`ratchet_ok=false`). Resolved baseline keys are reported. `python3 -m tools.solid_governance baseline` produces a baseline document; refresh is never automatic.

## 4. Behavioral adapter contract framework

`ContractSuite(name, port, required_capabilities=...)` registers named checks via `@suite.case("name")` or `register(name, fn)`. `run_contract_suite(suite, adapter)` verifies required callable capabilities and runs cases sorted by name; `run_adapter_contracts(suite, {"adapter": instance}, observed_at=..., source_sha=..., evidence_ref=...)` emits `alphadev.adapter-contract-receipt/v1` with deterministic per-adapter case results, findings (`rule=SOLID_LSP_BEHAVIORAL_CONTRACT`, `principle=LSP`, `path=adapter name`) and `solid_compliance_percentage=null`.

- Compatible fixture (`adapter_contracts/compatible_adapter.py`) passes roundtrip/overwrite/missing cases.
- Incompatible fixtures (`adapter_contracts/incompatible_adapter.py`): `LossyOrderRepository` accepts `save` but drops data (LSP/OCP regression), `GetOnlyRepository` lacks required `save` capability. Both fail.
- An empty suite reports `NOT_RUN`/`PARTIAL` with an unresolved finding, never PASS.
- The runner verifies only declared capabilities/cases on executed adapters; it cannot prove full LSP/OCP/SOLID semantics.

## 5. Receipts, CLI and API

- Receipt schema `alphadev.solid-engineering-receipt/v1` includes exact 40-hex `source_sha` (or explicit `UNKNOWN`), optional exact `baseline_sha`, UTC `observed_at`, `repository` provenance, `profile`, `policy_id`, `policy_digest_sha256`, deterministic `findings` (`rule`, `principle`, `path`, `message`, `severity`, `code`, `key`, `evidence_refs`, `baseline_status`, optional line/target/specifier/cycle/source), `baseline_comparison`, `exceptions`, `checks`, `architecture_validation` summary, nullable `module_architecture` summary, `adapter_contract` static/behavioral summaries, raw metrics, `qualitative_review_items`, `limitations`, `claims`. No host absolute paths, environment reads, credentials or network calls; temp tests assert repo paths do not appear.
- CLI: `python3 -m tools.solid_governance check --root . --profile <name> [--policy ...] [--baseline ...] [--baseline-sha ...] [--module-policy ...] [--module-baseline ...] [--observed-at ...] [--evidence-ref ...] [--format json|text] [--out PATH]`. Exit `0` PASS, `1` non-PASS/findings, `2` invalid policy/profile/input error. `--out` writes only the explicitly supplied path. Also `validate-policy`, `baseline`, `list-profiles`.
- API: `load_policy`, `validate_policy`, `policy_digest`, `check_repository`/`validate_repository`, `build_adoption_baseline`, `ContractSuite`, `run_contract_suite`, `run_adapter_contracts`, `receipt_to_json`, `main`.

## 6. Verification and measured probes

Run in this isolated worktree; full repository test suite was intentionally not run because `architecture/module-boundaries.json` is not yet updated for the new tool module.

```bash
python3 -m unittest tests.unit.test_solid_governance -q
python3 -m tools.solid_governance validate-policy --policy architecture/solid-policy.json
python3 -m json.tool contracts/solid-engineering-policy.schema.json >/dev/null
python3 -m json.tool architecture/solid-policy.json >/dev/null
python3 -m tools.solid_governance check --root . --profile library --observed-at 2026-12-24T00:00:00Z --baseline-sha <HEAD> --evidence-ref evidence:probe-architecture-only --out <evidence>/probe-architecture-only.json
python3 -m tools.solid_governance check --root . --profile library --module-policy architecture/module-boundaries.json --module-baseline architecture/dependency-baseline.json --observed-at 2026-12-24T00:00:00Z --baseline-sha <HEAD> --evidence-ref evidence:probe-module-ratchet --out <evidence>/probe-module-ratchet.json
```

**Measured results (see evidence directory for exact receipts):**

- Targeted unittest: **21 tests PASS** covering policy/schema validation, valid hexagonal PASS, forbidden domain import FAIL, cycle FAIL, ISP split PASS/fat FAIL, unregistered/incomplete adapter FAIL, OCP extension PASS with unchanged domain/application/ports hashes, DIP composition injection PASS vs domain→infra FAIL, approved/expired/out-of-scope exceptions, baseline ratchet allow/resolve/reject, module_architecture reuse ratchet, compatible/incompatible behavioral contracts, CLI exit codes/`--out`, real-repo read-only probe, no percentage and no network/env access.
- Policy/schema validation: valid; all five profiles; 11 principles; 11 qualitative items; policy digest stable across notes/baseline edits and changes on enforcement/threshold/exception edits.
- **Real read-only probe — architecture policy only (`--profile library`, no module check):** clean committed tree gives `PASS` with **5 baselined legacy architecture findings** visible (`baseline_status=baselined`, 0 new errors): 2 module cycles (`factory/src/agent_factory/harness/__init__.py ↔ coordinator.py`, `tools/document_maintenance.py ↔ tools/document_worker.py`) and 3 `tools/release_smoke.py` application→composition imports (`scripts.bootstrap`, `scripts.install_codex`, `scripts.interview`). `solid_isp_interfaces` and `solid_adapter_contracts_static` are explicitly `SKIPPED` because no Python Protocol/ABC port interfaces exist in the current monorepo layout; `adapter_contract.behavioral=null`; `claims.solid_compliance_percentage=null`.
- **Real read-only probe — with existing bounded-context policy/baseline:** **`FAIL`** because `tools.solid_governance` is not yet mapped in `architecture/module-boundaries.json`: `UNMAPPED_MODULE` for `tools.solid_governance` (`SOLID_SOC_UNMAPPED`, severity unresolved, `baseline_status=new`). The existing module baseline remains visible: 6 baselined debt items (4 governance→wiki cross-context edges + 1 module cycle + 1 context cycle), 7 total violations, 90 modules, 166 edges, 1 new violation; architecture adoption ratchet remains `ok` for its 5 baselined items; overall `FAIL` from the module check.
- Evidence root: `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/v5-ad-02-solid-evidence-20261224/` (sanitized receipts/text; no host paths/secrets). No external X2B/4Prime probe was performed; no external write occurred.

## 7. Limitations, gaps and follow-up integration points

1. **Integration blocker (shared file owner):** add `tools.solid_governance` to `engineering_governance.owned_module_patterns` in `architecture/module-boundaries.json` and refresh `architecture/dependency-baseline.json` policy digest under review, then re-run the full probe; expected baseline remains 6 existing debt items with 0 new violations. Per exclusive file ownership this branch did not edit shared architecture files.
2. **Static analysis cannot prove SOLID:** SRP/OCP/DRY/KISS/YAGNI/cohesion/full LSP/ISP semantics require qualitative review; receipts keep those items `REVIEW_REQUIRED`. ISP method count is a declared threshold indicator, not semantic proof; LSP static check compares method names only; adapter registration detects identifiers in composition Python files, not reflective/dynamic wiring.
3. **Language/scope limits:** focused port/adapter AST checks support Python only; `frontend` profile relies on `architecture_governance` TS/JS graph and disables Python adapter static checks with rationale. Behavioral contracts verify only declared cases/capabilities for supplied adapters; they are not run automatically by the static repository check unless `contract_results` is supplied.
4. **Baseline/exception boundaries:** embedded legacy baseline applies to `library` only; module policy/baseline is passed explicitly and remains authoritative for bounded contexts; SOLID exceptions do not suppress module_architecture violations. New modules in concurrent V5 work must be mapped deliberately or the module ratchet fails closed.
5. **No external qualification claim:** no Factory runtime, Temporal, Railway, Harness², X-Plan, PostgreSQL or external repository was probed or modified; no full test suite/CI result is claimed. This local doc/tooling/test result is `IMPLEMENTED_LOCAL_PASS`, not independent acceptance or production readiness.
