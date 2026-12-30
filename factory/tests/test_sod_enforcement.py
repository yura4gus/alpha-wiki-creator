"""Runtime separation-of-duties enforcement in TaskWorkflow review/approval."""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path

import pytest
from temporalio.client import WorkflowUpdateFailedError
from temporalio.converter import DataConverter
from temporalio.worker import Replayer

from agent_factory import receipts, reviewer
from agent_factory.client import decide, start_task
from agent_factory.models import (
    Decision,
    ReviewResult,
    TaskSpec,
    is_adapter_actor,
    is_valid_sha40,
    load_role_policy,
    normalize_actor,
    validate_role_assignment,
)
from agent_factory.workflows import TaskWorkflow
from conftest import PLUGIN_ROOT, agent, make_spec, sh, worker


SHA_A = "a" * 40
SHA_B = "b" * 40


def receipt(state, task_id: str) -> dict:
    return json.loads(receipts.receipt_path(state, f"task-{task_id}").read_text())


async def wait_awaiting(handle, attempts: int = 120) -> dict:
    for _ in range(attempts):
        if await handle.query(TaskWorkflow.state) == "AWAITING_APPROVAL":
            context = await handle.query(TaskWorkflow.approval_context)
            assert context["state"] == "AWAITING_APPROVAL"
            return context
        await asyncio.sleep(0.2)
    raise AssertionError("workflow never reached AWAITING_APPROVAL")


def fake_review(monkeypatch, *, label: str = "independent-checker",
                head_sha: str | None = None) -> None:
    def stub(owned_paths, diff, tests_passed, actual_head_sha):
        return {
            "verdict": "APPROVE",
            "findings": "rule-based: non-empty diff, tests passed",
            "reviewer": label,
            "head_sha": actual_head_sha if head_sha is None else head_sha,
            "diff_sha256": "d" * 64,
            "prompt_sha256": "",
        }
    monkeypatch.setattr(reviewer, "stub_review", stub)


def test_role_policy_contract_helpers() -> None:
    policy = load_role_policy()
    assert policy["available"] is True
    assert len(policy["roles"]) >= 30
    expected_sha = hashlib.sha256(
        (Path(PLUGIN_ROOT) / "agents" / "roles.json").read_bytes()).hexdigest()
    assert policy["roles_sha256"] == expected_sha
    assert len(policy["model_registry_sha256"]) == 64

    ok, reason, role = validate_role_assignment(
        policy, "backend-engineer", "source_write", require_independent=False)
    assert ok, reason and role
    ok, reason, _ = validate_role_assignment(
        policy, "knowledge-engineer", "source_write", require_independent=False)
    assert not ok and "source_write" in reason
    ok, reason, _ = validate_role_assignment(
        policy, "independent-reviewer", "review", require_independent=True)
    assert ok, reason
    ok, reason, _ = validate_role_assignment(
        policy, "backend-engineer", "review", require_independent=True)
    assert not ok and "review" in reason
    ok, reason, _ = validate_role_assignment(
        policy, "merge-owner", "review", require_independent=True)
    assert not ok and "independent_from_author" in reason
    ok, reason, _ = validate_role_assignment(
        policy, "owner", "review", require_independent=True)
    assert not ok and "unmapped" in reason


def test_decision_legacy_payload_defaults_and_actor_helpers() -> None:
    converter = DataConverter.default.payload_converter
    legacy = converter.from_payload(
        converter.to_payload({"verdict": "approve", "by": "owner", "note": "legacy"}),
        Decision)
    assert legacy.candidate_sha == "" and legacy.role_id == ""
    assert legacy.agent_id == "" and legacy.session_id == "" and legacy.run_id == ""
    assert is_valid_sha40(SHA_A)
    assert not is_valid_sha40("abc") and not is_valid_sha40("A" * 40)
    assert normalize_actor("  Owner ") == "owner"
    assert is_adapter_actor("stub-rule-based")
    assert is_adapter_actor("opencode:opencode-go/deepseek-v4.1-flash")
    assert not is_adapter_actor("independent-reviewer")


