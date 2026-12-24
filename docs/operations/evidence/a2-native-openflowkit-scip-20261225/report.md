# A2 — Native OpenFlowKit × SCIP Evidence (2026-12-25)

**Decision:** `NATIVE_SCIP_QUALIFIED`
**Code commit:** `ec9dbd38a82cf0b0921bc93daef8bcb3e0c410c4` (branch `codex/openflowkit-scip-20261223`)
**Scope:** native OpenFlowKit 0.3.0 discovery extension, direct dependency-free SCIP lookup, optional SpannerCG provider boundary, adaptive FAST/SMART/DEEP routing. No new framework, database, cloud graph dependency, architecture map, or memory system.

## Existing capability discovery (no new framework)

| Capability | Existing implementation | Required infra |
| --- | --- | --- |
| Native search | `git grep`, `rg`, direct file reads | None |
| Alpha-Wiki | `wiki/graph/context_brief.md`, `AGENTS.md`, existing `tools.*` | None |
| OpenFlowKit | pinned `openflowkit@0.3.0` CLI, `scripts/openflowkit_pilot.py`, `scripts/openflowkit_smoke.sh`, factory receipt reader | Local Node/npx when CLI runs |
| SCIP | `scripts/scip_lookup.py` direct protobuf reader over local `.scip` | None |
| SpannerCG | optional injected provider interface (`available`/`query`); disabled by default | Optional cloud/local graph only when explicitly enabled and needed |

Machine inventory (`capabilities.json`): `framework_required=false`, `new_database_required=false`, `new_memory_system=false`, `mandatory_cloud_graph_database=false`, `duplicate_architecture_map=false`.

## Qualification and deterministic measurements

`qualification.json` is the deterministic fixture qualification bound to code commit `ec9dbd38a82cf0b0921bc93daef8bcb3e0c410c4`:

- Decision: `NATIVE_SCIP_QUALIFIED`; exception: none; SpannerCG: `OPTIONAL_NOT_REQUIRED`.
- Capabilities verified: definitions (8), symbol identity (8), references (7), implementations (2), import occurrences (2), cross-file navigation (7), canonical paths (4 documents, 0 invalid).
- Explicit limitation: `full_call_graph=false` — SCIP provides symbols, references, implementations, imports and cross-file navigation, not a complete call graph.
- Critical anchors: **11/11 matched, recall 1.0000 (threshold 0.95), precision 1.0000 (threshold 0.90)**.
- Every reference carries `provenance:"scip"`, exact `source_sha` and `artifact_sha256`. Sidecar `sourceSha` mismatches and noncanonical paths fail closed (`EX-04`/`EX-07`).

`adaptive-routing.json`:

- FAST: graph calls **0**, provider calls **0**; native-search/known-files only.
- SMART: graph calls **0**, provider calls **0**; Alpha-Wiki + OpenFlowKit receipt + direct SCIP.
- DEEP with provider unavailable: graph calls **0**, `EX-05 OPTIONAL_PROVIDER_UNAVAILABLE`, disposition `FALLBACK`, status `PASS`; SCIP/requirements/ADR references retained.
- DEEP with provider available: 1 bound provider call, all references carry provenance/SHA.

`openflowkit-smoke.log` (real OpenFlowKit 0.3.0 smoke):

- Baseline: `PASS`; drift fixture: `DRIFT`; SCIP-enriched run: `PASS`.
- `scip` is additive in `report.json`; baseline report keys unchanged without `--scip`; `discovery.ofk` and `model_sha256` match baseline; Canvas site and drift baseline validation continue to pass.

## Tests run

- `tests/unit/test_scip_lookup.py tests/unit/test_architecture_routing.py tests/unit/test_openflowkit_pilot.py`: **18 passed**.
- `tests/unit/test_module_architecture.py tests/unit/test_v6_a02_architecture_debt.py tests/unit/test_alphadev_console.py::...::test_collect_local_real_repository_validators_and_source_links`: **24 passed**.
- `factory/tests/test_integrations.py factory/tests/test_contracts.py`: **20 passed**.
- `scripts/openflowkit_smoke.sh`: baseline PASS, drift DRIFT, SCIP PASS (exit 0).
- `tools.module_architecture check`: PASS, 112 modules / 190 edges / 0 violations / 0 cycles.
- `tools.canon_registry validate`: PASS, 91 records / 0 violations.
- `tools.document_worker check`: PASS document governance.
- `tests/unit/test_governance_qualification.py tests/unit/test_architecture_qualification.py`: 23 passed, 3 failed only on pre-existing ephemeral external-evidence paths removed by host temp cleanup (`v4-ad-06-coverage-evidence-20261223`, `v4-ad-01-arch-evidence-20261223`); architecture/module/ratchet/canon checks in those receipts are PASS.

## Residual gaps

- Real X2B merged SCIP artifact was not available after host temp cleanup; qualification is proven on the deterministic fixture. Real `@sourcegraph/scip-typescript` artifacts encode zero `SymbolRole.Import` occurrences, so `verify` honestly returns `NATIVE_SCIP_NOT_QUALIFIED` (`EX-06`) for that artifact unless import-role encoding is supplied.
- No SpannerCG call is required or made in default/SMART/FAST paths; optional provider behavior is verified with injected deterministic providers.
- Full call-graph reasoning remains outside SCIP.
