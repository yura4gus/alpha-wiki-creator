#!/usr/bin/env python3
"""Git-native canonical contract discovery, validation, compatibility diff and verification.

Read-only, deterministic, stdlib-first implementation of the AlphaDev V4
canon/contract registry (AD-02-CONTRACT). Git is authoritative; a registry is a
derived index containing pointers and hashes only -- never file bodies, secret
values or environment data.

Capabilities
------------
* ``discover``: walk a Git working tree read-only, classify supported contract
  files, hash exact content/blob bytes, record HEAD SHA and emit a deterministic
  ``alphadev.canon-registry/1`` document.
* ``validate``: structural validation of JSON Schema documents, OpenAPI 3.x and
  basic AsyncAPI documents, YAML policies (when PyYAML is importable, or
  JSON-compatible YAML via stdlib), SQL/migration presence, ADR metadata and
  AGENTS.md presence; source references and optional client bindings are checked.
* ``diff``: explicit OpenAPI 3.x compatibility rules and JSON Schema/AsyncAPI
  event compatibility rules with policy-gated additive changes.
* ``verify``: verify registry source references against exact Git HEAD, content
  SHA-256 and blob hashes, ``path@sha`` evidence references, generated-client
  ``generated_from`` metadata and scoped exceptions.

Exit codes: 0 = PASS/PARTIAL, 1 = FAIL, 2 = BLOCKED/usage/input error.
No network calls, no writes, no external dependencies beyond optional PyYAML.
"""

from __future__ import annotations

import argparse
import copy
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]

REGISTRY_SCHEMA = "alphadev.canon-registry/1"
RECEIPT_SCHEMA = "alphadev.canon-registry-receipt/1"
DIFF_SCHEMA = "alphadev.canon-registry-diff/1"
OWNERSHIP_OVERLAY_SCHEMA = "alphadev.canon-ownership/1"
OWNERSHIP_OVERLAY_VERSION = 1
DEFAULT_OWNERSHIP_OVERLAY = "governance/canon-ownership.json"
SCHEMA_VERSION = 1
GENERATOR = {"name": "tools/canon_registry.py", "version": "1", "read_only": True}

CONTRACT_TYPES = (
    "yaml_policy",
    "openapi",
    "asyncapi",
    "event_schema",
    "json_schema",
    "sql_schema",
    "migration",
    "adr",
    "agents_standard",
    "coverage_policy",
    "other",
)
CONTRACT_TYPE_SET = frozenset(CONTRACT_TYPES)
OWNER_STATUSES = ("EXPLICIT", "UNKNOWN")
CONSUMERS_STATUSES = ("EXPLICIT", "UNRESOLVED", "UNKNOWN")
ENFORCEMENT_STATUSES = ("ENFORCED", "PARTIAL", "NOT_ENFORCED", "UNKNOWN")
RECEIPT_STATUSES = ("PASS", "FAIL", "PARTIAL", "BLOCKED", "NOT_RUN", "UNKNOWN")
METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
JSON_SCHEMA_TYPES = ("object", "array", "string", "number", "integer", "boolean", "null")
OPENAPI_TYPES = ("object", "array", "string", "number", "integer", "boolean", "null")

MAX_FILE_BYTES = 1_048_576
MAX_TEXT_META = 200

DEFAULT_EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".worktrees",
        ".worktree",
        ".venv",
        "venv",
        "env",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".cache",
        ".tox",
        ".nox",
        "dist",
        "build",
        "coverage",
        "htmlcov",
        ".next",
        ".nuxt",
        ".turbo",
        "target",
        "vendor",
        "outputs",
    }
)
DEFAULT_EXCLUDED_PREFIXES = (
    ".alpha-wiki/runtime",
    ".alpha-wiki/maintenance",
    "tests/fixtures",
    "test/fixtures",
)
ARCHITECTURE_POLICY_FILES = frozenset(
    {
        "architecture/dependency-baseline.json",
        "architecture/module-boundaries.json",
        "architecture/profile.json",
        "architecture/solid-policy.json",
    }
)
AGENT_POLICY_FILES = frozenset(
    {
        "agents/model-registry.json",
        "agents/roles.json",
    }
)
AGENT_STANDARD_DOCS = frozenset(
    {
        "docs/architecture/V8-AGENT-ENGINEERING-STANDARD.md",
    }
)

SECRET_DIR_NAMES = frozenset({".ssh", ".aws", ".gnupg", ".kube", ".docker"})
SECRET_NAME_PATTERNS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.crt",
    "*.cer",
    "*.jks",
    "*.keystore",
    "id_rsa*",
    "id_ed25519*",
    "id_dsa*",
    "id_ecdsa*",
    ".npmrc",
    ".pypirc",
    ".netrc",
    ".htpasswd",
    "credentials*",
    "*credential*",
    "*secret*",
    "*password*",
    "*passwd*",
    "*.token",
    "token*.json",
    "service-account*.json",
)
SECRET_TEXT_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:sk|rk)-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bASIA[0-9A-Z]{16}\b"),
    re.compile(
        r"(?i)\b(?:api[_-]?key|secret|password|passwd|access[_-]?token|auth[_-]?token|private[_-]?key)"
        r"\s*[:=]\s*['\"]?(?!\$\{|<|\$)[A-Za-z0-9_./+=-]{16,}"
    ),
    re.compile(r"(?i)[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]{8,}@"),
)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_DATE_TIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NO_DEPENDENCIES = object()


class CanonRegistryError(Exception):
    """Base error for invalid registry operations or usage."""


class UsageError(CanonRegistryError):
    """Invalid CLI/API input."""


class DependencyMissingError(CanonRegistryError):
    """A requested validation requires an unavailable optional dependency."""


class _DuplicateKeyError(ValueError):
    def __init__(self, key: Any) -> None:
        self.key = key
        super().__init__(f"duplicate key {key!r}")


class _DuplicateJSONKeyError(ValueError):
    def __init__(self, key: str) -> None:
        self.key = key
        super().__init__(f"duplicate JSON key {key!r}")


class _YamlDuplicateKeyError(ValueError):
    def __init__(self, key: str, line: int, column: int) -> None:
        self.key = key
        self.line = line
        self.column = column
        super().__init__(f"duplicate YAML key {key!r} at line {line} column {column}")


class _YamlKeyTypeError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Small generic helpers


def _sanitize_text(text: str, limit: int = 500) -> str:
    text = "".join(ch if ch >= " " and ch != "\x7f" else " " for ch in str(text))
    text = " ".join(text.split())
    for pattern in SECRET_TEXT_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    if len(text) > limit:
        text = text[: limit - 15].rstrip() + " ...[truncated]"
    return text


def _safe_metadata_text(value: Any, limit: int = MAX_TEXT_META) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        value = str(value)
    if not isinstance(value, str):
        return None
    text = " ".join(value.strip().split())
    if not text or len(text) > limit:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return None
    if any(pattern.search(text) for pattern in SECRET_TEXT_PATTERNS):
        return None
    return text


def _looks_secret_text(text: str) -> bool:
    return any(pattern.search(text) for pattern in SECRET_TEXT_PATTERNS)


def _is_secret_path(rel_path: str) -> bool:
    if any(pattern.search(rel_path) for pattern in SECRET_TEXT_PATTERNS):
        return True
    parts = rel_path.split("/")
    if any(part.lower() in SECRET_DIR_NAMES for part in parts[:-1]):
        return True
    name = parts[-1].lower()
    return any(fnmatch.fnmatch(name, pattern) for pattern in SECRET_NAME_PATTERNS)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def git_blob_sha(data: bytes) -> str:
    header = f"blob {len(data)}\0".encode("ascii")
    # Git object IDs are SHA-1 for this hashing purpose; not a security primitive.
    try:
        hasher = hashlib.sha1(usedforsecurity=False)
    except TypeError:
        hasher = hashlib.sha1()
    hasher.update(header)
    hasher.update(data)
    return hasher.hexdigest()


def contract_id_for(project_id: str, repository_id: str, source_path: str) -> str:
    seed = f"{project_id}\0{repository_id}\0{source_path}".encode("utf-8")
    return "canon-" + hashlib.sha256(seed).hexdigest()[:16]


def _canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_timestamp(value: Any) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timestamp must be a non-empty string")
    text = value.strip()
    if _DATE_RE.fullmatch(text):
        dt = datetime.strptime(text, "%Y-%m-%d").replace(
            hour=23, minute=59, second=59, tzinfo=timezone.utc
        )
        return dt
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        raise ValueError("timestamp must include UTC offset or Z")
    return dt.astimezone(timezone.utc)


def normalize_timestamp(value: str | None, *, field: str = "observed_at") -> str:
    if value is None:
        return utc_now()
    try:
        dt = _parse_timestamp(value)
    except (ValueError, TypeError) as exc:
        raise UsageError(f"{field} must be a valid UTC ISO-8601 timestamp: {exc}") from exc
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_sha(value: Any, field: str, *, allow_none: bool = True) -> str | None:
    if value is None and allow_none:
        return None
    if not isinstance(value, str) or not _SHA40_RE.fullmatch(value):
        raise UsageError(f"{field} must be a 40-character lowercase hexadecimal SHA")
    return value


def _validate_relative_path(value: Any, field: str = "source_path") -> str:
    if not isinstance(value, str) or not value:
        raise UsageError(f"{field} must be a non-empty repository-relative path")
    if len(value) > 400 or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise UsageError(f"{field} contains invalid characters")
    if value.startswith(("/", "~", "\\")) or re.match(r"^[A-Za-z]:", value):
        raise UsageError(f"{field} must be repository-relative")
    if "\\" in value or "//" in value:
        raise UsageError(f"{field} must use normalized POSIX separators")
    parts = value.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise UsageError(f"{field} contains an empty, current or parent segment")
    return value


def _excluded_rel(rel_dir: str) -> bool:
    if not rel_dir:
        return False
    for prefix in DEFAULT_EXCLUDED_PREFIXES:
        if rel_dir == prefix or rel_dir.startswith(prefix + "/"):
            return True
    return False


# ---------------------------------------------------------------------------
# Git read-only helpers


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


def _run_git(
    root: Path,
    args: Sequence[str],
    *,
    check: bool = True,
    text: bool = True,
) -> subprocess.CompletedProcess:
    cmd = ["git", "--no-optional-locks", "-C", str(root), *args]
    try:
        completed = subprocess.run(
            cmd,
            check=False,
            capture_output=True,
            text=text,
            encoding="utf-8" if text else None,
            env=_git_env(),
        )
    except OSError as exc:
        raise CanonRegistryError(f"cannot execute git: {exc}") from exc
    if check and completed.returncode != 0:
        stderr = completed.stderr
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", errors="replace")
        detail = _sanitize_text((stderr or "").strip().splitlines()[-1] if stderr else "")
        raise CanonRegistryError(f"git command failed: {detail or 'unknown error'}")
    return completed


def git_head_info(root: Path | str) -> tuple[Path, str, dict[str, str]]:
    """Return (repository_toplevel, HEAD commit SHA, HEAD path -> blob SHA)."""
    candidate = Path(root)
    if not candidate.exists():
        raise CanonRegistryError(f"repository path does not exist: {candidate}")
    if not candidate.is_dir():
        raise CanonRegistryError(f"repository path is not a directory: {candidate}")
    toplevel_proc = _run_git(candidate, ["rev-parse", "--show-toplevel"], check=False)
    if toplevel_proc.returncode != 0:
        detail = _sanitize_text((toplevel_proc.stderr or "").strip().splitlines()[-1] if toplevel_proc.stderr else "")
        raise CanonRegistryError(f"not a git repository: {candidate} ({detail or 'git error'})")
    toplevel = Path(toplevel_proc.stdout.strip()).resolve()
    head_proc = _run_git(toplevel, ["rev-parse", "--verify", "HEAD^{commit}"], check=False)
    if head_proc.returncode != 0:
        raise CanonRegistryError("repository has no HEAD commit")
    head_sha = head_proc.stdout.strip()
    if not _SHA40_RE.fullmatch(head_sha):
        raise CanonRegistryError("git returned an invalid HEAD SHA")
    tree_proc = _run_git(
        toplevel,
        ["ls-tree", "-r", "-z", "--full-tree", "HEAD"],
        check=True,
        text=False,
    )
    head_blobs: dict[str, str] = {}
    raw = tree_proc.stdout
    if isinstance(raw, str):
        raw = raw.encode("utf-8", errors="surrogateescape")
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        meta, sep, path_bytes = entry.partition(b"\t")
        if not sep:
            continue
        parts = meta.split()
        if len(parts) < 3 or parts[1] != b"blob":
            continue
        path = path_bytes.decode("utf-8", errors="surrogateescape")
        head_blobs[path] = parts[2].decode("ascii")
    return toplevel, head_sha, head_blobs


# ---------------------------------------------------------------------------
# JSON/YAML loaders and source classification


def _pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateJSONKeyError(key)
        result[key] = value
    return result


def _json_loads_unique(text: str) -> Any:
    return json.loads(text, object_pairs_hook=_pairs_hook)


def _import_yaml() -> Any | None:
    try:
        import yaml  # type: ignore
    except Exception:
        return None
    return yaml


def _yaml_load_unique(yaml_module: Any, text: str, source_path: str = "") -> Any:
    class UniqueKeyLoader(yaml_module.SafeLoader):
        pass

    def construct_mapping(loader: Any, node: Any, deep: bool = False) -> dict[Any, Any]:
        loader.flatten_mapping(node)
        mapping: dict[Any, Any] = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node, deep=deep)
            try:
                hash(key)
            except TypeError as exc:
                raise yaml_module.constructor.ConstructorError(
                    None,
                    None,
                    "found an unhashable mapping key",
                    key_node.start_mark,
                ) from exc
            if key in mapping:
                raise _YamlDuplicateKeyError(
                    str(key),
                    key_node.start_mark.line + 1,
                    key_node.start_mark.column + 1,
                )
            mapping[key] = loader.construct_object(value_node, deep=deep)
        return mapping

    UniqueKeyLoader.add_constructor(
        yaml_module.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
        construct_mapping,
    )
    return yaml_module.load(text, Loader=UniqueKeyLoader)


def _format_yaml_error(yaml_module: Any, exc: Exception) -> str:
    problem = getattr(exc, "problem", None)
    context = getattr(exc, "context", None)
    mark = getattr(exc, "problem_mark", None)
    if problem is None:
        return _sanitize_text(str(exc) or type(exc).__name__)
    message = f"{problem}" if not context else f"{context}: {problem}"
    if mark is not None:
        message += f" at line {mark.line + 1} column {mark.column + 1}"
    return _sanitize_text(message)


def yaml_available() -> bool:
    return _import_yaml() is not None


def _json_error_violation(
    source_path: str,
    exc: Exception,
    *,
    code: str = "JSON_INVALID",
    rule: str = "json-syntax",
) -> dict:
    if isinstance(exc, _DuplicateJSONKeyError):
        return _violation(
            "JSON_DUPLICATE_KEY",
            "ERROR",
            source_path,
            rule,
            f"duplicate JSON key {exc.key!r}",
            [source_path],
        )
    if isinstance(exc, json.JSONDecodeError):
        return _violation(
            "JSON_INVALID",
            "ERROR",
            source_path,
            rule,
            f"invalid JSON: {exc.msg} at line {exc.lineno} column {exc.colno}",
            [f"{source_path}:{exc.lineno}:{exc.colno}"],
        )
    return _violation(code, "ERROR", source_path, rule, f"invalid JSON: {_sanitize_text(str(exc))}", [source_path])


def _load_json_document(text: str, source_path: str) -> tuple[Any | None, list[dict]]:
    try:
        return _json_loads_unique(text), []
    except (json.JSONDecodeError, _DuplicateJSONKeyError) as exc:
        return None, [_json_error_violation(source_path, exc)]


def _load_yaml_document(
    text: str,
    source_path: str,
    *,
    rule: str = "yaml-policy-syntax",
) -> tuple[Any | None, list[dict]]:
    stripped = text.lstrip("\ufeff \t\r\n")
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            return _json_loads_unique(text), []
        except _DuplicateJSONKeyError as exc:
            return None, [
                _violation(
                    "YAML_DUPLICATE_KEY",
                    "ERROR",
                    source_path,
                    rule,
                    f"duplicate YAML key {exc.key!r} (JSON-compatible YAML)",
                    [source_path],
                )
            ]
        except json.JSONDecodeError as exc:
            return None, [
                _violation(
                    "YAML_INVALID",
                    "ERROR",
                    source_path,
                    rule,
                    f"invalid YAML/JSON subset: {exc.msg} at line {exc.lineno} column {exc.colno}",
                    [f"{source_path}:{exc.lineno}:{exc.colno}"],
                )
            ]
    yaml_module = _import_yaml()
    if yaml_module is None:
        return None, [
            _violation(
                "DEPENDENCY_MISSING",
                "ERROR",
                source_path,
                rule,
                "PyYAML ('yaml') is not importable; cannot validate non-JSON YAML document; "
                "install PyYAML or provide JSON-compatible YAML",
                [source_path, "dependency=PyYAML"],
            )
        ]
    try:
        doc = _yaml_load_unique(yaml_module, text, source_path)
    except _YamlDuplicateKeyError as exc:
        return None, [
            _violation(
                "YAML_DUPLICATE_KEY",
                "ERROR",
                source_path,
                rule,
                f"duplicate YAML key {exc.key!r} at line {exc.line} column {exc.column}",
                [f"{source_path}:{exc.line}:{exc.column}"],
            )
        ]
    except Exception as exc:  # PyYAML raises YAMLError subclasses
        return None, [
            _violation(
                "YAML_INVALID",
                "ERROR",
                source_path,
                rule,
                f"invalid YAML: {_format_yaml_error(yaml_module, exc)}",
                [source_path],
            )
        ]
    return doc, []


def _load_structured_document(
    text: str,
    source_path: str,
    *,
    json_path: bool,
    rule: str,
) -> tuple[Any | None, list[dict]]:
    if json_path:
        return _load_json_document(text, source_path)
    return _load_yaml_document(text, source_path, rule=rule)


