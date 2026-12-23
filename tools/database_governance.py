"""AlphaDev database governance validator (AD-01-DB, stdlib-only).

This module implements static SQL/migration validation, normalized PostgreSQL
catalog fingerprints and receipts for two policy profiles:

* ``generic-postgres`` -- baseline PostgreSQL migration/catalog governance.
* ``financial-postgres`` -- adds financial policy checks that encode verified
  X2B mechanisms as concepts (ledger invariants, idempotent operations, atomic
  postings, balance/hold integrity, writer guard, tenant isolation, protected
  release compatibility).  Those rules are policy checks only; this module
  never claims they are verified on X2B, Stage or production.

It never executes SQL against a database.  ``--dsn`` is an explicitly requested
read-only ``psql`` catalog inspection with ``default_transaction_read_only=on``;
credentials are never stored or echoed in receipts.  Missing live evidence is
reported as ``NOT_RUN`` or ``UNKNOWN``, never ``PASS``.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

SCHEMA = "alphadev.database-governance/1"
PROFILE_SCHEMA = SCHEMA
RECEIPT_SCHEMA = SCHEMA
CATALOG_SCHEMA = "alphadev.postgres-catalog/1"
SQL_PARSE_SCHEMA = "alphadev.sql-parse/1"
MIGRATION_MANIFEST_SCHEMA = "alphadev.migration-manifest/1"
APPROVALS_SCHEMA = "alphadev.destructive-change-approvals/1"

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_INCOMPLETE = 2

_FAILING_SEVERITIES = frozenset({"CRITICAL", "HIGH"})
_SEVERITY_RANK = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}
_TABLE_PRIVS = frozenset({"SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"})
_FUNCTION_PRIVS = frozenset({"EXECUTE"})
_SCHEMA_PRIVS = frozenset({"USAGE", "CREATE"})


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def git_blob_sha(data: bytes | str) -> str:
    payload = data.encode("utf-8") if isinstance(data, str) else data
    header = f"blob {len(payload)}\0".encode("utf-8")
    return hashlib.sha1(header + payload).hexdigest()


def _is_sha40(value: Any) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-f]{40}", value))


def _sha40_or_unresolved(value: Any) -> str:
    return value if _is_sha40(value) else "UNRESOLVED"


def resolve_git_sha(repo: Path | str | None, ref: str = "HEAD") -> str | None:
    if not repo:
        return None
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(repo), "rev-parse", ref],
            check=False, capture_output=True, text=True, env=env, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    sha = result.stdout.strip()
    return sha if result.returncode == 0 and _is_sha40(sha) else None


def _deep_merge(base: dict[str, Any], overrides: Mapping[str, Any] | None) -> dict[str, Any]:
    out = copy.deepcopy(base)
    if not overrides:
        return out
    for key, value in overrides.items():
        if isinstance(value, Mapping) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _dedup_strings(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            out.append(value)
    return out


def _violation(code: str, severity: str, path: str, rule: str, message: str,
               evidence: str = "", migration_version: int | None = None) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "path": path,
        "rule": rule,
        "message": message,
        "evidence": evidence,
        "migration_version": migration_version,
    }


def _violation_key(v: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        v.get("code", ""), v.get("path", ""), v.get("rule", ""),
        v.get("message", ""), v.get("evidence", ""), v.get("migration_version"),
    )


def _normalize_violations(violations: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    dedup: dict[tuple[Any, ...], dict[str, Any]] = {}
    for violation in violations:
        item = dict(violation)
        item.setdefault("migration_version", None)
        if item.get("severity") not in _SEVERITY_RANK:
            item["severity"] = "HIGH"
        for key in ("code", "path", "rule", "message", "evidence"):
            if item.get(key) is None:
                item[key] = ""
        dedup.setdefault(_violation_key(item), item)
    return sorted(
        dedup.values(),
        key=lambda v: (
            _SEVERITY_RANK.get(v["severity"], 9),
            v["code"], v["path"], v["rule"], v.get("message", ""),
            v.get("evidence", ""), v.get("migration_version") or 0,
        ),
    )


def _load_json_input(source: Any, *, label: str) -> Any:
    if isinstance(source, (str, Path)):
        path = Path(source)
        return json.loads(path.read_text(encoding="utf-8"))
    if isinstance(source, Mapping) or isinstance(source, list):
        return copy.deepcopy(source)
    raise ValueError(f"{label}: expected JSON path, mapping or list")


# ---------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------


def _empty_checks() -> dict[str, Any]:
    return {
        "critical_constraints": [],
        "critical_indexes": [],
        "critical_functions": [],
        "critical_triggers": [],
        "required_columns": [],
        "required_grants": [],
        "forbidden_grants": [],
        "required_rls_tables": [],
        "require_primary_key": [],
        "require_not_null": [],
        "require_unique": [],
        "require_check": [],
        "require_foreign_key": [],
        "protected_objects": [],
    }


def _base_compatibility() -> dict[str, Any]:
    return {
        "supported_base_revisions": [],
        "supported_target_revisions": [],
        "require_additive": False,
        "allow_type_widening": True,
        "allow_column_removal": False,
        "allow_table_removal": False,
        "allow_constraint_removal": False,
        "allow_index_removal": False,
        "allow_function_removal": False,
        "allow_grant_reduction": False,
    }


def _financial_checks() -> dict[str, Any]:
    ledger_tables = [
        "public.ledger_accounts", "public.ledger_batches",
        "public.ledger_postings", "public.ledger_holds",
    ]
    checks = _empty_checks()
    checks["critical_constraints"] = [
        {"table": "public.ledger_accounts", "name": "ledger_accounts_balance_check", "kind": "check", "severity": "CRITICAL"},
        {"table": "public.ledger_postings", "name": "ledger_postings_amount_positive", "kind": "check", "severity": "CRITICAL"},
        {"table": "public.ledger_postings", "name": "ledger_postings_batch_fk", "kind": "foreign_key", "columns": ["batch_id"], "severity": "CRITICAL"},
        {"table": "public.ledger_postings", "name": "ledger_postings_account_fk", "kind": "foreign_key", "columns": ["account_id"], "severity": "CRITICAL"},
        {"table": "public.ledger_holds", "name": "ledger_holds_amount_positive", "kind": "check", "severity": "CRITICAL"},
        {"table": "public.ledger_holds", "name": "ledger_holds_account_fk", "kind": "foreign_key", "columns": ["account_id"], "severity": "CRITICAL"},
    ]
    checks["critical_indexes"] = [
        {"table": "public.ledger_postings", "name": "ledger_postings_idempotency_uq", "unique": True, "columns": ["tenant_id", "idempotency_key"], "severity": "CRITICAL"},
    ]
    checks["critical_functions"] = [
        {"name": "public.x2b_post_ledger", "signature": "public.x2b_post_ledger(text,text,text,bigint)", "security_definer": True, "search_path": "pg_catalog", "severity": "CRITICAL"},
    ]
    checks["critical_triggers"] = [
        {"table": "public.ledger_postings", "name": "ledger_postings_writer_guard", "severity": "CRITICAL"},
        {"table": "public.ledger_holds", "name": "ledger_holds_writer_guard", "severity": "CRITICAL"},
    ]
    checks["required_columns"] = [
        {"table": "public.ledger_accounts", "column": "tenant_id", "not_null": True, "type": "text", "severity": "CRITICAL"},
        {"table": "public.ledger_batches", "column": "tenant_id", "not_null": True, "type": "text", "severity": "CRITICAL"},
        {"table": "public.ledger_postings", "column": "tenant_id", "not_null": True, "type": "text", "severity": "CRITICAL"},
        {"table": "public.ledger_postings", "column": "idempotency_key", "not_null": True, "type": "text", "severity": "CRITICAL"},
        {"table": "public.ledger_holds", "column": "tenant_id", "not_null": True, "type": "text", "severity": "CRITICAL"},
        {"table": "public.ledger_holds", "column": "amount_minor", "not_null": True, "type": "bigint", "severity": "CRITICAL"},
    ]
    checks["required_grants"] = [
        {"role": "x2b_financial_app", "object_type": "table", "object": "public.ledger_postings", "privileges": ["SELECT"], "severity": "CRITICAL"},
        {"role": "x2b_financial_app", "object_type": "function", "object": "public.x2b_post_ledger(text,text,text,bigint)", "privileges": ["EXECUTE"], "severity": "CRITICAL"},
    ]
    forbidden = []
    for table in ledger_tables:
        forbidden.append({
            "role": "x2b_financial_app", "object_type": "table", "object": table,
            "privileges": ["INSERT", "UPDATE", "DELETE", "TRUNCATE"], "severity": "CRITICAL",
        })
        forbidden.append({
            "role": "PUBLIC", "object_type": "table", "object": table,
            "privileges": ["INSERT", "UPDATE", "DELETE", "TRUNCATE"], "severity": "CRITICAL",
        })
    forbidden.append({
        "role": "PUBLIC", "object_type": "function",
        "object": "public.x2b_post_ledger(text,text,text,bigint)",
        "privileges": ["EXECUTE"], "severity": "CRITICAL",
    })
    checks["forbidden_grants"] = forbidden
    checks["required_rls_tables"] = ["public.ledger_postings", "public.ledger_holds"]
    checks["require_primary_key"] = [
        {"table": t, "severity": "HIGH"} for t in ledger_tables
    ]
    checks["require_not_null"] = [
        {"table": "public.ledger_postings", "column": "amount_minor", "severity": "HIGH"},
        {"table": "public.ledger_holds", "column": "account_id", "severity": "HIGH"},
    ]
    checks["require_unique"] = [
        {"table": "public.ledger_postings", "columns": ["tenant_id", "idempotency_key"], "severity": "HIGH"},
    ]
    checks["require_check"] = [
        {"table": "public.ledger_accounts", "columns": ["balance_minor"], "severity": "HIGH"},
        {"table": "public.ledger_postings", "columns": ["amount_minor"], "severity": "HIGH"},
        {"table": "public.ledger_holds", "columns": ["amount_minor"], "severity": "HIGH"},
    ]
    checks["require_foreign_key"] = [
        {"table": "public.ledger_postings", "column": "batch_id", "severity": "HIGH"},
        {"table": "public.ledger_postings", "column": "account_id", "severity": "HIGH"},
        {"table": "public.ledger_holds", "column": "account_id", "severity": "HIGH"},
    ]
    checks["protected_objects"] = [
        {"object_type": "table", "object": table} for table in ledger_tables
    ]
    return checks


def _base_profile(name: str, description: str) -> dict[str, Any]:
    return {
        "schema": PROFILE_SCHEMA,
        "kind": "profile",
        "profile": name,
        "version": 1,
        "description": description,
        "engine": "postgresql",
        "scope": {"profile_only": True, "claims_live_verification": False},
        "migration_rules": {
            "filename_pattern": r"^(?:v|V)?(?P<version>\d+)[_-](?P<name>[A-Za-z0-9][A-Za-z0-9_-]*)\.sql$",
            "revision_zero_pad": 4,
            "require_contiguous_from_one": True,
            "require_unique_versions": True,
            "require_forward_order": True,
            "require_transaction_wrapper": True,
            "destructive_change": {
                "require_approval": True,
                "approval_required_fields": ["approved_by", "approval_ref", "reason"],
                "blocked_on_critical_objects": False,
                "detect": [
                    "drop_table", "drop_column", "drop_schema", "drop_type",
                    "drop_function", "drop_index", "drop_trigger", "drop_constraint",
                    "truncate", "alter_type_narrowing", "dynamic_destructive_sql",
                ],
            },
        },
        "catalog": {
            "schema": CATALOG_SCHEMA,
            "fingerprint_algorithm": "sha256",
            "schema_version_required": True,
        },
        "checks": _empty_checks(),
        "compatibility": _base_compatibility(),
        "financial_controls": None,
        "evidence_policy": {"require_evidence_refs": True, "no_secrets": True},
    }


def _build_builtin_profiles() -> dict[str, dict[str, Any]]:
    generic = _base_profile(
        "generic-postgres",
        "Generic PostgreSQL migration and catalog governance; destructive changes require explicit approval.",
    )
    financial = _base_profile(
        "financial-postgres",
        "Financial PostgreSQL policy profile. Encodes verified X2B mechanisms as "
        "policy concepts (ledger invariants, idempotent operations, atomic postings, "
        "balance/hold integrity, writer guard, tenant isolation, protected release "
        "compatibility). Policy rules only; no X2B/Stage/production verification is claimed.",
    )
    financial["migration_rules"]["destructive_change"]["blocked_on_critical_objects"] = True
    financial["checks"] = _financial_checks()
    financial["financial_controls"] = {
        "ledger_invariants": {
            "policy_only": True, "x2b_verification_claimed": False,
            "enforced_by": ["critical_constraints", "critical_triggers", "required_columns"],
            "description": "Ledger account/posting/hold critical constraints and protected tables.",
        },
        "idempotent_operations": {
            "policy_only": True, "x2b_verification_claimed": False,
            "enforced_by": ["critical_indexes", "require_unique"],
            "description": "Unique tenant-scoped idempotency key for posting operations.",
        },
        "atomic_postings": {
            "policy_only": True, "x2b_verification_claimed": False,
            "enforced_by": ["critical_constraints", "critical_functions"],
            "description": "Posting amount/FK invariants and SECURITY DEFINER posting function with fixed search_path.",
        },
        "balance_hold_integrity": {
            "policy_only": True, "x2b_verification_claimed": False,
            "enforced_by": ["critical_constraints", "critical_triggers", "require_check"],
            "description": "Non-negative account balance, positive hold amounts and hold account references.",
        },
        "writer_guard": {
            "policy_only": True, "x2b_verification_claimed": False,
            "enforced_by": ["forbidden_grants", "required_grants", "critical_triggers", "critical_functions"],
            "description": "Application role may not mutate ledger tables directly; guard triggers and definer function required.",
        },
        "tenant_isolation": {
            "policy_only": True, "x2b_verification_claimed": False,
            "enforced_by": ["required_columns", "required_rls_tables"],
            "description": "Tenant column on ledger tables plus enabled row-level security on posting/hold tables.",
        },
        "protected_release_compatibility": {
            "policy_only": True, "x2b_verification_claimed": False,
            "enforced_by": ["compatibility", "protected_objects"],
            "description": "Forward repair or same-schema feature-off rollback; no destructive rollback of protected ledger objects.",
            "rollback_policy": "forward_repair_or_same_schema_feature_off",
            "allow_destructive_rollback": False,
        },
    }
    return {"generic-postgres": generic, "financial-postgres": financial}


_BUILTIN_PROFILES = _build_builtin_profiles()


def get_profile(profile: str | Mapping[str, Any] = "generic-postgres",
                overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    if isinstance(profile, Mapping):
        doc = copy.deepcopy(dict(profile))
        return _deep_merge(doc, overrides)
    if profile not in _BUILTIN_PROFILES:
        raise ValueError(f"unknown-database-governance-profile: {profile}")
    return _deep_merge(_BUILTIN_PROFILES[profile], overrides)


def validate_profile(profile: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(profile, Mapping):
        return ["profile must be an object"]
    for key in ("schema", "kind", "profile", "version", "description", "engine",
                "scope", "migration_rules", "catalog", "checks", "compatibility",
                "financial_controls", "evidence_policy"):
        if key not in profile:
            errors.append(f"missing profile field: {key}")
    if profile.get("schema") != PROFILE_SCHEMA:
        errors.append(f"invalid profile schema: {profile.get('schema')!r}")
    if profile.get("kind") != "profile":
        errors.append("profile kind must be 'profile'")
    if profile.get("profile") not in ("generic-postgres", "financial-postgres"):
        errors.append("profile must be generic-postgres or financial-postgres")
    if profile.get("version") != 1:
        errors.append("profile version must be 1")
    if profile.get("engine") != "postgresql":
        errors.append("profile engine must be postgresql")
    checks = profile.get("checks")
    if isinstance(checks, Mapping):
        for key in _empty_checks():
            if key not in checks:
                errors.append(f"missing checks field: {key}")
    else:
        errors.append("checks must be an object")
    rules = profile.get("migration_rules")
    if not isinstance(rules, Mapping):
        errors.append("migration_rules must be an object")
    else:
        for key in ("filename_pattern", "revision_zero_pad", "require_contiguous_from_one",
                    "require_unique_versions", "require_forward_order",
                    "require_transaction_wrapper", "destructive_change"):
            if key not in rules:
                errors.append(f"missing migration_rules field: {key}")
        destructive = rules.get("destructive_change") if isinstance(rules, Mapping) else None
        if not isinstance(destructive, Mapping) or "require_approval" not in destructive:
            errors.append("migration_rules.destructive_change.require_approval required")
    compat = profile.get("compatibility")
    if not isinstance(compat, Mapping):
        errors.append("compatibility must be an object")
    else:
        for key in _base_compatibility():
            if key not in compat:
                errors.append(f"missing compatibility field: {key}")
    fc = profile.get("financial_controls")
    if profile.get("profile") == "financial-postgres":
        if not isinstance(fc, Mapping):
            errors.append("financial-postgres requires financial_controls")
        else:
            for key in ("ledger_invariants", "idempotent_operations", "atomic_postings",
                        "balance_hold_integrity", "writer_guard", "tenant_isolation",
                        "protected_release_compatibility"):
                item = fc.get(key)
                if not isinstance(item, Mapping):
                    errors.append(f"missing financial_control: {key}")
                elif item.get("policy_only") is not True or item.get("x2b_verification_claimed") is not False:
                    errors.append(f"financial_control {key} must be policy_only and not claim X2B verification")
    elif profile.get("profile") == "generic-postgres" and fc is not None:
        errors.append("generic-postgres must not enable financial_controls")
    return errors


# ---------------------------------------------------------------------------
# SQL lexer/splitter and parsing helpers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SqlStatement:
    text: str
    line: int
    end_line: int


def split_sql_statements(sql: str) -> list[SqlStatement]:
    """Split PostgreSQL SQL into statements, respecting comments and quoting.

    Comments are removed; string literals, quoted identifiers and dollar-quoted
    bodies stay inside their statement so function/DO bodies are never treated
    as top-level DDL.
    """
    statements: list[SqlStatement] = []
    buf: list[str] = []
    i = 0
    n = len(sql)
    line = 1
    stmt_line = 1
    started = False
    mode = "normal"
    block_depth = 0
    dollar_tag = ""
    escape_next = False

    def flush(end_line: int) -> None:
        nonlocal buf, started
        text = "".join(buf).strip()
        if text:
            statements.append(SqlStatement(text=text, line=stmt_line, end_line=end_line))
        buf = []
        started = False

    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if mode == "normal":
            if ch == "-" and nxt == "-":
                mode = "line_comment"
                i += 2
                continue
            if ch == "/" and nxt == "*":
                mode = "block_comment"
                block_depth = 1
                if buf and not buf[-1].isspace():
                    buf.append(" ")
                i += 2
                continue
            if ch == "'":
                if not started:
                    started = True
                    stmt_line = line
                buf.append(ch)
                mode = "single"
                escape_next = False
                i += 1
                continue
            if ch == '"':
                if not started:
                    started = True
                    stmt_line = line
                buf.append(ch)
                mode = "double"
                i += 1
                continue
            if ch == "$":
                tag_match = re.match(r"\$[A-Za-z_][A-Za-z0-9_]*\$|\$\$", sql[i:])
                if tag_match:
                    tag = tag_match.group(0)
                    if not started:
                        started = True
                        stmt_line = line
                    buf.append(tag)
                    dollar_tag = tag
                    mode = "dollar"
                    i += len(tag)
                    continue
            if ch == ";":
                flush(line)
                i += 1
                continue
            if not started and not ch.isspace():
                started = True
                stmt_line = line
            buf.append(ch)
            if ch == "\n":
                line += 1
            i += 1
            continue
        if mode == "line_comment":
            if ch == "\n":
                mode = "normal"
                line += 1
                if buf and not buf[-1].isspace():
                    buf.append(" ")
            i += 1
            continue
        if mode == "block_comment":
            if ch == "/" and nxt == "*":
                block_depth += 1
                i += 2
                continue
            if ch == "*" and nxt == "/":
                block_depth -= 1
                i += 2
                if block_depth == 0:
                    mode = "normal"
                continue
            if ch == "\n":
                line += 1
            i += 1
            continue
        if mode == "single":
            if escape_next:
                buf.append(ch)
                escape_next = False
            elif ch == "\\":
                buf.append(ch)
                escape_next = True
            elif ch == "'":
                buf.append(ch)
                if nxt == "'":
                    buf.append(nxt)
                    i += 2
                    continue
                mode = "normal"
            else:
                buf.append(ch)
                if ch == "\n":
                    line += 1
            i += 1
            continue
        if mode == "double":
            if ch == '"':
                buf.append(ch)
                if nxt == '"':
                    buf.append(nxt)
                    i += 2
                    continue
                mode = "normal"
            else:
                buf.append(ch)
                if ch == "\n":
                    line += 1
            i += 1
            continue
        if mode == "dollar":
            if sql.startswith(dollar_tag, i):
                buf.append(dollar_tag)
                i += len(dollar_tag)
                mode = "normal"
                continue
            buf.append(ch)
            if ch == "\n":
                line += 1
            i += 1
            continue
    flush(line)
    return statements


_QIDENT = r'(?:"[^"]+"|[A-Za-z_][A-Za-z0-9_$]*)'
_QNAME = rf"{_QIDENT}(?:\s*\.\s*{_QIDENT})?"


def _unquote_ident(token: str) -> str:
    token = token.strip()
    if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        token = token[1:-1].replace('""', '"')
    return token.lower()


def _canonical_name(raw: str, default_schema: str = "public") -> str:
    parts = [p.strip() for p in raw.split(".")]
    if len(parts) >= 2:
        schema = _unquote_ident(parts[-2])
        name = _unquote_ident(parts[-1])
    else:
        schema = default_schema
        name = _unquote_ident(parts[0])
    return f"{schema}.{name}"


def _table_short(name: str) -> str:
    return name.split(".")[-1]


def _normalize_sql_fragment(text: str) -> str:
    s = re.sub(r"\s+", " ", text.strip())
    s = re.sub(r"\(\s+", "(", s)
    s = re.sub(r"\s+\)", ")", s)
    s = re.sub(r"\s*,\s*", ", ", s)
    return s.strip()


def _strip_outer_parens(text: str) -> str:
    current = text.strip()
    while current.startswith("(") and current.endswith(")"):
        close_idx = _find_matching_paren(current, 0)
        if close_idx != len(current) - 1:
            break
        current = current[1:-1].strip()
    return current


def _normalize_check_expression(raw: str) -> str:
    return _normalize_sql_fragment(_strip_outer_parens(_normalize_sql_fragment(raw)))


def _find_matching_paren(text: str, open_index: int) -> int | None:
    depth = 0
    i = open_index
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "'":
            i += 1
            while i < n:
                if text[i] == "'":
                    if i + 1 < n and text[i + 1] == "'":
                        i += 2
                        continue
                    break
                if text[i] == "\\":
                    i += 2
                    continue
                i += 1
        elif ch == '"':
            i += 1
            while i < n:
                if text[i] == '"':
                    if i + 1 < n and text[i + 1] == '"':
                        i += 2
                        continue
                    break
                i += 1
        elif ch == "$":
            tag_match = re.match(r"\$[A-Za-z_][A-Za-z0-9_]*\$|\$\$", text[i:])
            if tag_match:
                tag = tag_match.group(0)
                end = text.find(tag, i + len(tag))
                if end == -1:
                    return None
                i = end + len(tag) - 1
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def _split_top_level(text: str, delimiter: str = ",") -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "'":
            start = i
            i += 1
            while i < n:
                if text[i] == "'":
                    if i + 1 < n and text[i + 1] == "'":
                        i += 2
                        continue
                    break
                if text[i] == "\\":
                    i += 2
                    continue
                i += 1
            buf.append(text[start:i + 1])
            i += 1
            continue
        if ch == '"':
            start = i
            i += 1
            while i < n:
                if text[i] == '"':
                    if i + 1 < n and text[i + 1] == '"':
                        i += 2
                        continue
                    break
                i += 1
            buf.append(text[start:i + 1])
            i += 1
            continue
        if ch == "$":
            tag_match = re.match(r"\$[A-Za-z_][A-Za-z0-9_]*\$|\$\$", text[i:])
            if tag_match:
                tag = tag_match.group(0)
                end = text.find(tag, i + len(tag))
                if end != -1:
                    buf.append(text[i:end + len(tag)])
                    i = end + len(tag)
                    continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == delimiter and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    if buf:
        parts.append("".join(buf).strip())
    return [part for part in parts if part]


def _normalize_type(raw: str) -> str:
    t = raw.strip().lower()
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"\s*\(\s*", "(", t)
    t = re.sub(r"\s*,\s*", ",", t)
    t = re.sub(r"\s*\)", ")", t)
    t = re.sub(r"\bcharacter varying\b", "varchar", t)
    t = re.sub(r"\btimestamp with time zone\b", "timestamptz", t)
    t = re.sub(r"\btimestamp without time zone\b", "timestamp", t)
    t = re.sub(r"\bint8\b|\bbigint\b", "bigint", t)
    t = re.sub(r"\bint4\b|\binteger\b|\bint\b", "integer", t)
    t = re.sub(r"\bint2\b|\bsmallint\b", "smallint", t)
    t = re.sub(r"\bbool\b|\bboolean\b", "boolean", t)
    t = re.sub(r"\bdecimal\b", "numeric", t)
    t = re.sub(r"\bfloat8\b|\bdouble precision\b", "double precision", t)
    t = re.sub(r"\bfloat4\b|\breal\b", "real", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def _parse_type_parts(t: str) -> tuple[str, tuple[int, ...] | None, bool]:
    t = _normalize_type(t)
    is_array = t.endswith("[]")
    base_part = t[:-2].strip() if is_array else t
    m = re.fullmatch(r"([a-z][a-z0-9_ ]*?)(?:\((\d+)(?:,(\d+))?\))?", base_part)
    if not m:
        return base_part, None, is_array
    base = m.group(1).strip()
    params: list[int] = []
    if m.group(2) is not None:
        params.append(int(m.group(2)))
    if m.group(3) is not None:
        params.append(int(m.group(3)))
    return base, (tuple(params) if params else None), is_array


def classify_type_change(old_type: str, new_type: str) -> str:
    """Return same | widening | narrowing | unknown for a column type change."""
    old_norm = _normalize_type(old_type)
    new_norm = _normalize_type(new_type)
    if old_norm == new_norm:
        return "same"
    old_base, old_params, old_array = _parse_type_parts(old_norm)
    new_base, new_params, new_array = _parse_type_parts(new_norm)
    if old_array != new_array:
        return "narrowing" if old_array and not new_array else "unknown"
    int_rank = {"smallint": 0, "integer": 1, "bigint": 2}
    if old_base in int_rank and new_base in int_rank:
        if int_rank[new_base] > int_rank[old_base]:
            return "widening"
        if int_rank[new_base] < int_rank[old_base]:
            return "narrowing"
        return "same"
    text_bases = {"text", "varchar", "char"}
    if old_base in text_bases and new_base in text_bases:
        if old_base == "text" and new_base in ("varchar", "char"):
            return "narrowing"
        if old_base in ("varchar", "char") and new_base == "text":
            return "widening"
        if old_base in ("varchar", "char") and new_base in ("varchar", "char"):
            old_len = old_params[0] if old_params else None
            new_len = new_params[0] if new_params else None
            if old_len is None and new_len is not None:
                return "narrowing"
            if old_len is not None and new_len is None:
                return "widening"
            if old_len is not None and new_len is not None:
                if new_len < old_len:
                    return "narrowing"
                if new_len > old_len:
                    return "widening"
            return "unknown"
    if old_base == "numeric" or new_base == "numeric" or old_base in int_rank or new_base in int_rank:
        if old_base in int_rank and new_base == "numeric":
            return "widening"
        if old_base == "numeric" and new_base in int_rank:
            return "narrowing"
        if old_base == "numeric" and new_base == "numeric":
            old_prec = old_params[0] if old_params else None
            old_scale = old_params[1] if old_params and len(old_params) > 1 else 0
            new_prec = new_params[0] if new_params else None
            new_scale = new_params[1] if new_params and len(new_params) > 1 else 0
            if old_prec is None and new_prec is not None:
                return "narrowing"
            if old_prec is not None and new_prec is None:
                return "widening"
            if old_prec is not None and new_prec is not None:
                if new_prec < old_prec or new_scale < old_scale:
                    return "narrowing"
                if new_prec > old_prec or new_scale > old_scale:
                    return "widening"
            return "same"
    if old_base == "timestamptz" and new_base == "timestamp":
        return "narrowing"
    if old_base == "timestamp" and new_base == "timestamptz":
        return "widening"
    if old_base == "jsonb" and new_base == "json":
        return "narrowing"
    if old_base == "json" and new_base == "jsonb":
        return "unknown"
    return "unknown"


# ---------------------------------------------------------------------------
# Catalog state and normalization
# ---------------------------------------------------------------------------


def _new_state(schema: str = "public", schema_version: str | None = None) -> dict[str, Any]:
    return {
        "schema": schema,
        "schema_version": (str(schema_version) if schema_version is not None else None),
        "tables": {},
        "functions": {},
        "grants": {},
    }


def _ensure_table(state: dict[str, Any], name: str) -> dict[str, Any]:
    tables = state["tables"]
    if name not in tables:
        tables[name] = {
            "name": name,
            "columns": {},
            "constraints": {},
            "indexes": {},
            "triggers": {},
            "rls_enabled": False,
        }
    return tables[name]


def _renumber_columns(table: dict[str, Any]) -> None:
    ordered = sorted(table["columns"].values(), key=lambda c: (c.get("position", 0), c["name"]))
    for index, col in enumerate(ordered, start=1):
        col["position"] = index


def _add_constraint(table: dict[str, Any], constraint: dict[str, Any]) -> str:
    name = constraint.get("name") or f"{_table_short(table['name'])}_{constraint.get('kind', 'constraint')}"
    base = name
    counter = 2
    while name in table["constraints"]:
        name = f"{base}_{counter}"
        counter += 1
    constraint["name"] = name
    table["constraints"][name] = constraint
    if constraint["kind"] == "primary_key":
        for column in constraint.get("columns", []):
            if column in table["columns"]:
                table["columns"][column]["not_null"] = True
    return name


def _add_grant(state: dict[str, Any], role: str, object_type: str, obj: str,
               privileges: Iterable[str], grant: bool) -> None:
    key = (role, object_type, obj)
    existing = set(state["grants"].get(key, set()))
    privs = {p.upper() for p in privileges if p}
    if grant:
        existing |= privs
    else:
        existing -= privs
    if existing:
        state["grants"][key] = existing
    else:
        state["grants"].pop(key, None)


def _expand_privileges(raw_privs: str, object_type: str) -> set[str]:
    cleaned = raw_privs.strip()
    if re.fullmatch(r"ALL(?:\s+PRIVILEGES)?", cleaned, re.I):
        if object_type == "function":
            return set(_FUNCTION_PRIVS)
        if object_type == "schema":
            return set(_SCHEMA_PRIVS)
        return set(_TABLE_PRIVS)
    privileges: set[str] = set()
    for part in _split_top_level(cleaned):
        token = re.sub(r"\s+", " ", part.strip()).upper()
        if not token:
            continue
        if token in ("ALL", "ALL PRIVILEGES"):
            return _expand_privileges("ALL", object_type)
        privileges.add(token)
    return privileges


def _normalize_column_name(raw: str) -> str:
    token = raw.strip()
    if re.fullmatch(_QIDENT, token):
        return _unquote_ident(token)
    return _normalize_sql_fragment(token).lower()


def _normalize_columns_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        text = raw.strip()
        if text.startswith("(") and text.endswith(")"):
            text = text[1:-1]
        return [_normalize_column_name(p) for p in _split_top_level(text)]
    if isinstance(raw, Sequence):
        return [_normalize_column_name(str(p)) for p in raw if str(p).strip()]
    return []


def _normalize_references(raw: str, default_schema: str = "public") -> str | None:
    text = raw.strip()
    if not text:
        return None
    m = re.match(rf"^(?P<table>{_QNAME})\s*(?:\((?P<cols>[^)]*)\))?", text, re.I | re.S)
    if not m:
        return _normalize_sql_fragment(text)
    table = _canonical_name(m.group("table"), default_schema)
    cols = _normalize_columns_list(m.group("cols")) if m.group("cols") else []
    return f"{table}({','.join(cols)})" if cols else table


def _constraint_from_definition(name: str, definition: str,
                                default_schema: str = "public") -> dict[str, Any]:
    d = _normalize_sql_fragment(definition)
    upper = d.upper()
    kind = None
    columns: list[str] = []
    expression: str | None = None
    references: str | None = None
    if upper.startswith("PRIMARY KEY"):
        kind = "primary_key"
    elif upper.startswith("UNIQUE"):
        kind = "unique"
    elif upper.startswith("CHECK"):
        kind = "check"
    elif upper.startswith("FOREIGN KEY"):
        kind = "foreign_key"
    elif "REFERENCES" in upper:
        kind = "foreign_key"
    if kind in ("primary_key", "unique", "foreign_key"):
        m = re.search(r"\(([^()]*)\)", d)
        if m:
            columns = _normalize_columns_list(m.group(1))
        if kind == "foreign_key":
            mref = re.search(rf"\bREFERENCES\s+({_QNAME})\s*(?:\(([^)]*)\))?", d, re.I)
            if mref:
                ref_table = _canonical_name(mref.group(1), default_schema)
                ref_cols = _normalize_columns_list(mref.group(2)) if mref.group(2) else []
                references = f"{ref_table}({','.join(ref_cols)})" if ref_cols else ref_table
    elif kind == "check":
        m = re.search(r"\bCHECK\s*\(", d, re.I)
        if m:
            open_idx = d.find("(", m.start())
            close_idx = _find_matching_paren(d, open_idx)
            if close_idx is not None:
                expression = _normalize_check_expression(d[open_idx + 1:close_idx])
        if expression is None:
            expression = _normalize_check_expression(d)
    else:
        # Preserve unknown constraints as check-like definitions conservatively.
        kind = "check"
        expression = d
    if not name:
        short = _table_short(default_schema)
        name = f"{short}_{kind}"
    return {
        "name": name,
        "kind": kind,
        "columns": columns,
        "expression": expression,
        "references": references,
    }


_COL_CONSTRAINT_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(?:CONSTRAINT|NOT\s+NULL|NULL|DEFAULT|PRIMARY\s+KEY|UNIQUE|CHECK|REFERENCES|GENERATED|COLLATE)(?![A-Za-z0-9_])"
)


def _extract_type_and_tail(rest: str) -> tuple[str, str]:
    depth = 0
    i = 0
    n = len(rest)
    while i < n:
        ch = rest[i]
        if ch == "'":
            i += 1
            while i < n:
                if rest[i] == "'":
                    if i + 1 < n and rest[i + 1] == "'":
                        i += 2
                        continue
                    break
                if rest[i] == "\\":
                    i += 2
                    continue
                i += 1
            i += 1
            continue
        if ch == '"':
            i += 1
            while i < n and rest[i] != '"':
                i += 1
            i += 1
            continue
        if ch == "(":
            depth += 1
            i += 1
            continue
        if ch == ")":
            depth = max(0, depth - 1)
            i += 1
            continue
        if depth == 0:
            m = _COL_CONSTRAINT_RE.match(rest, i)
            if m:
                return rest[:i].strip(), rest[i:].strip()
        i += 1
    return rest.strip(), ""


def _find_next_column_constraint(text: str) -> int | None:
    depth = 0
    i = 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "'":
            i += 1
            while i < n:
                if text[i] == "'":
                    if i + 1 < n and text[i + 1] == "'":
                        i += 2
                        continue
                    break
                if text[i] == "\\":
                    i += 2
                    continue
                i += 1
            i += 1
            continue
        if ch == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 1
            i += 1
            continue
        if ch == "(":
            depth += 1
            i += 1
            continue
        if ch == ")":
            depth = max(0, depth - 1)
            i += 1
            continue
        if depth == 0:
            m = _COL_CONSTRAINT_RE.match(text, i)
            if m:
                return i
        i += 1
    return None


def _split_leading_constraint_name(tail: str) -> tuple[str | None, str]:
    m = re.match(rf"(?i)^CONSTRAINT\s+(?P<name>{_QIDENT})\s+(?P<rest>.*)$", tail.strip(), re.S)
    if m:
        return _unquote_ident(m.group("name")), m.group("rest").strip()
    return None, tail.strip()


def _parse_reference_clause(text: str, default_schema: str = "public") -> tuple[str | None, str]:
    m = re.match(rf"(?i)^REFERENCES\s+(?P<table>{_QNAME})\s*(?:\((?P<cols>[^)]*)\))?\s*(?P<rest>.*)$", text.strip(), re.S)
    if not m:
        return None, text
    table = _canonical_name(m.group("table"), default_schema)
    cols = _normalize_columns_list(m.group("cols")) if m.group("cols") else []
    reference = f"{table}({','.join(cols)})" if cols else table
    return reference, m.group("rest").strip()


def _parse_constraint_tail(tail: str, table_name: str, default_schema: str = "public") -> dict[str, Any] | None:
    explicit_name, clause = _split_leading_constraint_name(tail)
    short = _table_short(table_name)
    if re.match(r"(?i)^PRIMARY\s+KEY\s*\(", clause):
        m = re.search(r"\((.*?)\)", clause, re.S)
        cols = _normalize_columns_list(m.group(1) if m else "")
        return {
            "name": explicit_name or f"{short}_pkey",
            "kind": "primary_key", "columns": cols, "expression": None, "references": None,
        }
    if re.match(r"(?i)^UNIQUE\s*(?:NULLS\s+NOT\s+DISTINCT\s*)?\(", clause):
        m = re.search(r"\((.*?)\)", clause, re.S)
        cols = _normalize_columns_list(m.group(1) if m else "")
        return {
            "name": explicit_name or f"{short}_{'_'.join(cols) or 'unique'}_key",
            "kind": "unique", "columns": cols, "expression": None, "references": None,
        }
    if re.match(r"(?i)^CHECK\s*\(", clause):
        open_idx = clause.find("(")
        close_idx = _find_matching_paren(clause, open_idx)
        expression = _normalize_check_expression(clause[open_idx + 1:close_idx] if close_idx is not None else clause)
        return {
            "name": explicit_name or f"{short}_check",
            "kind": "check", "columns": [], "expression": expression, "references": None,
        }
    if re.match(r"(?i)^FOREIGN\s+KEY\s*\(", clause):
        open_idx = clause.find("(")
        close_idx = _find_matching_paren(clause, open_idx)
        cols = _normalize_columns_list(clause[open_idx + 1:close_idx] if close_idx is not None else "")
        rest = clause[close_idx + 1:].strip() if close_idx is not None else ""
        references = None
        mref = re.match(rf"(?i)^REFERENCES\s+(?P<table>{_QNAME})\s*(?:\((?P<cols>[^)]*)\))?", rest)
        if mref:
            ref_table = _canonical_name(mref.group("table"), default_schema)
            ref_cols = _normalize_columns_list(mref.group("cols")) if mref.group("cols") else []
            references = f"{ref_table}({','.join(ref_cols)})" if ref_cols else ref_table
        return {
            "name": explicit_name or f"{short}_{'_'.join(cols) or 'fk'}_fkey",
            "kind": "foreign_key", "columns": cols, "expression": None, "references": references,
        }
    return None


def _parse_column_definition(definition: str, table_name: str, default_schema: str = "public") -> dict[str, Any] | None:
    m = re.match(rf"(?i)^\s*(?P<name>{_QIDENT})\s+(?P<rest>.+?)\s*$", definition, re.S)
    if not m:
        return None
    column_name = _unquote_ident(m.group("name"))
    rest = m.group("rest").strip()
    type_raw, tail = _extract_type_and_tail(rest)
    column_type = _normalize_type(type_raw) if type_raw else "text"
    not_null = False
    has_default = False
    constraints: list[dict[str, Any]] = []
    remaining = tail.strip()
    pending_name: str | None = None
    while remaining:
        remaining = remaining.lstrip()
        if not remaining:
            break
        if re.match(r"(?i)^CONSTRAINT\b", remaining):
            pending_name, remaining = _split_leading_constraint_name(remaining)
            continue
        explicit_name = pending_name
        pending_name = None
        if re.match(r"(?i)^NOT\s+NULL\b", remaining):
            not_null = True
            remaining = re.sub(r"(?i)^NOT\s+NULL\b", "", remaining, count=1).strip()
            continue
        if re.match(r"(?i)^NULL\b", remaining):
            remaining = re.sub(r"(?i)^NULL\b", "", remaining, count=1).strip()
            continue
        if re.match(r"(?i)^DEFAULT\b", remaining):
            has_default = True
            remaining = re.sub(r"(?i)^DEFAULT\b", "", remaining, count=1).lstrip()
            next_idx = _find_next_column_constraint(remaining)
            if next_idx is None:
                break
            remaining = remaining[next_idx:].strip()
            continue
        if re.match(r"(?i)^PRIMARY\s+KEY\b", remaining):
            not_null = True
            constraints.append({
                "name": explicit_name or f"{_table_short(table_name)}_pkey",
                "kind": "primary_key", "columns": [column_name], "expression": None, "references": None,
            })
            remaining = re.sub(r"(?i)^PRIMARY\s+KEY\b", "", remaining, count=1).strip()
            continue
        if re.match(r"(?i)^UNIQUE\b", remaining):
            constraints.append({
                "name": explicit_name or f"{_table_short(table_name)}_{column_name}_key",
                "kind": "unique", "columns": [column_name], "expression": None, "references": None,
            })
            remaining = re.sub(r"(?i)^UNIQUE\b", "", remaining, count=1).strip()
            continue
        if re.match(r"(?i)^CHECK\s*\(", remaining):
            open_idx = remaining.find("(")
            close_idx = _find_matching_paren(remaining, open_idx)
            expr = _normalize_check_expression(remaining[open_idx + 1:close_idx] if close_idx is not None else "")
            constraints.append({
                "name": explicit_name or f"{_table_short(table_name)}_{column_name}_check",
                "kind": "check", "columns": [], "expression": expr, "references": None,
            })
            remaining = remaining[close_idx + 1:].strip() if close_idx is not None else ""
            continue
        if re.match(r"(?i)^REFERENCES\b", remaining):
            reference, rest_after = _parse_reference_clause(remaining, default_schema)
            constraints.append({
                "name": explicit_name or f"{_table_short(table_name)}_{column_name}_fkey",
                "kind": "foreign_key", "columns": [column_name], "expression": None, "references": reference,
            })
            # Drop common referential actions.
            rest_after = re.sub(r"(?i)^(?:\s+(?:ON\s+(?:DELETE|UPDATE)\s+(?:NO\s+ACTION|RESTRICT|CASCADE|SET\s+NULL|SET\s+DEFAULT)|MATCH\s+\w+|DEFERRABLE|INITIALLY\s+\w+))*\s*", "", rest_after).strip()
            remaining = rest_after
            continue
        if re.match(r"(?i)^(?:GENERATED|COLLATE)\b", remaining):
            remaining = re.sub(r"(?i)^(?:GENERATED|COLLATE)\b[^\s]*\s*", "", remaining, count=1).strip()
            # COLLATE takes one identifier.
            if remaining and not _COL_CONSTRAINT_RE.match(remaining):
                remaining = remaining.split(None, 1)[1].strip() if " " in remaining else ""
            continue
        # Unknown fragment: stop rather than loop forever.
        break
    return {
        "column": {
            "name": column_name,
            "type": column_type,
            "not_null": not_null,
            "position": 0,
        },
        "constraints": constraints,
        "has_default": has_default,
    }


def _parse_create_table(statement: str, state: dict[str, Any], schema: str) -> dict[str, Any] | None:
    m = re.match(
        rf"(?is)^CREATE\s+(?:(?:GLOBAL|LOCAL)\s+)?(?:UNLOGGED\s+|TEMP(?:ORARY)?\s+)?TABLE\s+"
        rf"(?P<ine>IF\s+NOT\s+EXISTS\s+)?(?P<name>{_QNAME})\s*\(",
        statement.strip(),
    )
    if not m:
        return None
    table_name = _canonical_name(m.group("name"), schema)
    open_idx = statement.find("(", m.end() - 1)
    close_idx = _find_matching_paren(statement, open_idx)
    if close_idx is None:
        return None
    body = statement[open_idx + 1:close_idx]
    items = _split_top_level(body)
    table = _ensure_table(state, table_name)
    column_defs: list[dict[str, Any]] = []
    pending_constraints: list[dict[str, Any]] = []
    for item in items:
        stripped = item.strip()
        if not stripped:
            continue
        if re.match(r"(?i)^CONSTRAINT\b", stripped) or re.match(
            r"(?i)^(?:PRIMARY\s+KEY|UNIQUE|CHECK|FOREIGN\s+KEY|EXCLUDE|LIKE)\b", stripped
        ):
            constraint = _parse_constraint_tail(stripped, table_name, schema)
            if constraint:
                pending_constraints.append(constraint)
            continue
        parsed_col = _parse_column_definition(stripped, table_name, schema)
        if parsed_col:
            column_defs.append(parsed_col)
    if table["columns"] and table["columns"]:
        # CREATE TABLE on existing table: IF NOT EXISTS keeps old definition;
        # otherwise merge new columns/constraints deterministically.
        pass
    next_position = max((c.get("position", 0) for c in table["columns"].values()), default=0)
    for parsed_col in column_defs:
        col = parsed_col["column"]
        if col["name"] in table["columns"]:
            continue
        next_position += 1
        col["position"] = next_position
        table["columns"][col["name"]] = col
        for constraint in parsed_col["constraints"]:
            _add_constraint(table, constraint)
    for constraint in pending_constraints:
        _add_constraint(table, constraint)
    _renumber_columns(table)
    return {"table": table_name, "if_not_exists": bool(m.group("ine"))}


def _parse_create_index(statement: str, default_schema: str = "public") -> dict[str, Any] | None:
    m = re.match(
        rf"(?is)^CREATE\s+(?P<unique>UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?"
        rf"(?P<name>{_QIDENT})\s+ON\s+(?:ONLY\s+)?(?P<table>{_QNAME})\s*",
        statement.strip(),
    )
    if not m:
        return None
    rest = statement[m.end():].strip()
    # Optional USING method.
    rest = re.sub(r"(?i)^USING\s+\w+\s*", "", rest).strip()
    if not rest.startswith("("):
        return None
    close_idx = _find_matching_paren(rest, 0)
    if close_idx is None:
        return None
    columns_raw = rest[1:close_idx]
    tail = rest[close_idx + 1:].strip()
    where = None
    mwhere = re.search(r"(?is)\bWHERE\s+(.+)$", tail)
    if mwhere:
        where = _normalize_sql_fragment(mwhere.group(1))
    columns = [_normalize_column_name(c) for c in _split_top_level(columns_raw)]
    return {
        "name": _unquote_ident(m.group("name")),
        "table": _canonical_name(m.group("table"), default_schema),
        "unique": bool(m.group("unique")),
        "columns": columns,
        "where": where,
    }


def _normalize_search_path(raw: str | None) -> str | None:
    if raw is None:
        return None
    value = raw.strip().strip("'\"")
    if not value:
        return None
    parts = [p.strip().strip("\"'").lower() for p in value.split(",") if p.strip()]
    return ", ".join(parts) if parts else None


def _extract_arg_type(arg: str) -> str:
    text = arg.strip()
    if not text:
        return ""
    text = re.sub(r"(?i)\s+(?:DEFAULT|=)\s+.*$", "", text).strip()
    text = re.sub(r"(?i)^(?:INOUT|IN|OUT|VARIADIC)\s+", "", text).strip()
    # Drop simple argument name if present.
    if " " in text:
        parts = text.split(None, 1)
        first = parts[0].strip('"').lower()
        known_starts = {
            "double", "character", "char", "varchar", "timestamp", "time", "bit",
            "interval", "numeric", "decimal", "integer", "int", "bigint", "smallint",
            "text", "boolean", "bool", "json", "jsonb", "uuid", "date", "real", "oid",
        }
        if first not in known_starts and not first.endswith("[]"):
            text = parts[1].strip()
    return _normalize_type(text)


def _parse_arg_types(args_raw: str) -> list[str]:
    if not args_raw.strip():
        return []
    types: list[str] = []
    for part in _split_top_level(args_raw):
        arg_type = _extract_arg_type(part)
        if arg_type:
            types.append(arg_type)
    return types


def _normalize_function_target(raw: str, default_schema: str = "public") -> tuple[str, str, list[str]]:
    text = raw.strip()
    if "(" in text and text.endswith(")"):
        base_raw, args_raw = text.split("(", 1)
        args_raw = args_raw[:-1]
    else:
        base_raw, args_raw = text, ""
    base = _canonical_name(base_raw, default_schema)
    if args_raw.strip():
        # Signature targets list types; also tolerate names+types.
        args = _parse_arg_types(args_raw)
    else:
        args = []
    signature = f"{base}({','.join(args)})"
    return base, signature, args


def _parse_create_function(statement: str, default_schema: str = "public") -> dict[str, Any] | None:
    m = re.match(
        rf"(?is)^CREATE\s+(?:OR\s+REPLACE\s+)?(?:FUNCTION|PROCEDURE)\s+(?P<name>{_QNAME})\s*\(",
        statement.strip(),
    )
    if not m:
        return None
    open_idx = statement.find("(", m.end() - 1)
    close_idx = _find_matching_paren(statement, open_idx)
    if close_idx is None:
        return None
    args_raw = statement[open_idx + 1:close_idx]
    rest = statement[close_idx + 1:]
    base = _canonical_name(m.group("name"), default_schema)
    args = _parse_arg_types(args_raw)
    signature = f"{base}({','.join(args)})"
    security_definer = bool(re.search(r"(?i)\bSECURITY\s+DEFINER\b", rest))
    search_path = None
    mpath = re.search(
        r"(?is)\bSET\s+search_path\s*(?:=|TO)\s*(?P<val>[^;\n]+?)(?=(?:\s+(?:AS|LANGUAGE|SECURITY|VOLATILE|STABLE|IMMUTABLE|COST|ROWS|PARALLEL|RETURNS|SET)\b)|\s*$)",
        rest,
    )
    if mpath:
        search_path = _normalize_search_path(mpath.group("val"))
    return {
        "name": base,
        "signature": signature,
        "security_definer": security_definer,
        "search_path": search_path,
    }


def _parse_create_trigger(statement: str, default_schema: str = "public") -> dict[str, Any] | None:
    m = re.match(
        rf"(?is)^CREATE\s+(?:OR\s+REPLACE\s+)?(?:CONSTRAINT\s+)?TRIGGER\s+(?P<name>{_QIDENT})\s+.*?\bON\s+(?P<table>{_QNAME})",
        statement.strip(),
    )
    if not m:
        return None
    return {
        "name": _unquote_ident(m.group("name")),
        "table": _canonical_name(m.group("table"), default_schema),
    }


def _extract_dollar_bodies(statement: str) -> list[str]:
    bodies: list[str] = []
    i = 0
    while True:
        m = re.search(r"\$[A-Za-z_][A-Za-z0-9_]*\$|\$\$", statement[i:])
        if not m:
            break
        tag = m.group(0)
        start = i + m.end()
        end = statement.find(tag, start)
        if end == -1:
            break
        bodies.append(statement[start:end])
        i = end + len(tag)
    return bodies


def _parse_grant(statement: str, state: dict[str, Any], schema: str) -> list[dict[str, Any]]:
    """Apply GRANT/REVOKE to state and return parsed operation metadata."""
    text = re.sub(r"(?is)\s+(?:WITH\s+GRANT\s+OPTION|CASCADE|RESTRICT)\s*$", "", statement.strip()).strip()
    m = re.match(r"(?is)^(?P<verb>GRANT|REVOKE)\s+(?P<body>.+)$", text)
    if not m:
        return []
    verb = m.group("verb").upper()
    body = m.group("body")
    mon = re.search(r"(?is)\bON\b", body)
    if not mon:
        return []
    privs_raw = body[:mon.start()].strip()
    after_on = body[mon.end():].strip()
    separator = r"\bTO\b" if verb == "GRANT" else r"\bFROM\b"
    mto = re.search(rf"(?is){separator}", after_on)
    if not mto:
        return []
    objects_raw = after_on[:mto.start()].strip()
    roles_raw = after_on[mto.end():].strip()
    roles_part = roles_raw.split(",")
    roles = []
    for role in roles_part:
        token = role.strip()
        if not token:
            continue
        roles.append("PUBLIC" if token.upper() == "PUBLIC" else _unquote_ident(token))
    object_type = "table"
    objects: list[str] = []
    upper_objects = objects_raw.upper()
    if upper_objects.startswith("ALL TABLES IN SCHEMA"):
        schema_name = _unquote_ident(objects_raw.split("SCHEMA", 1)[1].strip())
        objects = sorted(name for name in state["tables"] if name.startswith(f"{schema_name}."))
        object_type = "table"
    elif upper_objects.startswith("TABLE "):
        object_type = "table"
        objects = [_canonical_name(p, schema) for p in _split_top_level(objects_raw[6:].strip())]
    elif upper_objects.startswith("FUNCTION ") or upper_objects.startswith("PROCEDURE "):
        object_type = "function"
        raw_part = objects_raw.split(None, 1)[1].strip()
        objects = [_normalize_function_target(p, schema)[1] for p in _split_top_level(raw_part)]
    elif upper_objects.startswith("SCHEMA "):
        object_type = "schema"
        objects = [_unquote_ident(p) for p in _split_top_level(objects_raw.split(None, 1)[1].strip())]
    else:
        object_type = "table"
        objects = [_canonical_name(p, schema) for p in _split_top_level(objects_raw)]
    operations: list[dict[str, Any]] = []
    for obj in objects:
        if object_type == "table":
            privs = _expand_privileges(privs_raw, "table")
        elif object_type == "function":
            privs = _expand_privileges(privs_raw, "function")
        else:
            privs = _expand_privileges(privs_raw, "schema")
        for role in roles:
            _add_grant(state, role, object_type, obj, privs, verb == "GRANT")
            operations.append({
                "verb": verb, "role": role, "object_type": object_type,
                "object": obj, "privileges": sorted(privs),
            })
    return operations


def _drop_remove_from_state(state: dict[str, Any], object_type: str, obj: str) -> list[str]:
    """Remove object from state; return affected target keys for critical checks."""
    targets: list[str] = []
    tables = state["tables"]
    if object_type == "table":
        if obj in tables:
            table = tables[obj]
            for name in sorted(table["constraints"]):
                targets.append(f"constraint:{obj}.{name}")
            for name in sorted(table["indexes"]):
                targets.append(f"index:{obj}.{name}")
            for name in sorted(table["triggers"]):
                targets.append(f"trigger:{obj}.{name}")
            del tables[obj]
        targets.insert(0, f"table:{obj}")
    elif object_type == "column":
        table_name, _, col_name = obj.rpartition(".")
        if table_name in tables and col_name in tables[table_name]["columns"]:
            table = tables[table_name]
            for cname, constraint in list(table["constraints"].items()):
                if col_name in constraint.get("columns", []):
                    targets.append(f"constraint:{table_name}.{cname}")
                    del table["constraints"][cname]
            for iname, index in list(table["indexes"].items()):
                if col_name in index.get("columns", []):
                    targets.append(f"index:{table_name}.{iname}")
                    del table["indexes"][iname]
            del table["columns"][col_name]
            _renumber_columns(table)
        targets.insert(0, f"column:{obj}")
    elif object_type == "constraint":
        table_name, _, cname = obj.rpartition(".")
        if table_name in tables and cname in tables[table_name]["constraints"]:
            del tables[table_name]["constraints"][cname]
        targets.append(f"constraint:{obj}")
    elif object_type == "index":
        table_name, _, iname = obj.rpartition(".")
        found = False
        if table_name in tables and iname in tables[table_name]["indexes"]:
            del tables[table_name]["indexes"][iname]
            found = True
        if not found:
            for tname, table in list(tables.items()):
                if iname in table["indexes"]:
                    del table["indexes"][iname]
                    found = True
                    break
        targets.append(f"index:{obj}")
    elif object_type == "trigger":
        table_name, _, tname = obj.rpartition(".")
        if table_name in tables and tname in tables[table_name]["triggers"]:
            del tables[table_name]["triggers"][tname]
        targets.append(f"trigger:{obj}")
    elif object_type == "function":
        obj_base = obj.split("(", 1)[0]
        for sig in list(state["functions"]):
            if sig == obj or sig.split("(", 1)[0] == obj_base:
                del state["functions"][sig]
                targets.append(f"function:{sig}")
        targets.append(f"function:{obj}")
    elif object_type == "schema":
        # Drop schema objects conservatively.
        for tname in [t for t in tables if t.startswith(f"{obj}.")]:
            targets.extend(_drop_remove_from_state(state, "table", tname))
        targets.append(f"schema:{obj}")
    elif object_type == "type":
        targets.append(f"type:{obj}")
    return targets


def _apply_sql_state(state: dict[str, Any], sql: str, *, path: str = "<sql>",
                     schema: str = "public", context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Parse and apply SQL DDL to *state*; return static analysis details."""
    context = context or {}
    statements = split_sql_statements(sql)
    destructives: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    type_changes: list[dict[str, Any]] = []
    unsafe_changes: list[dict[str, Any]] = []
    parsed_statements: list[dict[str, Any]] = []
    existing_objects = context.get("existing_objects", {})

    def add_destructive(category: str, code: str, stmt: SqlStatement, object_type: str,
                        obj: str, targets: list[str], detail: str = "") -> None:
        destructives.append({
            "code": code,
            "category": category,
            "path": path,
            "line": stmt.line,
            "statement_sha256": sha256_text(stmt.text),
            "object_type": object_type,
            "object": obj,
            "targets": _dedup_strings(targets),
            "detail": detail,
        })

    for stmt in statements:
        text = stmt.text.strip()
        if not text:
            continue
        keyword_match = re.match(r"(?i)^([A-Za-z]+)", text)
        keyword = keyword_match.group(1).upper() if keyword_match else ""
        kind = "other"
        try:
            if keyword in ("BEGIN", "COMMIT", "END", "ROLLBACK", "SAVEPOINT", "RELEASE") or re.match(
                r"(?i)^START\s+TRANSACTION\b", text
            ):
                kind = "transaction"
            elif re.match(r"(?i)^CREATE\s+(?:(?:GLOBAL|LOCAL)\s+)?(?:UNLOGGED\s+|TEMP(?:ORARY)?\s+)?TABLE\b", text):
                kind = "create_table"
                _parse_create_table(text, state, schema)
            elif re.match(r"(?i)^ALTER\s+TABLE\b", text):
                kind = "alter_table"
                m = re.match(
                    rf"(?is)^ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?(?P<name>{_QNAME})\s+(?P<actions>.+)$",
                    text,
                )
                if m:
                    table_name = _canonical_name(m.group("name"), schema)
                    actions = _split_top_level(m.group("actions"))
                    table = state["tables"].get(table_name)
                    for action in actions:
                        action = action.strip()
                        if not action:
                            continue
                        if re.match(r"(?i)^DROP\s+COLUMN\b", action):
                            mc = re.match(rf"(?is)^DROP\s+COLUMN\s+(?:IF\s+EXISTS\s+)?(?P<col>{_QIDENT})", action)
                            col = _unquote_ident(mc.group("col")) if mc else ""
                            obj = f"{table_name}.{col}"
                            targets = _drop_remove_from_state(state, "column", obj) if col else [f"column:{obj}"]
                            add_destructive("drop_column", "DESTRUCTIVE_DROP_COLUMN", stmt, "column", obj, targets)
                            continue
                        if re.match(r"(?i)^DROP\s+CONSTRAINT\b", action):
                            mc = re.match(rf"(?is)^DROP\s+CONSTRAINT\s+(?:IF\s+EXISTS\s+)?(?P<name>{_QIDENT})", action)
                            cname = _unquote_ident(mc.group("name")) if mc else ""
                            obj = f"{table_name}.{cname}"
                            targets = _drop_remove_from_state(state, "constraint", obj)
                            add_destructive("drop_constraint", "DESTRUCTIVE_DROP_CONSTRAINT", stmt, "constraint", obj, targets)
                            continue
                        if re.match(r"(?i)^ADD\s+COLUMN\b", action):
                            mc = re.match(r"(?is)^ADD\s+COLUMN\s+(?:IF\s+NOT\s+EXISTS\s+)?(?P<defn>.+)$", action)
                            if mc and table is not None:
                                parsed_col = _parse_column_definition(mc.group("defn"), table_name, schema)
                                if parsed_col:
                                    col = parsed_col["column"]
                                    if col["name"] not in table["columns"]:
                                        col["position"] = max((c.get("position", 0) for c in table["columns"].values()), default=0) + 1
                                        table["columns"][col["name"]] = col
                                        _renumber_columns(table)
                                    for constraint in parsed_col["constraints"]:
                                        _add_constraint(table, constraint)
                                    if col["not_null"] and not parsed_col["has_default"]:
                                        unsafe_changes.append({
                                            "code": "UPGRADE_UNSAFE_NOT_NULL_ADD",
                                            "table": table_name, "column": col["name"],
                                            "path": path, "line": stmt.line,
                                        })
                            continue
                        if re.match(r"(?i)^ADD\s+(?:CONSTRAINT\b|PRIMARY\s+KEY\b|UNIQUE\b|CHECK\b|FOREIGN\s+KEY\b)", action):
                            clause = re.sub(r"(?i)^ADD\s+", "", action, count=1).strip()
                            constraint = _parse_constraint_tail(clause, table_name, schema)
                            if constraint and table is not None:
                                _add_constraint(table, constraint)
                            continue
                        mtype = re.match(
                            rf"(?is)^ALTER\s+COLUMN\s+(?P<col>{_QIDENT})\s+(?:SET\s+DATA\s+)?TYPE\s+(?P<newtype>.+?)(?:\s+COLLATE\s+\S+)?(?:\s+USING\s+.+)?$",
                            action,
                        )
                        if mtype:
                            col_name = _unquote_ident(mtype.group("col"))
                            new_type_raw = mtype.group("newtype")
                            # Strip trailing USING if regex non-greedy caught it.
                            new_type_raw = re.split(r"(?i)\s+USING\s+", new_type_raw, maxsplit=1)[0]
                            new_type_raw = re.sub(r"(?i)\s+COLLATE\s+\S+\s*$", "", new_type_raw)
                            new_type = _normalize_type(new_type_raw)
                            old_type = None
                            if table is not None and col_name in table["columns"]:
                                old_type = table["columns"][col_name]["type"]
                                table["columns"][col_name]["type"] = new_type
                            if old_type is None:
                                classification = "unknown"
                            else:
                                classification = classify_type_change(old_type, new_type)
                            type_changes.append({
                                "table": table_name, "column": col_name,
                                "old_type": old_type, "new_type": new_type,
                                "classification": classification,
                                "path": path, "line": stmt.line,
                            })
                            if classification in ("narrowing", "unknown"):
                                targets = [f"column:{table_name}.{col_name}", f"table:{table_name}"]
                                add_destructive(
                                    "alter_type_narrowing", "DESTRUCTIVE_ALTER_TYPE_NARROWING",
                                    stmt, "column", f"{table_name}.{col_name}", targets,
                                    detail=f"{old_type or 'UNKNOWN'} -> {new_type} ({classification})",
                                )
                            continue
                        mnull = re.match(rf"(?is)^ALTER\s+COLUMN\s+(?P<col>{_QIDENT})\s+(?P<op>SET|DROP)\s+NOT\s+NULL\b", action)
                        if mnull:
                            col_name = _unquote_ident(mnull.group("col"))
                            if table is not None and col_name in table["columns"]:
                                if mnull.group("op").upper() == "SET":
                                    table["columns"][col_name]["not_null"] = True
                                    unsafe_changes.append({
                                        "code": "UPGRADE_UNSAFE_NOT_NULL_TIGHTENING",
                                        "table": table_name, "column": col_name,
                                        "path": path, "line": stmt.line,
                                    })
                                else:
                                    table["columns"][col_name]["not_null"] = False
                            continue
                        mrls = re.match(r"(?i)^(ENABLE|DISABLE)\s+ROW\s+LEVEL\s+SECURITY\b", action)
                        if mrls:
                            if table is not None:
                                table["rls_enabled"] = mrls.group(1).upper() == "ENABLE"
                            continue
                        # Other ALTER actions (SET, OWNER, RENAME etc.) are out of static scope.
            elif re.match(r"(?i)^ALTER\s+TYPE\b", text):
                kind = "alter_type"
                if re.search(r"(?i)\b(?:DROP\s+ATTRIBUTE|DROP\s+VALUE|RENAME\s+VALUE)\b", text):
                    add_destructive("drop_type", "DESTRUCTIVE_ALTER_TYPE", stmt, "type", text.split(None, 2)[2].split()[0], [])
            elif re.match(r"(?i)^CREATE\s+(?:UNIQUE\s+)?INDEX\b", text):
                kind = "create_index"
                index = _parse_create_index(text, schema)
                if index:
                    table = _ensure_table(state, index["table"])
                    table["indexes"][index["name"]] = {
                        "name": index["name"], "unique": index["unique"],
                        "columns": index["columns"], "where": index["where"],
                    }
            elif re.match(r"(?i)^CREATE\s+(?:OR\s+REPLACE\s+)?(?:FUNCTION|PROCEDURE)\b", text):
                kind = "create_function"
                function = _parse_create_function(text, schema)
                if function:
                    state["functions"][function["signature"]] = function
            elif re.match(r"(?i)^CREATE\s+(?:OR\s+REPLACE\s+)?(?:CONSTRAINT\s+)?TRIGGER\b", text):
                kind = "create_trigger"
                trigger = _parse_create_trigger(text, schema)
                if trigger:
                    table = _ensure_table(state, trigger["table"])
                    table["triggers"][trigger["name"]] = trigger
            elif re.match(r"(?i)^(?:GRANT|REVOKE)\b", text):
                kind = "grant"
                _parse_grant(text, state, schema)
            elif re.match(r"(?i)^DROP\s+", text):
                kind = "drop"
                md = re.match(rf"(?is)^DROP\s+(?P<type>TABLE|SCHEMA|TYPE|DOMAIN|SEQUENCE|VIEW|MATERIALIZED\s+VIEW|FUNCTION|PROCEDURE|TRIGGER|INDEX|POLICY|RULE|EXTENSION|OWNED)\s+(?P<rest>.+)$", text)
                if md:
                    raw_type = re.sub(r"\s+", " ", md.group("type").upper())
                    rest = md.group("rest").strip()
                    rest = re.sub(r"(?i)^(?:CONCURRENTLY\s+|IF\s+EXISTS\s+)", "", rest).strip()
                    rest = re.sub(r"(?i)\s+(?:CASCADE|RESTRICT)\s*$", "", rest).strip()
                    if raw_type == "TRIGGER":
                        mt = re.match(rf"(?is)^(?P<name>{_QIDENT})\s+ON\s+(?P<table>{_QNAME})", rest)
                        if mt:
                            obj = f"{_canonical_name(mt.group('table'), schema)}.{_unquote_ident(mt.group('name'))}"
                            targets = _drop_remove_from_state(state, "trigger", obj)
                            add_destructive("drop_trigger", "DESTRUCTIVE_DROP_TRIGGER", stmt, "trigger", obj, targets)
                        else:
                            add_destructive("drop_trigger", "DESTRUCTIVE_DROP_TRIGGER", stmt, "trigger", rest, [f"trigger:{rest}"])
                    elif raw_type in ("FUNCTION", "PROCEDURE"):
                        parts = _split_top_level(rest)
                        for part in parts:
                            base, sig, _ = _normalize_function_target(part, schema)
                            targets = _drop_remove_from_state(state, "function", sig)
                            add_destructive("drop_function", "DESTRUCTIVE_DROP_FUNCTION", stmt, "function", sig, targets)
                    elif raw_type == "INDEX":
                        for part in _split_top_level(rest):
                            iname = _unquote_ident(part)
                            # Unknown table: drop by name across tables.
                            targets = _drop_remove_by_index_name(state, iname)
                            add_destructive("drop_index", "DESTRUCTIVE_DROP_INDEX", stmt, "index", iname, targets)
                    elif raw_type == "TABLE":
                        for part in _split_top_level(rest):
                            tname = _canonical_name(part, schema)
                            targets = _drop_remove_from_state(state, "table", tname)
                            add_destructive("drop_table", "DESTRUCTIVE_DROP_TABLE", stmt, "table", tname, targets)
                    elif raw_type == "SCHEMA":
                        for part in _split_top_level(rest):
                            sname = _unquote_ident(part)
                            targets = _drop_remove_from_state(state, "schema", sname)
                            add_destructive("drop_schema", "DESTRUCTIVE_DROP_SCHEMA", stmt, "schema", sname, targets)
                    else:
                        category = "drop_type" if raw_type in ("TYPE", "DOMAIN") else "drop_table"
                        code = "DESTRUCTIVE_DROP_TYPE" if category == "drop_type" else f"DESTRUCTIVE_DROP_{raw_type.replace(' ', '_')}"
                        for part in _split_top_level(rest):
                            obj = _unquote_ident(part)
                            targets = [f"{category}:{obj}"]
                            if raw_type == "TYPE":
                                targets = _drop_remove_from_state(state, "type", obj)
                            add_destructive(category, code, stmt, raw_type.lower(), obj, targets)
            elif re.match(r"(?i)^TRUNCATE\b", text):
                kind = "truncate"
                rest = re.sub(r"(?i)^TRUNCATE\s+(?:TABLE\s+)?", "", text).strip()
                rest = re.sub(r"(?i)\s+(?:CASCADE|RESTRICT)\s*$", "", rest).strip()
                for part in _split_top_level(rest):
                    tname = _canonical_name(part.strip(), schema)
                    add_destructive("truncate", "DESTRUCTIVE_TRUNCATE", stmt, "table", tname, [f"table:{tname}"])
            elif re.match(r"(?i)^DO\b", text):
                kind = "do"
                for body in _extract_dollar_bodies(text):
                    if re.search(r"(?i)\b(?:DROP\s+(?:TABLE|COLUMN|SCHEMA|TYPE|FUNCTION|INDEX|TRIGGER|CONSTRAINT)|TRUNCATE)\b", body):
                        add_destructive(
                            "dynamic_destructive_sql", "DESTRUCTIVE_DYNAMIC_SQL", stmt,
                            "dynamic", f"DO block at line {stmt.line}", [f"dynamic:{path}:{stmt.line}"],
                        )
                        break
                warnings.append({"code": "DYNAMIC_SQL_REVIEW_REQUIRED", "path": path, "line": stmt.line})
            elif re.match(r"(?i)^INSERT\b|^UPDATE\b|^DELETE\b|^SELECT\b|^WITH\b", text):
                kind = "dml"
            else:
                kind = "other"
        except Exception as exc:  # defensive: parser must never crash validation
            warnings.append({"code": "SQL_PARSE_WARNING", "path": path, "line": stmt.line, "detail": type(exc).__name__})
        parsed_statements.append({"line": stmt.line, "keyword": keyword, "kind": kind})

    return {
        "statements": statements,
        "parsed_statements": parsed_statements,
        "destructives": destructives,
        "warnings": warnings,
        "type_changes": type_changes,
        "unsafe_changes": unsafe_changes,
    }


