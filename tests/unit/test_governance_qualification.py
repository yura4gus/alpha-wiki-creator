"""Tests for AD-08-QA V4 independent engineering governance qualification harness."""
from __future__ import annotations

import copy
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools import governance_qualification as gq

ROOT = Path(__file__).resolve().parents[2]
OBSERVED = "2026-12-24T00:00:00Z"
CANARY = "sk-test-governance-qualification-canary-0123456789"
ENV = {
    **os.environ,
    "PYTHONDONTWRITEBYTECODE": "1",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_TERMINAL_PROMPT": "0",
    "ALPHADEV_SECRET_CANARY": CANARY,
    "OPENCODE_TEST_SECRET": CANARY,
}


def _run(
    args: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 300,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=str(cwd) if cwd else str(ROOT),
        capture_output=True,
        text=True,
        env=env or ENV,
        check=False,
        timeout=timeout,
    )


def _git(repo: Path, *args: str) -> str:
    proc = _run(["git", "-C", str(repo), *args], cwd=ROOT)
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc.stdout.strip()


PENDING_HELPER_MODULES = ("tools.qualification_common", "tools.release_policy")


def _pending_helper_keys() -> list[str]:
    """Expected new-module registration gaps before orchestrator policy update."""
    policy = json.loads((ROOT / "architecture" / "module-boundaries.json").read_text(encoding="utf-8"))
    mapped = {
        pattern
        for context in policy.get("bounded_contexts", [])
        for pattern in context.get("owned_module_patterns", [])
    }
    return sorted(
        f"module|{module}|UNMAPPED_MODULE"
        for module in PENDING_HELPER_MODULES
        if module not in mapped
    )


class QualificationRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="gq-unit-")
        cls.tmp_path = Path(cls.tmp.name)
        cls.clone = cls.tmp_path / "repo-clone"
        clone_proc = _run(
            ["git", "clone", "-q", "--no-hardlinks", str(ROOT), str(cls.clone)],
            cwd=cls.tmp_path,
        )
        if clone_proc.returncode != 0:
            raise AssertionError(f"clone failed: {clone_proc.stderr}")
        cls.head_sha = _git(cls.clone, "rev-parse", "HEAD")
        cls.out1 = cls.tmp_path / "receipt-1.json"
        cls.out2 = cls.tmp_path / "receipt-2.json"
        cls.proc1 = _run(
            [
                sys.executable, "-m", "tools.governance_qualification", "qualify",
                "--root", str(cls.clone),
                "--observed-at", OBSERVED,
                "--out", str(cls.out1),
            ],
            cwd=ROOT,
            timeout=600,
        )
        cls.proc2 = _run(
            [
                sys.executable, "-m", "tools.governance_qualification", "qualify",
                "--root", str(cls.clone),
                "--observed-at", OBSERVED,
                "--out", str(cls.out2),
            ],
            cwd=ROOT,
            timeout=600,
        )
        cls.receipt_text = cls.out1.read_text(encoding="utf-8") if cls.out1.is_file() else cls.proc1.stdout
        try:
            cls.receipt = json.loads(cls.proc1.stdout)
        except ValueError:
            cls.receipt = {}
        cls.receipt2_text = cls.out2.read_text(encoding="utf-8") if cls.out2.is_file() else cls.proc2.stdout

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def _schema(self) -> dict:
        return json.loads((ROOT / gq.SCHEMA_FILE).read_text(encoding="utf-8"))

    def _schema_errors(self, doc: object) -> list[str]:
        return gq.validate_against_schema(doc, self._schema())

    def test_receipt_deterministic_schema_valid_exact_sha_and_no_secret_leak(self) -> None:
        r = self.receipt
        self.assertEqual(self.proc1.returncode, 1, self.proc1.stderr[-500:])
        self.assertEqual(self.proc2.returncode, 1, self.proc2.stderr[-500:])
        self.assertEqual(self.receipt_text, self.receipt2_text)
        self.assertEqual(self.proc1.stdout, self.receipt_text)
        self.assertEqual(r.get("schema"), gq.SCHEMA_RECEIPT)
        self.assertEqual(r.get("task_id"), "AD-08-QA")
        self.assertEqual(r.get("task_version"), "V4")
        self.assertEqual(self._schema_errors(r), [])
        self.assertEqual(r["source_sha"], self.head_sha)
        self.assertEqual(r["source_state"]["head_sha"], self.head_sha)
        self.assertEqual(r["source_state"]["source_sha_origin"], "git_head")
        self.assertTrue(r["source_state"]["worktree_clean"])
        self.assertEqual(r["source_state"]["dirty_entry_count"], 0)
        self.assertEqual(r["observed_at"], OBSERVED)
        self.assertEqual(r["environment"]["tool_name"], "tools.governance_qualification")
        self.assertFalse(r["environment"]["network_used"])
        self.assertFalse(r["environment"]["external_writes_performed"])
        self.assertFalse(r["environment"]["live_db_touched"])
        self.assertFalse(r["environment"]["secrets_used"])
        self.assertNotIn(CANARY, self.receipt_text)
        self.assertNotIn(str(self.tmp_path), self.receipt_text)
        self.assertNotIn("/private/var/folders", self.receipt_text)
        self.assertNotIn("/Users/", self.receipt_text)
        self.assertTrue(all(not e["ref"].startswith("/") for e in r["evidence"]))
        # No writes inside the evaluated repository clon.
        self.assertEqual(_git(self.clone, "status", "--porcelain"), "")
        self.assertEqual(_git(self.clone, "rev-parse", "HEAD"), self.head_sha)
        # Provided receipt output equals stdout and no other files were created in clone.
        self.assertEqual(self.out1.read_text(encoding="utf-8"), self.proc1.stdout)

    def test_verdict_fail_closed_local_components_pass_but_full_not_achieved(self) -> None:
        r = self.receipt
        self.assertEqual(r["verdict"], "NOT_QUALIFIED")
        self.assertEqual(r["qualification_state"], "INSUFFICIENT_EVIDENCE")
        self.assertEqual(r["status"], "COMPLETED_WITH_FINDINGS")
        self.assertIn("LOCAL_GOVERNANCE_COMPONENTS_PASS", r["verdict_detail"])
        self.assertIn("FULL_ENGINEERING_QUALIFICATION_INSUFFICIENT_EVIDENCE", r["verdict_detail"])
        self.assertFalse(r["full_engineering_qualification_achieved"])
        self.assertFalse(r["controlled_operational_ready_achieved"])
        self.assertFalse(r["platform_qualification_achieved"])
        self.assertFalse(r["architecture_compliance_achieved"])
        local = r["local_governance_component"]
        self.assertEqual(local["status"], "PASS")
        self.assertEqual(local["replay_status"], "PASS")
        self.assertEqual(local["control_checks_total"], local["control_checks_passed"])
        self.assertGreaterEqual(local["negative_controls_total"], 40)
        self.assertEqual(local["negative_controls_total"], local["negative_controls_rejected"])
        self.assertEqual(local["negative_controls_total"], len(r["negative_controls"]))
        claims = r["claims"]
        self.assertTrue(claims["local_component_validation_claimed"])
        self.assertFalse(claims["full_engineering_qualification_claimed"])
        self.assertFalse(claims["architecture_compliance_claimed"])
        self.assertIsNone(claims["solid_compliance_percentage"])
        self.assertFalse(claims["platform_qualification_claimed"])
        self.assertFalse(claims["operational_ready_claimed"])
        self.assertFalse(claims["ui_qualification_evidence_claimed"])
        summary = r["summary"]
        self.assertGreater(summary["required_checks_not_pass"], 0)
        self.assertEqual(
            summary["required_checks_not_pass"],
            sum(1 for c in r["checks"] if c["required_for_qualification"] and c["status"] != "PASS"),
        )
        self.assertGreaterEqual(summary["blockers_total"], 9)
        self.assertGreaterEqual(summary["risks_total"], 6)
        ids = {b["id"] for b in r["blockers"]}
        for expected in (
            "RUNTIME-01", "LIVE-PROJECTS-01", "COVERAGE-01", "DB-LIVE-01",
            "SOLID-01", "CONTEXT-01", "UI-01", "RELEASE-01",
            "ACCEPTANCE-01",
        ):
            self.assertIn(expected, ids)
        if _pending_helper_keys():
            self.assertIn("ARCH-DEBT-01", ids)
        else:
            self.assertNotIn("ARCH-DEBT-01", ids)
        self.assertNotIn("ARCH-DEBT-02", ids)
        self.assertNotIn("STD-01", ids)

    def test_required_negative_matrix_all_rejected(self) -> None:
        controls = {c["id"]: c for c in self.receipt["negative_controls"]}
        self.assertTrue(all(c["rejected"] for c in controls.values()))
        required = {
            "nc.invalid_yaml": "FAIL",
            "nc.breaking_api_change": "FAIL",
            "nc.stale_generated_client": "FAIL",
            "nc.missing_sql_constraint": "FAIL",
            "nc.incompatible_migration": "FAIL",
            "nc.schema_drift": "FAIL",
            "nc.destructive_unapproved_migration": "FAIL",
            "nc.forbidden_domain_dependency": "FAIL",
            "nc.coverage_below_policy": "FAIL",
            "nc.coverage_unauthorized_exclusion": "FAIL",
            "nc.stale_contract_after_compaction": "BLOCKED",
            "nc.evidence_missing": "REJECTED",
            "nc.wrong_candidate_sha": "FAIL",
            "nc.wrong_source_sha": "FAIL",
            "nc.release_bom_unpinned_dependency": "FAIL",
            "nc.evidence_wrong_sha": "REJECTED",
            "nc.evidence_stale": "REJECTED",
            "nc.evidence_pipeline_only_claim": "REJECTED",
            "nc.evidence_docs_folder_claim": "REJECTED",
            "nc.evidence_tampered_digest": "REJECTED",
            "nc.evidence_missing_ref": "REJECTED",
            "nc.acceptance_bypass_blocked": "BLOCKED",
            "nc.changed_sql_invalidation": "BLOCKED",
            "nc.changed_architecture_invalidation": "BLOCKED",
            "nc.changed_coverage_invalidation": "BLOCKED",
            "nc.solid_incompatible_adapter": "FAIL",
            "nc.unauthorized_cross_module_grant": "FAIL",
            "nc.writable_xplan_task_state": "FAIL",
            "nc.missing_migration_file": "FAIL",
            "nc.public_web_missing_seo": "FAIL",
            "nc.coverage_regression": "FAIL",
            "nc.coverage_critical_module": "FAIL",
            "nc.coverage_test_counts_only": "UNKNOWN",
            "nc.expired_exception": "FAIL",
            "nc.out_of_scope_exception": "FAIL",
            "nc.circular_dependency": "FAIL",
            "nc.infrastructure_leak": "FAIL",
        }
        for control_id, status in required.items():
            self.assertIn(control_id, controls, control_id)
            self.assertTrue(controls[control_id]["rejected"], control_id)
            self.assertEqual(controls[control_id]["observed_status"], status, control_id)

    def test_checks_cover_all_eleven_governance_areas_with_honest_states(self) -> None:
        checks = {c["id"]: c for c in self.receipt["checks"]}
        regression_tests_available = (
            importlib.util.find_spec("pytest") is not None
            and importlib.util.find_spec("click") is not None
        )
        expected_ids = {
            "canon.discovery_real_repo": "PASS",
            "canon.secret_large_skips": "PASS",
            "contracts.openapi_additive_compatible": "PASS",
            "contracts.event_compatible": "PASS",
            "contracts.live_projects_unknown": "UNKNOWN",
            "project_profile.real_repo": "PASS",
            "project_profile.public_web_fixture": "PASS",
            "project_profile.existing_adoption_dry_run": "PASS",
            "database.governance_fixtures": "PASS",
            "database.data_boundaries_static": "PASS",
            "database.data_boundaries_replay": "PASS",
            "database.x2b_probe_evidence": "NOT_RUN",
            "architecture.valid_fixture": "PASS",
            "architecture.approved_exception": "PASS",
            "architecture.alphadev_baseline": "PASS",
            "module_architecture.baseline_debt": "PASS",
            "module_architecture.ratchet": "PASS",
            "module_architecture.dynamic_coupling": "PASS",
            "solid.policy_valid": "PASS",
            "solid.valid_hexagonal": "PASS",
            "solid.adapter_contracts": "PASS",
            "coverage.fixture_formats": "PASS",
            "coverage.changed_lines": "PASS",
            "coverage.missing_report_and_real_project": "NOT_RUN",
            "context_continuity.binding_validation": "PASS",
            "context_continuity.compaction_resume": "PASS",
            "context_continuity.existing_regression_tests": (
                "PASS" if regression_tests_available else "NOT_RUN"
            ),
            "console.fixture_render_integrity": "PASS",
            "console.stale_wrong_sha_preserved": "PASS",
            "console.missing_inputs_explicit": "PASS",
            "console.loopback_and_static": "PASS",
            "console.ui_evidence_boundaries": "NOT_RUN",
            "release_bom.draft_fixture": "PASS",
            "release_bom.rc_fixture": "PASS",
            "release_bom.real_platform_candidate": "PARTIAL",
            "evidence.valid_manifest_control": "PASS",
            "runtime.live_environment": "BLOCKED",
            "independent_acceptance.qualification_gates": "NOT_RUN",
            "harness.receipt_schema": "PASS",
        }
        pending_keys = _pending_helper_keys()
        if pending_keys:
            expected_ids["module_architecture.baseline_debt"] = "FAIL"
            expected_ids["module_architecture.ratchet"] = "FAIL"
        for cid, status in expected_ids.items():
            self.assertIn(cid, checks, cid)
            self.assertEqual(checks[cid]["status"], status, f"{cid}: {checks[cid]['detail']}")
        # Canon discovery facts.
        canon = checks["canon.discovery_real_repo"]
        self.assertTrue(canon["details"]["idempotent"])
        self.assertGreaterEqual(canon["details"]["record_count"], 70)
        self.assertGreater(canon["details"]["owner_unknown"], 0)
        self.assertGreater(canon["details"]["consumers_unresolved"], 0)
        self.assertEqual(canon["details"]["hash_mismatches"], [])
        # Project profile real repo adopted (V6-A06), fixture SEO verified.
        prof = checks["project_profile.real_repo"]
        self.assertEqual(prof["status"], "PASS")
        self.assertEqual(prof["details"]["findings"], [])
        self.assertTrue(self.receipt["project_profile"]["alphadev_yaml_present"])
        self.assertTrue(self.receipt["project_profile"]["manifest_present"])
        self.assertTrue(self.receipt["project_profile"]["adoption_applied"])
        self.assertTrue(self.receipt["project_profile"]["fixture_public_web_seo_verified"])
        # Database replay facts.
        replay = checks["database.data_boundaries_replay"]
        self.assertEqual(replay["status"], "PASS")
        self.assertEqual(len(replay["details"]["checks"]), 21)
        self.assertTrue(replay["details"]["disposable_replay"]["cleanup_removed"])
        self.assertFalse(replay["details"]["disposable_replay"]["existing_server_used"])
        self.assertFalse(replay["details"]["disposable_replay"]["network_listener"])
        self.assertEqual(replay["details"]["leftover_clusters"], [])
        for req in (
            "replay.cross_module_write_denied", "replay.idempotent_upserts",
            "replay.quality_deferred_constraint", "replay.read_model_consistency", "replay.cleanup",
        ):
            self.assertIn(req, replay["details"]["required_replay_checks_passed"])
        self.assertEqual(checks["database.data_boundaries_static"]["details"]["table_count"], 37)
        self.assertEqual(checks["database.data_boundaries_static"]["details"]["view_count"], 15)
        self.assertEqual(checks["database.data_boundaries_static"]["details"]["module_count"], 8)
        # Architecture facts (zero-debt baseline).
        arch = checks["architecture.alphadev_baseline"]
        self.assertEqual(arch["status"], "PASS")
        self.assertEqual(arch["details"]["codes"], [])
        self.assertEqual(arch["details"]["violation_count"], 0)
        baseline_doc = json.loads(
            (self.clone / "architecture" / "dependency-baseline.json").read_text(encoding="utf-8")
        )
        snapshot = baseline_doc["inventory_snapshot"]
        self.assertEqual(baseline_doc["baseline_violations"], [])
        self.assertEqual(snapshot["violation_count"], 0)
        self.assertEqual(snapshot["module_cycle_count"], 0)
        self.assertEqual(snapshot["context_cycle_count"], 0)
        ratchet = checks["module_architecture.ratchet"]
        self.assertEqual(ratchet["details"]["new_violation_keys"], pending_keys)
        self.assertFalse(ratchet["details"]["self_harness_unmapped_pending_integration"])
        self.assertTrue(ratchet["details"]["self_harness_mapped"])
        self.assertEqual(ratchet["details"]["baseline_violation_count"], 0)
        self.assertEqual(ratchet["details"]["current_violation_count"], len(pending_keys))
        dep = self.receipt["dependency_analysis"]
        self.assertEqual(dep["baseline_debt_expected_count"], 0)
        self.assertEqual(dep["baseline_debt_observed_count"], 0)
        self.assertEqual(dep["missing_baseline_debt_keys"], [])
        self.assertEqual(dep["before"]["module_count"], snapshot["module_count"])
        self.assertEqual(dep["before"]["module_edge_count"], snapshot["module_edge_count"])
        self.assertEqual(dep["before"]["violation_count"], 0)
        self.assertEqual(dep["after"]["module_count"], snapshot["module_count"] + len(PENDING_HELPER_MODULES) if pending_keys else snapshot["module_count"])
        if pending_keys:
            self.assertGreaterEqual(dep["after"]["module_edge_count"], snapshot["module_edge_count"])
            self.assertEqual(dep["after"]["violation_count"], len(pending_keys))
            self.assertEqual(
                dep["delta"],
                {
                    "module_count": dep["after"]["module_count"] - dep["before"]["module_count"],
                    "module_edge_count": dep["after"]["module_edge_count"] - dep["before"]["module_edge_count"],
                    "violation_count": dep["after"]["violation_count"] - dep["before"]["violation_count"],
                },
            )
        else:
            self.assertEqual(dep["after"]["module_edge_count"], snapshot["module_edge_count"])
            self.assertEqual(dep["after"]["violation_count"], 0)
            self.assertEqual(dep["delta"], {"module_count": 0, "module_edge_count": 0, "violation_count": 0})
        self.assertEqual(dep["after"]["module_cycle_count"], 0)
        self.assertEqual(dep["after"]["context_cycle_count"], 0)
        self.assertEqual(checks["module_architecture.dynamic_coupling"]["details"]["dynamic_coupling"], [])
        # SOLID facts.
        self.assertIsNone(checks["solid.valid_hexagonal"]["details"]["claims"]["solid_compliance_percentage"])
        self.assertFalse(checks["solid.valid_hexagonal"]["details"]["claims"]["solid_compliance_claimed"])
        adapter = checks["solid.adapter_contracts"]["details"]
        self.assertTrue(adapter["ok"])
        self.assertIn("ADAPTER_CAPABILITY_MISSING", adapter["incompatible_codes"])
        self.assertIn("ADAPTER_CONTRACT_CASE_FAILED", adapter["incompatible_codes"])
        self.assertIn(checks["solid.real_repo_probe"]["status"], ("PASS", "PARTIAL"))
        self.assertIsNone(checks["solid.real_repo_probe"]["details"]["claims"]["solid_compliance_percentage"])
        # Coverage facts.
        self.assertEqual(checks["coverage.fixture_formats"]["details"]["fixtures"]["coverage_py_report.json"]["percentage"], 80.0)
        self.assertEqual(checks["coverage.fixture_formats"]["details"]["fixtures"]["cobertura_report.xml"]["percentage"], 83.33)
        self.assertEqual(checks["coverage.fixture_formats"]["details"]["fixtures"]["lcov.info"]["percentage"], 75.0)
        mod = checks["coverage.module_scoped_evidence"]
        self.assertIn(mod["status"], ("FAIL", "UNKNOWN"))
        if mod["status"] == "FAIL":
            self.assertEqual(mod["details"]["line"]["percentage"], 70.1)
            self.assertEqual(mod["details"]["line"]["covered"], 1533)
            self.assertEqual(mod["details"]["line"]["total"], 2187)
            self.assertEqual(mod["details"]["branch"]["percentage"], 60.57)
            self.assertEqual(mod["details"]["branch"]["covered"], 762)
            self.assertEqual(mod["details"]["branch"]["total"], 1258)
        else:
            # Ephemeral prior evidence was cleaned; missing data is UNKNOWN, never fabricated.
            self.assertIsNone(mod["details"].get("line", {}).get("percentage"))
            self.assertIsNone(mod["details"].get("branch", {}).get("percentage"))
        # Context continuity facts.
        self.assertEqual(checks["context_continuity.compaction_resume"]["details"]["acceptance_gate"]["status"], "PENDING")
        self.assertTrue(checks["context_continuity.compaction_resume"]["details"]["contract_revision"])
        if regression_tests_available:
            self.assertIn("existing regression tests runnable: exit=0", checks["context_continuity.existing_regression_tests"]["detail"])
        else:
            self.assertIn("pytest=False", checks["context_continuity.existing_regression_tests"]["detail"])
        # Console facts.
        console = checks["console.fixture_render_integrity"]["details"]
        self.assertEqual(console["weighted_coverage"]["percent"], 63.33)
        self.assertEqual(console["weighted_coverage"]["covered"], 19)
        self.assertEqual(console["weighted_coverage"]["total"], 30)
        self.assertEqual(console["forbidden_scoring_keys"], [])
        self.assertEqual(console["navigation"], ["overview", "code", "agents", "models"])
        self.assertEqual(console["quality_states"]["Q03"], {"status": "PASS", "value": None})
        self.assertEqual(console["quality_states"]["Q06"], {"status": "UNKNOWN", "value": None})
        self.assertEqual(console["quality_states"]["Q10"], {"status": "NOT_RUN", "value": None})
        self.assertEqual(checks["console.loopback_and_static"]["status"], "PASS")
        # Release BOM facts.
        self.assertEqual(checks["release_bom.rc_fixture"]["details"]["artifact_checks_passed"], 11)
        self.assertTrue(checks["release_bom.rc_fixture"]["details"]["fixture_only"])
        # Preservation facts.
        p = self.receipt["preservation"]
        self.assertTrue(p["all_required_commits_present_and_ancestors"])
        self.assertTrue(p["baseline_test_files_preserved"])
        self.assertEqual(p["baseline_test_files_at_base"], 71)
        self.assertEqual(p["baseline_test_files_missing"], [])
        self.assertEqual(p["baseline_test_files_changed"], [])
        self.assertIn("dbbcb71822effe3149379c2e00f9b9238343a04a", [c["sha"] for c in p["required_commits"]])
        # Evidence manifest controls codes.
        by_id = {c["id"]: c for c in self.receipt["negative_controls"]}
        self.assertIn("MISSING_EVIDENCE", by_id["nc.evidence_missing"]["detail"])
        self.assertIn("WRONG_SOURCE_SHA", by_id["nc.evidence_wrong_sha"]["detail"])
        self.assertIn("STALE_EVIDENCE", by_id["nc.evidence_stale"]["detail"])
        self.assertIn("PIPELINE_ONLY_CLAIM", by_id["nc.evidence_pipeline_only_claim"]["detail"])
        self.assertIn("NON_INDEPENDENT_CLAIM", by_id["nc.evidence_docs_folder_claim"]["detail"])

    def test_schema_rejects_unqualified_or_fabricated_mutations(self) -> None:
        r = self.receipt
        self.assertEqual(self._schema_errors(r), [])
        mutations = []
        d = copy.deepcopy(r)
        d["verdict"] = "PASS"
        mutations.append(d)
        d = copy.deepcopy(r)
        d["claims"]["full_engineering_qualification_claimed"] = True
        mutations.append(d)
        d = copy.deepcopy(r)
        d["claims"]["solid_compliance_percentage"] = 100
        mutations.append(d)
        d = copy.deepcopy(r)
        d["architecture_compliance_achieved"] = True
        mutations.append(d)
        d = copy.deepcopy(r)
        del d["summary"]
        mutations.append(d)
        d = copy.deepcopy(r)
        d["unexpected_extra"] = True
        mutations.append(d)
        d = copy.deepcopy(r)
        d["task_version"] = "V5"
        mutations.append(d)
        d = copy.deepcopy(r)
        d["source_sha"] = "not-a-sha"
        mutations.append(d)
        d = copy.deepcopy(r)
        d["environment"]["network_used"] = True
        mutations.append(d)
        d = copy.deepcopy(r)
        d["evidence"].append({"id": "bad", "kind": "report", "ref": "/abs/path", "sha256": None})
        mutations.append(d)
        d = copy.deepcopy(r)
        d["qualification_state"] = "PASS"
        mutations.append(d)
        for idx, mutated in enumerate(mutations):
            self.assertNotEqual(self._schema_errors(mutated), [], f"mutation {idx} unexpectedly valid")

    def test_evidence_manifest_schema_and_negative_controls_direct(self) -> None:
        harness = gq.GovernanceQualificationHarness(
            self.clone,
            observed_at="2026-12-24T01:00:00Z",
            source_sha="a" * 40,
            baseline_sha=self.head_sha,
            run_replay=False,
            enforce_source_matches_head=False,
        )
        fixtures = self.clone / "tests" / "fixtures" / "governance_qualification"
        valid, rc = harness.verify_manifest_file(
            fixtures / "evidence_valid.json", expected_source_sha="a" * 40
        )
        self.assertEqual(rc, 0)
        self.assertEqual(valid["status"], "ACCEPTED")
        self.assertTrue(valid["accepted"])
        expected = {
            "evidence_missing.json": {"MISSING_EVIDENCE"},
            "evidence_stale.json": {"STALE_EVIDENCE", "EVIDENCE_STALE"},
            "evidence_wrong_sha.json": {"WRONG_SOURCE_SHA", "EVIDENCE_WRONG_SHA"},
            "evidence_tampered_digest.json": {"EVIDENCE_DIGEST_MISMATCH"},
            "evidence_pipeline_only_claim.json": {"PIPELINE_ONLY_CLAIM"},
            "evidence_docs_folder_claim.json": {"NON_INDEPENDENT_CLAIM"},
            "evidence_missing_ref.json": {"MISSING_EVIDENCE_REF"},
        }
        for name, required in expected.items():
            receipt, code = harness.verify_manifest_file(
                fixtures / name, expected_source_sha="a" * 40
            )
            self.assertEqual(code, 1, name)
            self.assertEqual(receipt["status"], "REJECTED", name)
            codes = {f["code"] for f in receipt["findings"]}
            self.assertTrue(required & codes, f"{name}: {codes}")
        # Wrong expected SHA rejects otherwise valid manifest.
        wrong, code = harness.verify_manifest_file(
            fixtures / "evidence_valid.json", expected_source_sha="b" * 40
        )
        self.assertEqual(code, 1)
        self.assertFalse(wrong["accepted"])
        self.assertIn("WRONG_SOURCE_SHA", {f["code"] for f in wrong["findings"]})
        # Schema-invalid manifest is an input error (exit 2 path), not accepted.
        bad_manifest = Path(self.tmp_path) / "bad-manifest.json"
        bad_manifest.write_text('{"schema": "not-a-manifest"}\n', encoding="utf-8")
        with self.assertRaises(gq.QualificationInputError):
            harness.verify_manifest_file(bad_manifest, expected_source_sha="a" * 40)
        with self.assertRaises(gq.QualificationInputError):
            harness.verify_manifest_file(Path(self.tmp_path) / "missing.json", expected_source_sha="a" * 40)

    def test_text_rendering_and_sanitization(self) -> None:
        text = gq.render_text(self.receipt)
        self.assertIn("Verdict: NOT_QUALIFIED / INSUFFICIENT_EVIDENCE", text)
        self.assertIn("CONTROLLED_OPERATIONAL_READY achieved: False", text)
        self.assertIn("Local governance components: PASS", text)
        self.assertNotIn(CANARY, text)
        self.assertNotIn(str(self.tmp_path), text)
        self.assertNotIn("/private/var/folders", text)
        for check in self.receipt["checks"]:
            for ref in check["evidence_refs"]:
                self.assertFalse(str(ref).startswith("/"), ref)
            if check.get("command"):
                self.assertNotIn("/private/var/folders", str(check["command"]))
        for control in self.receipt["negative_controls"]:
            self.assertNotIn("/private/var/folders", control["command"])
            self.assertNotIn(str(self.tmp_path), control["command"])


