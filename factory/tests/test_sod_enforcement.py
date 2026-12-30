"""Runtime separation-of-duties enforcement in TaskWorkflow review/approval."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
from pathlib import Path

import pytest
import temporalio.workflow as temporal_workflow
from temporalio.api.enums.v1 import EventType
from temporalio.client import WorkflowFailureError, WorkflowUpdateFailedError
from temporalio.converter import DataConverter
from temporalio.worker import Replayer

from agent_factory import activities, models, receipts, reviewer, telemetry
from agent_factory import workflows as wf_module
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
from agent_factory.workflows import SOD_PATCH_ID, TaskWorkflow, _author_identities, _author_keys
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


def scheduled_activity_names(history) -> list[str]:
    names = []
    for event in history.events:
        if event.event_type == EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED:
            names.append(event.activity_task_scheduled_event_attributes.activity_type.name)
    return names


def marker_details_bytes(history) -> bytes:
    chunks = []
    for event in history.events:
        if event.event_type == EventType.EVENT_TYPE_MARKER_RECORDED:
            attrs = event.marker_recorded_event_attributes
            for key in attrs.details:
                for payload in attrs.details[key].payloads:
                    chunks.append(payload.data)
    return b"".join(chunks)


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


def write_fake_opencode(tmp_path, *, events: list[dict] | None = None,
                        raw_text: str | None = None, code: int = 0,
                        name: str = "fake-opencode") -> str:
    path = tmp_path / name
    if events is not None:
        script = ("#!/usr/bin/env python3\nimport json\n"
                  f"events = {events!r}\n"
                  "for event in events:\n    print(json.dumps(event))\n"
                  f"raise SystemExit({code})\n")
    else:
        body = (raw_text or "").replace("'", "'\\''")
        script = f"#!/bin/sh\nprintf '%s\\n' '{body}'\nexit {code}\n"
    path.write_text(script)
    path.chmod(0o755)
    return str(path)


def json_review_events(session_ids: list[str], verdict: dict | None = None) -> list[dict]:
    verdict = verdict or {"verdict": "APPROVE", "findings": "scoped and tested"}
    events: list[dict] = []
    for index, sid in enumerate(session_ids):
        events.append({"type": "text", "timestamp": 1000 + index, "sessionID": sid,
                       "part": {"type": "text", "text": json.dumps(verdict)}})
        events.append({"type": "step_finish", "timestamp": 2000 + index, "sessionID": sid,
                       "part": {"type": "step-finish", "cost": 0.001,
                                "tokens": {"input": 10, "output": 5, "reasoning": 0,
                                           "cache": {"read": 0, "write": 0}}}})
    return events


def use_fake_opencode(monkeypatch, tmp_path, session_ids: list[str], *,
                      name: str = "fake-opencode") -> str:
    binary = write_fake_opencode(
        tmp_path, events=json_review_events(session_ids), name=name)
    monkeypatch.setenv("FACTORY_OPENCODE_BIN", binary)
    return binary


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
    legacy_spec = converter.from_payload(
        converter.to_payload({
            "task_id": "t", "repo": "r", "agent_steps": [], "test_command": [],
            "owned_paths": []}),
        TaskSpec)
    assert legacy_spec.reviewer_role_id is None
    assert is_valid_sha40(SHA_A)
    assert not is_valid_sha40("abc") and not is_valid_sha40("A" * 40)
    assert normalize_actor("  Owner ") == "owner"
    assert is_adapter_actor("stub-rule-based")
    assert is_adapter_actor("opencode:opencode-go/deepseek-v4.1-flash")
    assert not is_adapter_actor("independent-reviewer")


def test_review_and_approval_validation_pure_controls() -> None:
    policy = load_role_policy()
    spec = TaskSpec(task_id="t", repo="r", agent_steps=[], test_command=[], owned_paths=[],
                    agent_id="impl-agent", session_id="ses-impl-1", run_id="run-impl-1",
                    role_id="backend-engineer", candidate_sha=SHA_A)
    wf = TaskWorkflow()
    wf._sod_enforced = True
    wf._role_policy = policy
    wf._v8_role_mode = True
    wf._author_identities = _author_identities(spec)
    verdict = ReviewResult("APPROVE", "ok", "independent-checker", SHA_A, "d" * 64)

    # Strengthened: adapter-label-only review NEVER passes V8 role-mode review.
    label_problem = wf._review_problem(spec, verdict, SHA_A)
    assert label_problem and "structured identity" in label_problem
    for label in ("stub-rule-based", "opencode:model", "opencode", "stub"):
        adapter_only = ReviewResult("APPROVE", "ok", label, SHA_A, "d" * 64)
        assert "reviewer structured identity missing" in wf._review_problem(
            spec, adapter_only, SHA_A)
    unavailable_session = ReviewResult(
        "APPROVE", "ok", "opencode:model", SHA_A, "d" * 64,
        role_id="independent-reviewer", session_id=telemetry.UNAVAILABLE)
    assert "reviewer structured identity missing" in wf._review_problem(
        spec, unavailable_session, SHA_A)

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
    session_self_review = ReviewResult(
        "APPROVE", "ok", "opencode:model", SHA_A, "d" * 64,
        role_id="independent-reviewer", session_id="SES-IMPL-1")
    assert "self-review" in wf._review_problem(spec, session_self_review, SHA_A)

    no_role = ReviewResult("APPROVE", "ok", "opencode:model", SHA_A, "d" * 64,
                          session_id="ses-rev-1")
    assert "reviewer role missing" in wf._review_problem(spec, no_role, SHA_A)
    no_role.actor_id = "checker-agent"
    assert "reviewer role missing" in wf._review_problem(spec, no_role, SHA_A)

    good_structured = ReviewResult("APPROVE", "ok", "independent-checker", SHA_A, "d" * 64)
    good_structured.actor_id = "checker-agent"
    good_structured.role_id = "independent-reviewer"
    assert wf._review_problem(spec, good_structured, SHA_A) == ""
    agent_alias = ReviewResult("APPROVE", "ok", "independent-checker", SHA_A, "d" * 64)
    agent_alias.agent_id = "checker-agent"
    agent_alias.role_id = "independent-reviewer"
    assert wf._review_problem(spec, agent_alias, SHA_A) == ""
    real_opencode = ReviewResult("APPROVE", "ok", "opencode:model", SHA_A, "d" * 64,
                                role_id="independent-reviewer", session_id="ses-rev-9")
    assert wf._review_problem(spec, real_opencode, SHA_A) == ""
    adapter_actor_field = ReviewResult(
        "APPROVE", "ok", "opencode:model", SHA_A, "d" * 64,
        actor_id="opencode:model", role_id="independent-reviewer", session_id="ses-rev-9")
    assert "adapter/model label" in wf._review_problem(spec, adapter_actor_field, SHA_A)
    non_independent_role = ReviewResult(
        "APPROVE", "ok", "opencode:model", SHA_A, "d" * 64,
        role_id="merge-owner", session_id="ses-rev-9")
    assert "independent_from_author" in wf._review_problem(spec, non_independent_role, SHA_A)

    wf._reviewed_candidate = SHA_A
    wf._review_verdict = "APPROVE"
    good = Decision("approve", "independent-reviewer", "ok", SHA_A,
                    role_id="independent-reviewer", session_id="ses-appr-1")
    assert wf._decision_problem(good, SHA_A) == ""
    assert "stale decision" in wf._decision_problem(good, SHA_B)
    assert "candidate SHA" in wf._decision_problem(
        Decision("approve", "independent-reviewer", "ok", ""), SHA_A)
    assert "self-approval" in wf._decision_problem(
        Decision("approve", "IMPL-AGENT", "ok", SHA_A), SHA_A)
    assert "self-approval" in wf._decision_problem(
        Decision("approve", "human-x", "ok", SHA_A, session_id="ses-impl-1"), SHA_A)
    assert "self-approval" in wf._decision_problem(
        Decision("approve", "human-x", "ok", SHA_A, run_id="run-impl-1"), SHA_A)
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


def test_role_membership_is_never_actor_identity() -> None:
    policy = load_role_policy()
    spec = TaskSpec(task_id="t", repo="r", agent_steps=[], test_command=[], owned_paths=[],
                    agent_id="impl-agent", session_id="ses-impl", run_id="run-impl",
                    role_id="independent-reviewer", candidate_sha=SHA_A)
    author_identities = _author_identities(spec)
    assert set(author_identities) == {"agent_id", "session_id", "run_id"}
    # Even a caller-built identities dict carrying role_id is filtered by _author_keys.
    assert _author_keys({"agent_id": "impl-agent", "role_id": "independent-reviewer"}) == {
        "impl-agent"}

    wf = TaskWorkflow()
    wf._sod_enforced = True
    wf._role_policy = policy
    wf._author_identities = author_identities
    # Non-role policy-mode flag off so reviewer role can equal spec.role_id label.
    wf._v8_role_mode = False

    # Same role string on reviewer and implementer, distinct sessions/actors: NOT self-review.
    same_role_reviewer = ReviewResult(
        "APPROVE", "ok", "independent-reviewer", SHA_A, "d" * 64,
        role_id="independent-reviewer", session_id="ses-reviewer-other")
    assert wf._review_problem(spec, same_role_reviewer, SHA_A) == ""
    # Same session as implementer IS self-review even when role matches.
    same_session_reviewer = ReviewResult(
        "APPROVE", "ok", "independent-reviewer", SHA_A, "d" * 64,
        role_id="independent-reviewer", session_id="ses-impl")
    assert "self-review" in wf._review_problem(spec, same_session_reviewer, SHA_A)
    same_agent_reviewer = ReviewResult(
        "APPROVE", "ok", "independent-checker", SHA_A, "d" * 64,
        role_id="independent-reviewer", agent_id="impl-agent")
    assert "self-review" in wf._review_problem(spec, same_agent_reviewer, SHA_A)

    wf._reviewed_candidate = SHA_A
    wf._review_verdict = "APPROVE"
    # Same role label as decision.role_id / spec.role_id with distinct actor IDs: NOT self-approval.
    same_role_approval = Decision(
        "approve", "independent-reviewer", "ok", SHA_A,
        role_id="independent-reviewer", session_id="ses-approver-other")
    assert wf._decision_problem(same_role_approval, SHA_A) == ""
    same_by_role_label = Decision(
        "approve", "independent-reviewer", "ok", SHA_A,
        role_id="independent-reviewer", session_id="ses-approver-other",
        agent_id="approver-agent")
    assert wf._decision_problem(same_by_role_label, SHA_A) == ""
    # decision.role_id colliding with spec.role_id in V8 mode reports role policy,
    # never self-approval; same agent/session/run with different role reports self-approval.
    v8_spec = TaskSpec(**{**spec.__dict__, "role_id": "backend-engineer"})
    wf._author_identities = _author_identities(v8_spec)
    wf._v8_role_mode = True
    role_collision = Decision("approve", "approver-human", "ok", SHA_A,
                              role_id="backend-engineer", session_id="ses-other")
    role_problem = wf._decision_problem(role_collision, SHA_A)
    assert "approver role invalid" in role_problem and "self-approval" not in role_problem
    agent_overlap = Decision("approve", "approver-human", "ok", SHA_A,
                             role_id="independent-reviewer", agent_id="impl-agent")
    assert "self-approval" in wf._decision_problem(agent_overlap, SHA_A)


def test_missing_implementer_identity_pure_controls() -> None:
    policy = load_role_policy()
    spec = TaskSpec(task_id="t", repo="r", agent_steps=[], test_command=[], owned_paths=[],
                    role_id="backend-engineer", candidate_sha=SHA_A)
    wf = TaskWorkflow()
    wf._sod_enforced = True
    wf._role_policy = policy
    wf._v8_role_mode = True
    wf._author_identities = _author_identities(spec)
    verdict = ReviewResult("APPROVE", "ok", "opencode:model", SHA_A, "d" * 64,
                          role_id="independent-reviewer", session_id="ses-rev")
    assert "implementer identity missing" in wf._review_problem(spec, verdict, SHA_A)

    # session_id or run_id also satisfies V8 implementer identity requirement.
    for key in ("session_id", "run_id"):
        s2 = TaskSpec(**{**spec.__dict__, key: "impl-ident-1"})
        wf._author_identities = _author_identities(s2)
        assert "implementer identity missing" not in wf._review_problem(s2, verdict, SHA_A)

    wf._v8_role_mode = False
    wf._author_identities = {}
    wf._reviewed_candidate = SHA_A
    wf._review_verdict = "APPROVE"
    decision = Decision("approve", "owner", "ok", SHA_A)
    assert "implementer identity missing" in wf._decision_problem(decision, SHA_A)


def test_explicit_reviewer_role_id_requires_structured_role_bound_review() -> None:
    policy = load_role_policy()
    spec = TaskSpec(task_id="t", repo="r", agent_steps=[], test_command=[], owned_paths=[],
                    agent_id="impl-agent", reviewer="stub", reviewer_role_id="security-reviewer",
                    candidate_sha=SHA_A)
    wf = TaskWorkflow()
    wf._sod_enforced = True
    wf._role_policy = policy
    wf._v8_role_mode = False  # only reviewer_role_id set
    wf._author_identities = _author_identities(spec)
    label_only = ReviewResult("APPROVE", "ok", "stub-rule-based", SHA_A, "d" * 64)
    assert "reviewer structured identity missing" in wf._review_problem(spec, label_only, SHA_A)
    good = ReviewResult("APPROVE", "ok", "opencode:model", SHA_A, "d" * 64,
                        role_id="security-reviewer", session_id="ses-sec-rev")
    assert wf._review_problem(spec, good, SHA_A) == ""
    other_valid_role = ReviewResult("APPROVE", "ok", "opencode:model", SHA_A, "d" * 64,
                                    role_id="independent-reviewer", session_id="ses-sec-rev")
    assert wf._review_problem(spec, other_valid_role, SHA_A) == ""  # valid independent role
    unavailable_policy_wf = TaskWorkflow()
    unavailable_policy_wf._sod_enforced = True
    unavailable_policy_wf._role_policy = {"available": False, "roles": {}}
    unavailable_policy_wf._v8_role_mode = False
    unavailable_policy_wf._author_identities = _author_identities(spec)
    assert "role policy unavailable" in unavailable_policy_wf._review_problem(
        spec, good, SHA_A)


@pytest.mark.asyncio
async def test_activities_review_populates_real_opencode_session_and_role(monkeypatch, tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(activities.gitops, "ensure_cache", lambda *_a: cache)
    monkeypatch.setattr(activities.gitops, "diff_text", lambda *_a: "diff --git a/x b/x")
    monkeypatch.setenv("FACTORY_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("FACTORY_STATE_DIR", str(tmp_path / "state"))
    base = "e" * 40
    req = models.ReviewRequest(base, SHA_A, "context", True, "passed=True")

    # 1. Real OpenCode JSON run with a single session: session_id + default role populated.
    use_fake_opencode(monkeypatch, tmp_path, ["ses-real-review-1"], name="oc-one")
    spec = TaskSpec(task_id="t1", repo="r", agent_steps=[], test_command=[],
                    owned_paths=["src"], reviewer="opencode", role_id="backend-engineer")
    result = await activities.review(spec, req)
    assert result.session_id == "ses-real-review-1"
    assert result.role_id == "independent-reviewer"
    assert result.actor_id == "" and result.agent_id == ""  # never invented from model label

    # Explicit reviewer_role_id wins over the role_id-based default.
    spec2 = TaskSpec(**{**spec.__dict__, "task_id": "t2",
                        "reviewer_role_id": "security-reviewer"})
    result2 = await activities.review(spec2, req)
    assert result2.role_id == "security-reviewer" and result2.session_id == "ses-real-review-1"

    # 2. Ambiguous multi-session OpenCode output: session_id stays empty, never UNAVAILABLE.
    use_fake_opencode(monkeypatch, tmp_path, ["ses-a", "ses-b"], name="oc-multi")
    ambiguous = await activities.review(spec, req)
    assert ambiguous.session_id == ""
    assert ambiguous.telemetry.get("session_id") == telemetry.UNAVAILABLE

    # 3. Plain non-JSON output with no session: no fabricated session_id.
    plain_bin = write_fake_opencode(
        tmp_path, raw_text='{"verdict": "APPROVE", "findings": "looks fine"}',
        name="oc-plain")
    monkeypatch.setenv("FACTORY_OPENCODE_BIN", plain_bin)
    plain = await activities.review(spec, req)
    assert plain.session_id == "" and plain.role_id == "independent-reviewer"

    # 4. Non-role opencode default role is "" when reviewer_role_id is omitted.
    plain_nonrole = await activities.review(
        TaskSpec(**{**spec.__dict__, "role_id": None}), req)
    assert plain_nonrole.role_id == "" and plain_nonrole.session_id == ""

    # 5. Stub reviewer never emits session_id, actor_id, agent_id or reviewer role_id.
    stub = await activities.review(
        TaskSpec(task_id="t5", repo="r", agent_steps=[], test_command=[],
                 owned_paths=["src"], reviewer="stub", role_id="backend-engineer"), req)
    assert stub.verdict == "APPROVE"
    assert stub.session_id == "" and stub.role_id == ""
    assert stub.actor_id == "" and stub.agent_id == ""


@pytest.mark.asyncio(loop_scope="module")
async def test_role_bound_review_approval_records_audit_and_replays(
        env, origin, dirs, queue, tmp_path, monkeypatch):
    _, state = dirs
    use_fake_opencode(monkeypatch, tmp_path, ["ses-rev-sod-ok"])
    spec = make_spec(origin, queue, "sod-ok", "src/a", [agent("write", "src/a/one.txt", "1")],
                     require_approval=True, reviewer="opencode",
                     agent_id="impl-agent-1", role_id="backend-engineer",
                     session_id="ses-impl-1", run_id="run-impl-1")
    async with worker(env, queue):
        handle = await start_task(env.client, spec)
        context = await wait_awaiting(handle)
        sha = context["candidate_sha"]
        assert is_valid_sha40(sha)
        assert context["reviewer"] == "ses-rev-sod-ok"
        assert not receipt(state, "sod-ok")["entries"].get("approval")
        negative = [
            ("", sha, ""),
            ("   ", sha, ""),
            ("independent-reviewer", "", ""),
            ("independent-reviewer", "not-a-sha", ""),
            ("independent-reviewer", SHA_B, ""),
            ("impl-agent-1", sha, ""),
            ("backend-engineer", sha, ""),
            ("owner", sha, ""),
            ("stub-rule-based", sha, ""),
            ("opencode:model", sha, ""),
        ]
        for by, candidate, role in negative:
            with pytest.raises(WorkflowUpdateFailedError):
                await decide(env.client, "sod-ok", "approve", by, "", candidate_sha=candidate,
                             role_id=role)
            assert await handle.query(TaskWorkflow.state) == "AWAITING_APPROVAL"
            assert not receipt(state, "sod-ok")["entries"].get("approval")
        # Actor overlap via session_id / agent_id / run_id is self-approval even with a valid role.
        for extra in ({"session_id": "ses-impl-1"}, {"agent_id": "impl-agent-1"},
                      {"run_id": "run-impl-1"}):
            with pytest.raises(WorkflowUpdateFailedError):
                await decide(env.client, "sod-ok", "approve", "human-approver", "",
                             candidate_sha=sha, role_id="independent-reviewer", **extra)
        await decide(env.client, "sod-ok", "approve", "independent-reviewer", "ship it",
                     candidate_sha=sha, role_id="independent-reviewer",
                     session_id="ses-approver-ok")
        result = await handle.result()
        history = await handle.fetch_history()

    assert result.status == "PR_OPEN"
    assert "load_role_policy_activity" in scheduled_activity_names(history)
    assert SOD_PATCH_ID.encode() in marker_details_bytes(history)
    doc = receipt(state, "sod-ok")
    assert receipts.validate(doc) == []
    # Legacy approval shape stays stable for existing console/harness consumers.
    assert doc["entries"]["approval"] == {
        "verdict": "approve", "by": "independent-reviewer", "note": "ship it"}
    review_audit = doc["entries"]["review_audit"]
    assert review_audit["task_id"] == "sod-ok"
    assert review_audit["workflow_id"] == "task-sod-ok"
    assert review_audit["actor"] == "ses-rev-sod-ok"
    assert review_audit["actor_role"] == "independent-reviewer"
    assert review_audit["session_id"] == "ses-rev-sod-ok"
    assert review_audit["candidate_sha"] == sha
    assert review_audit["expected_candidate_sha"] == sha
    assert review_audit["diff_sha256"] == result.review["diff_sha256"]
    assert review_audit["decision"] == "APPROVE" and review_audit["status"] == "ACCEPTED"
    assert review_audit["independent"] is True
    assert review_audit["reviewer_identity_verified"] is True
    assert review_audit["independence_basis"] == "structured_identity"
    assert review_audit["implementer_agent_id"] == "impl-agent-1"
    assert review_audit["implementer_role_id"] == "backend-engineer"
    assert review_audit["author_identities"] == ["impl-agent-1", "run-impl-1", "ses-impl-1"]
    assert "backend-engineer" not in review_audit["author_identities"]
    assert review_audit["roles_sha256"] == hashlib.sha256(
        (Path(PLUGIN_ROOT) / "agents" / "roles.json").read_bytes()).hexdigest()
    assert len(review_audit["model_registry_sha256"]) == 64
    approval_audit = doc["entries"]["approval_audit"]
    assert approval_audit["task_id"] == "sod-ok"
    assert approval_audit["workflow_id"] == "task-sod-ok"
    assert approval_audit["actor"] == "independent-reviewer"
    assert approval_audit["actor_role"] == "independent-reviewer"
    assert approval_audit["session_id"] == "ses-approver-ok"
    assert approval_audit["candidate_sha"] == sha
    assert approval_audit["reviewed_candidate_sha"] == sha
    assert approval_audit["expected_candidate_sha"] == sha
    assert approval_audit["decision"] == "approve" and approval_audit["note"] == "ship it"
    assert approval_audit["independent"] is True and approval_audit["single_use"] is True
    assert approval_audit["status"] == "ACCEPTED"
    assert approval_audit["author_identities"] == review_audit["author_identities"]
    assert approval_audit["approval_key"] == {
        "task_id": "sod-ok", "workflow_id": "task-sod-ok",
        "candidate_sha": sha, "diff_sha256": review_audit["diff_sha256"]}
    assert approval_audit["roles_sha256"] == review_audit["roles_sha256"]
    assert not hasattr(wf_module, "load_role_policy")
    assert "load_role_policy(spec)" not in inspect.getsource(wf_module)
    await Replayer(workflows=[TaskWorkflow]).replay_workflow(history)


@pytest.mark.asyncio(loop_scope="module")
async def test_stale_decision_rejected_after_worker_restart(env, origin, dirs, queue,
                                                           tmp_path, monkeypatch):
    _, state = dirs
    use_fake_opencode(monkeypatch, tmp_path, ["ses-rev-restart"])
    spec = make_spec(origin, queue, "sod-restart", "src/a",
                     [agent("write", "src/a/one.txt", "1")], require_approval=True,
                     reviewer="opencode", agent_id="impl-agent-2",
                     role_id="backend-engineer")
    async with worker(env, queue):
        handle = await start_task(env.client, spec)
        context = await wait_awaiting(handle)
        sha = context["candidate_sha"]
    # Worker stopped while the workflow waits; the next worker replays history
    # (including the recorded load_role_policy_activity result) from scratch.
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
        history = await handle.fetch_history()
    assert result.status == "PR_OPEN"
    assert receipt(state, "sod-restart")["entries"]["approval_audit"]["candidate_sha"] == sha
    await Replayer(workflows=[TaskWorkflow]).replay_workflow(history)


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
                     agent_id=agent_id, session_id=f"impl-ses-{case}")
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
async def test_v8_role_stub_review_blocked_with_deterministic_stub_audit(
        env, origin, dirs, queue):
    _, state = dirs
    spec = make_spec(origin, queue, "v8-stub", "src/a",
                     [agent("write", "src/a/one.txt", "1")], reviewer="stub",
                     require_approval=False, role_id="backend-engineer",
                     agent_id="impl-stub-agent", session_id="ses-impl-stub")
    async with worker(env, queue):
        result = await (await start_task(env.client, spec)).result()
    assert result.status == "BLOCKED_REVIEW"
    assert "reviewer structured identity missing" in result.error
    doc = receipt(state, "v8-stub")
    assert receipts.validate(doc) == []
    audit = doc["entries"]["review_audit"]
    assert audit["status"] == "REJECTED"
    assert audit["actor"] == "stub-rule-based"
    assert audit["reviewer_label"] == "stub-rule-based"
    assert audit["reviewer_identity_source"] == "deterministic_test_stub"
    assert audit["reviewer_identity_verified"] is False
    assert audit["independence_basis"] == "deterministic_test_stub"
    assert audit["independent"] is False
    assert "pr" not in doc["entries"]


@pytest.mark.asyncio(loop_scope="module")
async def test_v8_role_opencode_label_only_review_blocked(env, origin, dirs, queue,
                                                          tmp_path, monkeypatch):
    _, state = dirs
    plain = write_fake_opencode(
        tmp_path, raw_text='{"verdict": "APPROVE", "findings": "label only"}')
    monkeypatch.setenv("FACTORY_OPENCODE_BIN", plain)
    spec = make_spec(origin, queue, "v8-label-only", "src/a",
                     [agent("write", "src/a/one.txt", "1")], reviewer="opencode",
                     require_approval=False, role_id="backend-engineer",
                     agent_id="impl-label-agent")
    async with worker(env, queue):
        result = await (await start_task(env.client, spec)).result()
    assert result.status == "BLOCKED_REVIEW"
    assert "reviewer structured identity missing" in result.error
    audit = receipt(state, "v8-label-only")["entries"]["review_audit"]
    assert audit["reviewer_identity_source"] == "adapter_label"
    assert audit["reviewer_identity_verified"] is False
    assert audit["independence_basis"] == "adapter_label_only"
    assert audit["independent"] is False


@pytest.mark.asyncio(loop_scope="module")
async def test_opencode_non_role_requires_real_session_for_review(
        env, origin, dirs, queue, tmp_path, monkeypatch):
    _, state = dirs
    plain = write_fake_opencode(
        tmp_path, raw_text='{"verdict": "APPROVE", "findings": "no session"}',
        name="oc-nosession")
    monkeypatch.setenv("FACTORY_OPENCODE_BIN", plain)
    spec = make_spec(origin, queue, "oc-nosess", "src/a",
                     [agent("write", "src/a/one.txt", "1")], reviewer="opencode",
                     require_approval=False, session_id="impl-ses-oc")
    async with worker(env, queue):
        result = await (await start_task(env.client, spec)).result()
    assert result.status == "BLOCKED_REVIEW"
    assert "session_id" in result.error
    audit = receipt(state, "oc-nosess")["entries"]["review_audit"]
    assert audit["reviewer_identity_source"] == "adapter_label"
    assert audit["reviewer_identity_verified"] is False
    assert audit["independence_basis"] == "adapter_label_only"
    assert audit["independent"] is False

    # With a real session distinct from implementer session, review and non-role stub-less flow pass.
    use_fake_opencode(monkeypatch, tmp_path, ["ses-nonrole-reviewer"], name="oc-withsession")
    ok_spec = make_spec(origin, queue, "oc-sess-ok", "src/a",
                        [agent("write", "src/a/one.txt", "1")], reviewer="opencode",
                        require_approval=False, session_id="impl-ses-oc-ok")
    async with worker(env, queue):
        ok_result = await (await start_task(env.client, ok_spec)).result()
    assert ok_result.status == "PR_OPEN", ok_result.error
    ok_audit = receipt(state, "oc-sess-ok")["entries"]["review_audit"]
    assert ok_audit["reviewer_identity_source"] == "structured"
    assert ok_audit["reviewer_identity_verified"] is True
    assert ok_audit["independent"] is True


@pytest.mark.asyncio(loop_scope="module")
async def test_structured_self_review_session_blocked_in_workflow(
        env, origin, dirs, queue, tmp_path, monkeypatch):
    _, state = dirs
    # Reviewer OpenCode session ID equals implementer session_id.
    use_fake_opencode(monkeypatch, tmp_path, ["ses-shared-author"])
    spec = make_spec(origin, queue, "self-ses", "src/a",
                     [agent("write", "src/a/one.txt", "1")], reviewer="opencode",
                     require_approval=False, role_id="backend-engineer",
                     agent_id="impl-agent-self-ses", session_id="ses-shared-author")
    async with worker(env, queue):
        result = await (await start_task(env.client, spec)).result()
    assert result.status == "BLOCKED_REVIEW"
    assert "self-review" in result.error
    assert not (state / "prs.json").exists()


@pytest.mark.asyncio(loop_scope="module")
async def test_non_role_approval_requires_implementer_identity(env, origin, dirs, queue):
    _, state = dirs
    spec = make_spec(origin, queue, "no-impl-appr", "src/a",
                     [agent("write", "src/a/one.txt", "1")], reviewer="stub",
                     require_approval=True)  # no agent_id / session_id / run_id
    async with worker(env, queue):
        handle = await start_task(env.client, spec)
        context = await wait_awaiting(handle)
        sha = context["candidate_sha"]
        with pytest.raises(WorkflowUpdateFailedError) as exc:
            await decide(env.client, "no-impl-appr", "approve", "owner", candidate_sha=sha)
        assert "implementer identity missing" in str(exc.value.cause)
        assert await handle.query(TaskWorkflow.state) == "AWAITING_APPROVAL"
        await handle.cancel()
        with pytest.raises(WorkflowFailureError):
            await handle.result()
    doc = receipt(state, "no-impl-appr")
    review_audit = doc["entries"]["review_audit"]
    assert review_audit["reviewer_identity_source"] == "deterministic_test_stub"
    assert review_audit["reviewer_identity_verified"] is False
    assert review_audit["independent"] is False


@pytest.mark.asyncio(loop_scope="module")
async def test_non_role_explicit_reviewer_role_id_rejects_stub_review(
        env, origin, dirs, queue):
    _, state = dirs
    spec = make_spec(origin, queue, "explicit-rv-role", "src/a",
                     [agent("write", "src/a/one.txt", "1")], reviewer="stub",
                     require_approval=False, reviewer_role_id="security-reviewer",
                     session_id="impl-ses-explicit")
    async with worker(env, queue):
        result = await (await start_task(env.client, spec)).result()
    assert result.status == "BLOCKED_REVIEW"
    assert "reviewer structured identity missing" in result.error


@pytest.mark.asyncio(loop_scope="module")
async def test_rejection_with_valid_binding_records_evidence(env, origin, dirs, queue,
                                                            tmp_path, monkeypatch):
    _, state = dirs
    use_fake_opencode(monkeypatch, tmp_path, ["ses-rev-rej"])
    spec = make_spec(origin, queue, "sod-rej", "src/a",
                     [agent("write", "src/a/one.txt", "1")], require_approval=True,
                     reviewer="opencode", agent_id="impl-agent-3", role_id="backend-engineer")
    async with worker(env, queue):
        handle = await start_task(env.client, spec)
        context = await wait_awaiting(handle)
        sha = context["candidate_sha"]
        await decide(env.client, "sod-rej", "reject", "independent-reviewer", "not now",
                     candidate_sha=sha, role_id="independent-reviewer")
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
                     candidate_sha=base_sha, session_id="impl-ses-rv-cand")
    async with worker(env, queue):
        result = await (await start_task(env.client, spec)).result()
    assert result.status == "BLOCKED_REVIEW"
    assert "CANDIDATE_SHA_MISMATCH" in result.error
    assert not (state / "prs.json").exists()
    audit = receipt(state, "rv-cand")["entries"]["review_audit"]
    assert audit["status"] == "REJECTED"
    assert audit["task_candidate_sha"] != audit["expected_candidate_sha"]
    assert audit["candidate_sha"] == audit["expected_candidate_sha"]


@pytest.mark.asyncio(loop_scope="module")
async def test_pre_sod_legacy_history_replays_without_new_activities(
        env, origin, dirs, queue, monkeypatch):
    _, state = dirs
    real_patched = temporal_workflow.patched

    def legacy_patched(patch_id: str) -> bool:
        if patch_id == SOD_PATCH_ID:
            return False
        return real_patched(patch_id)

    spec = make_spec(origin, queue, "legacy-sod", "src/a",
                     [agent("write", "src/a/one.txt", "1")], require_approval=True,
                     reviewer="stub", session_id="legacy-impl-ses", agent_id="legacy-impl")
    monkeypatch.setattr(temporal_workflow, "patched", legacy_patched)
    async with worker(env, queue):
        handle = await start_task(env.client, spec)
        await wait_awaiting(handle)
        # Legacy approval without candidate_sha or structured approver fields.
        await handle.execute_update(
            TaskWorkflow.decide, Decision("approve", "owner", "legacy approve"))
        result = await handle.result()
    # Restore real workflow.patched BEFORE replaying through Replayer.
    monkeypatch.setattr(temporal_workflow, "patched", real_patched)
    history = await handle.fetch_history()

    assert result.status == "PR_OPEN"
    assert SOD_PATCH_ID.encode() not in marker_details_bytes(history)
    names = scheduled_activity_names(history)
    assert "load_role_policy_activity" not in names
    assert "pin_snapshot" in names
    doc = receipt(state, "legacy-sod")
    assert "review_audit" not in doc["entries"]
    assert "approval_audit" not in doc["entries"]
    # Replayer with real workflow.patched() sees no marker -> legacy branch -> no new activities.
    await Replayer(workflows=[TaskWorkflow]).replay_workflow(history)
