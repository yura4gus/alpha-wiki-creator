"""Serializable inputs and results shared by activities and the workflow."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SAFE_NODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
_SAFE_DEST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
_MAX_DELEGATION_DEPTH = 3


class DelegationContractError(ValueError):
    """A distributed delegation field violates the bounded contract."""


def validate_delegation_specs(specs: list["TaskSpec"]) -> None:
    """Validate optional distributed/delegation fields without changing legacy specs.

    Rules (only enforced when distributed fields are populated):
    - exact source SHA (40-hex), target execution node, parent TaskID/RunID,
      AgentID, RoleID, non-empty acceptance criteria, result destination and
      owned path scope are required on delegated tasks;
    - delegation depth is bounded to 3 and cannot exceed max_delegation_depth;
    - delegation cycles, duplicate TaskIDs and overlapping ownership on the
      same repo are rejected by the caller's existing batch validation.
    """
    by_task: dict[str, TaskSpec] = {}
    for spec in specs:
        distributed = bool(
            spec.source_sha is not None
            or spec.execution_node not in (None, "", "local")
            or spec.parent_task_id
            or spec.parent_run_id
            or spec.delegation_depth
        )
        if spec.source_sha is not None:
            if not isinstance(spec.source_sha, str) or not _SHA40_RE.fullmatch(spec.source_sha):
                raise DelegationContractError(f"{spec.task_id}: source_sha must be 40-hex")
        if not isinstance(spec.execution_node, str) or not _SAFE_NODE_RE.fullmatch(spec.execution_node):
            raise DelegationContractError(f"{spec.task_id}: invalid execution_node")
        if type(spec.delegation_depth) is not int or type(spec.max_delegation_depth) is not int:
            raise DelegationContractError(f"{spec.task_id}: delegation depth must be integers")
        if spec.delegation_depth < 0 or not 0 <= spec.max_delegation_depth <= _MAX_DELEGATION_DEPTH:
            raise DelegationContractError(f"{spec.task_id}: delegation depth out of bounds")
        if spec.delegation_depth > spec.max_delegation_depth:
            raise DelegationContractError(f"{spec.task_id}: delegation_depth exceeds max_delegation_depth")
        delegated = spec.delegation_depth > 0 or bool(spec.parent_task_id or spec.parent_run_id)
        if delegated:
            if spec.delegation_depth < 1:
                raise DelegationContractError(f"{spec.task_id}: delegated task needs delegation_depth >= 1")
            for name, value in (
                ("parent_task_id", spec.parent_task_id),
                ("parent_run_id", spec.parent_run_id),
                ("agent_id", spec.agent_id),
                ("role_id", spec.role_id),
            ):
                if not isinstance(value, str) or not _SAFE_ID_RE.fullmatch(value):
                    raise DelegationContractError(f"{spec.task_id}: delegated task requires valid {name}")
            if not spec.acceptance_criteria:
                raise DelegationContractError(f"{spec.task_id}: delegated task requires acceptance_criteria")
            if not isinstance(spec.result_destination, str) or not _SAFE_DEST_RE.fullmatch(
                spec.result_destination
            ) or ".." in spec.result_destination:
                raise DelegationContractError(f"{spec.task_id}: delegated task requires safe result_destination")
            if spec.source_sha is None:
                raise DelegationContractError(f"{spec.task_id}: delegated task requires exact source_sha")
            if spec.execution_node == "local":
                raise DelegationContractError(f"{spec.task_id}: delegated task requires explicit execution_node")
            if not spec.owned_paths:
                raise DelegationContractError(f"{spec.task_id}: delegated task requires owned_paths scope")
            if spec.parent_task_id == spec.task_id:
                raise DelegationContractError(f"{spec.task_id}: task cannot be its own parent")
        elif spec.parent_task_id is not None or spec.parent_run_id is not None:
            raise DelegationContractError(f"{spec.task_id}: parent references require delegation_depth >= 1")
        if distributed and spec.agent_id is not None and not _SAFE_ID_RE.fullmatch(spec.agent_id):
            raise DelegationContractError(f"{spec.task_id}: invalid agent_id")
        if distributed and spec.role_id is not None and not _SAFE_ID_RE.fullmatch(spec.role_id):
            raise DelegationContractError(f"{spec.task_id}: invalid role_id")
        by_task[spec.task_id] = spec
    for spec in specs:
        seen = {spec.task_id}
        parent = spec.parent_task_id
        while parent:
            if parent in seen:
                raise DelegationContractError(f"{spec.task_id}: delegation cycle detected")
            seen.add(parent)
            parent_spec = by_task.get(parent)
            parent = parent_spec.parent_task_id if parent_spec else None
            if parent_spec and parent_spec.max_delegation_depth > spec.max_delegation_depth:
                raise DelegationContractError(f"{spec.task_id}: parent max_delegation_depth exceeds child limit")


@dataclass
class TaskSpec:
    task_id: str
    repo: str  # git URL or path used as origin; checkpoints are pushed here
    agent_steps: list[list[str]]  # argv per step; native CLI loops stay intact
    test_command: list[str]
    owned_paths: list[str]  # repo-relative prefixes this task may change
    base_ref: str = "main"
    context_files: list[str] = field(default_factory=list)
    env_passthrough: list[str] = field(default_factory=list)  # names only, never values
    task_queue: str = "factory"
    max_step_seconds: int = 900  # per-attempt budget for one agent step
    max_attempts: int = 2  # bounded retry for agent steps
    heartbeat_timeout_seconds: int = 30  # worker lease: no heartbeat -> reschedule
    test_timeout_seconds: int = 600
    require_approval: bool = True
    approval_timeout_seconds: int = 86400
    reviewer: str = "stub"  # stub | opencode
    review_model: str = "opencode-go/deepseek-v4.1-flash"  # provider/model; paid default
    allow_free_review: bool = False  # explicit authorization for free models on private code
    pr_backend: str = "local"  # local | gh
    pr_repo: Optional[str] = None  # owner/name, required for gh
    pr_title: str = ""
    xplan: Optional[dict] = None  # {"binding": ..., "observed": ...}; dry-run only
    plugin_root: Optional[str] = None  # checkout holding tools/xplan_dry_run.py
    # Read-only evidence produced by the existing offline tools. The factory reads
    # their receipts; it never runs Harness² or OpenFlowKit itself.
    harness2_evaluation: Optional[str] = None  # path to scripts/harness2_alpha_wiki.py output
    openflowkit_report: Optional[str] = None  # path to scripts/openflowkit_pilot.py report.json
    # Canon-aware context binding inputs (AD-04/AD-05). Optional and backward
    # compatible: omitted values preserve the legacy build_context behavior.
    prompt_stage: str = "implement"  # startup/plan/implement/review/test/release/handoff/recover
    task_brief: str = ""
    project_profile: Optional[dict] = None
    # V8 model-policy selection carried to context/receipt; no routing engine
    # is executed by the factory. Shape: profile/level/task_class/escalation_reason.
    model_policy: Optional[dict] = None
    acceptance_criteria: list[str] = field(default_factory=list)
    required_tests: list[str] = field(default_factory=list)
    canon_refs: list[dict] = field(default_factory=list)
    authorization: Optional[dict] = None
    agent_id: Optional[str] = None
    role_id: Optional[str] = None
    team_id: Optional[str] = None
    run_id: Optional[str] = None
    session_id: Optional[str] = None
    parent_session_id: Optional[str] = None
    checkpoint_ref: Optional[str] = None
    handoff_ref: Optional[str] = None
    candidate_sha: Optional[str] = None
    # Distributed execution / bounded delegation contract (optional; local tasks
    # keep the historical defaults).
    source_sha: Optional[str] = None  # exact 40-hex Git commit pinned on the target node
    execution_node: str = "local"  # local | authorized execution-node id (e.g. imac)
    parent_task_id: Optional[str] = None
    parent_run_id: Optional[str] = None
    delegation_depth: int = 0
    max_delegation_depth: int = 2
    result_destination: Optional[str] = None


@dataclass
class Pinned:
    base_sha: str


@dataclass
class ContextResult:
    text: str
    sources: list[dict]
    binding: Optional[dict] = None
    # Compact deterministic receipt of the binding (sources stay in `sources`).
    # Optional/defaulted so pre-V6 serialized activity results remain compatible.
    binding_receipt: Optional[dict] = None


@dataclass
class StepResult:
    index: int
    sha: str
    changed: bool
    reused: bool
    exit_code: int
    log_tail: str
    seconds: float
    usage: dict = field(default_factory=dict)


@dataclass
class TestResult:
    passed: bool
    exit_code: int
    log_tail: str
    seconds: float


@dataclass
class ReviewRequest:
    base_sha: str
    head_sha: str
    context_text: str
    tests_passed: bool
    tests_tail: str


@dataclass
class ReviewResult:
    verdict: str  # APPROVE | CHANGES | BLOCKED
    findings: str
    reviewer: str
    head_sha: str
    diff_sha256: str = ""
    prompt_sha256: str = ""
    telemetry: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.verdict not in {"APPROVE", "CHANGES", "BLOCKED"}:
            raise ValueError(f"invalid review verdict {self.verdict!r}")


@dataclass
class EvidenceResult:
    status: str  # PASS | DRIFT | UNKNOWN | MISSING | INVALID
    refs: list[str]
    sources: list[dict]
    note: str = ""


@dataclass
class Decision:
    verdict: str  # approve | reject
    by: str
    note: str = ""


@dataclass
class PRRequest:
    head_sha: str
    review_summary: str


@dataclass
class TaskResult:
    status: str
    base_sha: str = ""
    head_sha: str = ""
    pr: Optional[dict] = None
    review: Optional[dict] = None
    receipt_path: str = ""
    receipt_digest: str = ""
    error: str = ""
    # Compact canon-aware context binding receipt, when the task supplied the
    # optional AD-04/05 context inputs. Appended with a default to keep old
    # serialized TaskResult values readable.
    context_binding: Optional[dict] = None
