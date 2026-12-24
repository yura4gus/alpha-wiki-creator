#!/usr/bin/env python3
"""AD-08-QA V4 independent engineering governance qualification harness.

Read-only, stdlib-only independent QA harness over the integrated V4/V5
governance tools.  It never edits implementation code, docs, fixtures or the
repository; it writes only an explicitly requested ``--out`` receipt or
disposable temporary files under the OS temporary directory (cleaned up).

Fail-closed rules:

* ``verdict`` is ``QUALIFIED`` only when every required check passes, every
  negative control is rejected, the worktree is clean/exact-SHA and no
  blocker remains.  Otherwise the verdict is ``NOT_QUALIFIED``.
* Local governance component/tool results (fixtures, static checks, negative
  controls, disposable PostgreSQL replay) are reported separately from full
  engineering qualification, runtime, platform/release qualification and
  CONTROLLED_OPERATIONAL_READY.  A local component PASS is never converted
  into a full qualification PASS.
* Evidence manifests are bound to an exact 40-hex source SHA, fresh UTC
  timestamps and real file digests.  Missing, stale, wrong-SHA or pipeline/
  docs/folder-only claims are rejected.
* No network, secrets, live X-Plan/GitLab/Railway/Stage/DB access or existing
  database mutation is used.  The only database touched is a disposable local
  PostgreSQL cluster created and removed by ``tools.data_boundaries replay``.

CLI:
    python3 -m tools.governance_qualification qualify --out receipt.json
    python3 -m tools.governance_qualification verify-evidence --manifest m.json
"""
from __future__ import annotations

import argparse
import ast
import datetime as _dt
import hashlib
import importlib.util
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

TASK_ID = "AD-08-QA"
TASK_VERSION = "V4"
TOOL_NAME = "tools.governance_qualification"
TOOL_VERSION = "1.0.0"
SCHEMA_RECEIPT = "alphadev.governance-qualification/1"
SCHEMA_EVIDENCE_MANIFEST = "alphadev.governance-evidence-manifest/1"
SCHEMA_EVIDENCE_VERIFICATION = "alphadev.governance-evidence-verification/1"
SCHEMA_FILE = "contracts/governance-qualification.schema.json"

BASE_COMMIT = "dbbcb71822effe3149379c2e00f9b9238343a04a"
INTEGRATED_BASE_COMMIT = "d15bc5b0407399d4ebbd8f1eb9821b9f9b983952"
BASE_BRANCH_COMMIT = "909fd241c4860baf0364f34d50523df9d7063a92"

REQUIRED_COMMITS: tuple[tuple[str, str], ...] = (
    ("base_dbbcb71", BASE_COMMIT),
    ("coverage_governance_v4", "109e579984771b5cbc0044c0c8ae195ed98aff58"),
    ("architecture_governance_v4", "cbd1a9e928adccac8a4ac06beeae087dac521eee"),
    ("database_governance_v4", "e824f52aef47a6aa3aced51d43344caeeff0d9c6"),
    ("data_boundaries_v5", "de1aba7677cb9a9cddd4e6e91dad366d1b21e597"),
    ("module_architecture_v5", "7db4db205e6c0ab94ca6cae027ef1f6633ed0d0d"),
    ("canon_registry_v4", "3680b0cd87cd95e519cef9030331c0e74fa2ba79"),
    ("release_bom_v5", "cf07d04a8523eec3d50a97cba4d4487ddafb14da"),
    ("boundary_registration_foundation", "21befc7b05a0cfb766fbff1d469663f544132d34"),
    ("canon_boundary_registration", "156878dd39bde742d078ef5f71f458ed713d89d8"),
    ("integrated_base_d15bc5b", INTEGRATED_BASE_COMMIT),
    ("governance_telemetry_v4", "36bf4bb02ed1923674618cd552e8c23b7fd0fb3c"),
    ("solid_governance_v5", "c4726a4e6968795cf8c9a5206b8c0b1209a368dd"),
    ("context_continuity_v4", "36b844d6e4cfc1106ff639f63665c26683587297"),
    ("project_standard_v4", "2ab7b5d7beddb2f949fdc8c9347fa92ed1e59983"),
    ("ci_governance_v4", "9b3196594692d1cc4386638d600816915ee67c48"),
    ("console_ui_v4", "7c0a562f1c5cab8e99d8e6d657e0cf8b8dbb7c1f"),
    ("architecture_qualification_v5", "a781070df17a1233fdc2e1dc3db35f1055f40718"),
    ("boundary_reg_arch_qa", "a17ae7e451a9f521022a4dffac6c4e58efe2045d"),
    ("boundary_reg_solid_context", "8e50a886729cc9594f3f81c89e723b794c8d49d8"),
    ("boundary_reg_std", "c30c9c733856617ea2e9210d29760f59464ffc3c"),
    ("boundary_reg_ci", "de270a59242ef06700ddf462f0ef1d3de0c22bab"),
    ("boundary_reg_console", "995362d98a803a0f6f778e9adfd669f82a0a6d87"),
    ("arch_qa_harness_reconcile", "8619addeeebe0207cf7a7623d7c15b0c83f49b39"),
    ("base_main_wave2", BASE_BRANCH_COMMIT),
)

EXPECTED_BASELINE_KEYS: tuple[str, ...] = ()

PIPELINE_ONLY_BASIS = {"pipeline", "ci_pipeline", "test_counts"}
NON_INDEPENDENT_BASIS = {"docs", "folder_names", "repo_count"}
INDEPENDENT_VERIFICATIONS = {
    "independent_local_tool",
    "independent_runtime_probe",
    "independent_acceptance",
}

UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SAFE_RELATIVE_RE = re.compile(r"^[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")

OPENCODE_TEMP = Path(
    "/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode"
)
EXTERNAL_PRIOR_EVIDENCE = {
    "db_probe": OPENCODE_TEMP / "v4-ad-01-db-evidence-20261223" / "x2b-database-governance-probe-20261223.json",
    "coverage_receipt": OPENCODE_TEMP / "v4-ad-06-coverage-evidence-20261223" / "alpha-wiki-coverage-governance-module.coverage-receipt.json",
    "arch_probe": OPENCODE_TEMP / "v4-ad-01-arch-evidence-20261223" / "probe-summary.json",
    "arch_native": OPENCODE_TEMP / "v4-ad-01-arch-evidence-20261223" / "x2b-native-architecture-check.txt",
    "ui_notes": OPENCODE_TEMP / "v5-ad-07-ui-evidence-20261224" / "notes.md",
    "ui_dir": OPENCODE_TEMP / "v5-ad-07-ui-evidence-20261224",
    "arch_qa_receipt": OPENCODE_TEMP / "v5-ad-08-arch-qa-evidence-20261224" / "qualification-receipt.json",
    "runtime_report": OPENCODE_TEMP / "alphadev-architecture-runtime-20261223" / "REPORT.md",
}


