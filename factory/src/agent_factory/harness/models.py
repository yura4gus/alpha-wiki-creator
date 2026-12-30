"""Wire models for the harness surface.

The harness speaks pydantic models; the TaskWorkflow speaks dataclasses. These models are
the adapter: `FactoryTaskSpec` carries exactly the fields of `agent_factory.models.TaskSpec`
(so `TaskSpec(**spec.model_dump())` is the only conversion), and `TaskStatus` is a
projection of the durable receipt plus the live Temporal state.

Deliberately no `from __future__ import annotations`: these models cross the pydantic data
converter, and postponing annotations would leave their types unresolved until
`model_rebuild()`, which the harness/plugin paths never call.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field


class FactoryTaskSpec(BaseModel):
    """One factory task, field-for-field equal to `agent_factory.models.TaskSpec`.

    Defaults are copied from TaskSpec; `test_harness_units.py` asserts the two
    definitions stay in sync.
    """

    task_id: str = Field(description="Task identity; the workflow id is `task-<task_id>`.")
    repo: str = Field(description="Git URL or path used as origin; checkpoints are pushed here.")
    # argv per step; the native CLI loops stay intact.
    agent_steps: list[list[str]]
    test_command: list[str]
    owned_paths: list[str] = Field(description="Repo-relative prefixes this task may change.")
    base_ref: str = "main"
    context_files: list[str] = Field(default_factory=list)
    # Variable *names* only; values stay in the worker environment.
    env_passthrough: list[str] = Field(default_factory=list)
    task_queue: str = "factory"
    max_step_seconds: int = 900
    max_attempts: int = 2
    heartbeat_timeout_seconds: int = 30
    test_timeout_seconds: int = 600
    require_approval: bool = True
    approval_timeout_seconds: int = 86400
    reviewer: str = "stub"
    review_model: str = "opencode-go/deepseek-v4.1-flash"
    allow_free_review: bool = False
    pr_backend: str = "local"
    pr_repo: str | None = None
    pr_title: str = ""
    xplan: dict[str, Any] | None = None
    plugin_root: str | None = None
    harness2_evaluation: str | None = None
    openflowkit_report: str | None = None
    # Canon-aware context binding inputs (AD-04/AD-05). Mirrors the optional
    # fields of agent_factory.models.TaskSpec and preserves the legacy
    # behavior when omitted.
    prompt_stage: str = "implement"
    task_brief: str = ""
    project_profile: dict[str, Any] | None = None
    model_policy: dict[str, Any] | None = None
    acceptance_criteria: list[str] = Field(default_factory=list)
    required_tests: list[str] = Field(default_factory=list)
    canon_refs: list[dict[str, Any]] = Field(default_factory=list)
    authorization: dict[str, Any] | None = None
    agent_id: str | None = None
    role_id: str | None = None
    team_id: str | None = None
    run_id: str | None = None
    session_id: str | None = None
    parent_session_id: str | None = None
    checkpoint_ref: str | None = None
    handoff_ref: str | None = None
    candidate_sha: str | None = None
    source_sha: str | None = None
    execution_node: str = "local"
    parent_task_id: str | None = None
    parent_run_id: str | None = None
    delegation_depth: int = 0
    max_delegation_depth: int = 2
    result_destination: str | None = None
    reviewer_role_id: str | None = None


class SubmitTask(BaseModel):
    """Ask the coordinator to start one `TaskWorkflow` (`task-<task_id>`)."""

    spec: FactoryTaskSpec


class TaskStatusQuery(BaseModel):
    """Ask the coordinator for one task's live state and durable receipt."""

    task_id: str = Field(description="Task identity; the workflow id is `task-<task_id>`.")


class TaskApproval(BaseModel):
    """Forward a human decision to `TaskWorkflow.decide`, the durable approval authority."""

    task_id: str
    verdict: Literal["approve", "reject"]
    by: str = Field(description="Identified approver, recorded in the receipt.")
    note: str = ""
    candidate_sha: str = Field(
        default="",
        description="Exact 40-hex candidate SHA the caller reviewed (recommended explicit "
                    "input). When empty, approve_task falls back to querying the workflow's "
                    "current approval_context/receipt candidate SHA.")
    role_id: str = Field(default="", description="Approver role id from agents/roles.json.")
    agent_id: str = Field(default="", description="Approver AgentID, when applicable.")
    session_id: str = Field(default="", description="Approver session id, when applicable.")
    run_id: str = Field(default="", description="Approver run id, when applicable.")


class TaskCancellation(BaseModel):
    """Cancel a running factory task through the workflow's own cancellation path."""

    task_id: str


class TaskStatus(BaseModel):
    """One task's Temporal state plus the durable receipt fields the factory records.

    `error` is set when the operation failed or the task is unknown; an empty `error`
    with a state means the read succeeded. Nothing here is fabricated: absent receipt
    fields stay empty strings.
    """

    task_id: str
    workflow_id: str
    state: str = Field(
        default="", description="`TaskWorkflow.state` (PENDING..PR_OPEN), or the receipt's status.")
    temporal_status: str = Field(
        default="", description="Temporal execution status (RUNNING, COMPLETED, CANCELED, ...).")
    receipt_status: str = ""
    receipt_digest: str = ""
    head_sha: str = Field(default="", description="Last checkpoint SHA, else the pinned base SHA.")
    review_verdict: str = ""
    reviewer: str = ""
    approval: str = Field(
        default="", description="Recorded decision as `<verdict> by <approver> (<note>)`.")
    evidence_status: str = ""
    xplan_decision: str = ""
    error: str = ""
    metrics: dict[str, dict[str, Any]] = Field(default_factory=dict)
    entries: list[str] = Field(
        default_factory=list, description="Receipt entry keys in recorded order.")


class SubmitBatch(BaseModel):
    """Ask the coordinator to start one frozen batch manifest (`batch-<job_id>`).

    Only the manifest path crosses the wire. The coordinator reads and verifies
    `manifest_hash`, `script_sha`, paths, env and args itself; it never executes
    values supplied by a console message.
    """

    manifest_path: str = Field(
        description="Absolute path to the frozen batch JSON manifest on the worker host.")


class BatchStatusQuery(BaseModel):
    """Ask the coordinator for one batch job's live state and durable receipt."""

    job_id: str = Field(description="Batch job identity; the workflow id is `batch-<job_id>`.")


class BatchCancellation(BaseModel):
    """Cancel a batch job through its own workflow cancellation path."""

    job_id: str


class BatchUnitStatus(BaseModel):
    """One receipt-projected unit: completed or reused from a verified checkpoint."""

    unit_id: str
    status: str = ""
    outputs: dict[str, str] = Field(default_factory=dict)
    checkpoint: str = ""
    checkpoint_reason: str = ""


class BatchStatus(BaseModel):
    """One batch job's Temporal state plus the durable batch receipt.

    `error` is set when the operation failed or the job is unknown. Absent receipt
    data stays empty; no unit, DQ result or digest is invented.
    """

    job_id: str
    workflow_id: str
    state: str = Field(
        default="", description="`BatchWorkflow.state`, or the receipt's terminal status.")
    temporal_status: str = Field(default="", description="Temporal execution status.")
    receipt_status: str = ""
    receipt_digest: str = ""
    manifest_hash: str = ""
    script_sha: str = ""
    units: list[BatchUnitStatus] = Field(default_factory=list)
    dq_status: str = Field(
        default="", description="SKIPPED / PASS / FAIL / MISSING / INVALID / ERROR.")
    error: str = ""
    metrics: dict[str, dict[str, Any]] = Field(default_factory=dict)
    entries: list[str] = Field(default_factory=list)
