"""Reusable local repository extraction tooling for AlphaDev V6 (V6-A03).

Stdlib-only, deterministic, local-only helper that:

* extracts selected source paths from the current monorepo into a new local
  candidate git repository while preserving only relevant history (source
  repository is read-only; candidate refs/objects are independent);
* supports candidate-only packaging overlays and explicit path relocations
  (for example ``contracts/`` -> ``schemas/`` or ``factory/`` -> repository
  root) committed as a clearly separated overlay commit;
* verifies source immutability, preserved commit counts/messages, source file
  content, clean candidate refs and that old monorepo objects were pruned;
* produces deterministic candidate artifacts (``git archive`` tar normalized
  through gzip with zero mtime) and digests for draft Release BOMs;
* emits deterministic JSON receipts guarded by
  ``contracts/repository-extraction.schema.json``.

The tool never creates remote repositories, pushes, calls the network, reads
credentials, or mutates the source repository. Candidate repositories live
outside the source tree at an explicit ``--target`` path.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tarfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA_RECEIPT = "alphadev.repository-extraction-receipt/1"
SCHEMA_MANIFEST = "alphadev.repository-extraction-manifest/1"
SCHEMA_ARTIFACT = "alphadev.extraction-artifact/1"
TOOL_NAME = "tools.repo_extraction"
TOOL_VERSION = "1.0.0"

DEFAULT_BRANCH_PREFIX = "candidate/"
OVERLAY_AUTHOR_NAME = "AlphaDev Extraction"
OVERLAY_AUTHOR_EMAIL = "extraction@local.invalid"

SHA40_RE = re.compile(r"\A[0-9a-f]{40}\Z")
OBSERVED_AT_RE = re.compile(r"\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z\Z")
SAFE_REL_RE = re.compile(r"\A[A-Za-z0-9._@+/-]+\Z")
SAFE_REF_RE = re.compile(r"\A[A-Za-z0-9._/-]+\Z")
DIGEST_RE = re.compile(r"\Asha256:[0-9a-f]{64}\Z")


class ExtractionError(Exception):
    """Input/precondition error mapped to CLI exit code 2 and status NOT_RUN."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _normalize_observed_at(value: str | None) -> str:
    if value is None:
        return _utc_now()
    if not isinstance(value, str) or not OBSERVED_AT_RE.match(value):
        raise ExtractionError("INVALID_OBSERVED_AT", "observed_at must be an ISO-8601 UTC timestamp ending in Z")
    return value


