#!/usr/bin/env python3
"""AlphaDev Governance Console view-model renderer and read-only local server (AD-07-UI V4).

Stdlib-only Python 3.15 tool. Renders a deterministic ``alphadev.console-view-model/1``
JSON document from:

- governance telemetry read model (``alphadev.governance-telemetry/1``, output of
  ``tools/governance_data.py``)
- optional analytics snapshot (``alphadev-analytics.snapshot/v1``)
- optional coverage receipts (``alphadev.coverage-receipt/1``)
- optional engineering quality receipts (``alpha-wiki.engineering-quality.v1``)

Missing inputs produce explicit ``UNKNOWN`` / ``NOT_RUN`` / ``PARTIAL`` /
``DISCONNECTED`` states; ``UNKNOWN`` is never zero and ``NOT_RUN`` is never ``PASS``.
Every metric carries provenance (source IDs, evidence refs, exact source/candidate
SHA or explicit ``UNKNOWN``, observed_at, freshness) plus drill-down references to
source files, contracts, canons, SHAs, rules, artifacts and evidence.

``serve`` exposes the static ``console/`` assets and ``/api/view-model`` on loopback
only with a small allowlist of paths. It never makes outbound network calls, never
writes to source paths, and only writes the explicit ``--output`` path during
``render``. No scoring, ranking or leaderboard is computed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "alphadev.console-view-model/1"
TELEMETRY_SCHEMA = "alphadev.governance-telemetry/1"
ANALYTICS_SCHEMA = "alphadev-analytics.snapshot/v1"
COVERAGE_SCHEMA = "alphadev.coverage-receipt/1"
QUALITY_SCHEMA = "alpha-wiki.engineering-quality.v1"
EVIDENCE_INDEX_SCHEMA = "alpha-wiki.operations.evidence-index/v1"
QUALIFICATION_SCHEMA = "alphadev.governance-qualification/1"
DATA_BOUNDARIES_SCHEMA = "alphadev.data-boundaries.receipt/v1"
MODULE_ARCH_SCHEMA = "alphadev.module-architecture-receipt/v1"
ARCHITECTURE_SCHEMA = "alphadev.engineering-architecture/1"
SOLID_SCHEMA = "alphadev.solid-engineering-receipt/v1"
CANON_REGISTRY_SCHEMA = "alphadev.canon-registry/1"
CANON_VALIDATION_SCHEMA = "alphadev.canon-registry-receipt/1"
SERVICE_CONNECTIVITY_SCHEMA = "alphadev.service-connectivity/1"
MAX_LOCAL_ARTIFACT_BYTES = 64 * 1024 * 1024
LOCAL_SOURCE_PREFIX = "local-collector"

DEFAULT_MAX_AGE_SECONDS = 86400
MAX_ROWS = 100
MAX_REFS = 16
MAX_EVIDENCE_REFS = 12
DEFAULT_HOST = "127.0.0.1"
LOOPBACK_HOSTS = {"127.0.0.1": "127.0.0.1", "localhost": "127.0.0.1", "::1": "::1"}
REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONSOLE_DIR = REPO_ROOT / "console"

SCREENS = (
    ("overview", "Overview"),
    ("code", "Code"),
    ("agents", "Agents"),
    ("models", "Models"),
)

CRITICAL_GATES = (
    "financial_integrity",
    "security",
    "architecture_integrity",
    "mandatory_acceptance_criteria",
    "exact_sha_evidence_integrity",
    "mandatory_tests",
    "required_independent_review",
    "production_authorization",
    "critical_false_safe",
    "unauthorized_external_effects",
)

QUALITY_METRICS = (
    ("Q01", "Task Accuracy"),
    ("Q02", "First-Pass Acceptance"),
    ("Q03", "Code Quality"),
    ("Q04", "Architecture Compliance"),
    ("Q05", "Code Conciseness"),
    ("Q06", "Product Quality"),
    ("Q07", "Context Retention"),
    ("Q08", "Context Accuracy"),
    ("Q09", "Iteration Count"),
    ("Q10", "Regression Prevention"),
    ("Q11", "Knowledge Reuse"),
    ("Q12", "Goal Completion"),
    ("Q13", "Operator Intervention"),
    ("Q14", "Technical Debt Delta"),
    ("Q15", "Engineering Continuity"),
)

MEASUREMENT_STATUSES = {
    "VALUE",
    "PARTIAL",
    "PASS",
    "FAIL",
    "UNKNOWN",
    "NOT_RUN",
    "NOT_APPLICABLE",
    "STALE",
    "BLOCKED",
    "DISCONNECTED",
    "INVALID",
}
SCREEN_STATES = ("OK", "PARTIAL", "UNKNOWN", "NOT_RUN", "STALE", "DISCONNECTED", "INVALID")
MISSING_DISPLAY_STATUSES = {
    "UNKNOWN",
    "NOT_RUN",
    "DISCONNECTED",
    "INVALID",
    "NOT_APPLICABLE",
    "BLOCKED",
    "STALE",
}
EVIDENCE_STATUSES = {"VERIFIED", "PRESENT", "MISSING", "STALE", "UNKNOWN"}
FRESHNESS_STATUSES = {"CURRENT", "STALE", "HISTORICAL", "UNKNOWN"}

FORBIDDEN_SCORING_KEYS = {
    "rank",
    "ranking",
    "rankings",
    "score",
    "scores",
    "quality_score",
    "composite_score",
    "overall_score",
    "agent_score",
    "leaderboard",
    "leaderboards",
}

_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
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


# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------


def _sanitize(value: Any, limit: int = 400) -> str:
    text = re.sub(r"\s+", " ", str(value if value is not None else "")).strip()
    for pattern, replacement in _CREDENTIAL_PATTERNS:
        text = pattern.sub(replacement, text)
    if limit and len(text) > limit:
        text = text[: max(0, limit - 1)] + "…"
    return text


def _text_or_none(value: Any, limit: int = 400) -> str | None:
    if value is None:
        return None
    text = _sanitize(value, limit)
    return text or None


def _sha_or_unknown(value: Any) -> str:
    if isinstance(value, str) and _SHA40_RE.match(value):
        return value
    return "UNKNOWN"


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not _TS_RE.match(value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _normalize_ts(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if _TS_RE.match(text):
        return text
    parsed = _parse_ts(text)
    if parsed is not None:
        return parsed.strftime("%Y-%m-%dT%H:%M:%SZ")
    # Accept ISO timestamps with fractional seconds/offsets and normalize to UTC Z.
    candidate = text.replace("Z", "+00:00") if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _empty_freshness(
    *,
    status: str = "UNKNOWN",
    as_of: str | None = None,
    observed_at: str | None = None,
    age_seconds: int | None = None,
    max_age_seconds: int | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    if status not in FRESHNESS_STATUSES:
        status = "UNKNOWN"
    return {
        "status": status,
        "as_of": as_of,
        "observed_at": observed_at,
        "age_seconds": age_seconds,
        "max_age_seconds": max_age_seconds,
        "reason": reason,
    }


def _compute_freshness(
    observed_at: Any,
    as_of: Any,
    max_age_seconds: Any,
    *,
    reason: str | None = None,
) -> dict[str, Any]:
    observed = _normalize_ts(observed_at)
    reference = _normalize_ts(as_of)
    max_age = max_age_seconds if isinstance(max_age_seconds, int) and not isinstance(max_age_seconds, bool) and max_age_seconds >= 0 else None
    if observed is None or reference is None:
        return _empty_freshness(
            status="UNKNOWN",
            as_of=reference,
            observed_at=observed,
            max_age_seconds=max_age,
            reason=reason or "observation or reference timestamp unavailable",
        )
    obs_dt = _parse_ts(observed)
    ref_dt = _parse_ts(reference)
    if obs_dt is None or ref_dt is None:
        return _empty_freshness(status="UNKNOWN", as_of=reference, observed_at=observed, max_age_seconds=max_age, reason=reason)
    age = int((ref_dt - obs_dt).total_seconds())
    if age < 0:
        age = 0
    if max_age is None:
        return _empty_freshness(status="UNKNOWN", as_of=reference, observed_at=observed, age_seconds=age, reason=reason or "max_age_seconds unavailable")
    status = "CURRENT" if age <= max_age else "STALE"
    return _empty_freshness(
        status=status,
        as_of=reference,
        observed_at=observed,
        age_seconds=age,
        max_age_seconds=max_age,
        reason=reason,
    )


def _normalize_freshness(raw: Any, fallback: dict[str, Any] | None = None) -> dict[str, Any]:
    base = dict(fallback) if isinstance(fallback, dict) else _empty_freshness()
    if not isinstance(raw, dict):
        return _empty_freshness(
            status=base.get("status", "UNKNOWN"),
            as_of=base.get("as_of"),
            observed_at=base.get("observed_at"),
            age_seconds=base.get("age_seconds"),
            max_age_seconds=base.get("max_age_seconds"),
            reason=base.get("reason"),
        )
    status_raw = str(raw.get("status") or "UNKNOWN").upper()
    status = {"FRESH": "CURRENT", "OK": "CURRENT"}.get(status_raw, status_raw)
    if status not in FRESHNESS_STATUSES:
        status = "UNKNOWN"
    observed = _normalize_ts(raw.get("observed_at") or raw.get("observed_at_utc")) or base.get("observed_at")
    as_of = _normalize_ts(raw.get("as_of") or raw.get("as_of_utc")) or base.get("as_of")
    age = raw.get("age_seconds")
    if not isinstance(age, int) or isinstance(age, bool) or age < 0:
        age = base.get("age_seconds")
    max_age = raw.get("max_age_seconds")
    if isinstance(max_age, bool) or not isinstance(max_age, (int, float)):
        max_age = base.get("max_age_seconds")
    if isinstance(max_age, float) and max_age.is_integer():
        max_age = int(max_age)
    elif isinstance(max_age, float):
        max_age = int(max_age)
    if not isinstance(max_age, int) or max_age < 0:
        max_age = None
    reason = raw.get("reason")
    if reason is not None:
        reason = _sanitize(reason, 200)
    return _empty_freshness(
        status=status,
        as_of=as_of,
        observed_at=observed,
        age_seconds=age if isinstance(age, int) else None,
        max_age_seconds=max_age,
        reason=reason if reason is not None else base.get("reason"),
    )


def _fmt_number(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return str(value)
        if value.is_integer():
            return str(int(value))
        return f"{value:.4f}".rstrip("0").rstrip(".")
    return str(value)


def _format_display(value: Any, unit: str | None, status: str) -> str:
    if value is None:
        return status
    if isinstance(value, str):
        base = value
    else:
        base = _fmt_number(value)
        if unit == "percent":
            base = f"{base}%"
        elif unit == "usd":
            base = f"${base}"
        elif unit:
            base = f"{base} {unit}"
    if status not in ("VALUE", "PASS", "FAIL"):
        base = f"{base} ({status})"
    return base


def _coerce_status(value: Any, default: str = "UNKNOWN") -> str:
    if isinstance(value, str):
        status = value.strip().upper()
        if status in MEASUREMENT_STATUSES:
            return status
    return default


def _dedupe_sorted(items: Iterable[Any]) -> list[Any]:
    seen: set[Any] = set()
    result: list[Any] = []
    for item in items:
        if item is None:
            continue
        try:
            if item in seen:
                continue
        except TypeError:
            key = json.dumps(item, sort_keys=True, default=str)
            if key in seen:
                continue
            seen.add(key)
            result.append(item)
            continue
        seen.add(item)
        result.append(item)
    return sorted(result, key=lambda value: str(value))


def _strip_scoring(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _strip_scoring(item)
            for key, item in value.items()
            if str(key).lower() not in FORBIDDEN_SCORING_KEYS
        }
    if isinstance(value, list):
        return [_strip_scoring(item) for item in value]
    return value


def _clean_ref(ref: dict[str, Any]) -> dict[str, Any] | None:
    kind = ref.get("kind")
    target = ref.get("ref")
    if not isinstance(kind, str) or not kind:
        return None
    if target is None:
        return None
    target_text = _sanitize(target, 500)
    if not target_text:
        return None
    out: dict[str, Any] = {"kind": kind, "ref": target_text}
    for key in (
        "label",
        "status",
        "path",
        "sha",
        "rule",
        "contract_id",
        "canon_id",
        "artifact",
        "evidence_ref",
        "source_sha",
        "line",
    ):
        value = ref.get(key)
        if value is None:
            continue
        if key == "line":
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                out[key] = value
        elif key == "label":
            text = _text_or_none(value, 200)
            if text:
                out[key] = text
        elif key == "line" or key == "status":
            text = _text_or_none(value, 100)
            if text:
                out[key] = text
        else:
            text = _text_or_none(value, 500)
            if text:
                out[key] = text
    return out


def _merge_refs(refs: Iterable[dict[str, Any]], limit: int = MAX_REFS) -> list[dict[str, Any]]:
    seen: set[tuple[str, str, str | None]] = set()
    result: list[dict[str, Any]] = []
    for ref in refs:
        cleaned = _clean_ref(ref)
        if cleaned is None:
            continue
        key = (cleaned["kind"], cleaned["ref"], cleaned.get("label"))
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
        if len(result) >= limit:
            break
    return result


def _drilldown(summary: str | None, refs: Iterable[dict[str, Any]]) -> dict[str, Any]:
    merged = _merge_refs(refs)
    if not merged:
        merged = [{"kind": "record", "ref": "UNKNOWN"}]
    return {"summary": _text_or_none(summary, 500), "references": merged}


def _provenance(
    *,
    source_ids: Iterable[Any] = (),
    source_paths: Iterable[Any] = (),
    evidence_refs: Iterable[Any] = (),
    source_shas: Iterable[Any] = (),
    candidate_shas: Iterable[Any] = (),
    observed_at: Any = None,
    freshness: Any = None,
    content_digests: Iterable[Any] = (),
    candidate_match: Any = None,
    stale: Any = None,
) -> dict[str, Any]:
    src_ids = _dedupe_sorted(str(v) for v in source_ids if v)
    paths = _dedupe_sorted(str(v) for v in source_paths if isinstance(v, str) and v)
    evidence = _dedupe_sorted(str(v) for v in evidence_refs if isinstance(v, str) and v)
    if len(evidence) > MAX_EVIDENCE_REFS:
        evidence = evidence[:MAX_EVIDENCE_REFS]
    shas = _dedupe_sorted(_sha_or_unknown(v) for v in source_shas if v is not None)
    if not shas:
        shas = ["UNKNOWN"]
    cand = _dedupe_sorted(_sha_or_unknown(v) for v in candidate_shas if v is not None)
    if not cand:
        cand = ["UNKNOWN"]
    real_shas = [s for s in shas if s != "UNKNOWN"] + [s for s in cand if s != "UNKNOWN"]
    total_shas = len(shas) + len(cand)
    unknown_shas = len([s for s in shas if s == "UNKNOWN"]) + len([s for s in cand if s == "UNKNOWN"])
    if not real_shas:
        sha_status = "UNKNOWN"
    elif unknown_shas > 0:
        sha_status = "PARTIAL"
    else:
        sha_status = "VALUE"
    digests = _dedupe_sorted(str(v) for v in content_digests if isinstance(v, str) and _SHA256_RE.match(v))
    norm_fresh = _normalize_freshness(freshness)
    if stale is None:
        stale = norm_fresh.get("status") == "STALE"
    observed = _normalize_ts(observed_at) or norm_fresh.get("observed_at")
    if norm_fresh.get("observed_at") is None and observed is not None:
        norm_fresh["observed_at"] = observed
    return {
        "source_ids": src_ids,
        "source_paths": paths,
        "evidence_refs": evidence,
        "source_shas": shas,
        "candidate_shas": cand,
        "observed_at": observed,
        "freshness": norm_fresh,
        "stale": bool(stale) if stale is not None else None,
        "candidate_match": candidate_match if isinstance(candidate_match, bool) else None,
        "content_digests": digests,
        "sha_status": sha_status,
    }


def _measurement(
    mid: str,
    label: str,
    value: Any,
    unit: str | None,
    status: str,
    provenance: dict[str, Any],
    drilldown: dict[str, Any],
    notes: Iterable[Any] = (),
    *,
    display: str | None = None,
) -> dict[str, Any]:
    status = _coerce_status(status, "UNKNOWN")
    if value is not None and not isinstance(value, (bool, int, float, str)):
        value = _sanitize(value, 400)
    if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
        value = None
        status = "UNKNOWN"
    if value is None and status == "VALUE":
        # A VALUE measurement requires an actual value; UNKNOWN is not zero.
        status = "UNKNOWN"
    note_list = []
    for note in notes:
        if note is None:
            continue
        text = _sanitize(note, 400)
        if text:
            note_list.append(text)
    note_list = _dedupe_sorted(note_list)
    if display is None:
        display = _format_display(value, unit, status)
    return {
        "id": _sanitize(mid, 120),
        "label": _sanitize(label, 200),
        "value": value,
        "unit": _text_or_none(unit, 80) if unit is not None else None,
        "status": status,
        "display": _sanitize(display, 300),
        "provenance": provenance,
        "drilldown": drilldown,
        "notes": note_list,
    }


def _is_scalar(value: Any) -> bool:
    return value is None or isinstance(value, (bool, int, float, str))


# ---------------------------------------------------------------------------
# input loading
# ---------------------------------------------------------------------------


@dataclass
class InputSource:
    source_id: str
    kind: str
    path: str
    expected_schema: str
    schema: str | None = None
    status: str = "UNKNOWN"
    observed_at: str | None = None
    freshness: dict[str, Any] = field(default_factory=_empty_freshness)
    content_digest: str | None = None
    source_shas: list[str] = field(default_factory=lambda: ["UNKNOWN"])
    candidate_shas: list[str] = field(default_factory=lambda: ["UNKNOWN"])
    evidence_refs: list[str] = field(default_factory=list)
    detail: str | None = None
    data: dict[str, Any] | None = None
    valid: bool = False
    provided: bool = False
    project_ids: list[str] = field(default_factory=list)
    candidate_match: bool | None = None

    def public_row(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "kind": self.kind,
            "path": self.path,
            "schema": self.expected_schema,
            "status": self.status,
            "observed_at": self.observed_at,
            "freshness": self.freshness,
            "content_digest": self.content_digest,
            "source_shas": self.source_shas,
            "candidate_shas": self.candidate_shas,
            "evidence_refs": self.evidence_refs,
            "project_ids": self.project_ids,
            "detail": self.detail,
        }


def _validate_telemetry(data: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for key in ("schema", "as_of", "filters", "sources", "entities", "lineage", "summary", "data_integrity"):
        if key not in data:
            errors.append(f"missing required field {key}")
    if not isinstance(data.get("sources"), list):
        errors.append("sources must be an array")
    entities = data.get("entities")
    if not isinstance(entities, dict):
        errors.append("entities must be an object")
    else:
        for key in (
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
        ):
            if not isinstance(entities.get(key), list):
                errors.append(f"entities.{key} must be an array")
    if not isinstance(data.get("summary"), dict):
        errors.append("summary must be an object")
    if not isinstance(data.get("data_integrity"), dict):
        errors.append("data_integrity must be an object")
    return errors


def _validate_analytics(data: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for key in (
        "schema",
        "generated_at_utc",
        "filters",
        "source_status",
        "entities",
        "lineage",
        "metrics",
        "quality",
        "benchmarks",
        "evidence",
    ):
        if key not in data:
            errors.append(f"missing required field {key}")
    entities = data.get("entities")
    if not isinstance(entities, dict):
        errors.append("entities must be an object")
    else:
        for key in (
            "projects",
            "tasks",
            "agent_runs",
            "sessions",
            "models",
            "commits",
            "merge_requests",
            "pipelines",
            "acceptance_evidence",
        ):
            if not isinstance(entities.get(key), list):
                errors.append(f"entities.{key} must be an array")
    metrics = data.get("metrics")
    if not isinstance(metrics, dict):
        errors.append("metrics must be an object")
    else:
        for key in ("overview", "code", "agents", "models"):
            if not isinstance(metrics.get(key), dict):
                errors.append(f"metrics.{key} must be an object")
    if not isinstance(data.get("quality"), dict):
        errors.append("quality must be an object")
    if not isinstance(data.get("benchmarks"), list):
        errors.append("benchmarks must be an array")
    if not isinstance(data.get("source_status"), list):
        errors.append("source_status must be an array")
    return errors


def _validate_quality_receipt(data: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for key in (
        "schema",
        "generated_at_utc",
        "task_id",
        "project",
        "source_sha",
        "candidate_sha",
        "weights",
        "metrics",
        "critical_gates",
        "quality_verdict",
        "resource_verdict",
        "verdict",
        "evidence",
    ):
        if key not in data:
            errors.append(f"missing required field {key}")
    metrics = data.get("metrics")
    if not isinstance(metrics, dict):
        errors.append("metrics must be an object")
    else:
        for qid, _ in QUALITY_METRICS:
            if not isinstance(metrics.get(qid), dict):
                errors.append(f"metrics.{qid} missing")
    gates = data.get("critical_gates")
    if not isinstance(gates, dict):
        errors.append("critical_gates must be an object")
    if not isinstance(data.get("evidence"), list) or not data.get("evidence"):
        errors.append("evidence must be a non-empty array")
    return errors


def _validate_coverage_receipt(data: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for key in (
        "schema",
        "receipt_id",
        "project_id",
        "repository_id",
        "source_sha",
        "baseline_sha",
        "test_suite",
        "tool",
        "summary",
        "breakouts",
        "changed_lines",
        "exclusions",
        "policy",
        "critical_modules",
        "baseline_delta",
        "regression_flag",
        "gate_checks",
        "gate_status",
        "status",
        "evidence_ref",
        "observed_at_utc",
        "freshness",
        "verification",
        "duplicates",
        "diagnostics",
    ):
        if key not in data:
            errors.append(f"missing required field {key}")
    if not isinstance(data.get("summary"), dict):
        errors.append("summary must be an object")
    if not isinstance(data.get("breakouts"), dict):
        errors.append("breakouts must be an object")
    if not isinstance(data.get("changed_lines"), dict):
        errors.append("changed_lines must be an object")
    if _normalize_ts(data.get("observed_at_utc")) is None:
        errors.append("observed_at_utc must be a UTC timestamp")
    return errors


_VALIDATORS = {
    "governance_telemetry": _validate_telemetry,
    "analytics_snapshot": _validate_analytics,
    "coverage_receipt": _validate_coverage_receipt,
    "quality_receipt": _validate_quality_receipt,
}

_EXPECTED_SCHEMA = {
    "governance_telemetry": TELEMETRY_SCHEMA,
    "analytics_snapshot": ANALYTICS_SCHEMA,
    "coverage_receipt": COVERAGE_SCHEMA,
    "quality_receipt": QUALITY_SCHEMA,
}


def _load_input(kind: str, path: str | Path | None) -> InputSource:
    expected = _EXPECTED_SCHEMA[kind]
    if path is None:
        placeholder_status = "NOT_RUN" if kind in ("coverage_receipt", "quality_receipt") else "MISSING"
        detail = {
            "governance_telemetry": "Governance telemetry input not provided; telemetry-dependent values are UNKNOWN.",
            "analytics_snapshot": "Analytics snapshot not provided; analytics-dependent values are UNKNOWN.",
            "coverage_receipt": "No coverage receipts provided; coverage receipts state is NOT_RUN.",
            "quality_receipt": "No quality receipts provided; quality state is NOT_RUN.",
        }[kind]
        return InputSource(
            source_id=f"{kind}:not-provided",
            kind=kind,
            path="(not provided)",
            expected_schema=expected,
            schema=expected,
            status=placeholder_status,
            freshness=_empty_freshness(reason="source not provided"),
            detail=detail,
            valid=False,
            provided=False,
        )
    path_str = str(path)
    source = InputSource(
        source_id=f"{kind}:{path_str}",
        kind=kind,
        path=path_str,
        expected_schema=expected,
        provided=True,
    )
    target = Path(path_str).expanduser()
    if not target.exists():
        source.status = "MISSING"
        source.detail = "Input path not found."
        source.freshness = _empty_freshness(reason="input path not found")
        return source
    if target.is_dir():
        source.status = "INVALID"
        source.detail = "Expected a JSON file, got a directory."
        source.freshness = _empty_freshness(reason="expected file")
        return source
    try:
        raw = target.read_bytes()
    except OSError as exc:
        source.status = "INVALID"
        source.detail = _sanitize(f"Unable to read input: {exc}", 300)
        source.freshness = _empty_freshness(reason="unreadable input")
        return source
    source.content_digest = _sha256_hex(raw)
    try:
        decoded = raw.decode("utf-8")
        data = json.loads(decoded)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        source.status = "INVALID"
        source.detail = _sanitize(f"Invalid JSON input: {exc}", 300)
        source.freshness = _empty_freshness(reason="invalid JSON")
        return source
    if not isinstance(data, dict):
        source.status = "INVALID"
        source.detail = "Input JSON must be an object."
        source.freshness = _empty_freshness(reason="JSON root is not an object")
        return source
    schema = data.get("schema")
    source.schema = schema if isinstance(schema, str) else None
    if schema != expected:
        source.status = "INVALID"
        source.detail = _sanitize(f"Unsupported schema {schema!r}; expected {expected!r}.", 300)
        source.freshness = _empty_freshness(reason="schema mismatch")
        return source
    errors = _VALIDATORS[kind](data)
    if errors:
        source.status = "INVALID"
        source.detail = _sanitize("Input validation failed: " + "; ".join(errors[:4]), 350)
        source.freshness = _empty_freshness(reason="validation failed")
        return source
    source.data = data
    source.valid = True
    source.status = "OK"
    _fill_source_metadata(source, data)
    return source


def _fill_source_metadata(source: InputSource, data: dict[str, Any]) -> None:
    kind = source.kind
    if kind == "governance_telemetry":
        summary = data.get("summary") if isinstance(data.get("summary"), dict) else {}
        source.observed_at = _normalize_ts(summary.get("last_observed") or data.get("as_of"))
        source_shas = []
        candidate_shas = []
        evidence_refs = []
        for row in data.get("sources") or []:
            if not isinstance(row, dict):
                continue
            if isinstance(row.get("source_sha"), str):
                source_shas.append(row["source_sha"])
            if isinstance(row.get("candidate_sha"), str):
                candidate_shas.append(row["candidate_sha"])
            for ref in row.get("evidence_refs") or []:
                if isinstance(ref, str):
                    evidence_refs.append(ref)
        for ref in summary.get("evidence_refs") or []:
            if isinstance(ref, str):
                evidence_refs.append(ref)
        source.source_shas = _dedupe_sorted(_sha_or_unknown(s) for s in source_shas) or ["UNKNOWN"]
        source.candidate_shas = _dedupe_sorted(_sha_or_unknown(s) for s in candidate_shas) or ["UNKNOWN"]
        source.evidence_refs = _dedupe_sorted(evidence_refs)[:MAX_EVIDENCE_REFS]
        projects = summary.get("projects") if isinstance(summary.get("projects"), list) else []
        source.project_ids = _dedupe_sorted(
            row.get("project_id") for row in projects if isinstance(row, dict) and isinstance(row.get("project_id"), str)
        )
        entity_counts = summary.get("entity_counts") if isinstance(summary.get("entity_counts"), dict) else {}
        record_total = sum(v for v in entity_counts.values() if isinstance(v, int))
        source.detail = _sanitize(
            f"Governance telemetry read model; artifacts={len(data.get('sources') or [])}; records={record_total}.",
            300,
        )
    elif kind == "analytics_snapshot":
        source.observed_at = _normalize_ts(data.get("generated_at_utc"))
        source.source_shas = ["UNKNOWN"]
        candidate_shas: list[str] = []
        for bench in data.get("benchmarks") or []:
            if isinstance(bench, dict):
                for key in ("candidate_sha", "baseline_sha"):
                    if isinstance(bench.get(key), str):
                        candidate_shas.append(bench[key])
        source.candidate_shas = _dedupe_sorted(_sha_or_unknown(s) for s in candidate_shas) or ["UNKNOWN"]
        evidence_refs = []
        for entry in data.get("evidence") or []:
            if isinstance(entry, dict) and isinstance(entry.get("reference"), str):
                evidence_refs.append(entry["reference"])
        source.evidence_refs = _dedupe_sorted(evidence_refs)[:MAX_EVIDENCE_REFS]
        filters = data.get("filters") if isinstance(data.get("filters"), dict) else {}
        projects = filters.get("projects") if isinstance(filters.get("projects"), list) else []
        if not projects:
            projects = [
                item.get("project_id")
                for item in (data.get("entities", {}).get("projects") or [])
                if isinstance(item, dict) and isinstance(item.get("project_id"), str)
            ]
        source.project_ids = _dedupe_sorted(p for p in projects if isinstance(p, str))
        source.detail = _sanitize(
            "Analytics snapshot read model; projects="
            f"{len(source.project_ids)}; snapshot does not declare a single source SHA (provenance uses UNKNOWN).",
            300,
        )
    elif kind == "coverage_receipt":
        source.observed_at = _normalize_ts(data.get("observed_at_utc"))
        source.source_shas = [_sha_or_unknown(data.get("source_sha"))]
        source.candidate_shas = [_sha_or_unknown(data.get("source_sha"))]
        refs = [data.get("evidence_ref"), data.get("artifact_ref")]
        source.evidence_refs = _dedupe_sorted(r for r in refs if isinstance(r, str))
        source.project_ids = [data["project_id"]] if isinstance(data.get("project_id"), str) else []
        source.detail = _sanitize(
            f"Coverage receipt {data.get('receipt_id')}; status={data.get('status')}; gate_status={data.get('gate_status')}; "
            f"report_count=1.",
            300,
        )
    elif kind == "quality_receipt":
        source.observed_at = _normalize_ts(data.get("generated_at_utc"))
        source.source_shas = [_sha_or_unknown(data.get("source_sha"))]
        source.candidate_shas = [_sha_or_unknown(data.get("candidate_sha"))]
        refs = []
        for entry in data.get("evidence") or []:
            if isinstance(entry, dict) and isinstance(entry.get("reference"), str):
                refs.append(entry["reference"])
        source.evidence_refs = _dedupe_sorted(refs)
        source.project_ids = [data["project"]] if isinstance(data.get("project"), str) else []
        source.detail = _sanitize(
            f"Quality receipt task={data.get('task_id')}; verdict={data.get('verdict')}; "
            f"quality_verdict={data.get('quality_verdict')}; resource_verdict={data.get('resource_verdict')}.",
            300,
        )


def _collect_paths(values: list[str] | None) -> list[Path]:
    paths: list[Path] = []
    for value in values or []:
        target = Path(value).expanduser()
        if target.is_dir():
            for child in sorted(target.glob("*.json"), key=lambda p: str(p)):
                if child.is_file():
                    paths.append(child)
        else:
            paths.append(target)
    # Deterministic unique ordering by string path.
    unique: dict[str, Path] = {}
    for item in paths:
        unique[str(item)] = item
    return [unique[key] for key in sorted(unique)]


class _Ctx:
    def __init__(
        self,
        telemetry_src: InputSource,
        analytics_src: InputSource,
        coverage_srcs: list[InputSource],
        quality_srcs: list[InputSource],
        *,
        as_of: str | None,
        max_age_seconds: int,
        dataset_label: str | None,
        candidate_sha: str | None = None,
        local: dict[str, Any] | None = None,
    ) -> None:
        self.telemetry_src = telemetry_src
        self.analytics_src = analytics_src
        self.coverage_srcs = coverage_srcs
        self.quality_srcs = quality_srcs
        self.all_sources: list[InputSource] = [telemetry_src, analytics_src, *coverage_srcs, *quality_srcs]
        self.as_of = as_of
        self.max_age_seconds = max_age_seconds
        self.dataset_label = dataset_label
        self.candidate_sha = candidate_sha if isinstance(candidate_sha, str) and _SHA40_RE.match(candidate_sha) else None
        self.local: dict[str, Any] = local if isinstance(local, dict) else {}
        self.telemetry: dict[str, Any] | None = telemetry_src.data if telemetry_src.valid else None
        self.analytics: dict[str, Any] | None = analytics_src.data if analytics_src.valid else None
        self.coverage_receipts: list[InputSource] = [s for s in coverage_srcs if s.valid]
        self.quality_receipts: list[InputSource] = [s for s in quality_srcs if s.valid]
        self.any_provided = any(s.provided for s in self.all_sources)
        self.any_valid = any(s.valid for s in self.all_sources)

    @property
    def invalid_provided(self) -> list[InputSource]:
        return [s for s in self.all_sources if s.provided and not s.valid and s.status == "INVALID"]

    @property
    def missing_provided(self) -> list[InputSource]:
        return [s for s in self.all_sources if s.provided and not s.valid and s.status == "MISSING"]

    def src_for(self, kind: str) -> InputSource:
        if kind == "governance_telemetry":
            return self.telemetry_src
        if kind == "analytics_snapshot":
            return self.analytics_src
        if kind == "coverage_receipt":
            if self.coverage_srcs:
                return self.coverage_srcs[0]
            return _load_input("coverage_receipt", None)
        if kind == "quality_receipt":
            if self.quality_srcs:
                return self.quality_srcs[0]
            return _load_input("quality_receipt", None)
        return self.telemetry_src

    def stale_all(self, sources: Iterable[InputSource]) -> bool:
        valid = [s for s in sources if s.valid]
        if not valid:
            return False
        return all(s.freshness.get("status") == "STALE" for s in valid) and not any(
            s.freshness.get("status") == "CURRENT" for s in valid
        )


def _apply_stale_state(ctx: _Ctx, state: str, sources: Iterable[InputSource]) -> str:
    if state in ("OK", "PARTIAL") and ctx.stale_all(sources):
        return "STALE"
    return state


def _source_provenance(
    src: InputSource,
    *,
    evidence_refs: Iterable[Any] | None = None,
    source_shas: Iterable[Any] = (),
    candidate_shas: Iterable[Any] = (),
    observed_at: Any = None,
    freshness: Any = None,
    candidate_match: bool | None = None,
    stale: bool | None = None,
) -> dict[str, Any]:
    refs = list(src.evidence_refs) if evidence_refs is None else list(evidence_refs)
    shas = list(source_shas) if source_shas else list(src.source_shas)
    cands = list(candidate_shas) if candidate_shas else list(src.candidate_shas)
    if candidate_match is None and isinstance(getattr(src, "candidate_match", None), bool):
        candidate_match = src.candidate_match
    return _provenance(
        source_ids=[src.source_id],
        source_paths=[src.path],
        evidence_refs=refs,
        source_shas=shas,
        candidate_shas=cands,
        observed_at=observed_at or src.observed_at,
        freshness=freshness or src.freshness,
        content_digests=[src.content_digest] if src.content_digest else [],
        candidate_match=candidate_match,
        stale=stale,
    )


def _source_file_ref(src: InputSource) -> dict[str, Any]:
    ref: dict[str, Any] = {"kind": "source_file", "ref": src.path, "label": src.kind.replace("_", " ").title()}
    if src.path and src.path != "(not provided)":
        ref["path"] = src.path
    ref["status"] = src.status
    return ref


def _missing_measurement(
    ctx: _Ctx,
    src: InputSource,
    mid: str,
    label: str,
    unit: str | None,
    status: str,
    reason: str,
) -> dict[str, Any]:
    if not ctx.any_provided and status != "NOT_RUN":
        status = "DISCONNECTED"
    status = _coerce_status(status, "UNKNOWN")
    prov = _source_provenance(src)
    ref_status = src.status
    ref: dict[str, Any] = {"kind": "source_file", "ref": src.path, "label": label, "status": ref_status}
    if src.path and src.path != "(not provided)":
        ref["path"] = src.path
    dd = _drilldown(reason, [ref])
    return _measurement(mid, label, None, unit, status, prov, dd, [reason], display=status)


def _finalize_source_freshness(ctx: _Ctx, source: InputSource) -> None:
    if not source.valid:
        source.freshness = _normalize_freshness(source.freshness)
        return
    if source.kind in ("coverage_receipt", "quality_receipt"):
        raw = source.data.get("freshness") if isinstance(source.data, dict) else None
        raw_norm = _normalize_freshness(
            raw,
            _empty_freshness(observed_at=source.observed_at, max_age_seconds=ctx.max_age_seconds),
        )
        if ctx.as_of is None:
            source.freshness = raw_norm
        else:
            computed = _compute_freshness(source.observed_at, ctx.as_of, ctx.max_age_seconds, reason=None)
            if computed.get("status") == "UNKNOWN":
                source.freshness = raw_norm
            elif raw_norm.get("status") == "STALE":
                source.freshness = {**computed, "status": "STALE", "reason": "receipt freshness declares STALE"}
            else:
                source.freshness = computed
        # Wrong-SHA receipt evidence is bound to another candidate and cannot be current.
        source.candidate_match = None
        if ctx.candidate_sha:
            data = source.data if isinstance(source.data, dict) else {}
            receipt_sha = data.get("candidate_sha" if source.kind == "quality_receipt" else "source_sha")
            if isinstance(receipt_sha, str) and _SHA40_RE.match(receipt_sha):
                source.candidate_match = receipt_sha == ctx.candidate_sha
                if source.candidate_match is False:
                    source.freshness = {
                        **source.freshness,
                        "status": "STALE",
                        "reason": "receipt SHA does not match candidate_sha (wrong-SHA evidence; not current)",
                    }
    else:
        source.freshness = _compute_freshness(
            source.observed_at,
            ctx.as_of,
            ctx.max_age_seconds,
            reason=None,
        )
    if source.freshness.get("status") == "STALE":
        source.status = "STALE"
    elif source.status == "OK" and source.freshness.get("status") == "UNKNOWN":
        # Valid input with unknown freshness remains readable; freshness carries UNKNOWN.
        source.status = "OK"
    elif source.status == "STALE" and source.freshness.get("status") == "CURRENT":
        source.status = "OK"


# ---------------------------------------------------------------------------
# telemetry record helpers
# ---------------------------------------------------------------------------


def _record_provenance(ctx: _Ctx, record: dict[str, Any], extra_evidence: Iterable[str] = ()) -> dict[str, Any]:
    prov = record.get("provenance") if isinstance(record.get("provenance"), dict) else {}
    evidence: list[str] = []
    for value in record.get("evidence_refs") or []:
        if isinstance(value, str):
            evidence.append(value)
    if isinstance(record.get("evidence_ref"), str):
        evidence.append(record["evidence_ref"])
    if prov.get("source_path") and record.get("source_path") is None:
        pass
    evidence.extend(str(v) for v in extra_evidence if isinstance(v, str))
    source_ids = [record.get("source_id"), prov.get("source_id"), ctx.telemetry_src.source_id]
    source_paths = [record.get("source_path"), prov.get("source_path"), ctx.telemetry_src.path]
    digests = [prov.get("content_digest")] + ([ctx.telemetry_src.content_digest] if ctx.telemetry_src.content_digest else [])
    raw_fresh = record.get("freshness") if isinstance(record.get("freshness"), dict) else ctx.telemetry_src.freshness
    stale = raw_fresh.get("status") == "STALE" if isinstance(raw_fresh, dict) else None
    candidate_match = record.get("candidate_match") if isinstance(record.get("candidate_match"), bool) else None
    return _provenance(
        source_ids=[v for v in source_ids if v],
        source_paths=[v for v in source_paths if v],
        evidence_refs=evidence,
        source_shas=[record.get("source_sha") or prov.get("git_commit_sha") or "UNKNOWN"],
        candidate_shas=[record.get("candidate_sha") or "UNKNOWN"],
        observed_at=record.get("observed_at"),
        freshness=raw_fresh,
        content_digests=digests,
        candidate_match=candidate_match,
        stale=stale,
    )


def _record_references(record: dict[str, Any]) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    kind = record.get("kind")
    prov = record.get("provenance") if isinstance(record.get("provenance"), dict) else {}
    source_path = record.get("source_path") or prov.get("source_path")
    if isinstance(source_path, str) and source_path:
        refs.append(
            {
                "kind": "source_file",
                "ref": source_path,
                "path": source_path,
                "label": record.get("source_id") or prov.get("artifact_schema"),
                "status": record.get("verification_status"),
            }
        )
    for ev in _dedupe_sorted(
        [
            *(record.get("evidence_refs") or []),
            record.get("evidence_ref") if isinstance(record.get("evidence_ref"), str) else None,
        ]
    ):
        if isinstance(ev, str) and ev:
            refs.append({"kind": "evidence", "ref": ev, "evidence_ref": ev, "status": record.get("evidence_status")})
    source_sha = record.get("source_sha")
    candidate_sha = record.get("candidate_sha")
    if isinstance(source_sha, str):
        ref = {"kind": "sha", "ref": source_sha, "sha": source_sha, "label": "source SHA", "source_sha": source_sha}
        if source_sha == "UNKNOWN":
            ref["status"] = "UNKNOWN"
        refs.append(ref)
    if isinstance(candidate_sha, str):
        ref = {"kind": "sha", "ref": candidate_sha, "sha": candidate_sha, "label": "candidate SHA", "source_sha": candidate_sha}
        if candidate_sha == "UNKNOWN":
            ref["status"] = "UNKNOWN"
        refs.append(ref)
    if kind == "canon_ref":
        refs.append(
            {
                "kind": "canon",
                "ref": record.get("path") or record.get("canon_id") or "UNKNOWN",
                "canon_id": record.get("canon_id"),
                "path": record.get("path"),
                "label": record.get("title"),
                "status": record.get("status"),
            }
        )
    elif kind in ("contract_ref", "contract_revision", "contract_consumer"):
        path = record.get("contract_path") or record.get("git_path") or record.get("consumer_path")
        status = record.get("lineage_status") or record.get("change_type") or record.get("relation")
        refs.append(
            {
                "kind": "contract",
                "ref": path or record.get("contract_id") or "UNKNOWN",
                "contract_id": record.get("contract_id"),
                "path": path,
                "label": record.get("name") or record.get("consumer_id") or record.get("revision_id"),
                "status": status,
            }
        )
    elif kind == "architecture_check":
        refs.append(
            {
                "kind": "rule",
                "ref": record.get("check_id") or "UNKNOWN",
                "rule": record.get("rule"),
                "label": f"{record.get('check_type') or 'architecture'} {record.get('subject') or ''}".strip(),
                "status": record.get("verification_status"),
            }
        )
        for finding in (record.get("findings") or [])[:8]:
            if not isinstance(finding, dict):
                continue
            refs.append(
                {
                    "kind": "rule",
                    "ref": finding.get("rule") or record.get("rule") or record.get("check_id") or "UNKNOWN",
                    "rule": finding.get("rule"),
                    "path": finding.get("path"),
                    "line": finding.get("line"),
                    "label": finding.get("message"),
                    "status": finding.get("severity"),
                }
            )
    elif kind == "schema_observation":
        refs.append(
            {
                "kind": "artifact",
                "ref": record.get("observation_id") or "UNKNOWN",
                "label": record.get("schema_name") or record.get("subject"),
                "artifact": record.get("schema_name"),
                "rule": "schema_drift",
                "status": record.get("drift_status"),
            }
        )
    elif kind == "migration_check":
        path = record.get("migration_path")
        refs.append(
            {
                "kind": "artifact",
                "ref": record.get("migration_id") or path or "UNKNOWN",
                "path": path,
                "artifact": path,
                "rule": "migration_check",
                "status": record.get("verification_status"),
            }
        )
    elif kind == "coverage_report":
        refs.append(
            {
                "kind": "artifact",
                "ref": record.get("report_id") or "UNKNOWN",
                "label": f"{record.get('metric')} coverage {record.get('covered')}/{record.get('total')}",
                "artifact": record.get("report_id"),
                "rule": "coverage_report",
                "status": record.get("verification_status"),
            }
        )
    elif kind == "governance_result":
        refs.append(
            {
                "kind": "gate" if record.get("gate") else "record",
                "ref": record.get("result_id") or record.get("record_id") or "UNKNOWN",
                "rule": record.get("gate"),
                "label": record.get("result_kind"),
                "status": record.get("verification_status"),
            }
        )
        for finding in (record.get("findings") or [])[:8]:
            if not isinstance(finding, dict):
                continue
            refs.append(
                {
                    "kind": "rule",
                    "ref": finding.get("rule") or record.get("result_id") or "UNKNOWN",
                    "rule": finding.get("rule"),
                    "path": finding.get("path"),
                    "line": finding.get("line"),
                    "label": finding.get("message"),
                    "status": finding.get("severity"),
                }
            )
    elif kind == "evidence_ref":
        if isinstance(record.get("reference"), str):
            refs.append(
                {
                    "kind": "evidence",
                    "ref": record["reference"],
                    "evidence_ref": record["reference"],
                    "label": record.get("evidence_kind"),
                    "status": record.get("verification_status"),
                }
            )
    return refs


def _record_drilldown(record: dict[str, Any], summary: str | None = None) -> dict[str, Any]:
    kind = record.get("kind") or "record"
    text = summary or f"{kind} {record.get('record_id') or record.get('result_id') or ''}".strip()
    return _drilldown(text, _record_references(record))


def _telemetry_entity(ctx: _Ctx, name: str) -> list[dict[str, Any]]:
    if not ctx.telemetry:
        return []
    entities = ctx.telemetry.get("entities")
    if not isinstance(entities, dict):
        return []
    rows = entities.get(name)
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _telemetry_summary(ctx: _Ctx) -> dict[str, Any]:
    if not ctx.telemetry:
        return {}
    summary = ctx.telemetry.get("summary")
    return summary if isinstance(summary, dict) else {}


# ---------------------------------------------------------------------------
# analytics helpers
# ---------------------------------------------------------------------------


def _analytics_evidence_refs(raw_metric: dict[str, Any]) -> list[str]:
    refs = []
    for value in raw_metric.get("evidence_refs") or []:
        if isinstance(value, str) and value:
            refs.append(value)
    return _dedupe_sorted(refs)


def _analytics_metric_drilldown(
    ctx: _Ctx,
    group: str,
    mid: str,
    raw: dict[str, Any] | None,
    evidence_refs: list[str],
) -> dict[str, Any]:
    src = ctx.analytics_src
    refs: list[dict[str, Any]] = [_source_file_ref(src)]
    refs.append({"kind": "record", "ref": f"metrics.{group}.{mid}", "label": "analytics metric"})
    if raw:
        for ref in evidence_refs[:6]:
            refs.append({"kind": "evidence", "ref": ref, "evidence_ref": ref, "status": "REFERENCED"})
    definition = raw.get("definition") if isinstance(raw, dict) else None
    notes = raw.get("notes") if isinstance(raw, dict) and isinstance(raw.get("notes"), list) else []
    summary = definition or f"Analytics metric {group}.{mid}"
    if notes:
        summary = summary + " | notes: " + "; ".join(str(n) for n in notes[:3])
    return _drilldown(str(summary), refs)


def _analytics_metric_measurement(
    ctx: _Ctx,
    group: str,
    mid: str,
    *,
    label: str | None = None,
    default_unit: str | None = None,
    fallback_group: str | None = None,
    missing_label: str | None = None,
) -> dict[str, Any]:
    src = ctx.analytics_src
    label_text = label or missing_label or mid.replace("_", " ").title()
    if not ctx.analytics:
        status = "INVALID" if src.provided and src.status == "INVALID" else "UNKNOWN"
        if not ctx.any_provided:
            status = "DISCONNECTED"
        reason = (
            "Analytics snapshot input is invalid or failed validation."
            if src.status == "INVALID"
            else "Analytics snapshot not provided or missing."
        )
        return _missing_measurement(ctx, src, mid, label_text, default_unit, status, reason)
    metrics = ctx.analytics.get("metrics") if isinstance(ctx.analytics.get("metrics"), dict) else {}
    raw: dict[str, Any] | None = None
    actual_group = group
    if isinstance(metrics.get(group), dict) and isinstance(metrics[group].get(mid), dict):
        raw = metrics[group][mid]
    elif fallback_group and isinstance(metrics.get(fallback_group), dict) and isinstance(metrics[fallback_group].get(mid), dict):
        raw = metrics[fallback_group][mid]
        actual_group = fallback_group
    if raw is None:
        prov = _source_provenance(src)
        dd = _analytics_metric_drilldown(ctx, group, mid, None, [])
        return _measurement(
            mid,
            label_text,
            None,
            default_unit,
            "UNKNOWN",
            prov,
            dd,
            ["Metric not present in supplied analytics snapshot; UNKNOWN is not zero."],
        )
    raw_status = _coerce_status(raw.get("status"), "UNKNOWN")
    value = raw.get("value")
    if not _is_scalar(value):
        value = None
        raw_status = "UNKNOWN"
    unit = raw.get("unit") if isinstance(raw.get("unit"), str) else default_unit
    evidence_refs = _analytics_evidence_refs(raw)
    prov = _source_provenance(src, evidence_refs=evidence_refs)
    notes = []
    if isinstance(raw.get("definition"), str):
        notes.append(raw["definition"])
    if isinstance(raw.get("notes"), list):
        notes.extend(str(n) for n in raw["notes"])
    if raw.get("sample_size") is not None:
        notes.append(f"sample_size={raw.get('sample_size')}")
    if raw.get("denominator") is not None:
        notes.append(f"denominator={raw.get('denominator')}")
    dd = _analytics_metric_drilldown(ctx, actual_group, mid, raw, evidence_refs)
    return _measurement(
        mid,
        label if label is not None else (raw.get("label") if isinstance(raw.get("label"), str) else label_text),
        value,
        unit,
        raw_status,
        prov,
        dd,
        notes,
    )


def _analytics_record_provenance(
    ctx: _Ctx,
    evidence_refs: Iterable[str] = (),
    *,
    candidate_shas: Iterable[str] = (),
    observed_at: str | None = None,
    freshness: dict[str, Any] | None = None,
) -> dict[str, Any]:
    src = ctx.analytics_src
    return _source_provenance(
        src,
        evidence_refs=list(evidence_refs),
        candidate_shas=list(candidate_shas) if candidate_shas else ["UNKNOWN"],
        observed_at=observed_at,
        freshness=freshness,
    )


def _analytics_refs(
    ctx: _Ctx,
    evidence_refs: Iterable[str] = (),
    extra: Iterable[dict[str, Any]] = (),
    summary: str | None = None,
) -> dict[str, Any]:
    refs: list[dict[str, Any]] = [_source_file_ref(ctx.analytics_src)]
    refs.extend(extra)
    seen: set[str] = set()
    for ev in evidence_refs:
        if not isinstance(ev, str) or not ev or ev in seen:
            continue
        seen.add(ev)
        if len(seen) >= MAX_REFS - 4:
            break
        refs.append({"kind": "evidence", "ref": ev, "evidence_ref": ev, "status": "REFERENCED"})
    return _drilldown(summary, refs)


def _provenance_from_analytics_entity(ctx: _Ctx, record: dict[str, Any], extra_refs: Iterable[str] = ()) -> dict[str, Any]:
    prov = record.get("provenance") if isinstance(record.get("provenance"), dict) else {}
    raw_path = prov.get("source_path_or_endpoint")
    evidence: list[str] = []
    for value in record.get("evidence_refs") or []:
        if isinstance(value, str):
            evidence.append(value)
    evidence.extend(extra_refs)
    entity_source = _provenance(
        source_ids=[prov.get("source_id") or ctx.analytics_src.source_id],
        source_paths=[raw_path, ctx.analytics_src.path],
        evidence_refs=evidence,
        source_shas=["UNKNOWN"],
        candidate_shas=[record.get("sha") or record.get("git_sha") or record.get("head_sha") or "UNKNOWN"],
        observed_at=prov.get("observed_at_utc") or record.get("updated_at") or record.get("committed_at") or record.get("created_at"),
        freshness=ctx.analytics_src.freshness,
        content_digests=[ctx.analytics_src.content_digest] if ctx.analytics_src.content_digest else [],
    )
    return entity_source


def _source_state_for_block(ctx: _Ctx, src: InputSource, has_data: bool, default_missing: str = "UNKNOWN") -> str:
    if has_data:
        if src.freshness.get("status") == "STALE":
            return "STALE"
        return "OK"
    if not ctx.any_provided:
        return "DISCONNECTED" if default_missing != "NOT_RUN" else "NOT_RUN"
    if src.provided and src.status == "INVALID":
        return "INVALID"
    if src.provided and src.status == "MISSING":
        return "UNKNOWN"
    return default_missing


def _state_from_measurements(measurements: Iterable[dict[str, Any]], *, default: str = "UNKNOWN") -> str:
    statuses = [_coerce_status(m.get("status"), "UNKNOWN") for m in measurements]
    if not statuses:
        return default
    if all(s in ("VALUE", "PASS", "FAIL") for s in statuses):
        return "OK"
    if any(s in ("VALUE", "PASS", "FAIL", "PARTIAL", "FAIL", "BLOCKED", "STALE") for s in statuses):
        return "PARTIAL"
    if all(s == "NOT_RUN" for s in statuses):
        return "NOT_RUN"
    if all(s == "INVALID" for s in statuses):
        return "INVALID"
    return "UNKNOWN"


# ---------------------------------------------------------------------------
# governance / quality blocks
# ---------------------------------------------------------------------------


def _quality_receipt_row(src: InputSource) -> dict[str, Any]:
    data = src.data or {}
    ev_refs = _dedupe_sorted(
        entry.get("reference")
        for entry in (data.get("evidence") or [])
        if isinstance(entry, dict) and isinstance(entry.get("reference"), str)
    )
    prov = _source_provenance(src, evidence_refs=ev_refs)
    refs: list[dict[str, Any]] = [
        _source_file_ref(src),
        {
            "kind": "task",
            "ref": str(data.get("task_id") or "UNKNOWN"),
            "label": data.get("project"),
            "status": data.get("verdict"),
        },
        {"kind": "sha", "ref": _sha_or_unknown(data.get("source_sha")), "sha": _sha_or_unknown(data.get("source_sha")), "label": "source SHA", "source_sha": _sha_or_unknown(data.get("source_sha"))},
        {"kind": "sha", "ref": _sha_or_unknown(data.get("candidate_sha")), "sha": _sha_or_unknown(data.get("candidate_sha")), "label": "candidate SHA", "source_sha": _sha_or_unknown(data.get("candidate_sha"))},
    ]
    for ref in ev_refs:
        refs.append({"kind": "evidence", "ref": ref, "evidence_ref": ref, "status": "REFERENCED"})
    if isinstance(data.get("reviewer"), str) and data.get("reviewer"):
        refs.append({"kind": "review", "ref": data["reviewer"], "label": "independent reviewer"})
    metrics_summary: dict[str, Any] = {}
    for qid, _name in QUALITY_METRICS:
        raw = (data.get("metrics") or {}).get(qid) if isinstance(data.get("metrics"), dict) else None
        if isinstance(raw, dict):
            metrics_summary[qid] = {
                "status": _coerce_status(raw.get("status"), "UNKNOWN"),
                "value": raw.get("value") if _is_scalar(raw.get("value")) else None,
                "unit": raw.get("unit") if isinstance(raw.get("unit"), str) else None,
            }
    gates_summary = {}
    if isinstance(data.get("critical_gates"), dict):
        for gate in CRITICAL_GATES:
            raw = data["critical_gates"].get(gate)
            if isinstance(raw, dict):
                gates_summary[gate] = _coerce_status(raw.get("status"), "UNKNOWN")
            elif isinstance(raw, str):
                gates_summary[gate] = _coerce_status(raw, "UNKNOWN")
    return {
        "id": str(data.get("task_id") or src.source_id),
        "kind": "quality_receipt",
        "task_id": data.get("task_id"),
        "project_id": data.get("project"),
        "source_id": src.source_id,
        "source_sha": _sha_or_unknown(data.get("source_sha")),
        "candidate_sha": _sha_or_unknown(data.get("candidate_sha")),
        "generated_at_utc": _normalize_ts(data.get("generated_at_utc")),
        "quality_verdict": data.get("quality_verdict"),
        "resource_verdict": data.get("resource_verdict"),
        "overall_verdict": data.get("verdict"),
        "first_pass": data.get("first_pass") if isinstance(data.get("first_pass"), bool) else None,
        "rework_iterations": data.get("rework_iterations") if isinstance(data.get("rework_iterations"), int) and not isinstance(data.get("rework_iterations"), bool) else None,
        "context_retention": data.get("context_retention") if isinstance(data.get("context_retention"), (int, float)) and not isinstance(data.get("context_retention"), bool) else None,
        "session_ids": [s for s in (data.get("session_ids") or []) if isinstance(s, str)],
        "reviewer": data.get("reviewer") if isinstance(data.get("reviewer"), str) else None,
        "metrics_summary": metrics_summary,
        "critical_gates": gates_summary,
        "evidence_refs": ev_refs,
        "candidate_match": src.candidate_match,
        "provenance": prov,
        "drilldown": _drilldown(f"Quality receipt for {data.get('task_id')} verdict={data.get('verdict')}", refs),
    }


def _build_quality(ctx: _Ctx) -> dict[str, Any]:
    notes: list[str] = []
    receipt_rows: list[dict[str, Any]] = []
    quality_sources = ctx.quality_srcs
    valid_receipts = sorted(
        ctx.quality_receipts,
        key=lambda s: (
            str((s.data or {}).get("generated_at_utc") or ""),
            str((s.data or {}).get("task_id") or ""),
            s.source_id,
        ),
    )
    for src in valid_receipts:
        receipt_rows.append(_quality_receipt_row(src))
    telemetry_quality_results: list[dict[str, Any]] = []
    if ctx.telemetry:
        for record in _telemetry_entity(ctx, "governance_results"):
            if record.get("result_kind") == "QUALITY_RECEIPT":
                telemetry_quality_results.append(record)
    analytics_quality = ctx.analytics.get("quality") if ctx.analytics and isinstance(ctx.analytics.get("quality"), dict) else None

    metrics: list[dict[str, Any]] = []
    verdicts: list[dict[str, Any]] = []
    gates: list[dict[str, Any]] = []

    if valid_receipts:
        primary = valid_receipts[-1]
        pdata = primary.data or {}
        prov = _source_provenance(
            primary,
            evidence_refs=[e.get("reference") for e in (pdata.get("evidence") or []) if isinstance(e, dict)],
        )
        base_refs: list[dict[str, Any]] = [
            _source_file_ref(primary),
            {"kind": "task", "ref": str(pdata.get("task_id") or "UNKNOWN"), "label": pdata.get("project"), "status": pdata.get("verdict")},
        ]
        for entry in pdata.get("evidence") or []:
            if isinstance(entry, dict) and isinstance(entry.get("reference"), str):
                base_refs.append({"kind": "evidence", "ref": entry["reference"], "evidence_ref": entry["reference"], "status": "REFERENCED"})
        if len(valid_receipts) > 1:
            notes.append(f"Multiple quality receipts supplied ({len(valid_receipts)}); metrics derived from the latest receipt and all receipts are listed.")
        for qid, qname in QUALITY_METRICS:
            raw = (pdata.get("metrics") or {}).get(qid) if isinstance(pdata.get("metrics"), dict) else None
            if not isinstance(raw, dict):
                metrics.append(
                    _measurement(
                        qid,
                        qname,
                        None,
                        None,
                        "UNKNOWN",
                        prov,
                        _drilldown(f"{qid} not present in quality receipt", base_refs),
                        [f"{qid} missing in supplied quality receipt; UNKNOWN is not zero."],
                    )
                )
                continue
            qstatus = _coerce_status(raw.get("status"), "UNKNOWN")
            qvalue = raw.get("value") if _is_scalar(raw.get("value")) else None
            qunit = raw.get("unit") if isinstance(raw.get("unit"), str) else None
            qnotes = [raw.get("rationale") if isinstance(raw.get("rationale"), str) else None, raw.get("reason") if isinstance(raw.get("reason"), str) else None]
            if isinstance(raw.get("evidence"), str):
                qnotes.append(f"evidence: {raw['evidence']}")
            metrics.append(
                _measurement(
                    qid,
                    qname,
                    qvalue,
                    qunit,
                    qstatus,
                    prov,
                    _drilldown(f"{qid} {qname} from quality receipt {pdata.get('task_id')}", base_refs),
                    [n for n in qnotes if n],
                )
            )
        verdict_values = {
            "quality_verdict": ("Quality verdict", pdata.get("quality_verdict")),
            "resource_verdict": ("Resource verdict", pdata.get("resource_verdict")),
            "overall_verdict": ("Overall verdict", pdata.get("verdict")),
        }
        for vid, (vlabel, vvalue) in verdict_values.items():
            vstatus = "VALUE" if isinstance(vvalue, str) else "NOT_RUN"
            verdicts.append(
                _measurement(
                    vid,
                    vlabel,
                    vvalue if isinstance(vvalue, str) else None,
                    None,
                    vstatus,
                    prov,
                    _drilldown(f"{vlabel}: {vvalue}", base_refs),
                    ["Quality and resource verdicts are reported separately; critical failures reject regardless of score."],
                )
            )
        for gate in CRITICAL_GATES:
            raw = (pdata.get("critical_gates") or {}).get(gate) if isinstance(pdata.get("critical_gates"), dict) else None
            if isinstance(raw, dict):
                gstatus = _coerce_status(raw.get("status"), "UNKNOWN")
                gnotes = [f"evidence: {raw.get('evidence')}"] if isinstance(raw.get("evidence"), str) else []
            elif isinstance(raw, str):
                gstatus = _coerce_status(raw, "UNKNOWN")
                gnotes = []
            else:
                gstatus = "NOT_RUN"
                gnotes = ["critical gate not present in supplied quality receipt"]
            refs = list(base_refs)
            if isinstance(raw, dict) and isinstance(raw.get("evidence"), str):
                refs.append({"kind": "evidence", "ref": raw["evidence"], "evidence_ref": raw["evidence"], "status": "REFERENCED"})
            gates.append(
                _measurement(
                    gate,
                    gate.replace("_", " ").title(),
                    None,
                    None,
                    gstatus,
                    prov,
                    _drilldown(f"Critical gate {gate}: {gstatus}", refs),
                    gnotes,
                    display=gstatus,
                )
            )
    elif telemetry_quality_results:
        primary_result = sorted(
            telemetry_quality_results,
            key=lambda r: (str(r.get("observed_at") or ""), str(r.get("record_id") or "")),
        )[-1]
        prov = _record_provenance(ctx, primary_result)
        base_refs = _record_references(primary_result)
        signals = primary_result.get("signals") if isinstance(primary_result.get("signals"), dict) else {}
        raw_metrics = signals.get("quality_metrics") if isinstance(signals.get("quality_metrics"), dict) else {}
        for qid, qname in QUALITY_METRICS:
            raw = raw_metrics.get(qid)
            if not isinstance(raw, dict):
                metrics.append(
                    _measurement(
                        qid, qname, None, None, "UNKNOWN", prov,
                        _drilldown(f"{qid} not present in telemetry quality signals", base_refs),
                        [f"{qid} missing in telemetry quality result; UNKNOWN is not zero."],
                    )
                )
                continue
            qstatus = _coerce_status(raw.get("status"), "UNKNOWN")
            qvalue = raw.get("value") if _is_scalar(raw.get("value")) else None
            qunit = raw.get("unit") if isinstance(raw.get("unit"), str) else None
            metrics.append(
                _measurement(
                    qid, qname, qvalue, qunit, qstatus, prov,
                    _drilldown(f"{qid} {qname} from governance telemetry quality result", base_refs),
                    [],
                )
            )
        verdict_map = {
            "quality_verdict": ("Quality verdict", primary_result.get("quality_verdict") or signals.get("quality_verdict")),
            "resource_verdict": ("Resource verdict", primary_result.get("resource_verdict") or signals.get("resource_verdict")),
            "overall_verdict": ("Overall verdict", primary_result.get("overall_verdict") or signals.get("overall_verdict")),
        }
        for vid, (vlabel, vvalue) in verdict_map.items():
            verdicts.append(
                _measurement(
                    vid, vlabel, vvalue if isinstance(vvalue, str) else None, None,
                    "VALUE" if isinstance(vvalue, str) else "UNKNOWN", prov,
                    _drilldown(f"{vlabel}: {vvalue}", base_refs),
                    ["Quality and resource verdicts are reported separately."],
                )
            )
        raw_gates = primary_result.get("critical_gates") if isinstance(primary_result.get("critical_gates"), dict) else {}
        for gate in CRITICAL_GATES:
            raw = raw_gates.get(gate)
            if isinstance(raw, dict):
                gstatus = _coerce_status(raw.get("status"), "UNKNOWN")
            elif isinstance(raw, str):
                gstatus = _coerce_status(raw, "UNKNOWN")
            else:
                gstatus = "UNKNOWN"
            gates.append(
                _measurement(
                    gate, gate.replace("_", " ").title(), None, None, gstatus, prov,
                    _drilldown(f"Critical gate {gate}: {gstatus}", base_refs),
                    ["Preserved from governance telemetry; non-current or stale quality records are not current PASS credit."],
                    display=gstatus,
                )
            )
        notes.append("Quality metrics derived from governance telemetry quality result; direct quality receipt inputs were not supplied.")
    elif analytics_quality:
        raw_metrics = analytics_quality.get("metrics") if isinstance(analytics_quality.get("metrics"), dict) else {}
        receipt_count = analytics_quality.get("receipt_count")
        if isinstance(receipt_count, int) and receipt_count > 0 and raw_metrics:
            prov = _source_provenance(ctx.analytics_src)
            refs = [_source_file_ref(ctx.analytics_src), {"kind": "record", "ref": "quality", "label": "analytics quality summary"}]
            for qid, qname in QUALITY_METRICS:
                raw = raw_metrics.get(qid)
                if not isinstance(raw, dict):
                    metrics.append(
                        _measurement(qid, qname, None, None, "UNKNOWN", prov, _drilldown(f"{qid} missing", refs), ["Metric missing in analytics quality summary."])
                    )
                    continue
                qstatus = _coerce_status(raw.get("status"), "UNKNOWN")
                qvalue = raw.get("value") if _is_scalar(raw.get("value")) else None
                qunit = raw.get("unit") if isinstance(raw.get("unit"), str) else None
                ev = [r for r in (raw.get("evidence_refs") or []) if isinstance(r, str)]
                qprov = _source_provenance(ctx.analytics_src, evidence_refs=ev)
                qrefs = list(refs) + [{"kind": "evidence", "ref": r, "evidence_ref": r, "status": "REFERENCED"} for r in ev[:8]]
                metrics.append(
                    _measurement(qid, qname, qvalue, qunit, qstatus, qprov, _drilldown(raw.get("definition") or f"{qid} {qname}", qrefs), [raw.get("definition")] if isinstance(raw.get("definition"), str) else [])
                )
            verdict_raw = analytics_quality.get("verdicts") if isinstance(analytics_quality.get("verdicts"), dict) else {}
            for vid, key, vlabel in (
                ("quality_verdict", "quality_verdict", "Quality verdict"),
                ("resource_verdict", "resource_verdict", "Resource verdict"),
                ("overall_verdict", "overall_verdict", "Overall verdict"),
            ):
                value = verdict_raw.get(key)
                verdicts.append(
                    _measurement(
                        vid, vlabel, value if isinstance(value, str) else None, None,
                        _coerce_status(value, "UNKNOWN") if isinstance(value, str) and value in MEASUREMENT_STATUSES else ("VALUE" if isinstance(value, str) else "NOT_RUN"),
                        prov, _drilldown(f"{vlabel}: {value}", refs), [],
                    )
                )
            gate_raw = analytics_quality.get("critical_gates") if isinstance(analytics_quality.get("critical_gates"), dict) else {}
            for gate in CRITICAL_GATES:
                raw = gate_raw.get(gate)
                if isinstance(raw, dict):
                    gstatus = _coerce_status(raw.get("status"), "UNKNOWN")
                elif isinstance(raw, str):
                    gstatus = _coerce_status(raw, "UNKNOWN")
                else:
                    gstatus = "UNKNOWN"
                gates.append(
                    _measurement(gate, gate.replace("_", " ").title(), None, None, gstatus, prov, _drilldown(f"Critical gate {gate}: {gstatus}", refs), [], display=gstatus)
                )
            notes.append("Quality summary derived from analytics snapshot; no direct quality receipts supplied.")
        else:
            src = ctx.src_for("quality_receipt")
            metrics = [
                _missing_measurement(ctx, src, qid, qname, None, "NOT_RUN", "No verified engineering-quality receipt present in supplied inputs.")
                for qid, qname in QUALITY_METRICS
            ]
            verdicts = [
                _missing_measurement(ctx, src, vid, vlabel, None, "NOT_RUN", "No quality receipt present; verdict NOT_RUN.")
                for vid, vlabel in (("quality_verdict", "Quality verdict"), ("resource_verdict", "Resource verdict"), ("overall_verdict", "Overall verdict"))
            ]
            gates = [
                _missing_measurement(ctx, src, gate, gate.replace("_", " ").title(), None, "NOT_RUN", "No quality receipt present; critical gate NOT_RUN.")
                for gate in CRITICAL_GATES
            ]
            notes.append("No quality receipts present; Q01–Q15 and critical gates are NOT_RUN (never PASS/zero).")
    else:
        src = ctx.src_for("quality_receipt")
        missing_status = "NOT_RUN"
        reason = "No quality receipts provided or present in supplied sources; quality state is NOT_RUN."
        if src.provided and src.status == "INVALID":
            reason = "Quality receipt input is INVALID; quality state is NOT_RUN/UNKNOWN (no aggregates)."
        metrics = [_missing_measurement(ctx, src, qid, qname, None, missing_status, reason) for qid, qname in QUALITY_METRICS]
        verdicts = [
            _missing_measurement(ctx, src, vid, vlabel, None, missing_status, reason)
            for vid, vlabel in (("quality_verdict", "Quality verdict"), ("resource_verdict", "Resource verdict"), ("overall_verdict", "Overall verdict"))
        ]
        gates = [
            _missing_measurement(ctx, src, gate, gate.replace("_", " ").title(), None, missing_status, reason)
            for gate in CRITICAL_GATES
        ]
        notes.append(reason)

    invalid_quality = [s for s in quality_sources if s.provided and s.status == "INVALID"]
    missing_quality = [s for s in quality_sources if s.provided and s.status == "MISSING"]
    if invalid_quality:
        notes.append(f"{len(invalid_quality)} provided quality receipt input(s) were invalid and excluded from aggregates.")
    if missing_quality:
        notes.append(f"{len(missing_quality)} provided quality receipt path(s) were missing; quality state is UNKNOWN/partial.")
    # State.
    has_quality_data = bool(valid_receipts or telemetry_quality_results or (analytics_quality and isinstance(analytics_quality.get("receipt_count"), int) and analytics_quality.get("receipt_count", 0) > 0))
    if not has_quality_data:
        if invalid_quality:
            state = "INVALID" if not ctx.any_valid else "PARTIAL"
        elif missing_quality:
            state = "UNKNOWN"
        elif has_quality_data is False and (valid_receipts or telemetry_quality_results):
            state = "PARTIAL"
        else:
            state = "NOT_RUN"
    else:
        data_statuses = [m["status"] for m in [*metrics, *verdicts, *gates]]
        if any(status in ("UNKNOWN", "NOT_RUN", "PARTIAL", "NOT_APPLICABLE", "BLOCKED", "STALE") for status in data_statuses):
            state = "PARTIAL"
        elif any(status == "FAIL" for status in data_statuses):
            state = "OK"  # explicit measured failure is still complete data; verdicts convey outcome.
        else:
            state = "OK"
        if any(s.provided and not s.valid for s in quality_sources) or (ctx.telemetry_src.status == "STALE" and valid_receipts):
            state = "PARTIAL"
        if valid_receipts and ctx.stale_all([*valid_receipts]):
            state = "STALE"
        elif telemetry_quality_results and not valid_receipts and ctx.telemetry_src.freshness.get("status") == "STALE" and state in ("OK", "PARTIAL"):
            state = "STALE"
        elif not valid_receipts and analytics_quality and ctx.analytics_src.freshness.get("status") == "STALE" and state in ("OK", "PARTIAL"):
            state = "STALE"
    return {
        "state": state,
        "verdicts": verdicts,
        "metrics": metrics,
        "critical_gates": gates,
        "receipts": receipt_rows,
        "notes": _dedupe_sorted(notes),
    }


def _telemetry_provenance_for(ctx: _Ctx, *, summary: str | None = None, refs: Iterable[dict[str, Any]] = (), evidence_refs: Iterable[str] = ()) -> tuple[dict[str, Any], dict[str, Any]]:
    src = ctx.telemetry_src
    prov = _source_provenance(src, evidence_refs=evidence_refs)
    base_refs = [_source_file_ref(src), *refs]
    return prov, _drilldown(summary, base_refs)


def _build_canons(ctx: _Ctx) -> dict[str, Any]:
    src = ctx.telemetry_src
    summary = _telemetry_summary(ctx)
    canons_summary = summary.get("canons") if isinstance(summary.get("canons"), dict) else {}
    records = _telemetry_entity(ctx, "canon_refs")
    if not ctx.telemetry:
        reason = "Governance telemetry not provided/missing; canon governance is UNKNOWN."
        status = "INVALID" if src.provided and src.status == "INVALID" else "UNKNOWN"
        measurement = _missing_measurement(ctx, src, "canon_refs", "Canonical references", "refs", status, reason)
        items: list[dict[str, Any]] = []
        prov, dd = _telemetry_provenance_for(ctx, summary=reason)
        return {"state": _source_state_for_block(ctx, src, False), "measurements": [measurement], "items": items, "provenance": prov, "drilldown": dd, "notes": [reason]}
    prov = _source_provenance(src, evidence_refs=canons_summary.get("evidence_refs") or [])
    refs = [_source_file_ref(src)]
    items = []
    for record in sorted(records, key=lambda r: (str(r.get("canon_id") or ""), str(r.get("record_id") or ""))):
        rprov = _record_provenance(ctx, record)
        rrefs = _record_references(record)
        refs.extend(rrefs)
        items.append(
            {
                "id": str(record.get("canon_id") or record.get("record_id")),
                "kind": "canon",
                "canon_id": record.get("canon_id"),
                "path": record.get("path"),
                "title": record.get("title"),
                "version": record.get("version"),
                "status": record.get("status"),
                "belongs_to": record.get("belongs_to"),
                "sha256": record.get("sha256"),
                "contract_type": record.get("contract_type"),
                "source_path": record.get("source_path") or record.get("path"),
                "content_sha256": record.get("content_sha256"),
                "owner_status": record.get("owner_status"),
                "consumers_status": record.get("consumers_status"),
                "version_status": record.get("version_status"),
                "verification_status": record.get("verification_status"),
                "freshness": _normalize_freshness(record.get("freshness")),
                "current_pass_eligible": record.get("current_pass_eligible"),
                "candidate_match": record.get("candidate_match"),
                "flags": record.get("flags") or [],
                "evidence_refs": record.get("evidence_refs") or [],
                "provenance": rprov,
                "drilldown": _record_drilldown(record, f"Canon {record.get('canon_id')} ({record.get('status')})"),
            }
        )
    sval = canons_summary.get("canon_refs")
    sstatus = "VALUE" if canons_summary.get("status") == "VALUE" and isinstance(sval, int) else "UNKNOWN"
    measurement = _measurement(
        "canon_refs", "Canonical references", sval if isinstance(sval, int) else None, "refs", sstatus, prov,
        _drilldown("Canonical references resolved in governance telemetry", refs),
        [canons_summary.get("verification_status")] if isinstance(canons_summary.get("verification_status"), str) else [],
    )
    state = _source_state_for_block(ctx, src, True)
    if sstatus == "VALUE":
        if canons_summary.get("verification_status") in ("UNKNOWN", "FAIL", "PARTIAL"):
            state = "PARTIAL"
    else:
        state = "UNKNOWN"
    if state == "OK" and src.freshness.get("status") == "STALE":
        state = "STALE"
    return {
        "state": state,
        "measurements": [measurement],
        "items": items[:MAX_ROWS],
        "provenance": prov,
        "drilldown": _drilldown("Canonical reference registry (canon_id/path/version/status/SHA/evidence)", refs),
        "notes": _dedupe_sorted(
            [
                "Canon refs come from governance telemetry; status ACTIVE/SUPERSEDED/MISSING/UNKNOWN is preserved.",
                f"Showing {min(len(items), MAX_ROWS)} of {len(items)} canon item(s)." if len(items) > MAX_ROWS else None,
            ]
        ),
    }


def _build_contracts(ctx: _Ctx) -> dict[str, Any]:
    src = ctx.telemetry_src
    summary = _telemetry_summary(ctx)
    csum = summary.get("contracts") if isinstance(summary.get("contracts"), dict) else {}
    refs_records = _telemetry_entity(ctx, "contract_refs")
    revisions = _telemetry_entity(ctx, "contract_revisions")
    consumers = _telemetry_entity(ctx, "contract_consumers")
    if not ctx.telemetry:
        reason = "Governance telemetry not provided/missing; contract registry is UNKNOWN."
        status = "INVALID" if src.provided and src.status == "INVALID" else "UNKNOWN"
        measurements = [
            _missing_measurement(ctx, src, mid, label, unit, status, reason)
            for mid, label, unit in (
                ("contract_refs", "Contract references", "contracts"),
                ("contract_revisions", "Contract revisions", "revisions"),
                ("contract_consumers", "Contract consumers", "consumers"),
                ("contracts_resolved_to_git", "Resolved to Git", "contracts"),
                ("contracts_unresolved_lineage", "Unresolved lineage", "contracts"),
            )
        ]
        prov, dd = _telemetry_provenance_for(ctx, summary=reason)
        return {"state": _source_state_for_block(ctx, src, False), "measurements": measurements, "items": [], "provenance": prov, "drilldown": dd, "notes": [reason]}
    prov = _source_provenance(src, evidence_refs=csum.get("evidence_refs") or [])
    base_refs = [_source_file_ref(src)]
    items: list[dict[str, Any]] = []
    for record in sorted(
        refs_records,
        key=lambda r: (str(r.get("contract_id") or ""), str(r.get("record_id") or "")),
    ):
        base_refs.extend(_record_references(record))
        items.append(
            {
                "id": f"ref:{record.get('contract_id')}:{record.get('record_id')}",
                "kind": "contract_ref",
                "contract_id": record.get("contract_id"),
                "name": record.get("name"),
                "version": record.get("version"),
                "contract_path": record.get("contract_path"),
                "lineage_status": record.get("lineage_status"),
                "git_commit_sha": _sha_or_unknown(record.get("git_commit_sha")),
                "git_path": record.get("git_path"),
                "resolution_detail": record.get("resolution_detail"),
                "contract_type": record.get("contract_type"),
                "content_sha256": record.get("content_sha256"),
                "blob_sha": record.get("blob_sha"),
                "version_status": record.get("version_status"),
                "verification_status": record.get("verification_status"),
                "freshness": _normalize_freshness(record.get("freshness")),
                "current_pass_eligible": record.get("current_pass_eligible"),
                "candidate_match": record.get("candidate_match"),
                "flags": record.get("flags") or [],
                "evidence_refs": record.get("evidence_refs") or [],
                "provenance": _record_provenance(ctx, record),
                "drilldown": _record_drilldown(record, f"Contract {record.get('contract_id')} lineage={record.get('lineage_status')}"),
            }
        )
    for record in sorted(
        revisions,
        key=lambda r: (str(r.get("contract_id") or ""), str(r.get("revision_id") or ""), str(r.get("record_id") or "")),
    ):
        items.append(
            {
                "id": f"revision:{record.get('contract_id')}:{record.get('revision_id')}",
                "kind": "contract_revision",
                "contract_id": record.get("contract_id"),
                "revision_id": record.get("revision_id"),
                "version": record.get("version"),
                "previous_version": record.get("previous_version"),
                "change_type": record.get("change_type"),
                "breaking": record.get("breaking"),
                "migration_required": record.get("migration_required"),
                "git_commit_sha": _sha_or_unknown(record.get("git_commit_sha")),
                "git_path": record.get("git_path"),
                "contract_type": record.get("contract_type"),
                "content_sha256": record.get("content_sha256"),
                "blob_sha": record.get("blob_sha"),
                "revision_basis": record.get("revision_basis"),
                "verification_status": record.get("verification_status"),
                "freshness": _normalize_freshness(record.get("freshness")),
                "current_pass_eligible": record.get("current_pass_eligible"),
                "flags": record.get("flags") or [],
                "evidence_refs": record.get("evidence_refs") or [],
                "provenance": _record_provenance(ctx, record),
                "drilldown": _record_drilldown(record, f"Contract revision {record.get('contract_id')} {record.get('revision_id')} {record.get('change_type')}"),
            }
        )
    for record in sorted(
        consumers,
        key=lambda r: (str(r.get("contract_id") or ""), str(r.get("consumer_id") or ""), str(r.get("record_id") or "")),
    ):
        items.append(
            {
                "id": f"consumer:{record.get('contract_id')}:{record.get('consumer_id')}:{record.get('record_id')}",
                "kind": "contract_consumer",
                "contract_id": record.get("contract_id"),
                "consumer_id": record.get("consumer_id"),
                "consumer_path": record.get("consumer_path"),
                "relation": record.get("relation"),
                "declared": record.get("declared"),
                "reverse_link": record.get("reverse_link"),
                "consumer_status": record.get("consumer_status"),
                "verification_status": record.get("verification_status"),
                "freshness": _normalize_freshness(record.get("freshness")),
                "current_pass_eligible": record.get("current_pass_eligible"),
                "flags": record.get("flags") or [],
                "evidence_refs": record.get("evidence_refs") or [],
                "provenance": _record_provenance(ctx, record),
                "drilldown": _record_drilldown(record, f"Consumer {record.get('consumer_id')} {record.get('relation')} {record.get('contract_id')}"),
            }
        )
    measurements: list[dict[str, Any]] = []
    for mid, label, unit, value in (
        ("contract_refs", "Contract references", "contracts", csum.get("contract_refs")),
        ("contract_revisions", "Contract revisions", "revisions", csum.get("revisions")),
        ("contract_consumers", "Contract consumers", "consumers", csum.get("consumers")),
        ("contracts_resolved_to_git", "Resolved to Git", "contracts", csum.get("resolved_to_git")),
        ("contracts_unresolved_lineage", "Unresolved lineage", "contracts", csum.get("unresolved_lineage")),
    ):
        ok = isinstance(value, int) and not isinstance(value, bool) and csum.get("status") == "VALUE"
        measurements.append(
            _measurement(
                mid, label, value if ok else None, unit, "VALUE" if ok else "UNKNOWN", prov,
                _drilldown(f"{label}: {value if ok else 'UNKNOWN'} (lineage status counts preserved)", base_refs),
                [
                    f"lineage_status_counts={json.dumps(csum.get('lineage_status_counts'), sort_keys=True)}"
                    if isinstance(csum.get("lineage_status_counts"), dict) else None,
                    f"verification_status={csum.get('verification_status')}" if csum.get("verification_status") else None,
                ],
            )
        )
    unresolved = csum.get("unresolved_lineage")
    state = _source_state_for_block(ctx, src, True)
    if csum.get("status") != "VALUE":
        state = "UNKNOWN"
    elif isinstance(unresolved, int) and unresolved > 0:
        state = "PARTIAL"
    elif csum.get("verification_status") in ("UNKNOWN", "PARTIAL", "FAIL"):
        state = "PARTIAL"
    return {
        "state": state,
        "measurements": measurements,
        "items": items[:MAX_ROWS],
        "provenance": prov,
        "drilldown": _drilldown("Contract registry: refs, revisions and consumers with Git lineage and evidence", base_refs),
        "notes": _dedupe_sorted(
            [
                "Contract references, revisions and consumers are preserved with lineage_status and exact SHAs.",
                "Unresolved or stale contract lineage is explicit and never counted as current PASS.",
                f"Showing {min(len(items), MAX_ROWS)} of {len(items)} contract item(s)." if len(items) > MAX_ROWS else None,
            ]
        ),
    }


def _build_sql(ctx: _Ctx) -> dict[str, Any]:
    src = ctx.telemetry_src
    data_integrity = ctx.telemetry.get("data_integrity") if ctx.telemetry and isinstance(ctx.telemetry.get("data_integrity"), dict) else {}
    checks = data_integrity.get("checks") if isinstance(data_integrity.get("checks"), dict) else {}
    observations = _telemetry_entity(ctx, "schema_observations")
    migrations = _telemetry_entity(ctx, "migration_checks")
    if not ctx.telemetry:
        reason = "Governance telemetry not provided/missing; SQL schema/migration governance is UNKNOWN."
        status = "INVALID" if src.provided and src.status == "INVALID" else "UNKNOWN"
        measurements = [
            _missing_measurement(ctx, src, mid, label, unit, status, reason)
            for mid, label, unit in (
                ("schema_observations", "Schema observations", "observations"),
                ("runtime_schema_drift", "Runtime schema drift observations", "observations"),
                ("migration_checks", "Migration checks", "migrations"),
                ("migrations_rollback_tested", "Migrations rollback tested", "migrations"),
            )
        ]
        prov, dd = _telemetry_provenance_for(ctx, summary=reason)
        return {"state": _source_state_for_block(ctx, src, False), "measurements": measurements, "items": [], "provenance": prov, "drilldown": dd, "notes": [reason]}
    prov = _source_provenance(src)
    base_refs = [_source_file_ref(src)]
    items: list[dict[str, Any]] = []
    runtime_drift = 0
    runtime_observed = 0
    runtime_not_run = 0
    expected_obs = 0
    reproduced_obs = 0
    for record in sorted(observations, key=lambda r: (str(r.get("observation_scope") or ""), str(r.get("subject") or ""), str(r.get("record_id") or ""))):
        scope = record.get("observation_scope")
        drift_status_value = record.get("drift_status")
        if scope == "RUNTIME":
            if drift_status_value in ("DRIFT", "NO_DRIFT"):
                runtime_observed += 1
                if drift_status_value == "DRIFT":
                    runtime_drift += 1
            else:
                runtime_not_run += 1
        elif scope == "EXPECTED":
            expected_obs += 1
        elif scope == "REPRODUCED":
            reproduced_obs += 1
        base_refs.extend(_record_references(record))
        items.append(
            {
                "id": str(record.get("observation_id") or record.get("record_id")),
                "kind": "schema_observation",
                "observation_id": record.get("observation_id"),
                "observation_scope": scope,
                "subject": record.get("subject"),
                "schema_name": record.get("schema_name"),
                "fingerprint": record.get("fingerprint"),
                "expected_fingerprint": record.get("expected_fingerprint"),
                "drift_status": drift_status_value,
                "drift_details": record.get("drift_details") or [],
                "verification_status": record.get("verification_status"),
                "notes": record.get("notes") or [],
                "freshness": _normalize_freshness(record.get("freshness")),
                "current_pass_eligible": record.get("current_pass_eligible"),
                "candidate_match": record.get("candidate_match"),
                "flags": record.get("flags") or [],
                "evidence_refs": record.get("evidence_refs") or [],
                "provenance": _record_provenance(ctx, record),
                "drilldown": _record_drilldown(record, f"Schema observation {record.get('observation_id')} scope={scope} drift={drift_status_value}"),
            }
        )
    rollback_true = 0
    rollback_unknown = 0
    for record in sorted(migrations, key=lambda r: (str(r.get("migration_id") or ""), str(r.get("record_id") or ""))):
        rollback = record.get("rollback_tested")
        if rollback is True:
            rollback_true += 1
        elif rollback is None:
            rollback_unknown += 1
        items.append(
            {
                "id": str(record.get("migration_id") or record.get("record_id")),
                "kind": "migration_check",
                "migration_id": record.get("migration_id"),
                "migration_path": record.get("migration_path"),
                "from_version": record.get("from_version"),
                "to_version": record.get("to_version"),
                "reversible": record.get("reversible"),
                "forward_tested": record.get("forward_tested"),
                "rollback_tested": rollback,
                "destructive": record.get("destructive"),
                "verification_status": record.get("verification_status"),
                "notes": record.get("notes") or [],
                "freshness": _normalize_freshness(record.get("freshness")),
                "current_pass_eligible": record.get("current_pass_eligible"),
                "candidate_match": record.get("candidate_match"),
                "flags": record.get("flags") or [],
                "evidence_refs": record.get("evidence_refs") or [],
                "provenance": _record_provenance(ctx, record),
                "drilldown": _record_drilldown(record, f"Migration {record.get('migration_id')} {record.get('from_version')}→{record.get('to_version')} rollback_tested={rollback}"),
            }
        )
    runtime_detail = f"expected={expected_obs}; reproduced={reproduced_obs}; runtime_observed={runtime_observed}; runtime_not_run={runtime_not_run}"
    runtime_value = runtime_drift if runtime_observed > 0 else None
    if runtime_observed == 0:
        runtime_status = "NOT_RUN" if (runtime_not_run > 0 or not observations) else "UNKNOWN"
    elif runtime_not_run > 0:
        runtime_status = "PARTIAL"
    else:
        runtime_status = "VALUE"
    measurements = []
    for mid, label, unit, value, notes in (
        ("schema_observations", "Schema observations", "observations", len(observations), [f"expected={expected_obs}; reproduced={reproduced_obs}; runtime={runtime_drift}"]),
        ("runtime_schema_drift", "Runtime schema drift observations", "observations", runtime_value, [runtime_detail, "Runtime drift observations are explicit and excluded from clean schema claims."]),
        ("migration_checks", "Migration checks", "migrations", len(migrations), [f"rollback_tested_true={rollback_true}; rollback_unknown={rollback_unknown}"]),
        (
            "migrations_rollback_tested",
            "Migrations rollback tested",
            "migrations",
            rollback_true if rollback_unknown == 0 and migrations else None,
            ["NOT_RUN/UNKNOWN when rollback coverage is not recorded."] if rollback_unknown or not migrations else [],
        ),
    ):
        if mid == "runtime_schema_drift":
            st = runtime_status
        elif mid == "schema_observations":
            st = "VALUE" if observations else "NOT_RUN"
        elif value is None:
            st = "UNKNOWN" if migrations else "NOT_RUN"
        elif mid == "migrations_rollback_tested" and rollback_unknown:
            st = "PARTIAL"
        else:
            st = "VALUE"
        measurements.append(
            _measurement(mid, label, value, unit, st, prov, _drilldown(f"{label}: {value if value is not None else st}", base_refs), notes)
        )
    drift = any(item.get("drift_status") == "DRIFT" for item in items)
    state = _source_state_for_block(ctx, src, True)
    if drift or not observations:
        state = "PARTIAL" if drift else state
    elif runtime_not_run and state in ("OK",):
        state = "PARTIAL"
    return {
        "state": state,
        "measurements": measurements,
        "items": items[:MAX_ROWS],
        "provenance": prov,
        "drilldown": _drilldown("SQL schema observations, drift, migrations and tests", base_refs),
        "notes": _dedupe_sorted(
            [
                "Expected/reproduced/runtime schema observations and migration checks are kept distinct.",
                "Runtime drift and untested rollback remain explicit; UNKNOWN is never zero.",
                f"Showing {min(len(items), MAX_ROWS)} of {len(items)} SQL governance item(s)." if len(items) > MAX_ROWS else None,
            ]
        ),
    }


def _build_architecture(ctx: _Ctx) -> dict[str, Any]:
    src = ctx.telemetry_src
    checks = _telemetry_entity(ctx, "architecture_checks")
    if not ctx.telemetry:
        reason = "Governance telemetry not provided/missing; architecture checks are UNKNOWN."
        status = "INVALID" if src.provided and src.status == "INVALID" else "UNKNOWN"
        measurements = [
            _missing_measurement(ctx, src, "architecture_checks", "Architecture checks", "checks", status, reason),
            _missing_measurement(ctx, src, "architecture_findings", "Architecture findings", "findings", status, reason),
            _missing_measurement(ctx, src, "architecture_errors", "Architecture ERROR findings", "findings", status, reason),
            _missing_measurement(ctx, src, "solid_review", "SOLID qualitative review", None, "NOT_RUN", "No executable SOLID compliance result; no percentage fabricated."),
        ]
        prov, dd = _telemetry_provenance_for(ctx, summary=reason)
        return {"state": _source_state_for_block(ctx, src, False), "measurements": measurements, "items": [], "findings": [], "provenance": prov, "drilldown": dd, "notes": [reason]}
    prov = _source_provenance(src)
    base_refs = [_source_file_ref(src)]
    items: list[dict[str, Any]] = []
    findings_rows: list[dict[str, Any]] = []
    error_findings = 0
    for record in sorted(checks, key=lambda r: (str(r.get("check_id") or ""), str(r.get("record_id") or ""))):
        base_refs.extend(_record_references(record))
        findings = record.get("findings") if isinstance(record.get("findings"), list) else []
        rprov = _record_provenance(ctx, record)
        items.append(
            {
                "id": str(record.get("check_id") or record.get("record_id")),
                "kind": "architecture_check",
                "check_id": record.get("check_id"),
                "check_type": record.get("check_type"),
                "rule": record.get("rule"),
                "subject": record.get("subject"),
                "severity": record.get("severity"),
                "violations_count": record.get("violations_count"),
                "files_checked": record.get("files_checked"),
                "check_scope": record.get("check_scope"),
                "profile": record.get("profile"),
                "notes": record.get("notes") or [],
                "verification_status": record.get("verification_status"),
                "freshness": _normalize_freshness(record.get("freshness")),
                "current_pass_eligible": record.get("current_pass_eligible"),
                "candidate_match": record.get("candidate_match"),
                "flags": record.get("flags") or [],
                "findings_count": len(findings),
                "evidence_refs": record.get("evidence_refs") or [],
                "provenance": rprov,
                "drilldown": _record_drilldown(record, f"Architecture check {record.get('check_id')} rule={record.get('rule')} status={record.get('verification_status')}"),
            }
        )
        for idx, finding in enumerate(findings):
            if not isinstance(finding, dict):
                continue
            severity = str(finding.get("severity") or "UNKNOWN").upper()
            if severity == "ERROR":
                error_findings += 1
            findings_rows.append(
                {
                    "id": f"{record.get('check_id') or record.get('record_id')}:{idx}:{finding.get('rule') or 'rule'}",
                    "kind": "architecture_finding",
                    "check_id": record.get("check_id"),
                    "check_type": record.get("check_type"),
                    "rule": finding.get("rule") or record.get("rule"),
                    "severity": severity,
                    "message": finding.get("message"),
                    "code": finding.get("code"),
                    "principle": finding.get("principle"),
                    "baseline_status": finding.get("baseline_status"),
                    "original_severity": finding.get("original_severity"),
                    "path": finding.get("path"),
                    "line": finding.get("line"),
                    "verification_status": record.get("verification_status"),
                    "current_pass_eligible": record.get("current_pass_eligible"),
                    "candidate_match": record.get("candidate_match"),
                    "freshness": _normalize_freshness(record.get("freshness")),
                    "provenance": rprov,
                    "drilldown": _drilldown(
                        f"Architecture finding {finding.get('rule') or record.get('rule')} severity={severity}",
                        [
                            *_record_references(record)[:12],
                            {
                                "kind": "rule",
                                "ref": str(finding.get("rule") or record.get("rule") or "UNKNOWN"),
                                "rule": finding.get("rule") if isinstance(finding.get("rule"), str) else None,
                                "path": finding.get("path") if isinstance(finding.get("path"), str) else None,
                                "line": finding.get("line") if isinstance(finding.get("line"), int) else None,
                                "label": finding.get("message") if isinstance(finding.get("message"), str) else None,
                                "status": severity,
                            },
                        ],
                    ),
                }
            )
    measurement_specs = (
        ("architecture_checks", "Architecture checks", "checks", len(checks) if checks else None, "VALUE" if checks else "UNKNOWN"),
        ("architecture_findings", "Architecture findings", "findings", len(findings_rows) if checks else None, "VALUE" if checks else "UNKNOWN"),
        ("architecture_errors", "Architecture ERROR findings", "findings", error_findings if checks else None, "VALUE" if checks else "UNKNOWN"),
    )
    measurements = [
        _measurement(
            mid, label, value, unit, status, prov,
            _drilldown(f"{label}: {value if value is not None else 'not run/unknown'}", base_refs),
            [] if checks else ["No architecture checks were produced in supplied telemetry; validators not run or unavailable."],
        )
        for mid, label, unit, value, status in measurement_specs
    ]
    measurements.append(
        _measurement(
            "solid_review",
            "SOLID qualitative review",
            None,
            None,
            "NOT_RUN",
            prov,
            _drilldown(
                "No executable SOLID compliance result in supplied inputs; no percentage fabricated.",
                [*base_refs, {"kind": "rule", "ref": "solid", "rule": "SOLID", "label": "qualitative review not run", "status": "NOT_RUN"}],
            ),
            ["SOLID review is qualitative; no compliance percentage is computed."],
            display="NOT_RUN",
        )
    )
    state = _source_state_for_block(ctx, src, True)
    if checks and (error_findings or any(item.get("verification_status") in ("FAIL", "PARTIAL", "UNKNOWN") for item in checks)):
        state = "PARTIAL"
    elif not checks:
        state = "UNKNOWN"
    return {
        "state": state,
        "measurements": measurements,
        "items": items[:MAX_ROWS],
        "findings": findings_rows[:MAX_ROWS * 2],
        "provenance": prov,
        "drilldown": _drilldown("Architecture checks and findings (rules, paths, lines, severity, evidence)", base_refs),
        "notes": _dedupe_sorted(
            [
                "Architecture findings preserve rule/path/line/severity; no SOLID compliance percentage is fabricated.",
                "Findings from non-current/stale records are marked with their freshness and current_pass_eligible.",
                f"Showing {min(len(findings_rows), MAX_ROWS * 2)} of {len(findings_rows)} finding(s)." if len(findings_rows) > MAX_ROWS * 2 else None,
            ]
        ),
    }


def _find_quality_signals(ctx: _Ctx, qid: str) -> dict[str, Any] | None:
    """Return the latest quality signal metric for qid from telemetry quality results."""
    results = [
        r for r in _telemetry_entity(ctx, "governance_results") if r.get("result_kind") == "QUALITY_RECEIPT"
    ]
    results.sort(key=lambda r: (str(r.get("observed_at") or ""), str(r.get("record_id") or "")))
    for record in reversed(results):
        signals = record.get("signals") if isinstance(record.get("signals"), dict) else {}
        raw_metrics = signals.get("quality_metrics") if isinstance(signals.get("quality_metrics"), dict) else {}
        raw = raw_metrics.get(qid)
        if isinstance(raw, dict):
            return {"record": record, "metric": raw}
    return None


def _build_continuity(ctx: _Ctx) -> dict[str, Any]:
    telemetry_quality_present = False
    measurements: list[dict[str, Any]] = []
    refs: list[dict[str, Any]] = []
    notes: list[str] = []
    # Prefer direct quality receipts for Q07/Q08/Q11/Q15; else telemetry quality signals.
    valid_receipts = sorted(
        ctx.quality_receipts,
        key=lambda s: (str((s.data or {}).get("generated_at_utc") or ""), str((s.data or {}).get("task_id") or ""), s.source_id),
    )
    if valid_receipts:
        primary = valid_receipts[-1]
        pdata = primary.data or {}
        prov = _source_provenance(
            primary,
            evidence_refs=[e.get("reference") for e in (pdata.get("evidence") or []) if isinstance(e, dict)],
        )
        refs = [_source_file_ref(primary), {"kind": "task", "ref": str(pdata.get("task_id") or "UNKNOWN"), "label": pdata.get("project"), "status": pdata.get("verdict")}]
        for entry in pdata.get("evidence") or []:
            if isinstance(entry, dict) and isinstance(entry.get("reference"), str):
                refs.append({"kind": "evidence", "ref": entry["reference"], "evidence_ref": entry["reference"], "status": "REFERENCED"})
        for qid, label, field in (
            ("Q07", "Context retention", "context_retention"),
            ("Q08", "Context accuracy", None),
            ("Q11", "Knowledge reuse", None),
            ("Q15", "Engineering continuity", None),
        ):
            raw = (pdata.get("metrics") or {}).get(qid) if isinstance(pdata.get("metrics"), dict) else None
            if isinstance(raw, dict):
                qstatus = _coerce_status(raw.get("status"), "UNKNOWN")
                qvalue = raw.get("value") if _is_scalar(raw.get("value")) else None
                qunit = raw.get("unit") if isinstance(raw.get("unit"), str) else None
                measurements.append(
                    _measurement(qid, label, qvalue, qunit, qstatus, prov, _drilldown(f"{qid} {label} from quality receipt", refs), [])
                )
            else:
                measurements.append(_measurement(qid, label, None, None, "UNKNOWN", prov, _drilldown(f"{qid} missing from quality receipt", refs), []))
        value = pdata.get(field) if field else None
        unit = "ratio" if isinstance(value, float) else ("count" if isinstance(value, int) and not isinstance(value, bool) else None)
        measurements.insert(
            0,
            _measurement(
                "context_retention",
                "Context retention",
                value if _is_scalar(value) else None,
                unit,
                "VALUE" if value is not None else "UNKNOWN",
                prov,
                _drilldown("Context retention from quality receipt", refs),
                ["Context continuity metrics reported by quality receipt; no longitudinal benchmark implied."],
            ),
        )
        telemetry_quality_present = True
        notes.append("Continuity metrics derived from supplied quality receipt.")
    elif ctx.telemetry and _find_quality_signals(ctx, "Q07") is not None:
        telemetry_quality_present = True
        result_record = _find_quality_signals(ctx, "Q07")["record"]
        prov = _record_provenance(ctx, result_record)
        refs = _record_references(result_record)
        signals = result_record.get("signals") if isinstance(result_record.get("signals"), dict) else {}
        raw_metrics = signals.get("quality_metrics") if isinstance(signals.get("quality_metrics"), dict) else {}
        for qid, label in (("Q07", "Context retention"), ("Q08", "Context accuracy"), ("Q11", "Knowledge reuse"), ("Q15", "Engineering continuity")):
            raw = raw_metrics.get(qid)
            if isinstance(raw, dict):
                measurements.append(
                    _measurement(
                        qid, label, raw.get("value") if _is_scalar(raw.get("value")) else None,
                        raw.get("unit") if isinstance(raw.get("unit"), str) else None,
                        _coerce_status(raw.get("status"), "UNKNOWN"), prov,
                        _drilldown(f"{qid} {label} from governance telemetry quality result", refs), [],
                    )
                )
            else:
                measurements.append(_measurement(qid, label, None, None, "UNKNOWN", prov, _drilldown(f"{qid} missing", refs), []))
        raw_retention = signals.get("context_retention")
        measurements.insert(
            0,
            _measurement(
                "context_retention", "Context retention",
                raw_retention if _is_scalar(raw_retention) else None,
                "ratio" if isinstance(raw_retention, float) else None,
                "VALUE" if raw_retention is not None else "UNKNOWN", prov,
                _drilldown("Context retention from governance telemetry quality signals", refs), [],
            ),
        )
        for mid, label, key in (("first_pass", "First-pass acceptance", "first_pass"), ("rework_iterations", "Rework iterations", "rework_iterations")):
            val = signals.get(key)
            measurements.append(
                _measurement(
                    mid, label, val if _is_scalar(val) else None,
                    "iterations" if mid == "rework_iterations" else None,
                    "VALUE" if val is not None else "UNKNOWN", prov,
                    _drilldown(f"{label} from governance telemetry quality signals", refs), [],
                )
            )
        notes.append("Continuity metrics derived from governance telemetry quality signals.")
    else:
        # Fall back to analytics agents metrics (explicit statuses preserved).
        src = ctx.analytics_src
        for mid, label, group in (
            ("context_retention", "Context retention", "agents"),
            ("rework_iterations", "Rework iterations", "agents"),
            ("first_pass", "First-pass acceptance", "overview"),
        ):
            measurement = _analytics_metric_measurement(ctx, group, mid, label=label)
            if mid == "rework_iterations" and ctx.analytics and _metric_raw(ctx.analytics, group, mid) is None:
                measurement = _missing_measurement(ctx, src, mid, label, "iterations", "NOT_RUN" if ctx.analytics else "UNKNOWN", "Rework metric not present in supplied sources.")
            measurements.append(measurement)
        for qid, label in (("Q07", "Context retention"), ("Q08", "Context accuracy"), ("Q11", "Knowledge reuse"), ("Q15", "Engineering continuity")):
            qsrc = ctx.src_for("quality_receipt")
            measurements.append(
                _missing_measurement(
                    ctx, qsrc if not ctx.quality_receipts else ctx.quality_srcs[0], qid, label, None,
                    "NOT_RUN" if (ctx.telemetry or ctx.analytics) else "UNKNOWN",
                    "No quality receipt/quality signals provided for this continuity metric; NOT_RUN.",
                )
            )
        notes.append("No quality receipt or quality signals present; Q07/Q08/Q11/Q15 and continuity probes are NOT_RUN/UNKNOWN.")
        prov = _source_provenance(src if ctx.analytics else ctx.telemetry_src)
        refs = [_source_file_ref(src if ctx.analytics else ctx.telemetry_src)]
    if not telemetry_quality_present and not measurements:
        prov = _source_provenance(ctx.telemetry_src)
        refs = [_source_file_ref(ctx.telemetry_src)]
    # State.
    statuses = [m["status"] for m in measurements]
    if any(s in ("VALUE", "PASS", "FAIL") for s in statuses):
        state = "PARTIAL" if any(s in ("UNKNOWN", "NOT_RUN", "PARTIAL", "NOT_APPLICABLE", "BLOCKED", "STALE") for s in statuses) else "OK"
    elif all(s == "NOT_RUN" for s in statuses):
        state = "NOT_RUN"
    elif not ctx.any_provided:
        state = "DISCONNECTED"
    elif any(s == "INVALID" for s in statuses) or (ctx.quality_srcs and all(s.provided and not s.valid for s in ctx.quality_srcs) and not ctx.telemetry and not ctx.analytics):
        state = "INVALID"
    else:
        state = "UNKNOWN"
    if state in ("OK", "PARTIAL") and ctx.telemetry_src.valid and ctx.telemetry_src.freshness.get("status") == "STALE" and not ctx.analytics_src.valid:
        state = "STALE"
    return {
        "state": state,
        "measurements": measurements,
        "items": [],
        "provenance": prov,
        "drilldown": _drilldown("Context continuity, accuracy, knowledge reuse and engineering continuity metrics", refs),
        "notes": _dedupe_sorted(notes + ["Continuity is cross-cutting and evidence-linked; no longitudinal qualification is implied."]),
    }


def _metric_raw(analytics: dict[str, Any] | None, group: str, mid: str) -> dict[str, Any] | None:
    if not isinstance(analytics, dict):
        return None
    metrics = analytics.get("metrics")
    if not isinstance(metrics, dict):
        return None
    grp = metrics.get(group)
    if not isinstance(grp, dict):
        return None
    raw = grp.get(mid)
    return raw if isinstance(raw, dict) else None


def _gate_rows_from_telemetry(ctx: _Ctx) -> list[dict[str, Any]]:
    summary = _telemetry_summary(ctx)
    gates = summary.get("governance_gates") if isinstance(summary.get("governance_gates"), list) else []
    rows: list[dict[str, Any]] = []
    for row in gates:
        if not isinstance(row, dict):
            continue
        rows.append(row)
    return rows


def _gate_row_entity(ctx: _Ctx, row: dict[str, Any]) -> dict[str, Any]:
    project_id = str(row.get("project_id") or "UNKNOWN")
    gate = str(row.get("gate") or "UNKNOWN")
    status = _coerce_status(row.get("status"), "UNKNOWN")
    current = row.get("current_candidate_pass") if isinstance(row.get("current_candidate_pass"), bool) else False
    refs: list[dict[str, Any]] = [_source_file_ref(ctx.telemetry_src)]
    for ev in row.get("evidence_refs") or []:
        if isinstance(ev, str):
            refs.append({"kind": "evidence", "ref": ev, "evidence_ref": ev, "status": "REFERENCED"})
    for sha in row.get("source_shas") or []:
        if isinstance(sha, str):
            refs.append({"kind": "sha", "ref": sha, "sha": sha, "label": "source SHA", "source_sha": sha, "status": "UNKNOWN" if sha == "UNKNOWN" else None})
    refs.append({"kind": "gate", "ref": f"{project_id}:{gate}", "rule": gate, "label": project_id, "status": status})
    prov = _provenance(
        source_ids=row.get("source_ids") or [ctx.telemetry_src.source_id],
        source_paths=[ctx.telemetry_src.path],
        evidence_refs=row.get("evidence_refs") or [],
        source_shas=row.get("source_shas") or ["UNKNOWN"],
        candidate_shas=[row.get("candidate_sha") or "UNKNOWN"] if isinstance(row.get("candidate_sha"), str) else ["UNKNOWN"],
        observed_at=row.get("observed_at"),
        freshness=row.get("freshness"),
        content_digests=[ctx.telemetry_src.content_digest] if ctx.telemetry_src.content_digest else [],
        stale=(row.get("freshness") or {}).get("status") == "STALE" if isinstance(row.get("freshness"), dict) else None,
    )
    return {
        "id": f"{project_id}:{gate}",
        "kind": "governance_gate",
        "project_id": project_id,
        "gate": gate,
        "status": status,
        "current_candidate_pass": current,
        "counts": row.get("counts") if isinstance(row.get("counts"), dict) else {},
        "current_counts": row.get("current_counts") if isinstance(row.get("current_counts"), dict) else {},
        "total_records": row.get("total_records") if isinstance(row.get("total_records"), int) else None,
        "current_records": row.get("current_records") if isinstance(row.get("current_records"), int) else None,
        "current_pass_eligible_records": row.get("current_pass_eligible_records") if isinstance(row.get("current_pass_eligible_records"), int) else None,
        "non_current_records": row.get("non_current_records") if isinstance(row.get("non_current_records"), int) else None,
        "flags": row.get("flags") or [],
        "source_ids": row.get("source_ids") or [],
        "source_shas": row.get("source_shas") or ["UNKNOWN"],
        "evidence_refs": row.get("evidence_refs") or [],
        "observed_at": _normalize_ts(row.get("observed_at")),
        "freshness": _normalize_freshness(row.get("freshness")),
        "provenance": prov,
        "drilldown": _drilldown(f"Governance gate {project_id}/{gate}: {status} (current_candidate_pass={str(current).lower()})", refs),
    }


def _gate_rows_from_quality(ctx: _Ctx) -> list[dict[str, Any]]:
    """Build gate row summaries from direct quality receipts when telemetry is absent."""
    if not ctx.quality_receipts:
        return []
    statuses_by_key: dict[tuple[str, str], list[tuple[str, InputSource, dict[str, Any] | None]]] = {}
    for src in sorted(ctx.quality_receipts, key=lambda s: s.source_id):
        data = src.data or {}
        project = str(data.get("project") or "UNKNOWN")
        gates = data.get("critical_gates") if isinstance(data.get("critical_gates"), dict) else {}
        for gate in CRITICAL_GATES:
            raw = gates.get(gate)
            if isinstance(raw, dict):
                status = _coerce_status(raw.get("status"), "UNKNOWN")
                evidence = raw.get("evidence") if isinstance(raw.get("evidence"), str) else None
            elif isinstance(raw, str):
                status = _coerce_status(raw, "UNKNOWN")
                evidence = None
            else:
                status = "UNKNOWN"
                evidence = None
            statuses_by_key.setdefault((project, gate), []).append((status, src, {"evidence": evidence} if evidence else None))
    precedence = {"FAIL": 0, "BLOCKED": 1, "PARTIAL": 2, "STALE": 3, "UNKNOWN": 4, "NOT_RUN": 5, "NOT_APPLICABLE": 6, "PASS": 7}
    rows: list[dict[str, Any]] = []
    for (project, gate), entries in sorted(statuses_by_key.items()):
        statuses = [e[0] for e in entries]
        combined = sorted(statuses, key=lambda s: precedence.get(s, 4))[0]
        counts = {key: 0 for key in ("PASS", "FAIL", "PARTIAL", "NOT_RUN", "UNKNOWN", "BLOCKED", "NOT_APPLICABLE")}
        for status in statuses:
            counts[status] = counts.get(status, 0) + 1
        current = combined == "PASS" and all(s == "PASS" for s in statuses)
        evidence_refs = _dedupe_sorted(
            [e[2]["evidence"] for e in entries if isinstance(e[2], dict) and isinstance(e[2].get("evidence"), str)]
            + [r for src in (e[1] for e in entries) for r in src.evidence_refs]
        )
        first_src = entries[0][1]
        observed = max((e[1].observed_at for e in entries if e[1].observed_at), default=None)
        fresh_statuses = [e[1].freshness.get("status") for e in entries]
        fresh = "STALE" if "STALE" in fresh_statuses else ("CURRENT" if "CURRENT" in fresh_statuses else "UNKNOWN")
        prov = _source_provenance(
            first_src,
            evidence_refs=evidence_refs,
            observed_at=observed,
            freshness=_empty_freshness(status=fresh, as_of=ctx.as_of, observed_at=observed, max_age_seconds=ctx.max_age_seconds),
        )
        refs: list[dict[str, Any]] = [{"kind": "gate", "ref": f"{project}:{gate}", "rule": gate, "label": "quality receipt gate", "status": combined}]
        for ref in evidence_refs:
            refs.append({"kind": "evidence", "ref": ref, "evidence_ref": ref, "status": "REFERENCED"})
        for src_id in _dedupe_sorted(e[1].source_id for e in entries):
            src_obj = next(s for s in ctx.quality_srcs if s.source_id == src_id)
            refs.append({"kind": "source_file", "ref": src_obj.path, "path": src_obj.path, "status": src_obj.status})
        rows.append(
            {
                "id": f"{project}:{gate}",
                "kind": "governance_gate",
                "project_id": project,
                "gate": gate,
                "status": combined,
                "current_candidate_pass": current,
                "counts": counts,
                "current_counts": counts,
                "total_records": len(entries),
                "current_records": sum(1 for s in statuses if s == "PASS" and current),
                "current_pass_eligible_records": sum(1 for s in statuses if s == "PASS" and current),
                "non_current_records": sum(1 for s in statuses if s != "PASS" or not current),
                "flags": ["DERIVED_FROM_QUALITY_RECEIPT"],
                "source_ids": _dedupe_sorted(e[1].source_id for e in entries),
                "source_shas": _dedupe_sorted([e[1].source_shas[0] if e[1].source_shas else "UNKNOWN" for e in entries]),
                "evidence_refs": evidence_refs,
                "observed_at": observed,
                "freshness": prov["freshness"],
                "provenance": prov,
                "drilldown": _drilldown(f"Critical gate {project}/{gate}: {combined} (derived from quality receipts)", refs),
            }
        )
    return rows


def _build_gates(ctx: _Ctx) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """Return (gate_rows, measurements, provenance, drilldown)."""
    src = ctx.telemetry_src
    if ctx.telemetry:
        raw_rows = _gate_rows_from_telemetry(ctx)
        rows = [_gate_row_entity(ctx, row) for row in sorted(raw_rows, key=lambda r: (str(r.get("project_id") or ""), str(r.get("gate") or "")))]
        prov = _source_provenance(src)
        refs = [_source_file_ref(src)]
        for row in rows[:MAX_ROWS]:
            refs.extend(row["drilldown"]["references"][:5])
    else:
        rows = _gate_rows_from_quality(ctx)
        if rows:
            prov = rows[0]["provenance"]
            refs = [_source_file_ref(ctx.quality_srcs[0])] + [
                {"kind": "gate", "ref": row["id"], "rule": row["gate"], "label": row["project_id"], "status": row["status"]}
                for row in rows
            ]
        else:
            status = "INVALID" if src.provided and src.status == "INVALID" else ("UNKNOWN" if ctx.any_provided else "DISCONNECTED")
            reason = "Governance telemetry not provided/missing; governance gates are UNKNOWN." if status != "DISCONNECTED" else "No inputs provided; governance gates are DISCONNECTED."
            prov = _source_provenance(src)
            refs = [_source_file_ref(src)]
            rows = []
            measurements = [
                _missing_measurement(ctx, src, "governance_gates", "Governance gates", "gates", "UNKNOWN" if status != "DISCONNECTED" else "DISCONNECTED", reason)
            ]
            return rows, measurements, prov, _drilldown(reason, refs)
    counts = {"PASS": 0, "FAIL": 0, "PARTIAL": 0, "NOT_RUN": 0, "UNKNOWN": 0, "BLOCKED": 0, "NOT_APPLICABLE": 0, "STALE": 0}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    has_source = bool(rows)
    measurements = []
    for mid, label, status_key in (
        ("gates_pass", "Gates PASS (current candidate)", "PASS"),
        ("gates_fail", "Gates FAIL", "FAIL"),
        ("gates_blocked", "Gates BLOCKED", "BLOCKED"),
        ("gates_not_run", "Gates NOT_RUN", "NOT_RUN"),
        ("gates_unknown", "Gates UNKNOWN", "UNKNOWN"),
        ("gates_stale", "Gates STALE", "STALE"),
    ):
        if not has_source:
            measurements.append(_missing_measurement(ctx, src, mid, label, "gates", "UNKNOWN", "No governance gate rows in supplied sources."))
            continue
        value = counts.get(status_key, 0)
        if status_key == "PASS":
            # Current pass counts only rows with current_candidate_pass true.
            value = sum(1 for row in rows if row["status"] == "PASS" and row.get("current_candidate_pass"))
        measurements.append(
            _measurement(
                mid, label, value, "gates", "VALUE", prov,
                _drilldown(f"{label}: {value} of {len(rows)} gate row(s)", refs),
                ["Non-current/stale rows do not count as current PASS."] if status_key == "PASS" else [],
            )
        )
    return rows, measurements, prov, _drilldown("Governance gates with current candidate pass eligibility, counts and evidence", refs)


def _build_independent_acceptance(ctx: _Ctx, gate_rows: list[dict[str, Any]]) -> dict[str, Any]:
    measurements: list[dict[str, Any]] = []
    refs: list[dict[str, Any]] = []
    rows_by_gate: dict[str, list[dict[str, Any]]] = {}
    for row in gate_rows:
        rows_by_gate.setdefault(row["gate"], []).append(row)
    key_gates = (
        ("required_independent_review", "Independent review"),
        ("production_authorization", "Production authorization"),
        ("mandatory_acceptance_criteria", "Mandatory acceptance criteria"),
        ("exact_sha_evidence_integrity", "Exact SHA/evidence integrity"),
    )
    for gate, label in key_gates:
        gate_entries = rows_by_gate.get(gate, [])
        if gate_entries:
            # Deterministic combined status: worst status across projects, current pass only if all PASS.
            precedence = {"FAIL": 0, "BLOCKED": 1, "STALE": 2, "PARTIAL": 3, "UNKNOWN": 4, "NOT_RUN": 5, "NOT_APPLICABLE": 6, "PASS": 7}
            worst = sorted(gate_entries, key=lambda r: precedence.get(r["status"], 4))[0]
            status = worst["status"]
            value = status if status in ("PASS", "FAIL", "BLOCKED", "STALE") else None
            notes = []
            for entry in gate_entries:
                if not entry.get("current_candidate_pass"):
                    notes.append(f"{entry['project_id']}: current_candidate_pass=false (freshness={entry['freshness'].get('status')})")
            display = status if status in MISSING_DISPLAY_STATUSES else status
            if any(not entry.get("current_candidate_pass") for entry in gate_entries) and status == "PASS":
                display = "PASS (NOT CURRENT)"
            prov = worst["provenance"]
            refs.extend(worst["drilldown"]["references"][:8])
            measurements.append(
                _measurement(
                    gate, label, value, None, status, prov,
                    _drilldown(f"{label} gate status: {display}", worst["drilldown"]["references"]),
                    notes,
                    display=display,
                )
            )
        else:
            measurements.append(
                _missing_measurement(ctx, ctx.telemetry_src, gate, label, None, "UNKNOWN", "Governance gate not present in supplied sources; UNKNOWN is not PASS.")
            )
    # Acceptance outcomes cross-check (quality verdict / analytics accepted_tasks).
    if ctx.quality_receipts:
        primary = sorted(ctx.quality_receipts, key=lambda s: (str((s.data or {}).get("generated_at_utc") or ""), s.source_id))[-1]
        pdata = primary.data or {}
        prov = _source_provenance(primary)
        for mid, label, value in (
            ("accepted_outcomes", "Accepted outcome (latest quality receipt)", pdata.get("verdict")),
            ("first_pass", "First-pass acceptance (latest quality receipt)", pdata.get("first_pass")),
            ("quality_verdict", "Quality verdict (latest quality receipt)", pdata.get("quality_verdict")),
        ):
            measurements.append(
                _measurement(
                    mid, label, value if _is_scalar(value) else None,
                    None, "VALUE" if value is not None else "UNKNOWN", prov,
                    _drilldown(f"{label}: {value}", [_source_file_ref(primary), {"kind": "task", "ref": str(pdata.get("task_id") or "UNKNOWN"), "status": str(pdata.get("verdict") or "")}]),
                    ["Acceptance is not inferred from agent run completion, CI pass or merge."],
                )
            )
    elif ctx.telemetry:
        telemetry_quality = [
            r for r in _telemetry_entity(ctx, "governance_results") if r.get("result_kind") == "QUALITY_RECEIPT"
        ]
        if telemetry_quality:
            primary = sorted(
                telemetry_quality,
                key=lambda r: (str(r.get("observed_at") or ""), str(r.get("record_id") or "")),
            )[-1]
            signals = primary.get("signals") if isinstance(primary.get("signals"), dict) else {}
            prov = _record_provenance(ctx, primary)
            refs.extend(_record_references(primary)[:8])
            for mid, label, value, unit in (
                ("accepted_outcomes", "Accepted outcome (telemetry)", primary.get("overall_verdict") or signals.get("overall_verdict"), None),
                ("quality_verdict", "Quality verdict (telemetry)", primary.get("quality_verdict") or signals.get("quality_verdict"), None),
                ("first_pass", "First-pass acceptance (telemetry)", signals.get("first_pass") if isinstance(signals.get("first_pass"), bool) else None, None),
                ("rework_iterations", "Rework iterations (telemetry)", signals.get("rework_iterations") if isinstance(signals.get("rework_iterations"), int) and not isinstance(signals.get("rework_iterations"), bool) else None, "iterations"),
            ):
                measurements.append(
                    _measurement(
                        mid,
                        label,
                        value if _is_scalar(value) else None,
                        unit,
                        "VALUE" if value is not None else "UNKNOWN",
                        prov,
                        _record_drilldown(primary, f"{label}: {value if value is not None else 'UNKNOWN'}"),
                        ["Derived from governance telemetry quality result; non-current/stale evidence is excluded from current PASS."],
                    )
                )
        else:
            measurements.append(
                _missing_measurement(
                    ctx, ctx.telemetry_src, "accepted_outcomes", "Accepted outcomes", "tasks", "UNKNOWN",
                    "No quality receipt, telemetry quality result or analytics acceptance data supplied.",
                )
            )
    elif ctx.analytics:
        measurements.append(_analytics_metric_measurement(ctx, "overview", "accepted_tasks", label="Verified accepted tasks", default_unit="tasks"))
        measurements.append(_analytics_metric_measurement(ctx, "overview", "first_pass_acceptance", label="First-pass acceptance"))
    else:
        measurements.append(_missing_measurement(ctx, ctx.src_for("quality_receipt"), "accepted_outcomes", "Accepted outcomes", "tasks", "UNKNOWN" if ctx.any_provided else "DISCONNECTED", "No quality receipt or analytics acceptance data supplied."))
    # State.
    srcs = [ctx.telemetry_src, ctx.analytics_src, *ctx.quality_srcs]
    has_any = any(s.valid for s in srcs)
    if not ctx.any_provided:
        state = "DISCONNECTED"
    elif not has_any:
        state = "INVALID" if ctx.invalid_provided else "UNKNOWN"
    else:
        statuses = [m["status"] for m in measurements]
        if any(s in ("FAIL", "BLOCKED") for s in statuses):
            state = "PARTIAL" if any(s in ("UNKNOWN", "NOT_RUN", "PARTIAL") for s in statuses) else "OK"
        elif any(s in ("UNKNOWN", "NOT_RUN", "PARTIAL", "STALE") for s in statuses):
            state = "PARTIAL"
        else:
            state = "OK"
        state = _apply_stale_state(ctx, state, [s for s in srcs if s.valid])
    prov = _source_provenance(ctx.telemetry_src if ctx.telemetry else (ctx.quality_srcs[0] if ctx.quality_srcs else ctx.analytics_src))
    if not refs:
        refs = [_source_file_ref(ctx.telemetry_src if ctx.telemetry else (ctx.quality_srcs[0] if ctx.quality_srcs else ctx.analytics_src))]
    return {
        "state": state,
        "measurements": measurements,
        "items": gate_rows[:MAX_ROWS],
        "provenance": prov,
        "drilldown": _drilldown("Independent acceptance gates and verified acceptance outcomes", refs),
        "notes": _dedupe_sorted(
            [
                "Independent review, production authorization and exact-SHA evidence gates are reported separately from activity metrics.",
                "Agent completion, CI pass and merge are not acceptance or production proof.",
            ]
        ),
    }


# ---------------------------------------------------------------------------
# coverage
# ---------------------------------------------------------------------------


def _coverage_metric_value(raw: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {"status": "UNKNOWN", "covered": None, "total": None, "percent": None}
    status = raw.get("status")
    covered = raw.get("covered", raw.get("covered_lines"))
    total = raw.get("total", raw.get("num_statements"))
    percent = raw.get("percent", raw.get("percentage"))
    if isinstance(covered, bool) or not isinstance(covered, int):
        covered = None
    if isinstance(total, bool) or not isinstance(total, int):
        total = None
    if isinstance(percent, bool) or not isinstance(percent, (int, float)):
        percent = None
    # Prefer raw counts when both exist to avoid trusting precomputed percentages.
    if isinstance(covered, int) and isinstance(total, int) and total > 0:
        percent = round(covered / total * 100, 2)
    return {"status": _coerce_status(status, "UNKNOWN"), "covered": covered, "total": total, "percent": float(percent) if percent is not None else None}


def _aggregate_metric_rows(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Weighted aggregation over covered/total counts; never averages percentages."""
    counted: list[tuple[int, int]] = []
    missing = 0
    not_run = 0
    unusable = 0
    any_partial = False
    for item in items:
        status = _coerce_status(item.get("status"), "UNKNOWN")
        covered = item.get("covered")
        total = item.get("total")
        if status in ("VALUE", "PARTIAL") and isinstance(covered, int) and isinstance(total, int) and not isinstance(covered, bool) and not isinstance(total, bool) and total > 0 and 0 <= covered <= total:
            counted.append((covered, total))
            if status == "PARTIAL":
                any_partial = True
        elif status == "NOT_RUN":
            not_run += 1
        elif status == "NOT_APPLICABLE":
            pass
        else:
            missing += 1
            unusable += 1
    covered_sum = sum(c for c, _ in counted)
    total_sum = sum(t for _, t in counted)
    if not counted:
        if items and not_run == len(items):
            status = "NOT_RUN"
        else:
            status = "UNKNOWN"
        return {
            "status": status,
            "covered": None,
            "total": None,
            "percent": None,
            "report_count": len(items),
            "counted_report_count": 0,
            "missing_counts_report_count": missing + unusable,
            "not_run_report_count": not_run,
        }
    percent = round(covered_sum / total_sum * 100, 2)
    status = "VALUE"
    if any_partial or missing or not_run or unusable:
        status = "PARTIAL"
    return {
        "status": status,
        "covered": covered_sum,
        "total": total_sum,
        "percent": percent,
        "report_count": len(items),
        "counted_report_count": len(counted),
        "missing_counts_report_count": missing + unusable,
        "not_run_report_count": not_run,
    }


def _coverage_receipt_row(src: InputSource) -> dict[str, Any]:
    data = src.data or {}
    raw_evidence = [data.get("evidence_ref"), data.get("artifact_ref")]
    prov = _source_provenance(src, evidence_refs=[v for v in raw_evidence if isinstance(v, str)])
    refs: list[dict[str, Any]] = [
        _source_file_ref(src),
        {"kind": "sha", "ref": _sha_or_unknown(data.get("source_sha")), "sha": _sha_or_unknown(data.get("source_sha")), "label": "candidate SHA", "source_sha": _sha_or_unknown(data.get("source_sha"))},
        {"kind": "artifact", "ref": str(data.get("artifact_ref") or data.get("receipt_id") or "UNKNOWN"), "artifact": data.get("artifact_ref") if isinstance(data.get("artifact_ref"), str) else None, "label": f"coverage receipt {data.get('receipt_id')}", "status": data.get("status")},
    ]
    if isinstance(data.get("evidence_ref"), str):
        refs.append({"kind": "evidence", "ref": data["evidence_ref"], "evidence_ref": data["evidence_ref"], "status": "REFERENCED"})
    policy = data.get("policy") if isinstance(data.get("policy"), dict) else {}
    return {
        "id": str(data.get("receipt_id") or src.source_id),
        "kind": "coverage_receipt",
        "receipt_id": data.get("receipt_id"),
        "project_id": data.get("project_id"),
        "repository_id": data.get("repository_id"),
        "source_sha": _sha_or_unknown(data.get("source_sha")),
        "baseline_sha": _sha_or_unknown(data.get("baseline_sha")),
        "candidate_match": src.candidate_match,
        "status": _coerce_status(data.get("status"), "UNKNOWN"),
        "gate_status": _coerce_status(data.get("gate_status"), "UNKNOWN"),
        "tool": data.get("tool") if isinstance(data.get("tool"), dict) else {},
        "policy_profile_id": policy.get("profile_id"),
        "summary": _coverage_metric_value(data.get("summary")),
        "breakouts": {
            "branch": _coverage_metric_value((data.get("breakouts") or {}).get("branch") if isinstance(data.get("breakouts"), dict) else None),
            "function": _coverage_metric_value((data.get("breakouts") or {}).get("function") if isinstance(data.get("breakouts"), dict) else None),
        },
        "changed_lines": {
            **_coverage_metric_value(data.get("changed_lines") if isinstance(data.get("changed_lines"), dict) else None),
            "source": (data.get("changed_lines") or {}).get("source") if isinstance(data.get("changed_lines"), dict) else None,
            "changed_files": (data.get("changed_lines") or {}).get("changed_files") if isinstance(data.get("changed_lines"), dict) else None,
        },
        "regression_flag": data.get("regression_flag") if isinstance(data.get("regression_flag"), bool) else None,
        "baseline_delta": data.get("baseline_delta") if isinstance(data.get("baseline_delta"), dict) else {},
        "gate_checks": data.get("gate_checks") if isinstance(data.get("gate_checks"), list) else [],
        "observed_at": _normalize_ts(data.get("observed_at_utc")),
        "freshness": src.freshness,
        "verification": data.get("verification") if isinstance(data.get("verification"), dict) else {},
        "evidence_ref": data.get("evidence_ref") if isinstance(data.get("evidence_ref"), str) else None,
        "artifact_ref": data.get("artifact_ref") if isinstance(data.get("artifact_ref"), str) else None,
        "provenance": prov,
        "drilldown": _drilldown(f"Coverage receipt {data.get('receipt_id')} status={data.get('status')} gate={data.get('gate_status')}", refs),
    }


def _build_coverage(ctx: _Ctx) -> dict[str, Any]:
    notes: list[str] = []
    receipt_rows: list[dict[str, Any]] = []
    for src in sorted(ctx.coverage_receipts, key=lambda s: (str((s.data or {}).get("project_id") or ""), str((s.data or {}).get("receipt_id") or ""), s.source_id)):
        receipt_rows.append(_coverage_receipt_row(src))
    # Governance telemetry coverage rows (already normalized weighted counts).
    governance_rows: list[dict[str, Any]] = []
    summary = _telemetry_summary(ctx)
    raw_cov = summary.get("coverage") if isinstance(summary.get("coverage"), list) else []
    for row in sorted(
        (r for r in raw_cov if isinstance(r, dict)),
        key=lambda r: (str(r.get("project_id") or ""), str(r.get("metric") or "")),
    ):
        project_id = str(row.get("project_id") or "UNKNOWN")
        metric = str(row.get("metric") or "UNKNOWN")
        status = _coerce_status(row.get("status"), "UNKNOWN")
        covered = row.get("covered") if isinstance(row.get("covered"), int) and not isinstance(row.get("covered"), bool) else None
        total = row.get("total") if isinstance(row.get("total"), int) and not isinstance(row.get("total"), bool) else None
        percent = row.get("percent") if isinstance(row.get("percent"), (int, float)) and not isinstance(row.get("percent"), bool) else None
        prov = _provenance(
            source_ids=row.get("source_ids") or [ctx.telemetry_src.source_id],
            source_paths=[ctx.telemetry_src.path],
            evidence_refs=row.get("evidence_refs") or [],
            source_shas=row.get("source_shas") or ["UNKNOWN"],
            candidate_shas=[ctx.telemetry_src.candidate_shas[0]] if ctx.telemetry_src.candidate_shas else ["UNKNOWN"],
            observed_at=row.get("observed_at"),
            freshness=row.get("freshness"),
            content_digests=[ctx.telemetry_src.content_digest] if ctx.telemetry_src.content_digest else [],
        )
        refs: list[dict[str, Any]] = [_source_file_ref(ctx.telemetry_src)]
        for ev in row.get("evidence_refs") or []:
            if isinstance(ev, str):
                refs.append({"kind": "evidence", "ref": ev, "evidence_ref": ev, "status": "REFERENCED"})
        for sha in row.get("source_shas") or []:
            if isinstance(sha, str):
                refs.append({"kind": "sha", "ref": sha, "sha": sha, "source_sha": sha, "label": "source SHA", "status": "UNKNOWN" if sha == "UNKNOWN" else None})
        refs.append({"kind": "record", "ref": f"coverage:{project_id}:{metric}", "rule": "coverage_report", "label": metric, "status": status})
        governance_rows.append(
            {
                "id": f"telemetry:{project_id}:{metric}",
                "kind": "coverage_row",
                "source_kind": "governance_telemetry",
                "project_id": project_id,
                "metric": metric,
                "status": status,
                "covered": covered,
                "total": total,
                "percent": float(percent) if percent is not None else None,
                "report_count": row.get("report_count"),
                "current_record_count": row.get("current_record_count"),
                "non_current_record_count": row.get("non_current_record_count"),
                "counted_report_count": row.get("counted_report_count"),
                "missing_counts_report_count": row.get("missing_counts_report_count"),
                "verification_status": row.get("verification_status"),
                "record_status_counts": row.get("record_status_counts"),
                "notes": row.get("notes") or [],
                "observed_at": _normalize_ts(row.get("observed_at")),
                "freshness": _normalize_freshness(row.get("freshness")),
                "provenance": prov,
                "drilldown": _drilldown(
                    f"{project_id} {metric} coverage: {status} {covered}/{total} ({percent if percent is not None else 'UNKNOWN'}%)"
                    if status == "VALUE" else f"{project_id} {metric} coverage: {status} (UNKNOWN is not zero)",
                    refs,
                ),
            }
        )
    # Weighted aggregation across coverage receipts grouped by project.
    receipt_rows_out: list[dict[str, Any]] = []
    if receipt_rows:
        by_project: dict[str, list[dict[str, Any]]] = {}
        receipt_src_by_id = {row["id"]: src for row, src in zip(receipt_rows, sorted(ctx.coverage_receipts, key=lambda s: (str((s.data or {}).get("project_id") or ""), str((s.data or {}).get("receipt_id") or ""), s.source_id)))}
        for row in receipt_rows:
            by_project.setdefault(str(row.get("project_id") or "UNKNOWN"), []).append(row)
        for project_id in sorted(by_project):
            rows = by_project[project_id]
            srcs = [receipt_src_by_id[row["id"]] for row in rows]
            evidence_refs = _dedupe_sorted(ref for row in rows for ref in row["provenance"]["evidence_refs"])
            observed = max((row["observed_at"] for row in rows if row.get("observed_at")), default=None)
            fresh_statuses = [row["freshness"].get("status") for row in rows]
            fresh = "STALE" if "STALE" in fresh_statuses else ("CURRENT" if "CURRENT" in fresh_statuses else "UNKNOWN")
            prov = _provenance(
                source_ids=[s.source_id for s in srcs],
                source_paths=[s.path for s in srcs],
                evidence_refs=evidence_refs,
                source_shas=[row["source_sha"] for row in rows],
                candidate_shas=[row["source_sha"] for row in rows],
                observed_at=observed,
                freshness=_empty_freshness(status=fresh, as_of=ctx.as_of or observed, observed_at=observed, max_age_seconds=ctx.max_age_seconds),
                content_digests=[s.content_digest for s in srcs if s.content_digest],
            )
            metric_specs = (
                ("lines", "Line coverage", lambda row: row["summary"]),
                ("branches", "Branch coverage", lambda row: row["breakouts"]["branch"]),
                ("functions", "Function coverage", lambda row: row["breakouts"]["function"]),
                ("changed_lines", "Changed-line coverage", lambda row: row["changed_lines"]),
            )
            for metric, label, getter in metric_specs:
                items = [getter(row) for row in rows]
                agg = _aggregate_metric_rows(items)
                refs = []
                for src in srcs:
                    refs.append(_source_file_ref(src))
                for row in rows:
                    for ref in row["drilldown"]["references"][1:5]:
                        refs.append(ref)
                refs.append({"kind": "record", "ref": f"coverage-receipts:{project_id}:{metric}", "rule": "coverage_aggregation", "label": metric, "status": agg["status"]})
                receipt_rows_out.append(
                    {
                        "id": f"receipts:{project_id}:{metric}",
                        "kind": "coverage_row",
                        "source_kind": "coverage_receipts",
                        "project_id": project_id,
                        "metric": metric,
                        "label": label,
                        "status": agg["status"],
                        "covered": agg["covered"],
                        "total": agg["total"],
                        "percent": agg["percent"],
                        "report_count": agg["report_count"],
                        "counted_report_count": agg["counted_report_count"],
                        "missing_counts_report_count": agg["missing_counts_report_count"],
                        "not_run_report_count": agg["not_run_report_count"],
                        "verification_status": _combine_verification([(row.get("verification") or {}).get("status") for row in rows]),
                        "notes": (
                            ["Weighted counts: sum(covered)/sum(total); percentages are never averaged."]
                            + (["Counts missing/unknown in some receipts; aggregation is PARTIAL."] if agg["status"] == "PARTIAL" else [])
                        ),
                        "observed_at": observed,
                        "freshness": prov["freshness"],
                        "provenance": prov,
                        "drilldown": _drilldown(
                            f"{project_id} {metric} weighted across {agg['counted_report_count']}/{agg['report_count']} receipt(s): {agg['status']} "
                            f"{agg['covered']}/{agg['total']} ({agg['percent'] if agg['percent'] is not None else 'UNKNOWN'}%)",
                            refs,
                        ),
                    }
                )
            row_states = [(row.get("status"), row.get("regression_flag")) for row in rows]
            if all(state == "NOT_RUN" for state, _flag in row_states):
                reg_status, reg_value = "NOT_RUN", None
            elif any(flag is True and state in ("VALUE", "PARTIAL", "PASS", "FAIL") for state, flag in row_states):
                reg_status, reg_value = "FAIL", True
            elif all(flag is False and state in ("VALUE", "PARTIAL", "PASS", "FAIL") for state, flag in row_states):
                reg_status, reg_value = "PASS", False
            elif any(flag is False and state in ("VALUE", "PARTIAL", "PASS", "FAIL") for state, flag in row_states):
                reg_status, reg_value = "PARTIAL", None
            else:
                reg_status, reg_value = "UNKNOWN", None
            refs = [_source_file_ref(src) for src in srcs] + [
                {"kind": "rule", "ref": "regression_flag", "rule": "coverage_regression", "label": "per-receipt regression_flag", "status": reg_status}
            ]
            receipt_rows_out.append(
                {
                    "id": f"receipts:{project_id}:regression",
                    "kind": "coverage_row",
                    "source_kind": "coverage_receipts",
                    "project_id": project_id,
                    "metric": "regression",
                    "label": "Coverage regression flag",
                    "status": reg_status,
                    "regression_flag": reg_value,
                    "covered": None,
                    "total": None,
                    "percent": None,
                    "report_count": len(rows),
                    "counted_report_count": len([1 for state, flag in row_states if isinstance(flag, bool) and state in ("VALUE", "PARTIAL", "PASS", "FAIL")]),
                    "missing_counts_report_count": len([1 for state, flag in row_states if not (isinstance(flag, bool) and state in ("VALUE", "PARTIAL", "PASS", "FAIL"))]),
                    "notes": ["Derived from per-receipt regression_flag values; NOT_RUN/missing flags stay NOT_RUN/UNKNOWN."],
                    "observed_at": observed,
                    "freshness": prov["freshness"],
                    "provenance": prov,
                    "drilldown": _drilldown(f"{project_id} coverage regression: {reg_status}", refs),
                }
            )
    primary_rows: list[dict[str, Any]] = receipt_rows_out if receipt_rows_out else governance_rows
    # Measurements: from primary rows; ensure changed_lines and regression placeholders when absent.
    measurements: list[dict[str, Any]] = []
    projects_in_rows = sorted({row["project_id"] for row in primary_rows})
    multi_project = len(projects_in_rows) > 1
    if primary_rows:
        for row in primary_rows:
            if row["metric"] == "regression":
                mstatus = _coerce_status(row["status"], "UNKNOWN")
                mvalue = row.get("regression_flag")
                mdisplay = "Regression detected" if mvalue is True else ("No regression" if mvalue is False else mstatus)
                if mstatus not in ("PASS", "FAIL"):
                    mdisplay = mstatus
                mid = f"coverage_regression:{row['project_id']}" if multi_project else "coverage_regression"
                measurements.append(
                    _measurement(
                        mid, f"Coverage regression ({row['project_id']})" if multi_project else "Coverage regression",
                        mvalue, None, mstatus, row["provenance"], row["drilldown"], row.get("notes") or [],
                        display=mdisplay,
                    )
                )
                continue
            mstatus = _coerce_status(row["status"], "UNKNOWN")
            metric = row["metric"]
            mid = f"coverage_{metric}:{row['project_id']}" if multi_project else f"coverage_{metric}"
            label = {"lines": "Line coverage", "branches": "Branch coverage", "functions": "Function coverage", "changed_lines": "Changed-line coverage"}.get(metric, f"{metric} coverage")
            if multi_project:
                label = f"{label} ({row['project_id']})"
            value = row["percent"] if mstatus in ("VALUE", "PARTIAL") else None
            status = mstatus if mstatus != "VALUE" else "VALUE"
            if mstatus == "VALUE" and row["percent"] is None:
                status = "UNKNOWN"
                value = None
            display = None
            if value is not None and isinstance(row.get("covered"), int) and isinstance(row.get("total"), int):
                display = f"{_fmt_number(row['covered'])}/{_fmt_number(row['total'])} {metric.replace('_', '-')} ({_fmt_number(value)}%)"
                if status not in ("VALUE",):
                    display += f" ({status})"
                elif row.get("status") not in ("VALUE",):
                    display += f" ({row.get('status')})"
            measurements.append(
                _measurement(mid, label, value, "percent", status, row["provenance"], row["drilldown"], row.get("notes") or [], display=display)
            )
    else:
        cov_srcs = ctx.coverage_srcs if ctx.coverage_srcs else [_load_input("coverage_receipt", None)]
        has_any_cov_source = any(s.provided for s in ctx.coverage_srcs)
        base_status = "NOT_RUN" if not ctx.any_provided else ("UNKNOWN" if not has_any_cov_source else "UNKNOWN")
        reason = "No coverage data supplied (governance telemetry coverage rows and coverage receipts absent); coverage is NOT_RUN/UNKNOWN."
        if has_any_cov_source and all(s.provided and s.status == "INVALID" for s in ctx.coverage_srcs):
            base_status = "INVALID"
            reason = "Coverage receipt input is INVALID; coverage is UNKNOWN (no fabricated values)."
        elif has_any_cov_source and all(s.provided and s.status == "MISSING" for s in ctx.coverage_srcs):
            base_status = "UNKNOWN"
            reason = "Coverage receipt path not found; coverage is UNKNOWN (no fabricated values)."
        for metric in ("lines", "branches", "changed_lines", "regression"):
            measurements.append(
                _missing_measurement(ctx, cov_srcs[0], f"coverage_{metric}", f"{metric.replace('_', ' ').title()} coverage" if metric != "regression" else "Coverage regression", "percent" if metric != "regression" else None, base_status, reason)
            )
    if not receipt_rows:
        # Note explicitly that changed-line coverage / regression require coverage receipts.
        if any(row["metric"] == "changed_lines" for row in governance_rows) is False and any(m["id"].startswith("coverage_changed_lines") for m in measurements) is False:
            src = ctx.coverage_srcs[0] if ctx.coverage_srcs else _load_input("coverage_receipt", None)
            measurements.append(_missing_measurement(ctx, src, "coverage_changed_lines", "Changed-line coverage", "percent", "NOT_RUN" if not ctx.any_provided or ctx.telemetry else "UNKNOWN", "Changed-line coverage requires coverage receipts; governance telemetry only provides reported coverage metrics."))
        if any(m["id"].startswith("coverage_regression") for m in measurements) is False:
            src = ctx.coverage_srcs[0] if ctx.coverage_srcs else _load_input("coverage_receipt", None)
            measurements.append(_missing_measurement(ctx, src, "coverage_regression", "Coverage regression", None, "NOT_RUN", "Regression flag requires coverage receipts."))
    if receipt_rows:
        notes.append("Coverage receipt metrics aggregate by weighted counts (sum covered / sum total); percentages are never averaged.")
    if governance_rows:
        notes.append("Governance telemetry coverage rows are preserved as reported; current vs non-current record counts are kept explicit.")
    invalid_cov = [s for s in ctx.coverage_srcs if s.provided and s.status == "INVALID"]
    missing_cov = [s for s in ctx.coverage_srcs if s.provided and s.status == "MISSING"]
    if invalid_cov:
        notes.append(f"{len(invalid_cov)} coverage receipt input(s) invalid and excluded from aggregation.")
    if missing_cov:
        notes.append(f"{len(missing_cov)} coverage receipt path(s) not found; coverage evidence incomplete.")
    if ctx.telemetry:
        notes.append("Coverage metrics not present in governance telemetry are UNKNOWN/PARTIAL, never zero.")
    # State.
    if any(m["status"] in ("VALUE", "PARTIAL", "PASS", "FAIL") for m in measurements):
        state = "PARTIAL" if any(m["status"] not in ("VALUE", "PASS", "FAIL") for m in measurements) else "OK"
        if any(row.get("freshness", {}).get("status") == "STALE" for row in primary_rows):
            state = "PARTIAL"
        valid_receipt_sources = [s for s in ctx.coverage_srcs if s.provided and s.valid]
        if valid_receipt_sources and receipt_rows_out and all(s.freshness.get("status") == "STALE" for s in valid_receipt_sources):
            state = "STALE"
        if invalid_cov or (missing_cov and (receipt_rows_out or governance_rows)):
            state = "PARTIAL"
        state = _apply_stale_state(ctx, state, [*ctx.coverage_srcs, ctx.telemetry_src])
    elif any(s.provided and s.status == "INVALID" for s in ctx.coverage_srcs) and not ctx.coverage_receipts:
        state = "INVALID"
    elif all(m["status"] == "NOT_RUN" for m in measurements) or (
        any(m["status"] == "NOT_RUN" for m in measurements)
        and not any(m["status"] in ("VALUE", "PARTIAL", "PASS", "FAIL", "INVALID") for m in measurements)
    ):
        state = "NOT_RUN"
    elif not ctx.any_provided:
        state = "DISCONNECTED"
    elif any(m["status"] == "INVALID" for m in measurements):
        state = "INVALID"
    else:
        state = "UNKNOWN"
    prov_src = ctx.coverage_srcs[0] if ctx.coverage_receipts else (ctx.telemetry_src if ctx.telemetry else (ctx.coverage_srcs[0] if ctx.coverage_srcs else _load_input("coverage_receipt", None)))
    prov = _source_provenance(prov_src)
    refs = [_source_file_ref(prov_src)] + [{"kind": "evidence", "ref": r, "evidence_ref": r, "status": "REFERENCED"} for r in prov_src.evidence_refs[:8]]
    return {
        "state": state,
        "metrics": measurements,
        "rows": (receipt_rows_out if receipt_rows_out else governance_rows)[:MAX_ROWS * 2],
        "governance_rows": governance_rows[:MAX_ROWS],
        "receipts": receipt_rows[:MAX_ROWS],
        "total_row_count": len(receipt_rows_out if receipt_rows_out else governance_rows),
        "provenance": prov,
        "drilldown": _drilldown("Coverage rows, weighted receipt aggregates, regression flags and evidence", refs),
        "notes": _dedupe_sorted(notes),
    }


def _combine_verification(statuses: Iterable[Any]) -> str:
    vals = [s for s in statuses if isinstance(s, str) and s]
    if not vals:
        return "UNKNOWN"
    order = ["MISMATCH", "INVALID", "UNVERIFIED", "NO_REPORT", "VERIFIED"]
    for candidate in order:
        if candidate in vals:
            return candidate
    return "UNKNOWN"


# ---------------------------------------------------------------------------
# overview / code / agents / models
# ---------------------------------------------------------------------------


def _project_rows(ctx: _Ctx) -> tuple[list[dict[str, Any]], str, list[str]]:
    notes: list[str] = []
    rows: list[dict[str, Any]] = []
    if ctx.telemetry:
        summary = _telemetry_summary(ctx)
        projects = summary.get("projects") if isinstance(summary.get("projects"), list) else []
        for project in sorted((p for p in projects if isinstance(p, dict)), key=lambda p: str(p.get("project_id") or "")):
            pid = str(project.get("project_id") or "UNKNOWN")
            source_rows = project.get("source_status") if isinstance(project.get("source_status"), list) else []
            evidence_refs = [ref for ref in (project.get("evidence_refs") or []) if isinstance(ref, str)]
            source_ids = _dedupe_sorted(
                [s.get("source_id") for s in source_rows if isinstance(s, dict) and isinstance(s.get("source_id"), str)]
            )
            source_shas = _dedupe_sorted(
                sha for s in source_rows if isinstance(s, dict) for sha in (s.get("source_shas") or []) if isinstance(sha, str)
            )
            observed = project.get("last_observed")
            fresh_status = "CURRENT" if any(isinstance(s, dict) and (s.get("freshness") or {}).get("status") == "CURRENT" for s in source_rows) else (
                "STALE" if any(isinstance(s, dict) and (s.get("freshness") or {}).get("status") == "STALE" for s in source_rows) else "UNKNOWN"
            )
            prov = _provenance(
                source_ids=source_ids or [ctx.telemetry_src.source_id],
                source_paths=[ctx.telemetry_src.path],
                evidence_refs=evidence_refs,
                source_shas=source_shas or ["UNKNOWN"],
                candidate_shas=[ctx.telemetry_src.candidate_shas[0]] if ctx.telemetry_src.candidate_shas else ["UNKNOWN"],
                observed_at=observed,
                freshness=_empty_freshness(status=fresh_status, as_of=ctx.as_of, observed_at=observed, max_age_seconds=ctx.max_age_seconds),
                content_digests=[ctx.telemetry_src.content_digest] if ctx.telemetry_src.content_digest else [],
            )
            refs: list[dict[str, Any]] = [_source_file_ref(ctx.telemetry_src)]
            for ref in evidence_refs[:10]:
                refs.append({"kind": "evidence", "ref": ref, "evidence_ref": ref, "status": "REFERENCED"})
            refs.append({"kind": "record", "ref": f"project:{pid}", "label": pid})
            rows.append(
                {
                    "id": pid,
                    "kind": "project",
                    "project_id": pid,
                    "name": pid,
                    "source_origin": "governance_telemetry",
                    "source_ids": source_ids,
                    "source_status": source_rows,
                    "governance_gates": project.get("governance_gates") if isinstance(project.get("governance_gates"), list) else [],
                    "coverage": project.get("coverage") if isinstance(project.get("coverage"), list) else [],
                    "contracts": project.get("contracts") if isinstance(project.get("contracts"), dict) else {},
                    "canons": project.get("canons") if isinstance(project.get("canons"), dict) else {},
                    "task_outcomes": project.get("task_outcomes") if isinstance(project.get("task_outcomes"), dict) else {},
                    "entity_counts": project.get("entity_counts") if isinstance(project.get("entity_counts"), dict) else {},
                    "evidence_refs": evidence_refs,
                    "last_observed": _normalize_ts(observed),
                    "provenance": prov,
                    "drilldown": _drilldown(f"Project {pid} governance summary", refs),
                }
            )
    if ctx.analytics:
        analytics_projects = ctx.analytics.get("entities", {}).get("projects") or []
        existing = {row["id"] for row in rows}
        for project in sorted((p for p in analytics_projects if isinstance(p, dict)), key=lambda p: str(p.get("project_id") or "")):
            pid = str(project.get("project_id") or "UNKNOWN")
            if pid in existing:
                # Enrich telemetry project row with analytics repositories, keeping origin explicit.
                for row in rows:
                    if row["id"] == pid:
                        row["repositories"] = project.get("repositories") if isinstance(project.get("repositories"), list) else []
                        row["analytics_source_id"] = ctx.analytics_src.source_id
                        break
                continue
            prov = _provenance_from_analytics_entity(ctx, project)
            refs = [
                _source_file_ref(ctx.analytics_src),
                {"kind": "record", "ref": f"project:{pid}", "label": pid},
                *[{"kind": "source_file", "ref": repo, "path": repo, "status": "PRESENT"} for repo in (project.get("repositories") or []) if isinstance(repo, str)],
            ]
            rows.append(
                {
                    "id": pid,
                    "kind": "project",
                    "project_id": pid,
                    "name": project.get("name") if isinstance(project.get("name"), str) else pid,
                    "source_origin": "analytics_snapshot",
                    "repositories": project.get("repositories") if isinstance(project.get("repositories"), list) else [],
                    "governance_gates": [],
                    "coverage": [],
                    "contracts": {},
                    "canons": {},
                    "task_outcomes": {},
                    "entity_counts": {},
                    "evidence_refs": [],
                    "last_observed": None,
                    "provenance": prov,
                    "drilldown": _drilldown(f"Project {pid} from analytics snapshot (no governance telemetry rows for this project)", refs),
                }
            )
        if not rows:
            rows = []
    if isinstance(ctx.local.get("project_extras"), dict):
        for row in rows:
            extra = ctx.local["project_extras"].get(row["id"])
            if isinstance(extra, dict):
                for key, value in extra.items():
                    if key not in ("id", "provenance", "drilldown"):
                        row[key] = value
    rows.sort(key=lambda row: row["id"])
    if ctx.analytics and ctx.telemetry:
        notes.append("Project rows combine governance telemetry and analytics snapshot; source_origin identifies the source.")
    elif ctx.telemetry:
        notes.append("Project rows come from governance telemetry only; analytics activity is UNKNOWN.")
    elif ctx.analytics:
        notes.append("Project rows come from analytics snapshot only; governance telemetry is UNKNOWN.")
    status = "VALUE" if rows else ("DISCONNECTED" if not ctx.any_provided else "UNKNOWN")
    return rows[:MAX_ROWS], status, notes


def _build_blockers(ctx: _Ctx, gate_rows: list[dict[str, Any]]) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    notes: list[str] = []
    seen: set[str] = set()

    def add(item: dict[str, Any]) -> None:
        if item["id"] in seen:
            return
        seen.add(item["id"])
        items.append(item)

    if ctx.telemetry:
        for row in gate_rows:
            if row["status"] in ("FAIL", "BLOCKED"):
                add(
                    {
                        "id": f"gate:{row['id']}",
                        "kind": "governance_gate",
                        "title": f"Governance gate {row['project_id']}/{row['gate']}: {row['status']}",
                        "status": row["status"],
                        "severity": "ERROR",
                        "project_id": row["project_id"],
                        "gate": row["gate"],
                        "evidence_refs": row["evidence_refs"],
                        "observed_at": row["observed_at"],
                        "freshness": row["freshness"],
                        "provenance": row["provenance"],
                        "drilldown": row["drilldown"],
                    }
                )
        for record in _telemetry_entity(ctx, "governance_results"):
            overall = record.get("overall_verdict")
            qv = record.get("quality_verdict")
            verdict = record.get("verdict")
            reason = None
            status = None
            if overall in ("REJECT", "REWORK", "BLOCKED"):
                status = str(overall)
                reason = f"overall_verdict={overall}"
            elif qv in ("FAIL", "BLOCKED"):
                status = str(qv)
                reason = f"quality_verdict={qv}"
            elif verdict in ("FAIL", "REJECT", "BLOCKED"):
                status = str(verdict)
                reason = f"verdict={verdict}"
            if status is None:
                continue
            rid = str(record.get("record_id") or record.get("result_id") or "UNKNOWN")
            add(
                {
                    "id": f"result:{rid}",
                    "kind": "governance_result",
                    "title": f"{record.get('result_kind') or 'governance result'} {record.get('task_id') or ''} {reason}".strip(),
                    "status": status,
                    "severity": "ERROR" if status in ("REJECT", "FAIL", "BLOCKED") else "WARNING",
                    "project_id": record.get("project_id"),
                    "task_id": record.get("task_id"),
                    "gate": record.get("gate"),
                    "evidence_refs": record.get("evidence_refs") or [],
                    "observed_at": _normalize_ts(record.get("observed_at")),
                    "freshness": _normalize_freshness(record.get("freshness")),
                    "provenance": _record_provenance(ctx, record),
                    "drilldown": _record_drilldown(record, f"Governance result {rid} {reason}"),
                }
            )
        # Data integrity issues.
        data_integrity = ctx.telemetry.get("data_integrity") if isinstance(ctx.telemetry.get("data_integrity"), dict) else {}
        issues = data_integrity.get("issues") if isinstance(data_integrity.get("issues"), list) else []
        sorted_issues = sorted(
            (issue for issue in issues if isinstance(issue, dict)),
            key=lambda i: (str(i.get("severity") or ""), str(i.get("code") or ""), str(i.get("record_id") or ""), str(i.get("source_id") or ""), str(i.get("message") or "")),
        )
        # Collapse repeated data integrity issues by (severity, code) so a stale batch
        # of records yields one explicit blocker row with a count, not an unbounded list.
        issue_groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for issue in sorted_issues:
            severity = str(issue.get("severity") or "WARNING")
            if severity not in ("ERROR", "WARNING"):
                continue
            code = str(issue.get("code") or "DATA_INTEGRITY")
            issue_groups.setdefault((severity, code), []).append(issue)
        for (severity, code), bucket in sorted(issue_groups.items()):
            first = bucket[0]
            record_id = str(first.get("record_id") or "norecord")
            src_id = str(first.get("source_id") or "unknown")
            evidence_refs = _dedupe_sorted(
                issue.get("evidence_ref") for issue in bucket if isinstance(issue.get("evidence_ref"), str)
            )[:10]
            prov = _provenance(
                source_ids=[src_id, ctx.telemetry_src.source_id],
                source_paths=[first.get("source_path") if isinstance(first.get("source_path"), str) else ctx.telemetry_src.path, ctx.telemetry_src.path],
                evidence_refs=evidence_refs,
                source_shas=ctx.telemetry_src.source_shas,
                candidate_shas=ctx.telemetry_src.candidate_shas,
                observed_at=ctx.telemetry_src.observed_at,
                freshness=ctx.telemetry_src.freshness,
                content_digests=[ctx.telemetry_src.content_digest] if ctx.telemetry_src.content_digest else [],
            )
            refs = [
                {"kind": "source_file", "ref": str(first.get("source_path") or ctx.telemetry_src.path), "status": "PRESENT"},
                {"kind": "record", "ref": f"{code}:{record_id}", "label": src_id, "status": severity},
            ]
            for issue in bucket[:10]:
                if isinstance(issue.get("record_id"), str):
                    refs.append(
                        {
                            "kind": "record",
                            "ref": f"{code}:{issue['record_id']}",
                            "label": str(issue.get("source_id") or "source"),
                            "status": severity,
                        }
                    )
            for ev in evidence_refs[:5]:
                refs.append({"kind": "evidence", "ref": ev, "evidence_ref": ev, "status": "REFERENCED"})
            add(
                {
                    "id": f"integrity:{code}:{severity}",
                    "kind": "data_integrity_issue",
                    "title": f"{code} ({len(bucket)} record issue(s)): {first.get('message') or 'data integrity issue'}",
                    "status": severity,
                    "severity": severity,
                    "issue_count": len(bucket),
                    "project_id": None,
                    "evidence_refs": evidence_refs,
                    "observed_at": ctx.telemetry_src.observed_at,
                    "freshness": ctx.telemetry_src.freshness,
                    "provenance": prov,
                    "drilldown": _drilldown(f"Data integrity {code} ({severity}): {len(bucket)} issue(s); first: {first.get('message')}", refs),
                }
            )
        # Architecture ERROR findings.
        for record in _telemetry_entity(ctx, "architecture_checks"):
            findings = record.get("findings") if isinstance(record.get("findings"), list) else []
            for finding in findings:
                if not isinstance(finding, dict) or str(finding.get("severity") or "").upper() != "ERROR":
                    continue
                rule = str(finding.get("rule") or record.get("rule") or "UNKNOWN")
                path = str(finding.get("path") or "UNKNOWN")
                line = finding.get("line")
                add(
                    {
                        "id": f"architecture:{record.get('check_id') or record.get('record_id')}:{rule}:{path}:{line}",
                        "kind": "architecture_finding",
                        "title": f"Architecture rule {rule} violated: {finding.get('message') or ''}".strip(),
                        "status": "FAIL",
                        "severity": "ERROR",
                        "project_id": record.get("project_id"),
                        "rule": rule,
                        "path": path,
                        "line": line if isinstance(line, int) else None,
                        "evidence_refs": record.get("evidence_refs") or [],
                        "observed_at": _normalize_ts(record.get("observed_at")),
                        "freshness": _normalize_freshness(record.get("freshness")),
                        "provenance": _record_provenance(ctx, record),
                        "drilldown": _record_drilldown(record, f"Architecture ERROR finding {rule} at {path}:{line}"),
                    }
                )
    for item in _local_blocker_items(ctx):
        add(item)
    if ctx.analytics:
        for entry in sorted(
            (row for row in (ctx.analytics.get("source_status") or []) if isinstance(row, dict)),
            key=lambda row: str(row.get("source_id") or ""),
        ):
            status = str(entry.get("status") or "UNKNOWN").upper()
            if status in ("OK",):
                continue
            sid = str(entry.get("source_id") or "UNKNOWN")
            prov = _source_provenance(ctx.analytics_src)
            refs = [
                _source_file_ref(ctx.analytics_src),
                {"kind": "record", "ref": f"source_status:{sid}", "label": entry.get("kind") if isinstance(entry.get("kind"), str) else None, "status": status},
            ]
            if isinstance(entry.get("path_or_endpoint"), str) and entry["path_or_endpoint"]:
                raw_path = entry["path_or_endpoint"]
                if raw_path.startswith(("http://", "https://")):
                    refs.append({"kind": "record", "ref": raw_path, "label": "source endpoint", "status": status})
                elif raw_path.startswith("/") or ((("/" in raw_path) or raw_path.endswith((".json", ".md", ".db", ".sqlite"))) and " " not in raw_path):
                    refs.append({"kind": "source_file", "ref": raw_path, "path": raw_path, "status": status})
                else:
                    refs.append({"kind": "record", "ref": raw_path, "label": "source label", "status": status})
            add(
                {
                    "id": f"source_status:{sid}",
                    "kind": "source_status",
                    "title": f"Analytics source {sid}: {status}",
                    "status": status if status in MEASUREMENT_STATUSES else "UNKNOWN",
                    "severity": "ERROR" if status in ("BLOCKED", "ERROR") else "WARNING",
                    "project_id": None,
                    "evidence_refs": [],
                    "observed_at": ctx.analytics_src.observed_at,
                    "freshness": ctx.analytics_src.freshness,
                    "provenance": prov,
                    "drilldown": _drilldown(f"Analytics source {sid}: {status} — {entry.get('detail') or 'no detail'}", refs),
                    "detail": _text_or_none(entry.get("detail"), 300),
                }
            )
    items.sort(key=lambda item: (str(item.get("severity") or "WARNING"), str(item.get("kind") or ""), str(item.get("id") or "")))
    items = items[:MAX_ROWS * 2]
    if not ctx.any_provided:
        state, status = "DISCONNECTED", "DISCONNECTED"
        notes.append("No inputs provided; blockers state is DISCONNECTED (never zero blockers).")
    elif not ctx.any_valid:
        state, status = ("INVALID" if ctx.invalid_provided else "UNKNOWN"), "UNKNOWN"
        notes.append("No valid inputs; blockers state is UNKNOWN (never zero blockers).")
    else:
        status = "VALUE"
        state = "PARTIAL" if (ctx.invalid_provided or any(not s.provided for s in (ctx.telemetry_src, ctx.analytics_src)) or items) else "OK"
        if _apply_stale_state(ctx, state, [s for s in ctx.all_sources if s.valid]) == "STALE" and state == "OK":
            state = "STALE"
        notes.append("Blockers derived from supplied snapshots only; absence of items does not imply live clearance.")
    prov_src = ctx.telemetry_src if ctx.telemetry else ctx.analytics_src
    prov = _source_provenance(prov_src)
    refs = [_source_file_ref(prov_src)]
    for item in items[:10]:
        refs.extend(item["drilldown"]["references"][:3])
    return {
        "state": state,
        "status": status,
        "total_count": len(items),
        "items": items,
        "provenance": prov,
        "drilldown": _drilldown(f"Blockers observed: {len(items)}", refs),
        "notes": _dedupe_sorted(notes),
    }


def _build_overview(ctx: _Ctx, quality: dict[str, Any], coverage: dict[str, Any], gate_rows: list[dict[str, Any]], gate_measurements: list[dict[str, Any]], gate_prov: dict[str, Any], gate_dd: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    # Local repository/evidence measurements (only when a local collector supplied them).
    local_overview_metrics = _local_overview_measurements(ctx)
    # Projects
    project_rows, project_status, project_notes = _project_rows(ctx)
    proj_prov = _source_provenance(ctx.telemetry_src if ctx.telemetry else ctx.analytics_src)
    proj_refs = [_source_file_ref(ctx.telemetry_src if ctx.telemetry else ctx.analytics_src)]
    for row in project_rows[:5]:
        proj_refs.append({"kind": "record", "ref": f"project:{row['id']}", "label": row.get("name")})
    projects_block = {
        "state": _source_state_for_block(ctx, ctx.telemetry_src if ctx.telemetry else ctx.analytics_src, bool(project_rows)),
        "status": project_status,
        "total_count": len(project_rows),
        "truncated": len(project_rows) >= MAX_ROWS,
        "items": project_rows,
        "provenance": proj_prov,
        "drilldown": _drilldown(f"Projects observed: {len(project_rows)}", proj_refs),
        "notes": _dedupe_sorted(project_notes),
    }
    if ctx.telemetry and ctx.stale_all([ctx.telemetry_src]):
        projects_block["state"] = "STALE"
    # Overview KPI measurements.
    kpis: list[dict[str, Any]] = []
    project_count_status = "VALUE" if project_status == "VALUE" else ("DISCONNECTED" if not ctx.any_provided else "UNKNOWN")
    kpis.append(
        _measurement(
            "projects", "Projects", len(project_rows) if project_status == "VALUE" else None, "projects",
            project_count_status, proj_prov,
            _drilldown(f"Projects observed: {len(project_rows) if project_status == 'VALUE' else project_status}", proj_refs),
            project_notes,
        )
    )
    for mid, label, unit, group, fallback_group in (
        ("accepted_tasks", "Verified accepted tasks", "tasks", "overview", "agents"),
        ("first_pass_acceptance", "First-pass acceptance", None, "overview", None),
        ("completed_agent_runs", "Completed agent runs", "runs", "overview", "agents"),
        ("active_agent_runs", "Active agent runs", "runs", "overview", "agents"),
        ("commits", "Commits observed", "commits", "overview", "code"),
        ("merge_requests", "Merge requests", "mrs", "overview", "code"),
        ("deployments", "Deployments", "deployments", "overview", None),
        ("tokens_input", "Input tokens", "tokens", "overview", None),
        ("tokens_output", "Output tokens", "tokens", "overview", None),
        ("tokens_cache_read", "Cache read tokens", "tokens", "overview", None),
        ("tokens_cache_write", "Cache write tokens", "tokens", "overview", None),
        ("provider_cost_usd", "Provider cost (actual)", "usd", "overview", None),
    ):
        m = _analytics_metric_measurement(ctx, group, mid, label=label, default_unit=unit, fallback_group=fallback_group)
        if mid == "accepted_tasks" and (not ctx.analytics or m["status"] == "UNKNOWN") and ctx.telemetry:
            # Fall back to governance telemetry task_outcomes (explicit UNKNOWN if unavailable).
            summary = _telemetry_summary(ctx)
            projects = summary.get("projects") if isinstance(summary.get("projects"), list) else []
            outcomes = [p.get("task_outcomes") for p in projects if isinstance(p, dict) and isinstance(p.get("task_outcomes"), dict)]
            numeric = [o.get("accepted_tasks") for o in outcomes if isinstance(o.get("accepted_tasks"), int) and not isinstance(o.get("accepted_tasks"), bool)]
            statuses = [str(o.get("status") or "UNKNOWN") for o in outcomes]
            if numeric:
                any_missing = any(not isinstance(o.get("accepted_tasks"), int) or isinstance(o.get("accepted_tasks"), bool) for o in outcomes)
                if any_missing or any(s in ("PARTIAL", "UNKNOWN") for s in statuses):
                    st = "PARTIAL" if any_missing or "PARTIAL" in statuses else "UNKNOWN"
                else:
                    st = "VALUE"
                ev = _dedupe_sorted(ref for o in outcomes for ref in (o.get("evidence_refs") or []) if isinstance(ref, str))
                tprov = _source_provenance(ctx.telemetry_src, evidence_refs=ev)
                trefs = [_source_file_ref(ctx.telemetry_src)] + [{"kind": "evidence", "ref": e, "evidence_ref": e, "status": "REFERENCED"} for e in ev[:8]]
                m = _measurement(
                    mid, label, sum(numeric), unit, st, tprov,
                    _drilldown(f"Verified accepted tasks from governance telemetry task outcomes: {sum(numeric)} ({st})", trefs),
                    [f"task_outcomes statuses={sorted(set(statuses))}"],
                )
        kpis.append(m)
    kpis.extend(local_overview_metrics)
    # Engineering health measurements.
    health: list[dict[str, Any]] = []
    data_integrity = ctx.telemetry.get("data_integrity") if ctx.telemetry and isinstance(ctx.telemetry.get("data_integrity"), dict) else None
    if data_integrity:
        di_status = str(data_integrity.get("status") or "UNKNOWN")
        issues = data_integrity.get("issues") if isinstance(data_integrity.get("issues"), list) else []
        checks = data_integrity.get("checks") if isinstance(data_integrity.get("checks"), dict) else {}
        tprov = _source_provenance(ctx.telemetry_src)
        trefs = [_source_file_ref(ctx.telemetry_src), {"kind": "record", "ref": "data_integrity", "status": di_status}]
        for issue in sorted((i for i in issues if isinstance(i, dict)), key=lambda i: (str(i.get("code") or ""), str(i.get("record_id") or ""), str(i.get("source_id") or "")))[:12]:
            if isinstance(issue.get("evidence_ref"), str):
                trefs.append({"kind": "evidence", "ref": issue["evidence_ref"], "evidence_ref": issue["evidence_ref"], "status": "REFERENCED"})
        health.append(
            _measurement(
                "data_integrity", "Data integrity", di_status, None,
                "VALUE" if di_status == "OK" else ("PARTIAL" if di_status == "ISSUES" else "UNKNOWN"),
                tprov, _drilldown(f"Data integrity status: {di_status}; issues={len(issues)}", trefs),
                [
                    f"issues={len(issues)}; stale_records={checks.get('stale_records')}; wrong_candidate_records={checks.get('wrong_candidate_records')}; unresolved_lineage_records={checks.get('unresolved_lineage_records')}",
                    "Integrity issues are warnings/errors about provenance/freshness/candidate match, never zero-filled.",
                ],
                display=f"{di_status} ({len(issues)} issues)" if di_status != "UNKNOWN" else "UNKNOWN",
            )
        )
    else:
        health.append(_missing_measurement(ctx, ctx.telemetry_src, "data_integrity", "Data integrity", None, "UNKNOWN" if ctx.any_provided else "DISCONNECTED", "Governance telemetry data_integrity not supplied."))
    health.extend(gate_measurements)
    # Architecture / SQL summary measurements (lightweight).
    if ctx.telemetry:
        sql_block = _build_sql(ctx)
        arch_block = _build_architecture(ctx)
        for m in sql_block["measurements"][:2]:
            health.append({**m, "id": f"health_{m['id']}"})
        for m in arch_block["measurements"][:3]:
            health.append({**m, "id": f"health_{m['id']}"})
    health_state = _state_from_measurements(health, default="UNKNOWN")
    if not ctx.any_provided and all(m["status"] == "DISCONNECTED" for m in health):
        health_state = "DISCONNECTED"
    # Agent execution and acceptance blocks.
    agent_execution_measurements = [
        _analytics_metric_measurement(ctx, "agents", "active_agent_runs", label="Active agent runs", default_unit="runs", fallback_group="overview"),
        _analytics_metric_measurement(ctx, "agents", "completed_agent_runs", label="Completed agent runs", default_unit="runs", fallback_group="overview"),
        _analytics_metric_measurement(ctx, "agents", "sessions_total", label="Sessions", default_unit="sessions"),
        _analytics_metric_measurement(ctx, "agents", "unique_agents", label="Unique agents", default_unit="agents"),
        _analytics_metric_measurement(ctx, "agents", "running_subagent_jobs", label="Running subagent jobs", default_unit="jobs"),
        _analytics_metric_measurement(ctx, "agents", "recovery", label="Recovery events", default_unit="runs"),
        _analytics_metric_measurement(ctx, "agents", "rework_iterations", label="Rework iterations", default_unit="iterations"),
        _analytics_metric_measurement(ctx, "agents", "context_retention", label="Context retention"),
    ]
    agent_exec_state = _state_from_measurements(agent_execution_measurements, default="UNKNOWN")
    if ctx.analytics and ctx.stale_all([ctx.analytics_src]) and agent_exec_state in ("OK", "PARTIAL"):
        agent_exec_state = "STALE"
    if not ctx.any_provided:
        agent_exec_state = "DISCONNECTED"
    kpi_accepted = next((k for k in kpis if k.get("id") == "accepted_tasks"), None)
    acceptance_measurements = [
        dict(kpi_accepted) if kpi_accepted is not None else _analytics_metric_measurement(
            ctx, "overview", "accepted_tasks", label="Verified accepted tasks", default_unit="tasks", fallback_group="agents"
        ),
        _analytics_metric_measurement(ctx, "overview", "first_pass_acceptance", label="First-pass acceptance"),
    ]
    acceptance_records: list[dict[str, Any]] = []
    if ctx.analytics:
        for record in sorted(
            (r for r in (ctx.analytics.get("entities", {}).get("acceptance_evidence") or []) if isinstance(r, dict)),
            key=lambda r: (str(r.get("recorded_at") or ""), str(r.get("evidence_id") or "")),
        ):
            ev_refs = [ref for ref in (record.get("evidence_refs") or []) if isinstance(ref, str)]
            prov = _provenance_from_analytics_entity(ctx, record, ev_refs)
            refs = [
                _source_file_ref(ctx.analytics_src),
                {"kind": "task", "ref": str(record.get("task_id") or "UNKNOWN"), "label": record.get("project_id"), "status": record.get("status")},
                {"kind": "record", "ref": str(record.get("evidence_id") or "UNKNOWN"), "label": record.get("kind"), "status": record.get("status")},
            ]
            if isinstance(record.get("candidate_sha"), str):
                refs.append({"kind": "sha", "ref": record["candidate_sha"], "sha": record["candidate_sha"], "label": "candidate SHA", "source_sha": record["candidate_sha"]})
            if isinstance(record.get("source_sha"), str):
                refs.append({"kind": "sha", "ref": record["source_sha"], "sha": record["source_sha"], "label": "source SHA", "source_sha": record["source_sha"]})
            for ev in ev_refs[:10]:
                refs.append({"kind": "evidence", "ref": ev, "evidence_ref": ev, "status": "REFERENCED"})
            acceptance_records.append(
                {
                    "id": str(record.get("evidence_id") or record.get("task_id") or "acceptance"),
                    "kind": "acceptance_evidence",
                    "task_id": record.get("task_id"),
                    "project_id": record.get("project_id"),
                    "evidence_kind": record.get("kind"),
                    "status": record.get("status"),
                    "accepted": record.get("accepted") if isinstance(record.get("accepted"), bool) else None,
                    "recorded_at": _normalize_ts(record.get("recorded_at")),
                    "source_sha": _sha_or_unknown(record.get("source_sha")) if record.get("source_sha") is not None else None,
                    "candidate_sha": _sha_or_unknown(record.get("candidate_sha")) if record.get("candidate_sha") is not None else None,
                    "reviewer": record.get("reviewer") if isinstance(record.get("reviewer"), str) else None,
                    "oracle": record.get("oracle") if isinstance(record.get("oracle"), dict) else None,
                    "quality_receipt": _strip_scoring(record.get("quality_receipt")) if isinstance(record.get("quality_receipt"), dict) else None,
                    "evidence_refs": ev_refs,
                    "provenance": prov,
                    "drilldown": _drilldown(f"Acceptance evidence {record.get('evidence_id')} task={record.get('task_id')} status={record.get('status')}", refs),
                }
            )
    if ctx.quality_receipts:
        primary = sorted(ctx.quality_receipts, key=lambda s: (str((s.data or {}).get("generated_at_utc") or ""), s.source_id))[-1]
        pdata = primary.data or {}
        prov = _source_provenance(primary)
        refs = [_source_file_ref(primary), {"kind": "task", "ref": str(pdata.get("task_id") or "UNKNOWN"), "status": str(pdata.get("verdict") or "")}]
        acceptance_measurements.extend(
            [
                _measurement("accepted", "Accepted", pdata.get("verdict") == "ACCEPT" if isinstance(pdata.get("verdict"), str) else None, None, "VALUE" if isinstance(pdata.get("verdict"), str) else "UNKNOWN", prov, _drilldown(f"Quality verdict: {pdata.get('verdict')}", refs), ["ACCEPT is the verdict of the supplied quality receipt, not a platform qualification."]),
                _measurement("first_pass", "First-pass acceptance (receipt)", pdata.get("first_pass") if isinstance(pdata.get("first_pass"), bool) else None, None, "VALUE" if isinstance(pdata.get("first_pass"), bool) else "UNKNOWN", prov, _drilldown(f"first_pass={pdata.get('first_pass')}", refs), []),
                _measurement("rework_iterations", "Rework iterations (receipt)", pdata.get("rework_iterations") if isinstance(pdata.get("rework_iterations"), int) and not isinstance(pdata.get("rework_iterations"), bool) else None, "iterations", "VALUE" if isinstance(pdata.get("rework_iterations"), int) and not isinstance(pdata.get("rework_iterations"), bool) else "UNKNOWN", prov, _drilldown(f"rework_iterations={pdata.get('rework_iterations')}", refs), []),
            ]
        )
    elif ctx.telemetry:
        # Quality result outcomes fallback.
        tq = [r for r in _telemetry_entity(ctx, "governance_results") if r.get("result_kind") == "QUALITY_RECEIPT"]
        if tq:
            primary = sorted(tq, key=lambda r: (str(r.get("observed_at") or ""), str(r.get("record_id") or "")))[-1]
            signals = primary.get("signals") if isinstance(primary.get("signals"), dict) else {}
            prov = _record_provenance(ctx, primary)
            refs = _record_references(primary)
            for mid, label, value, unit in (
                ("accepted_outcomes", "Accepted outcome (telemetry)", primary.get("overall_verdict") or signals.get("overall_verdict"), None),
                ("quality_verdict", "Quality verdict (telemetry)", primary.get("quality_verdict") or signals.get("quality_verdict"), None),
                ("first_pass", "First-pass acceptance (telemetry)", signals.get("first_pass") if isinstance(signals.get("first_pass"), bool) else None, None),
                ("rework_iterations", "Rework iterations (telemetry)", signals.get("rework_iterations") if isinstance(signals.get("rework_iterations"), int) and not isinstance(signals.get("rework_iterations"), bool) else None, "iterations"),
            ):
                acceptance_measurements.append(
                    _measurement(mid, label, value, unit, "VALUE" if value is not None else "UNKNOWN", prov, _drilldown(f"{label}: {value}", refs), [])
                )
    local_qualification_records = _local_qualification_acceptance_records(ctx)
    acceptance_records.extend(local_qualification_records)
    local_qualification_measurements = _local_qualification_acceptance_measurements(ctx)
    acceptance_measurements.extend(local_qualification_measurements)
    acceptance_state = _state_from_measurements(acceptance_measurements, default="UNKNOWN")
    if not ctx.any_provided:
        acceptance_state = "DISCONNECTED"
    acceptance_block = {
        "state": acceptance_state,
        "measurements": acceptance_measurements,
        "records": acceptance_records[:MAX_ROWS],
        "notes": _dedupe_sorted(
            [
                "Acceptance requires explicit verified quality/acceptance evidence; board Done, CI pass, merge and agent completion are not acceptance.",
                "First-pass acceptance and rework are reported from supplied evidence without score/rank.",
            ]
        ),
    }
    # Governance blocks.
    canons_block = _build_canons(ctx)
    contracts_block = _build_contracts(ctx)
    sql_block = _build_sql(ctx)
    arch_block = _build_architecture(ctx)
    continuity_block = _build_continuity(ctx)
    independent_block = _build_independent_acceptance(ctx, gate_rows)
    governance_gates_block = {
        "state": _source_state_for_block(ctx, ctx.telemetry_src if ctx.telemetry else ctx.src_for("quality_receipt"), bool(gate_rows), default_missing="UNKNOWN"),
        "measurements": gate_measurements,
        "items": gate_rows[:MAX_ROWS],
        "provenance": gate_prov,
        "drilldown": gate_dd,
        "notes": _dedupe_sorted(
            [
                "Each governance gate preserves status, current_candidate_pass, counts and freshness.",
                "FAIL/BLOCKED/NOT_RUN/UNKNOWN/STALE are never shown as PASS.",
            ]
        ),
    }
    if gate_rows and all(row["status"] == "PASS" and row["current_candidate_pass"] for row in gate_rows):
        governance_gates_block["state"] = "OK"
    elif gate_rows and any(row["status"] in ("FAIL", "BLOCKED", "UNKNOWN", "NOT_RUN", "PARTIAL", "STALE") for row in gate_rows):
        governance_gates_block["state"] = "PARTIAL"
    elif gate_rows:
        governance_gates_block["state"] = "OK"
    if not ctx.any_provided:
        governance_gates_block["state"] = "DISCONNECTED"
    governance_block = {
        "state": _state_from_measurements([], default="UNKNOWN"),
        "canons": canons_block,
        "contracts": contracts_block,
        "sql": sql_block,
        "architecture": arch_block,
        "continuity": continuity_block,
        "independent_acceptance": independent_block,
        "gates": governance_gates_block,
        "notes": [
            "Governance summary covers canonical docs, contracts/API lineage, SQL schema/migrations/drift, architecture rules, continuity and independent acceptance."
        ],
    }
    gov_states = [
        canons_block["state"],
        contracts_block["state"],
        sql_block["state"],
        arch_block["state"],
        continuity_block["state"],
        independent_block["state"],
        governance_gates_block["state"],
    ]
    if not ctx.any_provided:
        governance_block["state"] = "DISCONNECTED"
    elif all(s == "OK" for s in gov_states):
        governance_block["state"] = "OK"
    elif any(s == "OK" for s in gov_states) or any(s == "PARTIAL" for s in gov_states) or any(s == "STALE" for s in gov_states):
        governance_block["state"] = "PARTIAL"
    elif all(s in ("UNKNOWN", "DISCONNECTED") for s in gov_states):
        governance_block["state"] = "UNKNOWN"
    elif all(s == "NOT_RUN" for s in gov_states):
        governance_block["state"] = "NOT_RUN"
    else:
        governance_block["state"] = "UNKNOWN"
    # Blockers.
    blockers_block = _build_blockers(ctx, gate_rows)
    # Quality and coverage summary reused.
    coverage_summary_block = coverage
    # Overview state.
    relevant_sources = [ctx.telemetry_src, ctx.analytics_src, *ctx.coverage_srcs, *ctx.quality_srcs]
    valid_sources = [s for s in relevant_sources if s.valid]
    if not ctx.any_provided:
        overview_state = "DISCONNECTED"
    elif not valid_sources:
        overview_state = "INVALID" if ctx.invalid_provided else "UNKNOWN"
    else:
        all_measurements = [*kpis, *health, *agent_execution_measurements, *acceptance_measurements]
        statuses = [m["status"] for m in all_measurements]
        partial_statuses = {"UNKNOWN", "NOT_RUN", "PARTIAL", "DISCONNECTED", "INVALID", "STALE", "BLOCKED", "NOT_APPLICABLE"}
        if any(s in partial_statuses for s in statuses) or ctx.invalid_provided or any(not s.provided for s in (ctx.telemetry_src, ctx.analytics_src)):
            overview_state = "PARTIAL"
        else:
            overview_state = "OK"
        overview_state = _apply_stale_state(ctx, overview_state, valid_sources)
    overview = {
        "state": overview_state,
        "metrics": kpis,
        "projects": projects_block,
        "quality": quality,
        "engineering_health": {
            "state": health_state,
            "measurements": health,
            "notes": ["Engineering health summarizes data integrity, governance gates, schema drift and architecture checks; no readiness percentage is fabricated."],
        },
        "governance": governance_block,
        "agent_execution": {
            "state": agent_exec_state,
            "measurements": agent_execution_measurements,
            "notes": ["Unique agents, runs, sessions and accepted tasks are distinct concepts; activity is not quality."],
        },
        "acceptance": acceptance_block,
        "blockers": blockers_block,
        "coverage_summary": coverage_summary_block,
        "notes": _dedupe_sorted(
            [
                "Overview is read-only over supplied snapshots; live connections are DISCONNECTED.",
                "Quality is cross-cutting; UNKNOWN is never zero and NOT_RUN is never PASS.",
            ]
        ),
    }
    prov = _source_provenance(ctx.telemetry_src if ctx.telemetry else ctx.analytics_src)
    refs = [_source_file_ref(ctx.telemetry_src if ctx.telemetry else ctx.analytics_src)]
    kpi_refs = []
    for m in kpis:
        kpi_refs.extend(m["drilldown"]["references"][:2])
    return overview, kpis, prov, _drilldown("Overview of projects, engineering health, agent execution, acceptance, blockers, coverage and governance", refs + kpi_refs[:12])


def _analytics_entity_rows_code(ctx: _Ctx) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    repos: list[dict[str, Any]] = []
    commits: list[dict[str, Any]] = []
    mrs: list[dict[str, Any]] = []
    pipelines: list[dict[str, Any]] = []
    evidence_rows: list[dict[str, Any]] = []
    if not ctx.analytics:
        return repos, commits, mrs, pipelines, evidence_rows, []
    entities = ctx.analytics.get("entities") if isinstance(ctx.analytics.get("entities"), dict) else {}
    for record in sorted((r for r in (entities.get("projects") or []) if isinstance(r, dict)), key=lambda r: str(r.get("project_id") or "")):
        pid = str(record.get("project_id") or "UNKNOWN")
        repos.append(
            {
                "id": pid,
                "kind": "project_repositories",
                "project_id": pid,
                "name": record.get("name"),
                "repositories": [r for r in (record.get("repositories") or []) if isinstance(r, str)],
                "provenance": _provenance_from_analytics_entity(ctx, record),
                "drilldown": _analytics_refs(
                    ctx,
                    [],
                    [
                        {"kind": "record", "ref": f"project:{pid}", "label": str(record.get("name") or pid)},
                        *[{"kind": "source_file", "ref": repo, "path": repo, "status": "PRESENT"} for repo in (record.get("repositories") or []) if isinstance(repo, str)][:8],
                    ],
                    f"Project {pid} repositories",
                ),
            }
        )
    for record in sorted((r for r in (entities.get("commits") or []) if isinstance(r, dict)), key=lambda r: (str(r.get("committed_at") or ""), str(r.get("commit_id") or ""))):
        sha = _sha_or_unknown(record.get("sha"))
        ev = [ref for ref in (record.get("evidence_refs") or []) if isinstance(ref, str)]
        prov = _provenance_from_analytics_entity(ctx, record, ev)
        refs = [
            _source_file_ref(ctx.analytics_src),
            {"kind": "commit", "ref": str(record.get("commit_id") or sha), "sha": sha, "label": record.get("subject"), "status": "OBSERVED"},
            {"kind": "sha", "ref": sha, "sha": sha, "label": "commit SHA", "source_sha": sha},
        ]
        for ev_ref in ev[:8]:
            refs.append({"kind": "evidence", "ref": ev_ref, "evidence_ref": ev_ref, "status": "REFERENCED"})
        commits.append(
            {
                "id": str(record.get("commit_id") or sha),
                "kind": "commit",
                "sha": sha,
                "short_sha": sha[:12] if sha != "UNKNOWN" else "UNKNOWN",
                "repository": record.get("repository"),
                "branch": record.get("branch"),
                "subject": record.get("subject"),
                "committed_at": _normalize_ts(record.get("committed_at")),
                "project_ids": record.get("project_ids") if isinstance(record.get("project_ids"), list) else [],
                "task_ids": record.get("task_ids") if isinstance(record.get("task_ids"), list) else [],
                "parents": [p for p in (record.get("parents") or []) if isinstance(p, str)],
                "files": record.get("files") if isinstance(record.get("files"), dict) else {},
                "loc": record.get("loc") if isinstance(record.get("loc"), dict) else {},
                "category_breakdown": record.get("category_breakdown") if isinstance(record.get("category_breakdown"), dict) else {},
                "dirty_worktrees": record.get("dirty_worktrees") if isinstance(record.get("dirty_worktrees"), int) else None,
                "evidence_refs": ev,
                "provenance": prov,
                "drilldown": _drilldown(f"Commit {sha[:12]} {record.get('subject') or ''}".strip(), refs),
            }
        )
    for record in sorted((r for r in (entities.get("merge_requests") or []) if isinstance(r, dict)), key=lambda r: (str(r.get("project_id") or ""), str(r.get("iid") or ""))):
        head = _sha_or_unknown(record.get("head_sha"))
        prov = _provenance_from_analytics_entity(ctx, record)
        refs = [
            _source_file_ref(ctx.analytics_src),
            {"kind": "merge_request", "ref": f"{record.get('repository')}!{record.get('iid')}", "label": f"MR !{record.get('iid')}", "status": record.get("state")},
            {"kind": "sha", "ref": head, "sha": head, "label": "head SHA", "source_sha": head},
        ]
        mrs.append(
            {
                "id": f"{record.get('project_id') or 'UNKNOWN'}:mr:{record.get('iid')}",
                "kind": "merge_request",
                "project_id": record.get("project_id"),
                "repository": record.get("repository"),
                "iid": record.get("iid"),
                "state": record.get("state"),
                "draft": record.get("draft") if isinstance(record.get("draft"), bool) else None,
                "source_branch": record.get("source_branch"),
                "target_branch": record.get("target_branch"),
                "head_sha": head,
                "pipeline_id": record.get("pipeline_id"),
                "task_ids": record.get("task_ids") if isinstance(record.get("task_ids"), list) else [],
                "created_at": _normalize_ts(record.get("created_at")),
                "updated_at": _normalize_ts(record.get("updated_at")),
                "merged_at": _normalize_ts(record.get("merged_at")),
                "provenance": prov,
                "drilldown": _drilldown(f"Merge request !{record.get('iid')} {record.get('state')} head={head[:12]}", refs),
            }
        )
    for record in sorted((r for r in (entities.get("pipelines") or []) if isinstance(r, dict)), key=lambda r: (str(r.get("project_id") or ""), str(r.get("pipeline_id") or ""))):
        sha = _sha_or_unknown(record.get("sha"))
        prov = _provenance_from_analytics_entity(ctx, record)
        refs = [
            _source_file_ref(ctx.analytics_src),
            {"kind": "pipeline", "ref": str(record.get("pipeline_id") or "UNKNOWN"), "label": f"pipeline {record.get('status')}", "status": record.get("status")},
            {"kind": "sha", "ref": sha, "sha": sha, "label": "pipeline SHA", "source_sha": sha},
        ]
        pipelines.append(
            {
                "id": f"{record.get('project_id') or 'UNKNOWN'}:pipeline:{record.get('pipeline_id')}",
                "kind": "pipeline",
                "project_id": record.get("project_id"),
                "pipeline_id": record.get("pipeline_id"),
                "sha": sha,
                "status": record.get("status"),
                "ref": record.get("ref"),
                "source": record.get("source"),
                "mr_iid": record.get("mr_iid"),
                "duration_seconds": record.get("duration_seconds") if isinstance(record.get("duration_seconds"), (int, float)) and not isinstance(record.get("duration_seconds"), bool) else None,
                "created_at": _normalize_ts(record.get("created_at")),
                "finished_at": _normalize_ts(record.get("finished_at")),
                "provenance": prov,
                "drilldown": _drilldown(f"Pipeline {record.get('pipeline_id')} status={record.get('status')} sha={sha[:12]}", refs),
            }
        )
    for entry in sorted(
        (e for e in (ctx.analytics.get("evidence") or []) if isinstance(e, dict)),
        key=lambda e: (str(e.get("reference") or ""), str(e.get("kind") or "")),
    ):
        ref = entry.get("reference")
        if not isinstance(ref, str):
            continue
        prov = _source_provenance(ctx.analytics_src, evidence_refs=[ref])
        evidence_rows.append(
            {
                "id": f"evidence:{entry.get('kind') or 'evidence'}:{ref}",
                "kind": "evidence_entry",
                "evidence_kind": entry.get("kind"),
                "reference": ref,
                "status": entry.get("status"),
                "sha256": entry.get("sha256") if isinstance(entry.get("sha256"), str) else None,
                "observed_at": _normalize_ts(entry.get("observed_at_utc")),
                "provenance": prov,
                "drilldown": _drilldown(
                    f"{entry.get('kind') or 'evidence'} {ref}",
                    [_source_file_ref(ctx.analytics_src), {"kind": "evidence", "ref": ref, "evidence_ref": ref, "status": entry.get("status")}],
                ),
            }
        )
    # Telemetry evidence refs are also surfaced as evidence rows.
    seen_evidence = {row["reference"] for row in evidence_rows}
    for record in sorted(_telemetry_entity(ctx, "evidence_refs"), key=lambda r: (str(r.get("reference") or ""), str(r.get("record_id") or ""))):
        ref = record.get("reference")
        if not isinstance(ref, str) or ref in seen_evidence:
            continue
        seen_evidence.add(ref)
        evidence_rows.append(
            {
                "id": f"evidence:telemetry:{ref}",
                "kind": "evidence_entry",
                "evidence_kind": record.get("evidence_kind"),
                "reference": ref,
                "status": record.get("status"),
                "sha256": record.get("sha256") if isinstance(record.get("sha256"), str) else None,
                "observed_at": _normalize_ts(record.get("observed_at")),
                "provenance": _record_provenance(ctx, record),
                "drilldown": _record_drilldown(record, f"Telemetry evidence {ref}"),
            }
        )
    return repos, commits, mrs, pipelines, evidence_rows, []


def _build_code(ctx: _Ctx, governance: dict[str, Any], coverage: dict[str, Any]) -> dict[str, Any]:
    src_a = ctx.analytics_src
    # Code metrics from analytics.
    measurements: list[dict[str, Any]] = []
    code_metric_ids = (
        ("commits", "Commits observed", "commits"),
        ("files_total", "Files changed", "files"),
        ("files_created", "Files created", "files"),
        ("files_modified", "Files modified", "files"),
        ("files_deleted", "Files deleted", "files"),
        ("files_renamed", "Files renamed", "files"),
        ("loc_added", "LOC added", "lines"),
        ("loc_deleted", "LOC deleted", "lines"),
        ("binary_files", "Binary files", "files"),
        ("complexity", "Complexity", None),
        ("duplication_ratio", "Duplication ratio", None),
        ("architecture_violations", "Architecture violations", "violations"),
        ("merge_requests_total", "Merge requests", "mrs"),
        ("merge_requests_open", "Open merge requests", "mrs"),
        ("merge_requests_merged", "Merged merge requests", "mrs"),
        ("merge_requests_draft", "Draft merge requests", "mrs"),
        ("ci_duration_seconds", "CI duration", "seconds"),
    )
    if ctx.analytics:
        for mid, label, unit in code_metric_ids:
            measurements.append(_analytics_metric_measurement(ctx, "code", mid, label=label, default_unit=unit))
    else:
        for mid, label, unit in code_metric_ids[:6]:
            measurements.append(_missing_measurement(ctx, src_a, mid, label, unit, "UNKNOWN" if ctx.any_provided else "DISCONNECTED", "Analytics snapshot not provided/missing; code activity metric UNKNOWN."))
    repos, commits, mrs, pipelines, evidence_rows, _ = _analytics_entity_rows_code(ctx)
    local_repo_rows = _local_repo_rows(ctx)
    repos = local_repo_rows + repos
    local_evidence = _local_evidence_rows(ctx)
    seen_evidence_refs = {row.get("reference") for row in evidence_rows if isinstance(row.get("reference"), str)}
    for row in local_evidence:
        ref_value = row.get("reference")
        if isinstance(ref_value, str) and ref_value in seen_evidence_refs:
            continue
        evidence_rows.append(row)
        if isinstance(ref_value, str):
            seen_evidence_refs.add(ref_value)
    repo_measurements = [
        _analytics_metric_measurement(ctx, "code", mid, label=label, default_unit=unit)
        for mid, label, unit in (
            ("commits", "Commits observed", "commits"),
            ("files_total", "Files changed", "files"),
            ("loc_added", "LOC added", "lines"),
            ("loc_deleted", "LOC deleted", "lines"),
            ("binary_files", "Binary files", "files"),
        )
    ]
    repo_measurements.extend(_local_repo_measurements(ctx))
    has_analytics_data = bool(ctx.analytics)
    rc_state = _state_from_measurements(repo_measurements, default="UNKNOWN")
    if not has_analytics_data:
        if local_repo_rows:
            rc_state = "PARTIAL"
        else:
            rc_state = "DISCONNECTED" if not ctx.any_provided else ("INVALID" if src_a.provided and src_a.status == "INVALID" else "UNKNOWN")
    else:
        rc_state = _apply_stale_state(ctx, rc_state, [src_a])
    if local_repo_rows and ctx.local.get("repository_stale"):
        rc_state = "STALE"
    rc_prov = _source_provenance(src_a)
    rc_refs: list[dict[str, Any]] = [_source_file_ref(src_a)]
    for commit in commits[:5]:
        rc_refs.append({"kind": "commit", "ref": commit["id"], "sha": commit["sha"], "label": commit.get("subject"), "status": "OBSERVED"})
    if local_repo_rows:
        first_local = local_repo_rows[0]
        if isinstance(first_local.get("provenance"), dict):
            rc_prov = first_local["provenance"]
        for ref in (first_local.get("drilldown") or {}).get("references", [])[:6]:
            if isinstance(ref, dict):
                rc_refs.append(ref)
    repositories_commits = {
        "state": rc_state,
        "measurements": repo_measurements,
        "repositories": repos[:MAX_ROWS],
        "commits": commits[:MAX_ROWS],
        "total_commits": len(commits),
        "total_repositories": len(repos),
        "truncated": len(commits) > MAX_ROWS or len(repos) > MAX_ROWS,
        "provenance": rc_prov,
        "drilldown": _drilldown(f"Repositories/commits observed: {len(commits)} commit(s), {len(repos)} repository/ownership row(s)", rc_refs),
        "notes": _dedupe_sorted(
            [
                "Commits are exact repository:sha records from local read-only Git; worktree dirty counts are not mixed into delivered diff stats.",
                "GitHub/GitLab live APIs are not queried; missing live status is UNKNOWN.",
                "Repository/module ownership rows are from local architecture policy and validator results; target repositories are proposed-only until owner admission." if local_repo_rows else None,
                f"Showing {min(len(commits), MAX_ROWS)} of {len(commits)} commit(s)." if len(commits) > MAX_ROWS else None,
            ]
        ),
    }
    # Architecture + SOLID combine.
    arch = governance["architecture"]
    solid_measurements = arch["measurements"]
    architecture_solid = {
        "state": arch["state"],
        "measurements": solid_measurements,
        "items": arch["items"],
        "findings": arch.get("findings", []),
        "provenance": arch["provenance"],
        "drilldown": arch["drilldown"],
        "notes": arch["notes"],
    }
    # CI/MR/evidence.
    ci_measurements = [
        _analytics_metric_measurement(ctx, "code", mid, label=label, default_unit=unit)
        for mid, label, unit in (
            ("merge_requests_total", "Merge requests", "mrs"),
            ("merge_requests_open", "Open merge requests", "mrs"),
            ("merge_requests_merged", "Merged merge requests", "mrs"),
            ("ci_duration_seconds", "CI duration", "seconds"),
            ("oracle_checks_passed", "Oracle checks passed", "checks"),
            ("oracle_checks_total", "Oracle checks total", "checks"),
        )
    ]
    ci_has = bool(ctx.analytics or (ctx.telemetry and (mrs or pipelines or evidence_rows)))
    ci_state = _state_from_measurements(ci_measurements, default="UNKNOWN")
    if not ctx.analytics:
        ci_state = "DISCONNECTED" if not ctx.any_provided else ("INVALID" if src_a.provided and src_a.status == "INVALID" else ("PARTIAL" if evidence_rows else "UNKNOWN"))
    else:
        ci_state = _apply_stale_state(ctx, ci_state, [src_a])
    ci_prov = _source_provenance(src_a if ctx.analytics else ctx.telemetry_src)
    ci_refs = [_source_file_ref(src_a if ctx.analytics else ctx.telemetry_src)]
    for mr in mrs[:5]:
        ci_refs.append({"kind": "merge_request", "ref": f"{mr.get('repository')}!{mr.get('iid')}", "status": mr.get("state")})
    for pipeline in pipelines[:5]:
        ci_refs.append({"kind": "pipeline", "ref": str(pipeline.get("pipeline_id")), "status": pipeline.get("status")})
    ci_mr_evidence = {
        "state": ci_state,
        "measurements": ci_measurements,
        "merge_requests": mrs[:MAX_ROWS],
        "pipelines": pipelines[:MAX_ROWS],
        "evidence": evidence_rows[:MAX_ROWS * 2],
        "total_merge_requests": len(mrs),
        "total_pipelines": len(pipelines),
        "total_evidence": len(evidence_rows),
        "truncated": len(mrs) > MAX_ROWS or len(pipelines) > MAX_ROWS or len(evidence_rows) > MAX_ROWS * 2,
        "provenance": ci_prov,
        "drilldown": _drilldown(f"MRs={len(mrs)}, pipelines={len(pipelines)}, evidence entries={len(evidence_rows)}", ci_refs),
        "notes": _dedupe_sorted(
            [
                "MR/pipeline rows come from supplied snapshots/evidence; live GitLab/GitHub/CI APIs are not queried.",
                "Pipeline success is CI evidence, not production acceptance.",
                f"Showing at most {MAX_ROWS} MR/pipeline rows and {MAX_ROWS * 2} evidence rows." if (len(mrs) > MAX_ROWS or len(pipelines) > MAX_ROWS or len(evidence_rows) > MAX_ROWS * 2) else None,
            ]
        ),
    }
    # Code state.
    valid_sources = [s for s in (ctx.telemetry_src, ctx.analytics_src, *ctx.coverage_srcs) if s.valid]
    if not ctx.any_provided:
        code_state = "DISCONNECTED"
    elif not valid_sources:
        code_state = "INVALID" if ctx.invalid_provided else "UNKNOWN"
    else:
        has_gap = (
            not ctx.telemetry
            or not ctx.analytics
            or any(s.provided and not s.valid for s in ctx.all_sources)
            or any(s.status == "MISSING" for s in ctx.all_sources if s.provided)
            or any(m["status"] not in ("VALUE", "PASS", "FAIL") for m in measurements)
            or governance["state"] not in ("OK",)
            or coverage["state"] not in ("OK",)
        )
        code_state = "PARTIAL" if has_gap else "OK"
        code_state = _apply_stale_state(ctx, code_state, valid_sources)
    prov = _source_provenance(ctx.telemetry_src if ctx.telemetry else src_a)
    refs = [_source_file_ref(ctx.telemetry_src if ctx.telemetry else src_a)]
    for m in measurements[:6]:
        refs.extend(m["drilldown"]["references"][:2])
    return {
        "state": code_state,
        "measurements": measurements,
        "repositories_commits": repositories_commits,
        "contracts": governance["contracts"],
        "sql": governance["sql"],
        "architecture_solid": architecture_solid,
        "coverage": coverage,
        "ci_mr_evidence": ci_mr_evidence,
        "notes": _dedupe_sorted(
            [
                "Code combines repositories/commits, contract registry, SQL design/drift, architecture/SOLID checks, coverage and CI/MR evidence.",
                "Activity metrics (LOC, commits, files) are not quality proof; SOLID compliance percentages are not fabricated.",
            ]
        ),
    }


def _agent_quality_links(ctx: _Ctx, task_id: str | None, session_ids: set[str]) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    if ctx.telemetry and (task_id or session_ids):
        for record in sorted(_telemetry_entity(ctx, "governance_results"), key=lambda r: (str(r.get("observed_at") or ""), str(r.get("record_id") or ""))):
            r_task = record.get("task_id")
            r_sessions = {s for s in (record.get("session_ids") or []) if isinstance(s, str)}
            linked = (task_id is not None and r_task == task_id) or bool(session_ids & r_sessions)
            if not linked:
                continue
            if record.get("result_kind") not in ("QUALITY_RECEIPT", "GOVERNANCE_GATE", "VALIDATOR_RESULT") and record.get("gate") is None:
                continue
            signals = record.get("signals") if isinstance(record.get("signals"), dict) else {}
            raw_metrics = signals.get("quality_metrics") if isinstance(signals.get("quality_metrics"), dict) else {}
            q_summary = {}
            for qid, _name in QUALITY_METRICS:
                raw = raw_metrics.get(qid)
                if isinstance(raw, dict):
                    q_summary[qid] = _coerce_status(raw.get("status"), "UNKNOWN")
            rid = str(record.get("record_id") or record.get("result_id") or f"result:{len(items)}")
            items.append(
                {
                    "id": rid,
                    "result_id": record.get("result_id"),
                    "result_kind": record.get("result_kind"),
                    "task_id": r_task,
                    "gate": record.get("gate"),
                    "quality_verdict": record.get("quality_verdict"),
                    "resource_verdict": record.get("resource_verdict"),
                    "overall_verdict": record.get("overall_verdict"),
                    "verdict": record.get("verdict"),
                    "quality_metrics": q_summary,
                    "occurrence": "TASK_LINK" if task_id is not None and r_task == task_id else "SESSION_LINK",
                    "evidence_refs": record.get("evidence_refs") or [],
                    "freshness": _normalize_freshness(record.get("freshness")),
                    "provenance": _record_provenance(ctx, record),
                    "drilldown": _record_drilldown(record, f"Quality/governance result {rid} linked to agent task/session"),
                }
            )
    if items:
        return {"status": "VALUE", "items": items[:20], "total_count": len(items), "note": "Linked by task_id or session_ids from supplied governance telemetry."}
    if not ctx.telemetry and not ctx.quality_receipts:
        return {"status": "UNKNOWN", "items": [], "total_count": None, "note": "No governance telemetry or quality receipts supplied; quality links UNKNOWN."}
    return {"status": "UNKNOWN", "items": [], "total_count": None, "note": "No explicit task/session-linked quality result in supplied sources; UNKNOWN is not zero."}


def _build_agents(ctx: _Ctx) -> dict[str, Any]:
    src = ctx.analytics_src
    agent_metric_ids = (
        ("unique_agents", "Unique agents", "agents"),
        ("runs_total", "Agent runs", "runs"),
        ("sessions_total", "Sessions", "sessions"),
        ("active_agent_runs", "Active agent runs", "runs"),
        ("active_root_runs", "Active root runs", "runs"),
        ("completed_agent_runs", "Completed agent runs", "runs"),
        ("running_subagent_jobs", "Running subagent jobs", "jobs"),
        ("opencode_root_sessions", "OpenCode root sessions", "sessions"),
        ("opencode_child_sessions", "OpenCode child sessions", "sessions"),
        ("accepted_tasks", "Accepted tasks", "tasks"),
        ("context_retention", "Context retention", None),
        ("rework_iterations", "Rework iterations", "iterations"),
        ("recovery", "Recovery events", "runs"),
        ("operator_interventions", "Operator interventions", "interventions"),
    )
    measurements: list[dict[str, Any]] = []
    for mid, label, unit in agent_metric_ids:
        m = _analytics_metric_measurement(ctx, "agents", mid, label=label, default_unit=unit, fallback_group="overview" if mid in ("active_agent_runs", "completed_agent_runs", "accepted_tasks", "running_subagent_jobs", "sessions_total") else None)
        if mid == "rework_iterations" and ctx.analytics and _metric_raw(ctx.analytics, "agents", mid) is None and ctx.quality_receipts:
            primary = sorted(ctx.quality_receipts, key=lambda s: (str((s.data or {}).get("generated_at_utc") or ""), s.source_id))[-1]
            val = (primary.data or {}).get("rework_iterations")
            prov = _source_provenance(primary)
            m = _measurement(
                mid, label, val if isinstance(val, int) and not isinstance(val, bool) else None, unit,
                "VALUE" if isinstance(val, int) and not isinstance(val, bool) else "UNKNOWN", prov,
                _drilldown(f"Rework iterations from quality receipt: {val}", [_source_file_ref(primary)]),
                ["Derived from supplied quality receipt."],
            )
        measurements.append(m)
    measurements.extend(_local_agent_measurements(ctx))
    rows: list[dict[str, Any]] = []
    total_agents = 0
    notes: list[str] = []
    role_rows = [r for r in (ctx.local.get("role_rows") or []) if isinstance(r, dict)]
    if not ctx.analytics:
        state = "DISCONNECTED" if not ctx.any_provided else ("INVALID" if src.provided and src.status == "INVALID" else "UNKNOWN")
        notes.append("Analytics snapshot not provided/missing; agent rows are UNKNOWN (governance telemetry alone does not identify agents).")
        if role_rows:
            rows = sorted(role_rows, key=lambda row: str(row.get("id") or ""))
            notes.append("Ownership roles declared in repository documents are listed separately; agent/team bindings and task links remain UNKNOWN.")
        prov = _source_provenance(src)
        if role_rows and isinstance(role_rows[0].get("provenance"), dict):
            prov = role_rows[0]["provenance"]
        dd = _drilldown("Agent rows unavailable without analytics snapshot", [_source_file_ref(src)])
        if role_rows and isinstance(role_rows[0].get("drilldown"), dict):
            dd = role_rows[0]["drilldown"]
        return {
            "state": "PARTIAL" if role_rows else state,
            "measurements": measurements,
            "rows": rows[:MAX_ROWS],
            "total_count": None,
            "truncated": False,
            "provenance": prov,
            "drilldown": dd,
            "notes": _dedupe_sorted(notes + ["UNKNOWN is not zero; no agent count is fabricated."]),
        }
    entities = ctx.analytics.get("entities") if isinstance(ctx.analytics.get("entities"), dict) else {}
    runs = [r for r in (entities.get("agent_runs") or []) if isinstance(r, dict)]
    sessions = [s for s in (entities.get("sessions") or []) if isinstance(s, dict)]
    tasks = [t for t in (entities.get("tasks") or []) if isinstance(t, dict)]
    session_by_id = {str(s.get("session_id")): s for s in sessions if isinstance(s.get("session_id"), str)}
    task_by_id = {str(t.get("task_id")): t for t in tasks if isinstance(t.get("task_id"), str)}
    # Telemetry context maps.
    contract_consumers = _telemetry_entity(ctx, "contract_consumers")
    contract_refs = _telemetry_entity(ctx, "contract_refs")
    canon_refs = _telemetry_entity(ctx, "canon_refs")
    arch_checks = _telemetry_entity(ctx, "architecture_checks")
    governance_results = _telemetry_entity(ctx, "governance_results")

    groups: dict[str, dict[str, Any]] = {}
    for run in runs:
        agent_id = run.get("agent_key") or run.get("agent_id") or run.get("run_id") or "UNKNOWN"
        g = groups.setdefault(
            agent_id,
            {
                "agent_id": str(agent_id),
                "runs": [],
                "roles": set(),
                "statuses": {},
                "root_sessions": set(),
                "models": set(),
                "tasks": set(),
            },
        )
        g["runs"].append(run)
        role = run.get("role") if isinstance(run.get("role"), str) else "UNKNOWN"
        g["roles"].add(role)
        status = run.get("status") if isinstance(run.get("status"), str) else "UNKNOWN"
        g["statuses"][status] = g["statuses"].get(status, 0) + 1
        if isinstance(run.get("root_session_id"), str):
            g["root_sessions"].add(run["root_session_id"])
        if isinstance(run.get("task_id"), str):
            g["tasks"].add(run["task_id"])
    total_agents = len(groups)
    sorted_ids = sorted(groups)
    for agent_id in sorted_ids[:MAX_ROWS]:
        g = groups[agent_id]
        run_list = sorted(g["runs"], key=lambda r: (str(r.get("started_at") or ""), str(r.get("ended_at") or ""), str(r.get("run_id") or "")))
        latest_run = run_list[-1]
        latest_ts = max((str(r.get("ended_at") or r.get("started_at") or "") for r in run_list), default="")
        current_task = latest_run.get("task_id") if isinstance(latest_run.get("task_id"), str) else (sorted(g["tasks"])[-1] if g["tasks"] else None)
        task_record = task_by_id.get(current_task) if current_task else None
        task_class = None
        if isinstance(task_record, dict):
            tc = task_record.get("task_class")
            if isinstance(tc, dict) and isinstance(tc.get("primary"), str):
                task_class = tc["primary"]
            elif isinstance(tc, str):
                task_class = tc
        linked_sessions: list[dict[str, Any]] = []
        seen_sessions: set[str] = set()
        for run in run_list:
            sid = run.get("root_session_id")
            if isinstance(sid, str) and sid in session_by_id and sid not in seen_sessions:
                seen_sessions.add(sid)
                linked_sessions.append(session_by_id[sid])
            if isinstance(run.get("session_id"), str) and run["session_id"] in session_by_id and run["session_id"] not in seen_sessions:
                seen_sessions.add(run["session_id"])
                linked_sessions.append(session_by_id[run["session_id"]])
        model_profiles = sorted(
            {
                str(s.get("model_profile_id"))
                for s in linked_sessions
                if isinstance(s.get("model_profile_id"), str) and s.get("model_profile_id")
            }
            | {str(r.get("model_profile_id")) for r in run_list if isinstance(r.get("model_profile_id"), str) and r.get("model_profile_id")}
        )
        git_shas = sorted({str(s.get("git_sha")) for s in linked_sessions if isinstance(s.get("git_sha"), str) and s.get("git_sha")})
        git_branch = next((s.get("git_branch") for s in reversed(linked_sessions) if isinstance(s.get("git_branch"), str)), None)
        session_ids = {str(s.get("session_id")) for s in linked_sessions if isinstance(s.get("session_id"), str)}
        # Context freshness/checkpoint/compaction.
        ts_candidates = [latest_ts]
        for s in linked_sessions:
            if isinstance(s.get("updated_at"), str):
                ts_candidates.append(s["updated_at"])
            if isinstance(s.get("started_at"), str):
                ts_candidates.append(s["started_at"])
        latest_context_ts = max((t for t in ts_candidates if _normalize_ts(t)), default=None)
        context_freshness = _compute_freshness(latest_context_ts, ctx.as_of, ctx.max_age_seconds, reason=None if latest_context_ts else "no run/session timestamp")
        checkpoint_value = latest_run.get("checkpoint_id") or latest_run.get("checkpoint")
        if checkpoint_value is None:
            for s in reversed(linked_sessions):
                if s.get("checkpoint_id") or s.get("checkpoint"):
                    checkpoint_value = s.get("checkpoint_id") or s.get("checkpoint")
                    break
        compaction_value = latest_run.get("compaction_count") if latest_run.get("compaction_count") is not None else latest_run.get("compaction")
        if compaction_value is None:
            for s in reversed(linked_sessions):
                if s.get("compaction_count") is not None or s.get("compaction") is not None:
                    compaction_value = s.get("compaction_count") if s.get("compaction_count") is not None else s.get("compaction")
                    break
        # Contracts.
        agent_tokens = {agent_id, *sorted(g["roles"])}
        consumed = []
        for c in contract_consumers:
            cid = c.get("consumer_id")
            if cid in agent_tokens or c.get("agent_id") == agent_id or c.get("agent_key") == agent_id:
                consumed.append(
                    {
                        "contract_id": c.get("contract_id"),
                        "consumer_id": cid,
                        "relation": c.get("relation"),
                        "declared": c.get("declared"),
                        "reverse_link": c.get("reverse_link"),
                        "status": c.get("verification_status"),
                        "current_pass_eligible": c.get("current_pass_eligible"),
                        "freshness": _normalize_freshness(c.get("freshness")),
                        "evidence_refs": c.get("evidence_refs") or [],
                        "provenance": _record_provenance(ctx, c),
                        "drilldown": _record_drilldown(c, f"Consumed contract {c.get('contract_id')}"),
                    }
                )
        owned = []
        for c in [*contract_refs]:
            owner = c.get("owner_id") or c.get("agent_id") or c.get("owner")
            if owner == agent_id:
                owned.append(
                    {
                        "contract_id": c.get("contract_id"),
                        "name": c.get("name"),
                        "lineage_status": c.get("lineage_status"),
                        "status": c.get("verification_status"),
                        "provenance": _record_provenance(ctx, c),
                        "drilldown": _record_drilldown(c, f"Owned contract {c.get('contract_id')}"),
                    }
                )
        if consumed:
            consumed_block = {"status": "VALUE", "items": consumed[:10], "note": "Matched contract consumer records by agent/role identifier."}
        elif ctx.telemetry:
            consumed_block = {"status": "UNKNOWN", "items": [], "note": "No contract consumer record explicitly linked to this agent/role in supplied telemetry."}
        else:
            consumed_block = {"status": "UNKNOWN", "items": [], "note": "Governance telemetry not supplied; consumed contracts UNKNOWN."}
        if owned:
            owned_block = {"status": "VALUE", "items": owned[:10], "note": "Matched contract reference owner metadata."}
        elif ctx.telemetry:
            owned_block = {"status": "UNKNOWN", "items": [], "note": "No contract ownership record explicitly linked to this agent in supplied telemetry."}
        else:
            owned_block = {"status": "UNKNOWN", "items": [], "note": "Governance telemetry not supplied; owned contracts UNKNOWN."}
        # Canons applicable (project-scoped).
        agent_project = latest_run.get("project_id") if isinstance(latest_run.get("project_id"), str) else (
            linked_sessions[-1].get("project_id") if linked_sessions and isinstance(linked_sessions[-1].get("project_id"), str) else None
        )
        canon_items = []
        if ctx.telemetry and agent_project:
            for c in canon_refs:
                if c.get("project_id") == agent_project:
                    canon_items.append(
                        {
                            "canon_id": c.get("canon_id"),
                            "path": c.get("path"),
                            "title": c.get("title"),
                            "version": c.get("version"),
                            "status": c.get("status"),
                            "sha256": c.get("sha256"),
                            "freshness": _normalize_freshness(c.get("freshness")),
                            "current_pass_eligible": c.get("current_pass_eligible"),
                            "provenance": _record_provenance(ctx, c),
                            "drilldown": _record_drilldown(c, f"Applicable canon {c.get('canon_id')}"),
                        }
                    )
        if canon_items:
            canons_block = {"status": "VALUE", "items": canon_items[:10], "note": f"Project-scoped canon references for {agent_project}; no per-agent binding exists in the snapshot."}
        elif ctx.telemetry and agent_project:
            canons_block = {"status": "UNKNOWN", "items": [], "note": f"No canon reference rows for project {agent_project} in supplied telemetry."}
        else:
            canons_block = {"status": "UNKNOWN", "items": [], "note": "No agent project or governance telemetry available; applicable canons UNKNOWN."}
        # Violations linked by task id (conservative).
        violation_items = []
        if current_task:
            for r in governance_results:
                if r.get("task_id") != current_task:
                    continue
                if r.get("quality_verdict") == "FAIL" or r.get("overall_verdict") in ("REJECT", "REWORK") or r.get("verdict") == "FAIL":
                    violation_items.append(
                        {
                            "id": r.get("record_id"),
                            "kind": "governance_result",
                            "task_id": current_task,
                            "quality_verdict": r.get("quality_verdict"),
                            "overall_verdict": r.get("overall_verdict"),
                            "verdict": r.get("verdict"),
                            "evidence_refs": r.get("evidence_refs") or [],
                            "freshness": _normalize_freshness(r.get("freshness")),
                            "provenance": _record_provenance(ctx, r),
                            "drilldown": _record_drilldown(r, f"Task-linked violation result {r.get('record_id')}"),
                        }
                    )
            for c in arch_checks:
                if c.get("task_id") != current_task:
                    continue
                for finding in c.get("findings") or []:
                    if isinstance(finding, dict) and str(finding.get("severity") or "").upper() in ("ERROR", "WARNING"):
                        violation_items.append(
                            {
                                "id": f"{c.get('check_id')}:{finding.get('rule')}:{finding.get('path')}:{finding.get('line')}",
                                "kind": "architecture_finding",
                                "task_id": current_task,
                                "rule": finding.get("rule"),
                                "severity": finding.get("severity"),
                                "message": finding.get("message"),
                                "path": finding.get("path"),
                                "line": finding.get("line"),
                                "freshness": _normalize_freshness(c.get("freshness")),
                                "provenance": _record_provenance(ctx, c),
                                "drilldown": _record_drilldown(c, f"Task-linked architecture finding {finding.get('rule')}"),
                            }
                        )
        if violation_items:
            violations_block = {"status": "VALUE", "items": violation_items[:10], "note": "Task-linked violations from supplied governance telemetry."}
        else:
            violations_block = {
                "status": "UNKNOWN",
                "items": [],
                "note": "No agent/task-linked violation record in supplied snapshot; project-level violations remain visible in Overview/Code.",
            }
        quality_links = _agent_quality_links(ctx, current_task, session_ids)
        # Evidence links.
        evidence_links: list[str] = []
        for run in run_list:
            for ref in run.get("evidence_refs") or []:
                if isinstance(ref, str):
                    evidence_links.append(ref)
        for s in linked_sessions:
            for ref in s.get("evidence_refs") or []:
                if isinstance(ref, str):
                    evidence_links.append(ref)
        for item in quality_links["items"]:
            for ref in item.get("evidence_refs") or []:
                if isinstance(ref, str):
                    evidence_links.append(ref)
        evidence_links = _dedupe_sorted(evidence_links)
        prov = _provenance_from_analytics_entity(ctx, latest_run, evidence_links)
        # Provenance should include latest session observation timestamp if present; keep analytics source freshness.
        refs: list[dict[str, Any]] = [
            _source_file_ref(src),
            {"kind": "agent_run", "ref": str(latest_run.get("run_id") or "UNKNOWN"), "label": agent_id, "status": latest_run.get("status")},
        ]
        for run in run_list[:6]:
            if isinstance(run.get("run_id"), str):
                refs.append({"kind": "agent_run", "ref": run["run_id"], "label": run.get("role"), "status": run.get("status")})
        for sid in sorted(session_ids)[:6]:
            refs.append({"kind": "session", "ref": sid, "label": agent_project})
        if current_task:
            refs.append({"kind": "task", "ref": current_task, "label": task_class})
        for model in model_profiles[:4]:
            refs.append({"kind": "model", "ref": model, "label": model})
        for sha in git_shas[:4]:
            refs.append({"kind": "sha", "ref": sha, "sha": sha, "source_sha": sha, "label": "session git SHA"})
        for ref in evidence_links[:10]:
            refs.append({"kind": "evidence", "ref": ref, "evidence_ref": ref, "status": "REFERENCED"})
        rows.append(
            {
                "id": agent_id,
                "kind": "agent",
                "agent_id": agent_id,
                "role_id": sorted(g["roles"])[-1] if g["roles"] else "UNKNOWN",
                "roles": sorted(g["roles"]),
                "team_id": (latest_run.get("team_id") if isinstance(latest_run.get("team_id"), str) else None)
                or next((s.get("team_id") for s in reversed(linked_sessions) if isinstance(s.get("team_id"), str)), None)
                or "UNKNOWN",
                "project_id": agent_project,
                "status": latest_run.get("status") if isinstance(latest_run.get("status"), str) else "UNKNOWN",
                "run_count": len(run_list),
                "run_status_counts": dict(sorted(g["statuses"].items())),
                "session_count": len(linked_sessions),
                "current_task": current_task,
                "current_task_status": "VALUE" if current_task else "UNKNOWN",
                "task_class": task_class,
                "model_profile_ids": model_profiles,
                "git": {
                    "branch": git_branch if git_branch else None,
                    "branch_status": "VALUE" if git_branch else "UNKNOWN",
                    "sha": git_shas[0] if git_shas else "UNKNOWN",
                    "shas": git_shas,
                    "sha_status": "VALUE" if git_shas else "UNKNOWN",
                },
                "context": {
                    "freshness": context_freshness,
                    "checkpoint": {
                        "status": "VALUE" if checkpoint_value is not None else "UNKNOWN",
                        "value": checkpoint_value if isinstance(checkpoint_value, (str, int, float, bool)) else (str(checkpoint_value) if checkpoint_value is not None else None),
                    },
                    "compaction": {
                        "status": "VALUE" if compaction_value is not None else "UNKNOWN",
                        "value": compaction_value if isinstance(compaction_value, (str, int, float, bool)) else (str(compaction_value) if compaction_value is not None else None),
                    },
                },
                "contracts": {"owned": owned_block, "consumed": consumed_block},
                "canons": canons_block,
                "violations": violations_block,
                "quality_links": quality_links,
                "evidence_links": evidence_links,
                "provenance": prov,
                "drilldown": _drilldown(
                    f"Agent {agent_id} role={sorted(g['roles'])[-1] if g['roles'] else 'UNKNOWN'} runs={len(run_list)} task={current_task or 'UNKNOWN'}",
                    refs,
                ),
            }
        )
    rows.sort(key=lambda row: row["id"])
    if len(rows) < total_agents:
        notes.append(f"Showing {len(rows)} of {total_agents} persistent agent key(s); rows are deterministically sorted and truncated.")
    if role_rows:
        rows = rows[:MAX_ROWS] + sorted(role_rows, key=lambda row: str(row.get("id") or ""))
        notes.append(f"{len(role_rows)} declared ownership role row(s) listed separately; agent/team bindings and task links are UNKNOWN unless source-attributed.")
    if ctx.quality_receipts:
        primary = sorted(ctx.quality_receipts, key=lambda s: (str((s.data or {}).get("generated_at_utc") or ""), s.source_id))[-1]
        pdata = primary.data or {}
        prov = _source_provenance(primary)
        refs = [_source_file_ref(primary), {"kind": "task", "ref": str(pdata.get("task_id") or "UNKNOWN"), "status": str(pdata.get("verdict") or "")}]
        for mid, label, value in (
            ("accepted_outcomes", "Accepted outcomes", pdata.get("verdict") if pdata.get("verdict") in ("ACCEPT", "REJECT", "REWORK", "BLOCKED", "INSUFFICIENT_EVIDENCE") else None),
            ("quality_verdict_receipt", "Quality verdict", pdata.get("quality_verdict")),
            ("context_retention_receipt", "Context retention", pdata.get("context_retention") if isinstance(pdata.get("context_retention"), (int, float)) and not isinstance(pdata.get("context_retention"), bool) else None),
        ):
            measurements.append(
                _measurement(
                    mid, label, value, None, "VALUE" if value is not None else "UNKNOWN", prov,
                    _drilldown(f"{label}: {value if value is not None else 'UNKNOWN'} (latest quality receipt)", refs),
                    ["Quality outcomes come from the latest supplied quality receipt; agent-level attribution may require explicit links."],
                )
            )
    # State.
    valid_sources = [s for s in (ctx.telemetry_src, ctx.analytics_src, *ctx.quality_srcs) if s.valid]
    if not ctx.any_provided:
        state = "DISCONNECTED"
    elif not valid_sources:
        state = "INVALID" if ctx.invalid_provided else "UNKNOWN"
    else:
        metric_statuses = [m["status"] for m in measurements]
        has_gap = (
            not ctx.analytics
            or any(s not in ("VALUE", "PASS", "FAIL") for s in metric_statuses)
            or any(s.provided and not s.valid for s in ctx.all_sources)
            or any(not s.provided for s in (ctx.telemetry_src, ctx.analytics_src))
        )
        state = "PARTIAL" if has_gap else "OK"
        if rows and any(
            row["context"]["freshness"].get("status") == "UNKNOWN"
            or row["contracts"]["owned"]["status"] != "VALUE"
            or row["contracts"]["consumed"]["status"] != "VALUE"
            or row["violations"]["status"] != "VALUE"
            for row in rows
        ):
            state = "PARTIAL"
        state = _apply_stale_state(ctx, state, valid_sources)
    prov = _source_provenance(src)
    refs = [_source_file_ref(src)] + [
        {"kind": "agent_run", "ref": run["id"], "label": run.get("role_id")}
        for run in rows[:8]
    ]
    return {
        "state": state,
        "measurements": measurements,
        "rows": rows[: MAX_ROWS + len(role_rows)] if role_rows else rows[:MAX_ROWS],
        "total_count": total_agents,
        "truncated": total_agents > MAX_ROWS,
        "provenance": prov,
        "drilldown": _drilldown(f"Persistent agents observed: {total_agents}", refs),
        "notes": _dedupe_sorted(
            notes
            + [
                "AgentID = persistent agent key from analytics snapshot; RoleID/TeamID are explicit (UNKNOWN when not recorded).",
                "Unique agents, runs and sessions are distinct; recovery/checkpoint/compaction remain UNKNOWN when not recorded.",
                "Contracts/canons are only marked linked when explicit source records link them; otherwise UNKNOWN.",
            ]
        ),
    }


def _model_unavailable_measurement(
    ctx: _Ctx,
    prov: dict[str, Any],
    refs: list[dict[str, Any]],
    mid: str,
    label: str,
    why: str,
    *,
    status: str = "UNKNOWN",
) -> dict[str, Any]:
    return _measurement(
        mid, label, None, None, status, prov, _drilldown(why, refs), [why], display=status
    )


def _build_models(ctx: _Ctx, quality: dict[str, Any]) -> dict[str, Any]:
    src = ctx.analytics_src
    curated = (
        "model_profiles",
        "model_performance_datasets",
        "model_performance_records",
        "model_performance_task_classes",
        "opencode_tokens_input",
        "opencode_tokens_output",
        "opencode_tokens_reasoning",
        "opencode_tokens_cache_read",
        "opencode_tokens_cache_write",
        "opencode_provider_cost_usd",
        "opencode_sessions_cost_reported",
        "opencode_sessions_cost_unknown",
        "codex_tokens_input",
        "codex_tokens_output",
        "codex_tokens_reasoning",
        "codex_tokens_cache_read",
        "codex_tokens_cache_write",
        "codex_provider_cost_usd",
        "benchmark_overall_verdict",
        "benchmark_quality_verdict",
        "benchmark_resource_verdict",
        "benchmark_provider_cost_usd",
    )
    measurements: list[dict[str, Any]] = []
    if ctx.analytics:
        raw_models = (ctx.analytics.get("metrics") or {}).get("models") if isinstance((ctx.analytics.get("metrics") or {}).get("models"), dict) else {}
        ids = list(curated) + sorted(key for key in raw_models if key not in curated)
        for mid in ids:
            label_default = mid.replace("_", " ").title()
            if mid in ("opencode_provider_cost_usd", "codex_provider_cost_usd", "benchmark_provider_cost_usd"):
                label_default = label_default.replace("Usd", "(USD)")
            measurements.append(_analytics_metric_measurement(ctx, "models", mid, label=label_default))
    else:
        for mid in curated[:6]:
            measurements.append(
                _missing_measurement(
                    ctx, src, mid, mid.replace("_", " ").title(), None,
                    "INVALID" if src.provided and src.status == "INVALID" else ("DISCONNECTED" if not ctx.any_provided else "UNKNOWN"),
                    "Analytics snapshot not provided/missing; model/provider telemetry is UNKNOWN.",
                )
            )
    profiles: list[dict[str, Any]] = []
    if ctx.analytics:
        model_entities = [m for m in (ctx.analytics.get("entities", {}).get("models") or []) if isinstance(m, dict)]
        groups: dict[str, list[dict[str, Any]]] = {}
        for model in model_entities:
            pid = str(model.get("profile_id") or model.get("model_id") or "UNKNOWN")
            groups.setdefault(pid, []).append(model)
        benchmarks = [b for b in (ctx.analytics.get("benchmarks") or []) if isinstance(b, dict)]
        for pid in sorted(groups):
            records = sorted(groups[pid], key=lambda m: (str(m.get("model_id") or ""), str(m.get("provider") or "")))
            first = records[0]
            roles = sorted({str(role) for m in records for role in (m.get("roles") or []) if isinstance(role, str)})
            task_classes = sorted(
                {
                    str(b.get("task_class"))
                    for b in benchmarks
                    if b.get("model_profile_id") == pid and isinstance(b.get("task_class"), str)
                }
            )
            model_ids = sorted({str(m.get("model_id")) for m in records if isinstance(m.get("model_id"), str)})
            provider = first.get("provider") if isinstance(first.get("provider"), str) else None
            version = first.get("version") if isinstance(first.get("version"), str) else None
            reasoning_profile = first.get("reasoning_profile") if isinstance(first.get("reasoning_profile"), str) else None
            variant = first.get("variant") if isinstance(first.get("variant"), str) else None
            raw_prov = first.get("provenance") if isinstance(first.get("provenance"), dict) else {}
            prov = _provenance(
                source_ids=[raw_prov.get("source_id") or ctx.analytics_src.source_id, ctx.analytics_src.source_id],
                source_paths=[raw_prov.get("source_path_or_endpoint"), ctx.analytics_src.path],
                evidence_refs=[],
                source_shas=["UNKNOWN"],
                candidate_shas=["UNKNOWN"],
                observed_at=raw_prov.get("observed_at_utc") or ctx.analytics_src.observed_at,
                freshness=ctx.analytics_src.freshness,
                content_digests=[ctx.analytics_src.content_digest] if ctx.analytics_src.content_digest else [],
            )
            refs: list[dict[str, Any]] = [
                _source_file_ref(ctx.analytics_src),
                {"kind": "model", "ref": pid, "label": provider or pid, "status": "OBSERVED"},
            ]
            for mid in model_ids[:2]:
                refs.append({"kind": "record", "ref": f"model:{mid}", "label": f"model_id={mid}"})
            for b in benchmarks[:2]:
                if b.get("model_profile_id") == pid and isinstance(b.get("dataset_id"), str):
                    refs.append({"kind": "record", "ref": f"benchmark:{b.get('dataset_id')}:{b.get('arm')}", "label": "benchmark arm", "status": b.get("overall_verdict")})
            # Per-profile measurements: attribution unavailable explicitly UNKNOWN/NOT_RUN (never global totals assigned).
            no_profile_usage = "Snapshot exposes aggregate usage metrics only; per-profile tokens/cost attribution not present (UNKNOWN, not zero)."
            q_note = "Quality/first-pass/rework/context attributed to this model profile are not present in the supplied snapshot; UNKNOWN."
            usage_fields = [
                _model_unavailable_measurement(ctx, prov, refs, "tokens_input", "Input tokens", no_profile_usage),
                _model_unavailable_measurement(ctx, prov, refs, "tokens_output", "Output tokens", no_profile_usage),
                _model_unavailable_measurement(ctx, prov, refs, "tokens_reasoning", "Reasoning tokens", no_profile_usage),
                _model_unavailable_measurement(ctx, prov, refs, "tokens_cache_read", "Cache read tokens", no_profile_usage),
                _model_unavailable_measurement(ctx, prov, refs, "tokens_cache_write", "Cache write tokens", no_profile_usage),
                _model_unavailable_measurement(ctx, prov, refs, "provider_cost_usd", "Provider cost (actual)", "Per-profile actual provider cost not present in snapshot; provider-unreported cost is UNKNOWN, never $0."),
            ]
            quality_fields = [
                _model_unavailable_measurement(ctx, prov, refs, "accepted_outcomes", "Accepted outcomes", q_note),
                _model_unavailable_measurement(ctx, prov, refs, "quality_verdict", "Quality verdict", q_note),
                _model_unavailable_measurement(ctx, prov, refs, "first_pass", "First-pass acceptance", q_note),
                _model_unavailable_measurement(ctx, prov, refs, "rework_iterations", "Rework iterations", q_note),
                _model_unavailable_measurement(ctx, prov, refs, "context_retention", "Context retention", q_note),
            ]
            profiles.append(
                {
                    "id": pid,
                    "kind": "model_profile",
                    "profile_id": pid,
                    "provider": provider,
                    "model_id": model_ids[0] if len(model_ids) == 1 else (model_ids or None),
                    "model_ids": model_ids,
                    "version": version,
                    "reasoning_profile": reasoning_profile,
                    "variant": variant,
                    "roles": roles,
                    "task_classes": task_classes,
                    "usage": usage_fields,
                    "quality_attribution": quality_fields,
                    "evidence_refs": [],
                    "provenance": prov,
                    "drilldown": _drilldown(f"Model profile {pid}: provider={provider} model_id={','.join(model_ids)} roles={','.join(roles) or 'UNKNOWN'}", refs),
                }
            )
    else:
        profiles = []
    # Comparisons (benchmarks): no scoring/ranking/leaderboard; sufficiency requires repeated comparable tasks.
    comparisons: list[dict[str, Any]] = []
    if ctx.analytics:
        benchmarks = [b for b in (ctx.analytics.get("benchmarks") or []) if isinstance(b, dict)]
        by_dataset: dict[str, list[dict[str, Any]]] = {}
        for bench in benchmarks:
            ds = str(bench.get("dataset_id") or bench.get("task_id") or "UNKNOWN")
            by_dataset.setdefault(ds, []).append(bench)
        for ds in sorted(by_dataset):
            records = sorted(by_dataset[ds], key=lambda b: (str(b.get("arm") or ""), str(b.get("model_profile_id") or "")))
            arms: list[dict[str, Any]] = []
            for bench in records:
                ev_refs = [ref for ref in (bench.get("evidence_refs") or []) if isinstance(ref, str)]
                cav = [str(c) for c in (bench.get("caveats") or []) if isinstance(c, str)]
                # Strip scoring fields from metrics and blind review explicitly (never emit rank/score).
                metric_rows = []
                raw_metrics = bench.get("metrics") if isinstance(bench.get("metrics"), dict) else {}
                for mk in sorted(raw_metrics):
                    if not isinstance(mk, str):
                        continue
                    raw = raw_metrics.get(mk)
                    if not isinstance(raw, dict):
                        continue
                    clean_raw = _strip_scoring(raw)
                    metric_rows.append(
                        {
                            "id": mk,
                            "label": clean_raw.get("label") if isinstance(clean_raw.get("label"), str) else mk.replace("_", " ").title(),
                            "value": clean_raw.get("value") if _is_scalar(clean_raw.get("value")) else None,
                            "unit": clean_raw.get("unit") if isinstance(clean_raw.get("unit"), str) else None,
                            "status": _coerce_status(clean_raw.get("status"), "UNKNOWN"),
                            "definition": clean_raw.get("definition") if isinstance(clean_raw.get("definition"), str) else None,
                            "evidence_refs": [r for r in (clean_raw.get("evidence_refs") or []) if isinstance(r, str)][:10],
                        }
                    )
                blind_raw = bench.get("blind_review") if isinstance(bench.get("blind_review"), dict) else None
                blind = None
                if isinstance(blind_raw, dict):
                    blind = {}
                    if isinstance(blind_raw.get("label"), str):
                        blind["label"] = blind_raw["label"]
                    if isinstance(blind_raw.get("verdict"), str):
                        blind["verdict"] = blind_raw["verdict"]
                oracle = bench.get("oracle") if isinstance(bench.get("oracle"), dict) else None
                prov = _provenance_from_analytics_entity(
                    ctx,
                    {"provenance": {}, "evidence_refs": ev_refs, "sha": bench.get("candidate_sha")},
                    ev_refs,
                )
                refs = [
                    _source_file_ref(ctx.analytics_src),
                    {"kind": "record", "ref": f"benchmark:{ds}:{bench.get('arm')}", "label": bench.get("task_class"), "status": bench.get("overall_verdict")},
                ]
                if isinstance(bench.get("candidate_sha"), str):
                    refs.append({"kind": "sha", "ref": bench["candidate_sha"], "sha": bench["candidate_sha"], "label": "candidate SHA", "source_sha": bench["candidate_sha"]})
                if isinstance(bench.get("baseline_sha"), str):
                    refs.append({"kind": "sha", "ref": bench["baseline_sha"], "sha": bench["baseline_sha"], "label": "baseline SHA", "source_sha": bench["baseline_sha"]})
                for ev in ev_refs[:10]:
                    refs.append({"kind": "evidence", "ref": ev, "evidence_ref": ev, "status": "REFERENCED"})
                if isinstance(bench.get("task_id"), str):
                    refs.append({"kind": "task", "ref": bench["task_id"], "label": bench.get("task_class")})
                cost_metric = next((m for m in metric_rows if m["id"] in ("provider_cost_usd", "provider_cost")), None)
                cost_status = "UNKNOWN"
                cost_value = None
                if cost_metric:
                    if cost_metric["status"] in ("VALUE", "PARTIAL") and isinstance(cost_metric["value"], (int, float)) and not isinstance(cost_metric["value"], bool):
                        cost_status = cost_metric["status"]
                        cost_value = float(cost_metric["value"])
                    elif cost_metric["status"] == "UNKNOWN":
                        cost_status = "UNKNOWN"
                arms.append(
                    {
                        "id": f"{ds}:{bench.get('arm') or 'arm'}",
                        "arm": bench.get("arm"),
                        "context_system": bench.get("context_system"),
                        "model_profile_id": bench.get("model_profile_id"),
                        "role": bench.get("role") if isinstance(bench.get("role"), str) else None,
                        "task_id": bench.get("task_id"),
                        "task_class": bench.get("task_class"),
                        "secondary_task_classes": bench.get("secondary_task_classes") if isinstance(bench.get("secondary_task_classes"), list) else [],
                        "n_per_arm": bench.get("n_per_arm") if isinstance(bench.get("n_per_arm"), int) and not isinstance(bench.get("n_per_arm"), bool) else None,
                        "baseline_sha": _sha_or_unknown(bench.get("baseline_sha")) if bench.get("baseline_sha") is not None else None,
                        "candidate_sha": _sha_or_unknown(bench.get("candidate_sha")) if bench.get("candidate_sha") is not None else None,
                        "oracle": oracle,
                        "blind_review": blind,
                        "quality_verdict": bench.get("quality_verdict"),
                        "resource_verdict": bench.get("resource_verdict"),
                        "overall_verdict": bench.get("overall_verdict"),
                        "provider_cost_status": cost_status,
                        "provider_cost_usd": cost_value,
                        "metrics": metric_rows,
                        "caveats": cav,
                        "evidence_refs": ev_refs,
                        "provenance": prov,
                        "drilldown": _drilldown(f"Benchmark arm {bench.get('arm')} for {ds}: {bench.get('overall_verdict') or 'UNKNOWN'}", refs),
                    }
                )
            n_values = [a["n_per_arm"] for a in arms if isinstance(a["n_per_arm"], int)]
            min_n = min(n_values) if n_values else None
            verdicts_present = all(
                a["quality_verdict"] not in (None, "INSUFFICIENT_EVIDENCE")
                and a["resource_verdict"] not in (None, "INSUFFICIENT_EVIDENCE")
                for a in arms
            )
            sufficient = bool(
                len(arms) >= 2
                and min_n is not None
                and min_n >= 2
                and all(isinstance(a["n_per_arm"], int) and a["n_per_arm"] >= 2 for a in arms)
                and verdicts_present
            )
            if sufficient:
                comp_status = "COMPARABLE"
                reason = "Repeated comparable records present (n>=2 per arm) with quality and resource verdicts; comparisons remain evidence-bound and no score/ranking is computed."
            else:
                comp_status = "INSUFFICIENT_EVIDENCE"
                reasons = []
                if len(arms) < 2:
                    reasons.append("fewer than two arms")
                if min_n is None:
                    reasons.append("n_per_arm missing")
                elif min_n < 2:
                    reasons.append(f"n_per_arm={min_n} (<2; screening only)")
                if not verdicts_present:
                    reasons.append("quality and/or resource verdicts INSUFFICIENT_EVIDENCE")
                reason = "Comparison requires repeated comparable tasks per arm and non-insufficient verdicts: " + "; ".join(reasons) + ". No ranking emitted."
            prov = _provenance_from_analytics_entity(
                ctx,
                {"provenance": {}, "evidence_refs": records[0].get("evidence_refs") or []},
                [r for b in records for r in (b.get("evidence_refs") or []) if isinstance(r, str)][:20],
            )
            refs = [_source_file_ref(ctx.analytics_src)] + [
                {"kind": "record", "ref": f"benchmark:{ds}:{a['arm']}", "label": a.get("context_system"), "status": a.get("overall_verdict")}
                for a in arms[:8]
            ]
            comparisons.append(
                {
                    "id": ds,
                    "kind": "benchmark_comparison",
                    "dataset_id": ds,
                    "task_class": records[0].get("task_class"),
                    "task_id": records[0].get("task_id"),
                    "project_id": records[0].get("project_id"),
                    "arm_count": len(arms),
                    "n_per_arm_min": min_n,
                    "sufficient_evidence": sufficient,
                    "status": comp_status,
                    "reason": reason,
                    "arms": arms,
                    "notes": [
                        "Model performance comparisons require repeated comparable tasks; n=1 is screening only.",
                        "No scoring, ranking or model ordering is computed or displayed.",
                        "Provider cost remains UNKNOWN when the source does not report actual billed cost.",
                    ],
                    "provenance": prov,
                    "drilldown": _drilldown(f"Model comparison dataset {ds}: {comp_status}", refs),
                }
            )
    comparison_state = "NOT_RUN" if not comparisons else ("OK" if all(c["sufficient_evidence"] for c in comparisons) else "PARTIAL")
    if not ctx.analytics and ctx.any_provided:
        comparison_state = "UNKNOWN"
    elif not ctx.any_provided:
        comparison_state = "DISCONNECTED"
    # State.
    valid_sources = [s for s in (ctx.telemetry_src, ctx.analytics_src, *ctx.quality_srcs) if s.valid]
    if not ctx.any_provided:
        state = "DISCONNECTED"
    elif not valid_sources:
        state = "INVALID" if ctx.invalid_provided else "UNKNOWN"
    elif not ctx.analytics:
        state = "INVALID" if src.provided and src.status == "INVALID" else "PARTIAL"
    else:
        metric_statuses = [m["status"] for m in measurements]
        has_gap = (
            any(s not in ("VALUE", "PASS", "FAIL") for s in metric_statuses)
            or any(s.provided and not s.valid for s in ctx.all_sources)
            or not ctx.telemetry
            or not ctx.quality_srcs
            or any(not c["sufficient_evidence"] for c in comparisons)
            or any(p["usage"][0]["status"] != "VALUE" for p in profiles)
        )
        state = "PARTIAL" if has_gap else "OK"
        state = _apply_stale_state(ctx, state, valid_sources)
    prov = _source_provenance(src if ctx.analytics else (ctx.quality_srcs[0] if ctx.quality_srcs else ctx.telemetry_src))
    refs = [_source_file_ref(src)]
    for profile in profiles[:6]:
        refs.append({"kind": "model", "ref": profile["id"], "label": profile.get("provider")})
    return {
        "state": state,
        "comparison_state": comparison_state,
        "measurements": measurements,
        "profiles": profiles[:MAX_ROWS],
        "total_profiles": len(profiles),
        "comparisons": comparisons[:MAX_ROWS],
        "quality": quality,
        "provenance": prov,
        "drilldown": _drilldown(
            f"Model profiles={len(profiles)}; comparisons={len(comparisons)} (no scoring/ranking)",
            refs,
        ),
        "notes": _dedupe_sorted(
            [
                "Models screen shows provider/model/version/reasoning profile, roles, task classes, tokens/cache/reasoning, actual cost vs UNKNOWN, accepted outcomes, quality/first-pass/rework/context and comparisons only with sufficient evidence.",
                "No scoring or ranking is computed; aggregate usage is never assigned to a profile without explicit per-profile attribution.",
                "Quality and resource verdicts are separate; model-performance conclusions require repeated comparable tasks.",
            ]
        ),
    }


# ---------------------------------------------------------------------------
# top-level assembly
# ---------------------------------------------------------------------------


def _build_filters(ctx: _Ctx) -> dict[str, Any]:
    telemetry_filters = ctx.telemetry.get("filters") if ctx.telemetry and isinstance(ctx.telemetry.get("filters"), dict) else {}
    analytics_filters = ctx.analytics.get("filters") if ctx.analytics and isinstance(ctx.analytics.get("filters"), dict) else {}
    projects: list[str] = []
    for source in (analytics_filters.get("projects"),):
        if isinstance(source, list):
            projects.extend(p for p in source if isinstance(p, str))
    if not projects:
        summary = _telemetry_summary(ctx)
        for project in summary.get("projects") or []:
            if isinstance(project, dict) and isinstance(project.get("project_id"), str):
                projects.append(project["project_id"])
    candidate_sha = telemetry_filters.get("candidate_sha") if isinstance(telemetry_filters.get("candidate_sha"), str) else None
    period = analytics_filters.get("period") if isinstance(analytics_filters.get("period"), dict) else None
    model = analytics_filters.get("model") or analytics_filters.get("model_profile_id")
    role = analytics_filters.get("role")
    task_class = analytics_filters.get("task_class")
    max_age = telemetry_filters.get("max_age_seconds")
    if not isinstance(max_age, int) or isinstance(max_age, bool):
        max_age = ctx.max_age_seconds
    status = "VALUE" if (ctx.telemetry or ctx.analytics) else ("DISCONNECTED" if not ctx.any_provided else "UNKNOWN")
    src = ctx.telemetry_src if ctx.telemetry else ctx.analytics_src
    prov = _source_provenance(src)
    refs = [_source_file_ref(src)]
    if ctx.telemetry and ctx.analytics:
        refs.append(_source_file_ref(ctx.analytics_src))
    return {
        "project_ids": _dedupe_sorted(projects),
        "candidate_sha": candidate_sha if isinstance(candidate_sha, str) and _SHA40_RE.match(candidate_sha) else None,
        "max_age_seconds": max_age if isinstance(max_age, int) else None,
        "period": {
            "from_utc": _normalize_ts(period.get("from_utc")) if isinstance(period, dict) else None,
            "to_utc": _normalize_ts(period.get("to_utc")) if isinstance(period, dict) else None,
        },
        "model": model if isinstance(model, str) else None,
        "role": role if isinstance(role, str) else None,
        "task_class": task_class if isinstance(task_class, str) else None,
        "status": status,
        "provenance": prov,
        "drilldown": _drilldown("Global filters declared by supplied snapshots (no interactive server-side filtering)", refs),
    }


def _build_notes(ctx: _Ctx, quality_state: str) -> list[str]:
    notes = [
        "Read-only console view model rendered from supplied snapshots/fixtures; no live X-Plan, GitLab, GitHub, Railway or provider APIs were queried.",
        "UNKNOWN is not zero; NOT_RUN is not PASS; stale, historical or wrong-candidate records are excluded from current pass credit.",
        "No scoring or ranking is computed; model comparisons require repeated comparable evidence.",
        "Each metric carries source provenance, exact SHA or explicit UNKNOWN, freshness and drill-down references.",
    ]
    if not ctx.any_provided:
        notes.append("No inputs were provided; screens are DISCONNECTED/UNKNOWN/NOT_RUN and no counts are fabricated.")
    if ctx.invalid_provided:
        notes.append(f"{len(ctx.invalid_provided)} provided input(s) were invalid/incompatible and excluded from aggregates (see sources).")
    if ctx.dataset_label:
        notes.append(f"Dataset label: {ctx.dataset_label}")
    local_notes = ctx.local.get("notes") if isinstance(ctx.local.get("notes"), list) else []
    for note in local_notes:
        if isinstance(note, str) and note.strip():
            notes.append(_sanitize(note, 400))
    return _dedupe_sorted(notes)


def _resolve_candidate_sha(telemetry_src: InputSource, explicit: str | None) -> str | None:
    if isinstance(explicit, str) and _SHA40_RE.match(explicit):
        return explicit
    if telemetry_src.valid and isinstance(telemetry_src.data, dict):
        filters = telemetry_src.data.get("filters")
        if isinstance(filters, dict):
            sha = filters.get("candidate_sha")
            if isinstance(sha, str) and _SHA40_RE.match(sha):
                return sha
    return None


# ---------------------------------------------------------------------------
# service connectivity view block (V7-A01)
# ---------------------------------------------------------------------------


def _service_topology_module():
    """Import tools.service_topology from the console's repository root (read-only)."""
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from tools import service_topology

    return service_topology


def _doc_source_facts(doc: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    sources = doc.get("sources") if isinstance(doc.get("sources"), list) else []
    repo_refs: list[str] = []
    digests: list[str] = []
    evidence_refs: list[str] = []
    for source in sources:
        if not isinstance(source, dict):
            continue
        ref = source.get("ref")
        if isinstance(ref, str) and ref:
            evidence_refs.append(ref)
            if (
                source.get("status") == "PRESENT"
                and not ref.startswith("EVIDENCE_INDEX:")
                and "*" not in ref
                and ":" not in ref
            ):
                repo_refs.append(ref)
        digest = source.get("sha256")
        if isinstance(digest, str) and _SHA256_RE.match(digest):
            digests.append(digest)
    return _dedupe_sorted(repo_refs), _dedupe_sorted(digests), _dedupe_sorted(evidence_refs)


def _drilldown_source_refs(doc: dict[str, Any]) -> list[dict[str, Any]]:
    sources = doc.get("sources") if isinstance(doc.get("sources"), list) else []
    refs: list[dict[str, Any]] = []
    for source in sources:
        if not isinstance(source, dict) or source.get("status") != "PRESENT":
            continue
        ref = source.get("ref")
        if not isinstance(ref, str) or not ref or ref.startswith("EVIDENCE_INDEX:") or "*" in ref or ":" in ref:
            continue
        refs.append(
            {
                "kind": "source_file",
                "ref": ref,
                "path": ref,
                "label": f"Derived source ({source.get('kind') or 'file'})",
                "status": "PRESENT",
            }
        )
        if len(refs) >= 6:
            break
    for ref in ("docs/operations/RUNTIME_REGISTRY.md", "architecture/module-boundaries.json", "contracts/service-connectivity.schema.json"):
        if all(item.get("ref") != ref for item in refs):
            # schema/config source reference; only attach a path when the document saw it present.
            if any(isinstance(s, dict) and s.get("ref") == ref and s.get("status") == "PRESENT" for s in sources):
                refs.append({"kind": "source_file", "ref": ref, "path": ref, "label": "Service connectivity source", "status": "PRESENT"})
    return refs


def _row_provenance(
    ctx: _Ctx,
    *,
    observed_at: str | None,
    source_sha: str,
    candidate_match: bool | None,
    evidence_refs: list[str],
    source_paths: list[str],
    digests: list[str],
    stale_reason: str | None,
) -> dict[str, Any]:
    fresh = _local_freshness(
        observed_at,
        ctx.as_of,
        ctx.max_age_seconds,
        candidate_match=candidate_match,
        reason=stale_reason,
    )
    return _provenance(
        source_ids=[ctx.telemetry_src.source_id or f"{LOCAL_SOURCE_PREFIX}:services", "tools.service_topology"],
        source_paths=source_paths,
        evidence_refs=evidence_refs,
        source_shas=[source_sha if _SHA40_RE.match(source_sha or "") else "UNKNOWN"],
        candidate_shas=[ctx.candidate_sha or "UNKNOWN"],
        observed_at=observed_at,
        freshness=fresh,
        content_digests=digests,
        candidate_match=candidate_match,
        stale=fresh.get("status") == "STALE",
    )


def _build_services(ctx: _Ctx) -> dict[str, Any]:
    doc = ctx.local.get("service_connectivity") if isinstance(ctx.local, dict) else None
    if not isinstance(doc, dict):
        fresh = _empty_freshness(status="UNKNOWN", observed_at=None, max_age_seconds=ctx.max_age_seconds, reason="service connectivity not collected")
        prov = _provenance(
            source_ids=[ctx.telemetry_src.source_id or f"{LOCAL_SOURCE_PREFIX}:services", "tools.service_topology"],
            source_paths=["docs/operations/RUNTIME_REGISTRY.md"],
            evidence_refs=["docs/operations/RUNTIME_REGISTRY.md#services-and-endpoints", "contracts/service-connectivity.schema.json"],
            source_shas=[ctx.candidate_sha or "UNKNOWN"],
            candidate_shas=[ctx.candidate_sha or "UNKNOWN"],
            observed_at=None,
            freshness=fresh,
            content_digests=[],
            candidate_match=None,
            stale=False,
        )
        dd_refs = [
            {"kind": "source_file", "ref": "docs/operations/RUNTIME_REGISTRY.md", "path": "docs/operations/RUNTIME_REGISTRY.md", "label": "Runtime Registry", "status": "REFERENCED"},
            {"kind": "contract", "ref": "service-connectivity", "contract_id": "alphadev.service-connectivity/1", "label": "Service connectivity contract", "status": "DEFINED"},
        ]
        # Do not expose missing repo paths as source links; keep only contract ref without path.
        dd_refs = [dd_refs[1]]
        dd = _drilldown("Service connectivity not supplied to this console view (run collect-local or provide --service-connectivity).", dd_refs)
        reason = "Service connectivity data not collected/supplied; counts and statuses remain NOT_RUN, never zero/PASS."
        missing_measurement = _measurement(
            "service_connectivity_services",
            "Services observed",
            None,
            "services",
            "NOT_RUN",
            prov,
            dd,
            [reason],
            display="NOT_RUN",
        )
        return {
            "state": "NOT_RUN",
            "dataset_schema": SERVICE_CONNECTIVITY_SCHEMA,
            "observed_at": None,
            "service_count": None,
            "required_service_count": None,
            "link_count": None,
            "required_link_count": None,
            "measurements": [missing_measurement],
            "services": [],
            "links": [],
            "provenance": prov,
            "drilldown": dd,
            "notes": [reason],
        }

    validation_errors: list[str] = []
    if doc.get("schema") != SERVICE_CONNECTIVITY_SCHEMA:
        validation_errors.append(f"Unsupported service connectivity schema {doc.get('schema')!r}; expected {SERVICE_CONNECTIVITY_SCHEMA!r}.")
    else:
        try:
            validation_errors = _service_topology_module().validate_service_connectivity(doc)
        except Exception as exc:  # pragma: no cover - defensive
            validation_errors = [_sanitize(f"service connectivity validation failed: {exc}", 240)]

    observed_at = _normalize_ts(doc.get("observed_at"))
    repo_refs, doc_digests, all_source_refs = _doc_source_facts(doc)
    base_dd_refs = _drilldown_source_refs(doc)
    safe_source_paths = repo_refs or ["docs/operations/RUNTIME_REGISTRY.md"]
    doc_candidate_sha = _sha_or_unknown(doc.get("candidate_sha"))
    doc_candidate_match = doc_candidate_sha == ctx.candidate_sha if doc_candidate_sha != "UNKNOWN" and ctx.candidate_sha else None
    doc_stale_reason = "service connectivity evidence snapshot is older/different from current candidate" if doc_candidate_match is False else None

    service_rows: list[dict[str, Any]] = []
    link_rows: list[dict[str, Any]] = []
    raw_services = [s for s in (doc.get("services") or []) if isinstance(s, dict)]
    for service in sorted(raw_services, key=lambda item: str(item.get("id") or "")):
        sid = str(service.get("id") or "UNKNOWN")
        service_prov = service.get("provenance") if isinstance(service.get("provenance"), dict) else {}
        git_sha = _sha_or_unknown(service.get("git_sha"))
        bound_candidate_match = service_prov.get("candidate_match")
        candidate_match = bound_candidate_match if isinstance(bound_candidate_match, bool) else None
        source_sha = git_sha if git_sha != "UNKNOWN" else _sha_or_unknown(service_prov.get("bound_sha"))
        runtime_info = service.get("runtime") if isinstance(service.get("runtime"), dict) else {}
        qualification = service.get("qualification") if isinstance(service.get("qualification"), dict) else {}
        performance = service.get("performance") if isinstance(service.get("performance"), dict) else {}
        dependencies = [d for d in (service.get("dependencies") or []) if isinstance(d, dict)]
        readiness = runtime_info.get("readiness") if isinstance(runtime_info.get("readiness"), str) else "UNKNOWN"
        required_dep_blocked = any(
            d.get("required") is True and d.get("connectivity") in ("BLOCKED", "FAIL") for d in dependencies
        )
        required_dep_partial = any(
            d.get("required") is True and d.get("connectivity") in ("PARTIAL", "NOT_RUN", "UNKNOWN") for d in dependencies
        )
        if readiness == "BLOCKED" or required_dep_blocked:
            overall = "BLOCKED"
        elif readiness in ("DEGRADED", "UNKNOWN", "NOT_RUN") or required_dep_partial:
            overall = "PARTIAL"
        else:
            overall = "OK"
        evidence_refs = _dedupe_sorted([str(x) for x in (service.get("evidence_refs") or []) if isinstance(x, str)])
        source_refs = _dedupe_sorted([str(x) for x in (service.get("source_refs") or []) if isinstance(x, str)])
        observed = _normalize_ts(service_prov.get("observed_at")) or observed_at
        prov = _row_provenance(
            ctx,
            observed_at=observed,
            source_sha=source_sha,
            candidate_match=candidate_match,
            evidence_refs=evidence_refs + source_refs,
            source_paths=safe_source_paths,
            digests=doc_digests,
            stale_reason=service_prov.get("reason") if isinstance(service_prov.get("reason"), str) else doc_stale_reason,
        )
        dd_refs: list[dict[str, Any]] = [{"kind": "record", "ref": f"service:{sid}", "label": f"{service.get('name') or sid}", "status": overall}]
        dd_refs.extend(base_dd_refs[:3])
        for ev in evidence_refs[:6]:
            dd_refs.append({"kind": "evidence", "ref": ev, "evidence_ref": ev, "status": "REFERENCED"})
        summary = (
            f"Service {sid} ({service.get('component') or 'UNKNOWN'}): required={service.get('required')}, "
            f"runtime readiness={readiness}, health={runtime_info.get('health') or 'UNKNOWN'}, "
            f"qualification static={qualification.get('static') or 'UNKNOWN'} local={qualification.get('local_integration') or 'UNKNOWN'} "
            f"live={qualification.get('live_integration') or 'UNKNOWN'} e2e={qualification.get('end_to_end') or 'UNKNOWN'}."
        )
        notes: list[str] = [str(n) for n in (service.get("notes") or []) if isinstance(n, str)]
        if prov.get("freshness", {}).get("status") == "STALE":
            notes.append("Service provenance is STALE/wrong-SHA relative to current candidate; original statuses are preserved but not current-HEAD credit.")
        if not any(k in performance for k in ("latency_p50_ms", "latency_p95_ms", "error_rate", "recovery_time_ms")):
            notes.append("Performance metrics not supplied; latency/error/recovery remain null/UNKNOWN.")
        service_rows.append(
            {
                "id": f"service:{sid}",
                "kind": "service",
                "status": overall,
                "service_id": sid,
                "name": str(service.get("name") or sid),
                "description": service.get("description"),
                "component": str(service.get("component") or "UNKNOWN"),
                "required": service.get("required") is True,
                "repository_ref": service.get("repository_ref"),
                "git_sha": git_sha,
                "artifact_digest": service.get("artifact_digest"),
                "release_component": service.get("release_component"),
                "bounded_context": service.get("bounded_context"),
                "contracts": service.get("contracts") if isinstance(service.get("contracts"), dict) else {"provided": [], "consumed": []},
                "runtime": runtime_info,
                "performance": performance,
                "qualification": qualification,
                "dependency_count": len(dependencies),
                "required_dependency_count": sum(1 for d in dependencies if d.get("required") is True),
                "dependencies": dependencies,
                "evidence_refs": evidence_refs,
                "source_refs": source_refs,
                "provenance": prov,
                "drilldown": _drilldown(summary, dd_refs),
                "notes": _dedupe_sorted(notes),
            }
        )

        for dep in dependencies:
            target = str(dep.get("service_id") or "UNKNOWN")
            connectivity = str(dep.get("connectivity") or "UNKNOWN")
            verification = dep.get("verification") if isinstance(dep.get("verification"), dict) else {}
            dep_evidence = _dedupe_sorted(
                [str(x) for x in ([dep.get("evidence_ref")] + list(dep.get("evidence_refs") or [])) if isinstance(x, str) and x]
            )
            dep_prov = _provenance(
                source_ids=[ctx.telemetry_src.source_id or f"{LOCAL_SOURCE_PREFIX}:services", "tools.service_topology"],
                source_paths=safe_source_paths,
                evidence_refs=dep_evidence,
                source_shas=[source_sha],
                candidate_shas=[ctx.candidate_sha or "UNKNOWN"],
                observed_at=_normalize_ts(dep.get("observed_at")) or observed,
                freshness=_local_freshness(
                    _normalize_ts(dep.get("observed_at")) or observed,
                    ctx.as_of,
                    ctx.max_age_seconds,
                    candidate_match=candidate_match,
                ),
                content_digests=doc_digests,
                candidate_match=candidate_match,
                stale=False,
            )
            dep_dd_refs: list[dict[str, Any]] = [
                {"kind": "record", "ref": f"service_link:{sid}->{target}", "label": f"{sid} -> {target}", "status": connectivity}
            ]
            dep_dd_refs.extend(base_dd_refs[:2])
            for ev in dep_evidence[:6]:
                dep_dd_refs.append({"kind": "evidence", "ref": ev, "evidence_ref": ev, "status": "REFERENCED"})
            if isinstance(verification.get("ref"), str) and verification.get("ref"):
                dep_dd_refs.append({"kind": "rule", "ref": verification["ref"], "rule": "local_test", "label": "Executable link check", "status": verification.get("status")})
            link_reason = str(dep.get("reason") or verification.get("reason") or "No reason recorded.")
            link_rows.append(
                {
                    "id": f"link:{sid}->{target}",
                    "kind": "service_link",
                    "status": connectivity,
                    "service_id": sid,
                    "dependency_service_id": target,
                    "required": dep.get("required") is True,
                    "link_kind": dep.get("kind") or "operational",
                    "connectivity": connectivity,
                    "evidence_ref": dep.get("evidence_ref") or "",
                    "evidence_refs": dep_evidence,
                    "observed_at": _normalize_ts(dep.get("observed_at")),
                    "reason": link_reason,
                    "owner": dep.get("owner"),
                    "verification": verification,
                    "provenance": dep_prov,
                    "drilldown": _drilldown(
                        f"Link {sid} -> {target} ({dep.get('kind') or 'operational'}, required={dep.get('required')}): connectivity={connectivity}; {link_reason}",
                        dep_dd_refs,
                    ),
                    "notes": [f"Verification {verification.get('kind') or 'none'}: {verification.get('ref') or 'no executable ref'}; status={verification.get('status') or 'UNKNOWN'}."],
                }
            )

    # Dataset-level provenance and summary measurements.
    doc_prov = _row_provenance(
        ctx,
        observed_at=observed_at,
        source_sha=doc_candidate_sha,
        candidate_match=doc_candidate_match,
        evidence_refs=all_source_refs,
        source_paths=safe_source_paths,
        digests=doc_digests,
        stale_reason=doc_stale_reason,
    )
    base_dd = _drilldown(
        f"Service connectivity document derived at {observed_at or 'UNKNOWN'}; {len(service_rows)} service(s), {len(link_rows)} dependency link(s).",
        ([{"kind": "record", "ref": "service-connectivity:document", "label": "Derived service connectivity", "status": "INVALID" if validation_errors else "PRESENT"}] + base_dd_refs)[:8],
    )
    counts = {
        "services_total": len(service_rows),
        "required_services_total": sum(1 for row in service_rows if row.get("required") is True),
        "links_total": len(link_rows),
        "required_links_total": sum(1 for row in link_rows if row.get("required") is True),
    }
    connectivity_counts = {status: 0 for status in ("PASS", "PARTIAL", "BLOCKED", "NOT_RUN", "UNKNOWN", "FAIL")}
    for link in link_rows:
        value = str(link.get("connectivity") or "UNKNOWN")
        if value in connectivity_counts:
            connectivity_counts[value] += 1
    readiness_counts = {status: 0 for status in ("READY", "DEGRADED", "BLOCKED", "UNKNOWN", "NOT_RUN")}
    for row in service_rows:
        value = str(row.get("runtime", {}).get("readiness") or "UNKNOWN")
        if value in readiness_counts:
            readiness_counts[value] += 1
    e2e_pass = sum(1 for row in service_rows if row.get("qualification", {}).get("end_to_end") == "PASS")
    measurements: list[dict[str, Any]] = []

    def add_count(mid: str, label: str, value: int, unit: str, note: str | None = None) -> None:
        measurements.append(
            _measurement(
                mid,
                label,
                value,
                unit,
                "VALUE",
                doc_prov,
                base_dd,
                [note] if note else [],
                display=f"{value} {unit}",
            )
        )

    add_count("service_connectivity_services", "Services observed", counts["services_total"], "services")
    add_count("service_connectivity_required_services", "Required services", counts["required_services_total"], "services")
    add_count("service_connectivity_links", "Dependency links", counts["links_total"], "links")
    add_count("service_connectivity_required_links", "Required dependency links", counts["required_links_total"], "links")
    for status in ("PASS", "PARTIAL", "BLOCKED", "NOT_RUN", "UNKNOWN", "FAIL"):
        add_count(
            f"service_connectivity_links_{status.lower()}",
            f"Links {status}",
            connectivity_counts[status],
            "links",
            "PASS is scoped to cited local/release pin or read-only probe evidence; not live E2E.",
        )
    for status in ("READY", "DEGRADED", "BLOCKED", "UNKNOWN", "NOT_RUN"):
        add_count(f"service_connectivity_services_{status.lower()}", f"Services {status}", readiness_counts[status], "services")
    add_count(
        "service_connectivity_end_to_end_pass",
        "Services end-to-end PASS",
        e2e_pass,
        "services",
        "No service is claimed end-to-end PASS from local evidence unless explicitly recorded; zero here means no e2e PASS recorded.",
    )

    if validation_errors:
        state = "INVALID"
    elif not service_rows:
        state = "UNKNOWN"
    else:
        required_service_bad = any(
            row.get("required") is True and row.get("runtime", {}).get("readiness") not in ("READY", "DEGRADED")
            for row in service_rows
        )
        required_link_bad = any(
            link.get("required") is True and link.get("connectivity") not in ("PASS", "PARTIAL") for link in link_rows
        )
        all_stale = bool(service_rows) and all(
            (row.get("provenance") or {}).get("freshness", {}).get("status") == "STALE" for row in service_rows
        )
        if required_service_bad or required_link_bad:
            state = "PARTIAL"
        elif all_stale:
            state = "STALE"
        elif all(
            row.get("required") is not True or row.get("runtime", {}).get("readiness") == "READY"
            for row in service_rows
        ) and all(link.get("connectivity") == "PASS" for link in link_rows if link.get("required") is True):
            state = "OK"
        else:
            state = "PARTIAL"

    notes = [
        "Service connectivity records are derived read-only from Runtime Registry, architecture ownership, contracts, release evidence and sanitized evidence receipts; no manual duplicate registry and no live API/DB/Railway/Temporal calls were performed by this view.",
        "Dependency PASS is scoped to cited local contract/release pin or local read-only probe evidence; live end-to-end runtime remains NOT_RUN/BLOCKED where recorded.",
        "Performance metrics stay null where no real latency/error/recovery measurement exists; UNKNOWN/NOT_RUN are never displayed as zero or PASS.",
        "Stale/wrong-SHA service/link rows preserve original statuses in notes but carry STALE freshness and candidate_match=false (not current-HEAD credit).",
    ]
    for note in doc.get("notes") or []:
        if isinstance(note, str) and note.strip():
            notes.append(_sanitize(note, 400))
    if validation_errors:
        notes.append("Service connectivity validation errors: " + "; ".join(validation_errors[:6]))
        state = "INVALID"
    return {
        "state": state,
        "dataset_schema": str(doc.get("schema") or SERVICE_CONNECTIVITY_SCHEMA),
        "observed_at": observed_at,
        "service_count": counts["services_total"],
        "required_service_count": counts["required_services_total"],
        "link_count": counts["links_total"],
        "required_link_count": counts["required_links_total"],
        "measurements": measurements,
        "services": service_rows,
        "links": link_rows,
        "provenance": doc_prov,
        "drilldown": base_dd,
        "notes": _dedupe_sorted(notes),
    }


def _execution_run_row(run: dict[str, Any], node_id: str) -> dict[str, Any]:
    elapsed = run.get("elapsed_seconds")
    return {
        "run_id": str(run.get("run_id") or "UNKNOWN")[:80],
        "task_id": str(run.get("task_id") or "UNKNOWN")[:80],
        "node_id": str(run.get("node_id") or node_id or "UNKNOWN")[:64],
        "agent_id": str(run.get("agent_id") or "UNKNOWN")[:80],
        "role_id": str(run.get("role_id") or "UNKNOWN")[:80],
        "parent_task_id": str(run.get("parent_task_id") or "UNKNOWN")[:80],
        "session_id": str(run.get("session_id") or "UNKNOWN")[:200],
        "source_sha": str(run.get("source_sha") or "UNKNOWN")[:80],
        "status": str(run.get("status") or "UNKNOWN")[:40],
        "branch": str(run.get("branch") or "UNKNOWN")[:160],
        "worktree": str(run.get("worktree") or "UNKNOWN")[:500],
        "heartbeat_at": _normalize_ts(run.get("heartbeat_at")),
        "elapsed_seconds": elapsed if isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool) else None,
        "commit_sha": str(run.get("commit_sha") or "UNKNOWN")[:80],
        "log_path": str(run.get("log_path") or "UNKNOWN")[:500],
        "runner": str(run.get("runner") or "UNKNOWN")[:40],
        "exit_code": run.get("exit_code") if isinstance(run.get("exit_code"), int) and not isinstance(run.get("exit_code"), bool) else None,
        "error": str(run.get("error") or "")[:400],
        "queued_at": _normalize_ts(run.get("queued_at")),
        "started_at": _normalize_ts(run.get("started_at")),
        "finished_at": _normalize_ts(run.get("finished_at")),
        "delegation_depth": run.get("delegation_depth") if isinstance(run.get("delegation_depth"), int) and not isinstance(run.get("delegation_depth"), bool) else None,
    }


def _build_execution_nodes(ctx: _Ctx) -> dict[str, Any] | None:
    doc = getattr(ctx, "execution_nodes_doc", None)
    if doc is None:
        return None
    observed = _normalize_ts(doc.get("observed_at")) if isinstance(doc, dict) else None
    freshness = _compute_freshness(observed, ctx.as_of, ctx.max_age_seconds)
    source_sha = doc.get("source_sha") if isinstance(doc, dict) else None
    source_sha = source_sha if isinstance(source_sha, str) and _SHA40_RE.match(source_sha) else "UNKNOWN"
    path = getattr(ctx, "execution_nodes_path", None)
    digest = getattr(ctx, "execution_nodes_digest", None)
    digest = digest if isinstance(digest, str) and _SHA256_RE.match(digest) else None
    valid = isinstance(doc, dict) and doc.get("schema") == "alphadev.execution-nodes/1"
    notes: list[str] = []
    nodes_out: list[dict[str, Any]] = []
    runs_out: list[dict[str, Any]] = []
    if valid:
        for raw in doc.get("nodes") or []:
            if not isinstance(raw, dict):
                continue
            resources = raw.get("resources") if isinstance(raw.get("resources"), dict) else {}
            auth = raw.get("auth") if isinstance(raw.get("auth"), dict) else {}
            node = {
                "node_id": str(raw.get("node_id") or "UNKNOWN")[:64],
                "node_label": str(raw.get("node_label") or raw.get("node_id") or "UNKNOWN")[:120],
                "placement": str(raw.get("placement") or "UNKNOWN")[:40],
                "availability": str(raw.get("availability") or "UNKNOWN")[:40],
                "ssh_reachable": raw.get("ssh_reachable") if isinstance(raw.get("ssh_reachable"), bool) else None,
                "worker_ready": raw.get("worker_ready") if isinstance(raw.get("worker_ready"), bool) else None,
                "direct_executor_ready": bool(raw.get("direct_executor_ready")),
                "resources": {
                    "architecture": str(resources.get("architecture") or "UNKNOWN")[:40],
                    "cpu_cores": resources.get("cpu_cores") if isinstance(resources.get("cpu_cores"), int) and not isinstance(resources.get("cpu_cores"), bool) else None,
                    "memory_bytes": resources.get("memory_bytes") if isinstance(resources.get("memory_bytes"), int) and not isinstance(resources.get("memory_bytes"), bool) else None,
                    "memory_available_bytes": resources.get("memory_available_bytes") if isinstance(resources.get("memory_available_bytes"), int) and not isinstance(resources.get("memory_available_bytes"), bool) else None,
                    "storage_available_bytes": resources.get("storage_available_bytes") if isinstance(resources.get("storage_available_bytes"), int) and not isinstance(resources.get("storage_available_bytes"), bool) else None,
                    "load1": resources.get("load1") if isinstance(resources.get("load1"), (int, float)) and not isinstance(resources.get("load1"), bool) else None,
                    "capacity_status": str(resources.get("capacity_status") or "UNKNOWN")[:40],
                },
                "last_heartbeat_at": _normalize_ts(raw.get("last_heartbeat_at")),
                "auth": {
                    "codex": str((auth.get("codex") or {}).get("status") or "UNKNOWN")[:40] if isinstance(auth.get("codex"), dict) else "UNKNOWN",
                    "opencode": str((auth.get("opencode") or {}).get("status") or "UNKNOWN")[:40] if isinstance(auth.get("opencode"), dict) else "UNKNOWN",
                },
                "active_run_count": len([r for r in (raw.get("active_runs") or []) if isinstance(r, dict)]),
                "recent_run_count": len([r for r in (raw.get("recent_runs") or []) if isinstance(r, dict)]),
                "notes": [str(n)[:400] for n in (raw.get("notes") or []) if isinstance(n, str)][:8],
            }
            nodes_out.append(node)
            for run in list(raw.get("active_runs") or []):
                if not isinstance(run, dict):
                    continue
                item = _execution_run_row(run, node["node_id"])
                runs_out.append(item)
        recent_runs = []
        for raw in doc.get("nodes") or []:
            if not isinstance(raw, dict):
                continue
            for run in list(raw.get("recent_runs") or []):
                if isinstance(run, dict):
                    recent_runs.append(_execution_run_row(run, str(raw.get("node_id") or "UNKNOWN")))
        recent_runs.sort(key=lambda r: str(r.get("finished_at") or r.get("heartbeat_at") or ""), reverse=True)
        recent_runs = recent_runs[:40]
    else:
        recent_runs = []
    state = "INVALID" if not valid else ("UNKNOWN" if observed is None else "PARTIAL" if not nodes_out else ("OK" if freshness.get("status") == "CURRENT" else freshness.get("status", "UNKNOWN")))
    if freshness.get("status") == "STALE" and state == "OK":
        state = "STALE"
    qualification = doc.get("qualification") if isinstance(doc, dict) and isinstance(doc.get("qualification"), dict) else {}
    notes.append("Execution nodes are observed through the authorized node adapter; SSH reachability, worker readiness and machine availability are separate fields.")
    notes.append("Active runs come from node run-state records, not inferred from tmux sessions alone; UNKNOWN is not zero.")
    notes.append("Local capacity is not inferred from host hardware; capacity_status records NOT_MEASURED where applicable.")
    prov = _provenance(
        source_ids=[f"local-collect:execution-nodes:{path}"] if path else ["local-collect:execution-nodes"],
        source_paths=[path] if isinstance(path, str) and path else [],
        evidence_refs=[path] if isinstance(path, str) and path else [],
        source_shas=[source_sha, ctx.candidate_sha or "UNKNOWN"],
        candidate_shas=[ctx.candidate_sha or "UNKNOWN"],
        observed_at=observed,
        freshness=freshness,
        content_digests=[digest] if digest else [],
        candidate_match=True if source_sha == ctx.candidate_sha and source_sha != "UNKNOWN" else None,
    )
    refs = [{"kind": "source_file", "ref": path or "execution-nodes.json", "label": "Execution nodes snapshot", "status": "PRESENT" if valid else "INVALID"}]
    return {
        "state": state,
        "observed_at": observed,
        "nodes": nodes_out,
        "active_runs": runs_out[:200],
        "recent_runs": recent_runs,
        "qualification": {k: (v if isinstance(v, (bool, str, int, float)) or v is None else str(v)) for k, v in qualification.items()},
        "provenance": prov,
        "drilldown": _drilldown(f"Execution-node snapshot: {len(nodes_out)} node(s), {len(runs_out)} active run(s)", refs),
        "notes": notes,
    }


def _assemble_view_model(
    *,
    telemetry_src: InputSource,
    analytics_src: InputSource,
    coverage_srcs: list[InputSource],
    quality_srcs: list[InputSource],
    as_of: str | None,
    max_age_seconds: int | None,
    dataset_label: str | None,
    candidate_sha: str | None = None,
    local: dict[str, Any] | None = None,
    execution_nodes_doc: dict[str, Any] | None = None,
    execution_nodes_path: str | None = None,
    execution_nodes_digest: str | None = None,
) -> dict[str, Any]:
    explicit_as_of = _normalize_ts(as_of)
    observed_candidates: list[str] = []
    for src in [telemetry_src, analytics_src, *coverage_srcs, *quality_srcs]:
        if src.valid and src.observed_at:
            observed_candidates.append(src.observed_at)
    if explicit_as_of is not None:
        final_as_of = explicit_as_of
    elif telemetry_src.valid and _normalize_ts((telemetry_src.data or {}).get("as_of")):
        final_as_of = _normalize_ts((telemetry_src.data or {}).get("as_of"))
    elif observed_candidates:
        final_as_of = max(observed_candidates)
    else:
        final_as_of = None
    if max_age_seconds is not None:
        final_max_age = max(0, int(max_age_seconds))
    elif telemetry_src.valid and isinstance((telemetry_src.data or {}).get("filters"), dict):
        raw_max = (telemetry_src.data or {})["filters"].get("max_age_seconds")
        final_max_age = raw_max if isinstance(raw_max, int) and not isinstance(raw_max, bool) and raw_max >= 0 else DEFAULT_MAX_AGE_SECONDS
    else:
        final_max_age = DEFAULT_MAX_AGE_SECONDS
    ctx = _Ctx(
        telemetry_src,
        analytics_src,
        coverage_srcs,
        quality_srcs,
        as_of=final_as_of,
        max_age_seconds=final_max_age,
        dataset_label=_text_or_none(dataset_label, 200) if dataset_label is not None else None,
        candidate_sha=_resolve_candidate_sha(telemetry_src, candidate_sha),
        local=local,
    )
    ctx.execution_nodes_doc = execution_nodes_doc if isinstance(execution_nodes_doc, dict) else None
    ctx.execution_nodes_path = execution_nodes_path if isinstance(execution_nodes_path, str) else None
    ctx.execution_nodes_digest = execution_nodes_digest if isinstance(execution_nodes_digest, str) else None
    for src in ctx.all_sources:
        _finalize_source_freshness(ctx, src)
    # Blocks.
    quality = _build_quality(ctx)
    coverage = _build_coverage(ctx)
    gate_rows, gate_measurements, gate_prov, gate_dd = _build_gates(ctx)
    overview, overview_metrics, overview_prov, overview_dd = _build_overview(
        ctx, quality, coverage, gate_rows, gate_measurements, gate_prov, gate_dd
    )
    code = _build_code(ctx, overview["governance"], coverage)
    agents = _build_agents(ctx)
    models = _build_models(ctx, quality)
    services = _build_services(ctx)
    execution_nodes = _build_execution_nodes(ctx)
    filters = _build_filters(ctx)
    # Navigation states.
    navigation = [
        {"id": "overview", "label": "Overview", "state": overview["state"]},
        {"id": "code", "label": "Code", "state": code["state"]},
        {"id": "agents", "label": "Agents", "state": agents["state"]},
        {"id": "models", "label": "Models", "state": models["state"]},
    ]
    screen_states = [item["state"] for item in navigation]
    if all(s == "DISCONNECTED" for s in screen_states):
        top_state = "DISCONNECTED"
    elif all(s == "OK" for s in screen_states):
        top_state = "OK"
    elif any(s == "OK" for s in screen_states) and all(s in ("OK", "PARTIAL") for s in screen_states):
        top_state = "OK"
    elif any(s in ("OK", "PARTIAL", "STALE") for s in screen_states):
        top_state = "PARTIAL"
    elif any(s == "STALE" for s in screen_states):
        top_state = "STALE"
    elif any(s == "INVALID" for s in screen_states):
        top_state = "INVALID"
    elif all(s == "NOT_RUN" for s in screen_states):
        top_state = "NOT_RUN"
    else:
        top_state = "UNKNOWN"
    connection = {
        "status": "DISCONNECTED",
        "mode": "READ_ONLY_SNAPSHOT",
        "detail": "Static read-only snapshot view model; no live X-Plan, GitLab, GitHub, Railway or provider connections are opened by this console.",
    }
    view_model = {
        "schema": SCHEMA,
        "dataset_label": ctx.dataset_label,
        "as_of": final_as_of,
        "state": top_state,
        "connection": connection,
        "filters": filters,
        "sources": [src.public_row() for src in ctx.all_sources],
        "navigation": navigation,
        "quality": quality,
        "overview": overview,
        "code": code,
        "agents": agents,
        "models": models,
        "services": services,
        "notes": _build_notes(ctx, quality["state"]),
    }
    if execution_nodes is not None:
        view_model["execution_nodes"] = execution_nodes
    _demote_stale_measurements(view_model)
    return view_model


def build_view_model(
    *,
    telemetry_path: str | Path | None = None,
    analytics_path: str | Path | None = None,
    coverage_receipt_paths: list[str] | None = None,
    quality_receipt_paths: list[str] | None = None,
    as_of: str | None = None,
    max_age_seconds: int | None = None,
    dataset_label: str | None = None,
    candidate_sha: str | None = None,
    local: dict[str, Any] | None = None,
    execution_nodes_path: str | Path | None = None,
) -> dict[str, Any]:
    telemetry_src = _load_input("governance_telemetry", telemetry_path)
    analytics_src = _load_input("analytics_snapshot", analytics_path)
    coverage_srcs = [_load_input("coverage_receipt", p) for p in _collect_paths(coverage_receipt_paths)]
    if not coverage_srcs:
        coverage_srcs = [_load_input("coverage_receipt", None)]
    quality_srcs = [_load_input("quality_receipt", p) for p in _collect_paths(quality_receipt_paths)]
    if not quality_srcs:
        quality_srcs = [_load_input("quality_receipt", None)]
    exec_doc = None
    exec_digest = None
    exec_path_str = None
    if execution_nodes_path:
        exec_path = Path(execution_nodes_path).expanduser()
        exec_path_str = str(exec_path)
        if exec_path.is_file():
            data, digest, err = _read_json_bounded(exec_path)
            if err is None and isinstance(data, dict):
                exec_doc = data
                exec_digest = digest
    return _assemble_view_model(
        telemetry_src=telemetry_src,
        analytics_src=analytics_src,
        coverage_srcs=coverage_srcs,
        quality_srcs=quality_srcs,
        as_of=as_of,
        max_age_seconds=max_age_seconds,
        dataset_label=dataset_label,
        candidate_sha=candidate_sha,
        local=local,
        execution_nodes_doc=exec_doc,
        execution_nodes_path=exec_path_str,
        execution_nodes_digest=exec_digest,
    )


_MEASUREMENT_KEYS = {
    "id",
    "label",
    "value",
    "unit",
    "status",
    "display",
    "provenance",
    "drilldown",
    "notes",
}


def _demote_stale_measurements(node: Any) -> None:
    """Post-pass: measurements backed only by STALE evidence are marked STALE.

    The original verification status is preserved in notes; values are not deleted
    but can no longer masquerade as current VALUE/PASS/FAIL evidence.
    """
    if isinstance(node, dict):
        if set(node.keys()) == _MEASUREMENT_KEYS:
            prov = node.get("provenance") if isinstance(node.get("provenance"), dict) else {}
            fresh = prov.get("freshness") if isinstance(prov.get("freshness"), dict) else {}
            status = node.get("status")
            if fresh.get("status") == "STALE" and status in ("VALUE", "PASS", "FAIL", "PARTIAL"):
                node["status"] = "STALE"
                display = str(node.get("display") or "")
                if "STALE" not in display:
                    node["display"] = f"{display} (STALE)"
                note = f"Original status {status} preserved; evidence freshness is STALE (not current)."
                notes = node.get("notes") if isinstance(node.get("notes"), list) else []
                if note not in notes:
                    node["notes"] = sorted(set(notes + [note]))
            return
        for value in node.values():
            _demote_stale_measurements(value)
    elif isinstance(node, list):
        for item in node:
            _demote_stale_measurements(item)


def validate_view_model(model: Any) -> list[str]:
    """Minimal structural validation for view models (no external jsonschema dependency)."""
    errors: list[str] = []
    if not isinstance(model, dict):
        return ["view model must be a JSON object"]
    if model.get("schema") != SCHEMA:
        errors.append(f"schema must be {SCHEMA!r}")
    for key in (
        "schema",
        "dataset_label",
        "as_of",
        "state",
        "connection",
        "filters",
        "sources",
        "navigation",
        "quality",
        "overview",
        "code",
        "agents",
        "models",
        "services",
        "notes",
    ):
        if key not in model:
            errors.append(f"missing top-level field {key}")
    if model.get("state") not in SCREEN_STATES:
        errors.append(f"invalid top-level state {model.get('state')!r}")
    connection = model.get("connection")
    if not isinstance(connection, dict) or connection.get("status") != "DISCONNECTED":
        errors.append("connection.status must be DISCONNECTED (read-only snapshot)")
    if not isinstance(model.get("sources"), list):
        errors.append("sources must be an array")
    nav = model.get("navigation")
    if not isinstance(nav, list) or [n.get("id") for n in nav if isinstance(n, dict)] != [s[0] for s in SCREENS]:
        errors.append("navigation must list overview, code, agents, models in order")
    else:
        for item in nav:
            if item.get("state") not in SCREEN_STATES:
                errors.append(f"invalid navigation state for {item.get('id')}")
    for key in ("quality", "overview", "code", "agents", "models", "services"):
        block = model.get(key)
        if not isinstance(block, dict):
            errors.append(f"{key} must be an object")
        elif block.get("state") not in SCREEN_STATES:
            errors.append(f"{key}.state invalid")
    return errors


def _json_bytes(model: dict[str, Any]) -> bytes:
    return (json.dumps(model, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


# ---------------------------------------------------------------------------
# read-only HTTP server (loopback only, static asset allowlist)
# ---------------------------------------------------------------------------


STATIC_ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
}


def _collect_source_allowlist(view_model: dict[str, Any], repo_root: Path | None) -> dict[str, Path]:
    if repo_root is None:
        return {}
    try:
        repo = repo_root.expanduser().resolve()
    except OSError:
        return {}
    if not repo.is_dir():
        return {}
    allowed: dict[str, Path] = {}
    source_kinds = {"source_file", "contract", "canon", "rule", "artifact", "evidence"}

    def consider(raw_path: Any) -> None:
        if not isinstance(raw_path, str) or not raw_path:
            return
        if raw_path.startswith(("http://", "https://", "/", "~")) or "\x00" in raw_path or "\\" in raw_path:
            return
        parts = Path(raw_path).parts
        if any(part in ("..", "") for part in parts):
            return
        try:
            resolved = (repo / raw_path).resolve()
            if repo != resolved and repo not in resolved.parents:
                return
            if not resolved.is_file():
                return
            rel = resolved.relative_to(repo).as_posix()
        except (OSError, ValueError):
            return
        if len(allowed) < 512:
            allowed[rel] = resolved

    def walk(node: Any, depth: int = 0) -> None:
        if depth > 12:
            return
        if isinstance(node, dict):
            if isinstance(node.get("kind"), str) and "ref" in node and node.get("kind") in source_kinds:
                consider(node.get("path"))
                consider(node.get("ref"))
            for value in node.values():
                walk(value, depth + 1)
        elif isinstance(node, list):
            for item in node[:200]:
                walk(item, depth + 1)

    walk(view_model)
    return allowed


class ConsoleHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    quiet = False

    def __init__(
        self,
        server_address: tuple[str, int],
        view_model: dict[str, Any],
        console_dir: Path,
        *,
        repo_root: Path | None = None,
    ) -> None:
        host = server_address[0]
        if host not in LOOPBACK_HOSTS:
            raise ValueError("AlphaDev Console serve refuses non-loopback bind addresses (use 127.0.0.1, localhost or ::1).")
        if host == "::1":
            import socket

            self.address_family = socket.AF_INET6
        self.view_model = view_model
        self.view_model_bytes = json.dumps(view_model, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.console_dir = console_dir.resolve()
        self.repo_root = repo_root.expanduser().resolve() if repo_root is not None else None
        if self.repo_root is not None and not self.repo_root.is_dir():
            raise FileNotFoundError(f"Repository root not found: {self.repo_root}")
        self.source_allowlist = _collect_source_allowlist(view_model, self.repo_root)
        self._assets: dict[str, tuple[bytes, str]] = {}
        for route, (filename, content_type) in STATIC_ASSETS.items():
            asset = self.console_dir / filename
            if not asset.is_file():
                raise FileNotFoundError(f"Console asset missing: {asset}")
            self._assets[route] = (asset.read_bytes(), content_type)
        super().__init__(server_address, ConsoleRequestHandler)


class ConsoleRequestHandler(BaseHTTPRequestHandler):
    server_version = "AlphaDevConsole/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        if not getattr(self.server, "quiet", False):
            super().log_message(format, *args)

    def _send(self, status: int, body: bytes, content_type: str, extra_headers: dict[str, str] | None = None, *, head: bool = False) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        if not head:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _not_found(self, *, head: bool = False) -> None:
        self._send(404, b"Not Found\n", "text/plain; charset=utf-8", {"Cache-Control": "no-store"}, head=head)

    def _route(self, *, head: bool = False) -> None:
        raw_target = self.path or "/"
        try:
            split = urllib.parse.urlsplit(raw_target)
        except ValueError:
            self._not_found(head=head)
            return
        raw_path = split.path
        if not raw_path.startswith("/"):
            self._not_found(head=head)
            return
        # Reject encoded traversal, encoded slashes/backslashes and null bytes before decoding.
        lowered = raw_path.lower()
        if (
            "\x00" in raw_path
            or "\\" in raw_path
            or "%00" in lowered
            or "%2e" in lowered
            or "%2f" in lowered
            or "%5c" in lowered
        ):
            self._not_found(head=head)
            return
        try:
            decoded = urllib.parse.unquote(raw_path)
        except Exception:
            self._not_found(head=head)
            return
        if ".." in decoded or "\\" in decoded or "\x00" in decoded or "//" in decoded:
            self._not_found(head=head)
            return
        path = decoded
        if path == "/api/view-model":
            extra_headers = {"Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'"}
            if self.server.repo_root is not None:
                extra_headers["X-Console-Source-Links"] = "enabled"
            self._send(
                200,
                self.server.view_model_bytes,
                "application/json; charset=utf-8",
                extra_headers,
                head=head,
            )
            return
        if path == "/api/source":
            if self.server.repo_root is None:
                self._not_found(head=head)
                return
            try:
                query = urllib.parse.parse_qs(split.query, keep_blank_values=True, strict_parsing=False)
            except ValueError:
                self._not_found(head=head)
                return
            raw_source = (query.get("path") or [None])[-1]
            if not isinstance(raw_source, str) or not raw_source:
                self._not_found(head=head)
                return
            candidate = raw_source.replace("\\", "/")
            if candidate.startswith("/") or "\x00" in candidate or any(part in ("..", "") for part in Path(candidate).parts):
                self._not_found(head=head)
                return
            allowed_path = self.server.source_allowlist.get(candidate)
            if allowed_path is None:
                self._not_found(head=head)
                return
            try:
                size = allowed_path.stat().st_size
                if size > 2 * 1024 * 1024:
                    self._send(413, b"Source file too large to display\n", "text/plain; charset=utf-8", {"Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'"}, head=head)
                    return
                source_body = allowed_path.read_bytes()
            except OSError:
                self._not_found(head=head)
                return
            self._send(
                200,
                source_body,
                "text/plain; charset=utf-8",
                {"Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'", "X-Source-Path": candidate},
                head=head,
            )
            return
        asset = self.server._assets.get(path)
        if asset is None:
            self._not_found(head=head)
            return
        body, content_type = asset
        self._send(
            200,
            body,
            content_type,
            {"Cache-Control": "no-cache", "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"},
            head=head,
        )

    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        self._route(head=False)

    def do_HEAD(self) -> None:  # noqa: N802 - stdlib naming
        self._route(head=True)

    def _method_not_allowed(self) -> None:
        # Drain a request body (if any) and close the connection to keep HTTP/1.1 framing safe.
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if 0 < length <= 65536:
            try:
                self.rfile.read(length)
            except OSError:
                pass
        self.close_connection = True
        self._send(
            405,
            b"Method Not Allowed\n",
            "text/plain; charset=utf-8",
            {"Allow": "GET, HEAD", "Cache-Control": "no-store", "Connection": "close"},
        )

    def do_POST(self) -> None:  # noqa: N802
        self._method_not_allowed()

    def do_PUT(self) -> None:  # noqa: N802
        self._method_not_allowed()

    def do_PATCH(self) -> None:  # noqa: N802
        self._method_not_allowed()

    def do_DELETE(self) -> None:  # noqa: N802
        self._method_not_allowed()

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._method_not_allowed()


def make_server(
    host: str,
    port: int,
    view_model: dict[str, Any],
    console_dir: str | Path = DEFAULT_CONSOLE_DIR,
    *,
    quiet: bool = False,
    repo_root: str | Path | None = None,
) -> ConsoleHTTPServer:
    bind_host = LOOPBACK_HOSTS.get(host)
    if bind_host is None:
        raise ValueError("AlphaDev Console serve refuses non-loopback bind addresses (use 127.0.0.1, localhost or ::1).")
    errors = validate_view_model(view_model)
    if errors:
        raise ValueError("Invalid view model: " + "; ".join(errors[:4]))
    if not isinstance(port, int) or isinstance(port, bool) or port < 0 or port > 65535:
        raise ValueError("port must be an integer between 0 and 65535")
    repo_path = Path(repo_root).expanduser() if repo_root is not None else None
    server = ConsoleHTTPServer((bind_host, port), view_model, Path(console_dir), repo_root=repo_path)
    server.quiet = quiet
    return server


def _load_view_model_path(path: str | Path) -> dict[str, Any]:
    target = Path(path).expanduser()
    if not target.exists():
        raise FileNotFoundError(f"View model path not found: {target}")
    if target.is_dir():
        preferred = target / "view-model.json"
        if preferred.is_file():
            file_path = preferred
        else:
            candidates = sorted((p for p in target.glob("*.json") if p.is_file()), key=lambda p: str(p))
            if len(candidates) != 1:
                raise ValueError(
                    f"View model directory must contain view-model.json or exactly one JSON file (found {len(candidates)})."
                )
            file_path = candidates[0]
    else:
        file_path = target
    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Unable to read view model JSON: {_sanitize(exc, 200)}") from exc
    errors = validate_view_model(data)
    if errors:
        raise ValueError("Invalid view model: " + "; ".join(errors[:4]))
    return data


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# local read-only repository collector (V6-A10)
# ---------------------------------------------------------------------------


def _local_items(ctx: _Ctx, key: str) -> list[Any]:
    value = ctx.local.get(key) if isinstance(ctx.local, dict) else None
    return list(value) if isinstance(value, list) else []


def _local_overview_measurements(ctx: _Ctx) -> list[dict[str, Any]]:
    return [m for m in _local_items(ctx, "overview_measurements") if isinstance(m, dict)]


def _local_qualification_acceptance_records(ctx: _Ctx) -> list[dict[str, Any]]:
    return [r for r in _local_items(ctx, "acceptance_records") if isinstance(r, dict)]


def _local_qualification_acceptance_measurements(ctx: _Ctx) -> list[dict[str, Any]]:
    return [m for m in _local_items(ctx, "acceptance_measurements") if isinstance(m, dict)]


def _local_blocker_items(ctx: _Ctx) -> list[dict[str, Any]]:
    return [item for item in _local_items(ctx, "blocker_items") if isinstance(item, dict)]


def _local_repo_rows(ctx: _Ctx) -> list[dict[str, Any]]:
    return [row for row in _local_items(ctx, "repository_rows") if isinstance(row, dict)]


def _local_repo_measurements(ctx: _Ctx) -> list[dict[str, Any]]:
    return [m for m in _local_items(ctx, "repo_measurements") if isinstance(m, dict)]


def _local_evidence_rows(ctx: _Ctx) -> list[dict[str, Any]]:
    return [row for row in _local_items(ctx, "evidence_rows") if isinstance(row, dict)]


def _local_agent_measurements(ctx: _Ctx) -> list[dict[str, Any]]:
    return [m for m in _local_items(ctx, "agent_measurements") if isinstance(m, dict)]


def _local_freshness(
    observed_at: Any,
    as_of: str | None,
    max_age_seconds: int,
    *,
    candidate_match: bool | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    freshness = _compute_freshness(observed_at, as_of, max_age_seconds, reason=reason)
    if candidate_match is False:
        base_reason = freshness.get("reason")
        suffix = "bound to a different candidate SHA (not current)"
        freshness = {
            **freshness,
            "status": "STALE",
            "reason": f"{base_reason} | {suffix}" if base_reason else suffix,
        }
    return freshness


def _input_source_from_data(
    kind: str,
    label_path: str,
    data: dict[str, Any],
    *,
    observed_at: str | None = None,
    source_id: str | None = None,
    detail: str | None = None,
    content_digest: str | None = None,
) -> InputSource:
    expected = _EXPECTED_SCHEMA[kind]
    sid = source_id or f"{kind}:{label_path}"
    source = InputSource(
        source_id=sid,
        kind=kind,
        path=label_path,
        expected_schema=expected,
        provided=True,
    )
    schema = data.get("schema") if isinstance(data, dict) else None
    source.schema = schema if isinstance(schema, str) else None
    if not isinstance(data, dict) or schema != expected:
        source.status = "INVALID"
        source.detail = _sanitize(f"Unsupported schema {schema!r}; expected {expected!r}.", 300)
        source.freshness = _empty_freshness(reason="schema mismatch")
        return source
    errors = _VALIDATORS[kind](data)
    if errors:
        source.status = "INVALID"
        source.detail = _sanitize("Input validation failed: " + "; ".join(errors[:4]), 350)
        source.freshness = _empty_freshness(reason="validation failed")
        return source
    source.data = data
    source.valid = True
    source.status = "OK"
    if content_digest is None:
        raw = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        content_digest = _sha256_hex(raw)
    source.content_digest = content_digest
    _fill_source_metadata(source, data)
    if observed_at is not None:
        normalized = _normalize_ts(observed_at)
        if normalized is not None:
            source.observed_at = normalized
    if detail:
        source.detail = _sanitize(detail, 350)
    return source


def _git_readonly(repo_root: Path, args: list[str], timeout: float = 15.0) -> tuple[int, str, str]:
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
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


def _collect_git_snapshot(repo_root: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "git_available": False,
        "head_sha": "UNKNOWN",
        "branch": None,
        "dirty": None,
        "dirty_count": None,
        "head_ts": None,
        "head_subject": None,
        "head_parents": [],
        "common_dir": None,
        "repo_id": repo_root.name,
    }
    rc, out, _err = _git_readonly(repo_root, ["rev-parse", "--is-inside-work-tree"])
    if rc != 0 or out.strip() != "true":
        return info
    info["git_available"] = True
    rc, out, _err = _git_readonly(repo_root, ["rev-parse", "HEAD"])
    head = out.strip()
    if rc == 0 and _SHA40_RE.match(head):
        info["head_sha"] = head
    rc, out, _err = _git_readonly(repo_root, ["rev-parse", "--abbrev-ref", "HEAD"])
    if rc == 0 and out.strip():
        info["branch"] = _sanitize(out.strip(), 120)
    rc, out, _err = _git_readonly(repo_root, ["status", "--porcelain=v1", "--untracked-files=normal"])
    if rc == 0:
        lines = [line for line in out.splitlines() if line.strip()]
        info["dirty_count"] = len(lines)
        info["dirty"] = bool(lines)
    rc, out, _err = _git_readonly(repo_root, ["show", "-s", "--format=%cI%n%s%n%P", "HEAD"])
    if rc == 0 and out.strip():
        lines = out.splitlines()
        if len(lines) >= 1:
            info["head_ts"] = _normalize_ts(lines[0])
        if len(lines) >= 2:
            info["head_subject"] = _sanitize(lines[1], 200)
        if len(lines) >= 3:
            info["head_parents"] = [p for p in lines[2].split() if _SHA40_RE.match(p)]
    rc, out, _err = _git_readonly(repo_root, ["rev-parse", "--git-common-dir"])
    if rc == 0 and out.strip():
        common = Path(out.strip())
        if not common.is_absolute():
            common = (repo_root / common).resolve()
        info["common_dir"] = str(common)
        if common.name == ".git" and common.parent.name:
            info["repo_id"] = common.parent.name
    return info


def _read_json_bounded(path: Path, max_bytes: int = MAX_LOCAL_ARTIFACT_BYTES) -> tuple[Any, str | None, str | None]:
    try:
        if not path.is_file():
            return None, None, "file not found"
        size = path.stat().st_size
        if size > max_bytes:
            return None, None, f"file exceeds bound ({size} > {max_bytes} bytes)"
        raw = path.read_bytes()
    except OSError as exc:
        return None, None, _sanitize(f"unreadable: {exc}", 200)
    digest = _sha256_hex(raw)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, digest, _sanitize(f"invalid JSON: {exc}", 200)
    return data, digest, None


def _entry_artifact_path(entry: dict[str, Any], prefer_names: tuple[str, ...] = ()) -> Path | None:
    raw_path = entry.get("evidence_path")
    if not isinstance(raw_path, str) or not raw_path:
        return None
    base = Path(raw_path)
    if base.is_file():
        return base if base.exists() else None
    if base.is_dir():
        key_files = entry.get("key_files") if isinstance(entry.get("key_files"), list) else []
        candidates: list[Path] = []
        for name in prefer_names:
            candidates.append(base / name)
        for name in key_files:
            if isinstance(name, str) and name:
                candidates.append(base / name)
        for candidate in candidates:
            if candidate.is_file():
                return candidate
    return None


def _artifact_path_from_index(index_data: dict[str, Any], entry_id: str, prefer_names: tuple[str, ...] = ()) -> Path | None:
    entries = index_data.get("entries") if isinstance(index_data, dict) else None
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("id") != entry_id:
            continue
        return _entry_artifact_path(entry, prefer_names)
    return None


def _latest_qualification_from_index(index_data: dict[str, Any]) -> Path | None:
    entries = index_data.get("entries") if isinstance(index_data, dict) else None
    if not isinstance(entries, list):
        return None
    prefer = ("governance-qualification.json", "qualification-receipt-integrated.json", "qualification-receipt.json")
    for entry in reversed(entries):
        if not isinstance(entry, dict):
            continue
        candidate = _entry_artifact_path(entry, prefer)
        if candidate is None:
            continue
        data, _digest, err = _read_json_bounded(candidate)
        if err is None and isinstance(data, dict) and data.get("schema") == QUALIFICATION_SCHEMA:
            return candidate
    return None


def _discover_local_artifacts(repo_root: Path, args: argparse.Namespace, notes: list[str]) -> dict[str, Any]:
    cache: dict[str, Any] = {}
    observed: dict[str, str | None] = {}

    def read(path: Path) -> Any:
        key = str(path)
        if key not in cache:
            data, _digest, err = _read_json_bounded(path)
            if err is not None:
                notes.append(f"Artifact {path.name}: {err}")
            cache[key] = data
        return cache[key]

    evidence_index: dict[str, Any] | None = None
    evidence_index_path: str | None = None
    evidence_index_digest: str | None = None
    explicit_index = getattr(args, "evidence_index", None)
    default_index = repo_root / "docs" / "operations" / "EVIDENCE_INDEX.json"
    if not getattr(args, "no_evidence_index", False):
        index_path = Path(explicit_index).expanduser() if explicit_index else default_index
        if index_path.is_file():
            data, digest, err = _read_json_bounded(index_path)
            if err:
                notes.append(f"Evidence index {index_path}: {err}")
            elif isinstance(data, dict) and data.get("schema") == EVIDENCE_INDEX_SCHEMA and isinstance(data.get("entries"), list):
                evidence_index = data
                evidence_index_path = str(index_path)
                evidence_index_digest = digest
            else:
                notes.append("Evidence index schema mismatch or malformed; ignored.")
        elif explicit_index:
            notes.append(f"Evidence index path not found: {index_path}")

    coverage_paths: list[str] = []
    analytics_path: str | None = None
    qualification_path: str | None = None
    xplan_path: str | None = None
    data_receipt_path: str | None = None
    quality_paths: list[str] = []

    if evidence_index is not None:
        p = _artifact_path_from_index(evidence_index, "EV-AD06-COVERAGE-V4", ("alpha-wiki-coverage-governance-module.coverage-receipt.json",))
        if p and p.is_file():
            coverage_paths.append(str(p))
        p = _artifact_path_from_index(evidence_index, "EV-A07-3-NATIVE-TELEMETRY", ("snapshot-unfiltered.json",))
        if p and p.is_file():
            analytics_path = str(p)
        p = _latest_qualification_from_index(evidence_index)
        if p is None:
            p = _artifact_path_from_index(evidence_index, "EV-AD08-QA-V4", ("qualification-receipt-integrated.json", "qualification-receipt.json"))
        if p and p.is_file():
            qualification_path = str(p)
        p = _artifact_path_from_index(evidence_index, "EV-XPLAN-BOARD-SNAPSHOT-20261223")
        if p and p.is_file():
            xplan_path = str(p)
        p = _artifact_path_from_index(evidence_index, "EV-AD01-DATA-BOUNDARIES-V5", ("receipt.json",))
        if p and p.is_file():
            data_receipt_path = str(p)
    explicit_analytics = getattr(args, "analytics", None)
    if explicit_analytics:
        analytics_path = str(Path(explicit_analytics).expanduser())
    explicit_qualification = getattr(args, "qualification_receipt", None)
    if explicit_qualification:
        qualification_path = str(Path(explicit_qualification).expanduser())
    explicit_xplan = getattr(args, "xplan_snapshot", None)
    if explicit_xplan:
        xplan_path = str(Path(explicit_xplan).expanduser())
    explicit_data_receipt = getattr(args, "data_boundaries_receipt", None)
    if explicit_data_receipt:
        data_receipt_path = str(Path(explicit_data_receipt).expanduser())
    explicit_coverage = getattr(args, "coverage_receipt", None)
    if explicit_coverage:
        coverage_paths = [str(Path(p).expanduser()) for p in explicit_coverage]
    explicit_quality = getattr(args, "quality_receipt", None)
    if explicit_quality:
        quality_paths = [str(Path(p).expanduser()) for p in explicit_quality]
    if not explicit_quality:
        quality_dir = repo_root / "docs" / "operations" / "quality"
        if quality_dir.is_dir():
            for child in sorted(quality_dir.glob("*.json"), key=lambda p: str(p)):
                if child.is_file():
                    quality_paths.append(str(child))

    # Explicit artifacts directories: bounded deterministic JSON scan (root + one level).
    for raw_dir in getattr(args, "artifacts_dir", None) or []:
        directory = Path(raw_dir).expanduser()
        if not directory.is_dir():
            notes.append(f"Artifacts directory not found: {directory}")
            continue
        files: list[Path] = []
        for child in sorted(directory.iterdir(), key=lambda p: p.name):
            if child.is_file() and child.suffix.lower() == ".json":
                files.append(child)
            elif child.is_dir():
                for grand in sorted(child.glob("*.json"), key=lambda p: p.name):
                    if grand.is_file():
                        files.append(grand)
            if len(files) >= 200:
                break
        for path in files[:200]:
            data = read(path)
            if data is None:
                continue
            schema = data.get("schema") if isinstance(data, dict) else None
            if schema == ANALYTICS_SCHEMA:
                if analytics_path is None:
                    analytics_path = str(path)
                elif not explicit_analytics:
                    old = read(Path(analytics_path))
                    old_ts = _normalize_ts(old.get("generated_at_utc")) if isinstance(old, dict) else None
                    new_ts = _normalize_ts(data.get("generated_at_utc"))
                    if new_ts and (not old_ts or new_ts > old_ts or (new_ts == old_ts and str(path) < analytics_path)):
                        analytics_path = str(path)
            elif schema == COVERAGE_SCHEMA:
                if str(path) not in coverage_paths:
                    coverage_paths.append(str(path))
            elif schema == QUALIFICATION_SCHEMA:
                if qualification_path is None:
                    qualification_path = str(path)
                elif not explicit_qualification:
                    old = read(Path(qualification_path))
                    old_ts = _normalize_ts(old.get("observed_at")) if isinstance(old, dict) else None
                    new_ts = _normalize_ts(data.get("observed_at"))
                    if new_ts and (not old_ts or new_ts > old_ts or (new_ts == old_ts and str(path) < qualification_path)):
                        qualification_path = str(path)
            elif schema == DATA_BOUNDARIES_SCHEMA:
                if data_receipt_path is None:
                    data_receipt_path = str(path)
                elif not explicit_data_receipt:
                    old = read(Path(data_receipt_path))
                    old_ts = _normalize_ts(old.get("observed_at_utc")) if isinstance(old, dict) else None
                    new_ts = _normalize_ts(data.get("observed_at_utc"))
                    if new_ts and (not old_ts or new_ts > old_ts or (new_ts == old_ts and str(path) < data_receipt_path)):
                        data_receipt_path = str(path)
            elif schema == QUALITY_SCHEMA:
                if str(path) not in quality_paths:
                    quality_paths.append(str(path))
            elif isinstance(data, list) and data and all(isinstance(item, dict) and "identifier" in item and "column" in item for item in data[:3]):
                if xplan_path is None or (not explicit_xplan and xplan_path == str(path)):
                    xplan_path = str(path)

    coverage_paths = sorted(dict.fromkeys(coverage_paths))
    quality_paths = sorted(dict.fromkeys(quality_paths))
    for path_str in coverage_paths:
        data = read(Path(path_str))
        if isinstance(data, dict):
            observed[path_str] = _normalize_ts(data.get("observed_at_utc"))
    for path_str in quality_paths:
        data = read(Path(path_str))
        if isinstance(data, dict):
            observed[path_str] = _normalize_ts(data.get("generated_at_utc"))
    if analytics_path:
        data = read(Path(analytics_path))
        if isinstance(data, dict):
            observed[analytics_path] = _normalize_ts(data.get("generated_at_utc"))
    if qualification_path:
        data = read(Path(qualification_path))
        if isinstance(data, dict):
            observed[qualification_path] = _normalize_ts(data.get("observed_at"))
    if xplan_path:
        data = read(Path(xplan_path))
        if isinstance(data, list):
            stamps = [_normalize_ts(item.get("updatedAt")) for item in data if isinstance(item, dict)]
            stamps = [s for s in stamps if s]
            observed[xplan_path] = max(stamps) if stamps else None
    if data_receipt_path:
        data = read(Path(data_receipt_path))
        if isinstance(data, dict):
            observed[data_receipt_path] = _normalize_ts(data.get("observed_at_utc"))

    return {
        "evidence_index": evidence_index,
        "evidence_index_path": evidence_index_path,
        "evidence_index_digest": evidence_index_digest,
        "coverage_paths": coverage_paths,
        "analytics_path": analytics_path,
        "qualification_path": qualification_path,
        "xplan_path": xplan_path,
        "data_receipt_path": data_receipt_path,
        "quality_paths": quality_paths,
        "observed": observed,
        "raw": cache,
    }


def _run_readonly_validator(repo_root: Path, module: str, args: list[str], timeout: float = 60.0) -> dict[str, Any]:
    if not (repo_root / "tools" / f"{module}.py").exists():
        return {"available": False, "rc": None, "data": None, "error": "validator module not present in repository"}
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(repo_root) if not existing else str(repo_root) + os.pathsep + existing
    try:
        proc = subprocess.run(
            [sys.executable, "-B", "-m", f"tools.{module}", *args],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return {"available": True, "rc": None, "data": None, "error": f"timeout after {int(timeout)}s"}
    except OSError as exc:
        return {"available": True, "rc": None, "data": None, "error": _sanitize(exc, 200)}
    stdout = proc.stdout.strip()
    data = None
    if stdout.startswith("{"):
        try:
            data = json.loads(stdout)
        except json.JSONDecodeError:
            data = None
    if data is None:
        return {"available": True, "rc": proc.returncode, "data": None, "error": _sanitize(proc.stderr, 240) or "no JSON output"}
    return {"available": True, "rc": proc.returncode, "data": data, "error": None}


def _parse_ownership_summary(repo_root: Path) -> dict[str, Any]:
    summary: dict[str, Any] = {"schema": None, "modules": None, "tables": None, "views": None, "roles": None, "migrations": []}
    path = repo_root / "database" / "alphadev" / "ownership.json"
    data, digest, _err = _read_json_bounded(path)
    if isinstance(data, dict) and data.get("schema") == "alphadev.data-ownership/v1":
        modules = data.get("modules") if isinstance(data.get("modules"), list) else []
        summary["schema"] = data.get("schema")
        summary["modules"] = len(modules)
        summary["tables"] = sum(len(m.get("tables") or []) for m in modules if isinstance(m, dict))
        summary["views"] = sum(len(m.get("views") or []) for m in modules if isinstance(m, dict))
        roles = data.get("roles") if isinstance(data.get("roles"), dict) else {}
        role_map = roles.get("module_roles") if isinstance(roles.get("module_roles"), dict) else {}
        summary["roles"] = len(role_map)
        summary["digest"] = digest
    migration_dir = repo_root / "database" / "alphadev"
    if migration_dir.is_dir():
        for path in sorted(migration_dir.glob("*/migrations/*.sql"), key=lambda p: str(p)):
            if path.is_file():
                try:
                    raw = path.read_bytes()
                except OSError:
                    continue
                summary["migrations"].append(
                    {
                        "path": path.relative_to(repo_root).as_posix(),
                        "sha256": _sha256_hex(raw),
                        "bytes": len(raw),
                    }
                )
    return summary


def _collect_role_rows(repo_root: Path, head_sha: str, as_of: str | None, max_age: int, head_ts: str | None, local_source_id: str) -> list[dict[str, Any]]:
    path = repo_root / "AGENTS.md"
    if not path.is_file():
        return []
    try:
        raw = path.read_bytes()
    except OSError:
        return []
    text = raw.decode("utf-8", errors="replace")
    digest = _sha256_hex(raw)
    line_no = None
    segment = None
    for idx, line in enumerate(text.splitlines(), start=1):
        if "Ownership directions:" in line:
            line_no = idx
            segment = line.split("Ownership directions:", 1)[1].strip()
            break
    if not segment or line_no is None:
        return []
    matches = re.findall(r"(AD-0[1-8])\s+([^,]+?)(?=,\s*AD-0[1-8]|\.\s*$|\.\s|\s*$)", segment)
    freshness = _local_freshness(head_ts, as_of, max_age, candidate_match=True)
    prov = _provenance(
        source_ids=[local_source_id],
        source_paths=["AGENTS.md"],
        evidence_refs=["AGENTS.md"],
        source_shas=[head_sha],
        candidate_shas=[head_sha],
        observed_at=head_ts,
        freshness=freshness,
        content_digests=[digest],
    )
    rows: list[dict[str, Any]] = []
    for role_id, role_name in matches:
        role_name = _sanitize(role_name.strip(), 120)
        if not role_name:
            continue
        drilldown = _drilldown(
            f"Declared ownership direction {role_id} {role_name} (AGENTS.md:{line_no}); agent/team binding and task links are UNKNOWN unless source-attributed.",
            [
                {"kind": "source_file", "ref": "AGENTS.md", "path": "AGENTS.md", "line": line_no, "label": "Ownership directions", "status": "PRESENT"},
                {"kind": "record", "ref": f"role:{role_id}", "rule": role_id, "label": role_name, "status": "DECLARED"},
                {"kind": "sha", "ref": head_sha, "sha": head_sha, "source_sha": head_sha, "label": "repository HEAD", "status": "CURRENT"},
            ],
        )
        rows.append(
            {
                "id": f"role:{role_id}",
                "kind": "role_assignment",
                "role_id": role_id,
                "role_name": role_name,
                "roles": [role_id],
                "team_id": "UNKNOWN",
                "agent_id": "UNKNOWN",
                "project_id": "AlphaDev",
                "source_path": "AGENTS.md",
                "source_line": line_no,
                "task_links": "UNKNOWN",
                "status": "DECLARED",
                "provenance": prov,
                "drilldown": drilldown,
            }
        )
    return rows


def _collect_evidence_rows(
    repo_root: Path,
    evidence_index: dict[str, Any] | None,
    head_sha: str,
    head_ts: str | None,
    as_of: str | None,
    max_age: int,
    local_source_id: str,
    index_path: str | None,
    index_digest: str | None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not isinstance(evidence_index, dict):
        return [], {"count": None, "status": "UNKNOWN", "projects": []}
    entries = evidence_index.get("entries") if isinstance(evidence_index.get("entries"), list) else []
    entries = [e for e in entries if isinstance(e, dict)]
    digest = index_digest or _sha256_hex(json.dumps(evidence_index, sort_keys=True).encode("utf-8"))
    freshness = _local_freshness(head_ts, as_of, max_age, candidate_match=True)
    rows: list[dict[str, Any]] = []
    project_counts: dict[str, int] = {}
    for entry in sorted(entries, key=lambda e: str(e.get("id") or "")):
        entry_id = str(entry.get("id") or "UNKNOWN")
        raw_path = entry.get("evidence_path")
        path_text = raw_path if isinstance(raw_path, str) and raw_path else None
        mapped_status = "UNKNOWN"
        if path_text:
            if path_text.startswith(("http://", "https://")):
                mapped_status = "UNKNOWN"
            else:
                parts = [part.strip() for part in path_text.split(";") if part.strip()]
                part_statuses: list[bool] = []
                for part in parts:
                    base_part = part.split("#", 1)[0]
                    candidate = Path(base_part)
                    resolved = candidate if candidate.is_absolute() else (repo_root / candidate)
                    part_statuses.append(resolved.exists())
                if part_statuses and all(part_statuses):
                    mapped_status = "PRESENT"
                elif any(part_statuses):
                    mapped_status = "PARTIAL"
                elif part_statuses:
                    mapped_status = "MISSING"
        source_sha = entry.get("source_sha") if isinstance(entry.get("source_sha"), str) and _SHA40_RE.match(entry.get("source_sha", "")) else None
        candidate_sha = entry.get("candidate_sha") if isinstance(entry.get("candidate_sha"), str) and _SHA40_RE.match(entry.get("candidate_sha", "")) else None
        prov = _provenance(
            source_ids=[local_source_id],
            source_paths=[index_path or "docs/operations/EVIDENCE_INDEX.json"],
            evidence_refs=[path_text] if path_text else [],
            source_shas=[source_sha or head_sha],
            candidate_shas=[candidate_sha or head_sha],
            observed_at=head_ts,
            freshness=freshness,
            content_digests=[d for d in (digest,) if isinstance(d, str) and _SHA256_RE.match(d)],
            candidate_match=(candidate_sha == head_sha) if candidate_sha else None,
        )
        refs: list[dict[str, Any]] = []
        if index_path:
            try:
                rel_index = Path(index_path).resolve().relative_to(repo_root.resolve()).as_posix()
            except (OSError, ValueError):
                rel_index = None
            if rel_index:
                refs.append({"kind": "source_file", "ref": rel_index, "path": rel_index, "label": "EVIDENCE_INDEX.json", "status": "PRESENT"})
            else:
                refs.append({"kind": "source_file", "ref": Path(index_path).name, "label": "EVIDENCE_INDEX.json", "status": "PRESENT"})
        refs.append({"kind": "record", "ref": f"evidence:{entry_id}", "label": str(entry.get("kind") or "evidence"), "status": mapped_status})
        if path_text:
            if path_text.startswith(("http://", "https://")):
                refs.append({"kind": "evidence", "ref": path_text, "evidence_ref": path_text, "status": mapped_status})
            elif not Path(path_text).is_absolute():
                refs.append({"kind": "evidence", "ref": path_text, "evidence_ref": path_text, "path": path_text, "status": mapped_status, "label": "repo-relative evidence"})
            else:
                refs.append({"kind": "evidence", "ref": path_text, "evidence_ref": path_text, "status": mapped_status, "label": "external evidence path (provenance ref)"})
        if source_sha:
            refs.append({"kind": "sha", "ref": source_sha, "sha": source_sha, "source_sha": source_sha, "label": "evidence source SHA", "status": "CURRENT" if source_sha == head_sha else "HISTORICAL"})
        if candidate_sha:
            refs.append({"kind": "sha", "ref": candidate_sha, "sha": candidate_sha, "source_sha": candidate_sha, "label": "evidence candidate SHA", "status": "CURRENT" if candidate_sha == head_sha else "HISTORICAL"})
        if isinstance(entry.get("url"), str) and entry["url"].startswith(("http://", "https://")):
            refs.append({"kind": "merge_request", "ref": entry["url"], "status": str(entry.get("status") or "UNKNOWN")})
        project_value = entry.get("project")
        if isinstance(project_value, str):
            for token in re.split(r"\s*/\s*|\s*,\s*", project_value):
                if token:
                    project_counts[token] = project_counts.get(token, 0) + 1
        rows.append(
            {
                "id": f"evidence:index:{entry_id}",
                "kind": "evidence_entry",
                "evidence_id": entry_id,
                "evidence_kind": entry.get("kind"),
                "reference": path_text or f"EVIDENCE_INDEX:{entry_id}",
                "status": mapped_status,
                "entry_status": entry.get("status"),
                "project_id": project_value if isinstance(project_value, str) else None,
                "task_id": entry.get("task_id") if isinstance(entry.get("task_id"), str) else None,
                "task_ids": entry.get("task_ids") if isinstance(entry.get("task_ids"), list) else [],
                "mr": entry.get("mr"),
                "pipeline": entry.get("pipeline"),
                "url": entry.get("url") if isinstance(entry.get("url"), str) else entry.get("mr_url") if isinstance(entry.get("mr_url"), str) else None,
                "key_files": entry.get("key_files") if isinstance(entry.get("key_files"), list) else [],
                "notes": entry.get("notes") if isinstance(entry.get("notes"), str) else None,
                "source_sha": source_sha,
                "candidate_sha": candidate_sha,
                "sha256": None,
                "observed_at": head_ts,
                "provenance": prov,
                "drilldown": _drilldown(
                    f"EVIDENCE_INDEX entry {entry_id} kind={entry.get('kind')} project={entry.get('project')} entry_status={entry.get('status')} path_status={mapped_status}",
                    refs,
                ),
            }
        )
    summary = {
        "count": len(entries),
        "status": "VALUE",
        "projects": sorted(project_counts),
        "observed_at": head_ts,
        "freshness": freshness,
        "digest": digest,
    }
    return rows, summary


def _file_sha256(path: Path) -> str | None:
    try:
        if not path.is_file():
            return None
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _local_record_base(
    *,
    local_source_id: str,
    head_sha: str,
    head_ts: str | None,
    freshness: dict[str, Any],
    **fields: Any,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "source_id": local_source_id,
        "project_id": "AlphaDev",
        "observed_at": head_ts,
        "freshness": freshness,
        "source_sha": head_sha,
        "candidate_sha": head_sha,
        "candidate_match": True,
        "evidence_status": "PRESENT",
    }
    record.update(fields)
    return record


def _read_full_local_json(path: Path, cache: dict[str, Any]) -> Any:
    key = str(path)
    if key not in cache:
        data, _digest, _err = _read_json_bounded(path)
        cache[key] = data
    return cache[key]


def _collect_local_view_model(args: argparse.Namespace) -> dict[str, Any]:
    repo_root = Path(getattr(args, "repo_root", ".")).expanduser()
    if not repo_root.is_dir():
        raise ValueError(f"--repo-root is not a directory: {repo_root}")
    repo_root = repo_root.resolve()
    notes: list[str] = []
    exec_nodes_doc = None
    exec_nodes_path = None
    exec_nodes_digest = None
    explicit_exec = getattr(args, "execution_nodes", None)
    candidate_exec = Path(explicit_exec).expanduser() if explicit_exec else (
        repo_root / "docs/operations/evidence/imac-execution-node-de-20261225/execution-nodes.json"
    )
    if candidate_exec.is_file():
        data, digest, err = _read_json_bounded(candidate_exec)
        if err is None and isinstance(data, dict):
            exec_nodes_doc = data
            exec_nodes_path = str(candidate_exec)
            exec_nodes_digest = digest
        else:
            notes.append(f"Execution-nodes artifact {candidate_exec.name}: {err or 'invalid JSON'}")
    elif explicit_exec:
        notes.append(f"Execution-nodes path not found: {candidate_exec}")
    max_age = args.max_age_seconds if args.max_age_seconds is not None else DEFAULT_MAX_AGE_SECONDS
    if max_age < 0:
        raise ValueError("--max-age-seconds must be >= 0")
    explicit_as_of = _normalize_ts(args.as_of) if getattr(args, "as_of", None) else None
    if getattr(args, "as_of", None) and explicit_as_of is None:
        raise ValueError("--as-of must be a UTC timestamp (YYYY-MM-DDTHH:MM:SSZ)")

    git = _collect_git_snapshot(repo_root)
    artifacts = _discover_local_artifacts(repo_root, args, notes)
    evidence_index = artifacts["evidence_index"]
    head_sha = git["head_sha"]
    head_ts = git["head_ts"]
    candidate_sha = head_sha if _SHA40_RE.match(head_sha) else None
    git_available = bool(git["git_available"])
    dirty = git["dirty"]
    dirty_count = git["dirty_count"]
    repo_id = _sanitize(git["repo_id"] or repo_root.name, 80) or "repository"
    local_source_id = f"{LOCAL_SOURCE_PREFIX}:{repo_id}"

    observed_candidates = [head_ts] if head_ts else []
    observed_candidates.extend(t for t in artifacts["observed"].values() if isinstance(t, str))
    reference_as_of = explicit_as_of or (max(observed_candidates) if observed_candidates else None)
    current_fresh = _local_freshness(head_ts, reference_as_of, max_age, candidate_match=True)
    raw_cache: dict[str, Any] = artifacts.get("raw", {})

    def artifact_data(path_str: str | None) -> Any:
        if not path_str:
            return None
        return _read_full_local_json(Path(path_str), raw_cache)

    # --- repository source files -------------------------------------------------
    repo_source_files = (
        ("architecture/module-boundaries.json", "alphadev.module-architecture-policy/v1"),
        ("architecture/solid-policy.json", "alphadev.solid-engineering-policy/v1"),
        ("architecture/dependency-baseline.json", "alphadev.module-architecture-baseline/v1"),
        ("database/alphadev/ownership.json", "alphadev.data-ownership/v1"),
        ("docs/operations/EVIDENCE_INDEX.json", EVIDENCE_INDEX_SCHEMA),
        ("docs/operations/READINESS_GATES.md", None),
        ("docs/operations/RUNTIME_REGISTRY.md", None),
        ("docs/operations/ENGINEERING_BACKLOG.md", None),
        ("docs/operations/ACTIVE_PROJECTS.md", None),
        ("AGENTS.md", None),
    )
    file_digests: dict[str, str | None] = {}
    repo_source_rows: list[dict[str, Any]] = []
    for rel_path, artifact_schema in repo_source_files:
        target = repo_root / rel_path
        digest = _file_sha256(target)
        file_digests[rel_path] = digest
        exists = digest is not None
        repo_source_rows.append(
            {
                "source_id": f"{LOCAL_SOURCE_PREFIX}:file:{rel_path}",
                "source_path": rel_path,
                "artifact_schema": artifact_schema,
                "content_digest": digest,
                "status": "OK" if exists else "MISSING",
                "observed_at": head_ts if exists else None,
                "source_sha": head_sha if exists else "UNKNOWN",
                "candidate_sha": head_sha if exists else "UNKNOWN",
                "project_ids": ["AlphaDev"],
                "record_count": 1 if exists else 0,
                "entity_counts": {"files": 1 if exists else 0},
                "freshness": current_fresh if exists else _empty_freshness(status="UNKNOWN", reason="repository source file missing"),
                "evidence_refs": [rel_path] if exists else [],
                "detail": f"Repository source file at HEAD {head_sha}; read-only local snapshot." if exists else "Repository source file missing.",
            }
        )

    # --- validators (read-only subprocess, deterministic observed_at) ------------
    validators: dict[str, dict[str, Any]] = {}
    profile_rel = "tests/fixtures/architecture_governance/alphadev-profile.json"
    if not getattr(args, "no_validators", False) and git_available and head_ts and candidate_sha:
        validators["module_architecture"] = _run_readonly_validator(
            repo_root,
            "module_architecture",
            ["check", "--root", ".", "--json", "--observed-at", head_ts],
        )
        if (repo_root / profile_rel).is_file():
            validators["architecture_governance"] = _run_readonly_validator(
                repo_root,
                "architecture_governance",
                ["validate", "--repo", ".", "--profile", profile_rel, "--observed-at", head_ts, "--format", "json"],
            )
        else:
            validators["architecture_governance"] = _run_readonly_validator(
                repo_root,
                "architecture_governance",
                ["validate", "--repo", ".", "--preset", "backend-hexagonal", "--observed-at", head_ts, "--format", "json"],
            )
            profile_rel = ""
        if (repo_root / "architecture" / "solid-policy.json").is_file():
            validators["solid_governance"] = _run_readonly_validator(
                repo_root,
                "solid_governance",
                ["check", "--root", ".", "--policy", "architecture/solid-policy.json", "--profile", "library", "--observed-at", head_ts, "--json"],
            )
        validators["canon_discover"] = _run_readonly_validator(
            repo_root,
            "canon_registry",
            ["discover", "--repo", ".", "--project-id", repo_id, "--repository-id", repo_id, "--observed-at", head_ts],
        )
        validators["canon_validate"] = _run_readonly_validator(
            repo_root,
            "canon_registry",
            ["validate", "--repo", ".", "--project-id", repo_id, "--repository-id", repo_id, "--observed-at", head_ts],
        )
        db_args = ["validate", "--root", ".", "--format", "json"]
        if candidate_sha:
            db_args += ["--source-sha", candidate_sha]
        validators["data_boundaries"] = _run_readonly_validator(repo_root, "data_boundaries", db_args)
        for key, result in validators.items():
            if not result.get("available"):
                notes.append(f"Validator {key} skipped: {result.get('error')}.")
            elif result.get("error"):
                notes.append(f"Validator {key} error: {result.get('error')}.")
    else:
        reason = "--no-validators" if getattr(args, "no_validators", False) else "Git metadata or validator runtime unavailable"
        notes.append(f"Local architecture/SOLID/canon/SQL validators not executed ({reason}); validator-backed fields are NOT_RUN/UNKNOWN, not PASS.")

    ma = (validators.get("module_architecture") or {}).get("data")
    ma = ma if isinstance(ma, dict) and ma.get("schema") == MODULE_ARCH_SCHEMA else None
    ag = (validators.get("architecture_governance") or {}).get("data")
    ag = ag if isinstance(ag, dict) and (ag.get("schema_version") == ARCHITECTURE_SCHEMA or ag.get("schema") == ARCHITECTURE_SCHEMA) else None
    sg = (validators.get("solid_governance") or {}).get("data")
    sg = sg if isinstance(sg, dict) and sg.get("schema") == SOLID_SCHEMA else None
    canon_discover = (validators.get("canon_discover") or {}).get("data")
    canon_discover = canon_discover if isinstance(canon_discover, dict) and canon_discover.get("schema") == CANON_REGISTRY_SCHEMA else None
    canon_validation = (validators.get("canon_validate") or {}).get("data")
    canon_validation = canon_validation if isinstance(canon_validation, dict) and canon_validation.get("schema") == CANON_VALIDATION_SCHEMA else None
    db_static = (validators.get("data_boundaries") or {}).get("data")
    db_static = db_static if isinstance(db_static, dict) and db_static.get("schema") == DATA_BOUNDARIES_SCHEMA else None

    ownership = _parse_ownership_summary(repo_root)
    module_policy = _read_full_local_json(repo_root / "architecture" / "module-boundaries.json", raw_cache)
    if not isinstance(module_policy, dict) or module_policy.get("schema") != "alphadev.module-architecture-policy/v1":
        module_policy = None
    solid_policy = _read_full_local_json(repo_root / "architecture" / "solid-policy.json", raw_cache)
    if not isinstance(solid_policy, dict) or solid_policy.get("schema") != "alphadev.solid-engineering-policy/v1":
        solid_policy = None

    # --- canon/contract/SQL records ---------------------------------------------
    canon_refs: list[dict[str, Any]] = []
    contract_refs: list[dict[str, Any]] = []
    contract_revisions: list[dict[str, Any]] = []
    validation_checks = canon_validation.get("checks") if isinstance(canon_validation, dict) and isinstance(canon_validation.get("checks"), list) else []
    checks_by_contract_id = {str(c.get("contract_id")): c for c in validation_checks if isinstance(c, dict) and c.get("contract_id")}
    canon_record_count = 0
    canon_pass_count = 0
    canon_blocked_count = 0
    contract_record_count = 0
    if canon_discover:
        for rec in sorted(
            (r for r in (canon_discover.get("records") or []) if isinstance(r, dict)),
            key=lambda r: (str(r.get("source_path") or ""), str(r.get("contract_id") or "")),
        ):
            path = rec.get("source_path")
            if not isinstance(path, str) or not path:
                continue
            contract_type = str(rec.get("contract_type") or "UNKNOWN")
            registry_id = str(rec.get("contract_id") or "UNKNOWN")
            check = checks_by_contract_id.get(registry_id, {})
            vstatus = _coerce_status(check.get("status"), "UNKNOWN") if check else "UNKNOWN"
            pass_eligible = bool(vstatus == "PASS" and current_fresh.get("status") == "CURRENT" and candidate_sha)
            content_sha = rec.get("content_sha256") if isinstance(rec.get("content_sha256"), str) else None
            evidence_refs = [e for e in (rec.get("evidence_refs") or []) if isinstance(e, str)] or [f"{path}@{head_sha}"]
            if contract_type in ("yaml_policy", "adr", "agents_standard"):
                canon_record_count += 1
                canon_pass_count += 1 if vstatus == "PASS" else 0
                canon_blocked_count += 1 if vstatus == "BLOCKED" else 0
                canon_refs.append(
                    _local_record_base(
                        local_source_id=local_source_id,
                        head_sha=head_sha,
                        head_ts=head_ts,
                        freshness=current_fresh,
                        record_id=registry_id,
                        kind="canon_ref",
                        canon_id=path,
                        path=path,
                        title=f"{Path(path).name} ({contract_type})",
                        version=rec.get("version") if isinstance(rec.get("version"), str) else "UNKNOWN",
                        version_status=rec.get("version_status") if isinstance(rec.get("version_status"), str) else "UNKNOWN",
                        status="UNKNOWN",
                        belongs_to=rec.get("project_id") if isinstance(rec.get("project_id"), str) else "UNKNOWN",
                        sha256=content_sha,
                        contract_type=contract_type,
                        source_path=path,
                        content_sha256=content_sha,
                        owner_status=rec.get("owner_status") if isinstance(rec.get("owner_status"), str) else "UNKNOWN",
                        consumers_status=rec.get("consumers_status") if isinstance(rec.get("consumers_status"), str) else "UNRESOLVED",
                        verification_status=vstatus,
                        current_pass_eligible=pass_eligible,
                        flags=[] if vstatus == "PASS" else [f"VALIDATION_{vstatus}"],
                        evidence_refs=evidence_refs,
                        provenance={"source_id": local_source_id, "content_digest": content_sha},
                    )
                )
            elif contract_type in ("json_schema", "coverage_policy"):
                contract_record_count += 1
                contract_refs.append(
                    _local_record_base(
                        local_source_id=local_source_id,
                        head_sha=head_sha,
                        head_ts=head_ts,
                        freshness=current_fresh,
                        record_id=f"ref:{registry_id}",
                        kind="contract_ref",
                        contract_id=path,
                        name=f"{contract_type}: {Path(path).name}",
                        version=rec.get("version") if isinstance(rec.get("version"), str) else "UNKNOWN",
                        version_status=rec.get("version_status") if isinstance(rec.get("version_status"), str) else "UNKNOWN",
                        contract_path=path,
                        lineage_status="RESOLVED_TO_GIT",
                        git_commit_sha=head_sha,
                        git_path=path,
                        resolution_detail=f"canon_registry discover blob_sha={rec.get('blob_sha')} content_sha256={content_sha} tracked={rec.get('tracked')}; file exists at HEAD",
                        verification_status=vstatus,
                        current_pass_eligible=pass_eligible,
                        flags=[] if vstatus == "PASS" else [f"VALIDATION_{vstatus}"],
                        evidence_refs=evidence_refs,
                        contract_type=contract_type,
                        content_sha256=content_sha,
                        blob_sha=rec.get("blob_sha") if isinstance(rec.get("blob_sha"), str) else None,
                        source_path=path,
                        provenance={"source_id": local_source_id, "content_digest": content_sha},
                    )
                )
                contract_revisions.append(
                    _local_record_base(
                        local_source_id=local_source_id,
                        head_sha=head_sha,
                        head_ts=head_ts,
                        freshness=current_fresh,
                        record_id=f"rev:{registry_id}:{(content_sha or 'UNKNOWN')[:12]}",
                        kind="contract_revision",
                        contract_id=path,
                        revision_id=(content_sha or "UNKNOWN")[:12],
                        version=rec.get("version") if isinstance(rec.get("version"), str) else "UNKNOWN",
                        previous_version="UNKNOWN",
                        change_type="OBSERVED",
                        breaking=None,
                        migration_required=None,
                        git_commit_sha=head_sha,
                        git_path=path,
                        contract_type=contract_type,
                        content_sha256=content_sha,
                        blob_sha=rec.get("blob_sha") if isinstance(rec.get("blob_sha"), str) else None,
                        revision_basis="content_sha256 at HEAD; no baseline/API diff computed (NOT_RUN)",
                        verification_status=vstatus,
                        current_pass_eligible=pass_eligible,
                        flags=[] if vstatus == "PASS" else [f"VALIDATION_{vstatus}"],
                        evidence_refs=evidence_refs,
                        source_path=path,
                        provenance={"source_id": local_source_id, "content_digest": content_sha},
                    )
                )

    # --- architecture / SOLID checks --------------------------------------------
    architecture_checks: list[dict[str, Any]] = []
    architecture_baseline_findings = 0
    architecture_validation_findings = 0
    solid_findings_count = 0
    if ma:
        summary = ma.get("summary") if isinstance(ma.get("summary"), dict) else {}
        violations = [v for v in (ma.get("violations") or []) if isinstance(v, dict)]
        findings = []
        for violation in violations:
            rule_ids = [r for r in (violation.get("rule_ids") or []) if isinstance(r, str)]
            locs = violation.get("locations") if isinstance(violation.get("locations"), list) else []
            first_loc = locs[0] if locs and isinstance(locs[0], dict) else {}
            path_value = first_loc.get("path")
            if not isinstance(path_value, str):
                if isinstance(violation.get("modules"), list) and violation["modules"]:
                    path_value = ",".join(str(m) for m in violation["modules"][:2])
                elif isinstance(violation.get("contexts"), list) and violation["contexts"]:
                    path_value = ",".join(str(c) for c in violation["contexts"][:2])
                elif isinstance(violation.get("source"), str):
                    path_value = violation["source"]
            findings.append(
                {
                    "rule": "+".join(rule_ids) if rule_ids else str(violation.get("kind") or "MODULE_POLICY"),
                    "severity": "ERROR",
                    "original_severity": "error",
                    "baseline_status": "baselined",
                    "code": violation.get("kind"),
                    "message": violation.get("detail") or violation.get("key"),
                    "path": path_value,
                    "line": first_loc.get("line") if isinstance(first_loc.get("line"), int) else None,
                }
            )
        architecture_baseline_findings = len(findings)
        module_status = str(ma.get("status") or "UNKNOWN")
        architecture_checks.append(
            _local_record_base(
                local_source_id=local_source_id,
                head_sha=head_sha,
                head_ts=head_ts,
                freshness=current_fresh,
                record_id="architecture:module_architecture_ratchet",
                kind="architecture_check",
                check_id="module_architecture_ratchet",
                check_type="MODULE_OWNERSHIP_AND_RATCHET",
                rule="alphadev-modular-v5 dependency policy ratchet",
                subject=f"{summary.get('module_count', 'UNKNOWN')} modules / {summary.get('context_cycle_count', 'UNKNOWN')} context cycles / {summary.get('module_edge_count', 'UNKNOWN')} internal edges",
                severity="WARNING" if violations else "INFO",
                violations_count=len(violations),
                files_checked=summary.get("file_count") if isinstance(summary.get("file_count"), int) else None,
                check_scope="dependency-policy ratchet only; baseline debt visible; not architecture compliance or a SOLID score",
                profile="alphadev-modular-v5",
                notes=[
                    f"status={module_status} scope=dependency-policy-ratchet-only; baseline_violations={summary.get('baseline_violation_count', 'UNKNOWN')}; new_violations={summary.get('new_violation_count', 'UNKNOWN')}; unchanged={summary.get('unchanged_violation_count', 'UNKNOWN')}",
                    f"Real policy: architecture/module-boundaries.json + architecture/dependency-baseline.json; {len(violations)} baselined debt finding(s) remain open (visible, not hidden).",
                ],
                verification_status=module_status,
                current_pass_eligible=bool(module_status == "PASS" and current_fresh.get("status") == "CURRENT" and candidate_sha),
                findings=findings,
                flags=["BASELINE_DEBT_VISIBLE"] if violations else [],
                evidence_refs=["architecture/module-boundaries.json", "architecture/dependency-baseline.json", "docs/architecture/AD-01-MODULAR.md"],
                source_path="architecture/module-boundaries.json",
                provenance={"source_id": local_source_id, "content_digest": file_digests.get("architecture/module-boundaries.json")},
            )
        )
    if ag:
        details = ag.get("details") if isinstance(ag.get("details"), dict) else {}
        violations = [v for v in (ag.get("violations") or []) if isinstance(v, dict)]
        findings = []
        for violation in violations:
            sev = str(violation.get("severity") or "UNKNOWN").upper()
            findings.append(
                {
                    "rule": str(violation.get("rule") or "architecture"),
                    "severity": "ERROR" if sev == "ERROR" else ("WARNING" if sev == "WARNING" else "UNKNOWN"),
                    "original_severity": sev.lower(),
                    "code": violation.get("code"),
                    "message": violation.get("message"),
                    "path": violation.get("path"),
                    "line": violation.get("line") if isinstance(violation.get("line"), int) else None,
                }
            )
        architecture_validation_findings = len(findings)
        ag_status = str(ag.get("status") or "UNKNOWN")
        architecture_checks.append(
            _local_record_base(
                local_source_id=local_source_id,
                head_sha=head_sha,
                head_ts=head_ts,
                freshness=current_fresh,
                record_id="architecture:architecture_governance",
                kind="architecture_check",
                check_id="architecture_governance",
                check_type="ARCHITECTURE_GOVERNANCE",
                rule=f"architecture profile={ag.get('profile') or 'UNKNOWN'} ({profile_rel or 'built-in preset'})",
                subject=f"{details.get('file_count', 'UNKNOWN')} files / {details.get('edge_count', 'UNKNOWN')} edges / {len(violations)} violations",
                severity="ERROR" if violations else "WARNING",
                violations_count=len(violations),
                files_checked=details.get("file_count") if isinstance(details.get("file_count"), int) else None,
                check_scope="static import/layer/cycle rules; no runtime proof",
                profile=f"{ag.get('profile') or 'UNKNOWN'} @ {profile_rel}" if profile_rel else f"{ag.get('profile') or 'UNKNOWN'} (built-in preset)",
                notes=[
                    f"status={ag_status}; violations={len(violations)}; profile={profile_rel or 'built-in backend-hexagonal preset'}",
                    "Profile tests/fixtures/architecture_governance/alphadev-profile.json is the validated AlphaDev architecture fixture; root alphadev.yaml + architecture/profile.json adoption is active and manifest-verified (see project_standard validate).",
                    "Built-in presets without an approved root alphadev.yaml profile do not map this monorepo layout reliably; they are not used as the AlphaDev debt list.",
                ],
                verification_status=ag_status,
                current_pass_eligible=bool(ag_status == "PASS" and current_fresh.get("status") == "CURRENT" and candidate_sha),
                findings=findings,
                flags=[] if ag_status == "PASS" else ["REAL_ARCHITECTURE_VIOLATIONS"],
                evidence_refs=[profile_rel or "tests/fixtures/architecture_governance/alphadev-profile.json", "docs/architecture/AD-01-MODULAR.md", "architecture/module-boundaries.json"],
                source_path=profile_rel or "architecture/module-boundaries.json",
                provenance={"source_id": local_source_id, "content_digest": file_digests.get("architecture/module-boundaries.json")},
            )
        )
    if sg:
        baseline = sg.get("baseline_comparison") if isinstance(sg.get("baseline_comparison"), dict) else {}
        raw_findings = [f for f in (sg.get("findings") or []) if isinstance(f, dict)]
        findings = []
        for finding in raw_findings:
            baseline_status = finding.get("baseline_status") or ("baselined" if baseline.get("baseline_source") else None)
            original_severity = str(finding.get("severity") or "UNKNOWN").upper()
            severity = "WARNING" if baseline_status == "baselined" else ("ERROR" if original_severity == "ERROR" else "UNKNOWN")
            findings.append(
                {
                    "rule": finding.get("rule") or "SOLID",
                    "severity": severity,
                    "original_severity": original_severity.lower(),
                    "baseline_status": baseline_status,
                    "principle": finding.get("principle"),
                    "code": finding.get("code"),
                    "message": finding.get("message"),
                    "path": finding.get("path"),
                    "line": finding.get("line") if isinstance(finding.get("line"), int) else None,
                }
            )
        solid_findings_count = len(findings)
        sg_status = str(sg.get("status") or "UNKNOWN")
        architecture_checks.append(
            _local_record_base(
                local_source_id=local_source_id,
                head_sha=head_sha,
                head_ts=head_ts,
                freshness=current_fresh,
                record_id="architecture:solid_governance_static_ratchet",
                kind="architecture_check",
                check_id="solid_governance_static_ratchet",
                check_type="SOLID_STATIC_RATCHET",
                rule=f"alphadev-solid-policy-v5 profile={sg.get('profile') or 'UNKNOWN'}",
                subject="11 SOLID principles; qualitative review items remain REVIEW_REQUIRED; no compliance percentage",
                severity="WARNING" if findings else "INFO",
                violations_count=baseline.get("current_violation_count") if isinstance(baseline.get("current_violation_count"), int) else len(findings),
                files_checked=(sg.get("metrics") or {}).get("architecture_file_count") if isinstance(sg.get("metrics"), dict) and isinstance((sg.get("metrics") or {}).get("architecture_file_count"), int) else None,
                check_scope="static policy and adoption ratchet only; SOLID qualitative review remains NOT_RUN/REVIEW_REQUIRED",
                profile=str(sg.get("profile") or "UNKNOWN"),
                notes=[
                    f"status={sg_status}; baseline_source={baseline.get('baseline_source', 'none')}; baseline_violations={baseline.get('baseline_violation_count', 'UNKNOWN')}; new_violations={baseline.get('new_violation_count', 'UNKNOWN')}",
                    "Policy embedded baseline profile=library is the ratchet baseline recorded by AD-02-SOLID; default backend-hexagonal without an approved baseline fails closed and is not used as a SOLID score. solid_compliance_percentage is null (not computed).",
                ],
                verification_status=sg_status,
                current_pass_eligible=bool(sg_status == "PASS" and current_fresh.get("status") == "CURRENT" and candidate_sha),
                findings=findings,
                flags=["BASELINE_DEBT_VISIBLE", "QUALITATIVE_REVIEW_REQUIRED"],
                evidence_refs=["architecture/solid-policy.json", "docs/architecture/AD-02-SOLID.md"],
                source_path="architecture/solid-policy.json",
                provenance={"source_id": local_source_id, "content_digest": file_digests.get("architecture/solid-policy.json")},
            )
        )

    # --- SQL observations / migrations -------------------------------------------
    schema_observations: list[dict[str, Any]] = []
    migration_checks: list[dict[str, Any]] = []
    ownership_digest = file_digests.get("database/alphadev/ownership.json")
    if db_static:
        checks = [c for c in (db_static.get("checks") or []) if isinstance(c, dict)]
        passed = sum(1 for c in checks if c.get("status") == "PASS")
        failed_details = [f"{c.get('id')}={c.get('status')}" for c in checks if c.get("status") != "PASS"]
        static_status = str(db_static.get("status") or "UNKNOWN")
        schema_observations.append(
            _local_record_base(
                local_source_id=local_source_id,
                head_sha=head_sha,
                head_ts=head_ts,
                freshness=current_fresh,
                record_id="sql:data_boundaries_static",
                kind="schema_observation",
                observation_id="data_boundaries_static",
                observation_scope="EXPECTED",
                subject="module data ownership / migrations / grants (static validation at HEAD)",
                schema_name="alphadev",
                fingerprint=ownership_digest,
                expected_fingerprint=None,
                drift_status="NO_DRIFT" if static_status == "PASS" else "DRIFT",
                drift_details=failed_details,
                verification_status=static_status,
                notes=[
                    f"data_boundaries validate static: {passed}/{len(checks)} checks PASS; mode=static; status={static_status}",
                    "Covers ownership schema, module/table/column boundaries, migration naming/order, SQL structure, X-Plan task authority, idempotency/grants/security; no live database touched.",
                ],
                current_pass_eligible=bool(static_status == "PASS" and current_fresh.get("status") == "CURRENT" and candidate_sha),
                flags=[] if static_status == "PASS" else ["STATIC_VALIDATION_FINDINGS"],
                evidence_refs=["database/alphadev/ownership.json", "contracts/data-ownership.schema.json", "database/alphadev/README.md", "docs/architecture/AD-01-DATA-BOUNDARIES.md"],
                source_path="database/alphadev/ownership.json",
                provenance={"source_id": local_source_id, "content_digest": ownership_digest},
            )
        )
    replay_data = artifact_data(artifacts.get("data_receipt_path"))
    if isinstance(replay_data, dict) and replay_data.get("schema") == DATA_BOUNDARIES_SCHEMA:
        replay_sha = replay_data.get("source_sha") if isinstance(replay_data.get("source_sha"), str) and _SHA40_RE.match(replay_data.get("source_sha", "")) else "UNKNOWN"
        replay_match = (replay_sha == head_sha) if candidate_sha else None
        replay_obs = _normalize_ts(replay_data.get("observed_at_utc"))
        replay_fresh = _local_freshness(replay_obs, reference_as_of, max_age, candidate_match=replay_match)
        replay_status = str(replay_data.get("status") or "UNKNOWN")
        rs = replay_data.get("summary") if isinstance(replay_data.get("summary"), dict) else {}
        replay_block = replay_data.get("disposable_replay") if isinstance(replay_data.get("disposable_replay"), dict) else {}
        schema_observations.append(
            _local_record_base(
                local_source_id=local_source_id,
                head_sha=head_sha,
                head_ts=head_ts,
                freshness=replay_fresh,
                source_sha=replay_sha,
                candidate_sha="UNKNOWN",
                candidate_match=replay_match,
                observed_at=replay_obs,
                record_id="sql:data_boundaries_replay_receipt",
                kind="schema_observation",
                observation_id="data_boundaries_replay_receipt",
                observation_scope="REPRODUCED",
                subject=f"disposable PostgreSQL replay receipt @ {replay_sha[:12]} ({replay_data.get('mode') or 'replay'})",
                schema_name="alphadev",
                fingerprint=None,
                expected_fingerprint=None,
                drift_status="NO_DRIFT" if replay_status == "PASS" else "DRIFT",
                drift_details=[] if replay_status == "PASS" else [f"replay_status={replay_status}"],
                verification_status=replay_status,
                notes=[
                    f"Historical replay receipt: status={replay_status}; checks {rs.get('checks_passed', 'UNKNOWN')}/{rs.get('checks_total', 'UNKNOWN')}; disposable_replay={replay_block.get('status', 'UNKNOWN')}; bound to SHA {replay_sha} (not current HEAD {head_sha}) — not current-candidate credit and not rerun.",
                ],
                current_pass_eligible=False,
                flags=["HISTORICAL_SHA", "NOT_RERUN"] if replay_match is False else [],
                evidence_refs=[str(artifacts.get("data_receipt_path")), "docs/architecture/AD-01-DATA-BOUNDARIES.md"],
                source_path=str(artifacts.get("data_receipt_path")),
                provenance={"source_id": local_source_id, "content_digest": _file_sha256(Path(artifacts["data_receipt_path"])) if artifacts.get("data_receipt_path") else None},
            )
        )
    schema_observations.append(
        _local_record_base(
            local_source_id=local_source_id,
            head_sha=head_sha,
            head_ts=head_ts,
            freshness=_empty_freshness(status="UNKNOWN", as_of=reference_as_of, max_age_seconds=max_age, reason="no live PostgreSQL connection/catalog probe was performed"),
            source_sha="UNKNOWN",
            candidate_sha="UNKNOWN",
            candidate_match=None,
            observed_at=None,
            evidence_status="MISSING",
            record_id="sql:runtime_schema_catalog",
            kind="schema_observation",
            observation_id="runtime_schema_catalog",
            observation_scope="RUNTIME",
            subject="live PostgreSQL catalog / runtime drift (not queried)",
            schema_name="alphadev",
            fingerprint=None,
            expected_fingerprint=None,
            drift_status="NOT_RUN",
            drift_details=[],
            verification_status="NOT_RUN",
            notes=["No live PostgreSQL connection or catalog readback was performed; runtime drift is NOT_RUN/UNKNOWN, never zero."],
            current_pass_eligible=False,
            flags=["LIVE_DB_NOT_QUERIED"],
            evidence_refs=["docs/architecture/AD-01-DATA-BOUNDARIES.md", "docs/operations/READINESS_GATES.md"],
            source_path="database/alphadev/ownership.json",
            provenance={"source_id": local_source_id, "content_digest": ownership_digest},
        )
    )
    sql_static_ok = bool(db_static and db_static.get("status") == "PASS")
    for migration in ownership.get("migrations", []):
        mig_path = migration["path"] if isinstance(migration, dict) and isinstance(migration.get("path"), str) else None
        if not mig_path:
            continue
        migration_checks.append(
            _local_record_base(
                local_source_id=local_source_id,
                head_sha=head_sha,
                head_ts=head_ts,
                freshness=current_fresh,
                record_id=f"migration:{mig_path}",
                kind="migration_check",
                migration_id=mig_path,
                migration_path=mig_path,
                from_version=None,
                to_version=None,
                reversible=None,
                forward_tested=None,
                rollback_tested=None,
                destructive=None,
                verification_status="PASS" if db_static else "UNKNOWN",
                notes=[
                    ("static data-boundaries validation PASS at HEAD; " if db_static else "static validation NOT_RUN; ")
                    + "forward/rollback execution not run (UNKNOWN); SQL file present in repository.",
                ],
                current_pass_eligible=False,
                flags=["STATIC_ONLY", "ROLLBACK_NOT_RUN"],
                evidence_refs=[mig_path],
                source_path=mig_path,
                provenance={"source_id": local_source_id, "content_digest": migration.get("sha256")},
            )
        )

    # --- governance gates -------------------------------------------------------
    gates: list[dict[str, Any]] = []

    def add_gate(
        gate: str,
        status: str,
        evidence_refs: list[str],
        *,
        freshness: dict[str, Any] | None = None,
        current_pass: bool | None = None,
        flags: list[str] | None = None,
        source_shas: list[str] | None = None,
        observed_at: str | None = None,
    ) -> None:
        status_value = _coerce_status(status, "UNKNOWN")
        fresh = freshness or current_fresh
        if current_pass is None:
            current_pass = bool(status_value == "PASS" and fresh.get("status") == "CURRENT" and observed_at is None)
        gates.append(
            {
                "project_id": "AlphaDev",
                "gate": gate,
                "status": status_value,
                "current_candidate_pass": bool(current_pass),
                "counts": {status_value: 1},
                "current_counts": {status_value: 1 if current_pass else 0},
                "total_records": 1,
                "current_records": 1 if current_pass else 0,
                "current_pass_eligible_records": 1 if current_pass else 0,
                "non_current_records": 0 if current_pass else 1,
                "flags": flags or [],
                "source_ids": [local_source_id],
                "source_shas": source_shas or [head_sha],
                "candidate_sha": head_sha,
                "evidence_refs": evidence_refs,
                "observed_at": observed_at or head_ts,
                "freshness": fresh,
            }
        )

    add_gate(
        "module_architecture_ratchet",
        str(ma.get("status") or "NOT_RUN") if ma else "NOT_RUN",
        ["architecture/module-boundaries.json", "architecture/dependency-baseline.json"],
        flags=["BASELINE_DEBT_VISIBLE"] if ma else ["VALIDATOR_NOT_RUN"],
    )
    add_gate(
        "architecture_governance",
        str(ag.get("status") or "NOT_RUN") if ag else "NOT_RUN",
        [profile_rel or "architecture/module-boundaries.json", "docs/architecture/AD-01-MODULAR.md"],
        flags=[f"REAL_VIOLATIONS_{len(ag.get('violations') or [])}"] if ag and ag.get("violations") else [],
    )
    add_gate(
        "solid_static_ratchet",
        str(sg.get("status") or "NOT_RUN") if sg else "NOT_RUN",
        ["architecture/solid-policy.json", "docs/architecture/AD-02-SOLID.md"],
        flags=["BASELINE_DEBT_5_VISIBLE", "QUALITATIVE_REVIEW_REQUIRED"] if sg else ["VALIDATOR_NOT_RUN"],
    )
    add_gate(
        "data_boundaries_static",
        str(db_static.get("status") or "NOT_RUN") if db_static else "NOT_RUN",
        ["database/alphadev/ownership.json", "contracts/data-ownership.schema.json"],
    )
    if isinstance(replay_data, dict) and replay_data.get("schema") == DATA_BOUNDARIES_SCHEMA:
        replay_sha = replay_data.get("source_sha") if isinstance(replay_data.get("source_sha"), str) and _SHA40_RE.match(replay_data.get("source_sha", "")) else "UNKNOWN"
        replay_match = (replay_sha == head_sha) if candidate_sha else None
        replay_obs = _normalize_ts(replay_data.get("observed_at_utc"))
        replay_fresh = _local_freshness(replay_obs, reference_as_of, max_age, candidate_match=replay_match)
        replay_status = str(replay_data.get("status") or "UNKNOWN")
        mapped = "STALE" if replay_match is False else ("PASS" if replay_status == "PASS" and replay_match else "UNKNOWN")
        add_gate(
            "data_boundaries_replay",
            mapped,
            [str(artifacts.get("data_receipt_path"))],
            freshness=replay_fresh,
            current_pass=False,
            flags=["HISTORICAL_SHA", "NOT_RERUN"] if replay_match is False else [],
            source_shas=[replay_sha],
            observed_at=replay_obs,
        )
    else:
        add_gate("data_boundaries_replay", "NOT_RUN", ["docs/architecture/AD-01-DATA-BOUNDARIES.md"], flags=["RECEIPT_NOT_FOUND"], current_pass=False)
    add_gate("live_database_catalog", "NOT_RUN", ["docs/architecture/AD-01-DATA-BOUNDARIES.md"], flags=["LIVE_DB_NOT_QUERIED"], current_pass=False)

    coverage_receipt_data: list[tuple[str, dict[str, Any]]] = []
    for path_str in artifacts["coverage_paths"]:
        data = artifact_data(path_str)
        if isinstance(data, dict):
            coverage_receipt_data.append((path_str, data))
        else:
            coverage_receipt_data.append((path_str, {}))
    # module coverage gate from real receipts (all receipts are evidence-bound; wrong SHA -> STALE)
    if coverage_receipt_data:
        statuses = []
        fresh_list = []
        refs = []
        for path_str, data in coverage_receipt_data:
            rsha = data.get("source_sha") if isinstance(data.get("source_sha"), str) and _SHA40_RE.match(data.get("source_sha", "")) else "UNKNOWN"
            match = (rsha == head_sha) if candidate_sha else None
            robs = _normalize_ts(data.get("observed_at_utc"))
            fresh = _local_freshness(robs, reference_as_of, max_age, candidate_match=match)
            if match is False:
                statuses.append("STALE")
            else:
                gate_status = data.get("gate_status") if isinstance(data.get("gate_status"), str) else "UNKNOWN"
                statuses.append(_coerce_status(gate_status, "UNKNOWN"))
            fresh_list.append(fresh)
            refs.append(path_str)
        worst = "STALE" if "STALE" in statuses else ("FAIL" if "FAIL" in statuses else (statuses[0] if statuses else "UNKNOWN"))
        agg_fresh = fresh_list[0] if fresh_list else current_fresh
        add_gate("coverage_module_scoped", worst, refs, freshness=agg_fresh, current_pass=False, flags=["RECEIPT_WRONG_SHA"] if worst == "STALE" else ["GATE_FAIL"])
    else:
        add_gate("coverage_module_scoped", "NOT_RUN", ["docs/operations/QUALITY_METRICS.md"], flags=["NO_COVERAGE_RECEIPT"], current_pass=False)
    add_gate(
        "coverage_full_project",
        "NOT_RUN",
        [str(_artifact_path_from_index(evidence_index, "EV-AD06-COVERAGE-V4", ("alphadev-full-coverage.status.receipt.json",)) or "docs/operations/QUALITY_METRICS.md")],
        flags=["FULL_COVERAGE_NOT_RUN"],
        current_pass=False,
    )
    add_gate("quality_receipts", "NOT_RUN" if not artifacts["quality_paths"] else "PARTIAL", list(artifacts["quality_paths"]) or ["contracts/engineering-quality.schema.json"], flags=["NO_QUALITY_RECEIPT"], current_pass=False)

    # qualification artifact
    qualification_raw = artifact_data(artifacts.get("qualification_path"))
    qualification: dict[str, Any] | None = None
    if isinstance(qualification_raw, dict) and qualification_raw.get("schema") == QUALIFICATION_SCHEMA:
        q_sha = qualification_raw.get("source_sha") if isinstance(qualification_raw.get("source_sha"), str) and _SHA40_RE.match(qualification_raw.get("source_sha", "")) else "UNKNOWN"
        q_match = (q_sha == head_sha) if candidate_sha else None
        q_obs = _normalize_ts(qualification_raw.get("observed_at"))
        q_fresh = _local_freshness(q_obs, reference_as_of, max_age, candidate_match=q_match)
        q_path = str(artifacts.get("qualification_path"))
        q_summary = qualification_raw.get("summary") if isinstance(qualification_raw.get("summary"), dict) else {}
        q_verdict = str(qualification_raw.get("verdict") or "UNKNOWN")
        q_status = str(qualification_raw.get("status") or "UNKNOWN")
        qualification = {
            "path": q_path,
            "verdict": q_verdict,
            "verdict_detail": qualification_raw.get("verdict_detail"),
            "status": q_status,
            "summary": q_summary,
            "observed_at": q_obs,
            "source_sha": q_sha,
            "candidate_sha": head_sha,
            "candidate_match": q_match,
            "freshness": q_fresh,
            "provenance": _provenance(
                source_ids=[local_source_id],
                source_paths=[q_path],
                evidence_refs=[q_path],
                source_shas=[q_sha],
                candidate_shas=[head_sha],
                observed_at=q_obs,
                freshness=q_fresh,
                content_digests=[d for d in (_file_sha256(Path(q_path)),) if d],
                candidate_match=q_match,
            ),
            "blockers": [b for b in (qualification_raw.get("blockers") or []) if isinstance(b, dict)],
            "receipt": qualification_raw,
        }
        add_gate(
            "independent_governance_qualification",
            "FAIL" if q_verdict not in ("QUALIFIED", "PASS") else "PASS",
            [q_path],
            freshness=q_fresh,
            current_pass=bool(q_verdict in ("QUALIFIED", "PASS") and q_match is True and q_fresh.get("status") == "CURRENT"),
            flags=["NOT_QUALIFIED", "HISTORICAL_SHA"] if q_match is False else ([q_verdict] if q_verdict not in ("QUALIFIED", "PASS") else []),
            source_shas=[q_sha],
            observed_at=q_obs,
        )
    else:
        add_gate("independent_governance_qualification", "NOT_RUN", ["docs/operations/READINESS_GATES.md"], flags=["QUALIFICATION_RECEIPT_NOT_FOUND"], current_pass=False)

    runtime_blocked = False
    itsplan_blocked = False
    if qualification:
        for blocker in qualification["blockers"]:
            blob = " ".join(str(blocker.get(k) or "") for k in ("id", "title", "detail", "required_action")).lower()
            if "runtime" in blob or "ex-02" in blob or "railway" in blob:
                runtime_blocked = True
            if "itsplan" in blob or "x-plan" in blob or "ex-01" in blob or "401" in blob:
                itsplan_blocked = True
    readiness_text = ""
    readiness_path = repo_root / "docs" / "operations" / "READINESS_GATES.md"
    if readiness_path.is_file():
        try:
            readiness_text = readiness_path.read_text(encoding="utf-8", errors="replace").lower()
        except OSError:
            readiness_text = ""
    if "ex-02" in readiness_text and "blocked" in readiness_text:
        runtime_blocked = True
    if "ex-01" in readiness_text and ("401" in readiness_text or "itsplan" in readiness_text):
        itsplan_blocked = True
    add_gate(
        "runtime_live_services",
        "BLOCKED" if runtime_blocked else "UNKNOWN",
        ["docs/operations/READINESS_GATES.md", "docs/operations/RUNTIME_REGISTRY.md"],
        flags=["EX-02_RUNTIME_BLOCKED", "NO_LIVE_PROBE"] if runtime_blocked else ["RUNTIME_STATUS_UNKNOWN"],
        current_pass=False,
    )
    add_gate(
        "live_itsplan_xplan_api",
        "BLOCKED" if itsplan_blocked else "NOT_RUN",
        ["docs/operations/READINESS_GATES.md", "docs/operations/ACTIVE_PROJECTS.md"],
        flags=["EX-01_AUTH_BLOCKED", "SNAPSHOT_ONLY"] if itsplan_blocked else ["LIVE_API_NOT_QUERIED"],
        current_pass=False,
    )

    # --- task snapshot ----------------------------------------------------------
    xplan_data = artifact_data(artifacts.get("xplan_path"))
    task_snapshot: dict[str, Any] | None = None
    if isinstance(xplan_data, list) and xplan_data:
        tasks: list[dict[str, Any]] = []
        counts: dict[str, int] = {}
        stamps: list[str] = []
        for item in xplan_data:
            if not isinstance(item, dict):
                continue
            identifier = item.get("identifier") or item.get("id")
            if not isinstance(identifier, (str, int)):
                continue
            column = item.get("column") if isinstance(item.get("column"), dict) else {}
            state_name = column.get("name") if isinstance(column.get("name"), str) else "UNKNOWN"
            counts[state_name] = counts.get(state_name, 0) + 1
            updated_raw = item.get("updatedAt")
            updated = _normalize_ts(updated_raw) if isinstance(updated_raw, str) else None
            if updated:
                stamps.append(updated)
            tasks.append(
                {
                    "identifier": str(identifier),
                    "title": _sanitize(item.get("title") or "", 160),
                    "state": state_name,
                    "updated_at": updated,
                }
            )
        tasks.sort(key=lambda t: (str(t.get("updated_at") or ""), str(t.get("identifier") or "")), reverse=True)
        xplan_obs = max(stamps) if stamps else None
        xplan_path = str(artifacts.get("xplan_path"))
        xplan_fresh = _local_freshness(xplan_obs, reference_as_of, max_age)
        xplan_digest = _file_sha256(Path(xplan_path)) if xplan_path else None
        task_snapshot = {
            "source_path": xplan_path,
            "digest": xplan_digest,
            "observed_at": xplan_obs,
            "freshness": xplan_fresh,
            "total": len(tasks),
            "counts": dict(sorted(counts.items())),
            "latest_updated_at": xplan_obs,
            "tasks": tasks[:MAX_ROWS],
            "accepted_tasks": None,
            "acceptance_status": "UNKNOWN",
            "notes": [
                "X-Plan board snapshot states are workflow columns, not verified acceptance.",
                "Live X-Plan/ITSPlan API not queried; EX-01 auth blocked (401) per READINESS_GATES.",
            ],
        }
    # --- evidence index rows ----------------------------------------------------
    evidence_rows, evidence_summary = _collect_evidence_rows(
        repo_root,
        evidence_index,
        head_sha,
        head_ts,
        reference_as_of,
        max_age,
        local_source_id,
        artifacts.get("evidence_index_path"),
        artifacts.get("evidence_index_digest"),
    )

    # --- local provenance helpers for extras ------------------------------------
    def local_prov(
        paths: list[str],
        evidence_refs: list[str],
        digests: list[str | None],
        *,
        observed_at: str | None = None,
        freshness: dict[str, Any] | None = None,
        source_shas: list[str] | None = None,
        candidate_shas: list[str] | None = None,
        candidate_match: bool | None = True,
    ) -> dict[str, Any]:
        return _provenance(
            source_ids=[local_source_id],
            source_paths=paths,
            evidence_refs=evidence_refs,
            source_shas=source_shas or [head_sha],
            candidate_shas=candidate_shas or [head_sha],
            observed_at=observed_at if observed_at is not None else head_ts,
            freshness=freshness or current_fresh,
            content_digests=[d for d in digests if isinstance(d, str)],
            candidate_match=candidate_match,
        )

    # overview measurements
    overview_measurements: list[dict[str, Any]] = []
    runtime_detail = "EX-02 runtime blocked: Railway trial expired/crash-loop, Temporal queues 0 pollers, Harness /api/agents refused; no live probe performed."
    if qualification:
        for blocker in qualification["blockers"]:
            if str(blocker.get("id")) == "RUNTIME-01" or "runtime" in str(blocker.get("title") or "").lower():
                runtime_detail = _sanitize(blocker.get("detail") or blocker.get("title") or runtime_detail, 400)
                break
    runtime_paths_all = ["docs/operations/READINESS_GATES.md", "docs/operations/RUNTIME_REGISTRY.md"]
    runtime_paths = [p for p in runtime_paths_all if (repo_root / p).is_file()]
    runtime_refs = runtime_paths + ([qualification["path"]] if qualification else [])
    runtime_digests = [file_digests.get(p) for p in runtime_paths]
    runtime_prov = local_prov(runtime_paths or runtime_paths_all, runtime_refs, runtime_digests)
    runtime_dd_refs: list[dict[str, Any]] = []
    for rel in runtime_paths:
        runtime_dd_refs.append({"kind": "source_file", "ref": rel, "path": rel, "label": "Readiness gates / exceptions" if rel.endswith("READINESS_GATES.md") else "Runtime registry", "status": "PRESENT"})
    runtime_dd_refs.append({"kind": "rule", "ref": "EX-02", "rule": "runtime blocker", "label": "EX-02", "status": "BLOCKED"})
    if qualification:
        runtime_dd_refs.append({"kind": "evidence", "ref": qualification["path"], "evidence_ref": qualification["path"], "status": "PRESENT"})
    runtime_dd = _drilldown(
        f"Live runtime status: {'BLOCKED' if runtime_blocked else 'UNKNOWN'} from local evidence; live services not probed.",
        runtime_dd_refs,
    )
    overview_measurements.append(
        _measurement(
            "runtime_status",
            "Live runtime status",
            "BLOCKED" if runtime_blocked else "UNKNOWN",
            None,
            "BLOCKED" if runtime_blocked else "UNKNOWN",
            runtime_prov,
            runtime_dd,
            [runtime_detail, "Status comes from local evidence only; Railway/Temporal/Factory/Harness² APIs were not queried (no network/secrets)."],
            display="BLOCKED (EX-02 evidence)" if runtime_blocked else "UNKNOWN",
        )
    )
    overview_measurements.append(
        _measurement(
            "live_runtime_probe",
            "Live runtime probe",
            None,
            None,
            "NOT_RUN",
            runtime_prov,
            _drilldown("Live Railway/Temporal/Factory/Harness probes were not executed; no network or credentials used.", runtime_dd["references"]),
            ["Missing live probe is NOT_RUN/UNKNOWN; not PASS and not zero."],
            display="NOT_RUN",
        )
    )
    if qualification:
        s = qualification["summary"]
        q_prov = qualification["provenance"]
        q_refs = [
            {"kind": "evidence", "ref": qualification["path"], "evidence_ref": qualification["path"], "status": "PRESENT"},
            {"kind": "sha", "ref": qualification["source_sha"], "sha": qualification["source_sha"], "source_sha": qualification["source_sha"], "label": "qualification source SHA", "status": "HISTORICAL"},
        ]
        q_dd = _drilldown(
            f"Independent governance qualification receipt: verdict={qualification['verdict']} detail={qualification['verdict_detail']} "
            f"checks={s.get('checks_passed', 'UNKNOWN')}/{s.get('checks_total', 'UNKNOWN')} pass, {s.get('checks_failed', 'UNKNOWN')} fail, {s.get('checks_not_run', 'UNKNOWN')} not_run, "
            f"{s.get('checks_partial', 'UNKNOWN')} partial, {s.get('checks_unknown', 'UNKNOWN')} unknown, {s.get('checks_blocked', 'UNKNOWN')} blocked; blockers={s.get('blockers_total', 'UNKNOWN')}; receipt bound to SHA {qualification['source_sha']} (not current HEAD {head_sha}).",
            q_refs,
        )
        overview_measurements.append(
            _measurement(
                "governance_qualification",
                "Independent governance qualification",
                qualification["verdict"],
                None,
                "FAIL",
                q_prov,
                q_dd,
                [f"receipt status={qualification['status']}; detail={qualification['verdict_detail']}; evidence SHA {qualification['source_sha']} != current HEAD {head_sha}; verdict is historical/not current-candidate qualification."],
                display=f"{qualification['verdict']} ({qualification['verdict_detail']})" if qualification.get("verdict_detail") else qualification["verdict"],
            )
        )
        overview_measurements.append(
            _measurement(
                "governance_qualification_checks",
                "Qualification checks passed",
                s.get("checks_passed") if isinstance(s.get("checks_passed"), int) else None,
                "checks",
                "VALUE" if isinstance(s.get("checks_passed"), int) else "UNKNOWN",
                q_prov,
                q_dd,
                [f"total={s.get('checks_total', 'UNKNOWN')}; failed={s.get('checks_failed', 'UNKNOWN')}; partial={s.get('checks_partial', 'UNKNOWN')}; not_run={s.get('checks_not_run', 'UNKNOWN')}; unknown={s.get('checks_unknown', 'UNKNOWN')}; blocked={s.get('checks_blocked', 'UNKNOWN')}; negative_controls_rejected={s.get('negative_controls_rejected', 'UNKNOWN')}/{s.get('negative_controls_total', 'UNKNOWN')}"],
                display=f"{s.get('checks_passed')}/{s.get('checks_total')} PASS",
            )
        )
    else:
        overview_measurements.append(
            _measurement(
                "governance_qualification",
                "Independent governance qualification",
                None,
                None,
                "NOT_RUN",
                runtime_prov,
                _drilldown("No governance qualification receipt artifact found/provided; final qualification status is NOT_RUN/UNKNOWN.", runtime_dd["references"]),
                ["Missing qualification receipt is NOT_RUN/UNKNOWN, never PASS."],
                display="NOT_RUN",
            )
        )
    if task_snapshot:
        counts_text = ", ".join(f"{k} {v}" for k, v in task_snapshot["counts"].items())
        x_prov = local_prov(
            [task_snapshot["source_path"]],
            [task_snapshot["source_path"]],
            [task_snapshot["digest"]],
            observed_at=task_snapshot["observed_at"],
            freshness=task_snapshot["freshness"],
        )
        x_refs = [
            {"kind": "evidence", "ref": task_snapshot["source_path"], "evidence_ref": task_snapshot["source_path"], "status": "PRESENT"},
            {"kind": "record", "ref": "xplan:board_snapshot", "label": "verified local X-Plan board snapshot", "status": "PRESENT"},
        ]
        overview_measurements.append(
            _measurement(
                "xplan_board_tasks",
                "X-Plan board tasks (snapshot)",
                task_snapshot["total"],
                "tasks",
                "VALUE",
                x_prov,
                _drilldown(f"X-Plan local board snapshot: {task_snapshot['total']} tasks ({counts_text}); latest update {task_snapshot['latest_updated_at'] or 'UNKNOWN'}; board states are not verified acceptance.", x_refs),
                ["Task states are workflow columns from a verified local snapshot; Done is not accepted outcome.", "Live X-Plan/ITSPlan API not queried (EX-01 blocked/401); no task writes."],
                display=f"{task_snapshot['total']} ({counts_text})",
            )
        )
    if evidence_index:
        e_prov = local_prov(
            [artifacts.get("evidence_index_path") or "docs/operations/EVIDENCE_INDEX.json"],
            ["docs/operations/EVIDENCE_INDEX.json"],
            [artifacts.get("evidence_index_digest")],
        )
        overview_measurements.append(
            _measurement(
                "evidence_index_entries",
                "Evidence index entries",
                evidence_summary.get("count") if isinstance(evidence_summary.get("count"), int) else None,
                "entries",
                "VALUE" if isinstance(evidence_summary.get("count"), int) else "UNKNOWN",
                e_prov,
                _drilldown(
                    f"Local EVIDENCE_INDEX.json: {evidence_summary.get('count')} entries; projects={', '.join(evidence_summary.get('projects') or []) or 'UNKNOWN'}; evidence paths are local/registered, not live API state.",
                    [{"kind": "source_file", "ref": "docs/operations/EVIDENCE_INDEX.json", "path": "docs/operations/EVIDENCE_INDEX.json", "label": "Evidence index", "status": "PRESENT"}],
                ),
                ["Index references are local evidence, not live remote verification; missing external files are marked MISSING."],
            )
        )

    acceptance_records: list[dict[str, Any]] = []
    acceptance_measurements: list[dict[str, Any]] = []
    if qualification:
        q_prov = qualification["provenance"]
        acceptance_records.append(
            {
                "id": f"qualification:{qualification['source_sha']}",
                "kind": "acceptance_evidence",
                "task_id": "AD-08-QA",
                "project_id": "AlphaDev",
                "evidence_kind": "governance_qualification_receipt",
                "status": qualification["verdict"],
                "accepted": False if qualification["verdict"] not in ("ACCEPT", "QUALIFIED") else None,
                "recorded_at": qualification["observed_at"],
                "source_sha": qualification["source_sha"],
                "candidate_sha": head_sha,
                "candidate_match": qualification["candidate_match"],
                "verdict": qualification["verdict"],
                "verdict_detail": qualification["verdict_detail"],
                "summary": qualification["summary"],
                "evidence_refs": [qualification["path"]],
                "provenance": q_prov,
                "drilldown": _drilldown(
                    f"Independent governance qualification receipt: {qualification['verdict']} / {qualification['verdict_detail']} (bound to SHA {qualification['source_sha']}; current HEAD {head_sha})",
                    [
                        {"kind": "evidence", "ref": qualification["path"], "evidence_ref": qualification["path"], "status": "PRESENT"},
                        {"kind": "sha", "ref": qualification["source_sha"], "sha": qualification["source_sha"], "source_sha": qualification["source_sha"], "label": "evaluated source SHA", "status": "HISTORICAL"},
                        {"kind": "task", "ref": "AD-08-QA", "label": "independent governance qualification", "status": qualification["verdict"]},
                    ],
                ),
            }
        )

    blocker_items: list[dict[str, Any]] = []
    if qualification:
        q_prov = qualification["provenance"]
        for blocker in sorted(qualification["blockers"], key=lambda b: str(b.get("id") or "")):
            bid = str(blocker.get("id") or "UNKNOWN")
            status = _coerce_status(blocker.get("status"), "UNKNOWN")
            evidence_refs = [e for e in (blocker.get("evidence_refs") or []) if isinstance(e, str)]
            if qualification["path"] not in evidence_refs:
                evidence_refs.append(qualification["path"])
            refs = [
                {"kind": "evidence", "ref": qualification["path"], "evidence_ref": qualification["path"], "status": "PRESENT"},
                {"kind": "record", "ref": f"qualification_blocker:{bid}", "label": blocker.get("category"), "status": status},
            ]
            for ev in evidence_refs[:8]:
                if ev != qualification["path"]:
                    refs.append({"kind": "evidence", "ref": ev, "evidence_ref": ev, "status": "REFERENCED"})
            blocker_items.append(
                {
                    "id": f"qualification:{bid}",
                    "kind": "qualification_blocker",
                    "title": str(blocker.get("title") or bid),
                    "status": status,
                    "severity": "ERROR" if status in ("FAIL", "BLOCKED") else "WARNING",
                    "project_id": "AlphaDev",
                    "blocker_id": bid,
                    "category": blocker.get("category"),
                    "owner": blocker.get("owner") or "UNKNOWN",
                    "required_action": blocker.get("required_action"),
                    "detail": blocker.get("detail"),
                    "evidence_refs": evidence_refs[:10],
                    "observed_at": qualification["observed_at"],
                    "freshness": qualification["freshness"],
                    "provenance": q_prov,
                    "drilldown": _drilldown(
                        f"Qualification blocker {bid}: {blocker.get('title')} (status={status}; owner={blocker.get('owner') or 'UNKNOWN'})",
                        refs,
                    ),
                }
            )

    # repository/module ownership rows (validator output preferred; policy file fallback)
    repository_rows: list[dict[str, Any]] = []
    repo_facts: dict[str, Any] = {}
    policy_contexts = []
    target_repos = []
    responsibility_matrix = []
    if module_policy:
        policy_contexts = module_policy.get("bounded_contexts") if isinstance(module_policy.get("bounded_contexts"), list) else []
        target_repos = module_policy.get("target_repositories") if isinstance(module_policy.get("target_repositories"), list) else []
        responsibility_matrix = module_policy.get("responsibility_matrix") if isinstance(module_policy.get("responsibility_matrix"), list) else []
    if ma:
        ma_summary = ma.get("summary") if isinstance(ma.get("summary"), dict) else {}
        contexts = ma.get("bounded_contexts") if isinstance(ma.get("bounded_contexts"), list) else []
        inventory_groups = ma.get("repository_inventory") if isinstance(ma.get("repository_inventory"), list) else []
        repo_facts = {
            "modules": ma_summary.get("module_count"),
            "internal_edges": ma_summary.get("module_edge_count"),
            "external_dependencies": ma_summary.get("external_dependency_count"),
            "files": ma_summary.get("file_count"),
            "total_lines": ma_summary.get("total_lines"),
            "contexts": len(contexts) if contexts else None,
            "baseline_violations": ma_summary.get("baseline_violation_count"),
            "new_violations": ma_summary.get("new_violation_count"),
        }
        repo_row_prov = local_prov(
            ["architecture/module-boundaries.json", "architecture/dependency-baseline.json"],
            ["architecture/module-boundaries.json", "architecture/dependency-baseline.json", "docs/architecture/AD-01-MODULAR.md"],
            [file_digests.get("architecture/module-boundaries.json"), file_digests.get("architecture/dependency-baseline.json")],
        )
        repository_rows.append(
            {
                "id": f"repository:{repo_id}@{head_sha[:12] if candidate_sha else 'UNKNOWN'}",
                "kind": "repository_inventory",
                "project_id": "AlphaDev",
                "repository": repo_id,
                "name": f"{repo_id} @ {head_sha[:12] if candidate_sha else 'UNKNOWN'}",
                "repositories": [repo_id],
                "branch": git.get("branch"),
                "commit_sha": head_sha,
                "dirty": dirty,
                "dirty_count": dirty_count,
                "modules": ma_summary.get("module_count"),
                "bounded_contexts": len(contexts) if contexts else None,
                "internal_edges": ma_summary.get("module_edge_count"),
                "external_dependencies": ma_summary.get("external_dependency_count"),
                "files": ma_summary.get("file_count"),
                "total_lines": ma_summary.get("total_lines"),
                "target_repositories_proposed": len(target_repos) if target_repos else None,
                "physical_split_performed": False,
                "inventory_groups": [
                    {"id": g.get("id"), "files": g.get("files"), "python_files": g.get("python_files"), "bytes": g.get("bytes")}
                    for g in inventory_groups[:20]
                    if isinstance(g, dict)
                ],
                "evidence_refs": ["architecture/module-boundaries.json", "architecture/dependency-baseline.json", "docs/architecture/AD-01-MODULAR.md"],
                "provenance": repo_row_prov,
                "drilldown": _drilldown(
                    f"Repository {repo_id} at exact HEAD {head_sha} (branch={git.get('branch') or 'UNKNOWN'}, dirty={dirty}); {ma_summary.get('module_count')} modules, {len(contexts)} bounded contexts, {ma_summary.get('module_edge_count')} internal edges, {len(target_repos)} proposed target repositories (not created); {len(ma.get('violations') or [])} baselined violation(s) remain visible.",
                    [
                        {"kind": "source_file", "ref": "architecture/module-boundaries.json", "path": "architecture/module-boundaries.json", "label": "Module boundary policy", "status": "PRESENT"},
                        {"kind": "source_file", "ref": "architecture/dependency-baseline.json", "path": "architecture/dependency-baseline.json", "label": "Dependency baseline", "status": "PRESENT"},
                        {"kind": "commit", "ref": head_sha, "sha": head_sha, "label": git.get("head_subject") or "HEAD commit", "status": "OBSERVED"},
                        {"kind": "record", "ref": f"repository:{repo_id}", "label": "local repository inventory", "status": "PRESENT"},
                    ],
                ),
            }
        )
        for ctx in sorted((c for c in contexts if isinstance(c, dict)), key=lambda c: str(c.get("id") or "")):
            cid = str(ctx.get("id") or "UNKNOWN")
            ctx_prov = local_prov(
                ["architecture/module-boundaries.json"],
                ["architecture/module-boundaries.json", "docs/architecture/AD-01-MODULAR.md"],
                [file_digests.get("architecture/module-boundaries.json")],
            )
            repository_rows.append(
                {
                    "id": f"context:{cid}",
                    "kind": "bounded_context",
                    "project_id": "AlphaDev",
                    "context_id": cid,
                    "name": ctx.get("name") or cid,
                    "layer": ctx.get("layer"),
                    "target_repo": ctx.get("target_repo") or "UNKNOWN",
                    "ownership": ctx.get("target_repo") or "UNKNOWN",
                    "status": ctx.get("status") or "UNKNOWN",
                    "presence": ctx.get("presence"),
                    "modules": ctx.get("module_count"),
                    "module_count": ctx.get("module_count"),
                    "module_names": ctx.get("module_names") if isinstance(ctx.get("module_names"), list) else [],
                    "lines": ctx.get("lines"),
                    "files": ctx.get("file_count"),
                    "entrypoints": ctx.get("entrypoint_count"),
                    "repositories": [ctx.get("target_repo") or "UNKNOWN"],
                    "evidence_refs": ["architecture/module-boundaries.json"],
                    "provenance": ctx_prov,
                    "drilldown": _drilldown(
                        f"Bounded context {cid} ({ctx.get('name')}): layer={ctx.get('layer')}, target_repo={ctx.get('target_repo') or 'UNKNOWN'} (proposed_not_created unless recorded), modules={ctx.get('module_count')}, lines={ctx.get('lines')}",
                        [
                            {"kind": "source_file", "ref": "architecture/module-boundaries.json", "path": "architecture/module-boundaries.json", "label": "Bounded context ownership", "status": "PRESENT"},
                            {"kind": "record", "ref": f"bounded_context:{cid}", "label": str(ctx.get("name") or cid), "status": str(ctx.get("status") or "UNKNOWN")},
                        ],
                    ),
                }
            )
    elif policy_contexts:
        for ctx in sorted((c for c in policy_contexts if isinstance(c, dict)), key=lambda c: str(c.get("id") or "")):
            cid = str(ctx.get("id") or "UNKNOWN")
            ctx_prov = local_prov(["architecture/module-boundaries.json"], ["architecture/module-boundaries.json"], [file_digests.get("architecture/module-boundaries.json")])
            repository_rows.append(
                {
                    "id": f"context:{cid}",
                    "kind": "bounded_context",
                    "project_id": "AlphaDev",
                    "context_id": cid,
                    "name": ctx.get("name") or cid,
                    "layer": ctx.get("layer"),
                    "target_repo": ctx.get("target_repo") or "UNKNOWN",
                    "ownership": ctx.get("target_repo") or "UNKNOWN",
                    "status": "PROPOSED_NOT_CREATED" if isinstance(ctx.get("target_repo"), str) else "UNKNOWN",
                    "modules": None,
                    "module_names": [],
                    "repositories": [ctx.get("target_repo") or "UNKNOWN"],
                    "evidence_refs": ["architecture/module-boundaries.json"],
                    "provenance": ctx_prov,
                    "drilldown": _drilldown(
                        f"Bounded context {cid} from policy file (validators not run); target_repo={ctx.get('target_repo') or 'UNKNOWN'}",
                        [{"kind": "source_file", "ref": "architecture/module-boundaries.json", "path": "architecture/module-boundaries.json", "label": "Bounded context ownership", "status": "PRESENT"}],
                    ),
                }
            )
    if policy_contexts or target_repos:
        repo_facts["contexts"] = len(policy_contexts) if policy_contexts else repo_facts.get("contexts")
        repo_facts["target_repositories"] = len(target_repos) if target_repos else None
        repo_facts["responsibility_components"] = len(responsibility_matrix) if responsibility_matrix else None

    repo_measurements: list[dict[str, Any]] = []
    repo_prov = local_prov(
        ["architecture/module-boundaries.json", "architecture/dependency-baseline.json"],
        ["architecture/module-boundaries.json", "architecture/dependency-baseline.json"],
        [file_digests.get("architecture/module-boundaries.json"), file_digests.get("architecture/dependency-baseline.json")],
    )
    repo_dd_refs = [
        {"kind": "source_file", "ref": "architecture/module-boundaries.json", "path": "architecture/module-boundaries.json", "label": "Module boundaries", "status": "PRESENT"},
        {"kind": "source_file", "ref": "architecture/dependency-baseline.json", "path": "architecture/dependency-baseline.json", "label": "Dependency baseline", "status": "PRESENT"},
    ]
    for mid, label, unit, value in (
        ("repository_modules", "Modules tracked", "modules", repo_facts.get("modules")),
        ("repository_bounded_contexts", "Bounded contexts", "contexts", repo_facts.get("contexts")),
        ("repository_target_repos", "Target repos (proposed)", "repos", repo_facts.get("target_repositories")),
        ("repository_internal_edges", "Internal dependency edges", "edges", repo_facts.get("internal_edges")),
        ("repository_baseline_violations", "Baselined module violations", "violations", repo_facts.get("baseline_violations")),
        ("repository_new_violations", "New module violations", "violations", repo_facts.get("new_violations")),
    ):
        status = "VALUE" if isinstance(value, int) and not isinstance(value, bool) else "UNKNOWN"
        repo_measurements.append(
            _measurement(
                mid,
                label,
                value if status == "VALUE" else None,
                unit,
                status,
                repo_prov,
                _drilldown(f"{label}: {value if status == 'VALUE' else 'UNKNOWN'} (local repository ownership; target repos proposed-only)", repo_dd_refs),
                ["Repository/module inventory at exact Git HEAD; target repositories are proposed_not_created and not split.", "No architecture compliance percentage or SOLID score is computed."],
                display=f"{value}" if status == "VALUE" else "UNKNOWN",
            )
        )

    # role rows and agent measurements
    role_rows = _collect_role_rows(repo_root, head_sha, reference_as_of, max_age, head_ts, local_source_id)
    agent_measurements: list[dict[str, Any]] = []
    if role_rows:
        role_prov = role_rows[0]["provenance"]
        role_dd_refs = [{"kind": "source_file", "ref": "AGENTS.md", "path": "AGENTS.md", "label": "Ownership directions", "status": "PRESENT"}]
        agent_measurements.append(
            _measurement(
                "declared_ownership_roles",
                "Declared ownership roles",
                len(role_rows),
                "roles",
                "VALUE",
                role_prov,
                _drilldown(f"{len(role_rows)} ownership directions declared in AGENTS.md (AD-01..AD-08); agent/team bindings and task links remain UNKNOWN.", role_dd_refs),
                ["Roles are declared ownership directions, not persistent agent identities or performance scores."],
            )
        )
        agent_measurements.append(
            _measurement(
                "declared_teams",
                "Declared teams",
                None,
                "teams",
                "UNKNOWN",
                role_prov,
                _drilldown("No persistent team registry in repository evidence; team IDs remain UNKNOWN.", role_dd_refs),
                ["UNKNOWN is not zero."],
                display="UNKNOWN",
            )
        )
    # service connectivity (V7-A01 derived read-only from existing sources/evidence)
    service_connectivity: dict[str, Any] | None = None
    if reference_as_of:
        try:
            service_module = _service_topology_module()
            service_connectivity = service_module.collect_service_connectivity(
                repo_root,
                observed_at=reference_as_of,
                max_age_seconds=max_age,
                use_evidence_index=not getattr(args, "no_evidence_index", False),
            )
            service_count = len(service_connectivity.get("services") or [])
            link_count = service_connectivity.get("summary", {}).get("links_total", "UNKNOWN")
            notes.append(
                f"Service connectivity derived read-only from Runtime Registry/contracts/release/evidence: {service_count} service(s), {link_count} link(s); live runtime/E2E remains NOT_RUN/BLOCKED where evidence records blockers."
            )
        except Exception as exc:
            service_connectivity = None
            notes.append(f"Service connectivity collection failed read-only: {_sanitize(exc, 240)}; service block remains UNKNOWN/NOT_RUN.")
    else:
        notes.append("Service connectivity not collected: no deterministic reference observed_at available.")

    # local notes
    notes.append(
        f"Local read-only collector snapshot: repository {repo_id} at HEAD {head_sha} (branch={git.get('branch') or 'UNKNOWN'}, dirty={dirty}); "
        f"git available={git_available}; reference as_of={reference_as_of or 'UNKNOWN'}; no network or repository writes performed."
    )
    if dirty:
        notes.append(f"Worktree had {dirty_count} uncommitted/untracked entries at collection time; local validator evidence is at working-tree content, not a clean exact-SHA checkout.")
    if artifacts["analytics_path"]:
        notes.append("Analytics snapshot is a real local point-in-time artifact (OpenCode/Codex/X-Plan/benchmark evidence); it does not declare a single exact candidate SHA and is not binding current-HEAD acceptance.")
    if artifacts["coverage_paths"]:
        notes.append("Coverage receipts are real local evidence bound to their recorded SHA; when the receipt SHA differs from current HEAD the receipt is STALE/wrong-SHA and not current PASS credit (original status/percentages preserved).")
    if qualification:
        notes.append(f"Governance qualification receipt verdict={qualification['verdict']} ({qualification['verdict_detail']}); receipt bound to SHA {qualification['source_sha']} (current HEAD {head_sha}); no live API/DB/runtime probe performed.")
    if canon_validation:
        s = canon_validation.get("summary") if isinstance(canon_validation.get("summary"), dict) else {}
        notes.append(f"Canon/contract registry discovery: {canon_discover.get('summary', {}).get('record_count') if canon_discover else 'UNKNOWN'} records; validation {s.get('records_checked', 'UNKNOWN')} checked, PASS={max(0, int(s.get('records_checked') or 0) - int(s.get('violations_total') or 0)) if isinstance(s.get('records_checked'), int) and isinstance(s.get('violations_total'), int) else 'UNKNOWN'}, blocked/errors={s.get('violations_total', 'UNKNOWN')} (YAML policy checks BLOCKED when PyYAML unavailable — not a pass).")
    elif canon_discover:
        notes.append("Canon/contract registry discovery only (validation NOT_RUN); records are content-hashed and owned/consumers metadata remains UNKNOWN/UNRESOLVED.")
    notes.append("No live X-Plan/ITSPlan, GitLab, GitHub, Railway, Temporal, Agent Factory, Harness², production database or provider billing APIs were queried; live states remain UNKNOWN/BLOCKED and records marked stale/wrong-SHA are not current proof.")
    notes.append("SQL runtime schema/catalog drift is NOT_RUN/UNKNOWN (no live PostgreSQL probe); static data-boundary validation and historical replay receipt are shown separately.")
    notes.append("Contract revisions are content-addressed observations at HEAD (content_sha256) with declared version UNKNOWN where absent; breaking-change/API diff is NOT_RUN. No OpenAPI files were discovered in this repository.")

    all_records = [*canon_refs, *contract_refs, *contract_revisions, *architecture_checks, *schema_observations, *migration_checks]
    stale_records = sum(1 for r in all_records if (r.get("freshness") or {}).get("status") == "STALE")
    wrong_candidate = sum(1 for r in all_records if r.get("candidate_match") is False)
    current_pass_eligible = sum(1 for r in all_records if r.get("current_pass_eligible") is True)
    integrity_issues: list[dict[str, Any]] = []
    if not git_available:
        integrity_issues.append(
            {
                "code": "GIT_UNAVAILABLE",
                "severity": "ERROR",
                "message": "Repository is not a readable Git worktree; exact HEAD/source SHA is UNKNOWN.",
                "source_id": local_source_id,
                "source_path": str(repo_root),
                "record_id": "git:HEAD",
                "evidence_ref": None,
            }
        )
    elif dirty:
        integrity_issues.append(
            {
                "code": "DIRTY_WORKTREE",
                "severity": "WARNING",
                "message": f"Worktree has {dirty_count} uncommitted/untracked entries; snapshot is not a clean exact-HEAD checkout.",
                "source_id": local_source_id,
                "source_path": str(repo_root),
                "record_id": "git:HEAD",
                "evidence_ref": "README.md",
            }
        )
    data_integrity = {
        "status": "ISSUES" if integrity_issues else "OK",
        "issues": integrity_issues,
        "checks": {
            "artifact_count": 1 + len(artifacts["coverage_paths"]) + len(artifacts["quality_paths"]) + (1 if artifacts["analytics_path"] else 0) + (1 if qualification else 0) + (1 if task_snapshot else 0),
            "duplicate_artifacts_skipped": 0,
            "invalid_artifacts": 0,
            "record_count": len(all_records) + len(evidence_rows),
            "duplicate_records_deduped": 0,
            "stale_records": stale_records,
            "historical_records": 0,
            "wrong_candidate_records": wrong_candidate,
            "unknown_candidate_records": sum(1 for r in all_records if r.get("candidate_match") is None),
            "unknown_source_sha_records": sum(1 for r in all_records if r.get("source_sha") in (None, "UNKNOWN")),
            "missing_evidence_records": sum(1 for r in all_records if r.get("evidence_status") == "MISSING"),
            "unresolved_lineage_records": 0,
            "coverage_missing_counts_records": 0,
            "current_pass_eligible_records": current_pass_eligible,
            "runtime_drift_observations": sum(1 for o in schema_observations if o.get("observation_scope") == "RUNTIME" and o.get("drift_status") == "DRIFT"),
            "expected_schema_observations": sum(1 for o in schema_observations if o.get("observation_scope") == "EXPECTED"),
            "reproduced_schema_observations": sum(1 for o in schema_observations if o.get("observation_scope") == "REPRODUCED"),
        },
    }

    # --- telemetry summary ------------------------------------------------------
    # Real project-visible coverage summary row (full-project coverage NOT_RUN) from evidence status receipt.
    full_cov_receipt = _artifact_path_from_index(evidence_index, "EV-AD06-COVERAGE-V4", ("alphadev-full-coverage.status.receipt.json",)) if evidence_index else None
    full_cov_row = {
        "project_id": "AlphaDev",
        "metric": "lines",
        "status": "NOT_RUN",
        "covered": None,
        "total": None,
        "percent": None,
        "report_count": 1,
        "current_record_count": 0,
        "non_current_record_count": 0,
        "counted_report_count": 0,
        "missing_counts_report_count": 0,
        "record_status_counts": {"NOT_RUN": 1, "VALUE": 0, "PARTIAL": 0, "UNKNOWN": 0, "FAIL": 0, "PASS": 0, "STALE": 0, "BLOCKED": 0, "NOT_APPLICABLE": 0},
        "verification_status": "NOT_RUN",
        "source_ids": [local_source_id],
        "source_shas": [head_sha],
        "evidence_refs": [str(full_cov_receipt)] if full_cov_receipt else ["docs/operations/QUALITY_METRICS.md"],
        "observed_at": head_ts,
        "freshness": current_fresh,
        "notes": [
            "Full-project AlphaDev coverage NOT_RUN; no full-project native coverage report exists at this HEAD.",
            "Module-scoped real receipt is separate and bound to historical SHA 9a7872d (gate FAIL 70.1% line / 60.57% branch).",
        ],
    }
    alpha_gate_summaries = [
        {"gate": g["gate"], "status": g["status"], "current_candidate_pass": g["current_candidate_pass"]}
        for g in gates
    ]
    alpha_project = {
        "project_id": "AlphaDev",
        "source_ids": [local_source_id],
        "source_status": [
            {
                "source_id": local_source_id,
                "status": "OK" if git_available else "UNKNOWN",
                "artifact_count": len(repo_source_rows),
                "record_count": len(all_records),
                "project_ids": ["AlphaDev"],
                "observed_at": head_ts,
                "freshness": current_fresh,
                "source_shas": [head_sha],
                "evidence_refs": ["architecture/module-boundaries.json", "docs/operations/EVIDENCE_INDEX.json", "docs/operations/READINESS_GATES.md"],
                "detail": f"Local read-only collector snapshot at HEAD {head_sha}.",
            }
        ],
        "governance_gates": alpha_gate_summaries,
        "coverage": [],
        "contracts": {
            "status": "VALUE",
            "contract_refs": len(contract_refs),
            "revisions": len(contract_revisions),
            "consumers": 0,
            "resolved_to_git": len(contract_refs),
            "unresolved_lineage": 0,
            "lineage_status_counts": {"RESOLVED_TO_GIT": len(contract_refs), "UNRESOLVED": 0, "UNKNOWN": 0},
            "source_ids": [local_source_id],
            "source_shas": [head_sha],
            "evidence_refs": ["contracts/console-view-model.schema.json"],
            "observed_at": head_ts,
            "freshness": current_fresh,
            "verification_status": "PASS" if contract_refs else "UNKNOWN",
        },
        "canons": {
            "status": "VALUE",
            "canon_refs": len(canon_refs),
            "source_ids": [local_source_id],
            "source_shas": [head_sha],
            "evidence_refs": ["AGENTS.md", ".alpha-wiki/config.yaml"],
            "observed_at": head_ts,
            "freshness": current_fresh,
            "verification_status": "PARTIAL" if canon_blocked_count else ("PASS" if canon_refs else "UNKNOWN"),
        },
        "task_outcomes": {
            "accepted_tasks": None,
            "status": "UNKNOWN",
            "evidence_refs": ["docs/operations/ENGINEERING_BACKLOG.md"],
            "notes": "No verified engineering-quality acceptance receipt exists; accepted_tasks remains UNKNOWN (not 0).",
        },
        "entity_counts": {
            "canon_refs": len(canon_refs),
            "contract_refs": len(contract_refs),
            "contract_revisions": len(contract_revisions),
            "contract_consumers": 0,
            "architecture_checks": len(architecture_checks),
            "schema_observations": len(schema_observations),
            "migration_checks": len(migration_checks),
            "coverage_reports": 0,
            "governance_results": 0,
            "evidence_refs": len(evidence_rows),
        },
        "evidence_refs": ["docs/operations/EVIDENCE_INDEX.json", "docs/operations/READINESS_GATES.md", "architecture/module-boundaries.json", "database/alphadev/ownership.json"],
        "evidence_ref_count": 4,
        "last_observed": head_ts,
    }
    x2b_project = {
        "project_id": "X2B",
        "source_ids": ["xplan-local-snapshot"],
        "source_status": [
            {
                "source_id": "xplan-local-snapshot",
                "status": "OK" if task_snapshot else "MISSING",
                "artifact_count": 1 if task_snapshot else 0,
                "record_count": task_snapshot["total"] if task_snapshot else 0,
                "project_ids": ["X2B"],
                "observed_at": task_snapshot["observed_at"] if task_snapshot else None,
                "freshness": task_snapshot["freshness"] if task_snapshot else _empty_freshness(status="UNKNOWN", reason="x-plan snapshot artifact not found"),
                "source_shas": ["UNKNOWN"],
                "evidence_refs": [task_snapshot["source_path"]] if task_snapshot else ["docs/operations/READINESS_GATES.md"],
                "detail": "Verified local X-Plan board snapshot; live X-Plan/ITSPlan API not queried (EX-01 blocked/401)." if task_snapshot else "X-Plan snapshot not found; task states UNKNOWN.",
            }
        ],
        "governance_gates": [],
        "coverage": [],
        "contracts": {"status": "UNKNOWN", "contract_refs": None, "revisions": None, "consumers": None, "resolved_to_git": None, "unresolved_lineage": None, "lineage_status_counts": {"RESOLVED_TO_GIT": None, "UNRESOLVED": None, "UNKNOWN": None}, "source_ids": [], "source_shas": ["UNKNOWN"], "evidence_refs": [], "observed_at": None, "freshness": _empty_freshness(status="UNKNOWN", reason="no contract evidence for X2B in local repo snapshot"), "verification_status": "UNKNOWN"},
        "canons": {"status": "UNKNOWN", "canon_refs": None, "source_ids": [], "source_shas": ["UNKNOWN"], "evidence_refs": [], "observed_at": None, "freshness": _empty_freshness(status="UNKNOWN", reason="no canon evidence for X2B in local repo snapshot"), "verification_status": "UNKNOWN"},
        "task_outcomes": {"accepted_tasks": None, "status": "UNKNOWN", "evidence_refs": [task_snapshot["source_path"]] if task_snapshot else ["docs/operations/READINESS_GATES.md"], "notes": "X-Plan board Done is not verified acceptance; accepted_tasks UNKNOWN."},
        "entity_counts": {"tasks": task_snapshot["total"] if task_snapshot else 0},
        "evidence_refs": [task_snapshot["source_path"], "docs/operations/EVIDENCE_INDEX.json"] if task_snapshot else ["docs/operations/EVIDENCE_INDEX.json"],
        "evidence_ref_count": 2 if task_snapshot else 1,
        "last_observed": task_snapshot["observed_at"] if task_snapshot else None,
    }
    entity_counts = {
        "canon_refs": len(canon_refs),
        "contract_refs": len(contract_refs),
        "contract_revisions": len(contract_revisions),
        "contract_consumers": 0,
        "architecture_checks": len(architecture_checks),
        "schema_observations": len(schema_observations),
        "migration_checks": len(migration_checks),
        "coverage_reports": 0,
        "governance_results": 0,
        "evidence_refs": len(evidence_rows),
    }
    telemetry = {
        "schema": TELEMETRY_SCHEMA,
        "as_of": reference_as_of,
        "filters": {
            "project_ids": ["AlphaDev", "X2B"],
            "candidate_sha": candidate_sha,
            "max_age_seconds": max_age,
            "period": {"from_utc": None, "to_utc": None},
            "model": None,
            "role": None,
            "task_class": None,
            "status": "VALUE",
            "provenance": local_prov(
                ["architecture/module-boundaries.json"],
                ["architecture/module-boundaries.json"],
                [file_digests.get("architecture/module-boundaries.json")],
            ),
            "drilldown": _drilldown(
                "Local collector filters: project_ids=AlphaDev,X2B; candidate_sha=repository HEAD; max_age_seconds configured at collection.",
                [{"kind": "source_file", "ref": "docs/operations/EVIDENCE_INDEX.json", "path": "docs/operations/EVIDENCE_INDEX.json", "label": "Local evidence index", "status": "PRESENT"}],
            ),
        },
        "sources": repo_source_rows,
        "entities": {
            "canon_refs": canon_refs,
            "contract_refs": contract_refs,
            "contract_revisions": contract_revisions,
            "contract_consumers": [],
            "architecture_checks": architecture_checks,
            "schema_observations": schema_observations,
            "migration_checks": migration_checks,
            "coverage_reports": [],
            "governance_results": [],
            "evidence_refs": [],
        },
        "lineage": [
            {
                "subject_type": "contract",
                "subject_id": path,
                "target_type": "git_source",
                "target": f"{path}@{head_sha}",
                "status": "RESOLVED",
                "source_sha": head_sha,
                "git_path": path,
                "project_id": "AlphaDev",
                "source_id": local_source_id,
                "evidence_ref": f"{path}@{head_sha}",
            }
            for path in sorted({r.get("contract_id") for r in contract_refs if isinstance(r.get("contract_id"), str)})
        ],
        "summary": {
            "as_of": reference_as_of,
            "last_observed": head_ts,
            "projects": [alpha_project, x2b_project],
            "sources": [
                {
                    "source_id": local_source_id,
                    "status": "OK" if git_available else "UNKNOWN",
                    "artifact_count": len(artifacts["coverage_paths"]) + (1 if artifacts["analytics_path"] else 0) + (1 if qualification else 0) + (1 if task_snapshot else 0),
                    "record_count": len(all_records),
                    "project_ids": ["AlphaDev", "X2B"],
                    "observed_at": head_ts,
                    "freshness": current_fresh,
                    "source_shas": [head_sha],
                    "evidence_refs": ["architecture/module-boundaries.json", "docs/operations/EVIDENCE_INDEX.json", "docs/operations/READINESS_GATES.md"],
                    "detail": f"Local read-only collector at HEAD {head_sha}; repo files + validators + discovered local evidence artifacts.",
                }
            ],
            "governance_gates": gates,
            "coverage": [full_cov_row],
            "contracts": alpha_project["contracts"],
            "canons": alpha_project["canons"],
            "entity_counts": entity_counts,
            "evidence_refs": ["docs/operations/EVIDENCE_INDEX.json", "docs/operations/READINESS_GATES.md"],
            "evidence_ref_count": 2,
        },
        "data_integrity": data_integrity,
    }

    # --- project extras & snapshot provenance -----------------------------------
    project_extras: dict[str, Any] = {
        "AlphaDev": {
            "runtime_status": "BLOCKED" if runtime_blocked else "UNKNOWN",
            "runtime_detail": runtime_detail,
            "qualification_verdict": qualification["verdict"] if qualification else "NOT_RUN",
            "qualification_detail": qualification["verdict_detail"] if qualification else "No qualification receipt found/provided.",
            "evidence_index_count": evidence_summary.get("count"),
            "module_count": repo_facts.get("modules"),
            "bounded_context_count": repo_facts.get("contexts"),
            "repository_dirty": dirty,
        }
    }
    if task_snapshot:
        project_extras["X2B"] = {"task_snapshot": task_snapshot}

    # --- assemble input sources -------------------------------------------------
    telemetry_label = f"local-collect:{repo_id}@{head_sha if candidate_sha else 'UNKNOWN'}"
    telemetry_src = _input_source_from_data(
        "governance_telemetry",
        telemetry_label,
        telemetry,
        observed_at=head_ts,
        source_id=local_source_id,
        detail=f"Local read-only collector snapshot of {repo_id} at HEAD {head_sha} (branch={git.get('branch') or 'UNKNOWN'}, dirty={dirty}); repo files + read-only validators + local evidence artifacts.",
    )
    telemetry_src.source_shas = [head_sha if candidate_sha else "UNKNOWN"]
    telemetry_src.candidate_shas = [head_sha if candidate_sha else "UNKNOWN"]
    telemetry_src.evidence_refs = [
        "architecture/module-boundaries.json",
        "architecture/solid-policy.json",
        "database/alphadev/ownership.json",
        "docs/operations/EVIDENCE_INDEX.json",
        "docs/operations/READINESS_GATES.md",
    ]
    telemetry_src.project_ids = ["AlphaDev", "X2B"]
    if analytics_path := artifacts.get("analytics_path"):
        analytics_src = _load_input("analytics_snapshot", analytics_path)
    else:
        analytics_src = _load_input("analytics_snapshot", None)
    coverage_srcs = [_load_input("coverage_receipt", p) for p in artifacts["coverage_paths"]] or [_load_input("coverage_receipt", None)]
    quality_srcs = [_load_input("quality_receipt", p) for p in artifacts["quality_paths"]] or [_load_input("quality_receipt", None)]
    local = {
        "notes": notes,
        "project_extras": project_extras,
        "repository_rows": repository_rows,
        "repo_measurements": repo_measurements,
        "evidence_rows": evidence_rows,
        "role_rows": role_rows,
        "agent_measurements": agent_measurements,
        "overview_measurements": overview_measurements,
        "acceptance_records": acceptance_records,
        "acceptance_measurements": acceptance_measurements,
        "blocker_items": blocker_items,
        "service_connectivity": service_connectivity,
        "repository_stale": current_fresh.get("status") == "STALE",
    }
    default_label = f"REAL LOCAL REPOSITORY SNAPSHOT {repo_id}@{head_sha[:12] if candidate_sha else 'UNKNOWN'} ({'dirty worktree' if dirty else 'clean'}) — read-only local evidence; live APIs NOT queried"
    if len(default_label) > 200:
        default_label = default_label[:199] + "…"
    dataset_label = _text_or_none(args.dataset_label, 200) if getattr(args, "dataset_label", None) is not None else default_label
    return _assemble_view_model(
        telemetry_src=telemetry_src,
        analytics_src=analytics_src,
        coverage_srcs=coverage_srcs,
        quality_srcs=quality_srcs,
        as_of=reference_as_of,
        max_age_seconds=max_age,
        dataset_label=dataset_label,
        candidate_sha=candidate_sha,
        local=local,
        execution_nodes_doc=exec_nodes_doc,
        execution_nodes_path=exec_nodes_path,
        execution_nodes_digest=exec_nodes_digest,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="alphadev_console.py",
        description="AlphaDev governance console view-model renderer and read-only loopback server (AD-07-UI).",
        epilog="Exit codes: render 0 (view model produced; missing inputs are explicit states), 1 (a provided input was INVALID; view model still states INVALID/UNKNOWN), 2 (usage/output/write error). serve 0 normal stop, 2 startup/validation error.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    render = sub.add_parser("render", help="render a deterministic console view model JSON")
    render.add_argument("--telemetry", default=None, metavar="PATH", help="governance telemetry read model JSON (tools/governance_data.py output)")
    render.add_argument("--analytics", default=None, metavar="PATH", help="optional analytics snapshot JSON (alphadev-analytics.snapshot/v1)")
    render.add_argument("--coverage-receipt", action="append", default=None, metavar="PATH", help="optional coverage receipt JSON file or directory (repeatable)")
    render.add_argument("--quality-receipt", action="append", default=None, metavar="PATH", help="optional engineering quality receipt JSON file or directory (repeatable)")
    render.add_argument("--as-of", default=None, metavar="ISO", help="reference UTC timestamp for freshness (default: telemetry as_of or latest observed_at)")
    render.add_argument("--max-age-seconds", type=int, default=None, metavar="N", help="freshness max age seconds (default: telemetry filters or 86400)")
    render.add_argument("--dataset-label", default=None, metavar="TEXT", help="explicit label for the rendered dataset (e.g. SYNTHETIC FIXTURE)")
    render.add_argument("--execution-nodes", default=None, metavar="PATH", help="optional execution-node monitoring snapshot JSON (alphadev.execution-nodes/1)")
    render.add_argument("--output", default=None, metavar="PATH", help="write deterministic JSON atomically to PATH (default: stdout)")

    serve = sub.add_parser("serve", help="serve console/ static assets and /api/view-model on loopback only")
    serve.add_argument("--view-model", required=True, metavar="PATH", help="view model JSON file or directory containing view-model.json / one JSON file")
    serve.add_argument("--host", default=DEFAULT_HOST, metavar="HOST", help="loopback host (default 127.0.0.1; allowed: 127.0.0.1, localhost, ::1)")
    serve.add_argument("--port", type=int, default=8080, metavar="PORT", help="TCP port (0 selects an ephemeral port; default 8080)")
    serve.add_argument("--console-dir", default=str(DEFAULT_CONSOLE_DIR), metavar="DIR", help="static console asset directory (default: repo console/)")
    serve.add_argument("--repo-root", default=None, metavar="PATH", help="optional local repository root for allowlisted read-only source-file drill-down (/api/source)")

    collect = sub.add_parser("collect-local", help="read-only collect real local repository + evidence data into a deterministic console view model JSON")
    collect.add_argument("--repo-root", default=".", metavar="PATH", help="local Git repository/worktree root (default: .)")
    collect.add_argument("--artifacts-dir", action="append", default=None, metavar="DIR", help="optional local artifacts directory to scan read-only (repeatable, bounded root+one level JSON)")
    collect.add_argument("--evidence-index", default=None, metavar="PATH", help="evidence index JSON (default: <repo-root>/docs/operations/EVIDENCE_INDEX.json when present)")
    collect.add_argument("--analytics", default=None, metavar="PATH", help="explicit analytics snapshot JSON override (default: discovered from evidence index/artifacts)")
    collect.add_argument("--coverage-receipt", action="append", default=None, metavar="PATH", help="explicit coverage receipt JSON (repeatable; replaces default discovery)")
    collect.add_argument("--quality-receipt", action="append", default=None, metavar="PATH", help="explicit engineering quality receipt JSON (repeatable)")
    collect.add_argument("--qualification-receipt", default=None, metavar="PATH", help="explicit governance qualification receipt JSON override")
    collect.add_argument("--xplan-snapshot", default=None, metavar="PATH", help="explicit X-Plan board snapshot JSON override")
    collect.add_argument("--data-boundaries-receipt", default=None, metavar="PATH", help="explicit data boundaries replay receipt JSON override")
    collect.add_argument("--as-of", default=None, metavar="ISO", help="reference UTC timestamp for freshness (default: deterministic latest of HEAD commit time and discovered artifact timestamps)")
    collect.add_argument("--max-age-seconds", type=int, default=None, metavar="N", help="freshness max age seconds (default 86400)")
    collect.add_argument("--dataset-label", default=None, metavar="TEXT", help="explicit label for the rendered dataset")
    collect.add_argument("--execution-nodes", default=None, metavar="PATH", help="explicit execution-node monitoring snapshot JSON override")
    collect.add_argument("--no-evidence-index", action="store_true", help="do not read docs/operations/EVIDENCE_INDEX.json or discover artifacts from it")
    collect.add_argument("--no-validators", action="store_true", help="do not run local read-only architecture/SOLID/canon/SQL validator subprocesses")
    collect.add_argument("--output", default=None, metavar="PATH", help="write deterministic JSON atomically to PATH (must be outside repo root; default: stdout)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "render":
        if args.max_age_seconds is not None and args.max_age_seconds < 0:
            sys.stderr.write("error: --max-age-seconds must be >= 0\n")
            return 2
        if args.as_of is not None and _normalize_ts(args.as_of) is None:
            sys.stderr.write("error: --as-of must be a UTC timestamp (YYYY-MM-DDTHH:MM:SSZ)\n")
            return 2
        input_paths: list[Path] = []
        if args.telemetry:
            input_paths.append(Path(args.telemetry).expanduser())
        if args.analytics:
            input_paths.append(Path(args.analytics).expanduser())
        for value in _collect_paths(args.coverage_receipt) + _collect_paths(args.quality_receipt):
            input_paths.append(value.expanduser())
        if args.output:
            output_path = Path(args.output).expanduser()
            try:
                resolved_output = output_path.resolve()
            except OSError:
                resolved_output = output_path
            for source_path in input_paths:
                try:
                    if source_path.resolve() == resolved_output:
                        sys.stderr.write("error: --output must not overwrite an input source path\n")
                        return 2
                except OSError:
                    if source_path == output_path:
                        sys.stderr.write("error: --output must not overwrite an input source path\n")
                        return 2
        try:
            view_model = build_view_model(
                telemetry_path=args.telemetry,
                analytics_path=args.analytics,
                coverage_receipt_paths=args.coverage_receipt,
                quality_receipt_paths=args.quality_receipt,
                as_of=args.as_of,
                max_age_seconds=args.max_age_seconds,
                dataset_label=args.dataset_label,
                execution_nodes_path=getattr(args, "execution_nodes", None),
            )
        except Exception as exc:  # pragma: no cover - defensive CLI boundary
            sys.stderr.write(f"error: {_sanitize(exc, 300)}\n")
            return 2
        payload = _json_bytes(view_model)
        if args.output:
            try:
                _atomic_write(Path(args.output).expanduser(), payload)
            except OSError as exc:
                sys.stderr.write(f"error: unable to write output: {_sanitize(exc, 300)}\n")
                return 2
        else:
            try:
                sys.stdout.buffer.write(payload)
                sys.stdout.buffer.flush()
            except BrokenPipeError:
                return 2
        invalid = [s for s in view_model["sources"] if s["status"] == "INVALID"]
        return 1 if invalid else 0
    if args.command == "collect-local":
        if args.max_age_seconds is not None and args.max_age_seconds < 0:
            sys.stderr.write("error: --max-age-seconds must be >= 0\n")
            return 2
        if args.as_of is not None and _normalize_ts(args.as_of) is None:
            sys.stderr.write("error: --as-of must be a UTC timestamp (YYYY-MM-DDTHH:MM:SSZ)\n")
            return 2
        repo_root = Path(args.repo_root).expanduser()
        output_path: Path | None = None
        if args.output:
            output_path = Path(args.output).expanduser()
            try:
                resolved_output = output_path.resolve()
                resolved_repo = repo_root.resolve()
                if resolved_output == resolved_repo or resolved_repo in resolved_output.parents:
                    sys.stderr.write("error: --output must be outside --repo-root (read-only repository collection)\n")
                    return 2
            except OSError:
                pass
        try:
            view_model = _collect_local_view_model(args)
        except ValueError as exc:
            sys.stderr.write(f"error: {_sanitize(exc, 300)}\n")
            return 2
        except Exception as exc:  # pragma: no cover - defensive CLI boundary
            sys.stderr.write(f"error: {_sanitize(exc, 300)}\n")
            return 2
        payload = _json_bytes(view_model)
        if output_path is not None:
            try:
                _atomic_write(output_path, payload)
            except OSError as exc:
                sys.stderr.write(f"error: unable to write output: {_sanitize(exc, 300)}\n")
                return 2
        else:
            try:
                sys.stdout.buffer.write(payload)
                sys.stdout.buffer.flush()
            except BrokenPipeError:
                return 2
        invalid = [s for s in view_model["sources"] if s["status"] == "INVALID"]
        return 1 if invalid else 0
    if args.command == "serve":
        if args.port < 0 or args.port > 65535:
            sys.stderr.write("error: --port must be between 0 and 65535\n")
            return 2
        try:
            view_model = _load_view_model_path(args.view_model)
            server = make_server(args.host, args.port, view_model, args.console_dir, repo_root=args.repo_root)
        except (ValueError, FileNotFoundError, OSError) as exc:
            sys.stderr.write(f"error: {_sanitize(exc, 300)}\n")
            return 2
        bound_host, bound_port = server.server_address[0], server.server_address[1]
        sys.stdout.write(
            f"AlphaDev Console listening on http://{bound_host}:{bound_port}/ (read-only; loopback only; Ctrl+C to stop)\n"
        )
        sys.stdout.flush()
        try:
            server.serve_forever(poll_interval=0.2)
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
