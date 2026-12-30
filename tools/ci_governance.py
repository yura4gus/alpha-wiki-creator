"""AlphaDev reusable CI engineering governance gates (AD-03-CI V4).

Stdlib-only gate planner/evaluator for Fast MR, Full QA and Release profiles.
It consumes receipts/artifacts from existing AlphaDev validators, documented
generic evidence receipts, prior gate ledgers (Release reuse with exact SHA +
environment + input digest checks) and/or lightweight configured commands.

No network calls, no credential handling, no secret values in ledger output.
Evaluation PASS is a local/CI gate result only; it is never independent
acceptance, deployment approval or production qualification.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

SCHEMA_LEDGER = "alphadev.ci-governance-ledger/1"
SCHEMA_PLAN = "alphadev.ci-governance-plan/1"
SCHEMA_CONFIG = "alphadev.ci-governance-config/1"
SCHEMA_EVIDENCE = "alphadev.ci-evidence/1"
SCHEMA_ERROR = "alphadev.ci-governance-error/1"

PROFILES = ("fast-mr", "full-qa", "release")
STATUS_VALUES = ("PASS", "FAIL", "PARTIAL", "BLOCKED", "NOT_RUN", "UNKNOWN")

LEDGER_SCOPE = (
    "CI governance gate evaluation only; PASS is not independent acceptance, "
    "merge approval, deployment approval or production qualification."
)
PLAN_NOTE = (
    "Planning output only: no gate was evaluated; selected gates are NOT_RUN "
    "with UNKNOWN evidence status and must never be reported as PASS."
)
DEFAULT_MAX_EVIDENCE_AGE_SECONDS = 86400
DEFAULT_COMMAND_TIMEOUT_SECONDS = 60

SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

# Receipt schema identifiers from existing validators.
ARCH_SCHEMA = "alphadev.engineering-architecture/1"
MODULE_SCHEMA = "alphadev.module-architecture-receipt/v1"
CANON_RECEIPT_SCHEMA = "alphadev.canon-registry-receipt/1"
DB_SCHEMA = "alphadev.database-governance/1"
DATA_BOUNDARIES_SCHEMA = "alphadev.data-boundaries.receipt/v1"
COVERAGE_SCHEMA = "alphadev.coverage-receipt/1"
BOM_VALIDATION_SCHEMA = "alphadev.release-bom-validation/1"
GOV_TELEMETRY_SCHEMA = "alphadev.governance-telemetry/1"


class CiGovernanceError(Exception):
    """Base error for CI governance tooling."""


class InputError(CiGovernanceError):
    """Configuration/input error; CLI exits 2 without emitting a PASS ledger."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class CommandError(CiGovernanceError):
    """Configured command failure or timeout (mapped to gate FAIL)."""

    def __init__(self, code: str, message: str, result: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.result = result


@dataclass(frozen=True)
class GateSpec:
    id: str
    title: str
    description: str
    accepted_schemas: tuple[str, ...]
    input_globs: tuple[str, ...]
    projection_seconds: int
    requires_baseline: bool = False
    action: str = ""


GATE_SPECS: dict[str, GateSpec] = {
    "contract-schema": GateSpec(
        id="contract-schema",
        title="Targeted YAML/schema validation",
        description="Validate changed contract/schema/YAML documents against their structural contracts.",
        accepted_schemas=(CANON_RECEIPT_SCHEMA, SCHEMA_EVIDENCE),
        input_globs=("contracts/**", "policies/**", "**/*.yaml", "**/*.yml", "docs/architecture/**"),
        projection_seconds=15,
        action="Run canon/contract validation for changed schema/YAML paths or supply a matching receipt.",
    ),
    "contract-compatibility": GateSpec(
        id="contract-compatibility",
        title="Contract diff/compatibility",
        description="Check changed API/event/schema contracts for breaking changes against the baseline.",
        accepted_schemas=(CANON_RECEIPT_SCHEMA, SCHEMA_EVIDENCE),
        input_globs=("contracts/**", "policies/**", "**/*.yaml", "**/*.yml", "**/*.json"),
        projection_seconds=20,
        requires_baseline=True,
        action="Produce a non-breaking contract diff receipt bound to baseline and candidate SHAs.",
    ),
    "architecture-dependency": GateSpec(
        id="architecture-dependency",
        title="Architecture dependency rules",
        description="Validate architecture layers/imports/boundaries against the approved profile.",
        accepted_schemas=(ARCH_SCHEMA,),
        input_globs=("**/*.py", "**/*.ts", "**/*.tsx", "**/*.js", "architecture/**", "pyproject.toml"),
        projection_seconds=25,
        action="Run tools.architecture_governance validate on the candidate and provide its receipt.",
    ),
    "module-boundary": GateSpec(
        id="module-boundary",
        title="Module boundary ratchet",
        description="Check module ownership, dependency boundaries and the measured baseline ratchet.",
        accepted_schemas=(MODULE_SCHEMA,),
        input_globs=("tools/**", "scripts/**", "factory/src/**", "architecture/**", "pyproject.toml"),
        projection_seconds=20,
        action="Run tools.module_architecture check with the approved policy/baseline and provide its receipt.",
    ),
    "database-migration": GateSpec(
        id="database-migration",
        title="SQL migration/schema governance",
        description="Validate migration ordering, compatibility, catalog/schema checks and grants.",
        accepted_schemas=(DB_SCHEMA, DATA_BOUNDARIES_SCHEMA),
        input_globs=("database/**", "**/migrations/**", "**/*.sql"),
        projection_seconds=30,
        action="Run tools.database_governance validate (or data boundaries validator) and provide its receipt.",
    ),
    "targeted-tests": GateSpec(
        id="targeted-tests",
        title="Targeted tests",
        description="Run tests mapped to changed files produced by the candidate.",
        accepted_schemas=(SCHEMA_EVIDENCE,),
        input_globs=("tests/**", "tools/**", "scripts/**", "src/**", "factory/src/**"),
        projection_seconds=30,
        action="Run targeted tests for impacted modules and provide a gate receipt or configured command.",
    ),
    "coverage": GateSpec(
        id="coverage",
        title="Changed/targeted coverage",
        description="Evaluate changed-line/targeted coverage with real native coverage artifacts.",
        accepted_schemas=(COVERAGE_SCHEMA,),
        input_globs=("tests/**", "tools/**", "scripts/**", "src/**", "factory/src/**"),
        projection_seconds=25,
        action="Collect native coverage for impacted tests and provide a coverage governance receipt.",
    ),
    "canon-contracts": GateSpec(
        id="canon-contracts",
        title="Full canon/contract validation",
        description="Validate all discovered canonical documents, API/event/JSON schemas and policies.",
        accepted_schemas=(CANON_RECEIPT_SCHEMA,),
        input_globs=("contracts/**", "policies/**", "**/*.yaml", "**/*.yml", "docs/**", "AGENTS.md"),
        projection_seconds=35,
        action="Run tools.canon_registry validate on the exact candidate SHA and provide its receipt.",
    ),
    "critical-invariants": GateSpec(
        id="critical-invariants",
        title="Critical invariants",
        description="Verify critical domain/financial/security invariants required by the project.",
        accepted_schemas=(SCHEMA_EVIDENCE,),
        input_globs=("contracts/**", "database/**", "tools/**", "scripts/**"),
        projection_seconds=25,
        action="Execute critical invariant checks and provide an invariants receipt with PASS checks.",
    ),
    "full-coverage": GateSpec(
        id="full-coverage",
        title="Full coverage governance",
        description="Evaluate full native coverage (line/branch/changed-line/regression) with exact SHA binding.",
        accepted_schemas=(COVERAGE_SCHEMA,),
        input_globs=("tests/**", "tools/**", "scripts/**", "src/**", "factory/src/**"),
        projection_seconds=40,
        action="Collect full native coverage with baseline comparison and provide a PASS coverage receipt.",
    ),
    "contract-tests": GateSpec(
        id="contract-tests",
        title="Contract tests",
        description="Run contract compatibility/consumer-provider tests against the candidate contracts.",
        accepted_schemas=(SCHEMA_EVIDENCE,),
        input_globs=("tests/**", "contracts/**"),
        projection_seconds=25,
        action="Run contract tests and provide a receipt bound to the exact candidate SHA.",
    ),
    "independent-evidence": GateSpec(
        id="independent-evidence",
        title="Independent verification evidence",
        description="Provide independent reviewer/QA evidence bound to the exact candidate SHA.",
        accepted_schemas=(SCHEMA_EVIDENCE,),
        input_globs=("**/*",),
        projection_seconds=30,
        action="Obtain independent review/verification evidence with independent=true and exact candidate SHA.",
    ),
    "release-bom": GateSpec(
        id="release-bom",
        title="Release BOM contract validation",
        description="Validate release-candidate BOM pins, compatibility matrix, integration receipt and digests.",
        accepted_schemas=(BOM_VALIDATION_SCHEMA,),
        input_globs=("releases/**", "release-bom.json", "contracts/release-bom.schema.json"),
        projection_seconds=20,
        action="Run release_bom validate --mode release_candidate for the candidate and provide its receipt.",
    ),
    "schema-compatibility": GateSpec(
        id="schema-compatibility",
        title="Release schema compatibility",
        description="Verify candidate schemas/contracts are compatible with the release baseline.",
        accepted_schemas=(CANON_RECEIPT_SCHEMA, SCHEMA_EVIDENCE),
        input_globs=("contracts/**", "policies/**", "**/*.yaml", "**/*.yml", "**/*.json"),
        projection_seconds=20,
        requires_baseline=True,
        action="Provide a non-breaking schema diff/compatibility receipt bound to baseline and candidate SHAs.",
    ),
    "runtime-identity": GateSpec(
        id="runtime-identity",
        title="Runtime identity evidence",
        description="Bind runtime image/identity evidence to the exact candidate SHA and environment.",
        accepted_schemas=(SCHEMA_EVIDENCE,),
        input_globs=("ci/**", "factory/Dockerfile", "factory/deploy/**", "releases/**", ".gitlab-ci.yml"),
        projection_seconds=15,
        action="Provide runtime identity evidence with image and sha256 digest bound to the candidate SHA.",
    ),
    "release-route": GateSpec(
        id="release-route",
        title="Authorized release route",
        description="Verify release uses an existing protected manual route and creates no duplicate deployment job.",
        accepted_schemas=(SCHEMA_EVIDENCE,),
        input_globs=("ci/**", ".gitlab-ci.yml", ".github/workflows/**", "factory/deploy/**"),
        projection_seconds=10,
        action="Provide authorized protected release-route evidence with duplicate_deployment_route=false.",
    ),
    "governance-telemetry": GateSpec(
        id="governance-telemetry",
        title="Governance telemetry read-model integrity",
        description="Optional read-only telemetry snapshot integrity check bound to the candidate filter.",
        accepted_schemas=(GOV_TELEMETRY_SCHEMA,),
        input_globs=("contracts/**", "tools/governance_data.py", "docs/operations/EVIDENCE_INDEX.json"),
        projection_seconds=10,
        action="Produce a current candidate governance telemetry snapshot if telemetry evidence is desired.",
    ),
}

GATE_ORDER = tuple(GATE_SPECS.keys())

FAST_MR_GATES = (
    "contract-schema",
    "contract-compatibility",
    "architecture-dependency",
    "module-boundary",
    "database-migration",
    "targeted-tests",
    "coverage",
)
FULL_QA_REQUIRED = (
    "canon-contracts",
    "architecture-dependency",
    "module-boundary",
    "database-migration",
    "critical-invariants",
    "full-coverage",
    "contract-tests",
    "independent-evidence",
    "release-bom",
)
RELEASE_REQUIRED = FULL_QA_REQUIRED + (
    "schema-compatibility",
    "runtime-identity",
    "release-route",
)
OPTIONAL_GATES = {
    "full-qa": ("governance-telemetry",),
    "release": ("governance-telemetry",),
}

# Changed-path impact rules for Fast MR (POSIX repo-relative paths).
FAST_MR_PATH_RULES: dict[str, tuple[str, ...]] = {
    "contract-schema": (
        r"^contracts/.*$",
        r"^policies/.*$",
        r".*\.ya?ml$",
        r".*schema\.json$",
    ),
    "contract-compatibility": (
        r"^contracts/.*$",
        r"^policies/.*$",
        r".*openapi.*",
        r".*asyncapi.*",
        r"^events/.*$",
        r"^schemas/.*$",
        r".*\.schema\.json$",
    ),
    "architecture-dependency": (
        r"\.py$",
        r"\.(ts|tsx|js|jsx)$",
        r"^architecture/.*$",
        r"^pyproject\.toml$",
    ),
    "module-boundary": (
        r"^tools/.*\.py$",
        r"^scripts/.*\.py$",
        r"^factory/src/.*\.(py|ts|tsx|js)$",
        r"^architecture/module-boundaries\.json$",
        r"^architecture/dependency-baseline\.json$",
    ),
    "database-migration": (
        r"^database/.*$",
        r"(^|/)migrations/.*\.sql$",
        r"\.sql$",
    ),
    "targeted-tests": (
        r"^tests/.*$",
        r"^tools/.*\.py$",
        r"^scripts/.*\.py$",
        r"^factory/src/.*\.(py|ts|tsx|js)$",
        r"^src/.*\.(py|ts|tsx|js)$",
    ),
    "coverage": (
        r"^tools/.*\.py$",
        r"^scripts/.*\.py$",
        r"^factory/src/.*\.(py|ts|tsx|js)$",
        r"^src/.*\.(py|ts|tsx|js)$",
    ),
}

COMPILED_PATH_RULES: dict[str, tuple[re.Pattern[str], ...]] = {
    gate: tuple(re.compile(pattern) for pattern in patterns)
    for gate, patterns in FAST_MR_PATH_RULES.items()
}

# Directories not hashed for input digests (VCS internals, caches, artifacts).
INPUT_EXCLUDED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    "node_modules",
    ".tox",
    "governance-ledgers",
    "governance-evidence",
}
INPUT_EXCLUDED_DIR_PREFIXES = (
    ".alpha-wiki/runtime",
    "wiki/graph",
)

