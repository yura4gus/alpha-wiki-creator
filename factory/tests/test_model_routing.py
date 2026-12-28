"""Actual OpenCode model routing and TaskSpec.model_policy enforcement."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_factory import model_routing, receipts
from agent_factory.client import start_task, validate_batch
from agent_factory.models import TaskSpec

ROOT = Path(__file__).resolve().parents[1]


def spec(**overrides) -> TaskSpec:
    base = dict(
        task_id="route-1",
        repo="/tmp/origin.git",
        agent_steps=[["opencode", "run", "--auto", "fix it"]],
        test_command=["true"],
        owned_paths=["src/a"],
        plugin_root=str(ROOT),
    )
    base.update(overrides)
    return TaskSpec(**base)


def test_legacy_task_without_policy_is_not_routed() -> None:
    legacy = spec()
    assert model_routing.validate_model_policy(legacy)["status"] == "NOT_RUN"
    validate_batch([legacy])


def test_execution_policy_injects_concrete_opencode_model_and_records_unqualified() -> None:
    policy = {"task_class": "bug-fix", "profile": "execution", "level": "L1",
              "policy_status": "TARGET_POLICY_UNQUALIFIED"}
    result = model_routing.resolve_model_routing(spec(model_policy=policy))
    assert result["status"] == "ROUTED"
    assert result["selected_model"] == "opencode-go/deepseek-v4.1-flash"
    assert result["candidate_qualification"] == "TARGET_UNQUALIFIED"
    assert result["qualification_claimed"] is False
    assert result["escalated"] is False and result["escalation_reason"] is None
    step = result["routed_agent_steps"][0]
    assert step[:4] == ["opencode", "run", "-m", "opencode-go/deepseek-v4.1-flash"]
    assert result["enforcement"]["models_injected"] == 1
    assert result["enforcement"]["opencode_steps"] == 1
    assert len(result["policy_ref"]["sha256"]) == 64
    assert len(result["registry_ref"]["sha256"]) == 64
    summary = model_routing.receipt_summary(result)
    assert "routed_agent_steps" not in summary and "routed_review_model" not in summary
    assert summary["selected_model"] == "opencode-go/deepseek-v4.1-flash"

    matching = spec(model_policy=policy, agent_steps=[[
        "opencode", "run", "--auto", "-m", "opencode-go/deepseek-v4.1-flash", "fix it",
    ]])
    result2 = model_routing.resolve_model_routing(matching)
    assert result2["enforcement"]["models_verified"] == 1
    assert result2["enforcement"]["models_injected"] == 0


def test_policy_rejects_caller_model_bypass_and_invalid_shape() -> None:
    policy = {"task_class": "bug-fix", "profile": "execution", "level": "L1"}
    wrong = spec(model_policy=policy, agent_steps=[[
        "opencode", "run", "--auto", "-m", "opencode-go/expensive-other", "fix it",
    ]])
    with pytest.raises(model_routing.RoutingError, match="MODEL_POLICY_MISMATCH"):
        model_routing.resolve_model_routing(wrong)
    with pytest.raises(ValueError, match="MODEL_POLICY_MISMATCH"):
        validate_batch([wrong])
    with pytest.raises(model_routing.RoutingError, match="task_class is required"):
        model_routing.resolve_model_routing(spec(model_policy={"profile": "execution"}))
    with pytest.raises(model_routing.RoutingError, match="unknown model_policy field"):
        model_routing.resolve_model_routing(spec(model_policy={
            "task_class": "bug-fix", "profile": "execution", "model": "opencode-go/other",
        }))
    with pytest.raises(model_routing.RoutingError, match="task_class .* not in"):
        model_routing.resolve_model_routing(spec(model_policy={
            "task_class": "not-in-routing-table", "profile": "execution", "level": "L1",
        }))


def test_escalation_requires_reason_and_records_it_in_receipt_summary() -> None:
    base = {"task_class": "bug-fix", "profile": "specialist", "level": "L2"}
    with pytest.raises(model_routing.RoutingError, match="ESCALATION_REASON_REQUIRED"):
        model_routing.resolve_model_routing(spec(model_policy=base))
    with pytest.raises(ValueError, match="ESCALATION_REASON_REQUIRED"):
        validate_batch([spec(model_policy=base)])
    escalated = spec(model_policy={
        **base,
        "escalation_reason": "repeated-defect",
        "policy_status": "TARGET_POLICY_UNQUALIFIED",
    })
    result = model_routing.resolve_model_routing(escalated)
    assert result["status"] == "ESCALATED" and result["escalated"] is True
    assert result["base_level"] == "L1" and result["effective_level"] == "L2"
    assert result["base_profile"] == "execution" and result["effective_profile"] == "specialist"
    assert result["escalation_reason"] == "repeated-defect"
    assert result["selected_model"] == "opencode-go/deepseek-v4.1-flash"
    assert result["capability_profile"] == "balanced-reasoning"
    validate_batch([escalated])


def test_level_below_baseline_profile_level_and_unroutable_candidates_fail_closed() -> None:
    with pytest.raises(model_routing.RoutingError, match="below task baseline"):
        model_routing.resolve_model_routing(spec(model_policy={
            "task_class": "architecture-design", "profile": "orchestration", "level": "L2",
        }))
    with pytest.raises(model_routing.RoutingError, match="requires level"):
        model_routing.resolve_model_routing(spec(model_policy={
            "task_class": "bug-fix", "profile": "execution", "level": "L2",
        }))
    # L3 orchestrator and long-context knowledge have only placeholder candidates in
    # the generated registry; routing must fail closed until a concrete candidate exists.
    with pytest.raises(model_routing.RoutingError, match="NO_ROUTABLE_MODEL"):
        model_routing.resolve_model_routing(spec(model_policy={
            "task_class": "architecture-design",
            "profile": "orchestration",
            "level": "L3",
            "escalation_reason": "architectural-uncertainty",
        }))
    with pytest.raises(model_routing.RoutingError, match="NO_ROUTABLE_MODEL"):
        model_routing.resolve_model_routing(spec(model_policy={
            "task_class": "large-repository-analysis",
            "profile": "knowledge",
            "level": "L2",
        }))
    with pytest.raises(model_routing.RoutingError, match="OpenCode step has no 'run'"):
        model_routing.resolve_model_routing(spec(
            model_policy={"task_class": "bug-fix", "profile": "execution", "level": "L1"},
            agent_steps=[["opencode", "--version"]],
        ))


@pytest.mark.asyncio(loop_scope="module")
async def test_workflow_records_routing_receipt_without_prompt_argv(env, origin, dirs, queue) -> None:
    from conftest import agent, make_spec, worker

    _work, state = dirs
    policy = {"task_class": "bug-fix", "profile": "execution", "level": "L1",
              "policy_status": "TARGET_POLICY_UNQUALIFIED"}
    task = make_spec(origin, queue, "routed-wf", "src/a",
                     [agent("write", "src/a/one.txt", "1")],
                     model_policy=policy, plugin_root=str(ROOT))
    async with worker(env, queue):
        result = await (await start_task(env.client, task)).result()
    assert result.status == "PR_OPEN"
    doc = json.loads(receipts.receipt_path(state, "task-routed-wf").read_text())
    assert receipts.validate(doc) == []
    entry = doc["entries"]["model_routing"]
    assert entry["status"] == "ROUTED"
    assert entry["selected_model"] == "opencode-go/deepseek-v4.1-flash"
    assert entry["candidate_qualification"] == "TARGET_UNQUALIFIED"
    assert entry["escalation_reason"] is None
    assert "routed_agent_steps" not in entry
