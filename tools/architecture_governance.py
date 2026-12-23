"""Read-only architecture governance validator for AlphaDev V4 (AD-01-ARCH).

The module validates a versioned architecture profile against a repository using a
static import graph. It uses only the Python standard library, performs no network
access, writes no files unless the CLI is given an explicit ``--out`` path, and
never embeds credentials or host absolute paths in receipts.

Profiles are JSON (``alphadev.engineering-architecture/1``); YAML profiles are
accepted only when the optional ``yaml`` module is installed, with a clear error
when it is unavailable. Validation receipts bind the result to the exact Git
HEAD SHA (or explicit ``UNKNOWN``), observed UTC time, profile digest, source
tree digest, deterministic findings and scoped approved exceptions.
"""

from __future__ import annotations

import argparse
import ast
import datetime
import fnmatch
import hashlib
import importlib
import json
import os
import posixpath
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

SCHEMA_VERSION = "alphadev.engineering-architecture/1"
TOOL_NAME = "architecture_governance"
TOOL_VERSION = "1.0.0"

DEFAULT_PROFILE = "backend-hexagonal"
PROFILES = ("backend-hexagonal", "frontend", "documentation", "utility")
LAYERS = ("domain", "application", "ports", "adapters", "composition")
LANGUAGES = ("python", "javascript", "typescript")
STATUSES = ("PASS", "FAIL", "PARTIAL", "BLOCKED", "NOT_RUN", "UNKNOWN")
ENFORCEMENT_LEVELS = ("blocking", "advisory")
CYCLE_POLICIES = ("forbid", "allow")
CYCLE_SCOPES = ("module", "layer")
VALIDATION_METHODS = ("static-import-graph",)

DEFAULT_EXCLUDES = (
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
)

NON_WAIVABLE_CODES = frozenset(
    {
        "SOURCE_SHA_UNKNOWN",
        "SOURCE_STATE_UNKNOWN",
        "SOURCE_WORKTREE_DIRTY",
        "PARSE_ERROR",
        "AMBIGUOUS_LAYER",
        "UNMAPPED_MODULE",
        "UNMAPPED_TARGET",
        "UNRESOLVED_IMPORT",
        "NO_SOURCE_FILES",
        "SOURCE_ROOT_MISSING",
    }
)

_PROFILE_REQUIRED = {
    "schema_version",
    "profile",
    "project_id",
    "repository_id",
    "layers",
    "allowed_dependencies",
    "forbidden_imports",
    "forbidden_boundaries",
    "cycles_policy",
    "domain_isolation",
    "exceptions",
    "validation_method",
    "enforcement_level",
}
_PROFILE_KEYS = _PROFILE_REQUIRED | {"record_type"}

_SHA40_RE = re.compile(r"[0-9a-f]{40}\Z")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")

_ASSET_SUFFIXES = (
    ".css",
    ".scss",
    ".sass",
    ".less",
    ".svg",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".avif",
    ".ico",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".json",
    ".wasm",
    ".html",
    ".md",
)

_JS_STATIC_IMPORT_RE = re.compile(
    r"""(?P<kw>\b(?:import|export))\s+(?P<type>type\s+)?"""
    r"""(?:[{}*\w\s,$]+?\s+from\s+)?['"](?P<specifier>[^'"\n]+)['"]"""
)
_JS_DYNAMIC_IMPORT_RE = re.compile(
    r"""\b(?:import|require)\s*\(\s*['"](?P<specifier>[^'"]+)['"]\s*\)"""
)


class ArchitectureGovernanceError(Exception):
    """Base error for invalid profiles, repositories or inputs."""


class ProfileError(ArchitectureGovernanceError):
    """Architecture profile is malformed or semantically invalid."""


class RepositoryError(ArchitectureGovernanceError):
    """Repository path or validation input is unusable."""


# ---------------------------------------------------------------------------
# Small validation helpers
# ---------------------------------------------------------------------------


def _text(value: Any, field: str, *, max_length: int = 500) -> str:
    if not isinstance(value, str):
        raise ProfileError(f"{field} must be a string")
    if not value or not value.strip():
        raise ProfileError(f"{field} must be non-empty")
    if len(value) > max_length:
        raise ProfileError(f"{field} exceeds {max_length} characters")
    if _CONTROL_RE.search(value):
        raise ProfileError(f"{field} must be single-line text without control characters")
    return value


def _relative_path(
    value: Any,
    field: str,
    *,
    allow_root: bool = False,
    allow_glob: bool = True,
) -> str:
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
    if not allow_glob and any(char in value for char in "*?["):
        raise ProfileError(f"{field} must be a literal relative path, not a glob")
    return value


def _parse_utc_timestamp(value: Any, field: str) -> datetime.datetime:
    text = _text(value, field, max_length=100).strip()
    parse_text = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.datetime.fromisoformat(parse_text)
    except ValueError as exc:
        raise ProfileError(f"{field} must be an ISO-8601 timestamp with timezone") from exc
    if parsed.tzinfo is None:
        raise ProfileError(f"{field} must include a timezone/UTC offset")
    return parsed.astimezone(datetime.timezone.utc)


def _format_utc(moment: datetime.datetime) -> str:
    utc = moment.astimezone(datetime.timezone.utc)
    if utc.microsecond:
        return utc.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _short(message: str, limit: int = 460) -> str:
    if len(message) <= limit:
        return message
    return message[: limit - 3] + "..."


@lru_cache(maxsize=512)
def _compile_glob(pattern: str) -> re.Pattern[str]:
    out = ["^"]
    index = 0
    length = len(pattern)
    while index < length:
        char = pattern[index]
        if char == "*":
            if index + 1 < length and pattern[index + 1] == "*":
                index += 2
                if index < length and pattern[index] == "/":
                    out.append("(?:.*/)?")
                    index += 1
                else:
                    out.append(".*")
                continue
            out.append("[^/]*")
            index += 1
        elif char == "?":
            out.append("[^/]")
            index += 1
        else:
            out.append(re.escape(char))
            index += 1
    out.append("$")
    return re.compile("".join(out))


def _path_matches(path: str, pattern: str) -> bool:
    return bool(_compile_glob(pattern).match(path))


def _matches_any(path: str, patterns: Iterable[str]) -> bool:
    return any(_path_matches(path, pattern) for pattern in patterns)


def _specifier_matches(specifier: str, pattern: str) -> bool:
    candidates = {specifier}
    if specifier.startswith("@"):
        parts = specifier.split("/")
        if len(parts) >= 2:
            candidates.add("/".join(parts[:2]))
    else:
        candidates.add(specifier.split("/")[0])
    if "." in specifier:
        candidates.add(specifier.split(".")[0])
    return any(fnmatch.fnmatchcase(candidate, pattern) for candidate in candidates)


# ---------------------------------------------------------------------------
# Profile loading and validation
# ---------------------------------------------------------------------------