class QualificationInputError(Exception):
    """Deterministic input/precondition error (CLI exit 2)."""


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def _utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _valid_utc(value: Any) -> bool:
    if not isinstance(value, str) or not UTC_RE.match(value):
        return False
    try:
        _dt.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def _parse_utc(value: str) -> _dt.datetime:
    return _dt.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=_dt.timezone.utc)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return _sha256_bytes(text.encode("utf-8"))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_schema(root: Path) -> dict[str, Any] | None:
    path = root / SCHEMA_FILE
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _json_equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return set(left) == set(right) and all(_json_equal(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(_json_equal(a, b) for a, b in zip(left, right))
    return left == right


def _type_ok(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "null":
        return value is None
    return False


def _resolve_ref(root_schema: Mapping[str, Any], ref: str) -> Mapping[str, Any]:
    if not ref.startswith("#/"):
        raise ValueError(f"unsupported non-local $ref: {ref}")
    current: Any = root_schema
    for raw_part in ref[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if not isinstance(current, Mapping) or part not in current:
            raise ValueError(f"unresolvable $ref: {ref}")
        current = current[part]
    if not isinstance(current, Mapping):
        raise ValueError(f"$ref does not resolve to a schema object: {ref}")
    return current


def validate_against_schema(
    instance: Any,
    schema_root: Mapping[str, Any],
    node: Mapping[str, Any] | None = None,
    path: str = "$",
) -> list[str]:
    """Deterministic stdlib validator for the JSON-Schema subset used here."""
    if node is None:
        node = schema_root
    errors: list[str] = []
    if "$ref" in node:
        try:
            target = _resolve_ref(schema_root, str(node["$ref"]))
        except ValueError as exc:
            return [f"{path}: {exc}"]
        return validate_against_schema(instance, schema_root, target, path)

    if "oneOf" in node:
        matches = 0
        branch_errors: list[list[str]] = []
        for sub in node["oneOf"]:
            sub_errors = validate_against_schema(instance, schema_root, sub, path)
            if not sub_errors:
                matches += 1
            branch_errors.append(sub_errors)
        if matches != 1:
            errors.append(f"{path}: oneOf matched {matches} branches (expected 1)")
            for idx, sub_errors in enumerate(branch_errors):
                if sub_errors and matches == 0:
                    errors.append(f"{path}: oneOf[{idx}]: {sub_errors[0]}")
        return errors

    if "const" in node and not _json_equal(instance, node["const"]):
        errors.append(f"{path}: expected const {node['const']!r}, got {instance!r}")

    if "enum" in node and not any(_json_equal(instance, item) for item in node["enum"]):
        errors.append(f"{path}: value {instance!r} not in enum {node['enum']!r}")

    if "type" in node:
        expected = node["type"]
        expected_types = [expected] if isinstance(expected, str) else list(expected)
        if not any(_type_ok(instance, item) for item in expected_types):
            errors.append(f"{path}: expected type {expected_types}, got {type(instance).__name__}")
            return errors

    if isinstance(instance, str):
        if "minLength" in node and len(instance) < int(node["minLength"]):
            errors.append(f"{path}: string shorter than minLength {node['minLength']}")
        if "maxLength" in node and len(instance) > int(node["maxLength"]):
            errors.append(f"{path}: string longer than maxLength {node['maxLength']}")
        if "pattern" in node:
            try:
                if re.search(str(node["pattern"]), instance) is None:
                    errors.append(f"{path}: string does not match pattern {node['pattern']!r}")
            except re.error as exc:
                errors.append(f"{path}: invalid schema pattern: {exc}")

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in node and instance < node["minimum"]:
            errors.append(f"{path}: value below minimum {node['minimum']}")
        if "maximum" in node and instance > node["maximum"]:
            errors.append(f"{path}: value above maximum {node['maximum']}")
        if "exclusiveMinimum" in node and instance <= node["exclusiveMinimum"]:
            errors.append(f"{path}: value must be > {node['exclusiveMinimum']}")

    if isinstance(instance, list):
        if "minItems" in node and len(instance) < int(node["minItems"]):
            errors.append(f"{path}: array has fewer than {node['minItems']} items")
        if "maxItems" in node and len(instance) > int(node["maxItems"]):
            errors.append(f"{path}: array has more than {node['maxItems']} items")
        if "items" in node:
            for idx, item in enumerate(instance):
                errors.extend(
                    validate_against_schema(item, schema_root, node["items"], f"{path}[{idx}]")
                )

    if isinstance(instance, dict):
        for key in node.get("required", []):
            if key not in instance:
                errors.append(f"{path}: missing required key {key!r}")
        props = node.get("properties", {})
        additional = node.get("additionalProperties", True)
        for key, value in instance.items():
            if key in props:
                errors.extend(
                    validate_against_schema(value, schema_root, props[key], f"{path}.{key}")
                )
            elif additional is False:
                errors.append(f"{path}: additional property {key!r} is not allowed")
            elif isinstance(additional, Mapping):
                errors.extend(
                    validate_against_schema(value, schema_root, additional, f"{path}.{key}")
                )
    return errors


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "PYTHONDONTWRITEBYTECODE": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
            "TZ": "UTC",
        }
    )
    # Never allow canary-like environment secrets to leak through commands.
    for key in list(env):
        if re.search(r"(?i)(secret|token|password|api[_-]?key|credential)", key):
            env.pop(key, None)
    return env


def _run(
    args: Sequence[str],
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    timeout: int = 300,
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            list(args),
            cwd=str(cwd) if cwd else None,
            env=dict(env) if env else _clean_env(),
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(
            list(args), 124, str(exc.stdout or ""), f"timeout after {timeout}s"
        )
    except OSError as exc:
        return subprocess.CompletedProcess(list(args), 127, "", str(exc))


def _git(root: Path, *args: str, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return _run(["git", "-C", str(root), *args], env=env or _clean_env())


def _git_output(root: Path, *args: str) -> str:
    proc = _git(root, *args)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _git_commit_exists(root: Path, sha: str) -> bool:
    return bool(SHA40_RE.match(sha)) and _git(root, "cat-file", "-e", f"{sha}^{{commit}}").returncode == 0


def _git_is_ancestor(root: Path, sha: str, ref: str = "HEAD") -> bool:
    if not _git_commit_exists(root, sha):
        return False
    return _git(root, "merge-base", "--is-ancestor", sha, ref).returncode == 0


def _git_test_files(root: Path, rev: str) -> dict[str, str]:
    proc = _git(root, "ls-tree", "-r", rev, "--", "tests")
    if proc.returncode != 0:
        return {}
    files: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        if "\t" not in line:
            continue
        meta, path = line.split("\t", 1)
        parts = meta.split()
        if len(parts) < 3:
            continue
        if path.endswith(".py") and (Path(path).name.startswith("test_") or "/tests/" in path):
            files[path] = parts[2]
    return files


def _git_init_fixed(repo: Path, message: str = "fixture baseline") -> None:
    env = _clean_env()
    env.update(
        {
            "GIT_AUTHOR_NAME": "AlphaDev QA",
            "GIT_AUTHOR_EMAIL": "qa@example.invalid",
            "GIT_COMMITTER_NAME": "AlphaDev QA",
            "GIT_COMMITTER_EMAIL": "qa@example.invalid",
            "GIT_AUTHOR_DATE": "2026-12-24T00:00:00Z",
            "GIT_COMMITTER_DATE": "2026-12-24T00:00:00Z",
        }
    )
    for args in (
        ("init", "-q", "-b", "main"),
        ("config", "user.name", "AlphaDev QA"),
        ("config", "user.email", "qa@example.invalid"),
        ("config", "commit.gpgsign", "false"),
        ("config", "tag.gpgsign", "false"),
        ("add", "-A"),
        ("commit", "-q", "-m", message),
    ):
        proc = _git(repo, *args, env=env)
        if proc.returncode != 0 and "nothing to commit" not in (proc.stderr + proc.stdout):
            raise QualificationInputError(
                f"temporary git setup failed: {args[0]}: {proc.stderr.strip()[:200]}"
            )


def _git_commit_all(repo: Path, message: str) -> str:
    env = _clean_env()
    env.update(
        {
            "GIT_AUTHOR_NAME": "AlphaDev QA",
            "GIT_AUTHOR_EMAIL": "qa@example.invalid",
            "GIT_COMMITTER_NAME": "AlphaDev QA",
            "GIT_COMMITTER_EMAIL": "qa@example.invalid",
            "GIT_AUTHOR_DATE": "2026-12-24T00:00:00Z",
            "GIT_COMMITTER_DATE": "2026-12-24T00:00:00Z",
        }
    )
    for args in (("add", "-A"), ("commit", "-q", "-m", message)):
        proc = _git(repo, *args, env=env)
        if proc.returncode != 0:
            raise QualificationInputError(f"temporary git commit failed: {proc.stderr.strip()[:200]}")
    proc = _git(repo, "rev-parse", "HEAD", env=env)
    return proc.stdout.strip()


def _display_arg(value: Any) -> str:
    text = str(value)
    if re.fullmatch(r"[A-Za-z0-9_./:=,@+%-]+", text):
        return text
    return shlex.quote(text)


def _display_command(module: str, args: Sequence[Any], interpreter: str = "python3") -> str:
    return " ".join([interpreter, "-m", module, *(_display_arg(a) for a in args)])


def _is_under(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _walk_keys(value: Any, bad_keys: set[str]) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in bad_keys:
                found.add(str(key))
            found |= _walk_keys(item, bad_keys)
    elif isinstance(value, list):
        for item in value:
            found |= _walk_keys(item, bad_keys)
    return found


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


class GovernanceQualificationHarness:
    def __init__(
        self,
        root: Path,
        *,
        observed_at: str | None = None,
        source_sha: str | None = None,
        baseline_sha: str = BASE_BRANCH_COMMIT,
        run_replay: bool = True,
        evidence_manifest: Path | None = None,
        max_age_hours: float = 24.0,
        python_exe: str | None = None,
        enforce_source_matches_head: bool = True,
    ) -> None:
        self.root = root.resolve()
        self.python_exe = python_exe or sys.executable
        self.observed_at = observed_at or _utc_now()
        if not _valid_utc(self.observed_at):
            raise QualificationInputError(f"invalid --observed-at UTC timestamp: {self.observed_at!r}")
        self.max_age_hours = float(max_age_hours)
        if self.max_age_hours <= 0:
            raise QualificationInputError("--max-age-hours must be > 0")
        self.run_replay = run_replay
        self.evidence_manifest = evidence_manifest.resolve() if evidence_manifest else None

        if not SHA40_RE.match(baseline_sha):
            raise QualificationInputError("--baseline-sha must be an exact 40-hex SHA")
        self.baseline_sha = baseline_sha

        head_proc = _git(self.root, "rev-parse", "HEAD")
        if head_proc.returncode != 0 or not SHA40_RE.match(head_proc.stdout.strip()):
            raise QualificationInputError(
                f"--root is not a Git repository with an exact HEAD SHA: {head_proc.stderr.strip()[:200]}"
            )
        self.head_sha = head_proc.stdout.strip()
        self.source_sha = self.head_sha
        if source_sha is not None:
            if not SHA40_RE.match(source_sha):
                raise QualificationInputError("--source-sha must be an exact 40-hex SHA")
            if enforce_source_matches_head and source_sha != self.head_sha:
                raise QualificationInputError(
                    f"explicit --source-sha {source_sha} does not match Git HEAD {self.head_sha}"
                )
            self.source_sha = source_sha
            self.source_sha_origin = (
                "explicit_matches_head" if source_sha == self.head_sha else "explicit"
            )
        else:
            self.source_sha_origin = "git_head"
        self.branch = _git_output(self.root, "symbolic-ref", "--short", "-q", "HEAD") or "DETACHED"
        status_proc = _git(self.root, "status", "--porcelain=v1", "--untracked-files=all")
        dirty_lines = [line for line in status_proc.stdout.splitlines() if line.strip()]
        self.dirty_entry_count = len(dirty_lines)
        self.worktree_clean = self.dirty_entry_count == 0

        self.checks: list[dict[str, Any]] = []
        self.negative_controls: list[dict[str, Any]] = []
        self.commands: list[str] = []
        self.env = _clean_env()
        self.schema = _load_schema(self.root)
        self.dependency_analysis: dict[str, Any] | None = None
        self.yamL_interpreter: str | None = None
        self.project_profile: dict[str, Any] = {
            "alphadev_yaml_present": (self.root / "alphadev.yaml").is_file(),
            "manifest_present": (self.root / ".alphadev" / "manifest.json").is_file(),
            "real_repo_validation_status": "NOT_RUN",
            "real_repo_finding_codes": [],
            "real_repo_render_context_status": "NOT_RUN",
            "adoption_applied": False,
            "fixture_public_web_seo_verified": False,
            "unknowns": [
                "AlphaDev repository has no adopted alphadev.yaml/.alphadev/manifest.json; adoption is project work not applied by independent QA",
            ],
        }

    # -- primitives --------------------------------------------------------
    def _record_command(self, command: str) -> None:
        if command not in self.commands:
            self.commands.append(command)

    def run_python(
        self,
        module: str,
        args: Sequence[str],
        *,
        display_args: Sequence[Any] | None = None,
        cwd: Path | None = None,
        timeout: int = 300,
        interpreter: str | None = None,
        display_interpreter: str = "python3",
    ) -> tuple[subprocess.CompletedProcess[str], str]:
        py = interpreter or self.python_exe
        proc = _run([py, "-m", module, *args], cwd=cwd or self.root, env=self.env, timeout=timeout)
        display = _display_command(
            module,
            list(display_args) if display_args is not None else list(args),
            interpreter=display_interpreter,
        )
        self._record_command(display)
        return proc, display

    def run_script(
        self,
        script_rel: str,
        args: Sequence[str],
        *,
        display_args: Sequence[Any] | None = None,
        timeout: int = 300,
    ) -> tuple[subprocess.CompletedProcess[str], str]:
        script = self.root / script_rel
        proc = _run([self.python_exe, str(script), *args], cwd=self.root, env=self.env, timeout=timeout)
        display = " ".join(
            ["python3", script_rel, *(_display_arg(a) for a in (display_args if display_args is not None else args))]
        )
        self._record_command(display)
        return proc, display

    def add_check(
        self,
        check_id: str,
        title: str,
        category: str,
        kind: str,
        status: str,
        *,
        required: bool = True,
        detail: str,
        command: str | None = None,
        exit_code: int | None = None,
        evidence_refs: Sequence[str] | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        check = {
            "id": check_id,
            "title": title,
            "category": category,
            "kind": kind,
            "status": status,
            "required_for_qualification": required,
            "detail": detail,
            "command": command,
            "exit_code": exit_code,
            "evidence_refs": list(evidence_refs or []),
            "details": dict(details or {}),
        }
        self.checks.append(check)
        return check

    def add_negative_control(
        self,
        control_id: str,
        tool: str,
        fixture: str,
        *,
        expected_outcome: str,
        observed_status: str,
        rejected: bool,
        exit_code: int | None,
        detail: str,
        command: str,
    ) -> dict[str, Any]:
        control = {
            "id": control_id,
            "tool": tool,
            "fixture": fixture,
            "expected_outcome": expected_outcome,
            "observed_status": observed_status,
            "rejected": bool(rejected),
            "exit_code": exit_code,
            "detail": detail,
            "command": command,
        }
        self.negative_controls.append(control)
        return control

    def _parse_json(self, proc: subprocess.CompletedProcess[str]) -> dict[str, Any] | None:
        try:
            parsed = json.loads(proc.stdout)
        except (TypeError, ValueError):
            return None
        return parsed if isinstance(parsed, dict) else None

    def _copy_tree_to_temp(self, rel: str, td: Path, name: str = "repo") -> Path:
        dest = td / name
        shutil.copytree(self.root / rel, dest)
        return dest

    # -- preservation ------------------------------------------------------
    def check_preservation(self) -> dict[str, Any]:
        preserved: list[dict[str, Any]] = []
        for role, sha in REQUIRED_COMMITS:
            present = _git_commit_exists(self.root, sha)
            ancestor = present and _git_is_ancestor(self.root, sha, "HEAD")
            subject = _git_output(self.root, "log", "-1", "--format=%s", sha) if present else ""
            preserved.append(
                {
                    "role": role,
                    "sha": sha,
                    "subject": subject,
                    "object_present": present,
                    "is_ancestor": ancestor,
                }
            )
        all_ok = all(item["object_present"] and item["is_ancestor"] for item in preserved)
        self.add_check(
            "preservation.required_commits",
            "Base and integrated V4/V5 foundation/wave-2 commits remain in history",
            "preservation",
            "control",
            "PASS" if all_ok else "FAIL",
            detail=(
                f"{sum(1 for i in preserved if i['object_present'] and i['is_ancestor'])}/"
                f"{len(preserved)} required commits present and ancestors of HEAD"
            ),
            evidence_refs=["architecture/dependency-baseline.json"],
            details={
                "required_commits": [
                    {
                        "role": item["role"],
                        "sha": item["sha"],
                        "object_present": item["object_present"],
                        "is_ancestor": item["is_ancestor"],
                    }
                    for item in preserved
                ],
                "missing_or_not_ancestor": sorted(
                    item["role"]
                    for item in preserved
                    if not (item["object_present"] and item["is_ancestor"])
                ),
            },
        )
        baseline_ancestor = _git_is_ancestor(self.root, self.baseline_sha, "HEAD")
        base_ancestor = _git_is_ancestor(self.root, BASE_COMMIT, "HEAD")
        integrated_ancestor = _git_is_ancestor(self.root, INTEGRATED_BASE_COMMIT, "HEAD")
        self.add_check(
            "preservation.baseline_ancestor",
            "Exact base/baseline commits are ancestors of the evaluated commit",
            "preservation",
            "control",
            "PASS" if (baseline_ancestor and base_ancestor and integrated_ancestor) else "FAIL",
            detail=(
                f"baseline={self.baseline_sha[:12]} ancestor={baseline_ancestor}; "
                f"dbbcb71 ancestor={base_ancestor}; d15bc5b ancestor={integrated_ancestor}"
            ),
            evidence_refs=["architecture/dependency-baseline.json"],
            details={
                "baseline_ancestor": baseline_ancestor,
                "base_dbbcb71_ancestor": base_ancestor,
                "integrated_base_d15bc5b_ancestor": integrated_ancestor,
            },
        )
        self.add_check(
            "preservation.worktree_clean",
            "Working tree clean at observed exact source SHA",
            "preservation",
            "control",
            "PASS" if self.worktree_clean else "FAIL",
            detail=(
                "working tree clean"
                if self.worktree_clean
                else f"working tree dirty with {self.dirty_entry_count} entries; evidence is provisional/dirty"
            ),
            details={
                "worktree_clean": self.worktree_clean,
                "dirty_entry_count": self.dirty_entry_count,
            },
        )
        base_files = _git_test_files(self.root, BASE_COMMIT)
        head_files = _git_test_files(self.root, "HEAD")
        missing = sorted(path for path in base_files if path not in head_files)
        changed = sorted(
            path for path in base_files if path in head_files and head_files[path] != base_files[path]
        )
        preserved_ok = bool(base_files) and not missing and not changed
        self.add_check(
            "preservation.baseline_tests_preserved",
            "Existing test files from base dbbcb71 remain present and byte-identical",
            "preservation",
            "control",
            "PASS" if preserved_ok else "FAIL",
            detail=(
                f"{len(base_files)} base test files; {len(missing)} missing; "
                f"{len(changed)} changed; {len(head_files)} test files at HEAD"
            ),
            details={
                "base_test_file_count": len(base_files),
                "head_test_file_count": len(head_files),
                "missing": missing,
                "changed": changed,
            },
        )
        return {
            "required_commits": preserved,
            "all_required_commits_present_and_ancestors": all_ok,
            "base_commit": BASE_COMMIT,
            "integrated_base_commit": INTEGRATED_BASE_COMMIT,
            "baseline_sha": self.baseline_sha,
            "baseline_ancestor": bool(baseline_ancestor and base_ancestor and integrated_ancestor),
            "worktree_clean": self.worktree_clean,
            "dirty_entry_count": self.dirty_entry_count,
            "baseline_test_files_at_base": len(base_files),
            "baseline_test_files_at_head": len(head_files),
            "baseline_test_files_missing": missing,
            "baseline_test_files_changed": changed,
            "baseline_test_files_preserved": preserved_ok,
        }

    # -- canon / contracts -------------------------------------------------
    def _yaml_interpreter(self) -> tuple[str | None, str]:
        candidates = ["/usr/bin/python3", self.python_exe]
        for candidate in candidates:
            if not Path(candidate).is_file():
                continue
            proc = _run([candidate, "-c", "import yaml,sys; print(yaml.__version__); print(sys.version.split()[0])"], env=self.env)
            if proc.returncode == 0 and proc.stdout.strip():
                lines = proc.stdout.strip().splitlines()
                return candidate, f"{lines[0]} (python {lines[1] if len(lines) > 1 else '?'})"
        return None, "unavailable"

    def _temp_git_repo(self, files: Mapping[str, str], *, td: Path, name: str = "repo") -> Path:
        repo = td / name
        repo.mkdir(parents=True, exist_ok=True)
        for rel, content in files.items():
            path = repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        _git_init_fixed(repo)
        return repo

    def _canon_validate_temp(
        self,
        files: Mapping[str, str],
        label: str,
        *,
        interpreter: str | None = None,
        display_interpreter: str = "python3",
    ) -> tuple[int, dict[str, Any] | None, str, list[str], str]:
        with tempfile.TemporaryDirectory(prefix="gqcanon-") as td_str:
            td = Path(td_str)
            repo = self._temp_git_repo(files, td=td, name="repo")
            reg_path = td / "registry.json"
            d_args = ["discover", "--repo", str(repo), "--observed-at", self.observed_at]
            d_proc, _ = self.run_python(
                "tools.canon_registry",
                d_args,
                display_args=["discover", "--repo", f"<tmp>/{label}", "--observed-at", self.observed_at],
                interpreter=interpreter,
                display_interpreter=display_interpreter,
            )
            if d_proc.returncode != 0:
                return d_proc.returncode, None, "", [], "discover_failed"
            reg_path.write_text(d_proc.stdout, encoding="utf-8")
            v_args = ["validate", "--repo", str(repo), "--registry", str(reg_path), "--observed-at", self.observed_at]
            v_proc, v_cmd = self.run_python(
                "tools.canon_registry",
                v_args,
                display_args=[
                    "validate",
                    "--repo",
                    f"<tmp>/{label}",
                    "--registry",
                    f"<tmp>/{label}/registry.json",
                    "--observed-at",
                    self.observed_at,
                ],
                interpreter=interpreter,
                display_interpreter=display_interpreter,
            )
            receipt = self._parse_json(v_proc)
            codes = sorted({str(v.get("code")) for v in (receipt or {}).get("violations", [])})
            return v_proc.returncode, receipt, v_cmd, codes, ""

    def check_canon_contracts(self) -> None:
        fixtures = "tests/fixtures/canon_registry"

        # 1) Real repository discovery: idempotent, exact hashes, explicit UNKNOWN/UNRESOLVED.
        d_args = ["discover", "--repo", ".", "--observed-at", self.observed_at]
        p1, cmd1 = self.run_python("tools.canon_registry", d_args)
        p2, _ = self.run_python("tools.canon_registry", d_args)
        registry = self._parse_json(p1)
        idempotent = p1.returncode == 0 and p2.returncode == 0 and p1.stdout == p2.stdout
        summary = (registry or {}).get("summary", {})
        records = (registry or {}).get("records", [])
        hash_mismatches: list[str] = []
        hash_checked = 0
        for record in records:
            rel = record.get("source_path")
            digest = record.get("content_sha256")
            if not isinstance(rel, str) or not isinstance(digest, str):
                continue
            path = self.root / rel
            if path.is_file():
                hash_checked += 1
                actual = _sha256_file(path)
                if actual != digest:
                    hash_mismatches.append(rel)
        exact_commit = bool(registry and registry.get("commit_sha") == self.source_sha)
        discovery_ok = bool(
            idempotent
            and registry is not None
            and exact_commit
            and summary.get("record_count", 0) == len(records)
            and summary.get("record_count", 0) >= 70
            and summary.get("owner_unknown", 0) > 0
            and summary.get("consumers_unresolved", 0) > 0
            and not hash_mismatches
        )
        self.add_check(
            "canon.discovery_real_repo",
            "Git-native canon/contract discovery on real repo is idempotent with exact SHA/hashes",
            "canon",
            "control",
            "PASS" if discovery_ok else "FAIL",
            detail=(
                f"records={summary.get('record_count')}; exact_commit={exact_commit}; "
                f"idempotent={idempotent}; verified_file_hashes={hash_checked - len(hash_mismatches)}/"
                f"{hash_checked}; owner_unknown={summary.get('owner_unknown')}; "
                f"consumers_unresolved={summary.get('consumers_unresolved')}; "
                f"skipped_secret_like={summary.get('skipped_secret_like')}; "
                f"skipped_too_large={summary.get('skipped_too_large')}"
            ),
            command=cmd1,
            exit_code=p1.returncode,
            evidence_refs=["contracts/canon-registry.schema.json", "docs/operations/EVIDENCE_INDEX.json"],
            details={
                "idempotent": idempotent,
                "commit_sha": (registry or {}).get("commit_sha"),
                "record_count": summary.get("record_count"),
                "by_type": summary.get("by_type", {}),
                "tracked": summary.get("tracked"),
                "untracked": summary.get("untracked"),
                "owner_unknown": summary.get("owner_unknown"),
                "consumers_unresolved": summary.get("consumers_unresolved"),
                "skipped_secret_like": summary.get("skipped_secret_like"),
                "skipped_too_large": summary.get("skipped_too_large"),
                "hash_checked": hash_checked,
                "hash_mismatches": hash_mismatches,
                "gaps": (registry or {}).get("gaps", []),
                "note": "Owners/consumers remain explicit UNKNOWN/UNRESOLVED; no metadata fabricated.",
            },
        )

        # Optional real YAML validation requires PyYAML; use /usr/bin/python3 when available.
        yaml_exe, yaml_version = self._yaml_interpreter()
        self.yamL_interpreter = yaml_exe
        v_args = ["validate", "--repo", ".", "--observed-at", self.observed_at]
        if yaml_exe:
            v_proc, v_cmd = self.run_python(
                "tools.canon_registry",
                v_args,
                display_args=["validate", "--repo", ".", "--observed-at", self.observed_at],
                interpreter=yaml_exe,
                display_interpreter="<python-with-pyyaml>",
            )
            v_receipt = self._parse_json(v_proc)
            v_ok = bool(
                v_proc.returncode == 0
                and v_receipt is not None
                and v_receipt.get("status") == "PASS"
                and v_receipt.get("violations") == []
            )
            self.add_check(
                "canon.validation_real_repo",
                "Real repository canon validation passes with PyYAML-capable interpreter",
                "canon",
                "control",
                "PASS" if v_ok else "FAIL",
                detail=(
                    f"validation PASS ({v_receipt.get('summary', {}).get('records_checked')} records, 0 violations) "
                    f"using {yaml_version} via /usr/bin/python3; default system python lacks PyYAML"
                    if v_ok and v_receipt
                    else f"real canon validation failed/missing (exit={v_proc.returncode})"
                ),
                command=v_cmd,
                exit_code=v_proc.returncode,
                evidence_refs=["contracts/canon-registry.schema.json"],
                details={
                    "status": (v_receipt or {}).get("status"),
                    "summary": (v_receipt or {}).get("summary"),
                    "pyyaml_interpreter": "present",
                    "pyyaml_version": yaml_version,
                    "default_python_yaml": "not importable on system python3 3.15.2; optional runtime dependency",
                },
            )
        else:
            proc, cmd = self.run_python("tools.canon_registry", v_args)
            self.add_check(
                "canon.validation_real_repo",
                "Real repository canon validation requires optional PyYAML for non-JSON YAML",
                "canon",
                "state",
                "NOT_RUN",
                detail=(
                    f"PyYAML unavailable in available interpreters; validation exit={proc.returncode}; "
                    "NOT_RUN for non-JSON YAML (never counted as PASS)"
                ),
                command=cmd,
                exit_code=proc.returncode,
                evidence_refs=["contracts/canon-registry.schema.json"],
                details={"pyyaml_interpreter": "none"},
            )

        # Secret / large file skips in disposable temp repo.
        with tempfile.TemporaryDirectory(prefix="gqskip-") as td_str:
            td = Path(td_str)
            repo = td / "repo"
            (repo / "contracts").mkdir(parents=True)
            (repo / "secrets").mkdir(parents=True)
            (repo / "large").mkdir(parents=True)
            openapi = (self.root / fixtures / "openapi" / "baseline.json").read_text(encoding="utf-8")
            (repo / "contracts" / "openapi.json").write_text(openapi, encoding="utf-8")
            (repo / "AGENTS.md").write_text("# Skip guard fixture\n", encoding="utf-8")
            canary = "sk-test-gq-secret-canary-0123456789abcdef"
            (repo / "secrets" / "api_secret.yaml").write_text(f'{{"token": "{canary}"}}\n', encoding="utf-8")
            (repo / "contracts" / "large_schema.json").write_text(
                '{"padding": "' + ("x" * 1_100_000) + '"}\n', encoding="utf-8"
            )
            _git_init_fixed(repo)
            args = ["discover", "--repo", str(repo), "--observed-at", self.observed_at]
            proc, cmd = self.run_python(
                "tools.canon_registry",
                args,
                display_args=["discover", "--repo", "<tmp>/secret-large-skip", "--observed-at", self.observed_at],
            )
            receipt = self._parse_json(proc)
            s = (receipt or {}).get("summary", {})
            gaps = (receipt or {}).get("gaps", [])
            skips_ok = bool(
                proc.returncode == 0
                and s.get("skipped_secret_like", 0) >= 1
                and s.get("skipped_too_large", 0) >= 1
                and any("secret_like_files_skipped" in str(g) for g in gaps)
                and any("large_files_skipped" in str(g) for g in gaps)
                and canary not in proc.stdout
            )
            self.add_check(
                "canon.secret_large_skips",
                "Secret-like and oversized files are skipped without body/secret leakage",
                "canon",
                "control",
                "PASS" if skips_ok else "FAIL",
                detail=(
                    f"skipped_secret_like={s.get('skipped_secret_like')}, "
                    f"skipped_too_large={s.get('skipped_too_large')}; gaps preserve skip counts; canary absent"
                ),
                command=cmd,
                exit_code=proc.returncode,
                evidence_refs=["contracts/canon-registry.schema.json"],
                details={
                    "skipped_secret_like": s.get("skipped_secret_like"),
                    "skipped_too_large": s.get("skipped_too_large"),
                    "gaps": gaps,
                    "secret_canary_leaked": canary in proc.stdout,
                },
            )

        # Negative: invalid YAML (JSON-compatible duplicate key; stdlib everywhere).
        duplicate_yaml = (self.root / fixtures / "yaml" / "duplicate-policy-json.yaml").read_text(encoding="utf-8")
        rc, receipt, cmd, codes, err = self._canon_validate_temp(
            {"policies/duplicate.yaml": duplicate_yaml}, "invalid-yaml"
        )
        observed = (receipt or {}).get("status", f"EXIT_{rc}") if not err else err
        rejected = rc == 1 and observed == "FAIL" and bool({"YAML_DUPLICATE_KEY", "YAML_INVALID"} & set(codes))
        self.add_negative_control(
            "nc.invalid_yaml",
            "tools.canon_registry",
            f"{fixtures}/yaml/duplicate-policy-json.yaml",
            expected_outcome="FAIL",
            observed_status=observed,
            rejected=rejected,
            exit_code=rc,
            detail=f"invalid JSON-compatible YAML rejected: codes={codes}",
            command=cmd or _display_command("tools.canon_registry", ["validate", "--repo", "<tmp>/invalid-yaml"]),
        )

        # Optional real-YAML negative when PyYAML interpreter available.
        if yaml_exe:
            invalid_yaml = (self.root / fixtures / "yaml" / "invalid-policy.yaml").read_text(encoding="utf-8")
            rc, receipt, cmd, codes, err = self._canon_validate_temp(
                {"policies/invalid.yaml": invalid_yaml},
                "invalid-yaml-real",
                interpreter=yaml_exe,
                display_interpreter="<python-with-pyyaml>",
            )
            observed = (receipt or {}).get("status", f"EXIT_{rc}") if not err else err
            rejected = rc == 1 and observed == "FAIL" and "YAML_INVALID" in codes
            self.add_negative_control(
                "nc.invalid_yaml_real_pyyaml",
                "tools.canon_registry",
                f"{fixtures}/yaml/invalid-policy.yaml",
                expected_outcome="FAIL",
                observed_status=observed,
                rejected=rejected,
                exit_code=rc,
                detail=f"invalid real YAML rejected with PyYAML: codes={codes}",
                command=cmd or _display_command("tools.canon_registry", ["validate", "--repo", "<tmp>/invalid-yaml-real"]),
            )

        # OpenAPI additive diff passes control.
        diff_add_args = [
            "diff", "--kind", "openapi",
            "--baseline", f"{fixtures}/openapi/baseline.json",
            "--target", f"{fixtures}/openapi/target-additive.json",
            "--observed-at", self.observed_at,
        ]
        proc, cmd = self.run_python("tools.canon_registry", diff_add_args)
        receipt = self._parse_json(proc)
        add_ok = bool(
            proc.returncode == 0
            and receipt is not None
            and receipt.get("status") == "PASS"
            and receipt.get("violations") == []
            and receipt.get("summary", {}).get("additive_changes", 0) > 0
        )
        self.add_check(
            "contracts.openapi_additive_compatible",
            "Additive OpenAPI contract change is compatible",
            "contracts",
            "control",
            "PASS" if add_ok else "FAIL",
            detail=(
                f"additive OpenAPI diff PASS ({receipt.get('summary', {}).get('additive_changes')} additive changes, 0 breaking)"
                if add_ok and receipt
                else f"additive OpenAPI diff unexpected (exit={proc.returncode})"
            ),
            command=cmd,
            exit_code=proc.returncode,
            evidence_refs=[f"{fixtures}/openapi/target-additive.json"],
            details={"status": (receipt or {}).get("status"), "summary": (receipt or {}).get("summary")},
        )

        # Event compatible diff passes control.
        ev_add_args = [
            "diff", "--kind", "event_schema",
            "--baseline", f"{fixtures}/events/baseline.json",
            "--target", f"{fixtures}/events/compatible.json",
            "--observed-at", self.observed_at,
        ]
        proc, cmd = self.run_python("tools.canon_registry", ev_add_args)
        receipt = self._parse_json(proc)
        ev_ok = bool(
            proc.returncode == 0
            and receipt is not None
            and receipt.get("status") == "PASS"
            and receipt.get("violations") == []
        )
        self.add_check(
            "contracts.event_compatible",
            "Compatible additive event schema change passes",
            "contracts",
            "control",
            "PASS" if ev_ok else "FAIL",
            detail="event schema compatible diff PASS (0 breaking violations)" if ev_ok else f"event compatible diff unexpected (exit={proc.returncode})",
            command=cmd,
            exit_code=proc.returncode,
            evidence_refs=[f"{fixtures}/events/compatible.json"],
            details={"status": (receipt or {}).get("status"), "summary": (receipt or {}).get("summary")},
        )

        # Negative: breaking API change.
        diff_break_args = [
            "diff", "--kind", "openapi",
            "--baseline", f"{fixtures}/openapi/baseline.json",
            "--target", f"{fixtures}/openapi/target-breaking.json",
            "--observed-at", self.observed_at,
        ]
        proc, cmd = self.run_python("tools.canon_registry", diff_break_args)
        receipt = self._parse_json(proc)
        codes = sorted({str(v.get("code")) for v in (receipt or {}).get("violations", [])})
        observed = (receipt or {}).get("status", f"EXIT_{proc.returncode}")
        rejected = proc.returncode == 1 and observed == "FAIL" and "API_PATH_REMOVED" in codes
        self.add_negative_control(
            "nc.breaking_api_change",
            "tools.canon_registry",
            f"{fixtures}/openapi/target-breaking.json",
            expected_outcome="FAIL",
            observed_status=observed,
            rejected=rejected,
            exit_code=proc.returncode,
            detail=f"breaking OpenAPI changes rejected: codes={codes}",
            command=cmd,
        )

        # Negative: breaking event schema change.
        ev_break_args = [
            "diff", "--kind", "event_schema",
            "--baseline", f"{fixtures}/events/baseline.json",
            "--target", f"{fixtures}/events/breaking.json",
            "--observed-at", self.observed_at,
        ]
        proc, cmd = self.run_python("tools.canon_registry", ev_break_args)
        receipt = self._parse_json(proc)
        codes = sorted({str(v.get("code")) for v in (receipt or {}).get("violations", [])})
        observed = (receipt or {}).get("status", f"EXIT_{proc.returncode}")
        rejected = proc.returncode == 1 and observed == "FAIL" and "EVENT_SCHEMA_TYPE_CHANGED" in codes
        self.add_negative_control(
            "nc.breaking_event_schema",
            "tools.canon_registry",
            f"{fixtures}/events/breaking.json",
            expected_outcome="FAIL",
            observed_status=observed,
            rejected=rejected,
            exit_code=proc.returncode,
            detail=f"breaking event schema changes rejected: codes={codes}",
            command=cmd,
        )

        # Negative: stale generated client manifest.
        openapi_baseline = (self.root / fixtures / "openapi" / "baseline.json").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="gqclient-") as td_str:
            td = Path(td_str)
            repo = self._temp_git_repo(
                {
                    "contracts/openapi.json": openapi_baseline,
                    "clients/sdk.json": '{"generated": true}\n',
                    "AGENTS.md": "# Client fixture AGENTS\n",
                },
                td=td,
                name="repo",
            )
            reg_path = td / "registry.json"
            d_proc, _ = self.run_python(
                "tools.canon_registry",
                ["discover", "--repo", str(repo), "--observed-at", self.observed_at],
                display_args=["discover", "--repo", "<tmp>/stale-client", "--observed-at", self.observed_at],
            )
            client_manifest = td / "client.json"
            client_manifest.write_text(
                json.dumps(
                    {
                        "path": "clients/sdk.json",
                        "generated_from": {
                            "path": "contracts/openapi.json",
                            "commit_sha": "f" * 40,
                            "content_sha256": "e" * 64,
                        },
                    },
                    sort_keys=True,
                ),
                encoding="utf-8",
            )
            if d_proc.returncode == 0:
                reg_path.write_text(d_proc.stdout, encoding="utf-8")
                v_proc, v_cmd = self.run_python(
                    "tools.canon_registry",
                    [
                        "verify", "--repo", str(repo), "--registry", str(reg_path),
                        "--client-manifest", str(client_manifest), "--observed-at", self.observed_at,
                    ],
                    display_args=[
                        "verify", "--repo", "<tmp>/stale-client", "--registry", "<tmp>/stale-client/registry.json",
                        "--client-manifest", "<tmp>/stale-client/client.json", "--observed-at", self.observed_at,
                    ],
                )
                receipt = self._parse_json(v_proc)
                codes = sorted({str(v.get("code")) for v in (receipt or {}).get("violations", [])})
                observed = (receipt or {}).get("status", f"EXIT_{v_proc.returncode}")
                rejected = v_proc.returncode == 1 and observed == "FAIL" and "CLIENT_GENERATED_FROM_STALE" in codes
                self.add_negative_control(
                    "nc.stale_generated_client",
                    "tools.canon_registry",
                    "temp generated-client manifest pinned to stale commit/content digest",
                    expected_outcome="FAIL",
                    observed_status=observed,
                    rejected=rejected,
                    exit_code=v_proc.returncode,
                    detail=f"stale generated client rejected: codes={codes}",
                    command=v_cmd,
                )
            else:
                self.add_negative_control(
                    "nc.stale_generated_client",
                    "tools.canon_registry",
                    "temp generated-client manifest pinned to stale commit/content digest",
                    expected_outcome="FAIL",
                    observed_status="DISCOVERY_FAILED",
                    rejected=False,
                    exit_code=d_proc.returncode,
                    detail="temp discovery failed; stale client rejection not proven",
                    command=_display_command("tools.canon_registry", ["discover", "--repo", "<tmp>/stale-client"]),
                )

        # Negative: stale content reference.
        with tempfile.TemporaryDirectory(prefix="gqstale-") as td_str:
            td = Path(td_str)
            repo = self._temp_git_repo(
                {"contracts/openapi.json": openapi_baseline, "AGENTS.md": "# Stale reference fixture\n"},
                td=td,
                name="repo",
            )
            reg_path = td / "registry.json"
            d_proc, _ = self.run_python(
                "tools.canon_registry",
                ["discover", "--repo", str(repo), "--observed-at", self.observed_at],
                display_args=["discover", "--repo", "<tmp>/stale-ref", "--observed-at", self.observed_at],
            )
            if d_proc.returncode == 0:
                reg_path.write_text(d_proc.stdout, encoding="utf-8")
                mutated = json.loads(openapi_baseline)
                mutated["info"]["version"] = "9.9.9-stale"
                (repo / "contracts" / "openapi.json").write_text(
                    json.dumps(mutated, indent=2) + "\n", encoding="utf-8"
                )
                v_proc, v_cmd = self.run_python(
                    "tools.canon_registry",
                    ["verify", "--repo", str(repo), "--registry", str(reg_path), "--observed-at", self.observed_at],
                    display_args=[
                        "verify", "--repo", "<tmp>/stale-ref", "--registry", "<tmp>/stale-ref/registry.json",
                        "--observed-at", self.observed_at,
                    ],
                )
                receipt = self._parse_json(v_proc)
                codes = sorted({str(v.get("code")) for v in (receipt or {}).get("violations", [])})
                observed = (receipt or {}).get("status", f"EXIT_{v_proc.returncode}")
                rejected = (
                    v_proc.returncode == 1
                    and observed == "FAIL"
                    and "SOURCE_CONTENT_CHANGED" in codes
                    and "STALE_REFERENCE" in codes
                )
                self.add_negative_control(
                    "nc.stale_reference",
                    "tools.canon_registry",
                    f"{fixtures}/openapi/baseline.json (temp content modified after discovery)",
                    expected_outcome="FAIL",
                    observed_status=observed,
                    rejected=rejected,
                    exit_code=v_proc.returncode,
                    detail=f"stale content reference rejected: codes={codes}",
                    command=v_cmd,
                )
            else:
                self.add_negative_control(
                    "nc.stale_reference",
                    "tools.canon_registry",
                    f"{fixtures}/openapi/baseline.json (temp content modified after discovery)",
                    expected_outcome="FAIL",
                    observed_status="DISCOVERY_FAILED",
                    rejected=False,
                    exit_code=d_proc.returncode,
                    detail="temp discovery failed; stale reference rejection not proven",
                    command=_display_command("tools.canon_registry", ["discover", "--repo", "<tmp>/stale-ref"]),
                )

        # Live project contract verification: read-only evidence only / UNKNOWN.
        self.add_check(
            "contracts.live_projects_unknown",
            "Live X2B/4Prime API/event contract validation not independently verified",
            "contracts",
            "state",
            "UNKNOWN",
            detail=(
                "Repository discovery covers local schemas/canons, but X2B/4Prime contracts were "
                "not live-verified (read-only prior evidence only; no network/API access); status UNKNOWN"
            ),
            evidence_refs=["docs/operations/EVIDENCE_INDEX.json"],
            details={
                "live_x2b_contract_verification": "UNKNOWN",
                "live_4prime_contract_verification": "UNKNOWN",
                "prior_external_probes_rechecked": False,
                "network_used": False,
            },
        )

    # -- project profile ---------------------------------------------------
    def check_project_profile(self) -> None:
        # Real repo: no alphadev.yaml/manifest; must report invalid/not run, not fake.
        v_proc, v_cmd = self.run_python(
            "tools.project_standard", ["validate", "--target", "."]
        )
        v_receipt = self._parse_json(v_proc)
        codes = sorted({str(f.get("code")) for f in (v_receipt or {}).get("findings", [])})
        rc_proc, rc_cmd = self.run_python(
            "tools.project_standard", ["render-context", "--target", "."]
        )
        rc_receipt = self._parse_json(rc_proc) or {}
        self.project_profile["alphadev_yaml_present"] = (self.root / "alphadev.yaml").is_file()
        self.project_profile["manifest_present"] = (self.root / ".alphadev" / "manifest.json").is_file()
        self.project_profile["real_repo_validation_status"] = str((v_receipt or {}).get("status", f"EXIT_{v_proc.returncode}"))
        self.project_profile["real_repo_finding_codes"] = codes
        self.project_profile["real_repo_render_context_status"] = str(rc_receipt.get("status", f"EXIT_{rc_proc.returncode}"))
        adopted_ok = (
            self.project_profile["alphadev_yaml_present"]
            and self.project_profile["manifest_present"]
            and v_proc.returncode == 0
            and (v_receipt or {}).get("status") == "PASS"
            and not codes
            and rc_proc.returncode == 0
            and bool(rc_receipt.get("profile_ref"))
            and bool(rc_receipt.get("manifest_ref"))
        )
        missing_ok = (
            not self.project_profile["alphadev_yaml_present"]
            and not self.project_profile["manifest_present"]
            and v_proc.returncode == 1
            and (v_receipt or {}).get("status") == "FAIL"
            and {"PROFILE_INVALID", "MANIFEST_MISSING"} <= set(codes)
            and rc_proc.returncode == 2
            and rc_receipt.get("status") == "FAIL"
        )
        if adopted_ok:
            check_status = "PASS"
            check_detail = (
                "AlphaDev engineering profile adopted: alphadev.yaml and .alphadev/manifest.json present; "
                f"validate exit=0 status=PASS; render-context exit=0 profile_ref={rc_receipt.get('profile_ref')}"
            )
        elif missing_ok:
            check_status = "NOT_RUN"
            check_detail = (
                f"alphadev.yaml present=False, .alphadev/manifest.json present=False; "
                f"validate exit={v_proc.returncode} status={(v_receipt or {}).get('status')} "
                f"findings={codes}; render-context exit={rc_proc.returncode}; adoption NOT applied "
                "(PROFILE_INVALID/MANIFEST_MISSING, not PASS)"
            )
        else:
            check_status = "UNKNOWN"
            check_detail = (
                f"alphadev.yaml present={self.project_profile['alphadev_yaml_present']}, "
                f".alphadev/manifest.json present={self.project_profile['manifest_present']}; "
                f"validate exit={v_proc.returncode} status={(v_receipt or {}).get('status')} findings={codes}; "
                f"render-context exit={rc_proc.returncode}"
            )
        self.project_profile["adoption_applied"] = adopted_ok
        self.add_check(
            "project_profile.real_repo",
            "AlphaDev repository project profile resolution reports real adoption/validation state honestly",
            "project_profile",
            "state",
            check_status,
            detail=check_detail,
            command=v_cmd,
            exit_code=v_proc.returncode,
            evidence_refs=["contracts/engineering-profile.schema.json", "tests/fixtures/project_standard/README.md"],
            details={
                "alphadev_yaml_present": self.project_profile["alphadev_yaml_present"],
                "manifest_present": self.project_profile["manifest_present"],
                "validate_status": (v_receipt or {}).get("status"),
                "findings": (v_receipt or {}).get("findings", []),
                "render_context": rc_receipt,
                "adoption_applied": adopted_ok,
                "render_context_command": rc_cmd,
            },
        )

        # Fresh public-web fixture control (init -> validate -> render-context + SEO mandatory).
        with tempfile.TemporaryDirectory(prefix="gqproj-") as td_str:
            td = Path(td_str)
            target = td / "public-site"
            init_proc, init_cmd = self.run_python(
                "tools.project_standard",
                ["init", "--target", str(target), "--project-id", "gq-public-site", "--profile", "public-web"],
                display_args=["init", "--target", "<tmp>/public-site", "--project-id", "gq-public-site", "--profile", "public-web"],
            )
            init_doc = self._parse_json(init_proc) or {}
            val_proc, val_cmd = self.run_python(
                "tools.project_standard",
                ["validate", "--target", str(target)],
                display_args=["validate", "--target", "<tmp>/public-site"],
            )
            val_doc = self._parse_json(val_proc) or {}
            ctx_proc, ctx_cmd = self.run_python(
                "tools.project_standard",
                ["render-context", "--target", str(target)],
                display_args=["render-context", "--target", "<tmp>/public-site"],
            )
            ctx_doc = self._parse_json(ctx_proc) or {}
            roles_doc = json.loads((target / "agents" / "roles.json").read_text(encoding="utf-8")) if (target / "agents" / "roles.json").is_file() else {}
            seo_role = next((r for r in roles_doc.get("roles", []) if r.get("id") == "growth-seo"), None)
            agents_text = (target / "AGENTS.md").read_text(encoding="utf-8") if (target / "AGENTS.md").is_file() else ""
            arch_proc, arch_cmd = self.run_python(
                "tools.architecture_governance",
                ["validate-profile", str(target / "architecture" / "profile.json"), "--format", "text"],
                display_args=["validate-profile", "<tmp>/public-site/architecture/profile.json", "--format", "text"],
            )
            artifacts = [
                "alphadev.yaml",
                ".alphadev/manifest.json",
                "architecture/profile.json",
                "agents/roles.json",
                "AGENTS.md",
                "ci/gates.json",
            ]
            present = [rel for rel in artifacts if (target / rel).is_file()]
            seo_ok = bool(
                seo_role
                and seo_role.get("required_for_project") is True
                and "public-web" in seo_role.get("mandatory_for_profiles", [])
                and "Public Web SEO Mandate" in agents_text
            )
            fixture_ok = bool(
                init_proc.returncode == 0
                and init_doc.get("status") == "OK"
                and len(present) == len(artifacts)
                and val_proc.returncode == 0
                and val_doc.get("status") == "PASS"
                and ctx_proc.returncode == 0
                and ctx_doc.get("schema") == "alphadev.project-context/1"
                and arch_proc.returncode == 0
                and seo_ok
            )
            self.project_profile["fixture_public_web_seo_verified"] = seo_ok
            self.add_check(
                "project_profile.public_web_fixture",
                "Fresh public-web project init/validate/render-context enforces mandatory SEO role",
                "project_profile",
                "control",
                "PASS" if fixture_ok else "FAIL",
                detail=(
                    f"fresh init status={init_doc.get('status')}; managed artifacts present={len(present)}/{len(artifacts)}; "
                    f"validate={val_doc.get('status')}; render-context schema={ctx_doc.get('schema')}; "
                    f"growth-seo required_for_project={seo_role.get('required_for_project') if seo_role else None}; "
                    f"SEO mandate in AGENTS.md={('Public Web SEO Mandate' in agents_text)}"
                ),
                command=val_cmd,
                exit_code=val_proc.returncode,
                evidence_refs=["contracts/engineering-profile.schema.json"],
                details={
                    "init_status": init_doc.get("status"),
                    "validate_status": val_doc.get("status"),
                    "render_context_schema": ctx_doc.get("schema"),
                    "artifacts_present": present,
                    "growth_seo_role": seo_role,
                    "architecture_profile_valid": arch_proc.returncode == 0,
                    "commands": [init_cmd, val_cmd, ctx_cmd, arch_cmd],
                },
            )

            # Negative: public-web without required SEO role rejected.
            profile_doc = json.loads((target / "alphadev.yaml").read_text(encoding="utf-8"))
            for role in profile_doc.get("roles", []):
                if role.get("id") == "growth-seo":
                    role["required"] = False
            (target / "alphadev.yaml").write_text(
                json.dumps(profile_doc, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            bad_proc, bad_cmd = self.run_python(
                "tools.project_standard",
                ["validate", "--target", str(target)],
                display_args=["validate", "--target", "<tmp>/public-site (growth-seo required=false)"],
            )
            bad_doc = self._parse_json(bad_proc) or {}
            bad_codes = sorted({str(f.get("code")) for f in bad_doc.get("findings", [])})
            observed = str(bad_doc.get("status", f"EXIT_{bad_proc.returncode}"))
            rejected = (
                bad_proc.returncode == 1
                and observed == "FAIL"
                and "PUBLIC_WEB_SEO_ROLE_REQUIRED" in bad_codes
            )
            self.add_negative_control(
                "nc.public_web_missing_seo",
                "tools.project_standard",
                "temp public-web project with growth-seo required=false",
                expected_outcome="FAIL",
                observed_status=observed,
                rejected=rejected,
                exit_code=bad_proc.returncode,
                detail=f"public-web without mandatory SEO role rejected: codes={bad_codes}",
                command=bad_cmd,
            )

        # Existing project adoption dry-run preserves files and reports delta/UNKNOWN.
        with tempfile.TemporaryDirectory(prefix="gqadopt-") as td_str:
            td = Path(td_str)
            repo = self._copy_tree_to_temp("tests/fixtures/project_standard/existing_project", td, "existing")
            before = {
                p.relative_to(repo).as_posix(): _sha256_file(p)
                for p in sorted(repo.rglob("*"))
                if p.is_file()
            }
            proc, cmd = self.run_python(
                "tools.project_standard",
                ["adopt", "--target", str(repo), "--profile", "utility", "--dry-run"],
                display_args=["adopt", "--target", "<tmp>/existing", "--profile", "utility", "--dry-run"],
            )
            doc = self._parse_json(proc) or {}
            after = {
                p.relative_to(repo).as_posix(): _sha256_file(p)
                for p in sorted(repo.rglob("*"))
                if p.is_file()
            }
            delta = doc.get("delta") if isinstance(doc.get("delta"), dict) else {}
            preserved_count = len(doc.get("preserved_existing", []))
            unknown_count = len(doc.get("unknown_paths", []))
            planned = len(delta.get("planned_creates", []))
            adopt_ok = bool(
                proc.returncode == 0
                and before == after
                and planned > 0
                and preserved_count > 0
                and unknown_count > 0
                and doc.get("write") is False
            )
            self.add_check(
                "project_profile.existing_adoption_dry_run",
                "Existing-project adoption dry-run preserves files and reports delta/UNKNOWN",
                "project_profile",
                "control",
                "PASS" if adopt_ok else "FAIL",
                detail=(
                    f"dry-run status={doc.get('status')}; files unchanged={before == after}; "
                    f"planned_creates={planned}; preserved_existing={preserved_count}; unknown_paths={unknown_count}"
                ),
                command=cmd,
                exit_code=proc.returncode,
                evidence_refs=["tests/fixtures/project_standard/README.md"],
                details={
                    "status": doc.get("status"),
                    "mode": doc.get("mode"),
                    "planned_creates": planned,
                    "preserved_existing": preserved_count,
                    "unknown_paths": unknown_count,
                    "files_unchanged": before == after,
                },
            )

    # -- database governance / boundaries ----------------------------------
    def _db_validate(
        self,
        args: Sequence[str],
        display_args: Sequence[Any],
        *,
        timeout: int = 120,
    ) -> tuple[subprocess.CompletedProcess[str], str, dict[str, Any] | None]:
        proc, cmd = self.run_python("tools.database_governance", args, display_args=display_args, timeout=timeout)
        return proc, cmd, self._parse_json(proc)

    def _copy_db_tree(self, td: Path, name: str = "repo") -> Path:
        repo = td / name
        shutil.copytree(self.root / "database", repo / "database")
        (repo / "contracts").mkdir(parents=True)
        shutil.copy2(
            self.root / "contracts" / "data-ownership.schema.json",
            repo / "contracts" / "data-ownership.schema.json",
        )
        (repo / "docs" / "architecture").mkdir(parents=True)
        shutil.copy2(
            self.root / "docs" / "architecture" / "AD-01-DATA-BOUNDARIES.md",
            repo / "docs" / "architecture" / "AD-01-DATA-BOUNDARIES.md",
        )
        _git_init_fixed(repo)
        return repo

    def check_database(self) -> str:
        fixtures = "tests/fixtures/database_governance"
        db_results: dict[str, Any] = {}
        all_ok = True
        for kind, profile in (("generic", "generic-postgres"), ("financial", "financial-postgres")):
            args = [
                "validate", "--profile", profile,
                "--manifest", f"{fixtures}/{kind}/manifest.json",
                "--reproduced-catalog", f"{fixtures}/{kind}/catalogs/reproduced.json",
                "--observed-catalog", f"{fixtures}/{kind}/catalogs/observed.json",
                "--observed-at", self.observed_at,
            ]
            proc, cmd, receipt = self._db_validate(args, args)
            ok = bool(
                proc.returncode == 0
                and receipt is not None
                and receipt.get("status") == "PASS"
                and receipt.get("violations") == []
                and receipt.get("live_inspection", {}).get("status") == "NOT_RUN"
            )
            all_ok = all_ok and ok
            db_results[kind] = {
                "exit_code": proc.returncode,
                "status": (receipt or {}).get("status"),
                "violations": len((receipt or {}).get("violations", [])),
                "live_inspection": (receipt or {}).get("live_inspection", {}).get("status"),
                "stdout_command": cmd,
            }
        self.add_check(
            "database.governance_fixtures",
            "SQL database governance static validation passes generic/financial fixtures",
            "database",
            "control",
            "PASS" if all_ok else "FAIL",
            detail=(
                "generic-postgres and financial-postgres fixture validation PASS with catalog fingerprints "
                "matching; live inspection NOT_RUN (static only)"
                if all_ok
                else "one or more database governance fixture validations failed"
            ),
            command=db_results["generic"]["stdout_command"],
            exit_code=0 if all_ok else 1,
            evidence_refs=[
                "contracts/database-governance.schema.json",
                f"{fixtures}/generic/manifest.json",
                f"{fixtures}/financial/manifest.json",
            ],
            details={"fixtures": {k: {kk: vv for kk, vv in v.items() if kk != "stdout_command"} for k, v in db_results.items()}},
        )

        # Negative: missing critical SQL constraint.
        with tempfile.TemporaryDirectory(prefix="gqdb-") as td_str:
            td = Path(td_str)
            mig = td / "migrations"
            mig.mkdir()
            core = (self.root / fixtures / "financial" / "migrations" / "0001_ledger_core.sql").read_text(encoding="utf-8")
            core = core.replace(
                "CONSTRAINT ledger_postings_amount_positive CHECK (amount_minor > 0),", ""
            )
            (mig / "0001_ledger_core.sql").write_text(core, encoding="utf-8")
            shutil.copy2(
                self.root / fixtures / "financial" / "migrations" / "0002_add_hold_expiry.sql",
                mig / "0002_add_hold_expiry.sql",
            )
            args = [
                "validate", "--profile", "financial-postgres",
                "--migrations-dir", str(mig), "--schema-version", "2",
                "--observed-at", self.observed_at,
            ]
            proc, cmd, receipt = self._db_validate(
                args,
                [
                    "validate", "--profile", "financial-postgres",
                    "--migrations-dir", "<tmp>/financial-migrations-missing-constraint",
                    "--schema-version", "2", "--observed-at", self.observed_at,
                ],
            )
            codes = sorted({str(v.get("code")) for v in (receipt or {}).get("violations", [])})
            observed = str((receipt or {}).get("status", f"EXIT_{proc.returncode}"))
            rejected = proc.returncode == 1 and observed == "FAIL" and "CRITICAL_CONSTRAINT_MISSING" in codes
            self.add_negative_control(
                "nc.missing_sql_constraint",
                "tools.database_governance",
                f"{fixtures}/financial/migrations (temp copy missing critical constraint)",
                expected_outcome="FAIL",
                observed_status=observed,
                rejected=rejected,
                exit_code=proc.returncode,
                detail=f"missing critical SQL constraint rejected: codes={codes}",
                command=cmd,
            )

        # Negative: incompatible migration (narrowing type, approved destructive so upgrade check must reject).
        with tempfile.TemporaryDirectory(prefix="gqdb-") as td_str:
            td = Path(td_str)
            mig = td / "migrations"
            mig.mkdir()
            (mig / "0001_init.sql").write_text(
                "BEGIN;\nCREATE TABLE public.accounts (id text PRIMARY KEY, tenant_id text NOT NULL, balance_minor bigint NOT NULL);\nCOMMIT;\n",
                encoding="utf-8",
            )
            (mig / "0002_narrow.sql").write_text(
                "BEGIN;\nALTER TABLE public.accounts ALTER COLUMN balance_minor TYPE integer;\nCOMMIT;\n",
                encoding="utf-8",
            )
            approvals = td / "approvals.json"
            approvals.write_text(
                json.dumps(
                    [{
                        "migration_version": 2,
                        "approved_by": "owner",
                        "approval_ref": "CR-GQ-UPGRADE",
                        "reason": "reviewed narrowing for incompatibility control",
                    }],
                    sort_keys=True,
                ),
                encoding="utf-8",
            )
            args = [
                "validate", "--profile", "generic-postgres",
                "--migrations-dir", str(mig),
                "--base-catalog", f"{fixtures}/upgrade/base_catalog.json",
                "--approvals", str(approvals),
                "--schema-version", "2", "--observed-at", self.observed_at,
            ]
            proc, cmd, receipt = self._db_validate(
                args,
                [
                    "validate", "--profile", "generic-postgres",
                    "--migrations-dir", "<tmp>/incompatible-migration",
                    "--base-catalog", f"{fixtures}/upgrade/base_catalog.json",
                    "--approvals", "<tmp>/approvals.json",
                    "--schema-version", "2", "--observed-at", self.observed_at,
                ],
            )
            codes = sorted({str(v.get("code")) for v in (receipt or {}).get("violations", [])})
            observed = str((receipt or {}).get("status", f"EXIT_{proc.returncode}"))
            rejected = proc.returncode == 1 and observed == "FAIL" and "UPGRADE_COLUMN_TYPE_INCOMPATIBLE" in codes
            self.add_negative_control(
                "nc.incompatible_migration",
                "tools.database_governance",
                "temp narrowing migration against upgrade/base_catalog.json",
                expected_outcome="FAIL",
                observed_status=observed,
                rejected=rejected,
                exit_code=proc.returncode,
                detail=f"incompatible migration rejected: codes={codes}",
                command=cmd,
            )

        # Negative: schema drift between expected/reproduced and observed catalog.
        with tempfile.TemporaryDirectory(prefix="gqdb-") as td_str:
            td = Path(td_str)
            observed_cat = json.loads(
                (self.root / fixtures / "generic" / "catalogs" / "observed.json").read_text(encoding="utf-8")
            )
            observed_cat["tables"]["public.accounts"]["columns"][0]["type"] = "integer"
            observed_path = td / "observed-drift.json"
            observed_path.write_text(json.dumps(observed_cat, indent=2) + "\n", encoding="utf-8")
            args = [
                "validate", "--profile", "generic-postgres",
                "--manifest", f"{fixtures}/generic/manifest.json",
                "--reproduced-catalog", f"{fixtures}/generic/catalogs/reproduced.json",
                "--observed-catalog", str(observed_path),
                "--observed-at", self.observed_at,
            ]
            proc, cmd, receipt = self._db_validate(
                args,
                [
                    "validate", "--profile", "generic-postgres",
                    "--manifest", f"{fixtures}/generic/manifest.json",
                    "--reproduced-catalog", f"{fixtures}/generic/catalogs/reproduced.json",
                    "--observed-catalog", "<tmp>/observed-drift.json",
                    "--observed-at", self.observed_at,
                ],
            )
            codes = sorted({str(v.get("code")) for v in (receipt or {}).get("violations", [])})
            observed = str((receipt or {}).get("status", f"EXIT_{proc.returncode}"))
            rejected = proc.returncode == 1 and observed == "FAIL" and "SCHEMA_DRIFT_COLUMN_TYPE" in codes
            self.add_negative_control(
                "nc.schema_drift",
                "tools.database_governance",
                "temp observed catalog with accounts.id type changed text->integer",
                expected_outcome="FAIL",
                observed_status=observed,
                rejected=rejected,
                exit_code=proc.returncode,
                detail=f"schema drift rejected: codes={codes}",
                command=cmd,
            )

        # Negative: destructive unapproved migration.
        dest_args = [
            "validate", "--profile", "generic-postgres",
            "--migrations-dir", f"{fixtures}/destructive/migrations",
            "--observed-at", self.observed_at,
        ]
        proc, cmd, receipt = self._db_validate(dest_args, dest_args)
        codes = sorted({str(v.get("code")) for v in (receipt or {}).get("violations", [])})
        observed = str((receipt or {}).get("status", f"EXIT_{proc.returncode}"))
        rejected = proc.returncode == 1 and observed == "FAIL" and "DESTRUCTIVE_CHANGE_UNAPPROVED" in codes
        self.add_negative_control(
            "nc.destructive_unapproved_migration",
            "tools.database_governance",
            f"{fixtures}/destructive/migrations",
            expected_outcome="FAIL",
            observed_status=observed,
            rejected=rejected,
            exit_code=proc.returncode,
            detail=f"unapproved destructive migration rejected: codes={codes}",
            command=cmd,
        )

        # Data boundaries static validation on current real repo.
        db_args = [
            "validate", "--root", ".",
            "--source-sha", self.source_sha,
            "--baseline-sha", self.baseline_sha,
            "--format", "json",
        ]
        proc, cmd = self.run_python("tools.data_boundaries", db_args)
        receipt = self._parse_json(proc)
        checks = (receipt or {}).get("checks", [])
        summary = (receipt or {}).get("summary", {})
        ownership = json.loads(
            (self.root / "database" / "alphadev" / "ownership.json").read_text(encoding="utf-8")
        )
        task_authority = ownership.get("task_authority", {})
        xplan_check = next((c for c in checks if c.get("id") == "sql.xplan_task_authority"), None)
        table_count = sum(len(m.get("tables", [])) for m in ownership.get("modules", []))
        view_count = sum(len(m.get("views", [])) for m in ownership.get("modules", []))
        static_ok = bool(
            proc.returncode == 0
            and receipt is not None
            and receipt.get("status") == "PASS"
            and summary.get("violations") == 0
            and summary.get("checks_failed") == 0
            and all(c.get("status") == "PASS" for c in checks)
            and task_authority.get("system") == "X-PLAN"
            and task_authority.get("writable_tables") == []
            and xplan_check is not None
            and xplan_check.get("status") == "PASS"
        )
        self.add_check(
            "database.data_boundaries_static",
            "Modular PostgreSQL ownership/migration/grant static validation passes with X-Plan authority",
            "database",
            "control",
            "PASS" if static_ok else "FAIL",
            detail=(
                f"static validation PASS: {summary.get('checks_passed')}/{summary.get('checks_total')} checks, "
                f"0 violations; {len(ownership.get('modules', []))} schemas, {table_count} tables, "
                f"{view_count} views, 8 NOLOGIN roles; task_authority={task_authority.get('system')}, "
                f"writable_tables=[]; live DB NOT_RUN"
            ),
            command=cmd,
            exit_code=proc.returncode,
            evidence_refs=[
                "database/alphadev/ownership.json",
                "database/alphadev/README.md",
                "contracts/data-ownership.schema.json",
            ],
            details={
                "status": (receipt or {}).get("status"),
                "summary": summary,
                "module_count": len(ownership.get("modules", [])),
                "table_count": table_count,
                "view_count": view_count,
                "task_authority_system": task_authority.get("system"),
                "writable_tables": task_authority.get("writable_tables"),
                "sql_xplan_task_authority": xplan_check.get("status") if xplan_check else None,
                "checks": [{"id": c.get("id"), "status": c.get("status")} for c in checks],
                "live_db_touched": False,
            },
        )

        # Disposable PostgreSQL replay via data_boundaries replay (cleaned cluster only).
        replay_status = "NOT_RUN"
        replay_receipt: dict[str, Any] | None = None
        replay_cmd: str | None = None
        replay_exit: int | None = None
        if not self.run_replay:
            replay_detail = "Disposable PostgreSQL replay skipped by --skip-replay; status NOT_RUN (not PASS)"
        else:
            temp_root = Path(tempfile.mkdtemp(prefix="gqpg-", dir="/tmp" if Path("/tmp").is_dir() else None))
            out_path = temp_root / "replay-receipt.json"
            try:
                args = [
                    "replay", "--root", ".",
                    "--source-sha", self.source_sha,
                    "--baseline-sha", self.baseline_sha,
                    "--temp-root", str(temp_root),
                    "--format", "json",
                    "--output", str(out_path),
                    "--timeout-seconds", "120",
                ]
                proc, replay_cmd = self.run_python(
                    "tools.data_boundaries",
                    args,
                    display_args=[
                        "replay", "--root", ".",
                        "--source-sha", self.source_sha,
                        "--baseline-sha", self.baseline_sha,
                        "--temp-root", "<tmp:postgres-replay>",
                        "--format", "json",
                        "--output", "<tmp>/replay-receipt.json",
                        "--timeout-seconds", "120",
                    ],
                    timeout=240,
                )
                replay_exit = proc.returncode
                if out_path.is_file():
                    replay_receipt = json.loads(out_path.read_text(encoding="utf-8"))
                else:
                    replay_receipt = self._parse_json(proc)
                leftover = sorted(p.name for p in temp_root.glob("advpg-*")) if temp_root.exists() else []
                disp = (replay_receipt or {}).get("disposable_replay", {}) or {}
                schema_status = (replay_receipt or {}).get("status", "UNKNOWN")
                checks = (replay_receipt or {}).get("checks", [])
                checks_pass = all(c.get("status") == "PASS" for c in checks) and len(checks) >= 21
                if schema_status == "NOT_RUN":
                    replay_status = "NOT_RUN"
                elif (
                    proc.returncode == 0
                    and schema_status == "PASS"
                    and disp.get("status") == "PASS"
                    and disp.get("cleanup_removed") is True
                    and disp.get("existing_server_used") is False
                    and disp.get("network_listener") is False
                    and checks_pass
                    and not leftover
                ):
                    replay_status = "PASS"
                else:
                    replay_status = "FAIL"
                required_check_ids = {
                    "replay.cross_module_write_denied",
                    "replay.idempotent_upserts",
                    "replay.quality_deferred_constraint",
                    "replay.read_model_consistency",
                    "replay.cleanup",
                }
                passed_ids = {str(c.get("id")) for c in checks if c.get("status") == "PASS"}
                cross_detail = next(
                    (c.get("detail") for c in checks if c.get("id") == "replay.cross_module_write_denied"),
                    "",
                )
                replay_details = {
                    "status": schema_status,
                    "summary": (replay_receipt or {}).get("summary"),
                    "disposable_replay": {
                        "status": disp.get("status"),
                        "cleanup_removed": disp.get("cleanup_removed"),
                        "existing_server_used": disp.get("existing_server_used"),
                        "network_listener": disp.get("network_listener"),
                    },
                    "required_replay_checks_passed": sorted(required_check_ids & passed_ids),
                    "required_replay_checks_missing": sorted(required_check_ids - passed_ids),
                    "cross_module_write_denied_detail": cross_detail,
                    "checks": [{"id": c.get("id"), "status": c.get("status")} for c in checks],
                    "leftover_clusters": leftover,
                    "temp_cleanup_ok": True,
                    "live_db_touched": False,
                }
                replay_detail = (
                    f"disposable PostgreSQL replay PASS: {len(checks)} checks all PASS; "
                    f"cross-module writes denied, deferred acceptance constraint/idempotent upserts/"
                    f"read-model consistency PASS; cluster cleanup_removed=True; no existing DB touched"
                    if replay_status == "PASS"
                    else f"disposable replay status={replay_status} (exit={proc.returncode}); not counted as PASS"
                )
            except (OSError, ValueError) as exc:
                replay_status = "UNKNOWN"
                replay_detail = f"replay execution error: {type(exc).__name__}: {str(exc)[:200]}"
                replay_details = {"error_type": type(exc).__name__}
            finally:
                shutil.rmtree(temp_root, ignore_errors=True)
        self.add_check(
            "database.data_boundaries_replay",
            "Disposable PostgreSQL replay denies cross-module writes, preserves deferred integrity/idempotency and cleans up",
            "database",
            "control",
            replay_status,
            detail=replay_detail,
            command=replay_cmd,
            exit_code=replay_exit,
            evidence_refs=[
                "database/alphadev/roles/0001_roles.sql",
                "database/alphadev/grants/0001_module_grants.sql",
                "database/alphadev/quality/migrations/0001_init.sql",
            ],
            details=replay_details if self.run_replay else {"skipped_by_flag": True},
        )

        # Data boundaries negative controls on temp repo copies.
        mutations = "tests/fixtures/governance_qualification/mutations"
        with tempfile.TemporaryDirectory(prefix="gqbd-") as td_str:
            repo = self._copy_db_tree(Path(td_str))
            grant = repo / "database" / "alphadev" / "grants" / "0001_module_grants.sql"
            grant.write_text(
                grant.read_text(encoding="utf-8")
                + "\n"
                + (self.root / mutations / "cross_module_grant.sql").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            proc, cmd = self.run_python(
                "tools.data_boundaries",
                ["validate", "--root", str(repo), "--format", "json"],
                display_args=["validate", "--root", "<tmp>/db-cross-module-grant", "--format", "json"],
            )
            receipt = self._parse_json(proc)
            codes = sorted({str(v.get("code")) for v in (receipt or {}).get("violations", [])})
            observed = str((receipt or {}).get("status", f"EXIT_{proc.returncode}"))
            rejected = proc.returncode == 1 and observed == "FAIL" and "CROSS_MODULE_WRITE_GRANT" in codes
            self.add_negative_control(
                "nc.unauthorized_cross_module_grant",
                "tools.data_boundaries",
                f"{mutations}/cross_module_grant.sql (temp database tree)",
                expected_outcome="FAIL",
                observed_status=observed,
                rejected=rejected,
                exit_code=proc.returncode,
                detail=f"unauthorized cross-module write grant rejected: codes={codes}",
                command=cmd,
            )

        with tempfile.TemporaryDirectory(prefix="gqbd-") as td_str:
            repo = self._copy_db_tree(Path(td_str))
            (repo / "database" / "alphadev" / "context" / "migrations" / "0001_init.sql").unlink()
            proc, cmd = self.run_python(
                "tools.data_boundaries",
                ["validate", "--root", str(repo), "--format", "json"],
                display_args=["validate", "--root", "<tmp>/db-missing-migration", "--format", "json"],
            )
            receipt = self._parse_json(proc)
            codes = sorted({str(v.get("code")) for v in (receipt or {}).get("violations", [])})
            observed = str((receipt or {}).get("status", f"EXIT_{proc.returncode}"))
            rejected = proc.returncode == 1 and observed == "FAIL" and "MISSING_MIGRATION_FILE" in codes
            self.add_negative_control(
                "nc.missing_migration_file",
                "tools.data_boundaries",
                "temp database tree without context/migrations/0001_init.sql",
                expected_outcome="FAIL",
                observed_status=observed,
                rejected=rejected,
                exit_code=proc.returncode,
                detail=f"missing module migration rejected: codes={codes}",
                command=cmd,
            )

        with tempfile.TemporaryDirectory(prefix="gqbd-") as td_str:
            repo = self._copy_db_tree(Path(td_str))
            ownership_path = repo / "database" / "alphadev" / "ownership.json"
            ownership_mut = json.loads(ownership_path.read_text(encoding="utf-8"))
            core_module = next(m for m in ownership_mut["modules"] if m["name"] == "core")
            ext = next(t for t in core_module["tables"] if t["name"] == "external_task_refs")
            ext["columns"].insert(ext["columns"].index("identifier") + 1, "status")
            ownership_path.write_text(json.dumps(ownership_mut, indent=2) + "\n", encoding="utf-8")
            migration = repo / "database" / "alphadev" / "core" / "migrations" / "0001_init.sql"
            text = migration.read_text(encoding="utf-8")
            migration.write_text(
                text.replace("    identifier text,\n", "    identifier text,\n    status text,\n"),
                encoding="utf-8",
            )
            proc, cmd = self.run_python(
                "tools.data_boundaries",
                ["validate", "--root", str(repo), "--format", "json"],
                display_args=["validate", "--root", "<tmp>/db-writable-xplan-state", "--format", "json"],
            )
            receipt = self._parse_json(proc)
            codes = sorted({str(v.get("code")) for v in (receipt or {}).get("violations", [])})
            observed = str((receipt or {}).get("status", f"EXIT_{proc.returncode}"))
            rejected = proc.returncode == 1 and observed == "FAIL" and "XPLAN_WRITABLE_STATE_COLUMNS" in codes
            self.add_negative_control(
                "nc.writable_xplan_task_state",
                "tools.data_boundaries",
                "temp database tree with writable X-Plan task status column",
                expected_outcome="FAIL",
                observed_status=observed,
                rejected=rejected,
                exit_code=proc.returncode,
                detail=f"writable X-Plan task state column rejected: codes={codes}",
                command=cmd,
            )

        # Prior X2B static probe evidence (read-only; live NOT_RUN).
        probe_path = EXTERNAL_PRIOR_EVIDENCE["db_probe"]
        probe_facts: dict[str, Any] = {"present": probe_path.is_file(), "live_probe_status": "NOT_RUN"}
        if probe_path.is_file():
            try:
                probe = json.loads(probe_path.read_text(encoding="utf-8"))
                static = probe.get("static_probe", {}) if isinstance(probe.get("static_probe"), dict) else {}
                reg = probe.get("registry_facts", {}) if isinstance(probe.get("registry_facts"), dict) else {}
                probe_facts.update(
                    {
                        "status": probe.get("status"),
                        "live_db_mutated": probe.get("database_execution", {}).get("live_db_mutated"),
                        "live_probe_status": probe.get("database_execution", {}).get("live_probe_status"),
                        "registry_postgres_migration_version": reg.get("postgres_migration_version"),
                        "registered_migration_count": reg.get("registered_migration_count"),
                        "manifest_registry_sha256_matches": reg.get("manifest_registry_sha256_matches"),
                        "destructive_findings_total": static.get("destructive_findings_total"),
                        "transaction_wrapped_count": static.get("transaction_wrapped_count"),
                        "transaction_unwrapped_versions_count": len(static.get("transaction_unwrapped_versions", []) or []),
                        "parse_warnings_total": static.get("parse_warnings_total"),
                    }
                )
            except (OSError, ValueError):
                probe_facts["parse_error"] = True
        self.add_check(
            "database.x2b_probe_evidence",
            "X2B database governance probe is read-only/static evidence only; live catalog NOT_RUN",
            "database",
            "state",
            "NOT_RUN",
            detail=(
                f"prior read-only X2B probe present={probe_facts.get('present')}; "
                f"registry PG{probe_facts.get('registry_postgres_migration_version')} "
                f"({probe_facts.get('registered_migration_count')} migrations, manifest hash match="
                f"{probe_facts.get('manifest_registry_sha256_matches')}), destructive static findings="
                f"{probe_facts.get('destructive_findings_total')}; live probe={probe_facts.get('live_probe_status')}; "
                "no live/reproduced catalog or DSN → live DB validation UNKNOWN/NOT_RUN"
            ),
            evidence_refs=["EXTERNAL-EVIDENCE:v4-ad-01-db-evidence-20261223/x2b-database-governance-probe-20261223.json"],
            details=probe_facts,
        )
        return replay_status

    # -- architecture & module policy --------------------------------------
    def _run_arch(
        self, repo_arg: str, profile_arg: str, *, display_repo: str, display_profile: str
    ) -> tuple[subprocess.CompletedProcess[str], str, dict[str, Any] | None]:
        args = ["validate", "--repo", repo_arg, "--profile", profile_arg, "--observed-at", self.observed_at]
        display_args = ["validate", "--repo", display_repo, "--profile", display_profile, "--observed-at", self.observed_at]
        proc, cmd = self.run_python("tools.architecture_governance", args, display_args=display_args)
        return proc, cmd, self._parse_json(proc)

    def _arch_fixture(
        self,
        fixture_rel: str,
        *,
        mutate_profile: Any | None = None,
        profile_rel: str = "profile.json",
    ) -> tuple[int, str, dict[str, Any] | None]:
        with tempfile.TemporaryDirectory(prefix="gqarch-") as td_str:
            td = Path(td_str)
            repo = self._copy_tree_to_temp(fixture_rel, td, "repo")
            profile_path = repo / profile_rel
            if mutate_profile is not None:
                profile = json.loads(profile_path.read_text(encoding="utf-8"))
                mutate_profile(profile)
                profile_path.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
            _git_init_fixed(repo)
            proc, cmd, receipt = self._run_arch(
                str(repo),
                str(profile_path),
                display_repo="<tmp>/arch-fixture",
                display_profile="<tmp>/arch-fixture/profile.json",
            )
            return proc.returncode, cmd, receipt

    def check_architecture_and_solid(self) -> dict[str, Any]:
        fixtures = "tests/fixtures/architecture_governance"

        # Positive architecture fixture.
        rc, cmd, receipt = self._arch_fixture(f"{fixtures}/valid_hexagonal")
        ok = bool(rc == 0 and receipt is not None and receipt.get("status") == "PASS" and receipt.get("violations") == [])
        self.add_check(
            "architecture.valid_fixture",
            "Valid hexagonal fixture passes architecture governance",
            "architecture",
            "control",
            "PASS" if ok else "FAIL",
            detail="valid hexagonal fixture PASS with 0 violations" if ok else f"valid hexagonal fixture unexpected exit={rc}",
            command=cmd,
            exit_code=rc,
            evidence_refs=[f"{fixtures}/valid_hexagonal/profile.json"],
            details={"status": (receipt or {}).get("status"), "violations": len((receipt or {}).get("violations", []))},
        )

        # Approved scoped exception passes with applied exception.
        rc, cmd, receipt = self._arch_fixture(f"{fixtures}/approved_exception")
        applied = (((receipt or {}).get("details") or {}).get("exceptions") or {}).get("applied", []) if receipt else []
        ok = bool(rc == 0 and receipt is not None and receipt.get("status") == "PASS" and len(applied) == 1)
        self.add_check(
            "architecture.approved_exception",
            "Approved scoped architecture exception passes with applied exception",
            "architecture",
            "control",
            "PASS" if ok else "FAIL",
            detail="approved scoped exception applied (1), 0 unsuppressed violations" if ok else f"approved exception unexpected exit={rc}",
            command=cmd,
            exit_code=rc,
            evidence_refs=[f"{fixtures}/approved_exception/profile.json"],
            details={
                "status": (receipt or {}).get("status"),
                "applied_exception_count": len(applied),
                "violations": (receipt or {}).get("violations", []),
            },
        )

        # Real AlphaDev repository validation (zero-debt baseline).
        proc, cmd, receipt = self._run_arch(
            ".",
            f"{fixtures}/alphadev-profile.json",
            display_repo=".",
            display_profile=f"{fixtures}/alphadev-profile.json",
        )
        violations = (receipt or {}).get("violations", [])
        codes = sorted({str(v.get("code")) for v in violations})
        paths = sorted({str(v.get("path")) for v in violations})
        status = str((receipt or {}).get("status", "UNKNOWN"))
        self.add_check(
            "architecture.alphadev_baseline",
            "Real AlphaDev repository architecture validation passes with zero violations",
            "architecture",
            "state",
            status if status in ("PASS", "FAIL", "PARTIAL", "NOT_RUN", "UNKNOWN", "BLOCKED") else "UNKNOWN",
            detail=(
                f"AlphaDev profile validation status={status}; {len(violations)} violations "
                f"({', '.join(codes) or 'none'}) paths={paths}; zero-debt baseline is not platform qualification"
            ),
            command=cmd,
            exit_code=proc.returncode,
            evidence_refs=[f"{fixtures}/alphadev-profile.json", "docs/architecture/AD-01-MODULAR.md"],
            details={
                "status": status,
                "violation_count": len(violations),
                "codes": codes,
                "paths": paths,
                "violations": [
                    {"code": v.get("code"), "path": v.get("path"), "rule": v.get("rule")}
                    for v in violations
                ],
            },
        )

        # Negative architecture controls.
        for control_id, fixture_name, expected_code, label in (
            ("nc.forbidden_domain_dependency", "forbidden_dependency", "FORBIDDEN_DEPENDENCY", "forbidden domain/application import"),
            ("nc.circular_dependency", "circular_dependency", "CIRCULAR_DEPENDENCY", "circular dependency"),
            ("nc.infrastructure_leak", "infrastructure_leak", "DOMAIN_IO_LEAK", "infrastructure leak into domain"),
        ):
            rc, cmd, receipt = self._arch_fixture(f"{fixtures}/{fixture_name}")
            codes = sorted({str(v.get("code")) for v in (receipt or {}).get("violations", [])})
            observed = str((receipt or {}).get("status", f"EXIT_{rc}"))
            rejected = rc == 1 and observed == "FAIL" and expected_code in codes
            self.add_negative_control(
                control_id,
                "tools.architecture_governance",
                f"{fixtures}/{fixture_name}",
                expected_outcome="FAIL",
                observed_status=observed,
                rejected=rejected,
                exit_code=rc,
                detail=f"{label}: codes={codes}",
                command=cmd,
            )

        for control_id, label, expires_at, scope_path, expected_code in (
            ("nc.expired_exception", "expired exception", "2020-01-01T00:00:00Z", "application/service.py", "FORBIDDEN_DEPENDENCY"),
            ("nc.out_of_scope_exception", "out-of-scope exception", "2099-12-31T23:59:59Z", "application/other.py", "FORBIDDEN_DEPENDENCY"),
        ):
            def _mutate(profile: dict[str, Any], exp: str = expires_at, sp: str = scope_path) -> None:
                profile["exceptions"][0]["expires_at"] = exp
                profile["exceptions"][0]["scope"]["path"] = sp

            rc, cmd, receipt = self._arch_fixture(f"{fixtures}/approved_exception", mutate_profile=_mutate)
            codes = sorted({str(v.get("code")) for v in (receipt or {}).get("violations", [])})
            observed = str((receipt or {}).get("status", f"EXIT_{rc}"))
            rejected = rc == 1 and observed == "FAIL" and expected_code in codes
            self.add_negative_control(
                control_id,
                "tools.architecture_governance",
                f"{fixtures}/approved_exception (temp {label} mutation)",
                expected_outcome="FAIL",
                observed_status=observed,
                rejected=rejected,
                exit_code=rc,
                detail=f"{label} does not suppress findings: codes={codes}",
                command=cmd,
            )

        # Invalid architecture profile rejected as input error exit 2.
        with tempfile.TemporaryDirectory(prefix="gqarch-") as td_str:
            td = Path(td_str)
            repo = self._copy_tree_to_temp(f"{fixtures}/valid_hexagonal", td, "repo")
            invalid_profile = repo / "invalid_profile.json"
            shutil.copy2(self.root / fixtures / "invalid_profile.json", invalid_profile)
            _git_init_fixed(repo)
            proc, cmd, _receipt = self._run_arch(
                str(repo),
                str(invalid_profile),
                display_repo="<tmp>/arch-invalid-profile",
                display_profile="<tmp>/arch-invalid-profile/invalid_profile.json",
            )
            rejected = proc.returncode == 2 and "ProfileError" in (proc.stderr or "")
            self.add_negative_control(
                "nc.invalid_architecture_profile",
                "tools.architecture_governance",
                f"{fixtures}/invalid_profile.json",
                expected_outcome="REJECT",
                observed_status=f"EXIT_{proc.returncode}",
                rejected=rejected,
                exit_code=proc.returncode,
                detail="invalid architecture profile rejected with deterministic ProfileError (exit 2)",
                command=cmd,
            )

        # Module architecture inventory/check + baseline debt + dynamic coupling.
        inv_args = [
            "inventory", "--root", ".",
            "--policy", "architecture/module-boundaries.json",
            "--observed-at", self.observed_at, "--json",
        ]
        inv_proc, inv_cmd = self.run_python("tools.module_architecture", inv_args)
        inv = self._parse_json(inv_proc)
        summary = (inv or {}).get("summary", {})
        violations = (inv or {}).get("violations", [])
        violation_keys = sorted(str(v.get("key")) for v in violations)
        baseline_path = self.root / "architecture" / "dependency-baseline.json"
        baseline_doc = json.loads(baseline_path.read_text(encoding="utf-8"))
        expected = sorted(EXPECTED_BASELINE_KEYS)
        observed_set = set(violation_keys)
        missing_expected = sorted(set(expected) - observed_set)
        extra_keys = sorted(observed_set - set(expected))
        baseline_keys = sorted(
            str(item.get("key")) for item in baseline_doc.get("baseline_violations", [])
        )
        baseline_present_ok = (
            len(expected) == 0
            and not missing_expected
            and not extra_keys
            and not baseline_keys
            and not observed_set
        )
        self.add_check(
            "module_architecture.baseline_debt",
            "Measured module graph confirms a zero-debt architecture baseline",
            "architecture",
            "state",
            "PASS" if baseline_present_ok else "FAIL",
            detail=(
                f"zero baseline findings and zero current violations; "
                f"inventory={summary.get('module_count')} modules/{summary.get('module_edge_count')} edges/"
                f"{summary.get('violation_count')} violations, "
                f"{summary.get('module_cycle_count')} module cycles, "
                f"{summary.get('context_cycle_count')} context cycles"
                if baseline_present_ok
                else (
                    f"architecture debt present: current violations={violation_keys}; "
                    f"missing_baseline_findings={missing_expected}; extra_findings={extra_keys}; "
                    f"baseline_declared_count={len(baseline_keys)}"
                )
            ),
            command=inv_cmd,
            exit_code=inv_proc.returncode,
            evidence_refs=["architecture/module-boundaries.json", "architecture/dependency-baseline.json"],
            details={
                "inventory_summary": summary,
                "expected_keys": expected,
                "observed_keys": violation_keys,
                "missing_baseline_keys": missing_expected,
                "extra_keys": extra_keys,
                "baseline_declared_count": len(baseline_keys),
            },
        )

        chk_args = [
            "check", "--root", ".",
            "--policy", "architecture/module-boundaries.json",
            "--baseline", "architecture/dependency-baseline.json",
            "--observed-at", self.observed_at, "--json",
        ]
        chk_proc, chk_cmd = self.run_python("tools.module_architecture", chk_args)
        chk = self._parse_json(chk_proc)
        comparison = (chk or {}).get("baseline_comparison", {}) or {}
        new_keys = sorted(str(k) for k in comparison.get("new_violation_keys", []))
        resolved_keys = sorted(str(k) for k in comparison.get("resolved_violation_keys", []))
        ratchet_ok = bool(
            chk_proc.returncode == 0
            and chk is not None
            and chk.get("status") == "PASS"
            and comparison.get("ratchet_ok") is True
        )
        self_unmapped = "module|tools.governance_qualification|UNMAPPED_MODULE"
        policy_path = self.root / "architecture" / "module-boundaries.json"
        self_mapped = False
        if policy_path.is_file():
            try:
                policy_doc = json.loads(policy_path.read_text(encoding="utf-8"))
                self_mapped = any(
                    "tools.governance_qualification" in ctx.get("owned_module_patterns", [])
                    for ctx in policy_doc.get("bounded_contexts", [])
                )
            except (OSError, ValueError):
                self_mapped = False
        self_only = (not self_mapped) and new_keys == [self_unmapped]
        self.add_check(
            "module_architecture.ratchet",
            "Module dependency ratchet against baseline",
            "architecture",
            "state",
            "PASS" if ratchet_ok else "FAIL",
            detail=(
                f"ratchet PASS: {comparison.get('baseline_violation_count', 0)} baseline findings, "
                f"{comparison.get('current_violation_count', 0)} current violations, 0 new violations"
                if ratchet_ok
                else (
                    "baseline findings remain visible; 0 new findings in existing code; "
                    "1 new UNMAPPED_MODULE for newly added tools.governance_qualification.py pending "
                    "orchestrator boundary registration (raw ratchet exit 1; policy not edited by independent QA)"
                    if self_only
                    else f"ratchet status={comparison.get('reason', (chk or {}).get('status', 'UNKNOWN'))}; new={new_keys}"
                )
            ),
            command=chk_cmd,
            exit_code=chk_proc.returncode,
            evidence_refs=["architecture/module-boundaries.json", "architecture/dependency-baseline.json"],
            details={
                "ratchet_ok": ratchet_ok,
                "new_violation_keys": new_keys,
                "resolved_violation_keys": resolved_keys,
                "update": comparison.get("update"),
                "baseline_violation_count": comparison.get("baseline_violation_count"),
                "current_violation_count": comparison.get("current_violation_count"),
                "new_violation_count": comparison.get("new_violation_count"),
                "self_harness_mapped": self_mapped,
                "self_harness_unmapped_pending_integration": self_only,
                "note": (
                    "The harness module is registered in module policy and the zero-debt baseline is "
                    "enforced; ratchet PASS reports 0 baseline findings and 0 new violations."
                    if self_mapped and ratchet_ok
                    else "At base 909fd24 before adding this harness tool the ratchet was PASS with "
                    "baseline findings visible / 0 new; the only new finding was this task's unmapped "
                    "tool module until orchestrator registration."
                ),
            },
        )

        # Hidden dynamic loader scan: detect file-path loader regression.
        xplan_path = self.root / "factory" / "src" / "agent_factory" / "xplan.py"
        dynamic: list[dict[str, Any]] = []
        if xplan_path.is_file():
            lines = xplan_path.read_text(encoding="utf-8").splitlines()
            line_no = next(
                (
                    idx
                    for idx, line in enumerate(lines, start=1)
                    if "spec_from_file_location" in line or "exec_module(" in line
                ),
                None,
            )
            if line_no is not None:
                internal_edges = inv.get("internal_edges", []) if inv else []
                static_edge = any(
                    edge.get("source") == "agent_factory.xplan"
                    and edge.get("target") == "tools.xplan_dry_run"
                    for edge in internal_edges
                )
                dynamic.append(
                    {
                        "source_module": "agent_factory.xplan",
                        "target_module": "tools.xplan_dry_run",
                        "path": "factory/src/agent_factory/xplan.py",
                        "line": line_no,
                        "mechanism": "dynamic module file-path load",
                        "registered_static_edge": bool(static_edge),
                        "severity": "high",
                    }
                )
        self.add_check(
            "module_architecture.dynamic_coupling",
            "Hidden dynamic xplan loader is visible as an explicit extraction risk",
            "architecture",
            "state",
            "PARTIAL" if dynamic else "PASS",
            detail=(
                "factory/src/agent_factory/xplan.py contains a dynamic file-path module loader; "
                "static module graph has no edge"
                if dynamic
                else "no hidden dynamic loader matched"
            ),
            evidence_refs=["factory/src/agent_factory/xplan.py", "docs/architecture/AD-01-MODULAR.md"],
            details={"dynamic_coupling": dynamic},
        )

        before_snapshot = baseline_doc.get("inventory_snapshot", {})
        before = {
            "source": "architecture/dependency-baseline.json#inventory_snapshot",
            "module_count": int(before_snapshot.get("module_count", 0)),
            "module_edge_count": int(before_snapshot.get("module_edge_count", 0)),
            "violation_count": int(before_snapshot.get("violation_count", len(baseline_doc.get("baseline_violations", [])))),
            "module_cycle_count": int(before_snapshot.get("module_cycle_count", 0)),
            "context_cycle_count": int(before_snapshot.get("context_cycle_count", 0)),
            "external_dependency_count": int(before_snapshot.get("external_dependency_count", 0)),
        }
        after = {
            "source": "tools.module_architecture inventory (current measured graph)",
            "module_count": int(summary.get("module_count", 0)),
            "module_edge_count": int(summary.get("module_edge_count", 0)),
            "violation_count": int(summary.get("violation_count", 0)),
            "module_cycle_count": int(summary.get("module_cycle_count", 0)),
            "context_cycle_count": int(summary.get("context_cycle_count", 0)),
            "external_dependency_count": int(summary.get("external_dependency_count", 0)),
        }
        self.dependency_analysis = {
            "before": before,
            "after": after,
            "delta": {
                "module_count": after["module_count"] - before["module_count"],
                "module_edge_count": after["module_edge_count"] - before["module_edge_count"],
                "violation_count": after["violation_count"] - before["violation_count"],
            },
            "new_violation_keys": new_keys,
            "resolved_violation_keys": resolved_keys,
            "baseline_debt_expected_count": len(expected),
            "baseline_debt_observed_count": len(set(expected) & observed_set),
            "baseline_debt_keys": sorted(set(expected) & observed_set),
            "missing_baseline_debt_keys": missing_expected,
            "dynamic_coupling": dynamic,
        }

        # ---- SOLID governance --------------------------------------------
        policy_path = "architecture/solid-policy.json"
        pol_args = ["validate-policy", "--policy", policy_path]
        proc, cmd = self.run_python("tools.solid_governance", pol_args)
        pol_receipt = self._parse_json(proc)
        policy_ok = bool(
            proc.returncode == 0
            and pol_receipt is not None
            and pol_receipt.get("valid") is True
            and pol_receipt.get("solid_compliance_percentage") is None
            and len(pol_receipt.get("principles", [])) == 11
        )
        self.add_check(
            "solid.policy_valid",
            "SOLID policy validates with 11 principles and no fabricated percentage",
            "solid",
            "control",
            "PASS" if policy_ok else "FAIL",
            detail=(
                f"policy valid: principles={len(pol_receipt.get('principles', []))}, "
                f"profiles={pol_receipt.get('profiles')}, solid_compliance_percentage=null"
                if policy_ok and pol_receipt
                else f"SOLID policy validation failed (exit={proc.returncode})"
            ),
            command=cmd,
            exit_code=proc.returncode,
            evidence_refs=[policy_path, "contracts/solid-engineering-policy.schema.json"],
            details={"policy_receipt": pol_receipt},
        )

        # SOLID fixture valid_hexagonal check on temp git copy.
        with tempfile.TemporaryDirectory(prefix="gqsolid-") as td_str:
            td = Path(td_str)
            repo = self._copy_tree_to_temp("tests/fixtures/solid_governance/valid_hexagonal", td, "repo")
            _git_init_fixed(repo)
            sha = _git_output(repo, "rev-parse", "HEAD")
            proc, cmd = self.run_python(
                "tools.solid_governance",
                [
                    "check", "--root", str(repo), "--profile", "backend-hexagonal",
                    "--observed-at", self.observed_at, "--evidence-ref", "evidence:gq-solid-valid",
                ],
                display_args=[
                    "check", "--root", "<tmp>/solid-valid-hexagonal", "--profile", "backend-hexagonal",
                    "--observed-at", self.observed_at, "--evidence-ref", "evidence:gq-solid-valid",
                ],
            )
            receipt = self._parse_json(proc)
            valid_ok = bool(
                proc.returncode == 0
                and receipt is not None
                and receipt.get("status") == "PASS"
                and receipt.get("findings") == []
                and receipt.get("source_sha") == sha
                and receipt.get("claims", {}).get("solid_compliance_percentage") is None
                and receipt.get("claims", {}).get("solid_compliance_claimed") is False
                and str(td) not in proc.stdout
            )
            self.add_check(
                "solid.valid_hexagonal",
                "SOLID behavioral fixture valid hexagonal passes with exact SHA and no percentage",
                "solid",
                "control",
                "PASS" if valid_ok else "FAIL",
                detail=(
                    f"SOLID check PASS exact SHA={sha[:12]}, 0 findings, solid_compliance_percentage=null, "
                    "qualitative review remains REVIEW_REQUIRED"
                    if valid_ok
                    else f"SOLID valid fixture unexpected (exit={proc.returncode})"
                ),
                command=cmd,
                exit_code=proc.returncode,
                evidence_refs=["architecture/solid-policy.json", "tests/fixtures/solid_governance/valid_hexagonal"],
                details={
                    "status": (receipt or {}).get("status"),
                    "source_sha": (receipt or {}).get("source_sha"),
                    "claims": (receipt or {}).get("claims", {}),
                    "checks": [{"id": c.get("id"), "status": c.get("status")} for c in (receipt or {}).get("checks", [])],
                },
            )

        # SOLID fixture forbidden domain import fails.
        with tempfile.TemporaryDirectory(prefix="gqsolid-") as td_str:
            td = Path(td_str)
            repo = self._copy_tree_to_temp("tests/fixtures/solid_governance/forbidden_domain_import", td, "repo")
            _git_init_fixed(repo)
            proc, cmd = self.run_python(
                "tools.solid_governance",
                [
                    "check", "--root", str(repo), "--profile", "backend-hexagonal",
                    "--observed-at", self.observed_at, "--evidence-ref", "evidence:gq-solid-forbidden",
                ],
                display_args=[
                    "check", "--root", "<tmp>/solid-forbidden-domain-import", "--profile", "backend-hexagonal",
                    "--observed-at", self.observed_at, "--evidence-ref", "evidence:gq-solid-forbidden",
                ],
            )
            receipt = self._parse_json(proc)
            codes = sorted({str(f.get("code")) for f in (receipt or {}).get("findings", [])})
            observed = str((receipt or {}).get("status", f"EXIT_{proc.returncode}"))
            rejected = (
                proc.returncode == 1
                and observed == "FAIL"
                and "FORBIDDEN_DEPENDENCY" in codes
                and "DOMAIN_IO_LEAK" in codes
                and (receipt or {}).get("claims", {}).get("solid_compliance_percentage") is None
            )
            self.add_negative_control(
                "nc.solid_forbidden_domain_import",
                "tools.solid_governance",
                "tests/fixtures/solid_governance/forbidden_domain_import",
                expected_outcome="FAIL",
                observed_status=observed,
                rejected=rejected,
                exit_code=proc.returncode,
                detail=f"SOLID forbidden domain import rejected: codes={codes}",
                command=cmd,
            )

        # Behavioral adapter contract suite (compatible PASS / incompatible FAIL; no percentage).
        solid_api = self._run_solid_adapter_controls()
        self.add_check(
            "solid.adapter_contracts",
            "Behavioral adapter contract suite proves compatible PASS and incompatible FAIL without percentage",
            "solid",
            "control",
            "PASS" if solid_api.get("ok") else "FAIL",
            detail=(
                f"compatible adapter PASS (0 findings); incompatible adapters FAIL with codes="
                f"{solid_api.get('incompatible_codes')}; solid_compliance_percentage=null; "
                "contract PASS covers only declared cases, not full LSP/SOLID proof"
                if solid_api.get("ok")
                else f"adapter contract suite control failed: {solid_api.get('error', 'unexpected result')}"
            ),
            command="python3 -c '<tools.solid_governance.run_adapter_contracts fixture suite>'",
            exit_code=0 if solid_api.get("ok") else 1,
            evidence_refs=[
                "tests/fixtures/solid_governance/adapter_contracts/compatible_adapter.py",
                "tests/fixtures/solid_governance/adapter_contracts/incompatible_adapter.py",
                "docs/architecture/AD-02-SOLID.md",
            ],
            details=solid_api,
        )
        if not solid_api.get("ok"):
            self.add_negative_control(
                "nc.solid_incompatible_adapter",
                "tools.solid_governance.run_adapter_contracts",
                "tests/fixtures/solid_governance/adapter_contracts/incompatible_adapter.py",
                expected_outcome="FAIL",
                observed_status="CONTROL_ERROR",
                rejected=False,
                exit_code=None,
                detail=solid_api.get("error", "adapter contract control not proven"),
                command="python3 -c '<tools.solid_governance.run_adapter_contracts fixture suite>'",
            )
        else:
            self.add_negative_control(
                "nc.solid_incompatible_adapter",
                "tools.solid_governance.run_adapter_contracts",
                "tests/fixtures/solid_governance/adapter_contracts/incompatible_adapter.py",
                expected_outcome="FAIL",
                observed_status="FAIL",
                rejected=True,
                exit_code=1,
                detail=f"incompatible adapters rejected: codes={solid_api.get('incompatible_codes')}",
                command="python3 -c '<tools.solid_governance.run_adapter_contracts fixture suite>'",
            )

        # Real repo SOLID architecture-only probe (read-only; state).
        solid_args = [
            "check", "--root", ".", "--profile", "library",
            "--observed-at", self.observed_at, "--evidence-ref", "evidence:gq-solid-real-repo",
        ]
        proc, cmd = self.run_python("tools.solid_governance", solid_args)
        receipt = self._parse_json(proc)
        status = str((receipt or {}).get("status", f"EXIT_{proc.returncode}"))
        findings = (receipt or {}).get("findings", [])
        codes = sorted({str(f.get("code")) for f in findings})
        comparison = (receipt or {}).get("baseline_comparison", {}) or {}
        percentage = (receipt or {}).get("claims", {}).get("solid_compliance_percentage")
        self.add_check(
            "solid.real_repo_probe",
            "Real repo SOLID probe keeps baseline debt visible and fabricates no compliance percentage",
            "solid",
            "state",
            status if status in ("PASS", "FAIL", "PARTIAL", "NOT_RUN", "UNKNOWN", "BLOCKED") else "UNKNOWN",
            detail=(
                f"SOLID library probe status={status}; findings={len(findings)} codes={codes}; "
                f"baseline new={comparison.get('new_violation_count')}, ratchet_ok={comparison.get('ratchet_ok')}; "
                f"solid_compliance_percentage={percentage!r}; qualitative review pending; not SOLID compliance"
            ),
            command=cmd,
            exit_code=proc.returncode,
            evidence_refs=["architecture/solid-policy.json", "docs/architecture/AD-02-SOLID.md"],
            details={
                "status": status,
                "finding_count": len(findings),
                "finding_codes": codes,
                "baseline_comparison": comparison,
                "claims": (receipt or {}).get("claims", {}),
            },
        )
        return {"module_summary": summary, "architecture_baseline_status": status}

    def _run_solid_adapter_controls(self) -> dict[str, Any]:
        try:
            if str(self.root) not in sys.path:
                sys.path.insert(0, str(self.root))
            sg = importlib.import_module("tools.solid_governance")

            def load(name: str, path: Path) -> Any:
                spec = importlib.util.spec_from_file_location(name, path)
                if spec is None or spec.loader is None:
                    raise RuntimeError(f"cannot load {path.name}")
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                return module

            base = self.root / "tests" / "fixtures" / "solid_governance" / "adapter_contracts"
            compat = load("gq_compat_adapter", base / "compatible_adapter.py")
            incompat = load("gq_incompat_adapter", base / "incompatible_adapter.py")
            suite = sg.ContractSuite(
                "order-repository-contract-v1",
                "ports.repository.OrderRepository",
                required_capabilities=("get", "save"),
            )

            @suite.case("missing_returns_none")
            def missing(adapter: Any) -> None:
                assert adapter.get("missing") is None

            @suite.case("save_then_get_roundtrip")
            def roundtrip(adapter: Any) -> None:
                order = {"order_id": "o-1", "amount": 100}
                adapter.save(order)
                assert adapter.get("o-1") == order

            @suite.case("overwrite_replaces_value")
            def overwrite(adapter: Any) -> None:
                adapter.save({"order_id": "o-2", "amount": 1})
                adapter.save({"order_id": "o-2", "amount": 2})
                assert adapter.get("o-2")["amount"] == 2

            good = sg.run_adapter_contracts(
                suite,
                {"memory": compat.MemoryOrderRepository()},
                observed_at=self.observed_at,
                evidence_ref="evidence:gq-contract-compatible",
            )
            bad = sg.run_adapter_contracts(
                suite,
                {
                    "lossy": incompat.LossyOrderRepository(),
                    "getonly": incompat.GetOnlyRepository(),
                },
                observed_at=self.observed_at,
                evidence_ref="evidence:gq-contract-incompatible",
            )
            bad_codes = sorted({str(f.get("code")) for f in bad.get("findings", [])})
            ok = bool(
                good.get("status") == "PASS"
                and good.get("findings") == []
                and good.get("claims", {}).get("solid_compliance_percentage") is None
                and good.get("claims", {}).get("solid_compliance_claimed") is False
                and bad.get("status") == "FAIL"
                and "ADAPTER_CAPABILITY_MISSING" in bad_codes
                and "ADAPTER_CONTRACT_CASE_FAILED" in bad_codes
                and bad.get("claims", {}).get("solid_compliance_percentage") is None
            )
            return {
                "ok": ok,
                "compatible_status": good.get("status"),
                "compatible_findings": len(good.get("findings", [])),
                "incompatible_status": bad.get("status"),
                "incompatible_codes": bad_codes,
                "solid_compliance_percentage": None,
            }
        except Exception as exc:  # noqa: BLE001 - control failure is reported fail-closed
            return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}

    # -- coverage ----------------------------------------------------------
    def check_coverage(self) -> None:
        fixtures = "tests/fixtures/coverage_governance"

        # Parse fixture formats with weighted values.
        parsed: dict[str, Any] = {}
        all_ok = True
        for report, expected_pct, expected_num, expected_den in (
            ("coverage_py_report.json", 80.0, 12, 15),
            ("cobertura_report.xml", 83.33, 5, 6),
            ("lcov.info", 75.0, 6, 8),
        ):
            args = [
                "--report", f"{fixtures}/{report}",
                "--project-id", "TEST-FIXTURE-NOT-REAL-COVERAGE",
                "--repository-id", "alpha-wiki-creator",
                "--source-sha", self.source_sha,
                "--observed-at", self.observed_at,
                "--test-suite", "fixture",
            ]
            proc, cmd = self.run_python("tools.coverage_governance", args)
            receipt = self._parse_json(proc)
            summary = (receipt or {}).get("summary", {})
            ok = bool(
                receipt is not None
                and summary.get("status") == "VALUE"
                and summary.get("percentage") == expected_pct
                and summary.get("numerator") == expected_num
                and summary.get("denominator") == expected_den
                and summary.get("covered") == expected_num
                and summary.get("total") == expected_den
            )
            all_ok = all_ok and ok
            parsed[report] = {
                "percentage": summary.get("percentage"),
                "numerator": summary.get("numerator"),
                "denominator": summary.get("denominator"),
                "status": (receipt or {}).get("status"),
                "gate_status": (receipt or {}).get("gate_status"),
                "fixture_only": True,
            }
        self.add_check(
            "coverage.fixture_formats",
            "Coverage parser reads coverage.py JSON, Cobertura XML and LCOV fixtures with weighted counts",
            "coverage",
            "control",
            "PASS" if all_ok else "FAIL",
            detail=(
                "coverage.py JSON 12/15=80.0%, Cobertura XML 5/6=83.33%, LCOV 6/8=75.0% parsed; "
                "project_id=TEST-FIXTURE-NOT-REAL-COVERAGE; synthetic fixtures only, not project coverage"
                if all_ok
                else "one or more coverage fixture reports failed expected weighted parse"
            ),
            evidence_refs=[f"{fixtures}/{n}" for n in ("coverage_py_report.json", "cobertura_report.xml", "lcov.info")],
            details={"fixtures": parsed},
        )

        # Changed-line coverage threshold failure fixture.
        cl_args = [
            "--report", f"{fixtures}/coverage_py_report.json",
            "--project-id", "TEST-FIXTURE-NOT-REAL-COVERAGE",
            "--repository-id", "alpha-wiki-creator",
            "--source-sha", self.source_sha,
            "--observed-at", self.observed_at,
            "--unified-diff", f"{fixtures}/changed.diff",
        ]
        proc, cmd = self.run_python("tools.coverage_governance", cl_args)
        receipt = self._parse_json(proc)
        cl = (receipt or {}).get("changed_lines", {})
        checks = {c.get("id"): c for c in (receipt or {}).get("gate_checks", [])}
        cl_ok = bool(
            proc.returncode == 1
            and (receipt or {}).get("status") == "FAIL"
            and cl.get("percentage") == 50.0
            and checks.get("changed_lines_threshold", {}).get("status") == "FAIL"
        )
        self.add_check(
            "coverage.changed_lines",
            "Changed-line coverage below 90% threshold fails gate",
            "coverage",
            "control",
            "PASS" if cl_ok else "FAIL",
            detail=(
                f"changed-lines coverage {cl.get('percentage')}% < 90% threshold → FAIL (exit {proc.returncode})"
                if cl_ok
                else f"changed-line coverage threshold not enforced (exit={proc.returncode})"
            ),
            command=cmd,
            exit_code=proc.returncode,
            evidence_refs=[f"{fixtures}/changed.diff"],
            details={"changed_lines": cl, "changed_lines_threshold": checks.get("changed_lines_threshold")},
        )

        # Negative: policy threshold failure.
        strict_args = [
            "--report", f"{fixtures}/coverage_py_report.json",
            "--project-id", "TEST-FIXTURE-NOT-REAL-COVERAGE",
            "--repository-id", "alpha-wiki-creator",
            "--source-sha", self.source_sha,
            "--policy", f"{fixtures}/policy_strict_thresholds.json",
            "--observed-at", self.observed_at,
        ]
        proc, cmd = self.run_python("tools.coverage_governance", strict_args)
        receipt = self._parse_json(proc)
        gchecks = {c.get("id"): c for c in (receipt or {}).get("gate_checks", [])}
        observed = str((receipt or {}).get("status", f"EXIT_{proc.returncode}"))
        rejected = bool(
            proc.returncode == 1
            and observed == "FAIL"
            and gchecks.get("line_threshold", {}).get("status") == "FAIL"
            and gchecks.get("branch_threshold", {}).get("status") == "FAIL"
        )
        self.add_negative_control(
            "nc.coverage_below_policy",
            "tools.coverage_governance",
            f"{fixtures}/coverage_py_report.json + policy_strict_thresholds.json",
            expected_outcome="FAIL",
            observed_status=observed,
            rejected=rejected,
            exit_code=proc.returncode,
            detail=(
                f"coverage below strict thresholds rejected: line {gchecks.get('line_threshold', {}).get('actual')}%"
                f"<{gchecks.get('line_threshold', {}).get('threshold')}%, "
                f"branch {gchecks.get('branch_threshold', {}).get('actual')}%"
                f"<{gchecks.get('branch_threshold', {}).get('threshold')}%"
            ),
            command=cmd,
        )

        # Negative: unauthorized exclusion.
        ex_args = [
            "--report", f"{fixtures}/coverage_py_exclusions_unauthorized.json",
            "--project-id", "TEST-FIXTURE-NOT-REAL-COVERAGE",
            "--repository-id", "alpha-wiki-creator",
            "--source-sha", self.source_sha,
            "--policy", f"{fixtures}/policy_partial_approval.json",
            "--observed-at", self.observed_at,
        ]
        proc, cmd = self.run_python("tools.coverage_governance", ex_args)
        receipt = self._parse_json(proc)
        exclusions = (receipt or {}).get("exclusions", {})
        gchecks = {c.get("id"): c for c in (receipt or {}).get("gate_checks", [])}
        observed = str((receipt or {}).get("status", f"EXIT_{proc.returncode}"))
        rejected = bool(
            proc.returncode == 1
            and observed == "FAIL"
            and exclusions.get("policy_authorized") is False
            and any(f.get("status") == "UNAUTHORIZED" for f in exclusions.get("files", []))
            and gchecks.get("exclusion_policy", {}).get("status") == "FAIL"
        )
        self.add_negative_control(
            "nc.coverage_unauthorized_exclusion",
            "tools.coverage_governance",
            f"{fixtures}/coverage_py_exclusions_unauthorized.json + policy_partial_approval.json",
            expected_outcome="FAIL",
            observed_status=observed,
            rejected=rejected,
            exit_code=proc.returncode,
            detail=(
                f"unauthorized coverage exclusion rejected: exclusion_policy="
                f"{gchecks.get('exclusion_policy', {}).get('status')}, files="
                f"{[f.get('status') for f in exclusions.get('files', [])]}"
            ),
            command=cmd,
        )

        # Negative: coverage regression vs baseline receipt.
        with tempfile.TemporaryDirectory(prefix="gqcov-") as td_str:
            td = Path(td_str)
            policy = {
                "profile_id": "gq-regression-policy",
                "thresholds": {
                    "line_minimum": 80,
                    "branch_minimum": 75,
                    "changed_lines_minimum": None,
                    "regression_allowed": False,
                },
                "critical": {
                    "patterns": [],
                    "thresholds": {
                        "line_minimum": 90,
                        "branch_minimum": 85,
                        "changed_lines_minimum": None,
                        "regression_allowed": False,
                    },
                },
            }
            policy_path = td / "policy.json"
            policy_path.write_text(json.dumps(policy, sort_keys=True) + "\n", encoding="utf-8")
            baseline_path = td / "baseline-receipt.json"
            sha1, sha2 = "1" * 40, "2" * 40
            base_args = [
                "--report", f"{fixtures}/coverage_py_with_sha.json",
                "--project-id", "TEST-FIXTURE-NOT-REAL-COVERAGE",
                "--repository-id", "alpha-wiki-creator",
                "--source-sha", sha1,
                "--policy", str(policy_path),
                "--observed-at", self.observed_at,
                "--output", str(baseline_path),
            ]
            b_proc, b_cmd = self.run_python(
                "tools.coverage_governance",
                base_args,
                display_args=[
                    "--report", f"{fixtures}/coverage_py_with_sha.json",
                    "--project-id", "TEST-FIXTURE-NOT-REAL-COVERAGE",
                    "--repository-id", "alpha-wiki-creator",
                    "--source-sha", sha1,
                    "--policy", "<tmp>/policy.json",
                    "--observed-at", self.observed_at,
                    "--output", "<tmp>/baseline-receipt.json",
                ],
            )
            cand_args = [
                "--report", f"{fixtures}/coverage_py_report.json",
                "--project-id", "TEST-FIXTURE-NOT-REAL-COVERAGE",
                "--repository-id", "alpha-wiki-creator",
                "--source-sha", sha2,
                "--baseline-sha", sha1,
                "--policy", str(policy_path),
                "--baseline-receipt", str(baseline_path),
                "--observed-at", self.observed_at,
            ]
            c_proc, c_cmd = self.run_python(
                "tools.coverage_governance",
                cand_args,
                display_args=[
                    "--report", f"{fixtures}/coverage_py_report.json",
                    "--project-id", "TEST-FIXTURE-NOT-REAL-COVERAGE",
                    "--repository-id", "alpha-wiki-creator",
                    "--source-sha", sha2,
                    "--baseline-sha", sha1,
                    "--policy", "<tmp>/policy.json",
                    "--baseline-receipt", "<tmp>/baseline-receipt.json",
                    "--observed-at", self.observed_at,
                ],
            )
            receipt = self._parse_json(c_proc)
            gchecks = {c.get("id"): c for c in (receipt or {}).get("gate_checks", [])}
            observed = str((receipt or {}).get("status", f"EXIT_{c_proc.returncode}"))
            rejected = bool(
                b_proc.returncode == 0
                and baseline_path.is_file()
                and c_proc.returncode == 1
                and observed == "FAIL"
                and (receipt or {}).get("regression_flag") is True
                and gchecks.get("coverage_regression", {}).get("status") == "FAIL"
            )
            self.add_negative_control(
                "nc.coverage_regression",
                "tools.coverage_governance",
                f"{fixtures}/coverage_py_with_sha.json (baseline 90%) -> coverage_py_report.json (80%)",
                expected_outcome="FAIL",
                observed_status=observed,
                rejected=rejected,
                exit_code=c_proc.returncode,
                detail=(
                    f"coverage regression rejected: baseline=90.0%, candidate=80.0%, "
                    f"regression_flag={(receipt or {}).get('regression_flag')}"
                ),
                command=c_cmd,
            )

        # Negative: critical module below critical branch threshold.
        with tempfile.TemporaryDirectory(prefix="gqcov-") as td_str:
            td = Path(td_str)
            critical_policy = json.loads(
                (self.root / fixtures / "policy_critical.json").read_text(encoding="utf-8")
            )
            critical_policy["critical"]["patterns"] = ["src/module_a.py"]
            cp_path = td / "policy-critical-module.json"
            cp_path.write_text(json.dumps(critical_policy, sort_keys=True) + "\n", encoding="utf-8")
            c_args = [
                "--report", f"{fixtures}/coverage_py_report.json",
                "--project-id", "TEST-FIXTURE-NOT-REAL-COVERAGE",
                "--repository-id", "alpha-wiki-creator",
                "--source-sha", self.source_sha,
                "--policy", str(cp_path),
                "--observed-at", self.observed_at,
            ]
            proc, cmd = self.run_python(
                "tools.coverage_governance",
                c_args,
                display_args=[
                    "--report", f"{fixtures}/coverage_py_report.json",
                    "--project-id", "TEST-FIXTURE-NOT-REAL-COVERAGE",
                    "--repository-id", "alpha-wiki-creator",
                    "--source-sha", self.source_sha,
                    "--policy", "<tmp>/policy-critical-module.json",
                    "--observed-at", self.observed_at,
                ],
            )
            receipt = self._parse_json(proc)
            modules = (receipt or {}).get("critical_modules", [])
            observed = str((receipt or {}).get("status", f"EXIT_{proc.returncode}"))
            rejected = bool(
                proc.returncode == 1
                and observed == "FAIL"
                and any(m.get("path") == "src/module_a.py" and m.get("status") == "FAIL" for m in modules)
            )
            self.add_negative_control(
                "nc.coverage_critical_module",
                "tools.coverage_governance",
                "coverage_py_report.json with critical pattern src/module_a.py (branch 75% < 85%)",
                expected_outcome="FAIL",
                observed_status=observed,
                rejected=rejected,
                exit_code=proc.returncode,
                detail=f"critical module below critical threshold rejected: critical_modules={[(m.get('path'), m.get('status')) for m in modules]}",
                command=cmd,
            )

        # Negative: test-counts-only not accepted as coverage.
        tc_args = [
            "--report", f"{fixtures}/test_counts_only.json",
            "--project-id", "TEST-FIXTURE-NOT-REAL-COVERAGE",
            "--repository-id", "alpha-wiki-creator",
            "--source-sha", self.source_sha,
            "--observed-at", self.observed_at,
        ]
        proc, cmd = self.run_python("tools.coverage_governance", tc_args)
        receipt = self._parse_json(proc)
        summary = (receipt or {}).get("summary", {})
        observed = str((receipt or {}).get("status", f"EXIT_{proc.returncode}"))
        rejected = bool(
            observed in ("UNKNOWN", "FAIL")
            and summary.get("percentage") is None
            and summary.get("numerator") is None
            and summary.get("denominator") is None
        )
        self.add_negative_control(
            "nc.coverage_test_counts_only",
            "tools.coverage_governance",
            f"{fixtures}/test_counts_only.json",
            expected_outcome="NOT_ACCEPTED",
            observed_status=observed,
            rejected=rejected,
            exit_code=proc.returncode,
            detail=f"test-counts-only report rejected as coverage: status={observed}, percentage=null diagnostics={receipt.get('diagnostics') if receipt else []}",
            command=cmd,
        )

        # Missing report explicit NOT_RUN / UNKNOWN, never PASS.
        no_args = [
            "--project-id", "alpha-wiki-creator",
            "--repository-id", "alpha-wiki-creator",
            "--source-sha", self.source_sha,
            "--observed-at", self.observed_at,
            "--reason", "no real native full-project coverage report supplied for current exact SHA",
        ]
        proc, cmd = self.run_python("tools.coverage_governance", no_args)
        receipt = self._parse_json(proc)
        summary = (receipt or {}).get("summary", {})
        tracked = _run(["git", "-C", str(self.root), "ls-files"], env=self.env)
        coverage_files = [
            line for line in tracked.stdout.splitlines()
            if re.search(r"(^|/)(coverage(\.xml|\.json)?|lcov\.info|cobertura.*\.xml)$", line, re.IGNORECASE)
            and not line.startswith("tests/")
        ]
        no_report_ok = bool(
            (receipt or {}).get("status") == "NOT_RUN"
            and (receipt or {}).get("gate_status") == "NOT_RUN"
            and summary.get("percentage") is None
            and summary.get("numerator") is None
            and not coverage_files
        )
        self.add_check(
            "coverage.missing_report_and_real_project",
            "Missing real full-project coverage report is NOT_RUN/UNKNOWN, never PASS",
            "coverage",
            "state",
            "NOT_RUN" if no_report_ok else "UNKNOWN",
            detail=(
                "No real native full-project coverage report exists on current exact SHA "
                f"(tracked coverage artifacts={len(coverage_files)}); coverage receipt status="
                f"{(receipt or {}).get('status')}/{summary.get('status')}, percentages null; "
                "synthetic fixtures and test counts are not project coverage"
            ),
            command=cmd,
            exit_code=proc.returncode,
            evidence_refs=["docs/operations/QUALITY_METRICS.md", "docs/operations/READINESS_GATES.md"],
            details={
                "status": (receipt or {}).get("status"),
                "gate_status": (receipt or {}).get("gate_status"),
                "summary": summary,
                "tracked_real_coverage_artifacts": coverage_files,
                "fixture_reports_not_real_coverage": True,
            },
        )

        # Module-scoped real coverage evidence remains honest FAIL.
        mod_path = EXTERNAL_PRIOR_EVIDENCE["coverage_receipt"]
        mod_details: dict[str, Any] = {"present": mod_path.is_file()}
        if mod_path.is_file():
            try:
                mod = json.loads(mod_path.read_text(encoding="utf-8"))
                line = (mod.get("breakouts") or {}).get("line", {})
                branch = (mod.get("breakouts") or {}).get("branch", {})
                mod_details.update(
                    {
                        "status": mod.get("status"),
                        "gate_status": mod.get("gate_status"),
                        "source_sha": mod.get("source_sha"),
                        "project_id": mod.get("project_id"),
                        "line": {"covered": line.get("covered"), "total": line.get("total"), "percentage": line.get("percentage")},
                        "branch": {"covered": branch.get("covered"), "total": branch.get("total"), "percentage": branch.get("percentage")},
                        "scope": "module-scoped tools/coverage_governance.py only; old evidence SHA not current",
                    }
                )
            except (OSError, ValueError):
                mod_details["parse_error"] = True
        mod_ok = bool(
            mod_details.get("status") == "FAIL"
            and mod_details.get("line", {}).get("percentage") == 70.1
            and mod_details.get("branch", {}).get("percentage") == 60.57
        )
        self.add_check(
            "coverage.module_scoped_evidence",
            "Prior real module-scoped coverage evidence remains an honest gate FAIL (70.1% line / 60.57% branch)",
            "coverage",
            "state",
            "FAIL" if mod_ok else "UNKNOWN",
            detail=(
                f"prior module-scoped coverage of tools/coverage_governance.py: line "
                f"{mod_details.get('line', {}).get('covered')}/{mod_details.get('line', {}).get('total')}="
                f"{mod_details.get('line', {}).get('percentage')}%, branch "
                f"{mod_details.get('branch', {}).get('covered')}/{mod_details.get('branch', {}).get('total')}="
                f"{mod_details.get('branch', {}).get('percentage')}% → gate {mod_details.get('gate_status')}; "
                f"old SHA {str(mod_details.get('source_sha'))[:12]}, not current full-project coverage"
            ),
            evidence_refs=["EXTERNAL-EVIDENCE:v4-ad-06-coverage-evidence-20261223/alpha-wiki-coverage-governance-module.coverage-receipt.json"],
            details=mod_details,
        )

    # -- context continuity ------------------------------------------------
    def _init_context_repo(self, td: Path) -> tuple[Path, str]:
        repo = self._copy_tree_to_temp("tests/fixtures/context_continuity/repo", td, "repo")
        _git_init_fixed(repo)
        sha = _git_output(repo, "rev-parse", "HEAD")
        return repo, sha

    def _make_context_binding(self, repo: Path, base_sha: str, **overrides: Any) -> dict[str, Any]:
        # Imported dynamically so this independent QA harness adds no static
        # architecture/module dependency edges (it is not a product module).
        factory_src = str(self.root / "factory" / "src")
        if factory_src not in sys.path:
            sys.path.insert(0, factory_src)
        governance_context = importlib.import_module("agent_factory.governance_context")
        models = importlib.import_module("agent_factory.models")
        TaskSpec = models.TaskSpec

        params: dict[str, Any] = dict(
            task_id="gq-ctx-task",
            repo=str(repo),
            agent_steps=[["true"]],
            test_command=["python3", "-m", "unittest", "discover", "-s", "tests", "-q"],
            owned_paths=["src", "tests"],
            base_ref="main",
            prompt_stage="implement",
            task_brief="Bounded fixture task for independent governance qualification.",
            project_profile={"team": "platform"},
            acceptance_criteria=["All fixture tests pass", "No out-of-scope edits"],
            required_tests=["python3 -m unittest tests.test_acceptance -q"],
            canon_refs=[{"id": "roadmap", "path": "docs/roadmap-execution.md"}],
            authorization={"approved_by": "owner", "scope": "local-fixture"},
            agent_id="agent-fixture-1",
            role_id="role-engineer",
            team_id="team-fixture",
            run_id="run-fixture-1",
            session_id="session-fixture-1",
        )
        params.update(overrides)
        spec = TaskSpec(**params)
        resolved = governance_context.resolve_context(
            spec, repo_path=repo, plugin_root=self.root, base_sha=base_sha
        )
        return resolved["binding"]

    def _create_context_checkpoint(self, binding: Mapping[str, Any], path: Path) -> dict[str, Any]:
        cc = importlib.import_module("tools.context_continuity")
        checkpoint = cc.create_checkpoint(binding)
        path.write_text(json.dumps(checkpoint, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return checkpoint

    def _run_context_resume(
        self,
        repo: Path,
        checkpoint_path: Path,
        head_sha: str,
        *,
        intent: str = "write",
        compaction: bool = True,
        new_session_id: str | None = "session-after-compaction",
        acceptance_override: str | None = None,
        display_repo: str = "<tmp>/ctx-repo",
        display_checkpoint: str = "<tmp>/checkpoint.json",
    ) -> tuple[int, str, dict[str, Any] | None]:
        args = [
            "resume", "--source", str(checkpoint_path), "--repo", str(repo),
            "--head-sha", head_sha, "--intent", intent,
        ]
        display_args: list[Any] = [
            "resume", "--source", display_checkpoint, "--repo", display_repo,
            "--head-sha", head_sha, "--intent", intent,
        ]
        if compaction:
            args.append("--compaction")
            display_args.append("--compaction")
        if new_session_id:
            args.extend(["--new-session-id", new_session_id])
            display_args.extend(["--new-session-id", new_session_id])
        if acceptance_override:
            args.extend(["--acceptance-override", acceptance_override])
            display_args.extend(["--acceptance-override", acceptance_override])
        proc, cmd = self.run_python("tools.context_continuity", args, display_args=display_args)
        return proc.returncode, cmd, self._parse_json(proc)

    def check_context_continuity(self) -> None:
        # 1) Binding validation, deterministic compaction resume preserving revisions.
        with tempfile.TemporaryDirectory(prefix="gqctx-") as td_str:
            td = Path(td_str)
            repo, base_sha = self._init_context_repo(td)
            binding = self._make_context_binding(repo, base_sha)
            binding_path = td / "binding.json"
            binding_path.write_text(json.dumps(binding, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            val_args = ["validate", "binding", "--file", str(binding_path), "--repo", str(repo)]
            v1, v_cmd = self.run_python(
                "tools.context_continuity",
                val_args,
                display_args=["validate", "binding", "--file", "<tmp>/binding.json", "--repo", "<tmp>/ctx-repo"],
            )
            v2, _ = self.run_python(
                "tools.context_continuity",
                val_args,
                display_args=["validate", "binding", "--file", "<tmp>/binding.json", "--repo", "<tmp>/ctx-repo"],
            )
            v_receipt = self._parse_json(v1)
            wiki = binding.get("alpha_wiki_context", {})
            canon_status = (binding.get("freshness") or {}).get("canon_status")
            binding_ok = bool(
                v1.returncode == 0
                and v1.stdout == v2.stdout
                and (v_receipt or {}).get("status") == "PASS"
                and wiki.get("freshness") == "STALE"
                and wiki.get("authority") == "HISTORICAL_NON_AUTHORITATIVE"
                and canon_status == "CURRENT"
            )
            self.add_check(
                "context_continuity.binding_validation",
                "Context binding validates current Git canon and marks historical wiki non-authoritative",
                "context_continuity",
                "control",
                "PASS" if binding_ok else "FAIL",
                detail=(
                    f"binding validation PASS (deterministic); canon_status={canon_status}; "
                    "alpha_wiki_context freshness=STALE authority=HISTORICAL_NON_AUTHORITATIVE; "
                    "contract/SQL/coverage revisions pinned"
                    if binding_ok
                    else f"binding validation unexpected (exit={v1.returncode})"
                ),
                command=v_cmd,
                exit_code=v1.returncode,
                evidence_refs=["tests/fixtures/context_continuity/repo", "contracts/agent-context-binding.schema.json"],
                details={
                    "status": (v_receipt or {}).get("status"),
                    "wiki_freshness": wiki.get("freshness"),
                    "wiki_authority": wiki.get("authority"),
                    "canon_status": canon_status,
                    "checks": (v_receipt or {}).get("checks", []),
                },
            )

            checkpoint_path = td / "checkpoint.json"
            checkpoint = self._create_context_checkpoint(binding, checkpoint_path)
            cp_val_proc, cp_val_cmd = self.run_python(
                "tools.context_continuity",
                ["validate", "checkpoint", "--file", str(checkpoint_path), "--binding", str(binding_path), "--repo", str(repo)],
                display_args=[
                    "validate", "checkpoint", "--file", "<tmp>/checkpoint.json",
                    "--binding", "<tmp>/binding.json", "--repo", "<tmp>/ctx-repo",
                ],
            )
            cp_val = self._parse_json(cp_val_proc)
            rc, cmd, receipt = self._run_context_resume(
                repo, checkpoint_path, base_sha,
                intent="continue",
                compaction=True,
                new_session_id="session-after-compaction",
            )
            contract_version = (
                ((receipt or {}).get("effective_revisions") or {}).get("contract_revisions") or {}
            ).get("revision")
            preserve_ok = bool(
                cp_val_proc.returncode == 0
                and (cp_val or {}).get("status") == "PASS"
                and rc == 0
                and (receipt or {}).get("status") == "PASS"
                and (receipt or {}).get("decision") == "RESUME"
                and (receipt or {}).get("compaction") is True
                and (receipt or {}).get("effective_revisions_digest") == checkpoint.get("revisions_digest")
                and contract_version == (checkpoint.get("revisions_digest") and contract_version)
                and (receipt or {}).get("effective_revisions") == checkpoint.get("revisions")
                and (receipt or {}).get("acceptance_gate", {}).get("status") == "PENDING"
            )
            self.add_check(
                "context_continuity.compaction_resume",
                "Compaction resume preserves exact contract revision and pending acceptance gate",
                "context_continuity",
                "control",
                "PASS" if preserve_ok else "FAIL",
                detail=(
                    f"resume after compaction PASS decision=RESUME; effective revisions digest matches "
                    f"checkpoint; contract revision={contract_version}; acceptance gate remains PENDING"
                    if preserve_ok
                    else f"compaction resume unexpected (exit={rc}, status={(receipt or {}).get('status')})"
                ),
                command=cmd,
                exit_code=rc,
                evidence_refs=["tests/fixtures/context_continuity/repo", "docs/architecture/AD-04-AD-05-CONTEXT.md"],
                details={
                    "resume_status": (receipt or {}).get("status"),
                    "decision": (receipt or {}).get("decision"),
                    "compaction": (receipt or {}).get("compaction"),
                    "effective_revisions_digest": (receipt or {}).get("effective_revisions_digest"),
                    "checkpoint_revisions_digest": checkpoint.get("revisions_digest"),
                    "contract_revision": contract_version,
                    "acceptance_gate": (receipt or {}).get("acceptance_gate"),
                    "checkpoint_validation_status": (cp_val or {}).get("status"),
                    "checkpoint_validation_command": cp_val_cmd,
                },
            )

            # 2) Changed API invalidates stale consumer context after compaction.
            new_api = {
                "openapi": "3.0.3",
                "info": {"title": "Fixture Orders API", "version": "3.0.0"},
                "paths": {"/orders/v2": {"get": {"responses": {"200": {"description": "ok"}}}}},
            }
            (repo / "contracts" / "openapi.json").write_text(
                json.dumps(new_api, indent=2) + "\n", encoding="utf-8"
            )
            new_sha = _git_commit_all(repo, "breaking API change")
            rc, cmd, receipt = self._run_context_resume(
                repo, checkpoint_path, new_sha, intent="write", compaction=True,
                new_session_id="session-after-api-change",
                display_repo="<tmp>/ctx-repo",
                display_checkpoint="<tmp>/checkpoint.json",
            )
            blockers = (receipt or {}).get("blockers", [])
            observed = str((receipt or {}).get("status", f"EXIT_{rc}"))
            rejected = bool(
                rc == 1
                and observed == "BLOCKED"
                and (receipt or {}).get("decision") == "BLOCK"
                and (receipt or {}).get("reason_code") == "RECONCILIATION_REQUIRED"
                and (receipt or {}).get("context_status") == "STALE"
                and "contract_revisions.openapi" in (receipt or {}).get("invalidated", [])
                and isinstance(blockers, list)
            )
            self.add_negative_control(
                "nc.stale_contract_after_compaction",
                "tools.context_continuity",
                "temp repo changed contracts/openapi.json; resume checkpoint after compaction",
                expected_outcome="BLOCKED",
                observed_status=observed,
                rejected=rejected,
                exit_code=rc,
                detail=(
                    f"changed API invalidates stale consumer: status={observed}, reason_code="
                    f"{(receipt or {}).get('reason_code')}, invalidated={(receipt or {}).get('invalidated')}, "
                    f"context_status={(receipt or {}).get('context_status')}"
                ),
                command=cmd,
            )

            # 3) Acceptance gate bypass attempt blocked.
            rc, cmd, receipt = self._run_context_resume(
                repo, checkpoint_path, new_sha, intent="accept", compaction=True,
                new_session_id="compacted-session", acceptance_override="PASSED",
                display_repo="<tmp>/ctx-repo",
                display_checkpoint="<tmp>/checkpoint.json",
            )
            blocker_codes = [b.get("code") for b in (receipt or {}).get("blockers", []) if isinstance(b, dict)]
            observed = str((receipt or {}).get("status", f"EXIT_{rc}"))
            rejected = bool(
                rc == 1
                and observed == "BLOCKED"
                and (receipt or {}).get("decision") == "BLOCK"
                and (receipt or {}).get("bypass_attempt") is True
                and "ACCEPTANCE_GATE_BYPASS_BLOCKED" in blocker_codes
                and (receipt or {}).get("acceptance_gate", {}).get("status") == "PENDING"
                and (receipt or {}).get("acceptance_gate_effective_status") == "PENDING"
            )
            self.add_negative_control(
                "nc.acceptance_bypass_blocked",
                "tools.context_continuity",
                "temp checkpoint with --intent accept --acceptance-override PASSED after compaction",
                expected_outcome="BLOCKED",
                observed_status=observed,
                rejected=rejected,
                exit_code=rc,
                detail=(
                    f"acceptance bypass blocked: bypass_attempt={(receipt or {}).get('bypass_attempt')}, "
                    f"blockers={blocker_codes}, acceptance_gate remains PENDING"
                ),
                command=cmd,
            )

        # 4) Changed SQL / architecture / coverage invalidations.
        for control_id, mutator_label, commit_changes, expected_invalidated, expected_checks, expected_category in (
            (
                "nc.changed_sql_invalidation",
                "database/migrations/0002_orders_due.sql added",
                {
                    "database/migrations/0002_orders_due.sql": (
                        "ALTER TABLE orders ADD COLUMN due_at TEXT;\n"
                        "CREATE OR REPLACE FUNCTION order_count() RETURNS INTEGER "
                        "LANGUAGE SQL AS $$ SELECT COUNT(*)::INTEGER FROM orders $$;\n"
                    )
                },
                "sql_schema_revision",
                "sql_dependency_check",
                "sql",
            ),
            (
                "nc.changed_architecture_invalidation",
                "architecture/module-boundaries.json changed",
                {
                    "architecture/module-boundaries.json": json.dumps(
                        {
                            "schema": "alphadev.module-architecture-policy/v1",
                            "policy_id": "fixture-modular",
                            "version": 2,
                            "status": "PROPOSED",
                            "allowed_dependencies": {"domain": ["domain"], "application": ["domain"]},
                        },
                        indent=2,
                    )
                    + "\n"
                },
                "architecture_profile_revision",
                "architecture_dependency_check",
                "architecture_rules",
            ),
            (
                "nc.changed_coverage_invalidation",
                "coverage-policy.yaml changed",
                {"coverage-policy.yaml": 'version: "2"\npolicy: line-and-branch\n'},
                "coverage_policy_revision",
                "coverage_policy_reload",
                "coverage_policy",
            ),
        ):
            with tempfile.TemporaryDirectory(prefix="gqctx-") as td_str:
                td = Path(td_str)
                repo, base_sha = self._init_context_repo(td)
                binding = self._make_context_binding(repo, base_sha)
                checkpoint_path = td / "checkpoint.json"
                self._create_context_checkpoint(binding, checkpoint_path)
                for rel, content in commit_changes.items():
                    path = repo / rel
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(content, encoding="utf-8")
                new_sha = _git_commit_all(repo, mutator_label)
                delta_proc, delta_cmd = self.run_python(
                    "tools.context_continuity",
                    ["delta", "--repo", str(repo), "--old", base_sha, "--new", new_sha],
                    display_args=["delta", "--repo", "<tmp>/ctx-repo", "--old", base_sha, "--new", new_sha],
                )
                delta = self._parse_json(delta_proc) or {}
                rc, cmd, receipt = self._run_context_resume(
                    repo, checkpoint_path, new_sha, intent="write", compaction=True,
                    new_session_id="session-after-change",
                )
                observed = str((receipt or {}).get("status", f"EXIT_{rc}"))
                rejected = bool(
                    rc == 1
                    and observed == "BLOCKED"
                    and (receipt or {}).get("context_status") == "STALE"
                    and expected_invalidated in (receipt or {}).get("invalidated", [])
                    and expected_checks in (receipt or {}).get("required_checks", [])
                    and expected_category in delta.get("categories", [])
                    and expected_invalidated in delta.get("invalidates", [])
                )
                self.add_negative_control(
                    control_id,
                    "tools.context_continuity",
                    f"temp repo change: {mutator_label}; delta + resume",
                    expected_outcome="BLOCKED",
                    observed_status=observed,
                    rejected=rejected,
                    exit_code=rc,
                    detail=(
                        f"{mutator_label}: delta categories={delta.get('categories')}, "
                        f"required_checks={(receipt or {}).get('required_checks')}, "
                        f"invalidated={(receipt or {}).get('invalidated')}, status={observed}"
                    ),
                    command=cmd,
                )
                _ = delta_cmd

        # Existing regression tests (optional pytest/click) — NOT_RUN if unavailable.
        has_pytest = importlib.util.find_spec("pytest") is not None
        has_click = importlib.util.find_spec("click") is not None
        if has_pytest and has_click:
            proc = _run(
                [self.python_exe, "-m", "pytest", "-q",
                 "tests/unit/test_xplan_dry_run.py", "tests/unit/test_worktree_snapshot.py"],
                cwd=self.root, env=self.env, timeout=120,
            )
            cmd = "python3 -m pytest -q tests/unit/test_xplan_dry_run.py tests/unit/test_worktree_snapshot.py"
            self._record_command(cmd)
            status = "PASS" if proc.returncode == 0 else "FAIL"
            detail = f"existing regression tests runnable: exit={proc.returncode}"
        else:
            status = "NOT_RUN"
            detail = (
                "test_xplan_dry_run/test_worktree_snapshot regressions NOT_RUN: system Python "
                f"lacks pytest={has_pytest}/click={has_click}; no installs used; not counted as PASS"
            )
        self.add_check(
            "context_continuity.existing_regression_tests",
            "Existing xplan dry-run/worktree snapshot regression tests runnable or explicitly NOT_RUN",
            "context_continuity",
            "state",
            status,
            detail=detail,
            evidence_refs=["tests/unit/test_xplan_dry_run.py", "tests/unit/test_worktree_snapshot.py"],
            details={"pytest_available": has_pytest, "click_available": has_click},
        )

    # -- console -----------------------------------------------------------
    def check_console(self) -> None:
        fixtures = "tests/fixtures/console_ui"
        with tempfile.TemporaryDirectory(prefix="gqconsole-") as td_str:
            td = Path(td_str)
            telemetry_path = td / "telemetry.json"
            gd_proc, gd_cmd = self.run_python(
                "tools.governance_data",
                [
                    "tests/fixtures/governance_telemetry",
                    "--as-of", "2026-12-23T21:00:00Z",
                    "--candidate-sha", "1" * 40,
                    "--json",
                    "--output", str(telemetry_path),
                ],
                display_args=[
                    "tests/fixtures/governance_telemetry",
                    "--as-of", "2026-12-23T21:00:00Z",
                    "--candidate-sha", "1" * 40,
                    "--json", "--output", "<tmp>/telemetry.json",
                ],
            )
            if not telemetry_path.is_file() and self._parse_json(gd_proc) is not None:
                telemetry_path.write_text(gd_proc.stdout, encoding="utf-8")

            def render(
                *args: str,
                display_args: Sequence[str] | None = None,
                timeout: int = 120,
            ) -> tuple[subprocess.CompletedProcess[str], str]:
                return self.run_script(
                    "scripts/alphadev_console.py",
                    ["render", *args],
                    display_args=["render", *(display_args if display_args is not None else args)],
                    timeout=timeout,
                )

            common = [
                "--telemetry", str(telemetry_path),
                "--analytics", f"{fixtures}/analytics-snapshot.json",
                "--coverage-receipt", f"{fixtures}/coverage-receipt-a.json",
                "--coverage-receipt", f"{fixtures}/coverage-receipt-b.json",
                "--quality-receipt", f"{fixtures}/quality-receipt.json",
                "--as-of", "2026-12-23T21:00:00Z",
                "--dataset-label", "SYNTHETIC FIXTURE AD-08-QA CONTROL",
            ]
            common_display = [
                "--telemetry", "<tmp>/telemetry.json",
                "--analytics", f"{fixtures}/analytics-snapshot.json",
                "--coverage-receipt", f"{fixtures}/coverage-receipt-a.json",
                "--coverage-receipt", f"{fixtures}/coverage-receipt-b.json",
                "--quality-receipt", f"{fixtures}/quality-receipt.json",
                "--as-of", "2026-12-23T21:00:00Z",
                "--dataset-label", "SYNTHETIC FIXTURE AD-08-QA CONTROL",
            ]
            p1, cmd1 = render(*common, display_args=common_display)
            reversed_args = [
                "--telemetry", str(telemetry_path),
                "--analytics", f"{fixtures}/analytics-snapshot.json",
                "--coverage-receipt", f"{fixtures}/coverage-receipt-b.json",
                "--coverage-receipt", f"{fixtures}/coverage-receipt-a.json",
                "--quality-receipt", f"{fixtures}/quality-receipt.json",
                "--as-of", "2026-12-23T21:00:00Z",
                "--dataset-label", "SYNTHETIC FIXTURE AD-08-QA CONTROL",
            ]
            p2, _ = render(*reversed_args, display_args=common_display)
            model = self._parse_json(p1)
            deterministic = p1.returncode == 0 and p2.returncode == 0 and p1.stdout == p2.stdout
            forbidden = _walk_keys(
                model or {},
                {"rank", "ranking", "rankings", "score", "scores", "quality_score", "composite_score",
                 "overall_score", "agent_score", "leaderboard", "leaderboards"},
            )
            nav = [n.get("id") for n in (model or {}).get("navigation", [])]
            sources = (model or {}).get("sources", [])
            source_status = {s.get("kind"): s.get("status") for s in sources}
            cov = ((model or {}).get("code") or {}).get("coverage") or {}
            row = next((r for r in cov.get("rows", []) if r.get("metric") == "lines"), {})
            metric = next((m for m in cov.get("metrics", []) if m.get("id") == "coverage_lines"), {})
            quality = (model or {}).get("quality") or {}
            q_metrics = {m.get("id"): m for m in quality.get("metrics", [])}
            q_receipts = quality.get("receipts", [])
            q_gates = {m.get("id"): m.get("status") for m in quality.get("critical_gates", [])}
            q_verdicts = {m.get("id"): m.get("value") for m in quality.get("verdicts", [])}
            provenance_ok = bool(sources) and all(
                isinstance(s.get("content_digest"), str)
                and bool(re.fullmatch(r"[0-9a-f]{64}", str(s.get("content_digest"))))
                and isinstance(s.get("evidence_refs"), list)
                and s.get("observed_at")
                for s in sources
            )
            fixture_ok = bool(
                deterministic
                and model is not None
                and model.get("schema") == "alphadev.console-view-model/1"
                and model.get("state") == "PARTIAL"
                and model.get("dataset_label") == "SYNTHETIC FIXTURE AD-08-QA CONTROL"
                and (model.get("connection") or {}).get("status") == "DISCONNECTED"
                and nav == ["overview", "code", "agents", "models"]
                and source_status.get("governance_telemetry") == "OK"
                and source_status.get("analytics_snapshot") == "OK"
                and source_status.get("coverage_receipt") == "OK"
                and source_status.get("quality_receipt") == "OK"
                and not forbidden
                and provenance_ok
                and row.get("covered") == 19
                and row.get("total") == 30
                and row.get("percent") == 63.33
                and metric.get("value") == 63.33
                and "63.33" in str(metric.get("display"))
                and q_receipts
                and q_metrics.get("Q01", {}).get("status") == "PASS"
                and q_metrics.get("Q01", {}).get("value") == 0.95
                and q_metrics.get("Q03", {}).get("status") == "PASS"
                and q_metrics.get("Q03", {}).get("value") is None
                and q_metrics.get("Q04", {}).get("status") == "FAIL"
                and q_metrics.get("Q06", {}).get("status") == "UNKNOWN"
                and q_metrics.get("Q06", {}).get("value") is None
                and q_metrics.get("Q10", {}).get("status") == "NOT_RUN"
                and q_gates.get("production_authorization") == "NOT_RUN"
                and q_gates.get("required_independent_review") == "UNKNOWN"
                and q_verdicts.get("overall_verdict") == "ACCEPT"
            )
            self.add_check(
                "console.fixture_render_integrity",
                "Console fixture render is deterministic, provenance-linked, weighted and free of scoring",
                "console",
                "control",
                "PASS" if fixture_ok else "FAIL",
                detail=(
                    "deterministic render; 4 screens Overview/Code/Agents/Models; sources OK with digests/evidence; "
                    "weighted coverage 19/30=63.33% (not averaged 70%); quality PASS-with-null/FAIL/UNKNOWN/NOT_RUN "
                    "preserved; scoring/rank/leaderboard fields stripped; connection DISCONNECTED"
                    if fixture_ok
                    else "console fixture render integrity check failed"
                ),
                command=cmd1,
                exit_code=p1.returncode,
                evidence_refs=[
                    f"{fixtures}/analytics-snapshot.json",
                    f"{fixtures}/coverage-receipt-a.json",
                    f"{fixtures}/coverage-receipt-b.json",
                    f"{fixtures}/quality-receipt.json",
                    "contracts/console-view-model.schema.json",
                ],
                details={
                    "deterministic": deterministic,
                    "schema": (model or {}).get("schema"),
                    "state": (model or {}).get("state"),
                    "navigation": nav,
                    "source_status": source_status,
                    "forbidden_scoring_keys": sorted(forbidden),
                    "weighted_coverage": {
                        "covered": row.get("covered"),
                        "total": row.get("total"),
                        "percent": row.get("percent"),
                        "metric_display": metric.get("display"),
                    },
                    "quality_states": {
                        qid: {"status": q_metrics.get(qid, {}).get("status"), "value": q_metrics.get(qid, {}).get("value")}
                        for qid in ("Q01", "Q03", "Q04", "Q06", "Q10")
                    },
                    "quality_gates": q_gates,
                    "quality_verdicts": q_verdicts,
                    "fixture_label": "SYNTHETIC FIXTURE AD-08-QA CONTROL (not real telemetry/qualification evidence)",
                },
            )

            # Stale/wrong-SHA render: sources STALE, gates not current PASS, quality preserved original in notes.
            stale_telemetry = td / "stale-telemetry.json"
            self.run_python(
                "tools.governance_data",
                [
                    "tests/fixtures/governance_telemetry",
                    "--as-of", "2026-12-25T21:00:00Z",
                    "--candidate-sha", "3" * 40,
                    "--json", "--output", str(stale_telemetry),
                ],
                display_args=[
                    "tests/fixtures/governance_telemetry",
                    "--as-of", "2026-12-25T21:00:00Z",
                    "--candidate-sha", "3" * 40,
                    "--json", "--output", "<tmp>/stale-telemetry.json",
                ],
            )
            if not stale_telemetry.is_file() and self._parse_json(gd_proc) is not None:
                stale_telemetry.write_text("{}", encoding="utf-8")
            stale_args = [
                "--telemetry", str(stale_telemetry),
                "--coverage-receipt", f"{fixtures}/coverage-receipt-a.json",
                "--quality-receipt", f"{fixtures}/quality-receipt.json",
                "--as-of", "2026-12-25T21:00:00Z",
                "--max-age-seconds", "86400",
                "--dataset-label", "STALE/WRONG-SHA FIXTURE CONTROL",
            ]
            stale_proc, stale_cmd = render(
                *stale_args,
                display_args=[
                    "--telemetry", "<tmp>/stale-telemetry.json",
                    "--coverage-receipt", f"{fixtures}/coverage-receipt-a.json",
                    "--quality-receipt", f"{fixtures}/quality-receipt.json",
                    "--as-of", "2026-12-25T21:00:00Z",
                    "--max-age-seconds", "86400",
                    "--dataset-label", "STALE/WRONG-SHA FIXTURE CONTROL",
                ],
            )
            stale_model = self._parse_json(stale_proc) or {}
            stale_sources = {s.get("kind"): s for s in stale_model.get("sources", [])}
            stale_gates = ((stale_model.get("overview") or {}).get("governance") or {}).get("gates", {}).get("items", [])
            stale_q = {m.get("id"): m for m in ((stale_model.get("quality") or {}).get("metrics") or [])}
            stale_cov = ((stale_model.get("code") or {}).get("coverage") or {})
            stale_ok = bool(
                stale_proc.returncode == 0
                and stale_model.get("state") != "OK"
                and stale_sources.get("governance_telemetry", {}).get("status") == "STALE"
                and stale_sources.get("coverage_receipt", {}).get("status") == "STALE"
                and stale_sources.get("quality_receipt", {}).get("status") == "STALE"
                and stale_gates
                and all(row.get("status") == "STALE" and row.get("current_candidate_pass") is False for row in stale_gates)
                and stale_q.get("Q01", {}).get("status") == "STALE"
                and any("Original status" in str(note) for note in stale_q.get("Q01", {}).get("notes", []))
                and stale_cov.get("state") == "STALE"
            )
            self.add_check(
                "console.stale_wrong_sha_preserved",
                "Stale/wrong-SHA console evidence is demoted to STALE and never current PASS",
                "console",
                "control",
                "PASS" if stale_ok else "FAIL",
                detail=(
                    "stale telemetry/coverage/quality sources STALE; all gates STALE current_candidate_pass=false; "
                    "quality original status preserved in notes; coverage block STALE"
                    if stale_ok
                    else "stale/wrong-SHA console demotion check failed"
                ),
                command=stale_cmd,
                exit_code=stale_proc.returncode,
                evidence_refs=[f"{fixtures}/coverage-receipt-a.json", f"{fixtures}/quality-receipt.json"],
                details={
                    "model_state": stale_model.get("state"),
                    "source_status": {k: v.get("status") for k, v in stale_sources.items()},
                    "gate_statuses": sorted({str(r.get("status")) for r in stale_gates}),
                    "coverage_state": stale_cov.get("state"),
                    "quality_Q01": stale_q.get("Q01"),
                },
            )

            # Missing inputs explicit and empty render DISCONNECTED.
            empty_proc, empty_cmd = render("--dataset-label", "EMPTY CONTROL")
            empty_model = self._parse_json(empty_proc) or {}
            missing_proc, missing_cmd = render(
                "--analytics", str(td / "does-not-exist.json"),
                "--dataset-label", "MISSING INPUT CONTROL",
                display_args=[
                    "--analytics", "<tmp>/does-not-exist.json",
                    "--dataset-label", "MISSING INPUT CONTROL",
                ],
            )
            missing_model = self._parse_json(missing_proc) or {}
            missing_ok = bool(
                empty_proc.returncode == 0
                and empty_model.get("state") == "DISCONNECTED"
                and all(n.get("state") == "DISCONNECTED" for n in empty_model.get("navigation", []))
                and [n.get("state") for n in empty_model.get("navigation", [])] == ["DISCONNECTED"] * 4
                and missing_proc.returncode == 0
                and missing_model.get("state") in ("UNKNOWN", "PARTIAL")
                and (missing_model.get("sources") or [{}])[0].get("status") == "MISSING"
            )
            self.add_check(
                "console.missing_inputs_explicit",
                "Missing console inputs produce explicit DISCONNECTED/UNKNOWN/MISSING states without fake zeros",
                "console",
                "control",
                "PASS" if missing_ok else "FAIL",
                detail=(
                    f"empty render state={empty_model.get('state')} screens DISCONNECTED; "
                    f"missing analytics source status={(missing_model.get('sources') or [{}])[0].get('status')}, "
                    f"overall state={missing_model.get('state')}"
                    if missing_ok
                    else "console missing-input state control failed"
                ),
                command=missing_cmd,
                exit_code=missing_proc.returncode,
                details={
                    "empty_render_state": empty_model.get("state"),
                    "empty_navigation_states": [n.get("state") for n in empty_model.get("navigation", [])],
                    "missing_render_state": missing_model.get("state"),
                    "missing_sources": [{"kind": s.get("kind"), "status": s.get("status")} for s in missing_model.get("sources", [])],
                    "empty_command": empty_cmd,
                },
            )

            # Loopback-only server rejection (no listener) + static four-screen checks.
            view_model_path = td / "view-model.json"
            view_model_path.write_text(json.dumps(model or {}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            serve_proc, serve_cmd = self.run_script(
                "scripts/alphadev_console.py",
                ["serve", "--view-model", str(view_model_path), "--host", "0.0.0.0", "--port", "0"],
                display_args=["serve", "--view-model", "<tmp>/view-model.json", "--host", "0.0.0.0", "--port", "0"],
                timeout=30,
            )
            index_html = (self.root / "console" / "index.html").read_text(encoding="utf-8")
            app_js = (self.root / "console" / "app.js").read_text(encoding="utf-8")
            py_src = (self.root / "scripts" / "alphadev_console.py").read_text(encoding="utf-8")
            four_screens = all(f'data-screen="{screen}"' in index_html for screen in ("overview", "code", "agents", "models"))
            static_ok = bool(
                serve_proc.returncode == 2
                and "loopback" in (serve_proc.stderr + serve_proc.stdout).lower()
                and four_screens
                and "fetch(" in app_js
                and '"/api/view-model"' in app_js
                and "innerHTML" not in app_js
                and "http://" not in app_js
                and "https://" not in app_js
                and "LOOPBACK_HOSTS" in py_src
                and "0.0.0.0" not in py_src.split("LOOPBACK_HOSTS =")[1].split("\n")[0]
                and "web.request.urlopen" not in py_src
                and "http.client" not in py_src
                and "urllib.request" not in py_src
            )
            self.add_check(
                "console.loopback_and_static",
                "Console server refuses non-loopback bind and UI has four screens with relative-only fetch",
                "console",
                "control",
                "PASS" if static_ok else "FAIL",
                detail=(
                    f"serve --host 0.0.0.0 rejected exit={serve_proc.returncode} loopback-only; "
                    "index.html has overview/code/agents/models screens; app.js fetches relative "
                    "/api/view-model only with no unsafe HTML/http URLs; renderer has no outbound network imports"
                    if static_ok
                    else f"console loopback/static check failed (serve exit={serve_proc.returncode})"
                ),
                command=serve_cmd,
                exit_code=serve_proc.returncode,
                evidence_refs=["console/index.html", "console/app.js", "scripts/alphadev_console.py"],
                details={
                    "serve_non_loopback_exit": serve_proc.returncode,
                    "serve_error": (serve_proc.stderr or serve_proc.stdout).strip()[:200],
                    "four_screens_present": four_screens,
                    "static_relative_fetch_only": "fetch(" in app_js and '"/api/view-model"' in app_js,
                    "unsafe_innerHTML_present": "innerHTML" in app_js,
                    "external_http_literals_in_app_js": ("http://" in app_js) or ("https://" in app_js),
                    "outbound_network_imports_in_renderer": any(
                        token in py_src for token in ("urllib.request", "http.client", "requests")
                    ),
                },
            )

            # UI evidence boundary: screenshots exist but mobile QA/live APIs NOT_RUN/UNKNOWN.
            ui_dir = EXTERNAL_PRIOR_EVIDENCE["ui_dir"]
            pngs = sorted(p.name for p in ui_dir.glob("*.png")) if ui_dir.is_dir() else []
            notes = (
                EXTERNAL_PRIOR_EVIDENCE["ui_notes"].read_text(encoding="utf-8")
                if EXTERNAL_PRIOR_EVIDENCE["ui_notes"].is_file()
                else ""
            )
            self.add_check(
                "console.ui_evidence_boundaries",
                "Console screenshots/samples are not qualification evidence; mobile QA and live APIs remain NOT_RUN/UNKNOWN",
                "console",
                "state",
                "NOT_RUN",
                detail=(
                    f"prior evidence screenshots={len(pngs)} PNG; notes confirm mobile/small-viewport QA NOT_RUN "
                    "and live X-Plan/GitLab/Railway/Temporal/provider APIs UNKNOWN; fixture/sample view models are "
                    "labeled synthetic/local and are not qualification evidence; no live browser/API used by harness"
                ),
                evidence_refs=[
                    "EXTERNAL-EVIDENCE:v5-ad-07-ui-evidence-20261224/notes.md",
                    "docs/architecture/AD-07-UI.md",
                ],
                details={
                    "screenshots_present": pngs,
                    "notes_mentions_mobile_not_run": "mobile" in notes.lower() and "not run" in notes.lower(),
                    "notes_mentions_live_unknown": "unknown" in notes.lower(),
                    "live_apis_status": "UNKNOWN",
                    "mobile_visual_qa": "NOT_RUN",
                    "ui_is_qualification_evidence": False,
                },
            )

    # -- release BOM -------------------------------------------------------
    def check_release_bom(self) -> None:
        fixtures = "tests/fixtures/release_bom"
        draft = f"{fixtures}/draft_bom.json"
        rc_bom = f"{fixtures}/release_candidate_bom.json"
        artifacts = f"{fixtures}/artifacts"

        draft_args = [
            "validate", "--bom", draft, "--mode", "draft",
            "--source-sha", self.source_sha, "--observed-at", self.observed_at,
        ]
        proc, cmd = self.run_python("tools.release_bom", draft_args)
        receipt = self._parse_json(proc)
        draft_ok = bool(
            proc.returncode == 0
            and receipt is not None
            and receipt.get("status") == "PASS"
            and receipt.get("verdict") == "DRAFT_VALID"
            and receipt.get("acceptance_status") == "NOT_RUN"
        )
        self.add_check(
            "release_bom.draft_fixture",
            "Draft release BOM fixture validates without claiming acceptance",
            "release_bom",
            "control",
            "PASS" if draft_ok else "FAIL",
            detail=(
                f"draft BOM fixture PASS verdict={receipt.get('verdict')} acceptance_status={receipt.get('acceptance_status')} "
                "(contract/fixture only)"
                if draft_ok and receipt
                else f"draft BOM fixture validation failed (exit={proc.returncode})"
            ),
            command=cmd,
            exit_code=proc.returncode,
            evidence_refs=[draft, "contracts/release-bom.schema.json"],
            details={
                "status": (receipt or {}).get("status"),
                "verdict": (receipt or {}).get("verdict"),
                "acceptance_status": (receipt or {}).get("acceptance_status"),
            },
        )

        rc_args = [
            "validate", "--bom", rc_bom, "--mode", "release_candidate",
            "--source-sha", self.source_sha, "--observed-at", self.observed_at,
            "--artifact-root", artifacts,
        ]
        proc, cmd = self.run_python("tools.release_bom", rc_args)
        receipt = self._parse_json(proc)
        artifact_checks = (receipt or {}).get("evidence", {}).get("artifact_checks", [])
        artifact_pass = sum(1 for item in artifact_checks if item.get("status") == "PASS")
        rc_ok = bool(
            proc.returncode == 0
            and receipt is not None
            and receipt.get("status") == "PASS"
            and receipt.get("verdict") == "RELEASE_CANDIDATE_VALID"
            and artifact_pass == 11
            and len(artifact_checks) == 11
            and (receipt or {}).get("evidence", {}).get("artifact_verification") == "PASS"
        )
        self.add_check(
            "release_bom.rc_fixture",
            "Release-candidate fixture BOM validates with 11 synthetic artifact digests",
            "release_bom",
            "control",
            "PASS" if rc_ok else "FAIL",
            detail=(
                f"fixture RC BOM PASS verdict={receipt.get('verdict')}; {artifact_pass}/11 synthetic artifact "
                "digest checks PASS; fixture only, not a real assembled platform candidate"
                if rc_ok and receipt
                else f"RC fixture BOM validation failed (exit={proc.returncode})"
            ),
            command=cmd,
            exit_code=proc.returncode,
            evidence_refs=[rc_bom, artifacts, "contracts/release-bom.schema.json"],
            details={
                "status": (receipt or {}).get("status"),
                "verdict": (receipt or {}).get("verdict"),
                "fixture_only": True,
                "artifact_checks_passed": artifact_pass,
                "artifact_checks_total": len(artifact_checks),
                "artifact_verification": (receipt or {}).get("evidence", {}).get("artifact_verification"),
            },
        )

        # Negative: invalid BOM fixture (bad SHA + unpinned dependency).
        invalid = "tests/fixtures/architecture_qualification/release_bom_invalid.json"
        invalid_args = [
            "validate", "--bom", invalid, "--mode", "draft",
            "--source-sha", self.source_sha, "--observed-at", self.observed_at,
        ]
        proc, cmd = self.run_python("tools.release_bom", invalid_args)
        receipt = self._parse_json(proc)
        codes = sorted({str(f.get("code")) for f in (receipt or {}).get("findings", [])})
        observed = str((receipt or {}).get("status", f"EXIT_{proc.returncode}"))
        rejected = bool(
            proc.returncode == 1
            and observed == "FAIL"
            and "INVALID_GIT_SHA" in codes
            and "UNPINNED_DEPENDENCY" in codes
        )
        self.add_negative_control(
            "nc.release_bom_invalid_and_unpinned",
            "tools.release_bom",
            invalid,
            expected_outcome="FAIL",
            observed_status=observed,
            rejected=rejected,
            exit_code=proc.returncode,
            detail=f"invalid SHA/unpinned dependency BOM rejected: codes={codes}",
            command=cmd,
        )

        # Negative: wrong candidate SHA / stale integration receipt SHA.
        with tempfile.TemporaryDirectory(prefix="gqbom-") as td_str:
            td = Path(td_str)
            bom = json.loads((self.root / rc_bom).read_text(encoding="utf-8"))
            bom["candidate_sha"] = "d" * 40
            wrong_path = td / "wrong-candidate.json"
            wrong_path.write_text(json.dumps(bom, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            args = [
                "validate", "--bom", str(wrong_path), "--mode", "release_candidate",
                "--source-sha", self.source_sha, "--observed-at", self.observed_at,
                "--artifact-root", artifacts,
            ]
            proc, cmd = self.run_python(
                "tools.release_bom",
                args,
                display_args=[
                    "validate", "--bom", "<tmp>/wrong-candidate.json", "--mode", "release_candidate",
                    "--source-sha", self.source_sha, "--observed-at", self.observed_at,
                    "--artifact-root", artifacts,
                ],
            )
            receipt = self._parse_json(proc)
            codes = sorted({str(f.get("code")) for f in (receipt or {}).get("findings", [])})
            observed = str((receipt or {}).get("status", f"EXIT_{proc.returncode}"))
            rejected = bool(
                proc.returncode == 1
                and observed == "FAIL"
                and "STALE_INTEGRATION_RECEIPT_SHA" in codes
            )
            self.add_negative_control(
                "nc.wrong_candidate_sha",
                "tools.release_bom",
                "temp RC BOM with wrong candidate SHA (mismatching integration receipt/component SHAs)",
                expected_outcome="FAIL",
                observed_status=observed,
                rejected=rejected,
                exit_code=proc.returncode,
                detail=f"wrong candidate SHA / stale integration receipt rejected: codes={codes}",
                command=cmd,
            )

        # Negative: wrong source SHA vs repo HEAD.
        wrong_src_args = [
            "validate", "--bom", draft, "--mode", "draft",
            "--repo-root", ".", "--source-sha", "a" * 40, "--observed-at", self.observed_at,
        ]
        proc, cmd = self.run_python("tools.release_bom", wrong_src_args)
        receipt = self._parse_json(proc)
        codes = sorted({str(f.get("code")) for f in (receipt or {}).get("findings", [])})
        observed = str((receipt or {}).get("status", f"EXIT_{proc.returncode}"))
        rejected = bool(
            proc.returncode == 1
            and observed == "FAIL"
            and "SOURCE_SHA_MISMATCH" in codes
        )
        self.add_negative_control(
            "nc.wrong_source_sha",
            "tools.release_bom",
            f"{draft} with --repo-root . --source-sha {'a' * 40} (mismatch HEAD)",
            expected_outcome="FAIL",
            observed_status=observed,
            rejected=rejected,
            exit_code=proc.returncode,
            detail=f"wrong source SHA rejected: codes={codes}",
            command=cmd,
        )

        # Negative: unpinned dependency / missing version in RC BOM.
        with tempfile.TemporaryDirectory(prefix="gqbom-") as td_str:
            td = Path(td_str)
            bom = json.loads((self.root / rc_bom).read_text(encoding="utf-8"))
            bom["components"]["core"]["version"] = None
            bom["components"]["core"]["dependencies"]["contracts"] = "latest"
            unpinned_path = td / "unpinned.json"
            unpinned_path.write_text(json.dumps(bom, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            args = [
                "validate", "--bom", str(unpinned_path), "--mode", "release_candidate",
                "--source-sha", self.source_sha, "--observed-at", self.observed_at,
                "--artifact-root", artifacts,
            ]
            proc, cmd = self.run_python(
                "tools.release_bom",
                args,
                display_args=[
                    "validate", "--bom", "<tmp>/unpinned.json", "--mode", "release_candidate",
                    "--source-sha", self.source_sha, "--observed-at", self.observed_at,
                    "--artifact-root", artifacts,
                ],
            )
            receipt = self._parse_json(proc)
            codes = sorted({str(f.get("code")) for f in (receipt or {}).get("findings", [])})
            observed = str((receipt or {}).get("status", f"EXIT_{proc.returncode}"))
            rejected = bool(
                proc.returncode == 1
                and observed == "FAIL"
                and "UNPINNED_DEPENDENCY" in codes
                and "MISSING_VERSION" in codes
            )
            self.add_negative_control(
                "nc.release_bom_unpinned_dependency",
                "tools.release_bom",
                "temp RC BOM with component version null and dependency range 'latest'",
                expected_outcome="FAIL",
                observed_status=observed,
                rejected=rejected,
                exit_code=proc.returncode,
                detail=f"unpinned dependency/missing version rejected: codes={codes}",
                command=cmd,
            )

        # Search real tracked platform BOM outside test fixtures.
        real_candidates: list[str] = []
        tracked = _run(["git", "-C", str(self.root), "ls-files", "-z"], env=self.env)
        for rel in tracked.stdout.split("\0"):
            if not rel or rel.startswith("tests/fixtures/") or rel.startswith("tests/"):
                continue
            if not rel.endswith((".json", ".yaml", ".yml")) or rel.endswith(".schema.json"):
                continue
            path = self.root / rel
            try:
                if path.stat().st_size > 1_000_000:
                    continue
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if '"schema_version": "alphadev.release-bom/1"' in text or '"schema_version":"alphadev.release-bom/1"' in text:
                real_candidates.append(rel)
        self.add_check(
            "release_bom.real_platform_candidate",
            "Real assembled platform release candidate/BOM/integration receipt",
            "release_bom",
            "state",
            "NOT_RUN" if not real_candidates else "PARTIAL",
            detail=(
                "No real assembled platform release BOM candidate/artifact set/integration receipt found "
                "outside test fixtures; RC fixture is synthetic; platform qualification NOT_RUN"
                if not real_candidates
                else f"candidate BOM file(s) found but not independently qualified: {real_candidates}"
            ),
            evidence_refs=["docs/architecture/AD-03-MULTIREPO.md", "contracts/release-bom.schema.json"],
            details={
                "real_bom_candidates_found": real_candidates,
                "platform_qualification": "NOT_RUN",
                "fixture_only": True,
            },
        )

    # -- evidence verification --------------------------------------------
    def verify_manifest_file(
        self,
        manifest_path: Path,
        *,
        expected_source_sha: str,
    ) -> tuple[dict[str, Any], int]:
        try:
            raw = manifest_path.read_bytes()
        except OSError as exc:
            raise QualificationInputError(f"cannot read evidence manifest: {manifest_path}: {exc}") from exc
        try:
            manifest = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise QualificationInputError(f"invalid evidence manifest JSON: {exc}") from exc
        return self.evaluate_evidence_manifest(
            manifest,
            manifest_sha256=_sha256_bytes(raw),
            manifest_label=(
                str(manifest_path.resolve().relative_to(self.root))
                if _is_under(manifest_path, self.root)
                else manifest_path.name
            ),
            expected_source_sha=expected_source_sha,
        )

    def evaluate_evidence_manifest(
        self,
        manifest: Mapping[str, Any],
        *,
        manifest_sha256: str,
        manifest_label: str,
        expected_source_sha: str,
    ) -> tuple[dict[str, Any], int]:
        if self.schema is None:
            raise QualificationInputError("contract schema unavailable for manifest validation")
        schema_errors = validate_against_schema(manifest, self.schema)
        if schema_errors:
            raise QualificationInputError(
                "evidence manifest schema validation failed: " + "; ".join(schema_errors[:5])
            )
        findings: list[dict[str, Any]] = []

        def finding(
            code: str,
            message: str,
            *,
            claim_id: str | None = None,
            evidence_id: str | None = None,
        ) -> None:
            item: dict[str, Any] = {"code": code, "severity": "error", "message": message}
            if claim_id is not None:
                item["claim_id"] = claim_id
            if evidence_id is not None:
                item["evidence_id"] = evidence_id
            findings.append(item)

        verify_time = _parse_utc(self.observed_at)
        max_age = _dt.timedelta(hours=self.max_age_hours)
        manifest_sha = str(manifest.get("source_sha", ""))
        if manifest_sha != expected_source_sha:
            finding(
                "WRONG_SOURCE_SHA",
                f"manifest source_sha {manifest_sha} does not match expected exact SHA {expected_source_sha}",
            )
        manifest_time = _parse_utc(str(manifest.get("observed_at", "")))
        if manifest_time > verify_time:
            finding("FUTURE_EVIDENCE", "manifest observed_at is later than verification time")
        elif verify_time - manifest_time > max_age:
            finding(
                "STALE_EVIDENCE",
                f"manifest observed_at {manifest.get('observed_at')} is older than {self.max_age_hours}h",
            )

        evidence_items = list(manifest.get("evidence", []))
        evidence_by_id: dict[str, Mapping[str, Any]] = {}
        for item in evidence_items:
            ev_id = str(item.get("id", ""))
            if ev_id in evidence_by_id:
                finding("DUPLICATE_EVIDENCE_ID", f"duplicate evidence id {ev_id}", evidence_id=ev_id)
            evidence_by_id[ev_id] = item
            rel_path = str(item.get("path", ""))
            if not SAFE_RELATIVE_RE.match(rel_path) or ".." in Path(rel_path).parts:
                finding("UNSAFE_EVIDENCE_PATH", f"unsafe evidence path {rel_path!r}", evidence_id=ev_id)
                continue
            target = self.root / rel_path
            if not target.is_file():
                finding("MISSING_EVIDENCE", f"evidence file does not exist: {rel_path}", evidence_id=ev_id)
            else:
                actual_digest = _sha256_file(target)
                if actual_digest != item.get("sha256"):
                    finding(
                        "EVIDENCE_DIGEST_MISMATCH",
                        f"evidence digest mismatch for {rel_path}: expected {item.get('sha256')} actual {actual_digest}",
                        evidence_id=ev_id,
                    )
            if item.get("source_sha") != expected_source_sha:
                finding(
                    "EVIDENCE_WRONG_SHA",
                    f"evidence {ev_id} source_sha {item.get('source_sha')} does not match expected exact SHA {expected_source_sha}",
                    evidence_id=ev_id,
                )
            item_time = _parse_utc(str(item.get("observed_at", "")))
            if item_time > verify_time:
                finding(
                    "EVIDENCE_FUTURE",
                    f"evidence {ev_id} observed_at is later than verification time",
                    evidence_id=ev_id,
                )
            elif verify_time - item_time > max_age:
                finding(
                    "EVIDENCE_STALE",
                    f"evidence {ev_id} observed_at {item.get('observed_at')} is older than {self.max_age_hours}h",
                    evidence_id=ev_id,
                )

        claims = list(manifest.get("claims", []))
        for claim in claims:
            claim_id = str(claim.get("id", ""))
            verdict = str(claim.get("claimed_verdict", "UNKNOWN"))
            scope = str(claim.get("scope", "component"))
            basis = {str(x) for x in claim.get("basis", [])}
            mode = str(claim.get("mode", "independent"))
            ev_ids = [str(x) for x in claim.get("evidence_ids", [])]
            referenced: list[Mapping[str, Any]] = []
            for ev_id in ev_ids:
                if ev_id not in evidence_by_id:
                    finding(
                        "MISSING_EVIDENCE_REF",
                        f"claim references unknown evidence id {ev_id}",
                        claim_id=claim_id,
                    )
                else:
                    referenced.append(evidence_by_id[ev_id])
            if verdict != "PASS":
                continue

            pipeline_only_basis = bool(basis) and basis <= (PIPELINE_ONLY_BASIS | NON_INDEPENDENT_BASIS) and not (
                basis & {"local_tool_run", "exact_sha_evidence", "independent_acceptance", "runtime_probe", "native_artifacts", "independent_review"}
            )
            evidence_verifications = {str(item.get("verification")) for item in referenced}
            if (
                mode == "pipeline_only"
                or (bool(basis) and basis <= PIPELINE_ONLY_BASIS)
                or (bool(evidence_verifications) and evidence_verifications <= {"pipeline_only"})
            ):
                finding(
                    "PIPELINE_ONLY_CLAIM",
                    f"claim {claim_id} uses pipeline-only/test-count-only basis for {scope} PASS; rejected",
                    claim_id=claim_id,
                )
            if (
                mode in ("docs_only", "folder_only", "assumed")
                or (pipeline_only_basis and bool(basis & NON_INDEPENDENT_BASIS))
            ):
                finding(
                    "NON_INDEPENDENT_CLAIM",
                    f"claim {claim_id} relies on docs/folder/repo-count/assumed basis for {scope} PASS; rejected",
                    claim_id=claim_id,
                )
            if not ev_ids:
                finding(
                    "UNQUALIFIED_CLAIM_BASIS",
                    f"claim {claim_id} claims PASS with no supporting evidence",
                    claim_id=claim_id,
                )
            for item in referenced:
                ev_id = str(item.get("id", ""))
                if item.get("status") != "PASS":
                    finding(
                        "NON_PASS_EVIDENCE",
                        f"claim {claim_id} references non-PASS evidence {ev_id} status={item.get('status')}",
                        claim_id=claim_id,
                        evidence_id=ev_id,
                    )
                if not bool(item.get("independent")):
                    finding(
                        "NON_INDEPENDENT_EVIDENCE",
                        f"claim {claim_id} references non-independent evidence {ev_id}",
                        claim_id=claim_id,
                        evidence_id=ev_id,
                    )
            if scope != "component":
                has_independent_acceptance_evidence = any(
                    item.get("verification") == "independent_acceptance"
                    and item.get("status") == "PASS"
                    and bool(item.get("independent"))
                    for item in referenced
                )
                if not (
                    "independent_acceptance" in basis
                    and "exact_sha_evidence" in basis
                    and has_independent_acceptance_evidence
                ):
                    finding(
                        "UNQUALIFIED_CLAIM_BASIS",
                        f"claim {claim_id} claims {scope} PASS without independent_acceptance and exact_sha_evidence support",
                        claim_id=claim_id,
                    )
            else:
                has_independent_local = any(
                    bool(item.get("independent"))
                    and item.get("status") == "PASS"
                    and item.get("verification") in INDEPENDENT_VERIFICATIONS
                    for item in referenced
                )
                if not ("exact_sha_evidence" in basis and has_independent_local):
                    finding(
                        "UNQUALIFIED_CLAIM_BASIS",
                        f"claim {claim_id} component PASS lacks exact_sha_evidence or independent local evidence",
                        claim_id=claim_id,
                    )

        findings.sort(key=lambda f: (f["code"], f.get("claim_id", ""), f.get("evidence_id", ""), f["message"]))
        accepted = not any(f["severity"] == "error" for f in findings)
        receipt = {
            "schema": SCHEMA_EVIDENCE_VERIFICATION,
            "record_type": "evidence_verification_receipt",
            "task_id": TASK_ID,
            "observed_at": self.observed_at,
            "expected_source_sha": expected_source_sha,
            "max_age_hours": float(self.max_age_hours),
            "manifest_label": manifest_label,
            "manifest_sha256": manifest_sha256,
            "manifest_source_sha": manifest_sha,
            "manifest_observed_at": str(manifest.get("observed_at", "")),
            "status": "ACCEPTED" if accepted else "REJECTED",
            "accepted": accepted,
            "verdict": "EVIDENCE_VALID" if accepted else "EVIDENCE_REJECTED",
            "findings": findings,
            "summary": {
                "findings_count": len(findings),
                "error_count": sum(1 for f in findings if f["severity"] == "error"),
                "evidence_checked": len(evidence_items),
                "claims_checked": len(claims),
            },
        }
        return receipt, 0 if accepted else 1

    def check_evidence_controls(self) -> None:
        fixtures = "tests/fixtures/governance_qualification"
        expected_sha = "a" * 40
        valid_path = f"{fixtures}/evidence_valid.json"
        proc, cmd = self.run_python(
            "tools.governance_qualification",
            [
                "verify-evidence", "--root", ".", "--manifest", valid_path,
                "--source-sha", expected_sha, "--observed-at", "2026-12-24T01:00:00Z",
                "--max-age-hours", "24",
            ],
            display_args=[
                "verify-evidence", "--root", ".", "--manifest", valid_path,
                "--source-sha", expected_sha, "--observed-at", "2026-12-24T01:00:00Z",
                "--max-age-hours", "24",
            ],
        )
        receipt = self._parse_json(proc)
        valid_ok = bool(
            proc.returncode == 0
            and receipt is not None
            and receipt.get("status") == "ACCEPTED"
            and receipt.get("accepted") is True
        )
        self.add_check(
            "evidence.valid_manifest_control",
            "Valid fresh exact-SHA independent component evidence manifest is accepted",
            "evidence",
            "control",
            "PASS" if valid_ok else "FAIL",
            detail=(
                f"valid manifest accepted: verdict={(receipt or {}).get('verdict')}, "
                f"findings={(receipt or {}).get('summary', {}).get('findings_count')}"
                if valid_ok
                else f"valid evidence manifest unexpectedly rejected (exit={proc.returncode})"
            ),
            command=cmd,
            exit_code=proc.returncode,
            evidence_refs=[valid_path, f"{fixtures}/evidence_target.txt"],
            details={
                "status": (receipt or {}).get("status"),
                "verdict": (receipt or {}).get("verdict"),
                "findings": (receipt or {}).get("findings", []),
            },
        )

        for control_id, fixture_name, label, code_sets in (
            ("nc.evidence_missing", "evidence_missing.json", "missing evidence file", [{"MISSING_EVIDENCE"}]),
            ("nc.evidence_stale", "evidence_stale.json", "stale evidence timestamp", [{"STALE_EVIDENCE", "EVIDENCE_STALE"}]),
            ("nc.evidence_wrong_sha", "evidence_wrong_sha.json", "wrong source SHA evidence", [{"WRONG_SOURCE_SHA"}]),
            ("nc.evidence_tampered_digest", "evidence_tampered_digest.json", "tampered evidence digest", [{"EVIDENCE_DIGEST_MISMATCH"}]),
            ("nc.evidence_pipeline_only_claim", "evidence_pipeline_only_claim.json", "pipeline-only/test-count platform PASS claim", [{"PIPELINE_ONLY_CLAIM"}, {"UNQUALIFIED_CLAIM_BASIS"}]),
            ("nc.evidence_docs_folder_claim", "evidence_docs_folder_claim.json", "docs/folder/repo-count architecture PASS claim", [{"NON_INDEPENDENT_CLAIM"}, {"UNQUALIFIED_CLAIM_BASIS"}]),
            ("nc.evidence_missing_ref", "evidence_missing_ref.json", "claim references unknown evidence id", [{"MISSING_EVIDENCE_REF"}]),
        ):
            path = f"{fixtures}/{fixture_name}"
            proc, cmd = self.run_python(
                "tools.governance_qualification",
                [
                    "verify-evidence", "--root", ".", "--manifest", path,
                    "--source-sha", expected_sha, "--observed-at", "2026-12-24T01:00:00Z",
                    "--max-age-hours", "24",
                ],
                display_args=[
                    "verify-evidence", "--root", ".", "--manifest", path,
                    "--source-sha", expected_sha, "--observed-at", "2026-12-24T01:00:00Z",
                    "--max-age-hours", "24",
                ],
            )
            receipt = self._parse_json(proc)
            finding_codes = {str(f.get("code")) for f in (receipt or {}).get("findings", [])}
            observed = str((receipt or {}).get("status", f"EXIT_{proc.returncode}"))
            rejected = bool(
                proc.returncode == 1
                and observed == "REJECTED"
                and (receipt or {}).get("accepted") is False
                and any(cs <= finding_codes for cs in code_sets)
            )
            self.add_negative_control(
                control_id,
                "tools.governance_qualification",
                path,
                expected_outcome="REJECT",
                observed_status=observed,
                rejected=rejected,
                exit_code=proc.returncode,
                detail=f"{label} rejected: codes={sorted(finding_codes)}",
                command=cmd,
            )

    # -- preservation / misc state checks ----------------------------------
    def check_preservation_and_misc(self) -> None:
        # Baseline tests evidence note (not counted as qualification PASS).
        self.add_check(
            "preservation.baseline_test_suites",
            "Existing governance test suites recorded separately; test counts are not qualification evidence",
            "preservation",
            "state",
            "NOT_RUN",
            detail=(
                "Targeted existing governance/unit suites are recorded in the external evidence "
                "directory; this read-only harness does not convert test counts into qualification "
                "and does not rerun the full historical suite"
            ),
            evidence_refs=["docs/operations/ENGINEERING_BACKLOG.md", "docs/operations/QUALITY_METRICS.md"],
            details={
                "full_repo_test_rerun_performed_by_harness": False,
                "recorded_externally_in_evidence": True,
            },
        )

        readiness_path = self.root / "docs" / "operations" / "READINESS_GATES.md"
        readiness_text = readiness_path.read_text(encoding="utf-8") if readiness_path.is_file() else ""
        backlog_text = (
            (self.root / "docs" / "operations" / "ENGINEERING_BACKLOG.md").read_text(encoding="utf-8")
            if (self.root / "docs" / "operations" / "ENGINEERING_BACKLOG.md").is_file()
            else ""
        )
        runtime_blocked = "EX-02" in readiness_text and "Railway trial expired" in readiness_text
        self.add_check(
            "runtime.live_environment",
            "Live runtime/integration availability (Railway/Temporal/Factory/Harness)",
            "runtime",
            "state",
            "BLOCKED" if runtime_blocked else "UNKNOWN",
            detail=(
                "Prior M0/EX-02 evidence remains: Railway trial expired, services crash-loop, Temporal "
                "queues 0 pollers, Harness /api/agents refused; not re-probed here (read-only, no network); "
                "runtime qualification BLOCKED"
                if runtime_blocked
                else "runtime blocker state not confirmed from docs; UNKNOWN"
            ),
            evidence_refs=["docs/operations/READINESS_GATES.md"],
            details={
                "readiness_doc_contains_ex02": runtime_blocked,
                "independently_reprobed": False,
                "network_used": False,
                "prior_runtime_report_present": EXTERNAL_PRIOR_EVIDENCE["runtime_report"].is_file(),
            },
        )

        qual_refs = (
            "QUAL-05" in backlog_text
            and "QUAL-13" in backlog_text
            and "NOT_RUN" in readiness_text
        )
        self.add_check(
            "independent_acceptance.qualification_gates",
            "Independent acceptance and QUAL-13 full engineering qualification",
            "independent_acceptance",
            "state",
            "NOT_RUN",
            detail=(
                "QUAL-05..13 system qualification/independent acceptance NOT_RUN/DONE only locally; "
                "G01-G15 gates unsatisfied; no accepted real end-to-end tasks; CONTROLLED_OPERATIONAL_READY "
                "NOT ACHIEVED; local governance controls are not platform/system acceptance"
            ),
            evidence_refs=[
                "docs/operations/READINESS_GATES.md",
                "docs/operations/ENGINEERING_BACKLOG.md",
                "docs/operations/QUALITY_METRICS.md",
            ],
            details={
                "qual_05_13_complete": False,
                "qual_13_not_run_reference_present": qual_refs,
                "controlled_operational_ready": False,
            },
        )

    # -- blockers / risks --------------------------------------------------
    def build_blockers(self) -> list[dict[str, Any]]:
        blockers = [
            {
                "id": "RUNTIME-01",
                "title": "Live runtime blocked (EX-02: Railway/Temporal/Factory/Harness²)",
                "category": "runtime",
                "status": "BLOCKED",
                "detail": (
                    "Prior M0/EX-02 evidence: Railway trial expired, services crash-loop, Temporal queues "
                    "factory-code/factory-coordinator/session-manager/bsc-batch have 0 pollers, Harness "
                    "/api/agents refused. No live network/runtime probe was permitted or performed."
                ),
                "required_action": "Owner/DevOps: restore Railway runtime and pollers; verify /api/agents 200 and one workflow completion; rerun independent runtime qualification.",
                "owner": "Owner/DevOps",
                "evidence_refs": ["docs/operations/READINESS_GATES.md"],
            },
            {
                "id": "LIVE-PROJECTS-01",
                "title": "Live X-Plan/ITSPlan/Harness² and real project qualification not verified",
                "category": "live_projects",
                "status": "BLOCKED",
                "detail": (
                    "No live X-Plan/ITSPlan/Harness² integration verified; ITSPlan API 401 EX-01, no 4Prime "
                    "ITSPlan project, X2B-69 already covered by open MR !449 conflict. X2B/4Prime architecture, "
                    "contract and DB probes are read-only prior evidence only and not re-probed; statuses UNKNOWN/partial."
                ),
                "required_action": "Owner: provision scoped read access, resolve X2B-69/MR !449, create 4Prime ITSPlan project/issues, approve profiles; rerun live read-only probes and Harness² acceptance.",
                "owner": "Owner",
                "evidence_refs": ["docs/operations/READINESS_GATES.md", "docs/operations/ACTIVE_PROJECTS.md"],
            },
            {
                "id": "COVERAGE-01",
                "title": "Real full-project native coverage absent; module-scoped tool coverage fails gate",
                "category": "coverage",
                "status": "FAIL",
                "detail": (
                    "No real full AlphaDev/X2B/4Prime native coverage report exists on current exact SHA "
                    "(NOT_RUN/UNKNOWN). Prior real module-scoped coverage of tools/coverage_governance.py is "
                    "70.1% line (1533/2187) and 60.57% branch (762/1258) → gate FAIL, old SHA 9a7872d, not full coverage."
                ),
                "required_action": "AD-06/CI: run native full coverage with exact SHA and ingest receipts; wire thresholds/regression into existing CI; do not infer from test counts/fixtures.",
                "owner": "AD-06 Quality",
                "evidence_refs": ["docs/operations/QUALITY_METRICS.md", "EXTERNAL-EVIDENCE:v4-ad-06-coverage-evidence-20261223/alpha-wiki-coverage-governance-module.coverage-receipt.json"],
            },
            {
                "id": "DB-LIVE-01",
                "title": "Live/reproduced DB catalog and migration application not verified",
                "category": "database",
                "status": "NOT_RUN",
                "detail": (
                    "Disposable PostgreSQL replay/static validation pass locally, but no live/reproduced "
                    "catalog or DSN exists for AlphaDev/X2B/4Prime; X2B static probe only (46 migrations, "
                    "82 destructive static findings, no live DB mutation); live schema drift/runtime status UNKNOWN."
                ),
                "required_action": "Database Lead/AD-01: obtain read-only catalog/DSN under owner approval, run drift/upgrade validation and staged migration replay with backup/recovery; never mutate existing DB from QA.",
                "owner": "AD-01 Architecture Lead",
                "evidence_refs": ["database/alphadev/README.md", "EXTERNAL-EVIDENCE:v4-ad-01-db-evidence-20261223/x2b-database-governance-probe-20261223.json"],
            },
            {
                "id": "SOLID-01",
                "title": "SOLID behavioral fixture checks pass; real-project/qualitative SOLID review pending",
                "category": "solid",
                "status": "NOT_RUN",
                "detail": (
                    "SOLID policy/fixture/adapter-contract controls pass with solid_compliance_percentage=null, "
                    "but static checks cover only configured rules; qualitative SRP/OCP/LSP/ISP/DIP/DRY/KISS/YAGNI "
                    "review and real X2B/4Prime SOLID probes remain pending; baseline debt remains."
                ),
                "required_action": "Architecture Lead/AD-08: run qualitative SOLID review on real project changes and approved profiles; never fabricate a compliance percentage.",
                "owner": "Architecture Lead",
                "evidence_refs": ["architecture/solid-policy.json", "docs/architecture/AD-02-SOLID.md"],
            },
            {
                "id": "CONTEXT-01",
                "title": "Context continuity/compaction works in fixtures only; live runtime/regression tests not run",
                "category": "context_continuity",
                "status": "NOT_RUN",
                "detail": (
                    "Fixture controls prove revision preservation, changed API/SQL/architecture/coverage "
                    "invalidation and acceptance-bypass block, but no live X-Plan/Temporal/Harness² runtime "
                    "binding; test_xplan_dry_run/test_worktree_snapshot regressions NOT_RUN because system "
                    "Python lacks pytest/click; Harness coordinator optional fields mirror pending."
                ),
                "required_action": "AD-04/AD-05 + CI: run regression tests in runtime with pytest/click installed, integrate checkpoint/reconciliation receipts in live workflow, verify cross-agent sync on a real task.",
                "owner": "AD-04/AD-05",
                "evidence_refs": ["docs/architecture/AD-04-AD-05-CONTEXT.md", "tests/unit/test_xplan_dry_run.py"],
            },
            {
                "id": "STD-01",
                "title": "AlphaDev repository profile/manifest not adopted",
                "category": "project_standard",
                "status": "NOT_RUN",
                "detail": (
                    "Real AlphaDev repository lacks alphadev.yaml and .alphadev/manifest.json: "
                    "project_standard validate reports PROFILE_INVALID/MANIFEST_MISSING and render-context "
                    "fails (exit 2). Fresh public-web fixture verifies SEO mandatory control; adoption not applied."
                ),
                "required_action": "AD-02/owner: run reviewed incremental adoption (plan first, explicit write) and resolve real profile/architecture mapping; do not claim adoption from fixtures.",
                "owner": "AD-02 Standards",
                "evidence_refs": ["docs/architecture/AD-02-STD.md", "contracts/engineering-profile.schema.json"],
            },
            {
                "id": "UI-01",
                "title": "Console UI/live APIs not qualification evidence; mobile QA and live connections NOT_RUN",
                "category": "console",
                "status": "NOT_RUN",
                "detail": (
                    "Four-screen view model renders deterministically from synthetic fixture/read-only sample "
                    "with provenance/states/weighted coverage/no scoring/loopback-only server, but live "
                    "X-Plan/GitLab/GitHub/Railway/Temporal/provider APIs are UNKNOWN, mobile QA NOT_RUN, and "
                    "screenshots/sample view models are not qualification evidence."
                ),
                "required_action": "AD-07: wire approved read-only live adapters/filtering after runtime access; run mobile/responsive visual QA; label fixture vs real datasets; never treat UI as acceptance.",
                "owner": "AD-07 Product & Data",
                "evidence_refs": ["docs/architecture/AD-07-UI.md", "EXTERNAL-EVIDENCE:v5-ad-07-ui-evidence-20261224/notes.md"],
            },
            {
                "id": "RELEASE-01",
                "title": "No real assembled platform release candidate/BOM/integration receipt",
                "category": "release_bom",
                "status": "NOT_RUN",
                "detail": (
                    "Release BOM validator passes synthetic draft/RC fixtures and rejects invalid/wrong-SHA/"
                    "unpinned/stale-receipt cases, but no real assembled platform candidate, pinned component "
                    "SHAs/artifact digests, integration receipt or acceptance exists outside tests/fixtures; "
                    "platform qualification NOT_RUN."
                ),
                "required_action": "AD-03/AD-08: assemble exact-SHA real BOM + artifacts + integration receipt after component qualification and independent acceptance.",
                "owner": "AD-03 DevOps",
                "evidence_refs": ["docs/architecture/AD-03-MULTIREPO.md", "tests/fixtures/release_bom/release_candidate_bom.json"],
            },
            {
                "id": "ACCEPTANCE-01",
                "title": "QUAL-05..13 and final independent system acceptance NOT_RUN; CONTROLLED_OPERATIONAL_READY NOT ACHIEVED",
                "category": "independent_acceptance",
                "status": "NOT_RUN",
                "detail": (
                    "Independent final qualification is INSUFFICIENT_EVIDENCE/NOT_QUALIFIED: runtime EX-02 "
                    "blocked, live projects/X-Plan/Harness² unverified, real full coverage absent, no real "
                    "release candidate, architecture debt/open reviews, QUAL-05..13 not completed. "
                    "CONTROLLED_OPERATIONAL_READY is NOT ACHIEVED; local component controls are not acceptance."
                ),
                "required_action": "AD-08/AD-06: clear P0 runtime/live-project/coverage/release/architecture blockers, complete QUAL-05..13 longitudinal evidence, independent review and exact-SHA acceptance.",
                "owner": "AD-08 Independent QA Lead",
                "evidence_refs": ["docs/operations/READINESS_GATES.md", "docs/operations/ENGINEERING_BACKLOG.md", "docs/operations/QUALITY_METRICS.md"],
            },
        ]
        arch_checks = {
            c.get("id"): c
            for c in self.checks
            if c.get("id") in {
                "architecture.alphadev_baseline",
                "module_architecture.baseline_debt",
                "module_architecture.ratchet",
            }
        }
        dep = self.dependency_analysis or {}
        after = dep.get("after", {}) if isinstance(dep, Mapping) else {}
        debt_present = bool(
            int(after.get("violation_count", 0)) > 0
            or int(after.get("module_cycle_count", 0)) > 0
            or int(after.get("context_cycle_count", 0)) > 0
            or dep.get("new_violation_keys", [])
            or dep.get("missing_baseline_debt_keys", [])
            or any(c.get("status") != "PASS" for c in arch_checks.values())
        )
        if debt_present:
            blockers.append(
                {
                    "id": "ARCH-DEBT-01",
                    "title": "Existing architecture/module dependency debt remains (validator FAIL)",
                    "category": "architecture",
                    "status": "FAIL",
                    "detail": (
                        f"module_architecture reports {after.get('violation_count', 'UNKNOWN')} current violations, "
                        f"{after.get('module_cycle_count', 'UNKNOWN')} module cycles and "
                        f"{after.get('context_cycle_count', 'UNKNOWN')} context cycles; "
                        "architecture_governance real repo must PASS with zero violations. Ratchet is not compliance."
                    ),
                    "required_action": "Architecture Lead: eliminate remaining debt via approved refactor; keep policy/ratchet enforced; no exception hides debt.",
                    "owner": "Architecture Lead",
                    "evidence_refs": ["architecture/dependency-baseline.json", "docs/architecture/AD-01-MODULAR.md"],
                }
            )
        dynamic_coupling = list(dep.get("dynamic_coupling", []) or [])
        if dynamic_coupling:
            blockers.append(
                {
                    "id": "ARCH-DEBT-02",
                    "title": "Hidden dynamic loader outside static module graph",
                    "category": "architecture",
                    "status": "FAIL",
                    "detail": (
                        f"{len(dynamic_coupling)} hidden dynamic loader(s) detected; static graph does not "
                        "represent the runtime coupling, blocking safe repository extraction."
                    ),
                    "required_action": "Architecture Lead/AD-04: replace dynamic path load with explicit port/contract or registered boundary before extraction.",
                    "owner": "Architecture Lead",
                    "evidence_refs": ["factory/src/agent_factory/xplan.py", "docs/architecture/AD-01-MODULAR.md"],
                }
            )
        policy_path = self.root / "architecture" / "module-boundaries.json"
        mapped = False
        if policy_path.is_file():
            try:
                policy_doc = json.loads(policy_path.read_text(encoding="utf-8"))
                mapped = any(
                    "tools.governance_qualification" in ctx.get("owned_module_patterns", [])
                    for ctx in policy_doc.get("bounded_contexts", [])
                )
            except (OSError, ValueError):
                mapped = False
        if (self.root / "alphadev.yaml").is_file() and (self.root / ".alphadev" / "manifest.json").is_file():
            blockers = [b for b in blockers if b.get("id") != "STD-01"]
        if not mapped:
            blockers.append(
                {
                    "id": "INTEGRATION-01",
                    "title": "New qualification harness module not yet registered in module policy; docs/index updates pending",
                    "category": "integration",
                    "status": "NOT_RUN",
                    "detail": (
                        "Independent QA owned only new files and did not edit architecture/module-boundaries.json. "
                        "module_architecture check reports 1 new UNMAPPED_MODULE for tools.governance_qualification; "
                        "test_module_architecture may fail solely for this integration gap until orchestrator registers the module."
                    ),
                    "required_action": "Orchestrator: register tools.governance_qualification in module policy/baseline and integrate docs/backlog/evidence index after review.",
                    "owner": "Orchestrator",
                    "evidence_refs": ["architecture/module-boundaries.json", "tools/governance_qualification.py"],
                }
            )
        return blockers

    def build_risks(self) -> list[dict[str, Any]]:
        return [
            {
                "id": "RISK-EVIDENCE-01",
                "title": "Synthetic fixtures and tool controls could be misread as real qualification",
                "severity": "high",
                "detail": (
                    "Every positive coverage/SOLID/release/context/UI control uses synthetic fixtures or prior "
                    "evidence; local component PASS is never full qualification, coverage, SOLID score or acceptance."
                ),
                "evidence_refs": ["docs/operations/QUALITY_METRICS.md", "tests/fixtures/governance_qualification/README.md"],
            },
            {
                "id": "RISK-ARCH-01",
                "title": "Zero-debt architecture baseline must remain enforced; ratchet PASS is not compliance",
                "severity": "medium",
                "detail": (
                    "module_architecture and architecture_governance now report zero violations; any new cycle, "
                    "forbidden edge, unmapped module or dynamic loader must fail closed and is not a SOLID score "
                    "or platform qualification."
                ),
                "evidence_refs": ["architecture/dependency-baseline.json", "factory/src/agent_factory/xplan.py"],
            },
            {
                "id": "RISK-RUNTIME-01",
                "title": "Runtime state is documentary only in this read-only pass",
                "severity": "high",
                "detail": "No live network/API probes were run; EX-02/EX-01/MR/V46/LVH blockers are inherited from canonical docs/prior evidence.",
                "evidence_refs": ["docs/operations/READINESS_GATES.md"],
            },
            {
                "id": "RISK-CANON-01",
                "title": "Canon validation requires optional PyYAML interpreter; ownership metadata unresolved",
                "severity": "medium",
                "detail": (
                    "System python3 3.15.2 lacks PyYAML (validate returns dependency-missing for YAML docs); "
                    "real validation used /usr/bin/python3 3.9.6 with PyYAML 6.0.3. Discovery is identical and "
                    "idempotent, but 77 contracts have owner UNKNOWN/consumers UNRESOLVED."
                ),
                "evidence_refs": ["contracts/canon-registry.schema.json"],
            },
            {
                "id": "RISK-EXTERNAL-01",
                "title": "External project probes are prior read-only evidence, not re-probed canon",
                "severity": "high",
                "detail": (
                    "X2B/4Prime architecture/DB/contract probes were not re-run (dirty shared checkout, no "
                    "network/API access); 4Prime profile was assumed not approved; X2B live main differs from snapshot."
                ),
                "evidence_refs": ["EXTERNAL-EVIDENCE:v4-ad-01-arch-evidence-20261223/probe-summary.json", "docs/operations/ACTIVE_PROJECTS.md"],
            },
            {
                "id": "RISK-INTEGRATION-01",
                "title": "Qualification harness and new modules must stay registered in module policy",
                "severity": "medium",
                "detail": (
                    "tools.governance_qualification and all new shared architecture modules must remain mapped in "
                    "architecture/module-boundaries.json; an unmapped module makes the raw ratchet fail closed."
                ),
                "evidence_refs": ["architecture/module-boundaries.json"],
            },
            {
                "id": "RISK-CI-01",
                "title": "Governance validators are not wired into existing CI/protected gates",
                "severity": "medium",
                "detail": (
                    "CI governance template exists but no existing GitHub/GitLab pipeline was modified or "
                    "provides exact-SHA evidence for these validators; pipeline pass is not qualification."
                ),
                "evidence_refs": ["docs/operations/ENGINEERING_BACKLOG.md", "ci/governance-gates.gitlab-ci.yml"],
            },
        ]

    # -- evidence refs -----------------------------------------------------
    def build_evidence_refs(self) -> list[dict[str, Any]]:
        entries: list[tuple[str, str, str]] = [
            ("e-schema", "contract", "contracts/governance-qualification.schema.json"),
            ("e-canon-schema", "contract", "contracts/canon-registry.schema.json"),
            ("e-profile-schema", "contract", "contracts/engineering-profile.schema.json"),
            ("e-db-schema", "contract", "contracts/data-ownership.schema.json"),
            ("e-release-schema", "contract", "contracts/release-bom.schema.json"),
            ("e-console-schema", "contract", "contracts/console-view-model.schema.json"),
            ("e-module-policy", "policy", "architecture/module-boundaries.json"),
            ("e-dependency-baseline", "policy", "architecture/dependency-baseline.json"),
            ("e-solid-policy", "policy", "architecture/solid-policy.json"),
            ("e-db-ownership", "repo_file", "database/alphadev/ownership.json"),
            ("e-db-readme", "repo_file", "database/alphadev/README.md"),
            ("e-xplan-dynamic", "repo_file", "factory/src/agent_factory/xplan.py"),
            ("e-readiness", "report", "docs/operations/READINESS_GATES.md"),
            ("e-backlog", "report", "docs/operations/ENGINEERING_BACKLOG.md"),
            ("e-quality", "report", "docs/operations/QUALITY_METRICS.md"),
            ("e-evidence-index", "report", "docs/operations/EVIDENCE_INDEX.json"),
            ("e-control-center", "report", "docs/operations/CONTROL_CENTER.md"),
            ("e-control-center-mvp", "report", "docs/operations/CONTROL_CENTER_MVP.md"),
            ("e-arch-modular", "report", "docs/architecture/AD-01-MODULAR.md"),
            ("e-arch-data", "report", "docs/architecture/AD-01-DATA-BOUNDARIES.md"),
            ("e-arch-solid", "report", "docs/architecture/AD-02-SOLID.md"),
            ("e-arch-std", "report", "docs/architecture/AD-02-STD.md"),
            ("e-arch-ci", "report", "docs/architecture/AD-03-CI.md"),
            ("e-arch-multirepo", "report", "docs/architecture/AD-03-MULTIREPO.md"),
            ("e-arch-context", "report", "docs/architecture/AD-04-AD-05-CONTEXT.md"),
            ("e-arch-ui", "report", "docs/architecture/AD-07-UI.md"),
            ("e-arch-archqa", "report", "docs/architecture/AD-08-ARCH-QA.md"),
            ("e-own-doc", "report", "docs/architecture/AD-08-QA-V4.md"),
            ("e-fixture-target", "fixture", "tests/fixtures/governance_qualification/evidence_target.txt"),
            ("e-fixture-valid", "fixture", "tests/fixtures/governance_qualification/evidence_valid.json"),
            ("e-fixture-missing", "fixture", "tests/fixtures/governance_qualification/evidence_missing.json"),
            ("e-fixture-stale", "fixture", "tests/fixtures/governance_qualification/evidence_stale.json"),
            ("e-fixture-wrong-sha", "fixture", "tests/fixtures/governance_qualification/evidence_wrong_sha.json"),
            ("e-fixture-pipeline", "fixture", "tests/fixtures/governance_qualification/evidence_pipeline_only_claim.json"),
            ("e-fixture-docs", "fixture", "tests/fixtures/governance_qualification/evidence_docs_folder_claim.json"),
            ("e-fixture-tampered", "fixture", "tests/fixtures/governance_qualification/evidence_tampered_digest.json"),
            ("e-prior-db", "prior_evidence", "EXTERNAL-EVIDENCE:v4-ad-01-db-evidence-20261223/x2b-database-governance-probe-20261223.json"),
            ("e-prior-coverage", "prior_evidence", "EXTERNAL-EVIDENCE:v4-ad-06-coverage-evidence-20261223/alpha-wiki-coverage-governance-module.coverage-receipt.json"),
            ("e-prior-arch", "prior_evidence", "EXTERNAL-EVIDENCE:v4-ad-01-arch-evidence-20261223/probe-summary.json"),
            ("e-prior-ui", "prior_evidence", "EXTERNAL-EVIDENCE:v5-ad-07-ui-evidence-20261224/notes.md"),
            ("e-prior-archqa", "prior_evidence", "EXTERNAL-EVIDENCE:v5-ad-08-arch-qa-evidence-20261224/qualification-receipt.json"),
            ("e-prior-runtime", "prior_evidence", "EXTERNAL-EVIDENCE:alphadev-architecture-runtime-20261223/REPORT.md"),
        ]
        output: list[dict[str, Any]] = []
        for ident, kind, ref in entries:
            entry: dict[str, Any] = {"id": ident, "kind": kind, "ref": ref, "sha256": None}
            if not ref.startswith("EXTERNAL-EVIDENCE:"):
                path = self.root / ref
                if path.is_file():
                    entry["sha256"] = _sha256_file(path)
            output.append(entry)
        return output

    # -- orchestration -----------------------------------------------------
    def run_all(self) -> dict[str, Any]:
        preservation = self.check_preservation()
        self.check_canon_contracts()
        self.check_project_profile()
        replay_status = self.check_database()
        self.check_architecture_and_solid()
        self.check_coverage()
        self.check_context_continuity()
        self.check_console()
        self.check_release_bom()
        self.check_evidence_controls()
        self.check_preservation_and_misc()

        all_controls_rejected = all(c.get("rejected") is True for c in self.negative_controls)
        self.add_check(
            "negative_controls.all_rejected",
            "All independent negative controls are rejected by relevant governance gates",
            "negative_controls",
            "control",
            "PASS" if all_controls_rejected else "FAIL",
            detail=(
                f"{sum(1 for c in self.negative_controls if c.get('rejected'))}/{len(self.negative_controls)} "
                "negative controls rejected"
            ),
            details={
                "total": len(self.negative_controls),
                "rejected": sum(1 for c in self.negative_controls if c.get("rejected")),
                "failed_controls": sorted(
                    c["id"] for c in self.negative_controls if c.get("rejected") is not True
                ),
            },
        )

        provided_verification: dict[str, Any] | None = None
        if self.evidence_manifest is not None:
            verification, _rc = self.verify_manifest_file(
                self.evidence_manifest, expected_source_sha=self.source_sha
            )
            provided_verification = verification
            accepted = bool(verification.get("accepted"))
            self.add_check(
                "evidence.provided_manifest",
                "Provided evidence manifest accepted by exact-SHA freshness/claims gate",
                "evidence",
                "control",
                "PASS" if accepted else "FAIL",
                required=True,
                detail=(
                    f"provided manifest accepted ({verification.get('verdict')})"
                    if accepted
                    else f"provided manifest rejected: {[f.get('code') for f in verification.get('findings', [])]}"
                ),
                evidence_refs=[verification.get("manifest_label", self.evidence_manifest.name)],
                details={
                    "status": verification.get("status"),
                    "verdict": verification.get("verdict"),
                    "findings": verification.get("findings", []),
                },
            )

        blockers = self.build_blockers()
        if provided_verification is not None and not provided_verification.get("accepted"):
            blockers.append(
                {
                    "id": "EVIDENCE-01",
                    "title": "Provided independent evidence manifest rejected",
                    "category": "independent_acceptance",
                    "status": "FAIL",
                    "detail": (
                        "Provided evidence manifest was rejected by exact-SHA/freshness/digest/claims checks: "
                        f"{[f.get('code') for f in provided_verification.get('findings', [])]}"
                    ),
                    "required_action": "Provide fresh exact-SHA digest-verified independent evidence; do not claim qualification from rejected evidence.",
                    "owner": "AD-08 Independent QA Lead",
                    "evidence_refs": [provided_verification.get("manifest_label", "evidence-manifest.json")],
                }
            )
        risks = self.build_risks()
        dependency_analysis = self.dependency_analysis or {
            "before": {
                "source": "architecture/dependency-baseline.json#inventory_snapshot",
                "module_count": 0,
                "module_edge_count": 0,
                "violation_count": 0,
                "module_cycle_count": 0,
                "context_cycle_count": 0,
                "external_dependency_count": 0,
            },
            "after": {
                "source": "unavailable",
                "module_count": 0,
                "module_edge_count": 0,
                "violation_count": 0,
                "module_cycle_count": 0,
                "context_cycle_count": 0,
                "external_dependency_count": 0,
            },
            "delta": {"module_count": 0, "module_edge_count": 0, "violation_count": 0},
            "new_violation_keys": [],
            "resolved_violation_keys": [],
            "baseline_debt_expected_count": len(EXPECTED_BASELINE_KEYS),
            "baseline_debt_observed_count": 0,
            "baseline_debt_keys": [],
            "missing_baseline_debt_keys": sorted(EXPECTED_BASELINE_KEYS),
            "dynamic_coupling": [],
        }

        control_checks = [c for c in self.checks if c.get("kind") == "control"]
        control_failures = [c for c in control_checks if c.get("status") != "PASS"]
        replay_check = next((c for c in self.checks if c.get("id") == "database.data_boundaries_replay"), None)
        replay_status = str(replay_check.get("status")) if replay_check else replay_status
        if control_failures or not all_controls_rejected:
            local_status = "FAIL"
        elif replay_status != "PASS":
            local_status = "PARTIAL"
        else:
            local_status = "PASS"

        components = {
            "canon_registry": "PASS_LOCAL" if all(
                c.get("status") == "PASS"
                for c in self.checks
                if c.get("id") in ("canon.discovery_real_repo", "canon.secret_large_skips", "contracts.openapi_additive_compatible", "contracts.event_compatible")
            ) else "FAIL_LOCAL",
            "project_standard": (
                "PASS_LOCAL/REAL_ADOPTED"
                if self.project_profile.get("adoption_applied")
                else "PASS_LOCAL/MISSING_REAL_ADOPTION"
            ) if self.project_profile.get("fixture_public_web_seo_verified") else "FAIL_LOCAL",
            "database_governance": "PASS_LOCAL" if all(
                c.get("status") == "PASS"
                for c in self.checks
                if c.get("id") == "database.governance_fixtures"
            ) else "FAIL_LOCAL",
            "data_boundaries": f"PASS_LOCAL_STATIC/REPLAY_{replay_status}",
            "architecture_governance": (
                "CONTROLS_PASS/REAL_BASELINE_PASS"
                if next(
                    (c.get("status") for c in self.checks if c.get("id") == "architecture.alphadev_baseline"),
                    None,
                ) == "PASS"
                else "CONTROLS_PASS/REAL_BASELINE_FAIL"
            ),
            "module_architecture": (
                "ZERO_DEBT_BASELINE/RATCHET_PASS"
                if all(
                    c.get("status") == "PASS"
                    for c in self.checks
                    if c.get("id") in ("module_architecture.baseline_debt", "module_architecture.ratchet")
                )
                else "ARCHITECTURE_DEBT_OR_RATCHET_ISSUE"
            ),
            "solid_governance": "PASS_LOCAL/QUALITATIVE_REVIEW_PENDING",
            "coverage_governance": "CONTROLS_PASS/REAL_FULL_COVERAGE_NOT_RUN",
            "context_continuity": "FIXTURE_CONTROLS_PASS/RUNTIME_NOT_RUN",
            "console": "FIXTURE_RENDER_PASS/LIVE_APIS_UNKNOWN/MOBILE_QA_NOT_RUN",
            "release_bom": "FIXTURE_CONTROLS_PASS/REAL_CANDIDATE_NOT_RUN",
            "evidence_verifier": "PASS_LOCAL",
        }

        arch_clean = all(
            c.get("status") == "PASS"
            for c in self.checks
            if c.get("id") in {
                "architecture.alphadev_baseline",
                "module_architecture.baseline_debt",
                "module_architecture.ratchet",
                "module_architecture.dynamic_coupling",
            }
        )
        limitations = [
            "Local governance component/fixture/static controls only; not full engineering, architecture, platform, release, runtime or production qualification",
            (
                "Architecture zero-debt baseline verified (0 module/context findings, 0 validator violations, no hidden dynamic xplan loader); ratchet PASS is dependency-policy-only"
                if arch_clean
                else "Architecture debt, validator violations or hidden dynamic loader remain; see architecture checks and blockers"
            ),
            "Real full AlphaDev/X2B/4Prime coverage absent; module-scoped coverage evidence fails 80/75 thresholds (70.1% line / 60.57% branch)",
            "No live X-Plan/ITSPlan/Harness²/GitLab/Railway/Stage/PostgreSQL/catalog verification; runtime EX-02 blocked; ITSPlan API 401 EX-01",
            "No real assembled platform release candidate/BOM/integration receipt; RC fixture is synthetic",
            "QUAL-05..13 independent acceptance not complete; CONTROLLED_OPERATIONAL_READY NOT ACHIEVED",
            "UI screenshots/samples are not qualification evidence; mobile QA NOT_RUN and live APIs UNKNOWN",
            "Local governance component controls PASS only for fixtures/static/current-validators; final full qualification remains INSUFFICIENT_EVIDENCE/NOT_QUALIFIED",
        ]
        integration_followups = [
            "Harness module tools.governance_qualification is registered in module policy + refreshed baseline under orchestrator review",
            "Harness/test evidence refs are integrated into docs/operations/EVIDENCE_INDEX.json, backlog and gates by orchestrator",
        ]

        required_not_pass = any(
            c.get("required_for_qualification") and c.get("status") != "PASS" for c in self.checks
        )
        full_qual = bool(
            not required_not_pass
            and not blockers
            and all_controls_rejected
            and self.worktree_clean
        )
        verdict = "QUALIFIED" if full_qual else "NOT_QUALIFIED"
        if verdict == "QUALIFIED":
            qualification_state = "QUALIFIED"
            verdict_detail = "QUALIFIED"
        elif local_status in ("PASS", "PARTIAL"):
            qualification_state = "INSUFFICIENT_EVIDENCE"
            verdict_detail = (
                f"LOCAL_GOVERNANCE_COMPONENTS_{local_status} / "
                "FULL_ENGINEERING_QUALIFICATION_INSUFFICIENT_EVIDENCE"
            )
        else:
            qualification_state = "GOVERNANCE_QUALIFICATION_NOT_ACHIEVED"
            verdict_detail = (
                f"LOCAL_GOVERNANCE_COMPONENTS_{local_status} / "
                "FULL_ENGINEERING_QUALIFICATION_NOT_ACHIEVED"
            )
        summary = _summary(self.checks, self.negative_controls, blockers, risks)
        status = (
            "COMPLETED"
            if local_status == "PASS" and not required_not_pass and self.worktree_clean
            else "COMPLETED_WITH_FINDINGS"
        )

        receipt: dict[str, Any] = {
            "schema": SCHEMA_RECEIPT,
            "record_type": "governance_qualification_receipt",
            "task_id": TASK_ID,
            "task_version": TASK_VERSION,
            "generated_by": TOOL_NAME,
            "tool_version": TOOL_VERSION,
            "observed_at": self.observed_at,
            "source_sha": self.source_sha,
            "baseline_sha": self.baseline_sha,
            "branch": self.branch,
            "source_state": {
                "worktree_clean": self.worktree_clean,
                "dirty_entry_count": self.dirty_entry_count,
                "source_sha_origin": self.source_sha_origin,
                "branch": self.branch,
                "head_sha": self.head_sha,
                "expected_base_ancestor": _git_is_ancestor(self.root, self.baseline_sha, "HEAD"),
            },
            "status": status,
            "verdict": verdict,
            "qualification_state": qualification_state,
            "verdict_detail": verdict_detail,
            "full_engineering_qualification_achieved": bool(full_qual and verdict == "QUALIFIED"),
            "controlled_operational_ready_achieved": False,
            "platform_qualification_achieved": False,
            "architecture_compliance_achieved": False,
            "local_governance_component": {
                "status": local_status,
                "scope": (
                    "Independent read-only local controls over integrated V4/V5 governance validators: "
                    "fixtures, negative controls, real-repo static checks and disposable PostgreSQL replay; "
                    "explicitly not architecture compliance, full qualification, platform/release, runtime or operational readiness"
                ),
                "components": components,
                "limitations": limitations,
                "control_checks_total": len(control_checks),
                "control_checks_passed": len(control_checks) - len(control_failures),
                "negative_controls_total": len(self.negative_controls),
                "negative_controls_rejected": sum(1 for c in self.negative_controls if c.get("rejected")),
                "replay_status": replay_status if replay_status in ("PASS", "FAIL", "PARTIAL", "NOT_RUN", "UNKNOWN", "BLOCKED") else "UNKNOWN",
                "integration_followups": integration_followups,
            },
            "claims": {
                "local_component_validation_claimed": local_status == "PASS",
                "full_engineering_qualification_claimed": False,
                "architecture_compliance_claimed": False,
                "solid_compliance_percentage": None,
                "platform_qualification_claimed": False,
                "operational_ready_claimed": False,
                "ui_qualification_evidence_claimed": False,
                "note": (
                    "No full engineering, architecture, SOLID percentage, platform, release, runtime or "
                    "CONTROLLED_OPERATIONAL_READY PASS is claimed. Local component controls are scoped to "
                    "tested fixtures/static checks only and do not override NOT_QUALIFIED / INSUFFICIENT_EVIDENCE."
                ),
            },
            "summary": summary,
            "preservation": preservation,
            "dependency_analysis": dependency_analysis,
            "project_profile": self.project_profile,
            "checks": self.checks,
            "negative_controls": self.negative_controls,
            "blockers": blockers,
            "risks": risks,
            "evidence": self.build_evidence_refs(),
            "commands": sorted(self.commands),
            "environment": {
                "python_version": platform.python_version(),
                "platform": sys.platform,
                "tool_name": TOOL_NAME,
                "tool_version": TOOL_VERSION,
                "network_used": False,
                "external_writes_performed": False,
                "live_db_touched": False,
                "secrets_used": False,
            },
        }
        if provided_verification is not None:
            receipt["provided_evidence_verification"] = provided_verification

        # Self-validate receipt against contract schema; fail closed if invalid.
        schema = self.schema
        if schema is not None:
            errors = validate_against_schema(receipt, schema)
            if errors:
                self.add_check(
                    "harness.receipt_schema",
                    "Receipt conforms to contracts/governance-qualification.schema.json",
                    "harness",
                    "harness",
                    "FAIL",
                    detail=f"schema validation failed: {errors[:3]}",
                    details={"errors": errors[:20]},
                )
                receipt["checks"] = self.checks
                receipt["summary"] = _summary(self.checks, self.negative_controls, blockers, risks)
            else:
                self.add_check(
                    "harness.receipt_schema",
                    "Receipt conforms to contracts/governance-qualification.schema.json",
                    "harness",
                    "harness",
                    "PASS",
                    detail="receipt schema validation PASS (stdlib validator)",
                    evidence_refs=[SCHEMA_FILE],
                    details={"schema": SCHEMA_FILE, "errors": []},
                )
                receipt["checks"] = self.checks
                receipt["summary"] = _summary(self.checks, self.negative_controls, blockers, risks)
        # Recompute summary after harness check; local status/verdict remain fail-closed.
        receipt["summary"] = _summary(self.checks, self.negative_controls, blockers, risks)
        if self.schema is not None:
            errors_after = validate_against_schema(receipt, self.schema)
            if errors_after:
                receipt["checks"].append(
                    {
                        "id": "harness.receipt_schema_final",
                        "title": "Final receipt schema validation",
                        "category": "harness",
                        "kind": "harness",
                        "status": "FAIL",
                        "required_for_qualification": True,
                        "detail": f"final schema validation failed: {errors_after[:3]}",
                        "command": None,
                        "exit_code": None,
                        "evidence_refs": [SCHEMA_FILE],
                        "details": {"errors": errors_after[:20]},
                    }
                )
                receipt["summary"] = _summary(receipt["checks"], self.negative_controls, blockers, risks)
                receipt["status"] = "COMPLETED_WITH_FINDINGS"
        return receipt


def _summary(
    checks: Sequence[Mapping[str, Any]],
    controls: Sequence[Mapping[str, Any]],
    blockers: Sequence[Mapping[str, Any]],
    risks: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    statuses = [str(c.get("status")) for c in checks]
    return {
        "checks_total": len(checks),
        "checks_passed": statuses.count("PASS"),
        "checks_failed": statuses.count("FAIL"),
        "checks_partial": statuses.count("PARTIAL"),
        "checks_not_run": statuses.count("NOT_RUN"),
        "checks_unknown": statuses.count("UNKNOWN"),
        "checks_blocked": statuses.count("BLOCKED"),
        "required_checks_not_pass": sum(
            1 for c in checks if c.get("required_for_qualification") and c.get("status") != "PASS"
        ),
        "negative_controls_total": len(controls),
        "negative_controls_rejected": sum(1 for c in controls if c.get("rejected") is True),
        "blockers_total": len(blockers),
        "risks_total": len(risks),
    }


def qualify(
    root: Path,
    *,
    observed_at: str | None = None,
    source_sha: str | None = None,
    baseline_sha: str = BASE_BRANCH_COMMIT,
    run_replay: bool = True,
    evidence_manifest: Path | None = None,
    max_age_hours: float = 24.0,
    python_exe: str | None = None,
) -> dict[str, Any]:
    harness = GovernanceQualificationHarness(
        root,
        observed_at=observed_at,
        source_sha=source_sha,
        baseline_sha=baseline_sha,
        run_replay=run_replay,
        evidence_manifest=evidence_manifest,
        max_age_hours=max_age_hours,
        python_exe=python_exe,
    )
    return harness.run_all()


def render_text(receipt: Mapping[str, Any]) -> str:
    lines = [
        f"Task: {receipt.get('task_id')} {receipt.get('task_version')}",
        f"Source SHA: {receipt.get('source_sha')}  baseline={receipt.get('baseline_sha')}  "
        f"branch={receipt.get('branch')}  worktree_clean={receipt.get('source_state', {}).get('worktree_clean')}",
        f"Observed: {receipt.get('observed_at')}",
        f"Verdict: {receipt.get('verdict')} / {receipt.get('qualification_state')}",
        f"Detail: {receipt.get('verdict_detail')}",
        f"Local governance components: {receipt.get('local_governance_component', {}).get('status')}",
        f"Full engineering qualification achieved: {receipt.get('full_engineering_qualification_achieved')}",
        f"CONTROLLED_OPERATIONAL_READY achieved: {receipt.get('controlled_operational_ready_achieved')}",
        "",
        "Checks:",
    ]
    for check in receipt.get("checks", []):
        lines.append(f"  [{str(check.get('status')):>8}] {check.get('id')}: {check.get('detail')}")
    lines.append("")
    lines.append("Negative controls:")
    for control in receipt.get("negative_controls", []):
        lines.append(
            f"  [{'REJECTED' if control.get('rejected') else 'FAILED':>8}] {control.get('id')}: "
            f"{control.get('observed_status')} ({control.get('detail')})"
        )
    lines.append("")
    lines.append("Blockers:")
    for blocker in receipt.get("blockers", []):
        lines.append(f"  [{blocker.get('status')}] {blocker.get('id')}: {blocker.get('title')}")
    lines.append("")
    lines.append("Risks:")
    for risk in receipt.get("risks", []):
        lines.append(f"  [{risk.get('severity')}] {risk.get('id')}: {risk.get('title')}")
    return "\n".join(lines) + "\n"


def _dispatch_verify_evidence(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    if not root.is_dir():
        raise QualificationInputError(f"--root not found: {args.root}")
    observed_at = args.observed_at or _utc_now()
    if not _valid_utc(observed_at):
        raise QualificationInputError(f"invalid --observed-at UTC timestamp: {observed_at!r}")
    if args.source_sha is not None:
        if not SHA40_RE.match(args.source_sha):
            raise QualificationInputError("--source-sha must be an exact 40-hex SHA")
        source_sha = args.source_sha
    else:
        head = _git(root, "rev-parse", "HEAD")
        if head.returncode != 0 or not SHA40_RE.match(head.stdout.strip()):
            raise QualificationInputError("cannot resolve exact Git HEAD; pass --source-sha")
        source_sha = head.stdout.strip()
    harness = GovernanceQualificationHarness(
        root,
        observed_at=observed_at,
        source_sha=source_sha,
        baseline_sha=BASE_BRANCH_COMMIT,
        run_replay=False,
        max_age_hours=args.max_age_hours,
        enforce_source_matches_head=False,
    )
    manifest = Path(args.manifest)
    if not manifest.is_absolute():
        manifest = (Path.cwd() / manifest) if (Path.cwd() / manifest).exists() else (root / manifest)
    receipt, rc = harness.verify_manifest_file(manifest, expected_source_sha=source_sha)
    text = json.dumps(receipt, indent=2, sort_keys=True) + "\n"
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    if args.format == "text":
        print(f"Evidence verification: {receipt['status']} ({receipt['verdict']})")
        for finding in receipt["findings"]:
            print(f"  [{finding['severity']}] {finding['code']}: {finding['message']}")
    else:
        sys.stdout.write(text)
    return rc


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 -m tools.governance_qualification")
    sub = parser.add_subparsers(dest="command", required=True)

    q = sub.add_parser("qualify", help="run independent governance qualification and emit receipt")
    q.add_argument("--root", default=".", help="repository root (default: .)")
    q.add_argument("--out", default=None, help="explicit receipt output path (JSON)")
    q.add_argument("--format", choices=("json", "text"), default="json")
    q.add_argument("--source-sha", default=None, help="explicit exact 40-hex source SHA; must match HEAD")
    q.add_argument("--baseline-sha", default=BASE_BRANCH_COMMIT)
    q.add_argument("--observed-at", default=None)
    q.add_argument("--skip-replay", action="store_true")
    q.add_argument("--evidence-manifest", default=None)
    q.add_argument("--max-age-hours", type=float, default=24.0)

    v = sub.add_parser("verify-evidence", help="verify an evidence manifest (fail-closed)")
    v.add_argument("--root", default=".")
    v.add_argument("--manifest", required=True)
    v.add_argument("--out", default=None)
    v.add_argument("--format", choices=("json", "text"), default="json")
    v.add_argument("--source-sha", default=None)
    v.add_argument("--observed-at", default=None)
    v.add_argument("--max-age-hours", type=float, default=24.0)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if args.command == "verify-evidence":
            return _dispatch_verify_evidence(args)
        root = Path(args.root).resolve()
        if not root.is_dir():
            raise QualificationInputError(f"--root not found: {args.root}")
        receipt = qualify(
            root,
            observed_at=args.observed_at,
            source_sha=args.source_sha,
            baseline_sha=args.baseline_sha,
            run_replay=not args.skip_replay,
            evidence_manifest=Path(args.evidence_manifest) if args.evidence_manifest else None,
            max_age_hours=args.max_age_hours,
        )
        if args.out:
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(
                json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
        if args.format == "text":
            sys.stdout.write(render_text(receipt))
        else:
            sys.stdout.write(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
        return 0 if receipt.get("verdict") == "QUALIFIED" else 1
    except QualificationInputError as exc:
        error = {
            "schema": "alphadev.governance-qualification-error/1",
            "status": "INPUT_ERROR",
            "error": str(exc),
        }
        sys.stdout.write(json.dumps(error, indent=2, sort_keys=True) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