def test_review_and_approval_validation_pure_controls() -> None:
    policy = load_role_policy()
    spec = TaskSpec(task_id="t", repo="r", agent_steps=[], test_command=[], owned_paths=[],
                    agent_id="impl-agent", role_id="backend-engineer", candidate_sha=SHA_A)
    wf = TaskWorkflow()
    wf._sod_enforced = True
    wf._role_policy = policy
    wf._v8_role_mode = True
    wf._author_identities = {"agent_id": "impl-agent", "role_id": "backend-engineer"}
    verdict = ReviewResult("APPROVE", "ok", "independent-checker", SHA_A, "d" * 64)

    assert wf._review_problem(spec, verdict, SHA_A) == ""
    assert "CANDIDATE_SHA_MISMATCH" in wf._review_problem(spec, verdict, SHA_B)
    bad_spec = TaskSpec(**{**spec.__dict__, "candidate_sha": SHA_B})
    assert "CANDIDATE_SHA_MISMATCH" in wf._review_problem(bad_spec, verdict, SHA_A)
    invalid_spec = TaskSpec(**{**spec.__dict__, "candidate_sha": "not-a-sha"})
    assert "40-hex" in wf._review_problem(invalid_spec, verdict, SHA_A)
    missing_reviewer = ReviewResult("APPROVE", "ok", "", SHA_A, "d" * 64)
    assert "reviewer identity" in wf._review_problem(spec, missing_reviewer, SHA_A)
    missing_sha = ReviewResult("APPROVE", "ok", "independent-checker", "", "d" * 64)
    assert "candidate SHA" in wf._review_problem(spec, missing_sha, SHA_A)
    self_review = ReviewResult("APPROVE", "ok", "IMPL-AGENT", SHA_A, "d" * 64)
    assert "self-review" in wf._review_problem(spec, self_review, SHA_A)
    no_role = ReviewResult("APPROVE", "ok", "independent-checker", SHA_A, "d" * 64)
    no_role.actor_id = "checker-agent"
    assert "reviewer role" in wf._review_problem(spec, no_role, SHA_A)
    good_structured = ReviewResult("APPROVE", "ok", "independent-checker", SHA_A, "d" * 64)
    good_structured.actor_id = "checker-agent"
    good_structured.role_id = "independent-reviewer"
    assert wf._review_problem(spec, good_structured, SHA_A) == ""
    agent_alias = ReviewResult("APPROVE", "ok", "independent-checker", SHA_A, "d" * 64)
    agent_alias.agent_id = "checker-agent"
    agent_alias.role_id = "independent-reviewer"
    assert wf._review_problem(spec, agent_alias, SHA_A) == ""

    wf._reviewed_candidate = SHA_A
    wf._review_verdict = "APPROVE"
    good = Decision("approve", "independent-reviewer", "ok", SHA_A)
    assert wf._decision_problem(good, SHA_A) == ""
    assert "stale decision" in wf._decision_problem(good, SHA_B)
    assert "candidate SHA" in wf._decision_problem(
        Decision("approve", "independent-reviewer", "ok", ""), SHA_A)
    assert "self-approval" in wf._decision_problem(
        Decision("approve", "IMPL-AGENT", "ok", SHA_A), SHA_A)
    assert "unmapped" in wf._decision_problem(
        Decision("approve", "owner", "ok", SHA_A), SHA_A)
    assert "adapter" in wf._decision_problem(
        Decision("approve", "stub-rule-based", "ok", SHA_A), SHA_A)
    assert "independent_from_author" in wf._decision_problem(
        Decision("approve", "independent-reviewer", "ok", SHA_A, role_id="merge-owner"), SHA_A)
    # A new commit (SHA_B) invalidates an approval previously bound to SHA_A.
    wf._reviewed_candidate = SHA_B
    wf._review_verdict = "APPROVE"
    assert "CANDIDATE_SHA_MISMATCH" in wf._decision_problem(good, SHA_B)


