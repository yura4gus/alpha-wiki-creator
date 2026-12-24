"""Application port contracts for xPlan transition planning.

Agent Factory defines the port; adapters (for example ``tools.xplan_planner``
or a test double) implement it without the factory importing monorepo tools.
"""
from __future__ import annotations

import re
from typing import Any, Mapping, Protocol, runtime_checkable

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


def _is_int(value: Any) -> bool:
    return type(value) is int


def validate_transition_plan(result: Any) -> dict[str, Any]:
    """Validate and copy a transition planner receipt returned through the port.

    Required shape is intentionally minimal so small test doubles that return
    ``{"mode": "dry_run", "decision": ..., "reason": ...}`` remain valid; all
    full receipt fields are type-checked when present.
    """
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
        if key in result and result[key] is not None and not _is_int(result[key]):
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


@runtime_checkable
class TransitionPlanner(Protocol):
    """Read-only transition planner contract."""

    def plan_transition(self, binding: Mapping[str, Any], observed: Mapping[str, Any],
                        event: Mapping[str, Any]) -> Mapping[str, Any]:
        """Return a validated dry-run transition receipt for the pinned binding/observation."""
