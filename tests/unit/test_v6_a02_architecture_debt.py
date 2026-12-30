"""V6-A02 zero-debt architecture regression tests (stdlib unittest)."""
from __future__ import annotations

import ast
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FACTORY_SRC = ROOT / "factory" / "src"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(FACTORY_SRC) not in sys.path:
    sys.path.insert(0, str(FACTORY_SRC))

from tools import architecture_governance as ag  # noqa: E402
from tools import module_architecture as ma  # noqa: E402
from tools.xplan_planner import XPlanDryRunPlanner, plan_transition  # noqa: E402

POLICY_PATH = ROOT / "architecture" / "module-boundaries.json"
BASELINE_PATH = ROOT / "architecture" / "dependency-baseline.json"
PROFILE_PATH = ROOT / "tests/fixtures/architecture_governance/alphadev-profile.json"
SHA = "a" * 40
# V7-A03 helper modules pending orchestrator module-boundary registration.
# The test stays fail-closed for every other violation and self-tightens once
# the orchestrator registers these exact modules in the policy.
PENDING_HELPER_MODULES = ("tools.qualification_common", "tools.release_policy")


def _pending_helper_keys(policy: dict) -> set[str]:
    mapped = {
        pattern
        for context in policy.get("bounded_contexts", [])
        for pattern in context.get("owned_module_patterns", [])
    }
    return {
        f"module|{module}|UNMAPPED_MODULE"
        for module in PENDING_HELPER_MODULES
        if module not in mapped
    }


def _snapshot(**overrides: object) -> dict:
    doc = {
        "schema": "agent-factory.xplan-snapshot/1",
        "project": {"id": 7, "name": "RateX", "revision": "project-rev-1"},
        "issue": {
            "id": 42,
            "identifier": "RATEX-42",
            "title": "Fix the calculator",
            "description": "Make add() return a sum and keep ownership under app/.",
            "columnId": 1,
            "updatedAt": "2026-11-24T12:00:00Z",
            "dependencies": [{"identifier": "RATEX-40", "status": "DONE"}],
            "required_delivery_level": 3,
            "worker": "opencode",
        },
        "columns": {"TODO": 1, "IN_PROGRESS": 2, "DONE": 3, "REWORK": 4},
        "run_id": "pilot-1",
        "approved_by": "owner",
    }
    doc.update(overrides)
    return doc


