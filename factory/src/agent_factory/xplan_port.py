"""Application port contracts for xPlan transition planning.

Agent Factory defines the port; adapters (for example ``tools.xplan_planner``
or a test double) implement it without the factory importing monorepo tools.
"""
from __future__ import annotations

from typing import Any, Mapping, Protocol, runtime_checkable


@runtime_checkable
class TransitionPlanner(Protocol):
    """Read-only transition planner contract."""

    def plan_transition(self, binding: Mapping[str, Any], observed: Mapping[str, Any],
                        event: Mapping[str, Any]) -> Mapping[str, Any]:
        """Return a dry-run transition receipt for the pinned binding/observation."""
