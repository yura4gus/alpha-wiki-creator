#!/usr/bin/env python3
"""AD-02-STD: unified engineering standard, project bootstrap and adoption.

Stdlib-only Python 3.15 library and CLI implementing the AlphaDev
``alphadev.engineering-profile/1`` profile (candidate ``alphadev.yaml``)
contract defined in ``contracts/engineering-profile.schema.json``.

Capabilities
------------
* ``init``: create the managed engineering-standard artifacts in a fresh
  project directory (deterministic, idempotent, no overwrite).
* ``adopt``: inspect existing manifests first, emit a delta/UNKNOWN plan and,
  only with explicit ``--write``, create missing managed artifacts. Existing
  files are never overwritten or deleted; dirty/tracked files are preserved.
* ``validate``: validate ``alphadev.yaml`` against its schema constraints and
  cross-check architecture, canon, database, coverage, test-plan, CI gate and
  role references. Emits a deterministic receipt bound to exact Git HEAD SHA
  (or ``UNKNOWN``).
* ``render-context``: emit the canonical-aware context payload for Agent
  Factory/agents: profile ref/hash, canon refs/hashes, required gates and
  roles. No repository dump, no file contents, no secrets.

Exit codes: 0 = PASS/OK/UNCHANGED/DRY_RUN, 1 = FAIL/CONFLICT, 2 = usage or
precondition error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

from .role_standard import (
    model_registry,
    model_registry_text,
    role_standard,
    validate_model_registry,
    validate_role_standard,
)

SCHEMA_VERSION = "alphadev.engineering-profile/1"
MANIFEST_SCHEMA = "alphadev.project-standard-manifest/1"
VALIDATION_SCHEMA = "alphadev.project-standard-validation/1"
ADOPTION_SCHEMA = "alphadev.project-standard-adoption-plan/1"
INIT_SCHEMA = "alphadev.project-standard-init/1"
CONTEXT_SCHEMA = "alphadev.project-context/1"
CI_GATES_SCHEMA = "alphadev.ci-gates/1"
TEST_PLAN_SCHEMA = "alphadev.test-plan/1"
ROLES_SCHEMA = "alphadev.roles/1"
MODEL_REGISTRY_REL = "agents/model-registry.json"

STANDARD_ID = "AD-02-STD"
STANDARD_NAME = "AlphaDev Unified Engineering Standard"
STANDARD_VERSION = "1.0.0"
TOOL_NAME = "project_standard"
TOOL_VERSION = "1.0.0"

PROFILES = ("backend-hexagonal", "frontend", "documentation", "utility", "public-web")
ARCHITECTURE_PROFILES = ("backend-hexagonal", "frontend", "documentation", "utility")
ARCHITECTURE_PROFILE_MAP = {
    "backend-hexagonal": "backend-hexagonal",
    "frontend": "frontend",
    "documentation": "documentation",
    "utility": "utility",
    "public-web": "frontend",
}
DATABASE_PROFILES = ("generic-postgres", "financial-postgres", "none")
ROLE_IDS = (
    "product",
    "engineering",
    "database",
    "architecture",
    "devops",
    "security",
    "qa",
    "ai-knowledge",
    "growth-seo",
)
ROLE_TITLES = {
    "product": "Product",
    "engineering": "Engineering",
    "database": "Database",
    "architecture": "Architecture",
    "devops": "DevOps",
    "security": "Security",
    "qa": "QA",
    "ai-knowledge": "AI/Knowledge",
    "growth-seo": "Growth/SEO",
}
LIFECYCLE_STATES = (
    "BACKLOG",
    "READY",
    "IN_PROGRESS",
    "IN_REVIEW",
    "VERIFIED",
    "ACCEPTED",
    "BLOCKED",
)
VERIFICATION_STATES = (
    "NOT_RUN",
    "LOCAL_PASS",
    "CI_PASS",
    "STAGE_PASS",
    "PRODUCTION_PASS",
    "UNKNOWN",
    "STALE",
)
VALIDATORS = (
    "tools.architecture_governance",
    "tools.canon_registry",
    "tools.database_governance",
    "tools.coverage_governance",
    "tools.module_architecture",
    "tools.release_bom",
)
MANAGED_MANIFEST = ".alphadev/manifest.json"
DEFAULT_LINE_MINIMUM = 80
DEFAULT_BRANCH_MINIMUM = 75
DEFAULT_CHANGED_LINES_MINIMUM = 90
DEFAULT_CRITICAL_LINE_MINIMUM = 90
DEFAULT_CRITICAL_BRANCH_MINIMUM = 85
DEFAULT_CRITICAL_CHANGED_LINES_MINIMUM = 95
COVERAGE_REPORT_FORMATS = ("coverage.py-json", "cobertura-xml", "lcov")
REQUIRED_METRICS = ("line", "branch", "changed_lines")
CI_FLOW = (
    "validate",
    "test",
    "build",
    "verify",
    "deploy-manual-protected",
    "receipt",
)

SCHEMA_KEYS = (
    "schema_version",
    "kind",
    "standard",
    "bootstrap",
    "project",
    "authority",
    "architecture",
    "canon_bindings",
    "contracts",
    "database",
    "quality",
    "testing",
    "coverage",
    "security",
    "ci",
    "acceptance",
    "roles",
)

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,39}$")
_SEMVER_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_SECRET_PATTERNS = (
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

_EXCLUDED_SCAN_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".worktrees",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".cache",
        "dist",
        "build",
        "coverage",
        "htmlcov",
        ".next",
        "target",
    }
)
_SCAN_MANIFEST_NAMES = frozenset(
    {
        "AGENTS.md",
        "CLAUDE.md",
        "pyproject.toml",
        "package.json",
        "Dockerfile",
        ".gitlab-ci.yml",
    }
)
_ROOT_MANIFEST_PATHS = (
    "AGENTS.md",
    "CLAUDE.md",
    "README.md",
    "pyproject.toml",
    "package.json",
    "uv.lock",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    ".gitlab-ci.yml",
    ".github/workflows",
    ".alpha-wiki/config.yaml",
    "Dockerfile",
    "Makefile",
    "architecture/profile.json",
    "architecture/module-boundaries.json",
    "architecture/dependency-baseline.json",
    "release-bom.json",
    "database/migrations",
    "contracts",
    "tests",
    "quality",
    "ci",
)


class ProjectStandardError(Exception):
    """Base error for invalid profiles, targets or operations."""


class ProfileError(ProjectStandardError):
    """Profile parsing or validation error."""


class YamlSubsetError(ProfileError):
    """Profile YAML could not be parsed by the stdlib YAML subset parser."""


# ---------------------------------------------------------------------------
# Stdlib YAML subset parser/emitter (maps, sequences, scalars, flow [] {})
# ---------------------------------------------------------------------------


def _strip_yaml_comment(line: str) -> str:
    quote: str | None = None
    escape = False
    for index, char in enumerate(line):
        if quote == '"':
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                quote = None
            continue
        if quote == "'":
            if char == "'":
                quote = None
            continue
        if char in {'"', "'"}:
            quote = char
            continue
        if char == "#" and (index == 0 or line[index - 1].isspace()):
            return line[:index]
    return line


def _find_yaml_colon(text: str, lineno: int) -> int:
    quote: str | None = None
    escape = False
    depth = 0
    for index, char in enumerate(text):
        if quote == '"':
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                quote = None
            continue
        if quote == "'":
            if char == "'":
                quote = None
            continue
        if char in {'"', "'"}:
            quote = char
            continue
        if char in "[{":
            depth += 1
            continue
        if char in "]}":
            depth = max(0, depth - 1)
            continue
        if char == ":" and depth == 0:
            if index + 1 == len(text) or text[index + 1].isspace():
                return index
    raise YamlSubsetError(f"line {lineno}: expected 'key: value' mapping entry")


def _looks_like_yaml_key_line(text: str) -> bool:
    if not text or text == "-" or text.startswith("- "):
        return False
    try:
        _find_yaml_colon(text, 0)
        return True
    except YamlSubsetError:
        return False


def _split_flow_items(text: str) -> list[str]:
    items: list[str] = []
    quote: str | None = None
    escape = False
    depth = 0
    start = 0
    for index, char in enumerate(text):
        if quote == '"':
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                quote = None
            continue
        if quote == "'":
            if char == "'":
                quote = None
            continue
        if char in {'"', "'"}:
            quote = char
            continue
        if char in "[{":
            depth += 1
            continue
        if char in "]}":
            depth -= 1
            continue
        if char == "," and depth == 0:
            items.append(text[start:index].strip())
            start = index + 1
    tail = text[start:].strip()
    if tail:
        items.append(tail)
    return items


def _parse_yaml_scalar(text: str, lineno: int) -> Any:
    value = text.strip()
    if not value:
        return None
    if value[0] in "|>":
        raise YamlSubsetError(
            f"line {lineno}: block scalars are not supported by the stdlib YAML subset"
        )
    if value.startswith('"'):
        try:
            return json.loads(value)
        except json.JSONDecodeError as exc:
            raise YamlSubsetError(f"line {lineno}: invalid quoted string: {exc.msg}") from exc
    if value.startswith("'"):
        if not value.endswith("'") or len(value) < 2:
            raise YamlSubsetError(f"line {lineno}: unterminated single-quoted string")
        return value[1:-1].replace("''", "'")
    if value.startswith("["):
        if not value.endswith("]"):
            raise YamlSubsetError(f"line {lineno}: unterminated flow list")
        inner = value[1:-1].strip()
        if not inner:
            return []
        return [_parse_yaml_scalar(item, lineno) for item in _split_flow_items(inner)]
    if value.startswith("{"):
        if not value.endswith("}"):
            raise YamlSubsetError(f"line {lineno}: unterminated flow mapping")
        inner = value[1:-1].strip()
        if not inner:
            return {}
        result: dict[str, Any] = {}
        for item in _split_flow_items(inner):
            colon = _find_yaml_colon(item, lineno)
            key = item[:colon].strip()
            parsed_key = _parse_yaml_scalar(key, lineno) if key[:1] in {'"', "'"} else key
            if not isinstance(parsed_key, str) or not parsed_key:
                raise YamlSubsetError(f"line {lineno}: flow mapping key must be a string")
            result[parsed_key] = _parse_yaml_scalar(item[colon + 1 :], lineno)
        return result
    lowered = value.lower()
    if lowered in {"null", "~"}:
        return None
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if re.fullmatch(r"-?(?:0|[1-9][0-9]*)", value):
        return int(value)
    if re.fullmatch(r"-?(?:0|[1-9][0-9]*)\.[0-9]+", value):
        return float(value)
    if value[0] in "&*!@`":
        raise YamlSubsetError(
            f"line {lineno}: YAML tags/anchors/aliases are not supported by the stdlib subset"
        )
    return value


def _parse_yaml_sequence(lines: list[tuple[int, int, str]], idx: int, indent: int) -> tuple[list[Any], int]:
    items: list[Any] = []
    while idx < len(lines):
        lineno, line_indent, content = lines[idx]
        if line_indent < indent:
            break
        if line_indent > indent:
            raise YamlSubsetError(f"line {lineno}: unexpected indentation in sequence")
        if not (content == "-" or content.startswith("- ")):
            break
        rest = content[1:].strip()
        index = idx + 1
        if not rest:
            if index < len(lines) and lines[index][1] > indent:
                item, index = _parse_yaml_block(lines, index, lines[index][1])
            else:
                item = None
            items.append(item)
            idx = index
            continue
        if _looks_like_yaml_key_line(rest):
            map_indent = indent + 2
            item: dict[str, Any] = {}
            key, value = _split_yaml_key_value(rest, lineno)
            if value:
                item[key] = _parse_yaml_scalar(value, lineno)
            elif index < len(lines) and lines[index][1] > map_indent:
                nested, index = _parse_yaml_block(lines, index, lines[index][1])
                item[key] = nested
            else:
                item[key] = None
            while index < len(lines):
                next_lineno, next_indent, next_content = lines[index]
                if next_indent < map_indent:
                    break
                if next_indent > map_indent:
                    raise YamlSubsetError(f"line {next_lineno}: unexpected indentation in sequence mapping")
                if next_content == "-" or next_content.startswith("- "):
                    break
                if not _looks_like_yaml_key_line(next_content):
                    raise YamlSubsetError(
                        f"line {next_lineno}: expected mapping entry in sequence item"
                    )
                next_key, next_value = _split_yaml_key_value(next_content, next_lineno)
                index += 1
                if next_value:
                    item[next_key] = _parse_yaml_scalar(next_value, next_lineno)
                elif index < len(lines) and lines[index][1] > map_indent:
                    nested, index = _parse_yaml_block(lines, index, lines[index][1])
                    item[next_key] = nested
                else:
                    item[next_key] = None
            items.append(item)
            idx = index
            continue
        items.append(_parse_yaml_scalar(rest, lineno))
        idx = index
    return items, idx


def _split_yaml_key_value(text: str, lineno: int) -> tuple[str, str]:
    colon = _find_yaml_colon(text, lineno)
    raw_key = text[:colon].strip()
    if not raw_key:
        raise YamlSubsetError(f"line {lineno}: empty mapping key")
    key = _parse_yaml_scalar(raw_key, lineno) if raw_key[:1] in {'"', "'"} else raw_key
    if not isinstance(key, str) or not key:
        raise YamlSubsetError(f"line {lineno}: mapping keys must be non-empty strings")
    return key, text[colon + 1 :].strip()


def _parse_yaml_mapping(lines: list[tuple[int, int, str]], idx: int, indent: int) -> tuple[dict[str, Any], int]:
    mapping: dict[str, Any] = {}
    while idx < len(lines):
        lineno, line_indent, content = lines[idx]
        if line_indent < indent:
            break
        if line_indent > indent:
            raise YamlSubsetError(f"line {lineno}: unexpected indentation in mapping")
        if content == "-" or content.startswith("- "):
            break
        if not _looks_like_yaml_key_line(content):
            raise YamlSubsetError(f"line {lineno}: expected 'key: value' mapping entry")
        key, value = _split_yaml_key_value(content, lineno)
        if key in mapping:
            raise YamlSubsetError(f"line {lineno}: duplicate mapping key {key!r}")
        idx += 1
        if value:
            mapping[key] = _parse_yaml_scalar(value, lineno)
        elif idx < len(lines) and lines[idx][1] > indent:
            nested, idx = _parse_yaml_block(lines, idx, lines[idx][1])
            mapping[key] = nested
        else:
            mapping[key] = None
    return mapping, idx


def _parse_yaml_block(lines: list[tuple[int, int, str]], idx: int, indent: int) -> tuple[Any, int]:
    content = lines[idx][2]
    if content == "-" or content.startswith("- "):
        return _parse_yaml_sequence(lines, idx, indent)
    if _looks_like_yaml_key_line(content):
        return _parse_yaml_mapping(lines, idx, indent)
    lineno = lines[idx][0]
    raise YamlSubsetError(f"line {lineno}: expected mapping or sequence block")


def parse_yaml_document(text: str) -> Any:
    """Parse the safe YAML subset used by alphadev.yaml (or JSON content)."""
    if not isinstance(text, str):
        raise YamlSubsetError("profile text must be a string")
    stripped = text.strip()
    if not stripped:
        raise YamlSubsetError("profile is empty")
    if stripped[0] in "{[":
        try:
            return json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise YamlSubsetError(f"invalid JSON-compatible YAML: {exc.msg}") from exc
    lines: list[tuple[int, int, str]] = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        if "\t" in raw[: len(raw) - len(raw.lstrip(" \t"))]:
            raise YamlSubsetError(f"line {lineno}: tabs are not allowed for indentation")
        cleaned = _strip_yaml_comment(raw).rstrip()
        if not cleaned.strip() or cleaned.strip() in {"---", "..."}:
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        lines.append((lineno, indent, cleaned[indent:]))
    if not lines:
        raise YamlSubsetError("profile contains no YAML content")
    value, idx = _parse_yaml_block(lines, 0, lines[0][1])
    if idx != len(lines):
        lineno = lines[idx][0]
        raise YamlSubsetError(f"line {lineno}: unexpected trailing content")
    return value


_YAML_PLAIN_RE = re.compile(r"^[A-Za-z0-9_./@+-][A-Za-z0-9 _./@:+-]*$")
_YAML_SPECIAL_WORDS = frozenset({"true", "false", "null", "~", "yes", "no", "on", "off"})


def _yaml_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return repr(value)
    if isinstance(value, str):
        if (
            value
            and _YAML_PLAIN_RE.match(value)
            and value.strip() == value
            and value.lower() not in _YAML_SPECIAL_WORDS
            and ": " not in value
            and " #" not in value
            and not value.startswith(("-", "?", ":", "!", "&", "*", "#", "{", "[", "]", ",", "|", ">", "@", "`"))
            and not re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", value)
        ):
            return value
        return json.dumps(value, ensure_ascii=False)
    raise ProjectStandardError(f"cannot serialize value of type {type(value).__name__} to YAML")


def _yaml_key(key: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_-]+", key):
        return key
    return json.dumps(key, ensure_ascii=False)


def _emit_yaml_mapping_entries(mapping: Mapping[str, Any], indent: int) -> list[str]:
    lines: list[str] = []
    spaces = " " * indent
    for key, value in mapping.items():
        rendered_key = _yaml_key(str(key))
        if isinstance(value, Mapping):
            if not value:
                lines.append(f"{spaces}{rendered_key}: {{}}")
            else:
                lines.append(f"{spaces}{rendered_key}:")
                lines.extend(_emit_yaml_mapping_entries(value, indent + 2))
        elif isinstance(value, list):
            if not value:
                lines.append(f"{spaces}{rendered_key}: []")
            else:
                lines.append(f"{spaces}{rendered_key}:")
                lines.extend(_emit_yaml_list(value, indent + 2))
        else:
            lines.append(f"{spaces}{rendered_key}: {_yaml_scalar(value)}")
    return lines


def _emit_yaml_list(items: Sequence[Any], indent: int) -> list[str]:
    lines: list[str] = []
    spaces = " " * indent
    for item in items:
        if isinstance(item, Mapping):
            if not item:
                lines.append(f"{spaces}- {{}}")
                continue
            for index, (key, value) in enumerate(item.items()):
                prefix = f"{spaces}- " if index == 0 else " " * (indent + 2)
                rendered_key = _yaml_key(str(key))
                if isinstance(value, Mapping):
                    if not value:
                        lines.append(f"{prefix}{rendered_key}: {{}}")
                    else:
                        lines.append(f"{prefix}{rendered_key}:")
                        lines.extend(_emit_yaml_mapping_entries(value, indent + 4))
                elif isinstance(value, list):
                    if not value:
                        lines.append(f"{prefix}{rendered_key}: []")
                    else:
                        lines.append(f"{prefix}{rendered_key}:")
                        lines.extend(_emit_yaml_list(value, indent + 4))
                else:
                    lines.append(f"{prefix}{rendered_key}: {_yaml_scalar(value)}")
        elif isinstance(item, list):
            if not item:
                lines.append(f"{spaces}- []")
            else:
                lines.append(f"{spaces}-")
                lines.extend(_emit_yaml_list(item, indent + 2))
        else:
            lines.append(f"{spaces}- {_yaml_scalar(item)}")
    return lines


def dump_yaml_document(value: Any) -> str:
    """Serialize a mapping to deterministic block-style YAML."""
    if not isinstance(value, Mapping):
        raise ProjectStandardError("YAML document root must be a mapping")
    return "\n".join(_emit_yaml_mapping_entries(value, 0)) + "\n"


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return _sha256_bytes(text.encode("utf-8"))


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _json_text(obj: Any) -> str:
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _safe_text(value: Any, field: str, *, max_length: int = 2000) -> str:
    if not isinstance(value, str):
        raise ProfileError(f"{field} must be a string")
    if not value or not value.strip():
        raise ProfileError(f"{field} must be non-empty")
    if len(value) > max_length:
        raise ProfileError(f"{field} exceeds {max_length} characters")
    if _CONTROL_RE.search(value):
        raise ProfileError(f"{field} contains control characters")
    if _looks_secret(value):
        raise ProfileError(f"{field} contains secret-like material")
    return value


def _safe_relpath(value: Any, field: str, *, allow_root: bool = False) -> str:
    if not isinstance(value, str):
        raise ProfileError(f"{field} must be a string")
    if not value:
        raise ProfileError(f"{field} must be non-empty")
    if len(value) > 400:
        raise ProfileError(f"{field} exceeds 400 characters")
    if _CONTROL_RE.search(value):
        raise ProfileError(f"{field} contains control characters")
    if value == ".":
        if allow_root:
            return value
        raise ProfileError(f"{field} must not be the repository root '.'")
    if value.startswith(("/", "~", "\\")) or _DRIVE_RE.match(value):
        raise ProfileError(f"{field} must be repository-relative, not absolute")
    if "\\" in value or "//" in value or value.endswith("/"):
        raise ProfileError(f"{field} must use normalized POSIX separators without trailing slash")
    parts = value.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ProfileError(f"{field} contains an empty, current or parent path segment")
    if _looks_secret(value):
        raise ProfileError(f"{field} contains secret-like material")
    return value


def _looks_secret(text: str) -> bool:
    return any(pattern.search(text) for pattern in _SECRET_PATTERNS)


def _slugify(value: str) -> str:
    text = re.sub(r"[^a-z0-9._-]+", "-", value.lower()).strip("-._")
    text = text[:63] or "project"
    if not text[0].isalnum():
        text = "project-" + text
    return text[:63]


def _validate_slug(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _SLUG_RE.fullmatch(value):
        raise ProfileError(f"{field} must match ^[a-z0-9][a-z0-9._-]{{0,62}}$")
    if _looks_secret(value):
        raise ProfileError(f"{field} contains secret-like material")
    return value


def _validate_version(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _VERSION_RE.fullmatch(value):
        raise ProfileError(f"{field} must be a short version token")
    return value


def _run_git(target: Path, *args: str, timeout: float = 10.0) -> subprocess.CompletedProcess[str] | None:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"}
    try:
        return subprocess.run(
            ["git", "--no-optional-locks", "-C", str(target), *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def repository_state(target: Path) -> dict[str, Any]:
    """Read-only Git state bound to an exact HEAD SHA or explicit UNKNOWN."""
    result = _run_git(target, "rev-parse", "HEAD")
    if result is None or result.returncode != 0:
        return {
            "git_available": False,
            "commit_sha": "UNKNOWN",
            "branch": "UNKNOWN",
            "dirty": None,
            "modified_count": None,
            "untracked_count": None,
            "dirty_paths": [],
            "dirty_paths_truncated": False,
            "source_state": "UNKNOWN",
        }
    sha = result.stdout.strip()
    if not _SHA40_RE.fullmatch(sha):
        sha = "UNKNOWN"
    branch_result = _run_git(target, "rev-parse", "--abbrev-ref", "HEAD")
    branch = branch_result.stdout.strip() if branch_result and branch_result.returncode == 0 else "UNKNOWN"
    branch = "".join(ch if ch >= " " and ch != "\x7f" else " " for ch in branch)[:200] or "UNKNOWN"
    status = _run_git(target, "status", "--porcelain=v1", "-z")
    if status is None or status.returncode != 0:
        return {
            "git_available": True,
            "commit_sha": sha,
            "branch": branch,
            "dirty": None,
            "modified_count": None,
            "untracked_count": None,
            "dirty_paths": [],
            "dirty_paths_truncated": False,
            "source_state": "UNKNOWN",
        }
    entries = status.stdout.split("\0")
    modified: list[str] = []
    untracked: list[str] = []
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        code = entry[:2]
        path = entry[3:]
        if code[0] in {"R", "C"} or code[1] in {"R", "C"}:
            if index < len(entries):
                index += 1
        clean_path = "".join(ch if ch >= " " and ch != "\x7f" else " " for ch in path)[:300]
        if code == "??":
            untracked.append(clean_path)
        else:
            modified.append(clean_path)
    all_paths = sorted(modified + untracked)
    truncated = len(all_paths) > 100
    return {
        "git_available": True,
        "commit_sha": sha,
        "branch": branch,
        "dirty": bool(all_paths),
        "modified_count": len(modified),
        "untracked_count": len(untracked),
        "dirty_paths": all_paths[:100],
        "dirty_paths_truncated": truncated,
        "source_state": "DIRTY" if all_paths else "CLEAN",
    }


def _safe_finding(code: str, path: str, message: str, *, severity: str = "ERROR") -> dict[str, str]:
    return {"code": code, "severity": severity, "path": path, "message": message}


# ---------------------------------------------------------------------------
# Role, canon and artifact definitions
# ---------------------------------------------------------------------------


_ROLE_DEFS: tuple[dict[str, Any], ...] = (
    {
        "id": "product",
        "title": "Product",
        "focus": "Scope, user value, prioritization and acceptance criteria.",
        "responsibilities": [
            "Define problem, value and non-goals; keep scope bounded.",
            "Freeze acceptance criteria in X-Plan before execution.",
            "Accept delivered outcomes only with exact-SHA evidence; merge or CI PASS is not acceptance.",
        ],
        "outputs": ["X-Plan task/acceptance criteria", "product acceptance evidence"],
        "gates": ["acceptance criteria frozen in X-Plan", "evidence refs bound to exact SHA"],
    },
    {
        "id": "engineering",
        "title": "Engineering",
        "focus": "Scoped implementation, architecture conformance and tests.",
        "responsibilities": [
            "Implement inside owned paths using the approved architecture profile and SOLID canon.",
            "Keep domain independent of adapters/infrastructure and depend on ports.",
            "Run required tests and report exact commands, failures, gaps and terminal status honestly.",
        ],
        "outputs": ["scoped diff/commit", "tests and command evidence"],
        "gates": ["architecture gate", "required tests", "current coverage evidence"],
    },
    {
        "id": "database",
        "title": "Database",
        "focus": "Domain model, ERD, SQL migrations, ownership and database governance.",
        "responsibilities": [
            "Define domain model, invariants, ERD and SQL design before dependent implementation.",
            "Own module schema/migrations/roles and enforce migration ordering, transaction boundaries and least privilege.",
            "Require explicit approval for destructive changes; never claim live verification without evidence.",
        ],
        "outputs": ["database design docs", "reviewed migrations", "database governance receipt"],
        "gates": ["database_governance validate", "destructive-change approval when applicable"],
    },
    {
        "id": "architecture",
        "title": "Architecture",
        "focus": "Bounded contexts, layer boundaries, dependency direction and exceptions.",
        "responsibilities": [
            "Maintain architecture/profile.json and boundaries documentation.",
            "Review layer/boundary changes, cycle policy and scoped time-bounded exceptions.",
            "Use executable architecture validation and baseline ratchets; never fabricate SOLID percentages.",
        ],
        "outputs": ["architecture profile", "boundary decision records"],
        "gates": ["architecture_governance validate", "module_architecture check when configured"],
    },
    {
        "id": "devops",
        "title": "DevOps",
        "focus": "GitLab-first CI, gates, reproducible artifacts and safe deployment routes.",
        "responsibilities": [
            "Configure Validate -> Test -> Build -> Verify -> manual protected Deploy -> Receipt.",
            "Keep one build artifact per exact SHA; reuse existing runners/routes; no duplicate deploy routes.",
            "Preserve security/architecture/coverage gates and never claim local PASS as production PASS.",
        ],
        "outputs": ["CI gate configuration", "exact-SHA build/receipt references"],
        "gates": ["CI governance gates", "secret scan", "release BOM validation when applicable"],
    },
    {
        "id": "security",
        "title": "Security",
        "focus": "Secrets, least privilege, fail-closed scanning and provider boundaries.",
        "responsibilities": [
            "Keep secrets out of repository, logs, evidence and argv; require secret scanning.",
            "Declare provider calls and link provider canon; apply least-privilege grants and safe diagnostics.",
            "Review security-sensitive changes and failure modes without live destructive probes.",
        ],
        "outputs": ["security policy declaration", "sanitized scan/security evidence"],
        "gates": ["secret scan required", "security review for critical changes"],
    },
    {
        "id": "qa",
        "title": "QA",
        "focus": "Independent verification, coverage evidence and acceptance separation.",
        "responsibilities": [
            "Verify behavior with deterministic tests and native coverage reports bound to exact SHA.",
            "Keep UNKNOWN/NOT_RUN honest; do not infer coverage from passing tests or weaken tests.",
            "Provide independent acceptance evidence distinct from agent completion, CI PASS or merge.",
        ],
        "outputs": ["test/coverage receipts", "independent acceptance verdict and gaps"],
        "gates": ["coverage_governance receipt", "independent review/acceptance"],
    },
    {
        "id": "ai-knowledge",
        "title": "AI/Knowledge",
        "focus": "Project context, Alpha-Wiki memory, provenance and handoff continuity.",
        "responsibilities": [
            "Maintain versioned project context and provenance; cite canonical sources with exact revisions.",
            "Use render-context payloads instead of wholesale repository dumps; reject stale context until reconciled.",
            "Record decisions, known errors and handoffs for multi-session continuity.",
        ],
        "outputs": ["context snapshot refs", "wiki/decision updates", "handoff records"],
        "gates": ["canon/contract validation", "context freshness and provenance"],
    },
    {
        "id": "growth-seo",
        "title": "Growth/SEO",
        "mandatory_for_profiles": ["public-web"],
        "focus": "Discoverability, metadata, structured data, performance and public-web growth quality.",
        "responsibilities": [
            "Define SEO requirements: titles/descriptions, canonical URLs, Open Graph, sitemap and robots policy.",
            "Verify semantic markup, structured data, accessibility, performance budgets and indexability.",
            "Mandatory for public-web profile projects; provide SEO check evidence before release acceptance.",
        ],
        "outputs": ["SEO checklist and metadata spec", "SEO/performance validation evidence"],
        "gates": ["public-web SEO check", "accessibility/performance verification"],
    },
)


def _role_entry_for_profile(definition: Mapping[str, Any], profile: str) -> dict[str, Any]:
    role_id = str(definition["id"])
    if role_id == "growth-seo":
        mandatory = ["public-web"]
        required = profile == "public-web"
    else:
        mandatory = list(PROFILES)
        required = True
    return {
        "id": role_id,
        "title": str(definition["title"]),
        "responsibility": str(definition["focus"]),
        "required": required,
        "mandatory_for_profiles": mandatory,
        "profile_ref": f"agents/roles.json#{role_id}",
    }


def _build_roles_profile(definition: Mapping[str, Any]) -> dict[str, Any]:
    return dict(definition)


def _required_commands(profile: str) -> list[dict[str, Any]]:
    if profile in {"frontend", "public-web"}:
        commands = [
            {"id": "unit-tests", "command": "npm test -- --run", "required": True},
            {"id": "typecheck", "command": "npm run typecheck", "required": True},
            {"id": "contracts-check", "command": "python3 -m tools.canon_registry validate --repo .", "required": True},
        ]
        if profile == "public-web":
            commands.append({"id": "seo-check", "command": "npm run seo:check", "required": True})
        return commands
    return [
        {"id": "unit-tests", "command": "python3 -m unittest discover -s tests -q", "required": True},
        {"id": "contracts-check", "command": "python3 -m tools.canon_registry validate --repo .", "required": True},
    ]


def _architecture_profile_document(profile: str, project_id: str, repository_id: str) -> dict[str, Any]:
    architecture_profile = ARCHITECTURE_PROFILE_MAP[profile]
    default_excludes = [
        ".git/**",
        "node_modules/**",
        "**/node_modules/**",
        "**/__pycache__/**",
        "**/.venv/**",
        "**/dist/**",
        "**/build/**",
        "**/.next/**",
        "**/coverage/**",
        "tests/**",
        "**/tests/**",
        "**/*.test.*",
        "**/*.spec.*",
    ]
    hex_allowed = {
        "domain": [],
        "application": ["domain", "ports"],
        "ports": ["domain"],
        "adapters": ["domain", "application", "ports"],
        "composition": ["domain", "application", "ports", "adapters"],
    }
    python_io = [
        "sqlite3",
        "psycopg*",
        "sqlalchemy*",
        "requests",
        "requests.*",
        "httpx*",
        "urllib*",
        "http.*",
        "socket",
        "subprocess",
        "boto3*",
        "redis*",
        "fastapi*",
        "flask*",
        "django*",
    ]
    forbidden_boundaries: list[dict[str, str]] = []
    if architecture_profile == "backend-hexagonal":
        layers = {
            "domain": [
                "core/entities/**",
                "core/value-objects/**",
                "core/aggregates/**",
                "core/domain-events/**",
                "domain/**",
                "src/domain/**",
            ],
            "application": ["application/**", "src/application/**"],
            "ports": ["ports/**", "src/ports/**"],
            "adapters": ["adapters/**", "src/adapters/**"],
            "composition": ["composition/**", "src/composition/**", "src/main.py"],
        }
        allowed = hex_allowed
        domain_isolation = {
            "enabled": True,
            "forbidden_external": python_io,
            "forbid_other_layers": True,
        }
        validation_method = {
            "name": "static-import-graph",
            "languages": ["python"],
            "source_roots": ["."],
            "exclude": default_excludes,
            "import_roots": ["."],
            "ignore_type_only": False,
        }
        for source, targets, reason in (
            ("domain", ("application", "adapters", "composition"), "Domain must not depend on outer layers"),
            ("ports", ("application", "adapters", "composition"), "Ports define contracts and must not depend on implementations"),
            ("application", ("adapters", "composition"), "Application depends on ports, not concrete adapters"),
            ("adapters", ("composition",), "Adapters must not depend on composition roots"),
        ):
            for target in targets:
                forbidden_boundaries.append(
                    {"from_layer": source, "to_layer": target, "reason": reason}
                )
    elif architecture_profile == "frontend":
        layers = {
            "domain": ["src/domain/**"],
            "application": ["src/application/**", "src/features/**"],
            "ports": ["src/ports/**"],
            "adapters": ["src/adapters/**", "src/data/**", "src/lib/**"],
            "composition": ["src/app/**", "src/main.*", "src/index.*"],
        }
        allowed = hex_allowed
        domain_isolation = {
            "enabled": True,
            "forbidden_external": [
                "node:fs",
                "fs",
                "node:child_process",
                "child_process",
                "node:net",
                "node:http",
                "node:https",
            ],
            "forbid_other_layers": True,
        }
        validation_method = {
            "name": "static-import-graph",
            "languages": ["typescript", "javascript"],
            "source_roots": ["src"],
            "exclude": default_excludes,
            "import_roots": ["."],
            "ignore_type_only": True,
        }
    elif architecture_profile == "documentation":
        layers = {
            "application": ["docs/**"],
            "composition": ["scripts/**"],
        }
        allowed = {"application": [], "composition": ["application"]}
        domain_isolation = {"enabled": False, "forbidden_external": [], "forbid_other_layers": True}
        validation_method = {
            "name": "static-import-graph",
            "languages": ["python"],
            "source_roots": ["docs", "scripts"],
            "exclude": default_excludes,
            "import_roots": ["."],
            "ignore_type_only": False,
        }
    else:  # utility
        layers = {
            "application": ["tools/**"],
            "adapters": ["factory/**"],
            "composition": ["scripts/**"],
        }
        allowed = {
            "application": [],
            "adapters": ["application"],
            "composition": ["application", "adapters"],
        }
        domain_isolation = {"enabled": False, "forbidden_external": [], "forbid_other_layers": True}
        validation_method = {
            "name": "static-import-graph",
            "languages": ["python"],
            "source_roots": ["."],
            "exclude": default_excludes,
            "import_roots": ["."],
            "ignore_type_only": False,
        }
    return {
        "schema_version": "alphadev.engineering-architecture/1",
        "record_type": "profile",
        "profile": architecture_profile,
        "project_id": project_id,
        "repository_id": repository_id,
        "layers": layers,
        "allowed_dependencies": allowed,
        "forbidden_imports": [],
        "forbidden_boundaries": forbidden_boundaries,
        "cycles_policy": {"policy": "forbid", "scope": "module"},
        "domain_isolation": domain_isolation,
        "exceptions": [],
        "validation_method": validation_method,
        "enforcement_level": "blocking",
    }


def _overlay_mapping(profile: str) -> dict[str, Any]:
    if profile == "backend-hexagonal":
        return {
            "overlay_refs": [
                "references/overlays/hexagonal.yaml",
                "references/overlays/clean.yaml",
                "references/overlays/ddd.yaml",
            ],
            "layer_directories": {
                "domain": [
                    "core/entities",
                    "core/value-objects",
                    "core/aggregates",
                    "core/domain-events",
                    "domain",
                    "src/domain",
                ],
                "application": ["application", "src/application"],
                "ports": ["ports/inbound", "ports/outbound", "src/ports"],
                "adapters": ["adapters/inbound", "adapters/outbound", "src/adapters"],
                "composition": ["composition", "src/composition", "src/main.py"],
            },
            "notes": (
                "references/overlays/hexagonal.yaml directories core/*, ports/{inbound,outbound} and "
                "adapters/{inbound,outbound} map to architecture-governance layers; clean/ddd overlays are "
                "optional refinements. src/* patterns support packaged layouts without inventing a new layout."
            ),
        }
    if profile in {"frontend", "public-web"}:
        return {
            "overlay_refs": ["references/overlays/hexagonal.yaml"],
            "layer_directories": {
                "domain": ["src/domain"],
                "application": ["src/application", "src/features"],
                "ports": ["src/ports"],
                "adapters": ["src/adapters", "src/data", "src/lib"],
                "composition": ["src/app", "src/main.ts", "src/index.ts"],
            },
            "notes": (
                "Frontend/public-web maps the hexagonal ports/adapters concept into src/ layers per the "
                "architecture-governance frontend profile; public-web additionally mandates the Growth/SEO role."
            ),
        }
    if profile == "documentation":
        return {
            "overlay_refs": [],
            "layer_directories": {"application": ["docs"], "composition": ["scripts"]},
            "notes": (
                "Documentation profile uses docs/** as application and scripts/** as composition; no code "
                "overlay is forced. Optional layered/hexagonal concepts apply only if documentation tooling grows."
            ),
        }
    return {
        "overlay_refs": ["references/overlays/clean.yaml", "references/overlays/hexagonal.yaml"],
        "layer_directories": {
            "application": ["tools"],
            "adapters": ["factory"],
            "composition": ["scripts"],
        },
        "notes": (
            "Utility profile follows architecture-governance utility layers (tools/factory/scripts); overlay "
            "references document conceptual ports/adapters mapping when the utility grows."
        ),
    }


def _canon_bindings() -> list[dict[str, Any]]:
    entries = [
        ("project-agents-contract", "AGENTS.md", "1.0.0", "agents_standard", "Human and agent project contract"),
        ("architecture-policy", "architecture/profile.json", "1.0.0", "architecture_profile", "Architecture governance profile"),
        ("architecture-boundaries", "architecture/boundaries.md", "1.0.0", "architecture_boundaries", "Layer and boundary decisions"),
        ("contracts-guide", "contracts/README.md", "1.0.0", "contract_readme", "Contracts rules and draft template guide"),
        ("openapi-draft-template", "contracts/templates/openapi.yaml.template", "draft-1.0.0", "openapi_template", "Clearly marked OpenAPI draft skeleton"),
        ("event-schema-draft-template", "contracts/templates/event.schema.json.template", "draft-1.0.0", "event_schema_template", "Clearly marked event schema draft skeleton"),
        ("database-design-guide", "database/README.md", "1.0.0", "database_design", "Database design and governance guide"),
        ("database-domain-model", "database/domain-model.md", "draft-1.0.0", "database_design", "Domain model draft skeleton"),
        ("database-erd", "database/erd.md", "draft-1.0.0", "database_design", "ERD draft skeleton"),
        ("database-schema-template", "database/schema.sql.template", "draft-1.0.0", "database_design", "SQL schema draft skeleton"),
        ("database-migration-policy", "database/migrations/README.md", "1.0.0", "migration", "Migration policy and naming rules"),
        ("coverage-policy", "quality/coverage-policy.json", "1.0.0", "coverage_policy", "Coverage thresholds and policy"),
        ("test-plan", "quality/test-plan.json", "1.0.0", "test_plan", "Required commands and test rules"),
        ("ci-gates", "ci/gates.json", "1.0.0", "ci_gates", "CI governance gate plan"),
        ("roles-profile", "agents/roles.json", "1.0.0", "roles_profile", "Nine role profiles"),
    ]
    return [
        {
            "id": canon_id,
            "path": path,
            "version": version,
            "required": True,
            "kind": kind,
            "description": description,
        }
        for canon_id, path, version, kind, description in entries
    ]


def _build_gates(
    *,
    project_id: str,
    repository_id: str,
    database_profile: str,
    database_applicable: bool,
    existing_paths: set[str],
) -> list[dict[str, Any]]:
    module_policy_present = (
        "architecture/module-boundaries.json" in existing_paths
        and "architecture/dependency-baseline.json" in existing_paths
    )
    release_bom_present = "release-bom.json" in existing_paths
    db_profile = database_profile if database_applicable else "generic-postgres"
    gates = [
        {
            "id": "architecture",
            "validator": "tools.architecture_governance",
            "command": "python3 -m tools.architecture_governance validate --repo . --profile architecture/profile.json --format json",
            "required": True,
            "applicable": True,
            "stage": "validate",
        },
        {
            "id": "contracts",
            "validator": "tools.canon_registry",
            "command": "python3 -m tools.canon_registry validate --repo .",
            "required": True,
            "applicable": True,
            "stage": "validate",
        },
        {
            "id": "database",
            "validator": "tools.database_governance",
            "command": (
                f"python3 -m tools.database_governance validate --profile {db_profile} "
                "--migrations-dir database/migrations --repo ."
            ),
            "required": True,
            "applicable": database_applicable,
            "stage": "validate",
        },
        {
            "id": "coverage",
            "validator": "tools.coverage_governance",
            "command": (
                f"python3 -m tools.coverage_governance --project-id {project_id} "
                f"--repository-id {repository_id} --source-sha \"$ALPHADEV_SOURCE_SHA\" "
                "--policy quality/coverage-policy.json --repo-root . --report coverage.json"
            ),
            "required": True,
            "applicable": True,
            "stage": "test",
        },
        {
            "id": "module-architecture",
            "validator": "tools.module_architecture",
            "command": (
                "python3 -m tools.module_architecture check --root . "
                "--policy architecture/module-boundaries.json "
                "--baseline architecture/dependency-baseline.json --json"
            ),
            "required": True,
            "applicable": module_policy_present,
            "stage": "validate",
            "condition_path": "architecture/module-boundaries.json",
        },
        {
            "id": "release-bom",
            "validator": "tools.release_bom",
            "command": "python3 -m tools.release_bom validate --bom release-bom.json --mode draft --repo-root .",
            "required": True,
            "applicable": release_bom_present,
            "stage": "release",
            "condition_path": "release-bom.json",
        },
    ]
    return gates


def _build_profile_document(
    *,
    project_id: str,
    name: str,
    repository_id: str,
    description: str,
    profile: str,
    database_profile: str | None,
    mode: str,
    existing_paths: set[str],
) -> dict[str, Any]:
    if profile not in PROFILES:
        raise ProfileError("profile must be one of: " + ", ".join(PROFILES))
    if database_profile is None:
        database_profile = "generic-postgres" if profile == "backend-hexagonal" else "none"
    if database_profile not in DATABASE_PROFILES:
        raise ProfileError("database profile must be one of: " + ", ".join(DATABASE_PROFILES))
    if database_profile == "none" and profile == "backend-hexagonal":
        database_applicable = False
    else:
        database_applicable = database_profile != "none"
    if database_applicable and database_profile == "none":
        raise ProfileError("database profile 'none' cannot be applicable")
    if not database_applicable:
        database_profile = "none"
    incremental = mode == "existing-project-incremental"
    architecture_profile = ARCHITECTURE_PROFILE_MAP[profile]
    gates = _build_gates(
        project_id=project_id,
        repository_id=repository_id,
        database_profile=database_profile,
        database_applicable=database_applicable,
        existing_paths=existing_paths,
    )
    db_command_profile = database_profile if database_applicable else "generic-postgres"
    required_commands = _required_commands(profile)
    coverage_report_command = (
        "npm run coverage"
        if profile in {"frontend", "public-web"}
        else "python3 -m coverage json -o coverage.json"
    )
    coverage_validation_command = (
        f"python3 -m tools.coverage_governance --project-id {project_id} "
        f"--repository-id {repository_id} --source-sha \"$ALPHADEV_SOURCE_SHA\" "
        "--policy quality/coverage-policy.json --repo-root . --report coverage.json"
    )
    roles = [_role_entry_for_profile(definition, profile) for definition in _ROLE_DEFS]
    if profile == "public-web":
        # Ensure the public-web mandate is explicit even if definitions change.
        for role in roles:
            if role["id"] == "growth-seo":
                role["required"] = True
                if "public-web" not in role["mandatory_for_profiles"]:
                    role["mandatory_for_profiles"].append("public-web")
    doc: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "kind": "engineering-profile",
        "standard": {
            "id": STANDARD_ID,
            "name": STANDARD_NAME,
            "version": STANDARD_VERSION,
        },
        "bootstrap": {
            "mode": mode,
            "new_project_defaults": {
                "apply_profile_defaults": True,
                "generate_missing_managed_artifacts": True,
                "write_mode": "create-all-managed",
                "overwrite_existing": False,
                "delete_existing": False,
            },
            "existing_project_incremental": {
                "scan_manifests_first": True,
                "generate_missing_managed_artifacts_only": True,
                "preserve_existing_files": True,
                "require_explicit_write": True,
                "overwrite_existing": False,
                "delete_existing": False,
                "unknown_paths": "report",
            },
            "managed_manifest": MANAGED_MANIFEST,
            "managed_manifest_schema": MANIFEST_SCHEMA,
        },
        "project": {
            "id": project_id,
            "name": name,
            "repository_id": repository_id,
            "description": description,
            "profile": profile,
        },
        "authority": {
            "git_contracts_authoritative": True,
            "planning": {
                "task_authority": "x-plan",
                "control_plane": "X-Plan / ITSPlan",
                "duplicate_task_manager": False,
                "rules": [
                    "X-Plan / ITSPlan is the only writable task, roadmap, milestone and backlog authority.",
                    "Local files store external task references only; do not create a second task manager.",
                    "Agent completion, CI PASS, merge and deployment are distinct from task acceptance.",
                ],
            },
            "source_rules": [
                "Git is authoritative for code, contracts, canon bindings, SQL design and this engineering profile.",
                "Existing language/framework manifests (package.json, pyproject.toml, lockfiles) remain authoritative for dependencies; do not duplicate them.",
                "AlphaWiki/Alpha-Wiki indexes and retrieves versioned context; PostgreSQL stores normalized facts and receipts.",
                "Preserve existing uncommitted work, worktrees, history and evidence; never force-push or reset active work.",
            ],
            "canon_revision_policy": "Bind context to Git revisions and content SHA-256; reject stale or incompatible context until reconciled.",
        },
        "architecture": {
            "policy_ref": "architecture/profile.json",
            "schema_version": "alphadev.engineering-architecture/1",
            "architecture_profile": architecture_profile,
            "boundaries_doc": "architecture/boundaries.md",
            "overlay_mapping": _overlay_mapping(profile),
            "governance_validator": "python3 -m tools.architecture_governance",
            "rules": [
                "Follow the approved architecture profile and allowed layer dependency direction.",
                "Keep domain independent of database, HTTP, Temporal, providers and infrastructure; express use cases through ports and implement integrations in adapters.",
                "Preserve bounded contexts/module ownership; do not bypass public contracts or introduce unauthorized cycles.",
                "Enforce boundaries with executable validation and explicit baseline ratchets; never fabricate a SOLID compliance percentage.",
                "Exceptions require owner, scoped path/rule, approval reference and expiry; expired exceptions do not suppress failures.",
            ],
        },
        "canon_bindings": _canon_bindings(),
        "contracts": {
            "authority": "git",
            "registry_schema": "alphadev.canon-registry/1",
            "api": {
                "format": "openapi",
                "version": "3.1",
                "spec_path": None,
                "draft_template": "contracts/templates/openapi.yaml.template",
                "status": "draft",
                "breaking_change_policy": "Run compatibility diff against the correct baseline before integration; breaking changes require versioning, consumer/provider tests and migration notes.",
                "rules": [
                    "No active API specification exists until a draft template is completed, reviewed and explicitly activated in this profile.",
                    "Version public API contracts in Git; keep source vs generated artifacts explicit.",
                    "Preserve contract/canon revisions in checkpoints and evidence.",
                ],
            },
            "events": {
                "format": "json-schema",
                "schema_path": None,
                "draft_template": "contracts/templates/event.schema.json.template",
                "status": "draft",
                "naming_policy": "Use versioned, stable event names with explicit payload schema and producer/consumer ownership; draft templates are not active contracts.",
                "rules": [
                    "No active event schema exists until a draft template is completed, reviewed and explicitly activated in this profile.",
                    "Compatibility changes are checked against the previous contract baseline before release.",
                    "Consumers and producers require contract tests and affected task/agent notification.",
                ],
            },
            "rules": [
                "Git is authoritative for API, event and package contracts; canon registry records pointers and hashes only.",
                "Never keep a draft template path as an implicit active contract; status must be active with a real spec path.",
                "Contract changes must not silently break existing consumers.",
            ],
        },
        "database": {
            "applicable": database_applicable,
            "engine": "postgresql" if database_applicable else "none",
            "profile": database_profile,
            "migrations_dir": "database/migrations",
            "design_refs": [
                "database/README.md",
                "database/domain-model.md",
                "database/erd.md",
                "database/schema.sql.template",
                "database/migrations/README.md",
            ],
            "migration_rules": {
                "filename_pattern": r"^(?:v|V)?(?P<version>\d+)[_-](?P<name>[A-Za-z0-9][A-Za-z0-9_-]*)\.sql$",
                "revision_zero_pad": 4,
                "require_contiguous_from_one": True,
                "require_unique_versions": True,
                "require_forward_order": True,
                "require_transaction_wrapper": True,
                "destructive_change_requires_approval": True,
                "destructive_change_approval_fields": ["approved_by", "approval_ref", "reason"],
            },
            "rules": (
                [
                    "Design domain model, invariants, ERD and SQL schema before dependent implementation.",
                    f"Use database governance profile '{database_profile}' and keep migrations ordered, transactional and least-privilege.",
                    "Each module owns its logical schema, migrations and roles; cross-module access requires an approved contract/API/event path.",
                    "Destructive changes require explicit owner approval fields; no live verification is claimed without read-only evidence.",
                ]
                if database_applicable
                else [
                    "No database is assumed for this profile; keep database artifacts as design references only.",
                    "If a database is introduced, set applicable=true with generic-postgres or financial-postgres and add real migrations before claiming validation.",
                    "Design domain model, invariants, ERD and SQL schema before dependent implementation.",
                ]
            ),
            "validation_command": (
                f"python3 -m tools.database_governance validate --profile {db_command_profile} "
                "--migrations-dir database/migrations --repo ."
            ),
        },
        "quality": {
            "thresholds": {
                "line_minimum": DEFAULT_LINE_MINIMUM,
                "branch_minimum": DEFAULT_BRANCH_MINIMUM,
                "changed_lines_minimum": DEFAULT_CHANGED_LINES_MINIMUM,
                "regression_allowed": False,
            },
            "critical_thresholds": {
                "line_minimum": DEFAULT_CRITICAL_LINE_MINIMUM,
                "branch_minimum": DEFAULT_CRITICAL_BRANCH_MINIMUM,
                "changed_lines_minimum": DEFAULT_CRITICAL_CHANGED_LINES_MINIMUM,
                "regression_allowed": False,
            },
            "quality_receipt_schema": "alpha-wiki.engineering-quality.v1",
            "coverage_receipt_schema": "alphadev.coverage-receipt/1",
            "coverage_policy_ref": "quality/coverage-policy.json",
            "legacy_adoption": {
                "applicable": incremental,
                "allow_existing_debt": incremental,
                "baseline_required": incremental,
                "new_changed_lines_gated": True,
                "notes": (
                    "Existing-project incremental adoption: record a baseline for legacy debt, keep existing debt visible and gate new/changed lines at 90%."
                    if incremental
                    else "New-project defaults apply from the first commit with line 80, branch 75 and changed-line 90 thresholds."
                ),
            },
            "rules": [
                "Coverage comes only from real native coverage artifacts with exact source SHA and provenance.",
                "Never infer coverage from passing tests, fabricate numbers, weaken tests or manipulate exclusions.",
                "Never average incompatible percentages; keep numerator/denominator counts and UNKNOWN/NOT_RUN honest.",
                "Critical modules use stricter thresholds and critical findings reject regardless of aggregate score.",
            ],
        },
        "testing": {
            "plan_ref": "quality/test-plan.json",
            "required_commands": required_commands,
            "rules": [
                "Execute applicable architecture, contract, invariant and coverage tests for the exact candidate SHA.",
                "Tests must use temporary directories and must not write the real repository or depend on network/secrets.",
                "Record exact commands, exit codes, results, skipped/unknown items and evidence refs.",
                "Critical changes require independent review; passing tests never imply task acceptance or production readiness.",
            ],
        },
        "coverage": {
            "receipt_schema": "alphadev.coverage-receipt/1",
            "policy_ref": "quality/coverage-policy.json",
            "report_formats": list(COVERAGE_REPORT_FORMATS),
            "required_metrics": list(REQUIRED_METRICS),
            "changed_lines_source": "git_diff",
            "exact_source_sha": True,
            "missing_data_policy": "UNKNOWN",
            "report_command": coverage_report_command,
            "validation_command": coverage_validation_command,
        },
        "security": {
            "secrets_in_repository": False,
            "secret_scan_required": True,
            "network_in_tests": False,
            "provider_call_policy": "No provider SDK or live provider calls by default; declare provider usage explicitly in the project profile and link the provider canon before enabling.",
            "rules": [
                "Never commit or print secrets, credentials, tokens or private keys in repository, logs, evidence or argv.",
                "Run secret scanning in CI and keep scanner output sanitized.",
                "Avoid network access in tests; do not run destructive or live POST diagnostics.",
                "Use least-privilege grants and explicit approval for protected production/stage actions.",
            ],
        },
        "ci": {
            "provider": "gitlab-first",
            "github_adapter": "optional",
            "gate_config_ref": "ci/gates.json",
            "flow": list(CI_FLOW),
            "governance_gates": gates,
            "one_build_per_exact_sha": True,
            "manual_protected_deploy_only": True,
            "no_duplicate_deploy_routes": True,
            "rules": [
                "Unified CI flow is GitLab-first: Validate -> Test -> Build -> Verify -> manual protected Deploy -> Receipt.",
                "One reproducible build artifact per exact SHA; never build/deploy from a mutable or mismatched SHA.",
                "Reuse existing runners and deployment routes; do not add duplicate deploy jobs or infrastructure.",
                "CI gate commands are an integration plan referencing AlphaDev validators; generation never executes them and missing evidence is NOT_RUN/UNKNOWN, never PASS.",
            ],
        },
        "acceptance": {
            "task_authority": "x-plan",
            "lifecycle": list(LIFECYCLE_STATES),
            "verification_states": list(VERIFICATION_STATES),
            "quality_receipt_schema": "alpha-wiki.engineering-quality.v1",
            "evidence": {
                "mode": "exact-sha-refs",
                "exact_sha_required": True,
                "unknown_is_not_zero": True,
                "separate_surfaces": True,
                "rules": [
                    "Record exact source/candidate SHA and evidence refs; UNKNOWN is not zero and NOT_RUN is not PASS.",
                    "Keep CI PASS, merge, staging, production and task acceptance as separate surfaces.",
                    "A historical PASS is not current evidence; stale evidence must be regenerated or reported STALE.",
                ],
            },
            "rules": [
                "Task lifecycle and acceptance are owned by X-Plan; CI/merge/agent completion never equals ACCEPTED.",
                "Critical architecture/quality changes require independent review and evidence.",
                "Report result, evidence, checks, gaps and terminal status honestly.",
            ],
        },
        "roles": roles,
    }
    return doc


def _coverage_policy_document(profile: str) -> dict[str, Any]:
    return {
        "profile_id": f"alphadev-{profile}-default",
        "thresholds": {
            "line_minimum": DEFAULT_LINE_MINIMUM,
            "branch_minimum": DEFAULT_BRANCH_MINIMUM,
            "changed_lines_minimum": DEFAULT_CHANGED_LINES_MINIMUM,
            "regression_allowed": False,
        },
        "critical": {
            "patterns": ["**/critical/**", "**/security/**", "**/financial/**"],
            "thresholds": {
                "line_minimum": DEFAULT_CRITICAL_LINE_MINIMUM,
                "branch_minimum": DEFAULT_CRITICAL_BRANCH_MINIMUM,
                "changed_lines_minimum": DEFAULT_CRITICAL_CHANGED_LINES_MINIMUM,
                "regression_allowed": False,
            },
        },
        "exclusions": {"allowed_patterns": [], "approved": []},
        "freshness": {"max_age_seconds": 86400},
    }


def _roles_document(profile: str) -> dict[str, Any]:
    roles: list[dict[str, Any]] = []
    for definition in _ROLE_DEFS:
        role = _build_roles_profile(definition)
        entry = dict(role)
        entry["required_for_project"] = profile == "public-web" if role["id"] == "growth-seo" else True
        entry["mandatory_for_profiles"] = list(role.get("mandatory_for_profiles", list(PROFILES)))
        entry["profile_ref"] = f"agents/roles.json#{role['id']}"
        roles.append(entry)
    standard = role_standard()
    return {
        "schema": ROLES_SCHEMA,
        "standard": {"id": STANDARD_ID, "version": STANDARD_VERSION},
        "profile": profile,
        "roles": roles,
        "responsibility_levels": standard["responsibility_levels"],
        "role_library": standard["role_library"],
        "team_profiles": standard["team_profiles"],
        "model_policy": standard["model_policy"],
        "lifecycle": standard["lifecycle"],
        "separation_of_duties": standard["separation_of_duties"],
        "role_standard_schema": standard["schema"],
    }


def _agents_markdown(doc: Mapping[str, Any]) -> str:
    project = doc["project"]
    profile = project["profile"]
    quality = doc["quality"]
    thresholds = quality["thresholds"]
    critical = quality["critical_thresholds"]
    legacy = quality["legacy_adoption"]
    roles = doc["roles"]
    gates = doc["ci"]["governance_gates"]
    role_lines = []
    for role in roles:
        scope = ", ".join(role["mandatory_for_profiles"])
        mandatory = "required" if role["required"] else "optional"
        role_lines.append(
            f"- **{role['title']}** (`{role['id']}`, {mandatory}; mandatory for: {scope}) — {role['responsibility']}"
        )
    gate_lines = []
    for gate in gates:
        status = "applicable" if gate["applicable"] else "conditional"
        gate_lines.append(f"- `{gate['id']}` (`{gate['validator']}`, {status}): `{gate['command']}`")
    command_lines = [
        f"- `{item['id']}`: `{item['command']}`" for item in doc["testing"]["required_commands"]
    ]
    public_web_section = ""
    if profile == "public-web":
        public_web_section = """
