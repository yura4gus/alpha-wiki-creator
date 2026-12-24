#!/usr/bin/env python3
"""AlphaDev service connectivity collector and validator (V7-A01).

Stdlib-only Python 3.15 tool. Derives read-only ``alphadev.service-connectivity/1``
records from existing sources:

- ``docs/operations/RUNTIME_REGISTRY.md`` (services/endpoints table)
- ``architecture/module-boundaries.json`` (bounded contexts/runtime services)
- ``database/alphadev/ownership.json`` and SQL migration files
- ``contracts/*.schema.json`` and literal contract references in mapped sources
- ``release/{candidate-manifest,release-bom.candidate,integration-receipt}.json``
- ``docs/operations/EVIDENCE_INDEX.json`` and referenced sanitized evidence
  receipts (runtime, X-Plan read-only evidence, SQL/DB evidence, qualification)

It is not a manual duplicate registry and never performs live network calls,
credential access, repository writes or deployments. Only the explicit
``--output``/``--out`` path is written when requested. Missing evidence stays
``UNKNOWN``/``NOT_RUN``; performance values stay null unless a real measurement
exists in evidence. ``PASS`` on a dependency link is scoped to the cited local
contract/release pin or local read-only probe and is never live E2E acceptance.

Importable API:
    collect_service_connectivity(repo_root, observed_at=None, evidence_root=None,
        max_age_seconds=86400, use_evidence_index=True) -> dict
    validate_service_connectivity(document) -> list[str]
    list_services(repo_root=None) -> list[dict]
    parse_runtime_registry(text) -> list[dict]
    iter_links(document) -> list[dict]

CLI:
    python3 -m tools.service_topology collect --repo-root . --observed-at ... [--output PATH]
    python3 -m tools.service_topology validate --input PATH [--repo-root PATH]
    python3 -m tools.service_topology list-services [--repo-root PATH]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

SCHEMA = "alphadev.service-connectivity/1"
SCHEMA_PATH = "contracts/service-connectivity.schema.json"
DEFAULT_MAX_AGE_SECONDS = 86400
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_SCAN_FILES = 2500
MAX_TEXT_CHARS = 400

SERVICE_STATUSES = ("PASS", "PARTIAL", "BLOCKED", "NOT_RUN", "UNKNOWN", "FAIL")
QUALIFICATION_STATUSES = ("PASS", "PARTIAL", "FAIL", "NOT_RUN", "BLOCKED", "UNKNOWN")
READINESS_STATUSES = ("READY", "DEGRADED", "BLOCKED", "UNKNOWN", "NOT_RUN")
FRESHNESS_STATUSES = ("CURRENT", "STALE", "HISTORICAL", "UNKNOWN")
CONTRACT_SOURCE_STATUSES = ("PRESENT", "MISSING", "STALE", "UNKNOWN")

_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_CONTRACT_ID_RE = re.compile(r"^(?:alphadev|alpha-wiki|agent-factory|alphadev-analytics|x2b)\.[a-z0-9][a-z0-9_./-]*$")
_FACTORY_CONTRACT_RE = re.compile(r"\bagent-factory\.[a-z0-9][a-z0-9_./-]*")
_SCAN_EXTENSIONS = {".py", ".json", ".md", ".yml", ".yaml", ".toml", ".sh", ".sql", ".txt"}
_CREDENTIAL_PATTERNS = (
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 [REDACTED]"),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret|password)\b"
            r"\s*([=:])\s*(\"[^\"]*\"|'[^']*'|[^\s,;]+)"
        ),
        r"\1\2[REDACTED]",
    ),
    (re.compile(r"\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{8,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "[REDACTED_KEY]"),
)

EVIDENCE_SPECS: tuple[tuple[str, str, str, str | None], ...] = (
    ("runtime", "EV-V6-A04-RUNTIME", "runtime-status-receipt.json", "alphadev.v6-a04-runtime-status-receipt/v1"),
    ("xplan_auth", "EV-V6-A09-XPLAN-OPERATIONAL", "xplan-live-auth-readonly.json", None),
    ("xplan_snapshot", "EV-V6-A09-XPLAN-OPERATIONAL", "xplan-snapshot-probe.json", None),
    ("xplan_recon", "EV-V6-A09-XPLAN-OPERATIONAL", "xplan-reconciliation-live-X2B-69.json", "alphadev.xplan-reconciliation/1"),
    ("gitlab_live", "EV-V6-A09-XPLAN-OPERATIONAL", "gitlab-live-readonly.json", None),
    ("sql_summary", "EV-V6-A07-SQL-LIVE", "evidence-summary.json", "alphadev.sql-live-evidence-summary/1"),
    ("sql_blocker", "EV-V6-A07-SQL-LIVE", "x2b-live-catalog-blocker.json", None),
    ("final_qa", "EV-V6-A12-FINAL-QA", "final-qualification-receipt.json", "alphadev.v6-a12-final-qualification/1"),
    ("governance_qual", "EV-V6-POST-INTEGRATION-VERIFY", "governance-qualification.json", "alphadev.governance-qualification/1"),
    ("architecture_qual", "EV-V6-POST-INTEGRATION-VERIFY", "architecture-qualification.json", "alphadev.independent-qualification/1"),
)


def _evidence_ref(entry_id: str, filename: str) -> str:
    return f"EVIDENCE_INDEX:{entry_id}:{filename}"


RUNTIME_REF = _evidence_ref("EV-V6-A04-RUNTIME", "runtime-status-receipt.json")
XPLAN_AUTH_REF = _evidence_ref("EV-V6-A09-XPLAN-OPERATIONAL", "xplan-live-auth-readonly.json")
XPLAN_SNAPSHOT_REF = _evidence_ref("EV-V6-A09-XPLAN-OPERATIONAL", "xplan-snapshot-probe.json")
XPLAN_RECON_REF = _evidence_ref("EV-V6-A09-XPLAN-OPERATIONAL", "xplan-reconciliation-live-X2B-69.json")
GITLAB_LIVE_REF = _evidence_ref("EV-V6-A09-XPLAN-OPERATIONAL", "gitlab-live-readonly.json")
SQL_SUMMARY_REF = _evidence_ref("EV-V6-A07-SQL-LIVE", "evidence-summary.json")
SQL_BLOCKER_REF = _evidence_ref("EV-V6-A07-SQL-LIVE", "x2b-live-catalog-blocker.json")
FINAL_QA_REF = _evidence_ref("EV-V6-A12-FINAL-QA", "final-qualification-receipt.json")
GOVERNANCE_QUAL_REF = _evidence_ref("EV-V6-POST-INTEGRATION-VERIFY", "governance-qualification.json")
ARCHITECTURE_QUAL_REF = _evidence_ref("EV-V6-POST-INTEGRATION-VERIFY", "architecture-qualification.json")

RUNTIME_REGISTRY_REF = "docs/operations/RUNTIME_REGISTRY.md#services-and-endpoints"
MODULE_BOUNDARIES_REF = "architecture/module-boundaries.json"
LOCAL_GIT_PROBE_REF = "local-probe:git.readonly"

_PROVIDED_RELEASE_BOM = [
    "alphadev.release-bom/1",
    "alphadev.release-bom-validation/1",
    "alphadev.platform-integration/1",
    "alphadev.repository-extraction-spec/1",
    "alphadev.repository-extraction-receipt/1",
    "alphadev.repository-extraction-manifest/1",
    "alphadev.extraction-artifact/1",
    "alphadev.extraction-candidate-receipt/1",
    "alphadev.multi-repo-extraction-plan/1",
]
_PROVIDED_GOVERNANCE = [
    "alphadev.canon-registry/1",
    "alphadev.canon-registry-receipt/1",
    "alphadev.coverage-receipt/1",
    "alphadev.data-ownership/v1",
    "alphadev.database-governance/1",
    "alphadev.postgres-catalog/1",
    "alphadev.engineering-architecture/1",
    "alphadev.engineering-profile/1",
    "alphadev.project-standard-manifest/1",
    "alphadev.module-architecture-policy/v1",
    "alphadev.module-architecture-baseline/v1",
    "alphadev.module-architecture-receipt/v1",
    "alphadev.solid-engineering-policy/v1",
    "alphadev.solid-engineering-receipt/v1",
    "alphadev.solid-adoption-baseline/v1",
    "alphadev.adapter-contract-receipt/v1",
    "alphadev.governance-qualification/1",
    "alphadev.governance-evidence-manifest/1",
    "alphadev.governance-evidence-verification/1",
    "alphadev.independent-qualification/1",
    "alphadev.independent-evidence-manifest/1",
    "alphadev.independent-evidence-verification/1",
    "alphadev.data-boundaries.receipt/v1",
    "alphadev.ci-governance-config/1",
    "alphadev.ci-governance-plan/1",
    "alphadev.ci-governance-ledger/1",
    "alphadev.ci-evidence/1",
]

# Service catalog derived from RUNTIME_REGISTRY rows, architecture bounded
# contexts/runtime services, repository modules and release BOM components.
# This is mapping metadata only; statuses/evidence are always derived at
# collection time and never stored here as operational results.
SERVICE_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "contracts",
        "name": "Shared Contracts",
        "description": "Versioned shared JSON schemas/contracts under contracts/.",
        "component": "shared_contracts",
        "required": True,
        "registry_rows": [],
        "bounded_contexts": ["shared_contracts"],
        "runtime_service_ids": [],
        "source_paths": ["contracts"],
        "release_component": "contracts",
        "repo_mode": "release",
        "provided_mode": "all_schema_ids",
        "provided_contracts": [],
        "dependencies": [],
        "owner": "Owner/Architecture",
    },
    {
        "id": "governance",
        "name": "Engineering Governance Core",
        "description": "Local governance validators, canon/contract registry, SQL/architecture/quality tools and governance store.",
        "component": "engineering_governance",
        "required": True,
        "registry_rows": ["Engineering Governance Core (local tools)"],
        "bounded_contexts": ["engineering_governance"],
        "runtime_service_ids": [],
        "source_paths": [
            "tools/architecture_governance.py",
            "tools/canon_registry.py",
            "tools/database_governance.py",
            "tools/data_boundaries.py",
            "tools/coverage_governance.py",
            "tools/module_architecture.py",
            "tools/solid_governance.py",
            "tools/ci_governance.py",
            "tools/governance_qualification.py",
            "architecture",
            "database/alphadev",
        ],
        "release_component": "governance",
        "repo_mode": "release",
        "provided_mode": "source_literals",
        "provided_contracts": _PROVIDED_GOVERNANCE,
        "dependencies": [
            ("contracts", True, "build"),
            ("git", True, "runtime"),
            ("postgresql", True, "data"),
        ],
        "owner": "Owner/Architecture",
    },
    {
        "id": "agent-factory",
        "name": "Agent Factory",
        "description": "Temporal-powered task/batch workflows, workers, launcher, harness coordinator and review/acceptance adapters.",
        "component": "agent_factory",
        "required": True,
        "registry_rows": ["Agent Factory"],
        "bounded_contexts": ["agent_factory"],
        "runtime_service_ids": ["agent-factory-runtime"],
        "source_paths": [
            "factory/pyproject.toml",
            "factory/src/agent_factory",
            "factory/harness",
            "factory/Dockerfile",
            "factory/README.md",
            "factory/HARNESS.md",
        ],
        "release_component": "agent_factory",
        "repo_mode": "release",
        "provided_mode": "factory_source",
        "provided_contracts": [],
        "dependencies": [
            ("temporal", True, "runtime"),
            ("railway", True, "runtime"),
            ("opencode", True, "runtime"),
            ("codex", False, "runtime"),
            ("contracts", True, "build"),
            ("git", True, "runtime"),
        ],
        "owner": "Owner/DevOps",
    },
    {
        "id": "temporal",
        "name": "Temporal Cloud",
        "description": "External durable execution service and task queues used by Agent Factory.",
        "component": "temporal-cloud",
        "required": True,
        "registry_rows": ["Temporal Cloud"],
        "bounded_contexts": [],
        "runtime_service_ids": ["temporal-cloud"],
        "source_paths": [],
        "release_component": None,
        "repo_mode": None,
        "provided_mode": "explicit",
        "provided_contracts": [],
        "dependencies": [],
        "owner": "Owner/DevOps",
    },
    {
        "id": "railway",
        "name": "Railway control plane",
        "description": "External deployment control plane hosting agent-factory-runtime and agent-factory-harness.",
        "component": "railway-control-plane",
        "required": True,
        "registry_rows": ["Railway control plane"],
        "bounded_contexts": [],
        "runtime_service_ids": ["agent-factory-runtime"],
        "source_paths": ["factory/RAILWAY.md", "factory/Dockerfile", "factory/docker"],
        "release_component": None,
        "repo_mode": None,
        "provided_mode": "explicit",
        "provided_contracts": [],
        "consume_paths": [],
        "dependencies": [],
        "owner": "Owner/DevOps",
    },
    {
        "id": "harness2",
        "name": "Harness²",
        "description": "External verification package/profile; offline check available, live auth requires SSH transport/Vault identity.",
        "component": "harness2",
        "required": True,
        "registry_rows": ["Harness²"],
        "bounded_contexts": ["integrations"],
        "runtime_service_ids": ["harness2"],
        "source_paths": ["scripts/harness2_alpha_wiki.py"],
        "release_component": None,
        "repo_mode": "current",
        "provided_mode": "explicit",
        "provided_contracts": [],
        "dependencies": [("git", True, "build")],
        "owner": "Owner/DevOps",
    },
    {
        "id": "x-plan",
        "name": "ITSPlan / X-Plan",
        "description": "External Engineering Control Center; read-only API access verified via existing credential, writes not authorized.",
        "component": "xplan",
        "required": True,
        "registry_rows": ["ITSPlan / X-Plan"],
        "bounded_contexts": ["engineering_governance", "integrations"],
        "runtime_service_ids": ["xplan"],
        "source_paths": [
            "tools/xplan_reconcile.py",
            "tools/xplan_dry_run.py",
            "contracts/xplan-sync.schema.json",
            "factory/src/agent_factory/xplan.py",
        ],
        "release_component": None,
        "repo_mode": "current",
        "provided_mode": "explicit",
        "provided_contracts": ["alphadev.xplan-native-binding/1", "alphadev.xplan-reconciliation/1"],
        "dependencies": [("gitlab", True, "control_plane"), ("git", True, "control_plane")],
        "owner": "Owner/Operations",
    },
    {
        "id": "postgresql",
        "name": "PostgreSQL",
        "description": "Existing PostgreSQL data store for governance read models; live catalog blocked, disposable local replay evidence only.",
        "component": "postgresql",
        "required": True,
        "registry_rows": [],
        "bounded_contexts": [],
        "runtime_service_ids": ["postgresql"],
        "source_paths": [
            "database/alphadev/ownership.json",
            "database/alphadev",
            "contracts/data-ownership.schema.json",
            "contracts/database-governance.schema.json",
        ],
        "release_component": None,
        "repo_mode": "current",
        "provided_mode": "explicit",
        "provided_contracts": [],
        "consume_paths": [],
        "dependencies": [],
        "owner": "Owner/Data",
    },
    {
        "id": "git",
        "name": "Git",
        "description": "Local Git repository/worktree metadata used read-only by workflows, context and evidence binding.",
        "component": "git",
        "required": True,
        "registry_rows": ["Local tools"],
        "bounded_contexts": [],
        "runtime_service_ids": [],
        "source_paths": [],
        "release_component": None,
        "repo_mode": "current",
        "provided_mode": "explicit",
        "provided_contracts": [],
        "dependencies": [],
        "owner": "Owner/Platform",
    },
    {
        "id": "gitlab",
        "name": "GitLab",
        "description": "External GitLab API/repository hosting; read-only project/MR readback recorded, writes not exercised.",
        "component": "gitlab",
        "required": True,
        "registry_rows": ["GitLab"],
        "bounded_contexts": [],
        "runtime_service_ids": [],
        "source_paths": [],
        "release_component": None,
        "repo_mode": None,
        "provided_mode": "explicit",
        "provided_contracts": [],
        "dependencies": [("git", True, "runtime")],
        "owner": "Owner/Operations",
    },
    {
        "id": "github",
        "name": "GitHub",
        "description": "External GitHub API/release mirror; release presence is documented, live API was not probed.",
        "component": "github",
        "required": False,
        "registry_rows": ["GitHub"],
        "bounded_contexts": [],
        "runtime_service_ids": [],
        "source_paths": [],
        "release_component": None,
        "repo_mode": None,
        "provided_mode": "explicit",
        "provided_contracts": [],
        "dependencies": [("git", True, "runtime")],
        "owner": "Owner/Operations",
    },
    {
        "id": "alpha-wiki",
        "name": "Alpha-Wiki",
        "description": "Alpha-Wiki plugin/wiki engine, CLI entrypoints and project memory repository.",
        "component": "alpha_wiki_knowledge",
        "required": True,
        "registry_rows": ["Alpha-Wiki Creator"],
        "bounded_contexts": ["alpha_wiki_knowledge"],
        "runtime_service_ids": ["local-cli-tools"],
        "source_paths": [
            "tools/wiki_engine.py",
            "tools/status.py",
            "tools/lint.py",
            "tools/doctor.py",
            "tools/ingest_pipeline.py",
            ".alpha-wiki/config.yaml",
            "AGENTS.md",
        ],
        "release_component": None,
        "repo_mode": "current",
        "provided_mode": "explicit",
        "provided_contracts": ["alpha-wiki.engineering-quality.v1", "alpha-wiki.operations.evidence-index/v1"],
        "dependencies": [("git", True, "runtime"), ("contracts", True, "build")],
        "owner": "Owner/Knowledge",
    },
    {
        "id": "document-worker",
        "name": "Document Worker",
        "description": "Canonical document maintenance/check worker (read-only collection; no running worker probe).",
        "component": "engineering_governance",
        "required": True,
        "registry_rows": ["Engineering Governance Core (local tools)"],
        "bounded_contexts": ["engineering_governance"],
        "runtime_service_ids": [],
        "source_paths": [
            "tools/document_worker.py",
            "tools/document_maintenance.py",
            "tools/document_governance_core.py",
            "tools/document_primitives.py",
            "tools/document_validation.py",
        ],
        "release_component": None,
        "repo_mode": "current",
        "provided_mode": "explicit",
        "provided_contracts": [],
        "dependencies": [("git", True, "runtime"), ("alpha-wiki", True, "runtime"), ("contracts", True, "build")],
        "owner": "Owner/Knowledge",
    },
    {
        "id": "console",
        "name": "AlphaDev Console",
        "description": "Read-only governance console renderer and static UI; live external APIs are not queried.",
        "component": "console",
        "required": True,
        "registry_rows": ["Engineering Governance Core (local tools)"],
        "bounded_contexts": ["console"],
        "runtime_service_ids": ["console-service"],
        "source_paths": [
            "scripts/alphadev_console.py",
            "console",
            "contracts/console-view-model.schema.json",
        ],
        "release_component": "console",
        "repo_mode": "release",
        "provided_mode": "explicit",
        "provided_contracts": ["alphadev.console-view-model/1"],
        "dependencies": [("contracts", True, "build"), ("analytics", True, "runtime"), ("governance", True, "runtime")],
        "owner": "Owner/Product",
    },
    {
        "id": "analytics",
        "name": "AlphaDev Analytics",
        "description": "Read-only analytics snapshot/telemetry read model and provisional operator dashboard prototype.",
        "component": "analytics",
        "required": True,
        "registry_rows": ["Engineering Governance Core (local tools)"],
        "bounded_contexts": ["analytics"],
        "runtime_service_ids": [],
        "source_paths": [
            "scripts/alphadev_analytics.py",
            "scripts/operator_dashboard.py",
            "tools/governance_data.py",
            "contracts/alphadev-analytics.schema.json",
        ],
        "release_component": "analytics",
        "repo_mode": "release",
        "provided_mode": "explicit",
        "provided_contracts": ["alphadev-analytics.snapshot/v1", "alphadev.governance-telemetry/1"],
        "dependencies": [("contracts", True, "build")],
        "owner": "Owner/Data",
    },
    {
        "id": "ci",
        "name": "CI Governance Gates",
        "description": "GitHub/GitLab governance workflow config and CI gate validator; hosted CI NOT_RUN/not wired.",
        "component": "engineering_governance",
        "required": True,
        "registry_rows": ["Engineering Governance Core (local tools)"],
        "bounded_contexts": ["engineering_governance"],
        "runtime_service_ids": [],
        "source_paths": [
            ".github/workflows/governance.yml",
            "ci/gates.json",
            "ci/governance-gates.gitlab-ci.yml",
            "tools/ci_governance.py",
            "contracts/ci-governance.schema.json",
        ],
        "release_component": None,
        "repo_mode": "current",
        "provided_mode": "explicit",
        "provided_contracts": [
            "alphadev.ci-governance-config/1",
            "alphadev.ci-governance-plan/1",
            "alphadev.ci-governance-ledger/1",
            "alphadev.ci-evidence/1",
        ],
        "dependencies": [
            ("git", True, "runtime"),
            ("gitlab", True, "runtime"),
            ("github", True, "runtime"),
            ("contracts", True, "build"),
            ("governance", True, "build"),
        ],
        "owner": "Owner/DevOps",
    },
    {
        "id": "opencode",
        "name": "OpenCode",
        "description": "Local agent runtime/model CLI used by Agent Factory; provider calls were not made in preflight.",
        "component": "opencode",
        "required": True,
        "registry_rows": ["OpenCode"],
        "bounded_contexts": [],
        "runtime_service_ids": [],
        "source_paths": [],
        "release_component": None,
        "repo_mode": None,
        "provided_mode": "explicit",
        "provided_contracts": [],
        "dependencies": [],
        "owner": "Owner/AgentEngineering",
    },
    {
        "id": "codex",
        "name": "Codex",
        "description": "Local Codex CLI listed in runtime tool evidence; optional alternative agent runtime, no provider call probed.",
        "component": "codex",
        "required": False,
        "registry_rows": [],
        "bounded_contexts": [],
        "runtime_service_ids": [],
        "source_paths": [],
        "release_component": None,
        "repo_mode": None,
        "provided_mode": "explicit",
        "provided_contracts": [],
        "dependencies": [],
        "owner": "Owner/AgentEngineering",
    },
    {
        "id": "platform",
        "name": "AlphaDev Platform",
        "description": "Platform composition, release BOM assembly and release smoke/CLI entrypoints; local candidate only.",
        "component": "platform_composition",
        "required": True,
        "registry_rows": ["Engineering Governance Core (local tools)"],
        "bounded_contexts": ["platform_composition"],
        "runtime_service_ids": [],
        "source_paths": [
            "alphadev.yaml",
            "scripts/bootstrap.py",
            "tools/release_bom.py",
            "tools/platform_assemble.py",
            "release",
        ],
        "release_component": "platform",
        "repo_mode": "release",
        "provided_mode": "source_literals",
        "provided_contracts": _PROVIDED_RELEASE_BOM,
        "consume_paths": ["tools/release_bom.py", "tools/platform_assemble.py", "scripts/bootstrap.py", "alphadev.yaml"],
        "dependencies": [
            ("contracts", True, "build"),
            ("agent-factory", True, "build"),
            ("analytics", True, "build"),
            ("console", True, "build"),
            ("governance", True, "build"),
            ("alpha-wiki", True, "build"),
            ("harness2", True, "verification"),
            ("x-plan", True, "control_plane"),
            ("postgresql", True, "data"),
        ],
        "owner": "Owner/Architecture",
    },
    {
        "id": "multi-repo",
        "name": "Multi-Repo Extraction & Release Assembly",
        "description": "Repository extraction assets, candidate manifests and deterministic release artifact assembly; no remote creation/push.",
        "component": "platform_composition",
        "required": True,
        "registry_rows": [],
        "bounded_contexts": ["platform_composition", "shared_contracts"],
        "runtime_service_ids": [],
        "source_paths": [
            "release",
            "tools/repo_extraction.py",
            "tools/platform_assemble.py",
            "contracts/repository-extraction.schema.json",
        ],
        "release_component": None,
        "repo_mode": "current",
        "provided_mode": "source_literals",
        "provided_contracts": [
            "alphadev.repository-extraction-spec/1",
            "alphadev.repository-extraction-receipt/1",
            "alphadev.repository-extraction-manifest/1",
            "alphadev.extraction-artifact/1",
            "alphadev.extraction-candidate-receipt/1",
            "alphadev.multi-repo-extraction-plan/1",
        ],
        "consume_paths": ["tools/repo_extraction.py", "tools/platform_assemble.py", "release/candidate-manifest.json"],
        "dependencies": [("git", True, "runtime"), ("contracts", True, "build"), ("platform", True, "build")],
        "owner": "Owner/Architecture",
    },
)

SERVICE_BY_ID = {item["id"]: item for item in SERVICE_CATALOG}

VERIFICATION_TEST_METHODS = {
    "runtime": "test_runtime_links_stay_blocked_and_reasons_present",
    "verification": "test_verification_links_trace_to_harness2_evidence",
    "control_plane": "test_control_plane_links_trace_to_live_readonly_evidence",
    "data": "test_data_store_links_trace_to_sql_evidence_and_blocker",
    "git": "test_local_git_links_use_readonly_probe",
    "build": "test_release_links_trace_to_bom_and_integration",
    "operational": "test_release_links_trace_to_bom_and_integration",
}


def _verification_method_for(target: str) -> str:
    if target == "git":
        return VERIFICATION_TEST_METHODS["git"]
    if target in ("temporal", "railway", "opencode", "codex"):
        return VERIFICATION_TEST_METHODS["runtime"]
    if target == "harness2":
        return VERIFICATION_TEST_METHODS["verification"]
    if target in ("x-plan", "gitlab", "github"):
        return VERIFICATION_TEST_METHODS["control_plane"]
    if target == "postgresql":
        return VERIFICATION_TEST_METHODS["data"]
    return VERIFICATION_TEST_METHODS["build"]


def _verification_ref(target: str) -> str:
    return f"python3 -m unittest tests.unit.test_service_topology.ServiceTopologyTests.{_verification_method_for(target)} -q"


def _catalog_self_check() -> None:
    seen: set[str] = set()
    for item in SERVICE_CATALOG:
        service_id = item.get("id")
        if not isinstance(service_id, str) or not _ID_RE.match(service_id):
            raise ValueError(f"invalid service id: {service_id!r}")
        if service_id in seen:
            raise ValueError(f"duplicate service id: {service_id}")
        seen.add(service_id)
    for item in SERVICE_CATALOG:
        for target, required, kind in item.get("dependencies", []):
            if target not in seen:
                raise ValueError(f"service {item['id']} depends on unknown service {target}")
            if target == item["id"]:
                raise ValueError(f"service {item['id']} depends on itself")
            if not isinstance(required, bool):
                raise ValueError(f"dependency required must be bool for {item['id']}->{target}")
            if kind not in ("runtime", "build", "data", "verification", "control_plane", "operational"):
                raise ValueError(f"invalid dependency kind {kind!r}")


_catalog_self_check()


# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------


def _sanitize(value: Any, limit: int = MAX_TEXT_CHARS) -> str:
    text = re.sub(r"\s+", " ", str(value if value is not None else "")).strip()
    for pattern, replacement in _CREDENTIAL_PATTERNS:
        text = pattern.sub(replacement, text)
    if limit and len(text) > limit:
        text = text[: max(0, limit - 1)] + "…"
    return text


def _needle(value: Any) -> str | None:
    if value is None:
        return None
    text = _sanitize(value)
    return text or None


def _sha_or_unknown(value: Any) -> str:
    if isinstance(value, str) and _SHA40_RE.match(value):
        return value
    return "UNKNOWN"


def _sha_or_none(value: Any) -> str | None:
    if isinstance(value, str) and _SHA40_RE.match(value):
        return value
    return None


def _sha256_bytes(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    candidate = text.replace("Z", "+00:00") if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _normalize_ts(value: Any) -> str | None:
    parsed = _parse_ts(value)
    if parsed is None:
        return None
    return parsed.strftime("%Y-%m-%dT%H:%M:%SZ")


def _freshness(
    observed_at: str | None,
    as_of: str | None,
    max_age_seconds: int,
    *,
    candidate_match: bool | None = None,
    bound_sha: str | None = None,
    candidate_sha: str | None = None,
) -> tuple[str, str | None]:
    if candidate_match is False:
        return (
            "STALE",
            f"wrong-SHA evidence: bound {bound_sha or 'UNKNOWN'} != current candidate {candidate_sha or 'UNKNOWN'} (not current credit)",
        )
    if not observed_at:
        return "UNKNOWN", "no observed_at timestamp in source/evidence"
    if not as_of:
        return "UNKNOWN", "no reference observed_at for freshness calculation"
    obs = _parse_ts(observed_at)
    ref = _parse_ts(as_of)
    if obs is None or ref is None:
        return "UNKNOWN", "invalid timestamp for freshness calculation"
    age = max(0, int((ref - obs).total_seconds()))
    if age > max_age_seconds:
        return "STALE", f"evidence age {age}s exceeds max_age_seconds {max_age_seconds}"
    return "CURRENT", None


def _read_bytes(path: Path) -> tuple[bytes | None, str | None]:
    try:
        if not path.is_file():
            return None, "file not found"
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            return None, f"file exceeds bound ({size} > {MAX_FILE_BYTES} bytes)"
        return path.read_bytes(), None
    except OSError as exc:
        return None, _sanitize(f"unreadable: {exc}", 200)


def _read_json(path: Path) -> tuple[Any, str | None, str | None]:
    raw, error = _read_bytes(path)
    if raw is None:
        return None, None, error
    digest = _sha256_bytes(raw)
    try:
        return json.loads(raw.decode("utf-8")), digest, None
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, digest, _sanitize(f"invalid JSON: {exc}", 200)


def _read_text(path: Path) -> tuple[str | None, str | None, str | None]:
    raw, error = _read_bytes(path)
    if raw is None:
        return None, None, error
    digest = _sha256_bytes(raw)
    try:
        return raw.decode("utf-8"), digest, None
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace"), digest, None


def _safe_repo_ref(repo_root: Path) -> str:
    return _sanitize(repo_root.name, 120) or "repository"


# ---------------------------------------------------------------------------
# git read-only snapshot
# ---------------------------------------------------------------------------


def _git_readonly(repo_root: Path, args: list[str], timeout: float = 15.0) -> tuple[int, str, str]:
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, "", str(exc)


def _git_snapshot(repo_root: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "available": False,
        "head_sha": "UNKNOWN",
        "branch": None,
        "dirty": None,
        "dirty_count": None,
        "head_ts": None,
        "head_subject": None,
        "repo_ref": _safe_repo_ref(repo_root),
    }
    rc, out, _err = _git_readonly(repo_root, ["rev-parse", "--is-inside-work-tree"])
    if rc != 0 or out.strip() != "true":
        return info
    info["available"] = True
    rc, out, _err = _git_readonly(repo_root, ["rev-parse", "HEAD"])
    if rc == 0 and _SHA40_RE.match(out.strip()):
        info["head_sha"] = out.strip()
    rc, out, _err = _git_readonly(repo_root, ["rev-parse", "--abbrev-ref", "HEAD"])
    if rc == 0 and out.strip():
        info["branch"] = _sanitize(out.strip(), 120)
    rc, out, _err = _git_readonly(repo_root, ["status", "--porcelain=v1", "--untracked-files=normal"])
    if rc == 0:
        lines = [line for line in out.splitlines() if line.strip()]
        info["dirty_count"] = len(lines)
        info["dirty"] = bool(lines)
    rc, out, _err = _git_readonly(repo_root, ["show", "-s", "--format=%cI%n%s", "HEAD"])
    if rc == 0 and out.strip():
        lines = out.splitlines()
        if lines:
            info["head_ts"] = _normalize_ts(lines[0])
        if len(lines) >= 2:
            info["head_subject"] = _sanitize(lines[1], 200)
    rc, out, _err = _git_readonly(repo_root, ["rev-parse", "--git-common-dir"])
    if rc == 0 and out.strip():
        common = Path(out.strip())
        if not common.is_absolute():
            common = (repo_root / common).resolve()
        if common.name == ".git" and common.parent.name:
            info["repo_ref"] = _sanitize(common.parent.name, 120) or info["repo_ref"]
    return info


# ---------------------------------------------------------------------------
# runtime registry, architecture, ownership, contracts, release, evidence
# ---------------------------------------------------------------------------


def parse_runtime_registry(text: str) -> list[dict[str, str]]:
    """Parse the services/endpoints markdown table from RUNTIME_REGISTRY.md."""
    rows: list[dict[str, str]] = []
    in_section = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line.startswith("## "):
            in_section = line.lower() == "## services and endpoints"
            continue
        if not in_section or not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) < 5:
            continue
        if all(set(cell) <= set("-: ") for cell in cells):
            continue
        if cells[0].lower() == "component":
            continue
        rows.append(
            {
                "component": _sanitize(cells[0], 200),
                "endpoint": _sanitize(cells[1], 300),
                "version": _sanitize(cells[2], 300),
                "verification": _sanitize(cells[3], 300),
                "state": _sanitize(cells[4], 400),
            }
        )
    return rows


def _collect_contract_ids(document: Any) -> set[str]:
    found: set[str] = set()
    stack = [document]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, str):
            if _CONTRACT_ID_RE.match(node) and "contracts/" not in node and "://" not in node:
                found.add(node)
    return found


def _discover_contracts(repo_root: Path) -> dict[str, Any]:
    contracts_dir = repo_root / "contracts"
    files: list[dict[str, Any]] = []
    ids: set[str] = set()
    invalid: list[str] = []
    digest_parts: list[str] = []
    if contracts_dir.is_dir():
        for path in sorted(contracts_dir.glob("*.schema.json"), key=lambda p: p.name):
            rel = path.relative_to(repo_root).as_posix()
            data, digest, error = _read_json(path)
            if error or not isinstance(data, dict):
                invalid.append(f"{rel}: {error or 'not an object'}")
                continue
            file_ids = sorted(_collect_contract_ids(data))
            ids.update(file_ids)
            files.append({"path": rel, "sha256": digest, "ids": file_ids})
            if digest:
                digest_parts.append(f"{rel}:{digest}")
    aggregate_digest = _sha256_bytes("\n".join(digest_parts).encode("utf-8")) if digest_parts else None
    return {
        "files": files,
        "file_count": len(files),
        "ids": sorted(ids),
        "invalid": invalid,
        "aggregate_sha256": aggregate_digest,
        "present": bool(files),
    }


def _is_contract_id_candidate(match: str) -> bool:
    if not _CONTRACT_ID_RE.match(match):
        return False
    if any(token in match for token in (".local", ".yaml", ".yml", ".json", ".py", ".md", ".sh", ".sql", ".toml", "http", "://")):
        return False
    return "/" in match or match.endswith(".v1")


def _scan_contract_ids(repo_root: Path, paths: Iterable[str], known_ids: set[str]) -> set[str]:
    found: set[str] = set()
    seen_files = 0
    files: list[Path] = []
    for rel in paths:
        target = repo_root / rel
        if target.is_file():
            files.append(target)
        elif target.is_dir():
            for child in sorted(target.rglob("*"), key=lambda p: p.as_posix()):
                if seen_files + len(files) >= MAX_SCAN_FILES:
                    break
                if child.is_file() and child.suffix.lower() in _SCAN_EXTENSIONS:
                    files.append(child)
    for path in files[:MAX_SCAN_FILES]:
        seen_files += 1
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for match in re.findall(r"(?:alphadev|alpha-wiki|agent-factory|alphadev-analytics|x2b)\.[a-z0-9][a-z0-9_./-]*", text):
            if _is_contract_id_candidate(match) and (match in known_ids or "/" in match):
                found.add(match)
    return found


def _factory_contract_ids(repo_root: Path) -> set[str]:
    found: set[str] = set()
    base = repo_root / "factory"
    if not base.is_dir():
        return found
    scanned = 0
    for path in sorted(base.rglob("*"), key=lambda p: p.as_posix()):
        if scanned >= 800:
            break
        if not path.is_file() or path.suffix.lower() not in {".py", ".json", ".toml", ".md"}:
            continue
        scanned += 1
        try:
            if path.stat().st_size > 1024 * 1024:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for match in _FACTORY_CONTRACT_RE.findall(text):
            if _CONTRACT_ID_RE.match(match):
                found.add(match)
    return found


def _load_evidence_index(
    repo_root: Path,
    evidence_root: Path | None,
) -> tuple[dict[str, Any] | None, str | None, str | None]:
    path = repo_root / "docs" / "operations" / "EVIDENCE_INDEX.json"
    if not path.is_file() and evidence_root is not None:
        candidate = evidence_root / "EVIDENCE_INDEX.json"
        if candidate.is_file():
            path = candidate
    data, digest, error = _read_json(path)
    if error or not isinstance(data, dict) or data.get("schema") != "alpha-wiki.operations.evidence-index/v1":
        return None, digest, error or "evidence index missing or schema mismatch"
    return data, digest, None


def _resolve_evidence_path(
    repo_root: Path,
    evidence_index: dict[str, Any] | None,
    entry_id: str,
    filename: str,
    evidence_root: Path | None,
) -> Path | None:
    candidates: list[Path] = []
    if evidence_index:
        entries = evidence_index.get("entries")
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, dict) or entry.get("id") != entry_id:
                    continue
                raw = entry.get("evidence_path")
                if isinstance(raw, str) and raw:
                    base = Path(raw)
                    if not base.is_absolute():
                        base = repo_root / base
                    if base.is_dir():
                        candidates.append(base / filename)
                    elif base.is_file():
                        if base.name == filename:
                            candidates.append(base)
                        else:
                            candidates.append(base.parent / filename)
                key_files = entry.get("key_files")
                if isinstance(key_files, list) and isinstance(entry.get("evidence_path"), str):
                    base2 = Path(entry["evidence_path"])
                    if not base2.is_absolute():
                        base2 = repo_root / base2
                    for key in key_files:
                        if isinstance(key, str) and Path(key).name == filename:
                            candidates.append(base2 / key if base2.is_dir() else base2.parent / key)
                break
    if evidence_root is not None:
        candidates.extend(
            [
                evidence_root / entry_id / filename,
                evidence_root / filename,
                evidence_root / Path(filename).name,
            ]
        )
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def _receipt_observed_at(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    for key in ("completed_at_utc", "generated_at_utc", "observed_at_utc", "checked_at_utc", "observed_at", "generated_at"):
        value = _normalize_ts(data.get(key))
        if value:
            return value
    repository = data.get("repository") if isinstance(data.get("repository"), dict) else {}
    for key in ("generated_at_utc", "observed_at_utc", "observed_at"):
        value = _normalize_ts(repository.get(key))
        if value:
            return value
    return None


def _receipt_bound_sha(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    for key in ("source_sha", "evaluated_head", "base_head_sha", "candidate_sha"):
        value = _sha_or_none(data.get(key))
        if value:
            return value
    repository = data.get("repository") if isinstance(data.get("repository"), dict) else {}
    for key in ("base_head_sha", "head_sha"):
        value = _sha_or_none(repository.get(key))
        if value:
            return value
    return None


def _load_external_evidence(
    repo_root: Path,
    evidence_index: dict[str, Any] | None,
    evidence_root: Path | None,
) -> dict[str, dict[str, Any]]:
    loaded: dict[str, dict[str, Any]] = {}
    for key, entry_id, filename, expected_schema in EVIDENCE_SPECS:
        ref = _evidence_ref(entry_id, filename)
        path = _resolve_evidence_path(repo_root, evidence_index, entry_id, filename, evidence_root)
        entry: dict[str, Any] = {
            "key": key,
            "ref": ref,
            "entry_id": entry_id,
            "filename": filename,
            "path": path,
            "present": False,
            "data": None,
            "sha256": None,
            "observed_at": None,
            "bound_sha": None,
            "error": None,
        }
        if path is None:
            entry["error"] = "evidence file not found (resolved read-only via EVIDENCE_INDEX/evidence_root)"
        else:
            data, digest, error = _read_json(path)
            entry["sha256"] = digest
            if error:
                entry["error"] = error
            elif not isinstance(data, dict):
                entry["error"] = "evidence JSON is not an object"
            elif expected_schema and data.get("schema") != expected_schema:
                entry["error"] = f"unexpected schema {data.get('schema')!r}; expected {expected_schema!r}"
            else:
                entry["present"] = True
                entry["data"] = data
                entry["observed_at"] = _receipt_observed_at(data)
                entry["bound_sha"] = _receipt_bound_sha(data)
        loaded[key] = entry
    return loaded


def _load_release(repo_root: Path) -> dict[str, Any]:
    manifest_data, manifest_digest, manifest_err = _read_json(repo_root / "release" / "candidate-manifest.json")
    bom_data, bom_digest, bom_err = _read_json(repo_root / "release" / "release-bom.candidate.json")
    receipt_data, receipt_digest, receipt_err = _read_json(repo_root / "release" / "integration-receipt.json")
    manifest_ok = (
        not manifest_err
        and isinstance(manifest_data, dict)
        and manifest_data.get("schema") == "alphadev.platform-candidate-manifest/1"
    )
    bom_ok = (
        not bom_err
        and isinstance(bom_data, dict)
        and bom_data.get("schema_version") == "alphadev.release-bom/1"
    )
    receipt_ok = (
        not receipt_err
        and isinstance(receipt_data, dict)
        and receipt_data.get("schema") == "alphadev.platform-integration/1"
    )
    checks: dict[str, dict[str, Any]] = {}
    if receipt_ok:
        for item in receipt_data.get("checks", []):
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                checks[item["id"]] = item
    not_run: set[str] = set()
    if receipt_ok:
        for item in receipt_data.get("not_run", []):
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                not_run.add(item["id"])
    components = receipt_data.get("components") if receipt_ok and isinstance(receipt_data.get("components"), dict) else {}
    bom_components = bom_data.get("components") if bom_ok and isinstance(bom_data.get("components"), dict) else {}
    manifest_components = (
        manifest_data.get("components") if manifest_ok and isinstance(manifest_data.get("components"), dict) else {}
    )
    observed_at = _normalize_ts(receipt_data.get("observed_at")) if receipt_ok else None
    source_sha = None
    candidate_sha = None
    if manifest_ok:
        source_sha = _sha_or_none(manifest_data.get("source_sha")) or _sha_or_none(manifest_data.get("candidate_sha"))
        candidate_sha = _sha_or_none(manifest_data.get("candidate_sha"))
    if receipt_ok:
        source_sha = _sha_or_none(receipt_data.get("source_sha")) or source_sha
        candidate_sha = _sha_or_none(receipt_data.get("candidate_sha")) or candidate_sha
    return {
        "manifest": manifest_data if manifest_ok else None,
        "bom": bom_data if bom_ok else None,
        "receipt": receipt_data if receipt_ok else None,
        "manifest_digest": manifest_digest,
        "bom_digest": bom_digest,
        "receipt_digest": receipt_digest,
        "manifest_ok": manifest_ok,
        "bom_ok": bom_ok,
        "receipt_ok": receipt_ok,
        "present": manifest_ok and bom_ok and receipt_ok,
        "checks": checks,
        "not_run": not_run,
        "components": components,
        "bom_components": bom_components,
        "manifest_components": manifest_components,
        "observed_at": observed_at,
        "source_sha": source_sha,
        "candidate_sha": candidate_sha,
        "admission_decision": receipt_data.get("admission_decision") if receipt_ok else None,
        "admission_reasons": receipt_data.get("admission_reasons") if receipt_ok and isinstance(receipt_data.get("admission_reasons"), list) else [],
        "errors": [e for e in (manifest_err, bom_err, receipt_err) if e],
    }


def _load_architecture(repo_root: Path) -> dict[str, Any]:
    data, digest, error = _read_json(repo_root / "architecture" / "module-boundaries.json")
    valid = not error and isinstance(data, dict) and data.get("schema") == "alphadev.module-architecture-policy/v1"
    bounded = []
    runtime_services = []
    if valid:
        bounded = [c.get("id") for c in data.get("bounded_contexts", []) if isinstance(c, dict) and isinstance(c.get("id"), str)]
        runtime_services = [
            r.get("id") for r in data.get("runtime_services", []) if isinstance(r, dict) and isinstance(r.get("id"), str)
        ]
    return {
        "data": data if valid else None,
        "digest": digest,
        "valid": valid,
        "error": error,
        "bounded_context_ids": sorted(set(bounded)),
        "runtime_service_ids": sorted(set(runtime_services)),
    }


def _load_ownership(repo_root: Path) -> dict[str, Any]:
    data, digest, error = _read_json(repo_root / "database" / "alphadev" / "ownership.json")
    valid = not error and isinstance(data, dict) and isinstance(data.get("modules"), list)
    migration_count = 0
    if valid:
        migration_count = len(list((repo_root / "database" / "alphadev").glob("*/migrations/*.sql")))
    return {"data": data if valid else None, "digest": digest, "valid": valid, "error": error, "migration_count": migration_count}


def _load_registry(repo_root: Path) -> dict[str, Any]:
    path = repo_root / "docs" / "operations" / "RUNTIME_REGISTRY.md"
    text, digest, error = _read_text(path)
    rows = parse_runtime_registry(text) if text is not None else []
    return {
        "present": text is not None,
        "digest": digest,
        "error": error,
        "rows": rows,
        "by_component": {row["component"]: row for row in rows},
    }


def _derive_facts(
    repo_root: Path,
    *,
    observed_at: str,
    evidence_root: Path | None,
    max_age_seconds: int,
    use_evidence_index: bool,
) -> dict[str, Any]:
    git = _git_snapshot(repo_root)
    repo_ref = git["repo_ref"]
    candidate_sha = _sha_or_none(git["head_sha"])
    registry = _load_registry(repo_root)
    architecture = _load_architecture(repo_root)
    ownership = _load_ownership(repo_root)
    contracts = _discover_contracts(repo_root)
    release = _load_release(repo_root)
    evidence_index: dict[str, Any] | None = None
    evidence_index_digest: str | None = None
    evidence_index_error: str | None = None
    if use_evidence_index:
        evidence_index, evidence_index_digest, evidence_index_error = _load_evidence_index(repo_root, evidence_root)
    evidence = _load_external_evidence(repo_root, evidence_index, evidence_root)

    runtime_doc = evidence["runtime"]["data"] if evidence["runtime"]["present"] else None
    runtime: dict[str, Any] = {
        "present": isinstance(runtime_doc, dict),
        "ref": RUNTIME_REF,
        "observed_at": evidence["runtime"]["observed_at"],
        "bound_sha": evidence["runtime"]["bound_sha"],
        "queues": {},
        "pollers": {},
        "all_zero_pollers": False,
        "any_pollers": False,
        "railway_services": {},
        "runtime_deployment_status": None,
        "runtime_deployment_stopped": None,
        "harness_deployment_status": None,
        "harness_api_ok": None,
        "harness2_auth_status": None,
        "harness2_auth_error_code": None,
        "harness2_profile_exit": None,
        "local_tools": {},
        "checks": {},
        "verdict": {},
    }
    if isinstance(runtime_doc, dict):
        temporal = runtime_doc.get("temporal") if isinstance(runtime_doc.get("temporal"), dict) else {}
        queues = temporal.get("queues") if isinstance(temporal.get("queues"), dict) else {}
        runtime["queues"] = queues
        for queue, details in sorted(queues.items()):
            if not isinstance(details, dict):
                continue
            total = 0
            for direction in ("workflow", "activity"):
                part = details.get(direction) if isinstance(details.get(direction), dict) else {}
                count = part.get("poller_count")
                if isinstance(count, int) and not isinstance(count, bool):
                    total += count
            runtime["pollers"][str(queue)] = total
        if runtime["pollers"]:
            runtime["all_zero_pollers"] = all(value == 0 for value in runtime["pollers"].values())
            runtime["any_pollers"] = any(value > 0 for value in runtime["pollers"].values())
        railway = runtime_doc.get("railway") if isinstance(runtime_doc.get("railway"), dict) else {}
        services = railway.get("services") if isinstance(railway.get("services"), dict) else {}
        runtime["railway_services"] = services
        runtime_svc = services.get("agent-factory-runtime") if isinstance(services.get("agent-factory-runtime"), dict) else {}
        harness_svc = services.get("agent-factory-harness") if isinstance(services.get("agent-factory-harness"), dict) else {}
        runtime_dep = runtime_svc.get("latest_deployment") if isinstance(runtime_svc.get("latest_deployment"), dict) else {}
        harness_dep = harness_svc.get("latest_deployment") if isinstance(harness_svc.get("latest_deployment"), dict) else {}
        runtime["runtime_deployment_status"] = runtime_dep.get("status") if isinstance(runtime_dep.get("status"), str) else None
        runtime["runtime_deployment_stopped"] = (
            runtime_dep.get("deployment_stopped") if isinstance(runtime_dep.get("deployment_stopped"), bool) else None
        )
        runtime["harness_deployment_status"] = harness_dep.get("status") if isinstance(harness_dep.get("status"), str) else None
        checks = runtime_doc.get("checks") if isinstance(runtime_doc.get("checks"), dict) else {}
        runtime["checks"] = checks
        harness_api_codes = []
        for key in ("harness_api_localhost", "harness_local_api_ssh", "runtime_private_dns_api_ssh"):
            item = checks.get(key)
            if isinstance(item, dict) and isinstance(item.get("exit_code"), int):
                harness_api_codes.append(item["exit_code"])
        runtime["harness_api_ok"] = bool(harness_api_codes) and all(code == 0 for code in harness_api_codes)
        auth = checks.get("harness2_auth_status")
        if isinstance(auth, dict):
            parsed = auth.get("parsed") if isinstance(auth.get("parsed"), dict) else {}
            runtime["harness2_auth_status"] = parsed.get("status") if isinstance(parsed.get("status"), str) else None
            error = parsed.get("error") if isinstance(parsed.get("error"), dict) else {}
            runtime["harness2_auth_error_code"] = error.get("code") if isinstance(error.get("code"), str) else None
        profile = checks.get("harness2_profile_check")
        if isinstance(profile, dict) and isinstance(profile.get("exit_code"), int):
            runtime["harness2_profile_exit"] = profile["exit_code"]
        tools = runtime_doc.get("local_tools") if isinstance(runtime_doc.get("local_tools"), dict) else {}
        for name, item in tools.items():
            if isinstance(item, dict):
                runtime["local_tools"][str(name)] = {
                    "exit_code": item.get("exit_code") if isinstance(item.get("exit_code"), int) else None,
                    "finished_at_utc": _normalize_ts(item.get("finished_at_utc")),
                    "version": _sanitize(item.get("sanitized_output"), 120) if isinstance(item.get("sanitized_output"), str) else None,
                }
        verdict = runtime_doc.get("verdict") if isinstance(runtime_doc.get("verdict"), dict) else {}
        runtime["verdict"] = verdict

    xplan_auth = evidence["xplan_auth"]["data"] if evidence["xplan_auth"]["present"] else None
    xplan_snapshot = evidence["xplan_snapshot"]["data"] if evidence["xplan_snapshot"]["present"] else None
    xplan_recon = evidence["xplan_recon"]["data"] if evidence["xplan_recon"]["present"] else None
    gitlab_doc = evidence["gitlab_live"]["data"] if evidence["gitlab_live"]["present"] else None
    xplan: dict[str, Any] = {
        "auth_present": isinstance(xplan_auth, dict),
        "auth_checked_at": evidence["xplan_auth"]["observed_at"],
        "read_auth_verified": False,
        "snapshot_present": isinstance(xplan_snapshot, dict),
        "snapshot_ok": False,
        "snapshot_issue_count": None,
        "recon_present": isinstance(xplan_recon, dict),
        "recon_writes_performed": None,
        "recon_live_calls_performed": None,
        "gitlab_present": isinstance(gitlab_doc, dict),
        "gitlab_checked_at": evidence["gitlab_live"]["observed_at"],
        "gitlab_read_verified": False,
    }
    if isinstance(xplan_auth, dict):
        probes = xplan_auth.get("probes") if isinstance(xplan_auth.get("probes"), dict) else {}
        statuses = [p.get("status") for p in probes.values() if isinstance(p, dict) and isinstance(p.get("status"), int)]
        xplan["read_auth_verified"] = bool(xplan_auth.get("key_present")) and any(code == 200 for code in statuses)
    if isinstance(xplan_snapshot, dict):
        xplan["snapshot_ok"] = xplan_snapshot.get("board_status") == 200 and xplan_snapshot.get("project_status") == 200
        count = xplan_snapshot.get("issue_count")
        xplan["snapshot_issue_count"] = count if isinstance(count, int) and not isinstance(count, bool) else None
    if isinstance(xplan_recon, dict):
        xplan["recon_writes_performed"] = xplan_recon.get("writes_performed") if isinstance(xplan_recon.get("writes_performed"), bool) else None
        xplan["recon_live_calls_performed"] = (
            xplan_recon.get("live_calls_performed") if isinstance(xplan_recon.get("live_calls_performed"), bool) else None
        )
    if isinstance(gitlab_doc, dict):
        probes = gitlab_doc.get("probes") if isinstance(gitlab_doc.get("probes"), dict) else {}
        codes = [p.get("returncode") for p in probes.values() if isinstance(p, dict) and isinstance(p.get("returncode"), int)]
        xplan["gitlab_read_verified"] = any(code == 0 for code in codes)

    sql_summary_doc = evidence["sql_summary"]["data"] if evidence["sql_summary"]["present"] else None
    sql_blocker_doc = evidence["sql_blocker"]["data"] if evidence["sql_blocker"]["present"] else None
    sql: dict[str, Any] = {
        "summary_present": isinstance(sql_summary_doc, dict),
        "summary_observed_at": evidence["sql_summary"]["observed_at"],
        "summary_source_sha": evidence["sql_summary"]["bound_sha"],
        "local_replay_pass": False,
        "static_pass": False,
        "local_replay_status": None,
        "live_blocked": False,
        "blocker_code": None,
        "blocker_observed_at": evidence["sql_blocker"]["observed_at"],
        "blocker_present": isinstance(sql_blocker_doc, dict),
    }
    if isinstance(sql_summary_doc, dict):
        replay = sql_summary_doc.get("local_disposable_replay")
        sql["local_replay_status"] = replay if isinstance(replay, str) else None
        sql["local_replay_pass"] = replay == "PASS"
        sql["static_pass"] = (
            sql_summary_doc.get("data_boundaries_validate_status") == 0
            and sql_summary_doc.get("data_boundaries_replay_status") == 0
        )
        if sql_summary_doc.get("x2b_live_catalog") == "BLOCKED":
            sql["live_blocked"] = True
            sql["blocker_code"] = "X2B_LIVE_CATALOG_BLOCKED"
    if isinstance(sql_blocker_doc, dict):
        status = sql_blocker_doc.get("x2b_live_catalog_status")
        if status == "BLOCKED":
            sql["live_blocked"] = True
        blocker = sql_blocker_doc.get("blocker") if isinstance(sql_blocker_doc.get("blocker"), dict) else {}
        if isinstance(blocker.get("code"), str):
            sql["blocker_code"] = blocker["code"]

    final_doc = evidence["final_qa"]["data"] if evidence["final_qa"]["present"] else None
    gov_qual_doc = evidence["governance_qual"]["data"] if evidence["governance_qual"]["present"] else None
    arch_qual_doc = evidence["architecture_qual"]["data"] if evidence["architecture_qual"]["present"] else None
    qualification: dict[str, Any] = {
        "final_present": isinstance(final_doc, dict),
        "final_observed_at": evidence["final_qa"]["observed_at"],
        "final_verdict": final_doc.get("final_verdict") if isinstance(final_doc, dict) else None,
        "final_admission": final_doc.get("release_admission") if isinstance(final_doc, dict) else None,
        "coverage_ci_workflow": None,
        "governance_qual_present": isinstance(gov_qual_doc, dict),
        "governance_qual_observed_at": evidence["governance_qual"]["observed_at"],
        "governance_verdict": gov_qual_doc.get("verdict") if isinstance(gov_qual_doc, dict) else None,
        "architecture_qual_present": isinstance(arch_qual_doc, dict),
        "architecture_verdict": arch_qual_doc.get("verdict") if isinstance(arch_qual_doc, dict) else None,
    }
    if isinstance(final_doc, dict):
        coverage_checks = final_doc.get("coverage_ci_checks") if isinstance(final_doc.get("coverage_ci_checks"), dict) else {}
        workflow = coverage_checks.get("workflow")
        qualification["coverage_ci_workflow"] = workflow if isinstance(workflow, str) else None

    return {
        "git": git,
        "repo_ref": repo_ref,
        "candidate_sha": candidate_sha,
        "observed_at": observed_at,
        "max_age_seconds": max_age_seconds,
        "registry": registry,
        "architecture": architecture,
        "ownership": ownership,
        "contracts": contracts,
        "release": release,
        "evidence_index": evidence_index,
        "evidence_index_digest": evidence_index_digest,
        "evidence_index_error": evidence_index_error,
        "evidence": evidence,
        "runtime": runtime,
        "xplan": xplan,
        "sql": sql,
        "qualification": qualification,
    }


# ---------------------------------------------------------------------------
# derived service records, dependencies and sources
# ---------------------------------------------------------------------------


def _paths_present(repo_root: Path, paths: Iterable[str]) -> tuple[bool, list[str]]:
    checked: list[str] = []
    missing: list[str] = []
    for rel in paths:
        checked.append(rel)
        target = repo_root / rel
        if not target.exists():
            missing.append(rel)
    return (bool(checked) and not missing), missing


def _release_check_status(release: Mapping[str, Any], check_id: str) -> tuple[str, str | None]:
    checks = release.get("checks") if isinstance(release.get("checks"), Mapping) else {}
    item = checks.get(check_id) if isinstance(checks, Mapping) else None
    if not isinstance(item, dict):
        return "NOT_RUN", None
    status = item.get("status") if item.get("status") in QUALIFICATION_STATUSES + ("PASS",) else "UNKNOWN"
    detail = item.get("detail") if isinstance(item.get("detail"), str) else None
    return str(status), _sanitize(detail, 240) if detail else None


def _release_info(service: Mapping[str, Any], facts: Mapping[str, Any]) -> dict[str, Any]:
    release = facts["release"]
    git = facts["git"]
    candidate_sha = facts["candidate_sha"]
    repo_mode = service.get("repo_mode")
    rc = service.get("release_component")
    info: dict[str, Any] = {
        "repository_ref": None,
        "git_sha": "UNKNOWN",
        "artifact_digest": None,
        "release_component": rc,
        "bound_sha": None,
        "candidate_match": None,
        "observed_at": None,
        "co_located": None,
        "source_refs": [],
        "notes": [],
    }
    if repo_mode == "release" and isinstance(rc, str) and release.get("present"):
        comp_release = release["components"].get(rc) if isinstance(release["components"].get(rc), dict) else {}
        comp_bom = release["bom_components"].get(rc) if isinstance(release["bom_components"].get(rc), dict) else {}
        comp_manifest = release["manifest_components"].get(rc) if isinstance(release["manifest_components"].get(rc), dict) else {}
        git_sha = _sha_or_none(comp_bom.get("git_sha")) or _sha_or_none(comp_release.get("git_sha")) or _sha_or_none(
            comp_manifest.get("git_sha")
        )
        artifact = comp_bom.get("artifact_digest") if isinstance(comp_bom.get("artifact_digest"), str) and comp_bom.get("artifact_digest", "").startswith("sha256:") else None
        co_located = comp_release.get("co_located") if isinstance(comp_release.get("co_located"), bool) else comp_manifest.get("kind") == "co-located"
        if co_located is False:
            repo_name = comp_manifest.get("repo_name") if isinstance(comp_manifest.get("repo_name"), str) else None
            info["repository_ref"] = repo_name or (f"alphadev-{rc}" if rc else None)
            info["candidate_match"] = None
        else:
            info["repository_ref"] = facts["repo_ref"]
            if git_sha and candidate_sha:
                info["candidate_match"] = git_sha == candidate_sha
            else:
                info["candidate_match"] = None
        info["git_sha"] = git_sha or "UNKNOWN"
        info["artifact_digest"] = artifact
        info["bound_sha"] = git_sha
        info["observed_at"] = release.get("observed_at")
        info["co_located"] = co_located
        info["source_refs"] = [
            f"release/candidate-manifest.json#components.{rc}",
            f"release/release-bom.candidate.json#components.{rc}",
            f"release/integration-receipt.json#components.{rc}",
        ]
    elif repo_mode == "current":
        info["repository_ref"] = facts["repo_ref"]
        info["git_sha"] = candidate_sha or "UNKNOWN"
        info["bound_sha"] = candidate_sha
        info["candidate_match"] = True if candidate_sha else None
        info["observed_at"] = git["head_ts"] or facts["observed_at"]
        info["source_refs"] = []
    if service.get("id") == "contracts" and facts["contracts"]["present"]:
        info["source_refs"].append("contracts/*.schema.json")
    if service.get("id") == "git" and git["available"]:
        info["source_refs"].append(LOCAL_GIT_PROBE_REF)
    return info


def _service_contracts(service: Mapping[str, Any], facts: Mapping[str, Any]) -> dict[str, list[str]]:
    contracts = facts["contracts"]
    all_ids = set(contracts["ids"])
    evidence_index = facts.get("evidence_index")
    if isinstance(evidence_index, dict) and isinstance(evidence_index.get("schema"), str):
        all_ids.add(evidence_index["schema"])
    known = set(all_ids)
    known.update(facts.get("factory_contract_ids") or [])
    scan_paths = service.get("consume_paths") if isinstance(service.get("consume_paths"), list) else (service.get("source_paths") or [])
    source_matches = _scan_contract_ids_for_facts(facts, service["id"], scan_paths, known)
    if service.get("provided_mode") == "all_schema_ids":
        provided = sorted(contracts["ids"])
    elif service.get("provided_mode") == "factory_source":
        provided = sorted(facts.get("factory_contract_ids", set()))
    elif service.get("provided_mode") == "source_literals":
        configured = set(service.get("provided_contracts", []))
        provided = sorted(value for value in configured if value in known or value in source_matches)
    else:
        provided = sorted(value for value in set(service.get("provided_contracts", [])) if value in known or value in source_matches)
    if service["id"] == "contracts":
        consumed: list[str] = []
    else:
        consumed = sorted(source_matches - set(provided))
    return {"provided": provided, "consumed": consumed}


def _scan_contract_ids_for_facts(
    facts: Mapping[str, Any],
    service_id: str,
    scan_paths: Iterable[str],
    known: set[str],
) -> set[str]:
    cache = facts.get("_scan_cache")
    if not isinstance(cache, dict):
        return set()
    cache_key = (service_id, tuple(scan_paths))
    if cache_key in cache:
        return set(cache[cache_key])
    repo_root = facts["_repo_root"]
    found = _scan_contract_ids(repo_root, scan_paths, known)
    cache[cache_key] = found
    return found


def _prepare_facts(
    repo_root: Path,
    *,
    observed_at: str,
    evidence_root: Path | None,
    max_age_seconds: int,
    use_evidence_index: bool,
) -> dict[str, Any]:
    facts = _derive_facts(
        repo_root,
        observed_at=observed_at,
        evidence_root=evidence_root,
        max_age_seconds=max_age_seconds,
        use_evidence_index=use_evidence_index,
    )
    facts["_repo_root"] = repo_root
    facts["_scan_cache"] = {}
    facts["factory_contract_ids"] = _factory_contract_ids(repo_root)
    return facts


def _runtime_record(
    health: str,
    readiness: str,
    observed_at: str | None,
    *,
    evidence_ref: str | None = None,
    reason: str | None = None,
    evidence_refs: Iterable[str] = (),
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "health": _sanitize(health, 200) or "UNKNOWN",
        "readiness": readiness if readiness in READINESS_STATUSES else "UNKNOWN",
        "observed_at": observed_at,
    }
    if evidence_ref:
        record["evidence_ref"] = _sanitize(evidence_ref, 300)
    extra = sorted({_sanitize(item, 300) for item in evidence_refs if isinstance(item, str) and item})
    if extra:
        record["evidence_refs"] = extra
    if reason:
        record["reason"] = _sanitize(reason, 400)
    return record


def _performance_record() -> dict[str, Any]:
    return {
        "latency_p50_ms": None,
        "latency_p95_ms": None,
        "error_rate": None,
        "recovery_time_ms": None,
        "measurement_status": "NOT_RUN",
        "reason": "No latency/error/recovery measurement recorded in local evidence; live performance probes were not run.",
    }


def _qualification_record(static: str, local: str, live: str, e2e: str) -> dict[str, str]:
    def _norm(value: str) -> str:
        return value if value in QUALIFICATION_STATUSES else "UNKNOWN"

    return {
        "static": _norm(static),
        "local_integration": _norm(local),
        "live_integration": _norm(live),
        "end_to_end": _norm(e2e),
    }


def _derive_service_profile(service: Mapping[str, Any], facts: Mapping[str, Any], repo_root: Path) -> dict[str, Any]:
    sid = service["id"]
    runtime = facts["runtime"]
    xplan = facts["xplan"]
    sql = facts["sql"]
    release = facts["release"]
    qualification = facts["qualification"]
    git = facts["git"]
    paths_ok, missing_paths = _paths_present(repo_root, service.get("source_paths", []))
    static = "PASS" if (paths_ok and (not service.get("source_paths") or not facts["contracts"]["invalid"])) else "UNKNOWN"
    if service.get("source_paths") and not paths_ok:
        static = "UNKNOWN" if not paths_ok else static
    notes: list[str] = []
    evidence_refs: list[str] = []
    readiness = "UNKNOWN"
    health = "UNKNOWN"
    runtime_observed_at: str | None = None
    runtime_evidence_ref: str | None = None
    runtime_reason: str | None = None
    local = "NOT_RUN"
    live = "NOT_RUN"
    e2e = "NOT_RUN"
    component_test_status = "NOT_RUN"
    release_component = service.get("release_component")

    if service.get("registry_rows"):
        evidence_refs.append(RUNTIME_REGISTRY_REF)
    for ctx_id in service.get("bounded_contexts", []):
        evidence_refs.append(f"{MODULE_BOUNDARIES_REF}#bounded_contexts.{ctx_id}")
    for runtime_id in service.get("runtime_service_ids", []):
        evidence_refs.append(f"{MODULE_BOUNDARIES_REF}#runtime_services.{runtime_id}")
    if service.get("source_paths"):
        notes.append("Mapped source paths checked read-only; static PASS means local files/schemas parsed or present, not runtime proof.")
    if missing_paths:
        notes.append(f"Missing mapped source path(s): {', '.join(missing_paths[:6])}.")

    if release_component and release.get("present"):
        component_test_status, component_detail = _release_check_status(release, f"component_test.{release_component}")
        if component_detail:
            notes.append(f"Release component test {release_component}: {component_test_status} ({component_detail}).")
        evidence_refs.append(f"release/integration-receipt.json#checks.component_test.{release_component}")
    elif isinstance(release_component, str):
        notes.append(f"Release candidate evidence missing for component {release_component}; fields stay NOT_RUN/UNKNOWN.")

    def release_quality_for_component() -> str:
        if component_test_status == "PASS":
            return "PASS"
        if component_test_status == "PARTIAL":
            return "PARTIAL"
        if component_test_status == "FAIL":
            return "FAIL"
        return "NOT_RUN"

    if sid == "contracts":
        static = "PASS" if (facts["contracts"]["present"] and not facts["contracts"]["invalid"]) else ("FAIL" if facts["contracts"]["invalid"] else "UNKNOWN")
        local = release_quality_for_component() if component_test_status in ("PASS", "PARTIAL", "FAIL") else "NOT_RUN"
        readiness = "DEGRADED" if facts["contracts"]["present"] else "UNKNOWN"
        health = "LOCAL_SCHEMA_CANDIDATE_VERIFIED" if facts["contracts"]["present"] else "SCHEMA_FILES_MISSING"
        runtime_observed_at = release.get("observed_at") or git.get("head_ts") or facts["observed_at"]
        runtime_evidence_ref = "contracts/*.schema.json"
        runtime_reason = "Schema files parsed locally; release candidate only (not published/runtime deployment)."
        if facts["contracts"]["file_count"]:
            notes.append(f"Parsed {facts['contracts']['file_count']} contract schema file(s); invalid={len(facts['contracts']['invalid'])}.")
        evidence_refs.extend(["contracts/*.schema.json", release_component_ref(service, "contracts")])
        if release.get("present"):
            evidence_refs.extend([
                "release/integration-receipt.json#checks.contract_pins",
                "release/integration-receipt.json#checks.dependency_graph",
            ])
    elif sid == "governance":
        local = release_quality_for_component()
        if component_test_status == "PASS":
            local = "PASS"
        readiness = "DEGRADED" if paths_ok else "UNKNOWN"
        health = "LOCAL_TOOLS_RELEASE_CANDIDATE_ONLY" if paths_ok else "GOVERNANCE_SOURCE_MISSING"
        runtime_observed_at = release.get("observed_at") or git.get("head_ts") or facts["observed_at"]
        runtime_evidence_ref = release_component_ref(service, "governance")
        runtime_reason = "Local governance tools and release candidate test evidence only; live DB link blocked and real-repo qualification not achieved."
        evidence_refs.append(release_component_ref(service, "governance"))
        if release.get("present"):
            evidence_refs.append("release/integration-receipt.json#checks.component_test.governance")
        if qualification["governance_qual_present"]:
            evidence_refs.append(GOVERNANCE_QUAL_REF)
            notes.append(f"Governance qualification verdict={qualification['governance_verdict'] or 'UNKNOWN'} (historical receipt, not current-HEAD pass credit).")
    elif sid == "agent-factory":
        if component_test_status == "PASS":
            if "factory_full_offline_sync" in release.get("not_run", set()):
                local = "PARTIAL"
                notes.append("Release component layout tests PASS; factory_full_offline_sync/full harness tests NOT_RUN (offline dependency gap).")
            else:
                local = "PASS"
        else:
            local = release_quality_for_component()
        runtime_blocked = bool(runtime["present"]) and (
            runtime.get("runtime_deployment_status") in ("CRASHED", "FAILED", "REMOVED")
            or runtime.get("runtime_deployment_stopped") is True
            or runtime.get("all_zero_pollers")
        )
        runtime_observed_at = runtime.get("observed_at")
        runtime_evidence_ref = RUNTIME_REF
        if runtime_blocked:
            readiness = "BLOCKED"
            health = "RUNTIME_DEPLOYMENT_CRASHED_AND_ZERO_POLLERS"
            runtime_reason = "Railway runtime deployment CRASHED and Temporal queues report 0 pollers (EX-02); owner-authorized redeploy required."
            live = "BLOCKED"
            e2e = "BLOCKED"
        elif runtime["present"]:
            readiness = "DEGRADED"
            health = "RUNTIME_EVIDENCE_PRESENT_NOT_HEALTHY_PROVEN"
            runtime_reason = "Runtime evidence present; no healthy live execution proven."
            live = "PARTIAL"
        else:
            readiness = "UNKNOWN"
            health = "NO_LIVE_RUNTIME_EVIDENCE"
            runtime_reason = "Runtime receipt missing; live runtime remains UNKNOWN/NOT_RUN."
        evidence_refs.extend([RUNTIME_REF, release_component_ref(service, "agent_factory")])
        if release.get("present"):
            evidence_refs.append("release/integration-receipt.json#checks.component_test.agent_factory")
    elif sid == "temporal":
        if runtime["present"]:
            runtime_observed_at = runtime.get("observed_at")
            runtime_evidence_ref = RUNTIME_REF
            if runtime.get("all_zero_pollers"):
                readiness = "DEGRADED"
                health = "API_REACHABLE_ZERO_POLLERS"
                runtime_reason = "Queues describe succeeded but all queues report 0 pollers; execution cannot proceed (EX-02)."
                live = "PARTIAL"
                e2e = "BLOCKED"
            elif runtime.get("any_pollers"):
                readiness = "READY"
                health = "API_REACHABLE_POLLERS_PRESENT"
                runtime_reason = "Queues describe succeeded and at least one poller is present."
                live = "PASS"
            else:
                readiness = "UNKNOWN"
                health = "QUEUE_DATA_INCOMPLETE"
                runtime_reason = "Runtime receipt present but queue poller data is incomplete."
            evidence_refs.extend([RUNTIME_REF, f"{RUNTIME_REF}#temporal.queues"])
        else:
            runtime_observed_at = None
            runtime_evidence_ref = RUNTIME_REF
            readiness = "UNKNOWN"
            health = "NO_LIVE_PROBE_EVIDENCE"
            runtime_reason = "Runtime probe receipt missing; Temporal Cloud live state UNKNOWN."
            live = "UNKNOWN"
            e2e = "NOT_RUN"
            evidence_refs.append(RUNTIME_REF)
    elif sid == "railway":
        if runtime["present"]:
            runtime_observed_at = runtime.get("observed_at")
            runtime_evidence_ref = RUNTIME_REF
            dep_status = runtime.get("runtime_deployment_status")
            stopped = runtime.get("runtime_deployment_stopped")
            harness_api_ok = runtime.get("harness_api_ok")
            if dep_status in ("CRASHED", "FAILED", "REMOVED") or stopped is True:
                readiness = "BLOCKED"
                health = "RUNTIME_DEPLOYMENT_CRASHED_HARNESS_RESTART_LOOP"
                runtime_reason = "Runtime deployment CRASHED/stopped; harness restarting and /api/agents unreachable (EX-02)."
                live = "BLOCKED"
                e2e = "BLOCKED"
            elif dep_status == "SUCCESS" and harness_api_ok is True:
                readiness = "READY"
                health = "DEPLOYMENTS_SUCCESS_API_OK"
                live = "PASS"
            else:
                readiness = "DEGRADED"
                health = "DEPLOYMENT_EVIDENCE_PARTIAL_OR_UNHEALTHY"
                runtime_reason = "Railway deployment metadata present; health not fully proven."
                live = "PARTIAL"
            evidence_refs.extend([RUNTIME_REF, f"{RUNTIME_REF}#railway.services"])
        else:
            runtime_observed_at = None
            runtime_evidence_ref = RUNTIME_REF
            readiness = "UNKNOWN"
            health = "NO_LIVE_PROBE_EVIDENCE"
            runtime_reason = "Runtime probe receipt missing; Railway live state UNKNOWN."
            live = "UNKNOWN"
            evidence_refs.append(RUNTIME_REF)
    elif sid == "harness2":
        if runtime["present"]:
            runtime_observed_at = runtime.get("observed_at")
            runtime_evidence_ref = RUNTIME_REF
            auth_status = runtime.get("harness2_auth_status")
            profile_exit = runtime.get("harness2_profile_exit")
            if profile_exit == 0:
                local = "PASS"
                notes.append("Offline Harness² profile check exit=0 (39/39 recorded in receipt); offline scope only.")
            if auth_status == "BLOCKED" or (profile_exit is not None and profile_exit != 0 and auth_status is None):
                readiness = "BLOCKED"
                error_code = runtime.get("harness2_auth_error_code") or "AUTH_BLOCKED"
                health = f"LIVE_AUTH_BLOCKED_OFFLINE_PROFILE_{'PASS' if profile_exit == 0 else 'UNKNOWN'}"
                runtime_reason = f"Harness² live auth BLOCKED ({error_code}); SSH/Vault identity unavailable; live independent verification NOT_RUN."
                live = "BLOCKED"
                e2e = "BLOCKED"
            elif auth_status == "PASS":
                readiness = "DEGRADED"
                health = "PROFILE_AND_AUTH_RECEIPT_PRESENT"
                runtime_reason = "Harness² receipt present; live independent verification still not executed by collector."
                live = "PARTIAL"
            else:
                readiness = "UNKNOWN"
                health = "NO_HARNESS2_AUTH_RESULT"
                runtime_reason = "Harness² auth status not present in runtime receipt."
                live = "UNKNOWN"
            evidence_refs.extend([RUNTIME_REF, f"{RUNTIME_REF}#checks.harness2_auth_status"])
        else:
            readiness = "UNKNOWN"
            health = "NO_LIVE_PROBE_EVIDENCE"
            runtime_reason = "Runtime receipt missing; Harness² live state UNKNOWN."
            live = "UNKNOWN"
            evidence_refs.append(RUNTIME_REF)
        if paths_ok:
            evidence_refs.append("scripts/harness2_alpha_wiki.py")
    elif sid == "x-plan":
        if xplan["auth_present"]:
            runtime_observed_at = xplan.get("auth_checked_at")
            runtime_evidence_ref = XPLAN_AUTH_REF
            if xplan["read_auth_verified"]:
                readiness = "DEGRADED"
                health = "READ_ONLY_AUTH_VERIFIED_WRITES_NOT_AUTHORIZED"
                runtime_reason = "Read-only X-Plan/ITSPlan API auth verified via existing credential; write/reconciliation authorization absent; no live probe by this collector."
                live = "PARTIAL"
                e2e = "BLOCKED"
            else:
                readiness = "BLOCKED"
                health = "AUTH_UNVERIFIED"
                runtime_reason = "X-Plan evidence present but read-only API auth not verified."
                live = "BLOCKED"
                e2e = "BLOCKED"
            evidence_refs.extend([XPLAN_AUTH_REF])
        else:
            runtime_observed_at = None
            runtime_evidence_ref = XPLAN_AUTH_REF
            readiness = "UNKNOWN"
            health = "NO_LIVE_PROBE_EVIDENCE"
            runtime_reason = "X-Plan evidence missing; live auth/readiness UNKNOWN."
            live = "UNKNOWN"
            evidence_refs.append(XPLAN_AUTH_REF)
        if xplan["snapshot_present"]:
            evidence_refs.append(XPLAN_SNAPSHOT_REF)
        if xplan["recon_present"] and xplan.get("recon_writes_performed") is False:
            local = "PARTIAL"
            notes.append("Read-only reconciliation receipt present (NO_CHANGE; writes_performed=false); write path not authorized/tested.")
            evidence_refs.append(XPLAN_RECON_REF)
        elif xplan["recon_present"]:
            local = "NOT_RUN"
        evidence_refs.extend(["tools/xplan_reconcile.py", "contracts/xplan-sync.schema.json"])
    elif sid == "gitlab":
        if xplan["gitlab_present"]:
            runtime_observed_at = xplan.get("gitlab_checked_at")
            runtime_evidence_ref = GITLAB_LIVE_REF
            if xplan["gitlab_read_verified"]:
                readiness = "DEGRADED"
                health = "READ_ONLY_API_VERIFIED"
                runtime_reason = "GitLab read-only API verified via existing approved config; write operations not exercised/authorized; no live probe by this collector."
                live = "PARTIAL"
            else:
                readiness = "BLOCKED"
                health = "READ_ONLY_API_NOT_VERIFIED"
                runtime_reason = "GitLab evidence present but read-only probes did not verify access."
                live = "BLOCKED"
            evidence_refs.append(GITLAB_LIVE_REF)
        else:
            runtime_observed_at = None
            runtime_evidence_ref = GITLAB_LIVE_REF
            readiness = "UNKNOWN"
            health = "NO_LIVE_PROBE_EVIDENCE"
            runtime_reason = "GitLab live evidence missing; state UNKNOWN."
            live = "UNKNOWN"
            evidence_refs.append(GITLAB_LIVE_REF)
    elif sid == "github":
        readiness = "UNKNOWN"
        health = "NO_LIVE_PROBE_EVIDENCE"
        runtime_reason = "No live GitHub probe evidence; release presence documented only; live API not queried."
        live = "NOT_RUN"
        runtime_observed_at = None
        runtime_evidence_ref = RUNTIME_REGISTRY_REF
        evidence_refs.append(RUNTIME_REGISTRY_REF)
    elif sid == "postgresql":
        if sql["blocker_present"] or sql["summary_present"]:
            runtime_observed_at = sql.get("blocker_observed_at") or sql.get("summary_observed_at")
            runtime_evidence_ref = SQL_BLOCKER_REF if sql["blocker_present"] else SQL_SUMMARY_REF
            if sql["live_blocked"]:
                readiness = "BLOCKED"
                health = "LIVE_CATALOG_BLOCKED_DISPOSABLE_LOCAL_ONLY"
                runtime_reason = f"Live PostgreSQL catalog blocked ({sql.get('blocker_code') or 'OWNER_DSN_AUTHORIZATION_REQUIRED'}); no connection attempted; disposable local replay only."
                live = "BLOCKED"
                e2e = "BLOCKED"
            else:
                readiness = "UNKNOWN"
                health = "LIVE_DB_NOT_PROBED"
                runtime_reason = "SQL evidence present but live database state not verified."
                live = "NOT_RUN"
            if sql["local_replay_pass"]:
                source_sha = sql.get("summary_source_sha")
                if source_sha and facts["candidate_sha"] and source_sha != facts["candidate_sha"]:
                    local = "PARTIAL"
                    notes.append(f"Disposable PostgreSQL replay PASS recorded at historical SHA {source_sha[:12]}; not current-HEAD credit; live DB BLOCKED.")
                else:
                    local = "PASS"
            elif sql["summary_present"]:
                local = "NOT_RUN"
            evidence_refs.extend([SQL_SUMMARY_REF, SQL_BLOCKER_REF])
        else:
            runtime_observed_at = None
            runtime_evidence_ref = SQL_SUMMARY_REF
            readiness = "UNKNOWN"
            health = "NO_SQL_EVIDENCE"
            runtime_reason = "SQL/DB evidence missing; live database state UNKNOWN/NOT_RUN."
            live = "UNKNOWN"
            evidence_refs.extend([SQL_SUMMARY_REF, SQL_BLOCKER_REF])
        if paths_ok:
            evidence_refs.append("database/alphadev/ownership.json")
    elif sid == "git":
        if git["available"]:
            readiness = "READY"
            health = "LOCAL_READONLY_PROBE_OK"
            runtime_reason = "Local read-only git probe succeeded (rev-parse/status); no remote fetch/push performed."
            static = "PASS"
            local = "PASS"
            live = "NOT_RUN"
            runtime_observed_at = facts["observed_at"]
            runtime_evidence_ref = LOCAL_GIT_PROBE_REF
        else:
            readiness = "UNKNOWN"
            health = "GIT_UNAVAILABLE"
            runtime_reason = "Repository is not a readable Git worktree; exact HEAD/source SHA UNKNOWN."
            static = "UNKNOWN"
            local = "NOT_RUN"
            runtime_observed_at = None
            runtime_evidence_ref = LOCAL_GIT_PROBE_REF
        evidence_refs.extend([LOCAL_GIT_PROBE_REF, RUNTIME_REGISTRY_REF])
    elif sid == "alpha-wiki":
        readiness = "DEGRADED" if paths_ok else "UNKNOWN"
        health = "LOCAL_PLUGIN_SOURCE_PRESENT" if paths_ok else "PLUGIN_SOURCE_MISSING"
        runtime_reason = "Local Alpha-Wiki plugin source present; no live deployment/API probe; local-only service."
        runtime_observed_at = git.get("head_ts") or facts["observed_at"]
        runtime_evidence_ref = "tools/wiki_engine.py" if paths_ok else RUNTIME_REGISTRY_REF
        evidence_refs.extend(["tools/wiki_engine.py", ".alpha-wiki/config.yaml", RUNTIME_REGISTRY_REF])
        if facts["contracts"]["present"]:
            evidence_refs.append("contracts/engineering-quality.schema.json")
    elif sid == "document-worker":
        readiness = "DEGRADED" if paths_ok else "UNKNOWN"
        health = "LOCAL_TOOL_SOURCE_PRESENT_NO_WORKER_RUN" if paths_ok else "DOCUMENT_WORKER_SOURCE_MISSING"
        runtime_reason = "Document Worker source present; no running worker/queue probe recorded; no live integration evidence."
        runtime_observed_at = git.get("head_ts") or facts["observed_at"]
        runtime_evidence_ref = "tools/document_worker.py" if paths_ok else RUNTIME_REGISTRY_REF
        evidence_refs.extend(["tools/document_worker.py", "tools/document_maintenance.py", "tools/document_governance_core.py"])
    elif sid == "console":
        local = release_quality_for_component()
        if local != "PASS" and component_test_status == "NOT_RUN" and facts.get("evidence_index"):
            entries = facts["evidence_index"].get("entries") if isinstance(facts["evidence_index"], dict) else []
            for entry in entries if isinstance(entries, list) else []:
                if isinstance(entry, dict) and entry.get("id") == "EV-V6-A10-CONSOLE-LIVE":
                    status_text = str(entry.get("status") or "")
                    if "LOCAL_PASS" in status_text:
                        local = "PARTIAL"
                        notes.append("Historical V6-A10 console local-pass evidence exists but is stale relative to current HEAD; release component test entrypoint NOT_RUN.")
                    break
        readiness = "DEGRADED" if paths_ok else "UNKNOWN"
        health = "READ_ONLY_LOCAL_SNAPSHOT_ONLY" if paths_ok else "CONSOLE_SOURCE_MISSING"
        runtime_reason = "Read-only local console renderer/server source present; no live external APIs queried; live integration NOT_RUN."
        runtime_observed_at = release.get("observed_at") or git.get("head_ts") or facts["observed_at"]
        runtime_evidence_ref = "scripts/alphadev_console.py" if paths_ok else "release/integration-receipt.json"
        evidence_refs.extend(["scripts/alphadev_console.py", "console/app.js", "contracts/console-view-model.schema.json"])
        if release.get("present"):
            evidence_refs.append("release/integration-receipt.json#checks.component_test.console")
    elif sid == "analytics":
        local = release_quality_for_component()
        readiness = "DEGRADED" if paths_ok else "UNKNOWN"
        health = "LOCAL_ANALYTICS_SNAPSHOT_PROTOTYPE_ONLY" if paths_ok else "ANALYTICS_SOURCE_MISSING"
        runtime_reason = "Local analytics snapshot/read-model source present; no live APIs/DB queried; prototype only."
        runtime_observed_at = release.get("observed_at") or git.get("head_ts") or facts["observed_at"]
        runtime_evidence_ref = "scripts/alphadev_analytics.py" if paths_ok else "release/integration-receipt.json"
        evidence_refs.extend(["scripts/alphadev_analytics.py", "tools/governance_data.py", "contracts/alphadev-analytics.schema.json"])
        if release.get("present"):
            evidence_refs.append("release/integration-receipt.json#checks.component_test.analytics")
    elif sid == "ci":
        readiness = "NOT_RUN"
        health = "WORKFLOW_CONFIG_PRESENT_HOSTED_CI_NOT_RUN"
        runtime_reason = "Workflow/CI gate config present; hosted CI execution NOT_RUN/not wired; no live pipeline probe."
        runtime_observed_at = qualification.get("final_observed_at") or git.get("head_ts") or facts["observed_at"]
        runtime_evidence_ref = ".github/workflows/governance.yml"
        workflow_text = qualification.get("coverage_ci_workflow")
        if workflow_text and "valid" in workflow_text.lower() and "not_run" in workflow_text.lower().replace(" ", "_"):
            local = "PARTIAL"
            notes.append("CI workflow config validated in historical qualification receipt; hosted CI NOT_RUN.")
        evidence_refs.extend([
            ".github/workflows/governance.yml",
            "ci/gates.json",
            "ci/governance-gates.gitlab-ci.yml",
            "tools/ci_governance.py",
            "contracts/ci-governance.schema.json",
        ])
        if qualification["final_present"]:
            evidence_refs.append(FINAL_QA_REF)
    elif sid == "opencode":
        tool = runtime.get("local_tools", {}).get("opencode") if runtime["present"] else None
        if isinstance(tool, dict) and tool.get("exit_code") == 0:
            readiness = "DEGRADED"
            health = "LOCAL_CLI_PRESENT_NO_PROVIDER_CALL"
            runtime_reason = f"OpenCode CLI locally present ({tool.get('version') or 'version recorded'}); provider/agent call not executed; runtime blocked."
            live = "NOT_RUN"
            runtime_observed_at = tool.get("finished_at_utc") or runtime.get("observed_at")
            runtime_evidence_ref = f"{RUNTIME_REF}#local_tools.opencode"
        else:
            readiness = "UNKNOWN"
            health = "NO_LOCAL_CLI_EVIDENCE"
            runtime_reason = "No local OpenCode CLI probe evidence; provider connectivity UNKNOWN/NOT_RUN."
            runtime_observed_at = None
            runtime_evidence_ref = f"{RUNTIME_REF}#local_tools.opencode"
        evidence_refs.extend([RUNTIME_REGISTRY_REF, f"{RUNTIME_REF}#local_tools.opencode"])
    elif sid == "codex":
        tool = runtime.get("local_tools", {}).get("codex") if runtime["present"] else None
        if isinstance(tool, dict) and tool.get("exit_code") == 0:
            readiness = "DEGRADED"
            health = "LOCAL_CLI_PRESENT_NO_PROVIDER_CALL"
            runtime_reason = f"Codex CLI locally present ({tool.get('version') or 'version recorded'}); provider call not executed."
            runtime_observed_at = tool.get("finished_at_utc") or runtime.get("observed_at")
            runtime_evidence_ref = f"{RUNTIME_REF}#local_tools.codex"
        else:
            readiness = "UNKNOWN"
            health = "NO_LOCAL_CLI_EVIDENCE"
            runtime_reason = "No local Codex CLI probe evidence; provider connectivity UNKNOWN/NOT_RUN."
            runtime_observed_at = None
            runtime_evidence_ref = f"{RUNTIME_REF}#local_tools.codex"
        evidence_refs.extend([f"{RUNTIME_REF}#local_tools.codex"])
    elif sid == "platform":
        local = "PARTIAL" if release.get("present") and component_test_status == "PASS" else release_quality_for_component()
        if release.get("present") and component_test_status == "PASS":
            bom_status, _bom_detail = _release_check_status(release, "bom_validation")
            if bom_status not in ("PASS",):
                local = "PARTIAL"
                notes.append("Release candidate project tests PASS; release BOM validation/database compatibility and admission remain blocked/NOT_GRANTED.")
        source_core_present = any((repo_root / rel).exists() for rel in service.get("source_paths", []))
        if release.get("present"):
            readiness = "DEGRADED"
            health = "LOCAL_CANDIDATE_ASSEMBLED_ADMISSION_NOT_GRANTED"
            runtime_reason = "Local platform candidate assembled; release admission not granted; not published/deployed."
        elif source_core_present:
            readiness = "UNKNOWN"
            health = "PLATFORM_SOURCE_PRESENT_EVIDENCE_MISSING"
            runtime_reason = "Platform source files present but release candidate/BOM/integration evidence missing or invalid; status UNKNOWN/NOT_RUN."
        else:
            readiness = "UNKNOWN"
            health = "PLATFORM_EVIDENCE_MISSING"
            runtime_reason = "Platform source/release evidence missing; status UNKNOWN/NOT_RUN."
        runtime_observed_at = release.get("observed_at") or git.get("head_ts") or facts["observed_at"]
        runtime_evidence_ref = "release/integration-receipt.json" if release.get("present") else "release/release-bom.candidate.json"
        evidence_refs.extend([
            "release/release-bom.candidate.json",
            "release/candidate-manifest.json",
            "release/integration-receipt.json",
            "tools/release_bom.py",
            "tools/platform_assemble.py",
        ])
        if release.get("admission_decision"):
            notes.append(f"Release admission decision: {_sanitize(release['admission_decision'], 200)}.")
    elif sid == "multi-repo":
        local = "PARTIAL" if release.get("present") else "NOT_RUN"
        source_core_present = any((repo_root / rel).exists() for rel in service.get("source_paths", []))
        if release.get("present"):
            readiness = "DEGRADED"
            health = "LOCAL_EXTRACTION_CANDIDATES_ONLY_NO_REMOTE"
            runtime_reason = "Local extraction candidates/manifests exist; no remote repository created/pushed; release admission NOT_GRANTED."
        elif source_core_present:
            readiness = "UNKNOWN"
            health = "MULTI_REPO_SOURCE_PRESENT_EVIDENCE_MISSING"
            runtime_reason = "Extraction source files present but release candidate evidence missing or invalid; status UNKNOWN/NOT_RUN."
        else:
            readiness = "UNKNOWN"
            health = "MULTI_REPO_EVIDENCE_MISSING"
            runtime_reason = "Extraction source/evidence missing; status UNKNOWN/NOT_RUN."
        runtime_observed_at = release.get("observed_at") or git.get("head_ts") or facts["observed_at"]
        runtime_evidence_ref = "release/candidate-manifest.json" if release.get("manifest_ok") else "tools/repo_extraction.py"
        evidence_refs.extend([
            "release/candidate-manifest.json",
            "release/integration-receipt.json",
            "tools/repo_extraction.py",
            "contracts/repository-extraction.schema.json",
        ])
    else:  # pragma: no cover - catalog should cover every service
        notes.append("No derivation branch for service; remains UNKNOWN/NOT_RUN.")

    # Global qualification context, derived from qualification receipts when present.
    if qualification["governance_qual_present"]:
        evidence_refs.append(GOVERNANCE_QUAL_REF)
        notes.append(
            f"Historical governance qualification verdict={qualification['governance_verdict'] or 'UNKNOWN'}; final verdict={qualification['final_verdict'] or 'UNKNOWN'} (not current-HEAD acceptance)."
        )

    if sid not in ("contracts", "governance", "agent-factory"):
        # Preserve release component local evidence if component test status known.
        if component_test_status == "PASS" and local == "NOT_RUN":
            local = "PASS"
        elif component_test_status == "PARTIAL" and local in ("NOT_RUN", "UNKNOWN"):
            local = "PARTIAL"

    return {
        "static": static,
        "local_integration": local,
        "live_integration": live,
        "end_to_end": e2e,
        "runtime": _runtime_record(
            health,
            readiness,
            runtime_observed_at,
            evidence_ref=runtime_evidence_ref,
            reason=runtime_reason,
            evidence_refs=evidence_refs[:8],
        ),
        "evidence_refs": _unique_strings(evidence_refs),
        "notes": _unique_strings(notes),
    }


def release_component_ref(service: Mapping[str, Any], component: str | None = None) -> str:
    rc = component or service.get("release_component")
    if not isinstance(rc, str) or not rc:
        return "release/integration-receipt.json"
    return f"release/integration-receipt.json#components.{rc}"


def _unique_strings(items: Iterable[Any], limit: int = 40) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, str) or not item:
            continue
        text = _sanitize(item, 400)
        if text and text not in seen:
            seen.add(text)
            out.append(text)
        if len(out) >= limit:
            break
    return out


def _bom_dependency_check(
    service: Mapping[str, Any],
    target_service: Mapping[str, Any],
    facts: Mapping[str, Any],
) -> tuple[bool, list[str], str | None]:
    release = facts["release"]
    if not release.get("present"):
        return False, [], None
    source_rc = service.get("release_component")
    target_rc = target_service.get("release_component")
    if not isinstance(source_rc, str) or not isinstance(target_rc, str):
        return False, [], None
    bom_components = release.get("bom_components") if isinstance(release.get("bom_components"), dict) else {}
    source_bom = bom_components.get(source_rc) if isinstance(bom_components.get(source_rc), dict) else {}
    deps = source_bom.get("dependencies") if isinstance(source_bom.get("dependencies"), dict) else {}
    if target_rc not in deps:
        return False, [], None
    dep_status, _dep_detail = _release_check_status(release, "dependency_graph")
    if dep_status != "PASS":
        return False, ["release/integration-receipt.json#checks.dependency_graph"], f"BOM lists dependency but dependency_graph status={dep_status}"
    refs = ["release/integration-receipt.json#checks.dependency_graph", "release/release-bom.candidate.json#components.%s.dependencies" % source_rc]
    pin_status, _pin_detail = _release_check_status(release, "contract_pins")
    if pin_status == "PASS":
        refs.append("release/integration-receipt.json#checks.contract_pins")
    return (
        True,
        refs,
        f"Release candidate BOM pins build dependency {source_rc}->{target_rc} (dependency graph PASS; candidate source SHA {release.get('source_sha') or 'UNKNOWN'}); scoped local release pin, not runtime connectivity or release admission.",
    )


def _derive_dependency(
    service: Mapping[str, Any],
    target_id: str,
    required: bool,
    kind: str,
    facts: Mapping[str, Any],
    target_profiles: Mapping[str, Mapping[str, Any]],
    service_runtime: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    token = SERVICE_BY_ID.get(target_id, {"id": target_id, "name": target_id, "owner": "Owner/Platform"})
    runtime = facts["runtime"]
    xplan = facts["xplan"]
    sql = facts["sql"]
    release = facts["release"]
    qualification = facts["qualification"]
    git = facts["git"]
    observed_at: str | None = None
    evidence_ref = RUNTIME_REGISTRY_REF
    evidence_refs: list[str] = []
    reason = ""
    status = "UNKNOWN"
    owner: str | None = token.get("owner")
    source_id = service["id"]

    if target_id == "contracts":
        bom_ok, bom_refs, bom_reason = _bom_dependency_check(service, token, facts)
        if bom_ok and isinstance(bom_reason, str):
            status = "PASS"
            evidence_ref = bom_refs[0]
            evidence_refs = bom_refs
            reason = bom_reason
            observed_at = release.get("observed_at")
            owner = None
        elif facts["contracts"]["present"]:
            status = "PARTIAL"
            evidence_ref = "contracts/*.schema.json"
            evidence_refs = ["contracts/*.schema.json"]
            reason = "Local contract schemas present/parseable; no release BOM dependency pin evidence for this source; scoped local presence only."
            observed_at = git.get("head_ts") or facts["observed_at"]
            owner = None
        else:
            status = "UNKNOWN"
            evidence_ref = "contracts/*.schema.json"
            evidence_refs = ["contracts/*.schema.json"]
            reason = "Contract schemas missing; connectivity UNKNOWN (not PASS)."
            owner = token.get("owner")
    elif target_id == "git":
        if git.get("available"):
            status = "PASS"
            evidence_ref = LOCAL_GIT_PROBE_REF
            evidence_refs = [LOCAL_GIT_PROBE_REF, RUNTIME_REGISTRY_REF]
            reason = "Local read-only git probe succeeded (rev-parse/status); scoped local dependency only; no remote fetch/push."
            observed_at = facts["observed_at"]
            owner = None
        else:
            status = "UNKNOWN"
            evidence_ref = LOCAL_GIT_PROBE_REF
            evidence_refs = [LOCAL_GIT_PROBE_REF, RUNTIME_REGISTRY_REF]
            reason = "Git metadata unavailable; dependency connectivity UNKNOWN (not PASS)."
            owner = token.get("owner")
    elif target_id == "temporal":
        if runtime["present"]:
            observed_at = runtime.get("observed_at")
            evidence_ref = f"{RUNTIME_REF}#temporal.queues"
            evidence_refs = [RUNTIME_REF, f"{RUNTIME_REF}#temporal.queues"]
            if runtime.get("all_zero_pollers") or runtime.get("runtime_deployment_status") in ("CRASHED", "FAILED"):
                status = "BLOCKED"
                reason = "Temporal queues report 0 pollers and Agent Factory runtime CRASHED (EX-02); owner-authorized redeploy required; live E2E NOT_RUN."
                owner = "Owner/DevOps"
            elif runtime.get("any_pollers"):
                status = "PARTIAL"
                reason = "Runtime receipt records pollers present, but no end-to-end workflow execution was verified by this collector."
                owner = None
            else:
                status = "UNKNOWN"
                reason = "Runtime receipt present but queue poller data incomplete; connectivity UNKNOWN."
                owner = "Owner/DevOps"
        else:
            status = "UNKNOWN"
            evidence_ref = RUNTIME_REGISTRY_REF
            evidence_refs = [RUNTIME_REGISTRY_REF, RUNTIME_REF]
            reason = "Runtime probe receipt missing; Temporal Cloud connectivity evidence UNKNOWN/NOT_RUN (not PASS)."
            owner = "Owner/DevOps"
    elif target_id == "railway":
        if runtime["present"]:
            observed_at = runtime.get("observed_at")
            evidence_ref = f"{RUNTIME_REF}#railway.services"
            evidence_refs = [RUNTIME_REF, f"{RUNTIME_REF}#railway.services"]
            dep_status = runtime.get("runtime_deployment_status")
            if dep_status in ("CRASHED", "FAILED", "REMOVED") or runtime.get("runtime_deployment_stopped") is True:
                status = "BLOCKED"
                reason = "Railway agent-factory-runtime deployment CRASHED/stopped with stale deployment env; harness restart loop; owner-authorized same-image redeploy required."
                owner = "Owner/DevOps"
            elif dep_status == "SUCCESS":
                status = "PARTIAL"
                reason = "Railway deployment metadata reports SUCCESS, but no live API/health verification was performed by this collector."
                owner = None
            else:
                status = "UNKNOWN"
                reason = "Railway deployment status not determinable from receipt; connectivity UNKNOWN."
                owner = "Owner/DevOps"
        else:
            status = "UNKNOWN"
            evidence_ref = RUNTIME_REGISTRY_REF
            evidence_refs = [RUNTIME_REGISTRY_REF, RUNTIME_REF]
            reason = "Runtime probe receipt missing; Railway connectivity evidence UNKNOWN/NOT_RUN (not PASS)."
            owner = "Owner/DevOps"
    elif target_id == "harness2":
        if runtime["present"]:
            observed_at = runtime.get("observed_at")
            evidence_ref = f"{RUNTIME_REF}#checks.harness2_auth_status"
            evidence_refs = [RUNTIME_REF, f"{RUNTIME_REF}#checks.harness2_auth_status", f"{RUNTIME_REF}#checks.harness2_profile_check"]
            auth_status = runtime.get("harness2_auth_status")
            if auth_status == "BLOCKED":
                status = "BLOCKED"
                error_code = runtime.get("harness2_auth_error_code") or "AUTH_BLOCKED"
                reason = f"Harness² live auth BLOCKED ({error_code}); offline profile 39/39 PASS cannot substitute for live independent verification (NOT_RUN)."
                owner = "Owner/DevOps"
            elif auth_status == "PASS":
                status = "PARTIAL"
                reason = "Harness² auth status PASS recorded in receipt; live independent verification not executed by collector."
                owner = None
            else:
                status = "UNKNOWN"
                reason = "Harness² auth status missing/unknown in runtime receipt; connectivity UNKNOWN."
                owner = "Owner/DevOps"
        else:
            status = "UNKNOWN"
            evidence_ref = RUNTIME_REGISTRY_REF
            evidence_refs = [RUNTIME_REGISTRY_REF, RUNTIME_REF]
            reason = "Runtime probe receipt missing; Harness² live connectivity UNKNOWN/NOT_RUN (not PASS)."
            owner = "Owner/DevOps"
    elif target_id in ("opencode", "codex"):
        tool = runtime.get("local_tools", {}).get(target_id) if runtime["present"] else None
        evidence_ref = f"{RUNTIME_REF}#local_tools.{target_id}"
        evidence_refs = [RUNTIME_REGISTRY_REF, f"{RUNTIME_REF}#local_tools.{target_id}"]
        if isinstance(tool, dict) and tool.get("exit_code") == 0:
            status = "PARTIAL"
            observed_at = tool.get("finished_at_utc") or runtime.get("observed_at")
            reason = f"{token.get('name')} CLI locally present ({tool.get('version') or 'version recorded'}); no provider/agent call executed; runtime execution blocked/not verified."
            owner = None
        else:
            status = "UNKNOWN"
            reason = f"{token.get('name')} local CLI evidence missing; connectivity UNKNOWN/NOT_RUN (not PASS)."
            owner = token.get("owner")
    elif target_id == "gitlab":
        if xplan["gitlab_present"]:
            observed_at = xplan.get("gitlab_checked_at")
            evidence_ref = GITLAB_LIVE_REF
            evidence_refs = [GITLAB_LIVE_REF]
            if xplan["gitlab_read_verified"]:
                status = "PARTIAL"
                reason = "GitLab read-only API verified via existing approved config; write operations not exercised/authorized."
                owner = None
            else:
                status = "BLOCKED"
                reason = "GitLab evidence present but read-only API access not verified."
                owner = "Owner/Operations"
        else:
            status = "UNKNOWN"
            evidence_ref = GITLAB_LIVE_REF
            evidence_refs = [GITLAB_LIVE_REF, RUNTIME_REGISTRY_REF]
            reason = "GitLab live evidence missing; connectivity UNKNOWN/NOT_RUN (not PASS)."
            owner = "Owner/Operations"
    elif target_id == "github":
        status = "NOT_RUN"
        evidence_ref = RUNTIME_REGISTRY_REF
        evidence_refs = [RUNTIME_REGISTRY_REF]
        reason = "No live GitHub probe evidence; live API not queried; connectivity NOT_RUN/UNKNOWN (not PASS)."
        owner = "Owner/Operations"
    elif target_id == "postgresql":
        if sql["blocker_present"] or sql["summary_present"]:
            observed_at = sql.get("blocker_observed_at") or sql.get("summary_observed_at")
            evidence_ref = SQL_BLOCKER_REF if sql["blocker_present"] else SQL_SUMMARY_REF
            evidence_refs = [SQL_SUMMARY_REF, SQL_BLOCKER_REF]
            if sql["live_blocked"]:
                status = "BLOCKED"
                reason = f"Live PostgreSQL catalog blocked ({sql.get('blocker_code') or 'OWNER_DSN_AUTHORIZATION_REQUIRED'}); no connection attempted; disposable local replay historical only."
                owner = "Owner/Data"
            else:
                status = "UNKNOWN"
                reason = "SQL evidence present but live database connectivity not verified; UNKNOWN/NOT_RUN."
                owner = "Owner/Data"
        else:
            status = "UNKNOWN"
            evidence_ref = SQL_SUMMARY_REF
            evidence_refs = [SQL_SUMMARY_REF, SQL_BLOCKER_REF]
            reason = "SQL/DB evidence missing; live PostgreSQL connectivity UNKNOWN/NOT_RUN (not PASS)."
            owner = "Owner/Data"
    elif target_id == "x-plan":
        if xplan["auth_present"]:
            observed_at = xplan.get("auth_checked_at")
            evidence_ref = XPLAN_AUTH_REF
            evidence_refs = [XPLAN_AUTH_REF, XPLAN_SNAPSHOT_REF]
            if xplan["read_auth_verified"]:
                status = "PARTIAL"
                reason = "X-Plan read-only API auth verified; write/reconciliation authorization absent; live end-to-end tasks BLOCKED/NOT_RUN."
                owner = "Owner/Operations"
            else:
                status = "BLOCKED"
                reason = "X-Plan evidence present but read-only API auth not verified."
                owner = "Owner/Operations"
        else:
            status = "UNKNOWN"
            evidence_ref = XPLAN_AUTH_REF
            evidence_refs = [XPLAN_AUTH_REF]
            reason = "X-Plan evidence missing; live connectivity UNKNOWN/NOT_RUN (not PASS)."
            owner = "Owner/Operations"
    elif target_id == "alpha-wiki":
        profile = target_profiles.get("alpha-wiki", {})
        readiness = profile.get("runtime", {}).get("readiness", "UNKNOWN")
        if readiness == "DEGRADED":
            status = "PARTIAL"
            evidence_ref = "tools/wiki_engine.py"
            evidence_refs = ["tools/wiki_engine.py", RUNTIME_REGISTRY_REF]
            reason = "Alpha-Wiki local plugin source present; local-only dependency, no live collaboration/API verification."
            observed_at = git.get("head_ts") or facts["observed_at"]
            owner = None
        else:
            status = "UNKNOWN"
            evidence_ref = RUNTIME_REGISTRY_REF
            evidence_refs = [RUNTIME_REGISTRY_REF]
            reason = "Alpha-Wiki local source evidence unavailable; connectivity UNKNOWN."
            owner = token.get("owner")
    elif target_id == "platform":
        if release.get("present"):
            observed_at = release.get("observed_at")
            evidence_ref = "release/integration-receipt.json"
            evidence_refs = [
                "release/release-bom.candidate.json",
                "release/integration-receipt.json",
                "release/candidate-manifest.json",
            ]
            status = "PARTIAL"
            reason = "Platform local candidate assembled; release admission NOT_GRANTED (BOM validation/database matrix + co-located components); not published/deployed."
            owner = "Owner/Release"
        elif facts["contracts"]["present"]:
            status = "UNKNOWN"
            evidence_ref = "release/integration-receipt.json"
            evidence_refs = ["release/integration-receipt.json"]
            reason = "Platform release evidence missing/incomplete; local files present only; connectivity UNKNOWN/NOT_RUN (not PASS)."
            owner = "Owner/Release"
        else:
            status = "UNKNOWN"
            evidence_ref = "release/integration-receipt.json"
            evidence_refs = ["release/integration-receipt.json"]
            reason = "Platform evidence unavailable; connectivity UNKNOWN/NOT_RUN (not PASS)."
            owner = "Owner/Release"
    elif target_id in ("governance", "console", "analytics", "multi-repo"):
        profile = target_profiles.get(target_id, {})
        readiness = profile.get("runtime", {}).get("readiness", "UNKNOWN")
        observed_at = profile.get("runtime", {}).get("observed_at")
        evidence_ref = profile.get("runtime", {}).get("evidence_ref") or RUNTIME_REGISTRY_REF
        evidence_refs = [evidence_ref, *profile.get("evidence_refs", [])[:4]]
        if readiness == "DEGRADED":
            status = "PARTIAL"
            reason = f"{token.get('name')} local source/candidate present; no runtime deployment or live integration verification."
            owner = None
        else:
            status = "UNKNOWN"
            evidence_ref = RUNTIME_REGISTRY_REF
            evidence_refs = [RUNTIME_REGISTRY_REF, *profile.get("evidence_refs", [])[:3]]
            reason = f"{token.get('name')} local evidence unavailable; connectivity UNKNOWN/NOT_RUN (not PASS)."
            owner = token.get("owner")
    elif target_id == "document-worker":
        profile = target_profiles.get("document-worker", {})
        readiness = profile.get("runtime", {}).get("readiness", "UNKNOWN")
        if readiness == "DEGRADED":
            status = "PARTIAL"
            evidence_ref = "tools/document_worker.py"
            evidence_refs = ["tools/document_worker.py"]
            reason = "Document Worker local source present; no running worker/integration evidence."
            observed_at = git.get("head_ts") or facts["observed_at"]
            owner = None
        else:
            status = "UNKNOWN"
            evidence_ref = RUNTIME_REGISTRY_REF
            evidence_refs = [RUNTIME_REGISTRY_REF]
            reason = "Document Worker local evidence unavailable; connectivity UNKNOWN."
            owner = token.get("owner")
    elif target_id == "ci":
        profile = target_profiles.get("ci", {})
        readiness = profile.get("runtime", {}).get("readiness", "UNKNOWN")
        if readiness == "NOT_RUN":
            status = "NOT_RUN"
            evidence_ref = ".github/workflows/governance.yml"
            evidence_refs = [".github/workflows/governance.yml", FINAL_QA_REF]
            reason = "CI workflow config present; hosted CI execution NOT_RUN/not wired; not PASS."
            observed_at = qualification.get("final_observed_at")
            owner = "Owner/DevOps"
        else:
            status = "UNKNOWN"
            evidence_ref = ".github/workflows/governance.yml"
            evidence_refs = [".github/workflows/governance.yml"]
            reason = "CI evidence unavailable; connectivity UNKNOWN/NOT_RUN (not PASS)."
            owner = "Owner/DevOps"
    else:
        profile = target_profiles.get(target_id, {})
        runtime_rec = profile.get("runtime", {})
        readiness = runtime_rec.get("readiness", "UNKNOWN")
        observed_at = runtime_rec.get("observed_at")
        evidence_ref = runtime_rec.get("evidence_ref") or RUNTIME_REGISTRY_REF
        evidence_refs = [evidence_ref]
        if readiness == "READY":
            status = "PASS"
            reason = "Target readiness READY in derived local evidence."
        elif readiness == "DEGRADED":
            status = "PARTIAL"
            reason = runtime_rec.get("reason") or "Target readiness DEGRADED."
        elif readiness == "BLOCKED":
            status = "BLOCKED"
            reason = runtime_rec.get("reason") or "Target readiness BLOCKED."
        elif readiness == "NOT_RUN":
            status = "NOT_RUN"
            reason = runtime_rec.get("reason") or "Target readiness NOT_RUN."
        else:
            status = "UNKNOWN"
            reason = runtime_rec.get("reason") or "Target readiness UNKNOWN."

    # BOM-verified build edges for non-contracts targets (e.g. console->analytics, platform->agent-factory).
    if (
        status != "PASS"
        and kind in ("build", "runtime")
        and target_id not in ("contracts",)
        and target_id not in ("harness2", "x-plan", "postgresql")
    ):
        bom_ok, bom_refs, bom_reason = _bom_dependency_check(service, token, facts)
        if bom_ok and isinstance(bom_reason, str):
            status = "PASS"
            evidence_ref = bom_refs[0]
            evidence_refs = bom_refs
            reason = bom_reason
            observed_at = release.get("observed_at")
            owner = None

    if not reason:
        reason = "No sufficient evidence; connectivity UNKNOWN/NOT_RUN (not PASS)."
    reason = _sanitize(reason, 560) or "No sufficient evidence; connectivity UNKNOWN/NOT_RUN (not PASS)."
    evidence_refs = _unique_strings([evidence_ref, *evidence_refs], limit=10)
    if not evidence_ref:
        evidence_ref = evidence_refs[0] if evidence_refs else RUNTIME_REGISTRY_REF
    if status not in ("PASS", "PARTIAL") and not owner:
        owner = token.get("owner") or "Owner/Platform"
    verification = {
        "kind": "local_test",
        "ref": _verification_ref(target_id),
        "status": status,
        "reason": reason,
        "owner": owner,
    }
    if status == "BLOCKED" and "owner" not in reason.lower() and owner:
        verification["reason"] = _sanitize(f"{reason} Owner={owner}.", 560)
    record: dict[str, Any] = {
        "service_id": target_id,
        "required": bool(required),
        "kind": kind,
        "connectivity": status,
        "evidence_ref": evidence_ref,
        "evidence_refs": evidence_refs,
        "observed_at": observed_at,
        "reason": reason,
        "owner": owner,
        "verification": verification,
    }
    return record


def _record_provenance(
    *,
    observed_at: str | None,
    bound_sha: str | None,
    candidate_match: bool | None,
    candidate_sha: str | None,
    doc_observed_at: str,
    max_age_seconds: int,
) -> dict[str, Any]:
    freshness, reason = _freshness(
        observed_at,
        doc_observed_at,
        max_age_seconds,
        candidate_match=candidate_match,
        bound_sha=bound_sha,
        candidate_sha=candidate_sha,
    )
    return {
        "freshness": freshness,
        "observed_at": observed_at,
        "bound_sha": bound_sha if bound_sha and _SHA40_RE.match(bound_sha) else None,
        "candidate_match": candidate_match if isinstance(candidate_match, bool) else None,
        "reason": reason,
    }


def _source_rows(facts: Mapping[str, Any], repo_root: Path) -> list[dict[str, Any]]:
    """Build top-level source rows without absolute paths or secret values."""
    observed_at = facts["observed_at"]
    candidate_sha = facts["candidate_sha"]
    max_age_seconds = facts["max_age_seconds"]
    rows: list[dict[str, Any]] = []
    repo_files = (
        ("docs/operations/RUNTIME_REGISTRY.md", "runtime_registry", facts["registry"].get("digest")),
        ("architecture/module-boundaries.json", "architecture_boundaries", facts["architecture"].get("digest")),
        ("database/alphadev/ownership.json", "data_ownership", facts["ownership"].get("digest")),
        ("release/candidate-manifest.json", "release_candidate_manifest", facts["release"].get("manifest_digest")),
        ("release/release-bom.candidate.json", "release_bom", facts["release"].get("bom_digest")),
        ("release/integration-receipt.json", "release_integration_receipt", facts["release"].get("receipt_digest")),
        ("contracts/*.schema.json", "contract_schemas", facts["contracts"].get("aggregate_sha256")),
    )
    evidence_index = facts.get("evidence_index")
    if isinstance(evidence_index, dict):
        repo_files = repo_files + (("docs/operations/EVIDENCE_INDEX.json", "evidence_index", facts.get("evidence_index_digest")),)
    for ref, kind, digest in repo_files:
        present = digest is not None
        freshness, reason = _freshness(
            observed_at if present else None,
            observed_at,
            max_age_seconds,
            candidate_match=True if present and candidate_sha else None,
            bound_sha=candidate_sha,
            candidate_sha=candidate_sha,
        )
        if ref == "contracts/*.schema.json":
            present = bool(facts["contracts"]["present"])
            detail = f"{facts['contracts']['file_count']} contract schema file(s) parsed; invalid={len(facts['contracts']['invalid'])}"
        elif ref == "docs/operations/RUNTIME_REGISTRY.md":
            detail = f"{len(facts['registry']['rows'])} runtime registry row(s) parsed" if present else (facts["registry"].get("error") or "file missing")
        elif ref == "architecture/module-boundaries.json":
            detail = (
                f"{len(facts['architecture']['bounded_context_ids'])} bounded context(s), {len(facts['architecture']['runtime_service_ids'])} runtime service id(s)"
                if present
                else (facts["architecture"].get("error") or "file missing")
            )
        elif ref == "database/alphadev/ownership.json":
            detail = f"ownership valid={facts['ownership']['valid']}; migrations={facts['ownership']['migration_count']}" if present else "file missing"
        elif ref.startswith("release/"):
            detail = (
                f"release evidence present; candidate SHA {facts['release'].get('candidate_sha') or 'UNKNOWN'}"
                if present and facts["release"].get("present")
                else "release evidence missing or schema mismatch"
            )
        elif kind == "evidence_index":
            detail = f"{len(evidence_index.get('entries', []))} entries" if isinstance(evidence_index, dict) else "missing"
        else:
            detail = "repository file read at snapshot"
        rows.append(
            {
                "ref": ref,
                "kind": kind,
                "status": "PRESENT" if present else "MISSING",
                "sha256": digest if isinstance(digest, str) and _SHA256_RE.match(digest) else None,
                "observed_at": observed_at if present else None,
                "bound_sha": candidate_sha if present and candidate_sha else None,
                "candidate_match": True if present and candidate_sha else None,
                "freshness": freshness if present else "UNKNOWN",
                "detail": _sanitize(detail, 260),
            }
        )
    for key, _, _, _ in EVIDENCE_SPECS:
        entry = facts["evidence"][key]
        if entry["present"]:
            bound_sha = entry.get("bound_sha")
            candidate_match = None
            if bound_sha and candidate_sha:
                candidate_match = bound_sha == candidate_sha
            freshness, reason = _freshness(
                entry.get("observed_at"),
                observed_at,
                max_age_seconds,
                candidate_match=candidate_match,
                bound_sha=bound_sha,
                candidate_sha=candidate_sha,
            )
            status = "STALE" if freshness == "STALE" else "PRESENT"
            detail = f"evidence receipt present; observed_at={entry.get('observed_at') or 'UNKNOWN'}"
            if candidate_match is False:
                detail += f"; wrong-SHA evidence bound {bound_sha} != current candidate {candidate_sha}"
            rows.append(
                {
                    "ref": entry["ref"],
                    "kind": "evidence_receipt",
                    "status": status,
                    "sha256": entry.get("sha256") if isinstance(entry.get("sha256"), str) and _SHA256_RE.match(entry["sha256"]) else None,
                    "observed_at": entry.get("observed_at"),
                    "bound_sha": bound_sha if bound_sha else None,
                    "candidate_match": candidate_match,
                    "freshness": freshness,
                    "detail": _sanitize(detail, 260),
                }
            )
        else:
            rows.append(
                {
                    "ref": entry["ref"],
                    "kind": "evidence_receipt",
                    "status": "MISSING" if facts.get("evidence_index") is not None else "UNKNOWN",
                    "sha256": None,
                    "observed_at": None,
                    "bound_sha": None,
                    "candidate_match": None,
                    "freshness": "UNKNOWN",
                    "detail": _sanitize(entry.get("error") or "evidence receipt not found", 260),
                }
            )
    return rows


def _validate_generated_summary(services: list[dict[str, Any]]) -> dict[str, Any]:
    connectivity_counts = {status: 0 for status in SERVICE_STATUSES}
    readiness_counts = {status: 0 for status in READINESS_STATUSES}
    links_total = 0
    required_links_total = 0
    for service in services:
        readiness = service.get("runtime", {}).get("readiness")
        if readiness in readiness_counts:
            readiness_counts[readiness] += 1
        for dep in service.get("dependencies", []):
            if not isinstance(dep, dict):
                continue
            links_total += 1
            if dep.get("required") is True:
                required_links_total += 1
            connectivity = dep.get("connectivity")
            if connectivity in connectivity_counts:
                connectivity_counts[connectivity] += 1
    return {
        "services_total": len(services),
        "required_services_total": sum(1 for s in services if s.get("required") is True),
        "links_total": links_total,
        "required_links_total": required_links_total,
        "connectivity_counts": connectivity_counts,
        "readiness_counts": readiness_counts,
    }


def collect_service_connectivity(
    repo_root: str | Path = ".",
    *,
    observed_at: str | None = None,
    evidence_root: str | Path | None = None,
    max_age_seconds: int = DEFAULT_MAX_AGE_SECONDS,
    use_evidence_index: bool = True,
) -> dict[str, Any]:
    """Collect deterministic read-only service connectivity records."""
    root = Path(repo_root).expanduser()
    if not root.is_dir():
        raise ValueError(f"repository root is not a directory: {root}")
    root = root.resolve()
    if not isinstance(max_age_seconds, int) or isinstance(max_age_seconds, bool) or max_age_seconds < 0:
        raise ValueError("max_age_seconds must be a non-negative integer")
    explicit_observed = _normalize_ts(observed_at) if observed_at is not None else None
    if observed_at is not None and explicit_observed is None:
        raise ValueError("observed_at must be a UTC timestamp (YYYY-MM-DDTHH:MM:SSZ)")
    git_snapshot = _git_snapshot(root)
    doc_observed_at = explicit_observed or git_snapshot.get("head_ts")
    if not doc_observed_at:
        raise ValueError("observed_at is required when Git HEAD timestamp is unavailable")
    ev_root = Path(evidence_root).expanduser() if evidence_root is not None else None
    facts = _prepare_facts(
        root,
        observed_at=doc_observed_at,
        evidence_root=ev_root,
        max_age_seconds=max_age_seconds,
        use_evidence_index=use_evidence_index,
    )
    git = facts["git"]
    candidate_sha = facts["candidate_sha"]
    max_age_seconds = facts["max_age_seconds"]
    release = facts["release"]

    service_profiles: dict[str, dict[str, Any]] = {}
    for service in SERVICE_CATALOG:
        profile = _derive_service_profile(service, facts, root)
        service_profiles[service["id"]] = profile

    services_out: list[dict[str, Any]] = []
    for service in SERVICE_CATALOG:
        sid = service["id"]
        profile = service_profiles[sid]
        rel = _release_info(service, facts)
        contracts_set = _service_contracts(service, facts)
        runtime_rec = profile["runtime"]
        bindings: list[dict[str, Any]] = []
        for target, required, kind in service.get("dependencies", []):
            dep = _derive_dependency(service, target, required, kind, facts, service_profiles, service_profiles)
            bindings.append(dep)
        evidence_refs = _unique_strings([*profile["evidence_refs"], *rel["source_refs"]])
        source_refs: list[str] = []
        if service.get("registry_rows"):
            source_refs.append(RUNTIME_REGISTRY_REF)
        for context_id in service.get("bounded_contexts", []):
            if context_id in facts["architecture"]["bounded_context_ids"]:
                source_refs.append(f"{MODULE_BOUNDARIES_REF}#bounded_contexts.{context_id}")
        for runtime_id in service.get("runtime_service_ids", []):
            if runtime_id in facts["architecture"]["runtime_service_ids"]:
                source_refs.append(f"{MODULE_BOUNDARIES_REF}#runtime_services.{runtime_id}")
        if isinstance(service.get("release_component"), str) and release.get("present"):
            rc = service["release_component"]
            source_refs.append(f"release/candidate-manifest.json#components.{rc}")
            source_refs.append(f"release/release-bom.candidate.json#components.{rc}")
            source_refs.append(f"release/integration-receipt.json#components.{rc}")
        if contracts_set["provided"] or contracts_set["consumed"]:
            source_refs.append("contracts/*.schema.json")
        if service.get("repo_mode") == "current":
            source_refs.append(f"{LOCAL_GIT_PROBE_REF}")
        if runtime_rec.get("evidence_ref"):
            source_refs.append(runtime_rec["evidence_ref"])
        if not source_refs:
            source_refs.append(RUNTIME_REGISTRY_REF)
        # Ensure mapped source paths are traceable when present.
        for rel_path in service.get("source_paths", [])[:4]:
            if (root / rel_path).exists():
                source_refs.append(rel_path)
        source_refs = _unique_strings(source_refs, limit=12)

        # Observed-at / bound-sha provenance for the service record.
        observed = runtime_rec.get("observed_at") or rel.get("observed_at") or git.get("head_ts")
        if sid in ("temporal", "railway", "harness2", "agent-factory"):
            bound_sha = facts["runtime"].get("bound_sha") if facts["runtime"]["present"] else None
            candidate_match = (bound_sha == candidate_sha) if bound_sha and candidate_sha else None
            observed = facts["runtime"].get("observed_at") or rel.get("observed_at")
        elif sid == "postgresql":
            bound_sha = facts["sql"].get("summary_source_sha")
            candidate_match = (bound_sha == candidate_sha) if bound_sha and candidate_sha else None
            observed = facts["sql"].get("blocker_observed_at") or facts["sql"].get("summary_observed_at")
        elif sid == "gitlab":
            bound_sha = None
            candidate_match = None
            observed = facts["xplan"].get("gitlab_checked_at")
        elif sid == "x-plan":
            bound_sha = None
            candidate_match = None
            observed = facts["xplan"].get("auth_checked_at")
        else:
            bound_sha = rel.get("bound_sha")
            candidate_match = rel.get("candidate_match")
        provenance = _record_provenance(
            observed_at=observed,
            bound_sha=bound_sha,
            candidate_match=candidate_match,
            candidate_sha=candidate_sha,
            doc_observed_at=doc_observed_at,
            max_age_seconds=max_age_seconds,
        )
        # Qualification retains derived statuses; stale provenance is explicit.
        qualification_rec = _qualification_record(
            profile["static"],
            profile["local_integration"],
            profile["live_integration"],
            profile["end_to_end"],
        )
        service_record: dict[str, Any] = {
            "id": sid,
            "name": service["name"],
            "description": service.get("description"),
            "component": service["component"],
            "required": bool(service["required"]),
            "repository_ref": rel.get("repository_ref"),
            "git_sha": rel.get("git_sha") or "UNKNOWN",
            "artifact_digest": rel.get("artifact_digest"),
            "source_paths": list(service.get("source_paths", [])),
            "bounded_context": service.get("bounded_contexts", [None])[0] if service.get("bounded_contexts") else None,
            "release_component": service.get("release_component"),
            "contracts": contracts_set,
            "dependencies": bindings,
            "runtime": runtime_rec,
            "performance": _performance_record(),
            "qualification": qualification_rec,
            "evidence_refs": evidence_refs,
            "source_refs": source_refs,
            "provenance": provenance,
            "notes": _unique_strings([*profile["notes"], *rel.get("notes", [])], limit=12),
        }
        # Drop optional None fields not present in schema? description is optional string; skip None.
        if service_record.get("description") is None:
            service_record.pop("description", None)
        services_out.append(service_record)

    sources = _source_rows(facts, root)
    summary = _validate_generated_summary(services_out)
    notes = [
        "Read-only derived service connectivity records from existing Runtime Registry, architecture ownership, contracts, release evidence and sanitized evidence receipts; not a manual registry and no network/live probes performed by this tool.",
        "Dependency PASS is scoped to cited local contract/release pin or local read-only probe evidence; it is not deployment, live integration or end-to-end runtime acceptance.",
        "Performance metrics stay null because no latency/error/recovery measurement exists in local evidence; live performance probes are NOT_RUN.",
        "Evidence bound to an older SHA or older than max_age_seconds is marked STALE/candidate_match=false; original statuses are preserved but are not current-HEAD credit.",
        "Live runtime/E2E remains BLOCKED/NOT_RUN where evidence records EX-02 runtime, Harness² auth, live PostgreSQL DSN authorization, X-Plan write authorization or hosted CI gaps.",
        "New tools/service_topology.py module mapping/baseline registration is orchestrator-owned; architecture policy/baseline files were not modified by this tool.",
    ]
    if not facts["registry"]["present"]:
        notes.append("RUNTIME_REGISTRY.md not found at repository root; registry-derived fields remain UNKNOWN/NOT_RUN.")
    if not facts["release"]["present"]:
        notes.append("Release candidate manifest/BOM/integration receipt missing or invalid; release-pinned fields remain UNKNOWN/NOT_RUN.")
    if facts["evidence_index"] is None:
        notes.append("EVIDENCE_INDEX.json missing/disabled; external evidence receipts remain UNKNOWN/NOT_RUN and are never fabricated PASS.")
    document: dict[str, Any] = {
        "schema": SCHEMA,
        "observed_at": doc_observed_at,
        "candidate_sha": candidate_sha or "UNKNOWN",
        "repository": {
            "ref": facts["repo_ref"],
            "git_sha": candidate_sha or "UNKNOWN",
            "branch": git.get("branch"),
            "dirty": git.get("dirty"),
            "head_subject": git.get("head_subject"),
        },
        "sources": sources,
        "services": services_out,
        "summary": summary,
        "notes": notes,
    }
    errors = validate_service_connectivity(document)
    document["validation"] = {"status": "PASS" if not errors else "FAIL", "errors": errors[:50]}
    return document


# ---------------------------------------------------------------------------
# schema / structural validation
# ---------------------------------------------------------------------------


def _is_timestamp(value: Any) -> bool:
    return isinstance(value, str) and bool(_TS_RE.match(value))


def _is_sha_or_unknown(value: Any) -> bool:
    return isinstance(value, str) and (value == "UNKNOWN" or bool(_SHA40_RE.match(value)))


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_service_connectivity(document: Any) -> list[str]:
    """Validate structure, unique services/links, required catalog edges and trace refs."""
    errors: list[str] = []
    if not isinstance(document, dict):
        return ["document must be a JSON object"]
    if document.get("schema") != SCHEMA:
        errors.append(f"schema must be {SCHEMA!r}")
    if not _is_timestamp(document.get("observed_at")):
        errors.append("observed_at must be a UTC timestamp YYYY-MM-DDTHH:MM:SSZ")
    if not _is_sha_or_unknown(document.get("candidate_sha")):
        errors.append("candidate_sha must be 40-hex SHA or UNKNOWN")
    for key in ("sources", "services", "summary", "notes"):
        if key not in document:
            errors.append(f"missing top-level field {key}")

    # No scoring/ranking keys are part of this contract.
    forbidden = {"rank", "ranking", "score", "scores", "quality_score", "overall_score", "leaderboard"}

    def walk_forbidden(node: Any, path: str = "$") -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if str(key).lower() in forbidden:
                    errors.append(f"forbidden scoring key at {path}.{key}")
                walk_forbidden(value, f"{path}.{key}")
        elif isinstance(node, list):
            for index, item in enumerate(node):
                walk_forbidden(item, f"{path}[{index}]")

    walk_forbidden(document)

    sources = document.get("sources")
    if not isinstance(sources, list) or not sources:
        errors.append("sources must be a non-empty array")
    else:
        for index, source in enumerate(sources):
            if not isinstance(source, dict):
                errors.append(f"sources[{index}] must be an object")
                continue
            for key in ("ref", "kind", "status", "sha256", "observed_at", "bound_sha", "candidate_match", "freshness", "detail"):
                if key not in source:
                    errors.append(f"sources[{index}] missing {key}")
            if source.get("status") not in CONTRACT_SOURCE_STATUSES:
                errors.append(f"sources[{index}].status invalid: {source.get('status')!r}")
            sha = source.get("sha256")
            if sha is not None and not (isinstance(sha, str) and _SHA256_RE.match(sha)):
                errors.append(f"sources[{index}].sha256 invalid")
            if source.get("observed_at") is not None and not _is_timestamp(source.get("observed_at")):
                errors.append(f"sources[{index}].observed_at invalid")
            if source.get("freshness") not in FRESHNESS_STATUSES:
                errors.append(f"sources[{index}].freshness invalid")

    services = document.get("services")
    if not isinstance(services, list) or not services:
        errors.append("services must be a non-empty array")
        return errors
    seen_services: set[str] = set()
    link_keys: set[tuple[str, str]] = set()
    found_edges: dict[str, dict[str, dict[str, Any]]] = {}
    for index, service in enumerate(services):
        path = f"services[{index}]"
        if not isinstance(service, dict):
            errors.append(f"{path} must be an object")
            continue
        sid = service.get("id")
        if not isinstance(sid, str) or not _ID_RE.match(sid):
            errors.append(f"{path}.id invalid: {sid!r}")
            continue
        if sid in seen_services:
            errors.append(f"duplicate service id: {sid}")
        seen_services.add(sid)
        for key in (
            "id",
            "name",
            "component",
            "required",
            "repository_ref",
            "git_sha",
            "artifact_digest",
            "contracts",
            "dependencies",
            "runtime",
            "performance",
            "qualification",
            "evidence_refs",
            "source_refs",
        ):
            if key not in service:
                errors.append(f"{path} missing required field {key}")
        if not isinstance(service.get("name"), str) or not service.get("name"):
            errors.append(f"{path}.name must be non-empty string")
        if not isinstance(service.get("component"), str) or not service.get("component"):
            errors.append(f"{path}.component must be non-empty string")
        if not isinstance(service.get("required"), bool):
            errors.append(f"{path}.required must be boolean")
        if service.get("repository_ref") is not None and not isinstance(service.get("repository_ref"), str):
            errors.append(f"{path}.repository_ref must be string or null")
        if not _is_sha_or_unknown(service.get("git_sha")):
            errors.append(f"{path}.git_sha invalid")
        digest = service.get("artifact_digest")
        if digest is not None and not (isinstance(digest, str) and re.match(r"^sha256:[0-9a-f]{64}$", digest)):
            errors.append(f"{path}.artifact_digest invalid")
        contracts = service.get("contracts")
        if not isinstance(contracts, dict):
            errors.append(f"{path}.contracts must be object")
        else:
            for key in ("provided", "consumed"):
                values = contracts.get(key)
                if not isinstance(values, list) or not all(isinstance(v, str) and v for v in values):
                    errors.append(f"{path}.contracts.{key} must be array of strings")
                elif len(values) != len(set(values)):
                    errors.append(f"{path}.contracts.{key} contains duplicate contract ids")
        dependencies = service.get("dependencies")
        if not isinstance(dependencies, list):
            errors.append(f"{path}.dependencies must be array")
            dependencies = []
        deps_by_target: dict[str, dict[str, Any]] = {}
        for dep_index, dep in enumerate(dependencies):
            dep_path = f"{path}.dependencies[{dep_index}]"
            if not isinstance(dep, dict):
                errors.append(f"{dep_path} must be object")
                continue
            target = dep.get("service_id")
            if not isinstance(target, str) or not _ID_RE.match(target):
                errors.append(f"{dep_path}.service_id invalid")
                continue
            if target == sid:
                errors.append(f"{dep_path}: self dependency {sid}")
            if target in deps_by_target:
                errors.append(f"{path}: duplicate dependency link {sid}->{target}")
            if (sid, target) in link_keys:
                errors.append(f"duplicate dependency link {sid}->{target}")
            link_keys.add((sid, target))
            deps_by_target[target] = dep
            if not isinstance(dep.get("required"), bool):
                errors.append(f"{dep_path}.required must be boolean")
            if dep.get("connectivity") not in SERVICE_STATUSES:
                errors.append(f"{dep_path}.connectivity invalid: {dep.get('connectivity')!r}")
            if not isinstance(dep.get("evidence_ref"), str) or not dep.get("evidence_ref"):
                errors.append(f"{dep_path}.evidence_ref must be non-empty string")
            if dep.get("observed_at") is not None and not _is_timestamp(dep.get("observed_at")):
                errors.append(f"{dep_path}.observed_at invalid")
            verification = dep.get("verification")
            if not isinstance(verification, dict):
                errors.append(f"{dep_path}.verification must be object")
            else:
                if verification.get("kind") not in ("local_test", "local_check", "live_probe", "evidence_receipt", "none"):
                    errors.append(f"{dep_path}.verification.kind invalid")
                if verification.get("status") not in SERVICE_STATUSES:
                    errors.append(f"{dep_path}.verification.status invalid")
                if verification.get("status") != dep.get("connectivity"):
                    errors.append(f"{dep_path}.verification.status must match connectivity")
                if verification.get("ref") is not None and not isinstance(verification.get("ref"), str):
                    errors.append(f"{dep_path}.verification.ref must be string or null")
                if not isinstance(verification.get("reason"), str) or not verification.get("reason"):
                    errors.append(f"{dep_path}.verification.reason must be non-empty string")
                if dep.get("required") is True:
                    has_ref = isinstance(verification.get("ref"), str) and bool(verification.get("ref").strip())
                    explicit_blocked = dep.get("connectivity") in ("BLOCKED", "NOT_RUN") and bool(
                        isinstance(verification.get("reason"), str) and verification.get("reason").strip()
                    )
                    if not (has_ref or explicit_blocked):
                        errors.append(f"{dep_path}: required link needs executable test/check ref or explicit BLOCKED/NOT_RUN reason")
                if dep.get("connectivity") in ("BLOCKED", "NOT_RUN", "FAIL") and not isinstance(dep.get("owner"), str):
                    errors.append(f"{dep_path}: blocked/not-run/fail link must state owner")
        found_edges[sid] = deps_by_target
        runtime = service.get("runtime")
        if not isinstance(runtime, dict):
            errors.append(f"{path}.runtime must be object")
        else:
            if not isinstance(runtime.get("health"), str) or not runtime.get("health"):
                errors.append(f"{path}.runtime.health must be non-empty string")
            if runtime.get("readiness") not in READINESS_STATUSES:
                errors.append(f"{path}.runtime.readiness invalid")
            if runtime.get("observed_at") is not None and not _is_timestamp(runtime.get("observed_at")):
                errors.append(f"{path}.runtime.observed_at invalid")
        performance = service.get("performance")
        if not isinstance(performance, dict):
            errors.append(f"{path}.performance must be object")
        else:
            for key in ("latency_p50_ms", "latency_p95_ms", "error_rate", "recovery_time_ms"):
                value = performance.get(key)
                if value is not None and (not _is_number(value) or value < 0):
                    errors.append(f"{path}.performance.{key} must be null or non-negative number")
            error_rate = performance.get("error_rate")
            if error_rate is not None and _is_number(error_rate) and error_rate > 1:
                errors.append(f"{path}.performance.error_rate must be <= 1")
        qualification = service.get("qualification")
        if not isinstance(qualification, dict):
            errors.append(f"{path}.qualification must be object")
        else:
            for key in ("static", "local_integration", "live_integration", "end_to_end"):
                if qualification.get(key) not in QUALIFICATION_STATUSES:
                    errors.append(f"{path}.qualification.{key} invalid: {qualification.get(key)!r}")
        evidence_refs = service.get("evidence_refs")
        if not isinstance(evidence_refs, list) or not evidence_refs or not all(isinstance(v, str) and v for v in evidence_refs):
            errors.append(f"{path}.evidence_refs must be non-empty array of strings")
        source_refs = service.get("source_refs")
        if not isinstance(source_refs, list) or not source_refs or not all(isinstance(v, str) and v for v in source_refs):
            errors.append(f"{path}.source_refs must be non-empty array of strings")
        provenance = service.get("provenance")
        if provenance is not None:
            if not isinstance(provenance, dict):
                errors.append(f"{path}.provenance must be object")
            else:
                if provenance.get("freshness") not in FRESHNESS_STATUSES:
                    errors.append(f"{path}.provenance.freshness invalid")
                if provenance.get("observed_at") is not None and not _is_timestamp(provenance.get("observed_at")):
                    errors.append(f"{path}.provenance.observed_at invalid")
                bound = provenance.get("bound_sha")
                if bound is not None and not _is_sha_or_unknown(bound):
                    errors.append(f"{path}.provenance.bound_sha invalid")

    # Cross-service link targets and catalog required coverage.
    for sid, deps in found_edges.items():
        for target in deps:
            if target not in seen_services:
                errors.append(f"service {sid} dependency target missing from services: {target}")
    for catalog_service in SERVICE_CATALOG:
        sid = catalog_service["id"]
        if sid not in seen_services:
            errors.append(f"required catalog service missing: {sid}")
            continue
        deps_by_target = found_edges.get(sid, {})
        for target, required, kind in catalog_service.get("dependencies", []):
            dep = deps_by_target.get(target)
            if dep is None:
                if required:
                    errors.append(f"missing required dependency link {sid}->{target}")
                continue
            if dep.get("required") != bool(required):
                errors.append(f"dependency link {sid}->{target} required flag mismatch (expected {required})")
            if dep.get("connectivity") == "PASS" and dep.get("required") is True:
                # PASS requires an evidence ref; already checked non-empty. Additional guard:
                if not isinstance(dep.get("evidence_ref"), str) or not dep.get("evidence_ref"):
                    errors.append(f"required PASS link {sid}->{target} lacks evidence_ref")
        if catalog_service.get("required") is True and sid not in seen_services:
            errors.append(f"required catalog service missing: {sid}")

    summary = document.get("summary")
    if not isinstance(summary, dict):
        errors.append("summary must be object")
    else:
        for key in ("services_total", "required_services_total", "links_total", "required_links_total"):
            if not isinstance(summary.get(key), int) or isinstance(summary.get(key), bool) or summary.get(key) < 0:
                errors.append(f"summary.{key} must be non-negative integer")
        for key in ("connectivity_counts", "readiness_counts"):
            counts = summary.get(key)
            if not isinstance(counts, dict):
                errors.append(f"summary.{key} must be object")
        if isinstance(services, list):
            expected = _validate_generated_summary([s for s in services if isinstance(s, dict)])
            if summary.get("services_total") != expected["services_total"]:
                errors.append("summary.services_total does not match services")
            if summary.get("required_services_total") != expected["required_services_total"]:
                errors.append("summary.required_services_total does not match services")
            if summary.get("links_total") != expected["links_total"]:
                errors.append("summary.links_total does not match dependency links")
            if summary.get("required_links_total") != expected["required_links_total"]:
                errors.append("summary.required_links_total does not match dependency links")
            if summary.get("connectivity_counts") != expected["connectivity_counts"]:
                errors.append("summary.connectivity_counts does not match dependency links")
            if summary.get("readiness_counts") != expected["readiness_counts"]:
                errors.append("summary.readiness_counts does not match services")
    notes = document.get("notes")
    if not isinstance(notes, list) or not all(isinstance(n, str) for n in notes):
        errors.append("notes must be array of strings")
    validation = document.get("validation")
    if validation is not None:
        if not isinstance(validation, dict):
            errors.append("validation must be object")
        else:
            if validation.get("status") not in ("PASS", "FAIL"):
                errors.append("validation.status invalid")
            if not isinstance(validation.get("errors"), list):
                errors.append("validation.errors must be array")
    return errors


def collect(repo_root: str | Path = ".", **kwargs: Any) -> dict[str, Any]:
    """Alias for :func:`collect_service_connectivity` (read-only)."""
    return collect_service_connectivity(repo_root, **kwargs)


def validate(document: Any) -> list[str]:
    """Alias for :func:`validate_service_connectivity`."""
    return validate_service_connectivity(document)


validate_document = validate_service_connectivity


# ---------------------------------------------------------------------------
# public helpers
# ---------------------------------------------------------------------------


def iter_links(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return flattened dependency links derived from service records."""
    links: list[dict[str, Any]] = []
    services = document.get("services") if isinstance(document, Mapping) else None
    if not isinstance(services, list):
        return links
    for service in services:
        if not isinstance(service, Mapping):
            continue
        sid = service.get("id")
        for dep in service.get("dependencies") or []:
            if isinstance(dep, Mapping):
                row = dict(dep)
                row["service_id"] = sid
                row["dependency_service_id"] = dep.get("service_id")
                links.append(row)
    return links


