#!/usr/bin/env python3
"""Read-only local operator dashboard (Engineering Control Center MVP).

The dashboard aggregates existing local sources only:

- ``docs/operations/*`` canonical operational docs (backlog, gates, evidence index)
- a verified X-Plan board snapshot when present
- local Git repositories/worktrees via read-only Git commands
- the local OpenCode SQLite database via a read-only connection
- local evidence receipts and exception receipts with bounded scanning
- local CI/deployment snapshot files when present
- local Engineering Quality receipts (``alpha-wiki.engineering-quality.v1``)

It never calls remote APIs, never writes to any source, never prints secrets,
and represents unavailable values as ``UNKNOWN``/``NOT_RUN``. Standard library only.
The primary human view is the Engineering Quality Overview; activity/resource
metrics are secondary and never drive quality verdicts.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "alpha-wiki.operator-dashboard/1"
PROJECTS = ("Alpha-Wiki", "X2B", "4Prime", "AI-Infra")
PROJECT_ORDER = {name: idx for idx, name in enumerate(PROJECTS)}
PROJECT_CHOICES = ("all", "X2B", "4Prime", "Alpha-Wiki", "AI-Infra")
UNKNOWN = "UNKNOWN"
DEFAULT_WORKSPACE_NAME = "post-v46-acceptance-20261223"
DEFAULT_X2B_CHECKOUT = Path("/Users/yuragus/Documents/GitLab/4prime")
DEFAULT_AI_INFRA_REPO = Path("/Users/yuragus/Documents/GitLab/ai-infra-market")
DEFAULT_XPLAN_RELPATH = Path("xplan") / "board-after-engineering-context-sync.json"

THEME_PROJECTS = {
    "4prime-itsplan-project": "4Prime",
    "x2b-69-mr449": "X2B",
    "omni-recovery": "X2B",
    "itsplan-auth": "ALL",
    "railway-trial": "ALL",
    "agent-factory-execution": "ALL",
    "scip-import-role": "Alpha-Wiki",
}

SOURCE_RANK = {
    "readiness_gates": 0,
    "exception_receipt": 1,
    "evidence_index": 2,
    "receipt": 3,
}


# ---------------------------------------------------------------------------
# small text/time helpers
# ---------------------------------------------------------------------------


def _read_text(path: Path) -> str:
    return Path(path).read_text(encoding="utf-8", errors="replace")


def _load_json(path: Path) -> Any:
    return json.loads(_read_text(path))


def _strip_md(value: Any) -> str:
    if value is None:
        return ""
    return str(value).replace("**", "").replace("`", "").strip()


def _norm_ws(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def _sha1(value: str) -> str:
    return hashlib.sha1(value.encode("utf-8")).hexdigest()


def _truncate(value: Any, limit: int = 80) -> str:
    text = _norm_ws(str(value if value is not None else ""))
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


_CREDENTIAL_PATTERNS = (
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 [REDACTED]"),
    (re.compile(r"(?i)\b(api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret|password)\b\s*([=:])\s*(\"[^\"]*\"|'[^']*'|[^\s,;]+)"), r"\1\2[REDACTED]"),
    (re.compile(r"\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{8,}\b"), "[REDACTED_KEY]"),
)


def _sanitize(value: Any, limit: int = 400) -> str:
    text = _norm_ws(str(value if value is not None else ""))
    for pattern, replacement in _CREDENTIAL_PATTERNS:
        text = pattern.sub(replacement, text)
    if limit and len(text) > limit:
        text = text[: max(0, limit - 1)] + "…"
    return text


def _iso_from_ms(value: Any) -> str:
    try:
        ms = int(value)
    except (TypeError, ValueError):
        return UNKNOWN
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize_timestamp(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    text = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.fromisoformat(text + "T00:00:00+00:00")
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _first_text(*values: Any) -> str:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
        if value is not None and not isinstance(value, (dict, list)) and str(value).strip():
            return str(value).strip()
    return ""


def _project_token(value: str) -> list[str]:
    found: list[str] = []
    low = (value or "").lower()
    if "alpha-wiki" in low or "alpha wiki" in low or "alphawiki" in low:
        found.append("Alpha-Wiki")
    if "x2b" in low:
        found.append("X2B")
    if "4prime" in low or "4 prime" in low:
        found.append("4Prime")
    if "ai-infra" in low or "ai infra" in low:
        found.append("AI-Infra")
    if "ratexai" in low and not found:
        found.append("ALL")
    if not found:
        found.append("ALL")
    return sorted(set(found), key=lambda p: PROJECT_ORDER.get(p, 99))


def _project_name(value: str) -> str:
    low = (value or "").strip().lower()
    if low in ("all", "*"):
        return "ALL"
    if low in ("x2b", "x2b-project"):
        return "X2B"
    if low in ("4prime", "4prime-app", "4prime-design-system", "4prime-site"):
        return "4Prime"
    if low in ("alpha-wiki", "alpha-wiki-creator"):
        return "Alpha-Wiki"
    if low in ("ai-infra", "ai-infra-market", "ai-infrastructure"):
        return "AI-Infra"
    return UNKNOWN


def _normalize_gate_state(raw: str) -> str:
    text = _strip_md(raw).upper()
    if "BLOCKED" in text:
        return "BLOCKED"
    if "FAIL" in text:
        return "FAIL"
    if "NOT_RUN" in text or "NOT RUN" in text:
        return "NOT_RUN"
    if "NOT_DECIDED" in text or "NOT DECIDED" in text:
        return "NOT_DECIDED"
    if "INSUFFICIENT" in text:
        return "INSUFFICIENT_EVIDENCE"
    if "RUNNING" in text:
        return "RUNNING"
    if "PARTIAL" in text:
        return "PARTIAL"
    if "READY_FOR_REVIEW" in text:
        return "READY_FOR_REVIEW"
    if "OPEN" in text:
        return "OPEN"
    if "PASS" in text or "DONE" in text:
        return "PASS"
    return "UNKNOWN"


def _backlog_state(raw: str) -> str:
    text = _strip_md(raw).upper()
    if "BLOCKED" in text:
        return "BLOCKED"
    if "NOT_RUN" in text or "NOT RUN" in text or "NOT_DECIDED" in text:
        return "NOT_RUN"
    if ("IN_PROGRESS" in text or "IN PROGRESS" in text
            or "PARTIAL" in text or "RUNNING" in text):
        return "IN_PROGRESS"
    if "DONE" in text:
        return "DONE"
    if "READY_FOR_REVIEW" in text:
        return "READY_FOR_REVIEW"
    if "OPEN" in text:
        return "OPEN"
    return "OTHER"


# ---------------------------------------------------------------------------
# Markdown table parsing
# ---------------------------------------------------------------------------


def _split_table_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _is_separator_row(line: str) -> bool:
    stripped = line.strip()
    if "|" not in stripped:
        return False
    cells = _split_table_row(stripped)
    return bool(cells) and all(re.fullmatch(r":?-{2,}:?", cell.strip()) for cell in cells)


def parse_markdown_tables(text: str) -> list[dict[str, Any]]:
    lines = text.splitlines()
    tables: list[dict[str, Any]] = []
    heading = ""
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        if line.startswith("#"):
            heading = line.lstrip("#").strip()
            index += 1
            continue
        if line.startswith("|") and index + 1 < len(lines) and _is_separator_row(lines[index + 1]):
            headers = _split_table_row(lines[index])
            rows: list[dict[str, str]] = []
            next_index = index + 2
            while next_index < len(lines) and lines[next_index].strip().startswith("|"):
                cells = _split_table_row(lines[next_index])
                if cells and not _is_separator_row(lines[next_index]):
                    row = {}
                    for pos, header in enumerate(headers):
                        row[header] = cells[pos] if pos < len(cells) else ""
                    rows.append(row)
                next_index += 1
            tables.append({"heading": heading, "headers": headers, "rows": rows})
            index = next_index
            continue
        index += 1
    return tables


def _pick(row: dict[str, str], *predicates) -> str:
    for key, value in row.items():
        low = key.lower()
        if any(predicate(low) for predicate in predicates):
            return value
    return ""


def parse_readiness_gates(text: str) -> dict[str, Any]:
    gates: list[dict[str, Any]] = []
    criteria: list[dict[str, Any]] = []
    exceptions: list[dict[str, str]] = []
    for table in parse_markdown_tables(text):
        headers = [h.lower() for h in table["headers"]]
        heading = (table["heading"] or "").lower()
        if "gate" in headers and any(h.startswith("status") for h in headers):
            for row in table["rows"]:
                gate_cell = _pick(row, lambda h: h == "gate")
                status_raw = _pick(row, lambda h: "status" in h)
                evidence = _pick(row, lambda h: "evidence" in h)
                match = re.match(r"\s*(G\d+)\s*(.*)", _strip_md(gate_cell))
                if not match:
                    continue
                gate_id = match.group(1)
                rest = match.group(2).strip()
                name_match = re.search(r"`([^`]+)`", gate_cell)
                name = name_match.group(1) if name_match else rest.strip(" -")
                gates.append({
                    "gate_id": gate_id,
                    "name": name or UNKNOWN,
                    "status": _strip_md(status_raw),
                    "state": _normalize_gate_state(status_raw),
                    "evidence": _strip_md(evidence),
                })
        elif "criterion" in headers or "criteria" in heading or "controlled operational ready" in heading:
            if any("criterion" in h for h in headers):
                for row in table["rows"]:
                    criterion = _pick(row, lambda h: "criterion" in h)
                    status_raw = _pick(row, lambda h: "status" in h)
                    evidence = _pick(row, lambda h: "evidence" in h or "blocker" in h)
                    if criterion:
                        criteria.append({
                            "criterion": _strip_md(criterion),
                            "status": _strip_md(status_raw),
                            "state": _normalize_gate_state(status_raw),
                            "evidence": _strip_md(evidence),
                        })
        elif "exception" in headers:
            for row in table["rows"]:
                title = _pick(row, lambda h: h == "exception")
                class_disp = _pick(row, lambda h: "class" in h or "disposition" in h)
                component = _pick(row, lambda h: "component" in h or "failed gate" in h)
                evidence = _pick(row, lambda h: "evidence" in h)
                owner_action = _pick(row, lambda h: "owner" in h)
                exceptions.append({
                    "title": _strip_md(title),
                    "class_disposition": _strip_md(class_disp),
                    "component": _strip_md(component),
                    "evidence": _strip_md(evidence),
                    "owner_action": _strip_md(owner_action),
                })
    gates.sort(key=lambda g: g["gate_id"])
    return {"gates": gates, "criteria": criteria, "exceptions": exceptions}


def parse_backlog(text: str) -> dict[str, Any]:
    tasks: list[dict[str, Any]] = []
    programs: list[dict[str, Any]] = []
    for table in parse_markdown_tables(text):
        headers = table["headers"]
        if not headers:
            continue
        lower = [h.lower() for h in headers]
        if lower[0].strip() == "program":
            for row in table["rows"]:
                name = _pick(row, lambda h: h == "program")
                if not name:
                    continue
                source = _pick(row, lambda h: "source" in h)
                objective = _pick(row, lambda h: "objective" in h)
                next_action = _pick(row, lambda h: "next action" in h)
                project = "X2B" if "x2b" in name.lower() else (
                    "4Prime" if "4prime" in name.lower() else (
                        "AI-Infra" if "ai infrastructure" in name.lower() or "ai-infra" in name.lower() else "ALL"))
                programs.append({
                    "name": _strip_md(name),
                    "project": project,
                    "task_source": _strip_md(source),
                    "objective": _strip_md(objective),
                    "next_action": _strip_md(next_action),
                })
            continue
        if "id" not in lower[0] or not any(("task" in h or h == "action" or h == "module") for h in lower):
            continue
        for row in table["rows"]:
            identifier = _strip_md(_pick(row, lambda h: h == "id"))
            if not re.fullmatch(r"[A-Z][A-Z0-9]*-\d+", identifier):
                continue
            title = _strip_md(_pick(row, lambda h: "task" in h or h == "action" or h == "module"))
            status_raw = _strip_md(_pick(row, lambda h: "status" in h))
            evidence = _strip_md(_pick(row, lambda h: "evidence" in h or "source" in h))
            next_action = _strip_md(_pick(
                row, lambda h: "definition of done" in h or "next action" in h))
            mvp = _strip_md(_pick(row, lambda h: h == "mvp"))
            tasks.append({
                "id": identifier,
                "project": "Alpha-Wiki",
                "title": title,
                "status": status_raw,
                "state": _backlog_state(status_raw),
                "evidence": evidence,
                "next_action": next_action,
                "mvp": mvp or None,
                "track": _strip_md(table["heading"]),
            })
    tasks.sort(key=lambda t: (PROJECT_ORDER.get(t["project"], 99), t["id"]))
    return {"tasks": tasks, "programs": programs}


def parse_xplan_board(data: Any) -> dict[str, Any]:
    if not isinstance(data, list):
        raise ValueError("X-Plan board snapshot must be a JSON list")
    tasks: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    latest = ""
    for item in data:
        if not isinstance(item, dict):
            continue
        identifier = str(item.get("identifier") or "").strip()
        if not identifier:
            continue
        column = item.get("column") if isinstance(item.get("column"), dict) else {}
        state = str(column.get("name") or item.get("columnName") or UNKNOWN).strip()
        state_type = str(column.get("stateType") or UNKNOWN).strip()
        assignee_raw = item.get("assignee")
        if isinstance(assignee_raw, dict):
            assignee = _first_text(assignee_raw.get("name"), assignee_raw.get("id")) or "UNASSIGNED"
        elif isinstance(assignee_raw, str) and assignee_raw.strip():
            assignee = assignee_raw.strip()
        else:
            assignee = "UNASSIGNED"
        updated_at = _first_text(item.get("updatedAt")) or UNKNOWN
        if isinstance(item.get("updatedAt"), str) and item["updatedAt"] > latest:
            latest = item["updatedAt"]
        counts[state] = counts.get(state, 0) + 1
        tasks.append({
            "identifier": identifier,
            "project": "X2B",
            "title": _first_text(item.get("title")) or UNKNOWN,
            "state": state,
            "state_type": state_type,
            "archived": bool(item.get("archived")),
            "assignee": assignee,
            "updated_at": updated_at,
        })

    def sort_key(task: dict[str, Any]):
        match = re.search(r"(\d+)$", task["identifier"])
        return (
            PROJECT_ORDER.get(task["project"], 99),
            int(match.group(1)) if match else 10**9,
            task["identifier"],
        )

    tasks.sort(key=sort_key)
    return {"tasks": tasks, "state_counts": counts, "latest_updated_at": latest or UNKNOWN}


# ---------------------------------------------------------------------------
# Tasks / roadmap / gates collector
# ---------------------------------------------------------------------------


def collect_tasks(repo_root: Path, workspace: Path) -> dict[str, Any]:
    root = Path(repo_root)
    workspace = Path(workspace)
    sources: list[dict[str, Any]] = []

    backlog_path = root / "docs" / "operations" / "ENGINEERING_BACKLOG.md"
    gates_path = root / "docs" / "operations" / "READINESS_GATES.md"
    roadmap_path = root / "docs" / "roadmap-execution.md"
    xplan_path = workspace / DEFAULT_XPLAN_RELPATH

    backlog_tasks: list[dict[str, Any]] = []
    programs: list[dict[str, Any]] = []
    if backlog_path.is_file():
        try:
            parsed = parse_backlog(_read_text(backlog_path))
            backlog_tasks = parsed["tasks"]
            programs = parsed["programs"]
            sources.append({
                "id": "engineering_backlog", "kind": "docs",
                "path": str(backlog_path), "status": "OK",
                "detail": f"{len(backlog_tasks)} tasks, {len(programs)} programs",
            })
        except Exception as exc:  # pragma: no cover - defensive
            sources.append({
                "id": "engineering_backlog", "kind": "docs",
                "path": str(backlog_path), "status": "ERROR",
                "detail": f"{type(exc).__name__}: {exc}",
            })
    else:
        sources.append({
            "id": "engineering_backlog", "kind": "docs",
            "path": str(backlog_path), "status": "MISSING",
            "detail": "backlog source not found",
        })

    gates: list[dict[str, Any]] = []
    criteria: list[dict[str, Any]] = []
    gate_exceptions: list[dict[str, str]] = []
    if gates_path.is_file():
        try:
            parsed = parse_readiness_gates(_read_text(gates_path))
            gates = parsed["gates"]
            criteria = parsed["criteria"]
            gate_exceptions = parsed["exceptions"]
            sources.append({
                "id": "readiness_gates", "kind": "docs",
                "path": str(gates_path), "status": "OK",
                "detail": f"{len(gates)} gates, {len(criteria)} criteria, {len(gate_exceptions)} exceptions",
            })
        except Exception as exc:  # pragma: no cover - defensive
            sources.append({
                "id": "readiness_gates", "kind": "docs",
                "path": str(gates_path), "status": "ERROR",
                "detail": f"{type(exc).__name__}: {exc}",
            })
    else:
        sources.append({
            "id": "readiness_gates", "kind": "docs",
            "path": str(gates_path), "status": "MISSING",
            "detail": "gates source not found",
        })

    if roadmap_path.is_file():
        sources.append({
            "id": "roadmap_execution", "kind": "docs",
            "path": str(roadmap_path), "status": "OK",
            "detail": "roadmap authority (sections 33-34)",
        })
        roadmap_status = "OK"
    else:
        sources.append({
            "id": "roadmap_execution", "kind": "docs",
            "path": str(roadmap_path), "status": "MISSING",
            "detail": "roadmap source not found",
        })
        roadmap_status = UNKNOWN

    xplan_tasks: list[dict[str, Any]] = []
    xplan_counts: dict[str, int] = {}
    xplan_latest = UNKNOWN
    if xplan_path.is_file():
        try:
            parsed = parse_xplan_board(_load_json(xplan_path))
            xplan_tasks = parsed["tasks"]
            xplan_counts = parsed["state_counts"]
            xplan_latest = parsed["latest_updated_at"]
            sources.append({
                "id": "xplan_board", "kind": "snapshot",
                "path": str(xplan_path), "status": "OK",
                "detail": f"{len(xplan_tasks)} tasks; latest updated {xplan_latest}",
            })
            xplan_status = "OK"
        except Exception as exc:
            sources.append({
                "id": "xplan_board", "kind": "snapshot",
                "path": str(xplan_path), "status": "ERROR",
                "detail": f"{type(exc).__name__}: {exc}",
            })
            xplan_status = UNKNOWN
    else:
        sources.append({
            "id": "xplan_board", "kind": "snapshot",
            "path": str(xplan_path), "status": "MISSING",
            "detail": "verified X-Plan snapshot not found",
        })
        xplan_status = UNKNOWN

    # milestones derived from real parsed sources only
    milestones: list[dict[str, Any]] = []
    if gates or criteria:
        pass_counts = {
            "pass": sum(1 for c in criteria if c["state"] == "PASS"),
            "partial": sum(1 for c in criteria if c["state"] in ("PARTIAL", "RUNNING")),
            "blocked": sum(1 for c in criteria if c["state"] == "BLOCKED"),
            "not_run": sum(1 for c in criteria if c["state"] == "NOT_RUN"),
            "other": sum(1 for c in criteria if c["state"] not in (
                "PASS", "PARTIAL", "RUNNING", "BLOCKED", "NOT_RUN")),
        }
        total = len(criteria)
        if not total:
            ops_status = UNKNOWN
        elif pass_counts["blocked"]:
            ops_status = "BLOCKED"
        elif pass_counts["pass"] == total:
            ops_status = "PASS"
        elif pass_counts["not_run"] == total:
            ops_status = "NOT_RUN"
        else:
            ops_status = "PARTIAL"
        milestones.append({
            "id": "MILESTONE-OPS-READY",
            "project": "ALL",
            "name": "Controlled Operational Ready",
            "status": ops_status,
            "total": total,
            "counts": pass_counts,
            "source": "docs/operations/READINESS_GATES.md",
        })
        gate_states = [g["state"] for g in gates]
        gate_counts = {
            "pass": sum(1 for s in gate_states if s == "PASS"),
            "blocked": sum(1 for s in gate_states if s == "BLOCKED"),
            "not_run": sum(1 for s in gate_states if s == "NOT_RUN"),
            "other": sum(1 for s in gate_states if s not in ("PASS", "BLOCKED", "NOT_RUN")),
        }
        gate_total = len(gates)
        if not gate_total:
            gate_milestone_status = UNKNOWN
        elif gate_counts["blocked"]:
            gate_milestone_status = "BLOCKED"
        elif gate_counts["pass"] == gate_total:
            gate_milestone_status = "PASS"
        elif gate_counts["not_run"] == gate_total:
            gate_milestone_status = "NOT_RUN"
        else:
            gate_milestone_status = "PARTIAL"
        milestones.append({
            "id": "MILESTONE-SPRINT-GATES",
            "project": "ALL",
            "name": "Sprint qualification gates G01-G15",
            "status": gate_milestone_status,
            "total": gate_total,
            "counts": gate_counts,
            "source": "docs/operations/READINESS_GATES.md",
        })

    tracks: dict[str, list[dict[str, Any]]] = {}
    for task in backlog_tasks:
        tracks.setdefault(task["track"] or "Backlog", []).append(task)
    for track in sorted(tracks):
        items = tracks[track]
        counts = {
            "total": len(items),
            "done": sum(1 for t in items if t["state"] == "DONE"),
            "blocked": sum(1 for t in items if t["state"] == "BLOCKED"),
            "in_progress": sum(1 for t in items if t["state"] == "IN_PROGRESS"),
            "not_run": sum(1 for t in items if t["state"] == "NOT_RUN"),
            "other": sum(1 for t in items if t["state"] not in (
                "DONE", "BLOCKED", "IN_PROGRESS", "NOT_RUN")),
        }
        if counts["blocked"]:
            state = "BLOCKED"
        elif counts["done"] == counts["total"]:
            state = "DONE"
        elif counts["not_run"] == counts["total"]:
            state = "NOT_RUN"
        else:
            state = "IN_PROGRESS"
        slug = re.sub(r"[^a-z0-9]+", "-", track.lower()).strip("-")[:40]
        milestones.append({
            "id": f"MILESTONE-TRACK-{slug}",
            "project": "Alpha-Wiki",
            "name": track,
            "status": state,
            "total": counts["total"],
            "counts": counts,
            "source": "docs/operations/ENGINEERING_BACKLOG.md",
        })
    for program in programs:
        slug = re.sub(r"[^a-z0-9]+", "-", program["name"].lower()).strip("-")[:40]
        milestones.append({
            "id": f"MILESTONE-PROGRAM-{slug}",
            "project": program["project"],
            "name": program["name"],
            "status": UNKNOWN,
            "objective": program["objective"],
            "next_action": program["next_action"],
            "source": "docs/operations/ENGINEERING_BACKLOG.md",
        })
    milestones.sort(key=lambda m: (PROJECT_ORDER.get(m["project"], 99), m["id"]))

    roadmap_summary = {
        "source": "docs/roadmap-execution.md",
        "status": roadmap_status,
        "sections": "33-34",
        "gates_total": len(gates),
        "gates_passed": sum(1 for g in gates if g["state"] == "PASS"),
        "gates_blocked": sum(1 for g in gates if g["state"] == "BLOCKED"),
        "gates_not_run": sum(1 for g in gates if g["state"] == "NOT_RUN"),
        "xplan_tasks": len(xplan_tasks),
        "xplan_state_counts": dict(sorted(xplan_counts.items())),
        "backlog_tasks": len(backlog_tasks),
    }

    return {
        "xplan": {
            "status": xplan_status,
            "path": str(xplan_path),
            "tasks": xplan_tasks,
            "state_counts": dict(sorted(xplan_counts.items())),
            "latest_updated_at": xplan_latest,
        },
        "backlog": {
            "status": "OK" if backlog_path.is_file() else UNKNOWN,
            "path": str(backlog_path),
            "tasks": backlog_tasks,
            "programs": programs,
        },
        "gates": gates,
        "criteria": criteria,
        "milestones": milestones,
        "roadmap": roadmap_summary,
        "gate_exceptions": gate_exceptions,
        "sources": sources,
    }


# ---------------------------------------------------------------------------
# Git activity collector (read-only)
# ---------------------------------------------------------------------------


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["LC_ALL"] = "C"
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        env.pop(key, None)
    return env


def _run_git(repo: Path, args: list[str], *, timeout: float = 8.0,
             text: bool = True) -> tuple[str | bytes | None, str]:
    command = ["git", "-C", str(repo), "--no-optional-locks", *args]
    try:
        result = subprocess.run(
            command, capture_output=True, timeout=timeout, env=_git_env())
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"{type(exc).__name__}: {exc}"
    if result.returncode != 0:
        error = result.stderr.decode("utf-8", "replace").strip() or f"git exit {result.returncode}"
        return None, error
    if text:
        return result.stdout.decode("utf-8", "replace"), ""
    return result.stdout, ""


def _parse_porcelain_z(raw: bytes) -> dict[str, int]:
    tokens = raw.split(b"\0")
    counts = {
        "entries": 0, "staged": 0, "modified": 0, "untracked": 0,
        "conflicted": 0, "deleted": 0,
    }
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if not token:
            continue
        if len(token) < 3:
            continue
        status = token[:2].decode("utf-8", "replace")
        x, y = status[0], status[1]
        counts["entries"] += 1
        if status == "??":
            counts["untracked"] += 1
        else:
            if x not in (" ", "?"):
                counts["staged"] += 1
            if y not in (" ", "?"):
                counts["modified"] += 1
            if "U" in status or status in ("AA", "DD"):
                counts["conflicted"] += 1
            if "D" in status:
                counts["deleted"] += 1
        # rename/copy entries carry a second path token
        if x in ("R", "C") or y in ("R", "C"):
            if index < len(tokens):
                index += 1
    return counts


def _empty_repo_record(spec: dict[str, Any], status: str, detail: str) -> dict[str, Any]:
    return {
        "project": spec["project"],
        "name": spec["name"],
        "path": str(spec["path"]),
        "kind": "unknown",
        "status": status,
        "detail": detail,
        "branch": UNKNOWN,
        "head_sha": UNKNOWN,
        "head_short": UNKNOWN,
        "dirty": UNKNOWN,
        "staged": UNKNOWN,
        "modified": UNKNOWN,
        "untracked": UNKNOWN,
        "conflicted": UNKNOWN,
        "deleted": UNKNOWN,
        "diff_files": UNKNOWN,
        "loc_added": UNKNOWN,
        "loc_deleted": UNKNOWN,
        "branch_count": UNKNOWN,
        "branches": [],
        "branches_truncated": False,
        "recent_commits": [],
    }


def inspect_git_repo(spec: dict[str, Any]) -> dict[str, Any]:
    path = Path(spec["path"])
    if not path.exists():
        return _empty_repo_record(spec, "MISSING", "repository path not found")
    if not path.is_dir():
        return _empty_repo_record(spec, "NOT_GIT", "path is not a directory")
    git_marker = path / ".git"
    if not git_marker.exists():
        return _empty_repo_record(spec, "NOT_GIT", ".git marker not found")
    kind = "worktree" if git_marker.is_file() else "repo"

    head_out, head_err = _run_git(path, ["rev-parse", "HEAD"])
    if head_out is None:
        return _empty_repo_record(spec, "ERROR", f"git rev-parse HEAD failed: {_truncate(head_err, 120)}")
    head_sha = str(head_out).strip()
    branch_out, _ = _run_git(path, ["rev-parse", "--abbrev-ref", "HEAD"])
    branch = str(branch_out).strip() if branch_out else UNKNOWN

    status_out, status_err = _run_git(
        path, ["status", "--porcelain=v1", "-z", "--untracked-files=normal"], text=False)
    if isinstance(status_out, (bytes, bytearray)):
        status_counts = _parse_porcelain_z(bytes(status_out))
    else:
        status_counts = {key: UNKNOWN for key in (
            "entries", "staged", "modified", "untracked", "conflicted", "deleted")}
        _ = status_err

    diff_out, _ = _run_git(path, ["diff", "HEAD", "--numstat"])
    loc_added = 0
    loc_deleted = 0
    diff_files = 0
    if diff_out is not None:
        for line in str(diff_out).splitlines():
            parts = line.split("\t")
            if len(parts) < 3:
                continue
            added, deleted = parts[0], parts[1]
            diff_files += 1
            if added.isdigit():
                loc_added += int(added)
            if deleted.isdigit():
                loc_deleted += int(deleted)
    else:
        loc_added = UNKNOWN
        loc_deleted = UNKNOWN
        diff_files = UNKNOWN

    branches_out, _ = _run_git(
        path, ["for-each-ref", "--format=%(refname:short)", "refs/heads"])
    all_branches = sorted(
        line.strip() for line in str(branches_out or "").splitlines() if line.strip())

    commits: list[dict[str, Any]] = []
    log_out, _ = _run_git(
        path, ["log", "-5", "--format=%H%x1f%h%x1f%cI%x1f%s"])
    if log_out:
        for line in str(log_out).splitlines():
            parts = line.split("\x1f")
            if len(parts) < 4:
                continue
            commits.append({
                "sha": parts[0].strip(),
                "short_sha": parts[1].strip(),
                "committed_at": _normalize_timestamp(parts[2]) or parts[2].strip(),
                "subject": _norm_ws(parts[3]),
            })

    return {
        "project": spec["project"],
        "name": spec["name"],
        "path": str(path),
        "kind": kind,
        "status": "OK",
        "detail": "",
        "branch": branch,
        "head_sha": head_sha,
        "head_short": head_sha[:7] if re.fullmatch(r"[0-9a-f]{40}", head_sha) else head_sha,
        "dirty": bool(status_counts["entries"]),
        "staged": status_counts["staged"],
        "modified": status_counts["modified"],
        "untracked": status_counts["untracked"],
        "conflicted": status_counts["conflicted"],
        "deleted": status_counts["deleted"],
        "diff_files": diff_files,
        "loc_added": loc_added,
        "loc_deleted": loc_deleted,
        "branch_count": len(all_branches),
        "branches": all_branches[:15],
        "branches_truncated": len(all_branches) > 15,
        "recent_commits": commits,
    }


def discover_repo_specs(repo_root: Path, workspace: Path) -> list[dict[str, Any]]:
    root = Path(repo_root)
    workspace = Path(workspace)
    specs: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(project: str, name: str, path: Path) -> None:
        key = os.path.abspath(str(path))
        if key in seen:
            return
        seen.add(key)
        specs.append({"project": project, "name": name, "path": Path(path)})

    add("Alpha-Wiki", root.name or "alpha-wiki-creator", root)
    worktrees_out, _ = _run_git(root, ["worktree", "list", "--porcelain"])
    if worktrees_out:
        current_path = ""
        current_branch = ""
        prunable = False
        blocks: list[tuple[str, str, bool]] = []
        for line in str(worktrees_out).splitlines() + [""]:
            if line.startswith("worktree "):
                if current_path:
                    blocks.append((current_path, current_branch, prunable))
                current_path = line[len("worktree "):].strip()
                current_branch = ""
                prunable = False
            elif line.startswith("branch "):
                current_branch = line[len("branch "):].strip()
            elif line.strip() == "prunable":
                prunable = True
        for wt_path, _branch, is_prunable in sorted(blocks):
            if is_prunable:
                continue
            candidate = Path(wt_path)
            if candidate.is_dir() and os.path.abspath(str(candidate)) != os.path.abspath(str(root)):
                if candidate.name == "worktree":
                    label = f"{candidate.parent.name}/worktree"
                elif candidate.name == "alpha-wiki-creator":
                    label = "alpha-wiki-creator"
                else:
                    label = f"{candidate.parent.name}/{candidate.name}"
                add("Alpha-Wiki", label, candidate)

    if DEFAULT_X2B_CHECKOUT.is_dir():
        add("X2B", "x2b-shared-checkout", DEFAULT_X2B_CHECKOUT)

    work_dir = workspace / "work"
    if work_dir.is_dir():
        try:
            children = sorted(work_dir.iterdir(), key=lambda p: p.name)
        except OSError:
            children = []
        added = 0
        for child in children:
            if added >= 12:
                break
            if not child.is_dir():
                continue
            candidates: list[tuple[str, Path]] = []
            wt = child / "wt"
            if wt.is_dir() and (wt / ".git").exists():
                candidates.append((f"work/{child.name}/wt", wt))
            elif child.name.startswith("main-") and (child / ".git").exists():
                candidates.append((f"work/{child.name}", child))
            for label, path in candidates:
                add("X2B", label, path)
                added += 1

    a4_base = workspace / "a4-4prime-real-task-20261223"
    if not a4_base.is_dir():
        a4_base = workspace.parent / "a4-4prime-real-task-20261223"
    for name, folder in (
        ("4prime-app", "app"),
        ("4prime-design-system", "design-system"),
        ("4prime-site", "site"),
    ):
        candidate = a4_base / folder
        if candidate.is_dir():
            add("4Prime", name, candidate)

    if DEFAULT_AI_INFRA_REPO.is_dir():
        add("AI-Infra", "ai-infra-market", DEFAULT_AI_INFRA_REPO)

    specs.sort(key=lambda s: (PROJECT_ORDER.get(s["project"], 99), s["name"], str(s["path"])))
    return specs


def collect_git_activity(specs: list[dict[str, Any]], project_filter: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    from concurrent.futures import ThreadPoolExecutor

    selected = [
        spec for spec in specs
        if project_filter == "all" or spec.get("project") == project_filter
    ]
    selected.sort(key=lambda s: (PROJECT_ORDER.get(s.get("project"), 99), s.get("name", ""), str(s.get("path"))))
    if len(selected) > 1:
        with ThreadPoolExecutor(max_workers=min(4, len(selected))) as pool:
            repos = list(pool.map(inspect_git_repo, selected))
    else:
        repos = [inspect_git_repo(spec) for spec in selected]
    ok_repos = sum(1 for repo in repos if repo["status"] == "OK")
    if not repos:
        status = "MISSING"
        detail = "no repository paths configured for this project"
    elif ok_repos == len(repos):
        status = "OK"
        detail = f"{ok_repos} repositories readable"
    elif ok_repos:
        status = "PARTIAL"
        detail = f"{ok_repos}/{len(repos)} repositories readable"
    else:
        status = "UNAVAILABLE"
        detail = "no repository readable"
    source = {
        "id": "git_local",
        "kind": "git",
        "path": ", ".join(str(s.get("path")) for s in selected[:2]) if selected else "",
        "status": status,
        "detail": detail,
    }
    return {"repositories": repos, "status": status, "source": source}, []


# ---------------------------------------------------------------------------
# OpenCode local read-only collector
# ---------------------------------------------------------------------------


def _project_from_directory(directory: Any) -> str | None:
    text = str(directory or "").replace("\\", "/")
    low = text.lower().rstrip("/")
    if low == "/users/yuragus/documents/gitlab/4prime" or low.startswith("/users/yuragus/documents/gitlab/4prime/"):
        return "X2B"
    if ("a4-4prime" in low or "/4prime-app" in low or "4prime-app" in low
            or "4prime-design-system" in low or "4prime-site" in low):
        return "4Prime"
    if "alpha-wiki" in low:
        return "Alpha-Wiki"
    if "ai-infra" in low:
        return "AI-Infra"
    if "x2b" in low or "post-v46-acceptance" in low or "spannercg" in low or "p0-v46" in low:
        return "X2B"
    return None


def _model_label(raw: Any) -> str:
    if not raw:
        return UNKNOWN
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return raw
    else:
        parsed = raw
    if isinstance(parsed, dict):
        provider = _first_text(parsed.get("providerID"), parsed.get("provider"))
        model = _first_text(parsed.get("id"), parsed.get("modelID"), parsed.get("model"))
        if provider and model:
            return f"{provider}/{model}"
        return model or provider or UNKNOWN
    return str(parsed)


def _to_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _to_cost(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return round(float(value), 6)
    return None


def collect_agents(opencode_db: Path, project_filter: str) -> dict[str, Any]:
    path = Path(opencode_db).expanduser()
    source = {
        "id": "opencode_local_db",
        "kind": "opencode_local",
        "path": str(path),
        "status": UNKNOWN,
        "detail": "local read-only SQLite snapshot; live API not queried",
    }
    result: dict[str, Any] = {
        "status": UNKNOWN,
        "source": source,
        "live_api": UNKNOWN,
        "note": "Live OpenCode API is not queried. RUNNING is derived from local job.status='running'; IDLE from last recorded session update.",
        "sessions": [],
        "active_jobs": [],
        "totals": {},
    }
    if not path.is_file():
        source["status"] = "MISSING"
        source["detail"] = "local OpenCode database not found"
        return result

    uri = "file:" + urllib.parse.quote(str(path), safe="/") + "?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=2.0)
        connection.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
        source["status"] = "ERROR"
        source["detail"] = f"{type(exc).__name__}: {exc}"
        return result
    try:
        connection.execute("PRAGMA query_only=ON")
        tables = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")
        }
        wanted = (
            "id", "parent_id", "title", "directory", "agent", "model",
            "cost", "tokens_input", "tokens_output", "tokens_reasoning",
            "tokens_cache_read", "tokens_cache_write", "time_created",
            "time_updated", "time_archived",
        )
        table = None
        for candidate in ("session_v2", "session"):
            if candidate in tables:
                columns = {
                    row[1] for row in connection.execute(f"PRAGMA table_info({candidate})")
                }
                if "id" in columns:
                    table = candidate
                    break
        rows: list[dict[str, Any]] = []
        if table:
            columns = {
                row[1] for row in connection.execute(f"PRAGMA table_info({table})")
            }
            select_cols = [col for col in wanted if col in columns]
            query = f"SELECT {', '.join(select_cols)} FROM {table} ORDER BY time_updated DESC"
            for row in connection.execute(query):
                rows.append({key: row[key] for key in row.keys()})

        running_jobs: list[dict[str, Any]] = []
        if "job" in tables:
            job_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(job)")
            }
            job_wanted = (
                "id", "session_id", "child_session_id", "kind", "title",
                "status", "time_created", "time_updated",
            )
            job_select = [col for col in job_wanted if col in job_columns]
            if "status" in job_columns and job_select:
                query = (
                    "SELECT " + ", ".join(job_select) + " FROM job "
                    "WHERE status = 'running' ORDER BY time_updated DESC, id"
                )
                for row in connection.execute(query):
                    running_jobs.append({key: row[key] for key in row.keys()})
    except sqlite3.Error as exc:
        source["status"] = "ERROR"
        source["detail"] = f"{type(exc).__name__}: {exc}"
        return result
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            pass

    direct_projects: dict[str, str | None] = {}
    directories: dict[str, str] = {}
    by_id: dict[str, dict[str, Any]] = {}
    for row in rows:
        session_id = str(row.get("id") or "")
        if not session_id:
            continue
        by_id[session_id] = row
        directory = str(row.get("directory") or "")
        directories[session_id] = directory
        direct_projects[session_id] = _project_from_directory(directory)

    resolved_cache: dict[str, str | None] = {}

    def resolve_project(session_id: str, depth: int = 0) -> str | None:
        if session_id in resolved_cache:
            return resolved_cache[session_id]
        if depth > 8 or session_id not in by_id:
            return None
        direct = direct_projects.get(session_id)
        if direct:
            resolved_cache[session_id] = direct
            return direct
        parent = by_id[session_id].get("parent_id")
        project = resolve_project(str(parent), depth + 1) if parent else None
        resolved_cache[session_id] = project
        return project

    for session_id in list(by_id):
        resolve_project(session_id)

    job_records: list[dict[str, Any]] = []
    running_session_ids: dict[str, list[str]] = {}
    for job in running_jobs:
        job_id = str(job.get("id") or "")
        session_id = str(job.get("session_id") or "")
        child_id = str(job.get("child_session_id") or "") or None
        project = (
            resolved_cache.get(child_id) if child_id else None
        ) or resolved_cache.get(session_id) or UNKNOWN
        active_session = child_id or session_id
        if active_session:
            running_session_ids.setdefault(active_session, []).append(job_id)
        kind = str(job.get("kind") or UNKNOWN)
        title = str(job.get("title") or "") if kind == "subagent" else "shell job (command omitted)"
        job_records.append({
            "id": job_id,
            "kind": kind,
            "status": str(job.get("status") or UNKNOWN),
            "session_id": session_id or None,
            "child_session_id": child_id,
            "project": project,
            "title": _norm_ws(title) or UNKNOWN,
            "started_at": _iso_from_ms(job.get("time_created")),
            "updated_at": _iso_from_ms(job.get("time_updated")),
        })
    job_records.sort(key=lambda j: (
        PROJECT_ORDER.get(j["project"], 99), j["kind"], j["updated_at"], j["id"]), reverse=False)
    job_records.sort(key=lambda j: (j["updated_at"], j["id"]), reverse=True)

    totals: dict[str, dict[str, Any]] = {}
    for session_id, row in by_id.items():
        project = resolved_cache.get(session_id) or UNKNOWN
        bucket = totals.setdefault(project, {
            "sessions": 0, "running_sessions": 0,
            "tokens_input": 0, "tokens_output": 0,
            "tokens_reasoning": 0, "cost": 0.0,
            "cost_recorded": True,
        })
        bucket["sessions"] += 1
        if session_id in running_session_ids:
            bucket["running_sessions"] += 1
        bucket["tokens_input"] += _to_int(row.get("tokens_input"))
        bucket["tokens_output"] += _to_int(row.get("tokens_output"))
        bucket["tokens_reasoning"] += _to_int(row.get("tokens_reasoning"))
        cost = _to_cost(row.get("cost"))
        if cost is None:
            bucket["cost_recorded"] = False
        else:
            bucket["cost"] += cost
    for project, bucket in totals.items():
        bucket["cost"] = round(bucket["cost"], 6) if bucket["cost_recorded"] else UNKNOWN
        bucket.pop("cost_recorded", None)
    totals["ALL"] = {
        "sessions": sum(
            b["sessions"] for key, b in totals.items() if key != "ALL"),
        "running_sessions": sum(
            b["running_sessions"] for key, b in totals.items() if key != "ALL"),
        "tokens_input": sum(
            b["tokens_input"] for key, b in totals.items() if key != "ALL"),
        "tokens_output": sum(
            b["tokens_output"] for key, b in totals.items() if key != "ALL"),
        "tokens_reasoning": sum(
            b["tokens_reasoning"] for key, b in totals.items() if key != "ALL"),
        "cost": round(sum(
            b["cost"] for key, b in totals.items()
            if key != "ALL" and isinstance(b["cost"], (int, float))), 6),
    }

    session_records: list[dict[str, Any]] = []
    for session_id, row in by_id.items():
        project = resolved_cache.get(session_id) or UNKNOWN
        if project_filter != "all" and project != project_filter:
            continue
        status = "RUNNING" if session_id in running_session_ids else (
            "ARCHIVED" if row.get("time_archived") else "IDLE")
        session_records.append({
            "id": session_id,
            "parent_id": row.get("parent_id") or None,
            "title": _sanitize(_first_text(row.get("title")) or UNKNOWN, 400),
            "project": project,
            "directory": directories.get(session_id, UNKNOWN),
            "agent": _first_text(row.get("agent")) or UNKNOWN,
            "model": _model_label(row.get("model")),
            "status": status,
            "cost": _to_cost(row.get("cost")),
            "tokens": {
                "input": _to_int(row.get("tokens_input")),
                "output": _to_int(row.get("tokens_output")),
                "reasoning": _to_int(row.get("tokens_reasoning")),
                "cache_read": _to_int(row.get("tokens_cache_read")),
                "cache_write": _to_int(row.get("tokens_cache_write")),
            },
            "created_at": _iso_from_ms(row.get("time_created")),
            "updated_at": _iso_from_ms(row.get("time_updated")),
            "active_job_ids": sorted(running_session_ids.get(session_id, [])),
            "_updated_ms": _to_int(row.get("time_updated")),
        })
    session_records.sort(
        key=lambda s: (0 if s["status"] == "RUNNING" else 1, -s["_updated_ms"], s["id"]))
    for record in session_records:
        record.pop("_updated_ms", None)
    shown_sessions = session_records[:25]

    shown_jobs = [
        job for job in job_records
        if project_filter == "all" or job["project"] in (project_filter, "ALL")
    ]
    # Keep totals deterministic and sorted
    total_keys = sorted(totals, key=lambda key: (100 if key == "ALL" else PROJECT_ORDER.get(key, 99), key))
    result.update({
        "status": "OK",
        "sessions": shown_sessions,
        "active_jobs": shown_jobs,
        "totals": {key: totals[key] for key in total_keys},
        "session_rows_available": len(by_id),
        "session_rows_shown": len(shown_sessions),
        "cost_note": "sum of session.cost stored in local OpenCode DB; 0.0 is the stored value and may mean provider cost was not recorded",
    })
    source["status"] = "OK"
    source["detail"] = f"{len(by_id)} sessions, {len(running_jobs)} running jobs (read-only)"
    return result


# ---------------------------------------------------------------------------
# Evidence / blocker aggregation
# ---------------------------------------------------------------------------


def _iter_json_files(directory: Path, *, recursive: bool = True,
                     max_depth: int = 4, max_files: int = 300,
                     name_filter=None) -> Iterable[Path]:
    directory = Path(directory)
    if not directory.is_dir():
        return
    base_depth = len(directory.resolve().parts)
    yielded = 0
    if not recursive:
        try:
            names = sorted(p.name for p in directory.iterdir() if p.is_file())
        except OSError:
            return
        for name in names:
            if not name.endswith(".json"):
                continue
            if name_filter and not name_filter(name):
                continue
            yield directory / name
            yielded += 1
            if yielded >= max_files:
                return
        return
    for dirpath, dirnames, filenames in os.walk(directory, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in (
            "node_modules", ".git", "__pycache__"))
        current = Path(dirpath)
        try:
            depth = len(current.resolve().parts) - base_depth
        except OSError:
            depth = 0
        if depth >= max_depth:
            dirnames[:] = []
        for name in sorted(filenames):
            if not name.endswith(".json"):
                continue
            if name_filter and not name_filter(name):
                continue
            yield current / name
            yielded += 1
            if yielded >= max_files:
                return


def _basenames(text: str) -> set[str]:
    names = set()
    for match in re.findall(r"[\w./-]+\.json", text or ""):
        base = os.path.basename(match).lower()
        if base:
            names.add(base)
    return names


def _extract_mr_keys(text: str) -> set[str]:
    found = set()
    for match in re.findall(r"!\d+", text or ""):
        found.add(match)
    for match in re.findall(r"\bmr[-_ ]?(\d+)\b", (text or "").lower()):
        found.add(f"!{match}")
    return found


def _extract_issue_keys(text: str) -> set[str]:
    found = set()
    for match in re.findall(r"\b([A-Z][A-Z0-9]*-\d+)\b", text or ""):
        prefix = match.split("-", 1)[0]
        if prefix in ("X2B", "4PRIME", "AW", "CG", "BENCH", "CC"):
            found.add(match)
    return found


def _blocker_themes(text: str) -> set[str]:
    low = (text or "").lower()
    themes: set[str] = set()
    if "4prime" in low and "itsplan" in low:
        themes.add("4prime-itsplan-project")
    if "x2b-69" in low or "!449" in low or "mr449" in low or "mr-449" in low:
        themes.add("x2b-69-mr449")
    if "omni" in low and ("recovery" in low or "integrity" in low or "real-omni" in low):
        themes.add("omni-recovery")
    if "itsplan" in low and ("auth" in low or "401" in low):
        themes.add("itsplan-auth")
    if "railway" in low and ("trial" in low or "expired" in low):
        themes.add("railway-trial")
    if (("agent factory" in low or "factory" in low)
            and ("poll" in low or "execution" in low or "runtime" in low
                 or "crash" in low or "api/agents" in low) and len(themes) == 0):
        themes.add("agent-factory-execution")
    if "scip" in low and "import" in low and ("role" in low or "artifact" in low):
        themes.add("scip-import-role")
    return themes


def _theme_keys(themes: set[str]) -> set[str]:
    if len(themes) == 1:
        return {"theme:" + next(iter(themes))}
    return set()


def _gate_exception_blocker(row: dict[str, str]) -> dict[str, Any] | None:
    title = row.get("title") or ""
    if not title:
        return None
    class_disp = row.get("class_disposition") or ""
    match = re.search(r"(EX-\d+)\s*/\s*([A-Z_]+)", class_disp)
    exception_class = match.group(1) if match else ""
    disposition = match.group(2) if match else class_disp
    exceptions_text = _strip_md(class_disp)
    if not exception_class:
        ex_match = re.search(r"EX-\d+", exceptions_text)
        exception_class = ex_match.group(0) if ex_match else ""
    component = row.get("component") or ""
    evidence = row.get("evidence") or ""
    owner_action = row.get("owner_action") or ""
    text_for_theme = " ".join([title, component, evidence, exceptions_text])
    themes = _blocker_themes(text_for_theme)
    keys = set()
    keys |= _theme_keys(themes)
    keys |= {"mr:" + mr for mr in _extract_mr_keys(text_for_theme)}
    keys |= {"issue:" + issue for issue in _extract_issue_keys(text_for_theme)}
    evidence_refs = [part.strip() for part in re.split(r"[;,]", evidence) if part.strip()]
    project = THEME_PROJECTS.get(next(iter(themes))) if len(themes) == 1 else None
    projects = [project] if project else ["ALL"]
    return {
        "title": title,
        "project": project or "ALL",
        "projects": projects,
        "owner": UNKNOWN,
        "exception_class": exception_class or UNKNOWN,
        "exception_name": UNKNOWN,
        "disposition": disposition or UNKNOWN,
        "component": component or UNKNOWN,
        "failed_gate": component or UNKNOWN,
        "dependency": UNKNOWN,
        "evidence_refs": evidence_refs,
        "next_action": owner_action or UNKNOWN,
        "recorded_at": None,
        "sources": ["readiness_gates"],
        "source_path": "docs/operations/READINESS_GATES.md",
        "duty": "gate",
        "explicit_id": "",
        "dedupe_keys": keys | {"title:" + _sha1(_norm_ws(title).lower())},
    }


def _exception_receipt_blocker(data: dict[str, Any], display_path: str) -> dict[str, Any]:
    exception_class = _first_text(data.get("exception_class"), data.get("class_id"), data.get("class"))
    exception_name = _first_text(data.get("exception_name"), data.get("class_name"))
    exception_id = _first_text(data.get("exception_id"))
    disposition = _first_text(data.get("disposition"), data.get("final_disposition"))
    component = _first_text(data.get("component"))
    failed_gate = _first_text(data.get("failed_gate"))
    task_id = _first_text(data.get("task_id"), data.get("task_run_id"), data.get("run_id"))
    owner_action = _first_text(data.get("owner_action"), data.get("next_action"))
    owner = _first_text(data.get("owner")) or UNKNOWN
    title = component or exception_name or exception_id or os.path.basename(display_path)
    evidence_values = data.get("evidence_reference") or data.get("observed_evidence") or []
    if isinstance(evidence_values, str):
        evidence_values = [evidence_values]
    evidence_refs = [display_path]
    if isinstance(evidence_values, list):
        for value in evidence_values:
            if isinstance(value, str) and value.strip() and value.strip() not in evidence_refs:
                evidence_refs.append(value.strip())
    text_for_theme = " ".join([
        exception_id, exception_class, exception_name, component, failed_gate,
        task_id, os.path.basename(display_path),
    ])
    themes = _blocker_themes(text_for_theme)
    keys = set()
    if exception_id:
        keys.add("xid:" + exception_id.lower())
    keys |= _theme_keys(themes)
    keys |= {"mr:" + mr for mr in _extract_mr_keys(text_for_theme)}
    keys |= {"issue:" + issue for issue in _extract_issue_keys(text_for_theme)}
    project = THEME_PROJECTS.get(next(iter(themes))) if len(themes) == 1 else None
    if not project:
        inferred = _project_token(" ".join([component, failed_gate, task_id]))
        project = inferred[0] if len(inferred) == 1 else "ALL"
    next_action = owner_action or UNKNOWN
    return {
        "title": title,
        "project": project,
        "projects": [project],
        "owner": owner,
        "exception_class": exception_class or UNKNOWN,
        "exception_name": exception_name or UNKNOWN,
        "disposition": disposition or UNKNOWN,
        "component": component or UNKNOWN,
        "failed_gate": failed_gate or UNKNOWN,
        "dependency": _first_text(data.get("dependency")) or UNKNOWN,
        "evidence_refs": evidence_refs,
        "next_action": next_action,
        "recorded_at": _normalize_timestamp(_first_text(
            data.get("recorded_at_utc"), data.get("generated_at_utc"), data.get("created_at"))),
        "sources": ["exception_receipt"],
        "source_path": display_path,
        "duty": "exception",
        "explicit_id": exception_id or "",
        "dedupe_keys": keys | {"title:" + _sha1(_norm_ws(title).lower())},
    }


def _evidence_index_blockers(index_data: dict[str, Any]) -> list[dict[str, Any]]:
    blockers: list[dict[str, Any]] = []
    entries = index_data.get("entries") if isinstance(index_data, dict) else None
    if not isinstance(entries, list):
        return blockers
    token_re = re.compile(r"BLOCKED|FAIL|INSUFFICIENT_EVIDENCE|NOT_RUN|OPEN|TODO|DRAFT")
    for entry in sorted(
        (item for item in entries if isinstance(item, dict)),
        key=lambda item: str(item.get("id") or ""),
    ):
        entry_id = str(entry.get("id") or "").strip()
        if not entry_id:
            continue
        status = str(entry.get("status") or "").strip()
        if status.upper() == "HISTORICAL":
            continue
        if not token_re.search(status.upper()):
            continue
        entry_text_parts = [
            entry_id, status, str(entry.get("project") or ""),
            str(entry.get("notes") or ""), str(entry.get("decision") or ""),
            str(entry.get("task_id") or ""),
            str(entry.get("mr") or ""), str(entry.get("issue") or ""),
        ]
        combined = " ".join(entry_text_parts)
        themes = _blocker_themes(combined)
        if len(themes) > 1:
            # Umbrella preflight entries reference several distinct blockers; do
            # not merge them into one synthetic group.
            continue
        project_tokens = _project_token(str(entry.get("project") or ""))
        project = THEME_PROJECTS.get(next(iter(themes))) if len(themes) == 1 else None
        if project:
            projects = [project]
        else:
            projects = project_tokens
            project = projects[0] if len(projects) == 1 else "ALL"
        keys = set()
        keys |= _theme_keys(themes)
        if entry.get("mr"):
            for mr in _extract_mr_keys(str(entry.get("mr"))):
                keys.add("mr:" + mr)
        if entry.get("issue"):
            for issue in _extract_issue_keys(str(entry.get("issue"))):
                keys.add("issue:" + issue)
        title = f"{entry_id}: {status}"
        note = _first_text(entry.get("decision"), entry.get("notes"))
        if note:
            title = f"{entry_id}: {_truncate(note, 180)}"
        class_match = re.search(r"(EX-\d+)", status + " " + note)
        exception_class = class_match.group(1) if class_match else UNKNOWN
        blockers.append({
            "title": title,
            "project": project,
            "projects": projects,
            "owner": UNKNOWN,
            "exception_class": exception_class,
            "exception_name": UNKNOWN,
            "disposition": UNKNOWN,
            "component": _first_text(entry.get("task_id"), entry.get("mr"), entry.get("issue")) or entry_id,
            "failed_gate": _first_text(entry.get("decision")) or status,
            "dependency": UNKNOWN,
            "evidence_refs": [f"docs/operations/EVIDENCE_INDEX.json#{entry_id}"],
            "next_action": UNKNOWN,
            "recorded_at": None,
            "sources": ["evidence_index"],
            "source_path": "docs/operations/EVIDENCE_INDEX.json",
            "duty": "index",
            "explicit_id": "",
            "dedupe_keys": keys | {"title:" + _sha1(_norm_ws(title).lower())},
        })
    return blockers


def _receipt_blocker_items(data: dict[str, Any]) -> list[Any]:
    items: list[Any] = []
    for field in ("blockers", "remaining_blockers", "first_blockers", "blockers_summary"):
        value = data.get(field)
        if not value:
            continue
        if isinstance(value, list):
            items.extend(value)
        elif isinstance(value, dict):
            for key in sorted(value):
                entry = value[key]
                if isinstance(entry, list):
                    items.extend(entry)
                elif entry not in (None, ""):
                    items.append({"code": key, "detail": entry} if isinstance(entry, (str, int, float)) else entry)
        elif isinstance(value, str):
            items.append(value)
    return items


def _receipt_item_blockers(data: dict[str, Any], display_path: str,
                           default_project: str | None) -> list[dict[str, Any]]:
    items = _receipt_blocker_items(data)
    blockers: list[dict[str, Any]] = []
    if not items:
        return blockers
    schema = str(data.get("schema") or "")
    source_project = _project_name(str(data.get("project") or ""))
    if source_project == UNKNOWN:
        source_project = None
    recorded = _normalize_timestamp(_first_text(
        data.get("generated_at_utc"), data.get("recorded_at_utc"),
        data.get("generated_at"), data.get("recorded_at"),
        data.get("completed_at_utc"),
    ))
    base_project = source_project or default_project or "ALL"
    for index, item in enumerate(items):
        if isinstance(item, str):
            title = _norm_ws(item)
            item_id = ""
            owner = UNKNOWN
            dependency = UNKNOWN
            next_action = UNKNOWN
            item_project = None
            item_evidence: list[str] = []
            keys_extra: set[str] = set()
        elif isinstance(item, dict):
            item_id = _first_text(item.get("id"), item.get("code"))
            detail = _first_text(
                item.get("detail"), item.get("title"), item.get("description"),
                item.get("reason"), item.get("text"), item.get("blocker"),
                item.get("summary"))
            if not detail:
                detail = json.dumps(item, sort_keys=True, ensure_ascii=False)
            title = _norm_ws(detail)
            if item_id and not title.lower().startswith(item_id.lower()):
                title = f"{item_id}: {title}"
            owner = _first_text(item.get("owner"), item.get("owner_role")) or UNKNOWN
            dependency = _first_text(item.get("dependency"), item.get("depends_on")) or UNKNOWN
            if isinstance(dependency, list):
                dependency = ", ".join(str(v) for v in dependency) or UNKNOWN
            next_action = _first_text(
                item.get("next_action"), item.get("action"), item.get("owner_action")) or UNKNOWN
            item_project = _project_name(str(item.get("project") or ""))
            if item_project == UNKNOWN:
                inferred = _project_token(title)
                item_project = inferred[0] if len(inferred) == 1 and inferred[0] != "ALL" else None
            raw_evidence = item.get("evidence") or item.get("evidence_refs") or []
            if isinstance(raw_evidence, str):
                raw_evidence = [raw_evidence]
            item_evidence = [str(e) for e in raw_evidence if isinstance(e, str) and e.strip()]
            keys_extra = {"rid:" + _sha1((base_project + ":" + item_id).lower())} if item_id else set()
        elif item is None:
            continue
        else:
            title = _norm_ws(str(item))
            item_id = ""
            owner = UNKNOWN
            dependency = UNKNOWN
            next_action = UNKNOWN
            item_project = None
            item_evidence = []
            keys_extra = set()
        if not title:
            continue
        title = _sanitize(title, 600)
        project = item_project or source_project or base_project
        if project not in PROJECTS and project != "ALL":
            inferred = _project_token(title)
            project = inferred[0] if len(inferred) == 1 else base_project
        keys = {"title:" + _sha1(title.lower())} | keys_extra
        blockers.append({
            "title": title,
            "project": project,
            "projects": [project],
            "owner": owner,
            "exception_class": UNKNOWN,
            "exception_name": UNKNOWN,
            "disposition": UNKNOWN,
            "component": _first_text(schema, data.get("track"), data.get("title")) or UNKNOWN,
            "failed_gate": UNKNOWN,
            "dependency": dependency,
            "evidence_refs": [display_path] + item_evidence,
            "next_action": next_action,
            "recorded_at": recorded,
            "sources": ["receipt"],
            "source_path": display_path,
            "duty": "receipt",
            "explicit_id": item_id or "",
            "dedupe_keys": keys,
            "receipt_blocker_index": index,
        })
    return blockers


def collect_blockers(repo_root: Path, workspace: Path,
                     explicit_evidence_root: Path | None,
                     gate_exceptions: list[dict[str, str]],
                     index_data: dict[str, Any] | None) -> dict[str, Any]:
    sources: list[dict[str, Any]] = []
    scanned_files: list[str] = []
    scanned_paths: list[Path] = []
    receipt_paths: list[tuple[Path, str, str | None]] = []
    receipt_events: list[dict[str, Any]] = []
    scan_errors = 0
    seen_scan: set[str] = set()
    workspace = Path(workspace)

    def display_path(path: Path, root: Path | None) -> str:
        try:
            if root is not None and path.is_relative_to(root):
                return str(path.relative_to(root))
            if path.is_relative_to(workspace):
                return str(path.relative_to(workspace))
        except (ValueError, OSError):
            pass
        return str(path)

    def add_path(path: Path, root: Path | None, default_project: str | None,
                 *, filter_name=None) -> None:
        nonlocal scan_errors
        try:
            size = path.stat().st_size
        except OSError:
            scan_errors += 1
            return
        if size > 1_500_000:
            return
        key = str(path.resolve()) if path.exists() else str(path)
        if key in seen_scan:
            return
        seen_scan.add(key)
        if len(seen_scan) > 350:
            return
        try:
            data = json.loads(_read_text(path))
        except (OSError, ValueError):
            scan_errors += 1
            return
        disp = display_path(path, root)
        scanned_files.append(disp)
        scanned_paths.append(path)
        is_exception = (
            isinstance(data, dict)
            and ("exception_class" in data or "class_id" in data)
            and ("failed_gate" in data or "exception_id" in data or "class_id" in data)
        )
        if is_exception:
            receipt_paths.append((path, disp, "exception"))
            return
        if isinstance(data, dict):
            items = _receipt_blocker_items(data)
            if items:
                receipt_paths.append((path, disp, default_project))
            timestamp = _normalize_timestamp(_first_text(
                data.get("recorded_at_utc"), data.get("generated_at_utc"),
                data.get("generated_at"), data.get("recorded_at"),
                data.get("completed_at_utc"),
            ))
            if timestamp:
                title = _first_text(data.get("title"), data.get("scope"), data.get("track")) or os.path.basename(disp)
                project = _project_name(str(data.get("project") or ""))
                if project == UNKNOWN:
                    inferred = _project_token(title)
                    project = inferred[0] if len(inferred) == 1 and inferred[0] != "ALL" else (
                        default_project or "ALL")
                receipt_events.append({
                    "timestamp": timestamp,
                    "kind": "evidence",
                    "project": project,
                    "title": _truncate(data.get("status") or title, 100),
                    "evidence": disp,
                })

    scan_root_info: list[dict[str, Any]] = []
    if explicit_evidence_root is not None:
        explicit = Path(explicit_evidence_root)
        if not explicit.exists():
            sources.append({
                "id": "evidence_receipts", "kind": "evidence",
                "path": str(explicit), "status": "MISSING",
                "detail": "explicit evidence root not found",
            })
        else:
            root_label = str(explicit)
            candidates: list[tuple[Path, Path | None, bool, Any]] = []
            receipts_dir = explicit / "receipts"
            if receipts_dir.is_dir():
                candidates.append((receipts_dir, explicit, True, None))
            elif explicit.name == "receipts" and explicit.is_dir():
                candidates.append((explicit, explicit, True, None))
            if explicit.is_dir():
                # direct receipt/exception JSON files in the root (not work/)
                direct_names = sorted(
                    p.name for p in explicit.iterdir()
                    if p.is_file() and p.name.endswith(".json")
                    and ("receipt" in p.name.lower() or "exception" in p.name.lower())
                )
                for name in direct_names[:80]:
                    add_path(explicit / name, explicit, None)
                if not receipts_dir.is_dir() and explicit.name != "receipts":
                    for path in _iter_json_files(
                            explicit, recursive=True, max_depth=3, max_files=250):
                        if "work" in path.parts or "node_modules" in path.parts or ".git" in path.parts:
                            continue
                        if "proposals" in path.parts:
                            continue
                        candidates.append((path.parent, explicit, False, path.name))
            seen_dirs: set[str] = set()
            for directory, root, recursive, only_name in candidates:
                key = str(directory) + "|" + str(only_name)
                if key in seen_dirs:
                    continue
                seen_dirs.add(key)
                if only_name:
                    add_path(directory / only_name, root, None)
                else:
                    name_filter = None
                    for path in _iter_json_files(
                            directory, recursive=recursive, max_depth=4, max_files=350,
                            name_filter=name_filter):
                        add_path(path, root, None)
            scan_root_info.append({"path": root_label, "type": "explicit"})
    else:
        receipts_dir = workspace / "receipts"
        if receipts_dir.is_dir():
            scan_root_info.append({"path": str(receipts_dir), "type": "workspace_receipts"})
            for path in _iter_json_files(
                    receipts_dir, recursive=True, max_depth=4, max_files=300):
                add_path(path, workspace, "X2B")
        # known exception-receipt roots referenced from EVIDENCE_INDEX.json
        entries = index_data.get("entries") if isinstance(index_data, dict) else []
        known_roots: list[tuple[Path, Path]] = []
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue
            evidence_path = str(entry.get("evidence_path") or "")
            key_files = [str(k) for k in (entry.get("key_files") or [])]
            if not evidence_path:
                continue
            if not any(name.startswith("exception-receipt") for name in key_files) and "exception-receipt" not in evidence_path:
                continue
            candidate = Path(evidence_path)
            if candidate.is_file():
                candidate = candidate.parent
            if candidate.is_dir():
                known_roots.append((candidate, candidate))
        for directory, root in sorted({(str(d), str(r)): (d, r) for d, r in known_roots}.values()):
            scan_root_info.append({"path": str(directory), "type": "known_root"})
            for path in _iter_json_files(
                    directory, recursive=True, max_depth=3, max_files=80,
                    name_filter=lambda n: n.startswith("exception-receipt") and n.endswith(".json")):
                add_path(path, root, None)

    if explicit_evidence_root is not None:
        if not sources:
            status = "OK" if scan_root_info else "MISSING"
            detail = f"{len(scanned_files)} files scanned" if scan_root_info else "evidence root missing"
            if scan_errors and scan_root_info:
                status = "PARTIAL"
                detail += f", {scan_errors} parse errors"
            sources.append({
                "id": "evidence_receipts", "kind": "evidence",
                "path": str(explicit_evidence_root), "status": status, "detail": detail,
            })
    else:
        if scan_root_info:
            status = "PARTIAL" if scan_errors else "OK"
            detail = f"{len(scanned_files)} files scanned across {len(scan_root_info)} roots"
            if scan_errors:
                detail += f", {scan_errors} parse errors"
        else:
            status = "MISSING"
            detail = "no evidence receipt roots found"
        sources.append({
            "id": "evidence_receipts", "kind": "evidence",
            "path": ", ".join(info["path"] for info in scan_root_info[:3]),
            "status": status, "detail": detail,
        })

    provisional: list[dict[str, Any]] = []
    for row in gate_exceptions:
        blocker = _gate_exception_blocker(row)
        if blocker:
            provisional.append(blocker)
    for path, disp, kind in receipt_paths:
        if kind == "exception":
            try:
                data = _load_json(path)
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                provisional.append(_exception_receipt_blocker(data, disp))
        else:
            try:
                data = _load_json(path)
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                provisional.extend(_receipt_item_blockers(data, disp, kind))
    if isinstance(index_data, dict):
        provisional.extend(_evidence_index_blockers(index_data))

    # stable ordering for merge/tie-breaking
    def provisional_sort_key(item: dict[str, Any]):
        return (
            SOURCE_RANK.get(item["sources"][0], 99),
            item.get("source_path", ""),
            item.get("title", ""),
        )

    provisional.sort(key=provisional_sort_key)

    # union-find grouping on dedupe keys
    parent = list(range(len(provisional)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(a: int, b: int) -> None:
        root_a, root_b = find(a), find(b)
        if root_a != root_b:
            parent[max(root_a, root_b)] = min(root_a, root_b)

    key_owner: dict[str, int] = {}
    for idx, item in enumerate(provisional):
        for key in sorted(item.get("dedupe_keys", set())):
            if key in key_owner:
                union(key_owner[key], idx)
            else:
                key_owner[key] = idx
    groups: dict[int, list[dict[str, Any]]] = {}
    for idx, item in enumerate(provisional):
        groups.setdefault(find(idx), []).append(item)

    merged: list[dict[str, Any]] = []
    for members in groups.values():
        members.sort(key=provisional_sort_key)
        first = members[0]
        all_themes: set[str] = set()
        for member in members:
            for key in member.get("dedupe_keys", set()):
                if key.startswith("theme:"):
                    all_themes.add(key.split(":", 1)[1])
        if len(all_themes) == 1:
            theme = next(iter(all_themes))
            project = THEME_PROJECTS.get(theme, "ALL")
            projects = [project]
        else:
            project_set: set[str] = set()
            for member in members:
                for project_item in member.get("projects", [member.get("project", "ALL")]):
                    if project_item and project_item != UNKNOWN:
                        project_set.add(project_item)
            if not project_set:
                project_set = {"ALL"}
            ordered = sorted(project_set, key=lambda p: (0 if p == "ALL" else 1, PROJECT_ORDER.get(p, 99), p))
            # If multiple specific projects are present, keep primary specific
            specific = [p for p in ordered if p != "ALL"]
            project = specific[0] if specific else "ALL"
            projects = ordered
        exception_classes = sorted({
            m.get("exception_class") for m in members
            if m.get("exception_class") and m.get("exception_class") != UNKNOWN
        })
        exception_names = sorted({
            m.get("exception_name") for m in members
            if m.get("exception_name") and m.get("exception_name") != UNKNOWN
        })
        dispositions = sorted({
            m.get("disposition") for m in members
            if m.get("disposition") and m.get("disposition") != UNKNOWN
        })
        exception_ids = sorted({
            str(m.get("explicit_id")) for m in members
            if m.get("explicit_id") and m.get("sources", [""])[0] == "exception_receipt"
        })
        mrs = sorted({
            key.split(":", 1)[1] for m in members for key in m.get("dedupe_keys", set())
            if key.startswith("mr:")
        })
        issues = sorted({
            key.split(":", 1)[1] for m in members for key in m.get("dedupe_keys", set())
            if key.startswith("issue:")
        })
        explicit_ids = sorted({
            str(m.get("explicit_id")) for m in members if m.get("explicit_id")
        })
        titles_seen: list[str] = []
        for member in members:
            if member.get("title") and member["title"] not in titles_seen:
                titles_seen.append(member["title"])
        title = next((m["title"] for m in members if m["sources"][0] == "readiness_gates"), None)
        if not title:
            title = next((m["title"] for m in members if m["sources"][0] == "exception_receipt"), None)
        if not title:
            title = next((m["title"] for m in members if m["sources"][0] == "evidence_index"), None)
        if not title:
            title = titles_seen[0] if titles_seen else UNKNOWN
        if len(all_themes) == 1:
            blocker_id = next(iter(all_themes))
        elif explicit_ids:
            blocker_id = explicit_ids[0]
        elif issues:
            blocker_id = issues[0]
        elif mrs:
            blocker_id = "MR" + mrs[0]
        else:
            fallback_id = ""
            if first.get("duty") == "receipt" and ":" in title:
                candidate = title.split(":", 1)[0].strip()
                if re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", candidate):
                    fallback_id = candidate
            blocker_id = fallback_id or ("BLK-" + _sha1(title)[:10])
        evidence_refs: list[str] = []
        for member in members:
            for ref in member.get("evidence_refs", []):
                if ref and ref not in evidence_refs:
                    evidence_refs.append(ref)
        evidence_refs = sorted(evidence_refs)[:20]
        owners = sorted({
            m["owner"] for m in members if m.get("owner") and m["owner"] != UNKNOWN
        })
        next_actions: list[str] = []
        for member in members:
            action = member.get("next_action")
            if action and action != UNKNOWN and action not in next_actions:
                next_actions.append(action)
        dependency = next((m["dependency"] for m in members if m.get("dependency") not in (None, "", UNKNOWN)), UNKNOWN)
        component = next((m["component"] for m in members if m.get("component") not in (None, "", UNKNOWN)), UNKNOWN)
        failed_gate = next((m["failed_gate"] for m in members if m.get("failed_gate") not in (None, "", UNKNOWN)), UNKNOWN)
        recorded = next((m.get("recorded_at") for m in members if m.get("recorded_at")), None)
        merged.append({
            "blocker_id": blocker_id,
            "title": _sanitize(title, 420),
            "project": project,
            "projects": projects,
            "owner": owners[0] if owners else UNKNOWN,
            "exception_class": exception_classes[0] if exception_classes else UNKNOWN,
            "exception_name": exception_names[0] if exception_names else UNKNOWN,
            "exception_ids": exception_ids,
            "disposition": dispositions[0] if dispositions else UNKNOWN,
            "component": _sanitize(component, 180),
            "failed_gate": _sanitize(failed_gate, 180),
            "dependency": _sanitize(dependency, 120),
            "age": UNKNOWN,
            "recorded_at": recorded or UNKNOWN,
            "evidence_refs": evidence_refs,
            "next_action": _sanitize(next_actions[0], 240) if next_actions else UNKNOWN,
            "sources": sorted({s for m in members for s in m.get("sources", [])}),
            "issues": issues,
            "mrs": mrs,
        })
    # ensure unique blocker ids for display
    merged.sort(key=lambda b: (
        PROJECT_ORDER.get(b["project"], 100 if b["project"] != "ALL" else 50),
        b["blocker_id"], b["title"]))
    seen_ids: dict[str, int] = {}
    for blocker in merged:
        base = blocker["blocker_id"]
        count = seen_ids.get(base, 0)
        seen_ids[base] = count + 1
        if count:
            blocker["blocker_id"] = f"{base}-{count + 1}"

    events_sorted = sorted(
        receipt_events,
        key=lambda e: (e["timestamp"], e["project"], e["evidence"]),
        reverse=True,
    )
    return {
        "blockers": merged,
        "sources": sources,
        "receipt_events": events_sorted[:80],
        "scanned_files": sorted(scanned_files),
        "scan_roots": scan_root_info,
    }


def blocker_matches_project(blocker: dict[str, Any], project: str) -> bool:
    if project == "all":
        return True
    if project == blocker.get("project"):
        return True
    projects = blocker.get("projects") or []
    return project in projects or "ALL" in projects or "ALL" == blocker.get("project")


# ---------------------------------------------------------------------------
# CI/CD / deployments (evidence snapshots only, never live)
# ---------------------------------------------------------------------------


def collect_ci_cd(repo_root: Path, workspace: Path,
                  index_data: dict[str, Any] | None,
                  project_filter: str) -> dict[str, Any]:
    sources: list[dict[str, Any]] = []
    pipelines: dict[str, dict[str, Any]] = {}
    deployments: list[dict[str, Any]] = []
    hold: Any = UNKNOWN
    snapshot_files = 0

    def merge_pipeline(record: dict[str, Any]) -> None:
        key = str(record.get("pipeline_id") or "").strip()
        if not key or key == UNKNOWN:
            return
        existing = pipelines.get(key)
        if not existing:
            pipelines[key] = record
            return
        existing_projects = set(existing.get("projects") or [existing.get("project", "ALL")])
        new_projects = set(record.get("projects") or [record.get("project", "ALL")])
        existing["projects"] = sorted(
            existing_projects | new_projects,
            key=lambda p: (0 if p == "ALL" else 1, PROJECT_ORDER.get(p, 99), p))
        existing["sources"] = sorted(set(existing.get("sources", [])) | set(record.get("sources", [])))
        if existing.get("status") in (None, "", UNKNOWN) and record.get("status") not in (None, "", UNKNOWN):
            existing["status"] = record["status"]
        for field in ("sha", "ref", "mr", "finished_at", "started_at", "source_kind"):
            if not existing.get(field) or existing.get(field) == UNKNOWN:
                if record.get(field) not in (None, "", UNKNOWN):
                    existing[field] = record[field]
        existing_evidence = existing.setdefault("evidence", [])
        for item in record.get("evidence", []):
            if item and item not in existing_evidence:
                existing_evidence.append(item)

    entries = index_data.get("entries") if isinstance(index_data, dict) else []
    for entry in sorted(
        (item for item in entries if isinstance(item, dict)),
        key=lambda item: str(item.get("id") or ""),
    ):
        pipeline_id = entry.get("pipeline")
        if not pipeline_id:
            continue
        if str(entry.get("status") or "").upper() == "HISTORICAL":
            continue
        status = _first_text(
            entry.get("pipeline_status_at_last_check"),
            entry.get("pipeline_status_at_check"),
            entry.get("pipeline_status"),
        ) or UNKNOWN
        projects = _project_token(str(entry.get("project") or ""))
        merge_pipeline({
            "pipeline_id": str(pipeline_id),
            "project": projects[0] if len(projects) == 1 else "ALL",
            "projects": projects,
            "status": status,
            "sha": _first_text(entry.get("candidate_sha"), entry.get("source_sha")) or UNKNOWN,
            "ref": UNKNOWN,
            "mr": _first_text(entry.get("mr")) or None,
            "finished_at": UNKNOWN,
            "started_at": UNKNOWN,
            "source_kind": "evidence_index",
            "sources": ["EVIDENCE_INDEX.json"],
            "evidence": [f"docs/operations/EVIDENCE_INDEX.json#{entry.get('id') or ''}"],
        })

    pipeline_file = workspace / "pipeline.json"
    if pipeline_file.is_file():
        try:
            data = _load_json(pipeline_file)
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict):
            snapshot_files += 1
            pipeline_id = str(data.get("id") or "")
            if pipeline_id:
                merge_pipeline({
                    "pipeline_id": pipeline_id,
                    "project": "X2B",
                    "projects": ["X2B"],
                    "status": _first_text(data.get("status")) or UNKNOWN,
                    "sha": _first_text(data.get("sha")) or UNKNOWN,
                    "ref": _first_text(data.get("ref")) or UNKNOWN,
                    "mr": None,
                    "finished_at": _normalize_timestamp(data.get("finished_at")) or UNKNOWN,
                    "started_at": _normalize_timestamp(data.get("started_at")) or UNKNOWN,
                    "source_kind": "evidence_snapshot",
                    "sources": ["pipeline.json"],
                    "evidence": [str(pipeline_file)],
                })
    a4_pipeline_file = workspace / "a4-4prime-real-task-20261223" / "evidence" / "ci-pipeline.json"
    if not a4_pipeline_file.is_file():
        a4_pipeline_file = workspace.parent / "a4-4prime-real-task-20261223" / "evidence" / "ci-pipeline.json"
    if a4_pipeline_file.is_file():
        try:
            data = _load_json(a4_pipeline_file)
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict):
            snapshot_files += 1
            pipeline_id = str(data.get("id") or "")
            if pipeline_id:
                merge_pipeline({
                    "pipeline_id": pipeline_id,
                    "project": "4Prime",
                    "projects": ["4Prime"],
                    "status": _first_text(data.get("status")) or UNKNOWN,
                    "sha": _first_text(data.get("sha")) or UNKNOWN,
                    "ref": _first_text(data.get("ref")) or UNKNOWN,
                    "mr": _first_text(data.get("iid")) or None,
                    "finished_at": _normalize_timestamp(data.get("finished_at")) or UNKNOWN,
                    "started_at": _normalize_timestamp(data.get("started_at")) or UNKNOWN,
                    "source_kind": "evidence_snapshot",
                    "sources": ["a4-4prime-real-task-20261223/evidence/ci-pipeline.json"],
                    "evidence": [str(a4_pipeline_file)],
                })

    deploy_file = workspace / "deploy_job.json"
    if deploy_file.is_file():
        try:
            data = _load_json(deploy_file)
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict):
            snapshot_files += 1
            deployments.append({
                "deployment_id": str(data.get("id") or UNKNOWN),
                "name": _first_text(data.get("name")) or UNKNOWN,
                "status": _first_text(data.get("status")) or UNKNOWN,
                "project": "X2B",
                "projects": ["X2B"],
                "finished_at": _normalize_timestamp(data.get("finished_at")) or UNKNOWN,
                "duration_seconds": data.get("duration"),
                "source_kind": "evidence_snapshot",
                "evidence": str(deploy_file),
            })
    hold_file = workspace / "hold.json"
    if hold_file.is_file():
        try:
            data = _load_json(hold_file)
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict):
            snapshot_files += 1
            hold = {
                "key": _first_text(data.get("key")) or UNKNOWN,
                "value": data.get("value"),
                "project": "X2B",
                "source_kind": "evidence_snapshot",
                "evidence": str(hold_file),
            }

    filtered: list[dict[str, Any]] = []
    for pipeline in pipelines.values():
        projects = pipeline.get("projects") or [pipeline.get("project", "ALL")]
        if project_filter != "all" and project_filter not in projects and "ALL" not in projects:
            continue
        pipeline["projects"] = sorted(
            projects, key=lambda p: (0 if p == "ALL" else 1, PROJECT_ORDER.get(p, 99), p))
        filtered.append(pipeline)

    def pipeline_sort_key(item: dict[str, Any]):
        value = str(item.get("pipeline_id") or "")
        return (0, int(value)) if value.isdigit() else (1, value)

    filtered.sort(key=pipeline_sort_key)

    filtered_deployments = [
        dep for dep in deployments
        if project_filter == "all" or project_filter in (dep.get("projects") or [])
        or "ALL" in (dep.get("projects") or [])
    ]
    filtered_deployments.sort(key=lambda d: (d.get("finished_at", ""), d.get("deployment_id", "")), reverse=True)

    if snapshot_files:
        ci_status = "EVIDENCE_SNAPSHOT"
        detail = f"{snapshot_files} local CI/deploy snapshot files read"
    elif filtered:
        ci_status = "EVIDENCE_SNAPSHOT"
        detail = f"{len(filtered)} pipeline records from EVIDENCE_INDEX.json"
    else:
        ci_status = UNKNOWN
        detail = "no local pipeline/deployment evidence for selection"
    sources.append({
        "id": "ci_cd_evidence", "kind": "ci_cd",
        "path": ", ".join(str(p) for p in (
            pipeline_file, deploy_file, a4_pipeline_file, hold_file) if p.is_file()),
        "status": "OK" if snapshot_files or filtered else "MISSING",
        "detail": detail,
    })
    sources.append({
        "id": "ci_cd_live", "kind": "api",
        "path": "", "status": UNKNOWN,
        "detail": "live GitLab/GitHub/Railway APIs not queried (read-only offline MVP)",
    })
    return {
        "status": ci_status,
        "live_status": UNKNOWN,
        "pipelines": filtered,
        "deployments": filtered_deployments,
        "deployments_status": "EVIDENCE_SNAPSHOT" if filtered_deployments else UNKNOWN,
        "release_hold": hold if (project_filter == "all" or project_filter == "X2B") else UNKNOWN,
        "note": "Local evidence snapshots only; live CI/CD/deployment state is UNKNOWN and was not queried.",
        "sources": sources,
    }


# ---------------------------------------------------------------------------
# Benchmark status
# ---------------------------------------------------------------------------


def collect_benchmark(repo_root: Path, workspace: Path,
                      backlog_tasks: list[dict[str, Any]]) -> dict[str, Any]:
    protocol_path = repo_root / "docs" / "operations" / "BENCHMARK_PROTOCOL.md"
    sources: list[dict[str, Any]] = []
    protocol_text = ""
    if protocol_path.is_file():
        protocol_text = _read_text(protocol_path)
        sources.append({
            "id": "benchmark_protocol", "kind": "docs",
            "path": str(protocol_path), "status": "OK",
            "detail": "real engineering benchmark protocol",
        })
    else:
        sources.append({
            "id": "benchmark_protocol", "kind": "docs",
            "path": str(protocol_path), "status": "MISSING",
            "detail": "benchmark protocol not found",
        })

    bench_tasks = sorted(
        (task for task in backlog_tasks if str(task.get("id", "")).startswith("BENCH-")),
        key=lambda t: t["id"],
    )
    receipt_candidates: list[Path] = []
    for directory in (workspace / "benchmark", workspace / "benchmarks"):
        if directory.is_dir():
            receipt_candidates.extend(_iter_json_files(directory, max_depth=3, max_files=40))
    receipts_dir = workspace / "receipts"
    if receipts_dir.is_dir():
        receipt_candidates.extend(
            _iter_json_files(
                receipts_dir, max_depth=3, max_files=40,
                name_filter=lambda n: "benchmark" in n.lower() and n.endswith(".json")))
    if workspace.is_dir():
        try:
            for child in sorted(workspace.iterdir(), key=lambda p: p.name):
                if child.is_file() and child.name.endswith(".json") and "benchmark" in child.name.lower():
                    receipt_candidates.append(child)
        except OSError:
            pass

    receipts: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path in sorted(receipt_candidates, key=lambda p: str(p)):
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > 2_000_000:
            continue
        key = str(path.resolve()) if path.exists() else str(path)
        if key in seen:
            continue
        seen.add(key)
        try:
            data = _load_json(path)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        schema = str(data.get("schema") or "").lower()
        if ("benchmark" not in schema and "benchmark" not in path.name.lower()
                and not any(key in data for key in ("arms", "results", "runs"))):
            continue
        try:
            display = str(path.relative_to(workspace))
        except ValueError:
            display = str(path)
        arms = data.get("arms")
        if isinstance(arms, dict):
            arms = [{"arm": key, **(value if isinstance(value, dict) else {"value": value})}
                    for key, value in sorted(arms.items())]
        elif not isinstance(arms, list):
            arms = []
        receipts.append({
            "path": display,
            "schema": data.get("schema"),
            "status": _first_text(data.get("status"), data.get("decision")) or "PRESENT",
            "decision": data.get("decision"),
            "task_id": data.get("task_id"),
            "baseline_sha": data.get("baseline_sha"),
            "arms": arms,
            "results": data.get("results") if isinstance(data.get("results"), (list, dict)) else None,
        })

    task_statuses = {task["id"]: task["status"] for task in bench_tasks}
    if receipts:
        status = str(receipts[0].get("status") or "PRESENT")
        sources.append({
            "id": "benchmark_receipts", "kind": "evidence",
            "path": str(workspace), "status": "OK",
            "detail": f"{len(receipts)} benchmark receipts found",
        })
    elif bench_tasks or protocol_path.is_file():
        status = "NOT_RUN"
        runs = [task for task in bench_tasks if task["id"] not in ("BENCH-00",)]
        if runs and any(task["state"] not in ("NOT_RUN", "BLOCKED") for task in runs):
            status = "IN_PROGRESS"
        sources.append({
            "id": "benchmark_receipts", "kind": "evidence",
            "path": str(workspace), "status": "MISSING",
            "detail": "no benchmark receipt files found; status from protocol/backlog",
        })
    else:
        status = UNKNOWN
        sources.append({
            "id": "benchmark_receipts", "kind": "evidence",
            "path": str(workspace), "status": "MISSING",
            "detail": "benchmark protocol and receipts not found",
        })

    protocol_says_not_run = bool(re.search(r"Runs:\s*\*\*NOT RUN\*\*", protocol_text))
    return {
        "status": status,
        "protocol_says_not_run": protocol_says_not_run if protocol_path.is_file() else UNKNOWN,
        "protocol_source": str(protocol_path),
        "receipt_count": len(receipts),
        "receipts": receipts,
        "tasks": [{
            "id": task["id"], "title": task["title"],
            "status": task["status"], "state": task["state"],
        } for task in bench_tasks],
        "sources": sources,
    }


# ---------------------------------------------------------------------------
# Timeline
# ---------------------------------------------------------------------------


def build_timeline(code: dict[str, Any], tasks: dict[str, Any],
                   ci_cd: dict[str, Any], blocker_data: dict[str, Any],
                   workspace: Path, project_filter: str) -> dict[str, Any]:
    events: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def add(timestamp: str | None, kind: str, project: str, title: str, evidence: str) -> None:
        normalized = _normalize_timestamp(timestamp)
        if not normalized:
            return
        key = (normalized, kind, evidence + "|" + title)
        if key in seen:
            return
        seen.add(key)
        events.append({
            "timestamp": normalized, "kind": kind, "project": project,
            "title": _sanitize(title, 140), "evidence": evidence,
        })

    for repo in code.get("repositories", []):
        for commit in repo.get("recent_commits", []):
            add(commit.get("committed_at"), "git.commit", repo["project"],
                f"{commit.get('short_sha', '')} {commit.get('subject', '')}".strip(),
                f"{repo['path']}@{commit.get('sha', '')}")
    for event in blocker_data.get("receipt_events", []):
        add(event.get("timestamp"), "evidence.receipt", event.get("project", "ALL"),
            event.get("title", "receipt"), event.get("evidence", ""))
    for pipeline in ci_cd.get("pipelines", []):
        finished = pipeline.get("finished_at")
        if finished and finished != UNKNOWN:
            add(finished, "ci.pipeline", pipeline.get("project", "ALL"),
                f"pipeline {pipeline.get('pipeline_id')} {pipeline.get('status')}",
                ", ".join(pipeline.get("evidence", [])))
    for deployment in ci_cd.get("deployments", []):
        finished = deployment.get("finished_at")
        if finished and finished != UNKNOWN:
            add(finished, "deploy.job", deployment.get("project", "ALL"),
                f"deploy {deployment.get('name')} {deployment.get('status')}",
                deployment.get("evidence", ""))

    manifest_path = workspace / "a4-4prime-real-task-20261223" / "evidence" / "evidence-manifest.json"
    if not manifest_path.is_file():
        manifest_path = workspace.parent / "a4-4prime-real-task-20261223" / "evidence" / "evidence-manifest.json"
    if manifest_path.is_file():
        try:
            manifest = _load_json(manifest_path)
        except (OSError, ValueError):
            manifest = None
        if isinstance(manifest, dict):
            add(manifest.get("generated_at_utc"), "evidence.manifest", "4Prime",
                str(manifest.get("decision") or "evidence manifest"),
                str(manifest_path))

    events.sort(key=lambda e: (e["timestamp"], e["kind"], e["project"], e["evidence"]), reverse=True)
    if project_filter != "all":
        events = [e for e in events if e["project"] in (project_filter, "ALL")]
    limited = events[:50]
    return {
        "events": limited,
        "total_count": len(events),
        "truncated": len(events) > len(limited),
    }


# ---------------------------------------------------------------------------
# Engineering Quality receipts (Quality First primary view)
# ---------------------------------------------------------------------------

QUALITY_SCHEMA = "alpha-wiki.engineering-quality.v1"
QUALITY_METRIC_IDS = tuple(f"Q{index:02d}" for index in range(1, 16))
QUALITY_METRIC_NAMES = {
    "Q01": "Task Accuracy",
    "Q02": "First-Pass Acceptance",
    "Q03": "Code Quality",
    "Q04": "Architecture Compliance",
    "Q05": "Code Conciseness",
    "Q06": "Product Quality",
    "Q07": "Context Retention",
    "Q08": "Context Accuracy",
    "Q09": "Iteration Count",
    "Q10": "Regression Prevention",
    "Q11": "Knowledge Reuse",
    "Q12": "Goal Completion",
    "Q13": "Operator Intervention",
    "Q14": "Technical Debt Delta",
    "Q15": "Engineering Continuity",
}
QUALITY_METRIC_STATUSES = ("PASS", "PARTIAL", "FAIL", "UNKNOWN", "NOT_RUN", "NOT_APPLICABLE")
QUALITY_GATE_NAMES = (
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
QUALITY_GATE_STATUSES = ("PASS", "FAIL", "UNKNOWN", "NOT_RUN", "NOT_APPLICABLE")
QUALITY_VERDICT_VALUES = ("PASS", "PARTIAL", "FAIL", "INSUFFICIENT_EVIDENCE", "BLOCKED")
QUALITY_RESOURCE_VERDICT_VALUES = ("PASS", "PARTIAL", "FAIL", "INSUFFICIENT_EVIDENCE", "UNKNOWN")
QUALITY_OVERALL_VERDICT_VALUES = ("ACCEPT", "REWORK", "REJECT", "BLOCKED", "INSUFFICIENT_EVIDENCE")
QUALITY_CARD_SPECS = (
    {"id": "goal_completion", "label": "Goal completion",
     "primary_metric": "Q12", "related_metrics": ("Q01",)},
    {"id": "first_pass_acceptance", "label": "First-pass acceptance",
     "primary_metric": "Q02", "related_metrics": ()},
    {"id": "context_retention", "label": "Context retention",
     "primary_metric": "Q07", "related_metrics": ("Q08", "Q11", "Q15")},
    {"id": "code_quality", "label": "Code quality",
     "primary_metric": "Q03", "related_metrics": ("Q04", "Q05", "Q14")},
    {"id": "rework_iterations", "label": "Rework iterations",
     "primary_metric": "Q09", "related_metrics": ()},
    {"id": "product_quality", "label": "Product quality",
     "primary_metric": "Q06", "related_metrics": ()},
    {"id": "regression_rate", "label": "Regression rate",
     "primary_metric": "Q10", "related_metrics": ()},
    {"id": "operator_interventions", "label": "Operator interventions",
     "primary_metric": "Q13", "related_metrics": ()},
)


def _as_path_list(value: Any) -> list[Path]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [Path(item) for item in value if str(item)]
    return [Path(value)]


def _quality_project_name(value: str) -> str:
    normalized = _project_name(value)
    if normalized != UNKNOWN:
        return normalized
    tokens = _project_token(value)
    if len(tokens) == 1 and tokens[0] != "ALL":
        return tokens[0]
    text = (value or "").strip()
    return text if text else UNKNOWN


def _quality_display_path(path: Path, *roots: Path | None) -> str:
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    for root in roots:
        if root is None:
            continue
        try:
            base = Path(root).resolve()
            if resolved.is_relative_to(base):
                relative = resolved.relative_to(base)
                return str(relative) if str(relative) != "." else path.name
        except (ValueError, OSError):
            continue
    return str(path)


def validate_quality_receipt(data: Any) -> list[str]:
    """Validate the minimal engineering-quality receipt contract fields."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["receipt must be a JSON object"]
    if data.get("schema") != QUALITY_SCHEMA:
        errors.append(
            f"unsupported schema {data.get('schema')!r}; expected {QUALITY_SCHEMA}")
    task_value = _first_text(data.get("task_id"), data.get("task"))
    if not task_value:
        if "task_id" not in data and "task" not in data:
            errors.append("missing required field: task_id")
        else:
            errors.append("task_id must be a non-empty string")
    project_value = data.get("project")
    if "project" not in data:
        errors.append("missing required field: project")
    elif not isinstance(project_value, str) or not project_value.strip():
        errors.append("project must be a non-empty string")
    if "source_sha" not in data:
        errors.append("missing required field: source_sha")
    elif not isinstance(data.get("source_sha"), str) or not data.get("source_sha", "").strip():
        errors.append("source_sha must be a non-empty string")
    if "candidate_sha" not in data:
        errors.append("missing required field: candidate_sha")
    else:
        candidate = data.get("candidate_sha")
        if candidate is not None and (
                not isinstance(candidate, str) or not candidate.strip()):
            errors.append("candidate_sha must be a string or null")
    metrics = data.get("metrics")
    if "metrics" not in data:
        errors.append("missing required field: metrics")
    elif not isinstance(metrics, dict):
        errors.append("metrics must be an object")
    else:
        for qid in QUALITY_METRIC_IDS:
            if qid not in metrics:
                continue
            entry = metrics.get(qid)
            if not isinstance(entry, dict):
                errors.append(f"metrics.{qid} must be an object")
                continue
            status = str(entry.get("status") or "").strip().upper()
            if status not in QUALITY_METRIC_STATUSES:
                errors.append(f"metrics.{qid}.status invalid: {entry.get('status')!r}")
    gates = data.get("critical_gates")
    if "critical_gates" not in data:
        errors.append("missing required field: critical_gates")
    elif not isinstance(gates, dict):
        errors.append("critical_gates must be an object")
    else:
        for gate in sorted(gates):
            info = gates.get(gate)
            if not isinstance(info, dict):
                errors.append(f"critical_gates.{gate} must be an object")
                continue
            status = str(info.get("status") or "").strip().upper()
            if status not in QUALITY_GATE_STATUSES:
                errors.append(f"critical_gates.{gate}.status invalid: {info.get('status')!r}")
    for field, allowed in (
        ("quality_verdict", QUALITY_VERDICT_VALUES),
        ("resource_verdict", QUALITY_RESOURCE_VERDICT_VALUES),
        ("verdict", QUALITY_OVERALL_VERDICT_VALUES),
    ):
        if field not in data:
            errors.append(f"missing required field: {field}")
            continue
        value = data.get(field)
        if not isinstance(value, str) or value not in allowed:
            errors.append(
                f"{field} invalid: {value!r} (expected one of {', '.join(allowed)})")
    evidence = data.get("evidence")
    if "evidence" not in data:
        errors.append("missing required field: evidence")
    elif not isinstance(evidence, list) or not evidence:
        errors.append("evidence must be a non-empty array")
    else:
        for index, item in enumerate(evidence):
            if not isinstance(item, dict):
                errors.append(f"evidence[{index}] must be an object")
                continue
            if not _first_text(item.get("kind")):
                errors.append(f"evidence[{index}].kind must be a non-empty string")
            if not _first_text(item.get("reference")):
                errors.append(f"evidence[{index}].reference must be a non-empty string")
    return errors


