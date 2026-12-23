"""Read-only lifecycle prompt library index, verifier and bundle resolver.

The registry (``references/prompts/registry.json``) references existing prompt,
skill, contract and documentation sources by repository-relative path and
SHA-256. It never stores prompt bodies. This module verifies those hashes,
detects missing or changed sources, extracts code-owned prompt constants by
symbol, and renders prompt bundle metadata that contains pointers only.

It uses only the Python standard library, performs no network or model calls,
writes no files, and never places file bodies, environment values or
credentials into its output.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
REGISTRY_RELATIVE_PATH = "references/prompts/registry.json"
SCHEMA = "alphadev.prompt-registry/1"
BUNDLE_SCHEMA = "alphadev.prompt-bundle/1"
STAGE_SCHEMA = "alphadev.prompt-stage/1"
VERIFY_SCHEMA = "alphadev.prompt-verification/1"
LIST_SCHEMA = "alphadev.prompt-list/1"

STAGES = (
    "startup",
    "plan",
    "implement",
    "review",
    "test",
    "release",
    "handoff",
    "recover",
)
ASSEMBLY_SLOTS = (
    "Base prompt",
    "Project Standard",
    "Task Specification",
    "Alpha-Wiki context",
    "Repo state",
    "Acceptance criteria",
)
NON_BASE_SLOTS = ASSEMBLY_SLOTS[1:]
SOURCE_TYPES = frozenset(
    {
        "doc",
        "contract",
        "reference",
        "skill",
        "code_prompt",
        "stage_wrapper",
        "tool",
        "config",
    }
)
MAX_TEXT = 240
MAX_POINTER = 200
MAX_SOURCE_PATH = 200

_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_SELECTOR_RE = re.compile(r"[A-Z_][A-Z0-9_]*\Z")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
_GAP_ID_RE = re.compile(r"GAP-\d{2,}\Z")
_SECRET_POINTER_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])(?:"
    r"sk-[A-Za-z0-9_-]{8,}"
    r"|ghp_[A-Za-z0-9]{8,}"
    r"|xox[baprs]-[A-Za-z0-9-]+"
    r")"
    r"|(?:api[_-]?key|access[_-]?token|token|secret|password|passwd|private[_-]?key)\s*[:=]"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\bBearer\s+\S+"
)

_TOP_KEYS = {
    "schema",
    "version",
    "updated",
    "description",
    "stages",
    "assembly_slots",
    "gaps",
    "entries",
}
_ENTRY_KEYS = {
    "stage",
    "version",
    "description",
    "owner",
    "side_effects",
    "primary",
    "supports",
    "project_slots",
    "inputs",
    "outputs",
}
_SOURCE_KEYS = {"path", "sha256", "source_type", "description", "selector"}
_SOURCE_REQUIRED = {"path", "sha256", "source_type", "description"}
_GAP_KEYS = {"id", "stage", "kind", "status", "note", "mitigation"}


class PromptLibraryError(Exception):
    """Invalid registry, unknown stage, bad pointer or failed verification."""


class PromptRegistryError(PromptLibraryError):
    """Registry schema or provenance definition is invalid."""


class PromptVerificationError(PromptLibraryError):
    """One or more registry sources are missing or changed."""

    def __init__(self, stage: str, issues: Sequence[str]) -> None:
        self.stage = stage
        self.issues = list(issues)
        detail = "; ".join(self.issues) or "verification failed"
        super().__init__(f"prompt stage {stage!r} failed verification: {detail}")


def _require_text(value: Any, field: str, limit: int = MAX_TEXT) -> str:
    if not isinstance(value, str):
        raise PromptRegistryError(f"{field} must be a string")
    if not value or not value.strip():
        raise PromptRegistryError(f"{field} must be non-empty")
    if len(value) > limit:
        raise PromptRegistryError(f"{field} exceeds {limit} characters")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise PromptRegistryError(f"{field} must be single-line text without control characters")
    return value


def _validate_relative_path(path: Any, field: str) -> str:
    if not isinstance(path, str) or not path:
        raise PromptRegistryError(f"{field} must be a non-empty repository-relative path")
    if len(path) > MAX_SOURCE_PATH:
        raise PromptRegistryError(f"{field} exceeds {MAX_SOURCE_PATH} characters")
    if any(ord(char) < 32 or ord(char) == 127 for char in path):
        raise PromptRegistryError(f"{field} contains control characters")
    if path.startswith(("/", "~", "\\")) or re.match(r"^[A-Za-z]:", path):
        raise PromptRegistryError(f"{field} must be repository-relative, not absolute")
    if "\\" in path or "//" in path:
        raise PromptRegistryError(f"{field} must use normalized POSIX separators")
    parts = path.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise PromptRegistryError(f"{field} contains an empty, current or parent path segment")
    return path


def sanitize_pointer(pointer: str, field: str = "pointer") -> str:
    """Normalize and validate a prompt-bundle pointer string.

    Pointers are repository-relative paths or short descriptors. Absolute host
    paths, parent traversal, control characters and credential-shaped values
    are rejected so metadata cannot carry secrets into a prompt bundle.
    """
    if not isinstance(pointer, str):
        raise PromptLibraryError(f"{field} must be a string")
    if any(ord(char) < 32 or ord(char) == 127 for char in pointer):
        raise PromptLibraryError(f"{field} must be single-line text without control characters")
    value = " ".join(pointer.split())
    if not value:
        raise PromptLibraryError(f"{field} must be non-empty")
    if len(value) > MAX_POINTER:
        raise PromptLibraryError(f"{field} exceeds {MAX_POINTER} characters")
    if value.startswith(("/", "~", "\\")) or re.match(r"^[A-Za-z]:[\\/]", value):
        raise PromptLibraryError(f"{field} must be repo-relative, not an absolute path")
    if ".." in re.split(r"[\\/]", value):
        raise PromptLibraryError(f"{field} must not contain parent traversal")
    if _SECRET_POINTER_RE.search(value):
        raise PromptLibraryError(f"{field} looks like a credential or secret; refusing to embed")
    return value


def _validate_registry_pointer(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise PromptRegistryError(f"{field} must be a string")
    try:
        normalized = sanitize_pointer(value, field)
    except PromptLibraryError as exc:
        raise PromptRegistryError(str(exc)) from exc
    if normalized != value:
        raise PromptRegistryError(f"{field} must be normalized single-line text")
    return value


def _validate_source(source: Any, field: str) -> dict:
    if not isinstance(source, dict):
        raise PromptRegistryError(f"{field} must be an object")
    keys = set(source)
    missing = _SOURCE_REQUIRED - keys
    unknown = keys - _SOURCE_KEYS
    if missing:
        raise PromptRegistryError(f"{field} missing keys: {', '.join(sorted(missing))}")
    if unknown:
        raise PromptRegistryError(f"{field} has unknown keys: {', '.join(sorted(unknown))}")
    path = _validate_relative_path(source["path"], f"{field}.path")
    sha = source["sha256"]
    if not isinstance(sha, str) or not _SHA256_RE.fullmatch(sha):
        raise PromptRegistryError(f"{field}.sha256 must be 64 lowercase hex characters")
    source_type = source["source_type"]
    if not isinstance(source_type, str) or source_type not in SOURCE_TYPES:
        raise PromptRegistryError(
            f"{field}.source_type must be one of: {', '.join(sorted(SOURCE_TYPES))}"
        )
    _require_text(source["description"], f"{field}.description")
    if "selector" in source:
        selector = source["selector"]
        if not isinstance(selector, str) or not _SELECTOR_RE.fullmatch(selector):
            raise PromptRegistryError(f"{field}.selector must be an upper-case Python identifier")
        if not path.endswith(".py"):
            raise PromptRegistryError(f"{field}.selector is only valid for .py sources")
    return source


def validate_registry(registry: Any) -> dict:
    """Validate registry schema, provenance shape and invariants."""
    if not isinstance(registry, dict):
        raise PromptRegistryError("registry must be a JSON object")
    keys = set(registry)
    missing = _TOP_KEYS - keys
    unknown = keys - _TOP_KEYS
    if missing:
        raise PromptRegistryError(f"registry missing keys: {', '.join(sorted(missing))}")
    if unknown:
        raise PromptRegistryError(f"registry has unknown keys: {', '.join(sorted(unknown))}")
    if registry["schema"] != SCHEMA:
        raise PromptRegistryError(f"registry schema must be {SCHEMA}")
    version = registry["version"]
    if type(version) is not int or version < 1:
        raise PromptRegistryError("registry version must be a positive integer")
    if not isinstance(registry["updated"], str) or not _DATE_RE.fullmatch(registry["updated"]):
        raise PromptRegistryError("registry updated must be YYYY-MM-DD")
    _require_text(registry["description"], "registry.description")
    if registry["stages"] != list(STAGES):
        raise PromptRegistryError(f"registry stages must exactly list: {', '.join(STAGES)}")
    if registry["assembly_slots"] != list(ASSEMBLY_SLOTS):
        raise PromptRegistryError(
            f"registry assembly_slots must exactly list: {', '.join(ASSEMBLY_SLOTS)}"
        )

    gaps = registry["gaps"]
    if not isinstance(gaps, list) or not gaps:
        raise PromptRegistryError("registry gaps must be a non-empty list")
    gap_ids: set[str] = set()
    for index, gap in enumerate(gaps):
        field = f"gaps[{index}]"
        if not isinstance(gap, dict) or set(gap) != _GAP_KEYS:
            raise PromptRegistryError(f"{field} must contain exactly: {', '.join(sorted(_GAP_KEYS))}")
        gap_id = gap["id"]
        if not isinstance(gap_id, str) or not _GAP_ID_RE.fullmatch(gap_id):
            raise PromptRegistryError(f"{field}.id must match GAP-NN")
        if gap_id in gap_ids:
            raise PromptRegistryError(f"duplicate gap id: {gap_id}")
        gap_ids.add(gap_id)
        if gap["stage"] not in (*STAGES, "all"):
            raise PromptRegistryError(f"{field}.stage is unknown: {gap['stage']!r}")
        for key in ("kind", "note", "mitigation"):
            _require_text(gap[key], f"{field}.{key}")
        if gap["status"] not in {"OPEN", "MITIGATED"}:
            raise PromptRegistryError(f"{field}.status must be OPEN or MITIGATED")

    entries = registry["entries"]
    if not isinstance(entries, list) or len(entries) != len(STAGES):
        raise PromptRegistryError(f"registry entries must contain exactly {len(STAGES)} stages")
    seen_sources: dict[tuple[str, str | None], str] = {}
    primary_hashes: set[str] = set()
    primary_paths: set[str] = set()
    stages_seen: list[str] = []
    for index, entry in enumerate(entries):
        field = f"entries[{index}]"
        if not isinstance(entry, dict):
            raise PromptRegistryError(f"{field} must be an object")
        keys = set(entry)
        missing = _ENTRY_KEYS - keys
        unknown = keys - _ENTRY_KEYS
        if missing:
            raise PromptRegistryError(f"{field} missing keys: {', '.join(sorted(missing))}")
        if unknown:
            raise PromptRegistryError(f"{field} has unknown keys: {', '.join(sorted(unknown))}")
        stage = entry["stage"]
        if not isinstance(stage, str) or stage not in STAGES:
            raise PromptRegistryError(f"{field}.stage is unknown: {stage!r}")
        if stage in stages_seen:
            raise PromptRegistryError(f"duplicate stage entry: {stage}")
        stages_seen.append(stage)
        entry_version = entry["version"]
        if type(entry_version) is not int or entry_version < 1:
            raise PromptRegistryError(f"{field}.version must be a positive integer")
        _require_text(entry["description"], f"{field}.description")
        _require_text(entry["owner"], f"{field}.owner")
        if entry["side_effects"] != "none":
            raise PromptRegistryError(f"{field}.side_effects must be 'none'")

        primary = _validate_source(entry["primary"], f"{field}.primary")
        if primary["source_type"] == "stage_wrapper":
            expected_wrapper = f"references/prompts/stages/{stage}.md"
            if primary["path"] != expected_wrapper:
                raise PromptRegistryError(
                    f"{field}.primary wrapper path must be {expected_wrapper}"
                )
        if primary["sha256"] in primary_hashes:
            raise PromptRegistryError(f"duplicate primary body hash for stage {stage}")
        primary_hashes.add(primary["sha256"])
        if primary["path"] in primary_paths:
            raise PromptRegistryError(f"duplicate primary path for stage {stage}: {primary['path']}")
        primary_paths.add(primary["path"])

        supports = entry["supports"]
        if not isinstance(supports, list) or not supports:
            raise PromptRegistryError(f"{field}.supports must be a non-empty list")
        support_keys: set[tuple[str, str | None]] = set()
        entry_sources = [primary]
        for support_index, support in enumerate(supports):
            validated = _validate_source(support, f"{field}.supports[{support_index}]")
            key = (validated["path"], validated.get("selector"))
            if key in support_keys:
                raise PromptRegistryError(f"{field}.supports contains duplicate source {key[0]}")
            support_keys.add(key)
            entry_sources.append(validated)
        if (primary["path"], primary.get("selector")) in support_keys:
            raise PromptRegistryError(f"{field}.supports repeats the primary source")
        for source in entry_sources:
            key = (source["path"], source.get("selector"))
            previous = seen_sources.get(key)
            if previous is not None and previous != source["sha256"]:
                raise PromptRegistryError(
                    f"conflicting sha256 for {source['path']} across registry entries"
                )
            seen_sources[key] = source["sha256"]

        slots = entry["project_slots"]
        if not isinstance(slots, dict) or set(slots) != set(NON_BASE_SLOTS):
            raise PromptRegistryError(
                f"{field}.project_slots must contain exactly: {', '.join(NON_BASE_SLOTS)}"
            )
        for slot in NON_BASE_SLOTS:
            pointers = slots[slot]
            if not isinstance(pointers, list) or not pointers:
                raise PromptRegistryError(f"{field}.project_slots[{slot!r}] must be a non-empty list")
            for pointer_index, pointer in enumerate(pointers):
                _validate_registry_pointer(pointer, f"{field}.project_slots[{slot!r}][{pointer_index}]")

        for list_name in ("inputs", "outputs"):
            values = entry[list_name]
            if not isinstance(values, list) or not values:
                raise PromptRegistryError(f"{field}.{list_name} must be a non-empty list")
            for value_index, value in enumerate(values):
                _require_text(value, f"{field}.{list_name}[{value_index}]")

    if stages_seen != list(STAGES):
        raise PromptRegistryError(f"entry order must match stages: {', '.join(STAGES)}")
    return registry


def load_registry(root: Path = ROOT) -> dict:
    """Read and validate the registry under a repository root."""
    path = Path(root) / REGISTRY_RELATIVE_PATH
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PromptRegistryError(
            f"cannot read registry {REGISTRY_RELATIVE_PATH}: {exc.strerror or type(exc).__name__}"
        ) from exc
    try:
        registry = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PromptRegistryError(
            f"registry is not valid JSON: {exc.msg} at line {exc.lineno}"
        ) from exc
    return validate_registry(registry)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


class SelectorError(ValueError):
    """A requested Python string constant could not be extracted."""


def extract_python_string_constant(source_text: str, selector: str) -> str:
    """Return a top-level module string constant without importing the module."""
    try:
        tree = ast.parse(source_text)
    except SyntaxError as exc:
        raise SelectorError(f"cannot parse Python source: {exc.msg}") from exc
    matches: list[ast.expr] = []
    for node in tree.body:
        if isinstance(node, ast.Assign):
            if any(
                isinstance(target, ast.Name) and target.id == selector
                for target in node.targets
            ):
                matches.append(node.value)
        elif isinstance(node, ast.AnnAssign):
            if (
                isinstance(node.target, ast.Name)
                and node.target.id == selector
                and node.value is not None
            ):
                matches.append(node.value)
    if not matches:
        raise SelectorError(f"selector {selector} not found as a top-level string constant")
    if len(matches) > 1:
        raise SelectorError(f"selector {selector} is assigned more than once")
    try:
        value = ast.literal_eval(matches[0])
    except (ValueError, SyntaxError) as exc:
        raise SelectorError(f"selector {selector} is not a literal value") from exc
    if not isinstance(value, str):
        raise SelectorError(f"selector {selector} is not a string constant")
    return value


def _source_pointer(source: Mapping[str, Any]) -> str:
    if "selector" in source:
        return f"{source['path']}::{source['selector']}@sha256:{source['sha256']}"
    return f"{source['path']}@sha256:{source['sha256']}"


def _source_metadata(source: Mapping[str, Any]) -> dict:
    result: dict[str, Any] = {"path": source["path"]}
    if "selector" in source:
        result["selector"] = source["selector"]
    result["sha256"] = source["sha256"]
    result["source_type"] = source["source_type"]
    result["description"] = source["description"]
    return result


def verify_source(root: Path, source: Mapping[str, Any]) -> dict:
    """Hash one source file or selected Python constant and compare to its pin."""
    validated = _validate_source(dict(source), "source")
    relative_path = validated["path"]
    selector = validated.get("selector")
    result: dict[str, Any] = {"path": relative_path}
    if selector:
        result["selector"] = selector
    result.update(
        {
            "source_type": validated["source_type"],
            "description": validated["description"],
            "expected_sha256": validated["sha256"],
            "actual_sha256": None,
            "status": "INVALID",
            "ok": False,
        }
    )

    root_resolved = Path(root).resolve()
    lexical = root_resolved / relative_path
    try:
        resolved = lexical.resolve(strict=True)
    except FileNotFoundError:
        result["status"] = "MISSING"
        result["detail"] = "source file does not exist"
        return result
    except OSError as exc:
        result["status"] = "INVALID"
        result["detail"] = f"source file is unreadable: {exc.strerror or type(exc).__name__}"
        return result
    if resolved != root_resolved and root_resolved not in resolved.parents:
        result["status"] = "INVALID"
        result["detail"] = "source path resolves outside repository root"
        return result
    if not resolved.is_file():
        result["status"] = "INVALID"
        result["detail"] = "source path is not a regular file"
        return result

    if selector:
        try:
            text = resolved.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            result["status"] = "INVALID"
            result["detail"] = f"source file is not readable UTF-8: {type(exc).__name__}"
            return result
        try:
            value = extract_python_string_constant(text, selector)
        except SelectorError as exc:
            result["status"] = "MISSING_SELECTOR"
            result["detail"] = str(exc)
            return result
        actual = sha256_text(value)
    else:
        try:
            actual = sha256_file(resolved)
        except OSError as exc:
            result["status"] = "INVALID"
            result["detail"] = f"source file is unreadable: {exc.strerror or type(exc).__name__}"
            return result

    result["actual_sha256"] = actual
    if actual == validated["sha256"]:
        result["status"] = "OK"
        result["ok"] = True
    else:
        result["status"] = "CHANGED"
        result["detail"] = "source hash differs from registry (stale provenance)"
    return result


def _registry_identity(root: Path, registry: Mapping[str, Any]) -> dict:
    path = Path(root) / REGISTRY_RELATIVE_PATH
    digest: str | None = None
    try:
        if path.is_file():
            digest = sha256_file(path)
    except OSError:
        digest = None
    return {
        "schema": registry["schema"],
        "version": registry["version"],
        "path": REGISTRY_RELATIVE_PATH,
        "sha256": digest,
    }


def _require_stage(stage: str) -> str:
    if stage not in STAGES:
        raise PromptLibraryError(f"unknown stage: {stage!r}; expected one of: {', '.join(STAGES)}")
    return stage


def _find_entry(registry: Mapping[str, Any], stage: str) -> dict:
    for entry in registry["entries"]:
        if entry["stage"] == stage:
            return entry
    raise PromptLibraryError(f"stage missing from registry: {stage}")


def _issue_text(label: str, check: Mapping[str, Any]) -> str:
    target = check["path"]
    if "selector" in check:
        target = f"{target}::{check['selector']}"
    prefix = f"{label} {target}"
    status = check["status"]
    if status == "CHANGED":
        return (
            f"{prefix}: CHANGED (expected {check['expected_sha256']}, "
            f"actual {check['actual_sha256']})"
        )
    detail = check.get("detail")
    return f"{prefix}: {status}" + (f" ({detail})" if detail else "")


def verify_stage(stage: str, root: Path = ROOT, registry: dict | None = None) -> dict:
    """Verify the primary and support sources for one lifecycle stage."""
    _require_stage(stage)
    current = validate_registry(registry) if registry is not None else load_registry(root)
    entry = _find_entry(current, stage)
    primary_check = verify_source(root, entry["primary"])
    support_checks = [verify_source(root, source) for source in entry["supports"]]
    issues: list[str] = []
    if not primary_check["ok"]:
        issues.append(_issue_text("primary", primary_check))
    for support_check in support_checks:
        if not support_check["ok"]:
            issues.append(_issue_text("support", support_check))
    ok = not issues
    return {
        "stage": stage,
        "version": entry["version"],
        "ok": ok,
        "status": "OK" if ok else "FAIL",
        "primary": primary_check,
        "supports": support_checks,
        "issues": issues,
    }


def verify_registry(root: Path = ROOT, registry: dict | None = None, stage: str | None = None) -> dict:
    """Verify all stages (or one stage) against pinned source hashes."""
    current = validate_registry(registry) if registry is not None else load_registry(root)
    if stage is not None:
        _require_stage(stage)
        stage_names = [stage]
    else:
        stage_names = list(STAGES)
    results = [verify_stage(name, root=root, registry=current) for name in stage_names]
    issues = [f"{result['stage']}: {issue}" for result in results for issue in result["issues"]]
    ok = not issues
    return {
        "schema": VERIFY_SCHEMA,
        "registry": _registry_identity(root, current),
        "ok": ok,
        "status": "OK" if ok else "FAIL",
        "stages": results,
        "issues": issues,
    }


def list_stages(root: Path = ROOT, registry: dict | None = None) -> list[dict]:
    """Return deterministic stage metadata from the registry."""
    current = validate_registry(registry) if registry is not None else load_registry(root)
    gaps = current["gaps"]
    result: list[dict] = []
    for entry in current["entries"]:
        stage = entry["stage"]
        primary = entry["primary"]
        primary_view = {
            "path": primary["path"],
            "sha256": primary["sha256"],
            "source_type": primary["source_type"],
        }
        if "selector" in primary:
            primary_view["selector"] = primary["selector"]
        result.append(
            {
                "stage": stage,
                "version": entry["version"],
                "description": entry["description"],
                "owner": entry["owner"],
                "primary": primary_view,
                "supports_count": len(entry["supports"]),
                "has_wrapper": primary["source_type"] == "stage_wrapper",
                "gap_ids": [
                    gap["id"] for gap in gaps if gap["stage"] in (stage, "all")
                ],
            }
        )
    return result


def get_stage(stage: str, root: Path = ROOT, registry: dict | None = None) -> dict:
    """Return one registry entry plus its live verification result."""
    _require_stage(stage)
    current = validate_registry(registry) if registry is not None else load_registry(root)
    entry = _find_entry(current, stage)
    verification = verify_stage(stage, root=root, registry=current)
    return {
        "schema": STAGE_SCHEMA,
        "registry": _registry_identity(root, current),
        "stage": stage,
        "entry": entry,
        "verification": verification,
    }


def _normalize_extra_pointers(
    pointers: Mapping[str, str | Iterable[str]] | None,
) -> dict[str, list[str]]:
    if pointers is None:
        return {}
    if not isinstance(pointers, Mapping):
        raise PromptLibraryError("pointers must be a mapping of project slot name to pointers")
    result: dict[str, list[str]] = {}
    for slot, values in pointers.items():
        if slot not in NON_BASE_SLOTS:
            raise PromptLibraryError(
                f"unknown project slot: {slot!r}; expected one of: {', '.join(NON_BASE_SLOTS)}"
            )
        if isinstance(values, str):
            items: Iterable[str] = [values]
        else:
            try:
                items = list(values)
            except TypeError as exc:
                raise PromptLibraryError(f"pointers for {slot!r} must be strings") from exc
        result[slot] = [
            sanitize_pointer(value, f"pointer for {slot!r}") for value in items
        ]
    return result


def resolve_stage(
    stage: str,
    root: Path = ROOT,
    registry: dict | None = None,
    pointers: Mapping[str, str | Iterable[str]] | None = None,
) -> dict:
    """Resolve one verified stage into deterministic prompt bundle metadata.

    Only registry metadata and caller-supplied pointer strings are returned.
    Source bodies are hashed for verification but never copied into output.
    """
    _require_stage(stage)
    current = validate_registry(registry) if registry is not None else load_registry(root)
    verification = verify_stage(stage, root=root, registry=current)
    if not verification["ok"]:
        raise PromptVerificationError(stage, verification["issues"])
    entry = _find_entry(current, stage)
    extra = _normalize_extra_pointers(pointers)
    primary_meta = _source_metadata(entry["primary"])
    support_meta = [_source_metadata(source) for source in entry["supports"]]
    base_pointers = [
        _source_pointer(entry["primary"]),
        *[_source_pointer(source) for source in entry["supports"]],
    ]
    slots: list[dict] = [
        {
            "slot": "Base prompt",
            "status": "RESOLVED",
            "pointers": base_pointers,
            "sources": [primary_meta, *support_meta],
        }
    ]
    for slot in NON_BASE_SLOTS:
        slot_pointers = list(entry["project_slots"][slot])
        for pointer in extra.get(slot, []):
            if pointer not in slot_pointers:
                slot_pointers.append(pointer)
        slots.append(
            {
                "slot": slot,
                "status": "POINTER",
                "pointers": slot_pointers,
            }
        )
    stage_gaps = [
        dict(gap)
        for gap in current["gaps"]
        if gap["stage"] in (stage, "all")
    ]
    return {
        "schema": BUNDLE_SCHEMA,
        "registry": _registry_identity(root, current),
        "stage": stage,
        "stage_version": entry["version"],
        "base_prompt": {
            "status": "RESOLVED",
            "primary": primary_meta,
            "supports": support_meta,
            "pointers": base_pointers,
        },
        "slots": slots,
        "inputs": list(entry["inputs"]),
        "outputs": list(entry["outputs"]),
        "gaps": stage_gaps,
        "policy": {
            "read_only": True,
            "side_effects": "none",
            "model_calls": "none",
            "contains_prompt_bodies": False,
            "secrets": "metadata and pointers only; no file bodies, environment values or credentials",
        },
    }


render_bundle = resolve_stage


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--root",
        type=Path,
        default=ROOT,
        help="Repository root containing references/prompts/registry.json",
    )
    parser = argparse.ArgumentParser(
        prog="prompt_library",
        description="Read-only lifecycle prompt index verifier and bundle resolver.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    list_parser = subparsers.add_parser(
        "list", parents=[common], help="List lifecycle stages from the registry."
    )
    list_parser.add_argument("--json", action="store_true", dest="as_json", help="Print JSON.")

    get_parser = subparsers.add_parser(
        "get", aliases=["show"], parents=[common], help="Show one stage and its verification."
    )
    get_parser.add_argument("--stage", required=True, choices=STAGES)

    verify_parser = subparsers.add_parser(
        "verify", parents=[common], help="Verify source hashes and provenance."
    )
    verify_parser.add_argument("--stage", choices=STAGES)

    resolve_parser = subparsers.add_parser(
        "resolve",
        aliases=["bundle"],
        parents=[common],
        help="Resolve a verified stage to prompt bundle metadata.",
    )
    resolve_parser.add_argument("--stage", required=True, choices=STAGES)
    resolve_parser.add_argument("--project-standard", action="append", default=[], metavar="POINTER")
    resolve_parser.add_argument("--task-spec", action="append", default=[], metavar="POINTER")
    resolve_parser.add_argument("--wiki-context", action="append", default=[], metavar="POINTER")
    resolve_parser.add_argument("--repo-state", action="append", default=[], metavar="POINTER")
    resolve_parser.add_argument(
        "--acceptance-criteria", action="append", default=[], metavar="POINTER"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    root = Path(args.root)
    try:
        if args.command == "list":
            registry = load_registry(root)
            stages = list_stages(root, registry)
            if args.as_json:
                payload = {
                    "schema": LIST_SCHEMA,
                    "registry": _registry_identity(root, registry),
                    "stages": stages,
                }
                print(json.dumps(payload, indent=2))
            else:
                for item in stages:
                    primary = item["primary"]
                    target = (
                        f"{primary['path']}::{primary['selector']}"
                        if "selector" in primary
                        else primary["path"]
                    )
                    print(f"{item['stage']}\tv{item['version']}\t{primary['source_type']}\t{target}")
            return 0

        if args.command in {"get", "show"}:
            payload = get_stage(args.stage, root=root)
            print(json.dumps(payload, indent=2))
            return 0 if payload["verification"]["ok"] else 1

        if args.command == "verify":
            payload = verify_registry(root=root, stage=args.stage)
            print(json.dumps(payload, indent=2))
            return 0 if payload["ok"] else 1

        if args.command in {"resolve", "bundle"}:
            pointers = {
                "Project Standard": args.project_standard,
                "Task Specification": args.task_spec,
                "Alpha-Wiki context": args.wiki_context,
                "Repo state": args.repo_state,
                "Acceptance criteria": args.acceptance_criteria,
            }
            bundle = resolve_stage(args.stage, root=root, pointers=pointers)
            print(json.dumps(bundle, indent=2))
            return 0
    except PromptLibraryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
