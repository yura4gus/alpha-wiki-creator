"""AlphaDev release BOM validation and multi-repository extraction planning.

Stdlib-only deterministic contract tooling for AD-03-MULTIREPO (V5):

* validate ``alphadev.release-bom/1`` draft and release-candidate BOMs against
  exact semantic versions, 40-hex git SHAs, sha256 artifact digests,
  dependency pins, the proposed contract/database compatibility matrix,
  integration-receipt SHA binding, acceptance status/evidence and optional
  artifact files under ``--artifact-root``;
* emit read-only local extraction plans (repository -> source paths -> commits
  touching each path -> phase/order) without mutating the source repository;
* run a bounded local candidate extraction with git built-ins
  (``git clone --no-hardlinks`` + ``git filter-branch --subdirectory-filter``)
  into a caller-supplied temporary target and verify history preservation and
  source immutability.

Validation is contract validation only: it is not platform acceptance,
deployment approval, or production qualification. ``UNKNOWN`` is never PASS.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = "alphadev.release-bom/1"
VALIDATION_SCHEMA = "alphadev.release-bom-validation/1"
PLAN_SCHEMA = "alphadev.multi-repo-extraction-plan/1"
EXTRACTION_SCHEMA = "alphadev.extraction-candidate-receipt/1"

try:
    from tools.qualification_common import (
        canonical_json_bytes as _canonical_json_bytes,
        canonical_json_sha256,
        sha256_bytes as _sha256_bytes,
        sha256_file as _file_sha256,
        utc_now as _utc_now,
    )
    from tools.release_policy import (
        COMPATIBILITY_MATRIX,
        DEFAULT_COMPATIBILITY_POLICY,
        SUPPORTED_CONTRACT_MAJOR,
        SUPPORTED_CONTRACT_MIN_CORE,
        SUPPORTED_CONTRACT_RANGE,
        SUPPORTED_DATABASE_REVISIONS,
        CompatibilityPolicy,
    )
except ImportError:  # pragma: no cover - direct script execution
    from qualification_common import (  # type: ignore[no-redef]
        canonical_json_bytes as _canonical_json_bytes,
        canonical_json_sha256,
        sha256_bytes as _sha256_bytes,
        sha256_file as _file_sha256,
        utc_now as _utc_now,
    )
    from release_policy import (  # type: ignore[no-redef]
        COMPATIBILITY_MATRIX,
        DEFAULT_COMPATIBILITY_POLICY,
        SUPPORTED_CONTRACT_MAJOR,
        SUPPORTED_CONTRACT_MIN_CORE,
        SUPPORTED_CONTRACT_RANGE,
        SUPPORTED_DATABASE_REVISIONS,
        CompatibilityPolicy,
    )

CANONICAL_COMPONENTS: tuple[str, ...] = (
    "contracts",
    "core",
    "governance",
    "agent_factory",
    "context",
    "knowledge",
    "quality",
    "analytics",
    "console",
    "integrations",
    "platform",
)

ACCEPTANCE_STATUSES = ("NOT_RUN", "PARTIAL", "PASS", "FAIL", "UNKNOWN")
DRAFT_ALLOWED_STATUSES = ("NOT_RUN", "UNKNOWN")
VALID_MODES = ("draft", "release_candidate")
MODE_ALIASES = {
    "draft": "draft",
    "release_candidate": "release_candidate",
    "release-candidate": "release_candidate",
    "rc": "release_candidate",
}

_SEMVER_CORE = r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
_SEMVER_SUFFIX = r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
SEMVER_RE = re.compile(r"\A" + _SEMVER_CORE + _SEMVER_SUFFIX + r"\Z")
PIN_RE = re.compile(r"\A==(" + _SEMVER_CORE + _SEMVER_SUFFIX + r")\Z")
SHA40_RE = re.compile(r"\A[0-9a-f]{40}\Z")
DIGEST_RE = re.compile(r"\Asha256:[0-9a-f]{64}\Z")
OBSERVED_AT_RE = re.compile(r"\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z\Z")

INPUT_ERROR_CODES = frozenset(
    {
        "INVALID_SOURCE_SHA",
        "SOURCE_SHA_UNAVAILABLE",
        "INPUT_ERROR",
        "INVALID_OBSERVED_AT",
        "YAML_UNAVAILABLE",
    }
)

# Proposed local extraction candidates. These repositories do not exist yet;
# plan-extraction only inspects the current repository read-only.
REPO_PLAN: tuple[dict[str, Any], ...] = (
    {
        "repo": "alphadev-contracts",
        "component": "contracts",
        "phase": 1,
        "order": 1,
        "action": "EXTRACT",
        "paths": ("contracts/",),
        "future_paths": (),
        "note": "Schema contracts only; no executable runtime code.",
    },
    {
        "repo": "alphadev-platform",
        "component": "platform",
        "phase": 1,
        "order": 2,
        "action": "EXTRACT",
        "paths": (
            "AGENTS.md",
            ".github/workflows/",
            "docs/roadmap-execution.md",
            "docs/architecture/",
            "docs/operations/STARTUP.md",
            "docs/operations/RUNTIME_REGISTRY.md",
            "docs/operations/ACTIVE_PROJECTS.md",
            "docs/operations/ENGINEERING_BACKLOG.md",
            "docs/operations/READINESS_GATES.md",
            "docs/operations/EVIDENCE_INDEX.json",
            "docs/operations/CODE_INTELLIGENCE.md",
            "tools/release_bom.py",
            "tests/unit/test_release_bom.py",
            "tests/fixtures/release_bom/",
        ),
        "future_paths": ("ci/templates/", "releases/"),
        "note": "Platform release/CI contract, operational entrypoints and release BOM validator; no deployment jobs or new orchestrator.",
    },
    {
        "repo": "alphadev-agent-factory",
        "component": "agent_factory",
        "phase": 2,
        "order": 3,
        "action": "EXTRACT_PROOF",
        "paths": ("factory/",),
        "future_paths": (),
        "note": "Self-contained package (own pyproject/uv.lock/tests/Dockerfile); bounded local extraction proof target.",
    },
    {
        "repo": "alpha-wiki-creator",
        "component": "knowledge",
        "phase": 2,
        "order": 4,
        "action": "RETAIN_AND_PACKAGE",
        "paths": (
            "skills/",
            "commands/",
            "references/",
            "assets/",
            ".claude-plugin/",
            ".codex-plugin/",
            ".claude/",
            ".codex/",
            "wiki/",
            "raw/",
            "README.md",
            "CHANGELOG.md",
            "LICENSE",
            "pyproject.toml",
            "uv.lock",
        ),
        "future_paths": (),
        "note": "Existing repository keeps its name for compatibility; plugin/knowledge authoring surface remains here. GitLab group move pending owner.",
    },
    {
        "repo": "alphadev-context",
        "component": "context",
        "phase": 2,
        "order": 5,
        "action": "EXTRACT",
        "paths": (
            "tools/wiki_engine.py",
            "tools/wiki_search.py",
            "tools/status.py",
            "tools/ingest_pipeline.py",
            "tools/lint.py",
            "tools/doctor.py",
            "tools/render_dot.py",
            "tools/render_html.py",
            "tools/render_mermaid.py",
            "tools/orchestrate.py",
            "tools/handoff.py",
            "tools/prompt_library.py",
            "tools/worktree_snapshot.py",
            "tools/_agentops.py",
            "scripts/bootstrap.py",
            "scripts/bootstrap_cli.py",
            "scripts/install_codex.py",
            "scripts/install_opencode.py",
            "scripts/add_entity_type.py",
            "scripts/interview.py",
            ".alpha-wiki/",
        ),
        "future_paths": ("context/",),
        "note": "Alpha-Wiki context/memory retrieval, renderers and runtime bootstrap; consumes contracts and knowledge assets.",
    },
    {
        "repo": "alphadev-core",
        "component": "core",
        "phase": 3,
        "order": 6,
        "action": "EXTRACT",
        "paths": (
            "tools/__init__.py",
            "tools/_models.py",
            "tools/classify.py",
            "scripts/__init__.py",
            "tests/__init__.py",
            "tests/conftest.py",
        ),
        "future_paths": ("core/",),
        "note": "Shared deterministic types/classifier scaffolding; must not duplicate modules owned by governance/context/quality/analytics.",
    },
    {
        "repo": "alphadev-governance",
        "component": "governance",
        "phase": 3,
        "order": 7,
        "action": "EXTRACT",
        "paths": (
            "tools/document_worker.py",
            "tools/document_maintenance.py",
            "tools/backlog.py",
            "tools/contracts_check.py",
            "tools/claims_check.py",
            "tools/contradiction_detector.py",
            "tools/project_audit.py",
            "tools/init_audit.py",
            "tools/security.py",
            "tools/review.py",
            "tools/rollup.py",
        ),
        "future_paths": ("governance/",),
        "note": "Document governance, backlog sync, review/rollup, claims/contracts/security checks.",
    },
    {
        "repo": "alphadev-quality",
        "component": "quality",
        "phase": 3,
        "order": 8,
        "action": "EXTRACT",
        "paths": (
            "tools/release_audit.py",
            "tools/release_check.py",
            "tools/release_smoke.py",
            "tests/unit/test_release_audit.py",
            "tests/unit/test_release_guardrails.py",
            "tests/unit/test_release_smoke.py",
            "tests/unit/test_audit_docs.py",
            "docs/operations/QUALITY_METRICS.md",
            "docs/operations/BENCHMARK_PROTOCOL.md",
            "docs/operations/LONGITUDINAL_BENCHMARK.md",
            "docs/operations/BENCHMARK_RESULTS_X2B-69.md",
        ),
        "future_paths": ("quality/",),
        "note": "Quality gates, release audit/smoke tooling and quality benchmark contracts; schema files live in contracts.",
    },
    {
        "repo": "alphadev-analytics",
        "component": "analytics",
        "phase": 3,
        "order": 9,
        "action": "EXTRACT",
        "paths": (
            "scripts/alphadev_analytics.py",
            "scripts/operator_dashboard.py",
            "tests/unit/test_alphadev_analytics.py",
            "tests/unit/test_operator_dashboard.py",
        ),
        "future_paths": ("analytics/",),
        "note": "Analytics read model + provisional local dashboard; consumes contracts; no new analytics DB/service/broker.",
    },
    {
        "repo": "alphadev-integrations",
        "component": "integrations",
        "phase": 4,
        "order": 10,
        "action": "EXTRACT",
        "paths": (
            "tools/_env.py",
            "tools/xplan_dry_run.py",
            "scripts/harness2_alpha_wiki.py",
            "scripts/openflowkit_pilot.py",
            "scripts/openflowkit_smoke.sh",
        ),
        "future_paths": ("integrations/",),
        "note": "X-Plan/Harness2/OpenFlowKit/Railway/provider adapters; factory/deploy and railway_deploy.sh stay with alphadev-agent-factory until phase-2 extraction completes.",
    },
    {
        "repo": "alphadev-console",
        "component": "console",
        "phase": 5,
        "order": 11,
        "action": "FUTURE",
        "paths": (
            "docs/operations/CONTROL_CENTER.md",
            "docs/operations/CONTROL_CENTER_MVP.md",
        ),
        "future_paths": ("console/",),
        "note": "Proposed UI home; no console source exists yet. Docs are specification references only; standalone console deferred P2.",
    },
)

REPO_BY_NAME = {item["repo"]: item for item in REPO_PLAN}


class BomInputError(Exception):
    """Input/precondition error mapped to CLI exit code 2 and status NOT_RUN."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _normalize_observed_at(value: str | None) -> str:
    if value is None:
        return _utc_now()
    if not isinstance(value, str) or not OBSERVED_AT_RE.match(value):
        raise ValueError("observed_at must be an ISO-8601 UTC timestamp ending in Z")
    return value