def _normalize_quality_metrics(raw_metrics: Any) -> dict[str, dict[str, Any]]:
    source = raw_metrics if isinstance(raw_metrics, dict) else {}
    metrics: dict[str, dict[str, Any]] = {}
    for qid in QUALITY_METRIC_IDS:
        raw = source.get(qid)
        if isinstance(raw, dict):
            status = str(raw.get("status") or "UNKNOWN").strip().upper()
            if status not in QUALITY_METRIC_STATUSES:
                status = "UNKNOWN"
            value = raw.get("value")
            if isinstance(value, (dict, list)):
                value = None
            unit = raw.get("unit")
            rationale = raw.get("rationale")
            raw_evidence = raw.get("evidence")
            if isinstance(raw_evidence, str):
                raw_evidence = [raw_evidence]
            evidence = [
                _sanitize(item, 400) for item in raw_evidence
                if isinstance(item, str) and item.strip()
            ] if isinstance(raw_evidence, list) else []
        else:
            status, value, unit, rationale, evidence = "UNKNOWN", None, None, None, []
        metrics[qid] = {
            "id": qid,
            "name": QUALITY_METRIC_NAMES[qid],
            "status": status,
            "value": value,
            "unit": unit,
            "rationale": _sanitize(rationale, 600) if rationale is not None else None,
            "evidence": evidence,
        }
    return metrics


