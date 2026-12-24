# Alpha-Wiki architecture pilot

The optional OpenFlowKit harness reads a clean Git checkout at an exact SHA.
It renders a static repository map, a draft discovered model, the curated
reference diagrams, and an offline Canvas site. The [product roadmap](../roadmap-execution.md)
owns priorities and pilot acceptance. [SPEC.md](SPEC.md) retains the supplied
proposal and its acceptance criteria.

## Run locally

Use Python 3.12 or later, Node.js 20.11 or later, Git, and a checkout approved
for local inspection. The first run fetches `openflowkit@0.3.0` from npm.
Run from the Alpha-Wiki source checkout:

```bash
uv run --no-project --python 3.12 python scripts/openflowkit_pilot.py /path/to/clean-checkout \
  --sha <full-sha> --out /path/outside-both-checkouts/new-output
```

Open `repo-map.html` or `canvas-site/index.html` locally. Open a generated
`*.openflow.json` document in Canvas to inspect or edit it. Preserve the
original DSL for its comments, source references, and reusable model.
The static map scans a Git archive. The archive excludes working files,
ignored files and Git metadata. Source paths are relative to the snapshot.
GitHub evidence hyperlinks are unavailable in this archive mode.

`discovery.ofk` is a machine-observed draft. `architecture/architecture.ofk`
and the companion workflow diagrams describe the proposed cross-system setup.
`architecture/agentops-state-contract.ofk` shows the declared and observed
local Markdown boundary from ADR-007 at the stated SHA. The scoped diagram
records static evidence. It conveys no runtime health or deployment status.

Pass an earlier successful `report.json` from the same repository with
`--baseline` to compare a clean revision against its pinned discovery.
The baseline hash detects edits to its DSL. Exit 0 means the static comparison
passed, 1 means drift, and 2 means the harness could not prove a result.
The CLI smoke runs the same discovery and drift commands in an isolated
fixture and is part of plugin CI:

```bash
uv run --no-project --python 3.12 bash scripts/openflowkit_smoke.sh /path/to/new-output
```

## Document maintenance contract view