def _drop_remove_by_index_name(state: dict[str, Any], index_name: str) -> list[str]:
    targets: list[str] = []
    for tname, table in state["tables"].items():
        if index_name in table["indexes"]:
            del table["indexes"][index_name]
            targets.append(f"index:{tname}.{index_name}")
    targets.append(f"index:{index_name}")
    return targets


def parse_sql(sql: str, path: str = "<sql>", schema: str = "public") -> dict[str, Any]:
    """Parse one SQL string and return statements, transaction info and effects."""
    state = _new_state(schema)
    result = _apply_sql_state(state, sql, path=path, schema=schema)
    statements = result["statements"]
    transaction = _transaction_info(statements)
    catalog = _state_to_catalog(state)
    return {
        "schema": SQL_PARSE_SCHEMA,
        "path": path,
        "statement_count": len(statements),
        "statements": result["parsed_statements"],
        "transaction": transaction,
        "destructive": [
            {k: item[k] for k in ("code", "category", "path", "line", "statement_sha256", "object_type", "object", "detail")}
            for item in result["destructives"]
        ],
        "type_changes": result["type_changes"],
        "warnings": result["warnings"],
        "catalog": catalog,
    }


def _transaction_info(statements: Sequence[SqlStatement]) -> dict[str, Any]:
    def first_kw(text: str) -> str:
        m = re.match(r"(?i)^([A-Za-z]+)", text.strip())
        return m.group(1).upper() if m else ""

    keywords = [first_kw(s.text) for s in statements]
    # Treat "START TRANSACTION" as begin.
    normalized: list[str] = []
    for stmt in statements:
        if re.match(r"(?i)^START\s+TRANSACTION\b", stmt.text.strip()):
            normalized.append("BEGIN")
        else:
            normalized.append(first_kw(stmt.text))
    begin_count = sum(1 for kw in normalized if kw == "BEGIN")
    commit_count = sum(1 for kw in normalized if kw in ("COMMIT", "END"))
    rollback_count = sum(1 for kw in normalized if kw == "ROLLBACK")
    first_is_begin = bool(normalized) and normalized[0] == "BEGIN"
    last_is_commit = bool(normalized) and normalized[-1] in ("COMMIT", "END")
    wrapped = bool(statements) and first_is_begin and last_is_commit and begin_count == 1 and commit_count == 1 and rollback_count == 0
    balanced = begin_count == commit_count and (begin_count > 0 or commit_count == 0) and rollback_count == 0
    return {
        "wrapped": wrapped,
        "balanced": balanced,
        "begin_count": begin_count,
        "commit_count": commit_count,
        "rollback_count": rollback_count,
        "first_is_begin": first_is_begin,
        "last_is_commit": last_is_commit,
        "statement_count": len(statements),
        "keywords": keywords,
    }


