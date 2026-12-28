"""V7-A03 residual SOLID remediation tests: shared helpers, policy port, planner shape."""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
FACTORY_SRC = ROOT / "factory" / "src"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(FACTORY_SRC) not in sys.path:
    sys.path.insert(0, str(FACTORY_SRC))

from agent_factory import xplan_port  # noqa: E402
from tools import architecture_qualification as aq  # noqa: E402
from tools import governance_qualification as gq  # noqa: E402
from tools import governance_store as gs  # noqa: E402
from tools import platform_assemble as pa  # noqa: E402
from tools import qualification_common as qc  # noqa: E402
from tools import release_bom as rb  # noqa: E402
from tools import release_policy as rp  # noqa: E402
from tools import wiki_engine  # noqa: E402
from tools import xplan_planner  # noqa: E402
from tools import xplan_reconcile as rx  # noqa: E402


class QualificationCommonTests(unittest.TestCase):
    def test_hashes_canonical_json_and_utc_helpers(self) -> None:
        self.assertEqual(qc.sha256_text("abc"), qc.sha256_bytes(b"abc"))
        self.assertTrue(qc.valid_utc("2026-12-24T00:00:00Z"))
        self.assertFalse(qc.valid_utc("2026-12-24"))
        self.assertEqual(qc.parse_utc("2026-12-24T00:00:00Z").year, 2026)
        self.assertEqual(qc.canonical_json({"b": 1, "a": 2}), '{"a":2,"b":1}')
        self.assertEqual(
            qc.canonical_json_sha256({"a": 2, "b": 1}, ensure_ascii=False),
            qc.sha256_bytes(b'{"a":2,"b":1}'),
        )

    def test_schema_validator_handles_refs_unions_and_types(self) -> None:
        schema = {
            "$defs": {"item": {"type": "object", "required": ["id"], "properties": {"id": {"type": "integer"}}}},
            "type": "object",
            "required": ["item"],
            "properties": {"item": {"$ref": "#/$defs/item"}},
            "additionalProperties": False,
        }
        self.assertEqual(qc.validate_against_schema({"item": {"id": 1}}, schema), [])
        errors = qc.validate_against_schema({"item": {"id": True}, "extra": 1}, schema)
        self.assertTrue(any("expected type" in item for item in errors))
        self.assertTrue(any("additional property" in item for item in errors))
        union = {"oneOf": [{"type": "string"}, {"type": "integer"}]}
        self.assertEqual(qc.validate_against_schema("ok", union), [])
        self.assertTrue(qc.validate_against_schema(True, union))

    def test_evidence_manifest_helper_accepts_valid_and_rejects_tamper(self) -> None:
        manifest = json.loads(
            (ROOT / "tests/fixtures/architecture_qualification/evidence_valid.json").read_text(
                encoding="utf-8"
            )
        )
        schema = qc.load_json_schema(ROOT, "contracts/independent-qualification.schema.json")
        self.assertIsNotNone(schema)
        kwargs = dict(
            schema=schema,
            root=ROOT,
            observed_at="2026-12-24T01:00:00Z",
            max_age_hours=24.0,
            expected_source_sha="a" * 40,
            manifest_sha256="b" * 64,
            manifest_label="evidence_valid.json",
            task_id="AD-08-TEST",
            schema_verification="alphadev.test-verification/1",
        )
        receipt, code = qc.evaluate_evidence_manifest(manifest, **kwargs)
        self.assertEqual((code, receipt["status"]), (0, "ACCEPTED"))
        self.assertEqual(receipt["verdict"], "EVIDENCE_VALID")
        self.assertEqual(receipt["findings"], [])
        tampered = copy.deepcopy(manifest)
        tampered["evidence"][0]["sha256"] = "f" * 64
        receipt, code = qc.evaluate_evidence_manifest(tampered, **kwargs)
        self.assertEqual((code, receipt["status"]), (1, "REJECTED"))
        self.assertIn("EVIDENCE_DIGEST_MISMATCH", {f["code"] for f in receipt["findings"]})

    def test_qualification_modules_use_shared_helpers_and_keep_symbols(self) -> None:
        self.assertIs(gq.validate_against_schema, qc.validate_against_schema)
        self.assertIs(aq.validate_against_schema, qc.validate_against_schema)
        self.assertIs(gq.QualificationInputError, qc.QualificationInputError)
        self.assertIs(aq.QualificationInputError, qc.QualificationInputError)
        self.assertEqual(gq._sha256_text("x"), qc.sha256_text("x"))
        self.assertEqual(aq._sha256_text("x"), qc.sha256_text("x"))
        self.assertEqual(gq._display_command("tools.audit", ["a b"]), "python3 -m tools.audit 'a b'")
        self.assertTrue(gq._json_equal({"a": [1, 2]}, {"a": [1, 2]}))
        self.assertFalse(gq._json_equal(True, 1))
        self.assertTrue(gq._walk_keys({"Secret": {"nested": 1}}, {"secret"}))
        self.assertTrue(gq._is_under(ROOT / "tools", ROOT))
        self.assertEqual(gs.canonical_model_json({"b": 1, "a": 2}), '{"a":2,"b":1}')
        self.assertEqual(pa._canonical_json_bytes({"a": 2, "b": 1}), b'{"a":2,"b":1}')
        self.assertEqual(rx._canonical_json({"a": 2, "b": 1}), '{"a":2,"b":1}')

    def test_shared_manifest_methods_delegate_without_changing_receipts(self) -> None:
        self.assertIs(gq._evaluate_evidence_manifest, qc.evaluate_evidence_manifest)
        self.assertIs(aq._evaluate_evidence_manifest, qc.evaluate_evidence_manifest)
        gq_harness = object.__new__(gq.GovernanceQualificationHarness)
        gq_harness.schema = None
        gq_harness.root = ROOT
        gq_harness.observed_at = "2026-12-24T01:00:00Z"
        gq_harness.max_age_hours = 24.0
        with self.assertRaises(gq.QualificationInputError):
            gq_harness.evaluate_evidence_manifest(
                {}, manifest_sha256="0" * 64, manifest_label="m", expected_source_sha="a" * 40
            )
        aq_harness = object.__new__(aq.QualificationHarness)
        aq_harness._schema = None
        aq_harness.root = ROOT
        aq_harness.observed_at = "2026-12-24T01:00:00Z"
        aq_harness.max_age_hours = 24.0
        with self.assertRaises(aq.QualificationInputError):
            aq_harness.evaluate_evidence_manifest(
                {}, manifest_sha256="0" * 64, manifest_label="m", expected_source_sha="a" * 40
            )