def _canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def canonical_json_sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json_bytes(value)).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _run_git_bytes(
    args: list[str],
    *,
    cwd: str | Path | None = None,
    timeout: int = 180,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    if extra_env:
        env.update(extra_env)
    cmd = ["git"]
    if cwd is not None:
        cmd.extend(["-C", str(cwd)])
    cmd.extend(args)
    return subprocess.run(cmd, capture_output=True, timeout=timeout, env=env, check=False)


def _run_git(
    args: list[str],
    *,
    cwd: str | Path | None = None,
    timeout: int = 180,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    proc = _run_git_bytes(args, cwd=cwd, timeout=timeout, extra_env=extra_env)
    return subprocess.CompletedProcess(
        proc.args,
        proc.returncode,
        proc.stdout.decode("utf-8", errors="replace"),
        proc.stderr.decode("utf-8", errors="replace"),
    )


def _git_head(repo: str | Path) -> str | None:
    try:
        proc = _run_git(["rev-parse", "--verify", "HEAD"], cwd=repo, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    sha = proc.stdout.strip()
    return sha if SHA40_RE.match(sha) else None


def _git_branch(repo: str | Path) -> str | None:
    try:
        proc = _run_git(["branch", "--show-current"], cwd=repo, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    name = proc.stdout.strip()
    return name or None


def _git_status(repo: str | Path) -> str | None:
    try:
        proc = _run_git(["status", "--porcelain"], cwd=repo, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


def _resolve_revision(repo: str | Path, revision: str | None) -> str | None:
    if revision is None:
        return _git_head(repo)
    if not isinstance(revision, str) or not revision or revision.startswith("-"):
        return None
    proc = _run_git(["rev-parse", "--verify", f"{revision}^{{commit}}"], cwd=repo, timeout=15)
    if proc.returncode != 0:
        return None
    sha = proc.stdout.strip()
    return sha if SHA40_RE.match(sha) else None


def _validate_rel_path(value: Any, *, field: str, allow_root: bool = False) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ExtractionError("INVALID_SPEC", f"{field} must be a non-empty relative path")
    candidate = value.strip()
    if candidate in (".", "./"):
        if allow_root:
            return "."
        raise ExtractionError("INVALID_SPEC", f"{field} must not be the repository root")
    candidate = candidate.rstrip("/")
    if candidate.startswith("/") or "\\" in candidate or "\x00" in candidate:
        raise ExtractionError("INVALID_SPEC", f"{field} must be a safe relative POSIX path: {value!r}")
    parts = candidate.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ExtractionError("INVALID_SPEC", f"{field} must not contain empty, '.' or '..' segments: {value!r}")
    if not SAFE_REL_RE.match(candidate):
        raise ExtractionError("INVALID_SPEC", f"{field} contains unsupported characters: {value!r}")
    if any(part.startswith("-") for part in parts):
        raise ExtractionError("INVALID_SPEC", f"{field} segments must not start with '-': {value!r}")
    return candidate


def _validate_branch(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ExtractionError("INVALID_SPEC", "branch must be a non-empty git branch name")
    branch = value.strip()
    if (
        branch.startswith("-")
        or branch.startswith("/")
        or branch.endswith("/")
        or branch.endswith(".")
        or ".." in branch
        or "//" in branch
        or not SAFE_REF_RE.match(branch)
    ):
        raise ExtractionError("INVALID_SPEC", f"unsafe candidate branch name: {branch!r}")
    return branch


def validate_spec(spec: Any) -> dict[str, Any]:
    """Validate and normalize an extraction spec mapping."""
    if not isinstance(spec, dict):
        raise ExtractionError("INVALID_SPEC", "extraction spec must be a JSON object")
    repo_name = spec.get("repo_name")
    if not isinstance(repo_name, str) or not re.match(r"\A[a-z][a-z0-9-]*\Z", repo_name):
        raise ExtractionError("INVALID_SPEC", "repo_name must match ^[a-z][a-z0-9-]*$")
    source_paths_raw = spec.get("source_paths")
    if not isinstance(source_paths_raw, list) or not source_paths_raw:
        raise ExtractionError("INVALID_SPEC", "source_paths must be a non-empty list")
    source_paths: list[str] = []
    for idx, raw in enumerate(source_paths_raw):
        rel = _validate_rel_path(raw, field=f"source_paths[{idx}]")
        if rel not in source_paths:
            source_paths.append(rel)
    relocations_raw = spec.get("relocations", [])
    if not isinstance(relocations_raw, list):
        raise ExtractionError("INVALID_SPEC", "relocations must be a list")
    relocations: list[dict[str, str]] = []
    for idx, item in enumerate(relocations_raw):
        if not isinstance(item, dict) or set(item) - {"from", "to"}:
            raise ExtractionError("INVALID_SPEC", f"relocations[{idx}] must have only 'from' and 'to'")
        relocations.append(
            {
                "from": _validate_rel_path(item.get("from"), field=f"relocations[{idx}].from"),
                "to": _validate_rel_path(item.get("to"), field=f"relocations[{idx}].to", allow_root=True),
            }
        )
    allow_overwrite_raw = spec.get("allow_overwrite", [])
    if not isinstance(allow_overwrite_raw, list):
        raise ExtractionError("INVALID_SPEC", "allow_overwrite must be a list")
    allow_overwrite = [
        _validate_rel_path(raw, field=f"allow_overwrite[{idx}]")
        for idx, raw in enumerate(allow_overwrite_raw)
    ]
    branch_raw = spec.get("branch", f"{DEFAULT_BRANCH_PREFIX}{repo_name}")
    branch = _validate_branch(branch_raw)
    overlay_commit_message = spec.get("overlay_commit_message", "chore: add candidate-only extraction overlay (V6-A03)")
    if not isinstance(overlay_commit_message, str) or not overlay_commit_message.strip():
        raise ExtractionError("INVALID_SPEC", "overlay_commit_message must be a non-empty string")
    version = spec.get("version")
    if version is not None and (not isinstance(version, str) or not re.match(r"\A(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\Z", version)):
        raise ExtractionError("INVALID_SPEC", "version must be a plain semantic version X.Y.Z or null")
    overlay_dir = spec.get("overlay_dir")
    if overlay_dir is not None and (not isinstance(overlay_dir, str) or not overlay_dir.strip()):
        raise ExtractionError("INVALID_SPEC", "overlay_dir must be a path string when provided")
    source_revision = spec.get("source_revision")
    if source_revision is not None and (not isinstance(source_revision, str) or not source_revision.strip()):
        raise ExtractionError("INVALID_SPEC", "source_revision must be a non-empty string or omitted")
    forbidden = set(spec) - {
        "schema",
        "repo_name",
        "component",
        "version",
        "source_repository",
        "source_revision",
        "source_paths",
        "branch",
        "overlay_dir",
        "overlay_commit_message",
        "allow_overwrite",
        "relocations",
        "notes",
    }
    if forbidden:
        raise ExtractionError("INVALID_SPEC", f"unknown extraction spec field(s): {', '.join(sorted(forbidden))}")
    normalized = dict(spec)
    normalized["repo_name"] = repo_name
    normalized["source_paths"] = source_paths
    normalized["branch"] = branch
    normalized["overlay_commit_message"] = overlay_commit_message
    normalized["allow_overwrite"] = sorted(set(allow_overwrite))
    normalized["relocations"] = relocations
    normalized["version"] = version
    normalized["overlay_dir"] = overlay_dir
    normalized["source_revision"] = source_revision
    return normalized


def load_spec(path: str | Path) -> dict[str, Any]:
    spec_path = Path(path)
    try:
        data = json.loads(spec_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ExtractionError("SPEC_UNREADABLE", f"cannot read extraction spec: {type(exc).__name__}") from exc
    except json.JSONDecodeError as exc:
        raise ExtractionError("SPEC_INVALID_JSON", f"invalid JSON extraction spec: {exc.msg}") from exc
    spec = validate_spec(data)
    overlay_dir = spec.get("overlay_dir")
    if overlay_dir is not None:
        overlay_path = Path(overlay_dir)
        if not overlay_path.is_absolute():
            overlay_path = (spec_path.parent / overlay_path).resolve()
        spec["overlay_dir"] = str(overlay_path)
    return spec


def _tree_entries(repo: str | Path, commit: str, paths: list[str] | None = None, timeout: int = 60) -> dict[str, dict[str, str]]:
    args = ["ls-tree", "-r", "-z", commit]
    if paths:
        args.extend(["--", *paths])
    proc = _run_git_bytes(args, cwd=repo, timeout=timeout)
    if proc.returncode != 0:
        raise ExtractionError("GIT_TREE_FAILED", "git ls-tree failed for the requested commit/path")
    entries: dict[str, dict[str, str]] = {}
    for raw in proc.stdout.split(b"\x00"):
        if not raw:
            continue
        try:
            meta, raw_path = raw.split(b"\t", 1)
            mode, obj_type, sha = meta.decode("ascii").split(" ", 2)
            path = raw_path.decode("utf-8")
        except (ValueError, UnicodeDecodeError) as exc:
            raise ExtractionError("GIT_TREE_PARSE_FAILED", "unexpected git ls-tree output") from exc
        if obj_type != "blob":
            continue
        entries[path] = {"mode": mode, "sha": sha}
    return entries


def _log_with_subjects(
    repo: str | Path,
    revision: str,
    paths: list[str] | None = None,
    *,
    reverse: bool = False,
    timeout: int = 60,
) -> list[dict[str, str]]:
    args = ["log", "--format=%H%x1f%s"]
    if reverse:
        args.append("--reverse")
    args.append(revision)
    if paths:
        args.extend(["--", *paths])
    proc = _run_git(args, cwd=repo, timeout=timeout)
    if proc.returncode != 0:
        return []
    result: list[dict[str, str]] = []
    for line in proc.stdout.splitlines():
        if not line.strip():
            continue
        if "\x1f" in line:
            sha, subject = line.split("\x1f", 1)
        else:
            sha, subject = line.strip(), ""
        result.append({"sha": sha.strip(), "subject": subject})
    return result


def _log_full_history(
    repo: str | Path,
    revision: str,
    paths: list[str],
    *,
    timeout: int = 60,
) -> list[dict[str, str]]:
    proc = _run_git(["log", "--full-history", "--format=%H%x1f%s", revision, "--", *paths], cwd=repo, timeout=timeout)
    if proc.returncode != 0:
        return []
    result: list[dict[str, str]] = []
    for line in proc.stdout.splitlines():
        if not line.strip():
            continue
        if "\x1f" in line:
            sha, subject = line.split("\x1f", 1)
        else:
            sha, subject = line.strip(), ""
        result.append({"sha": sha.strip(), "subject": subject})
    return result


def _copy_overlay(
    overlay_dir: str | None,
    target: Path,
    allow_overwrite: Iterable[str],
) -> list[str]:
    if not overlay_dir:
        return []
    root = Path(overlay_dir)
    if not root.is_absolute():
        root = root.resolve()
    if not root.is_dir():
        raise ExtractionError("OVERLAY_DIR_MISSING", f"overlay directory does not exist: {root}")
    allowed = set(allow_overwrite)
    copied: list[str] = []
    for src in sorted(root.rglob("*")):
        if src.is_symlink():
            raise ExtractionError("OVERLAY_SYMLINK_NOT_ALLOWED", f"overlay symlinks are not allowed: {src.relative_to(root)}")
        if not src.is_file():
            continue
        rel = _validate_rel_path(src.relative_to(root).as_posix(), field="overlay file")
        if rel.startswith(".git/"):
            raise ExtractionError("INVALID_SPEC", "overlay must not contain .git content")
        dest = target / rel
        if dest.exists() and rel not in allowed:
            raise ExtractionError("OVERLAY_FILE_CONFLICT", f"overlay would overwrite preserved source file: {rel}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
        mode = stat.S_IMODE(src.stat().st_mode)
        os.chmod(dest, 0o755 if mode & 0o111 else 0o644)
        copied.append(rel)
    return copied


def _move_tree(src: Path, dest: Path) -> list[tuple[str, str]]:
    """Move all regular files under src to dest; return (old_rel, new_rel) pairs."""
    pairs: list[tuple[str, str]] = []
    files = sorted(path for path in src.rglob("*") if path.is_file())
    if not files:
        raise ExtractionError("RELOCATION_SOURCE_EMPTY", f"relocation source has no files: {src}")
    for path in files:
        rel_inside = path.relative_to(src)
        target_file = dest / rel_inside
        if target_file.exists():
            raise ExtractionError("RELOCATION_TARGET_CONFLICT", f"relocation target already exists: {rel_inside.as_posix()}")
        target_file.parent.mkdir(parents=True, exist_ok=True)
        os.replace(path, target_file)
        pairs.append((path.as_posix(), target_file.as_posix()))
    shutil.rmtree(src)
    return pairs


def _apply_relocations(target: Path, relocations: list[dict[str, str]]) -> None:
    for item in relocations:
        src = target / item["from"]
        if not src.exists():
            raise ExtractionError("RELOCATION_SOURCE_MISSING", f"relocation source not found: {item['from']}")
        if item["to"] == ".":
            dest = target
        else:
            dest = target / item["to"]
            if dest.exists() and not dest.is_dir():
                raise ExtractionError("RELOCATION_TARGET_CONFLICT", f"relocation target is a file: {item['to']}")
        if src.is_file():
            target_file = dest / src.name if item["to"] != "." else dest / src.name
            if target_file.exists():
                raise ExtractionError("RELOCATION_TARGET_CONFLICT", f"relocation target already exists: {item['to']}")
            target_file.parent.mkdir(parents=True, exist_ok=True)
            os.replace(src, target_file)
        else:
            _move_tree(src, dest)


def _expected_candidate_path(source_path: str, relocations: list[dict[str, str]]) -> str:
    for item in relocations:
        prefix = item["from"]
        if source_path == prefix:
            return Path(source_path).name if item["to"] == "." else f"{item['to']}/{Path(source_path).name}"
        if source_path.startswith(prefix + "/"):
            suffix = source_path[len(prefix) + 1 :]
            return suffix if item["to"] == "." else f"{item['to']}/{suffix}"
    return source_path


def _mapped_tree(
    source_tree: dict[str, dict[str, str]],
    relocations: list[dict[str, str]],
) -> dict[str, str]:
    """Map source tree paths to expected candidate paths -> blob sha."""
    result: dict[str, str] = {}
    for source_path, meta in source_tree.items():
        candidate_path = _expected_candidate_path(source_path, relocations)
        result[candidate_path] = meta["sha"]
    return result


def _commit_overlay(
    target: Path,
    message: str,
    observed_at: str,
) -> str | None:
    add = _run_git(["add", "-A"], cwd=target, timeout=60)
    if add.returncode != 0:
        raise ExtractionError("GIT_ADD_FAILED", "git add failed while preparing overlay commit")
    diff = _run_git(["diff", "--cached", "--quiet"], cwd=target, timeout=30)
    if diff.returncode == 0:
        return None
    if diff.returncode != 1:
        raise ExtractionError("GIT_DIFF_FAILED", "git diff failed while preparing overlay commit")
    env = {
        "GIT_AUTHOR_NAME": OVERLAY_AUTHOR_NAME,
        "GIT_AUTHOR_EMAIL": OVERLAY_AUTHOR_EMAIL,
        "GIT_COMMITTER_NAME": OVERLAY_AUTHOR_NAME,
        "GIT_COMMITTER_EMAIL": OVERLAY_AUTHOR_EMAIL,
        "GIT_AUTHOR_DATE": observed_at,
        "GIT_COMMITTER_DATE": observed_at,
    }
    proc = _run_git(
        ["-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", message],
        cwd=target,
        timeout=60,
        extra_env=env,
    )
    if proc.returncode != 0:
        raise ExtractionError("GIT_COMMIT_FAILED", "overlay commit failed")
    head = _git_head(target)
    if head is None:
        raise ExtractionError("GIT_COMMIT_FAILED", "overlay commit produced no HEAD")
    return head


def _prune_candidate_refs(target: Path, keep_branch: str) -> None:
    keep_ref = f"refs/heads/{keep_branch}"
    _run_git(["remote", "remove", "origin"], cwd=target, timeout=15)
    refs = _run_git(["for-each-ref", "--format=%(refname)"], cwd=target, timeout=15)
    for ref_name in [line.strip() for line in refs.stdout.splitlines() if line.strip()]:
        if ref_name != keep_ref:
            _run_git(["update-ref", "-d", ref_name], cwd=target, timeout=15)
    _run_git(["reflog", "expire", "--expire=now", "--all"], cwd=target, timeout=30)
    # Local clones of a partial/promisor source repository inherit .promisor
    # pack markers that make `git gc`/`repack` keep unreachable source objects.
    # Candidate repositories are complete local trees, so remove promisor marks
    # and repack reachable objects only; prune then removes source objects.
    pack_dir = target / ".git" / "objects" / "pack"
    if pack_dir.is_dir():
        for marker in pack_dir.glob("*.promisor"):
            try:
                marker.unlink()
            except OSError:
                pass
    _run_git(["repack", "-Ad", "--quiet"], cwd=target, timeout=120)
    _run_git(["prune", "--expire=now"], cwd=target, timeout=60)
    _run_git(["gc", "--prune=now", "--quiet"], cwd=target, timeout=120)


def _object_store_clean(target: Path) -> tuple[bool, int]:
    proc = _run_git(["fsck", "--unreachable", "--no-reflogs", "--no-progress"], cwd=target, timeout=60)
    if proc.returncode != 0:
        return False, -1
    dangling = [line for line in (proc.stdout + "\n" + proc.stderr).splitlines() if line.strip()]
    return not dangling, len(dangling)


def _refs_clean(target: Path, keep_branch: str) -> tuple[bool, list[str]]:
    keep_ref = f"refs/heads/{keep_branch}"
    refs_proc = _run_git(["for-each-ref", "--format=%(refname)"], cwd=target, timeout=15)
    refs = [line.strip() for line in refs_proc.stdout.splitlines() if line.strip()]
    return refs == [keep_ref], refs


def _align_history(
    source_full: list[dict[str, str]],
    source_simplified: list[dict[str, str]],
    candidate_history_oldest: list[dict[str, str]],
    *,
    overlay_commits: Iterable[str] = (),
    allow_unmatched_suffix: bool = False,
) -> dict[str, Any]:
    """Align candidate history against source full-history path commits.

    ``git filter-branch --prune-empty`` keeps rewritten commits whose filtered
    tree differs from the parent set it can prune against, which preserves
    meaningful merge topology but can also prune path-empty merges. Therefore
    verify that:

    * every preserved candidate commit matches a distinct source commit in
      path-filtered full-history order with the same subject;
    * every commit reported by simplified ``git log -- <paths>`` is preserved;
    * content is verified separately against the source tree blobs.

    ``overlay_commits`` are candidate-only commits appended at the newest end.
    """
    overlay_set = set(overlay_commits)
    preserved_oldest = [c for c in candidate_history_oldest if c["sha"] not in overlay_set]
    source_oldest = list(reversed(source_full))
    simplified_oldest = list(reversed(source_simplified))

    ci = 0
    si = 0
    mapping: list[dict[str, str]] = []
    matched_source_shas: set[str] = set()
    while ci < len(preserved_oldest):
        cand = preserved_oldest[ci]
        found = None
        for idx in range(si, len(source_oldest)):
            if source_oldest[idx]["subject"] == cand["subject"]:
                found = idx
                break
        if found is None:
            break
        source = source_oldest[found]
        matched_source_shas.add(source["sha"])
        mapping.append(
            {
                "source_sha": source["sha"],
                "source_subject": source["subject"],
                "candidate_sha": cand["sha"],
                "candidate_subject": cand["subject"],
            }
        )
        si = found + 1
        ci += 1
    unmatched_candidates = preserved_oldest[ci:]
    # Candidate-only overlay commits are appended at the newest end. During
    # extraction their exact SHAs are known and filtered out above; standalone
    # verification can accept trailing unmatched overlay commits while still
    # requiring every source-history commit to align and every source file
    # content blob to match (verified by the caller).
    overlay_suffix = unmatched_candidates if allow_unmatched_suffix else []
    if allow_unmatched_suffix:
        unmatched_candidates = []
    matched_all_candidates = not unmatched_candidates
    pruned_source = [item for item in source_oldest if item["sha"] not in matched_source_shas]
    simplified_shas = {item["sha"] for item in simplified_oldest}
    missing_simplified = [item for item in simplified_oldest if item["sha"] not in matched_source_shas]
    subjects_match = all(item["source_subject"] == item["candidate_subject"] for item in mapping)
    simplified_preserved = not missing_simplified
    messages_preserved = bool(matched_all_candidates and subjects_match and simplified_preserved)
    history_preserved = bool(
        matched_all_candidates
        and subjects_match
        and simplified_preserved
        and len(mapping) >= len(simplified_oldest)
    )
    return {
        "history_preserved": history_preserved,
        "messages_preserved": messages_preserved,
        "matched_all_candidates": matched_all_candidates,
        "subjects_match": subjects_match,
        "simplified_preserved": simplified_preserved,
        "mapping": mapping,
        "pruned_source_commits": [{"sha": item["sha"], "subject": item["subject"]} for item in pruned_source],
        "missing_simplified_commits": [{"sha": item["sha"], "subject": item["subject"]} for item in missing_simplified],
        "unmatched_candidates": unmatched_candidates,
        "preserved_count": len(mapping),
        "preserved_simplified_count": len(simplified_oldest) - len(missing_simplified),
        "overlay_count": len(overlay_set) if overlay_set else len(overlay_suffix),
        "overlay_suffix": [item["subject"] for item in overlay_suffix],
    }


def _base_receipt(
    *,
    spec: dict[str, Any],
    source_revision: str | None,
    observed_at: str,
    status: str,
    verdict: str,
    reason: str | None = None,
) -> dict[str, Any]:
    return {
        "schema": SCHEMA_RECEIPT,
        "tool": {"name": TOOL_NAME, "version": TOOL_VERSION, "stdlib_only": True},
        "status": status,
        "verdict": verdict,
        "reason": reason,
        "repo_name": spec.get("repo_name"),
        "component": spec.get("component"),
        "version": spec.get("version"),
        "source_repository": spec.get("source_repository", "alpha-wiki-creator"),
        "source_revision": source_revision,
        "source_paths": spec.get("source_paths", []),
        "source_branch": None,
        "candidate_branch": spec.get("branch"),
        "candidate_head_sha": None,
        "source_commit_count": None,
        "source_full_history_commit_count": None,
        "preserved_commit_count": None,
        "preserved_simplified_commit_count": None,
        "pruned_source_commit_count": None,
        "pruned_source_commits": [],
        "missing_simplified_commits": [],
        "candidate_commit_count": None,
        "source_commit_messages": [],
        "commit_messages_preserved": False,
        "history_preserved": False,
        "commit_mapping": [],
        "overlay_commits": [],
        "overlay_files": [],
        "overlay_modified_source_files": [],
        "relocated_files": [],
        "source_unchanged": None,
        "source_head_before": None,
        "source_head_after": None,
        "source_branch_before": None,
        "source_branch_after": None,
        "candidate_refs": [],
        "candidate_refs_clean": None,
        "candidate_working_tree_clean": None,
        "candidate_old_source_commit_absent": None,
        "candidate_object_store_clean": None,
        "candidate_unreachable_object_count": None,
        "source_file_count": None,
        "candidate_file_count": None,
        "preserved_source_file_count": None,
        "content_mismatches": [],
        "missing_source_files": [],
        "checks": [],
        "observed_at": observed_at,
        "claims": {
            "remote_repository_created": False,
            "remote_push_performed": False,
            "source_repository_mutated": False,
            "platform_release_qualified": False,
            "note": "Local extraction candidate verification only; not remote creation, publication, CI acceptance or platform qualification.",
        },
    }


def _check(receipt: dict[str, Any], check_id: str, ok: bool, detail: str) -> None:
    receipt["checks"].append({"id": check_id, "status": "PASS" if ok else "FAIL", "detail": detail})


def extract_candidate(
    repo_root: str | Path,
    spec: dict[str, Any] | str | Path,
    target_dir: str | Path,
    *,
    source_revision: str | None = None,
    observed_at: str | None = None,
    timeout: int = 180,
) -> dict[str, Any]:
    """Create a local candidate git repository for one extraction spec."""
    observed = _normalize_observed_at(observed_at)
    normalized = load_spec(spec) if isinstance(spec, (str, Path)) else validate_spec(spec)
    root = Path(repo_root)
    target = Path(target_dir)
    revision_arg = source_revision if source_revision is not None else normalized.get("source_revision")
    source_rev = _resolve_revision(root, revision_arg)
    receipt = _base_receipt(
        spec=normalized,
        source_revision=source_rev,
        observed_at=observed,
        status="NOT_RUN",
        verdict="NOT_RUN",
    )
    if source_rev is None:
        receipt["reason"] = "SOURCE_REVISION_UNAVAILABLE"
        receipt["checks"] = [{"id": "source_revision", "status": "FAIL", "detail": "source revision unavailable"}]
        return receipt

    head_before = _git_head(root)
    branch_before = _git_branch(root)
    status_before = _git_status(root)
    receipt["source_branch"] = branch_before
    receipt["source_head_before"] = head_before
    receipt["source_branch_before"] = branch_before

    if target.exists():
        receipt["reason"] = "TARGET_ALREADY_EXISTS"
        receipt["checks"] = [{"id": "target", "status": "FAIL", "detail": "target directory already exists"}]
        return receipt

    source_paths: list[str] = normalized["source_paths"]
    source_tree = _tree_entries(root, source_rev, source_paths)
    if not source_tree:
        receipt["reason"] = "SOURCE_PATH_EMPTY"
        receipt["checks"] = [{"id": "source_paths", "status": "FAIL", "detail": "no tracked files under source paths"}]
        return receipt
    source_commits = _log_with_subjects(root, source_rev, source_paths)
    source_full_commits = _log_full_history(root, source_rev, source_paths)
    if not source_commits:
        receipt["reason"] = "NO_COMMITS_TOUCHING_SOURCE_PATHS"
        receipt["checks"] = [{"id": "source_history", "status": "FAIL", "detail": "no commits touch source paths"}]
        return receipt

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        receipt["reason"] = "TARGET_PARENT_UNWRITABLE"
        receipt["checks"] = [{"id": "target_parent", "status": "FAIL", "detail": type(exc).__name__}]
        return receipt

    created_target = False
    try:
        try:
            clone = _run_git_bytes(
                ["clone", "--no-hardlinks", "--quiet", str(root.resolve()), str(target.resolve())],
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            receipt["reason"] = "EXTRACTION_TIMEOUT"
            receipt["checks"] = [{"id": "clone", "status": "FAIL", "detail": "clone timed out"}]
            return receipt
        except OSError as exc:
            receipt["reason"] = "GIT_UNAVAILABLE"
            receipt["checks"] = [{"id": "clone", "status": "FAIL", "detail": type(exc).__name__}]
            return receipt
        created_target = target.exists()
        if clone.returncode != 0:
            if created_target:
                shutil.rmtree(target, ignore_errors=True)
            receipt["reason"] = "CLONE_FAILED"
            receipt["checks"] = [{"id": "clone", "status": "FAIL", "detail": f"clone failed rc={clone.returncode}"}]
            return receipt

        branch = normalized["branch"]
        checkout = _run_git(["checkout", "-q", "-B", branch, source_rev], cwd=target, timeout=timeout)
        if checkout.returncode != 0:
            shutil.rmtree(target, ignore_errors=True)
            receipt["reason"] = "CANDIDATE_BRANCH_FAILED"
            receipt["checks"] = [{"id": "branch", "status": "FAIL", "detail": "cannot create candidate branch"}]
            return receipt
        _run_git(["remote", "remove", "origin"], cwd=target, timeout=15)
        refs = _run_git(["for-each-ref", "--format=%(refname)"], cwd=target, timeout=15)
        for ref_name in [line.strip() for line in refs.stdout.splitlines() if line.strip()]:
            if ref_name != f"refs/heads/{branch}":
                _run_git(["update-ref", "-d", ref_name], cwd=target, timeout=15)

        quoted_paths = " ".join(shlex.quote(path) for path in source_paths)
        index_filter = (
            "git read-tree --empty && "
            f"git ls-tree -r -z \"$GIT_COMMIT\" -- {quoted_paths} | git update-index -z --index-info"
        )
        try:
            filtered = _run_git(
                ["filter-branch", "--prune-empty", "--index-filter", index_filter, "--", branch],
                cwd=target,
                timeout=timeout,
                extra_env={"FILTER_BRANCH_SQUELCH_WARNING": "1"},
            )
        except subprocess.TimeoutExpired:
            shutil.rmtree(target, ignore_errors=True)
            receipt["reason"] = "EXTRACTION_TIMEOUT"
            receipt["checks"] = [{"id": "filter_branch", "status": "FAIL", "detail": "filter-branch timed out"}]
            return receipt
        if filtered.returncode != 0:
            shutil.rmtree(target, ignore_errors=True)
            receipt["reason"] = "EXTRACTION_FAILED"
            receipt["checks"] = [{"id": "filter_branch", "status": "FAIL", "detail": f"filter-branch failed rc={filtered.returncode}"}]
            return receipt

        _prune_candidate_refs(target, branch)
        checkout = _run_git(["checkout", "-q", branch], cwd=target, timeout=timeout)
        if checkout.returncode != 0:
            shutil.rmtree(target, ignore_errors=True)
            receipt["reason"] = "CANDIDATE_CHECKOUT_FAILED"
            receipt["checks"] = [{"id": "checkout", "status": "FAIL", "detail": "cannot check out candidate branch"}]
            return receipt

        try:
            _apply_relocations(target, normalized["relocations"])
            overlay_files = _copy_overlay(
                normalized.get("overlay_dir"),
                target,
                normalized.get("allow_overwrite", []),
            )
            overlay_sha = None
            if normalized["relocations"] or overlay_files:
                overlay_sha = _commit_overlay(target, normalized["overlay_commit_message"], observed)
        except ExtractionError:
            shutil.rmtree(target, ignore_errors=True)
            raise
        if overlay_sha is not None:
            receipt["overlay_commits"].append(overlay_sha)
            receipt["overlay_files"] = sorted(overlay_files)
        # Final cleanup after overlay commit: remove reflogs/refs, promisor
        # markers and all unreachable source objects from the candidate store.
        _prune_candidate_refs(target, branch)

        cand_head = _git_head(target)
        candidate_history = _log_with_subjects(target, branch, None, reverse=True)
        candidate_all = _log_with_subjects(target, branch, None)
        candidate_tree = _tree_entries(target, cand_head or branch) if cand_head else {}
        expected_tree = _mapped_tree(source_tree, normalized["relocations"])
        allowed_overwrites = set(normalized.get("allow_overwrite", []))

        alignment = _align_history(
            source_full_commits,
            source_commits,
            candidate_history,
            overlay_commits=receipt["overlay_commits"],
        )
        messages_match = alignment["messages_preserved"]
        history_preserved = alignment["history_preserved"]
        mapping = alignment["mapping"]

        content_mismatches: list[dict[str, str]] = []
        missing: list[str] = []
        overlay_modified: list[str] = []
        preserved_count_files = 0
        for expected_path, expected_sha in sorted(expected_tree.items()):
            if expected_path in allowed_overwrites:
                overlay_modified.append(expected_path)
                continue
            candidate_entry = candidate_tree.get(expected_path)
            if candidate_entry is None:
                missing.append(expected_path)
            elif candidate_entry["sha"] != expected_sha:
                content_mismatches.append(
                    {
                        "path": expected_path,
                        "expected_sha": expected_sha,
                        "actual_sha": candidate_entry["sha"],
                    }
                )
            else:
                preserved_count_files += 1

        relocated_files = sorted(
            [
                {
                    "source_path": source_path,
                    "candidate_path": _expected_candidate_path(source_path, normalized["relocations"]),
                    "blob_sha": meta["sha"],
                }
                for source_path, meta in source_tree.items()
            ],
            key=lambda item: item["source_path"],
        ) if normalized["relocations"] else []

        head_after = _git_head(root)
        branch_after = _git_branch(root)
        status_after = _git_status(root)
        source_unchanged = head_after == head_before and branch_after == branch_before and status_after == status_before
        source_repo_root_unchanged = source_unchanged
        old_commit_probe = _run_git(["cat-file", "-e", f"{source_rev}^{{commit}}"], cwd=target, timeout=15)
        old_source_commit_absent = old_commit_probe.returncode != 0
        object_store_clean, unreachable_count = _object_store_clean(target)
        refs_clean, refs = _refs_clean(target, branch)
        candidate_clean = _git_status(target) == ""
        candidate_count = len(candidate_all)
        overlay_count = len(receipt["overlay_commits"])

        receipt.update(
            {
                "status": "PASS",
                "verdict": "EXTRACTION_CANDIDATE_PRESERVED",
                "reason": None,
                "source_revision": source_rev,
                "candidate_head_sha": cand_head,
                "source_commit_count": len(source_commits),
                "source_full_history_commit_count": len(source_full_commits),
                "preserved_commit_count": alignment["preserved_count"],
                "preserved_simplified_commit_count": alignment["preserved_simplified_count"],
                "pruned_source_commit_count": len(alignment["pruned_source_commits"]),
                "pruned_source_commits": alignment["pruned_source_commits"],
                "missing_simplified_commits": alignment["missing_simplified_commits"],
                "candidate_commit_count": candidate_count,
                "source_commit_messages": [item["subject"] for item in source_commits],
                "commit_messages_preserved": messages_match,
                "history_preserved": history_preserved,
                "commit_mapping": mapping,
                "unmatched_candidate_commits": alignment["unmatched_candidates"],
                "overlay_commit_count": overlay_count,
                "relocated_files": relocated_files,
                "source_head_after": head_after,
                "source_branch_after": branch_after,
                "source_unchanged": source_unchanged,
                "candidate_refs": refs,
                "candidate_refs_clean": refs_clean,
                "candidate_working_tree_clean": candidate_clean,
                "candidate_old_source_commit_absent": old_source_commit_absent,
                "candidate_object_store_clean": object_store_clean,
                "candidate_unreachable_object_count": unreachable_count,
                "candidate_files_sample": sorted(candidate_tree)[:50],
                "overlay_files": sorted(overlay_files),
                "overlay_modified_source_files": sorted(overlay_modified),
                "source_file_count": len(source_tree),
                "candidate_file_count": len(candidate_tree),
                "preserved_source_file_count": preserved_count_files,
                "content_mismatches": content_mismatches,
                "missing_source_files": sorted(missing),
                "target_dir": str(target),
            }
        )

        checks = [
            ("source_unchanged", source_repo_root_unchanged, "source HEAD/branch/status unchanged before and after extraction"),
            (
                "history_commit_count",
                history_preserved,
                f"source simplified={len(source_commits)} full_history={len(source_full_commits)} candidate_history={len(candidate_history)} preserved={alignment['preserved_count']}",
            ),
            (
                "history_commit_messages",
                messages_match,
                "preserved candidate subjects align with source full-history path commits; all simplified path commits retained",
            ),
            ("candidate_refs_clean", refs_clean, f"candidate refs={refs}"),
            ("candidate_working_tree_clean", candidate_clean, "candidate git status is clean"),
            ("candidate_old_source_commit_absent", old_source_commit_absent, "original monorepo revision object is absent from candidate clone"),
            ("candidate_object_store_clean", object_store_clean, f"unreachable_objects={unreachable_count}"),
            ("source_files_present", not missing, f"missing={len(missing)}"),
            ("source_file_content_preserved", not content_mismatches, f"content_mismatches={len(content_mismatches)}"),
        ]
        for check_id, ok, detail in checks:
            _check(receipt, check_id, ok, detail)
        all_ok = all(item["status"] == "PASS" for item in receipt["checks"])
        if not all_ok:
            receipt["status"] = "FAIL"
            receipt["verdict"] = "FAIL"
            receipt["reason"] = ",".join(item["id"].upper() for item in receipt["checks"] if item["status"] == "FAIL")
        return receipt
    except ExtractionError as exc:
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        raise exc
    except Exception:
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        raise


def verify_candidate(
    repo_root: str | Path,
    target_dir: str | Path,
    spec: dict[str, Any] | str | Path,
    *,
    source_revision: str | None = None,
    observed_at: str | None = None,
    check_object_store_clean: bool = True,
) -> dict[str, Any]:
    """Read-only verification of an existing local candidate against source paths/history."""
    observed = _normalize_observed_at(observed_at)
    normalized = load_spec(spec) if isinstance(spec, (str, Path)) else validate_spec(spec)
    root = Path(repo_root)
    target = Path(target_dir)
    revision_arg = source_revision if source_revision is not None else normalized.get("source_revision")
    source_rev = _resolve_revision(root, revision_arg)
    receipt = _base_receipt(
        spec=normalized,
        source_revision=source_rev,
        observed_at=observed,
        status="NOT_RUN",
        verdict="NOT_RUN",
    )
    if source_rev is None or not target.is_dir():
        receipt["reason"] = "SOURCE_REVISION_UNAVAILABLE" if source_rev is None else "TARGET_MISSING"
        receipt["checks"] = [{"id": "inputs", "status": "FAIL", "detail": receipt["reason"]}]
        return receipt
    source_paths = normalized["source_paths"]
    source_tree = _tree_entries(root, source_rev, source_paths)
    source_commits = _log_with_subjects(root, source_rev, source_paths)
    source_full_commits = _log_full_history(root, source_rev, source_paths)
    branch = normalized["branch"]
    head = _git_head(target)
    tree = _tree_entries(target, head) if head else {}
    history = _log_with_subjects(target, branch, None, reverse=True)
    all_commits = _log_with_subjects(target, branch, None)
    alignment = _align_history(
        source_full_commits,
        source_commits,
        history,
        allow_unmatched_suffix=True,
    )
    messages_match = alignment["messages_preserved"]
    history_preserved = alignment["history_preserved"]
    mapping = alignment["mapping"]
    expected_tree = _mapped_tree(source_tree, normalized["relocations"])
    allowed_overwrites = set(normalized.get("allow_overwrite", []))
    mismatches: list[dict[str, str]] = []
    missing: list[str] = []
    overlay_modified: list[str] = []
    preserved = 0
    for expected_path, expected_sha in sorted(expected_tree.items()):
        if expected_path in allowed_overwrites:
            overlay_modified.append(expected_path)
            continue
        entry = tree.get(expected_path)
        if entry is None:
            missing.append(expected_path)
        elif entry["sha"] != expected_sha:
            mismatches.append({"path": expected_path, "expected_sha": expected_sha, "actual_sha": entry["sha"]})
        else:
            preserved += 1
    refs_clean, refs = _refs_clean(target, branch)
    old_probe = _run_git(["cat-file", "-e", f"{source_rev}^{{commit}}"], cwd=target, timeout=15)
    old_absent = old_probe.returncode != 0
    object_store_clean, unreachable_count = _object_store_clean(target)
    clean = _git_status(target) == ""
    checks = [
        (
            "history_commit_count",
            history_preserved,
            f"source simplified={len(source_commits)} full_history={len(source_full_commits)} candidate history={len(history)} preserved={alignment['preserved_count']}",
        ),
        (
            "history_commit_messages",
            messages_match,
            "preserved candidate subjects align with source full-history path commits; all simplified path commits retained",
        ),
        ("candidate_refs_clean", refs_clean, f"candidate refs={refs}"),
        ("candidate_working_tree_clean", clean, "candidate git status is clean"),
        ("candidate_old_source_commit_absent", old_absent, "source revision object absent from candidate clone"),
        *(
            [("candidate_object_store_clean", object_store_clean, f"unreachable_objects={unreachable_count}")]
            if check_object_store_clean
            else []
        ),
        ("source_files_present", not missing, f"missing={len(missing)}"),
        ("source_file_content_preserved", not mismatches, f"content_mismatches={len(mismatches)}"),
    ]
    receipt.update(
        {
            "status": "PASS",
            "verdict": "CANDIDATE_VERIFIED",
            "reason": None,
            "candidate_head_sha": head,
            "source_commit_count": len(source_commits),
            "source_full_history_commit_count": len(source_full_commits),
            "preserved_commit_count": alignment["preserved_count"],
            "preserved_simplified_commit_count": alignment["preserved_simplified_count"],
            "pruned_source_commit_count": len(alignment["pruned_source_commits"]),
            "pruned_source_commits": alignment["pruned_source_commits"],
            "missing_simplified_commits": alignment["missing_simplified_commits"],
            "candidate_commit_count": len(all_commits),
            "source_commit_messages": [item["subject"] for item in source_commits],
            "commit_messages_preserved": messages_match,
            "history_preserved": history_preserved,
            "commit_mapping": mapping,
            "overlay_commit_count_detected": alignment["overlay_count"],
            "overlay_candidate_subjects": alignment["overlay_suffix"],
            "candidate_refs": refs,
            "candidate_refs_clean": refs_clean,
            "candidate_working_tree_clean": clean,
            "candidate_old_source_commit_absent": old_absent,
            "candidate_object_store_clean": object_store_clean,
            "candidate_unreachable_object_count": unreachable_count,
            "source_file_count": len(source_tree),
            "candidate_file_count": len(tree),
            "preserved_source_file_count": preserved,
            "content_mismatches": mismatches,
            "missing_source_files": sorted(missing),
            "overlay_modified_source_files": sorted(overlay_modified),
            "source_unchanged": True,
            "target_dir": str(target),
        }
    )
    for check_id, ok, detail in checks:
        _check(receipt, check_id, ok, detail)
    if not all(item["status"] == "PASS" for item in receipt["checks"]):
        receipt["status"] = "FAIL"
        receipt["verdict"] = "FAIL"
        receipt["reason"] = ",".join(item["id"].upper() for item in receipt["checks"] if item["status"] == "FAIL")
    return receipt


def apply_overlay(
    target_dir: str | Path,
    overlay_dir: str | Path,
    message: str,
    *,
    observed_at: str | None = None,
    allow_overwrite: Iterable[str] = (),
) -> dict[str, Any]:
    """Apply a candidate-only overlay commit to an existing clean candidate repo."""
    observed = _normalize_observed_at(observed_at)
    target = Path(target_dir)
    overlay = Path(overlay_dir)
    if not target.is_dir():
        raise ExtractionError("TARGET_MISSING", f"candidate target does not exist: {target}")
    if not message or not isinstance(message, str):
        raise ExtractionError("INVALID_SPEC", "overlay commit message must be non-empty")
    head_before = _git_head(target)
    if head_before is None:
        raise ExtractionError("TARGET_NOT_GIT", "candidate target is not a git repository")
    if _git_status(target) != "":
        raise ExtractionError("TARGET_DIRTY", "candidate working tree must be clean before overlay")
    allowed = [_validate_rel_path(path, field="allow_overwrite") for path in allow_overwrite]
    files = _copy_overlay(str(overlay), target, allowed)
    head_after = _commit_overlay(target, message, observed)
    if head_after is None:
        return {
            "schema": SCHEMA_MANIFEST,
            "status": "PASS",
            "verdict": "OVERLAY_UNCHANGED",
            "reason": None,
            "overlay_commit_sha": None,
            "previous_head_sha": head_before,
            "head_sha": _git_head(target),
            "overlay_files": [],
            "observed_at": observed,
        }
    return {
        "schema": SCHEMA_MANIFEST,
        "status": "PASS",
        "verdict": "OVERLAY_COMMITTED",
        "reason": None,
        "overlay_commit_sha": head_after,
        "previous_head_sha": head_before,
        "head_sha": head_after,
        "overlay_files": sorted(files),
        "working_tree_clean": _git_status(target) == "",
        "observed_at": observed,
    }


def build_artifact(
    repo_root: str | Path,
    commit: str | None,
    output_path: str | Path,
    *,
    observed_at: str | None = None,
) -> dict[str, Any]:
    """Create a deterministic tar.gz from a git commit and return its digest receipt."""
    observed = _normalize_observed_at(observed_at)
    repo = Path(repo_root)
    commit_sha = _resolve_revision(repo, commit)
    if commit_sha is None:
        raise ExtractionError("COMMIT_UNAVAILABLE", "artifact commit resolving failed")
    archive_proc = _run_git_bytes(["archive", "--format=tar", commit_sha], cwd=repo, timeout=180)
    if archive_proc.returncode != 0:
        raise ExtractionError("GIT_ARCHIVE_FAILED", f"git archive failed rc={archive_proc.returncode}")
    tar_bytes = archive_proc.stdout
    entry_count = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as archive:
            for member in archive.getmembers():
                if member.isfile() or member.issym():
                    entry_count += 1
    except tarfile.TarError as exc:
        raise ExtractionError("ARCHIVE_PARSE_FAILED", "git archive produced invalid tar data") from exc
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0, filename="") as gz:
        gz.write(tar_bytes)
    data = buffer.getvalue()
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    return {
        "schema": SCHEMA_ARTIFACT,
        "status": "PASS",
        "verdict": "ARTIFACT_CREATED",
        "commit_sha": commit_sha,
        "artifact_file": out.name,
        "artifact_path": str(out),
        "artifact_digest": "sha256:" + digest,
        "artifact_size_bytes": len(data),
        "entry_count": entry_count,
        "observed_at": observed,
        "claims": {
            "published": False,
            "signed": False,
            "note": "Local deterministic source archive only; not a published/signed release artifact.",
        },
    }


def _emit(receipt: dict[str, Any], output: str | None) -> None:
    text = json.dumps(receipt, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    if output:
        out = Path(output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
    sys.stdout.write(text)


def _exit_for_status(status: str) -> int:
    if status == "PASS":
        return 0
    if status == "FAIL":
        return 1
    return 2


def _error_receipt(spec: dict[str, Any] | None, code: str, message: str, observed_at: str | None) -> dict[str, Any]:
    return {
        "schema": SCHEMA_RECEIPT,
        "status": "NOT_RUN",
        "verdict": "NOT_RUN",
        "reason": code,
        "message": message,
        "repo_name": (spec or {}).get("repo_name"),
        "observed_at": observed_at,
    }


def _cli_extract(args: argparse.Namespace) -> int:
    try:
        observed = _normalize_observed_at(args.observed_at)
        spec = load_spec(args.spec)
        receipt = extract_candidate(
            args.repo_root,
            spec,
            args.target,
            source_revision=args.source_revision,
            observed_at=observed,
            timeout=args.timeout,
        )
    except ExtractionError as exc:
        receipt = _error_receipt(None, exc.code, exc.message, args.observed_at)
        _emit(receipt, args.output)
        return 2
    _emit(receipt, args.output)
    return _exit_for_status(receipt["status"])


def _cli_verify(args: argparse.Namespace) -> int:
    try:
        observed = _normalize_observed_at(args.observed_at)
        spec = load_spec(args.spec)
        receipt = verify_candidate(
            args.repo_root,
            args.target,
            spec,
            source_revision=args.source_revision,
            observed_at=observed,
        )
    except ExtractionError as exc:
        receipt = _error_receipt(None, exc.code, exc.message, args.observed_at)
        _emit(receipt, args.output)
        return 2
    _emit(receipt, args.output)
    return _exit_for_status(receipt["status"])


def _cli_overlay(args: argparse.Namespace) -> int:
    try:
        observed = _normalize_observed_at(args.observed_at)
        receipt = apply_overlay(
            args.target,
            args.overlay_dir,
            args.message,
            observed_at=observed,
            allow_overwrite=args.allow_overwrite or [],
        )
    except ExtractionError as exc:
        receipt = _error_receipt(None, exc.code, exc.message, args.observed_at)
        _emit(receipt, args.output)
        return 2
    _emit(receipt, args.output)
    return _exit_for_status(receipt["status"])


def _cli_artifact(args: argparse.Namespace) -> int:
    try:
        observed = _normalize_observed_at(args.observed_at)
        receipt = build_artifact(
            args.repo,
            args.commit,
            args.artifact_path,
            observed_at=observed,
        )
    except ExtractionError as exc:
        receipt = {
            "schema": SCHEMA_ARTIFACT,
            "status": "NOT_RUN",
            "verdict": "NOT_RUN",
            "reason": exc.code,
            "message": exc.message,
            "observed_at": args.observed_at,
        }
        _emit(receipt, args.receipt_output)
        return 2
    _emit(receipt, args.receipt_output)
    return _exit_for_status(receipt["status"])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.repo_extraction",
        description="Extract and verify local AlphaDev repository candidates with preserved history.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    extract = sub.add_parser("extract", help="Create a local candidate repository from selected source paths")
    extract.add_argument("--repo-root", default=".", help="Source git repository root (read-only)")
    extract.add_argument("--spec", required=True, help="Extraction spec JSON")
    extract.add_argument("--target", required=True, help="New candidate repository directory (must not exist)")
    extract.add_argument("--source-revision", help="Override source revision (default: spec source_revision or source HEAD)")
    extract.add_argument("--observed-at", help="UTC timestamp YYYY-MM-DDTHH:MM:SSZ")
    extract.add_argument("--timeout", type=int, default=180, help="Per-git-command timeout seconds")
    extract.add_argument("--output", help="Optional receipt output path")
    extract.set_defaults(func=_cli_extract)

    verify = sub.add_parser("verify", help="Verify an existing local candidate repository")
    verify.add_argument("--repo-root", default=".", help="Source git repository root (read-only)")
    verify.add_argument("--spec", required=True, help="Extraction spec JSON")
    verify.add_argument("--target", required=True, help="Existing candidate repository directory")
    verify.add_argument("--source-revision", help="Override source revision")
    verify.add_argument("--observed-at", help="UTC timestamp YYYY-MM-DDTHH:MM:SSZ")
    verify.add_argument("--output", help="Optional receipt output path")
    verify.set_defaults(func=_cli_verify)

    overlay = sub.add_parser("overlay", help="Commit a candidate-only overlay directory")
    overlay.add_argument("--target", required=True, help="Existing clean candidate repository")
    overlay.add_argument("--overlay-dir", required=True, help="Directory containing overlay files")
    overlay.add_argument("--message", required=True, help="Overlay commit message")
    overlay.add_argument("--allow-overwrite", action="append", help="Candidate relative path allowed to overwrite")
    overlay.add_argument("--observed-at", help="UTC timestamp YYYY-MM-DDTHH:MM:SSZ")
    overlay.add_argument("--output", help="Optional receipt output path")
    overlay.set_defaults(func=_cli_overlay)

    artifact = sub.add_parser("artifact", help="Build deterministic tar.gz and digest for a git commit")
    artifact.add_argument("--repo", required=True, help="Git repository root")
    artifact.add_argument("--commit", help="Commit SHA/ref (default: HEAD)")
    artifact.add_argument("--artifact-path", required=True, help="Output .tar.gz path")
    artifact.add_argument("--observed-at", help="UTC timestamp YYYY-MM-DDTHH:MM:SSZ")
    artifact.add_argument("--receipt-output", help="Optional artifact receipt output path")
    artifact.set_defaults(func=_cli_artifact)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