def _state_to_catalog(state: dict[str, Any], schema_version: str | None = None) -> dict[str, Any]:
    version = schema_version if schema_version is not None else state.get("schema_version")
    tables_out: dict[str, Any] = {}
    for tname in sorted(state["tables"]):
        table = state["tables"][tname]
        columns = sorted(table["columns"].values(), key=lambda c: (c.get("position", 0), c["name"]))
        constraints = sorted(table["constraints"].values(), key=lambda c: c["name"])
        indexes = sorted(table["indexes"].values(), key=lambda i: i["name"])
        triggers = sorted(table["triggers"].values(), key=lambda t: t["name"])
        tables_out[tname] = {
            "columns": [
                {
                    "name": col["name"],
                    "type": col["type"],
                    "not_null": bool(col.get("not_null", False)),
                    "position": index,
                }
                for index, col in enumerate(columns, start=1)
            ],
            "constraints": [
                {
                    "name": c["name"],
                    "kind": c["kind"],
                    "columns": list(c.get("columns", [])),
                    "expression": c.get("expression"),
                    "references": c.get("references"),
                }
                for c in constraints
            ],
            "indexes": [
                {
                    "name": i["name"],
                    "unique": bool(i.get("unique", False)),
                    "columns": list(i.get("columns", [])),
                    "where": i.get("where"),
                }
                for i in indexes
            ],
            "triggers": [
                {"name": t["name"], "table": t["table"]}
                for t in triggers
            ],
            "rls_enabled": bool(table.get("rls_enabled", False)),
        }
    functions_out: dict[str, Any] = {}
    for sig in sorted(state["functions"]):
        fn = state["functions"][sig]
        functions_out[sig] = {
            "name": fn["name"],
            "signature": fn["signature"],
            "security_definer": bool(fn.get("security_definer", False)),
            "search_path": fn.get("search_path"),
        }
    grants_out = []
    for (role, object_type, obj), privs in sorted(state["grants"].items(), key=lambda item: item[0]):
        if not privs:
            continue
        grants_out.append({
            "role": role,
            "object_type": object_type,
            "object": obj,
            "privileges": sorted(privs),
        })
    return {
        "schema_version": str(version) if version is not None else None,
        "tables": tables_out,
        "functions": functions_out,
        "grants": grants_out,
    }


def _extract_schema_version(payload: Mapping[str, Any]) -> str | None:
    for key in ("schema_version", "schema_revision", "migration_version", "version"):
        value = payload.get(key)
        if value is not None and isinstance(value, (str, int, float)) and not isinstance(value, bool):
            return str(value)
    metadata = payload.get("metadata")
    if isinstance(metadata, Mapping):
        return _extract_schema_version(metadata)
    return None


def _normalize_constraint_input(item: Mapping[str, Any], table_name: str,
                                default_schema: str = "public") -> dict[str, Any]:
    definition = item.get("definition") or item.get("def")
    kind_raw = item.get("kind") or item.get("type") or item.get("constraint_type")
    columns = item.get("columns") or item.get("column")
    expression = item.get("expression")
    references = item.get("references")
    if isinstance(columns, str):
        columns = _normalize_columns_list(columns)
    elif isinstance(columns, Sequence):
        columns = [_normalize_column_name(str(c)) for c in columns]
    else:
        columns = []
    kind_map = {
        "pk": "primary_key", "primary key": "primary_key", "primary_key": "primary_key", "p": "primary_key",
        "u": "unique", "unique": "unique", "uq": "unique",
        "c": "check", "check": "check",
        "f": "foreign_key", "fk": "foreign_key", "foreign key": "foreign_key", "foreign_key": "foreign_key",
    }
    kind = kind_map.get(str(kind_raw).strip().lower()) if kind_raw is not None else None
    if definition is not None:
        parsed = _constraint_from_definition(
            item.get("name") or "", str(definition), default_schema
        )
        if kind is None:
            kind = parsed["kind"]
        if not columns:
            columns = parsed["columns"]
        if expression is None:
            expression = parsed["expression"]
        if references is None:
            references = parsed["references"]
    if kind is None:
        kind = "check"
    if expression is not None:
        expression = _normalize_check_expression(str(expression))
    elif kind == "check" and definition is not None:
        parsed = _constraint_from_definition("", str(definition), default_schema)
        expression = parsed.get("expression")
    if references is not None:
        references = _normalize_references(str(references), default_schema)
    name = item.get("name")
    if not name:
        short = _table_short(table_name)
        if kind == "primary_key":
            name = f"{short}_pkey"
        elif kind == "unique":
            name = f"{short}_{'_'.join(columns) or 'unique'}_key"
        elif kind == "foreign_key":
            name = f"{short}_{'_'.join(columns) or 'fk'}_fkey"
        else:
            name = f"{short}_check"
    return {
        "name": str(name),
        "kind": kind,
        "columns": columns,
        "expression": expression if kind == "check" else None,
        "references": references if kind == "foreign_key" else None,
    }


