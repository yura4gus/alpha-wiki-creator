"""Regression tests for batch cancellation terminal-state verification.

Covers the PR run 52777411665 failure where `cancel_batch` returned a stale
RUNNING Temporal status after the durable BATCH_CANCELED receipt was already
written: the receipt is written inside the final activity, just before Temporal
records the workflow close event.
"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from temporalio.client import WorkflowFailureError
from temporalio.exceptions import CancelledError
from temporalio.worker import Worker

from agent_factory import receipts
from agent_factory.batch.activities import ALL as BATCH_ACTIVITIES
from agent_factory.batch.client import (
    BatchCancelError,
    BatchCancelTimeout,
    cancel_batch,
    start_batch,
)
from agent_factory.batch.manifest import compute_manifest_hash, load_job_spec
from agent_factory.batch.status import batch_status
from agent_factory.batch.util import sha256_file
from agent_factory.batch.workflow import BatchWorkflow

pytestmark = pytest.mark.asyncio(loop_scope="module")

SLOW = """\
import os, pathlib, time
pathlib.Path("slow.pid").write_text(str(os.getpid()))
time.sleep(30)
"""


def _write_receipt(state: Path, job_id: str, status: str = "BATCH_CANCELED") -> dict:
    workflow_id = f"batch-{job_id}"
    receipts.record(state, workflow_id, job_id, "manifest", {"job_id": job_id})
    return receipts.finalize(state, workflow_id, job_id, status)


def _described(name: str):
    return SimpleNamespace(status=SimpleNamespace(name=name))


class _FakeClient:
    def __init__(self, handle):
        self.handle = handle

    def get_workflow_handle(self, _workflow_id: str):
        return self.handle


class _RaceHandle:
    """Receipt is already terminal while Temporal still reports RUNNING."""

    def __init__(self, *, closed_status: str = "CANCELED",
                 closed_state: str = "BATCH_CANCELED", raises: bool = True):
        self.closed_status = closed_status
        self.closed_state = closed_state
        self.raises = raises
        self.cancel_called = 0
        self.result_started = asyncio.Event()
        self.closed = asyncio.Event()

    async def cancel(self) -> None:
        self.cancel_called += 1

    async def result(self):
        self.result_started.set()
        await self.closed.wait()
        if self.raises:
            raise WorkflowFailureError(cause=CancelledError("Workflow cancelled"))
        return None

    async def describe(self):
        return _described(self.closed_status if self.closed.is_set() else "RUNNING")

    async def query(self, _name):
        return self.closed_state if self.closed.is_set() else "UNIT_u1"


class _NeverClosingHandle:
    def __init__(self) -> None:
        self.cancel_called = 0

    async def cancel(self) -> None:
        self.cancel_called += 1

    async def result(self):
        await asyncio.Event().wait()

    async def describe(self):
        return _described("RUNNING")

    async def query(self, _name):
        return "UNIT_u1"


class _HangingCancelHandle(_NeverClosingHandle):
    async def cancel(self) -> None:
        self.cancel_called += 1
        await asyncio.Event().wait()


class _ClosedHandle:
    def __init__(self, temporal: str, state: str, *, raises: bool = False) -> None:
        self.temporal = temporal
        self.state = state
        self.raises = raises

    async def cancel(self) -> None:
        return None

    async def result(self):
        if self.raises:
            raise WorkflowFailureError(cause=CancelledError("Workflow cancelled"))
        return None

    async def describe(self):
        return _described(self.temporal)

    async def query(self, _name):
        return self.state


@asynccontextmanager
async def batch_worker(server, queue: str):
    async with Worker(server.client, task_queue=queue, workflows=[BatchWorkflow],
                      activities=BATCH_ACTIVITIES, max_concurrent_activities=4):
        yield


def make_job(tmp_path: Path, job_id: str, queue: str) -> tuple[Path, Path]:
    workspace = tmp_path / f"ws-{job_id}"
    workspace.mkdir()
    script = workspace / "job.py"
    script.write_text(SLOW)
    manifest = {
        "job_id": job_id,
        "runner_id": "python",
        "workspace": str(workspace),
        "script": "job.py",
        "script_sha": sha256_file(script),
        "units": [{"unit_id": "u1", "outputs": ["out/result.json"],
                   "resource_limits": {"timeout_seconds": 30, "cpu_seconds": 30,
                                       "memory_mb": 1024, "output_bytes": 100000}}],
        "task_queue": queue,
        "heartbeat_timeout_seconds": 5,
        "retry_policy": {"max_attempts": 2, "initial_interval_seconds": 1},
    }
    manifest["manifest_hash"] = compute_manifest_hash(manifest)
    path = tmp_path / f"{job_id}.json"
    path.write_text(json.dumps(manifest))
    return path, workspace


async def _wait_for_pid(workspace: Path) -> int:
    deadline = time.time() + 60
    while time.time() < deadline:
        if (workspace / "slow.pid").exists():
            return int((workspace / "slow.pid").read_text())
        await asyncio.sleep(0.1)
    raise AssertionError("slow batch unit never started")


async def test_cancel_batch_waits_for_workflow_close_before_reporting_canceled(dirs):
    """The durable receipt can exist before the workflow close event is recorded."""
    _work, state = dirs
    _write_receipt(state, "cancel-race")
    handle = _RaceHandle()
    task = asyncio.create_task(cancel_batch(_FakeClient(handle), "cancel-race", timeout=5))
    await asyncio.wait_for(handle.result_started.wait(), timeout=2)
    assert not task.done(), "cancel_batch returned while Temporal still reported RUNNING"
    handle.closed.set()
    status = await asyncio.wait_for(task, timeout=2)
    assert handle.cancel_called == 1
    assert status["error"] == ""
    assert status["temporal_status"] == "CANCELED"
    assert status["receipt_status"] == "BATCH_CANCELED"
    assert status["state"] == "BATCH_CANCELED"


async def test_batch_status_settles_receipt_before_returning_stale_running(dirs):
    """Read-only status waits for close instead of projecting receipt/RUNNING mix."""
    _work, state = dirs
    _write_receipt(state, "status-race", "BATCH_SUCCESS")
    handle = _RaceHandle(closed_status="COMPLETED", closed_state="BATCH_SUCCESS",
                         raises=False)
    task = asyncio.create_task(batch_status(_FakeClient(handle), "status-race"))
    await asyncio.wait_for(handle.result_started.wait(), timeout=2)
    assert not task.done()
    handle.closed.set()
    status = await asyncio.wait_for(task, timeout=2)
    assert status["error"] == ""
    assert status["temporal_status"] == "COMPLETED"
    assert status["receipt_status"] == "BATCH_SUCCESS"
    assert status["state"] == "BATCH_SUCCESS"


async def test_cancel_batch_timeout_raises_bounded_instead_of_returning_running(dirs):
    _work, _state = dirs
    handle = _NeverClosingHandle()
    loop = asyncio.get_running_loop()
    started = loop.time()
    with pytest.raises(BatchCancelTimeout) as info:
        await cancel_batch(_FakeClient(handle), "never-closes", timeout=0.05)
    assert loop.time() - started < 2.0
    assert "did not close" in str(info.value)
    assert handle.cancel_called == 1


async def test_cancel_batch_cancel_rpc_timeout_is_bounded(dirs):
    _work, _state = dirs
    handle = _HangingCancelHandle()
    loop = asyncio.get_running_loop()
    started = loop.time()
    with pytest.raises(BatchCancelTimeout, match="not acknowledged"):
        await cancel_batch(_FakeClient(handle), "never-acks", timeout=0.05)
    assert loop.time() - started < 2.0
    assert handle.cancel_called == 1


async def test_cancel_batch_rejects_missing_or_corrupt_receipt(dirs):
    _work, state = dirs
    handle = _ClosedHandle("CANCELED", "BATCH_CANCELED", raises=True)
    with pytest.raises(BatchCancelError, match="durable receipt is missing"):
        await cancel_batch(_FakeClient(handle), "missing-receipt", timeout=1)

    _write_receipt(state, "bad-receipt")
    path = receipts.receipt_path(state, "batch-bad-receipt")
    document = json.loads(path.read_text())
    document["digest"] = "0" * 64
    path.write_text(json.dumps(document))
    with pytest.raises(BatchCancelError, match="durable receipt is invalid"):
        await cancel_batch(_FakeClient(handle), "bad-receipt", timeout=1)


async def test_cancel_batch_does_not_accept_completed_workflow(dirs):
    _work, state = dirs
    _write_receipt(state, "completed", "BATCH_SUCCESS")
    handle = _ClosedHandle("COMPLETED", "BATCH_SUCCESS")
    with pytest.raises(BatchCancelError, match="temporal_status='COMPLETED'"):
        await cancel_batch(_FakeClient(handle), "completed", timeout=1)


async def test_repeat_cancel_is_idempotent_and_receipt_stays_frozen(env, dirs, queue, tmp_path):
    _work, state = dirs
    path, workspace = make_job(tmp_path, "cancel-idem", queue)
    spec = load_job_spec(path)
    async with batch_worker(env, queue):
        await start_batch(env.client, spec)
        await _wait_for_pid(workspace)
        first = await cancel_batch(env.client, "cancel-idem", timeout=30)
        assert first["error"] == ""
        assert first["temporal_status"] == "CANCELED"
        assert first["receipt_status"] == "BATCH_CANCELED"
        assert first["state"] == "BATCH_CANCELED"
        receipt_path = receipts.receipt_path(state, "batch-cancel-idem")
        frozen = receipt_path.read_bytes()
        document = json.loads(frozen)
        assert receipts.validate(document) == []
        assert first["receipt_digest"] == document["digest"]

        second = await cancel_batch(env.client, "cancel-idem", timeout=30)
        assert second["error"] == ""
        assert second["temporal_status"] == "CANCELED"
        assert second["receipt_status"] == "BATCH_CANCELED"
        assert second["state"] == "BATCH_CANCELED"
        assert second["receipt_digest"] == first["receipt_digest"]
        assert receipt_path.read_bytes() == frozen


async def test_cancel_recovers_from_durable_receipt_after_worker_stops(
        env, dirs, queue, tmp_path):
    _work, state = dirs
    path, workspace = make_job(tmp_path, "cancel-recover", queue)
    spec = load_job_spec(path)
    async with batch_worker(env, queue):
        await start_batch(env.client, spec)
        await _wait_for_pid(workspace)
        first = await cancel_batch(env.client, "cancel-recover", timeout=30)
        assert first["receipt_status"] == "BATCH_CANCELED"

    # No worker is polling `queue` now. The workflow is already closed, so a
    # repeat cancel must recover the verified terminal state from history and
    # the durable receipt rather than needing a live state query.
    recovered = await cancel_batch(env.client, "cancel-recover", timeout=10)
    assert recovered["error"] == ""
    assert recovered["temporal_status"] == "CANCELED"
    assert recovered["receipt_status"] == "BATCH_CANCELED"
    assert recovered["state"] == "BATCH_CANCELED"
    assert recovered["receipt_digest"] == first["receipt_digest"]
    document = json.loads(
        receipts.receipt_path(state, "batch-cancel-recover").read_text())
    assert receipts.validate(document) == []
    assert recovered["receipt_digest"] == document["digest"]