def list_services(repo_root: str | Path | None = None) -> list[dict[str, Any]]:
    """Return catalog service metadata (read-only; no status derivation)."""
    root = Path(repo_root).expanduser() if repo_root is not None else None
    registry_rows: set[str] = set()
    if root is not None and root.is_dir():
        registry = _load_registry(root.resolve())
        registry_rows = {row["component"] for row in registry["rows"]}
    out: list[dict[str, Any]] = []
    for service in SERVICE_CATALOG:
        out.append(
            {
                "id": service["id"],
                "name": service["name"],
                "component": service["component"],
                "required": bool(service["required"]),
                "registry_rows": list(service.get("registry_rows", [])),
                "registry_row_present": any(row in registry_rows for row in service.get("registry_rows", [])) if root is not None else None,
                "bounded_contexts": list(service.get("bounded_contexts", [])),
                "runtime_service_ids": list(service.get("runtime_service_ids", [])),
                "release_component": service.get("release_component"),
                "dependencies": [
                    {"service_id": target, "required": bool(required), "kind": kind}
                    for target, required, kind in service.get("dependencies", [])
                ],
            }
        )
    return out


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _json_bytes(document: Any) -> bytes:
    return (json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="service_topology.py",
        description="Derive and validate AlphaDev service connectivity records read-only from existing sources/evidence.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    collect = sub.add_parser("collect", help="collect derived service connectivity JSON read-only")
    collect.add_argument("--repo-root", default=".", metavar="PATH", help="repository/worktree root (default: .)")
    collect.add_argument("--observed-at", default=None, metavar="ISO", help="reference UTC timestamp YYYY-MM-DDTHH:MM:SSZ (default: Git HEAD commit time)")
    collect.add_argument("--evidence-root", default=None, metavar="PATH", help="optional local evidence root for read-only lookup fallback")
    collect.add_argument("--max-age-seconds", type=int, default=DEFAULT_MAX_AGE_SECONDS, metavar="N", help="freshness max age seconds (default 86400)")
    collect.add_argument("--no-evidence-index", action="store_true", help="do not read EVIDENCE_INDEX.json or external evidence receipts")
    collect.add_argument("--output", "--out", dest="output", default=None, metavar="PATH", help="write deterministic JSON to explicit PATH (default: stdout)")

    validate = sub.add_parser("validate", help="validate a service connectivity JSON document")
    validate.add_argument("--input", required=True, metavar="PATH", help="service-connectivity JSON file")
    validate.add_argument("--output", "--out", dest="output", default=None, metavar="PATH", help="optional validate summary output path")
    validate.add_argument("--repo-root", default=None, metavar="PATH", help="optional repository root (informational; validates document only)")

    listing = sub.add_parser("list-services", help="list catalog services and dependency expectations")
    listing.add_argument("--repo-root", default=None, metavar="PATH", help="optional repository root to check registry row presence")
    listing.add_argument("--output", "--out", dest="output", default=None, metavar="PATH", help="optional output path (default stdout)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "collect":
        if args.max_age_seconds < 0:
            sys.stderr.write("error: --max-age-seconds must be >= 0\n")
            return 2
        try:
            document = collect_service_connectivity(
                args.repo_root,
                observed_at=args.observed_at,
                evidence_root=args.evidence_root,
                max_age_seconds=args.max_age_seconds,
                use_evidence_index=not args.no_evidence_index,
            )
        except ValueError as exc:
            sys.stderr.write(f"error: {_sanitize(exc, 300)}\n")
            return 2
        except Exception as exc:  # pragma: no cover - defensive CLI boundary
            sys.stderr.write(f"error: {_sanitize(exc, 300)}\n")
            return 2
        payload = _json_bytes(document)
        if args.output:
            try:
                _atomic_write(Path(args.output).expanduser(), payload)
            except OSError as exc:
                sys.stderr.write(f"error: unable to write output: {_sanitize(exc, 300)}\n")
                return 2
        else:
            sys.stdout.buffer.write(payload)
            sys.stdout.buffer.flush()
        return 0 if document.get("validation", {}).get("status") == "PASS" else 1
    if args.command == "validate":
        path = Path(args.input).expanduser()
        data, digest, error = _read_json(path)
        if error:
            sys.stderr.write(f"error: {_sanitize(error, 300)}\n")
            return 2
        errors = validate_service_connectivity(data)
        summary = {
            "schema": SCHEMA,
            "input": path.name,
            "input_sha256": digest,
            "valid": not errors,
            "errors": errors[:100],
        }
        payload = _json_bytes(summary)
        if args.output:
            try:
                _atomic_write(Path(args.output).expanduser(), payload)
            except OSError as exc:
                sys.stderr.write(f"error: unable to write output: {_sanitize(exc, 300)}\n")
                return 2
        else:
            sys.stdout.buffer.write(payload)
            sys.stdout.buffer.flush()
        return 0 if not errors else 1
    if args.command == "list-services":
        services = list_services(args.repo_root)
        payload = _json_bytes({"schema": SCHEMA, "services": services})
        if args.output:
            try:
                _atomic_write(Path(args.output).expanduser(), payload)
            except OSError as exc:
                sys.stderr.write(f"error: unable to write output: {_sanitize(exc, 300)}\n")
                return 2
        else:
            sys.stdout.buffer.write(payload)
            sys.stdout.buffer.flush()
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
