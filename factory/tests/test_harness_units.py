"""Offline checks for the native Temporal Agent Harness integration.

No Temporal server, no model: these cover the wire models, the schema/registry pair,
the four tool registrations and the coordinator contract. The end-to-end proof is in
`test_harness_integration.py`. Gated by the optional `harness` extra only.
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
import json
from pathlib import Path

import pytest

pytest.importorskip("temporal_agent_kit")

from pydantic import ValidationError
from temporal_agent_kit.agent_protocol import MidTurn
from temporal_agent_kit.agent_schema import agent_schema
from temporal_agent_kit.agent_workflow import (
    agent_handlers,
    agent_init_data,
    tool_activity,
)
from temporal_agent_kit.utils.task_queue import task_queue_name
from temporal_agent_kit.web.registry import load_agent_registry
from temporalio import workflow

from agent_factory.harness import (
    ALL_TOOLS,
    BatchCancellation,
    BatchStatus,
    BatchStatusQuery,
    FactoryCoordinatorAgent,
    FactoryTaskSpec,
    SubmitBatch,
    SubmitTask,
    TaskApproval,
    TaskCancellation,
    TaskStatus,
    TaskStatusQuery,
    approve_task,
    cancel_batch,
    cancel_task,
    get_batch_status,
    get_status,
    submit_batch,
    submit_task,
)
from agent_factory.harness import tools as harness_tools
from agent_factory.models import TaskSpec

FACTORY = Path(__file__).resolve().parents[1]
HARNESS = FACTORY / "harness"
SOURCE = FACTORY / "src" / "agent_factory" / "harness"

MINIMAL = {
    "task_id": "unit-1",
    "repo": "/tmp/origin.git",
    "agent_steps": [["true"]],
    "test_command": ["true"],
    "owned_paths": ["src/a"],
}


def test_factory_task_spec_mirrors_task_spec():
    """One conversion only: TaskSpec(**spec.model_dump())."""
    assert set(FactoryTaskSpec.model_fields) == {f.name for f in dataclasses.fields(TaskSpec)}
    assert FactoryTaskSpec(**MINIMAL).model_dump() == dataclasses.asdict(TaskSpec(**MINIMAL))
    # A non-default value for every field must survive the same conversion.
    full = FactoryTaskSpec(
        **MINIMAL,
        base_ref="release",
        context_files=["docs/architecture.md"],
        env_passthrough=["PATH", "HOME"],
        task_queue="factory-2",
        max_step_seconds=42,
        max_attempts=3,
        heartbeat_timeout_seconds=7,
        test_timeout_seconds=99,
        require_approval=False,
        approval_timeout_seconds=60,
        reviewer="opencode",
        review_model="opencode-go/deepseek-v4.1-flash",
        allow_free_review=True,
        pr_backend="local",
        pr_repo="owner/name",
        pr_title="title",
        xplan={"binding": {"run_id": "r"}, "observed": {"id": 1}},
        plugin_root="/plugin",
        harness2_evaluation="/tmp/h2.json",
        openflowkit_report="/tmp/ofk.json",
        reviewer_role_id="independent-reviewer",
    )
    assert dataclasses.asdict(TaskSpec(**full.model_dump())) == full.model_dump()


def test_messages_roundtrip_through_json():
    submit = SubmitTask(spec=FactoryTaskSpec(**MINIMAL))
    assert SubmitTask.model_validate(submit.model_dump(mode="json")) == submit
    assert TaskStatusQuery(task_id="unit-1").model_dump() == {"task_id": "unit-1"}
    assert TaskCancellation(task_id="unit-1").task_id == "unit-1"

    approval = TaskApproval(task_id="unit-1", verdict="approve", by="owner", note="ship it")
    assert TaskApproval.model_validate_json(approval.model_dump_json()) == approval
    with pytest.raises(ValidationError):
        TaskApproval(task_id="unit-1", verdict="maybe", by="owner")

    status = TaskStatus(
        task_id="unit-1", workflow_id="task-unit-1", state="AWAITING_APPROVAL",
        temporal_status="RUNNING", receipt_status="RUNNING", receipt_digest="d" * 64,
        head_sha="a" * 40, review_verdict="APPROVE", reviewer="stub-rule-based",
        approval="approve by owner", evidence_status="MISSING", xplan_decision="SKIPPED",
        metrics={"step-0": {"seconds": 0.5}}, entries=["pinned", "review"])
    assert TaskStatus.model_validate_json(status.model_dump_json()) == status
    assert set(TaskStatus.model_fields) == {
        "task_id", "workflow_id", "state", "temporal_status", "receipt_status",
        "receipt_digest", "head_sha", "review_verdict", "reviewer", "approval",
        "evidence_status", "xplan_decision", "error", "metrics", "entries"}
    # Absent receipt data is empty, never invented.
    blank = TaskStatus(task_id="unit-1", workflow_id="task-unit-1")
    assert blank.error == "" and blank.state == "" and blank.metrics == {} and blank.entries == []


def test_registry_and_schema_are_present_and_consistent():
    registry_path = HARNESS / "agents.toml"
    schema_path = HARNESS / "FactoryCoordinatorAgent.schema.json"
    assert registry_path.is_file() and schema_path.is_file()

    registry = load_agent_registry(registry_path)  # validates the TOML and the schema path
    [agent] = registry.agents
    assert agent.key == "factory-coordinator"
    assert agent.workflow_type == "FactoryCoordinatorAgent"
    assert agent.task_queue == task_queue_name("factory-coordinator")
    assert agent.start is not None and agent.start.init_data is None  # only AgentConfig

    document = json.loads(schema_path.read_text())
    expected = agent_schema(FactoryCoordinatorAgent)
    # Committed schema is regenerated with temporal-agent-kit; full strict equality.
    assert document == expected
    assert document["agent"] == "FactoryCoordinatorAgent"
    assert sorted(document["handlers"]) == ["approve_task", "cancel_batch", "cancel_task",
                                           "get_batch_status", "get_status", "submit_batch",
                                           "submit_task"]
    assert document["init_data"] is None
    assert set(document["$defs"]["TaskStatus"]["properties"]) == set(TaskStatus.model_fields)
    assert set(document["$defs"]["BatchStatus"]["properties"]) == set(BatchStatus.model_fields)
    assert set(document["$defs"]["FactoryTaskSpec"]["properties"]) == set(
        FactoryTaskSpec.model_fields)


def test_batch_messages_roundtrip_and_do_not_carry_execution_fields():
    submit = SubmitBatch(manifest_path="/tmp/job.json")
    assert SubmitBatch.model_validate_json(submit.model_dump_json()) == submit
    status = BatchStatus(
        job_id="j1", workflow_id="batch-j1", state="BATCH_SUCCESS",
        temporal_status="COMPLETED", receipt_status="BATCH_SUCCESS", receipt_digest="d" * 64,
        manifest_hash="a" * 64, script_sha="b" * 64,
        units=[{"unit_id": "u1", "status": "REUSED", "outputs": {"out/u1.json": "c" * 64},
                "checkpoint": "/state/checkpoints/j1/u1.json"}],
        dq_status="PASS", entries=["manifest", "unit-u1", "dq"],
        metrics={"unit-u1": {"reused": True}})
    assert BatchStatus.model_validate_json(status.model_dump_json()) == status
    assert BatchStatusQuery(job_id="j1").job_id == "j1"
    assert BatchCancellation(job_id="j1").job_id == "j1"
    # The console only sends a manifest path; it cannot inject argv/env/limits.
    assert set(SubmitBatch.model_fields) == {"manifest_path"}


def test_seven_tools_are_registered_activity_tools():
    tools = [submit_task, get_status, approve_task, cancel_task, submit_batch,
             get_batch_status, cancel_batch]
    assert ALL_TOOLS == tools
    assert [tool.__name__ for tool in tools] == ["submit_task", "get_status", "approve_task",
                                                 "cancel_task", "submit_batch",
                                                 "get_batch_status", "cancel_batch"]
    names = set()
    for tool in tools:
        assert getattr(tool, "__agent_activity_tool__", False) is True
        activity = tool_activity(tool)  # raises if the decorator was forgotten
        name = activity.__temporal_activity_definition.name
        assert name == tool.__name__  # the Console event and activity share one name
        names.add(name)
    assert len(names) == 7
    # The tool inputs are the accepted messages, so the two contracts cannot drift.
    # Read them off the registered activity: the dispatcher's annotations stay stringized
    # (its __module__ is rewritten, its __globals__ are the harness's), while the activity
    # body carries the resolved hints.
    for tool, model in [(submit_task, SubmitTask), (get_status, TaskStatusQuery),
                        (approve_task, TaskApproval), (cancel_task, TaskCancellation),
                        (submit_batch, SubmitBatch), (get_batch_status, BatchStatusQuery),
                        (cancel_batch, BatchCancellation)]:
        hints = tool_activity(tool).__annotations__
        assert hints["request"] is model
        assert hints["return"] is (BatchStatus if tool in {submit_batch, get_batch_status,
                                                           cancel_batch} else TaskStatus)


def test_coordinator_exposes_seven_enqueue_handlers():
    definition = workflow._Definition.from_class(FactoryCoordinatorAgent)
    assert definition.name == "FactoryCoordinatorAgent"
    assert agent_init_data(FactoryCoordinatorAgent) is None

    handlers = agent_handlers(FactoryCoordinatorAgent)
    assert sorted(handlers) == ["approve_task", "cancel_batch", "cancel_task",
                                "get_batch_status", "get_status", "submit_batch",
                                "submit_task"]
    expected = {"submit_task": SubmitTask, "get_status": TaskStatusQuery,
                "approve_task": TaskApproval, "cancel_task": TaskCancellation,
                "submit_batch": SubmitBatch, "get_batch_status": BatchStatusQuery,
                "cancel_batch": BatchCancellation}
    for name, handler in handlers.items():
        assert handler.input_type is expected[name]
        assert handler.output_type is (BatchStatus if name in {
            "submit_batch", "get_batch_status", "cancel_batch"} else TaskStatus)
        assert handler.mid_turn is MidTurn.ENQUEUE
        assert handler.model_callable is False  # an operator surface, not a subagent tool
        assert handler.description.strip()


def test_harness_modules_import_no_model_provider():
    """The coordinator must never become a second model call path."""
    denylisted = {"openai", "anthropic", "google", "litellm", "agents", "strands", "cohere"}
    for path in [SOURCE / "models.py", SOURCE / "tools.py", SOURCE / "coordinator.py",
                 SOURCE / "worker.py"]:
        tree = ast.parse(path.read_text(), filename=str(path))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                imported.add(node.module.split(".")[0])
        assert imported.isdisjoint(denylisted), (path.name, imported & denylisted)


def _approve_task_body():
    fn = tool_activity(approve_task)
    for cell in (fn.__closure__ or ()):
        value = cell.cell_contents
        if (inspect.iscoroutinefunction(value)
                and getattr(value, "__name__", "") == "approve_task"):
            return value
    raise AssertionError("approve_task underlying activity body not found")


def test_task_approval_optional_sod_fields_default_and_roundtrip():
    legacy = TaskApproval(task_id="unit-1", verdict="approve", by="owner")
    assert legacy.candidate_sha == "" and legacy.role_id == ""
    assert legacy.agent_id == "" and legacy.session_id == "" and legacy.run_id == ""
    full = TaskApproval(
        task_id="unit-1", verdict="approve", by="approver-human",
        note="reviewed exact sha", candidate_sha="a" * 40,
        role_id="independent-reviewer", agent_id="approver-agent",
        session_id="ses-approver", run_id="run-approver")
    assert TaskApproval.model_validate_json(full.model_dump_json()) == full


@pytest.mark.asyncio
async def test_approve_task_forwards_explicit_sod_fields_without_requery(monkeypatch):
    body = _approve_task_body()
    calls: dict = {}

    async def fake_client():
        return object()

    async def forbidden_requery(_client, _task_id):
        raise AssertionError("must not re-query candidate_sha when caller supplied one")

    async def fake_decide(_client, task_id, verdict, by, note="", **kwargs):
        calls["decide"] = (task_id, verdict, by, note, kwargs)
        return "approve recorded"

    async def fake_recorded(_task_id):
        return None

    async def fake_status(_client, task_id, error=""):
        return TaskStatus(task_id=task_id, workflow_id=f"task-{task_id}", error=error)

    monkeypatch.setattr(harness_tools, "_temporal_client", fake_client)
    monkeypatch.setattr(harness_tools, "_reviewed_candidate", forbidden_requery)
    monkeypatch.setattr(harness_tools, "decide", fake_decide)
    monkeypatch.setattr(harness_tools, "_approval_recorded", fake_recorded)
    monkeypatch.setattr(harness_tools, "_status", fake_status)

    request = TaskApproval(
        task_id="unit-1", verdict="approve", by="approver-human", note="ok",
        candidate_sha="b" * 40, role_id="independent-reviewer",
        agent_id="approver-agent", session_id="ses-approver", run_id="run-approver")
    status = await body(request)
    assert status.error == ""
    task_id, verdict, by, note, kwargs = calls["decide"]
    assert (task_id, verdict, by, note) == ("unit-1", "approve", "approver-human", "ok")
    assert kwargs == {
        "candidate_sha": "b" * 40, "role_id": "independent-reviewer",
        "agent_id": "approver-agent", "session_id": "ses-approver",
        "run_id": "run-approver"}


@pytest.mark.asyncio
async def test_approve_task_falls_back_to_reviewed_candidate_only_when_empty(monkeypatch):
    body = _approve_task_body()
    seen: dict = {}

    async def fake_client():
        return object()

    async def fake_reviewed(_client, task_id):
        seen["queried"] = task_id
        return "c" * 40

    async def fake_decide(_client, task_id, verdict, by, note="", **kwargs):
        seen["kwargs"] = kwargs
        return "approve recorded"

    async def fake_recorded(_task_id):
        return None

    async def fake_status(_client, task_id, error=""):
        return TaskStatus(task_id=task_id, workflow_id=f"task-{task_id}", error=error)

    monkeypatch.setattr(harness_tools, "_temporal_client", fake_client)
    monkeypatch.setattr(harness_tools, "_reviewed_candidate", fake_reviewed)
    monkeypatch.setattr(harness_tools, "decide", fake_decide)
    monkeypatch.setattr(harness_tools, "_approval_recorded", fake_recorded)
    monkeypatch.setattr(harness_tools, "_status", fake_status)

    status = await body(TaskApproval(task_id="unit-2", verdict="approve", by="owner"))
    assert status.error == "" and seen["queried"] == "unit-2"
    assert seen["kwargs"]["candidate_sha"] == "c" * 40

    from temporalio.client import WorkflowUpdateFailedError
    from temporalio.exceptions import ApplicationError

    async def failing_decide(*_args, **_kwargs):
        raise WorkflowUpdateFailedError(
            ApplicationError("self-approval: approver is the implementation author"))

    monkeypatch.setattr(harness_tools, "decide", failing_decide)
    rejected = await body(TaskApproval(
        task_id="unit-2", verdict="approve", by="owner", candidate_sha="c" * 40))
    assert rejected.error != "" and "WorkflowUpdateFailedError" in rejected.error