def _parse_index_definition(definition: str, default_schema: str = "public") -> dict[str, Any] | None:
    m = re.match(
        rf"(?is)^CREATE\s+(?P<unique>UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?"
        rf"(?P<name>{_QIDENT})\s+ON\s+(?:ONLY\s+)?(?P<table>{_QNAME})\s*(?:USING\s+\w+\s*)?\(",
        definition.strip(),
    )
    if not m:
        return None
    open_idx = definition.find("(", m.end() - 1)
    close_idx = _find_matching_paren(definition, open_idx)
    if close_idx is None:
        return None
    columns = [_normalize_column_name(c) for c in _split_top_level(definition[open_idx + 1:close_idx])]
    tail = definition[close_idx + 1:].strip()
    where = None
    mwhere = re.search(r"(?is)\bWHERE\s+(.+)$", tail)
    if mwhere:
        where = _normalize_sql_fragment(mwhere.group(1))
    return {
        "name": _unquote_ident(m.group("name")),
        "table": _canonical_name(m.group("table"), default_schema),
        "unique": bool(m.group("unique")),
        "columns": columns,
        "where": where,
    }


def _load_objects_export(state: dict[str, Any], objects: Sequence[Mapping[str, Any]],
                         default_schema: str = "public") -> None:
    """Normalize an X2B-style read-only catalog objects list into state."""
    pending_columns: list[tuple[str, str, Mapping[str, Any]]] = []
    for raw in objects:
        if not isinstance(raw, Mapping):
            continue
        kind = str(raw.get("kind") or "").lower()
        name = str(raw.get("name") or "")
        definition = raw.get("definition")
        if isinstance(definition, str):
            try:
                definition = json.loads(definition)
            except json.JSONDecodeError:
                pass
        if kind == "relation":
            tname = _canonical_name(name, default_schema)
            relkind = definition.get("kind") if isinstance(definition, Mapping) else None
            if relkind in (None, "r", "p", "f"):
                _ensure_table(state, tname)
        elif kind == "column":
            if "." not in name:
                continue
            table_part, col_name = name.rsplit(".", 1)
            pending_columns.append((table_part, col_name, definition if isinstance(definition, Mapping) else {}))
        elif kind == "constraint":
            if "." not in name:
                continue
            table_part, cname = name.rsplit(".", 1)
            tname = _canonical_name(table_part, default_schema)
            table = _ensure_table(state, tname)
            if isinstance(definition, Mapping):
                constraint = _normalize_constraint_input({
                    "name": cname,
                    "definition": definition.get("definition", ""),
                }, tname, default_schema)
            else:
                constraint = _normalize_constraint_input({"name": cname, "definition": str(definition)}, tname, default_schema)
            _add_constraint(table, constraint)
        elif kind == "index":
            if isinstance(definition, Mapping):
                definition_text = definition.get("definition", "")
            else:
                definition_text = str(definition)
            parsed = _parse_index_definition(definition_text, default_schema)
            if parsed:
                table = _ensure_table(state, parsed["table"])
                table["indexes"][parsed["name"]] = {
                    "name": parsed["name"], "unique": parsed["unique"],
                    "columns": parsed["columns"], "where": parsed["where"],
                }
        elif kind == "function":
            if isinstance(definition, Mapping):
                function_text = definition.get("definition", "")
                fn = _parse_create_function(function_text, default_schema)
                if fn:
                    if definition.get("security_definer") is not None:
                        fn["security_definer"] = bool(definition["security_definer"])
                    state["functions"][fn["signature"]] = fn
                else:
                    base, sig, _ = _normalize_function_target(name, default_schema)
                    state["functions"][sig] = {
                        "name": base, "signature": sig,
                        "security_definer": bool(definition.get("security_definer", False)),
                        "search_path": None,
                    }
        elif kind == "trigger":
            if isinstance(definition, Mapping):
                trigger_text = definition.get("definition", "")
                parsed = _parse_create_trigger(trigger_text, default_schema)
                if parsed:
                    table = _ensure_table(state, parsed["table"])
                    table["triggers"][parsed["name"]] = parsed
                elif "." in name:
                    table_part, tname_part = name.rsplit(".", 1)
                    tname = _canonical_name(table_part, default_schema)
                    table = _ensure_table(state, tname)
                    table["triggers"][tname_part] = {"name": tname_part, "table": tname}
    for table_part, col_name, definition in pending_columns:
        tname = _canonical_name(table_part, default_schema)
        table = _ensure_table(state, tname)
        col_type = _normalize_type(str(definition.get("type", "text")))
        not_null = bool(definition.get("not_null", False))
        position = definition.get("position")
        table["columns"][col_name] = {
            "name": col_name, "type": col_type, "not_null": not_null,
            "position": int(position) if isinstance(position, int) and position > 0 else len(table["columns"]) + 1,
        }
    for table in state["tables"].values():
        _renumber_columns(table)
        for constraint in list(table["constraints"].values()):
            if constraint["kind"] == "primary_key":
                for col in constraint.get("columns", []):
                    if col in table["columns"]:
                        table["columns"][col]["not_null"] = True


def normalize_catalog(payload: Mapping[str, Any] | str | Path, *, schema: str = "public") -> dict[str, Any]:
    """Normalize exported/read-only PostgreSQL catalog JSON into one canonical shape."""
    raw = _load_json_input(payload, label="catalog")
    if not isinstance(raw, Mapping):
        raise ValueError("catalog snapshot must be a JSON object")
    state = _new_state(schema, _extract_schema_version(raw))
    if isinstance(raw.get("objects"), Sequence) and not isinstance(raw.get("objects"), (str, bytes)):
        _load_objects_export(state, raw["objects"], schema)

    tables_raw = raw.get("tables")
    if isinstance(tables_raw, Mapping):
        table_items = []
        for name, table_def in tables_raw.items():
            if isinstance(table_def, Mapping):
                item = {"name": name, **table_def}
            elif isinstance(table_def, list):
                item = {"name": name, "columns": table_def}
            else:
                continue
            table_items.append(item)
    elif isinstance(tables_raw, Sequence) and not isinstance(tables_raw, (str, bytes)):
        table_items = [item for item in tables_raw if isinstance(item, Mapping)]
    else:
        table_items = []

    for item in table_items:
        tname = _canonical_name(str(item.get("name", "")), schema)
        if not item.get("name"):
            continue
        table = _ensure_table(state, tname)
        columns_raw = item.get("columns")
        column_list: list[Mapping[str, Any]] = []
        if isinstance(columns_raw, Mapping):
            for cname, spec in columns_raw.items():
                if isinstance(spec, str):
                    column_list.append({"name": cname, "type": spec})
                elif isinstance(spec, Mapping):
                    column_list.append({"name": cname, **spec})
        elif isinstance(columns_raw, Sequence) and not isinstance(columns_raw, (str, bytes)):
            for col in columns_raw:
                if isinstance(col, Mapping):
                    column_list.append(col)
        for index, col in enumerate(column_list, start=1):
            cname = _normalize_column_name(str(col.get("name", "")))
            if not cname:
                continue
            raw_type = str(col.get("type") or col.get("data_type") or "text")
            inferred_not_null = bool(re.search(r"(?i)\bNOT\s+NULL\b", raw_type))
            cleaned_type = re.sub(r"(?i)\s+NOT\s+NULL\b", "", raw_type)
            if "not_null" in col:
                not_null = bool(col["not_null"])
            elif "nullable" in col:
                not_null = not bool(col["nullable"])
            else:
                not_null = inferred_not_null
            position = col.get("position")
            table["columns"][cname] = {
                "name": cname,
                "type": _normalize_type(cleaned_type),
                "not_null": not_null,
                "position": int(position) if isinstance(position, (int, float)) and position > 0 else index,
            }
        constraints_raw = item.get("constraints")
        constraint_items: list[Mapping[str, Any]] = []
        if isinstance(constraints_raw, Mapping):
            for cname, spec in constraints_raw.items():
                if isinstance(spec, Mapping):
                    constraint_items.append({"name": cname, **spec})
                elif isinstance(spec, str):
                    constraint_items.append({"name": cname, "definition": spec})
        elif isinstance(constraints_raw, Sequence) and not isinstance(constraints_raw, (str, bytes)):
            constraint_items = [c for c in constraints_raw if isinstance(c, Mapping)]
        for c in constraint_items:
            _add_constraint(table, _normalize_constraint_input(c, tname, schema))
        indexes_raw = item.get("indexes")
        index_items: list[Mapping[str, Any]] = []
        if isinstance(indexes_raw, Mapping):
            for iname, spec in indexes_raw.items():
                if isinstance(spec, Mapping):
                    index_items.append({"name": iname, "table": tname, **spec})
        elif isinstance(indexes_raw, Sequence) and not isinstance(indexes_raw, (str, bytes)):
            for index_item in indexes_raw:
                if isinstance(index_item, Mapping):
                    index_items.append({"table": tname, **index_item})
        for idx in index_items:
            parsed = _normalize_index_input(idx, tname, schema)
            if parsed:
                table["indexes"][parsed["name"]] = {
                    "name": parsed["name"], "unique": parsed["unique"],
                    "columns": parsed["columns"], "where": parsed["where"],
                }
        triggers_raw = item.get("triggers")
        trigger_items: list[Mapping[str, Any]] = []
        if isinstance(triggers_raw, Mapping):
            for tname_part, spec in triggers_raw.items():
                trigger_items.append({"name": tname_part, **(spec if isinstance(spec, Mapping) else {})})
        elif isinstance(triggers_raw, Sequence) and not isinstance(triggers_raw, (str, bytes)):
            trigger_items = [t for t in triggers_raw if isinstance(t, Mapping)]
        for trig in trigger_items:
            trig_name = _unquote_ident(str(trig.get("name", "")))
            if trig_name:
                table["triggers"][trig_name] = {"name": trig_name, "table": tname}
        if "rls_enabled" in item:
            table["rls_enabled"] = bool(item["rls_enabled"])
        elif "rls" in item:
            table["rls_enabled"] = bool(item["rls"])
        _renumber_columns(table)

    top_indexes = raw.get("indexes")
    if isinstance(top_indexes, Mapping):
        top_index_items = []
        for iname, spec in top_indexes.items():
            if isinstance(spec, Mapping):
                top_index_items.append({"name": iname, **spec})
    elif isinstance(top_indexes, Sequence) and not isinstance(top_indexes, (str, bytes)):
        top_index_items = [i for i in top_indexes if isinstance(i, Mapping)]
    else:
        top_index_items = []
    for idx in top_index_items:
        table_hint = _canonical_name(str(idx.get("table", "")), schema) if idx.get("table") else None
        parsed = _normalize_index_input(idx, table_hint or "", schema)
        if parsed:
            table = _ensure_table(state, parsed["table"])
            table["indexes"][parsed["name"]] = {
                "name": parsed["name"], "unique": parsed["unique"],
                "columns": parsed["columns"], "where": parsed["where"],
            }

    functions_raw = raw.get("functions")
    function_items: list[Mapping[str, Any]] = []
    if isinstance(functions_raw, Mapping):
        for fname, spec in functions_raw.items():
            if isinstance(spec, Mapping):
                function_items.append({"name": fname, **spec})
    elif isinstance(functions_raw, Sequence) and not isinstance(functions_raw, (str, bytes)):
        function_items = [f for f in functions_raw if isinstance(f, Mapping)]
    for fn in function_items:
        raw_name = str(fn.get("signature") or fn.get("name") or "")
        if not raw_name:
            continue
        base, sig, args = _normalize_function_target(raw_name, schema)
        if fn.get("args") is not None:
            args = _parse_arg_types(str(fn["args"])) if isinstance(fn["args"], str) else [
                _extract_arg_type(str(a)) for a in fn["args"]
            ]
            sig = f"{base}({','.join(a for a in args if a)})"
        search_path = fn.get("search_path")
        if isinstance(search_path, (list, tuple)):
            search_path = ", ".join(str(x) for x in search_path)
        security = fn.get("security_definer")
        if security is None:
            security = bool(fn.get("security definer", False))
        state["functions"][sig] = {
            "name": base,
            "signature": sig,
            "security_definer": bool(security),
            "search_path": _normalize_search_path(str(search_path)) if search_path is not None else None,
        }

    top_triggers = raw.get("triggers")
    if isinstance(top_triggers, Sequence) and not isinstance(top_triggers, (str, bytes)):
        for trig in top_triggers:
            if not isinstance(trig, Mapping):
                continue
            trig_name = _unquote_ident(str(trig.get("name", "")))
            table_name = trig.get("table")
            if trig_name and table_name:
                tname = _canonical_name(str(table_name), schema)
                table = _ensure_table(state, tname)
                table["triggers"][trig_name] = {"name": trig_name, "table": tname}

    grants_raw = raw.get("grants")
    grant_items: list[Mapping[str, Any]] = []
    if isinstance(grants_raw, Mapping):
        # Mapping keyed by role -> object -> privileges is not standardized; accept list or dict with entries.
        if isinstance(grants_raw.get("grants"), Sequence):
            grant_items = [g for g in grants_raw["grants"] if isinstance(g, Mapping)]
        else:
            for key, value in grants_raw.items():
                if isinstance(value, Mapping) and "role" in value:
                    grant_items.append({"role": key, **value})
    elif isinstance(grants_raw, Sequence) and not isinstance(grants_raw, (str, bytes)):
        grant_items = [g for g in grants_raw if isinstance(g, Mapping)]
    for item in grant_items:
        role = str(item.get("role", "")).strip()
        if role.upper() == "PUBLIC":
            role = "PUBLIC"
        else:
            role = _unquote_ident(role)
        object_type = str(item.get("object_type", "table")).lower()
        obj_raw = str(item.get("object") or item.get("object_name") or item.get("name") or "")
        if not role or not obj_raw:
            continue
        if object_type == "table":
            obj = _canonical_name(obj_raw, schema)
        elif object_type == "function":
            obj = _normalize_function_target(obj_raw, schema)[1]
        else:
            obj = obj_raw.strip()
        privs_raw = item.get("privileges", item.get("privilege", ""))
        if isinstance(privs_raw, str):
            privs = _expand_privileges(privs_raw, object_type)
        else:
            privs = set()
            for priv in privs_raw or []:
                privs |= _expand_privileges(str(priv), object_type)
        _add_grant(state, role, object_type, obj, privs, True)

    for table in state["tables"].values():
        _renumber_columns(table)
        for constraint in list(table["constraints"].values()):
            if constraint["kind"] == "primary_key":
                for col in constraint.get("columns", []):
                    if col in table["columns"]:
                        table["columns"][col]["not_null"] = True
    return _state_to_catalog(state)


def _normalize_index_input(item: Mapping[str, Any], table_hint: str,
                           default_schema: str = "public") -> dict[str, Any] | None:
    definition = item.get("definition")
    row = None
    if definition is not None:
        row = _parse_index_definition(str(definition), default_schema)
    name = item.get("name") or (row["name"] if row else None)
    if not name:
        return None
    table = item.get("table")
    if table:
        table_name = _canonical_name(str(table), default_schema)
    elif row:
        table_name = row["table"]
    elif table_hint:
        table_name = table_hint
    else:
        return None
    columns = item.get("columns")
    if columns is None and row:
        columns = row["columns"]
    elif isinstance(columns, str):
        columns = _normalize_columns_list(columns)
    elif isinstance(columns, Sequence):
        columns = [_normalize_column_name(str(c)) for c in columns]
    else:
        columns = []
    unique = item.get("unique")
    if unique is None and row:
        unique = row["unique"]
    where = item.get("where")
    if where is None and row:
        where = row["where"]
    if where is not None:
        where = _normalize_sql_fragment(str(where))
    return {
        "name": _unquote_ident(str(name)),
        "table": table_name,
        "unique": bool(unique),
        "columns": columns,
        "where": where,
    }


def catalog_counts(catalog: Mapping[str, Any]) -> dict[str, int]:
    tables = catalog.get("tables", {}) if isinstance(catalog, Mapping) else {}
    constraints = 0
    indexes = 0
    triggers = 0
    for table in tables.values():
        constraints += len(table.get("constraints", []))
        indexes += len(table.get("indexes", []))
        triggers += len(table.get("triggers", []))
    return {
        "table_count": len(tables),
        "constraint_count": constraints,
        "index_count": indexes,
        "function_count": len(catalog.get("functions", {})) if isinstance(catalog, Mapping) else 0,
        "trigger_count": triggers,
        "grant_count": len(catalog.get("grants", [])) if isinstance(catalog, Mapping) else 0,
    }


def catalog_fingerprint(catalog: Mapping[str, Any] | str | Path) -> str:
    """Deterministic SHA-256 fingerprint of the normalized logical catalog."""
    normalized = normalize_catalog(catalog)
    return sha256_text(canonical_json(normalized))


# ---------------------------------------------------------------------------
# Catalog comparison and critical checks
# ---------------------------------------------------------------------------


def _normalized_fp(catalog: Mapping[str, Any]) -> str:
    return sha256_text(canonical_json(catalog))


def _catalog_state(catalog: Mapping[str, Any] | None, status: str, source: str,
                   path: str | None) -> dict[str, Any]:
    if catalog is None:
        return {
            "status": status, "source": source, "path": path, "fingerprint": None,
            "schema_version": None, "table_count": 0, "constraint_count": 0,
            "index_count": 0, "function_count": 0, "trigger_count": 0, "grant_count": 0,
        }
    counts = catalog_counts(catalog)
    return {
        "status": status,
        "source": source,
        "path": path,
        "fingerprint": _normalized_fp(catalog),
        "schema_version": catalog.get("schema_version"),
        "table_count": counts["table_count"],
        "constraint_count": counts["constraint_count"],
        "index_count": counts["index_count"],
        "function_count": counts["function_count"],
        "trigger_count": counts["trigger_count"],
        "grant_count": counts["grant_count"],
    }


def compare_catalogs(expected: Mapping[str, Any] | str | Path,
                     observed: Mapping[str, Any] | str | Path,
                     profile: str | Mapping[str, Any] | None = None,
                     *, expected_label: str = "expected",
                     observed_label: str = "observed") -> list[dict[str, Any]]:
    """Compare two normalized catalogs; return deterministic violations."""
    exp = normalize_catalog(expected)
    obs = normalize_catalog(observed)
    rule_base = f"comparison.{expected_label}_vs_{observed_label}"
    exp_fp = _normalized_fp(exp)
    obs_fp = _normalized_fp(obs)
    evidence_prefix = f"expected_fp={exp_fp[:16]} observed_fp={obs_fp[:16]}"
    violations: list[dict[str, Any]] = []

    def add(code: str, severity: str, rule: str, message: str, detail: str = "") -> None:
        evidence = evidence_prefix + (f" {detail}" if detail else "")
        violations.append(_violation(
            code, severity, observed_label, f"{rule_base}.{rule}", message, evidence,
        ))

    profile_doc = None
    if profile is not None:
        profile_doc = get_profile(profile) if isinstance(profile, str) else dict(profile)

    if exp.get("schema_version") != obs.get("schema_version"):
        add(
            "CATALOG_SCHEMA_VERSION_MISMATCH", "CRITICAL", "schema_version",
            f"schema version mismatch: expected {exp.get('schema_version')!r}, observed {obs.get('schema_version')!r}",
            f"expected_version={exp.get('schema_version')!r} observed_version={obs.get('schema_version')!r}",
        )
    if profile_doc and profile_doc.get("catalog", {}).get("schema_version_required") and obs.get("schema_version") is None:
        add(
            "CATALOG_SCHEMA_VERSION_MISSING", "HIGH", "schema_version",
            "observed catalog has no schema version metadata",
        )

    exp_tables = exp["tables"]
    obs_tables = obs["tables"]
    for tname in sorted(set(exp_tables) | set(obs_tables)):
        if tname not in obs_tables:
            add("SCHEMA_DRIFT_TABLE_MISSING", "HIGH", "tables", f"table missing: {tname}")
            continue
        if tname not in exp_tables:
            add("SCHEMA_DRIFT_TABLE_UNEXPECTED", "HIGH", "tables", f"unexpected table: {tname}")
            continue
        et = exp_tables[tname]
        ot = obs_tables[tname]
        if bool(et.get("rls_enabled")) != bool(ot.get("rls_enabled")):
            add("SCHEMA_DRIFT_RLS_CHANGED", "HIGH", "rls",
                f"row level security differs on {tname}: expected {et.get('rls_enabled')}, observed {ot.get('rls_enabled')}")
        eco = {c["name"]: c for c in et["columns"]}
        oco = {c["name"]: c for c in ot["columns"]}
        for cname in sorted(set(eco) | set(oco)):
            if cname not in oco:
                add("SCHEMA_DRIFT_COLUMN_MISSING", "HIGH", "columns", f"column missing: {tname}.{cname}")
            elif cname not in eco:
                add("SCHEMA_DRIFT_COLUMN_UNEXPECTED", "HIGH", "columns", f"unexpected column: {tname}.{cname}")
            else:
                if eco[cname]["type"] != oco[cname]["type"]:
                    add("SCHEMA_DRIFT_COLUMN_TYPE", "HIGH", "columns",
                        f"column type differs on {tname}.{cname}: expected {eco[cname]['type']}, observed {oco[cname]['type']}")
                if bool(eco[cname]["not_null"]) != bool(oco[cname]["not_null"]):
                    add("SCHEMA_DRIFT_COLUMN_NULLABILITY", "HIGH", "columns",
                        f"column nullability differs on {tname}.{cname}: expected not_null={eco[cname]['not_null']}, observed not_null={oco[cname]['not_null']}")
        econs = {c["name"]: c for c in et["constraints"]}
        ocons = {c["name"]: c for c in ot["constraints"]}
        for cname in sorted(set(econs) | set(ocons)):
            if cname not in ocons:
                add("SCHEMA_DRIFT_CONSTRAINT_MISSING", "HIGH", "constraints", f"constraint missing: {tname}.{cname}")
            elif cname not in econs:
                add("SCHEMA_DRIFT_CONSTRAINT_UNEXPECTED", "HIGH", "constraints", f"unexpected constraint: {tname}.{cname}")
            elif econs[cname] != ocons[cname]:
                add("SCHEMA_DRIFT_CONSTRAINT_CHANGED", "HIGH", "constraints",
                    f"constraint differs: {tname}.{cname}")
        eidx = {i["name"]: i for i in et["indexes"]}
        oidx = {i["name"]: i for i in ot["indexes"]}
        for iname in sorted(set(eidx) | set(oidx)):
            if iname not in oidx:
                add("SCHEMA_DRIFT_INDEX_MISSING", "HIGH", "indexes", f"index missing: {tname}.{iname}")
            elif iname not in eidx:
                add("SCHEMA_DRIFT_INDEX_UNEXPECTED", "HIGH", "indexes", f"unexpected index: {tname}.{iname}")
            elif eidx[iname] != oidx[iname]:
                add("SCHEMA_DRIFT_INDEX_CHANGED", "HIGH", "indexes", f"index differs: {tname}.{iname}")
        etrig = {t["name"] for t in et["triggers"]}
        otrig = {t["name"] for t in ot["triggers"]}
        for tname_part in sorted(etrig | otrig):
            if tname_part not in otrig:
                add("SCHEMA_DRIFT_TRIGGER_MISSING", "HIGH", "triggers", f"trigger missing: {tname}.{tname_part}")
            elif tname_part not in etrig:
                add("SCHEMA_DRIFT_TRIGGER_UNEXPECTED", "HIGH", "triggers", f"unexpected trigger: {tname}.{tname_part}")

    efuncs = exp["functions"]
    ofuncs = obs["functions"]
    for sig in sorted(set(efuncs) | set(ofuncs)):
        if sig not in ofuncs:
            add("SCHEMA_DRIFT_FUNCTION_MISSING", "HIGH", "functions", f"function missing: {sig}")
        elif sig not in efuncs:
            add("SCHEMA_DRIFT_FUNCTION_UNEXPECTED", "HIGH", "functions", f"unexpected function: {sig}")
        elif efuncs[sig] != ofuncs[sig]:
            add("SCHEMA_DRIFT_FUNCTION_CHANGED", "HIGH", "functions", f"function differs: {sig}")

    def grant_map(catalog: Mapping[str, Any]) -> dict[tuple[str, str, str], set[str]]:
        out: dict[tuple[str, str, str], set[str]] = {}
        for grant in catalog.get("grants", []):
            out[(grant["role"], grant["object_type"], grant["object"])] = set(grant["privileges"])
        return out

    eg = grant_map(exp)
    og = grant_map(obs)
    for key in sorted(set(eg) | set(og)):
        desc = f"{key[0]} on {key[1]}:{key[2]}"
        if key not in og:
            add("SCHEMA_DRIFT_GRANT_MISSING", "HIGH", "grants", f"grant missing: {desc}")
        elif key not in eg:
            add("SCHEMA_DRIFT_GRANT_UNEXPECTED", "HIGH", "grants", f"unexpected grant: {desc}")
        elif eg[key] != og[key]:
            missing_privs = sorted(eg[key] - og[key])
            extra_privs = sorted(og[key] - eg[key])
            if missing_privs:
                add("SCHEMA_DRIFT_GRANT_MISSING", "HIGH", "grants",
                    f"grant privileges missing: {desc}: {','.join(missing_privs)}")
            if extra_privs:
                add("SCHEMA_DRIFT_GRANT_EXCESSIVE", "HIGH", "grants",
                    f"grant privileges excessive: {desc}: {','.join(extra_privs)}")

    if profile_doc is not None:
        violations.extend(run_critical_checks(
            obs, profile_doc, source_label=observed_label, source_path=observed_label,
            rule_prefix=f"{rule_base}.checks",
        ))
    return _normalize_violations(violations)


def _critical_targets(profile_doc: Mapping[str, Any]) -> set[str]:
    checks = profile_doc.get("checks", {})
    targets: set[str] = set()

    def add_table(name: str) -> str:
        canonical = _canonical_name(str(name))
        return canonical

    for item in checks.get("protected_objects", []):
        obj = str(item.get("object", ""))
        object_type = str(item.get("object_type", "")).lower()
        if object_type in ("table", "schema", "type"):
            obj = _canonical_name(obj) if object_type == "table" else obj.lower()
        targets.add(f"{object_type}:{obj}")
    for rule in checks.get("critical_constraints", []):
        table = add_table(rule.get("table", ""))
        targets.add(f"constraint:{table}.{rule.get('name')}")
    for rule in checks.get("critical_indexes", []):
        table = add_table(rule.get("table", ""))
        targets.add(f"index:{table}.{rule.get('name')}")
    for rule in checks.get("critical_triggers", []):
        table = add_table(rule.get("table", ""))
        targets.add(f"trigger:{table}.{rule.get('name')}")
    for rule in checks.get("critical_functions", []):
        name = str(rule.get("name", ""))
        canonical = _canonical_name(name)
        targets.add(f"function:{canonical}")
        if rule.get("signature"):
            targets.add(f"function:{_normalize_function_target(str(rule['signature']))[1]}")
    for rule in checks.get("required_columns", []):
        table = add_table(rule.get("table", ""))
        targets.add(f"column:{table}.{rule.get('column')}")
    for table in checks.get("required_rls_tables", []):
        targets.add(f"table:{add_table(str(table))}")
    return targets


