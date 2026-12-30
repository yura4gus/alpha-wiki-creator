# V7 Durable Evidence (2026-12-25)

These files are the committed, sanitized receipts for V7 service-connectivity and qualification
verification. Ephemeral agent evidence under the operator temp root was cleaned by a host restart;
missing external evidence is reported as `UNKNOWN`/`NOT_RUN`, never reconstructed as PASS. Fresh
receipts here were generated from clean `main` at source SHA
`92b6f63` (see each receipt's `source_sha`) and copied into this durable location.

| File | Producer | Scope / status |
|---|---|---|
| `service-connectivity.json` | `python3 -m tools.service_topology collect --observed-at 2026-12-25T00:00:00Z` | Derived service/connectivity projection from Runtime Registry/contracts/release/evidence; 20 services, 40 links. Current snapshot after temp cleanup: readiness UNKNOWN 10 / DEGRADED 8 / READY 1 / NOT_RUN 1; links PASS 20 / UNKNOWN 10 / PARTIAL 9 / NOT_RUN 1. |
| `collector-coverage-report.json` | `coverage.py 7.13.4` (`python3.11`, branch, `tools/coverage_governance.py`) | Real module-scoped native coverage report from 47 tests. |
| `collector-coverage-receipt.json` | `python3 -m tools.coverage_governance` | Line 2101/2182 = 96.29%, branch 1188/1258 = 94.44%, exact SHA bound, gate PASS (no exclusions). |
| `governance-qualification.json` | `python3 -m tools.governance_qualification qualify --observed-at 2026-12-24T00:00:00Z` | 48-check independent governance qualification receipt; local components PASS, 38 PASS / 0 FAIL / 1 PARTIAL / 6 NOT_RUN / 2 UNKNOWN / 1 BLOCKED; 43/43 negative controls rejected; 9 blockers; verdict `NOT_QUALIFIED / INSUFFICIENT_EVIDENCE`. |
| `architecture-qualification.json` | `python3 -m tools.architecture_qualification qualify --observed-at 2026-12-24T00:00:00Z` | 41-check independent architecture qualification receipt; local component PASS, 33 PASS / 0 FAIL / 1 PARTIAL / 4 NOT_RUN / 2 UNKNOWN / 1 BLOCKED; 23/23 negative controls rejected; 7 blockers; verdict `NOT_QUALIFIED / ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED`. |

Reports with full methodology, E2E mappings, efficiency calculations and remaining blockers:
`docs/architecture/V7-A01-SERVICE-CONNECTIVITY.md`, `V7-A02-TOOL-DECISIONS.md`,
`V7-A03-SOLID-REMEDIATION.md`, `V7-A04-COVERAGE-CI.md`, `V7-A10-INDEPENDENT-QUALIFICATION.md`.

No secrets or absolute host paths are required to use these receipts; external evidence references
inside historical reports may point to cleaned temp paths and are treated as stale/UNKNOWN.
