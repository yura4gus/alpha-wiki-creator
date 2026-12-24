"""Serializable inputs and results shared by activities and the workflow."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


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
