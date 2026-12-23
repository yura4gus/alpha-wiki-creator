#!/usr/bin/env python3
"""AD-01-DATA-BOUNDARIES: static data-boundary validator and disposable PostgreSQL replay.

Stdlib-only Python 3.15 tool. It validates the AlphaDev module-owned PostgreSQL
design (8 schemas, ownership contract, migrations, roles/grants, constraints)
and can optionally replay the SQL against a NEW disposable local PostgreSQL
cluster created under an explicit temp directory. It never connects to an
existing PostgreSQL server and never mutates production systems.

Exit codes: 0=PASS, 1=FAIL, 2=NOT_RUN/PARTIAL/BLOCKED/UNKNOWN.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

TASK_ID = "AD-01-DATA-BOUNDARIES"
RECEIPT_SCHEMA = "alphadev.data-boundaries.receipt/v1"
OWNERSHIP_SCHEMA = "alphadev.data-ownership/v1"
PROJECT = "AlphaDev"

REQUIRED_MODULES = (
    "core",
    "governance",
    "factory",
    "context",
    "knowledge",
    "quality",
    "analytics",
    "integrations",
)

MODULE_ROLES = {name: f"alphadev_{name}" for name in REQUIRED_MODULES}
ROLE_TO_MODULE = {role: module for module, role in MODULE_ROLES.items()}

REQUIRED_TABLES: dict[str, dict[str, tuple[str, ...]]] = {
    "core": {
        "projects": ("project_id", "project_key", "name", "status", "created_at", "updated_at"),
        "repositories": (
            "repository_id", "project_id", "provider", "external_id", "full_path",
            "default_branch", "created_at",
        ),
        "external_task_refs": (
            "task_ref_id", "project_id", "provider", "workspace_key", "project_key",
            "external_task_id", "identifier", "board_ref", "observed_at",
        ),
    },
    "governance": {
        "canons": (
            "canon_id", "project_id", "scope", "kind", "path", "title", "status", "created_at",
        ),
        "contracts": (
            "contract_id", "canon_id", "schema_id", "version", "path", "status",
            "content_sha256", "created_at",
        ),
        "contract_revisions": (
            "revision_id", "contract_id", "revision_no", "content_sha256", "source_path",
            "source_sha", "created_at",
        ),
        "consumers": (
            "consumer_id", "contract_id", "consumer_name", "consumer_kind", "declared_path",
            "created_at",
        ),
        "checks": (
            "check_id", "canon_id", "contract_id", "check_key", "status", "source_sha",
            "evidence_ref", "observed_at",
        ),
        "exceptions": (
            "exception_id", "project_id", "class", "disposition", "component", "failed_gate",
            "owner_action", "status", "evidence_ref", "opened_at", "resolved_at",
        ),
        "evidence_refs": (
            "evidence_id", "project_id", "task_ref_id", "kind", "reference", "sha256",
            "source_sha", "observed_at", "freshness_status",
        ),
    },
    "factory": {
        "model_profiles": (
            "model_profile_id", "provider", "model_id", "variant", "reasoning_profile",
            "created_at",
        ),
        "roles": ("role_key", "description"),
        "agents": ("agent_id", "project_id", "display_key", "agent_kind", "status", "created_at"),
        "teams": ("team_id", "project_id", "name", "created_at"),
        "team_members": ("team_id", "agent_id", "role_key", "joined_at"),
        "runs": (
            "run_id", "project_id", "task_ref_id", "agent_id", "team_id", "workflow_id",
            "status", "base_sha", "head_sha", "started_at", "ended_at", "created_at",
        ),
        "sessions": (
            "session_id", "run_id", "parent_session_id", "agent_id", "model_profile_id",
            "provider", "source_session_id", "role_key", "started_at", "ended_at", "created_at",
        ),
        "acceptance_refs": (
            "acceptance_ref_id", "project_id", "task_ref_id", "run_id", "receipt_id",
            "receipt_kind", "receipt_ref", "verdict", "recorded_at",
        ),
    },
    "context": {
        "checkpoints": (
            "checkpoint_id", "project_id", "repository_id", "run_id", "session_id",
            "checkpoint_key", "branch", "head_sha", "worktree_ref", "status", "created_at",
        ),
        "context_snapshots": (
            "snapshot_id", "snapshot_key", "project_id", "task_ref_id", "run_id",
            "session_id", "content_sha256", "byte_size", "source_count", "sources_json",
            "freshness", "captured_at",
        ),
        "git_cursors": (
            "cursor_id", "repository_id", "ref_name", "observed_sha", "previous_sha",
            "source", "observed_at",
        ),
    },
    "knowledge": {
        "documents": (
            "document_id", "project_id", "path", "kind", "title", "status", "created_at",
            "updated_at",
        ),
        "revisions": (
            "revision_id", "document_id", "revision_no", "content_sha256", "source_sha",
            "author_kind", "created_at",
        ),
        "provenance": (
            "provenance_id", "revision_id", "source_kind", "source_ref", "source_sha",
            "sha256", "extracted_at", "confirmed",
        ),
        "known_errors": (
            "error_id", "project_id", "signature", "summary", "prevention", "status",
            "source_sha", "evidence_ref", "created_at", "updated_at",
        ),
    },
    "quality": {
        "quality_receipts": (
            "receipt_id", "project_id", "task_ref_id", "run_id", "schema_version",
            "source_sha", "candidate_sha", "quality_verdict", "resource_verdict",
            "overall_verdict", "receipt_json", "receipt_sha256", "observed_at",
        ),
        "metric_results": (
            "receipt_id", "metric_id", "status", "value_text", "unit", "rationale",
        ),
        "critical_gate_results": ("receipt_id", "gate_name", "status", "rationale"),
        "test_runs": (
            "test_run_id", "project_id", "run_id", "source_sha", "suite", "status",
            "passed_tests", "failed_tests", "skipped_tests", "total_tests", "duration_ms",
            "observed_at",
        ),
        "coverage_reports": (
            "coverage_id", "report_key", "project_id", "run_id", "source_sha", "scope_path",
            "line_coverage_pct", "branch_coverage_pct", "observed_at",
        ),
        "acceptance_evidence": (
            "acceptance_id", "project_id", "task_ref_id", "receipt_id", "evidence_kind",
            "evidence_ref", "source_sha", "verification_status", "accepted", "observed_at",
        ),
    },
    "analytics": {
        "projection_state": (
            "projector_name", "watermark_at", "last_event_id", "status", "source_status",
            "updated_at",
        ),
        "project_metrics": (
            "project_id", "metric_id", "value_numeric", "value_text", "status", "unit",
            "sample_size", "definition", "source_sha", "computed_at",
        ),
    },
    "integrations": {
        "external_bindings": (
            "binding_id", "project_id", "provider", "binding_key", "external_ref",
            "direction", "enabled", "created_at", "updated_at",
        ),
        "webhook_events": (
            "webhook_event_id", "provider", "delivery_id", "event_type", "payload_sha256",
            "status", "received_at", "processed_at",
        ),
        "ingestion_events": (
            "event_id", "source_kind", "source_event_id", "idempotency_key", "project_id",
            "payload_sha256", "status", "observed_at", "processed_at",
        ),
        "ingestion_cursors": (
            "cursor_id", "source_kind", "cursor_key", "watermark_at", "last_event_id",
            "updated_at",
        ),
    },
}

REQUIRED_IDEMPOTENCY: dict[str, tuple[tuple[str, ...], ...]] = {
    "integrations.webhook_events": (("provider", "delivery_id"),),
    "integrations.ingestion_events": (("source_kind", "source_event_id"), ("idempotency_key",)),
    "integrations.ingestion_cursors": (("source_kind", "cursor_key"),),
    "analytics.project_metrics": (("project_id", "metric_id"),),
    "analytics.projection_state": (("projector_name",),),
    "quality.quality_receipts": (("receipt_sha256",),),
    "factory.sessions": (("provider", "source_session_id"),),
    "context.git_cursors": (("repository_id", "ref_name", "observed_sha"),),
}

FORBIDDEN_TASK_REF_COLUMNS = frozenset({
    "status", "task_status", "column", "column_name", "board_column", "state_type",
    "assignee", "assignee_id", "backlog_order", "priority", "completed_at",
    "started_at", "archived", "roadmap_id", "milestone_id",
})

WRITE_PRIVILEGES = frozenset({"INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER", "ALL"})

CHECK_ORDER = (
    "git.exact_sha",
    "contract.ownership_schema",
    "boundaries.required_modules_tables_columns",
    "migrations.naming_order",
    "sql.structure",
    "sql.xplan_task_authority",
    "sql.idempotency_constraints",
    "sql.transaction_sensitive_constraints",
    "grants.least_privilege",
    "cross_module.ownership",
    "docs.erd_matrix",
    "security.no_secret_material",
    "replay.postgres_binaries",
    "replay.disposable_cluster",
    "replay.apply_roles_migrations_grants",
    "replay.role_privileges",
    "replay.cross_module_write_denied",
    "replay.idempotent_upserts",
    "replay.quality_deferred_constraint",
    "replay.read_model_consistency",
    "replay.cleanup",
)

SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (re.compile(r"\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{8,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "[REDACTED_SLACK_TOKEN]"),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 [REDACTED]"),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret|password)\b"
            r"\s*([=:])\s*(\"[^\"]*\"|'[^']*'|[^\s,;]+)"
        ),
        r"\1\2[REDACTED]",
    ),
)

SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SHA64_RE = re.compile(r"^[0-9a-f]{64}$")
MIGRATION_NAME_RE = re.compile(r"^(?P<module>[a-z_]+)/migrations/(?P<prefix>[0-9]{4})_(?P<slug>[a-z0-9_]+)\.sql$")
MIGRATION_FILE_RE = re.compile(r"^(?P<prefix>[0-9]{4})_(?P<slug>[a-z0-9_]+)\.sql$")


@dataclass(frozen=True)
class Finding:
    check: str
    code: str
    path: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"check": self.check, "code": self.code, "path": self.path, "message": self.message}


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def redact_text(text: str) -> str:
    value = str(text)
    for pattern, replacement in SECRET_PATTERNS:
        value = pattern.sub(replacement, value)
    return value


def sanitize_payload(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, list):
        return [sanitize_payload(item) for item in value]
    if isinstance(value, dict):
        return {str(key): sanitize_payload(item) for key, item in value.items()}
    return value


# ---------------------------------------------------------------------------
# Minimal JSON Schema validator (only constructs used by the ownership contract)
# ---------------------------------------------------------------------------


def _json_type_matches(instance: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(instance, dict)
    if expected == "array":
        return isinstance(instance, list)
    if expected == "string":
        return isinstance(instance, str)
    if expected == "integer":
        return isinstance(instance, int) and not isinstance(instance, bool)
    if expected == "number":
        return isinstance(instance, (int, float)) and not isinstance(instance, bool)
    if expected == "boolean":
        return isinstance(instance, bool)
    if expected == "null":
        return instance is None
    return True


def _resolve_ref(ref: str, root_schema: dict[str, Any]) -> dict[str, Any]:
    if not ref.startswith("#/"):
        raise ValueError(f"unsupported JSON schema ref: {ref}")
    node: Any = root_schema
    for part in ref[2:].split("/"):
        node = node[part]
    if not isinstance(node, dict):
        raise ValueError(f"JSON schema ref does not resolve to object: {ref}")
    return node


def validate_json_schema(
    instance: Any,
    schema: dict[str, Any],
    root_schema: dict[str, Any] | None = None,
    path: str = "$",
) -> list[str]:
    root = schema if root_schema is None else root_schema
    problems: list[str] = []
    if "$ref" in schema:
        resolved = _resolve_ref(schema["$ref"], root)
        problems.extend(validate_json_schema(instance, resolved, root, path))
        # Continue with sibling keywords if any.
        siblings = {key: value for key, value in schema.items() if key != "$ref"}
        if siblings:
            problems.extend(validate_json_schema(instance, siblings, root, path))
        return problems

    expected_type = schema.get("type")
    if expected_type is not None:
        types = expected_type if isinstance(expected_type, list) else [expected_type]
        if not any(_json_type_matches(instance, item) for item in types):
            return [f"{path}: expected type {expected_type!r}, got {type(instance).__name__}"]

    if "const" in schema and instance != schema["const"]:
        problems.append(f"{path}: expected const {schema['const']!r}, got {instance!r}")
    if "enum" in schema and instance not in schema["enum"]:
        problems.append(f"{path}: value {instance!r} not in enum {schema['enum']!r}")

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            problems.append(f"{path}: string shorter than minLength {schema['minLength']}")
        if "pattern" in schema and re.search(schema["pattern"], instance) is None:
            problems.append(f"{path}: string does not match pattern {schema['pattern']!r}")

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            problems.append(f"{path}: value {instance} below minimum {schema['minimum']}")

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            problems.append(f"{path}: array shorter than minItems {schema['minItems']}")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            problems.append(f"{path}: array longer than maxItems {schema['maxItems']}")
        if schema.get("uniqueItems"):
            seen: set[str] = set()
            for index, item in enumerate(instance):
                key = json.dumps(item, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                if key in seen:
                    problems.append(f"{path}[{index}]: duplicate array item")
                seen.add(key)
        if "items" in schema and isinstance(schema["items"], dict):
            for index, item in enumerate(instance):
                problems.extend(validate_json_schema(item, schema["items"], root, f"{path}[{index}]"))

    if isinstance(instance, dict):
        required = schema.get("required", [])
        for key in required:
            if key not in instance:
                problems.append(f"{path}: missing required property {key!r}")
        properties = schema.get("properties", {})
        for key, subschema in properties.items():
            if key in instance and isinstance(subschema, dict):
                problems.extend(validate_json_schema(instance[key], subschema, root, f"{path}.{key}"))
        additional = schema.get("additionalProperties", True)
        for key in instance:
            if key in properties or key in required:
                continue
            if additional is False:
                problems.append(f"{path}: additional property {key!r} is not allowed")
            elif isinstance(additional, dict):
                problems.extend(validate_json_schema(instance[key], additional, root, f"{path}.{key}"))
    return problems


# ---------------------------------------------------------------------------
# SQL text and DDL/ACL parsing
# ---------------------------------------------------------------------------


def strip_sql_comments(sql: str) -> str:
    out: list[str] = []
    index = 0
    length = len(sql)
    while index < length:
        char = sql[index]
        if char == "'":
            out.append(char)
            index += 1
            while index < length:
                current = sql[index]
                out.append(current)
                if current == "'":
                    if index + 1 < length and sql[index + 1] == "'":
                        out.append("'")
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        if char == '"':
            out.append(char)
            index += 1
            while index < length:
                current = sql[index]
                out.append(current)
                if current == '"':
                    if index + 1 < length and sql[index + 1] == '"':
                        out.append('"')
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        if char == "-" and index + 1 < length and sql[index + 1] == "-":
            index += 2
            while index < length and sql[index] != "\n":
                index += 1
            out.append("\n")
            continue
        if char == "/" and index + 1 < length and sql[index + 1] == "*":
            index += 2
            while index + 1 < length and not (sql[index] == "*" and sql[index + 1] == "/"):
                if sql[index] == "\n":
                    out.append("\n")
                index += 1
            index += 2
            out.append(" ")
            continue
        if char == "$":
            match = re.match(r"\$[A-Za-z_]*\$", sql[index:])
            if match:
                tag = match.group(0)
                end = sql.find(tag, index + len(tag))
                if end != -1:
                    out.append(sql[index:end + len(tag)])
                    index = end + len(tag)
                    continue
        out.append(char)
        index += 1
    return "".join(out)


def split_sql_statements(sql: str) -> list[str]:
    cleaned = strip_sql_comments(sql)
    statements: list[str] = []
    buffer: list[str] = []
    index = 0
    length = len(cleaned)
    while index < length:
        char = cleaned[index]
        if char == "'":
            buffer.append(char)
            index += 1
            while index < length:
                current = cleaned[index]
                buffer.append(current)
                if current == "'":
                    if index + 1 < length and cleaned[index + 1] == "'":
                        buffer.append("'")
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        if char == '"':
            buffer.append(char)
            index += 1
            while index < length:
                current = cleaned[index]
                buffer.append(current)
                if current == '"':
                    if index + 1 < length and cleaned[index + 1] == '"':
                        buffer.append('"')
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        if char == "$":
            match = re.match(r"\$[A-Za-z_]*\$", cleaned[index:])
            if match:
                tag = match.group(0)
                end = cleaned.find(tag, index + len(tag))
                if end != -1:
                    buffer.append(cleaned[index:end + len(tag)])
                    index = end + len(tag)
                    continue
        if char == ";":
            statement = "".join(buffer).strip()
            if statement:
                statements.append(statement)
            buffer = []
            index += 1
            continue
        buffer.append(char)
        index += 1
    trailing = "".join(buffer).strip()
    if trailing:
        statements.append(trailing)
    return statements


def _find_matching_paren(text: str, open_index: int) -> int:
    depth = 0
    index = open_index
    length = len(text)
    while index < length:
        char = text[index]
        if char == "'":
            index += 1
            while index < length:
                if text[index] == "'":
                    if index + 1 < length and text[index + 1] == "'":
                        index += 2
                        continue
                    break
                index += 1
        elif char == '"':
            index += 1
            while index < length:
                if text[index] == '"':
                    if index + 1 < length and text[index + 1] == '"':
                        index += 2
                        continue
                    break
                index += 1
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return -1


def _split_top_level(text: str, delimiter: str = ",") -> list[str]:
    items: list[str] = []
    buffer: list[str] = []
    depth = 0
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == "'":
            buffer.append(char)
            index += 1
            while index < length:
                current = text[index]
                buffer.append(current)
                if current == "'":
                    if index + 1 < length and text[index + 1] == "'":
                        buffer.append("'")
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        if char == '"':
            buffer.append(char)
            index += 1
            while index < length:
                current = text[index]
                buffer.append(current)
                if current == '"':
                    if index + 1 < length and text[index + 1] == '"':
                        buffer.append('"')
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        if char == "(":
            depth += 1
            buffer.append(char)
            index += 1
            continue
        if char == ")":
            depth = max(0, depth - 1)
            buffer.append(char)
            index += 1
            continue
        if char == delimiter and depth == 0:
            items.append("".join(buffer).strip())
            buffer = []
            index += 1
            continue
        buffer.append(char)
        index += 1
    final = "".join(buffer).strip()
    if final:
        items.append(final)
    return items


def _parse_identifier_list(text: str) -> list[str]:
    value = text.strip()
    if value.startswith("(") and value.endswith(")"):
        value = value[1:-1]
    result: list[str] = []
    for part in _split_top_level(value, ","):
        token = part.strip().strip('"').lower()
        if re.match(r"^[a-z_][a-z0-9_]*$", token):
            result.append(token)
    return result


def _word_positions_at_top_level(text: str, word: str) -> list[int]:
    positions: list[int] = []
    target = word.lower()
    depth = 0
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == "'":
            index += 1
            while index < length:
                if text[index] == "'":
                    if index + 1 < length and text[index + 1] == "'":
                        index += 2
                        continue
                    break
                index += 1
            index += 1
            continue
        if char == '"':
            index += 1
            while index < length:
                if text[index] == '"':
                    if index + 1 < length and text[index + 1] == '"':
                        index += 2
                        continue
                    break
                index += 1
            index += 1
            continue
        if char == "(":
            depth += 1
            index += 1
            continue
        if char == ")":
            depth = max(0, depth - 1)
            index += 1
            continue
        if depth == 0 and (char.isalpha() or char == "_"):
            start = index
            while index < length and (text[index].isalnum() or text[index] == "_"):
                index += 1
            token = text[start:index].lower()
            if token == target:
                before_ok = start == 0 or not (text[start - 1].isalnum() or text[start - 1] == "_")
                after_ok = index == length or not (text[index].isalnum() or text[index] == "_")
                if before_ok and after_ok:
                    positions.append(start)
            continue
        index += 1
    return positions


def _extract_view_columns(query: str) -> list[str]:
    depth = 0
    index = 0
    length = len(query)
    select_start: int | None = None
    from_start: int | None = None
    while index < length:
        char = query[index]
        if char == "'":
            index += 1
            while index < length:
                if query[index] == "'":
                    if index + 1 < length and query[index + 1] == "'":
                        index += 2
                        continue
                    break
                index += 1
            index += 1
            continue
        if char == '"':
            index += 1
            while index < length:
                if query[index] == '"':
                    if index + 1 < length and query[index + 1] == '"':
                        index += 2
                        continue
                    break
                index += 1
            index += 1
            continue
        if char == "(":
            depth += 1
            index += 1
            continue
        if char == ")":
            depth = max(0, depth - 1)
            index += 1
            continue
        if depth == 0 and (char.isalpha() or char == "_"):
            start = index
            while index < length and (query[index].isalnum() or query[index] == "_"):
                index += 1
            token = query[start:index].lower()
            if select_start is None and token == "select":
                select_start = index
            elif select_start is not None and token == "from":
                from_start = start
                break
            continue
        index += 1
    if select_start is None or from_start is None:
        return []
    select_list = query[select_start:from_start].strip()
    if select_list.upper().startswith("DISTINCT "):
        select_list = select_list[len("DISTINCT "):].strip()
    columns: list[str] = []
    for expression in _split_top_level(select_list, ","):
        alias_positions = _word_positions_at_top_level(expression, "as")
        alias: str | None = None
        if alias_positions:
            candidate = expression[alias_positions[-1] + 2:].strip().strip('"')
            if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", candidate):
                alias = candidate.lower()
        if alias is None:
            match = re.match(
                r"^(?:[A-Za-z_][A-Za-z0-9_]*\.)?([A-Za-z_][A-Za-z0-9_]*)$",
                expression.strip(),
            )
            if match:
                alias = match.group(1).lower()
        columns.append(alias or "")
    return columns


def _qualified_parts(name: str) -> tuple[str | None, str]:
    text = name.strip()
    if "." in text:
        schema, _, obj = text.partition(".")
        return schema.lower(), obj.lower()
    return None, text.lower()


FORBIDDEN_SQL_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^\s*(?:BEGIN|COMMIT|ROLLBACK|SAVEPOINT|START\s+TRANSACTION|END)\b", re.I), "TRANSACTION_CONTROL_IN_MIGRATION"),
    (re.compile(r"\bDROP\s+DATABASE\b", re.I), "FORBIDDEN_DDL"),
    (re.compile(r"\bCREATE\s+DATABASE\b", re.I), "FORBIDDEN_DDL"),
    (re.compile(r"\bDROP\s+SCHEMA\b", re.I), "FORBIDDEN_DDL"),
    (re.compile(r"\bALTER\s+SYSTEM\b", re.I), "FORBIDDEN_SQL_CONSTRUCT"),
    (re.compile(r"\bCOPY\b[^;]*\bPROGRAM\b", re.I), "FORBIDDEN_SQL_CONSTRUCT"),
    (re.compile(r"\bSECURITY\s+DEFINER\b", re.I), "FORBIDDEN_SQL_CONSTRUCT"),
    (re.compile(r"^\s*SET\s+ROLE\b", re.I), "FORBIDDEN_SQL_CONSTRUCT"),
    (re.compile(r"\b(?:dblink|pg_read_file|pg_read_binary_file|lo_import|lo_export)\b", re.I), "FORBIDDEN_SQL_CONSTRUCT"),
)


def parse_migrations(
    root: Path,
    ownership: dict[str, Any],
    findings: list[Finding],
) -> dict[str, Any]:
    base = root / "database" / "alphadev"
    tables: dict[str, dict[str, Any]] = {}
    views: dict[str, dict[str, Any]] = {}
    functions: dict[str, dict[str, Any]] = {}
    indexes: list[dict[str, Any]] = []
    files_in_order: list[str] = []
    seen_files: set[str] = set()

    modules = ownership.get("modules") if isinstance(ownership.get("modules"), list) else []
    ordered = [module for name in ownership.get("module_order", []) for module in modules if module.get("name") == name]
    if len(ordered) != len(modules):
        ordered = list(modules)

    for module in ordered:
        module_name = str(module.get("name", ""))
        migration_paths = module.get("migrations") if isinstance(module.get("migrations"), list) else []
        for rel_path in migration_paths:
            rel_text = str(rel_path)
            if rel_text in seen_files:
                findings.append(Finding("migrations.naming_order", "DUPLICATE_MIGRATION_PATH", rel_text, "Migration path is listed more than once."))
                continue
            seen_files.add(rel_text)
            path = base / rel_text
            if not path.is_file():
                findings.append(Finding("migrations.naming_order", "MISSING_MIGRATION_FILE", rel_text, "Declared migration file does not exist."))
                continue
            files_in_order.append(rel_text)
            raw_sql = path.read_text(encoding="utf-8")
            cleaned = strip_sql_comments(raw_sql)
            if not cleaned.strip():
                findings.append(Finding("sql.structure", "EMPTY_MIGRATION", rel_text, "Migration file is empty."))
                continue
            if not cleaned.rstrip().endswith(";"):
                findings.append(Finding("sql.structure", "MIGRATION_MISSING_SEMICOLON", rel_text, "Migration file must end with a statement terminator."))
            if re.search(r"(?m)^\s*\\", raw_sql):
                findings.append(Finding("sql.structure", "PSQL_METACHARACTER", rel_text, "psql meta-command found in migration SQL."))
            statements = split_sql_statements(raw_sql)
            for statement in statements:
                text = statement.strip()
                for pattern, code in FORBIDDEN_SQL_PATTERNS:
                    if pattern.search(text):
                        findings.append(Finding("sql.structure", code, rel_text, f"Forbidden SQL construct matched: {pattern.pattern}"))
                # Writes inside any statement (including function bodies) must target own schema.
                for write_match in re.finditer(
                    r"\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM|TRUNCATE(?:\s+TABLE)?)\s+([A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*)",
                    text,
                    re.I,
                ):
                    verb = " ".join(write_match.group(1).upper().split())
                    target_schema, _target = _qualified_parts(write_match.group(2))
                    if target_schema != module_name:
                        findings.append(Finding(
                            "cross_module.ownership",
                            "CROSS_SCHEMA_WRITE_STATEMENT",
                            rel_text,
                            f"{verb} targets {write_match.group(2)} outside module schema {module_name}.",
                        ))

                create_table = re.match(
                    r"^CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([^\s(]+)\s*\(",
                    text,
                    re.I,
                )
                if create_table:
                    raw_name = create_table.group(1).strip()
                    schema, table_name = _qualified_parts(raw_name)
                    qualified = f"{schema}.{table_name}" if schema else table_name
                    if schema is None:
                        findings.append(Finding("cross_module.ownership", "UNQUALIFIED_DDL_OBJECT", rel_text, f"Table {raw_name} is not schema-qualified."))
                    elif schema != module_name:
                        findings.append(Finding("cross_module.ownership", "CROSS_SCHEMA_DDL_OBJECT", rel_text, f"Module {module_name} migration creates table in schema {schema}."))
                    if qualified in tables:
                        findings.append(Finding("sql.structure", "DUPLICATE_TABLE_DEFINITION", rel_text, f"Table {qualified} defined more than once ({tables[qualified]['path']} and {rel_text})."))
                    open_index = text.find("(", create_table.end() - 1)
                    close_index = _find_matching_paren(text, open_index)
                    if close_index == -1:
                        findings.append(Finding("sql.structure", "UNBALANCED_TABLE_DEFINITION", rel_text, f"Table {qualified} has unbalanced parentheses."))
                        continue
                    body = text[open_index + 1:close_index]
                    columns: list[str] = []
                    not_null: set[str] = set()
                    primary_key: list[str] = []
                    unique_keys: list[tuple[str, ...]] = []
                    for item in _split_top_level(body, ","):
                        if not item:
                            continue
                        inner = item.strip()
                        constraint_match = re.match(r"^CONSTRAINT\s+[A-Za-z_][A-Za-z0-9_]*\s+(.*)$", inner, re.I | re.S)
                        if constraint_match:
                            inner = constraint_match.group(1).strip()
                        upper = inner.upper()
                        if upper.startswith("PRIMARY KEY"):
                            pk_match = re.search(r"\((.*?)\)", inner, re.S)
                            if pk_match:
                                primary_key = _parse_identifier_list(pk_match.group(1))
                            continue
                        if re.match(r"^UNIQUE(?:\s|\(|$)", upper):
                            unique_match = re.match(
                                r"^UNIQUE\s+(?:NULLS\s+NOT\s+DISTINCT\s+)?\((.*)\)\s*$",
                                inner,
                                re.I | re.S,
                            )
                            if unique_match:
                                cols = _parse_identifier_list(unique_match.group(1))
                                if cols:
                                    unique_keys.append(tuple(cols))
                            continue
                        if re.match(r"^(?:CHECK|FOREIGN\s+KEY|EXCLUDE)(?:\s|\(|$)", upper):
                            continue
                        column_match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\b(.*)$", inner, re.S)
                        if not column_match:
                            findings.append(Finding("sql.structure", "UNPARSEABLE_TABLE_ITEM", rel_text, f"Cannot parse item in {qualified}: {item[:60]}"))
                            continue
                        column_name = column_match.group(1).lower()
                        rest = column_match.group(2)
                        if column_name in columns:
                            findings.append(Finding("sql.structure", "DUPLICATE_COLUMN_DEFINITION", rel_text, f"Column {qualified}.{column_name} defined more than once."))
                        columns.append(column_name)
                        rest_upper = rest.upper()
                        if "PRIMARY KEY" in rest_upper:
                            primary_key = [column_name]
                        if "NOT NULL" in rest_upper or "PRIMARY KEY" in rest_upper:
                            not_null.add(column_name)
                        if re.search(r"\bUNIQUE\b", rest_upper):
                            unique_keys.append((column_name,))
                    tables[qualified] = {
                        "name": table_name,
                        "schema": schema,
                        "qualified": qualified,
                        "columns": columns,
                        "not_null": sorted(not_null),
                        "primary_key": primary_key,
                        "unique_keys": unique_keys,
                        "path": rel_text,
                        "module": module_name,
                    }
                    continue

                create_view = re.match(
                    r"^CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+([^\s(]+)\s+AS\s+(.*)$",
                    text,
                    re.I | re.S,
                )
                if create_view:
                    raw_name = create_view.group(1).strip()
                    schema, view_name = _qualified_parts(raw_name)
                    qualified = f"{schema}.{view_name}" if schema else view_name
                    if schema is None:
                        findings.append(Finding("cross_module.ownership", "UNQUALIFIED_DDL_OBJECT", rel_text, f"View {raw_name} is not schema-qualified."))
                    elif schema != module_name:
                        findings.append(Finding("cross_module.ownership", "CROSS_SCHEMA_DDL_OBJECT", rel_text, f"Module {module_name} migration creates view in schema {schema}."))
                    if qualified in views:
                        findings.append(Finding("sql.structure", "DUPLICATE_VIEW_DEFINITION", rel_text, f"View {qualified} defined more than once."))
                    columns = _extract_view_columns(create_view.group(2))
                    if not columns or any(not column for column in columns):
                        findings.append(Finding("sql.structure", "UNPARSEABLE_VIEW_COLUMNS", rel_text, f"Could not parse SELECT columns for view {qualified}."))
                    views[qualified] = {
                        "name": view_name,
                        "schema": schema,
                        "qualified": qualified,
                        "columns": columns,
                        "path": rel_text,
                        "module": module_name,
                    }
                    continue

                create_function = re.match(
                    r"^CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+([A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*)\s*\(",
                    text,
                    re.I,
                )
                if create_function:
                    raw_name = create_function.group(1).lower()
                    schema, function_name = _qualified_parts(raw_name)
                    qualified = f"{schema}.{function_name}" if schema else function_name
                    if schema != module_name:
                        findings.append(Finding("cross_module.ownership", "CROSS_SCHEMA_DDL_OBJECT", rel_text, f"Module {module_name} migration creates function in schema {schema}."))
                    if qualified in functions:
                        findings.append(Finding("sql.structure", "DUPLICATE_FUNCTION_DEFINITION", rel_text, f"Function {qualified} defined more than once."))
                    functions[qualified] = {
                        "name": function_name,
                        "schema": schema,
                        "qualified": qualified,
                        "path": rel_text,
                        "module": module_name,
                        "deferred": "DEFERRABLE INITIALLY DEFERRED" in text.upper(),
                    }
                    continue

                create_index = re.match(
                    r"^CREATE\s+(?P<unique>UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?(?P<name>[A-Za-z_][A-Za-z0-9_.]*)\s+ON\s+(?P<table>[A-Za-z_][A-Za-z0-9_.]*)\s*\(",
                    text,
                    re.I,
                )
                if create_index:
                    table_schema, table_name = _qualified_parts(create_index.group("table"))
                    qualified_table = f"{table_schema}.{table_name}" if table_schema else table_name
                    if table_schema is None:
                        findings.append(Finding("cross_module.ownership", "UNQUALIFIED_DDL_OBJECT", rel_text, f"Index target {create_index.group('table')} is not schema-qualified."))
                    elif table_schema != module_name:
                        findings.append(Finding("cross_module.ownership", "CROSS_SCHEMA_DDL_OBJECT", rel_text, f"Module {module_name} migration creates index on schema {table_schema}."))
                    open_index = create_index.end() - 1
                    close_index = _find_matching_paren(text, open_index)
                    cols: tuple[str, ...] = ()
                    if close_index != -1:
                        raw_cols = text[open_index + 1:close_index]
                        parts = [part.strip().lower() for part in _split_top_level(raw_cols, ",")]
                        if parts and all(re.match(r"^[a-z_][a-z0-9_]*$", part) for part in parts):
                            cols = tuple(parts)
                    indexes.append({
                        "name": create_index.group("name").lower(),
                        "table": qualified_table,
                        "unique": bool(create_index.group("unique")),
                        "columns": cols,
                        "path": rel_text,
                        "module": module_name,
                    })
                    continue

    return {
        "tables": tables,
        "views": views,
        "functions": functions,
        "indexes": indexes,
        "files": files_in_order,
    }


def parse_acl_sql(root: Path, ownership: dict[str, Any], findings: list[Finding]) -> dict[str, Any]:
    base = root / "database" / "alphadev"
    roles_cfg = ownership.get("roles") if isinstance(ownership.get("roles"), dict) else {}
    role_files = [str(item) for item in roles_cfg.get("role_files", [])] if isinstance(roles_cfg.get("role_files"), list) else []
    grant_files = [str(item) for item in roles_cfg.get("grant_files", [])] if isinstance(roles_cfg.get("grant_files"), list) else []
    created_roles: dict[str, dict[str, Any]] = {}
    created_schemas: list[dict[str, Any]] = []
    grants: list[dict[str, Any]] = []
    revokes: list[dict[str, Any]] = []

    for rel_path in role_files + grant_files:
        path = base / rel_path
        if not path.is_file():
            findings.append(Finding("grants.least_privilege", "MISSING_ACL_FILE", rel_path, "Declared role/grant file does not exist."))
            continue
        raw_sql = path.read_text(encoding="utf-8")
        if re.search(r"(?m)^\s*\\", raw_sql):
            findings.append(Finding("sql.structure", "PSQL_METACHARACTER", rel_path, "psql meta-command found in ACL SQL."))
        for statement in split_sql_statements(raw_sql):
            text = statement.strip()
            if not text:
                continue
            for pattern, code in FORBIDDEN_SQL_PATTERNS:
                if pattern.search(text):
                    findings.append(Finding("sql.structure", code, rel_path, f"Forbidden SQL construct matched: {pattern.pattern}"))
            role_match = re.match(r"^CREATE\s+ROLE\s+([A-Za-z_][A-Za-z0-9_]*)\s*(.*)$", text, re.I | re.S)
            if role_match:
                role_name = role_match.group(1).lower()
                attrs = role_match.group(2).strip().upper()
                if role_name in created_roles:
                    findings.append(Finding("grants.least_privilege", "DUPLICATE_ROLE", rel_path, f"Role {role_name} created more than once."))
                created_roles[role_name] = {"attrs": attrs, "path": rel_path}
                continue
            schema_match = re.match(r"^CREATE\s+SCHEMA\s+([A-Za-z_][A-Za-z0-9_]*)\s*;?$", text, re.I)
            if schema_match:
                created_schemas.append({"name": schema_match.group(1).lower(), "path": rel_path})
                continue
            if text.upper().startswith("GRANT"):
                match = re.match(
                    r"^GRANT\s+(?P<privs>.+?)\s+ON\s+(?P<target>.+?)\s+TO\s+(?P<grantees>.+?)(?:\s+WITH\s+GRANT\s+OPTION)?$",
                    text,
                    re.I | re.S,
                )
                if not match:
                    findings.append(Finding("grants.least_privilege", "UNPARSEABLE_GRANT", rel_path, f"Cannot parse GRANT statement: {text[:80]}"))
                    continue
                kind, objects = _parse_acl_target(match.group("target"))
                privs = _parse_privileges(match.group("privs"))
                grantees = [_norm_role(item) for item in match.group("grantees").split(",") if item.strip()]
                grants.append({
                    "path": rel_path,
                    "kind": kind,
                    "objects": objects,
                    "privs": privs,
                    "grantees": grantees,
                    "raw": text,
                })
                continue
            if text.upper().startswith("REVOKE"):
                match = re.match(
                    r"^REVOKE\s+(?P<privs>.+?)\s+ON\s+(?P<target>.+?)\s+FROM\s+(?P<grantees>.+?)(?:\s+(?:CASCADE|RESTRICT))?$",
                    text,
                    re.I | re.S,
                )
                if not match:
                    findings.append(Finding("grants.least_privilege", "UNPARSEABLE_REVOKE", rel_path, f"Cannot parse REVOKE statement: {text[:80]}"))
                    continue
                kind, objects = _parse_acl_target(match.group("target"))
                privs = _parse_privileges(match.group("privs"))
                grantees = [_norm_role(item) for item in match.group("grantees").split(",") if item.strip()]
                revokes.append({
                    "path": rel_path,
                    "kind": kind,
                    "objects": objects,
                    "privs": privs,
                    "grantees": grantees,
                    "raw": text,
                })
    return {
        "created_roles": created_roles,
        "created_schemas": created_schemas,
        "grants": grants,
        "revokes": revokes,
    }


def _parse_acl_target(raw: str) -> tuple[str, list[str]]:
    text = " ".join(raw.split())
    upper = text.upper()
    prefixes = (
        ("ALL TABLES IN SCHEMA ", "all_tables"),
        ("ALL FUNCTIONS IN SCHEMA ", "all_functions"),
        ("ALL SEQUENCES IN SCHEMA ", "all_sequences"),
        ("SCHEMA ", "schema"),
        ("TABLE ", "table"),
        ("FUNCTION ", "function"),
        ("SEQUENCE ", "sequence"),
    )
    for prefix, kind in prefixes:
        if upper.startswith(prefix):
            rest = text[len(prefix):].strip()
            return kind, [part.strip() for part in rest.split(",") if part.strip()]
    parts = [part.strip() for part in text.split(",") if part.strip()]
    return "unknown", parts


def _parse_privileges(raw: str) -> list[str]:
    privileges: list[str] = []
    for part in raw.split(","):
        token = " ".join(part.upper().split())
        if token == "ALL PRIVILEGES":
            token = "ALL"
        if token:
            privileges.append(token)
    return privileges


def _norm_role(role: str) -> str:
    value = role.strip()
    return "PUBLIC" if value.upper() == "PUBLIC" else value.lower()


def _strip_function_args(name: str) -> str:
    return re.sub(r"\s*\([^)]*\)\s*$", "", name.strip()).lower()


# ---------------------------------------------------------------------------
# Static validation
# ---------------------------------------------------------------------------


def load_ownership(root: Path, ownership_path: Path | None = None) -> tuple[dict[str, Any] | None, str | None]:
    base = root / "database" / "alphadev"
    path = ownership_path or (base / "ownership.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"cannot load ownership file {path}: {exc}"
    if not isinstance(data, dict):
        return None, "ownership file must contain a JSON object"
    return data, None


def validate_repository(
    root: Path,
    *,
    ownership_path: Path | None = None,
    schema_path: Path | None = None,
) -> dict[str, Any]:
    root = Path(root).resolve()
    base = root / "database" / "alphadev"
    ownership_file = Path(ownership_path) if ownership_path else base / "ownership.json"
    schema_file = Path(schema_path) if schema_path else root / "contracts" / "data-ownership.schema.json"
    findings: list[Finding] = []
    ownership, error = load_ownership(root, ownership_file)
    if ownership is None:
        findings.append(Finding("contract.ownership_schema", "INVALID_OWNERSHIP_JSON", _rel(root, ownership_file), error or "invalid ownership file"))
        return _finalize_static(root, findings, None, None)

    # 1. Contract schema validation.
    try:
        schema = json.loads(schema_file.read_text(encoding="utf-8"))
        if not isinstance(schema, dict):
            raise ValueError("schema root is not an object")
        schema_problems = validate_json_schema(ownership, schema)
        for problem in schema_problems:
            findings.append(Finding("contract.ownership_schema", "OWNERSHIP_SCHEMA_VIOLATION", _rel(root, file=ownership_file), problem))
    except (OSError, ValueError, KeyError) as exc:
        findings.append(Finding("contract.ownership_schema", "OWNERSHIP_SCHEMA_UNAVAILABLE", _rel(root, schema_file), f"cannot load contract schema: {exc}"))

    modules = ownership.get("modules") if isinstance(ownership.get("modules"), list) else []
    module_by_name = {str(item.get("name")): item for item in modules if isinstance(item, dict)}
    roles_cfg = ownership.get("roles") if isinstance(ownership.get("roles"), dict) else {}

    # 2. Required modules, roles, tables and columns.
    module_order = ownership.get("module_order") if isinstance(ownership.get("module_order"), list) else []
    if set(module_order) != set(REQUIRED_MODULES) or len(module_order) != 8:
        findings.append(Finding("boundaries.required_modules_tables_columns", "MODULE_ORDER_MISMATCH", "ownership.json", f"module_order must contain exactly the 8 required modules, got {module_order!r}."))
    if len(module_by_name) != len(modules):
        findings.append(Finding("boundaries.required_modules_tables_columns", "DUPLICATE_MODULE", "ownership.json", "Module names must be unique."))
    for required in REQUIRED_MODULES:
        module = module_by_name.get(required)
        if not module:
            findings.append(Finding("boundaries.required_modules_tables_columns", "MISSING_MODULE", "ownership.json", f"Required module {required} is missing."))
            continue
        if module.get("schema") != required:
            findings.append(Finding("boundaries.required_modules_tables_columns", "SCHEMA_MODULE_MISMATCH", "ownership.json", f"Module {required} must own schema {required}."))
        if module.get("role") != MODULE_ROLES[required]:
            findings.append(Finding("boundaries.required_modules_tables_columns", "ROLE_MODULE_MISMATCH", "ownership.json", f"Module {required} must use role {MODULE_ROLES[required]}."))
        if module.get("migration_dir") != f"{required}/migrations":
            findings.append(Finding("boundaries.required_modules_tables_columns", "MIGRATION_DIR_MISMATCH", "ownership.json", f"Module {required} must use migration_dir {required}/migrations."))
        declared_tables = module.get("tables") if isinstance(module.get("tables"), list) else []
        declared_names = {str(table.get("name")) for table in declared_tables if isinstance(table, dict)}
        if len(declared_names) != len(declared_tables):
            findings.append(Finding("boundaries.required_modules_tables_columns", "DUPLICATE_TABLE_ENTRY", "ownership.json", f"Module {required} declares duplicate table names."))
        for table_name, required_columns in REQUIRED_TABLES[required].items():
            table = next((item for item in declared_tables if item.get("name") == table_name), None)
            if table is None:
                findings.append(Finding("boundaries.required_modules_tables_columns", "MISSING_TABLE", "ownership.json", f"Required table {required}.{table_name} is missing."))
                continue
            columns = table.get("columns") if isinstance(table.get("columns"), list) else []
            for column in required_columns:
                if column not in columns:
                    findings.append(Finding("boundaries.required_modules_tables_columns", "MISSING_REQUIRED_COLUMN", "ownership.json", f"Required column {required}.{table_name}.{column} is missing."))
            if table.get("owner_role") != MODULE_ROLES[required]:
                findings.append(Finding("boundaries.required_modules_tables_columns", "WRONG_OWNER_ROLE", "ownership.json", f"Table {required}.{table_name} owner_role must be {MODULE_ROLES[required]}."))
            if not table.get("unique_keys") and table.get("primary_key") is None:
                findings.append(Finding("boundaries.required_modules_tables_columns", "MISSING_KEY_DECLARATION", "ownership.json", f"Table {required}.{table_name} has no key declaration."))
        for table in declared_tables:
            name = str(table.get("name"))
            if name in {"tasks", "task", "backlog", "roadmap", "roadmap_items"}:
                findings.append(Finding("sql.xplan_task_authority", "DUPLICATE_TASK_TABLE", "ownership.json", f"Table {required}.{name} would duplicate X-Plan task authority."))
        if required == "core":
            ext = next((item for item in declared_tables if item.get("name") == "external_task_refs"), None)
            if ext:
                bad = sorted(set(ext.get("columns", [])) & FORBIDDEN_TASK_REF_COLUMNS)
                if bad:
                    findings.append(Finding("sql.xplan_task_authority", "XPLAN_WRITABLE_STATE_COLUMNS", "ownership.json", f"core.external_task_refs contains task-state columns: {', '.join(bad)}."))

    authority = ownership.get("task_authority") if isinstance(ownership.get("task_authority"), dict) else {}
    if authority.get("system") != "X-PLAN" or authority.get("writable_tables") not in ([], None):
        findings.append(Finding("sql.xplan_task_authority", "TASK_AUTHORITY_NOT_XPLAN", "ownership.json", "task_authority must be X-PLAN with zero writable task tables."))
    rules = ownership.get("cross_module_rules") if isinstance(ownership.get("cross_module_rules"), dict) else {}
    if rules.get("direct_writes") != "OWN_SCHEMA_ONLY" or rules.get("analytics_access") != "READ_ONLY_VIEWS" or rules.get("xplan_task_authority") != "EXTERNAL_REF_ONLY":
        findings.append(Finding("cross_module.ownership", "CROSS_MODULE_RULES_MISMATCH", "ownership.json", "cross_module_rules must declare OWN_SCHEMA_ONLY, READ_ONLY_VIEWS and EXTERNAL_REF_ONLY."))

    # 3. Migration file naming, ordering and duplicates.
    migration_entries: list[tuple[str, str, int, str]] = []
    all_migration_paths: list[str] = []
    for module_name in module_order:
        module = module_by_name.get(module_name)
        if not module:
            continue
        declared = module.get("migrations") if isinstance(module.get("migrations"), list) else []
        dir_path = base / module_name / "migrations"
        actual_files = sorted(path.name for path in dir_path.glob("*.sql")) if dir_path.is_dir() else []
        if not dir_path.is_dir():
            findings.append(Finding("migrations.naming_order", "MISSING_MIGRATION_DIR", _rel(root, dir_path), f"Migration directory for {module_name} does not exist."))
        declared_names = [Path(str(item)).name for item in declared]
        for name in actual_files:
            if not MIGRATION_FILE_RE.match(name):
                findings.append(Finding("migrations.naming_order", "INVALID_MIGRATION_FILENAME", _rel(root, dir_path / name), f"Migration filename {name} must match NNNN_slug.sql."))
            if name not in declared_names:
                findings.append(Finding("migrations.naming_order", "UNLISTED_MIGRATION_FILE", _rel(root, dir_path / name), f"Migration file {name} is not listed in ownership.json."))
        prefixes: dict[str, list[str]] = {}
        for name in actual_files:
            match = MIGRATION_FILE_RE.match(name)
            if match:
                prefix = match.group("prefix")
                prefixes.setdefault(prefix, []).append(name)
        for prefix, names in sorted(prefixes.items()):
            if len(names) > 1:
                findings.append(Finding("migrations.naming_order", "DUPLICATE_MIGRATION_PREFIX", f"{module_name}/migrations", f"Duplicate migration prefix {prefix}: {', '.join(sorted(names))}."))
        expected_prefixes = [f"{index:04d}" for index in range(1, len(actual_files) + 1)]
        actual_prefixes = sorted(prefixes)
        if actual_prefixes != expected_prefixes:
            findings.append(Finding("migrations.naming_order", "NON_SEQUENTIAL_MIGRATION_PREFIXES", f"{module_name}/migrations", f"Expected contiguous prefixes {expected_prefixes}, got {actual_prefixes}."))
        for rel_path in declared:
            rel_text = str(rel_path)
            match = MIGRATION_NAME_RE.match(rel_text)
            if not match:
                findings.append(Finding("migrations.naming_order", "INVALID_MIGRATION_PATH", rel_text, "Declared migration path does not match module/migrations/NNNN_slug.sql."))
                continue
            if match.group("module") != module_name:
                findings.append(Finding("migrations.naming_order", "MIGRATION_MODULE_PATH_MISMATCH", rel_text, f"Module {module_name} lists a migration under {match.group('module')}."))
            if rel_text in all_migration_paths:
                findings.append(Finding("migrations.naming_order", "DUPLICATE_MIGRATION_PATH", rel_text, "Migration path is listed by more than one module."))
            all_migration_paths.append(rel_text)
            migration_entries.append((module_name, rel_text, int(match.group("prefix")), match.group("slug")))
    for kind, pattern in (("roles", r"^[0-9]{4}_[a-z0-9_]+\.sql$"), ("grants", r"^[0-9]{4}_[a-z0-9_]+\.sql$")):
        key = "role_files" if kind == "roles" else "grant_files"
        raw_list = roles_cfg.get(key, [])
        declared_list = [str(item) for item in raw_list] if isinstance(raw_list, list) else []
        dir_path = base / kind
        actual = sorted(path.name for path in dir_path.glob("*.sql")) if dir_path.is_dir() else []
        declared_names = [Path(item).name for item in declared_list]
        for name in actual:
            if not re.match(pattern, name):
                findings.append(Finding("migrations.naming_order", "INVALID_ACL_FILENAME", _rel(root, dir_path / name), f"{kind} filename {name} must match NNNN_slug.sql."))
            if name not in declared_names:
                findings.append(Finding("migrations.naming_order", "UNLISTED_ACL_FILE", _rel(root, dir_path / name), f"{kind} file {name} is not listed in ownership.json."))
        for rel_path in declared_list:
            if not (base / rel_path).is_file():
                findings.append(Finding("migrations.naming_order", "MISSING_ACL_FILE", rel_path, f"Declared {kind} file does not exist."))

    # 4. Parse SQL DDL and ACL.
    parsed = parse_migrations(root, ownership, findings)
    acl = parse_acl_sql(root, ownership, findings)
    tables = parsed["tables"]
    views = parsed["views"]
    functions = parsed["functions"]
    indexes = parsed["indexes"]

    # Cross-check ownership tables/views against parsed SQL.
    for module_name, module in module_by_name.items():
        schema_name = str(module.get("schema"))
        declared_tables = module.get("tables") if isinstance(module.get("tables"), list) else []
        for table in declared_tables:
            name = str(table.get("name"))
            qualified = f"{schema_name}.{name}"
            parsed_table = tables.get(qualified)
            if parsed_table is None:
                findings.append(Finding("sql.structure", "MISSING_SQL_TABLE", "ownership.json", f"Table {qualified} declared in ownership.json has no CREATE TABLE in migrations."))
                continue
            expected_columns = [str(item) for item in table.get("columns", [])]
            actual_columns = parsed_table["columns"]
            for column in expected_columns:
                if column not in actual_columns:
                    findings.append(Finding("sql.structure", "MISSING_SQL_COLUMN", parsed_table["path"], f"Column {qualified}.{column} missing from CREATE TABLE."))
            for column in actual_columns:
                if column not in expected_columns:
                    findings.append(Finding("sql.structure", "UNDECLARED_SQL_COLUMN", parsed_table["path"], f"Column {qualified}.{column} in CREATE TABLE is not declared in ownership.json."))
            expected_pk = [str(item) for item in table.get("primary_key", [])]
            if parsed_table["primary_key"] != expected_pk:
                findings.append(Finding("sql.structure", "PRIMARY_KEY_MISMATCH", parsed_table["path"], f"Table {qualified} PK {parsed_table['primary_key']} != ownership {expected_pk}."))
            declared_unique = [tuple(str(col) for col in key) for key in table.get("unique_keys", [])]
            parsed_unique = set(parsed_table["unique_keys"])
            parsed_unique.update(
                index["columns"] for index in indexes
                if index["table"] == qualified and index["unique"] and index["columns"]
            )
            for key in declared_unique:
                if key not in parsed_unique:
                    findings.append(Finding("sql.structure", "MISSING_UNIQUE_KEY", parsed_table["path"], f"Table {qualified} is missing unique key {list(key)} declared in ownership.json."))
            pk_tuple = tuple(expected_pk)
            for key in sorted(parsed_unique):
                if key not in declared_unique and key != pk_tuple:
                    findings.append(Finding("sql.structure", "UNDECLARED_UNIQUE_KEY", parsed_table["path"], f"Table {qualified} has unique key {list(key)} not declared in ownership.json."))
            if parsed_table["schema"] != module_name:
                findings.append(Finding("cross_module.ownership", "CROSS_MODULE_TABLE_OWNERSHIP", parsed_table["path"], f"Table {qualified} is created in schema {parsed_table['schema']} by module {module_name}."))
            if module_name == "core" and name == "external_task_refs":
                bad = sorted(set(actual_columns) & FORBIDDEN_TASK_REF_COLUMNS)
                if bad:
                    findings.append(Finding("sql.xplan_task_authority", "XPLAN_WRITABLE_STATE_COLUMNS", parsed_table["path"], f"core.external_task_refs has task-state columns: {', '.join(bad)}."))
        declared_views = module.get("views") if isinstance(module.get("views"), list) else []
        view_names: set[str] = set()
        for view in declared_views:
            name = str(view.get("name"))
            qualified = f"{schema_name}.{name}"
            view_names.add(qualified)
            parsed_view = views.get(qualified)
            if parsed_view is None:
                findings.append(Finding("sql.structure", "MISSING_SQL_VIEW", "ownership.json", f"View {qualified} declared in ownership.json has no CREATE VIEW in migrations."))
                continue
            expected_columns = [str(item) for item in view.get("columns", [])]
            if expected_columns != parsed_view["columns"]:
                findings.append(Finding("sql.structure", "VIEW_COLUMN_MISMATCH", parsed_view["path"], f"View {qualified} columns {parsed_view['columns']} != ownership {expected_columns}."))
        for qualified, parsed_view in views.items():
            if parsed_view["schema"] == schema_name and qualified not in view_names:
                findings.append(Finding("sql.structure", "UNDECLARED_SQL_VIEW", parsed_view["path"], f"View {qualified} is not declared in ownership.json."))
        # Every table in the schema must be declared.
        for qualified, parsed_table in tables.items():
            if parsed_table["schema"] == schema_name and qualified not in {f"{schema_name}.{t.get('name')}" for t in declared_tables}:
                findings.append(Finding("sql.structure", "UNDECLARED_SQL_TABLE", parsed_table["path"], f"Table {qualified} is not declared in ownership.json."))

    # 5. Required idempotency constraints.
    for qualified, required_keys in REQUIRED_IDEMPOTENCY.items():
        table = tables.get(qualified)
        if table is None:
            findings.append(Finding("sql.idempotency_constraints", "MISSING_IDEMPOTENCY_TABLE", "database/alphadev", f"Idempotency table {qualified} is missing."))
            continue
        available = set(table["unique_keys"])
        available.add(tuple(table["primary_key"]))
        available.update(
            index["columns"] for index in indexes
            if index["table"] == qualified and index["unique"] and index["columns"]
        )
        for required in required_keys:
            if required not in available:
                findings.append(Finding("sql.idempotency_constraints", "MISSING_IDEMPOTENCY_CONSTRAINT", table["path"], f"Table {qualified} lacks required unique constraint on {list(required)}."))

    # 6. Transaction-sensitive constraints.
    quality_sql = "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted((base / "quality" / "migrations").glob("*.sql"))
    ) if (base / "quality" / "migrations").is_dir() else ""
    required_trigger_fragments = (
        "CREATE CONSTRAINT TRIGGER",
        "DEFERRABLE INITIALLY DEFERRED",
        "QUALITY_ACCEPT_REQUIRES_10_CRITICAL_GATES",
        "QUALITY_ACCEPT_FORBIDS_CRITICAL_GATE_FAILURE",
        "quality.assert_acceptance_integrity",
    )
    for fragment in required_trigger_fragments:
        if fragment not in quality_sql:
            findings.append(Finding("sql.transaction_sensitive_constraints", "MISSING_DEFERRED_ACCEPTANCE_TRIGGER", "quality/migrations", f"Quality migration lacks transaction-sensitive guard fragment: {fragment}."))
    factory_sql = "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted((base / "factory" / "migrations").glob("*.sql"))
    ) if (base / "factory" / "migrations").is_dir() else ""
    if "DEFERRABLE INITIALLY DEFERRED" not in factory_sql:
        findings.append(Finding("sql.transaction_sensitive_constraints", "MISSING_DEFERRED_SESSION_FK", "factory/migrations", "factory.sessions.parent_session_id must be a deferred self-FK."))

    # 7. ACL and grants validation.
    expected_roles = set(MODULE_ROLES.values())
    actual_roles = set(acl["created_roles"])
    missing_roles = sorted(expected_roles - actual_roles)
    extra_roles = sorted(actual_roles - expected_roles)
    for role in missing_roles:
        findings.append(Finding("grants.least_privilege", "MISSING_ROLE", "roles", f"Module role {role} is not created."))
    for role in extra_roles:
        findings.append(Finding("grants.least_privilege", "UNEXPECTED_ROLE", acl["created_roles"][role]["path"], f"Unexpected role {role}; one role per module is allowed."))
    for role, info in acl["created_roles"].items():
        attrs = info["attrs"]
        if "NOLOGIN" not in attrs or "NOSUPERUSER" not in attrs:
            findings.append(Finding("grants.least_privilege", "ROLE_ATTRIBUTE_NOT_RESTRICTED", info["path"], f"Role {role} must be NOLOGIN NOSUPERUSER."))
    expected_schemas = set(REQUIRED_MODULES)
    actual_schemas = [item["name"] for item in acl["created_schemas"]]
    if len(actual_schemas) != len(set(actual_schemas)):
        findings.append(Finding("grants.least_privilege", "DUPLICATE_SCHEMA_CREATE", "roles", "A schema is created more than once."))
    if set(actual_schemas) != expected_schemas:
        findings.append(Finding("grants.least_privilege", "SCHEMA_SET_MISMATCH", "roles", f"Expected schemas {sorted(expected_schemas)}, got {sorted(set(actual_schemas))}."))
    revoked_public_schemas = {
        obj
        for revoke in acl["revokes"]
        if "PUBLIC" in revoke["grantees"] and revoke["kind"] == "schema"
        for obj in revoke["objects"]
    }
    for schema_name in REQUIRED_MODULES:
        if schema_name not in revoked_public_schemas:
            findings.append(Finding("grants.least_privilege", "MISSING_SCHEMA_PUBLIC_REVOKE", "grants", f"Schema {schema_name} is not revoked from PUBLIC."))
    revoked_public_functions = {
        _strip_function_args(obj)
        for revoke in acl["revokes"]
        if "PUBLIC" in revoke["grantees"] and revoke["kind"] == "function"
        for obj in revoke["objects"]
    }
    for qualified in functions:
        if qualified not in revoked_public_functions:
            findings.append(Finding("grants.least_privilege", "MISSING_FUNCTION_PUBLIC_REVOKE", "grants", f"Function {qualified} is not revoked from PUBLIC."))

    # Ownership read consumers.
    declared_read_consumers: dict[tuple[str, str], str] = {}
    for module_name, module in module_by_name.items():
        schema_name = str(module.get("schema"))
        declared_views = {f"{schema_name}.{view.get('name')}" for view in module.get("views", []) if isinstance(view, dict)}
        consumers = module.get("read_consumers") if isinstance(module.get("read_consumers"), list) else []
        for consumer in consumers:
            role = str(consumer.get("role"))
            obj = str(consumer.get("object"))
            access = str(consumer.get("access"))
            if role != "alphadev_analytics" or access != "SELECT":
                findings.append(Finding("grants.least_privilege", "INVALID_READ_CONSUMER", "ownership.json", f"Read consumer {role} on {obj} must be alphadev_analytics with SELECT only."))
            if obj not in declared_views:
                findings.append(Finding("grants.least_privilege", "READ_CONSUMER_NOT_DECLARED_VIEW", "ownership.json", f"Read consumer object {obj} is not a declared view of module {module_name}."))
            declared_read_consumers[(role, obj)] = module_name
        for view_obj in declared_views:
            if ("alphadev_analytics", view_obj) not in declared_read_consumers:
                findings.append(Finding("grants.least_privilege", "VIEW_MISSING_READ_CONSUMER", "ownership.json", f"View {view_obj} has no declared analytics read consumer."))

    owner_table_grants: dict[tuple[str, str], set[str]] = {}
    owner_view_grants: dict[tuple[str, str], set[str]] = {}
    actual_read_grants: dict[tuple[str, str], set[str]] = {}
    for grant in acl["grants"]:
        for grantee in grant["grantees"]:
            if grantee == "PUBLIC":
                findings.append(Finding("grants.least_privilege", "PUBLIC_GRANT", grant["path"], f"GRANT to PUBLIC is forbidden: {grant['raw'][:100]}"))
                continue
            if grantee not in ROLE_TO_MODULE:
                findings.append(Finding("grants.least_privilege", "UNKNOWN_GRANTEE", grant["path"], f"Grantee {grantee} is not a module role."))
                continue
            module_name = ROLE_TO_MODULE[grantee]
            if grant["kind"] in {"all_tables", "all_functions", "all_sequences"}:
                findings.append(Finding("grants.least_privilege", "BROAD_GRANT", grant["path"], f"Broad schema-wide grant is forbidden: {grant['raw'][:100]}"))
                continue
            if grant["kind"] == "schema":
                for schema_name in grant["objects"]:
                    if "USAGE" not in grant["privs"] and "ALL" not in grant["privs"]:
                        findings.append(Finding("grants.least_privilege", "SCHEMA_PRIVILEGE_NOT_USAGE", grant["path"], f"Schema {schema_name} grant to {grantee} includes non-USAGE privileges {grant['privs']}."))
                    if schema_name != module_name and grantee != "alphadev_analytics":
                        findings.append(Finding("grants.least_privilege", "CROSS_MODULE_SCHEMA_USAGE_GRANT", grant["path"], f"Role {grantee} must not receive USAGE on schema {schema_name}."))
                continue
            if grant["kind"] == "table":
                for obj in grant["objects"]:
                    schema_name, obj_name = _qualified_parts(obj)
                    qualified = f"{schema_name}.{obj_name}" if schema_name else obj_name
                    is_view = qualified in views
                    is_table = qualified in tables
                    if not is_table and not is_view:
                        findings.append(Finding("grants.least_privilege", "UNKNOWN_GRANT_OBJECT", grant["path"], f"Grant references unknown table/view {obj}."))
                        continue
                    writes = [priv for priv in grant["privs"] if priv in WRITE_PRIVILEGES]
                    if writes:
                        if schema_name != module_name:
                            findings.append(Finding("grants.least_privilege", "CROSS_MODULE_WRITE_GRANT", grant["path"], f"Role {grantee} has cross-module write privileges {writes} on {qualified}."))
                        if is_view:
                            findings.append(Finding("grants.least_privilege", "WRITE_GRANT_ON_VIEW", grant["path"], f"Role {grantee} receives write privileges {writes} on view {qualified}."))
                        if is_table and schema_name == module_name:
                            owner_table_grants.setdefault((grantee, qualified), set()).update(writes)
                    if "SELECT" in grant["privs"]:
                        if grantee == "alphadev_analytics":
                            actual_read_grants.setdefault((grantee, qualified), set()).add("SELECT")
                        if schema_name != module_name:
                            if grantee != "alphadev_analytics":
                                findings.append(Finding("grants.least_privilege", "CROSS_MODULE_READ_GRANT", grant["path"], f"Role {grantee} has cross-module SELECT on {qualified}."))
                            elif not is_view:
                                findings.append(Finding("grants.least_privilege", "CROSS_MODULE_BASE_TABLE_READ_GRANT", grant["path"], f"Analytics may only SELECT module views, not base table {qualified}."))
                            elif (grantee, qualified) not in declared_read_consumers:
                                findings.append(Finding("grants.least_privilege", "UNDECLARED_READ_CONSUMER_GRANT", grant["path"], f"Analytics SELECT on {qualified} is not declared in ownership.json."))
                        elif is_view:
                            owner_view_grants.setdefault((grantee, qualified), set()).add("SELECT")
                    other_cross = [
                        priv for priv in grant["privs"]
                        if priv in {"REFERENCES", "TRIGGER"} and schema_name != module_name
                    ]
                    if other_cross:
                        findings.append(Finding("grants.least_privilege", "CROSS_MODULE_PRIVILEGE_GRANT", grant["path"], f"Role {grantee} has {other_cross} on {qualified}."))
                continue
            if grant["kind"] == "function":
                for obj in grant["objects"]:
                    qualified = _strip_function_args(obj)
                    schema_name, _func = _qualified_parts(qualified)
                    if qualified not in functions:
                        findings.append(Finding("grants.least_privilege", "UNKNOWN_FUNCTION_GRANT", grant["path"], f"Grant references unknown function {obj}."))
                        continue
                    if schema_name != module_name:
                        findings.append(Finding("grants.least_privilege", "CROSS_MODULE_FUNCTION_GRANT", grant["path"], f"Role {grantee} receives EXECUTE on {qualified} outside its schema."))
                continue
            findings.append(Finding("grants.least_privilege", "UNSUPPORTED_GRANT_KIND", grant["path"], f"Unsupported grant target kind {grant['kind']}."))

    for module_name in REQUIRED_MODULES:
        module = module_by_name.get(module_name)
        if not module:
            continue
        role = MODULE_ROLES[module_name]
        schema_name = str(module.get("schema"))
        for table in module.get("tables", []):
            qualified = f"{schema_name}.{table.get('name')}"
            if qualified not in tables:
                continue
            granted_writes = owner_table_grants.get((role, qualified), set())
            missing = {"INSERT", "UPDATE", "DELETE"} - granted_writes
            if missing:
                findings.append(Finding("grants.least_privilege", "MISSING_OWNER_TABLE_GRANT", "grants", f"Owner role {role} lacks {sorted(missing)} on its table {qualified}."))
        for view in module.get("views", []):
            qualified = f"{schema_name}.{view.get('name')}"
            if qualified not in views:
                continue
            if "SELECT" not in owner_view_grants.get((role, qualified), set()):
                findings.append(Finding("grants.least_privilege", "MISSING_OWNER_VIEW_GRANT", "grants", f"Owner role {role} lacks SELECT on its view {qualified}."))
    for role, obj in declared_read_consumers:
        if "SELECT" not in actual_read_grants.get((role, obj), set()):
            findings.append(Finding("grants.least_privilege", "MISSING_READ_CONSUMER_GRANT", "grants", f"Declared read consumer {role} has no SELECT grant on {obj}."))

    # 8. Docs/ERD matrix and security scan.
    readme_path = base / "README.md"
    arch_doc_path = root / "docs" / "architecture" / "AD-01-DATA-BOUNDARIES.md"
    if not readme_path.is_file():
        findings.append(Finding("docs.erd_matrix", "MISSING_DATABASE_README", "database/alphadev/README.md", "database/alphadev/README.md is missing."))
    else:
        readme = readme_path.read_text(encoding="utf-8")
        for heading in ("Ownership matrix", "ERD", "Backup and recovery notes"):
            if heading.lower() not in readme.lower():
                findings.append(Finding("docs.erd_matrix", "MISSING_README_SECTION", "database/alphadev/README.md", f"README lacks required section: {heading}."))
        erd_match = re.search(r"```mermaid\s+erDiagram(.*?)```", readme, re.S)
        if not erd_match:
            findings.append(Finding("docs.erd_matrix", "MISSING_ERD_BLOCK", "database/alphadev/README.md", "README lacks a mermaid erDiagram block."))
        else:
            erd_text = erd_match.group(1)
            for module_name in REQUIRED_MODULES:
                if module_name not in erd_text:
                    findings.append(Finding("docs.erd_matrix", "ERD_MISSING_MODULE", "database/alphadev/README.md", f"ERD does not mention module schema {module_name}."))
        for role in MODULE_ROLES.values():
            if role not in readme:
                findings.append(Finding("docs.erd_matrix", "README_MISSING_ROLE", "database/alphadev/README.md", f"README ownership matrix does not mention role {role}."))
        for qualified in sorted(set(tables) | set(views)):
            if qualified not in readme:
                findings.append(Finding("docs.erd_matrix", "README_MISSING_OBJECT", "database/alphadev/README.md", f"README ownership matrix does not mention {qualified}."))
    if not arch_doc_path.is_file():
        findings.append(Finding("docs.erd_matrix", "MISSING_ARCHITECTURE_DOC", "docs/architecture/AD-01-DATA-BOUNDARIES.md", "Architecture document is missing."))
    else:
        arch_text = arch_doc_path.read_text(encoding="utf-8")
        for token in ("AD-01-DATA-BOUNDARIES", "X-Plan", "replay", "ownership.json"):
            if token not in arch_text:
                findings.append(Finding("docs.erd_matrix", "ARCH_DOC_MISSING_TOKEN", "docs/architecture/AD-01-DATA-BOUNDARIES.md", f"Architecture document lacks required token: {token}."))

    secret_scan_paths: list[Path] = []
    if base.is_dir():
        secret_scan_paths.extend(sorted(path for pattern in ("**/*.sql", "**/*.json", "**/*.md") for path in base.glob(pattern)))
    secret_scan_paths.extend([
        root / "contracts" / "data-ownership.schema.json",
        root / "docs" / "architecture" / "AD-01-DATA-BOUNDARIES.md",
    ])
    seen_scan: set[Path] = set()
    for path in secret_scan_paths:
        if path in seen_scan or not path.is_file():
            continue
        seen_scan.add(path)
        text = path.read_text(encoding="utf-8")
        redacted = redact_text(text)
        if redacted != text:
            findings.append(Finding("security.no_secret_material", "SECRET_PATTERN_DETECTED", _rel(root, path), "Potential credential/private-key material detected in owned data-boundary files."))

    return _finalize_static(root, findings, parsed, acl)


def _rel(root: Path, path: Path | None = None, *, file: Path | None = None) -> str:
    target = path if path is not None else file
    if target is None:
        return ""
    return _rel_path(root, target)


def _rel_path(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.name


def _finalize_static(
    root: Path,
    findings: list[Finding],
    parsed: dict[str, Any] | None,
    acl: dict[str, Any] | None,
) -> dict[str, Any]:
    unique: dict[tuple[str, str, str, str], Finding] = {}
    for finding in findings:
        unique[(finding.check, finding.code, finding.path, finding.message)] = finding
    ordered = sorted(unique.values(), key=lambda item: (CHECK_ORDER.index(item.check) if item.check in CHECK_ORDER else 999, item.code, item.path, item.message))
    checks: list[dict[str, Any]] = []
    static_checks = [item for item in CHECK_ORDER if not item.startswith("replay.") and item != "git.exact_sha"]
    for check_id in static_checks:
        related = [item for item in ordered if item.check == check_id]
        status = "FAIL" if related else "PASS"
        detail = f"{len(related)} violation(s)" if related else "ok"
        evidence: list[str] = []
        if check_id == "contract.ownership_schema":
            evidence = ["contracts/data-ownership.schema.json", "database/alphadev/ownership.json"]
        elif check_id in {"sql.structure", "sql.idempotency_constraints", "sql.transaction_sensitive_constraints"}:
            evidence = ["database/alphadev/*/migrations/*.sql"]
        elif check_id == "grants.least_privilege":
            evidence = ["database/alphadev/roles/*.sql", "database/alphadev/grants/*.sql"]
        elif check_id == "docs.erd_matrix":
            evidence = ["database/alphadev/README.md", "docs/architecture/AD-01-DATA-BOUNDARIES.md"]
        checks.append({"id": check_id, "status": status, "detail": detail, "evidence": evidence})
    violations = [item.as_dict() for item in ordered]
    return {
        "status": "FAIL" if violations else "PASS",
        "checks": checks,
        "violations": violations,
        "summary": _summary(checks, violations),
        "evidence": {
            "ownership": "database/alphadev/ownership.json",
            "schema": "contracts/data-ownership.schema.json",
            "readme": "database/alphadev/README.md",
            "architecture": "docs/architecture/AD-01-DATA-BOUNDARIES.md",
            "module_count": len(REQUIRED_MODULES),
            "table_count": len(parsed["tables"]) if parsed else 0,
            "view_count": len(parsed["views"]) if parsed else 0,
            "role_count": len(acl["created_roles"]) if acl else 0,
            "grant_count": len(acl["grants"]) if acl else 0,
        },
    }


def _summary(checks: list[dict[str, Any]], violations: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "checks_total": len(checks),
        "checks_passed": sum(1 for check in checks if check["status"] == "PASS"),
        "checks_failed": sum(1 for check in checks if check["status"] == "FAIL"),
        "checks_not_run": sum(1 for check in checks if check["status"] == "NOT_RUN"),
        "violations": len(violations),
    }


# ---------------------------------------------------------------------------
# Git identity, receipt assembly
# ---------------------------------------------------------------------------


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C", "LANG": "C"}
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False, env=env)


def _repository_name(root: Path) -> str:
    result = _git(root, "remote", "get-url", "origin")
    url = result.stdout.strip() if result.returncode == 0 else ""
    if url:
        url = re.sub(r"://[^/@]+@", "://", url)
        path = url[:-4] if url.endswith(".git") else url
        path = path.replace(":", "/")
        parts = [part for part in path.split("/") if part]
        if len(parts) >= 2:
            return redact_text(f"{parts[-2]}/{parts[-1]}")
    return root.name


def git_identity(
    root: Path,
    *,
    project: str = PROJECT,
    repository: str | None = None,
    source_sha: str | None = None,
    baseline_sha: str | None = None,
) -> dict[str, Any]:
    root = Path(root).resolve()
    head_result = _git(root, "rev-parse", "HEAD")
    head = head_result.stdout.strip() if head_result.returncode == 0 else ""
    source = source_sha.strip() if source_sha else head
    baseline = baseline_sha.strip() if baseline_sha else source
    status_result = _git(root, "status", "--porcelain=v1", "--untracked-files=all")
    dirty = bool(status_result.stdout.strip()) if status_result.returncode == 0 else None
    violations: list[dict[str, str]] = []
    if not SHA40_RE.match(source):
        violations.append({
            "check": "git.exact_sha",
            "code": "INVALID_SOURCE_SHA",
            "path": ".",
            "message": "Exact 40-hex source Git SHA is required (run in git repo or pass --source-sha).",
        })
    if not SHA40_RE.match(baseline):
        violations.append({
            "check": "git.exact_sha",
            "code": "INVALID_BASELINE_SHA",
            "path": ".",
            "message": "Exact 40-hex baseline Git SHA is required (run in git repo or pass --baseline-sha).",
        })
    if source_sha and SHA40_RE.match(source) and head and source != head:
        dirty = True
    return {
        "project": project,
        "repository": repository or _repository_name(root),
        "source_sha": source if SHA40_RE.match(source) else None,
        "baseline_sha": baseline if SHA40_RE.match(baseline) else None,
        "head_sha": head if SHA40_RE.match(head) else None,
        "worktree_dirty": dirty,
        "violations": violations,
    }


def build_receipt(
    root: Path,
    *,
    mode: str = "static",
    project: str = PROJECT,
    repository: str | None = None,
    source_sha: str | None = None,
    baseline_sha: str | None = None,
    ownership_path: Path | None = None,
    schema_path: Path | None = None,
    temp_root: Path | None = None,
    timeout_seconds: int = 120,
) -> dict[str, Any]:
    root = Path(root).resolve()
    identity = git_identity(
        root,
        project=project,
        repository=repository,
        source_sha=source_sha,
        baseline_sha=baseline_sha,
    )
    git_violations = identity.pop("violations")
    static = validate_repository(root, ownership_path=ownership_path, schema_path=schema_path)
    checks: list[dict[str, Any]] = [{
        "id": "git.exact_sha",
        "status": "FAIL" if git_violations else "PASS",
        "detail": (
            f"source={identity['source_sha']} baseline={identity['baseline_sha']} dirty={identity['worktree_dirty']}"
            if not git_violations else f"{len(git_violations)} violation(s)"
        ),
        "evidence": ["."],
    }]
    checks.extend(static["checks"])
    violations: list[dict[str, str]] = list(git_violations) + list(static["violations"])
    replay_status: str | None = None
    replay_cleanup_removed: bool | None = None

    if mode == "replay":
        replay = replay_disposable(
            root,
            ownership_path=ownership_path,
            temp_root=temp_root,
            timeout_seconds=timeout_seconds,
        )
        replay_status = replay["status"]
        replay_cleanup_removed = replay.get("cleanup_removed")
        checks.extend(replay["checks"])
        violations.extend(replay["violations"])
    elif mode != "static":
        raise ValueError(f"unsupported mode: {mode}")

    violations = sorted(
        {tuple(sorted(item.items())): item for item in violations}.values(),
        key=lambda item: (
            CHECK_ORDER.index(item["check"]) if item.get("check") in CHECK_ORDER else 999,
            item.get("code", ""),
            item.get("path", ""),
            item.get("message", ""),
        ),
    )
    checks = list({check["id"]: check for check in checks}.values())
    checks.sort(key=lambda check: CHECK_ORDER.index(check["id"]) if check["id"] in CHECK_ORDER else 999)

    status = _overall_status(mode, checks, violations, replay_status)
    receipt: dict[str, Any] = {
        "schema": RECEIPT_SCHEMA,
        "task_id": TASK_ID,
        "project": identity["project"],
        "repository": identity["repository"],
        "mode": mode,
        "baseline_sha": identity["baseline_sha"],
        "source_sha": identity["source_sha"],
        "head_sha": identity["head_sha"],
        "worktree_dirty": identity["worktree_dirty"],
        "observed_at_utc": utc_now(),
        "status": status,
        "checks": checks,
        "violations": violations,
        "summary": _summary(checks, violations),
        "evidence": {
            "ownership": "database/alphadev/ownership.json",
            "schema": "contracts/data-ownership.schema.json",
            "readme": "database/alphadev/README.md",
            "architecture": "docs/architecture/AD-01-DATA-BOUNDARIES.md",
            "tests": "tests/unit/test_data_boundaries.py",
            "fixtures": "tests/fixtures/data_boundaries",
            "database_evidence": static["evidence"],
        },
    }
    if mode == "replay":
        receipt["disposable_replay"] = {
            "status": replay_status,
            "cleanup_removed": replay_cleanup_removed,
            "existing_server_used": False,
            "network_listener": False,
        }
    return sanitize_payload(receipt)


def _overall_status(
    mode: str,
    checks: list[dict[str, Any]],
    violations: list[dict[str, str]],
    replay_status: str | None,
) -> str:
    if violations or any(check["status"] == "FAIL" for check in checks):
        return "FAIL"
    if mode == "replay":
        if replay_status in {"NOT_RUN", "PARTIAL", "BLOCKED", "UNKNOWN", "FAIL"}:
            return replay_status if replay_status != "FAIL" else "FAIL"
        if any(check["status"] in {"NOT_RUN", "BLOCKED", "UNKNOWN"} for check in checks):
            return "NOT_RUN"
    if any(check["status"] not in {"PASS"} for check in checks):
        return "PARTIAL"
    return "PASS"


def render_receipt_json(receipt: dict[str, Any]) -> str:
    return json.dumps(receipt, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def render_human(receipt: dict[str, Any]) -> str:
    lines = [
        f"Status: {receipt['status']} ({receipt['mode']})",
        f"Task: {receipt['task_id']} | source={receipt['source_sha']} | baseline={receipt['baseline_sha']}",
        f"Checks: {receipt['summary']['checks_passed']}/{receipt['summary']['checks_total']} passed, violations={receipt['summary']['violations']}",
    ]
    for check in receipt["checks"]:
        lines.append(f"  {check['status']:8} {check['id']} — {check['detail']}")
    for violation in receipt["violations"][:20]:
        lines.append(f"  VIOLATION {violation['code']} [{violation['path']}]: {violation['message']}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Disposable PostgreSQL replay
# ---------------------------------------------------------------------------


class ReplayError(RuntimeError):
    def __init__(self, message: str, *, expected: bool = False, output: str = "") -> None:
        super().__init__(message)
        self.expected = expected
        self.output = output


def _clean_env() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    return env


def replay_disposable(
    root: Path,
    *,
    ownership_path: Path | None = None,
    temp_root: Path | None = None,
    timeout_seconds: int = 120,
) -> dict[str, Any]:
    root = Path(root).resolve()
    base = root / "database" / "alphadev"
    checks: list[dict[str, Any]] = []
    violations: list[dict[str, str]] = []
    cleanup_removed: bool | None = None

    def add_check(check_id: str, ok: bool, detail: str, *, evidence: list[str] | None = None) -> None:
        checks.append({
            "id": check_id,
            "status": "PASS" if ok else "FAIL",
            "detail": detail,
            "evidence": evidence or [],
        })
        if not ok:
            violations.append({
                "check": check_id,
                "code": "REPLAY_CHECK_FAILED",
                "path": "database/alphadev",
                "message": detail,
            })

    def not_run(check_id: str, detail: str) -> None:
        checks.append({"id": check_id, "status": "NOT_RUN", "detail": detail, "evidence": []})

    ownership, error = load_ownership(root, ownership_path)
    if ownership is None:
        add_check("replay.postgres_binaries", False, error or "ownership unavailable")
        return {
            "status": "FAIL",
            "checks": checks,
            "violations": violations,
            "cleanup_removed": None,
        }

    binaries = {name: shutil.which(name) for name in ("initdb", "pg_ctl", "psql")}
    missing = [name for name, path in binaries.items() if not path]
    if missing:
        checks.append({
            "id": "replay.postgres_binaries",
            "status": "NOT_RUN",
            "detail": f"POSTGRES_BINARIES_MISSING: {', '.join(missing)} (replay not run; not PASS)",
            "evidence": [],
        })
        for check_id in (
            "replay.disposable_cluster", "replay.apply_roles_migrations_grants",
            "replay.role_privileges", "replay.cross_module_write_denied",
            "replay.idempotent_upserts", "replay.quality_deferred_constraint",
            "replay.read_model_consistency", "replay.cleanup",
        ):
            not_run(check_id, "PostgreSQL binaries unavailable.")
        return {"status": "NOT_RUN", "checks": checks, "violations": violations, "cleanup_removed": None}
    checks.append({
        "id": "replay.postgres_binaries",
        "status": "PASS",
        "detail": "initdb, pg_ctl and psql found; disposable local cluster only.",
        "evidence": [],
    })

    if temp_root is not None:
        candidate = Path(temp_root)
        if not candidate.is_absolute():
            add_check("replay.disposable_cluster", False, "TEMP_ROOT_NOT_ABSOLUTE: explicit temp root must be absolute.")
            return {"status": "FAIL", "checks": checks, "violations": violations, "cleanup_removed": None}
        candidate = candidate.resolve()
        if not candidate.is_dir() or candidate.is_symlink():
            add_check("replay.disposable_cluster", False, "TEMP_ROOT_INVALID: explicit temp root must be an existing non-symlink directory.")
            return {"status": "FAIL", "checks": checks, "violations": violations, "cleanup_removed": None}
    else:
        candidate = Path(tempfile.gettempdir()).resolve()

    cluster_dir: Path | None = None
    data_dir: Path | None = None
    sock_dir: Path | None = None
    log_file: Path | None = None
    started = False
    cluster_ready = False
    applied_ok = False
    psql_base: list[str] = []
    port = "55432"
    sanitize_terms: list[str] = []

    def sanitize_text(text: str, limit: int = 600) -> str:
        value = redact_text(text or "")
        for term, placeholder in sanitize_terms:
            if term:
                value = value.replace(term, placeholder)
        value = re.sub(r"\s+", " ", value).strip()
        if len(value) > limit:
            value = value[: limit - 1] + "…"
        return value

    def run_cmd(argv: list[str], *, timeout: int | None = None) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                argv,
                capture_output=True,
                text=True,
                check=False,
                env=_clean_env(),
                timeout=timeout or timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            raise ReplayError(f"COMMAND_TIMEOUT: {Path(argv[0]).name}") from exc

    def run_psql(sql: str, *, role: str | None = None, expect_error_contains: str | None = None) -> subprocess.CompletedProcess[str]:
        statement = f"SET ROLE {role};\n{sql}" if role else sql
        completed = run_cmd([*psql_base, "-At", "-c", statement])
        combined = (completed.stdout or "") + "\n" + (completed.stderr or "")
        if expect_error_contains is not None:
            if completed.returncode == 0:
                raise ReplayError(f"EXPECTED_DENIAL_NOT_ENFORCED: {expect_error_contains}", output=sanitize_text(combined))
            if expect_error_contains.lower() not in combined.lower():
                raise ReplayError(
                    f"UNEXPECTED_ERROR: expected {expect_error_contains!r}, got {sanitize_text(combined, 300)}",
                    output=sanitize_text(combined),
                )
            return completed
        if completed.returncode != 0:
            raise ReplayError(f"SQL_FAILED: {sanitize_text(combined, 400)}", output=sanitize_text(combined))
        return completed

    def scalar(sql: str, *, role: str | None = None) -> str:
        result = run_psql(sql, role=role)
        return (result.stdout or "").strip()

    def apply_file(rel_path: str) -> None:
        path = base / rel_path
        completed = run_cmd([*psql_base, "--single-transaction", "-f", str(path)])
        if completed.returncode != 0:
            combined = (completed.stdout or "") + "\n" + (completed.stderr or "")
            raise ReplayError(f"APPLY_FAILED {rel_path}: {sanitize_text(combined, 400)}")

    try:
        # Create a NEW disposable cluster directory under the explicit temp root.
        cluster_dir = Path(tempfile.mkdtemp(prefix="advpg-", dir=str(candidate)))
        sanitize_terms.extend([
            (str(cluster_dir), "<disposable-cluster>"),
            (str(candidate), "<temp-root>"),
        ])
        data_dir = cluster_dir / "d"
        sock_dir = cluster_dir / "s"
        log_file = cluster_dir / "p.log"
        sock_dir.mkdir(mode=0o700)

        init = run_cmd([
            str(binaries["initdb"]),
            "-D", str(data_dir),
            "-U", "bootstrap_superuser",
            "--auth=trust",
            "--no-sync",
            "--encoding=UTF8",
            "--locale=C",
        ])
        if init.returncode != 0:
            raise ReplayError(f"INITDB_FAILED: {sanitize_text((init.stdout or '') + (init.stderr or ''), 400)}")

        sock_sql = str(sock_dir).replace("'", "''")
        config_lines = [
            "listen_addresses = ''",
            f"unix_socket_directories = '{sock_sql}'",
            "unix_socket_permissions = 0700",
            f"port = {port}",
            "ssl = off",
            "fsync = off",
            "synchronous_commit = off",
            "full_page_writes = off",
            "shared_buffers = 32MB",
            "max_connections = 20",
            "logging_collector = off",
        ]
        with (data_dir / "postgresql.conf").open("a", encoding="utf-8") as handle:
            handle.write("\n# alphadev disposable replay settings\n")
            handle.write("\n".join(config_lines) + "\n")

        start = run_cmd([
            str(binaries["pg_ctl"]),
            "-D", str(data_dir),
            "-l", str(log_file),
            "-w",
            "-t", str(min(60, timeout_seconds)),
            "start",
        ])
        if start.returncode != 0:
            log_tail = ""
            if log_file and log_file.is_file():
                log_tail = log_file.read_text(encoding="utf-8", errors="replace")[-400:]
            raise ReplayError(f"PG_CTL_START_FAILED: {sanitize_text((start.stdout or '') + (start.stderr or '') + log_tail, 400)}")
        started = True

        psql_base = [
            str(binaries["psql"]),
            "-X", "-q", "-w",
            "-v", "ON_ERROR_STOP=1",
            "-h", str(sock_dir),
            "-p", port,
            "-U", "bootstrap_superuser",
            "-d", "postgres",
        ]

        # Prove Unix socket only: no TCP listener.
        listen = scalar("SHOW listen_addresses;")
        socket_ok = (sock_dir / f".s.PGSQL.{port}").exists()
        if listen != "" or not socket_ok:
            raise ReplayError("CLUSTER_NOT_SOCKET_ONLY: listen_addresses must be empty and Unix socket must exist.")
        cluster_ready = True
        add_check("replay.disposable_cluster", True, "New disposable cluster started under explicit temp root; Unix socket only, no TCP listener.")

        # Apply roles + schemas -> module migrations in declared order -> grants.
        roles_cfg = ownership.get("roles") if isinstance(ownership.get("roles"), dict) else {}
        role_files = sorted(str(item) for item in roles_cfg.get("role_files", []))
        grant_files = sorted(str(item) for item in roles_cfg.get("grant_files", []))
        modules = ownership.get("modules") if isinstance(ownership.get("modules"), list) else []
        module_order = ownership.get("module_order") if isinstance(ownership.get("module_order"), list) else []
        for rel_path in role_files:
            apply_file(rel_path)
        applied_migrations: list[str] = []
        for module_name in module_order:
            module = next((item for item in modules if item.get("name") == module_name), None)
            if not module:
                raise ReplayError(f"MISSING_MODULE_IN_OWNERSHIP: {module_name}")
            for rel_path in module.get("migrations", []):
                apply_file(str(rel_path))
                applied_migrations.append(str(rel_path))
        for rel_path in grant_files:
            apply_file(rel_path)
        add_check(
            "replay.apply_roles_migrations_grants",
            True,
            f"Applied {len(role_files)} role/schema files, {len(applied_migrations)} module migrations in declared order, {len(grant_files)} grant files.",
        )
        applied_ok = True

        # Role privilege shape.
        role_list = sorted(MODULE_ROLES.values())
        role_array = "ARRAY[" + ",".join(f"'{role}'" for role in role_list) + "]"
        role_check = scalar(
            f"SELECT count(*) FROM pg_roles WHERE rolname = ANY({role_array}) "
            "AND rolcanlogin = false AND rolsuper = false;"
        )
        schema_array = "ARRAY[" + ",".join(f"'{name}'" for name in REQUIRED_MODULES) + "]"
        schema_check = scalar(f"SELECT count(*) FROM pg_namespace WHERE nspname = ANY({schema_array});")
        if role_check != str(len(MODULE_ROLES)) or schema_check != str(len(REQUIRED_MODULES)):
            raise ReplayError(f"ROLE_OR_SCHEMA_COUNT_MISMATCH: roles={role_check} schemas={schema_check}")
        add_check("replay.role_privileges", True, "8 NOLOGIN/NOSUPERUSER module roles and 8 module schemas present.")

        sha_a = "a" * 40
        sha_b = "b" * 40
        sha_c = "c" * 40
        sha_d = "d" * 40
        sha_e = "e" * 40
        sha64 = lambda char: char * 64  # noqa: E731

        # Seed own-module data as each module role (synthetic only, no customer data).
        run_psql(
            "INSERT INTO core.projects (project_id, project_key, name, status) "
            "VALUES ('x2b', 'X2B', 'X2B', 'ACTIVE'), ('4prime', '4Prime', '4Prime', 'ACTIVE');\n"
            "INSERT INTO core.repositories (repository_id, project_id, provider, external_id, full_path, default_branch) "
            "VALUES ('x2b-repo', 'x2b', 'GITLAB', '88226300', 'x2b-group/x2b-project', 'main'), "
            "('4prime-repo', '4prime', 'GITLAB', '88405238', 'x2b-group/4prime-app', 'main');\n"
            "INSERT INTO core.external_task_refs (task_ref_id, project_id, provider, workspace_key, project_key, external_task_id, identifier, board_ref) "
            "VALUES ('x2b-69-ref', 'x2b', 'xplan', 'ratexai', 'X2B', '637', 'X2B-69', '/ratexai/X2B');",
            role="alphadev_core",
        )
        run_psql(
            "INSERT INTO governance.canons (canon_id, project_id, scope, kind, path, title, status) "
            "VALUES ('canon-architecture', 'x2b', 'PROJECT', 'ARCHITECTURE', 'docs/architecture/AD-01-DATA-BOUNDARIES.md', 'AD-01 Data Boundaries', 'ACTIVE');\n"
            "INSERT INTO governance.contracts (contract_id, canon_id, schema_id, version, path, status, content_sha256) "
            f"VALUES ('contract-data-ownership', 'canon-architecture', 'alphadev.data-ownership', 'v1', 'contracts/data-ownership.schema.json', 'ACTIVE', '{sha64('a')}');\n"
            "INSERT INTO governance.contract_revisions (revision_id, contract_id, revision_no, content_sha256, source_path) "
            f"VALUES ('rev-1', 'contract-data-ownership', 1, '{sha64('b')}', 'contracts/data-ownership.schema.json');\n"
            "INSERT INTO governance.consumers (consumer_id, contract_id, consumer_name, consumer_kind) "
            "VALUES ('consumer-analytics', 'contract-data-ownership', 'analytics', 'MODULE');\n"
            "INSERT INTO governance.checks (check_id, contract_id, check_key, status, source_sha, evidence_ref, observed_at) "
            f"VALUES ('check-1', 'contract-data-ownership', 'data-boundaries-static', 'PASS', '{sha_a}', 'database/alphadev/README.md', now());\n"
            "INSERT INTO governance.evidence_refs (evidence_id, project_id, task_ref_id, kind, reference, sha256, source_sha, freshness_status) "
            f"VALUES ('ev-1', 'x2b', 'x2b-69-ref', 'report', 'evidence/report.md', '{sha64('c')}', '{sha_a}', 'CURRENT');\n"
            "INSERT INTO governance.exceptions (exception_id, project_id, class, disposition, component, failed_gate, owner_action, status) "
            "VALUES ('ex-1', 'x2b', 'EX-02', 'NEEDS_OWNER', 'runtime', 'G13', 'Restore runtime', 'OPEN');",
            role="alphadev_governance",
        )
        run_psql(
            "INSERT INTO factory.model_profiles (model_profile_id, provider, model_id, variant) "
            "VALUES ('model-flash', 'opencode-go', 'deepseek-v4.1-flash', 'max');\n"
            "INSERT INTO factory.agents (agent_id, project_id, display_key, agent_kind) "
            "VALUES ('agent-exec', 'x2b', 'x2b/executor', 'AGENT'), ('agent-review', 'x2b', 'x2b/reviewer', 'AGENT');\n"
            "INSERT INTO factory.teams (team_id, project_id, name) VALUES ('team-core', 'x2b', 'core-delivery');\n"
            "INSERT INTO factory.team_members (team_id, agent_id, role_key) VALUES ('team-core', 'agent-exec', 'executor');\n"
            "INSERT INTO factory.runs (run_id, project_id, task_ref_id, agent_id, team_id, workflow_id, status, base_sha, head_sha, started_at, ended_at) "
            f"VALUES ('run-1', 'x2b', 'x2b-69-ref', 'agent-exec', 'team-core', 'workflow-1', 'COMPLETED', '{sha_b}', '{sha_c}', now() - interval '10 minutes', now() - interval '5 minutes');\n"
            "INSERT INTO factory.acceptance_refs (acceptance_ref_id, project_id, task_ref_id, run_id, receipt_id, receipt_kind, receipt_ref, verdict) "
            "VALUES ('acc-1', 'x2b', 'x2b-69-ref', 'run-1', 'receipt-1', 'QUALITY_RECEIPT', 'quality/receipt-1.json', 'ACCEPT');",
            role="alphadev_factory",
        )
        # Deferred self-FK: child inserted before parent in one transaction.
        run_psql(
            "BEGIN;\n"
            "INSERT INTO factory.sessions (session_id, run_id, parent_session_id, agent_id, model_profile_id, provider, source_session_id, role_key, started_at, ended_at) "
            "VALUES ('session-child', 'run-1', 'session-root', 'agent-exec', 'model-flash', 'OPENCODE', 'ses_child', 'subagent', now() - interval '9 minutes', now() - interval '6 minutes');\n"
            "INSERT INTO factory.sessions (session_id, run_id, parent_session_id, agent_id, model_profile_id, provider, source_session_id, role_key, started_at, ended_at) "
            "VALUES ('session-root', 'run-1', NULL, 'agent-exec', 'model-flash', 'OPENCODE', 'ses_root', 'executor', now() - interval '10 minutes', now() - interval '5 minutes');\n"
            "COMMIT;",
            role="alphadev_factory",
        )
        run_psql(
            f"INSERT INTO context.checkpoints (checkpoint_id, project_id, repository_id, run_id, session_id, checkpoint_key, branch, head_sha, worktree_ref, status) "
            f"VALUES ('cp-1', 'x2b', 'x2b-repo', 'run-1', 'session-root', 'cp-1', 'codex/x2b-69', '{sha_c}', 'worktree://x2b-69', 'CREATED');\n"
            "INSERT INTO context.context_snapshots (snapshot_id, snapshot_key, project_id, task_ref_id, run_id, session_id, content_sha256, byte_size, source_count, sources_json, freshness) "
            f"VALUES ('snap-1', 'x2b-69:snapshot:1', 'x2b', 'x2b-69-ref', 'run-1', 'session-root', '{sha64('d')}', 128, 2, "
            "'[\"docs/architecture/AD-01-DATA-BOUNDARIES.md\", \"database/alphadev/README.md\"]'::jsonb, 'CURRENT');\n"
            f"INSERT INTO context.git_cursors (cursor_id, repository_id, ref_name, observed_sha, source) "
            f"VALUES ('cursor-1', 'x2b-repo', 'main', '{sha_d}', 'GIT');",
            role="alphadev_context",
        )
        run_psql(
            "INSERT INTO knowledge.documents (document_id, project_id, path, kind, title, status) "
            "VALUES ('doc-1', 'x2b', 'docs/architecture/AD-01-DATA-BOUNDARIES.md', 'ADR', 'AD-01 Data Boundaries', 'ACTIVE');\n"
            "INSERT INTO knowledge.revisions (revision_id, document_id, revision_no, content_sha256, author_kind) "
            f"VALUES ('rev-doc-1', 'doc-1', 1, '{sha64('e')}', 'TOOL');\n"
            "INSERT INTO knowledge.provenance (provenance_id, revision_id, source_kind, source_ref, sha256, extracted_at, confirmed) "
            f"VALUES ('prov-1', 'rev-doc-1', 'GIT', 'commit:{sha_e}', '{sha64('e')}', now(), true);\n"
            "INSERT INTO knowledge.known_errors (error_id, project_id, signature, summary, prevention, status) "
            "VALUES ('ke-1', 'x2b', 'cross-module-write', 'Cross-module write attempted', 'Use module-owned tables', 'MITIGATED');",
            role="alphadev_knowledge",
        )
        gates = (
            "'financial_integrity','security','architecture_integrity','mandatory_acceptance_criteria',"
            "'exact_sha_evidence_integrity','mandatory_tests','required_independent_review',"
            "'production_authorization','critical_false_safe','unauthorized_external_effects'"
        )
        run_psql(
            "BEGIN;\n"
            "INSERT INTO quality.quality_receipts (receipt_id, project_id, task_ref_id, run_id, source_sha, candidate_sha, quality_verdict, resource_verdict, overall_verdict, receipt_json, receipt_sha256, observed_at) "
            f"VALUES ('receipt-1', 'x2b', 'x2b-69-ref', 'run-1', '{sha_a}', '{sha_b}', 'PASS', 'PASS', 'ACCEPT', "
            f"'{{\"schema\":\"alpha-wiki.engineering-quality.v1\"}}'::jsonb, '{sha64('f')}', now());\n"
            "INSERT INTO quality.critical_gate_results (receipt_id, gate_name, status) "
            f"SELECT 'receipt-1', gate, 'PASS' FROM unnest(ARRAY[{gates}]) AS gate;\n"
            "INSERT INTO quality.metric_results (receipt_id, metric_id, status) "
            "SELECT 'receipt-1', 'Q' || lpad(g::text, 2, '0'), 'UNKNOWN' FROM generate_series(1, 15) AS g;\n"
            "COMMIT;",
            role="alphadev_quality",
        )
        run_psql(
            "INSERT INTO quality.test_runs (test_run_id, project_id, run_id, source_sha, suite, status, passed_tests, failed_tests, skipped_tests, total_tests, duration_ms) "
            f"VALUES ('test-1', 'x2b', 'run-1', '{sha_b}', 'data-boundaries', 'PASS', 12, 0, 0, 12, 42);\n"
            "INSERT INTO quality.coverage_reports (coverage_id, report_key, project_id, run_id, source_sha, scope_path, line_coverage_pct) "
            f"VALUES ('cov-1', 'x2b:{sha_b}:tools/data_boundaries.py', 'x2b', 'run-1', '{sha_b}', 'tools/data_boundaries.py', 88.50);\n"
            "INSERT INTO quality.acceptance_evidence (acceptance_id, project_id, task_ref_id, receipt_id, evidence_kind, evidence_ref, source_sha, verification_status, accepted) "
            f"VALUES ('ae-1', 'x2b', 'x2b-69-ref', 'receipt-1', 'QUALITY_RECEIPT', 'quality/receipt-1.json', '{sha_a}', 'LOCAL_PASS', true);",
            role="alphadev_quality",
        )
        run_psql(
            "INSERT INTO integrations.external_bindings (binding_id, project_id, provider, binding_key, external_ref, direction) "
            "VALUES ('bind-xplan', 'x2b', 'XPLAN', 'xplan:ratexai.X2B', '/ratexai/X2B', 'INBOUND');\n"
            "INSERT INTO integrations.ingestion_events (event_id, source_kind, source_event_id, idempotency_key, project_id, payload_sha256, status, observed_at) "
            f"VALUES ('ing-1', 'OPENCODE', 'ses_root:snapshot', 'opencode:ses_root:snapshot', 'x2b', '{sha64('0')}', 'INGESTED', now());\n"
            "INSERT INTO integrations.ingestion_cursors (cursor_id, source_kind, cursor_key, watermark_at, last_event_id) "
            "VALUES ('cur-1', 'OPENCODE', 'ses_root', now(), 'ing-1');",
            role="alphadev_integrations",
        )

        # Cross-module write denial checks.
        denied_cases = [
            ("core -> governance.canons INSERT", "alphadev_core", "INSERT INTO governance.canons (canon_id) VALUES ('denied-core');"),
            ("governance -> core.projects DELETE", "alphadev_governance", "DELETE FROM core.projects WHERE project_id = 'x2b';"),
            ("factory -> quality.quality_receipts INSERT", "alphadev_factory",
             f"INSERT INTO quality.quality_receipts (receipt_id, project_id, source_sha, quality_verdict, resource_verdict, overall_verdict, receipt_json, receipt_sha256, observed_at) VALUES ('denied-f', 'x2b', '{sha_a}', 'PASS', 'PASS', 'REWORK', '{{}}'::jsonb, '{sha64('9')}', now());"),
            ("quality -> knowledge.documents DELETE", "alphadev_quality", "DELETE FROM knowledge.documents WHERE document_id = 'doc-1';"),
            ("context -> factory.runs UPDATE", "alphadev_context", "UPDATE factory.runs SET status = 'FAILED' WHERE run_id = 'run-1';"),
            ("knowledge -> context.checkpoints INSERT", "alphadev_knowledge",
             "INSERT INTO context.checkpoints (checkpoint_id, project_id, checkpoint_key, status) VALUES ('denied-k', 'x2b', 'denied-k', 'CREATED');"),
            ("integrations -> core.projects UPDATE", "alphadev_integrations", "UPDATE core.projects SET name = 'denied' WHERE project_id = 'x2b';"),
            ("analytics -> factory.runs INSERT", "alphadev_analytics",
             f"INSERT INTO factory.runs (run_id, project_id, status) VALUES ('denied-a', 'x2b', 'QUEUED');"),
            ("analytics -> quality.quality_receipts UPDATE", "alphadev_analytics", "UPDATE quality.quality_receipts SET overall_verdict = 'REWORK' WHERE receipt_id = 'receipt-1';"),
            ("analytics -> factory.runs base-table SELECT", "alphadev_analytics", "SELECT count(*) FROM factory.runs;"),
            ("core -> analytics.project_metrics INSERT", "alphadev_core",
             "INSERT INTO analytics.project_metrics (project_id, metric_id, status, definition) VALUES ('x2b', 'denied', 'UNKNOWN', 'denied');"),
            ("integrations -> quality.critical_gate_results INSERT", "alphadev_integrations",
             "INSERT INTO quality.critical_gate_results (receipt_id, gate_name, status) VALUES ('receipt-1', 'security', 'FAIL');"),
        ]
        denied_ok = True
        for label, role, statement in denied_cases:
            try:
                run_psql(statement, role=role, expect_error_contains="permission denied")
            except ReplayError as exc:
                denied_ok = False
                add_check("replay.cross_module_write_denied", False, f"{label}: {exc}")
                break
        if denied_ok:
            add_check(
                "replay.cross_module_write_denied",
                True,
                f"All {len(denied_cases)} cross-module write/base-read attempts were denied with permission errors.",
            )

        # Deferred acceptance integrity: ACCEPT cannot commit without 10 gates / with FAIL gate.
        deferred_ok = True
        try:
            run_psql(
                "BEGIN;\n"
                "INSERT INTO quality.quality_receipts (receipt_id, project_id, source_sha, quality_verdict, resource_verdict, overall_verdict, receipt_json, receipt_sha256, observed_at) "
                f"VALUES ('receipt-2', 'x2b', '{sha_a}', 'PASS', 'PASS', 'ACCEPT', '{{}}'::jsonb, '{sha64('1')}', now());\n"
                "COMMIT;",
                role="alphadev_quality",
                expect_error_contains="QUALITY_ACCEPT_REQUIRES_10_CRITICAL_GATES",
            )
            run_psql(
                "BEGIN;\n"
                "INSERT INTO quality.quality_receipts (receipt_id, project_id, source_sha, quality_verdict, resource_verdict, overall_verdict, receipt_json, receipt_sha256, observed_at) "
                f"VALUES ('receipt-3', 'x2b', '{sha_a}', 'PASS', 'PASS', 'ACCEPT', '{{}}'::jsonb, '{sha64('2')}', now());\n"
                "INSERT INTO quality.critical_gate_results (receipt_id, gate_name, status) "
                f"SELECT 'receipt-3', gate, CASE WHEN gate = 'security' THEN 'FAIL' ELSE 'PASS' END FROM unnest(ARRAY[{gates}]) AS gate;\n"
                "COMMIT;",
                role="alphadev_quality",
                expect_error_contains="QUALITY_ACCEPT_FORBIDS_CRITICAL_GATE_FAILURE",
            )
            persisted = scalar("SELECT count(*) FROM quality.quality_receipts;", role="alphadev_quality")
            if persisted != "1":
                raise ReplayError(f"DEFERRED_ROLLBACK_MISMATCH: expected 1 receipt, got {persisted}")
        except ReplayError as exc:
            deferred_ok = False
            add_check("replay.quality_deferred_constraint", False, str(exc))
        if deferred_ok:
            add_check(
                "replay.quality_deferred_constraint",
                True,
                "ACCEPT without 10 gates and ACCEPT with a FAIL gate both failed at commit; only valid receipt persisted.",
            )

        # Idempotent repeated inserts and duplicate rejection.
        idempotency_ok = True
        try:
            run_psql(
                "INSERT INTO integrations.webhook_events (webhook_event_id, provider, delivery_id, event_type, payload_sha256, status) "
                f"VALUES ('wh-1', 'xplan', 'delivery-1', 'task.updated', '{sha64('3')}', 'RECEIVED') ON CONFLICT (provider, delivery_id) DO NOTHING;\n"
                "INSERT INTO integrations.webhook_events (webhook_event_id, provider, delivery_id, event_type, payload_sha256, status) "
                f"VALUES ('wh-2', 'xplan', 'delivery-1', 'task.updated', '{sha64('3')}', 'RECEIVED') ON CONFLICT (provider, delivery_id) DO NOTHING;",
                role="alphadev_integrations",
            )
            webhook_count = scalar("SELECT count(*) FROM integrations.webhook_events WHERE provider='xplan' AND delivery_id='delivery-1';", role="alphadev_integrations")
            if webhook_count != "1":
                raise ReplayError(f"WEBHOOK_IDEMPOTENCY_MISMATCH: {webhook_count}")

            run_psql(
                "INSERT INTO integrations.ingestion_events (event_id, source_kind, source_event_id, idempotency_key, project_id, payload_sha256, status, observed_at) "
                f"VALUES ('ing-2', 'OPENCODE', 'ses_root:snapshot', 'opencode:ses_root:snapshot:dup', 'x2b', '{sha64('0')}', 'SKIPPED', now()) "
                "ON CONFLICT (source_kind, source_event_id) DO NOTHING;\n"
                "INSERT INTO integrations.ingestion_events (event_id, source_kind, source_event_id, idempotency_key, project_id, payload_sha256, status, observed_at) "
                f"VALUES ('ing-3', 'OPENCODE', 'other-event', 'opencode:ses_root:snapshot', 'x2b', '{sha64('0')}', 'SKIPPED', now()) "
                "ON CONFLICT (idempotency_key) DO NOTHING;",
                role="alphadev_integrations",
            )
            event_count = scalar("SELECT count(*) FROM integrations.ingestion_events;", role="alphadev_integrations")
            if event_count != "1":
                raise ReplayError(f"INGESTION_IDEMPOTENCY_MISMATCH: {event_count}")
            try:
                run_psql(
                    "INSERT INTO integrations.ingestion_events (event_id, source_kind, source_event_id, idempotency_key, project_id, payload_sha256, status, observed_at) "
                    f"VALUES ('ing-dup', 'OPENCODE', 'ses_root:snapshot', 'opencode:dup-raw', 'x2b', '{sha64('0')}', 'INGESTED', now());",
                    role="alphadev_integrations",
                    expect_error_contains="duplicate key value violates unique constraint",
                )
            except ReplayError as exc:
                raise ReplayError(f"RAW_DUPLICATE_NOT_REJECTED: {exc}") from exc

            run_psql(
                "INSERT INTO integrations.ingestion_cursors (cursor_id, source_kind, cursor_key, watermark_at, last_event_id) "
                "VALUES ('cur-2', 'OPENCODE', 'ses_root', now(), 'ing-1') "
                "ON CONFLICT (source_kind, cursor_key) DO UPDATE SET watermark_at = EXCLUDED.watermark_at;",
                role="alphadev_integrations",
            )
            cursor_count = scalar("SELECT count(*) FROM integrations.ingestion_cursors WHERE source_kind='OPENCODE' AND cursor_key='ses_root';", role="alphadev_integrations")
            if cursor_count != "1":
                raise ReplayError(f"CURSOR_IDEMPOTENCY_MISMATCH: {cursor_count}")

            run_psql(
                "INSERT INTO factory.sessions (session_id, provider, source_session_id) "
                "VALUES ('session-dup', 'OPENCODE', 'ses_root') ON CONFLICT (provider, source_session_id) DO NOTHING;",
                role="alphadev_factory",
            )
            session_count = scalar("SELECT count(*) FROM factory.sessions;", role="alphadev_factory")
            if session_count != "2":
                raise ReplayError(f"SESSION_IDEMPOTENCY_MISMATCH: {session_count}")

            run_psql(
                "INSERT INTO quality.quality_receipts (receipt_id, project_id, source_sha, quality_verdict, resource_verdict, overall_verdict, receipt_json, receipt_sha256, observed_at) "
                f"VALUES ('receipt-dup', 'x2b', '{sha_a}', 'PASS', 'PASS', 'ACCEPT', '{{}}'::jsonb, '{sha64('f')}', now()) "
                "ON CONFLICT (receipt_sha256) DO NOTHING;",
                role="alphadev_quality",
            )
            receipt_count = scalar("SELECT count(*) FROM quality.quality_receipts;", role="alphadev_quality")
            if receipt_count != "1":
                raise ReplayError(f"QUALITY_RECEIPT_IDEMPOTENCY_MISMATCH: {receipt_count}")
        except ReplayError as exc:
            idempotency_ok = False
            add_check("replay.idempotent_upserts", False, str(exc))
        if idempotency_ok:
            add_check(
                "replay.idempotent_upserts",
                True,
                "Webhook, ingestion event, ingestion cursor, factory session and quality receipt idempotency held; raw duplicate rejected.",
            )

        # Read-model projection: refresh twice as analytics, compare source views.
        consistency_ok = True
        try:
            refreshed_once = scalar("SELECT analytics.refresh_project_metrics('x2b');", role="alphadev_analytics")
            refreshed_twice = scalar("SELECT analytics.refresh_project_metrics('x2b');", role="alphadev_analytics")
            if refreshed_once != "4" or refreshed_twice != "4":
                raise ReplayError(f"REFRESH_COUNT_MISMATCH: {refreshed_once}/{refreshed_twice}")
            metric_count = scalar("SELECT count(*) FROM analytics.project_metrics WHERE project_id = 'x2b';", role="alphadev_analytics")
            mismatches = scalar("SELECT count(*) FROM analytics.v_project_metric_consistency WHERE project_id = 'x2b' AND consistency <> 'OK';", role="alphadev_analytics")
            values = scalar(
                "SELECT string_agg(metric_id || '=' || value_numeric::int, ',' ORDER BY metric_id) "
                "FROM analytics.project_metrics WHERE project_id = 'x2b';",
                role="alphadev_analytics",
            )
            expected_values = "accepted_receipts_total=1,agent_runs_total=1,quality_receipts_total=1,sessions_total=2"
            if metric_count != "4" or mismatches != "0" or values != expected_values:
                raise ReplayError(
                    f"READ_MODEL_MISMATCH: count={metric_count} mismatches={mismatches} values={values}"
                )
            view_read = scalar("SELECT count(*) FROM factory.v_analytics_runs;", role="alphadev_analytics")
            if view_read != "1":
                raise ReplayError(f"ANALYTICS_VIEW_READ_MISMATCH: {view_read}")
        except ReplayError as exc:
            consistency_ok = False
            add_check("replay.read_model_consistency", False, str(exc))
        if consistency_ok:
            add_check(
                "replay.read_model_consistency",
                True,
                "Analytics refreshed project_metrics twice idempotently; consistency view has 0 mismatches and source counts match.",
            )

        checks.append({
            "id": "replay.cleanup",
            "status": "PASS",
            "detail": "Cleanup pending.",
            "evidence": [],
        })

    except ReplayError as exc:
        if not cluster_ready:
            add_check("replay.disposable_cluster", False, str(exc))
        elif not applied_ok:
            add_check("replay.apply_roles_migrations_grants", False, str(exc))
        else:
            violations.append({
                "check": "replay.role_privileges",
                "code": "REPLAY_CHECK_FAILED",
                "path": "database/alphadev",
                "message": str(exc),
            })
    except Exception as exc:  # pragma: no cover - defensive
        violations.append({
            "check": "replay.disposable_cluster",
            "code": "REPLAY_UNEXPECTED_ERROR",
            "path": "database/alphadev",
            "message": redact_text(f"{type(exc).__name__}: {exc}"),
        })
    finally:
        # Always stop and remove the disposable cluster, even on failure.
        if started and data_dir is not None and binaries.get("pg_ctl"):
            try:
                run_cmd([str(binaries["pg_ctl"]), "-D", str(data_dir), "-m", "immediate", "-w", "-t", "20", "stop"])
            except Exception:
                pass
        if cluster_dir is not None:
            try:
                shutil.rmtree(cluster_dir, ignore_errors=False)
                cleanup_removed = not cluster_dir.exists()
            except OSError:
                shutil.rmtree(cluster_dir, ignore_errors=True)
                cleanup_removed = not cluster_dir.exists()
        else:
            cleanup_removed = True

    # Replace any pending cleanup check with final state.
    checks = [check for check in checks if check["id"] != "replay.cleanup"]
    cleanup_ok = bool(cleanup_removed)
    add_check(
        "replay.cleanup",
        cleanup_ok,
        "Disposable cluster stopped and directory removed." if cleanup_ok else "Disposable cluster directory could not be removed.",
    )

    # Mark unexecuted replay checks as NOT_RUN if setup failed early.
    done_ids = {check["id"] for check in checks}
    replay_order = [item for item in CHECK_ORDER if item.startswith("replay.")]
    for check_id in replay_order:
        if check_id not in done_ids:
            checks.append({
                "id": check_id,
                "status": "NOT_RUN",
                "detail": "Skipped because an earlier replay step failed.",
                "evidence": [],
            })
    checks.sort(key=lambda check: replay_order.index(check["id"]) if check["id"] in replay_order else 999)

    status = _replay_status(checks, violations, cleanup_removed)
    return {
        "status": status,
        "checks": checks,
        "violations": violations,
        "cleanup_removed": cleanup_removed,
    }


def _replay_status(checks: list[dict[str, Any]], violations: list[dict[str, str]], cleanup_removed: bool | None) -> str:
    if violations or any(check["status"] == "FAIL" for check in checks):
        return "FAIL"
    if any(check["status"] in {"NOT_RUN", "BLOCKED", "UNKNOWN"} for check in checks):
        return "NOT_RUN"
    if cleanup_removed is not True:
        return "PARTIAL"
    return "PASS"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _write_output(path: Path | None, text: str) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tools.data_boundaries",
        description="AD-01-DATA-BOUNDARIES: validate AlphaDev module data ownership and replay in a disposable PostgreSQL cluster.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_common(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--root", type=Path, default=Path("."), help="repository root (default: current directory)")
        sub.add_argument("--ownership", type=Path, default=None, help="override path to ownership.json")
        sub.add_argument("--schema", type=Path, default=None, help="override path to data-ownership.schema.json")
        sub.add_argument("--project", default=PROJECT, help="project name recorded in receipt")
        sub.add_argument("--repository", default=None, help="repository label recorded in receipt")
        sub.add_argument("--source-sha", default=None, help="explicit 40-hex source Git SHA (default: git HEAD)")
        sub.add_argument("--baseline-sha", default=None, help="explicit 40-hex baseline Git SHA (default: source SHA)")
        sub.add_argument("--format", choices=("human", "json"), default="human", help="stdout format")
        sub.add_argument("--output", type=Path, default=None, help="write deterministic JSON receipt to PATH")

    validate_parser = subparsers.add_parser("validate", help="static ownership/migration/grant validation only")
    add_common(validate_parser)

    replay_parser = subparsers.add_parser("replay", help="static validation plus disposable local PostgreSQL replay")
    add_common(replay_parser)
    replay_parser.add_argument("--temp-root", type=Path, default=None, help="explicit existing temp directory for the disposable cluster")
    replay_parser.add_argument("--timeout-seconds", type=int, default=120, help="per-command timeout (default: 120)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    mode = "replay" if args.command == "replay" else "static"
    receipt = build_receipt(
        args.root,
        mode=mode,
        project=args.project,
        repository=args.repository,
        source_sha=args.source_sha,
        baseline_sha=args.baseline_sha,
        ownership_path=args.ownership,
        schema_path=args.schema,
        temp_root=getattr(args, "temp_root", None),
        timeout_seconds=getattr(args, "timeout_seconds", 120),
    )
    output_text = render_receipt_json(receipt)
    _write_output(args.output, output_text)
    if args.format == "json":
        sys.stdout.write(output_text)
    else:
        sys.stdout.write(render_human(receipt) + "\n")
    if receipt["status"] == "PASS":
        return 0
    if receipt["status"] == "FAIL":
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