STATUS_PRIORITY = {
    "PASS": 0,
    "NOT_RUN": 1,
    "UNKNOWN": 2,
    "PARTIAL": 3,
    "BLOCKED": 4,
    "FAIL": 5,
}


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_timestamp(value: Any, *, field_name: str, error_cls: type[Exception] = InputError) -> datetime:
    if not isinstance(value, str) or not TS_RE.fullmatch(value):
        if error_cls is InputError:
            raise InputError("INVALID_TIMESTAMP", f"{field_name} must be UTC YYYY-MM-DDTHH:MM:SSZ")
        raise error_cls(f"{field_name} must be UTC YYYY-MM-DDTHH:MM:SSZ")
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def parse_timestamp_safe(value: Any) -> datetime | None:
    if not isinstance(value, str) or not TS_RE.fullmatch(value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def format_timestamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_sha40(value: Any) -> bool:
    return isinstance(value, str) and bool(SHA40_RE.fullmatch(value))


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and bool(SHA256_RE.fullmatch(value))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _worst_status(statuses: Iterable[str]) -> str:
    worst = "PASS"
    for status in statuses:
        if STATUS_PRIORITY.get(status, STATUS_PRIORITY["UNKNOWN"]) > STATUS_PRIORITY.get(
            worst, STATUS_PRIORITY["UNKNOWN"]
        ):
            worst = status
    return worst


def _normalize_status(value: Any) -> str:
    if isinstance(value, str):
        upper = value.upper()
        if upper in STATUS_VALUES:
            return upper
    return "UNKNOWN"


def _blocker(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message[:800]}


def _safe_ref(value: Any, *, max_length: int = 300) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    # Never persist absolute host paths in sanitized ledgers.
    if text.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", text) or text.startswith("\\\\"):
        text = Path(text.replace("\\", "/")).name
    text = "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in text)
    return text[:max_length]


def _clean_git_env() -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "LANG": os.environ.get("LANG", "C"),
        "LC_ALL": os.environ.get("LC_ALL", "C"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
    }
    return env


def _run_git(repo_root: Path, *args: str, timeout: float = 20.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            env=_clean_git_env(),
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, "", str(exc)
    return proc.returncode, proc.stdout, proc.stderr


def git_head(repo_root: Path) -> str | None:
    code, out, _ = _run_git(repo_root, "rev-parse", "HEAD")
    sha = out.strip()
    if code == 0 and _is_sha40(sha):
        return sha
    return None


def git_is_repo(repo_root: Path) -> bool:
    code, out, _ = _run_git(repo_root, "rev-parse", "--is-inside-work-tree")
    return code == 0 and out.strip() == "true"


def git_commit_exists(repo_root: Path, sha: str) -> bool:
    code, _, _ = _run_git(repo_root, "cat-file", "-e", f"{sha}^{{commit}}")
    return code == 0


def git_parent_commit(repo_root: Path, sha: str) -> str | None:
    code, out, _ = _run_git(repo_root, "rev-parse", "--verify", f"{sha}^")
    parent = out.strip()
    if code == 0 and _is_sha40(parent):
        return parent
    return None


def git_changed_files(repo_root: Path, baseline_sha: str, candidate_sha: str) -> list[str]:
    code, out, err = _run_git(repo_root, "diff", "--name-only", f"{baseline_sha}..{candidate_sha}")
    if code != 0:
        raise InputError(
            "GIT_DIFF_FAILED",
            f"cannot compute changed files for baseline..candidate: {err.strip()[:200]}",
        )
    files = sorted({line.strip() for line in out.splitlines() if line.strip()})
    return files


def git_tracked_worktree_status(repo_root: Path) -> tuple[bool | None, str]:
    if not git_is_repo(repo_root):
        return None, "not_git"
    code, out, _ = _run_git(repo_root, "status", "--porcelain", "--untracked-files=no")
    if code != 0:
        return None, "unknown"
    if out.strip():
        return False, "modified"
    return True, "clean"


# ---------------------------------------------------------------------------
# Glob matching and deterministic input digests
# ---------------------------------------------------------------------------


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    pat = pattern.strip()
    if pat.startswith("./"):
        pat = pat[2:]
    out: list[str] = ["^"]
    index = 0
    length = len(pat)
    while index < length:
        char = pat[index]
        if char == "*":
            if index + 1 < length and pat[index + 1] == "*":
                if index + 2 < length and pat[index + 2] == "/":
                    out.append("(?:.*/)?")
                    index += 3
                    continue
                out.append(".*")
                index += 2
                continue
            out.append("[^/]*")
            index += 1
            continue
        if char == "?":
            out.append("[^/]")
            index += 1
            continue
        out.append(re.escape(char))
        index += 1
    out.append("$")
    return re.compile("".join(out))


_GLOB_CACHE: dict[str, re.Pattern[str]] = {}


def match_glob(rel_path: str, pattern: str) -> bool:
    regex = _GLOB_CACHE.get(pattern)
    if regex is None:
        regex = _glob_to_regex(pattern)
        _GLOB_CACHE[pattern] = regex
    return bool(regex.fullmatch(rel_path))


class InputDigestCache:
    """Cache repo file listing/digests for deterministic gate input digests."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = repo_root
        self._files: list[str] | None = None
        self._digests: dict[str, str] = {}

    def files(self) -> list[str]:
        if self._files is not None:
            return self._files
        collected: list[str] = []
        root = self.repo_root
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False, topdown=True):
            rel_dir = Path(dirpath).relative_to(root).as_posix()
            if rel_dir == ".":
                rel_dir = ""
            kept: list[str] = []
            for dirname in sorted(dirnames):
                rel = f"{rel_dir}/{dirname}" if rel_dir else dirname
                if dirname in INPUT_EXCLUDED_DIRS:
                    continue
                if any(rel == prefix or rel.startswith(prefix + "/") for prefix in INPUT_EXCLUDED_DIR_PREFIXES):
                    continue
                full = Path(dirpath) / dirname
                if full.is_symlink():
                    continue
                kept.append(dirname)
            dirnames[:] = kept
            for filename in sorted(filenames):
                rel = f"{rel_dir}/{filename}" if rel_dir else filename
                full = Path(dirpath) / filename
                if full.is_symlink() or not full.is_file():
                    continue
                collected.append(rel)
        self._files = sorted(collected)
        return self._files

    def digest(self, rel_path: str) -> str:
        cached = self._digests.get(rel_path)
        if cached is not None:
            return cached
        data = (self.repo_root / rel_path).read_bytes()
        digest = sha256_bytes(data)
        self._digests[rel_path] = digest
        return digest


def compute_input_digest(
    repo_root: Path,
    gate_id: str,
    globs: Sequence[str],
    cache: InputDigestCache | None = None,
) -> str:
    cache = cache or InputDigestCache(repo_root)
    normalized_globs = sorted({str(pattern).strip() for pattern in globs if str(pattern).strip()})
    matched_entries: list[list[str]] = []
    for rel in cache.files():
        if any(match_glob(rel, pattern) for pattern in normalized_globs):
            matched_entries.append([rel, cache.digest(rel)])
    payload = {
        "gate_id": gate_id,
        "input_globs": normalized_globs,
        "files": matched_entries,
    }
    return sha256_text(canonical_json(payload))


# ---------------------------------------------------------------------------
# Config loading/validation
# ---------------------------------------------------------------------------


def _validate_string_list(value: Any, field_name: str, *, allow_empty: bool = False) -> list[str]:
    if not isinstance(value, list) or (not value and not allow_empty):
        raise InputError("INVALID_CONFIG", f"{field_name} must be a non-empty list of strings")
    output: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise InputError("INVALID_CONFIG", f"{field_name} must contain non-empty strings")
        output.append(item.strip())
    return output


def _validate_config(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise InputError("INVALID_CONFIG", "config must be a JSON object")
    allowed = {
        "schema",
        "version",
        "environment",
        "max_evidence_age_seconds",
        "compatible_environments",
        "gates",
        "timing_projection_seconds",
    }
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise InputError("INVALID_CONFIG", f"unknown config field(s): {', '.join(unknown)}")
    if raw.get("schema") != SCHEMA_CONFIG:
        raise InputError("INVALID_CONFIG", f"config schema must be {SCHEMA_CONFIG}")
    if raw.get("version") != 1:
        raise InputError("INVALID_CONFIG", "config version must be 1")

    environment = raw.get("environment")
    if environment is not None and (not isinstance(environment, str) or not environment.strip()):
        raise InputError("INVALID_CONFIG", "environment must be a non-empty string")
    max_age = raw.get("max_evidence_age_seconds")
    if max_age is not None and (not _is_int(max_age) or max_age < 1):
        raise InputError("INVALID_CONFIG", "max_evidence_age_seconds must be a positive integer")
    compatible = raw.get("compatible_environments", {})
    if not isinstance(compatible, dict):
        raise InputError("INVALID_CONFIG", "compatible_environments must be an object")
    normalized_compatible: dict[str, list[str]] = {}
    for key, value in compatible.items():
        if not isinstance(key, str) or not key.strip():
            raise InputError("INVALID_CONFIG", "compatible_environments keys must be non-empty strings")
        normalized_compatible[key] = _validate_string_list(
            value, f"compatible_environments.{key}"
        )

    gates_raw = raw.get("gates", {})
    if not isinstance(gates_raw, dict):
        raise InputError("INVALID_CONFIG", "gates must be an object")
    normalized_gates: dict[str, dict[str, Any]] = {}
    gate_allowed = {"required", "inputs", "commands", "max_age_seconds", "timeout_seconds"}
    for gate_id, gate_cfg in gates_raw.items():
        if gate_id not in GATE_SPECS:
            raise InputError("INVALID_CONFIG", f"unknown gate in config: {gate_id}")
        if not isinstance(gate_cfg, dict):
            raise InputError("INVALID_CONFIG", f"gates.{gate_id} must be an object")
        unknown_gate = sorted(set(gate_cfg) - gate_allowed)
        if unknown_gate:
            raise InputError(
                "INVALID_CONFIG",
                f"unknown field(s) in gates.{gate_id}: {', '.join(unknown_gate)}",
            )
        normalized_gate: dict[str, Any] = {}
        if "required" in gate_cfg:
            if not isinstance(gate_cfg["required"], bool):
                raise InputError("INVALID_CONFIG", f"gates.{gate_id}.required must be boolean")
            normalized_gate["required"] = gate_cfg["required"]
        if "inputs" in gate_cfg:
            normalized_gate["inputs"] = tuple(_validate_string_list(gate_cfg["inputs"], f"gates.{gate_id}.inputs"))
        if "commands" in gate_cfg:
            commands = gate_cfg["commands"]
            if not isinstance(commands, list) or not commands:
                raise InputError("INVALID_CONFIG", f"gates.{gate_id}.commands must be a non-empty list")
            parsed_commands: list[tuple[str, ...]] = []
            for index, command in enumerate(commands):
                if not isinstance(command, list) or not command:
                    raise InputError(
                        "INVALID_CONFIG",
                        f"gates.{gate_id}.commands[{index}] must be a non-empty argv list",
                    )
                argv: list[str] = []
                for token in command:
                    if not isinstance(token, str) or token == "":
                        raise InputError(
                            "INVALID_CONFIG",
                            f"gates.{gate_id}.commands[{index}] tokens must be non-empty strings",
                        )
                    argv.append(token)
                parsed_commands.append(tuple(argv))
            normalized_gate["commands"] = tuple(parsed_commands)
        if "max_age_seconds" in gate_cfg:
            value = gate_cfg["max_age_seconds"]
            if not _is_int(value) or value < 1:
                raise InputError("INVALID_CONFIG", f"gates.{gate_id}.max_age_seconds must be positive integer")
            normalized_gate["max_age_seconds"] = value
        if "timeout_seconds" in gate_cfg:
            value = gate_cfg["timeout_seconds"]
            if not _is_int(value) or value < 1:
                raise InputError("INVALID_CONFIG", f"gates.{gate_id}.timeout_seconds must be positive integer")
            normalized_gate["timeout_seconds"] = value
        normalized_gates[gate_id] = normalized_gate

    timing_raw = raw.get("timing_projection_seconds", {})
    if not isinstance(timing_raw, dict):
        raise InputError("INVALID_CONFIG", "timing_projection_seconds must be an object")
    timing: dict[str, int] = {}
    for profile_name, value in timing_raw.items():
        if profile_name not in PROFILES:
            raise InputError("INVALID_CONFIG", f"unknown profile in timing_projection_seconds: {profile_name}")
        if not _is_int(value) or value < 0:
            raise InputError("INVALID_CONFIG", f"timing_projection_seconds.{profile_name} must be non-negative integer")
        timing[profile_name] = value

    return {
        "schema": SCHEMA_CONFIG,
        "version": 1,
        "environment": environment.strip() if isinstance(environment, str) else None,
        "max_evidence_age_seconds": max_age,
        "compatible_environments": normalized_compatible,
        "gates": normalized_gates,
        "timing_projection_seconds": timing,
        "digest": sha256_text(canonical_json(raw)),
    }


def load_config(path: str | Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    config_path = Path(path)
    if not config_path.is_file():
        raise InputError("CONFIG_NOT_FOUND", f"config file not found: {config_path.name}")
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InputError("INVALID_CONFIG", f"cannot parse config {config_path.name}: {type(exc).__name__}") from exc
    return _validate_config(raw)


# ---------------------------------------------------------------------------
# Receipt classification (existing validators + documented generic evidence)
# ---------------------------------------------------------------------------


@dataclass
class ParsedArtifact:
    schema: str
    label: str
    sha256: str
    artifact_ref: str
    data: dict[str, Any]
    gates: tuple[str, ...]
    status: str
    source_sha: str | None
    baseline_sha: str | None
    observed_at: str | None
    environment: str | None
    evidence_refs: list[str] = field(default_factory=list)
    blockers: list[dict[str, str]] = field(default_factory=list)
    freshness_status: str | None = None


def _extract_evidence_refs(data: Mapping[str, Any]) -> list[str]:
    refs: list[str] = []
    refs_value = data.get("evidence_refs")
    if isinstance(refs_value, list):
        for item in refs_value:
            safe = _safe_ref(item)
            if safe:
                refs.append(safe)
    single = data.get("evidence_ref")
    if isinstance(single, str):
        safe = _safe_ref(single)
        if safe:
            refs.append(safe)
    evidence = data.get("evidence")
    if isinstance(evidence, list):
        for item in evidence:
            if isinstance(item, str):
                safe = _safe_ref(item)
                if safe:
                    refs.append(safe)
            elif isinstance(item, Mapping):
                for key in ("reference", "ref", "path"):
                    safe = _safe_ref(item.get(key))
                    if safe:
                        refs.append(safe)
                        break
    artifact_refs = data.get("artifact_refs")
    if isinstance(artifact_refs, list):
        for item in artifact_refs:
            safe = _safe_ref(item)
            if safe:
                refs.append(safe)
    diff = data.get("diff")
    if isinstance(diff, Mapping):
        diff_files = diff.get("files")
        if isinstance(diff_files, list):
            for item in diff_files:
                if not isinstance(item, Mapping):
                    continue
                item_refs = item.get("evidence_refs")
                if isinstance(item_refs, list):
                    for ref in item_refs:
                        safe = _safe_ref(ref)
                        if safe:
                            refs.append(safe)
    return sorted(set(refs))


def _fallback_ref(schema: str, digest: str) -> str:
    return f"receipt:{schema}:sha256:{digest[:16]}"


def _receipt_schema_name(data: Mapping[str, Any]) -> str | None:
    for key in ("schema_version", "schema"):
        value = data.get(key)
        if isinstance(value, str):
            return value
    return None


def _has_required_keys(data: Mapping[str, Any], keys: Sequence[str]) -> bool:
    return all(key in data for key in keys)


def _map_canon_gates(data: Mapping[str, Any]) -> tuple[str, ...]:
    operation = data.get("operation")
    if operation == "validate":
        return ("canon-contracts", "contract-schema")
    if operation == "diff":
        return ("contract-compatibility", "schema-compatibility")
    if operation == "verify":
        return ("canon-contracts",)
    return ("canon-contracts", "contract-schema", "contract-compatibility", "schema-compatibility")


def classify_artifact(
    data: Any,
    *,
    label: str,
    digest: str,
) -> ParsedArtifact | None:
    """Classify a parsed JSON artifact into a gate receipt, or None if unrecognized."""
    if not isinstance(data, dict):
        return None
    artifact_ref = f"{label}#sha256:{digest}"
    schema = data.get("schema_version") if isinstance(data.get("schema_version"), str) else data.get("schema")

    # Architecture governance receipt.
    if data.get("schema_version") == ARCH_SCHEMA:
        if data.get("record_type") != "receipt":
            return None
        blockers: list[dict[str, str]] = []
        status = _normalize_status(data.get("status"))
        if not _has_required_keys(data, ("status", "source_sha", "observed_at")):
            status = _worst_status([status, "FAIL"])
            blockers.append(_blocker("MALFORMED_RECEIPT", "architecture receipt missing required fields"))
        violations = data.get("violations")
        if isinstance(violations, list) and violations:
            status = _worst_status([status, "FAIL"])
            blockers.append(_blocker("ARCHITECTURE_VIOLATIONS_PRESENT", f"{len(violations)} architecture violation(s) reported"))
        refs = _extract_evidence_refs(data)
        return ParsedArtifact(
            schema=ARCH_SCHEMA,
            label=label,
            sha256=digest,
            artifact_ref=artifact_ref,
            data=data,
            gates=("architecture-dependency",),
            status=status,
            source_sha=data.get("source_sha") if isinstance(data.get("source_sha"), str) else None,
            baseline_sha=data.get("baseline_sha") if isinstance(data.get("baseline_sha"), str) else None,
            observed_at=data.get("observed_at") if isinstance(data.get("observed_at"), str) else None,
            environment=None,
            evidence_refs=refs,
            blockers=blockers,
        )

    # Module architecture receipt.
    if data.get("schema") == MODULE_SCHEMA:
        blockers = []
        status = _normalize_status(data.get("status"))
        repository = data.get("repository")
        source_sha: str | None = None
        if not isinstance(repository, dict):
            status = _worst_status([status, "FAIL"])
            blockers.append(_blocker("MALFORMED_RECEIPT", "module architecture receipt missing repository block"))
        else:
            source_sha = repository.get("commit_sha") if isinstance(repository.get("commit_sha"), str) else None
            if repository.get("dirty") is True:
                status = _worst_status([status, "FAIL"])
                blockers.append(_blocker("EVIDENCE_WORKTREE_DIRTY", "module architecture receipt reports a dirty worktree"))
        comparison = data.get("baseline_comparison")
        if isinstance(comparison, dict) and comparison.get("ratchet_ok") is False and status == "PASS":
            status = "FAIL"
            blockers.append(_blocker("MODULE_RATCHET_FAILED", "module architecture baseline ratchet did not pass"))
        checks = data.get("checks")
        if isinstance(checks, list) and any(
            isinstance(item, Mapping) and item.get("status") == "FAIL" for item in checks
        ):
            status = "FAIL"
            blockers.append(_blocker("MODULE_CHECKS_FAILED", "module architecture checks contain FAIL"))
        return ParsedArtifact(
            schema=MODULE_SCHEMA,
            label=label,
            sha256=digest,
            artifact_ref=artifact_ref,
            data=data,
            gates=("module-boundary",),
            status=status,
            source_sha=source_sha,
            baseline_sha=None,
            observed_at=data.get("observed_at") if isinstance(data.get("observed_at"), str) else None,
            environment=None,
            evidence_refs=_extract_evidence_refs(data),
            blockers=blockers,
        )

    # Canon registry validation/diff/verify receipt.
    if data.get("schema") == CANON_RECEIPT_SCHEMA:
        blockers = []
        status = _normalize_status(data.get("status"))
        if not _has_required_keys(data, ("operation", "status", "source_sha", "observed_at")):
            status = _worst_status([status, "FAIL"])
            blockers.append(_blocker("MALFORMED_RECEIPT", "canon registry receipt missing required fields"))
        if data.get("operation") == "diff":
            diff = data.get("diff")
            if isinstance(diff, dict) and diff.get("breaking") is True:
                status = "FAIL"
                blockers.append(_blocker("CONTRACT_BREAKING_CHANGE", "contract diff reports breaking changes"))
        violations = data.get("violations")
        if isinstance(violations, list):
            errors = [v for v in violations if isinstance(v, Mapping) and str(v.get("severity", "")).upper() in {"ERROR", "CRITICAL", "HIGH"}]
            if errors and status == "PASS":
                status = "FAIL"
                blockers.append(_blocker("CONTRACT_VIOLATIONS_PRESENT", f"{len(errors)} contract error(s) reported"))
        gates = _map_canon_gates(data)
        return ParsedArtifact(
            schema=CANON_RECEIPT_SCHEMA,
            label=label,
            sha256=digest,
            artifact_ref=artifact_ref,
            data=data,
            gates=gates,
            status=status,
            source_sha=data.get("source_sha") if isinstance(data.get("source_sha"), str) else None,
            baseline_sha=data.get("baseline_sha") if isinstance(data.get("baseline_sha"), str) else None,
            observed_at=data.get("observed_at") if isinstance(data.get("observed_at"), str) else None,
            environment=None,
            evidence_refs=_extract_evidence_refs(data),
            blockers=blockers,
        )

    # Database governance receipt.
    if data.get("schema") == DB_SCHEMA:
        if data.get("kind") != "receipt":
            return None
        blockers = []
        status = _normalize_status(data.get("status"))
        source_sha = data.get("source_sha") if isinstance(data.get("source_sha"), str) else None
        if not _is_sha40(source_sha):
            status = _worst_status([status, "FAIL"])
            blockers.append(
                _blocker(
                    "EVIDENCE_SOURCE_SHA_UNRESOLVED",
                    "database governance receipt is not bound to an exact 40-hex source SHA",
                )
            )
        violations = data.get("violations")
        if isinstance(violations, list) and violations and status == "PASS":
            status = "FAIL"
            blockers.append(_blocker("DATABASE_VIOLATIONS_PRESENT", f"{len(violations)} database governance violation(s)"))
        migration_validation = data.get("migration_validation")
        if isinstance(migration_validation, dict):
            mv_status = _normalize_status(migration_validation.get("status"))
            if mv_status != "PASS":
                status = _worst_status([status, "FAIL"])
                blockers.append(_blocker("DATABASE_MIGRATION_NOT_PASS", "migration validation is not PASS"))
        observed = data.get("observed_at_utc") or data.get("observed_at")
        return ParsedArtifact(
            schema=DB_SCHEMA,
            label=label,
            sha256=digest,
            artifact_ref=artifact_ref,
            data=data,
            gates=("database-migration",),
            status=status,
            source_sha=source_sha,
            baseline_sha=data.get("baseline_sha") if isinstance(data.get("baseline_sha"), str) else None,
            observed_at=observed if isinstance(observed, str) else None,
            environment=None,
            evidence_refs=_extract_evidence_refs(data),
            blockers=blockers,
        )

    # Data boundaries receipt (also SQL/schema governance evidence).
    if data.get("schema") == DATA_BOUNDARIES_SCHEMA:
        blockers = []
        status = _normalize_status(data.get("status"))
        source_sha = data.get("source_sha") if isinstance(data.get("source_sha"), str) else None
        if not _is_sha40(source_sha):
            status = _worst_status([status, "FAIL"])
            blockers.append(_blocker("EVIDENCE_SOURCE_SHA_UNRESOLVED", "data boundaries receipt lacks exact source SHA"))
        if data.get("worktree_dirty") is True:
            status = _worst_status([status, "FAIL"])
            blockers.append(_blocker("EVIDENCE_WORKTREE_DIRTY", "data boundaries receipt reports a dirty worktree"))
        violations = data.get("violations")
        if isinstance(violations, list) and violations and status == "PASS":
            status = "FAIL"
            blockers.append(_blocker("DATABASE_VIOLATIONS_PRESENT", f"{len(violations)} data boundary violation(s)"))
        return ParsedArtifact(
            schema=DATA_BOUNDARIES_SCHEMA,
            label=label,
            sha256=digest,
            artifact_ref=artifact_ref,
            data=data,
            gates=("database-migration",),
            status=status,
            source_sha=source_sha,
            baseline_sha=data.get("baseline_sha") if isinstance(data.get("baseline_sha"), str) else None,
            observed_at=data.get("observed_at_utc") if isinstance(data.get("observed_at_utc"), str) else None,
            environment=None,
            evidence_refs=_extract_evidence_refs(data),
            blockers=blockers,
        )

    # Coverage governance receipt.
    if data.get("schema") == COVERAGE_SCHEMA:
        blockers = []
        status = _normalize_status(data.get("status"))
        gate_status = _normalize_status(data.get("gate_status")) if "gate_status" in data else status
        if gate_status != status:
            status = _worst_status([status, gate_status])
            if gate_status != "PASS":
                blockers.append(_blocker("COVERAGE_GATE_NOT_PASS", f"coverage gate status is {gate_status}"))
        if data.get("regression_flag") is True:
            status = "FAIL"
            blockers.append(_blocker("COVERAGE_REGRESSION", "coverage receipt reports regression_flag=true"))
        source_sha = data.get("source_sha") if isinstance(data.get("source_sha"), str) else None
        verification = data.get("verification")
        if isinstance(verification, dict):
            v_status = verification.get("status")
            if isinstance(v_status, str) and v_status.upper() != "VERIFIED" and status == "PASS":
                status = "FAIL"
                blockers.append(_blocker("COVERAGE_UNVERIFIED", "coverage receipt verification status is not VERIFIED"))
        freshness = data.get("freshness")
        freshness_status = freshness.get("status") if isinstance(freshness, dict) and isinstance(freshness.get("status"), str) else None
        refs = _extract_evidence_refs(data)
        if isinstance(data.get("receipt_id"), str):
            refs.append(f"coverage-receipt:{data['receipt_id']}")
        return ParsedArtifact(
            schema=COVERAGE_SCHEMA,
            label=label,
            sha256=digest,
            artifact_ref=artifact_ref,
            data=data,
            gates=("full-coverage", "coverage"),
            status=status,
            source_sha=source_sha,
            baseline_sha=data.get("baseline_sha") if isinstance(data.get("baseline_sha"), str) else None,
            observed_at=data.get("observed_at_utc") if isinstance(data.get("observed_at_utc"), str) else None,
            environment=None,
            evidence_refs=sorted(set(refs)),
            blockers=blockers,
            freshness_status=freshness_status,
        )

    # Release BOM validation receipt.
    if data.get("schema") == BOM_VALIDATION_SCHEMA:
        blockers = []
        status = _normalize_status(data.get("status"))
        mode = data.get("mode")
        if mode != "release_candidate":
            status = "FAIL"
            blockers.append(
                _blocker(
                    "DRAFT_BOM_NOT_RELEASE_CANDIDATE",
                    "release-bom gate requires a release_candidate BOM validation receipt",
                )
            )
        if status == "PASS":
            if data.get("valid") is not True or data.get("verdict") != "RELEASE_CANDIDATE_VALID":
                status = "FAIL"
                blockers.append(_blocker("RELEASE_BOM_INVALID", "release BOM validation receipt is not RELEASE_CANDIDATE_VALID"))
            if data.get("acceptance_status") != "PASS":
                status = "FAIL"
                blockers.append(_blocker("RELEASE_BOM_ACCEPTANCE_NOT_PASS", "release BOM acceptance status is not PASS"))
            findings = data.get("findings")
            if isinstance(findings, list) and any(
                isinstance(item, Mapping) and item.get("severity") == "ERROR" for item in findings
            ):
                status = "FAIL"
                blockers.append(_blocker("RELEASE_BOM_FINDINGS", "release BOM validation contains ERROR findings"))
        refs = _extract_evidence_refs(data)
        if isinstance(data.get("release_id"), str):
            refs.append(f"release-bom:{data['release_id']}")
        return ParsedArtifact(
            schema=BOM_VALIDATION_SCHEMA,
            label=label,
            sha256=digest,
            artifact_ref=artifact_ref,
            data=data,
            gates=("release-bom",),
            status=status,
            source_sha=data.get("source_sha") if isinstance(data.get("source_sha"), str) else None,
            baseline_sha=None,
            observed_at=data.get("observed_at") if isinstance(data.get("observed_at"), str) else None,
            environment=None,
            evidence_refs=sorted(set(refs)),
            blockers=blockers,
        )

    # Governance telemetry read-model snapshot (optional observability gate).
    if data.get("schema") == GOV_TELEMETRY_SCHEMA:
        blockers = []
        filters = data.get("filters") if isinstance(data.get("filters"), dict) else {}
        integrity = data.get("data_integrity") if isinstance(data.get("data_integrity"), dict) else {}
        checks = integrity.get("checks") if isinstance(integrity.get("checks"), dict) else {}
        candidate = filters.get("candidate_sha") if isinstance(filters.get("candidate_sha"), str) else None
        as_of = data.get("as_of") if isinstance(data.get("as_of"), str) else filters.get("as_of")
        sources = data.get("sources")
        status = "PASS"
        if not isinstance(sources, list) or not sources:
            status = "FAIL"
            blockers.append(_blocker("TELEMETRY_NO_SOURCES", "governance telemetry snapshot has no sources"))
        bad_counts = (
            "invalid_artifacts",
            "stale_records",
            "wrong_candidate_records",
            "unknown_candidate_records",
            "unknown_source_sha_records",
        )
        for key in bad_counts:
            value = checks.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                status = "FAIL"
                blockers.append(_blocker("TELEMETRY_INTEGRITY_FAILED", f"governance telemetry {key}={value}"))
        refs = _extract_evidence_refs(data)
        summary = data.get("summary") if isinstance(data.get("summary"), dict) else {}
        summary_refs = summary.get("evidence_refs")
        if isinstance(summary_refs, list):
            for item in summary_refs:
                safe = _safe_ref(item)
                if safe:
                    refs.append(safe)
        return ParsedArtifact(
            schema=GOV_TELEMETRY_SCHEMA,
            label=label,
            sha256=digest,
            artifact_ref=artifact_ref,
            data=data,
            gates=("governance-telemetry",),
            status=status,
            source_sha=candidate,
            baseline_sha=None,
            observed_at=as_of if isinstance(as_of, str) else None,
            environment=None,
            evidence_refs=sorted(set(refs)),
            blockers=blockers,
        )

    # Documented generic evidence receipt (for gates without an existing validator).
    if data.get("schema") == SCHEMA_EVIDENCE:
        gate_id = data.get("gate_id")
        if not isinstance(gate_id, str) or gate_id not in GATE_SPECS:
            raise InputError("EVIDENCE_GATE_ID_UNKNOWN", "ci-evidence receipt has unknown or missing gate_id")
        blockers = []
        status = _normalize_status(data.get("status"))
        if not _has_required_keys(
            data,
            ("schema", "gate_id", "status", "source_sha", "observed_at_utc", "evidence_refs"),
        ):
            status = _worst_status([status, "FAIL"])
            blockers.append(_blocker("MALFORMED_RECEIPT", "ci-evidence receipt missing required fields"))
        evidence_refs_raw = data.get("evidence_refs")
        evidence_refs = _extract_evidence_refs(data)
        if not isinstance(evidence_refs_raw, list) or not evidence_refs_raw or not evidence_refs:
            status = _worst_status([status, "FAIL"])
            blockers.append(_blocker("EVIDENCE_REFS_MISSING", "ci-evidence receipt requires non-empty evidence_refs"))
        checks = data.get("checks")
        if isinstance(checks, list):
            for item in checks:
                if isinstance(item, Mapping) and _normalize_status(item.get("status")) != "PASS":
                    status = _worst_status([status, "FAIL"])
                    blockers.append(_blocker("EVIDENCE_CHECKS_FAILED", "ci-evidence checks contain a non-PASS result"))
                    break
        if gate_id in {"critical-invariants", "contract-tests", "targeted-tests"}:
            if not isinstance(checks, list) or not checks or not all(
                isinstance(item, Mapping) and _normalize_status(item.get("status")) == "PASS"
                for item in checks
            ):
                status = _worst_status([status, "FAIL"])
                blockers.append(_blocker("GATE_CHECKS_REQUIRED", f"{gate_id} requires non-empty PASS checks"))
        details = data.get("details") if isinstance(data.get("details"), dict) else {}
        if gate_id == "independent-evidence":
            independent = data.get("independent") is True
            reviewer = data.get("reviewer")
            if not independent or not isinstance(reviewer, str) or not reviewer.strip():
                status = _worst_status([status, "FAIL"])
                blockers.append(_blocker("INDEPENDENT_EVIDENCE_REQUIRED", "independent-evidence requires independent=true and reviewer"))
        elif gate_id == "runtime-identity":
            runtime = details.get("runtime_identity") if isinstance(details.get("runtime_identity"), dict) else {}
            image = runtime.get("image")
            digestv = runtime.get("digest")
            if (
                not isinstance(image, str)
                or not image.strip()
                or not isinstance(digestv, str)
                or not re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", digestv)
            ):
                status = _worst_status([status, "FAIL"])
                blockers.append(
                    _blocker(
                        "RUNTIME_IDENTITY_INCOMPLETE",
                        "runtime-identity requires details.runtime_identity.image and sha256 digest",
                    )
                )
        elif gate_id == "release-route":
            route = details.get("release_route") if isinstance(details.get("release_route"), dict) else {}
            route_name = route.get("route")
            if (
                not isinstance(route_name, str)
                or not route_name.strip()
                or route.get("authorized") is not True
                or route.get("protected") is not True
                or route.get("duplicate_deployment_route") is not False
            ):
                status = _worst_status([status, "FAIL"])
                blockers.append(
                    _blocker(
                        "RELEASE_ROUTE_UNAUTHORIZED",
                        "release-route requires authorized/protected existing route and no duplicate deployment route",
                    )
                )
        return ParsedArtifact(
            schema=SCHEMA_EVIDENCE,
            label=label,
            sha256=digest,
            artifact_ref=artifact_ref,
            data=data,
            gates=(gate_id,),
            status=status,
            source_sha=data.get("source_sha") if isinstance(data.get("source_sha"), str) else None,
            baseline_sha=data.get("baseline_sha") if isinstance(data.get("baseline_sha"), str) else None,
            observed_at=data.get("observed_at_utc") if isinstance(data.get("observed_at_utc"), str) else None,
            environment=data.get("environment") if isinstance(data.get("environment"), str) else None,
            evidence_refs=evidence_refs,
            blockers=blockers,
        )
    return None


def _load_evidence_artifacts(
    paths: Sequence[str | Path],
) -> tuple[list[ParsedArtifact], list[dict[str, Any]], list[dict[str, Any]]]:
    file_paths: list[Path] = []
    for raw in paths:
        path = Path(raw)
        if not path.exists():
            raise InputError("EVIDENCE_PATH_MISSING", f"evidence path not found: {path.name}")
        if path.is_dir():
            for child in sorted(path.rglob("*.json")):
                if child.is_file():
                    file_paths.append(child)
        elif path.is_file():
            file_paths.append(path)
        else:
            raise InputError("EVIDENCE_PATH_INVALID", f"unsupported evidence path: {path.name}")

    recognized: list[ParsedArtifact] = []
    ignored: list[dict[str, Any]] = []
    seen_refs: set[tuple[str, str]] = set()
    for path in file_paths:
        try:
            raw_bytes = path.read_bytes()
        except OSError as exc:
            raise InputError("EVIDENCE_READ_FAILED", f"cannot read evidence artifact {path.name}: {type(exc).__name__}") from exc
        digest = sha256_bytes(raw_bytes)
        label = path.name
        artifact_ref = f"{label}#sha256:{digest}"
        if (label, digest) in seen_refs:
            continue
        seen_refs.add((label, digest))
        try:
            data = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise InputError("INVALID_EVIDENCE_JSON", f"evidence artifact is not valid JSON: {path.name}") from exc
        artifact = classify_artifact(data, label=label, digest=digest)
        if artifact is None:
            ignored.append(
                {
                    "ref": artifact_ref,
                    "sha256": digest,
                    "reason": "unrecognized_or_non_receipt_artifact",
                }
            )
            continue
        if not artifact.evidence_refs:
            artifact.evidence_refs = [_fallback_ref(artifact.schema, digest)]
        recognized.append(artifact)
    return recognized, recognized_artifacts_meta(recognized), ignored


def recognized_artifacts_meta(artifacts: Sequence[ParsedArtifact]) -> list[dict[str, Any]]:
    meta: list[dict[str, Any]] = []
    for artifact in sorted(artifacts, key=lambda a: (a.label, a.sha256, a.schema)):
        meta.append(
            {
                "ref": artifact.artifact_ref,
                "sha256": artifact.sha256,
                "schema": artifact.schema,
                "matched_gates": [gate for gate in GATE_ORDER if gate in artifact.gates],
            }
        )
    return meta


def _load_prior_ledgers(paths: Sequence[str | Path]) -> list[dict[str, Any]]:
    ledgers: list[dict[str, Any]] = []
    for raw in paths:
        path = Path(raw)
        if not path.is_file():
            raise InputError("PRIOR_LEDGER_NOT_FOUND", f"prior ledger not found: {path.name}")
        try:
            raw_bytes = path.read_bytes()
            data = json.loads(raw_bytes.decode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise InputError("INVALID_PRIOR_LEDGER", f"cannot parse prior ledger {path.name}") from exc
        if not isinstance(data, dict) or data.get("schema") != SCHEMA_LEDGER:
            raise InputError("INVALID_PRIOR_LEDGER", f"prior ledger has unsupported schema: {path.name}")
        if not isinstance(data.get("gates"), list):
            raise InputError("INVALID_PRIOR_LEDGER", f"prior ledger missing gates array: {path.name}")
        ledgers.append(
            {
                "label": path.name,
                "sha256": sha256_bytes(raw_bytes),
                "artifact_ref": f"{path.name}#sha256:{sha256_bytes(raw_bytes)}",
                "data": data,
            }
        )
    return ledgers


# ---------------------------------------------------------------------------
# Gate input/environment helpers
# ---------------------------------------------------------------------------


def _gate_input_globs(gate_id: str, config: dict[str, Any] | None) -> tuple[str, ...]:
    if config:
        gate_cfg = config["gates"].get(gate_id)
        if gate_cfg and "inputs" in gate_cfg:
            return gate_cfg["inputs"]
    return GATE_SPECS[gate_id].input_globs


def _gate_commands(gate_id: str, config: dict[str, Any] | None) -> tuple[tuple[str, ...], ...]:
    if not config:
        return ()
    gate_cfg = config["gates"].get(gate_id)
    if not gate_cfg:
        return ()
    return gate_cfg.get("commands", ())


def _gate_max_age(gate_id: str, default: int, config: dict[str, Any] | None) -> int:
    if config:
        gate_cfg = config["gates"].get(gate_id)
        if gate_cfg and "max_age_seconds" in gate_cfg:
            return int(gate_cfg["max_age_seconds"])
    return default


def _gate_timeout(gate_id: str, config: dict[str, Any] | None) -> int:
    if config:
        gate_cfg = config["gates"].get(gate_id)
        if gate_cfg and "timeout_seconds" in gate_cfg:
            return int(gate_cfg["timeout_seconds"])
    return DEFAULT_COMMAND_TIMEOUT_SECONDS


def _environment_compatible(
    evidence_env: str,
    current_env: str,
    config: dict[str, Any] | None,
) -> bool:
    if evidence_env == current_env:
        return True
    if config:
        allowed = config.get("compatible_environments", {}).get(current_env)
        if allowed is not None:
            return evidence_env in allowed
    return False


def _expected_evidence_list(gate_id: str) -> list[str]:
    spec = GATE_SPECS[gate_id]
    output: list[str] = []
    for schema in spec.accepted_schemas:
        if schema == SCHEMA_EVIDENCE:
            output.append(f"{SCHEMA_EVIDENCE}:{gate_id}")
        else:
            output.append(schema)
    return output


def _resolve_common(
    *,
    repo_root: str | Path,
    profile: str,
    baseline_sha: str | None,
    candidate_sha: str | None,
    environment: str | None,
    config_path: str | Path | None,
    observed_at: str | None,
    max_evidence_age_seconds: int | None,
) -> dict[str, Any]:
    if profile not in PROFILES:
        raise InputError("INVALID_PROFILE", f"profile must be one of: {', '.join(PROFILES)}")
    root = Path(repo_root)
    if not root.exists() or not root.is_dir():
        raise InputError("REPO_ROOT_MISSING", "repository root directory does not exist")
    config = load_config(config_path)
    effective_env = environment or (config["environment"] if config else None) or "local"
    if not effective_env.strip():
        raise InputError("INVALID_ENVIRONMENT", "environment must be non-empty")
    effective_env = effective_env.strip()
    if max_evidence_age_seconds is not None:
        if not _is_int(max_evidence_age_seconds) or max_evidence_age_seconds < 1:
            raise InputError("INVALID_MAX_AGE", "max evidence age must be a positive integer")
        max_age = max_evidence_age_seconds
    elif config and config.get("max_evidence_age_seconds") is not None:
        max_age = int(config["max_evidence_age_seconds"])
    else:
        max_age = DEFAULT_MAX_EVIDENCE_AGE_SECONDS
    observed_str = observed_at or utc_now()
    observed_dt = parse_timestamp(observed_str, field_name="observed_at")

    git_available = git_is_repo(root)
    head = git_head(root) if git_available else None
    if candidate_sha is not None:
        if not _is_sha40(candidate_sha):
            raise InputError("INVALID_CANDIDATE_SHA", "candidate SHA must be an exact 40-hex lowercase commit SHA")
        if git_available and head is not None and head != candidate_sha:
            raise InputError(
                "CANDIDATE_SHA_MISMATCH_HEAD",
                "explicit candidate SHA does not match repository HEAD",
            )
        candidate = candidate_sha
        candidate_origin = "explicit_argument"
    else:
        if not git_available or head is None:
            raise InputError(
                "CANDIDATE_SHA_REQUIRED",
                "candidate SHA is required when repository HEAD is unavailable",
            )
        candidate = head
        candidate_origin = "git_head"

    if baseline_sha is not None:
        if not _is_sha40(baseline_sha):
            raise InputError("INVALID_BASELINE_SHA", "baseline SHA must be an exact 40-hex lowercase commit SHA")
        baseline = baseline_sha
        baseline_origin = "explicit_argument"
    else:
        parent = git_parent_commit(root, candidate) if git_available else None
        if parent:
            baseline = parent
            baseline_origin = "git_parent"
        else:
            baseline = None
            baseline_origin = "absent"

    tracked_clean, worktree_status = git_tracked_worktree_status(root)
    return {
        "root": root,
        "profile": profile,
        "config": config,
        "config_digest": config["digest"] if config else None,
        "environment": effective_env,
        "max_age": max_age,
        "observed_str": observed_str,
        "observed_dt": observed_dt,
        "git_available": git_available,
        "candidate": candidate,
        "candidate_origin": candidate_origin,
        "baseline": baseline,
        "baseline_origin": baseline_origin,
        "tracked_clean": tracked_clean,
        "worktree_status": worktree_status,
    }


def _apply_config_requirement(
    gate_id: str,
    base_required: bool,
    config: dict[str, Any] | None,
) -> bool:
    if not config:
        return base_required
    gate_cfg = config["gates"].get(gate_id)
    if not gate_cfg or "required" not in gate_cfg:
        return base_required
    requested = bool(gate_cfg["required"])
    if base_required and not requested:
        raise InputError(
            "REQUIRED_GATE_DEMOTION_FORBIDDEN",
            f"config cannot demote required gate '{gate_id}' to optional",
        )
    return base_required or requested


def _fast_mr_selection(
    root: Path,
    candidate: str,
    baseline: str | None,
    config: dict[str, Any] | None,
) -> tuple[list[tuple[str, bool, list[str]]], list[dict[str, str]]]:
    if baseline is None:
        raise InputError(
            "BASELINE_REQUIRED_FOR_CHANGE_IMPACT",
            "Fast MR requires a baseline SHA (explicit or repository parent) for change impact detection",
        )
    changed = git_changed_files(root, baseline, candidate)
    selected: list[tuple[str, bool, list[str]]] = []
    excluded: list[dict[str, str]] = []
    for gate_id in FAST_MR_GATES:
        patterns = COMPILED_PATH_RULES.get(gate_id, ())
        matches = sorted(
            {path for path in changed if any(pattern.search(path) for pattern in patterns)}
        )
        if matches:
            required = _apply_config_requirement(gate_id, True, config)
            selected.append((gate_id, required, matches))
        else:
            excluded.append(
                {
                    "id": gate_id,
                    "reason": "no changed path matched gate impact rules",
                }
            )
    return selected, excluded


def _profile_selection(
    profile: str,
    config: dict[str, Any] | None,
) -> tuple[list[tuple[str, bool, list[str]]], list[dict[str, str]]]:
    if profile == "full-qa":
        required_gates = FULL_QA_REQUIRED
        optional_gates = OPTIONAL_GATES.get("full-qa", ())
        fast_only = ("contract-schema", "contract-compatibility", "targeted-tests", "coverage")
    else:
        required_gates = RELEASE_REQUIRED
        optional_gates = OPTIONAL_GATES.get("release", ())
        fast_only = ("contract-schema", "contract-compatibility", "targeted-tests", "coverage")
    selected: list[tuple[str, bool, list[str]]] = []
    for gate_id in required_gates:
        required = _apply_config_requirement(gate_id, True, config)
        selected.append((gate_id, required, [f"profile:{profile}"]))
    for gate_id in optional_gates:
        required = _apply_config_requirement(gate_id, False, config)
        selected.append((gate_id, required, [f"profile:{profile}"]))
    selected.sort(key=lambda item: GATE_ORDER.index(item[0]))
    excluded = [
        {
            "id": gate_id,
            "reason": f"not selected by profile {profile}; covered by full gates",
        }
        for gate_id in fast_only
    ]
    return selected, excluded


def _timing_projection(
    profile: str,
    selected: Sequence[tuple[str, bool, list[str]]],
    config: dict[str, Any] | None,
) -> dict[str, Any]:
    required_seconds = sum(GATE_SPECS[gate_id].projection_seconds for gate_id, req, _ in selected if req)
    total_seconds = sum(GATE_SPECS[gate_id].projection_seconds for gate_id, _, _ in selected)
    if config:
        override = config.get("timing_projection_seconds", {}).get(profile)
        if override is not None:
            total_seconds = int(override)
    return {
        "basis": "design_budget_projection_not_measured",
        "required_projection_seconds": required_seconds,
        "total_projection_seconds": total_seconds,
        "note": (
            "Design budget projections only, not measured CI timing. Actual duration "
            "depends on runner, cache, dependencies and project size and must be measured separately."
        ),
    }


def _repository_state(
    ctx: dict[str, Any],
    changed_files: list[str],
    changed_origin: str,
) -> dict[str, Any]:
    return {
        "git_available": bool(ctx["git_available"]),
        "candidate_sha": ctx["candidate"],
        "candidate_sha_origin": ctx["candidate_origin"],
        "baseline_sha": ctx["baseline"],
        "baseline_sha_origin": ctx["baseline_origin"],
        "changed_files": list(changed_files),
        "changed_files_origin": changed_origin,
        "tracked_worktree_clean": ctx["tracked_clean"],
        "worktree_status": ctx["worktree_status"],
    }


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------


def plan_gates(
    *,
    repo_root: str | Path = ".",
    profile: str = "fast-mr",
    baseline_sha: str | None = None,
    candidate_sha: str | None = None,
    environment: str | None = None,
    config_path: str | Path | None = None,
    observed_at: str | None = None,
) -> dict[str, Any]:
    """Select profile/impact gates and report missing evidence as NOT_RUN/UNKNOWN."""
    ctx = _resolve_common(
        repo_root=repo_root,
        profile=profile,
        baseline_sha=baseline_sha,
        candidate_sha=candidate_sha,
        environment=environment,
        config_path=config_path,
        observed_at=observed_at,
        max_evidence_age_seconds=None,
    )
    root = ctx["root"]
    config = ctx["config"]
    if profile == "fast-mr":
        selected, excluded = _fast_mr_selection(root, ctx["candidate"], ctx["baseline"], config)
        changed_files = git_changed_files(root, ctx["baseline"], ctx["candidate"]) if ctx["baseline"] else []
        changed_origin = "git_diff"
    else:
        selected, excluded = _profile_selection(profile, config)
        changed_files: list[str] = []
        changed_origin = "not_required"
        if ctx["git_available"] and ctx["baseline"] and git_commit_exists(root, ctx["baseline"]):
            try:
                changed_files = git_changed_files(root, ctx["baseline"], ctx["candidate"])
                changed_origin = "git_diff"
            except InputError:
                changed_files = []
                changed_origin = "not_required"

    gate_entries: list[dict[str, Any]] = []
    for gate_id, required, selected_by in sorted(selected, key=lambda item: GATE_ORDER.index(item[0])):
        spec = GATE_SPECS[gate_id]
        expected = _expected_evidence_list(gate_id)
        commands = _gate_commands(gate_id, config)
        missing = list(expected)
        if commands:
            missing.append(f"configured_command:{gate_id}")
        next_action = spec.action
        gate_entries.append(
            {
                "id": gate_id,
                "title": spec.title,
                "required": required,
                "selected": True,
                "selected_by": sorted(selected_by),
                "status": "NOT_RUN",
                "evidence_status": "UNKNOWN",
                "missing_evidence": missing,
                "expected_schemas": expected,
                "commands_configured": len(commands),
                "timing_projection_seconds": spec.projection_seconds,
                "next_action": next_action,
            }
        )
    required_count = sum(1 for entry in gate_entries if entry["required"])
    optional_count = len(gate_entries) - required_count
    return {
        "schema": SCHEMA_PLAN,
        "version": 1,
        "profile": profile,
        "observed_at_utc": ctx["observed_str"],
        "environment": ctx["environment"],
        "scope": LEDGER_SCOPE,
        "config_digest_sha256": ctx["config_digest"],
        "repository": _repository_state(ctx, changed_files, changed_origin),
        "gates": gate_entries,
        "excluded_gates": sorted(excluded, key=lambda item: GATE_ORDER.index(item["id"])),
        "summary": {
            "selected_total": len(gate_entries),
            "selected_required": required_count,
            "selected_optional": optional_count,
            "missing_required_evidence": required_count,
        },
        "status": "NOT_RUN",
        "verdict": "NOT_RUN",
        "exit_code": 0,
        "deployment": {"jobs_created": False, "existing_routes_only": True},
        "timing_projection": _timing_projection(profile, selected, config),
        "note": PLAN_NOTE,
    }


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------


def _bind_artifact(
    artifact: ParsedArtifact,
    *,
    gate_id: str,
    candidate: str,
    baseline: str | None,
    observed_dt: datetime,
    environment: str,
    max_age: int,
    config: dict[str, Any] | None,
    gate_input_digest: str,
) -> tuple[str, list[dict[str, str]], dict[str, Any]]:
    spec = GATE_SPECS[gate_id]
    status = artifact.status
    blockers: list[dict[str, str]] = list(artifact.blockers)
    if status != "PASS" and not blockers:
        blockers.append(
            _blocker(
                f"EVIDENCE_{status}",
                f"{artifact.schema} receipt status is {status}",
            )
        )
    evidence_sha = artifact.source_sha

    if not _is_sha40(evidence_sha):
        status = _worst_status([status, "FAIL"])
        if evidence_sha in (None, "", "UNKNOWN", "UNRESOLVED"):
            blockers.append(
                _blocker("EVIDENCE_SOURCE_SHA_UNRESOLVED", "evidence is not bound to an exact 40-hex source SHA")
            )
        else:
            blockers.append(_blocker("EVIDENCE_SHA_INVALID", "evidence source SHA is not a valid 40-hex commit SHA"))
    elif evidence_sha != candidate:
        status = _worst_status([status, "FAIL"])
        blockers.append(_blocker("EVIDENCE_SHA_MISMATCH", "evidence source SHA does not match exact candidate SHA"))

    has_baseline = _is_sha40(artifact.baseline_sha)
    if spec.requires_baseline:
        if baseline is None:
            status = _worst_status([status, "FAIL"])
            blockers.append(_blocker("BASELINE_SHA_REQUIRED", "gate requires a baseline SHA"))
        elif not has_baseline:
            status = _worst_status([status, "FAIL"])
            blockers.append(_blocker("BASELINE_SHA_MISSING", "evidence does not bind an exact baseline SHA"))
        elif artifact.baseline_sha != baseline:
            status = _worst_status([status, "FAIL"])
            blockers.append(_blocker("BASELINE_SHA_MISMATCH", "evidence baseline SHA does not match expected baseline"))
    elif baseline is not None and has_baseline and artifact.baseline_sha != baseline:
        status = _worst_status([status, "FAIL"])
        blockers.append(_blocker("BASELINE_SHA_MISMATCH", "evidence baseline SHA does not match expected baseline"))

    if artifact.environment and not _environment_compatible(artifact.environment, environment, config):
        status = _worst_status([status, "BLOCKED"])
        blockers.append(_blocker("ENVIRONMENT_INCOMPATIBLE", "evidence environment is not compatible with current environment"))

    freshness: dict[str, Any] = {
        "age_seconds": None,
        "max_age_seconds": max_age,
        "status": "UNKNOWN",
    }
    ts = parse_timestamp_safe(artifact.observed_at)
    if ts is None:
        status = _worst_status([status, "FAIL"])
        blockers.append(_blocker("EVIDENCE_TIMESTAMP_MISSING", "evidence has no valid UTC observed_at timestamp"))
    else:
        delta = (observed_dt - ts).total_seconds()
        age = int(delta)
        if delta < 0:
            freshness["status"] = "FUTURE"
            status = _worst_status([status, "FAIL"])
            blockers.append(_blocker("EVIDENCE_TIMESTAMP_FUTURE", "evidence timestamp is after evaluation time"))
        elif age > max_age:
            freshness["age_seconds"] = age
            freshness["status"] = "STALE"
            status = _worst_status([status, "FAIL"])
            blockers.append(_blocker("EVIDENCE_STALE", "evidence exceeds maximum allowed age"))
        else:
            freshness["age_seconds"] = age
            freshness["status"] = "FRESH"

    if artifact.freshness_status == "STALE":
        freshness["status"] = "STALE"
        status = _worst_status([status, "FAIL"])
        blockers.append(_blocker("EVIDENCE_STALE", "evidence receipt reports STALE freshness"))

    if artifact.schema == SCHEMA_EVIDENCE:
        declared_digest = artifact.data.get("input_digest")
        if declared_digest is not None:
            if not _is_sha256(declared_digest):
                status = _worst_status([status, "FAIL"])
                blockers.append(_blocker("EVIDENCE_INPUT_DIGEST_INVALID", "ci-evidence input_digest must be a sha256"))
            elif declared_digest != gate_input_digest:
                status = _worst_status([status, "FAIL"])
                blockers.append(_blocker("INPUT_DIGEST_MISMATCH", "evidence input digest differs from current gate inputs"))

    # Keep specific blocker codes first deterministic ordering.
    deduped_blockers: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for blocker in blockers:
        key = (blocker["code"], blocker["message"])
        if key not in seen:
            seen.add(key)
            deduped_blockers.append(blocker)
    return status, deduped_blockers, freshness


def _aggregate_gate_evidence(
    gate_id: str,
    artifacts: Sequence[ParsedArtifact],
    *,
    candidate: str,
    baseline: str | None,
    observed_dt: datetime,
    environment: str,
    max_age: int,
    config: dict[str, Any] | None,
    gate_input_digest: str,
) -> dict[str, Any]:
    statuses: list[str] = []
    blockers: list[dict[str, str]] = []
    evidence_refs: set[str] = set()
    artifact_refs: list[dict[str, Any]] = []
    receipt_schemas: set[str] = set()
    artifact_mtimes: list[datetime] = []
    source_shas: set[str] = set()
    baseline_shas: set[str] = set()
    freshness_docs: list[dict[str, Any]] = []
    for artifact in artifacts:
        status, art_blockers, freshness = _bind_artifact(
            artifact,
            gate_id=gate_id,
            candidate=candidate,
            baseline=baseline,
            observed_dt=observed_dt,
            environment=environment,
            max_age=max_age,
            config=config,
            gate_input_digest=gate_input_digest,
        )
        statuses.append(status)
        blockers.extend(art_blockers)
        evidence_refs.update(artifact.evidence_refs)
        artifact_refs.append(
            {
                "ref": artifact.artifact_ref,
                "sha256": artifact.sha256,
                "schema": artifact.schema,
            }
        )
        receipt_schemas.add(artifact.schema)
        if isinstance(artifact.source_sha, str):
            source_shas.add(artifact.source_sha)
        if isinstance(artifact.baseline_sha, str) and artifact.baseline_sha not in {"UNKNOWN", "UNRESOLVED"}:
            baseline_shas.add(artifact.baseline_sha)
        freshness_docs.append(freshness)
        ts = parse_timestamp_safe(artifact.observed_at)
        if ts is not None:
            artifact_mtimes.append(ts)

    worst = _worst_status(statuses) if statuses else "NOT_RUN"
    source_sha = next(iter(source_shas)) if len(source_shas) == 1 else "UNKNOWN"
    if source_sha not in {"UNKNOWN", "UNRESOLVED"} and not _is_sha40(source_sha):
        source_sha = "UNKNOWN"
    baseline_sha = next(iter(baseline_shas)) if len(baseline_shas) == 1 else "UNKNOWN"
    observed_at = format_timestamp(max(artifact_mtimes)) if artifact_mtimes else None
    if worst == "PASS":
        freshness = {
            "age_seconds": max((doc.get("age_seconds") or 0) for doc in freshness_docs),
            "max_age_seconds": max_age,
            "status": "FRESH",
        }
    elif freshness_docs:
        freshness = freshness_docs[0]
    else:
        freshness = {"age_seconds": None, "max_age_seconds": max_age, "status": "UNKNOWN"}
    deduped_blockers: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for blocker in blockers:
        key = (blocker["code"], blocker["message"])
        if key not in seen:
            seen.add(key)
            deduped_blockers.append(blocker)
    return {
        "status": worst,
        "source_sha": source_sha if source_sha in {"UNKNOWN", "UNRESOLVED"} or _is_sha40(source_sha) else "UNKNOWN",
        "baseline_sha": baseline_sha if baseline_sha in {"UNKNOWN", "UNRESOLVED"} or _is_sha40(baseline_sha) else "UNKNOWN",
        "observed_at_utc": observed_at,
        "freshness": freshness,
        "blockers": deduped_blockers,
        "evidence_refs": sorted(evidence_refs),
        "artifact_refs": artifact_refs,
        "receipt_schemas": sorted(receipt_schemas),
        "execution": {
            "mode": "receipt",
            "artifact_count": len(artifacts),
            "command_sha256": None,
            "command_results": [],
        },
        "reused": False,
        "reused_from": None,
    }


def _reuse_from_prior_ledgers(
    gate_id: str,
    prior_ledgers: Sequence[dict[str, Any]],
    *,
    candidate: str,
    baseline: str | None,
    observed_dt: datetime,
    environment: str,
    max_age: int,
    config: dict[str, Any] | None,
    gate_input_digest: str,
) -> dict[str, Any] | None:
    matches: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for ledger in prior_ledgers:
        data = ledger["data"]
        for entry in data.get("gates", []):
            if isinstance(entry, dict) and entry.get("id") == gate_id:
                matches.append((ledger, entry))
    if not matches:
        return None
    matches.sort(key=lambda item: (str(item[0]["label"]), str(item[0]["sha256"]), str(item[1].get("id"))))

    statuses: list[str] = []
    blockers: list[dict[str, str]] = []
    needs_rerun = False
    valid_entries: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for ledger, entry in matches:
        prior_repo = ledger["data"].get("repository") if isinstance(ledger["data"].get("repository"), dict) else {}
        prior_candidate = prior_repo.get("candidate_sha")
        entry_source = entry.get("source_sha")
        if prior_candidate != candidate or entry_source != candidate:
            statuses.append("FAIL")
            blockers.append(_blocker("EVIDENCE_SHA_MISMATCH", "prior ledger/evidence candidate SHA does not match current candidate"))
            continue
        prior_env = entry.get("environment") if isinstance(entry.get("environment"), str) else ledger["data"].get("environment")
        if not isinstance(prior_env, str) or not _environment_compatible(prior_env, environment, config):
            statuses.append("BLOCKED")
            blockers.append(_blocker("ENVIRONMENT_INCOMPATIBLE", "prior ledger evidence environment is not compatible"))
            continue
        entry_status = _normalize_status(entry.get("status"))
        if entry_status != "PASS":
            statuses.append(entry_status if entry_status != "PASS" else "UNKNOWN")
            blockers.append(_blocker("PRIOR_GATE_NOT_PASS", f"prior ledger gate status is {entry_status}"))
            prior_blockers = entry.get("blockers")
            if isinstance(prior_blockers, list):
                for item in prior_blockers:
                    if isinstance(item, dict) and isinstance(item.get("code"), str) and isinstance(item.get("message"), str):
                        blockers.append(_blocker(item["code"], item["message"]))
            continue
        refs = entry.get("evidence_refs")
        if not isinstance(refs, list) or not refs or not all(isinstance(r, str) and r for r in refs):
            statuses.append("FAIL")
            blockers.append(_blocker("EVIDENCE_REFS_MISSING", "prior ledger gate has no evidence_refs"))
            continue
        prior_digest = entry.get("input_digest")
        if not _is_sha256(prior_digest):
            statuses.append("FAIL")
            blockers.append(_blocker("EVIDENCE_INPUT_DIGEST_MISSING", "prior ledger gate has no valid input_digest"))
            continue
        ts = parse_timestamp_safe(entry.get("observed_at_utc"))
        if ts is None:
            statuses.append("FAIL")
            blockers.append(_blocker("EVIDENCE_TIMESTAMP_MISSING", "prior ledger gate has no valid observed_at_utc"))
            continue
        delta = (observed_dt - ts).total_seconds()
        if delta < 0:
            statuses.append("FAIL")
            blockers.append(_blocker("EVIDENCE_TIMESTAMP_FUTURE", "prior ledger gate timestamp is after evaluation time"))
            continue
        if int(delta) > max_age:
            statuses.append("FAIL")
            blockers.append(_blocker("EVIDENCE_STALE", "prior ledger gate evidence is stale"))
            continue
        if prior_digest != gate_input_digest:
            needs_rerun = True
            continue
        valid_entries.append((ledger, entry))

    if valid_entries and not statuses and not needs_rerun:
        ledger, entry = valid_entries[0]
        ts = parse_timestamp_safe(entry.get("observed_at_utc"))
        age = int((observed_dt - ts).total_seconds()) if ts else None
        prior_baseline = entry.get("baseline_sha")
        baseline_sha = prior_baseline if isinstance(prior_baseline, str) and prior_baseline else "UNKNOWN"
        if baseline is not None and baseline_sha not in {"UNKNOWN", "UNRESOLVED"} and baseline_sha != baseline:
            return {
                "status": "FAIL",
                "source_sha": candidate,
                "baseline_sha": baseline_sha if _is_sha40(baseline_sha) else "UNKNOWN",
                "observed_at_utc": entry.get("observed_at_utc"),
                "freshness": {"age_seconds": age, "max_age_seconds": max_age, "status": "FRESH"},
                "blockers": [_blocker("BASELINE_SHA_MISMATCH", "prior ledger baseline SHA does not match expected baseline")],
                "evidence_refs": sorted(set(entry.get("evidence_refs", []))),
                "artifact_refs": [
                    {
                        "ref": ledger["artifact_ref"],
                        "sha256": ledger["sha256"],
                        "schema": SCHEMA_LEDGER,
                    }
                ],
                "receipt_schemas": sorted(
                    s for s in entry.get("receipt_schemas", []) if isinstance(s, str) and s
                ),
                "execution": {
                    "mode": "prior_ledger",
                    "artifact_count": 0,
                    "command_sha256": None,
                    "command_results": [],
                },
                "reused": False,
                "reused_from": f"{ledger['label']}#{gate_id}",
            }
        return {
            "status": "PASS",
            "source_sha": candidate,
            "baseline_sha": baseline_sha if baseline_sha in {"UNKNOWN", "UNRESOLVED"} or _is_sha40(baseline_sha) else "UNKNOWN",
            "observed_at_utc": entry.get("observed_at_utc"),
            "freshness": {"age_seconds": age, "max_age_seconds": max_age, "status": "FRESH"},
            "blockers": [],
            "evidence_refs": sorted(set(entry.get("evidence_refs", []))),
            "artifact_refs": [
                {
                    "ref": ledger["artifact_ref"],
                    "sha256": ledger["sha256"],
                    "schema": SCHEMA_LEDGER,
                }
            ],
            "receipt_schemas": sorted(
                s for s in entry.get("receipt_schemas", []) if isinstance(s, str) and s
            ),
            "execution": {
                "mode": "prior_ledger",
                "artifact_count": 0,
                "command_sha256": None,
                "command_results": [],
            },
            "reused": True,
            "reused_from": f"{ledger['label']}#{gate_id}",
        }

    if statuses:
        worst = _worst_status(statuses)
        observation = matches[0][0]
        entry0 = matches[0][1]
        return {
            "status": worst,
            "source_sha": candidate if entry0.get("source_sha") == candidate else "UNKNOWN",
            "baseline_sha": entry0.get("baseline_sha") if isinstance(entry0.get("baseline_sha"), str) else "UNKNOWN",
            "observed_at_utc": entry0.get("observed_at_utc") if isinstance(entry0.get("observed_at_utc"), str) else None,
            "freshness": {"age_seconds": None, "max_age_seconds": max_age, "status": "UNKNOWN"},
            "blockers": blockers,
            "evidence_refs": sorted(
                {ref for _, entry in matches for ref in entry.get("evidence_refs", []) if isinstance(ref, str)}
            ),
            "artifact_refs": [
                {
                    "ref": observation["artifact_ref"],
                    "sha256": observation["sha256"],
                    "schema": SCHEMA_LEDGER,
                }
            ],
            "receipt_schemas": sorted(
                {
                    s
                    for _, entry in matches
                    for s in entry.get("receipt_schemas", [])
                    if isinstance(s, str) and s
                }
            ),
            "execution": {
                "mode": "prior_ledger",
                "artifact_count": 0,
                "command_sha256": None,
                "command_results": [],
            },
            "reused": False,
            "reused_from": None,
        }

    if needs_rerun:
        return {
            "status": "NOT_RUN",
            "needs_rerun": True,
            "source_sha": "UNKNOWN",
            "baseline_sha": "UNKNOWN",
            "observed_at_utc": None,
            "freshness": {"age_seconds": None, "max_age_seconds": max_age, "status": "UNKNOWN"},
            "blockers": [
                _blocker(
                    "INPUT_DIGEST_MISMATCH_REQUIRES_RERUN",
                    "prior evidence input digest differs from current gate inputs; rerun required",
                )
            ],
            "evidence_refs": [],
            "artifact_refs": [],
            "receipt_schemas": [],
            "execution": {
                "mode": "prior_ledger",
                "artifact_count": 0,
                "command_sha256": None,
                "command_results": [],
            },
            "reused": False,
            "reused_from": None,
        }
    # No valid reuse and no invalid evidence; treat as no prior evidence.
    return None


def _command_env() -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "LANG": os.environ.get("LANG", "C"),
        "LC_ALL": os.environ.get("LC_ALL", "C"),
        "TMPDIR": os.environ.get("TMPDIR", ""),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
    }


def _execute_commands(
    gate_id: str,
    commands: Sequence[tuple[str, ...]],
    *,
    repo_root: Path,
    timeout: int,
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    all_ok = True
    fail_blockers: list[dict[str, str]] = []
    for index, command in enumerate(commands):
        try:
            proc = subprocess.run(
                list(command),
                cwd=str(repo_root),
                capture_output=True,
                env=_command_env(),
                stdin=subprocess.DEVNULL,
                timeout=timeout,
                shell=False,
                check=False,
            )
            stdout = proc.stdout or b""
            stderr = proc.stderr or b""
            results.append(
                {
                    "command_index": index,
                    "exit_code": int(proc.returncode),
                    "stdout_sha256": sha256_bytes(stdout),
                    "stderr_sha256": sha256_bytes(stderr),
                }
            )
            if proc.returncode != 0:
                all_ok = False
                fail_blockers.append(
                    _blocker("COMMAND_FAILED", f"configured command {index} exited with code {proc.returncode}")
                )
        except subprocess.TimeoutExpired:
            all_ok = False
            results.append(
                {
                    "command_index": index,
                    "exit_code": 124,
                    "stdout_sha256": sha256_bytes(b""),
                    "stderr_sha256": sha256_bytes(b"timeout"),
                }
            )
            fail_blockers.append(_blocker("COMMAND_TIMEOUT", f"configured command {index} timed out"))
        except OSError as exc:
            all_ok = False
            results.append(
                {
                    "command_index": index,
                    "exit_code": 127,
                    "stdout_sha256": sha256_bytes(b""),
                    "stderr_sha256": sha256_bytes(type(exc).__name__.encode("utf-8")),
                }
            )
            fail_blockers.append(_blocker("COMMAND_NOT_EXECUTABLE", f"configured command {index} could not be executed"))
    command_sha256 = sha256_text(canonical_json([list(command) for command in commands]))
    return {
        "status": "PASS" if all_ok else "FAIL",
        "blockers": fail_blockers,
        "command_sha256": command_sha256,
        "command_results": results,
    }


def _gate_entry_base(
    gate_id: str,
    *,
    required: bool,
    candidate: str,
    baseline: str | None,
    environment: str,
    gate_input_digest: str,
) -> dict[str, Any]:
    spec = GATE_SPECS[gate_id]
    return {
        "id": gate_id,
        "title": spec.title,
        "required": required,
        "status": "NOT_RUN",
        "source_sha": "UNKNOWN",
        "baseline_sha": "UNKNOWN",
        "expected_candidate_sha": candidate,
        "expected_baseline_sha": baseline,
        "input_digest": gate_input_digest,
        "observed_at_utc": None,
        "environment": environment,
        "reused": False,
        "reused_from": None,
        "execution": {
            "mode": "not_run",
            "artifact_count": 0,
            "command_sha256": None,
            "command_results": [],
        },
        "evidence_refs": [],
        "artifact_refs": [],
        "receipt_schemas": [],
        "blockers": [],
        "freshness": {
            "age_seconds": None,
            "max_age_seconds": DEFAULT_MAX_EVIDENCE_AGE_SECONDS,
            "status": "UNKNOWN",
        },
        "timing_projection_seconds": spec.projection_seconds,
        "next_action": spec.action,
    }


def evaluate_gates(
    *,
    repo_root: str | Path = ".",
    profile: str = "fast-mr",
    baseline_sha: str | None = None,
    candidate_sha: str | None = None,
    environment: str | None = None,
    config_path: str | Path | None = None,
    evidence_paths: Sequence[str | Path] = (),
    prior_ledger_paths: Sequence[str | Path] = (),
    max_evidence_age_seconds: int | None = None,
    observed_at: str | None = None,
) -> dict[str, Any]:
    """Evaluate selected CI gates into a deterministic gate ledger."""
    if prior_ledger_paths and profile != "release":
        raise InputError("PRIOR_LEDGER_PROFILE_UNSUPPORTED", "prior ledger reuse is supported only for release profile")
    ctx = _resolve_common(
        repo_root=repo_root,
        profile=profile,
        baseline_sha=baseline_sha,
        candidate_sha=candidate_sha,
        environment=environment,
        config_path=config_path,
        observed_at=observed_at,
        max_evidence_age_seconds=max_evidence_age_seconds,
    )
    root: Path = ctx["root"]
    config: dict[str, Any] | None = ctx["config"]
    candidate: str = ctx["candidate"]
    baseline: str | None = ctx["baseline"]
    environment: str = ctx["environment"]
    observed_dt: datetime = ctx["observed_dt"]
    max_age: int = ctx["max_age"]

    changed_files: list[str]
    changed_origin: str
    if profile == "fast-mr":
        selected, _excluded = _fast_mr_selection(root, candidate, baseline, config)
        changed_files = git_changed_files(root, baseline, candidate) if baseline else []
        changed_origin = "git_diff"
    else:
        selected, _excluded = _profile_selection(profile, config)
        changed_files = []
        changed_origin = "not_required"
        if ctx["git_available"] and baseline and git_commit_exists(root, baseline):
            try:
                changed_files = git_changed_files(root, baseline, candidate)
                changed_origin = "git_diff"
            except InputError:
                changed_files = []
                changed_origin = "not_required"

    recognized, evidence_meta, ignored = _load_evidence_artifacts(evidence_paths)
    prior_ledgers = _load_prior_ledgers(prior_ledger_paths) if prior_ledger_paths else []
    input_cache = InputDigestCache(root)
    selected_ids = {gate_id for gate_id, _, _ in selected}

    gate_entries: list[dict[str, Any]] = []
    for gate_id, required, _selected_by in sorted(selected, key=lambda item: GATE_ORDER.index(item[0])):
        spec = GATE_SPECS[gate_id]
        gate_max_age = _gate_max_age(gate_id, max_age, config)
        gate_input_digest = compute_input_digest(
            root, gate_id, _gate_input_globs(gate_id, config), input_cache
        )
        entry = _gate_entry_base(
            gate_id,
            required=required,
            candidate=candidate,
            baseline=baseline,
            environment=environment,
            gate_input_digest=gate_input_digest,
        )
        entry["freshness"]["max_age_seconds"] = gate_max_age
        direct = [artifact for artifact in recognized if gate_id in artifact.gates]

        if direct:
            aggregate = _aggregate_gate_evidence(
                gate_id,
                direct,
                candidate=candidate,
                baseline=baseline,
                observed_dt=observed_dt,
                environment=environment,
                max_age=gate_max_age,
                config=config,
                gate_input_digest=gate_input_digest,
            )
            entry.update(aggregate)
            if entry["status"] != "PASS":
                entry["next_action"] = spec.action
            else:
                entry["next_action"] = None
            gate_entries.append(entry)
            continue

        reused: dict[str, Any] | None = None
        reuse_rejected_for_rerun = False
        if profile == "release" and prior_ledgers:
            reused = _reuse_from_prior_ledgers(
                gate_id,
                prior_ledgers,
                candidate=candidate,
                baseline=baseline,
                observed_dt=observed_dt,
                environment=environment,
                max_age=gate_max_age,
                config=config,
                gate_input_digest=gate_input_digest,
            )
            if reused is not None:
                if reused.get("needs_rerun"):
                    reuse_rejected_for_rerun = True
                else:
                    entry.update(reused)
                    if entry["status"] != "PASS":
                        entry["next_action"] = spec.action
                    else:
                        entry["next_action"] = None
                    gate_entries.append(entry)
                    continue

        commands = _gate_commands(gate_id, config)
        if commands and (not direct) and (reused is None or reuse_rejected_for_rerun):
            command_result = _execute_commands(
                gate_id,
                commands,
                repo_root=root,
                timeout=_gate_timeout(gate_id, config),
            )
            status = command_result["status"]
            entry.update(
                {
                    "status": status,
                    "source_sha": candidate,
                    "baseline_sha": baseline if baseline else "UNKNOWN",
                    "observed_at_utc": ctx["observed_str"],
                    "freshness": {
                        "age_seconds": 0,
                        "max_age_seconds": gate_max_age,
                        "status": "FRESH",
                    },
                    "blockers": command_result["blockers"],
                    "evidence_refs": [
                        f"command:{gate_id}:sha256:{command_result['command_sha256'][:16]}"
                    ],
                    "artifact_refs": [],
                    "receipt_schemas": ["configured-command"],
                    "execution": {
                        "mode": "command",
                        "artifact_count": 0,
                        "command_sha256": command_result["command_sha256"],
                        "command_results": command_result["command_results"],
                    },
                    "reused": False,
                    "reused_from": None,
                    "next_action": spec.action if status != "PASS" else None,
                }
            )
            gate_entries.append(entry)
            continue

        if reuse_rejected_for_rerun:
            entry["status"] = "NOT_RUN"
            entry["blockers"] = [
                _blocker(
                    "INPUT_DIGEST_MISMATCH_REQUIRES_RERUN",
                    "prior evidence input digest differs from current gate inputs; rerun required",
                )
            ]
            entry["next_action"] = f"Rerun {gate_id} for current inputs or configure a gate command."
        else:
            entry["status"] = "NOT_RUN"
            entry["blockers"] = [
                _blocker("EVIDENCE_MISSING", f"no PASS receipt/evidence or configured command for {gate_id}")
            ]
            entry["next_action"] = spec.action
        gate_entries.append(entry)

    global_blockers: list[dict[str, str]] = []
    if ctx["tracked_clean"] is False:
        global_blockers.append(
            _blocker(
                "TRACKED_WORKTREE_MODIFIED",
                "tracked repository files are modified; evidence/outputs are not bound to the exact candidate tree",
            )
        )

    required_entries = [entry for entry in gate_entries if entry["required"]]
    statuses = [entry["status"] for entry in required_entries]
    verdict = _worst_status(statuses) if statuses else "PASS"
    if global_blockers and verdict == "PASS":
        verdict = "BLOCKED"
    elif global_blockers:
        verdict = _worst_status([verdict, "BLOCKED"])

    required_counts = {status: 0 for status in STATUS_VALUES}
    for entry in required_entries:
        required_counts[entry["status"]] = required_counts.get(entry["status"], 0) + 1
    optional_entries = [entry for entry in gate_entries if not entry["required"]]
    summary = {
        "total_gates": len(gate_entries),
        "required_total": len(required_entries),
        "required_passed": required_counts.get("PASS", 0),
        "required_failed": required_counts.get("FAIL", 0),
        "required_blocked": required_counts.get("BLOCKED", 0),
        "required_partial": required_counts.get("PARTIAL", 0),
        "required_unknown": required_counts.get("UNKNOWN", 0),
        "required_not_run": required_counts.get("NOT_RUN", 0),
        "optional_total": len(optional_entries),
        "optional_passed": sum(1 for entry in optional_entries if entry["status"] == "PASS"),
        "reused_gates": sum(1 for entry in gate_entries if entry["reused"]),
        "executed_commands": sum(
            1
            for entry in gate_entries
            if entry["execution"]["mode"] == "command"
        ),
    }

    action_plan: list[dict[str, Any]] = []
    for entry in gate_entries:
        if entry["status"] == "PASS":
            continue
        priority = 1 if entry["required"] else 2
        action_text = entry["next_action"] or GATE_SPECS[entry["id"]].action
        blocker_text = "; ".join(f"{b['code']}: {b['message']}" for b in entry["blockers"])
        if blocker_text:
            action_text = f"{action_text} Blockers: {blocker_text}"
        action_plan.append(
            {
                "gate": entry["id"],
                "status": entry["status"],
                "action": action_text,
                "priority": priority,
                "projected_seconds": entry["timing_projection_seconds"],
            }
        )
    action_plan.sort(key=lambda item: (item["priority"], GATE_ORDER.index(item["gate"]) if item["gate"] in GATE_ORDER else 999))
    for blocker in global_blockers:
        action_plan.append(
            {
                "gate": None,
                "status": "BLOCKED",
                "action": f"Restore a clean tracked worktree at the exact candidate SHA. {blocker['code']}: {blocker['message']}",
                "priority": 0,
                "projected_seconds": None,
            }
        )
    action_plan.sort(key=lambda item: (item["priority"], GATE_ORDER.index(item["gate"]) if item["gate"] in GATE_ORDER else 999))

    exit_code = 0 if verdict == "PASS" else 1
    return {
        "schema": SCHEMA_LEDGER,
        "version": 1,
        "profile": profile,
        "observed_at_utc": ctx["observed_str"],
        "environment": environment,
        "scope": LEDGER_SCOPE,
        "config_digest_sha256": ctx["config_digest"],
        "repository": _repository_state(ctx, changed_files, changed_origin),
        "gates": gate_entries,
        "summary": summary,
        "verdict": verdict,
        "status": verdict,
        "exit_code": exit_code,
        "blockers": global_blockers,
        "action_plan": action_plan,
        "timing_projection": _timing_projection(profile, selected, config),
        "evidence_artifacts": evidence_meta,
        "ignored_artifacts": ignored,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _add_common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repo-root", default=".", help="repository/worktree root (default: .)")
    parser.add_argument(
        "--profile",
        choices=PROFILES,
        default="fast-mr",
        help="gate profile (default: fast-mr)",
    )
    parser.add_argument("--baseline-sha", help="exact 40-hex baseline commit SHA")
    parser.add_argument("--candidate-sha", help="exact 40-hex candidate commit SHA (default: git HEAD)")
    parser.add_argument("--environment", help="evaluation/evidence environment name")
    parser.add_argument("--config", help="CI governance gate config JSON")
    parser.add_argument("--observed-at", help="UTC timestamp YYYY-MM-DDTHH:MM:SSZ for deterministic output")
    parser.add_argument("--output", help="also write deterministic JSON to this path")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ci_governance",
        description="AlphaDev CI governance gate planner/evaluator (stdlib only; no network).",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan", help="plan profile/impact gate selection without evaluating gates")
    _add_common_arguments(plan)
    evaluate = sub.add_parser("evaluate", help="evaluate gates into a deterministic ledger")
    _add_common_arguments(evaluate)
    evaluate.add_argument(
        "--evidence",
        action="append",
        default=[],
        metavar="PATH",
        help="receipt/evidence file or directory (repeatable)",
    )
    evaluate.add_argument(
        "--evidence-dir",
        action="append",
        default=[],
        metavar="DIR",
        help="evidence directory alias (repeatable)",
    )
    evaluate.add_argument(
        "--prior-ledger",
        action="append",
        default=[],
        metavar="PATH",
        help="prior gate ledger JSON for release evidence reuse (repeatable)",
    )
    evaluate.add_argument(
        "--max-evidence-age-seconds",
        type=int,
        default=None,
        help="maximum evidence age in seconds (default: config or 86400)",
    )
    return parser


def _emit(payload: Mapping[str, Any], output: str | None) -> None:
    text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    if output:
        output_path = Path(output)
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(text, encoding="utf-8")
        except OSError as exc:
            raise InputError("OUTPUT_WRITE_FAILED", f"cannot write output file {output_path.name}") from exc
    sys.stdout.write(text)


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            payload = plan_gates(
                repo_root=args.repo_root,
                profile=args.profile,
                baseline_sha=args.baseline_sha,
                candidate_sha=args.candidate_sha,
                environment=args.environment,
                config_path=args.config,
                observed_at=args.observed_at,
            )
            _emit(payload, args.output)
            return 0
        if args.command == "evaluate":
            evidence_paths = list(args.evidence) + list(args.evidence_dir)
            payload = evaluate_gates(
                repo_root=args.repo_root,
                profile=args.profile,
                baseline_sha=args.baseline_sha,
                candidate_sha=args.candidate_sha,
                environment=args.environment,
                config_path=args.config,
                evidence_paths=evidence_paths,
                prior_ledger_paths=args.prior_ledger,
                max_evidence_age_seconds=args.max_evidence_age_seconds,
                observed_at=args.observed_at,
            )
            _emit(payload, args.output)
            return int(payload["exit_code"])
    except InputError as exc:
        error = {
            "schema": SCHEMA_ERROR,
            "error": type(exc).__name__,
            "code": exc.code,
            "message": exc.message,
        }
        print(json.dumps(error, sort_keys=True, ensure_ascii=True), file=sys.stderr)
        return 2
    except OSError as exc:
        error = {
            "schema": SCHEMA_ERROR,
            "error": type(exc).__name__,
            "code": "IO_ERROR",
            "message": str(exc),
        }
        print(json.dumps(error, sort_keys=True, ensure_ascii=True), file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