class ReleasePolicyTests(unittest.TestCase):
    def test_policy_object_preserves_legacy_defaults_and_is_separate(self) -> None:
        self.assertEqual(rp.DEFAULT_COMPATIBILITY_POLICY.contract_range, ">=1.0.0 <2.0.0")
        self.assertEqual(rp.DEFAULT_COMPATIBILITY_POLICY.database_revisions, (2,))
        self.assertEqual(rb.COMPATIBILITY_MATRIX, rp.COMPATIBILITY_MATRIX)
        self.assertEqual(rb.SUPPORTED_DATABASE_REVISIONS, (2,))
        self.assertEqual(rb.SUPPORTED_CONTRACT_RANGE, ">=1.0.0 <2.0.0")
        self.assertTrue(rp.DEFAULT_COMPATIBILITY_POLICY.supports_contract_core((1, 0, 0)))
        self.assertFalse(rp.DEFAULT_COMPATIBILITY_POLICY.supports_contract_core((2, 0, 0)))
        self.assertTrue(rp.DEFAULT_COMPATIBILITY_POLICY.supports_database_revision(2))
        self.assertFalse(rp.DEFAULT_COMPATIBILITY_POLICY.supports_database_revision(45))
        self.assertTrue(rb._semver_supported("1.4.0"))
        self.assertFalse(rb._semver_supported("2.0.0"))

    def test_validate_bom_default_accepts_actual_revision_and_policy_override_controls(self) -> None:
        bom = json.loads((ROOT / "tests/fixtures/release_bom/draft_bom.json").read_text(encoding="utf-8"))
        bom["compatibility"]["contract_version"] = "1.0.0"
        bom["compatibility"]["database_revision"] = 2
        kwargs = dict(source_sha="a" * 40, observed_at="2026-12-24T00:00:00Z")
        default_receipt = rb.validate_bom(copy.deepcopy(bom), "draft", **kwargs)
        self.assertEqual(default_receipt["status"], "PASS", default_receipt["findings"])
        self.assertEqual(
            default_receipt["evidence"]["compatibility_matrix"]["database_revision"], {"allowed": [2]}
        )
        custom = rp.CompatibilityPolicy(
            contract_range=">=1.0.0 <2.0.0",
            contract_major=1,
            contract_min_core=(1, 0, 0),
            database_revisions=(44, 45),
        )
        custom_bom = copy.deepcopy(bom)
        custom_bom["compatibility"]["database_revision"] = 45
        custom_receipt = rb.validate_bom(
            custom_bom, "draft", compatibility_policy=custom, **kwargs
        )
        self.assertEqual(custom_receipt["status"], "PASS", custom_receipt["findings"])
        self.assertEqual(
            custom_receipt["evidence"]["compatibility_matrix"]["database_revision"], {"allowed": [44, 45]}
        )
        # Default policy object was not mutated by the injected policy.
        self.assertEqual(rp.DEFAULT_COMPATIBILITY_POLICY.database_revisions, (2,))