def _json_pairs_hook(duplicates: list[str]):
    def hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                duplicates.append(str(key))
            result[key] = value
        return result

    return hook


def _parse_json_with_duplicates(text: str) -> tuple[Any, tuple[str, ...]]:
    duplicates: list[str] = []
    data = json.loads(text, object_pairs_hook=_json_pairs_hook(duplicates))
    return data, tuple(duplicates)


def _parse_yaml_with_duplicates(text: str) -> tuple[Any, tuple[str, ...]]:
    try:
        import yaml  # type: ignore
    except Exception as exc:  # pragma: no cover - exercised only when PyYAML exists/broken
        raise BomInputError("YAML_UNAVAILABLE", f"PyYAML is not available ({type(exc).__name__}); provide a JSON BOM") from exc

    duplicates: list[str] = []

    class _UniqueKeyLoader(yaml.SafeLoader):
        pass

    def _construct_mapping(loader: Any, node: Any, deep: bool = False) -> dict[Any, Any]:
        mapping: dict[Any, Any] = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node, deep=deep)
            if key in mapping:
                duplicates.append(str(key))
            mapping[key] = loader.construct_object(value_node, deep=deep)
        return mapping

    _UniqueKeyLoader.add_constructor(
        yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
        _construct_mapping,
    )
    try:
        data = yaml.load(text, Loader=_UniqueKeyLoader)
    except Exception as exc:
        raise BomInputError("YAML_PARSE_ERROR", f"YAML parse error: {exc}") from exc
    return data, tuple(duplicates)


class LoadedBom:
    __slots__ = ("data", "duplicate_keys", "format", "raw_sha256")

    def __init__(self, data: Any, duplicate_keys: tuple[str, ...], fmt: str, raw_sha256: str) -> None:
        self.data = data
        self.duplicate_keys = duplicate_keys
        self.format = fmt
        self.raw_sha256 = raw_sha256


def load_bom_text(text: str, suffix: str = ".json") -> LoadedBom:
    raw = text.encode("utf-8")
    raw_sha = _sha256_bytes(raw)
    suffix = (suffix or "").lower()
    json_error: Exception | None = None
    if suffix not in (".yaml", ".yml"):
        try:
            data, duplicates = _parse_json_with_duplicates(text)
            return LoadedBom(data, duplicates, "json", raw_sha)
        except json.JSONDecodeError as exc:
            json_error = exc
    else:
        # YAML is optional; JSON content in a .yaml file still works without PyYAML.
        try:
            data, duplicates = _parse_json_with_duplicates(text)
            return LoadedBom(data, duplicates, "json", raw_sha)
        except json.JSONDecodeError as exc:
            json_error = exc
        try:
            data, duplicates = _parse_yaml_with_duplicates(text)
            return LoadedBom(data, duplicates, "yaml", raw_sha)
        except BomInputError as exc:
            if exc.code == "YAML_UNAVAILABLE":
                raise
            raise
    detail = f" at line {json_error.lineno} column {json_error.colno}: {json_error.msg}" if isinstance(json_error, json.JSONDecodeError) else ""
    raise BomInputError("JSON_PARSE_ERROR", f"invalid JSON BOM{detail}")


def load_bom_file(path: str | Path) -> LoadedBom:
    bom_path = Path(path)
    try:
        raw = bom_path.read_bytes()
    except OSError as exc:
        raise BomInputError("INPUT_FILE_ERROR", f"cannot read BOM file: {type(exc).__name__}: {exc.strerror or exc}") from exc
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise BomInputError("INPUT_ENCODING_ERROR", "BOM file is not valid UTF-8") from exc
    return load_bom_text(text, suffix=bom_path.suffix)


# ---------------------------------------------------------------------------
# Git read-only helpers
# ---------------------------------------------------------------------------


def _run_git(
    args: list[str],
    *,
    cwd: str | Path | None = None,
    timeout: int = 60,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    if extra_env:
        env.update(extra_env)
    cmd = ["git"]
    if cwd is not None:
        cmd.extend(["-C", str(cwd)])
    cmd.extend(args)
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        check=False,
    )