def run_critical_checks(catalog: Mapping[str, Any] | str | Path,
                        profile: str | Mapping[str, Any] = "financial-postgres",
                        *, source_label: str = "expected",
                        source_path: str | None = None,
                        rule_prefix: str = "checks") -> list[dict[str, Any]]:
    cat = normalize_catalog(catalog)
    profile_doc = get_profile(profile) if isinstance(profile, str) else profile
    checks = profile_doc.get("checks", {})
    fp = _normalized_fp(cat)
    path = source_path or source_label
    base_evidence = f"source={source_label} fingerprint={fp[:16]}"
    violations: list[dict[str, Any]] = []

    def add(code: str, severity: str, rule: str, message: str, detail: str = "") -> None:
        evidence = base_evidence + (f" {detail}" if detail else "")
        violations.append(_violation(code, severity, path, f"{rule_prefix}.{rule}", message, evidence))

    tables = cat["tables"]

    for rule in checks.get("critical_constraints", []):
        tname = _canonical_name(str(rule.get("table", "")))
        cname = str(rule.get("name", ""))
        severity = str(rule.get("severity", "CRITICAL"))
        table = tables.get(tname)
        if table is None:
            add("CRITICAL_CONSTRAINT_MISSING", severity, "critical_constraints",
                f"missing table {tname} for critical constraint {cname}", f"table={tname} constraint={cname}")
            continue
        constraint = next((c for c in table["constraints"] if c["name"] == cname), None)
        if constraint is None:
            add("CRITICAL_CONSTRAINT_MISSING", severity, "critical_constraints",
                f"missing critical constraint {tname}.{cname}", f"table={tname} constraint={cname}")
            continue
        mismatch = []
        if rule.get("kind") and constraint["kind"] != rule["kind"]:
            mismatch.append(f"kind expected={rule['kind']} actual={constraint['kind']}")
        if rule.get("columns") is not None and list(rule["columns"]) != list(constraint["columns"]):
            mismatch.append(f"columns expected={rule['columns']} actual={constraint['columns']}")
        if rule.get("expression") is not None:
            expected_expr = _normalize_sql_fragment(str(rule["expression"]))
            if constraint.get("expression") != expected_expr:
                mismatch.append(f"expression expected={expected_expr!r} actual={constraint.get('expression')!r}")
        if mismatch:
            add("CRITICAL_CONSTRAINT_MISMATCH", severity, "critical_constraints",
                f"critical constraint differs {tname}.{cname}: {'; '.join(mismatch)}",
                f"table={tname} constraint={cname}")

    for rule in checks.get("critical_indexes", []):
        tname = _canonical_name(str(rule.get("table", "")))
        iname = str(rule.get("name", ""))
        severity = str(rule.get("severity", "CRITICAL"))
        table = tables.get(tname)
        index = next((i for i in table["indexes"] if i["name"] == iname), None) if table else None
        if index is None:
            add("CRITICAL_INDEX_MISSING", severity, "critical_indexes",
                f"missing critical index {tname}.{iname}", f"table={tname} index={iname}")
            continue
        mismatch = []
        if rule.get("unique") is not None and bool(index["unique"]) != bool(rule["unique"]):
            mismatch.append(f"unique expected={rule['unique']} actual={index['unique']}")
        if rule.get("columns") is not None and list(rule["columns"]) != list(index["columns"]):
            mismatch.append(f"columns expected={rule['columns']} actual={index['columns']}")
        if mismatch:
            add("CRITICAL_INDEX_MISMATCH", severity, "critical_indexes",
                f"critical index differs {tname}.{iname}: {'; '.join(mismatch)}",
                f"table={tname} index={iname}")

    for rule in checks.get("critical_functions", []):
        severity = str(rule.get("severity", "CRITICAL"))
        expected_sig = None
        if rule.get("signature"):
            expected_sig = _normalize_function_target(str(rule["signature"]))[1]
        canonical_name = _canonical_name(str(rule.get("name", "")))
        candidates = []
        if expected_sig and expected_sig in cat["functions"]:
            candidates = [cat["functions"][expected_sig]]
        else:
            candidates = [
                fn for sig, fn in sorted(cat["functions"].items())
                if fn["name"] == canonical_name or sig == canonical_name or sig.startswith(canonical_name + "(")
            ]
        if not candidates:
            add("CRITICAL_FUNCTION_MISSING", severity, "critical_functions",
                f"missing critical function {expected_sig or canonical_name}",
                f"function={expected_sig or canonical_name}")
            continue
        fn = candidates[0]
        if rule.get("security_definer") is not None and bool(fn.get("security_definer")) != bool(rule["security_definer"]):
            add("CRITICAL_FUNCTION_INSECURE", severity, "critical_functions",
                f"critical function {fn['signature']} security_definer expected {rule['security_definer']} actual {fn.get('security_definer')}",
                f"function={fn['signature']}")
        if rule.get("search_path") is not None:
            expected_path = _normalize_search_path(str(rule["search_path"]))
            if fn.get("search_path") != expected_path:
                add("CRITICAL_FUNCTION_INSECURE", severity, "critical_functions",
                    f"critical function {fn['signature']} search_path expected {expected_path!r} actual {fn.get('search_path')!r}",
                    f"function={fn['signature']}")

    for rule in checks.get("critical_triggers", []):
        tname = _canonical_name(str(rule.get("table", "")))
        trname = str(rule.get("name", ""))
        severity = str(rule.get("severity", "CRITICAL"))
        table = tables.get(tname)
        trigger = next((t for t in table["triggers"] if t["name"] == trname), None) if table else None
        if trigger is None:
            add("CRITICAL_TRIGGER_MISSING", severity, "critical_triggers",
                f"missing critical trigger {tname}.{trname}", f"table={tname} trigger={trname}")

    for rule in checks.get("required_columns", []):
        tname = _canonical_name(str(rule.get("table", "")))
        cname = _normalize_column_name(str(rule.get("column", "")))
        severity = str(rule.get("severity", "HIGH"))
        table = tables.get(tname)
        column = next((c for c in table["columns"] if c["name"] == cname), None) if table else None
        if column is None:
            add("CRITICAL_COLUMN_MISSING", severity, "required_columns",
                f"missing required column {tname}.{cname}", f"table={tname} column={cname}")
            continue
        if rule.get("not_null") is True and not column["not_null"]:
            add("CRITICAL_COLUMN_NOT_NULL", severity, "required_columns",
                f"required column {tname}.{cname} is nullable", f"table={tname} column={cname}")
        if rule.get("type") is not None:
            expected_type = _normalize_type(str(rule["type"]))
            if column["type"] != expected_type:
                add("CRITICAL_COLUMN_TYPE_MISMATCH", severity, "required_columns",
                    f"required column {tname}.{cname} type expected {expected_type} actual {column['type']}",
                    f"table={tname} column={cname}")

    grants = {(g["role"], g["object_type"], g["object"]): set(g["privileges"]) for g in cat["grants"]}

    def grant_target(rule: Mapping[str, Any]) -> tuple[str, str, str]:
        object_type = str(rule.get("object_type", "table")).lower()
        raw_obj = str(rule.get("object", ""))
        if object_type == "function":
            obj = _normalize_function_target(raw_obj)[1]
        elif object_type == "table":
            obj = _canonical_name(raw_obj)
        else:
            obj = raw_obj
        role = "PUBLIC" if str(rule.get("role", "")).upper() == "PUBLIC" else _unquote_ident(str(rule.get("role", "")))
        return role, object_type, obj

    for rule in checks.get("required_grants", []):
        role, object_type, obj = grant_target(rule)
        severity = str(rule.get("severity", "CRITICAL"))
        expected_privs = {str(p).upper() for p in rule.get("privileges", [])}
        actual = grants.get((role, object_type, obj), set())
        missing = sorted(expected_privs - actual)
        if missing:
            add("CRITICAL_GRANT_MISSING", severity, "required_grants",
                f"required grant missing for {role} on {object_type}:{obj}: {','.join(missing)}",
                f"role={role} object={object_type}:{obj}")

    for rule in checks.get("forbidden_grants", []):
        role, object_type, obj = grant_target(rule)
        severity = str(rule.get("severity", "CRITICAL"))
        forbidden = {str(p).upper() for p in rule.get("privileges", [])}
        actual = grants.get((role, object_type, obj), set())
        offending = sorted(actual & forbidden)
        if offending:
            add("CRITICAL_GRANT_FORBIDDEN", severity, "forbidden_grants",
                f"forbidden grant for {role} on {object_type}:{obj}: {','.join(offending)}",
                f"role={role} object={object_type}:{obj} privileges={','.join(offending)}")

    for rule in checks.get("required_rls_tables", []):
        tname = _canonical_name(str(rule))
        table = tables.get(tname)
        if table is None or not table.get("rls_enabled"):
            add("MISSING_ROW_LEVEL_SECURITY", "HIGH", "required_rls_tables",
                f"row level security is not enabled on {tname}", f"table={tname}")

    for rule in checks.get("require_primary_key", []):
        tname = _canonical_name(str(rule.get("table", "")))
        severity = str(rule.get("severity", "HIGH"))
        table = tables.get(tname)
        if table is None or not any(c["kind"] == "primary_key" for c in table["constraints"]):
            add("MISSING_PRIMARY_KEY", severity, "require_primary_key",
                f"missing primary key on {tname}", f"table={tname}")

    for rule in checks.get("require_not_null", []):
        tname = _canonical_name(str(rule.get("table", "")))
        cname = _normalize_column_name(str(rule.get("column", "")))
        severity = str(rule.get("severity", "HIGH"))
        table = tables.get(tname)
        column = next((c for c in table["columns"] if c["name"] == cname), None) if table else None
        if column is None or not column["not_null"]:
            add("MISSING_NOT_NULL", severity, "require_not_null",
                f"column {tname}.{cname} must be NOT NULL", f"table={tname} column={cname}")

    for rule in checks.get("require_unique", []):
        tname = _canonical_name(str(rule.get("table", "")))
        columns = _normalize_columns_list(rule.get("columns", []))
        severity = str(rule.get("severity", "HIGH"))
        table = tables.get(tname)
        found = False
        if table:
            found = any(c["kind"] == "unique" and list(c["columns"]) == columns for c in table["constraints"])
            found = found or any(i["unique"] and list(i["columns"]) == columns for i in table["indexes"])
        if not found:
            add("MISSING_UNIQUE_CONSTRAINT", severity, "require_unique",
                f"missing unique constraint/index on {tname} ({','.join(columns)})",
                f"table={tname} columns={','.join(columns)}")

    for rule in checks.get("require_check", []):
        tname = _canonical_name(str(rule.get("table", "")))
        columns = _normalize_columns_list(rule.get("columns", []))
        severity = str(rule.get("severity", "HIGH"))
        table = tables.get(tname)
        found = False
        if table:
            for constraint in table["constraints"]:
                if constraint["kind"] != "check":
                    continue
                if not columns:
                    found = True
                    break
                expr = constraint.get("expression") or ""
                if all(re.search(rf"(?i)\b{re.escape(col)}\b", expr) for col in columns):
                    found = True
                    break
        if not found:
            add("MISSING_CHECK_CONSTRAINT", severity, "require_check",
                f"missing check constraint on {tname}" + (f" for {','.join(columns)}" if columns else ""),
                f"table={tname} columns={','.join(columns)}")

    for rule in checks.get("require_foreign_key", []):
        tname = _canonical_name(str(rule.get("table", "")))
        column = _normalize_column_name(str(rule.get("column", "")))
        severity = str(rule.get("severity", "HIGH"))
        table = tables.get(tname)
        found = False
        if table:
            for constraint in table["constraints"]:
                if constraint["kind"] == "foreign_key" and column in constraint["columns"]:
                    found = True
                    break
        if not found:
            add("MISSING_FOREIGN_KEY", severity, "require_foreign_key",
                f"missing foreign key on {tname}.{column}", f"table={tname} column={column}")

    return _normalize_violations(violations)


# ---------------------------------------------------------------------------
# Migration discovery, manifests, approvals and static replay
# ---------------------------------------------------------------------------


@dataclass
class MigrationFile:
    version: int
    name: str
    path: Path
    source_path: str
    content: str
    revision_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def content_bytes(self) -> bytes:
        return self.content.encode("utf-8")

    def content_sha256(self) -> str:
        return sha256_bytes(self.content_bytes())

    def source_blob_sha(self) -> str:
        return git_blob_sha(self.content_bytes())


@dataclass
class MigrationDiscovery:
    root: Path
    migrations: list[MigrationFile]
    violations: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "root": str(self.root),
            "migrations": [
                {
                    "version": m.version, "revision_id": m.revision_id,
                    "name": m.name, "source_path": m.source_path,
                    "content_sha256": m.content_sha256(),
                    "source_sha": m.source_blob_sha(),
                }
                for m in self.migrations
            ],
            "violations": list(self.violations),
        }


@dataclass
class MigrationManifest:
    path: Path | None
    migrations: list[MigrationFile]
    metadata: dict[str, Any] = field(default_factory=dict)
    violations: list[dict[str, Any]] = field(default_factory=list)
    target_revision: str | None = None
    schema_version: str | None = None
    base_revision: str | None = None


def _is_rollback_file(name: str) -> bool:
    lower = name.lower()
    return lower.endswith(".rollback.sql") or ".rollback." in lower or lower in ("rollback.sql", "down.sql")


def _display_source_path(path: Path, repo_root: Path | None, base_dir: Path | None = None) -> str:
    resolved = path.resolve()
    for base in (repo_root, base_dir):
        if base is not None:
            try:
                return resolved.relative_to(Path(base).resolve()).as_posix()
            except ValueError:
                continue
    if not path.is_absolute():
        return path.as_posix()
    return path.name


def discover_migrations(directory: Path | str, *, pattern: str | None = None,
                        include_rollbacks: bool = False, revision_zero_pad: int = 4,
                        repo_root: Path | str | None = None) -> MigrationDiscovery:
    root = Path(directory)
    repo_path = Path(repo_root) if repo_root is not None else None
    if not root.exists() or not root.is_dir():
        return MigrationDiscovery(
            root=root, migrations=[],
            violations=[_violation(
                "MIGRATION_DIR_MISSING", "CRITICAL", str(directory),
                "migration_rules.discovery", f"migration directory not found: {directory}",
            )],
        )
    regex = re.compile(pattern or _BUILTIN_PROFILES["generic-postgres"]["migration_rules"]["filename_pattern"])
    migrations: list[MigrationFile] = []
    violations: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*.sql"), key=lambda p: p.as_posix()):
        if not path.is_file():
            continue
        source_path = _display_source_path(path, repo_path, root.parent)
        if not include_rollbacks and _is_rollback_file(path.name):
            continue
        match = regex.fullmatch(path.name)
        if not match:
            violations.append(_violation(
                "MIGRATION_FILENAME_UNRECOGNIZED", "HIGH", source_path,
                "migration_rules.filename_pattern",
                f"SQL file does not match migration filename pattern: {path.name}",
            ))
            continue
        groups = match.groupdict()
        try:
            version = int(groups.get("version") or "")
        except (TypeError, ValueError):
            violations.append(_violation(
                "MIGRATION_VERSION_INVALID", "HIGH", source_path,
                "migration_rules.version", f"invalid migration version in {path.name}",
            ))
            continue
        if version <= 0:
            violations.append(_violation(
                "MIGRATION_VERSION_INVALID", "HIGH", source_path,
                "migration_rules.version", f"migration version must be positive: {path.name}",
                migration_version=None,
            ))
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            violations.append(_violation(
                "MIGRATION_READ_ERROR", "CRITICAL", source_path,
                "migration_rules.read", f"cannot read migration: {type(exc).__name__}",
            ))
            continue
        name = groups.get("name") or path.stem
        revision_id = f"{version:0{revision_zero_pad}d}"
        migrations.append(MigrationFile(
            version=version, name=name, path=path, source_path=source_path,
            content=content, revision_id=revision_id, metadata={},
        ))
    migrations.sort(key=lambda m: (m.version, m.name, m.path.name))
    return MigrationDiscovery(root=root, migrations=migrations, violations=violations)


def load_migration_manifest(manifest_path: Path | str, *,
                            repo_root: Path | str | None = None) -> MigrationManifest:
    path = Path(manifest_path)
    repo_path = Path(repo_root) if repo_root is not None else None
    violations: list[dict[str, Any]] = []
    if not path.is_file():
        return MigrationManifest(
            path=path, migrations=[],
            violations=[_violation(
                "MIGRATION_MANIFEST_MISSING", "CRITICAL", _display_source_path(path, repo_path),
                "migration_rules.manifest", f"migration manifest not found: {path}",
            )],
        )
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return MigrationManifest(
            path=path, migrations=[],
            violations=[_violation(
                "MIGRATION_MANIFEST_INVALID", "CRITICAL", _display_source_path(path, repo_path),
                "migration_rules.manifest", f"cannot parse migration manifest: {type(exc).__name__}",
            )],
        )
    if not isinstance(document, Mapping):
        return MigrationManifest(
            path=path, migrations=[],
            violations=[_violation(
                "MIGRATION_MANIFEST_INVALID", "CRITICAL", _display_source_path(path, repo_path),
                "migration_rules.manifest", "migration manifest must be a JSON object",
            )],
        )
    if document.get("schema") != MIGRATION_MANIFEST_SCHEMA:
        violations.append(_violation(
            "MIGRATION_MANIFEST_SCHEMA_INVALID", "HIGH", _display_source_path(path, repo_path),
            "migration_rules.manifest", f"unexpected migration manifest schema: {document.get('schema')!r}",
        ))
    entries = document.get("migrations")
    if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes)):
        violations.append(_violation(
            "MIGRATION_MANIFEST_INVALID", "CRITICAL", _display_source_path(path, repo_path),
            "migration_rules.manifest", "migration manifest requires a migrations list",
        ))
        entries = []
    migrations: list[MigrationFile] = []
    base_dir = path.parent
    for index, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            violations.append(_violation(
                "MIGRATION_MANIFEST_INVALID", "CRITICAL", _display_source_path(path, repo_path),
                "migration_rules.manifest", f"manifest migration entry {index} must be an object",
            ))
            continue
        raw_path = entry.get("path")
        version = entry.get("version")
        if not isinstance(raw_path, str) or not raw_path or isinstance(version, bool) or not isinstance(version, int) or version <= 0:
            violations.append(_violation(
                "MIGRATION_MANIFEST_INVALID", "CRITICAL", str(raw_path or path),
                "migration_rules.manifest", f"manifest migration entry {index} requires positive integer version and path",
            ))
            continue
        full_path = Path(raw_path)
        if not full_path.is_absolute():
            full_path = base_dir / full_path
        source_path = str(entry.get("source_path") or raw_path)
        if not full_path.is_file():
            violations.append(_violation(
                "MIGRATION_FILE_MISSING", "CRITICAL", source_path,
                "migration_rules.manifest", f"manifest migration file not found: {raw_path}",
                migration_version=version,
            ))
            continue
        raw_bytes = full_path.read_bytes()
        try:
            content = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            violations.append(_violation(
                "MIGRATION_READ_ERROR", "CRITICAL", source_path,
                "migration_rules.read", f"migration is not UTF-8: {raw_path}",
                migration_version=version,
            ))
            continue
        actual_hash = sha256_bytes(raw_bytes)
        expected_hash = entry.get("sha256") or entry.get("content_sha256")
        if expected_hash is not None and str(expected_hash) != actual_hash:
            violations.append(_violation(
                "MIGRATION_CONTENT_HASH_MISMATCH", "CRITICAL", source_path,
                "migration_rules.manifest", f"migration content hash differs: {raw_path}",
                f"expected={expected_hash} actual={actual_hash}", version,
            ))
        revision_id = str(entry.get("revision_id") or entry.get("schema_revision_id") or f"{version:04d}")
        name = str(entry.get("name") or full_path.stem)
        metadata = dict(entry)
        migrations.append(MigrationFile(
            version=version, name=name, path=full_path, source_path=source_path,
            content=content, revision_id=revision_id, metadata=metadata,
        ))
    metadata_doc = {k: v for k, v in document.items() if k != "migrations"}
    target_revision = document.get("target_revision") or document.get("revision_id")
    schema_version = document.get("schema_version") or document.get("target_schema_version")
    base_revision = document.get("base_revision")
    return MigrationManifest(
        path=path, migrations=migrations, metadata=metadata_doc,
        violations=violations,
        target_revision=str(target_revision) if target_revision is not None else None,
        schema_version=str(schema_version) if schema_version is not None else None,
        base_revision=str(base_revision) if base_revision is not None else None,
    )


def load_approvals(source: Any) -> list[dict[str, Any]]:
    if source is None:
        return []
    if isinstance(source, (str, Path)):
        data = json.loads(Path(source).read_text(encoding="utf-8"))
    elif isinstance(source, Mapping):
        data = copy.deepcopy(dict(source))
    elif isinstance(source, Sequence) and not isinstance(source, (str, bytes)):
        data = list(source)
    else:
        raise ValueError("approvals must be a JSON path, list or object")
    if isinstance(data, Mapping):
        if "approvals" in data:
            entries = data["approvals"]
        elif "schema" in data and data.get("schema") == APPROVALS_SCHEMA:
            entries = []
        else:
            entries = [data]
    elif isinstance(data, list):
        entries = data
    else:
        raise ValueError("approvals JSON must contain a list")
    if not isinstance(entries, list) or any(not isinstance(e, Mapping) for e in entries):
        raise ValueError("approvals must be a list of objects")
    return [dict(e) for e in entries]


