"""Read-only SOLID and hexagonal architecture governance for AlphaDev V5 (AD-02-SOLID).

The module composes the existing deterministic validators instead of duplicating them:

* ``tools.architecture_governance`` validates an embedded hexagonal/engineering
  architecture profile (layers, allowed dependency direction, domain isolation,
  forbidden imports/boundaries and module cycles).
* ``tools.module_architecture`` validates bounded-context/module boundaries and
  its existing baseline ratchet when a module policy is supplied.
* Focused stdlib AST checks add Python port-interface surface indicators,
  adapter method coverage, composition-root adapter registration and exception
  lifecycle handling.
* ``ContractSuite`` / ``run_adapter_contracts`` execute declared shared
  behavioral adapter capabilities/cases.

It is deterministic, stdlib-only, performs no network access, reads no
credentials, and writes no files unless the CLI is given an explicit ``--out``
path. ``solid_compliance_percentage`` is always ``null``: no numeric SOLID
compliance score is computed or claimed. Qualitative review items are returned
separately as ``REVIEW_REQUIRED``.

Importable API:
    load_policy, validate_policy, policy_digest, validate_repository,
    check_repository, build_adoption_baseline, ContractSuite, run_contract_suite,
    run_adapter_contracts, receipt_to_json, main

CLI:
    python3 -m tools.solid_governance check --root . --profile backend-hexagonal
    python3 -m tools.solid_governance validate-policy --policy architecture/solid-policy.json
    python3 -m tools.solid_governance baseline --root . --profile backend-hexagonal
"""
from __future__ import annotations

import argparse
import ast
import datetime
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from tools import architecture_governance as ag
from tools import module_architecture as ma

SCHEMA_POLICY = "alphadev.solid-engineering-policy/v1"
SCHEMA_RECEIPT = "alphadev.solid-engineering-receipt/v1"
SCHEMA_BASELINE = "alphadev.solid-adoption-baseline/v1"
SCHEMA_CONTRACT = "alphadev.adapter-contract-receipt/v1"
TOOL_NAME = "tools.solid_governance"
TOOL_VERSION = "1.0.0"
DEFAULT_POLICY = "architecture/solid-policy.json"
DEFAULT_PROFILE = "backend-hexagonal"

PROFILES = (
    "backend-hexagonal",
    "frontend",
    "library",
    "infrastructure",
    "documentation",
)
REQUIRED_PRINCIPLES = (
    "SRP",
    "OCP",
    "LSP",
    "ISP",
    "DIP",
    "DRY",
    "KISS",
    "YAGNI",
    "SoC",
    "HIGH_COHESION",
    "LOW_COUPLING",
)
FINDING_PRINCIPLES = set(REQUIRED_PRINCIPLES) | {"PROVENANCE", "UNKNOWN"}
CHECKS = {
    "architecture_governance",
    "module_architecture",
    "solid_static",
    "adapter_contract",
}
SEVERITIES = {"error", "unresolved", "warning", "info"}
CHECK_STATUSES = {"PASS", "FAIL", "PARTIAL", "NOT_RUN", "UNKNOWN", "SKIPPED"}
STATUSES = {"PASS", "FAIL", "PARTIAL", "NOT_RUN", "UNKNOWN"}

PROVENANCE_CODES = frozenset(
    {
        "SOURCE_SHA_UNKNOWN",
        "SOURCE_STATE_UNKNOWN",
        "SOURCE_WORKTREE_DIRTY",
        "NO_SOURCE_FILES",
        "SOURCE_ROOT_MISSING",
    }
)

ARCH_RULE_MAP: dict[str, tuple[str, str]] = {
    "FORBIDDEN_DEPENDENCY": ("SOLID_DIP_LAYER_DEPENDENCY", "DIP"),
    "FORBIDDEN_IMPORT": ("SOLID_DIP_INFRASTRUCTURE_LEAK", "DIP"),
    "DOMAIN_IO_LEAK": ("SOLID_DIP_INFRASTRUCTURE_LEAK", "DIP"),
    "DOMAIN_LAYER_LEAK": ("SOLID_DIP_INFRASTRUCTURE_LEAK", "DIP"),
    "FORBIDDEN_BOUNDARY": ("SOLID_SOC_FORBIDDEN_BOUNDARY", "SoC"),
    "CIRCULAR_DEPENDENCY": ("SOLID_LOW_COUPLING_CYCLE", "LOW_COUPLING"),
    "CIRCULAR_LAYER_DEPENDENCY": ("SOLID_LOW_COUPLING_CYCLE", "LOW_COUPLING"),
    "UNMAPPED_MODULE": ("SOLID_SOC_UNMAPPED", "SoC"),
    "AMBIGUOUS_LAYER": ("SOLID_SOC_UNMAPPED", "SoC"),
    "UNMAPPED_TARGET": ("SOLID_SOC_UNMAPPED", "SoC"),
    "UNRESOLVED_IMPORT": ("SOLID_DIP_UNRESOLVED_IMPORT", "DIP"),
    "PARSE_ERROR": ("SOLID_PROVENANCE_UNKNOWN", "PROVENANCE"),
    "SOURCE_SHA_UNKNOWN": ("SOLID_PROVENANCE_UNKNOWN", "PROVENANCE"),
    "SOURCE_STATE_UNKNOWN": ("SOLID_PROVENANCE_UNKNOWN", "PROVENANCE"),
    "SOURCE_WORKTREE_DIRTY": ("SOLID_PROVENANCE_UNKNOWN", "PROVENANCE"),
    "NO_SOURCE_FILES": ("SOLID_PROVENANCE_UNKNOWN", "PROVENANCE"),
    "SOURCE_ROOT_MISSING": ("SOLID_PROVENANCE_UNKNOWN", "PROVENANCE"),
}

MODULE_UNRESOLVED_RULES = frozenset({"UNMAPPED_MODULE", "AMBIGUOUS_MODULE_OWNERSHIP", "UNRESOLVED_INTERNAL_IMPORT"})
MODULE_CYCLE_RULES = frozenset({"MODULE_CYCLE", "CONTEXT_CYCLE"})

