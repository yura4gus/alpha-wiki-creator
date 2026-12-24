#!/usr/bin/env python3
"""Read-only X-Plan reconciliation and authorization-safe sync planning (V6-A09).

This module is deliberately offline and write-free:

* it consumes read-only X-Plan snapshots/JSON plus local AlphaDev binding/
  evidence records; it has no HTTP client, no network imports and no write
  execution path;
* it maps native issue identifiers to deterministic AlphaDev task ids
  (``task-<id>`` workflow ids, matching ``agent_factory.xplan``) and carries
  run/session/evidence references;
* it never treats a native board ``Done`` column as acceptance: acceptance is
  accepted only when explicit acceptance evidence fields are valid for the
  exact SHA and required delivery level;
* it reuses ``tools/xplan_dry_run.plan_transition`` (unchanged) for transition
  decisions and emits only ``SKIP_CONFLICT``/``STALE_SHA``/``UNKNOWN``/
  ``GATE_PENDING``/``NO_CHANGE``/``PROPOSE``/``NEEDS_OWNER``/``REWORK``
  reconciliation results;
* dry-run planned write payloads are emitted only when the explicit
  ``--authorize-planned-writes`` flag is supplied; even then they are payloads
  with ``dry_run=true`` and ``executed=false``, never network calls or writes;
* duplicate bindings/issues are never converted into create-task requests.

Contract: ``contracts/xplan-sync.schema.json`` (``alphadev.xplan-reconciliation/1``
and ``alphadev.xplan-native-binding/1``).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import sys
import types
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

RECONCILIATION_SCHEMA = "alphadev.xplan-reconciliation/1"
NATIVE_BINDING_SCHEMA = "alphadev.xplan-native-binding/1"
AUTH_FLAG = "--authorize-planned-writes"

DECISIONS = (
    "NO_CHANGE",
    "PROPOSE",
    "GATE_PENDING",
    "SKIP_CONFLICT",
    "STALE_SHA",
    "UNKNOWN",
    "NEEDS_OWNER",
    "REWORK",
)
ACCEPTANCE_STATUSES = ("ACCEPTED", "NOT_ACCEPTED", "STALE", "UNKNOWN")

SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SHA64_RE = re.compile(r"^[0-9a-f]{64}$")
TASK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
SECRET_PATTERNS = (
    re.compile(r"(?i)(?:api[_-]?key|access[_-]?token|token|secret|password|passwd|"
               r"private[_-]?key)\s*[:=]\s*\S+"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{8,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]+\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"(?i)\bBearer\s+\S+"),
    re.compile(r"(?i)\bBasic\s+[A-Za-z0-9+/=]{8,}"),
    re.compile(r"://[^/\s:@]+:[^/\s@]+@"),
)

STATE_TYPE_MAP = {
    "backlog": "BACKLOG",
    "unstarted": "TODO",
    "started": "IN_PROGRESS",
    "completed": "DONE",
    "canceled": "CANCELED",
    "cancelled": "CANCELED",
}
NAME_MAP = {
    "backlog": "BACKLOG",
    "todo": "TODO",
    "to do": "TODO",
    "in progress": "IN_PROGRESS",
    "in_progress": "IN_PROGRESS",
    "started": "IN_PROGRESS",
    "done": "DONE",
    "completed": "DONE",
    "canceled": "CANCELED",
    "cancelled": "CANCELED",
    "rework": "REWORK",
}


class XPlanReconcileError(ValueError):
    """The snapshot, binding or reconciliation request is invalid."""


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _clean(value: Any, limit: int = 400) -> str | None:
    if value is None:
        return None
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    text = CONTROL_RE.sub("", text)
    for pattern in SECRET_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[: max(0, limit - 3)] + "..."
    return text or None


def _clean_text(value: Any, limit: int = 400) -> str:
    return _clean(value, limit) or ""


def _is_int(value: Any) -> bool:
    return type(value) is int


def derive_task_id(identifier: str) -> str:
    """Deterministic branch/workflow-safe task id, matching agent_factory.xplan."""
    if not isinstance(identifier, str) or not identifier.strip():
        raise XPlanReconcileError("native issue identifier must be a non-empty string")
    candidate = re.sub(r"[^a-z0-9._-]+", "-", identifier.strip().lower()).strip("-._")
    if not candidate or not TASK_ID_RE.fullmatch(candidate) or candidate in {".", ".."}:
        raise XPlanReconcileError(f"cannot derive a safe task id from {identifier!r}")
    return candidate


def _semantic_column(column_id: Any, name: Any, state_type: Any) -> str:
    if isinstance(state_type, str):
        mapped = STATE_TYPE_MAP.get(state_type.strip().lower())
        if mapped:
            return mapped
    if isinstance(name, str):
        mapped = NAME_MAP.get(name.strip().lower())
        if mapped:
            return mapped
    return "UNKNOWN"


def _parse_columns(raw: Any) -> tuple[dict[str, int], dict[int, dict[str, Any]]]:
    columns: dict[str, int] = {}
    by_id: dict[int, dict[str, Any]] = {}
    if raw is None:
        return columns, by_id
    if isinstance(raw, Mapping):
        for name, value in raw.items():
            if not isinstance(name, str) or not name.strip():
                raise XPlanReconcileError("column map keys must be non-empty strings")
            if not _is_int(value) or value < 1:
                raise XPlanReconcileError(f"column map value for {name} must be an integer >= 1")
            key = name.strip().upper()
            if key == "CANCELLED":
                key = "CANCELED"
            columns[key] = value
            by_id.setdefault(value, {
                "name": key.replace("_", " ").title(),
                "state_type": {
                    "BACKLOG": "backlog",
                    "TODO": "unstarted",
                    "IN_PROGRESS": "started",
                    "DONE": "completed",
                    "CANCELED": "canceled",
                    "REWORK": "started",
                }.get(key),
            })
        return columns, by_id
    if isinstance(raw, list):
        for index, item in enumerate(raw):
            if not isinstance(item, Mapping):
                raise XPlanReconcileError(f"columns[{index}] must be an object")
            column_id = item.get("id")
            if not _is_int(column_id) or column_id < 1:
                raise XPlanReconcileError(f"columns[{index}].id must be an integer >= 1")
            name = _clean(item.get("name"), 100)
            state_type = item.get("stateType") or item.get("state_type")
            if not isinstance(state_type, str) or not state_type.strip():
                state_type = None
            by_id[column_id] = {"name": name, "state_type": state_type}
            semantic = _semantic_column(column_id, name, state_type)
            if semantic != "UNKNOWN":
                columns.setdefault(semantic, column_id)
        return columns, by_id
    raise XPlanReconcileError("columns must be an object or a list")


def _project_from(raw_project: Any, doc: Mapping[str, Any]) -> dict[str, Any]:
    project: Any = raw_project if isinstance(raw_project, Mapping) else {}
    nested = project.get("project") if isinstance(project, Mapping) else None
    if isinstance(nested, Mapping) and any(key in nested for key in ("id", "ref", "key", "name")):
        project = nested
    project_id = project.get("id") if isinstance(project, Mapping) else None
    if not _is_int(project_id):
        project_id = project.get("projectId") if isinstance(project, Mapping) else None
    if not _is_int(project_id):
        project_id = doc.get("project_id") if _is_int(doc.get("project_id")) else None
    project_ref = None
    project_key = None
    project_name = None
    if isinstance(project, Mapping):
        project_ref = _clean(project.get("ref") or project.get("projectRef"), 200)
        project_key = _clean(project.get("key") or project.get("projectKey"), 100)
        project_name = _clean(project.get("name"), 200)
    if not project_ref:
        project_ref = _clean(doc.get("project_ref"), 200)
    if not project_key:
        project_key = _clean(doc.get("project_key"), 100)
    if not project_name:
        project_name = _clean(doc.get("project_name"), 200)
    return {
        "id": project_id if _is_int(project_id) else None,
        "ref": project_ref,
        "key": project_key,
        "name": project_name,
    }


def _normalize_issue(raw: Any, *, columns: Mapping[str, int],
                     columns_by_id: Mapping[int, Mapping[str, Any]],
                     project_ref: str | None) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise XPlanReconcileError("snapshot issues must be objects")
    issue_id = raw.get("id")
    if not _is_int(issue_id):
        issue_id = None
    identifier = raw.get("identifier")
    if not isinstance(identifier, str) or not identifier.strip():
        identifier = None
    else:
        identifier = _clean(identifier, 200)

    column_id = raw.get("columnId", raw.get("column_id"))
    if not _is_int(column_id):
        column_id = None
    updated_at = raw.get("updatedAt", raw.get("updated_at"))
    if not isinstance(updated_at, str) or not updated_at.strip():
        updated_at = None
    else:
        updated_at = _clean(updated_at, 100)

    column_raw = raw.get("column")
    column_name = None
    column_state_type = None
    if isinstance(column_raw, Mapping):
        column_name = _clean(column_raw.get("name"), 100)
        state_type = column_raw.get("stateType", column_raw.get("state_type"))
        if isinstance(state_type, str) and state_type.strip():
            column_state_type = _clean(state_type, 50)
    if column_id is not None and column_id in columns_by_id:
        meta = columns_by_id[column_id]
        if column_name is None:
            column_name = _clean(meta.get("name"), 100)
        if column_state_type is None and meta.get("state_type"):
            column_state_type = _clean(meta.get("state_type"), 50)

    board_status = _semantic_column(column_id, column_name, column_state_type)
    if board_status == "UNKNOWN" and column_id is not None:
        for key, value in columns.items():
            if value == column_id:
                board_status = key
                break
    column_title = (column_name or "").strip().lower()
    board_done = (
        board_status == "DONE"
        or (column_state_type or "").strip().lower() == "completed"
        or column_title == "done"
    )
    archived_raw = raw.get("archived")
    archived = bool(archived_raw) or bool(raw.get("archivedAt"))
    title = _clean(raw.get("title"), 300)
    issue_project_ref = _clean(raw.get("projectRef"), 200) or project_ref
    return {
        "issue_id": issue_id,
        "identifier": identifier,
        "title": title,
        "project_ref": issue_project_ref,
        "updated_at": updated_at,
        "column_id": column_id,
        "column_name": column_name,
        "column_state_type": column_state_type,
        "board_status": board_status,
        "board_done": bool(board_done),
        "archived": archived,
    }


def normalize_snapshot(doc: Any) -> dict[str, Any]:
    """Normalize supported read-only snapshot shapes without any network call.

    Accepted inputs: raw board issue list, object with ``issues``, single
    ``issue`` object (including ``agent-factory.xplan-snapshot/1``), or a single
    API issue detail object.
    """
    captured_at = None
    columns_raw: Any = None
    source_issues: Any
    raw_project: Any = {}
    if isinstance(doc, list):
        source_issues = doc
    elif isinstance(doc, Mapping):
        captured_at = doc.get("captured_at") or doc.get("capturedAt")
        if "issues" in doc:
            source_issues = doc.get("issues")
            raw_project = doc.get("project")
            columns_raw = doc.get("columns")
        elif isinstance(doc.get("issue"), Mapping):
            source_issues = [doc["issue"]]
            raw_project = doc.get("project")
            columns_raw = doc.get("columns")
        elif "id" in doc and any(key in doc for key in ("identifier", "columnId", "column_id")):
            source_issues = [doc]
            raw_project = doc.get("project") or {}
            columns_raw = doc.get("columns")
        else:
            raise XPlanReconcileError(
                "snapshot must be a list of issues, an object with issues/issue, or an issue object"
            )
    else:
        raise XPlanReconcileError("snapshot must be a JSON object or list")

    if not isinstance(source_issues, list):
        raise XPlanReconcileError("snapshot.issues must be a list")
    if columns_raw is None and isinstance(raw_project, Mapping):
        columns_raw = raw_project.get("columns")

    project = _project_from(raw_project, doc if isinstance(doc, Mapping) else {})
    project_ref = project["ref"] or project["key"]
    columns, columns_by_id = _parse_columns(columns_raw)
    issues = [
        _normalize_issue(item, columns=columns, columns_by_id=columns_by_id,
                         project_ref=project_ref)
        for item in source_issues
    ]
    # If a single issue carries a native column object but no column map, use it
    # only for classification; target columns remain unknown unless supplied.
    for issue in issues:
        if issue["column_id"] is not None and issue["column_id"] not in columns_by_id:
            columns_by_id[issue["column_id"]] = {
                "name": issue["column_name"],
                "state_type": issue["column_state_type"],
            }
        if issue["board_status"] not in ("UNKNOWN",) and issue["board_status"] not in columns:
            if issue["column_id"] is not None:
                columns[issue["board_status"]] = issue["column_id"]
    if not project_ref:
        for issue in issues:
            if issue["project_ref"]:
                project_ref = issue["project_ref"]
                project["ref"] = project_ref
                break
            if issue["identifier"] and "-" in issue["identifier"]:
                project["key"] = issue["identifier"].split("-", 1)[0]
                project_ref = project["key"]
                break
    if captured_at is not None and not isinstance(captured_at, str):
        captured_at = None
    approved_by = None
    if isinstance(doc, Mapping):
        approved_by = _clean(doc.get("approved_by"), 200)
        if approved_by is None and isinstance(doc.get("issue"), Mapping):
            approved_by = _clean(doc["issue"].get("approved_by"), 200)
    return {
        "project": project,
        "columns": columns,
        "columns_by_id": columns_by_id,
        "issues": issues,
        "captured_at": _clean(captured_at, 100),
        "approved_by": approved_by,
    }


def load_snapshot_file(path: str | Path) -> tuple[Any, str]:
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise XPlanReconcileError(f"cannot read snapshot {path}: {type(exc).__name__}") from exc
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise XPlanReconcileError(f"snapshot is not valid JSON: {type(exc).__name__}") from exc
    return doc, hashlib.sha256(raw).hexdigest()


def load_bindings_file(path: str | Path) -> list[Any]:
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise XPlanReconcileError(f"cannot read bindings {path}: {type(exc).__name__}") from exc
    try:
        doc = json.loads(raw)
    except ValueError as exc:
        raise XPlanReconcileError(f"bindings is not valid JSON: {type(exc).__name__}") from exc
    return _bindings_list(doc)


def _bindings_list(doc: Any) -> list[Any]:
    if isinstance(doc, list):
        return doc
    if isinstance(doc, Mapping):
        for key in ("bindings", "tasks", "deliveries"):
            if key in doc:
                value = doc[key]
                if not isinstance(value, list):
                    raise XPlanReconcileError(f"bindings.{key} must be a list")
                return value
        return [dict(doc)]
    raise XPlanReconcileError("bindings must be a list or object")


def _normalize_binding(record: Any, index: int) -> dict[str, Any]:
    if not isinstance(record, Mapping):
        return {
            "input_index": index,
            "issue_id": None,
            "identifier": None,
            "pinned_updated_at": None,
            "pinned_column_id": None,
            "task_id": None,
            "workflow_id": None,
            "run_id": None,
            "session_id": None,
            "evidence_refs": [],
            "candidate_sha": None,
            "base_sha": None,
            "required_delivery_level": None,
            "worker": None,
            "approved_by": None,
            "acceptance": None,
            "event": None,
            "errors": ["binding record must be an object"],
            "raw": None,
        }

    raw = dict(record)
    binding_block = raw.get("binding") if isinstance(raw.get("binding"), Mapping) else None
    factory_issue = (
        binding_block.get("issue")
        if isinstance(binding_block, Mapping) and isinstance(binding_block.get("issue"), Mapping)
        else None
    )
    native = raw.get("native") if isinstance(raw.get("native"), Mapping) else {}
    alphadev = raw.get("alphadev") if isinstance(raw.get("alphadev"), Mapping) else {}

    raw_issue_id = native.get("issue_id", native.get("id"))
    if raw_issue_id is None:
        top = raw.get("issue_id")
        raw_issue_id = top if _is_int(top) else None
    identifier = native.get("identifier")
    if identifier is None:
        top_identifier = raw.get("identifier")
        if isinstance(top_identifier, str):
            identifier = top_identifier
        elif isinstance(raw.get("issue_id"), str):
            identifier = raw.get("issue_id")
    if factory_issue is not None:
        if raw_issue_id is None and _is_int(factory_issue.get("id")):
            raw_issue_id = factory_issue.get("id")
        if identifier is None and isinstance(factory_issue.get("identifier"), str):
            identifier = factory_issue.get("identifier")

    issue_id = raw_issue_id if _is_int(raw_issue_id) else None
    identifier = _clean(identifier, 200) if isinstance(identifier, str) else None

    pinned_updated_at = native.get("updated_at", native.get("updatedAt"))
    if pinned_updated_at is None and factory_issue is not None:
        pinned_updated_at = factory_issue.get("updatedAt")
    if pinned_updated_at is None:
        pinned_updated_at = raw.get("pinned_updated_at")
    if pinned_updated_at is not None:
        pinned_updated_at = _clean(pinned_updated_at, 100)

    pinned_column_id = native.get("column_id", native.get("columnId"))
    if pinned_column_id is None and factory_issue is not None:
        pinned_column_id = factory_issue.get("columnId")
    if pinned_column_id is None:
        pinned_column_id = raw.get("pinned_column_id")
    if not _is_int(pinned_column_id):
        pinned_column_id = None

    task_id = alphadev.get("task_id", raw.get("task_id"))
    if task_id is None and isinstance(raw.get("alpha_task_id"), str):
        task_id = raw.get("alpha_task_id")
    if task_id is None and identifier:
        try:
            task_id = derive_task_id(identifier)
        except XPlanReconcileError:
            task_id = None
    if task_id is not None:
        task_id = _clean(task_id, 200)

    workflow_id = alphadev.get("workflow_id", raw.get("workflow_id"))
    if workflow_id is None and task_id:
        workflow_id = f"task-{task_id}"
    if workflow_id is not None:
        workflow_id = _clean(workflow_id, 240)

    run_id = alphadev.get("run_id", raw.get("run_id"))
    session_id = alphadev.get("session_id", raw.get("session_id"))
    if run_id is None and binding_block is not None:
        run_id = binding_block.get("run_id")
    if run_id is not None:
        run_id = _clean(run_id, 300)
    if session_id is not None:
        session_id = _clean(session_id, 300)

    evidence_refs = alphadev.get("evidence_refs", raw.get("evidence_refs"))
    refs: list[str] = []
    ref_error = None
    if evidence_refs is not None:
        if not isinstance(evidence_refs, list):
            ref_error = "evidence_refs must be a list of strings"
        else:
            for ref in evidence_refs:
                if not isinstance(ref, str) or not ref.strip():
                    ref_error = "evidence_refs must contain non-empty strings"
                    break
                refs.append(_clean(ref, 500) or "")

    candidate_sha = alphadev.get("candidate_sha", raw.get("candidate_sha"))
    base_sha = alphadev.get("base_sha", raw.get("base_sha"))
    if candidate_sha is not None and not (
        isinstance(candidate_sha, str) and SHA40_RE.fullmatch(candidate_sha)
    ):
        candidate_sha = None
    if base_sha is not None and not (isinstance(base_sha, str) and SHA40_RE.fullmatch(base_sha)):
        base_sha = None

    required_level = alphadev.get("required_delivery_level", raw.get("required_delivery_level"))
    if required_level is None and binding_block is not None:
        required_level = binding_block.get("required_delivery_level")
    if not _is_int(required_level):
        required_level = None

    worker = alphadev.get("worker", raw.get("worker"))
    if worker is None and binding_block is not None:
        worker = binding_block.get("worker")
    if worker is not None:
        worker = _clean(worker, 100)

    approved_by = raw.get("approved_by")
    if approved_by is None and isinstance(raw.get("approval"), Mapping):
        approved_by = raw["approval"].get("approved_by")
    if approved_by is not None:
        approved_by = _clean(approved_by, 200)

    errors: list[str] = []
    if issue_id is None and not identifier:
        errors.append("binding is missing native issue_id/identifier")
    if task_id is None:
        errors.append("binding has no safe AlphaDev task_id")
    elif not TASK_ID_RE.fullmatch(task_id) or task_id in {".", ".."}:
        errors.append(f"task_id {task_id!r} is not branch-safe")
    if ref_error:
        errors.append(ref_error)

    return {
        "input_index": index,
        "issue_id": issue_id,
        "identifier": identifier,
        "pinned_updated_at": pinned_updated_at,
        "pinned_column_id": pinned_column_id,
        "task_id": task_id,
        "workflow_id": workflow_id,
        "run_id": run_id,
        "session_id": session_id,
        "evidence_refs": refs,
        "candidate_sha": candidate_sha,
        "base_sha": base_sha,
        "required_delivery_level": required_level,
        "worker": worker,
        "approved_by": approved_by,
        "acceptance": raw.get("acceptance"),
        "event": raw.get("event"),
        "errors": errors,
        "raw": raw,
    }


def _empty_acceptance(status: str, gaps: list[str]) -> dict[str, Any]:
    return {
        "status": status,
        "verdict": None,
        "accepted_by": None,
        "accepted_at": None,
        "git_sha": None,
        "required_delivery_level": None,
        "verified_delivery_level": None,
        "review_verdict": None,
        "review_git_sha": None,
        "review_evidence_ref": None,
        "evidence_refs": [],
        "gaps": gaps,
    }


def _evaluate_acceptance(binding: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    acceptance_raw = binding.get("acceptance")
    event = binding.get("event") if isinstance(binding.get("event"), Mapping) else None
    from_event = False
    if acceptance_raw is None and event is not None and event.get("kind") == "accepted":
        acceptance_raw = {
            "git_sha": event.get("git_sha"),
            "verified_delivery_level": event.get("verified_delivery_level"),
            "review": event.get("review"),
            "evidence_refs": event.get("evidence_refs"),
        }
        from_event = True

    if acceptance_raw is None:
        gaps = ["explicit acceptance evidence fields are missing"]
        if binding.get("event") is not None:
            gaps.append("acceptance object is required; a lifecycle event alone is not acceptance")
        return _empty_acceptance("NOT_ACCEPTED", gaps), []

    if not isinstance(acceptance_raw, Mapping):
        return _empty_acceptance("NOT_ACCEPTED", ["acceptance must be an object"]), []

    acc = acceptance_raw
    gaps: list[str] = []
    stale_reasons: list[str] = []
    if from_event:
        gaps.extend([
            "acceptance.verdict is required",
            "acceptance.accepted_by is required",
            "acceptance.accepted_at is required",
        ])

    verdict = acc.get("verdict", acc.get("acceptance_verdict"))
    if not isinstance(verdict, str) or verdict.strip().upper() != "ACCEPT":
        if not from_event:
            gaps.append("acceptance.verdict must be ACCEPT")
    accepted_by = acc.get("accepted_by")
    if not isinstance(accepted_by, str) or not accepted_by.strip():
        if not from_event:
            gaps.append("acceptance.accepted_by is required")
    accepted_at = acc.get("accepted_at")
    if not isinstance(accepted_at, str) or not accepted_at.strip():
        if not from_event:
            gaps.append("acceptance.accepted_at is required")

    git_sha = acc.get("git_sha")
    git_sha_ok = isinstance(git_sha, str) and bool(SHA40_RE.fullmatch(git_sha))
    if not git_sha_ok:
        gaps.append("acceptance.git_sha must be a full 40-hex commit SHA")

    required = acc.get("required_delivery_level", binding.get("required_delivery_level"))
    required_ok = _is_int(required) and 1 <= required <= 6
    if not required_ok:
        gaps.append("acceptance.required_delivery_level must be an integer 1 through 6")
    verified = acc.get("verified_delivery_level")
    verified_ok = _is_int(verified) and 1 <= verified <= 6
    if not verified_ok:
        gaps.append("acceptance.verified_delivery_level must be an integer 1 through 6")
    elif required_ok and verified < required:
        gaps.append("acceptance.verified_delivery_level is below required_delivery_level")

    review = acc.get("review") if isinstance(acc.get("review"), Mapping) else {}
    review_verdict = review.get("verdict") if isinstance(review, Mapping) else None
    if not isinstance(review_verdict, str) or review_verdict.strip().upper() != "ACCEPT":
        gaps.append("acceptance.review.verdict must be ACCEPT")
    review_git_sha = review.get("git_sha") if isinstance(review, Mapping) else None
    if not isinstance(review_git_sha, str) or not SHA40_RE.fullmatch(review_git_sha):
        gaps.append("acceptance.review.git_sha must be a full 40-hex commit SHA")
    elif git_sha_ok and review_git_sha != git_sha:
        stale_reasons.append("review.git_sha does not cover acceptance.git_sha")
    review_evidence_ref = review.get("evidence_ref") if isinstance(review, Mapping) else None
    if not isinstance(review_evidence_ref, str) or not review_evidence_ref.strip():
        gaps.append("acceptance.review.evidence_ref is required")

    evidence_refs_raw = acc.get("evidence_refs")
    evidence_refs: list[str] = []
    if not isinstance(evidence_refs_raw, list) or not evidence_refs_raw:
        gaps.append("acceptance.evidence_refs must be a non-empty list")
    else:
        for ref in evidence_refs_raw:
            if not isinstance(ref, str) or not ref.strip():
                gaps.append("acceptance.evidence_refs must contain non-empty strings")
                break
            evidence_refs.append(_clean_text(ref, 500))

    candidate_sha = binding.get("candidate_sha")
    if git_sha_ok and isinstance(candidate_sha, str) and SHA40_RE.fullmatch(candidate_sha):
        if candidate_sha != git_sha:
            stale_reasons.append("candidate_sha does not match acceptance.git_sha")
    if git_sha_ok and event is not None and event.get("kind") == "accepted":
        event_sha = event.get("git_sha")
        if isinstance(event_sha, str) and SHA40_RE.fullmatch(event_sha) and event_sha != git_sha:
            stale_reasons.append("event.git_sha does not match acceptance.git_sha")

    if stale_reasons:
        status = "STALE"
    elif gaps:
        status = "NOT_ACCEPTED"
    else:
        status = "ACCEPTED"

    result = {
        "status": status,
        "verdict": _clean(verdict, 50) if isinstance(verdict, str) else None,
        "accepted_by": _clean(accepted_by, 200) if isinstance(accepted_by, str) else None,
        "accepted_at": _clean(accepted_at, 100) if isinstance(accepted_at, str) else None,
        "git_sha": git_sha if git_sha_ok else None,
        "required_delivery_level": required if required_ok else None,
        "verified_delivery_level": verified if _is_int(verified) else None,
        "review_verdict": _clean(review_verdict, 50) if isinstance(review_verdict, str) else None,
        "review_git_sha": (
            review_git_sha
            if isinstance(review_git_sha, str) and SHA40_RE.fullmatch(review_git_sha)
            else None
        ),
        "review_evidence_ref": (
            _clean(review_evidence_ref, 500) if isinstance(review_evidence_ref, str) else None
        ),
        "evidence_refs": evidence_refs,
        "gaps": gaps,
    }
    return result, stale_reasons


def _load_plan_transition():
    """Load the existing planner unchanged; stub click only if absent."""
    try:
        from tools.xplan_dry_run import plan_transition
        return plan_transition
    except ModuleNotFoundError as exc:
        if exc.name != "click":
            raise
    path = Path(__file__).with_name("xplan_dry_run.py")
    stub = types.ModuleType("click")

    def _decorator(*args: Any, **kwargs: Any):
        if len(args) == 1 and callable(args[0]) and not kwargs:
            return args[0]

        def decorate(func: Any) -> Any:
            return func
        return decorate

    class _ClickException(Exception):
        pass

    stub.command = _decorator  # type: ignore[attr-defined]
    stub.argument = _decorator  # type: ignore[attr-defined]
    stub.option = _decorator  # type: ignore[attr-defined]
    stub.Path = lambda *args, **kwargs: str  # type: ignore[attr-defined]
    stub.ClickException = _ClickException  # type: ignore[attr-defined]
    stub.echo = lambda *args, **kwargs: None  # type: ignore[attr-defined]
    previous = sys.modules.get("click")
    sys.modules["click"] = stub
    try:
        spec = importlib.util.spec_from_file_location("alphadev_xplan_dry_run_ref", path)
        if spec is None or spec.loader is None:
            raise XPlanReconcileError(f"cannot load existing planner {path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.plan_transition
    finally:
        if previous is None:
            sys.modules.pop("click", None)
        else:
            sys.modules["click"] = previous


def _native_item_view(binding: Mapping[str, Any], issue: Mapping[str, Any] | None,
                     project_ref: str | None) -> dict[str, Any]:
    if issue is not None:
        return {
            "issue_id": issue["issue_id"],
            "identifier": issue["identifier"],
            "title": issue["title"],
            "project_ref": issue["project_ref"] or project_ref,
            "updated_at": issue["updated_at"],
            "column_id": issue["column_id"],
            "column_name": issue["column_name"],
            "column_state_type": issue["column_state_type"],
            "board_status": issue["board_status"],
            "board_done": bool(issue["board_done"]),
            "archived": bool(issue["archived"]),
        }
    return {
        "issue_id": binding.get("issue_id"),
        "identifier": binding.get("identifier"),
        "title": None,
        "project_ref": project_ref,
        "updated_at": None,
        "column_id": None,
        "column_name": None,
        "column_state_type": None,
        "board_status": "UNKNOWN",
        "board_done": False,
        "archived": False,
    }


def _alphadev_view(binding: Mapping[str, Any]) -> dict[str, Any]:
    task_id = binding.get("task_id")
    return {
        "task_id": task_id,
        "workflow_id": binding.get("workflow_id") or (f"task-{task_id}" if task_id else None),
        "run_id": binding.get("run_id"),
        "session_id": binding.get("session_id"),
        "evidence_refs": list(binding.get("evidence_refs") or []),
        "candidate_sha": binding.get("candidate_sha"),
    }


def _find_issue(snapshot: Mapping[str, Any],
                binding: Mapping[str, Any]) -> tuple[Mapping[str, Any] | None, str | None]:
    issue_id = binding.get("issue_id")
    identifier = binding.get("identifier")
    matches = []
    for issue in snapshot["issues"]:
        id_match = issue_id is not None and issue["issue_id"] == issue_id
        ident_match = identifier is not None and issue["identifier"] == identifier
        if issue_id is not None and identifier is not None:
            if id_match or ident_match:
                matches.append(issue)
        elif id_match or ident_match:
            matches.append(issue)
    if not matches:
        return None, (
            "native issue is missing from the read-only snapshot; no task or backlog item was created"
        )
    if len(matches) > 1:
        return None, (
            "native snapshot contains multiple matching issues; mapping is ambiguous (SKIP_CONFLICT)"
        )
    match = matches[0]
    if issue_id is not None and match["issue_id"] is not None and match["issue_id"] != issue_id:
        return match, "native issue id does not match the bound identifier"
    if identifier is not None and match["identifier"] is not None and match["identifier"] != identifier:
        return match, "native issue identifier does not match the bound issue id"
    return match, None


def _planner_columns(snapshot: Mapping[str, Any],
                     observed: Mapping[str, Any]) -> tuple[dict[str, int] | None, str | None]:
    columns = {
        key: value for key, value in snapshot["columns"].items()
        if isinstance(key, str) and _is_int(value)
    }
    column_id = observed.get("column_id")
    board_status = observed.get("board_status")
    if column_id is not None and board_status not in (None, "UNKNOWN") \
            and column_id not in columns.values():
        columns[board_status] = column_id
    if not columns:
        return None, "column map is missing from the read-only snapshot"
    return columns, None


def _build_item(
    binding: Mapping[str, Any],
    snapshot: Mapping[str, Any],
    *,
    snapshot_duplicate_keys: set[str],
    conflict_reason: str | None,
    authorize_planned_writes: bool,
    authorized_by: str | None,
    planned_writes: list[dict[str, Any]],
) -> dict[str, Any]:
    project_ref = snapshot["project"]["ref"] or snapshot["project"]["key"]
    result = {
        "native": _native_item_view(binding, None, project_ref),
        "alphadev": _alphadev_view(binding),
        "acceptance": _empty_acceptance("UNKNOWN", ["reconciliation did not complete"]),
        "decision": "UNKNOWN",
        "reason": "",
        "proposed_status": None,
        "proposed_column_id": None,
        "board_done_without_acceptance": False,
        "revision_match": None,
        "write_plan_status": "NOT_PROPOSED",
        "planned_write": None,
    }

    def finish(decision: str, reason: str, *, issue: Mapping[str, Any] | None = None,
               acceptance: dict[str, Any] | None = None, proposed_status: str | None = None,
               proposed_column_id: int | None = None,
               revision_match: bool | None = None) -> dict[str, Any]:
        if issue is not None:
            result["native"] = _native_item_view(binding, issue, project_ref)
        if acceptance is not None:
            result["acceptance"] = acceptance
        board_done = bool(result["native"]["board_done"])
        acc_status = result["acceptance"]["status"]
        result["decision"] = decision
        result["reason"] = _clean_text(reason, 600)
        result["proposed_status"] = _clean(proposed_status, 100) if proposed_status else None
        result["proposed_column_id"] = proposed_column_id if _is_int(proposed_column_id) else None
        result["revision_match"] = revision_match
        result["board_done_without_acceptance"] = bool(
            board_done and acc_status != "ACCEPTED"
        )
        if decision == "PROPOSE":
            target_column = result["proposed_column_id"]
            issue_id = result["native"]["issue_id"]
            if _is_int(target_column) and _is_int(issue_id):
                if not authorize_planned_writes:
                    result["write_plan_status"] = "AUTHORIZATION_REQUIRED"
                else:
                    planned = {
                        "dry_run": True,
                        "executed": False,
                        "network": False,
                        "method": "PATCH",
                        "path": f"/issues/{issue_id}",
                        "issue_id": issue_id,
                        "identifier": result["native"]["identifier"],
                        "expected_updated_at": result["native"]["updated_at"],
                        "expected_column_id": result["native"]["column_id"],
                        "body": {"columnId": target_column},
                        "preconditions": [
                            "issue must still match expected_updated_at and expected_column_id",
                            "update the existing issue only; never create a duplicate issue",
                            "requires separate explicit owner execution approval",
                        ],
                        "authorization": {
                            "flag": AUTH_FLAG,
                            "authorized_by": authorized_by,
                            "scope": "dry_run_payload_only",
                        },
                    }
                    result["planned_write"] = planned
                    result["write_plan_status"] = "DRY_RUN_PAYLOAD"
                    planned_writes.append(planned)
            else:
                result["write_plan_status"] = "NOT_PROPOSED"
        else:
            result["write_plan_status"] = "NOT_PROPOSED"
        return result

    if binding["errors"]:
        return finish("UNKNOWN", "; ".join(binding["errors"]))
    if conflict_reason:
        return finish("SKIP_CONFLICT", conflict_reason)

    issue, lookup_error = _find_issue(snapshot, binding)
    if issue is None:
        if lookup_error and "ambiguous" in lookup_error:
            return finish("SKIP_CONFLICT", lookup_error)
        return finish("UNKNOWN", lookup_error or "native issue is missing from the snapshot")
    if lookup_error:
        return finish("SKIP_CONFLICT", lookup_error, issue=issue)

    if issue["issue_id"] is not None and f"id:{issue['issue_id']}" in snapshot_duplicate_keys:
        return finish("SKIP_CONFLICT", "snapshot contains duplicate native issue ids", issue=issue)
    if issue["identifier"] is not None \
            and f"ident:{issue['identifier']}" in snapshot_duplicate_keys:
        return finish(
            "SKIP_CONFLICT",
            "snapshot contains duplicate native issue identifiers",
            issue=issue,
        )
    if (issue["issue_id"] is None or issue["identifier"] is None
            or issue["updated_at"] is None or issue["column_id"] is None):
        return finish(
            "UNKNOWN",
            "snapshot issue is missing id/identifier/updatedAt/columnId required for reconciliation",
            issue=issue,
        )

    revision_checks = []
    if binding.get("pinned_updated_at") is not None:
        revision_checks.append(binding["pinned_updated_at"] == issue["updated_at"])
    if binding.get("pinned_column_id") is not None:
        revision_checks.append(binding["pinned_column_id"] == issue["column_id"])
    revision_match = all(revision_checks) if revision_checks else None
    if revision_match is False:
        return finish(
            "SKIP_CONFLICT",
            "issue changed after the binding was captured (pinned revision no longer matches)",
            issue=issue,
            revision_match=False,
        )

    event = binding.get("event") if isinstance(binding.get("event"), Mapping) else None
    acceptance, stale_reasons = _evaluate_acceptance(binding)
    board_done = bool(issue["board_done"])

    if event is not None and event.get("kind") != "accepted":
        planner_event = dict(event)
        planner_acceptance = acceptance
    elif event is not None or binding.get("acceptance") is not None:
        if stale_reasons:
            return finish(
                "STALE_SHA",
                "; ".join(stale_reasons),
                issue=issue,
                acceptance=acceptance,
                revision_match=revision_match,
            )
        if acceptance["status"] != "ACCEPTED":
            reason = "board column Done is not acceptance; " + "; ".join(acceptance["gaps"])
            if not board_done:
                reason = "acceptance evidence is incomplete: " + "; ".join(acceptance["gaps"])
            return finish(
                "GATE_PENDING",
                reason,
                issue=issue,
                acceptance=acceptance,
                revision_match=revision_match,
            )
        planner_event = {
            "kind": "accepted",
            "git_sha": acceptance["git_sha"],
            "verified_delivery_level": acceptance["verified_delivery_level"],
            "review": {
                "verdict": acceptance["review_verdict"],
                "git_sha": acceptance["review_git_sha"],
                "evidence_ref": acceptance["review_evidence_ref"],
            },
            "evidence_refs": list(acceptance["evidence_refs"]),
        }
        planner_acceptance = acceptance
    else:
        if stale_reasons:
            return finish("STALE_SHA", "; ".join(stale_reasons), issue=issue,
                          acceptance=acceptance, revision_match=revision_match)
        if board_done:
            return finish(
                "GATE_PENDING",
                "native board column Done is not acceptance; explicit acceptance evidence fields are missing",
                issue=issue,
                acceptance=acceptance,
                revision_match=revision_match,
            )
        return finish(
            "NO_CHANGE",
            "read-only mapping established; no transition proposed and acceptance is NOT_ACCEPTED",
            issue=issue,
            acceptance=acceptance,
            revision_match=revision_match,
        )

    if event is not None and event.get("kind") in {"rework", "accepted"}:
        review = event.get("review") if isinstance(event.get("review"), Mapping) else {}
        event_sha = event.get("git_sha")
        review_sha = review.get("git_sha")
        if (isinstance(event_sha, str) and SHA40_RE.fullmatch(event_sha)
                and isinstance(review_sha, str) and SHA40_RE.fullmatch(review_sha)
                and review_sha != event_sha):
            return finish(
                "STALE_SHA",
                "review does not cover the current Git revision",
                issue=issue,
                acceptance=planner_acceptance,
                revision_match=revision_match,
            )

    planner_columns, column_error = _planner_columns(snapshot, issue)
    if planner_columns is None:
        return finish("UNKNOWN", column_error or "column map is missing", issue=issue,
                      acceptance=planner_acceptance, revision_match=revision_match)
    if issue["board_status"] == "UNKNOWN":
        return finish("UNKNOWN", "current native column cannot be classified from the snapshot",
                      issue=issue, acceptance=planner_acceptance, revision_match=revision_match)

    planner_binding = {
        "issue": {
            "id": issue["issue_id"],
            "identifier": issue["identifier"],
            "updatedAt": binding.get("pinned_updated_at") or issue["updated_at"],
            "columnId": binding.get("pinned_column_id")
            if binding.get("pinned_column_id") is not None else issue["column_id"],
        },
        "columns": planner_columns,
        "run_id": binding.get("run_id"),
        "required_delivery_level": (
            planner_acceptance.get("required_delivery_level")
            if planner_acceptance.get("required_delivery_level") is not None
            else binding.get("required_delivery_level")
        ),
        "worker": binding.get("worker") or "opencode",
    }
    planner_observed = {
        "id": issue["issue_id"],
        "identifier": issue["identifier"],
        "updatedAt": issue["updated_at"],
        "columnId": issue["column_id"],
    }
    try:
        plan = _load_plan_transition()(planner_binding, planner_observed, dict(planner_event))
    except (KeyError, TypeError, ValueError, OSError) as exc:
        return finish(
            "UNKNOWN",
            f"planner rejected reconciliation input: {type(exc).__name__}: {exc}",
            issue=issue,
            acceptance=planner_acceptance,
            revision_match=revision_match,
        )
    if plan.get("mode") != "dry_run":
        return finish("UNKNOWN", "planner did not return a dry-run receipt", issue=issue,
                      acceptance=planner_acceptance, revision_match=revision_match)
    decision = str(plan.get("decision") or "UNKNOWN")
    if decision not in DECISIONS:
        return finish("UNKNOWN", f"unexpected planner decision {decision!r}", issue=issue,
                      acceptance=planner_acceptance, revision_match=revision_match)
    reason = plan.get("reason") or decision
    if board_done and planner_acceptance.get("status") != "ACCEPTED" and decision == "NO_CHANGE":
        decision = "GATE_PENDING"
        reason = (
            "native board column Done is not acceptance; explicit acceptance evidence fields are missing"
        )
    return finish(
        decision,
        str(reason),
        issue=issue,
        acceptance=planner_acceptance,
        proposed_status=plan.get("proposed_status"),
        proposed_column_id=plan.get("proposed_column_id"),
        revision_match=revision_match,
    )


def _detect_conflicts(bindings: list[dict[str, Any]]) -> tuple[
    list[dict[str, Any]], dict[str, str], int
]:
    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    dedupe_count = 0
    for binding in bindings:
        key = _canonical_json({
            "issue_id": binding.get("issue_id"),
            "identifier": binding.get("identifier"),
            "pinned_updated_at": binding.get("pinned_updated_at"),
            "pinned_column_id": binding.get("pinned_column_id"),
            "task_id": binding.get("task_id"),
            "run_id": binding.get("run_id"),
            "session_id": binding.get("session_id"),
            "evidence_refs": binding.get("evidence_refs"),
            "candidate_sha": binding.get("candidate_sha"),
            "base_sha": binding.get("base_sha"),
            "required_delivery_level": binding.get("required_delivery_level"),
            "worker": binding.get("worker"),
            "acceptance": binding.get("acceptance"),
            "event": binding.get("event"),
            "errors": binding.get("errors"),
        })
        if key in seen:
            dedupe_count += 1
            continue
        seen.add(key)
        deduped.append(binding)

    keys: dict[str, list[int]] = {}
    for index, binding in enumerate(deduped):
        if binding.get("issue_id") is not None:
            keys.setdefault(f"id:{binding['issue_id']}", []).append(index)
        if binding.get("identifier"):
            keys.setdefault(f"ident:{binding['identifier']}", []).append(index)
        if binding.get("task_id"):
            keys.setdefault(f"task:{binding['task_id']}", []).append(index)

    conflict_reasons: dict[int, str] = {}
    for key, indices in keys.items():
        if len(indices) <= 1:
            continue
        for index in indices:
            if key.startswith("task:"):
                reason = (
                    f"duplicate AlphaDev task binding for {key.split(':', 1)[1]!r}; "
                    "refusing duplicate mapping"
                )
            else:
                reason = (
                    "multiple/ambiguous bindings map to the same native issue; "
                    "refusing duplicate task mapping"
                )
            conflict_reasons.setdefault(index, reason)
    return deduped, conflict_reasons, dedupe_count


def reconcile(
    snapshot_doc: Any,
    bindings_doc: Any,
    *,
    authorize_planned_writes: bool = False,
    authorized_by: str | None = None,
    generated_at: str | None = None,
    snapshot_source_sha256: str | None = None,
) -> dict[str, Any]:
    """Compute a deterministic read-only reconciliation receipt.

    No network calls are made. Planned writes are dry-run payloads only and are
    emitted only when ``authorize_planned_writes`` is explicitly true.
    """
    snapshot = normalize_snapshot(snapshot_doc)
    raw_bindings = _bindings_list(bindings_doc)
    bindings = [_normalize_binding(record, index) for index, record in enumerate(raw_bindings)]
    bindings, conflict_reasons, deduped_count = _detect_conflicts(bindings)

    snapshot_key_counts: dict[str, int] = {}
    for issue in snapshot["issues"]:
        if issue["issue_id"] is not None:
            key = f"id:{issue['issue_id']}"
            snapshot_key_counts[key] = snapshot_key_counts.get(key, 0) + 1
        if issue["identifier"] is not None:
            key = f"ident:{issue['identifier']}"
            snapshot_key_counts[key] = snapshot_key_counts.get(key, 0) + 1
    duplicates = {key for key, count in snapshot_key_counts.items() if count > 1}

    if snapshot_source_sha256 is None:
        snapshot_source_sha256 = _sha256_text(_canonical_json(snapshot_doc))
    if not isinstance(snapshot_source_sha256, str) \
            or not SHA64_RE.fullmatch(snapshot_source_sha256):
        snapshot_source_sha256 = None

    planned_writes: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    for binding in bindings:
        item = _build_item(
            binding,
            snapshot,
            snapshot_duplicate_keys=duplicates,
            conflict_reason=conflict_reasons.get(binding["input_index"]),
            authorize_planned_writes=bool(authorize_planned_writes),
            authorized_by=_clean(authorized_by, 200) if authorized_by else None,
            planned_writes=planned_writes,
        )
        items.append(item)

    items.sort(key=lambda item: (
        str(item["native"]["identifier"] or ""),
        item["native"]["issue_id"] if _is_int(item["native"]["issue_id"]) else 0,
        str(item["alphadev"]["task_id"] or ""),
    ))

    decision_counts = {decision: 0 for decision in DECISIONS}
    acceptance_counts = {status: 0 for status in ACCEPTANCE_STATUSES}
    blockers: list[dict[str, Any]] = []
    mapped_native_keys: set[str] = set()
    for item in items:
        decision_counts[item["decision"]] = decision_counts.get(item["decision"], 0) + 1
        acceptance_counts[item["acceptance"]["status"]] = (
            acceptance_counts.get(item["acceptance"]["status"], 0) + 1
        )
        native = item["native"]
        if native["issue_id"] is not None and item["decision"] != "UNKNOWN":
            mapped_native_keys.add(f"id:{native['issue_id']}")
            mapped_native_keys.add(f"ident:{native['identifier']}")
        identifier = native["identifier"]
        task_id = item["alphadev"]["task_id"]
        if item["decision"] == "SKIP_CONFLICT":
            blockers.append({
                "code": "SKIP_CONFLICT",
                "severity": "BLOCK",
                "identifier": identifier,
                "task_id": task_id,
                "detail": item["reason"],
                "owner_action": (
                    "Resolve the native/manual conflict; no duplicate task, backlog item or write was planned."
                ),
            })
        elif item["decision"] == "STALE_SHA":
            blockers.append({
                "code": "STALE_SHA",
                "severity": "BLOCK",
                "identifier": identifier,
                "task_id": task_id,
                "detail": item["reason"],
                "owner_action": "Re-run review/acceptance for the exact current SHA; do not accept stale evidence.",
            })
        elif item["decision"] == "UNKNOWN":
            blockers.append({
                "code": "UNKNOWN",
                "severity": "BLOCK",
                "identifier": identifier,
                "task_id": task_id,
                "detail": item["reason"],
                "owner_action": "Provide a complete read-only snapshot/binding; do not infer or create missing issues.",
            })
        elif item["board_done_without_acceptance"]:
            blockers.append({
                "code": "BOARD_DONE_NOT_ACCEPTED",
                "severity": "BLOCK",
                "identifier": identifier,
                "task_id": task_id,
                "detail": (
                    item["reason"] + " Missing: " + ", ".join(item["acceptance"]["gaps"])
                )[:600],
                "owner_action": (
                    "Record explicit acceptance evidence (verdict, accepted_by, accepted_at, exact git_sha, "
                    "required/verified level, review evidence_ref, evidence_refs)."
                ),
            })
        elif item["decision"] == "GATE_PENDING":
            blockers.append({
                "code": "GATE_PENDING",
                "severity": "BLOCK",
                "identifier": identifier,
                "task_id": task_id,
                "detail": item["reason"],
                "owner_action": "Provide complete delivery/acceptance evidence required by the gate.",
            })
        elif item["decision"] == "PROPOSE" and not authorize_planned_writes:
            blockers.append({
                "code": "WRITE_AUTHORIZATION_REQUIRED",
                "severity": "INFO",
                "identifier": identifier,
                "task_id": task_id,
                "detail": (
                    "A transition is proposed in dry-run mode; no write payload was emitted without the explicit authorization flag."
                ),
                "owner_action": (
                    "Review the proposal; supply --authorize-planned-writes for a dry-run payload only (no live execution path exists)."
                ),
            })
    if authorize_planned_writes and planned_writes:
        blockers.append({
            "code": "PLANNED_WRITES_DRY_RUN_ONLY",
            "severity": "INFO",
            "identifier": None,
            "task_id": None,
            "detail": (
                f"{len(planned_writes)} dry-run planned write payload(s) emitted; "
                "no network call or write was executed."
            ),
            "owner_action": (
                "A separate owner-approved executor with revision checks is required; this tool never executes writes."
            ),
        })

    unmapped_count = 0
    for issue in snapshot["issues"]:
        keys = set()
        if issue["issue_id"] is not None:
            keys.add(f"id:{issue['issue_id']}")
        if issue["identifier"] is not None:
            keys.add(f"ident:{issue['identifier']}")
        if not (keys & mapped_native_keys):
            unmapped_count += 1

    diffs = [
        {
            "identifier": item["native"]["identifier"],
            "issue_id": item["native"]["issue_id"],
            "task_id": item["alphadev"]["task_id"],
            "decision": item["decision"],
            "reason": item["reason"],
            "acceptance_status": item["acceptance"]["status"],
            "board_status": item["native"]["board_status"],
            "board_done": item["native"]["board_done"],
        }
        for item in items
    ]

    if generated_at is None:
        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not isinstance(generated_at, str) or not generated_at.strip():
        raise XPlanReconcileError("generated_at must be a timestamp string")

    receipt: dict[str, Any] = {
        "schema": RECONCILIATION_SCHEMA,
        "version": 1,
        "mode": "dry_run_read_only",
        "generated_at": _clean_text(generated_at, 64),
        "network_used": False,
        "live_calls_performed": False,
        "writes_performed": False,
        "authorization": {
            "planned_writes_authorized": bool(authorize_planned_writes),
            "flag": AUTH_FLAG,
            "authorized_by": _clean(authorized_by, 200) if authorized_by else None,
            "scope": "dry_run_payload_only",
            "writes_allowed": False,
            "network_allowed": False,
        },
        "snapshot": {
            "project": snapshot["project"],
            "columns": {str(key): int(value) for key, value in sorted(snapshot["columns"].items())},
            "captured_at": snapshot["captured_at"],
            "issue_count": len(snapshot["issues"]),
            "source_sha256": snapshot_source_sha256,
        },
        "summary": {
            "bindings_input": len(raw_bindings),
            "bindings_deduplicated": deduped_count,
            "items": len(items),
            "decision_counts": decision_counts,
            "acceptance_counts": acceptance_counts,
            "board_done_not_accepted": sum(
                1 for item in items if item["board_done_without_acceptance"]
            ),
            "planned_write_count": len(planned_writes),
            "unmapped_native_count": unmapped_count,
        },
        "items": items,
        "diffs": diffs,
        "planned_writes": planned_writes,
        "blockers": blockers,
    }
    receipt["receipt_id"] = "xrec-" + _sha256_text(
        _canonical_json({key: value for key, value in receipt.items() if key != "generated_at"})
    )[:16]
    ordered = {
        "schema": receipt["schema"],
        "version": receipt["version"],
        "receipt_id": receipt["receipt_id"],
    }
    ordered.update({
        key: value for key, value in receipt.items()
        if key not in {"schema", "version", "receipt_id"}
    })
    return ordered


def make_native_binding(
    snapshot_doc: Any,
    *,
    identifier: str | None = None,
    issue_id: int | None = None,
    task_id: str | None = None,
    run_id: str | None = None,
    session_id: str | None = None,
    evidence_refs: list[str] | None = None,
    worker: str = "opencode",
    required_delivery_level: int = 3,
) -> dict[str, Any]:
    """Build a read-only native task binding consumable by Factory adapters.

    The returned ``factory_task_spec_fragment`` contains only ``task_id`` and
    ``xplan`` (binding/observed), compatible with ``agent_factory.models.TaskSpec``
    without editing Factory files.
    """
    snapshot = normalize_snapshot(snapshot_doc)
    if identifier is None and issue_id is None:
        raise XPlanReconcileError("identifier or issue_id is required")
    matches = []
    for issue in snapshot["issues"]:
        if identifier is not None and issue["identifier"] != identifier:
            continue
        if issue_id is not None and issue["issue_id"] != issue_id:
            continue
        matches.append(issue)
    if not matches:
        raise XPlanReconcileError("native issue not found in read-only snapshot")
    if len(matches) > 1:
        raise XPlanReconcileError("native issue lookup is ambiguous")
    issue = matches[0]
    if issue["issue_id"] is None or issue["identifier"] is None:
        raise XPlanReconcileError("snapshot issue is missing id or identifier")
    if issue["updated_at"] is None or issue["column_id"] is None:
        raise XPlanReconcileError("snapshot issue is missing updatedAt or columnId")
    resolved_task_id = task_id or derive_task_id(issue["identifier"])
    if not isinstance(resolved_task_id, str) or not TASK_ID_RE.fullmatch(resolved_task_id) \
            or resolved_task_id in {".", ".."}:
        raise XPlanReconcileError(f"task_id {resolved_task_id!r} is not branch-safe")
    if not _is_int(required_delivery_level) or not 1 <= required_delivery_level <= 6:
        raise XPlanReconcileError("required_delivery_level must be 1 through 6")
    refs: list[str] = []
    for ref in evidence_refs or []:
        if not isinstance(ref, str) or not ref.strip():
            raise XPlanReconcileError("evidence_refs must contain non-empty strings")
        refs.append(_clean_text(ref, 500))
    columns = {key: int(value) for key, value in snapshot["columns"].items()
               if key in {"BACKLOG", "TODO", "IN_PROGRESS", "DONE", "CANCELED", "REWORK"}}
    if "DONE" not in columns or "IN_PROGRESS" not in columns:
        raise XPlanReconcileError("snapshot columns must define IN_PROGRESS and DONE columns")
    if "REWORK" not in columns:
        columns["REWORK"] = columns.get("TODO", columns["IN_PROGRESS"])
    pinned = {
        "id": issue["issue_id"],
        "identifier": issue["identifier"],
        "updatedAt": issue["updated_at"],
        "columnId": issue["column_id"],
    }
    project = snapshot["project"]
    native = {
        "issue_id": issue["issue_id"],
        "identifier": issue["identifier"],
        "updated_at": issue["updated_at"],
        "column_id": issue["column_id"],
        "column_name": issue["column_name"],
        "board_status": issue["board_status"],
        "board_done": issue["board_done"],
    }
    alphadev = {
        "task_id": resolved_task_id,
        "workflow_id": f"task-{resolved_task_id}",
        "run_id": _clean(run_id, 300) if run_id else None,
        "session_id": _clean(session_id, 300) if session_id else None,
        "evidence_refs": refs,
    }
    factory_fragment = {
        "task_id": resolved_task_id,
        "xplan": {
            "binding": {
                "issue": pinned,
                "columns": columns,
                "run_id": alphadev["run_id"],
                "required_delivery_level": required_delivery_level,
                "worker": _clean(worker, 100) or "opencode",
            },
            "observed": dict(pinned),
        },
    }
    return {
        "schema": NATIVE_BINDING_SCHEMA,
        "version": 1,
        "project": project,
        "native": native,
        "alphadev": alphadev,
        "approved_by": snapshot.get("approved_by"),
        "factory_task_spec_fragment": factory_fragment,
        "read_only": True,
        "writes_performed": False,
        "network_used": False,
    }


def _write_json(result: Mapping[str, Any], out_path: str | None) -> None:
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if out_path:
        Path(out_path).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)


def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="xplan-reconcile",
        description="Read-only X-Plan reconciliation and authorization-safe dry-run sync",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    recon = sub.add_parser("reconcile", help="reconcile snapshot with AlphaDev bindings")
    recon.add_argument("snapshot", help="read-only X-Plan snapshot/JSON file")
    recon.add_argument("--bindings", default=None, help="AlphaDev bindings/evidence JSON file")
    recon.add_argument("--out", default=None, help="optional output file (stdout by default)")
    recon.add_argument(
        "--authorize-planned-writes",
        action="store_true",
        help="emit dry-run planned write payloads only; never performs live calls/writes",
    )
    recon.add_argument("--authorized-by", default=None, help="audit label for the authorization")
    recon.add_argument("--generated-at", default=None, help="deterministic timestamp override")

    bind = sub.add_parser("bind", help="build a Factory-compatible native task binding")
    bind.add_argument("snapshot", help="read-only X-Plan snapshot/JSON file")
    bind.add_argument("--identifier", default=None, help="native issue identifier, e.g. X2B-69")
    bind.add_argument("--issue-id", type=int, default=None, help="native numeric issue id")
    bind.add_argument("--task-id", default=None, help="override deterministic AlphaDev task id")
    bind.add_argument("--run-id", default=None)
    bind.add_argument("--session-id", default=None)
    bind.add_argument("--evidence-ref", action="append", default=[])
    bind.add_argument("--worker", default="opencode")
    bind.add_argument("--required-delivery-level", type=int, default=3)
    bind.add_argument("--out", default=None, help="optional output file (stdout by default)")

    args = parser.parse_args(argv)
    try:
        if args.command == "reconcile":
            snapshot_doc, source_sha = load_snapshot_file(args.snapshot)
            bindings_doc = load_bindings_file(args.bindings) if args.bindings else []
            result = reconcile(
                snapshot_doc,
                bindings_doc,
                authorize_planned_writes=bool(args.authorize_planned_writes),
                authorized_by=args.authorized_by,
                generated_at=args.generated_at,
                snapshot_source_sha256=source_sha,
            )
        else:
            snapshot_doc, _ = load_snapshot_file(args.snapshot)
            result = make_native_binding(
                snapshot_doc,
                identifier=args.identifier,
                issue_id=args.issue_id,
                task_id=args.task_id,
                run_id=args.run_id,
                session_id=args.session_id,
                evidence_refs=args.evidence_ref,
                worker=args.worker,
                required_delivery_level=args.required_delivery_level,
            )
    except (XPlanReconcileError, OSError, TypeError, ValueError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    _write_json(result, args.out)
    return 0


def main(argv: list[str] | None = None) -> int:
    return _cli(argv)


if __name__ == "__main__":
    sys.exit(main())
