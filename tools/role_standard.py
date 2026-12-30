"""AlphaDev V8 unified agentic engineering standard.

This module is the single source for the responsibility levels, role library,
team profiles, model-routing policy, lifecycle and separation-of-duties
contract. `agents/roles.json` is generated from it (together with the nine
project roles in `tools.project_standard`); no parallel role YAML is created.

The concrete model IDs live in `agents/model-registry.json`; this policy only
names capability profiles and keeps routing provisional until qualification.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Mapping

SCHEMA = "alphadev.role-standard/1"
MODEL_REGISTRY_SCHEMA = "alphadev.model-registry/1"

RESPONSIBILITY_LEVELS: tuple[dict[str, Any], ...] = (
    {
        "id": "L1", "name": "Engineering Execution",
        "purpose": "Well-specified implementation: code, fixes, tests, migrations and concrete file changes.",
        "owns": ["bounded implementation", "local self-check"],
        "does_not_own": ["project decomposition", "architecture approval", "independent acceptance"],
        "default_model_profile": "execution",
    },
    {
        "id": "L2", "name": "Engineering Specialists",
        "purpose": "Analysis, specialized work, integration, documentation and standard verification.",
        "owns": ["module analysis", "review", "integration", "release preparation", "knowledge consolidation"],
        "does_not_own": ["final architecture authority", "release acceptance", "self-approval"],
        "default_model_profile": "specialist",
    },
    {
        "id": "L3", "name": "Engineering Intelligence",
        "purpose": "Goals, architecture, decomposition, critical decisions and independent acceptance.",
        "owns": ["roadmap and decomposition", "architecture decisions", "critical review", "systemic acceptance"],
        "does_not_own": ["mechanical implementation", "re-reading the whole repository by default"],
        "default_model_profile": "orchestration",
    },
)

PERMISSION_KEYS = ("source_write", "merge", "deploy", "review")
LEVEL_ORDER = {"L1": 1, "L2": 2, "L3": 3}
TEAM_ROLE_STATES = frozenset({"required", "conditional", "optional"})
TARGET_POLICY_STATUS = "TARGET_POLICY_UNQUALIFIED"
TARGET_REGISTRY_STATUS = "TARGET_UNQUALIFIED"


def _role(role_id: str, title: str, level: str, focus: str, capabilities: list[str], *,
          escalation: str | None = None, source_write: bool = False, review: bool = False,
          merge: bool = False, deploy: bool = False, independent: bool = False,
          model_profile: str | None = None) -> dict[str, Any]:
    profile = model_profile or ("execution" if level == "L1" else
                                "orchestration" if level == "L3" else "specialist")
    return {
        "id": role_id,
        "title": title,
        "responsibility_level": level,
        "escalation_level": escalation,
        "focus": focus,
        "capabilities": capabilities,
        "model_policy_profile": profile,
        "runtime": {"preferred": "opencode", "alternatives": ["codex"]},
        "permissions": {
            "source_write": source_write, "merge": merge, "deploy": deploy, "review": review,
        },
        "acceptance": {"independent_from_author": independent, "exact_candidate_sha": True},
    }


ROLE_LIBRARY: tuple[dict[str, Any], ...] = (
    # Engineering leadership (L3)
    _role("engineering-lead", "Engineering Lead", "L3",
          "Overall engineering goal, context integrity and quality of the delivered outcome.",
          ["goal-setting", "decomposition", "risk-management", "critical-review"], review=True,
          independent=True),
    _role("project-orchestrator", "Project Orchestrator", "L3",
          "Roadmap, dependencies, task assignment, coordination and blocker resolution.",
          ["planning", "dependency-graph", "coordination", "xplan-binding"], review=True,
          independent=True),
    _role("architecture-lead", "Architecture Lead", "L3",
          "Architecture, bounded contexts, contracts and critical technical decisions.",
          ["architecture-review", "contract-design", "module-boundaries"], review=True,
          independent=True),
    _role("product-owner", "Product Owner", "L3",
          "Requirements, scope, acceptance criteria and final product acceptance.",
          ["requirements", "acceptance-criteria", "product-acceptance"], review=True,
          independent=True),
    _role("independent-qa-lead", "Independent QA Lead", "L3",
          "Independent qualification, risk-based acceptance and release recommendation.",
          ["qualification", "risk-assessment", "independent-acceptance"], review=True,
          independent=True),
    # Execution (L1/L2)
    _role("backend-engineer", "Backend Engineer", "L1",
          "Backend, API and business logic within the approved scope.",
          ["implementation", "unit-tests", "api-implementation"], source_write=True),
    _role("frontend-engineer", "Frontend Engineer", "L1",
          "Frontend and UI implementation within the approved scope.",
          ["implementation", "ui-tests", "accessibility"], source_write=True),
    _role("fullstack-engineer", "Fullstack Engineer", "L1",
          "End-to-end implementation across UI and API within the approved scope.",
          ["implementation", "integration-tests"], escalation="L2", source_write=True),
    _role("data-engineer", "Data Engineer", "L1",
          "Data pipelines, deterministic batch jobs and SQL transformations.",
          ["pipeline-implementation", "dq-checks", "sql"], escalation="L2", source_write=True),
    _role("database-engineer", "Database Engineer", "L2",
          "Database design, migrations, constraints and data integrity.",
          ["schema-design", "migrations", "integrity-review"], review=True, source_write=True),
    _role("integration-engineer", "Integration Engineer", "L2",
          "External and internal integrations, adapters and compatibility.",
          ["integration-design", "adapter-tests", "compatibility-review"], review=True,
          source_write=True),
    _role("devops-engineer", "DevOps Engineer", "L2",
          "CI/CD, infrastructure, deployment manifests and rollback readiness.",
          ["ci-design", "infrastructure", "deployment-config"], review=True, source_write=True),
    _role("test-engineer", "Test Engineer", "L1",
          "Unit, integration and regression tests tied to exact source.",
          ["test-design", "regression-tests", "coverage-evidence"], source_write=True),
    _role("refactoring-engineer", "Refactoring Engineer", "L1",
          "Behavior-preserving simplification and scoped architecture refactoring.",
          ["refactoring", "regression-tests", "dead-code-analysis"], escalation="L2",
          source_write=True),
    # Context, research and product
    _role("knowledge-engineer", "Knowledge Engineer", "L2",
          "Alpha-Wiki memory, canonical context, provenance and continuity.",
          ["context-assembly", "wiki-maintenance", "handoff"], model_profile="knowledge"),
    _role("technical-writer", "Technical Writer", "L1",
          "Documentation and specifications for changed or owned modules.",
          ["technical-writing", "docs-validation", "canon-update"], escalation="L2",
          model_profile="knowledge"),
    _role("research-agent", "Research Agent", "L1",
          "Technical research and evidence collection without production changes.",
          ["source-analysis", "comparative-research", "uncertainty-reporting"], escalation="L2"),
    _role("business-analyst", "Business Analyst", "L2",
          "Requirement formalization, acceptance criteria and business constraints.",
          ["requirements", "domain-modeling", "acceptance-criteria"], review=True,
          model_profile="knowledge"),
    _role("ux-engineer", "UX Engineer", "L2",
          "User scenarios, interaction quality and accessibility expectations.",
          ["user-flows", "accessibility-review", "usability-checks"], review=True),
    _role("seo-engineer", "SEO Engineer", "L1",
          "Public-web discoverability, metadata and structured data quality.",
          ["seo-checks", "metadata", "structured-data"], escalation="L2"),
    # Verification, merge and release
    _role("code-reviewer", "Code Reviewer", "L2",
          "Code quality, tests and architecture conformance on an exact candidate SHA.",
          ["code-review", "test-evidence-review", "exact-sha"], review=True, independent=True),
    _role("security-reviewer", "Security Reviewer", "L2",
          "Security, permissions, secrets and adversarial failure modes.",
          ["security-review", "permission-review", "secret-scan"], escalation="L3",
          review=True, independent=True),
    _role("contract-reviewer", "Contract Reviewer", "L2",
          "API, SQL and event contract compatibility against the correct baseline.",
          ["contract-review", "compatibility-diff", "schema-validation"], review=True,
          independent=True),
    _role("independent-reviewer", "Independent Reviewer", "L2",
          "Independent verification not involved in implementation.",
          ["repository-read", "architecture-review", "api-contract-review", "test-evidence-review"],
          escalation="L3", review=True, independent=True),
    _role("integration-owner", "Integration Owner", "L2",
          "Reconciliation and integration of results from multiple agents.",
          ["result-reconciliation", "conflict-resolution", "branch-integration"], merge=True),
    _role("merge-owner", "Merge Owner", "L2",
          "Merge of a reviewed exact SHA only when required checks and approvals pass.",
          ["branch-protection-check", "approval-check", "exact-sha"], review=True, merge=True),
    _role("release-engineer", "Release Engineer", "L2",
          "Release candidate, reproducible artifact, release BOM and release notes.",
          ["release-bom", "artifact-digest", "release-notes"], review=True),
    _role("deployment-operator", "Deployment Operator", "L2",
          "Deployment of an approved artifact to an authorized environment.",
          ["deployment-manifest", "smoke-test", "rollback-readiness"], deploy=True),
    _role("release-acceptance-owner", "Release Acceptance Owner", "L3",
          "Final independent release acceptance against the approved contract.",
          ["release-acceptance", "evidence-review", "risk-signoff"], review=True,
          independent=True),
    _role("incident-recovery-engineer", "Incident Recovery Engineer", "L2",
          "Rollback, recovery and incident investigation within scoped permissions.",
          ["rollback", "recovery", "incident-evidence"], escalation="L3", review=True),
)

TEAM_PROFILES: tuple[dict[str, Any], ...] = (
    {"id": "small-fix", "description": "One bounded implementation and independent review.",
     "roles": {"backend-engineer": "required", "test-engineer": "required",
               "independent-reviewer": "required"}},
    {"id": "backend-engineering", "description": "Backend feature or change with lead oversight.",
     "roles": {"engineering-lead": "required", "backend-engineer": "required",
               "test-engineer": "required", "independent-reviewer": "required",
               "architecture-lead": "conditional", "release-engineer": "conditional",
               "deployment-operator": "conditional"}},
    {"id": "feature-delivery", "description": "Product feature across frontend/backend.",
     "roles": {"engineering-lead": "required", "project-orchestrator": "required",
               "architecture-lead": "conditional", "frontend-engineer": "required",
               "backend-engineer": "required", "test-engineer": "required",
               "independent-reviewer": "required", "release-engineer": "conditional"}},
    {"id": "financial-release", "description": "Risky financial change with separated acceptance.",
     "roles": {"engineering-lead": "required", "architecture-lead": "required",
               "backend-engineer": "required", "database-engineer": "required",
               "security-reviewer": "required", "contract-reviewer": "required",
               "independent-reviewer": "required", "merge-owner": "required",
               "release-engineer": "required", "deployment-operator": "required",
               "release-acceptance-owner": "required",
               "incident-recovery-engineer": "conditional"}},
    {"id": "research", "description": "Research and context work without a release path.",
     "roles": {"research-agent": "required", "knowledge-engineer": "required",
               "technical-writer": "conditional", "independent-reviewer": "optional"}},
)

MODEL_POLICY: dict[str, Any] = {
    "schema": "alphadev.model-policy/1",
    "status": "TARGET_POLICY_UNQUALIFIED",
    "principle": "Route by task class, risk, context need and capability; frontier models are not the default for mechanical work.",
    "profiles": {
        "execution": {"level": "L1", "profile": "efficient-coding",
                      "candidate_classes": ["kimi", "deepseek-flash", "qualified-efficient-models"]},
        "specialist": {"level": "L2", "profile": "balanced-reasoning",
                       "candidate_classes": ["balanced-models", "reasoning-models"]},
        "knowledge": {"level": "L2", "profile": "long-context",
                      "candidate_classes": ["long-context-models"]},
        "orchestration": {"level": "L3", "profile": "frontier-reasoning",
                          "candidate_classes": ["codex", "claude", "qualified-frontier-models"]},
        "deterministic": {"llm_required": False, "tools": ["git", "sql", "ci", "linters", "coverage", "contract-validators"]},
    },
    "task_routing": [
        {"task_class": "bug-fix", "level": "L1", "profile": "execution"},
        {"task_class": "unit-tests", "level": "L1", "profile": "execution"},
        {"task_class": "approved-api-implementation", "level": "L1", "profile": "execution"},
        {"task_class": "single-module-documentation", "level": "L1", "profile": "execution"},
        {"task_class": "large-repository-analysis", "level": "L2", "profile": "knowledge"},
        {"task_class": "large-documentation-structuring", "level": "L2", "profile": "knowledge"},
        {"task_class": "cross-module-integration", "level": "L2", "profile": "specialist"},
        {"task_class": "code-review", "level": "L2", "profile": "specialist"},
        {"task_class": "sql-migration-review", "level": "L2", "profile": "specialist", "risk_escalation": "L3"},
        {"task_class": "architecture-design", "level": "L3", "profile": "orchestration"},
        {"task_class": "complex-financial-invariant", "level": "L3", "profile": "orchestration"},
        {"task_class": "independent-critical-review", "level": "L3", "profile": "orchestration"},
        {"task_class": "repeated-defect-fix", "level": "L2", "profile": "specialist", "risk_escalation": "L3"},
        {"task_class": "roadmap-management", "level": "L3", "profile": "orchestration"},
    ],
    "escalation_triggers": [
        "review-or-acceptance-failure", "repeated-defect", "architectural-uncertainty",
        "high-risk-change", "insufficient-capability", "context-quality-failure",
        "independent-review-request",
    ],
    "model_registry_ref": "agents/model-registry.json",
}

LIFECYCLE: tuple[str, ...] = (
    "requirements", "architecture-plan", "context-assignment", "implementation",
    "local-verification", "merge-request", "independent-review", "ci-qualification",
    "merge", "release-candidate", "stage-deployment", "product-acceptance",
    "production-release", "post-deployment-verification", "accept-and-learn",
)

SEPARATION_OF_DUTIES: tuple[dict[str, str], ...] = (
    {"action": "implement", "actor": "execution-agent", "precondition": "bounded-scope"},
    {"action": "review", "actor": "reviewer", "precondition": "independent-from-author-and-exact-sha"},
    {"action": "approve", "actor": "independent-reviewer", "precondition": "exact-candidate-sha"},
    {"action": "merge", "actor": "merge-owner-or-ci", "precondition": "all-required-gates-and-approvals"},
    {"action": "build", "actor": "ci", "precondition": "reproducible-artifact"},
    {"action": "release", "actor": "release-engineer", "precondition": "release-contract-and-bom"},
    {"action": "deploy", "actor": "deployment-operator-or-ci", "precondition": "approved-environment-and-artifact"},
    {"action": "accept", "actor": "qa-or-product-owner", "precondition": "verified-outcome"},
    {"action": "rollback", "actor": "deployment-operator", "precondition": "runbook-and-recovery-evidence"},
)


def role_standard() -> dict[str, Any]:
    return copy.deepcopy({
        "schema": SCHEMA,
        "responsibility_levels": list(RESPONSIBILITY_LEVELS),
        "role_library": list(ROLE_LIBRARY),
        "team_profiles": list(TEAM_PROFILES),
        "model_policy": MODEL_POLICY,
        "lifecycle": list(LIFECYCLE),
        "separation_of_duties": list(SEPARATION_OF_DUTIES),
    })


def validate_role_standard(doc: Mapping[str, Any]) -> list[str]:
    """Validate the single-source role/team/model-policy contract.

    Accepts either the standard payload from :func:`role_standard` or the
    generated ``agents/roles.json`` document, which embeds the same sections.
    """
    errors: list[str] = []
    level_rows = doc.get("responsibility_levels")
    if not isinstance(level_rows, list):
        errors.append("responsibility_levels must be a list")
        level_rows = []
    levels = {row.get("id") for row in level_rows if isinstance(row, Mapping)}
    if levels != set(LEVEL_ORDER) or len(level_rows) != len(LEVEL_ORDER):
        errors.append("responsibility levels must be L1, L2, L3")
    policy = doc.get("model_policy")
    if not isinstance(policy, Mapping):
        errors.append("model_policy must be an object")
        policy = {}
    if policy.get("schema") != "alphadev.model-policy/1":
        errors.append("model_policy.schema must be 'alphadev.model-policy/1'")
    if policy.get("status") != TARGET_POLICY_STATUS:
        errors.append(f"model_policy.status must be {TARGET_POLICY_STATUS!r}")
    profiles = policy.get("profiles")
    if not isinstance(profiles, Mapping) or not profiles:
        errors.append("model_policy.profiles must be a non-empty object")
        profiles = {}
    for profile_id, profile in profiles.items():
        if not isinstance(profile, Mapping):
            errors.append(f"model profile {profile_id}: must be an object")
            continue
        if profile_id == "deterministic":
            if profile.get("llm_required") is not False:
                errors.append("deterministic model profile must set llm_required=false")
            tools = profile.get("tools")
            if not isinstance(tools, list) or not tools or not all(isinstance(item, str) and item for item in tools):
                errors.append("deterministic model profile must list deterministic tools")
        else:
            if profile.get("level") not in LEVEL_ORDER:
                errors.append(f"model profile {profile_id}: invalid level")
            if not isinstance(profile.get("profile"), str) or not profile.get("profile"):
                errors.append(f"model profile {profile_id}: missing capability profile")
            classes = profile.get("candidate_classes")
            if not isinstance(classes, list) or not classes or not all(isinstance(item, str) and item for item in classes):
                errors.append(f"model profile {profile_id}: candidate_classes must be a non-empty list")
    for row in level_rows:
        if isinstance(row, Mapping):
            default_profile = row.get("default_model_profile")
            if default_profile not in profiles:
                errors.append(f"level {row.get('id')}: unknown default_model_profile {default_profile!r}")

    roles = doc.get("role_library")
    if not isinstance(roles, list) or not roles:
        errors.append("role_library must be a non-empty list")
        roles = []
    ids: list[str] = []
    for role in roles:
        if not isinstance(role, Mapping):
            errors.append("role_library entries must be objects")
            continue
        role_id = role.get("id")
        if not isinstance(role_id, str) or not role_id:
            errors.append("role id must be a non-empty string")
            continue
        if role_id in ids:
            errors.append(f"duplicate role id {role_id!r}")
        ids.append(role_id)
        if not isinstance(role.get("title"), str) or not role.get("title"):
            errors.append(f"{role_id}: title is required")
        level = role.get("responsibility_level")
        if level not in levels:
            errors.append(f"{role_id}: unknown responsibility level")
        escalation = role.get("escalation_level")
        if escalation is not None:
            if escalation not in levels:
                errors.append(f"{role_id}: unknown escalation level")
            elif level in LEVEL_ORDER and escalation in LEVEL_ORDER and LEVEL_ORDER[escalation] <= LEVEL_ORDER[level]:
                errors.append(f"{role_id}: escalation level must be higher than responsibility level")
        if role.get("model_policy_profile") not in profiles:
            errors.append(f"{role_id}: unknown model profile")
        permissions = role.get("permissions")
        if not isinstance(permissions, Mapping) or set(permissions) != set(PERMISSION_KEYS):
            errors.append(f"{role_id}: permission keys must be {PERMISSION_KEYS}")
        elif not all(isinstance(permissions[key], bool) for key in PERMISSION_KEYS):
            errors.append(f"{role_id}: permission values must be booleans")
        acceptance = role.get("acceptance")
        if not isinstance(acceptance, Mapping) or acceptance.get("exact_candidate_sha") is not True:
            errors.append(f"{role_id}: acceptance.exact_candidate_sha must be true")
        capabilities = role.get("capabilities")
        if not isinstance(capabilities, list) or not capabilities or not all(isinstance(item, str) and item for item in capabilities):
            errors.append(f"{role_id}: capabilities must be a non-empty list")
        runtime = role.get("runtime")
        if not isinstance(runtime, Mapping) or runtime.get("preferred") != "opencode":
            errors.append(f"{role_id}: runtime.preferred must be 'opencode'")
    known = set(ids)

    teams = doc.get("team_profiles")
    if not isinstance(teams, list) or not teams:
        errors.append("team_profiles must be a non-empty list")
        teams = []
    team_ids: set[str] = set()
    for team in teams:
        if not isinstance(team, Mapping):
            errors.append("team_profiles entries must be objects")
            continue
        team_id = team.get("id")
        if not isinstance(team_id, str) or not team_id:
            errors.append("team profile id must be a non-empty string")
            continue
        if team_id in team_ids:
            errors.append(f"duplicate team profile id {team_id!r}")
        team_ids.add(team_id)
        team_roles = team.get("roles")
        if not isinstance(team_roles, Mapping) or not team_roles:
            errors.append(f"team {team_id}: roles must be a non-empty object")
            continue
        for role_id, state in team_roles.items():
            if role_id not in known:
                errors.append(f"team {team_id}: unknown role {role_id}")
            if state not in TEAM_ROLE_STATES:
                errors.append(f"team {team_id}: role {role_id} has invalid state {state!r}")

    routing = policy.get("task_routing")
    if not isinstance(routing, list) or not routing:
        errors.append("model_policy.task_routing must be a non-empty list")
        routing = []
    task_classes: set[str] = set()
    for row in routing:
        if not isinstance(row, Mapping):
            errors.append("task_routing entries must be objects")
            continue
        task_class = row.get("task_class")
        if not isinstance(task_class, str) or not task_class:
            errors.append("task_routing task_class must be a non-empty string")
        elif task_class in task_classes:
            errors.append(f"duplicate task_class {task_class!r}")
        else:
            task_classes.add(task_class)
        level = row.get("level")
        profile_id = row.get("profile")
        if level not in levels:
            errors.append(f"task {task_class}: unknown level {level!r}")
        if profile_id not in profiles:
            errors.append(f"task {task_class}: unknown model profile {profile_id!r}")
        elif isinstance(profiles.get(profile_id), Mapping):
            profile_level = profiles[profile_id].get("level")
            if profile_level is not None and level in LEVEL_ORDER and profile_level != level:
                errors.append(
                    f"task {task_class}: level {level} does not match profile {profile_id} level {profile_level}"
                )
        escalation = row.get("risk_escalation")
        if escalation is not None and escalation not in levels:
            errors.append(f"task {task_class}: unknown risk_escalation {escalation!r}")
    triggers = policy.get("escalation_triggers")
    if not isinstance(triggers, list) or not triggers or not all(isinstance(item, str) and item for item in triggers):
        errors.append("model_policy.escalation_triggers must be a non-empty list")
    if not isinstance(policy.get("model_registry_ref"), str) or not policy.get("model_registry_ref"):
        errors.append("model_policy.model_registry_ref must be a non-empty path")
    return errors


def model_registry() -> dict[str, Any]:
    return {
        "schema": MODEL_REGISTRY_SCHEMA,
        "version": 1,
        "status": TARGET_REGISTRY_STATUS,
        "note": "Candidate routing classes only; concrete provider/model qualification is separate and must not be inferred.",
        "profiles": {
            "efficient-coding": {"level": "L1", "candidates": [
                {"provider": "opencode-go", "model": "deepseek-v4.1-flash", "qualification": TARGET_REGISTRY_STATUS},
                {"provider": "opencode-go", "model": "kimi-k2", "qualification": TARGET_REGISTRY_STATUS},
            ]},
            "balanced-reasoning": {"level": "L2", "candidates": [
                {"provider": "opencode-go", "model": "deepseek-v4.1-flash", "qualification": TARGET_REGISTRY_STATUS},
            ]},
            "long-context": {"level": "L2", "candidates": [
                {"provider": "qualified-long-context", "model": "UNAVAILABLE", "qualification": TARGET_REGISTRY_STATUS},
            ]},
            "frontier-reasoning": {"level": "L3", "candidates": [
                {"provider": "codex", "model": "qualified-frontier", "qualification": TARGET_REGISTRY_STATUS},
                {"provider": "claude", "model": "qualified-frontier", "qualification": TARGET_REGISTRY_STATUS},
            ]},
        },
    }


def validate_model_registry(registry: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(registry, Mapping):
        return ["model registry must be an object"]
    if registry.get("schema") != MODEL_REGISTRY_SCHEMA:
        errors.append(f"model registry schema must be {MODEL_REGISTRY_SCHEMA!r}")
    if registry.get("version") != 1:
        errors.append("model registry version must be 1")
    if registry.get("status") != TARGET_REGISTRY_STATUS:
        errors.append(f"model registry status must be {TARGET_REGISTRY_STATUS!r}")
    profiles = registry.get("profiles")
    if not isinstance(profiles, Mapping):
        return errors + ["model registry profiles must be an object"]
    expected = {
        entry["profile"]: entry
        for entry in MODEL_POLICY["profiles"].values()
        if isinstance(entry, Mapping) and "profile" in entry
    }
    if set(profiles) != set(expected):
        errors.append("model registry profiles must match the model policy capability profiles")
    for capability, expected_entry in expected.items():
        entry = profiles.get(capability)
        if not isinstance(entry, Mapping):
            errors.append(f"model registry profile {capability}: must be an object")
            continue
        if entry.get("level") != expected_entry.get("level"):
            errors.append(f"model registry profile {capability}: level mismatch")
        candidates = entry.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            errors.append(f"model registry profile {capability}: candidates must be a non-empty list")
            continue
        for candidate in candidates:
            if not isinstance(candidate, Mapping):
                errors.append(f"model registry profile {capability}: candidate must be an object")
                continue
            for key in ("provider", "model"):
                if not isinstance(candidate.get(key), str) or not candidate.get(key):
                    errors.append(f"model registry profile {capability}: candidate {key} is required")
            if candidate.get("qualification") != TARGET_REGISTRY_STATUS:
                errors.append(
                    f"model registry profile {capability}: candidate qualification must be {TARGET_REGISTRY_STATUS!r}"
                )
    return errors


def model_registry_text() -> str:
    return json.dumps(model_registry(), indent=2, sort_keys=True) + "\n"


def write_model_registry(root: Path) -> Path:
    path = Path(root) / "agents" / "model-registry.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(model_registry_text(), encoding="utf-8")
    return path


__all__ = ["ROLE_LIBRARY", "TEAM_PROFILES", "MODEL_POLICY", "LIFECYCLE",
           "SEPARATION_OF_DUTIES", "RESPONSIBILITY_LEVELS", "role_standard",
           "validate_role_standard", "model_registry", "validate_model_registry",
           "model_registry_text", "write_model_registry"]
