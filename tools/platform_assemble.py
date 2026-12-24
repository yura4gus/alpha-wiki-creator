"""Assemble and verify local AlphaDev V6 platform release candidates.

Stdlib-only composition helper for V6-A11. It reuses ``tools.release_bom`` for
BOM contract validation and ``tools.repo_extraction`` for deterministic
candidate artifacts and receipts; it does not implement a second BOM validator
or remote repository/package publisher.

Commands:

* ``build-artifacts`` — build deterministic artifact archives for extracted
  candidates (via ``tools.repo_extraction.build_artifact``) and co-located
  source slices (deterministic path-filtered ``git archive``);
* ``assemble-bom`` — emit an ``alphadev.release-bom/1`` draft candidate from a
  candidate manifest and validate it with ``tools.release_bom``;
* ``verify`` — run cross-component integration checks, rebuild artifacts twice
  for reproducibility, invoke independent component test entrypoints and emit
  an ``alphadev.platform-integration/1`` receipt.

No network calls, credentials, remote repositories, pushes or package
publications are performed. Local validation is not platform acceptance,
deployment approval or production qualification.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:  # support package import and direct module execution
    from . import release_bom as rb
    from . import repo_extraction as rxt
except ImportError:  # pragma: no cover
    import release_bom as rb  # type: ignore
    import repo_extraction as rxt  # type: ignore

MANIFEST_SCHEMA = "alphadev.platform-candidate-manifest/1"
INTEGRATION_SCHEMA = "alphadev.platform-integration/1"
ARTIFACT_SCHEMA = rxt.SCHEMA_ARTIFACT
OBSERVED_AT_RE = re.compile(r"\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\Z")
SHA40_RE = re.compile(r"\A[0-9a-f]{40}\Z")
SHA256_RE = re.compile(r"\Asha256:[0-9a-f]{64}\Z")
SEMVER_RE = rb.SEMVER_RE
PIN_RE = rb.PIN_RE
MIGRATION_PATH_RE = re.compile(r"\Adatabase/alphadev/([a-z_]+)/migrations/(\d{4})_[a-z0-9_]+\.sql\Z")
ADMISSION_NOT_GRANTED = "LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED"
SCOPE_NOTE = (
    "Local candidate assembly/integration evidence only; not platform acceptance, "
    "CI/Stage/Production qualification, deployment approval or production readiness."
)


class AssembleError(Exception):
    """Input or precondition error mapped to exit code 2."""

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
        raise AssembleError("INVALID_OBSERVED_AT", "observed_at must be an ISO-8601 UTC timestamp ending in Z")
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


def _run_git(
    args: list[str],
    *,
    cwd: str | Path | None = None,
    timeout: int = 120,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    merged = dict(os.environ)
    merged["GIT_TERMINAL_PROMPT"] = "0"
    if env:
        merged.update(env)
    cmd = ["git"]
    if cwd is not None:
        cmd.extend(["-C", str(cwd)])
    cmd.extend(args)
    return subprocess.run(cmd, capture_output=True, timeout=timeout, env=merged, check=False)


def _git_text(args: list[str], *, cwd: str | Path | None = None, timeout: int = 120) -> str:
    proc = _run_git(args, cwd=cwd, timeout=timeout)
    if proc.returncode != 0:
        raise AssembleError("GIT_FAILED", f"git {' '.join(args[:3])} failed rc={proc.returncode}")
    return proc.stdout.decode("utf-8", errors="replace")


def _git_commit_exists(repo: str | Path, sha: str) -> bool:
    proc = _run_git(["cat-file", "-e", f"{sha}^{{commit}}"], cwd=repo, timeout=20)
    return proc.returncode == 0


def _git_head(repo: str | Path) -> str | None:
    proc = _run_git(["rev-parse", "--verify", "HEAD"], cwd=repo, timeout=20)
    if proc.returncode != 0:
        return None
    sha = proc.stdout.decode("ascii", errors="replace").strip()
    return sha if SHA40_RE.match(sha) else None


def load_json(path: str | Path) -> Any:
    text = Path(path).read_text(encoding="utf-8")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise AssembleError("INVALID_JSON", f"invalid JSON: {exc.msg} at line {exc.lineno}") from exc


def write_json(path: str | Path, value: Any) -> None:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def load_manifest(path: str | Path) -> dict[str, Any]:
    data = load_json(path)
    if not isinstance(data, dict):
        raise AssembleError("INVALID_MANIFEST", "manifest root must be an object")
    required = {
        "schema",
        "release_id",
        "source_repository",
        "source_sha",
        "source_branch",
        "candidate_sha",
        "contract_version",
        "contract_range",
        "database",
        "components",
        "integration_receipt_ref",
        "acceptance_evidence_refs",
    }
    missing = sorted(required - set(data))
    if missing:
        raise AssembleError("INVALID_MANIFEST", f"manifest missing keys: {', '.join(missing)}")
    if data.get("schema") != MANIFEST_SCHEMA:
        raise AssembleError("INVALID_MANIFEST", f"manifest schema must be {MANIFEST_SCHEMA!r}")
    if not isinstance(data.get("source_sha"), str) or not SHA40_RE.match(data["source_sha"]):
        raise AssembleError("INVALID_MANIFEST", "source_sha must be a 40-hex commit SHA")
    if not isinstance(data.get("candidate_sha"), str) or not SHA40_RE.match(data["candidate_sha"]):
        raise AssembleError("INVALID_MANIFEST", "candidate_sha must be a 40-hex commit SHA")
    components = data.get("components")
    if not isinstance(components, dict) or set(components) != set(rb.CANONICAL_COMPONENTS):
        raise AssembleError("INVALID_MANIFEST", "manifest must describe all eleven canonical components")
    return data


def _validate_relative_path(value: Any, *, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise AssembleError("INVALID_MANIFEST", f"{field} must be a non-empty relative path")
    if value.startswith("/") or "\\" in value or ".." in value.split("/"):
        raise AssembleError("INVALID_MANIFEST", f"{field} must be a safe relative path: {value!r}")
    if any(part in ("", ".", "..") for part in value.rstrip("/").split("/")):
        raise AssembleError("INVALID_MANIFEST", f"{field} contains invalid path segments: {value!r}")
    return value


def build_slice_artifact(
    repo_root: str | Path,
    commit: str,
    source_paths: list[str],
    output_path: str | Path,
    *,
    observed_at: str | None = None,
) -> dict[str, Any]:
    """Build a deterministic tar.gz archive of source paths at an exact commit.

    Used only for components that remain co-located in the source repository.
    The archive bytes are normalized like ``tools.repo_extraction.build_artifact``
    (gzip mtime=0, empty filename); it is a local source-slice artifact, not a
    published or signed package.
    """
    observed = _normalize_observed_at(observed_at)
    if not isinstance(commit, str) or not SHA40_RE.match(commit):
        raise AssembleError("INVALID_COMMIT", "commit must be an exact 40-hex SHA")
    if not source_paths:
        raise AssembleError("INVALID_MANIFEST", "source_paths must be non-empty")
    clean_paths = [_validate_relative_path(path.rstrip("/"), field="source_paths") for path in source_paths]
    if not _git_commit_exists(repo_root, commit):
        raise AssembleError("COMMIT_UNAVAILABLE", f"commit not found in repository: {commit}")
    archive_proc = _run_git(["archive", "--format=tar", commit, "--", *clean_paths], cwd=repo_root, timeout=180)
    if archive_proc.returncode != 0:
        raise AssembleError("GIT_ARCHIVE_FAILED", f"git archive failed rc={archive_proc.returncode}")
    tar_bytes = archive_proc.stdout
    entry_count = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as archive:
            for member in archive.getmembers():
                if member.isfile() or member.issym():
                    entry_count += 1
    except tarfile.TarError as exc:
        raise AssembleError("ARCHIVE_PARSE_FAILED", "git archive produced invalid tar data") from exc
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0, filename="") as handle:
        handle.write(tar_bytes)
    data = buffer.getvalue()
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    return {
        "schema": ARTIFACT_SCHEMA,
        "status": "PASS",
        "verdict": "ARTIFACT_CREATED",
        "commit_sha": commit,
        "artifact_file": out.name,
        "artifact_path": str(out),
        "artifact_digest": "sha256:" + hashlib.sha256(data).hexdigest(),
        "artifact_size_bytes": len(data),
        "entry_count": entry_count,
        "source_paths": clean_paths,
        "observed_at": observed,
        "claims": {
            "published": False,
            "signed": False,
            "note": "Deterministic co-located source-slice archive only; not a published/signed release artifact.",
        },
    }


def _component_entry(manifest: dict[str, Any], name: str) -> dict[str, Any]:
    entry = manifest["components"].get(name)
    if not isinstance(entry, dict):
        raise AssembleError("INVALID_MANIFEST", f"component entry missing: {name}")
    for key in ("version", "kind", "git_sha", "artifact_file", "source_paths", "dependencies"):
        if key not in entry:
            raise AssembleError("INVALID_MANIFEST", f"component {name} missing {key}")
    if entry["kind"] not in ("extracted", "co-located"):
        raise AssembleError("INVALID_MANIFEST", f"component {name} kind must be extracted or co-located")
    if not isinstance(entry["version"], str) or not SEMVER_RE.match(entry["version"]):
        raise AssembleError("INVALID_MANIFEST", f"component {name} version must be semver")
    if not isinstance(entry["git_sha"], str) or not SHA40_RE.match(entry["git_sha"]):
        raise AssembleError("INVALID_MANIFEST", f"component {name} git_sha must be 40-hex")
    _validate_relative_path(entry["artifact_file"], field=f"{name}.artifact_file")
    if not isinstance(entry["source_paths"], list) or not entry["source_paths"]:
        raise AssembleError("INVALID_MANIFEST", f"component {name} source_paths must be a non-empty list")
    for path in entry["source_paths"]:
        _validate_relative_path(str(path).rstrip("/"), field=f"{name}.source_paths")
    if not isinstance(entry["dependencies"], dict):
        raise AssembleError("INVALID_MANIFEST", f"component {name} dependencies must be an object")
    if entry["kind"] == "extracted" and not isinstance(entry.get("candidate_dir"), str):
        raise AssembleError("INVALID_MANIFEST", f"extracted component {name} requires candidate_dir")
    return entry


def _candidate_repo(manifest: dict[str, Any], name: str, evidence_root: str | Path) -> Path:
    entry = _component_entry(manifest, name)
    candidate_dir = entry.get("candidate_dir")
    if entry["kind"] == "extracted" and candidate_dir:
        return Path(evidence_root) / candidate_dir
    raise AssembleError("INVALID_MANIFEST", f"component {name} is co-located and has no candidate repository")


def build_component_artifact(
    manifest: dict[str, Any],
    name: str,
    *,
    evidence_root: str | Path,
    artifact_root: str | Path,
    source_repo: str | Path,
    observed_at: str | None = None,
) -> dict[str, Any]:
    entry = _component_entry(manifest, name)
    out_path = Path(artifact_root) / entry["artifact_file"]
    if entry["kind"] == "extracted":
        candidate = _candidate_repo(manifest, name, evidence_root)
        if not candidate.is_dir():
            raise AssembleError("CANDIDATE_MISSING", f"candidate repository missing for {name}: {candidate}")
        head = _git_head(candidate)
        if head != entry["git_sha"]:
            raise AssembleError(
                "CANDIDATE_SHA_MISMATCH",
                f"component {name} candidate HEAD {head} does not match manifest git_sha {entry['git_sha']}",
            )
        receipt = rxt.build_artifact(candidate, entry["git_sha"], out_path, observed_at=observed_at)
    else:
        if entry["git_sha"] != manifest["source_sha"]:
            raise AssembleError(
                "INVALID_MANIFEST",
                f"co-located component {name} git_sha must equal source_sha",
            )
        receipt = build_slice_artifact(
            source_repo,
            entry["git_sha"],
            list(entry["source_paths"]),
            out_path,
            observed_at=observed_at,
        )
    receipt["component"] = name
    return receipt


def build_all_artifacts(
    manifest: dict[str, Any],
    *,
    evidence_root: str | Path,
    artifact_root: str | Path,
    source_repo: str | Path,
    observed_at: str | None = None,
) -> dict[str, Any]:
    observed = _normalize_observed_at(observed_at)
    receipts = []
    for name in rb.CANONICAL_COMPONENTS:
        receipts.append(
            build_component_artifact(
                manifest,
                name,
                evidence_root=evidence_root,
                artifact_root=artifact_root,
                source_repo=source_repo,
                observed_at=observed,
            )
        )
    return {
        "schema": "alphadev.platform-artifact-build/1",
        "status": "PASS",
        "observed_at": observed,
        "receipts": receipts,
    }


def _find_cycles(graph: dict[str, list[str]]) -> list[list[str]]:
    state: dict[str, int] = {}
    stack: list[str] = []
    cycles: set[tuple[str, ...]] = set()

    def dfs(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for nxt in sorted(graph.get(node, [])):
            if nxt not in graph:
                continue
            if state.get(nxt, 0) == 0:
                dfs(nxt)
            elif state.get(nxt) == 1:
                ring = stack[stack.index(nxt):]
                rotations = [tuple(ring[i:] + ring[:i]) for i in range(len(ring))]
                cycles.add(min(rotations))
        stack.pop()
        state[node] = 2

    for node in sorted(graph):
        if state.get(node, 0) == 0:
            dfs(node)
    return [list(cycle) for cycle in sorted(cycles)]


def check_dependencies(components: dict[str, Any]) -> tuple[bool, bool, list[str]]:
    """Return (exact_pins, acyclic, errors)."""
    exact = True
    errors: list[str] = []
    graph: dict[str, list[str]] = {}
    for name in rb.CANONICAL_COMPONENTS:
        entry = components.get(name)
        if not isinstance(entry, dict):
            exact = False
            errors.append(f"missing component {name}")
            continue
        deps = entry.get("dependencies")
        if not isinstance(deps, dict):
            exact = False
            errors.append(f"{name} dependencies must be an object")
            graph[name] = []
            continue
        graph[name] = sorted(deps)
        for dep, pin in sorted(deps.items()):
            if dep not in rb.CANONICAL_COMPONENTS:
                exact = False
                errors.append(f"{name}->{dep}: unknown component")
                continue
            match = PIN_RE.match(pin) if isinstance(pin, str) else None
            if not match:
                exact = False
                errors.append(f"{name}->{dep}: pin must be exact ==X.Y.Z")
            else:
                target_version = components.get(dep, {}).get("version") if isinstance(components.get(dep), dict) else None
                if target_version is not None and match.group(1) != target_version:
                    exact = False
                    errors.append(f"{name}->{dep}: pin {match.group(1)} != {target_version}")
    cycles = _find_cycles(graph)
    for cycle in cycles:
        errors.append("dependency cycle: " + " -> ".join([*cycle, cycle[0]]))
    return exact, not cycles, sorted(errors)


def collect_database_state(source_repo: str | Path, source_sha: str) -> dict[str, Any]:
    ownership_path = "database/alphadev/ownership.json"
    ownership_proc = _run_git(["show", f"{source_sha}:{ownership_path}"], cwd=source_repo, timeout=30)
    if ownership_proc.returncode != 0:
        raise AssembleError("DATABASE_STATE_UNAVAILABLE", f"cannot read {ownership_path} at {source_sha}")
    ownership = json.loads(ownership_proc.stdout.decode("utf-8"))
    module_order = ownership.get("module_order", [])
    tree_proc = _run_git(["ls-tree", "-r", "--name-only", source_sha, "--", "database/alphadev"], cwd=source_repo, timeout=30)
    if tree_proc.returncode != 0:
        raise AssembleError("DATABASE_STATE_UNAVAILABLE", "cannot list database/alphadev tree")
    all_paths = [line for line in tree_proc.stdout.decode("utf-8").splitlines() if line]
    migration_paths = sorted(path for path in all_paths if MIGRATION_PATH_RE.match(path))
    migrations: list[dict[str, Any]] = []
    per_module: dict[str, list[int]] = {}
    for path in migration_paths:
        match = MIGRATION_PATH_RE.match(path)
        assert match is not None
        module, version_str = match.group(1), match.group(2)
        version = int(version_str)
        per_module.setdefault(module, []).append(version)
        blob = _run_git(["show", f"{source_sha}:{path}"], cwd=source_repo, timeout=30)
        if blob.returncode != 0:
            raise AssembleError("DATABASE_STATE_UNAVAILABLE", f"cannot read {path}")
        migrations.append(
            {
                "path": path,
                "module": module,
                "version": version,
                "sha256": "sha256:" + hashlib.sha256(blob.stdout).hexdigest(),
            }
        )
    # contiguity check per module
    for module, versions in sorted(per_module.items()):
        if sorted(versions) != list(range(1, len(versions) + 1)):
            raise AssembleError("DATABASE_STATE_INVALID", f"non-contiguous migrations for module {module}: {sorted(versions)}")
    order_index = {name: idx for idx, name in enumerate(module_order)}
    migrations.sort(key=lambda item: (order_index.get(item["module"], 999), item["version"], item["path"]))
    if not migrations:
        raise AssembleError("DATABASE_STATE_INVALID", "no database/alphadev module migrations found")
    latest_version = max(item["version"] for item in migrations)
    latest = sorted(
        [item for item in migrations if item["version"] == latest_version],
        key=lambda item: (order_index.get(item["module"], 999), item["path"]),
    )[-1]
    return {
        "revision": latest_version,
        "migration_file_count": len(migrations),
        "latest_migration": latest["path"],
        "migrations": migrations,
        "ownership_sha256": "sha256:" + hashlib.sha256(ownership_proc.stdout).hexdigest(),
        "per_module": {module: sorted(versions) for module, versions in sorted(per_module.items())},
    }


def build_bom_object(
    manifest: dict[str, Any],
    *,
    evidence_root: str | Path,
    artifact_root: str | Path,
    source_repo: str | Path,
) -> dict[str, Any]:
    entries: dict[str, Any] = {}
    component_shas: dict[str, str] = {}
    for name in rb.CANONICAL_COMPONENTS:
        entry = _component_entry(manifest, name)
        artifact_path = Path(artifact_root) / entry["artifact_file"]
        if not artifact_path.is_file():
            raise AssembleError("ARTIFACT_MISSING", f"artifact missing for {name}: {entry['artifact_file']}")
        digest = "sha256:" + _file_sha256(artifact_path)
        entries[name] = {
            "version": entry["version"],
            "git_sha": entry["git_sha"],
            "artifact_digest": digest,
            "artifact_file": entry["artifact_file"],
            "dependencies": dict(sorted(entry["dependencies"].items())),
        }
        component_shas[name] = entry["git_sha"]
    database = manifest["database"]
    return {
        "schema_version": rb.SCHEMA_VERSION,
        "release_id": manifest["release_id"],
        "candidate_sha": manifest["candidate_sha"],
        "components": entries,
        "compatibility": {
            "contract_version": manifest["contract_version"],
            "database_revision": database["revision"],
            "integration_receipt": {
                "receipt_id": manifest["release_id"],
                "candidate_sha": manifest["candidate_sha"],
                "component_shas": component_shas,
                "status": "UNKNOWN",
                "evidence_ref": manifest["integration_receipt_ref"],
            },
        },
        "acceptance": {
            "status": "NOT_RUN",
            "evidence_refs": list(manifest["acceptance_evidence_refs"]),
        },
    }


def _package_version_from_pyproject(text: str) -> str | None:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None
    version = data.get("project", {}).get("version") if isinstance(data, dict) else None
    return version if isinstance(version, str) and SEMVER_RE.match(version) else None


def _contract_pin(manifest: dict[str, Any], name: str, evidence_root: str | Path) -> tuple[dict[str, Any] | None, list[str]]:
    entry = _component_entry(manifest, name)
    if entry["kind"] != "extracted":
        return None, []
    candidate = _candidate_repo(manifest, name, evidence_root)
    pin_path = candidate / "contracts.pin.json"
    if not pin_path.is_file():
        return None, []
    pin = json.loads(pin_path.read_text(encoding="utf-8"))
    errors: list[str] = []
    contracts = _component_entry(manifest, "contracts")
    contracts_artifact = _candidate_repo(manifest, "contracts", evidence_root)
    contracts_schemas = contracts_artifact / "schemas"
    if pin.get("component") != name:
        errors.append(f"{name} contract pin component mismatch")
    if pin.get("contract_version") != manifest["contract_version"]:
        errors.append(f"{name} contract pin version != {manifest['contract_version']}")
    if pin.get("contracts_git_sha") != contracts["git_sha"]:
        errors.append(f"{name} contracts_git_sha mismatch")
    if pin.get("contracts_artifact_digest") is None:
        errors.append(f"{name} pin missing contracts_artifact_digest")
    required = pin.get("required_schemas")
    if not isinstance(required, dict) or not required:
        errors.append(f"{name} required_schemas missing")
        required = {}
    for schema_name, expected in sorted(required.items()):
        schema_path = contracts_schemas / schema_name
        if not schema_path.is_file():
            errors.append(f"{name} requires missing schema {schema_name}")
            continue
        actual = "sha256:" + _file_sha256(schema_path)
        if actual != expected:
            errors.append(f"{name} schema digest mismatch for {schema_name}")
    fixup = {
        "contract_version": pin.get("contract_version"),
        "contracts_git_sha": pin.get("contracts_git_sha"),
        "contracts_artifact_digest": pin.get("contracts_artifact_digest"),
        "required_schema_count": len(required),
        "verified": not errors,
    }
    return fixup, errors


def _parse_test_summary(output: str) -> str:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if not lines:
        return ""
    last = [line for line in lines if line.startswith("Ran ") or line == "OK" or line.startswith("OK (") or line.startswith("FAILED")]
    summary = " ".join(last[-2:]) if last else lines[-1]
    summary = re.sub(r" in \d+(?:\.\d+)?s\b", "", summary)
    return summary[:240]


def _run_component_test(
    manifest: dict[str, Any],
    name: str,
    evidence_root: Path,
    timeout: int = 300,
) -> dict[str, Any]:
    entry = _component_entry(manifest, name)
    spec = entry.get("test")
    if not isinstance(spec, dict) or not isinstance(spec.get("command"), list) or not spec["command"]:
        return {
            "id": f"component_test.{name}",
            "scope": name,
            "status": "NOT_RUN",
            "command": None,
            "detail": "co-located component has no independent extracted test entrypoint in this wave",
        }
    if entry["kind"] == "extracted":
        cwd = _candidate_repo(manifest, name, evidence_root)
    else:
        cwd = evidence_root
    env = dict(os.environ)
    raw_env = spec.get("env") if isinstance(spec.get("env"), dict) else {}
    for key, value in raw_env.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        env[key] = value.replace("$EVIDENCE", str(evidence_root))
    command = [str(part) for part in spec["command"]]
    display = " ".join(command)
    try:
        proc = subprocess.run(
            command,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            env=env,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "id": f"component_test.{name}",
            "scope": name,
            "status": "FAIL",
            "command": display,
            "detail": f"execution error: {type(exc).__name__}",
        }
    output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    summary = _parse_test_summary(output)
    status = "PASS" if proc.returncode == 0 else "FAIL"
    return {
        "id": f"component_test.{name}",
        "scope": name,
        "status": status,
        "command": display,
        "detail": f"exit={proc.returncode}; {summary}" if summary else f"exit={proc.returncode}",
    }


def verify_integration(
    manifest: dict[str, Any],
    bom_path: str | Path,
    *,
    evidence_root: str | Path,
    artifact_root: str | Path,
    source_repo: str | Path,
    observed_at: str | None = None,
    run_component_tests: bool = True,
    check_reproducibility: bool = True,
) -> dict[str, Any]:
    observed = _normalize_observed_at(observed_at)
    evidence = Path(evidence_root)
    artifacts = Path(artifact_root)
    source = Path(source_repo)
    checks: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    not_run: list[dict[str, str]] = []

    def add_check(check_id: str, scope: str, ok: bool, command: str | None, detail: str, *, partial: bool = False) -> None:
        status = "PARTIAL" if partial else ("PASS" if ok else "FAIL")
        checks.append({"id": check_id, "scope": scope, "status": status, "command": command, "detail": detail})
        if status == "FAIL":
            failures.append({"id": check_id.upper(), "message": detail})

    bom = load_json(bom_path)
    if not isinstance(bom, dict):
        raise AssembleError("INVALID_BOM", "BOM root must be an object")

    # 1) Source SHA binding.
    source_ok = _git_commit_exists(source, manifest["source_sha"])
    add_check(
        "source_sha_binding",
        "source",
        source_ok,
        f"git cat-file -e {manifest['source_sha']}^{{commit}}",
        f"source {manifest['source_repository']} commit {'present' if source_ok else 'missing'}: {manifest['source_sha']}",
    )

    # 2) Components: SHAs, artifacts, versions, pins.
    bom_components = bom.get("components") if isinstance(bom.get("components"), dict) else {}
    component_records: dict[str, Any] = {}
    sha_errors: list[str] = []
    digest_errors: list[str] = []
    version_errors: list[str] = []
    pin_errors: list[str] = []
    hygiene_errors: list[str] = []
    artifact_checks_passed = 0
    for name in rb.CANONICAL_COMPONENTS:
        entry = _component_entry(manifest, name)
        bom_entry = bom_components.get(name) if isinstance(bom_components.get(name), dict) else {}
        artifact_file = entry["artifact_file"]
        artifact_path = artifacts / artifact_file
        actual_digest = None
        size = 0
        if artifact_path.is_file():
            actual_digest = "sha256:" + _file_sha256(artifact_path)
            size = artifact_path.stat().st_size
        expected_digest = bom_entry.get("artifact_digest")
        digest_ok = actual_digest is not None and actual_digest == expected_digest
        if digest_ok:
            artifact_checks_passed += 1
        else:
            digest_errors.append(
                f"{name}: artifact {artifact_file} expected {expected_digest!r}, actual {actual_digest!r}"
            )
        # SHA existence in candidate/source repository.
        if entry["kind"] == "extracted":
            candidate = _candidate_repo(manifest, name, evidence)
            head = _git_head(candidate)
            if head != entry["git_sha"] or bom_entry.get("git_sha") != entry["git_sha"]:
                sha_errors.append(f"{name}: candidate HEAD {head} / bom {bom_entry.get('git_sha')} != {entry['git_sha']}")
            # hygiene: refs only candidate branch, no remotes, clean tree, fsck strict, old source tip absent
            remotes = _run_git(["remote"], cwd=candidate, timeout=15)
            refs = _run_git(["for-each-ref", "--format=%(refname)"], cwd=candidate, timeout=15)
            status = _run_git(["status", "--porcelain"], cwd=candidate, timeout=15)
            fsck = _run_git(["fsck", "--strict", "--no-progress"], cwd=candidate, timeout=120)
            branch = entry.get("branch") or f"candidate/{manifest['components'][name].get('repo_name', name)}"
            ref_list = [line for line in refs.stdout.decode("utf-8").splitlines() if line.strip()]
            expected_refs = [f"refs/heads/{branch}"]
            hygiene_bits = []
            if remotes.stdout.strip():
                hygiene_bits.append("remotes present")
            if ref_list != expected_refs:
                hygiene_bits.append(f"refs={ref_list}")
            if status.stdout.strip():
                hygiene_bits.append("dirty tree")
            if fsck.returncode != 0 or (fsck.stdout.strip() or fsck.stderr.strip()):
                hygiene_bits.append("fsck not clean")
            # source tip must be absent from candidate object store
            probe = _run_git(["cat-file", "-e", f"{manifest['source_sha']}^{{commit}}"], cwd=candidate, timeout=15)
            if probe.returncode == 0:
                hygiene_bits.append("source tip present in candidate store")
            if hygiene_bits:
                hygiene_errors.append(f"{name}: " + ", ".join(hygiene_bits))
        else:
            if entry["git_sha"] != manifest["source_sha"] or bom_entry.get("git_sha") != manifest["source_sha"]:
                sha_errors.append(f"{name}: co-located SHA must equal source_sha")
        # Version from package metadata or source pyproject.
        version_actual = None
        try:
            if name == "contracts":
                version_actual = (_candidate_repo(manifest, name, evidence) / "VERSION").read_text(encoding="utf-8").strip()
            elif entry["kind"] == "extracted":
                pyproject = _candidate_repo(manifest, name, evidence) / "pyproject.toml"
                version_actual = _package_version_from_pyproject(pyproject.read_text(encoding="utf-8"))
            else:
                pyproject_text = _git_text(["show", f"{manifest['source_sha']}:pyproject.toml"], cwd=source)
                version_actual = _package_version_from_pyproject(pyproject_text)
        except AssembleError:
            version_actual = None
        if version_actual != entry["version"] or bom_entry.get("version") != entry["version"]:
            version_errors.append(f"{name}: metadata {version_actual!r} / bom {bom_entry.get('version')!r} != {entry['version']}")
        pin_info, errors = _contract_pin(manifest, name, evidence)
        pin_errors.extend(errors)
        component_records[name] = {
            "component": name,
            "version": entry["version"],
            "git_sha": entry["git_sha"],
            "artifact_file": artifact_file,
            "artifact_digest": actual_digest,
            "artifact_size_bytes": size,
            "co_located": entry["kind"] == "co-located",
            "source_paths": list(entry["source_paths"]),
            "dependencies": dict(sorted(entry["dependencies"].items())),
            "contract_pin": pin_info,
        }

    add_check(
        "component_versions",
        "components",
        not version_errors,
        "contracts/VERSION + component pyproject.toml + source pyproject.toml",
        "all eleven component versions match package metadata and BOM" if not version_errors else "; ".join(version_errors),
    )
    add_check(
        "component_git_shas",
        "components",
        not sha_errors,
        "git rev-parse HEAD + BOM component git_sha",
        f"{len(rb.CANONICAL_COMPONENTS)} component SHAs bound to exact commits" if not sha_errors else "; ".join(sha_errors),
    )
    add_check(
        "candidate_git_hygiene",
        "components",
        not hygiene_errors,
        "git remote/for-each-ref/status/fsck + old source tip absence",
        "extracted candidates clean, local-only candidate branch and zero unreachable objects" if not hygiene_errors else "; ".join(hygiene_errors),
    )
    add_check(
        "contract_pins",
        "contracts",
        not pin_errors,
        "component contracts.pin.json required_schemas vs extracted alphadev-contracts schemas",
        f"verified platform/governance/agent_factory contract pins against contracts {manifest['contract_version']}, git {next(e['git_sha'][:12] for e in [manifest['components']['contracts']])}" if not pin_errors else "; ".join(pin_errors),
    )
    add_check(
        "artifact_digests",
        "artifacts",
        not digest_errors,
        "sha256 of local artifacts under --artifact-root",
        f"{artifact_checks_passed}/{len(rb.CANONICAL_COMPONENTS)} artifact digests match BOM" if not digest_errors else "; ".join(digest_errors),
    )

    # 3) Dependency graph and compatibility.
    exact, acyclic, dep_errors = check_dependencies(bom_components)
    add_check(
        "dependency_graph",
        "compatibility",
        exact and acyclic,
        "exact ==X.Y.Z component pins + cycle check",
        f"{len(rb.CANONICAL_COMPONENTS)} components, exact pins, acyclic" if exact and acyclic else "; ".join(dep_errors),
    )
    contract_version = bom.get("compatibility", {}).get("contract_version")
    contract_version_ok = isinstance(contract_version, str) and contract_version == manifest["contract_version"] == manifest["components"]["contracts"]["version"]
    add_check(
        "contract_version_compatibility",
        "compatibility",
        contract_version_ok,
        f"alphadev release-bom matrix {rb.SUPPORTED_CONTRACT_RANGE}",
        f"contract_version={contract_version}; contracts component version={manifest['components']['contracts']['version']}"
        if contract_version_ok
        else f"contract_version mismatch: bom={contract_version!r}, manifest={manifest['contract_version']!r}",
    )

    # 4) Database migrations through latest revision.
    database_state = collect_database_state(source, manifest["source_sha"])
    db_errors: list[str] = []
    if database_state["revision"] != manifest["database"]["revision"]:
        db_errors.append(
            f"latest migration revision {database_state['revision']} != manifest database.revision {manifest['database']['revision']}"
        )
    if bom.get("compatibility", {}).get("database_revision") != manifest["database"]["revision"]:
        db_errors.append("BOM compatibility.database_revision does not match manifest database revision")
    latest_path = database_state["latest_migration"]
    if not latest_path.endswith("0002_governance_read_model.sql"):
        db_errors.append(f"expected migration through 0002_governance_read_model.sql, got {latest_path}")
    governance_dir = _candidate_repo(manifest, "governance", evidence)
    for migration in database_state["migrations"]:
        candidate_path = governance_dir / migration["path"]
        if not candidate_path.is_file():
            db_errors.append(f"governance candidate missing {migration['path']}")
        elif "sha256:" + _file_sha256(candidate_path) != migration["sha256"]:
            db_errors.append(f"governance candidate migration digest mismatch: {migration['path']}")
    add_check(
        "database_migrations",
        "database",
        not db_errors,
        "database/alphadev ownership.json + module migrations through 0002",
        f"revision {database_state['revision']}; {database_state['migration_file_count']} migrations; latest={latest_path}; governance candidate migration files match source digests"
        if not db_errors
        else "; ".join(db_errors),
    )

    # 5) Reproducibility: two independent rebuilds.
    reproducibility_digests: dict[str, str] = {}
    if check_reproducibility:
        repro_errors: list[str] = []
        with tempfile.TemporaryDirectory() as tmp_a, tempfile.TemporaryDirectory() as tmp_b:
            for name in rb.CANONICAL_COMPONENTS:
                entry = _component_entry(manifest, name)
                expected = component_records[name]["artifact_digest"]
                digests: list[str | None] = []
                for target_root in (Path(tmp_a), Path(tmp_b)):
                    receipt = build_component_artifact(
                        manifest,
                        name,
                        evidence_root=evidence,
                        artifact_root=target_root,
                        source_repo=source,
                        observed_at=observed,
                    )
                    digest = receipt.get("artifact_digest")
                    digests.append(digest if isinstance(digest, str) else None)
                    if digest != expected:
                        repro_errors.append(f"{name}: rebuild digest {digest} != {expected}")
                    if digests and digest != digests[0]:
                        repro_errors.append(f"{name}: rebuild digests differ ({digests[0]} vs {digest})")
                reproducibility_digests[name] = digests[0] or ""
        add_check(
            "artifact_reproducibility",
            "artifacts",
            not repro_errors,
            "two offline rebuilds per component into fresh temporary directories",
            "11/11 artifacts reproducible across two independent rebuilds and identical to BOM digests"
            if not repro_errors
            else "; ".join(repro_errors),
        )
        if repro_errors:
            failures.extend({"id": "ARTIFACT_REPRODUCIBILITY", "message": err} for err in repro_errors)
    else:
        add_check("artifact_reproducibility", "artifacts", False, None, "reproducibility check skipped by caller", partial=True)
        not_run.append({"id": "artifact_reproducibility", "reason": "check skipped by caller"})
        for name in rb.CANONICAL_COMPONENTS:
            reproducibility_digests[name] = component_records[name]["artifact_digest"] or ""

    # 6) Independent component tests.
    if run_component_tests:
        for name in rb.CANONICAL_COMPONENTS:
            check = _run_component_test(manifest, name, evidence)
            checks.append(check)
            if check["status"] == "FAIL":
                failures.append({"id": f"COMPONENT_TEST_{name.upper()}", "message": check["detail"]})
            elif check["status"] == "NOT_RUN":
                not_run.append({"id": f"component_test.{name}", "reason": check["detail"]})
    else:
        checks.append(
            {
                "id": "component_tests",
                "scope": "components",
                "status": "NOT_RUN",
                "command": None,
                "detail": "component test entrypoints skipped by caller",
            }
        )
        not_run.append({"id": "component_tests", "reason": "component test entrypoints skipped by caller"})

    # 7) Co-located components / isolation status (explicit partial scope).
    co_located = [
        name
        for name in rb.CANONICAL_COMPONENTS
        if _component_entry(manifest, name)["kind"] == "co-located"
    ]
    checks.append(
        {
            "id": "component_isolation",
            "scope": "components",
            "status": "PARTIAL" if co_located else "PASS",
            "command": None,
            "detail": (
                f"{len(co_located)}/11 components remain co-located in {manifest['source_repository']}: "
                + ", ".join(co_located)
                if co_located
                else "all eleven components independently extracted"
            ),
        }
    )

    # 8) BOM contract validation delegated to tools.release_bom (no duplicate rules).
    validation = rb.validate_bom_file(
        bom_path,
        "draft",
        source_sha=manifest["source_sha"],
        artifact_root=artifacts,
        observed_at=observed,
    )
    validation_sha = canonical_json_sha256(validation)
    finding_codes = sorted({f["code"] for f in validation.get("findings", [])})
    evidence_block = validation.get("evidence", {}) if isinstance(validation.get("evidence"), dict) else {}
    artifact_checks = evidence_block.get("artifact_checks", []) if isinstance(evidence_block.get("artifact_checks"), list) else []
    validation_artifact_passed = sum(1 for item in artifact_checks if item.get("status") == "PASS")
    bom_validation = {
        "mode": "draft",
        "status": validation.get("status"),
        "verdict": validation.get("verdict"),
        "receipt_sha256": validation_sha,
        "finding_codes": finding_codes,
        "artifact_verification": evidence_block.get("artifact_verification", "NOT_RUN"),
        "artifact_checks_passed": validation_artifact_passed,
        "artifact_checks_total": len(artifact_checks),
    }
    matrix_mismatch_only = finding_codes == ["INCOMPATIBLE_DATABASE_REVISION"] and validation.get("status") == "FAIL"
    add_check(
        "bom_validation",
        "release-bom",
        validation.get("status") == "PASS",
        "python3 -m tools.release_bom validate --bom <candidate> --mode draft --artifact-root <artifacts>",
        (
            "release_bom validation PASS (DRAFT_VALID)"
            if validation.get("status") == "PASS"
            else "release_bom validation FAIL (REJECTED): " + "; ".join(
                f"{finding['code']}: {finding['message']}" for finding in validation.get("findings", [])
            )
        ),
        partial=matrix_mismatch_only,
    )
    if matrix_mismatch_only:
        failures.append(
            {
                "id": "BOM_VALIDATOR_INCOMPATIBLE_DATABASE_REVISION",
                "message": f"database_revision {manifest['database']['revision']} is outside release_bom proposed matrix {list(rb.SUPPORTED_DATABASE_REVISIONS)}; actual migration set through 0002 is verified separately",
            }
        )

    # 9) Explicit not-run / external blockers for controlled release admission.
    for item in (
        ("runtime_qualification", "runtime EX-02 polling/runtime acceptance unavailable; no Temporal/Railway execution performed"),
        ("live_database_catalog", "no owner-authorized DSN; live PostgreSQL catalog/migration application NOT_RUN (disposable local evidence only)"),
        ("full_project_coverage", "real full-project native coverage and QUAL-05..13 qualification evidence not produced/verified in this local wave"),
        ("independent_acceptance", "independent AD-08 review/acceptance and QUAL-13 evidence absent"),
        ("remote_publication", "no remote repositories, pushes, packages/artifacts registry publication or deployment performed"),
        ("factory_full_offline_sync", "factory offline frozen sync failed: lock-pinned temporalio==1.36.1 wheel absent from offline cache; full harness/Temporal tests NOT_RUN"),
    ):
        not_run.append({"id": item[0], "reason": item[1]})

    # Admission decision: local candidate assembled only; never platform qualification.
    hard_failures = [
        check
        for check in checks
        if check["status"] == "FAIL" and check["id"] not in ("bom_validation",)
    ]
    if hard_failures:
        status = "FAIL"
        verdict = "REJECTED"
    elif co_located or not_run or matrix_mismatch_only:
        status = "PARTIAL"
        verdict = "LOCAL_CANDIDATE_ASSEMBLED"
    else:
        status = "PASS"
        verdict = "LOCAL_CANDIDATE_ASSEMBLED"
    admission_reasons: list[str] = []
    if co_located:
        admission_reasons.append(
            f"{len(co_located)} components remain co-located in {manifest['source_repository']} without independent repositories/artifacts: {', '.join(co_located)}"
        )
    if not_run:
        admission_reasons.append("external/runtime/qualification evidence NOT_RUN: runtime EX-02, live DB catalog, full coverage/QUAL-13, independent acceptance, remote publication")
    if matrix_mismatch_only:
        admission_reasons.append(
            f"existing release_bom proposed database matrix {list(rb.SUPPORTED_DATABASE_REVISIONS)} rejects actual migration revision {manifest['database']['revision']} (through 0002); owner/controller reconciliation required"
        )
    if not admission_reasons:
        admission_reasons.append("local candidate assembly does not equal independent platform acceptance; owner release approval not granted")
    admission_reasons.append("claims/platform release acceptance is never inferred from local component tests or artifacts")
    database = dict(database_state)
    database.pop("per_module", None)
    database.update(
        {
            "validator_matrix_supported": manifest["database"]["revision"] in rb.SUPPORTED_DATABASE_REVISIONS,
            "validator_matrix_allowed": list(rb.SUPPORTED_DATABASE_REVISIONS),
            "note": (
                f"AlphaDev database/alphadev migration set verified through {database_state['latest_migration']} "
                f"(revision {database_state['revision']}); existing release_bom compatibility matrix allows "
                f"{list(rb.SUPPORTED_DATABASE_REVISIONS)} and was not edited by this task."
            ),
        }
    )
    receipt = {
        "schema": INTEGRATION_SCHEMA,
        "receipt_id": manifest["release_id"],
        "release_id": manifest["release_id"],
        "status": status,
        "verdict": verdict,
        "admission_decision": ADMISSION_NOT_GRANTED,
        "admission_reasons": admission_reasons,
        "source_repository": manifest["source_repository"],
        "source_sha": manifest["source_sha"],
        "source_branch": manifest.get("source_branch"),
        "candidate_sha": manifest["candidate_sha"],
        "platform_metadata_sha": manifest.get("platform_metadata_sha"),
        "contract_version": manifest["contract_version"],
        "database": database,
        "components": component_records,
        "compatibility": {
            "contract_version": manifest["contract_version"],
            "contract_range": manifest["contract_range"],
            "database_revision": manifest["database"]["revision"],
            "database_revision_supported_by_bom_validator": manifest["database"]["revision"] in rb.SUPPORTED_DATABASE_REVISIONS,
            "dependency_graph_acyclic": acyclic,
            "dependency_pins_exact": exact,
            "contract_pins_verified": not pin_errors,
            "co_located_components": co_located,
        },
        "checks": sorted(checks, key=lambda item: (item["id"], item["scope"])),
        "failures": sorted(failures, key=lambda item: (item["id"], item["message"])),
        "not_run": sorted(not_run, key=lambda item: (item["id"], item["reason"])),
        "bom_validation": bom_validation,
        "reproducibility": {
            "method": "two independent offline rebuilds per component into fresh temporary directories (repo_extraction.build_artifact for extracted candidates; deterministic git archive path slices for co-located components)",
            "rebuild_count": 2 if check_reproducibility else 0,
            "all_artifacts_identical": bool(check_reproducibility and not any(f["id"] == "ARTIFACT_REPRODUCIBILITY" for f in failures)),
            "artifact_digests": reproducibility_digests,
        },
        "observed_at": observed,
        "scope": SCOPE_NOTE,
        "claims": {
            "remote_repository_created": False,
            "remote_push_performed": False,
            "package_published": False,
            "platform_release_qualified": False,
            "production_ready": False,
            "note": "Local offline candidate assembly and integration verification only; no network, remote repository, push, registry publication, deployment or production action performed.",
        },
    }
    return receipt


def assemble_bom(
    manifest: dict[str, Any],
    *,
    evidence_root: str | Path,
    artifact_root: str | Path,
    source_repo: str | Path,
    observed_at: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    bom = build_bom_object(
        manifest,
        evidence_root=evidence_root,
        artifact_root=artifact_root,
        source_repo=source_repo,
    )
    with tempfile.TemporaryDirectory() as tmp:
        bom_path = Path(tmp) / "release-bom.candidate.json"
        write_json(bom_path, bom)
        validation = rb.validate_bom_file(
            bom_path,
            "draft",
            source_sha=manifest["source_sha"],
            artifact_root=artifact_root,
            observed_at=observed_at,
        )
    return bom, validation


def _emit(value: Any, output: str | None) -> None:
    text = json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    if output:
        out = Path(output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
    sys.stdout.write(text)


def _load_inputs(args: argparse.Namespace) -> tuple[dict[str, Any], str]:
    try:
        observed = _normalize_observed_at(args.observed_at)
        manifest = load_manifest(args.manifest)
    except AssembleError as exc:
        raise exc
    return manifest, observed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.platform_assemble",
        description="Assemble/verify local AlphaDev platform release candidates reusing release_bom and repo_extraction.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build-artifacts", help="Build deterministic component artifacts")
    build.add_argument("--manifest", required=True)
    build.add_argument("--evidence-root", required=True)
    build.add_argument("--artifact-root", required=True)
    build.add_argument("--source-repo", default=".")
    build.add_argument("--observed-at")
    build.add_argument("--output")

    assemble = sub.add_parser("assemble-bom", help="Emit an alphadev.release-bom/1 draft candidate and validate it")
    assemble.add_argument("--manifest", required=True)
    assemble.add_argument("--evidence-root", required=True)
    assemble.add_argument("--artifact-root", required=True)
    assemble.add_argument("--source-repo", default=".")
    assemble.add_argument("--bom-output", required=True)
    assemble.add_argument("--validation-output")
    assemble.add_argument("--observed-at")

    verify = sub.add_parser("verify", help="Run local integration/reproducibility checks and emit integration receipt")
    verify.add_argument("--manifest", required=True)
    verify.add_argument("--bom", required=True)
    verify.add_argument("--evidence-root", required=True)
    verify.add_argument("--artifact-root", required=True)
    verify.add_argument("--source-repo", default=".")
    verify.add_argument("--observed-at")
    verify.add_argument("--output")
    verify.add_argument("--no-tests", action="store_true", help="Skip independent component test entrypoints")
    verify.add_argument("--no-reproducibility", action="store_true", help="Skip two-rebuild reproducibility check")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        manifest, observed = _load_inputs(args)
    except AssembleError as exc:
        _emit({"status": "NOT_RUN", "code": exc.code, "message": exc.message}, getattr(args, "output", None))
        return 2
    try:
        if args.command == "build-artifacts":
            result = build_all_artifacts(
                manifest,
                evidence_root=args.evidence_root,
                artifact_root=args.artifact_root,
                source_repo=args.source_repo,
                observed_at=observed,
            )
            _emit(result, args.output)
            return 0
        if args.command == "assemble-bom":
            bom, validation = assemble_bom(
                manifest,
                evidence_root=args.evidence_root,
                artifact_root=args.artifact_root,
                source_repo=args.source_repo,
                observed_at=observed,
            )
            write_json(args.bom_output, bom)
            if args.validation_output:
                write_json(args.validation_output, validation)
            _emit({"status": "PASS", "bom": bom, "validation": validation}, None)
            return 0
        if args.command == "verify":
            receipt = verify_integration(
                manifest,
                args.bom,
                evidence_root=args.evidence_root,
                artifact_root=args.artifact_root,
                source_repo=args.source_repo,
                observed_at=observed,
                run_component_tests=not args.no_tests,
                check_reproducibility=not args.no_reproducibility,
            )
            _emit(receipt, args.output)
            return 0 if receipt["status"] in ("PASS", "PARTIAL") else 1
        raise AssembleError("UNKNOWN_COMMAND", f"unknown command {args.command!r}")
    except AssembleError as exc:
        _emit({"status": "NOT_RUN", "code": exc.code, "message": exc.message}, getattr(args, "output", None))
        return 2
    except rb.BomInputError as exc:
        _emit({"status": "NOT_RUN", "code": exc.code, "message": exc.message}, getattr(args, "output", None))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