_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_SHA64_RE = re.compile(r"^[0-9a-f]{64}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_ABSOLUTE_TEXT_RE = re.compile(r"(?:^|[\s\"'(])(?:/Users/|/private/|/var/|/tmp/|/home/|[A-Za-z]:\\)")


class SolidGovernanceError(Exception):
    """Base error for invalid SOLID policy, repository or contract input."""


class PolicyError(SolidGovernanceError):
    """SOLID policy or adoption baseline is malformed or semantically invalid."""


class RepositoryError(SolidGovernanceError):
    """Repository path or validation input is unusable."""


class ContractError(SolidGovernanceError):
    """Behavioral contract suite definition or adapter input is invalid."""


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def utc_now() -> str:
    return (
        datetime.datetime.now(datetime.timezone.utc)
        .replace(microsecond=0)
        .strftime("%Y-%m-%dT%H:%M:%SZ")
    )


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _short(message: str, limit: int = 600) -> str:
    text = str(message).replace("\r", " ").replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _require_mapping(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise PolicyError(f"{field} must be a JSON object")
    return value


def _require_list(value: Any, field: str, *, non_empty: bool = False) -> list[Any]:
    if not isinstance(value, list):
        raise PolicyError(f"{field} must be an array")
    if non_empty and not value:
        raise PolicyError(f"{field} must be a non-empty array")
    return value


def _require_text(value: Any, field: str, *, max_length: int = 500) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PolicyError(f"{field} must be a non-empty string")
    if len(value) > max_length:
        raise PolicyError(f"{field} exceeds {max_length} characters")
    if _CONTROL_RE.search(value):
        raise PolicyError(f"{field} must be single-line text without control characters")
    return value


def _require_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise PolicyError(f"{field} must be a boolean")
    return value


def _require_relative_path(
    value: Any,
    field: str,
    *,
    allow_root: bool = True,
    allow_glob: bool = True,
) -> str:
    try:
        return ag._relative_path(
            value,
            field,
            allow_root=allow_root,
            allow_glob=allow_glob,
        )
    except ag.ProfileError as exc:
        raise PolicyError(str(exc)) from exc


def _parse_git_sha(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _SHA40_RE.fullmatch(value):
        raise RepositoryError(f"{field} must be 40 lowercase hex characters")
    return value


def _parse_observed_at(value: str | datetime.datetime | None) -> tuple[datetime.datetime, str]:
    if isinstance(value, datetime.datetime):
        if value.tzinfo is None:
            raise RepositoryError("observed_at must be timezone-aware UTC")
        observed = value.astimezone(datetime.timezone.utc)
    elif value is None:
        observed = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    else:
        try:
            observed = ag._parse_utc_timestamp(value, "observed_at")
        except ag.ProfileError as exc:
            raise RepositoryError(str(exc)) from exc
    return observed, ag._format_utc(observed)


def _normalize_evidence_ref(value: Any, *, fallback: str) -> str:
    if value is None:
        return fallback
    if not isinstance(value, str) or not value.strip() or len(value) > 500:
        raise RepositoryError("evidence_ref must be a non-empty string up to 500 characters")
    if _CONTROL_RE.search(value):
        raise RepositoryError("evidence_ref must not contain control characters")
    if value.startswith("/") or re.match(r"^[A-Za-z]:\\", value):
        raise RepositoryError("evidence_ref must be a relative/symbolic reference, not a host absolute path")
    return value


def _resolve_input_path(value: str | Path, root: Path) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    candidate = root / path
    if candidate.exists():
        return candidate
    return path


def _display_path(path: str | Path, root: Path) -> str:
    """Return a repo-relative POSIX path when possible; never leak host paths."""
    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return resolved.name or "external-input"


def _sanitize_text(value: str, root: Path | None = None) -> str:
    text = str(value)
    if root is not None:
        text = text.replace(str(root.resolve()), "<repo>")
    return _ABSOLUTE_TEXT_RE.sub(" ", text)


# ---------------------------------------------------------------------------
# Policy loading and validation
# ---------------------------------------------------------------------------


def _validate_adoption_baseline(raw: Any, field: str) -> dict[str, Any]:
    item = _require_mapping(raw, field)
    allowed = {
        "schema",
        "profile",
        "repository_id",
        "generated_at",
        "policy_digest_sha256",
        "baseline_violations",
        "notes",
    }
    unknown = sorted(set(item) - allowed)
    if unknown:
        raise PolicyError(f"{field} has unknown key(s): {', '.join(unknown)}")
    required = {"schema", "profile", "policy_digest_sha256", "baseline_violations"}
    missing = sorted(required - set(item))
    if missing:
        raise PolicyError(f"{field} missing required key(s): {', '.join(missing)}")
    if item["schema"] != SCHEMA_BASELINE:
        raise PolicyError(f"{field}.schema must be {SCHEMA_BASELINE!r}")
    profile = item["profile"]
    if profile not in PROFILES:
        raise PolicyError(f"{field}.profile must be one of: {', '.join(PROFILES)}")
    digest = item["policy_digest_sha256"]
    if not isinstance(digest, str) or not _SHA64_RE.fullmatch(digest):
        raise PolicyError(f"{field}.policy_digest_sha256 must be 64 lowercase hex characters")
    normalized: dict[str, Any] = {
        "schema": SCHEMA_BASELINE,
        "profile": profile,
        "policy_digest_sha256": digest,
        "baseline_violations": [],
    }
    if "repository_id" in item:
        normalized["repository_id"] = _require_text(item["repository_id"], f"{field}.repository_id", max_length=200)
    if "generated_at" in item:
        try:
            generated = ag._parse_utc_timestamp(item["generated_at"], f"{field}.generated_at")
        except ag.ProfileError as exc:
            raise PolicyError(str(exc)) from exc
        normalized["generated_at"] = ag._format_utc(generated)
    violations = _require_list(item["baseline_violations"], f"{field}.baseline_violations")
    seen_keys: set[str] = set()
    normalized_violations: list[dict[str, Any]] = []
    violation_allowed = {"key", "rule", "principle", "path", "code", "severity"}
    for index, entry in enumerate(violations):
        entry_field = f"{field}.baseline_violations[{index}]"
        record = _require_mapping(entry, entry_field)
        unknown_keys = sorted(set(record) - violation_allowed)
        if unknown_keys:
            raise PolicyError(f"{entry_field} has unknown key(s): {', '.join(unknown_keys)}")
        for key in ("key", "rule", "principle", "path", "severity"):
            if key not in record:
                raise PolicyError(f"{entry_field} missing required key {key!r}")
        key = _require_text(record["key"], f"{entry_field}.key", max_length=2000)
        if key in seen_keys:
            raise PolicyError(f"{entry_field}.key duplicates another baseline entry")
        seen_keys.add(key)
        rule = _require_text(record["rule"], f"{entry_field}.rule", max_length=200)
        principle = record["principle"]
        if principle not in FINDING_PRINCIPLES:
            raise PolicyError(f"{entry_field}.principle is not a known principle")
        path = _require_relative_path(record["path"], f"{entry_field}.path")
        severity = record["severity"]
        if severity not in SEVERITIES:
            raise PolicyError(f"{entry_field}.severity must be one of: {', '.join(sorted(SEVERITIES))}")
        normalized_entry: dict[str, Any] = {
            "key": key,
            "rule": rule,
            "principle": principle,
            "path": path,
            "severity": severity,
        }
        if "code" in record:
            normalized_entry["code"] = _require_text(record["code"], f"{entry_field}.code", max_length=200)
        normalized_violations.append(normalized_entry)
    normalized["baseline_violations"] = normalized_violations
    if "notes" in item:
        notes = _require_list(item["notes"], f"{field}.notes")
        normalized["notes"] = [
            _require_text(note, f"{field}.notes[{index}]", max_length=2000)
            for index, note in enumerate(notes)
        ]
    return normalized


def validate_policy(payload: Any) -> dict[str, Any]:
    """Validate and normalize a SOLID engineering policy document."""
    policy = _require_mapping(payload, "policy")
    allowed_top = {
        "schema",
        "policy_id",
        "version",
        "status",
        "created_for",
        "base_commit",
        "decision_reference",
        "status_semantics",
        "default_profile",
        "solid_compliance_percentage",
        "solid_compliance_claimed",
        "principles",
        "qualitative_review_items",
        "profiles",
        "adoption",
        "adoption_baseline",
        "notes",
    }
    unknown = sorted(set(policy) - allowed_top)
    if unknown:
        raise PolicyError(f"policy has unknown key(s): {', '.join(unknown)}")
    required = {
        "schema",
        "policy_id",
        "version",
        "status",
        "default_profile",
        "solid_compliance_percentage",
        "solid_compliance_claimed",
        "principles",
        "qualitative_review_items",
        "profiles",
        "adoption",
    }
    missing = sorted(required - set(policy))
    if missing:
        raise PolicyError(f"policy missing required key(s): {', '.join(missing)}")
    if policy["schema"] != SCHEMA_POLICY:
        raise PolicyError(f"schema must be {SCHEMA_POLICY!r}")
    if "solid_compliance_percentage" in policy and policy["solid_compliance_percentage"] is not None:
        raise PolicyError("solid_compliance_percentage must be null; no SOLID percentage may be fabricated")
    if policy.get("solid_compliance_claimed") is not False:
        raise PolicyError("solid_compliance_claimed must be false; SOLID compliance cannot be claimed")
    version = policy["version"]
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise PolicyError("version must be an integer >= 1")
    policy_id = _require_text(policy["policy_id"], "policy_id", max_length=200)
    status = _require_text(policy["status"], "status", max_length=200)
    default_profile = policy["default_profile"]
    if default_profile not in PROFILES:
        raise PolicyError(f"default_profile must be one of: {', '.join(PROFILES)}")
    if "base_commit" in policy and not _SHA40_RE.fullmatch(str(policy["base_commit"])):
        raise PolicyError("base_commit must be 40 lowercase hex characters")

    def optional_text(key: str, max_length: int = 2000) -> str | None:
        if key in policy:
            return _require_text(policy[key], key, max_length=max_length)
        return None

    normalized: dict[str, Any] = {
        "schema": SCHEMA_POLICY,
        "policy_id": policy_id,
        "version": version,
        "status": status,
        "default_profile": default_profile,
        "solid_compliance_percentage": None,
        "solid_compliance_claimed": False,
    }
    for key in ("created_for", "decision_reference", "status_semantics"):
        value = optional_text(key, max_length=2000 if key == "status_semantics" else 500)
        if value is not None:
            normalized[key] = value
    if "base_commit" in policy:
        normalized["base_commit"] = policy["base_commit"]

    principles = _require_list(policy["principles"], "principles", non_empty=True)
    normalized_principles: list[dict[str, str]] = []
    seen_principles: set[str] = set()
    for index, entry in enumerate(principles):
        field = f"principles[{index}]"
        record = _require_mapping(entry, field)
        allowed = {"id", "name", "summary", "deterministic_scope", "qualitative_scope"}
        unknown_p = sorted(set(record) - allowed)
        if unknown_p:
            raise PolicyError(f"{field} has unknown key(s): {', '.join(unknown_p)}")
        for key in ("id", "name", "summary", "deterministic_scope", "qualitative_scope"):
            if key not in record:
                raise PolicyError(f"{field} missing required key {key!r}")
        principle_id = _require_text(record["id"], f"{field}.id", max_length=50)
        if principle_id not in REQUIRED_PRINCIPLES:
            raise PolicyError(f"{field}.id must be one of: {', '.join(REQUIRED_PRINCIPLES)}")
        if principle_id in seen_principles:
            raise PolicyError(f"duplicate principle id {principle_id!r}")
        seen_principles.add(principle_id)
        normalized_principles.append(
            {
                "id": principle_id,
                "name": _require_text(record["name"], f"{field}.name", max_length=200),
                "summary": _require_text(record["summary"], f"{field}.summary", max_length=1000),
                "deterministic_scope": _require_text(
                    record["deterministic_scope"], f"{field}.deterministic_scope", max_length=1000
                ),
                "qualitative_scope": _require_text(
                    record["qualitative_scope"], f"{field}.qualitative_scope", max_length=1000
                ),
            }
        )
    missing_principles = [item for item in REQUIRED_PRINCIPLES if item not in seen_principles]
    if missing_principles:
        raise PolicyError(
            "principles must cover every required principle; missing: " + ", ".join(missing_principles)
        )
    normalized["principles"] = sorted(
        normalized_principles, key=lambda item: REQUIRED_PRINCIPLES.index(item["id"])
    )

    qualitative_raw = _require_list(
        policy["qualitative_review_items"], "qualitative_review_items", non_empty=True
    )
    qualitative_items: list[dict[str, str]] = []
    qualitative_by_id: dict[str, dict[str, str]] = {}
    for index, entry in enumerate(qualitative_raw):
        field = f"qualitative_review_items[{index}]"
        record = _require_mapping(entry, field)
        allowed = {"review_id", "principle", "question", "evidence_expected"}
        unknown_q = sorted(set(record) - allowed)
        if unknown_q:
            raise PolicyError(f"{field} has unknown key(s): {', '.join(unknown_q)}")
        for key in ("review_id", "principle", "question", "evidence_expected"):
            if key not in record:
                raise PolicyError(f"{field} missing required key {key!r}")
        review_id = _require_text(record["review_id"], f"{field}.review_id", max_length=200)
        if review_id in qualitative_by_id:
            raise PolicyError(f"duplicate qualitative review_id {review_id!r}")
        principle = record["principle"]
        if principle not in REQUIRED_PRINCIPLES:
            raise PolicyError(f"{field}.principle must be a required principle")
        item = {
            "review_id": review_id,
            "principle": principle,
            "question": _require_text(record["question"], f"{field}.question", max_length=1000),
            "evidence_expected": _require_text(
                record["evidence_expected"], f"{field}.evidence_expected", max_length=1000
            ),
        }
        qualitative_items.append(item)
        qualitative_by_id[review_id] = item
    if set(REQUIRED_PRINCIPLES) - {item["principle"] for item in qualitative_items}:
        raise PolicyError("qualitative_review_items must cover SRP/OCP/LSP/ISP/DIP/DRY/KISS/YAGNI/SoC/HIGH_COHESION/LOW_COUPLING")
    normalized["qualitative_review_items"] = qualitative_items

    profiles_raw = _require_mapping(policy["profiles"], "profiles")
    if set(profiles_raw) != set(PROFILES):
        missing_profiles = [name for name in PROFILES if name not in profiles_raw]
        extra_profiles = sorted(set(profiles_raw) - set(PROFILES))
        details = []
        if missing_profiles:
            details.append("missing: " + ", ".join(missing_profiles))
        if extra_profiles:
            details.append("unknown: " + ", ".join(extra_profiles))
        raise PolicyError("profiles must declare exactly the supported profiles (" + "; ".join(details) + ")")
    normalized_profiles: dict[str, dict[str, Any]] = {}
    for profile_name in PROFILES:
        field = f"profiles.{profile_name}"
        record = _require_mapping(profiles_raw[profile_name], field)
        allowed = {
            "description",
            "architecture_profile",
            "thresholds",
            "adapter_contract",
            "exceptions",
            "deterministic_rules",
            "qualitative_review_item_ids",
        }
        unknown_prof = sorted(set(record) - allowed)
        if unknown_prof:
            raise PolicyError(f"{field} has unknown key(s): {', '.join(unknown_prof)}")
        required_prof = {
            "description",
            "architecture_profile",
            "thresholds",
            "adapter_contract",
            "exceptions",
            "deterministic_rules",
            "qualitative_review_item_ids",
        }
        missing_prof = sorted(required_prof - set(record))
        if missing_prof:
            raise PolicyError(f"{field} missing required key(s): {', '.join(missing_prof)}")
        description = _require_text(record["description"], f"{field}.description", max_length=1000)

        arch_raw = _require_mapping(record["architecture_profile"], f"{field}.architecture_profile")
        if arch_raw.get("exceptions") not in ([], None):
            raise PolicyError(
                f"{field}.architecture_profile.exceptions must be empty; declare exceptions on the SOLID profile"
            )
        exceptions_raw = _require_list(record["exceptions"], f"{field}.exceptions")
        for exc_index, exc in enumerate(exceptions_raw):
            if not isinstance(exc, Mapping):
                raise PolicyError(f"{field}.exceptions[{exc_index}] must be an object")
            if "id" not in exc:
                raise PolicyError(f"{field}.exceptions[{exc_index}].id is required")
        try:
            combined = dict(arch_raw)
            combined["exceptions"] = exceptions_raw
            validated_arch = ag.validate_profile(combined)
        except ag.ProfileError as exc:
            raise PolicyError(f"{field}.architecture_profile/exceptions invalid: {exc}") from exc
        normalized_exceptions = validated_arch["exceptions"]
        normalized_arch = dict(validated_arch)
        normalized_arch["exceptions"] = []

        thresholds = _require_mapping(record["thresholds"], f"{field}.thresholds")
        unknown_t = sorted(set(thresholds) - {"isp_max_port_methods"})
        if unknown_t:
            raise PolicyError(f"{field}.thresholds has unknown key(s): {', '.join(unknown_t)}")
        if "isp_max_port_methods" not in thresholds:
            raise PolicyError(f"{field}.thresholds.isp_max_port_methods is required")
        max_methods = thresholds["isp_max_port_methods"]
        if isinstance(max_methods, bool) or not isinstance(max_methods, int) or not 1 <= max_methods <= 50:
            raise PolicyError(f"{field}.thresholds.isp_max_port_methods must be an integer between 1 and 50")
        normalized_thresholds = {"isp_max_port_methods": max_methods}

        contract = _require_mapping(record["adapter_contract"], f"{field}.adapter_contract")
        allowed_contract = {
            "enabled",
            "rationale",
            "language",
            "port_layer",
            "adapter_layer",
            "composition_layer",
            "require_registration",
            "require_port_methods",
        }
        unknown_c = sorted(set(contract) - allowed_contract)
        if unknown_c:
            raise PolicyError(f"{field}.adapter_contract has unknown key(s): {', '.join(unknown_c)}")
        if "enabled" not in contract or "rationale" not in contract:
            raise PolicyError(f"{field}.adapter_contract requires enabled and rationale")
        enabled = _require_bool(contract["enabled"], f"{field}.adapter_contract.enabled")
        rationale = _require_text(contract["rationale"], f"{field}.adapter_contract.rationale", max_length=1000)
        normalized_contract: dict[str, Any] = {"enabled": enabled, "rationale": rationale}
        if enabled:
            for key in (
                "language",
                "port_layer",
                "adapter_layer",
                "composition_layer",
            ):
                if key not in contract:
                    raise PolicyError(f"{field}.adapter_contract.{key} is required when enabled")
            for key in ("require_registration", "require_port_methods"):
                if key not in contract:
                    raise PolicyError(f"{field}.adapter_contract.{key} is required when enabled")
            language = contract["language"]
            if language not in {"python", "typescript", "javascript"}:
                raise PolicyError(f"{field}.adapter_contract.language must be python/typescript/javascript")
            layers = normalized_arch["layers"]
            for key in ("port_layer", "adapter_layer", "composition_layer"):
                layer_name = _require_text(contract[key], f"{field}.adapter_contract.{key}", max_length=100)
                if layer_name not in layers:
                    raise PolicyError(
                        f"{field}.adapter_contract.{key} must name a configured layer in architecture_profile.layers"
                    )
            normalized_contract.update(
                {
                    "language": language,
                    "port_layer": contract["port_layer"],
                    "adapter_layer": contract["adapter_layer"],
                    "composition_layer": contract["composition_layer"],
                    "require_registration": _require_bool(
                        contract["require_registration"], f"{field}.adapter_contract.require_registration"
                    ),
                    "require_port_methods": _require_bool(
                        contract["require_port_methods"], f"{field}.adapter_contract.require_port_methods"
                    ),
                }
            )

        rules_raw = _require_list(record["deterministic_rules"], f"{field}.deterministic_rules", non_empty=True)
        rules: list[dict[str, Any]] = []
        seen_rule_ids: set[str] = set()
        rule_allowed = {"rule_id", "principle", "check", "description", "blocking"}
        for index, entry in enumerate(rules_raw):
            rule_field = f"{field}.deterministic_rules[{index}]"
            rule_record = _require_mapping(entry, rule_field)
            unknown_r = sorted(set(rule_record) - rule_allowed)
            if unknown_r:
                raise PolicyError(f"{rule_field} has unknown key(s): {', '.join(unknown_r)}")
            for key in ("rule_id", "principle", "check", "description", "blocking"):
                if key not in rule_record:
                    raise PolicyError(f"{rule_field} missing required key {key!r}")
            rule_id = _require_text(rule_record["rule_id"], f"{rule_field}.rule_id", max_length=200)
            if rule_id in seen_rule_ids:
                raise PolicyError(f"{field} has duplicate deterministic rule_id {rule_id!r}")
            seen_rule_ids.add(rule_id)
            principle = rule_record["principle"]
            if principle not in FINDING_PRINCIPLES:
                raise PolicyError(f"{rule_field}.principle is not a known principle")
            check = rule_record["check"]
            if check not in CHECKS:
                raise PolicyError(f"{rule_field}.check must be one of: {', '.join(sorted(CHECKS))}")
            rules.append(
                {
                    "rule_id": rule_id,
                    "principle": principle,
                    "check": check,
                    "description": _require_text(rule_record["description"], f"{rule_field}.description", max_length=1000),
                    "blocking": _require_bool(rule_record["blocking"], f"{rule_field}.blocking"),
                }
            )
        review_ids_raw = _require_list(
            record["qualitative_review_item_ids"], f"{field}.qualitative_review_item_ids", non_empty=True
        )
        review_ids: list[str] = []
        for index, raw_id in enumerate(review_ids_raw):
            review_id = _require_text(raw_id, f"{field}.qualitative_review_item_ids[{index}]", max_length=200)
            if review_id in review_ids:
                raise PolicyError(f"{field}.qualitative_review_item_ids contains duplicate {review_id!r}")
            if review_id not in qualitative_by_id:
                raise PolicyError(f"{field}.qualitative_review_item_ids references unknown id {review_id!r}")
            review_ids.append(review_id)
        covered_principles = {qualitative_by_id[review_id]["principle"] for review_id in review_ids}
        if set(REQUIRED_PRINCIPLES) - covered_principles:
            raise PolicyError(f"{field}.qualitative_review_item_ids must cover all required principles")

        normalized_profiles[profile_name] = {
            "description": description,
            "architecture_profile": normalized_arch,
            "thresholds": normalized_thresholds,
            "adapter_contract": normalized_contract,
            "exceptions": normalized_exceptions,
            "deterministic_rules": rules,
            "qualitative_review_item_ids": review_ids,
        }
    normalized["profiles"] = normalized_profiles

    adoption_raw = _require_mapping(policy["adoption"], "adoption")
    allowed_adoption = {"mode", "existing_debt_policy", "new_violations_policy", "module_architecture"}
    unknown_a = sorted(set(adoption_raw) - allowed_adoption)
    if unknown_a:
        raise PolicyError(f"adoption has unknown key(s): {', '.join(unknown_a)}")
    for key in ("mode", "existing_debt_policy", "new_violations_policy", "module_architecture"):
        if key not in adoption_raw:
            raise PolicyError(f"adoption missing required key {key!r}")
    if adoption_raw["mode"] != "ratchet":
        raise PolicyError("adoption.mode must be 'ratchet'")
    module_cfg_raw = _require_mapping(
        adoption_raw["module_architecture"], "adoption.module_architecture"
    )
    allowed_module = {"policy_path", "baseline_path", "usage"}
    unknown_m = sorted(set(module_cfg_raw) - allowed_module)
    if unknown_m:
        raise PolicyError(f"adoption.module_architecture has unknown key(s): {', '.join(unknown_m)}")
    for key in ("policy_path", "baseline_path"):
        if key not in module_cfg_raw:
            raise PolicyError(f"adoption.module_architecture.{key} is required")
    module_cfg: dict[str, Any] = {
        "policy_path": _require_relative_path(
            module_cfg_raw["policy_path"], "adoption.module_architecture.policy_path", allow_root=False, allow_glob=False
        ),
        "baseline_path": _require_relative_path(
            module_cfg_raw["baseline_path"], "adoption.module_architecture.baseline_path", allow_root=False, allow_glob=False
        ),
    }
    if "usage" in module_cfg_raw:
        module_cfg["usage"] = _require_text(
            module_cfg_raw["usage"], "adoption.module_architecture.usage", max_length=2000
        )
    normalized["adoption"] = {
        "mode": "ratchet",
        "existing_debt_policy": _require_text(
            adoption_raw["existing_debt_policy"], "adoption.existing_debt_policy", max_length=2000
        ),
        "new_violations_policy": _require_text(
            adoption_raw["new_violations_policy"], "adoption.new_violations_policy", max_length=2000
        ),
        "module_architecture": module_cfg,
    }

    if "adoption_baseline" in policy and policy["adoption_baseline"] is not None:
        normalized["adoption_baseline"] = _validate_adoption_baseline(
            policy["adoption_baseline"], "adoption_baseline"
        )
    if "notes" in policy:
        notes = _require_list(policy["notes"], "notes")
        normalized["notes"] = [
            _require_text(note, f"notes[{index}]", max_length=2000)
            for index, note in enumerate(notes)
        ]
    return normalized


def load_policy(path: str | Path) -> dict[str, Any]:
    policy_path = Path(path)
    try:
        text = policy_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise PolicyError(f"cannot read SOLID policy: {exc.__class__.__name__}") from exc
    try:
        payload = json.loads(text)
    except ValueError as exc:
        raise PolicyError(f"invalid SOLID policy JSON: {exc}") from exc
    return validate_policy(payload)


def policy_enforcement_view(policy: Mapping[str, Any]) -> dict[str, Any]:
    normalized = validate_policy(policy)
    profiles: dict[str, Any] = {}
    for name in PROFILES:
        profile = normalized["profiles"][name]
        profiles[name] = {
            "architecture_profile": profile["architecture_profile"],
            "thresholds": profile["thresholds"],
            "adapter_contract": profile["adapter_contract"],
            "exceptions": profile["exceptions"],
            "deterministic_rules": sorted(
                profile["deterministic_rules"], key=lambda item: item["rule_id"]
            ),
        }
    return {
        "schema": normalized["schema"],
        "default_profile": normalized["default_profile"],
        "profiles": profiles,
    }


def policy_digest(policy: Mapping[str, Any]) -> str:
    return _sha256_text(canonical_json(policy_enforcement_view(policy)))


# ---------------------------------------------------------------------------
# Finding helpers
# ---------------------------------------------------------------------------


def finding_key(finding: Mapping[str, Any]) -> str:
    parts = [
        str(finding.get("rule", "")),
        str(finding.get("code", "")),
        str(finding.get("path", "")),
    ]
    for field in ("target", "specifier"):
        if finding.get(field):
            parts.append(str(finding[field]))
    if finding.get("cycle"):
        parts.append(",".join(str(item) for item in finding["cycle"]))
    return "|".join(parts)


def _make_finding(
    *,
    rule: str,
    code: str,
    principle: str,
    path: str,
    message: str,
    severity: str,
    evidence_ref: str,
    source_check: str,
    line: int | None = None,
    target: str | None = None,
    specifier: str | None = None,
    source: str | None = None,
    cycle: Sequence[str] | None = None,
    baseline_status: str = "new",
    key: str | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "rule": rule,
        "code": code,
        "principle": principle,
        "path": path,
        "message": _short(message),
        "severity": severity,
        "evidence_refs": [evidence_ref],
        "source_check": source_check,
        "baseline_status": baseline_status,
    }
    if line is not None:
        item["line"] = int(line)
    if target is not None and str(target):
        item["target"] = _short(str(target), 300)
    if specifier is not None and str(specifier):
        item["specifier"] = _short(str(specifier), 300)
    if source is not None and str(source):
        item["source"] = _short(str(source), 100)
    if cycle is not None:
        item["cycle"] = [str(member) for member in cycle]
    item["key"] = key if key is not None else finding_key(item)
    return item


def _finding_sort_key(item: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        str(item.get("path", "")),
        int(item.get("line", 0)),
        str(item.get("rule", "")),
        str(item.get("code", "")),
        str(item.get("target", "")),
        str(item.get("specifier", "")),
        str(item.get("message", "")),
        str(item.get("key", "")),
    )


def _map_architecture_finding(item: Mapping[str, Any], evidence_ref: str) -> dict[str, Any]:
    code = str(item.get("code", "ARCHITECTURE_FINDING"))
    rule, principle = ARCH_RULE_MAP.get(code, ("SOLID_PROVENANCE_UNKNOWN", "PROVENANCE"))
    severity = str(item.get("severity", "error"))
    if severity not in {"error", "unresolved", "warning"}:
        severity = "error"
    return _make_finding(
        rule=rule,
        code=code,
        principle=principle,
        path=str(item.get("path", ".")),
        message=str(item.get("message", code)),
        severity=severity,
        evidence_ref=evidence_ref,
        source_check="architecture_governance",
        line=item.get("line") if isinstance(item.get("line"), int) else None,
        target=item.get("target") if isinstance(item.get("target"), str) else None,
        specifier=item.get("specifier") if isinstance(item.get("specifier"), str) else None,
        source=item.get("source") if isinstance(item.get("source"), str) else None,
        cycle=item.get("cycle") if isinstance(item.get("cycle"), list) else None,
    )


# ---------------------------------------------------------------------------
# Focused static Python checks (ISP, adapter method coverage, registration)
# ---------------------------------------------------------------------------


def _package_parts(rel: str) -> list[str]:
    parts = rel[:-3].split("/") if rel.endswith(".py") else rel.split("/")
    if parts and parts[-1] == "__init__":
        return parts[:-1]
    return parts[:-1] if len(parts) > 1 else []


def _module_name_candidates(rel: str, import_roots: Sequence[str]) -> set[str]:
    if not rel.endswith(".py"):
        return set()
    base = rel[:-3].replace("/", ".")
    if base.endswith(".__init__"):
        base = base[: -len(".__init__")]
    candidates = {base}
    if base.startswith("src."):
        candidates.add(base[len("src.") :])
    for root in import_roots:
        root_clean = root.strip("/")
        if root_clean in {"", "."}:
            continue
        prefix = root_clean.replace("/", ".")
        if base.startswith(prefix + "."):
            candidates.add(base[len(prefix) + 1 :])
    return {item for item in candidates if item}


def _resolve_from_module(rel: str, level: int, module: str) -> str:
    if level <= 0:
        return module
    package = _package_parts(rel)
    if level > 1:
        package = package[: max(0, len(package) - (level - 1))]
    parts = list(package)
    if module:
        parts.extend(module.split("."))
    return ".".join(parts)


def _base_name(expr: ast.AST) -> str:
    if isinstance(expr, ast.Subscript):
        return _base_name(expr.value)
    if isinstance(expr, ast.Name):
        return expr.id
    if isinstance(expr, ast.Attribute):
        prefix = _base_name(expr.value)
        return f"{prefix}.{expr.attr}" if prefix else expr.attr
    return ""


def _file_import_maps(rel: str, tree: ast.AST) -> dict[str, Any]:
    from_imports: dict[str, tuple[str, str]] = {}
    module_imports: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    module_imports[alias.asname] = alias.name
                else:
                    module_imports[alias.name.split(".")[0]] = alias.name
        elif isinstance(node, ast.ImportFrom):
            module = _resolve_from_module(rel, node.level or 0, node.module or "")
            for alias in node.names:
                if alias.name == "*":
                    continue
                local = alias.asname or alias.name
                from_imports[local] = (module, alias.name)
    return {"from_imports": from_imports, "module_imports": module_imports}


def _is_interface_base(base: ast.AST, from_imports: Mapping[str, tuple[str, str]]) -> bool:
    raw = _base_name(base)
    if not raw:
        return False
    tail = raw.rsplit(".", 1)[-1]
    if tail in {"Protocol", "ABC", "ABCMeta"}:
        if raw in {"Protocol", "ABC", "ABCMeta"}:
            return True
        if "." in raw and raw.rsplit(".", 1)[0] in {"typing", "typing_extensions", "abc"}:
            return True
        if raw in from_imports:
            module, name = from_imports[raw]
            return module in {"typing", "typing_extensions", "abc"} and name in {"Protocol", "ABC", "ABCMeta"}
    if raw in from_imports:
        module, name = from_imports[raw]
        if module in {"typing", "typing_extensions", "abc"} and name in {"Protocol", "ABC", "ABCMeta"}:
            return True
    return False


def _lookup_class(
    base: ast.AST,
    from_imports: Mapping[str, tuple[str, str]],
    module_imports: Mapping[str, str],
    class_by_module: Mapping[str, Mapping[str, dict[str, Any]]],
) -> dict[str, Any] | None:
    if isinstance(base, ast.Name):
        name = base.id
        if name in from_imports:
            module, original = from_imports[name]
            table = class_by_module.get(module)
            if table and original in table:
                return table[original]
        return None
    if isinstance(base, ast.Attribute):
        dotted = _base_name(base)
        if not dotted or "." not in dotted:
            return None
        candidates: list[tuple[str, str]] = []
        module, class_name = dotted.rsplit(".", 1)
        candidates.append((module, class_name))
        first, rest = dotted.split(".", 1)
        if first in from_imports:
            module_part, name_part = from_imports[first]
            full = ".".join(part for part in (module_part, name_part, rest) if part)
            if "." in full:
                m, c = full.rsplit(".", 1)
                candidates.append((m, c))
        if first in module_imports:
            full = ".".join(part for part in (module_imports[first], rest) if part)
            if "." in full:
                m, c = full.rsplit(".", 1)
                candidates.append((m, c))
        for m, c in candidates:
            table = class_by_module.get(m)
            if table and c in table:
                return table[c]
    return None


def _class_methods(node: ast.ClassDef, *, public_only: bool = False) -> list[str]:
    names: list[str] = []
    for statement in node.body:
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if public_only and statement.name.startswith("_"):
                continue
            names.append(statement.name)
    return sorted(set(names))


def _run_static_solid_checks(
    repo_path: Path,
    arch_profile: Mapping[str, Any],
    profile: Mapping[str, Any],
    evidence_ref: str,
) -> dict[str, Any]:
    contract_cfg = profile["adapter_contract"]
    summary: dict[str, Any] = {
        "enabled": bool(contract_cfg["enabled"]),
        "applicability": "disabled",
        "port_interface_count": 0,
        "port_method_counts": {},
        "adapter_class_count": 0,
        "registered_adapter_count": 0,
        "unregistered_adapter_count": 0,
        "unclassified_adapter_classes": [],
        "isp_findings": [],
        "adapter_findings": [],
        "notes": [],
    }
    if not contract_cfg["enabled"]:
        summary["notes"].append(str(contract_cfg["rationale"]))
        return summary
    language = contract_cfg["language"]
    if language != "python":
        summary["applicability"] = "unsupported_static_language"
        summary["notes"].append(
            f"static SOLID adapter/ISP analysis supports Python only; profile requests {language}"
        )
        return summary

    files, _missing_roots = ag._iter_source_files(repo_path, arch_profile)
    python_files = [rel for rel in files if rel.endswith(".py")]
    trees: dict[str, ast.AST] = {}
    for rel in python_files:
        try:
            source = (repo_path / rel).read_text(encoding="utf-8")
            trees[rel] = ast.parse(source, filename=rel)
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
    layers_by_file = {
        rel: ag._layers_for_path(rel, arch_profile) for rel in sorted(trees)
    }
    imports_by_file = {
        rel: _file_import_maps(rel, trees[rel]) for rel in sorted(trees)
    }
    port_layer = str(contract_cfg["port_layer"])
    adapter_layer = str(contract_cfg["adapter_layer"])
    composition_layer = str(contract_cfg["composition_layer"])
    port_files = sorted(rel for rel in trees if port_layer in layers_by_file[rel])
    adapter_files = sorted(rel for rel in trees if adapter_layer in layers_by_file[rel])
    composition_files = sorted(rel for rel in trees if composition_layer in layers_by_file[rel])
    import_roots = list(arch_profile["validation_method"]["import_roots"])

    port_records: list[dict[str, Any]] = []
    port_by_module: dict[str, dict[str, dict[str, Any]]] = {}
    for rel in port_files:
        tree = trees[rel]
        imports = imports_by_file[rel]
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            methods = _class_methods(node, public_only=True)
            interface_like = any(
                _is_interface_base(base, imports["from_imports"]) for base in node.bases
            )
            record = {
                "path": rel,
                "class_name": node.name,
                "line": node.lineno,
                "methods": methods,
                "is_interface": interface_like,
            }
            port_records.append(record)
            for module in _module_name_candidates(rel, import_roots):
                port_by_module.setdefault(module, {})[node.name] = record
    interface_records = [record for record in port_records if record["is_interface"]]
    summary["port_interface_count"] = len(interface_records)
    max_methods = int(profile["thresholds"]["isp_max_port_methods"])
    isp_findings: list[dict[str, Any]] = []
    port_method_counts: dict[str, int] = {}
    for record in sorted(interface_records, key=lambda item: (item["path"], item["line"], item["class_name"])):
        count = len(record["methods"])
        port_method_counts[f"{record['path']}:{record['class_name']}"] = count
        if count > max_methods:
            isp_findings.append(
                _make_finding(
                    rule="SOLID_ISP_FAT_INTERFACE",
                    code="ISP_FAT_INTERFACE",
                    principle="ISP",
                    path=record["path"],
                    message=(
                        f"port interface class {record['class_name']} declares {count} public methods, "
                        f"exceeding thresholds.isp_max_port_methods={max_methods}; split the interface "
                        "or record a scoped approved exception (surface-size indicator, not semantic proof)"
                    ),
                    severity="error",
                    evidence_ref=evidence_ref,
                    source_check="solid_static",
                    line=int(record["line"]),
                    target=str(record["class_name"]),
                )
            )
    summary["port_method_counts"] = dict(sorted(port_method_counts.items()))
    summary["isp_findings"] = isp_findings
    if not interface_records:
        summary["applicability"] = "no_python_port_interfaces"
        summary["notes"].append(
            f"no Python Protocol/ABC port interface classes found in layer {port_layer!r}"
        )
        return summary

    adapter_records: list[dict[str, Any]] = []
    adapter_by_module: dict[str, dict[str, dict[str, Any]]] = {}
    for rel in adapter_files:
        tree = trees[rel]
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            record = {
                "path": rel,
                "class_name": node.name,
                "line": node.lineno,
                "methods": _class_methods(node),
                "raw_bases": list(node.bases),
                "port_bases": [],
                "adapter_bases": [],
            }
            adapter_records.append(record)
            for module in _module_name_candidates(rel, import_roots):
                adapter_by_module.setdefault(module, {})[node.name] = record
    for record in adapter_records:
        imports = imports_by_file[record["path"]]
        for base in record["raw_bases"]:
            port_record = _lookup_class(
                base, imports["from_imports"], imports["module_imports"], port_by_module
            )
            if port_record is not None:
                record["port_bases"].append(port_record)
                continue
            adapter_base = _lookup_class(
                base, imports["from_imports"], imports["module_imports"], adapter_by_module
            )
            if adapter_base is not None and adapter_base is not record:
                record["adapter_bases"].append(adapter_base)

    def adapter_method_set(record: dict[str, Any], seen: set[int]) -> set[str]:
        names = set(record["methods"])
        for base in record["adapter_bases"]:
            marker = id(base)
            if marker in seen:
                continue
            seen.add(marker)
            names |= adapter_method_set(base, seen)
        return names

    port_implementers = [record for record in adapter_records if record["port_bases"]]
    summary["adapter_class_count"] = len(port_implementers)
    summary["unclassified_adapter_classes"] = sorted(
        f"{record['path']}:{record['class_name']}"
        for record in adapter_records
        if not record["port_bases"]
    )
    composition_identifiers: set[str] = set()
    for rel in composition_files:
        tree = trees[rel]
        imports = imports_by_file[rel]
        composition_identifiers.update(imports["from_imports"].keys())
        composition_identifiers.update(imports["module_imports"].keys())
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                composition_identifiers.add(node.id)
            elif isinstance(node, ast.Attribute):
                composition_identifiers.add(node.attr)
                base_name = _base_name(node.value)
                if base_name:
                    composition_identifiers.add(base_name)

    adapter_findings: list[dict[str, Any]] = []
    implemented_ports = {
        (port_record["path"], port_record["class_name"])
        for record in port_implementers
        for port_record in record["port_bases"]
    }
    registered_count = 0
    unregistered_count = 0
    for record in sorted(port_implementers, key=lambda item: (item["path"], item["line"], item["class_name"])):
        port_names = sorted({port["class_name"] for port in record["port_bases"]})
        if contract_cfg["require_port_methods"]:
            adapter_methods = adapter_method_set(record, set())
            for port_record in sorted(
                record["port_bases"], key=lambda item: (item["path"], item["line"], item["class_name"])
            ):
                missing = sorted(set(port_record["methods"]) - adapter_methods)
                if missing:
                    adapter_findings.append(
                        _make_finding(
                            rule="SOLID_LSP_ADAPTER_PORT_METHODS",
                            code="ADAPTER_PORT_METHOD_MISSING",
                            principle="LSP",
                            path=record["path"],
                            message=(
                                f"adapter class {record['class_name']} is missing port method(s) "
                                f"{', '.join(missing)} declared by {port_record['class_name']}; "
                                "static method-name coverage only (signatures/behavior require contract suite)"
                            ),
                            severity="error",
                            evidence_ref=evidence_ref,
                            source_check="solid_static",
                            line=int(record["line"]),
                            target=f"{record['class_name']}->{port_record['class_name']}",
                        )
                    )
        if contract_cfg["require_registration"]:
            if record["class_name"] in composition_identifiers:
                registered_count += 1
            else:
                unregistered_count += 1
                adapter_findings.append(
                    _make_finding(
                        rule="SOLID_DIP_ADAPTER_REGISTRATION",
                        code="ADAPTER_NOT_REGISTERED",
                        principle="DIP",
                        path=record["path"],
                        message=(
                            f"adapter class {record['class_name']} implementing port(s) "
                            f"{', '.join(port_names)} is not referenced in composition layer files "
                            f"({len(composition_files)} file(s)); wire it in composition or remove it"
                        ),
                        severity="error",
                        evidence_ref=evidence_ref,
                        source_check="solid_static",
                        line=int(record["line"]),
                        target=str(record["class_name"]),
                    )
                )
        else:
            registered_count += 1
    summary["registered_adapter_count"] = registered_count
    summary["unregistered_adapter_count"] = unregistered_count
    for port_record in sorted(
        interface_records, key=lambda item: (item["path"], item["line"], item["class_name"])
    ):
        if (port_record["path"], port_record["class_name"]) in implemented_ports:
            continue
        adapter_findings.append(
            _make_finding(
                rule="SOLID_DIP_PORT_WITHOUT_ADAPTER",
                code="PORT_WITHOUT_ADAPTER",
                principle="DIP",
                path=port_record["path"],
                message=(
                    f"port interface class {port_record['class_name']} has no discovered adapter "
                    f"implementation in layer {adapter_layer!r}; coverage is unknown, not PASS"
                ),
                severity="unresolved",
                evidence_ref=evidence_ref,
                source_check="solid_static",
                line=int(port_record["line"]),
                target=str(port_record["class_name"]),
            )
        )
    summary["adapter_findings"] = adapter_findings
    summary["applicability"] = "checked"
    if not port_implementers:
        summary["notes"].append("no adapter class inheriting a declared port interface was discovered")
    return summary


# ---------------------------------------------------------------------------
# Bounded-context module architecture reuse
# ---------------------------------------------------------------------------


def _run_module_architecture_check(
    repo_path: Path,
    module_policy: Mapping[str, Any] | str | Path,
    module_baseline: Mapping[str, Any] | str | Path | None,
    observed_text: str,
    evidence_ref: str,
    module_policy_display: str,
    module_baseline_display: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    try:
        receipt = ma.check_repository(
            repo_path,
            module_policy,
            module_baseline,
            policy_path=module_policy_display,
            baseline_path=module_baseline_display,
            observed_at=observed_text,
        )
    except (ma.ModuleArchitectureError, OSError, ValueError) as exc:
        raise RepositoryError(f"module architecture validation failed: {exc}") from exc
    comparison = receipt.get("baseline_comparison") or {}
    summary_block = receipt.get("summary", {})
    policy_block = receipt.get("policy", {})
    baseline_present = bool(comparison.get("baseline_present"))
    new_keys = set(comparison.get("new_violation_keys", []))
    findings: list[dict[str, Any]] = []
    for violation in receipt.get("violations", []):
        ma_key = str(violation.get("key", ""))
        rule_ids = [str(item) for item in violation.get("rule_ids", [])]
        locations = violation.get("locations", [])
        path = str(violation.get("path") or ".")
        line: int | None = None
        if isinstance(locations, list) and locations and isinstance(locations[0], Mapping):
            path = str(locations[0].get("path", path))
            if isinstance(locations[0].get("line"), int):
                line = int(locations[0]["line"])
        code = rule_ids[0] if rule_ids else "MODULE_VIOLATION"
        if "MODULE_CYCLE" in rule_ids or "CONTEXT_CYCLE" in rule_ids:
            rule, principle = "SOLID_LOW_COUPLING_CYCLE", "LOW_COUPLING"
        elif any(rule_id in MODULE_UNRESOLVED_RULES for rule_id in rule_ids):
            rule, principle = "SOLID_SOC_UNMAPPED", "SoC"
        elif "LAYER_VIOLATION" in rule_ids and "FORBIDDEN_CROSS_CONTEXT" not in rule_ids and not any(
            rule_id.startswith("NO_") or rule_id.startswith("FORBIDDEN_") for rule_id in rule_ids
        ):
            rule, principle = "SOLID_DIP_LAYER_DEPENDENCY", "DIP"
        elif "UNRESOLVED_INTERNAL_IMPORT" in rule_ids:
            rule, principle = "SOLID_DIP_UNRESOLVED_IMPORT", "DIP"
        else:
            rule, principle = "SOLID_SOC_MODULE_BOUNDARY", "SoC"
        severity = "unresolved" if code in MODULE_UNRESOLVED_RULES else "error"
        if baseline_present and ma_key not in new_keys:
            baseline_status = "baselined"
        else:
            baseline_status = "new"
        target = violation.get("target")
        if not target:
            if violation.get("modules"):
                target = ",".join(str(item) for item in violation["modules"])
            elif violation.get("contexts"):
                target = ",".join(str(item) for item in violation["contexts"])
            else:
                target = violation.get("module")
        findings.append(
            _make_finding(
                rule=rule,
                code=code,
                principle=principle,
                path=path,
                message=str(violation.get("detail", ma_key or "module architecture violation")),
                severity=severity,
                evidence_ref=evidence_ref,
                source_check="module_architecture",
                line=line,
                target=target if isinstance(target, str) else None,
                specifier=violation.get("specifier") if isinstance(violation.get("specifier"), str) else None,
                source=violation.get("source_context") if isinstance(violation.get("source_context"), str) else None,
                baseline_status=baseline_status,
                key=f"module|{ma_key}",
            )
        )
    reason = str(comparison.get("reason", "unknown"))
    if reason in {"baseline_missing", "policy_digest_mismatch"}:
        code = "MODULE_BASELINE_MISSING" if reason == "baseline_missing" else "MODULE_POLICY_DIGEST_MISMATCH"
        findings.append(
            _make_finding(
                rule="SOLID_PROVENANCE_BASELINE",
                code=code,
                principle="PROVENANCE",
                path=_sanitize_text(_baseline_safe_path(module_baseline_display)),
                message=(
                    "module architecture baseline is missing; check fails closed"
                    if reason == "baseline_missing"
                    else "module architecture policy digest does not match baseline; refresh baseline only under review"
                ),
                severity="error",
                evidence_ref=evidence_ref,
                source_check="module_architecture",
                baseline_status="new",
            )
        )
    elif receipt.get("status") == "FAIL" and not new_keys and not baseline_present:
        pass
    elif receipt.get("status") == "FAIL" and not new_keys and reason == "ok":
        failed_checks = [
            f"{check.get('id')}: {check.get('detail')}"
            for check in receipt.get("checks", [])
            if isinstance(check, Mapping) and check.get("status") == "FAIL"
        ]
        findings.append(
            _make_finding(
                rule="SOLID_PROVENANCE_BASELINE",
                code="MODULE_OWNERSHIP_CHECK_FAILED",
                principle="PROVENANCE",
                path=".",
                message="module architecture check failed: " + (", ".join(failed_checks) or "unknown check"),
                severity="error",
                evidence_ref=evidence_ref,
                source_check="module_architecture",
                baseline_status="new",
            )
        )
    digest = str(policy_block.get("digest_sha256", "0" * 64))
    if not _SHA64_RE.fullmatch(digest):
        digest = "0" * 64
    summary = {
        "tool": "tools.module_architecture",
        "status": str(receipt.get("status", "FAIL")),
        "policy_id": str(policy_block.get("policy_id", "UNKNOWN")),
        "policy_digest_sha256": digest,
        "violation_count": int(summary_block.get("violation_count", 0)),
        "module_count": int(summary_block.get("module_count", 0)),
        "module_edge_count": int(summary_block.get("module_edge_count", 0)),
        "module_cycle_count": int(summary_block.get("module_cycle_count", 0)),
        "context_cycle_count": int(summary_block.get("context_cycle_count", 0)),
        "baseline_present": baseline_present,
        "baseline_violation_count": int(comparison.get("baseline_violation_count", 0)),
        "new_violation_count": int(comparison.get("new_violation_count", 0)),
        "resolved_violation_count": int(comparison.get("resolved_violation_count", 0)),
        "ratchet_ok": bool(comparison.get("ratchet_ok")),
        "reason": reason,
    }
    return findings, summary


def _baseline_safe_path(display: str) -> str:
    if "/" not in display and display not in {"", "."}:
        return display
    return display if not display.startswith("/") else Path(display).name


# ---------------------------------------------------------------------------
# Behavioral adapter contract framework
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ContractCase:
    name: str
    check: Callable[[Any], None]


class ContractSuite:
    """Reusable behavioral contract suite for adapters implementing a port.

    A suite declares required capabilities (callable attributes on the adapter)
    and ordered named behavioral checks. Checks return normally on success or
    raise AssertionError/Exception on failure.
    """

    def __init__(
        self,
        name: str,
        port: str,
        required_capabilities: Iterable[str] = (),
        *,
        description: str = "",
    ) -> None:
        if not isinstance(name, str) or not name.strip():
            raise ContractError("ContractSuite name must be a non-empty string")
        if not isinstance(port, str) or not port.strip():
            raise ContractError("ContractSuite port must be a non-empty string")
        self.name = name
        self.port = port
        self.description = description
        capabilities: list[str] = []
        for capability in required_capabilities:
            if not isinstance(capability, str) or not capability.strip():
                raise ContractError("required capabilities must be non-empty strings")
            if capability not in capabilities:
                capabilities.append(capability)
        self.required_capabilities = tuple(capabilities)
        self._cases: list[ContractCase] = []

    @property
    def cases(self) -> tuple[ContractCase, ...]:
        return tuple(self._cases)

    def register(self, name: str, check: Callable[[Any], None]) -> None:
        if not isinstance(name, str) or not name.strip():
            raise ContractError("contract case name must be a non-empty string")
        if not callable(check):
            raise ContractError(f"contract case {name!r} check must be callable")
        if any(case.name == name for case in self._cases):
            raise ContractError(f"duplicate contract case name {name!r}")
        self._cases.append(ContractCase(name=name, check=check))

    def case(self, name: str | None = None) -> Callable[[Callable[[Any], None]], Callable[[Any], None]]:
        def decorator(function: Callable[[Any], None]) -> Callable[[Any], None]:
            self.register(name or getattr(function, "__name__", "case"), function)
            return function

        return decorator


def _capability_check(adapter: Any, capability: str) -> tuple[bool, str]:
    attribute = getattr(adapter, capability, None)
    if attribute is None:
        return False, f"missing required capability {capability!r}"
    if not callable(attribute):
        return False, f"required capability {capability!r} is not callable"
    return True, ""


def run_contract_suite(
    suite: ContractSuite,
    adapter: Any,
    *,
    adapter_name: str = "adapter",
    evidence_ref: str = "contract:local",
) -> dict[str, Any]:
    """Run one declared suite against one adapter instance; deterministic result."""
    if not isinstance(suite, ContractSuite):
        raise ContractError("suite must be a ContractSuite instance")
    if not isinstance(adapter_name, str) or not adapter_name.strip():
        raise ContractError("adapter_name must be a non-empty string")
    if _CONTROL_RE.search(adapter_name) or adapter_name.startswith("/"):
        raise ContractError("adapter_name must be a symbolic/relative identifier")
    normalized_ref = _normalize_evidence_ref(evidence_ref, fallback="contract:local")
    capabilities: dict[str, bool] = {}
    findings: list[dict[str, Any]] = []
    for capability in sorted(suite.required_capabilities):
        ok, message = _capability_check(adapter, capability)
        capabilities[capability] = ok
        if not ok:
            findings.append(
                _make_finding(
                    rule="SOLID_LSP_BEHAVIORAL_CONTRACT",
                    code="ADAPTER_CAPABILITY_MISSING",
                    principle="LSP",
                    path=adapter_name,
                    message=f"{adapter_name}: {message} (port {suite.port})",
                    severity="error",
                    evidence_ref=normalized_ref,
                    source_check="adapter_contract",
                    target=capability,
                )
            )
    cases: list[dict[str, Any]] = []
    for case in sorted(suite.cases, key=lambda item: item.name):
        try:
            result = case.check(adapter)
            if result is False:
                raise AssertionError("contract case returned False")
        except Exception as exc:  # noqa: BLE001 - contract failures are data, not crashes
            message = _sanitize_text(f"{type(exc).__name__}: {exc}")
            status = "FAIL"
            cases.append({"name": case.name, "status": status, "message": _short(message, 500)})
            findings.append(
                _make_finding(
                    rule="SOLID_LSP_BEHAVIORAL_CONTRACT",
                    code="ADAPTER_CONTRACT_CASE_FAILED",
                    principle="LSP",
                    path=adapter_name,
                    message=f"{adapter_name} failed contract case {case.name} (port {suite.port}): {message}",
                    severity="error",
                    evidence_ref=normalized_ref,
                    source_check="adapter_contract",
                    target=case.name,
                )
            )
        else:
            cases.append({"name": case.name, "status": "PASS", "message": ""})
    if not suite.cases:
        status = "FAIL" if findings else "NOT_RUN"
    else:
        status = "FAIL" if any(item["status"] == "FAIL" for item in cases) or findings else "PASS"
    if not suite.cases and not findings:
        findings.append(
            _make_finding(
                rule="SOLID_LSP_BEHAVIORAL_CONTRACT",
                code="ADAPTER_CONTRACT_NO_CASES",
                principle="LSP",
                path=adapter_name,
                message=f"contract suite {suite.name!r} declares no behavioral cases; NOT_RUN is not PASS",
                severity="unresolved",
                evidence_ref=normalized_ref,
                source_check="adapter_contract",
                target=suite.name,
            )
        )
    return {
        "adapter": adapter_name,
        "status": status,
        "capabilities": capabilities,
        "cases": cases,
        "findings": findings,
    }


def _contract_claims() -> dict[str, Any]:
    return {
        "solid_compliance_claimed": False,
        "solid_compliance_percentage": None,
        "claim_scope": "declared-contract-cases-only",
        "note": "Contract PASS covers only declared required capabilities and cases executed for the named adapter; it is not a SOLID percentage or full LSP proof.",
    }


def run_adapter_contracts(
    suite: ContractSuite,
    adapters: Mapping[str, Any],
    *,
    observed_at: str | datetime.datetime | None = None,
    source_sha: str = "UNKNOWN",
    evidence_ref: str | None = None,
) -> dict[str, Any]:
    """Run a ContractSuite against named adapter instances and emit a receipt."""
    if not isinstance(suite, ContractSuite):
        raise ContractError("suite must be a ContractSuite instance")
    if not isinstance(adapters, Mapping) or not adapters:
        raise ContractError("adapters must be a non-empty mapping of adapter name to instance")
    source = _parse_git_sha(source_sha, "source_sha") if source_sha != "UNKNOWN" else "UNKNOWN"
    if source is None:
        source = "UNKNOWN"
    _observed, observed_text = _parse_observed_at(observed_at)
    fallback = f"adapter-contract:{suite.name}:{source}"
    normalized_ref = _normalize_evidence_ref(evidence_ref, fallback=fallback)
    adapter_results: list[dict[str, Any]] = []
    all_findings: list[dict[str, Any]] = []
    for adapter_name in sorted(adapters):
        result = run_contract_suite(
            suite,
            adapters[adapter_name],
            adapter_name=str(adapter_name),
            evidence_ref=normalized_ref,
        )
        adapter_results.append(result)
        all_findings.extend(result["findings"])
    statuses = [result["status"] for result in adapter_results]
    if any(status == "FAIL" for status in statuses):
        status = "FAIL"
    elif any(status in {"NOT_RUN", "PARTIAL", "UNKNOWN"} for status in statuses):
        status = "PARTIAL"
    elif all(status == "PASS" for status in statuses):
        status = "PASS"
    else:
        status = "UNKNOWN"
    return {
        "schema": SCHEMA_CONTRACT,
        "tool": {"name": TOOL_NAME, "version": TOOL_VERSION, "stdlib_only": True},
        "suite": {
            "name": suite.name,
            "port": suite.port,
            "required_capabilities": list(suite.required_capabilities),
            "case_count": len(suite.cases),
        },
        "status": status,
        "observed_at": observed_text,
        "source_sha": source,
        "evidence_ref": normalized_ref,
        "evidence_refs": [normalized_ref],
        "adapter_results": adapter_results,
        "findings": sorted(all_findings, key=_finding_sort_key),
        "claims": _contract_claims(),
        "limitations": [
            "Behavioral contract checks verify only declared capabilities and cases for the executed adapter instances.",
            "Passing declared cases cannot prove all LSP/OCP/SOLID properties; semantic review remains required.",
        ],
    }


# ---------------------------------------------------------------------------
# Adoption baseline
# ---------------------------------------------------------------------------


def _ratchet_findings(findings: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [
        dict(finding)
        for finding in findings
        if finding.get("source_check") != "module_architecture"
        and finding.get("severity") == "error"
    ]


def _compare_adoption_baseline(
    findings: Sequence[dict[str, Any]],
    baseline: Mapping[str, Any] | None,
    baseline_source: str,
    current_digest: str,
    profile_name: str,
    *,
    ignore_policy_digest: bool = False,
) -> dict[str, Any]:
    ratchet_items = _ratchet_findings(findings)
    current_by_key: dict[str, dict[str, Any]] = {}
    for finding in sorted(ratchet_items, key=_finding_sort_key):
        current_by_key[str(finding["key"])] = finding
    if baseline is None:
        for finding in findings:
            if finding.get("source_check") == "module_architecture":
                continue
            if finding.get("severity") == "error":
                finding["baseline_status"] = "new"
            else:
                finding["baseline_status"] = "not_applicable"
        new_keys = sorted(current_by_key)
        return {
            "baseline_present": False,
            "baseline_source": baseline_source,
            "baseline_profile": None,
            "baseline_policy_digest_sha256": None,
            "current_policy_digest_sha256": current_digest,
            "policy_digest_match": None,
            "ignore_policy_digest": ignore_policy_digest,
            "baseline_violation_count": 0,
            "current_violation_count": len(current_by_key),
            "unchanged_violation_count": 0,
            "new_violation_count": len(new_keys),
            "resolved_violation_count": 0,
            "new_violation_keys": new_keys,
            "resolved_violation_keys": [],
            "ratchet_ok": len(new_keys) == 0,
            "reason": "no_violations" if not new_keys else "new_violations_without_baseline",
        }
    baseline_profile = baseline.get("profile")
    baseline_entries = {
        str(item["key"]): dict(item) for item in baseline.get("baseline_violations", [])
    }
    baseline_digest = baseline.get("policy_digest_sha256")
    digest_match = baseline_digest == current_digest
    profile_match = baseline_profile == profile_name
    new_keys = sorted(set(current_by_key) - set(baseline_entries))
    resolved_keys = sorted(set(baseline_entries) - set(current_by_key))
    unchanged_keys = sorted(set(current_by_key) & set(baseline_entries))
    if not profile_match:
        reason = "baseline_profile_mismatch"
    elif new_keys:
        reason = "new_violations"
    elif not digest_match and not ignore_policy_digest:
        reason = "policy_digest_mismatch"
    else:
        reason = "ok"
    ratchet_ok = profile_match and not new_keys and (digest_match or ignore_policy_digest)
    for finding in findings:
        if finding.get("source_check") == "module_architecture":
            continue
        if finding.get("severity") != "error":
            finding["baseline_status"] = "not_applicable"
        else:
            finding["baseline_status"] = (
                "baselined" if str(finding["key"]) in baseline_entries else "new"
            )
    return {
        "baseline_present": True,
        "baseline_source": baseline_source,
        "baseline_profile": baseline_profile if baseline_profile in PROFILES else None,
        "baseline_policy_digest_sha256": baseline_digest,
        "current_policy_digest_sha256": current_digest,
        "policy_digest_match": digest_match,
        "ignore_policy_digest": ignore_policy_digest,
        "baseline_violation_count": len(baseline_entries),
        "current_violation_count": len(current_by_key),
        "unchanged_violation_count": len(unchanged_keys),
        "new_violation_count": len(new_keys),
        "resolved_violation_count": len(resolved_keys),
        "new_violation_keys": new_keys,
        "resolved_violation_keys": resolved_keys,
        "ratchet_ok": ratchet_ok,
        "reason": reason,
    }


def build_adoption_baseline(
    policy: Mapping[str, Any],
    profile_name: str,
    receipt: Mapping[str, Any],
    *,
    observed_at: str | datetime.datetime | None = None,
) -> dict[str, Any]:
    """Build an adoption baseline document from explicit error findings in a receipt."""
    normalized = validate_policy(policy)
    if profile_name not in normalized["profiles"]:
        raise PolicyError(f"unknown profile {profile_name!r}")
    _observed, observed_text = _parse_observed_at(
        observed_at if observed_at is not None else receipt.get("observed_at")
    )
    entries: dict[str, dict[str, Any]] = {}
    for finding in receipt.get("findings", []):
        if not isinstance(finding, Mapping):
            continue
        if finding.get("source_check") == "module_architecture":
            continue
        if finding.get("severity") != "error":
            continue
        key = str(finding.get("key") or finding_key(finding))
        if not key:
            continue
        entries[key] = {
            "key": key,
            "rule": str(finding.get("rule", "")),
            "principle": str(finding.get("principle", "UNKNOWN")),
            "path": str(finding.get("path", ".")),
            "severity": "error",
        }
        if finding.get("code"):
            entries[key]["code"] = str(finding["code"])
    baseline = {
        "schema": SCHEMA_BASELINE,
        "profile": profile_name,
        "repository_id": normalized["profiles"][profile_name]["architecture_profile"].get(
            "repository_id", "repository"
        ),
        "generated_at": observed_text,
        "policy_digest_sha256": policy_digest(normalized),
        "baseline_violations": [entries[key] for key in sorted(entries)],
        "notes": [
            "Baseline entries are measured legacy debt only; they remain visible with baseline_status='baselined'.",
            "Refresh only under review; new errors or policy digest drift fail closed.",
        ],
    }
    return _validate_adoption_baseline(baseline, "baseline")


# ---------------------------------------------------------------------------
# Main repository validation
# ---------------------------------------------------------------------------


def _qualitative_items_for_profile(
    policy: Mapping[str, Any], profile_name: str
) -> list[dict[str, Any]]:
    by_id = {item["review_id"]: item for item in policy["qualitative_review_items"]}
    result: list[dict[str, Any]] = []
    for review_id in policy["profiles"][profile_name]["qualitative_review_item_ids"]:
        item = by_id[review_id]
        result.append(
            {
                "review_id": item["review_id"],
                "principle": item["principle"],
                "question": item["question"],
                "evidence_expected": item["evidence_expected"],
                "status": "REVIEW_REQUIRED",
            }
        )
    return result


def _collect_contract_findings(
    contract_results: Any,
    evidence_ref: str,
    root: Path,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    if contract_results is None:
        return [], None
    receipts = [contract_results] if isinstance(contract_results, Mapping) else contract_results
    if not isinstance(receipts, (list, tuple)) or not receipts:
        raise RepositoryError("contract_results must be a contract receipt mapping or non-empty sequence")
    findings: list[dict[str, Any]] = []
    receipts_checked = 0
    statuses: list[str] = []
    for index, receipt in enumerate(receipts):
        if not isinstance(receipt, Mapping):
            raise RepositoryError(f"contract_results[{index}] must be a mapping")
        if receipt.get("schema") != SCHEMA_CONTRACT:
            raise RepositoryError(f"contract_results[{index}].schema must be {SCHEMA_CONTRACT!r}")
        receipts_checked += 1
        status = str(receipt.get("status", "UNKNOWN"))
        statuses.append(status)
        receipt_findings = receipt.get("findings", [])
        if not isinstance(receipt_findings, list):
            raise RepositoryError(f"contract_results[{index}].findings must be an array")
        for finding in receipt_findings:
            if not isinstance(finding, Mapping):
                continue
            required = ("rule", "principle", "path", "message", "severity")
            if any(key not in finding for key in required):
                continue
            item = {
                "rule": str(finding["rule"]),
                "code": str(finding.get("code", finding["rule"])),
                "principle": str(finding["principle"]),
                "path": str(finding["path"]),
                "message": str(finding["message"]),
                "severity": str(finding["severity"]),
                "evidence_refs": [str(ref) for ref in finding.get("evidence_refs", [evidence_ref])]
                if isinstance(finding.get("evidence_refs"), list)
                else [evidence_ref],
                "source_check": "adapter_contract",
                "baseline_status": "new",
            }
            for key in ("line", "target", "specifier", "source", "cycle"):
                if key in finding:
                    item[key] = finding[key]
            item["key"] = str(finding.get("key") or finding_key(item))
            findings.append(item)
        if status == "FAIL" and not receipt_findings:
            findings.append(
                _make_finding(
                    rule="SOLID_LSP_BEHAVIORAL_CONTRACT",
                    code="ADAPTER_CONTRACT_FAILED",
                    principle="LSP",
                    path=".",
                    message=f"contract receipt {index} reported FAIL without findings",
                    severity="error",
                    evidence_ref=evidence_ref,
                    source_check="adapter_contract",
                )
            )
    if not statuses:
        behavioral_status = "NOT_RUN"
    elif any(status == "FAIL" for status in statuses):
        behavioral_status = "FAIL"
    elif any(status in {"NOT_RUN", "PARTIAL", "UNKNOWN"} for status in statuses):
        behavioral_status = "PARTIAL"
    elif all(status == "PASS" for status in statuses):
        behavioral_status = "PASS"
    else:
        behavioral_status = "UNKNOWN"
    return findings, {
        "status": behavioral_status,
        "suite_count": receipts_checked,
        "finding_count": len([item for item in findings if item.get("source_check") == "adapter_contract"]),
    }


def check_repository(
    root: str | Path,
    policy: Mapping[str, Any] | str | Path,
    profile_name: str | None = None,
    *,
    observed_at: str | datetime.datetime | None = None,
    baseline_sha: str | None = None,
    evidence_ref: str | None = None,
    adoption_baseline: Mapping[str, Any] | str | Path | None = None,
    use_embedded_baseline: bool = True,
    module_policy: Mapping[str, Any] | str | Path | None = None,
    module_baseline: Mapping[str, Any] | str | Path | None = None,
    module_policy_path: str | None = None,
    module_baseline_path: str | None = None,
    ignore_policy_digest: bool = False,
    contract_results: Any = None,
) -> dict[str, Any]:
    """Validate a repository with a SOLID engineering policy profile.

    Read-only: performs no writes (unless caller writes receipt via CLI ``--out``),
    no network, no credential reads. Returns a deterministic receipt with
    exact Git provenance.
    """
    repo_path = Path(root)
    if not repo_path.exists() or not repo_path.is_dir():
        raise RepositoryError("repository path does not exist or is not a directory")
    repo_path = repo_path.resolve()
    try:
        normalized_policy = validate_policy(policy) if isinstance(policy, Mapping) else load_policy(policy)
    except PolicyError:
        raise
    selected = profile_name or normalized_policy["default_profile"]
    if selected not in normalized_policy["profiles"]:
        raise PolicyError(f"unknown profile {selected!r}; expected one of: {', '.join(PROFILES)}")
    profile = normalized_policy["profiles"][selected]
    observed_dt, observed_text = _parse_observed_at(observed_at)
    baseline_git_sha = _parse_git_sha(baseline_sha, "baseline_sha")
    source_meta = ma.git_metadata(repo_path)
    current_digest = policy_digest(normalized_policy)

    arch_profile = profile["architecture_profile"]
    try:
        arch_receipt = ag.validate_repository(
            repo_path,
            {**arch_profile, "exceptions": []},
            observed_at=observed_text,
            baseline_sha=baseline_git_sha,
            evidence_ref=None,
        )
    except (ag.ArchitectureGovernanceError, OSError) as exc:
        raise RepositoryError(f"architecture governance validation failed: {exc}") from exc
    source_sha = str(arch_receipt.get("source_sha", "UNKNOWN"))
    if source_sha not in {"UNKNOWN"} and not _SHA40_RE.fullmatch(source_sha):
        source_sha = "UNKNOWN"
    repository_meta = {
        "commit_sha": source_sha,
        "branch": str(source_meta.get("branch", "UNKNOWN")),
        "dirty": source_meta.get("dirty"),
        "dirty_entry_count": source_meta.get("dirty_entry_count"),
        "git_available": bool(source_meta.get("git_available", False)),
    }
    if not repository_meta["git_available"]:
        repository_meta["commit_sha"] = "UNKNOWN"
        source_sha = "UNKNOWN"
    fallback_evidence = f"solid-governance:{selected}:{source_sha}"
    normalized_evidence = _normalize_evidence_ref(evidence_ref, fallback=fallback_evidence)

    findings: list[dict[str, Any]] = [
        _map_architecture_finding(item, normalized_evidence)
        for item in arch_receipt.get("violations", [])
        if isinstance(item, Mapping)
    ]

    static_summary = _run_static_solid_checks(repo_path, arch_profile, profile, normalized_evidence)
    findings.extend(static_summary["isp_findings"])
    findings.extend(static_summary["adapter_findings"])

    module_findings: list[dict[str, Any]] = []
    module_summary: dict[str, Any] | None = None
    if module_policy is not None:
        resolved_module_policy: Mapping[str, Any] | str | Path = module_policy
        policy_display = module_policy_path or "module-policy"
        if isinstance(module_policy, (str, Path)):
            resolved = _resolve_input_path(module_policy, repo_path)
            resolved_module_policy = resolved
            policy_display = module_policy_path or _display_path(resolved, repo_path)
        resolved_module_baseline: Mapping[str, Any] | str | Path | None = module_baseline
        baseline_display = module_baseline_path or "module-baseline"
        if isinstance(module_baseline, (str, Path)):
            resolved_baseline = _resolve_input_path(module_baseline, repo_path)
            resolved_module_baseline = resolved_baseline
            baseline_display = module_baseline_path or _display_path(resolved_baseline, repo_path)
        module_findings, module_summary = _run_module_architecture_check(
            repo_path,
            resolved_module_policy,
            resolved_module_baseline,
            observed_text,
            normalized_evidence,
            policy_display,
            baseline_display,
        )

    behavioral_findings, behavioral_summary = _collect_contract_findings(
        contract_results, normalized_evidence, repo_path
    )
    findings.extend(behavioral_findings)

    non_module_findings = [
        finding for finding in findings if finding.get("source_check") != "module_architecture"
    ]
    remaining_non_module, suppressed, exception_details = ag._apply_exceptions(
        non_module_findings, profile["exceptions"], observed_dt
    )
    remaining_non_module = [dict(item) for item in remaining_non_module]
    for finding in remaining_non_module:
        finding["source_check"] = finding.get("source_check", "architecture_governance")
    all_remaining = remaining_non_module + [dict(item) for item in module_findings]
    for finding in module_findings:
        finding["baseline_status"] = finding.get("baseline_status", "new")

    baseline_doc: Mapping[str, Any] | None = None
    baseline_source = "none"
    if adoption_baseline is not None:
        if isinstance(adoption_baseline, Mapping):
            baseline_doc = _validate_adoption_baseline(adoption_baseline, "adoption_baseline")
        else:
            baseline_path = _resolve_input_path(adoption_baseline, repo_path)
            try:
                raw_baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise PolicyError(f"cannot load adoption baseline: {exc}") from exc
            baseline_doc = _validate_adoption_baseline(raw_baseline, "adoption_baseline")
        baseline_source = "explicit"
    elif use_embedded_baseline and normalized_policy.get("adoption_baseline") is not None:
        embedded = normalized_policy["adoption_baseline"]
        if embedded.get("profile") == selected:
            baseline_doc = embedded
            baseline_source = "policy_embedded"

    comparison = _compare_adoption_baseline(
        all_remaining,
        baseline_doc,
        baseline_source,
        current_digest,
        selected,
        ignore_policy_digest=ignore_policy_digest,
    )
    all_remaining.sort(key=_finding_sort_key)

    arch_findings = [
        finding
        for finding in all_remaining
        if finding.get("source_check") == "architecture_governance"
    ]
    new_arch_errors = [
        finding
        for finding in arch_findings
        if finding.get("baseline_status") == "new" and finding.get("severity") == "error"
    ]
    new_arch_unresolved = [
        finding
        for finding in arch_findings
        if finding.get("severity") == "unresolved"
        and finding.get("baseline_status") == "not_applicable"
        and finding.get("code") not in PROVENANCE_CODES
    ]
    arch_baselined_count = sum(
        1 for finding in arch_findings if finding.get("baseline_status") == "baselined"
    )
    arch_raw_status = str(arch_receipt.get("status", "UNKNOWN"))
    if arch_raw_status not in STATUSES:
        arch_raw_status = "UNKNOWN"

    provenance_ok = (
        source_sha != "UNKNOWN"
        and repository_meta["git_available"]
        and arch_receipt.get("details", {}).get("source_state") == "clean"
    )
    provenance_check = {
        "id": "provenance",
        "status": "PASS" if provenance_ok else "PARTIAL",
        "detail": (
            f"source_sha={source_sha} state={arch_receipt.get('details', {}).get('source_state')} "
            f"dirty_entry_count={repository_meta['dirty_entry_count']}"
        ),
    }
    if new_arch_errors:
        architecture_check = {
            "id": "architecture_policy",
            "status": "FAIL",
            "detail": f"{len(new_arch_errors)} new architecture finding(s); {arch_baselined_count} baselined",
        }
    elif arch_raw_status == "NOT_RUN":
        architecture_check = {
            "id": "architecture_policy",
            "status": "NOT_RUN",
            "detail": "architecture_governance found no matching source files",
        }
    elif arch_raw_status == "PARTIAL" or new_arch_unresolved:
        architecture_check = {
            "id": "architecture_policy",
            "status": "PARTIAL",
            "detail": (
                f"architecture_governance raw status={arch_raw_status}; "
                f"{len(new_arch_unresolved)} unresolved finding(s); {arch_baselined_count} baselined"
            ),
        }
    else:
        architecture_check = {
            "id": "architecture_policy",
            "status": "PASS",
            "detail": (
                f"architecture_governance raw status={arch_raw_status}; "
                f"0 new errors; {arch_baselined_count} baselined debt item(s)"
            ),
        }

    if not static_summary["enabled"]:
        isp_check = {
            "id": "solid_isp_interfaces",
            "status": "NOT_RUN",
            "detail": "static SOLID interface/adapter checks disabled for profile: "
            + str(profile["adapter_contract"]["rationale"]),
        }
        adapter_static_check = {
            "id": "solid_adapter_contracts_static",
            "status": "NOT_RUN",
            "detail": "static adapter checks disabled for profile",
        }
    elif static_summary["applicability"] == "unsupported_static_language":
        isp_check = {
            "id": "solid_isp_interfaces",
            "status": "NOT_RUN",
            "detail": "static SOLID analysis supports Python only",
        }
        adapter_static_check = {
            "id": "solid_adapter_contracts_static",
            "status": "NOT_RUN",
            "detail": "static adapter analysis supports Python only",
        }
    elif static_summary["applicability"] == "no_python_port_interfaces":
        isp_check = {
            "id": "solid_isp_interfaces",
            "status": "SKIPPED",
            "detail": "no Python Protocol/ABC port interface classes found in configured port layer",
        }
        adapter_static_check = {
            "id": "solid_adapter_contracts_static",
            "status": "SKIPPED",
            "detail": "no Python port interfaces found; adapter registration/coverage not applicable",
        }
    else:
        isp_findings = [
            finding
            for finding in all_remaining
            if finding.get("source_check") == "solid_static"
            and finding.get("rule") == "SOLID_ISP_FAT_INTERFACE"
        ]
        new_isp_errors = [
            finding
            for finding in isp_findings
            if finding.get("baseline_status") == "new" and finding.get("severity") == "error"
        ]
        isp_check = {
            "id": "solid_isp_interfaces",
            "status": "FAIL" if new_isp_errors else "PASS",
            "detail": (
                f"{static_summary['port_interface_count']} port interface(s) checked; "
                f"{len(new_isp_errors)} new fat-interface indicator finding(s); "
                f"{sum(1 for item in isp_findings if item.get('baseline_status') == 'baselined')} baselined"
            ),
        }
        adapter_static_findings = [
            finding
            for finding in all_remaining
            if finding.get("source_check") == "solid_static"
            and finding.get("rule")
            in {
                "SOLID_LSP_ADAPTER_PORT_METHODS",
                "SOLID_DIP_ADAPTER_REGISTRATION",
                "SOLID_DIP_PORT_WITHOUT_ADAPTER",
            }
        ]
        new_static_errors = [
            finding
            for finding in adapter_static_findings
            if finding.get("baseline_status") == "new" and finding.get("severity") == "error"
        ]
        new_static_unresolved = [
            finding
            for finding in adapter_static_findings
            if finding.get("severity") == "unresolved"
        ]
        if new_static_errors:
            adapter_static_check = {
                "id": "solid_adapter_contracts_static",
                "status": "FAIL",
                "detail": (
                    f"{len(new_static_errors)} new adapter static finding(s); "
                    f"{static_summary['adapter_class_count']} adapter class(es), "
                    f"{static_summary['registered_adapter_count']} registered, "
                    f"{static_summary['unregistered_adapter_count']} unregistered"
                ),
            }
        elif new_static_unresolved:
            adapter_static_check = {
                "id": "solid_adapter_contracts_static",
                "status": "PARTIAL",
                "detail": f"{len(new_static_unresolved)} unresolved adapter/port coverage finding(s)",
            }
        else:
            adapter_static_check = {
                "id": "solid_adapter_contracts_static",
                "status": "PASS",
                "detail": (
                    f"{static_summary['adapter_class_count']} port adapter class(es), "
                    f"{static_summary['registered_adapter_count']} registered, "
                    f"{static_summary['unregistered_adapter_count']} unregistered; "
                    "0 new errors"
                ),
            }

    exceptions_expired = exception_details.get("expired", [])
    exceptions_unused = exception_details.get("unused", [])
    if exceptions_expired:
        exception_check = {
            "id": "exceptions_lifecycle",
            "status": "FAIL",
            "detail": f"{len(exceptions_expired)} expired exception(s); expired exceptions do not suppress findings",
        }
    elif exceptions_unused:
        exception_check = {
            "id": "exceptions_lifecycle",
            "status": "PARTIAL",
            "detail": (
                f"{len(exception_details.get('applied', []))} exception(s) applied; "
                f"{len(exceptions_unused)} active exception(s) unused/out-of-scope"
            ),
        }
    else:
        exception_check = {
            "id": "exceptions_lifecycle",
            "status": "PASS",
            "detail": (
                f"{len(exception_details.get('applied', []))} exception(s) applied; "
                f"{len(exception_details.get('suppressed_findings', []))} finding(s) suppressed; 0 expired"
            ),
        }

    ratchet_check = {
        "id": "adoption_ratchet",
        "status": "PASS" if comparison["ratchet_ok"] else "FAIL",
        "detail": (
            f"baseline={comparison['baseline_source']} new={comparison['new_violation_count']} "
            f"baselined={comparison['unchanged_violation_count']} resolved={comparison['resolved_violation_count']} "
            f"reason={comparison['reason']}"
        ),
    }

    checks: list[dict[str, Any]] = [
        provenance_check,
        architecture_check,
        isp_check,
        adapter_static_check,
    ]
    if module_summary is not None:
        checks.append(
            {
                "id": "module_architecture",
                "status": module_summary["status"],
                "detail": (
                    f"module_architecture status={module_summary['status']} "
                    f"modules={module_summary['module_count']} violations={module_summary['violation_count']} "
                    f"new={module_summary['new_violation_count']} "
                    f"baselined={module_summary['baseline_violation_count']} reason={module_summary['reason']}"
                ),
            }
        )
    checks.append(ratchet_check)
    checks.append(exception_check)
    if behavioral_summary is not None:
        checks.append(
            {
                "id": "adapter_contracts_behavioral",
                "status": behavioral_summary["status"],
                "detail": (
                    f"suites={behavioral_summary['suite_count']} "
                    f"findings={behavioral_summary['finding_count']}"
                ),
            }
        )

    new_error_findings = [
        finding
        for finding in all_remaining
        if finding.get("baseline_status") == "new" and finding.get("severity") == "error"
    ]
    unresolved_findings = [
        finding for finding in all_remaining if finding.get("severity") == "unresolved"
    ]
    module_failed = module_summary is not None and module_summary["status"] == "FAIL"
    behavioral_failed = behavioral_summary is not None and behavioral_summary["status"] == "FAIL"
    expired_failed = bool(exceptions_expired)
    if (
        new_error_findings
        or not comparison["ratchet_ok"]
        or module_failed
        or behavioral_failed
        or expired_failed
    ):
        overall_status = "FAIL"
    elif arch_raw_status == "NOT_RUN":
        overall_status = "NOT_RUN"
    elif (
        arch_raw_status == "PARTIAL"
        or not provenance_ok
        or unresolved_findings
        or any(check["status"] == "PARTIAL" for check in checks)
        or any(check["status"] == "NOT_RUN" for check in checks if check["id"].startswith("solid_"))
    ):
        overall_status = "PARTIAL"
    elif any(check["status"] == "UNKNOWN" for check in checks):
        overall_status = "UNKNOWN"
    else:
        overall_status = "PASS"

    limitations = [
        "Static import/AST checks cannot prove absence of dynamic, reflective, runtime-wired or semantic dependencies.",
        "ISP method-count thresholds are declared surface-size indicators, not proof of semantic interface cohesion; split/consumer review remains qualitative.",
        "LSP port-method coverage checks names only; signatures/behavior require declared ContractSuite cases and review.",
        "Adapter registration checks identifier references in composition-layer Python files; dynamic registration mechanisms are not proven.",
        "Qualitative SOLID items are returned separately as REVIEW_REQUIRED and never counted toward PASS.",
        "No SOLID compliance percentage is computed; solid_compliance_percentage is always null.",
    ]
    if not static_summary["enabled"]:
        limitations.append(
            "Static SOLID port/adapter checks are disabled for this profile: "
            + str(profile["adapter_contract"]["rationale"])
        )
    elif static_summary["applicability"] == "no_python_port_interfaces":
        limitations.append(
            "No Python port interfaces were found in the configured port layer; interface/adapter checks are explicitly SKIPPED."
        )
    if module_summary is None:
        limitations.append(
            "Bounded-context module_architecture checks run only when module_policy/module_baseline are supplied; not run in this receipt."
        )
    else:
        limitations.append(
            "Bounded-context module violations are governed by the existing module_architecture policy digest and baseline; SOLID profile exceptions do not suppress module_architecture findings."
        )

    metrics = {
        "architecture_file_count": int(arch_receipt.get("details", {}).get("file_count", 0)),
        "port_interface_count": int(static_summary["port_interface_count"]),
        "port_method_counts": dict(static_summary["port_method_counts"]),
        "adapter_class_count": int(static_summary["adapter_class_count"]),
        "registered_adapter_count": int(static_summary["registered_adapter_count"]),
        "unregistered_adapter_count": int(static_summary["unregistered_adapter_count"]),
    }
    if not static_summary["enabled"]:
        static_combined_status = "SKIPPED"
    elif static_summary["applicability"] == "unsupported_static_language":
        static_combined_status = "NOT_RUN"
    elif static_summary["applicability"] == "no_python_port_interfaces":
        static_combined_status = "SKIPPED"
    elif isp_check["status"] == "FAIL" or adapter_static_check["status"] == "FAIL":
        static_combined_status = "FAIL"
    elif isp_check["status"] == "PARTIAL" or adapter_static_check["status"] == "PARTIAL":
        static_combined_status = "PARTIAL"
    else:
        static_combined_status = "PASS"
    receipt = {
        "schema": SCHEMA_RECEIPT,
        "tool": {"name": TOOL_NAME, "version": TOOL_VERSION, "stdlib_only": True},
        "command": "check",
        "status": overall_status,
        "status_scope": "solid-policy-static-ratchet-only",
        "observed_at": observed_text,
        "source_sha": source_sha,
        "baseline_sha": baseline_git_sha,
        "evidence_ref": normalized_evidence,
        "evidence_refs": [normalized_evidence],
        "repository": {
            "commit_sha": repository_meta["commit_sha"],
            "branch": repository_meta["branch"],
            "dirty": repository_meta["dirty"],
            "dirty_entry_count": repository_meta["dirty_entry_count"],
            "git_available": repository_meta["git_available"],
        },
        "profile": selected,
        "policy_id": normalized_policy["policy_id"],
        "policy_digest_sha256": current_digest,
        "findings": all_remaining,
        "baseline_comparison": comparison,
        "exceptions": {
            "applied": exception_details.get("applied", []),
            "suppressed_findings": exception_details.get("suppressed_findings", []),
            "expired": exception_details.get("expired", []),
            "unused": exception_details.get("unused", []),
        },
        "checks": checks,
        "architecture_validation": {
            "tool": "architecture_governance",
            "status": arch_raw_status,
            "file_count": int(arch_receipt.get("details", {}).get("file_count", 0)),
            "edge_count": int(arch_receipt.get("details", {}).get("edge_count", 0)),
            "external_import_count": int(
                arch_receipt.get("details", {}).get("external_import_count", 0)
            ),
            "layer_counts": dict(arch_receipt.get("details", {}).get("layer_counts", {})),
            "cycles": [list(cycle) for cycle in arch_receipt.get("details", {}).get("cycles", [])],
            "violations_total": len(arch_receipt.get("violations", [])),
            "profile_sha256": str(arch_receipt.get("details", {}).get("profile_sha256", "0" * 64)),
            "source_state": str(arch_receipt.get("details", {}).get("source_state", "UNKNOWN")),
            "limitations": [str(item) for item in arch_receipt.get("details", {}).get("limitations", [])],
        },
        "module_architecture": module_summary,
        "adapter_contract": {
            "static": {
                "enabled": bool(static_summary["enabled"]),
                "status": static_combined_status,
                "applicability": str(static_summary["applicability"]),
                "port_interface_count": int(static_summary["port_interface_count"]),
                "adapter_class_count": int(static_summary["adapter_class_count"]),
                "registered_adapter_count": int(static_summary["registered_adapter_count"]),
                "unregistered_adapter_count": int(static_summary["unregistered_adapter_count"]),
                "unclassified_adapter_classes": list(static_summary["unclassified_adapter_classes"]),
            },
            "behavioral": behavioral_summary,
        },
        "metrics": metrics,
        "qualitative_review_items": _qualitative_items_for_profile(normalized_policy, selected),
        "limitations": limitations,
        "claims": {
            "solid_compliance_claimed": False,
            "solid_compliance_percentage": None,
            "claim_scope": "static-policy-and-ratchet-only",
            "note": "No SOLID compliance percentage is computed or claimed; qualitative review items remain REVIEW_REQUIRED and static checks prove only configured policy properties.",
        },
    }
    return receipt


validate_repository = check_repository


def receipt_to_json(receipt: Mapping[str, Any]) -> str:
    return json.dumps(receipt, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _print_receipt_text(receipt: Mapping[str, Any]) -> None:
    print(
        f"{receipt.get('schema')} status={receipt.get('status')} profile={receipt.get('profile')} "
        f"source_sha={receipt.get('source_sha')}"
    )
    comparison = receipt.get("baseline_comparison", {})
    print(
        f"findings={len(receipt.get('findings', []))} new_errors={comparison.get('new_violation_count', 0)} "
        f"baselined={comparison.get('unchanged_violation_count', 0)} "
        f"resolved={comparison.get('resolved_violation_count', 0)} ratchet_ok={comparison.get('ratchet_ok')}"
    )
    for finding in receipt.get("findings", []):
        location = finding.get("path", ".")
        if "line" in finding:
            location += f":{finding['line']}"
        print(
            f"{finding.get('severity', 'error').upper()} {finding.get('rule')} "
            f"[{finding.get('principle')}] {location} ({finding.get('baseline_status')}): "
            f"{finding.get('message')}"
        )
    for check in receipt.get("checks", []):
        print(f"check {check.get('id')}: {check.get('status')} - {check.get('detail')}")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.solid_governance",
        description="Read-only SOLID and hexagonal architecture governance validator.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    check = subparsers.add_parser("check", help="Validate a repository against a SOLID policy profile.")
    check.add_argument("--root", default=".", help="repository root (default: .)")
    check.add_argument("--policy", default=DEFAULT_POLICY, help="SOLID policy JSON path")
    check.add_argument("--profile", default=None, help="policy profile name (default: policy default)")
    check.add_argument("--baseline", default=None, help="optional adoption baseline JSON path")
    check.add_argument("--baseline-sha", default=None, help="optional 40-hex baseline Git SHA")
    check.add_argument("--no-embedded-baseline", action="store_true", help="ignore policy-embedded baseline")
    check.add_argument("--module-policy", default=None, help="optional module_architecture boundary policy JSON")
    check.add_argument("--module-baseline", default=None, help="optional module_architecture dependency baseline JSON")
    check.add_argument("--ignore-policy-digest", action="store_true", help="review-only: ignore adoption policy digest drift")
    check.add_argument("--observed-at", default=None, help="UTC ISO-8601 timestamp override")
    check.add_argument("--evidence-ref", default=None, help="symbolic evidence reference")
    check.add_argument("--format", choices=("json", "text"), default="json")
    check.add_argument("--out", type=Path, default=None, help="optional explicit path to write receipt JSON")
    check.add_argument("--json", action="store_true", help="JSON output (default; kept for consistency)")

    validate_policy_parser = subparsers.add_parser(
        "validate-policy", help="Validate a SOLID policy JSON document."
    )
    validate_policy_parser.add_argument("--policy", default=DEFAULT_POLICY)
    validate_policy_parser.add_argument("--profile", default=None)
    validate_policy_parser.add_argument("--format", choices=("json", "text"), default="json")

    baseline = subparsers.add_parser("baseline", help="Measure and print an adoption baseline JSON.")
    baseline.add_argument("--root", default=".")
    baseline.add_argument("--policy", default=DEFAULT_POLICY)
    baseline.add_argument("--profile", default=None)
    baseline.add_argument("--observed-at", default=None)
    baseline.add_argument("--evidence-ref", default=None)
    baseline.add_argument("--out", type=Path, default=None, help="optional explicit baseline output path")

    profiles = subparsers.add_parser("list-profiles", help="List supported SOLID profiles.")
    profiles.add_argument("--policy", default=DEFAULT_POLICY)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if args.command == "list-profiles":
            policy = load_policy(args.policy)
            payload = {
                "schema": SCHEMA_POLICY,
                "default_profile": policy["default_profile"],
                "profiles": list(PROFILES),
            }
            print(json.dumps(payload, indent=2, sort_keys=True))
            return 0
        if args.command == "validate-policy":
            policy = load_policy(args.policy)
            selected = args.profile or policy["default_profile"]
            if selected not in policy["profiles"]:
                raise PolicyError(f"unknown profile {selected!r}")
            payload = {
                "schema": SCHEMA_POLICY,
                "valid": True,
                "policy_id": policy["policy_id"],
                "default_profile": policy["default_profile"],
                "profile": selected,
                "profiles": list(PROFILES),
                "policy_digest_sha256": policy_digest(policy),
                "solid_compliance_percentage": None,
                "principles": [item["id"] for item in policy["principles"]],
                "deterministic_rule_count": sum(
                    len(profile["deterministic_rules"]) for profile in policy["profiles"].values()
                ),
                "qualitative_review_item_count": len(policy["qualitative_review_items"]),
                "embedded_adoption_baseline": policy.get("adoption_baseline") is not None,
            }
            if args.format == "text":
                print(
                    f"VALID policy={payload['policy_id']} default={payload['default_profile']} "
                    f"profiles={','.join(payload['profiles'])} digest={payload['policy_digest_sha256']}"
                )
            else:
                print(json.dumps(payload, indent=2, sort_keys=True))
            return 0
        if args.command == "baseline":
            policy = load_policy(args.policy)
            selected = args.profile or policy["default_profile"]
            receipt = check_repository(
                args.root,
                policy,
                selected,
                observed_at=args.observed_at,
                evidence_ref=args.evidence_ref,
                use_embedded_baseline=False,
            )
            baseline_doc = build_adoption_baseline(
                policy,
                selected,
                receipt,
                observed_at=args.observed_at or receipt["observed_at"],
            )
            text = json.dumps(baseline_doc, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
            if args.out is not None:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(text, encoding="utf-8")
            print(text, end="")
            return 0
        if args.command == "check":
            policy = load_policy(args.policy)
            receipt = check_repository(
                args.root,
                policy,
                args.profile,
                observed_at=args.observed_at,
                baseline_sha=args.baseline_sha,
                evidence_ref=args.evidence_ref,
                adoption_baseline=args.baseline,
                use_embedded_baseline=not args.no_embedded_baseline,
                module_policy=args.module_policy,
                module_baseline=args.module_baseline,
                ignore_policy_digest=args.ignore_policy_digest,
            )
            text = receipt_to_json(receipt)
            if args.out is not None:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(text, encoding="utf-8")
            if args.format == "text":
                _print_receipt_text(receipt)
            else:
                print(text, end="")
            return 0 if receipt["status"] == "PASS" else 1
    except (SolidGovernanceError, ag.ArchitectureGovernanceError, ma.ModuleArchitectureError, OSError) as exc:
        error_payload = {
            "schema": SCHEMA_POLICY,
            "status": "ERROR",
            "error": type(exc).__name__,
            "message": _sanitize_text(str(exc)),
        }
        print(json.dumps(error_payload, sort_keys=True), file=sys.stderr)
        return 2
    except Exception as exc:  # pragma: no cover - defensive CLI error boundary
        error_payload = {
            "schema": SCHEMA_POLICY,
            "status": "ERROR",
            "error": type(exc).__name__,
            "message": _sanitize_text(str(exc)),
        }
        print(json.dumps(error_payload, sort_keys=True), file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