## Public Web SEO Mandate

- The **Growth/SEO** role (`growth-seo`) is mandatory for the `public-web` profile.
- Define and verify title/meta description, canonical URLs, Open Graph/Twitter metadata, sitemap/robots policy, semantic headings, structured data, accessibility and performance budgets.
- SEO/performance evidence is required before release acceptance; missing evidence is `NOT_RUN`/`UNKNOWN`, never PASS.
"""
    db_state = (
        f"applicable (`{doc['database']['profile']}`)"
        if doc["database"]["applicable"]
        else "not applicable (design references only)"
    )
    return f"""# AGENTS.md — {project['name']}

Generated and hash-tracked by AlphaDev **{STANDARD_ID}** ({STANDARD_VERSION}) under schema
`{SCHEMA_VERSION}`. Managed manifest: `{MANAGED_MANIFEST}`. Do not silently overwrite existing
project files; incremental adoption preserves existing manifests and reports deltas/UNKNOWN paths.

- **Project:** `{project['id']}` / repository `{project['repository_id']}`
- **Engineering profile:** `{profile}` (architecture profile `{doc['architecture']['architecture_profile']}`)
- **Bootstrap mode:** `{doc['bootstrap']['mode']}`
- **Standard reference:** `alphadev.yaml`, `architecture/boundaries.md`, `agents/roles.json`, `ci/gates.json`