class VerifyEvidenceCliTests(unittest.TestCase):
    def test_cli_verify_evidence_valid_rejected_and_input_errors(self) -> None:
        fixtures = ROOT / "tests" / "fixtures" / "governance_qualification"
        valid = _run(
            [
                sys.executable, "-m", "tools.governance_qualification", "verify-evidence",
                "--root", ".", "--manifest", str(fixtures / "evidence_valid.json"),
                "--source-sha", "a" * 40, "--observed-at", "2026-12-24T01:00:00Z",
                "--max-age-hours", "24",
            ]
        )
        self.assertEqual(valid.returncode, 0, valid.stderr)
        payload = json.loads(valid.stdout)
        self.assertEqual(payload["status"], "ACCEPTED")
        self.assertEqual(payload["verdict"], "EVIDENCE_VALID")

        rejected = _run(
            [
                sys.executable, "-m", "tools.governance_qualification", "verify-evidence",
                "--root", ".", "--manifest", str(fixtures / "evidence_missing.json"),
                "--source-sha", "a" * 40, "--observed-at", "2026-12-24T01:00:00Z",
                "--max-age-hours", "24",
            ]
        )
        self.assertEqual(rejected.returncode, 1)
        payload = json.loads(rejected.stdout)
        self.assertEqual(payload["status"], "REJECTED")
        self.assertIn("MISSING_EVIDENCE", {f["code"] for f in payload["findings"]})

        bad_sha = _run(
            [
                sys.executable, "-m", "tools.governance_qualification", "verify-evidence",
                "--root", ".", "--manifest", str(fixtures / "evidence_valid.json"),
                "--source-sha", "not-a-sha",
            ]
        )
        self.assertEqual(bad_sha.returncode, 2)
        self.assertEqual(json.loads(bad_sha.stdout)["status"], "INPUT_ERROR")

        missing_manifest = _run(
            [
                sys.executable, "-m", "tools.governance_qualification", "verify-evidence",
                "--root", ".", "--manifest", str(ROOT / "does-not-exist.json"),
                "--source-sha", "a" * 40,
            ]
        )
        self.assertEqual(missing_manifest.returncode, 2)
        self.assertEqual(json.loads(missing_manifest.stdout)["status"], "INPUT_ERROR")

        bad_schema = Path(tempfile.mkdtemp(prefix="gq-bad-manifest-")) / "bad.json"
        try:
            bad_schema.write_text('{"schema": "alphadev.governance-evidence-manifest/1"}\n', encoding="utf-8")
            res = _run(
                [
                    sys.executable, "-m", "tools.governance_qualification", "verify-evidence",
                    "--root", ".", "--manifest", str(bad_schema),
                    "--source-sha", "a" * 40,
                ]
            )
            self.assertEqual(res.returncode, 2)
            self.assertEqual(json.loads(res.stdout)["status"], "INPUT_ERROR")
        finally:
            shutil.rmtree(bad_schema.parent, ignore_errors=True)

        text = _run(
            [
                sys.executable, "-m", "tools.governance_qualification", "verify-evidence",
                "--root", ".", "--manifest", str(fixtures / "evidence_wrong_sha.json"),
                "--source-sha", "a" * 40, "--observed-at", "2026-12-24T01:00:00Z",
                "--format", "text",
            ]
        )
        self.assertEqual(text.returncode, 1)
        self.assertIn("Evidence verification: REJECTED", text.stdout)
        self.assertIn("WRONG_SOURCE_SHA", text.stdout)