def load_profile(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Load and validate a JSON (or optional PyYAML) architecture profile."""
    profile_path = Path(path)
    try:
        text = profile_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ProfileError(f"cannot read profile: {exc}") from exc
    suffix = profile_path.suffix.lower()
    if suffix in {".yaml", ".yml"}:
        try:
            yaml_module = importlib.import_module("yaml")
        except ImportError as exc:
            raise ProfileError(
                "YAML profile requires the optional PyYAML package; install PyYAML "
                "or provide a JSON profile instead"
            ) from exc
        try:
            payload = yaml_module.safe_load(text)
        except Exception as exc:  # pragma: no cover - depends on optional package
            raise ProfileError(f"invalid YAML profile: {exc}") from exc
    else:
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ProfileError(f"invalid JSON profile: {exc.msg} at line {exc.lineno}") from exc
    return validate_profile(payload)


def _validate_layers(value: Any, profile_name: str) -> dict[str, list[str]]:
    if not isinstance(value, Mapping) or not value:
        raise ProfileError("layers must be a non-empty object")
    unknown = sorted(set(value) - set(LAYERS))
    if unknown:
        raise ProfileError(f"layers contains unknown layer(s): {', '.join(unknown)}")
    if profile_name == "backend-hexagonal":
        missing = [layer for layer in LAYERS if layer not in value]
        if missing:
            raise ProfileError(
                "backend-hexagonal profile requires layers: " + ", ".join(missing)
            )
    normalized: dict[str, list[str]] = {}
    seen_patterns: dict[str, str] = {}
    for layer in LAYERS:
        if layer not in value:
            continue
        patterns = value[layer]
        if not isinstance(patterns, list) or not patterns:
            raise ProfileError(f"layers.{layer} must be a non-empty array")
        unique: list[str] = []
        for index, pattern in enumerate(patterns):
            if not isinstance(pattern, str):
                raise ProfileError(f"layers.{layer}[{index}] must be a string")
            checked = _relative_path(pattern, f"layers.{layer}[{index}]", allow_glob=True)
            if checked in unique:
                raise ProfileError(f"layers.{layer} contains duplicate pattern {checked!r}")
            if checked in seen_patterns:
                raise ProfileError(
                    f"pattern {checked!r} is assigned to multiple layers "
                    f"({seen_patterns[checked]}, {layer})"
                )
            seen_patterns[checked] = layer
            unique.append(checked)
        normalized[layer] = unique
    return normalized


def _validate_allowed_dependencies(
    value: Any, layers: Mapping[str, list[str]]
) -> dict[str, list[str]]:
    if not isinstance(value, Mapping):
        raise ProfileError("allowed_dependencies must be an object")
    unknown = sorted(set(value) - set(LAYERS))
    if unknown:
        raise ProfileError(
            f"allowed_dependencies contains unknown layer(s): {', '.join(unknown)}"
        )
    missing = [layer for layer in layer_names(layers) if layer not in value]
    if missing:
        raise ProfileError(
            "allowed_dependencies must declare every configured layer; missing: "
            + ", ".join(missing)
        )
    normalized: dict[str, list[str]] = {}
    for layer in layer_names(layers):
        targets = value[layer]
        if not isinstance(targets, list):
            raise ProfileError(f"allowed_dependencies.{layer} must be an array")
        unique: list[str] = []
        for index, target in enumerate(targets):
            if target not in LAYERS:
                raise ProfileError(
                    f"allowed_dependencies.{layer}[{index}] is not a known layer: {target!r}"
                )
            if target not in layers:
                raise ProfileError(
                    f"allowed_dependencies.{layer} references unconfigured layer {target!r}"
                )
            if target in unique:
                raise ProfileError(
                    f"allowed_dependencies.{layer} contains duplicate target {target!r}"
                )
            unique.append(target)
        normalized[layer] = unique
    return normalized


def layer_names(layers: Mapping[str, Any]) -> list[str]:
    """Return configured layer names in canonical order."""
    return [layer for layer in LAYERS if layer in layers]


def _validate_forbidden_imports(
    value: Any, layers: Mapping[str, list[str]]
) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ProfileError("forbidden_imports must be an array")
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        field = f"forbidden_imports[{index}]"
        if not isinstance(item, Mapping):
            raise ProfileError(f"{field} must be an object")
        unknown = sorted(set(item) - {"layer", "patterns", "reason"})
        if unknown:
            raise ProfileError(f"{field} has unknown key(s): {', '.join(unknown)}")
        missing = [key for key in ("layer", "patterns", "reason") if key not in item]
        if missing:
            raise ProfileError(f"{field} missing required key(s): {', '.join(missing)}")
        layer = item["layer"]
        if layer != "*" and layer not in layers:
            raise ProfileError(f"{field}.layer must be '*' or a configured layer")
        patterns = item["patterns"]
        if not isinstance(patterns, list) or not patterns:
            raise ProfileError(f"{field}.patterns must be a non-empty array")
        unique: list[str] = []
        for p_index, pattern in enumerate(patterns):
            checked = _text(pattern, f"{field}.patterns[{p_index}]", max_length=200)
            if checked in unique:
                raise ProfileError(f"{field}.patterns contains duplicate {checked!r}")
            unique.append(checked)
        reason = _text(item["reason"], f"{field}.reason", max_length=500)
        normalized.append({"layer": layer, "patterns": unique, "reason": reason})
    return normalized


def _validate_forbidden_boundaries(
    value: Any, layers: Mapping[str, list[str]]
) -> list[dict[str, str]]:
    if not isinstance(value, list):
        raise ProfileError("forbidden_boundaries must be an array")
    normalized: list[dict[str, str]] = []
    for index, item in enumerate(value):
        field = f"forbidden_boundaries[{index}]"
        if not isinstance(item, Mapping):
            raise ProfileError(f"{field} must be an object")
        unknown = sorted(set(item) - {"from_layer", "to_layer", "reason"})
        if unknown:
            raise ProfileError(f"{field} has unknown key(s): {', '.join(unknown)}")
        missing = [key for key in ("from_layer", "to_layer", "reason") if key not in item]
        if missing:
            raise ProfileError(f"{field} missing required key(s): {', '.join(missing)}")
        from_layer = item["from_layer"]
        to_layer = item["to_layer"]
        if from_layer not in layers:
            raise ProfileError(f"{field}.from_layer is not a configured layer")
        if to_layer not in layers:
            raise ProfileError(f"{field}.to_layer is not a configured layer")
        if from_layer == to_layer:
            raise ProfileError(f"{field} must connect two different layers")
        reason = _text(item["reason"], f"{field}.reason", max_length=500)
        normalized.append(
            {"from_layer": from_layer, "to_layer": to_layer, "reason": reason}
        )
    return normalized


def _validate_cycles_policy(value: Any) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise ProfileError("cycles_policy must be an object")
    unknown = sorted(set(value) - {"policy", "scope"})
    if unknown:
        raise ProfileError(f"cycles_policy has unknown key(s): {', '.join(unknown)}")
    if "policy" not in value:
        raise ProfileError("cycles_policy.policy is required")
    policy = value["policy"]
    if policy not in CYCLE_POLICIES:
        raise ProfileError("cycles_policy.policy must be 'forbid' or 'allow'")
    scope = value.get("scope", "module")
    if scope not in CYCLE_SCOPES:
        raise ProfileError("cycles_policy.scope must be 'module' or 'layer'")
    return {"policy": policy, "scope": scope}


def _validate_domain_isolation(
    value: Any, layers: Mapping[str, list[str]]
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ProfileError("domain_isolation must be an object")
    unknown = sorted(set(value) - {"enabled", "forbidden_external", "forbid_other_layers"})
    if unknown:
        raise ProfileError(
            f"domain_isolation has unknown key(s): {', '.join(unknown)}"
        )
    if "enabled" not in value or not isinstance(value["enabled"], bool):
        raise ProfileError("domain_isolation.enabled must be a boolean")
    enabled = value["enabled"]
    if enabled and "domain" not in layers:
        raise ProfileError("domain_isolation requires a configured 'domain' layer")
    raw_patterns = value.get("forbidden_external", [])
    if not isinstance(raw_patterns, list):
        raise ProfileError("domain_isolation.forbidden_external must be an array")
    patterns: list[str] = []
    for index, pattern in enumerate(raw_patterns):
        checked = _text(
            pattern, f"domain_isolation.forbidden_external[{index}]", max_length=200
        )
        if checked in patterns:
            raise ProfileError(
                f"domain_isolation.forbidden_external contains duplicate {checked!r}"
            )
        patterns.append(checked)
    forbid_other = value.get("forbid_other_layers", True)
    if not isinstance(forbid_other, bool):
        raise ProfileError("domain_isolation.forbid_other_layers must be a boolean")
    return {
        "enabled": enabled,
        "forbidden_external": patterns,
        "forbid_other_layers": forbid_other,
    }


def _validate_exceptions(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ProfileError("exceptions must be an array")
    raw_items: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    for index, item in enumerate(value):
        field = f"exceptions[{index}]"
        if not isinstance(item, Mapping):
            raise ProfileError(f"{field} must be an object")
        allowed = {"id", "owner", "reason", "scope", "expires_at", "approval_ref"}
        unknown = sorted(set(item) - allowed)
        if unknown:
            raise ProfileError(f"{field} has unknown key(s): {', '.join(unknown)}")
        missing = [
            key
            for key in ("owner", "reason", "scope", "expires_at", "approval_ref")
            if key not in item
        ]
        if missing:
            raise ProfileError(f"{field} missing required key(s): {', '.join(missing)}")
        item_id: str | None = None
        if "id" in item:
            item_id = _text(item["id"], f"{field}.id", max_length=100)
            if item_id in used_ids:
                raise ProfileError(f"duplicate exception id {item_id!r}")
            used_ids.add(item_id)
        owner = _text(item["owner"], f"{field}.owner", max_length=200)
        reason = _text(item["reason"], f"{field}.reason", max_length=500)
        scope = item["scope"]
        if not isinstance(scope, Mapping):
            raise ProfileError(f"{field}.scope must be an object")
        scope_unknown = sorted(set(scope) - {"path", "rule", "specifier"})
        if scope_unknown:
            raise ProfileError(
                f"{field}.scope has unknown key(s): {', '.join(scope_unknown)}"
            )
        if "path" not in scope or "rule" not in scope:
            raise ProfileError(f"{field}.scope requires 'path' and 'rule'")
        scope_path = _relative_path(scope["path"], f"{field}.scope.path", allow_glob=True)
        scope_rule = _text(scope["rule"], f"{field}.scope.rule", max_length=200)
        normalized_scope: dict[str, str] = {"path": scope_path, "rule": scope_rule}
        if "specifier" in scope:
            normalized_scope["specifier"] = _text(
                scope["specifier"], f"{field}.scope.specifier", max_length=200
            )
        expires = _parse_utc_timestamp(item["expires_at"], f"{field}.expires_at")
        approval_ref = _text(item["approval_ref"], f"{field}.approval_ref", max_length=500)
        raw_items.append(
            {
                "id": item_id,
                "owner": owner,
                "reason": reason,
                "scope": normalized_scope,
                "expires_at": _format_utc(expires),
                "approval_ref": approval_ref,
            }
        )
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(raw_items):
        item_id = item["id"]
        if item_id is None:
            candidate = f"EX-{index + 1:02d}"
            suffix = 1
            while candidate in used_ids:
                suffix += 1
                candidate = f"EX-{index + 1:02d}-{suffix}"
            used_ids.add(candidate)
            item_id = candidate
        normalized.append(
            {
                "id": item_id,
                "owner": item["owner"],
                "reason": item["reason"],
                "scope": item["scope"],
                "expires_at": item["expires_at"],
                "approval_ref": item["approval_ref"],
            }
        )
    return normalized


def _validate_validation_method(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ProfileError("validation_method must be an object")
    allowed = {
        "name",
        "languages",
        "source_roots",
        "exclude",
        "import_roots",
        "ignore_type_only",
    }
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise ProfileError(f"validation_method has unknown key(s): {', '.join(unknown)}")
    for key in ("name", "languages"):
        if key not in value:
            raise ProfileError(f"validation_method.{key} is required")
    name = value["name"]
    if name not in VALIDATION_METHODS:
        raise ProfileError(
            "validation_method.name must be one of: " + ", ".join(VALIDATION_METHODS)
        )
    languages = value["languages"]
    if not isinstance(languages, list) or not languages:
        raise ProfileError("validation_method.languages must be a non-empty array")
    normalized_languages: list[str] = []
    for index, language in enumerate(languages):
        if language not in LANGUAGES:
            raise ProfileError(
                f"validation_method.languages[{index}] must be one of: "
                + ", ".join(LANGUAGES)
            )
        if language in normalized_languages:
            raise ProfileError(
                f"validation_method.languages contains duplicate {language!r}"
            )
        normalized_languages.append(language)

    def validate_paths(raw: Any, field: str, default: Sequence[str]) -> list[str]:
        if raw is None:
            return list(default)
        if not isinstance(raw, list) or not raw:
            raise ProfileError(f"{field} must be a non-empty array")
        result: list[str] = []
        for index, entry in enumerate(raw):
            checked = _relative_path(
                entry, f"{field}[{index}]", allow_root=True, allow_glob=False
            )
            if checked in result:
                raise ProfileError(f"{field} contains duplicate {checked!r}")
            result.append(checked)
        return result

    source_roots = validate_paths(
        value.get("source_roots"), "validation_method.source_roots", ["."]
    )
    import_roots = validate_paths(
        value.get("import_roots"), "validation_method.import_roots", ["."]
    )
    raw_exclude = value.get("exclude")
    if raw_exclude is None:
        excludes = list(DEFAULT_EXCLUDES)
    else:
        if not isinstance(raw_exclude, list):
            raise ProfileError("validation_method.exclude must be an array")
        excludes = []
        for index, pattern in enumerate(raw_exclude):
            checked = _relative_path(
                pattern, f"validation_method.exclude[{index}]", allow_glob=True
            )
            if checked in excludes:
                raise ProfileError(
                    f"validation_method.exclude contains duplicate {checked!r}"
                )
            excludes.append(checked)
    ignore_type_only = value.get("ignore_type_only", False)
    if not isinstance(ignore_type_only, bool):
        raise ProfileError("validation_method.ignore_type_only must be a boolean")
    return {
        "name": name,
        "languages": normalized_languages,
        "source_roots": source_roots,
        "exclude": excludes,
        "import_roots": import_roots,
        "ignore_type_only": ignore_type_only,
    }


def validate_profile(profile: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize an architecture profile; raises ProfileError."""
    if not isinstance(profile, Mapping):
        raise ProfileError("profile must be a JSON object")
    keys = set(profile)
    unknown = sorted(keys - _PROFILE_KEYS)
    if unknown:
        raise ProfileError(f"profile has unknown key(s): {', '.join(unknown)}")
    missing = sorted(_PROFILE_REQUIRED - keys)
    if missing:
        raise ProfileError(f"profile missing required key(s): {', '.join(missing)}")
    record_type = profile.get("record_type", "profile")
    if record_type != "profile":
        raise ProfileError("record_type must be 'profile'")
    if profile["schema_version"] != SCHEMA_VERSION:
        raise ProfileError(f"schema_version must be {SCHEMA_VERSION!r}")
    profile_name = profile["profile"]
    if profile_name not in PROFILES:
        raise ProfileError(
            "profile must be one of: " + ", ".join(PROFILES)
        )
    project_id = _text(profile["project_id"], "project_id", max_length=200)
    repository_id = _text(profile["repository_id"], "repository_id", max_length=200)
    layers = _validate_layers(profile["layers"], profile_name)
    allowed = _validate_allowed_dependencies(profile["allowed_dependencies"], layers)
    forbidden_imports = _validate_forbidden_imports(profile["forbidden_imports"], layers)
    forbidden_boundaries = _validate_forbidden_boundaries(
        profile["forbidden_boundaries"], layers
    )
    cycles_policy = _validate_cycles_policy(profile["cycles_policy"])
    domain_isolation = _validate_domain_isolation(profile["domain_isolation"], layers)
    exceptions = _validate_exceptions(profile["exceptions"])
    validation_method = _validate_validation_method(profile["validation_method"])
    enforcement_level = profile["enforcement_level"]
    if enforcement_level not in ENFORCEMENT_LEVELS:
        raise ProfileError(
            "enforcement_level must be one of: " + ", ".join(ENFORCEMENT_LEVELS)
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "record_type": "profile",
        "profile": profile_name,
        "project_id": project_id,
        "repository_id": repository_id,
        "layers": layers,
        "allowed_dependencies": allowed,
        "forbidden_imports": forbidden_imports,
        "forbidden_boundaries": forbidden_boundaries,
        "cycles_policy": cycles_policy,
        "domain_isolation": domain_isolation,
        "exceptions": exceptions,
        "validation_method": validation_method,
        "enforcement_level": enforcement_level,
    }


def default_profile(
    profile: str = DEFAULT_PROFILE,
    *,
    project_id: str = "project",
    repository_id: str = "repository",
) -> dict[str, Any]:
    """Return a validated built-in profile preset."""
    if profile not in PROFILES:
        raise ProfileError("profile must be one of: " + ", ".join(PROFILES))
    hex_layers = {
        "domain": ["domain/**", "src/domain/**"],
        "application": ["application/**", "src/application/**"],
        "ports": ["ports/**", "src/ports/**"],
        "adapters": ["adapters/**", "src/adapters/**"],
        "composition": ["composition/**", "src/composition/**", "src/main.py"],
    }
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
    if profile == "backend-hexagonal":
        layers = hex_layers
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
            "exclude": list(DEFAULT_EXCLUDES),
            "import_roots": ["."],
            "ignore_type_only": False,
        }
    elif profile == "frontend":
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
            "exclude": list(DEFAULT_EXCLUDES),
            "import_roots": ["."],
            "ignore_type_only": True,
        }
    elif profile == "documentation":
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
            "exclude": list(DEFAULT_EXCLUDES),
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
            "exclude": list(DEFAULT_EXCLUDES),
            "import_roots": ["."],
            "ignore_type_only": False,
        }
    return validate_profile(
        {
            "schema_version": SCHEMA_VERSION,
            "record_type": "profile",
            "profile": profile,
            "project_id": project_id,
            "repository_id": repository_id,
            "layers": layers,
            "allowed_dependencies": allowed,
            "forbidden_imports": [],
            "forbidden_boundaries": [],
            "cycles_policy": {"policy": "forbid", "scope": "module"},
            "domain_isolation": domain_isolation,
            "exceptions": [],
            "validation_method": validation_method,
            "enforcement_level": "blocking",
        }
    )


