"""One durable TaskWorkflow per task. Workflow ID: `task-<task_id>`.

State machine: pin -> context -> agent steps (checkpointed) -> tests -> review
-> [human approval] -> PR -> xPlan dry-run -> receipt. The workflow holds no
process while it waits for approval; worker loss is recovered by activity
heartbeat timeout plus checkpoint resume.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import asdict, replace
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, is_cancelled_exception

with workflow.unsafe.imports_passed_through():
    from . import activities as act
    from .models import (Decision, PRRequest, ReviewRequest, ReviewResult, TaskResult, TaskSpec,
                         is_adapter_actor, is_valid_sha40, load_role_policy, normalize_actor,
                         validate_role_assignment)

SHORT = dict(
    start_to_close_timeout=timedelta(minutes=2),
    retry_policy=RetryPolicy(initial_interval=timedelta(seconds=1), maximum_attempts=5),
)

# Replay compatibility: histories recorded before SoD enforcement do not contain
# this patch marker. workflow.patched() returns False for them, so legacy
# decisions/reviews (including Decision payloads without candidate_sha) replay
# under their original semantics and are never retroactively rejected. New
# histories record the marker and enforce identity+candidate-SHA binding.
SOD_PATCH_ID = "ad04b-sod-enforcement-v1"


def _author_identities(spec: TaskSpec) -> dict[str, str]:
    """Implementer/author identity fields from the existing TaskSpec contract."""
    identities: dict[str, str] = {}
    for field_name in ("agent_id", "role_id", "session_id", "run_id"):
        value = getattr(spec, field_name, None)
        if isinstance(value, str) and value.strip():
            identities[field_name] = value.strip()
    return identities


def _author_keys(identities: dict[str, str]) -> set[str]:
    return {normalize_actor(value) for value in identities.values() if normalize_actor(value)}


def _role_mode(spec: TaskSpec) -> bool:
    """V8 role-policy mode is enabled when the implementer role is declared."""
    return isinstance(spec.role_id, str) and bool(spec.role_id.strip())


@workflow.defn
class TaskWorkflow:
    def __init__(self) -> None:
        self._state = "PENDING"
        self._decision: Decision | None = None
        # Fail closed for direct callers; _run sets this from workflow.patched
        # so legacy histories without the marker keep their original semantics.
        self._sod_enforced = True
        self._reviewed_candidate = ""
        self._review_actor = ""
        self._review_role = ""
        self._review_verdict = ""
        self._approved_candidate = ""
        self._author_identities: dict[str, str] = {}
        self._role_policy: dict = {}
        self._v8_role_mode = False

    @workflow.query
    def state(self) -> str:
        return self._state

    @workflow.query
    def approval_context(self) -> dict:
        """Read-only binding the approval client/harness uses to target the candidate."""
        return {
            "state": self._state,
            "candidate_sha": self._reviewed_candidate,
            "reviewer": self._review_actor,
            "review_verdict": self._review_verdict,
        }

    @workflow.query
    def candidate_sha(self) -> str:
        return self._reviewed_candidate

    def _review_problem(self, spec: TaskSpec, verdict: ReviewResult,
                        checkpoint: str) -> str:
        """Return why a review verdict is not independent/exact-SHA bound, or ''."""
        policy = self._role_policy
        author_keys = _author_keys(self._author_identities)
        if self._v8_role_mode:
            if not isinstance(spec.agent_id, str) or not spec.agent_id.strip():
                return "implementer identity missing agent_id"
            ok, reason, _role = validate_role_assignment(
                policy, str(spec.role_id), "source_write", require_independent=False)
            if not ok:
                return f"implementer role invalid: {reason}"
        if not is_valid_sha40(checkpoint):
            return "missing exact candidate SHA"
        if spec.candidate_sha is not None:
            if not is_valid_sha40(spec.candidate_sha):
                return "TaskSpec.candidate_sha must be exact 40-hex SHA"
            if spec.candidate_sha != checkpoint:
                return (f"CANDIDATE_SHA_MISMATCH: TaskSpec.candidate_sha "
                        f"{spec.candidate_sha} != observed candidate {checkpoint}")
        if not is_valid_sha40(verdict.head_sha):
            return "review verdict missing exact candidate SHA"
        if verdict.head_sha != checkpoint:
            return (f"CANDIDATE_SHA_MISMATCH: review head_sha {verdict.head_sha} "
                    f"!= current candidate {checkpoint}")
        primary_actor = ""
        for candidate_actor in (verdict.actor_id, verdict.agent_id, verdict.reviewer):
            if isinstance(candidate_actor, str) and candidate_actor.strip():
                primary_actor = candidate_actor.strip()
                break
        if not primary_actor:
            return "review missing reviewer identity"
        structured_actor = any(
            isinstance(value, str) and value.strip()
            for value in (verdict.actor_id, verdict.agent_id, verdict.session_id,
                          verdict.run_id, verdict.role_id))
        review_actors = [primary_actor]
        for value in (verdict.session_id, verdict.run_id, verdict.reviewer):
            if isinstance(value, str) and value.strip():
                review_actors.append(value.strip())
        for actor in review_actors:
            if normalize_actor(actor) in author_keys:
                return f"self-review: reviewer {actor!r} is the implementation author"
        if self._v8_role_mode:
            role_candidate = (verdict.role_id.strip()
                              if isinstance(verdict.role_id, str) else "")
            if not role_candidate:
                for actor_value in (verdict.actor_id, verdict.agent_id):
                    roles = policy.get("roles") or {}
                    if isinstance(actor_value, str) and actor_value.strip() in roles:
                        role_candidate = actor_value.strip()
                        break
            if role_candidate:
                ok, reason, _role = validate_role_assignment(
                    policy, role_candidate, "review", require_independent=True)
                if not ok:
                    return f"reviewer role invalid: {reason}"
            elif structured_actor:
                # A structured actor was supplied without a mappable role.
                # Fail closed rather than guessing a role.
                return "reviewer role unmapped"
        return ""

    def _decision_problem(self, decision: Decision, expected_sha: str) -> str:
        """Return why a decision violates independence/exact-SHA binding, or ''."""
        actor = normalize_actor(decision.by)
        if not actor:
            return "decision needs an identified approver"
        if is_adapter_actor(decision.by):
            return "adapter/model label cannot act as approver"
        if not is_valid_sha40(expected_sha) or self._reviewed_candidate != expected_sha:
            return (f"stale decision: reviewed candidate "
                    f"{self._reviewed_candidate or '<missing>'} != current candidate "
                    f"{expected_sha or '<missing>'}")
        if self._review_verdict != "APPROVE":
            return f"latest review is {self._review_verdict or 'missing'}, not APPROVE"
        if not is_valid_sha40(decision.candidate_sha):
            return "decision needs exact candidate SHA (40-hex)"
        if decision.candidate_sha != expected_sha:
            return (f"CANDIDATE_SHA_MISMATCH: decision candidate_sha "
                    f"{decision.candidate_sha} != current candidate {expected_sha}")
        author_keys = _author_keys(self._author_identities)
        for value in (decision.by, decision.role_id, decision.agent_id,
                      decision.session_id, decision.run_id):
            key = normalize_actor(value)
            if key and key in author_keys:
                return f"self-approval: {value!r} is the implementation author"
        if self._v8_role_mode:
            roles = self._role_policy.get("roles") or {}
            actor_role = (decision.role_id.strip()
                          if isinstance(decision.role_id, str) else "")
            if not actor_role and isinstance(decision.by, str) and decision.by.strip() in roles:
                actor_role = decision.by.strip()
            if not actor_role:
                return f"approver role unmapped for actor {decision.by!r}"
            ok, reason, _role = validate_role_assignment(
                self._role_policy, actor_role, "review", require_independent=True)
            if not ok:
                return f"approver role invalid: {reason}"
        return ""

    def _policy_fields(self) -> dict:
        policy = self._role_policy if isinstance(self._role_policy, dict) else {}
        return {
            "roles_sha256": str(policy.get("roles_sha256") or ""),
            "model_registry_sha256": str(policy.get("model_registry_sha256") or ""),
            "role_policy_status": "AVAILABLE" if policy.get("available") else "UNAVAILABLE",
        }

    def _review_audit_data(self, spec: TaskSpec, verdict: ReviewResult,
                           checkpoint: str, problem: str) -> dict:
        author_keys = _author_keys(self._author_identities)
        primary_value = verdict.actor_id or verdict.agent_id or verdict.reviewer or ""
        primary = primary_value.strip() if isinstance(primary_value, str) else ""
        structured = any(isinstance(value, str) and value.strip() for value in (
            verdict.actor_id, verdict.agent_id, verdict.session_id, verdict.run_id,
            verdict.role_id))
        actor_keys = {normalize_actor(value) for value in (
            primary, verdict.actor_id, verdict.agent_id, verdict.session_id,
            verdict.run_id) if normalize_actor(value)}
        data = {
            "task_id": spec.task_id,
            "workflow_id": workflow.info().workflow_id,
            "actor": primary,
            "actor_role": verdict.role_id if isinstance(verdict.role_id, str) else "",
            "actor_agent_id": ((verdict.actor_id or verdict.agent_id)
                               if isinstance(verdict.actor_id or verdict.agent_id, str) else ""),
            "session_id": verdict.session_id if isinstance(verdict.session_id, str) else "",
            "run_id": verdict.run_id if isinstance(verdict.run_id, str) else "",
            "reviewer_label": verdict.reviewer if isinstance(verdict.reviewer, str) else "",
            "reviewer_identity_source": "structured" if structured else "adapter_label",
            "reviewer_identity_verified": structured,
            "independence_basis": ("structured_identity" if structured
                                   else "adapter_label_only"),
            "candidate_sha": verdict.head_sha,
            "expected_candidate_sha": checkpoint,
            "task_candidate_sha": (spec.candidate_sha
                                   if isinstance(spec.candidate_sha, str) else ""),
            "diff_sha256": verdict.diff_sha256,
            "prompt_sha256": verdict.prompt_sha256,
            "decision": verdict.verdict,
            "implementer_agent_id": spec.agent_id or "",
            "implementer_role_id": spec.role_id or "",
            "author_identities": sorted(author_keys),
            "independent": bool(primary) and not (actor_keys & author_keys),
            "status": "REJECTED" if problem else "ACCEPTED",
            "reason": problem,
        }
        data.update(self._policy_fields())
        return data

    def _approval_audit_data(self, spec: TaskSpec, decision: Decision,
                             checkpoint: str, verdict: ReviewResult,
                             problem: str, *, status: str = "") -> dict:
        author_keys = _author_keys(self._author_identities)
        roles = self._role_policy.get("roles") or {}
        actor_role = (decision.role_id.strip()
                      if isinstance(decision.role_id, str) else "")
        if not actor_role and isinstance(decision.by, str) and decision.by.strip() in roles:
            actor_role = decision.by.strip()
        decision_keys = {normalize_actor(value) for value in (
            decision.by, decision.agent_id, decision.session_id, decision.run_id,
            decision.role_id) if normalize_actor(value)}
        workflow_id = workflow.info().workflow_id
        data = {
            "task_id": spec.task_id,
            "workflow_id": workflow_id,
            "actor": decision.by,
            "actor_role": actor_role,
            "actor_agent_id": decision.agent_id if isinstance(decision.agent_id, str) else "",
            "session_id": decision.session_id if isinstance(decision.session_id, str) else "",
            "run_id": decision.run_id if isinstance(decision.run_id, str) else "",
            "candidate_sha": decision.candidate_sha,
            "reviewed_candidate_sha": self._reviewed_candidate,
            "expected_candidate_sha": checkpoint,
            "diff_sha256": verdict.diff_sha256,
            "decision": decision.verdict,
            "note": decision.note,
            "reviewer": verdict.reviewer,
            "reviewer_verdict": verdict.verdict,
            "implementer_agent_id": spec.agent_id or "",
            "implementer_role_id": spec.role_id or "",
            "author_identities": sorted(author_keys),
            "independent": (bool(normalize_actor(decision.by))
                            and not (decision_keys & author_keys)),
            "approval_key": {
                "task_id": spec.task_id,
                "workflow_id": workflow_id,
                "candidate_sha": checkpoint,
                "diff_sha256": verdict.diff_sha256,
            },
            "single_use": True,
            "status": status or ("REJECTED" if problem else "ACCEPTED"),
            "reason": problem,
        }
        data.update(self._policy_fields())
        return data

    @workflow.update
    async def decide(self, decision: Decision) -> str:
        if self._sod_enforced and not workflow.unsafe.is_replaying():
            problem = self._decision_problem(decision, self._reviewed_candidate)
            if problem:
                raise ValueError(problem)
            if self._decision is not None:
                raise ValueError("decision already recorded")
        self._decision = decision
        return f"{decision.verdict} recorded"

    @decide.validator
    def _check_decision(self, decision: Decision) -> None:
        if self._state != "AWAITING_APPROVAL":
            raise ValueError(f"task is {self._state}, not awaiting approval")
        if decision.verdict not in ("approve", "reject"):
            raise ValueError("verdict must be approve or reject")
        if not isinstance(decision.by, str) or not normalize_actor(decision.by):
            raise ValueError("decision needs an identified approver")
        if self._decision is not None:
            raise ValueError("decision already recorded")
        if self._sod_enforced:
            problem = self._decision_problem(decision, self._reviewed_candidate)
            if problem:
                raise ValueError(problem)

    async def _rec(self, key: str, data: dict, metrics: dict | None = None) -> None:
        await workflow.execute_activity(
            act.record_step, args=[key, json.dumps(data, sort_keys=True),
                                   json.dumps(metrics) if metrics else ""], **SHORT)

    async def _finish(self, spec: TaskSpec, status: str, result: TaskResult) -> TaskResult:
        self._state = status
        await workflow.execute_activity(act.cleanup_worktree, spec, **SHORT)
        receipt = await workflow.execute_activity(act.finalize_receipt, status, **SHORT)
        result.status = status
        result.receipt_path, result.receipt_digest = receipt["path"], receipt["digest"]
        return result

    @workflow.run
    async def run(self, spec: TaskSpec) -> TaskResult:
        result = TaskResult(status="RUNNING")
        try:
            return await self._run(spec, result)
        except (asyncio.CancelledError, ActivityError) as exc:
            if is_cancelled_exception(exc):  # also when cancel surfaces through a running activity
                await self._rec("canceled", {"at_state": self._state})
                await self._finish(spec, "CANCELED", result)
                raise
            cause = exc.cause
            result.error = f"{exc.activity_type}: {type(cause).__name__}: {cause}"[:500]
            await self._rec("failure", {"activity": exc.activity_type,
                                        "cause": type(cause).__name__})
            return await self._finish(spec, "FAILED", result)

    async def _run(self, spec: TaskSpec, result: TaskResult) -> TaskResult:
        # A patch marker preserves replay of pre-enforcement histories while
        # enforcing the SoD contract on every workflow started with this build.
        self._sod_enforced = workflow.patched(SOD_PATCH_ID)
        self._author_identities = _author_identities(spec)
        self._v8_role_mode = _role_mode(spec)
        self._role_policy = load_role_policy(spec) if self._sod_enforced else {}
        if (self._sod_enforced and spec.candidate_sha is not None
                and not is_valid_sha40(spec.candidate_sha)):
            result.error = "TaskSpec.candidate_sha must be exact 40-hex SHA"
            return await self._finish(spec, "BLOCKED_REVIEW", result)
        self._state = "PINNING"
        base = await workflow.execute_activity(act.pin_snapshot, spec, **SHORT)
        result.base_sha = base
        await self._rec("pinned", {"base_sha": base, "base_ref": spec.base_ref})

        self._state = "CONTEXT"
        ctx = await workflow.execute_activity(act.build_context, args=[spec, base], **SHORT)
        # Pre-V6 history compatibility: old ContextResult payloads lack
        # binding_receipt and keep the exact legacy {"sources": ...} entry.
        binding_receipt = getattr(ctx, "binding_receipt", None)
        context_entry = {"sources": ctx.sources}
        if binding_receipt:
            context_entry["binding"] = binding_receipt
            result.context_binding = binding_receipt
        await self._rec("context", context_entry)

        if spec.model_policy is not None:
            # Conditional activity keeps legacy TaskWorkflow histories replay-compatible.
            routing = await workflow.execute_activity(act.resolve_model_routing, spec, **SHORT)
            summary = {key: value for key, value in routing.items()
                       if key not in {"routed_agent_steps", "routed_review_model"}}
            await self._rec("model_routing", summary)
            spec = replace(spec, agent_steps=routing["routed_agent_steps"],
                           review_model=routing["routed_review_model"])

        checkpoint = base
        for index in range(len(spec.agent_steps)):
            self._state = f"AGENT_STEP_{index}"
            step = await workflow.execute_activity(
                act.agent_step, args=[spec, index, checkpoint, ctx.text],
                start_to_close_timeout=timedelta(seconds=spec.max_step_seconds),
                heartbeat_timeout=timedelta(seconds=spec.heartbeat_timeout_seconds),
                retry_policy=RetryPolicy(
                    initial_interval=timedelta(seconds=1), maximum_attempts=spec.max_attempts,
                    non_retryable_error_types=["OwnershipViolation"]),
                cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED)
            checkpoint = step.sha
            await self._rec(f"step-{index}", {"sha": step.sha, "changed": step.changed},
                            {"seconds": round(step.seconds, 2), "reused": step.reused,
                             "exit_code": step.exit_code, "telemetry": step.usage})
        result.head_sha = checkpoint

        self._state = "TESTING"
        tests = await workflow.execute_activity(
            act.run_tests, args=[spec, checkpoint],
            start_to_close_timeout=timedelta(seconds=spec.test_timeout_seconds + 30),
            heartbeat_timeout=timedelta(seconds=spec.heartbeat_timeout_seconds),
            retry_policy=RetryPolicy(maximum_attempts=2))
        await self._rec("tests", {"passed": tests.passed, "exit_code": tests.exit_code},
                        {"seconds": round(tests.seconds, 2)})
        if not tests.passed:
            result.error = tests.log_tail[-300:]
            return await self._finish(spec, "FAILED_TESTS", result)

        self._state = "REVIEW"
        evidence = await workflow.execute_activity(act.collect_evidence, spec, **SHORT)
        await self._rec("evidence", {"status": evidence.status, "sources": evidence.sources,
                                     "note": evidence.note})
        context_text = ctx.text
        if evidence.refs:
            context_text += "\n\n## External evidence (read-only)\n" + "\n".join(
                f"- {ref}" for ref in evidence.refs)
        verdict = await workflow.execute_activity(
            act.review, args=[spec, ReviewRequest(base, checkpoint, context_text, tests.passed,
                                                  tests.log_tail)],
            start_to_close_timeout=timedelta(minutes=5),
            retry_policy=RetryPolicy(maximum_attempts=3))
        result.review = asdict(verdict)
        review_data = dict(result.review)
        review_usage = review_data.pop("telemetry", {})
        result.review.pop("telemetry", None)
        # Keep the legacy review entry shape byte-identical for old-history replay.
        for optional_field in ("actor_id", "agent_id", "role_id", "session_id", "run_id"):
            if not review_data.get(optional_field):
                review_data.pop(optional_field, None)
        await self._rec("review", review_data,
                        {"telemetry": review_usage} if review_usage else None)
        if self._sod_enforced:
            review_problem = self._review_problem(spec, verdict, checkpoint)
            await self._rec("review_audit",
                            self._review_audit_data(spec, verdict, checkpoint, review_problem))
            if review_problem:
                result.error = f"review rejected: {review_problem}"[:500]
                return await self._finish(spec, "BLOCKED_REVIEW", result)
        self._reviewed_candidate = checkpoint
        review_primary = verdict.actor_id or verdict.agent_id or verdict.reviewer or ""
        self._review_actor = (review_primary.strip()
                              if isinstance(review_primary, str) else "")
        self._review_role = verdict.role_id if isinstance(verdict.role_id, str) else ""
        self._review_verdict = verdict.verdict
        evidence_refs = [f"receipt:{workflow.info().workflow_id}", f"commit:{checkpoint}",
                         *evidence.refs]
        if verdict.diff_sha256:
            evidence_refs.append(f"diff:sha256:{verdict.diff_sha256}")
        if verdict.verdict == "BLOCKED":
            result.error = verdict.findings
            return await self._finish(spec, "BLOCKED_REVIEW", result)
        if verdict.verdict == "CHANGES":
            plan = await workflow.execute_activity(
                act.reconcile_dry_run, args=[spec, "rework", checkpoint, evidence_refs,
                                             verdict.findings], **SHORT)
            await self._rec("xplan_dry_run", plan)
            result.error = verdict.findings
            return await self._finish(spec, "CHANGES_REQUESTED", result)
        if verdict.verdict != "APPROVE":
            result.error = f"unknown review verdict {verdict.verdict!r}; refusing to ship"
            return await self._finish(spec, "BLOCKED_REVIEW", result)

        if spec.require_approval:
            self._state = "AWAITING_APPROVAL"
            try:
                await workflow.wait_condition(
                    lambda: self._decision is not None,
                    timeout=timedelta(seconds=spec.approval_timeout_seconds))
            except asyncio.TimeoutError:
                await self._rec("approval", {"verdict": "timeout"})
                return await self._finish(spec, "APPROVAL_TIMEOUT", result)
            decision = self._decision
            await self._rec("approval", {"verdict": decision.verdict, "by": decision.by,
                                         "note": decision.note})
            if self._sod_enforced:
                approval_problem = self._decision_problem(decision, checkpoint)
                await self._rec("approval_audit", self._approval_audit_data(
                    spec, decision, checkpoint, verdict, approval_problem))
                if approval_problem:
                    result.error = f"approval rejected: {approval_problem}"[:500]
                    return await self._finish(spec, "REJECTED", result)
                self._approved_candidate = decision.candidate_sha
            if decision.verdict == "reject":
                return await self._finish(spec, "REJECTED", result)

        if spec.require_approval and self._sod_enforced:
            # A new commit after review/approval invalidates prior applicability.
            if verdict.head_sha != checkpoint or self._approved_candidate != checkpoint:
                reason = (f"candidate changed after approval: approved "
                          f"{self._approved_candidate or '<none>'}, current {checkpoint}")
                await self._rec("approval_audit", self._approval_audit_data(
                    spec, decision, checkpoint, verdict, reason, status="INVALIDATED"))
                result.error = f"approval invalidated: {reason}"[:500]
                return await self._finish(spec, "REJECTED", result)

        self._state = "OPENING_PR"
        pr = await workflow.execute_activity(
            act.open_pr, args=[spec, PRRequest(checkpoint, verdict.findings)], **SHORT)
        result.pr = pr
        await self._rec("pr", {"head": pr["head"], "head_sha": checkpoint}, {"number": pr.get("number")})

        plan = await workflow.execute_activity(
            act.reconcile_dry_run, args=[spec, "worker_finished", checkpoint, evidence_refs, ""], **SHORT)
        await self._rec("xplan_dry_run", plan)
        return await self._finish(spec, "PR_OPEN", result)