Open `document-maintenance-contract.openflow.json` or the SVG to inspect the
source-bound document workflow. The [Document Maintenance contract](../quickstart.md#document-maintenance)
defines the plan and apply behavior. The diagram cites the corresponding
implementation at its pinned SHA.

In the isolated CAN-006 fixture, a Markdown source edit left the repository
topology unchanged. The document worker detected the stale source hash and
rejected the old plan before writing. A fresh plan applied the reviewed edit,
appended one journal record, and checkpointed it. Repeating that apply left
the outputs unchanged. A separate reviewed no-change input advanced the
checkpoint with the document, journal, and graph byte-for-byte identical.

## Alpha-Wiki Harness² profile

Run the optional evidence replay with the pinned
[Google Harness² engine](https://github.com/google-research/harness2/tree/6868817518876de8fd170c6a8354daca273b6191).
It uses a deterministic executor and editor, with one challenge and two
holdouts. The engine and its dependencies stay outside Alpha-Wiki's
installed plugin runtime.

```bash
uv run --no-project --python 3.12 \
  --with 'harness2 @ git+https://github.com/google-research/harness2.git@6868817518876de8fd170c6a8354daca273b6191' \
  python scripts/harness2_alpha_wiki.py --out /path/to/new-evaluation
```

The replay checks source provenance without model calls. Its candidate and
run receipts stay in the chosen output directory. A live model experiment
and reviewed adoption have separate acceptance.

For local MCP, scope `npx --yes openflowkit@0.3.0 mcp` to the writer's test
session. Expose only the tools needed for that session. Reviewers receive a
bounded packet with no diagram-write permissions. Keep xPlan task links and
revision readback in the controller's separate evidence receipt. The
OpenFlowKit commands have no task transition path.

## Native SCIP extension and adaptive routing

Date: 2026-12-23. This extension uses the existing local checkout, Alpha-Wiki
context, OpenFlowKit 0.3.0 CLI and existing SCIP artifacts. It adds no framework,
database, memory system or second architecture map.

### Existing capabilities available without a new framework

| Capability | Existing implementation | Used by | Cloud/graph requirement |
| --- | --- | --- | --- |
| Native search | `git grep`, `rg`, direct file read | FAST, fallback | None |
| Alpha-Wiki | Pinned `wiki/graph/context_brief.md`, `AGENTS.md`, markdown context, existing `tools.*` | SMART, DEEP | None |
| OpenFlowKit | `openflowkit@0.3.0` discover/map/render/validate/convert/drift/build, `scripts/openflowkit_pilot.py`, `scripts/openflowkit_smoke.sh`, factory receipt reader | SMART, DEEP | None |
| SCIP | `scripts/scip_lookup.py` direct protobuf reader over local `.scip` files | SMART, DEEP | None |
| SpannerCG | Optional injected provider interface (`available`/`query`), disabled by default | DEEP only when explicitly needed and available | Optional until A5 provider selection |

`python3 scripts/scip_lookup.py capabilities` (or
`python3 scripts/architecture_routing.py --capabilities`) prints the machine
inventory: `framework_required=false`, `new_database_required=false`,
`new_memory_system=false`, `mandatory_cloud_graph_database=false` and
`duplicate_architecture_map=false`.

### Direct SCIP lookup

`scripts/scip_lookup.py` parses SCIP metadata, documents, occurrences, symbol
information and relationships in Python 3.12 without SpannerCG, Omni or a
cloud database. Bind every artifact to an exact 40-hex source SHA explicitly or
through a `<artifact>.meta.json` sidecar `sourceSha`; a mismatch fails closed.

```bash
# Lookup definitions, references, implementations, imports and cross-file navigation
python3 scripts/scip_lookup.py lookup --scip path/to/index.scip --source-sha <40-hex> \
  --symbol 'Widget#render()'
python3 scripts/scip_lookup.py lookup --scip path/to/index.scip --source-sha <40-hex> \
  --navigate src/service.ts:6
python3 scripts/scip_lookup.py lookup --scip path/to/index.scip --source-sha <40-hex> \
  --file src/core.ts

# Verify capabilities and optional critical-anchor recall/precision
python3 scripts/scip_lookup.py verify --scip path/to/index.scip \
  --dataset path/to/anchors.json
```

The lookup covers definitions, exact symbol identity, references,
implementations (`SymbolInformation.relationships.is_implementation`), import
occurrences (`SymbolRole.Import`), cross-file navigation and canonical
repository-relative paths. SCIP does not prove a complete call graph; results
always report `limitations.full_call_graph=false`. Every source reference
carries `provenance: "scip"`, `source_sha` (exact 40-hex) and
`artifact_sha256`. Artifacts that do not encode a capability (for example zero
`Import` role occurrences) report that capability unavailable instead of
implying it.

Qualification outputs exactly `NATIVE_SCIP_QUALIFIED` or
`NATIVE_SCIP_NOT_QUALIFIED`. A failed qualification includes an EX-01..EX-08
exception receipt with the task/run component, exact SHA, failed gate, root
cause, evidence reference, impact, retry eligibility, fallback, owner action,
resolution criteria, review point and disposition.

### Extend existing discovery with precise SCIP references

`scripts/openflowkit_pilot.py` keeps its existing arguments and artifacts
unchanged when `--scip` is absent. With `--scip` it adds an additive `scip`
block to `report.json` and writes `scip-references.json`; `discovery.ofk`, the
Canvas output, `model_sha256`, drift comparison and baseline validation are
unchanged. Selected references are bound to the clean checkout SHA, checked
against the Git archive snapshot, and capped by `--scip-max-references`.

```bash
python3 scripts/openflowkit_pilot.py /path/to/clean-checkout --sha <full-sha> \
  --out /path/new-output --scip path/to/index.scip \
  --scip-symbol 'Widget#render()' \
  --scip-critical-anchors path/to/anchors.json
```

The factory reads the embedded `scip` block without running SCIP. It rejects
references without `provenance: "scip"` or the exact report source SHA, and
rejects unqualified SCIP evidence.

### Minimal adaptive routing

`scripts/architecture_routing.py` selects the cheapest existing capability set:

| Mode | Tools | Graph calls | Notes |
| --- | --- | --- | --- |
| FAST | Native search, known files | 0 | Never contacts SCIP, OpenFlowKit or an optional graph provider |
| SMART | Alpha-Wiki + OpenFlowKit receipt + direct SCIP | 0 | Reads pinned context and existing receipts; stale OpenFlowKit receipts are rejected |
| DEEP | Requirements/ADRs + dependencies + Alpha-Wiki + OpenFlowKit + SCIP; optional SpannerCG | 0 or optional provider call | SpannerCG only when explicitly needed and available |

If SpannerCG is unavailable, returns an error or returns unbound references,
the route records `EX-05 OPTIONAL_PROVIDER_UNAVAILABLE` with disposition
`FALLBACK` and continues using SCIP/native references. Routing returns evidence
references only; it never creates a second architecture map or memory store.

### Capability discovery summary and limitation

The full local qualification fixture is generated by
`tests/scip_fixture.py`. It proves the protocol capabilities with definitions,
references, two implementation relationships, two import occurrences,
cross-file navigation, canonical paths and 11/11 critical anchors (recall 1.0,
precision 1.0). Real SCIP artifacts can still omit optional encodings such as
`Import` roles; `verify` reports the exact capability matrix and never upgrades
an absent capability into a claim. Full call-graph analysis remains outside
SCIP and is not required for native qualification.
