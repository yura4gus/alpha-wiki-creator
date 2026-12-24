"""Read-only xPlan transition planner port implementation (stdlib only).

This module owns the deterministic dry-run transition decision without any CLI
dependency. ``tools.xplan_dry_run`` re-exports it behind the click CLI, and
Agent Factory adapters can either inject ``XPlanDryRunPlanner`` directly or
invoke this module through an explicit command contract.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Mapping

PLAN_DECISIONS = frozenset(
    {
        "NO_CHANGE",
        "PROPOSE",
        "GATE_PENDING",
        "SKIP_CONFLICT",
        "STALE_SHA",
        "NEEDS_OWNER",
        "REWORK",
    }
)
PLAN_REQUIRED_KEYS = ("mode", "decision", "reason")
PLAN_OPTIONAL_KEYS = frozenset(
    {
        "issue_id",
        "source_revision",
        "observed_revision",
        "git_sha",
        "run_id",
        "current_column_id",
        "proposed_column_id",
        "proposed_status",
        "worker",
        "evidence_refs",
    }
)
_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")


class TransitionPlanValidationError(ValueError):
    """A planner returned a receipt outside the TransitionPlanner contract."""


def validate_transition_plan(result: Any) -> dict[str, Any]:
    """Validate a transition planner receipt at the adapter boundary."""
    if not isinstance(result, Mapping):
        raise TransitionPlanValidationError("planner must return a mapping dry-run receipt")
    allowed = set(PLAN_REQUIRED_KEYS) | PLAN_OPTIONAL_KEYS
    unknown = sorted(set(result) - allowed)
    if unknown:
        raise TransitionPlanValidationError(
            "planner receipt has unknown field(s): " + ", ".join(str(item) for item in unknown)
        )
    for key in PLAN_REQUIRED_KEYS:
        if key not in result:
            raise TransitionPlanValidationError(f"planner receipt is missing required field {key!r}")
    if result.get("mode") != "dry_run":
        raise TransitionPlanValidationError("planner did not return a dry-run receipt")
    decision = result.get("decision")
    if not isinstance(decision, str) or decision not in PLAN_DECISIONS:
        raise TransitionPlanValidationError(
            f"planner decision must be one of {sorted(PLAN_DECISIONS)}, got {decision!r}"
        )
    if not isinstance(result.get("reason"), str):
        raise TransitionPlanValidationError("planner reason must be a string")
    for key in (
        "issue_id",
        "source_revision",
        "observed_revision",
        "run_id",
        "proposed_status",
        "worker",
    ):
        if key in result and result[key] is not None and not isinstance(result[key], str):
            raise TransitionPlanValidationError(f"planner {key} must be a string or null")
    if "git_sha" in result and result["git_sha"] is not None:
        if not isinstance(result["git_sha"], str) or not _SHA40_RE.fullmatch(result["git_sha"]):
            raise TransitionPlanValidationError("planner git_sha must be a 40-hex commit SHA or null")
    for key in ("current_column_id", "proposed_column_id"):
        if key in result and result[key] is not None and type(result[key]) is not int:
            raise TransitionPlanValidationError(f"planner {key} must be an integer or null")
    if "evidence_refs" in result:
        refs = result["evidence_refs"]
        if not isinstance(refs, list) or any(
            not isinstance(item, str) or not item.strip() for item in refs
        ):
            raise TransitionPlanValidationError(
                "planner evidence_refs must be a list of non-empty strings"
            )
    return dict(result)


def plan_transition(binding: dict, observed: dict, event: dict) -> dict:
    """Compare a pinned issue and SHA with the current observations."""
    pinned = binding["issue"]
    columns = binding["columns"]
    for issue in (pinned, observed):
        if not issue["updatedAt"] or type(issue["columnId"]) is not int:
            raise ValueError("an observed issue needs updatedAt and a numeric columnId")
    if any(observed[key] != pinned[key] for key in ("id", "identifier")):
        raise ValueError("readback does not match the bound issue")
    git_sha = event["git_sha"]
    if not re.fullmatch(r"[0-9a-f]{40}", git_sha):
        raise ValueError("git_sha must be a full commit SHA")
    current = observed["columnId"]
    refs = event.get("evidence_refs", [])
    if not isinstance(refs, list) or any(not isinstance(ref, str) or not ref.strip() for ref in refs):
        raise ValueError("evidence_refs must contain nonempty reference strings")

    receipt = {
        "issue_id": pinned["identifier"],
        "source_revision": pinned["updatedAt"],
        "observed_revision": observed["updatedAt"],
        "git_sha": git_sha,
        "run_id": binding["run_id"],
        "current_column_id": current,
        "proposed_column_id": None,
        "proposed_status": None,
        "worker": None,
        "reason": None,
        "evidence_refs": refs,
        "mode": "dry_run",
    }

    def result(decision: str, reason: str, status: str | None = None,
               column: int | None = None, worker: str | None = None) -> dict:
        return {**receipt, "decision": decision, "reason": reason, "proposed_status": status,
                "proposed_column_id": column, "worker": worker}

    if (observed["updatedAt"], current) != (pinned["updatedAt"], pinned["columnId"]):
        return result("SKIP_CONFLICT", "issue changed after the binding was captured")
    if current not in columns.values():
        raise ValueError("current column is missing from the xPlan column map")

    kind = event["kind"]
    review = event.get("review") or {}
    if kind in {"rework", "accepted"} and review.get("git_sha") not in (None, git_sha):
        return result("STALE_SHA", "review does not cover the current Git revision")

    if kind in {"worker_finished", "tests_passed"}:
        return result("NO_CHANGE", "worker and test receipts do not satisfy the delivery gate")
    if kind == "needs_owner":
        if not event.get("question"):
            raise ValueError("needs_owner requires a specific question")
        return result("NEEDS_OWNER", event["question"], "NEEDS_OWNER")
    if kind == "rework":
        findings = review.get("findings")
        if not findings or not binding.get("worker") or review.get("git_sha") != git_sha:
            raise ValueError("rework requires review findings and a bound worker")
        return result("REWORK", findings, "REWORK", worker=binding["worker"])
    if kind == "started":
        status = "IN_PROGRESS"
    elif kind == "accepted":
        required = binding["required_delivery_level"]
        verified = event.get("verified_delivery_level")
        if type(required) is not int or required not in range(1, 7):
            raise ValueError("required_delivery_level must be 1 through 6")
        if (type(verified) is not int or not required <= verified <= 6
                or review.get("git_sha") != git_sha or review.get("verdict") != "ACCEPT"
                or not review.get("evidence_ref")
                or not receipt["evidence_refs"]):
            return result("GATE_PENDING", "required evidence or review is missing")
        status = "DONE"
    else:
        raise ValueError(f"unknown lifecycle event: {kind}")

    target = columns[status]
    if current == target:
        return result("NO_CHANGE", "the issue is already in the proposed column")
    if current in (columns["DONE"], columns.get("CANCELED")):
        return result("GATE_PENDING", "a terminal issue requires an explicit reopen")
    return result("PROPOSE", kind, status, target)


class XPlanDryRunPlanner:
    """Adapter implementing the Agent Factory transition planner port."""

    def plan_transition(self, binding: Mapping[str, Any], observed: Mapping[str, Any],
                        event: Mapping[str, Any]) -> dict:
        return validate_transition_plan(
            plan_transition(dict(binding), dict(observed), dict(event))
        )


def main(argv: list[str] | None = None) -> int:
    """Explicit command-line adapter contract: input JSON path -> receipt JSON."""
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: python -m tools.xplan_planner <input-file>", file=sys.stderr)
        return 2
    try:
        data = json.loads(Path(args[0]).read_text())
        receipt = validate_transition_plan(plan_transition(data["binding"], data["observed"], data["event"]))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