## Authority and Source Rules

- **Git is authoritative** for code, contracts, profiles and SQL design.
- **X-Plan / ITSPlan is the only task authority.** Do not create a second task manager, roadmap or backlog; store external task references only.
- Existing language/framework manifests (`package.json`, `pyproject.toml`, lockfiles) remain authoritative for dependencies and commands; this profile references them and does not duplicate them.
- Preserve existing uncommitted work, worktrees, history and evidence; never force-push or reset active work.
- Context, contracts and canons are bound to Git revisions and content SHA-256; reject stale or incompatible context until reconciled.

## Architecture & SOLID Canon

- Follow architecture profile `{doc['architecture']['architecture_profile']}` in `{doc['architecture']['policy_ref']}` and boundaries in `{doc['architecture']['boundaries_doc']}`.
- Keep domain independent of database, HTTP, Temporal, providers and infrastructure. Application use cases depend on explicit ports; adapters implement external integrations; wire them in composition roots.
- Preserve bounded contexts and module ownership; do not bypass public module contracts, add unauthorized cycles or create unnecessary microservices/shared packages.
- SOLID: single responsibility/high cohesion; extend through stable abstractions where justified; preserve interface behavioral contracts with adapter tests; keep interfaces consumer-focused; depend on abstractions not concrete infrastructure. Apply DRY without a giant shared library, plus KISS, YAGNI and separation of concerns.
- Never fabricate a SOLID compliance percentage; run executable boundary checks and report exact findings.

## Database Canon

- Database governance state: {db_state}. Design the domain model, invariants, ERD and SQL schema before dependent implementation (`database/`).
- Each module owns its logical schema, migrations and roles; no cross-module writes without an approved contract/API/event path.
- Migrations follow `{doc['database']['migration_rules']['filename_pattern']}` with zero-padded revision `{doc['database']['migration_rules']['revision_zero_pad']}`, contiguous ordering, transaction wrapper and unique versions.
- Destructive changes require explicit approval fields: {", ".join(doc['database']['migration_rules']['destructive_change_approval_fields'])}.
- Git owns versioned SQL/migration contracts; validate ordering, constraints/indexes/grants and catalog compatibility. No live verification is claimed without read-only evidence.

## Contracts Canon

- Git is authoritative for public API, event and package contracts; canon registry `alphadev.canon-registry/1` records pointers and hashes only.
- `contracts/templates/*.template` are **draft skeletons only** and are not active specifications. Complete and review them before activating a real `contracts/openapi.yaml` or event schema in `alphadev.yaml`.
- Detect breaking changes against the correct baseline before integration; require consumer/provider tests and migration notes. Preserve contract revisions in checkpoints and evidence.

## Quality, Tests and Coverage

- Thresholds: **line {thresholds['line_minimum']}%**, **branch {thresholds['branch_minimum']}%**, **changed-line {thresholds['changed_lines_minimum']}%**; regression allowed: `{str(thresholds['regression_allowed']).lower()}`.
- Critical thresholds: line {critical['line_minimum']}%, branch {critical['branch_minimum']}%, changed-line {critical['changed_lines_minimum']}%.
- Legacy/incremental adoption: applicable `{str(legacy['applicable']).lower()}`, baseline required `{str(legacy['baseline_required']).lower()}` — {legacy['notes']}
- Coverage comes only from native coverage reports (`{doc['coverage']['receipt_schema']}`), bound to exact source SHA; `UNKNOWN` is not zero and `NOT_RUN` is not PASS. Never infer coverage from passing tests, weaken tests or manipulate exclusions.
- Required commands:
{chr(10).join(command_lines)}
- Quality receipt schema: `alpha-wiki.engineering-quality.v1`; quality and resource verdicts remain separate.

## Security

- Never commit or print secrets, credentials, tokens or private keys in repository, logs, evidence or argv. Secret scanning is required.
- Network access in tests: `{str(doc['security']['network_in_tests']).lower()}`. Avoid live destructive diagnostics.
- {doc['security']['provider_call_policy']}

## CI Governance Gates

- Provider: `{doc['ci']['provider']}`; flow: {" -> ".join(doc['ci']['flow'])}.
- One reproducible build artifact per exact SHA; deployment is manual and protected only; no duplicate deploy routes.
- Gate plan (`{doc['ci']['gate_config_ref']}`) references existing AlphaDev validators. Generation does not execute them; run them read-only and report real status.
{chr(10).join(gate_lines)}

## Roles

{chr(10).join(role_lines)}

## Acceptance and Evidence

- X-Plan lifecycle: {", ".join(f"`{state}`" for state in doc['acceptance']['lifecycle'])}.
- Verification states: {", ".join(f"`{state}`" for state in doc['acceptance']['verification_states'])}.
- Agent completion, CI PASS, merge and deployment never equal task acceptance or production readiness. Record exact source/candidate SHA and evidence refs; `UNKNOWN` is not zero.
{public_web_section}
## Adoption and Editing

- Fresh projects apply profile defaults; existing projects use incremental adoption: scan manifests first, emit deltas/UNKNOWN paths and create missing managed files only with explicit `--write`.
- Existing files are **never overwritten or deleted**. Managed artifact hashes live in `{MANAGED_MANIFEST}`; repeated init/adopt is idempotent.
- Validate this repository with `python3 -m tools.project_standard validate --target .` and render compact agent context with `python3 -m tools.project_standard render-context --target .`.
"""


def _architecture_boundaries_markdown(doc: Mapping[str, Any], architecture_profile: Mapping[str, Any]) -> str:
    layers = architecture_profile["layers"]
    allowed = architecture_profile["allowed_dependencies"]
    layer_lines = []
    for layer, patterns in layers.items():
        deps = ", ".join(allowed.get(layer, [])) or "(none)"
        layer_lines.append(f"| `{layer}` | {', '.join(f'`{p}`' for p in patterns)} | {deps} |")
    overlay = doc["architecture"]["overlay_mapping"]
    overlay_lines = [f"- `{ref}`" for ref in overlay["overlay_refs"]] or ["- (none required for this profile)"]
    layer_dir_lines = [
        f"- `{layer}`: {', '.join(f'`{path}`' for path in paths)}"
        for layer, paths in overlay["layer_directories"].items()
    ]
    boundary_lines = []
    for item in architecture_profile.get("forbidden_boundaries", []):
        boundary_lines.append(f"- `{item['from_layer']}` -> `{item['to_layer']}`: {item['reason']}")
    if not boundary_lines:
        boundary_lines.append("- Allowed-dependency matrix governs; unauthorized directions are rejected by the validator.")
    return f"""# Architecture Boundaries — {doc['project']['name']}

Draft architecture design reference generated by AlphaDev **{STANDARD_ID}** ({STANDARD_VERSION}).
This document is not an architecture compliance PASS; run the validator to obtain a receipt.

- **Engineering profile:** `{doc['project']['profile']}`
- **Architecture profile:** `{architecture_profile['profile']}`
- **Policy:** `{doc['architecture']['policy_ref']}` (`alphadev.engineering-architecture/1`)
- **Cycles policy:** `{architecture_profile['cycles_policy']['policy']}` (scope `{architecture_profile['cycles_policy']['scope']}`)
- **Domain isolation:** enabled `{str(architecture_profile['domain_isolation']['enabled']).lower()}`
- **Enforcement:** `{architecture_profile['enforcement_level']}`

## Layer Map and Allowed Dependencies

| Layer | Path patterns | Allowed dependencies |
|---|---|---|
{chr(10).join(layer_lines)}

## Forbidden Boundaries

{chr(10).join(boundary_lines)}

## Overlay Mapping (`references/overlays/*`)

Overlay references:
{chr(10).join(overlay_lines)}

Layer directory mapping:
{chr(10).join(layer_dir_lines)}

{overlay['notes']}

## Rules and Exceptions

- Dependencies must follow the allowed direction; domain code must not import adapters/infrastructure or external I/O.
- Cycles are forbidden for backend-hexagonal and frontend/public-web profiles; no unauthorized cross-boundary edge is accepted.
- Exceptions must be explicit, scoped, owned, approved and time-bounded in `{doc['architecture']['policy_ref']}`; expired or out-of-scope exceptions do not suppress failures.
- Do not fabricate architecture compliance or SOLID percentages; receipts are scoped to the validator and exact source SHA.

## Validation

```bash
python3 -m tools.architecture_governance validate --repo . --profile architecture/profile.json --format json
python3 -m tools.architecture_governance validate-profile architecture/profile.json
```

When module boundaries are configured, also run:

```bash
python3 -m tools.module_architecture check --root . --policy architecture/module-boundaries.json --baseline architecture/dependency-baseline.json --json
```
"""


def _contracts_readme(doc: Mapping[str, Any]) -> str:
    project = doc["project"]
    return f"""# Contracts — {project['name']}

