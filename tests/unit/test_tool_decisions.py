"""Tests for V7-A02 evidence-bound tool decision register and validator (stdlib only)."""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools import tool_decisions as td

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "contracts" / "tool-decision.schema.json"
REGISTER_PATH = ROOT / "governance" / "tool-decisions.json"
FIXTURE_RAW = ROOT / "tests" / "fixtures" / "tool_decisions" / "raw_benchmark"
REAL_RAW = Path("/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/bench-x2b-69-20261223")
ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "GIT_OPTIONAL_LOCKS": "0"}


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _codes(report: dict) -> set[str]:
    return {item["code"] for item in report["errors"]}


def _entry_index(register: dict, tool_id: str) -> int:
    for index, entry in enumerate(register["entries"]):
        if entry["tool_id"] == tool_id:
            return index
    raise AssertionError(f"missing entry {tool_id}")


class ToolDecisionSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = _load(SCHEMA_PATH)
        cls.register = _load(REGISTER_PATH)

    def test_schema_is_draft_2020_12_with_local_defs(self) -> None:
        schema = self.schema
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(schema["$id"], "https://alpha-wiki.local/contracts/tool-decision.schema.json")
        self.assertEqual(schema["properties"]["schema"]["const"], td.SCHEMA_ID)
        self.assertEqual(schema["properties"]["decision_enum"]["const"], list(td.DECISIONS))
        self.assertEqual(schema["properties"]["version"]["const"], 1)
        self.assertIn("$defs", schema)
        self.assertIn("arm_facts", schema["$defs"])
        self.assertIn("benchmark_basis", schema["$defs"])
        self.assertIn("entry", schema["$defs"])

        def walk(node):
            if isinstance(node, dict):
                if "$ref" in node:
                    ref = node["$ref"]
                    self.assertTrue(ref.startswith("#/$defs/"), ref)
                    self.assertIn(ref.removeprefix("#/$defs/"), schema["$defs"])
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(schema)

    def test_entry_schema_requires_decision_evidence_cost_and_owner_fields(self) -> None:
        required = set(self.schema["$defs"]["entry"]["required"])
        for field in (
            "tool_id", "name", "category", "mandatory", "decision", "rationale",
            "conditions", "benchmark_evidence_refs", "capability_quality_evidence_refs",
            "cost_overhead_evidence", "owner", "review_trigger", "residual_risk", "limitations",
        ):
            self.assertIn(field, required)
        self.assertEqual(self.schema["$defs"]["decision"]["enum"], list(td.DECISIONS))
        self.assertEqual(set(self.schema["$defs"]["category"]["enum"]), set(td.CATEGORIES))

    def test_real_register_validates_against_fixture_raw_benchmark(self) -> None:
        report = td.validate_register(self.register, self.schema, repo_root=ROOT,
                                      benchmark_root=FIXTURE_RAW)
        self.assertTrue(report["valid"], report["errors"])
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["warnings"], [])
        self.assertEqual(report["summary"], self.register["summary"])
        self.assertGreaterEqual(report["summary"]["total_entries"], 20)
        self.assertGreaterEqual(report["summary"]["mandatory_controls"], 8)

    @unittest.skipUnless(REAL_RAW.is_dir(), "real benchmark evidence root is ephemeral")
    def test_real_register_matches_actual_raw_benchmark(self) -> None:
        report = td.validate_register(self.register, self.schema, repo_root=ROOT,
                                      benchmark_root=REAL_RAW)
        self.assertTrue(report["valid"], report["errors"])

    def test_decision_enum_exact_and_summary_counts(self) -> None:
        self.assertEqual(tuple(self.register["decision_enum"]), td.DECISIONS)
        self.assertEqual(self.register["decision_enum"], ["KEEP", "OPTIONAL", "OPTIMIZE", "CONSOLIDATE", "REMOVE"])
        for entry in self.register["entries"]:
            self.assertIn(entry["decision"], td.DECISIONS)
            self.assertIn(entry["category"], td.CATEGORIES)
        self.assertEqual(td.compute_summary(self.register), self.register["summary"])
        self.assertEqual(
            self.register["summary"]["by_decision"],
            {"KEEP": 20, "OPTIONAL": 7, "OPTIMIZE": 1, "CONSOLIDATE": 1, "REMOVE": 0},
        )
        self.assertEqual(self.register["summary"]["mandatory_controls"], 9)
        self.assertEqual(self.register["summary"]["mandatory_decisions"]["REMOVE"], 0)
        self.assertEqual(self.register["summary"]["mandatory_decisions"]["OPTIONAL"], 0)
        self.assertEqual(self.register["summary"]["mandatory_decisions"]["OPTIMIZE"], 1)

    def test_mandatory_controls_include_required_mechanisms(self) -> None:
        by_id = {entry["tool_id"]: entry for entry in self.register["entries"]}
        for tool_id in (
            "harness2_independent_acceptance",
            "quality_coverage_governance_gates",
            "security_secret_protection",
            "financial_invariant_controls",
            "database_migration_approval_writer_fencing",
            "exact_sha_evidence_and_acceptance_gate",
            "release_admission_and_production_authorization",
            "gitleaks_security_gate",
        ):
            self.assertIn(tool_id, by_id)
            self.assertTrue(by_id[tool_id]["mandatory"])
            self.assertEqual(by_id[tool_id]["category"], "mandatory_control")
            self.assertNotIn(by_id[tool_id]["decision"], ("REMOVE", "OPTIONAL"))

    def test_required_tool_coverage_and_optional_decisions(self) -> None:
        by_id = {entry["tool_id"]: entry for entry in self.register["entries"]}
        for tool_id in (
            "spannercg_optional_graph", "scip_direct_lookup", "openflowkit_discovery_architecture",
            "alpha_wiki_core_context_tools", "agent_factory_execution_components",
            "alphadev_analytics_native_telemetry", "xplan_task_authority_and_collaboration_integration",
            "alphadev_console_local_ux", "document_worker_knowledge_tools",
            "operator_dashboard_prototype", "gitleaks_security_gate",
        ):
            self.assertIn(tool_id, by_id)
        self.assertEqual(by_id["spannercg_optional_graph"]["decision"], "OPTIONAL")
        self.assertEqual(by_id["scip_direct_lookup"]["decision"], "OPTIONAL")
        self.assertEqual(by_id["openflowkit_discovery_architecture"]["decision"], "OPTIONAL")
        self.assertEqual(by_id["operator_dashboard_prototype"]["decision"], "CONSOLIDATE")
        self.assertEqual(by_id["gitleaks_security_gate"]["decision"], "OPTIMIZE")

    def test_evidence_refs_exist_and_provider_cost_is_unknown(self) -> None:
        for entry in self.register["entries"]:
            refs = (entry["benchmark_evidence_refs"] + entry["capability_quality_evidence_refs"]
                    + entry["cost_overhead_evidence"]["refs"])
            self.assertGreaterEqual(len(refs), 2, entry["tool_id"])
            for ref in refs:
                base = ROOT if ref["kind"] == "repo" else FIXTURE_RAW
                self.assertTrue((base / ref["path"]).is_file(), ref)
            cost = entry["cost_overhead_evidence"]
            self.assertEqual(cost["provider_cost_status"], "UNKNOWN", entry["tool_id"])
            self.assertIsNone(cost["provider_cost_usd"], entry["tool_id"])
        self.assertEqual(self.register["benchmark_basis"]["provider_cost_status"], "UNKNOWN")
        self.assertEqual(self.register["benchmark_basis"]["provider_cost_stored"], 0)
        self.assertEqual(self.register["benchmark_basis"]["arm_d"]["status"], "BLOCKED")

    def test_register_is_deterministic_canonical_json(self) -> None:
        expected = json.dumps(self.register, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
        self.assertEqual(REGISTER_PATH.read_text(encoding="utf-8"), expected)
        first = td.summarize(self.register)
        second = td.summarize(copy.deepcopy(self.register))
        self.assertEqual(first, second)
        self.assertEqual(first["summary"], self.register["summary"])
        self.assertEqual([row["tool_id"] for row in first["entries"]],
                         sorted(row["tool_id"] for row in first["entries"]))


class ToolDecisionValidatorNegativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = _load(SCHEMA_PATH)
        cls.base = _load(REGISTER_PATH)

    def validate(self, register: dict, *, benchmark_root: Path = FIXTURE_RAW) -> dict:
        return td.validate_register(register, self.schema, repo_root=ROOT, benchmark_root=benchmark_root)

    def test_mandatory_remove_and_optional_rejected(self) -> None:
        for decision in ("REMOVE", "OPTIONAL"):
            register = copy.deepcopy(self.base)
            idx = _entry_index(register, "financial_invariant_controls")
            register["entries"][idx]["decision"] = decision
            # Adjust stored summary so only the mandatory rule is exercised.
            register["summary"] = td.compute_summary(register)
            report = self.validate(register)
            self.assertFalse(report["valid"])
            self.assertIn("MANDATORY_DECISION_FORBIDDEN", _codes(report))

    def test_mandatory_control_category_requires_mandatory_flag(self) -> None:
        register = copy.deepcopy(self.base)
        idx = _entry_index(register, "security_secret_protection")
        register["entries"][idx]["mandatory"] = False
        register["summary"] = td.compute_summary(register)
        report = self.validate(register)
        self.assertIn("MANDATORY_CATEGORY_MISMATCH", _codes(report))

    def test_invalid_decision_enum_and_unknown_property_rejected(self) -> None:
        register = copy.deepcopy(self.base)
        idx = _entry_index(register, "operator_dashboard_prototype")
        register["entries"][idx]["decision"] = "MAYBE"
        register["entries"][idx]["unsupported_field"] = True
        report = self.validate(register)
        self.assertFalse(report["valid"])
        self.assertIn("SCHEMA_ENUM", _codes(report))
        self.assertIn("SCHEMA_ADDITIONAL_PROPERTY", _codes(report))

    def test_placeholder_rationale_and_missing_evidence_rejected(self) -> None:
        register = copy.deepcopy(self.base)
        idx = _entry_index(register, "prompt_library")
        register["entries"][idx]["rationale"] = "TODO"
        register["entries"][idx]["capability_quality_evidence_refs"] = []
        register["entries"][idx]["benchmark_evidence_refs"] = []
        register["entries"][idx]["cost_overhead_evidence"]["refs"] = []
        register["summary"] = td.compute_summary(register)
        report = self.validate(register)
        self.assertFalse(report["valid"])
        self.assertIn("RATIONALE_INSUFFICIENT", _codes(report))
        self.assertIn("DECISION_WITHOUT_EVIDENCE", _codes(report))

    def test_remove_requires_substantial_rationale_and_not_mandatory(self) -> None:
        register = copy.deepcopy(self.base)
        idx = _entry_index(register, "cmux_operator_view")
        register["entries"][idx]["decision"] = "REMOVE"
        register["entries"][idx]["rationale"] = "Not needed."
        register["summary"] = td.compute_summary(register)
        report = self.validate(register)
        self.assertIn("REMOVE_RATIONALE_INSUFFICIENT", _codes(report))
        self.assertFalse(report["valid"])

    def test_optional_and_optimize_conditions_rules(self) -> None:
        register = copy.deepcopy(self.base)
        idx = _entry_index(register, "openflowkit_discovery_architecture")
        register["entries"][idx]["conditions"] = []
        register["summary"] = td.compute_summary(register)
        report = self.validate(register)
        self.assertIn("CONDITIONS_REQUIRED", _codes(report))

        register = copy.deepcopy(self.base)
        idx = _entry_index(register, "gitleaks_security_gate")
        register["entries"][idx]["cost_overhead_evidence"]["status"] = "UNKNOWN"
        register["entries"][idx]["cost_overhead_evidence"]["refs"] = []
        register["summary"] = td.compute_summary(register)
        report = self.validate(register)
        self.assertIn("OPTIMIZE_WITHOUT_OVERHEAD_EVIDENCE", _codes(report))

        register = copy.deepcopy(self.base)
        idx = _entry_index(register, "document_worker_knowledge_tools")
        register["entries"][idx]["decision"] = "OPTIMIZE"
        register["entries"][idx]["cost_overhead_evidence"]["status"] = "UNKNOWN"
        register["summary"] = td.compute_summary(register)
        report = self.validate(register)
        self.assertIn("OPTIMIZE_WITHOUT_OVERHEAD_EVIDENCE", _codes(report))

    def test_unknown_provider_cost_must_be_null_not_zero(self) -> None:
        register = copy.deepcopy(self.base)
        idx = _entry_index(register, "alpha_wiki_core_context_tools")
        register["entries"][idx]["cost_overhead_evidence"]["provider_cost_usd"] = 0
        report = self.validate(register)
        self.assertIn("UNKNOWN_COST_MUST_BE_NULL", _codes(report))
        register2 = copy.deepcopy(self.base)
        register2["benchmark_basis"]["provider_cost_stored"] = 123
        report2 = self.validate(register2)
        self.assertIn("PROVIDER_COST_OVERCLAIM", _codes(report2))

    def test_missing_or_unsafe_evidence_ref_rejected(self) -> None:
        register = copy.deepcopy(self.base)
        idx = _entry_index(register, "scip_direct_lookup")
        register["entries"][idx]["capability_quality_evidence_refs"][0]["path"] = "docs/operations/DOES_NOT_EXIST.md"
        report = self.validate(register)
        self.assertIn("EVIDENCE_REF_MISSING", _codes(report))

        register = copy.deepcopy(self.base)
        idx = _entry_index(register, "scip_direct_lookup")
        register["entries"][idx]["capability_quality_evidence_refs"][0]["path"] = "/tmp/absolute.md"
        report = self.validate(register)
        self.assertIn("EVIDENCE_REF_UNSAFE_PATH", _codes(report))

    def test_raw_numbers_mismatch_rejected(self) -> None:
        # Arm wall time differs from comparison.json / session.
        register = copy.deepcopy(self.base)
        register["benchmark_basis"]["arms"]["arm-b"]["wall_seconds"] = 400.0
        report = self.validate(register)
        self.assertIn("RAW_BENCHMARK_MISMATCH", _codes(report))

        # Combined token sum differs.
        register = copy.deepcopy(self.base)
        register["benchmark_basis"]["arms"]["arm-a"]["combined_tokens"] = 999999
        report = self.validate(register)
        self.assertIn("RAW_BENCHMARK_MISMATCH", _codes(report))

        # Delta manipulation rejected.
        register = copy.deepcopy(self.base)
        register["benchmark_basis"]["computed_deltas_vs_arm_a_pct"]["arm-b"]["wall_seconds"] = 0.0
        report = self.validate(register)
        self.assertIn("RAW_BENCHMARK_MISMATCH", _codes(report))

        # Oracle/review manipulation rejected.
        register = copy.deepcopy(self.base)
        register["benchmark_basis"]["arms"]["arm-c"]["oracle_passed"] = 9
        register["benchmark_basis"]["oracle_summary"]["arm-c"] = "PASS 9/9"
        report = self.validate(register)
        self.assertIn("RAW_BENCHMARK_MISMATCH", _codes(report))
        self.assertIn("RAW_ORACLE_MISMATCH", _codes(report))

        register = copy.deepcopy(self.base)
        register["benchmark_basis"]["blind_review_summary"]["c1"] = "arm-a ACCEPT rank 2"
        report = self.validate(register)
        self.assertIn("RAW_BLIND_REVIEW_MISMATCH", _codes(report))

    def test_setup_overhead_mismatch_rejected(self) -> None:
        register = copy.deepcopy(self.base)
        register["benchmark_basis"]["setup_overhead"]["arm-b"]["first_fetch_seconds"] = 0.0
        report = self.validate(register)
        self.assertIn("RAW_SETUP_MISMATCH", _codes(report))

        register = copy.deepcopy(self.base)
        register["benchmark_basis"]["setup_overhead"]["arm-c"]["qualification_decision"] = "NATIVE_SCIP_QUALIFIED"
        report = self.validate(register)
        self.assertIn("RAW_SETUP_MISMATCH", _codes(report))

        register = copy.deepcopy(self.base)
        register["benchmark_basis"]["setup_overhead"]["amortized_if_charged_to_single_task"]["arm-c"]["total_wall_seconds"] = 356.845
        report = self.validate(register)
        self.assertIn("RAW_BENCHMARK_MISMATCH", _codes(report))

    def test_tampered_raw_fixture_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            copy_root = Path(temp) / "bench"
            shutil.copytree(FIXTURE_RAW, copy_root)
            comparison_path = copy_root / "BENCH-06" / "comparison.json"
            comparison = _load(comparison_path)
            comparison["arms"][1]["wall_seconds"] = 111.111
            comparison_path.write_text(json.dumps(comparison, indent=2), encoding="utf-8")
            report = self.validate(self.base, benchmark_root=copy_root)
            self.assertFalse(report["valid"])
            self.assertIn("RAW_BENCHMARK_MISMATCH", _codes(report))

    def test_summary_and_duplicate_id_mismatch_rejected(self) -> None:
        register = copy.deepcopy(self.base)
        register["summary"]["by_decision"]["KEEP"] += 1
        report = self.validate(register)
        self.assertIn("SUMMARY_MISMATCH", _codes(report))

        register = copy.deepcopy(self.base)
        register["entries"][1]["tool_id"] = register["entries"][0]["tool_id"]
        # Keep schema-valid and summary-tampered only for duplicate check.
        register["summary"] = td.compute_summary(register)
        report = self.validate(register)
        self.assertIn("DUPLICATE_TOOL_ID", _codes(report))


class ToolDecisionCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.register = _load(REGISTER_PATH)

    def run_cli(self, *args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "tools.tool_decisions", *args],
            cwd=str(cwd), env=ENV, capture_output=True, text=True, check=False,
        )

    def test_validate_cli_exit_zero_and_deterministic_json(self) -> None:
        args = ("validate", "--json", "--repo-root", str(ROOT), "--benchmark-root", str(FIXTURE_RAW))
        first = self.run_cli(*args)
        second = self.run_cli(*args)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, second.stdout)
        report = json.loads(first.stdout)
        self.assertEqual(report["status"], "PASS")
        self.assertTrue(report["valid"])
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["summary"], self.register["summary"])

    def test_validate_cli_actual_raw_root_if_present(self) -> None:
        if not REAL_RAW.is_dir():
            self.skipTest("real benchmark evidence root is ephemeral")
        result = self.run_cli("validate", "--json", "--repo-root", str(ROOT), "--benchmark-root", str(REAL_RAW))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(json.loads(result.stdout)["valid"])

    def test_summarize_cli_deterministic_json(self) -> None:
        first = self.run_cli("summarize", "--json", "--repo-root", str(ROOT))
        second = self.run_cli("summarize", "--json", "--repo-root", str(ROOT))
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, second.stdout)
        summary = json.loads(first.stdout)
        self.assertEqual(summary["schema"], td.SUMMARY_SCHEMA)
        self.assertEqual(summary["summary"], self.register["summary"])
        self.assertEqual(len(summary["entries"]), len(self.register["entries"]))

    def test_cli_exit_code_one_on_validation_failure_and_two_on_input_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            temp_path = Path(temp)
            bad_register = copy.deepcopy(self.register)
            bad_register["entries"][0]["decision"] = "REMOVE"
            bad_register["summary"] = td.compute_summary(bad_register)
            bad_path = temp_path / "bad-register.json"
            bad_path.write_text(json.dumps(bad_register, indent=2), encoding="utf-8")
            result = self.run_cli(
                "validate", "--json", "--repo-root", str(ROOT), "--register", str(bad_path),
                "--benchmark-root", str(FIXTURE_RAW),
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("MANDATORY_DECISION_FORBIDDEN", result.stdout)

            invalid_json = temp_path / "invalid.json"
            invalid_json.write_text("{not-json", encoding="utf-8")
            result = self.run_cli("validate", "--json", "--repo-root", str(ROOT), "--register", str(invalid_json))
            self.assertEqual(result.returncode, 2)
            self.assertIn("INPUT_ERROR", result.stdout)

            missing = self.run_cli("validate", "--json", "--repo-root", str(ROOT),
                                   "--register", str(temp_path / "missing.json"))
            self.assertEqual(missing.returncode, 2)

    def test_cli_missing_benchmark_root_is_validation_failure(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            register = copy.deepcopy(self.register)
            register["benchmark_basis"]["raw_evidence_root"] = str(Path(temp) / "absent")
            path = Path(temp) / "register.json"
            path.write_text(json.dumps(register, sort_keys=True, indent=2), encoding="utf-8")
            result = self.run_cli("validate", "--json", "--repo-root", str(ROOT), "--register", str(path))
            self.assertEqual(result.returncode, 1)
            self.assertIn("RAW_BENCHMARK_MISSING", result.stdout)


if __name__ == "__main__":
    unittest.main()