def _field_metadata(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    preview = text[:8000]
    frontmatter = ""
    if preview.startswith("---"):
        match = re.search(r"\n---\s*(?:\n|$)", preview[3:])
        if match:
            frontmatter = preview[3 : 3 + match.start()]
            for line in frontmatter.splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    key_l = key.strip().lower().lstrip("-* ")
                    value_s = _safe_metadata_text(value.strip().strip("'\""))
                    if key_l in {"owner", "maintainer", "version", "revision", "status", "date", "deciders"} and value_s:
                        result.setdefault(key_l, value_s)
    patterns = (
        r"(?im)^\s*(?:[-*]\s*)?(?:\*\*)?(owner|maintainer|version|revision|status|date|deciders)(?:\*\*)?\s*:\s*(.+?)\s*$",
        r"(?im)^\s*--\s*(owner|version|migration)\s*:\s*(.+?)\s*$",
        r"(?im)^\s*#\s*(owner|version)\s*:\s*(.+?)\s*$",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, preview):
            key = match.group(1).lower()
            value = _safe_metadata_text(match.group(2).strip().strip("'\""))
            if value:
                result.setdefault(key, value)
    if "version" in result and not re.fullmatch(r"[A-Za-z0-9._-]+", result["version"]):
        result.pop("version", None)
    return result


def _adr_identifier(source_path: str, text: str) -> str | None:
    name = Path(source_path).name
    match = re.search(r"(?i)\bADR[-_ ]?(\d+)\b", name)
    if match:
        return f"ADR-{match.group(1)}"
    first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    match = re.search(r"(?i)\bADR[-_ ]?(\d+)\b", first_line)
    if match:
        return f"ADR-{match.group(1)}"
    return None


def _extract_consumers(raw: Any) -> tuple[list[str], str]:
    if isinstance(raw, str):
        value = raw.strip()
        if not value:
            return [], "UNRESOLVED"
        if value.upper() in {"UNRESOLVED", "UNKNOWN"}:
            return [], value.upper()
        safe = _safe_metadata_text(value)
        if safe:
            return [safe], "EXPLICIT"
        return [], "UNRESOLVED"
    if isinstance(raw, list):
        consumers: list[str] = []
        for item in raw:
            safe = _safe_metadata_text(item)
            if safe and safe not in consumers:
                consumers.append(safe)
        if consumers:
            return consumers[:100], "EXPLICIT"
        return [], "UNRESOLVED"
    if isinstance(raw, dict):
        status = str(raw.get("status", "")).upper()
        items = raw.get("items") if "items" in raw else raw.get("consumers")
        consumers = []
        if isinstance(items, list):
            for item in items:
                safe = _safe_metadata_text(item)
                if safe and safe not in consumers:
                    consumers.append(safe)
        if consumers:
            return consumers[:100], "EXPLICIT"
        if status in {"UNKNOWN", "UNRESOLVED"}:
            return [], status
        return [], "UNRESOLVED"
    return [], "UNRESOLVED"


def _extract_exception_policy(raw: Any) -> dict[str, Any]:
    default = {"status": "UNKNOWN", "policy_ref": None, "exceptions_allowed": None}
    if isinstance(raw, str):
        safe = _safe_metadata_text(raw)
        if not safe or safe.upper() == "UNKNOWN":
            return default
        return {"status": "DEFINED", "policy_ref": safe, "exceptions_allowed": None}
    if isinstance(raw, dict):
        ref = raw.get("policy_ref", raw.get("ref"))
        safe_ref = _safe_metadata_text(ref) if ref is not None else None
        allowed = raw.get("exceptions_allowed")
        if not isinstance(allowed, bool):
            allowed = None
        status = raw.get("status")
        if status == "DEFINED" or safe_ref or allowed is not None:
            return {
                "status": "DEFINED",
                "policy_ref": safe_ref,
                "exceptions_allowed": allowed,
            }
    return default


def _extract_metadata(
    contract_type: str,
    source_path: str,
    data: bytes,
) -> dict[str, Any]:
    owner: str | None = None
    version: str | None = None
    consumers: list[str] = []
    consumers_status = "UNRESOLVED"
    exception_policy = {"status": "UNKNOWN", "policy_ref": None, "exceptions_allowed": None}
    doc: Any | None = None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = ""
    suffix = Path(source_path).suffix.lower()
    if contract_type in {
        "openapi",
        "asyncapi",
        "json_schema",
        "event_schema",
        "yaml_policy",
        "coverage_policy",
    }:
        if suffix == ".json" or (suffix in {".yaml", ".yml"} and text.lstrip().startswith(("{", "["))):
            try:
                doc = _json_loads_unique(text)
            except Exception:
                doc = None
        elif suffix in {".yaml", ".yml"}:
            yaml_module = _import_yaml()
            if yaml_module is not None:
                try:
                    doc = _yaml_load_unique(yaml_module, text, source_path)
                except Exception:
                    doc = None
    info = doc.get("info") if isinstance(doc, dict) and isinstance(doc.get("info"), dict) else {}
    if isinstance(doc, dict):
        for candidate in (
            doc.get("x-owner"),
            doc.get("owner"),
            info.get("x-owner"),
            info.get("owner"),
            info.get("contact", {}).get("name") if isinstance(info.get("contact"), dict) else None,
        ):
            safe = _safe_metadata_text(candidate)
            if safe:
                owner = safe
                break
        for candidate in (doc.get("version"), doc.get("x-version"), info.get("version"), info.get("x-version")):
            safe = _safe_metadata_text(candidate)
            if safe:
                version = safe
                break
        raw_consumers = doc.get("x-consumers", doc.get("consumers"))
        if raw_consumers is None:
            raw_consumers = info.get("x-consumers", info.get("consumers"))
        consumers, consumers_status = _extract_consumers(raw_consumers)
        raw_policy = doc.get("exception_policy", doc.get("x-exception-policy"))
        if raw_policy is None:
            raw_policy = info.get("x-exception-policy")
        exception_policy = _extract_exception_policy(raw_policy)
    if owner is None or version is None or consumers_status != "EXPLICIT":
        meta = _field_metadata(text)
        if owner is None:
            owner = meta.get("owner") or meta.get("maintainer")
        if version is None:
            version = meta.get("version") or meta.get("revision")
        if contract_type == "adr" and version is None:
            version = _adr_identifier(source_path, text)
        if consumers_status != "EXPLICIT" and "consumers" in meta:
            consumers, consumers_status = _extract_consumers(meta["consumers"])
    if not owner:
        owner = "UNKNOWN"
    owner_status = "UNKNOWN" if owner == "UNKNOWN" else "EXPLICIT"
    if not version:
        version = "UNKNOWN"
    return {
        "owner": owner,
        "owner_status": owner_status,
        "version": version,
        "consumers": consumers,
        "consumers_status": consumers_status,
        "exception_policy": exception_policy,
    }


def _is_adr_path(rel_path: str) -> bool:
    lower = rel_path.lower()
    parts = lower.split("/")
    name = parts[-1]
    if any(part in {"adr", "adrs"} for part in parts[:-1]):
        return True
    return name.startswith(("adr-", "adr_")) or "-adr-" in name or "_adr_" in name


def _candidate_supported(rel_path: str) -> bool:
    lower = rel_path.lower()
    name = Path(lower).name
    suffix = Path(lower).suffix
    if rel_path in ARCHITECTURE_POLICY_FILES or rel_path in AGENT_POLICY_FILES:
        return True
    if rel_path in AGENT_STANDARD_DOCS:
        return True
    if suffix in {".yaml", ".yml", ".sql"} or name == ".coveragerc":
        return True
    if suffix == ".md":
        return name == "agents.md" or _is_adr_path(rel_path)
    if suffix == ".json":
        path_parts = set(lower.split("/")[:-1])
        if lower.startswith("contracts/") or path_parts & {
            "contracts",
            "schemas",
            "openapi",
            "asyncapi",
        }:
            return True
        return any(
            token in name
            for token in (
                "schema",
                "openapi",
                "swagger",
                "asyncapi",
                "contract",
                "event",
                "coverage",
                "codecov",
            )
        )
    return False


def _is_coverage_name(rel_path: str) -> bool:
    name = Path(rel_path).name.lower()
    if "coverage" in name or "codecov" in name or "coveralls" in name:
        return True
    return name in {".coveragerc"}


def _classify_file(rel_path: str, data: bytes) -> str | None:
    if rel_path in ARCHITECTURE_POLICY_FILES:
        # Architecture policies/profiles are JSON-compatible policy documents; the
        # registry classifies them as policy documents (not JSON Schema definitions).
        return "yaml_policy"
    if rel_path in AGENT_POLICY_FILES:
        # V8 agent role/model policy artifacts are JSON-compatible policy documents.
        return "yaml_policy"
    if rel_path in AGENT_STANDARD_DOCS:
        return "agents_standard"
    lower = rel_path.lower()
    name = Path(lower).name
    suffix = Path(lower).suffix
    if suffix == ".md":
        if name == "agents.md":
            return "agents_standard"
        if _is_adr_path(rel_path):
            return "adr"
        return None
    if suffix == ".sql":
        parts = lower.split("/")
        if "migration" in lower or any(part in {"migrations", "migration"} for part in parts[:-1]):
            return "migration"
        return "sql_schema"
    if name == ".coveragerc":
        return "coverage_policy"
    if suffix not in {".json", ".yaml", ".yml"}:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    doc: Any | None = None
    if suffix == ".json" or text.lstrip().startswith(("{", "[")):
        try:
            doc = _json_loads_unique(text)
        except Exception:
            doc = None
    elif suffix in {".yaml", ".yml"}:
        yaml_module = _import_yaml()
        if yaml_module is not None:
            try:
                doc = _yaml_load_unique(yaml_module, text, rel_path)
            except Exception:
                doc = None
    if suffix == ".json":
        if isinstance(doc, dict):
            if "openapi" in doc or "swagger" in doc:
                return "openapi"
            if "asyncapi" in doc:
                return "asyncapi"
            if "openapi" in name or "swagger" in name:
                return "openapi"
            if "asyncapi" in name:
                return "asyncapi"
            if "coverage" in name or "codecov" in name:
                return "coverage_policy"
            if doc.get("x-event-schema") is True or ("event" in name and "schema" in name):
                return "event_schema"
            if (
                name.endswith(".schema.json")
                or name == "schema.json"
                or lower.startswith("contracts/")
                or "$schema" in doc
                or "$defs" in doc
                or ("properties" in doc and "type" in doc)
                or "schema" in name
            ):
                return "json_schema"
        if "openapi" in name or "swagger" in name:
            return "openapi"
        if "asyncapi" in name:
            return "asyncapi"
        if "coverage" in name or "codecov" in name:
            return "coverage_policy"
        if "event" in name and "schema" in name:
            return "event_schema"
        if name.endswith(".schema.json") or name == "schema.json" or lower.startswith("contracts/") or "schema" in name:
            return "json_schema"
        return None
    # YAML/YML
    if _is_coverage_name(rel_path):
        return "coverage_policy"
    if "openapi" in name or "swagger" in name:
        return "openapi"
    if "asyncapi" in name:
        return "asyncapi"
    if isinstance(doc, dict):
        if "openapi" in doc:
            return "openapi"
        if "asyncapi" in doc:
            return "asyncapi"
        if doc.get("x-event-schema") is True:
            return "event_schema"
    else:
        if re.search(r"(?m)^\s*openapi\s*:\s*['\"]?3\.", text):
            return "openapi"
        if re.search(r"(?m)^\s*asyncapi\s*:\s*['\"]?[23]\.", text):
            return "asyncapi"
    return "yaml_policy"


def _rule_for(contract_type: str) -> str:
    return {
        "openapi": "openapi-3.x-structure",
        "asyncapi": "asyncapi-2.x-3.x-structure",
        "json_schema": "json-schema-structural",
        "event_schema": "event-schema-structural",
        "yaml_policy": "yaml-policy-syntax",
        "coverage_policy": "coverage-policy-syntax",
        "sql_schema": "sql-schema-presence",
        "migration": "migration-presence-metadata",
        "adr": "adr-presence-metadata",
        "agents_standard": "agents-standard-presence",
        "other": "presence-nonempty",
    }.get(contract_type, "presence-nonempty")


def _validation_method(rel_path: str) -> str:
    suffix = Path(rel_path).suffix.lower()
    name = Path(rel_path).name.lower()
    if suffix == ".json":
        return "stdlib-json"
    if suffix in {".yaml", ".yml"}:
        return "yaml-or-json-subset"
    if suffix == ".md":
        return "text-markdown"
    if suffix == ".sql":
        return "text-sql"
    if name == ".coveragerc":
        return "text-ini"
    return "text"


# ---------------------------------------------------------------------------
# Discovery


def discover_repository(
    root: Path | str,
    project_id: str | None = None,
    repository_id: str | None = None,
    *,
    observed_at: str | None = None,
    max_file_bytes: int = MAX_FILE_BYTES,
    extra_excludes: Iterable[str] | None = None,
    ownership_overlay: Any | None = None,
) -> dict:
    """Walk a Git working tree read-only and emit a deterministic registry.

    ``ownership_overlay`` optionally resolves owner/consumer metadata from an
    ``alphadev.canon-ownership/1`` overlay (path, mapping, or ``"auto"`` for
    ``governance/canon-ownership.json`` when present). ``None``/``False`` keeps
    discovery identical to the source-only registry behavior.
    """
    registry, _report, _resolutions, _violations = _discover_repository_internal(
        root,
        project_id=project_id,
        repository_id=repository_id,
        observed_at=observed_at,
        max_file_bytes=max_file_bytes,
        extra_excludes=extra_excludes,
        ownership_overlay=ownership_overlay,
    )
    return registry


def _discover_repository_internal(
    root: Path | str,
    project_id: str | None = None,
    repository_id: str | None = None,
    *,
    observed_at: str | None = None,
    max_file_bytes: int = MAX_FILE_BYTES,
    extra_excludes: Iterable[str] | None = None,
    ownership_overlay: Any | None = None,
) -> tuple[dict, dict | None, dict[str, dict[str, Any]], list[dict]]:
    """Internal discovery returning (registry, overlay_report, resolutions, violations)."""
    observed = normalize_timestamp(observed_at, field="observed_at")
    toplevel, head_sha, head_blobs = git_head_info(root)
    repo_id = repository_id or toplevel.name
    proj_id = project_id or repo_id
    if not isinstance(proj_id, str) or not proj_id.strip():
        raise UsageError("project_id must be a non-empty string")
    if not isinstance(repo_id, str) or not repo_id.strip():
        raise UsageError("repository_id must be a non-empty string")
    proj_id = proj_id.strip()
    repo_id = repo_id.strip()
    extra_prefixes = tuple(p.strip("/") for p in (extra_excludes or ()) if p.strip("/"))
    records: list[dict] = []
    skipped_secret_like = 0
    skipped_too_large = 0

    for dirpath, dirnames, filenames in os.walk(toplevel, followlinks=False, topdown=True):
        rel_dir = Path(dirpath).relative_to(toplevel).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir
        kept: list[str] = []
        for dirname in sorted(dirnames):
            if dirname in DEFAULT_EXCLUDED_DIRS:
                continue
            child_rel = f"{rel_dir}/{dirname}" if rel_dir else dirname
            if _excluded_rel(child_rel) or any(
                child_rel == prefix or child_rel.startswith(prefix + "/")
                for prefix in extra_prefixes
            ):
                continue
            full = Path(dirpath) / dirname
            if full.is_symlink():
                continue
            kept.append(dirname)
        dirnames[:] = kept
        for filename in sorted(filenames):
            rel = f"{rel_dir}/{filename}" if rel_dir else filename
            if any(
                rel == prefix or rel.startswith(prefix + "/") for prefix in extra_prefixes
            ):
                continue
            full_path = Path(dirpath) / filename
            if full_path.is_symlink():
                continue
            candidate = _candidate_supported(rel)
            if _is_secret_path(rel):
                if candidate:
                    skipped_secret_like += 1
                continue
            try:
                if not full_path.is_file():
                    continue
                size = full_path.stat().st_size
            except OSError:
                continue
            if candidate and size > max_file_bytes:
                skipped_too_large += 1
                continue
            if not candidate or size > max_file_bytes:
                continue
            try:
                data = full_path.read_bytes()
            except OSError:
                continue
            if b"\x00" in data:
                continue
            try:
                text_probe = data.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if _looks_secret_text(text_probe):
                skipped_secret_like += 1
                continue
            contract_type = _classify_file(rel, data)
            if contract_type is None:
                continue
            blob_sha = git_blob_sha(data)
            content_sha256 = sha256_bytes(data)
            tracked = rel in head_blobs
            if not tracked:
                worktree_status = "UNTRACKED"
            elif head_blobs.get(rel) == blob_sha:
                worktree_status = "CLEAN"
            else:
                worktree_status = "MODIFIED"
            evidence_ref = (
                f"{rel}@{head_sha}" if worktree_status == "CLEAN" else f"{rel}@{blob_sha}"
            )
            metadata = _extract_metadata(contract_type, rel, data)
            record = {
                "contract_id": contract_id_for(proj_id, repo_id, rel),
                "project_id": proj_id,
                "repository_id": repo_id,
                "source_path": rel,
                "commit_sha": head_sha,
                "blob_sha": blob_sha,
                "content_sha256": content_sha256,
                "contract_type": contract_type,
                "owner": metadata["owner"],
                "owner_status": metadata["owner_status"],
                "version": metadata["version"],
                "consumers": metadata["consumers"],
                "consumers_status": metadata["consumers_status"],
                "validation_rule": _rule_for(contract_type),
                "validation_method": _validation_method(rel),
                "enforcement_status": "UNKNOWN",
                "exception_policy": metadata["exception_policy"],
                "evidence_refs": [evidence_ref],
                "discovered_at": observed,
                "tracked": tracked,
                "worktree_status": worktree_status,
            }
            records.append(record)

    records.sort(key=lambda r: (r["source_path"], r["contract_id"]))
    overlay_report: dict[str, Any] | None = None
    resolutions: dict[str, dict[str, Any]] = {}
    overlay_violations: list[dict] = []
    if ownership_overlay is not None and ownership_overlay is not False:
        overlay_doc, overlay_meta, read_violations = _read_ownership_overlay(
            toplevel, ownership_overlay, head_sha
        )
        if read_violations:
            raise UsageError(f"invalid ownership overlay: {read_violations[0]['message']}")
        if overlay_doc is not None:
            schema_violations = validate_ownership_overlay_document(overlay_doc)
            if schema_violations:
                raise UsageError(f"invalid ownership overlay: {schema_violations[0]['message']}")
            records, resolutions, overlay_violations, overlay_stats = _apply_ownership_overlay(
                records, overlay_doc, overlay_meta
            )
            records.sort(key=lambda r: (r["source_path"], r["contract_id"]))
            overlay_report = {**(overlay_meta or {}), **overlay_stats}
    by_type: dict[str, int] = {}
    for rtype in CONTRACT_TYPES:
        count = sum(1 for record in records if record["contract_type"] == rtype)
        if count:
            by_type[rtype] = count
    owner_unknown = sum(1 for r in records if r["owner_status"] == "UNKNOWN")
    consumers_unresolved = sum(1 for r in records if r["consumers_status"] != "EXPLICIT")
    tracked_count = sum(1 for r in records if r["tracked"])
    untracked_count = len(records) - tracked_count
    summary = {
        "record_count": len(records),
        "by_type": by_type,
        "owner_unknown": owner_unknown,
        "consumers_unresolved": consumers_unresolved,
        "tracked": tracked_count,
        "untracked": untracked_count,
        "skipped_secret_like": skipped_secret_like,
        "skipped_too_large": skipped_too_large,
    }
    gaps: list[str] = []
    if not records:
        gaps.append("no_supported_contracts_found")
    if owner_unknown:
        gaps.append(f"owners_unknown:{owner_unknown}")
    if consumers_unresolved:
        gaps.append(f"consumers_unresolved:{consumers_unresolved}")
    if untracked_count:
        gaps.append(f"untracked_sources:{untracked_count}")
    if skipped_secret_like:
        gaps.append(f"secret_like_files_skipped:{skipped_secret_like}")
    if skipped_too_large:
        gaps.append(f"large_files_skipped:{skipped_too_large}")
    if overlay_report:
        if overlay_report.get("stale"):
            gaps.append(f"ownership_overlay_stale:{overlay_report['stale']}")
        if overlay_report.get("unknown_paths"):
            gaps.append(
                f"ownership_overlay_unknown_paths:{overlay_report['unknown_paths']}"
            )
        if overlay_report.get("conflicts"):
            gaps.append(f"ownership_overlay_conflicts:{overlay_report['conflicts']}")
    registry = {
        "schema": REGISTRY_SCHEMA,
        "version": SCHEMA_VERSION,
        "generated_at": observed,
        "project_id": proj_id,
        "repository_id": repo_id,
        "commit_sha": head_sha,
        "generator": dict(GENERATOR),
        "summary": summary,
        "records": records,
        "gaps": sorted(gaps),
    }
    return registry, overlay_report, resolutions, overlay_violations


# ---------------------------------------------------------------------------
# Violations and validation primitives


def _violation(
    code: str,
    severity: str,
    path: str,
    rule: str,
    message: str,
    evidence: Iterable[str] | None = None,
    *,
    contract_id: str | None = None,
) -> dict:
    item = {
        "code": code,
        "severity": severity,
        "path": _sanitize_text(path, 240) or "<unknown>",
        "rule": rule,
        "message": _sanitize_text(message, 600),
        "evidence": [_sanitize_text(str(entry), 240) for entry in (evidence or [])],
    }
    if contract_id is not None:
        item["contract_id"] = contract_id
    return item


def _violation_sort_key(v: Mapping[str, Any]) -> tuple:
    return (
        str(v.get("path", "")),
        str(v.get("code", "")),
        str(v.get("severity", "")),
        str(v.get("rule", "")),
        str(v.get("message", "")),
        str(v.get("contract_id") or ""),
        str(v.get("suppressed_by") or ""),
        tuple(str(x) for x in v.get("evidence", [])),
    )


def _sort_violations(violations: Iterable[dict]) -> list[dict]:
    return sorted(violations, key=_violation_sort_key)


# ---------------------------------------------------------------------------
# Ownership overlay (alphadev.canon-ownership/1)
#
# A versioned, Git-tracked overlay resolving owner/consumer references for
# discovered canon records without editing the source contracts themselves.
# Explicit source metadata in a contract always takes precedence; overlay
# conflicts are reported, never silently overwritten. Unresolved ownership
# remains explicit UNKNOWN/UNRESOLVED.

OVERLAY_ALLOWED_TOP_KEYS = frozenset({"schema", "version", "description", "entries"})
OVERLAY_REQUIRED_ENTRY_KEYS = (
    "source_path",
    "owner",
    "owner_status",
    "consumers",
    "consumers_status",
    "content_sha256",
    "evidence_refs",
)
OVERLAY_ALLOWED_ENTRY_KEYS = frozenset(
    set(OVERLAY_REQUIRED_ENTRY_KEYS) | {"rationale"}
)


def _overlay_text_ok(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if not stripped or len(stripped) > limit:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in stripped):
        return None
    if _looks_secret_text(stripped):
        return None
    return stripped


def validate_ownership_overlay_document(overlay: Any) -> list[dict]:
    """Validate an ownership overlay document structure and semantics."""
    violations: list[dict] = []

    def add(code: str, path: str, message: str, evidence: Sequence[str] | None = None) -> None:
        violations.append(
            _violation(
                code,
                "ERROR",
                path,
                "ownership-overlay",
                message,
                list(evidence or [path]),
            )
        )

    if not isinstance(overlay, Mapping):
        add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", "<overlay>", "ownership overlay must be a JSON object")
        return violations
    extra_top = sorted(set(overlay) - OVERLAY_ALLOWED_TOP_KEYS)
    if extra_top:
        add(
            "OWNERSHIP_OVERLAY_SCHEMA_INVALID",
            "<overlay>",
            f"unknown ownership overlay field(s): {', '.join(extra_top)}",
            extra_top,
        )
    if overlay.get("schema") != OWNERSHIP_OVERLAY_SCHEMA:
        add(
            "OWNERSHIP_OVERLAY_SCHEMA_INVALID",
            "<overlay>",
            f"ownership overlay schema must be {OWNERSHIP_OVERLAY_SCHEMA}",
        )
    version = overlay.get("version")
    if isinstance(version, bool) or version != OWNERSHIP_OVERLAY_VERSION:
        add(
            "OWNERSHIP_OVERLAY_SCHEMA_INVALID",
            "<overlay>",
            f"ownership overlay version must be {OWNERSHIP_OVERLAY_VERSION}",
        )
    if "description" in overlay:
        desc = overlay.get("description")
        if not isinstance(desc, str) or len(desc) > 1000:
            add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", "<overlay>", "description must be a string up to 1000 characters")
    entries = overlay.get("entries")
    if not isinstance(entries, list) or not entries:
        add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", "entries", "entries must be a non-empty list")
        return _sort_violations(violations)

    seen_paths: set[str] = set()
    for index, entry in enumerate(entries):
        label = f"entries[{index}]"
        if not isinstance(entry, Mapping):
            add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", label, "overlay entry must be an object")
            continue
        raw_path = entry.get("source_path")
        display = raw_path if isinstance(raw_path, str) and raw_path else label
        extra = sorted(set(entry) - OVERLAY_ALLOWED_ENTRY_KEYS)
        if extra:
            add(
                "OWNERSHIP_OVERLAY_SCHEMA_INVALID",
                display,
                f"unknown overlay entry field(s): {', '.join(extra)}",
                extra,
            )
        missing = [key for key in OVERLAY_REQUIRED_ENTRY_KEYS if key not in entry]
        if missing:
            add(
                "OWNERSHIP_OVERLAY_SCHEMA_INVALID",
                display,
                f"overlay entry missing required field(s): {', '.join(missing)}",
                missing,
            )
            continue
        normalized_path = None
        try:
            normalized_path = _validate_relative_path(raw_path, "entries.source_path")
        except UsageError as exc:
            add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", display, f"invalid source_path: {exc}")
        if normalized_path is not None:
            if normalized_path in seen_paths:
                add(
                    "OWNERSHIP_OVERLAY_DUPLICATE_PATH",
                    normalized_path,
                    "duplicate source_path in ownership overlay",
                    [normalized_path],
                )
            seen_paths.add(normalized_path)

        owner = _overlay_text_ok(entry.get("owner"), 200)
        if owner is None:
            add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", display, "owner must be a safe non-empty string up to 200 characters")
        owner_status = entry.get("owner_status")
        if owner_status not in OWNER_STATUSES:
            add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", display, "owner_status must be EXPLICIT or UNKNOWN")
        elif owner is not None:
            if owner_status == "UNKNOWN" and owner != "UNKNOWN":
                add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", display, "owner must be UNKNOWN when owner_status is UNKNOWN")
            if owner_status == "EXPLICIT" and owner == "UNKNOWN":
                add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", display, "owner_status EXPLICIT requires a concrete owner reference")

        raw_consumers = entry.get("consumers")
        consumers: list[str] = []
        if not isinstance(raw_consumers, list):
            add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", display, "consumers must be a list")
            raw_consumers = []
        if len(raw_consumers) > 100:
            add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", display, "consumers exceeds 100 entries")
        for item_index, item in enumerate(raw_consumers):
            safe_item = _overlay_text_ok(item, 300)
            if safe_item is None:
                add(
                    "OWNERSHIP_OVERLAY_SCHEMA_INVALID",
                    display,
                    f"consumers[{item_index}] must be a safe non-empty string up to 300 characters",
                )
            elif safe_item in consumers:
                add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", display, f"duplicate consumer reference: {safe_item}")
            else:
                consumers.append(safe_item)
        consumers_status = entry.get("consumers_status")
        if consumers_status not in CONSUMERS_STATUSES:
            add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", display, "consumers_status must be EXPLICIT, UNRESOLVED or UNKNOWN")
        elif consumers_status == "EXPLICIT" and not consumers:
            add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", display, "consumers_status EXPLICIT requires at least one consumer reference")
        elif consumers_status != "EXPLICIT" and consumers:
            add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", display, "consumers must be empty unless consumers_status is EXPLICIT")

        content_sha = entry.get("content_sha256")
        if not isinstance(content_sha, str) or not _SHA256_RE.fullmatch(content_sha):
            add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", display, "content_sha256 must be 64 lowercase hexadecimal characters")

        raw_evidence = entry.get("evidence_refs")
        evidence: list[str] = []
        if not isinstance(raw_evidence, list):
            add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", display, "evidence_refs must be a list")
            raw_evidence = []
        if len(raw_evidence) > 50:
            add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", display, "evidence_refs exceeds 50 entries")
        for item_index, item in enumerate(raw_evidence):
            safe_item = _overlay_text_ok(item, 500)
            if safe_item is None:
                add(
                    "OWNERSHIP_OVERLAY_SCHEMA_INVALID",
                    display,
                    f"evidence_refs[{item_index}] must be a safe non-empty string up to 500 characters",
                )
            else:
                evidence.append(safe_item)
        if (owner_status == "EXPLICIT" or consumers_status == "EXPLICIT") and not evidence:
            add(
                "OWNERSHIP_OVERLAY_SCHEMA_INVALID",
                display,
                "explicit owner or consumer resolution requires at least one evidence_refs entry",
            )
        if "rationale" in entry:
            rationale = entry.get("rationale")
            if not isinstance(rationale, str) or not rationale.strip() or len(rationale) > 1000 or _looks_secret_text(rationale):
                add("OWNERSHIP_OVERLAY_SCHEMA_INVALID", display, "rationale must be a safe non-empty string up to 1000 characters")
    return _sort_violations(violations)


def _read_ownership_overlay(
    root: Path,
    overlay_spec: Any,
    head_sha: str | None,
) -> tuple[dict | None, dict | None, list[dict]]:
    """Read/parse an overlay without mutating Git; returns (doc, metadata, violations)."""
    root_path = root.resolve()
    if overlay_spec is None or overlay_spec is False:
        return None, None, []
    if isinstance(overlay_spec, Mapping):
        raw_bytes = _canonical_json_bytes(dict(overlay_spec))
        metadata = {
            "schema": overlay_spec.get("schema") if isinstance(overlay_spec.get("schema"), str) else None,
            "version": overlay_spec.get("version") if isinstance(overlay_spec.get("version"), int) and not isinstance(overlay_spec.get("version"), bool) else None,
            "path": None,
            "sha256": sha256_bytes(raw_bytes),
            "blob_sha": None,
            "commit_sha": None,
            "repo_relative": False,
            "entry_count": len(overlay_spec.get("entries")) if isinstance(overlay_spec.get("entries"), list) else 0,
        }
        return dict(overlay_spec), metadata, []

    auto = overlay_spec is True or (
        isinstance(overlay_spec, str) and overlay_spec.strip().lower() == "auto"
    )
    if auto:
        candidate = root_path / DEFAULT_OWNERSHIP_OVERLAY
        if not candidate.is_file():
            return None, {"enabled": False, "path": DEFAULT_OWNERSHIP_OVERLAY, "present": False}, []
        overlay_path = candidate
    else:
        if not isinstance(overlay_spec, (str, Path)):
            return None, None, [
                _violation(
                    "OWNERSHIP_OVERLAY_SCHEMA_INVALID",
                    "ERROR",
                    DEFAULT_OWNERSHIP_OVERLAY,
                    "ownership-overlay",
                    "ownership overlay must be a path, mapping, 'auto' or disabled",
                    [DEFAULT_OWNERSHIP_OVERLAY],
                )
            ]
        overlay_path = Path(overlay_spec)
        if not overlay_path.is_absolute():
            overlay_path = root_path / overlay_path
        if not overlay_path.is_file():
            display = str(overlay_spec)
            return None, None, [
                _violation(
                    "OWNERSHIP_OVERLAY_MISSING",
                    "ERROR",
                    display,
                    "ownership-overlay",
                    f"ownership overlay not found: {display}",
                    [display],
                )
            ]
    try:
        resolved_overlay = overlay_path.resolve(strict=True)
        raw_bytes = resolved_overlay.read_bytes()
    except OSError as exc:
        return None, None, [
            _violation(
                "OWNERSHIP_OVERLAY_INVALID",
                "ERROR",
                Path(overlay_path).name,
                "ownership-overlay",
                f"ownership overlay is unreadable: {_sanitize_text(str(exc))}",
                [Path(overlay_path).name],
            )
        ]
    try:
        rel_display = resolved_overlay.relative_to(root_path).as_posix()
        repo_relative = True
    except ValueError:
        rel_display = resolved_overlay.name
        repo_relative = False
    metadata: dict[str, Any] = {
        "schema": None,
        "version": None,
        "path": rel_display,
        "sha256": sha256_bytes(raw_bytes),
        "blob_sha": git_blob_sha(raw_bytes),
        "commit_sha": head_sha if repo_relative else None,
        "repo_relative": repo_relative,
        "entry_count": 0,
    }
    if len(raw_bytes) > MAX_FILE_BYTES:
        return None, metadata, [
            _violation(
                "OWNERSHIP_OVERLAY_INVALID",
                "ERROR",
                rel_display,
                "ownership-overlay",
                f"ownership overlay exceeds {MAX_FILE_BYTES} bytes",
                [rel_display],
            )
        ]
    try:
        raw_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        return None, metadata, [
            _violation(
                "OWNERSHIP_OVERLAY_INVALID",
                "ERROR",
                rel_display,
                "ownership-overlay",
                f"ownership overlay is not valid UTF-8: {_sanitize_text(str(exc))}",
                [rel_display],
            )
        ]
    if _looks_secret_text(raw_text):
        return None, metadata, [
            _violation(
                "OWNERSHIP_OVERLAY_INVALID",
                "ERROR",
                rel_display,
                "ownership-overlay",
                "ownership overlay contains secret-like text; refusing to load",
                [rel_display],
            )
        ]
    try:
        doc = _json_loads_unique(raw_text)
    except (json.JSONDecodeError, _DuplicateJSONKeyError) as exc:
        detail = (
            f"duplicate JSON key {exc.key!r}"
            if isinstance(exc, _DuplicateJSONKeyError)
            else f"{exc.msg} at line {exc.lineno} column {exc.colno}"
        )
        return None, metadata, [
            _violation(
                "OWNERSHIP_OVERLAY_INVALID",
                "ERROR",
                rel_display,
                "ownership-overlay",
                f"invalid ownership overlay JSON: {detail}",
                [rel_display],
            )
        ]
    if isinstance(doc, dict):
        metadata["schema"] = doc.get("schema") if isinstance(doc.get("schema"), str) else None
        version = doc.get("version")
        if isinstance(version, int) and not isinstance(version, bool):
            metadata["version"] = version
        if isinstance(doc.get("entries"), list):
            metadata["entry_count"] = len(doc["entries"])
    return doc if isinstance(doc, dict) else doc, metadata, []


def load_ownership_overlay(
    overlay: Path | str | Mapping[str, Any],
    root: Path | str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Load and strictly validate an ownership overlay (read-only)."""
    root_path = Path(root).resolve() if root is not None else Path(".").resolve()
    head_sha: str | None = None
    try:
        _toplevel, head_sha, _head_blobs = git_head_info(root_path)
    except CanonRegistryError:
        head_sha = None
    doc, metadata, violations = _read_ownership_overlay(root_path, overlay, head_sha)
    if violations:
        raise UsageError(f"invalid ownership overlay: {violations[0]['message']}")
    if doc is None:
        raise UsageError("ownership overlay not found")
    schema_violations = validate_ownership_overlay_document(doc)
    if schema_violations:
        raise UsageError(f"invalid ownership overlay: {schema_violations[0]['message']}")
    assert metadata is not None
    metadata["valid"] = True
    return doc, metadata


def _load_overlay_for_receipt(
    root: Path,
    overlay_spec: Any,
    head_sha: str | None,
) -> tuple[dict | None, dict | None, list[dict]]:
    if overlay_spec is None or overlay_spec is False:
        return None, None, []
    doc, metadata, read_violations = _read_ownership_overlay(root, overlay_spec, head_sha)
    if read_violations:
        return None, metadata, read_violations
    if doc is None:
        return None, None, []
    schema_violations = validate_ownership_overlay_document(doc)
    if schema_violations:
        return None, metadata, schema_violations
    if metadata is not None:
        metadata["valid"] = True
    return doc, metadata, []


def _overlay_violation_contract_id(record: Mapping[str, Any]) -> str | None:
    value = record.get("contract_id")
    return value if isinstance(value, str) else None


def _apply_ownership_overlay(
    records: Sequence[Mapping[str, Any]],
    overlay_doc: Mapping[str, Any],
    metadata: Mapping[str, Any] | None,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], list[dict], dict[str, int]]:
    """Merge a validated overlay onto discovered records; source metadata wins conflicts."""
    resolved: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, Mapping):
            continue
        item = copy.deepcopy(dict(record))
        resolved.append(item)
    by_path = {
        record.get("source_path"): record
        for record in resolved
        if isinstance(record.get("source_path"), str)
    }
    violations: list[dict] = []
    resolutions: dict[str, dict[str, Any]] = {}
    stats = {
        "entries_total": 0,
        "applied": 0,
        "stale": 0,
        "unknown_paths": 0,
        "conflicts": 0,
        "unknown_owner_entries": 0,
        "unresolved_consumer_entries": 0,
    }
    overlay_path = metadata.get("path") if isinstance(metadata, Mapping) else None
    overlay_sha = metadata.get("sha256") if isinstance(metadata, Mapping) else None
    repo_relative = bool(metadata.get("repo_relative")) if isinstance(metadata, Mapping) else False
    overlay_ref = (
        f"{overlay_path}@{overlay_sha}"
        if repo_relative and isinstance(overlay_path, str) and isinstance(overlay_sha, str)
        else None
    )
    entries = overlay_doc.get("entries") if isinstance(overlay_doc, Mapping) else None
    if not isinstance(entries, list):
        entries = []
    stats["entries_total"] = len(entries)
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        source_path = entry.get("source_path")
        if not isinstance(source_path, str):
            continue
        record = by_path.get(source_path)
        if record is None:
            stats["unknown_paths"] += 1
            violations.append(
                _violation(
                    "OWNERSHIP_OVERLAY_UNKNOWN_PATH",
                    "ERROR",
                    source_path,
                    "ownership-overlay",
                    "ownership overlay entry does not match any discovered supported contract record",
                    [source_path, str(overlay_path or "<inline-overlay>")],
                )
            )
            continue
        contract_id = _overlay_violation_contract_id(record)
        expected_sha = entry.get("content_sha256")
        actual_sha = record.get("content_sha256")
        if not isinstance(expected_sha, str) or expected_sha != actual_sha:
            stats["stale"] += 1
            violations.append(
                _violation(
                    "OWNERSHIP_OVERLAY_STALE",
                    "ERROR",
                    source_path,
                    "ownership-overlay",
                    f"overlay content_sha256 {str(expected_sha)[:12]} does not match discovered source {str(actual_sha)[:12]}",
                    [
                        f"expected_sha256={expected_sha}",
                        f"actual_sha256={actual_sha}",
                    ],
                    contract_id=contract_id,
                )
            )
            continue
        owner = entry.get("owner")
        owner_status = entry.get("owner_status")
        consumers = entry.get("consumers") if isinstance(entry.get("consumers"), list) else []
        consumers_status = entry.get("consumers_status")
        conflict_fields: list[str] = []
        if owner_status == "EXPLICIT":
            if record.get("owner_status") == "EXPLICIT" and record.get("owner") != owner:
                conflict_fields.append(f"owner source={record.get('owner')!r} overlay={owner!r}")
        elif owner_status == "UNKNOWN":
            if record.get("owner_status") == "EXPLICIT":
                conflict_fields.append(f"owner source={record.get('owner')!r} overlay=UNKNOWN")
        if consumers_status == "EXPLICIT":
            if record.get("consumers_status") == "EXPLICIT":
                existing = record.get("consumers") if isinstance(record.get("consumers"), list) else []
                if sorted(existing) != sorted(consumers):
                    conflict_fields.append("consumers differ from explicit source metadata")
        elif consumers_status in {"UNRESOLVED", "UNKNOWN"}:
            if record.get("consumers_status") == "EXPLICIT":
                conflict_fields.append("consumers_status source=EXPLICIT overlay=" + str(consumers_status))
        if conflict_fields:
            stats["conflicts"] += 1
            violations.append(
                _violation(
                    "OWNERSHIP_OVERLAY_CONFLICT",
                    "ERROR",
                    source_path,
                    "ownership-overlay",
                    "ownership overlay conflicts with explicit source metadata; source metadata preserved",
                    conflict_fields,
                    contract_id=contract_id,
                )
            )
            continue

        if owner_status == "EXPLICIT":
            record["owner"] = owner
            record["owner_status"] = "EXPLICIT"
        else:
            record["owner"] = "UNKNOWN"
            record["owner_status"] = "UNKNOWN"
            stats["unknown_owner_entries"] += 1
        if consumers_status == "EXPLICIT":
            record["consumers"] = list(consumers)
            record["consumers_status"] = "EXPLICIT"
        else:
            record["consumers"] = []
            record["consumers_status"] = str(consumers_status)
            stats["unresolved_consumer_entries"] += 1
        evidence_refs = record.get("evidence_refs")
        if not isinstance(evidence_refs, list):
            evidence_refs = []
            record["evidence_refs"] = evidence_refs
        if overlay_ref and overlay_ref not in evidence_refs:
            evidence_refs.append(overlay_ref)
        stats["applied"] += 1
        resolutions[source_path] = {
            "source": "overlay",
            "overlay_path": overlay_path,
            "overlay_sha256": overlay_sha,
            "overlay_ref": overlay_ref,
            "owner_status": record.get("owner_status"),
            "consumers_status": record.get("consumers_status"),
        }
    return resolved, resolutions, _sort_violations(violations), stats


def _expected_overlay_hash_violations(
    report: Mapping[str, Any] | None,
    expected_sha256: str | None,
) -> list[dict]:
    if expected_sha256 is None:
        return []
    display_path = (
        str(report.get("path"))
        if isinstance(report, Mapping) and isinstance(report.get("path"), str)
        else DEFAULT_OWNERSHIP_OVERLAY
    )
    if not isinstance(expected_sha256, str) or not _SHA256_RE.fullmatch(expected_sha256):
        return [
            _violation(
                "OWNERSHIP_OVERLAY_HASH_INVALID",
                "ERROR",
                display_path,
                "ownership-overlay",
                "expected ownership overlay sha256 must be 64 lowercase hexadecimal characters",
                [str(expected_sha256)[:80]],
            )
        ]
    actual = report.get("sha256") if isinstance(report, Mapping) else None
    if actual != expected_sha256:
        return [
            _violation(
                "OWNERSHIP_OVERLAY_HASH_MISMATCH",
                "ERROR",
                display_path,
                "ownership-overlay",
                f"ownership overlay sha256 mismatch (expected {expected_sha256}, actual {actual or 'UNKNOWN'})",
                [f"expected_sha256={expected_sha256}", f"actual_sha256={actual or 'UNKNOWN'}"],
            )
        ]
    return []


def _ownership_extra_for_record(
    record: Mapping[str, Any],
    resolutions: Mapping[str, Mapping[str, Any]] | None,
) -> dict[str, Any]:
    source_path = record.get("source_path")
    resolution = resolutions.get(source_path) if isinstance(resolutions, Mapping) and isinstance(source_path, str) else None
    if resolution is not None:
        source = "overlay"
    elif record.get("owner_status") == "EXPLICIT" or record.get("consumers_status") == "EXPLICIT":
        source = "source"
    else:
        source = "default"
    extra: dict[str, Any] = {
        "consumers": list(record.get("consumers")) if isinstance(record.get("consumers"), list) else [],
        "ownership_source": source,
    }
    if resolution is not None and isinstance(resolution.get("overlay_ref"), str):
        extra["ownership_overlay_ref"] = resolution["overlay_ref"]
    return extra


def _overlay_summary_fields(
    overlay_report: Mapping[str, Any] | None,
    records: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    owner_resolved = sum(1 for r in records if isinstance(r, Mapping) and r.get("owner_status") == "EXPLICIT")
    consumers_resolved = sum(
        1 for r in records if isinstance(r, Mapping) and r.get("consumers_status") == "EXPLICIT"
    )
    owner_unknown = sum(1 for r in records if isinstance(r, Mapping) and r.get("owner_status") == "UNKNOWN")
    consumers_unresolved = sum(
        1 for r in records if isinstance(r, Mapping) and r.get("consumers_status") != "EXPLICIT"
    )
    result: dict[str, Any] = {
        "owner_resolved": owner_resolved,
        "consumers_resolved": consumers_resolved,
        "owner_unknown": owner_unknown,
        "consumers_unresolved": consumers_unresolved,
    }
    if overlay_report is not None:
        result["ownership_overlay"] = dict(overlay_report)
    return result


def _status_for_violations(violations: Sequence[Mapping[str, Any]], *, empty: bool = False) -> str:
    if empty:
        return "NOT_RUN"
    active = [v for v in violations if not v.get("suppressed_by")]
    errors = [v for v in active if v.get("severity") == "ERROR"]
    non_dependency_errors = [v for v in errors if v.get("code") != "DEPENDENCY_MISSING"]
    dependency_errors = [v for v in errors if v.get("code") == "DEPENDENCY_MISSING"]
    if non_dependency_errors:
        return "FAIL"
    if dependency_errors:
        return "BLOCKED"
    if any(v.get("severity") == "WARNING" for v in active):
        return "PARTIAL"
    return "PASS"


def _jptr_escape(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def _doc_path(source_path: str, pointer: str) -> str:
    if not pointer:
        return f"{source_path}#"
    if not pointer.startswith("/"):
        pointer = "/" + pointer
    return f"{source_path}#{pointer}"


def _resolve_local_ref(doc: Any, ref: Any) -> Any:
    if not isinstance(ref, str) or not ref.startswith("#"):
        return _NO_DEPENDENCIES
    fragment = ref[1:]
    if fragment == "":
        return doc
    if not fragment.startswith("/"):
        return _NO_DEPENDENCIES
    current: Any = doc
    for raw_token in fragment.split("/")[1:]:
        token = raw_token.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict) and token in current:
            current = current[token]
        elif isinstance(current, list) and token.isdigit() and int(token) < len(current):
            current = current[int(token)]
        else:
            return _NO_DEPENDENCIES
    return current


def _type_matches(value: Any, type_name: str) -> bool:
    if type_name == "object":
        return isinstance(value, dict)
    if type_name == "array":
        return isinstance(value, list)
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if type_name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if type_name == "boolean":
        return isinstance(value, bool)
    if type_name == "null":
        return value is None
    return False


def _validate_instance(
    instance: Any,
    schema: Any,
    *,
    root_schema: Any,
    path: str,
    violations: list[dict],
) -> None:
    if isinstance(schema, bool):
        if not schema:
            violations.append(
                _violation(
                    "SCHEMA_VALIDATION_ERROR",
                    "ERROR",
                    path,
                    "json-schema-subset",
                    "value is rejected by false schema",
                    [path],
                )
            )
        return
    if not isinstance(schema, dict):
        return
    if "$ref" in schema:
        ref = schema["$ref"]
        resolved = _resolve_local_ref(root_schema, ref)
        if resolved is _NO_DEPENDENCIES:
            violations.append(
                _violation(
                    "SCHEMA_UNRESOLVED_REF",
                    "ERROR",
                    path,
                    "json-schema-subset",
                    f"unresolved schema $ref: {_sanitize_text(str(ref), 160)}",
                    [path],
                )
            )
            return
        _validate_instance(instance, resolved, root_schema=root_schema, path=path, violations=violations)
        return
    if "const" in schema and instance != schema["const"]:
        violations.append(
            _violation(
                "SCHEMA_VALIDATION_ERROR",
                "ERROR",
                path,
                "json-schema-subset",
                f"value must equal const {schema['const']!r}",
                [path],
            )
        )
    if "enum" in schema and isinstance(schema["enum"], list):
        if not any(instance == allowed and type(instance) is type(allowed) for allowed in schema["enum"]):
            if not any(instance == allowed for allowed in schema["enum"]):
                violations.append(
                    _violation(
                        "SCHEMA_VALIDATION_ERROR",
                        "ERROR",
                        path,
                        "json-schema-subset",
                        f"value must be one of: {schema['enum']!r}",
                        [path],
                    )
                )
    if "type" in schema:
        types = schema["type"]
        type_list = [types] if isinstance(types, str) else types if isinstance(types, list) else []
        if type_list and not any(isinstance(t, str) and _type_matches(instance, t) for t in type_list):
            violations.append(
                _violation(
                    "SCHEMA_VALIDATION_ERROR",
                    "ERROR",
                    path,
                    "json-schema-subset",
                    f"expected type {type_list!r}, got {type(instance).__name__}",
                    [path],
                )
            )
            return
    if isinstance(instance, str):
        if "minLength" in schema and isinstance(schema["minLength"], int) and len(instance) < schema["minLength"]:
            violations.append(
                _violation(
                    "SCHEMA_VALIDATION_ERROR",
                    "ERROR",
                    path,
                    "json-schema-subset",
                    f"string shorter than minLength {schema['minLength']}",
                    [path],
                )
            )
        if "maxLength" in schema and isinstance(schema["maxLength"], int) and len(instance) > schema["maxLength"]:
            violations.append(
                _violation(
                    "SCHEMA_VALIDATION_ERROR",
                    "ERROR",
                    path,
                    "json-schema-subset",
                    f"string longer than maxLength {schema['maxLength']}",
                    [path],
                )
            )
        if "pattern" in schema and isinstance(schema["pattern"], str):
            try:
                if re.search(schema["pattern"], instance) is None:
                    violations.append(
                        _violation(
                            "SCHEMA_VALIDATION_ERROR",
                            "ERROR",
                            path,
                            "json-schema-subset",
                            f"string does not match pattern {schema['pattern']!r}",
                            [path],
                        )
                    )
            except re.error:
                pass
        if schema.get("format") == "date-time" and not _DATE_TIME_RE.fullmatch(instance):
            violations.append(
                _violation(
                    "SCHEMA_VALIDATION_ERROR",
                    "ERROR",
                    path,
                    "json-schema-subset",
                    "string is not an RFC3339 date-time",
                    [path],
                )
            )
        if schema.get("format") == "date" and not _DATE_RE.fullmatch(instance):
            violations.append(
                _violation(
                    "SCHEMA_VALIDATION_ERROR",
                    "ERROR",
                    path,
                    "json-schema-subset",
                    "string is not YYYY-MM-DD",
                    [path],
                )
            )
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and isinstance(schema["minimum"], (int, float)) and instance < schema["minimum"]:
            violations.append(
                _violation(
                    "SCHEMA_VALIDATION_ERROR",
                    "ERROR",
                    path,
                    "json-schema-subset",
                    f"number below minimum {schema['minimum']}",
                    [path],
                )
            )
        if "maximum" in schema and isinstance(schema["maximum"], (int, float)) and instance > schema["maximum"]:
            violations.append(
                _violation(
                    "SCHEMA_VALIDATION_ERROR",
                    "ERROR",
                    path,
                    "json-schema-subset",
                    f"number above maximum {schema['maximum']}",
                    [path],
                )
            )
    if isinstance(instance, list):
        if "minItems" in schema and isinstance(schema["minItems"], int) and len(instance) < schema["minItems"]:
            violations.append(
                _violation(
                    "SCHEMA_VALIDATION_ERROR",
                    "ERROR",
                    path,
                    "json-schema-subset",
                    f"array shorter than minItems {schema['minItems']}",
                    [path],
                )
            )
        if "maxItems" in schema and isinstance(schema["maxItems"], int) and len(instance) > schema["maxItems"]:
            violations.append(
                _violation(
                    "SCHEMA_VALIDATION_ERROR",
                    "ERROR",
                    path,
                    "json-schema-subset",
                    f"array longer than maxItems {schema['maxItems']}",
                    [path],
                )
            )
        if schema.get("uniqueItems") is True:
            seen: set[str] = set()
            for item in instance:
                key = json.dumps(item, sort_keys=True, ensure_ascii=False)
                if key in seen:
                    violations.append(
                        _violation(
                            "SCHEMA_VALIDATION_ERROR",
                            "ERROR",
                            path,
                            "json-schema-subset",
                            "array items are not unique",
                            [path],
                        )
                    )
                    break
                seen.add(key)
        if isinstance(schema.get("items"), dict):
            for index, item in enumerate(instance):
                _validate_instance(
                    item,
                    schema["items"],
                    root_schema=root_schema,
                    path=f"{path}[{index}]",
                    violations=violations,
                )
    if isinstance(instance, dict):
        required = schema.get("required")
        if isinstance(required, list):
            for key in required:
                if isinstance(key, str) and key not in instance:
                    violations.append(
                        _violation(
                            "SCHEMA_VALIDATION_ERROR",
                            "ERROR",
                            f"{path}.{key}",
                            "json-schema-subset",
                            f"missing required property {key!r}",
                            [path],
                        )
                    )
        properties = schema.get("properties")
        props = properties if isinstance(properties, dict) else {}
        for key, subschema in props.items():
            if key in instance:
                _validate_instance(
                    instance[key],
                    subschema,
                    root_schema=root_schema,
                    path=f"{path}.{key}",
                    violations=violations,
                )
        property_names = schema.get("propertyNames")
        if isinstance(property_names, dict):
            for key in instance:
                _validate_instance(
                    key,
                    property_names,
                    root_schema=root_schema,
                    path=f"{path}.<key:{key}>",
                    violations=violations,
                )
        additional = schema.get("additionalProperties", True)
        for key, value in instance.items():
            if key in props:
                continue
            if additional is False:
                violations.append(
                    _violation(
                        "SCHEMA_VALIDATION_ERROR",
                        "ERROR",
                        f"{path}.{key}",
                        "json-schema-subset",
                        f"additional property {key!r} is not allowed",
                        [path],
                    )
                )
            elif isinstance(additional, dict):
                _validate_instance(
                    value,
                    additional,
                    root_schema=root_schema,
                    path=f"{path}.{key}",
                    violations=violations,
                )
    if "allOf" in schema and isinstance(schema["allOf"], list):
        for index, subschema in enumerate(schema["allOf"]):
            _validate_instance(instance, subschema, root_schema=root_schema, path=path, violations=violations)
    for keyword in ("anyOf", "oneOf"):
        if keyword in schema and isinstance(schema[keyword], list):
            passing = 0
            for subschema in schema[keyword]:
                trial: list[dict] = []
                _validate_instance(instance, subschema, root_schema=root_schema, path=path, violations=trial)
                if not trial:
                    passing += 1
            if keyword == "anyOf" and passing == 0:
                violations.append(
                    _violation(
                        "SCHEMA_VALIDATION_ERROR",
                        "ERROR",
                        path,
                        "json-schema-subset",
                        "value does not match any anyOf branch",
                        [path],
                    )
                )
            if keyword == "oneOf" and passing != 1:
                violations.append(
                    _violation(
                        "SCHEMA_VALIDATION_ERROR",
                        "ERROR",
                        path,
                        "json-schema-subset",
                        f"value matches {passing} oneOf branches, expected 1",
                        [path],
                    )
                )
    if "if" in schema:
        condition_trial: list[dict] = []
        _validate_instance(instance, schema["if"], root_schema=root_schema, path=path, violations=condition_trial)
        branch = schema.get("then") if not condition_trial else schema.get("else")
        if isinstance(branch, (dict, bool)):
            _validate_instance(instance, branch, root_schema=root_schema, path=path, violations=violations)


def validate_instance_against_schema(
    instance: Any,
    schema: Mapping[str, Any],
    *,
    root_schema: Mapping[str, Any] | None = None,
    path: str = "$",
) -> list[dict]:
    """Validate an instance against the stdlib JSON Schema subset used by our artifacts."""
    violations: list[dict] = []
    root = dict(root_schema) if root_schema is not None else dict(schema)
    _validate_instance(instance, schema, root_schema=root, path=path, violations=violations)
    return _sort_violations(violations)


def _validate_json_schema_node(
    root_doc: Any,
    node: Any,
    pointer: str,
    source_path: str,
    rule: str,
    violations: list[dict],
) -> None:
    path = _doc_path(source_path, pointer)
    if isinstance(node, bool):
        return
    if not isinstance(node, dict):
        violations.append(
            _violation(
                "JSON_SCHEMA_INVALID",
                "ERROR",
                path,
                rule,
                "schema node must be an object or boolean",
                [path],
            )
        )
        return
    if "$ref" in node:
        ref = node["$ref"]
        if not isinstance(ref, str) or not ref:
            violations.append(
                _violation("JSON_SCHEMA_REF_INVALID", "ERROR", path, rule, "$ref must be a non-empty string", [path])
            )
        elif ref.startswith("#"):
            resolved = _resolve_local_ref(root_doc, ref)
            if resolved is _NO_DEPENDENCIES:
                violations.append(
                    _violation(
                        "JSON_SCHEMA_UNRESOLVED_REF",
                        "ERROR",
                        path,
                        rule,
                        f"unresolved local $ref: {_sanitize_text(ref, 160)}",
                        [path],
                    )
                )
    if "type" in node:
        type_value = node["type"]
        valid = False
        if isinstance(type_value, str):
            valid = type_value in JSON_SCHEMA_TYPES
        elif isinstance(type_value, list) and type_value:
            valid = all(isinstance(item, str) and item in JSON_SCHEMA_TYPES for item in type_value)
        if not valid:
            violations.append(
                _violation(
                    "JSON_SCHEMA_TYPE_INVALID",
                    "ERROR",
                    _doc_path(source_path, pointer + "/type"),
                    rule,
                    f"type must be a JSON Schema type or list of types, got {type_value!r}",
                    [path],
                )
            )
    if "required" in node:
        required = node["required"]
        if (
            not isinstance(required, list)
            or not all(isinstance(item, str) for item in required)
            or len(set(required)) != len(required)
        ):
            violations.append(
                _violation(
                    "JSON_SCHEMA_REQUIRED_INVALID",
                    "ERROR",
                    _doc_path(source_path, pointer + "/required"),
                    rule,
                    "required must be a list of unique strings",
                    [path],
                )
            )
    if "enum" in node:
        enum = node["enum"]
        if not isinstance(enum, list) or not enum:
            violations.append(
                _violation(
                    "JSON_SCHEMA_ENUM_INVALID",
                    "ERROR",
                    _doc_path(source_path, pointer + "/enum"),
                    rule,
                    "enum must be a non-empty list",
                    [path],
                )
            )
    for mapping_key in ("properties", "patternProperties", "$defs", "definitions"):
        if mapping_key in node:
            mapping = node[mapping_key]
            map_pointer = f"{pointer}/{mapping_key}"
            if not isinstance(mapping, dict):
                violations.append(
                    _violation(
                        "JSON_SCHEMA_MAPPING_INVALID",
                        "ERROR",
                        _doc_path(source_path, map_pointer),
                        rule,
                        f"{mapping_key} must be an object",
                        [path],
                    )
                )
                continue
            for name in sorted(mapping):
                if mapping_key == "patternProperties":
                    try:
                        re.compile(name)
                    except re.error:
                        violations.append(
                            _violation(
                                "JSON_SCHEMA_PATTERN_INVALID",
                                "ERROR",
                                _doc_path(source_path, map_pointer + "/" + _jptr_escape(name)),
                                rule,
                                f"invalid regex pattern property: {name!r}",
                                [path],
                            )
                        )
                        continue
                _validate_json_schema_node(
                    root_doc,
                    mapping[name],
                    f"{map_pointer}/{_jptr_escape(str(name))}",
                    source_path,
                    rule,
                    violations,
                )
    for single_key in ("items", "not", "if", "then", "else", "contains", "propertyNames"):
        if single_key in node:
            value = node[single_key]
            if isinstance(value, list):
                for index, item in enumerate(value):
                    _validate_json_schema_node(
                        root_doc,
                        item,
                        f"{pointer}/{single_key}/{index}",
                        source_path,
                        rule,
                        violations,
                    )
            else:
                _validate_json_schema_node(
                    root_doc,
                    value,
                    f"{pointer}/{single_key}",
                    source_path,
                    rule,
                    violations,
                )
    for list_key in ("allOf", "anyOf", "oneOf"):
        if list_key in node:
            value = node[list_key]
            if not isinstance(value, list) or not value:
                violations.append(
                    _violation(
                        "JSON_SCHEMA_COMBINATOR_INVALID",
                        "ERROR",
                        _doc_path(source_path, f"{pointer}/{list_key}"),
                        rule,
                        f"{list_key} must be a non-empty list of schemas",
                        [path],
                    )
                )
            else:
                for index, item in enumerate(value):
                    _validate_json_schema_node(
                        root_doc,
                        item,
                        f"{pointer}/{list_key}/{index}",
                        source_path,
                        rule,
                        violations,
                    )
    if "additionalProperties" in node:
        addl = node["additionalProperties"]
        if isinstance(addl, dict) or isinstance(addl, bool):
            if isinstance(addl, dict):
                _validate_json_schema_node(
                    root_doc,
                    addl,
                    f"{pointer}/additionalProperties",
                    source_path,
                    rule,
                    violations,
                )
        else:
            violations.append(
                _violation(
                    "JSON_SCHEMA_ADDITIONAL_PROPERTIES_INVALID",
                    "ERROR",
                    _doc_path(source_path, f"{pointer}/additionalProperties"),
                    rule,
                    "additionalProperties must be a schema object or boolean",
                    [path],
                )
            )
    if "pattern" in node:
        pattern = node["pattern"]
        if not isinstance(pattern, str):
            violations.append(
                _violation(
                    "JSON_SCHEMA_PATTERN_INVALID",
                    "ERROR",
                    _doc_path(source_path, f"{pointer}/pattern"),
                    rule,
                    "pattern must be a string",
                    [path],
                )
            )
        else:
            try:
                re.compile(pattern)
            except re.error as exc:
                violations.append(
                    _violation(
                        "JSON_SCHEMA_PATTERN_INVALID",
                        "ERROR",
                        _doc_path(source_path, f"{pointer}/pattern"),
                        rule,
                        f"pattern is not a valid regular expression: {_sanitize_text(str(exc))}",
                        [path],
                    )
                )
    for bound in ("minLength", "maxLength", "minItems", "maxItems", "minProperties", "maxProperties"):
        if bound in node and (not isinstance(node[bound], int) or isinstance(node[bound], bool) or node[bound] < 0):
            violations.append(
                _violation(
                    "JSON_SCHEMA_BOUND_INVALID",
                    "ERROR",
                    _doc_path(source_path, f"{pointer}/{bound}"),
                    rule,
                    f"{bound} must be a non-negative integer",
                    [path],
                )
            )


def validate_json_schema_document(
    doc: Any,
    source_path: str,
    *,
    rule: str = "json-schema-structural",
) -> list[dict]:
    violations: list[dict] = []
    if not isinstance(doc, (dict, bool)):
        return [
            _violation(
                "JSON_SCHEMA_INVALID",
                "ERROR",
                _doc_path(source_path, ""),
                rule,
                "JSON Schema document root must be an object or boolean",
                [source_path],
            )
        ]
    if isinstance(doc, dict) and "$schema" in doc and not isinstance(doc["$schema"], str):
        violations.append(
            _violation(
                "JSON_SCHEMA_VERSION_INVALID",
                "ERROR",
                _doc_path(source_path, "/$schema"),
                rule,
                "$schema must be a string",
                [source_path],
            )
        )
    _validate_json_schema_node(doc, doc, "", source_path, rule, violations)
    return _sort_violations(violations)


def _check_openapi_schema(
    doc: Any,
    schema: Any,
    pointer: str,
    source_path: str,
    rule: str,
    violations: list[dict],
    seen_refs: set[str] | None = None,
) -> None:
    if isinstance(schema, bool):
        return
    path = _doc_path(source_path, pointer)
    if not isinstance(schema, dict):
        violations.append(
            _violation("OPENAPI_SCHEMA_INVALID", "ERROR", path, rule, "schema must be an object or boolean", [path])
        )
        return
    seen = seen_refs if seen_refs is not None else set()
    if "$ref" in schema:
        ref = schema["$ref"]
        if not isinstance(ref, str) or not ref:
            violations.append(
                _violation("OPENAPI_REF_INVALID", "ERROR", _doc_path(source_path, pointer + "/$ref"), rule, "$ref must be a non-empty string", [path])
            )
        elif ref.startswith("#"):
            resolved = _resolve_local_ref(doc, ref)
            if resolved is _NO_DEPENDENCIES:
                violations.append(
                    _violation(
                        "OPENAPI_UNRESOLVED_REF",
                        "ERROR",
                        path,
                        rule,
                        f"unresolved local $ref: {_sanitize_text(ref, 160)}",
                        [path],
                    )
                )
            elif ref not in seen:
                seen.add(ref)
                _check_openapi_schema(doc, resolved, pointer, source_path, rule, violations, seen)
        else:
            violations.append(
                _violation(
                    "OPENAPI_EXTERNAL_REF_UNVERIFIED",
                    "WARNING",
                    path,
                    rule,
                    f"external $ref cannot be verified offline: {_sanitize_text(ref, 160)}",
                    [path],
                )
            )
    if "type" in schema:
        type_value = schema["type"]
        valid = (
            isinstance(type_value, str)
            and type_value in OPENAPI_TYPES
            or isinstance(type_value, list)
            and bool(type_value)
            and all(isinstance(item, str) and item in OPENAPI_TYPES for item in type_value)
        )
        if not valid:
            violations.append(
                _violation(
                    "OPENAPI_SCHEMA_TYPE_INVALID",
                    "ERROR",
                    _doc_path(source_path, pointer + "/type"),
                    rule,
                    f"invalid schema type: {type_value!r}",
                    [path],
                )
            )
    if "properties" in schema:
        props = schema["properties"]
        if not isinstance(props, dict):
            violations.append(
                _violation("OPENAPI_SCHEMA_PROPERTIES_INVALID", "ERROR", _doc_path(source_path, pointer + "/properties"), rule, "properties must be an object", [path])
            )
        else:
            for name in sorted(props):
                _check_openapi_schema(
                    doc,
                    props[name],
                    f"{pointer}/properties/{_jptr_escape(str(name))}",
                    source_path,
                    rule,
                    violations,
                    seen,
                )
    if "required" in schema:
        required = schema["required"]
        if not isinstance(required, list) or not all(isinstance(item, str) for item in required):
            violations.append(
                _violation("OPENAPI_SCHEMA_REQUIRED_INVALID", "ERROR", _doc_path(source_path, pointer + "/required"), rule, "required must be a list of strings", [path])
            )
    if "enum" in schema and not isinstance(schema["enum"], list):
        violations.append(
            _violation("OPENAPI_SCHEMA_ENUM_INVALID", "ERROR", _doc_path(source_path, pointer + "/enum"), rule, "enum must be a list", [path])
        )
    if "items" in schema:
        items = schema["items"]
        if isinstance(items, (dict, bool)):
            _check_openapi_schema(doc, items, f"{pointer}/items", source_path, rule, violations, seen)
        else:
            violations.append(
                _violation("OPENAPI_SCHEMA_ITEMS_INVALID", "ERROR", _doc_path(source_path, pointer + "/items"), rule, "items must be a schema object", [path])
            )
    for combinator in ("allOf", "oneOf", "anyOf"):
        if combinator in schema:
            values = schema[combinator]
            if not isinstance(values, list) or not values:
                violations.append(
                    _violation(
                        "OPENAPI_SCHEMA_COMBINATOR_INVALID",
                        "ERROR",
                        _doc_path(source_path, f"{pointer}/{combinator}"),
                        rule,
                        f"{combinator} must be a non-empty list of schemas",
                        [path],
                    )
                )
            else:
                for index, item in enumerate(values):
                    _check_openapi_schema(
                        doc,
                        item,
                        f"{pointer}/{combinator}/{index}",
                        source_path,
                        rule,
                        violations,
                        seen,
                    )
    if "additionalProperties" in schema:
        addl = schema["additionalProperties"]
        if isinstance(addl, dict):
            _check_openapi_schema(doc, addl, f"{pointer}/additionalProperties", source_path, rule, violations, seen)
        elif not isinstance(addl, bool):
            violations.append(
                _violation(
                    "OPENAPI_SCHEMA_ADDITIONAL_PROPERTIES_INVALID",
                    "ERROR",
                    _doc_path(source_path, f"{pointer}/additionalProperties"),
                    rule,
                    "additionalProperties must be an object or boolean",
                    [path],
                )
            )


def _check_openapi_parameters(
    doc: Any,
    parameters: Any,
    pointer: str,
    source_path: str,
    rule: str,
    violations: list[dict],
) -> None:
    if not isinstance(parameters, list):
        violations.append(
            _violation("OPENAPI_PARAMETERS_INVALID", "ERROR", _doc_path(source_path, pointer), rule, "parameters must be a list", [source_path])
        )
        return
    seen: set[tuple[str, str]] = set()
    for index, parameter in enumerate(parameters):
        param_ptr = f"{pointer}/{index}"
        path = _doc_path(source_path, param_ptr)
        if not isinstance(parameter, dict):
            violations.append(_violation("OPENAPI_PARAMETER_INVALID", "ERROR", path, rule, "parameter must be an object", [path]))
            continue
        if "$ref" in parameter:
            ref = parameter["$ref"]
            resolved = _resolve_local_ref(doc, ref) if isinstance(ref, str) and ref.startswith("#") else _NO_DEPENDENCIES
            if resolved is _NO_DEPENDENCIES:
                violations.append(
                    _violation(
                        "OPENAPI_UNRESOLVED_REF",
                        "ERROR",
                        path,
                        rule,
                        f"unresolved parameter $ref: {_sanitize_text(str(ref), 160)}",
                        [path],
                    )
                )
                continue
            if isinstance(resolved, dict):
                parameter = resolved
        name = parameter.get("name")
        location = parameter.get("in")
        if not isinstance(name, str) or not name:
            violations.append(_violation("OPENAPI_PARAMETER_NAME_MISSING", "ERROR", _doc_path(source_path, param_ptr + "/name"), rule, "parameter name is required", [path]))
        if location not in {"path", "query", "header", "cookie"}:
            violations.append(
                _violation(
                    "OPENAPI_PARAMETER_LOCATION_INVALID",
                    "ERROR",
                    _doc_path(source_path, param_ptr + "/in"),
                    rule,
                    f"parameter location must be path/query/header/cookie, got {location!r}",
                    [path],
                )
            )
        required = parameter.get("required")
        if location == "path" and required is not True:
            violations.append(
                _violation(
                    "OPENAPI_PATH_PARAMETER_NOT_REQUIRED",
                    "ERROR",
                    _doc_path(source_path, param_ptr + "/required"),
                    rule,
                    f"path parameter {name!r} must set required: true",
                    [path],
                )
            )
        if "required" in parameter and not isinstance(required, bool):
            violations.append(
                _violation("OPENAPI_PARAMETER_REQUIRED_INVALID", "ERROR", _doc_path(source_path, param_ptr + "/required"), rule, "parameter required must be boolean", [path])
            )
        if isinstance(name, str) and isinstance(location, str):
            key = (location, name)
            if key in seen:
                violations.append(
                    _violation(
                        "OPENAPI_DUPLICATE_PARAMETER",
                        "ERROR",
                        path,
                        rule,
                        f"duplicate parameter {name!r} in {location!r}",
                        [path],
                    )
                )
            seen.add(key)
        if "schema" in parameter:
            _check_openapi_schema(doc, parameter["schema"], param_ptr + "/schema", source_path, rule, violations)


def _check_openapi_response(
    doc: Any,
    response: Any,
    pointer: str,
    source_path: str,
    rule: str,
    violations: list[dict],
) -> None:
    path = _doc_path(source_path, pointer)
    if not isinstance(response, dict):
        violations.append(_violation("OPENAPI_RESPONSE_INVALID", "ERROR", path, rule, "response must be an object", [path]))
        return
    if "$ref" in response:
        ref = response["$ref"]
        resolved = _resolve_local_ref(doc, ref) if isinstance(ref, str) and ref.startswith("#") else _NO_DEPENDENCIES
        if resolved is _NO_DEPENDENCIES:
            violations.append(
                _violation(
                    "OPENAPI_UNRESOLVED_REF",
                    "ERROR",
                    path,
                    rule,
                    f"unresolved response $ref: {_sanitize_text(str(ref), 160)}",
                    [path],
                )
            )
        elif isinstance(resolved, dict):
            response = resolved
    description = response.get("description")
    if not isinstance(description, str) or not description.strip():
        violations.append(
            _violation(
                "OPENAPI_RESPONSE_DESCRIPTION_MISSING",
                "ERROR",
                _doc_path(source_path, pointer + "/description"),
                rule,
                "response description is required",
                [path],
            )
        )
    content = response.get("content")
    if content is not None:
        if not isinstance(content, dict):
            violations.append(_violation("OPENAPI_CONTENT_INVALID", "ERROR", _doc_path(source_path, pointer + "/content"), rule, "content must be an object", [path]))
        else:
            for media_type in sorted(content):
                media = content[media_type]
                if not isinstance(media, dict):
                    violations.append(
                        _violation(
                            "OPENAPI_MEDIA_TYPE_INVALID",
                            "ERROR",
                            _doc_path(source_path, f"{pointer}/content/{_jptr_escape(str(media_type))}"),
                            rule,
                            "media type object must be an object",
                            [path],
                        )
                    )
                    continue
                if "schema" in media:
                    _check_openapi_schema(
                        doc,
                        media["schema"],
                        f"{pointer}/content/{_jptr_escape(str(media_type))}/schema",
                        source_path,
                        rule,
                        violations,
                    )


def validate_openapi_document(
    doc: Any,
    source_path: str,
    *,
    rule: str = "openapi-3.x-structure",
) -> list[dict]:
    violations: list[dict] = []
    if not isinstance(doc, dict):
        return [
            _violation("OPENAPI_ROOT_INVALID", "ERROR", _doc_path(source_path, ""), rule, "OpenAPI document root must be an object", [source_path])
        ]
    version = doc.get("openapi")
    if not isinstance(version, str) or not re.fullmatch(r"3\.(?:0|1)\.\d+(?:[-+][0-9A-Za-z.-]+)?", version):
        violations.append(
            _violation(
                "OPENAPI_VERSION_INVALID",
                "ERROR",
                _doc_path(source_path, "/openapi"),
                rule,
                f"openapi must be a 3.x version string (for example 3.0.3 or 3.1.0), got {version!r}",
                [source_path],
            )
        )
    info = doc.get("info")
    if not isinstance(info, dict):
        violations.append(_violation("OPENAPI_INFO_MISSING", "ERROR", _doc_path(source_path, "/info"), rule, "info object is required", [source_path]))
    else:
        if not isinstance(info.get("title"), str) or not info.get("title", "").strip():
            violations.append(_violation("OPENAPI_INFO_TITLE_MISSING", "ERROR", _doc_path(source_path, "/info/title"), rule, "info.title must be a non-empty string", [source_path]))
        if not isinstance(info.get("version"), str) or not info.get("version", "").strip():
            violations.append(_violation("OPENAPI_INFO_VERSION_MISSING", "ERROR", _doc_path(source_path, "/info/version"), rule, "info.version must be a non-empty string", [source_path]))
    paths = doc.get("paths")
    if not isinstance(paths, dict):
        violations.append(_violation("OPENAPI_PATHS_MISSING", "ERROR", _doc_path(source_path, "/paths"), rule, "paths object is required", [source_path]))
        paths = {}
    operation_ids: dict[str, str] = {}
    for path_key in sorted(paths):
        path_item = paths[path_key]
        item_ptr = f"/paths/{_jptr_escape(str(path_key))}"
        item_path = _doc_path(source_path, item_ptr)
        if not isinstance(path_key, str) or not path_key.startswith("/"):
            violations.append(
                _violation("OPENAPI_PATH_INVALID", "ERROR", item_path, rule, f"path must start with '/', got {path_key!r}", [item_path])
            )
        if not isinstance(path_item, dict):
            violations.append(_violation("OPENAPI_PATH_ITEM_INVALID", "ERROR", item_path, rule, "path item must be an object", [item_path]))
            continue
        if "$ref" in path_item:
            ref = path_item["$ref"]
            if not isinstance(ref, str) or (ref.startswith("#") and _resolve_local_ref(doc, ref) is _NO_DEPENDENCIES):
                violations.append(
                    _violation("OPENAPI_UNRESOLVED_REF", "ERROR", _doc_path(source_path, item_ptr + "/$ref"), rule, f"unresolved path item $ref: {_sanitize_text(str(ref), 160)}", [item_path])
                )
        if "parameters" in path_item:
            _check_openapi_parameters(doc, path_item["parameters"], item_ptr + "/parameters", source_path, rule, violations)
        for method in METHODS:
            if method not in path_item:
                continue
            operation = path_item[method]
            op_ptr = f"{item_ptr}/{method}"
            op_path = _doc_path(source_path, op_ptr)
            if not isinstance(operation, dict):
                violations.append(_violation("OPENAPI_OPERATION_INVALID", "ERROR", op_path, rule, "operation must be an object", [op_path]))
                continue
            op_id = operation.get("operationId")
            if op_id is not None:
                if not isinstance(op_id, str) or not op_id.strip():
                    violations.append(_violation("OPENAPI_OPERATION_ID_INVALID", "ERROR", _doc_path(source_path, op_ptr + "/operationId"), rule, "operationId must be a non-empty string", [op_path]))
                elif op_id in operation_ids:
                    violations.append(
                        _violation(
                            "OPENAPI_DUPLICATE_OPERATION_ID",
                            "ERROR",
                            _doc_path(source_path, op_ptr + "/operationId"),
                            rule,
                            f"duplicate operationId {op_id!r} (also at {operation_ids[op_id]})",
                            [op_path, operation_ids[op_id]],
                        )
                    )
                else:
                    operation_ids[op_id] = _doc_path(source_path, op_ptr + "/operationId")
            if "parameters" in operation:
                _check_openapi_parameters(doc, operation["parameters"], op_ptr + "/parameters", source_path, rule, violations)
            responses = operation.get("responses")
            if not isinstance(responses, dict) or not responses:
                violations.append(
                    _violation(
                        "OPENAPI_RESPONSES_MISSING",
                        "ERROR",
                        _doc_path(source_path, op_ptr + "/responses"),
                        rule,
                        "operation responses must be a non-empty object",
                        [op_path],
                    )
                )
            else:
                for code in sorted(responses, key=str):
                    code_s = str(code)
                    code_ptr = f"{op_ptr}/responses/{_jptr_escape(code_s)}"
                    if not re.fullmatch(r"(?:[1-5](?:[0-9]{2}|XX)|default)", code_s):
                        violations.append(
                            _violation(
                                "OPENAPI_RESPONSE_CODE_INVALID",
                                "ERROR",
                                _doc_path(source_path, code_ptr),
                                rule,
                                f"invalid response code {code_s!r}; expected 1XX-5XX, 3-digit status or default",
                                [op_path],
                            )
                        )
                    _check_openapi_response(doc, responses[code], code_ptr, source_path, rule, violations)
            if "requestBody" in operation:
                request_body = operation["requestBody"]
                rb_ptr = op_ptr + "/requestBody"
                rb_path = _doc_path(source_path, rb_ptr)
                if not isinstance(request_body, dict):
                    violations.append(_violation("OPENAPI_REQUEST_BODY_INVALID", "ERROR", rb_path, rule, "requestBody must be an object", [rb_path]))
                else:
                    if "$ref" in request_body:
                        ref = request_body["$ref"]
                        resolved = _resolve_local_ref(doc, ref) if isinstance(ref, str) and ref.startswith("#") else _NO_DEPENDENCIES
                        if resolved is _NO_DEPENDENCIES:
                            violations.append(_violation("OPENAPI_UNRESOLVED_REF", "ERROR", rb_path, rule, f"unresolved requestBody $ref: {_sanitize_text(str(ref), 160)}", [rb_path]))
                        elif isinstance(resolved, dict):
                            request_body = resolved
                    if "required" in request_body and not isinstance(request_body["required"], bool):
                        violations.append(_violation("OPENAPI_REQUEST_BODY_REQUIRED_INVALID", "ERROR", _doc_path(source_path, rb_ptr + "/required"), rule, "requestBody.required must be boolean", [rb_path]))
                    content = request_body.get("content")
                    if content is not None:
                        if not isinstance(content, dict):
                            violations.append(_violation("OPENAPI_CONTENT_INVALID", "ERROR", _doc_path(source_path, rb_ptr + "/content"), rule, "content must be an object", [rb_path]))
                        else:
                            for media_type in sorted(content):
                                media = content[media_type]
                                media_ptr = f"{rb_ptr}/content/{_jptr_escape(str(media_type))}"
                                if not isinstance(media, dict):
                                    violations.append(_violation("OPENAPI_MEDIA_TYPE_INVALID", "ERROR", _doc_path(source_path, media_ptr), rule, "media type object must be an object", [rb_path]))
                                elif "schema" in media:
                                    _check_openapi_schema(doc, media["schema"], media_ptr + "/schema", source_path, rule, violations)
    components = doc.get("components")
    if components is not None:
        if not isinstance(components, dict):
            violations.append(_violation("OPENAPI_COMPONENTS_INVALID", "ERROR", _doc_path(source_path, "/components"), rule, "components must be an object", [source_path]))
        else:
            known_sections = {
                "schemas",
                "responses",
                "parameters",
                "examples",
                "requestBodies",
                "headers",
                "securitySchemes",
                "links",
                "callbacks",
                "pathItems",
            }
            for section in sorted(components):
                value = components[section]
                section_ptr = f"/components/{_jptr_escape(str(section))}"
                if section.startswith("x-"):
                    continue
                if section not in known_sections:
                    violations.append(_violation("OPENAPI_COMPONENT_SECTION_UNKNOWN", "WARNING", _doc_path(source_path, section_ptr), rule, f"unknown components section {section!r}", [source_path]))
                    continue
                if not isinstance(value, dict):
                    violations.append(_violation("OPENAPI_COMPONENTS_SECTION_INVALID", "ERROR", _doc_path(source_path, section_ptr), rule, f"components.{section} must be an object", [source_path]))
                    continue
                for name in sorted(value):
                    item_ptr = f"{section_ptr}/{_jptr_escape(str(name))}"
                    item = value[name]
                    if section == "schemas":
                        _check_openapi_schema(doc, item, item_ptr, source_path, rule, violations)
                    elif section == "parameters":
                        _check_openapi_parameters(doc, [item], item_ptr, source_path, rule, violations)
                    elif section == "responses":
                        _check_openapi_response(doc, item, item_ptr, source_path, rule, violations)
    if "servers" in doc:
        servers = doc["servers"]
        if not isinstance(servers, list):
            violations.append(_violation("OPENAPI_SERVERS_INVALID", "ERROR", _doc_path(source_path, "/servers"), rule, "servers must be a list", [source_path]))
        else:
            for index, server in enumerate(servers):
                if not isinstance(server, dict) or not isinstance(server.get("url"), str) or not server.get("url"):
                    violations.append(_violation("OPENAPI_SERVER_INVALID", "ERROR", _doc_path(source_path, f"/servers/{index}"), rule, "server must be an object with a non-empty url", [source_path]))
    if "tags" in doc:
        tags = doc["tags"]
        if not isinstance(tags, list):
            violations.append(_violation("OPENAPI_TAGS_INVALID", "ERROR", _doc_path(source_path, "/tags"), rule, "tags must be a list", [source_path]))
        else:
            for index, tag in enumerate(tags):
                if not isinstance(tag, dict) or not isinstance(tag.get("name"), str) or not tag.get("name"):
                    violations.append(_violation("OPENAPI_TAG_INVALID", "ERROR", _doc_path(source_path, f"/tags/{index}"), rule, "tag must be an object with a non-empty name", [source_path]))
    return _sort_violations(violations)


def validate_asyncapi_document(
    doc: Any,
    source_path: str,
    *,
    rule: str = "asyncapi-2.x-3.x-structure",
) -> list[dict]:
    violations: list[dict] = []
    if not isinstance(doc, dict):
        return [_violation("ASYNCAPI_ROOT_INVALID", "ERROR", _doc_path(source_path, ""), rule, "AsyncAPI document root must be an object", [source_path])]
    version = doc.get("asyncapi")
    if not isinstance(version, str) or not re.fullmatch(r"[23]\.\d+(?:\.\d+)?(?:[-+][0-9A-Za-z.-]+)?", version):
        violations.append(
            _violation("ASYNCAPI_VERSION_INVALID", "ERROR", _doc_path(source_path, "/asyncapi"), rule, "asyncapi must be a 2.x or 3.x version string", [source_path])
        )
    info = doc.get("info")
    if not isinstance(info, dict) or not isinstance(info.get("title"), str) or not isinstance(info.get("version"), str):
        violations.append(_violation("ASYNCAPI_INFO_INVALID", "ERROR", _doc_path(source_path, "/info"), rule, "info.title and info.version are required strings", [source_path]))
    channels = doc.get("channels")
    if not isinstance(channels, dict):
        violations.append(_violation("ASYNCAPI_CHANNELS_MISSING", "ERROR", _doc_path(source_path, "/channels"), rule, "channels object is required", [source_path]))
    else:
        for channel_name in sorted(channels):
            channel = channels[channel_name]
            c_ptr = f"/channels/{_jptr_escape(str(channel_name))}"
            if not isinstance(channel, dict):
                violations.append(_violation("ASYNCAPI_CHANNEL_INVALID", "ERROR", _doc_path(source_path, c_ptr), rule, "channel must be an object", [source_path]))
                continue
            messages = channel.get("messages")
            if messages is not None:
                if not isinstance(messages, dict):
                    violations.append(_violation("ASYNCAPI_MESSAGES_INVALID", "ERROR", _doc_path(source_path, c_ptr + "/messages"), rule, "channel messages must be an object", [source_path]))
                else:
                    for msg_name in sorted(messages):
                        message = messages[msg_name]
                        if not isinstance(message, dict):
                            violations.append(_violation("ASYNCAPI_MESSAGE_INVALID", "ERROR", _doc_path(source_path, f"{c_ptr}/messages/{_jptr_escape(str(msg_name))}"), rule, "message must be an object", [source_path]))
    return _sort_violations(violations)


# ---------------------------------------------------------------------------
# Text contract validation (SQL, ADR, AGENTS, coverage)


def _validate_sql_text(text: str, source_path: str, contract_type: str) -> list[dict]:
    rule = _rule_for(contract_type)
    violations: list[dict] = []
    if not text.strip():
        return [_violation("SQL_EMPTY", "ERROR", source_path, rule, "SQL contract is empty", [source_path])]
    without_comments = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    without_comments = re.sub(r"--[^\n]*", " ", without_comments)
    if not without_comments.strip():
        return [_violation("SQL_EMPTY", "ERROR", source_path, rule, "SQL contract contains comments only", [source_path])]
    keyword_re = re.compile(
        r"(?i)\b(?:CREATE|ALTER|DROP|INSERT|UPDATE|DELETE|SELECT|WITH|BEGIN|COMMIT|ROLLBACK|"
        r"TRUNCATE|GRANT|REVOKE|COMMENT|ANALYZE|VACUUM|RENAME)\b"
    )
    if not keyword_re.search(without_comments):
        violations.append(
            _violation(
                "SQL_INVALID",
                "ERROR",
                source_path,
                rule,
                "no recognizable SQL statement keyword found",
                [source_path],
            )
        )
    if contract_type == "migration":
        basename = Path(source_path).name
        versioned_name = bool(
            re.match(r"^(?:\d{3,}|20\d{2}[-_]?\d{2}(?:[-_]?\d{2})?)[-_]", basename)
        )
        header_version = bool(
            re.search(r"(?im)^\s*--\s*(?:migration|version)\s*:\s*\S+", text[:4000])
        )
        if not versioned_name and not header_version:
            violations.append(
                _violation(
                    "MIGRATION_VERSION_MISSING",
                    "WARNING",
                    source_path,
                    rule,
                    "migration filename has no ordered numeric prefix and no '-- migration:'/'-- version:' header",
                    [source_path],
                )
            )
    return _sort_violations(violations)


def _validate_adr_text(text: str, source_path: str) -> list[dict]:
    rule = "adr-presence-metadata"
    violations: list[dict] = []
    if not text.strip():
        return [_violation("ADR_EMPTY", "ERROR", source_path, rule, "ADR document is empty", [source_path])]
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or not lines[0].startswith("# ") or len(lines[0][2:].strip()) < 2:
        violations.append(
            _violation("ADR_TITLE_MISSING", "ERROR", source_path, rule, "ADR must start with a non-empty level-1 markdown heading", [source_path])
        )
    meta = _field_metadata(text)
    missing = [key for key in ("status", "date") if not meta.get(key)]
    if missing:
        violations.append(
            _violation(
                "ADR_METADATA_MISSING",
                "ERROR",
                source_path,
                rule,
                f"ADR missing required metadata: {', '.join(missing)}",
                [source_path],
            )
        )
    return _sort_violations(violations)


def _validate_agents_text(text: str, source_path: str) -> list[dict]:
    rule = "agents-standard-presence"
    if not text.strip():
        return [_violation("AGENTS_STANDARD_EMPTY", "ERROR", source_path, rule, "AGENTS.md is empty", [source_path])]
    if not re.search(r"(?m)^#\s+\S", text):
        return [
            _violation(
                "AGENTS_STANDARD_HEADING_MISSING",
                "ERROR",
                source_path,
                rule,
                "AGENTS.md must contain at least one level-1 markdown heading",
                [source_path],
            )
        ]
    return []


def _validate_coverage_policy_text(text: str, source_path: str, contract_type: str) -> list[dict]:
    rule = "coverage-policy-syntax"
    suffix = Path(source_path).suffix.lower()
    if Path(source_path).name.lower() == ".coveragerc" or suffix in {".ini", ".cfg"}:
        if not text.strip() or not re.search(r"(?m)^\s*\[[^\]]+\]\s*$", text):
            return [
                _violation(
                    "COVERAGE_POLICY_INVALID",
                    "ERROR",
                    source_path,
                    rule,
                    "coverage policy config must contain at least one [section] header",
                    [source_path],
                )
            ]
        return []
    if suffix == ".json":
        doc, violations = _load_json_document(text, source_path)
        if violations:
            return violations
    else:
        doc, violations = _load_yaml_document(text, source_path, rule=rule)
        if violations:
            return violations
    if not isinstance(doc, dict) or not doc:
        return [
            _violation(
                "COVERAGE_POLICY_INVALID",
                "ERROR",
                source_path,
                rule,
                "coverage policy must be a non-empty object",
                [source_path],
            )
        ]
    return []


def _validate_yaml_root(doc: Any, source_path: str, rule: str) -> list[dict]:
    if not isinstance(doc, (dict, list)) or not doc:
        return [
            _violation(
                "YAML_POLICY_ROOT_INVALID",
                "ERROR",
                source_path,
                rule,
                "YAML policy root must be a non-empty object or list",
                [source_path],
            )
        ]
    return []


def _validate_content(contract_type: str, source_path: str, data: bytes) -> list[dict]:
    rule = _rule_for(contract_type)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        return [
            _violation(
                "SOURCE_NOT_UTF8",
                "ERROR",
                source_path,
                "encoding",
                f"contract source is not valid UTF-8: {_sanitize_text(str(exc))}",
                [source_path],
            )
        ]
    suffix = Path(source_path).suffix.lower()
    json_path = suffix == ".json"
    if contract_type == "openapi":
        doc, load_violations = _load_structured_document(
            text, source_path, json_path=json_path, rule=rule
        )
        if load_violations:
            return _sort_violations(load_violations)
        return validate_openapi_document(doc, source_path, rule=rule)
    if contract_type == "asyncapi":
        doc, load_violations = _load_structured_document(
            text, source_path, json_path=json_path, rule=rule
        )
        if load_violations:
            return _sort_violations(load_violations)
        return validate_asyncapi_document(doc, source_path, rule=rule)
    if contract_type == "json_schema":
        doc, load_violations = _load_json_document(text, source_path)
        if load_violations:
            return _sort_violations(load_violations)
        return validate_json_schema_document(doc, source_path, rule=rule)
    if contract_type == "event_schema":
        doc, load_violations = _load_structured_document(
            text, source_path, json_path=json_path, rule=rule
        )
        if load_violations:
            return _sort_violations(load_violations)
        return validate_json_schema_document(doc, source_path, rule=rule)
    if contract_type == "yaml_policy":
        doc, load_violations = _load_yaml_document(text, source_path, rule=rule)
        if load_violations:
            return _sort_violations(load_violations)
        return _validate_yaml_root(doc, source_path, rule)
    if contract_type == "coverage_policy":
        return _validate_coverage_policy_text(text, source_path, contract_type)
    if contract_type in {"sql_schema", "migration"}:
        return _validate_sql_text(text, source_path, contract_type)
    if contract_type == "adr":
        return _validate_adr_text(text, source_path)
    if contract_type == "agents_standard":
        return _validate_agents_text(text, source_path)
    if not text.strip():
        return [_violation("CONTRACT_EMPTY", "ERROR", source_path, rule, "contract file is empty", [source_path])]
    return []


def validate_contract_file(
    path: Path | str,
    contract_type: str | None = None,
    *,
    source_path: str | None = None,
) -> dict:
    target = Path(path)
    rel = source_path or target.name
    if not target.exists() or not target.is_file():
        violations = [
            _violation("SOURCE_MISSING", "ERROR", rel, "contract-file", "contract file does not exist", [rel])
        ]
        return {
            "path": rel,
            "contract_type": contract_type or "other",
            "validation_rule": _rule_for(contract_type or "other"),
            "status": "FAIL",
            "violations": violations,
        }
    try:
        data = target.read_bytes()
    except OSError as exc:
        violations = [
            _violation("SOURCE_UNREADABLE", "ERROR", rel, "contract-file", f"cannot read file: {_sanitize_text(str(exc))}", [rel])
        ]
        return {
            "path": rel,
            "contract_type": contract_type or "other",
            "validation_rule": _rule_for(contract_type or "other"),
            "status": "FAIL",
            "violations": violations,
        }
    if _looks_secret_text(data.decode("utf-8", errors="ignore")):
        violations = [
            _violation(
                "SECRET_LIKE_SOURCE",
                "ERROR",
                rel,
                "secret-guard",
                "source looks secret-bearing and is not validated or copied",
                [rel],
            )
        ]
        return {
            "path": rel,
            "contract_type": contract_type or "other",
            "validation_rule": _rule_for(contract_type or "other"),
            "status": "FAIL",
            "violations": violations,
        }
    ctype = contract_type or _classify_file(rel, data) or "other"
    if ctype not in CONTRACT_TYPE_SET:
        raise UsageError(f"unknown contract type: {ctype!r}")
    violations = _validate_content(ctype, rel, data)
    status = _status_for_violations(violations)
    return {
        "path": rel,
        "contract_type": ctype,
        "validation_rule": _rule_for(ctype),
        "status": status,
        "violations": _sort_violations(violations),
    }


def validate_yaml_policy_text(
    text: str,
    source_path: str,
    *,
    rule: str = "yaml-policy-syntax",
) -> list[dict]:
    """Validate a YAML policy string; returns violations (DEPENDENCY_MISSING if no PyYAML)."""
    doc, violations = _load_yaml_document(text, source_path, rule=rule)
    if violations:
        return _sort_violations(violations)
    return _sort_violations(_validate_yaml_root(doc, source_path, rule))


# ---------------------------------------------------------------------------
# Exceptions


def _empty_exceptions_report() -> dict:
    return {"provided": 0, "applied": [], "rejected": []}


def _normalize_exceptions(exceptions: Any) -> list[Any]:
    if exceptions is None:
        return []
    if isinstance(exceptions, list):
        return list(exceptions)
    if isinstance(exceptions, dict) and isinstance(exceptions.get("exceptions"), list):
        return list(exceptions["exceptions"])
    raise UsageError("exceptions must be a JSON list or an object with an 'exceptions' list")


def apply_exceptions(
    violations: Sequence[Mapping[str, Any]],
    exceptions: Any,
    *,
    observed_at: str,
) -> tuple[list[dict], dict]:
    """Apply valid, unexpired, scoped exceptions; never suppress on invalid/expired entries."""
    observed_dt = _parse_timestamp(normalize_timestamp(observed_at, field="observed_at")).replace(microsecond=0)
    entries = _normalize_exceptions(exceptions)
    valid: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    required_fields = ("owner", "reason", "scope", "expires_at", "approval_ref")

    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            rejected.append({"index": index, "exception_id": None, "code": "INVALID_EXCEPTION", "message": "exception must be an object"})
            continue
        raw_id = entry.get("exception_id", entry.get("id"))
        exception_id = _safe_metadata_text(raw_id) if raw_id is not None else None
        if raw_id is not None and exception_id is None:
            rejected.append({"index": index, "exception_id": None, "code": "INVALID_EXCEPTION", "message": "exception_id is invalid or secret-bearing"})
            continue
        if exception_id is None:
            exception_id = f"EX-{index + 1}"
        missing = []
        cleaned: dict[str, Any] = {}
        for fieldname in required_fields:
            value = entry.get(fieldname)
            safe = _safe_metadata_text(value, 400) if isinstance(value, str) else None
            if not isinstance(value, str) or not value.strip():
                missing.append(fieldname)
            elif safe is None:
                missing.append(f"{fieldname}(invalid)")
            else:
                cleaned[fieldname] = safe
        if missing:
            rejected.append(
                {
                    "index": index,
                    "exception_id": exception_id,
                    "code": "INVALID_EXCEPTION",
                    "message": f"exception missing/invalid fields: {', '.join(missing)}",
                }
            )
            continue
        if cleaned["scope"] in {"*", "**", "all", "ANY", "any"}:
            rejected.append(
                {
                    "index": index,
                    "exception_id": exception_id,
                    "code": "INVALID_EXCEPTION",
                    "message": "exception scope must be specific (path/glob, contract:<id>, or code:<CODE>), not global",
                }
            )
            continue
        try:
            expires_dt = _parse_timestamp(cleaned["expires_at"])
        except (ValueError, TypeError):
            rejected.append(
                {
                    "index": index,
                    "exception_id": exception_id,
                    "code": "INVALID_EXCEPTION",
                    "message": "expires_at is not a valid UTC ISO-8601 timestamp",
                }
            )
            continue
        if expires_dt <= observed_dt:
            rejected.append(
                {
                    "index": index,
                    "exception_id": exception_id,
                    "code": "EXPIRED",
                    "message": f"exception expired at {cleaned['expires_at']} (observed {observed_dt.strftime('%Y-%m-%dT%H:%M:%SZ')})",
                }
            )
            continue
        raw_codes = entry.get("codes", entry.get("violation_codes"))
        codes: list[str] = []
        if raw_codes is not None:
            if not isinstance(raw_codes, list) or not all(
                isinstance(item, str) and item.strip() for item in raw_codes
            ):
                rejected.append(
                    {
                        "index": index,
                        "exception_id": exception_id,
                        "code": "INVALID_EXCEPTION",
                        "message": "codes/violation_codes must be a list of non-empty strings",
                    }
                )
                continue
            codes = [item.strip() for item in raw_codes]
        valid.append(
            {
                "index": index,
                "exception_id": exception_id,
                "owner": cleaned["owner"],
                "reason": cleaned["reason"],
                "scope": cleaned["scope"],
                "expires_at": cleaned["expires_at"],
                "approval_ref": cleaned["approval_ref"],
                "codes": codes,
            }
        )

    def _matches(exception: Mapping[str, Any], violation: Mapping[str, Any]) -> bool:
        scope = str(exception["scope"])
        code = str(violation.get("code", ""))
        codes = exception.get("codes") or []
        if codes and not any(fnmatch.fnmatch(code, pattern) for pattern in codes):
            return False
        if scope.startswith("code:"):
            return fnmatch.fnmatch(code, scope[5:])
        if scope.startswith("contract:"):
            cid = violation.get("contract_id") or ""
            return bool(cid) and fnmatch.fnmatch(str(cid), scope[9:])
        path = str(violation.get("path", ""))
        base = path.split("#", 1)[0]
        if fnmatch.fnmatch(path, scope) or fnmatch.fnmatch(base, scope):
            return True
        cid = violation.get("contract_id")
        return bool(cid) and fnmatch.fnmatch(str(cid), scope)

    matched_counts = {id(exc): 0 for exc in valid}
    result: list[dict] = []
    for violation in violations:
        item = dict(violation)
        item["evidence"] = list(violation.get("evidence", []))
        for exception in valid:
            if _matches(exception, item):
                item["suppressed_by"] = exception["exception_id"]
                matched_counts[id(exception)] += 1
                break
        result.append(item)

    applied = [
        {
            "exception_id": exc["exception_id"],
            "owner": exc["owner"],
            "scope": exc["scope"],
            "expires_at": exc["expires_at"],
            "approval_ref": exc["approval_ref"],
            "matched_violations": matched_counts[id(exc)],
        }
        for exc in valid
    ]
    report = {
        "provided": len(entries),
        "applied": applied,
        "rejected": rejected,
    }
    return _sort_violations(result), report


# ---------------------------------------------------------------------------
# Registry reference verification and receipts


def _empty_receipt_summary(records_checked: int = 0) -> dict:
    return {
        "records_checked": records_checked,
        "violations_total": 0,
        "errors": 0,
        "warnings": 0,
        "info": 0,
        "suppressed": 0,
    }


def _finalize_receipt(
    *,
    operation: str,
    observed_at: str,
    project_id: str,
    repository_id: str,
    source_sha: str,
    baseline_sha: str | None,
    violations: Sequence[dict],
    exceptions_report: dict,
    checks: Sequence[dict],
    registry: Mapping[str, Any] | None = None,
    diff: Mapping[str, Any] | None = None,
    policy: Mapping[str, Any] | None = None,
    clients: Mapping[str, Any] | None = None,
    gaps: Sequence[str] | None = None,
    empty: bool = False,
    extra_summary: Mapping[str, Any] | None = None,
) -> dict:
    _validate_sha(source_sha, "source_sha", allow_none=False)
    _validate_sha(baseline_sha, "baseline_sha", allow_none=True)
    sorted_violations = _sort_violations(violations)
    active = [v for v in sorted_violations if not v.get("suppressed_by")]
    errors = [v for v in active if v.get("severity") == "ERROR"]
    warnings = [v for v in active if v.get("severity") == "WARNING"]
    infos = [v for v in active if v.get("severity") == "INFO"]
    suppressed = [v for v in sorted_violations if v.get("suppressed_by")]
    non_dependency_errors = [v for v in errors if v.get("code") != "DEPENDENCY_MISSING"]
    dependency_errors = [v for v in errors if v.get("code") == "DEPENDENCY_MISSING"]
    if non_dependency_errors:
        status = "FAIL"
    elif dependency_errors:
        status = "BLOCKED"
    elif empty:
        status = "NOT_RUN"
    elif warnings:
        status = "PARTIAL"
    else:
        status = "PASS"
    summary = {
        "records_checked": len(checks) if operation != "diff" else 0,
        "violations_total": len(sorted_violations),
        "errors": len(errors),
        "warnings": len(warnings),
        "info": len(infos),
        "suppressed": len(suppressed),
    }
    if extra_summary:
        summary.update(dict(extra_summary))
    payload: dict[str, Any] = {
        "schema": RECEIPT_SCHEMA,
        "version": SCHEMA_VERSION,
        "operation": operation,
        "observed_at": observed_at,
        "project_id": project_id,
        "repository_id": repository_id,
        "source_sha": source_sha,
        "baseline_sha": baseline_sha,
        "status": status,
        "ok": status in {"PASS", "PARTIAL"},
        "summary": summary,
        "violations": sorted_violations,
        "exceptions": exceptions_report,
        "checks": list(checks),
    }
    if registry is not None:
        payload["registry"] = dict(registry)
    if diff is not None:
        payload["diff"] = dict(diff)
    if policy is not None:
        payload["policy"] = dict(policy)
    if clients is not None:
        payload["clients"] = dict(clients)
    if gaps:
        payload["gaps"] = sorted(gaps)
    return payload


def receipt_exit_code(receipt: Mapping[str, Any]) -> int:
    status = receipt.get("status")
    if status in {"PASS", "PARTIAL"}:
        return 0
    if status == "FAIL":
        return 1
    return 2


def _verify_path_sha(
    root: Path,
    head_sha: str,
    head_blobs: Mapping[str, str],
    rel_path: str,
    sha: str,
) -> str:
    """Return OK, STALE, MISSING or INVALID for a path@sha reference."""
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha):
        return "INVALID"
    try:
        rel = _validate_relative_path(rel_path)
    except UsageError:
        return "INVALID"
    full = root / rel
    try:
        resolved = full.resolve(strict=True)
    except FileNotFoundError:
        return "MISSING"
    except OSError:
        return "INVALID"
    if resolved != root and root not in resolved.parents:
        return "INVALID"
    if not resolved.is_file():
        return "MISSING"
    try:
        data = resolved.read_bytes()
    except OSError:
        return "INVALID"
    current_blob = git_blob_sha(data)
    current_sha256 = sha256_bytes(data)
    if len(sha) == 64:
        return "OK" if sha == current_sha256 else "STALE"
    if sha == current_blob:
        return "OK"
    if sha == head_sha:
        return "OK" if head_blobs.get(rel) == current_blob else "STALE"
    probe = _run_git(root, ["cat-file", "-t", sha], check=False)
    if probe.returncode != 0:
        return "STALE"
    object_type = probe.stdout.strip()
    if object_type == "blob":
        return "OK" if sha == current_blob else "STALE"
    if object_type == "commit":
        rev = _run_git(root, ["rev-parse", "--verify", f"{sha}:{rel}"], check=False)
        if rev.returncode != 0:
            return "STALE"
        return "OK" if rev.stdout.strip() == current_blob else "STALE"
    return "STALE"


def _parse_path_ref(ref: str) -> tuple[str, str] | None:
    if not isinstance(ref, str) or "@" not in ref:
        return None
    if ref.startswith(("sha256:", "git:", "http://", "https://")):
        return None
    path_part, sha_part = ref.rsplit("@", 1)
    if not path_part or not sha_part:
        return None
    if not re.fullmatch(r"[0-9a-fA-F]{7,64}", sha_part):
        return None
    return path_part, sha_part.lower()


def _verify_evidence_refs(
    root: Path,
    head_sha: str,
    head_blobs: Mapping[str, str],
    record: Mapping[str, Any],
) -> tuple[list[dict], list[dict]]:
    violations: list[dict] = []
    statuses: list[dict] = []
    contract_id = record.get("contract_id")
    source_path = str(record.get("source_path", ""))
    for ref in record.get("evidence_refs", []) or []:
        if not isinstance(ref, str) or "@" not in ref:
            continue
        parsed = _parse_path_ref(ref)
        if parsed is None:
            violations.append(
                _violation(
                    "REFERENCE_INVALID",
                    "ERROR",
                    source_path,
                    "path-sha-reference",
                    f"invalid path@sha evidence reference: {_sanitize_text(ref, 200)}",
                    [source_path],
                    contract_id=contract_id,
                )
            )
            statuses.append({"ref": _sanitize_text(ref, 200), "status": "INVALID"})
            continue
        rel_path, sha = parsed
        status = _verify_path_sha(root, head_sha, head_blobs, rel_path, sha)
        statuses.append({"ref": f"{rel_path}@{sha[:12]}", "status": status})
        if status == "OK":
            continue
        if status == "MISSING":
            code = "REFERENCE_MISSING"
            message = f"evidence reference path is missing: {rel_path}@{sha}"
        elif status == "INVALID":
            code = "REFERENCE_INVALID"
            message = f"evidence reference is invalid: {_sanitize_text(ref, 200)}"
        else:
            code = "STALE_REFERENCE"
            message = f"evidence reference is stale: {rel_path}@{sha} does not match current source"
        violations.append(
            _violation(
                code,
                "ERROR",
                source_path,
                "path-sha-reference",
                message,
                [f"{rel_path}@{sha[:12]}"],
                contract_id=contract_id,
            )
        )
    return violations, statuses


def _check_record_source(
    root: Path,
    head_sha: str,
    head_blobs: Mapping[str, str],
    record: Mapping[str, Any],
    *,
    validate_content: bool,
) -> tuple[list[dict], bytes | None]:
    violations: list[dict] = []
    contract_id = record.get("contract_id")
    source_path_value = record.get("source_path")
    try:
        source_path = _validate_relative_path(source_path_value, "source_path")
    except UsageError as exc:
        return (
            [
                _violation(
                    "SOURCE_PATH_INVALID",
                    "ERROR",
                    str(source_path_value)[:120] or "<invalid>",
                    "registry-source-reference",
                    str(exc),
                    [str(contract_id or "<unknown>")],
                    contract_id=contract_id if isinstance(contract_id, str) else None,
                )
            ],
            None,
        )
    commit_sha = record.get("commit_sha")
    if not isinstance(commit_sha, str) or not _SHA40_RE.fullmatch(commit_sha):
        violations.append(
            _violation(
                "REGISTRY_SCHEMA_INVALID",
                "ERROR",
                source_path,
                "registry-record",
                "record commit_sha must be a 40-character lowercase hexadecimal SHA",
                [source_path],
                contract_id=contract_id if isinstance(contract_id, str) else None,
            )
        )
    elif commit_sha != head_sha:
        violations.append(
            _violation(
                "SOURCE_COMMIT_STALE",
                "WARNING",
                source_path,
                "git-commit-pin",
                f"registry pins commit {commit_sha} but repository HEAD is {head_sha}",
                [f"expected={commit_sha}", f"actual={head_sha}"],
                contract_id=contract_id if isinstance(contract_id, str) else None,
            )
        )
    full = root / source_path
    try:
        resolved = full.resolve(strict=True)
    except FileNotFoundError:
        violations.append(
            _violation(
                "SOURCE_MISSING",
                "ERROR",
                source_path,
                "registry-source-reference",
                f"source file does not exist: {source_path}",
                [f"{source_path}@{record.get('commit_sha', 'UNKNOWN')}"],
                contract_id=contract_id if isinstance(contract_id, str) else None,
            )
        )
        return violations, None
    except OSError:
        violations.append(
            _violation(
                "SOURCE_UNREADABLE",
                "ERROR",
                source_path,
                "registry-source-reference",
                f"source file is unreadable: {source_path}",
                [source_path],
                contract_id=contract_id if isinstance(contract_id, str) else None,
            )
        )
        return violations, None
    if resolved != root and root not in resolved.parents:
        violations.append(
            _violation(
                "SOURCE_OUTSIDE_REPOSITORY",
                "ERROR",
                source_path,
                "registry-source-reference",
                "source path resolves outside repository root",
                [source_path],
                contract_id=contract_id if isinstance(contract_id, str) else None,
            )
        )
        return violations, None
    if not resolved.is_file():
        violations.append(
            _violation(
                "SOURCE_MISSING",
                "ERROR",
                source_path,
                "registry-source-reference",
                f"source path is not a regular file: {source_path}",
                [source_path],
                contract_id=contract_id if isinstance(contract_id, str) else None,
            )
        )
        return violations, None
    try:
        data = resolved.read_bytes()
    except OSError:
        violations.append(
            _violation(
                "SOURCE_UNREADABLE",
                "ERROR",
                source_path,
                "registry-source-reference",
                f"source file is unreadable: {source_path}",
                [source_path],
                contract_id=contract_id if isinstance(contract_id, str) else None,
            )
        )
        return violations, None
    actual_sha256 = sha256_bytes(data)
    expected_sha256 = record.get("content_sha256")
    if not isinstance(expected_sha256, str) or not _SHA256_RE.fullmatch(expected_sha256):
        violations.append(
            _violation(
                "REGISTRY_SCHEMA_INVALID",
                "ERROR",
                source_path,
                "registry-record",
                "record content_sha256 must be 64 lowercase hexadecimal characters",
                [source_path],
                contract_id=contract_id if isinstance(contract_id, str) else None,
            )
        )
    elif actual_sha256 != expected_sha256:
        violations.append(
            _violation(
                "SOURCE_CONTENT_CHANGED",
                "ERROR",
                source_path,
                "content-hash",
                f"content sha256 differs from registry (expected {expected_sha256}, actual {actual_sha256})",
                [f"expected_sha256={expected_sha256}", f"actual_sha256={actual_sha256}"],
                contract_id=contract_id if isinstance(contract_id, str) else None,
            )
        )
    if validate_content:
        contract_type = record.get("contract_type")
        if contract_type in CONTRACT_TYPE_SET:
            content_violations = _validate_content(contract_type, source_path, data)
            for item in content_violations:
                if contract_id is not None:
                    item["contract_id"] = contract_id
            violations.extend(content_violations)
        else:
            violations.append(
                _violation(
                    "REGISTRY_SCHEMA_INVALID",
                    "ERROR",
                    source_path,
                    "registry-record",
                    f"unknown contract_type: {contract_type!r}",
                    [source_path],
                    contract_id=contract_id if isinstance(contract_id, str) else None,
                )
            )
    return violations, data


def _record_status(violations: Sequence[Mapping[str, Any]], contract_id: str | None) -> str:
    if contract_id is None:
        return "PASS"
    relevant = [v for v in violations if v.get("contract_id") == contract_id]
    if not relevant:
        return "PASS"
    return _status_for_violations(relevant)


def _normalize_client_manifests(client_manifests: Any) -> list[dict]:
    if client_manifests is None:
        return []
    items: list[Any]
    if isinstance(client_manifests, list):
        items = client_manifests
    elif isinstance(client_manifests, dict):
        if isinstance(client_manifests.get("clients"), list):
            items = list(client_manifests["clients"])
        else:
            items = [client_manifests]
    else:
        raise UsageError("client_manifests must be a list or object")
    normalized: list[dict] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            normalized.append({"__invalid__": True, "__index__": index})
        else:
            normalized.append(item)
    return normalized


def _verify_clients(
    root: Path,
    head_sha: str,
    head_blobs: Mapping[str, str],
    records: Sequence[Mapping[str, Any]],
    client_manifests: Any,
) -> tuple[list[dict], dict]:
    manifests = _normalize_client_manifests(client_manifests)
    if not manifests:
        return [], {"provided": 0, "checks": []}
    records_by_id = {
        r.get("contract_id"): r
        for r in records
        if isinstance(r.get("contract_id"), str)
    }
    records_by_path = {
        r.get("source_path"): r
        for r in records
        if isinstance(r.get("source_path"), str)
    }
    violations: list[dict] = []
    checks: list[dict] = []

    for index, manifest in enumerate(manifests):
        raw_path = manifest.get("path") or manifest.get("client_path") or manifest.get("manifest_path")
        client_path = _safe_metadata_text(raw_path, 240) if isinstance(raw_path, str) else None
        display_path = client_path or f"<client:{index}>"
        if manifest.get("__invalid__"):
            violations.append(
                _violation("CLIENT_MANIFEST_INVALID", "ERROR", display_path, "client-manifest", "client manifest must be an object", [display_path])
            )
            checks.append({"index": index, "path": client_path, "contract_id": None, "status": "INVALID"})
            continue
        artifact_ok = True
        if client_path is not None:
            try:
                rel = _validate_relative_path(client_path, "client_manifest.path")
                resolved = (root / rel).resolve(strict=True)
                if resolved != root and root not in resolved.parents:
                    artifact_ok = False
                elif not resolved.is_file():
                    artifact_ok = False
            except (UsageError, FileNotFoundError, OSError):
                artifact_ok = False
            if not artifact_ok:
                violations.append(
                    _violation(
                        "CLIENT_ARTIFACT_MISSING",
                        "ERROR",
                        client_path,
                        "client-manifest",
                        f"generated client/manifest path is missing or invalid: {client_path}",
                        [client_path],
                    )
                )
        generated_from = manifest.get("generated_from")
        contract_id: str | None = None
        contract_path: str | None = None
        status = "UNKNOWN"
        source_violations: list[dict] = []
        if generated_from is None:
            source_violations.append(
                _violation(
                    "CLIENT_GENERATED_FROM_MISSING",
                    "ERROR",
                    display_path,
                    "client-generated-from",
                    "client manifest is missing generated_from metadata; contract linkage is UNKNOWN",
                    [display_path, "linkage=UNKNOWN"],
                )
            )
            status = "UNKNOWN"
        elif isinstance(generated_from, str):
            parsed = _parse_path_ref(generated_from)
            if parsed is None:
                source_violations.append(
                    _violation(
                        "CLIENT_GENERATED_FROM_INVALID",
                        "ERROR",
                        display_path,
                        "client-generated-from",
                        f"invalid generated_from path@sha reference: {_sanitize_text(generated_from, 200)}",
                        [display_path],
                    )
                )
                status = "INVALID"
            else:
                contract_path, sha = parsed
                record = records_by_path.get(contract_path)
                if record is None:
                    source_violations.append(
                        _violation(
                            "CLIENT_CONTRACT_UNKNOWN",
                            "ERROR",
                            display_path,
                            "client-generated-from",
                            f"generated_from contract is not present in registry: {contract_path}",
                            [f"{contract_path}@{sha[:12]}", "linkage=UNRESOLVED"],
                        )
                    )
                    status = "UNKNOWN"
                else:
                    contract_id = str(record.get("contract_id"))
                    check = _verify_path_sha(root, head_sha, head_blobs, contract_path, sha)
                    if check == "OK" and sha not in {record.get("commit_sha"), record.get("content_sha256"), record.get("blob_sha")}:
                        # A path@sha must bind either the contract commit/blob or content hash.
                        check = "STALE"
                    if check != "OK":
                        code = "CLIENT_GENERATED_FROM_STALE" if check in {"STALE", "MISSING"} else "CLIENT_GENERATED_FROM_INVALID"
                        source_violations.append(
                            _violation(
                                code,
                                "ERROR",
                                display_path,
                                "client-generated-from",
                                f"generated_from {contract_path}@{sha[:12]} does not match registry/current source ({check})",
                                [f"{contract_path}@{sha[:12]}"],
                                contract_id=contract_id,
                            )
                        )
                        status = "STALE" if check != "INVALID" else "INVALID"
                    else:
                        status = "OK"
        elif isinstance(generated_from, dict):
            ref_id = generated_from.get("contract_id")
            ref_path = (
                generated_from.get("path")
                or generated_from.get("source_path")
                or generated_from.get("contract_path")
            )
            record = None
            if isinstance(ref_id, str) and ref_id in records_by_id:
                record = records_by_id[ref_id]
            elif isinstance(ref_path, str) and ref_path in records_by_path:
                record = records_by_path[ref_path]
            if record is None:
                source_violations.append(
                    _violation(
                        "CLIENT_CONTRACT_UNKNOWN",
                        "ERROR",
                        display_path,
                        "client-generated-from",
                        "generated_from does not identify a contract present in registry",
                        [
                            _sanitize_text(str(ref_path or ref_id or "<missing>"), 200),
                            "linkage=UNRESOLVED",
                        ],
                    )
                )
                status = "UNKNOWN"
            else:
                contract_id = str(record.get("contract_id"))
                contract_path = str(record.get("source_path"))
                pinned = False
                if "commit_sha" in generated_from or "source_sha" in generated_from:
                    pinned = True
                    ref_commit = generated_from.get("commit_sha", generated_from.get("source_sha"))
                    if not isinstance(ref_commit, str) or not _SHA40_RE.fullmatch(ref_commit):
                        source_violations.append(
                            _violation(
                                "CLIENT_GENERATED_FROM_INVALID",
                                "ERROR",
                                display_path,
                                "client-generated-from",
                                "generated_from commit_sha must be a 40-character lowercase SHA",
                                [display_path],
                                contract_id=contract_id,
                            )
                        )
                        status = "INVALID"
                    elif ref_commit != record.get("commit_sha"):
                        source_violations.append(
                            _violation(
                                "CLIENT_GENERATED_FROM_STALE",
                                "ERROR",
                                display_path,
                                "client-generated-from",
                                f"generated_from commit_sha {ref_commit} does not match registry commit {record.get('commit_sha')}",
                                [f"{contract_path}@{str(record.get('commit_sha'))[:12]}"],
                                contract_id=contract_id,
                            )
                        )
                        status = "STALE"
                if "content_sha256" in generated_from or "sha256" in generated_from:
                    pinned = True
                    ref_sha = generated_from.get("content_sha256", generated_from.get("sha256"))
                    if not isinstance(ref_sha, str) or not _SHA256_RE.fullmatch(ref_sha):
                        source_violations.append(
                            _violation(
                                "CLIENT_GENERATED_FROM_INVALID",
                                "ERROR",
                                display_path,
                                "client-generated-from",
                                "generated_from content_sha256 must be 64 lowercase hexadecimal characters",
                                [display_path],
                                contract_id=contract_id,
                            )
                        )
                        status = "INVALID"
                    else:
                        try:
                            actual_bytes = (root / contract_path).read_bytes()
                            actual_sha = sha256_bytes(actual_bytes)
                        except OSError:
                            actual_sha = None
                        if ref_sha != record.get("content_sha256") or ref_sha != actual_sha:
                            source_violations.append(
                                _violation(
                                    "CLIENT_GENERATED_FROM_STALE",
                                    "ERROR",
                                    display_path,
                                    "client-generated-from",
                                    f"generated_from content_sha256 does not match current contract {contract_path}",
                                    [f"expected_sha256={ref_sha}"],
                                    contract_id=contract_id,
                                )
                            )
                            status = "STALE"
                if not pinned:
                    source_violations.append(
                        _violation(
                            "CLIENT_GENERATED_FROM_UNPINNED",
                            "ERROR",
                            display_path,
                            "client-generated-from",
                            "generated_from object must pin commit_sha and/or content_sha256",
                            [f"{contract_path}@{str(record.get('commit_sha'))[:12]}", "linkage=UNRESOLVED"],
                            contract_id=contract_id,
                        )
                    )
                    status = "UNKNOWN"
                if pinned and not source_violations:
                    status = "OK"
        else:
            source_violations.append(
                _violation(
                    "CLIENT_GENERATED_FROM_INVALID",
                    "ERROR",
                    display_path,
                    "client-generated-from",
                    "generated_from must be a path@sha string or an object",
                    [display_path],
                )
            )
            status = "INVALID"
        if artifact_ok and not source_violations:
            status = "OK"
        elif not artifact_ok and not source_violations:
            status = "MISSING"
        violations.extend(source_violations)
        checks.append(
            {
                "index": index,
                "path": client_path,
                "contract_id": contract_id,
                "contract_path": contract_path,
                "status": status,
            }
        )
    return violations, {"provided": len(manifests), "checks": checks}


def _validate_registry_document(registry: Any) -> list[dict]:
    violations: list[dict] = []
    if not isinstance(registry, dict):
        return [
            _violation(
                "REGISTRY_SCHEMA_INVALID",
                "ERROR",
                "<registry>",
                "registry-document",
                "registry must be a JSON object",
                ["<registry>"],
            )
        ]
    if registry.get("schema") != REGISTRY_SCHEMA:
        violations.append(
            _violation(
                "REGISTRY_SCHEMA_INVALID",
                "ERROR",
                "<registry>",
                "registry-document",
                f"registry schema must be {REGISTRY_SCHEMA}",
                ["<registry>"],
            )
        )
    if registry.get("version") != SCHEMA_VERSION:
        violations.append(
            _violation(
                "REGISTRY_SCHEMA_INVALID",
                "ERROR",
                "<registry>",
                "registry-document",
                f"registry version must be {SCHEMA_VERSION}",
                ["<registry>"],
            )
        )
    if not isinstance(registry.get("commit_sha"), str) or not _SHA40_RE.fullmatch(
        registry.get("commit_sha", "")
    ):
        violations.append(
            _violation(
                "REGISTRY_SCHEMA_INVALID",
                "ERROR",
                "<registry>",
                "registry-document",
                "registry commit_sha must be a 40-character lowercase SHA",
                ["<registry>"],
            )
        )
    records = registry.get("records")
    if not isinstance(records, list):
        violations.append(
            _violation(
                "REGISTRY_SCHEMA_INVALID",
                "ERROR",
                "<registry>",
                "registry-document",
                "registry records must be a list",
                ["<registry>"],
            )
        )
        return violations
    required_record_fields = (
        "contract_id",
        "project_id",
        "repository_id",
        "source_path",
        "commit_sha",
        "blob_sha",
        "content_sha256",
        "contract_type",
        "owner",
        "owner_status",
        "version",
        "consumers",
        "consumers_status",
        "validation_rule",
        "validation_method",
        "enforcement_status",
        "exception_policy",
        "evidence_refs",
        "discovered_at",
    )
    seen_ids: set[str] = set()
    seen_paths: set[str] = set()
    for index, record in enumerate(records):
        path = f"records[{index}]"
        if not isinstance(record, dict):
            violations.append(_violation("REGISTRY_SCHEMA_INVALID", "ERROR", path, "registry-record", "record must be an object", [path]))
            continue
        missing = [field for field in required_record_fields if field not in record]
        if missing:
            violations.append(
                _violation(
                    "REGISTRY_SCHEMA_INVALID",
                    "ERROR",
                    str(record.get("source_path", path)),
                    "registry-record",
                    f"record missing required fields: {', '.join(missing)}",
                    [path],
                    contract_id=record.get("contract_id") if isinstance(record.get("contract_id"), str) else None,
                )
            )
        source_path = record.get("source_path")
        if isinstance(source_path, str):
            if source_path in seen_paths:
                violations.append(
                    _violation(
                        "REGISTRY_DUPLICATE_SOURCE",
                        "ERROR",
                        source_path,
                        "registry-record",
                        "duplicate source_path in registry",
                        [source_path],
                        contract_id=record.get("contract_id") if isinstance(record.get("contract_id"), str) else None,
                    )
                )
            seen_paths.add(source_path)
        contract_id = record.get("contract_id")
        expected_id = None
        if all(isinstance(record.get(k), str) for k in ("project_id", "repository_id", "source_path")):
            expected_id = contract_id_for(record["project_id"], record["repository_id"], record["source_path"])
        if isinstance(contract_id, str):
            if contract_id in seen_ids:
                violations.append(
                    _violation(
                        "REGISTRY_DUPLICATE_CONTRACT_ID",
                        "ERROR",
                        str(source_path or path),
                        "registry-record",
                        "duplicate contract_id in registry",
                        [contract_id],
                        contract_id=contract_id,
                    )
                )
            seen_ids.add(contract_id)
            if expected_id is not None and contract_id != expected_id:
                violations.append(
                    _violation(
                        "REGISTRY_CONTRACT_ID_MISMATCH",
                        "ERROR",
                        str(source_path or path),
                        "registry-record",
                        f"contract_id {contract_id} does not match stable path identity {expected_id}",
                        [contract_id, expected_id],
                        contract_id=contract_id,
                    )
                )
        if record.get("contract_type") not in CONTRACT_TYPE_SET:
            violations.append(
                _violation(
                    "REGISTRY_SCHEMA_INVALID",
                    "ERROR",
                    str(source_path or path),
                    "registry-record",
                    f"unknown contract_type: {record.get('contract_type')!r}",
                    [path],
                    contract_id=contract_id if isinstance(contract_id, str) else None,
                )
            )
        if record.get("owner_status") not in OWNER_STATUSES or not isinstance(record.get("owner"), str):
            violations.append(
                _violation(
                    "REGISTRY_SCHEMA_INVALID",
                    "ERROR",
                    str(source_path or path),
                    "registry-record",
                    "owner/owner_status must be explicit UNKNOWN or EXPLICIT text",
                    [path],
                    contract_id=contract_id if isinstance(contract_id, str) else None,
                )
            )
        if record.get("consumers_status") not in CONSUMERS_STATUSES or not isinstance(record.get("consumers"), list):
            violations.append(
                _violation(
                    "REGISTRY_SCHEMA_INVALID",
                    "ERROR",
                    str(source_path or path),
                    "registry-record",
                    "consumers must be a list and consumers_status one of EXPLICIT/UNRESOLVED/UNKNOWN",
                    [path],
                    contract_id=contract_id if isinstance(contract_id, str) else None,
                )
            )
        if record.get("enforcement_status") not in ENFORCEMENT_STATUSES:
            violations.append(
                _violation(
                    "REGISTRY_SCHEMA_INVALID",
                    "ERROR",
                    str(source_path or path),
                    "registry-record",
                    f"invalid enforcement_status: {record.get('enforcement_status')!r}",
                    [path],
                    contract_id=contract_id if isinstance(contract_id, str) else None,
                )
            )
        for sha_field in ("blob_sha", "content_sha256"):
            value = record.get(sha_field)
            regex = _SHA40_RE if sha_field == "blob_sha" else _SHA256_RE
            if not isinstance(value, str) or not regex.fullmatch(value):
                violations.append(
                    _violation(
                        "REGISTRY_SCHEMA_INVALID",
                        "ERROR",
                        str(source_path or path),
                        "registry-record",
                        f"{sha_field} has invalid hash format",
                        [path],
                        contract_id=contract_id if isinstance(contract_id, str) else None,
                    )
                )
        if not isinstance(record.get("discovered_at"), str) or not _DATE_TIME_RE.fullmatch(
            record.get("discovered_at", "")
        ):
            violations.append(
                _violation(
                    "REGISTRY_SCHEMA_INVALID",
                    "ERROR",
                    str(source_path or path),
                    "registry-record",
                    "discovered_at must be an RFC3339 UTC timestamp",
                    [path],
                    contract_id=contract_id if isinstance(contract_id, str) else None,
                )
            )
        policy = record.get("exception_policy")
        if not isinstance(policy, dict) or policy.get("status") not in {"UNKNOWN", "DEFINED"}:
            violations.append(
                _violation(
                    "REGISTRY_SCHEMA_INVALID",
                    "ERROR",
                    str(source_path or path),
                    "registry-record",
                    "exception_policy must be an object with status UNKNOWN or DEFINED",
                    [path],
                    contract_id=contract_id if isinstance(contract_id, str) else None,
                )
            )
    return _sort_violations(violations)


def _registry_metadata(
    registry: Mapping[str, Any],
    registry_path: str | None,
    registry_sha256: str | None,
) -> dict:
    return {
        "schema": registry.get("schema") if isinstance(registry.get("schema"), str) else None,
        "version": registry.get("version") if isinstance(registry.get("version"), int) else None,
        "path": registry_path,
        "sha256": registry_sha256,
        "commit_sha": registry.get("commit_sha") if isinstance(registry.get("commit_sha"), str) else None,
    }


def _record_check_entry(
    record: Mapping[str, Any],
    violations: Sequence[Mapping[str, Any]],
    *,
    extra: Mapping[str, Any] | None = None,
) -> dict:
    contract_id = str(record.get("contract_id", ""))
    active = [v for v in violations if v.get("contract_id") == contract_id]
    entry = {
        "contract_id": contract_id,
        "source_path": record.get("source_path"),
        "contract_type": record.get("contract_type"),
        "status": _record_status(violations, contract_id),
        "owner": record.get("owner"),
        "owner_status": record.get("owner_status"),
        "version": record.get("version"),
        "consumers": list(record.get("consumers")) if isinstance(record.get("consumers"), list) else [],
        "consumers_status": record.get("consumers_status"),
        "ownership_source": (
            "source"
            if record.get("owner_status") == "EXPLICIT"
            or record.get("consumers_status") == "EXPLICIT"
            else "default"
        ),
        "validation_rule": record.get("validation_rule"),
        "enforcement_status": record.get("enforcement_status"),
        "commit_sha": record.get("commit_sha"),
        "content_sha256": record.get("content_sha256"),
        "violations": len(active),
    }
    if extra:
        entry.update(dict(extra))
    return entry


def validate_repository(
    root: Path | str,
    project_id: str | None = None,
    repository_id: str | None = None,
    *,
    registry: Mapping[str, Any] | None = None,
    exceptions: Any = None,
    client_manifests: Any = None,
    observed_at: str | None = None,
    baseline_sha: str | None = None,
    registry_path: str | None = None,
    registry_sha256: str | None = None,
    ownership_overlay: Any | None = None,
    expected_ownership_overlay_sha256: str | None = None,
) -> dict:
    observed = normalize_timestamp(observed_at, field="observed_at")
    toplevel, head_sha, head_blobs = git_head_info(root)
    overlay_report: dict[str, Any] | None = None
    resolutions: dict[str, dict[str, Any]] = {}
    overlay_violations: list[dict] = []
    if registry is None:
        overlay_enabled = ownership_overlay is not None and ownership_overlay is not False
        pre_violations: list[dict] = []
        pre_meta: dict[str, Any] | None = None
        if overlay_enabled:
            _pre_doc, pre_meta, pre_violations = _load_overlay_for_receipt(
                toplevel, ownership_overlay, head_sha
            )
        if pre_violations:
            discovered = discover_repository(
                toplevel,
                project_id=project_id,
                repository_id=repository_id,
                observed_at=observed,
            )
            overlay_violations = list(pre_violations)
            if pre_meta is not None and pre_meta.get("enabled") is not False:
                overlay_report = dict(pre_meta)
        else:
            discovered, overlay_report, resolutions, overlay_violations = (
                _discover_repository_internal(
                    toplevel,
                    project_id=project_id,
                    repository_id=repository_id,
                    observed_at=observed,
                    ownership_overlay=ownership_overlay,
                )
            )
        registry = discovered
        proj_id = discovered["project_id"]
        repo_id = discovered["repository_id"]
    else:
        proj_id = str(project_id or registry.get("project_id") or toplevel.name)
        repo_id = str(repository_id or registry.get("repository_id") or toplevel.name)
        if ownership_overlay is not None and ownership_overlay is not False:
            overlay_doc, overlay_meta, read_violations = _load_overlay_for_receipt(
                toplevel, ownership_overlay, head_sha
            )
            overlay_violations = list(read_violations)
            if overlay_doc is not None and not read_violations:
                records_for_overlay = registry.get("records", [])
                if isinstance(records_for_overlay, list):
                    merged_records, resolutions, merge_violations, overlay_stats = (
                        _apply_ownership_overlay(records_for_overlay, overlay_doc, overlay_meta)
                    )
                    overlay_violations.extend(merge_violations)
                    if isinstance(registry, Mapping):
                        registry = dict(registry)
                        registry["records"] = merged_records
                    if overlay_meta is not None:
                        overlay_report = {**overlay_meta, **overlay_stats}
            elif overlay_meta is not None and overlay_meta.get("enabled") is not False:
                overlay_report = dict(overlay_meta)
    overlay_violations.extend(
        _expected_overlay_hash_violations(overlay_report, expected_ownership_overlay_sha256)
    )
    baseline_candidate = baseline_sha
    if baseline_candidate is None:
        registry_commit = registry.get("commit_sha") if isinstance(registry, Mapping) else None
        baseline_candidate = (
            registry_commit
            if isinstance(registry_commit, str) and _SHA40_RE.fullmatch(registry_commit)
            else head_sha
        )
    baseline = _validate_sha(baseline_candidate, "baseline_sha", allow_none=True)
    violations: list[dict] = []
    violations.extend(_validate_registry_document(registry))
    violations.extend(overlay_violations)
    records = registry.get("records", []) if isinstance(registry, dict) else []
    if not isinstance(records, list):
        records = []
    for record in records:
        if not isinstance(record, dict):
            continue
        record_violations, _ = _check_record_source(
            toplevel, head_sha, head_blobs, record, validate_content=True
        )
        violations.extend(record_violations)
    if client_manifests is not None:
        client_violations, clients_report = _verify_clients(
            toplevel, head_sha, head_blobs, records, client_manifests
        )
        violations.extend(client_violations)
    else:
        clients_report = {"provided": 0, "checks": []}
    violations, exceptions_report = apply_exceptions(violations, exceptions, observed_at=observed)
    checks = []
    for record in records:
        if not isinstance(record, dict):
            continue
        extra = _ownership_extra_for_record(record, resolutions)
        checks.append(_record_check_entry(record, violations, extra=extra))
    checks.sort(key=lambda c: (str(c.get("source_path")), str(c.get("contract_id"))))
    owner_unknown = sum(
        1 for r in records if isinstance(r, dict) and r.get("owner_status") == "UNKNOWN"
    )
    consumers_unresolved = sum(
        1 for r in records if isinstance(r, dict) and r.get("consumers_status") != "EXPLICIT"
    )
    gaps = []
    if not records:
        gaps.append("no_supported_contracts_found")
        violations.append(
            _violation(
                "NO_CONTRACTS_FOUND",
                "WARNING",
                ".",
                "registry-coverage",
                "no canon/contract records found to validate",
                ["records=0"],
            )
        )
    if owner_unknown:
        gaps.append(f"owners_unknown:{owner_unknown}")
    if consumers_unresolved:
        gaps.append(f"consumers_unresolved:{consumers_unresolved}")
    summary_extra = _overlay_summary_fields(overlay_report, records)
    return _finalize_receipt(
        operation="validate",
        observed_at=observed,
        project_id=proj_id,
        repository_id=repo_id,
        source_sha=head_sha,
        baseline_sha=baseline,
        violations=violations,
        exceptions_report=exceptions_report,
        checks=checks,
        registry=_registry_metadata(registry, registry_path, registry_sha256),
        clients=clients_report,
        gaps=gaps,
        empty=not records,
        extra_summary=summary_extra,
    )


def verify_repository(
    root: Path | str,
    registry: Mapping[str, Any],
    *,
    exceptions: Any = None,
    client_manifests: Any = None,
    observed_at: str | None = None,
    baseline_sha: str | None = None,
    registry_path: str | None = None,
    registry_sha256: str | None = None,
    ownership_overlay: Any | None = None,
    expected_ownership_overlay_sha256: str | None = None,
) -> dict:
    observed = normalize_timestamp(observed_at, field="observed_at")
    if not isinstance(registry, Mapping):
        raise UsageError("registry must be a JSON object")
    baseline_default = registry.get("commit_sha") if isinstance(registry.get("commit_sha"), str) else None
    baseline = _validate_sha(
        baseline_sha if baseline_sha is not None else baseline_default,
        "baseline_sha",
        allow_none=True,
    )
    toplevel, head_sha, head_blobs = git_head_info(root)
    proj_id = str(registry.get("project_id") or toplevel.name)
    repo_id = str(registry.get("repository_id") or toplevel.name)
    overlay_report: dict[str, Any] | None = None
    resolutions: dict[str, dict[str, Any]] = {}
    overlay_violations: list[dict] = []
    if ownership_overlay is not None and ownership_overlay is not False:
        overlay_doc, overlay_meta, read_violations = _load_overlay_for_receipt(
            toplevel, ownership_overlay, head_sha
        )
        overlay_violations = list(read_violations)
        if overlay_doc is not None and not read_violations:
            records_for_overlay = registry.get("records", [])
            if isinstance(records_for_overlay, list):
                merged_records, resolutions, merge_violations, overlay_stats = (
                    _apply_ownership_overlay(records_for_overlay, overlay_doc, overlay_meta)
                )
                overlay_violations.extend(merge_violations)
                registry = dict(registry)
                registry["records"] = merged_records
                if overlay_meta is not None:
                    overlay_report = {**overlay_meta, **overlay_stats}
        elif overlay_meta is not None and overlay_meta.get("enabled") is not False:
            overlay_report = dict(overlay_meta)
    overlay_violations.extend(
        _expected_overlay_hash_violations(overlay_report, expected_ownership_overlay_sha256)
    )
    violations: list[dict] = []
    violations.extend(_validate_registry_document(registry))
    violations.extend(overlay_violations)
    records = registry.get("records", [])
    if not isinstance(records, list):
        records = []
    record_statuses: dict[str, dict[str, Any]] = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        contract_id = record.get("contract_id")
        record_violations, _ = _check_record_source(
            toplevel, head_sha, head_blobs, record, validate_content=False
        )
        ref_violations, ref_statuses = _verify_evidence_refs(
            toplevel, head_sha, head_blobs, record
        )
        record_violations.extend(ref_violations)
        violations.extend(record_violations)
        if isinstance(contract_id, str):
            record_statuses[contract_id] = {"reference_checks": ref_statuses}
    if client_manifests is not None:
        client_violations, clients_report = _verify_clients(
            toplevel, head_sha, head_blobs, records, client_manifests
        )
        violations.extend(client_violations)
    else:
        clients_report = {"provided": 0, "checks": []}
    violations, exceptions_report = apply_exceptions(violations, exceptions, observed_at=observed)
    checks: list[dict] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        contract_id = record.get("contract_id")
        extra = record_statuses.get(contract_id) if isinstance(contract_id, str) else None
        merged_extra = _ownership_extra_for_record(record, resolutions)
        if extra:
            merged_extra.update(extra)
        checks.append(_record_check_entry(record, violations, extra=merged_extra))
    checks.sort(key=lambda c: (str(c.get("source_path")), str(c.get("contract_id"))))
    owner_unknown = sum(
        1 for r in records if isinstance(r, dict) and r.get("owner_status") == "UNKNOWN"
    )
    consumers_unresolved = sum(
        1 for r in records if isinstance(r, dict) and r.get("consumers_status") != "EXPLICIT"
    )
    gaps = []
    if not records:
        gaps.append("no_supported_contracts_found")
        violations.append(
            _violation(
                "NO_CONTRACTS_FOUND",
                "WARNING",
                ".",
                "registry-coverage",
                "no canon/contract records found to verify",
                ["records=0"],
            )
        )
    if owner_unknown:
        gaps.append(f"owners_unknown:{owner_unknown}")
    if consumers_unresolved:
        gaps.append(f"consumers_unresolved:{consumers_unresolved}")
    summary_extra = _overlay_summary_fields(overlay_report, records)
    summary_extra["clients_checked"] = clients_report.get("provided", 0)
    summary_extra["evidence_refs_checked"] = sum(
        len(info.get("reference_checks", [])) for info in record_statuses.values()
    )
    return _finalize_receipt(
        operation="verify",
        observed_at=observed,
        project_id=proj_id,
        repository_id=repo_id,
        source_sha=head_sha,
        baseline_sha=baseline,
        violations=violations,
        exceptions_report=exceptions_report,
        checks=checks,
        registry=_registry_metadata(registry, registry_path, registry_sha256),
        clients=clients_report,
        gaps=gaps,
        empty=not records,
        extra_summary=summary_extra,
    )


# ---------------------------------------------------------------------------
# Compatibility diff policies and helpers

DEFAULT_OPENAPI_POLICY: dict[str, bool] = {
    "allow_additive": True,
    "allow_new_paths": True,
    "allow_new_operations": True,
    "allow_optional_request_fields": True,
    "allow_optional_request_body": True,
    "allow_optional_request_parameters": True,
    "allow_optional_parameter_removal": True,
    "allow_enum_expansion": True,
    "allow_response_field_addition": True,
    "allow_response_addition": True,
    "allow_type_widening": True,
    "allow_request_field_removal": False,
}

DEFAULT_EVENT_POLICY: dict[str, bool] = {
    "allow_additive": True,
    "allow_optional_event_fields": True,
    "allow_enum_expansion": True,
    "allow_type_widening": True,
    "allow_remove_optional_fields": False,
}


def _normalize_policy(policy: Mapping[str, Any] | None, defaults: Mapping[str, bool]) -> dict[str, bool]:
    merged = dict(defaults)
    if policy is None:
        return merged
    if not isinstance(policy, Mapping):
        raise UsageError("policy must be a JSON object of boolean flags")
    for key, value in policy.items():
        if key not in defaults:
            raise UsageError(f"unknown compatibility policy flag: {key!r}")
        if not isinstance(value, bool):
            raise UsageError(f"compatibility policy flag {key!r} must be boolean")
        merged[key] = value
    return merged


def _policy_allows(policy: Mapping[str, bool], flag: str) -> bool:
    if not policy.get("allow_additive", True):
        return False
    return bool(policy.get(flag, True))


def _change(
    code: str,
    classification: str,
    path: str,
    rule: str,
    message: str,
    evidence: Iterable[str] | None = None,
) -> dict:
    severity = "ERROR" if classification == "BREAKING" else "INFO"
    return {
        "code": code,
        "classification": classification,
        "severity": severity,
        "path": _sanitize_text(path, 240) or "<unknown>",
        "rule": rule,
        "message": _sanitize_text(message, 600),
        "evidence": [_sanitize_text(str(entry), 240) for entry in (evidence or [])],
    }


def _add_change(
    changes: list[dict],
    code: str,
    classification: str,
    path: str,
    rule: str,
    message: str,
    evidence: Iterable[str] | None = None,
) -> None:
    changes.append(_change(code, classification, path, rule, message, evidence))


def _add_additive_change(
    changes: list[dict],
    policy: Mapping[str, bool],
    *,
    code: str,
    flag: str,
    path: str,
    rule: str,
    message: str,
    evidence: Iterable[str] | None = None,
) -> None:
    if _policy_allows(policy, flag):
        changes.append(_change(code, "ADDITIVE", path, rule, message, evidence))
    else:
        changes.append(
            _change(
                code,
                "BREAKING",
                path,
                "compatibility-policy",
                f"{message}; additive change not permitted by policy ({flag}=false)",
                evidence,
            )
        )


def _resolve_schema(doc: Any, schema: Any) -> Any:
    seen: set[str] = set()
    current = schema
    while isinstance(current, dict) and isinstance(current.get("$ref"), str):
        ref = current["$ref"]
        if ref in seen:
            return current
        seen.add(ref)
        resolved = _resolve_local_ref(doc, ref)
        if resolved is _NO_DEPENDENCIES:
            return current
        current = resolved
    return current


def _schema_types(schema: Any) -> set[str] | None:
    if not isinstance(schema, dict):
        return None
    if "type" in schema:
        value = schema["type"]
        if isinstance(value, str):
            return {value}
        if isinstance(value, list):
            return {item for item in value if isinstance(item, str)}
        return None
    if any(key in schema for key in ("properties", "required", "additionalProperties")):
        return {"object"}
    if "items" in schema:
        return {"array"}
    return None


def _json_value_key(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _compare_schemas(
    baseline_doc: Any,
    target_doc: Any,
    baseline_schema: Any,
    target_schema: Any,
    pointer: str,
    *,
    context: str,
    kind: str,
    changes: list[dict],
    policy: Mapping[str, bool],
) -> None:
    prefix = "API" if kind == "openapi" else "EVENT"
    rule = "openapi-compatibility" if kind == "openapi" else "event-schema-compatibility"
    b_schema = _resolve_schema(baseline_doc, baseline_schema)
    t_schema = _resolve_schema(target_doc, target_schema)
    if not isinstance(b_schema, dict) and not isinstance(t_schema, dict):
        return
    b_dict = b_schema if isinstance(b_schema, dict) else {}
    t_dict = t_schema if isinstance(t_schema, dict) else {}
    if isinstance(b_schema, dict) and isinstance(b_schema.get("$ref"), str) and b_schema.get("$ref") == b_dict.get("$ref"):
        _add_change(
            changes,
            f"{prefix}_SCHEMA_REF_UNRESOLVED",
            "BREAKING",
            pointer,
            rule,
            f"unresolved baseline schema $ref: {b_schema.get('$ref')}",
            [pointer],
        )
        return
    if isinstance(t_schema, dict) and isinstance(t_schema.get("$ref"), str) and t_schema.get("$ref") == t_dict.get("$ref"):
        _add_change(
            changes,
            f"{prefix}_SCHEMA_REF_UNRESOLVED",
            "BREAKING",
            pointer,
            rule,
            f"unresolved target schema $ref: {t_schema.get('$ref')}",
            [pointer],
        )
        return
    if not isinstance(b_schema, dict) or not isinstance(t_schema, dict):
        if isinstance(b_schema, dict) != isinstance(t_schema, dict):
            _add_change(
                changes,
                f"{prefix}_SCHEMA_TYPE_CHANGED",
                "BREAKING",
                pointer,
                rule,
                "schema shape changed incompatibly (object/schema mismatch)",
                [pointer],
            )
        return

    b_types = _schema_types(b_dict)
    t_types = _schema_types(t_dict)
    if b_types and t_types and b_types != t_types:
        if t_types < b_types:
            _add_change(
                changes,
                f"{prefix}_SCHEMA_TYPE_NARROWED",
                "BREAKING",
                pointer,
                rule,
                f"schema type narrowed from {sorted(b_types)} to {sorted(t_types)}",
                [pointer],
            )
        elif b_types < t_types:
            if _policy_allows(policy, "allow_type_widening"):
                _add_change(
                    changes,
                    f"{prefix}_SCHEMA_TYPE_WIDENED",
                    "COMPATIBLE",
                    pointer,
                    rule,
                    f"schema type widened from {sorted(b_types)} to {sorted(t_types)}",
                    [pointer],
                )
            else:
                _add_change(
                    changes,
                    f"{prefix}_SCHEMA_TYPE_WIDENED",
                    "BREAKING",
                    pointer,
                    "compatibility-policy",
                    f"schema type widened from {sorted(b_types)} to {sorted(t_types)}; not permitted by policy",
                    [pointer],
                )
        else:
            _add_change(
                changes,
                f"{prefix}_SCHEMA_TYPE_CHANGED",
                "BREAKING",
                pointer,
                rule,
                f"schema type changed from {sorted(b_types)} to {sorted(t_types)}",
                [pointer],
            )
    elif b_types and not t_types:
        _add_change(
            changes,
            f"{prefix}_SCHEMA_TYPE_WIDENED",
            "COMPATIBLE",
            pointer,
            rule,
            "schema type constraint removed (widened to unconstrained)",
            [pointer],
        )
    elif not b_types and t_types:
        _add_change(
            changes,
            f"{prefix}_SCHEMA_TYPE_NARROWED",
            "BREAKING",
            pointer,
            rule,
            f"schema type constraint added ({sorted(t_types)})",
            [pointer],
        )

    if "enum" in b_dict or "enum" in t_dict:
        b_enum = b_dict.get("enum")
        t_enum = t_dict.get("enum")
        if isinstance(b_enum, list) and isinstance(t_enum, list):
            b_keys = {_json_value_key(v) for v in b_enum}
            t_keys = {_json_value_key(v) for v in t_enum}
            removed = sorted(b_keys - t_keys)
            added = sorted(t_keys - b_keys)
            if removed:
                _add_change(
                    changes,
                    f"{prefix}_ENUM_VALUE_REMOVED",
                    "BREAKING",
                    pointer + "/enum",
                    rule,
                    f"enum values removed: {', '.join(removed[:10])}",
                    [pointer + "/enum"],
                )
            if added:
                _add_baseline_enum_added(
                    changes, policy, prefix=prefix, path=pointer + "/enum", rule=rule, added=added
                )
        elif isinstance(b_enum, list) and not isinstance(t_enum, list):
            _add_change(
                changes,
                f"{prefix}_SCHEMA_TYPE_WIDENED",
                "COMPATIBLE",
                pointer,
                rule,
                "enum constraint removed (widened)",
                [pointer],
            )
        elif not isinstance(b_enum, list) and isinstance(t_enum, list):
            _add_change(
                changes,
                f"{prefix}_SCHEMA_TYPE_NARROWED",
                "BREAKING",
                pointer,
                rule,
                "enum constraint added (narrowed allowed values)",
                [pointer],
            )

    b_props = b_dict.get("properties") if isinstance(b_dict.get("properties"), dict) else {}
    t_props = t_dict.get("properties") if isinstance(t_dict.get("properties"), dict) else {}
    b_required = {x for x in b_dict.get("required", []) if isinstance(x, str)} if isinstance(b_dict.get("required"), list) else set()
    t_required = {x for x in t_dict.get("required", []) if isinstance(x, str)} if isinstance(t_dict.get("required"), list) else set()
    all_names = sorted(set(b_props) | set(t_props))
    for name in all_names:
        prop_ptr = f"{pointer}/properties/{_jptr_escape(str(name))}"
        in_baseline = name in b_props
        in_target = name in t_props
        if in_baseline and not in_target:
            if context == "response":
                _add_change(
                    changes,
                    "API_RESPONSE_FIELD_REMOVED",
                    "BREAKING",
                    prop_ptr,
                    "openapi-compatibility",
                    f"response field removed: {name}",
                    [prop_ptr],
                )
            elif context == "request":
                if not _policy_allows(policy, "allow_request_field_removal"):
                    _add_change(
                        changes,
                        "API_REQUEST_FIELD_REMOVED",
                        "BREAKING",
                        prop_ptr,
                        "openapi-compatibility",
                        f"request field removed: {name}",
                        [prop_ptr],
                    )
                else:
                    _add_change(
                        changes,
                        "API_REQUEST_FIELD_REMOVED",
                        "COMPATIBLE",
                        prop_ptr,
                        "openapi-compatibility",
                        f"request field removed (permitted by policy): {name}",
                        [prop_ptr],
                    )
            else:
                if not _policy_allows(policy, "allow_remove_optional_fields"):
                    _add_change(
                        changes,
                        "EVENT_PROPERTY_REMOVED",
                        "BREAKING",
                        prop_ptr,
                        "event-schema-compatibility",
                        f"event field removed: {name}",
                        [prop_ptr],
                    )
                else:
                    _add_change(
                        changes,
                        "EVENT_PROPERTY_REMOVED",
                        "COMPATIBLE",
                        prop_ptr,
                        "event-schema-compatibility",
                        f"event field removed (permitted by policy): {name}",
                        [prop_ptr],
                    )
            continue
        if in_target and not in_baseline:
            if name in t_required:
                code = {
                    "request": "API_REQUEST_REQUIRED_FIELD_ADDED",
                    "response": "API_RESPONSE_REQUIRED_FIELD_ADDED",
                }.get(context, "EVENT_REQUIRED_PROPERTY_ADDED")
                rule_code = "openapi-compatibility" if kind == "openapi" else "event-schema-compatibility"
                _add_change(
                    changes,
                    code,
                    "BREAKING",
                    prop_ptr,
                    rule_code,
                    f"new required field added: {name}",
                    [prop_ptr],
                )
            else:
                if context == "request":
                    _add_additive_change(
                        changes,
                        policy,
                        code="API_OPTIONAL_REQUEST_FIELD_ADDED",
                        flag="allow_optional_request_fields",
                        path=prop_ptr,
                        rule="openapi-compatibility",
                        message=f"optional request field added: {name}",
                        evidence=[prop_ptr],
                    )
                elif context == "response":
                    _add_additive_change(
                        changes,
                        policy,
                        code="API_RESPONSE_FIELD_ADDED",
                        flag="allow_response_field_addition",
                        path=prop_ptr,
                        rule="openapi-compatibility",
                        message=f"response field added: {name}",
                        evidence=[prop_ptr],
                    )
                else:
                    _add_additive_change(
                        changes,
                        policy,
                        code="EVENT_OPTIONAL_PROPERTY_ADDED",
                        flag="allow_optional_event_fields",
                        path=prop_ptr,
                        rule="event-schema-compatibility",
                        message=f"optional event field added: {name}",
                        evidence=[prop_ptr],
                    )
            continue
        # common property: requiredness change + nested schema checks
        was_required = name in b_required
        is_required = name in t_required
        if was_required != is_required:
            if is_required:
                code = {
                    "request": "API_REQUEST_REQUIRED_FIELD_ADDED",
                    "response": "API_RESPONSE_FIELD_NOW_REQUIRED",
                }.get(context, "EVENT_REQUIRED_PROPERTY_ADDED")
                classification = "BREAKING" if context in {"request", "event"} else "COMPATIBLE"
                _add_change(
                    changes,
                    code,
                    classification,
                    prop_ptr,
                    "openapi-compatibility" if kind == "openapi" else "event-schema-compatibility",
                    f"field is now required: {name}",
                    [prop_ptr],
                )
            else:
                if context == "response":
                    _add_change(
                        changes,
                        "API_RESPONSE_FIELD_NO_LONGER_REQUIRED",
                        "BREAKING",
                        prop_ptr,
                        "openapi-compatibility",
                        f"response field is no longer required: {name}",
                        [prop_ptr],
                    )
                elif context == "event":
                    _add_change(
                        changes,
                        "EVENT_REQUIRED_PROPERTY_REMOVED",
                        "BREAKING",
                        prop_ptr,
                        "event-schema-compatibility",
                        f"event field is no longer required: {name}",
                        [prop_ptr],
                    )
                else:
                    _add_change(
                        changes,
                        "API_REQUEST_FIELD_NO_LONGER_REQUIRED",
                        "COMPATIBLE",
                        prop_ptr,
                        "openapi-compatibility",
                        f"request field is no longer required: {name}",
                        [prop_ptr],
                    )
        _compare_schemas(
            baseline_doc,
            target_doc,
            b_props[name],
            t_props[name],
            prop_ptr,
            context=context,
            kind=kind,
            changes=changes,
            policy=policy,
        )
    # Required fields not listed in properties still represent contract requirements.
    for name in sorted(t_required - b_required):
        if name not in t_props and name not in b_props:
            pointer_req = f"{pointer}/required/{_jptr_escape(name)}"
            code = {
                "request": "API_REQUEST_REQUIRED_FIELD_ADDED",
                "response": "API_RESPONSE_REQUIRED_FIELD_ADDED",
            }.get(context, "EVENT_REQUIRED_PROPERTY_ADDED")
            _add_change(
                changes,
                code,
                "BREAKING",
                pointer_req,
                "openapi-compatibility" if kind == "openapi" else "event-schema-compatibility",
                f"required field added without schema property: {name}",
                [pointer_req],
            )

    if "items" in b_dict and "items" in t_dict:
        _compare_schemas(
            baseline_doc,
            target_doc,
            b_dict["items"],
            t_dict["items"],
            pointer + "/items",
            context=context,
            kind=kind,
            changes=changes,
            policy=policy,
        )
    elif "items" in t_dict and "items" not in b_dict:
        _add_change(
            changes,
            f"{prefix}_SCHEMA_TYPE_NARROWED",
            "BREAKING",
            pointer,
            "openapi-compatibility" if kind == "openapi" else "event-schema-compatibility",
            "array item schema constraint added (narrowed)",
            [pointer],
        )
    if "additionalProperties" in b_dict or "additionalProperties" in t_dict:
        b_addl = b_dict.get("additionalProperties", True)
        t_addl = t_dict.get("additionalProperties", True)
        if b_addl is not False and t_addl is False:
            _add_change(
                changes,
                f"{prefix}_ADDITIONAL_PROPERTIES_DISALLOWED",
                "BREAKING",
                pointer,
                "openapi-compatibility" if kind == "openapi" else "event-schema-compatibility",
                "additionalProperties changed to false (closed schema)",
                [pointer],
            )
        elif b_addl is False and t_addl is not False:
            _add_change(
                changes,
                f"{prefix}_ADDITIONAL_PROPERTIES_ALLOWED",
                "COMPATIBLE",
                pointer,
                "openapi-compatibility" if kind == "openapi" else "event-schema-compatibility",
                "additionalProperties constraint removed (widened)",
                [pointer],
            )

    # Compare named schema definitions ($defs/definitions) as well as root
    # properties. Root-$defs-only schemas (for example generated coordinator
    # schemas) must not fail open when their definitions change.
    for defs_key in ("$defs", "definitions"):
        b_defs = b_dict.get(defs_key) if isinstance(b_dict.get(defs_key), dict) else {}
        t_defs = t_dict.get(defs_key) if isinstance(t_dict.get(defs_key), dict) else {}
        for def_name in sorted(set(b_defs) | set(t_defs)):
            def_ptr = f"{pointer}/{defs_key}/{_jptr_escape(str(def_name))}"
            if def_name in b_defs and def_name not in t_defs:
                _add_change(
                    changes,
                    f"{prefix}_SCHEMA_DEFINITION_REMOVED",
                    "BREAKING",
                    def_ptr,
                    rule,
                    f"schema definition removed: {def_name}",
                    [def_ptr],
                )
            elif def_name not in b_defs and def_name in t_defs:
                if isinstance(t_defs[def_name], dict):
                    _add_additive_change(
                        changes,
                        policy,
                        code=f"{prefix}_SCHEMA_DEFINITION_ADDED",
                        flag="allow_additive",
                        path=def_ptr,
                        rule=rule,
                        message=f"schema definition added: {def_name}",
                        evidence=[def_ptr],
                    )
            else:
                _compare_schemas(
                    baseline_doc,
                    target_doc,
                    b_defs[def_name],
                    t_defs[def_name],
                    def_ptr,
                    context=context,
                    kind=kind,
                    changes=changes,
                    policy=policy,
                )


def _add_baseline_enum_added(
    changes: list[dict],
    policy: Mapping[str, bool],
    *,
    prefix: str,
    path: str,
    rule: str,
    added: list[str],
) -> None:
    if _policy_allows(policy, "allow_enum_expansion"):
        _add_change(
            changes,
            f"{prefix}_ENUM_VALUE_ADDED",
            "ADDITIVE",
            path,
            rule,
            f"enum values added: {', '.join(added[:10])}",
            [path],
        )
    else:
        _add_change(
            changes,
            f"{prefix}_ENUM_VALUE_ADDED",
            "BREAKING",
            path,
            "compatibility-policy",
            f"enum values added: {', '.join(added[:10])}; additive change not permitted by policy (allow_enum_expansion=false)",
            [path],
        )


def _convert_changes_to_violations(changes: Sequence[Mapping[str, Any]]) -> list[dict]:
    violations: list[dict] = []
    for change in changes:
        if change.get("classification") != "BREAKING":
            continue
        violations.append(
            _violation(
                str(change["code"]),
                "ERROR",
                str(change["path"]),
                str(change["rule"]),
                str(change["message"]),
                change.get("evidence", []),
            )
        )
    return violations


def _diff_params(doc: Any, path_item: Mapping[str, Any], operation: Mapping[str, Any]) -> dict[tuple[str, str], dict]:
    combined: list[Any] = []
    for source in (path_item.get("parameters"), operation.get("parameters")):
        if isinstance(source, list):
            combined.extend(source)
    result: dict[tuple[str, str], dict] = {}
    for parameter in combined:
        resolved = _resolve_schema(doc, parameter)
        if not isinstance(resolved, dict):
            continue
        name = resolved.get("name")
        location = resolved.get("in")
        if isinstance(name, str) and isinstance(location, str):
            result[(location, name)] = resolved
    return result


def _diff_media_content(
    baseline_doc: Any,
    target_doc: Any,
    baseline_item: Mapping[str, Any],
    target_item: Mapping[str, Any],
    pointer: str,
    *,
    context: str,
    changes: list[dict],
    policy: Mapping[str, bool],
) -> None:
    b_content = baseline_item.get("content") if isinstance(baseline_item.get("content"), dict) else {}
    t_content = target_item.get("content") if isinstance(target_item.get("content"), dict) else {}
    if b_content and not t_content:
        _add_change(
            changes,
            "API_REQUEST_CONTENT_REMOVED" if context == "request" else "API_RESPONSE_SCHEMA_REMOVED",
            "BREAKING",
            pointer + "/content",
            "openapi-compatibility",
            "content definitions removed",
            [pointer + "/content"],
        )
        return
    for media_type in sorted(b_content):
        media_ptr = f"{pointer}/content/{_jptr_escape(str(media_type))}"
        if media_type not in t_content:
            code = "API_REQUEST_CONTENT_REMOVED" if context == "request" else "API_RESPONSE_CONTENT_REMOVED"
            _add_change(
                changes,
                code,
                "BREAKING",
                media_ptr,
                "openapi-compatibility",
                f"media type removed: {media_type}",
                [media_ptr],
            )
            continue
        b_media = b_content.get(media_type)
        t_media = t_content.get(media_type)
        if isinstance(b_media, dict) and isinstance(t_media, dict):
            if "schema" in b_media and "schema" not in t_media:
                code = "API_REQUEST_SCHEMA_REMOVED" if context == "request" else "API_RESPONSE_SCHEMA_REMOVED"
                _add_change(
                    changes,
                    code,
                    "BREAKING",
                    media_ptr + "/schema",
                    "openapi-compatibility",
                    "schema removed from media type",
                    [media_ptr + "/schema"],
                )
            elif "schema" in b_media and "schema" in t_media:
                _compare_schemas(
                    baseline_doc,
                    target_doc,
                    b_media["schema"],
                    t_media["schema"],
                    media_ptr + "/schema",
                    context=context,
                    kind="openapi",
                    changes=changes,
                    policy=policy,
                )
            elif "schema" not in b_media and "schema" in t_media:
                _add_change(
                    changes,
                    "API_SCHEMA_TYPE_NARROWED",
                    "BREAKING",
                    media_ptr + "/schema",
                    "openapi-compatibility",
                    "schema constraint added where baseline had none",
                    [media_ptr + "/schema"],
                )
    for media_type in sorted(set(t_content) - set(b_content)):
        media_ptr = f"{pointer}/content/{_jptr_escape(str(media_type))}"
        flag = "allow_response_field_addition" if context == "response" else "allow_optional_request_body"
        code = "API_RESPONSE_CONTENT_ADDED" if context == "response" else "API_REQUEST_CONTENT_ADDED"
        _add_additive_change(
            changes,
            policy,
            code=code,
            flag=flag,
            path=media_ptr,
            rule="openapi-compatibility",
            message=f"media type added: {media_type}",
            evidence=[media_ptr],
        )


def _diff_openapi_documents(
    baseline: Mapping[str, Any],
    target: Mapping[str, Any],
    policy: Mapping[str, bool],
) -> list[dict]:
    changes: list[dict] = []
    b_paths = baseline.get("paths") if isinstance(baseline.get("paths"), dict) else {}
    t_paths = target.get("paths") if isinstance(target.get("paths"), dict) else {}
    for path_key in sorted(set(b_paths) - set(t_paths)):
        ptr = f"#/paths/{_jptr_escape(str(path_key))}"
        _add_change(
            changes,
            "API_PATH_REMOVED",
            "BREAKING",
            ptr,
            "openapi-compatibility",
            f"path removed: {path_key}",
            [ptr],
        )
    for path_key in sorted(set(t_paths) - set(b_paths)):
        ptr = f"#/paths/{_jptr_escape(str(path_key))}"
        _add_additive_change(
            changes,
            policy,
            code="API_PATH_ADDED",
            flag="allow_new_paths",
            path=ptr,
            rule="openapi-compatibility",
            message=f"path added: {path_key}",
            evidence=[ptr],
        )
    for path_key in sorted(set(b_paths) & set(t_paths)):
        b_item = b_paths.get(path_key)
        t_item = t_paths.get(path_key)
        if not isinstance(b_item, dict) or not isinstance(t_item, dict):
            continue
        p_ptr = f"#/paths/{_jptr_escape(str(path_key))}"
        for method in METHODS:
            b_has = method in b_item
            t_has = method in t_item
            if b_has and not t_has:
                op_ptr = f"{p_ptr}/{method}"
                _add_change(
                    changes,
                    "API_OPERATION_REMOVED",
                    "BREAKING",
                    op_ptr,
                    "openapi-compatibility",
                    f"operation removed: {method.upper()} {path_key}",
                    [op_ptr],
                )
            elif t_has and not b_has:
                op_ptr = f"{p_ptr}/{method}"
                _add_additive_change(
                    changes,
                    policy,
                    code="API_OPERATION_ADDED",
                    flag="allow_new_operations",
                    path=op_ptr,
                    rule="openapi-compatibility",
                    message=f"operation added: {method.upper()} {path_key}",
                    evidence=[op_ptr],
                )
        for method in METHODS:
            if method not in b_item or method not in t_item:
                continue
            b_op = b_item.get(method)
            t_op = t_item.get(method)
            if not isinstance(b_op, dict) or not isinstance(t_op, dict):
                continue
            op_ptr = f"{p_ptr}/{method}"
            b_params = _diff_params(baseline, b_item, b_op)
            t_params = _diff_params(target, t_item, t_op)
            for key in sorted(set(b_params) - set(t_params)):
                b_param = b_params[key]
                location, name = key
                param_ptr = f"{op_ptr}/parameters/{_jptr_escape(location)}:{_jptr_escape(name)}"
                if b_param.get("required") is True:
                    _add_change(
                        changes,
                        "API_REQUIRED_PARAMETER_REMOVED",
                        "BREAKING",
                        param_ptr,
                        "openapi-compatibility",
                        f"required parameter removed or renamed: {name} in {location}",
                        [param_ptr],
                    )
                elif _policy_allows(policy, "allow_optional_parameter_removal"):
                    _add_change(
                        changes,
                        "API_PARAMETER_REMOVED",
                        "COMPATIBLE",
                        param_ptr,
                        "openapi-compatibility",
                        f"optional parameter removed: {name} in {location}",
                        [param_ptr],
                    )
                else:
                    _add_change(
                        changes,
                        "API_PARAMETER_REMOVED",
                        "BREAKING",
                        param_ptr,
                        "compatibility-policy",
                        f"optional parameter removed: {name} in {location}; not permitted by policy",
                        [param_ptr],
                    )
            for key in sorted(set(t_params) - set(b_params)):
                t_param = t_params[key]
                location, name = key
                param_ptr = f"{op_ptr}/parameters/{_jptr_escape(location)}:{_jptr_escape(name)}"
                if t_param.get("required") is True:
                    _add_change(
                        changes,
                        "API_REQUIRED_PARAMETER_ADDED",
                        "BREAKING",
                        param_ptr,
                        "openapi-compatibility",
                        f"new required parameter added: {name} in {location}",
                        [param_ptr],
                    )
                else:
                    _add_additive_change(
                        changes,
                        policy,
                        code="API_OPTIONAL_PARAMETER_ADDED",
                        flag="allow_optional_request_parameters",
                        path=param_ptr,
                        rule="openapi-compatibility",
                        message=f"optional parameter added: {name} in {location}",
                        evidence=[param_ptr],
                    )
            for key in sorted(set(b_params) & set(t_params)):
                b_param = b_params[key]
                t_param = t_params[key]
                location, name = key
                param_ptr = f"{op_ptr}/parameters/{_jptr_escape(location)}:{_jptr_escape(name)}"
                was_required = b_param.get("required") is True
                is_required = t_param.get("required") is True
                if not was_required and is_required:
                    _add_change(
                        changes,
                        "API_PARAMETER_NOW_REQUIRED",
                        "BREAKING",
                        param_ptr,
                        "openapi-compatibility",
                        f"parameter became required: {name} in {location}",
                        [param_ptr],
                    )
                elif was_required and not is_required:
                    _add_change(
                        changes,
                        "API_PARAMETER_NO_LONGER_REQUIRED",
                        "COMPATIBLE",
                        param_ptr,
                        "openapi-compatibility",
                        f"parameter is no longer required: {name} in {location}",
                        [param_ptr],
                    )
                if "schema" in b_param and "schema" in t_param:
                    _compare_schemas(
                        baseline,
                        target,
                        b_param["schema"],
                        t_param["schema"],
                        param_ptr + "/schema",
                        context="request",
                        kind="openapi",
                        changes=changes,
                        policy=policy,
                    )
            b_rb = b_op.get("requestBody")
            t_rb = t_op.get("requestBody")
            rb_ptr = op_ptr + "/requestBody"
            if b_rb is not None and t_rb is None:
                _add_change(
                    changes,
                    "API_REQUEST_BODY_REMOVED",
                    "BREAKING",
                    rb_ptr,
                    "openapi-compatibility",
                    "requestBody removed",
                    [rb_ptr],
                )
            elif b_rb is None and t_rb is not None:
                resolved = _resolve_schema(target, t_rb)
                if isinstance(resolved, dict) and resolved.get("required") is True:
                    _add_change(
                        changes,
                        "API_REQUEST_BODY_REQUIRED_ADDED",
                        "BREAKING",
                        rb_ptr,
                        "openapi-compatibility",
                        "new required requestBody added",
                        [rb_ptr],
                    )
                else:
                    _add_additive_change(
                        changes,
                        policy,
                        code="API_OPTIONAL_REQUEST_BODY_ADDED",
                        flag="allow_optional_request_body",
                        path=rb_ptr,
                        rule="openapi-compatibility",
                        message="optional requestBody added",
                        evidence=[rb_ptr],
                    )
            elif b_rb is not None and t_rb is not None:
                b_rb_doc = _resolve_schema(baseline, b_rb)
                t_rb_doc = _resolve_schema(target, t_rb)
                if isinstance(b_rb_doc, dict) and isinstance(t_rb_doc, dict):
                    if b_rb_doc.get("required") is not True and t_rb_doc.get("required") is True:
                        _add_change(
                            changes,
                            "API_REQUEST_BODY_NOW_REQUIRED",
                            "BREAKING",
                            rb_ptr,
                            "openapi-compatibility",
                            "requestBody became required",
                            [rb_ptr],
                        )
                    _diff_media_content(
                        baseline,
                        target,
                        b_rb_doc,
                        t_rb_doc,
                        rb_ptr,
                        context="request",
                        changes=changes,
                        policy=policy,
                    )
            b_responses = b_op.get("responses") if isinstance(b_op.get("responses"), dict) else {}
            t_responses = t_op.get("responses") if isinstance(t_op.get("responses"), dict) else {}
            resp_base = op_ptr + "/responses"
            for code in sorted(set(b_responses) - set(t_responses), key=str):
                resp_ptr = f"{resp_base}/{_jptr_escape(str(code))}"
                _add_change(
                    changes,
                    "API_RESPONSE_REMOVED",
                    "BREAKING",
                    resp_ptr,
                    "openapi-compatibility",
                    f"response removed: {code}",
                    [resp_ptr],
                )
            for code in sorted(set(t_responses) - set(b_responses), key=str):
                resp_ptr = f"{resp_base}/{_jptr_escape(str(code))}"
                _add_additive_change(
                    changes,
                    policy,
                    code="API_RESPONSE_ADDED",
                    flag="allow_response_addition",
                    path=resp_ptr,
                    rule="openapi-compatibility",
                    message=f"response added: {code}",
                    evidence=[resp_ptr],
                )
            for code in sorted(set(b_responses) & set(t_responses), key=str):
                resp_ptr = f"{resp_base}/{_jptr_escape(str(code))}"
                b_resp = _resolve_schema(baseline, b_responses[code])
                t_resp = _resolve_schema(target, t_responses[code])
                if isinstance(b_resp, dict) and isinstance(t_resp, dict):
                    _diff_media_content(
                        baseline,
                        target,
                        b_resp,
                        t_resp,
                        resp_ptr,
                        context="response",
                        changes=changes,
                        policy=policy,
                    )
    return changes


def _diff_receipt(
    *,
    kind: str,
    observed_at: str,
    project_id: str,
    repository_id: str,
    baseline_sha: str,
    target_sha: str,
    changes: Sequence[dict],
    policy: Mapping[str, bool],
    validation_violations: Sequence[dict] | None = None,
) -> dict:
    combined_violations = list(validation_violations or [])
    combined_violations.extend(_convert_changes_to_violations(changes))
    sorted_changes = sorted(
        changes,
        key=lambda c: (
            str(c.get("path", "")),
            str(c.get("code", "")),
            str(c.get("message", "")),
            str(c.get("classification", "")),
        ),
    )
    breaking = [c for c in sorted_changes if c.get("classification") == "BREAKING"]
    additive = [c for c in sorted_changes if c.get("classification") == "ADDITIVE"]
    compatible = [c for c in sorted_changes if c.get("classification") == "COMPATIBLE"]
    diff_payload = {
        "kind": kind,
        "baseline_sha": baseline_sha,
        "target_sha": target_sha,
        "breaking": bool(breaking),
        "changes": sorted_changes,
        "policy": dict(policy),
    }
    return _finalize_receipt(
        operation="diff",
        observed_at=observed_at,
        project_id=project_id,
        repository_id=repository_id,
        source_sha=target_sha,
        baseline_sha=baseline_sha,
        violations=combined_violations,
        exceptions_report=_empty_exceptions_report(),
        checks=[],
        diff=diff_payload,
        policy=dict(policy),
        extra_summary={
            "changes_total": len(sorted_changes),
            "breaking_changes": len(breaking),
            "additive_changes": len(additive),
            "compatible_changes": len(compatible),
        },
    )


def diff_openapi(
    baseline: Mapping[str, Any],
    target: Mapping[str, Any],
    *,
    policy: Mapping[str, Any] | None = None,
    baseline_sha: str | None = None,
    target_sha: str | None = None,
    project_id: str = "UNKNOWN",
    repository_id: str = "UNKNOWN",
    observed_at: str | None = None,
) -> dict:
    observed = normalize_timestamp(observed_at, field="observed_at")
    normalized_policy = _normalize_policy(policy, DEFAULT_OPENAPI_POLICY)
    baseline_sha_v = _validate_sha(baseline_sha, "baseline_sha", allow_none=True) or git_blob_sha(_canonical_json_bytes(baseline))
    target_sha_v = _validate_sha(target_sha, "target_sha", allow_none=True) or git_blob_sha(_canonical_json_bytes(target))
    base_violations = validate_openapi_document(baseline, "baseline")
    target_violations = validate_openapi_document(target, "target")
    if base_violations or target_violations:
        return _diff_receipt(
            kind="openapi",
            observed_at=observed,
            project_id=project_id,
            repository_id=repository_id,
            baseline_sha=baseline_sha_v,
            target_sha=target_sha_v,
            changes=[],
            policy=normalized_policy,
            validation_violations=[*base_violations, *target_violations],
        )
    changes = _diff_openapi_documents(baseline, target, normalized_policy)
    return _diff_receipt(
        kind="openapi",
        observed_at=observed,
        project_id=project_id,
        repository_id=repository_id,
        baseline_sha=baseline_sha_v,
        target_sha=target_sha_v,
        changes=changes,
        policy=normalized_policy,
    )


def _diff_asyncapi_channels(
    baseline: Mapping[str, Any],
    target: Mapping[str, Any],
    policy: Mapping[str, bool],
) -> list[dict]:
    changes: list[dict] = []
    b_channels = baseline.get("channels") if isinstance(baseline.get("channels"), dict) else {}
    t_channels = target.get("channels") if isinstance(target.get("channels"), dict) else {}
    for name in sorted(set(b_channels) - set(t_channels)):
        ptr = f"#/channels/{_jptr_escape(str(name))}"
        _add_change(changes, "EVENT_CHANNEL_REMOVED", "BREAKING", ptr, "event-schema-compatibility", f"channel removed: {name}", [ptr])
    for name in sorted(set(t_channels) - set(b_channels)):
        ptr = f"#/channels/{_jptr_escape(str(name))}"
        _add_additive_change(
            changes,
            policy,
            code="EVENT_CHANNEL_ADDED",
            flag="allow_additive",
            path=ptr,
            rule="event-schema-compatibility",
            message=f"channel added: {name}",
            evidence=[ptr],
        )
    for channel in sorted(set(b_channels) & set(t_channels)):
        b_ch = b_channels.get(channel)
        t_ch = t_channels.get(channel)
        if not isinstance(b_ch, dict) or not isinstance(t_ch, dict):
            continue
        b_msgs = b_ch.get("messages") if isinstance(b_ch.get("messages"), dict) else {}
        t_msgs = t_ch.get("messages") if isinstance(t_ch.get("messages"), dict) else {}
        base_ptr = f"#/channels/{_jptr_escape(str(channel))}/messages"
        for msg in sorted(set(b_msgs) - set(t_msgs)):
            ptr = f"{base_ptr}/{_jptr_escape(str(msg))}"
            _add_change(changes, "EVENT_MESSAGE_REMOVED", "BREAKING", ptr, "event-schema-compatibility", f"message removed: {channel}/{msg}", [ptr])
        for msg in sorted(set(t_msgs) - set(b_msgs)):
            ptr = f"{base_ptr}/{_jptr_escape(str(msg))}"
            _add_additive_change(
                changes,
                policy,
                code="EVENT_MESSAGE_ADDED",
                flag="allow_additive",
                path=ptr,
                rule="event-schema-compatibility",
                message=f"message added: {channel}/{msg}",
                evidence=[ptr],
            )
        for msg in sorted(set(b_msgs) & set(t_msgs)):
            b_msg = _resolve_schema(baseline, b_msgs[msg])
            t_msg = _resolve_schema(target, t_msgs[msg])
            if not isinstance(b_msg, dict) or not isinstance(t_msg, dict):
                continue
            b_payload = b_msg.get("payload")
            t_payload = t_msg.get("payload")
            ptr = f"{base_ptr}/{_jptr_escape(str(msg))}/payload"
            if isinstance(b_payload, dict) and isinstance(t_payload, dict):
                _compare_schemas(
                    baseline,
                    target,
                    b_payload,
                    t_payload,
                    ptr,
                    context="event",
                    kind="event",
                    changes=changes,
                    policy=policy,
                )
    return changes


def diff_event_schemas(
    baseline: Mapping[str, Any],
    target: Mapping[str, Any],
    *,
    policy: Mapping[str, Any] | None = None,
    baseline_sha: str | None = None,
    target_sha: str | None = None,
    project_id: str = "UNKNOWN",
    repository_id: str = "UNKNOWN",
    observed_at: str | None = None,
    kind: str = "event_schema",
) -> dict:
    observed = normalize_timestamp(observed_at, field="observed_at")
    normalized_policy = _normalize_policy(policy, DEFAULT_EVENT_POLICY)
    baseline_sha_v = _validate_sha(baseline_sha, "baseline_sha", allow_none=True) or git_blob_sha(_canonical_json_bytes(baseline))
    target_sha_v = _validate_sha(target_sha, "target_sha", allow_none=True) or git_blob_sha(_canonical_json_bytes(target))
    if kind == "asyncapi":
        base_violations = validate_asyncapi_document(baseline, "baseline")
        target_violations = validate_asyncapi_document(target, "target")
        if base_violations or target_violations:
            return _diff_receipt(
                kind="asyncapi",
                observed_at=observed,
                project_id=project_id,
                repository_id=repository_id,
                baseline_sha=baseline_sha_v,
                target_sha=target_sha_v,
                changes=[],
                policy=normalized_policy,
                validation_violations=[*base_violations, *target_violations],
            )
        changes = _diff_asyncapi_channels(baseline, target, normalized_policy)
        return _diff_receipt(
            kind="asyncapi",
            observed_at=observed,
            project_id=project_id,
            repository_id=repository_id,
            baseline_sha=baseline_sha_v,
            target_sha=target_sha_v,
            changes=changes,
            policy=normalized_policy,
        )
    base_violations = validate_json_schema_document(baseline, "baseline", rule="event-schema-structural")
    target_violations = validate_json_schema_document(target, "target", rule="event-schema-structural")
    if base_violations or target_violations:
        return _diff_receipt(
            kind=kind if kind in {"event_schema", "json_schema"} else "event_schema",
            observed_at=observed,
            project_id=project_id,
            repository_id=repository_id,
            baseline_sha=baseline_sha_v,
            target_sha=target_sha_v,
            changes=[],
            policy=normalized_policy,
            validation_violations=[*base_violations, *target_violations],
        )
    changes: list[dict] = []
    _compare_schemas(
        baseline,
        target,
        baseline,
        target,
        "#",
        context="event",
        kind="event",
        changes=changes,
        policy=normalized_policy,
    )
    return _diff_receipt(
        kind=kind if kind in {"event_schema", "json_schema"} else "event_schema",
        observed_at=observed,
        project_id=project_id,
        repository_id=repository_id,
        baseline_sha=baseline_sha_v,
        target_sha=target_sha_v,
        changes=changes,
        policy=normalized_policy,
    )


# ---------------------------------------------------------------------------
# CLI input helpers


def load_json_file(path: Path | str, *, label: str = "JSON file") -> Any:
    target = Path(path)
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise UsageError(f"cannot read {label} {target}: {exc}") from exc
    try:
        return _json_loads_unique(text)
    except _DuplicateJSONKeyError as exc:
        raise UsageError(f"{label} {target} contains duplicate key {exc.key!r}") from exc
    except json.JSONDecodeError as exc:
        raise UsageError(
            f"{label} {target} is not valid JSON: {exc.msg} at line {exc.lineno} column {exc.colno}"
        ) from exc


def load_exceptions_file(path: Path | str) -> Any:
    return load_json_file(path, label="exceptions file")


def load_client_manifests_file(path: Path | str) -> Any:
    return load_json_file(path, label="client manifest")


def load_registry_file(path: Path | str) -> dict:
    data = load_json_file(path, label="registry")
    if not isinstance(data, dict):
        raise UsageError("registry JSON must be an object")
    return data


def _load_document_bytes_for_diff(raw: bytes, source_path: str, kind: str) -> tuple[Any | None, list[dict]]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, [
            _violation(
                "SOURCE_NOT_UTF8",
                "ERROR",
                source_path,
                "encoding",
                f"{kind} document {source_path} is not valid UTF-8",
                [source_path],
            )
        ]
    suffix = Path(source_path).suffix.lower()
    if kind in {"event_schema", "json_schema"}:
        if suffix in {".yaml", ".yml"}:
            return _load_yaml_document(text, source_path, rule="event-schema-structural")
        return _load_json_document(text, source_path)
    if kind == "asyncapi":
        if suffix == ".json" or text.lstrip().startswith(("{", "[")):
            return _load_json_document(text, source_path)
        return _load_yaml_document(text, source_path, rule="asyncapi-2.x-3.x-structure")
    if kind == "openapi":
        if suffix == ".json" or text.lstrip().startswith(("{", "[")):
            return _load_json_document(text, source_path)
        return _load_yaml_document(text, source_path, rule="openapi-3.x-structure")
    return None, [
        _violation(
            "CONTRACT_KIND_UNSUPPORTED",
            "ERROR",
            source_path,
            "contract-compatibility",
            f"unsupported diff kind: {kind}",
            [source_path],
        )
    ]


def _load_document_file_for_diff(path: Path, kind: str) -> tuple[Any, bytes]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise UsageError(f"cannot read {kind} document {path}: {exc}") from exc
    doc, violations = _load_document_bytes_for_diff(raw, str(path), kind)
    if violations:
        raise UsageError(violations[0]["message"])
    return doc, raw


# ---------------------------------------------------------------------------
# Repository contract compatibility diff (explicit baseline..candidate commits)

COMPATIBILITY_CONTRACT_TYPES = ("openapi", "asyncapi", "event_schema", "json_schema")
COMPATIBILITY_CONTRACT_TYPE_SET = frozenset(COMPATIBILITY_CONTRACT_TYPES)
CI_EVIDENCE_SCHEMA = "alphadev.ci-evidence/1"


def _git_commit_exists(root: Path, sha: str) -> bool:
    proc = _run_git(root, ["cat-file", "-e", f"{sha}^{{commit}}"], check=False)
    return proc.returncode == 0


def _git_show_blob(root: Path, commit: str, rel_path: str) -> bytes | None:
    proc = _run_git(root, ["show", f"{commit}:{rel_path}"], check=False, text=False)
    if proc.returncode != 0:
        return None
    raw = proc.stdout
    if isinstance(raw, str):
        return raw.encode("utf-8", errors="surrogateescape")
    return raw


def _git_changed_statuses(root: Path, baseline_sha: str, candidate_sha: str) -> list[tuple[str, str, str]]:
    proc = _run_git(
        root,
        ["diff", "--name-status", "-z", "-M", baseline_sha, candidate_sha, "--"],
        check=True,
        text=True,
    )
    tokens = proc.stdout.split("\0")
    entries: list[tuple[str, str, str]] = []
    index = 0
    while index < len(tokens):
        status = tokens[index]
        if not status:
            index += 1
            continue
        code = status[0]
        if code in {"R", "C"}:
            old_path = tokens[index + 1] if index + 1 < len(tokens) else ""
            new_path = tokens[index + 2] if index + 2 < len(tokens) else ""
            entries.append((code, old_path, new_path))
            index += 3
        elif code == "A":
            new_path = tokens[index + 1] if index + 1 < len(tokens) else ""
            entries.append((code, "", new_path))
            index += 2
        elif code == "D":
            old_path = tokens[index + 1] if index + 1 < len(tokens) else ""
            entries.append((code, old_path, ""))
            index += 2
        else:
            path = tokens[index + 1] if index + 1 < len(tokens) else ""
            entries.append((code, path, path))
            index += 2
    return entries


def _path_excluded_from_repo_diff(rel_path: str) -> bool:
    parts = rel_path.split("/")
    if any(part in DEFAULT_EXCLUDED_DIRS for part in parts[:-1]):
        return True
    if any(rel_path == prefix or rel_path.startswith(prefix + "/") for prefix in DEFAULT_EXCLUDED_PREFIXES):
        return True
    return _is_secret_path(rel_path)


def _load_repo_contract_blob(
    root: Path, commit: str, rel_path: str
) -> tuple[str | None, bytes | None, str | None]:
    """Return (contract_type, bytes, skip_reason) for a historical repo path."""
    if not rel_path:
        return None, None, None
    if _path_excluded_from_repo_diff(rel_path) or not _candidate_supported(rel_path):
        return None, None, None
    raw = _git_show_blob(root, commit, rel_path)
    if raw is None:
        raise UsageError(f"cannot read {rel_path} at commit {commit}")
    if len(raw) > MAX_FILE_BYTES:
        return None, raw, "too_large_skipped"
    if b"\x00" in raw:
        return None, raw, "binary_skipped"
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, raw, "not_utf8_skipped"
    if _looks_secret_text(text):
        return None, raw, "secret_like_skipped"
    contract_type = _classify_file(rel_path, raw)
    return contract_type, raw, None


def _validate_repo_policy(policy: Mapping[str, Any] | None) -> dict[str, bool]:
    if policy is None:
        return {}
    if not isinstance(policy, Mapping):
        raise UsageError("policy must be a JSON object of boolean flags")
    allowed = set(DEFAULT_OPENAPI_POLICY) | set(DEFAULT_EVENT_POLICY)
    normalized: dict[str, bool] = {}
    for key, value in policy.items():
        if key not in allowed:
            raise UsageError(f"unknown compatibility policy flag: {key!r}")
        if not isinstance(value, bool):
            raise UsageError(f"compatibility policy flag {key!r} must be boolean")
        normalized[key] = value
    return normalized


def _compat_policy_for_kind(policy: Mapping[str, bool], kind: str) -> dict[str, bool]:
    defaults = DEFAULT_OPENAPI_POLICY if kind == "openapi" else DEFAULT_EVENT_POLICY
    filtered = {key: value for key, value in policy.items() if key in defaults}
    return _normalize_policy(filtered, defaults)


def _scope_change_path(path: str, rel_path: str) -> str:
    if path.startswith("#"):
        return f"{rel_path}{path}"
    if path.startswith("/"):
        return f"{rel_path}#{path}"
    if path in {"baseline", "target"}:
        return rel_path
    return path


def _scope_change(change: Mapping[str, Any], rel_path: str) -> dict:
    scoped = dict(change)
    scoped["path"] = _scope_change_path(str(change.get("path", "")), rel_path)
    evidence: list[str] = []
    for entry in change.get("evidence", []):
        text = str(entry)
        if text.startswith("#") or text.startswith("/"):
            text = _scope_change_path(text, rel_path)
        evidence.append(text)
    scoped["evidence"] = evidence
    return scoped


def _rewrite_violation(
    violation: Mapping[str, Any],
    baseline_path: str | None,
    target_path: str | None,
) -> dict:
    rewritten = dict(violation)
    path = str(violation.get("path", ""))
    if baseline_path and path.startswith("baseline#"):
        path = baseline_path + path[len("baseline"):]
    elif target_path and path.startswith("target#"):
        path = target_path + path[len("target"):]
    elif baseline_path and path == "baseline":
        path = baseline_path
    elif target_path and path == "target":
        path = target_path
    elif path.startswith("#"):
        rel = target_path or baseline_path
        if rel:
            path = f"{rel}{path}"
    rewritten["path"] = path
    evidence: list[str] = []
    for entry in violation.get("evidence", []):
        text = str(entry)
        if baseline_path and text.startswith("baseline#"):
            text = baseline_path + text[len("baseline"):]
        elif target_path and text.startswith("target#"):
            text = target_path + text[len("target"):]
        elif baseline_path and text == "baseline":
            text = baseline_path
        elif target_path and text == "target":
            text = target_path
        elif text.startswith("#"):
            rel = target_path or baseline_path
            if rel:
                text = f"{rel}{text}"
        evidence.append(text)
    rewritten["evidence"] = evidence
    return rewritten


def _change_sort_key(change: Mapping[str, Any]) -> tuple:
    return (
        str(change.get("path", "")),
        str(change.get("code", "")),
        str(change.get("message", "")),
        str(change.get("classification", "")),
    )


def _diff_summary_extra(changes: Sequence[Mapping[str, Any]], files_total: int, skipped_total: int = 0) -> dict[str, int]:
    return {
        "changes_total": len(changes),
        "breaking_changes": sum(1 for c in changes if c.get("classification") == "BREAKING"),
        "additive_changes": sum(1 for c in changes if c.get("classification") == "ADDITIVE"),
        "compatible_changes": sum(1 for c in changes if c.get("classification") == "COMPATIBLE"),
        "files_total": files_total,
        "skipped_files_total": skipped_total,
    }


def _build_file_diff_receipt(
    *,
    kind: str,
    observed_at: str,
    project_id: str,
    repository_id: str,
    baseline_sha: str,
    candidate_sha: str,
    changes: Sequence[Mapping[str, Any]],
    validation_violations: Sequence[Mapping[str, Any]],
    policy: Mapping[str, bool],
    file_record: dict[str, Any],
) -> dict:
    sorted_changes = sorted((dict(change) for change in changes), key=_change_sort_key)
    combined_violations = list(validation_violations) + _convert_changes_to_violations(sorted_changes)
    breaking = any(change.get("classification") == "BREAKING" for change in sorted_changes)
    diff_payload = {
        "kind": kind,
        "baseline_sha": baseline_sha,
        "target_sha": candidate_sha,
        "breaking": breaking,
        "changes": sorted_changes,
        "policy": dict(policy),
        "files": [file_record],
    }
    receipt = _finalize_receipt(
        operation="diff",
        observed_at=observed_at,
        project_id=project_id,
        repository_id=repository_id,
        source_sha=candidate_sha,
        baseline_sha=baseline_sha,
        violations=combined_violations,
        exceptions_report=_empty_exceptions_report(),
        checks=[],
        diff=diff_payload,
        policy=dict(policy),
        extra_summary=_diff_summary_extra(sorted_changes, 1),
    )
    file_record.update(
        {
            "status": receipt["status"],
            "breaking": receipt["diff"]["breaking"],
            "changes_total": len(receipt["diff"]["changes"]),
            "violations_total": len(receipt["violations"]),
        }
    )
    receipt["diff"]["files"] = [file_record]
    return receipt


def _diff_contract_content(
    *,
    baseline_path: str,
    target_path: str,
    kind: str,
    baseline_raw: bytes,
    target_raw: bytes,
    policy: Mapping[str, bool],
    observed_at: str,
    project_id: str,
    repository_id: str,
    baseline_sha: str,
    candidate_sha: str,
) -> tuple[list[dict], list[dict], dict[str, bool]]:
    kind_policy = _compat_policy_for_kind(policy, kind)
    baseline_doc, base_load_violations = _load_document_bytes_for_diff(baseline_raw, baseline_path, kind)
    target_doc, target_load_violations = _load_document_bytes_for_diff(target_raw, target_path, kind)
    if base_load_violations or target_load_violations:
        violations = [
            _rewrite_violation(item, baseline_path, target_path)
            for item in [*base_load_violations, *target_load_violations]
        ]
        return [], violations, kind_policy
    filtered_policy = {key: value for key, value in policy.items() if key in (DEFAULT_OPENAPI_POLICY if kind == "openapi" else DEFAULT_EVENT_POLICY)}
    if kind == "openapi":
        receipt = diff_openapi(
            baseline_doc,
            target_doc,
            policy=filtered_policy,
            baseline_sha=baseline_sha,
            target_sha=candidate_sha,
            project_id=project_id,
            repository_id=repository_id,
            observed_at=observed_at,
        )
    else:
        receipt = diff_event_schemas(
            baseline_doc,
            target_doc,
            policy=filtered_policy,
            baseline_sha=baseline_sha,
            target_sha=candidate_sha,
            project_id=project_id,
            repository_id=repository_id,
            observed_at=observed_at,
            kind=kind,
        )
    raw_changes = receipt["diff"]["changes"]
    scoped_changes = [_scope_change(change, target_path) for change in raw_changes]
    if raw_changes:
        validation_violations: list[dict] = []
    else:
        validation_violations = [
            _rewrite_violation(item, baseline_path, target_path)
            for item in receipt["violations"]
        ]
    return scoped_changes, validation_violations, kind_policy


def _file_record(
    *,
    path: str,
    change: str,
    kind: str | None,
    baseline_kind: str | None,
    target_kind: str | None,
    baseline_path: str | None,
    target_path: str | None,
    baseline_raw: bytes | None,
    target_raw: bytes | None,
    baseline_sha: str,
    candidate_sha: str,
) -> dict[str, Any]:
    evidence_refs: list[str] = []
    if baseline_path:
        evidence_refs.append(f"{baseline_path}@{baseline_sha}")
    if target_path:
        evidence_refs.append(f"{target_path}@{candidate_sha}")
    return {
        "path": path,
        "change": change,
        "kind": kind,
        "baseline_kind": baseline_kind,
        "target_kind": target_kind,
        "baseline_path": baseline_path,
        "target_path": target_path,
        "baseline_blob_sha": git_blob_sha(baseline_raw) if baseline_raw is not None else None,
        "target_blob_sha": git_blob_sha(target_raw) if target_raw is not None else None,
        "baseline_content_sha256": sha256_bytes(baseline_raw) if baseline_raw is not None else None,
        "target_content_sha256": sha256_bytes(target_raw) if target_raw is not None else None,
        "evidence_refs": sorted(set(evidence_refs)),
    }


def diff_repository(
    root: Path | str,
    *,
    baseline_sha: str,
    candidate_sha: str,
    project_id: str | None = None,
    repository_id: str | None = None,
    observed_at: str | None = None,
    policy: Mapping[str, Any] | None = None,
    environment: str = "ci",
) -> dict:
    """Diff compatibility-applicable contracts changed between two explicit commits.

    Uses git ``show``/``diff`` read-only against the exact commits and reuses the
    existing OpenAPI/AsyncAPI/JSON Schema compatibility rules. A single-kind
    result is returned as an ``alphadev.canon-registry-receipt/1`` diff receipt;
    mixed-kind or no-change results use the documented
    ``alphadev.ci-evidence/1`` shape derived from the same real per-file diffs.
    """
    baseline_sha_v = _validate_sha(baseline_sha, "baseline_sha", allow_none=False)
    candidate_sha_v = _validate_sha(candidate_sha, "candidate_sha", allow_none=False)
    observed = normalize_timestamp(observed_at, field="observed_at")
    validated_policy = _validate_repo_policy(policy)
    toplevel, _head_sha, _head_blobs = git_head_info(root)
    repo_id = repository_id or toplevel.name
    proj_id = project_id or repo_id
    if not isinstance(proj_id, str) or not proj_id.strip():
        raise UsageError("project_id must be a non-empty string")
    if not isinstance(repo_id, str) or not repo_id.strip():
        raise UsageError("repository_id must be a non-empty string")
    proj_id = proj_id.strip()
    repo_id = repo_id.strip()
    for label, sha in (("baseline", baseline_sha_v), ("candidate", candidate_sha_v)):
        if not _git_commit_exists(toplevel, sha):
            raise UsageError(f"{label} commit not found in repository: {sha}")

    per_file_receipts: list[dict] = []
    ignored_files: list[dict[str, str]] = []

    for status_code, old_path, new_path in _git_changed_statuses(toplevel, baseline_sha_v, candidate_sha_v):
        old_kind, old_raw, old_skip = _load_repo_contract_blob(toplevel, baseline_sha_v, old_path)
        new_kind, new_raw, new_skip = _load_repo_contract_blob(toplevel, candidate_sha_v, new_path)
        for path_value, skip in ((old_path, old_skip), (new_path, new_skip)):
            if path_value and skip:
                ignored_files.append({"path": path_value, "change": status_code, "reason": skip})
        old_supported = old_kind in COMPATIBILITY_CONTRACT_TYPE_SET
        new_supported = new_kind in COMPATIBILITY_CONTRACT_TYPE_SET

        if not old_supported and not new_supported:
            for path_value, kind_value in ((old_path, old_kind), (new_path, new_kind)):
                if path_value and kind_value is not None and kind_value not in COMPATIBILITY_CONTRACT_TYPE_SET:
                    ignored_files.append(
                        {
                            "path": path_value,
                            "change": status_code,
                            "reason": f"contract_type_not_compatibility_applicable:{kind_value}",
                        }
                    )
            continue

        receipt: dict | None = None

        if status_code == "D":
            if not old_supported:
                continue
            assert old_path and old_kind
            kind_policy = _compat_policy_for_kind(validated_policy, old_kind)
            changes = [
                _change(
                    "CONTRACT_FILE_REMOVED",
                    "BREAKING",
                    old_path,
                    "contract-compatibility",
                    f"{old_kind} contract removed: {old_path}",
                    [f"{old_path}@{baseline_sha_v}"],
                )
            ]
            record = _file_record(
                path=old_path,
                change="deleted",
                kind=old_kind,
                baseline_kind=old_kind,
                target_kind=None,
                baseline_path=old_path,
                target_path=None,
                baseline_raw=old_raw,
                target_raw=None,
                baseline_sha=baseline_sha_v,
                candidate_sha=candidate_sha_v,
            )
            receipt = _build_file_diff_receipt(
                kind=old_kind,
                observed_at=observed,
                project_id=proj_id,
                repository_id=repo_id,
                baseline_sha=baseline_sha_v,
                candidate_sha=candidate_sha_v,
                changes=changes,
                validation_violations=[],
                policy=kind_policy,
                file_record=record,
            )
        elif status_code == "A":
            if not new_supported:
                continue
            assert new_path and new_kind and new_raw is not None
            kind_policy = _compat_policy_for_kind(validated_policy, new_kind)
            validation_violations = _validate_content(new_kind, new_path, new_raw)
            changes: list[dict] = []
            _add_additive_change(
                changes,
                kind_policy,
                code="CONTRACT_FILE_ADDED",
                flag="allow_additive",
                path=new_path,
                rule="contract-compatibility",
                message=f"{new_kind} contract added: {new_path}",
                evidence=[f"{new_path}@{candidate_sha_v}"],
            )
            record = _file_record(
                path=new_path,
                change="added",
                kind=new_kind,
                baseline_kind=None,
                target_kind=new_kind,
                baseline_path=None,
                target_path=new_path,
                baseline_raw=None,
                target_raw=new_raw,
                baseline_sha=baseline_sha_v,
                candidate_sha=candidate_sha_v,
            )
            receipt = _build_file_diff_receipt(
                kind=new_kind,
                observed_at=observed,
                project_id=proj_id,
                repository_id=repo_id,
                baseline_sha=baseline_sha_v,
                candidate_sha=candidate_sha_v,
                changes=changes,
                validation_violations=validation_violations,
                policy=kind_policy,
                file_record=record,
            )
        elif status_code == "R" and old_path and new_path:
            if old_supported and new_supported and old_kind == new_kind:
                assert old_kind and old_raw is not None and new_raw is not None
                kind_policy = _compat_policy_for_kind(validated_policy, old_kind)
                content_changes, validation_violations, _ = _diff_contract_content(
                    baseline_path=old_path,
                    target_path=new_path,
                    kind=old_kind,
                    baseline_raw=old_raw,
                    target_raw=new_raw,
                    policy=validated_policy,
                    observed_at=observed,
                    project_id=proj_id,
                    repository_id=repo_id,
                    baseline_sha=baseline_sha_v,
                    candidate_sha=candidate_sha_v,
                )
                changes = list(content_changes)
                _add_additive_change(
                    changes,
                    kind_policy,
                    code="CONTRACT_FILE_RENAMED",
                    flag="allow_additive",
                    path=new_path,
                    rule="contract-compatibility",
                    message=f"{old_kind} contract renamed: {old_path} -> {new_path}",
                    evidence=[f"{old_path}@{baseline_sha_v}", f"{new_path}@{candidate_sha_v}"],
                )
                record = _file_record(
                    path=new_path,
                    change="renamed",
                    kind=old_kind,
                    baseline_kind=old_kind,
                    target_kind=new_kind,
                    baseline_path=old_path,
                    target_path=new_path,
                    baseline_raw=old_raw,
                    target_raw=new_raw,
                    baseline_sha=baseline_sha_v,
                    candidate_sha=candidate_sha_v,
                )
                receipt = _build_file_diff_receipt(
                    kind=old_kind,
                    observed_at=observed,
                    project_id=proj_id,
                    repository_id=repo_id,
                    baseline_sha=baseline_sha_v,
                    candidate_sha=candidate_sha_v,
                    changes=changes,
                    validation_violations=validation_violations,
                    policy=kind_policy,
                    file_record=record,
                )
            elif old_supported:
                assert old_path and old_kind
                kind_policy = _compat_policy_for_kind(validated_policy, old_kind)
                changes = [
                    _change(
                        "CONTRACT_TYPE_CHANGED",
                        "BREAKING",
                        new_path or old_path,
                        "contract-compatibility",
                        f"contract type changed: {old_kind} -> {new_kind or 'non-contract'} ({old_path} -> {new_path})",
                        [f"{old_path}@{baseline_sha_v}", f"{new_path}@{candidate_sha_v}"],
                    )
                ]
                record = _file_record(
                    path=new_path or old_path,
                    change="type_changed",
                    kind=old_kind,
                    baseline_kind=old_kind,
                    target_kind=new_kind,
                    baseline_path=old_path,
                    target_path=new_path or None,
                    baseline_raw=old_raw,
                    target_raw=new_raw,
                    baseline_sha=baseline_sha_v,
                    candidate_sha=candidate_sha_v,
                )
                receipt = _build_file_diff_receipt(
                    kind=old_kind,
                    observed_at=observed,
                    project_id=proj_id,
                    repository_id=repo_id,
                    baseline_sha=baseline_sha_v,
                    candidate_sha=candidate_sha_v,
                    changes=changes,
                    validation_violations=[],
                    policy=kind_policy,
                    file_record=record,
                )
            elif new_supported:
                assert new_path and new_kind and new_raw is not None
                kind_policy = _compat_policy_for_kind(validated_policy, new_kind)
                validation_violations = _validate_content(new_kind, new_path, new_raw)
                changes = []
                _add_additive_change(
                    changes,
                    kind_policy,
                    code="CONTRACT_FILE_ADDED",
                    flag="allow_additive",
                    path=new_path,
                    rule="contract-compatibility",
                    message=f"{new_kind} contract added via rename: {new_path}",
                    evidence=[f"{new_path}@{candidate_sha_v}"],
                )
                record = _file_record(
                    path=new_path,
                    change="added",
                    kind=new_kind,
                    baseline_kind=None,
                    target_kind=new_kind,
                    baseline_path=None,
                    target_path=new_path,
                    baseline_raw=None,
                    target_raw=new_raw,
                    baseline_sha=baseline_sha_v,
                    candidate_sha=candidate_sha_v,
                )
                receipt = _build_file_diff_receipt(
                    kind=new_kind,
                    observed_at=observed,
                    project_id=proj_id,
                    repository_id=repo_id,
                    baseline_sha=baseline_sha_v,
                    candidate_sha=candidate_sha_v,
                    changes=changes,
                    validation_violations=validation_violations,
                    policy=kind_policy,
                    file_record=record,
                )
        elif status_code == "C":
            if new_supported:
                assert new_path and new_kind and new_raw is not None
                kind_policy = _compat_policy_for_kind(validated_policy, new_kind)
                validation_violations = _validate_content(new_kind, new_path, new_raw)
                changes = []
                _add_additive_change(
                    changes,
                    kind_policy,
                    code="CONTRACT_FILE_ADDED",
                    flag="allow_additive",
                    path=new_path,
                    rule="contract-compatibility",
                    message=f"{new_kind} contract copied/added: {new_path}",
                    evidence=[f"{new_path}@{candidate_sha_v}"],
                )
                record = _file_record(
                    path=new_path,
                    change="added",
                    kind=new_kind,
                    baseline_kind=None,
                    target_kind=new_kind,
                    baseline_path=None,
                    target_path=new_path,
                    baseline_raw=None,
                    target_raw=new_raw,
                    baseline_sha=baseline_sha_v,
                    candidate_sha=candidate_sha_v,
                )
                receipt = _build_file_diff_receipt(
                    kind=new_kind,
                    observed_at=observed,
                    project_id=proj_id,
                    repository_id=repo_id,
                    baseline_sha=baseline_sha_v,
                    candidate_sha=candidate_sha_v,
                    changes=changes,
                    validation_violations=validation_violations,
                    policy=kind_policy,
                    file_record=record,
                )
        else:
            path = new_path or old_path
            if old_supported and new_supported:
                assert old_path and new_path and old_kind and new_kind and old_raw is not None and new_raw is not None
                if old_kind == new_kind:
                    kind_policy = _compat_policy_for_kind(validated_policy, old_kind)
                    changes, validation_violations, _ = _diff_contract_content(
                        baseline_path=old_path,
                        target_path=new_path,
                        kind=old_kind,
                        baseline_raw=old_raw,
                        target_raw=new_raw,
                        policy=validated_policy,
                        observed_at=observed,
                        project_id=proj_id,
                        repository_id=repo_id,
                        baseline_sha=baseline_sha_v,
                        candidate_sha=candidate_sha_v,
                    )
                    record = _file_record(
                        path=new_path,
                        change="modified",
                        kind=old_kind,
                        baseline_kind=old_kind,
                        target_kind=new_kind,
                        baseline_path=old_path,
                        target_path=new_path,
                        baseline_raw=old_raw,
                        target_raw=new_raw,
                        baseline_sha=baseline_sha_v,
                        candidate_sha=candidate_sha_v,
                    )
                    receipt = _build_file_diff_receipt(
                        kind=old_kind,
                        observed_at=observed,
                        project_id=proj_id,
                        repository_id=repo_id,
                        baseline_sha=baseline_sha_v,
                        candidate_sha=candidate_sha_v,
                        changes=changes,
                        validation_violations=validation_violations,
                        policy=kind_policy,
                        file_record=record,
                    )
                else:
                    kind_policy = _compat_policy_for_kind(validated_policy, old_kind)
                    changes = [
                        _change(
                            "CONTRACT_TYPE_CHANGED",
                            "BREAKING",
                            path,
                            "contract-compatibility",
                            f"contract type changed: {old_kind} -> {new_kind}",
                            [f"{old_path}@{baseline_sha_v}", f"{new_path}@{candidate_sha_v}"],
                        )
                    ]
                    record = _file_record(
                        path=path,
                        change="type_changed",
                        kind=old_kind,
                        baseline_kind=old_kind,
                        target_kind=new_kind,
                        baseline_path=old_path,
                        target_path=new_path,
                        baseline_raw=old_raw,
                        target_raw=new_raw,
                        baseline_sha=baseline_sha_v,
                        candidate_sha=candidate_sha_v,
                    )
                    receipt = _build_file_diff_receipt(
                        kind=old_kind,
                        observed_at=observed,
                        project_id=proj_id,
                        repository_id=repo_id,
                        baseline_sha=baseline_sha_v,
                        candidate_sha=candidate_sha_v,
                        changes=changes,
                        validation_violations=[],
                        policy=kind_policy,
                        file_record=record,
                    )
            elif old_supported and not new_supported:
                assert old_path and old_kind
                kind_policy = _compat_policy_for_kind(validated_policy, old_kind)
                changes = [
                    _change(
                        "CONTRACT_TYPE_CHANGED",
                        "BREAKING",
                        path,
                        "contract-compatibility",
                        f"contract type changed: {old_kind} -> {new_kind or 'non-contract'}",
                        [f"{old_path}@{baseline_sha_v}"],
                    )
                ]
                record = _file_record(
                    path=path,
                    change="type_changed",
                    kind=old_kind,
                    baseline_kind=old_kind,
                    target_kind=new_kind,
                    baseline_path=old_path,
                    target_path=new_path or None,
                    baseline_raw=old_raw,
                    target_raw=new_raw,
                    baseline_sha=baseline_sha_v,
                    candidate_sha=candidate_sha_v,
                )
                receipt = _build_file_diff_receipt(
                    kind=old_kind,
                    observed_at=observed,
                    project_id=proj_id,
                    repository_id=repo_id,
                    baseline_sha=baseline_sha_v,
                    candidate_sha=candidate_sha_v,
                    changes=changes,
                    validation_violations=[],
                    policy=kind_policy,
                    file_record=record,
                )
            elif new_supported:
                assert new_path and new_kind and new_raw is not None
                kind_policy = _compat_policy_for_kind(validated_policy, new_kind)
                validation_violations = _validate_content(new_kind, new_path, new_raw)
                changes = []
                _add_additive_change(
                    changes,
                    kind_policy,
                    code="CONTRACT_FILE_ADDED",
                    flag="allow_additive",
                    path=new_path,
                    rule="contract-compatibility",
                    message=f"{new_kind} contract added: {new_path}",
                    evidence=[f"{new_path}@{candidate_sha_v}"],
                )
                record = _file_record(
                    path=new_path,
                    change="added",
                    kind=new_kind,
                    baseline_kind=None,
                    target_kind=new_kind,
                    baseline_path=None,
                    target_path=new_path,
                    baseline_raw=None,
                    target_raw=new_raw,
                    baseline_sha=baseline_sha_v,
                    candidate_sha=candidate_sha_v,
                )
                receipt = _build_file_diff_receipt(
                    kind=new_kind,
                    observed_at=observed,
                    project_id=proj_id,
                    repository_id=repo_id,
                    baseline_sha=baseline_sha_v,
                    candidate_sha=candidate_sha_v,
                    changes=changes,
                    validation_violations=validation_violations,
                    policy=kind_policy,
                    file_record=record,
                )
        if receipt is not None:
            per_file_receipts.append(receipt)

    ignored_sorted = [
        {"path": path, "change": change, "reason": reason}
        for path, change, reason in sorted(
            {
                (item.get("path", ""), item.get("change", ""), item.get("reason", ""))
                for item in ignored_files
            }
        )
    ]
    kinds = sorted({receipt["diff"]["kind"] for receipt in per_file_receipts})
    if per_file_receipts and len(kinds) == 1:
        kind = kinds[0]
        all_changes: list[dict] = []
        all_violations: list[dict] = []
        all_files: list[dict] = []
        for receipt in per_file_receipts:
            all_changes.extend(receipt["diff"]["changes"])
            all_violations.extend(receipt["violations"])
            all_files.extend(receipt["diff"].get("files", []))
        all_changes_sorted = sorted(all_changes, key=_change_sort_key)
        all_files_sorted = sorted(all_files, key=lambda item: str(item.get("path", "")))
        policy_for_kind = dict(per_file_receipts[0]["diff"]["policy"])
        breaking = any(change.get("classification") == "BREAKING" for change in all_changes_sorted)
        diff_payload = {
            "kind": kind,
            "baseline_sha": baseline_sha_v,
            "target_sha": candidate_sha_v,
            "breaking": breaking,
            "changes": all_changes_sorted,
            "policy": policy_for_kind,
            "files": all_files_sorted,
            "compatibility_kinds": kinds,
            "skipped_files": ignored_sorted,
        }
        return _finalize_receipt(
            operation="diff",
            observed_at=observed,
            project_id=proj_id,
            repository_id=repo_id,
            source_sha=candidate_sha_v,
            baseline_sha=baseline_sha_v,
            violations=all_violations,
            exceptions_report=_empty_exceptions_report(),
            checks=[],
            diff=diff_payload,
            policy=policy_for_kind,
            extra_summary=_diff_summary_extra(all_changes_sorted, len(all_files_sorted), len(ignored_sorted)),
        )

    files = sorted(
        [receipt["diff"]["files"][0] for receipt in per_file_receipts],
        key=lambda item: str(item.get("path", "")),
    )
    all_refs = sorted({ref for record in files for ref in record.get("evidence_refs", [])})
    if not all_refs:
        all_refs = [f"git-diff:{baseline_sha_v}..{candidate_sha_v}"]
    checks: list[dict[str, str]] = []
    if per_file_receipts:
        for receipt in per_file_receipts:
            record = receipt["diff"]["files"][0]
            status = "PASS" if receipt["status"] == "PASS" else "FAIL"
            checks.append(
                {
                    "id": f"contract-diff:{record['path']}",
                    "status": status,
                    "detail": (
                        f"change={record.get('change')}; kind={record.get('kind')}; "
                        f"breaking={str(receipt['diff']['breaking']).lower()}; "
                        f"changes={len(receipt['diff']['changes'])}; violations={len(receipt['violations'])}"
                    ),
                }
            )
        status = "PASS" if all(receipt["status"] == "PASS" for receipt in per_file_receipts) else "FAIL"
    else:
        status = "PASS"
        checks.append(
            {
                "id": "contract-diff",
                "status": "PASS",
                "detail": (
                    "no changed compatible contract files (openapi/asyncapi/event_schema/json_schema) "
                    "between baseline and candidate"
                ),
            }
        )
    return {
        "schema": CI_EVIDENCE_SCHEMA,
        "gate_id": "contract-compatibility",
        "status": status,
        "source_sha": candidate_sha_v,
        "baseline_sha": baseline_sha_v,
        "observed_at_utc": observed,
        "environment": environment,
        "evidence_refs": all_refs,
        "checks": checks,
        "details": {
            "derived_from": "tools.canon_registry.diff",
            "files": files,
            "compatibility_kinds": kinds,
            "policy": validated_policy,
            "skipped_files": ignored_sorted,
            "no_changed_contracts": not per_file_receipts,
            "canon_diff_receipts": per_file_receipts,
        },
    }


# ---------------------------------------------------------------------------
# CLI


def _add_ownership_overlay_args(parser: argparse.ArgumentParser, *, expected: bool = False) -> None:
    group = parser.add_argument_group("ownership overlay")
    group.add_argument(
        "--ownership-overlay",
        metavar="PATH",
        help="Ownership overlay JSON (default: auto-detect governance/canon-ownership.json when present).",
    )
    group.add_argument(
        "--no-ownership-overlay",
        action="store_true",
        help="Disable ownership overlay merge/validation.",
    )
    if expected:
        group.add_argument(
            "--expected-overlay-sha256",
            help="Require the loaded ownership overlay to match this 64-hex sha256.",
        )


def _overlay_arg_from_cli(args: argparse.Namespace, parser: argparse.ArgumentParser) -> Any:
    if args.no_ownership_overlay and args.ownership_overlay:
        parser.error("--ownership-overlay and --no-ownership-overlay are mutually exclusive")
    if args.no_ownership_overlay:
        return False
    return args.ownership_overlay if args.ownership_overlay else "auto"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="canon_registry",
        description=(
            "Read-only Git-native canon/contract discovery, validation, compatibility diff "
            "and verification (AD-02-CONTRACT V4)."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    discover = subparsers.add_parser("discover", help="Discover and index contracts from a Git working tree.")
    discover.add_argument("--repo", type=Path, default=Path("."), help="Git repository/worktree path.")
    discover.add_argument("--project-id", help="Project identifier (default: repository id).")
    discover.add_argument("--repository-id", help="Repository identifier (default: repository directory name).")
    discover.add_argument("--observed-at", help="Fixed UTC timestamp for deterministic output.")
    discover.add_argument("--exclude", action="append", default=[], metavar="PREFIX", help="Additional repo-relative path prefix to exclude.")
    _add_ownership_overlay_args(discover)

    validate = subparsers.add_parser("validate", help="Validate discovered or provided contracts and references.")
    validate.add_argument("--repo", type=Path, default=Path("."), help="Git repository/worktree path.")
    validate.add_argument("--registry", type=Path, help="Existing registry JSON to validate; discovers when omitted.")
    validate.add_argument("--project-id")
    validate.add_argument("--repository-id")
    validate.add_argument("--exceptions", type=Path, help="Exceptions JSON file (list or {exceptions: [...]}).")
    validate.add_argument("--client-manifest", type=Path, action="append", default=[], help="Generated client manifest JSON.")
    validate.add_argument("--baseline-sha", help="Optional baseline 40-hex SHA recorded in the receipt.")
    validate.add_argument("--observed-at", help="Fixed UTC timestamp for deterministic output.")
    _add_ownership_overlay_args(validate, expected=True)

    verify = subparsers.add_parser("verify", help="Verify registry references, path@sha refs and client bindings.")
    verify.add_argument("--repo", type=Path, default=Path("."), help="Git repository/worktree path.")
    verify.add_argument("--registry", type=Path, required=True, help="Registry JSON to verify.")
    verify.add_argument("--exceptions", type=Path, help="Exceptions JSON file.")
    verify.add_argument("--client-manifest", type=Path, action="append", default=[], help="Generated client manifest JSON.")
    verify.add_argument("--baseline-sha", help="Optional baseline 40-hex SHA recorded in the receipt.")
    verify.add_argument("--observed-at", help="Fixed UTC timestamp for deterministic output.")
    _add_ownership_overlay_args(verify, expected=True)

    diff = subparsers.add_parser("diff", help="Compare baseline and target contracts for breaking changes.")
    diff.add_argument("--kind", required=True, choices=("openapi", "event_schema", "json_schema", "asyncapi"))
    diff.add_argument("--baseline", type=Path, required=True, help="Baseline contract file.")
    diff.add_argument("--target", type=Path, required=True, help="Target contract file.")
    diff.add_argument("--policy", type=Path, help="Compatibility policy flags JSON.")
    diff.add_argument("--baseline-sha", help="Explicit baseline 40-hex SHA (default: file blob SHA).")
    diff.add_argument("--target-sha", help="Explicit target 40-hex SHA (default: file blob SHA).")
    diff.add_argument("--project-id", default="UNKNOWN")
    diff.add_argument("--repository-id", default="UNKNOWN")
    diff.add_argument("--observed-at", help="Fixed UTC timestamp for deterministic output.")

    diff_repo = subparsers.add_parser(
        "diff-repo",
        help="Diff compatibility-applicable contracts changed between two explicit Git commits.",
    )
    diff_repo.add_argument("--repo", type=Path, default=Path("."), help="Git repository/worktree path.")
    diff_repo.add_argument("--baseline-sha", required=True, help="Explicit baseline 40-hex commit SHA.")
    diff_repo.add_argument("--candidate-sha", required=True, help="Explicit candidate 40-hex commit SHA.")
    diff_repo.add_argument("--policy", type=Path, help="Compatibility policy flags JSON.")
    diff_repo.add_argument("--project-id", default="UNKNOWN")
    diff_repo.add_argument("--repository-id", default="UNKNOWN")
    diff_repo.add_argument("--environment", default="ci")
    diff_repo.add_argument("--observed-at", help="Fixed UTC timestamp for deterministic output.")
    diff_repo.add_argument("--output", type=Path, help="Write the receipt/evidence JSON to this path.")
    return parser


def _collect_client_manifests(paths: Sequence[Path]) -> list[Any] | None:
    if not paths:
        return None
    result: list[Any] = []
    for path in paths:
        data = load_client_manifests_file(path)
        if isinstance(data, list):
            result.extend(data)
        elif isinstance(data, dict) and isinstance(data.get("clients"), list):
            result.extend(data["clients"])
        else:
            result.append(data)
    return result


def _registry_file_sha(path: str | None) -> str | None:
    if not path:
        return None
    candidate = Path(path)
    try:
        return sha256_file(candidate)
    except OSError:
        return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "discover":
            payload = discover_repository(
                args.repo,
                project_id=args.project_id,
                repository_id=args.repository_id,
                observed_at=args.observed_at,
                extra_excludes=args.exclude,
                ownership_overlay=_overlay_arg_from_cli(args, parser),
            )
            print(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False))
            return 0
        if args.command == "validate":
            registry = None
            registry_path = None
            registry_sha = None
            if args.registry is not None:
                registry = load_registry_file(args.registry)
                registry_path = str(args.registry)
                registry_sha = _registry_file_sha(str(args.registry))
            exceptions = load_exceptions_file(args.exceptions) if args.exceptions else None
            manifests = _collect_client_manifests(args.client_manifest)
            receipt = validate_repository(
                args.repo,
                project_id=args.project_id,
                repository_id=args.repository_id,
                registry=registry,
                exceptions=exceptions,
                client_manifests=manifests,
                observed_at=args.observed_at,
                baseline_sha=args.baseline_sha,
                registry_path=registry_path,
                registry_sha256=registry_sha,
                ownership_overlay=_overlay_arg_from_cli(args, parser),
                expected_ownership_overlay_sha256=args.expected_overlay_sha256,
            )
            print(json.dumps(receipt, indent=2, sort_keys=True, ensure_ascii=False))
            return receipt_exit_code(receipt)
        if args.command == "verify":
            registry = load_registry_file(args.registry)
            exceptions = load_exceptions_file(args.exceptions) if args.exceptions else None
            manifests = _collect_client_manifests(args.client_manifest)
            receipt = verify_repository(
                args.repo,
                registry,
                exceptions=exceptions,
                client_manifests=manifests,
                observed_at=args.observed_at,
                baseline_sha=args.baseline_sha,
                registry_path=str(args.registry),
                registry_sha256=_registry_file_sha(str(args.registry)),
                ownership_overlay=_overlay_arg_from_cli(args, parser),
                expected_ownership_overlay_sha256=args.expected_overlay_sha256,
            )
            print(json.dumps(receipt, indent=2, sort_keys=True, ensure_ascii=False))
            return receipt_exit_code(receipt)
        if args.command == "diff":
            policy = load_json_file(args.policy, label="policy file") if args.policy else None
            baseline_doc, baseline_bytes = _load_document_file_for_diff(args.baseline, args.kind)
            target_doc, target_bytes = _load_document_file_for_diff(args.target, args.kind)
            baseline_sha = args.baseline_sha or git_blob_sha(baseline_bytes)
            target_sha = args.target_sha or git_blob_sha(target_bytes)
            if args.kind == "openapi":
                receipt = diff_openapi(
                    baseline_doc,
                    target_doc,
                    policy=policy,
                    baseline_sha=baseline_sha,
                    target_sha=target_sha,
                    project_id=args.project_id,
                    repository_id=args.repository_id,
                    observed_at=args.observed_at,
                )
            else:
                receipt = diff_event_schemas(
                    baseline_doc,
                    target_doc,
                    policy=policy,
                    baseline_sha=baseline_sha,
                    target_sha=target_sha,
                    project_id=args.project_id,
                    repository_id=args.repository_id,
                    observed_at=args.observed_at,
                    kind=args.kind,
                )
            print(json.dumps(receipt, indent=2, sort_keys=True, ensure_ascii=False))
            return receipt_exit_code(receipt)
        if args.command == "diff-repo":
            policy = load_json_file(args.policy, label="policy file") if args.policy else None
            artifact = diff_repository(
                args.repo,
                baseline_sha=args.baseline_sha,
                candidate_sha=args.candidate_sha,
                project_id=args.project_id,
                repository_id=args.repository_id,
                observed_at=args.observed_at,
                policy=policy,
                environment=args.environment,
            )
            rendered = json.dumps(artifact, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
            if args.output is not None:
                try:
                    args.output.parent.mkdir(parents=True, exist_ok=True)
                    args.output.write_text(rendered, encoding="utf-8")
                except OSError as exc:
                    raise UsageError(f"cannot write output {args.output}: {exc}") from exc
            else:
                print(rendered, end="")
            if artifact.get("schema") == RECEIPT_SCHEMA:
                return receipt_exit_code(artifact)
            return 0 if artifact.get("status") == "PASS" else 1
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except CanonRegistryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