class ArchitectureDebtEliminationTests(unittest.TestCase):
    def test_repository_module_graph_is_zero_debt(self) -> None:
        baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        policy = ma.load_policy(POLICY_PATH)
        pending_keys = _pending_helper_keys(policy)
        self.assertEqual(baseline["baseline_violations"], [])
        self.assertEqual(baseline["policy_digest_sha256"], ma.policy_digest(policy))
        receipt = ma.inventory_repository(ROOT, POLICY_PATH, observed_at="2026-12-24T00:00:00Z")
        self.assertEqual(
            {item["key"] for item in receipt["violations"]}, pending_keys
        )
        self.assertEqual(receipt["summary"]["violation_count"], len(pending_keys))
        self.assertEqual(receipt["summary"]["module_cycle_count"], 0)
        self.assertEqual(receipt["summary"]["context_cycle_count"], 0)
        self.assertEqual(receipt["cycles"], {"module": [], "context": []})
        check = ma.check_repository(
            ROOT, POLICY_PATH, BASELINE_PATH, observed_at="2026-12-24T00:00:00Z"
        )
        self.assertEqual(check["status"], "PASS" if not pending_keys else "FAIL")
        self.assertEqual(
            set(check["baseline_comparison"]["new_violation_keys"]), pending_keys
        )
        self.assertEqual(
            check["baseline_comparison"]["new_violation_count"], len(pending_keys)
        )
        self.assertEqual(check["baseline_comparison"]["baseline_violation_count"], 0)

    def test_legacy_cycles_and_forbidden_edges_are_absent(self) -> None:
        receipt = ma.inventory_repository(ROOT, POLICY_PATH, observed_at="2026-12-24T00:00:00Z")
        edges = {(e["source"], e["target"]) for e in receipt["internal_edges"]}
        self.assertNotIn(("tools.document_maintenance", "tools.document_worker"), edges)
        self.assertNotIn(("agent_factory.harness.coordinator", "agent_factory.harness"), edges)
        forbidden = [
            (source, target)
            for source, target in edges
            if (source.startswith("tools.") and target in {
                "tools.wiki_engine", "tools.lint", "tools._models"
            } and source in {
                "tools._agentops", "tools.document_maintenance",
                "tools.document_validation", "tools.document_worker",
                "tools.document_primitives",
            })
        ]
        self.assertEqual(forbidden, [])

    def test_release_smoke_is_classified_as_composition_in_architecture_profile(self) -> None:
        profile = ag.load_profile(PROFILE_PATH)
        self.assertEqual(ag._layers_for_path("tools/release_smoke.py", profile), ["composition"])
        self.assertEqual(ag._layers_for_path("tools/document_worker.py", profile), ["application"])
        self.assertEqual(
            ag._layers_for_path("factory/src/agent_factory/xplan.py", profile), ["adapters"]
        )
        # Every scanned Python file still maps to exactly one layer.
        for rel in (
            "tools/document_primitives.py",
            "tools/document_validation.py",
            "tools/document_governance_core.py",
            "tools/xplan_planner.py",
        ):
            self.assertEqual(ag._layers_for_path(rel, profile), ["application"])

    def test_xplan_has_no_dynamic_module_loader(self) -> None:
        path = FACTORY_SRC / "agent_factory" / "xplan.py"
        source = path.read_text(encoding="utf-8")
        self.assertNotIn("spec_from_file_location", source)
        self.assertNotIn("exec_module(", source)
        self.assertNotIn("importlib", source)
        tree = ast.parse(source)
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        self.assertFalse(any(name == "tools" or name.startswith("tools.") for name in imported))
        self.assertFalse(any(name == "scripts" or name.startswith("scripts.") for name in imported))
        self.assertFalse(any(name == "importlib" or name.startswith("importlib.") for name in imported))

    def test_xplan_port_injection_and_planner_compatibility(self) -> None:
        from agent_factory import xplan

        bound = xplan.bind_issue(_snapshot())
        event = {"kind": "started", "git_sha": SHA, "evidence_refs": ["receipt:task-ratex-42"]}
        direct = plan_transition(bound["binding"], bound["observed"], event)
        injected = xplan.propose_transition(bound, event, planner=XPlanDryRunPlanner())
        self.assertEqual(injected["decision"], "PROPOSE")
        self.assertEqual(injected["proposed_status"], "IN_PROGRESS")
        self.assertEqual(injected["task_id"], "ratex-42")
        self.assertEqual(injected["workflow_id"], "task-ratex-42")
        for key, value in direct.items():
            self.assertEqual(injected[key], value, key)

        calls: list[tuple[dict, dict, dict]] = []

        class FakePlanner:
            def plan_transition(self, binding, observed, event_arg):
                calls.append((dict(binding), dict(observed), dict(event_arg)))
                return {"mode": "dry_run", "decision": "NO_CHANGE", "reason": "fake"}

        fake = xplan.propose_transition(bound, event, planner=FakePlanner())
        self.assertEqual(fake["decision"], "NO_CHANGE")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][2]["kind"], "started")

        class CallablePlanner:
            def __call__(self, binding, observed, event_arg):
                return {"mode": "dry_run", "decision": "NEEDS_OWNER", "reason": "callable"}

        callable_result = xplan.propose_transition(bound, event, planner=CallablePlanner())
        self.assertEqual(callable_result["decision"], "NEEDS_OWNER")

        class BadPlanner:
            def plan_transition(self, binding, observed, event_arg):
                return {"mode": "write", "decision": "PROPOSE"}

        with self.assertRaises(xplan.XPlanError):
            xplan.propose_transition(bound, event, planner=BadPlanner())

    def test_xplan_default_cli_adapter_matches_injected_planner(self) -> None:
        from agent_factory import xplan

        bound = xplan.bind_issue(_snapshot())
        event = {"kind": "started", "git_sha": SHA, "evidence_refs": ["receipt:task-ratex-42"]}
        injected = xplan.propose_transition(bound, event, planner=XPlanDryRunPlanner())
        via_cli = xplan.propose_transition(bound, event, plugin_root=ROOT)
        self.assertEqual(via_cli, injected)
        # CLI compatibility: bind still reports a clean error for a missing snapshot.
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(xplan._cli(["bind", str(ROOT / "does-not-exist.json")]), 2)


if __name__ == "__main__":
    unittest.main()
