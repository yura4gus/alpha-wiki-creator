"""Execution-node port and contracts for distributed Agent Factory work.

The port is intentionally free of SSH/tmux/provider imports.  Concrete
adapters (for example ``agent_factory.execution_node_ssh``) implement the
``ExecutionNodePort`` protocol.  Validation here is pure and deterministic so
callers can reject stale revisions, unbounded delegation and conflicting
ownership before any remote side effect occurs.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, Protocol, runtime_checkable

SCHEMA = "agent-factory.execution-node/1"
MAX_DELEGATION_DEPTH = 3
ALLOWED_RUNNERS = frozenset({"codex", "unittest", "sleep"})
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_MODULE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_NODE_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")
_SAFE_DEST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")


class ExecutionNodeError(ValueError):
    """Base error for invalid node requests."""

    code = "EXECUTION_NODE_ERROR"


class StaleSourceError(ExecutionNodeError):
    code = "STALE_SOURCE_SHA"


class ScopeViolation(ExecutionNodeError):
    code = "UNAUTHORIZED_SCOPE"


class DelegationLimitError(ExecutionNodeError):
    code = "DELEGATION_LIMIT"


class DuplicateRunError(ExecutionNodeError):
    code = "DUPLICATE_RUN"


class ExecutionNodeTransportError(ExecutionNodeError):
    code = "TRANSPORT_ERROR"


@dataclass(frozen=True)
class NodeResources:
    architecture: str = "UNKNOWN"
    cpu_cores: int | None = None
    memory_bytes: int | None = None
    storage_available_bytes: int | None = None
    load1: float | None = None

    def __post_init__(self) -> None:
        if self.cpu_cores is not None and (type(self.cpu_cores) is not int or self.cpu_cores < 1):
            raise ExecutionNodeError("cpu_cores must be a positive integer or null")
        for name in ("memory_bytes", "storage_available_bytes"):
            value = getattr(self, name)
            if value is not None and (type(value) is not int or value < 0):
                raise ExecutionNodeError(f"{name} must be a non-negative integer or null")


@dataclass(frozen=True)
class NodeSnapshot:
    node_id: str
    node_label: str
    ssh_reachable: bool
    worker_ready: bool
    direct_executor_ready: bool
    resources: NodeResources = field(default_factory=NodeResources)
    access: str = "UNKNOWN"
    auth: dict[str, Any] = field(default_factory=dict)
    tmux_sessions: list[str] = field(default_factory=list)
    last_heartbeat_at: str | None = None
    observed_at: str | None = None
    active_runs: list[dict[str, Any]] = field(default_factory=list)
    recent_runs: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    schema: str = SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TaskAssignment:
    task_id: str
    run_id: str
    node_id: str
    repo: str
    source_sha: str
    owned_paths: list[str] = field(default_factory=list)
    runner: str = "codex"
    prompt: str = ""
    test_module: str = ""
    sleep_seconds: int = 0
    timeout_seconds: int = 300
    agent_id: str = "local-master"
    role_id: str = "AD-04"
    parent_task_id: str | None = None
    parent_run_id: str | None = None
    delegation_depth: int = 0
    max_delegation_depth: int = 2
    acceptance_criteria: list[str] = field(default_factory=list)
    result_destination: str = "local-integration"
    model: str = "gpt-5.6-sol"
    session_id: str | None = None
    parent_session_id: str | None = None
    schema: str = SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SyncResult:
    ok: bool
    node_id: str
    source_sha: str
    repo_path: str
    bundle_verified: bool = False
    ref: str | None = None
    previous_main_sha: str | None = None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _safe_id(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not _ID_RE.fullmatch(value):
        raise ScopeViolation(f"{field_name} must match {_ID_RE.pattern}")
    return value


def _safe_node(value: Any) -> str:
    if not isinstance(value, str) or not _NODE_RE.fullmatch(value):
        raise ScopeViolation(f"node_id must match {_NODE_RE.pattern}")
    return value


def _safe_owned_paths(value: Any, *, required: bool) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ScopeViolation("owned_paths must be a list of repository-relative paths")
    result: list[str] = []
    for raw in value:
        item = raw.strip()
        if not item or item.startswith("/") or "\\" in item or any(
            part in ("", ".", "..") for part in item.split("/")
        ):
            raise ScopeViolation(f"unsafe owned path: {raw!r}")
        if item in result:
            raise ScopeViolation(f"duplicate owned path: {item}")
        result.append(item)
    if required and not result:
        raise ScopeViolation("owned_paths must declare the allowed file scope")
    return result


def _validate_acceptance(value: Any) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ScopeViolation("acceptance_criteria must be non-empty strings")
    if any(len(item) > 2000 for item in value):
        raise ScopeViolation("acceptance criteria entries must be <= 2000 characters")
    return [item.strip() for item in value]


def validate_assignment(assignment: TaskAssignment | Mapping[str, Any]) -> dict[str, Any]:
    """Validate an assignment and return a normalised plain-dict copy."""
    data = assignment.to_dict() if isinstance(assignment, TaskAssignment) else dict(assignment)
    task_id = _safe_id(data.get("task_id"), "task_id")
    run_id = _safe_id(data.get("run_id"), "run_id")
    node_id = _safe_node(data.get("node_id"))
    repo = data.get("repo")
    if not isinstance(repo, str) or not repo.strip() or ".." in repo.split("/"):
        raise ScopeViolation("repo must be a clean repository path or alias")
    source_sha = data.get("source_sha")
    if not isinstance(source_sha, str) or not _SHA40_RE.fullmatch(source_sha):
        raise StaleSourceError("source_sha must be an exact 40-hex commit SHA")
    runner = data.get("runner")
    if runner not in ALLOWED_RUNNERS:
        raise ScopeViolation(f"runner must be one of {sorted(ALLOWED_RUNNERS)}")
    depth = data.get("delegation_depth", 0)
    max_depth = data.get("max_delegation_depth", 2)
    if type(depth) is not int or depth < 0 or type(max_depth) is not int:
        raise DelegationLimitError("delegation depth values must be non-negative integers")
    if max_depth < 0 or max_depth > MAX_DELEGATION_DEPTH:
        raise DelegationLimitError(f"max_delegation_depth must be 0..{MAX_DELEGATION_DEPTH}")
    if depth > max_depth:
        raise DelegationLimitError("delegation_depth exceeds max_delegation_depth")
    parent_task = data.get("parent_task_id")
    parent_run = data.get("parent_run_id")
    if depth > 0 or parent_task or parent_run:
        if depth < 1:
            raise DelegationLimitError("delegated task must declare delegation_depth >= 1")
        for name, value in (("parent_task_id", parent_task), ("parent_run_id", parent_run)):
            if not isinstance(value, str) or not _ID_RE.fullmatch(value):
                raise ScopeViolation(f"delegated task requires valid {name}")
        if parent_task == task_id:
            raise DelegationLimitError("a task cannot be its own parent")
    else:
        if parent_task is not None or parent_run is not None:
            raise ScopeViolation("parent references require delegation_depth >= 1")
    owned = _safe_owned_paths(data.get("owned_paths", []), required=runner == "codex")
    acceptance = _validate_acceptance(data.get("acceptance_criteria", []))
    if depth > 0 and not acceptance:
        raise ScopeViolation("delegated task requires explicit acceptance_criteria")
    destination = data.get("result_destination", "local-integration")
    if not isinstance(destination, str) or not _SAFE_DEST_RE.fullmatch(destination) or ".." in destination:
        raise ScopeViolation("result_destination is unsafe")
    timeout = data.get("timeout_seconds", 300)
    if type(timeout) is not int or timeout < 1 or timeout > 900:
        raise ScopeViolation("timeout_seconds must be 1..900")
    prompt = data.get("prompt", "")
    if not isinstance(prompt, str):
        raise ScopeViolation("prompt must be a string")
    test_module = data.get("test_module", "")
    sleep_seconds = data.get("sleep_seconds", 0)
    if runner == "codex" and not prompt.strip():
        raise ScopeViolation("codex runner requires a non-empty prompt")
    if runner == "unittest":
        if not isinstance(test_module, str) or not _MODULE_RE.fullmatch(test_module):
            raise ScopeViolation("unittest runner requires a safe test_module")
        if timeout < 5:
            raise ScopeViolation("unittest timeout_seconds must be >= 5")
    if runner == "sleep":
        if type(sleep_seconds) is not int or not 1 <= sleep_seconds <= 120:
            raise ScopeViolation("sleep runner requires sleep_seconds 1..120")
        if timeout <= sleep_seconds:
            raise ScopeViolation("timeout_seconds must exceed sleep_seconds")
    if runner == "codex" and not (34 <= len(prompt) <= 20000):
        raise ScopeViolation("codex prompt length must be 34..20000 characters")
    for name in ("agent_id", "role_id"):
        if not isinstance(data.get(name), str) or not data[name].strip():
            raise ScopeViolation(f"{name} must be set")
    model = data.get("model", "gpt-5.6-sol")
    if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", model):
        raise ScopeViolation("model identifier is unsafe")

    normalised = {
        "schema": SCHEMA,
        "task_id": task_id,
        "run_id": run_id,
        "node_id": node_id,
        "repo": repo,
        "source_sha": source_sha,
        "owned_paths": owned,
        "runner": runner,
        "prompt": prompt,
        "test_module": test_module if runner == "unittest" else "",
        "sleep_seconds": sleep_seconds if runner == "sleep" else 0,
        "timeout_seconds": timeout,
        "agent_id": data["agent_id"].strip(),
        "role_id": data["role_id"].strip(),
        "parent_task_id": parent_task,
        "parent_run_id": parent_run,
        "delegation_depth": depth,
        "max_delegation_depth": max_depth,
        "acceptance_criteria": acceptance,
        "result_destination": destination,
        "model": model,
        "session_id": data.get("session_id"),
        "parent_session_id": data.get("parent_session_id"),
    }
    for name in ("session_id", "parent_session_id"):
        value = normalised[name]
        if value is not None and (not isinstance(value, str) or not _ID_RE.fullmatch(value)):
            raise ScopeViolation(f"{name} must be a safe identifier or null")
    return normalised


def validate_delegation_plan(assignments: list[TaskAssignment | Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Validate a bounded batch of assignments before dispatch.

    Rejects duplicate task/run IDs, cycles, depth violations, and overlapping
    ownership for the same repo at the same node.
    """
    normalised = [validate_assignment(item) for item in assignments]
    task_ids: dict[str, str] = {}
    run_ids: set[str] = set()
    for item in normalised:
        if item["task_id"] in task_ids:
            raise DuplicateRunError(f"duplicate task_id {item['task_id']}")
        if item["run_id"] in run_ids:
            raise DuplicateRunError(f"duplicate run_id {item['run_id']}")
        task_ids[item["task_id"]] = item["run_id"]
        run_ids.add(item["run_id"])
    by_task = {item["task_id"]: item for item in normalised}
    for item in normalised:
        seen = {item["task_id"]}
        parent = item.get("parent_task_id")
        while parent:
            if parent in seen:
                raise DelegationLimitError("delegation cycle detected")
            seen.add(parent)
            parent_item = by_task.get(parent)
            parent = parent_item.get("parent_task_id") if parent_item else None
            if parent_item and parent_item["max_delegation_depth"] > item["max_delegation_depth"]:
                # A parent must not widen a child's limit.
                raise DelegationLimitError("parent max_delegation_depth exceeds child limit")
    for index, a in enumerate(normalised):
        for b in normalised[index + 1:]:
            if a["node_id"] != b["node_id"] or a["repo"] != b["repo"]:
                continue
            for pa in a["owned_paths"]:
                for pb in b["owned_paths"]:
                    pa_, pb_ = pa.rstrip("/") + "/", pb.rstrip("/") + "/"
                    if pa_.startswith(pb_) or pb_.startswith(pa_):
                        raise ScopeViolation(
                            f"ownership overlap on {a['node_id']}:{a['repo']}: {a['task_id']}:{pa} vs {b['task_id']}:{pb}"
                        )
    return normalised


@runtime_checkable
class ExecutionNodePort(Protocol):
    """Port used by workflows/controllers to operate authorized execution nodes."""

    def inspect(self, node_id: str) -> NodeSnapshot:
        ...

    def sync_source(self, node_id: str, repo_root: str, source_sha: str) -> SyncResult:
        ...

    def dispatch(self, node_id: str, assignment: TaskAssignment | Mapping[str, Any]) -> dict[str, Any]:
        ...

    def status(self, node_id: str, run_id: str) -> dict[str, Any]:
        ...

    def logs(self, node_id: str, run_id: str, max_bytes: int = 20000) -> dict[str, Any]:
        ...

    def cancel(self, node_id: str, run_id: str) -> dict[str, Any]:
        ...

    def collect(self, node_id: str, run_id: str) -> dict[str, Any]:
        ...