class TransitionPlannerValidationTests(unittest.TestCase):
    VALID = {
        "mode": "dry_run",
        "decision": "PROPOSE",
        "reason": "started",
        "issue_id": "RATEX-42",
        "source_revision": "rev-1",
        "observed_revision": "rev-1",
        "git_sha": "a" * 40,
        "run_id": "pilot-1",
        "current_column_id": 1,
        "proposed_column_id": 2,
        "proposed_status": "IN_PROGRESS",
        "worker": None,
        "evidence_refs": ["receipt:1"],
    }

    INVALID_CASES = (
        {"mode": "write", "decision": "PROPOSE", "reason": "x"},
        {"mode": "dry_run", "decision": "BOGUS", "reason": "x"},
        {"mode": "dry_run", "decision": "PROPOSE"},
        {"mode": "dry_run", "decision": "PROPOSE", "reason": 1},
        {**VALID, "git_sha": "not-a-sha"},
        {**VALID, "current_column_id": True},
        {**VALID, "evidence_refs": [""]},
        {**VALID, "unknown_field": 1},
    )

    def test_port_and_adapter_validators_accept_minimal_and_full_receipts(self) -> None:
        minimal = {"mode": "dry_run", "decision": "NO_CHANGE", "reason": "no-op"}
        for validator in (xplan_port.validate_transition_plan, xplan_planner.validate_transition_plan):
            self.assertEqual(validator(minimal), minimal)
            self.assertEqual(validator(self.VALID), self.VALID)
            self.assertIsNot(validator(self.VALID), self.VALID)
            for invalid in self.INVALID_CASES:
                with self.subTest(validator=validator.__module__, invalid=invalid):
                    with self.assertRaises(ValueError):
                        validator(invalid)
            with self.assertRaises(ValueError):
                validator(["not", "a", "mapping"])

    def test_planner_adapter_validates_real_output_and_cli_contract(self) -> None:
        binding = {
            "issue": {"id": 42, "identifier": "RATEX-42", "updatedAt": "rev-1", "columnId": 1},
            "columns": {"TODO": 1, "IN_PROGRESS": 2, "DONE": 3, "REWORK": 4},
            "run_id": "pilot-1",
            "required_delivery_level": 3,
            "worker": "opencode",
        }
        observed = dict(binding["issue"])
        event = {"kind": "started", "git_sha": "a" * 40, "evidence_refs": ["receipt:1"]}
        planner = xplan_planner.XPlanDryRunPlanner()
        receipt = planner.plan_transition(binding, observed, event)
        self.assertEqual(receipt["mode"], "dry_run")
        self.assertEqual(receipt["decision"], "PROPOSE")
        self.assertEqual(xplan_port.validate_transition_plan(receipt), receipt)

    def test_xplan_reconcile_has_no_hidden_file_loader_and_reuses_pure_planner(self) -> None:
        source = Path(rx.__file__).read_text(encoding="utf-8")
        self.assertNotIn("spec_from_file_location", source)
        self.assertNotIn("exec_module(", source)
        self.assertNotIn("importlib", source)
        self.assertNotIn('sys.modules["click"]', source)
        self.assertIs(rx._load_plan_transition(), xplan_planner.plan_transition)


class WikiRefreshProviderTests(unittest.TestCase):
    def test_explicit_provider_facade_resolves_current_module_operations(self) -> None:
        self.assertIsInstance(wiki_engine.WIKI_REFRESH_PROVIDER, wiki_engine.WikiRefreshProvider)
        with mock.patch.object(wiki_engine, "rebuild_edges", return_value=["edge-a"]) as patched:
            self.assertEqual(wiki_engine.WIKI_REFRESH_PROVIDER.rebuild_edges(ROOT), ["edge-a"])
            patched.assert_called_once_with(ROOT)
        with mock.patch.object(wiki_engine, "rebuild_context_brief", return_value=ROOT / "brief") as patched:
            self.assertEqual(wiki_engine.WIKI_REFRESH_PROVIDER.rebuild_context_brief(ROOT), ROOT / "brief")
            patched.assert_called_once_with(ROOT)
        with mock.patch.object(wiki_engine, "rebuild_open_questions", return_value=ROOT / "oq") as patched:
            self.assertEqual(wiki_engine.WIKI_REFRESH_PROVIDER.rebuild_open_questions(ROOT), ROOT / "oq")
            patched.assert_called_once_with(ROOT)
        from tools import document_primitives
        self.assertIs(document_primitives._refresh_provider, wiki_engine.WIKI_REFRESH_PROVIDER)

    def test_refresh_document_graph_uses_patched_engine_functions(self) -> None:
        from tools import document_primitives
        calls: list[tuple[str, Path]] = []
        with tempfile.TemporaryDirectory() as td:
            wiki = Path(td)
            with (
                mock.patch.object(wiki_engine, "rebuild_edges", side_effect=lambda p: calls.append(("edges", p))),
                mock.patch.object(wiki_engine, "rebuild_context_brief", side_effect=lambda p: calls.append(("brief", p))),
                mock.patch.object(wiki_engine, "rebuild_open_questions", side_effect=lambda p: calls.append(("oq", p))),
            ):
                document_primitives.refresh_document_graph(wiki)
        self.assertEqual(
            [name for name, _ in calls],
            ["edges", "brief", "oq"],
        )


if __name__ == "__main__":
    unittest.main()