Generated by AlphaDev **{STANDARD_ID}** ({STANDARD_VERSION}) as a **draft skeleton**, not a real
API or event specification yet. No active API/event contract exists until a template is completed,
reviewed and explicitly activated in `alphadev.yaml`. Template files intentionally use the
`.template` suffix so contract discovery does not mistake them for published contracts.

## Draft Templates

- `contracts/templates/openapi.yaml.template` — commented OpenAPI 3.1 draft skeleton with TODOs. **Not an active spec.**
- `contracts/templates/event.schema.json.template` — JSON draft skeleton marked draft/TODO. **Not an active event contract.**

## Activation Checklist (TODO before claiming a contract)

1. Define real endpoints/operations or event payload schema with owner and consumers.
2. Rename the completed template to an active path (for example `contracts/openapi.yaml` or `contracts/events/<name>.schema.json`).
3. Update `alphadev.yaml` `contracts.api.spec_path` / `contracts.events.schema_path`, `status: active`, and `canon_bindings` if needed.
4. Add contract tests and compatibility baseline; run canon registry validation and diff against the previous contract baseline.
5. Never treat a draft template, empty file or this README as a contract.

## Rules

{chr(10).join(f"- {rule}" for rule in doc['contracts']['rules'])}

## API Rules

{chr(10).join(f"- {rule}" for rule in doc['contracts']['api']['rules'])}

Breaking-change policy: {doc['contracts']['api']['breaking_change_policy']}

## Event Rules

{chr(10).join(f"- {rule}" for rule in doc['contracts']['events']['rules'])}

Naming policy: {doc['contracts']['events']['naming_policy']}

## Validation

```bash
python3 -m tools.canon_registry validate --repo .
```
"""


_OPENAPI_TEMPLATE = """# DRAFT SKELETON - NOT AN API SPECIFICATION. DO NOT REGISTER AS AN ACTIVE CONTRACT.
# TODO: Replace placeholders, define real operations/schemas, review with API owner/consumers,
# TODO: then rename to an active path (e.g. contracts/openapi.yaml) and set status: active.
#
# openapi: 3.1.0
# info:
#   title: TODO project API title
#   version: 0.0.0-draft
#   description: TODO purpose, owner and consumers
# paths: {}
# components:
#   schemas: {}
# servers:
#   - url: TODO
# security: []
# TODO: document breaking-change baseline and consumer/provider tests.
"""

_EVENT_SCHEMA_TEMPLATE = {
    "$comment": (
        "DRAFT SKELETON - NOT AN ACTIVE EVENT CONTRACT. TODO: define real event name, version, "
        "payload properties, required fields and compatibility baseline before renaming and activation."
    ),
    "status": "draft-skeleton",
    "title": "TODO event name",
    "type": "object",
    "properties": {},
    "required": [],
}


def _database_readme(doc: Mapping[str, Any]) -> str:
    db = doc["database"]
    if db["applicable"]:
        state = f"applicable — PostgreSQL profile `{db['profile']}`"
    else:
        state = "not applicable by default — design references only; set `applicable: true` before adding real SQL"
    return f"""# Database Design Skeleton — {doc['project']['name']}

Generated by AlphaDev **{STANDARD_ID}** ({STANDARD_VERSION}). This is a design skeleton with
TODOs, not a real database schema, migration set or live verification claim.

- **Status:** {state}
- **Migrations directory:** `{db['migrations_dir']}` (currently policy/README only; no SQL migrations yet)
- **Design references:**
  - `database/domain-model.md` — entities/value objects/aggregates/invariants draft
  - `database/erd.md` — relationship draft skeleton
  - `database/schema.sql.template` — commented SQL design skeleton (not a migration)
  - `database/migrations/README.md` — migration naming/approval/replay rules
- **Validator:** `{db['validation_command']}`

## Rules

{chr(10).join(f"- {rule}" for rule in db['rules'])}

## Design-First Checklist (TODO)

1. Define domain model, aggregates, invariants and ownership in `database/domain-model.md`.
2. Draw the ERD and record table ownership/schema boundaries in `database/erd.md`.
3. Add real versioned migrations under `{db['migrations_dir']}` following `filename_pattern` with a transaction wrapper.
4. Record destructive-change approval fields and run database governance validation; until real migrations/catalog evidence exist, expect `NOT_RUN`/`UNKNOWN`, never PASS.
"""


def _domain_model_markdown(doc: Mapping[str, Any]) -> str:
    return f"""# Domain Model (Draft Skeleton)

> DRAFT — TODO: replace all placeholder sections. This is not an implemented domain model.

- **Project:** `{doc['project']['id']}` (`{doc['project']['profile']}`)
- **Database profile:** `{doc['database']['profile']}` (applicable: `{str(doc['database']['applicable']).lower()}`)

## Entities (TODO)

| Entity | Owner module/schema | Responsibility | Identifier |
|---|---|---|---|
| TODO | TODO | TODO | TODO |

## Value Objects and Invariants (TODO)

- TODO: list immutable values, validation rules and business invariants.

## Aggregates and Transaction Boundaries (TODO)

- TODO: aggregate roots, commands, consistency/transaction boundaries, idempotency keys.

## Domain Events (TODO)

- TODO: event name/version, producer, consumers, payload schema reference.

## Ownership and Access Rules (TODO)

- TODO: schema/table ownership, roles/grants, cross-module access via approved contract/API/event only.
"""


def _erd_markdown(doc: Mapping[str, Any]) -> str:
    return f"""# Entity Relationship Diagram (Draft Skeleton)

> DRAFT — TODO: replace with the real ERD after domain model review. No schema exists yet.

- **Project:** `{doc['project']['id']}`
- **Database profile:** `{doc['database']['profile']}`

```mermaid
erDiagram
    %% TODO: replace placeholder entities and relationships.
    TODO_ENTITY ||--o{{ TODO_CHILD : "TODO relationship"
```

## Relationship Notes (TODO)

- TODO: cardinality, ownership, foreign keys, indexes, constraints and tenant isolation.

## Schema Ownership (TODO)

- TODO: module -> schema/table ownership and least-privilege roles.
"""


_SCHEMA_SQL_TEMPLATE = """-- DRAFT SKELETON - NOT A MIGRATION AND NOT AN ACTIVE DATABASE SCHEMA.
-- TODO: design domain model/ERD first, then add real migrations under database/migrations/.
-- TODO: follow alphadev.yaml database.migration_rules (contiguous version, transaction wrapper,
-- TODO: destructive-change approval fields, least-privilege grants).
--
-- Template shape (replace, do not execute this file):
-- BEGIN;
-- CREATE TABLE TODO_SCHEMA.TODO_TABLE (
--     id uuid PRIMARY KEY,
--     -- TODO columns, constraints and invariants
--     created_at timestamptz NOT NULL DEFAULT now()
-- );
-- COMMIT;
"""


def _migrations_readme(doc: Mapping[str, Any]) -> str:
    rules = doc["database"]["migration_rules"]
    return f"""# Database Migrations (No Migrations Yet)

Generated by AlphaDev **{STANDARD_ID}** ({STANDARD_VERSION}). This directory contains policy only;
there is no schema or migration yet. Add real versioned SQL migrations here after domain/ERD review.

- **Filename pattern:** `{rules['filename_pattern']}`
- **Revision zero pad:** `{rules['revision_zero_pad']}`
- **Contiguous from 1:** `{str(rules['require_contiguous_from_one']).lower()}`
- **Unique versions:** `{str(rules['require_unique_versions']).lower()}`
- **Forward order:** `{str(rules['require_forward_order']).lower()}`
- **Transaction wrapper required:** `{str(rules['require_transaction_wrapper']).lower()}`
- **Destructive change requires approval:** `{str(rules['destructive_change_requires_approval']).lower()}`
- **Approval fields:** {", ".join(f"`{field}`" for field in rules['destructive_change_approval_fields'])}

## Rules

- One module owns its logical schema, migrations and roles; do not write another module's tables directly.
- Every migration runs in a single transaction and preserves forward-order/contiguous numbering.
- Destructive operations (`DROP`, `TRUNCATE`, narrowing type changes and similar) require explicit owner approval evidence.
- Never claim live database verification without read-only observed evidence; missing evidence stays `NOT_RUN`/`UNKNOWN`.

## Validation

```bash
{doc['database']['validation_command']}
```

The validator reports the real status from actual migrations/catalogs; this skeleton does not claim PASS.
"""


def _test_plan_document(doc: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema": TEST_PLAN_SCHEMA,
        "standard": {"id": STANDARD_ID, "version": STANDARD_VERSION},
        "project": doc["project"]["id"],
        "profile": doc["project"]["profile"],
        "bootstrap_mode": doc["bootstrap"]["mode"],
        "required_commands": doc["testing"]["required_commands"],
        "coverage_policy_ref": doc["coverage"]["policy_ref"],
        "coverage_receipt_schema": doc["coverage"]["receipt_schema"],
        "thresholds": doc["quality"]["thresholds"],
        "legacy_adoption": doc["quality"]["legacy_adoption"],
        "rules": doc["testing"]["rules"],
    }


def _ci_gates_document(doc: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema": CI_GATES_SCHEMA,
        "standard": {"id": STANDARD_ID, "version": STANDARD_VERSION},
        "project": doc["project"]["id"],
        "profile": doc["project"]["profile"],
        "provider": doc["ci"]["provider"],
        "flow": doc["ci"]["flow"],
        "one_build_per_exact_sha": doc["ci"]["one_build_per_exact_sha"],
        "manual_protected_deploy_only": doc["ci"]["manual_protected_deploy_only"],
        "no_duplicate_deploy_routes": doc["ci"]["no_duplicate_deploy_routes"],
        "governance_gates": doc["ci"]["governance_gates"],
        "security": {
            "secret_scan_required": doc["security"]["secret_scan_required"],
            "secrets_in_repository": doc["security"]["secrets_in_repository"],
            "network_in_tests": doc["security"]["network_in_tests"],
        },
        "note": (
            "Integration plan only: commands reference existing AlphaDev validators. "
            "Generation does not execute them; missing evidence is NOT_RUN/UNKNOWN, never PASS."
        ),
        "rules": doc["ci"]["rules"],
    }


def render_artifacts(
    *,
    project_id: str,
    name: str,
    repository_id: str,
    description: str,
    profile: str,
    database_profile: str | None,
    mode: str,
    existing_paths: set[str],
) -> tuple[dict[str, Any], dict[str, str]]:
    doc = _build_profile_document(
        project_id=project_id,
        name=name,
        repository_id=repository_id,
        description=description,
        profile=profile,
        database_profile=database_profile,
        mode=mode,
        existing_paths=existing_paths,
    )
    architecture_profile = _architecture_profile_document(profile, project_id, repository_id)
    artifacts: dict[str, str] = {
        # JSON-compatible YAML is valid YAML 1.2 and parseable with stdlib tools
        # (canon_registry/release_bom) without requiring PyYAML.
        "alphadev.yaml": _json_text(doc),
        "AGENTS.md": _agents_markdown(doc),
        "architecture/profile.json": _json_text(architecture_profile),
        "architecture/boundaries.md": _architecture_boundaries_markdown(doc, architecture_profile),
        "contracts/README.md": _contracts_readme(doc),
        "contracts/templates/openapi.yaml.template": _OPENAPI_TEMPLATE,
        "contracts/templates/event.schema.json.template": _json_text(_EVENT_SCHEMA_TEMPLATE),
        "database/README.md": _database_readme(doc),
        "database/domain-model.md": _domain_model_markdown(doc),
        "database/erd.md": _erd_markdown(doc),
        "database/schema.sql.template": _SCHEMA_SQL_TEMPLATE,
        "database/migrations/README.md": _migrations_readme(doc),
        "quality/coverage-policy.json": _json_text(_coverage_policy_document(profile)),
        "quality/test-plan.json": _json_text(_test_plan_document(doc)),
        "ci/gates.json": _json_text(_ci_gates_document(doc)),
        "agents/roles.json": _json_text(_roles_document(profile)),
        MODEL_REGISTRY_REL: model_registry_text(),
    }
    return doc, artifacts


# ---------------------------------------------------------------------------
# Manifest and scanning
# ---------------------------------------------------------------------------


def _manifest_document(
    *,
    doc: Mapping[str, Any],
    entries: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "schema": MANIFEST_SCHEMA,
        "standard": {"id": STANDARD_ID, "version": STANDARD_VERSION},
        "profile_schema": SCHEMA_VERSION,
        "mode": doc["bootstrap"]["mode"],
        "project": doc["project"]["id"],
        "repository": doc["project"]["repository_id"],
        "profile": doc["project"]["profile"],
        "profile_ref": {"path": "alphadev.yaml"},
        "managed_files": sorted(entries, key=lambda item: item["path"]),
    }


def _hash_entries(artifacts: Mapping[str, str]) -> dict[str, str]:
    return {path: _sha256_text(content) for path, content in artifacts.items()}


def _read_json_file(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _git_status_map(target: Path) -> dict[str, str]:
    result = _run_git(target, "status", "--porcelain=v1", "-z")
    mapping: dict[str, str] = {}
    if result is None or result.returncode != 0:
        return mapping
    entries = result.stdout.split("\0")
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        code = entry[:2]
        path = entry[3:]
        if code[0] in {"R", "C"} or code[1] in {"R", "C"}:
            if index < len(entries):
                index += 1
        if code == "??":
            mapping[path] = "untracked"
        elif code.strip():
            mapping[path] = "tracked_dirty"
        else:
            mapping[path] = "tracked_clean"
    return mapping


def _scan_manifests(target: Path, managed_paths: set[str]) -> dict[str, Any]:
    status_map = _git_status_map(target)
    git_state = repository_state(target)
    found: dict[str, dict[str, Any]] = {}

    def inspect(rel: str) -> None:
        path = target / rel
        if not path.exists():
            return
        if path.is_dir():
            entry = {
                "path": rel,
                "kind": "directory",
                "sha256": None,
                "git_state": status_map.get(rel, "UNKNOWN" if not git_state["git_available"] else "tracked_clean"),
            }
        else:
            try:
                digest = _sha256_file(path)
            except OSError:
                digest = "UNKNOWN"
            entry = {
                "path": rel,
                "kind": "file",
                "sha256": digest,
                "git_state": status_map.get(rel, "UNKNOWN" if not git_state["git_available"] else "tracked_clean"),
            }
        found[rel] = entry

    for rel in _ROOT_MANIFEST_PATHS:
        inspect(rel)

    manifest_discovery_truncated = False
    discovered_count = 0
    for root, dirs, files in os.walk(target):
        rel_root = Path(root).relative_to(target).as_posix()
        if rel_root == ".":
            rel_root = ""
        depth = 0 if not rel_root else len(rel_root.split("/"))
        dirs[:] = sorted(
            directory
            for directory in dirs
            if directory not in _EXCLUDED_SCAN_DIRS
            and not (rel_root == "" and directory == ".alpha-wiki")  # explicit path handles config
            and not (rel_root == "" and directory in {"raw", "wiki"})
        )
        if depth >= 2:
            dirs[:] = []
        for filename in sorted(files):
            if filename not in _SCAN_MANIFEST_NAMES:
                continue
            rel = f"{rel_root}/{filename}" if rel_root else filename
            if rel in found or rel in managed_paths:
                continue
            if rel.startswith(("tests/fixtures/", "raw/", "wiki/")):
                continue
            discovered_count += 1
            if discovered_count > 100:
                manifest_discovery_truncated = True
                continue
            inspect(rel)
        if manifest_discovery_truncated:
            break

    return {
        "detected_manifests": [found[key] for key in sorted(found)],
        "scan_truncated": manifest_discovery_truncated,
    }


def _file_exists_rel(target: Path, rel: str) -> bool:
    try:
        return (target / rel).exists()
    except OSError:
        return False


def _planned_manifest_entries(
    target: Path,
    artifacts: Mapping[str, str],
    existing_manifest: Mapping[str, Any] | None,
) -> tuple[list[dict[str, Any]], dict[str, str], list[str], list[dict[str, str]]]:
    """Return (manifest entries, path actions, planned creates, preserved existing)."""
    existing_status: dict[str, str] = {}
    existing_hashes: dict[str, str] = {}
    if existing_manifest is not None:
        for entry in existing_manifest.get("managed_files", []):
            if isinstance(entry, Mapping) and isinstance(entry.get("path"), str):
                existing_status[entry["path"]] = str(entry.get("status", "generated"))
                existing_hashes[entry["path"]] = str(entry.get("sha256", ""))
    entries: list[dict[str, Any]] = []
    actions: dict[str, str] = {}
    planned_creates: list[str] = []
    preserved: list[dict[str, str]] = []
    for rel in sorted(artifacts):
        generated_hash = _sha256_text(artifacts[rel])
        path = target / rel
        if path.exists() and path.is_file():
            actual_hash = _sha256_file(path)
            recorded_status = existing_status.get(rel)
            if actual_hash == generated_hash and recorded_status != "preserved-existing":
                actions[rel] = "unchanged"
                entries.append({"path": rel, "sha256": generated_hash, "status": "generated"})
            else:
                actions[rel] = "preserve"
                preserved.append(
                    {
                        "path": rel,
                        "sha256": actual_hash,
                        "reason": "existing file preserved; never overwritten",
                    }
                )
                entries.append({"path": rel, "sha256": actual_hash, "status": "preserved-existing"})
        elif path.exists():
            actions[rel] = "preserve"
            preserved.append(
                {
                    "path": rel,
                    "sha256": "UNKNOWN",
                    "reason": "existing non-file path preserved; never overwritten",
                }
            )
            entries.append({"path": rel, "sha256": "UNKNOWN", "status": "preserved-existing"})
        else:
            actions[rel] = "create"
            planned_creates.append(rel)
            previous_status = existing_status.get(rel)
            entries.append(
                {
                    "path": rel,
                    "sha256": generated_hash,
                    "status": "preserved-existing" if previous_status == "preserved-existing" else "generated",
                }
            )
    return entries, actions, planned_creates, preserved


# ---------------------------------------------------------------------------
# Init and adopt operations
# ---------------------------------------------------------------------------


def _fresh_target_check(target: Path) -> bool:
    """Return True when path doesn't exist or is empty except for .git."""
    if not target.exists():
        return True
    if not target.is_dir():
        raise ProjectStandardError("target exists and is not a directory")
    entries = sorted(entry.name for entry in target.iterdir())
    return all(name == ".git" for name in entries)


