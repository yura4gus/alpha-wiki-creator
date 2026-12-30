"""Launcher --approve-by SoD hardening: exact candidate SHA and bounded failure handling."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from temporalio.client import WorkflowUpdateFailedError
from temporalio.exceptions import ApplicationError
from temporalio.service import RPCError, RPCStatusCode

from agent_factory import launcher
from agent_factory.models import TaskResult
from agent_factory.workflows import TaskWorkflow

SHA_A = "a" * 40
SHA_B = "b" * 40


def _rpc_error(message: str = "temporal rpc unavailable") -> RPCError:
    return RPCError(message, RPCStatusCode.UNAVAILABLE, b"")


def _update_failed(message: str = "self-approval: approver is the implementation author"):
    return WorkflowUpdateFailedError(ApplicationError(message))


class FakeHandle:
    """Minimal Temporal workflow handle driving _follow through finite poll steps."""

    def __init__(self, *, id: str, candidate_sha: str = SHA_A,
                 polls_before_close: int = 3, update_error: Exception | None = None,
                 final_status: str = "PR_OPEN"):
        self.id = id
        self.candidate_sha = candidate_sha
        self.polls_before_close = polls_before_close
        self.update_error = update_error
        self.final_status = final_status
        self.updates: list = []
        self.state_queries = 0
        self.context_queries = 0
        self.describes = 0

    async def query(self, query):
        if query is TaskWorkflow.approval_context:
            self.context_queries += 1
            return {"state": "AWAITING_APPROVAL", "candidate_sha": self.candidate_sha}
        assert query is TaskWorkflow.state
        self.state_queries += 1
        return "AWAITING_APPROVAL"

    async def execute_update(self, update, decision):
        assert update is TaskWorkflow.decide
        self.updates.append(decision)
        if self.update_error is not None:
            raise self.update_error
        self.final_status = "PR_OPEN"
        return "approve recorded"

    async def describe(self):
        self.describes += 1
        closed = self.describes > self.polls_before_close
        name = "COMPLETED" if closed else "RUNNING"
        return SimpleNamespace(status=SimpleNamespace(name=name))

    async def result(self):
        return TaskResult(status=self.final_status, head_sha=SHA_A, review=None)


@pytest.fixture
def no_sleep(monkeypatch):
    async def _sleep(_seconds):
        return None
    monkeypatch.setattr(asyncio, "sleep", _sleep)


def test_follow_auto_approve_binds_exact_candidate_sha(tmp_path, no_sleep, capsys):
    handle = FakeHandle(id="task-launch-ok", candidate_sha=SHA_A, polls_before_close=2)
    code = asyncio.run(launcher._follow(None, [handle], "owner-operator", tmp_path))
    assert code == 0
    assert len(handle.updates) == 1
    decision = handle.updates[0]
    assert decision.verdict == "approve"
    assert decision.by == "owner-operator"
    assert decision.candidate_sha == SHA_A
    assert decision.note == "launcher operator approval"
    assert handle.state_queries >= 3  # kept polling to completion after approval
    out = capsys.readouterr().out
    assert "rejected" not in out


@pytest.mark.parametrize("failure", [
    _update_failed("self-approval: approver is the implementation author"),
    _update_failed("approver role unmapped for actor 'owner-operator'"),
    _rpc_error("namespace temporarily unavailable"),
])
def test_follow_approval_rejection_never_raises_or_spams(tmp_path, no_sleep, capsys, failure):
    # Handle stays AWAITING_APPROVAL for 8 polls and finishes REJECTED.
    handle = FakeHandle(id="task-launch-rej", polls_before_close=8,
                        update_error=failure, final_status="REJECTED")
    code = asyncio.run(launcher._follow(None, [handle], "owner-operator", tmp_path))
    assert code == 0  # REJECTED is a normal terminal outcome for _follow
    # Exactly ONE update attempt: failed_approval suppresses retries and spam.
    assert len(handle.updates) == 1
    assert handle.describes == 9  # polled all the way to completion
    out = capsys.readouterr().out
    reject_lines = [line for line in out.splitlines() if "auto-approve rejected" in line]
    assert len(reject_lines) == 1, out
    assert "task-launch-rej" in reject_lines[0]


def test_follow_rpc_rejection_with_failed_terminal_reports_failure_code(tmp_path, no_sleep):
    handle = FakeHandle(id="task-launch-fail", polls_before_close=5,
                        update_error=_rpc_error("rpc deadline exceeded"),
                        final_status="FAILED")
    code = asyncio.run(launcher._follow(None, [handle], "owner-operator", tmp_path))
    assert code == 1
    assert len(handle.updates) == 1


@pytest.mark.parametrize("context_sha", ["", "short-sha", "Z" * 40])
def test_follow_invalid_context_candidate_sha_never_sends_decision(tmp_path, no_sleep, capsys,
                                                                  context_sha):
    handle = FakeHandle(id="task-launch-nosha", candidate_sha=context_sha,
                        polls_before_close=4, final_status="APPROVAL_TIMEOUT")
    code = asyncio.run(launcher._follow(None, [handle], "owner-operator", tmp_path))
    assert code == 1  # APPROVAL_TIMEOUT is not in the non-failure set
    assert handle.updates == []
    assert handle.context_queries == 1  # failed_approval stops repeated bad queries
    out = capsys.readouterr().out
    assert out.count("auto-approve rejected") == 1


@pytest.mark.parametrize("label", ["stub", "stub-rule-based", "opencode", "opencode:model"])
def test_adapter_auto_approve_rejected_everywhere(label, tmp_path, no_sleep, capsys, monkeypatch):
    with pytest.raises(ValueError, match="adapter/model label"):
        asyncio.run(launcher._follow(None, [], label, tmp_path))

    # up() fails fast before touching specs, config dirs, or Temporal.
    code = asyncio.run(launcher.up(SimpleNamespace(approve_by=label)))
    assert code == 2
    assert "adapter/model label" in capsys.readouterr().err

    monkeypatch.setattr("sys.argv",
                        ["agent-factory", "up", "--approve-by", label])
    with pytest.raises(SystemExit) as exc:
        launcher.main()
    assert exc.value.code == 2
    assert "adapter/model label" in capsys.readouterr().err


def test_follow_keeps_approving_distinct_handles_independently(tmp_path, no_sleep):
    bad = FakeHandle(id="task-bad", update_error=_update_failed("self-approval"),
                     polls_before_close=4, final_status="REJECTED")
    good = FakeHandle(id="task-good", candidate_sha=SHA_B, polls_before_close=4)
    code = asyncio.run(launcher._follow(None, [bad, good], "owner-operator", tmp_path))
    assert code == 0
    assert len(bad.updates) == 1 and len(good.updates) == 1
    assert good.updates[0].candidate_sha == SHA_B