def _validate_sequence(migrations: Sequence[MigrationFile], profile_doc: Mapping[str, Any],
                       sequence_path: str, *, base_version: int | None = None
                       ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rules = profile_doc["migration_rules"]
    violations: list[dict[str, Any]] = []
    versions = [m.version for m in migrations]
    counts: dict[int, int] = {}
    for v in versions:
        counts[v] = counts.get(v, 0) + 1
    duplicate_versions = sorted(v for v, c in counts.items() if c > 1)
    if rules.get("require_unique_versions", True):
        seen_dup_reported: set[int] = set()
        for m in migrations:
            if m.version in duplicate_versions and m.version not in seen_dup_reported:
                seen_dup_reported.add(m.version)
                same = [x.source_path for x in migrations if x.version == m.version]
                violations.append(_violation(
                    "MIGRATION_DUPLICATE_VERSION", "CRITICAL", m.source_path,
                    "migration_rules.require_unique_versions",
                    f"duplicate migration version {m.version}: {', '.join(same)}",
                    f"files={','.join(same)}", migration_version=m.version,
                ))
    out_of_order: list[int] = []
    if rules.get("require_forward_order", True):
        previous_max = 0
        for m in migrations:
            if m.version < previous_max:
                out_of_order.append(m.version)
                violations.append(_violation(
                    "MIGRATION_OUT_OF_ORDER", "CRITICAL", m.source_path,
                    "migration_rules.require_forward_order",
                    f"migration version {m.version} is out of order after version {previous_max}",
                    f"versions={versions}", migration_version=m.version,
                ))
            previous_max = max(previous_max, m.version)
    gaps: list[int] = []
    if rules.get("require_contiguous_from_one", True) and versions:
        max_version = max(versions)
        if base_version is not None:
            gaps = sorted(set(range(base_version + 1, max_version + 1)) - set(versions))
        else:
            gaps = sorted(set(range(1, max_version + 1)) - set(versions))
        if gaps:
            violations.append(_violation(
                "MIGRATION_VERSION_GAP", "CRITICAL", sequence_path,
                "migration_rules.require_contiguous_from_one",
                f"migration version gaps: {', '.join(str(g) for g in gaps)}",
                f"gaps={','.join(str(g) for g in gaps)}",
            ))
    return violations, {
        "contiguous": not gaps,
        "duplicates": duplicate_versions,
        "gaps": gaps,
        "out_of_order": sorted(set(out_of_order)),
    }


def _normalize_affected(values: Any) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        values = [values]
    result = [str(v) for v in values if str(v).strip()]
    return result


def _migration_affected(migration: MigrationFile, metadata_key: str,
                        fallback: Sequence[str] | None) -> list[str]:
    meta = migration.metadata or {}
    candidates: list[str] = []
    aliases = {
        "affected_api_contracts": (
            "affected_api_contracts", "affected_api_contract", "api_contracts",
            "affected_contracts", "contracts",
        ),
        "affected_tasks": ("affected_tasks", "affected_task", "tasks", "task_ids", "affected_task_ids"),
        "affected_agents": ("affected_agents", "affected_agent", "agents", "agent_ids", "affected_agent_ids"),
    }[metadata_key]
    for key in aliases:
        if meta.get(key):
            candidates.extend(_normalize_affected(meta[key]))
    if candidates:
        return _dedup_strings(candidates)
    fallback_list = _normalize_affected(fallback)
    return _dedup_strings(fallback_list) or ["UNRESOLVED"]


def _approval_field(approval: Mapping[str, Any], names: Sequence[str]) -> str | None:
    for name in names:
        value = approval.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _approval_matches(approval: Mapping[str, Any], finding: Mapping[str, Any],
                      migration: MigrationFile) -> bool:
    scope_fields = 0
    if approval.get("path") is not None:
        scope_fields += 1
        approved_path = str(approval.get("path"))
        candidates = {
            migration.source_path, str(migration.path), migration.path.name,
            Path(migration.source_path).name,
        }
        if approved_path not in candidates and Path(approved_path).name != Path(migration.source_path).name:
            return False
    if approval.get("migration_version") is not None:
        scope_fields += 1
        try:
            if int(approval.get("migration_version")) != migration.version:
                return False
        except (TypeError, ValueError):
            return False
    if approval.get("migration_name") is not None:
        scope_fields += 1
        if str(approval.get("migration_name")) != migration.name:
            return False
    if scope_fields == 0:
        return False
    if approval.get("statement_sha256") is not None:
        if str(approval.get("statement_sha256")) != finding["statement_sha256"]:
            return False
    if approval.get("codes") is not None:
        codes = approval.get("codes")
        if isinstance(codes, str):
            codes = [codes]
        normalized = {str(c).lower() for c in codes or []}
        if finding["code"].lower() not in normalized and finding["category"].lower() not in normalized:
            return False
    if approval.get("object") is not None:
        if str(approval.get("object")) not in (finding["object"], *finding.get("targets", [])):
            return False
    return True


def _match_approval(finding: Mapping[str, Any], migration: MigrationFile,
                    approvals: Sequence[Mapping[str, Any]],
                    invalid_approvals: list[str],
                    profile_doc: Mapping[str, Any]) -> dict[str, str] | None:
    required = profile_doc["migration_rules"]["destructive_change"].get(
        "approval_required_fields", ["approved_by", "approval_ref", "reason"]
    )
    field_aliases = {
        "approved_by": ("approved_by", "approver", "owner"),
        "approval_ref": ("approval_ref", "change_ref", "ticket", "reference"),
        "reason": ("reason", "justification", "summary"),
    }
    for index, approval in enumerate(approvals):
        if not _approval_matches(approval, finding, migration):
            continue
        values: dict[str, str] = {}
        missing: list[str] = []
        for field in required:
            names = field_aliases.get(field, (field,))
            value = _approval_field(approval, names)
            if value is None:
                missing.append(field)
            else:
                values[field] = value
        ref = _approval_field(approval, field_aliases["approval_ref"]) or f"approval#{index + 1}"
        if missing:
            invalid_approvals.append(f"{ref}:missing={','.join(missing)}")
            continue
        return {
            "approval_ref": values.get("approval_ref", ref),
            "approved_by": values.get("approved_by", "UNRESOLVED"),
        }
    return None


def _catalog_to_state(catalog: Mapping[str, Any]) -> dict[str, Any]:
    state = _new_state("public", catalog.get("schema_version"))
    for tname, table in catalog.get("tables", {}).items():
        tstate = {
            "name": tname,
            "columns": {},
            "constraints": {},
            "indexes": {},
            "triggers": {},
            "rls_enabled": bool(table.get("rls_enabled", False)),
        }
        for col in table.get("columns", []):
            tstate["columns"][col["name"]] = {
                "name": col["name"], "type": col["type"],
                "not_null": bool(col.get("not_null", False)),
                "position": int(col.get("position", len(tstate["columns"]) + 1)),
            }
        for constraint in table.get("constraints", []):
            item = dict(constraint)
            tstate["constraints"][item["name"]] = item
        for index in table.get("indexes", []):
            item = dict(index)
            tstate["indexes"][item["name"]] = item
        for trigger in table.get("triggers", []):
            tstate["triggers"][trigger["name"]] = dict(trigger)
        state["tables"][tname] = tstate
    for sig, fn in catalog.get("functions", {}).items():
        state["functions"][sig] = dict(fn)
    for grant in catalog.get("grants", []):
        key = (grant["role"], grant["object_type"], grant["object"])
        state["grants"][key] = set(grant["privileges"])
    return state


def _upgrade_violations(base_catalog: Mapping[str, Any], target_catalog: Mapping[str, Any],
                        profile_doc: Mapping[str, Any], *,
                        type_changes: Sequence[Mapping[str, Any]],
                        unsafe_changes: Sequence[Mapping[str, Any]],
                        base_revision: str | None = None,
                        target_revision: str | None = None) -> list[dict[str, Any]]:
    compat = profile_doc.get("compatibility", {})
    violations: list[dict[str, Any]] = []
    base_fp = _normalized_fp(base_catalog)
    target_fp = _normalized_fp(target_catalog)
    evidence_base = f"base_fp={base_fp[:16]} target_fp={target_fp[:16]}"

    def add(code: str, severity: str, rule: str, message: str, detail: str = "",
            path: str = "upgrade", migration_version: int | None = None) -> None:
        violations.append(_violation(
            code, severity, path, f"compatibility.{rule}", message,
            evidence_base + (f" {detail}" if detail else ""), migration_version,
        ))

    btables = base_catalog["tables"]
    ttables = target_catalog["tables"]
    for tname in sorted(set(btables) | set(ttables)):
        if tname in btables and tname not in ttables:
            if not compat.get("allow_table_removal", False) or compat.get("require_additive", False):
                add("UPGRADE_TABLE_REMOVED", "CRITICAL", "table_removal", f"upgrade removes table {tname}", f"table={tname}")
            continue
        if tname not in btables:
            continue
        bcols = {c["name"]: c for c in btables[tname]["columns"]}
        tcols = {c["name"]: c for c in ttables[tname]["columns"]}
        for cname in sorted(set(bcols) | set(tcols)):
            if cname in bcols and cname not in tcols:
                if not compat.get("allow_column_removal", False) or compat.get("require_additive", False):
                    add("UPGRADE_COLUMN_REMOVED", "CRITICAL", "column_removal",
                        f"upgrade removes column {tname}.{cname}", f"table={tname} column={cname}")
                continue
            if cname not in bcols:
                continue
            old_type = bcols[cname]["type"]
            new_type = tcols[cname]["type"]
            if old_type != new_type:
                classification = classify_type_change(old_type, new_type)
                if classification == "widening":
                    if not compat.get("allow_type_widening", True) or compat.get("require_additive", False):
                        add("UPGRADE_COLUMN_TYPE_CHANGED", "HIGH", "type_change",
                            f"column type changed {tname}.{cname}: {old_type} -> {new_type}",
                            f"table={tname} column={cname}")
                elif classification != "same":
                    add("UPGRADE_COLUMN_TYPE_INCOMPATIBLE", "CRITICAL", "type_change",
                        f"incompatible column type change {tname}.{cname}: {old_type} -> {new_type} ({classification})",
                        f"table={tname} column={cname}")
            if not bcols[cname]["not_null"] and tcols[cname]["not_null"]:
                add("UPGRADE_COLUMN_NOT_NULL_TIGHTENED", "HIGH", "nullability",
                    f"column tightened to NOT NULL: {tname}.{cname}", f"table={tname} column={cname}")
        bcons = {c["name"]: c for c in btables[tname]["constraints"]}
        tcons = {c["name"]: c for c in ttables[tname]["constraints"]}
        for cname in sorted(set(bcons) | set(tcons)):
            if cname in bcons and cname not in tcons:
                if not compat.get("allow_constraint_removal", False) or compat.get("require_additive", False):
                    add("UPGRADE_CONSTRAINT_REMOVED", "CRITICAL", "constraint_removal",
                        f"upgrade removes constraint {tname}.{cname}", f"table={tname} constraint={cname}")
            elif cname in bcons and cname in tcons and bcons[cname] != tcons[cname]:
                add("UPGRADE_CONSTRAINT_CHANGED", "HIGH", "constraint_change",
                    f"upgrade changes constraint {tname}.{cname}", f"table={tname} constraint={cname}")
        bidx = {i["name"]: i for i in btables[tname]["indexes"]}
        tidx = {i["name"]: i for i in ttables[tname]["indexes"]}
        for iname in sorted(set(bidx) | set(tidx)):
            if iname in bidx and iname not in tidx:
                if not compat.get("allow_index_removal", False) or compat.get("require_additive", False):
                    add("UPGRADE_INDEX_REMOVED", "HIGH", "index_removal",
                        f"upgrade removes index {tname}.{iname}", f"table={tname} index={iname}")
            elif iname in bidx and iname in tidx and bidx[iname] != tidx[iname]:
                add("UPGRADE_INDEX_CHANGED", "HIGH", "index_change",
                    f"upgrade changes index {tname}.{iname}", f"table={tname} index={iname}")
        btrig = {t["name"] for t in btables[tname]["triggers"]}
        ttrig = {t["name"] for t in ttables[tname]["triggers"]}
        for trname in sorted(btrig - ttrig):
            add("UPGRADE_TRIGGER_REMOVED", "HIGH", "trigger_removal",
                f"upgrade removes trigger {tname}.{trname}", f"table={tname} trigger={trname}")

    efuncs = base_catalog["functions"]
    tfuncs = target_catalog["functions"]
    for sig in sorted(set(efuncs) | set(tfuncs)):
        if sig in efuncs and sig not in tfuncs:
            if not compat.get("allow_function_removal", False) or compat.get("require_additive", False):
                add("UPGRADE_FUNCTION_REMOVED", "CRITICAL", "function_removal",
                    f"upgrade removes function {sig}", f"function={sig}")
        elif sig in efuncs and sig in tfuncs and efuncs[sig] != tfuncs[sig]:
            add("UPGRADE_FUNCTION_CHANGED", "HIGH", "function_change",
                f"upgrade changes function {sig}", f"function={sig}")

    def grant_map(cat: Mapping[str, Any]) -> dict[tuple[str, str, str], set[str]]:
        return {
            (g["role"], g["object_type"], g["object"]): set(g["privileges"])
            for g in cat.get("grants", [])
        }

    bgrants = grant_map(base_catalog)
    tgrants = grant_map(target_catalog)
    for key in sorted(set(bgrants) & set(tgrants)):
        reduced = bgrants[key] - tgrants[key]
        expanded = tgrants[key] - bgrants[key]
        if reduced and not compat.get("allow_grant_reduction", False):
            add("UPGRADE_GRANT_REDUCED", "HIGH", "grant_change",
                f"upgrade reduces grants for {key[0]} on {key[1]}:{key[2]}: {','.join(sorted(reduced))}",
                f"role={key[0]} object={key[1]}:{key[2]}")
        if expanded:
            add("UPGRADE_GRANT_EXPANDED", "HIGH", "grant_change",
                f"upgrade expands grants for {key[0]} on {key[1]}:{key[2]}: {','.join(sorted(expanded))}",
                f"role={key[0]} object={key[1]}:{key[2]}")

    for change in type_changes:
        classification = change.get("classification")
        if classification in ("narrowing", "unknown"):
            add("UPGRADE_COLUMN_TYPE_INCOMPATIBLE", "CRITICAL", "type_change",
                f"migration changes column type incompatibly {change.get('table')}.{change.get('column')}: "
                f"{change.get('old_type')} -> {change.get('new_type')} ({classification})",
                path=str(change.get("path", "upgrade")),
                migration_version=None)
        elif classification == "widening" and (not compat.get("allow_type_widening", True) or compat.get("require_additive", False)):
            add("UPGRADE_COLUMN_TYPE_CHANGED", "HIGH", "type_change",
                f"migration widens column type {change.get('table')}.{change.get('column')}",
                path=str(change.get("path", "upgrade")))
    for change in unsafe_changes:
        add(
            str(change.get("code", "UPGRADE_UNSAFE_NOT_NULL_ADD")), "HIGH", "nullability",
            f"migration alters NOT NULL unsafely on {change.get('table')}.{change.get('column')}",
            path=str(change.get("path", "upgrade")),
        )

    supported_base = [str(x) for x in compat.get("supported_base_revisions", [])]
    supported_target = [str(x) for x in compat.get("supported_target_revisions", [])]
    base_candidates = {str(base_catalog.get("schema_version"))} if base_catalog.get("schema_version") is not None else set()
    if base_revision is not None:
        base_candidates.add(str(base_revision))
    target_candidates = {str(target_catalog.get("schema_version"))} if target_catalog.get("schema_version") is not None else set()
    if target_revision is not None:
        target_candidates.add(str(target_revision))
    if supported_base and not (base_candidates & set(supported_base)):
        add("UPGRADE_UNSUPPORTED_BASE_REVISION", "CRITICAL", "supported_base_revisions",
            f"upgrade base revision {sorted(base_candidates)} is not supported by {supported_base}",
            f"base_revisions={','.join(sorted(base_candidates))}")
    if supported_target and not (target_candidates & set(supported_target)):
        add("UPGRADE_UNSUPPORTED_TARGET_REVISION", "CRITICAL", "supported_target_revisions",
            f"upgrade target revision {sorted(target_candidates)} is not supported by {supported_target}",
            f"target_revisions={','.join(sorted(target_candidates))}")
    if base_catalog.get("schema_version") is not None and target_catalog.get("schema_version") is not None:
        try:
            if int(str(target_catalog["schema_version"])) < int(str(base_catalog["schema_version"])):
                add("UPGRADE_DOWNGRADE_NOT_ALLOWED", "CRITICAL", "downgrade",
                    f"upgrade downgrades schema version {base_catalog['schema_version']} -> {target_catalog['schema_version']}")
        except (TypeError, ValueError):
            pass
    return _normalize_violations(violations)


def _run_static(profile_doc: Mapping[str, Any], migrations: Sequence[MigrationFile], *,
                approvals: Sequence[Mapping[str, Any]] | None = None,
                base_catalog: Mapping[str, Any] | str | Path | None = None,
                schema_version: str | None = None,
                repo: Path | str | None = None,
                source_sha: str | None = None,
                baseline_sha: str | None = None,
                affected_api_contracts: Sequence[str] | None = None,
                affected_tasks: Sequence[str] | None = None,
                affected_agents: Sequence[str] | None = None,
                manifest_metadata: Mapping[str, Any] | None = None,
                sequence_path: str = "migrations",
                discovery_violations: Sequence[Mapping[str, Any]] | None = None
                ) -> dict[str, Any]:
    manifest_meta = dict(manifest_metadata or {})
    rules = profile_doc["migration_rules"]
    destructive_rules = rules["destructive_change"]
    violations: list[dict[str, Any]] = [dict(v) for v in (discovery_violations or [])]
    notes: list[str] = []
    migrations_list = list(migrations)
    approvals_list = list(approvals or [])

    if source_sha is not None and not _is_sha40(source_sha):
        violations.append(_violation(
            "SOURCE_SHA_INVALID", "HIGH", "receipt", "receipt.source_sha",
            "source_sha must be a 40-hex commit SHA", str(source_sha)[:80],
        ))
        commit_sha = "UNRESOLVED"
    elif source_sha is not None:
        commit_sha = source_sha
    else:
        resolved = resolve_git_sha(repo) if repo is not None else None
        commit_sha = resolved if resolved else "UNRESOLVED"

    if baseline_sha is not None and not _is_sha40(baseline_sha):
        violations.append(_violation(
            "BASELINE_SHA_INVALID", "HIGH", "receipt", "receipt.baseline_sha",
            "baseline_sha must be a 40-hex commit SHA", str(baseline_sha)[:80],
        ))
        baseline = "UNRESOLVED"
    else:
        baseline = baseline_sha or "UNRESOLVED"

    base_state = None
    base_catalog_norm = None
    if base_catalog is not None:
        base_catalog_norm = normalize_catalog(base_catalog)
        base_state = _catalog_to_state(base_catalog_norm)
    base_version: int | None = None
    if base_catalog_norm is not None and base_catalog_norm.get("schema_version") is not None:
        try:
            base_version = int(str(base_catalog_norm["schema_version"]))
        except (TypeError, ValueError):
            base_version = None
    seq_violations, sequence = _validate_sequence(
        migrations_list, profile_doc, sequence_path, base_version=base_version,
    )
    violations.extend(seq_violations)

    manifest_schema_version = manifest_meta.get("schema_version")
    manifest_target_revision = manifest_meta.get("target_revision") or manifest_meta.get("revision_id")
    explicit_schema_version = str(schema_version) if schema_version is not None else None
    if explicit_schema_version is None and manifest_schema_version is not None:
        explicit_schema_version = str(manifest_schema_version)

    state = copy.deepcopy(base_state) if base_state is not None else _new_state("public")
    if explicit_schema_version is not None:
        state["schema_version"] = explicit_schema_version
    elif state.get("schema_version") is None and migrations_list:
        state["schema_version"] = str(max(m.version for m in migrations_list))

    critical_targets = _critical_targets(profile_doc)
    detect_set = {str(x).lower() for x in destructive_rules.get("detect", [])}
    registry: list[dict[str, Any]] = []
    destructive_output: list[dict[str, Any]] = []
    approved_destructive: list[dict[str, Any]] = []
    used_approvals: list[dict[str, Any]] = []
    invalid_approvals: list[str] = []
    all_type_changes: list[dict[str, Any]] = []
    all_unsafe_changes: list[dict[str, Any]] = []

    for migration in migrations_list:
        result = _apply_sql_state(
            state, migration.content, path=migration.source_path, schema="public",
            context={"existing_objects": {}},
        )
        stmts = result["statements"]
        if not stmts:
            violations.append(_violation(
                "MIGRATION_EMPTY", "HIGH", migration.source_path,
                "migration_rules.transaction_wrapper", "migration file is empty",
                migration_version=migration.version,
            ))
        else:
            transaction = _transaction_info(stmts)
            if not transaction["balanced"]:
                violations.append(_violation(
                    "MIGRATION_TRANSACTION_WRAPPER_UNBALANCED", "HIGH", migration.source_path,
                    "migration_rules.transaction_wrapper",
                    "migration has unbalanced transaction control statements",
                    f"begin={transaction['begin_count']} commit={transaction['commit_count']} rollback={transaction['rollback_count']}",
                    migration.version,
                ))
            if rules.get("require_transaction_wrapper", True) and not transaction["wrapped"]:
                violations.append(_violation(
                    "MIGRATION_TRANSACTION_WRAPPER_MISSING", "HIGH", migration.source_path,
                    "migration_rules.require_transaction_wrapper",
                    "migration must be wrapped in a single BEGIN; ... COMMIT; transaction",
                    f"begin={transaction['begin_count']} commit={transaction['commit_count']}",
                    migration.version,
                ))
        all_type_changes.extend(result["type_changes"])
        all_unsafe_changes.extend(result["unsafe_changes"])

        for finding in result["destructives"]:
            category = str(finding.get("category", "")).lower()
            if detect_set and category not in detect_set:
                continue
            match = _match_approval(finding, migration, approvals_list, invalid_approvals, profile_doc)
            approved = match is not None
            approval_ref = match["approval_ref"] if match else None
            approved_by = match["approved_by"] if match else None
            destructive_output.append({
                "code": finding["code"],
                "path": migration.source_path,
                "line": finding["line"],
                "statement_sha256": finding["statement_sha256"],
                "object_type": finding["object_type"],
                "object": finding["object"],
                "approved": approved,
                "approval_ref": approval_ref,
            })
            if approved:
                approved_destructive.append({
                    "migration_version": migration.version,
                    "path": migration.source_path,
                    "code": finding["code"],
                    "statement_sha256": finding["statement_sha256"],
                    "approval_ref": approval_ref,
                    "approved_by": approved_by,
                })
                used_approvals.append({
                    "migration_version": migration.version,
                    "path": migration.source_path,
                    "approval_ref": approval_ref,
                    "approved_by": approved_by,
                })
            if destructive_rules.get("require_approval", True) and not approved:
                violations.append(_violation(
                    finding["code"], "HIGH", migration.source_path,
                    f"migration_rules.destructive_change.{category}",
                    f"destructive change detected: {finding['code']} on {finding['object']}",
                    f"category={category} line={finding['line']} statement_sha256={finding['statement_sha256']}",
                    migration.version,
                ))
                violations.append(_violation(
                    "DESTRUCTIVE_CHANGE_UNAPPROVED", "CRITICAL", migration.source_path,
                    "migration_rules.destructive_change.require_approval",
                    f"unapproved destructive change {finding['code']} on {finding['object']}",
                    f"category={category} line={finding['line']} statement_sha256={finding['statement_sha256']} approval=missing",
                    migration.version,
                ))
            if destructive_rules.get("blocked_on_critical_objects", False):
                matched_targets = sorted(set(finding.get("targets", [])) & critical_targets)
                if matched_targets:
                    violations.append(_violation(
                        "CRITICAL_OBJECT_DESTRUCTION", "CRITICAL", migration.source_path,
                        "migration_rules.destructive_change.blocked_on_critical_objects",
                        f"destructive change touches protected/critical object: {', '.join(matched_targets)}",
                        f"category={category} line={finding['line']} targets={','.join(matched_targets)}",
                        migration.version,
                    ))

        metadata = migration.metadata or {}
        content_sha = migration.content_sha256()
        blob_sha = migration.source_blob_sha()
        evidence_ref = str(metadata.get("evidence_ref") or
                           f"migration:{migration.revision_id}:{migration.source_path}#sha256={content_sha}")
        registry.append({
            "schema_revision_id": migration.revision_id,
            "version": migration.version,
            "name": migration.name,
            "source_path": migration.source_path,
            "source_sha": blob_sha,
            "commit_sha": commit_sha if commit_sha != "UNRESOLVED" else "UNRESOLVED",
            "content_sha256": content_sha,
            "affected_api_contracts": _migration_affected(migration, "affected_api_contracts", affected_api_contracts),
            "affected_tasks": _migration_affected(migration, "affected_tasks", affected_tasks),
            "affected_agents": _migration_affected(migration, "affected_agents", affected_agents),
            "evidence_ref": evidence_ref,
        })

    if explicit_schema_version is None and state.get("schema_version") is None and migrations_list:
        state["schema_version"] = str(max(m.version for m in migrations_list))
    expected_schema_version = explicit_schema_version or state.get("schema_version")
    expected_catalog = _state_to_catalog(state, expected_schema_version)
    expected_fp = _normalized_fp(expected_catalog)

    critical_expected = run_critical_checks(
        expected_catalog, profile_doc, source_label="expected",
        source_path=sequence_path, rule_prefix="checks.expected",
    )
    violations.extend(critical_expected)

    upgrade = {
        "status": "NOT_RUN", "configured": False,
        "base_revision": None, "target_revision": None,
        "base_schema_version": None, "target_schema_version": None,
        "base_fingerprint": None, "target_fingerprint": None,
        "violation_codes": [],
    }
    if base_state is not None and base_catalog_norm is not None:
        base_cat = _state_to_catalog(base_state, base_catalog_norm.get("schema_version"))
        target_revision = str(manifest_target_revision) if manifest_target_revision is not None else (
            expected_schema_version if expected_schema_version is not None else None
        )
        base_revision = str(manifest_meta.get("base_revision")) if manifest_meta.get("base_revision") is not None else (
            base_cat.get("schema_version") if base_cat.get("schema_version") is not None else None
        )
        upgrade_violations = _upgrade_violations(
            base_cat, expected_catalog, profile_doc,
            type_changes=all_type_changes, unsafe_changes=all_unsafe_changes,
            base_revision=base_revision, target_revision=target_revision,
        )
        # Dedup codes while preserving deterministic order.
        violations.extend(upgrade_violations)
        codes = sorted({v["code"] for v in upgrade_violations})
        upgrade = {
            "status": "FAIL" if upgrade_violations else "PASS",
            "configured": True,
            "base_revision": base_revision,
            "target_revision": target_revision,
            "base_schema_version": base_cat.get("schema_version"),
            "target_schema_version": expected_schema_version,
            "base_fingerprint": _normalized_fp(base_cat),
            "target_fingerprint": expected_fp,
            "violation_codes": codes,
        }

    migration_fail = any(
        str(v.get("rule", "")).startswith("migration_rules.")
        or str(v.get("code", "")).startswith("MIGRATION_")
        or str(v.get("code", "")).startswith("DESTRUCTIVE_")
        or v.get("code") == "CRITICAL_OBJECT_DESTRUCTION"
        for v in violations
    )
    if not migrations_list:
        migration_status = "NOT_RUN"
    else:
        migration_status = "FAIL" if migration_fail else "PASS"

    return {
        "violations": _normalize_violations(violations),
        "notes": notes,
        "expected_catalog": expected_catalog,
        "expected_fingerprint": expected_fp,
        "registry": registry,
        "migration_validation": {
            "status": migration_status,
            "execution_mode": "static_analysis_only",
            "live_execution_performed": False,
            "migration_count": len(migrations_list),
            "target_revision": (
                str(manifest_target_revision) if manifest_target_revision is not None
                else (registry[-1]["schema_revision_id"] if registry else None)
            ),
            "schema_version": expected_schema_version,
            "transaction_wrappers_required": bool(rules.get("require_transaction_wrapper", True)),
            "sequence": sequence,
            "destructive": destructive_output,
            "approved_destructive": approved_destructive,
        },
        "upgrade_compatibility": upgrade,
        "used_approvals": used_approvals,
        "invalid_approvals": _dedup_strings(invalid_approvals),
        "source_sha": commit_sha,
        "baseline_sha": baseline,
    }


# ---------------------------------------------------------------------------
# Optional read-only live catalog inspection (psql, SELECT only)
# ---------------------------------------------------------------------------


_LIVE_CATALOG_SQL_TEMPLATE = """
SELECT json_build_object(
  'tables', COALESCE((
    SELECT json_agg(t ORDER BY t->>'name') FROM (
      SELECT json_build_object(
        'name', n.nspname || '.' || c.relname,
        'rls_enabled', c.relrowsecurity,
        'columns', COALESCE((
          SELECT json_agg(json_build_object(
            'name', a.attname, 'type', format_type(a.atttypid, a.atttypmod),
            'not_null', a.attnotnull, 'position', row_number() OVER (ORDER BY a.attnum)
          ) ORDER BY a.attnum)
          FROM pg_attribute a
          WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
        ), '[]'::json),
        'constraints', COALESCE((
          SELECT json_agg(json_build_object(
            'name', con.conname,
            'kind', CASE con.contype WHEN 'p' THEN 'primary_key' WHEN 'u' THEN 'unique' WHEN 'c' THEN 'check' WHEN 'f' THEN 'foreign_key' ELSE 'other' END,
            'definition', pg_get_constraintdef(con.oid, true)
          ) ORDER BY con.conname)
          FROM pg_constraint con WHERE con.conrelid = c.oid
        ), '[]'::json),
        'indexes', COALESCE((
          SELECT json_agg(json_build_object(
            'name', ic.relname, 'unique', i.indisunique,
            'definition', pg_get_indexdef(i.indexrelid),
            'where', pg_get_expr(i.indpred, i.indrelid)
          ) ORDER BY ic.relname)
          FROM pg_index i JOIN pg_class ic ON ic.oid = i.indexrelid
          WHERE i.indrelid = c.oid AND NOT i.indisprimary
        ), '[]'::json),
        'triggers', COALESCE((
          SELECT json_agg(json_build_object('name', tg.tgname) ORDER BY tg.tgname)
          FROM pg_trigger tg WHERE tg.tgrelid = c.oid AND NOT tg.tgisinternal
        ), '[]'::json)
      ) AS t
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = '{schema}' AND c.relkind IN ('r','p','f')
    ) tables_src
  ), '[]'::json),
  'functions', COALESCE((
    SELECT json_agg(json_build_object(
      'name', n.nspname || '.' || p.proname,
      'args', pg_get_function_identity_arguments(p.oid),
      'security_definer', p.prosecdef,
      'search_path', (SELECT split_part(setting, '=', 2) FROM unnest(COALESCE(p.proconfig, ARRAY[]::text[])) AS setting WHERE setting LIKE 'search_path=%' LIMIT 1)
    ) ORDER BY n.nspname || '.' || p.proname, pg_get_function_identity_arguments(p.oid))
    FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = '{schema}' AND p.prokind IN ('f','p')
  ), '[]'::json),
  'grants', COALESCE((
    SELECT json_agg(g ORDER BY g->>'role', g->>'object_type', g->>'object') FROM (
      SELECT json_build_object(
        'role', flat.role_name,
        'object_type', 'table',
        'object', flat.obj,
        'privileges', json_agg(DISTINCT flat.privilege_type)
      ) AS g
      FROM (
        SELECT CASE WHEN acl.grantee = 0 THEN 'PUBLIC' ELSE r.rolname END AS role_name,
               n.nspname || '.' || c.relname AS obj,
               acl.privilege_type
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        CROSS JOIN LATERAL aclexplode(COALESCE(c.relacl, acldefault('r', c.relowner))) acl
        LEFT JOIN pg_roles r ON r.oid = acl.grantee
        WHERE n.nspname = '{schema}' AND c.relkind IN ('r','p','f') AND acl.grantee <> c.relowner
      ) flat
      GROUP BY flat.role_name, flat.obj
      UNION ALL
      SELECT json_build_object(
        'role', flat.role_name,
        'object_type', 'function',
        'object', flat.obj,
        'privileges', json_agg(DISTINCT flat.privilege_type)
      ) AS g
      FROM (
        SELECT CASE WHEN acl.grantee = 0 THEN 'PUBLIC' ELSE r.rolname END AS role_name,
               n.nspname || '.' || p.proname || '(' || pg_get_function_identity_arguments(p.oid) || ')' AS obj,
               acl.privilege_type
        FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
        CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) acl
        LEFT JOIN pg_roles r ON r.oid = acl.grantee
        WHERE n.nspname = '{schema}' AND p.prokind IN ('f','p') AND acl.grantee <> p.proowner
      ) flat
      GROUP BY flat.role_name, flat.obj
    ) grants_src
  ), '[]'::json)
)::text;
"""


def _live_probe_result(status: str, reason: str | None, *, dsn_present: bool,
                       catalog: Mapping[str, Any] | None = None,
                       returncode: int | None = None) -> dict[str, Any]:
    return {
        "status": status,
        "reason": reason,
        "catalog": catalog,
        "returncode": returncode,
        "read_only": True,
        "credentials_stored": False,
        "dsn_present": dsn_present,
        "method": "psql_read_only",
    }


def _run_psql_query(psql: str, dsn: str, sql: str, timeout: int) -> tuple[int | None, str, str]:
    env = dict(os.environ)
    pgoptions = env.get("PGOPTIONS", "")
    if "default_transaction_read_only=on" not in pgoptions:
        env["PGOPTIONS"] = (pgoptions + " " if pgoptions else "") + "-c default_transaction_read_only=on"
    env.setdefault("PGCONNECT_TIMEOUT", "5")
    try:
        result = subprocess.run(
            [psql, "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-d", dsn, "-c", sql],
            capture_output=True, text=True, timeout=timeout, env=env,
        )
    except subprocess.TimeoutExpired:
        return None, "", "timeout"
    except OSError:
        return None, "", "oserror"
    return result.returncode, result.stdout, "ok" if result.returncode == 0 else "failed"


def probe_live_catalog(dsn: str | None, *, psql: str = "psql", timeout: int = 15,
                       schema: str = "public",
                       schema_version_table: str | None = None) -> dict[str, Any]:
    """Read-only live catalog probe via psql. Never mutates; never stores DSN."""
    if not schema or not re.fullmatch(r"[a-z_][a-z0-9_]*", schema):
        return _live_probe_result("UNKNOWN", "invalid_schema", dsn_present=bool(dsn))
    dsn_present = bool(dsn and str(dsn).strip())
    if not dsn_present:
        return _live_probe_result("NOT_RUN", "dsn_not_provided", dsn_present=False)
    resolved = shutil.which(psql)
    if not resolved:
        return _live_probe_result("NOT_RUN", "psql_unavailable", dsn_present=True)
    sql = _LIVE_CATALOG_SQL_TEMPLATE.format(schema=schema)
    rc, stdout, outcome = _run_psql_query(resolved, str(dsn), sql, timeout)
    if outcome == "timeout":
        return _live_probe_result("UNKNOWN", "psql_timeout", dsn_present=True)
    if outcome != "ok":
        return _live_probe_result("UNKNOWN", "psql_failed", dsn_present=True, returncode=rc)
    text = stdout.strip()
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return _live_probe_result("UNKNOWN", "invalid_catalog_json", dsn_present=True, returncode=rc)
    if not isinstance(payload, Mapping) or not any(k in payload for k in ("tables", "functions", "grants", "objects")):
        return _live_probe_result("UNKNOWN", "invalid_catalog_payload", dsn_present=True, returncode=rc)
    try:
        catalog = normalize_catalog(payload, schema=schema)
    except (ValueError, TypeError):
        return _live_probe_result("UNKNOWN", "invalid_catalog_payload", dsn_present=True, returncode=rc)
    if schema_version_table:
        if not re.fullmatch(r"[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)?", schema_version_table):
            return _live_probe_result("UNKNOWN", "invalid_schema_version_table", dsn_present=True, returncode=rc)
        table_name = schema_version_table if "." in schema_version_table else f"{schema}.{schema_version_table}"
        check_sql = f"SELECT to_regclass('{table_name}') IS NOT NULL;"
        check_rc, check_out, check_outcome = _run_psql_query(resolved, str(dsn), check_sql, timeout)
        if check_outcome == "ok" and check_out.strip().lower() == "t":
            version_sql = f"SELECT max(version)::text FROM {table_name};"
            v_rc, v_out, v_outcome = _run_psql_query(resolved, str(dsn), version_sql, timeout)
            if v_outcome == "ok" and v_out.strip():
                state = _catalog_to_state(catalog)
                state["schema_version"] = v_out.strip()
                catalog = _state_to_catalog(state, v_out.strip())
    return _live_probe_result("PASS", None, dsn_present=True, catalog=catalog, returncode=rc)


# ---------------------------------------------------------------------------
# Receipt evaluation
# ---------------------------------------------------------------------------


def _empty_migration_validation(profile_doc: Mapping[str, Any],
                                schema_version: str | None = None) -> dict[str, Any]:
    return {
        "status": "NOT_RUN",
        "execution_mode": "static_analysis_only",
        "live_execution_performed": False,
        "migration_count": 0,
        "target_revision": None,
        "schema_version": schema_version,
        "transaction_wrappers_required": bool(
            profile_doc.get("migration_rules", {}).get("require_transaction_wrapper", True)
        ),
        "sequence": {"contiguous": True, "duplicates": [], "gaps": [], "out_of_order": []},
        "destructive": [],
        "approved_destructive": [],
    }


def _empty_upgrade_compatibility() -> dict[str, Any]:
    return {
        "status": "NOT_RUN", "configured": False,
        "base_revision": None, "target_revision": None,
        "base_schema_version": None, "target_schema_version": None,
        "base_fingerprint": None, "target_fingerprint": None,
        "violation_codes": [],
    }


def _resolve_profile(profile: str | Mapping[str, Any] = "generic-postgres") -> dict[str, Any]:
    if isinstance(profile, Mapping):
        profile_doc = copy.deepcopy(dict(profile))
    elif isinstance(profile, (str, Path)) and Path(str(profile)).is_file():
        profile_doc = json.loads(Path(str(profile)).read_text(encoding="utf-8"))
    else:
        profile_doc = get_profile(profile)
    errors = validate_profile(profile_doc)
    if errors:
        raise ValueError("invalid database governance profile: " + "; ".join(errors))
    return profile_doc


def _manifest_from_mapping(document: Mapping[str, Any], *, base_dir: Path,
                           source_label: str, repo_root: Path | None = None) -> MigrationManifest:
    if document.get("schema") != MIGRATION_MANIFEST_SCHEMA:
        violations = [_violation(
            "MIGRATION_MANIFEST_SCHEMA_INVALID", "HIGH", source_label,
            "migration_rules.manifest", f"unexpected migration manifest schema: {document.get('schema')!r}",
        )]
    else:
        violations = []
    entries = document.get("migrations")
    if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes)):
        violations.append(_violation(
            "MIGRATION_MANIFEST_INVALID", "CRITICAL", source_label,
            "migration_rules.manifest", "migration manifest requires a migrations list",
        ))
        entries = []
    migrations: list[MigrationFile] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            violations.append(_violation(
                "MIGRATION_MANIFEST_INVALID", "CRITICAL", source_label,
                "migration_rules.manifest", f"manifest migration entry {index} must be an object",
            ))
            continue
        raw_path = entry.get("path")
        version = entry.get("version")
        if not isinstance(raw_path, str) or not raw_path or isinstance(version, bool) or not isinstance(version, int) or version <= 0:
            violations.append(_violation(
                "MIGRATION_MANIFEST_INVALID", "CRITICAL", str(raw_path or source_label),
                "migration_rules.manifest", f"manifest migration entry {index} requires positive integer version and path",
            ))
            continue
        full_path = Path(raw_path)
        if not full_path.is_absolute():
            full_path = base_dir / full_path
        source_path = str(entry.get("source_path") or raw_path)
        if not full_path.is_file():
            violations.append(_violation(
                "MIGRATION_FILE_MISSING", "CRITICAL", source_path,
                "migration_rules.manifest", f"manifest migration file not found: {raw_path}",
                migration_version=version,
            ))
            continue
        raw_bytes = full_path.read_bytes()
        try:
            content = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            violations.append(_violation(
                "MIGRATION_READ_ERROR", "CRITICAL", source_path,
                "migration_rules.read", f"migration is not UTF-8: {raw_path}",
                migration_version=version,
            ))
            continue
        actual_hash = sha256_bytes(raw_bytes)
        expected_hash = entry.get("sha256") or entry.get("content_sha256")
        if expected_hash is not None and str(expected_hash) != actual_hash:
            violations.append(_violation(
                "MIGRATION_CONTENT_HASH_MISMATCH", "CRITICAL", source_path,
                "migration_rules.manifest", f"migration content hash differs: {raw_path}",
                f"expected={expected_hash} actual={actual_hash}", version,
            ))
        revision_id = str(entry.get("revision_id") or entry.get("schema_revision_id") or f"{version:04d}")
        name = str(entry.get("name") or full_path.stem)
        migrations.append(MigrationFile(
            version=version, name=name, path=full_path, source_path=source_path,
            content=content, revision_id=revision_id, metadata=dict(entry),
        ))
    metadata_doc = {k: v for k, v in document.items() if k != "migrations"}
    target_revision = document.get("target_revision") or document.get("revision_id")
    schema_version = document.get("schema_version") or document.get("target_schema_version")
    base_revision = document.get("base_revision")
    return MigrationManifest(
        path=None, migrations=migrations, metadata=metadata_doc, violations=violations,
        target_revision=str(target_revision) if target_revision is not None else None,
        schema_version=str(schema_version) if schema_version is not None else None,
        base_revision=str(base_revision) if base_revision is not None else None,
    )