@pytest.mark.asyncio(loop_scope="module")
async def test_role_bound_review_approval_records_audit_and_replays(env, origin, dirs, queue):
    _, state = dirs
    spec = make_spec(origin, queue, "sod-ok", "src/a", [agent("write", "src/a/one.txt", "1")],
                     require_approval=True, agent_id="impl-agent-1",
                     role_id="backend-engineer", session_id="ses-impl-1", run_id="run-impl-1")
    async with worker(env, queue):
        handle = await start_task(env.client, spec)
        context = await wait_awaiting(handle)
        sha = context["candidate_sha"]
        assert is_valid_sha40(sha)
        assert not receipt(state, "sod-ok")["entries"].get("approval")
        negative = [
            ("", sha),
            ("   ", sha),
            ("independent-reviewer", ""),
            ("independent-reviewer", "not-a-sha"),
            ("independent-reviewer", SHA_B),
            ("impl-agent-1", sha),
            ("backend-engineer", sha),
            ("owner", sha),
            ("stub-rule-based", sha),
            ("opencode:model", sha),
        ]
        for by, candidate in negative:
            with pytest.raises(WorkflowUpdateFailedError):
                await decide(env.client, "sod-ok", "approve", by, "", candidate_sha=candidate)
            assert await handle.query(TaskWorkflow.state) == "AWAITING_APPROVAL"
            assert not receipt(state, "sod-ok")["entries"].get("approval")
        await decide(env.client, "sod-ok", "approve", "independent-reviewer", "ship it",
                     candidate_sha=sha)
        result = await handle.result()

    assert result.status == "PR_OPEN"
    doc = receipt(state, "sod-ok")
    assert receipts.validate(doc) == []
    # Legacy approval shape stays stable for existing console/harness consumers.
    assert doc["entries"]["approval"] == {
        "verdict": "approve", "by": "independent-reviewer", "note": "ship it"}
    review_audit = doc["entries"]["review_audit"]
    assert review_audit["task_id"] == "sod-ok"
    assert review_audit["workflow_id"] == "task-sod-ok"
    assert review_audit["actor"] == "stub-rule-based"
    assert review_audit["candidate_sha"] == sha
    assert review_audit["expected_candidate_sha"] == sha
    assert review_audit["diff_sha256"] == result.review["diff_sha256"]
    assert review_audit["decision"] == "APPROVE" and review_audit["status"] == "ACCEPTED"
    assert review_audit["independent"] is True
    assert review_audit["implementer_agent_id"] == "impl-agent-1"
    assert review_audit["implementer_role_id"] == "backend-engineer"
    assert review_audit["reviewer_identity_source"] == "adapter_label"
    assert review_audit["roles_sha256"] == hashlib.sha256(
        (Path(PLUGIN_ROOT) / "agents" / "roles.json").read_bytes()).hexdigest()
    assert len(review_audit["model_registry_sha256"]) == 64
    approval_audit = doc["entries"]["approval_audit"]
    assert approval_audit["task_id"] == "sod-ok"
    assert approval_audit["workflow_id"] == "task-sod-ok"
    assert approval_audit["actor"] == "independent-reviewer"
    assert approval_audit["actor_role"] == "independent-reviewer"
    assert approval_audit["candidate_sha"] == sha
    assert approval_audit["reviewed_candidate_sha"] == sha
    assert approval_audit["expected_candidate_sha"] == sha
    assert approval_audit["decision"] == "approve" and approval_audit["note"] == "ship it"
    assert approval_audit["independent"] is True and approval_audit["single_use"] is True
    assert approval_audit["status"] == "ACCEPTED"
    assert approval_audit["approval_key"] == {
        "task_id": "sod-ok", "workflow_id": "task-sod-ok",
        "candidate_sha": sha, "diff_sha256": review_audit["diff_sha256"]}
    assert approval_audit["roles_sha256"] == review_audit["roles_sha256"]
    await Replayer(workflows=[TaskWorkflow]).replay_workflow(await handle.fetch_history())