def _normalize_quality_gates(
    raw_gates: Any,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    source = raw_gates if isinstance(raw_gates, dict) else {}
    ordered = list(QUALITY_GATE_NAMES) + sorted(
        gate for gate in source if gate not in QUALITY_GATE_NAMES)
    gates: dict[str, dict[str, Any]] = {}
    failures: list[dict[str, Any]] = []
    for gate in ordered:
        if gate not in source:
            continue
        info = source.get(gate)
        if isinstance(info, dict):
            status = str(info.get("status") or "UNKNOWN").strip().upper()
            if status not in QUALITY_GATE_STATUSES:
                status = "UNKNOWN"
            raw_evidence = info.get("evidence")
            evidence = _sanitize(raw_evidence, 400) if raw_evidence is not None else None
        else:
            status, evidence = "UNKNOWN", None
        gates[gate] = {"status": status, "evidence": evidence}
        if status == "FAIL":
            failures.append({"gate": gate, "status": status, "evidence": evidence})
    return gates, failures


def _normalize_quality_receipt(
    data: dict[str, Any], *, display_path: str, source_path: Path, source_id: str,
) -> dict[str, Any]:
    task_id = _first_text(data.get("task_id"), data.get("task"))
    project = _first_text(data.get("project"))
    project_normalized = _quality_project_name(project)
    source_sha = _first_text(data.get("source_sha"))
    candidate_raw = data.get("candidate_sha")
    candidate_sha = (
        candidate_raw.strip()
        if isinstance(candidate_raw, str) and candidate_raw.strip() else None)
    metrics = _normalize_quality_metrics(data.get("metrics"))
    critical_gates, failures = _normalize_quality_gates(data.get("critical_gates"))
    sessions_raw = data.get("session_ids")
    session_ids = sorted({
        _sanitize(item, 160) for item in sessions_raw
        if isinstance(item, str) and item.strip()
    }) if isinstance(sessions_raw, list) else []
    reviewer_raw = data.get("reviewer") if isinstance(data.get("reviewer"), dict) else None
    reviewer = None
    if reviewer_raw is not None:
        independent = reviewer_raw.get("independent")
        blind = reviewer_raw.get("blind")
        reviewer = {
            "id": _sanitize(_first_text(reviewer_raw.get("id")) or UNKNOWN, 120),
            "independent": independent if isinstance(independent, bool) else UNKNOWN,
            "blind": blind if isinstance(blind, bool) else UNKNOWN,
        }
    evidence_items: list[dict[str, Any]] = []
    if isinstance(data.get("evidence"), list):
        for item in data["evidence"]:
            if isinstance(item, dict):
                raw_sha = item.get("sha256")
                evidence_items.append({
                    "kind": _sanitize(_first_text(item.get("kind")) or UNKNOWN, 80),
                    "reference": _sanitize(_first_text(item.get("reference")) or UNKNOWN, 600),
                    "sha256": raw_sha if isinstance(raw_sha, (str, type(None))) else None,
                })
    notes_raw = data.get("notes")
    notes = [
        _sanitize(item, 400) for item in notes_raw
        if isinstance(item, str) and item.strip()
    ] if isinstance(notes_raw, list) else []
    generated_raw = data.get("generated_at_utc")
    generated = _normalize_timestamp(generated_raw) if isinstance(generated_raw, str) else None
    if generated is None and isinstance(generated_raw, str) and generated_raw.strip():
        generated = generated_raw.strip()
    quality_score = data.get("quality_score")
    if isinstance(quality_score, bool) or not isinstance(quality_score, (int, float)):
        quality_score = None
    receipt_id = "QR-" + _sha1(
        f"{display_path}|{task_id}|{project}|{source_sha}")[:10]
    links = {
        "task": task_id,
        "project": project,
        "project_normalized": project_normalized,
        "source_sha": source_sha,
        "candidate_sha": candidate_sha,
        "sessions": session_ids,
        "review": (
            reviewer.get("id") if reviewer and reviewer.get("id") != UNKNOWN else None),
        "evidence": [
            item["reference"] for item in evidence_items
            if item.get("reference") and item["reference"] != UNKNOWN
        ],
    }
    return {
        "id": receipt_id,
        "status": "VALID",
        "valid": True,
        "path": display_path,
        "source_path": str(source_path),
        "source_id": source_id,
        "schema": data.get("schema"),
        "generated_at_utc": generated,
        "task_id": task_id,
        "project": project,
        "project_normalized": project_normalized,
        "source_sha": source_sha,
        "candidate_sha": candidate_sha,
        "session_ids": session_ids,
        "reviewer": reviewer,
        "metrics": metrics,
        "critical_gates": critical_gates,
        "critical_gate_failures": failures,
        "critical_failure": bool(failures),
        "quality_score": quality_score,
        "weights": data.get("weights") if isinstance(data.get("weights"), dict) else None,
        "quality_verdict": str(data.get("quality_verdict")),
        "resource_verdict": str(data.get("resource_verdict")),
        "verdict": str(data.get("verdict")),
        "resource_metrics": (
            data.get("resource_metrics")
            if isinstance(data.get("resource_metrics"), dict) else {}),
        "notes": notes,
        "evidence": evidence_items,
        "links": links,
    }


def _invalid_quality_record(
    *, display_path: str, source_path: Path | None, source_id: str,
    errors: list[str], data: Any = None,
) -> dict[str, Any]:
    reasons = errors or ["invalid receipt"]
    record: dict[str, Any] = {
        "id": "QR-INVALID-" + _sha1(display_path)[:10],
        "status": "INVALID",
        "valid": False,
        "path": display_path,
        "source_path": str(source_path) if source_path is not None else None,
        "source_id": source_id,
        "reason": "; ".join(reasons),
        "validation_errors": reasons,
        "note": "Receipt skipped from quality aggregates.",
    }
    if isinstance(data, dict):
        record["schema"] = data.get("schema")
        record["task_id"] = _first_text(data.get("task_id"), data.get("task")) or None
        record["project"] = _first_text(data.get("project")) or None
    return record


def _format_quality_value(value: Any, unit: Any) -> str:
    if value is None:
        return UNKNOWN
    text = str(value)
    if isinstance(unit, str) and unit.strip():
        return f"{text} {unit.strip()}"
    return text


def _aggregate_metric_status(statuses: list[str]) -> str:
    if not statuses:
        return "NOT_RUN"
    unique = set(statuses)
    if unique == {"PASS"}:
        return "PASS"
    if unique == {"NOT_APPLICABLE"}:
        return "NOT_APPLICABLE"
    if unique == {"NOT_RUN"}:
        return "NOT_RUN"
    if "FAIL" in unique:
        return "FAIL"
    if unique <= {"PASS", "PARTIAL", "NOT_APPLICABLE"}:
        return "PARTIAL"
    return "UNKNOWN"


def _build_quality_cards(receipts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    for spec in QUALITY_CARD_SPECS:
        qid = spec["primary_metric"]
        statuses = [receipt["metrics"][qid]["status"] for receipt in receipts]
        counts: dict[str, int] = {}
        for status in statuses:
            counts[status] = counts.get(status, 0) + 1
        if not receipts:
            status = "NOT_RUN"
            value = None
            unit = None
            display = "NOT_RUN"
            measured = False
            source_status = "NOT_RUN"
        else:
            status = _aggregate_metric_status(statuses)
            measured = status not in ("UNKNOWN", "NOT_RUN", "NOT_APPLICABLE")
            if len(receipts) == 1:
                metric = receipts[0]["metrics"][qid]
                value = metric.get("value")
                unit = metric.get("unit")
                display = (
                    _format_quality_value(value, unit)
                    if value is not None else status)
            else:
                value = None
                unit = None
                display = status
            source_status = "OK"
        cards.append({
            "id": spec["id"],
            "label": spec["label"],
            "primary_metric": qid,
            "related_metrics": list(spec["related_metrics"]),
            "status": status,
            "value": value,
            "unit": unit,
            "display": display,
            "measured": measured,
            "source_status": source_status,
            "receipt_ids": [receipt["id"] for receipt in receipts],
            "status_counts": {key: counts[key] for key in sorted(counts)},
        })
    return cards


def _quality_value_counts(
    receipts: list[dict[str, Any]], field: str,
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for receipt in receipts:
        value = str(receipt.get(field) or UNKNOWN)
        counts[value] = counts.get(value, 0) + 1
    return {key: counts[key] for key in sorted(counts)}


def _aggregate_quality_verdicts(receipts: list[dict[str, Any]]) -> dict[str, Any]:
    if not receipts:
        return {
            "quality_verdict": "NOT_RUN",
            "resource_verdict": "UNKNOWN",
            "verdict": "NOT_RUN",
            "quality_verdict_counts": {},
            "resource_verdict_counts": {},
            "verdict_counts": {},
        }
    quality_values = [receipt["quality_verdict"] for receipt in receipts]
    critical_failure = any(receipt.get("critical_failure") for receipt in receipts)
    if critical_failure:
        quality_aggregate = "FAIL"
    elif all(value == "PASS" for value in quality_values):
        quality_aggregate = "PASS"
    elif "FAIL" in quality_values:
        quality_aggregate = "FAIL"
    elif "BLOCKED" in quality_values:
        quality_aggregate = "BLOCKED"
    elif "PARTIAL" in quality_values:
        quality_aggregate = "PARTIAL"
    else:
        quality_aggregate = "INSUFFICIENT_EVIDENCE"
    resource_values = [receipt["resource_verdict"] for receipt in receipts]
    if all(value == "PASS" for value in resource_values):
        resource_aggregate = "PASS"
    elif "FAIL" in resource_values:
        resource_aggregate = "FAIL"
    elif "PARTIAL" in resource_values:
        resource_aggregate = "PARTIAL"
    elif "UNKNOWN" in resource_values:
        resource_aggregate = "UNKNOWN"
    else:
        resource_aggregate = "INSUFFICIENT_EVIDENCE"
    verdict_values = [receipt["verdict"] for receipt in receipts]
    if critical_failure or "REJECT" in verdict_values:
        verdict_aggregate = "REJECT"
    elif "BLOCKED" in verdict_values:
        verdict_aggregate = "BLOCKED"
    elif "REWORK" in verdict_values:
        verdict_aggregate = "REWORK"
    elif all(value == "ACCEPT" for value in verdict_values):
        verdict_aggregate = "ACCEPT"
    else:
        verdict_aggregate = "INSUFFICIENT_EVIDENCE"
    return {
        "quality_verdict": quality_aggregate,
        "resource_verdict": resource_aggregate,
        "verdict": verdict_aggregate,
        "quality_verdict_counts": _quality_value_counts(receipts, "quality_verdict"),
        "resource_verdict_counts": _quality_value_counts(receipts, "resource_verdict"),
        "verdict_counts": _quality_value_counts(receipts, "verdict"),
    }


def _build_quality_metric_aggregates(
    receipts: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    metrics: dict[str, dict[str, Any]] = {}
    for qid in QUALITY_METRIC_IDS:
        statuses = [receipt["metrics"][qid]["status"] for receipt in receipts]
        counts: dict[str, int] = {}
        for status in statuses:
            counts[status] = counts.get(status, 0) + 1
        metrics[qid] = {
            "id": qid,
            "name": QUALITY_METRIC_NAMES[qid],
            "status": _aggregate_metric_status(statuses),
            "status_counts": {key: counts[key] for key in sorted(counts)},
            "receipt_ids": [receipt["id"] for receipt in receipts],
        }
    return metrics


def _aggregate_critical_failures(
    receipts: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    failures: list[dict[str, Any]] = []
    for receipt in receipts:
        for item in receipt.get("critical_gate_failures", []):
            failures.append({
                "receipt_id": receipt["id"],
                "task_id": receipt["task_id"],
                "project": receipt["project"],
                "project_normalized": receipt["project_normalized"],
                "gate": item["gate"],
                "status": item["status"],
                "evidence": item.get("evidence"),
            })
    failures.sort(key=lambda item: (
        PROJECT_ORDER.get(item["project_normalized"], 99),
        item["task_id"], item["gate"], item["receipt_id"]))
    return failures


def collect_quality(
    repo_root: Path,
    workspace: Path,
    project_filter: str,
    quality_roots: Any = None,
    quality_receipts: Any = None,
) -> dict[str, Any]:
    repo_root = Path(repo_root)
    workspace = Path(workspace)
    explicit_mode = quality_roots is not None or quality_receipts is not None
    roots = _as_path_list(quality_roots) if explicit_mode else []
    receipt_paths = _as_path_list(quality_receipts) if explicit_mode else []

    targets: list[dict[str, Any]] = []
    if explicit_mode:
        seen_roots: set[str] = set()
        root_index = 0
        for root in sorted(
                {str(path): path for path in roots}.values(), key=lambda item: str(item)):
            key = str(root.resolve()) if root.exists() else str(root)
            if key in seen_roots:
                continue
            seen_roots.add(key)
            root_index += 1
            source_id = "quality_root" if root_index == 1 else f"quality_root_{root_index}"
            targets.append({
                "id": source_id, "kind": "quality_receipts", "path": root,
                "mode": "strict", "optional": False, "is_receipt": False,
            })
        receipt_index = 0
        seen_receipts: set[str] = set()
        for path in sorted(
                {str(item): item for item in receipt_paths}.values(),
                key=lambda item: str(item)):
            key = str(path.resolve()) if path.exists() else str(path)
            if key in seen_receipts:
                continue
            seen_receipts.add(key)
            receipt_index += 1
            source_id = (
                "quality_receipt" if receipt_index == 1
                else f"quality_receipt_{receipt_index}")
            targets.append({
                "id": source_id, "kind": "quality_receipt", "path": path,
                "mode": "strict", "optional": False, "is_receipt": True,
            })
    else:
        targets.append({
            "id": "quality_root", "kind": "quality_receipts",
            "path": repo_root / "docs" / "operations" / "quality",
            "mode": "strict", "optional": False, "is_receipt": False,
        })
        optional_specs = (
            (workspace / "quality", "strict", "quality_workspace_root", None),
            (workspace / "benchmark", "schema_filter", "quality_benchmark_evidence", None),
            (workspace / "benchmarks", "schema_filter", "quality_benchmark_evidence_2", None),
        )
        for directory, mode, source_id, name_filter in optional_specs:
            if directory.is_dir():
                targets.append({
                    "id": source_id, "kind": "quality_evidence", "path": directory,
                    "mode": mode, "optional": True, "is_receipt": False,
                    "name_filter": name_filter,
                })
        receipts_dir = workspace / "receipts"
        if receipts_dir.is_dir():
            targets.append({
                "id": "quality_workspace_receipts", "kind": "quality_evidence",
                "path": receipts_dir, "mode": "strict", "optional": True,
                "is_receipt": False,
                "name_filter": lambda name: "quality" in name.lower(),
            })

    sources: list[dict[str, Any]] = []
    source_meta: dict[str, dict[str, Any]] = {}
    stats: dict[str, dict[str, int]] = {}
    candidates: list[dict[str, Any]] = []

    for target in targets:
        source_id = target["id"]
        path = Path(target["path"])
        meta = {
            "id": source_id, "kind": target["kind"], "path": str(path),
            "status": UNKNOWN, "detail": "",
        }
        source_meta[source_id] = meta
        stats[source_id] = {
            "scanned": 0, "valid": 0, "invalid": 0, "errors": 0, "skipped": 0}
        if target["is_receipt"]:
            if not path.exists() or not path.is_file():
                meta["status"] = "MISSING" if not path.exists() else "ERROR"
                meta["detail"] = (
                    "quality receipt path not found"
                    if not path.exists() else "quality receipt path is not a file")
                candidates.append({
                    "path": path, "source_id": source_id, "mode": "missing_receipt",
                    "target": target, "display_root": path.parent,
                })
                continue
            candidates.append({
                "path": path, "source_id": source_id, "mode": "strict",
                "target": target, "display_root": path.parent,
            })
            continue
        if not path.exists():
            meta["status"] = "MISSING"
            meta["detail"] = (
                "quality receipt root not found" if not target["optional"]
                else "optional quality evidence root not found")
            continue
        if path.is_file():
            candidates.append({
                "path": path, "source_id": source_id, "mode": target["mode"],
                "target": target, "display_root": path.parent,
            })
            continue
        if not path.is_dir():
            meta["status"] = "ERROR"
            meta["detail"] = "quality receipt root is not a directory"
            continue
        name_filter = target.get("name_filter")
        if name_filter is not None:
            files = list(_iter_json_files(
                path, recursive=True, max_depth=4, max_files=250,
                name_filter=name_filter))
        elif target["mode"] == "schema_filter":
            files = list(_iter_json_files(
                path, recursive=True, max_depth=4, max_files=80))
        else:
            files = list(_iter_json_files(
                path, recursive=True, max_depth=4, max_files=250))
        for file_path in files:
            candidates.append({
                "path": file_path, "source_id": source_id, "mode": target["mode"],
                "target": target, "display_root": path,
            })
        if not files:
            meta["status"] = "OK"
            meta["detail"] = "0 JSON files scanned"

    valid_receipts: list[dict[str, Any]] = []
    invalid_receipts: list[dict[str, Any]] = []
    for candidate in sorted(
            candidates, key=lambda item: (item["source_id"], str(item["path"]))):
        path = Path(candidate["path"])
        source_id = candidate["source_id"]
        display_root = candidate.get("display_root")
        if candidate["mode"] == "missing_receipt":
            display = _quality_display_path(path, display_root, repo_root, workspace)
            invalid_receipts.append(_invalid_quality_record(
                display_path=display, source_path=path, source_id=source_id,
                errors=["quality receipt path not found"]))
            stats[source_id]["invalid"] += 1
            stats[source_id]["errors"] += 1
            continue
        stats[source_id]["scanned"] += 1
        display = _quality_display_path(path, display_root, repo_root, workspace)
        try:
            size = path.stat().st_size
        except OSError as exc:
            stats[source_id]["invalid"] += 1
            stats[source_id]["errors"] += 1
            invalid_receipts.append(_invalid_quality_record(
                display_path=display, source_path=path, source_id=source_id,
                errors=[f"unreadable file: {type(exc).__name__}: {exc}"]))
            continue
        if size > 2_000_000:
            stats[source_id]["invalid"] += 1
            stats[source_id]["errors"] += 1
            invalid_receipts.append(_invalid_quality_record(
                display_path=display, source_path=path, source_id=source_id,
                errors=[f"file exceeds 2000000 byte bound ({size} bytes)"]))
            continue
        try:
            data = _load_json(path)
        except (OSError, ValueError) as exc:
            stats[source_id]["invalid"] += 1
            stats[source_id]["errors"] += 1
            invalid_receipts.append(_invalid_quality_record(
                display_path=display, source_path=path, source_id=source_id,
                errors=[f"invalid JSON: {type(exc).__name__}: {exc}"]))
            continue
        if candidate["mode"] == "schema_filter" and not (
                isinstance(data, dict) and data.get("schema") == QUALITY_SCHEMA):
            stats[source_id]["skipped"] += 1
            continue
        errors = validate_quality_receipt(data)
        if errors:
            stats[source_id]["invalid"] += 1
            invalid_receipts.append(_invalid_quality_record(
                display_path=display, source_path=path, source_id=source_id,
                errors=errors, data=data))
            continue
        stats[source_id]["valid"] += 1
        valid_receipts.append(_normalize_quality_receipt(
            data, display_path=display, source_path=path, source_id=source_id))

    for target in targets:
        source_id = target["id"]
        meta = source_meta[source_id]
        if meta["status"] in ("MISSING", "ERROR"):
            sources.append(meta)
            continue
        counts = stats[source_id]
        details = [
            f"{counts['scanned']} JSON file(s) scanned",
            f"{counts['valid']} valid",
            f"{counts['invalid']} invalid",
        ]
        if counts["skipped"]:
            details.append(f"{counts['skipped']} non-quality skipped")
        meta["detail"] = ", ".join(details)
        if counts["invalid"] or counts["errors"]:
            meta["status"] = "PARTIAL" if counts["scanned"] else "ERROR"
        else:
            meta["status"] = "OK"
        sources.append(meta)

    def matches_valid_project(record: dict[str, Any]) -> bool:
        if project_filter == "all":
            return True
        return record["project_normalized"] in (project_filter, "ALL")

    def matches_invalid_project(record: dict[str, Any]) -> bool:
        if project_filter == "all":
            return True
        project = record.get("project")
        if not project:
            return True
        return _quality_project_name(str(project)) in (project_filter, "ALL")

    filtered_valid = sorted(
        (record for record in valid_receipts if matches_valid_project(record)),
        key=lambda record: (
            PROJECT_ORDER.get(record["project_normalized"], 99),
            record["task_id"], record["candidate_sha"] or "", record["path"]))
    filtered_invalid = sorted(
        (record for record in invalid_receipts if matches_invalid_project(record)),
        key=lambda record: (
            record.get("project") or "", record.get("task_id") or "", record["path"]))
    total_valid_before_filter = len(valid_receipts)

    if filtered_valid:
        quality_status = "OK" if not filtered_invalid else "PARTIAL"
    elif filtered_invalid:
        quality_status = "INVALID"
    else:
        quality_status = "NOT_RUN"

    cards = _build_quality_cards(filtered_valid)
    verdicts = _aggregate_quality_verdicts(filtered_valid)
    aggregates = {
        "status": "NOT_RUN" if not filtered_valid else "OK",
        "receipt_count": len(filtered_valid),
        "cards": cards,
        "cards_by_id": {card["id"]: card for card in cards},
        "metrics": _build_quality_metric_aggregates(filtered_valid),
        "quality_verdict": verdicts["quality_verdict"],
        "resource_verdict": verdicts["resource_verdict"],
        "verdict": verdicts["verdict"],
        "quality_verdict_counts": verdicts["quality_verdict_counts"],
        "resource_verdict_counts": verdicts["resource_verdict_counts"],
        "verdict_counts": verdicts["verdict_counts"],
        "critical_gate_failures": _aggregate_critical_failures(filtered_valid),
        "note": (
            "Quality and resource verdicts are reported separately; resource metrics "
            "(tokens/cost/duration/LOC) are secondary and never drive quality verdicts."),
    }
    if filtered_valid:
        note = (
            "Quality values derive from valid alpha-wiki.engineering-quality.v1 receipts only; "
            "resource metrics are secondary and do not drive quality verdicts.")
        if filtered_invalid:
            note += (
                f" {len(filtered_invalid)} invalid receipt(s) marked INVALID and "
                "excluded from aggregates.")
    elif filtered_invalid:
        note = (
            f"No valid quality receipts for this selection; {len(filtered_invalid)} invalid "
            "receipt(s) marked INVALID and excluded from aggregates. Values are "
            "NOT_RUN/UNKNOWN, not fabricated.")
    elif total_valid_before_filter > 0:
        note = (
            f"No quality receipts for project {project_filter}; {total_valid_before_filter} "
            "receipt(s) exist for other projects. Values are NOT_RUN/UNKNOWN.")
    else:
        note = (
            "No valid engineering-quality receipts found; values are NOT_RUN/UNKNOWN with "
            "source status shown, never fabricated data.")
    return {
        "status": quality_status,
        "project_filter": project_filter,
        "sources": sorted(
            sources, key=lambda source: (source.get("id", ""), source.get("path", ""))),
        "receipts": filtered_valid + filtered_invalid,
        "valid_receipt_count": len(filtered_valid),
        "invalid_receipt_count": len(filtered_invalid),
        "aggregates": aggregates,
        "note": note,
    }


# ---------------------------------------------------------------------------
# Overview / build_dashboard
# ---------------------------------------------------------------------------


def _project_tasks_summary(tasks: dict[str, Any], project: str) -> dict[str, Any]:
    if project == "X2B":
        xplan = tasks.get("xplan", {})
        if xplan.get("status") == "OK":
            counts = xplan.get("state_counts", {})
            return {
                "status": "OK_SNAPSHOT",
                "source": xplan.get("path"),
                "total": len(xplan.get("tasks", [])),
                "done": counts.get("Done", 0),
                "in_progress": counts.get("In Progress", 0),
                "todo": counts.get("Todo", 0) + counts.get("Backlog", 0),
                "blocked": 0,
                "raw_states": counts,
            }
        return {"status": UNKNOWN, "source": xplan.get("path")}
    if project == "Alpha-Wiki":
        backlog = tasks.get("backlog", {})
        if backlog.get("status") == "OK":
            items = backlog.get("tasks", [])
            states = [task.get("state") for task in items]
            return {
                "status": "OK_BACKLOG",
                "source": backlog.get("path"),
                "total": len(items),
                "done": states.count("DONE"),
                "in_progress": states.count("IN_PROGRESS"),
                "todo": 0,
                "blocked": states.count("BLOCKED"),
                "not_run": states.count("NOT_RUN"),
                "ready_for_review": states.count("READY_FOR_REVIEW"),
                "open": states.count("OPEN"),
                "other": states.count("OTHER"),
            }
        return {"status": UNKNOWN, "source": backlog.get("path")}
    return {
        "status": UNKNOWN,
        "source": "no project-level task source (X-Plan/backlog) available",
    }


def _project_code_summary(repos: list[dict[str, Any]]) -> dict[str, Any]:
    ok_repos = [repo for repo in repos if repo.get("status") == "OK"]
    if not ok_repos:
        return {
            "status": UNKNOWN if not repos else "UNAVAILABLE",
            "repos": len(repos),
            "repos_available": 0,
            "dirty_repos": UNKNOWN,
            "loc_added": UNKNOWN,
            "loc_deleted": UNKNOWN,
            "recent_commits": 0,
            "recent_commit_shas": [],
        }
    loc_added = sum(r["loc_added"] for r in ok_repos if isinstance(r.get("loc_added"), int))
    loc_deleted = sum(r["loc_deleted"] for r in ok_repos if isinstance(r.get("loc_deleted"), int))
    shas = sorted({
        commit.get("sha")
        for repo in ok_repos
        for commit in repo.get("recent_commits", [])
        if commit.get("sha")
    })
    return {
        "status": "OK",
        "repos": len(repos),
        "repos_available": len(ok_repos),
        "dirty_repos": sum(1 for r in ok_repos if r.get("dirty") is True),
        "loc_added": loc_added,
        "loc_deleted": loc_deleted,
        "recent_commits": len(shas),
        "recent_commit_shas": shas,
    }


def build_dashboard(
    *,
    project: str = "all",
    repo_root: Path | str = ".",
    evidence_root: Path | str | None = None,
    opencode_db: Path | str | None = None,
    repo_specs: list[dict[str, Any]] | None = None,
    workspace_override: Path | str | None = None,
    quality_root: Path | str | list[Path | str] | None = None,
    quality_receipt: Path | str | list[Path | str] | None = None,
) -> dict[str, Any]:
    if project not in PROJECT_CHOICES:
        raise ValueError(f"unsupported project {project!r}")
    project_filter = project
    root = Path(repo_root)

    if workspace_override is not None:
        workspace = Path(workspace_override)
        explicit_evidence = Path(evidence_root) if evidence_root is not None else workspace
        explicit_scan = evidence_root is not None
    elif evidence_root is not None:
        explicit_evidence = Path(evidence_root)
        workspace = explicit_evidence
        explicit_scan = True
    else:
        explicit_evidence = None
        explicit_scan = False
        workspace = None  # resolved after reading EVIDENCE_INDEX

    sources: list[dict[str, Any]] = []

    index_path = root / "docs" / "operations" / "EVIDENCE_INDEX.json"
    index_data: dict[str, Any] | None = None
    if index_path.is_file():
        try:
            loaded = _load_json(index_path)
            if isinstance(loaded, dict):
                index_data = loaded
            sources.append({
                "id": "evidence_index", "kind": "docs",
                "path": str(index_path), "status": "OK" if isinstance(loaded, dict) else "ERROR",
                "detail": f"{len(loaded.get('entries', [])) if isinstance(loaded, dict) else 0} entries",
            })
        except Exception as exc:
            sources.append({
                "id": "evidence_index", "kind": "docs",
                "path": str(index_path), "status": "ERROR",
                "detail": f"{type(exc).__name__}: {exc}",
            })
    else:
        sources.append({
            "id": "evidence_index", "kind": "docs",
            "path": str(index_path), "status": "MISSING",
            "detail": "evidence index not found",
        })

    if workspace is None:
        temp_root = None
        if isinstance(index_data, dict) and isinstance(index_data.get("temp_root"), str):
            temp_root = Path(index_data["temp_root"])
        if temp_root and (temp_root / DEFAULT_WORKSPACE_NAME).is_dir():
            workspace = temp_root / DEFAULT_WORKSPACE_NAME
        elif (Path("/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode")
              / DEFAULT_WORKSPACE_NAME).is_dir():
            workspace = Path("/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode") / DEFAULT_WORKSPACE_NAME
        elif temp_root:
            workspace = temp_root / DEFAULT_WORKSPACE_NAME
        else:
            workspace = Path("/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode") / DEFAULT_WORKSPACE_NAME
    workspace = Path(workspace)

    if opencode_db is None:
        opencode_path = Path.home() / ".local" / "share" / "opencode" / "opencode.db"
    else:
        opencode_path = Path(opencode_db)

    tasks_data = collect_tasks(root, workspace)
    sources.extend(tasks_data["sources"])

    if repo_specs is None:
        specs = discover_repo_specs(root, workspace)
    else:
        specs = repo_specs
    code_data, _ = collect_git_activity(specs, project_filter)
    sources.append(code_data.pop("source"))

    agents_data = collect_agents(opencode_path, project_filter)
    sources.append(agents_data["source"])
    sources.extend([
        {"id": "opencode_live_api", "kind": "api", "path": "", "status": UNKNOWN,
         "detail": "live OpenCode API not queried; local read-only snapshot only"},
        {"id": "factory_harness_api", "kind": "api", "path": "", "status": UNKNOWN,
         "detail": "live Agent Factory/Harness API not queried (runtime EX-02 per docs)"},
        {"id": "itsplan_api", "kind": "api", "path": "", "status": UNKNOWN,
         "detail": "ITSPlan API not queried (documented BLOCKED_AUTH EX-01); snapshot only"},
        {"id": "temporal_cloud", "kind": "api", "path": "", "status": UNKNOWN,
         "detail": "Temporal Cloud not queried; no live worker/task-queue state"},
    ])

    blocker_result = collect_blockers(
        root, workspace, explicit_evidence if explicit_scan else None,
        tasks_data["gate_exceptions"], index_data)
    sources.extend(blocker_result["sources"])
    blockers = [
        blocker for blocker in blocker_result["blockers"]
        if blocker_matches_project(blocker, project_filter)
    ]

    ci_cd_data = collect_ci_cd(root, workspace, index_data, project_filter)
    sources.extend(ci_cd_data.pop("sources"))
    sources.extend([
        {"id": "railway_deployments_live", "kind": "api", "path": "", "status": UNKNOWN,
         "detail": "live Railway deployment status not queried (documented trial expired EX-02)"},
        {"id": "gitlab_github_api", "kind": "api", "path": "", "status": UNKNOWN,
         "detail": "live GitLab/GitHub project/pipeline APIs not queried"},
    ])

    benchmark_data = collect_benchmark(root, workspace, tasks_data["backlog"]["tasks"])
    sources.extend(benchmark_data["sources"])

    quality_data = collect_quality(
        root, workspace, project_filter,
        quality_roots=quality_root,
        quality_receipts=quality_receipt,
    )
    sources.extend(quality_data["sources"])

    timeline = build_timeline(
        code_data, tasks_data, ci_cd_data, blocker_result, workspace, project_filter)

    # filter tasks / programs / milestones for selected project
    tasks_section = {
        "xplan": tasks_data["xplan"],
        "backlog": tasks_data["backlog"],
        "gates": tasks_data["gates"],
        "criteria": tasks_data["criteria"],
        "milestones": [
            m for m in tasks_data["milestones"]
            if project_filter == "all" or m["project"] in (project_filter, "ALL")
        ],
        "roadmap": tasks_data["roadmap"],
    }
    if project_filter != "all":
        xplan_ok = tasks_data["xplan"].get("status") == "OK"
        if project_filter != "X2B":
            tasks_section["xplan"] = {
                **tasks_data["xplan"],
                "tasks": [],
                "state_counts": {},
                "note": f"X-Plan snapshot is X2B-scoped; not shown for {project_filter}",
            }
            if not xplan_ok:
                tasks_section["xplan"]["status"] = UNKNOWN
        tasks_section["backlog"] = {
            **tasks_data["backlog"],
            "tasks": [
                t for t in tasks_data["backlog"]["tasks"]
                if t["project"] == project_filter
            ],
            "programs": [
                p for p in tasks_data["backlog"]["programs"]
                if p["project"] in (project_filter, "ALL")
            ],
        }

    # project overview cards
    project_cards: dict[str, Any] = {}
    selected_projects = list(PROJECTS) if project_filter == "all" else [project_filter]
    for name in selected_projects:
        project_repos = [r for r in code_data["repositories"] if r["project"] == name]
        project_tasks = _project_tasks_summary(tasks_section, name)
        agent_totals = agents_data.get("totals", {}).get(name)
        if agents_data.get("status") != "OK":
            agent_summary = {
                "status": UNKNOWN,
                "sessions": UNKNOWN,
                "running_sessions": UNKNOWN,
                "running_jobs": UNKNOWN,
                "tokens_input": UNKNOWN,
                "tokens_output": UNKNOWN,
                "cost": UNKNOWN,
            }
        else:
            totals = agent_totals or {
                "sessions": 0, "running_sessions": 0,
                "tokens_input": 0, "tokens_output": 0, "cost": 0.0,
            }
            running_jobs = sum(
                1 for job in agents_data.get("active_jobs", []) if job.get("project") == name)
            agent_summary = {
                "status": "OK",
                "sessions": totals.get("sessions", 0),
                "running_sessions": totals.get("running_sessions", 0),
                "running_jobs": running_jobs,
                "tokens_input": totals.get("tokens_input", 0),
                "tokens_output": totals.get("tokens_output", 0),
                "cost": totals.get("cost", UNKNOWN),
            }
        project_blockers = [
            b for b in blockers if blocker_matches_project(b, name)
        ] if project_filter == "all" else blockers
        project_pipelines = [
            p for p in ci_cd_data.get("pipelines", [])
            if name in (p.get("projects") or [p.get("project", "ALL")])
            or "ALL" in (p.get("projects") or [])
        ]
        project_deployments = [
            d for d in ci_cd_data.get("deployments", [])
            if name in (d.get("projects") or []) or "ALL" in (d.get("projects") or [])
        ]
        latest_pipeline_status = (
            project_pipelines[0].get("status") if project_pipelines else UNKNOWN)
        project_cards[name] = {
            "project": name,
            "tasks": project_tasks,
            "agents": agent_summary,
            "code": _project_code_summary(project_repos),
            "ci_cd": {
                "pipelines": len(project_pipelines),
                "latest_pipeline_status": latest_pipeline_status,
                "deployments": len(project_deployments) if project_deployments else UNKNOWN,
                "deployments_status": "EVIDENCE_SNAPSHOT" if project_deployments else UNKNOWN,
                "live_status": UNKNOWN,
            },
            "blockers": len(project_blockers),
        }

    # ensure sources deterministic and deduplicated by id (last detail wins is not
    # desired; keep all entries sorted, dedupe exact duplicate ids by first)
    sorted_sources = sorted(sources, key=lambda s: (s.get("id", ""), s.get("path", "")))
    deduped_sources: list[dict[str, Any]] = []
    seen_source_ids: set[str] = set()
    for source in sorted_sources:
        key = source.get("id", "")
        if key in seen_source_ids:
            continue
        seen_source_ids.add(key)
        deduped_sources.append(source)

    return {
        "schema": SCHEMA,
        "project_filter": project_filter,
        "quality": quality_data,
        "projects": project_cards,
        "agents": agents_data,
        "tasks": tasks_section,
        "code": code_data,
        "ci_cd": ci_cd_data,
        "blockers": blockers,
        "timeline": timeline,
        "benchmark": benchmark_data,
        "sources": deduped_sources,
    }


def render_json(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


# ---------------------------------------------------------------------------
# Human renderer
# ---------------------------------------------------------------------------


def _table(headers: list[str], rows: list[list[Any]], max_widths: list[int] | None = None) -> list[str]:
    if not rows:
        return ["  (none)"]
    str_rows = [[("" if cell is None else str(cell)) for cell in row] for row in rows]
    widths = [len(h) for h in headers]
    for row in str_rows:
        for idx, cell in enumerate(row):
            if idx < len(widths):
                widths[idx] = min(
                    max_widths[idx] if max_widths else 120,
                    max(widths[idx], len(cell)))
    def fmt(row: list[str]) -> str:
        cells = []
        for idx, width in enumerate(widths):
            value = row[idx] if idx < len(row) else ""
            if len(value) > width:
                value = value[: max(0, width - 1)] + "…"
            cells.append(value.ljust(width))
        return "  " + " | ".join(cells).rstrip()
    lines = [fmt(headers), "  " + "-+-".join("-" * w for w in widths)]
    lines.extend(fmt(row) for row in str_rows)
    return lines


def _quality_source_summary(quality: dict[str, Any]) -> str:
    entries = []
    for source in quality.get("sources", []):
        entries.append(
            f"{source.get('id', 'source')}={source.get('status', UNKNOWN)}"
            f" ({_truncate(source.get('detail', ''), 60)})")
    return "; ".join(entries) if entries else "no quality sources configured"


def _render_quality_section(data: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    quality = data.get("quality", {})
    aggregates = quality.get("aggregates", {})
    lines.append("Engineering Quality Overview")
    lines.append(
        f"  status: {quality.get('status', UNKNOWN)} | "
        f"source: {_quality_source_summary(quality)} | "
        f"valid receipts: {quality.get('valid_receipt_count', 0)} | "
        f"invalid: {quality.get('invalid_receipt_count', 0)}")
    lines.append(
        f"  quality verdict: {aggregates.get('quality_verdict', UNKNOWN)} | "
        f"resource verdict (secondary): {aggregates.get('resource_verdict', UNKNOWN)} | "
        f"verdict: {aggregates.get('verdict', UNKNOWN)}")
    note = quality.get("note") or aggregates.get("note")
    if note:
        lines.append(f"  note: {_truncate(note, 160)}")
    cards = aggregates.get("cards", [])
    card_rows = [
        [
            card.get("label", card.get("id", "")),
            card.get("status", UNKNOWN),
            card.get("display", card.get("value", UNKNOWN)),
            card.get("primary_metric", ""),
            ",".join(card.get("related_metrics", [])),
        ]
        for card in cards
    ]
    lines.extend(_table(
        ["Quality card", "Status", "Value", "Primary", "Related"],
        card_rows, [24, 16, 18, 7, 16]))
    failures = aggregates.get("critical_gate_failures", [])
    if failures:
        lines.append("  Critical gate failures (reject regardless of score):")
        failure_rows = [
            [
                item.get("project", ""), item.get("task_id", ""),
                item.get("receipt_id", ""), item.get("gate", ""),
                item.get("status", ""), _truncate(item.get("evidence") or "", 54),
            ]
            for item in failures[:20]
        ]
        lines.extend(_table(
            ["Project", "Task", "Receipt", "Gate", "Status", "Evidence"],
            failure_rows, [10, 12, 18, 34, 8, 56]))
        if len(failures) > 20:
            lines.append(f"  ... {len(failures) - 20} more critical gate failures in --json")
    else:
        lines.append("  Critical gate failures: none")

    receipts = quality.get("receipts", [])
    valid_receipts = [receipt for receipt in receipts if receipt.get("valid")]
    invalid_receipts = [receipt for receipt in receipts if not receipt.get("valid")]
    if not valid_receipts and not invalid_receipts:
        lines.append(
            "  Receipts: NOT_RUN/UNKNOWN — no quality receipt files found for this selection.")
    for record in invalid_receipts[:10]:
        lines.append(
            f"  INVALID receipt: {record.get('path', UNKNOWN)} — "
            f"{_truncate(record.get('reason', 'invalid receipt'), 140)}")
    if len(invalid_receipts) > 10:
        lines.append(f"  ... {len(invalid_receipts) - 10} more invalid receipts in --json")
    for receipt in valid_receipts[:5]:
        lines.append(
            f"  Receipt {receipt.get('id', '')} — task={receipt.get('task_id', UNKNOWN)} "
            f"project={receipt.get('project', UNKNOWN)}")
        lines.append(
            f"    source_sha={receipt.get('source_sha', UNKNOWN)} | "
            f"candidate_sha={receipt.get('candidate_sha') or UNKNOWN} | "
            f"sessions={', '.join(receipt.get('session_ids', [])) or UNKNOWN}")
        reviewer = receipt.get("reviewer") or {}
        reviewer_text = (
            f"{reviewer.get('id', UNKNOWN)} "
            f"(independent={reviewer.get('independent', UNKNOWN)}, "
            f"blind={reviewer.get('blind', UNKNOWN)})"
            if reviewer else UNKNOWN)
        evidence_refs = [
            item.get("reference", "")
            for item in receipt.get("evidence", [])
            if isinstance(item, dict) and item.get("reference")
        ]
        lines.append(
            f"    reviewer={reviewer_text} | "
            f"evidence={_truncate('; '.join(evidence_refs) or UNKNOWN, 120)}")
        lines.append(
            f"    quality_verdict={receipt.get('quality_verdict', UNKNOWN)} | "
            f"resource_verdict={receipt.get('resource_verdict', UNKNOWN)} (secondary) | "
            f"verdict={receipt.get('verdict', UNKNOWN)} | "
            f"critical_failure={receipt.get('critical_failure', False)}")
        receipt_failures = receipt.get("critical_gate_failures", [])
        if receipt_failures:
            lines.append(
                "    critical gate failures: " + ", ".join(
                    f"{item.get('gate')}={item.get('status')}"
                    for item in receipt_failures))
        else:
            lines.append("    critical gate failures: none")
        metric_rows = []
        metrics = receipt.get("metrics", {})
        for qid in QUALITY_METRIC_IDS:
            metric = metrics.get(qid, {})
            value = metric.get("value")
            value_text = (
                _format_quality_value(value, metric.get("unit"))
                if value is not None else metric.get("status", UNKNOWN))
            evidence_text = "; ".join(metric.get("evidence", []))
            if metric.get("rationale"):
                evidence_text = (
                    (evidence_text + " | " if evidence_text else "")
                    + str(metric["rationale"]))
            metric_rows.append([
                qid, metric.get("name", QUALITY_METRIC_NAMES.get(qid, "")),
                metric.get("status", UNKNOWN), _truncate(value_text, 24),
                _truncate(evidence_text or "—", 60),
            ])
        lines.extend(_table(
            ["Metric", "Name", "Status", "Value", "Evidence / rationale"],
            metric_rows, [6, 24, 16, 24, 62]))
    if len(valid_receipts) > 5:
        lines.append(
            f"  ... {len(valid_receipts) - 5} more valid receipts "
            "(with Q01-Q15 detail) in --json")
    lines.append("")
    return lines


def render_human(data: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("Engineering Control Center — local read-only dashboard")
    lines.append(f"Project filter: {data['project_filter']}")
    lines.append("")
    lines.extend(_render_quality_section(data))
    lines.append("Sources")
    source_rows = []
    for source in data.get("sources", []):
        source_rows.append([
            source.get("id", ""), source.get("status", ""),
            _truncate(source.get("path", ""), 58),
            _truncate(source.get("detail", ""), 64),
        ])
    lines.extend(_table(["Source", "Status", "Path", "Detail"], source_rows, [24, 10, 60, 68]))
    lines.append("")

    lines.append("Overview — activity/resources (secondary)")
    overview_rows = []
    for name, card in sorted(data.get("projects", {}).items()):
        tasks = card.get("tasks", {})
        if tasks.get("status") in ("OK_SNAPSHOT", "OK_BACKLOG"):
            task_text = f"{tasks.get('done', 0)}/{tasks.get('total', 0)} done, {tasks.get('blocked', 0)} blocked"
        else:
            task_text = UNKNOWN
        agents = card.get("agents", {})
        agent_text = (
            f"{agents.get('running_sessions', UNKNOWN)} run, {agents.get('sessions', UNKNOWN)} total"
            if agents.get("status") == "OK" else UNKNOWN
        )
        code = card.get("code", {})
        loc_text = (
            f"+{code.get('loc_added')}/-{code.get('loc_deleted')}"
            if code.get("status") == "OK" else UNKNOWN
        )
        ci = card.get("ci_cd", {})
        ci_text = (
            f"{ci.get('pipelines')} pipe(s), latest {ci.get('latest_pipeline_status')}"
            if ci.get("pipelines") else UNKNOWN
        )
        deploy_text = (
            f"{ci.get('deployments')} evidence" if isinstance(ci.get("deployments"), int)
            else UNKNOWN
        )
        cost = agents.get("cost", UNKNOWN)
        cost_text = f"{cost:.4f}" if isinstance(cost, (int, float)) else UNKNOWN
        if isinstance(cost, (int, float)) and cost == 0:
            cost_text = "0.0000*"
        overview_rows.append([
            name, task_text, agent_text,
            f"{code.get('dirty_repos', UNKNOWN)}/{code.get('repos', UNKNOWN)} dirty",
            loc_text,
            code.get("recent_commits", UNKNOWN),
            card.get("blockers", UNKNOWN),
            ci_text, deploy_text, cost_text,
        ])
    lines.extend(_table([
        "Project", "Tasks", "Agents", "Repos", "LOC", "Commits",
        "Blockers", "CI/CD", "Deploy", "Cost",
    ], overview_rows, [11, 26, 22, 13, 15, 7, 8, 32, 18, 10]))
    lines.append("  * cost is the stored local OpenCode session.cost sum; 0 may mean provider cost was not recorded.")
    lines.append("")

    lines.append("Active Agents / Sessions")
    agents = data.get("agents", {})
    source = agents.get("source", {})
    lines.append(
        f"  source: {source.get('status', UNKNOWN)} ({source.get('path', '')}) | "
        f"live API: {agents.get('live_api', UNKNOWN)} | rows shown: "
        f"{agents.get('session_rows_shown', len(agents.get('sessions', [])))}/"
        f"{agents.get('session_rows_available', UNKNOWN)}")
    if agents.get("status") != "OK":
        lines.append(f"  {UNKNOWN} — {source.get('detail', 'local OpenCode source unavailable')}")
    else:
        job_rows = []
        for job in agents.get("active_jobs", [])[:12]:
            job_rows.append([
                job.get("project", UNKNOWN), job.get("kind", UNKNOWN),
                job.get("id", ""), job.get("child_session_id") or job.get("session_id") or "",
                _truncate(job.get("title", ""), 58), job.get("updated_at", ""),
            ])
        if job_rows:
            lines.extend(_table(
                ["Project", "Job kind", "Job", "Session", "Description", "Updated UTC"],
                job_rows, [10, 9, 24, 28, 60, 20]))
        else:
            lines.append("  (no running jobs recorded in local OpenCode snapshot)")
        session_rows = []
        for session in agents.get("sessions", [])[:15]:
            session_rows.append([
                session.get("project", UNKNOWN), session.get("status", ""),
                session.get("id", ""), session.get("parent_id") or "",
                session.get("agent", ""), _truncate(session.get("model", ""), 34),
                session.get("updated_at", ""),
                f"{session.get('tokens', {}).get('input', 0)}/{session.get('tokens', {}).get('output', 0)}",
                _truncate(session.get("title", ""), 52),
            ])
        lines.extend(_table(
            ["Project", "Status", "Session", "Parent", "Agent", "Model", "Updated UTC", "Tok in/out", "Title"],
            session_rows, [10, 8, 28, 28, 8, 34, 20, 18, 54]))
        if len(agents.get("sessions", [])) > 15:
            lines.append(f"  ... {len(agents['sessions']) - 15} more sessions in --json")
    lines.append("")

    lines.append("Tasks / Milestones / Roadmap / Gates")
    tasks = data.get("tasks", {})
    xplan = tasks.get("xplan", {})
    if xplan.get("note"):
        lines.append(f"  X-Plan snapshot: not shown — {xplan.get('note')}")
    elif xplan.get("status") == "OK":
        counts = xplan.get("state_counts", {})
        summary = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
        lines.append(
            f"  X-Plan snapshot: OK — {len(xplan.get('tasks', []))} tasks ({summary}); "
            f"latest task update {xplan.get('latest_updated_at', UNKNOWN)}")
        active = [
            t for t in xplan.get("tasks", [])
            if str(t.get("state", "")).lower() != "done"
        ]
        if active:
            active_rows = [
                [t.get("identifier", ""), t.get("state", ""),
                 t.get("assignee", UNKNOWN), _truncate(t.get("title", ""), 80)]
                for t in active[:10]
            ]
            lines.extend(_table(["X-Plan task", "State", "Assignee", "Title"], active_rows, [12, 14, 12, 82]))
            if len(active) > 10:
                lines.append(f"  ... {len(active) - 10} more active tasks in --json")
    else:
        lines.append(f"  X-Plan snapshot: {UNKNOWN} ({xplan.get('path', '')})")

    backlog = tasks.get("backlog", {})
    if backlog.get("status") == "OK":
        track_tasks: dict[str, list[dict[str, Any]]] = {}
        for task in backlog.get("tasks", []):
            track_tasks.setdefault(task.get("track") or "Backlog", []).append(task)
        if backlog.get("tasks"):
            lines.append(
                f"  Backlog: OK — {len(backlog.get('tasks', []))} tasks, "
                f"{len(backlog.get('programs', []))} product programs")
            for track in sorted(track_tasks):
                items = track_tasks[track]
                states: dict[str, int] = {}
                for item in items:
                    states[item.get("state", UNKNOWN)] = states.get(item.get("state", UNKNOWN), 0) + 1
                state_text = ", ".join(f"{k}={v}" for k, v in sorted(states.items()))
                lines.append(f"    {track}: {state_text}")
        else:
            lines.append(
                f"  Backlog: OK — no backlog task rows for this project filter "
                f"({len(backlog.get('programs', []))} product programs)")
    else:
        lines.append(f"  Backlog: {UNKNOWN} ({backlog.get('path', '')})")

    milestones = tasks.get("milestones", [])
    if milestones:
        milestone_rows = []
        for milestone in milestones[:12]:
            counts = milestone.get("counts")
            detail = (
                ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
                if isinstance(counts, dict) else _truncate(
                    milestone.get("next_action") or milestone.get("objective") or "", 52))
            milestone_rows.append([
                milestone.get("project", ""), milestone.get("id", ""),
                milestone.get("status", ""), detail,
            ])
        lines.extend(_table(["Project", "Milestone", "Status", "Counts / next action"], milestone_rows, [10, 34, 16, 68]))

    gates = tasks.get("gates", [])
    if gates:
        gate_rows = [
            [g.get("gate_id", ""), g.get("name", ""), g.get("state", ""),
             _truncate(g.get("evidence", ""), 68)]
            for g in gates
        ]
        lines.extend(_table(["Gate", "Name", "State", "Evidence"], gate_rows, [5, 38, 18, 70]))
    else:
        lines.append(f"  Gates G01-G15: {UNKNOWN}")
    lines.append("")

    lines.append("Code Activity & CI/CD")
    repo_rows = []
    for repo in data.get("code", {}).get("repositories", []):
        repo_rows.append([
            repo.get("project", ""), repo.get("name", ""), repo.get("status", ""),
            repo.get("branch", UNKNOWN), repo.get("head_short", UNKNOWN),
            "yes" if repo.get("dirty") is True else ("no" if repo.get("dirty") is False else UNKNOWN),
            f"+{repo.get('loc_added', UNKNOWN)}/-{repo.get('loc_deleted', UNKNOWN)}",
            f"{repo.get('untracked', UNKNOWN)}u/{repo.get('modified', UNKNOWN)}m/{repo.get('staged', UNKNOWN)}s",
            _truncate(repo.get("path", ""), 58),
        ])
    if repo_rows:
        lines.extend(_table(
            ["Project", "Repo/worktree", "Status", "Branch", "HEAD", "Dirty", "LOC", "Files", "Path"],
            repo_rows, [10, 30, 9, 28, 8, 5, 16, 13, 58]))
    else:
        lines.append(f"  Repositories: {UNKNOWN} (none configured/available)")
    ci = data.get("ci_cd", {})
    lines.append(
        f"  CI/CD status: {ci.get('status', UNKNOWN)} | live: {ci.get('live_status', UNKNOWN)} | "
        f"deployments: {ci.get('deployments_status', UNKNOWN)}")
    pipeline_rows = []
    for pipeline in ci.get("pipelines", []):
        pipeline_rows.append([
            pipeline.get("project", ""), pipeline.get("pipeline_id", ""),
            pipeline.get("status", UNKNOWN), _truncate(pipeline.get("sha", ""), 14),
            _truncate(pipeline.get("ref", ""), 28), pipeline.get("mr") or "",
            pipeline.get("finished_at", UNKNOWN),
            _truncate(", ".join(pipeline.get("evidence", [])), 54),
        ])
    if pipeline_rows:
        lines.extend(_table(
            ["Project", "Pipeline", "Status", "SHA", "Ref", "MR", "Finished UTC", "Evidence"],
            pipeline_rows, [10, 12, 9, 14, 28, 5, 20, 54]))
    deployment_rows = []
    for deployment in ci.get("deployments", []):
        deployment_rows.append([
            deployment.get("project", ""), deployment.get("deployment_id", ""),
            deployment.get("name", ""), deployment.get("status", UNKNOWN),
            deployment.get("finished_at", UNKNOWN), _truncate(deployment.get("evidence", ""), 54),
        ])
    if deployment_rows:
        lines.extend(_table(
            ["Project", "Deploy job", "Name", "Status", "Finished UTC", "Evidence"],
            deployment_rows, [10, 12, 18, 10, 20, 54]))
    hold = ci.get("release_hold")
    if isinstance(hold, dict):
        lines.append(f"  Release hold snapshot: {hold.get('key')}={hold.get('value')} ({hold.get('evidence')})")
    elif hold == UNKNOWN:
        lines.append("  Release hold snapshot: UNKNOWN")
    lines.append("")

    lines.append("Release Blockers")
    blockers = data.get("blockers", [])
    if not blockers:
        lines.append("  (none aggregated from readable sources)")
    else:
        blocker_rows = []
        for blocker in blockers[:15]:
            blocker_rows.append([
                blocker.get("project", UNKNOWN), blocker.get("blocker_id", ""),
                blocker.get("exception_class", UNKNOWN),
                blocker.get("disposition", UNKNOWN),
                blocker.get("owner", UNKNOWN),
                _truncate(blocker.get("title", ""), 72),
                _truncate(blocker.get("next_action", ""), 58),
                _truncate("; ".join(blocker.get("evidence_refs", [])), 48),
            ])
        lines.extend(_table(
            ["Project", "ID", "Class", "Disposition", "Owner", "Blocker", "Next action", "Evidence"],
            blocker_rows, [10, 28, 6, 12, 8, 72, 58, 48]))
        if len(blockers) > 15:
            lines.append(f"  ... {len(blockers) - 15} more blockers in --json")
    lines.append("")

    lines.append("Activity / Evidence Timeline")
    timeline = data.get("timeline", {})
    if timeline.get("events"):
        timeline_rows = [
            [event.get("timestamp", ""), event.get("project", ""), event.get("kind", ""),
             _truncate(event.get("title", ""), 72), _truncate(event.get("evidence", ""), 58)]
            for event in timeline["events"][:15]
        ]
        lines.extend(_table(
            ["Timestamp UTC", "Project", "Kind", "Event", "Evidence"],
            timeline_rows, [20, 10, 17, 72, 58]))
        if timeline.get("total_count", 0) > 15:
            lines.append(f"  ... {timeline['total_count'] - 15} more events in --json")
    else:
        lines.append("  (no timestamped events from readable sources)")
    lines.append("")

    benchmark = data.get("benchmark", {})
    lines.append("Benchmark")
    lines.append(f"  status: {benchmark.get('status', UNKNOWN)} | receipts: {benchmark.get('receipt_count', 0)}")
    if benchmark.get("tasks"):
        task_text = ", ".join(
            f"{task.get('id')}={task.get('state', UNKNOWN)}" for task in benchmark["tasks"])
        lines.append(f"  backlog: {task_text}")
    if benchmark.get("receipts"):
        for receipt in benchmark["receipts"]:
            lines.append(
                f"  receipt: {receipt.get('path')} status={receipt.get('status')} "
                f"arms={len(receipt.get('arms', []))}")
    lines.append(
        f"  protocol: {benchmark.get('protocol_source')} "
        f"(protocol NOT RUN marker: {benchmark.get('protocol_says_not_run')})")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="operator_dashboard.py",
        description="Read-only local Engineering Control Center dashboard (stdlib only).",
    )
    parser.add_argument(
        "--project", choices=list(PROJECT_CHOICES), default="all",
        help="filter dashboard views to one project (default: all)")
    parser.add_argument(
        "--json", action="store_true", dest="as_json",
        help="emit deterministic machine-readable JSON")
    parser.add_argument(
        "--evidence-root", default=None,
        help="override the evidence workspace root (receipts/, xplan/, work/, snapshots)")
    parser.add_argument(
        "--watch", type=float, default=None, metavar="SECONDS",
        help="poll and redraw every N seconds (Ctrl-C to stop)")
    parser.add_argument(
        "--repo-root", default=None,
        help="repository root (default: checkout containing this script)")
    parser.add_argument(
        "--quality-root", action="append", default=None, metavar="DIR",
        help="quality receipt root directory (repeatable; default: docs/operations/quality "
             "plus optional benchmark quality evidence)")
    parser.add_argument(
        "--quality-receipt", action="append", default=None, metavar="PATH",
        help="explicit engineering-quality receipt JSON path (repeatable)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.watch is not None and args.watch <= 0:
        print("error: --watch requires a positive number of seconds", file=sys.stderr)
        return 2
    repo_root = (
        Path(args.repo_root) if args.repo_root
        else Path(__file__).resolve().parents[1]
    )
    evidence_root = Path(args.evidence_root) if args.evidence_root else None

    def once() -> str:
        data = build_dashboard(
            project=args.project,
            repo_root=repo_root,
            evidence_root=evidence_root,
            quality_root=args.quality_root,
            quality_receipt=args.quality_receipt,
        )
        return render_json(data) if args.as_json else render_human(data)

    try:
        if args.watch is None:
            sys.stdout.write(once())
            return 0
        while True:
            sys.stdout.write("\033[2J\033[H" if not args.as_json else "")
            sys.stdout.write(once())
            sys.stdout.flush()
            time.sleep(args.watch)
    except KeyboardInterrupt:
        return 0
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())
