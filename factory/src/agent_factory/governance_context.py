"""Canon-aware, Git-pinned context resolution for Agent Factory tasks (AD-04/AD-05).

This module is intentionally stdlib-only and free of Temporal imports so the
pure context assembly can be resolved and tested without a worker runtime. It
reads repository objects at an exact pinned SHA via local ``git show`` /
``git ls-tree`` / ``git cat-file`` commands (no network, no repository writes),
optionally reuses ``tools.prompt_library`` when importable, and falls back to
the versioned prompt registry at the pinned SHA.

The returned binding follows ``contracts/agent-context-binding.schema.json``
(``alphadev.agent-context-binding/1``). Missing canon/contract/SQL/architecture/
coverage references are recorded as explicit ``UNKNOWN``/``NOT_RUN``; nothing
is fabricated. Historical Alpha-Wiki context is always tagged as non-authoritative
and stale against the current Git canon. File bodies are bounded and sanitized;
secrets/environment values are never read from the environment or emitted.
"""

from __future__ import annotations

import ast
import hashlib
import importlib
import importlib.util
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Iterable, Mapping

SCHEMA = "alphadev.agent-context-binding/1"
BINDING_VERSION = 1
RECEIPT_SCHEMA = "alphadev.agent-context-binding-receipt/1"
PROMPT_REGISTRY_PATH = "references/prompts/registry.json"
PROMPT_STAGES = (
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
MODEL_POLICY_PROFILES = frozenset({
    "execution", "specialist", "knowledge", "orchestration", "deterministic",
})
MODEL_POLICY_LEVELS = frozenset({"L1", "L2", "L3"})
MODEL_POLICY_FIELDS = (
    "status", "source", "profile", "level", "task_class", "escalation_reason",
    "policy_status", "detail",
)

SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SHA64_RE = re.compile(r"^[0-9a-f]{64}$")
SOURCE_REF_RE = re.compile(
    r"^(?:UNKNOWN|[A-Za-z0-9_./-]+(?:::[A-Z_][A-Z0-9_]*)?@[0-9a-f]{40}(?:#sha256:[0-9a-f]{64})?)$"
)
TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
SELECTOR_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")

MAX_META_BYTES = 512 * 1024
MAX_READ_BYTES = 2 * 1024 * 1024
MAX_EXCERPT_CHARS = 6000
MAX_RENDER_CHARS = 28000
MAX_SOURCES = 200
MAX_REFS_PER_KIND = 60
MAX_VIOLATIONS = 50
MAX_TEXT_FIELD = 500

_SECRET_KEY_RE = re.compile(
    r"(?i)(?:^|[_.-])(?:api[_-]?key|access[_-]?key|secret|token|password|passwd|"
    r"private[_-]?key|authorization|credential|session[_-]?secret)$"
)
_SECRET_VALUE_PATTERNS = (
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
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

CANON_DOC_CANDIDATES = (
    "AGENTS.md",
    "docs/roadmap-execution.md",
    "docs/operations/QUALITY_METRICS.md",
    "docs/operations/READINESS_GATES.md",
    "docs/operations/ENGINEERING_BACKLOG.md",
    "docs/operations/STARTUP.md",
    "references/concept.md",
)
PROJECT_STANDARD_CANDIDATES = (
    "AGENTS.md",
    "alphadev.yaml",
    "alphadev.yml",
    "alphadev-profile.json",
    "project-profile.json",
)
_EXCLUDED_PREFIX_PARTS = (
    ".git/",
    ".alpha-wiki/runtime/",
    "node_modules/",
    "tests/fixtures/",
    "test/fixtures/",
    "factory/tests/",
    "vendor/",
    "__pycache__/",
)


class GovernanceContextError(ValueError):
    """The task spec, pinned repository or binding cannot be resolved/validated."""


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sanitize_text(text: Any, limit: int = MAX_TEXT_FIELD) -> str:
    """Redact credential-shaped content, strip control chars and bound length."""
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    value = text.replace("\r\n", "\n").replace("\r", "\n")
    value = _CONTROL_RE.sub("", value)
    for pattern in _SECRET_VALUE_PATTERNS:
        value = pattern.sub("[REDACTED]", value)
    if len(value) > limit:
        marker = "\n...[truncated]"
        value = value[: max(0, limit - len(marker))] + marker
    return value


def _single_line(value: Any, limit: int = 300) -> str:
    return " ".join(sanitize_text(value, limit).split())


def _sanitize_value(value: Any, *, depth: int = 0, key: str = "") -> Any:
    if key and _SECRET_KEY_RE.search(key):
        return "[REDACTED]"
    if depth > 4:
        return "[TRUNCATED]"
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for index, (raw_key, raw_value) in enumerate(sorted(value.items(), key=lambda item: str(item[0]))):
            if index >= 50:
                result["[truncated]"] = True
                break
            clean_key = _single_line(raw_key, 80) or "key"
            result[clean_key] = _sanitize_value(raw_value, depth=depth + 1, key=clean_key)
        return result
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(item, depth=depth + 1) for item in list(value)[:50]]
    if isinstance(value, str):
        return sanitize_text(value, 500)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return sanitize_text(value, 500)


def _sanitize_repo_ref(value: Any) -> str:
    text = _single_line(value, 400)
    return re.sub(r"://[^/\s@]+:[^/\s@]+@", "://[REDACTED]@", text)


def _contains_secret(value: Any) -> bool:
    if isinstance(value, str):
        return any(pattern.search(value) for pattern in _SECRET_VALUE_PATTERNS)
    if isinstance(value, Mapping):
        return any(_contains_secret(v) for v in value.values())
    if isinstance(value, list):
        return any(_contains_secret(v) for v in value)
    return False


def _securely_get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _git_env() -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", ""),
        "LANG": "C",
        "LC_ALL": "C",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
    }


