"""Admission and cancellation helpers for `BatchWorkflow`."""

from __future__ import annotations

import asyncio
from pathlib import Path

from temporalio.client import Client, WorkflowFailureError, WorkflowHandle
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy

from .. import receipts
from ..config import Config
from .manifest import load_job_spec
from .models import BATCH_CANCELED, BatchJobSpec, workflow_id
from .status import batch_status, receipt_doc
from .workflow import BatchWorkflow

TERMINAL = {"BATCH_SUCCESS", "BATCH_FAILED", "BATCH_CANCELED"}


class BatchCancelError(RuntimeError):
    """The workflow closed without a verified BATCH_CANCELED state and receipt."""


class BatchCancelTimeout(TimeoutError):
    """Cancellation did not close the workflow within the caller's bound."""


async def start_batch(client: Client, spec: BatchJobSpec) -> WorkflowHandle:
    """Start exactly one workflow per job id; duplicates are rejected by Temporal."""
    return await client.start_workflow(
        BatchWorkflow.run, spec, id=workflow_id(spec.job_id), task_queue=spec.task_queue,
        id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
        id_conflict_policy=WorkflowIDConflictPolicy.FAIL)


async def submit(client: Client, manifest_path: str | Path) -> WorkflowHandle:
    return await start_batch(client, load_job_spec(manifest_path))


def _cancel_problems(status: dict, document: dict | None, job_id: str) -> list[str]:
    problems: list[str] = []
    if status.get("error"):
        problems.append(f"status error: {status['error']}")
    if status.get("temporal_status") != "CANCELED":
        problems.append(
            f"temporal_status={status.get('temporal_status')!r}, expected 'CANCELED'")
    if status.get("state") != BATCH_CANCELED:
        problems.append(f"state={status.get('state')!r}, expected {BATCH_CANCELED!r}")
    if status.get("receipt_status") != BATCH_CANCELED:
        problems.append(
            f"receipt_status={status.get('receipt_status')!r}, expected {BATCH_CANCELED!r}")
    if document is None:
        problems.append("durable receipt is missing")
    else:
        invalid = receipts.validate(document)
        if invalid:
            problems.append(f"durable receipt is invalid: {invalid}")
        if document.get("status") != BATCH_CANCELED:
            problems.append(f"durable receipt status={document.get('status')!r}")
        if document.get("workflow_id") != workflow_id(job_id):
            problems.append(
                f"durable receipt workflow_id={document.get('workflow_id')!r}")
        if document.get("task_id") != job_id:
            problems.append(f"durable receipt task_id={document.get('task_id')!r}")
        if status.get("receipt_digest") != document.get("digest"):
            problems.append("projected receipt digest does not match durable receipt")
    return problems


async def cancel_batch(client: Client, job_id: str, timeout: float = 30) -> dict:
    """Request cancellation and verify the durable BATCH_CANCELED terminal state.

    `handle.cancel()` only acknowledges the request; the workflow closes only after
    its cancellation handler has written the final receipt. Wait for Temporal's
    workflow close event (bounded by `timeout`), then verify both the CANCELED
    execution status and the validated durable receipt. Repeating the call on an
    already canceled workflow is idempotent; closing in any other state, timing
    out, or missing/invalid receipt raises instead of reporting success.
    """
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    handle = client.get_workflow_handle(workflow_id(job_id))

    def remaining() -> float:
        return max(0.0, deadline - loop.time())

    try:
        await asyncio.wait_for(handle.cancel(), timeout=remaining())
    except TimeoutError as exc:
        raise BatchCancelTimeout(
            f"cancel request for batch {job_id} was not acknowledged within {timeout}s"
        ) from exc
    try:
        await asyncio.wait_for(handle.result(), timeout=remaining())
    except WorkflowFailureError:
        pass  # canceled/failed workflows close with a failure; verify via status below
    except TimeoutError as exc:
        raise BatchCancelTimeout(
            f"batch {job_id} did not close within {timeout}s after cancellation request"
        ) from exc

    status = await batch_status(client, job_id, settle_timeout=0)
    document = receipt_doc(Config.from_env().state_dir, job_id)
    problems = _cancel_problems(status, document, job_id)
    if problems:
        raise BatchCancelError(
            f"batch {job_id} did not verify as {BATCH_CANCELED}: " + "; ".join(problems))
    return status


__all__ = ["BatchCancelError", "BatchCancelTimeout", "cancel_batch", "start_batch",
           "submit", "workflow_id"]
