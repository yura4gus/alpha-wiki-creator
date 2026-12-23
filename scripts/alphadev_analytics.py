#!/usr/bin/env python3
"""AlphaDev Analytics native telemetry normalized snapshot collector (A07.3).

Read-only, stdlib-only collector that normalizes existing local sources into
``alphadev-analytics.snapshot/v1`` (see contracts/alphadev-analytics.schema.json):

- OpenCode local SQLite DB (session_v2 source of truth; read-only ``mode=ro``)
- Codex local state SQLite DB + rollout JSONL/JSONL.zst (structured usage only)
- Local Git repositories/worktrees (read-only, no fetch/checkout)
- X-Plan verified local snapshots (or optional read-only ITSPlan CLI)
- X2B-69 benchmark evidence (oracle/review/comparison), A4 evidence bundle
- Engineering quality receipts (``alpha-wiki.engineering-quality.v1``)
- Optional read-only GitLab CLI for MR/pipeline metadata (GET only)

The collector never writes to any source, never prints secrets or session
content (titles/messages/reasoning are excluded), never fabricates zeros for
missing sources, and never treats unverified ``threads.tokens_used`` as usage.
No database, service, dependency, broker or network write is added.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "alphadev-analytics.snapshot/v1"
QUALITY_SCHEMA = "alpha-wiki.engineering-quality.v1"
BENCH_SCHEMA = "bench.x2b69-comparison/v1"

PROJECTS = ("Alpha-Wiki", "X2B", "4Prime", "AI-Infra")
PROJECT_ORDER = {name: idx for idx, name in enumerate(PROJECTS)}
PROJECT_CHOICES = ("all", "Alpha-Wiki", "X2B", "4Prime", "AI-Infra")
AGENT_ROLES = ("executor", "reviewer", "planner", "orchestrator", "subagent", "unknown")
TASK_CLASSES = (
    "Backend", "Financial", "Frontend", "Architecture", "Refactoring",
    "DevOps", "Code review", "Long-running", "UNCLASSIFIED",
)
UNKNOWN = "UNKNOWN"
DEFAULT_WORKSPACE_NAME = "post-v46-acceptance-20261223"
DEFAULT_BENCHMARK_NAME = "bench-x2b-69-20261223"
DEFAULT_X2B_CHECKOUT = Path("/Users/yuragus/Documents/GitLab/4prime")
DEFAULT_AI_INFRA_REPO = Path("/Users/yuragus/Documents/GitLab/ai-infra-market")
DEFAULT_ITSAPLAN = Path("/Users/yuragus/.local/bin/itsaplan-4prime")
DEFAULT_GLAB_CONFIG = Path.home() / ".config" / "glab-cli-x2b"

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

BENCH_TASK_CLASS: dict[str, dict[str, Any]] = {
    "X2B-69": {
        "primary": "DevOps",
        "secondary": ["Backend"],
        "source": "curated",
        "confidence": "HIGH",
    },
}
BENCH_CONTEXT_SYSTEMS = {
    "arm-a": "Native",
    "arm-b": "Alpha-Wiki+OpenFlowKit",
    "arm-c": "Alpha-Wiki+OpenFlowKit+SCIP",
}
GITLAB_LIVE_PROJECTS = (
    ("88226300", "X2B"),
    ("88405238", "4Prime"),
)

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
)
_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_SHA64_RE = re.compile(r"^[0-9a-f]{64}$")


# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------


def _sanitize(value: Any, limit: int = 240) -> str:
    text = re.sub(r"\s+", " ", str(value if value is not None else "")).strip()
    for pattern, replacement in _CREDENTIAL_PATTERNS:
        text = pattern.sub(replacement, text)
    if limit and len(text) > limit:
        text = text[: max(0, limit - 1)] + "…"
    return text


def _first_text(*values: Any) -> str | None:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
        if value is not None and not isinstance(value, (dict, list, bool)):
            text = str(value).strip()
            if text:
                return text
    return None


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


def _float_or_none(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if parsed != parsed or parsed in (float("inf"), float("-inf")):
        return None
    return parsed


def _parse_dt(value: Any) -> datetime | None:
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
    return parsed.astimezone(timezone.utc)


def _normalize_iso(value: Any) -> str | None:
    parsed = _parse_dt(value)
    if parsed is None:
        return None
    return parsed.strftime("%Y-%m-%dT%H:%M:%SZ")


def _epoch_to_iso(value: Any, *, unit: str = "ms") -> str | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if numeric <= 0:
        return None
    if unit == "ms":
        numeric /= 1000.0
    elif unit == "us":
        numeric /= 1_000_000.0
    try:
        return datetime.fromtimestamp(numeric, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None


def _now_utc(now: str | None = None) -> str:
    if now:
        normalized = _normalize_iso(now)
        if normalized is None:
            raise ValueError(f"invalid --now timestamp: {now!r}")
        return normalized
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _file_freshness(now_iso: str, path: Path | None) -> int | None:
    if path is None:
        return None
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    try:
        return max(0, int(_parse_dt(now_iso).timestamp() - mtime))  # type: ignore[union-attr]
    except (AttributeError, OSError, ValueError):
        return None


def _sha256(path: Path) -> str | None:
    try:
        if path.is_file() and path.stat().st_size <= 5_000_000:
            digest = hashlib.sha256()
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(65536), b""):
                    digest.update(chunk)
            return digest.hexdigest()
    except OSError:
        return None
    return None


def _metric(
    mid: str,
    status: str,
    value: Any,
    unit: str | None,
    definition: str,
    evidence_refs: list[str],
    *,
    label: str | None = None,
    sample_size: int | None = None,
    denominator: int | None = None,
    secondary: bool = False,
    notes: list[str] | None = None,
) -> dict[str, Any]:
    if status in ("UNKNOWN", "NOT_RUN", "NOT_APPLICABLE"):
        value = None
    item: dict[str, Any] = {
        "id": mid,
        "status": status,
        "value": value,
        "unit": unit,
        "definition": definition,
        "evidence_refs": sorted(set(str(ref) for ref in evidence_refs if ref)),
    }
    if label:
        item["label"] = label
    if sample_size is not None:
        item["sample_size"] = max(0, int(sample_size))
    if denominator is not None:
        item["denominator"] = max(0, int(denominator))
    if secondary:
        item["secondary"] = True
    if notes:
        cleaned = sorted({_sanitize(note, 500) for note in notes if note})
        if cleaned:
            item["notes"] = cleaned
    return item


def _provenance(
    source_id: str,
    path: str,
    method: str,
    extracted_at: str,
    *,
    record_id: Any = None,
    observed_at: str | None = None,
    confidence: str = "PARSED",
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "source_id": source_id,
        "source_path_or_endpoint": str(path),
        "extracted_at_utc": extracted_at,
        "method": method,
        "confidence": confidence,
    }
    if record_id is not None:
        item["source_record_id"] = str(record_id)
    if observed_at:
        item["observed_at_utc"] = observed_at
    return item


def _source_row(
    source_id: str,
    kind: str,
    path_or_endpoint: str | None,
    status: str,
    observed_at: str,
    detail: str,
    *,
    auth_status: str | None = None,
    freshness_seconds: int | None = None,
) -> dict[str, Any]:
    allowed = {
        "OK", "PARTIAL", "STALE", "MISSING", "BLOCKED", "UNKNOWN",
        "ERROR", "NOT_RUN", "NOT_APPLICABLE",
    }
    if status not in allowed:
        status = "UNKNOWN"
    item: dict[str, Any] = {
        "source_id": source_id,
        "kind": kind,
        "path_or_endpoint": path_or_endpoint,
        "status": status,
        "observed_at_utc": observed_at,
        "detail": _sanitize(detail, 800),
    }
    if auth_status is not None:
        item["auth_status"] = auth_status
    if freshness_seconds is not None:
        item["freshness_seconds"] = max(0, int(freshness_seconds))
    return item


def _project_from_directory(directory: Any) -> str | None:
    text = str(directory or "").replace("\\", "/")
    low = text.lower().rstrip("/")
    if not low:
        return None
    if "a4-4prime" in low or "4prime-app" in low or "4prime-design-system" in low or "4prime-site" in low:
        return "4Prime"
    if low == "/users/yuragus/documents/gitlab/4prime" or low.startswith("/users/yuragus/documents/gitlab/4prime/"):
        return "X2B"
    if "bench-x2b-69" in low or "post-v46-acceptance" in low or "spannercg" in low or "x2b" in low:
        return "X2B"
    if "alpha-wiki" in low:
        return "Alpha-Wiki"
    if "ai-infra" in low:
        return "AI-Infra"
    return None


def _project_name(value: str) -> str:
    low = (value or "").strip().lower()
    if low in ("all", "*"):
        return "ALL"
    if low in ("x2b",):
        return "X2B"
    if low in ("4prime", "4prime-app"):
        return "4Prime"
    if low in ("alpha-wiki", "alpha-wiki-creator"):
        return "Alpha-Wiki"
    if low in ("ai-infra", "ai-infra-market"):
        return "AI-Infra"
    return UNKNOWN


# ---------------------------------------------------------------------------
# model profiles
# ---------------------------------------------------------------------------


def _model_profile_id(
    provider: str | None,
    model_id: str | None,
    variant: str | None = None,
    reasoning: str | None = None,
) -> str | None:
    if not provider and not model_id:
        return None
    base = f"{provider or UNKNOWN}/{model_id or UNKNOWN}"
    parts = []
    if variant is not None and str(variant).strip() != "":
        parts.append(f"variant={variant}")
    if reasoning is not None and str(reasoning).strip() != "":
        parts.append(f"reasoning={reasoning}")
    return base + ("[" + ",".join(parts) + "]" if parts else "")


def _register_profile(
    profiles: dict[str, dict[str, Any]],
    profile_id: str | None,
    provider: str | None,
    model_id: str | None,
    variant: str | None,
    reasoning: str | None,
    role: str | None,
    provenance: dict[str, Any],
) -> None:
    if not profile_id:
        return
    entry = profiles.get(profile_id)
    if entry is None:
        entry = {
            "profile_id": profile_id,
            "provider": provider,
            "model_id": model_id,
            "variant": variant,
            "reasoning_profile": reasoning,
            "version": None,
            "roles": set(),
            "provenance": provenance,
        }
        profiles[profile_id] = entry
    else:
        for key, value in (
            ("provider", provider),
            ("model_id", model_id),
            ("variant", variant),
            ("reasoning_profile", reasoning),
        ):
            if entry.get(key) is None and value is not None:
                entry[key] = value
    if role and role in AGENT_ROLES:
        entry["roles"].add(role)


def _parse_opencode_model(raw: Any) -> tuple[str | None, str | None, str | None]:
    obj: Any = raw
    if isinstance(raw, str):
        try:
            obj = json.loads(raw)
        except ValueError:
            return None, None, None
    if not isinstance(obj, dict):
        return None, None, None
    provider = _first_text(obj.get("providerID"), obj.get("provider"))
    model_id = _first_text(obj.get("id"), obj.get("modelID"), obj.get("model"))
    variant_raw = obj.get("variant")
    variant = str(variant_raw).strip() if isinstance(variant_raw, str) and variant_raw.strip() else None
    return provider, model_id, variant


# ---------------------------------------------------------------------------
# OpenCode collector
# ---------------------------------------------------------------------------


def _resolve_project_map(
    direct: dict[str, str | None], parents: dict[str, str | None], max_depth: int = 16
) -> dict[str, str | None]:
    cache: dict[str, str | None] = {}

    def resolve(session_id: str, depth: int = 0) -> str | None:
        if session_id in cache:
            return cache[session_id]
        if depth > max_depth:
            return None
        found = direct.get(session_id)
        if found:
            cache[session_id] = found
            return found
        parent = parents.get(session_id)
        if parent and parent in direct:
            found = resolve(parent, depth + 1)
        else:
            found = None
        cache[session_id] = found
        return found

    for sid in direct:
        resolve(sid)
    return cache


def _collect_opencode(
    db_path: Path,
    observed: str,
    profiles: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    evidence_path = str(db_path)
    result: dict[str, Any] = {
        "sessions": [],
        "agent_runs": [],
        "available": False,
        "source_row": None,
        "evidence_refs": [evidence_path],
        "meta": {},
    }
    if not db_path.is_file():
        result["source_row"] = _source_row(
            "opencode_local_db", "sqlite_local", str(db_path), "MISSING", observed,
            "local OpenCode database not found; session metrics are UNKNOWN",
            auth_status="NOT_REQUIRED",
        )
        return result
    uri = "file:" + urllib.parse.quote(str(db_path), safe="/") + "?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=3.0)
        connection.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
        result["source_row"] = _source_row(
            "opencode_local_db", "sqlite_local", str(db_path), "ERROR", observed,
            f"read-only open failed: {type(exc).__name__}: {_sanitize(exc)}",
            auth_status="NOT_REQUIRED",
        )
        return result
    rows: list[dict[str, Any]] = []
    legacy_nonoverlap: list[dict[str, Any]] = []
    legacy_duplicates = 0
    running_jobs: list[dict[str, Any]] = []
    legacy_exists = False
    used_table = "session_v2"
    wanted = (
        "id", "parent_id", "fork_session_id", "directory", "agent", "model",
        "cost", "tokens_input", "tokens_output", "tokens_reasoning",
        "tokens_cache_read", "tokens_cache_write", "time_created",
        "time_updated", "time_archived", "resume_attempts", "idle_outcome",
    )
    try:
        connection.execute("PRAGMA query_only=ON")
        tables = {
            str(row[0]) for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")
        }
        table = "session_v2" if "session_v2" in tables else ("session" if "session" in tables else None)
        if table is None:
            result["source_row"] = _source_row(
                "opencode_local_db", "sqlite_local", str(db_path), "ERROR", observed,
                "no session_v2 or legacy session table found",
                auth_status="NOT_REQUIRED",
                freshness_seconds=_file_freshness(observed, db_path),
            )
            return result
        used_table = table
        columns = {str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})")}
        select_cols = [col for col in wanted if col in columns]
        query = f"SELECT {', '.join(select_cols)} FROM {table} ORDER BY id"
        rows = [dict(row) for row in connection.execute(query)]
        if table == "session_v2" and "session" in tables:
            legacy_exists = True
            legacy_cols = {str(row[1]) for row in connection.execute("PRAGMA table_info(session)")}
            legacy_select = [col for col in wanted if col in legacy_cols]
            v2_ids = {str(row.get("id")) for row in rows if row.get("id")}
            legacy_rows = []
            if legacy_select:
                legacy_rows = [dict(row) for row in connection.execute(
                    f"SELECT {', '.join(legacy_select)} FROM session ORDER BY id")]
            for legacy in legacy_rows:
                sid = str(legacy.get("id") or "")
                if not sid:
                    continue
                if sid in v2_ids:
                    legacy_duplicates += 1
                    continue
                legacy_nonoverlap.append(legacy)
        if "job" in tables:
            job_cols = {str(row[1]) for row in connection.execute("PRAGMA table_info(job)")}
            job_wanted = (
                "id", "session_id", "child_session_id", "kind", "status",
                "recovery", "time_created", "time_updated",
            )
            job_select = [col for col in job_wanted if col in job_cols]
            if "status" in job_cols and "id" in job_cols:
                job_rows = connection.execute(
                    "SELECT " + ", ".join(job_select) + " FROM job "
                    "WHERE status = 'running' ORDER BY id"
                )
                running_jobs = [dict(row) for row in job_rows]
    except sqlite3.Error as exc:
        result["source_row"] = _source_row(
            "opencode_local_db", "sqlite_local", str(db_path), "ERROR", observed,
            f"read-only query failed: {type(exc).__name__}: {_sanitize(exc)}",
            auth_status="NOT_REQUIRED",
            freshness_seconds=_file_freshness(observed, db_path),
        )
        return result
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            pass

    for row in legacy_nonoverlap:
        row["__legacy_fallback"] = True
    all_rows = rows + legacy_nonoverlap
    by_id: dict[str, dict[str, Any]] = {}
    for row in all_rows:
        sid = str(row.get("id") or "").strip()
        if sid:
            by_id[sid] = row
    parents = {
        sid: (str(row.get("parent_id")).strip() if row.get("parent_id") else None)
        for sid, row in by_id.items()
    }
    direct_projects = {
        sid: _project_from_directory(row.get("directory")) for sid, row in by_id.items()
    }
    resolved_projects = _resolve_project_map(direct_projects, parents)

    def lineage_info(sid: str) -> tuple[str, str, int]:
        current = sid
        depth = 0
        seen: set[str] = set()
        while True:
            parent = parents.get(current)
            if not parent:
                return "root", current, depth
            if current in seen:
                return "UNKNOWN", current, depth
            seen.add(current)
            depth += 1
            if parent not in by_id:
                return "child", parent, depth
            current = parent
            if depth > 32:
                return "UNKNOWN", current, depth

    job_parent_sessions: set[str] = set()
    job_child_sessions: set[str] = set()
    job_records: list[dict[str, Any]] = []
    shell_running = 0
    subagent_running = 0
    for job in running_jobs:
        kind = str(job.get("kind") or "UNKNOWN")
        recovery: dict[str, Any] = {}
        raw_recovery = job.get("recovery")
        if isinstance(raw_recovery, str):
            try:
                parsed = json.loads(raw_recovery)
                if isinstance(parsed, dict):
                    recovery = parsed
            except ValueError:
                recovery = {}
        elif isinstance(raw_recovery, dict):
            recovery = raw_recovery
        parent_sid = _first_text(
            recovery.get("parentSessionID"), recovery.get("parent_session_id"), job.get("session_id")
        )
        child_sid = _first_text(
            recovery.get("childSessionID"), recovery.get("child_session_id"), job.get("child_session_id")
        )
        if parent_sid:
            job_parent_sessions.add(parent_sid)
        if child_sid:
            job_child_sessions.add(child_sid)
        agent = _first_text(recovery.get("agent"))
        if kind == "shell":
            shell_running += 1
            continue
        if kind != "subagent":
            continue
        subagent_running += 1
        job_records.append({
            "job": job,
            "recovery": recovery,
            "parent_sid": parent_sid,
            "child_sid": child_sid,
            "agent": agent.lower() if agent else "subagent",
        })

    sessions: list[dict[str, Any]] = []
    for sid in sorted(by_id):
        row = by_id[sid]
        parent = parents.get(sid)
        fork_of = _first_text(row.get("fork_session_id"))
        relation_base, root_sid, depth = lineage_info(sid)
        if fork_of:
            relation = "fork"
        elif relation_base == "root" and depth == 0:
            relation = "root"
        elif depth >= 2:
            relation = "grandchild"
        elif relation_base == "root" and depth >= 1:
            relation = "child"
        elif relation_base == "child":
            relation = "child"
        else:
            relation = "UNKNOWN"
        role = "subagent" if relation in ("child", "grandchild") else "unknown"
        status = (
            "RUNNING" if sid in job_parent_sessions or sid in job_child_sessions
            else ("ARCHIVED" if row.get("time_archived") else "IDLE")
        )
        provider, model_id, variant = _parse_opencode_model(row.get("model"))
        profile_id = _model_profile_id(provider, model_id, variant, None)
        started = _epoch_to_iso(row.get("time_created"), unit="ms")
        updated = _epoch_to_iso(row.get("time_updated"), unit="ms")
        prov = _provenance(
            "opencode_local_db", str(db_path),
            "sqlite read-only legacy session fallback row" if row.get("__legacy_fallback")
            else "sqlite read-only session_v2 row (own usage)",
            observed,
            record_id=sid,
            observed_at=updated,
            confidence="PARSED",
        )
        _register_profile(
            profiles, profile_id, provider, model_id, variant, None, role, prov
        )
        raw_cost = _float_or_none(row.get("cost"))
        if raw_cost is not None and raw_cost > 0:
            reported_cost = {
                "value": round(raw_cost, 8),
                "currency": "USD",
                "status": "REPORTED",
                "source_caveat": None,
            }
        else:
            reported_cost = {
                "value": None,
                "currency": "USD",
                "status": "UNKNOWN",
                "source_caveat": (
                    "stored 0 in source; treated as unreported provider cost"
                    if raw_cost == 0 else "cost absent in source; provider cost UNKNOWN"
                ),
            }
        usage = {
            "input_tokens": _int_or_none(row.get("tokens_input")),
            "output_tokens": _int_or_none(row.get("tokens_output")),
            "reasoning_tokens": _int_or_none(row.get("tokens_reasoning")),
            "cache_read_tokens": _int_or_none(row.get("tokens_cache_read")),
            "cache_write_tokens": _int_or_none(row.get("tokens_cache_write")),
            "granularity": "SESSION_RECORD",
            "dedupe_rule": (
                "OpenCode session_v2 row own usage; legacy duplicate session ids dropped; "
                "each root/child row counted once, never summed into a parent"
            ),
            "notes": [
                "title/message content excluded",
                "stored 0 cost reported as UNKNOWN",
            ],
        }
        sessions.append({
            "session_id": sid,
            "source": "opencode",
            "root_session_id": root_sid if relation != "root" else sid,
            "parent_session_id": parent,
            "fork_of_session_id": fork_of,
            "relation": relation,
            "agent_kind": _first_text(row.get("agent")),
            "agent_nickname": None,
            "model_profile_id": profile_id,
            "role": role,
            "project_id": resolved_projects.get(sid),
            "task_id": None,
            "directory": _first_text(row.get("directory")),
            "git_sha": None,
            "started_at": started,
            "updated_at": updated,
            "status": status,
            "usage": usage,
            "reported_cost": reported_cost,
            "provenance": prov,
        })

    session_by_id = {s["session_id"]: s for s in sessions}
    runs: list[dict[str, Any]] = []
    for session in sessions:
        if session["relation"] not in ("root", "fork") and session["parent_session_id"]:
            continue
        sid = session["session_id"]
        agent_kind = session.get("agent_kind") or UNKNOWN
        profile_id = session.get("model_profile_id") or UNKNOWN
        run_prov = dict(session["provenance"])
        run_prov["method"] = "sqlite read-only session_v2 root session as candidate agent run"
        runs.append({
            "run_id": f"opencode-root:{sid}",
            "source": "opencode",
            "project_id": session.get("project_id"),
            "task_id": session.get("task_id"),
            "root_session_id": sid,
            "parent_run_id": None,
            "agent_key": f"opencode:{agent_kind}:{profile_id}",
            "role": session.get("role") if session.get("role") in AGENT_ROLES else "unknown",
            "status": "RUNNING" if session["status"] == "RUNNING" else UNKNOWN,
            "started_at": session.get("started_at"),
            "ended_at": None,
            "provenance": run_prov,
        })
    for job_info in job_records:
        job = job_info["job"]
        job_id = str(job.get("id") or "")
        parent_sid = job_info["parent_sid"]
        child_sid = job_info["child_sid"]
        parent_session = session_by_id.get(parent_sid or "")
        project = (
            resolved_projects.get(child_sid or "")
            or resolved_projects.get(parent_sid or "")
        )
        started = _epoch_to_iso(job.get("time_created"), unit="ms")
        updated = _epoch_to_iso(job.get("time_updated"), unit="ms")
        prov = _provenance(
            "opencode_local_db", str(db_path),
            "sqlite read-only job row status='running' kind='subagent'",
            observed, record_id=job_id, observed_at=updated, confidence="PARSED",
        )
        runs.append({
            "run_id": f"opencode-job:{job_id}",
            "source": "opencode",
            "project_id": project,
            "task_id": parent_session.get("task_id") if parent_session else None,
            "root_session_id": parent_sid,
            "parent_run_id": f"opencode-root:{parent_sid}" if parent_sid else None,
            "agent_key": f"opencode:{job_info['agent']}:UNKNOWN",
            "role": "subagent",
            "status": "RUNNING",
            "started_at": started,
            "ended_at": None,
            "provenance": prov,
        })

    sessions.sort(key=lambda item: item["session_id"])
    runs.sort(key=lambda item: item["run_id"])
    roots = sum(1 for s in sessions if s["relation"] in ("root", "fork"))
    children = sum(1 for s in sessions if s["relation"] in ("child", "grandchild"))
    cost_reported = sum(1 for s in sessions if s["reported_cost"]["status"] == "REPORTED")
    cost_unknown = len(sessions) - cost_reported
    reported_sum = round(sum(
        s["reported_cost"]["value"] for s in sessions
        if s["reported_cost"]["status"] == "REPORTED" and s["reported_cost"]["value"] is not None
    ), 8)
    detail_parts = [
        f"{len(sessions)} sessions ({roots} roots/fork-roots, {children} children/grandchildren)",
        f"{subagent_running} running subagent jobs, {shell_running} running shell jobs",
        f"legacy session duplicates dropped: {legacy_duplicates}",
        f"cost reported: {cost_reported} sessions (${reported_sum:.6f} partial), unknown/zero: {cost_unknown}",
        "own row usage; no parent/child summing; live API not queried",
    ]
    if used_table != "session_v2":
        detail_parts.append(f"session_v2 absent; fell back to {used_table}")
    if legacy_exists and legacy_nonoverlap:
        detail_parts.append(f"{len(legacy_nonoverlap)} non-overlapping legacy rows included")
    status = "OK" if used_table == "session_v2" else "PARTIAL"
    result["sessions"] = sessions
    result["agent_runs"] = runs
    result["available"] = True
    result["source_row"] = _source_row(
        "opencode_local_db", "sqlite_local", str(db_path), status, observed,
        "; ".join(detail_parts),
        auth_status="NOT_REQUIRED",
        freshness_seconds=_file_freshness(observed, db_path),
    )
    result["meta"] = {
        "sessions": len(sessions),
        "roots": roots,
        "children": children,
        "legacy_duplicates_dropped": legacy_duplicates,
        "legacy_nonoverlap_used": len(legacy_nonoverlap),
        "running_subagent_jobs": subagent_running,
        "running_shell_jobs": shell_running,
        "cost_reported_sessions": cost_reported,
        "cost_unknown_sessions": cost_unknown,
        "cost_reported_sum": reported_sum,
        "legacy_exists": legacy_exists,
    }
    return result


# ---------------------------------------------------------------------------
# Codex collector
# ---------------------------------------------------------------------------


def _zstd_binary() -> str | None:
    return shutil.which("zstd")


def _iter_rollout_lines(path: Path, zstd_bin: str | None) -> Iterable[bytes]:
    if path.name.endswith(".zst"):
        if not zstd_bin:
            raise RuntimeError("zstd_unavailable")
        process = subprocess.Popen(
            [zstd_bin, "-dc", str(path)],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        assert process.stdout is not None
        try:
            for line in process.stdout:
                yield line
        finally:
            try:
                process.stdout.close()
            except OSError:
                pass
            try:
                process.kill()
            except OSError:
                pass
            process.wait()
    else:
        with path.open("rb") as handle:
            for line in handle:
                yield line


def _parse_rollout(path: Path, zstd_bin: str | None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "file": str(path),
        "thread_id": None,
        "meta": {},
        "turn_models": [],
        "usage": {
            "input_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0,
            "cache_read_tokens": 0, "cache_write_tokens": 0,
            "events": 0, "raw_input_tokens": 0, "cached_input_tokens": 0,
        },
        "error": None,
        "zstd_unavailable": False,
    }
    match = re.search(
        r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
        path.name,
    )
    if match:
        out["thread_id"] = match.group(1)
    seen_usage_keys: set[str] = set()
    try:
        for line_number, raw_line in enumerate(_iter_rollout_lines(path, zstd_bin)):
            if not raw_line.strip():
                continue
            # Avoid JSON-decoding large private message/tool lines we never emit.
            if (
                b'"token_usage_record"' not in raw_line
                and b'"session_meta"' not in raw_line
                and b'"turn_context"' not in raw_line
            ):
                continue
            try:
                obj = json.loads(raw_line.decode("utf-8", "replace"))
            except (ValueError, UnicodeDecodeError):
                continue
            if not isinstance(obj, dict):
                continue
            event_type = obj.get("type")
            payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else obj
            if event_type == "session_meta":
                meta: dict[str, Any] = {}
                for key in (
                    "id", "session_id", "cwd", "model_provider", "source",
                    "originator", "cli_version",
                ):
                    val = payload.get(key)
                    if isinstance(val, str) and val.strip():
                        meta[key] = val.strip()
                if not out["thread_id"]:
                    out["thread_id"] = _first_text(meta.get("id"), meta.get("session_id"))
                out["meta"] = meta
            elif event_type == "turn_context":
                model = _first_text(payload.get("model"))
                effort = _first_text(payload.get("effort"), payload.get("reasoning_effort"))
                if model or effort:
                    entry = [model, effort]
                    if entry not in out["turn_models"]:
                        out["turn_models"].append(entry)
            elif event_type == "token_usage_record":
                usage = payload.get("usage")
                if not isinstance(usage, dict):
                    usage = payload.get("turn_token_usage")
                if not isinstance(usage, dict):
                    continue
                rid = _first_text(
                    payload.get("response_id"), payload.get("turn_id"),
                    payload.get("root_turn_id"),
                )
                key = rid or f"line:{line_number}"
                if key in seen_usage_keys:
                    continue
                seen_usage_keys.add(key)
                raw_input = _int_or_none(usage.get("input_tokens"))
                cached = _int_or_none(usage.get("cached_input_tokens"))
                cache_write = _int_or_none(usage.get("cache_write_input_tokens"))
                output = _int_or_none(usage.get("output_tokens"))
                reasoning = _int_or_none(usage.get("reasoning_output_tokens"))
                if all(v is None for v in (raw_input, cached, cache_write, output, reasoning)):
                    continue
                raw_input = raw_input or 0
                cached = cached or 0
                bucket = out["usage"]
                bucket["events"] += 1
                bucket["raw_input_tokens"] += raw_input
                bucket["cached_input_tokens"] += cached
                bucket["input_tokens"] += max(raw_input - cached, 0)
                bucket["cache_read_tokens"] += cached
                bucket["cache_write_tokens"] += cache_write or 0
                bucket["output_tokens"] += output or 0
                bucket["reasoning_tokens"] += reasoning or 0
    except RuntimeError as exc:
        if str(exc) == "zstd_unavailable":
            out["zstd_unavailable"] = True
            out["error"] = "zstd_unavailable"
        else:
            out["error"] = _sanitize(exc, 200)
    except OSError as exc:
        out["error"] = f"{type(exc).__name__}: {_sanitize(exc, 160)}"
    return out


def _codex_source_kind(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.startswith("{"):
        return "subagent" if "subagent" in text.lower() else "structured"
    if text.lower() == "subagent":
        return "subagent"
    return _sanitize(text, 40)


def _collect_codex(
    db_path: Path,
    sessions_dir: Path,
    observed: str,
    profiles: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "sessions": [],
        "agent_runs": [],
        "available": False,
        "source_rows": [],
        "evidence_refs": [str(db_path), str(sessions_dir)],
        "meta": {},
    }
    if not db_path.is_file():
        result["source_rows"] = [
            _source_row(
                "codex_local_state", "sqlite_local", str(db_path), "MISSING", observed,
                "local Codex state database not found; Codex sessions/usage are UNKNOWN",
                auth_status="NOT_REQUIRED (auth.json/config secrets not read)",
            ),
            _source_row(
                "codex_session_files", "jsonl_rollouts", str(sessions_dir), "NOT_RUN", observed,
                "Codex state database missing; rollout files not used for state",
                auth_status="NOT_REQUIRED",
            ),
        ]
        return result
    uri = "file:" + urllib.parse.quote(str(db_path), safe="/") + "?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=3.0)
        connection.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
        result["source_rows"] = [
            _source_row(
                "codex_local_state", "sqlite_local", str(db_path), "ERROR", observed,
                f"read-only open failed: {type(exc).__name__}: {_sanitize(exc)}",
                auth_status="NOT_REQUIRED (auth.json/config secrets not read)",
            )
        ]
        return result
    thread_rows: list[dict[str, Any]] = []
    edge_rows: list[dict[str, Any]] = []
    try:
        connection.execute("PRAGMA query_only=ON")
        tables = {
            str(row[0]) for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")
        }
        if "threads" not in tables:
            result["source_rows"] = [
                _source_row(
                    "codex_local_state", "sqlite_local", str(db_path), "ERROR", observed,
                    "threads table not found",
                    auth_status="NOT_REQUIRED (auth.json/config secrets not read)",
                    freshness_seconds=_file_freshness(observed, db_path),
                )
            ]
            return result
        thread_cols = {str(row[1]) for row in connection.execute("PRAGMA table_info(threads)")}
        wanted = (
            "id", "rollout_path", "created_at", "updated_at", "source",
            "model_provider", "cwd", "tokens_used", "archived", "archived_at",
            "git_sha", "git_branch", "git_origin_url", "cli_version",
            "agent_nickname", "agent_role", "model", "reasoning_effort",
        )
        select_cols = [col for col in wanted if col in thread_cols]
        thread_rows = [dict(row) for row in connection.execute(
            f"SELECT {', '.join(select_cols)} FROM threads ORDER BY id")]
        if "thread_spawn_edges" in tables:
            edge_cols = {
                str(row[1]) for row in connection.execute("PRAGMA table_info(thread_spawn_edges)")
            }
            edge_select = [c for c in ("parent_thread_id", "child_thread_id", "status") if c in edge_cols]
            if len(edge_select) >= 2:
                edge_rows = [dict(row) for row in connection.execute(
                    f"SELECT {', '.join(edge_select)} FROM thread_spawn_edges ORDER BY child_thread_id, parent_thread_id")]
    except sqlite3.Error as exc:
        result["source_rows"] = [
            _source_row(
                "codex_local_state", "sqlite_local", str(db_path), "ERROR", observed,
                f"read-only query failed: {type(exc).__name__}: {_sanitize(exc)}",
                auth_status="NOT_REQUIRED (auth.json/config secrets not read)",
                freshness_seconds=_file_freshness(observed, db_path),
            )
        ]
        return result
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            pass

    zstd_bin = _zstd_binary()
    rollout_files: list[Path] = []
    if sessions_dir.is_dir():
        try:
            rollout_files = sorted(
                (p for p in sessions_dir.rglob("rollout-*.jsonl*")
                 if p.is_file() and (p.name.endswith(".jsonl") or p.name.endswith(".jsonl.zst"))),
                key=lambda p: str(p),
            )
        except OSError:
            rollout_files = []
    files_by_thread: dict[str, Path] = {}
    for path in rollout_files:
        match = re.search(
            r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
            path.name,
        )
        if not match:
            continue
        tid = match.group(1)
        existing = files_by_thread.get(tid)
        if existing is None or (existing.name.endswith(".zst") and path.name.endswith(".jsonl")):
            files_by_thread[tid] = path
    parsed_by_thread: dict[str, dict[str, Any]] = {}
    source_files_error = None
    if rollout_files:
        parsed_list: list[dict[str, Any]] = []
        try:
            workers = min(6, max(1, len(rollout_files)))
            if workers > 1:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    parsed_list = list(pool.map(lambda p: _parse_rollout(p, zstd_bin), rollout_files))
            else:
                parsed_list = [_parse_rollout(p, zstd_bin) for p in rollout_files]
        except Exception as exc:  # pragma: no cover - defensive
            source_files_error = f"{type(exc).__name__}: {_sanitize(exc)}"
            parsed_list = []
        for parsed in parsed_list:
            tid = parsed.get("thread_id") or ""
            if tid and tid not in parsed_by_thread:
                parsed_by_thread[tid] = parsed
    parsed_errors = sum(1 for p in parsed_by_thread.values() if p.get("error") and not p.get("zstd_unavailable"))
    zstd_unavailable_count = sum(1 for p in parsed_by_thread.values() if p.get("zstd_unavailable"))
    usage_event_total = sum(int(p["usage"]["events"]) for p in parsed_by_thread.values())

    # thread helpers
    parents: dict[str, str | None] = {}
    edge_status_counts: dict[str, int] = {}
    for edge in edge_rows:
        child = _first_text(edge.get("child_thread_id"))
        parent = _first_text(edge.get("parent_thread_id"))
        status_val = _first_text(edge.get("status")) or UNKNOWN
        edge_status_counts[status_val] = edge_status_counts.get(status_val, 0) + 1
        if child and parent:
            if child not in parents or (parents[child] and parent < parents[child]):
                parents[child] = parent
    thread_ids = {str(row.get("id")) for row in thread_rows if row.get("id")}
    for row in thread_rows:
        tid = str(row.get("id") or "")
        parents.setdefault(tid, None)

    def lineage_info(tid: str) -> tuple[str, str, int]:
        current = tid
        depth = 0
        seen: set[str] = set()
        while True:
            parent = parents.get(current)
            if not parent:
                return "root", current, depth
            if current in seen:
                return "UNKNOWN", current, depth
            seen.add(current)
            depth += 1
            if parent not in thread_ids:
                return "child", parent, depth
            current = parent
            if depth > 32:
                return "UNKNOWN", current, depth

    sessions: list[dict[str, Any]] = []
    runs: list[dict[str, Any]] = []
    measured_threads = 0
    for row in thread_rows:
        tid = str(row.get("id") or "").strip()
        if not tid:
            continue
        rollout = parsed_by_thread.get(tid)
        if rollout is None:
            # try path match from state rollout_path + .zst
            raw_path = _first_text(row.get("rollout_path"))
            if raw_path:
                candidate = Path(raw_path)
                if not candidate.exists() and Path(str(candidate) + ".zst").exists():
                    candidate = Path(str(candidate) + ".zst")
                if candidate.exists():
                    rollout = parsed_by_thread.get(tid)
        meta = rollout.get("meta", {}) if rollout else {}
        provider = _first_text(row.get("model_provider"), meta.get("model_provider"))
        model_id = _first_text(row.get("model"))
        reasoning = _first_text(row.get("reasoning_effort"))
        if not model_id and rollout and rollout.get("turn_models"):
            last_model = rollout["turn_models"][-1]
            model_id = _first_text(last_model[0])
            if reasoning is None:
                reasoning = _first_text(last_model[1])
        profile_id = _model_profile_id(provider, model_id, None, reasoning)
        parent = parents.get(tid)
        relation_base, root_sid, depth = lineage_info(tid)
        if relation_base == "root" and depth == 0:
            relation = "root"
        elif depth >= 2:
            relation = "grandchild"
        elif relation_base == "root" and depth >= 1:
            relation = "child"
        elif relation_base == "child":
            relation = "child"
        else:
            relation = "UNKNOWN"
        role = "subagent" if relation in ("child", "grandchild") else "unknown"
        source_kind = _codex_source_kind(row.get("source"))
        if source_kind == "subagent":
            role = "subagent"
        started = _epoch_to_iso(row.get("created_at"), unit="s")
        updated = _epoch_to_iso(row.get("updated_at"), unit="s")
        created_at = _epoch_to_iso(row.get("created_at"), unit="s")
        prov = _provenance(
            "codex_local_state", str(db_path),
            ("sqlite read-only thread + structured rollout token_usage_record"
             if rollout and rollout.get("usage", {}).get("events", 0) > 0
             else "sqlite read-only thread row; rollout usage UNKNOWN"),
            observed, record_id=tid, observed_at=updated, confidence="PARSED",
        )
        _register_profile(profiles, profile_id, provider, model_id, None, reasoning, role, prov)
        usage_events = int(rollout["usage"]["events"]) if rollout else 0
        if rollout and usage_events > 0:
            measured_threads += 1
            raw_u = rollout["usage"]
            usage = {
                "input_tokens": raw_u["input_tokens"],
                "output_tokens": raw_u["output_tokens"],
                "reasoning_tokens": raw_u["reasoning_tokens"],
                "cache_read_tokens": raw_u["cache_read_tokens"],
                "cache_write_tokens": raw_u["cache_write_tokens"],
                "granularity": "TURN_USAGE_EVENT",
                "dedupe_rule": (
                    "Codex token_usage_record per-response usage deduped by response_id/turn_id; "
                    "input_tokens converted to uncached (input - cached_input); "
                    "thread_token_usage and threads.tokens_used excluded"
                ),
                "notes": ["structured usage only; no message content emitted"],
            }
        else:
            if rollout and rollout.get("zstd_unavailable"):
                reason = "zstd unavailable; compressed rollout not parsed; usage UNKNOWN"
            elif rollout and rollout.get("error"):
                reason = f"rollout parse failed ({rollout['error']}); usage UNKNOWN"
            elif rollout:
                reason = "no token_usage_record events found; usage UNKNOWN"
            else:
                reason = "no matching rollout file; usage UNKNOWN (threads.tokens_used excluded)"
            usage = {
                "input_tokens": None,
                "output_tokens": None,
                "reasoning_tokens": None,
                "cache_read_tokens": None,
                "cache_write_tokens": None,
                "granularity": "UNKNOWN",
                "dedupe_rule": (
                    "Codex structured token_usage_record per-response events only; "
                    "threads.tokens_used excluded (unverified semantics)"
                ),
                "notes": [reason],
            }
        sessions.append({
            "session_id": tid,
            "source": "codex",
            "root_session_id": root_sid if relation != "root" else tid,
            "parent_session_id": parent,
            "fork_of_session_id": None,
            "relation": relation,
            "agent_kind": source_kind,
            "agent_nickname": _first_text(row.get("agent_nickname")),
            "model_profile_id": profile_id,
            "role": role,
            "project_id": _project_from_directory(row.get("cwd")),
            "task_id": None,
            "directory": _first_text(row.get("cwd")),
            "git_sha": (
                str(row.get("git_sha")).strip()
                if isinstance(row.get("git_sha"), str) and _SHA40_RE.match(str(row.get("git_sha")).strip())
                else None
            ),
            "started_at": started,
            "updated_at": updated,
            "status": "ARCHIVED" if row.get("archived") else UNKNOWN,
            "usage": usage,
            "reported_cost": {
                "value": None,
                "currency": "USD",
                "status": "UNKNOWN",
                "source_caveat": "local Codex state/rollouts contain no provider cost",
            },
            "provenance": prov,
        })
        run_prov = dict(prov)
        run_prov["method"] = "sqlite read-only Codex thread as agent run"
        nickname = _first_text(row.get("agent_nickname")) or source_kind or UNKNOWN
        runs.append({
            "run_id": f"codex-thread:{tid}",
            "source": "codex",
            "project_id": _project_from_directory(row.get("cwd")),
            "task_id": None,
            "root_session_id": root_sid if relation != "root" else tid,
            "parent_run_id": f"codex-thread:{parent}" if parent and parent in thread_ids else None,
            "agent_key": f"codex:{nickname}:{profile_id or UNKNOWN}",
            "role": role if role in AGENT_ROLES else "unknown",
            "status": UNKNOWN,
            "started_at": created_at,
            "ended_at": None,
            "provenance": run_prov,
        })

    sessions.sort(key=lambda item: item["session_id"])
    runs.sort(key=lambda item: item["run_id"])
    threads_total = len(thread_rows)
    tokens_used_present = sum(
        1 for row in thread_rows
        if _float_or_none(row.get("tokens_used")) not in (None, 0.0)
    )
    files_total = len(rollout_files)
    zst_files = sum(1 for p in rollout_files if p.name.endswith(".zst"))
    jsonl_files = files_total - zst_files
    file_parse_error_count = source_files_error is not None
    if source_files_error:
        files_status = "ERROR"
        files_detail = f"{files_total} rollout files; parse error: {source_files_error}"
    elif not sessions_dir.is_dir():
        files_status = "MISSING"
        files_detail = "Codex sessions directory not found; rollout usage UNKNOWN"
    elif files_total == 0:
        files_status = "MISSING"
        files_detail = "no rollout-*.jsonl[.zst] files found; rollout usage UNKNOWN"
    elif zstd_unavailable_count > 0:
        files_status = "PARTIAL"
        files_detail = (
            f"{files_total} files ({jsonl_files} jsonl, {zst_files} zst); zstd unavailable for "
            f"{zstd_unavailable_count} compressed files; structured usage PARTIAL/UNKNOWN; "
            f"{usage_event_total} usage events parsed"
        )
    elif parsed_errors > 0 or measured_threads < threads_total or threads_total == 0:
        files_status = "PARTIAL"
        files_detail = (
            f"{files_total} files ({jsonl_files} jsonl, {zst_files} zst), "
            f"{len(parsed_by_thread)} parsed, {usage_event_total} usage events; "
            f"structured usage measured for {measured_threads}/{threads_total} threads; "
            "remaining threads usage UNKNOWN"
        )
    else:
        files_status = "OK"
        files_detail = (
            f"{files_total} files ({jsonl_files} jsonl, {zst_files} zst), "
            f"{usage_event_total} usage events; structured usage measured for "
            f"{measured_threads}/{threads_total} threads"
        )
    state_detail = (
        f"{threads_total} threads, {len(edge_rows)} spawn edges "
        f"({', '.join(f'{k}={v}' for k, v in sorted(edge_status_counts.items())) or 'none'}), "
        f"git_sha present {sum(1 for r in thread_rows if r.get('git_sha'))}, "
        f"tokens_used present on {tokens_used_present} threads but EXCLUDED (unverified semantics); "
        f"usage events parsed: {usage_event_total}; zstd available: {'yes' if zstd_bin else 'no'}"
    )
    result["sessions"] = sessions
    result["agent_runs"] = runs
    result["available"] = True
    result["source_rows"] = [
        _source_row(
            "codex_local_state", "sqlite_local", str(db_path), "OK", observed,
            state_detail,
            auth_status="NOT_REQUIRED (auth.json/config secrets not read)",
            freshness_seconds=_file_freshness(observed, db_path),
        ),
        _source_row(
            "codex_session_files", "jsonl_rollouts", str(sessions_dir), files_status, observed,
            files_detail,
            auth_status="NOT_REQUIRED",
        ),
    ]
    result["meta"] = {
        "threads": threads_total,
        "edges": len(edge_rows),
        "edge_status_counts": edge_status_counts,
        "rollout_files": files_total,
        "rollout_files_jsonl": jsonl_files,
        "rollout_files_zst": zst_files,
        "rollout_parsed_threads": len(parsed_by_thread),
        "usage_events": usage_event_total,
        "measured_threads": measured_threads,
        "tokens_used_present_threads_excluded": tokens_used_present,
        "zstd_available": bool(zstd_bin),
        "zstd_unavailable_count": zstd_unavailable_count,
        "parse_errors": parsed_errors,
    }
    return result


# ---------------------------------------------------------------------------
# X-Plan / ITSPlan / A4 / GitLab
# ---------------------------------------------------------------------------


def _map_task_state(column_name: Any, state_type: Any) -> str:
    text = " ".join(str(x or "") for x in (column_name, state_type)).strip().lower()
    raw = str(column_name or "").strip().lower()
    if raw in ("backlog",):
        return "BACKLOG"
    if raw in ("todo", "to do"):
        return "READY"
    if raw in ("in progress", "in_progress", "doing"):
        return "IN_PROGRESS"
    if raw in ("in review", "in_review", "review", "verifying"):
        return "IN_REVIEW"
    if raw in ("done", "completed", "complete"):
        return "DONE"
    if raw in ("canceled", "cancelled"):
        return "CANCELED"
    if "completed" in text:
        return "DONE"
    if "started" in text:
        return "IN_PROGRESS"
    if "unstarted" in text:
        return "READY"
    if "backlog" in text:
        return "BACKLOG"
    if "canceled" in text or "cancelled" in text:
        return "CANCELED"
    return UNKNOWN


def _task_class_for(task_id: str) -> dict[str, Any]:
    preset = BENCH_TASK_CLASS.get(task_id)
    if preset:
        return dict(preset)
    return {
        "primary": "UNCLASSIFIED",
        "secondary": [],
        "source": "UNKNOWN",
        "confidence": "UNKNOWN",
    }


def _collect_xplan(
    workspace: Path,
    repo_root: Path,
    observed: str,
    xplan_snapshot: Path | None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "tasks": [],
        "available": False,
        "source_rows": [],
        "evidence_refs": [],
        "meta": {},
        "snapshot_path": None,
    }
    candidates: list[Path] = []
    if xplan_snapshot is not None:
        candidates = [xplan_snapshot]
    else:
        xplan_dir = workspace / "xplan"
        if xplan_dir.is_dir():
            try:
                candidates = sorted(
                    (p for p in xplan_dir.glob("board-*.json") if p.is_file()),
                    key=lambda p: str(p),
                )
            except OSError:
                candidates = []
    if not candidates:
        result["source_rows"].append(_source_row(
            "xplan_snapshots", "json_snapshots", str(workspace / "xplan"), "MISSING", observed,
            "no verified X-Plan board snapshot found; task state UNKNOWN",
        ))
        return result
    chosen_data: Any = None
    chosen_path: Path | None = None
    chosen_latest = ""
    chosen_error: str | None = None
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            chosen_error = f"{type(exc).__name__}: {_sanitize(exc)}"
            continue
        tasks_container = data
        if isinstance(data, dict):
            for key in ("tasks", "issues", "items"):
                if isinstance(data.get(key), list):
                    tasks_container = data[key]
                    break
        if not isinstance(tasks_container, list):
            continue
        latest = ""
        for item in tasks_container:
            if isinstance(item, dict) and isinstance(item.get("updatedAt"), str):
                if item["updatedAt"] > latest:
                    latest = item["updatedAt"]
        if chosen_path is None or latest > chosen_latest or (latest == chosen_latest and str(path) > str(chosen_path)):
            chosen_data = tasks_container
            chosen_path = path
            chosen_latest = latest
    if chosen_path is None or chosen_data is None:
        result["source_rows"].append(_source_row(
            "xplan_snapshots", "json_snapshots", str(candidates[0]) if candidates else str(workspace / "xplan"),
            "ERROR", observed, f"no readable X-Plan board snapshot: {chosen_error or 'invalid JSON'}",
        ))
        return result
    labels_by_id: dict[Any, str] = {}
    project_path = chosen_path.parent / "project.json"
    if project_path.is_file():
        try:
            project_data = json.loads(project_path.read_text(encoding="utf-8"))
            labels = project_data.get("labels") if isinstance(project_data, dict) else None
            if isinstance(labels, list):
                for label in labels:
                    if isinstance(label, dict) and label.get("id") is not None and label.get("name"):
                        labels_by_id[label["id"]] = str(label["name"])
        except (OSError, ValueError):
            pass
    id_to_identifier: dict[Any, str] = {}
    for item in chosen_data:
        if isinstance(item, dict) and item.get("id") is not None and item.get("identifier"):
            id_to_identifier[item["id"]] = str(item["identifier"])
    tasks: list[dict[str, Any]] = []
    for item in chosen_data:
        if not isinstance(item, dict):
            continue
        identifier = str(item.get("identifier") or "").strip()
        if not identifier:
            continue
        column = item.get("column") if isinstance(item.get("column"), dict) else {}
        state_raw = _first_text(column.get("name"), item.get("columnName")) or UNKNOWN
        state = _map_task_state(column.get("name"), column.get("stateType"))
        created_at = _normalize_iso(item.get("createdAt"))
        updated_at = _normalize_iso(item.get("updatedAt"))
        completed_at = _normalize_iso(item.get("completedAt"))
        raw_labels = item.get("labels")
        labels: list[str] = []
        if isinstance(raw_labels, list):
            for label in raw_labels:
                if isinstance(label, str):
                    labels.append(label)
                elif isinstance(label, dict) and label.get("name"):
                    labels.append(str(label["name"]))
                elif isinstance(label, (int, str)) and label in labels_by_id:
                    labels.append(labels_by_id[label])
        if isinstance(item.get("labelIds"), list):
            for lid in item.get("labelIds"):
                if lid in labels_by_id and labels_by_id[lid] not in labels:
                    labels.append(labels_by_id[lid])
        parent_identifier = None
        parent_id = item.get("parentId")
        if parent_id is not None:
            parent_identifier = id_to_identifier.get(parent_id)
        prov = _provenance(
            "xplan_snapshots", str(chosen_path),
            "read-only parse of newest verified X-Plan board snapshot by latest updatedAt",
            observed, record_id=_first_text(item.get("id"), identifier),
            observed_at=updated_at, confidence="PARSED",
        )
        tasks.append({
            "task_id": identifier,
            "project_id": "X2B",
            "source": "xplan_snapshot",
            "external_id": _first_text(item.get("id")),
            "title": _sanitize(item.get("title"), 200) if item.get("title") is not None else None,
            "state_raw": state_raw,
            "state": state,
            "accepted": False,
            "acceptance_basis": (
                "board Done/completedAt only; verified quality/acceptance evidence not established"
                if state == "DONE" else "no verified quality/acceptance receipt"
            ),
            "created_at": created_at,
            "updated_at": updated_at,
            "completed_at": completed_at,
            "labels": sorted(set(labels)),
            "parent_task_id": parent_identifier,
            "task_class": _task_class_for(identifier),
            "links": {
                "agent_run_ids": [],
                "session_ids": [],
                "commit_shas": [],
                "merge_request_iids": [],
                "pipeline_ids": [],
                "quality_receipts": [],
                "evidence_refs": [],
            },
            "provenance": prov,
        })
    tasks.sort(key=lambda t: t["task_id"])
    result["tasks"] = tasks
    result["available"] = True
    result["snapshot_path"] = chosen_path
    result["evidence_refs"] = [str(chosen_path)]
    state_counts: dict[str, int] = {}
    for task in tasks:
        state_counts[task["state"]] = state_counts.get(task["state"], 0) + 1
    result["meta"] = {
        "tasks": len(tasks),
        "state_counts": state_counts,
        "latest_updated_at": chosen_latest,
        "snapshot": str(chosen_path),
        "snapshot_files_considered": len(candidates),
    }
    result["source_rows"].append(_source_row(
        "xplan_snapshots", "json_snapshots", str(chosen_path), "OK", observed,
        f"{len(tasks)} tasks from newest snapshot by latest updatedAt; states "
        + ", ".join(f"{k}={v}" for k, v in sorted(state_counts.items())),
        freshness_seconds=_file_freshness(observed, chosen_path),
    ))
    return result


def _run_itsplan(args: list[str], timeout: float = 10.0) -> tuple[Any | None, str | None]:
    if not DEFAULT_ITSAPLAN.is_file():
        return None, "itsaplan-4prime CLI not found"
    try:
        completed = subprocess.run(
            [str(DEFAULT_ITSAPLAN), *args],
            capture_output=True, text=True, timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"{type(exc).__name__}: {_sanitize(exc)}"
    if completed.returncode != 0:
        return None, f"itsaplan CLI exit {completed.returncode}: {_sanitize(completed.stderr or completed.stdout, 160)}"
    try:
        return json.loads(completed.stdout), None
    except ValueError as exc:
        return None, f"itsaplan output not JSON: {type(exc).__name__}"


def _collect_itsplan_live(observed: str) -> dict[str, Any]:
    out: dict[str, Any] = {
        "source_rows": [],
        "issue": None,
        "projects": None,
        "has_4prime_project": None,
        "live_used": False,
    }
    projects, error = _run_itsplan(["projects"], timeout=8.0)
    if projects is None:
        out["source_rows"].append(_source_row(
            "itsplan_live", "cli_api", "plan-api.value8.dev via itsaplan-4prime", "UNKNOWN", observed,
            f"read-only ITSPlan projects read failed: {error}; snapshot state kept; 4Prime presence UNKNOWN",
            auth_status="UNKNOWN",
        ))
        out["source_rows"].append(_source_row(
            "itsplan_4prime", "cli_api", "ratexai workspace", "UNKNOWN", observed,
            f"NOT_FOUND/unverified: 4Prime project absence unconfirmed ({error})",
            auth_status="UNKNOWN",
        ))
        return out
    out["projects"] = projects
    project_list = projects if isinstance(projects, list) else []
    has_4prime = any(
        isinstance(p, dict) and (
            "4prime" in str(p.get("key", "")).lower() or "4prime" in str(p.get("ref", "")).lower()
            or "4prime" in str(p.get("name", "")).lower()
        )
        for p in project_list
    )
    out["has_4prime_project"] = has_4prime
    issue, issue_error = _run_itsplan(["get", "69"], timeout=8.0)
    if isinstance(issue, dict) and str(issue.get("identifier") or "") == "X2B-69":
        out["issue"] = issue
        out["live_used"] = True
        state = issue.get("columnName")
        column = issue.get("column") if isinstance(issue.get("column"), dict) else {}
        state_str = _first_text(state, column.get("name")) or f"columnId={issue.get('columnId')}"
        out["source_rows"].append(_source_row(
            "itsplan_live", "cli_api", "https://plan-api.value8.dev/projects/ratexai.X2B/issues/69",
            "OK", observed,
            f"read-only GET X2B-69 state={state_str}, completedAt={issue.get('completedAt')}; "
            "projects read; no writes attempted",
            auth_status="AUTHORIZED_READ_ONLY",
        ))
    else:
        out["source_rows"].append(_source_row(
            "itsplan_live", "cli_api", "https://plan-api.value8.dev/projects/ratexai.X2B/issues/69",
            "PARTIAL" if has_4prime is False else "UNKNOWN", observed,
            f"projects read; X2B-69 live read failed: {issue_error}; snapshot state kept",
            auth_status="AUTHORIZED_READ_ONLY",
        ))
    if has_4prime:
        out["source_rows"].append(_source_row(
            "itsplan_4prime", "cli_api", "ratexai workspace projects", "OK", observed,
            "4Prime project present in accessible workspace", auth_status="AUTHORIZED_READ_ONLY",
        ))
    else:
        out["source_rows"].append(_source_row(
            "itsplan_4prime", "cli_api", "ratexai workspace projects", "UNKNOWN", observed,
            "NOT_FOUND: no 4Prime project in accessible ITSPlan workspace; 4Prime task state from evidence fallback only",
            auth_status="AUTHORIZED_READ_ONLY",
        ))
    return out


def _collect_a4_evidence(workspace: Path, observed: str) -> dict[str, Any]:
    out: dict[str, Any] = {
        "tasks": [],
        "merge_requests": [],
        "pipelines": [],
        "acceptance_evidence": [],
        "evidence_files": [],
        "source_rows": [],
        "available": False,
        "baseline_sha": None,
        "candidate_sha": None,
        "task_id": None,
        "itsplan_reconciliation": None,
        "evidence_refs": [],
        "meta": {},
    }
    evidence_dir = workspace.parent / "a4-4prime-real-task-20261223" / "evidence"
    if not evidence_dir.is_dir():
        out["source_rows"].append(_source_row(
            "a4_evidence", "evidence_bundle", str(evidence_dir), "MISSING", observed,
            "A4 4Prime evidence bundle not found; 4Prime acceptance evidence UNKNOWN",
        ))
        return out
    manifest_path = evidence_dir / "evidence-manifest.json"
    manifest: dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                manifest = loaded
        except (OSError, ValueError):
            manifest = {}
    task_spec: dict[str, Any] = {}
    spec_path = evidence_dir / "task-spec.json"
    if spec_path.is_file():
        try:
            loaded = json.loads(spec_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                task_spec = loaded
        except (OSError, ValueError):
            pass
    mr_final: dict[str, Any] = {}
    mr_path = evidence_dir / "mr-final.json"
    if mr_path.is_file():
        try:
            loaded = json.loads(mr_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                mr_final = loaded
        except (OSError, ValueError):
            pass
    ci_pipeline: dict[str, Any] = {}
    ci_path = evidence_dir / "ci-pipeline.json"
    if ci_path.is_file():
        try:
            loaded = json.loads(ci_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                ci_pipeline = loaded
        except (OSError, ValueError):
            pass
    reconciliation: dict[str, Any] = {}
    recon_path = evidence_dir / "itsplan-reconciliation.json"
    if recon_path.is_file():
        try:
            loaded = json.loads(recon_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                reconciliation = loaded
                out["itsplan_reconciliation"] = loaded
        except (OSError, ValueError):
            pass
    metrics_doc: dict[str, Any] = {}
    metrics_path = evidence_dir / "metrics.json"
    if metrics_path.is_file():
        try:
            loaded = json.loads(metrics_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                metrics_doc = loaded
        except (OSError, ValueError):
            pass
    if not manifest and not mr_final and not ci_pipeline:
        out["source_rows"].append(_source_row(
            "a4_evidence", "evidence_bundle", str(evidence_dir), "PARTIAL", observed,
            "A4 evidence directory present but manifest/MR/pipeline JSON not readable",
        ))
        return out
    task_id = _first_text(manifest.get("task_id"), task_spec.get("task_id")) or "a4-4prime-cardsflow-overflow-20261223"
    project_spec = task_spec.get("project") if isinstance(task_spec.get("project"), dict) else {}
    external_id = _first_text(project_spec.get("issue_id"))
    generated_at = _normalize_iso(manifest.get("generated_at_utc")) or observed
    created_at = _normalize_iso(task_spec.get("created_at_utc"))
    diff_refs = mr_final.get("diff_refs") if isinstance(mr_final.get("diff_refs"), dict) else {}
    baseline_sha = _first_text(
        diff_refs.get("base_sha"),
        (reconciliation.get("issue_reference") or {}).get("baseline_sha")
        if isinstance(reconciliation.get("issue_reference"), dict) else None,
    )
    if not (isinstance(baseline_sha, str) and _SHA40_RE.match(baseline_sha)):
        baseline_sha = None
    manifest_mr = manifest.get("mr") if isinstance(manifest.get("mr"), dict) else {}
    candidate_sha = _first_text(
        mr_final.get("sha"), manifest_mr.get("sha"), ci_pipeline.get("sha"),
        (reconciliation.get("issue_reference") or {}).get("candidate_sha")
        if isinstance(reconciliation.get("issue_reference"), dict) else None,
    )
    if not (isinstance(candidate_sha, str) and _SHA40_RE.match(candidate_sha)):
        candidate_sha = None
    out["task_id"] = task_id
    out["baseline_sha"] = baseline_sha
    out["candidate_sha"] = candidate_sha
    evidence_paths: list[str] = []
    for p in sorted(evidence_dir.iterdir(), key=lambda x: x.name):
        if p.is_file() and p.name in (
            "evidence-manifest.json", "ci-pipeline.json", "mr-final.json",
            "metrics.json", "task-spec.json", "itsplan-reconciliation.json",
            "exception-receipt-ex02.json", "candidate.diff",
        ):
            evidence_paths.append(str(p))
            out["evidence_files"].append((p.name, p))
    # MR
    mr_obj = mr_final if mr_final else manifest_mr
    if mr_obj and mr_obj.get("iid") is not None:
        iid = _int_or_none(mr_obj.get("iid"))
        head_sha = _first_text(mr_obj.get("sha"), manifest_mr.get("sha"), candidate_sha)
        web_url = _first_text(mr_obj.get("web_url"), manifest_mr.get("web_url"))
        repository = "x2b-group/4prime-app"
        if web_url:
            match = re.match(r"https?://[^/]+/(.+?)/-/merge_requests/", web_url)
            if match:
                repository = match.group(1)
        created = _normalize_iso(mr_obj.get("created_at")) or _normalize_iso(manifest.get("generated_at_utc")) or observed
        pipeline_id = None
        head_pipeline = mr_obj.get("head_pipeline") if isinstance(mr_obj.get("head_pipeline"), dict) else None
        if head_pipeline and head_pipeline.get("id") is not None:
            pipeline_id = str(head_pipeline.get("id"))
        elif ci_pipeline.get("id") is not None:
            pipeline_id = str(ci_pipeline.get("id"))
        prov = _provenance(
            "a4_evidence", str(mr_path if mr_final else manifest_path),
            "read-only A4 evidence MR snapshot" if mr_final else "read-only A4 evidence manifest MR summary",
            observed, record_id=iid, observed_at=_normalize_iso(mr_obj.get("updated_at")),
        )
        if iid is not None and isinstance(head_sha, str) and _SHA40_RE.match(head_sha):
            out["merge_requests"].append({
                "project_id": "4Prime",
                "repository": repository,
                "iid": iid,
                "state": str(mr_obj.get("state") or UNKNOWN),
                "draft": bool(mr_obj.get("draft")),
                "source_branch": _first_text(mr_obj.get("source_branch")),
                "target_branch": _first_text(mr_obj.get("target_branch")),
                "head_sha": head_sha,
                "created_at": created,
                "updated_at": _normalize_iso(mr_obj.get("updated_at")),
                "merged_at": _normalize_iso(mr_obj.get("merged_at")),
                "pipeline_id": pipeline_id,
                "task_ids": [task_id],
                "provenance": prov,
            })
    # Pipeline
    if ci_pipeline and ci_pipeline.get("id") is not None and isinstance(ci_pipeline.get("sha"), str) and _SHA40_RE.match(ci_pipeline["sha"]):
        mr_iid = None
        ref = _first_text(ci_pipeline.get("ref"))
        if ref:
            m = re.search(r"merge_requests/(\d+)", ref)
            if m:
                mr_iid = int(m.group(1))
        elif out["merge_requests"]:
            mr_iid = out["merge_requests"][0]["iid"]
        prov = _provenance(
            "a4_evidence", str(ci_path), "read-only A4 CI pipeline evidence snapshot",
            observed, record_id=ci_pipeline.get("id"),
            observed_at=_normalize_iso(ci_pipeline.get("finished_at")),
            confidence="EXACT",
        )
        out["pipelines"].append({
            "project_id": "4Prime",
            "pipeline_id": str(ci_pipeline.get("id")),
            "sha": ci_pipeline["sha"],
            "ref": ref,
            "status": str(ci_pipeline.get("status") or UNKNOWN),
            "source": _first_text(ci_pipeline.get("source")),
            "created_at": _normalize_iso(ci_pipeline.get("created_at")),
            "finished_at": _normalize_iso(ci_pipeline.get("finished_at")),
            "duration_seconds": _int_or_none(ci_pipeline.get("duration")),
            "mr_iid": mr_iid,
            "provenance": prov,
        })
    # Task
    task_prov = _provenance(
        "a4_evidence", str(manifest_path if manifest_path.is_file() else evidence_dir),
        "read-only A4 evidence manifest/task-spec projection",
        observed, record_id=task_id, observed_at=generated_at, confidence="PARSED",
    )
    out["tasks"].append({
        "task_id": task_id,
        "project_id": "4Prime",
        "source": "evidence_receipt",
        "external_id": external_id,
        "title": None,
        "state_raw": str(manifest.get("decision") or "READY_FOR_REVIEW"),
        "state": "IN_REVIEW",
        "accepted": False,
        "acceptance_basis": (
            f"evidence manifest decision {manifest.get('decision') or UNKNOWN}; "
            "pending owner acceptance; no 4Prime project in ITSPlan"
        ),
        "created_at": created_at,
        "updated_at": generated_at,
        "completed_at": None,
        "labels": [],
        "parent_task_id": None,
        "task_class": {
            "primary": "Frontend",
            "secondary": [],
            "source": "inferred_label",
            "confidence": "LOW",
        },
        "links": {
            "agent_run_ids": [],
            "session_ids": [],
            "commit_shas": [candidate_sha] if candidate_sha else [],
            "merge_request_iids": [str(mr["iid"]) for mr in out["merge_requests"]],
            "pipeline_ids": [p["pipeline_id"] for p in out["pipelines"]],
            "quality_receipts": [],
            "evidence_refs": evidence_paths,
        },
        "provenance": task_prov,
    })
    # Acceptance evidence manifest
    manifest_prov = _provenance(
        "a4_evidence", str(manifest_path if manifest_path.is_file() else evidence_dir),
        "read-only A4 evidence manifest projection",
        observed, record_id=manifest.get("run_id") or task_id,
        observed_at=generated_at, confidence="PARSED",
    )
    resource_metrics = None
    if metrics_doc:
        resource_metrics = {
            "schema": metrics_doc.get("schema"),
            "tokens_present": isinstance(metrics_doc.get("tokens"), dict),
            "execution_present": isinstance(metrics_doc.get("execution"), dict),
        }
    out["acceptance_evidence"].append({
        "evidence_id": f"a4:{task_id}:evidence-manifest",
        "task_id": task_id,
        "project_id": "4Prime",
        "kind": "evidence_manifest",
        "status": str(manifest.get("decision") or "PRESENT"),
        "source_sha": baseline_sha,
        "candidate_sha": candidate_sha,
        "session_ids": [],
        "model_profile_ids": [],
        "reviewer": None,
        "quality_receipt": None,
        "oracle": None,
        "blind_review": None,
        "resource_metrics": resource_metrics,
        "recorded_at": generated_at,
        "evidence_refs": evidence_paths,
        "provenance": manifest_prov,
    })
    if out["pipelines"]:
        p = out["pipelines"][0]
        out["acceptance_evidence"].append({
            "evidence_id": f"a4:{task_id}:ci-pipeline:{p['pipeline_id']}",
            "task_id": task_id,
            "project_id": "4Prime",
            "kind": "ci_snapshot",
            "status": p["status"],
            "source_sha": baseline_sha,
            "candidate_sha": candidate_sha,
            "session_ids": [],
            "model_profile_ids": [],
            "reviewer": None,
            "quality_receipt": None,
            "oracle": None,
            "blind_review": None,
            "resource_metrics": {},
            "recorded_at": p["finished_at"] or p["created_at"] or generated_at,
            "evidence_refs": [str(ci_path)],
            "provenance": p["provenance"],
        })
    out["available"] = True
    out["evidence_refs"] = [str(p) for p in sorted(evidence_dir.iterdir(), key=lambda x: x.name)
                            if p.is_file() and p.name in ("evidence-manifest.json", "ci-pipeline.json", "mr-final.json", "metrics.json", "task-spec.json", "itsplan-reconciliation.json", "exception-receipt-ex02.json")]
    out["source_rows"].append(_source_row(
        "a4_evidence", "evidence_bundle", str(evidence_dir), "OK", observed,
        f"manifest decision={manifest.get('decision') or UNKNOWN}; MR "
        f"{'!' + str(out['merge_requests'][0]['iid']) if out['merge_requests'] else 'UNKNOWN'}; "
        f"pipeline {out['pipelines'][0]['pipeline_id'] + ' ' + out['pipelines'][0]['status'] if out['pipelines'] else 'UNKNOWN'}; "
        "not a quality receipt; owner acceptance pending",
    ))
    out["meta"] = {
        "decision": manifest.get("decision"),
        "mr_iid": out["merge_requests"][0]["iid"] if out["merge_requests"] else None,
        "pipeline_id": out["pipelines"][0]["pipeline_id"] if out["pipelines"] else None,
        "pipeline_status": out["pipelines"][0]["status"] if out["pipelines"] else None,
        "has_4prime_project": (
            bool(reconciliation.get("itsplan_binding", {}).get("has_4prime_project"))
            if isinstance(reconciliation.get("itsplan_binding"), dict) else None
        ),
    }
    return out


# ---------------------------------------------------------------------------
# Benchmark X2B-69 collector
# ---------------------------------------------------------------------------


def _bench_metric(mid: str, value: Any, unit: str, definition: str, refs: list[str]) -> dict[str, Any]:
    if isinstance(value, bool) or value is None:
        return _metric(mid, "UNKNOWN", None, unit, definition, refs)
    return _metric(mid, "VALUE", value, unit, definition, refs)


def _collect_benchmark(
    benchmark_root: Path | None,
    observed: str,
    profiles: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "benchmarks": [],
        "acceptance_evidence": [],
        "agent_runs": [],
        "evidence_refs": [],
        "source_rows": [],
        "available": False,
        "task_links": {},
        "session_task_map": {},
        "baseline_map": {},
        "candidate_task_map": {},
        "recorded_at_map": {},
        "meta": {},
    }
    if benchmark_root is None or not benchmark_root.is_dir():
        out["source_rows"].append(_source_row(
            "benchmark_x2b69", "benchmark_dataset",
            str(benchmark_root) if benchmark_root else None, "MISSING", observed,
            "X2B-69 benchmark dataset root not found; Model Performance NOT_RUN for X2B-69",
        ))
        return out
    comparison_path: Path | None = None
    for candidate in (benchmark_root / "BENCH-06" / "comparison.json",):
        if candidate.is_file():
            comparison_path = candidate
            break
    if comparison_path is None:
        try:
            for candidate in sorted(benchmark_root.glob("*/comparison.json"), key=lambda p: str(p)):
                if candidate.is_file():
                    comparison_path = candidate
                    break
        except OSError:
            comparison_path = None
    if comparison_path is None:
        out["source_rows"].append(_source_row(
            "benchmark_x2b69", "benchmark_dataset", str(benchmark_root), "MISSING", observed,
            "comparison.json not found under benchmark root; comparisons UNKNOWN",
        ))
        return out
    try:
        data = json.loads(comparison_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        out["source_rows"].append(_source_row(
            "benchmark_x2b69", "benchmark_dataset", str(comparison_path), "ERROR", observed,
            f"comparison JSON unreadable: {type(exc).__name__}: {_sanitize(exc)}",
        ))
        return out
    if not isinstance(data, dict) or data.get("schema") != BENCH_SCHEMA:
        out["source_rows"].append(_source_row(
            "benchmark_x2b69", "benchmark_dataset", str(comparison_path), "PARTIAL", observed,
            f"unexpected comparison schema {data.get('schema') if isinstance(data, dict) else type(data).__name__}; "
            "X2B-69 benchmark not ingested",
        ))
        return out
    task_info = data.get("task") if isinstance(data.get("task"), dict) else {}
    task_id = _first_text(task_info.get("issue")) or "X2B-69"
    baseline_sha = _first_text(task_info.get("baseline_sha"))
    if not (isinstance(baseline_sha, str) and _SHA40_RE.match(baseline_sha)):
        baseline_sha = None
    generated_at = _normalize_iso(data.get("generated_at_utc")) or observed
    dataset_id = f"x2b-69-{str(data.get('benchmark_id') or 'BENCH-06').lower()}"
    arms = data.get("arms") if isinstance(data.get("arms"), list) else []
    arms = [a for a in arms if isinstance(a, dict)]
    model_text = _first_text(data.get("model"))
    default_provider = default_model = default_variant = None
    if model_text:
        m = re.match(r"^([^/\s]+)/([^\s]+)\s+variant\s+(\S+)$", model_text)
        if m:
            default_provider, default_model, default_variant = m.group(1), m.group(2), m.group(3)
        else:
            m2 = re.match(r"^([^/\s]+)/(\S+)$", model_text)
            if m2:
                default_provider, default_model = m2.group(1), m2.group(2)
    comparison_abs = str(comparison_path)
    global_evidence: list[str] = [comparison_abs]
    oracle_files_ok = 0
    oracle_files_expected = len(arms)
    export_files_ok = 0
    session_export_status_assumed = True
    caveats_global = [
        "n=1 per arm; screening only, not statistical proof",
        "quality and resource verdicts separated; no formal quality receipt",
        "provider cost UNKNOWN; stored cost 0 not treated as fact",
    ]
    for extra in data.get("caveats") if isinstance(data.get("caveats"), list) else []:
        if isinstance(extra, str) and extra.strip():
            caveats_global.append(_sanitize(extra, 240))
    blind_map = data.get("blind_review") if isinstance(data.get("blind_review"), dict) else {}
    session_task_map: dict[str, str] = {}
    task_link_bucket = out["task_links"].setdefault(task_id, {
        "session_ids": set(), "commit_shas": set(), "agent_run_ids": set(),
        "evidence_refs": set(), "model_profile_ids": set(),
    })
    task_link_bucket["evidence_refs"].add(comparison_abs)

    for arm in sorted(arms, key=lambda a: str(a.get("arm") or "")):
        arm_id = _first_text(arm.get("arm")) or "arm-unknown"
        session_id = _first_text(arm.get("session_id"))
        model_obj = arm.get("model") if isinstance(arm.get("model"), dict) else {}
        provider = _first_text(model_obj.get("providerID"), model_obj.get("provider")) or default_provider
        model_id = _first_text(model_obj.get("id"), model_obj.get("model")) or default_model
        variant_raw = model_obj.get("variant")
        variant = str(variant_raw).strip() if isinstance(variant_raw, str) and variant_raw.strip() else (
            default_variant if default_variant else None
        )
        profile_id = _model_profile_id(provider, model_id, variant, None)
        profile_refs = [comparison_abs]
        if profile_id:
            _register_profile(
                profiles, profile_id, provider, model_id, variant, None, "executor",
                _provenance(
                    "benchmark_x2b69", comparison_abs,
                    "read-only BENCH-06 comparison arm model profile",
                    observed, record_id=f"{dataset_id}:{arm_id}",
                    observed_at=generated_at, confidence="PARSED",
                ),
            )
            task_link_bucket["model_profile_ids"].add(profile_id)
        candidate_sha = _first_text(arm.get("candidate_sha"))
        if not (isinstance(candidate_sha, str) and _SHA40_RE.match(candidate_sha)):
            candidate_sha = None
        caveats: list[str] = []
        oracle_summary = arm.get("oracle") if isinstance(arm.get("oracle"), dict) else {}
        oracle_file_rel = _first_text(oracle_summary.get("file"))
        oracle_data: dict[str, Any] = {}
        oracle_status = _first_text(oracle_summary.get("status")) or UNKNOWN
        oracle_passed = _int_or_none(oracle_summary.get("passed"))
        oracle_total = _int_or_none(oracle_summary.get("total"))
        oracle_path: Path | None = None
        if oracle_file_rel:
            oracle_path = benchmark_root / oracle_file_rel
            if oracle_path.is_file():
                try:
                    loaded = json.loads(oracle_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        oracle_data = loaded
                        oracle_files_ok += 1
                        for key in ("status", "passed", "total"):
                            if key == "status" and isinstance(loaded.get("status"), str):
                                oracle_status = loaded["status"]
                            elif key == "passed" and loaded.get("mandatory_passed") is not None:
                                oracle_passed = _int_or_none(loaded.get("mandatory_passed"))
                                if oracle_passed is None:
                                    oracle_passed = _int_or_none(oracle_summary.get("passed"))
                            elif key == "total" and loaded.get("mandatory_checks") is not None:
                                oracle_total = _int_or_none(loaded.get("mandatory_checks"))
                                if oracle_total is None:
                                    oracle_total = _int_or_none(oracle_summary.get("total"))
                        if loaded.get("candidate_head") and candidate_sha and loaded.get("candidate_head") != candidate_sha:
                            caveats.append("oracle candidate_head differs from comparison candidate_sha")
                        if loaded.get("baseline_sha") and baseline_sha and loaded.get("baseline_sha") != baseline_sha:
                            caveats.append("oracle baseline_sha differs from comparison baseline_sha")
                except (OSError, ValueError):
                    caveats.append("oracle evidence file unreadable; comparison summary used")
            else:
                caveats.append(f"oracle evidence file missing: {oracle_file_rel}")
        else:
            caveats.append("oracle evidence file not referenced in comparison")
        if oracle_passed is None or oracle_total is None:
            caveats.append("oracle passed/total missing; kept UNKNOWN")
        refs_for_arm: list[str] = [comparison_abs]
        if oracle_path:
            refs_for_arm.append(str(oracle_path))
        # session export (metadata/usage only; no messages)
        export_path = benchmark_root / "evidence" / f"session-{arm_id}.json"
        if not export_path.is_file() and session_id:
            alt = benchmark_root / "evidence" / "session-arm-a.json"
            _ = alt
        session_info: dict[str, Any] = {}
        if export_path.is_file():
            try:
                loaded = json.loads(export_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    info = loaded.get("info")
                    if isinstance(info, dict):
                        session_info = info
                        export_files_ok += 1
                        refs_for_arm.append(str(export_path))
                        export_sid = _first_text(info.get("id"))
                        if export_sid and session_id and export_sid != session_id:
                            caveats.append("session export id differs from comparison session_id")
                        if export_sid:
                            session_task_map[export_sid] = task_id
                            task_link_bucket["session_ids"].add(export_sid)
            except (OSError, ValueError):
                caveats.append("session export JSON unreadable")
                session_export_status_assumed = False
        else:
            caveats.append("session export file missing; arm session link UNKNOWN")
            session_export_status_assumed = False
        if session_id:
            session_task_map[session_id] = task_id
            task_link_bucket["session_ids"].add(session_id)
        worktree_path = benchmark_root / "worktrees" / arm_id
        if worktree_path.is_dir():
            refs_for_arm.append(str(worktree_path))
            task_link_bucket["evidence_refs"].add(str(worktree_path))
        task_link_bucket["evidence_refs"].update(refs_for_arm)
        if candidate_sha:
            task_link_bucket["commit_shas"].add(candidate_sha)
            out["baseline_map"][candidate_sha] = baseline_sha
            out["candidate_task_map"].setdefault(candidate_sha, set()).add(task_id)
        tokens = arm.get("tokens") if isinstance(arm.get("tokens"), dict) else {}
        metrics: dict[str, dict[str, Any]] = {
            "wall_seconds": _bench_metric(
                "wall_seconds", _float_or_none(arm.get("wall_seconds")), "seconds",
                "Arm wall-clock duration from BENCH-06 comparison", refs_for_arm),
            "time_to_first_edit_seconds": _bench_metric(
                "time_to_first_edit_seconds", _float_or_none(arm.get("time_to_first_edit_seconds")), "seconds",
                "Time to first edit/write tool timestamp from BENCH-06 comparison", refs_for_arm),
            "tool_calls": _bench_metric(
                "tool_calls", _int_or_none(arm.get("tool_calls")), "calls",
                "Tool call count from BENCH-06 comparison", refs_for_arm),
            "messages": _bench_metric(
                "messages", _int_or_none(arm.get("messages")), "messages",
                "Message count from BENCH-06 comparison", refs_for_arm),
            "files_changed": _bench_metric(
                "files_changed", _int_or_none(arm.get("files_changed")), "files",
                "Changed files count from BENCH-06 comparison", refs_for_arm),
            "loc_added": _bench_metric(
                "loc_added", _int_or_none(arm.get("loc_added")), "lines",
                "LOC added from BENCH-06 comparison", refs_for_arm),
            "loc_deleted": _bench_metric(
                "loc_deleted", _int_or_none(arm.get("loc_deleted")), "lines",
                "LOC deleted from BENCH-06 comparison", refs_for_arm),
            "uncached_input_tokens": _bench_metric(
                "uncached_input_tokens", _int_or_none(tokens.get("uncached_input")), "tokens",
                "Uncached input tokens from BENCH-06 comparison", refs_for_arm),
            "output_tokens": _bench_metric(
                "output_tokens", _int_or_none(tokens.get("output")), "tokens",
                "Output tokens from BENCH-06 comparison", refs_for_arm),
            "reasoning_tokens": _bench_metric(
                "reasoning_tokens", _int_or_none(tokens.get("reasoning")), "tokens",
                "Reasoning tokens from BENCH-06 comparison", refs_for_arm),
            "cache_read_tokens": _bench_metric(
                "cache_read_tokens", _int_or_none(tokens.get("cache_read")), "tokens",
                "Cache read tokens from BENCH-06 comparison", refs_for_arm),
            "provider_cost_usd": _metric(
                "provider_cost_usd", "UNKNOWN", None, "USD",
                "Provider-reported actual cost; stored 0 is not verified billing",
                refs_for_arm,
                notes=["comparison stores provider_cost_reported=0; actual billing UNKNOWN"],
            ),
        }
        if tokens.get("total_combined_input_output_reasoning") is not None:
            metrics["total_combined_tokens"] = _bench_metric(
                "total_combined_tokens", _int_or_none(tokens.get("total_combined_input_output_reasoning")),
                "tokens", "Combined input+output+reasoning tokens from BENCH-06 comparison", refs_for_arm)
        oracle_obj = {
            "status": oracle_status,
            "passed": oracle_passed,
            "total": oracle_total,
        }
        if oracle_data.get("mandatory_checks") is not None or oracle_data.get("checks"):
            oracle_obj["mandatory_checks"] = oracle_data.get("mandatory_checks")
            oracle_obj["source_file"] = oracle_file_rel
        blind_obj = arm.get("blind_review") if isinstance(arm.get("blind_review"), dict) else {}
        if not blind_obj:
            blind_label = _first_text(arm.get("blind_label"))
            if blind_label and isinstance(blind_map.get(blind_label), dict):
                blind_obj = blind_map[blind_label]
        blind_record: dict[str, Any] = {}
        if blind_obj:
            blind_record = {
                "label": _first_text(blind_obj.get("label"), arm.get("blind_label")),
                "verdict": _first_text(blind_obj.get("verdict")),
                "rank": _int_or_none(blind_obj.get("rank")),
            }
            if arm.get("blind_review"):
                blind_record["label"] = _first_text(arm.get("blind_label"))
        else:
            caveats.append("blind review record missing")
        context_system = _first_text(arm.get("context_system")) or (
            BENCH_CONTEXT_SYSTEMS.get(arm_id, arm_id)
        )
        out["benchmarks"].append({
            "dataset_id": dataset_id,
            "task_id": task_id,
            "project_id": "X2B",
            "task_class": "DevOps",
            "secondary_task_classes": ["Backend"],
            "arm": arm_id,
            "context_system": context_system,
            "model_profile_id": profile_id,
            "baseline_sha": baseline_sha,
            "candidate_sha": candidate_sha,
            "session_ids": [session_id] if session_id else [],
            "role": "executor",
            "n_per_arm": 1,
            "metrics": {k: metrics[k] for k in sorted(metrics)},
            "oracle": oracle_obj,
            "blind_review": blind_record or None,
            "quality_verdict": "INSUFFICIENT_EVIDENCE",
            "resource_verdict": "INSUFFICIENT_EVIDENCE",
            "overall_verdict": "INSUFFICIENT_EVIDENCE",
            "caveats": sorted(set(caveats + caveats_global)),
            "evidence_refs": sorted(set(refs_for_arm)),
        })
        out["recorded_at_map"][(dataset_id, arm_id)] = generated_at
        # arm agent run (benchmark_arm) if session info or candidate available
        started_at = None
        ended_at = None
        if session_info:
            time_info = session_info.get("time") if isinstance(session_info.get("time"), dict) else {}
            started_at = _epoch_to_iso(time_info.get("created"), unit="ms")
            ended_at = _epoch_to_iso(time_info.get("updated"), unit="ms")
        run_id = f"benchmark:{dataset_id}:{arm_id}"
        run_prov = _provenance(
            "benchmark_x2b69", comparison_abs,
            "read-only BENCH-06 comparison arm as isolated benchmark agent run",
            observed, record_id=f"{dataset_id}:{arm_id}",
            observed_at=generated_at, confidence="PARSED",
        )
        out["agent_runs"].append({
            "run_id": run_id,
            "source": "benchmark_arm",
            "project_id": "X2B",
            "task_id": task_id,
            "root_session_id": session_id,
            "parent_run_id": None,
            "agent_key": f"benchmark_arm:executor:{profile_id or UNKNOWN}",
            "role": "executor",
            "status": "COMPLETED",
            "started_at": started_at,
            "ended_at": ended_at,
            "provenance": run_prov,
        })
        task_link_bucket["agent_run_ids"].add(run_id)
        # acceptance evidence: oracle + blind review
        recorded = _normalize_iso(
            oracle_data.get("checked_at_utc")
        ) or generated_at
        oracle_ev_id = f"bench:{task_id}:{arm_id}:oracle"
        out["acceptance_evidence"].append({
            "evidence_id": oracle_ev_id,
            "task_id": task_id,
            "project_id": "X2B",
            "kind": "oracle",
            "status": oracle_status,
            "source_sha": baseline_sha,
            "candidate_sha": candidate_sha,
            "session_ids": [session_id] if session_id else [],
            "model_profile_ids": [profile_id] if profile_id else [],
            "reviewer": None,
            "quality_receipt": None,
            "oracle": oracle_obj,
            "blind_review": None,
            "resource_metrics": None,
            "recorded_at": recorded,
            "evidence_refs": sorted(set(refs_for_arm)),
            "provenance": run_prov,
        })
        if blind_record:
            out["acceptance_evidence"].append({
                "evidence_id": f"bench:{task_id}:{arm_id}:blind-review",
                "task_id": task_id,
                "project_id": "X2B",
                "kind": "blind_review",
                "status": str(blind_record.get("verdict") or UNKNOWN),
                "source_sha": baseline_sha,
                "candidate_sha": candidate_sha,
                "session_ids": [session_id] if session_id else [],
                "model_profile_ids": [profile_id] if profile_id else [],
                "reviewer": {"kind": "independent_blind_review", "label": blind_record.get("label")},
                "quality_receipt": None,
                "oracle": None,
                "blind_review": blind_record,
                "resource_metrics": None,
                "recorded_at": generated_at,
                "evidence_refs": sorted(set(refs_for_arm)),
                "provenance": run_prov,
            })
    # comparison acceptance evidence
    comparison_prov = _provenance(
        "benchmark_x2b69", comparison_abs,
        "read-only BENCH-06 comparison dataset summary",
        observed, record_id=data.get("benchmark_id"), observed_at=generated_at,
        confidence="PARSED",
    )
    out["acceptance_evidence"].append({
        "evidence_id": f"bench:{task_id}:{dataset_id}:comparison",
        "task_id": task_id,
        "project_id": "X2B",
        "kind": "benchmark_comparison",
        "status": "SCREENING_N1",
        "source_sha": baseline_sha,
        "candidate_sha": None,
        "session_ids": sorted(task_link_bucket["session_ids"]),
        "model_profile_ids": sorted(task_link_bucket["model_profile_ids"]),
        "reviewer": None,
        "quality_receipt": None,
        "oracle": None,
        "blind_review": {
            "arms": sorted(
                (r.get("arm") for r in [a for a in arms if isinstance(a, dict)] if r.get("arm")),
            ),
            "verdicts": {
                str(a.get("arm")): (a.get("blind_review") or {}).get("verdict")
                for a in arms if isinstance(a, dict) and isinstance(a.get("blind_review"), dict)
            },
        },
        "resource_metrics": {
            "n_arms": len(arms),
            "n_per_arm": 1,
            "provider_cost_status": "UNKNOWN",
        },
        "recorded_at": generated_at,
        "evidence_refs": sorted(set(global_evidence + sorted(task_link_bucket["evidence_refs"]))),
        "provenance": comparison_prov,
    })
    out["session_task_map"].update(session_task_map)
    out["baseline_map"].update({
        sha: baseline for sha, baseline in list(out["baseline_map"].items()) if baseline
    })
    out["available"] = True
    out["evidence_refs"] = sorted(set(
        global_evidence
        + [str(benchmark_root / "evidence" / f"session-{str(a.get('arm'))}.json")
           for a in arms if (benchmark_root / "evidence" / f"session-{str(a.get('arm'))}.json").is_file()]
        + [str(p) for p in sorted((benchmark_root / "BENCH-06").glob("*"), key=lambda x: x.name) if p.is_file()]
        + [str(benchmark_root / "evidence" / f"oracle-{str(a.get('arm'))}.json")
           for a in arms if (benchmark_root / "evidence" / f"oracle-{str(a.get('arm'))}.json").is_file()]
    ))
    complete = (
        len(arms) > 0 and oracle_files_ok == oracle_files_expected
        and export_files_ok == len(arms) and session_export_status_assumed
    )
    status = "OK" if complete else "PARTIAL"
    detail = (
        f"schema={data.get('schema')}, dataset={dataset_id}, arms={len(arms)}, n_per_arm=1, "
        f"oracle files={oracle_files_ok}/{oracle_files_expected}, session exports={export_files_ok}/{len(arms)}; "
        "quality/resource/overall verdicts INSUFFICIENT_EVIDENCE; provider cost UNKNOWN; "
        "screening evidence only (not accepted task)"
    )
    out["source_rows"].append(_source_row(
        "benchmark_x2b69", "benchmark_dataset", str(comparison_path), status, observed,
        detail, freshness_seconds=_file_freshness(observed, comparison_path),
    ))
    # session exports source row (separate from local DB; never added to DB totals)
    if export_files_ok > 0:
        out["source_rows"].append(_source_row(
            "opencode_session_exports", "json_exports", str(benchmark_root / "evidence"),
            "OK" if export_files_ok == len(arms) else "PARTIAL", observed,
            f"{export_files_ok}/{len(arms)} session exports parsed read-only (metadata/usage only, "
            "no messages/titles emitted); used as benchmark evidence, not added to DB session totals",
        ))
    else:
        out["source_rows"].append(_source_row(
            "opencode_session_exports", "json_exports", str(benchmark_root / "evidence"),
            "PARTIAL" if arms else "MISSING", observed,
            "no benchmark session exports parsed; benchmark arm session links remain UNKNOWN",
        ))
    out["meta"] = {
        "dataset_id": dataset_id,
        "task_id": task_id,
        "framework_schema": data.get("schema"),
        "arms": len(arms),
        "n_per_arm": 1,
        "oracle_files_ok": oracle_files_ok,
        "export_files_ok": export_files_ok,
        "baseline_sha": baseline_sha,
    }
    return out


# ---------------------------------------------------------------------------
# Quality receipts
# ---------------------------------------------------------------------------


def _validate_quality_receipt(data: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["receipt must be a JSON object"]
    if data.get("schema") != QUALITY_SCHEMA:
        errors.append(f"unsupported schema {data.get('schema')!r}; expected {QUALITY_SCHEMA}")
    if not _first_text(data.get("task_id"), data.get("task")):
        if "task_id" not in data and "task" not in data:
            errors.append("missing required field: task_id")
        else:
            errors.append("task_id must be a non-empty string")
    if "project" not in data:
        errors.append("missing required field: project")
    elif not isinstance(data.get("project"), str) or not data.get("project", "").strip():
        errors.append("project must be a non-empty string")
    for field in ("source_sha", "candidate_sha"):
        if field not in data:
            errors.append(f"missing required field: {field}")
        else:
            value = data.get(field)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                errors.append(f"{field} must be a string or null")
    metrics = data.get("metrics")
    if "metrics" not in data:
        errors.append("missing required field: metrics")
    elif not isinstance(metrics, dict):
        errors.append("metrics must be an object")
    else:
        for qid in QUALITY_METRIC_IDS:
            if qid not in metrics:
                continue
            entry = metrics[qid]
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
        elif not isinstance(data.get(field), str) or data.get(field) not in allowed:
            errors.append(f"{field} invalid: {data.get(field)!r}")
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


def _empty_quality() -> dict[str, Any]:
    metrics: dict[str, dict[str, Any]] = {}
    for qid in QUALITY_METRIC_IDS:
        metrics[qid] = _metric(
            qid, "NOT_RUN", None, None,
            f"{qid} {QUALITY_METRIC_NAMES[qid]}: no verified engineering-quality receipt present",
            [],
            label=QUALITY_METRIC_NAMES[qid],
        )
    return {
        "receipt_count": 0,
        "metrics": metrics,
        "critical_gates": {
            gate: {"status": "NOT_RUN", "evidence": None} for gate in QUALITY_GATE_NAMES
        },
        "verdicts": {
            "quality_verdict": "NOT_RUN",
            "resource_verdict": "UNKNOWN",
            "overall_verdict": "NOT_RUN",
        },
    }


def _iter_quality_files(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    found: list[Path] = []
    try:
        for path in sorted(root.rglob("*.json"), key=lambda p: str(p)):
            try:
                rel = path.relative_to(root)
            except ValueError:
                continue
            if len(rel.parts) > 4:
                continue
            if len(found) >= 200:
                break
            found.append(path)
    except OSError:
        return found
    return found


def _collect_quality(
    repo_root: Path,
    workspace: Path,
    observed: str,
    quality_roots: list[Path] | None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "summary": _empty_quality(),
        "source_row": None,
        "evidence_refs": [],
        "receipt_paths": [],
        "valid_receipts": [],
        "task_acceptances": {},
        "recorded_at_map": {},
    }
    if quality_roots:
        roots = [Path(p) for p in quality_roots]
    else:
        roots = [
            repo_root / "docs" / "operations" / "quality",
            workspace / "quality",
            workspace / "benchmark",
            workspace / "benchmarks",
        ]
    scanned = 0
    valid: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []
    paths: list[str] = []
    existing_roots = 0
    for root in roots:
        if not root.exists():
            continue
        existing_roots += 1
        files = _iter_quality_files(root) if root.is_dir() else [root]
        for path in files:
            if not path.is_file():
                continue
            try:
                if path.stat().st_size > 2_000_000:
                    continue
            except OSError:
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                invalid.append({"path": str(path), "errors": [f"invalid JSON: {type(exc).__name__}"]})
                continue
            if not isinstance(data, dict) or data.get("schema") != QUALITY_SCHEMA:
                continue
            scanned += 1
            errors = _validate_quality_receipt(data)
            if errors:
                invalid.append({"path": str(path), "errors": errors})
                continue
            valid.append({"path": str(path), "data": data})
            paths.append(str(path))
    if existing_roots == 0:
        status = "MISSING"
        detail = (
            "no quality receipt root found (docs/operations/quality, workspace quality/benchmark "
            "roots absent); 0 alpha-wiki.engineering-quality.v1 receipts; values NOT_RUN/UNKNOWN"
        )
    elif scanned == 0 and not invalid:
        status = "OK"
        detail = "0 quality receipt JSON files matched alpha-wiki.engineering-quality.v1; values NOT_RUN/UNKNOWN"
    elif valid and invalid:
        status = "PARTIAL"
        detail = f"{len(valid)} valid, {len(invalid)} invalid quality receipt(s); invalid excluded"
    elif valid:
        status = "OK"
        detail = f"{len(valid)} valid quality receipt(s)"
    else:
        status = "PARTIAL"
        detail = f"0 valid, {len(invalid)} invalid quality receipt(s); invalid excluded"
    out["source_row"] = _source_row(
        "quality_receipts", "quality_receipts",
        str(roots[0]) if roots else None, status, observed, detail,
        freshness_seconds=_file_freshness(observed, roots[0] if roots and roots[0].exists() else None),
    )
    out["evidence_refs"] = sorted(paths)
    out["receipt_paths"] = sorted(paths)
    if valid:
        summary = _empty_quality()
        summary["receipt_count"] = len(valid)
        # metrics aggregation
        for qid in QUALITY_METRIC_IDS:
            statuses: dict[str, int] = {}
            receipt_ids: list[str] = []
            for item in valid:
                data = item["data"]
                entry = (data.get("metrics") or {}).get(qid)
                if isinstance(entry, dict):
                    st = str(entry.get("status") or "UNKNOWN").strip().upper()
                    if st not in QUALITY_METRIC_STATUSES:
                        st = "UNKNOWN"
                    statuses[st] = statuses.get(st, 0) + 1
                    if st in ("PASS", "PARTIAL", "FAIL"):
                        receipt_ids.append(str(data.get("task_id") or data.get("task")))
            measured = sum(statuses.get(k, 0) for k in ("PASS", "PARTIAL", "FAIL"))
            if measured == 0:
                summary["metrics"][qid] = _metric(
                    qid, "NOT_RUN", None, None,
                    f"{qid} {QUALITY_METRIC_NAMES[qid]}: no measured value in valid receipts",
                    paths, label=QUALITY_METRIC_NAMES[qid],
                )
            else:
                value_text = "; ".join(f"{k}={v}" for k, v in sorted(statuses.items()) if v)
                summary["metrics"][qid] = _metric(
                    qid, "VALUE" if measured == len(valid) else "PARTIAL",
                    value_text, "status_counts",
                    f"{qid} {QUALITY_METRIC_NAMES[qid]}: aggregated receipt status counts",
                    paths, label=QUALITY_METRIC_NAMES[qid],
                    sample_size=measured, denominator=len(valid),
                    notes=[f"measured receipts: {', '.join(sorted(set(receipt_ids)))}"],
                )
        for gate in QUALITY_GATE_NAMES:
            gate_statuses: list[str] = []
            evidence_refs: list[str] = []
            for item in valid:
                gates = item["data"].get("critical_gates")
                if isinstance(gates, dict) and isinstance(gates.get(gate), dict):
                    st = str(gates[gate].get("status") or "UNKNOWN").strip().upper()
                    if st in QUALITY_GATE_STATUSES:
                        gate_statuses.append(st)
                        evidence_refs.append(item["path"])
            if not gate_statuses:
                agg = "NOT_RUN"
            elif "FAIL" in gate_statuses:
                agg = "FAIL"
            elif all(st == "PASS" for st in gate_statuses):
                agg = "PASS"
            elif any(st == "UNKNOWN" for st in gate_statuses):
                agg = "UNKNOWN"
            elif all(st == "NOT_APPLICABLE" for st in gate_statuses):
                agg = "NOT_APPLICABLE"
            elif any(st == "NOT_RUN" for st in gate_statuses):
                agg = "NOT_RUN"
            else:
                agg = "UNKNOWN"
            summary["critical_gates"][gate] = {
                "status": agg,
                "evidence": ", ".join(sorted(set(evidence_refs))) or None,
            }
        q_verdicts = [str(item["data"].get("quality_verdict")) for item in valid]
        r_verdicts = [str(item["data"].get("resource_verdict")) for item in valid]
        o_verdicts = [str(item["data"].get("verdict")) for item in valid]
        critical_fail = any(
            g["status"] == "FAIL" for g in summary["critical_gates"].values()
        )
        if critical_fail or "REJECT" in o_verdicts:
            qv = "FAIL" if critical_fail or "FAIL" in q_verdicts else (
                "PARTIAL" if "PARTIAL" in q_verdicts else "INSUFFICIENT_EVIDENCE")
            rv = "UNKNOWN" if not r_verdicts else (
                "PASS" if all(v == "PASS" for v in r_verdicts) else
                "PARTIAL" if "PARTIAL" in r_verdicts else
                "FAIL" if "FAIL" in r_verdicts else "UNKNOWN")
            overall = "REJECT"
        else:
            qv = (
                "PASS" if q_verdicts and all(v == "PASS" for v in q_verdicts) else
                "PARTIAL" if "PARTIAL" in q_verdicts else
                "FAIL" if "FAIL" in q_verdicts else
                "BLOCKED" if "BLOCKED" in q_verdicts else
                "INSUFFICIENT_EVIDENCE"
            )
            rv = (
                "PASS" if r_verdicts and all(v == "PASS" for v in r_verdicts) else
                "PARTIAL" if "PARTIAL" in r_verdicts else
                "FAIL" if "FAIL" in r_verdicts else
                "INSUFFICIENT_EVIDENCE" if "INSUFFICIENT_EVIDENCE" in r_verdicts else "UNKNOWN"
            )
            overall = (
                "ACCEPT" if all(v == "ACCEPT" for v in o_verdicts) and qv == "PASS" else
                "REWORK" if "REWORK" in o_verdicts else
                "REJECT" if "REJECT" in o_verdicts else
                "BLOCKED" if "BLOCKED" in o_verdicts else
                "INSUFFICIENT_EVIDENCE"
            )
        summary["verdicts"] = {
            "quality_verdict": qv,
            "resource_verdict": rv,
            "overall_verdict": overall,
        }
        out["summary"] = summary
        out["valid_receipts"] = valid
        for item in valid:
            data = item["data"]
            task_id = _first_text(data.get("task_id"), data.get("task"))
            if task_id and data.get("verdict") == "ACCEPT" and data.get("quality_verdict") == "PASS":
                out["task_acceptances"][task_id] = str(item["path"])
            out["recorded_at_map"][task_id or item["path"]] = _normalize_iso(
                data.get("generated_at_utc") or data.get("recorded_at_utc")
            ) or observed
    return out


# ---------------------------------------------------------------------------
# Git collector
# ---------------------------------------------------------------------------


_GIT_CATEGORY_EXTENSIONS = {
    "source": {
        ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs",
        ".java", ".kt", ".rb", ".c", ".cc", ".cpp", ".h", ".hpp", ".cs",
        ".php", ".swift", ".css", ".scss", ".html", ".vue", ".svelte", ".sh",
    },
}
_LOCKFILES = {
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock",
    "uv.lock", "cargo.lock", "go.sum", "gemfile.lock", "composer.lock",
}


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["LC_ALL"] = "C"
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        env.pop(key, None)
    return env


def _run_git(repo: Path, args: list[str], timeout: float = 10.0) -> tuple[str | None, bytes | None, str]:
    command = ["git", "-C", str(repo), "--no-optional-locks", *args]
    try:
        result = subprocess.run(
            command, capture_output=True, timeout=timeout, env=_git_env(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, None, f"{type(exc).__name__}: {_sanitize(exc, 160)}"
    if result.returncode != 0:
        error = result.stderr.decode("utf-8", "replace").strip() or f"git exit {result.returncode}"
        return None, None, _sanitize(error, 200)
    return result.stdout.decode("utf-8", "replace"), result.stdout, ""


def _run_git_text(repo: Path, args: list[str], timeout: float = 10.0) -> tuple[str | None, str]:
    text, _, error = _run_git(repo, args, timeout=timeout)
    return text, error


def _parse_porcelain_counts(raw: bytes) -> dict[str, int]:
    tokens = raw.split(b"\0")
    counts = {"entries": 0, "staged": 0, "modified": 0, "untracked": 0, "conflicted": 0, "deleted": 0}
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if not token or len(token) < 3:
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
        if x in ("R", "C") or y in ("R", "C"):
            if index < len(tokens):
                index += 1
    return counts


def _git_file_category(path: str) -> str:
    low = path.lower().strip("/")
    name = low.rsplit("/", 1)[-1]
    if name in _LOCKFILES or name.endswith(".lock") or name.endswith("-lock.json"):
        return "lockfiles"
    if (
        low.startswith(("dist/", "build/", "generated/", "coverage/"))
        or "/dist/" in low or "/build/" in low
        or ".min.js" in low or ".min.css" in low or low.endswith(".snap")
    ):
        return "generated"
    if (
        "test" in low.split("/")[-1].lower()
        or low.startswith(("tests/", "test/", "__tests__/"))
        or "/tests/" in low or "/test/" in low
        or low.endswith((".test.py", ".test.js", ".test.ts", ".spec.ts", ".spec.js"))
    ):
        return "tests"
    if (
        low.startswith(("docs/", "doc/"))
        or low.endswith((".md", ".mdx", ".rst", ".txt"))
        or name in ("readme", "license", "changelog")
    ):
        return "docs"
    if (
        low.startswith(("infra/", ".github/", ".gitlab/", "ci/", "deploy/", "ops/"))
        or ".gitlab-ci" in low or "dockerfile" in name or name in ("makefile", "justfile", "jenkinsfile")
        or low.startswith("scripts/ci/")
    ):
        return "ci_infra"
    ext = "." + name.rsplit(".", 1)[-1] if "." in name else ""
    if ext in _GIT_CATEGORY_EXTENSIONS["source"]:
        return "source"
    if ext in (".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env") or name.startswith("."):
        return "config"
    return "other"


def _empty_files() -> dict[str, int]:
    return {"created": 0, "modified": 0, "deleted": 0, "renamed": 0, "total": 0}


def _empty_loc() -> dict[str, int]:
    return {"added": 0, "deleted": 0, "binary_files": 0}


def _diff_stats(repo: Path, sha: str, base: str | None) -> tuple[dict[str, Any], dict[str, Any], dict[str, dict[str, int]], dict[str, int], str | None]:
    files = _empty_files()
    loc = _empty_loc()
    categories: dict[str, dict[str, int]] = {}
    if base:
        ns_out, ns_err = _run_git_text(repo, ["diff", "--name-status", base, sha])
        num_out, num_err = _run_git_text(repo, ["diff", "--numstat", base, sha])
    else:
        ns_out, ns_err = _run_git_text(
            repo, ["diff-tree", "--root", "--no-commit-id", "--name-status", "-r", sha])
        num_out, num_err = _run_git_text(
            repo, ["diff-tree", "--root", "--no-commit-id", "--numstat", "-r", sha])
    error = None
    if ns_out is None or num_out is None:
        error = ns_err or num_err or "git diff failed"
        return files, loc, categories, {"added": 0, "deleted": 0}, error
    for line in ns_out.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status = parts[0].strip()
        path = parts[-1].strip()
        if status.startswith("R"):
            files["renamed"] += 1
        elif status.startswith("C"):
            files["modified"] += 1
        elif status.startswith("A"):
            files["created"] += 1
        elif status.startswith("D"):
            files["deleted"] += 1
        elif status.startswith(("M", "T")):
            files["modified"] += 1
        else:
            files["modified"] += 1
        files["total"] += 1
        cat = _git_file_category(path)
        categories.setdefault(cat, {"added": 0, "deleted": 0})
    for line in num_out.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        added_s, deleted_s, path = parts[0], parts[1], parts[-1].strip()
        if "=>" in path:
            path = path.split("=>")[-1].strip().strip("{}")
        cat = _git_file_category(path)
        bucket = categories.setdefault(cat, {"added": 0, "deleted": 0})
        if added_s == "-" or deleted_s == "-":
            loc["binary_files"] += 1
            continue
        if added_s.isdigit():
            loc["added"] += int(added_s)
            bucket["added"] += int(added_s)
        if deleted_s.isdigit():
            loc["deleted"] += int(deleted_s)
            bucket["deleted"] += int(deleted_s)
    return files, loc, categories, {"added": 0, "deleted": 0}, error


def _discover_repo_specs(
    repo_root: Path,
    workspace: Path,
    benchmark_root: Path | None,
    extra_repos: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(project: str, name: str, path: Path) -> None:
        try:
            key = str(path.resolve())
        except OSError:
            key = os.path.abspath(str(path))
        if key in seen or not path.is_dir():
            return
        seen.add(key)
        specs.append({"project": project, "name": name, "path": path})

    default_checkout = False
    try:
        default_checkout = repo_root.resolve() == Path(__file__).resolve().parents[1].resolve()
    except OSError:
        default_checkout = False
    add("Alpha-Wiki", repo_root.name or "alpha-wiki-creator", repo_root)
    worktrees_out, _ = _run_git_text(repo_root, ["worktree", "list", "--porcelain"])
    if worktrees_out:
        blocks: list[tuple[str, bool]] = []
        current_path = ""
        prunable = False
        for line in worktrees_out.splitlines() + [""]:
            if line.startswith("worktree "):
                if current_path:
                    blocks.append((current_path, prunable))
                current_path = line[len("worktree "):].strip()
                prunable = False
            elif line.strip() == "prunable":
                prunable = True
        for wt_path, is_prunable in sorted(blocks):
            if is_prunable:
                continue
            candidate = Path(wt_path)
            if candidate.is_dir() and str(candidate.resolve()) != str(repo_root.resolve()):
                label = f"{candidate.parent.name}/{candidate.name}" if candidate.name == "worktree" else (
                    f"worktree:{candidate.name}"
                )
                add("Alpha-Wiki", label, candidate)
    if default_checkout and DEFAULT_X2B_CHECKOUT.is_dir():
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
            wt = child / "wt"
            if wt.is_dir() and (wt / ".git").exists():
                add("X2B", f"work/{child.name}/wt", wt)
                added += 1
            elif child.name.startswith("main-") and (child / ".git").exists():
                add("X2B", f"work/{child.name}", child)
                added += 1
    a4_base = workspace.parent / "a4-4prime-real-task-20261223"
    for name, folder in (
        ("4prime-app", "app"), ("4prime-design-system", "design-system"), ("4prime-site", "site"),
    ):
        candidate = a4_base / folder
        if candidate.is_dir() and (candidate / ".git").exists():
            add("4Prime", name, candidate)
    if default_checkout and DEFAULT_AI_INFRA_REPO.is_dir():
        add("AI-Infra", "ai-infra-market", DEFAULT_AI_INFRA_REPO)
    if benchmark_root is not None and (benchmark_root / "worktrees").is_dir():
        try:
            for child in sorted((benchmark_root / "worktrees").iterdir(), key=lambda p: p.name)[:10]:
                if child.is_dir() and (child / ".git").exists():
                    add("X2B", f"benchmark-{child.name}", child)
        except OSError:
            pass
    for spec in extra_repos or []:
        if isinstance(spec, dict) and spec.get("path"):
            add(
                str(spec.get("project") or "UNKNOWN"),
                str(spec.get("name") or Path(spec["path"]).name),
                Path(spec["path"]),
            )
    specs.sort(key=lambda s: (PROJECT_ORDER.get(s.get("project", ""), 99), str(s.get("path"))))
    return specs


def _inspect_repo_head(spec: dict[str, Any]) -> dict[str, Any]:
    path = Path(spec["path"])
    record: dict[str, Any] = {
        "spec": spec,
        "status": "OK",
        "error": None,
        "repository": None,
        "head_sha": None,
        "branch": None,
        "dirty_entries": None,
        "commit": None,
    }
    if not path.is_dir():
        record["status"] = "MISSING"
        record["error"] = "repository path not found"
        return record
    if not (path / ".git").exists():
        record["status"] = "NOT_GIT"
        record["error"] = ".git marker not found"
        return record
    common_out, common_err = _run_git_text(
        path, ["rev-parse", "--path-format=absolute", "--git-common-dir"])
    if common_out is None:
        common_out, common_err = _run_git_text(path, ["rev-parse", "--git-common-dir"])
    if common_out:
        common_path = Path(common_out.strip())
        if not common_path.is_absolute():
            common_path = (path / common_path).resolve()
        repository = common_path.parent if common_path.name == ".git" else common_path
        record["repository"] = str(repository)
    else:
        record["repository"] = str(path.resolve())
    head_out, head_err = _run_git_text(path, ["rev-parse", "HEAD"])
    if head_out is None:
        record["status"] = "ERROR"
        record["error"] = f"git rev-parse HEAD failed: {head_err}"
        return record
    head_sha = head_out.strip()
    record["head_sha"] = head_sha
    branch_out, _ = _run_git_text(path, ["rev-parse", "--abbrev-ref", "HEAD"])
    record["branch"] = branch_out.strip() if branch_out else None
    raw_status, _, _ = _run_git(path, ["status", "--porcelain=v1", "-z", "--untracked-files=normal"])
    if raw_status is not None:
        counts = _parse_porcelain_counts(raw_status.encode("utf-8", "replace"))
        record["dirty_entries"] = counts["entries"]
    meta_out, meta_err = _run_git_text(path, ["show", "-s", "--format=%H%x1f%P%x1f%cI%x1f%s", "HEAD"])
    if meta_out is None:
        record["status"] = "PARTIAL"
        record["error"] = f"git show failed: {meta_err}"
        return record
    parts = meta_out.strip().split("\x1f")
    if len(parts) >= 4:
        sha = parts[0].strip()
        parents = [p for p in parts[1].split() if _SHA40_RE.match(p)]
        record["commit"] = {
            "sha": sha,
            "parents": parents,
            "committed_at": _normalize_iso(parts[2].strip()) or parts[2].strip(),
            "subject": _sanitize(parts[3], 200),
        }
    return record


def _collect_git(
    repo_root: Path,
    workspace: Path,
    benchmark_root: Path | None,
    observed: str,
    baseline_map: dict[str, str | None],
    candidate_task_map: dict[str, set[str]],
    extra_repos: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    specs = _discover_repo_specs(repo_root, workspace, benchmark_root, extra_repos)
    out: dict[str, Any] = {
        "commits": [],
        "source_row": None,
        "available": False,
        "repo_project_map": {},
        "evidence_refs": [],
        "meta": {},
    }
    if not specs:
        out["source_row"] = _source_row(
            "git_local", "git", None, "MISSING", observed,
            "no local repositories configured; commit metrics UNKNOWN",
        )
        return out
    records: list[dict[str, Any]] = []
    if len(specs) > 1:
        with ThreadPoolExecutor(max_workers=min(4, len(specs))) as pool:
            records = list(pool.map(_inspect_repo_head, specs))
    else:
        records = [_inspect_repo_head(specs[0])]
    ok_records = [r for r in records if r["status"] in ("OK", "PARTIAL") and r.get("commit")]
    # group by repository + sha
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for record in ok_records:
        commit = record["commit"]
        repository = record["repository"]
        sha = commit["sha"]
        key = (repository, sha)
        bucket = grouped.setdefault(key, {
            "repository": repository,
            "commit": commit,
            "worktrees": [],
            "dirty_worktrees": 0,
            "branch": None,
            "branches": set(),
            "project_ids": set(),
            "repo_path": Path(record["spec"]["path"]),
        })
        bucket["worktrees"].append(str(record["spec"]["path"]))
        bucket["project_ids"].add(str(record["spec"]["project"]))
        if record.get("dirty_entries"):
            bucket["dirty_worktrees"] += 1
        if record.get("branch"):
            bucket["branches"].add(str(record["branch"]))
            if bucket["branch"] is None or str(record["branch"]) < bucket["branch"]:
                bucket["branch"] = str(record["branch"])
    commits: list[dict[str, Any]] = []
    stats_errors: list[str] = []
    repo_project_map: dict[str, set[str]] = {}
    for (repository, sha), bucket in sorted(grouped.items()):
        commit = bucket["commit"]
        base = baseline_map.get(sha)
        if base is None and commit["parents"]:
            base = commit["parents"][0]
        files, loc, categories, _, diff_err = _diff_stats(bucket["repo_path"], sha, base)
        if diff_err:
            stats_errors.append(f"{repository}:{sha[:8]}: {diff_err}")
            files_obj = {
                "created": None, "modified": None, "deleted": None,
                "renamed": None, "total": None,
            }
            loc_obj = {"added": None, "deleted": None, "binary_files": None}
            category_obj = None
        else:
            files_obj = files
            loc_obj = loc
            category_obj = {k: categories[k] for k in sorted(categories)}
        task_ids = sorted(candidate_task_map.get(sha, set()))
        project_ids = sorted(bucket["project_ids"])
        repo_project_map.setdefault(repository, set()).update(project_ids)
        prov = _provenance(
            "git_local", bucket["worktrees"][0],
            "read-only git show/diff --name-status/--numstat; no fetch/checkout",
            observed, record_id=sha,
            observed_at=_normalize_iso(commit["committed_at"]),
            confidence="EXACT",
        )
        entity: dict[str, Any] = {
            "commit_id": f"{repository}:{sha}",
            "repository": repository,
            "sha": sha,
            "parents": commit["parents"],
            "branch": bucket["branch"],
            "worktrees": sorted(bucket["worktrees"]),
            "project_ids": project_ids,
            "dirty_worktrees": bucket["dirty_worktrees"],
            "committed_at": commit["committed_at"],
            "subject": commit["subject"],
            "task_ids": task_ids,
            "files": files_obj,
            "loc": loc_obj,
            "evidence_refs": sorted(bucket["worktrees"]),
            "provenance": prov,
        }
        if category_obj is not None:
            entity["category_breakdown"] = category_obj
        commits.append(entity)
    commits.sort(key=lambda c: c["commit_id"])
    ok_count = len(ok_records)
    failures = [r for r in records if r["status"] not in ("OK", "PARTIAL")]
    if ok_count == 0:
        status = "ERROR"
        detail = f"0/{len(records)} repositories readable"
    elif failures or stats_errors:
        status = "PARTIAL"
        detail = (
            f"{ok_count}/{len(records)} repositories readable, {len(commits)} unique commits, "
            f"{len(stats_errors)} diff stat error(s)"
        )
    else:
        status = "OK"
        detail = (
            f"{ok_count}/{len(records)} repositories readable, {len(commits)} unique commits "
            "(HEAD/candidate commits sampled; not full history), diff stats exact; read-only no fetch"
        )
    dirty = sum(int(r.get("dirty_entries") or 0) for r in records if r.get("dirty_entries"))
    if dirty:
        detail += f"; {dirty} dirty entries observed across worktrees (not mixed into commit stats)"
    out["commits"] = commits
    out["available"] = ok_count > 0
    out["repo_project_map"] = {k: sorted(v) for k, v in sorted(repo_project_map.items())}
    out["evidence_refs"] = sorted(set(
        str(r["spec"]["path"]) for r in records if r["status"] in ("OK", "PARTIAL")
    ))
    out["source_row"] = _source_row(
        "git_local", "git",
        ", ".join(str(r["spec"]["path"]) for r in records[:2]) if records else None,
        status, observed, detail,
        freshness_seconds=None,
    )
    out["meta"] = {
        "repositories": len(records),
        "readable": ok_count,
        "commits": len(commits),
        "dirty_entries": dirty,
        "stats_errors": stats_errors,
    }
    return out


# ---------------------------------------------------------------------------
# GitLab optional live + offline pipeline
# ---------------------------------------------------------------------------


def _glab_api(endpoint: str, timeout: float = 10.0) -> tuple[Any | None, str | None]:
    glab = shutil.which("glab")
    if not glab:
        return None, "glab CLI not found"
    env = os.environ.copy()
    if DEFAULT_GLAB_CONFIG.is_dir() and "GLAB_CONFIG_DIR" not in env:
        env["GLAB_CONFIG_DIR"] = str(DEFAULT_GLAB_CONFIG)
    try:
        completed = subprocess.run(
            [glab, "api", endpoint],
            capture_output=True, text=True, timeout=timeout, env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"{type(exc).__name__}: {_sanitize(exc, 160)}"
    if completed.returncode != 0:
        return None, f"glab exit {completed.returncode}: {_sanitize(completed.stderr or completed.stdout, 200)}"
    try:
        return json.loads(completed.stdout), None
    except ValueError as exc:
        return None, f"glab response not JSON: {type(exc).__name__}"


def _collect_gitlab(
    workspace: Path,
    observed: str,
    live: bool,
    existing_mrs: list[dict[str, Any]],
    existing_pipelines: list[dict[str, Any]],
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "merge_requests": [],
        "pipelines": [],
        "source_rows": [],
        "evidence_files": [],
        "available": bool(existing_mrs or existing_pipelines),
        "live": False,
    }
    offline_files: list[str] = []
    # workspace pipeline.json (offline CI snapshot)
    ws_pipeline_path = workspace / "pipeline.json"
    if ws_pipeline_path.is_file():
        try:
            data = json.loads(ws_pipeline_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("id") is not None and isinstance(data.get("sha"), str) and _SHA40_RE.match(data["sha"]):
                prov = _provenance(
                    "gitlab_evidence_snapshots", str(ws_pipeline_path),
                    "read-only local CI pipeline snapshot", observed,
                    record_id=data.get("id"),
                    observed_at=_normalize_iso(data.get("finished_at")),
                    confidence="PARSED",
                )
                out["pipelines"].append({
                    "project_id": "X2B",
                    "pipeline_id": str(data.get("id")),
                    "sha": data["sha"],
                    "ref": _first_text(data.get("ref")),
                    "status": str(data.get("status") or UNKNOWN),
                    "source": _first_text(data.get("source")),
                    "created_at": _normalize_iso(data.get("created_at")),
                    "finished_at": _normalize_iso(data.get("finished_at")),
                    "duration_seconds": _int_or_none(data.get("duration")),
                    "mr_iid": None,
                    "provenance": prov,
                })
                offline_files.append(str(ws_pipeline_path))
        except (OSError, ValueError):
            pass
    if live:
        mrs: list[dict[str, Any]] = []
        pipelines: list[dict[str, Any]] = []
        errors: list[str] = []
        fetched_mrs = 0
        for project_numeric, project_name in GITLAB_LIVE_PROJECTS:
            endpoint = (
                f"projects/{project_numeric}/merge_requests?"
                "state=opened&per_page=10&order_by=updated_at&sort=desc"
            )
            data, error = _glab_api(endpoint, timeout=8.0)
            if data is None:
                errors.append(f"project {project_numeric}: {error}")
                continue
            if not isinstance(data, list):
                errors.append(f"project {project_numeric}: unexpected MR list response")
                continue
            for mr in sorted(
                (m for m in data if isinstance(m, dict)),
                key=lambda m: int(m.get("iid") or 0),
            ):
                iid = _int_or_none(mr.get("iid"))
                head_sha = _first_text(mr.get("sha"))
                if iid is None or not (isinstance(head_sha, str) and _SHA40_RE.match(head_sha)):
                    continue
                fetched_mrs += 1
                web_url = _first_text(mr.get("web_url")) or ""
                repo_match = re.match(r"https?://[^/]+/(.+?)/-/merge_requests/", web_url)
                repository = repo_match.group(1) if repo_match else f"gitlab-project-{project_numeric}"
                source_branch = _first_text(mr.get("source_branch"))
                task_ids = []
                if source_branch:
                    for found in re.findall(r"(X2B-\d+|BENCH-\d+|A4-\d+)", source_branch, flags=re.I):
                        task_ids.append(found.upper())
                prov = _provenance(
                    "gitlab_api_readonly",
                    f"https://gitlab.com/api/v4/projects/{project_numeric}/merge_requests/{iid}",
                    "glab api GET only (no writes)",
                    observed, record_id=iid,
                    observed_at=_normalize_iso(mr.get("updated_at")),
                    confidence="INFERRED" if task_ids else "EXACT",
                )
                head_pipeline = mr.get("head_pipeline") if isinstance(mr.get("head_pipeline"), dict) else None
                pipeline_id = str(head_pipeline.get("id")) if head_pipeline and head_pipeline.get("id") is not None else None
                mrs.append({
                    "project_id": project_name,
                    "repository": repository,
                    "iid": iid,
                    "state": str(mr.get("state") or UNKNOWN),
                    "draft": bool(mr.get("draft") or mr.get("work_in_progress")),
                    "source_branch": source_branch,
                    "target_branch": _first_text(mr.get("target_branch")),
                    "head_sha": head_sha,
                    "created_at": _normalize_iso(mr.get("created_at")) or observed,
                    "updated_at": _normalize_iso(mr.get("updated_at")),
                    "merged_at": _normalize_iso(mr.get("merged_at")),
                    "pipeline_id": pipeline_id,
                    "task_ids": sorted(set(task_ids)),
                    "provenance": prov,
                })
                # bounded pipeline read per MR
                pdata, perror = _glab_api(
                    f"projects/{project_numeric}/merge_requests/{iid}/pipelines?per_page=5",
                    timeout=8.0,
                )
                if isinstance(pdata, list):
                    for item in sorted(
                        (p for p in pdata if isinstance(p, dict)),
                        key=lambda p: int(p.get("id") or 0),
                    ):
                        pid = _int_or_none(item.get("id"))
                        psha = _first_text(item.get("sha"))
                        if pid is None or not (isinstance(psha, str) and _SHA40_RE.match(psha)):
                            continue
                        pprov = _provenance(
                            "gitlab_api_readonly",
                            f"https://gitlab.com/api/v4/projects/{project_numeric}/pipelines/{pid}",
                            "glab api GET only (no writes)",
                            observed, record_id=pid,
                            observed_at=_normalize_iso(item.get("finished_at") or item.get("updated_at")),
                            confidence="EXACT",
                        )
                        pipelines.append({
                            "project_id": project_name,
                            "pipeline_id": str(pid),
                            "sha": psha,
                            "ref": _first_text(item.get("ref")),
                            "status": str(item.get("status") or UNKNOWN),
                            "source": _first_text(item.get("source")),
                            "created_at": _normalize_iso(item.get("created_at")),
                            "finished_at": _normalize_iso(item.get("finished_at") or item.get("updated_at")),
                            "duration_seconds": _int_or_none(item.get("duration")),
                            "mr_iid": iid,
                            "provenance": pprov,
                        })
                    if pipeline_id is None and pipelines:
                        # choose latest pipeline matching head sha if available
                        matching = [p for p in pipelines if p["project_id"] == project_name
                                    and p["sha"] == head_sha and p["mr_iid"] == iid]
                        if matching:
                            mrs[-1]["pipeline_id"] = matching[-1]["pipeline_id"]
                elif perror:
                    errors.append(f"MR !{iid} pipelines: {perror}")
        if errors:
            out["source_rows"].append(_source_row(
                "gitlab_api_readonly", "api_readonly", "https://gitlab.com/api/v4",
                "PARTIAL" if fetched_mrs else "UNKNOWN", observed,
                f"read-only GET fetched {fetched_mrs} MRs; errors: " + "; ".join(_sanitize(e, 200) for e in errors[:3]),
                auth_status="AUTHORIZED_READ_ONLY (glab config dir used)" if fetched_mrs else "UNKNOWN",
            ))
        else:
            out["source_rows"].append(_source_row(
                "gitlab_api_readonly", "api_readonly", "https://gitlab.com/api/v4",
                "OK", observed,
                f"read-only GET fetched {fetched_mrs} opened MRs and {len(pipelines)} pipelines; no writes",
                auth_status="AUTHORIZED_READ_ONLY (glab config dir used)",
            ))
        out["merge_requests"] = mrs
        out["pipelines"] = pipelines
        out["live"] = fetched_mrs > 0
        out["available"] = out["available"] or bool(mrs or pipelines)
    else:
        out["source_rows"].append(_source_row(
            "gitlab_api_readonly", "api_readonly", "https://gitlab.com/api/v4",
            "NOT_RUN", observed,
            "live GitLab read not enabled (--gitlab-live); no network call made; offline evidence used if present",
            auth_status="NOT_QUERIED",
        ))
    if offline_files:
        out["evidence_files"] = sorted(set(offline_files))
        out["source_rows"].append(_source_row(
            "gitlab_evidence_snapshots", "evidence", ", ".join(sorted(set(offline_files))),
            "OK", observed,
            f"{len(existing_mrs)} offline MR snapshot(s), {len(existing_pipelines) + len(out['pipelines'])} offline pipeline snapshot(s) "
            "(A4 evidence + workspace pipeline.json); live MR/pipeline state depends on --gitlab-live",
        ))
    elif existing_mrs or existing_pipelines:
        out["source_rows"].append(_source_row(
            "gitlab_evidence_snapshots", "evidence", None, "OK", observed,
            f"{len(existing_mrs)} offline MR snapshot(s), {len(existing_pipelines)} offline pipeline snapshot(s) from A4 evidence",
        ))
    # merge offline A4 evidence + workspace pipeline with live (dedupe MR project:iid, pipeline project:id)
    mr_map: dict[tuple[str, int], dict[str, Any]] = {}
    for item in existing_mrs + out["merge_requests"]:
        mr_map[(item["project_id"], item["iid"])] = item
    pipe_map: dict[tuple[str, str], dict[str, Any]] = {}
    for item in existing_pipelines + out["pipelines"]:
        pipe_map[(item["project_id"], item["pipeline_id"])] = item
    out["merge_requests"] = [mr_map[k] for k in sorted(mr_map)]
    out["pipelines"] = [pipe_map[k] for k in sorted(pipe_map)]
    out["available"] = bool(out["merge_requests"] or out["pipelines"])
    return out


# ---------------------------------------------------------------------------
# final assembly helpers
# ---------------------------------------------------------------------------


def _final_bool(status: str | None) -> bool:
    return status in ("OK", "PARTIAL", "STALE")


def _source_ok(source_map: dict[str, dict[str, Any]], source_id: str) -> bool:
    row = source_map.get(source_id)
    return bool(row and row.get("status") in ("OK", "PARTIAL", "STALE"))


def _source_status(source_map: dict[str, dict[str, Any]], source_id: str) -> str:
    row = source_map.get(source_id)
    return str(row.get("status")) if row else "MISSING"


# ---------------------------------------------------------------------------
# lineage + metrics
# ---------------------------------------------------------------------------


def _build_lineage(entities: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str, str, str]] = set()

    def add(
        from_type: str, from_id: str, to_type: str, to_id: str,
        relation: str, link_status: str, provenance: dict[str, Any] | None = None,
    ) -> None:
        key = (from_type, from_id, to_type, to_id, relation, link_status)
        if key in seen:
            return
        seen.add(key)
        item: dict[str, Any] = {
            "from_type": from_type,
            "from_id": from_id,
            "to_type": to_type,
            "to_id": to_id,
            "relation": relation,
            "link_status": link_status,
        }
        if provenance:
            item["provenance"] = provenance
        edges.append(item)

    project_ids = {p["project_id"] for p in entities["projects"]}
    task_ids = {t["task_id"] for t in entities["tasks"]}
    run_ids = {r["run_id"] for r in entities["agent_runs"]}
    session_ids = {s["session_id"] for s in entities["sessions"]}
    model_ids = {m["profile_id"] for m in entities["models"]}
    commit_ids = {c["commit_id"] for c in entities["commits"]}
    commits_by_sha: dict[str, list[dict[str, Any]]] = {}
    for commit in entities["commits"]:
        commits_by_sha.setdefault(commit["sha"], []).append(commit)

    def mr_entity_id(mr: dict[str, Any]) -> str:
        return f"{mr['project_id']}:!{mr['iid']}"

    def pipe_entity_id(p: dict[str, Any]) -> str:
        return f"{p['project_id']}:{p['pipeline_id']}"

    for project in entities["projects"]:
        pid = project["project_id"]
        for task in entities["tasks"]:
            if task["project_id"] == pid:
                add("project", pid, "task", task["task_id"], "contains_task", "EXPLICIT", task["provenance"])
        for session in entities["sessions"]:
            if session.get("project_id") == pid:
                add("project", pid, "session", session["session_id"], "project_attribution", "EXPLICIT", session["provenance"])
        for run in entities["agent_runs"]:
            if run.get("project_id") == pid:
                add("project", pid, "agent_run", run["run_id"], "project_attribution", "EXPLICIT", run["provenance"])
        for commit in entities["commits"]:
            if pid in (commit.get("project_ids") or []):
                add("project", pid, "commit", commit["commit_id"], "repository_commit", "EXPLICIT", commit["provenance"])
        for mr in entities["merge_requests"]:
            if mr["project_id"] == pid:
                add("project", pid, "merge_request", mr_entity_id(mr), "project_merge_request", "EXPLICIT", mr["provenance"])
        for pipeline in entities["pipelines"]:
            if pipeline["project_id"] == pid:
                add("project", pid, "pipeline", pipe_entity_id(pipeline), "project_pipeline", "EXPLICIT", pipeline["provenance"])

    # tasks
    for task in entities["tasks"]:
        tid = task["task_id"]
        links = task.get("links") or {}
        if links.get("session_ids"):
            for sid in links["session_ids"]:
                if sid in session_ids:
                    add("task", tid, "session", sid, "task_session", "EXPLICIT", task["provenance"])
                else:
                    add("task", tid, "session", "UNKNOWN", "task_session", "UNKNOWN")
        else:
            add("task", tid, "session", "UNKNOWN", "task_session", "UNKNOWN")
        if links.get("commit_shas"):
            for sha in links["commit_shas"]:
                found = commits_by_sha.get(sha)
                if found:
                    for commit in found:
                        add("task", tid, "commit", commit["commit_id"], "task_candidate_commit", "EXPLICIT", commit["provenance"])
                else:
                    add("task", tid, "commit", "UNKNOWN", "task_candidate_commit", "UNKNOWN")
        else:
            add("task", tid, "commit", "UNKNOWN", "task_candidate_commit", "UNKNOWN")
        if links.get("merge_request_iids"):
            for iid_s in links["merge_request_iids"]:
                try:
                    iid = int(str(iid_s).lstrip("!"))
                except ValueError:
                    continue
                for mr in entities["merge_requests"]:
                    if mr["project_id"] == task["project_id"] and mr["iid"] == iid:
                        link_status = "INFERRED" if mr["provenance"].get("confidence") == "INFERRED" else "EXPLICIT"
                        add("task", tid, "merge_request", mr_entity_id(mr), "task_merge_request", link_status, mr["provenance"])
        else:
            add("task", tid, "merge_request", "UNKNOWN", "task_merge_request", "UNKNOWN")
        if links.get("quality_receipts"):
            for receipt_ref in links["quality_receipts"]:
                add("task", tid, "acceptance_evidence", receipt_ref, "quality_receipt", "EXPLICIT")
        if links.get("agent_run_ids"):
            for rid in links["agent_run_ids"]:
                if rid in run_ids:
                    run = next(r for r in entities["agent_runs"] if r["run_id"] == rid)
                    add("task", tid, "agent_run", rid, "executes_task", "EXPLICIT", run["provenance"])
        else:
            add("task", tid, "agent_run", "UNKNOWN", "executes_task", "UNKNOWN")
        if links.get("pipeline_ids"):
            for pid_s in links["pipeline_ids"]:
                for p in entities["pipelines"]:
                    if p["project_id"] == task["project_id"] and p["pipeline_id"] == str(pid_s):
                        add("task", tid, "pipeline", pipe_entity_id(p), "task_pipeline", "EXPLICIT", p["provenance"])

    # runs
    for run in entities["agent_runs"]:
        rid = run["run_id"]
        if run.get("task_id"):
            add("task", run["task_id"], "agent_run", rid, "executes_task", "EXPLICIT", run["provenance"])
        root_sid = run.get("root_session_id")
        if run["source"] == "opencode" and rid.startswith("opencode-job:"):
            # child session may be absent if job childSessionID null; use UNKNOWN
            child_linked = False
            for session in entities["sessions"]:
                if session.get("parent_session_id") == root_sid and session["task_id"] == run.get("task_id"):
                    # not enough to know exact child id; skip unless root_session exists
                    break
            if root_sid and root_sid in session_ids:
                # job run attaches to parent/root session; child id unknown if not stored
                add("agent_run", rid, "session", root_sid, "parent_session", "EXPLICIT", run["provenance"])
            else:
                add("agent_run", rid, "session", "UNKNOWN", "parent_session", "UNKNOWN")
            continue
        if root_sid and root_sid in session_ids:
            relation = "benchmark_arm_session" if run["source"] == "benchmark_arm" else "uses_session"
            add("agent_run", rid, "session", root_sid, relation, "EXPLICIT", run["provenance"])
        elif root_sid:
            add("agent_run", rid, "session", "UNKNOWN", "uses_session", "UNKNOWN")
        else:
            add("agent_run", rid, "session", "UNKNOWN", "uses_session", "UNKNOWN")
        if run.get("parent_run_id") and run["parent_run_id"] in run_ids:
            add("agent_run", run["parent_run_id"], "agent_run", rid, "parent_run", "EXPLICIT", run["provenance"])

    # sessions
    for session in entities["sessions"]:
        sid = session["session_id"]
        tid = session.get("task_id")
        if tid and tid in task_ids:
            add("task", tid, "session", sid, "task_session", "EXPLICIT", session["provenance"])
        elif not tid:
            add("task", "UNKNOWN", "session", sid, "task_session", "UNKNOWN")
        profile = session.get("model_profile_id")
        if profile and profile in model_ids:
            add("session", sid, "model", profile, "uses_model", "EXPLICIT", session["provenance"])
        else:
            add("session", sid, "model", "UNKNOWN", "uses_model", "UNKNOWN")
        parent_sid = session.get("parent_session_id")
        if parent_sid and parent_sid in session_ids:
            relation = "forked_from" if session.get("relation") == "fork" else "child_session"
            add("session", parent_sid, "session", sid, relation, "EXPLICIT", session["provenance"])
        for evidence in entities["acceptance_evidence"]:
            if sid in (evidence.get("session_ids") or []):
                add("session", sid, "acceptance_evidence", evidence["evidence_id"], "evidenced_by", "EXPLICIT", evidence["provenance"])

    # commits -> MR/pipeline by exact sha
    for commit in entities["commits"]:
        sha = commit["sha"]
        for mr in entities["merge_requests"]:
            if mr["head_sha"] == sha:
                add("commit", commit["commit_id"], "merge_request", mr_entity_id(mr), "merge_request_head", "EXPLICIT", mr["provenance"])
        for pipeline in entities["pipelines"]:
            if pipeline["sha"] == sha:
                add("commit", commit["commit_id"], "pipeline", pipe_entity_id(pipeline), "pipeline_sha", "EXPLICIT", pipeline["provenance"])
        for evidence in entities["acceptance_evidence"]:
            if evidence.get("candidate_sha") == sha:
                add("commit", commit["commit_id"], "acceptance_evidence", evidence["evidence_id"], "evidenced_by", "EXPLICIT", evidence["provenance"])

    # MR -> pipeline
    for mr in entities["merge_requests"]:
        linked_any = False
        for pipeline in entities["pipelines"]:
            if pipeline["project_id"] != mr["project_id"]:
                continue
            if pipeline["pipeline_id"] == mr.get("pipeline_id") or (
                pipeline.get("mr_iid") == mr["iid"]
            ):
                add("merge_request", mr_entity_id(mr), "pipeline", pipe_entity_id(pipeline), "mr_pipeline", "EXPLICIT", pipeline["provenance"])
                linked_any = True
        if not linked_any:
            add("merge_request", mr_entity_id(mr), "pipeline", "UNKNOWN", "mr_pipeline", "UNKNOWN")

    # task -> acceptance evidence; model -> evidence
    for evidence in entities["acceptance_evidence"]:
        add("task", evidence["task_id"], "acceptance_evidence", evidence["evidence_id"], "task_acceptance_evidence", "EXPLICIT", evidence["provenance"])
        for model_id in evidence.get("model_profile_ids") or []:
            if model_id in model_ids:
                add("model", model_id, "acceptance_evidence", evidence["evidence_id"], "evidenced_by", "EXPLICIT", evidence["provenance"])
        if evidence.get("candidate_sha"):
            for commit in commits_by_sha.get(evidence["candidate_sha"], []):
                add("commit", commit["commit_id"], "acceptance_evidence", evidence["evidence_id"], "evidenced_by", "EXPLICIT", evidence["provenance"])

    # tasks without linked runs/MR/commit already explicit UNKNOWN edges above.
    edges.sort(key=lambda e: (
        e["from_type"], e["from_id"], e["to_type"], e["to_id"], e["relation"], e["link_status"]
    ))
    return edges


def _aggregate_usage(
    sessions: list[dict[str, Any]],
    field: str,
    *,
    any_source_ok: bool,
    source_partial: bool,
    evidence_refs: list[str],
) -> tuple[Any, str, int | None, int | None, list[str]]:
    values = [
        s["usage"][field] for s in sessions
        if isinstance(s.get("usage"), dict) and isinstance(s["usage"].get(field), int)
    ]
    unknown = len(sessions) - len(values)
    if values:
        status = "VALUE" if unknown == 0 and not source_partial else "PARTIAL"
        notes = []
        if unknown:
            notes.append(f"{unknown} session(s) excluded as UNKNOWN for {field}; not zero-filled")
        if source_partial:
            notes.append("at least one source is PARTIAL; measured values only")
        return sum(values), status, len(values), len(sessions), notes
    if any_source_ok and not sessions:
        return 0, ("VALUE" if not source_partial else "PARTIAL"), 0, 0, ["no sessions in current filter"]
    if any_source_ok and unknown == 0 and sessions:
        return 0, "VALUE", 0, len(sessions), []
    return None, "UNKNOWN", None, len(sessions), ["no measured usage values; missing source/usage is UNKNOWN not 0"]


def _aggregate_cost(
    sessions: list[dict[str, Any]],
    *,
    any_source_ok: bool,
    evidence_refs: list[str],
) -> tuple[Any, str, int | None, int | None, list[str]]:
    reported = [
        s["reported_cost"]["value"] for s in sessions
        if isinstance(s.get("reported_cost"), dict)
        and s["reported_cost"].get("status") == "REPORTED"
        and isinstance(s["reported_cost"].get("value"), (int, float))
        and not isinstance(s["reported_cost"].get("value"), bool)
    ]
    total = len(sessions)
    if reported:
        unknown = total - len(reported)
        status = "PARTIAL" if unknown or not any_source_ok else "VALUE"
        notes = [
            f"reported cost present for {len(reported)}/{total} sessions; "
            f"{unknown} stored-0/absent treated UNKNOWN (not $0)",
            "provider billing receipts UNAVAILABLE; actual billed cost UNKNOWN",
        ]
        return round(float(sum(reported)), 8), status, len(reported), total, notes
    if any_source_ok and total == 0:
        return 0, "VALUE", 0, 0, ["no sessions in current filter"]
    return None, "UNKNOWN", 0, total, [
        "no session has reported provider cost; stored 0/absent is UNKNOWN not $0",
        "provider billing receipts UNAVAILABLE; actual billed cost UNKNOWN",
    ]


def _build_metrics(
    state: dict[str, Any],
    source_map: dict[str, dict[str, Any]],
    entities: dict[str, list[dict[str, Any]]],
    evidence_refs: list[str],
    *,
    role_filter: list[str] | None = None,
) -> dict[str, Any]:
    sessions = entities["sessions"]
    runs = entities["agent_runs"]
    tasks = entities["tasks"]
    commits = entities["commits"]
    mrs = entities["merge_requests"]
    pipelines = entities["pipelines"]
    models = entities["models"]
    benchmarks = state["benchmarks"]

    opencode_ok = _source_ok(source_map, "opencode_local_db")
    codex_ok = _source_ok(source_map, "codex_local_state")
    codex_files_partial = _source_status(source_map, "codex_session_files") not in ("OK",)
    any_session_source_ok = opencode_ok or codex_ok
    git_ok = _source_ok(source_map, "git_local")
    benchmark_ok = bool(state["avail"]["benchmark"])
    quality_receipts = state["quality"]["receipt_count"]
    quality_refs = state["quality"].get("evidence_refs") or [str(state["paths"]["repo_root"] / "docs" / "operations" / "quality")]
    opencode_ref = str(state["paths"]["opencode_db"])
    codex_ref = str(state["paths"]["codex_db"])
    codex_sessions_ref = str(state["paths"]["codex_sessions"])
    benchmark_refs = state["benchmark"]["evidence_refs"] if state.get("benchmark") else []
    xplan_refs = state["xplan"].get("evidence_refs") or []

    partial_source = not opencode_ok or not codex_ok or codex_files_partial
    usage_refs = [opencode_ref, codex_ref, codex_sessions_ref]

    overview: dict[str, dict[str, Any]] = {}
    agents: dict[str, dict[str, Any]] = {}
    code: dict[str, dict[str, Any]] = {}
    models_group: dict[str, dict[str, Any]] = {}

    # --- tasks / acceptance
    if tasks:
        accepted_count = sum(1 for t in tasks if t.get("accepted") is True)
        board_done = sum(1 for t in tasks if t.get("state") == "DONE")
        overview["accepted_tasks"] = _metric(
            "accepted_tasks", "PARTIAL", accepted_count, "tasks",
            "Tasks with explicit verified acceptance evidence (quality receipt ACCEPT/PASS); board Done excluded",
            quality_refs + xplan_refs,
            label="Verified accepted tasks",
            sample_size=len(tasks), denominator=len(tasks),
            notes=[f"{board_done} board-Done task(s) are not counted as verified accepted; no accepted quality receipt" if quality_receipts == 0 else f"valid quality receipts: {quality_receipts}"],
        )
        overview["board_done_tasks"] = _metric(
            "board_done_tasks", "VALUE" if _source_ok(source_map, "xplan_snapshots") else "PARTIAL",
            board_done, "tasks",
            "Tasks whose X-Plan column is Done/completedAt (board state only, not verified acceptance)",
            xplan_refs,
            label="Board Done tasks", sample_size=len(tasks), denominator=len(tasks),
        )
    else:
        overview["accepted_tasks"] = _metric(
            "accepted_tasks", "UNKNOWN", None, "tasks",
            "Tasks with explicit verified acceptance evidence",
            quality_refs + xplan_refs, label="Verified accepted tasks",
            notes=["no task source available or no tasks in filter"],
        )
        overview["board_done_tasks"] = _metric(
            "board_done_tasks", "UNKNOWN", None, "tasks",
            "Tasks whose X-Plan column is Done/completedAt", xplan_refs,
            label="Board Done tasks", notes=["X-Plan snapshot unavailable"],
        )
    overview["first_pass_acceptance"] = _metric(
        "first_pass_acceptance", "NOT_RUN", None, "ratio",
        "Accepted on first full verification without substantive rework (Q02); requires quality receipts",
        quality_refs, label="First-pass acceptance",
        notes=["no verified quality receipts / review history; UT quality NOT_RUN"],
    )
    if quality_receipts == 0:
        overview["accepted_tasks"]["notes"] = sorted(set(
            overview["accepted_tasks"].get("notes", []) + ["quality receipts absent; accepted count derived from explicit task links only"]
        ))

    # --- agent runs / sessions / unique agents
    completed_runs = sum(1 for r in runs if r["status"] == "COMPLETED")
    running_runs = sum(1 for r in runs if r["status"] == "RUNNING")
    active_root_runs = sum(1 for r in runs if r["status"] == "RUNNING" and r["run_id"].startswith("opencode-root:"))
    running_jobs = sum(1 for r in runs if r["status"] == "RUNNING" and r["run_id"].startswith("opencode-job:"))
    if any_session_source_ok or runs:
        overview["completed_agent_runs"] = _metric(
            "completed_agent_runs", "PARTIAL", completed_runs, "runs",
            "Agent runs with explicit terminal completion evidence (benchmark arms only; IDLE/ARCHIVED not equated to COMPLETED)",
            benchmark_refs + [opencode_ref, codex_ref],
            label="Completed agent runs", sample_size=len(runs), denominator=len(runs),
            notes=["OpenCode/Codex terminal completion not recorded; only benchmark arm runs have explicit completion evidence"],
        )
        overview["active_agent_runs"] = _metric(
            "active_agent_runs", "VALUE" if opencode_ok else "PARTIAL", running_runs, "runs",
            "RUNNING agent-run records (OpenCode roots with active jobs + running subagent jobs)",
            [opencode_ref], label="Active agent runs", sample_size=len(runs), denominator=len(runs),
            notes=[f"opencode active root runs={active_root_runs}; running subagent jobs={running_jobs}"],
        )
    else:
        overview["completed_agent_runs"] = _metric(
            "completed_agent_runs", "UNKNOWN", None, "runs",
            "Agent runs with explicit terminal completion evidence", benchmark_refs + [opencode_ref, codex_ref],
            label="Completed agent runs", notes=["session/run sources unavailable"],
        )
        overview["active_agent_runs"] = _metric(
            "active_agent_runs", "UNKNOWN", None, "runs",
            "RUNNING agent-run records", [opencode_ref], label="Active agent runs",
            notes=["OpenCode DB unavailable"],
        )
    session_agent_keys: set[str] = set()
    for session in sessions:
        session_agent_keys.add(
            f"{session['source']}:{session.get('agent_kind') or UNKNOWN}:{session.get('model_profile_id') or UNKNOWN}"
        )
    for run in runs:
        if run["source"] == "benchmark_arm":
            session_agent_keys.add(run.get("agent_key") or "")
    session_agent_keys.discard("")
    opencode_agent_keys = sorted(k for k in session_agent_keys if k.startswith("opencode:"))
    codex_agent_keys = sorted(k for k in session_agent_keys if k.startswith("codex:"))
    if any_session_source_ok or runs:
        overview["unique_agents"] = _metric(
            "unique_agents", "PARTIAL" if partial_source else "VALUE", len(session_agent_keys), "agent_profiles",
            "Distinct source:agent_kind:model_profile profiles; not session/run counts and not benchmark arms",
            [opencode_ref, codex_ref], label="Unique agent profiles",
            notes=[
                f"opencode profiles={len(opencode_agent_keys)}",
                f"codex profiles={len(codex_agent_keys)} (nickname-based; not comparable to OpenCode)",
            ],
        )
    else:
        overview["unique_agents"] = _metric(
            "unique_agents", "UNKNOWN", None, "agent_profiles",
            "Distinct source:agent_kind:model_profile profiles", [opencode_ref, codex_ref],
            label="Unique agent profiles", notes=["session sources unavailable"],
        )
    if any_session_source_ok:
        overview["sessions_total"] = _metric(
            "sessions_total", "PARTIAL" if partial_source else "VALUE", len(sessions), "sessions",
            "Canonical deduped sessions (OpenCode session_v2 + Codex threads; legacy duplicates dropped)",
            usage_refs, label="Sessions total", sample_size=len(sessions), denominator=len(sessions),
            notes=[
                f"opencode={sum(1 for s in sessions if s['source']=='opencode')}",
                f"codex={sum(1 for s in sessions if s['source']=='codex')}",
            ],
        )
    else:
        overview["sessions_total"] = _metric(
            "sessions_total", "UNKNOWN", None, "sessions",
            "Canonical deduped sessions", usage_refs, label="Sessions total",
            notes=["OpenCode/Codex sources unavailable"],
        )
    if opencode_ok:
        open_sessions = [s for s in sessions if s["source"] == "opencode"]
        open_roots = sum(1 for s in open_sessions if s["relation"] in ("root", "fork"))
        open_children = len(open_sessions) - open_roots
        overview["opencode_sessions"] = _metric(
            "opencode_sessions", "VALUE", len(open_sessions), "sessions",
            "OpenCode session_v2 sessions (legacy duplicate session rows dropped)", [opencode_ref],
            label="OpenCode sessions", sample_size=len(open_sessions), denominator=len(open_sessions),
        )
        overview["opencode_root_sessions"] = _metric(
            "opencode_root_sessions", "VALUE", open_roots, "sessions",
            "OpenCode root/fork-root sessions", [opencode_ref], label="OpenCode root sessions",
            sample_size=open_roots, denominator=len(open_sessions),
        )
        overview["opencode_child_sessions"] = _metric(
            "opencode_child_sessions", "VALUE", open_children, "sessions",
            "OpenCode child/grandchild subagent sessions", [opencode_ref], label="OpenCode child sessions",
            sample_size=open_children, denominator=len(open_sessions),
        )
        running_job_count = sum(1 for r in runs if r["run_id"].startswith("opencode-job:") and r["status"] == "RUNNING")
        overview["running_subagent_jobs"] = _metric(
            "running_subagent_jobs", "VALUE", running_job_count, "jobs",
            "Live OpenCode job rows with status='running' and kind='subagent' (shell jobs excluded from agent counts)",
            [opencode_ref], label="Running subagent jobs",
            notes=[
                f"legacy duplicates dropped={state['opencode']['meta'].get('legacy_duplicates_dropped', 0)}",
                f"running shell jobs excluded={state['opencode']['meta'].get('running_shell_jobs', 0)}",
            ],
        )
    else:
        for mid, unit, definition in (
            ("opencode_sessions", "sessions", "OpenCode session_v2 sessions"),
            ("opencode_root_sessions", "sessions", "OpenCode root/fork-root sessions"),
            ("opencode_child_sessions", "sessions", "OpenCode child/grandchild sessions"),
            ("running_subagent_jobs", "jobs", "Running OpenCode subagent jobs"),
        ):
            overview[mid] = _metric(mid, "UNKNOWN", None, unit, definition, [opencode_ref],
                                    notes=["OpenCode DB unavailable"])
    if codex_ok:
        codex_sessions = [s for s in sessions if s["source"] == "codex"]
        overview["codex_threads"] = _metric(
            "codex_threads", "VALUE", len(codex_sessions), "threads",
            "Codex threads from local state DB (sessions; not proof of active/completed run)",
            [codex_ref], label="Codex threads", sample_size=len(codex_sessions),
            denominator=len(codex_sessions),
            notes=["spawn edges not treated as liveness; threads.tokens_used excluded"],
        )
    else:
        overview["codex_threads"] = _metric(
            "codex_threads", "UNKNOWN", None, "threads",
            "Codex threads from local state DB", [codex_ref], label="Codex threads",
            notes=["Codex state DB unavailable"],
        )

    # --- tokens overview
    for field, label in (
        ("input_tokens", "tokens_input"),
        ("output_tokens", "tokens_output"),
        ("reasoning_tokens", "tokens_reasoning"),
        ("cache_read_tokens", "tokens_cache_read"),
        ("cache_write_tokens", "tokens_cache_write"),
    ):
        value, status, sample, denom, notes = _aggregate_usage(
            sessions, field, any_source_ok=any_session_source_ok,
            source_partial=partial_source, evidence_refs=usage_refs,
        )
        overview[label] = _metric(
            label, status, value, "tokens",
            f"Sum of canonical session {field} where measured; missing/unknown excluded, never zero-filled; "
            "OpenCode session_v2 own rows + Codex per-response token_usage_record",
            usage_refs, label=label, sample_size=sample, denominator=denom,
            secondary=True, notes=notes,
        )
    cost_value, cost_status, cost_sample, cost_denom, cost_notes = _aggregate_cost(
        sessions, any_source_ok=any_session_source_ok, evidence_refs=usage_refs,
    )
    overview["provider_cost_usd"] = _metric(
        "provider_cost_usd", cost_status, cost_value, "USD",
        "Sum of provider-reported session cost only where reported (>0); stored 0/absent treated UNKNOWN; actual billing UNKNOWN",
        usage_refs + [str(state["paths"]["repo_root"] / "docs" / "operations" / "CONTROL_CENTER.md")],
        label="Provider cost (reported, partial)", sample_size=cost_sample,
        denominator=cost_denom, secondary=True, notes=cost_notes,
    )
    if git_ok:
        overview["commits"] = _metric(
            "commits", "VALUE", len(commits), "commits",
            "Unique repo:sha40 commits observed at local HEAD/candidate checkouts (deduped across worktrees; not full history)",
            state["git"].get("evidence_refs") or [], label="Commits observed",
            sample_size=len(commits), denominator=len(commits), secondary=True,
            notes=[state["git"]["source_row"]["detail"] if state["git"].get("source_row") else ""],
        )
    else:
        overview["commits"] = _metric(
            "commits", "UNKNOWN", None, "commits",
            "Unique repo:sha40 commits observed at local HEAD/candidate checkouts",
            state["git"].get("evidence_refs") or [], label="Commits observed",
            notes=["git source unavailable"],
        )
    if mrs or pipelines or state["gitlab"]["available"]:
        mr_status = "VALUE" if state["gitlab"]["live"] else "PARTIAL"
        overview["merge_requests"] = _metric(
            "merge_requests", mr_status, len(mrs), "merge_requests",
            "MR lifecycle records from read-only GitLab API or offline evidence snapshots",
            [str(state["paths"]["workspace"] / "pipeline.json")] + state["a4"].get("evidence_refs", []),
            label="Merge requests observed", sample_size=len(mrs), denominator=len(mrs),
            notes=["live GitLab read disabled; offline evidence snapshots only" if not state["gitlab"]["live"] else "live GitLab GET enabled"],
        )
        overview["pipelines"] = _metric(
            "pipelines", mr_status, len(pipelines), "pipelines",
            "Pipeline records keyed by project:pipeline_id from read-only GitLab API or offline snapshots",
            [str(state["paths"]["workspace"] / "pipeline.json")] + state["a4"].get("evidence_refs", []),
            label="Pipelines observed", sample_size=len(pipelines), denominator=len(pipelines),
            notes=["live GitLab read disabled; offline evidence snapshots only" if not state["gitlab"]["live"] else "live GitLab GET enabled"],
        )
    else:
        overview["merge_requests"] = _metric(
            "merge_requests", "UNKNOWN", None, "merge_requests",
            "MR lifecycle records from read-only GitLab API or offline evidence snapshots",
            state["a4"].get("evidence_refs", []), label="Merge requests observed",
            notes=["no MR source available"],
        )
        overview["pipelines"] = _metric(
            "pipelines", "UNKNOWN", None, "pipelines",
            "Pipeline records from read-only GitLab API or offline snapshots",
            state["a4"].get("evidence_refs", []), label="Pipelines observed",
            notes=["no pipeline source available"],
        )
    overview["deployments"] = _metric(
        "deployments", "UNKNOWN", None, "deployments",
        "Deployment receipts/status per environment; live Railway/Temporal blocked EX-02 in audit",
        [str(state["paths"]["repo_root"] / "docs" / "operations" / "READINESS_GATES.md")],
        label="Deployments", notes=["no verified local deployment snapshot; live EX-02 blocked; not queried"],
    )

    # --- Agents group
    if any_session_source_ok or runs:
        agents["active_agent_runs"] = dict(overview["active_agent_runs"])
        agents["active_agent_runs"]["id"] = "active_agent_runs"
        agents["completed_agent_runs"] = dict(overview["completed_agent_runs"])
        agents["completed_agent_runs"]["id"] = "completed_agent_runs"
        agents["sessions_total"] = dict(overview["sessions_total"])
        agents["sessions_total"]["id"] = "sessions_total"
        agents["runs_total"] = _metric(
            "runs_total", "PARTIAL" if partial_source else "VALUE", len(runs), "runs",
            "Agent run records (OpenCode roots + running subagent jobs + Codex threads + benchmark arms)",
            [opencode_ref, codex_ref] + benchmark_refs, label="Agent runs total",
            sample_size=len(runs), denominator=len(runs),
            notes=[f"opencode={sum(1 for r in runs if r['source']=='opencode')}",
                   f"codex={sum(1 for r in runs if r['source']=='codex')}",
                   f"benchmark_arm={sum(1 for r in runs if r['source']=='benchmark_arm')}"],
        )
        agents["unique_agents"] = dict(overview["unique_agents"])
        agents["unique_agents"]["id"] = "unique_agents"
        agents["unique_agents"]["sample_size"] = len(session_agent_keys)
        agents["unique_agents"]["denominator"] = len(sessions)
    else:
        for mid, unit, definition in (
            ("active_agent_runs", "runs", "RUNNING agent-run records"),
            ("completed_agent_runs", "runs", "Completed agent runs with explicit evidence"),
            ("sessions_total", "sessions", "Sessions total"),
            ("runs_total", "runs", "Agent run records"),
            ("unique_agents", "agent_profiles", "Unique agent profiles"),
        ):
            agents[mid] = _metric(mid, "UNKNOWN", None, unit, definition,
                                  [opencode_ref, codex_ref], notes=["session/run sources unavailable"])
    if opencode_ok:
        agents["opencode_root_sessions"] = dict(overview["opencode_root_sessions"])
        agents["opencode_root_sessions"]["id"] = "opencode_root_sessions"
        agents["opencode_child_sessions"] = dict(overview["opencode_child_sessions"])
        agents["opencode_child_sessions"]["id"] = "opencode_child_sessions"
        agents["running_subagent_jobs"] = dict(overview["running_subagent_jobs"])
        agents["running_subagent_jobs"]["id"] = "running_subagent_jobs"
        agents["active_root_runs"] = _metric(
            "active_root_runs", "VALUE", active_root_runs, "runs",
            "OpenCode root/fork sessions with status RUNNING due to active job",
            [opencode_ref], label="Active OpenCode root runs", sample_size=active_root_runs,
        )
        agents["recovery"] = _metric(
            "recovery", "UNKNOWN", None, "runs",
            "Runs resumed/retried after failure/timeout; requires verified recovery receipts/attempts",
            [opencode_ref], label="Recovery",
            notes=["resume_attempts/idle_outcome fields not treated as verified recovery receipts"],
        )
    agents["accepted_tasks"] = dict(overview["accepted_tasks"])
    agents["accepted_tasks"]["id"] = "accepted_tasks"
    agents["context_retention"] = _metric(
        "context_retention", "NOT_RUN", None, "probe",
        "Q07/Q08/Q15 context retention/accuracy/continuity from longitudinal S1-S6 probes; not a token proxy",
        [str(state["paths"]["repo_root"] / "docs" / "operations" / "LONGITUDINAL_BENCHMARK.md")],
        label="Context retention", notes=["no longitudinal probe receipts"],
    )
    agents["rework_iterations"] = _metric(
        "rework_iterations", "NOT_RUN", None, "iterations",
        "Q09 post-review correction cycles from quality/review history", quality_refs,
        label="Rework iterations", notes=["no quality/review history receipts"],
    )
    agents["operator_interventions"] = _metric(
        "operator_interventions", "NOT_RUN", None, "interventions",
        "Q13 count/reasons of repeated owner interventions", quality_refs,
        label="Operator interventions", notes=["no operator intervention log/receipt"],
    )

    # --- Code group
    if git_ok:
        measured_commits = [c for c in commits if isinstance(c.get("loc"), dict) and c["loc"].get("added") is not None]
        loc_added = sum(c["loc"]["added"] for c in measured_commits)
        loc_deleted = sum(c["loc"]["deleted"] for c in measured_commits)
        binary_files = sum(c["loc"].get("binary_files") or 0 for c in measured_commits)
        files_created = sum((c["files"].get("created") or 0) for c in commits if c["files"].get("created") is not None)
        files_modified = sum((c["files"].get("modified") or 0) for c in commits if c["files"].get("modified") is not None)
        files_deleted = sum((c["files"].get("deleted") or 0) for c in commits if c["files"].get("deleted") is not None)
        files_renamed = sum((c["files"].get("renamed") or 0) for c in commits if c["files"].get("renamed") is not None)
        files_total = sum((c["files"].get("total") or 0) for c in commits if c["files"].get("total") is not None)
        stats_partial = len(measured_commits) < len(commits)
        git_refs = state["git"].get("evidence_refs", [])
        code["commits"] = _metric(
            "commits", "VALUE", len(commits), "commits",
            "Unique repo:sha40 commits observed at local HEAD/candidate checkouts (deduped across worktrees)",
            git_refs, label="Commits", sample_size=len(commits), denominator=len(commits),
        )
        code["files_total"] = _metric(
            "files_total", "PARTIAL" if stats_partial else "VALUE", files_total, "files",
            "Total changed files across observed commits (git diff --name-status exact baseline/commit)",
            git_refs, sample_size=len(measured_commits), denominator=len(commits),
        )
        for mid, value in (
            ("files_created", files_created), ("files_modified", files_modified),
            ("files_deleted", files_deleted), ("files_renamed", files_renamed),
        ):
            code[mid] = _metric(
                mid, "PARTIAL" if stats_partial else "VALUE", value, "files",
                f"{mid.replace('files_', '').capitalize()} files across observed commits", git_refs,
                sample_size=len(measured_commits), denominator=len(commits),
            )
        code["loc_added"] = _metric(
            "loc_added", "PARTIAL" if stats_partial else "VALUE", loc_added, "lines",
            "LOC added across observed commits (git diff --numstat; binary excluded/counted separately)",
            git_refs, sample_size=len(measured_commits), denominator=len(commits),
        )
        code["loc_deleted"] = _metric(
            "loc_deleted", "PARTIAL" if stats_partial else "VALUE", loc_deleted, "lines",
            "LOC deleted across observed commits (git diff --numstat)", git_refs,
            sample_size=len(measured_commits), denominator=len(commits),
        )
        code["binary_files"] = _metric(
            "binary_files", "PARTIAL" if stats_partial else "VALUE", binary_files, "files",
            "Binary files in observed commit diffs (git numstat '-' entries)", git_refs,
            sample_size=len(measured_commits), denominator=len(commits),
        )
    else:
        for mid, unit, definition in (
            ("commits", "commits", "Unique repo:sha40 commits observed"),
            ("files_total", "files", "Changed files across observed commits"),
            ("files_created", "files", "Created files across observed commits"),
            ("files_modified", "files", "Modified files across observed commits"),
            ("files_deleted", "files", "Deleted files across observed commits"),
            ("files_renamed", "files", "Renamed files across observed commits"),
            ("loc_added", "lines", "LOC added across observed commits"),
            ("loc_deleted", "lines", "LOC deleted across observed commits"),
            ("binary_files", "files", "Binary files across observed commits"),
        ):
            code[mid] = _metric(mid, "UNKNOWN", None, unit, definition,
                                state["git"].get("evidence_refs", []), notes=["git source unavailable"])
    if state["gitlab"]["available"] or mrs or pipelines:
        mr_refs = [str(state["paths"]["workspace"] / "pipeline.json")] + state["a4"].get("evidence_refs", [])
        mr_status = "VALUE" if state["gitlab"]["live"] else "PARTIAL"
        code["merge_requests_total"] = _metric(
            "merge_requests_total", mr_status, len(mrs), "merge_requests",
            "MR records observed (read-only GitLab GET and/or offline snapshots)", mr_refs,
            sample_size=len(mrs), denominator=len(mrs),
            notes=["offline evidence snapshots only; live GitLab read not enabled" if not state["gitlab"]["live"] else "live GitLab GET"],
        )
        code["merge_requests_open"] = _metric(
            "merge_requests_open", mr_status, sum(1 for m in mrs if m["state"] == "opened"), "merge_requests",
            "MRs currently opened (not merged/accepted)", mr_refs,
            sample_size=len(mrs), denominator=len(mrs),
        )
        code["merge_requests_draft"] = _metric(
            "merge_requests_draft", mr_status, sum(1 for m in mrs if m["draft"]), "merge_requests",
            "Draft MRs observed", mr_refs, sample_size=len(mrs), denominator=len(mrs),
        )
        code["merge_requests_merged"] = _metric(
            "merge_requests_merged", mr_status, sum(1 for m in mrs if m["merged_at"]), "merge_requests",
            "Merged MRs observed (merge is not verified task acceptance)", mr_refs,
            sample_size=len(mrs), denominator=len(mrs),
        )
        code["pipelines_total"] = _metric(
            "pipelines_total", mr_status, len(pipelines), "pipelines",
            "Pipeline records observed keyed by project:pipeline_id", mr_refs,
            sample_size=len(pipelines), denominator=len(pipelines),
        )
        code["pipelines_success"] = _metric(
            "pipelines_success", mr_status, sum(1 for p in pipelines if p["status"] == "success"), "pipelines",
            "Pipelines with status success", mr_refs,
            sample_size=len(pipelines), denominator=len(pipelines),
        )
        code["pipelines_failed"] = _metric(
            "pipelines_failed", mr_status, sum(1 for p in pipelines if p["status"] == "failed"), "pipelines",
            "Pipelines with status failed", mr_refs,
            sample_size=len(pipelines), denominator=len(pipelines),
        )
        durations = [p["duration_seconds"] for p in pipelines if isinstance(p.get("duration_seconds"), int)]
        if durations:
            code["ci_duration_seconds"] = _metric(
                "ci_duration_seconds", "PARTIAL" if len(durations) < len(pipelines) else "VALUE",
                sum(durations), "seconds",
                "Sum of measured pipeline durations; pipelines without duration excluded",
                mr_refs, sample_size=len(durations), denominator=len(pipelines),
            )
        else:
            code["ci_duration_seconds"] = _metric(
                "ci_duration_seconds", "UNKNOWN", None, "seconds",
                "Sum of measured pipeline durations", mr_refs,
                notes=["no pipeline duration measured"],
            )
    else:
        for mid, unit, definition in (
            ("merge_requests_total", "merge_requests", "MR records observed"),
            ("merge_requests_open", "merge_requests", "Open MRs"),
            ("merge_requests_draft", "merge_requests", "Draft MRs"),
            ("merge_requests_merged", "merge_requests", "Merged MRs"),
            ("pipelines_total", "pipelines", "Pipeline records observed"),
            ("pipelines_success", "pipelines", "Successful pipelines"),
            ("pipelines_failed", "pipelines", "Failed pipelines"),
            ("ci_duration_seconds", "seconds", "Sum of measured pipeline durations"),
        ):
            code[mid] = _metric(mid, "UNKNOWN", None, unit, definition,
                                state["a4"].get("evidence_refs", []), notes=["no MR/pipeline source available"])
    if benchmark_ok and benchmarks:
        oracle_passed = sum((b.get("oracle") or {}).get("passed") or 0 for b in benchmarks)
        oracle_total = sum((b.get("oracle") or {}).get("total") or 0 for b in benchmarks)
        arms_pass = sum(1 for b in benchmarks if (b.get("oracle") or {}).get("status") == "PASS")
        code["oracle_checks_passed"] = _metric(
            "oracle_checks_passed", "VALUE", oracle_passed, "checks",
            "Sum of mandatory oracle checks passed across benchmark arms (screening data)", benchmark_refs,
            sample_size=len(benchmarks), denominator=len(benchmarks),
        )
        code["oracle_checks_total"] = _metric(
            "oracle_checks_total", "VALUE", oracle_total, "checks",
            "Sum of mandatory oracle checks across benchmark arms", benchmark_refs,
            sample_size=len(benchmarks), denominator=len(benchmarks),
        )
        code["benchmark_arms_oracle_pass"] = _metric(
            "benchmark_arms_oracle_pass", "VALUE", arms_pass, "arms",
            "Benchmark arms whose mandatory oracle status is PASS (n=1 screening only)", benchmark_refs,
            sample_size=len(benchmarks), denominator=len(benchmarks),
        )
    else:
        for mid, unit, definition in (
            ("oracle_checks_passed", "checks", "Mandatory oracle checks passed"),
            ("oracle_checks_total", "checks", "Mandatory oracle checks total"),
            ("benchmark_arms_oracle_pass", "arms", "Benchmark arms with oracle PASS"),
        ):
            code[mid] = _metric(mid, "UNKNOWN", None, unit, definition, benchmark_refs,
                                notes=["X2B-69 benchmark comparison unavailable"])
    for mid, unit, definition in (
        ("complexity", "score", "Cyclomatic/cognitive complexity from analyzer receipts"),
        ("duplication_ratio", "ratio", "Duplication ratio from analyzer receipts"),
        ("architecture_violations", "violations", "Layer-boundary/contract violations from Q04/architecture checks"),
    ):
        code[mid] = _metric(
            mid, "UNKNOWN", None, unit, definition,
            [str(state["paths"]["repo_root"] / "docs" / "operations" / "QUALITY_METRICS.md")],
            notes=["no analyzer/quality receipt found; UNKNOWN not derived from LOC"],
        )
    code["regressions"] = _metric(
        "regressions", "NOT_RUN", None, "regressions",
        "Regression count/rate from Q10/quality receipts", quality_refs,
        notes=["no quality/regression receipts"],
    )
    code["review_findings"] = _metric(
        "review_findings", "UNKNOWN", None, "findings",
        "Structured review findings by severity from independent review receipts",
        benchmark_refs, notes=["blind review outcomes present but structured severity counts absent"],
    )

    # --- Models group
    if models or any_session_source_ok:
        models_group["model_profiles"] = _metric(
            "model_profiles", "PARTIAL" if partial_source else "VALUE", len(models), "profiles",
            "Distinct provider/model_id/variant/reasoning profiles observed (exact profile preserved)",
            [opencode_ref, codex_ref] + benchmark_refs, label="Model profiles",
            sample_size=len(models), denominator=len(models),
        )
        with_model = sum(1 for s in sessions if s.get("model_profile_id"))
        unknown_model = len(sessions) - with_model
        models_group["sessions_with_known_model"] = _metric(
            "sessions_with_known_model", "PARTIAL" if unknown_model else ("VALUE" if any_session_source_ok else "UNKNOWN"),
            with_model, "sessions",
            "Sessions with exact model profile identified; missing model kept UNKNOWN",
            [opencode_ref, codex_ref], sample_size=len(sessions), denominator=len(sessions),
            notes=[f"unknown-model sessions={unknown_model}"],
        )
        models_group["sessions_unknown_model"] = _metric(
            "sessions_unknown_model", "VALUE" if any_session_source_ok else "UNKNOWN",
            unknown_model, "sessions",
            "Sessions whose model/provider is absent/UNKNOWN; never guessed",
            [opencode_ref, codex_ref], sample_size=unknown_model, denominator=len(sessions),
        )
    else:
        for mid, unit, definition in (
            ("model_profiles", "profiles", "Distinct model profiles observed"),
            ("sessions_with_known_model", "sessions", "Sessions with known model profile"),
            ("sessions_unknown_model", "sessions", "Sessions with unknown model"),
        ):
            models_group[mid] = _metric(mid, "UNKNOWN", None, unit, definition,
                                        [opencode_ref, codex_ref], notes=["model/session sources unavailable"])
    for group_name, source_ids, sessions_subset in (
        ("opencode", ["opencode_local_db"], [s for s in sessions if s["source"] == "opencode"]),
        ("codex", ["codex_local_state", "codex_session_files"], [s for s in sessions if s["source"] == "codex"]),
    ):
        src_ok = all(_source_ok(source_map, sid) for sid in source_ids[:1]) if source_ids else False
        if group_name == "opencode":
            src_partial = False
        else:
            src_partial = _source_status(source_map, "codex_session_files") != "OK"
        for field, label in (
            ("input_tokens", "tokens_input"),
            ("output_tokens", "tokens_output"),
            ("reasoning_tokens", "tokens_reasoning"),
            ("cache_read_tokens", "tokens_cache_read"),
            ("cache_write_tokens", "tokens_cache_write"),
        ):
            value, status, sample, denom, notes = _aggregate_usage(
                sessions_subset, field, any_source_ok=src_ok,
                source_partial=src_partial, evidence_refs=[],
            )
            models_group[f"{group_name}_{label}"] = _metric(
                f"{group_name}_{label}", status, value, "tokens",
                f"{group_name} canonical session {field} summed where measured; missing UNKNOWN not zero",
                [opencode_ref] if group_name == "opencode" else [codex_ref, codex_sessions_ref],
                label=f"{group_name} {label}", sample_size=sample, denominator=denom,
                secondary=True, notes=notes,
            )
        cost_value, cost_status, cost_sample, cost_denom, cost_notes = _aggregate_cost(
            sessions_subset, any_source_ok=src_ok, evidence_refs=[],
        )
        models_group[f"{group_name}_provider_cost_usd"] = _metric(
            f"{group_name}_provider_cost_usd", cost_status, cost_value, "USD",
            f"{group_name} reported provider cost where reported (>0); stored 0/absent UNKNOWN; billing UNAVAILABLE",
            [opencode_ref] if group_name == "opencode" else [codex_ref, codex_sessions_ref],
            label=f"{group_name} provider cost (reported, partial)",
            sample_size=cost_sample, denominator=cost_denom, secondary=True, notes=cost_notes,
        )
        models_group[f"{group_name}_sessions_cost_reported"] = _metric(
            f"{group_name}_sessions_cost_reported", "VALUE" if src_ok else "UNKNOWN",
            cost_sample if src_ok else None, "sessions",
            f"{group_name} sessions with reported cost > 0 (nonzero)", 
            [opencode_ref] if group_name == "opencode" else [codex_ref],
            sample_size=cost_sample, denominator=cost_denom,
        )
        models_group[f"{group_name}_sessions_cost_unknown"] = _metric(
            f"{group_name}_sessions_cost_unknown", "VALUE" if src_ok else "UNKNOWN",
            (cost_denom - cost_sample) if (src_ok and cost_denom is not None and cost_sample is not None) else None,
            "sessions",
            f"{group_name} sessions with stored 0/absent cost treated UNKNOWN",
            [opencode_ref] if group_name == "opencode" else [codex_ref],
            sample_size=(cost_denom - cost_sample) if (src_ok and cost_denom is not None and cost_sample is not None) else None,
            denominator=cost_denom,
        )
    if benchmark_ok and benchmarks:
        dataset_ids = sorted({b["dataset_id"] for b in benchmarks})
        task_classes = sorted({b["task_class"] for b in benchmarks})
        models_group["model_performance_datasets"] = _metric(
            "model_performance_datasets", "VALUE", len(dataset_ids), "datasets",
            "Benchmark datasets ingested for Model Performance by task class", benchmark_refs,
            sample_size=len(dataset_ids), denominator=len(dataset_ids),
            notes=["X2B-69 is n=1 screening per arm; not statistical/production proof"],
        )
        models_group["model_performance_task_classes"] = _metric(
            "model_performance_task_classes", "VALUE", len(task_classes), "task_classes",
            "Distinct controlled task classes present in benchmark datasets", benchmark_refs,
            notes=[f"classes={', '.join(task_classes)}"],
        )
        models_group["model_performance_records"] = _metric(
            "model_performance_records", "VALUE", len(benchmarks), "arm_records",
            "Benchmark arm records ingested (one per arm per dataset)", benchmark_refs,
            sample_size=len(benchmarks), denominator=len(benchmarks),
        )
        models_group["benchmark_provider_cost_usd"] = _metric(
            "benchmark_provider_cost_usd", "UNKNOWN", None, "USD",
            "Actual provider cost for benchmark arms; comparison stores 0 not verified billing", benchmark_refs,
            notes=["provider cost UNKNOWN for all arms"],
        )
        models_group["benchmark_quality_verdict"] = _metric(
            "benchmark_quality_verdict", "PARTIAL", "INSUFFICIENT_EVIDENCE", "verdict",
            "Aggregate quality verdict for benchmark dataset (screening only; n=1; no quality receipt)",
            benchmark_refs, notes=["quality lead B preliminary; resource lead A; overall INSUFFICIENT_EVIDENCE"],
        )
        models_group["benchmark_overall_verdict"] = _metric(
            "benchmark_overall_verdict", "PARTIAL", "INSUFFICIENT_EVIDENCE", "verdict",
            "Overall benchmark/provider decision; INSFFICIENT_EVIDENCE pending repeated comparable tasks",
            benchmark_refs, notes=["provider_selection_for_this_task_class retained native baseline but overall provider decision INSUFFICIENT_EVIDENCE"],
        )
    else:
        for mid, unit, definition in (
            ("model_performance_datasets", "datasets", "Benchmark datasets ingested"),
            ("model_performance_task_classes", "task_classes", "Distinct task classes present"),
            ("model_performance_records", "arm_records", "Benchmark arm records"),
            ("benchmark_provider_cost_usd", "USD", "Benchmark actual provider cost"),
            ("benchmark_quality_verdict", "verdict", "Benchmark quality verdict"),
            ("benchmark_overall_verdict", "verdict", "Benchmark overall verdict"),
        ):
            models_group[mid] = _metric(
                mid, "NOT_RUN" if mid in ("model_performance_datasets", "model_performance_task_classes", "model_performance_records") else "UNKNOWN",
                None, unit, definition, benchmark_refs,
                notes=["X2B-69 benchmark comparison unavailable"],
            )
    models_group["quality_metrics_measured"] = _metric(
        "quality_metrics_measured", "VALUE" if quality_receipts else "NOT_RUN",
        sum(1 for item in state["quality"]["summary"]["metrics"].values()
            if item["status"] == "VALUE") if quality_receipts else None,
        "metrics", "Number of Q01-Q15 metrics measured in valid quality receipts",
        quality_refs, notes=["0 valid quality receipts -> NOT_RUN" if not quality_receipts else "aggregated from quality receipts"],
    )

    # per-profile metrics (deterministic slugs)
    used_profiles = {s.get("model_profile_id") for s in sessions if s.get("model_profile_id")}
    used_profiles.update(b.get("model_profile_id") for b in benchmarks if b.get("model_profile_id"))
    session_profiles: dict[str, list[dict[str, Any]]] = {}
    for session in sessions:
        pid = session.get("model_profile_id")
        if pid:
            session_profiles.setdefault(pid, []).append(session)
    used_slugs: dict[str, str] = {}
    for profile_id in sorted(used_profiles):
        slug = re.sub(r"[^A-Za-z0-9]+", "_", profile_id).strip("_") or "profile"
        if slug in used_slugs and used_slugs[slug] != profile_id:
            slug = f"{slug}_{hashlib.sha1(profile_id.encode()).hexdigest()[:8]}"
        used_slugs[slug] = profile_id
        profile_sessions = session_profiles.get(profile_id, [])
        profile = next((m for m in models if m["profile_id"] == profile_id), None)
        refs = ([profile["provenance"]["source_path_or_endpoint"]] if profile else []) + benchmark_refs
        models_group[f"profile_{slug}_sessions"] = _metric(
            f"profile_{slug}_sessions", "VALUE", len(profile_sessions), "sessions",
            f"Sessions using exact model profile {profile_id}", refs,
            label=profile_id, sample_size=len(profile_sessions), denominator=len(profile_sessions),
        )
        for field, label in (
            ("input_tokens", "input_tokens"), ("output_tokens", "output_tokens"),
            ("reasoning_tokens", "reasoning_tokens"), ("cache_read_tokens", "cache_read_tokens"),
            ("cache_write_tokens", "cache_write_tokens"),
        ):
            if not profile_sessions:
                status = "UNKNOWN" if benchmark_ok else "NOT_RUN"
                models_group[f"profile_{slug}_{label}"] = _metric(
                    f"profile_{slug}_{label}", status, None, "tokens",
                    f"Measured {field} for model profile {profile_id}", refs,
                    label=profile_id, secondary=True,
                    notes=["no session rows in current filter/source"],
                )
                continue
            session_sources = {s["source"] for s in profile_sessions}
            prof_src_ok = any(
                _source_ok(source_map, "opencode_local_db" if s == "opencode" else "codex_local_state")
                for s in session_sources
            )
            prof_partial = (
                ("codex" in session_sources and _source_status(source_map, "codex_session_files") != "OK")
                or not all(
                    _source_ok(source_map, "opencode_local_db" if s == "opencode" else "codex_local_state")
                    for s in session_sources
                )
            )
            value, status, sample, denom, notes = _aggregate_usage(
                profile_sessions, field, any_source_ok=prof_src_ok,
                source_partial=prof_partial, evidence_refs=refs,
            )
            models_group[f"profile_{slug}_{label}"] = _metric(
                f"profile_{slug}_{label}", status, value, "tokens",
                f"Measured {field} for model profile {profile_id} (missing excluded, not zero)",
                refs, label=profile_id, sample_size=sample, denominator=denom,
                secondary=True, notes=notes,
            )
        if profile_sessions:
            prof_src_ok = any(
                _source_ok(source_map, "opencode_local_db" if s["source"] == "opencode" else "codex_local_state")
                for s in profile_sessions
            )
            cval, cstatus, csample, cdenom, cnotes = _aggregate_cost(
                profile_sessions, any_source_ok=prof_src_ok, evidence_refs=refs,
            )
        else:
            cval, cstatus, csample, cdenom, cnotes = None, "UNKNOWN", 0, 0, ["no sessions"]
        models_group[f"profile_{slug}_provider_cost_usd"] = _metric(
            f"profile_{slug}_provider_cost_usd", cstatus, cval, "USD",
            f"Reported provider cost for model profile {profile_id}; unknown not zero",
            refs, label=profile_id, sample_size=csample, denominator=cdenom,
            secondary=True, notes=cnotes,
        )
        bench_arms = [b for b in benchmarks if b.get("model_profile_id") == profile_id]
        if bench_arms:
            models_group[f"profile_{slug}_benchmark_arms"] = _metric(
                f"profile_{slug}_benchmark_arms", "VALUE", len(bench_arms), "arms",
                f"Benchmark arm records for model profile {profile_id} (n=1 screening per arm)",
                refs, label=profile_id, sample_size=len(bench_arms), denominator=len(bench_arms),
            )

    return {
        "overview": {k: overview[k] for k in sorted(overview)},
        "code": {k: code[k] for k in sorted(code)},
        "agents": {k: agents[k] for k in sorted(agents)},
        "models": {k: models_group[k] for k in sorted(models_group)},
    }


# ---------------------------------------------------------------------------
# filters
# ---------------------------------------------------------------------------


def _parse_period(period: str | None) -> tuple[str | None, str | None]:
    if period is None or not str(period).strip():
        return None, None
    text = str(period).strip()
    if ".." in text:
        left, right = text.split("..", 1)
    elif "/" in text:
        left, right = text.split("/", 1)
    else:
        parsed = _parse_dt(text)
        if parsed is None:
            raise ValueError(f"invalid period: {period!r}")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return parsed.strftime("%Y-%m-%dT00:00:00Z"), parsed.strftime("%Y-%m-%dT23:59:59Z")
        return parsed.strftime("%Y-%m-%dT%H:%M:%SZ"), parsed.strftime("%Y-%m-%dT%H:%M:%SZ")
    left = left.strip()
    right = right.strip()
    from_dt = _parse_dt(left) if left else None
    to_dt = _parse_dt(right) if right else None
    if left and from_dt is None:
        raise ValueError(f"invalid period start: {left!r}")
    if right and to_dt is None:
        raise ValueError(f"invalid period end: {right!r}")
    if from_dt and re.fullmatch(r"\d{4}-\d{2}-\d{2}", left):
        from_dt = from_dt.replace(hour=0, minute=0, second=0)
    if to_dt and re.fullmatch(r"\d{4}-\d{2}-\d{2}", right):
        to_dt = to_dt.replace(hour=23, minute=59, second=59)
    from_iso = from_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if from_dt else None
    to_iso = to_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if to_dt else None
    if from_iso and to_iso and from_iso > to_iso:
        raise ValueError("period start is after period end")
    return from_iso, to_iso


def _ts_in_period(value: Any, from_iso: str | None, to_iso: str | None) -> bool:
    if from_iso is None and to_iso is None:
        return True
    ts = _normalize_iso(value)
    if ts is None:
        return False
    if from_iso and ts < from_iso:
        return False
    if to_iso and ts > to_iso:
        return False
    return True


def _any_ts_in_period(values: list[Any], from_iso: str | None, to_iso: str | None) -> bool:
    if from_iso is None and to_iso is None:
        return True
    return any(_ts_in_period(v, from_iso, to_iso) for v in values if v is not None)


def _apply_filters(
    state: dict[str, Any],
    *,
    project: str,
    period: str | None,
    model_filter: list[str] | None,
    role_filter: list[str] | None,
    task_class_filter: list[str] | None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any], list[dict[str, Any]]]:
    from_iso, to_iso = _parse_period(period)
    selected_projects = list(PROJECTS) if project == "all" else [project]
    models_lower = [m.lower() for m in (model_filter or []) if m]
    roles = [r for r in (role_filter or []) if r]

    def match_model(profile_id: str | None) -> bool:
        if not models_lower:
            return True
        if not profile_id:
            return False
        low = profile_id.lower()
        return any(term in low for term in models_lower)

    tasks = []
    for task in state["tasks"]:
        if task["project_id"] not in selected_projects:
            continue
        if task_class_filter:
            tc = task.get("task_class") or {}
            classes = {tc.get("primary")} | set(tc.get("secondary") or [])
            if not classes.intersection(task_class_filter):
                continue
        if not _any_ts_in_period([task.get("updated_at"), task.get("created_at")], from_iso, to_iso):
            continue
        tasks.append(task)
    allowed_task_ids = {t["task_id"] for t in tasks}

    allow_unlinked = project == "all"
    sessions = []
    for session in state["sessions"]:
        session_project = session.get("project_id")
        if session_project is None:
            if not allow_unlinked:
                continue
        elif session_project not in selected_projects:
            continue
        if not _any_ts_in_period(
            [session.get("started_at"), session.get("updated_at")], from_iso, to_iso
        ):
            continue
        if not match_model(session.get("model_profile_id")):
            continue
        if roles and session.get("role") not in roles:
            continue
        if task_class_filter:
            if not session.get("task_id") or session["task_id"] not in allowed_task_ids:
                continue
        sessions.append(session)

    runs = []
    for run in state["agent_runs"]:
        run_project = run.get("project_id")
        if run_project is None:
            if not allow_unlinked:
                continue
        elif run_project not in selected_projects:
            continue
        if not _any_ts_in_period([run.get("started_at"), run.get("ended_at")], from_iso, to_iso):
            continue
        if models_lower:
            key = str(run.get("agent_key") or "").lower()
            if not any(term in key for term in models_lower):
                continue
        if roles and run.get("role") not in roles:
            continue
        if task_class_filter:
            if not run.get("task_id") or run["task_id"] not in allowed_task_ids:
                continue
        runs.append(run)

    commits = []
    for commit in state["commits"]:
        commit_projects = set(commit.get("project_ids") or [])
        if not commit_projects:
            if not allow_unlinked:
                continue
        elif not commit_projects.intersection(selected_projects):
            continue
        if not _ts_in_period(commit.get("committed_at"), from_iso, to_iso):
            continue
        if task_class_filter:
            if not set(commit.get("task_ids") or []).intersection(allowed_task_ids):
                continue
        commits.append(commit)

    mrs = []
    for mr in state["merge_requests"]:
        if mr["project_id"] not in selected_projects:
            continue
        if not _any_ts_in_period([mr.get("created_at"), mr.get("updated_at")], from_iso, to_iso):
            continue
        if task_class_filter:
            if not set(mr.get("task_ids") or []).intersection(allowed_task_ids):
                continue
        mrs.append(mr)

    pipelines = []
    for pipeline in state["pipelines"]:
        if pipeline["project_id"] not in selected_projects:
            continue
        if not _any_ts_in_period(
            [pipeline.get("created_at"), pipeline.get("finished_at")], from_iso, to_iso
        ):
            continue
        if task_class_filter:
            linked_mr = any(
                mr["project_id"] == pipeline["project_id"]
                and (mr.get("pipeline_id") == pipeline["pipeline_id"] or pipeline.get("mr_iid") == mr["iid"])
                and set(mr.get("task_ids") or []).intersection(allowed_task_ids)
                for mr in mrs
            )
            if not linked_mr:
                continue
        pipelines.append(pipeline)

    benchmarks = []
    for record in state["benchmarks"]:
        if record.get("project_id") not in selected_projects:
            continue
        if not match_model(record.get("model_profile_id")):
            continue
        if roles and "executor" not in roles:
            continue
        if task_class_filter and record.get("task_class") not in task_class_filter:
            continue
        ts = state["benchmark"].get("recorded_at_map", {}).get(
            (record["dataset_id"], record["arm"])
        )
        if (from_iso or to_iso) and not _ts_in_period(ts, from_iso, to_iso):
            continue
        benchmarks.append(record)

    acceptance = []
    for evidence in state["acceptance_evidence"]:
        if evidence.get("project_id") not in selected_projects:
            continue
        if task_class_filter and evidence.get("task_id") not in allowed_task_ids:
            continue
        if from_iso or to_iso:
            if not _ts_in_period(evidence.get("recorded_at"), from_iso, to_iso):
                continue
        acceptance.append(evidence)

    used_profile_ids = {s.get("model_profile_id") for s in sessions if s.get("model_profile_id")}
    used_profile_ids.update(r.get("agent_key", "").split(":")[-1] for r in runs if r.get("agent_key"))
    for bench in benchmarks:
        if bench.get("model_profile_id"):
            used_profile_ids.add(bench["model_profile_id"])
    for ev in acceptance:
        used_profile_ids.update(ev.get("model_profile_ids") or [])
    models = []
    for model in state["models"]:
        if model["profile_id"] not in used_profile_ids:
            continue
        if not match_model(model["profile_id"]):
            continue
        models.append(model)

    projects = [
        p for p in state["projects"] if p["project_id"] in selected_projects
    ]
    entities = {
        "projects": projects,
        "tasks": tasks,
        "agent_runs": runs,
        "sessions": sessions,
        "models": models,
        "commits": commits,
        "merge_requests": mrs,
        "pipelines": pipelines,
        "acceptance_evidence": acceptance,
    }
    for key, items in entities.items():
        items.sort(key=lambda item: json.dumps(item, sort_keys=True, ensure_ascii=False))
    filters = {
        "projects": selected_projects,
        "period": {"from_utc": from_iso, "to_utc": to_iso},
    }
    if models_lower:
        filters["models"] = sorted(set(model_filter or []))
    if roles:
        filters["agent_roles"] = sorted(set(roles))
    if task_class_filter:
        filters["task_classes"] = sorted(set(task_class_filter))
    return entities, filters, benchmarks


# ---------------------------------------------------------------------------
# build snapshot
# ---------------------------------------------------------------------------


def build_snapshot(
    *,
    project: str = "all",
    period: str | None = None,
    repo_root: Path | str | None = None,
    workspace: Path | str | None = None,
    opencode_db: Path | str | None = None,
    codex_db: Path | str | None = None,
    codex_sessions: Path | str | None = None,
    benchmark_root: Path | str | None = None,
    quality_roots: list[Path | str] | None = None,
    xplan_snapshot: Path | str | None = None,
    extra_repos: list[dict[str, Any]] | None = None,
    gitlab_live: bool = False,
    itsplan_live: bool = False,
    now: str | None = None,
    model_filter: list[str] | None = None,
    role_filter: list[str] | None = None,
    task_class_filter: list[str] | None = None,
    include_rollouts: bool = True,
) -> dict[str, Any]:
    repo_root_path = Path(repo_root).expanduser().resolve() if repo_root else Path(__file__).resolve().parents[1]
    if workspace is None:
        candidates = [
            Path("/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode") / DEFAULT_WORKSPACE_NAME,
            repo_root_path.parent / DEFAULT_WORKSPACE_NAME,
        ]
        evidence_index = repo_root_path / "docs" / "operations" / "EVIDENCE_INDEX.json"
        if evidence_index.is_file():
            try:
                data = json.loads(evidence_index.read_text(encoding="utf-8"))
                temp_root = data.get("temp_root") if isinstance(data, dict) else None
                if isinstance(temp_root, str) and temp_root.strip():
                    candidates.insert(0, Path(temp_root) / DEFAULT_WORKSPACE_NAME)
            except (OSError, ValueError):
                pass
        workspace_path = next((p for p in candidates if p.exists()), candidates[0])
    else:
        workspace_path = Path(workspace).expanduser().resolve()
    opencode_path = Path(opencode_db).expanduser() if opencode_db else Path.home() / ".local/share/opencode/opencode.db"
    codex_db_path = Path(codex_db).expanduser() if codex_db else Path.home() / ".codex/state_5.sqlite"
    codex_sessions_path = Path(codex_sessions).expanduser() if codex_sessions else Path.home() / ".codex/sessions"
    if benchmark_root is not None:
        benchmark_path: Path | None = Path(benchmark_root).expanduser().resolve()
    else:
        default_bench = workspace_path.parent / DEFAULT_BENCHMARK_NAME
        benchmark_path = default_bench if default_bench.is_dir() else None
    normalized_project = _project_name(project)
    if normalized_project == UNKNOWN:
        raise ValueError(f"unknown project: {project!r}")
    project_arg = "all" if normalized_project == "ALL" else normalized_project
    for role in role_filter or []:
        if role not in AGENT_ROLES:
            raise ValueError(f"unknown agent role: {role!r}")
    for tc in task_class_filter or []:
        if tc not in TASK_CLASSES:
            raise ValueError(f"unknown task class: {tc!r}")
    observed = _now_utc(now)
    profiles: dict[str, dict[str, Any]] = {}
    source_rows: list[dict[str, Any]] = []
    evidence_items: dict[tuple[str, str], dict[str, Any]] = {}

    def add_evidence(kind: str, path: Path | str, *, status: str = "PRESENT", sha256: str | None = None) -> None:
        ref = str(path)
        key = (kind, ref)
        if key in evidence_items:
            return
        evidence_items[key] = {
            "kind": kind,
            "reference": ref,
            "sha256": sha256 if sha256 is not None else (
                _sha256(Path(ref)) if Path(ref).is_file() else None
            ),
            "observed_at_utc": observed,
            "status": status,
        }

    # 1. X-Plan snapshot
    xplan = _collect_xplan(
        workspace_path, repo_root_path, observed,
        Path(xplan_snapshot).expanduser() if xplan_snapshot else None,
    )
    source_rows.extend(xplan["source_rows"])
    for ref in xplan.get("evidence_refs", []):
        add_evidence("xplan_snapshot", ref)

    # 2. Benchmark dataset
    benchmark = _collect_benchmark(benchmark_path, observed, profiles)
    source_rows.extend(benchmark["source_rows"])
    if not any(row.get("source_id") == "opencode_session_exports" for row in benchmark["source_rows"]):
        source_rows.append(_source_row(
            "opencode_session_exports", "json_exports",
            str(benchmark_path / "evidence") if benchmark_path else None, "MISSING", observed,
            "no benchmark session exports found; arm session evidence UNKNOWN",
        ))
    for ref in benchmark.get("evidence_refs", []):
        add_evidence("benchmark_evidence", ref)

    # 3. A4 evidence bundle
    a4 = _collect_a4_evidence(workspace_path, observed)
    source_rows.extend(a4["source_rows"])
    for name, path in a4.get("evidence_files", []):
        add_evidence("a4_evidence", path)
    for ref in a4.get("evidence_refs", []):
        add_evidence("a4_evidence", ref)

    # 4. Git local repos (uses explicit baselines/task links from benchmark + A4)
    baseline_map: dict[str, str | None] = dict(benchmark.get("baseline_map", {}))
    candidate_task_map: dict[str, set[str]] = {
        sha: set(tasks) for sha, tasks in benchmark.get("candidate_task_map", {}).items()
    }
    if a4.get("candidate_sha") and a4.get("baseline_sha"):
        baseline_map[a4["candidate_sha"]] = a4["baseline_sha"]
    if a4.get("candidate_sha") and a4.get("task_id"):
        candidate_task_map.setdefault(a4["candidate_sha"], set()).add(a4["task_id"])
    git = _collect_git(
        repo_root_path, workspace_path, benchmark_path, observed,
        baseline_map, candidate_task_map, extra_repos,
    )
    source_rows.append(git["source_row"])
    for ref in git.get("evidence_refs", []):
        add_evidence("git_repository", ref)

    # 5. OpenCode
    opencode = _collect_opencode(opencode_path, observed, profiles)
    source_rows.append(opencode["source_row"])
    add_evidence("source_db", opencode_path, status="PRESENT" if opencode_path.is_file() else "MISSING")

    # 6. Codex (structured usage only; tokens_used excluded)
    if include_rollouts:
        codex = _collect_codex(codex_db_path, codex_sessions_path, observed, profiles)
    else:
        codex = {
            "sessions": [], "agent_runs": [], "available": False,
            "source_rows": [
                _source_row("codex_local_state", "sqlite_local", str(codex_db_path), "NOT_RUN", observed,
                            "Codex collector disabled (--no-codex-rollouts); usage UNKNOWN"),
                _source_row("codex_session_files", "jsonl_rollouts", str(codex_sessions_path), "NOT_RUN", observed,
                            "Codex rollouts not parsed"),
            ],
            "evidence_refs": [], "meta": {},
        }
    source_rows.extend(codex["source_rows"])
    add_evidence("source_db", codex_db_path, status="PRESENT" if codex_db_path.is_file() else "MISSING")
    if codex_sessions_path.is_dir():
        add_evidence("source_dir", codex_sessions_path)

    # 7. Quality receipts
    quality = _collect_quality(
        repo_root_path, workspace_path, observed,
        [Path(p).expanduser() for p in quality_roots] if quality_roots else None,
    )
    source_rows.append(quality["source_row"])
    for ref in quality.get("evidence_refs", []):
        add_evidence("quality_receipt", ref)

    # 8. GitLab MRs/pipelines (offline A4 evidence + workspace pipeline + optional live)
    gitlab = _collect_gitlab(
        workspace_path, observed, gitlab_live,
        a4.get("merge_requests", []), a4.get("pipelines", []),
    )
    source_rows.extend(gitlab["source_rows"])
    for ref in gitlab.get("evidence_files", []):
        add_evidence("gitlab_pipeline_snapshot", ref)

    # 9. ITSPlan live or offline absence evidence
    itsplan = _collect_itsplan_live(observed) if itsplan_live else {
        "source_rows": [
            _source_row(
                "itsplan_live", "cli_api", "https://plan-api.value8.dev/projects/ratexai.X2B",
                "NOT_RUN", observed,
                "live ITSPlan read not enabled (--itsplan-live); verified X-Plan snapshot used; no writes",
                auth_status="NOT_QUERIED",
            ),
        ],
        "issue": None, "projects": None, "has_4prime_project": None, "live_used": False,
    }
    reconciliation_has_4prime = a4["meta"].get("has_4prime_project") if a4.get("meta") else None
    source_rows.extend(itsplan["source_rows"])
    if not itsplan_live:
        if reconciliation_has_4prime is False:
            source_rows.append(_source_row(
                "itsplan_4prime", "cli_api", "ratexai workspace projects", "UNKNOWN", observed,
                "NOT_FOUND: 4Prime project absent from accessible ITSPlan workspace per read-only "
                "A4 reconciliation evidence (has_4prime_project=false); evidence fallback used; live read disabled",
                auth_status="NOT_QUERIED",
            ))
        else:
            source_rows.append(_source_row(
                "itsplan_4prime", "cli_api", "ratexai workspace projects", "UNKNOWN", observed,
                "NOT_FOUND/unverified: no 4Prime ITSPlan project in accessible workspace per source audit; "
                "live read not enabled",
                auth_status="NOT_QUERIED",
            ))

    # 10. Additional residual source statuses (explicit UNKNOWN/NOT_RUN/UNKNOWN)
    factory_state = Path.home() / ".agent-factory" / "state"
    source_rows.append(_source_row(
        "agent_factory_state", "agent_factory", str(factory_state),
        "MISSING" if not factory_state.exists() else "OK", observed,
        "no local Agent Factory receipts present; Factory/Temporal/Railway live state BLOCKED EX-02; not queried"
        if not factory_state.exists() else "local Agent Factory state directory present (receipts not ingested in MVP)",
    ))
    source_rows.append(_source_row(
        "harness2", "harness", None, "NOT_RUN", observed,
        "Harness2 live evaluation unavailable (audit SSH_TRANSPORT_UNAVAILABLE); no evaluation receipts",
        auth_status="UNAVAILABLE",
    ))
    source_rows.append(_source_row(
        "provider_billing", "billing", None, "UNKNOWN", observed,
        "0 provider billing/invoice receipts local; OpenCode stored cost partial; benchmark cost UNKNOWN",
        auth_status="UNAVAILABLE",
    ))
    source_rows.append(_source_row(
        "postgresql_analytics", "database", None, "NOT_APPLICABLE", observed,
        "no analytics read model in PostgreSQL; product Stage DB not connected or mutated",
    ))
    source_rows.append(_source_row(
        "github_readonly", "api_readonly", "https://github.com/yura4gus/alpha-wiki-creator",
        "NOT_RUN", observed,
        "GitHub CLI not queried in this MVP run; release metadata not required for analytics metrics",
        auth_status="NOT_QUERIED",
    ))

    # 11. Merge source-specific entities/tasks/evidence
    tasks: list[dict[str, Any]] = list(xplan["tasks"]) + list(a4.get("tasks", []))
    # ITSPlan live X2B-69 state override when available
    if itsplan.get("live_used") and isinstance(itsplan.get("issue"), dict):
        issue = itsplan["issue"]
        live_updated = _normalize_iso(issue.get("updatedAt"))
        live_created = _normalize_iso(issue.get("createdAt"))
        live_completed = _normalize_iso(issue.get("completedAt"))
        # column name may be absent; map known columnId=7 -> Todo per verified project columns
        column_name = _first_text(
            issue.get("columnName"),
            (issue.get("column") or {}).get("name") if isinstance(issue.get("column"), dict) else None,
            "Todo" if issue.get("columnId") == 7 else None,
        )
        live_state = _map_task_state(column_name, None)
        for task in tasks:
            if task["task_id"] == "X2B-69":
                task["source"] = "itsplan_live"
                task["external_id"] = _first_text(issue.get("id"), task.get("external_id"))
                task["state_raw"] = str(column_name or UNKNOWN)
                task["state"] = live_state
                task["created_at"] = live_created or task.get("created_at")
                task["updated_at"] = live_updated or task.get("updated_at")
                task["completed_at"] = live_completed
                task["provenance"] = _provenance(
                    "itsplan_live", "https://plan-api.value8.dev/projects/ratexai.X2B/issues/69",
                    "read-only ITSPlan CLI get 69 (no writes)",
                    observed, record_id=issue.get("id"),
                    observed_at=live_updated, confidence="EXACT",
                )
    # apply quality acceptance status if valid receipts accepted
    for task in tasks:
        accept_ref = quality.get("task_acceptances", {}).get(task["task_id"])
        if accept_ref:
            task["accepted"] = True
            task["state"] = "ACCEPTED"
            task["acceptance_basis"] = f"valid engineering quality receipt ACCEPT/PASS: {accept_ref}"
            task["links"].setdefault("quality_receipts", []).append(accept_ref)
            if accept_ref not in task["links"].setdefault("evidence_refs", []):
                task["links"]["evidence_refs"].append(accept_ref)
    # apply benchmark task links
    for task_id, bucket in benchmark.get("task_links", {}).items():
        for task in tasks:
            if task["task_id"] == task_id:
                links = task.setdefault("links", {})
                for key in ("agent_run_ids", "session_ids", "commit_shas", "evidence_refs"):
                    current = set(links.get(key) or [])
                    current.update(bucket.get(key) or [])
                    links[key] = sorted(current)
    # apply benchmark arm session -> task mapping and benchmark arm run task links
    session_task_map = benchmark.get("session_task_map", {})
    for session in opencode["sessions"]:
        mapped_task = session_task_map.get(session["session_id"])
        if mapped_task:
            session["task_id"] = mapped_task
            session["role"] = "executor"
            # register executor role on its model profile
            pid = session.get("model_profile_id")
            if pid and pid in profiles:
                profiles[pid]["roles"].add("executor")
    # update OpenCode root/job runs with mapped task ids where root session matched
    session_task_by_id = {s["session_id"]: s.get("task_id") for s in opencode["sessions"]}
    for run in opencode["agent_runs"]:
        if run["source"] == "opencode":
            root_sid = run.get("root_session_id")
            mapped = session_task_by_id.get(root_sid or "")
            if mapped:
                run["task_id"] = mapped
    # A4 task links to session ids from metrics if any (none at audit)
    # assemble entity lists
    all_sessions = sorted(
        opencode["sessions"] + codex["sessions"],
        key=lambda s: (s["source"], s["session_id"]),
    )
    all_runs = sorted(
        opencode["agent_runs"] + codex["agent_runs"] + benchmark.get("agent_runs", []),
        key=lambda r: (r["source"], r["run_id"]),
    )
    models: list[dict[str, Any]] = []
    for pid in sorted(profiles):
        meta = profiles[pid]
        roles = sorted(meta["roles"]) if meta["roles"] else ["unknown"]
        models.append({
            "profile_id": pid,
            "provider": meta.get("provider"),
            "model_id": meta.get("model_id"),
            "variant": meta.get("variant"),
            "reasoning_profile": meta.get("reasoning_profile"),
            "version": meta.get("version"),
            "roles": roles,
            "provenance": meta["provenance"],
        })
    # A4 MR/pipeline task_ids already set; ensure live MR task ids link X2B-69 where inferred
    merge_requests = sorted(
        gitlab["merge_requests"], key=lambda m: (m["project_id"], m["iid"])
    )
    pipelines = sorted(
        gitlab["pipelines"], key=lambda p: (p["project_id"], p["pipeline_id"])
    )
    # task links update from actual MR entities (A4 was set; live/logic appends)
    for task in tasks:
        links = task.setdefault("links", {})
        for mr in merge_requests:
            if task["task_id"] in (mr.get("task_ids") or []):
                iids = set(str(x) for x in links.get("merge_request_iids") or [])
                iids.add(str(mr["iid"]))
                links["merge_request_iids"] = sorted(iids)
        for pipeline in pipelines:
            if pipeline.get("mr_iid") is not None:
                for mr in merge_requests:
                    if mr["project_id"] == pipeline["project_id"] and mr["iid"] == pipeline["mr_iid"]:
                        if task["task_id"] in (mr.get("task_ids") or []):
                            pids = set(str(x) for x in links.get("pipeline_ids") or [])
                            pids.add(str(pipeline["pipeline_id"]))
                            links["pipeline_ids"] = sorted(pids)
    # projects entities
    repo_project_map = git.get("repo_project_map", {})
    projects: list[dict[str, Any]] = []
    for project_id in PROJECTS:
        repositories = sorted(
            repo for repo, pids in repo_project_map.items() if project_id in pids
        )
        projects.append({
            "project_id": project_id,
            "name": project_id,
            "repositories": repositories,
            "workspace": str(repo_root_path) if project_id == "Alpha-Wiki" else None,
            "provenance": _provenance(
                "projects_registry",
                str(repo_root_path / "docs" / "operations" / "ACTIVE_PROJECTS.md")
                if (repo_root_path / "docs" / "operations" / "ACTIVE_PROJECTS.md").is_file()
                else str(repo_root_path),
                "configured project set from canonical operations docs with local repository discovery",
                observed, confidence="EXACT",
            ),
        })
    acceptance_evidence: list[dict[str, Any]] = []
    for item in a4.get("acceptance_evidence", []) + benchmark.get("acceptance_evidence", []):
        acceptance_evidence.append(item)
    for item in quality.get("valid_receipts", []):
        data = item["data"]
        task_id = _first_text(data.get("task_id"), data.get("task")) or UNKNOWN
        project_name = _project_name(str(data.get("project") or UNKNOWN))
        if project_name == "ALL":
            project_name = UNKNOWN
        recorded = _normalize_iso(data.get("generated_at_utc") or data.get("recorded_at_utc")) or observed
        prov = _provenance(
            "quality_receipts", item["path"],
            "read-only validated alpha-wiki.engineering-quality.v1 receipt",
            observed, record_id=task_id, observed_at=recorded, confidence="PARSED",
        )
        acceptance_evidence.append({
            "evidence_id": f"quality:{task_id}:{Path(item['path']).stem}",
            "task_id": task_id,
            "project_id": project_name,
            "kind": "quality_receipt",
            "status": str(data.get("verdict") or UNKNOWN),
            "source_sha": (
                str(data.get("source_sha")) if isinstance(data.get("source_sha"), str)
                and _SHA40_RE.match(data["source_sha"]) else None
            ),
            "candidate_sha": (
                str(data.get("candidate_sha")) if isinstance(data.get("candidate_sha"), str)
                and _SHA40_RE.match(data["candidate_sha"]) else None
            ),
            "session_ids": [str(s) for s in data.get("session_ids") or [] if isinstance(s, str)],
            "model_profile_ids": [],
            "reviewer": data.get("reviewer") if isinstance(data.get("reviewer"), dict) else None,
            "quality_receipt": data,
            "oracle": None,
            "blind_review": None,
            "resource_metrics": data.get("resource_metrics") if isinstance(data.get("resource_metrics"), dict) else None,
            "recorded_at": recorded,
            "evidence_refs": [item["path"]],
            "provenance": prov,
        })
    acceptance_evidence.sort(key=lambda e: (e["evidence_id"], e["task_id"]))
    tasks.sort(key=lambda t: (t["project_id"], t["task_id"]))

    state: dict[str, Any] = {
        "projects": projects,
        "tasks": tasks,
        "agent_runs": all_runs,
        "sessions": all_sessions,
        "models": models,
        "commits": git["commits"],
        "merge_requests": merge_requests,
        "pipelines": pipelines,
        "acceptance_evidence": acceptance_evidence,
        "benchmarks": benchmark["benchmarks"],
        "quality": {
            "summary": quality["summary"],
            "receipt_count": len(quality.get("valid_receipts", [])),
            "evidence_refs": quality.get("evidence_refs", []),
            "valid_receipts": quality.get("valid_receipts", []),
        },
        "evidence": sorted(evidence_items.values(), key=lambda e: (e["kind"], e["reference"])),
        "source_status": source_rows,
        "opencode": opencode,
        "codex": codex,
        "git": git,
        "benchmark": benchmark,
        "a4": a4,
        "gitlab": gitlab,
        "xplan": xplan,
        "avail": {
            "benchmark": bool(benchmark.get("available")),
            "quality": bool(quality.get("valid_receipts")),
            "git": bool(git.get("available")),
            "a4": bool(a4.get("available")),
        },
        "paths": {
            "repo_root": repo_root_path,
            "workspace": workspace_path,
            "opencode_db": opencode_path,
            "codex_db": codex_db_path,
            "codex_sessions": codex_sessions_path,
            "benchmark_root": benchmark_path,
        },
    }

    entities, filters, filtered_benchmarks = _apply_filters(
        state,
        project=project_arg,
        period=period,
        model_filter=model_filter,
        role_filter=role_filter,
        task_class_filter=task_class_filter,
    )
    state["benchmarks"] = sorted(filtered_benchmarks, key=lambda b: (b["dataset_id"], b["arm"]))
    source_map = {row["source_id"]: row for row in source_rows}
    # dedupe source rows deterministically by source_id (last wins; each collector emits once)
    final_source_rows = [
        source_map[sid] for sid in sorted(source_map)
    ]
    lineage = _build_lineage(entities)
    metrics = _build_metrics(
        state, source_map, entities,
        sorted({ref for item in evidence_items.values() for ref in [item["reference"]]}),
        role_filter=role_filter,
    )
    # quality summary must remain valid even if filtered project has no receipts? Keep global summary? 
    # For project filter, quality receipts should be filtered similarly (no receipts => NOT_RUN).
    quality_summary = json.loads(json.dumps(state["quality"]["summary"]))
    filtered_quality_receipts = [
        ev for ev in entities["acceptance_evidence"] if ev["kind"] == "quality_receipt"
    ]
    if not filtered_quality_receipts and state["quality"]["receipt_count"] > 0:
        quality_summary = _empty_quality()
    elif not filtered_quality_receipts:
        quality_summary = _empty_quality()
    # For filtered quality with receipts, keep summary (MVP scope; no quality receipts in repo yet)
    snapshot: dict[str, Any] = {
        "schema": SCHEMA,
        "generated_at_utc": observed,
        "filters": filters,
        "source_status": final_source_rows,
        "entities": entities,
        "lineage": lineage,
        "metrics": metrics,
        "quality": quality_summary,
        "benchmarks": sorted(
            state["benchmarks"], key=lambda b: (b["dataset_id"], b["arm"])
        ),
        "evidence": state["evidence"],
    }
    # apply project/period/model filters to top-level benchmarks too
    snapshot["benchmarks"] = sorted(
        filtered_benchmarks, key=lambda b: (b["dataset_id"], b["arm"])
    )
    digest_source = json.dumps(snapshot, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    snapshot["snapshot_id"] = "ads-v1-" + hashlib.sha256(digest_source).hexdigest()[:16]
    return snapshot


def _benchmark_in_scope(
    record: dict[str, Any],
    state: dict[str, Any],
    filters: dict[str, Any],
    model_filter: list[str] | None,
    role_filter: list[str] | None,
    task_class_filter: list[str] | None,
) -> bool:
    if model_filter:
        pid = (record.get("model_profile_id") or "").lower()
        if not any(term.lower() in pid for term in model_filter):
            return False
    if role_filter and "executor" not in role_filter:
        return False
    if task_class_filter and record.get("task_class") not in task_class_filter:
        return False
    from_iso = filters["period"].get("from_utc")
    to_iso = filters["period"].get("to_utc")
    ts = state["benchmark"].get("recorded_at_map", {}).get((record["dataset_id"], record["arm"]))
    if from_iso or to_iso:
        return _ts_in_period(ts, from_iso, to_iso)
    return True


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _render_human(snapshot: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append(f"AlphaDev Analytics snapshot {snapshot.get('snapshot_id')} ({snapshot['schema']})")
    lines.append(f"Generated: {snapshot['generated_at_utc']} | projects: {', '.join(snapshot['filters']['projects'])}")
    period = snapshot["filters"].get("period", {})
    if period.get("from_utc") or period.get("to_utc"):
        lines.append(f"Period: {period.get('from_utc') or '...'} .. {period.get('to_utc') or '...'}")
    entities = snapshot["entities"]
    lines.append(
        "Entities: "
        + ", ".join(f"{key}={len(value)}" for key, value in sorted(entities.items()))
        + f", lineage_edges={len(snapshot['lineage'])}, benchmarks={len(snapshot['benchmarks'])}"
    )
    lines.append("")
    lines.append("Sources:")
    for row in snapshot["source_status"]:
        lines.append(
            f"  {row['source_id']:<28} {row['status']:<12} {row.get('detail') or ''}"
        )
    lines.append("")
    lines.append("Overview (secondary/resources; missing = UNKNOWN/NOT_RUN):")
    for key, metric in snapshot["metrics"]["overview"].items():
        lines.append(f"  {key:<26} {metric['status']:<10} {metric.get('value')} {metric.get('unit') or ''}")
    lines.append("")
    lines.append("Quality First: receipt_count="
                 f"{snapshot['quality']['receipt_count']} "
                 f"quality_verdict={snapshot['quality']['verdicts']['quality_verdict']} "
                 f"resource_verdict={snapshot['quality']['verdicts']['resource_verdict']} "
                 f"overall_verdict={snapshot['quality']['verdicts']['overall_verdict']}")
    lines.append("")
    lines.append("Benchmarks:")
    if not snapshot["benchmarks"]:
        lines.append("  NOT_RUN/UNKNOWN (no benchmark dataset)")
    else:
        for record in snapshot["benchmarks"]:
            oracle = record.get("oracle") or {}
            lines.append(
                f"  {record['dataset_id']} {record['arm']} task={record['task_id']} "
                f"class={record['task_class']} n={record['n_per_arm']} model={record.get('model_profile_id')} "
                f"oracle={oracle.get('status')} {oracle.get('passed')}/{oracle.get('total')} "
                f"overall={record.get('overall_verdict')}"
            )
    return "\n".join(lines) + "\n"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="alphadev_analytics.py",
        description="Read-only AlphaDev Analytics normalized telemetry snapshot collector (A07.3).",
    )
    parser.add_argument("--project", choices=list(PROJECT_CHOICES), default="all",
                        help="project filter (default: all)")
    parser.add_argument("--period", default=None,
                        help="UTC period filter: FROM..TO (ISO date/datetime; either side optional)")
    parser.add_argument("--output", default=None, metavar="PATH",
                        help="write snapshot JSON atomically to PATH (optional)")
    parser.add_argument("--json", action="store_true", dest="as_json",
                        help="emit deterministic snapshot JSON to stdout")
    parser.add_argument("--repo-root", default=None, help="Alpha-Wiki repository root")
    parser.add_argument("--workspace", default=None, help="evidence workspace root (post-v46-acceptance-*)")
    parser.add_argument("--opencode-db", default=None, help="OpenCode SQLite DB path (read-only)")
    parser.add_argument("--codex-db", default=None, help="Codex state SQLite DB path (read-only)")
    parser.add_argument("--codex-sessions", default=None, help="Codex sessions directory (read-only)")
    parser.add_argument("--benchmark-root", default=None, help="X2B-69 benchmark evidence root")
    parser.add_argument("--quality-root", action="append", default=None, metavar="DIR",
                        help="quality receipt root (repeatable; overrides defaults)")
    parser.add_argument("--xplan-snapshot", default=None, help="explicit X-Plan board snapshot JSON")
    parser.add_argument("--model", action="append", default=None, metavar="TEXT",
                        help="filter model profile id substring (repeatable)")
    parser.add_argument("--role", action="append", default=None, metavar="ROLE",
                        help="filter agent role (executor/reviewer/planner/orchestrator/subagent/unknown)")
    parser.add_argument("--task-class", action="append", default=None, metavar="CLASS",
                        help="filter task class (e.g. DevOps)")
    parser.add_argument("--gitlab-live", action="store_true",
                        help="enable optional read-only GitLab GET (glab api) for open MRs/pipelines")
    parser.add_argument("--itsplan-live", action="store_true",
                        help="enable optional read-only ITSPlan CLI GET for X2B-69 / 4Prime project check")
    parser.add_argument("--no-codex-rollouts", action="store_true",
                        help="skip Codex rollout parsing (Codex usage marked UNKNOWN/NOT_RUN)")
    parser.add_argument("--now", default=None, metavar="ISO",
                        help="fixed UTC timestamp for deterministic output (tests/reproducibility)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        snapshot = build_snapshot(
            project=args.project,
            period=args.period,
            repo_root=args.repo_root,
            workspace=args.workspace,
            opencode_db=args.opencode_db,
            codex_db=args.codex_db,
            codex_sessions=args.codex_sessions,
            benchmark_root=args.benchmark_root,
            quality_roots=args.quality_root,
            xplan_snapshot=args.xplan_snapshot,
            gitlab_live=args.gitlab_live,
            itsplan_live=args.itsplan_live,
            now=args.now,
            model_filter=args.model,
            role_filter=args.role,
            task_class_filter=args.task_class,
            include_rollouts=not args.no_codex_rollouts,
        )
    except ValueError as exc:
        print(f"error: {_sanitize(exc, 300)}", file=sys.stderr)
        return 2
    payload = json.dumps(snapshot, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        output_path = Path(args.output).expanduser()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = output_path.with_suffix(output_path.suffix + ".tmp")
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(output_path)
        if not args.as_json:
            sys.stdout.write(_render_human(snapshot))
            sys.stdout.write(f"\nSnapshot written: {output_path}\n")
            return 0
    if args.as_json:
        sys.stdout.write(payload)
    elif not args.output:
        sys.stdout.write(_render_human(snapshot))
    return 0


if __name__ == "__main__":
    sys.exit(main())