class QualifyInputErrorTests(unittest.TestCase):
    def test_qualify_input_errors_fail_closed_exit_2(self) -> None:
        bad_time = _run(
            [
                sys.executable, "-m", "tools.governance_qualification", "qualify",
                "--root", ".", "--observed-at", "not-a-time",
            ]
        )
        self.assertEqual(bad_time.returncode, 2)
        self.assertEqual(json.loads(bad_time.stdout)["status"], "INPUT_ERROR")

        wrong_sha = _run(
            [
                sys.executable, "-m", "tools.governance_qualification", "qualify",
                "--root", ".", "--source-sha", "a" * 40, "--observed-at", OBSERVED,
                "--skip-replay",
            ]
        )
        self.assertEqual(wrong_sha.returncode, 2)
        self.assertEqual(json.loads(wrong_sha.stdout)["status"], "INPUT_ERROR")

        missing_root = _run(
            [
                sys.executable, "-m", "tools.governance_qualification", "qualify",
                "--root", "/path/does/not/exist", "--observed-at", OBSERVED,
            ]
        )
        self.assertEqual(missing_root.returncode, 2)
        self.assertEqual(json.loads(missing_root.stdout)["status"], "INPUT_ERROR")

        bad_baseline = _run(
            [
                sys.executable, "-m", "tools.governance_qualification", "qualify",
                "--root", ".", "--baseline-sha", "xyz", "--observed-at", OBSERVED,
            ]
        )
        self.assertEqual(bad_baseline.returncode, 2)

        with tempfile.TemporaryDirectory(prefix="gq-nongit-") as td:
            nongit = _run(
                [
                    sys.executable, "-m", "tools.governance_qualification", "qualify",
                    "--root", td, "--observed-at", OBSERVED,
                ]
            )
            self.assertEqual(nongit.returncode, 2)
            payload = json.loads(nongit.stdout)
            self.assertEqual(payload["schema"], "alphadev.governance-qualification-error/1")
            self.assertEqual(payload["status"], "INPUT_ERROR")

    def test_schema_document_is_self_consistent(self) -> None:
        schema = json.loads((ROOT / gq.SCHEMA_FILE).read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(len(schema["oneOf"]), 3)
        defs = schema["$defs"]
        # Ensure all local refs resolve.
        def walk(value: object) -> None:
            if isinstance(value, dict):
                ref = value.get("$ref")
                if isinstance(ref, str) and ref.startswith("#/$defs/"):
                    self.assertIn(ref.removeprefix("#/$defs/"), defs, ref)
                for item in value.values():
                    walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)
        walk(schema)
        for name in ("qualification_receipt", "evidence_manifest", "evidence_verification_receipt"):
            self.assertIn(name, defs)
        # Invalid manifest fixture schema rejection is deterministic.
        manifest = json.loads((ROOT / "tests/fixtures/governance_qualification/evidence_valid.json").read_text(encoding="utf-8"))
        self.assertEqual(gq.validate_against_schema(manifest, schema), [])
        manifest["source_sha"] = "bad"
        self.assertTrue(gq.validate_against_schema(manifest, schema))


if __name__ == "__main__":
    unittest.main()