def _resolve_migration_input(
    migrations: Any = None,
    migrations_dir: Path | str | None = None,
    manifest: Any = None,
    manifest_path: Path | str | None = None,
    *, profile_doc: Mapping[str, Any], repo: Path | str | None = None,
) -> tuple[list[MigrationFile], list[dict[str, Any]], dict[str, Any]]:
    rules = profile_doc["migration_rules"]
    pattern = rules.get("filename_pattern")
    zero_pad = int(rules.get("revision_zero_pad", 4))
    repo_root = Path(repo) if repo is not None else None
    if manifest_path is not None or manifest is not None:
        if manifest_path is not None:
            loaded = load_migration_manifest(manifest_path, repo_root=repo_root)
            return loaded.migrations, loaded.violations, {
                **loaded.metadata,
                "target_revision": loaded.target_revision,
                "schema_version": loaded.schema_version,
                "base_revision": loaded.base_revision,
            }
        if isinstance(manifest, Mapping):
            base_dir = repo_root if repo_root is not None else Path(".")
            loaded = _manifest_from_mapping(manifest, base_dir=base_dir, source_label="manifest", repo_root=repo_root)
            return loaded.migrations, loaded.violations, {
                **loaded.metadata,
                "target_revision": loaded.target_revision,
                "schema_version": loaded.schema_version,
                "base_revision": loaded.base_revision,
            }
        if isinstance(manifest, MigrationManifest):
            return manifest.migrations, manifest.violations, {
                **manifest.metadata,
                "target_revision": manifest.target_revision,
                "schema_version": manifest.schema_version,
                "base_revision": manifest.base_revision,
            }
        return [], [_violation(
            "MIGRATION_MANIFEST_INVALID", "CRITICAL", "manifest",
            "migration_rules.manifest", "unsupported manifest input",
        )], {}
    if migrations_dir is not None:
        discovered = discover_migrations(
            migrations_dir, pattern=pattern, revision_zero_pad=zero_pad, repo_root=repo_root,
        )
        return discovered.migrations, discovered.violations, {}
    if migrations is None:
        return [], [], {}
    if isinstance(migrations, MigrationDiscovery):
        return migrations.migrations, migrations.violations, dict(migrations.metadata)
    if isinstance(migrations, MigrationManifest):
        return migrations.migrations, migrations.violations, {
            **migrations.metadata,
            "target_revision": migrations.target_revision,
            "schema_version": migrations.schema_version,
            "base_revision": migrations.base_revision,
        }
    if isinstance(migrations, (str, Path)):
        path = Path(migrations)
        if path.is_dir():
            discovered = discover_migrations(
                path, pattern=pattern, revision_zero_pad=zero_pad, repo_root=repo_root,
            )
            return discovered.migrations, discovered.violations, {}
        if path.is_file():
            if path.suffix.lower() == ".json":
                loaded = load_migration_manifest(path, repo_root=repo_root)
                return loaded.migrations, loaded.violations, {
                    **loaded.metadata,
                    "target_revision": loaded.target_revision,
                    "schema_version": loaded.schema_version,
                    "base_revision": loaded.base_revision,
                }
            if path.suffix.lower() == ".sql":
                content = path.read_text(encoding="utf-8")
                source_path = _display_source_path(path, repo_root, None)
                version = 1
                name = path.stem
                revision_id = f"{1:0{zero_pad}d}"
                try:
                    match = re.compile(pattern).fullmatch(path.name) if pattern else None
                except re.error:
                    match = None
                if match:
                    groups = match.groupdict()
                    try:
                        inferred = int(groups.get("version") or "")
                        if inferred > 0:
                            version = inferred
                            name = groups.get("name") or path.stem
                            revision_id = f"{version:0{zero_pad}d}"
                    except (TypeError, ValueError):
                        pass
                migration = MigrationFile(
                    version=version, name=name, path=path, source_path=source_path,
                    content=content, revision_id=revision_id,
                )
                return [migration], [], {}
        return [], [_violation(
            "MIGRATION_DIR_MISSING", "CRITICAL", str(migrations),
            "migration_rules.discovery", f"migration input not found: {migrations}",
        )], {}
    if isinstance(migrations, Sequence) and not isinstance(migrations, (bytes, bytearray)):
        items: list[MigrationFile] = []
        violations: list[dict[str, Any]] = []
        for index, item in enumerate(migrations):
            if isinstance(item, MigrationFile):
                items.append(item)
            elif isinstance(item, Mapping):
                raw_path = str(item.get("path") or "")
                p = Path(raw_path)
                if not p.is_file():
                    violations.append(_violation(
                        "MIGRATION_FILE_MISSING", "CRITICAL", raw_path or f"migrations[{index}]",
                        "migration_rules.discovery", f"migration file not found: {raw_path}",
                    ))
                    continue
                version = item.get("version")
                if isinstance(version, bool) or not isinstance(version, int) or version <= 0:
                    violations.append(_violation(
                        "MIGRATION_VERSION_INVALID", "HIGH", raw_path,
                        "migration_rules.version", "migration item requires positive integer version",
                    ))
                    continue
                items.append(MigrationFile(
                    version=version, name=str(item.get("name") or p.stem),
                    path=p, source_path=str(item.get("source_path") or _display_source_path(p, repo_root, None)),
                    content=p.read_text(encoding="utf-8"),
                    revision_id=str(item.get("revision_id") or f"{version:0{zero_pad}d}"),
                    metadata=dict(item),
                ))
            elif isinstance(item, (str, Path)):
                p = Path(item)
                if not p.is_file():
                    violations.append(_violation(
                        "MIGRATION_FILE_MISSING", "CRITICAL", str(item),
                        "migration_rules.discovery", f"migration file not found: {item}",
                    ))
                    continue
                version = index + 1
                item_name = p.stem
                try:
                    match = re.compile(pattern).fullmatch(p.name) if pattern else None
                except re.error:
                    match = None
                if match:
                    groups = match.groupdict()
                    try:
                        inferred = int(groups.get("version") or "")
                        if inferred > 0:
                            version = inferred
                            item_name = groups.get("name") or p.stem
                    except (TypeError, ValueError):
                        pass
                items.append(MigrationFile(
                    version=version, name=item_name, path=p,
                    source_path=_display_source_path(p, repo_root, None),
                    content=p.read_text(encoding="utf-8"),
                    revision_id=f"{version:0{zero_pad}d}",
                ))
            else:
                violations.append(_violation(
                    "MIGRATION_INPUT_INVALID", "CRITICAL", f"migrations[{index}]",
                    "migration_rules.discovery", "unsupported migration input item",
                ))
        return items, violations, {}
    return [], [_violation(
        "MIGRATION_INPUT_INVALID", "CRITICAL", "migrations",
        "migration_rules.discovery", "unsupported migrations input",
    )], {}


def _load_base_catalog(base_catalog: Any, base_sql: Any) -> dict[str, Any] | None:
    if base_sql is not None:
        if isinstance(base_sql, Path):
            sql = base_sql.read_text(encoding="utf-8")
        elif isinstance(base_sql, str) and "\n" not in base_sql and Path(base_sql).is_file():
            sql = Path(base_sql).read_text(encoding="utf-8")
        else:
            sql = str(base_sql)
        state = _new_state("public")
        _apply_sql_state(state, sql, path=str(base_sql)[:120], schema="public")
        return _state_to_catalog(state)
    if base_catalog is None:
        return None
    return normalize_catalog(base_catalog)


