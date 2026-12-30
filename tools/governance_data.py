"""Normalized governance telemetry read model (AlphaDev V4 AD-07-DATA).

Stdlib-only, read-only normalizer for generic governance validator receipts and
analytics/quality artifacts. Emits ``alphadev.governance-telemetry/1`` JSON
(contract: ``contracts/governance-telemetry.schema.json``). No database, network
or third-party dependency is used; no composite agent scoring/ranking is
computed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "alphadev.governance-telemetry/1"
QUALITY_SCHEMA = "alpha-wiki.engineering-quality.v1"
ANALYTICS_SCHEMA = "alphadev-analytics.snapshot/v1"

ENTITY_NAMES = (
    "canon_refs",
    "contract_refs",
    "contract_revisions",
    "contract_consumers",
    "architecture_checks",
    "schema_observations",
    "migration_checks",
    "coverage_reports",
    "governance_results",
    "evidence_refs",
)

VERIFICATION_STATUSES = (
    "PASS",
    "FAIL",
    "PARTIAL",
    "NOT_RUN",
    "UNKNOWN",
    "BLOCKED",
    "NOT_APPLICABLE",
)
EVIDENCE_STATUSES = ("VERIFIED", "PRESENT", "MISSING", "STALE", "UNKNOWN")
FRESHNESS_STATUSES = ("CURRENT", "STALE", "HISTORICAL", "UNKNOWN")

_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_SHA64_RE = re.compile(r"^[0-9a-f]{64}$")

_CREDENTIAL_PATTERNS = (
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}\b"), "[REDACTED]"),
    (re.compile(r"\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{8,}\b"), "[REDACTED]"),
    (re.compile(r"\bglpat-[A-Za-z0-9_-]{8,}\b"), "[REDACTED]"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/-]{12,}=*"), "Bearer [REDACTED]"),
)

_STATUS_MAP = {
    "PASS": "PASS",
    "PASSED": "PASS",
    "OK": "PASS",
    "SUCCESS": "PASS",
    "SUCCEEDED": "PASS",
    "VERIFIED": "PASS",
    "COMPLIANT": "PASS",
    "GREEN": "PASS",
    "ACCEPT": "PASS",
    "ACCEPTED": "PASS",
    "FAIL": "FAIL",
    "FAILED": "FAIL",
    "ERROR": "FAIL",
    "NON_COMPLIANT": "FAIL",
    "NONCOMPLIANT": "FAIL",
    "VIOLATION": "FAIL",
    "VIOLATIONS": "FAIL",
    "REJECT": "FAIL",
    "REJECTED": "FAIL",
    "REWORK": "FAIL",
    "RED": "FAIL",
    "PARTIAL": "PARTIAL",
    "PARTIALLY_COMPLIANT": "PARTIAL",
    "WARN": "PARTIAL",
    "WARNING": "PARTIAL",
    "WARNINGS": "PARTIAL",
    "NOT_RUN": "NOT_RUN",
    "NOTRUN": "NOT_RUN",
    "PENDING": "NOT_RUN",
    "SKIPPED": "NOT_RUN",
    "TODO": "NOT_RUN",
    "NOT_STARTED": "NOT_RUN",
    "BLOCKED": "BLOCKED",
    "NOT_APPLICABLE": "NOT_APPLICABLE",
    "NOTAPPLICABLE": "NOT_APPLICABLE",
    "N/A": "NOT_APPLICABLE",
    "NA": "NOT_APPLICABLE",
    "INSUFFICIENT_EVIDENCE": "UNKNOWN",
    "INSUFFICIENT": "UNKNOWN",
    "UNKNOWN": "UNKNOWN",
    "UNRESOLVED": "UNKNOWN",
    "UNVERIFIED": "UNKNOWN",
    "": "UNKNOWN",
}

_PROJECT_ALIASES = {
    "x2b": "X2B",
    "4prime": "4Prime",
    "4prime-app": "4Prime",
    "alpha-wiki": "Alpha-Wiki",
    "alpha-wiki-creator": "Alpha-Wiki",
    "ai-infra": "AI-Infra",
    "ai-infra-market": "AI-Infra",
}


# ---------------------------------------------------------------------------
# primitive helpers
# ---------------------------------------------------------------------------


def _sanitize(value: Any, limit: int = 400) -> str:
    text = re.sub(r"\s+", " ", str(value if value is not None else "")).strip()
    for pattern, replacement in _CREDENTIAL_PATTERNS:
        text = pattern.sub(replacement, text)
    if limit and len(text) > limit:
        text = text[: max(0, limit - 1)] + "…"
    return text


def _first_text(*values: Any) -> str | None:
    for value in values:
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, str):
            text = value.strip()
            if text:
                return text
        elif isinstance(value, (int, float)):
            text = str(value)
            if text:
                return text
    return None


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer() and value >= 0:
            return int(value)
        return None
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"\d+", text):
            return int(text)
    return None


def _float_or_none(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        if isinstance(value, str):
            text = value.strip().rstrip("%").strip()
            if not text:
                return None
            parsed = float(text)
        else:
            parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed):
        return None
    return parsed


def _bool_or_none(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"true", "yes", "y", "1", "on"}:
            return True
        if text in {"false", "no", "n", "0", "off"}:
            return False
    return None


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        numeric = float(value)
        if numeric <= 0:
            return None
        if numeric > 1e11:
            numeric /= 1000.0
        try:
            return datetime.fromtimestamp(numeric, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    text = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.fromisoformat(text + "T00:00:00+00:00")
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _normalize_iso(value: Any) -> str | None:
    parsed = _parse_dt(value)
    if parsed is None:
        return None
    return parsed.strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean_sha(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if _SHA40_RE.match(text):
        return text
    return None


def _sha_or_unknown(value: Any) -> str:
    return _clean_sha(value) or "UNKNOWN"


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _canonical_digest(data: Any) -> str:
    payload = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _sha256_value(value: Any) -> str | None:
    if isinstance(value, str) and _SHA64_RE.match(value.strip().lower()):
        return value.strip().lower()
    return None


def _first_key_value(container: Any, keys: Iterable[str]) -> tuple[str | None, Any]:
    if not isinstance(container, dict):
        return None, None
    for key in keys:
        if key in container and container[key] is not None:
            return key, container[key]
    return None, None


def _normalize_project(value: Any) -> str | None:
    if isinstance(value, dict):
        value = value.get("id") or value.get("key") or value.get("name") or value.get("project_id")
    text = _first_text(value)
    if not text:
        return None
    low = text.strip().lower()
    if low in _PROJECT_ALIASES:
        return _PROJECT_ALIASES[low]
    return _sanitize(text, 120)


def _extract_project(data: dict[str, Any]) -> str | None:
    for key in ("project_id", "projectId", "project"):
        if key in data:
            normalized = _normalize_project(data.get(key))
            if normalized:
                return normalized
    for key in ("repository", "repo"):
        value = data.get(key)
        if isinstance(value, dict):
            normalized = _normalize_project(value.get("project") or value.get("project_id"))
            if normalized:
                return normalized
    return None


def _extract_project_ids(data: dict[str, Any]) -> list[str]:
    result: list[str] = []
    for key in ("project_id", "projectId", "project", "projects", "project_ids"):
        if key not in data:
            continue
        value = data[key]
        values = value if isinstance(value, list) else [value]
        for item in values:
            normalized = _normalize_project(item)
            if normalized and normalized not in result:
                result.append(normalized)
    return result


def _extract_observed_at(data: dict[str, Any]) -> str | None:
    keys = (
        "observed_at_utc",
        "observed_at",
        "recorded_at_utc",
        "recorded_at",
        "generated_at_utc",
        "generated_at",
        "checked_at_utc",
        "checked_at",
        "created_at_utc",
        "created_at",
        "timestamp_utc",
        "timestamp",
        "date_utc",
        "date",
    )
    for key in keys:
        if key in data:
            normalized = _normalize_iso(data.get(key))
            if normalized:
                return normalized
    for meta_key in ("metadata", "meta"):
        meta = data.get(meta_key)
        if isinstance(meta, dict):
            for key in ("observed_at_utc", "observed_at", "generated_at_utc", "timestamp"):
                if key in meta:
                    normalized = _normalize_iso(meta.get(key))
                    if normalized:
                        return normalized
    return None


def _extract_source_sha(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    for key in (
        "source_sha",
        "source_commit_sha",
        "commit_sha",
        "git_commit_sha",
        "git_sha",
        "head_sha",
        "commit",
        "sha",
    ):
        if key in data:
            cleaned = _clean_sha(data.get(key))
            if cleaned:
                return cleaned
    for nested_key in ("source", "git", "repository", "repo", "snapshot"):
        nested = data.get(nested_key)
        if isinstance(nested, dict):
            for key in ("commit_sha", "sha", "head_sha", "git_sha", "commit"):
                if key in nested:
                    cleaned = _clean_sha(nested.get(key))
                    if cleaned:
                        return cleaned
    return None


def _extract_candidate_sha(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    for key in ("candidate_sha", "candidate_commit_sha", "candidate_head_sha"):
        if key in data:
            cleaned = _clean_sha(data.get(key))
            if cleaned:
                return cleaned
    for nested_key in ("candidate", "candidate_commit", "change"):
        nested = data.get(nested_key)
        if isinstance(nested, dict):
            for key in ("sha", "commit_sha", "head_sha"):
                if key in nested:
                    cleaned = _clean_sha(nested.get(key))
                    if cleaned:
                        return cleaned
    return None


def _verification_status(value: Any, default: str = "UNKNOWN") -> str:
    if isinstance(value, bool):
        return "PASS" if value else "FAIL"
    text = _first_text(value)
    if not text:
        return default
    key = re.sub(r"[^A-Za-z0-9]+", "_", text.strip()).strip("_").upper()
    if key in _STATUS_MAP:
        return _STATUS_MAP[key]
    for candidate, mapped in _STATUS_MAP.items():
        if candidate and key.startswith(candidate + "_"):
            return mapped
    return default


def _verification_for(item: Any, artifact: Any, default: str = "UNKNOWN") -> str:
    for container in (item, artifact):
        if not isinstance(container, dict):
            continue
        for key in ("verification_status", "status", "result", "verdict", "outcome", "gate_status"):
            if key in container and container[key] is not None:
                mapped = _verification_status(container.get(key), default="")
                if mapped:
                    return mapped
    return default


def _is_historical(data: dict[str, Any]) -> bool:
    for key in ("historical", "is_historical", "archived_report"):
        if data.get(key) is True:
            return True
    for key in ("report_type", "scope", "lifecycle", "freshness", "status", "artifact_type", "kind"):
        value = data.get(key)
        if isinstance(value, str) and "historical" in value.lower():
            return True
    if data.get("current") is False:
        return True
    return False


def _as_items(value: Any, key_hint: str | None = None) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return list(value)
    if isinstance(value, dict):
        single_keys = {
            "id",
            "name",
            "path",
            "file",
            "status",
            "covered",
            "total",
            "metric",
            "gate",
            "contract_id",
            "canon_id",
            "migration_id",
            "rule",
            "findings",
            "violations",
            "scope",
            "drift",
            "observation_scope",
            "version",
        }
        if any(k in value for k in single_keys):
            return [value]
        if all(isinstance(v, dict) for v in value.values()) and value:
            items: list[dict[str, Any]] = []
            for key in sorted(value):
                entry = dict(value[key])
                if not any(k in entry for k in ("id", "name", "path", "contract_id", "canon_id", "migration_id", "gate")):
                    entry["id"] = key
                items.append(entry)
            return items
        if key_hint and value:
            return [value]
        return [value]
    return []


def _collect_items(data: dict[str, Any], keys: Iterable[str]) -> list[Any]:
    items: list[Any] = []
    for key in keys:
        if key in data:
            items.extend(_as_items(data.get(key), key))
    return items


def _infer_ref_kind(reference: str) -> str:
    low = reference.lower()
    if _SHA64_RE.match(low):
        return "HASH"
    if "://" in reference or reference.startswith(("git:", "mailto:")):
        return "URI"
    if "receipt" in low:
        return "RECEIPT"
    if "/" in reference or "\\" in reference or re.search(r"\.[A-Za-z0-9]{1,8}$", reference):
        return "FILE"
    return "OTHER"


def _map_evidence_status(value: Any) -> tuple[str, bool]:
    if value is None:
        return "PRESENT", False
    text = _first_text(value)
    if not text:
        return "PRESENT", False
    key = re.sub(r"[^A-Za-z0-9]+", "_", text.strip()).strip("_").upper()
    if key in EVIDENCE_STATUSES:
        return key, True
    if key in {"OK", "PASS", "PASSED"}:
        return "VERIFIED", True
    if key in {"FAIL", "FAILED", "ERROR", "ABSENT"}:
        return "MISSING", True
    if key in {"EXPIRED"}:
        return "STALE", True
    return "UNKNOWN", True


def _evidence_from_value(value: Any) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    if value is None:
        return refs
    if isinstance(value, str):
        reference = _sanitize(value, 700)
        if reference:
            refs.append(
                {
                    "reference": reference,
                    "evidence_kind": _infer_ref_kind(reference),
                    "sha256": None,
                    "status": "PRESENT",
                    "status_explicit": False,
                }
            )
        return refs
    if isinstance(value, list):
        for item in value:
            refs.extend(_evidence_from_value(item))
        return refs
    if isinstance(value, dict):
        reference = _first_text(
            value.get("reference"),
            value.get("ref"),
            value.get("path"),
            value.get("uri"),
            value.get("url"),
            value.get("evidence_ref"),
            value.get("file"),
        )
        if reference:
            reference = _sanitize(reference, 700)
            status, explicit = _map_evidence_status(value.get("status"))
            refs.append(
                {
                    "reference": reference,
                    "evidence_kind": _first_text(value.get("kind"), value.get("type"))
                    or _infer_ref_kind(reference),
                    "sha256": _sha256_value(value.get("sha256") or value.get("digest")),
                    "status": status,
                    "status_explicit": explicit,
                }
            )
        for key in ("evidence", "evidence_refs", "items"):
            if key in value:
                refs.extend(_evidence_from_value(value.get(key)))
    return refs


def _collect_evidence_refs(container: Any) -> list[dict[str, Any]]:
    if not isinstance(container, dict):
        return []
    refs: list[dict[str, Any]] = []
    for key in ("evidence_ref", "evidence_refs", "evidence", "evidence_path", "evidence_uri", "evidence_reference"):
        if key in container:
            refs.extend(_evidence_from_value(container.get(key)))
    return refs


def _dedupe_refs(refs: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    ordered: list[dict[str, Any]] = []
    for ref in refs:
        reference = ref.get("reference")
        if not reference:
            continue
        existing = seen.get(reference)
        if existing is None:
            copy = dict(ref)
            seen[reference] = copy
            ordered.append(copy)
        else:
            if ref.get("status_explicit") and not existing.get("status_explicit"):
                existing["status"] = ref.get("status", existing.get("status"))
                existing["status_explicit"] = True
            if ref.get("sha256") and not existing.get("sha256"):
                existing["sha256"] = ref.get("sha256")
    return ordered


def _normalize_resource_usage(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    allowed = {
        "wall_seconds",
        "setup_overhead_seconds",
        "duration_seconds",
        "uncached_input_tokens",
        "input_tokens",
        "output_tokens",
        "reasoning_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "total_tokens",
        "tool_calls",
        "provider_cost_usd",
        "provider_cost_status",
        "cost_usd",
        "cost_currency",
        "cost_status",
        "message_count",
        "turn_count",
        "retry_count",
        "attempts",
        "cpu_seconds",
        "memory_bytes",
        "network_bytes",
        "storage_bytes",
        "gpu_seconds",
        "session_count",
        "run_count",
        "model_calls",
        "api_calls",
    }
    result: dict[str, Any] = {}
    for key in sorted(value):
        if key not in allowed:
            continue
        raw = value[key]
        if raw is None or isinstance(raw, (bool, int, float)):
            if isinstance(raw, float) and not math.isfinite(raw):
                continue
            result[key] = raw
        elif isinstance(raw, str):
            result[key] = _sanitize(raw, 200)
    return result if result else None


def _normalize_quality_metrics(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    metrics: dict[str, Any] = {}
    for key in sorted(value):
        raw = value[key]
        if not isinstance(raw, dict):
            continue
        item: dict[str, Any] = {}
        for field in ("status", "value", "unit", "rationale"):
            if field in raw:
                field_value = raw.get(field)
                if isinstance(field_value, str):
                    item[field] = _sanitize(field_value, 300)
                elif field_value is None or isinstance(field_value, (bool, int, float)):
                    if isinstance(field_value, float) and not math.isfinite(field_value):
                        item[field] = None
                    else:
                        item[field] = field_value
        evidence = raw.get("evidence")
        if isinstance(evidence, list):
            item["evidence"] = [
                _sanitize(ref, 300) for ref in evidence if isinstance(ref, (str, int, float))
            ][:100]
        if item:
            metrics[str(key)] = item
    return metrics or None


def _empty_signals() -> dict[str, Any]:
    return {
        "quality_metrics": None,
        "quality_verdict": None,
        "resource_verdict": None,
        "overall_verdict": None,
        "first_pass": None,
        "rework_iterations": None,
        "context_retention": None,
        "accepted": None,
        "resource_usage": None,
        "governance_compliance": None,
    }


def _extract_signals(container: Any) -> dict[str, Any]:
    signals = _empty_signals()
    if not isinstance(container, dict):
        return signals
    signals["quality_metrics"] = _normalize_quality_metrics(
        container.get("quality_metrics") or container.get("metrics")
    )
    signals["quality_verdict"] = _first_text(container.get("quality_verdict"))
    signals["resource_verdict"] = _first_text(container.get("resource_verdict"))
    signals["overall_verdict"] = _first_text(
        container.get("overall_verdict"), container.get("verdict")
    )
    for key in ("first_pass", "first_pass_acceptance", "first_pass_accepted", "is_first_pass"):
        if key in container:
            parsed = _bool_or_none(container.get(key))
            if parsed is not None:
                signals["first_pass"] = parsed
                break
    for key in ("rework_iterations", "rework_count", "iterations", "iteration_count", "rework_cycles"):
        if key in container:
            parsed = _int_or_none(container.get(key))
            if parsed is not None:
                signals["rework_iterations"] = parsed
                break
    for key in ("context_retention", "context_retention_rate", "context_retention_value"):
        if key in container:
            raw = container.get(key)
            if isinstance(raw, bool) or raw is None:
                break
            if isinstance(raw, (int, float)) and math.isfinite(float(raw)):
                signals["context_retention"] = raw
                break
            if isinstance(raw, str) and raw.strip():
                signals["context_retention"] = _sanitize(raw, 120)
                break
    for key in ("accepted", "task_accepted", "is_accepted"):
        if key in container:
            parsed = _bool_or_none(container.get(key))
            if parsed is not None:
                signals["accepted"] = parsed
                break
    for key in ("resource_usage", "resource_metrics", "resources", "usage"):
        if key in container:
            usage = _normalize_resource_usage(container.get(key))
            if usage:
                signals["resource_usage"] = usage
                break
    for key in ("governance_compliance", "compliance", "compliance_rate"):
        if key in container:
            raw = container.get(key)
            if isinstance(raw, bool) or raw is None:
                break
            if isinstance(raw, (int, float)) and math.isfinite(float(raw)):
                signals["governance_compliance"] = raw
                break
            if isinstance(raw, str) and raw.strip():
                signals["governance_compliance"] = _sanitize(raw, 120)
                break
    return signals


def _normalize_findings(items: Any) -> list[dict[str, Any]] | None:
    if items is None:
        return None
    values = items if isinstance(items, list) else [items]
    findings: list[dict[str, Any]] = []
    for index, raw in enumerate(values):
        if isinstance(raw, str):
            findings.append(
                {
                    "rule": None,
                    "severity": "UNKNOWN",
                    "message": _sanitize(raw, 500),
                    "path": None,
                    "line": None,
                }
            )
            continue
        if not isinstance(raw, dict):
            continue
        severity = _first_text(raw.get("severity"), raw.get("level"), raw.get("priority"))
        sev_key = (severity or "").strip().upper()
        if sev_key in {"ERROR", "CRITICAL", "HIGH", "BLOCKER", "SEVERE", "FATAL"}:
            norm_sev = "ERROR"
        elif sev_key in {"WARNING", "WARN", "MEDIUM", "MODERATE"}:
            norm_sev = "WARNING"
        elif sev_key in {"INFO", "NOTICE", "LOW", "MINOR"}:
            norm_sev = "INFO"
        else:
            norm_sev = "UNKNOWN"
        message = _first_text(
            raw.get("message"),
            raw.get("description"),
            raw.get("detail"),
            raw.get("text"),
            raw.get("violation"),
            raw.get("finding"),
        )
        rule = _first_text(raw.get("rule"), raw.get("check"), raw.get("code"), raw.get("id"), raw.get("type"))
        path = _first_text(raw.get("path"), raw.get("file"), raw.get("location"), raw.get("source_path"))
        line = _int_or_none(raw.get("line") if "line" in raw else raw.get("line_number"))
        findings.append(
            {
                "rule": _sanitize(rule, 200) if rule else None,
                "severity": norm_sev,
                "message": _sanitize(message if message else f"finding-{index}", 500),
                "path": _sanitize(path, 400) if path else None,
                "line": line,
            }
        )
    return findings


def _normalize_gate_map(value: Any) -> dict[str, str | None] | None:
    if not isinstance(value, dict):
        return None
    result: dict[str, str | None] = {}
    for key in sorted(value):
        raw = value[key]
        if isinstance(raw, dict):
            raw = raw.get("status") or raw.get("result") or raw.get("verdict")
        result[str(key)] = _first_text(raw)
    return result


def _combine_statuses(statuses: Iterable[str]) -> str:
    values = list(statuses)
    if not values:
        return "UNKNOWN"
    if "FAIL" in values:
        return "FAIL"
    if "BLOCKED" in values:
        return "BLOCKED"
    if "PARTIAL" in values:
        return "PARTIAL"
    if "NOT_RUN" in values:
        return "NOT_RUN"
    if all(v == "PASS" for v in values):
        return "PASS"
    if all(v == "NOT_APPLICABLE" for v in values):
        return "NOT_APPLICABLE"
    return "UNKNOWN"


# ---------------------------------------------------------------------------
# normalizer
# ---------------------------------------------------------------------------


class _Normalizer:
    def __init__(
        self,
        *,
        as_of: str | None,
        target_candidate_sha: str | None,
        max_age_seconds: int,
    ) -> None:
        self.as_of = _normalize_iso(as_of) if as_of else None
        self.target_candidate_sha = _clean_sha(target_candidate_sha) if target_candidate_sha else None
        self.max_age_seconds = max(0, int(max_age_seconds))
        self.records: dict[str, dict[str, dict[str, Any]]] = {name: {} for name in ENTITY_NAMES}
        self.lineage: dict[tuple[str, ...], dict[str, Any]] = {}
        self.evidence_registry: dict[str, dict[str, Any]] = {}
        self.sources: list[dict[str, Any]] = []
        self.load_issues: list[dict[str, Any]] = []
        self.duplicate_artifacts_skipped = 0
        self.duplicate_records_deduped = 0
        self.domains: set[str] = set()

    def add_issue(
        self,
        code: str,
        severity: str,
        message: str,
        *,
        source_id: str | None = None,
        source_path: str | None = None,
        record_id: str | None = None,
        evidence_ref: str | None = None,
    ) -> None:
        self.load_issues.append(
            {
                "code": code,
                "severity": severity,
                "message": _sanitize(message, 500),
                "source_id": source_id,
                "source_path": source_path,
                "record_id": record_id,
                "evidence_ref": evidence_ref,
            }
        )

    def _put_record(self, entity: str, record: dict[str, Any]) -> None:
        record_id = record["record_id"]
        existing = self.records[entity].get(record_id)
        if existing is None:
            self.records[entity][record_id] = record
            return
        self.duplicate_records_deduped += 1
        new_key = (
            record.get("observed_at") or "",
            record.get("provenance", {}).get("content_digest") or "",
            record.get("source_id") or "",
        )
        old_key = (
            existing.get("observed_at") or "",
            existing.get("provenance", {}).get("content_digest") or "",
            existing.get("source_id") or "",
        )
        # Prefer newer observation; tie-break deterministically on digest/source id.
        if new_key[0] > old_key[0] or (new_key[0] == old_key[0] and new_key[1:] < old_key[1:]):
            self.records[entity][record_id] = record

    def add_record(self, entity: str, ctx: dict[str, Any], record: dict[str, Any]) -> None:
        self._put_record(entity, record)
        ctx["record_refs"].add((entity, record["record_id"]))

    def add_lineage(
        self,
        *,
        subject_type: str,
        subject_id: str,
        target_type: str,
        target: str,
        status: str,
        source_sha: str,
        git_path: str | None,
        project_id: str,
        source_id: str,
        evidence_ref: str | None,
    ) -> None:
        entry = {
            "subject_type": subject_type,
            "subject_id": subject_id,
            "target_type": target_type,
            "target": target,
            "status": status,
            "source_sha": source_sha,
            "git_path": git_path,
            "project_id": project_id,
            "source_id": source_id,
            "evidence_ref": evidence_ref,
        }
        key = (
            subject_type,
            subject_id,
            target_type,
            target,
            status,
            source_id,
            project_id,
            source_sha,
            git_path or "",
        )
        self.lineage[key] = entry

    def _freshness(
        self,
        observed_at: str,
        max_age_seconds: int,
        historical: bool,
    ) -> tuple[dict[str, Any], str | None]:
        obs_dt = _parse_dt(observed_at)
        as_of_dt = _parse_dt(self.as_of) if self.as_of else None
        age: int | None = None
        if obs_dt is not None and as_of_dt is not None:
            delta = (as_of_dt - obs_dt).total_seconds()
            if delta >= 0:
                age = int(delta)
        if historical:
            return (
                {
                    "status": "HISTORICAL",
                    "as_of": self.as_of,
                    "observed_at": observed_at,
                    "age_seconds": age,
                    "max_age_seconds": max_age_seconds,
                    "reason": "artifact marked historical",
                },
                None,
            )
        if as_of_dt is None:
            return (
                {
                    "status": "UNKNOWN",
                    "as_of": self.as_of,
                    "observed_at": observed_at,
                    "age_seconds": None,
                    "max_age_seconds": max_age_seconds,
                    "reason": "as_of unavailable",
                },
                None,
            )
        if obs_dt is None:
            return (
                {
                    "status": "UNKNOWN",
                    "as_of": self.as_of,
                    "observed_at": observed_at,
                    "age_seconds": None,
                    "max_age_seconds": max_age_seconds,
                    "reason": "observed_at unavailable",
                },
                None,
            )
        delta = (as_of_dt - obs_dt).total_seconds()
        if delta < 0:
            return (
                {
                    "status": "UNKNOWN",
                    "as_of": self.as_of,
                    "observed_at": observed_at,
                    "age_seconds": None,
                    "max_age_seconds": max_age_seconds,
                    "reason": "observed_at after as_of",
                },
                "OBSERVED_AFTER_AS_OF",
            )
        if age is not None and age > max_age_seconds:
            return (
                {
                    "status": "STALE",
                    "as_of": self.as_of,
                    "observed_at": observed_at,
                    "age_seconds": age,
                    "max_age_seconds": max_age_seconds,
                    "reason": f"age {age}s exceeds max_age_seconds {max_age_seconds}",
                },
                None,
            )
        return (
            {
                "status": "CURRENT",
                "as_of": self.as_of,
                "observed_at": observed_at,
                "age_seconds": age,
                "max_age_seconds": max_age_seconds,
                "reason": None,
            },
            None,
        )

    def _envelope(
        self,
        ctx: dict[str, Any],
        *,
        record_id: str,
        item: Any = None,
        verification_status: str = "UNKNOWN",
        project_id: str | None = None,
        observed_at: str | None = None,
        source_sha: str | None = None,
        candidate_sha: str | None = None,
        historical: bool | None = None,
        max_age_seconds: int | None = None,
        git_commit_sha: str | None = None,
        git_path: str | None = None,
        extra_flags: Iterable[str] = (),
        evidence_refs_list: list[dict[str, Any]] | None = None,
        register_evidence: bool = True,
        evidence_status_override: str | None = None,
    ) -> dict[str, Any]:
        item_dict = item if isinstance(item, dict) else {}
        project = (
            _normalize_project(project_id)
            or _extract_project(item_dict)
            or ctx.get("project_id")
            or "UNKNOWN"
        )
        item_obs = _extract_observed_at(item_dict) if item_dict else None
        obs = _normalize_iso(observed_at) or item_obs or ctx.get("observed_at")
        if not obs:
            obs = ctx.get("observed_at") or self.as_of or "1970-01-01T00:00:00Z"
        item_source_sha = _extract_source_sha(item_dict)
        rec_source_sha = (
            item_source_sha
            or _clean_sha(source_sha)
            or ctx.get("source_sha")
            or "UNKNOWN"
        )
        item_candidate = _extract_candidate_sha(item_dict)
        rec_candidate = (
            item_candidate
            or _clean_sha(candidate_sha)
            or (item_source_sha if item_source_sha else None)
            or ctx.get("candidate_sha")
            or "UNKNOWN"
        )
        eff_historical = bool(
            (item_dict and _is_historical(item_dict)) or historical or ctx.get("historical")
        )
        if max_age_seconds is None:
            item_max_age = _int_or_none(item_dict.get("max_age_seconds")) if item_dict else None
            max_age_seconds = (
                item_max_age
                if item_max_age is not None
                else ctx.get("max_age_seconds", self.max_age_seconds)
            )
        eff_max_age = max(0, int(max_age_seconds))

        if evidence_refs_list is not None:
            refs = _dedupe_refs(evidence_refs_list)
        else:
            refs = _dedupe_refs(
                [*_collect_evidence_refs(item_dict), *ctx.get("evidence_refs", [])]
            )

        if register_evidence:
            for ref in refs:
                self._register_evidence_ref(
                    ctx,
                    ref,
                    project=project,
                    observed_at=obs,
                    source_sha=rec_source_sha,
                    candidate_sha=rec_candidate,
                    historical=eff_historical,
                    max_age_seconds=eff_max_age,
                    git_commit_sha=git_commit_sha,
                    git_path=git_path,
                )

        primary = refs[0] if refs else None
        evidence_ref = primary["reference"] if primary else None
        evidence_status = evidence_status_override or (primary["status"] if primary else "MISSING")
        if evidence_status not in EVIDENCE_STATUSES:
            evidence_status = "UNKNOWN"
        if evidence_ref is None:
            evidence_status = "MISSING"

        flags: set[str] = set(str(flag) for flag in extra_flags if flag)
        freshness, freshness_flag = self._freshness(obs, eff_max_age, eff_historical)
        if freshness_flag:
            flags.add(freshness_flag)
        if freshness["status"] == "STALE":
            flags.add("STALE")
        elif freshness["status"] == "HISTORICAL":
            flags.add("HISTORICAL")

        candidate_match: bool | None = None
        if self.target_candidate_sha:
            if rec_candidate == self.target_candidate_sha:
                candidate_match = True
            else:
                candidate_match = False
                if rec_candidate == "UNKNOWN":
                    flags.add("CANDIDATE_UNKNOWN")
                else:
                    flags.add("WRONG_CANDIDATE")
        if rec_source_sha == "UNKNOWN":
            flags.add("UNKNOWN_SOURCE_SHA")
        if evidence_status == "MISSING":
            flags.add("MISSING_EVIDENCE")

        current_pass_eligible = bool(
            verification_status == "PASS"
            and freshness["status"] == "CURRENT"
            and candidate_match is not False
            and evidence_status in ("VERIFIED", "PRESENT")
        )
        eff_git_sha = _sha_or_unknown(git_commit_sha or rec_source_sha)
        eff_git_path = _first_text(git_path)
        if not eff_git_path and item_dict:
            eff_git_path = _first_text(
                item_dict.get("git_path"),
                item_dict.get("path"),
                item_dict.get("file"),
                item_dict.get("source_path"),
            )
        if eff_git_path:
            eff_git_path = _sanitize(eff_git_path, 500)
        provenance = {
            "source_id": ctx["source_id"],
            "source_path": ctx["source_path"],
            "source_sha": rec_source_sha,
            "content_digest": ctx["content_digest"],
            "artifact_schema": ctx.get("artifact_schema"),
            "git_commit_sha": eff_git_sha,
            "git_path": eff_git_path,
        }
        return {
            "record_id": record_id,
            "project_id": project,
            "source_id": ctx["source_id"],
            "source_path": ctx["source_path"],
            "source_sha": rec_source_sha,
            "candidate_sha": rec_candidate,
            "candidate_match": candidate_match,
            "observed_at": obs,
            "evidence_ref": evidence_ref,
            "evidence_status": evidence_status,
            "evidence_refs": [ref["reference"] for ref in refs],
            "freshness": freshness,
            "verification_status": verification_status
            if verification_status in VERIFICATION_STATUSES
            else "UNKNOWN",
            "current_pass_eligible": current_pass_eligible,
            "flags": sorted(flags),
            "provenance": provenance,
        }

    def _register_evidence_ref(
        self,
        ctx: dict[str, Any],
        ref: dict[str, Any],
        *,
        project: str,
        observed_at: str,
        source_sha: str,
        candidate_sha: str,
        historical: bool,
        max_age_seconds: int,
        git_commit_sha: str | None,
        git_path: str | None,
    ) -> None:
        reference = ref.get("reference")
        if not reference:
            return
        existing = self.evidence_registry.get(reference)
        if existing is not None:
            if ref.get("status_explicit") and not existing.get("status_explicit"):
                existing["status"] = ref.get("status", existing.get("status"))
                existing["status_explicit"] = True
            return
        stored = dict(ref)
        self.evidence_registry[reference] = stored
        status = stored.get("status", "UNKNOWN")
        verification = {
            "VERIFIED": "PASS",
            "PRESENT": "PARTIAL",
            "MISSING": "FAIL",
            "STALE": "FAIL",
            "UNKNOWN": "UNKNOWN",
        }.get(status, "UNKNOWN")
        extra_flags: list[str] = []
        if status == "STALE":
            extra_flags.append("EVIDENCE_STALE")
        record_id = f"evidence:{reference}"
        base = self._envelope(
            ctx,
            record_id=record_id,
            item=None,
            verification_status=verification,
            project_id=project,
            observed_at=observed_at,
            source_sha=source_sha,
            candidate_sha=candidate_sha,
            historical=historical,
            max_age_seconds=max_age_seconds,
            git_commit_sha=git_commit_sha,
            git_path=git_path,
            extra_flags=extra_flags,
            evidence_refs_list=[stored],
            register_evidence=False,
        )
        base.update(
            {
                "kind": "evidence_ref",
                "reference": reference,
                "evidence_kind": _first_text(stored.get("evidence_kind"))
                or _infer_ref_kind(reference),
                "sha256": stored.get("sha256"),
                "status": status,
            }
        )
        self.add_record("evidence_refs", ctx, base)

    def make_record(
        self,
        ctx: dict[str, Any],
        *,
        entity: str,
        record_id: str,
        kind: str,
        verification_status: str,
        extra: dict[str, Any],
        item: Any = None,
        **envelope_kwargs: Any,
    ) -> dict[str, Any]:
        base = self._envelope(ctx, record_id=record_id, item=item, verification_status=verification_status, **envelope_kwargs)
        base["kind"] = kind
        base.update(extra)
        self.add_record(entity, ctx, base)
        return base


# ---------------------------------------------------------------------------
# extractors
# ---------------------------------------------------------------------------


def _extract_canons(norm: _Normalizer, ctx: dict[str, Any], data: dict[str, Any]) -> None:
    items = _collect_items(data, ("canons", "canon_refs", "canonical_documents", "canonical_docs"))
    if not items:
        return
    norm.domains.add("canons")
    for index, raw in enumerate(items):
        if isinstance(raw, str):
            item: dict[str, Any] = {"path": raw}
        elif isinstance(raw, dict):
            item = raw
        else:
            continue
        canon_id = _first_text(
            item.get("canon_id"),
            item.get("id"),
            item.get("path"),
            item.get("file"),
            item.get("slug"),
            item.get("name"),
        )
        if not canon_id:
            continue
        canon_id = _sanitize(canon_id, 500)
        path = _first_text(
            item.get("path"),
            item.get("file"),
            item.get("document_path"),
            canon_id if ("/" in canon_id or canon_id.endswith((".md", ".json", ".yaml", ".yml"))) else None,
        )
        raw_status = _first_text(item.get("status"), item.get("lifecycle"), item.get("state"))
        canon_status = "UNKNOWN"
        if raw_status:
            key = raw_status.strip().upper()
            if key in {"ACTIVE", "CURRENT", "OK", "PRESENT"}:
                canon_status = "ACTIVE"
            elif key in {"SUPERSEDED", "STALE", "ARCHIVED", "HISTORICAL"}:
                canon_status = "SUPERSEDED"
            elif key in {"MISSING", "ABSENT"}:
                canon_status = "MISSING"
        git_sha = _sha_or_unknown(
            _clean_sha(item.get("git_commit_sha"))
            or _clean_sha(item.get("commit_sha"))
            or _extract_source_sha(item)
            or ctx.get("source_sha")
        )
        git_path = _first_text(item.get("git_path"), path)
        record_id = f"canon:{canon_id}"
        verification = _verification_for(item, data, default="UNKNOWN")
        record = norm.make_record(
            ctx,
            entity="canon_refs",
            record_id=record_id,
            kind="canon_ref",
            verification_status=verification,
            item=item,
            git_commit_sha=git_sha,
            git_path=git_path,
            extra={
                "canon_id": canon_id,
                "path": _sanitize(path, 500) if path else None,
                "title": _sanitize(_first_text(item.get("title"), item.get("name")), 300)
                if _first_text(item.get("title"), item.get("name"))
                else None,
                "version": _first_text(item.get("version"), item.get("revision")),
                "status": canon_status,
                "belongs_to": _first_text(item.get("belongs_to"), item.get("owner")),
                "sha256": _sha256_value(item.get("sha256")),
            },
        )
        resolved = git_sha != "UNKNOWN" and bool(git_path)
        if resolved:
            target = f"{git_sha}:{_sanitize(git_path, 500)}"
            norm.add_lineage(
                subject_type="canon_ref",
                subject_id=canon_id,
                target_type="git_source",
                target=target,
                status="RESOLVED",
                source_sha=git_sha,
                git_path=git_path,
                project_id=record["project_id"],
                source_id=ctx["source_id"],
                evidence_ref=record["evidence_ref"],
            )


def _contract_items(data: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for key in ("contracts", "contract_refs"):
        if key not in data:
            continue
        raw = data[key]
        if isinstance(raw, dict):
            if any(k in raw for k in ("contract_id", "id", "path", "name", "version", "status", "consumers", "revisions")):
                candidates = [raw]
            else:
                candidates = []
                for sub_key in sorted(raw):
                    sub = raw[sub_key]
                    if isinstance(sub, dict):
                        entry = dict(sub)
                        entry.setdefault("id", sub_key)
                        candidates.append(entry)
                    elif isinstance(sub, str):
                        candidates.append({"id": sub_key, "status": sub})
            items.extend(candidates)
        elif isinstance(raw, list):
            for entry in raw:
                if isinstance(entry, dict):
                    items.append(entry)
                elif isinstance(entry, str):
                    items.append({"id": entry})
    if "contract" in data:
        raw = data["contract"]
        if isinstance(raw, dict):
            items.append(raw)
    if not items:
        if any(k in data for k in ("contract_id", "contract_path")) or (
            "contract" in " ".join(hints_for(data)) and any(k in data for k in ("consumers", "version", "revisions"))
        ):
            items.append(data)
    return items


def hints_for(data: dict[str, Any]) -> list[str]:
    values: list[str] = []
    for key in ("schema", "artifact_schema", "schema_version", "kind", "type", "artifact_type", "validator"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            values.append(value.strip().lower())
    return values


def _extract_contracts(norm: _Normalizer, ctx: dict[str, Any], data: dict[str, Any]) -> None:
    items = _contract_items(data)
    top_revisions = _collect_items(data, ("contract_revisions", "revisions"))
    top_consumers = _collect_items(data, ("contract_consumers", "consumers"))
    if not items and not top_revisions and not top_consumers:
        return
    norm.domains.add("contracts")
    parent_contract_ids: list[str] = []
    for item in items:
        contract_id = _first_text(
            item.get("contract_id"),
            item.get("id"),
            item.get("path"),
            item.get("file"),
            item.get("slug"),
            item.get("name"),
        )
        if not contract_id:
            continue
        contract_id = _sanitize(contract_id, 500)
        parent_contract_ids.append(contract_id)
        contract_path = _first_text(
            item.get("contract_path"),
            item.get("path"),
            item.get("file"),
            item.get("source_file"),
        )
        git_sha = _sha_or_unknown(
            _clean_sha(item.get("git_commit_sha"))
            or _clean_sha(item.get("commit_sha"))
            or _extract_source_sha(item)
            or ctx.get("source_sha")
        )
        git_path = _first_text(item.get("git_path"), item.get("source_path"), contract_path)
        explicit_lineage = _first_text(item.get("lineage_status"))
        lineage_status = "UNRESOLVED"
        if explicit_lineage:
            upper = explicit_lineage.strip().upper()
            if upper in {"RESOLVED_TO_GIT", "RESOLVED"}:
                lineage_status = "RESOLVED_TO_GIT"
            elif upper in {"UNRESOLVED", "UNKNOWN"}:
                lineage_status = upper
        elif git_sha != "UNKNOWN" and git_path:
            lineage_status = "RESOLVED_TO_GIT"
        resolution_detail = _first_text(item.get("resolution_detail"))
        if lineage_status == "RESOLVED_TO_GIT":
            resolution_detail = resolution_detail or f"{git_sha}:{_sanitize(git_path or '', 500)}"
        else:
            resolution_detail = resolution_detail or "contract lineage has no resolvable git commit + path"
        extra_flags = [] if lineage_status == "RESOLVED_TO_GIT" else ["UNRESOLVED_LINEAGE"]
        verification = _verification_for(item, data, default="UNKNOWN")
        record = norm.make_record(
            ctx,
            entity="contract_refs",
            record_id=f"contract:{contract_id}",
            kind="contract_ref",
            verification_status=verification,
            item=item,
            git_commit_sha=git_sha,
            git_path=git_path,
            extra_flags=extra_flags,
            extra={
                "contract_id": contract_id,
                "name": _first_text(item.get("name"), item.get("title")),
                "version": _first_text(item.get("version"), item.get("revision")),
                "contract_path": _sanitize(contract_path, 500) if contract_path else None,
                "lineage_status": lineage_status,
                "git_commit_sha": git_sha,
                "git_path": _sanitize(git_path, 500) if git_path else None,
                "resolution_detail": _sanitize(resolution_detail, 500) if resolution_detail else None,
            },
        )
        resolved = lineage_status == "RESOLVED_TO_GIT"
        norm.add_lineage(
            subject_type="contract_ref",
            subject_id=contract_id,
            target_type="git_source" if resolved else "UNKNOWN",
            target=f"{git_sha}:{_sanitize(git_path or '', 500)}" if resolved else "UNKNOWN",
            status="RESOLVED" if resolved else ("UNKNOWN" if lineage_status == "UNKNOWN" else "UNRESOLVED"),
            source_sha=git_sha,
            git_path=git_path,
            project_id=record["project_id"],
            source_id=ctx["source_id"],
            evidence_ref=record["evidence_ref"],
        )

        nested_revisions = _as_items(item.get("revisions"), "revisions") + _as_items(
            item.get("history"), "history"
        )
        if not nested_revisions and any(
            key in item
            for key in (
                "version",
                "revision",
                "previous_version",
                "change_type",
                "breaking",
                "migration_required",
            )
        ):
            nested_revisions = [item]
        for rev_index, raw_rev in enumerate(nested_revisions):
            if not isinstance(raw_rev, dict):
                continue
            rev_id = _first_text(
                raw_rev.get("revision_id"),
                raw_rev.get("revision"),
                raw_rev.get("id"),
                raw_rev.get("version"),
                raw_rev.get("previous_version"),
                f"{contract_id}:{rev_index}",
            )
            rev_contract_id = _first_text(raw_rev.get("contract_id")) or contract_id
            rev_sha = _sha_or_unknown(
                _clean_sha(raw_rev.get("git_commit_sha"))
                or _clean_sha(raw_rev.get("commit_sha"))
                or _extract_source_sha(raw_rev)
                or git_sha
            )
            rev_path = _first_text(raw_rev.get("git_path"), raw_rev.get("path"), git_path)
            change_raw = _first_text(
                raw_rev.get("change_type"), raw_rev.get("change"), raw_rev.get("action")
            )
            change_type = "UNKNOWN"
            if change_raw:
                key = change_raw.strip().upper()
                if key in {"ADD", "ADDED", "NEW", "CREATE", "CREATED"}:
                    change_type = "ADDED"
                elif key in {"MODIFY", "MODIFIED", "UPDATE", "UPDATED", "CHANGED"}:
                    change_type = "MODIFIED"
                elif key in {"REMOVE", "REMOVED", "DELETE", "DELETED"}:
                    change_type = "REMOVED"
                elif key in {"UNCHANGED", "NOOP"}:
                    change_type = "UNCHANGED"
            rev_record = norm.make_record(
                ctx,
                entity="contract_revisions",
                record_id=f"contract_revision:{rev_contract_id}:{rev_id}",
                kind="contract_revision",
                verification_status=_verification_for(raw_rev, data, default=verification),
                item=raw_rev,
                git_commit_sha=rev_sha,
                git_path=rev_path,
                extra={
                    "contract_id": _sanitize(rev_contract_id, 500),
                    "revision_id": _sanitize(rev_id, 500),
                    "version": _first_text(raw_rev.get("version"), raw_rev.get("revision")),
                    "previous_version": _first_text(raw_rev.get("previous_version")),
                    "change_type": change_type,
                    "breaking": _bool_or_none(raw_rev.get("breaking")),
                    "migration_required": _bool_or_none(raw_rev.get("migration_required")),
                    "git_commit_sha": rev_sha,
                    "git_path": _sanitize(rev_path, 500) if rev_path else None,
                },
            )
            rev_resolved = rev_sha != "UNKNOWN" and bool(rev_path)
            norm.add_lineage(
                subject_type="contract_revision",
                subject_id=f"{rev_contract_id}:{rev_id}",
                target_type="git_source" if rev_resolved else "UNKNOWN",
                target=f"{rev_sha}:{_sanitize(rev_path or '', 500)}" if rev_resolved else "UNKNOWN",
                status="RESOLVED" if rev_resolved else "UNRESOLVED",
                source_sha=rev_sha,
                git_path=rev_path,
                project_id=rev_record["project_id"],
                source_id=ctx["source_id"],
                evidence_ref=rev_record["evidence_ref"],
            )

        nested_consumers = _as_items(item.get("consumers"), "consumers")
        for consumer_index, raw_consumer in enumerate(nested_consumers):
            _emit_consumer(norm, ctx, data, raw_consumer, contract_id, consumer_index, verification)

    for rev_index, raw_rev in enumerate(top_revisions):
        if not isinstance(raw_rev, dict):
            continue
        contract_id = _first_text(
            raw_rev.get("contract_id"), raw_rev.get("contract"), parent_contract_ids[0] if len(parent_contract_ids) == 1 else None
        )
        if not contract_id:
            continue
        contract_id = _sanitize(contract_id, 500)
        rev_id = _first_text(
            raw_rev.get("revision_id"),
            raw_rev.get("revision"),
            raw_rev.get("id"),
            raw_rev.get("version"),
            f"{contract_id}:{rev_index}",
        )
        rev_sha = _sha_or_unknown(
            _clean_sha(raw_rev.get("git_commit_sha"))
            or _clean_sha(raw_rev.get("commit_sha"))
            or _extract_source_sha(raw_rev)
            or ctx.get("source_sha")
        )
        rev_path = _first_text(raw_rev.get("git_path"), raw_rev.get("path"))
        change_raw = _first_text(
            raw_rev.get("change_type"), raw_rev.get("change"), raw_rev.get("action")
        )
        change_type = "UNKNOWN"
        if change_raw:
            key = change_raw.strip().upper()
            if key in {"ADD", "ADDED", "NEW", "CREATE", "CREATED"}:
                change_type = "ADDED"
            elif key in {"MODIFY", "MODIFIED", "UPDATE", "UPDATED", "CHANGED"}:
                change_type = "MODIFIED"
            elif key in {"REMOVE", "REMOVED", "DELETE", "DELETED"}:
                change_type = "REMOVED"
            elif key in {"UNCHANGED", "NOOP"}:
                change_type = "UNCHANGED"
        rev_record = norm.make_record(
            ctx,
            entity="contract_revisions",
            record_id=f"contract_revision:{contract_id}:{rev_id}",
            kind="contract_revision",
            verification_status=_verification_for(raw_rev, data, default="UNKNOWN"),
            item=raw_rev,
            git_commit_sha=rev_sha,
            git_path=rev_path,
            extra={
                "contract_id": contract_id,
                "revision_id": _sanitize(rev_id, 500),
                "version": _first_text(raw_rev.get("version"), raw_rev.get("revision")),
                "previous_version": _first_text(raw_rev.get("previous_version")),
                "change_type": change_type,
                "breaking": _bool_or_none(raw_rev.get("breaking")),
                "migration_required": _bool_or_none(raw_rev.get("migration_required")),
                "git_commit_sha": rev_sha,
                "git_path": _sanitize(rev_path, 500) if rev_path else None,
            },
        )
        rev_resolved = rev_sha != "UNKNOWN" and bool(rev_path)
        norm.add_lineage(
            subject_type="contract_revision",
            subject_id=f"{contract_id}:{rev_id}",
            target_type="git_source" if rev_resolved else "UNKNOWN",
            target=f"{rev_sha}:{_sanitize(rev_path or '', 500)}" if rev_resolved else "UNKNOWN",
            status="RESOLVED" if rev_resolved else "UNRESOLVED",
            source_sha=rev_sha,
            git_path=rev_path,
            project_id=rev_record["project_id"],
            source_id=ctx["source_id"],
            evidence_ref=rev_record["evidence_ref"],
        )

    for consumer_index, raw_consumer in enumerate(top_consumers):
        fallback_contract = (
            _first_text(data.get("contract_id"), parent_contract_ids[0] if len(parent_contract_ids) == 1 else None)
        )
        _emit_consumer(norm, ctx, data, raw_consumer, fallback_contract, consumer_index, "UNKNOWN")


def _emit_consumer(
    norm: _Normalizer,
    ctx: dict[str, Any],
    data: dict[str, Any],
    raw_consumer: Any,
    default_contract_id: str | None,
    index: int,
    default_verification: str,
) -> None:
    if isinstance(raw_consumer, str):
        consumer: dict[str, Any] = {"consumer_id": raw_consumer}
    elif isinstance(raw_consumer, dict):
        consumer = raw_consumer
    else:
        return
    contract_id = _first_text(consumer.get("contract_id"), consumer.get("contract"), default_contract_id)
    if not contract_id:
        return
    contract_id = _sanitize(contract_id, 500)
    consumer_id = _first_text(
        consumer.get("consumer_id"),
        consumer.get("id"),
        consumer.get("name"),
        consumer.get("path"),
        consumer.get("module"),
        consumer.get("file"),
        f"{contract_id}:consumer:{index}",
    )
    relation_raw = _first_text(consumer.get("relation"), consumer.get("relationship"))
    relation = "UNKNOWN"
    if relation_raw:
        key = relation_raw.strip().upper()
        if "IMPLEMENT" in key:
            relation = "IMPLEMENTS"
        elif "CONSUM" in key or "USE" in key or "DEPEND" in key:
            relation = "CONSUMES"
    consumer_path = _first_text(consumer.get("consumer_path"), consumer.get("path"), consumer.get("file"))
    norm.make_record(
        ctx,
        entity="contract_consumers",
        record_id=f"contract_consumer:{contract_id}:{consumer_id}",
        kind="contract_consumer",
        verification_status=_verification_for(consumer, data, default=default_verification),
        item=consumer,
        extra={
            "contract_id": contract_id,
            "consumer_id": _sanitize(consumer_id, 500),
            "consumer_path": _sanitize(consumer_path, 500) if consumer_path else None,
            "relation": relation,
            "declared": _bool_or_none(consumer.get("declared")),
            "reverse_link": _bool_or_none(
                consumer.get("reverse_link")
                if "reverse_link" in consumer
                else consumer.get("has_reverse")
            ),
        },
    )


def _extract_architecture(norm: _Normalizer, ctx: dict[str, Any], data: dict[str, Any]) -> None:
    hints = " ".join(hints_for(data))
    is_arch = "architecture" in hints
    has_explicit = "architecture_checks" in data or "architecture" in data
    has_checks = "checks" in data and is_arch
    has_findings = ("findings" in data or "violations" in data) and not _is_quality_receipt(data)
    if not (has_explicit or has_checks or has_findings or (is_arch and _verification_for(None, data, default="") != "")):
        return
    items: list[Any] = []
    if "architecture_checks" in data:
        items.extend(_as_items(data.get("architecture_checks"), "architecture_checks"))
    elif has_checks:
        items.extend(_as_items(data.get("checks"), "checks"))
    elif "architecture" in data:
        arch = data.get("architecture")
        if isinstance(arch, list):
            items.extend(arch)
        elif isinstance(arch, dict):
            if "checks" in arch or "findings" in arch or "violations" in arch:
                merged = dict(data)
                merged.update(arch)
                items.append(merged)
            else:
                items.append(arch)
    if not items:
        items.append(data)
    norm.domains.add("architecture")
    for index, raw in enumerate(items):
        if not isinstance(raw, dict):
            continue
        item = raw
        if item is not data and "findings" not in item and "violations" not in item:
            if "findings" in data or "violations" in data:
                item = dict(item)
                item.setdefault("findings", data.get("findings", data.get("violations")))
        findings_raw = None
        had_findings_key = False
        if "findings" in item:
            findings_raw = item.get("findings")
            had_findings_key = True
        elif "violations" in item:
            findings_raw = item.get("violations")
            had_findings_key = True
        findings = _normalize_findings(findings_raw) if had_findings_key else None
        check_id = _first_text(
            item.get("check_id"),
            item.get("id"),
            item.get("rule"),
            item.get("name"),
            f"{ctx['source_id']}:{ctx['content_digest'][:8]}:{index}",
        )
        check_id = _sanitize(check_id, 400)
        type_raw = _first_text(item.get("check_type"), item.get("category"), item.get("type"), item.get("kind"))
        check_type = "UNKNOWN"
        if type_raw:
            upper = type_raw.strip().upper().replace("-", "_").replace(" ", "_")
            mapping = {
                "LAYER_BOUNDARY": "LAYER_BOUNDARY",
                "LAYER": "LAYER_BOUNDARY",
                "DEPENDENCY_DIRECTION": "DEPENDENCY_DIRECTION",
                "DEPENDENCY": "DEPENDENCY_DIRECTION",
                "IMPORT_DIRECTION": "DEPENDENCY_DIRECTION",
                "FORBIDDEN_IMPORT": "FORBIDDEN_IMPORT",
                "IMPORT": "FORBIDDEN_IMPORT",
                "CONTRACT": "CONTRACT_BOUNDARY",
                "CONTRACT_BOUNDARY": "CONTRACT_BOUNDARY",
                "NAMING": "NAMING",
                "SCHEMA": "SCHEMA",
            }
            check_type = mapping.get(upper, "OTHER" if upper else "UNKNOWN")
        elif "architecture" in hints:
            check_type = "OTHER"
        severity_raw = _first_text(item.get("severity"), item.get("level"))
        severity = "UNKNOWN"
        if severity_raw:
            upper = severity_raw.strip().upper()
            if upper in {"ERROR", "CRITICAL", "HIGH", "BLOCKER"}:
                severity = "ERROR"
            elif upper in {"WARNING", "WARN", "MEDIUM"}:
                severity = "WARNING"
            elif upper in {"INFO", "LOW", "NOTICE"}:
                severity = "INFO"
        elif findings:
            if any(f["severity"] == "ERROR" for f in findings):
                severity = "ERROR"
            elif any(f["severity"] == "WARNING" for f in findings):
                severity = "WARNING"
            elif any(f["severity"] == "INFO" for f in findings):
                severity = "INFO"
        explicit_status = None
        for key in ("verification_status", "status", "result", "verdict", "outcome"):
            if key in item and item.get(key) is not None:
                explicit_status = item.get(key)
                break
        if explicit_status is None:
            for key in ("verification_status", "status", "result", "verdict", "outcome"):
                if key in data and data.get(key) is not None:
                    explicit_status = data.get(key)
                    break
        if explicit_status is not None:
            verification = _verification_status(explicit_status)
        elif findings is not None:
            if any(f["severity"] == "ERROR" for f in findings):
                verification = "FAIL"
            elif findings:
                verification = "PARTIAL"
            else:
                verification = "PASS"
        else:
            verification = "UNKNOWN"
        violations_count = None
        for key in ("violations_count", "violation_count", "findings_count", "issue_count"):
            if key in item:
                violations_count = _int_or_none(item.get(key))
                break
        if violations_count is None and had_findings_key and findings is not None:
            violations_count = len(findings)
        files_checked = None
        for key in ("files_checked", "files_scanned", "checked_files", "files"):
            if key in item and not isinstance(item.get(key), (list, dict)):
                files_checked = _int_or_none(item.get(key))
                break
        norm.make_record(
            ctx,
            entity="architecture_checks",
            record_id=f"architecture_check:{check_id}",
            kind="architecture_check",
            verification_status=verification,
            item=item,
            extra={
                "check_id": check_id,
                "check_type": check_type,
                "rule": _sanitize(_first_text(item.get("rule"), item.get("check"), item.get("name")), 300)
                if _first_text(item.get("rule"), item.get("check"), item.get("name"))
                else None,
                "subject": _sanitize(
                    _first_text(item.get("subject"), item.get("target"), item.get("module"), item.get("scope")),
                    300,
                )
                if _first_text(item.get("subject"), item.get("target"), item.get("module"), item.get("scope"))
                else None,
                "severity": severity,
                "findings": findings or [],
                "violations_count": violations_count,
                "files_checked": files_checked,
            },
        )


def _schema_payload_fingerprint(item: dict[str, Any]) -> str | None:
    for key in ("fingerprint", "hash", "sha256"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return _sanitize(value.strip().lower(), 128)
    for key in ("schema", "definition", "columns", "structure", "ddl", "fields", "tables"):
        if key in item and item.get(key) is not None:
            payload = item[key]
            if isinstance(payload, str):
                return _sha256_bytes(payload.encode("utf-8"))
            return _canonical_digest(payload)
    return None


def _scope_from_value(value: Any) -> str | None:
    text = _first_text(value)
    if not text:
        return None
    low = text.strip().lower()
    if "expected" in low or "intended" in low or "declared" in low:
        return "EXPECTED"
    if "reproduc" in low or "snapshot" in low or "fixture" in low or "migration" in low:
        return "REPRODUCED"
    if any(word in low for word in ("runtime", "actual", "current", "live", "drift", "observed")):
        return "RUNTIME"
    if "other" in low:
        return "OTHER"
    return None


def _drift_details(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        return [_sanitize(text, 500)] if text else []
    if isinstance(value, list):
        details: list[str] = []
        for item in value:
            if isinstance(item, str):
                details.append(_sanitize(item, 500))
            elif isinstance(item, dict):
                text = _first_text(
                    item.get("detail"),
                    item.get("message"),
                    item.get("difference"),
                    item.get("path"),
                    item.get("field"),
                )
                if text:
                    details.append(_sanitize(text, 500))
        return sorted(set(details))
    if isinstance(value, dict):
        details = []
        for key in sorted(value):
            details.append(_sanitize(f"{key}: {value[key]}", 500))
        return details
    return []


def _extract_schema_observations(norm: _Normalizer, ctx: dict[str, Any], data: dict[str, Any]) -> None:
    hints = " ".join(hints_for(data))
    keys_present = any(
        key in data
        for key in (
            "schema_observations",
            "observations",
            "schema_checks",
            "schema_drift",
            "drift_observations",
            "runtime_observations",
            "expected_schema",
            "reproduced_schema",
            "actual_schema",
            "runtime_schema",
            "current_schema",
            "live_schema",
            "schema_drift",
            "drift",
            "databases",
            "tables",
        )
    )
    database_hints = any(
        token in hints for token in ("database", "schema", "migration", "ddl", "postgres", "sql")
    )
    if not (keys_present or database_hints):
        return
    explicit_items = _collect_items(
        data,
        ("schema_observations", "observations", "schema_checks", "schema_drift", "drift_observations", "runtime_observations"),
    )
    if not explicit_items:
        for container_key in ("databases", "tables"):
            if container_key in data:
                raw = data.get(container_key)
                if isinstance(raw, list):
                    explicit_items.extend(x for x in raw if isinstance(x, dict))
                elif isinstance(raw, dict):
                    for sub_key in sorted(raw):
                        sub = raw[sub_key]
                        if isinstance(sub, dict):
                            entry = dict(sub)
                            entry.setdefault("subject", sub_key)
                            explicit_items.append(entry)
    items: list[tuple[str | None, dict[str, Any]]] = []
    for raw in explicit_items:
        if isinstance(raw, dict):
            items.append((None, raw))
    default_subject = _first_text(
        data.get("schema_name"),
        data.get("database"),
        data.get("table"),
        data.get("subject"),
        ctx["source_id"],
    )
    top_expected = data.get("expected_schema")
    if top_expected is not None:
        items.append(("EXPECTED", {"subject": default_subject, "schema": top_expected}))
    for key, scope in (
        ("reproduced_schema", "REPRODUCED"),
        ("migration_schema", "REPRODUCED"),
        ("actual_schema", "RUNTIME"),
        ("runtime_schema", "RUNTIME"),
        ("current_schema", "RUNTIME"),
        ("live_schema", "RUNTIME"),
        ("observed_schema", "RUNTIME"),
    ):
        if data.get(key) is not None:
            items.append(
                (
                    scope,
                    {
                        "subject": default_subject,
                        "schema": data.get(key),
                        "expected_fingerprint": _schema_payload_fingerprint({"schema": top_expected})
                        if top_expected is not None
                        else None,
                    },
                )
            )
    if isinstance(data.get("drift"), bool):
        items.append(
            (
                "RUNTIME",
                {
                    "subject": default_subject,
                    "drift": data.get("drift"),
                    "drift_details": data.get("drift_details") or data.get("differences"),
                    "expected_fingerprint": _schema_payload_fingerprint({"schema": top_expected})
                    if top_expected is not None
                    else None,
                },
            )
        )
    if not items:
        if database_hints:
            items.append((None, data))
    if not items:
        return
    norm.domains.add("schema")
    parent_expected_fp = (
        _schema_payload_fingerprint({"schema": top_expected})
        if top_expected is not None
        else _schema_payload_fingerprint(data)
    )

    expanded: list[tuple[str | None, dict[str, Any], int]] = []
    counter = 0
    for scope_hint, item in items:
        expected_payload = None
        if "expected_schema" in item:
            expected_payload = item.get("expected_schema")
        elif "expected" in item and not isinstance(item.get("expected"), bool):
            expected_payload = item.get("expected")
        runtime_payload = None
        for key in ("actual_schema", "runtime_schema", "current_schema", "live_schema", "actual"):
            if key in item and item.get(key) is not None:
                runtime_payload = item.get(key)
                break
        if expected_payload is not None and runtime_payload is not None:
            base_common = {k: v for k, v in item.items() if k not in ("expected", "expected_schema", "actual", "actual_schema", "runtime_schema", "current_schema", "live_schema")}
            exp_item = dict(base_common)
            exp_item["schema"] = expected_payload
            exp_item["observation_scope"] = "EXPECTED"
            expanded.append((scope_hint or "EXPECTED", exp_item, counter))
            counter += 1
            run_item = dict(base_common)
            run_item["schema"] = runtime_payload
            run_item["observation_scope"] = "RUNTIME"
            run_item["expected_schema"] = expected_payload
            expanded.append((scope_hint or "RUNTIME", run_item, counter))
            counter += 1
        else:
            single = dict(item)
            if expected_payload is not None and "schema" not in single:
                single["schema"] = expected_payload
            if runtime_payload is not None and "schema" not in single:
                single["schema"] = runtime_payload
            expanded.append((scope_hint, single, counter))
            counter += 1

    for scope_hint, item, index in expanded:
        scope = scope_hint
        for key in ("observation_scope", "scope", "mode", "observation_kind", "kind", "type"):
            if scope is None and key in item:
                scope = _scope_from_value(item.get(key))
        if scope is None:
            explicit = _file_scope(item)
            if explicit:
                scope = explicit
            elif any(
                key in item
                for key in (
                    "drift",
                    "drift_detected",
                    "runtime_drift",
                    "drift_status",
                    "matches_expected",
                    "actual",
                    "runtime",
                    "live",
                )
            ):
                scope = "RUNTIME"
            else:
                scope = "UNKNOWN"
        if scope not in {"EXPECTED", "REPRODUCED", "RUNTIME", "OTHER", "UNKNOWN"}:
            scope = "UNKNOWN"
        subject = _first_text(
            item.get("subject"),
            item.get("name"),
            item.get("table"),
            item.get("object"),
            item.get("schema_name"),
            item.get("target"),
            default_subject,
            "UNKNOWN",
        )
        subject = _sanitize(subject, 300)
        schema_name = _first_text(item.get("schema_name"), item.get("schema"), item.get("name"))
        if schema_name and len(schema_name) > 200:
            schema_name = None
        fingerprint = _schema_payload_fingerprint(item)
        expected_fp = _first_text(item.get("expected_fingerprint"))
        if expected_fp:
            expected_fp = _sanitize(expected_fp, 128)
        elif "expected_schema" in item and item.get("expected_schema") is not None:
            expected_fp = _schema_payload_fingerprint({"schema": item.get("expected_schema")})
        elif scope == "RUNTIME" and parent_expected_fp:
            expected_fp = parent_expected_fp
        if scope == "RUNTIME":
            explicit_drift = _first_text(item.get("drift_status"), item.get("drift"))
            drift_status = "UNKNOWN"
            if explicit_drift:
                upper = explicit_drift.strip().upper()
                if upper in {"MATCH", "NO_DRIFT", "CLEAN", "OK", "PASS", "FALSE"}:
                    drift_status = "MATCH"
                elif upper in {"DRIFT", "DRIFTED", "MISMATCH", "DIFF", "DIFFERENT", "TRUE", "FAIL"}:
                    drift_status = "DRIFT"
            else:
                bool_drift = None
                for key in ("drift_detected", "runtime_drift", "has_drift", "mismatch", "drifted"):
                    if key in item:
                        bool_drift = _bool_or_none(item.get(key))
                        if bool_drift is not None:
                            break
                if bool_drift is None:
                    for key in ("matches_expected", "match"):
                        if key in item:
                            parsed = _bool_or_none(item.get(key))
                            if parsed is not None:
                                bool_drift = not parsed
                                break
                if bool_drift is not None:
                    drift_status = "DRIFT" if bool_drift else "MATCH"
                elif expected_fp and fingerprint:
                    drift_status = "DRIFT" if expected_fp != fingerprint else "MATCH"
        else:
            drift_status = "NOT_APPLICABLE"
        details = _drift_details(
            item.get("drift_details")
            if "drift_details" in item
            else item.get("differences") if "differences" in item else item.get("drift")
        )
        explicit_status = None
        for key in ("verification_status", "status", "result", "verdict"):
            if key in item and item.get(key) is not None and not isinstance(item.get(key), bool):
                candidate = _first_text(item.get(key))
                if candidate and candidate.strip().upper() not in {"TRUE", "FALSE"}:
                    explicit_status = item.get(key)
                    break
        if scope == "RUNTIME":
            if explicit_status is not None:
                verification = _verification_status(explicit_status)
            elif drift_status == "DRIFT":
                verification = "FAIL"
            elif drift_status == "MATCH":
                verification = "PASS"
            else:
                verification = "UNKNOWN"
        else:
            verification = (
                _verification_status(explicit_status)
                if explicit_status is not None
                else "NOT_APPLICABLE"
            )
        obs_id = _first_text(
            item.get("observation_id"),
            item.get("id"),
            f"{scope.lower()}:{subject}:{ctx['content_digest'][:8]}:{index}",
        )
        obs_id = _sanitize(obs_id, 400)
        extra_flags: list[str] = []
        if scope == "EXPECTED":
            extra_flags.append("EXPECTED_SCHEMA")
        elif scope == "REPRODUCED":
            extra_flags.append("REPRODUCED_SCHEMA")
        if scope == "RUNTIME" and drift_status == "DRIFT":
            extra_flags.append("RUNTIME_DRIFT")
        norm.make_record(
            ctx,
            entity="schema_observations",
            record_id=f"schema_observation:{obs_id}",
            kind="schema_observation",
            verification_status=verification,
            item=item,
            extra_flags=extra_flags,
            extra={
                "observation_id": obs_id,
                "observation_scope": scope,
                "subject": subject,
                "schema_name": _sanitize(schema_name, 200) if schema_name else None,
                "fingerprint": fingerprint,
                "expected_fingerprint": expected_fp,
                "drift_status": drift_status,
                "drift_details": details,
            },
        )


def _file_scope(item: dict[str, Any]) -> str | None:
    for key in ("observation_scope", "scope", "mode", "observation_kind"):
        if key in item:
            result = _scope_from_value(item.get(key))
            if result:
                return result
    return None


def _extract_migrations(norm: _Normalizer, ctx: dict[str, Any], data: dict[str, Any]) -> None:
    hints = " ".join(hints_for(data))
    items = _collect_items(data, ("migrations", "migration_checks", "migration"))
    if not items and any(key in data for key in ("migration_id", "migration_path")):
        items = [data]
    if not items:
        if "migration" in hints and data.get("status") is not None:
            items = [data]
        else:
            return
    norm.domains.add("migrations")
    for index, raw in enumerate(items):
        if not isinstance(raw, dict):
            continue
        item = raw
        migration_id = _first_text(
            item.get("migration_id"),
            item.get("id"),
            item.get("name"),
            item.get("migration_path"),
            item.get("path"),
            f"{ctx['source_id']}:{ctx['content_digest'][:8]}:{index}",
        )
        migration_id = _sanitize(migration_id, 400)
        migration_path = _first_text(
            item.get("migration_path"), item.get("path"), item.get("file"), item.get("script")
        )
        norm.make_record(
            ctx,
            entity="migration_checks",
            record_id=f"migration:{migration_id}",
            kind="migration_check",
            verification_status=_verification_for(item, data, default="UNKNOWN"),
            item=item,
            git_path=migration_path,
            extra={
                "migration_id": migration_id,
                "migration_path": _sanitize(migration_path, 500) if migration_path else None,
                "from_version": _first_text(item.get("from_version"), item.get("source_version")),
                "to_version": _first_text(
                    item.get("to_version"), item.get("target_version"), item.get("version")
                ),
                "reversible": _bool_or_none(
                    item.get("reversible")
                    if "reversible" in item
                    else item.get("is_reversible")
                ),
                "forward_tested": _bool_or_none(
                    item.get("forward_tested")
                    if "forward_tested" in item
                    else item.get("up_tested")
                ),
                "rollback_tested": _bool_or_none(
                    item.get("rollback_tested")
                    if "rollback_tested" in item
                    else item.get("down_tested")
                ),
                "destructive": _bool_or_none(
                    item.get("destructive")
                    if "destructive" in item
                    else item.get("is_destructive")
                    if "is_destructive" in item
                    else item.get("data_loss")
                ),
            },
        )


def _coverage_items_from(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        items: list[dict[str, Any]] = []
        for entry in value:
            items.extend(_coverage_items_from(entry))
        return items
    if isinstance(value, dict):
        if any(
            key in value
            for key in (
                "covered",
                "covered_count",
                "covered_lines",
                "hits",
                "total",
                "total_count",
                "total_lines",
                "percent",
                "percentage",
                "coverage_percent",
                "line_rate",
                "covered_items",
                "num_covered",
                "num_total",
            )
        ):
            return [value]
        expanded: list[dict[str, Any]] = []
        for key in sorted(value):
            sub = value[key]
            if isinstance(sub, dict):
                sub_items = _coverage_items_from(sub)
                for sub_item in sub_items:
                    entry = dict(sub_item)
                    entry.setdefault("metric", key)
                    expanded.append(entry)
            elif isinstance(sub, (int, float)) and not isinstance(sub, bool):
                expanded.append({"metric": key, "reported_percent": sub})
        return expanded
    return []


def _extract_coverage(norm: _Normalizer, ctx: dict[str, Any], data: dict[str, Any]) -> None:
    hints = " ".join(hints_for(data))
    items: list[dict[str, Any]] = []
    for key in ("coverage_reports", "coverage_report", "coverage", "coverage_summary"):
        if key in data:
            items.extend(_coverage_items_from(data.get(key)))
    if not items and any(
        key in data
        for key in ("covered", "total", "coverage_percent", "covered_lines", "total_lines")
    ):
        items = _coverage_items_from(data)
    if not items:
        if "coverage" in hints:
            items = [data]
        else:
            return
    norm.domains.add("coverage")
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        metric_raw = _first_text(
            item.get("metric"),
            item.get("kind"),
            item.get("type"),
            item.get("name"),
            item.get("denominator") if isinstance(item.get("denominator"), str) else None,
        )
        if not metric_raw:
            for key in sorted(item):
                for prefix in ("covered_", "total_"):
                    if key.startswith(prefix) and key not in {"covered_count", "total_count"}:
                        metric_raw = key[len(prefix) :]
                        break
                if metric_raw:
                    break
        metric_raw = metric_raw or "unknown"
        metric = re.sub(r"[^a-z0-9_]+", "_", (metric_raw or "unknown").strip().lower()).strip("_") or "unknown"
        if metric in {"line", "line_coverage"}:
            metric = "lines"
        elif metric in {"branch", "branch_coverage"}:
            metric = "branches"
        elif metric in {"function", "function_coverage"}:
            metric = "functions"
        elif metric in {"statement", "statement_coverage"}:
            metric = "statements"
        elif metric in {"file", "file_coverage"}:
            metric = "files"
        counts = item.get("counts") if isinstance(item.get("counts"), dict) else {}
        covered = None
        for key in ("covered", "covered_count", "covered_items", "covered_lines", "num_covered", "hits"):
            if key in item:
                covered = _int_or_none(item.get(key))
                break
            if key in counts:
                covered = _int_or_none(counts.get(key))
                break
        total = None
        for key in ("total", "total_count", "total_items", "total_lines", "num_total", "denominator"):
            if key in item and key != "denominator" or (key == "denominator" and isinstance(item.get(key), (int, float))):
                total = _int_or_none(item.get(key))
                break
            if key in counts:
                total = _int_or_none(counts.get(key))
                break
        reported_percent = None
        for key in ("reported_percent", "percent", "percentage", "coverage_percent", "pct", "line_rate"):
            if key in item:
                raw_pct = _float_or_none(item.get(key))
                if raw_pct is not None:
                    reported_percent = raw_pct
                break
        aggregation_eligible = covered is not None and total is not None and total > 0
        percent = None
        if aggregation_eligible and covered is not None and total:
            percent = round((covered / total) * 100.0, 6)
        extra_flags: list[str] = []
        if covered is None or total is None:
            extra_flags.append("MISSING_COUNTS")
        elif total == 0:
            extra_flags.append("ZERO_DENOMINATOR")
        scope = _first_text(item.get("scope"), item.get("path"), item.get("package"), item.get("component"))
        report_id = _first_text(
            item.get("report_id"),
            item.get("id"),
            item.get("name"),
            f"{ctx['source_id']}:{ctx['content_digest'][:8]}:{index}",
        )
        report_id = _sanitize(report_id, 400)
        norm.make_record(
            ctx,
            entity="coverage_reports",
            record_id=f"coverage:{metric}:{report_id}",
            kind="coverage_report",
            verification_status=_verification_for(item, data, default="UNKNOWN"),
            item=item,
            extra_flags=extra_flags,
            extra={
                "report_id": report_id,
                "metric": metric,
                "covered": covered,
                "total": total,
                "percent": percent,
                "reported_percent": reported_percent,
                "aggregation_eligible": aggregation_eligible,
                "scope": _sanitize(scope, 300) if scope else None,
            },
        )


def _is_quality_receipt(data: dict[str, Any]) -> bool:
    schema = _first_text(data.get("schema"))
    if schema == QUALITY_SCHEMA:
        return True
    return bool(
        isinstance(data.get("metrics"), dict)
        and isinstance(data.get("critical_gates"), dict)
        and "quality_verdict" in data
        and "verdict" in data
    )


def _quality_verification(data: dict[str, Any]) -> str:
    for key in ("quality_verdict", "verdict", "overall_verdict"):
        value = _first_text(data.get(key))
        if value:
            mapped = _verification_status(value, default="")
            if mapped:
                return mapped
    return "UNKNOWN"


def _run_ids_from(container: dict[str, Any]) -> list[str]:
    result: list[str] = []
    for key in ("run_id", "run_ids", "agent_run_id", "agent_run_ids", "execution_id", "execution_ids"):
        if key not in container:
            continue
        raw = container.get(key)
        values = raw if isinstance(raw, list) else [raw]
        for value in values:
            text = _first_text(value)
            if text and _sanitize(text, 300) not in result:
                result.append(_sanitize(text, 300))
    return result


def _session_ids_from(container: dict[str, Any]) -> list[str]:
    result: list[str] = []
    for key in ("session_id", "session_ids", "sessions", "session_exports"):
        if key not in container:
            continue
        raw = container.get(key)
        values = raw if isinstance(raw, list) else [raw]
        for value in values:
            text = _first_text(value)
            if text and _sanitize(text, 300) not in result:
                result.append(_sanitize(text, 300))
    return result


def _emit_governance_item(
    norm: _Normalizer,
    ctx: dict[str, Any],
    data: dict[str, Any],
    item: dict[str, Any],
    *,
    record_key: str,
    default_kind: str = "GOVERNANCE_GATE",
) -> dict[str, Any]:
    result_id = _first_text(
        item.get("result_id"),
        item.get("id"),
        item.get("gate"),
        item.get("gate_name"),
        item.get("name"),
        f"{ctx['source_id']}:{ctx['content_digest'][:8]}:{record_key}",
    )
    result_id = _sanitize(result_id, 400)
    gate = _first_text(item.get("gate"), item.get("gate_name"), item.get("check_name"))
    kind_raw = _first_text(item.get("result_kind"), item.get("kind"), item.get("type"))
    kind = default_kind
    if kind_raw:
        upper = kind_raw.strip().upper().replace("-", "_").replace(" ", "_")
        if upper in {
            "GOVERNANCE_GATE",
            "QUALITY_RECEIPT",
            "ANALYTICS_SNAPSHOT",
            "VALIDATOR_RESULT",
            "CONTRACT_CHECK",
            "ARCHITECTURE_CHECK",
            "MIGRATION_CHECK",
            "OTHER",
        }:
            kind = upper
        else:
            kind = "OTHER"
    findings_raw = item.get("findings") if "findings" in item else item.get("violations")
    findings = _normalize_findings(findings_raw) if findings_raw is not None else None
    raw_status = None
    for key in ("verification_status", "status", "result", "verdict", "outcome", "gate_status"):
        if key in item and item.get(key) is not None:
            raw_status = item.get(key)
            break
    if raw_status is None:
        for key in ("verification_status", "status", "result", "verdict", "outcome", "gate_status"):
            if key in data and data.get(key) is not None:
                raw_status = data.get(key)
                break
    verification = _verification_status(raw_status)
    if raw_status is None and findings is not None:
        if any(f["severity"] == "ERROR" for f in findings):
            verification = "FAIL"
        elif findings:
            verification = "PARTIAL"
        elif findings == []:
            verification = "PASS"
        else:
            verification = "UNKNOWN"
    signals = _extract_signals(item)
    # Artifact-level signals/augmentations when the item is sparse.
    for key, value in _extract_signals(data).items():
        if signals.get(key) is None and value is not None:
            signals[key] = value
    quality_verdict = _first_text(item.get("quality_verdict"), signals.get("quality_verdict"))
    resource_verdict = _first_text(item.get("resource_verdict"), signals.get("resource_verdict"))
    overall_verdict = _first_text(
        item.get("overall_verdict"), item.get("verdict"), signals.get("overall_verdict")
    )
    verdict = _first_text(item.get("verdict"), item.get("result"), item.get("status"))
    critical_gates = _normalize_gate_map(
        item.get("critical_gates") if "critical_gates" in item else data.get("critical_gates")
    )
    task_id = _first_text(item.get("task_id"), item.get("task"), data.get("task_id"))
    session_ids = _session_ids_from(item)
    for sid in _session_ids_from(data):
        if sid not in session_ids:
            session_ids.append(sid)
    run_ids = _run_ids_from(item)
    for rid in _run_ids_from(data):
        if rid not in run_ids:
            run_ids.append(rid)
    project = _normalize_project(item.get("project") or item.get("project_id")) or _normalize_project(
        data.get("project") or data.get("project_id")
    )
    record = norm.make_record(
        ctx,
        entity="governance_results",
        record_id=f"governance:{result_id}",
        kind="governance_result",
        verification_status=verification,
        item=item,
        project_id=project,
        extra={
            "result_id": result_id,
            "result_kind": kind,
            "gate": gate,
            "task_id": _sanitize(task_id, 300) if task_id else None,
            "session_ids": sorted(session_ids),
            "run_ids": sorted(run_ids),
            "verdict": _sanitize(verdict, 120) if verdict else None,
            "quality_verdict": _sanitize(quality_verdict, 120) if quality_verdict else None,
            "resource_verdict": _sanitize(resource_verdict, 120) if resource_verdict else None,
            "overall_verdict": _sanitize(overall_verdict, 120) if overall_verdict else None,
            "critical_gates": critical_gates,
            "findings": findings or [],
            "signals": {
                **signals,
                "quality_verdict": _sanitize(quality_verdict, 120) if quality_verdict else None,
                "resource_verdict": _sanitize(resource_verdict, 120) if resource_verdict else None,
                "overall_verdict": _sanitize(overall_verdict, 120) if overall_verdict else None,
            },
        },
    )
    return record


def _extract_governance(norm: _Normalizer, ctx: dict[str, Any], data: dict[str, Any]) -> None:
    hints = " ".join(hints_for(data))
    if _is_quality_receipt(data):
        norm.domains.add("governance")
        norm.domains.add("quality")
        task_id = _first_text(data.get("task_id"), data.get("task"))
        result_key = _first_text(
            data.get("receipt_id"),
            data.get("id"),
            f"{task_id or ctx['source_id']}:{ctx['content_digest'][:8]}",
        )
        result_key = _sanitize(result_key, 300)
        signals = _extract_signals(data)
        if signals["quality_metrics"] is None and isinstance(data.get("metrics"), dict):
            signals["quality_metrics"] = _normalize_quality_metrics(data.get("metrics"))
        signals["quality_verdict"] = _first_text(data.get("quality_verdict"))
        signals["resource_verdict"] = _first_text(data.get("resource_verdict"))
        signals["overall_verdict"] = _first_text(data.get("verdict"), data.get("overall_verdict"))
        signals["accepted"] = _bool_or_none(
            data.get("accepted") if "accepted" in data else data.get("task_accepted")
        )
        item = dict(data)
        item["id"] = result_key
        record = _emit_governance_item(
            norm,
            ctx,
            data,
            item,
            record_key=f"quality:{result_key}",
            default_kind="QUALITY_RECEIPT",
        )
        # Ensure kind/signals are exactly the quality receipt values.
        record["result_kind"] = "QUALITY_RECEIPT"
        record["gate"] = None
        record["task_id"] = _sanitize(task_id, 300) if task_id else None
        record["verdict"] = _sanitize(_first_text(data.get("verdict")), 120) if _first_text(data.get("verdict")) else None
        record["quality_verdict"] = _sanitize(signals["quality_verdict"], 120) if signals["quality_verdict"] else None
        record["resource_verdict"] = _sanitize(signals["resource_verdict"], 120) if signals["resource_verdict"] else None
        record["overall_verdict"] = _sanitize(signals["overall_verdict"], 120) if signals["overall_verdict"] else None
        gate_map = _normalize_gate_map(data.get("critical_gates")) or {}
        record["critical_gates"] = gate_map
        record["signals"] = signals
        record["session_ids"] = sorted(_session_ids_from(data))
        record["run_ids"] = sorted(_run_ids_from(data))
        record["findings"] = _normalize_findings(data.get("findings") or data.get("violations")) or []
        verification = _quality_verification(data)
        if any(_verification_status(raw) == "FAIL" for raw in gate_map.values()):
            verification = "FAIL"
        record["verification_status"] = verification
        # Verification status is computed after _emit; refresh current_pass_eligible.
        record["current_pass_eligible"] = bool(
            record["verification_status"] == "PASS"
            and record["freshness"]["status"] == "CURRENT"
            and record["candidate_match"] is not False
            and record["evidence_status"] in ("VERIFIED", "PRESENT")
        )
        # Re-apply critical gates as explicit gate results for governance gate summaries.
        for gate_name in sorted(gate_map):
            raw_status = gate_map.get(gate_name)
            gate_verification = _verification_status(raw_status)
            gate_item = {
                "id": f"{result_key}:gate:{gate_name}",
                "gate": gate_name,
                "task_id": task_id,
                "session_ids": record["session_ids"],
                "run_ids": record["run_ids"],
                "verdict": raw_status,
                "quality_verdict": signals["quality_verdict"],
                "resource_verdict": signals["resource_verdict"],
                "overall_verdict": signals["overall_verdict"],
                "status": raw_status,
                "critical_gates": {gate_name: raw_status},
            }
            gate_record = norm.make_record(
                ctx,
                entity="governance_results",
                record_id=f"governance:quality:{result_key}:gate:{gate_name}",
                kind="governance_result",
                verification_status=gate_verification,
                item=gate_item,
                extra={
                    "result_id": f"{result_key}:gate:{gate_name}",
                    "result_kind": "GOVERNANCE_GATE",
                    "gate": gate_name,
                    "task_id": _sanitize(task_id, 300) if task_id else None,
                    "session_ids": record["session_ids"],
                    "run_ids": record["run_ids"],
                    "verdict": _sanitize(raw_status, 120) if raw_status else None,
                    "quality_verdict": record["quality_verdict"],
                    "resource_verdict": record["resource_verdict"],
                    "overall_verdict": record["overall_verdict"],
                    "critical_gates": {gate_name: raw_status},
                    "findings": [],
                    "signals": _empty_signals(),
                },
            )
            _ = gate_record
        return

    if _is_analytics_snapshot(data):
        norm.domains.add("governance")
        quality = data.get("quality") if isinstance(data.get("quality"), dict) else {}
        verdicts = quality.get("verdicts") if isinstance(quality.get("verdicts"), dict) else {}
        result_key = _sanitize(
            _first_text(data.get("snapshot_id"), f"{ctx['source_id']}:{ctx['content_digest'][:8]}"),
            300,
        )
        project = None
        filters = data.get("filters") if isinstance(data.get("filters"), dict) else {}
        projects = filters.get("projects") if isinstance(filters.get("projects"), list) else []
        if len(projects) == 1:
            project = _normalize_project(projects[0])
        signals = _empty_signals()
        signals["quality_metrics"] = _normalize_quality_metrics(quality.get("metrics"))
        signals["quality_verdict"] = _first_text(verdicts.get("quality_verdict"))
        signals["resource_verdict"] = _first_text(verdicts.get("resource_verdict"))
        signals["overall_verdict"] = _first_text(verdicts.get("overall_verdict"))
        verification = _verification_status(
            signals["overall_verdict"] or signals["quality_verdict"], default="UNKNOWN"
        )
        item = {
            "id": result_key,
            "result_kind": "ANALYTICS_SNAPSHOT",
            "status": signals["quality_verdict"] or "UNKNOWN",
            "quality_verdict": signals["quality_verdict"],
            "resource_verdict": signals["resource_verdict"],
            "overall_verdict": signals["overall_verdict"],
        }
        record = norm.make_record(
            ctx,
            entity="governance_results",
            record_id=f"governance:analytics:{result_key}",
            kind="governance_result",
            verification_status=verification,
            item=data,
            project_id=project,
            extra={
                "result_id": result_key,
                "result_kind": "ANALYTICS_SNAPSHOT",
                "gate": None,
                "task_id": None,
                "session_ids": sorted(_session_ids_from(data)),
                "run_ids": sorted(_run_ids_from(data)),
                "verdict": None,
                "quality_verdict": _sanitize(signals["quality_verdict"], 120)
                if signals["quality_verdict"]
                else None,
                "resource_verdict": _sanitize(signals["resource_verdict"], 120)
                if signals["resource_verdict"]
                else None,
                "overall_verdict": _sanitize(signals["overall_verdict"], 120)
                if signals["overall_verdict"]
                else None,
                "critical_gates": None,
                "findings": [],
                "signals": signals,
            },
        )
        _ = record
        return

    explicit_items: list[dict[str, Any]] = []
    for key in ("governance_results", "gates", "gate_results", "results", "governance_checks"):
        if key not in data:
            continue
        raw = data[key]
        if key in ("gates", "gate_results") and isinstance(raw, (dict, list)):
            explicit_items.extend(_gate_items(raw))
            continue
        if isinstance(raw, dict):
            if any(k in raw for k in ("gate", "result_id", "id", "status", "verdict", "gates", "results")):
                if "gates" in raw and isinstance(raw.get("gates"), (dict, list)):
                    explicit_items.extend(_gate_items(raw.get("gates")))
                if "results" in raw and isinstance(raw.get("results"), (dict, list)):
                    explicit_items.extend(_gate_items(raw.get("results")))
                if "gates" not in raw and "results" not in raw:
                    explicit_items.append(raw)
            else:
                explicit_items.extend(_gate_items(raw))
        elif isinstance(raw, list):
            explicit_items.extend(_gate_items(raw))
    gob = data.get("governance")
    if isinstance(gob, dict):
        if "gates" in gob and isinstance(gob.get("gates"), (dict, list)):
            explicit_items.extend(_gate_items(gob.get("gates")))
        elif "results" in gob and isinstance(gob.get("results"), (dict, list)):
            explicit_items.extend(_gate_items(gob.get("results")))
        elif any(k in gob for k in ("gate", "status", "result")):
            explicit_items.append(gob)
    if not explicit_items:
        domain_like = any(
            token in hints
            for token in (
                "architecture",
                "database",
                "schema",
                "migration",
                "contract",
                "canon",
                "coverage",
                "quality",
            )
        )
        governance_keys = any(
            key in data
            for key in (
                "gates",
                "gate",
                "gate_name",
                "gate_status",
                "governance_results",
                "gate_results",
                "governance_status",
            )
        )
        looks_governance = governance_keys or ("governance" in hints and not domain_like)
        if looks_governance and not _is_quality_receipt(data):
            explicit_items = [data]
    if not explicit_items:
        return
    norm.domains.add("governance")
    for index, item in enumerate(explicit_items):
        _emit_governance_item(
            norm,
            ctx,
            data,
            item,
            record_key=str(index),
            default_kind="GOVERNANCE_GATE" if _first_text(item.get("gate"), item.get("gate_name")) else "VALIDATOR_RESULT",
        )


def _gate_items(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        items: list[dict[str, Any]] = []
        for raw in value:
            if not isinstance(raw, dict):
                continue
            entry = dict(raw)
            if not _first_text(entry.get("gate"), entry.get("gate_name"), entry.get("check_name")):
                fallback = _first_text(entry.get("name"), entry.get("id"), entry.get("check_id"))
                if fallback:
                    entry["gate"] = fallback
            items.append(entry)
        return items
    if isinstance(value, dict):
        if any(k in value for k in ("gate", "status", "result", "gate_status", "verdict")):
            return [value]
        items = []
        for key in sorted(value):
            sub = value[key]
            if isinstance(sub, dict):
                entry = dict(sub)
                entry.setdefault("gate", key)
                items.append(entry)
            elif isinstance(sub, str):
                items.append({"gate": key, "status": sub})
        return items
    return []


def _is_analytics_snapshot(data: dict[str, Any]) -> bool:
    schema = _first_text(data.get("schema"))
    if schema == ANALYTICS_SCHEMA:
        return True
    return bool(
        isinstance(data.get("entities"), dict)
        and isinstance(data.get("metrics"), dict)
        and isinstance(data.get("source_status"), list)
        and "quality" in data
    )


# ---------------------------------------------------------------------------
# artifact loading and model assembly
# ---------------------------------------------------------------------------


def _expand_inputs(paths: Iterable[str | Path]) -> list[Path]:
    files: list[Path] = []
    for raw in paths:
        path = Path(raw).expanduser()
        if not path.exists():
            raise ValueError(f"input path not found: {raw}")
        if path.is_dir():
            for child in sorted(path.rglob("*.json")):
                if child.is_file():
                    files.append(child)
        elif path.is_file():
            files.append(path)
        else:
            raise ValueError(f"unsupported input path: {raw}")
    return files


def _normalize_artifact_data(data: Any) -> dict[str, Any] | None:
    if isinstance(data, dict):
        return data
    return None


def _source_id_for(data: dict[str, Any], path: Path) -> str:
    candidates = [
        data.get("source_id"),
        data.get("sourceId"),
        data.get("validator"),
        data.get("tool"),
        data.get("producer"),
        data.get("generator"),
    ]
    source = data.get("source")
    if isinstance(source, dict):
        candidates.extend([source.get("id"), source.get("name")])
    elif isinstance(source, str):
        candidates.append(source)
    for candidate in candidates:
        text = _first_text(candidate)
        if text:
            return _sanitize(text, 160)
    schema = _first_text(data.get("schema"), data.get("artifact_schema"))
    if schema:
        return _sanitize(schema, 160)
    return "unattributed"


def _artifact_schema_for(data: dict[str, Any]) -> str | None:
    schema = _first_text(data.get("schema"), data.get("artifact_schema"))
    return _sanitize(schema, 200) if schema else None


def _context_for(
    *,
    path: Path,
    source_id: str,
    content_digest: str,
    data: dict[str, Any],
    observed_at: str,
    source_sha: str,
    candidate_sha: str,
    artifact_schema: str | None,
    project_id: str | None,
    max_age_seconds: int,
) -> dict[str, Any]:
    evidence_refs = _dedupe_refs(_collect_evidence_refs(data))
    return {
        "source_id": source_id,
        "source_path": str(path),
        "content_digest": content_digest,
        "artifact_schema": artifact_schema,
        "observed_at": observed_at,
        "source_sha": source_sha,
        "candidate_sha": candidate_sha,
        "project_id": project_id,
        "historical": _is_historical(data),
        "max_age_seconds": max_age_seconds,
        "evidence_refs": evidence_refs,
        "record_refs": set(),
    }


def _extract_artifact(norm: _Normalizer, ctx: dict[str, Any], data: dict[str, Any]) -> None:
    _extract_canons(norm, ctx, data)
    _extract_contracts(norm, ctx, data)
    _extract_architecture(norm, ctx, data)
    _extract_schema_observations(norm, ctx, data)
    _extract_migrations(norm, ctx, data)
    _extract_coverage(norm, ctx, data)
    _extract_governance(norm, ctx, data)


def _build_sources(
    norm: _Normalizer,
    artifacts: list[dict[str, Any]],
    records_by_entity: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for artifact in artifacts:
        ctx = artifact.get("ctx")
        if artifact.get("invalid"):
            rows.append(
                {
                    "source_id": artifact["source_id"],
                    "source_path": artifact["source_path"],
                    "artifact_schema": artifact.get("artifact_schema"),
                    "content_digest": artifact.get("content_digest"),
                    "status": "INVALID",
                    "observed_at": None,
                    "source_sha": "UNKNOWN",
                    "candidate_sha": "UNKNOWN",
                    "project_ids": [],
                    "record_count": 0,
                    "entity_counts": {},
                    "freshness": {
                        "status": "UNKNOWN",
                        "as_of": norm.as_of,
                        "observed_at": None,
                        "age_seconds": None,
                        "max_age_seconds": norm.max_age_seconds,
                        "reason": artifact.get("detail") or "invalid artifact",
                    },
                    "evidence_refs": [],
                    "detail": artifact.get("detail"),
                }
            )
            continue
        assert ctx is not None
        refs = [(entity, rid) for entity, rid in sorted(ctx["record_refs"])]
        entity_counts: dict[str, int] = {}
        project_ids: set[str] = set()
        for entity, record_id in refs:
            record = norm.records[entity].get(record_id)
            if record is None:
                continue
            entity_counts[entity] = entity_counts.get(entity, 0) + 1
            project_ids.add(record["project_id"])
        record_count = sum(entity_counts.values())
        freshness, _ = norm._freshness(ctx["observed_at"], ctx["max_age_seconds"], ctx["historical"])
        evidence_refs = sorted(
            {
                ref["reference"]
                for ref in _dedupe_refs(
                    [*artifact.get("artifact_refs", []), *ctx.get("evidence_refs", [])]
                )
            }
        )
        status = "OK" if record_count else "UNKNOWN"
        detail = (
            f"records={record_count}; entities={','.join(sorted(entity_counts)) or 'none'}"
            if record_count
            else "no recognized governance telemetry records"
        )
        rows.append(
            {
                "source_id": ctx["source_id"],
                "source_path": ctx["source_path"],
                "artifact_schema": ctx.get("artifact_schema"),
                "content_digest": ctx["content_digest"],
                "status": status,
                "observed_at": ctx["observed_at"],
                "source_sha": ctx["source_sha"],
                "candidate_sha": ctx["candidate_sha"],
                "project_ids": sorted(project_ids),
                "record_count": record_count,
                "entity_counts": {k: entity_counts[k] for k in sorted(entity_counts)},
                "freshness": freshness,
                "evidence_refs": evidence_refs,
                "detail": detail,
            }
        )
    rows.sort(
        key=lambda row: (
            row["source_id"],
            row["source_path"],
            row.get("content_digest") or "",
        )
    )
    return rows


def _records_for(records_by_entity: dict[str, list[dict[str, Any]]], project_id: str) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for entity in ENTITY_NAMES:
        for record in records_by_entity.get(entity, []):
            if record["project_id"] == project_id:
                result.append(record)
    return result


def _is_current_record(record: dict[str, Any]) -> bool:
    freshness = record.get("freshness") or {}
    return bool(
        freshness.get("status") == "CURRENT"
        and record.get("candidate_match") is not False
        and record.get("evidence_status") in ("VERIFIED", "PRESENT")
        and "STALE" not in record.get("flags", [])
        and "HISTORICAL" not in record.get("flags", [])
    )


def _summary_freshness(
    norm: _Normalizer, records: list[dict[str, Any]]
) -> dict[str, Any]:
    observed = [r["observed_at"] for r in records if r.get("observed_at")]
    if not observed:
        return {
            "status": "UNKNOWN",
            "as_of": norm.as_of,
            "observed_at": None,
            "age_seconds": None,
            "max_age_seconds": norm.max_age_seconds,
            "reason": "no observations",
        }
    latest = max(observed)
    max_age = max(
        (int(r.get("freshness", {}).get("max_age_seconds", norm.max_age_seconds)) for r in records),
        default=norm.max_age_seconds,
    )
    historical = all(r.get("freshness", {}).get("status") == "HISTORICAL" for r in records)
    freshness, _ = norm._freshness(latest, max_age, historical)
    return freshness


def _source_summaries(
    artifacts: list[dict[str, Any]],
    all_records: list[dict[str, Any]],
    *,
    project_id: str | None,
) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for artifact in artifacts:
        if artifact.get("invalid") or not artifact.get("ctx"):
            if project_id is not None:
                continue
            grouped.setdefault(artifact.get("source_id") or "UNKNOWN", []).append(artifact)
            continue
        ctx = artifact["ctx"]
        if project_id is not None:
            projects = {
                rec["project_id"]
                for rec in all_records
                if rec["source_path"] == ctx["source_path"]
                and rec["provenance"]["content_digest"] == ctx["content_digest"]
            }
            if project_id not in projects:
                continue
        grouped.setdefault(ctx["source_id"], []).append(artifact)
    summaries: list[dict[str, Any]] = []
    for source_id in sorted(grouped):
        all_entries = grouped[source_id]
        entries = [entry for entry in all_entries if not entry.get("invalid") and entry.get("ctx")]
        invalid_entries = [entry for entry in all_entries if entry.get("invalid") or not entry.get("ctx")]
        if not entries:
            latest_invalid = invalid_entries[0] if invalid_entries else {}
            summaries.append(
                {
                    "source_id": source_id,
                    "status": "INVALID",
                    "artifact_count": len(invalid_entries),
                    "record_count": 0,
                    "project_ids": [],
                    "observed_at": None,
                    "freshness": {
                        "status": "UNKNOWN",
                        "as_of": None,
                        "observed_at": None,
                        "age_seconds": None,
                        "max_age_seconds": None,
                        "reason": latest_invalid.get("detail") or "invalid artifact",
                    },
                    "source_shas": ["UNKNOWN"],
                    "evidence_refs": [],
                    "detail": f"invalid artifacts={len(invalid_entries)}",
                }
            )
            continue
        digests = {entry["ctx"]["content_digest"] for entry in entries}
        paths = {entry["ctx"]["source_path"] for entry in entries}
        matching_records = [
            rec
            for rec in all_records
            if rec["source_id"] == source_id
            and rec["source_path"] in paths
            and rec["provenance"]["content_digest"] in digests
        ]
        observations = [entry["ctx"]["observed_at"] for entry in entries]
        latest_obs = max(observations) if observations else None
        max_age = max(int(entry["ctx"]["max_age_seconds"]) for entry in entries)
        historical = all(entry["ctx"]["historical"] for entry in entries)
        norm = entries[0].get("_norm")
        freshness = (
            norm._freshness(latest_obs, max_age, historical)[0]
            if norm and latest_obs
            else {
                "status": "UNKNOWN",
                "as_of": None,
                "observed_at": latest_obs,
                "age_seconds": None,
                "max_age_seconds": max_age,
                "reason": "freshness unavailable",
            }
        )
        if matching_records:
            status = "STALE" if freshness["status"] in ("STALE", "HISTORICAL") else "OK"
        else:
            status = "UNKNOWN"
        if invalid_entries and status == "OK":
            status = "PARTIAL"
        source_shas = sorted(
            {
                rec["source_sha"]
                for rec in matching_records
                if rec.get("source_sha")
            }
            | {entry["ctx"]["source_sha"] for entry in entries}
        )
        evidence_refs = sorted(
            {
                ref
                for rec in matching_records
                for ref in rec.get("evidence_refs", [])
            }
        )
        project_ids = (
            [project_id]
            if project_id is not None
            else sorted({rec["project_id"] for rec in matching_records})
        )
        summaries.append(
            {
                "source_id": source_id,
                "status": status,
                "artifact_count": len(entries) + len(invalid_entries),
                "record_count": len(matching_records),
                "project_ids": project_ids,
                "observed_at": latest_obs,
                "freshness": freshness,
                "source_shas": source_shas or ["UNKNOWN"],
                "evidence_refs": evidence_refs,
                "detail": f"artifacts={len(entries) + len(invalid_entries)}; records={len(matching_records)}",
            }
        )
    return summaries


def _build_gate_summary(
    norm: _Normalizer, records: list[dict[str, Any]], project_id: str
) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        if record["kind"] != "governance_result":
            continue
        gate = record.get("gate")
        if not gate:
            continue
        groups.setdefault(gate, []).append(record)
    rows: list[dict[str, Any]] = []
    for gate in sorted(groups):
        group = groups[gate]
        counts = {status: 0 for status in VERIFICATION_STATUSES}
        current_counts = {status: 0 for status in VERIFICATION_STATUSES}
        for record in group:
            status = record.get("verification_status")
            if status in counts:
                counts[status] += 1
        current_records = [record for record in group if _is_current_record(record)]
        for record in current_records:
            status = record.get("verification_status")
            if status in current_counts:
                current_counts[status] += 1
        current_status = _combine_statuses(
            [record.get("verification_status", "UNKNOWN") for record in current_records]
        )
        if not current_records:
            has_stale = any(
                record.get("freshness", {}).get("status") in ("STALE", "HISTORICAL")
                or "WRONG_CANDIDATE" in record.get("flags", [])
                or "CANDIDATE_UNKNOWN" in record.get("flags", [])
                for record in group
            )
            status = "STALE" if has_stale else "UNKNOWN"
        else:
            status = current_status
        current_pass = bool(status == "PASS" and current_records)
        flags = sorted(
            {
                flag
                for record in group
                for flag in record.get("flags", [])
            }
        )
        if not current_records:
            flags = sorted(set(flags) | {"NO_CURRENT_CANDIDATE_EVIDENCE"})
        rows.append(
            {
                "project_id": project_id,
                "gate": gate,
                "status": status,
                "current_candidate_pass": current_pass,
                "counts": counts,
                "current_counts": current_counts,
                "total_records": len(group),
                "current_records": len(current_records),
                "current_pass_eligible_records": sum(
                    1 for record in group if record.get("current_pass_eligible")
                ),
                "non_current_records": len(group) - len(current_records),
                "source_ids": sorted({record["source_id"] for record in group}),
                "source_shas": sorted({record["source_sha"] for record in group}),
                "evidence_refs": sorted(
                    {ref for record in group for ref in record.get("evidence_refs", [])}
                ),
                "observed_at": max((record["observed_at"] for record in group), default=None),
                "freshness": _summary_freshness(norm, group),
                "flags": flags,
            }
        )
    return rows


def _build_coverage_summary(
    norm: _Normalizer, records: list[dict[str, Any]], project_id: str
) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        if record["kind"] != "coverage_report":
            continue
        groups.setdefault(record["metric"], []).append(record)
    rows: list[dict[str, Any]] = []
    for metric in sorted(groups):
        group = groups[metric]
        current_group = [record for record in group if _is_current_record(record)]
        non_current_count = len(group) - len(current_group)
        counted = [
            record
            for record in current_group
            if record.get("aggregation_eligible")
            and record.get("covered") is not None
            and record.get("total") is not None
            and record.get("total", 0) > 0
        ]
        missing_portions = len(current_group) - len(counted)
        notes: list[str] = []
        if counted:
            covered = sum(int(record["covered"]) for record in counted)
            total = sum(int(record["total"]) for record in counted)
            percent: float | None = round((covered / total) * 100.0, 6) if total else None
            status = "VALUE" if missing_portions == 0 else "PARTIAL"
            if covered == 0:
                covered_out: int | None = 0
            else:
                covered_out = covered
            total_out: int | None = total
            if missing_portions:
                notes.append(
                    f"{missing_portions} report(s) without covered/total counts excluded from weighted aggregate"
                )
            if non_current_count:
                notes.append(
                    f"{non_current_count} stale/historical/wrong-candidate report(s) excluded from current aggregate"
                )
        else:
            covered_out = None
            total_out = None
            percent = None
            if current_group and all(
                record.get("verification_status") == "NOT_RUN" for record in current_group
            ):
                status = "NOT_RUN"
            else:
                status = "UNKNOWN"
            notes.append("no covered/total counts available; reported percentages are not averaged")
            if non_current_count:
                notes.append(
                    f"{non_current_count} stale/historical/wrong-candidate report(s) excluded from current aggregate"
                )
        if any(record.get("reported_percent") is not None for record in group):
            notes.append("reported percentages are preserved per record and never averaged")
        record_status_counts = {s: 0 for s in VERIFICATION_STATUSES}
        for record in group:
            vs = record.get("verification_status")
            if vs in record_status_counts:
                record_status_counts[vs] += 1
        rows.append(
            {
                "project_id": project_id,
                "metric": metric,
                "status": status,
                "covered": covered_out,
                "total": total_out,
                "percent": percent,
                "report_count": len(group),
                "current_record_count": len(current_group),
                "non_current_record_count": non_current_count,
                "counted_report_count": len(counted),
                "missing_counts_report_count": missing_portions,
                "record_status_counts": record_status_counts,
                "verification_status": _combine_statuses(
                    [record.get("verification_status", "UNKNOWN") for record in group]
                ),
                "source_ids": sorted({record["source_id"] for record in group}),
                "source_shas": sorted({record["source_sha"] for record in group}),
                "evidence_refs": sorted(
                    {ref for record in group for ref in record.get("evidence_refs", [])}
                ),
                "observed_at": max((record["observed_at"] for record in group), default=None),
                "freshness": _summary_freshness(norm, group),
                "notes": sorted(set(notes)),
            }
        )
    return rows


def _summary_provenance(norm: _Normalizer, records: list[dict[str, Any]]) -> dict[str, Any]:
    evidence_refs = sorted(
        {ref for record in records for ref in record.get("evidence_refs", []) if ref}
    )
    if not records:
        return {
            "source_ids": [],
            "source_shas": [],
            "evidence_refs": evidence_refs,
            "observed_at": None,
            "freshness": _summary_freshness(norm, records),
            "verification_status": "UNKNOWN",
        }
    return {
        "source_ids": sorted({record["source_id"] for record in records}),
        "source_shas": sorted({record["source_sha"] for record in records}),
        "evidence_refs": evidence_refs,
        "observed_at": max(record["observed_at"] for record in records),
        "freshness": _summary_freshness(norm, records),
        "verification_status": _combine_statuses(
            [record.get("verification_status", "UNKNOWN") for record in records]
        ),
    }


def _contract_canon_summary(
    norm: _Normalizer, records: list[dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any]]:
    contract_refs = [r for r in records if r["kind"] == "contract_ref"]
    revisions = [r for r in records if r["kind"] == "contract_revision"]
    consumers = [r for r in records if r["kind"] == "contract_consumer"]
    canons = [r for r in records if r["kind"] == "canon_ref"]
    lineage_counts = {"RESOLVED_TO_GIT": 0, "UNRESOLVED": 0, "UNKNOWN": 0}
    for record in contract_refs:
        status = record.get("lineage_status", "UNKNOWN")
        if status in lineage_counts:
            lineage_counts[status] += 1
        else:
            lineage_counts["UNKNOWN"] += 1
    contract_records = contract_refs + revisions + consumers
    if contract_records:
        contracts = {
            "status": "VALUE",
            "contract_refs": len(contract_refs),
            "revisions": len(revisions),
            "consumers": len(consumers),
            "resolved_to_git": lineage_counts["RESOLVED_TO_GIT"],
            "unresolved_lineage": lineage_counts["UNRESOLVED"] + lineage_counts["UNKNOWN"],
            "lineage_status_counts": lineage_counts,
            **_summary_provenance(norm, contract_records),
        }
    else:
        contracts = {
            "status": "UNKNOWN",
            "contract_refs": None,
            "revisions": None,
            "consumers": None,
            "resolved_to_git": None,
            "unresolved_lineage": None,
            "lineage_status_counts": {"RESOLVED_TO_GIT": None, "UNRESOLVED": None, "UNKNOWN": None},
            **_summary_provenance(norm, []),
        }
    if canons:
        canon_summary = {
            "status": "VALUE",
            "canon_refs": len(canons),
            **_summary_provenance(norm, canons),
        }
    else:
        canon_summary = {
            "status": "UNKNOWN",
            "canon_refs": None,
            **_summary_provenance(norm, []),
        }
    return contracts, canon_summary


def _task_outcomes(norm: _Normalizer, records: list[dict[str, Any]]) -> dict[str, Any]:
    all_results = [r for r in records if r["kind"] == "governance_result"]
    results = [r for r in all_results if _is_current_record(r)]
    task_decisions: dict[str, list[bool]] = {}
    for record in results:
        task_id = record.get("task_id")
        if task_id:
            decision = (record.get("signals") or {}).get("accepted")
            if isinstance(decision, bool):
                task_decisions.setdefault(task_id, []).append(decision)
            else:
                task_decisions.setdefault(task_id, [])
    task_records = len(task_decisions)
    if not task_decisions:
        accepted_tasks: int | None = None
        task_status = "UNKNOWN"
    else:
        determined = 0
        accepted = 0
        for decisions in task_decisions.values():
            if decisions:
                determined += 1
                if any(decisions):
                    accepted += 1
        if determined == 0:
            accepted_tasks = None
            task_status = "UNKNOWN"
        else:
            accepted_tasks = accepted
            task_status = "VALUE" if determined == task_records else "PARTIAL"
    run_ids: set[str] = set()
    session_ids: set[str] = set()
    for record in results:
        run_ids.update(record.get("run_ids") or [])
        session_ids.update(record.get("session_ids") or [])
    return {
        "status": task_status,
        "accepted_tasks": accepted_tasks,
        "task_records": task_records,
        "agent_runs": len(run_ids) if run_ids else None,
        "sessions": len(session_ids) if session_ids else None,
        **_summary_provenance(norm, all_results),
    }


def _build_summary(
    norm: _Normalizer,
    records_by_entity: dict[str, list[dict[str, Any]]],
    sources: list[dict[str, Any]],
    artifacts: list[dict[str, Any]],
) -> dict[str, Any]:
    all_records = [
        record
        for entity in ENTITY_NAMES
        for record in records_by_entity.get(entity, [])
    ]
    project_ids = sorted({record["project_id"] for record in all_records})
    project_summaries: list[dict[str, Any]] = []
    all_gates: list[dict[str, Any]] = []
    all_coverage: list[dict[str, Any]] = []
    for project_id in project_ids:
        project_records = _records_for(records_by_entity, project_id)
        gates = _build_gate_summary(norm, project_records, project_id)
        coverage = _build_coverage_summary(norm, project_records, project_id)
        contracts, canons = _contract_canon_summary(norm, project_records)
        entity_counts = {
            entity: sum(
                1 for record in project_records if record.get("kind") == _KIND_BY_ENTITY[entity]
            )
            for entity in ENTITY_NAMES
        }
        project_evidence_refs = sorted(
            {
                record["reference"]
                for record in project_records
                if record.get("kind") == "evidence_ref" and record.get("reference")
            }
        )
        project_summaries.append(
            {
                "project_id": project_id,
                "source_ids": sorted({record["source_id"] for record in project_records}),
                "source_status": _source_summaries(artifacts, all_records, project_id=project_id),
                "governance_gates": gates,
                "coverage": coverage,
                "contracts": contracts,
                "canons": canons,
                "task_outcomes": _task_outcomes(norm, project_records),
                "entity_counts": entity_counts,
                "evidence_refs": project_evidence_refs,
                "evidence_ref_count": len(project_evidence_refs),
                "last_observed": max(
                    (record["observed_at"] for record in project_records), default=None
                ),
            }
        )
        all_gates.extend(gates)
        all_coverage.extend(coverage)
    contracts_global, canons_global = _contract_canon_summary(norm, all_records)
    entity_counts_global = {entity: len(records_by_entity.get(entity, [])) for entity in ENTITY_NAMES}
    all_evidence_refs = sorted(
        {
            record["reference"]
            for record in records_by_entity.get("evidence_refs", [])
            if record.get("reference")
        }
    )
    return {
        "as_of": norm.as_of,
        "last_observed": max((record["observed_at"] for record in all_records), default=None),
        "projects": project_summaries,
        "sources": _source_summaries(artifacts, all_records, project_id=None),
        "governance_gates": sorted(all_gates, key=lambda row: (row["project_id"], row["gate"])),
        "coverage": sorted(all_coverage, key=lambda row: (row["project_id"], row["metric"])),
        "contracts": contracts_global,
        "canons": canons_global,
        "entity_counts": entity_counts_global,
        "evidence_refs": all_evidence_refs,
        "evidence_ref_count": len(all_evidence_refs),
    }


_KIND_BY_ENTITY = {
    "canon_refs": "canon_ref",
    "contract_refs": "contract_ref",
    "contract_revisions": "contract_revision",
    "contract_consumers": "contract_consumer",
    "architecture_checks": "architecture_check",
    "schema_observations": "schema_observation",
    "migration_checks": "migration_check",
    "coverage_reports": "coverage_report",
    "governance_results": "governance_result",
    "evidence_refs": "evidence_ref",
}

_FLAG_ISSUES = {
    "STALE": ("STALE_RECORD", "WARNING"),
    "HISTORICAL": ("HISTORICAL_RECORD", "WARNING"),
    "WRONG_CANDIDATE": ("WRONG_CANDIDATE", "ERROR"),
    "CANDIDATE_UNKNOWN": ("CANDIDATE_UNKNOWN", "WARNING"),
    "UNKNOWN_SOURCE_SHA": ("UNKNOWN_SOURCE_SHA", "WARNING"),
    "MISSING_EVIDENCE": ("MISSING_EVIDENCE", "WARNING"),
    "UNRESOLVED_LINEAGE": ("UNRESOLVED_LINEAGE", "WARNING"),
    "MISSING_COUNTS": ("COVERAGE_MISSING_COUNTS", "WARNING"),
    "ZERO_DENOMINATOR": ("COVERAGE_ZERO_DENOMINATOR", "WARNING"),
    "RUNTIME_DRIFT": ("RUNTIME_DRIFT", "WARNING"),
    "OBSERVED_AFTER_AS_OF": ("OBSERVED_AFTER_AS_OF", "WARNING"),
    "EVIDENCE_STALE": ("STALE_EVIDENCE", "WARNING"),
}

_SEVERITY_ORDER = {"ERROR": 0, "WARNING": 1, "INFO": 2}


def _build_data_integrity(
    norm: _Normalizer,
    records_by_entity: dict[str, list[dict[str, Any]]],
    sources: list[dict[str, Any]],
) -> dict[str, Any]:
    all_records = [
        record
        for entity in ENTITY_NAMES
        for record in records_by_entity.get(entity, [])
        if entity != "evidence_refs"
    ]
    issues: list[dict[str, Any]] = []
    seen_issues: set[tuple[str, str | None, str | None, str]] = set()
    for issue in norm.load_issues:
        key = (
            issue["code"],
            issue.get("source_id"),
            issue.get("record_id"),
            issue.get("message", ""),
        )
        if key in seen_issues:
            continue
        seen_issues.add(key)
        issues.append(issue)
    for record in all_records:
        for flag in record.get("flags", []):
            mapping = _FLAG_ISSUES.get(flag)
            if not mapping:
                continue
            code, severity = mapping
            message = f"{code}: {record['kind']} {record['record_id']}"
            key = (code, record["source_id"], record["record_id"], message)
            if key in seen_issues:
                continue
            seen_issues.add(key)
            issues.append(
                {
                    "code": code,
                    "severity": severity,
                    "message": message,
                    "source_id": record["source_id"],
                    "source_path": record["source_path"],
                    "record_id": record["record_id"],
                    "evidence_ref": record.get("evidence_ref"),
                }
            )
    for source in sources:
        if source["status"] == "INVALID":
            code = "INVALID_ARTIFACT"
            message = source.get("detail") or "invalid artifact"
            key = (code, source["source_id"], None, message)
            if key in seen_issues:
                continue
            seen_issues.add(key)
            issues.append(
                {
                    "code": code,
                    "severity": "ERROR",
                    "message": message,
                    "source_id": source["source_id"],
                    "source_path": source["source_path"],
                    "record_id": None,
                    "evidence_ref": None,
                }
            )
    issues.sort(
        key=lambda issue: (
            _SEVERITY_ORDER.get(issue["severity"], 9),
            issue["code"],
            issue.get("source_id") or "",
            issue.get("record_id") or "",
            issue.get("message") or "",
        )
    )
    schema_records = records_by_entity.get("schema_observations", [])
    checks = {
        "artifact_count": len(sources),
        "duplicate_artifacts_skipped": norm.duplicate_artifacts_skipped,
        "invalid_artifacts": sum(1 for source in sources if source["status"] == "INVALID"),
        "record_count": sum(len(records_by_entity.get(entity, [])) for entity in ENTITY_NAMES),
        "duplicate_records_deduped": norm.duplicate_records_deduped,
        "stale_records": sum(
            1 for r in all_records if r.get("freshness", {}).get("status") == "STALE"
        ),
        "historical_records": sum(
            1 for r in all_records if r.get("freshness", {}).get("status") == "HISTORICAL"
        ),
        "wrong_candidate_records": sum(
            1 for r in all_records if "WRONG_CANDIDATE" in r.get("flags", [])
        ),
        "unknown_candidate_records": sum(
            1 for r in all_records if "CANDIDATE_UNKNOWN" in r.get("flags", [])
        ),
        "unknown_source_sha_records": sum(
            1 for r in all_records if "UNKNOWN_SOURCE_SHA" in r.get("flags", [])
        ),
        "missing_evidence_records": sum(
            1 for r in all_records if "MISSING_EVIDENCE" in r.get("flags", [])
        ),
        "unresolved_lineage_records": sum(
            1 for r in all_records if "UNRESOLVED_LINEAGE" in r.get("flags", [])
        ),
        "coverage_missing_counts_records": sum(
            1 for r in all_records if "MISSING_COUNTS" in r.get("flags", [])
        ),
        "current_pass_eligible_records": sum(
            1 for entity in ENTITY_NAMES for r in records_by_entity.get(entity, []) if r.get("current_pass_eligible")
        ),
        "runtime_drift_observations": sum(
            1
            for r in schema_records
            if r.get("observation_scope") == "RUNTIME" and r.get("drift_status") == "DRIFT"
        ),
        "expected_schema_observations": sum(
            1 for r in schema_records if r.get("observation_scope") == "EXPECTED"
        ),
        "reproduced_schema_observations": sum(
            1 for r in schema_records if r.get("observation_scope") == "REPRODUCED"
        ),
    }
    return {
        "status": "ISSUES" if issues else "OK",
        "issues": issues,
        "checks": checks,
    }


def build_read_model(
    paths: Iterable[str | Path],
    *,
    as_of: str | None = None,
    candidate_sha: str | None = None,
    max_age_seconds: int = 86400,
) -> dict[str, Any]:
    """Build a deterministic ``alphadev.governance-telemetry/1`` read model."""

    normalized_as_of = _normalize_iso(as_of) if as_of else None
    if as_of and normalized_as_of is None:
        raise ValueError(f"invalid as_of timestamp: {as_of!r}")
    target_candidate: str | None = None
    if candidate_sha:
        target_candidate = _clean_sha(candidate_sha)
        if target_candidate is None:
            raise ValueError(f"invalid candidate_sha (expected 40-hex): {candidate_sha!r}")
    if isinstance(max_age_seconds, bool) or not isinstance(max_age_seconds, int) or max_age_seconds < 0:
        raise ValueError("max_age_seconds must be a non-negative integer")

    files = _expand_inputs(paths)
    loaded: list[dict[str, Any]] = []
    for path in files:
        try:
            raw = path.read_bytes()
        except OSError as exc:
            loaded.append(
                {
                    "path": path,
                    "error": f"read error: {exc}",
                    "raw_digest": None,
                }
            )
            continue
        raw_digest = _sha256_bytes(raw)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            loaded.append(
                {
                    "path": path,
                    "error": f"invalid JSON: {exc}",
                    "raw_digest": raw_digest,
                }
            )
            continue
        normalized = _normalize_artifact_data(data)
        if normalized is None:
            loaded.append(
                {
                    "path": path,
                    "error": "artifact root is not a JSON object",
                    "raw_digest": raw_digest,
                }
            )
            continue
        source_id = _source_id_for(normalized, path)
        digest = _canonical_digest(normalized)
        observed_at = _extract_observed_at(normalized)
        loaded.append(
            {
                "path": path,
                "data": normalized,
                "source_id": source_id,
                "digest": digest,
                "raw_digest": raw_digest,
                "observed_at": observed_at,
                "artifact_schema": _artifact_schema_for(normalized),
            }
        )

    # Deterministic ordering before dedupe: sort by source identity, digest, path.
    loaded.sort(
        key=lambda entry: (
            entry.get("source_id") or "",
            entry.get("digest") or entry.get("raw_digest") or "",
            str(entry.get("path")),
        )
    )
    unique_entries: list[dict[str, Any]] = []
    seen_artifacts: set[tuple[str, str]] = set()
    duplicate_artifacts = 0
    for entry in loaded:
        source_id = entry.get("source_id") or f"file:{entry['path'].name}"
        digest = entry.get("digest") or entry.get("raw_digest") or _sha256_bytes(str(entry["path"]).encode())
        key = (source_id, digest)
        if key in seen_artifacts:
            duplicate_artifacts += 1
            continue
        seen_artifacts.add(key)
        entry["source_id"] = source_id
        entry["dedupe_digest"] = digest
        unique_entries.append(entry)

    # Derive as_of from latest valid observation when not explicitly provided.
    if normalized_as_of is None:
        observations = [
            entry["observed_at"]
            for entry in unique_entries
            if entry.get("observed_at") and not entry.get("error")
        ]
        if observations:
            normalized_as_of = max(observations)

    norm = _Normalizer(
        as_of=normalized_as_of,
        target_candidate_sha=target_candidate,
        max_age_seconds=max_age_seconds,
    )
    norm.duplicate_artifacts_skipped = duplicate_artifacts
    artifacts: list[dict[str, Any]] = []
    for entry in unique_entries:
        path: Path = entry["path"]
        if entry.get("error"):
            artifact = {
                "invalid": True,
                "source_id": entry["source_id"],
                "source_path": str(path),
                "artifact_schema": None,
                "content_digest": entry.get("dedupe_digest"),
                "detail": entry["error"],
            }
            artifacts.append(artifact)
            norm.add_issue(
                "INVALID_ARTIFACT",
                "ERROR",
                entry["error"],
                source_id=entry["source_id"],
                source_path=str(path),
            )
            continue
        data = entry["data"]
        observed_at = entry.get("observed_at")
        if not observed_at:
            detail = "missing or invalid observed_at/generated_at timestamp"
            artifact = {
                "invalid": True,
                "source_id": entry["source_id"],
                "source_path": str(path),
                "artifact_schema": entry.get("artifact_schema"),
                "content_digest": entry["dedupe_digest"],
                "detail": detail,
            }
            artifacts.append(artifact)
            norm.add_issue(
                "MISSING_OBSERVED_AT",
                "ERROR",
                detail,
                source_id=entry["source_id"],
                source_path=str(path),
            )
            continue
        artifact_source_sha = _extract_source_sha(data) or "UNKNOWN"
        artifact_candidate = _extract_candidate_sha(data) or artifact_source_sha
        project_id = _extract_project(data)
        ctx = _context_for(
            path=path,
            source_id=entry["source_id"],
            content_digest=entry["dedupe_digest"],
            data=data,
            observed_at=observed_at,
            source_sha=artifact_source_sha,
            candidate_sha=artifact_candidate,
            artifact_schema=entry.get("artifact_schema"),
            project_id=project_id,
            max_age_seconds=max_age_seconds,
        )
        artifact = {
            "invalid": False,
            "ctx": ctx,
            "artifact_refs": ctx["evidence_refs"],
            "_norm": norm,
        }
        artifacts.append(artifact)
        _extract_artifact(norm, ctx, data)

    records_by_entity: dict[str, list[dict[str, Any]]] = {}
    for entity in ENTITY_NAMES:
        records_by_entity[entity] = sorted(
            norm.records[entity].values(), key=lambda record: record["record_id"]
        )

    sources = _build_sources(norm, artifacts, records_by_entity)
    summary = _build_summary(norm, records_by_entity, sources, artifacts)
    data_integrity = _build_data_integrity(norm, records_by_entity, sources)
    lineage = sorted(
        norm.lineage.values(),
        key=lambda entry: (
            entry["subject_type"],
            entry["subject_id"],
            entry["target_type"],
            entry["target"],
            entry["status"],
            entry["source_id"],
        ),
    )
    model = {
        "schema": SCHEMA,
        "as_of": norm.as_of,
        "filters": {
            "as_of": norm.as_of,
            "candidate_sha": norm.target_candidate_sha,
            "max_age_seconds": norm.max_age_seconds,
        },
        "sources": sources,
        "entities": records_by_entity,
        "lineage": lineage,
        "summary": summary,
        "data_integrity": data_integrity,
    }
    return model


def read_summary(model: dict[str, Any]) -> dict[str, Any]:
    """Return the stable dashboard summary section of a read model."""

    summary = model.get("summary")
    return summary if isinstance(summary, dict) else {}


def validate_read_model(model: Any) -> list[str]:
    """Structural/data-integrity validation for a normalized read model."""

    errors: list[str] = []
    if not isinstance(model, dict):
        return ["model must be a JSON object"]
    if model.get("schema") != SCHEMA:
        errors.append(f"schema must be {SCHEMA!r}")
    required_top = ("schema", "as_of", "filters", "sources", "entities", "lineage", "summary", "data_integrity")
    for key in required_top:
        if key not in model:
            errors.append(f"missing top-level field {key}")
    if model.get("as_of") is not None and not isinstance(model.get("as_of"), str):
        errors.append("as_of must be a UTC timestamp string or null")
    entities = model.get("entities")
    if not isinstance(entities, dict):
        errors.append("entities must be an object")
    else:
        for entity in ENTITY_NAMES:
            if entity not in entities or not isinstance(entities.get(entity), list):
                errors.append(f"entities.{entity} must be an array")
                continue
            for index, record in enumerate(entities[entity]):
                prefix = f"entities.{entity}[{index}]"
                if not isinstance(record, dict):
                    errors.append(f"{prefix} must be an object")
                    continue
                for field in (
                    "record_id",
                    "kind",
                    "project_id",
                    "source_id",
                    "source_path",
                    "source_sha",
                    "candidate_sha",
                    "observed_at",
                    "evidence_ref",
                    "evidence_status",
                    "evidence_refs",
                    "freshness",
                    "verification_status",
                    "current_pass_eligible",
                    "flags",
                    "provenance",
                ):
                    if field not in record:
                        errors.append(f"{prefix}: missing {field}")
                sha = record.get("source_sha")
                if not isinstance(sha, str) or not (sha == "UNKNOWN" or _SHA40_RE.match(sha)):
                    errors.append(f"{prefix}: invalid source_sha {sha!r}")
                observed = record.get("observed_at")
                if not isinstance(observed, str) or not re.match(
                    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", observed
                ):
                    errors.append(f"{prefix}: observed_at must be UTC Z timestamp")
                status = record.get("verification_status")
                if status not in VERIFICATION_STATUSES:
                    errors.append(f"{prefix}: invalid verification_status {status!r}")
                ev_status = record.get("evidence_status")
                if ev_status not in EVIDENCE_STATUSES:
                    errors.append(f"{prefix}: invalid evidence_status {ev_status!r}")
                freshness = record.get("freshness")
                if not isinstance(freshness, dict) or freshness.get("status") not in FRESHNESS_STATUSES:
                    errors.append(f"{prefix}: invalid freshness object")
    summary = model.get("summary")
    if not isinstance(summary, dict):
        errors.append("summary must be an object")
    else:
        for key in ("as_of", "last_observed", "projects", "sources", "governance_gates", "coverage", "contracts", "canons", "entity_counts", "evidence_refs", "evidence_ref_count"):
            if key not in summary:
                errors.append(f"summary: missing {key}")
    integrity = model.get("data_integrity")
    if not isinstance(integrity, dict):
        errors.append("data_integrity must be an object")
    else:
        if integrity.get("status") not in ("OK", "ISSUES", "UNKNOWN"):
            errors.append("data_integrity.status invalid")
        if not isinstance(integrity.get("issues"), list) or not isinstance(integrity.get("checks"), dict):
            errors.append("data_integrity issues/checks missing")
    return errors


# ---------------------------------------------------------------------------
# rendering / CLI
# ---------------------------------------------------------------------------


def _render_human(model: dict[str, Any]) -> str:
    lines = [
        f"AlphaDev Governance Telemetry ({model['schema']})",
        f"as_of: {model.get('as_of') or 'UNKNOWN'}",
        f"sources: {len(model.get('sources', []))}",
        "entities: "
        + ", ".join(
            f"{entity}={len(model.get('entities', {}).get(entity, []))}" for entity in ENTITY_NAMES
        ),
    ]
    summary = model.get("summary", {})
    gates = summary.get("governance_gates", [])
    if gates:
        lines.append("governance gates:")
        for row in gates:
            lines.append(
                f"  - {row['project_id']} {row['gate']}: status={row['status']} "
                f"current_candidate_pass={str(row['current_candidate_pass']).lower()} "
                f"records={row['total_records']}"
            )
    coverage = summary.get("coverage", [])
    if coverage:
        lines.append("coverage:")
        for row in coverage:
            value = (
                f"{row['percent']}% ({row['covered']}/{row['total']})"
                if row["percent"] is not None
                else "UNKNOWN"
            )
            lines.append(
                f"  - {row['project_id']} {row['metric']}: {row['status']} {value} "
                f"reports={row['report_count']}"
            )
    contracts = summary.get("contracts", {})
    lines.append(
        f"contracts: status={contracts.get('status')} refs={contracts.get('contract_refs')} "
        f"revisions={contracts.get('revisions')} consumers={contracts.get('consumers')} "
        f"resolved_to_git={contracts.get('resolved_to_git')} unresolved={contracts.get('unresolved_lineage')}"
    )
    canons = summary.get("canons", {})
    lines.append(f"canons: status={canons.get('status')} refs={canons.get('canon_refs')}")
    integrity = model.get("data_integrity", {})
    lines.append(
        f"data_integrity: {integrity.get('status')} issues={len(integrity.get('issues', []))}"
    )
    return "\n".join(lines) + "\n"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="governance_data.py",
        description="Read-only governance telemetry normalizer (alphadev.governance-telemetry/1).",
    )
    parser.add_argument("inputs", nargs="+", help="JSON receipt/artifact files or directories")
    parser.add_argument(
        "--as-of",
        default=None,
        metavar="ISO",
        help="explicit UTC as-of timestamp for freshness/candidate evaluation (default: latest observed_at)",
    )
    parser.add_argument(
        "--candidate-sha",
        default=None,
        metavar="SHA",
        help="expected candidate commit SHA (40-hex); mismatched/stale records are excluded from current PASS",
    )
    parser.add_argument(
        "--max-age-seconds",
        type=int,
        default=86400,
        help="maximum allowed age in seconds before an artifact is STALE (default: 86400)",
    )
    parser.add_argument(
        "--output",
        default=None,
        metavar="PATH",
        help="write deterministic JSON read model atomically to PATH",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="emit deterministic JSON read model to stdout",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        model = build_read_model(
            args.inputs,
            as_of=args.as_of,
            candidate_sha=args.candidate_sha,
            max_age_seconds=args.max_age_seconds,
        )
    except (ValueError, OSError) as exc:
        sys.stderr.write(f"error: {_sanitize(exc, 400)}\n")
        return 2
    payload = json.dumps(model, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        output_path = Path(args.output).expanduser()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = output_path.with_suffix(output_path.suffix + ".tmp")
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(output_path)
        if not args.as_json:
            sys.stdout.write(_render_human(model))
            sys.stdout.write(f"\nRead model written: {output_path}\n")
            return 0
    if args.as_json:
        sys.stdout.write(payload)
    elif not args.output:
        sys.stdout.write(_render_human(model))
    return 0


if __name__ == "__main__":
    sys.exit(main())
