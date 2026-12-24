"""Shared low-level primitives for canonical document governance.

Both ``tools.document_worker`` and ``tools.document_maintenance`` build on these
source-pinned policy, path, git and journal primitives. Keeping them in one
module removes the previous import cycle and preserves the public re-exports of
both higher-level modules.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile

import yaml


UPDATE_OPERATIONS = {
    "document-update",
    "document-register",
    "document-rename",
    "ingest",
    "evolve",
    "update",
}
ADD_OPERATIONS = {"document-register", "ingest", "bootstrap"}
DELETE_OPERATIONS = {"document-retire", "document-rename"}
STATE_DIR = Path(".alpha-wiki/maintenance")


@dataclass(frozen=True)
class DocumentPolicy:
    enabled: bool
    global_log: PurePosixPath
    canonical_files: frozenset[PurePosixPath]
    canonical_roots: tuple[PurePosixPath, ...]
    excluded_files: frozenset[PurePosixPath]
    excluded_roots: tuple[PurePosixPath, ...]

    def is_canonical(self, path: PurePosixPath) -> bool:
        if not path.parts or path.parts[0] in {"raw", ".git", ".alpha-wiki"}:
            return False
        if any(_is_within(path, self.global_log.parent / name) for name in ("graph", "render", "outputs")):
            return False
        if path.suffix.lower() != ".md":
            return False
        if path == self.global_log or path in self.excluded_files:
            return False
        if any(_is_within(path, root) for root in self.excluded_roots):
            return False
        return path in self.canonical_files or any(
            _is_within(path, root) for root in self.canonical_roots
        )


@dataclass(frozen=True)
class DocumentChange:
    status: str
    path: PurePosixPath
    old_path: PurePosixPath | None = None


def load_policy(config_path: Path, *, content: str | None = None) -> DocumentPolicy:
    data = yaml.safe_load(config_path.read_text() if content is None else content) or {}
    if not isinstance(data, dict):
        raise ValueError("configuration must be a YAML mapping")
    raw = data.get("document_governance") or {}
    if not isinstance(raw, dict):
        raise ValueError("document_governance must be a YAML mapping")
    for key in ("canonical_files", "canonical_roots", "excluded_files", "excluded_roots"):
        if not isinstance(raw.get(key, []), list):
            raise ValueError(f"document_governance.{key} must be a list of repository paths")
    return DocumentPolicy(
        enabled=bool(raw.get("enabled", False)),
        global_log=_posix(raw.get("global_log", "wiki/log.md")),
        canonical_files=frozenset(_posix(value) for value in raw.get("canonical_files", [])),
        canonical_roots=tuple(_posix(value) for value in raw.get("canonical_roots", [])),
        excluded_files=frozenset(_posix(value) for value in raw.get("excluded_files", [])),
        excluded_roots=tuple(_posix(value) for value in raw.get("excluded_roots", [])),
    )


def collect_changes(
    root: Path,
    *,
    staged: bool = False,
    base: str | None = None,
) -> list[DocumentChange]:
    args = ["diff"]
    if staged:
        args.append("--cached")
    elif base:
        args.append(base)
    elif not _has_head(root):
        args.append("--cached")
    else:
        args.append("HEAD")
    args.extend(["--name-status", "-z", "--find-renames", "--"])
    output = _git(root, args)
    changes = _parse_name_status(output)

    if not staged and base is None:
        untracked = _git(root, ["ls-files", "-z", "--others", "--exclude-standard"])
        known = {change.path for change in changes}
        for line in filter(None, untracked.split("\0")):
            path = _posix(line)
            if path not in known:
                changes.append(DocumentChange("A", path))
    return changes


def _infer_operation(changes: list[DocumentChange]) -> str:
    statuses = {change.status for change in changes}
    if statuses == {"A"}:
        return "document-register"
    if statuses == {"D"}:
        return "document-retire"
    if "R" in statuses:
        return "document-rename"
    return "document-update"


def _governed_change(policy: DocumentPolicy, change: DocumentChange) -> bool:
    return policy.is_canonical(change.path) or (
        change.old_path is not None and policy.is_canonical(change.old_path)
    )


def _required_identifiers(
    root: Path, change: DocumentChange, policy: DocumentPolicy, *, staged: bool, base: str | None,
) -> set[str]:
    identifiers = {f"`{change.path}`"}
    if change.old_path is not None:
        identifiers.add(f"`{change.old_path}`")
    for path in (change.path, change.old_path):
        if path is None or not _is_within(path, policy.global_log.parent):
            continue
        if staged and path == change.path and change.status != "D":
            content = _git(root, ["show", f":{path}"])
        elif path == change.old_path or change.status == "D":
            revision = base or "HEAD"
            content = _git(root, ["show", f"{revision}:{path}"])
        else:
            content = (root / path).read_text() if (root / path).exists() else ""
        slug = _slug_from_text(content, path.stem)
        identifiers.add(f"[[{slug}]]")
    return identifiers


def _page_slug(path: Path) -> str:
    try:
        text = path.read_text()
    except (OSError, UnicodeError):
        return path.stem
    return _slug_from_text(text, path.stem)


def _slug_from_text(text: str, default: str) -> str:
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.DOTALL)
    if not match:
        return default
    try:
        frontmatter = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError:
        return default
    return str(frontmatter.get("slug") or default) if isinstance(frontmatter, dict) else default


def _added_log_entries(
    root: Path,
    log_path: PurePosixPath,
    *,
    staged: bool,
    base: str | None,
) -> list[str]:
    absolute = root / log_path
    if not staged and not absolute.exists():
        return []
    args = ["diff"]
    if staged:
        args.append("--cached")
    elif base:
        args.append(base)
    elif not _has_head(root):
        args.append("--cached")
    else:
        args.append("HEAD")
    args.extend(["--unified=0", "--", str(log_path)])
    diff = _git(root, args)
    entries = [
        line[1:]
        for line in diff.splitlines()
        if line.startswith("+") and not line.startswith("+++") and line[1:].startswith("## [")
    ]
    if not entries and _is_untracked(root, log_path) and not staged and base is None:
        entries = [line for line in absolute.read_text().splitlines() if line.startswith("## [")]
    return entries


def _entry_identifiers(entry: str) -> set[str]:
    if "documents=" in entry:
        entry = entry.split("documents=", 1)[1].split(" | ", 1)[0]
    paths = {f"`{value}`" for value in re.findall(r"`([^`]+\.md)`", entry)}
    links = {f"[[{value}]]" for value in re.findall(r"\[\[([^\]|]+)(?:\|[^\]]+)?\]\]", entry)}
    return paths | links


def _operation(entry: str) -> str:
    match = re.match(r"^## \[[^\]]+\]\s+([^|]+)", entry)
    return match.group(1).strip().lower() if match else ""


def _parse_name_status(output: str) -> list[DocumentChange]:
    changes: list[DocumentChange] = []
    fields = iter(filter(None, output.split("\0")))
    for code in fields:
        status = code[0]
        first = next(fields)
        if status in {"R", "C"}:
            target = next(fields)
            changes.append(DocumentChange("R" if status == "R" else "A", _posix(target),
                                          _posix(first) if status == "R" else None))
        elif status in {"A", "M", "D", "T"}:
            changes.append(DocumentChange("M" if status == "T" else status, _posix(first)))
    return changes


def _is_untracked(root: Path, path: PurePosixPath) -> bool:
    output = _git(root, ["ls-files", "--others", "--exclude-standard", "--", str(path)])
    return bool(output.strip())


def _has_head(root: Path) -> bool:
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "HEAD"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0


def _git(root: Path, args: list[str]) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or f"git {' '.join(args)} failed")
    return result.stdout


def _posix(value: str | Path) -> PurePosixPath:
    normalized = str(value).replace(os.sep, "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    path = PurePosixPath(normalized)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise ValueError(f"expected a non-empty repository-relative path: {value}")
    return path


def _relative(root: Path, value: Path) -> PurePosixPath:
    path = value if value.is_absolute() else root / value
    return _posix(path.resolve().relative_to(root.resolve()))


def _is_within(path: PurePosixPath, root: PurePosixPath) -> bool:
    return path == root or root in path.parents


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _safe(root: Path, value: str | Path) -> Path:
    root = root.resolve()
    path = Path(value)
    if path.is_absolute():
        try:
            path = path.relative_to(root)
        except ValueError:
            # Resolve root aliases such as macOS /var, retaining the final name
            # so a symlink file itself is still rejected below.
            path = path.parent.resolve().relative_to(root) / path.name
    relative = _posix(path)
    target = root / relative
    target.resolve().relative_to(root)
    if any(candidate.is_symlink() for candidate in (target, *target.parents) if candidate != root.parent):
        raise ValueError(f"symlink paths are not supported for maintenance: {relative}")
    return target


def _atomic_text(path: Path, text: str) -> None:
    if path.exists() and path.read_bytes() == text.encode():
        return
    descriptor, temporary = tempfile.mkstemp(prefix=".alpha-wiki-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists():
            os.chmod(temporary, path.stat().st_mode & 0o777)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _write_json(path: Path, data: dict) -> None:
    _atomic_text(path, json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
