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
    from . import telemetry
    from .models import (Decision, PRRequest, ReviewRequest, ReviewResult, TaskResult, TaskSpec,
                         is_adapter_actor, is_valid_sha40, normalize_actor,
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


_ACTOR_IDENTITY_FIELDS = ("agent_id", "session_id", "run_id")


def _clean_str(value: object) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else ""


def _author_identities(spec: TaskSpec) -> dict[str, str]:
    """Implementer/author actor identities (never role membership labels)."""
    identities: dict[str, str] = {}
    for field_name in _ACTOR_IDENTITY_FIELDS:
        value = _clean_str(getattr(spec, field_name, None))
        if value:
            identities[field_name] = value
    return identities


def _author_keys(identities: dict[str, str]) -> set[str]:
    """Normalized author actor keys; role_id is never an actor identity."""
    if not isinstance(identities, dict):
        return set()
    return {normalize_actor(identities[name]) for name in _ACTOR_IDENTITY_FIELDS
            if _clean_str(identities.get(name))}


def _review_session_id(verdict: ReviewResult) -> str:
    value = _clean_str(verdict.session_id)
    return value if value and value != telemetry.UNAVAILABLE else ""


def _primary_reviewer(verdict: ReviewResult) -> str:
    for value in (verdict.actor_id, verdict.agent_id, _review_session_id(verdict),
                  verdict.reviewer):
        cleaned = _clean_str(value)
        if cleaned and cleaned != telemetry.UNAVAILABLE:
            return cleaned
    return ""


def _review_actor_keys(verdict: ReviewResult, policy: dict) -> set[str]:
    """Reviewer actor identifiers for self-review comparison (never role_id)."""
    keys = {normalize_actor(value) for value in (
        verdict.actor_id, verdict.agent_id, _review_session_id(verdict), verdict.run_id)
        if _clean_str(value)}
    label = _clean_str(verdict.reviewer)
    roles = policy.get("roles") if isinstance(policy, dict) else {}
    known_roles = roles if isinstance(roles, dict) else {}
    if (label and not is_adapter_actor(label) and label not in known_roles
            and normalize_actor(label) != normalize_actor(verdict.role_id)):
        keys.add(normalize_actor(label))
    return keys


def _decision_actor_keys(decision: Decision) -> set[str]:
    """Approver actor identifiers for self-approval comparison (never role_id)."""
    return {normalize_actor(value) for value in (
        decision.by, decision.agent_id, decision.session_id, decision.run_id)
        if _clean_str(value)}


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
        policy = self._role_policy if isinstance(self._role_policy, dict) else {}
        author_keys = _author_keys(self._author_identities)
        role_review_required = self._v8_role_mode or bool(_clean_str(spec.reviewer_role_id))
        if role_review_required:
            if not author_keys:
                return "implementer identity missing (need agent_id, session_id, or run_id)"
            if self._v8_role_mode:
                ok, reason, _role = validate_role_assignment(
                    policy, str(spec.role_id or ""), "source_write", require_independent=False)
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
        primary_actor = _primary_reviewer(verdict)
        if not primary_actor:
            return "review missing reviewer identity"
        for actor_field in (verdict.actor_id, verdict.agent_id):
            if _clean_str(actor_field) and is_adapter_actor(actor_field):
                return (f"reviewer actor identity {actor_field.strip()!r} is an "
                        "adapter/model label, not a structured actor")
        overlap = _review_actor_keys(verdict, policy) & author_keys
        if overlap:
            return f"self-review: reviewer {sorted(overlap)[0]!r} is the implementation author"
        session_id = _review_session_id(verdict)
        non_adapter_actor = any(
            _clean_str(value) and not is_adapter_actor(value)
            for value in (verdict.actor_id, verdict.agent_id))
        has_structured_actor = bool(session_id or non_adapter_actor)
        role_candidate = _clean_str(verdict.role_id)
        if role_review_required:
            if (not has_structured_actor
                    or normalize_actor(verdict.reviewer) in {"stub", "stub-rule-based"}):
                return ("reviewer structured identity missing: role review requires a real "
                        "session_id or non-adapter actor_id/agent_id; stub-rule-based and "
                        "adapter-label-only reviews are not independent")
            if not role_candidate:
                return "reviewer role missing"
            ok, reason, _role = validate_role_assignment(
                policy, role_candidate, "review", require_independent=True)
            if not ok:
                return f"reviewer role invalid: {reason}"
            return ""
        if role_candidate:
            ok, reason, _role = validate_role_assignment(
                policy, role_candidate, "review", require_independent=True)
            if not ok:
                return f"reviewer role invalid: {reason}"
        if spec.reviewer == "stub":
            # Offline rule-based test reviewer in non-role mode only; audit fields
            # record deterministic_test_stub with reviewer_identity_verified=False.
            return ""
        if spec.reviewer == "opencode":
            if not session_id:
                return ("opencode reviewer session identity missing: structured session_id "
                        "is required to verify independence from the implementer")
            return ""
        return f"unsupported reviewer {spec.reviewer!r}"

    def _decision_problem(self, decision: Decision, expected_sha: str) -> str:
        """Return why a decision violates independence/exact-SHA binding, or ''."""
        actor = normalize_actor(decision.by)
        if not actor:
            return "decision needs an identified approver"
        if is_adapter_actor(decision.by):
            return "adapter/model label cannot act as approver"
        if _clean_str(decision.agent_id) and is_adapter_actor(decision.agent_id):
            return "approver agent_id cannot be an adapter/model label"
        author_keys = _author_keys(self._author_identities)
        if not author_keys:
            return ("implementer identity missing: an implementer agent_id, session_id, "
                    "or run_id is required before approval")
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
        overlap = _decision_actor_keys(decision) & author_keys
        if overlap:
            return f"self-approval: {sorted(overlap)[0]!r} is the implementation author"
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
        policy = self._role_policy if isinstance(self._role_policy, dict) else {}
        author_keys = _author_keys(self._author_identities)
        primary = _primary_reviewer(verdict)
        session_id = _review_session_id(verdict)
        adapter_actor_field = any(
            _clean_str(value) and is_adapter_actor(value)
            for value in (verdict.actor_id, verdict.agent_id))
        non_adapter_actor = any(
            _clean_str(value) and not is_adapter_actor(value)
            for value in (verdict.actor_id, verdict.agent_id))
        structured = bool(session_id or non_adapter_actor) and not adapter_actor_field
        if structured:
            source, basis = "structured", "structured_identity"
        elif spec.reviewer == "stub":
            source, basis = "deterministic_test_stub", "deterministic_test_stub"
        else:
            source, basis = "adapter_label", "adapter_label_only"
        actor_keys = _review_actor_keys(verdict, policy)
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
            "reviewer_identity_source": source,
            "reviewer_identity_verified": structured,
            "independence_basis": basis,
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
            "independent": bool(structured and primary and not (actor_keys & author_keys)),
            "status": "REJECTED" if problem else "ACCEPTED",
            "reason": problem,
        }
        data.update(self._policy_fields())
        return data

    def _approval_audit_data(self, spec: TaskSpec, decision: Decision,
                             checkpoint: str, verdict: ReviewResult,
                             problem: str, *, status: str = "") -> dict:
        author_keys = _author_keys(self._author_identities)
        policy = self._role_policy if isinstance(self._role_policy, dict) else {}
        roles = policy.get("roles") or {}
        actor_role = (decision.role_id.strip()
                      if isinstance(decision.role_id, str) else "")
        if not actor_role and isinstance(decision.by, str) and decision.by.strip() in roles:
            actor_role = decision.by.strip()
        decision_keys = _decision_actor_keys(decision)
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
                            and not is_adapter_actor(decision.by)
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
        self._role_policy = {}
        if self._sod_enforced:
            # Role policy is loaded inside a Temporal activity and recorded in
            # history; workflow code never reads agents/roles.json from disk.
            self._role_policy = await workflow.execute_activity(
                act.load_role_policy_activity, spec, **SHORT)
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
        self._review_actor = _primary_reviewer(verdict)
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
