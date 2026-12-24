#!/usr/bin/env python3
"""Governance Read Model persistence adapter for PostgreSQL (AlphaDev V6-A07).

Stores and reads normalized ``alphadev.governance-telemetry/1`` read models
(``contracts/governance-telemetry.schema.json``) through the existing
``analytics`` module-owned read-model tables:

- ``analytics.projection_state``: one deterministic row
  (``projector_name = 'governance_telemetry'``) whose ``source_status`` JSONB
  holds the validated model plus provenance/metadata. Idempotent upsert on the
  primary key ``projector_name``.
- ``analytics.project_metrics``: per-project governance summary metrics
  (entity counts, gate status counts, coverage percentages, task outcomes,
  contracts/canons counts) upserted on ``(project_id, metric_id)``.

The adapter only uses the Python standard library and the optional local
``psql`` client. It never stores or prints a DSN/password, never mutates source
module tables (analytics role reads source modules only through granted
``v_analytics_*`` views), and never starts or connects to a database implicitly.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

try:
    from tools.qualification_common import canonical_json, sha256_text
except ImportError:  # pragma: no cover - direct script execution
    from qualification_common import canonical_json, sha256_text  # type: ignore[no-redef]

try:  # Supports both ``python3 -m tools.governance_store`` and direct execution.
    from tools import governance_data as _governance_data
except ImportError:  # pragma: no cover - direct script execution
    import governance_data as _governance_data  # type: ignore[no-redef]

SCHEMA = "alphadev.governance-telemetry/1"
RESULT_SCHEMA = "alphadev.governance-store-receipt/1"
PROJECTOR_NAME = "governance_telemetry"
GOVERNANCE_METRIC_PREFIX = "governance_"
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
GATE_STATUSES = (
    "PASS",
    "FAIL",
    "PARTIAL",
    "NOT_RUN",
    "UNKNOWN",
    "BLOCKED",
    "NOT_APPLICABLE",
    "STALE",
)
PROJECTION_STATUS_MAP = {"OK": "OK", "ISSUES": "PARTIAL", "UNKNOWN": "UNKNOWN"}
TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
ROLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
CREDENTIAL_PATTERNS = (
    (re.compile(r"(?i)(password|passwd|pwd)\s*=\s*([^\s;]+)"), r"\1=[REDACTED]"),
    (re.compile(r"(?i)://([^:/@\s]+):([^@\s]+)@"), r"://\1:[REDACTED]@"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/-]{8,}=*"), "Bearer [REDACTED]"),
)

PROJECTION_SELECT_SQL = """
SELECT json_build_object(
    'projector_name', projector_name,
    'watermark_at', to_char(watermark_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
    'last_event_id', last_event_id,
    'status', status,
    'source_status', source_status,
    'updated_at', to_char(updated_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
)::text
FROM analytics.projection_state
WHERE projector_name = 'governance_telemetry'
""".strip()


def _sanitize(text: Any, limit: int = 400) -> str:
    value = re.sub(r"\s+", " ", str(text if text is not None else "")).strip()
    for pattern, replacement in CREDENTIAL_PATTERNS:
        value = pattern.sub(replacement, value)
    if len(value) > limit:
        value = value[: limit - 1] + "…"
    return value


class GovernanceStoreError(RuntimeError):
    """Base error for persistence adapter failures (messages are sanitized)."""


class PsqlUnavailable(GovernanceStoreError):
    """The optional ``psql`` binary is not available (NOT_RUN/BLOCKED, not PASS)."""


class PsqlExecutionError(GovernanceStoreError):
    """A psql invocation failed; raw SQL/data are not included in the message."""

    def __init__(self, message: str, *, returncode: int | None = None) -> None:
        super().__init__(message)
        self.returncode = returncode


# ---------------------------------------------------------------------------
# Model validation and deterministic projections
# ---------------------------------------------------------------------------


def validate_model(model: Any) -> list[str]:
    """Validate a normalized governance telemetry model; return error strings."""

    errors = list(_governance_data.validate_read_model(model))
    if isinstance(model, dict):
        if model.get("schema") != SCHEMA:
            if f"schema must be {SCHEMA!r}" not in errors:
                errors.append(f"schema must be {SCHEMA!r}")
        as_of = model.get("as_of")
        if isinstance(as_of, str) and not TIMESTAMP_RE.match(as_of):
            errors.append("as_of must be a UTC Z timestamp string or null")
        summary = model.get("summary")
        if isinstance(summary, dict):
            projects = summary.get("projects")
            if not isinstance(projects, list):
                errors.append("summary.projects must be an array")
            else:
                seen: set[str] = set()
                for index, project in enumerate(projects):
                    if not isinstance(project, dict):
                        errors.append(f"summary.projects[{index}] must be an object")
                        continue
                    project_id = project.get("project_id")
                    if not isinstance(project_id, str) or not project_id.strip():
                        errors.append(f"summary.projects[{index}].project_id must be a non-empty string")
                    elif project_id in seen:
                        errors.append(f"summary.projects[{index}].project_id duplicates {project_id!r}")
                    else:
                        seen.add(project_id)
                    entity_counts = project.get("entity_counts")
                    if entity_counts is not None and not isinstance(entity_counts, dict):
                        errors.append(f"summary.projects[{index}].entity_counts must be an object")
            entity_counts = summary.get("entity_counts")
            if entity_counts is not None and not isinstance(entity_counts, dict):
                errors.append("summary.entity_counts must be an object")
        integrity = model.get("data_integrity")
        if isinstance(integrity, dict) and integrity.get("status") not in PROJECTION_STATUS_MAP:
            errors.append("data_integrity.status must be OK, ISSUES or UNKNOWN")
        try:
            canonical_model_json(model)
        except (TypeError, ValueError) as exc:
            errors.append(f"model is not stably JSON serializable: {_sanitize(exc, 120)}")
    return errors


def canonical_model_json(model: Mapping[str, Any]) -> str:
    """Return canonical deterministic JSON used for digests and persistence."""

    return canonical_json(model, ensure_ascii=True, allow_nan=False)


def model_digest(model: Mapping[str, Any]) -> str:
    """Return the SHA-256 digest of the canonical model JSON."""

    return sha256_text(canonical_model_json(model))


def projection_status(model: Mapping[str, Any]) -> str:
    """Map ``data_integrity.status`` to an ``analytics.projection_state`` status."""

    integrity = model.get("data_integrity") if isinstance(model, Mapping) else None
    raw = integrity.get("status") if isinstance(integrity, Mapping) else None
    return PROJECTION_STATUS_MAP.get(str(raw), "UNKNOWN")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _clean_slug(value: Any) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")
    return slug or "unknown"


def _project_source_sha(project: Mapping[str, Any]) -> str | None:
    shas: set[str] = set()
    for entry in project.get("source_status") or []:
        if not isinstance(entry, Mapping):
            continue
        for sha in entry.get("source_shas") or []:
            if isinstance(sha, str) and SHA40_RE.match(sha):
                shas.add(sha)
    if len(shas) == 1:
        return next(iter(shas))
    return None


def _metric_row(
    metric_id: str,
    definition: str,
    *,
    value_numeric: int | float | None = None,
    value_text: str | None = None,
    status: str = "VALUE",
    unit: str | None = None,
    sample_size: int | None = None,
    source_sha: str | None = None,
) -> dict[str, Any]:
    if status in ("UNKNOWN", "NOT_RUN", "NOT_APPLICABLE"):
        value_numeric = None
        value_text = None
    if status not in ("VALUE", "PARTIAL", "UNKNOWN", "NOT_RUN", "NOT_APPLICABLE"):
        status = "UNKNOWN"
        value_numeric = None
        value_text = None
    if value_numeric is not None and value_text is not None:
        raise ValueError(f"metric {metric_id} cannot have both numeric and text values")
    if value_numeric is not None and not _is_number(value_numeric):
        raise ValueError(f"metric {metric_id} numeric value is not finite")
    if sample_size is not None and (not _is_int(sample_size) or sample_size < 0):
        sample_size = None
    if source_sha is not None and not SHA40_RE.match(source_sha):
        source_sha = None
    return {
        "metric_id": metric_id,
        "value_numeric": value_numeric,
        "value_text": value_text,
        "status": status,
        "unit": unit,
        "sample_size": sample_size,
        "definition": definition,
        "source_sha": source_sha,
    }


def _count_metric(
    metric_id: str,
    definition: str,
    value: Any,
    *,
    unit: str,
    source_sha: str | None,
    partial: bool = False,
) -> dict[str, Any]:
    if _is_int(value) and value >= 0:
        return _metric_row(
            metric_id,
            definition,
            value_numeric=value,
            status="PARTIAL" if partial else "VALUE",
            unit=unit,
            sample_size=value,
            source_sha=source_sha,
        )
    return _metric_row(metric_id, definition, status="UNKNOWN", source_sha=source_sha)


def _task_metric(
    metric_id: str,
    definition: str,
    value: Any,
    task_status: Any,
    *,
    unit: str,
    source_sha: str | None,
) -> dict[str, Any]:
    if _is_int(value) and value >= 0:
        status = "PARTIAL" if task_status == "PARTIAL" else "VALUE"
        return _metric_row(
            metric_id,
            definition,
            value_numeric=value,
            status=status,
            unit=unit,
            sample_size=value,
            source_sha=source_sha,
        )
    return _metric_row(metric_id, definition, status="UNKNOWN", source_sha=source_sha)


def _coverage_metric(
    metric_id: str,
    metric_name: str,
    entry: Mapping[str, Any],
    *,
    source_sha: str | None,
) -> dict[str, Any]:
    coverage_status = entry.get("status")
    percent = entry.get("percent")
    report_count = entry.get("report_count")
    definition = (
        f"Coverage percent for '{metric_name}' from normalized governance telemetry "
        "summary; per-report percentages are preserved and never averaged."
    )
    if _is_number(percent):
        status = "PARTIAL" if coverage_status == "PARTIAL" else "VALUE"
        return _metric_row(
            metric_id,
            definition,
            value_numeric=round(float(percent), 4) if isinstance(percent, float) else percent,
            status=status,
            unit="percent",
            sample_size=report_count if _is_int(report_count) else None,
            source_sha=source_sha,
        )
    status = coverage_status if coverage_status in ("UNKNOWN", "NOT_RUN", "NOT_APPLICABLE") else "UNKNOWN"
    return _metric_row(metric_id, definition, status=status, unit="percent", source_sha=source_sha)


def project_metric_rows(
    model: Mapping[str, Any],
    registered_projects: Iterable[str],
    *,
    project_id_map: Mapping[str, str] | None = None,
    computed_at: str | None = None,
) -> list[dict[str, Any]]:
    """Build deterministic per-project governance metrics for a read model.

    Only projects registered in ``core.v_analytics_projects`` (passed as
    ``registered_projects``) receive rows because ``analytics.project_metrics``
    references ``core.projects``. Display project ids from telemetry (for
    example ``X2B``) may resolve through ``project_id_map`` to the registered
    core project id (for example ``x2b``); unmapped projects stay visible in
    the persisted model/provenance and are never fabricated as project metrics.
    """

    registered = {str(item) for item in registered_projects}
    mapping = {str(key): str(value) for key, value in (project_id_map or {}).items()}
    as_of = model.get("as_of")
    summary = model.get("summary") if isinstance(model.get("summary"), Mapping) else {}
    rows: list[dict[str, Any]] = []
    for project in summary.get("projects") or []:
        if not isinstance(project, Mapping):
            continue
        display_project_id = str(project.get("project_id") or "")
        project_id = mapping.get(display_project_id, display_project_id)
        if project_id not in registered:
            continue
        source_sha = _project_source_sha(project)
        project_rows: list[dict[str, Any]] = []
        entity_counts = project.get("entity_counts") if isinstance(project.get("entity_counts"), Mapping) else {}
        for entity in ENTITY_NAMES:
            project_rows.append(
                _count_metric(
                    f"governance_entity_{entity}",
                    f"Count of {entity} records in the normalized governance telemetry read model for the project.",
                    entity_counts.get(entity),
                    unit="records",
                    source_sha=source_sha,
                )
            )
        source_ids = project.get("source_ids") if isinstance(project.get("source_ids"), list) else []
        project_rows.append(
            _count_metric(
                "governance_sources_total",
                "Count of normalized telemetry sources contributing to the project summary.",
                len(source_ids),
                unit="sources",
                source_sha=source_sha,
            )
        )
        current_sources = 0
        for source_entry in project.get("source_status") or []:
            freshness = source_entry.get("freshness") if isinstance(source_entry, Mapping) else None
            if isinstance(freshness, Mapping) and freshness.get("status") == "CURRENT":
                current_sources += 1
        project_rows.append(
            _count_metric(
                "governance_sources_current_total",
                "Count of project telemetry sources whose freshness status is CURRENT.",
                current_sources,
                unit="sources",
                source_sha=source_sha,
            )
        )
        project_rows.append(
            _count_metric(
                "governance_evidence_refs_total",
                "Count of deduplicated evidence references in the project governance summary.",
                project.get("evidence_ref_count"),
                unit="refs",
                source_sha=source_sha,
            )
        )
        gates = project.get("governance_gates") if isinstance(project.get("governance_gates"), list) else None
        project_rows.append(
            _count_metric(
                "governance_gates_total",
                "Count of governance gate summary rows for the project.",
                len(gates) if gates is not None else None,
                unit="gates",
                source_sha=source_sha,
            )
        )
        if gates is not None:
            for gate_status in GATE_STATUSES:
                count = sum(
                    1
                    for gate in gates
                    if isinstance(gate, Mapping) and gate.get("status") == gate_status
                )
                project_rows.append(
                    _count_metric(
                        f"governance_gates_{_clean_slug(gate_status)}",
                        f"Count of governance gate summary rows with status {gate_status}.",
                        count,
                        unit="gates",
                        source_sha=source_sha,
                    )
                )
        else:
            for gate_status in GATE_STATUSES:
                project_rows.append(
                    _metric_row(
                        f"governance_gates_{_clean_slug(gate_status)}",
                        f"Count of governance gate summary rows with status {gate_status}.",
                        status="UNKNOWN",
                        source_sha=source_sha,
                    )
                )
        coverage_entries = project.get("coverage") if isinstance(project.get("coverage"), list) else []
        seen_coverage: set[str] = set()
        for coverage in sorted(
            (item for item in coverage_entries if isinstance(item, Mapping)),
            key=lambda item: str(item.get("metric") or ""),
        ):
            metric_name = str(coverage.get("metric") or "unknown")
            metric_id = f"governance_coverage_{_clean_slug(metric_name)}_percent"
            if metric_id in seen_coverage:
                continue
            seen_coverage.add(metric_id)
            project_rows.append(
                _coverage_metric(metric_id, metric_name, coverage, source_sha=source_sha)
            )
        task_outcomes = project.get("task_outcomes") if isinstance(project.get("task_outcomes"), Mapping) else {}
        task_status = task_outcomes.get("status")
        for key, unit, definition in (
            ("accepted_tasks", "tasks", "Accepted task count from normalized governance telemetry task outcomes."),
            ("task_records", "tasks", "Task record count from normalized governance telemetry task outcomes."),
            ("agent_runs", "runs", "Agent run count from normalized governance telemetry task outcomes."),
            ("sessions", "sessions", "Session count from normalized governance telemetry task outcomes."),
        ):
            project_rows.append(
                _task_metric(
                    f"governance_task_{key}",
                    definition,
                    task_outcomes.get(key),
                    task_status,
                    unit=unit,
                    source_sha=source_sha,
                )
            )
        contracts = project.get("contracts") if isinstance(project.get("contracts"), Mapping) else {}
        for key, definition in (
            ("contract_refs", "Contract reference count from normalized governance telemetry summary."),
            ("revisions", "Contract revision count from normalized governance telemetry summary."),
            ("consumers", "Contract consumer count from normalized governance telemetry summary."),
            ("resolved_to_git", "Contracts resolved to Git from normalized governance telemetry summary."),
            ("unresolved_lineage", "Contracts with unresolved lineage from normalized governance telemetry summary."),
        ):
            project_rows.append(
                _count_metric(
                    f"governance_contracts_{key}",
                    definition,
                    contracts.get(key),
                    unit="contracts",
                    source_sha=source_sha,
                )
            )
        canons = project.get("canons") if isinstance(project.get("canons"), Mapping) else {}
        project_rows.append(
            _count_metric(
                "governance_canons_canon_refs",
                "Canon reference count from normalized governance telemetry summary.",
                canons.get("canon_refs"),
                unit="canons",
                source_sha=source_sha,
            )
        )
        deduped: dict[str, dict[str, Any]] = {}
        for row in project_rows:
            row = dict(row)
            row["project_id"] = project_id
            row["computed_at"] = computed_at or as_of
            deduped[row["metric_id"]] = row
        rows.extend(deduped[key] for key in sorted(deduped))
    return rows


def build_provenance(
    model: Mapping[str, Any],
    *,
    digest: str | None = None,
    registered_projects: Sequence[str] = (),
    unregistered_projects: Sequence[str] = (),
    metric_ids: Sequence[str] = (),
    project_id_mapping: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Build stable provenance stored alongside the model in projection_state."""

    model_digest_value = digest or model_digest(model)
    summary = model.get("summary") if isinstance(model.get("summary"), Mapping) else {}
    sources = model.get("sources") if isinstance(model.get("sources"), list) else []
    source_ids = [str(item.get("source_id")) for item in sources if isinstance(item, Mapping) and item.get("source_id")]
    source_shas = sorted(
        {
            str(item.get("source_sha"))
            for item in sources
            if isinstance(item, Mapping) and isinstance(item.get("source_sha"), str)
        }
    )
    return {
        "schema": SCHEMA,
        "model_digest": model_digest_value,
        "as_of": model.get("as_of"),
        "filters": model.get("filters"),
        "data_integrity_status": (model.get("data_integrity") or {}).get("status")
        if isinstance(model.get("data_integrity"), Mapping)
        else None,
        "source_ids": source_ids,
        "source_shas": source_shas,
        "entity_counts": summary.get("entity_counts"),
        "evidence_ref_count": summary.get("evidence_ref_count"),
        "evidence_refs": summary.get("evidence_refs"),
        "registered_projects": sorted(set(str(item) for item in registered_projects)),
        "unregistered_projects": sorted(set(str(item) for item in unregistered_projects)),
        "project_id_mapping": {
            str(key): str(value) for key, value in sorted((project_id_mapping or {}).items())
        },
        "metric_ids": sorted(set(str(item) for item in metric_ids)),
    }


# ---------------------------------------------------------------------------
# SQL literal helpers and psql client
# ---------------------------------------------------------------------------


def _sql_text_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    text = str(value)
    if "\x00" in text:
        raise ValueError("NUL byte is not allowed in PostgreSQL text values")
    return "'" + text.replace("'", "''") + "'"


def _sql_jsonb_expr(value: Any) -> str:
    encoded = base64.b64encode(
        canonical_json(value, ensure_ascii=True, allow_nan=False).encode("utf-8")
    ).decode("ascii")
    return f"convert_from(decode('{encoded}', 'base64'), 'UTF8')::jsonb"


def _sql_timestamp(value: Any) -> str:
    if isinstance(value, str) and TIMESTAMP_RE.match(value):
        return f"{_sql_text_literal(value)}::timestamptz"
    return "NULL"


def _sql_number(value: int | float | None) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        raise ValueError("boolean is not a numeric metric value")
    if isinstance(value, int):
        return str(value)
    if not math.isfinite(float(value)):
        raise ValueError("non-finite numeric metric value")
    return repr(round(float(value), 4))


@dataclass(frozen=True)
class PsqlClient:
    """Thin optional psql wrapper; credentials are never logged or stored."""

    host: str | None = None
    port: int | None = None
    user: str | None = None
    dbname: str | None = None
    dsn: str | None = None
    role: str | None = None
    psql: str = "psql"
    timeout: int = 30

    def __post_init__(self) -> None:
        if self.role is not None and not ROLE_RE.match(self.role):
            raise ValueError("role must be a simple SQL identifier")
        if self.port is not None and not (isinstance(self.port, int) and 0 < self.port < 65536):
            raise ValueError("port must be a valid TCP/socket port number")

    def _resolve_psql(self) -> str:
        candidate = self.psql
        if os.sep in candidate:
            path = Path(candidate)
            if path.is_file() and os.access(path, os.X_OK):
                return str(path)
            raise PsqlUnavailable(f"psql binary not executable: {_sanitize(candidate, 120)}")
        resolved = shutil.which(candidate)
        if not resolved:
            raise PsqlUnavailable(f"psql binary not found: {_sanitize(candidate, 80)}")
        return resolved

    def _command(self) -> list[str]:
        command = [
            self._resolve_psql(),
            "-X",
            "-q",
            "-w",
            "-A",
            "-t",
            "-v",
            "ON_ERROR_STOP=1",
        ]
        if self.dsn:
            command.extend(["-d", self.dsn])
        else:
            if self.host:
                command.extend(["-h", self.host])
            if self.port is not None:
                command.extend(["-p", str(self.port)])
            if self.user:
                command.extend(["-U", self.user])
            if self.dbname:
                command.extend(["-d", self.dbname])
        return command

    def execute(self, sql: str, *, read_only: bool = False, single_transaction: bool = False) -> str:
        command = self._command()
        if single_transaction:
            command.append("--single-transaction")
        prefix = []
        if read_only:
            prefix.append("SET default_transaction_read_only = on;")
        if self.role:
            prefix.append(f"SET ROLE {self.role};")
        script = "\n".join(prefix + [sql])
        env = dict(os.environ)
        env.setdefault("PGCONNECT_TIMEOUT", "10")
        try:
            completed = subprocess.run(
                command,
                input=script,
                capture_output=True,
                text=True,
                check=False,
                timeout=self.timeout,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise GovernanceStoreError("psql timeout") from exc
        except OSError as exc:
            raise PsqlUnavailable(f"psql invocation failed: {type(exc).__name__}") from exc
        if completed.returncode != 0:
            detail = _sanitize((completed.stderr or "") + " " + (completed.stdout or ""), 300)
            raise PsqlExecutionError(
                f"psql failed (rc={completed.returncode}): {detail}",
                returncode=completed.returncode,
            )
        return completed.stdout or ""

    def query_json(self, sql: str) -> Any | None:
        output = self.execute(sql, read_only=True).strip()
        if not output:
            return None
        try:
            return json.loads(output)
        except json.JSONDecodeError as exc:
            raise GovernanceStoreError("psql returned invalid JSON") from exc

    def query_text(self, sql: str) -> str | None:
        output = self.execute(sql, read_only=True).strip()
        return output if output else None


# ---------------------------------------------------------------------------
# Ingestion
# ---------------------------------------------------------------------------


def _registered_projects_sql() -> str:
    return (
        "SELECT COALESCE(json_agg(project_id ORDER BY project_id), '[]'::json)::text "
        "FROM core.v_analytics_projects;"
    )


def _registered_project_rows_sql() -> str:
    return (
        "SELECT COALESCE(json_agg(row_to_json(x) ORDER BY x.project_id), '[]'::json)::text "
        "FROM (SELECT project_id, project_key, name, status FROM core.v_analytics_projects) AS x;"
    )


def registered_projects(client: PsqlClient) -> list[str]:
    result = client.query_json(_registered_projects_sql())
    if not isinstance(result, list):
        return []
    return [str(item) for item in result if isinstance(item, str)]


def registered_project_rows(client: PsqlClient) -> list[dict[str, Any]]:
    result = client.query_json(_registered_project_rows_sql())
    if not isinstance(result, list):
        return []
    return [dict(item) for item in result if isinstance(item, dict) and item.get("project_id")]


def resolve_project_ids(
    model: Mapping[str, Any], registered_rows: Sequence[Mapping[str, Any]]
) -> tuple[dict[str, str], list[str]]:
    """Resolve display telemetry project ids to registered core project ids.

    Exact ``project_id`` match wins, then exact ``project_key`` match (the core
    schema keeps stable uppercase keys such as ``X2B`` with lowercase
    ``project_id`` values), then case-insensitive ``project_id``/``project_key``
    match. Resolved mappings are recorded in provenance; unresolved projects
    remain in the persisted model and are reported explicitly.
    """

    by_id: dict[str, str] = {}
    by_key: dict[str, str] = {}
    by_lower_id: dict[str, str] = {}
    by_lower_key: dict[str, str] = {}
    for row in registered_rows:
        if not isinstance(row, Mapping):
            continue
        project_id = str(row.get("project_id") or "")
        if not project_id:
            continue
        project_key = str(row.get("project_key") or "")
        by_id[project_id] = project_id
        by_lower_id.setdefault(project_id.lower(), project_id)
        if project_key:
            by_key.setdefault(project_key, project_id)
            by_lower_key.setdefault(project_key.lower(), project_id)
    summary = model.get("summary") if isinstance(model.get("summary"), Mapping) else {}
    mapping: dict[str, str] = {}
    unregistered: list[str] = []
    display_ids = sorted(
        {
            str(project.get("project_id"))
            for project in summary.get("projects", [])
            if isinstance(project, Mapping) and project.get("project_id")
        }
    )
    for display_id in display_ids:
        resolved = (
            by_id.get(display_id)
            or by_key.get(display_id)
            or by_lower_id.get(display_id.lower())
            or by_lower_key.get(display_id.lower())
        )
        if resolved is not None:
            if resolved != display_id:
                mapping[display_id] = resolved
        else:
            unregistered.append(display_id)
    return mapping, unregistered


def _metric_insert_values(project_id: str, row: Mapping[str, Any], computed_at: str | None) -> str:
    timestamp = _sql_timestamp(computed_at or row.get("computed_at"))
    if timestamp == "NULL":
        timestamp = "now()"
    sample_size = row.get("sample_size")
    return (
        "("
        + ", ".join(
            [
                _sql_text_literal(project_id),
                _sql_text_literal(row["metric_id"]),
                _sql_number(row.get("value_numeric")),
                _sql_text_literal(row.get("value_text")),
                _sql_text_literal(row["status"]),
                _sql_text_literal(row.get("unit")),
                str(sample_size) if isinstance(sample_size, int) and not isinstance(sample_size, bool) else "NULL",
                _sql_text_literal(row["definition"]),
                _sql_text_literal(row.get("source_sha")),
                timestamp,
            ]
        )
        + ")"
    )


def _build_ingest_sql(
    model: Mapping[str, Any],
    *,
    digest: str,
    status: str,
    payload: Mapping[str, Any],
    metric_rows: Sequence[Mapping[str, Any]],
    model_projects: Sequence[str],
    computed_at: str | None,
) -> str:
    as_of = model.get("as_of")
    timestamp = _sql_timestamp(as_of)
    updated_sql = timestamp if timestamp != "NULL" else "now()"
    parts = [
        "INSERT INTO analytics.projection_state "
        "(projector_name, watermark_at, last_event_id, status, source_status, updated_at) "
        f"VALUES ({_sql_text_literal(PROJECTOR_NAME)}, {timestamp}, {_sql_text_literal(digest)}, "
        f"{_sql_text_literal(status)}, {_sql_jsonb_expr(payload)}, {updated_sql}) "
        "ON CONFLICT (projector_name) DO UPDATE SET "
        "watermark_at = EXCLUDED.watermark_at, "
        "last_event_id = EXCLUDED.last_event_id, "
        "status = EXCLUDED.status, "
        "source_status = EXCLUDED.source_status, "
        "updated_at = EXCLUDED.updated_at;"
    ]
    if metric_rows:
        values = ",\n".join(_metric_insert_values(row["project_id"], row, computed_at or as_of) for row in metric_rows)
        parts.append(
            "INSERT INTO analytics.project_metrics "
            "(project_id, metric_id, value_numeric, value_text, status, unit, sample_size, definition, source_sha, computed_at) "
            "VALUES\n" + values + "\n"
            "ON CONFLICT (project_id, metric_id) DO UPDATE SET "
            "value_numeric = EXCLUDED.value_numeric, "
            "value_text = EXCLUDED.value_text, "
            "status = EXCLUDED.status, "
            "unit = EXCLUDED.unit, "
            "sample_size = EXCLUDED.sample_size, "
            "definition = EXCLUDED.definition, "
            "source_sha = EXCLUDED.source_sha, "
            "computed_at = EXCLUDED.computed_at;"
        )
        # Remove governance metrics that are no longer produced for model projects.
        grouped: dict[str, set[str]] = {}
        for row in metric_rows:
            grouped.setdefault(row["project_id"], set()).add(row["metric_id"])
        for project_id in sorted(grouped):
            array_items = ", ".join(_sql_text_literal(metric_id) for metric_id in sorted(grouped[project_id]))
            parts.append(
                "DELETE FROM analytics.project_metrics "
                f"WHERE project_id = {_sql_text_literal(project_id)} "
                "AND metric_id LIKE 'governance\\_%' ESCAPE '\\' "
                f"AND NOT (metric_id = ANY(ARRAY[{array_items}]::text[]));"
            )
    if model_projects:
        # Clear governance metrics for projects that are absent from the newly
        # ingested model snapshot. An empty array clears all governance metrics.
        project_array = ", ".join(_sql_text_literal(project_id) for project_id in sorted(set(model_projects)))
        parts.append(
            "DELETE FROM analytics.project_metrics "
            "WHERE metric_id LIKE 'governance\\_%' ESCAPE '\\' "
            f"AND NOT (project_id = ANY(ARRAY[{project_array}]::text[]));"
        )
    else:
        parts.append(
            "DELETE FROM analytics.project_metrics "
            "WHERE metric_id LIKE 'governance\\_%' ESCAPE '\\';"
        )
    return "\n".join(parts) + "\n"


def ingest_read_model(client: PsqlClient, model: Mapping[str, Any]) -> dict[str, Any]:
    """Idempotently persist a normalized governance telemetry read model."""

    errors = validate_model(model)
    if errors:
        raise ValueError("invalid governance telemetry model: " + "; ".join(errors[:5]))
    if not isinstance(model, Mapping):
        raise ValueError("model must be an object")
    canonical = canonical_model_json(model)
    digest = sha256_text(canonical)
    status = projection_status(model)
    project_rows = registered_project_rows(client)
    registered = sorted({str(row["project_id"]) for row in project_rows})
    registered_set = set(registered)
    project_id_mapping, unregistered = resolve_project_ids(model, project_rows)
    metric_rows = project_metric_rows(
        model,
        registered_set,
        project_id_map=project_id_mapping,
        computed_at=model.get("as_of"),
    )
    metric_projects = sorted({str(row["project_id"]) for row in metric_rows})
    provenance = build_provenance(
        model,
        digest=digest,
        registered_projects=registered,
        unregistered_projects=unregistered,
        metric_ids=[row["metric_id"] for row in metric_rows],
        project_id_mapping=project_id_mapping,
    )
    payload = {
        "schema": SCHEMA,
        "model_digest": digest,
        "provenance": provenance,
        "model": model,
    }
    sql = _build_ingest_sql(
        model,
        digest=digest,
        status=status,
        payload=payload,
        metric_rows=metric_rows,
        model_projects=metric_projects,
        computed_at=model.get("as_of"),
    )
    client.execute(sql, single_transaction=True)
    return {
        "schema": RESULT_SCHEMA,
        "status": "PASS",
        "operation": "ingest",
        "projector_name": PROJECTOR_NAME,
        "model_digest": digest,
        "watermark_at": model.get("as_of"),
        "projection_status": status,
        "metrics_upserted": len(metric_rows),
        "metric_ids": sorted({row["metric_id"] for row in metric_rows}),
        "registered_projects": registered,
        "unregistered_projects": unregistered,
        "project_id_mapping": project_id_mapping,
    }


def load_model_file(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"cannot read model file: {type(exc).__name__}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"model file is not valid JSON: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise ValueError("model file root must be a JSON object")
    return data


def ingest_file(client: PsqlClient, path: str | Path) -> dict[str, Any]:
    return ingest_read_model(client, load_model_file(path))


# ---------------------------------------------------------------------------
# Stable read API / queries for Console and Dashboard
# ---------------------------------------------------------------------------


def _parse_metric_numeric(text: Any, unit: Any) -> int | float | None:
    if text is None:
        return None
    try:
        from decimal import Decimal

        value = Decimal(str(text))
    except Exception:  # pragma: no cover - defensive
        return None
    if unit == "percent":
        return float(value)
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def read_projection(client: PsqlClient) -> dict[str, Any] | None:
    """Return the persisted governance projection (metadata, provenance, model)."""

    output = client.query_json(PROJECTION_SELECT_SQL)
    if not isinstance(output, dict):
        return None
    source_status = output.get("source_status")
    if not isinstance(source_status, dict):
        source_status = {}
    return {
        "projector_name": output.get("projector_name"),
        "watermark_at": output.get("watermark_at"),
        "last_event_id": output.get("last_event_id"),
        "status": output.get("status"),
        "updated_at": output.get("updated_at"),
        "model_digest": source_status.get("model_digest"),
        "provenance": source_status.get("provenance")
        if isinstance(source_status.get("provenance"), dict)
        else None,
        "model": source_status.get("model") if isinstance(source_status.get("model"), dict) else None,
    }


def read_model(client: PsqlClient) -> dict[str, Any] | None:
    projection = read_projection(client)
    if projection is None:
        return None
    model = projection.get("model")
    return model if isinstance(model, dict) else None


def read_summary(client: PsqlClient, project_id: str | None = None) -> dict[str, Any] | None:
    """Read the dashboard summary (global or a single project) via JSONB SQL."""

    if project_id is None:
        sql = (
            "SELECT COALESCE((SELECT source_status->'model'->'summary' "
            "FROM analytics.projection_state WHERE projector_name = 'governance_telemetry'), "
            "'null'::jsonb)::text;"
        )
        result = client.query_json(sql)
        return result if isinstance(result, dict) else None
    sql = (
        "SELECT COALESCE(("
        "SELECT p "
        "FROM analytics.projection_state AS ps "
        "CROSS JOIN LATERAL jsonb_array_elements("
        "COALESCE(ps.source_status->'model'->'summary'->'projects', '[]'::jsonb)"
        ") AS p "
        f"WHERE ps.projector_name = 'governance_telemetry' "
        f"AND lower(p->>'project_id') = lower({_sql_text_literal(project_id)}) "
        "ORDER BY p->>'project_id' LIMIT 1), 'null'::jsonb)::text;"
    )
    result = client.query_json(sql)
    return result if isinstance(result, dict) else None


def _resolve_project_id_for_read(client: PsqlClient, project_id: str) -> str:
    """Map a display telemetry project id (e.g. X2B) to the persisted core id."""

    literal = _sql_text_literal(project_id)
    sql = (
        "SELECT COALESCE(("
        "SELECT source_status->'provenance'->'project_id_mapping'->>"
        f"{literal} FROM analytics.projection_state "
        "WHERE projector_name = 'governance_telemetry'), "
        f"{literal})::text;"
    )
    resolved = client.query_text(sql)
    return str(resolved) if isinstance(resolved, str) and resolved else project_id


def read_project_metrics(
    client: PsqlClient,
    project_id: str,
    *,
    metric_prefix: str | None = GOVERNANCE_METRIC_PREFIX,
) -> list[dict[str, Any]]:
    """Read persisted project metrics ordered by metric_id."""

    resolved = _resolve_project_id_for_read(client, project_id)
    conditions = [f"project_id = {_sql_text_literal(resolved)}"]
    if metric_prefix:
        escaped = metric_prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions.append(f"metric_id LIKE {_sql_text_literal(escaped + '%')} ESCAPE '\\'")
    where = " AND ".join(conditions)
    sql = (
        "SELECT COALESCE(json_agg(row_to_json(m) ORDER BY m.metric_id), '[]'::json)::text "
        "FROM ("
        "SELECT project_id, metric_id, value_numeric::text AS value_numeric, value_text, "
        "status, unit, sample_size, definition, source_sha, "
        "to_char(computed_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"') AS computed_at "
        f"FROM analytics.project_metrics WHERE {where}"
        ") AS m;"
    )
    rows = client.query_json(sql)
    if not isinstance(rows, list):
        return []
    normalized: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        item = dict(row)
        item["value_numeric"] = _parse_metric_numeric(item.get("value_numeric"), item.get("unit"))
        normalized.append(item)
    return normalized


def expected_metric_rows_for(
    model: Mapping[str, Any],
    registered_projects: Iterable[str],
    *,
    project_id_map: Mapping[str, str] | None = None,
    computed_at: str | None = None,
) -> list[dict[str, Any]]:
    """Return expected read-back rows for exact persistence comparisons."""

    rows = project_metric_rows(
        model,
        registered_projects,
        project_id_map=project_id_map,
        computed_at=computed_at,
    )
    expected: list[dict[str, Any]] = []
    for row in rows:
        expected.append(
            {
                "project_id": row["project_id"],
                "metric_id": row["metric_id"],
                "value_numeric": row["value_numeric"],
                "value_text": row["value_text"],
                "status": row["status"],
                "unit": row["unit"],
                "sample_size": row["sample_size"],
                "definition": row["definition"],
                "source_sha": row["source_sha"],
                "computed_at": row["computed_at"],
            }
        )
    return sorted(expected, key=lambda item: (item["project_id"], item["metric_id"]))


def verify_read_model_consistency(client: PsqlClient) -> dict[str, Any]:
    """Verify digest, provenance, model validity and metric projection consistency."""

    projection = read_projection(client)
    if projection is None:
        return {"status": "NOT_RUN", "reason": "no governance_telemetry projection persisted"}
    model = projection.get("model")
    provenance = projection.get("provenance")
    errors: list[str] = []
    if not isinstance(model, dict):
        errors.append("persisted model missing or not an object")
        return {
            "status": "FAIL",
            "errors": errors,
            "projector_name": PROJECTOR_NAME,
        }
    validation_errors = validate_model(model)
    if validation_errors:
        errors.extend(validation_errors[:5])
    digest = model_digest(model)
    digest_matches = digest == projection.get("last_event_id") and (
        not isinstance(provenance, dict) or provenance.get("model_digest") == digest
    )
    if not digest_matches:
        errors.append("persisted model digest does not match last_event_id/provenance")
    project_rows = registered_project_rows(client)
    registered = {str(row["project_id"]) for row in project_rows}
    stored_mapping = (
        provenance.get("project_id_mapping")
        if isinstance(provenance, Mapping) and isinstance(provenance.get("project_id_mapping"), Mapping)
        else None
    )
    if isinstance(stored_mapping, Mapping):
        project_id_mapping = {str(k): str(v) for k, v in stored_mapping.items()}
    else:
        project_id_mapping, _ = resolve_project_ids(model, project_rows)
    expected_computed_at = model.get("as_of") or projection.get("updated_at")
    expected_rows = expected_metric_rows_for(
        model,
        registered,
        project_id_map=project_id_mapping,
        computed_at=expected_computed_at,
    )
    expected_by_project: dict[str, dict[str, dict[str, Any]]] = {}
    for row in expected_rows:
        expected_by_project.setdefault(row["project_id"], {})[row["metric_id"]] = row
    observed_project_ids_result = client.query_json(
        "SELECT COALESCE(json_agg(DISTINCT project_id ORDER BY project_id), '[]'::json)::text "
        "FROM analytics.project_metrics WHERE metric_id LIKE 'governance\\_%' ESCAPE '\\';"
    )
    observed_project_ids = (
        {str(item) for item in observed_project_ids_result}
        if isinstance(observed_project_ids_result, list)
        else set()
    )
    projects_to_check = sorted(set(expected_by_project) | observed_project_ids)
    metrics_observed = 0
    missing: list[str] = []
    unexpected: list[str] = []
    mismatched: list[str] = []
    for project_id in projects_to_check:
        observed_rows = {
            row["metric_id"]: row
            for row in read_project_metrics(client, project_id)
            if isinstance(row, dict)
        }
        metrics_observed += len(observed_rows)
        expected_project = expected_by_project.get(project_id, {})
        expected_ids = set(expected_project)
        observed_ids = set(observed_rows)
        missing.extend(f"{project_id}:{metric}" for metric in sorted(expected_ids - observed_ids))
        unexpected.extend(f"{project_id}:{metric}" for metric in sorted(observed_ids - expected_ids))
        for metric_id in sorted(expected_ids & observed_ids):
            expected_row = expected_project[metric_id]
            observed_row = observed_rows[metric_id]
            comparable_fields = (
                "project_id",
                "metric_id",
                "value_numeric",
                "value_text",
                "status",
                "unit",
                "sample_size",
                "definition",
                "source_sha",
                "computed_at",
            )
            if any(observed_row.get(field) != expected_row.get(field) for field in comparable_fields):
                mismatched.append(f"{project_id}:{metric_id}")
    if missing or unexpected or mismatched:
        errors.append(
            f"metric projection inconsistency: missing={len(missing)} unexpected={len(unexpected)} mismatched={len(mismatched)}"
        )
    provenance_ok = isinstance(provenance, dict) and provenance.get("model_digest") == digest
    if not provenance_ok:
        errors.append("provenance missing or digest differs")
    status = "PASS" if not errors else "FAIL"
    return {
        "status": status,
        "errors": errors,
        "projector_name": PROJECTOR_NAME,
        "model_digest": digest,
        "digest_matches": digest_matches,
        "provenance_matches": provenance_ok,
        "model_valid": not validation_errors,
        "projects_checked": projects_to_check,
        "metrics_expected": len(expected_rows),
        "metrics_observed": metrics_observed,
        "missing_metrics": missing,
        "unexpected_metrics": unexpected,
        "mismatched_metrics": mismatched,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _add_connection_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--host", default=None, help="PostgreSQL host or Unix socket directory")
    parser.add_argument("--port", type=int, default=None, help="PostgreSQL port/socket number")
    parser.add_argument("--user", default=None, help="PostgreSQL user")
    parser.add_argument("--dbname", default=None, help="PostgreSQL database")
    parser.add_argument("--dsn", default=None, help="explicit psql connection string (never stored or printed)")
    parser.add_argument("--role", default=None, help="runtime module role to SET ROLE to")
    parser.add_argument("--psql", default="psql", help="psql binary path or name")
    parser.add_argument("--timeout", type=int, default=30, help="psql timeout seconds")


def _client_from_args(args: argparse.Namespace) -> PsqlClient:
    return PsqlClient(
        host=args.host,
        port=args.port,
        user=args.user,
        dbname=args.dbname,
        dsn=args.dsn,
        role=args.role,
        psql=args.psql,
        timeout=args.timeout,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="governance_store",
        description="Persist/read alphadev.governance-telemetry/1 via PostgreSQL analytics read-model tables.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_ingest = sub.add_parser("ingest", help="idempotently ingest a governance telemetry JSON read model")
    p_ingest.add_argument("model", help="path to alphadev.governance-telemetry/1 JSON")
    _add_connection_arguments(p_ingest)
    p_ingest.add_argument("--json", action="store_true", dest="as_json")

    p_show = sub.add_parser("show", help="show the persisted governance projection")
    _add_connection_arguments(p_show)
    p_show.add_argument("--json", action="store_true", dest="as_json")

    p_summary = sub.add_parser("summary", help="show global or per-project governance summary")
    _add_connection_arguments(p_summary)
    p_summary.add_argument("--project", default=None)
    p_summary.add_argument("--json", action="store_true", dest="as_json")

    p_metrics = sub.add_parser("metrics", help="show persisted governance metrics for a project")
    _add_connection_arguments(p_metrics)
    p_metrics.add_argument("--project", required=True)
    p_metrics.add_argument("--json", action="store_true", dest="as_json")

    p_verify = sub.add_parser("verify", help="verify persisted model/provenance/metric consistency")
    _add_connection_arguments(p_verify)
    p_verify.add_argument("--json", action="store_true", dest="as_json")
    return parser


def _emit(payload: Any, *, as_json: bool) -> None:
    if as_json:
        sys.stdout.write(json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n")
        return
    sys.stdout.write(json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    client = _client_from_args(args)
    try:
        if args.command == "ingest":
            result = ingest_file(client, args.model)
            _emit(result, as_json=args.as_json)
            return 0
        if args.command == "show":
            result = read_projection(client)
            _emit({"status": "FOUND" if result is not None else "NOT_RUN", "projection": result}, as_json=args.as_json)
            return 0 if result is not None else 2
        if args.command == "summary":
            result = read_summary(client, args.project)
            _emit({"status": "FOUND" if result is not None else "NOT_RUN", "summary": result}, as_json=args.as_json)
            return 0 if result is not None else 2
        if args.command == "metrics":
            result = read_project_metrics(client, args.project)
            _emit({"status": "PASS", "project_id": args.project, "metrics": result}, as_json=args.as_json)
            return 0
        if args.command == "verify":
            result = verify_read_model_consistency(client)
            _emit(result, as_json=args.as_json)
            return 0 if result.get("status") == "PASS" else 1
    except PsqlUnavailable as exc:
        sys.stderr.write(json.dumps({"status": "NOT_RUN", "error": _sanitize(exc)}) + "\n")
        return 2
    except (GovernanceStoreError, ValueError) as exc:
        sys.stderr.write(json.dumps({"status": "FAIL", "error": _sanitize(exc)}) + "\n")
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