def _evaluate_core(
    profile_doc: Mapping[str, Any],
    migrations: Sequence[MigrationFile],
    discovery_violations: Sequence[Mapping[str, Any]],
    *, manifest_metadata: Mapping[str, Any] | None = None,
    approvals: Sequence[Mapping[str, Any]] | None = None,
    base_catalog_raw: Mapping[str, Any] | None = None,
    schema_version: str | None = None,
    expected_catalog_input: Any = None,
    reproduced_catalog_input: Any = None,
    observed_catalog_input: Any = None,
    dsn: str | None = None,
    require_live: bool = False,
    require_observed_catalog: bool = False,
    repo: Path | str | None = None,
    source_sha: str | None = None,
    baseline_sha: str | None = None,
    project: str = "UNRESOLVED",
    affected_api_contracts: Sequence[str] | None = None,
    affected_tasks: Sequence[str] | None = None,
    affected_agents: Sequence[str] | None = None,
    observed_at: str | None = None,
    allow_static_pass: bool = True,
    schema_version_table: str | None = None,
    pre_violations: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    timestamp = observed_at or utc_now()
    approvals_list = list(approvals or [])
    all_violations: list[dict[str, Any]] = [dict(v) for v in (pre_violations or [])]
    manifest_meta = dict(manifest_metadata or {})
    if schema_version is None and manifest_meta.get("schema_version") is not None:
        schema_version = str(manifest_meta["schema_version"])
    if affected_api_contracts is None:
        affected_api_contracts = manifest_meta.get("affected_api_contracts")
    if affected_tasks is None:
        affected_tasks = manifest_meta.get("affected_tasks")
    if affected_agents is None:
        affected_agents = manifest_meta.get("affected_agents")

    static: dict[str, Any] | None = None
    if migrations or base_catalog_raw is not None:
        static = _run_static(
            profile_doc, migrations, approvals=approvals_list,
            base_catalog=base_catalog_raw, schema_version=schema_version,
            repo=repo, source_sha=source_sha, baseline_sha=baseline_sha,
            affected_api_contracts=affected_api_contracts,
            affected_tasks=affected_tasks, affected_agents=affected_agents,
            manifest_metadata=manifest_meta, sequence_path="migrations",
            discovery_violations=discovery_violations,
        )
        all_violations.extend(static["violations"])
    elif discovery_violations:
        all_violations.extend(dict(v) for v in discovery_violations)
        static = None

    expected: dict[str, Any] | None = static["expected_catalog"] if static else None
    expected_source = "sql_migrations" if expected is not None else "NONE"
    expected_path: str | None = None
    explicit_expected: dict[str, Any] | None = None
    if expected_catalog_input is not None:
        try:
            explicit_expected = normalize_catalog(expected_catalog_input)
            expected_path = str(expected_catalog_input) if isinstance(expected_catalog_input, (str, Path)) else None
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            all_violations.append(_violation(
                "EXPECTED_CATALOG_INVALID", "CRITICAL",
                str(expected_catalog_input) if isinstance(expected_catalog_input, (str, Path)) else "expected_catalog",
                "catalog.expected", f"cannot normalize expected catalog: {type(exc).__name__}",
            ))
        if explicit_expected is not None:
            if expected is not None:
                all_violations.extend(compare_catalogs(
                    expected, explicit_expected, profile_doc,
                    expected_label="expected_sql", observed_label="expected_snapshot",
                ))
            else:
                expected = explicit_expected
                expected_source = "expected_snapshot"
                critical = run_critical_checks(
                    expected, profile_doc, source_label="expected",
                    source_path=expected_path or "expected_catalog",
                    rule_prefix="checks.expected",
                )
                all_violations.extend(critical)
                if not migrations and not base_catalog_raw:
                    static = None

    reproduced: dict[str, Any] | None = None
    reproduced_path: str | None = None
    if reproduced_catalog_input is not None:
        reproduced_path = str(reproduced_catalog_input) if isinstance(reproduced_catalog_input, (str, Path)) else None
        try:
            reproduced = normalize_catalog(reproduced_catalog_input)
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            all_violations.append(_violation(
                "REPRODUCED_CATALOG_INVALID", "CRITICAL", reproduced_path or "reproduced_catalog",
                "catalog.reproduced", f"cannot normalize reproduced catalog: {type(exc).__name__}",
            ))

    observed: dict[str, Any] | None = None
    observed_path: str | None = None
    observed_source = "observed_snapshot"
    if observed_catalog_input is not None:
        observed_path = str(observed_catalog_input) if isinstance(observed_catalog_input, (str, Path)) else None
        try:
            observed = normalize_catalog(observed_catalog_input)
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            all_violations.append(_violation(
                "OBSERVED_CATALOG_INVALID", "CRITICAL", observed_path or "observed_catalog",
                "catalog.observed", f"cannot normalize observed catalog: {type(exc).__name__}",
            ))

    live_meta: dict[str, Any] = {
        "requested": False, "method": "none", "status": "NOT_RUN",
        "read_only": True, "credentials_stored": False,
        "dsn_present": False, "reason": None, "returncode": None,
    }
    if dsn is not None:
        probe = probe_live_catalog(dsn, schema_version_table=schema_version_table)
        live_meta = {
            "requested": True,
            "method": str(probe.get("method", "psql_read_only")),
            "status": str(probe.get("status", "UNKNOWN")),
            "read_only": True,
            "credentials_stored": False,
            "dsn_present": bool(probe.get("dsn_present", bool(dsn))),
            "reason": probe.get("reason"),
            "returncode": probe.get("returncode"),
        }
        if probe.get("status") == "PASS" and probe.get("catalog") is not None:
            live_catalog = probe["catalog"]
            if observed is not None:
                all_violations.extend(compare_catalogs(
                    observed, live_catalog, profile_doc,
                    expected_label="observed_snapshot", observed_label="live",
                ))
            else:
                observed = live_catalog
                observed_source = "live_read_only"
                observed_path = None

    pair_results: dict[str, dict[str, Any]] = {
        "expected_reproduced": {"status": "NOT_RUN", "violations": []},
        "expected_observed": {"status": "NOT_RUN", "violations": []},
        "reproduced_observed": {"status": "NOT_RUN", "violations": []},
    }
    if expected is not None and reproduced is not None:
        pair_v = compare_catalogs(
            expected, reproduced, profile_doc,
            expected_label="expected", observed_label="reproduced",
        )
        pair_results["expected_reproduced"] = {
            "status": "FAIL" if pair_v else "PASS", "violations": pair_v,
        }
        all_violations.extend(pair_v)
    if expected is not None and observed is not None:
        pair_v = compare_catalogs(
            expected, observed, profile_doc,
            expected_label="expected", observed_label="observed",
        )
        pair_results["expected_observed"] = {
            "status": "FAIL" if pair_v else "PASS", "violations": pair_v,
        }
        all_violations.extend(pair_v)
    if reproduced is not None and observed is not None:
        pair_v = compare_catalogs(
            reproduced, observed, profile_doc,
            expected_label="reproduced", observed_label="observed",
        )
        pair_results["reproduced_observed"] = {
            "status": "FAIL" if pair_v else "PASS", "violations": pair_v,
        }
        all_violations.extend(pair_v)

    normalized_violations = _normalize_violations(all_violations)
    failing = any(v["severity"] in _FAILING_SEVERITIES for v in normalized_violations)

    expected_status = "PASS" if expected is not None else "NOT_RUN"
    if reproduced is None:
        reproduced_status = "NOT_RUN"
    else:
        reproduced_status = "FAIL" if pair_results["expected_reproduced"]["status"] == "FAIL" else "PASS"
        if expected is None and pair_results["expected_reproduced"]["status"] == "NOT_RUN":
            reproduced_status = "PASS"
    if observed is None:
        if live_meta["status"] == "UNKNOWN":
            observed_status = "UNKNOWN"
        else:
            observed_status = "NOT_RUN"
    else:
        observed_status = "FAIL" if (
            pair_results["expected_observed"]["status"] == "FAIL"
            or pair_results["reproduced_observed"]["status"] == "FAIL"
        ) else "PASS"

    if failing:
        status, verdict = "FAIL", "FAIL"
    elif live_meta["requested"] and live_meta["status"] != "PASS":
        if require_live:
            status, verdict = "BLOCKED", "BLOCKED"
        else:
            status, verdict = "PARTIAL", "INCOMPLETE"
    elif require_live and live_meta["status"] != "PASS":
        status, verdict = "BLOCKED", "BLOCKED"
    elif expected is None:
        status, verdict = "NOT_RUN", "INCOMPLETE"
    elif observed is None:
        if require_observed_catalog:
            status, verdict = "PARTIAL", "INCOMPLETE"
        elif allow_static_pass:
            status, verdict = "PASS", "PASS"
        else:
            status, verdict = "PARTIAL", "INCOMPLETE"
    else:
        status, verdict = "PASS", "PASS"

    if live_meta["status"] == "PASS" and observed_source == "live_read_only":
        scope_mode = "live_read_only"
    elif observed is not None or reproduced is not None:
        scope_mode = "catalog_snapshot"
    elif expected is not None:
        scope_mode = "static_analysis_only"
    else:
        scope_mode = "none"

    expected_fp = _normalized_fp(expected) if expected is not None else None
    reproduced_fp = _normalized_fp(reproduced) if reproduced is not None else None
    observed_fp = _normalized_fp(observed) if observed is not None else None

    migration_validation = copy.deepcopy(
        static["migration_validation"] if static else _empty_migration_validation(profile_doc)
    )
    if expected is not None:
        migration_validation["schema_version"] = expected.get("schema_version")
    if static is None:
        if manifest_meta.get("target_revision") is not None:
            migration_validation["target_revision"] = str(manifest_meta["target_revision"])
        else:
            migration_validation["target_revision"] = None

    upgrade_compat = copy.deepcopy(
        static["upgrade_compatibility"] if static else _empty_upgrade_compatibility()
    )

    registry = copy.deepcopy(static["registry"] if static else [])
    used_approvals = list(static["used_approvals"]) if static else []
    invalid_approvals = list(static["invalid_approvals"]) if static else []
    dedup_used: dict[tuple[Any, ...], dict[str, Any]] = {}
    for item in used_approvals:
        key = (item.get("migration_version"), item.get("path"), item.get("approval_ref"), item.get("approved_by"))
        dedup_used.setdefault(key, item)
    used_approvals_out = [dedup_used[k] for k in sorted(dedup_used, key=lambda k: (k[0] or 0, k[1] or "", k[2] or "", k[3] or ""))]

    if static is not None:
        source_sha_out = static["source_sha"]
        baseline_sha_out = static["baseline_sha"]
    else:
        if source_sha is not None and not _is_sha40(source_sha):
            normalized_violations = _normalize_violations(normalized_violations + [_violation(
                "SOURCE_SHA_INVALID", "HIGH", "receipt", "receipt.source_sha",
                "source_sha must be a 40-hex commit SHA", str(source_sha)[:80],
            )])
            source_sha_out = "UNRESOLVED"
        elif source_sha is not None:
            source_sha_out = source_sha
        else:
            resolved = resolve_git_sha(repo) if repo is not None else None
            source_sha_out = resolved or "UNRESOLVED"
        if baseline_sha is not None and not _is_sha40(baseline_sha):
            normalized_violations = _normalize_violations(normalized_violations + [_violation(
                "BASELINE_SHA_INVALID", "HIGH", "receipt", "receipt.baseline_sha",
                "baseline_sha must be a 40-hex commit SHA", str(baseline_sha)[:80],
            )])
            baseline_sha_out = "UNRESOLVED"
        else:
            baseline_sha_out = baseline_sha or "UNRESOLVED"
        if normalized_violations:
            failing = any(v["severity"] in _FAILING_SEVERITIES for v in normalized_violations)
            if failing:
                status, verdict = "FAIL", "FAIL"

    def select_violations(predicate) -> list[dict[str, Any]]:
        return [v for v in normalized_violations if predicate(v)]

    sequence_codes = {
        "MIGRATION_DUPLICATE_VERSION", "MIGRATION_VERSION_GAP", "MIGRATION_OUT_OF_ORDER",
        "MIGRATION_VERSION_INVALID", "MIGRATION_FILENAME_UNRECOGNIZED", "MIGRATION_FILE_MISSING",
        "MIGRATION_MANIFEST_MISSING", "MIGRATION_MANIFEST_INVALID",
        "MIGRATION_MANIFEST_SCHEMA_INVALID", "MIGRATION_READ_ERROR",
        "MIGRATION_CONTENT_HASH_MISMATCH", "MIGRATION_DIR_MISSING", "MIGRATION_INPUT_INVALID",
    }
    transaction_codes = {
        "MIGRATION_TRANSACTION_WRAPPER_MISSING", "MIGRATION_TRANSACTION_WRAPPER_UNBALANCED",
        "MIGRATION_EMPTY",
    }
    seq_violations = select_violations(lambda v: v["code"] in sequence_codes)
    tx_violations = select_violations(lambda v: v["code"] in transaction_codes)
    destructive_violations = select_violations(
        lambda v: v["code"].startswith("DESTRUCTIVE_")
        or v["code"] == "CRITICAL_OBJECT_DESTRUCTION"
        or v["code"] in ("APPROVALS_INVALID", "APPROVAL_FILE_INVALID")
    )
    critical_violations = select_violations(
        lambda v: v["rule"].startswith("checks.") or ".checks." in v["rule"]
        or v["code"].startswith("CRITICAL_") and v["code"] != "CRITICAL_OBJECT_DESTRUCTION"
        or v["code"].startswith("MISSING_")
    )
    upgrade_violations = select_violations(
        lambda v: v["rule"].startswith("compatibility.") or v["code"].startswith("UPGRADE_")
    )

    has_migrations = bool(migrations)
    checks: list[dict[str, Any]] = [
        {
            "id": "migration_sequence",
            "status": ("NOT_RUN" if not has_migrations else ("FAIL" if seq_violations else "PASS")),
            "violations": len(seq_violations),
            "evidence": ", ".join(sorted({v["code"] for v in seq_violations})) or None,
        },
        {
            "id": "transaction_wrappers",
            "status": ("NOT_RUN" if not has_migrations else ("FAIL" if tx_violations else "PASS")),
            "violations": len(tx_violations),
            "evidence": ", ".join(sorted({v["code"] for v in tx_violations})) or None,
        },
        {
            "id": "destructive_change",
            "status": ("NOT_RUN" if not has_migrations else ("FAIL" if destructive_violations else "PASS")),
            "violations": len(destructive_violations),
            "evidence": ", ".join(sorted({v["code"] for v in destructive_violations})) or None,
        },
        {
            "id": "critical_checks",
            "status": ("FAIL" if critical_violations else ("PASS" if expected is not None or observed is not None or reproduced is not None else "NOT_RUN")),
            "violations": len(critical_violations),
            "evidence": ", ".join(sorted({v["code"] for v in critical_violations})) or None,
        },
        {
            "id": "upgrade_compatibility",
            "status": upgrade_compat["status"],
            "violations": len(upgrade_violations),
            "evidence": ", ".join(upgrade_compat.get("violation_codes", [])) or None,
        },
        {
            "id": "expected_catalog",
            "status": expected_status,
            "violations": 0,
            "evidence": expected_fp[:16] if expected_fp else None,
        },
        {
            "id": "reproduced_catalog",
            "status": pair_results["expected_reproduced"]["status"] if reproduced is not None else "NOT_RUN",
            "violations": len(pair_results["expected_reproduced"]["violations"]),
            "evidence": reproduced_fp[:16] if reproduced_fp else None,
        },
        {
            "id": "observed_catalog",
            "status": (
                "UNKNOWN" if observed_status == "UNKNOWN" else
                ("FAIL" if observed_status == "FAIL" else ("PASS" if observed is not None else "NOT_RUN"))
            ),
            "violations": len(pair_results["expected_observed"]["violations"]) + len(pair_results["reproduced_observed"]["violations"]),
            "evidence": observed_fp[:16] if observed_fp else None,
        },
        {
            "id": "live_inspection",
            "status": (
                "NOT_RUN" if live_meta["status"] == "NOT_RUN" else
                ("UNKNOWN" if live_meta["status"] in ("UNKNOWN", "BLOCKED") else live_meta["status"])
            ),
            "violations": 0,
            "evidence": live_meta.get("reason"),
        },
    ]

    evidence: list[dict[str, Any]] = []
    for entry in registry:
        evidence.append({
            "kind": "migration_sql",
            "reference": entry["evidence_ref"],
            "sha256": entry["content_sha256"],
        })
    if expected is not None:
        evidence.append({
            "kind": "catalog_expected",
            "reference": f"expected:{expected_source}:schema_version={expected.get('schema_version') or 'UNKNOWN'}",
            "sha256": expected_fp,
        })
    if reproduced is not None:
        evidence.append({
            "kind": "catalog_reproduced",
            "reference": f"reproduced:schema_version={reproduced.get('schema_version') or 'UNKNOWN'}",
            "sha256": reproduced_fp,
        })
    if observed is not None:
        evidence.append({
            "kind": "catalog_observed",
            "reference": f"observed:{observed_source}:schema_version={observed.get('schema_version') or 'UNKNOWN'}",
            "sha256": observed_fp,
        })
    if live_meta["requested"]:
        evidence.append({
            "kind": "live_inspection",
            "reference": f"psql_read_only:{live_meta['status']}:{live_meta.get('reason') or 'ok'}",
            "sha256": None,
        })
    if approvals_list:
        evidence.append({
            "kind": "approvals",
            "reference": f"approvals:provided={len(approvals_list)}:used={len(used_approvals_out)}:invalid={len(invalid_approvals)}",
            "sha256": None,
        })
    dedup_evidence: dict[tuple[Any, ...], dict[str, Any]] = {}
    for item in evidence:
        dedup_evidence.setdefault((item["kind"], item["reference"], item["sha256"]), item)
    evidence_out = [dedup_evidence[k] for k in sorted(dedup_evidence, key=lambda k: (k[0], k[1], k[2] or ""))]
    if not evidence_out:
        evidence_out = [{"kind": "input", "reference": "no-sql-or-catalog-input", "sha256": None}]

    notes: list[str] = [
        "static SQL analysis only; no SQL was executed against PostgreSQL",
    ]
    if profile_doc["profile"] == "financial-postgres":
        notes.append(
            "financial-postgres rules encode policy concepts from verified X2B mechanisms; "
            "no verification on X2B, Stage or production is claimed"
        )
    if not migrations and expected is None:
        notes.append("no migrations or expected catalog provided")
    if reproduced is None:
        notes.append("reproduced catalog not provided")
    if observed is None:
        if live_meta["requested"]:
            notes.append(f"live read-only inspection unavailable: {live_meta['status']}")
        else:
            notes.append("observed catalog not inspected; live DB was not queried")
    if live_meta["requested"] and live_meta["status"] != "PASS":
        notes.append("live evidence is NOT_RUN/UNKNOWN and is not PASS")
    notes = _dedup_strings(notes)

    scope = {
        "mode": scope_mode,
        "live_execution_performed": False,
        "live_db_mutated": False,
        "financial_rules_are_policy_only": True,
    }

    receipt = {
        "schema": RECEIPT_SCHEMA,
        "kind": "receipt",
        "profile": profile_doc["profile"],
        "profile_schema": profile_doc["schema"],
        "generated_at_utc": timestamp,
        "observed_at_utc": timestamp,
        "project": project or "UNRESOLVED",
        "repo": str(repo) if repo is not None else "UNRESOLVED",
        "source_sha": _sha40_or_unresolved(source_sha_out),
        "baseline_sha": _sha40_or_unresolved(baseline_sha_out),
        "status": status,
        "verdict": verdict,
        "scope": scope,
        "registry": registry,
        "migration_validation": migration_validation,
        "upgrade_compatibility": upgrade_compat,
        "catalogs": {
            "expected": _catalog_state(expected, expected_status, expected_source if expected is not None else "none", expected_path),
            "reproduced": _catalog_state(reproduced, reproduced_status, "reproduced_snapshot" if reproduced is not None else "none", reproduced_path),
            "observed": _catalog_state(observed, observed_status, observed_source if observed is not None else "none", observed_path),
        },
        "catalog_fingerprint": {
            "algorithm": "sha256",
            "catalog_schema": CATALOG_SCHEMA,
            "expected": expected_fp,
            "reproduced": reproduced_fp,
            "observed": observed_fp,
            "match": {
                "expected_reproduced": (
                    pair_results["expected_reproduced"]["status"] == "PASS"
                    if expected is not None and reproduced is not None else None
                ),
                "expected_observed": (
                    pair_results["expected_observed"]["status"] == "PASS"
                    if expected is not None and observed is not None else None
                ),
                "reproduced_observed": (
                    pair_results["reproduced_observed"]["status"] == "PASS"
                    if reproduced is not None and observed is not None else None
                ),
            },
        },
        "checks": checks,
        "violations": normalized_violations,
        "live_inspection": live_meta,
        "approvals": {
            "provided": len(approvals_list),
            "used": used_approvals_out,
            "invalid": sorted(set(invalid_approvals)),
        },
        "evidence": evidence_out,
        "notes": notes,
    }
    return receipt


def replay_migrations(
    migrations: Any,
    profile: str | Mapping[str, Any] = "generic-postgres",
    *, approvals: Any = None,
    base_catalog: Any = None,
    schema_version: str | None = None,
    repo: Path | str | None = None,
    source_sha: str | None = None,
    baseline_sha: str | None = None,
    project: str = "UNRESOLVED",
    affected_api_contracts: Sequence[str] | None = None,
    affected_tasks: Sequence[str] | None = None,
    affected_agents: Sequence[str] | None = None,
    observed_at: str | None = None,
    manifest: Any = None,
    manifest_path: Path | str | None = None,
) -> dict[str, Any]:
    """Static migration replay/validation receipt (never executes SQL)."""
    profile_doc = _resolve_profile(profile)
    pre_violations: list[dict[str, Any]] = []
    approvals_list: list[dict[str, Any]] = []
    try:
        approvals_list = load_approvals(approvals)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        pre_violations.append(_violation(
            "APPROVALS_INVALID", "CRITICAL", "approvals", "migration_rules.destructive_change.approvals",
            f"cannot load approvals: {type(exc).__name__}",
        ))
    migrations_list, discovery_violations, manifest_metadata = _resolve_migration_input(
        migrations, manifest=manifest, manifest_path=manifest_path,
        profile_doc=profile_doc, repo=repo,
    )
    base_catalog_raw = _load_base_catalog(base_catalog, None)
    return _evaluate_core(
        profile_doc, migrations_list, discovery_violations,
        manifest_metadata=manifest_metadata, approvals=approvals_list,
        base_catalog_raw=base_catalog_raw, schema_version=schema_version,
        repo=repo, source_sha=source_sha, baseline_sha=baseline_sha,
        project=project, affected_api_contracts=affected_api_contracts,
        affected_tasks=affected_tasks, affected_agents=affected_agents,
        observed_at=observed_at, allow_static_pass=True,
        require_observed_catalog=False, pre_violations=pre_violations,
    )


def evaluate_governance(
    profile: str | Mapping[str, Any] = "generic-postgres",
    *, migrations: Any = None,
    migrations_dir: Path | str | None = None,
    manifest: Any = None,
    manifest_path: Path | str | None = None,
    base_catalog: Any = None,
    base_sql: Any = None,
    expected_catalog: Any = None,
    reproduced_catalog: Any = None,
    observed_catalog: Any = None,
    approvals: Any = None,
    schema_version: str | None = None,
    repo: Path | str | None = None,
    source_sha: str | None = None,
    baseline_sha: str | None = None,
    project: str = "UNRESOLVED",
    affected_api_contracts: Sequence[str] | None = None,
    affected_tasks: Sequence[str] | None = None,
    affected_agents: Sequence[str] | None = None,
    observed_at: str | None = None,
    dsn: str | None = None,
    require_live: bool = False,
    require_observed_catalog: bool = False,
    schema_version_table: str | None = None,
) -> dict[str, Any]:
    """Evaluate SQL migrations, catalog snapshots and optional read-only live DB."""
    profile_doc = _resolve_profile(profile)
    pre_violations: list[dict[str, Any]] = []
    approvals_list: list[dict[str, Any]] = []
    try:
        approvals_list = load_approvals(approvals)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        pre_violations.append(_violation(
            "APPROVALS_INVALID", "CRITICAL", "approvals",
            "migration_rules.destructive_change.approvals",
            f"cannot load approvals: {type(exc).__name__}",
        ))
    migrations_list, discovery_violations, manifest_metadata = _resolve_migration_input(
        migrations, migrations_dir=migrations_dir, manifest=manifest,
        manifest_path=manifest_path, profile_doc=profile_doc, repo=repo,
    )
    if schema_version is None and manifest_metadata.get("schema_version") is not None:
        schema_version = str(manifest_metadata["schema_version"])
    try:
        base_catalog_raw = _load_base_catalog(base_catalog, base_sql)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        base_catalog_raw = None
        pre_violations.append(_violation(
            "BASE_CATALOG_INVALID", "CRITICAL", "base_catalog", "compatibility.base",
            f"cannot load base catalog/SQL: {type(exc).__name__}",
        ))
    return _evaluate_core(
        profile_doc, migrations_list, discovery_violations,
        manifest_metadata=manifest_metadata, approvals=approvals_list,
        base_catalog_raw=base_catalog_raw, schema_version=schema_version,
        expected_catalog_input=expected_catalog,
        reproduced_catalog_input=reproduced_catalog,
        observed_catalog_input=observed_catalog,
        dsn=dsn, require_live=require_live,
        require_observed_catalog=require_observed_catalog,
        repo=repo, source_sha=source_sha, baseline_sha=baseline_sha,
        project=project, affected_api_contracts=affected_api_contracts,
        affected_tasks=affected_tasks, affected_agents=affected_agents,
        observed_at=observed_at, allow_static_pass=True,
        schema_version_table=schema_version_table,
        pre_violations=pre_violations,
    )


def check_upgrade_compatibility(
    base: Any,
    candidate: Any,
    profile: str | Mapping[str, Any] = "generic-postgres",
    *, base_schema_version: str | None = None,
    target_schema_version: str | None = None,
    repo: Path | str | None = None,
    approvals: Any = None,
    observed_at: str | None = None,
) -> dict[str, Any]:
    """Static upgrade compatibility check from supported base to candidate."""
    profile_doc = _resolve_profile(profile)
    if isinstance(base, Mapping) and any(k in base for k in ("tables", "objects", "functions", "grants")):
        base_catalog = normalize_catalog(base)
    elif isinstance(base, (str, Path)) and (Path(str(base)).suffix.lower() == ".json") and Path(str(base)).is_file():
        base_catalog = normalize_catalog(base)
    elif isinstance(base, (str, Path)) and Path(str(base)).is_file():
        sql = Path(str(base)).read_text(encoding="utf-8")
        state = _new_state("public", base_schema_version)
        _apply_sql_state(state, sql, path=str(base), schema="public")
        base_catalog = _state_to_catalog(state, base_schema_version)
    elif isinstance(base, (str, Path)):
        sql = str(base)
        state = _new_state("public", base_schema_version)
        _apply_sql_state(state, sql, path="<base_sql>", schema="public")
        base_catalog = _state_to_catalog(state, base_schema_version)
    else:
        raise ValueError("unsupported base input for upgrade compatibility")
    if base_schema_version is not None:
        base_catalog = copy.deepcopy(base_catalog)
        base_catalog["schema_version"] = base_schema_version
    migrations_list: list[MigrationFile] = []
    discovery_violations: list[dict[str, Any]] = []
    manifest_metadata: dict[str, Any] = {}
    if isinstance(candidate, Mapping) and any(k in candidate for k in ("tables", "objects", "functions", "grants")):
        target_catalog = normalize_catalog(candidate)
        if target_schema_version is not None:
            target_catalog = copy.deepcopy(target_catalog)
            target_catalog["schema_version"] = target_schema_version
        target_revision = target_schema_version or target_catalog.get("schema_version")
        upgrade_violations = _upgrade_violations(
            base_catalog, target_catalog, profile_doc, type_changes=[], unsafe_changes=[],
            base_revision=base_catalog.get("schema_version"), target_revision=target_revision,
        )
        upgrade = {
            "status": "FAIL" if upgrade_violations else "PASS",
            "configured": True,
            "base_revision": base_catalog.get("schema_version"),
            "target_revision": target_revision,
            "base_schema_version": base_catalog.get("schema_version"),
            "target_schema_version": target_catalog.get("schema_version"),
            "base_fingerprint": _normalized_fp(base_catalog),
            "target_fingerprint": _normalized_fp(target_catalog),
            "violation_codes": sorted({v["code"] for v in upgrade_violations}),
        }
        return {
            "schema": SCHEMA,
            "kind": "upgrade-compatibility",
            "profile": profile_doc["profile"],
            "status": upgrade["status"],
            "base_revision": upgrade["base_revision"],
            "target_revision": upgrade["target_revision"],
            "base_fingerprint": upgrade["base_fingerprint"],
            "target_fingerprint": upgrade["target_fingerprint"],
            "violations": _normalize_violations(upgrade_violations),
            "upgrade_violations": _normalize_violations(upgrade_violations),
            "base_catalog": base_catalog,
            "target_catalog": target_catalog,
        }
    approvals_list: list[dict[str, Any]] = []
    try:
        approvals_list = load_approvals(approvals)
    except (ValueError, OSError, json.JSONDecodeError):
        approvals_list = []
    migrations_list, discovery_violations, manifest_metadata = _resolve_migration_input(
        candidate, profile_doc=profile_doc, repo=repo,
    )
    static = _run_static(
        profile_doc, migrations_list, approvals=approvals_list,
        base_catalog=base_catalog, schema_version=target_schema_version,
        repo=repo, source_sha=None, baseline_sha=None,
        manifest_metadata=manifest_metadata,
        discovery_violations=discovery_violations,
    )
    target_catalog = static["expected_catalog"]
    upgrade = static["upgrade_compatibility"]
    if target_schema_version is not None:
        target_catalog = copy.deepcopy(target_catalog)
        target_catalog["schema_version"] = target_schema_version
        upgrade = dict(upgrade)
        upgrade["target_schema_version"] = target_schema_version
        upgrade["target_revision"] = upgrade.get("target_revision") or target_schema_version
        upgrade["target_fingerprint"] = _normalized_fp(target_catalog)
    upgrade_violations = [
        v for v in static["violations"]
        if v["rule"].startswith("compatibility.") or v["code"].startswith("UPGRADE_")
    ]
    return {
        "schema": SCHEMA,
        "kind": "upgrade-compatibility",
        "profile": profile_doc["profile"],
        "status": upgrade["status"],
        "base_revision": upgrade["base_revision"],
        "target_revision": upgrade["target_revision"],
        "base_fingerprint": upgrade["base_fingerprint"],
        "target_fingerprint": upgrade.get("target_fingerprint"),
        "violations": _normalize_violations(upgrade_violations),
        "upgrade_violations": _normalize_violations(upgrade_violations),
        "base_catalog": base_catalog,
        "target_catalog": target_catalog,
    }


def receipt_exit_code(receipt: Mapping[str, Any]) -> int:
    status = str(receipt.get("status", "UNKNOWN"))
    if status == "PASS":
        return EXIT_PASS
    if status == "FAIL":
        return EXIT_FAIL
    return EXIT_INCOMPLETE


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="database_governance.py",
        description="AlphaDev database governance validator (static SQL/catalog; optional read-only psql probe).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_profile = sub.add_parser("profile", help="print a built-in database governance profile")
    p_profile.add_argument("--name", default="generic-postgres")
    p_profile.add_argument("--output", type=Path)

    p_fp = sub.add_parser("fingerprint", help="normalize a catalog JSON snapshot and print its fingerprint")
    p_fp.add_argument("--catalog", required=True, type=Path)

    p_validate = sub.add_parser("validate", help="validate migrations/catalogs and emit a governance receipt")
    p_validate.add_argument("--profile", default="generic-postgres")
    p_validate.add_argument("--migrations-dir", type=Path)
    p_validate.add_argument("--manifest", type=Path)
    p_validate.add_argument("--approvals", type=Path)
    p_validate.add_argument("--base-catalog", type=Path)
    p_validate.add_argument("--base-sql", type=Path)
    p_validate.add_argument("--expected-catalog", type=Path)
    p_validate.add_argument("--reproduced-catalog", type=Path)
    p_validate.add_argument("--observed-catalog", type=Path)
    p_validate.add_argument("--dsn", default=None,
                            help="explicit DSN for read-only psql catalog inspection; never stored or echoed")
    p_validate.add_argument("--require-live", action="store_true")
    p_validate.add_argument("--require-observed", action="store_true",
                            help="require reproduced/observed or live catalog evidence before PASS")
    p_validate.add_argument("--schema-version")
    p_validate.add_argument("--schema-version-table", default=None)
    p_validate.add_argument("--repo", type=Path)
    p_validate.add_argument("--source-sha")
    p_validate.add_argument("--baseline-sha")
    p_validate.add_argument("--project", default="UNRESOLVED")
    p_validate.add_argument("--affected-api-contract", action="append", default=None)
    p_validate.add_argument("--affected-task", action="append", default=None)
    p_validate.add_argument("--affected-agent", action="append", default=None)
    p_validate.add_argument("--observed-at")
    p_validate.add_argument("--output", type=Path)
    return parser


def _emit_json(data: Any, output: Path | None = None) -> None:
    text = json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    sys.stdout.write(text)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "profile":
            profile = get_profile(args.name)
            _emit_json(profile, args.output)
            return EXIT_PASS
        if args.command == "fingerprint":
            normalized = normalize_catalog(args.catalog)
            _emit_json({
                "schema": CATALOG_SCHEMA,
                "algorithm": "sha256",
                "fingerprint": catalog_fingerprint(normalized),
                "counts": catalog_counts(normalized),
                "schema_version": normalized.get("schema_version"),
            })
            return EXIT_PASS
        if args.command == "validate":
            receipt = evaluate_governance(
                args.profile,
                migrations_dir=args.migrations_dir,
                manifest_path=args.manifest,
                approvals=args.approvals,
                base_catalog=args.base_catalog,
                base_sql=args.base_sql,
                expected_catalog=args.expected_catalog,
                reproduced_catalog=args.reproduced_catalog,
                observed_catalog=args.observed_catalog,
                dsn=args.dsn,
                require_live=args.require_live,
                require_observed_catalog=args.require_observed,
                schema_version=args.schema_version,
                schema_version_table=args.schema_version_table,
                repo=args.repo,
                source_sha=args.source_sha,
                baseline_sha=args.baseline_sha,
                project=args.project,
                affected_api_contracts=args.affected_api_contract,
                affected_tasks=args.affected_task,
                affected_agents=args.affected_agent,
                observed_at=args.observed_at,
            )
            _emit_json(receipt, args.output)
            return receipt_exit_code(receipt)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        error = {
            "schema": SCHEMA,
            "kind": "error",
            "status": "BLOCKED",
            "error_code": type(exc).__name__,
            "message": str(exc)[:300],
        }
        sys.stderr.write(json.dumps(error, sort_keys=True) + "\n")
        return EXIT_INCOMPLETE
    return EXIT_INCOMPLETE


if __name__ == "__main__":
    raise SystemExit(main())