def _git(repo: Path | str, args: list[str], *, binary: bool = False,
         timeout: int = 30) -> tuple[int, Any, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            env=_git_env(),
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, (b"" if binary else ""), f"{type(exc).__name__}: {exc}"
    stderr = proc.stderr.decode("utf-8", "replace").strip()
    if binary:
        return proc.returncode, proc.stdout, stderr
    return proc.returncode, proc.stdout.decode("utf-8", "replace"), stderr


def _git_commit_exists(repo: Path | str, sha: str) -> bool:
    if not SHA40_RE.fullmatch(sha):
        return False
    code, _, _ = _git(repo, ["cat-file", "-e", f"{sha}^{{commit}}"])
    return code == 0


def _git_resolve_ref(repo: Path | str, ref: str) -> str | None:
    code, out, _ = _git(repo, ["rev-parse", "--verify", f"{ref}^{{commit}}"])
    sha = out.strip()
    return sha if code == 0 and SHA40_RE.fullmatch(sha) else None


def _git_tree(repo: Path | str, sha: str) -> list[str] | None:
    code, out, _ = _git(repo, ["ls-tree", "-r", "-z", "--name-only", sha])
    if code != 0:
        return None
    paths = [name for name in out.split("\0") if name]
    return sorted(paths)


def _is_excluded_path(path: str) -> bool:
    lower = path.lower()
    return any(part in lower for part in _EXCLUDED_PREFIX_PARTS)


def _read_blob(repo: Path | str, sha: str, path: str, *,
               max_bytes: int = MAX_READ_BYTES) -> tuple[bytes | None, str | None, str | None]:
    """Read one Git blob at exact SHA. Returns (bytes, sha256, error)."""
    if not SHA40_RE.fullmatch(sha):
        return None, None, "base SHA is not a full 40-hex commit"
    code, size_out, _ = _git(repo, ["cat-file", "-s", f"{sha}:{path}"])
    if code != 0:
        return None, None, "missing at pinned SHA"
    try:
        size = int(str(size_out).strip())
    except ValueError:
        return None, None, "unreadable object size"
    if size > max_bytes:
        return None, None, f"object exceeds {max_bytes} bytes limit"
    code, raw, err = _git(repo, ["cat-file", "blob", f"{sha}:{path}"], binary=True)
    if code != 0:
        return None, None, err or "git cat-file failed"
    return raw, _sha256_bytes(raw), None


def _source_ref(path: str, git_sha: str, sha256: str, selector: str | None = None) -> str:
    target = f"{path}::{selector}" if selector else path
    return f"{target}@{git_sha}#sha256:{sha256}"


def _ref(*, ref_id: str, kind: str, path: str | None = None, sha256: str | None = None,
         version: str | None = None, git_sha: str | None = None, selector: str | None = None,
         status: str = "RESOLVED", freshness: str = "CURRENT", authoritative: bool = True,
         detail: str | None = None, source_ref: str | None = None) -> dict[str, Any]:
    if source_ref is None:
        if path and sha256 and git_sha and SHA40_RE.fullmatch(git_sha):
            source_ref = _source_ref(path, git_sha, sha256, selector)
        elif path and sha256 and selector:
            source_ref = f"{path}::{selector}@sha256:{sha256}"
        else:
            source_ref = "UNKNOWN"
    clean_version = _single_line(version, 200) if version is not None else None
    return {
        "id": _single_line(ref_id, 300) or "UNKNOWN",
        "kind": kind,
        "path": path,
        "sha256": sha256 if sha256 and SHA64_RE.fullmatch(sha256) else None,
        "version": clean_version or None,
        "source_ref": source_ref,
        "status": status,
        "freshness": freshness,
        "authoritative": bool(authoritative),
        "detail": _single_line(detail, MAX_TEXT_FIELD) if detail else None,
    }


def _source(*, path: str, sha256: str | None, git_sha: str | None, role: str,
            freshness: str = "CURRENT", authoritative: bool = True,
            detail: str | None = None) -> dict[str, Any]:
    git_ref = _source_ref(path, git_sha, sha256) if (sha256 and git_sha) else "UNKNOWN"
    return {
        "path": _single_line(path, 400),
        "sha256": sha256 if sha256 and SHA64_RE.fullmatch(sha256) else None,
        "git_sha": git_sha if git_sha and SHA40_RE.fullmatch(git_sha) else None,
        "git_ref": git_ref,
        "source_type": "git" if git_sha and sha256 else "unknown",
        "role": role,
        "freshness": freshness,
        "authoritative": bool(authoritative),
        "detail": _single_line(detail, MAX_TEXT_FIELD) if detail else None,
    }


def _json_from_bytes(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None


def _yaml_scalar(raw: bytes, key: str) -> str | None:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*:\s*([^#\n]+)", re.M)
    match = pattern.search(text)
    if not match:
        return None
    return match.group(1).strip().strip("\"'")[:200] or None


def _parse_alphadev_yaml(raw: bytes) -> dict[str, Any]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return {}
    attrs: dict[str, Any] = {}
    current: str | None = None
    for line in text.splitlines()[:250]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        nested = re.match(r"^\s+([A-Za-z0-9_.-]+)\s*:\s*(.*)$", line)
        if nested and current:
            key, value = nested.group(1), nested.group(2).strip()
            if value and not value.startswith("#"):
                attrs[f"{current}.{key}"] = value.strip("\"'")[:300]
            continue
        top = re.match(r"^([A-Za-z0-9_.-]+)\s*:\s*(.*)$", line)
        if top:
            key, value = top.group(1), top.group(2).strip()
            current = key
            if value and not value.startswith("#"):
                attrs[key] = value.strip("\"'")[:300]
    return _sanitize_value(attrs)


def _version_from_doc(doc: Any, kind: str) -> str | None:
    if not isinstance(doc, Mapping):
        return None
    if kind == "openapi":
        info = doc.get("info")
        if isinstance(info, Mapping) and isinstance(info.get("version"), (str, int, float)):
            return str(info["version"])
        return str(doc["openapi"]) if isinstance(doc.get("openapi"), (str, int, float)) else None
    if kind == "event_contract":
        info = doc.get("info")
        if isinstance(info, Mapping) and isinstance(info.get("version"), (str, int, float)):
            return str(info["version"])
        for key in ("asyncapi", "schema_version", "version", "$id"):
            if isinstance(doc.get(key), (str, int, float)):
                return str(doc[key])
        properties = doc.get("properties")
        if isinstance(properties, Mapping):
            version_prop = properties.get("version")
            if isinstance(version_prop, Mapping):
                for key in ("const", "default", "enum"):
                    value = version_prop.get(key)
                    if isinstance(value, (str, int, float)):
                        return str(value)
                    if isinstance(value, list) and value and isinstance(value[0], (str, int, float)):
                        return str(value[0])
        return None
    for path in (
        ("properties", "schema", "const"),
        ("properties", "schema_version", "const"),
        ("schema_version",),
        ("version",),
        ("policy_id",),
        ("$id",),
    ):
        node: Any = doc
        for key in path:
            if not isinstance(node, Mapping) or key not in node:
                node = None
                break
            node = node[key]
        if isinstance(node, (str, int, float)):
            return str(node)
    return None


def _load_prompt_library(plugin_root: Path | None):
    """Use the explicit package import when available; otherwise local validators apply."""
    try:
        return importlib.import_module("tools.prompt_library")
    except Exception:
        return None


def _extract_python_constant(source_text: str, selector: str) -> str:
    try:
        tree = ast.parse(source_text)
    except SyntaxError as exc:
        raise GovernanceContextError(f"cannot parse Python source: {exc.msg}") from exc
    matches: list[ast.expr] = []
    for node in tree.body:
        if isinstance(node, ast.Assign):
            if any(isinstance(target, ast.Name) and target.id == selector
                   for target in node.targets):
                matches.append(node.value)
        elif isinstance(node, ast.AnnAssign):
            if (isinstance(node.target, ast.Name) and node.target.id == selector
                    and node.value is not None):
                matches.append(node.value)
    if len(matches) != 1:
        raise GovernanceContextError(f"selector {selector} not found as one top-level constant")
    try:
        value = ast.literal_eval(matches[0])
    except (ValueError, SyntaxError) as exc:
        raise GovernanceContextError(f"selector {selector} is not a literal constant") from exc
    if not isinstance(value, str):
        raise GovernanceContextError(f"selector {selector} is not a string constant")
    return value


def _validate_registry_basic(registry: Any) -> None:
    if not isinstance(registry, Mapping):
        raise GovernanceContextError("prompt registry must be a JSON object")
    if registry.get("schema") != "alphadev.prompt-registry/1":
        raise GovernanceContextError("unsupported prompt registry schema")
    if registry.get("stages") != list(PROMPT_STAGES):
        raise GovernanceContextError("prompt registry stages do not match lifecycle stages")
    if registry.get("assembly_slots") != list(ASSEMBLY_SLOTS):
        raise GovernanceContextError("prompt registry assembly_slots mismatch")
    entries = registry.get("entries")
    if not isinstance(entries, list) or len(entries) != len(PROMPT_STAGES):
        raise GovernanceContextError("prompt registry must contain one entry per stage")
    if [entry.get("stage") if isinstance(entry, Mapping) else None
            for entry in entries] != list(PROMPT_STAGES):
        raise GovernanceContextError("prompt registry entry order does not match stages")
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise GovernanceContextError("prompt registry entry must be an object")
        for key in ("version", "primary", "supports", "project_slots", "descriptions"):
            if key == "descriptions":
                continue
            if key not in entry:
                raise GovernanceContextError(f"prompt registry entry missing {key}")
        if not isinstance(entry.get("version"), int) or entry["version"] < 1:
            raise GovernanceContextError("prompt registry entry version must be positive int")
        primary = entry.get("primary")
        if not isinstance(primary, Mapping) or not all(
                key in primary for key in ("path", "sha256", "source_type", "description")):
            raise GovernanceContextError("prompt registry primary source is invalid")
        if not isinstance(entry.get("supports"), list) or not entry["supports"]:
            raise GovernanceContextError("prompt registry supports must be a non-empty list")
        slots = entry.get("project_slots")
        if not isinstance(slots, Mapping) or set(slots) != set(NON_BASE_SLOTS):
            raise GovernanceContextError("prompt registry project_slots mismatch")


def _pointer(source: Mapping[str, Any]) -> str:
    selector = source.get("selector")
    suffix = f"::{selector}" if selector else ""
    return f"{source.get('path')}{suffix}@sha256:{source.get('sha256')}"


def _prompt_source_ref(repo: Path, input_sha: str, source: Mapping[str, Any], *,
                       stage: str, kind: str, module: Any) -> tuple[dict[str, Any], dict[str, Any] | None, str | None]:
    path = str(source.get("path") or "")
    selector = source.get("selector") if isinstance(source.get("selector"), str) else None
    expected = source.get("sha256")
    raw, actual, error = _read_blob(repo, input_sha, path)
    if raw is None:
        return (
            _ref(
                ref_id=f"{kind}:{path}",
                kind="prompt_source",
                path=path,
                sha256=None,
                version=str(stage),
                status="UNKNOWN",
                freshness="UNKNOWN",
                authoritative=False,
                detail=f"NOT_RUN: prompt source {path} missing/unreadable at {input_sha}: {error}",
                source_ref="UNKNOWN",
            ),
            None,
            f"{path}: {error}",
        )
    if selector:
        if module is not None and hasattr(module, "extract_python_string_constant"):
            try:
                value = module.extract_python_string_constant(raw.decode("utf-8"), selector)
            except Exception as exc:
                return (
                    _ref(
                        ref_id=f"{kind}:{path}::{selector}",
                        kind="prompt_source",
                        path=path,
                        sha256=actual,
                        version=str(stage),
                        status="INVALID",
                        freshness="STALE",
                        authoritative=False,
                        detail=f"cannot extract selector {selector}: {exc}"[:MAX_TEXT_FIELD],
                        source_ref=_source_ref(path, input_sha, actual, selector),
                    ),
                    None,
                    f"{path}::{selector}: extraction failed",
                )
        else:
            try:
                value = _extract_python_constant(raw.decode("utf-8"), selector)
            except Exception as exc:
                return (
                    _ref(
                        ref_id=f"{kind}:{path}::{selector}",
                        kind="prompt_source",
                        path=path,
                        sha256=actual,
                        version=str(stage),
                        status="INVALID",
                        freshness="STALE",
                        authoritative=False,
                        detail=f"cannot extract selector {selector}: {exc}"[:MAX_TEXT_FIELD],
                        source_ref=_source_ref(path, input_sha, actual, selector),
                    ),
                    None,
                    f"{path}::{selector}: extraction failed",
                )
        content_hash = _sha256_text(value)
    else:
        content_hash = actual
    status = "RESOLVED" if content_hash == expected else "INVALID"
    detail = None if status == "RESOLVED" else (
        f"registry hash mismatch (expected {expected}, actual {content_hash}); stale provenance")
    ref = _ref(
        ref_id=f"{kind}:{path}",
        kind="prompt_source",
        path=path,
        sha256=content_hash,
        version=str(stage),
        status=status,
        freshness="CURRENT" if status == "RESOLVED" else "STALE",
        authoritative=status == "RESOLVED",
        detail=detail,
        source_ref=_source_ref(path, input_sha, content_hash, selector),
    )
    source_entry = _source(
        path=path,
        sha256=content_hash,
        git_sha=input_sha,
        role="prompt_source",
        freshness=ref["freshness"],
        authoritative=ref["authoritative"],
        detail=detail,
    )
    excerpt = None
    if path.lower().endswith(".md"):
        try:
            excerpt = raw.decode("utf-8")
        except UnicodeDecodeError:
            excerpt = None
    return ref, source_entry, excerpt


def _resolve_prompt_bundle(repo: Path | None, base_sha: str | None,
                           plugin_root: Path | None, stage: str) -> tuple[dict[str, Any], list[dict[str, Any]], str | None]:
    registry_sources: list[dict[str, Any]] = []
    empty = {
        "status": "UNKNOWN",
        "stage": stage,
        "version": None,
        "registry": None,
        "primary": None,
        "supports": [],
        "pointers": [],
        "slots": [],
        "gaps": [],
        "verification": "NOT_RUN",
        "detail": "prompt registry unavailable (NOT_RUN)",
    }
    if stage not in PROMPT_STAGES:
        raise GovernanceContextError(f"unknown prompt stage {stage!r}; expected one of {PROMPT_STAGES}")
    module = _load_prompt_library(plugin_root)
    registry_candidates: list[tuple[Path, str]] = []
    if repo is not None and base_sha and SHA40_RE.fullmatch(base_sha):
        registry_candidates.append((repo, base_sha))
    if plugin_root is not None:
        plugin_repo = Path(plugin_root)
        if base_sha and SHA40_RE.fullmatch(base_sha) and _git_commit_exists(plugin_repo, base_sha):
            if (plugin_repo, base_sha) not in registry_candidates:
                registry_candidates.append((plugin_repo, base_sha))
        plugin_head = _git_resolve_ref(plugin_repo, "HEAD")
        if plugin_head and (plugin_repo, plugin_head) not in registry_candidates:
            registry_candidates.append((plugin_repo, plugin_head))
    raw = None
    registry_sha = None
    registry_git_sha = None
    registry_hash = None
    read_error = "no repository/plugin root supplied"
    for candidate_repo, candidate_sha in registry_candidates:
        blob, digest, error = _read_blob(candidate_repo, candidate_sha, PROMPT_REGISTRY_PATH)
        if blob is not None:
            raw, registry_sha, registry_git_sha, registry_hash = (
                blob, candidate_sha, candidate_sha, digest)
            break
        read_error = error or read_error
    if raw is None:
        empty["detail"] = f"NOT_RUN: prompt registry {PROMPT_REGISTRY_PATH} not found at pinned SHA ({read_error})"[:MAX_TEXT_FIELD]
        return empty, registry_sources, None
    try:
        registry_doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        bundle = dict(empty)
        bundle.update({
            "status": "INVALID",
            "verification": "FAIL",
            "detail": f"prompt registry is not valid JSON: {exc}"[:MAX_TEXT_FIELD],
        })
        return bundle, registry_sources, None
    try:
        if module is not None and hasattr(module, "validate_registry"):
            module.validate_registry(registry_doc)
        else:
            _validate_registry_basic(registry_doc)
    except Exception as exc:
        bundle = dict(empty)
        bundle.update({
            "status": "INVALID",
            "verification": "FAIL",
            "detail": f"prompt registry invalid: {exc}"[:MAX_TEXT_FIELD],
        })
        return bundle, registry_sources, None
    registry_ref = _ref(
        ref_id=PROMPT_REGISTRY_PATH,
        kind="prompt_registry",
        path=PROMPT_REGISTRY_PATH,
        sha256=registry_hash,
        version=str(registry_doc.get("version", "UNKNOWN")),
        git_sha=registry_sha,
        status="RESOLVED",
        freshness="CURRENT",
        authoritative=True,
    )
    registry_sources.append(_source(
        path=PROMPT_REGISTRY_PATH, sha256=registry_hash, git_sha=registry_sha,
        role="prompt_registry", freshness="CURRENT", authoritative=True,
        detail=f"prompt registry version {registry_doc.get('version')}"))
    entry = next((item for item in registry_doc["entries"] if item.get("stage") == stage), None)
    if entry is None:
        bundle = dict(empty)
        bundle.update({
            "status": "INVALID",
            "registry": registry_ref,
            "verification": "FAIL",
            "detail": f"stage {stage} missing from prompt registry",
        })
        return bundle, registry_sources, None
    # Registry sources are pinned to the registry's exact Git revision.
    pinned_sha = registry_sha if registry_sha and SHA40_RE.fullmatch(registry_sha) else None
    if pinned_sha is None:
        pinned_sha = registry_git_sha if registry_git_sha and SHA40_RE.fullmatch(registry_git_sha) else base_sha
    if pinned_sha is None:
        bundle = dict(empty)
        bundle.update({"status": "UNKNOWN", "detail": "prompt registry has no pinned commit SHA"})
        return bundle, registry_sources, None
    # Re-anchor the registry ref to the exact commit actually used.
    registry_ref = _ref(
        ref_id=PROMPT_REGISTRY_PATH,
        kind="prompt_registry",
        path=PROMPT_REGISTRY_PATH,
        sha256=registry_hash,
        version=str(registry_doc.get("version", "UNKNOWN")),
        git_sha=pinned_sha,
        status="RESOLVED",
        freshness="CURRENT",
        authoritative=True,
    )
    registry_sources = [(_source(
        path=PROMPT_REGISTRY_PATH, sha256=registry_hash, git_sha=pinned_sha,
        role="prompt_registry", freshness="CURRENT", authoritative=True,
        detail=f"prompt registry version {registry_doc.get('version')}"))]
    # Use the repository that actually owns the pinned registry commit.
    owning_repo = None
    for candidate_repo, candidate_sha in registry_candidates:
        if candidate_sha == pinned_sha:
            owning_repo = candidate_repo
            break
    if owning_repo is None:
        owning_repo = repo or (Path(plugin_root) if plugin_root else None)
    primary_source = entry["primary"]
    primary_ref, primary_source_entry, primary_excerpt = _prompt_source_ref(
        owning_repo, pinned_sha, primary_source, stage=stage, kind="primary", module=module) if owning_repo is not None else (
        _ref(
            ref_id=f"primary:{primary_source.get('path')}", kind="prompt_source",
            path=primary_source.get("path"), status="UNKNOWN", freshness="UNKNOWN",
            authoritative=False, detail="NOT_RUN: no repository owns pinned prompt registry",
            source_ref="UNKNOWN"), None, None)
    supports: list[dict[str, Any]] = []
    support_entries: list[dict[str, Any]] = []
    all_ok = primary_ref["status"] == "RESOLVED"
    for support_source in entry.get("supports", []):
        support_ref, support_entry, _ = _prompt_source_ref(
            owning_repo, pinned_sha, support_source, stage=stage, kind="support", module=module)
        supports.append(support_ref)
        if support_entry:
            support_entries.append(support_entry)
        all_ok = all_ok and support_ref["status"] == "RESOLVED"
    if primary_source_entry:
        registry_sources.append(primary_source_entry)
    registry_sources.extend(support_entries)
    pointers = [_pointer(primary_source)] + [_pointer(s) for s in entry.get("supports", [])]
    pointers = [_single_line(pointer, 300) for pointer in pointers]
    slots: list[dict[str, Any]] = [{
        "slot": "Base prompt",
        "status": "RESOLVED" if all_ok else "UNKNOWN",
        "pointers": pointers,
    }]
    for slot in NON_BASE_SLOTS:
        slot_pointers = entry.get("project_slots", {}).get(slot, [])
        if not isinstance(slot_pointers, list):
            slot_pointers = []
        slots.append({
            "slot": slot,
            "status": "POINTER",
            "pointers": [_single_line(item, 300) for item in slot_pointers[:20] if str(item).strip()],
        })
    gaps: list[dict[str, Any]] = []
    for gap in registry_doc.get("gaps", []):
        if gap.get("stage") in (stage, "all"):
            gaps.append({
                "id": _single_line(gap.get("id"), 40) or "GAP",
                "stage": _single_line(gap.get("stage"), 40) or "all",
                "kind": _single_line(gap.get("kind"), 100) or "unknown",
                "status": "OPEN" if gap.get("status") == "OPEN" else "MITIGATED",
                "note": _single_line(gap.get("note"), 500) or "UNKNOWN",
                "mitigation": _single_line(gap.get("mitigation"), 300) or "UNKNOWN",
            })
    bundle = {
        "status": "RESOLVED" if all_ok else "INVALID",
        "stage": stage,
        "version": entry.get("version") if isinstance(entry.get("version"), int) else None,
        "registry": registry_ref,
        "primary": primary_ref,
        "supports": supports,
        "pointers": pointers,
        "slots": slots,
        "gaps": gaps,
        "verification": "PASS" if all_ok else "FAIL",
        "detail": None if all_ok else "one or more prompt sources failed pinned hash/selector verification",
    }
    return bundle, registry_sources, primary_excerpt


def _resolve_repo_root(spec: Any, repo_path: str | Path | None,
                       plugin_root: str | Path | None) -> Path | None:
    candidates: list[str | Path] = []
    if repo_path is not None:
        candidates.append(repo_path)
    spec_repo = _securely_get(spec, "repo", None)
    if isinstance(spec_repo, (str, Path)) and str(spec_repo):
        if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", str(spec_repo)):
            candidates.append(spec_repo)
    if plugin_root is not None and spec_repo in (None, ""):
        candidates.append(plugin_root)
    for candidate in candidates:
        try:
            path = Path(candidate).expanduser().resolve()
        except (OSError, RuntimeError):
            continue
        if path.exists():
            return path
    return None


def _tree_paths(repo: Path | None, base_sha: str | None) -> list[str]:
    if repo is None or not base_sha or not SHA40_RE.fullmatch(base_sha):
        return []
    paths = _git_tree(repo, base_sha)
    return paths or []


def _resolve_project_standard(repo: Path | None, base_sha: str | None,
                              tree: list[str], spec: Any) -> tuple[
        dict[str, Any], dict[str, Any], list[dict[str, Any]], dict[str, str]]:
    files: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    excerpts: dict[str, str] = {}
    yaml_raw: bytes | None = None
    yaml_path: str | None = None
    yaml_sha: str | None = None
    yaml_version: str | None = None
    yaml_attrs: dict[str, Any] = {}
    tree_set = set(tree)
    for path in PROJECT_STANDARD_CANDIDATES:
        if path not in tree_set:
            continue
        raw, sha, error = _read_blob(repo, base_sha, path) if repo and base_sha else (None, None, "no repo")
        if raw is None:
            files.append(_ref(
                ref_id=path, kind="project_standard", path=path, status="UNKNOWN",
                freshness="UNKNOWN", authoritative=False,
                detail=f"NOT_RUN: {error} at pinned SHA", source_ref="UNKNOWN"))
            continue
        version = None
        if path in {"alphadev.yaml", "alphadev.yml"}:
            yaml_raw, yaml_path, yaml_sha = raw, path, sha
            yaml_attrs = _parse_alphadev_yaml(raw)
            version = str(yaml_attrs.get("version")) if yaml_attrs.get("version") else None
            yaml_version = version
            excerpts[path] = raw.decode("utf-8", "replace")
        elif path.endswith(".json"):
            doc = _json_from_bytes(raw)
            version = _version_from_doc(doc, "schema")
        elif path == "AGENTS.md":
            excerpts[path] = raw.decode("utf-8", "replace")
        ref = _ref(
            ref_id=path,
            kind="project_standard",
            path=path,
            sha256=sha,
            version=version,
            git_sha=base_sha,
            status="RESOLVED",
            freshness="CURRENT",
            authoritative=True,
        )
        files.append(ref)
        sources.append(_source(
            path=path, sha256=sha, git_sha=base_sha, role="project_standard",
            freshness="CURRENT", authoritative=True))
    status = "RESOLVED" if files and any(f["path"] == "AGENTS.md" and f["status"] == "RESOLVED" for f in files) else (
        "UNKNOWN"
    )
    detail = None if status == "RESOLVED" else "NOT_RUN: AGENTS.md project standard not found at pinned SHA"
    block = {
        "status": status,
        "revision": _sha256_bytes(_canonical_json([{"path": f["path"], "sha256": f["sha256"]} for f in files]).encode()) if files else None,
        "files": files,
        "detail": detail,
    }
    requested = _securely_get(spec, "project_profile", None)
    requested_clean = _sanitize_value(requested) if isinstance(requested, Mapping) else {}
    merged = dict(yaml_attrs) if yaml_attrs else {}
    merged.update(requested_clean or {})
    if yaml_path and requested_clean:
        source = "merged"
    elif yaml_path:
        source = "alphadev_yaml"
    elif requested_clean:
        source = "task_spec"
    else:
        source = "default"
    if source == "default":
        profile = {
            "profile_id": "default",
            "version": None,
            "path": None,
            "sha256": None,
            "status": "DEFAULT",
            "source": "default",
            "attributes": {},
        }
    else:
        profile_id = (
            merged.get("profile_id")
            or merged.get("profile")
            or merged.get("project.profile")
            or merged.get("project.name")
            or merged.get("name")
            or "alphadev"
        )
        version = merged.get("version") or yaml_version
        profile = {
            "profile_id": _single_line(profile_id, 200) or "alphadev",
            "version": _single_line(version, 100) if version else None,
            "path": yaml_path,
            "sha256": yaml_sha,
            "status": "RESOLVED",
            "source": source,
            "attributes": merged,
        }
    return block, profile, sources, excerpts


def _resolve_canon_refs(repo: Path | None, base_sha: str | None, tree: list[str],
                        spec: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    refs: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    tree_set = set(tree)
    seen: set[tuple[str, str]] = set()

    def add_ref(ref: dict[str, Any], source_role: str = "canon") -> None:
        key = (ref.get("path") or "", ref.get("source_ref") or "")
        if key in seen:
            return
        if len(refs) >= MAX_REFS_PER_KIND * 2:
            return
        seen.add(key)
        refs.append(ref)
        if ref["path"] and ref["sha256"] and base_sha and ref["status"] == "RESOLVED":
            sources.append(_source(
                path=ref["path"], sha256=ref["sha256"], git_sha=base_sha,
                role=source_role if source_role in {
                    "canon", "contract", "openapi", "event_contract", "sql_schema",
                    "sql_migration", "sql_function", "architecture_profile",
                    "architecture_policy", "architecture_baseline", "coverage_policy",
                    "prompt_registry", "prompt_source", "project_standard",
                    "wiki_context", "task_context", "xplan",
                } else "canon",
                freshness=ref["freshness"], authoritative=ref["authoritative"],
                detail=ref.get("detail")))

    for path in CANON_DOC_CANDIDATES:
        if path not in tree_set or repo is None or not base_sha:
            continue
        raw, sha, error = _read_blob(repo, base_sha, path, max_bytes=MAX_READ_BYTES)
        if raw is None:
            add_ref(_ref(
                ref_id=f"canon:{path}", kind="canon", path=path, status="UNKNOWN",
                freshness="UNKNOWN", authoritative=False,
                detail=f"NOT_RUN: {error} at pinned SHA", source_ref="UNKNOWN"))
            continue
        add_ref(_ref(
            ref_id=f"canon:{path}", kind="canon", path=path, sha256=sha,
            git_sha=base_sha, status="RESOLVED", freshness="CURRENT",
            authoritative=True), source_role="canon")
    contract_paths = []
    for path in tree:
        if _is_excluded_path(path):
            continue
        if path.startswith("contracts/") and path.lower().endswith((".json", ".yaml", ".yml")):
            contract_paths.append(path)
    for path in sorted(contract_paths)[:MAX_REFS_PER_KIND]:
        raw, sha, error = _read_blob(repo, base_sha, path, max_bytes=MAX_META_BYTES)
        if raw is None:
            add_ref(_ref(
                ref_id=f"contract:{path}", kind="contract", path=path, status="UNKNOWN",
                freshness="UNKNOWN", authoritative=False,
                detail=f"NOT_RUN: {error} at pinned SHA", source_ref="UNKNOWN"))
            continue
        doc = _json_from_bytes(raw) if path.lower().endswith(".json") else None
        version = _version_from_doc(doc, "schema") if doc is not None else _yaml_scalar(raw, "version")
        add_ref(_ref(
            ref_id=f"contract:{path}", kind="contract", path=path, sha256=sha,
            version=version, git_sha=base_sha, status="RESOLVED",
            freshness="CURRENT", authoritative=True), source_role="contract")
    raw_refs = _securely_get(spec, "canon_refs", None)
    if isinstance(raw_refs, (list, tuple)):
        for index, item in enumerate(list(raw_refs)[:MAX_REFS_PER_KIND]):
            item_id = f"task_canon:{index}"
            version = None
            expected = None
            path = None
            if isinstance(item, Mapping):
                path = item.get("path")
                item_id = _single_line(item.get("id"), 200) or (
                    f"task_canon:{path}" if path else item_id)
                version = item.get("version")
                expected = item.get("sha256") or item.get("hash")
            elif isinstance(item, str):
                path = item
                item_id = f"task_canon:{path}"
            if not isinstance(path, str) or not path.strip():
                add_ref(_ref(
                    ref_id=item_id, kind="canon", path=None, version=version,
                    status="UNKNOWN", freshness="UNKNOWN", authoritative=False,
                    detail="NOT_RUN: task canon reference has no path", source_ref="UNKNOWN"))
                continue
            path = path.strip()
            if path not in tree_set and not path.startswith(("contracts/", "docs/", "architecture/", "references/")) and path not in CANON_DOC_CANDIDATES:
                add_ref(_ref(
                    ref_id=item_id, kind="canon", path=path, version=version,
                    status="UNKNOWN", freshness="UNKNOWN", authoritative=False,
                    detail="NOT_RUN: task canon reference not present at pinned SHA",
                    source_ref="UNKNOWN"))
                continue
            raw, sha, error = _read_blob(repo, base_sha, path, max_bytes=MAX_META_BYTES) if repo and base_sha else (None, None, "no repo")
            if raw is None:
                add_ref(_ref(
                    ref_id=item_id, kind="canon", path=path, version=version,
                    status="UNKNOWN", freshness="UNKNOWN", authoritative=False,
                    detail=f"NOT_RUN: {error} at pinned SHA", source_ref="UNKNOWN"))
                continue
            if expected and str(expected) != sha:
                add_ref(_ref(
                    ref_id=item_id, kind="canon", path=path, sha256=sha,
                    version=version, git_sha=base_sha, status="INVALID",
                    freshness="STALE", authoritative=False,
                    detail=f"task-supplied sha256 mismatch (expected {expected})"),
                    source_role="canon")
            else:
                add_ref(_ref(
                    ref_id=item_id, kind="canon", path=path, sha256=sha,
                    version=version, git_sha=base_sha, status="RESOLVED",
                    freshness="CURRENT", authoritative=True), source_role="canon")
    return refs, sources


def _contract_kind(path: str, raw: bytes) -> tuple[str | None, str | None]:
    lower = path.lower()
    if lower.endswith(".json"):
        doc = _json_from_bytes(raw)
        if isinstance(doc, Mapping):
            if "openapi" in doc:
                return "openapi", _version_from_doc(doc, "openapi")
            if "asyncapi" in doc:
                return "event_contract", _version_from_doc(doc, "event_contract")
            if "event" in lower or "/events/" in lower or "asyncapi" in lower:
                return "event_contract", _version_from_doc(doc, "event_contract")
        if "openapi" in lower or "swagger" in lower:
            return "openapi", None
        if "asyncapi" in lower or "event" in lower or "/events/" in lower:
            return "event_contract", None
        return None, None
    # YAML contracts: bounded header check only.
    try:
        head = raw[:8192].decode("utf-8", "replace")
    except Exception:
        return None, None
    if re.search(r"^\s*openapi\s*:", head, re.M) or "openapi" in lower or "swagger" in lower:
        return "openapi", _yaml_scalar(raw, "version")
    if re.search(r"^\s*asyncapi\s*:", head, re.M) or "asyncapi" in lower or "event" in lower or "/events/" in lower:
        return "event_contract", _yaml_scalar(raw, "version")
    return None, None


def _resolve_contract_revisions(repo: Path | None, base_sha: str | None,
                                tree: list[str]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    openapi: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    candidates: list[str] = []
    for path in tree:
        if _is_excluded_path(path):
            continue
        lower = path.lower()
        if not lower.endswith((".json", ".yaml", ".yml")):
            continue
        if (lower.startswith(("contracts/", "api/", "openapi/", "events/", "schemas/"))
                or any(token in lower for token in ("openapi", "asyncapi", "swagger", "event"))):
            candidates.append(path)
    for path in sorted(candidates)[:MAX_REFS_PER_KIND * 2]:
        if repo is None or not base_sha:
            continue
        raw, sha, error = _read_blob(repo, base_sha, path, max_bytes=MAX_META_BYTES)
        if raw is None:
            continue
        kind, version = _contract_kind(path, raw)
        if kind is None:
            continue
        if kind == "openapi" and len(openapi) < MAX_REFS_PER_KIND:
            ref = _ref(
                ref_id=f"contract:{path}", kind="openapi", path=path, sha256=sha,
                version=version, git_sha=base_sha, status="RESOLVED",
                freshness="CURRENT", authoritative=True)
            openapi.append(ref)
            sources.append(_source(
                path=path, sha256=sha, git_sha=base_sha, role="openapi",
                freshness="CURRENT", authoritative=True))
        elif kind == "event_contract" and len(events) < MAX_REFS_PER_KIND:
            ref = _ref(
                ref_id=f"contract:{path}", kind="event_contract", path=path, sha256=sha,
                version=version, git_sha=base_sha, status="RESOLVED",
                freshness="CURRENT", authoritative=True)
            events.append(ref)
            sources.append(_source(
                path=path, sha256=sha, git_sha=base_sha, role="event_contract",
                freshness="CURRENT", authoritative=True))
    openapi.sort(key=lambda item: item["path"] or "")
    events.sort(key=lambda item: item["path"] or "")
    if openapi or events:
        body = [
            {"path": ref["path"], "sha256": ref["sha256"]}
            for ref in [*openapi, *events]
        ]
        revision = _sha256_text(_canonical_json(body))
        status = "RESOLVED"
        detail = None
    else:
        revision = None
        status = "UNKNOWN"
        detail = "NOT_RUN: no OpenAPI or event contracts found at pinned SHA"
    return {
        "status": status,
        "revision": revision,
        "openapi": openapi,
        "events": events,
        "detail": detail,
    }, sources


def _discover_sql(repo: Path | None, base_sha: str | None,
                  tree: list[str]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    files: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    paths = [p for p in tree if p.lower().endswith(".sql") and not _is_excluded_path(p)]
    for path in sorted(paths)[:MAX_REFS_PER_KIND * 2]:
        raw, sha, error = _read_blob(repo, base_sha, path, max_bytes=MAX_READ_BYTES) if repo and base_sha else (None, None, "no repo")
        if raw is None:
            files.append(_ref(
                ref_id=f"sql:{path}", kind="sql_schema", path=path,
                status="UNKNOWN", freshness="UNKNOWN", authoritative=False,
                detail=f"NOT_RUN: {error} at pinned SHA", source_ref="UNKNOWN"))
            continue
        lower = path.lower()
        text_head = raw[:8192].decode("utf-8", "replace")
        if "migration" in lower or re.search(r"(^|/)\d+[_-]", lower):
            kind = "sql_migration"
        elif "function" in lower or re.search(r"(?i)create\s+(or\s+replace\s+)?function", text_head):
            kind = "sql_function"
        else:
            kind = "sql_schema"
        version_match = re.search(r"(?:^|/)(\d+)[_-]", lower)
        version = version_match.group(1) if version_match else None
        ref = _ref(
            ref_id=f"sql:{path}", kind=kind, path=path, sha256=sha, version=version,
            git_sha=base_sha, status="RESOLVED", freshness="CURRENT", authoritative=True)
        files.append(ref)
        sources.append(_source(
            path=path, sha256=sha, git_sha=base_sha, role=kind,
            freshness="CURRENT", authoritative=True))
    if files:
        revision = _sha256_text(_canonical_json([
            {"path": ref["path"], "sha256": ref["sha256"]} for ref in files
        ]))
        status = "RESOLVED" if all(ref["status"] == "RESOLVED" for ref in files) else "UNKNOWN"
    else:
        revision = None
        status = "UNKNOWN"
    return {
        "status": status,
        "revision": revision,
        "files": files,
        "detail": None if status == "RESOLVED" else "NOT_RUN: no SQL schema/migrations/functions found at pinned SHA",
    }, sources


def _discover_architecture(repo: Path | None, base_sha: str | None,
                           tree: list[str], spec: Any) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    files: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    paths = []
    for path in tree:
        if _is_excluded_path(path):
            continue
        lower = path.lower()
        if lower.startswith("architecture/") and lower.endswith((".json", ".yaml", ".yml")):
            paths.append(path)
        elif lower.endswith((".json", ".yaml", ".yml")) and (
                "architecture-profile" in lower or "architecture_profile" in lower):
            paths.append(path)
    for path in sorted(paths)[:MAX_REFS_PER_KIND]:
        raw, sha, error = _read_blob(repo, base_sha, path, max_bytes=MAX_META_BYTES) if repo and base_sha else (None, None, "no repo")
        if raw is None:
            files.append(_ref(
                ref_id=f"architecture:{path}", kind="architecture_profile", path=path,
                status="UNKNOWN", freshness="UNKNOWN", authoritative=False,
                detail=f"NOT_RUN: {error} at pinned SHA", source_ref="UNKNOWN"))
            continue
        doc = _json_from_bytes(raw) if path.lower().endswith(".json") else None
        lower = path.lower()
        if "baseline" in lower:
            kind = "architecture_baseline"
        elif "policy" in lower or "module-boundaries" in lower:
            kind = "architecture_policy"
        else:
            kind = "architecture_profile"
        version = _version_from_doc(doc, "schema") if doc is not None else _yaml_scalar(raw, "version")
        ref = _ref(
            ref_id=f"architecture:{path}", kind=kind, path=path, sha256=sha,
            version=version, git_sha=base_sha, status="RESOLVED",
            freshness="CURRENT", authoritative=True)
        files.append(ref)
        sources.append(_source(
            path=path, sha256=sha, git_sha=base_sha, role=kind,
            freshness="CURRENT", authoritative=True))
        if isinstance(doc, Mapping):
            raw_violations = doc.get("baseline_violations")
            if isinstance(raw_violations, list):
                for index, violation in enumerate(raw_violations):
                    if len(violations) >= MAX_VIOLATIONS:
                        break
                    if not isinstance(violation, Mapping):
                        continue
                    vid = violation.get("key") or violation.get("id") or f"baseline:{index}"
                    detail_parts = []
                    if violation.get("detail"):
                        detail_parts.append(str(violation["detail"]))
                    if isinstance(violation.get("contexts"), list):
                        detail_parts.append("contexts=" + ",".join(str(x) for x in violation["contexts"]))
                    if isinstance(violation.get("rule_ids"), list):
                        detail_parts.append("rules=" + ",".join(str(x) for x in violation["rule_ids"]))
                    violations.append({
                        "id": _single_line(vid, 300),
                        "kind": _single_line(violation.get("kind") or "baseline_violation", 100),
                        "path": path,
                        "source_ref": ref["source_ref"],
                        "status": "BASELINED" if violation.get("kind") else "OPEN",
                        "detail": _single_line("; ".join(detail_parts), MAX_TEXT_FIELD) or None,
                    })
    requested = _securely_get(spec, "project_profile", None)
    if isinstance(requested, Mapping):
        extra = requested.get("unresolved_governance_violations") or requested.get("unresolved_violations")
        if isinstance(extra, list):
            for index, item in enumerate(extra[:MAX_VIOLATIONS - len(violations)]):
                text = item.get("detail") if isinstance(item, Mapping) else item
                vid = item.get("id") if isinstance(item, Mapping) and item.get("id") else f"profile_violation:{index}"
                violations.append({
                    "id": _single_line(vid, 300),
                    "kind": "profile_violation",
                    "path": None,
                    "source_ref": "UNKNOWN",
                    "status": "OPEN",
                    "detail": _single_line(text, MAX_TEXT_FIELD) or None,
                })
    if files:
        revision = _sha256_text(_canonical_json([
            {"path": ref["path"], "sha256": ref["sha256"]} for ref in files
        ]))
        status = "RESOLVED" if all(ref["status"] == "RESOLVED" for ref in files) else "UNKNOWN"
    else:
        revision = None
        status = "UNKNOWN"
    return {
        "status": status,
        "revision": revision,
        "files": files,
        "detail": None if status == "RESOLVED" else "NOT_RUN: no architecture profile/policy/baseline JSON found at pinned SHA",
    }, sources, violations


def _discover_coverage(repo: Path | None, base_sha: str | None,
                       tree: list[str]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    files: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    paths: list[str] = []
    for path in tree:
        if _is_excluded_path(path) or not path.lower().endswith((".json", ".yaml", ".yml", ".toml")):
            continue
        lower = path.lower()
        base = lower.rsplit("/", 1)[-1]
        if ("coverage-policy" in lower or "coverage_policy" in lower
                or lower.startswith("coverage/")
                or base in {"codecov.yml", "codecov.yaml", ".codecov.yml", "codecov.toml"}
                or base == "pyproject.toml"):
            paths.append(path)
    for path in sorted(paths)[:MAX_REFS_PER_KIND]:
        raw, sha, error = _read_blob(repo, base_sha, path, max_bytes=MAX_META_BYTES) if repo and base_sha else (None, None, "no repo")
        if raw is None:
            continue
        lower = path.lower()
        if lower.endswith("pyproject.toml"):
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if "[tool.coverage" not in text:
                continue
        version = None
        if lower.endswith(".json"):
            version = _version_from_doc(_json_from_bytes(raw), "schema")
        else:
            version = _yaml_scalar(raw, "version")
        ref = _ref(
            ref_id=f"coverage:{path}", kind="coverage_policy", path=path,
            sha256=sha, version=version, git_sha=base_sha, status="RESOLVED",
            freshness="CURRENT", authoritative=True)
        files.append(ref)
        sources.append(_source(
            path=path, sha256=sha, git_sha=base_sha, role="coverage_policy",
            freshness="CURRENT", authoritative=True))
    if files:
        revision = _sha256_text(_canonical_json([
            {"path": ref["path"], "sha256": ref["sha256"]} for ref in files
        ]))
        status = "RESOLVED"
    else:
        revision = None
        status = "UNKNOWN"
    return {
        "status": status,
        "revision": revision,
        "files": files,
        "detail": None if status == "RESOLVED" else "NOT_RUN: no coverage policy/config found at pinned SHA",
    }, sources


def _resolve_wiki_context(repo: Path | None, base_sha: str | None, tree: list[str],
                          spec: Any) -> tuple[dict[str, Any], list[dict[str, Any]], list[tuple[str, str]]]:
    files: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    excerpts: list[tuple[str, str]] = []
    tree_set = set(tree)
    candidates = ["wiki/graph/context_brief.md"]
    context_files = _securely_get(spec, "context_files", None)
    if isinstance(context_files, (list, tuple)):
        for item in context_files:
            if isinstance(item, str) and item.strip() and item not in candidates:
                candidates.append(item.strip())
    for path in candidates:
        if path not in tree_set and path not in {
            "wiki/graph/context_brief.md"
        }:
            if not (repo and base_sha):
                files.append(_ref(
                    ref_id=f"wiki:{path}", kind="wiki_context", path=path,
                    status="UNKNOWN", freshness="UNKNOWN", authoritative=False,
                    detail="NOT_RUN: no repo at pinned SHA", source_ref="UNKNOWN"))
            else:
                files.append(_ref(
                    ref_id=f"wiki:{path}", kind="wiki_context", path=path,
                    status="UNKNOWN", freshness="UNKNOWN", authoritative=False,
                    detail="NOT_RUN: requested context file not present at pinned SHA",
                    source_ref="UNKNOWN"))
            continue
        raw, sha, error = _read_blob(repo, base_sha, path) if repo and base_sha else (None, None, "no repo")
        if raw is None:
            files.append(_ref(
                ref_id=f"wiki:{path}", kind="wiki_context", path=path,
                status="UNKNOWN", freshness="UNKNOWN", authoritative=False,
                detail=f"NOT_RUN: {error} at pinned SHA", source_ref="UNKNOWN"))
            continue
        ref = _ref(
            ref_id=f"wiki:{path}", kind="wiki_context", path=path, sha256=sha,
            git_sha=base_sha, status="RESOLVED", freshness="STALE",
            authoritative=False,
            detail="historical Alpha-Wiki memory; current Git canon is authoritative")
        files.append(ref)
        sources.append(_source(
            path=path, sha256=sha, git_sha=base_sha, role="wiki_context",
            freshness="STALE", authoritative=False,
            detail="historical Alpha-Wiki memory; non-authoritative"))
        if path == "wiki/graph/context_brief.md" or path in (context_files or []):
            try:
                excerpts.append((path, raw.decode("utf-8", "replace")))
            except UnicodeDecodeError:
                pass
    resolved = any(ref["status"] == "RESOLVED" for ref in files)
    block = {
        "status": "RESOLVED" if resolved else "UNKNOWN",
        "authority": "HISTORICAL_NON_AUTHORITATIVE",
        "freshness": "STALE" if resolved else "NOT_RUN",
        "files": files,
        "detail": None if resolved else "NOT_RUN: no Alpha-Wiki context files found at pinned SHA",
    }
    return block, sources, excerpts


def _normalize_authorization(spec: Any) -> dict[str, Any]:
    raw = _securely_get(spec, "authorization", None)
    if raw is None:
        xplan = _securely_get(spec, "xplan", None)
        if isinstance(xplan, Mapping):
            approved = xplan.get("approved_by")
            if approved:
                raw = {"approved_by": approved, "source": "xplan_snapshot"}
    if isinstance(raw, Mapping):
        details = _sanitize_value(raw)
        approved_by = raw.get("approved_by") or raw.get("by")
        approved_text = _single_line(approved_by, 200) if approved_by else None
        scope = raw.get("scope")
        source = raw.get("source") or "task_spec"
        resolved = bool(approved_text or scope or details)
        return {
            "status": "RESOLVED" if resolved else "UNKNOWN",
            "approved_by": approved_text,
            "source": _single_line(source, 100) if source else None,
            "scope": _single_line(scope, 300) if scope else None,
            "details": details,
            "detail": None if resolved else "authorization object supplied without approved_by/scope; not assumed",
        }
    if isinstance(raw, str) and raw.strip():
        return {
            "status": "RESOLVED",
            "approved_by": _single_line(raw, 200),
            "source": "task_spec",
            "scope": None,
            "details": {},
            "detail": None,
        }
    return {
        "status": "UNKNOWN",
        "approved_by": None,
        "source": None,
        "scope": None,
        "details": {},
        "detail": "NOT_RUN: no authorization supplied; not required for read-only context assembly",
    }


def _normalize_model_policy(spec: Any) -> dict[str, Any]:
    """Normalize optional TaskSpec.model_policy into a receipt-safe block.

    The factory only carries/renders the policy selection; it does not execute
    provider routing. Omitting the field preserves legacy NOT_RUN semantics.
    """
    raw = _securely_get(spec, "model_policy", None)
    if raw in (None, {}):
        return {
            "status": "NOT_RUN",
            "source": None,
            "profile": None,
            "level": None,
            "task_class": None,
            "escalation_reason": None,
            "policy_status": None,
            "detail": "NOT_RUN: no model_policy supplied",
        }
    if not isinstance(raw, Mapping):
        raise GovernanceContextError("model_policy must be an object or null")
    profile = raw.get("profile")
    if not isinstance(profile, str) or profile not in MODEL_POLICY_PROFILES:
        raise GovernanceContextError(
            f"model_policy.profile must be one of {sorted(MODEL_POLICY_PROFILES)}"
        )
    level = raw.get("level")
    if level is not None and (not isinstance(level, str) or level not in MODEL_POLICY_LEVELS):
        raise GovernanceContextError("model_policy.level must be null or one of L1, L2, L3")
    task_class = raw.get("task_class")
    if task_class is not None and (not isinstance(task_class, str) or not task_class.strip()):
        raise GovernanceContextError("model_policy.task_class must be a non-empty string or null")
    escalation_reason = raw.get("escalation_reason")
    if escalation_reason is not None and (
        not isinstance(escalation_reason, str) or not escalation_reason.strip()
    ):
        raise GovernanceContextError("model_policy.escalation_reason must be a non-empty string or null")
    policy_status = raw.get("policy_status")
    if policy_status is not None and (
        not isinstance(policy_status, str) or not policy_status.strip()
    ):
        raise GovernanceContextError("model_policy.policy_status must be a non-empty string or null")
    return {
        "status": "RESOLVED",
        "source": "task_spec",
        "profile": profile,
        "level": level,
        "task_class": _single_line(task_class, 120) if task_class else None,
        "escalation_reason": _single_line(escalation_reason, 300) if escalation_reason else None,
        "policy_status": _single_line(policy_status, 120) if policy_status else None,
        "detail": None,
    }


def _normalize_criteria(spec: Any) -> tuple[list[str], str]:
    raw = _securely_get(spec, "acceptance_criteria", None)
    if (raw is None or raw == []) and isinstance(_securely_get(spec, "xplan", None), Mapping):
        xplan = _securely_get(spec, "xplan", None)
        raw = xplan.get("acceptance_criteria")
        if raw is None and isinstance(xplan.get("requirements"), Mapping):
            raw = xplan["requirements"].get("acceptance_criteria")
    items: list[str] = []
    if isinstance(raw, str) and raw.strip():
        items = [raw]
    elif isinstance(raw, (list, tuple)):
        items = [item for item in raw if isinstance(item, str) and item.strip()]
    clean: list[str] = []
    for item in items[:50]:
        text = _single_line(item, 2000)
        if text:
            clean.append(text)
    return clean, ("RESOLVED" if clean else "UNKNOWN")


def _normalize_required_tests(spec: Any) -> list[str]:
    tests: list[str] = []
    command = _securely_get(spec, "test_command", None)
    if isinstance(command, (list, tuple)) and command:
        rendered = " ".join(_single_line(part, 300) for part in command if str(part).strip())
        if rendered:
            tests.append(rendered[:1000])
    extra = _securely_get(spec, "required_tests", None)
    if isinstance(extra, (list, tuple)):
        for item in extra[:20]:
            if isinstance(item, str) and item.strip():
                text = _single_line(item, 1000)
                if text and text not in tests:
                    tests.append(text)
    return tests


def _identity(spec: Any, profile: Mapping[str, Any]) -> dict[str, Any]:
    attrs = profile.get("attributes") if isinstance(profile.get("attributes"), Mapping) else {}
    xplan = _securely_get(spec, "xplan", None)
    xplan_run_id = None
    if isinstance(xplan, Mapping):
        binding = xplan.get("binding")
        if isinstance(binding, Mapping):
            xplan_run_id = binding.get("run_id")
        xplan_run_id = xplan_run_id or xplan.get("run_id")

    def pick(field: str, *fallbacks: Any) -> tuple[str, str | None]:
        value = _securely_get(spec, field, None)
        if value is not None and str(value).strip():
            return _single_line(value, 200), "task_spec"
        for source_name, fallback in fallbacks:
            if fallback is not None and str(fallback).strip():
                return _single_line(fallback, 200), source_name
        return "UNKNOWN", None

    agent_id, agent_src = pick("agent_id", ("profile", attrs.get("agent_id")))
    role_id, role_src = pick("role_id", ("profile", attrs.get("role_id")))
    team_id, team_src = pick("team_id", ("profile", attrs.get("team_id")))
    run_id, run_src = pick(
        "run_id", ("profile", attrs.get("run_id")), ("xplan", xplan_run_id))
    session_id, session_src = pick("session_id", ("profile", attrs.get("session_id")))
    task_id = _single_line(_securely_get(spec, "task_id", ""), 200)
    if not task_id:
        raise GovernanceContextError("TaskSpec.task_id is required")
    parent = _securely_get(spec, "parent_session_id", None) or attrs.get("parent_session_id")
    parent_id = _single_line(parent, 200) if parent and str(parent).strip() else None
    values = [agent_id, role_id, team_id, run_id, session_id]
    unknown_count = sum(1 for value in values if value == "UNKNOWN")
    if unknown_count == 0:
        status = "RESOLVED"
    elif unknown_count == len(values):
        status = "UNKNOWN"
    else:
        status = "PARTIAL"
    sources = {src for src in (agent_src, role_src, team_src, run_src, session_src) if src}
    if not sources:
        identity_source = "UNKNOWN"
    elif len(sources) > 1:
        identity_source = "mixed"
    else:
        identity_source = next(iter(sources))
    return {
        "agent_id": agent_id,
        "role_id": role_id,
        "team_id": team_id,
        "task_id": task_id,
        "run_id": run_id,
        "session_id": session_id,
        "parent_session_id": parent_id,
        "identity_status": status,
        "identity_source": identity_source,
    }


def _deterministic_timestamp(repo: Path | None, base_sha: str | None,
                             observed_at: str | None) -> str:
    if observed_at and TIMESTAMP_RE.fullmatch(observed_at):
        return observed_at
    if observed_at:
        raise GovernanceContextError("observed_at must be UTC YYYY-MM-DDTHH:MM:SSZ")
    if repo is not None and base_sha:
        code, out, _ = _git(repo, ["show", "-s", "--format=%cI", base_sha])
        if code == 0 and out.strip():
            raw = out.strip()
            match = re.match(r"^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2}):(\d{2})", raw)
            if match:
                return f"{match.group(1)}T{match.group(2)}:{match.group(3)}:{match.group(4)}Z"
    return "1970-01-01T00:00:00Z"


def _repo_state(repo: Path | None, repo_label: str, base_sha: str, candidate_sha: str | None) -> dict[str, Any]:
    if repo is None:
        return {
            "status": "UNKNOWN",
            "repo": repo_label,
            "base_sha": base_sha,
            "candidate_sha": candidate_sha,
            "candidate_status": "UNKNOWN" if candidate_sha else "NOT_RUN",
            "commit_subject": None,
            "commit_time": None,
            "detail": "NOT_RUN: repository path not accessible locally (no network accessed)",
        }
    exists = _git_commit_exists(repo, base_sha)
    if not exists:
        return {
            "status": "UNKNOWN",
            "repo": repo_label,
            "base_sha": base_sha,
            "candidate_sha": candidate_sha,
            "candidate_status": "UNKNOWN" if candidate_sha else "NOT_RUN",
            "commit_subject": None,
            "commit_time": None,
            "detail": f"NOT_RUN: base SHA {base_sha} not present in local repository",
        }
    code, subject_out, _ = _git(repo, ["show", "-s", "--format=%s", base_sha])
    subject = _single_line(subject_out, 300) if code == 0 and subject_out.strip() else None
    code, time_out, _ = _git(repo, ["show", "-s", "--format=%cI", base_sha])
    commit_time = _single_line(time_out, 64) if code == 0 and time_out.strip() else None
    candidate_status = "NOT_RUN"
    detail = None
    if candidate_sha:
        if _git_commit_exists(repo, candidate_sha):
            candidate_status = "PINNED"
        else:
            candidate_status = "UNKNOWN"
            detail = f"candidate SHA {candidate_sha} not present in local repository"
    return {
        "status": "RESOLVED",
        "repo": repo_label,
        "base_sha": base_sha,
        "candidate_sha": candidate_sha,
        "candidate_status": candidate_status,
        "commit_subject": subject,
        "commit_time": commit_time,
        "detail": detail,
    }


def compute_binding_id(binding: Mapping[str, Any]) -> str:
    body = {key: value for key, value in binding.items() if key != "binding_id"}
    return "acb-" + _sha256_text(_canonical_json(body))[:16]


def _validate_ref(ref: Any, field: str, problems: list[str]) -> None:
    if not isinstance(ref, Mapping):
        problems.append(f"{field} must be an object")
        return
    required = {"id", "kind", "path", "sha256", "version", "source_ref", "status",
                "freshness", "authoritative", "detail"}
    if set(ref) != required:
        problems.append(f"{field} keys mismatch")
        return
    if not isinstance(ref.get("source_ref"), str) or not SOURCE_REF_RE.fullmatch(ref["source_ref"]):
        problems.append(f"{field}.source_ref is not path@SHA#sha256 or UNKNOWN")
    if ref.get("status") == "RESOLVED":
        if not isinstance(ref.get("path"), str) or not ref["path"]:
            problems.append(f"{field}.path missing for resolved ref")
        if not isinstance(ref.get("sha256"), str) or not SHA64_RE.fullmatch(ref["sha256"]):
            problems.append(f"{field}.sha256 invalid for resolved ref")
        if ref["source_ref"] != "UNKNOWN" and isinstance(ref.get("path"), str):
            if not ref["source_ref"].startswith(ref["path"]):
                problems.append(f"{field}.source_ref path mismatch")
            if ref["source_ref"].endswith(f"#sha256:{ref['sha256']}"):
                pass
            elif "@sha256:" in ref["source_ref"] and ref["source_ref"].endswith(ref["sha256"]):
                pass
            else:
                problems.append(f"{field}.source_ref hash mismatch")
    if ref.get("freshness") not in {"CURRENT", "STALE", "HISTORICAL", "UNKNOWN", "NOT_RUN"}:
        problems.append(f"{field}.freshness invalid")


def validate_binding(binding: Any) -> list[str]:
    """Return structural/semantic problems for a binding; empty list means valid."""
    problems: list[str] = []
    if not isinstance(binding, Mapping):
        return ["binding must be an object"]
    required = {
        "schema", "version", "binding_id", "generated_at",
        "agent_id", "role_id", "team_id", "task_id", "run_id", "session_id",
        "parent_session_id", "identity_status", "identity_source",
        "repo", "base_sha", "candidate_sha", "project_profile",
        "prompt_stage", "prompt_bundle", "project_standard", "canon_refs",
        "contract_revisions", "sql_schema_revision", "architecture_profile_revision",
        "coverage_policy_revision", "required_tests", "acceptance_criteria",
        "acceptance_criteria_status", "authorization", "checkpoint_handoff_ref",
        "unresolved_governance_violations", "alpha_wiki_context", "repo_state",
        "freshness", "verification", "sources",
    }
    optional = {"model_policy"}
    keys = set(binding)
    missing = sorted(required - keys)
    unknown = sorted(keys - required - optional)
    if missing or unknown:
        if missing:
            problems.append(f"missing keys: {', '.join(missing)}")
        if unknown:
            problems.append(f"unknown keys: {', '.join(unknown)}")
        return problems
    if binding.get("schema") != SCHEMA:
        problems.append(f"schema must be {SCHEMA}")
    if binding.get("version") != BINDING_VERSION:
        problems.append("version must be 1")
    if not isinstance(binding.get("generated_at"), str) or not TIMESTAMP_RE.fullmatch(binding["generated_at"]):
        problems.append("generated_at must be UTC timestamp")
    if not isinstance(binding.get("base_sha"), str) or not SHA40_RE.fullmatch(binding["base_sha"]):
        problems.append("base_sha must be 40-hex")
    candidate = binding.get("candidate_sha")
    if candidate is not None and (not isinstance(candidate, str) or not SHA40_RE.fullmatch(candidate)):
        problems.append("candidate_sha must be null or 40-hex")
    for field in ("agent_id", "role_id", "team_id", "task_id", "run_id", "session_id"):
        if not isinstance(binding.get(field), str) or not binding[field].strip() or len(binding[field]) > 200:
            problems.append(f"{field} must be a non-empty identity string")
    if binding.get("identity_status") not in {"RESOLVED", "PARTIAL", "UNKNOWN"}:
        problems.append("identity_status invalid")
    if binding.get("identity_source") not in {"task_spec", "xplan", "profile", "mixed", "UNKNOWN"}:
        problems.append("identity_source invalid")
    if not isinstance(binding.get("repo"), str) or not binding["repo"].strip():
        problems.append("repo must be non-empty")
    if binding.get("prompt_stage") not in PROMPT_STAGES:
        problems.append("prompt_stage invalid")
    profile = binding.get("project_profile")
    if not isinstance(profile, Mapping) or set(profile) != {
            "profile_id", "version", "path", "sha256", "status", "source", "attributes"}:
        problems.append("project_profile shape invalid")
    if "model_policy" in binding:
        policy = binding.get("model_policy")
        if not isinstance(policy, Mapping) or set(policy) != set(MODEL_POLICY_FIELDS):
            problems.append("model_policy shape invalid")
        else:
            if policy.get("status") not in {"RESOLVED", "NOT_RUN"}:
                problems.append("model_policy.status invalid")
            if policy.get("source") not in {None, "task_spec"}:
                problems.append("model_policy.source invalid")
            if policy.get("profile") is not None and policy.get("profile") not in MODEL_POLICY_PROFILES:
                problems.append("model_policy.profile invalid")
            if policy.get("level") is not None and policy.get("level") not in MODEL_POLICY_LEVELS:
                problems.append("model_policy.level invalid")
            for field in ("task_class", "escalation_reason", "policy_status", "detail"):
                value = policy.get(field)
                if value is not None and (not isinstance(value, str) or len(value) > 500):
                    problems.append(f"model_policy.{field} must be a string or null")
    prompt_bundle = binding.get("prompt_bundle")
    if not isinstance(prompt_bundle, Mapping) or prompt_bundle.get("stage") != binding.get("prompt_stage"):
        problems.append("prompt_bundle shape/stage invalid")
    for field in ("project_standard", "sql_schema_revision", "architecture_profile_revision",
                  "coverage_policy_revision"):
        block = binding.get(field)
        if not isinstance(block, Mapping) or set(block) != {"status", "revision", "files", "detail"}:
            problems.append(f"{field} shape invalid")
            continue
        if not isinstance(block.get("files"), list):
            problems.append(f"{field}.files must be a list")
        else:
            for index, ref in enumerate(block["files"]):
                _validate_ref(ref, f"{field}.files[{index}]", problems)
    refs = binding.get("canon_refs")
    if not isinstance(refs, list):
        problems.append("canon_refs must be a list")
    else:
        for index, ref in enumerate(refs):
            _validate_ref(ref, f"canon_refs[{index}]", problems)
    contracts = binding.get("contract_revisions")
    if not isinstance(contracts, Mapping) or set(contracts) != {"status", "revision", "openapi", "events", "detail"}:
        problems.append("contract_revisions shape invalid")
    else:
        for key in ("openapi", "events"):
            if not isinstance(contracts.get(key), list):
                problems.append(f"contract_revisions.{key} must be a list")
            else:
                for index, ref in enumerate(contracts[key]):
                    _validate_ref(ref, f"contract_revisions.{key}[{index}]", problems)
    if not isinstance(binding.get("required_tests"), list) or not all(
            isinstance(item, str) and item for item in binding["required_tests"]):
        problems.append("required_tests must be a list of non-empty strings")
    if not isinstance(binding.get("acceptance_criteria"), list) or not all(
            isinstance(item, str) and item for item in binding["acceptance_criteria"]):
        problems.append("acceptance_criteria must be a list of non-empty strings")
    if binding.get("acceptance_criteria_status") not in {"RESOLVED", "UNKNOWN", "NOT_RUN"}:
        problems.append("acceptance_criteria_status invalid")
    authorization = binding.get("authorization")
    if not isinstance(authorization, Mapping) or set(authorization) != {
            "status", "approved_by", "source", "scope", "details", "detail"}:
        problems.append("authorization shape invalid")
    cp_ref = binding.get("checkpoint_handoff_ref")
    if not isinstance(cp_ref, Mapping) or set(cp_ref) != {"checkpoint", "handoff", "status"}:
        problems.append("checkpoint_handoff_ref shape invalid")
    for index, violation in enumerate(binding.get("unresolved_governance_violations") or []):
        if not isinstance(violation, Mapping):
            problems.append(f"unresolved_governance_violations[{index}] must be an object")
            continue
        if set(violation) != {"id", "kind", "path", "source_ref", "status", "detail"}:
            problems.append(f"unresolved_governance_violations[{index}] shape invalid")
        elif not isinstance(violation.get("source_ref"), str) or not SOURCE_REF_RE.fullmatch(violation["source_ref"]):
            problems.append(f"unresolved_governance_violations[{index}].source_ref invalid")
    wiki = binding.get("alpha_wiki_context")
    if not isinstance(wiki, Mapping) or set(wiki) != {"status", "authority", "freshness", "files", "detail"}:
        problems.append("alpha_wiki_context shape invalid")
    else:
        if wiki.get("authority") != "HISTORICAL_NON_AUTHORITATIVE":
            problems.append("alpha_wiki_context.authority must be HISTORICAL_NON_AUTHORITATIVE")
        if wiki.get("freshness") not in {"STALE", "NOT_RUN"}:
            problems.append("alpha_wiki_context.freshness must be STALE or NOT_RUN")
        for index, ref in enumerate(wiki.get("files") or []):
            _validate_ref(ref, f"alpha_wiki_context.files[{index}]", problems)
            if isinstance(ref, Mapping) and ref.get("authoritative") is not False:
                problems.append("alpha_wiki_context refs must be non-authoritative")
            if isinstance(ref, Mapping) and ref.get("status") == "RESOLVED" and ref.get("freshness") != "STALE":
                problems.append("resolved wiki context must be marked STALE")
    rstate = binding.get("repo_state")
    if not isinstance(rstate, Mapping) or set(rstate) != {
            "status", "repo", "base_sha", "candidate_sha", "candidate_status",
            "commit_subject", "commit_time", "detail"}:
        problems.append("repo_state shape invalid")
    freshness = binding.get("freshness")
    if not isinstance(freshness, Mapping) or set(freshness) != {
            "status", "canon_status", "wiki_status", "policy", "evaluated_at_sha", "detail"}:
        problems.append("freshness shape invalid")
    elif freshness.get("policy") != "current_git_canon_authoritative":
        problems.append("freshness.policy invalid")
    verification = binding.get("verification")
    if not isinstance(verification, Mapping) or set(verification) != {
            "status", "checks", "missing", "warnings"}:
        problems.append("verification shape invalid")
    else:
        if verification.get("status") not in {"PASS", "FAIL", "PARTIAL", "UNKNOWN", "NOT_RUN"}:
            problems.append("verification.status invalid")
        if not isinstance(verification.get("checks"), list):
            problems.append("verification.checks must be a list")
    sources = binding.get("sources")
    if not isinstance(sources, list):
        problems.append("sources must be a list")
    else:
        for index, source in enumerate(sources):
            if not isinstance(source, Mapping) or set(source) != {
                    "path", "sha256", "git_sha", "git_ref", "source_type", "role",
                    "freshness", "authoritative", "detail"}:
                problems.append(f"sources[{index}] shape invalid")
                continue
            if not isinstance(source.get("git_ref"), str) or not SOURCE_REF_RE.fullmatch(source["git_ref"]):
                problems.append(f"sources[{index}].git_ref invalid")
            if source.get("sha256") is not None and (
                    not isinstance(source.get("sha256"), str) or not SHA64_RE.fullmatch(source["sha256"])):
                problems.append(f"sources[{index}].sha256 invalid")
            if source.get("freshness") == "CURRENT" and source.get("authoritative") is not True:
                problems.append(f"sources[{index}] current source must be authoritative")
    if not problems:
        expected_id = compute_binding_id(binding)
        if binding.get("binding_id") != expected_id:
            problems.append(f"binding_id mismatch (expected {expected_id})")
        if _contains_secret(binding):
            problems.append("binding contains credential-shaped content")
    return problems


def _render_context(binding: Mapping[str, Any], repo: Path | None, base_sha: str,
                    spec: Any, prompt_excerpt: str | None,
                    standard_excerpts: Mapping[str, str],
                    wiki_excerpts: Iterable[tuple[str, str]]) -> str:
    lines: list[str] = []
    lines.append(f"# Canon-Aware Agent Context ({SCHEMA})")
    lines.append(f"- Binding: {binding['binding_id']}")
    lines.append(
        f"- Task: {binding['task_id']} | Agent: {binding['agent_id']} | Role: {binding['role_id']} "
        f"| Team: {binding['team_id']} | Run: {binding['run_id']} | Session: {binding['session_id']} "
        f"| Parent session: {binding['parent_session_id'] or 'NONE'}")
    lines.append(
        f"- Repo: {binding['repo']} | Base SHA: {binding['base_sha']} | "
        f"Candidate SHA: {binding['candidate_sha'] or 'NOT_RUN'}")
    lines.append(
        f"- Freshness: {binding['freshness']['status']} (Git canon authoritative; "
        f"Alpha-Wiki context is {binding['freshness']['wiki_status']})")
    missing = binding["verification"].get("missing") or []
    lines.append(
        f"- Verification: {binding['verification']['status']}"
        + (f" (missing/not-run: {', '.join(missing)})" if missing else ""))
    lines.append("")

    bundle = binding["prompt_bundle"]
    lines.append("## Base prompt")
    lines.append(f"- Stage: {binding['prompt_stage']} | Status: {bundle['status']} "
                 f"| Verification: {bundle['verification']}")
    registry = bundle.get("registry") or {}
    if registry:
        lines.append(f"- Registry: {registry.get('source_ref')} (version {registry.get('version')})")
    if bundle.get("pointers"):
        lines.append("- Pointers: " + " ; ".join(bundle["pointers"]))
    if bundle.get("gaps"):
        lines.append("- Prompt gaps: " + " ; ".join(
            f"{gap['id']}:{gap['status']}" for gap in bundle["gaps"]))
    if bundle.get("detail"):
        lines.append(f"- Detail: {bundle['detail']}")
    if prompt_excerpt:
        lines.append("")
        lines.append(sanitize_text(prompt_excerpt, 2500))
    lines.append("")

    policy = binding.get("model_policy") or {}
    lines.append("## Model policy")
    lines.append(
        f"- Status: {policy.get('status', 'NOT_RUN')} | Source: {policy.get('source') or 'NONE'} "
        f"| Profile: {policy.get('profile') or 'UNKNOWN'} | Level: {policy.get('level') or 'UNKNOWN'} "
        f"| Task class: {policy.get('task_class') or 'UNKNOWN'} "
        f"| Policy status: {policy.get('policy_status') or 'UNKNOWN'}")
    if policy.get("escalation_reason"):
        lines.append(f"- Escalation reason: {sanitize_text(policy['escalation_reason'], 300)}")
    if policy.get("detail"):
        lines.append(f"- Detail: {sanitize_text(policy['detail'], 300)}")
    lines.append("")

    lines.append("## Project Standard")
    lines.append(f"- Status: {binding['project_standard']['status']} | "
                 f"Profile: {binding['project_profile']['profile_id']} "
                 f"({binding['project_profile']['status']})")
    lines.append("- Refs: " + (" ; ".join(
        f"{ref['path']}@{ref['source_ref']}" for ref in binding["project_standard"]["files"]
        if ref.get("source_ref") != "UNKNOWN") or "UNKNOWN (NOT_RUN)"))
    for path, text in standard_excerpts.items():
        lines.append("")
        lines.append(f"### {path}")
        lines.append(sanitize_text(text, 4000))
    lines.append("")

    lines.append("## Task Specification")
    spec_obj = spec
    stress_fields = [
        ("task_id", binding["task_id"]),
        ("prompt_stage", binding["prompt_stage"]),
        ("owned_paths", ", ".join(str(x) for x in (_securely_get(spec_obj, "owned_paths", []) or [])) or "UNKNOWN"),
        ("base_ref", _securely_get(spec_obj, "base_ref", "main")),
        ("test_command", " ".join(str(x) for x in (_securely_get(spec_obj, "test_command", []) or []))),
        ("required_tests", " ; ".join(binding["required_tests"]) or "UNKNOWN"),
        ("authorization", binding["authorization"]["status"] + (
            f" by {binding['authorization']['approved_by']}"
            if binding["authorization"].get("approved_by") else "") + (
            f" scope={binding['authorization']['scope']}"
            if binding["authorization"].get("scope") else "")),
        ("project_profile", binding["project_profile"]["profile_id"]),
    ]
    for key, value in stress_fields:
        lines.append(f"- {key}: {sanitize_text(value, 600)}")
    task_brief = _securely_get(spec_obj, "task_brief", "")
    if isinstance(task_brief, str) and task_brief.strip():
        lines.append("")
        lines.append("### task_brief")
        lines.append(sanitize_text(task_brief, 2000))
    lines.append("")

    lines.append("## Acceptance criteria")
    if binding["acceptance_criteria"]:
        lines.append(f"- Status: {binding['acceptance_criteria_status']}")
        for criterion in binding["acceptance_criteria"]:
            lines.append(f"- {sanitize_text(criterion, 1000)}")
    else:
        lines.append("- UNKNOWN: no acceptance criteria supplied (NOT_RUN)")
    lines.append("")

    lines.append("## Alpha-Wiki context (historical, non-authoritative; current Git canon overrides)")
    lines.append(f"- Freshness: {binding['alpha_wiki_context']['freshness']} | "
                 f"Authority: {binding['alpha_wiki_context']['authority']}")
    lines.append("- The sections above (Project Standard, Task Specification, Governance refs) "
                 "and pinned Git canon override this historical memory. Do not treat historical "
                 "wiki text as current contract evidence.")
    for path, text in wiki_excerpts:
        lines.append("")
        lines.append(f"### {path} (HISTORICAL/STALE)")
        lines.append(sanitize_text(text, 3500))
    lines.append("")

    lines.append("## Repo state")
    rstate = binding["repo_state"]
    lines.append(f"- Status: {rstate['status']} | Repo: {rstate['repo']}")
    lines.append(f"- Base SHA: {rstate['base_sha']} | Commit: {rstate['commit_subject'] or 'UNKNOWN'} "
                 f"| Time: {rstate['commit_time'] or 'UNKNOWN'}")
    lines.append(f"- Candidate SHA: {rstate['candidate_sha'] or 'NOT_RUN'} "
                 f"({rstate['candidate_status']})")
    if rstate.get("detail"):
        lines.append(f"- Detail: {rstate['detail']}")
    lines.append("")

    lines.append("## Governance refs & revisions")
    contracts = binding["contract_revisions"]
    lines.append(
        f"- Contract revisions: {contracts['status']} revision={contracts['revision'] or 'UNKNOWN'} "
        f"openapi={len(contracts['openapi'])} events={len(contracts['events'])}")
    for ref in [*contracts["openapi"], *contracts["events"]]:
        lines.append(f"  - {ref['kind']}: {ref['source_ref']} version={ref['version'] or 'UNKNOWN'}")
    for label, block in (
        ("SQL schema revision", binding["sql_schema_revision"]),
        ("Architecture profile revision", binding["architecture_profile_revision"]),
        ("Coverage policy revision", binding["coverage_policy_revision"]),
    ):
        lines.append(f"- {label}: {block['status']} revision={block['revision'] or 'UNKNOWN'} "
                     f"files={len(block['files'])}")
        for ref in block["files"]:
            lines.append(f"  - {ref['source_ref']} version={ref['version'] or 'UNKNOWN'}")
        if block.get("detail"):
            lines.append(f"  - detail: {block['detail']}")
    lines.append(f"- Canon refs: {len(binding['canon_refs'])}")
    for ref in binding["canon_refs"]:
        lines.append(f"  - {ref['id']}: {ref['source_ref']} status={ref['status']} "
                     f"freshness={ref['freshness']} authoritative={ref['authoritative']}")
    violations = binding["unresolved_governance_violations"]
    lines.append(f"- Unresolved governance violations: {len(violations)}")
    for violation in violations:
        lines.append(f"  - {violation['id']} [{violation['status']}]: "
                     f"{violation['detail'] or 'UNKNOWN'} ({violation['source_ref']})")
    lines.append("")
    lines.append("## Sources")
    for source in binding["sources"]:
        lines.append(f"- {source['role']}: {source['path']} {source['git_ref']} "
                     f"freshness={source['freshness']} authoritative={source['authoritative']}")
    body = "\n".join(lines)
    return sanitize_text(body, MAX_RENDER_CHARS)


def _receipt_ref(ref: Any) -> dict[str, Any] | None:
    if not isinstance(ref, Mapping):
        return None
    return {
        "id": ref.get("id"),
        "kind": ref.get("kind"),
        "path": ref.get("path"),
        "sha256": ref.get("sha256"),
        "version": ref.get("version"),
        "source_ref": ref.get("source_ref"),
        "status": ref.get("status"),
        "freshness": ref.get("freshness"),
        "authoritative": bool(ref.get("authoritative")),
        "detail": ref.get("detail"),
    }


def _receipt_refs(refs: Any) -> list[dict[str, Any]]:
    if not isinstance(refs, list):
        return []
    return [view for view in (_receipt_ref(ref) for ref in refs) if view is not None]


def _receipt_block(block: Any) -> dict[str, Any]:
    if not isinstance(block, Mapping):
        return {"status": "UNKNOWN", "revision": None, "files": [], "detail": "missing block"}
    return {
        "status": block.get("status"),
        "revision": block.get("revision"),
        "files": _receipt_refs(block.get("files")),
        "detail": block.get("detail"),
    }


def _receipt_contracts(block: Any) -> dict[str, Any]:
    if not isinstance(block, Mapping):
        return {"status": "UNKNOWN", "revision": None, "openapi": [], "events": [],
                "detail": "missing block"}
    return {
        "status": block.get("status"),
        "revision": block.get("revision"),
        "openapi": _receipt_refs(block.get("openapi")),
        "events": _receipt_refs(block.get("events")),
        "detail": block.get("detail"),
    }


def binding_receipt(binding: Mapping[str, Any], spec: Any = None) -> dict[str, Any]:
    """Build a compact, deterministic, secret-free receipt for one binding.

    The receipt identifies the exact binding (same ``binding_digest`` a
    ``tools.context_continuity`` checkpoint records) and preserves the identity,
    prompt/project/task/acceptance/authorization fields and pinned canon,
    contract, SQL, architecture and coverage references without copying bodies.
    ``sources`` stay in the ContextResult/workflow receipt; only their count is
    repeated here.
    """
    problems = validate_binding(binding)
    if problems:
        raise GovernanceContextError("cannot build receipt for invalid binding: " + "; ".join(problems[:5]))
    profile = binding.get("project_profile") or {}
    bundle = binding.get("prompt_bundle") or {}
    wiki = binding.get("alpha_wiki_context") or {}
    receipt: dict[str, Any] = {
        "schema": RECEIPT_SCHEMA,
        "binding_schema": binding.get("schema"),
        "binding_id": binding.get("binding_id"),
        "binding_digest": _sha256_text(_canonical_json(binding)),
        "version": binding.get("version"),
        "generated_at": binding.get("generated_at"),
        "identity": {
            "agent_id": binding.get("agent_id"),
            "role_id": binding.get("role_id"),
            "team_id": binding.get("team_id"),
            "task_id": binding.get("task_id"),
            "run_id": binding.get("run_id"),
            "session_id": binding.get("session_id"),
            "parent_session_id": binding.get("parent_session_id"),
            "identity_status": binding.get("identity_status"),
            "identity_source": binding.get("identity_source"),
        },
        "repo": binding.get("repo"),
        "base_sha": binding.get("base_sha"),
        "candidate_sha": binding.get("candidate_sha"),
        "project_profile": {
            "profile_id": profile.get("profile_id"),
            "version": profile.get("version"),
            "path": profile.get("path"),
            "sha256": profile.get("sha256"),
            "status": profile.get("status"),
            "source": profile.get("source"),
            "attributes": _sanitize_value(profile.get("attributes") or {}),
        },
        "prompt_stage": binding.get("prompt_stage"),
        "prompt_bundle": {
            "status": bundle.get("status"),
            "stage": bundle.get("stage"),
            "version": bundle.get("version"),
            "verification": bundle.get("verification"),
            "registry": _receipt_ref(bundle.get("registry")),
            "primary": _receipt_ref(bundle.get("primary")),
            "supports": _receipt_refs(bundle.get("supports")),
            "pointers": list(bundle.get("pointers") or []),
            "gaps": _sanitize_value(bundle.get("gaps") or []),
            "detail": bundle.get("detail"),
        },
        "project_standard": _receipt_block(binding.get("project_standard")),
        "model_policy": _sanitize_value(binding.get("model_policy") or {}),
        "canon_refs": _receipt_refs(binding.get("canon_refs")),
        "contract_revisions": _receipt_contracts(binding.get("contract_revisions")),
        "sql_schema_revision": _receipt_block(binding.get("sql_schema_revision")),
        "architecture_profile_revision": _receipt_block(
            binding.get("architecture_profile_revision")),
        "coverage_policy_revision": _receipt_block(binding.get("coverage_policy_revision")),
        "required_tests": list(binding.get("required_tests") or []),
        "acceptance_criteria": list(binding.get("acceptance_criteria") or []),
        "acceptance_criteria_status": binding.get("acceptance_criteria_status"),
        "authorization": _sanitize_value(binding.get("authorization") or {}),
        "checkpoint_handoff_ref": _sanitize_value(
            binding.get("checkpoint_handoff_ref") or {}),
        "unresolved_governance_violations": _sanitize_value(
            binding.get("unresolved_governance_violations") or []),
        "alpha_wiki_context": {
            "status": wiki.get("status"),
            "authority": wiki.get("authority"),
            "freshness": wiki.get("freshness"),
            "files": _receipt_refs(wiki.get("files")),
            "detail": wiki.get("detail"),
        },
        "repo_state": _sanitize_value(binding.get("repo_state") or {}),
        "freshness": _sanitize_value(binding.get("freshness") or {}),
        "verification": _sanitize_value(binding.get("verification") or {}),
        "sources_count": len(binding.get("sources") or []),
    }
    if spec is not None:
        def spec_field(name: str, default: Any = None) -> Any:
            if isinstance(spec, Mapping):
                return spec.get(name, default)
            return getattr(spec, name, default)

        owned = spec_field("owned_paths", []) or []
        command = spec_field("test_command", []) or []
        context_files = spec_field("context_files", []) or []
        receipt["task_spec"] = {
            "task_id": binding.get("task_id"),
            "prompt_stage": binding.get("prompt_stage"),
            "owned_paths": [_single_line(item, 400) for item in owned if str(item).strip()],
            "base_ref": _single_line(spec_field("base_ref", "main"), 200),
            "test_command": [_single_line(item, 300) for item in command
                             if str(item).strip()],
            "task_brief": sanitize_text(spec_field("task_brief", "") or "", 2000),
            "context_files": [_single_line(item, 400) for item in context_files
                              if str(item).strip()],
            "project_profile_input": _sanitize_value(
                spec_field("project_profile", None) or {}),
            "model_policy_input": _sanitize_value(spec_field("model_policy", None) or {}),
        }
    return receipt


def resolve_context(spec: Any, *, repo_path: str | Path | None = None,
                    plugin_root: str | Path | None = None,
                    base_sha: str | None = None,
                    candidate_sha: str | None = None,
                    observed_at: str | None = None) -> dict[str, Any]:
    """Resolve one TaskSpec into a binding, rendered context section and sources."""
    plugin = plugin_root if plugin_root is not None else _securely_get(spec, "plugin_root", None)
    plugin_path = None
    if plugin:
        try:
            plugin_candidate = Path(plugin).expanduser().resolve()
            if plugin_candidate.exists():
                plugin_path = plugin_candidate
        except (OSError, RuntimeError):
            plugin_path = None
    repo = _resolve_repo_root(spec, repo_path, plugin_path)
    spec_repo = _securely_get(spec, "repo", None)
    # Keep the stable task-specified repository identity (origin URL/path) in
    # bindings/checkpoints/handoffs instead of a worker-local cache path.
    label_source = (
        spec_repo if isinstance(spec_repo, str) and spec_repo.strip()
        else (repo if repo is not None else (repo_path or "UNKNOWN"))
    )
    repo_label = _sanitize_repo_ref(label_source)
    if base_sha is None:
        if repo is not None:
            base_ref = _securely_get(spec, "base_ref", "main") or "main"
            if SHA40_RE.fullmatch(str(base_ref)):
                base_sha = str(base_ref)
            else:
                base_sha = _git_resolve_ref(repo, str(base_ref)) or _git_resolve_ref(repo, "HEAD")
        if base_sha is None:
            raise GovernanceContextError(
                "cannot resolve pinned base_sha (provide base_sha or a local git repository)")
    if not isinstance(base_sha, str) or not SHA40_RE.fullmatch(base_sha):
        if repo is not None:
            resolved = _git_resolve_ref(repo, str(base_sha))
            if resolved is None:
                raise GovernanceContextError(f"base_sha {base_sha!r} is not a 40-hex commit SHA")
            base_sha = resolved
        else:
            raise GovernanceContextError(f"base_sha {base_sha!r} is not a 40-hex commit SHA")
    if candidate_sha is None:
        candidate_sha = _securely_get(spec, "candidate_sha", None)
    if candidate_sha is not None and (not isinstance(candidate_sha, str) or not SHA40_RE.fullmatch(candidate_sha)):
        raise GovernanceContextError("candidate_sha must be null or a 40-hex commit SHA")
    prompt_stage = _securely_get(spec, "prompt_stage", "implement") or "implement"
    if prompt_stage not in PROMPT_STAGES:
        raise GovernanceContextError(f"unknown prompt_stage {prompt_stage!r}")

    tree = _tree_paths(repo, base_sha)
    prompt_bundle, prompt_sources, prompt_excerpt = _resolve_prompt_bundle(
        repo, base_sha, plugin_path, prompt_stage)
    project_standard, profile, standard_sources, standard_excerpts = _resolve_project_standard(
        repo, base_sha, tree, spec)
    canon_refs, canon_sources = _resolve_canon_refs(repo, base_sha, tree, spec)
    contract_revisions, contract_sources = _resolve_contract_revisions(repo, base_sha, tree)
    sql_revision, sql_sources = _discover_sql(repo, base_sha, tree)
    architecture_revision, architecture_sources, violations = _discover_architecture(
        repo, base_sha, tree, spec)
    coverage_revision, coverage_sources = _discover_coverage(repo, base_sha, tree)
    wiki_context, wiki_sources, wiki_excerpts = _resolve_wiki_context(
        repo, base_sha, tree, spec)
    identity = _identity(spec, profile)
    authorization = _normalize_authorization(spec)
    model_policy = _normalize_model_policy(spec)
    acceptance_criteria, acceptance_status = _normalize_criteria(spec)
    required_tests = _normalize_required_tests(spec)
    checkpoint = _securely_get(spec, "checkpoint_ref", None)
    handoff = _securely_get(spec, "handoff_ref", None)
    cp_clean = _single_line(checkpoint, 200) if checkpoint and str(checkpoint).strip() else None
    ho_clean = _single_line(handoff, 200) if handoff and str(handoff).strip() else None
    cp_status = (
        "RESOLVED" if cp_clean and ho_clean
        else "PARTIAL" if cp_clean or ho_clean
        else "NOT_RUN"
    )
    repo_state = _repo_state(repo, repo_label, base_sha, candidate_sha)
    generated_at = _deterministic_timestamp(repo, base_sha, observed_at)

    sources: list[dict[str, Any]] = []
    seen_sources: set[tuple[str, str, str]] = set()

    def add_sources(items: Iterable[dict[str, Any]]) -> None:
        for item in items:
            key = (item["path"], item["git_sha"] or "", item["sha256"] or "")
            if key in seen_sources:
                continue
            if len(sources) >= MAX_SOURCES:
                return
            seen_sources.add(key)
            sources.append(item)

    add_sources(standard_sources)
    add_sources(prompt_sources)
    # Specific contract/schema roles are recorded before generic canon aliases.
    add_sources(contract_sources)
    add_sources(sql_sources)
    add_sources(architecture_sources)
    add_sources(coverage_sources)
    add_sources(canon_sources)
    add_sources(wiki_sources)

    checks: list[dict[str, Any]] = []

    def check(check_id: str, status: str, *, required: bool, detail: str | None = None) -> None:
        checks.append({
            "id": check_id,
            "status": status,
            "required": required,
            "detail": _single_line(detail, MAX_TEXT_FIELD) if detail else None,
        })

    check("repo_state", "PASS" if repo_state["status"] == "RESOLVED" else "UNKNOWN",
          required=True, detail=repo_state.get("detail"))
    check("prompt_bundle",
          "PASS" if prompt_bundle["status"] == "RESOLVED" else (
              "UNKNOWN" if prompt_bundle["status"] == "UNKNOWN" else "FAIL"),
          required=True, detail=prompt_bundle.get("detail"))
    check("project_standard", "PASS" if project_standard["status"] == "RESOLVED" else "UNKNOWN",
          required=True, detail=project_standard.get("detail"))
    canon_resolved = [ref for ref in canon_refs if ref["status"] == "RESOLVED"]
    canon_bad = [ref for ref in canon_refs if ref["status"] in {"INVALID", "UNKNOWN", "NOT_RUN"}]
    check("canon_refs",
          "PASS" if canon_refs and not canon_bad else ("FAIL" if any(
              ref["status"] == "INVALID" for ref in canon_refs) else "UNKNOWN"),
          required=True,
          detail=None if canon_refs and not canon_bad else (
              f"{len(canon_bad)} canon ref(s) unresolved/invalid"))
    for check_id, block in (
        ("contract_revisions", contract_revisions),
        ("sql_schema_revision", sql_revision),
        ("architecture_profile_revision", architecture_revision),
        ("coverage_policy_revision", coverage_revision),
    ):
        if block["status"] == "RESOLVED":
            status = "PASS"
        elif block["status"] == "INVALID":
            status = "FAIL"
        else:
            status = "UNKNOWN"
        check(check_id, status, required=True, detail=block.get("detail"))
    check("alpha_wiki_context",
          "PASS" if wiki_context["status"] == "RESOLVED" else "UNKNOWN",
          required=False,
          detail=("historical/stale; non-authoritative" if wiki_context["status"] == "RESOLVED"
                  else wiki_context.get("detail")))
    check("acceptance_criteria", "PASS" if acceptance_criteria else "UNKNOWN",
          required=True,
          detail=None if acceptance_criteria else "NOT_RUN: no acceptance criteria supplied")
    check("required_tests", "PASS" if required_tests else "UNKNOWN",
          required=True,
          detail=None if required_tests else "NOT_RUN: no test_command/required tests supplied")
    check("authorization", "PASS" if authorization["status"] == "RESOLVED" else "UNKNOWN",
          required=False, detail=authorization.get("detail"))
    check("model_policy", "PASS" if model_policy["status"] == "RESOLVED" else "UNKNOWN",
          required=False, detail=model_policy.get("detail"))
    check("checkpoint_handoff_ref", "PASS" if cp_status == "RESOLVED" else "UNKNOWN",
          required=False,
          detail=None if cp_status == "RESOLVED" else f"{cp_status}: checkpoint/handoff refs not supplied")
    check("freshness", "PASS" if repo_state["status"] == "RESOLVED" else "UNKNOWN",
          required=True,
          detail=f"canon=CURRENT, wiki={wiki_context['freshness']} (historical; non-authoritative)")
    required_checks = [item for item in checks if item["required"]]
    if any(item["status"] == "FAIL" for item in required_checks):
        verification_status = "FAIL"
    elif all(item["status"] == "PASS" for item in required_checks):
        verification_status = "PASS"
    elif any(item["status"] == "PASS" for item in required_checks):
        verification_status = "PARTIAL"
    else:
        verification_status = "NOT_RUN" if all(
            item["status"] in {"NOT_RUN", "UNKNOWN"} for item in required_checks) else "UNKNOWN"
    missing = [item["id"] for item in checks if item["status"] != "PASS"]
    warnings: list[str] = []
    if violations:
        warnings.append(f"{len(violations)} unresolved/baselined governance violation(s) recorded")
    if wiki_context["status"] == "RESOLVED":
        warnings.append("Alpha-Wiki context is historical/stale and non-authoritative; Git canon overrides")
    if len(sources) >= MAX_SOURCES:
        warnings.append("source list truncated at configured limit")
    freshness = {
        "status": "CURRENT" if repo_state["status"] == "RESOLVED" else "UNKNOWN",
        "canon_status": "CURRENT" if repo_state["status"] == "RESOLVED" else "UNKNOWN",
        "wiki_status": wiki_context["freshness"],
        "policy": "current_git_canon_authoritative",
        "evaluated_at_sha": base_sha,
        "detail": "current Git canon is authoritative; Alpha-Wiki context is historical/stale"
        if wiki_context["status"] == "RESOLVED" else
        "current Git canon is authoritative; Alpha-Wiki context missing (NOT_RUN)",
    }
    binding: dict[str, Any] = {
        "schema": SCHEMA,
        "version": BINDING_VERSION,
        "binding_id": "",
        "generated_at": generated_at,
        **identity,
        "repo": repo_label,
        "base_sha": base_sha,
        "candidate_sha": candidate_sha,
        "project_profile": profile,
        "prompt_stage": prompt_stage,
        "prompt_bundle": prompt_bundle,
        "project_standard": project_standard,
        "model_policy": model_policy,
        "canon_refs": canon_refs,
        "contract_revisions": contract_revisions,
        "sql_schema_revision": sql_revision,
        "architecture_profile_revision": architecture_revision,
        "coverage_policy_revision": coverage_revision,
        "required_tests": required_tests,
        "acceptance_criteria": acceptance_criteria,
        "acceptance_criteria_status": acceptance_status,
        "authorization": authorization,
        "checkpoint_handoff_ref": {
            "checkpoint": cp_clean,
            "handoff": ho_clean,
            "status": cp_status,
        },
        "unresolved_governance_violations": violations,
        "alpha_wiki_context": wiki_context,
        "repo_state": repo_state,
        "freshness": freshness,
        "verification": {
            "status": verification_status,
            "checks": checks,
            "missing": missing,
            "warnings": warnings,
        },
        "sources": sources,
    }
    binding["binding_id"] = compute_binding_id(binding)
    problems = validate_binding(binding)
    if problems:
        raise GovernanceContextError("resolved binding failed validation: " + "; ".join(problems[:10]))
    rendered = _render_context(
        binding, repo, base_sha, spec, prompt_excerpt, standard_excerpts, wiki_excerpts)
    return {"binding": binding, "rendered": rendered, "sources": sources}


def uses_governance_context(spec: Any) -> bool:
    """True when optional AD-04/05 context fields are populated (non-legacy mode)."""
    if _securely_get(spec, "prompt_stage", "implement") not in {"", None, "implement"}:
        return True
    for field in ("task_brief", "project_profile", "model_policy", "authorization", "agent_id",
                  "role_id", "team_id", "run_id", "session_id", "parent_session_id",
                  "checkpoint_ref", "handoff_ref", "candidate_sha"):
        value = _securely_get(spec, field, None)
        if value not in (None, "", {}, []):
            return True
    for field in ("acceptance_criteria", "canon_refs", "required_tests"):
        value = _securely_get(spec, field, None)
        if value:
            return True
    return False