def init_project(
    target: Path | str,
    *,
    project_id: str | None = None,
    name: str | None = None,
    repository_id: str | None = None,
    description: str = "",
    profile: str = "backend-hexagonal",
    database_profile: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Bootstrap a fresh project deterministically and idempotently."""
    target_path = Path(target).resolve()
    if target_path.exists() and not target_path.is_dir():
        raise ProjectStandardError("target exists and is not a directory")
    resolved_id = _validate_slug(project_id if project_id is not None else _slugify(target_path.name), "project_id")
    resolved_repo = _validate_slug(repository_id if repository_id is not None else resolved_id, "repository_id")
    resolved_name = _safe_text(name if name is not None else resolved_id.replace("-", " ").title(), "project name", max_length=300)
    if not isinstance(description, str) or len(description) > 1000 or _CONTROL_RE.search(description):
        raise ProfileError("description must be a short single-line string")
    if _looks_secret(description):
        raise ProfileError("description contains secret-like material")
    if profile not in PROFILES:
        raise ProfileError("profile must be one of: " + ", ".join(PROFILES))
    existing_manifest_path = target_path / MANAGED_MANIFEST
    manifest_present = existing_manifest_path.is_file()
    if not manifest_present and not _fresh_target_check(target_path):
        raise ProjectStandardError(
            "target is not empty and has no standard manifest; use 'adopt' to preserve existing files"
        )

    existing_paths = {
        rel
        for rel in _ROOT_MANIFEST_PATHS
        if target_path.exists() and (target_path / rel).exists()
    }
    if manifest_present:
        try:
            existing_manifest = _read_json_file(existing_manifest_path)
        except (OSError, ValueError) as exc:
            raise ProjectStandardError(f"existing manifest is unreadable: {exc}") from exc
        existing_paths.update(
            entry.get("path", "")
            for entry in existing_manifest.get("managed_files", [])
            if isinstance(entry, Mapping) and entry.get("path")
        )
    else:
        existing_manifest = None

    doc, artifacts = render_artifacts(
        project_id=resolved_id,
        name=resolved_name,
        repository_id=resolved_repo,
        description=description,
        profile=profile,
        database_profile=database_profile,
        mode="new-project",
        existing_paths=existing_paths,
    )
    entries, actions, planned_creates, preserved = _planned_manifest_entries(
        target_path, artifacts, existing_manifest
    )
    manifest_obj = _manifest_document(doc=doc, entries=entries)
    manifest_text = _json_text(manifest_obj)
    manifest_hash = _sha256_text(manifest_text)

    if manifest_present:
        try:
            current_manifest_text = existing_manifest_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ProjectStandardError(f"existing manifest is unreadable: {exc}") from exc
        # For an idempotent repeat, the existing manifest must match the expected manifest for generated files
        # and no existing project file may conflict with expected generated content.
        manifest_matches = current_manifest_text == manifest_text
        if manifest_matches and not planned_creates and not preserved:
            return {
                "schema": INIT_SCHEMA,
                "status": "UNCHANGED",
                "mode": "new-project",
                "changed": False,
                "created": [],
                "unchanged": sorted([*artifacts, MANAGED_MANIFEST]),
                "planned_creates": [],
                "preserved_existing": [],
                "manifest": {
                    "path": MANAGED_MANIFEST,
                    "schema": MANIFEST_SCHEMA,
                    "sha256": manifest_hash,
                    "status": "unchanged",
                },
                "profile": {"path": "alphadev.yaml", "sha256": _sha256_text(artifacts["alphadev.yaml"])},
                "roles": [role["id"] for role in doc["roles"]],
                "canons": [canon["id"] for canon in doc["canon_bindings"]],
                "integration_plan": {"gates": doc["ci"]["governance_gates"]},
                "repository": repository_state(target_path),
            }
        return {
            "schema": INIT_SCHEMA,
            "status": "CONFLICT",
            "mode": "new-project",
            "changed": False,
            "created": [],
            "unchanged": [],
            "planned_creates": planned_creates,
            "preserved_existing": preserved,
            "conflicts": [
                {
                    "path": MANAGED_MANIFEST if not manifest_matches else "alphadev.yaml",
                    "reason": "existing managed files or manifest differ; init never overwrites existing files",
                }
            ],
            "manifest": {
                "path": MANAGED_MANIFEST,
                "schema": MANIFEST_SCHEMA,
                "sha256": manifest_hash,
                "status": "drift",
            },
            "profile": {"path": "alphadev.yaml", "sha256": _sha256_text(artifacts["alphadev.yaml"])},
            "roles": [role["id"] for role in doc["roles"]],
            "canons": [canon["id"] for canon in doc["canon_bindings"]],
            "integration_plan": {"gates": doc["ci"]["governance_gates"]},
            "repository": repository_state(target_path),
        }

    if dry_run:
        return {
            "schema": INIT_SCHEMA,
            "status": "DRY_RUN",
            "mode": "new-project",
            "changed": False,
            "would_change": True,
            "created": [],
            "unchanged": [],
            "planned_creates": sorted([*artifacts, MANAGED_MANIFEST]),
            "preserved_existing": [],
            "manifest": {
                "path": MANAGED_MANIFEST,
                "schema": MANIFEST_SCHEMA,
                "sha256": manifest_hash,
                "status": "would-create",
            },
            "profile": {"path": "alphadev.yaml", "sha256": _sha256_text(artifacts["alphadev.yaml"])},
            "roles": [role["id"] for role in doc["roles"]],
            "canons": [canon["id"] for canon in doc["canon_bindings"]],
            "integration_plan": {"gates": doc["ci"]["governance_gates"]},
            "repository": repository_state(target_path) if target_path.exists() else {"git_available": False, "commit_sha": "UNKNOWN", "source_state": "UNKNOWN"},
        }

    target_path.mkdir(parents=True, exist_ok=True)
    created: list[str] = []
    for rel in sorted(artifacts):
        destination = target_path / rel
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            with destination.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(artifacts[rel])
        except FileExistsError as exc:
            raise ProjectStandardError(f"refusing to overwrite existing file: {rel}") from exc
        created.append(rel)
    manifest_path = target_path / MANAGED_MANIFEST
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with manifest_path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(manifest_text)
    except FileExistsError as exc:
        raise ProjectStandardError("refusing to overwrite existing manifest") from exc
    created.append(MANAGED_MANIFEST)
    return {
        "schema": INIT_SCHEMA,
        "status": "OK",
        "mode": "new-project",
        "changed": True,
        "created": sorted(created),
        "unchanged": [],
        "planned_creates": sorted(created),
        "preserved_existing": [],
        "manifest": {
            "path": MANAGED_MANIFEST,
            "schema": MANIFEST_SCHEMA,
            "sha256": manifest_hash,
            "status": "created",
        },
        "profile": {"path": "alphadev.yaml", "sha256": _sha256_text(artifacts["alphadev.yaml"])},
        "roles": [role["id"] for role in doc["roles"]],
        "canons": [canon["id"] for canon in doc["canon_bindings"]],
        "integration_plan": {"gates": doc["ci"]["governance_gates"]},
        "repository": repository_state(target_path),
    }


def adopt_project(
    target: Path | str,
    *,
    project_id: str | None = None,
    name: str | None = None,
    repository_id: str | None = None,
    description: str = "",
    profile: str = "backend-hexagonal",
    database_profile: str | None = None,
    write: bool = False,
) -> dict[str, Any]:
    """Plan or apply incremental adoption for an existing project (never overwrites)."""
    target_path = Path(target).resolve()
    if not target_path.exists() or not target_path.is_dir():
        raise ProjectStandardError("adopt target must be an existing directory")
    resolved_id = _validate_slug(project_id if project_id is not None else _slugify(target_path.name), "project_id")
    resolved_repo = _validate_slug(repository_id if repository_id is not None else resolved_id, "repository_id")
    resolved_name = _safe_text(name if name is not None else resolved_id.replace("-", " ").title(), "project name", max_length=300)
    if not isinstance(description, str) or len(description) > 1000 or _CONTROL_RE.search(description):
        raise ProfileError("description must be a short single-line string")
    if _looks_secret(description):
        raise ProfileError("description contains secret-like material")
    if profile not in PROFILES:
        raise ProfileError("profile must be one of: " + ", ".join(PROFILES))
    existing_manifest_path = target_path / MANAGED_MANIFEST
    manifest_present = existing_manifest_path.is_file()
    existing_manifest: dict[str, Any] | None = None
    if manifest_present:
        try:
            loaded = _read_json_file(existing_manifest_path)
            if not isinstance(loaded, dict):
                raise ValueError("manifest root must be an object")
            existing_manifest = loaded
        except (OSError, ValueError) as exc:
            raise ProjectStandardError(f"existing manifest is unreadable: {exc}") from exc

    existing_paths = {
        rel
        for rel in _ROOT_MANIFEST_PATHS
        if (target_path / rel).exists()
    }
    if existing_manifest is not None:
        existing_paths.update(
            entry.get("path", "")
            for entry in existing_manifest.get("managed_files", [])
            if isinstance(entry, Mapping) and entry.get("path")
        )
    doc, artifacts = render_artifacts(
        project_id=resolved_id,
        name=resolved_name,
        repository_id=resolved_repo,
        description=description,
        profile=profile,
        database_profile=database_profile,
        mode="existing-project-incremental",
        existing_paths=existing_paths,
    )
    entries, actions, planned_creates, preserved = _planned_manifest_entries(
        target_path, artifacts, existing_manifest
    )
    manifest_obj = _manifest_document(doc=doc, entries=entries)
    manifest_text = _json_text(manifest_obj)
    manifest_hash = _sha256_text(manifest_text)
    managed_paths = set(artifacts)
    scan = _scan_manifests(target_path, managed_paths)
    state = repository_state(target_path)

    # Existing manifest handling: deterministic computed manifest includes preserved existing entries
    # and generated entries (including missing generated files recorded earlier).
    manifest_drift = False
    if manifest_present:
        try:
            current_text = existing_manifest_path.read_text(encoding="utf-8")
        except OSError:
            current_text = ""
        manifest_drift = current_text != manifest_text
    planned_manifest_action = (
        "unchanged"
        if manifest_present and not manifest_drift
        else ("preserve-drift" if manifest_present and manifest_drift else "create")
    )
    if manifest_drift:
        planned_creates = [path for path in planned_creates]  # keep delta visible, no writes below

    preserved_entries = [
        {
            "path": item["path"],
            "reason": "existing managed path preserved; generated standard variant not applied",
            "conformance": "UNKNOWN",
        }
        for item in preserved
    ]
    unknown_paths: list[dict[str, str]] = list(preserved_entries)
    for manifest_entry in scan["detected_manifests"]:
        rel = manifest_entry["path"]
        if rel in managed_paths or rel in {item["path"] for item in preserved}:
            continue
        unknown_paths.append(
            {
                "path": rel,
                "reason": "detected existing manifest; commands/layout/profile conformance not inferred",
                "conformance": "UNKNOWN",
            }
        )
    if not state["git_available"] or state["source_state"] == "UNKNOWN":
        unknown_paths.append(
            {
                "path": ".",
                "reason": "git repository state is UNKNOWN; exact commit SHA cannot be bound",
                "conformance": "UNKNOWN",
            }
        )
    unknown_paths = sorted(unknown_paths, key=lambda item: (item["path"], item["reason"]))

    receipt: dict[str, Any] = {
        "schema": ADOPTION_SCHEMA,
        "status": "PLANNED" if not write else "APPLIED",
        "mode": "existing-project-incremental",
        "write": bool(write),
        "changed": False,
        "would_change": bool(planned_creates or planned_manifest_action == "create"),
        "target": state,
        "profile": {
            "path": "alphadev.yaml",
            "action": actions.get("alphadev.yaml", "create"),
            "candidate_sha256": _sha256_text(artifacts["alphadev.yaml"]),
            "profile_name": profile,
        },
        "scan": scan,
        "delta": {
            "planned_creates": sorted(planned_creates),
            "preserved_existing": preserved,
            "unchanged_managed": sorted(
                path for path, action in actions.items() if action == "unchanged"
            ),
            "conflicts": (
                [
                    {
                        "path": MANAGED_MANIFEST,
                        "reason": "existing manifest differs from computed state; never overwritten",
                    }
                ]
                if manifest_drift
                else []
            ),
            "missing_required_canons": [],
            "unknown_paths": unknown_paths,
        },
        "manifest": {
            "path": MANAGED_MANIFEST,
            "schema": MANIFEST_SCHEMA,
            "present": manifest_present,
            "action": planned_manifest_action,
            "candidate_sha256": manifest_hash,
            "drift": manifest_drift,
        },
        "actions": [
            {"path": path, "action": action}
            for path, action in sorted(actions.items())
        ],
        "created": [],
        "preserved_existing": preserved,
        "roles": [role["id"] for role in doc["roles"]],
        "canons": [canon["id"] for canon in doc["canon_bindings"]],
        "integration_plan": {"gates": doc["ci"]["governance_gates"]},
        "unknown_paths": unknown_paths,
    }

    if manifest_drift:
        receipt["status"] = "CONFLICT"
        return receipt

    if write:
        created: list[str] = []
        for rel in sorted(planned_creates):
            destination = target_path / rel
            if destination.exists():
                # Re-check immediately before writing; preserve existing files.
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            try:
                with destination.open("x", encoding="utf-8", newline="\n") as stream:
                    stream.write(artifacts[rel])
            except FileExistsError:
                continue
            created.append(rel)
        if not manifest_present:
            manifest_path = target_path / MANAGED_MANIFEST
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with manifest_path.open("x", encoding="utf-8", newline="\n") as stream:
                    stream.write(manifest_text)
            except FileExistsError:
                pass
            else:
                created.append(MANAGED_MANIFEST)
        receipt["created"] = sorted(created)
        receipt["changed"] = bool(created)
        receipt["status"] = "APPLIED" if created else "UNCHANGED"
        if created:
            receipt["manifest"]["action"] = "created" if MANAGED_MANIFEST in created else receipt["manifest"]["action"]
            receipt["manifest"]["sha256"] = manifest_hash
        receipt["target"] = repository_state(target_path)
    return receipt


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _expect_mapping(value: Any, field: str, errors: list[dict[str, str]], path: str) -> Mapping[str, Any] | None:
    if not isinstance(value, Mapping):
        errors.append(_safe_finding("FIELD_TYPE_INVALID", path, f"{field} must be an object"))
        return None
    return value


def _check_keys(
    mapping: Mapping[str, Any],
    field: str,
    expected: Sequence[str],
    errors: list[dict[str, str]],
    path: str,
    *,
    optional: Sequence[str] = (),
) -> None:
    required = set(expected)
    allowed = required | set(optional)
    present = set(mapping)
    unknown = sorted(present - allowed)
    missing = sorted(required - present)
    if unknown:
        errors.append(
            _safe_finding("PROFILE_UNKNOWN_FIELD", path, f"{field} has unknown field(s): {', '.join(unknown)}")
        )
    if missing:
        errors.append(
            _safe_finding("PROFILE_MISSING_FIELD", path, f"{field} missing field(s): {', '.join(missing)}")
        )


def _validate_string_list(
    value: Any,
    field: str,
    errors: list[dict[str, str]],
    path: str,
    *,
    allow_empty: bool = False,
) -> None:
    if not isinstance(value, list):
        errors.append(_safe_finding("FIELD_TYPE_INVALID", path, f"{field} must be an array"))
        return
    if not value and not allow_empty:
        errors.append(_safe_finding("FIELD_EMPTY", path, f"{field} must not be empty"))
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip() or len(item) > 300 or _CONTROL_RE.search(item):
            errors.append(_safe_finding("FIELD_VALUE_INVALID", path, f"{field}[{index}] must be non-empty single-line text"))
        elif _looks_secret(item):
            errors.append(_safe_finding("SECRET_LIKE_VALUE", path, f"{field}[{index}] contains secret-like material"))


def _validate_thresholds(
    value: Any,
    field: str,
    errors: list[dict[str, str]],
    path: str,
) -> dict[str, Any] | None:
    mapping = _expect_mapping(value, field, errors, path)
    if mapping is None:
        return None
    keys = ("line_minimum", "branch_minimum", "changed_lines_minimum", "regression_allowed")
    _check_keys(mapping, field, keys, errors, path)
    out: dict[str, Any] = {}
    for key in keys[:3]:
        item = mapping.get(key)
        if not _is_number(item) or not (0 <= float(item) <= 100):
            errors.append(_safe_finding("THRESHOLD_INVALID", path, f"{field}.{key} must be a number between 0 and 100"))
        else:
            out[key] = item
    regression = mapping.get("regression_allowed")
    if not isinstance(regression, bool):
        errors.append(_safe_finding("THRESHOLD_INVALID", path, f"{field}.regression_allowed must be a boolean"))
    else:
        out["regression_allowed"] = regression
    return out


def _validate_profile_document(profile: Any) -> tuple[list[dict[str, str]], list[dict[str, str]], dict[str, Any]]:
    """Validate profile schema constraints; returns (errors, warnings, normalized summary)."""
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    summary: dict[str, Any] = {}
    path = "alphadev.yaml"
    root = _expect_mapping(profile, "profile", errors, path)
    if root is None:
        return errors, warnings, summary
    _check_keys(root, "profile", SCHEMA_KEYS, errors, path)
    if root.get("schema_version") != SCHEMA_VERSION:
        errors.append(_safe_finding("PROFILE_SCHEMA_VERSION_INVALID", path, f"schema_version must be {SCHEMA_VERSION!r}"))
    if root.get("kind") != "engineering-profile":
        errors.append(_safe_finding("PROFILE_KIND_INVALID", path, "kind must be 'engineering-profile'"))

    standard = _expect_mapping(root.get("standard"), "standard", errors, path)
    if standard is not None:
        _check_keys(standard, "standard", ("id", "name", "version"), errors, path)
        if standard.get("id") != STANDARD_ID:
            errors.append(_safe_finding("STANDARD_ID_INVALID", path, f"standard.id must be {STANDARD_ID!r}"))
        if standard.get("name") != STANDARD_NAME:
            errors.append(_safe_finding("STANDARD_NAME_INVALID", path, f"standard.name must be {STANDARD_NAME!r}"))
        version = standard.get("version")
        if not isinstance(version, str) or not _SEMVER_RE.fullmatch(version):
            errors.append(_safe_finding("STANDARD_VERSION_INVALID", path, "standard.version must be SemVer X.Y.Z"))

    bootstrap = _expect_mapping(root.get("bootstrap"), "bootstrap", errors, path)
    if bootstrap is not None:
        _check_keys(
            bootstrap,
            "bootstrap",
            (
                "mode",
                "new_project_defaults",
                "existing_project_incremental",
                "managed_manifest",
                "managed_manifest_schema",
            ),
            errors,
            path,
        )
        mode = bootstrap.get("mode")
        if mode not in {"new-project", "existing-project-incremental"}:
            errors.append(_safe_finding("BOOTSTRAP_MODE_INVALID", path, "bootstrap.mode must be new-project or existing-project-incremental"))
        defaults = bootstrap.get("new_project_defaults")
        if isinstance(defaults, Mapping):
            _check_keys(defaults, "bootstrap.new_project_defaults", ("apply_profile_defaults", "generate_missing_managed_artifacts", "write_mode", "overwrite_existing", "delete_existing"), errors, path)
            expected = {
                "apply_profile_defaults": True,
                "generate_missing_managed_artifacts": True,
                "write_mode": "create-all-managed",
                "overwrite_existing": False,
                "delete_existing": False,
            }
            for key, value in expected.items():
                if defaults.get(key) != value:
                    errors.append(_safe_finding("BOOTSTRAP_POLICY_INVALID", path, f"bootstrap.new_project_defaults.{key} must be {value!r}"))
        else:
            errors.append(_safe_finding("FIELD_TYPE_INVALID", path, "bootstrap.new_project_defaults must be an object"))
        incremental = bootstrap.get("existing_project_incremental")
        if isinstance(incremental, Mapping):
            _check_keys(
                incremental,
                "bootstrap.existing_project_incremental",
                (
                    "scan_manifests_first",
                    "generate_missing_managed_artifacts_only",
                    "preserve_existing_files",
                    "require_explicit_write",
                    "overwrite_existing",
                    "delete_existing",
                    "unknown_paths",
                ),
                errors,
                path,
            )
            expected = {
                "scan_manifests_first": True,
                "generate_missing_managed_artifacts_only": True,
                "preserve_existing_files": True,
                "require_explicit_write": True,
                "overwrite_existing": False,
                "delete_existing": False,
                "unknown_paths": "report",
            }
            for key, value in expected.items():
                if incremental.get(key) != value:
                    errors.append(_safe_finding("BOOTSTRAP_POLICY_INVALID", path, f"bootstrap.existing_project_incremental.{key} must be {value!r}"))
        else:
            errors.append(_safe_finding("FIELD_TYPE_INVALID", path, "bootstrap.existing_project_incremental must be an object"))
        if bootstrap.get("managed_manifest") != MANAGED_MANIFEST:
            errors.append(_safe_finding("MANIFEST_PATH_INVALID", path, f"bootstrap.managed_manifest must be {MANAGED_MANIFEST!r}"))
        if bootstrap.get("managed_manifest_schema") != MANIFEST_SCHEMA:
            errors.append(_safe_finding("MANIFEST_SCHEMA_INVALID", path, f"bootstrap.managed_manifest_schema must be {MANIFEST_SCHEMA!r}"))

    project = _expect_mapping(root.get("project"), "project", errors, path)
    project_profile: str | None = None
    project_id: str | None = None
    repository_id: str | None = None
    if project is not None:
        _check_keys(project, "project", ("id", "name", "repository_id", "profile"), errors, path, optional=("description",))
        try:
            project_id = _validate_slug(project.get("id"), "project.id")
        except ProfileError as exc:
            errors.append(_safe_finding("PROJECT_ID_INVALID", path, str(exc)))
        try:
            repository_id = _validate_slug(project.get("repository_id"), "project.repository_id")
        except ProfileError as exc:
            errors.append(_safe_finding("PROJECT_ID_INVALID", path, str(exc)))
        try:
            _safe_text(project.get("name"), "project.name", max_length=300)
        except ProfileError as exc:
            errors.append(_safe_finding("PROJECT_NAME_INVALID", path, str(exc)))
        description = project.get("description", "")
        if not isinstance(description, str) or len(description) > 1000 or _CONTROL_RE.search(description):
            errors.append(_safe_finding("FIELD_VALUE_INVALID", path, "project.description must be a single-line string"))
        elif _looks_secret(description):
            errors.append(_safe_finding("SECRET_LIKE_VALUE", path, "project.description contains secret-like material"))
        project_profile = project.get("profile")
        if project_profile not in PROFILES:
            errors.append(_safe_finding("PROFILE_NAME_INVALID", path, "project.profile must be one of: " + ", ".join(PROFILES)))
            project_profile = None
        summary["project_id"] = project_id
        summary["repository_id"] = repository_id
        summary["profile"] = project_profile
        summary["bootstrap_mode"] = bootstrap.get("mode") if isinstance(bootstrap, Mapping) else None

    authority = _expect_mapping(root.get("authority"), "authority", errors, path)
    if authority is not None:
        _check_keys(
            authority,
            "authority",
            ("git_contracts_authoritative", "planning", "source_rules", "canon_revision_policy"),
            errors,
            path,
        )
        if authority.get("git_contracts_authoritative") is not True:
            errors.append(_safe_finding("AUTHORITY_INVALID", path, "authority.git_contracts_authoritative must be true"))
        planning = _expect_mapping(authority.get("planning"), "authority.planning", errors, path)
        if planning is not None:
            _check_keys(planning, "authority.planning", ("task_authority", "control_plane", "duplicate_task_manager", "rules"), errors, path)
            if planning.get("task_authority") != "x-plan":
                errors.append(_safe_finding("TASK_AUTHORITY_INVALID", path, "authority.planning.task_authority must be 'x-plan'"))
            if planning.get("duplicate_task_manager") is not False:
                errors.append(_safe_finding("DUPLICATE_TASK_MANAGER_FORBIDDEN", path, "authority.planning.duplicate_task_manager must be false"))
            try:
                _safe_text(planning.get("control_plane"), "authority.planning.control_plane", max_length=300)
            except ProfileError as exc:
                errors.append(_safe_finding("FIELD_VALUE_INVALID", path, str(exc)))
            _validate_string_list(planning.get("rules"), "authority.planning.rules", errors, path)
        _validate_string_list(authority.get("source_rules"), "authority.source_rules", errors, path)
        try:
            _safe_text(authority.get("canon_revision_policy"), "authority.canon_revision_policy")
        except ProfileError as exc:
            errors.append(_safe_finding("FIELD_VALUE_INVALID", path, str(exc)))

    architecture = _expect_mapping(root.get("architecture"), "architecture", errors, path)
    if architecture is not None:
        _check_keys(
            architecture,
            "architecture",
            (
                "policy_ref",
                "schema_version",
                "architecture_profile",
                "boundaries_doc",
                "overlay_mapping",
                "governance_validator",
                "rules",
            ),
            errors,
            path,
        )
        if architecture.get("policy_ref") != "architecture/profile.json":
            errors.append(_safe_finding("ARCHITECTURE_POLICY_REF_INVALID", path, "architecture.policy_ref must be 'architecture/profile.json'"))
        if architecture.get("schema_version") != "alphadev.engineering-architecture/1":
            errors.append(_safe_finding("ARCHITECTURE_SCHEMA_INVALID", path, "architecture.schema_version must be 'alphadev.engineering-architecture/1'"))
        arch_profile = architecture.get("architecture_profile")
        if arch_profile not in ARCHITECTURE_PROFILES:
            errors.append(_safe_finding("ARCHITECTURE_PROFILE_INVALID", path, "architecture.architecture_profile must be one of: " + ", ".join(ARCHITECTURE_PROFILES)))
        elif project_profile is not None and arch_profile != ARCHITECTURE_PROFILE_MAP[project_profile]:
            errors.append(
                _safe_finding(
                    "ARCHITECTURE_PROFILE_MAPPING_MISMATCH",
                    path,
                    f"profile {project_profile!r} maps to architecture profile {ARCHITECTURE_PROFILE_MAP[project_profile]!r}, got {arch_profile!r}",
                )
            )
        try:
            _safe_relpath(architecture.get("boundaries_doc"), "architecture.boundaries_doc")
        except ProfileError as exc:
            errors.append(_safe_finding("PATH_INVALID", path, str(exc)))
        overlay = _expect_mapping(architecture.get("overlay_mapping"), "architecture.overlay_mapping", errors, path)
        if overlay is not None:
            _check_keys(overlay, "architecture.overlay_mapping", ("overlay_refs", "layer_directories", "notes"), errors, path)
            refs = overlay.get("overlay_refs")
            if not isinstance(refs, list):
                errors.append(_safe_finding("FIELD_TYPE_INVALID", path, "architecture.overlay_mapping.overlay_refs must be an array"))
            else:
                for index, item in enumerate(refs):
                    try:
                        _safe_relpath(item, f"architecture.overlay_mapping.overlay_refs[{index}]")
                    except ProfileError as exc:
                        errors.append(_safe_finding("PATH_INVALID", path, str(exc)))
            layer_dirs = overlay.get("layer_directories")
            if not isinstance(layer_dirs, Mapping) or not layer_dirs:
                errors.append(_safe_finding("FIELD_TYPE_INVALID", path, "architecture.overlay_mapping.layer_directories must be a non-empty object"))
            else:
                for layer, values in layer_dirs.items():
                    if not isinstance(values, list) or not values:
                        errors.append(_safe_finding("FIELD_TYPE_INVALID", path, f"architecture.overlay_mapping.layer_directories.{layer} must be a non-empty array"))
                        continue
                    for index, item in enumerate(values):
                        try:
                            _safe_relpath(item, f"architecture.overlay_mapping.layer_directories.{layer}[{index}]")
                        except ProfileError as exc:
                            errors.append(_safe_finding("PATH_INVALID", path, str(exc)))
            try:
                _safe_text(overlay.get("notes"), "architecture.overlay_mapping.notes")
            except ProfileError as exc:
                errors.append(_safe_finding("FIELD_VALUE_INVALID", path, str(exc)))
        try:
            _safe_text(architecture.get("governance_validator"), "architecture.governance_validator", max_length=300)
        except ProfileError as exc:
            errors.append(_safe_finding("FIELD_VALUE_INVALID", path, str(exc)))
        _validate_string_list(architecture.get("rules"), "architecture.rules", errors, path)

    canons = root.get("canon_bindings")
    canon_ids: list[str] = []
    if not isinstance(canons, list) or not canons:
        errors.append(_safe_finding("CANON_BINDINGS_INVALID", path, "canon_bindings must be a non-empty array"))
    else:
        seen_paths: set[str] = set()
        for index, item in enumerate(canons):
            item_path = f"canon_bindings[{index}]"
            mapping = _expect_mapping(item, item_path, errors, path)
            if mapping is None:
                continue
            _check_keys(mapping, item_path, ("id", "path", "version", "required", "kind"), errors, path, optional=("description",))
            try:
                canon_id = _validate_slug(mapping.get("id"), f"{item_path}.id")
                if canon_id in canon_ids:
                    errors.append(_safe_finding("CANON_ID_DUPLICATE", path, f"duplicate canon binding id {canon_id!r}"))
                canon_ids.append(canon_id)
            except ProfileError as exc:
                errors.append(_safe_finding("CANON_BINDING_INVALID", path, str(exc)))
            try:
                rel = _safe_relpath(mapping.get("path"), f"{item_path}.path")
                if rel in seen_paths:
                    errors.append(_safe_finding("CANON_PATH_DUPLICATE", path, f"duplicate canon binding path {rel!r}"))
                seen_paths.add(rel)
            except ProfileError as exc:
                errors.append(_safe_finding("PATH_INVALID", path, str(exc)))
            try:
                _validate_version(mapping.get("version"), f"{item_path}.version")
            except ProfileError as exc:
                errors.append(_safe_finding("CANON_BINDING_INVALID", path, str(exc)))
            if not isinstance(mapping.get("required"), bool):
                errors.append(_safe_finding("CANON_BINDING_INVALID", path, f"{item_path}.required must be a boolean"))
            if mapping.get("kind") not in {
                "agents_standard",
                "architecture_profile",
                "architecture_boundaries",
                "contract_readme",
                "openapi_template",
                "event_schema_template",
                "database_design",
                "migration",
                "coverage_policy",
                "test_plan",
                "ci_gates",
                "roles_profile",
            }:
                errors.append(_safe_finding("CANON_BINDING_INVALID", path, f"{item_path}.kind is not a supported canon kind"))
            if "description" in mapping:
                try:
                    _safe_text(mapping.get("description"), f"{item_path}.description", max_length=300)
                except ProfileError as exc:
                    errors.append(_safe_finding("FIELD_VALUE_INVALID", path, str(exc)))
    summary["canon_ids"] = canon_ids

    contracts = _expect_mapping(root.get("contracts"), "contracts", errors, path)
    if contracts is not None:
        _check_keys(contracts, "contracts", ("authority", "registry_schema", "api", "events", "rules"), errors, path)
        if contracts.get("authority") != "git":
            errors.append(_safe_finding("CONTRACTS_AUTHORITY_INVALID", path, "contracts.authority must be 'git'"))
        if contracts.get("registry_schema") != "alphadev.canon-registry/1":
            errors.append(_safe_finding("CONTRACTS_SCHEMA_INVALID", path, "contracts.registry_schema must be 'alphadev.canon-registry/1'"))
        api = _expect_mapping(contracts.get("api"), "contracts.api", errors, path)
        if api is not None:
            api_keys = ("format", "version", "spec_path", "draft_template", "status", "breaking_change_policy", "rules")
            _check_keys(api, "contracts.api", api_keys, errors, path)
            if api.get("format") != "openapi":
                errors.append(_safe_finding("CONTRACT_API_FORMAT_INVALID", path, "contracts.api.format must be 'openapi'"))
            try:
                _safe_text(api.get("version"), "contracts.api.version", max_length=300)
            except ProfileError as exc:
                errors.append(_safe_finding("FIELD_VALUE_INVALID", path, str(exc)))
            for field in ("spec_path", "draft_template"):
                item = api.get(field)
                if item is not None:
                    try:
                        _safe_relpath(item, f"contracts.api.{field}")
                    except ProfileError as exc:
                        errors.append(_safe_finding("PATH_INVALID", path, str(exc)))
            status = api.get("status")
            if status not in {"draft", "active"}:
                errors.append(_safe_finding("CONTRACT_STATUS_INVALID", path, "contracts.api.status must be draft or active"))
            if status == "draft" and api.get("spec_path") is not None:
                errors.append(_safe_finding("DRAFT_CONTRACT_FAKE_SPEC", path, "draft API contract must not declare an active spec_path"))
            if status == "active" and not api.get("spec_path"):
                errors.append(_safe_finding("ACTIVE_CONTRACT_MISSING_PATH", path, "active API contract requires spec_path"))
            try:
                _safe_text(api.get("breaking_change_policy"), "contracts.api.breaking_change_policy")
            except ProfileError as exc:
                errors.append(_safe_finding("FIELD_VALUE_INVALID", path, str(exc)))
            _validate_string_list(api.get("rules"), "contracts.api.rules", errors, path)
        events = _expect_mapping(contracts.get("events"), "contracts.events", errors, path)
        if events is not None:
            events_keys = ("format", "schema_path", "draft_template", "status", "naming_policy", "rules")
            _check_keys(events, "contracts.events", events_keys, errors, path)
            if events.get("format") not in {"json-schema", "asyncapi"}:
                errors.append(_safe_finding("CONTRACT_EVENT_FORMAT_INVALID", path, "contracts.events.format must be json-schema or asyncapi"))
            for field in ("schema_path", "draft_template"):
                item = events.get(field)
                if item is not None:
                    try:
                        _safe_relpath(item, f"contracts.events.{field}")
                    except ProfileError as exc:
                        errors.append(_safe_finding("PATH_INVALID", path, str(exc)))
            status = events.get("status")
            if status not in {"draft", "active"}:
                errors.append(_safe_finding("CONTRACT_STATUS_INVALID", path, "contracts.events.status must be draft or active"))
            if status == "draft" and events.get("schema_path") is not None:
                errors.append(_safe_finding("DRAFT_CONTRACT_FAKE_SPEC", path, "draft event contract must not declare an active schema_path"))
            if status == "active" and not events.get("schema_path"):
                errors.append(_safe_finding("ACTIVE_CONTRACT_MISSING_PATH", path, "active event contract requires schema_path"))
            try:
                _safe_text(events.get("naming_policy"), "contracts.events.naming_policy")
            except ProfileError as exc:
                errors.append(_safe_finding("FIELD_VALUE_INVALID", path, str(exc)))
            _validate_string_list(events.get("rules"), "contracts.events.rules", errors, path)
        _validate_string_list(contracts.get("rules"), "contracts.rules", errors, path)

    database = _expect_mapping(root.get("database"), "database", errors, path)
    db_applicable: bool | None = None
    db_profile: str | None = None
    if database is not None:
        _check_keys(
            database,
            "database",
            ("applicable", "engine", "profile", "migrations_dir", "design_refs", "migration_rules", "rules", "validation_command"),
            errors,
            path,
        )
        applicable = database.get("applicable")
        if not isinstance(applicable, bool):
            errors.append(_safe_finding("DATABASE_PROFILE_INVALID", path, "database.applicable must be a boolean"))
        else:
            db_applicable = applicable
        db_profile = database.get("profile")
        if db_profile not in DATABASE_PROFILES:
            errors.append(_safe_finding("DATABASE_PROFILE_INVALID", path, "database.profile must be one of: " + ", ".join(DATABASE_PROFILES)))
        engine = database.get("engine")
        if engine not in {"postgresql", "none"}:
            errors.append(_safe_finding("DATABASE_PROFILE_INVALID", path, "database.engine must be postgresql or none"))
        if isinstance(applicable, bool) and db_profile in DATABASE_PROFILES:
            if applicable and (engine != "postgresql" or db_profile == "none"):
                errors.append(_safe_finding("DATABASE_PROFILE_INCONSISTENT", path, "applicable database requires engine postgresql and a non-none profile"))
            if not applicable and (engine != "none" or db_profile != "none"):
                errors.append(_safe_finding("DATABASE_PROFILE_INCONSISTENT", path, "non-applicable database requires engine none and profile none"))
        try:
            _safe_relpath(database.get("migrations_dir"), "database.migrations_dir")
        except ProfileError as exc:
            errors.append(_safe_finding("PATH_INVALID", path, str(exc)))
        refs = database.get("design_refs")
        if not isinstance(refs, list) or not refs:
            errors.append(_safe_finding("FIELD_TYPE_INVALID", path, "database.design_refs must be a non-empty array"))
        else:
            for index, item in enumerate(refs):
                try:
                    _safe_relpath(item, f"database.design_refs[{index}]")
                except ProfileError as exc:
                    errors.append(_safe_finding("PATH_INVALID", path, str(exc)))
        rules = _expect_mapping(database.get("migration_rules"), "database.migration_rules", errors, path)
        if rules is not None:
            rule_keys = (
                "filename_pattern",
                "revision_zero_pad",
                "require_contiguous_from_one",
                "require_unique_versions",
                "require_forward_order",
                "require_transaction_wrapper",
                "destructive_change_requires_approval",
                "destructive_change_approval_fields",
            )
            _check_keys(rules, "database.migration_rules", rule_keys, errors, path)
            try:
                _safe_text(rules.get("filename_pattern"), "database.migration_rules.filename_pattern")
            except ProfileError as exc:
                errors.append(_safe_finding("FIELD_VALUE_INVALID", path, str(exc)))
            pad = rules.get("revision_zero_pad")
            if not isinstance(pad, int) or isinstance(pad, bool) or not (1 <= pad <= 12):
                errors.append(_safe_finding("FIELD_VALUE_INVALID", path, "database.migration_rules.revision_zero_pad must be an integer 1..12"))
            for field in (
                "require_contiguous_from_one",
                "require_unique_versions",
                "require_forward_order",
                "require_transaction_wrapper",
                "destructive_change_requires_approval",
            ):
                if not isinstance(rules.get(field), bool):
                    errors.append(_safe_finding("FIELD_TYPE_INVALID", path, f"database.migration_rules.{field} must be a boolean"))
            fields = rules.get("destructive_change_approval_fields")
            if not isinstance(fields, list) or not fields or any(not isinstance(item, str) or not item.strip() for item in fields):
                errors.append(_safe_finding("FIELD_VALUE_INVALID", path, "database.migration_rules.destructive_change_approval_fields must be a non-empty string array"))
        _validate_string_list(database.get("rules"), "database.rules", errors, path)
        try:
            command = _safe_text(database.get("validation_command"), "database.validation_command")
            if "tools.database_governance" not in command:
                errors.append(_safe_finding("VALIDATOR_COMMAND_INVALID", path, "database.validation_command must reference tools.database_governance"))
        except ProfileError as exc:
            errors.append(_safe_finding("FIELD_VALUE_INVALID", path, str(exc)))

    quality = _expect_mapping(root.get("quality"), "quality", errors, path)
    thresholds_out: dict[str, Any] | None = None
    critical_out: dict[str, Any] | None = None
    legacy_applicable: bool | None = None
    if quality is not None:
        _check_keys(
            quality,
            "quality",
            (
                "thresholds",
                "critical_thresholds",
                "quality_receipt_schema",
                "coverage_receipt_schema",
                "coverage_policy_ref",
                "legacy_adoption",
                "rules",
            ),
            errors,
            path,
        )
        thresholds_out = _validate_thresholds(quality.get("thresholds"), "quality.thresholds", errors, path)
        critical_out = _validate_thresholds(quality.get("critical_thresholds"), "quality.critical_thresholds", errors, path)
        if thresholds_out and critical_out:
            for key in ("line_minimum", "branch_minimum", "changed_lines_minimum"):
                if key in thresholds_out and key in critical_out and critical_out[key] < thresholds_out[key]:
                    errors.append(_safe_finding("THRESHOLD_ORDER_INVALID", path, f"critical {key} must be >= base threshold"))
            if thresholds_out.get("regression_allowed") is False and critical_out.get("regression_allowed") is True:
                errors.append(_safe_finding("THRESHOLD_ORDER_INVALID", path, "critical regression policy cannot be laxer than base"))
        if quality.get("quality_receipt_schema") != "alpha-wiki.engineering-quality.v1":
            errors.append(_safe_finding("QUALITY_SCHEMA_INVALID", path, "quality.quality_receipt_schema must be 'alpha-wiki.engineering-quality.v1'"))
        if quality.get("coverage_receipt_schema") != "alphadev.coverage-receipt/1":
            errors.append(_safe_finding("QUALITY_SCHEMA_INVALID", path, "quality.coverage_receipt_schema must be 'alphadev.coverage-receipt/1'"))
        try:
            _safe_relpath(quality.get("coverage_policy_ref"), "quality.coverage_policy_ref")
        except ProfileError as exc:
            errors.append(_safe_finding("PATH_INVALID", path, str(exc)))
        legacy = _expect_mapping(quality.get("legacy_adoption"), "quality.legacy_adoption", errors, path)
        if legacy is not None:
            _check_keys(legacy, "quality.legacy_adoption", ("applicable", "allow_existing_debt", "baseline_required", "new_changed_lines_gated", "notes"), errors, path)
            app = legacy.get("applicable")
            if not isinstance(app, bool):
                errors.append(_safe_finding("LEGACY_ADOPTION_INVALID", path, "quality.legacy_adoption.applicable must be boolean"))
            else:
                legacy_applicable = app
                mode = bootstrap.get("mode") if isinstance(bootstrap, Mapping) else None
                if app != (mode == "existing-project-incremental"):
                    errors.append(_safe_finding("LEGACY_ADOPTION_MODE_MISMATCH", path, "legacy_adoption.applicable must match bootstrap.mode"))
            for field in ("allow_existing_debt", "baseline_required"):
                if not isinstance(legacy.get(field), bool):
                    errors.append(_safe_finding("LEGACY_ADOPTION_INVALID", path, f"quality.legacy_adoption.{field} must be boolean"))
                elif isinstance(app, bool) and legacy.get(field) != app:
                    errors.append(_safe_finding("LEGACY_ADOPTION_MODE_MISMATCH", path, f"quality.legacy_adoption.{field} must equal applicable"))
            if legacy.get("new_changed_lines_gated") is not True:
                errors.append(_safe_finding("LEGACY_ADOPTION_INVALID", path, "quality.legacy_adoption.new_changed_lines_gated must be true"))
            try:
                _safe_text(legacy.get("notes"), "quality.legacy_adoption.notes")
            except ProfileError as exc:
                errors.append(_safe_finding("FIELD_VALUE_INVALID", path, str(exc)))
        _validate_string_list(quality.get("rules"), "quality.rules", errors, path)

    testing = _expect_mapping(root.get("testing"), "testing", errors, path)
    required_command_ids: list[str] = []
    if testing is not None:
        _check_keys(testing, "testing", ("plan_ref", "required_commands", "rules"), errors, path)
        try:
            _safe_relpath(testing.get("plan_ref"), "testing.plan_ref")
        except ProfileError as exc:
            errors.append(_safe_finding("PATH_INVALID", path, str(exc)))
        commands = testing.get("required_commands")
        if not isinstance(commands, list) or not commands:
            errors.append(_safe_finding("REQUIRED_COMMANDS_INVALID", path, "testing.required_commands must be a non-empty array"))
        else:
            any_required = False
            for index, item in enumerate(commands):
                item_path = f"testing.required_commands[{index}]"
                mapping = _expect_mapping(item, item_path, errors, path)
                if mapping is None:
                    continue
                _check_keys(mapping, item_path, ("id", "command", "required"), errors, path)
                try:
                    command_id = _validate_slug(mapping.get("id"), f"{item_path}.id")
                    if command_id in required_command_ids:
                        errors.append(_safe_finding("REQUIRED_COMMAND_DUPLICATE", path, f"duplicate required command id {command_id!r}"))
                    required_command_ids.append(command_id)
                except ProfileError as exc:
                    errors.append(_safe_finding("REQUIRED_COMMAND_INVALID", path, str(exc)))
                try:
                    _safe_text(mapping.get("command"), f"{item_path}.command", max_length=1000)
                except ProfileError as exc:
                    errors.append(_safe_finding("FIELD_VALUE_INVALID", path, str(exc)))
                if not isinstance(mapping.get("required"), bool):
                    errors.append(_safe_finding("REQUIRED_COMMAND_INVALID", path, f"{item_path}.required must be boolean"))
                elif mapping.get("required"):
                    any_required = True
            if not any_required:
                errors.append(_safe_finding("REQUIRED_COMMANDS_INVALID", path, "at least one required command must be required: true"))
        _validate_string_list(testing.get("rules"), "testing.rules", errors, path)

    coverage = _expect_mapping(root.get("coverage"), "coverage", errors, path)
    if coverage is not None:
        _check_keys(
            coverage,
            "coverage",
            (
                "receipt_schema",
                "policy_ref",
                "report_formats",
                "required_metrics",
                "changed_lines_source",
                "exact_source_sha",
                "missing_data_policy",
                "report_command",
                "validation_command",
            ),
            errors,
            path,
        )
        if coverage.get("receipt_schema") != "alphadev.coverage-receipt/1":
            errors.append(_safe_finding("COVERAGE_SCHEMA_INVALID", path, "coverage.receipt_schema must be 'alphadev.coverage-receipt/1'"))
        try:
            _safe_relpath(coverage.get("policy_ref"), "coverage.policy_ref")
        except ProfileError as exc:
            errors.append(_safe_finding("PATH_INVALID", path, str(exc)))
        formats = coverage.get("report_formats")
        if not isinstance(formats, list) or not formats or any(item not in COVERAGE_REPORT_FORMATS for item in formats):
            errors.append(_safe_finding("COVERAGE_FORMAT_INVALID", path, "coverage.report_formats must use supported native formats"))
        metrics = coverage.get("required_metrics")
        if not isinstance(metrics, list) or not metrics or any(item not in REQUIRED_METRICS for item in metrics):
            errors.append(_safe_finding("COVERAGE_METRICS_INVALID", path, "coverage.required_metrics must use line, branch and changed_lines"))
        if coverage.get("changed_lines_source") not in {"git_diff", "unified_diff", "none"}:
            errors.append(_safe_finding("FIELD_VALUE_INVALID", path, "coverage.changed_lines_source is invalid"))
        if coverage.get("exact_source_sha") is not True:
            errors.append(_safe_finding("COVERAGE_SHA_POLICY_INVALID", path, "coverage.exact_source_sha must be true"))
        if coverage.get("missing_data_policy") != "UNKNOWN":
            errors.append(_safe_finding("COVERAGE_UNKNOWN_POLICY_INVALID", path, "coverage.missing_data_policy must be 'UNKNOWN'"))
        for field in ("report_command", "validation_command"):
            try:
                command = _safe_text(coverage.get(field), f"coverage.{field}", max_length=1000)
                if field == "validation_command" and "tools.coverage_governance" not in command:
                    errors.append(_safe_finding("VALIDATOR_COMMAND_INVALID", path, "coverage.validation_command must reference tools.coverage_governance"))
            except ProfileError as exc:
                errors.append(_safe_finding("FIELD_VALUE_INVALID", path, str(exc)))

    security = _expect_mapping(root.get("security"), "security", errors, path)
    if security is not None:
        _check_keys(
            security,
            "security",
            ("secrets_in_repository", "secret_scan_required", "network_in_tests", "provider_call_policy", "rules"),
            errors,
            path,
        )
        if security.get("secrets_in_repository") is not False:
            errors.append(_safe_finding("SECURITY_POLICY_INVALID", path, "security.secrets_in_repository must be false"))
        if security.get("secret_scan_required") is not True:
            errors.append(_safe_finding("SECURITY_POLICY_INVALID", path, "security.secret_scan_required must be true"))
        if security.get("network_in_tests") is not False:
            errors.append(_safe_finding("SECURITY_POLICY_INVALID", path, "security.network_in_tests must be false"))
        try:
            _safe_text(security.get("provider_call_policy"), "security.provider_call_policy")
        except ProfileError as exc:
            errors.append(_safe_finding("FIELD_VALUE_INVALID", path, str(exc)))
        _validate_string_list(security.get("rules"), "security.rules", errors, path)

    ci = _expect_mapping(root.get("ci"), "ci", errors, path)
    gate_validators: list[str] = []
    if ci is not None:
        _check_keys(
            ci,
            "ci",
            (
                "provider",
                "github_adapter",
                "gate_config_ref",
                "flow",
                "governance_gates",
                "one_build_per_exact_sha",
                "manual_protected_deploy_only",
                "no_duplicate_deploy_routes",
                "rules",
            ),
            errors,
            path,
        )
        if ci.get("provider") != "gitlab-first":
            errors.append(_safe_finding("CI_PROVIDER_INVALID", path, "ci.provider must be 'gitlab-first'"))
        if ci.get("github_adapter") not in {"optional", "not-configured"}:
            errors.append(_safe_finding("CI_PROVIDER_INVALID", path, "ci.github_adapter must be optional or not-configured"))
        try:
            _safe_relpath(ci.get("gate_config_ref"), "ci.gate_config_ref")
        except ProfileError as exc:
            errors.append(_safe_finding("PATH_INVALID", path, str(exc)))
        flow = ci.get("flow")
        if not isinstance(flow, list) or not all(item in CI_FLOW for item in flow):
            errors.append(_safe_finding("CI_FLOW_INVALID", path, "ci.flow contains unsupported stages"))
        for field in ("one_build_per_exact_sha", "manual_protected_deploy_only", "no_duplicate_deploy_routes"):
            if ci.get(field) is not True:
                errors.append(_safe_finding("CI_POLICY_INVALID", path, f"ci.{field} must be true"))
        gates = ci.get("governance_gates")
        if not isinstance(gates, list) or not gates:
            errors.append(_safe_finding("CI_GATES_INVALID", path, "ci.governance_gates must be a non-empty array"))
        else:
            seen_gate_ids: set[str] = set()
            for index, item in enumerate(gates):
                item_path = f"ci.governance_gates[{index}]"
                mapping = _expect_mapping(item, item_path, errors, path)
                if mapping is None:
                    continue
                _check_keys(mapping, item_path, ("id", "validator", "command", "required", "applicable", "stage"), errors, path, optional=("condition_path",))
                try:
                    gate_id = _validate_slug(mapping.get("id"), f"{item_path}.id")
                    if gate_id in seen_gate_ids:
                        errors.append(_safe_finding("CI_GATE_DUPLICATE", path, f"duplicate gate id {gate_id!r}"))
                    seen_gate_ids.add(gate_id)
                except ProfileError as exc:
                    errors.append(_safe_finding("CI_GATE_INVALID", path, str(exc)))
                validator = mapping.get("validator")
                if validator not in VALIDATORS:
                    errors.append(_safe_finding("CI_GATE_INVALID", path, f"{item_path}.validator is not a known AlphaDev validator"))
                else:
                    if validator not in gate_validators:
                        gate_validators.append(validator)
                try:
                    command = _safe_text(mapping.get("command"), f"{item_path}.command", max_length=1000)
                    if validator in VALIDATORS and f"python3 -m {validator}" not in command:
                        errors.append(_safe_finding("VALIDATOR_COMMAND_INVALID", path, f"{item_path}.command must reference python3 -m {validator}"))
                except ProfileError as exc:
                    errors.append(_safe_finding("FIELD_VALUE_INVALID", path, str(exc)))
                if not isinstance(mapping.get("required"), bool):
                    errors.append(_safe_finding("CI_GATE_INVALID", path, f"{item_path}.required must be boolean"))
                if not isinstance(mapping.get("applicable"), bool):
                    errors.append(_safe_finding("CI_GATE_INVALID", path, f"{item_path}.applicable must be boolean"))
                if mapping.get("stage") not in {"validate", "test", "build", "verify", "release", "receipt"}:
                    errors.append(_safe_finding("CI_GATE_INVALID", path, f"{item_path}.stage is invalid"))
                if "condition_path" in mapping:
                    try:
                        _safe_relpath(mapping.get("condition_path"), f"{item_path}.condition_path")
                    except ProfileError as exc:
                        errors.append(_safe_finding("PATH_INVALID", path, str(exc)))
                if isinstance(applicable := mapping.get("applicable"), bool):
                    if mapping.get("validator") == "tools.database_governance" and db_applicable is not None:
                        if applicable != db_applicable:
                            errors.append(_safe_finding("CI_DATABASE_GATE_MISMATCH", path, "database gate applicability must match database.applicable"))
                    condition = mapping.get("condition_path")
                    if applicable and isinstance(condition, str):
                        # Condition existence is checked against target separately; structure only here.
                        pass
            missing_validators = [validator for validator in VALIDATORS if validator not in gate_validators]
            if missing_validators:
                errors.append(
                    _safe_finding(
                        "CI_VALIDATOR_MISSING",
                        path,
                        "ci.governance_gates must reference validators: " + ", ".join(missing_validators),
                    )
                )
        _validate_string_list(ci.get("rules"), "ci.rules", errors, path)
    summary["gate_validators"] = sorted(gate_validators)

    acceptance = _expect_mapping(root.get("acceptance"), "acceptance", errors, path)
    if acceptance is not None:
        _check_keys(
            acceptance,
            "acceptance",
            ("task_authority", "lifecycle", "verification_states", "quality_receipt_schema", "evidence", "rules"),
            errors,
            path,
        )
        if acceptance.get("task_authority") != "x-plan":
            errors.append(_safe_finding("ACCEPTANCE_AUTHORITY_INVALID", path, "acceptance.task_authority must be 'x-plan'"))
        if acceptance.get("lifecycle") != list(LIFECYCLE_STATES):
            errors.append(_safe_finding("ACCEPTANCE_LIFECYCLE_INVALID", path, "acceptance.lifecycle must match the standard X-Plan lifecycle"))
        if acceptance.get("verification_states") != list(VERIFICATION_STATES):
            errors.append(_safe_finding("ACCEPTANCE_VERIFICATION_INVALID", path, "acceptance.verification_states must match the standard verification states"))
        if acceptance.get("quality_receipt_schema") != "alpha-wiki.engineering-quality.v1":
            errors.append(_safe_finding("ACCEPTANCE_SCHEMA_INVALID", path, "acceptance.quality_receipt_schema must be 'alpha-wiki.engineering-quality.v1'"))
        evidence = _expect_mapping(acceptance.get("evidence"), "acceptance.evidence", errors, path)
        if evidence is not None:
            _check_keys(evidence, "acceptance.evidence", ("mode", "exact_sha_required", "unknown_is_not_zero", "separate_surfaces", "rules"), errors, path)
            if evidence.get("mode") != "exact-sha-refs":
                errors.append(_safe_finding("ACCEPTANCE_EVIDENCE_INVALID", path, "acceptance.evidence.mode must be 'exact-sha-refs'"))
            for field in ("exact_sha_required", "unknown_is_not_zero", "separate_surfaces"):
                if evidence.get(field) is not True:
                    errors.append(_safe_finding("ACCEPTANCE_EVIDENCE_INVALID", path, f"acceptance.evidence.{field} must be true"))
            _validate_string_list(evidence.get("rules"), "acceptance.evidence.rules", errors, path)
        _validate_string_list(acceptance.get("rules"), "acceptance.rules", errors, path)

    roles = root.get("roles")
    role_ids: list[str] = []
    if not isinstance(roles, list):
        errors.append(_safe_finding("ROLES_INVALID", path, "roles must be an array of nine roles"))
    else:
        if len(roles) != 9:
            errors.append(_safe_finding("ROLES_INVALID", path, f"roles must contain exactly 9 role mappings, got {len(roles)}"))
        for index, item in enumerate(roles):
            item_path = f"roles[{index}]"
            mapping = _expect_mapping(item, item_path, errors, path)
            if mapping is None:
                continue
            _check_keys(mapping, item_path, ("id", "title", "responsibility", "required", "mandatory_for_profiles", "profile_ref"), errors, path)
            role_id = mapping.get("id")
            if role_id not in ROLE_IDS:
                errors.append(_safe_finding("ROLE_ID_INVALID", path, f"{item_path}.id is not a standard role id"))
            else:
                if role_id in role_ids:
                    errors.append(_safe_finding("ROLE_DUPLICATE", path, f"duplicate role id {role_id!r}"))
                role_ids.append(role_id)
                if mapping.get("title") != ROLE_TITLES[role_id]:
                    errors.append(_safe_finding("ROLE_TITLE_INVALID", path, f"{item_path}.title must be {ROLE_TITLES[role_id]!r}"))
                if mapping.get("profile_ref") != f"agents/roles.json#{role_id}":
                    errors.append(_safe_finding("ROLE_PROFILE_REF_INVALID", path, f"{item_path}.profile_ref must be 'agents/roles.json#{role_id}'"))
            try:
                _safe_text(mapping.get("title"), f"{item_path}.title", max_length=300)
                _safe_text(mapping.get("responsibility"), f"{item_path}.responsibility", max_length=300)
            except ProfileError as exc:
                errors.append(_safe_finding("FIELD_VALUE_INVALID", path, str(exc)))
            required = mapping.get("required")
            if not isinstance(required, bool):
                errors.append(_safe_finding("ROLE_INVALID", path, f"{item_path}.required must be boolean"))
            mandatory_profiles = mapping.get("mandatory_for_profiles")
            if not isinstance(mandatory_profiles, list) or any(item not in PROFILES for item in mandatory_profiles):
                errors.append(_safe_finding("ROLE_INVALID", path, f"{item_path}.mandatory_for_profiles must use valid profiles"))
            elif isinstance(required, bool):
                if required and project_profile is not None and project_profile not in mandatory_profiles:
                    errors.append(
                        _safe_finding(
                            "ROLE_MANDATORY_MISMATCH",
                            path,
                            f"{item_path}.required is true but project profile {project_profile!r} is not in mandatory_for_profiles",
                        )
                    )
                if role_id == "growth-seo" and project_profile == "public-web":
                    if not required or "public-web" not in mandatory_profiles:
                        errors.append(
                            _safe_finding(
                                "PUBLIC_WEB_SEO_ROLE_REQUIRED",
                                path,
                                "public-web profile requires the Growth/SEO role as mandatory",
                            )
                        )
        missing_roles = [role_id for role_id in ROLE_IDS if role_id not in role_ids]
        if missing_roles:
            errors.append(_safe_finding("ROLE_MISSING", path, "missing standard role(s): " + ", ".join(missing_roles)))
        if project_profile == "public-web":
            seo = next((item for item in roles if isinstance(item, Mapping) and item.get("id") == "growth-seo"), None)
            if not (isinstance(seo, Mapping) and seo.get("required") is True):
                if not any(f["code"] == "PUBLIC_WEB_SEO_ROLE_REQUIRED" for f in errors):
                    errors.append(_safe_finding("PUBLIC_WEB_SEO_ROLE_REQUIRED", path, "public-web profile requires the Growth/SEO role as mandatory"))
    summary["role_ids"] = role_ids
    summary["thresholds"] = thresholds_out
    summary["critical_thresholds"] = critical_out
    summary["database_applicable"] = db_applicable
    summary["database_profile"] = db_profile
    summary["legacy_applicable"] = legacy_applicable
    summary["required_command_ids"] = required_command_ids
    return errors, warnings, summary


def _validate_profile_against_target(
    target: Path,
    profile: Any,
    summary: Mapping[str, Any],
) -> tuple[list[dict[str, str]], list[dict[str, str]], dict[str, Any]]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    refs: dict[str, Any] = {
        "canons": [],
        "architecture": {},
        "roles": {},
        "gates": {},
        "quality": {},
    }
    if not isinstance(profile, Mapping):
        return errors, warnings, refs
    project_profile = summary.get("profile")
    project_id = summary.get("project_id")
    repository_id = summary.get("repository_id")

    def check_relative_file(rel: Any, field: str, *, required: bool = True) -> str | None:
        try:
            rel_path = _safe_relpath(rel, field)
        except ProfileError as exc:
            errors.append(_safe_finding("PATH_INVALID", "alphadev.yaml", str(exc)))
            return None
        path = target / rel_path
        if not path.is_file():
            if required:
                errors.append(_safe_finding("REQUIRED_REFERENCE_MISSING", rel_path, f"{field} references missing file"))
            else:
                warnings.append(_safe_finding("OPTIONAL_REFERENCE_MISSING", rel_path, f"{field} references missing optional file", severity="WARNING"))
            return None
        return rel_path

    # Canon bindings: existence and hashes
    canons = profile.get("canon_bindings")
    if isinstance(canons, list):
        for item in canons:
            if not isinstance(item, Mapping):
                continue
            rel_path = check_relative_file(item.get("path"), "canon_bindings.path", required=bool(item.get("required")))
            exists = rel_path is not None
            refs["canons"].append(
                {
                    "id": item.get("id"),
                    "path": item.get("path"),
                    "version": item.get("version"),
                    "kind": item.get("kind"),
                    "required": item.get("required"),
                    "exists": exists,
                    "sha256": _sha256_file(target / rel_path) if exists and rel_path else None,
                }
            )

    # Architecture profile compatibility and cross-check
    architecture = profile.get("architecture")
    if isinstance(architecture, Mapping):
        policy_rel = check_relative_file(architecture.get("policy_ref"), "architecture.policy_ref")
        if policy_rel:
            policy_path = target / policy_rel
            try:
                policy_doc = _read_json_file(policy_path)
            except (OSError, ValueError) as exc:
                errors.append(_safe_finding("ARCHITECTURE_PROFILE_INVALID", policy_rel, f"invalid architecture profile JSON: {exc}"))
                policy_doc = None
            if isinstance(policy_doc, dict):
                compatible = True
                try:
                    from tools import architecture_governance as _ag  # type: ignore
                except Exception:
                    try:
                        from . import architecture_governance as _ag  # type: ignore
                    except Exception:
                        _ag = None
                if _ag is not None:
                    try:
                        _ag.validate_profile(policy_doc)
                    except Exception as exc:
                        compatible = False
                        errors.append(_safe_finding("ARCHITECTURE_PROFILE_INVALID", policy_rel, f"architecture profile rejected: {exc}"))
                else:
                    required_keys = {
                        "schema_version", "profile", "project_id", "repository_id", "layers",
                        "allowed_dependencies", "forbidden_imports", "forbidden_boundaries",
                        "cycles_policy", "domain_isolation", "exceptions", "validation_method",
                        "enforcement_level",
                    }
                    missing = sorted(required_keys - set(policy_doc))
                    if missing:
                        compatible = False
                        errors.append(_safe_finding("ARCHITECTURE_PROFILE_INVALID", policy_rel, "missing keys: " + ", ".join(missing)))
                if policy_doc.get("schema_version") != "alphadev.engineering-architecture/1":
                    errors.append(_safe_finding("ARCHITECTURE_PROFILE_INVALID", policy_rel, "architecture schema_version mismatch"))
                expected_arch = architecture.get("architecture_profile")
                if policy_doc.get("profile") != expected_arch:
                    errors.append(_safe_finding("ARCHITECTURE_PROFILE_MISMATCH", policy_rel, "architecture profile name does not match alphadev.yaml"))
                if project_id and policy_doc.get("project_id") != project_id:
                    errors.append(_safe_finding("ARCHITECTURE_PROJECT_MISMATCH", policy_rel, "architecture project_id does not match project.id"))
                if repository_id and policy_doc.get("repository_id") != repository_id:
                    errors.append(_safe_finding("ARCHITECTURE_REPO_MISMATCH", policy_rel, "architecture repository_id does not match project.repository_id"))
                refs["architecture"] = {
                    "path": policy_rel,
                    "exists": True,
                    "sha256": _sha256_file(policy_path),
                    "valid": compatible,
                    "profile": policy_doc.get("profile"),
                    "schema_version": policy_doc.get("schema_version"),
                }
            else:
                refs["architecture"] = {"path": policy_rel, "exists": policy_path.is_file(), "valid": False}
        boundaries_rel = check_relative_file(architecture.get("boundaries_doc"), "architecture.boundaries_doc")
        if boundaries_rel and not refs["architecture"]:
            refs["architecture"] = {"path": policy_rel, "exists": False, "valid": False}

    # Contracts references
    contracts = profile.get("contracts")
    if isinstance(contracts, Mapping):
        api = contracts.get("api")
        if isinstance(api, Mapping):
            if api.get("spec_path"):
                check_relative_file(api.get("spec_path"), "contracts.api.spec_path")
            if api.get("draft_template"):
                template_rel = check_relative_file(api.get("draft_template"), "contracts.api.draft_template")
                if template_rel and api.get("status") == "draft":
                    try:
                        text = (target / template_rel).read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        text = ""
                    if "DRAFT" not in text.upper() or "TODO" not in text.upper():
                        warnings.append(
                            _safe_finding(
                                "DRAFT_TEMPLATE_NOT_MARKED",
                                template_rel,
                                "draft template should clearly include DRAFT and TODO markers",
                                severity="WARNING",
                            )
                        )
        events = contracts.get("events")
        if isinstance(events, Mapping):
            if events.get("schema_path"):
                check_relative_file(events.get("schema_path"), "contracts.events.schema_path")
            if events.get("draft_template"):
                template_rel = check_relative_file(events.get("draft_template"), "contracts.events.draft_template")
                if template_rel and events.get("status") == "draft":
                    try:
                        text = (target / template_rel).read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        text = ""
                    if "DRAFT" not in text.upper() or "TODO" not in text.upper():
                        warnings.append(
                            _safe_finding(
                                "DRAFT_TEMPLATE_NOT_MARKED",
                                template_rel,
                                "draft template should clearly include DRAFT and TODO markers",
                                severity="WARNING",
                            )
                        )

    # Database design refs and migrations dir
    database = profile.get("database")
    if isinstance(database, Mapping):
        refs_list = database.get("design_refs")
        if isinstance(refs_list, list):
            for index, rel in enumerate(refs_list):
                check_relative_file(rel, f"database.design_refs[{index}]")
        migrations_rel = None
        try:
            migrations_rel = _safe_relpath(database.get("migrations_dir"), "database.migrations_dir")
        except ProfileError:
            pass
        if migrations_rel:
            migrations_path = target / migrations_rel
            if not migrations_path.is_dir():
                errors.append(_safe_finding("REQUIRED_REFERENCE_MISSING", migrations_rel, "database.migrations_dir directory is missing"))
            else:
                migration_files = sorted(path.name for path in migrations_path.iterdir() if path.is_file() and path.suffix == ".sql")
                refs["database"] = {
                    "applicable": database.get("applicable"),
                    "profile": database.get("profile"),
                    "migrations_dir": migrations_rel,
                    "migration_count": len(migration_files),
                }

    # Quality coverage policy cross-check
    quality = profile.get("quality")
    if isinstance(quality, Mapping):
        coverage_rel = check_relative_file(quality.get("coverage_policy_ref"), "quality.coverage_policy_ref")
        if coverage_rel:
            policy_path = target / coverage_rel
            try:
                policy_doc = _read_json_file(policy_path)
            except (OSError, ValueError) as exc:
                errors.append(_safe_finding("COVERAGE_POLICY_INVALID", coverage_rel, f"invalid coverage policy JSON: {exc}"))
                policy_doc = None
            if isinstance(policy_doc, dict):
                canonical = None
                try:
                    from tools import coverage_governance as _cg  # type: ignore
                except Exception:
                    try:
                        from . import coverage_governance as _cg  # type: ignore
                    except Exception:
                        _cg = None
                if _cg is not None:
                    try:
                        canonical = _cg.normalize_policy(policy_doc)
                    except Exception as exc:
                        errors.append(_safe_finding("COVERAGE_POLICY_INVALID", coverage_rel, f"coverage policy rejected: {exc}"))
                if canonical is None:
                    canonical = policy_doc
                thresholds = quality.get("thresholds")
                policy_thresholds = canonical.get("thresholds") if isinstance(canonical, Mapping) else None
                if isinstance(thresholds, Mapping) and isinstance(policy_thresholds, Mapping):
                    for key in ("line_minimum", "branch_minimum", "changed_lines_minimum", "regression_allowed"):
                        if policy_thresholds.get(key) != thresholds.get(key):
                            errors.append(
                                _safe_finding(
                                    "COVERAGE_POLICY_THRESHOLD_MISMATCH",
                                    coverage_rel,
                                    f"coverage policy threshold {key} does not match quality.thresholds",
                                )
                            )
                refs["quality"] = {
                    "coverage_policy_ref": coverage_rel,
                    "sha256": _sha256_file(policy_path),
                    "thresholds": policy_thresholds,
                }

    # Testing plan cross-check
    testing = profile.get("testing")
    if isinstance(testing, Mapping):
        plan_rel = check_relative_file(testing.get("plan_ref"), "testing.plan_ref")
        if plan_rel:
            try:
                plan_doc = _read_json_file(target / plan_rel)
            except (OSError, ValueError) as exc:
                errors.append(_safe_finding("TEST_PLAN_INVALID", plan_rel, f"invalid test plan JSON: {exc}"))
                plan_doc = None
            if isinstance(plan_doc, dict):
                if plan_doc.get("schema") != TEST_PLAN_SCHEMA:
                    errors.append(_safe_finding("TEST_PLAN_INVALID", plan_rel, f"test plan schema must be {TEST_PLAN_SCHEMA!r}"))
                if plan_doc.get("required_commands") != testing.get("required_commands"):
                    errors.append(_safe_finding("TEST_PLAN_DRIFT", plan_rel, "test plan required_commands does not match alphadev.yaml"))

    # Coverage reporting cross-check
    coverage = profile.get("coverage")
    if isinstance(coverage, Mapping):
        policy_rel = check_relative_file(coverage.get("policy_ref"), "coverage.policy_ref")
        try:
            command = coverage.get("validation_command")
            if isinstance(command, str) and "tools.coverage_governance" not in command:
                errors.append(_safe_finding("VALIDATOR_COMMAND_INVALID", "alphadev.yaml", "coverage.validation_command must reference tools.coverage_governance"))
        except Exception:
            pass

    # CI gates config cross-check
    ci = profile.get("ci")
    if isinstance(ci, Mapping):
        gate_rel = check_relative_file(ci.get("gate_config_ref"), "ci.gate_config_ref")
        if gate_rel:
            gate_path = target / gate_rel
            try:
                gate_doc = _read_json_file(gate_path)
            except (OSError, ValueError) as exc:
                errors.append(_safe_finding("CI_GATES_INVALID", gate_rel, f"invalid CI gate config JSON: {exc}"))
                gate_doc = None
            if isinstance(gate_doc, dict):
                if gate_doc.get("schema") != CI_GATES_SCHEMA:
                    errors.append(_safe_finding("CI_GATES_INVALID", gate_rel, f"CI gate config schema must be {CI_GATES_SCHEMA!r}"))
                gates = ci.get("governance_gates")
                if isinstance(gates, list):
                    gate_doc_list = gate_doc.get("governance_gates")
                    expected_pairs = [
                        (item.get("id"), item.get("command"))
                        for item in gates
                        if isinstance(item, Mapping)
                    ]
                    actual_pairs = [
                        (item.get("id"), item.get("command"))
                        for item in gate_doc_list
                        if isinstance(item, Mapping)
                    ] if isinstance(gate_doc_list, list) else []
                    if expected_pairs != actual_pairs:
                        errors.append(_safe_finding("CI_GATES_DRIFT", gate_rel, "CI gate config does not match alphadev.yaml governance_gates"))
                    for item in gates:
                        if not isinstance(item, Mapping):
                            continue
                        validator = item.get("validator")
                        if validator in VALIDATORS:
                            command = item.get("command")
                            if not isinstance(command, str) or f"python3 -m {validator}" not in command:
                                errors.append(_safe_finding("VALIDATOR_COMMAND_INVALID", "alphadev.yaml", f"gate {item.get('id')} command must reference python3 -m {validator}"))
                        condition = item.get("condition_path")
                        applicable = item.get("applicable")
                        if isinstance(condition, str) and isinstance(applicable, bool):
                            try:
                                condition_rel = _safe_relpath(condition, "ci.governance_gates.condition_path")
                            except ProfileError:
                                condition_rel = None
                            if condition_rel:
                                condition_exists = (target / condition_rel).exists()
                                if applicable and not condition_exists:
                                    errors.append(
                                        _safe_finding(
                                            "CI_GATE_CONDITION_MISSING",
                                            condition_rel,
                                            f"gate {item.get('id')} is applicable but condition path is missing",
                                        )
                                    )
                                if not applicable and condition_exists:
                                    warnings.append(
                                        _safe_finding(
                                            "CI_GATE_CONDITION_PRESENT",
                                            condition_rel,
                                            f"gate {item.get('id')} is marked not applicable but condition path exists",
                                            severity="WARNING",
                                        )
                                    )
                    refs["gates"] = {
                        "path": gate_rel,
                        "sha256": _sha256_file(gate_path),
                        "gate_ids": [item.get("id") for item in gates if isinstance(item, Mapping)],
                        "validators": sorted({str(item.get("validator")) for item in gates if isinstance(item, Mapping)}),
                    }

    # Roles file cross-check
    roles = profile.get("roles")
    if isinstance(roles, list):
        roles_ref_rel = None
        for item in roles:
            if isinstance(item, Mapping) and isinstance(item.get("profile_ref"), str):
                ref = item["profile_ref"]
                if "#" in ref:
                    roles_ref_rel = ref.split("#", 1)[0]
                    break
        if roles_ref_rel:
            roles_rel = check_relative_file(roles_ref_rel, "roles.profile_ref")
            if roles_rel:
                try:
                    roles_doc = _read_json_file(target / roles_rel)
                except (OSError, ValueError) as exc:
                    errors.append(_safe_finding("ROLES_PROFILE_INVALID", roles_rel, f"invalid roles JSON: {exc}"))
                    roles_doc = None
                if isinstance(roles_doc, dict):
                    if roles_doc.get("schema") != ROLES_SCHEMA:
                        errors.append(_safe_finding("ROLES_PROFILE_INVALID", roles_rel, f"roles profile schema must be {ROLES_SCHEMA!r}"))
                    if roles_doc.get("profile") != project_profile:
                        errors.append(_safe_finding("ROLES_PROFILE_MISMATCH", roles_rel, "roles profile does not match project profile"))
                    doc_roles = roles_doc.get("roles")
                    if not isinstance(doc_roles, list) or len(doc_roles) != 9:
                        errors.append(_safe_finding("ROLES_PROFILE_INVALID", roles_rel, "roles profile must contain nine roles"))
                    else:
                        doc_by_id = {
                            item.get("id"): item for item in doc_roles if isinstance(item, Mapping)
                        }
                        if sorted(doc_by_id) != sorted(ROLE_IDS):
                            errors.append(_safe_finding("ROLES_PROFILE_INVALID", roles_rel, "roles profile role ids do not match standard roles"))
                        for role in roles:
                            if not isinstance(role, Mapping) or role.get("id") not in doc_by_id:
                                continue
                            doc_role = doc_by_id[role["id"]]
                            expected_required = role.get("required")
                            if doc_role.get("required_for_project") != expected_required:
                                errors.append(
                                    _safe_finding(
                                        "ROLES_PROFILE_MISMATCH",
                                        roles_rel,
                                        f"role {role['id']} required_for_project does not match alphadev.yaml",
                                    )
                                )
                            if doc_role.get("title") != role.get("title"):
                                errors.append(_safe_finding("ROLES_PROFILE_MISMATCH", roles_rel, f"role {role['id']} title mismatch"))
                        seo = doc_by_id.get("growth-seo")
                        if project_profile == "public-web" and not (
                            isinstance(seo, Mapping) and seo.get("required_for_project") is True
                        ):
                            errors.append(_safe_finding("PUBLIC_WEB_SEO_ROLE_REQUIRED", roles_rel, "public-web roles profile must require growth-seo"))
                        refs["roles"] = {
                            "path": roles_rel,
                            "sha256": _sha256_file(target / roles_rel),
                            "count": len(doc_roles),
                            "ids": [item.get("id") for item in doc_roles if isinstance(item, Mapping)],
                            "seo_required": bool(seo.get("required_for_project")) if isinstance(seo, Mapping) else False,
                        }
                    for error in validate_role_standard(roles_doc):
                        errors.append(_safe_finding("ROLES_STANDARD_INVALID", roles_rel, error))
                    if project_profile is not None:
                        expected_roles = _roles_document(project_profile)
                        if roles_doc != expected_roles:
                            errors.append(
                                _safe_finding(
                                    "ROLES_PROFILE_DRIFT",
                                    roles_rel,
                                    "roles profile differs from generator output (tools.role_standard + tools.project_standard)",
                                )
                            )
                    policy = roles_doc.get("model_policy")
                    registry_ref = MODEL_REGISTRY_REL
                    if isinstance(policy, Mapping):
                        raw_registry_ref = policy.get("model_registry_ref", MODEL_REGISTRY_REL)
                        try:
                            registry_ref = _safe_relpath(raw_registry_ref, "roles.model_policy.model_registry_ref")
                        except ProfileError as exc:
                            errors.append(_safe_finding("MODEL_REGISTRY_REF_INVALID", roles_rel, str(exc)))
                            registry_ref = None
                    if registry_ref:
                        registry_path = target / registry_ref
                        if not registry_path.is_file():
                            errors.append(
                                _safe_finding(
                                    "MODEL_REGISTRY_MISSING",
                                    registry_ref,
                                    "model registry referenced by roles profile is missing",
                                )
                            )
                        else:
                            try:
                                registry_doc = _read_json_file(registry_path)
                            except (OSError, ValueError) as exc:
                                errors.append(
                                    _safe_finding("MODEL_REGISTRY_INVALID", registry_ref, f"invalid model registry JSON: {exc}")
                                )
                                registry_doc = None
                            if isinstance(registry_doc, dict):
                                if registry_doc != model_registry():
                                    errors.append(
                                        _safe_finding(
                                            "MODEL_REGISTRY_DRIFT",
                                            registry_ref,
                                            "model registry differs from tools.role_standard.model_registry() generator output",
                                        )
                                    )
                                for error in validate_model_registry(registry_doc):
                                    errors.append(_safe_finding("MODEL_REGISTRY_INVALID", registry_ref, error))
                                refs["model_registry"] = {
                                    "path": registry_ref,
                                    "sha256": _sha256_file(registry_path),
                                    "status": registry_doc.get("status"),
                                }
    summary["architecture_refs"] = refs["architecture"]
    return errors, warnings, refs


def _manifest_validation(target: Path) -> tuple[list[dict[str, str]], list[dict[str, str]], dict[str, Any]]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    manifest_path = target / MANAGED_MANIFEST
    info: dict[str, Any] = {
        "path": MANAGED_MANIFEST,
        "present": manifest_path.is_file(),
        "schema": None,
        "status": "MISSING",
        "managed_count": 0,
        "generated_count": 0,
        "preserved_count": 0,
        "drifted_paths": [],
    }
    if not manifest_path.is_file():
        errors.append(_safe_finding("MANIFEST_MISSING", MANAGED_MANIFEST, "managed manifest is missing"))
        return errors, warnings, info
    try:
        doc = _read_json_file(manifest_path)
    except (OSError, ValueError) as exc:
        errors.append(_safe_finding("MANIFEST_INVALID", MANAGED_MANIFEST, f"manifest is invalid JSON: {exc}"))
        info["status"] = "INVALID"
        return errors, warnings, info
    if not isinstance(doc, dict):
        errors.append(_safe_finding("MANIFEST_INVALID", MANAGED_MANIFEST, "manifest root must be an object"))
        info["status"] = "INVALID"
        return errors, warnings, info
    info["schema"] = doc.get("schema")
    if doc.get("schema") != MANIFEST_SCHEMA:
        errors.append(_safe_finding("MANIFEST_INVALID", MANAGED_MANIFEST, f"manifest schema must be {MANIFEST_SCHEMA!r}"))
    entries = doc.get("managed_files")
    if not isinstance(entries, list):
        errors.append(_safe_finding("MANIFEST_INVALID", MANAGED_MANIFEST, "manifest managed_files must be an array"))
        info["status"] = "INVALID"
        return errors, warnings, info
    drifted: list[str] = []
    for entry in entries:
        if not isinstance(entry, Mapping) or not isinstance(entry.get("path"), str):
            errors.append(_safe_finding("MANIFEST_INVALID", MANAGED_MANIFEST, "manifest entry is malformed"))
            continue
        rel = entry["path"]
        status = entry.get("status")
        expected_hash = entry.get("sha256")
        try:
            rel_path = _safe_relpath(rel, "manifest.managed_files.path")
        except ProfileError as exc:
            errors.append(_safe_finding("MANIFEST_INVALID", MANAGED_MANIFEST, str(exc)))
            continue
        path = target / rel_path
        if status == "generated":
            info["generated_count"] += 1
            if not path.is_file():
                errors.append(_safe_finding("MANIFEST_MANAGED_FILE_MISSING", rel_path, "managed generated file is missing"))
                drifted.append(rel_path)
            elif not isinstance(expected_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
                errors.append(_safe_finding("MANIFEST_INVALID", MANAGED_MANIFEST, f"invalid sha256 for {rel_path}"))
            else:
                actual = _sha256_file(path)
                if actual != expected_hash:
                    warnings.append(
                        _safe_finding(
                            "MANIFEST_HASH_DRIFT",
                            rel_path,
                            "file hash differs from generated manifest; existing file is preserved, not overwritten",
                            severity="WARNING",
                        )
                    )
                    drifted.append(rel_path)
        elif status == "preserved-existing":
            info["preserved_count"] += 1
            if not path.exists():
                warnings.append(
                    _safe_finding(
                        "MANIFEST_PRESERVED_FILE_MISSING",
                        rel_path,
                        "previously preserved existing path is missing",
                        severity="WARNING",
                    )
                )
                drifted.append(rel_path)
            elif path.is_file() and isinstance(expected_hash, str) and re.fullmatch(r"[0-9a-f]{64}", expected_hash):
                if _sha256_file(path) != expected_hash:
                    warnings.append(
                        _safe_finding(
                            "MANIFEST_PRESERVED_HASH_CHANGED",
                            rel_path,
                            "preserved existing file changed since adoption; conformance remains UNKNOWN",
                            severity="WARNING",
                        )
                    )
                    drifted.append(rel_path)
        else:
            errors.append(_safe_finding("MANIFEST_INVALID", MANAGED_MANIFEST, f"unknown status for {rel_path}"))
    info["managed_count"] = len(entries)
    info["drifted_paths"] = sorted(set(drifted))
    info["manifest_sha256"] = _sha256_file(manifest_path)
    info["status"] = "DRIFT" if drifted else "MATCH"
    return errors, warnings, info


def _load_profile_from_target(target: Path, profile_path: str = "alphadev.yaml") -> tuple[Any, str | None, dict[str, Any]]:
    try:
        rel = _safe_relpath(profile_path, "profile_path")
    except ProfileError as exc:
        raise ProfileError(str(exc)) from exc
    path = target / rel
    if not path.is_file():
        raise ProfileError(f"profile not found: {rel}")
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ProfileError(f"cannot read profile {rel}: {exc}") from exc
    try:
        profile = parse_yaml_document(raw)
    except YamlSubsetError as exc:
        raise ProfileError(str(exc)) from exc
    return profile, _sha256_text(raw), {"path": rel, "sha256": _sha256_text(raw)}


def validate_project(target: Path | str, *, profile_path: str = "alphadev.yaml") -> dict[str, Any]:
    """Validate profile schema constraints and cross-check target references."""
    target_path = Path(target).resolve()
    if not target_path.is_dir():
        raise ProjectStandardError("validate target must be an existing directory")
    state = repository_state(target_path)
    findings: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    profile_sha256: str | None = None
    profile_ref = {"path": profile_path, "sha256": None}
    summary: dict[str, Any] = {}
    refs: dict[str, Any] = {"canons": [], "architecture": {}, "roles": {}, "gates": {}, "quality": {}}
    profile: Any = None
    try:
        profile, profile_sha256, profile_ref = _load_profile_from_target(target_path, profile_path)
    except ProfileError as exc:
        findings.append(_safe_finding("PROFILE_INVALID", profile_path, str(exc)))
    if profile is not None:
        schema_errors, schema_warnings, summary = _validate_profile_document(profile)
        findings.extend(schema_errors)
        warnings.extend(schema_warnings)
        if not schema_errors or isinstance(profile, Mapping):
            ref_errors, ref_warnings, refs = _validate_profile_against_target(
                target_path, profile, summary
            )
            findings.extend(ref_errors)
            warnings.extend(ref_warnings)
    manifest_errors, manifest_warnings, manifest_info = _manifest_validation(target_path)
    findings.extend(manifest_errors)
    warnings.extend(manifest_warnings)
    findings = sorted({(item["code"], item["path"], item["message"]): item for item in findings}.values(), key=lambda item: (item["severity"], item["code"], item["path"], item["message"]))
    warnings = sorted({(item["code"], item["path"], item["message"]): item for item in warnings}.values(), key=lambda item: (item["code"], item["path"], item["message"]))
    status = "PASS" if not findings else "FAIL"
    checks = [
        {"id": "profile_schema", "status": "PASS" if not [f for f in findings if f["code"].startswith(("PROFILE_", "FIELD_", "STANDARD_", "BOOTSTRAP_", "AUTHORITY_", "TASK_", "DUPLICATE_", "ARCHITECTURE_", "CANON_", "CONTRACT_", "DATABASE_", "THRESHOLD_", "LEGACY_", "QUALITY_", "REQUIRED_", "COVERAGE_", "SECURITY_", "CI_", "ACCEPTANCE_", "ROLE_", "PUBLIC_WEB_", "SECRET_", "PROJECT_", "DRAFT_", "ACTIVE_", "GATE_"))] else "FAIL", "detail": "profile schema and cross-reference validation"},
        {"id": "manifest", "status": "PASS" if manifest_info["status"] in {"MATCH", "DRIFT"} and not manifest_errors else "FAIL", "detail": f"manifest status={manifest_info['status']}"},
    ]
    receipt = {
        "schema": VALIDATION_SCHEMA,
        "status": status,
        "standard": {"id": STANDARD_ID, "name": STANDARD_NAME, "version": STANDARD_VERSION},
        "profile": profile_ref,
        "profile_sha256": profile_sha256,
        "project": {
            "id": summary.get("project_id"),
            "repository_id": summary.get("repository_id"),
            "profile": summary.get("profile"),
            "bootstrap_mode": summary.get("bootstrap_mode"),
        },
        "repository": state,
        "references": refs,
        "manifest": manifest_info,
        "findings": findings,
        "warnings": warnings,
        "checks": checks,
    }
    return receipt


# ---------------------------------------------------------------------------
# Context rendering
# ---------------------------------------------------------------------------


def render_context(target: Path | str, *, profile_path: str = "alphadev.yaml") -> dict[str, Any]:
    """Emit a compact canonical-aware context payload (no repo dump/secrets)."""
    target_path = Path(target).resolve()
    receipt = validate_project(target_path, profile_path=profile_path)
    if receipt["status"] != "PASS":
        codes = ", ".join(sorted({item["code"] for item in receipt["findings"]}))
        raise ProjectStandardError(f"cannot render context: profile validation failed ({codes})")
    profile, profile_sha256, profile_ref = _load_profile_from_target(target_path, profile_path)
    assert isinstance(profile, Mapping)
    manifest_path = target_path / MANAGED_MANIFEST
    manifest_sha256 = _sha256_file(manifest_path) if manifest_path.is_file() else None
    architecture_ref = receipt["references"].get("architecture", {})
    canons = receipt["references"].get("canons", [])
    quality = profile.get("quality", {})
    coverage_rel = quality.get("coverage_policy_ref") if isinstance(quality, Mapping) else None
    coverage_sha = None
    if isinstance(coverage_rel, str):
        try:
            policy_path = target_path / _safe_relpath(coverage_rel, "quality.coverage_policy_ref")
            if policy_path.is_file():
                coverage_sha = _sha256_file(policy_path)
        except ProfileError:
            coverage_sha = None
    roles_ref = receipt["references"].get("roles") or {}
    roles_doc: dict[str, Any] = {}
    roles_rel = roles_ref.get("path") if isinstance(roles_ref, Mapping) else None
    if isinstance(roles_rel, str):
        try:
            loaded_roles = _read_json_file(target_path / _safe_relpath(roles_rel, "roles.profile_ref"))
            if isinstance(loaded_roles, dict):
                roles_doc = loaded_roles
        except (ProfileError, OSError, ValueError):
            roles_doc = {}
    model_policy = roles_doc.get("model_policy") if isinstance(roles_doc.get("model_policy"), Mapping) else {}
    registry_rel = model_policy.get("model_registry_ref", MODEL_REGISTRY_REL)
    try:
        registry_rel = _safe_relpath(registry_rel, "roles.model_policy.model_registry_ref")
    except ProfileError:
        registry_rel = MODEL_REGISTRY_REL
    registry_path = target_path / registry_rel
    registry_sha = _sha256_file(registry_path) if registry_path.is_file() else None
    role_library = roles_doc.get("role_library") if isinstance(roles_doc.get("role_library"), list) else []
    team_profiles = roles_doc.get("team_profiles") if isinstance(roles_doc.get("team_profiles"), list) else []
    level_rows = roles_doc.get("responsibility_levels") if isinstance(roles_doc.get("responsibility_levels"), list) else []
    context = {
        "schema": CONTEXT_SCHEMA,
        "standard": {
            "id": STANDARD_ID,
            "name": STANDARD_NAME,
            "version": STANDARD_VERSION,
            "profile_schema": SCHEMA_VERSION,
        },
        "repository": {
            "git_available": receipt["repository"]["git_available"],
            "commit_sha": receipt["repository"]["commit_sha"],
            "branch": receipt["repository"]["branch"],
            "dirty": receipt["repository"]["dirty"],
            "source_state": receipt["repository"]["source_state"],
        },
        "project": {
            "id": profile["project"]["id"],
            "name": profile["project"]["name"],
            "repository_id": profile["project"]["repository_id"],
            "profile": profile["project"]["profile"],
        },
        "authority": {
            "git_contracts_authoritative": profile["authority"]["git_contracts_authoritative"],
            "task_authority": profile["authority"]["planning"]["task_authority"],
            "control_plane": profile["authority"]["planning"]["control_plane"],
            "duplicate_task_manager": profile["authority"]["planning"]["duplicate_task_manager"],
        },
        "profile_ref": {"path": profile_ref["path"], "sha256": profile_sha256},
        "manifest_ref": {"path": MANAGED_MANIFEST, "sha256": manifest_sha256},
        "architecture_ref": {
            "path": profile["architecture"]["policy_ref"],
            "sha256": architecture_ref.get("sha256"),
            "profile": profile["architecture"]["architecture_profile"],
            "boundaries_doc": profile["architecture"]["boundaries_doc"],
        },
        "canon_refs": [
            {
                "id": item.get("id"),
                "path": item.get("path"),
                "version": item.get("version"),
                "kind": item.get("kind"),
                "required": item.get("required"),
                "exists": item.get("exists"),
                "sha256": item.get("sha256"),
            }
            for item in canons
        ],
        "required_gates": [
            {
                "id": gate.get("id"),
                "validator": gate.get("validator"),
                "command": gate.get("command"),
                "required": gate.get("required"),
                "applicable": gate.get("applicable"),
                "stage": gate.get("stage"),
            }
            for gate in profile["ci"]["governance_gates"]
        ],
        "roles": [
            {
                "id": role.get("id"),
                "title": role.get("title"),
                "required": role.get("required"),
                "mandatory_for_profiles": role.get("mandatory_for_profiles"),
                "profile_ref": role.get("profile_ref"),
            }
            for role in profile["roles"]
        ],
        "role_standard": {
            "schema": roles_doc.get("role_standard_schema"),
            "responsibility_levels": [
                row.get("id") for row in level_rows if isinstance(row, Mapping)
            ],
            "role_library_count": len(role_library),
            "team_profiles": team_profiles,
            "model_policy": dict(model_policy) if isinstance(model_policy, Mapping) else {},
            "model_registry_ref": {
                "path": registry_rel,
                "sha256": registry_sha,
            },
        },
        "quality": {
            "thresholds": quality.get("thresholds"),
            "legacy_adoption": quality.get("legacy_adoption"),
            "coverage_policy_ref": {
                "path": coverage_rel,
                "sha256": coverage_sha,
            },
        },
        "acceptance": {
            "task_authority": profile["acceptance"]["task_authority"],
            "lifecycle": profile["acceptance"]["lifecycle"],
            "verification_states": profile["acceptance"]["verification_states"],
            "quality_receipt_schema": profile["acceptance"]["quality_receipt_schema"],
            "evidence_mode": profile["acceptance"]["evidence"]["mode"],
        },
        "validation": {
            "status": receipt["status"],
            "warnings": len(receipt["warnings"]),
        },
        "context_limits": {
            "repo_dump": False,
            "file_contents_included": False,
            "secrets_included": False,
        },
    }
    rendered = _canonical_json(context)
    if _looks_secret(rendered):
        raise ProjectStandardError("refusing to render context: secret-like material detected")
    return context


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _add_common_project_args(parser: argparse.ArgumentParser, *, profile_default: str = "backend-hexagonal") -> None:
    parser.add_argument("--target", required=True, help="Project directory path")
    parser.add_argument("--project-id", default=None, help="Stable project id (default derived from target basename)")
    parser.add_argument("--name", default=None, help="Human-readable project name")
    parser.add_argument("--repository-id", default=None, help="Stable repository id (default project id)")
    parser.add_argument("--description", default="", help="Short project description")
    parser.add_argument(
        "--profile",
        choices=list(PROFILES),
        default=profile_default,
        help="Engineering profile (default: backend-hexagonal)",
    )
    parser.add_argument(
        "--database-profile",
        choices=list(DATABASE_PROFILES),
        default=None,
        help="Database governance profile (default: generic-postgres for backend-hexagonal, none otherwise)",
    )
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON (default)")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.project_standard",
        description=(
            "AlphaDev unified engineering standard bootstrap, adoption, validation and context rendering "
            f"({STANDARD_ID} {STANDARD_VERSION})."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    init_parser = sub.add_parser("init", help="Initialize a fresh project with managed engineering-standard artifacts")
    _add_common_project_args(init_parser)
    init_parser.add_argument("--dry-run", action="store_true", help="Emit the plan without writing files")

    adopt_parser = sub.add_parser("adopt", help="Plan/apply incremental adoption for an existing project")
    _add_common_project_args(adopt_parser)
    adopt_parser.add_argument("--write", action="store_true", help="Create missing managed artifacts only; never overwrite/delete")
    adopt_parser.add_argument("--dry-run", action="store_true", help="Explicit dry-run (default without --write)")

    validate_parser = sub.add_parser("validate", help="Validate profile schema constraints and target references")
    validate_parser.add_argument("--target", required=True, help="Project directory path")
    validate_parser.add_argument("--profile", dest="profile_path", default="alphadev.yaml", help="Relative profile path")

    context_parser = sub.add_parser("render-context", help="Emit canonical-aware context refs/hashes/gates/roles")
    context_parser.add_argument("--target", required=True, help="Project directory path")
    context_parser.add_argument("--profile", dest="profile_path", default="alphadev.yaml", help="Relative profile path")
    return parser


def _print_json(payload: Mapping[str, Any]) -> None:
    sys.stdout.write(_json_text(payload))


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if args.command == "init":
            payload = init_project(
                args.target,
                project_id=args.project_id,
                name=args.name,
                repository_id=args.repository_id,
                description=args.description,
                profile=args.profile,
                database_profile=args.database_profile,
                dry_run=args.dry_run,
            )
            _print_json(payload)
            return 0 if payload["status"] in {"OK", "UNCHANGED", "DRY_RUN"} else 1
        if args.command == "adopt":
            payload = adopt_project(
                args.target,
                project_id=args.project_id,
                name=args.name,
                repository_id=args.repository_id,
                description=args.description,
                profile=args.profile,
                database_profile=args.database_profile,
                write=bool(args.write and not args.dry_run),
            )
            _print_json(payload)
            return 0 if payload["status"] in {"PLANNED", "APPLIED", "UNCHANGED"} else 1
        if args.command == "validate":
            payload = validate_project(args.target, profile_path=args.profile_path)
            _print_json(payload)
            return 0 if payload["status"] == "PASS" else 1
        if args.command == "render-context":
            payload = render_context(args.target, profile_path=args.profile_path)
            _print_json(payload)
            return 0
    except ProjectStandardError as exc:
        _print_json(
            {
                "schema": VALIDATION_SCHEMA,
                "status": "FAIL",
                "error": type(exc).__name__,
                "message": str(exc),
            }
        )
        return 2
    except OSError as exc:
        _print_json(
            {
                "schema": VALIDATION_SCHEMA,
                "status": "FAIL",
                "error": "OSError",
                "message": str(exc),
            }
        )
        return 2
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