# ---------------------------------------------------------------------------
# Git provenance and repository scanning
# ---------------------------------------------------------------------------


def _git_provenance(repo: Path) -> tuple[str, str]:
    try:
        head = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return "UNKNOWN", "UNKNOWN"
    if head.returncode != 0:
        return "UNKNOWN", "UNKNOWN"
    sha = head.stdout.strip().lower()
    if not _SHA40_RE.fullmatch(sha):
        return "UNKNOWN", "UNKNOWN"
    try:
        status = subprocess.run(
            [
                "git",
                "--no-optional-locks",
                "-C",
                str(repo),
                "status",
                "--porcelain",
                "--untracked-files=normal",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return sha, "UNKNOWN"
    if status.returncode != 0:
        return sha, "UNKNOWN"
    return sha, ("dirty" if status.stdout.strip() else "clean")


def _iter_source_files(
    repo: Path, profile: Mapping[str, Any]
) -> tuple[list[str], list[str]]:
    method = profile["validation_method"]
    languages = set(method["languages"])
    suffixes: set[str] = set()
    if "python" in languages:
        suffixes.add(".py")
    if "javascript" in languages:
        suffixes.update({".js", ".jsx", ".mjs", ".cjs"})
    if "typescript" in languages:
        suffixes.update({".ts", ".tsx", ".mts", ".cts"})
    excludes = list(method["exclude"])
    files: set[str] = set()
    missing_roots: list[str] = []
    repo_resolved = repo.resolve()
    for root_rel in method["source_roots"]:
        root_path = repo if root_rel == "." else repo / root_rel
        if root_path.is_symlink() or not root_path.exists():
            missing_roots.append(root_rel)
            continue
        try:
            resolved = root_path.resolve()
        except OSError:
            missing_roots.append(root_rel)
            continue
        if resolved != repo_resolved and repo_resolved not in resolved.parents:
            missing_roots.append(root_rel)
            continue
        if root_path.is_file():
            rel = root_path.relative_to(repo).as_posix()
            if root_path.suffix in suffixes and not _matches_any(rel, excludes):
                files.add(rel)
            continue
        for dirpath, dirnames, filenames in os.walk(root_path, followlinks=False):
            current = Path(dirpath)
            rel_dir = "" if current == repo else current.relative_to(repo).as_posix()
            kept_dirs: list[str] = []
            for dirname in sorted(dirnames):
                child = current / dirname
                if dirname == ".git" or child.is_symlink():
                    continue
                rel_child = f"{rel_dir}/{dirname}" if rel_dir else dirname
                if _matches_any(rel_child, excludes) or _matches_any(
                    rel_child + "/", excludes
                ):
                    continue
                kept_dirs.append(dirname)
            dirnames[:] = kept_dirs
            for filename in sorted(filenames):
                child = current / filename
                if child.is_symlink():
                    continue
                relative = child.relative_to(repo).as_posix()
                if child.suffix not in suffixes:
                    continue
                if _matches_any(relative, excludes):
                    continue
                files.add(relative)
    return sorted(files), sorted(set(missing_roots))


def _layers_for_path(path: str, profile: Mapping[str, Any]) -> list[str]:
    return [
        layer
        for layer in layer_names(profile["layers"])
        if _matches_any(path, profile["layers"][layer])
    ]


# ---------------------------------------------------------------------------
# Import extraction
# ---------------------------------------------------------------------------


def _extract_python_imports(source: str, filename: str) -> tuple[list[dict[str, Any]], str | None]:
    try:
        tree = ast.parse(source, filename=filename)
    except (SyntaxError, ValueError) as exc:
        return [], f"{type(exc).__name__}: {exc}"
    refs: list[dict[str, Any]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                refs.append(
                    {
                        "kind": "import",
                        "module": alias.name,
                        "names": [],
                        "level": 0,
                        "line": node.lineno,
                    }
                )
        elif isinstance(node, ast.ImportFrom):
            refs.append(
                {
                    "kind": "from",
                    "module": node.module or "",
                    "names": [alias.name for alias in node.names],
                    "level": node.level or 0,
                    "line": node.lineno,
                }
            )
    refs.sort(key=lambda item: (item["line"], item["kind"], item["module"], item["level"]))
    return refs, None


def _mask_js_comments(source: str) -> str:
    out: list[str] = []
    index = 0
    length = len(source)
    state = "code"
    while index < length:
        char = source[index]
        if state == "code":
            if char == "/" and index + 1 < length and source[index + 1] == "/":
                out.append("  ")
                index += 2
                state = "line"
                continue
            if char == "/" and index + 1 < length and source[index + 1] == "*":
                out.append("  ")
                index += 2
                state = "block"
                continue
            if char in {"'", '"', "`"}:
                out.append(char)
                index += 1
                state = char
                continue
            out.append(char)
            index += 1
        elif state == "line":
            if char == "\n":
                out.append(char)
                state = "code"
            else:
                out.append(" " if char != "\r" else "\r")
            index += 1
        elif state == "block":
            if char == "*" and index + 1 < length and source[index + 1] == "/":
                out.append("  ")
                index += 2
                state = "code"
            else:
                out.append(char if char == "\n" else " ")
                index += 1
        else:  # string or template literal
            out.append(char)
            index += 1
            if char == "\\" and index < length:
                out.append(source[index])
                index += 1
                continue
            if char == state:
                state = "code"
    return "".join(out)


def _line_at(source: str, offset: int) -> int:
    return source.count("\n", 0, offset) + 1


def _extract_js_imports(source: str) -> list[dict[str, Any]]:
    masked = _mask_js_comments(source)
    refs: list[dict[str, Any]] = []
    for match in _JS_STATIC_IMPORT_RE.finditer(masked):
        specifier = match.group("specifier")
        if not specifier:
            continue
        refs.append(
            {
                "kind": "import" if match.group("kw") == "import" else "export",
                "specifier": specifier,
                "type_only": bool(match.group("type")),
                "line": _line_at(source, match.start()),
            }
        )
    for match in _JS_DYNAMIC_IMPORT_RE.finditer(masked):
        specifier = match.group("specifier")
        if not specifier:
            continue
        refs.append(
            {
                "kind": "dynamic",
                "specifier": specifier,
                "type_only": False,
                "line": _line_at(source, match.start()),
            }
        )
    refs.sort(key=lambda item: (item["line"], item["kind"], item["specifier"]))
    return refs


def _find_py_module_file(repo: Path, rel_without_suffix: str) -> str | None:
    if not rel_without_suffix:
        return None
    normalized = posixpath.normpath(rel_without_suffix)
    if normalized in {".", ".."} or normalized.startswith("../"):
        return None
    candidates = (normalized + ".py", posixpath.join(normalized, "__init__.py"))
    for candidate in candidates:
        if (repo / candidate).is_file():
            return candidate
    return None


def _resolve_python_ref(
    ref: Mapping[str, Any],
    source_rel: str,
    repo: Path,
    import_roots: Sequence[str],
    local_tops: set[str],
) -> tuple[list[str], str | None, bool]:
    """Return (targets, unresolved_reason, is_external)."""
    module = ref["module"]
    names = ref["names"]
    level = ref["level"]
    targets: list[str] = []
    if level > 0:
        base_dir = posixpath.dirname(source_rel)
        for _ in range(level - 1):
            if not base_dir:
                return [], "relative import escapes repository root", False
            base_dir = posixpath.dirname(base_dir)
        parts = [part for part in module.split(".") if part]
        mod_dir = posixpath.join(base_dir, *parts) if parts else base_dir
        base_file = _find_py_module_file(repo, mod_dir)
        if base_file:
            targets.append(base_file)
        for name in names:
            if name == "*":
                continue
            sub_dir = posixpath.join(mod_dir, name) if mod_dir else name
            sub_file = _find_py_module_file(repo, sub_dir)
            if sub_file and sub_file not in targets:
                targets.append(sub_file)
        if targets:
            return sorted(set(targets)), None, False
        return [], "relative import could not be resolved to a repository Python module", False

    parts = [part for part in module.split(".") if part]
    if not parts:
        return [], "empty Python import module", False
    for root in import_roots:
        dir_rel = "" if root == "." else root
        mod_dir = posixpath.join(dir_rel, *parts) if dir_rel else posixpath.join(*parts)
        base_file = _find_py_module_file(repo, mod_dir)
        if base_file and base_file not in targets:
            targets.append(base_file)
    for root in import_roots:
        dir_rel = "" if root == "." else root
        mod_dir = posixpath.join(dir_rel, *parts) if dir_rel else posixpath.join(*parts)
        for name in names:
            if name == "*":
                continue
            sub_file = _find_py_module_file(repo, posixpath.join(mod_dir, name))
            if sub_file and sub_file not in targets:
                targets.append(sub_file)
    if targets:
        return sorted(set(targets)), None, False
    top = parts[0]
    if top in local_tops:
        return [], f"local Python module '{module}' was not found in the repository", False
    return [], None, True


def _resolve_js_specifier(
    source_rel: str, specifier: str, repo: Path
) -> tuple[str | None, str | None, bool]:
    """Return (target, unresolved_reason, is_external)."""
    if specifier.startswith("."):
        if specifier.lower().endswith(_ASSET_SUFFIXES):
            return None, None, True
        joined = posixpath.normpath(
            posixpath.join(posixpath.dirname(source_rel), specifier)
        )
        if joined in {".", ".."} or joined.startswith("../") or joined.startswith("/"):
            return None, "relative import escapes repository root", False
        candidates: list[str] = []
        if re.search(r"\.(?:js|jsx|mjs|cjs|ts|tsx|mts|cts)$", joined):
            candidates.append(joined)
            stem = re.sub(r"\.(?:js|jsx|mjs|cjs)$", "", joined)
            for extension in (".ts", ".tsx", ".mts", ".cts", ".d.ts"):
                candidates.append(stem + extension)
            if joined.endswith(".js"):
                for extension in (".ts", ".tsx"):
                    candidates.append(joined[:-3] + extension)
        else:
            for extension in (
                ".ts",
                ".tsx",
                ".js",
                ".jsx",
                ".mjs",
                ".cjs",
                ".mts",
                ".cts",
                ".d.ts",
            ):
                candidates.append(joined + extension)
            for extension in (
                ".ts",
                ".tsx",
                ".js",
                ".jsx",
                ".mjs",
                ".cjs",
                ".mts",
                ".cts",
            ):
                candidates.append(posixpath.join(joined, "index" + extension))
        seen: set[str] = set()
        for candidate in candidates:
            if candidate in seen:
                continue
            seen.add(candidate)
            if (repo / candidate).is_file():
                return candidate, None, False
        return None, "relative import could not be resolved to a repository source file", False
    if specifier.startswith("/"):
        return None, "absolute filesystem import is not allowed", False
    return None, None, True


# ---------------------------------------------------------------------------
# Graph algorithms and findings
# ---------------------------------------------------------------------------


def _strongly_connected_components(
    nodes: Sequence[str], adjacency: Mapping[str, Sequence[str]]
) -> list[list[str]]:
    """Iterative Kosaraju SCC returning deterministic sorted components."""
    ordered = sorted(set(nodes))
    visited: set[str] = set()
    finish_order: list[str] = []
    for start in ordered:
        if start in visited:
            continue
        stack: list[tuple[str, list[str], int]] = [
            (start, sorted(adjacency.get(start, ())), 0)
        ]
        visited.add(start)
        while stack:
            node, neighbors, index = stack[-1]
            if index < len(neighbors):
                neighbor = neighbors[index]
                stack[-1] = (node, neighbors, index + 1)
                if neighbor not in visited:
                    visited.add(neighbor)
                    stack.append((neighbor, sorted(adjacency.get(neighbor, ())), 0))
            else:
                finish_order.append(node)
                stack.pop()
    reverse: dict[str, list[str]] = {node: [] for node in ordered}
    for source, targets in adjacency.items():
        if source not in reverse:
            reverse[source] = []
        for target in targets:
            reverse.setdefault(target, []).append(source)
    assigned: set[str] = set()
    components: list[list[str]] = []
    for start in reversed(finish_order):
        if start in assigned:
            continue
        component: list[str] = []
        stack = [start]
        assigned.add(start)
        while stack:
            node = stack.pop()
            component.append(node)
            for neighbor in sorted(reverse.get(node, ())):
                if neighbor not in assigned:
                    assigned.add(neighbor)
                    stack.append(neighbor)
        components.append(sorted(component))
    components.sort(key=lambda value: value[0])
    return components


def _finding(
    code: str,
    *,
    path: str,
    rule: str,
    message: str,
    source: str,
    severity: str,
    line: int | None = None,
    target: str | None = None,
    specifier: str | None = None,
    cycle: Sequence[str] | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code": code,
        "path": path,
        "rule": rule,
        "message": _short(message),
        "source": source,
        "severity": severity,
    }
    if line is not None:
        item["line"] = line
    if target is not None:
        item["target"] = target
    if specifier is not None:
        item["specifier"] = specifier
    if cycle is not None:
        item["cycle"] = list(cycle)
    return item


def _finding_sort_key(item: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        item["path"],
        item.get("line", 0),
        item["code"],
        item["rule"],
        item.get("specifier", ""),
        item.get("target", ""),
        item["message"],
    )


def _exception_matches(exception: Mapping[str, Any], finding: Mapping[str, Any]) -> bool:
    scope = exception["scope"]
    if not _path_matches(finding["path"], scope["path"]):
        return False
    if scope["rule"] not in {finding["code"], finding["rule"]}:
        return False
    if "specifier" in scope:
        if finding.get("specifier", "") != scope["specifier"]:
            return False
    return True


def _apply_exceptions(
    findings: Sequence[dict[str, Any]],
    exceptions: Sequence[Mapping[str, Any]],
    observed: datetime.datetime,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    active: list[Mapping[str, Any]] = []
    expired: list[Mapping[str, Any]] = []
    for exception in exceptions:
        expires = _parse_utc_timestamp(exception["expires_at"], "expires_at")
        if expires <= observed:
            expired.append(exception)
        else:
            active.append(exception)
    active_matches: dict[str, int] = {exc["id"]: 0 for exc in active}
    expired_matches: dict[str, int] = {exc["id"]: 0 for exc in expired}
    remaining: list[dict[str, Any]] = []
    suppressed: list[dict[str, Any]] = []
    for finding in sorted(findings, key=_finding_sort_key):
        if finding["code"] in NON_WAIVABLE_CODES:
            remaining.append(finding)
            continue
        matched: Mapping[str, Any] | None = None
        for exception in active:
            if _exception_matches(exception, finding):
                matched = exception
                break
        if matched is not None:
            active_matches[matched["id"]] += 1
            suppressed.append(
                {
                    "finding": dict(finding),
                    "exception_id": matched["id"],
                    "owner": matched["owner"],
                    "approval_ref": matched["approval_ref"],
                    "expires_at": matched["expires_at"],
                }
            )
            continue
        for exception in expired:
            if _exception_matches(exception, finding):
                expired_matches[exception["id"]] += 1
        remaining.append(finding)
    applied = [
        {
            "id": exc["id"],
            "owner": exc["owner"],
            "approval_ref": exc["approval_ref"],
            "expires_at": exc["expires_at"],
            "matched_count": active_matches[exc["id"]],
        }
        for exc in active
        if active_matches[exc["id"]]
    ]
    unused = [
        {
            "id": exc["id"],
            "owner": exc["owner"],
            "approval_ref": exc["approval_ref"],
            "expires_at": exc["expires_at"],
        }
        for exc in active
        if not active_matches[exc["id"]]
    ]
    expired_details = [
        {
            "id": exc["id"],
            "owner": exc["owner"],
            "approval_ref": exc["approval_ref"],
            "expires_at": exc["expires_at"],
            "matched_findings": expired_matches[exc["id"]],
        }
        for exc in sorted(expired, key=lambda item: item["id"])
    ]
    return remaining, suppressed, {
        "applied": applied,
        "suppressed_findings": suppressed,
        "expired": expired_details,
        "unused": unused,
    }


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def validate_repository(
    repo: str | os.PathLike[str],
    profile: Mapping[str, Any],
    *,
    observed_at: str | datetime.datetime | None = None,
    baseline_sha: str | None = None,
    evidence_ref: str | None = None,
) -> dict[str, Any]:
    """Validate a repository against an architecture profile and return a receipt.

    The function is read-only: it never writes files, accesses the network, reads
    credentials or modifies Git state. Invalid profiles raise ProfileError.
    """
    normalized_profile = validate_profile(profile)
    repo_path = Path(repo)
    if not repo_path.exists() or not repo_path.is_dir():
        raise RepositoryError("repository path does not exist or is not a directory")
    if baseline_sha is not None:
        if not isinstance(baseline_sha, str) or not _SHA40_RE.fullmatch(baseline_sha):
            raise RepositoryError("baseline_sha must be 40 lowercase hex characters")
    if isinstance(observed_at, datetime.datetime):
        if observed_at.tzinfo is None:
            raise RepositoryError("observed_at must be timezone-aware UTC")
        observed = observed_at.astimezone(datetime.timezone.utc)
    elif observed_at is None:
        observed = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    else:
        try:
            observed = _parse_utc_timestamp(observed_at, "observed_at")
        except ProfileError as exc:
            raise RepositoryError(str(exc)) from exc
    observed_text = _format_utc(observed)

    method = normalized_profile["validation_method"]
    languages = set(method["languages"])
    import_roots = list(method["import_roots"])
    layers = normalized_profile["layers"]
    allowed = normalized_profile["allowed_dependencies"]
    domain_isolation = normalized_profile["domain_isolation"]
    cycles_policy = normalized_profile["cycles_policy"]
    ignore_type_only = bool(method.get("ignore_type_only", False))

    source_sha, source_state = _git_provenance(repo_path)
    if evidence_ref is None:
        normalized_evidence = (
            f"architecture-governance:{normalized_profile['repository_id']}:"
            f"{normalized_profile['profile']}:{source_sha}"
        )
    else:
        try:
            normalized_evidence = _text(evidence_ref, "evidence_ref", max_length=500)
        except ProfileError as exc:
            raise RepositoryError(str(exc)) from exc

    files, missing_roots = _iter_source_files(repo_path, normalized_profile)

    findings: list[dict[str, Any]] = []
    layers_by_path: dict[str, list[str]] = {}
    source_layer_map: dict[str, str | None] = {}
    layer_counts = {layer: 0 for layer in LAYERS}
    unmapped_modules: list[str] = []
    for rel in files:
        matched_layers = _layers_for_path(rel, normalized_profile)
        layers_by_path[rel] = matched_layers
        if len(matched_layers) == 0:
            unmapped_modules.append(rel)
            layer_counts["unmapped"] = layer_counts.get("unmapped", 0) + 1
            source_layer_map[rel] = None
            findings.append(
                _finding(
                    "UNMAPPED_MODULE",
                    path=rel,
                    rule="layers",
                    message=f"UNRESOLVED: module {rel} is not mapped to any layer",
                    source="UNKNOWN",
                    severity="unresolved",
                )
            )
        elif len(matched_layers) > 1:
            source_layer_map[rel] = None
            findings.append(
                _finding(
                    "AMBIGUOUS_LAYER",
                    path=rel,
                    rule="layers",
                    message=(
                        "file matches multiple layers: " + ", ".join(matched_layers)
                    ),
                    source="UNKNOWN",
                    severity="error",
                )
            )
        else:
            source_layer_map[rel] = matched_layers[0]
            layer_counts[matched_layers[0]] += 1
    layer_counts["unmapped"] = len(unmapped_modules)
    layer_counts["ambiguous"] = sum(
        1 for rel in files if len(layers_by_path.get(rel, [])) > 1
    )
    for root in missing_roots:
        findings.append(
            _finding(
                "SOURCE_ROOT_MISSING",
                path=root,
                rule="validation_method",
                message=f"configured source root {root} is missing or unavailable",
                source="UNKNOWN",
                severity="unresolved",
            )
        )

    # Build Python local top-level package hints from scanned files.
    local_python_tops: set[str] = set()
    if "python" in languages:
        for rel in files:
            if not rel.endswith(".py"):
                continue
            for root in import_roots:
                prefix = "" if root == "." else root.rstrip("/") + "/"
                if prefix and not rel.startswith(prefix):
                    continue
                inside = rel[len(prefix) :]
                parts = inside.split("/")
                if len(parts) > 1:
                    local_python_tops.add(parts[0])
                else:
                    local_python_tops.add(parts[0][:-3])

    edges: list[dict[str, Any]] = []
    unresolved_imports: list[dict[str, str | int]] = []
    external_import_count = 0
    source_digest = hashlib.sha256()

    for rel in files:
        source_path = repo_path / rel
        try:
            raw = source_path.read_bytes()
        except OSError as exc:
            findings.append(
                _finding(
                    "PARSE_ERROR",
                    path=rel,
                    rule="parsing",
                    message=f"cannot read source file: {exc}",
                    source=source_layer_map.get(rel) or "UNKNOWN",
                    severity="error",
                )
            )
            continue
        source_digest.update(rel.encode("utf-8"))
        source_digest.update(b"\0")
        source_digest.update(hashlib.sha256(raw).digest())
        source_digest.update(b"\0")
        suffix = source_path.suffix
        is_python = suffix == ".py"
        source_layer = source_layer_map.get(rel)
        if is_python:
            if "python" not in languages:
                continue
            try:
                source_text = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                findings.append(
                    _finding(
                        "PARSE_ERROR",
                        path=rel,
                        rule="parsing",
                        message=f"source file is not valid UTF-8: {exc}",
                        source=source_layer or "UNKNOWN",
                        severity="error",
                    )
                )
                continue
            refs, parse_error = _extract_python_imports(source_text, rel)
            if parse_error is not None:
                findings.append(
                    _finding(
                        "PARSE_ERROR",
                        path=rel,
                        rule="parsing",
                        message=f"Python syntax error: {parse_error}",
                        source=source_layer or "UNKNOWN",
                        severity="error",
                    )
                )
                continue
        else:
            language = "typescript" if suffix in {".ts", ".tsx", ".mts", ".cts"} else "javascript"
            if language not in languages:
                continue
            source_text = raw.decode("utf-8", errors="replace")
            raw_refs = _extract_js_imports(source_text)
            refs = []
            for item in raw_refs:
                if ignore_type_only and item.get("type_only"):
                    continue
                refs.append(
                    {
                        "kind": item["kind"],
                        "specifier": item["specifier"],
                        "type_only": item["type_only"],
                        "line": item["line"],
                    }
                )

        for ref in refs:
            if is_python:
                raw_specifier = (
                    "." * int(ref["level"]) + str(ref["module"])
                    if ref["level"]
                    else str(ref["module"])
                )
                target_paths, unresolved_reason, is_external = _resolve_python_ref(
                    ref, rel, repo_path, import_roots, local_python_tops
                )
            else:
                raw_specifier = str(ref["specifier"])
                target, unresolved_reason, is_external = _resolve_js_specifier(
                    rel, raw_specifier, repo_path
                )
                target_paths = [target] if target else []

            # Configured forbidden import patterns apply to all literal imports.
            if source_layer is not None:
                for rule_index, rule in enumerate(normalized_profile["forbidden_imports"]):
                    if rule["layer"] not in {"*", source_layer}:
                        continue
                    matched_pattern = next(
                        (
                            pattern
                            for pattern in rule["patterns"]
                            if _specifier_matches(raw_specifier, pattern)
                        ),
                        None,
                    )
                    if matched_pattern is not None:
                        findings.append(
                            _finding(
                                "FORBIDDEN_IMPORT",
                                path=rel,
                                rule="forbidden_imports",
                                message=(
                                    f"{source_layer} may not import {raw_specifier!r} "
                                    f"(pattern {matched_pattern!r}): {rule['reason']}"
                                ),
                                source=source_layer,
                                severity="error",
                                line=int(ref["line"]),
                                specifier=raw_specifier,
                            )
                        )
            # Domain isolation against external I/O/framework imports.
            if (
                source_layer == "domain"
                and domain_isolation["enabled"]
                and is_external
            ):
                matched_external = next(
                    (
                        pattern
                        for pattern in domain_isolation["forbidden_external"]
                        if _specifier_matches(raw_specifier, pattern)
                    ),
                    None,
                )
                if matched_external is not None:
                    findings.append(
                        _finding(
                            "DOMAIN_IO_LEAK",
                            path=rel,
                            rule="domain_isolation",
                            message=(
                                f"domain imports external module {raw_specifier!r} "
                                f"matching forbidden pattern {matched_external!r}"
                            ),
                            source=source_layer,
                            severity="error",
                            line=int(ref["line"]),
                            specifier=raw_specifier,
                        )
                    )
            if is_external:
                external_import_count += 1
                continue
            if unresolved_reason is not None:
                unresolved_imports.append(
                    {
                        "path": rel,
                        "line": int(ref["line"]),
                        "specifier": raw_specifier,
                        "reason": unresolved_reason,
                    }
                )
                findings.append(
                    _finding(
                        "UNRESOLVED_IMPORT",
                        path=rel,
                        rule="import_resolution",
                        message=f"UNRESOLVED: {unresolved_reason} ({raw_specifier})",
                        source=source_layer or "UNKNOWN",
                        severity="unresolved",
                        line=int(ref["line"]),
                        specifier=raw_specifier,
                    )
                )
                continue
            for target_rel in target_paths:
                target_layers = _layers_for_path(target_rel, normalized_profile)
                target_layer: str | None = None
                if len(target_layers) == 0:
                    findings.append(
                        _finding(
                            "UNMAPPED_TARGET",
                            path=rel,
                            rule="layers",
                            message=(
                                f"UNRESOLVED: imported module {target_rel} is not mapped "
                                "to any layer"
                            ),
                            source=source_layer or "UNKNOWN",
                            severity="unresolved",
                            line=int(ref["line"]),
                            target=target_rel,
                            specifier=raw_specifier,
                        )
                    )
                elif len(target_layers) > 1:
                    findings.append(
                        _finding(
                            "AMBIGUOUS_LAYER",
                            path=rel,
                            rule="layers",
                            message=(
                                f"imported module {target_rel} matches multiple layers: "
                                + ", ".join(target_layers)
                            ),
                            source=source_layer or "UNKNOWN",
                            severity="error",
                            line=int(ref["line"]),
                            target=target_rel,
                            specifier=raw_specifier,
                        )
                    )
                else:
                    target_layer = target_layers[0]
                edges.append(
                    {
                        "source": rel,
                        "target": target_rel,
                        "source_layer": source_layer,
                        "target_layer": target_layer,
                        "specifier": raw_specifier,
                        "line": int(ref["line"]),
                    }
                )
                if source_layer is None or target_layer is None:
                    continue
                if source_layer != target_layer:
                    if target_layer not in allowed.get(source_layer, []):
                        findings.append(
                            _finding(
                                "FORBIDDEN_DEPENDENCY",
                                path=rel,
                                rule="allowed_dependencies",
                                message=(
                                    f"{source_layer} may not depend on {target_layer} "
                                    f"(allowed: {allowed.get(source_layer, [])})"
                                ),
                                source=source_layer,
                                severity="error",
                                line=int(ref["line"]),
                                target=target_rel,
                                specifier=raw_specifier,
                            )
                        )
                    for boundary in normalized_profile["forbidden_boundaries"]:
                        if (
                            boundary["from_layer"] == source_layer
                            and boundary["to_layer"] == target_layer
                        ):
                            findings.append(
                                _finding(
                                    "FORBIDDEN_BOUNDARY",
                                    path=rel,
                                    rule="forbidden_boundaries",
                                    message=(
                                        f"boundary {source_layer} -> {target_layer} is "
                                        f"forbidden: {boundary['reason']}"
                                    ),
                                    source=source_layer,
                                    severity="error",
                                    line=int(ref["line"]),
                                    target=target_rel,
                                    specifier=raw_specifier,
                                )
                            )
                    if (
                        source_layer == "domain"
                        and domain_isolation["enabled"]
                        and domain_isolation["forbid_other_layers"]
                        and target_layer != "domain"
                    ):
                        findings.append(
                            _finding(
                                "DOMAIN_LAYER_LEAK",
                                path=rel,
                                rule="domain_isolation",
                                message=(
                                    f"domain may not import {target_layer} module "
                                    f"{target_rel}"
                                ),
                                source=source_layer,
                                severity="error",
                                line=int(ref["line"]),
                                target=target_rel,
                                specifier=raw_specifier,
                            )
                        )

    # Module-level and layer-level cycle detection.
    adjacency: dict[str, list[str]] = {}
    layer_adjacency: dict[str, list[str]] = {layer: [] for layer in LAYERS}
    for edge in edges:
        adjacency.setdefault(edge["source"], []).append(edge["target"])
        if edge["source_layer"] and edge["target_layer"] and edge["source_layer"] != edge["target_layer"]:
            layer_adjacency[edge["source_layer"]].append(edge["target_layer"])
    for node in list(adjacency):
        adjacency[node] = sorted(set(adjacency[node]))
    for layer in layer_adjacency:
        layer_adjacency[layer] = sorted(set(layer_adjacency[layer]))
    graph_nodes = sorted(set(adjacency) | {t for targets in adjacency.values() for t in targets})
    cycles = [
        component
        for component in _strongly_connected_components(graph_nodes, adjacency)
        if len(component) > 1
        or (len(component) == 1 and component[0] in adjacency.get(component[0], []))
    ]
    # Include configured layers with no edges in node universe.
    configured_layers = layer_names(layers)
    layer_cycles = [
        component
        for component in _strongly_connected_components(
            sorted(set(configured_layers) | {layer for layer in layer_adjacency}), layer_adjacency
        )
        if len(component) > 1
    ]
    layer_cycles.sort(key=lambda item: item[0])
    if cycles_policy["policy"] == "forbid":
        if cycles_policy["scope"] == "module":
            for cycle in cycles:
                first = cycle[0]
                source_label = source_layer_map.get(first) or "UNKNOWN"
                findings.append(
                    _finding(
                        "CIRCULAR_DEPENDENCY",
                        path=first,
                        rule="cycles_policy",
                        message="circular dependency among modules: " + ", ".join(cycle),
                        source=source_label,
                        severity="error",
                        target=cycle[1] if len(cycle) > 1 else cycle[0],
                        cycle=cycle,
                    )
                )
        else:
            for cycle in layer_cycles:
                first_edge = next(
                    edge
                    for edge in edges
                    if edge["source_layer"] in cycle and edge["target_layer"] in cycle
                )
                findings.append(
                    _finding(
                        "CIRCULAR_LAYER_DEPENDENCY",
                        path=first_edge["source"],
                        rule="cycles_policy",
                        message="circular layer dependency: " + ", ".join(cycle),
                        source=cycle[0],
                        severity="error",
                        target=first_edge["target"],
                        cycle=cycle,
                    )
                )

    if source_sha == "UNKNOWN":
        findings.append(
            _finding(
                "SOURCE_SHA_UNKNOWN",
                path=".",
                rule="provenance",
                message="UNKNOWN: Git HEAD SHA is unavailable; receipt cannot bind content",
                source="UNKNOWN",
                severity="unresolved",
            )
        )
    else:
        if source_state == "dirty":
            findings.append(
                _finding(
                    "SOURCE_WORKTREE_DIRTY",
                    path=".",
                    rule="provenance",
                    message=(
                        "working tree has uncommitted changes; source_sha is "
                        "HEAD only and content is not fully bound to that SHA"
                    ),
                    source="UNKNOWN",
                    severity="unresolved",
                )
            )
        elif source_state == "UNKNOWN":
            findings.append(
                _finding(
                    "SOURCE_STATE_UNKNOWN",
                    path=".",
                    rule="provenance",
                    message="UNKNOWN: Git working tree cleanliness could not be determined",
                    source="UNKNOWN",
                    severity="unresolved",
                )
            )
    if not files:
        findings.append(
            _finding(
                "NO_SOURCE_FILES",
                path=".",
                rule="validation_method",
                message="NOT_RUN: no source files matched validation_method languages and roots",
                source="UNKNOWN",
                severity="unresolved",
            )
        )

    remaining, suppressed, exception_details = _apply_exceptions(
        findings, normalized_profile["exceptions"], observed
    )
    remaining = sorted(remaining, key=_finding_sort_key)

    if not files:
        status = "NOT_RUN"
    elif any(item["severity"] == "error" for item in remaining):
        status = "FAIL"
    elif remaining:
        status = "PARTIAL"
    elif source_sha == "UNKNOWN" or source_state != "clean":
        status = "PARTIAL"
    else:
        status = "PASS"

    limitations = [
        "Static import extraction does not prove absence of dynamic or reflective dependencies."
    ]
    if "python" in languages:
        limitations.append(
            "Python imports are extracted with ast from repository source files; "
            "imports guarded by TYPE_CHECKING are included as static edges."
        )
    if languages & {"javascript", "typescript"}:
        limitations.append(
            "JavaScript/TypeScript imports are extracted with a dependency-free literal "
            "scanner; computed or aliased specifiers and workspace package exports are "
            "not resolved."
        )
        limitations.append(
            "Relative non-code asset imports (.css, images, fonts, .json, .wasm) are "
            "classified as external assets rather than layer edges."
        )
    limitations.append(
        "External third-party packages are not resolved to layers; only configured "
        "forbidden patterns and domain isolation rules apply."
    )
    limitations.append(
        "Working tree content is scanned; source_sha is HEAD and a dirty working tree "
        "yields PARTIAL rather than PASS."
    )
    if any(item["severity"] == "unresolved" for item in remaining):
        limitations.append(
            "UNRESOLVED/UNKNOWN findings are explicit and block PASS; they are not "
            "silently treated as clean."
        )

    profile_digest = _sha256_text(_canonical_json(normalized_profile))
    receipt: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "record_type": "receipt",
        "profile": normalized_profile["profile"],
        "project_id": normalized_profile["project_id"],
        "repository_id": normalized_profile["repository_id"],
        "source_sha": source_sha,
        "baseline_sha": baseline_sha,
        "observed_at": observed_text,
        "status": status,
        "enforcement_level": normalized_profile["enforcement_level"],
        "violations": remaining,
        "evidence_ref": normalized_evidence,
        "details": {
            "tool": TOOL_NAME,
            "tool_version": TOOL_VERSION,
            "profile_sha256": profile_digest,
            "source_state": source_state,
            "baseline_matches_source": (
                None if baseline_sha is None else baseline_sha == source_sha
            ),
            "validation_method": {
                "name": method["name"],
                "languages": list(method["languages"]),
                "source_roots": list(method["source_roots"]),
                "import_roots": list(method["import_roots"]),
                "ignore_type_only": ignore_type_only,
            },
            "file_count": len(files),
            "source_tree_sha256": source_digest.hexdigest(),
            "layer_counts": {key: layer_counts[key] for key in sorted(layer_counts)},
            "edge_count": len(edges),
            "external_import_count": external_import_count,
            "unmapped_modules": sorted(unmapped_modules),
            "unresolved_imports": sorted(
                unresolved_imports,
                key=lambda item: (item["path"], item["line"], item["specifier"]),
            ),
            "cycles": [list(cycle) for cycle in cycles],
            "exceptions": exception_details,
            "limitations": limitations,
        },
    }
    return receipt


validate = validate_repository


def receipt_to_json(receipt: Mapping[str, Any]) -> str:
    """Serialize a receipt deterministically."""
    return json.dumps(receipt, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="architecture_governance",
        description="Read-only AlphaDev architecture governance validator.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate_parser = subparsers.add_parser(
        "validate", help="Validate a repository against an architecture profile."
    )
    validate_parser.add_argument(
        "--repo", type=Path, default=Path("."), help="Repository root to validate."
    )
    validate_parser.add_argument(
        "--profile",
        type=Path,
        default=None,
        help="Path to a JSON/YAML architecture profile (default: built-in preset).",
    )
    validate_parser.add_argument(
        "--preset",
        choices=PROFILES,
        default=DEFAULT_PROFILE,
        help="Built-in profile preset when --profile is omitted.",
    )
    validate_parser.add_argument(
        "--out", type=Path, default=None, help="Optional path to write receipt JSON."
    )
    validate_parser.add_argument(
        "--baseline-sha", default=None, help="Optional baseline Git SHA (40 hex)."
    )
    validate_parser.add_argument(
        "--evidence-ref", default=None, help="Optional evidence reference string."
    )
    validate_parser.add_argument(
        "--observed-at",
        default=None,
        help="Optional UTC ISO-8601 timestamp for deterministic replay.",
    )
    validate_parser.add_argument(
        "--format",
        choices=("json", "text"),
        default="json",
        help="Output format (default: json).",
    )

    profile_parser = subparsers.add_parser(
        "validate-profile", help="Validate and normalize a profile file."
    )
    profile_parser.add_argument("profile", type=Path)
    profile_parser.add_argument("--format", choices=("json", "text"), default="json")

    subparsers.add_parser("list-profiles", help="List built-in profile presets.")
    subparsers.add_parser("show-schema", help="Print the contract schema path.")
    return parser


def _print_receipt_text(receipt: Mapping[str, Any]) -> None:
    print(
        f"{receipt['status']} {receipt['project_id']}/{receipt['repository_id']} "
        f"sha={receipt['source_sha']} profile={receipt['profile']}"
    )
    details = receipt["details"]
    print(
        f"files={details['file_count']} edges={details['edge_count']} "
        f"violations={len(receipt['violations'])} "
        f"suppressed={len(details['exceptions']['suppressed_findings'])}"
    )
    for item in receipt["violations"]:
        location = item["path"]
        if "line" in item:
            location += f":{item['line']}"
        print(f"{item['severity'].upper()} {item['code']} {location}: {item['message']}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "list-profiles":
            print(json.dumps({"schema_version": SCHEMA_VERSION, "profiles": list(PROFILES)}, indent=2))
            return 0
        if args.command == "show-schema":
            print(json.dumps({"schema_version": SCHEMA_VERSION, "schema": "contracts/engineering-architecture.schema.json"}))
            return 0
        if args.command == "validate-profile":
            profile = load_profile(args.profile)
            if args.format == "text":
                print(f"VALID profile={profile['profile']} layers={','.join(layer_names(profile['layers']))}")
            else:
                print(receipt_to_json(profile), end="")
            return 0
        if args.command == "validate":
            if args.profile is not None:
                profile = load_profile(args.profile)
            else:
                project_id = args.repo.resolve().name or "project"
                profile = default_profile(
                    args.preset, project_id=project_id, repository_id=project_id
                )
            receipt = validate_repository(
                args.repo,
                profile,
                observed_at=args.observed_at,
                baseline_sha=args.baseline_sha,
                evidence_ref=args.evidence_ref,
            )
            if args.out is not None:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(receipt_to_json(receipt), encoding="utf-8")
            if args.format == "text":
                _print_receipt_text(receipt)
            else:
                print(receipt_to_json(receipt), end="")
            return 0 if receipt["status"] == "PASS" else 1
    except ArchitectureGovernanceError as exc:
        error_payload = {
            "schema_version": SCHEMA_VERSION,
            "status": "FAIL",
            "error": type(exc).__name__,
            "message": str(exc),
        }
        print(json.dumps(error_payload, sort_keys=True), file=sys.stderr)
        return 2
    except OSError as exc:
        error_payload = {
            "schema_version": SCHEMA_VERSION,
            "status": "FAIL",
            "error": "OSError",
            "message": str(exc),
        }
        print(json.dumps(error_payload, sort_keys=True), file=sys.stderr)
        return 2
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