def git_head(repo_root: str | Path) -> str | None:
    try:
        proc = _run_git(["rev-parse", "--verify", "HEAD"], cwd=repo_root, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    sha = proc.stdout.strip()
    return sha if SHA40_RE.match(sha) else None


def git_branch(repo_root: str | Path) -> str | None:
    try:
        proc = _run_git(["branch", "--show-current"], cwd=repo_root, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    name = proc.stdout.strip()
    return name or None


def git_status_porcelain(repo_root: str | Path) -> str | None:
    try:
        proc = _run_git(["status", "--porcelain"], cwd=repo_root, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


def git_commits_for_path(repo_root: str | Path, rel_path: str) -> list[str]:
    try:
        proc = _run_git(["log", "--format=%H", "--", rel_path], cwd=repo_root, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if SHA40_RE.match(line.strip())]


def _git_subjects_for_path(repo_root: Path, rel_path: str) -> list[str]:
    proc = _run_git(["log", "--format=%s", "--", rel_path], cwd=repo_root, timeout=60)
    if proc.returncode != 0:
        return []
    return [line for line in proc.stdout.splitlines() if line]


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


class _Findings:
    def __init__(self) -> None:
        self._items: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}

    def add(
        self,
        code: str,
        severity: str,
        message: str,
        *,
        component: str | None = None,
        field: str | None = None,
    ) -> None:
        key = (code, severity, component or "", field or "", message)
        item: dict[str, Any] = {"code": code, "severity": severity, "message": message}
        if component is not None:
            item["component"] = component
        if field is not None:
            item["field"] = field
        self._items[key] = item

    def all(self) -> list[dict[str, Any]]:
        return sorted(
            self._items.values(),
            key=lambda f: (
                0 if f["severity"] == "ERROR" else 1 if f["severity"] == "WARN" else 2,
                f.get("component", ""),
                f.get("field", ""),
                f["code"],
                f["message"],
            ),
        )

    def has_errors(self) -> bool:
        return any(item["severity"] == "ERROR" for item in self._items.values())

    def has_input_errors(self) -> bool:
        return any(
            item["severity"] == "ERROR" and item["code"] in INPUT_ERROR_CODES
            for item in self._items.values()
        )


def _normalize_mode(mode: str) -> str:
    normalized = MODE_ALIASES.get(mode)
    if normalized is None:
        raise ValueError(f"unsupported mode: {mode!r}; expected one of {', '.join(VALID_MODES)}")
    return normalized


def _is_nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_safe_artifact_file(value: Any) -> bool:
    if not isinstance(value, str) or not value or len(value) > 255:
        return False
    if value.startswith("/") or "\\" in value:
        return False
    if not re.match(r"\A[A-Za-z0-9._/-]+\Z", value):
        return False
    segments = value.split("/")
    if any(segment in ("", ".", "..") for segment in segments):
        return False
    return True


def _semver_supported(
    version: str,
    policy: CompatibilityPolicy = DEFAULT_COMPATIBILITY_POLICY,
) -> bool:
    match = SEMVER_RE.match(version)
    if not match:
        return False
    major, minor, patch = (int(match.group(i)) for i in (1, 2, 3))
    return policy.supports_contract_core((major, minor, patch))


def _find_cycles(graph: dict[str, list[str]]) -> list[tuple[str, ...]]:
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
                idx = stack.index(nxt)
                ring = tuple(stack[idx:])
                rotations = [ring[i:] + ring[:i] for i in range(len(ring))]
                cycles.add(min(rotations))
        stack.pop()
        state[node] = 2

    for node in sorted(graph):
        if state.get(node, 0) == 0:
            dfs(node)
    return sorted(cycles)


def _canonical_artifact_candidates(component: str) -> tuple[str, ...]:
    return (
        f"{component}.tar.gz",
        f"{component}.tgz",
        f"{component}.zip",
        f"{component}.whl",
        f"{component}.artifact",
        component,
    )


def _empty_evidence(
    policy: CompatibilityPolicy = DEFAULT_COMPATIBILITY_POLICY,
) -> dict[str, Any]:
    return {
        "artifact_root_supplied": False,
        "artifact_verification": "NOT_RUN",
        "artifact_checks": [],
        "components": [],
        "compatibility_matrix": policy.to_matrix(),
    }


def validate_bom(
    bom: Any,
    mode: str = "draft",
    *,
    source_sha: str | None = None,
    repo_root: str | Path | None = None,
    artifact_root: str | Path | None = None,
    observed_at: str | None = None,
    duplicate_keys: Iterable[str] = (),
    bom_sha256: str | None = None,
    bom_filename: str | None = None,
    compatibility_policy: CompatibilityPolicy = DEFAULT_COMPATIBILITY_POLICY,
) -> dict[str, Any]:
    """Validate a parsed BOM and return a deterministic validation receipt.

    The receipt ``status`` is ``PASS`` when all validation rules for the
    requested mode pass, ``FAIL`` when validation rejects the BOM, and
    ``NOT_RUN`` for input/precondition errors (exit code 2). Draft validation
    PASS means only that the draft BOM is structurally valid; it never claims
    release acceptance or platform qualification.
    """
    mode_norm = _normalize_mode(mode)
    observed = _normalize_observed_at(observed_at)
    policy = compatibility_policy
    findings = _Findings()
    artifact_checks: list[dict[str, Any]] = []

    # Source SHA binding (read-only; local git only). When neither an explicit
    # SHA nor a repository root is supplied, bind to the current directory's
    # HEAD if it is a git repository.
    if repo_root is None and source_sha is None:
        repo_root = "."
    repo_head: str | None = None
    if repo_root is not None:
        repo_head = git_head(repo_root)
    resolved_source_sha: str | None = None
    source_sha_origin: str | None = None
    if source_sha is not None:
        if not isinstance(source_sha, str) or not SHA40_RE.match(source_sha):
            findings.add(
                "INVALID_SOURCE_SHA",
                "ERROR",
                "source SHA must be an exact 40-character lowercase hexadecimal commit SHA",
            )
            if repo_head is not None:
                resolved_source_sha = repo_head
                source_sha_origin = "git_head"
        else:
            resolved_source_sha = source_sha
            source_sha_origin = "explicit"
            if repo_head is not None and source_sha != repo_head:
                findings.add(
                    "SOURCE_SHA_MISMATCH",
                    "ERROR",
                    f"explicit source SHA {source_sha} does not match repository HEAD {repo_head}",
                )
    elif repo_head is not None:
        resolved_source_sha = repo_head
        source_sha_origin = "git_head"
    else:
        findings.add(
            "SOURCE_SHA_UNAVAILABLE",
            "ERROR",
            "exact source SHA unavailable: provide --source-sha or run against a git repository",
        )

    is_release_candidate = mode_norm == "release_candidate"
    if not isinstance(bom, dict):
        findings.add("INVALID_BOM", "ERROR", "BOM root must be a JSON object")
        bom = {}

    # Duplicate keys from the parser hook cannot survive decoding; reject them here.
    for key in sorted(set(duplicate_keys)):
        if key in CANONICAL_COMPONENTS:
            findings.add(
                "DUPLICATE_COMPONENT",
                "ERROR",
                f"duplicate component entry: {key}",
                component=key,
            )
        else:
            findings.add("DUPLICATE_KEY", "ERROR", f"duplicate JSON object key: {key}")

    allowed_top = {"schema_version", "release_id", "candidate_sha", "components", "compatibility", "acceptance"}
    for key in sorted(set(bom) - allowed_top):
        findings.add("UNKNOWN_FIELD", "ERROR", f"unknown top-level field: {key}", field=key)
    for key in ("schema_version", "release_id", "components", "compatibility", "acceptance"):
        if key not in bom:
            findings.add("MISSING_FIELD", "ERROR", f"missing required top-level field: {key}", field=key)

    if bom.get("schema_version") != SCHEMA_VERSION:
        findings.add(
            "UNSUPPORTED_SCHEMA_VERSION",
            "ERROR",
            f"schema_version must be {SCHEMA_VERSION!r}, got {bom.get('schema_version')!r}",
            field="schema_version",
        )
    if not _is_nonempty_str(bom.get("release_id")):
        findings.add("INVALID_RELEASE_ID", "ERROR", "release_id must be a non-empty string", field="release_id")

    candidate_sha = bom.get("candidate_sha")
    if candidate_sha is not None and (not isinstance(candidate_sha, str) or not SHA40_RE.match(candidate_sha)):
        findings.add(
            "INVALID_CANDIDATE_SHA",
            "ERROR",
            "candidate_sha must be an exact 40-character lowercase hexadecimal commit SHA",
            field="candidate_sha",
        )
        candidate_sha = None
    if is_release_candidate and candidate_sha is None:
        findings.add(
            "MISSING_CANDIDATE_SHA",
            "ERROR",
            "release-candidate mode requires candidate_sha as an exact 40-hex commit SHA",
            field="candidate_sha",
        )

    components_raw = bom.get("components")
    if not isinstance(components_raw, dict):
        findings.add("INVALID_COMPONENTS", "ERROR", "components must be an object")
        components: dict[str, Any] = {}
    else:
        components = components_raw

    for name in sorted(components):
        if name not in CANONICAL_COMPONENTS:
            findings.add("UNKNOWN_COMPONENT", "ERROR", f"unknown component: {name}", component=name)

    present: dict[str, Any] = {name: value for name, value in components.items() if name in CANONICAL_COMPONENTS}
    if is_release_candidate:
        for name in CANONICAL_COMPONENTS:
            if name not in present:
                findings.add(
                    "MISSING_COMPONENT",
                    "ERROR",
                    f"release-candidate mode requires mandatory component: {name}",
                    component=name,
                )

    normalized_versions: dict[str, str] = {}
    normalized_shas: dict[str, str] = {}
    normalized_artifacts: dict[str, str] = {}
    dependency_graph: dict[str, list[str]] = {}

    for name in CANONICAL_COMPONENTS:
        if name not in present:
            continue
        entry = present[name]
        if not isinstance(entry, dict):
            findings.add("INVALID_COMPONENT", "ERROR", f"component {name} must be an object", component=name)
            dependency_graph[name] = []
            continue

        allowed_component = {"version", "git_sha", "artifact_digest", "artifact_file", "dependencies"}
        for key in sorted(set(entry) - allowed_component):
            findings.add(
                "UNKNOWN_FIELD",
                "ERROR",
                f"unknown field in component {name}: {key}",
                component=name,
                field=f"{name}.{key}",
            )
        for key in ("version", "git_sha", "artifact_digest", "dependencies"):
            if key not in entry:
                findings.add(
                    "MISSING_FIELD",
                    "ERROR",
                    f"component {name} missing required field: {key}",
                    component=name,
                    field=f"{name}.{key}",
                )

        version = entry.get("version")
        if version is not None:
            if not isinstance(version, str) or not SEMVER_RE.match(version):
                findings.add(
                    "INVALID_VERSION",
                    "ERROR",
                    f"component {name} version must be a semantic version or null",
                    component=name,
                    field=f"{name}.version",
                )
            else:
                normalized_versions[name] = version
        elif is_release_candidate:
            findings.add(
                "MISSING_VERSION",
                "ERROR",
                f"release-candidate mode requires a pinned semantic version for {name}",
                component=name,
                field=f"{name}.version",
            )

        sha = entry.get("git_sha")
        if sha is not None:
            if not isinstance(sha, str) or not SHA40_RE.match(sha):
                findings.add(
                    "INVALID_GIT_SHA",
                    "ERROR",
                    f"component {name} git_sha must be an exact 40-character lowercase hexadecimal commit SHA",
                    component=name,
                    field=f"{name}.git_sha",
                )
            else:
                normalized_shas[name] = sha
        elif is_release_candidate:
            findings.add(
                "MISSING_GIT_SHA",
                "ERROR",
                f"release-candidate mode requires an exact 40-hex git SHA for {name}",
                component=name,
                field=f"{name}.git_sha",
            )

        digest = entry.get("artifact_digest")
        if digest is not None:
            if not isinstance(digest, str) or not DIGEST_RE.match(digest):
                findings.add(
                    "INVALID_ARTIFACT_DIGEST",
                    "ERROR",
                    f"component {name} artifact_digest must be sha256:<64 lowercase hex> or null",
                    component=name,
                    field=f"{name}.artifact_digest",
                )
            else:
                normalized_artifacts[name] = digest
        elif is_release_candidate:
            findings.add(
                "MISSING_ARTIFACT_DIGEST",
                "ERROR",
                f"release-candidate mode requires a sha256 artifact digest for {name}",
                component=name,
                field=f"{name}.artifact_digest",
            )

        artifact_file = entry.get("artifact_file")
        if artifact_file is not None and not _is_safe_artifact_file(artifact_file):
            findings.add(
                "INVALID_ARTIFACT_FILE",
                "ERROR",
                f"component {name} artifact_file must be a safe relative path under --artifact-root",
                component=name,
                field=f"{name}.artifact_file",
            )

        dependencies = entry.get("dependencies")
        if dependencies is None:
            if "dependencies" in entry:
                findings.add(
                    "INVALID_DEPENDENCIES",
                    "ERROR",
                    f"component {name} dependencies must be an object, not null",
                    component=name,
                    field=f"{name}.dependencies",
                )
            dependency_graph[name] = []
            continue
        if not isinstance(dependencies, dict):
            findings.add(
                "INVALID_DEPENDENCIES",
                "ERROR",
                f"component {name} dependencies must be an object",
                component=name,
                field=f"{name}.dependencies",
            )
            dependency_graph[name] = []
            continue
        graph_edges: list[str] = []
        for dep_name in sorted(dependencies):
            pin = dependencies[dep_name]
            field_name = f"{name}.dependencies.{dep_name}"
            if dep_name not in CANONICAL_COMPONENTS:
                findings.add(
                    "UNKNOWN_COMPONENT",
                    "ERROR",
                    f"component {name} depends on unknown component: {dep_name}",
                    component=name,
                    field=field_name,
                )
            else:
                graph_edges.append(dep_name)
            pin_match = PIN_RE.match(pin) if isinstance(pin, str) else None
            if pin_match is None:
                findings.add(
                    "UNPINNED_DEPENDENCY",
                    "ERROR",
                    f"dependency {name}->{dep_name} must use an exact '==X.Y.Z' semantic-version pin; ranges, tags and branch refs are rejected",
                    component=name,
                    field=field_name,
                )
            else:
                pinned_version = pin_match.group(1)
                target_version = normalized_versions.get(dep_name)
                if target_version is not None and pinned_version != target_version:
                    findings.add(
                        "DEPENDENCY_PIN_MISMATCH",
                        "ERROR",
                        f"dependency {name}->{dep_name} pins {pinned_version}, but {dep_name} is {target_version}",
                        component=name,
                        field=field_name,
                    )
        dependency_graph[name] = graph_edges

    for cycle in _find_cycles(dependency_graph):
        path = " -> ".join([*cycle, cycle[0]])
        findings.add(
            "DEPENDENCY_CYCLE",
            "ERROR",
            f"component dependency cycle: {path}",
            component=cycle[0],
            field="dependencies",
        )

    # Compatibility contract/database matrix and integration receipt binding.
    compat_raw = bom.get("compatibility")
    if not isinstance(compat_raw, dict):
        findings.add("INVALID_COMPATIBILITY", "ERROR", "compatibility must be an object")
        compat: dict[str, Any] = {}
    else:
        compat = compat_raw

    allowed_compat = {"contract_version", "database_revision", "integration_receipt"}
    for key in sorted(set(compat) - allowed_compat):
        findings.add("UNKNOWN_FIELD", "ERROR", f"unknown compatibility field: {key}", field=f"compatibility.{key}")
    for key in ("contract_version", "database_revision", "integration_receipt"):
        if key not in compat:
            findings.add("MISSING_FIELD", "ERROR", f"missing compatibility field: {key}", field=f"compatibility.{key}")

    contract_version = compat.get("contract_version")
    if contract_version is not None:
        if not isinstance(contract_version, str) or not SEMVER_RE.match(contract_version):
            findings.add(
                "INVALID_CONTRACT_VERSION",
                "ERROR",
                "compatibility.contract_version must be a semantic version or null",
                field="compatibility.contract_version",
            )
        else:
            if not _semver_supported(contract_version, policy):
                findings.add(
                    "INCOMPATIBLE_CONTRACT_VERSION",
                    "ERROR",
                    f"contract_version {contract_version} is outside supported matrix {policy.contract_range}",
                    field="compatibility.contract_version",
                )
            contracts_version = normalized_versions.get("contracts")
            if contracts_version is not None and contracts_version != contract_version:
                findings.add(
                    "CONTRACT_VERSION_MISMATCH",
                    "ERROR",
                    f"compatibility.contract_version {contract_version} does not match contracts component version {contracts_version}",
                    component="contracts",
                    field="compatibility.contract_version",
                )
    elif is_release_candidate:
        findings.add(
            "MISSING_CONTRACT_VERSION",
            "ERROR",
            "release-candidate mode requires compatibility.contract_version",
            field="compatibility.contract_version",
        )

    database_revision = compat.get("database_revision")
    if database_revision is not None:
        if not _is_int(database_revision) or database_revision < 1:
            findings.add(
                "INVALID_DATABASE_REVISION",
                "ERROR",
                "compatibility.database_revision must be a positive integer or null",
                field="compatibility.database_revision",
            )
        elif not policy.supports_database_revision(database_revision):
            findings.add(
                "INCOMPATIBLE_DATABASE_REVISION",
                "ERROR",
                f"database_revision {database_revision} is outside supported matrix {list(policy.database_revisions)}",
                field="compatibility.database_revision",
            )
    elif is_release_candidate:
        findings.add(
            "MISSING_DATABASE_REVISION",
            "ERROR",
            "release-candidate mode requires compatibility.database_revision",
            field="compatibility.database_revision",
        )

    receipt_raw = compat.get("integration_receipt")
    if receipt_raw is None:
        if is_release_candidate:
            findings.add(
                "MISSING_INTEGRATION_RECEIPT",
                "ERROR",
                "release-candidate mode requires compatibility.integration_receipt",
                field="compatibility.integration_receipt",
            )
    elif not isinstance(receipt_raw, dict):
        findings.add(
            "INVALID_INTEGRATION_RECEIPT",
            "ERROR",
            "compatibility.integration_receipt must be an object or null",
            field="compatibility.integration_receipt",
        )
    else:
        allowed_receipt = {"receipt_id", "candidate_sha", "component_shas", "status", "evidence_ref"}
        for key in sorted(set(receipt_raw) - allowed_receipt):
            findings.add(
                "UNKNOWN_FIELD",
                "ERROR",
                f"unknown integration_receipt field: {key}",
                field=f"compatibility.integration_receipt.{key}",
            )
        for key in ("receipt_id", "candidate_sha", "component_shas", "status", "evidence_ref"):
            if is_release_candidate and key not in receipt_raw:
                findings.add(
                    "MISSING_FIELD",
                    "ERROR",
                    f"integration_receipt missing required field: {key}",
                    field=f"compatibility.integration_receipt.{key}",
                )

        receipt_id = receipt_raw.get("receipt_id")
        if receipt_id is not None and not _is_nonempty_str(receipt_id):
            findings.add(
                "INVALID_INTEGRATION_RECEIPT",
                "ERROR",
                "integration_receipt.receipt_id must be a non-empty string or null",
                field="compatibility.integration_receipt.receipt_id",
            )
        elif is_release_candidate and not _is_nonempty_str(receipt_id):
            findings.add(
                "MISSING_RECEIPT_ID",
                "ERROR",
                "release-candidate integration_receipt requires receipt_id",
                field="compatibility.integration_receipt.receipt_id",
            )

        receipt_evidence = receipt_raw.get("evidence_ref")
        if receipt_evidence is not None and not _is_nonempty_str(receipt_evidence):
            findings.add(
                "INVALID_INTEGRATION_RECEIPT",
                "ERROR",
                "integration_receipt.evidence_ref must be a non-empty string or null",
                field="compatibility.integration_receipt.evidence_ref",
            )
        elif is_release_candidate and not _is_nonempty_str(receipt_evidence):
            findings.add(
                "MISSING_INTEGRATION_EVIDENCE",
                "ERROR",
                "release-candidate integration_receipt requires evidence_ref",
                field="compatibility.integration_receipt.evidence_ref",
            )

        receipt_status = receipt_raw.get("status")
        if receipt_status is None:
            findings.add(
                "INVALID_INTEGRATION_RECEIPT",
                "ERROR",
                "integration_receipt.status is required",
                field="compatibility.integration_receipt.status",
            )
        elif receipt_status not in ACCEPTANCE_STATUSES:
            findings.add(
                "INVALID_STATUS",
                "ERROR",
                f"integration_receipt.status must be one of {list(ACCEPTANCE_STATUSES)}",
                field="compatibility.integration_receipt.status",
            )
        elif not is_release_candidate:
            if receipt_status not in DRAFT_ALLOWED_STATUSES:
                findings.add(
                    "DRAFT_STATUS_NOT_ALLOWED",
                    "ERROR",
                    f"draft integration_receipt.status must be NOT_RUN or UNKNOWN, got {receipt_status}",
                    field="compatibility.integration_receipt.status",
                )
        elif receipt_status != "PASS":
            findings.add(
                "INTEGRATION_RECEIPT_NOT_PASS",
                "ERROR",
                f"release-candidate integration_receipt.status must be PASS, got {receipt_status}; UNKNOWN/NOT_RUN are not PASS",
                field="compatibility.integration_receipt.status",
            )

        receipt_candidate = receipt_raw.get("candidate_sha")
        if receipt_candidate is not None:
            if not isinstance(receipt_candidate, str) or not SHA40_RE.match(receipt_candidate):
                findings.add(
                    "INVALID_RECEIPT_CANDIDATE_SHA",
                    "ERROR",
                    "integration_receipt.candidate_sha must be an exact 40-hex commit SHA or null",
                    field="compatibility.integration_receipt.candidate_sha",
                )
            elif is_release_candidate and candidate_sha is not None and receipt_candidate != candidate_sha:
                findings.add(
                    "STALE_INTEGRATION_RECEIPT_SHA",
                    "ERROR",
                    f"integration_receipt.candidate_sha {receipt_candidate} does not match BOM candidate_sha {candidate_sha}",
                    field="compatibility.integration_receipt.candidate_sha",
                )
            elif not is_release_candidate and candidate_sha is not None and receipt_candidate != candidate_sha:
                findings.add(
                    "STALE_INTEGRATION_RECEIPT_SHA",
                    "ERROR",
                    f"integration_receipt.candidate_sha {receipt_candidate} does not match BOM candidate_sha {candidate_sha}",
                    field="compatibility.integration_receipt.candidate_sha",
                )
        elif is_release_candidate:
            findings.add(
                "STALE_INTEGRATION_RECEIPT_SHA",
                "ERROR",
                "release-candidate integration_receipt.candidate_sha is required to bind the exact candidate SHA",
                field="compatibility.integration_receipt.candidate_sha",
            )

        component_shas_raw = receipt_raw.get("component_shas")
        if component_shas_raw is None:
            if is_release_candidate:
                findings.add(
                    "STALE_INTEGRATION_RECEIPT_SHA",
                    "ERROR",
                    "release-candidate integration_receipt.component_shas is required to bind exact component SHAs",
                    field="compatibility.integration_receipt.component_shas",
                )
        elif not isinstance(component_shas_raw, dict):
            findings.add(
                "INVALID_RECEIPT_COMPONENT_SHAS",
                "ERROR",
                "integration_receipt.component_shas must be an object or null",
                field="compatibility.integration_receipt.component_shas",
            )
        else:
            for comp_name in sorted(component_shas_raw):
                if comp_name not in CANONICAL_COMPONENTS:
                    findings.add(
                        "UNKNOWN_COMPONENT",
                        "ERROR",
                        f"integration_receipt.component_shas contains unknown component: {comp_name}",
                        component=comp_name,
                        field="compatibility.integration_receipt.component_shas",
                    )
            for comp_name in CANONICAL_COMPONENTS:
                rec_sha = component_shas_raw.get(comp_name)
                comp_sha = normalized_shas.get(comp_name)
                if rec_sha is not None and (not isinstance(rec_sha, str) or not SHA40_RE.match(rec_sha)):
                    findings.add(
                        "INVALID_RECEIPT_COMPONENT_SHA",
                        "ERROR",
                        f"integration_receipt.component_shas.{comp_name} must be an exact 40-hex commit SHA or null",
                        component=comp_name,
                        field="compatibility.integration_receipt.component_shas",
                    )
                elif is_release_candidate:
                    if comp_name not in component_shas_raw or rec_sha is None:
                        findings.add(
                            "STALE_INTEGRATION_RECEIPT_SHA",
                            "ERROR",
                            f"integration_receipt.component_shas is missing exact SHA for {comp_name}",
                            component=comp_name,
                            field="compatibility.integration_receipt.component_shas",
                        )
                    elif comp_sha is None:
                        findings.add(
                            "STALE_INTEGRATION_RECEIPT_SHA",
                            "ERROR",
                            f"integration_receipt SHA for {comp_name} cannot match a missing or invalid component git_sha",
                            component=comp_name,
                            field="compatibility.integration_receipt.component_shas",
                        )
                    elif rec_sha != comp_sha:
                        findings.add(
                            "STALE_INTEGRATION_RECEIPT_SHA",
                            "ERROR",
                            f"integration_receipt SHA {rec_sha} for {comp_name} does not match component git_sha {comp_sha}",
                            component=comp_name,
                            field="compatibility.integration_receipt.component_shas",
                        )
                elif rec_sha is not None and comp_sha is not None and rec_sha != comp_sha:
                    findings.add(
                        "STALE_INTEGRATION_RECEIPT_SHA",
                        "ERROR",
                        f"integration_receipt SHA {rec_sha} for {comp_name} does not match component git_sha {comp_sha}",
                        component=comp_name,
                        field="compatibility.integration_receipt.component_shas",
                    )

    # Acceptance status/evidence.
    acceptance_raw = bom.get("acceptance")
    if not isinstance(acceptance_raw, dict):
        findings.add("INVALID_ACCEPTANCE", "ERROR", "acceptance must be an object")
        acceptance: dict[str, Any] = {}
    else:
        acceptance = acceptance_raw
    allowed_acceptance = {"status", "evidence_refs"}
    for key in sorted(set(acceptance) - allowed_acceptance):
        findings.add("UNKNOWN_FIELD", "ERROR", f"unknown acceptance field: {key}", field=f"acceptance.{key}")
    for key in ("status", "evidence_refs"):
        if key not in acceptance:
            findings.add("MISSING_FIELD", "ERROR", f"missing acceptance field: {key}", field=f"acceptance.{key}")

    acceptance_status = acceptance.get("status")
    if acceptance_status is None:
        findings.add("INVALID_ACCEPTANCE_STATUS", "ERROR", "acceptance.status is required", field="acceptance.status")
    elif acceptance_status not in ACCEPTANCE_STATUSES:
        findings.add(
            "INVALID_ACCEPTANCE_STATUS",
            "ERROR",
            f"acceptance.status must be one of {list(ACCEPTANCE_STATUSES)}",
            field="acceptance.status",
        )
    elif not is_release_candidate:
        if acceptance_status not in DRAFT_ALLOWED_STATUSES:
            findings.add(
                "DRAFT_STATUS_NOT_ALLOWED",
                "ERROR",
                f"draft acceptance.status must be NOT_RUN or UNKNOWN, got {acceptance_status}",
                field="acceptance.status",
            )
    elif acceptance_status != "PASS":
        findings.add(
            "ACCEPTANCE_NOT_PASS",
            "ERROR",
            f"release-candidate acceptance.status must be PASS with evidence, got {acceptance_status}; UNKNOWN/NOT_RUN are not PASS",
            field="acceptance.status",
        )

    evidence_refs = acceptance.get("evidence_refs")
    if evidence_refs is None:
        if is_release_candidate:
            findings.add(
                "MISSING_ACCEPTANCE_EVIDENCE",
                "ERROR",
                "release-candidate acceptance.evidence_refs must be a non-empty list",
                field="acceptance.evidence_refs",
            )
        evidence_refs = []
    elif not isinstance(evidence_refs, list):
        findings.add(
            "INVALID_ACCEPTANCE_EVIDENCE",
            "ERROR",
            "acceptance.evidence_refs must be a list of non-empty strings",
            field="acceptance.evidence_refs",
        )
        evidence_refs = []
    else:
        for idx, ref in enumerate(evidence_refs):
            if not _is_nonempty_str(ref):
                findings.add(
                    "INVALID_ACCEPTANCE_EVIDENCE",
                    "ERROR",
                    f"acceptance.evidence_refs[{idx}] must be a non-empty string",
                    field="acceptance.evidence_refs",
                )
        if is_release_candidate and not evidence_refs:
            findings.add(
                "MISSING_ACCEPTANCE_EVIDENCE",
                "ERROR",
                "release-candidate acceptance.evidence_refs must not be empty",
                field="acceptance.evidence_refs",
            )

    # Optional local artifact digest verification.
    artifact_root_supplied = artifact_root is not None
    artifact_root_path = Path(artifact_root) if artifact_root is not None else None
    artifact_root_ok = artifact_root_path is not None and artifact_root_path.is_dir()
    if artifact_root_supplied and artifact_root_path is not None:
        for name in CANONICAL_COMPONENTS:
            entry = present.get(name)
            if not isinstance(entry, dict):
                continue
            expected = entry.get("artifact_digest")
            if expected is None:
                artifact_checks.append(
                    {
                        "component": name,
                        "status": "SKIPPED",
                        "reason": "digest_null",
                        "expected_digest": None,
                        "actual_digest": None,
                        "file": None,
                    }
                )
                continue
            if not isinstance(expected, str) or not DIGEST_RE.match(expected):
                artifact_checks.append(
                    {
                        "component": name,
                        "status": "SKIPPED",
                        "reason": "digest_invalid",
                        "expected_digest": expected if isinstance(expected, str) else None,
                        "actual_digest": None,
                        "file": None,
                    }
                )
                continue
            artifact_file = entry.get("artifact_file")
            if artifact_file is not None and not _is_safe_artifact_file(artifact_file):
                artifact_checks.append(
                    {
                        "component": name,
                        "status": "INVALID",
                        "reason": "unsafe_artifact_file",
                        "expected_digest": expected,
                        "actual_digest": None,
                        "file": None,
                    }
                )
                continue
            if not artifact_root_ok:
                rel_file = artifact_file if isinstance(artifact_file, str) else f"{name}.tar.gz"
                findings.add(
                    "ARTIFACT_MISSING",
                    "ERROR",
                    f"artifact for {name} not found: artifact_root directory is missing",
                    component=name,
                    field=f"{name}.artifact_digest",
                )
                artifact_checks.append(
                    {
                        "component": name,
                        "status": "MISSING",
                        "reason": "artifact_root_missing",
                        "expected_digest": expected,
                        "actual_digest": None,
                        "file": rel_file,
                    }
                )
                continue
            candidates = (artifact_file,) if isinstance(artifact_file, str) else _canonical_artifact_candidates(name)
            chosen: Path | None = None
            chosen_rel: str | None = None
            assert artifact_root_path is not None
            root_resolved = artifact_root_path.resolve()
            for rel in candidates:
                try:
                    candidate_path = (artifact_root_path / rel).resolve()
                    candidate_path.relative_to(root_resolved)
                except (ValueError, OSError):
                    continue
                if candidate_path.is_file():
                    chosen = candidate_path
                    chosen_rel = rel
                    break
            if chosen is None or chosen_rel is None:
                rel_file = artifact_file if isinstance(artifact_file, str) else candidates[0]
                findings.add(
                    "ARTIFACT_MISSING",
                    "ERROR",
                    f"artifact for {name} not found under artifact root (expected file: {rel_file})",
                    component=name,
                    field=f"{name}.artifact_digest",
                )
                artifact_checks.append(
                    {
                        "component": name,
                        "status": "MISSING",
                        "reason": "file_not_found",
                        "expected_digest": expected,
                        "actual_digest": None,
                        "file": rel_file,
                    }
                )
                continue
            actual = "sha256:" + _file_sha256(chosen)
            matched = actual == expected
            artifact_checks.append(
                {
                    "component": name,
                    "status": "PASS" if matched else "MISMATCH",
                    "reason": None,
                    "expected_digest": expected,
                    "actual_digest": actual,
                    "file": chosen_rel,
                }
            )
            if not matched:
                findings.add(
                    "ARTIFACT_DIGEST_MISMATCH",
                    "ERROR",
                    f"artifact digest mismatch for {name} ({chosen_rel}): expected {expected}, got {actual}",
                    component=name,
                    field=f"{name}.artifact_digest",
                )

    if artifact_root_supplied:
        statuses = {check["status"] for check in artifact_checks}
        if any(status in ("MISSING", "MISMATCH", "INVALID") for status in statuses):
            artifact_verification = "FAIL"
        elif any(status == "SKIPPED" for status in statuses):
            artifact_verification = "PARTIAL"
        elif statuses:
            artifact_verification = "PASS"
        else:
            artifact_verification = "NOT_RUN"
    else:
        artifact_verification = "NOT_RUN"
        if is_release_candidate:
            findings.add(
                "ARTIFACT_VERIFICATION_NOT_RUN",
                "WARN",
                "artifact digest verification was not run; pass --artifact-root to verify local artifact bytes",
                field="artifact_root",
            )

    # Evidence summary (deterministic, sorted).
    canonical_sha = canonical_json_sha256(bom)
    component_summary: list[dict[str, Any]] = []
    for name in CANONICAL_COMPONENTS:
        if name not in present:
            continue
        entry = present[name] if isinstance(present[name], dict) else {}
        deps = entry.get("dependencies")
        component_summary.append(
            {
                "component": name,
                "version": entry.get("version"),
                "git_sha": entry.get("git_sha"),
                "artifact_digest": entry.get("artifact_digest"),
                "dependencies": sorted(deps) if isinstance(deps, dict) else [],
            }
        )
    artifact_checks.sort(key=lambda item: (item["component"], item["file"] or "", item["status"]))

    error_items = [item for item in findings.all() if item["severity"] == "ERROR"]
    if findings.has_input_errors():
        status = "NOT_RUN"
        verdict = "INPUT_ERROR"
    elif error_items:
        status = "FAIL"
        verdict = "REJECTED"
    else:
        status = "PASS"
        verdict = "RELEASE_CANDIDATE_VALID" if is_release_candidate else "DRAFT_VALID"

    receipt: dict[str, Any] = {
        "schema": VALIDATION_SCHEMA,
        "bom_schema_version": bom.get("schema_version") if isinstance(bom, dict) else None,
        "mode": mode_norm,
        "release_id": bom.get("release_id") if isinstance(bom, dict) else None,
        "status": status,
        "verdict": verdict,
        "valid": status == "PASS",
        "scope": "release-bom contract validation only; not platform acceptance, deployment approval or production qualification",
        "acceptance_status": acceptance_status if isinstance(acceptance_status, str) else None,
        "source_sha": resolved_source_sha,
        "source_sha_origin": source_sha_origin,
        "observed_at": observed,
        "bom_sha256": canonical_sha,
        "bom_file_sha256": bom_sha256,
        "bom_filename": bom_filename,
        "findings": findings.all(),
        "evidence": {
            "artifact_root_supplied": artifact_root_supplied,
            "artifact_verification": artifact_verification,
            "artifact_checks": artifact_checks,
            "components": component_summary,
            "compatibility_matrix": policy.to_matrix(),
        },
    }
    return receipt


def validate_bom_text(
    text: str,
    mode: str = "draft",
    *,
    filename: str | None = None,
    repo_root: str | Path | None = None,
    source_sha: str | None = None,
    artifact_root: str | Path | None = None,
    observed_at: str | None = None,
) -> dict[str, Any]:
    suffix = Path(filename).suffix if filename else ".json"
    loaded = load_bom_text(text, suffix=suffix)
    return validate_bom(
        loaded.data,
        mode,
        source_sha=source_sha,
        repo_root=repo_root,
        artifact_root=artifact_root,
        observed_at=observed_at,
        duplicate_keys=loaded.duplicate_keys,
        bom_sha256=loaded.raw_sha256,
        bom_filename=Path(filename).name if filename else None,
    )


def validate_bom_file(
    path: str | Path,
    mode: str = "draft",
    *,
    repo_root: str | Path | None = None,
    source_sha: str | None = None,
    artifact_root: str | Path | None = None,
    observed_at: str | None = None,
) -> dict[str, Any]:
    loaded = load_bom_file(path)
    return validate_bom(
        loaded.data,
        mode,
        source_sha=source_sha,
        repo_root=repo_root,
        artifact_root=artifact_root,
        observed_at=observed_at,
        duplicate_keys=loaded.duplicate_keys,
        bom_sha256=loaded.raw_sha256,
        bom_filename=Path(path).name,
    )


# ---------------------------------------------------------------------------
# Extraction planning and bounded local candidate proof
# ---------------------------------------------------------------------------


def build_extraction_plan(repo_root: str | Path, *, observed_at: str | None = None) -> dict[str, Any]:
    """Inspect the current repository read-only and emit the proposed plan."""
    observed = _normalize_observed_at(observed_at)
    root = Path(repo_root)
    head = git_head(root)
    if head is None:
        raise BomInputError("SOURCE_NOT_GIT_REPO", f"not a git repository or HEAD unavailable: {root}")
    branch = git_branch(root)
    status_before = git_status_porcelain(root)

    repositories: list[dict[str, Any]] = []
    for item in sorted(REPO_PLAN, key=lambda entry: entry["order"]):
        path_entries: list[dict[str, Any]] = []
        unique_commits: list[str] = []
        seen_commits: set[str] = set()
        for rel_path in item["paths"]:
            exists = (root / rel_path.rstrip("/")).exists()
            commits = git_commits_for_path(root, rel_path)
            for commit in commits:
                if commit not in seen_commits:
                    seen_commits.add(commit)
                    unique_commits.append(commit)
            path_entries.append(
                {
                    "path": rel_path,
                    "exists": exists,
                    "commit_count": len(commits),
                    "commits": commits,
                }
            )
        future_entries = [
            {"path": rel_path, "exists": (root / rel_path.rstrip("/")).exists()}
            for rel_path in item["future_paths"]
        ]
        repositories.append(
            {
                "repo": item["repo"],
                "component": item["component"],
                "phase": item["phase"],
                "order": item["order"],
                "action": item["action"],
                "note": item["note"],
                "candidate_paths": path_entries,
                "future_paths": future_entries,
                "commit_count": len(unique_commits),
                "commits": unique_commits,
            }
        )

    head_after = git_head(root)
    status_after = git_status_porcelain(root)
    if head_after != head or status_after != status_before:
        raise BomInputError("SOURCE_MUTATED", "read-only extraction plan detected a source repository change")

    return {
        "schema": PLAN_SCHEMA,
        "status": "PASS",
        "verdict": "PLAN_EMITTED",
        "read_only": True,
        "source_sha": head,
        "branch": branch,
        "source_dirty": bool(status_before),
        "observed_at": observed,
        "proposed_repositories": len(repositories),
        "repositories_existing_in_worktree": sum(
            1
            for repo in repositories
            if any(entry["exists"] and entry["path"] not in ("docs/operations/CONTROL_CENTER.md", "docs/operations/CONTROL_CENTER_MVP.md") for entry in repo["candidate_paths"])
        ),
        "extraction_order": [repo["repo"] for repo in repositories],
        "phases": [
            {"phase": phase, "repos": [repo["repo"] for repo in repositories if repo["phase"] == phase]}
            for phase in sorted({repo["phase"] for repo in repositories})
        ],
        "repositories": repositories,
        "notes": [
            "All alphadev-* repositories are proposals; none have been created.",
            "Plan inspection uses only local read-only git commands; no remote calls, pushes or repository settings changes.",
            "LVH pointer remains unresolved; reusable CI baseline is existing X2B ci/module/scripts.ci and 4Prime pipelines.",
            "Overlapping documentation/test boundaries must be resolved before executing any extraction; no extraction is performed by this command.",
            "Bounded extraction proof target: factory/ -> alphadev-agent-factory via extract-candidate in a temporary directory.",
        ],
    }


def _verification_error_receipt(
    *,
    repo_name: str,
    source_path: str,
    target_dir: Path,
    source_sha: str | None,
    source_branch: str | None,
    candidate_branch: str,
    observed_at: str,
    status: str,
    reason: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    receipt: dict[str, Any] = {
        "schema": EXTRACTION_SCHEMA,
        "status": status,
        "verdict": "EXTRACTION_CANDIDATE_PRESERVED" if status == "PASS" else "NOT_RUN" if status == "NOT_RUN" else "FAIL",
        "reason": reason,
        "repo_name": repo_name,
        "source_path": source_path,
        "source_sha": source_sha,
        "source_branch": source_branch,
        "target_dir": str(target_dir),
        "candidate_branch": candidate_branch,
        "source_unchanged": None,
        "history_preserved": False,
        "candidate_head_sha": None,
        "source_commit_count": None,
        "candidate_commit_count": None,
        "commit_messages_preserved": False,
        "commit_messages": [],
        "observed_at": observed_at,
        "details": details or {},
    }
    return receipt


def extract_candidate(
    repo_root: str | Path,
    source_path: str,
    target_dir: str | Path,
    *,
    repo_name: str,
    candidate_branch: str | None = None,
    observed_at: str | None = None,
    timeout: int = 180,
) -> dict[str, Any]:
    """Create a bounded local git candidate for one module in a temp target.

    Uses ``git clone --no-hardlinks`` plus
    ``git filter-branch --prune-empty --subdirectory-filter`` on the clone.
    The source repository is only read. Failures/timeouts return explicit
    ``NOT_RUN`` receipts with a reason; history preservation is verified, not
    assumed.
    """
    observed = _normalize_observed_at(observed_at)
    root = Path(repo_root)
    target = Path(target_dir)
    rel_path = source_path.strip().rstrip("/")
    cand_branch = candidate_branch or f"candidate/{repo_name}"

    if not rel_path or rel_path.startswith("/") or ".." in Path(rel_path).parts or "\\" in rel_path:
        return _verification_error_receipt(
            repo_name=repo_name,
            source_path=source_path,
            target_dir=target,
            source_sha=None,
            source_branch=None,
            candidate_branch=cand_branch,
            observed_at=observed,
            status="NOT_RUN",
            reason="INVALID_SOURCE_PATH",
        )

    head_before = git_head(root)
    if head_before is None:
        return _verification_error_receipt(
            repo_name=repo_name,
            source_path=rel_path,
            target_dir=target,
            source_sha=None,
            source_branch=None,
            candidate_branch=cand_branch,
            observed_at=observed,
            status="NOT_RUN",
            reason="SOURCE_NOT_GIT_REPO",
        )
    branch_before = git_branch(root)
    status_before = git_status_porcelain(root)

    probe = _run_git(["cat-file", "-e", f"HEAD:{rel_path}"], cwd=root, timeout=15)
    if probe.returncode != 0:
        return _verification_error_receipt(
            repo_name=repo_name,
            source_path=rel_path,
            target_dir=target,
            source_sha=head_before,
            source_branch=branch_before,
            candidate_branch=cand_branch,
            observed_at=observed,
            status="NOT_RUN",
            reason="SOURCE_PATH_NOT_IN_HEAD",
        )

    source_commits = git_commits_for_path(root, rel_path)
    source_messages = _git_subjects_for_path(root, rel_path)
    if not source_commits:
        return _verification_error_receipt(
            repo_name=repo_name,
            source_path=rel_path,
            target_dir=target,
            source_sha=head_before,
            source_branch=branch_before,
            candidate_branch=cand_branch,
            observed_at=observed,
            status="NOT_RUN",
            reason="NO_COMMITS_TOUCHING_SOURCE_PATH",
        )

    if target.exists():
        return _verification_error_receipt(
            repo_name=repo_name,
            source_path=rel_path,
            target_dir=target,
            source_sha=head_before,
            source_branch=branch_before,
            candidate_branch=cand_branch,
            observed_at=observed,
            status="NOT_RUN",
            reason="TARGET_ALREADY_EXISTS",
        )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return _verification_error_receipt(
            repo_name=repo_name,
            source_path=rel_path,
            target_dir=target,
            source_sha=head_before,
            source_branch=branch_before,
            candidate_branch=cand_branch,
            observed_at=observed,
            status="NOT_RUN",
            reason="TARGET_PARENT_UNWRITABLE",
            details={"error": f"{type(exc).__name__}: {exc.strerror or exc}"},
        )

    created_target = False
    cleanup = False
    try:
        # 1) Local clone only; --no-hardlinks forces independent object storage.
        try:
            clone = _run_git(
                ["clone", "--no-hardlinks", "--quiet", str(root.resolve()), str(target.resolve())],
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            cleanup = True
            return _verification_error_receipt(
                repo_name=repo_name,
                source_path=rel_path,
                target_dir=target,
                source_sha=head_before,
                source_branch=branch_before,
                candidate_branch=cand_branch,
                observed_at=observed,
                status="NOT_RUN",
                reason="EXTRACTION_TIMEOUT",
                details={"stage": "clone", "timeout_seconds": timeout},
            )
        except OSError as exc:
            return _verification_error_receipt(
                repo_name=repo_name,
                source_path=rel_path,
                target_dir=target,
                source_sha=head_before,
                source_branch=branch_before,
                candidate_branch=cand_branch,
                observed_at=observed,
                status="NOT_RUN",
                reason="GIT_UNAVAILABLE",
                details={"error": type(exc).__name__},
            )
        created_target = target.exists()
        if clone.returncode != 0:
            cleanup = created_target
            return _verification_error_receipt(
                repo_name=repo_name,
                source_path=rel_path,
                target_dir=target,
                source_sha=head_before,
                source_branch=branch_before,
                candidate_branch=cand_branch,
                observed_at=observed,
                status="NOT_RUN",
                reason="CLONE_FAILED",
                details={"stage": "clone", "returncode": clone.returncode},
            )

        try:
            checkout = _run_git(
                ["checkout", "-B", cand_branch, head_before],
                cwd=target,
                timeout=timeout,
            )
            if checkout.returncode != 0:
                cleanup = True
                return _verification_error_receipt(
                    repo_name=repo_name,
                    source_path=rel_path,
                    target_dir=target,
                    source_sha=head_before,
                    source_branch=branch_before,
                    candidate_branch=cand_branch,
                    observed_at=observed,
                    status="NOT_RUN",
                    reason="CANDIDATE_BRANCH_FAILED",
                    details={"stage": "checkout", "returncode": checkout.returncode},
                )

            # Keep the candidate local-only: remove origin and every ref except the
            # candidate branch (tags, snapshot refs, stash, remote refs and other
            # local branches would otherwise retain monorepo history).
            keep_ref = f"refs/heads/{cand_branch}"
            _run_git(["remote", "remove", "origin"], cwd=target, timeout=15)

            def _delete_extra_refs() -> None:
                refs_proc = _run_git(["for-each-ref", "--format=%(refname)"], cwd=target, timeout=15)
                for ref_name in [line.strip() for line in refs_proc.stdout.splitlines() if line.strip()]:
                    if ref_name != keep_ref:
                        _run_git(["update-ref", "-d", ref_name], cwd=target, timeout=15)

            _delete_extra_refs()

            try:
                filtered = _run_git(
                    [
                        "filter-branch",
                        "--prune-empty",
                        "--subdirectory-filter",
                        rel_path,
                        "--",
                        cand_branch,
                    ],
                    cwd=target,
                    timeout=timeout,
                    extra_env={"FILTER_BRANCH_SQUELCH_WARNING": "1"},
                )
            except subprocess.TimeoutExpired:
                cleanup = True
                return _verification_error_receipt(
                    repo_name=repo_name,
                    source_path=rel_path,
                    target_dir=target,
                    source_sha=head_before,
                    source_branch=branch_before,
                    candidate_branch=cand_branch,
                    observed_at=observed,
                    status="NOT_RUN",
                    reason="EXTRACTION_TIMEOUT",
                    details={"stage": "filter_branch", "timeout_seconds": timeout},
                )
            if filtered.returncode != 0:
                cleanup = True
                return _verification_error_receipt(
                    repo_name=repo_name,
                    source_path=rel_path,
                    target_dir=target,
                    source_sha=head_before,
                    source_branch=branch_before,
                    candidate_branch=cand_branch,
                    observed_at=observed,
                    status="NOT_RUN",
                    reason="EXTRACTION_FAILED",
                    details={"stage": "filter_branch", "returncode": filtered.returncode},
                )

            # filter-branch keeps backup refs under refs/original; remove all
            # non-candidate refs, expire reflogs and prune unreachable source
            # objects so old monorepo history is not retained in the candidate.
            _delete_extra_refs()
            _run_git(["reflog", "expire", "--expire=now", "--all"], cwd=target, timeout=30)
            _run_git(["gc", "--prune=now", "--quiet"], cwd=target, timeout=max(timeout, 60))
        except OSError as exc:
            cleanup = True
            return _verification_error_receipt(
                repo_name=repo_name,
                source_path=rel_path,
                target_dir=target,
                source_sha=head_before,
                source_branch=branch_before,
                candidate_branch=cand_branch,
                observed_at=observed,
                status="NOT_RUN",
                reason="GIT_UNAVAILABLE",
                details={"error": type(exc).__name__},
            )

        cand_head_proc = _run_git(["rev-parse", "--verify", cand_branch], cwd=target, timeout=15)
        cand_head = cand_head_proc.stdout.strip() if cand_head_proc.returncode == 0 else None
        log_proc = _run_git(["log", "--format=%H", cand_branch], cwd=target, timeout=60)
        cand_commits = [line.strip() for line in log_proc.stdout.splitlines() if SHA40_RE.match(line.strip())]
        msg_proc = _run_git(["log", "--format=%s", cand_branch], cwd=target, timeout=60)
        cand_messages = [line for line in msg_proc.stdout.splitlines() if line]
        files_proc = _run_git(["ls-tree", "-r", "--name-only", cand_branch], cwd=target, timeout=60)
        cand_files = [line for line in files_proc.stdout.splitlines() if line]
        all_refs_proc = _run_git(["log", "--all", "--format=%H"], cwd=target, timeout=60)
        all_ref_commits = [line.strip() for line in all_refs_proc.stdout.splitlines() if SHA40_RE.match(line.strip())]

        head_after = git_head(root)
        branch_after = git_branch(root)
        status_after = git_status_porcelain(root)
        source_unchanged = (
            head_after == head_before
            and branch_after == branch_before
            and status_after == status_before
        )
        count_match = len(cand_commits) == len(source_commits)
        messages_match = cand_messages == source_messages
        head_valid = isinstance(cand_head, str) and bool(SHA40_RE.match(cand_head))
        candidate_refs_module_only = all_ref_commits == cand_commits

        reasons: list[str] = []
        if not source_unchanged:
            reasons.append("SOURCE_MUTATED")
        if not count_match:
            reasons.append("COMMIT_COUNT_MISMATCH")
        if not messages_match:
            reasons.append("COMMIT_MESSAGES_MISMATCH")
        if not head_valid:
            reasons.append("CANDIDATE_HEAD_INVALID")
        if not candidate_refs_module_only:
            reasons.append("CANDIDATE_REFS_NOT_CLEAN")
        if reasons:
            status = "FAIL"
            reason = ",".join(reasons)
            verdict = "FAIL"
        else:
            status = "PASS"
            reason = None
            verdict = "EXTRACTION_CANDIDATE_PRESERVED"

        return {
            "schema": EXTRACTION_SCHEMA,
            "status": status,
            "verdict": verdict,
            "reason": reason,
            "repo_name": repo_name,
            "source_path": rel_path,
            "source_sha": head_before,
            "source_branch": branch_before,
            "target_dir": str(target),
            "candidate_branch": cand_branch,
            "candidate_head_sha": cand_head,
            "mapping": {
                "source_path": rel_path,
                "target_repo": repo_name,
                "candidate_branch": cand_branch,
            },
            "source_unchanged": source_unchanged,
            "source_head_before": head_before,
            "source_head_after": head_after,
            "source_branch_before": branch_before,
            "source_branch_after": branch_after,
            "history_preserved": count_match and messages_match,
            "candidate_all_refs_module_only": candidate_refs_module_only,
            "source_commit_count": len(source_commits),
            "candidate_commit_count": len(cand_commits),
            "commit_messages_preserved": messages_match,
            "source_commit_messages": source_messages,
            "commit_messages": cand_messages,
            "candidate_files_sample": sorted(cand_files)[:50],
            "candidate_file_count": len(cand_files),
            "observed_at": observed,
        }
    finally:
        if cleanup and target.exists():
            shutil.rmtree(target, ignore_errors=True)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _input_receipt(
    *,
    schema: str,
    mode: str | None,
    code: str,
    message: str,
    observed_at: str | None,
    repo_root: str | Path | None = None,
    source_sha: str | None = None,
    bom_filename: str | None = None,
) -> dict[str, Any]:
    resolved_source: str | None = None
    origin: str | None = None
    if isinstance(source_sha, str) and SHA40_RE.match(source_sha):
        resolved_source = source_sha
        origin = "explicit"
    elif repo_root is not None:
        head = git_head(repo_root)
        if head is not None:
            resolved_source = head
            origin = "git_head"
    return {
        "schema": schema,
        "bom_schema_version": None,
        "mode": mode,
        "release_id": None,
        "status": "NOT_RUN",
        "verdict": "INPUT_ERROR",
        "valid": False,
        "scope": "release-bom contract validation only; not platform acceptance, deployment approval or production qualification",
        "acceptance_status": None,
        "source_sha": resolved_source,
        "source_sha_origin": origin,
        "observed_at": observed_at,
        "bom_sha256": None,
        "bom_file_sha256": None,
        "bom_filename": bom_filename,
        "findings": [{"code": code, "severity": "ERROR", "message": message}],
        "evidence": _empty_evidence(),
    }


def _emit(receipt: dict[str, Any], output: str | None) -> None:
    text = json.dumps(receipt, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    if output:
        Path(output).write_text(text, encoding="utf-8")
    sys.stdout.write(text)


def _exit_for_status(status: str) -> int:
    if status == "PASS":
        return 0
    if status == "FAIL":
        return 1
    return 2


def _cli_validate(args: argparse.Namespace) -> int:
    repo_root_arg = args.repo_root if args.repo_root is not None else ("." if args.source_sha is None else None)
    try:
        observed = _normalize_observed_at(args.observed_at)
    except ValueError as exc:
        receipt = _input_receipt(
            schema=VALIDATION_SCHEMA,
            mode=args.mode,
            code="INVALID_OBSERVED_AT",
            message=str(exc),
            observed_at=args.observed_at,
            repo_root=repo_root_arg,
            source_sha=args.source_sha,
            bom_filename=Path(args.bom).name,
        )
        _emit(receipt, args.output)
        return 2

    try:
        receipt = validate_bom_file(
            args.bom,
            args.mode,
            repo_root=repo_root_arg,
            source_sha=args.source_sha,
            artifact_root=args.artifact_root,
            observed_at=observed,
        )
    except BomInputError as exc:
        receipt = _input_receipt(
            schema=VALIDATION_SCHEMA,
            mode=args.mode,
            code=exc.code,
            message=exc.message,
            observed_at=observed,
            repo_root=repo_root_arg,
            source_sha=args.source_sha,
            bom_filename=Path(args.bom).name,
        )
        _emit(receipt, args.output)
        return 2
    except ValueError as exc:
        receipt = _input_receipt(
            schema=VALIDATION_SCHEMA,
            mode=args.mode,
            code="INPUT_ERROR",
            message=str(exc),
            observed_at=observed,
            repo_root=repo_root_arg,
            source_sha=args.source_sha,
            bom_filename=Path(args.bom).name,
        )
        _emit(receipt, args.output)
        return 2
    _emit(receipt, args.output)
    return _exit_for_status(receipt["status"])


def _cli_plan(args: argparse.Namespace) -> int:
    try:
        observed = _normalize_observed_at(args.observed_at)
    except ValueError as exc:
        print(json.dumps({"schema": PLAN_SCHEMA, "status": "NOT_RUN", "verdict": "INPUT_ERROR", "reason": str(exc)}, sort_keys=True))
        return 2
    try:
        receipt = build_extraction_plan(args.repo_root, observed_at=observed)
    except BomInputError as exc:
        receipt = {
            "schema": PLAN_SCHEMA,
            "status": "NOT_RUN",
            "verdict": "INPUT_ERROR",
            "reason": exc.code,
            "message": exc.message,
            "observed_at": observed,
        }
        _emit(receipt, args.output)
        return 2
    _emit(receipt, args.output)
    return 0


def _cli_extract(args: argparse.Namespace) -> int:
    try:
        observed = _normalize_observed_at(args.observed_at)
    except ValueError as exc:
        print(json.dumps({"schema": EXTRACTION_SCHEMA, "status": "NOT_RUN", "verdict": "INPUT_ERROR", "reason": str(exc)}, sort_keys=True))
        return 2
    receipt = extract_candidate(
        args.repo_root,
        args.path,
        args.target,
        repo_name=args.repo_name,
        candidate_branch=args.branch,
        observed_at=observed,
        timeout=args.timeout,
    )
    _emit(receipt, args.output)
    return _exit_for_status(receipt["status"])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.release_bom",
        description="Validate AlphaDev release BOMs and inspect multi-repository extraction candidates.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    validate = sub.add_parser("validate", help="Validate an alphadev.release-bom/1 BOM")
    validate.add_argument("--bom", required=True, help="Path to JSON BOM (YAML optional if PyYAML is available)")
    validate.add_argument("--mode", choices=list(VALID_MODES), default="draft")
    validate.add_argument("--artifact-root", help="Directory containing local component artifacts for digest verification")
    validate.add_argument(
        "--repo-root",
        default=None,
        help="Git repository for exact source SHA binding (read-only; defaults to . when --source-sha is omitted)",
    )
    validate.add_argument("--source-sha", help="Explicit exact 40-hex source SHA; verified against --repo-root HEAD when that is provided")
    validate.add_argument("--observed-at", help="UTC timestamp YYYY-MM-DDTHH:MM:SSZ (default: now)")
    validate.add_argument("--output", help="Optional receipt output path")
    validate.set_defaults(func=_cli_validate)

    plan = sub.add_parser("plan-extraction", help="Emit read-only multi-repository extraction candidate plan")
    plan.add_argument("--repo-root", default=".")
    plan.add_argument("--observed-at", help="UTC timestamp YYYY-MM-DDTHH:MM:SSZ (default: now)")
    plan.add_argument("--output", help="Optional plan output path")
    plan.set_defaults(func=_cli_plan)

    extract = sub.add_parser("extract-candidate", help="Create and verify a bounded local git extraction candidate in a temp target")
    extract.add_argument("--repo-root", default=".")
    extract.add_argument("--path", required=True, help="Source path/subdirectory relative to repo root")
    extract.add_argument("--repo-name", required=True, help="Proposed target repository name")
    extract.add_argument("--target", required=True, help="Temporary target directory (must not exist)")
    extract.add_argument("--branch", help="Candidate branch name (default: candidate/<repo-name>)")
    extract.add_argument("--observed-at", help="UTC timestamp YYYY-MM-DDTHH:MM:SSZ (default: now)")
    extract.add_argument("--timeout", type=int, default=180, help="Per-git-command timeout in seconds")
    extract.add_argument("--output", help="Optional receipt output path")
    extract.set_defaults(func=_cli_extract)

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