@pytest.mark.asyncio(loop_scope="module")
async def test_stale_decision_rejected_after_worker_restart(env, origin, dirs, queue):
    _, state = dirs
    spec = make_spec(origin, queue, "sod-restart", "src/a",
                     [agent("write", "src/a/one.txt", "1")], require_approval=True,
                     agent_id="impl-agent-2", role_id="backend-engineer")
    async with worker(env, queue):
        handle = await start_task(env.client, spec)
        context = await wait_awaiting(handle)
        sha = context["candidate_sha"]
    # Worker stopped while the workflow waits; the next worker replays history.
    async with worker(env, queue):
        assert await handle.query(TaskWorkflow.state) == "AWAITING_APPROVAL"
        with pytest.raises(WorkflowUpdateFailedError):
            await decide(env.client, "sod-restart", "approve", "independent-reviewer",
                         candidate_sha=SHA_B)
        with pytest.raises(WorkflowUpdateFailedError):
            await decide(env.client, "sod-restart", "approve", "impl-agent-2",
                         candidate_sha=sha)
        await decide(env.client, "sod-restart", "approve", "independent-reviewer",
                     "after restart", candidate_sha=sha)
        result = await handle.result()
    assert result.status == "PR_OPEN"
    assert receipt(state, "sod-restart")["entries"]["approval_audit"]["candidate_sha"] == sha
    await Replayer(workflows=[TaskWorkflow]).replay_workflow(await handle.fetch_history())


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize("case,label,head_sha,agent_id,expect", [
    ("self_review", "IMPL-AUTHOR", None, "impl-author", "self-review"),
    ("missing_identity", "", None, None, "reviewer identity"),
    ("missing_sha", "independent-checker", "", None, "candidate SHA"),
    ("wrong_sha", "independent-checker", SHA_B, None, "CANDIDATE_SHA_MISMATCH"),
])
async def test_review_controls_fail_closed(env, origin, dirs, queue, monkeypatch,
                                           case, label, head_sha, agent_id, expect):
    _, state = dirs
    fake_review(monkeypatch, label=label, head_sha=head_sha)
    spec = make_spec(origin, queue, f"rv-{case}", "src/a",
                     [agent("write", "src/a/one.txt", "1")], require_approval=False,
                     agent_id=agent_id)
    async with worker(env, queue):
        result = await (await start_task(env.client, spec)).result()
    assert result.status == "BLOCKED_REVIEW"
    assert expect in result.error
    assert not (state / "prs.json").exists()
    doc = receipt(state, f"rv-{case}")
    assert receipts.validate(doc) == []
    review_audit = doc["entries"]["review_audit"]
    assert review_audit["status"] == "REJECTED"
    assert expect in review_audit["reason"]
    assert review_audit["decision"] == "APPROVE"
    assert "pr" not in doc["entries"]
    assert "approval" not in doc["entries"]


@pytest.mark.asyncio(loop_scope="module")
async def test_rejection_with_valid_binding_records_evidence(env, origin, dirs, queue):
    _, state = dirs
    spec = make_spec(origin, queue, "sod-rej", "src/a",
                     [agent("write", "src/a/one.txt", "1")], require_approval=True,
                     agent_id="impl-agent-3", role_id="backend-engineer")
    async with worker(env, queue):
        handle = await start_task(env.client, spec)
        context = await wait_awaiting(handle)
        sha = context["candidate_sha"]
        await decide(env.client, "sod-rej", "reject", "independent-reviewer", "not now",
                     candidate_sha=sha)
        result = await handle.result()
    assert result.status == "REJECTED"
    assert not (state / "prs.json").exists()
    audit = receipt(state, "sod-rej")["entries"]["approval_audit"]
    assert audit["decision"] == "reject" and audit["status"] == "ACCEPTED"
    assert audit["candidate_sha"] == sha and audit["actor"] == "independent-reviewer"


@pytest.mark.asyncio(loop_scope="module")
async def test_review_rejects_task_candidate_sha_mismatch(env, origin, dirs, queue, monkeypatch):
    _, state = dirs
    fake_review(monkeypatch, label="independent-checker")
    base_sha = sh("git", "rev-parse", "main", cwd=origin)
    spec = make_spec(origin, queue, "rv-cand", "src/a",
                     [agent("write", "src/a/one.txt", "1")], require_approval=False,
                     candidate_sha=base_sha)
    async with worker(env, queue):
        result = await (await start_task(env.client, spec)).result()
    assert result.status == "BLOCKED_REVIEW"
    assert "CANDIDATE_SHA_MISMATCH" in result.error
    assert not (state / "prs.json").exists()
    audit = receipt(state, "rv-cand")["entries"]["review_audit"]
    assert audit["status"] == "REJECTED"
    assert audit["task_candidate_sha"] != audit["expected_candidate_sha"]
    assert audit["candidate_sha"] == audit["expected_candidate_sha"]
