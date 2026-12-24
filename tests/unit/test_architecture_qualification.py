"""Tests for AD-08-ARCH-QA V5 independent architecture qualification harness."""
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

from tools import architecture_qualification as aq

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "architecture_qualification"
SCHEMA_PATH = ROOT / "contracts" / "independent-qualification.schema.json"
OBSERVED = "2026-12-24T00:00:00Z"
VERIFY_OBSERVED = "2026-12-24T01:00:00Z"
SOURCE_SHA = "a" * 40
CANARY = "sk-test-architecture-qualification-canary-0123456789"

ENV = {
    **os.environ,
    "PYTHONDONTWRITEBYTECODE": "1",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_AUTHOR_NAME": "AlphaDev QA Test",
    "GIT_AUTHOR_EMAIL": "qa-test@example.invalid",
    "GIT_COMMITTER_NAME": "AlphaDev QA Test",
    "GIT_COMMITTER_EMAIL": "qa-test@example.invalid",
    "GIT_AUTHOR_DATE": "2026-12-24T00:00:00Z",
    "GIT_COMMITTER_DATE": "2026-12-24T00:00:00Z",
}


def _run(args: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None, timeout: int = 900) -> subprocess.CompletedProcess[str]:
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


def _init_repo(repo: Path) -> None:
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "AlphaDev QA Test")
    _git(repo, "config", "user.email", "qa-test@example.invalid")
    _git(repo, "config", "commit.gpgsign", "false")
    _git(repo, "config", "tag.gpgsign", "false")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "fixture baseline")


def _schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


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


def _assert_schema_valid(test: unittest.TestCase, obj: object) -> None:
    errors = aq.validate_against_schema(obj, _schema())
    test.assertEqual(errors, [], f"schema errors: {errors}")


def _codes(payload: dict) -> set[str]:
    return {str(item.get("code")) for item in payload.get("violations", [])}


def _run_tool(args: list[str], timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return _run([sys.executable, "-m", *args], cwd=ROOT, timeout=timeout)


class QualificationReceiptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="aq-test-")
        cls.tmp_path = Path(cls.tmp.name)
        cls.out1 = cls.tmp_path / "receipt-1.json"
        env = {**ENV, "ALPHADEV_SECRET_CANARY": CANARY}
        cls.proc1 = _run(
            [
                sys.executable,
                "-m",
                "tools.architecture_qualification",
                "qualify",
                "--root", str(ROOT),
                "--observed-at", OBSERVED,
                "--skip-baseline-tests",
                "--skip-replay",
                "--out", str(cls.out1),
            ],
            env=env,
            timeout=600,
        )
        cls.receipt = json.loads(cls.proc1.stdout)
        cls.receipt_file_text = cls.out1.read_text(encoding="utf-8")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_receipt_is_deterministic_schema_valid_and_matches_out_file(self) -> None:
        self.assertEqual(self.proc1.returncode, 1, self.proc1.stderr)
        self.assertEqual(self.receipt_file_text, self.proc1.stdout)
        _assert_schema_valid(self, self.receipt)
        self.assertEqual(self.receipt["schema"], aq.SCHEMA_RECEIPT)
        self.assertEqual(self.receipt["task_id"], "AD-08-ARCH-QA")
        self.assertEqual(self.receipt["task_version"], "V5")
        self.assertEqual(self.receipt["source_sha"], _git(ROOT, "rev-parse", "HEAD"))
        self.assertEqual(self.receipt["observed_at"], OBSERVED)
        self.assertFalse(self.receipt["environment"]["network_used"])
        self.assertFalse(self.receipt["environment"]["external_writes_performed"])
        self.assertEqual(self.receipt["claims"]["solid_compliance_percentage"], None)
        self.assertFalse(self.receipt["claims"]["architecture_compliance_claimed"])
        self.assertFalse(self.receipt["claims"]["platform_qualification_claimed"])
        self.assertIn("checks", self.receipt)
        self.assertGreaterEqual(len(self.receipt["checks"]), 30)
        self.assertIn("blockers", self.receipt)
        self.assertIn("evidence", self.receipt)
        self.assertTrue(all(not str(e["ref"]).startswith("/") for e in self.receipt["evidence"]))

    def test_current_repo_verdict_never_falsely_passes(self) -> None:
        r = self.receipt
        self.assertEqual(r["verdict"], "NOT_QUALIFIED")
        self.assertEqual(r["qualification_state"], "ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED")
        self.assertFalse(r["architecture_qualification_achieved"])
        self.assertFalse(r["platform_qualification_achieved"])
        self.assertNotEqual(r["status"], "PASS")
        self.assertIn(r["local_governance_component"]["status"], ("PASS", "PARTIAL"))
        self.assertIn(r["local_governance_component"]["status"], r["verdict_detail"])
        self.assertIn("LOCAL_GOVERNANCE_COMPONENT_", r["verdict_detail"])
        self.assertIn("ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED", r["verdict_detail"])
        self.assertEqual(r["summary"]["required_checks_not_pass"], sum(
            1 for c in r["checks"] if c["required_for_qualification"] and c["status"] != "PASS"
        ))
        self.assertGreater(r["summary"]["blockers_total"], 0)
        self.assertGreater(r["summary"]["risks_total"], 0)
        blocker_ids = {b["id"] for b in r["blockers"]}
        for expected in (
            "EX-02-RUNTIME",
            "LIVE-PROJECTS-01",
            "COVERAGE-01",
            "RELEASE-01",
            "ACCEPTANCE-01",
            "SOLID-01",
            "CONTEXT-01",
        ):
            pending_keys = _pending_helper_keys()
        self.assertIn(expected, blocker_ids)
        if pending_keys:
            self.assertIn("ARCH-DEBT-01", blocker_ids)
        else:
            self.assertNotIn("ARCH-DEBT-01", blocker_ids)
        self.assertNotIn("ARCH-DEBT-02", blocker_ids)
        by_id = {c["id"]: c for c in r["checks"]}
        self.assertEqual(by_id["architecture_governance.alphadev_baseline"]["status"], "PASS")
        self.assertEqual(by_id["architecture_governance.alphadev_baseline"]["details"]["codes"], [])
        self.assertEqual(by_id["architecture_governance.alphadev_baseline"]["details"]["violation_count"], 0)
        self.assertEqual(
            by_id["module_architecture.baseline_debt"]["status"],
            "FAIL" if pending_keys else "PASS",
        )
        self.assertEqual(by_id["module_architecture.baseline_debt"]["details"]["baseline_declared_count"], 0)
        self.assertEqual(by_id["module_architecture.baseline_debt"]["details"]["observed_keys"], pending_keys)
        self.assertEqual(by_id["module_architecture.dynamic_coupling"]["status"], "PASS")
        self.assertEqual(by_id["module_architecture.dynamic_coupling"]["details"]["dynamic_coupling"], [])
        self.assertEqual(by_id["solid.adapter_contracts"]["status"], "NOT_RUN")
        self.assertEqual(by_id["context_continuity.compaction_staleness"]["status"], "NOT_RUN")
        self.assertEqual(by_id["coverage.real_project"]["status"], "NOT_RUN")
        self.assertEqual(by_id["release_bom.real_platform_candidate"]["status"], "PARTIAL")
        self.assertEqual(by_id["runtime.live_environment"]["status"], "BLOCKED")
        self.assertEqual(by_id["independent_acceptance.qualification_gates"]["status"], "NOT_RUN")

    def test_preservation_dependency_and_historical_baseline_evidence(self) -> None:
        r = self.receipt
        preservation = r["preservation"]
        self.assertTrue(preservation["all_required_commits_present_and_ancestors"])
        self.assertTrue(preservation["baseline_test_files_preserved"])
        self.assertEqual(preservation["baseline_test_files_at_base"], 71)
        self.assertGreaterEqual(preservation["baseline_test_files_at_head"], 79)
        self.assertEqual(preservation["baseline_test_files_missing"], [])
        self.assertEqual(preservation["baseline_test_files_changed"], [])
        self.assertEqual(
            preservation["worktree_clean"], preservation["dirty_entry_count"] == 0
        )
        self.assertIn("dbbcb71822effe3149379c2e00f9b9238343a04a", [c["sha"] for c in preservation["required_commits"]])

        historical = r["historical_baseline"]
        self.assertEqual(historical["status"], "PASS")
        self.assertEqual(historical["search_result"], "FOUND")
        self.assertEqual(historical["commit_with_49_test_files"], aq.HISTORICAL_49_COMMIT)
        self.assertEqual(historical["test_files_at_that_commit"], 49)
        self.assertFalse(historical["runnable_49_test_suite_found"])
        self.assertIn("test files", historical["interpretation"])

        analysis = r["dependency_analysis"]
        self.assertEqual(aq.EXPECTED_BASELINE_KEYS, ())
        self.assertEqual(analysis["baseline_debt_expected_count"], 0)
        self.assertEqual(analysis["baseline_debt_observed_count"], 0)
        self.assertEqual(analysis["missing_baseline_debt_keys"], [])
        self.assertEqual(analysis["baseline_debt_keys"], [])
        self.assertEqual(analysis["dynamic_coupling"], [])
        self.assertEqual(analysis["before"]["violation_count"], 0)
        pending_keys = _pending_helper_keys()
        self.assertEqual(analysis["after"]["violation_count"], len(pending_keys))
        self.assertEqual(analysis["after"]["module_cycle_count"], 0)
        self.assertEqual(analysis["after"]["context_cycle_count"], 0)
        self.assertEqual(analysis["delta"]["violation_count"], len(pending_keys))
        policy = json.loads((ROOT / "architecture" / "module-boundaries.json").read_text(encoding="utf-8"))
        mapped = any(
            "tools.architecture_qualification" in ctx.get("owned_module_patterns", [])
            for ctx in policy["bounded_contexts"]
        )
        if mapped:
            if pending_keys:
                self.assertEqual(
                    analysis["after"]["module_count"],
                    analysis["before"]["module_count"] + len(PENDING_HELPER_MODULES),
                )
                self.assertEqual(
                    analysis["delta"]["module_count"], len(PENDING_HELPER_MODULES)
                )
                self.assertGreaterEqual(analysis["delta"]["module_edge_count"], 0)
            else:
                self.assertEqual(analysis["after"]["module_count"], analysis["before"]["module_count"])
                self.assertEqual(analysis["delta"]["module_count"], 0)
                self.assertEqual(analysis["delta"]["module_edge_count"], 0)
        else:
            self.assertEqual(analysis["after"]["module_count"], analysis["before"]["module_count"] + 1)
            self.assertEqual(analysis["delta"]["module_count"], 1)

        by_id = {c["id"]: c for c in r["checks"]}
        new_keys = by_id["module_architecture.ratchet"]["details"]["new_violation_keys"]
        if not mapped:
            self.assertIn("module|tools.architecture_qualification|UNMAPPED_MODULE", new_keys)
            self.assertEqual(by_id["module_architecture.ratchet"]["status"], "FAIL")
        else:
            self.assertEqual(
                by_id["module_architecture.ratchet"]["status"],
                "FAIL" if pending_keys else "PASS",
            )
            self.assertEqual(new_keys, pending_keys)

    def test_negative_controls_and_gate_specific_checks(self) -> None:
        r = self.receipt
        self.assertGreaterEqual(len(r["negative_controls"]), 20)
        self.assertTrue(all(c["rejected"] is True for c in r["negative_controls"]), [
            c["id"] for c in r["negative_controls"] if not c["rejected"]
        ])
        control_ids = {c["id"] for c in r["negative_controls"]}
        for expected in (
            "arch_gov.forbidden_dependency",
            "arch_gov.circular_dependency",
            "arch_gov.infrastructure_leak",
            "arch_gov.expired_exception",
            "arch_gov.out_of_scope_exception",
            "arch_gov.invalid_profile",
            "module_arch.forbidden_dependency",
            "module_arch.cycle",
            "module_arch.unmapped",
            "database.unauthorized_cross_module_write",
            "database.missing_migration",
            "database.writable_xplan_task_state",
            "contracts.invalid_openapi",
            "contracts.invalid_yaml",
            "contracts.breaking_openapi_diff",
            "contracts.stale_reference",
            "coverage.test_counts_only",
            "release_bom.invalid_bom",
            "evidence.missing_path",
            "evidence.stale",
            "evidence.wrong_sha",
            "evidence.pipeline_only_claim",
            "evidence.docs_folder_claim",
        ):
            self.assertIn(expected, control_ids)
        by_id = {c["id"]: c for c in r["checks"]}
        self.assertEqual(by_id["architecture_governance.valid_hexagonal"]["status"], "PASS")
        self.assertEqual(by_id["architecture_governance.approved_exception"]["status"], "PASS")
        self.assertEqual(by_id["database.static_validation"]["status"], "PASS")
        self.assertEqual(by_id["database.xplan_task_authority"]["status"], "PASS")
        self.assertEqual(by_id["database.replay"]["status"], "NOT_RUN")
        self.assertEqual(by_id["contracts.canon_discovery"]["status"], "PASS")
        self.assertTrue(by_id["contracts.canon_discovery"]["details"]["idempotent"])
        self.assertGreater(by_id["contracts.canon_discovery"]["details"]["owner_unknown"], 0)
        self.assertGreater(by_id["contracts.canon_discovery"]["details"]["consumers_unresolved"], 0)
        self.assertEqual(by_id["coverage.fixture_cases"]["status"], "PASS")
        self.assertEqual(by_id["release_bom.draft_contract"]["status"], "PASS")
        self.assertEqual(by_id["release_bom.draft_contract"]["details"]["acceptance_status"], "NOT_RUN")
        self.assertEqual(by_id["release_bom.rc_fixture_contract"]["status"], "PASS")
        self.assertIn(by_id["external_projects.x2b_architecture_evidence"]["status"], ("PARTIAL", "UNKNOWN"))
        self.assertEqual(by_id["external_projects.4prime_architecture_evidence"]["status"], "UNKNOWN")
        self.assertFalse(by_id["external_projects.4prime_architecture_evidence"]["details"]["approved_canon"])
        for check in r["checks"]:
            if check["id"].startswith("baseline_tests."):
                self.assertEqual(check["status"], "NOT_RUN")

    def test_no_secrets_in_receipt_or_out_file(self) -> None:
        self.assertNotIn(CANARY, self.proc1.stdout)
        self.assertNotIn(CANARY, self.proc1.stderr)
        self.assertNotIn(CANARY, self.receipt_file_text)
        self.assertNotIn("BEGIN PRIVATE KEY", self.proc1.stdout)

    def test_deterministic_second_run_makes_no_repo_writes(self) -> None:
        def snapshot() -> tuple[str, set[str]]:
            status = _run(["git", "-C", str(ROOT), "status", "--porcelain=v1", "--untracked-files=all"], cwd=ROOT).stdout
            files = set()
            for path in ROOT.rglob("*"):
                if ".git" in path.parts or "__pycache__" in path.parts:
                    continue
                if path.is_file():
                    files.add(str(path.relative_to(ROOT)))
            return status, files

        before_status, before_files = snapshot()
        out2 = self.tmp_path / "receipt-2.json"
        env = {**ENV, "ALPHADEV_SECRET_CANARY": CANARY}
        proc2 = _run(
            [
                sys.executable,
                "-m",
                "tools.architecture_qualification",
                "qualify",
                "--root", str(ROOT),
                "--observed-at", OBSERVED,
                "--skip-baseline-tests",
                "--skip-replay",
                "--out", str(out2),
            ],
            env=env,
            timeout=600,
        )
        after_status, after_files = snapshot()
        self.assertEqual(proc2.returncode, 1, proc2.stderr)
        self.assertEqual(self.proc1.stdout, proc2.stdout, "qualification receipt must be deterministic")
        self.assertEqual(json.loads(self.proc1.stdout), json.loads(proc2.stdout))
        self.assertEqual(before_status, after_status)
        self.assertEqual(before_files, after_files)
        self.assertTrue(out2.is_file())
        self.assertNotIn(CANARY, proc2.stdout)

    def test_local_component_status_fail_closed_on_unmapped_tool_failure(self) -> None:
        checks = [
            {
                "id": "baseline_tests.test_module_architecture",
                "kind": "control",
                "status": "FAIL",
                "details": {"failed_tests": ["test_checked_in_baseline_matches_current_policy_and_prevents_new_debt"]},
            },
            {
                "id": "module_architecture.ratchet",
                "kind": "state",
                "status": "FAIL",
                "details": {"new_violation_keys": ["module|tools.architecture_qualification|UNMAPPED_MODULE"]},
            },
        ]
        controls = [{"rejected": True}]
        baseline = {"skipped_by_flag": False, "modules_passed": 0, "modules_total": 8}
        self.assertEqual(
            aq._local_component_status(checks, controls, "PASS", baseline), "PARTIAL"
        )
        unexpected = copy.deepcopy(checks)
        unexpected[1]["details"]["new_violation_keys"] = ["edge|tools.x->tools.y|FORBIDDEN_CROSS_CONTEXT"]
        self.assertEqual(
            aq._local_component_status(unexpected, controls, "PASS", baseline), "FAIL"
        )
        self.assertEqual(
            aq._local_component_status(checks, [{"rejected": False}], "PASS", baseline), "FAIL"
        )
        skipped = {"skipped_by_flag": True, "modules_passed": 0, "modules_total": 8}
        self.assertEqual(
            aq._local_component_status(checks, controls, "PASS", skipped), "PARTIAL"
        )

    def test_wrong_source_sha_and_missing_git_inputs_rejected(self) -> None:
        wrong = "b" * 40
        proc = _run_tool(
            [
                "tools.architecture_qualification", "qualify",
                "--root", str(ROOT), "--source-sha", wrong,
                "--observed-at", OBSERVED,
            ],
            timeout=60,
        )
        self.assertEqual(proc.returncode, 2)
        err = json.loads(proc.stdout)
        self.assertEqual(err["status"], "INPUT_ERROR")
        self.assertIn("does not match Git HEAD", err["error"])
        with tempfile.TemporaryDirectory(prefix="aq-empty-") as td:
            proc2 = _run_tool(
                ["tools.architecture_qualification", "qualify", "--root", td, "--observed-at", OBSERVED],
                timeout=60,
            )
            self.assertEqual(proc2.returncode, 2)
            self.assertEqual(json.loads(proc2.stdout)["status"], "INPUT_ERROR")

    def test_database_replay_path_when_postgres_binaries_available(self) -> None:
        if not all(shutil.which(name) for name in ("initdb", "pg_ctl", "psql")):
            self.skipTest("PostgreSQL local binaries unavailable")
        harness = aq.QualificationHarness(
            ROOT,
            observed_at=OBSERVED,
            baseline_sha=aq.INTEGRATED_BASE_COMMIT,
            run_baseline_tests=False,
            run_replay=True,
        )
        harness.check_database()
        check = next(c for c in harness.checks if c["id"] == "database.replay")
        self.assertEqual(check["status"], "PASS", check)
        self.assertTrue(check["details"]["disposable_replay"]["cleanup_removed"])
        self.assertFalse(check["details"]["disposable_replay"]["existing_server_used"])
        self.assertFalse(check["details"]["disposable_replay"]["network_listener"])
        self.assertTrue(check["details"]["cluster_leak_free"])
        self.assertIn("cross-module", check["details"]["cross_module_write_denied_detail"])
        self.assertNotIn("/tmp", check["command"])
        self.assertNotIn("/private/var", check["command"])


class IndependentGateNegativeTests(unittest.TestCase):
    def _temp_git_repo(self, files: dict[str, str]) -> tuple[tempfile.TemporaryDirectory[str], Path]:
        td = tempfile.TemporaryDirectory(prefix="aq-gate-")
        repo = Path(td.name) / "repo"
        repo.mkdir(parents=True)
        for rel, content in files.items():
            path = repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        _init_repo(repo)
        return td, repo

    def test_architecture_governance_rejects_forbidden_cycle_leak_and_accepts_valid(self) -> None:
        fixtures = ROOT / "tests" / "fixtures" / "architecture_governance"
        cases = (
            ("forbidden_dependency", "FORBIDDEN_DEPENDENCY"),
            ("circular_dependency", "CIRCULAR_DEPENDENCY"),
            ("infrastructure_leak", "DOMAIN_IO_LEAK"),
        )
        for name, expected_code in cases:
            with self.subTest(fixture=name):
                with tempfile.TemporaryDirectory(prefix="aq-ag-") as td:
                    repo = Path(td) / "repo"
                    shutil.copytree(fixtures / name, repo)
                    _init_repo(repo)
                    proc = _run_tool(
                        [
                            "tools.architecture_governance", "validate",
                            "--repo", str(repo),
                            "--profile", str(repo / "profile.json"),
                            "--observed-at", OBSERVED,
                        ]
                    )
                self.assertEqual(proc.returncode, 1)
                payload = json.loads(proc.stdout)
                self.assertEqual(payload["status"], "FAIL")
                self.assertIn(expected_code, _codes(payload))
        with tempfile.TemporaryDirectory(prefix="aq-ag-valid-") as td:
            repo = Path(td) / "repo"
            shutil.copytree(fixtures / "valid_hexagonal", repo)
            _init_repo(repo)
            proc = _run_tool(
                [
                    "tools.architecture_governance", "validate",
                    "--repo", str(repo),
                    "--profile", str(repo / "profile.json"),
                    "--observed-at", OBSERVED,
                ]
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "PASS")
            self.assertEqual(payload["violations"], [])
        with tempfile.TemporaryDirectory(prefix="aq-ag-ex-") as td:
            repo = Path(td) / "repo"
            shutil.copytree(fixtures / "approved_exception", repo)
            profile = json.loads((repo / "profile.json").read_text(encoding="utf-8"))
            exp = copy.deepcopy(profile)
            exp["exceptions"][0]["expires_at"] = "2020-01-01T00:00:00Z"
            (repo / "profile.json").write_text(json.dumps(exp, indent=2), encoding="utf-8")
            _init_repo(repo)
            proc = _run_tool(
                [
                    "tools.architecture_governance", "validate",
                    "--repo", str(repo),
                    "--profile", str(repo / "profile.json"),
                    "--observed-at", OBSERVED,
                ]
            )
            self.assertEqual(proc.returncode, 1)
            self.assertIn("FORBIDDEN_DEPENDENCY", _codes(json.loads(proc.stdout)))

    def test_module_architecture_rejects_forbidden_cycle_unmapped_via_cli(self) -> None:
        fixtures = ROOT / "tests" / "fixtures" / "module_architecture"
        policy = str(ROOT / "architecture" / "module-boundaries.json")
        cases = (
            ("forbidden_dependency", "edge|tools.document_worker->tools.wiki_engine|FORBIDDEN_CROSS_CONTEXT"),
            ("cycle", "cycle:module|tools.document_maintenance,tools.document_worker"),
            ("unmapped", "module|tools.mystery_module|UNMAPPED_MODULE"),
        )
        for name, expected_key in cases:
            with self.subTest(fixture=name):
                inv = _run_tool(
                    [
                        "tools.module_architecture", "inventory",
                        "--root", str(fixtures / name),
                        "--policy", policy,
                        "--observed-at", OBSERVED,
                        "--json",
                    ]
                )
                self.assertEqual(inv.returncode, 0, inv.stderr)
                inv_payload = json.loads(inv.stdout)
                with tempfile.TemporaryDirectory(prefix="aq-mod-") as td:
                    baseline = Path(td) / "baseline.json"
                    baseline.write_text(
                        json.dumps(
                            {
                                "schema": "alphadev.module-architecture-baseline/v1",
                                "status": "MEASURED",
                                "policy_digest_sha256": inv_payload["policy"]["digest_sha256"],
                                "baseline_violations": [],
                                "generated_at": OBSERVED,
                            }
                        ),
                        encoding="utf-8",
                    )
                    chk = _run_tool(
                        [
                            "tools.module_architecture", "check",
                            "--root", str(fixtures / name),
                            "--policy", policy,
                            "--baseline", str(baseline),
                            "--observed-at", OBSERVED,
                            "--json",
                        ]
                    )
                self.assertEqual(chk.returncode, 1)
                payload = json.loads(chk.stdout)
                self.assertEqual(payload["status"], "FAIL")
                self.assertIn(expected_key, payload["baseline_comparison"]["new_violation_keys"])

    def _make_db_repo(self, base: Path) -> Path:
        repo = base / "repo"
        shutil.copytree(ROOT / "database", repo / "database")
        (repo / "contracts").mkdir(parents=True)
        shutil.copy2(ROOT / "contracts" / "data-ownership.schema.json", repo / "contracts" / "data-ownership.schema.json")
        (repo / "docs" / "architecture").mkdir(parents=True)
        shutil.copy2(
            ROOT / "docs" / "architecture" / "AD-01-DATA-BOUNDARIES.md",
            repo / "docs" / "architecture" / "AD-01-DATA-BOUNDARIES.md",
        )
        _init_repo(repo)
        return repo

    def test_database_boundaries_rejects_unauthorized_write_and_missing_migration(self) -> None:
        mutations = ROOT / "tests" / "fixtures" / "data_boundaries" / "mutations"
        with tempfile.TemporaryDirectory(prefix="aq-db-") as td:
            repo = self._make_db_repo(Path(td) / "write")
            grant = repo / "database" / "alphadev" / "grants" / "0001_module_grants.sql"
            grant.write_text(
                grant.read_text(encoding="utf-8") + "\n" + (mutations / "cross_module_grant.sql").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            _git(repo, "add", "-A")
            _git(repo, "commit", "-q", "-m", "unauthorized grant")
            proc = _run_tool(["tools.data_boundaries", "validate", "--root", str(repo), "--format", "json"])
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "FAIL")
            self.assertIn("CROSS_MODULE_WRITE_GRANT", _codes(payload))
        with tempfile.TemporaryDirectory(prefix="aq-db-missing-") as td:
            repo = self._make_db_repo(Path(td) / "missing")
            (repo / "database" / "alphadev" / "context" / "migrations" / "0001_init.sql").unlink()
            _git(repo, "add", "-A")
            _git(repo, "commit", "-q", "-m", "remove migration")
            proc = _run_tool(["tools.data_boundaries", "validate", "--root", str(repo), "--format", "json"])
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "FAIL")
            self.assertIn("MISSING_MIGRATION_FILE", _codes(payload))
        with tempfile.TemporaryDirectory(prefix="aq-db-xplan-") as td:
            repo = self._make_db_repo(Path(td) / "xplan")
            ownership_path = repo / "database" / "alphadev" / "ownership.json"
            ownership = json.loads(ownership_path.read_text(encoding="utf-8"))
            core = next(m for m in ownership["modules"] if m["name"] == "core")
            ext = next(t for t in core["tables"] if t["name"] == "external_task_refs")
            ext["columns"].insert(ext["columns"].index("identifier") + 1, "status")
            ownership_path.write_text(json.dumps(ownership, indent=2), encoding="utf-8")
            migration = repo / "database" / "alphadev" / "core" / "migrations" / "0001_init.sql"
            migration.write_text(
                migration.read_text(encoding="utf-8").replace(
                    "    identifier text,\n", "    identifier text,\n    status text,\n"
                ),
                encoding="utf-8",
            )
            _git(repo, "add", "-A")
            _git(repo, "commit", "-q", "-m", "writable task state")
            proc = _run_tool(["tools.data_boundaries", "validate", "--root", str(repo), "--format", "json"])
            self.assertEqual(proc.returncode, 1)
            self.assertIn("XPLAN_WRITABLE_STATE_COLUMNS", _codes(json.loads(proc.stdout)))

    def test_canon_registry_rejects_invalid_openapi_yaml_breaking_and_stale(self) -> None:
        fixtures = ROOT / "tests" / "fixtures" / "canon_registry"
        openapi = (fixtures / "openapi" / "semantic-invalid.json").read_text(encoding="utf-8")
        duplicate_yaml = (fixtures / "yaml" / "duplicate-policy-json.yaml").read_text(encoding="utf-8")
        for label, files, expected_prefix in (
            ("openapi", {"contracts/openapi.json": openapi, "AGENTS.md": "# Fixture\n"}, "OPENAPI_"),
            ("yaml", {"policies/duplicate.yaml": duplicate_yaml}, "YAML_DUPLICATE_KEY"),
        ):
            with self.subTest(case=label):
                td, repo = self._temp_git_repo(files)
                try:
                    reg_path = Path(td.name) / "registry.json"
                    disc = _run_tool(
                        ["tools.canon_registry", "discover", "--repo", str(repo), "--observed-at", OBSERVED]
                    )
                    self.assertEqual(disc.returncode, 0, disc.stderr)
                    reg_path.write_text(disc.stdout, encoding="utf-8")
                    val = _run_tool(
                        [
                            "tools.canon_registry", "validate",
                            "--repo", str(repo),
                            "--registry", str(reg_path),
                            "--observed-at", OBSERVED,
                        ]
                    )
                    self.assertEqual(val.returncode, 1)
                    payload = json.loads(val.stdout)
                    self.assertEqual(payload["status"], "FAIL")
                    codes = _codes(payload)
                    if expected_prefix.endswith("_"):
                        self.assertTrue(any(c.startswith(expected_prefix) for c in codes), codes)
                    else:
                        self.assertIn(expected_prefix, codes)
                finally:
                    td.cleanup()

        diff = _run_tool(
            [
                "tools.canon_registry", "diff", "--kind", "openapi",
                "--baseline", str(fixtures / "openapi" / "baseline.json"),
                "--target", str(fixtures / "openapi" / "target-breaking.json"),
                "--observed-at", OBSERVED,
            ]
        )
        self.assertEqual(diff.returncode, 1)
        payload = json.loads(diff.stdout)
        self.assertEqual(payload["status"], "FAIL")
        self.assertIn("API_PATH_REMOVED", _codes(payload))

        openapi_baseline = (fixtures / "openapi" / "baseline.json").read_text(encoding="utf-8")
        td, repo = self._temp_git_repo(
            {"contracts/openapi.json": openapi_baseline, "AGENTS.md": "# Fixture\n"}
        )
        try:
            reg_path = Path(td.name) / "registry.json"
            disc = _run_tool(["tools.canon_registry", "discover", "--repo", str(repo), "--observed-at", OBSERVED])
            self.assertEqual(disc.returncode, 0, disc.stderr)
            reg_path.write_text(disc.stdout, encoding="utf-8")
            changed = json.loads(openapi_baseline)
            changed["info"]["version"] = "9.9.9-stale"
            (repo / "contracts" / "openapi.json").write_text(json.dumps(changed, indent=2), encoding="utf-8")
            verify = _run_tool(
                [
                    "tools.canon_registry", "verify",
                    "--repo", str(repo),
                    "--registry", str(reg_path),
                    "--observed-at", OBSERVED,
                ]
            )
            self.assertEqual(verify.returncode, 1)
            payload = json.loads(verify.stdout)
            self.assertEqual(payload["status"], "FAIL")
            codes = _codes(payload)
            self.assertIn("SOURCE_CONTENT_CHANGED", codes)
            self.assertIn("STALE_REFERENCE", codes)
        finally:
            td.cleanup()

    def test_coverage_and_release_bom_negative_gates(self) -> None:
        cov = ROOT / "tests" / "fixtures" / "coverage_governance"
        counts = _run_tool(
            [
                "tools.coverage_governance",
                "--report", str(cov / "test_counts_only.json"),
                "--project-id", "TEST-FIXTURE-NOT-REAL-COVERAGE",
                "--repository-id", "alpha-wiki-creator",
                "--source-sha", _git(ROOT, "rev-parse", "HEAD"),
                "--observed-at", OBSERVED,
            ]
        )
        self.assertEqual(counts.returncode, 0, counts.stderr)
        payload = json.loads(counts.stdout)
        self.assertEqual(payload["status"], "UNKNOWN")
        self.assertIsNone(payload["summary"]["percentage"])
        self.assertIsNone(payload["summary"]["numerator"])
        no_report = _run_tool(
            [
                "tools.coverage_governance",
                "--project-id", "alpha-wiki-creator",
                "--repository-id", "alpha-wiki-creator",
                "--source-sha", _git(ROOT, "rev-parse", "HEAD"),
                "--observed-at", OBSERVED,
                "--reason", "no native report",
            ]
        )
        self.assertEqual(no_report.returncode, 0, no_report.stderr)
        self.assertEqual(json.loads(no_report.stdout)["status"], "NOT_RUN")
        fixture = _run_tool(
            [
                "tools.coverage_governance",
                "--report", str(cov / "coverage_py_report.json"),
                "--policy", str(cov / "policy_critical.json"),
                "--project-id", "TEST-FIXTURE-NOT-REAL-COVERAGE",
                "--repository-id", "alpha-wiki-creator",
                "--source-sha", _git(ROOT, "rev-parse", "HEAD"),
                "--observed-at", OBSERVED,
            ]
        )
        self.assertEqual(fixture.returncode, 0, fixture.stderr)
        fixture_payload = json.loads(fixture.stdout)
        self.assertEqual(fixture_payload["status"], "PASS")
        self.assertEqual(fixture_payload["summary"]["percentage"], 80.0)

        head = _git(ROOT, "rev-parse", "HEAD")
        invalid = _run_tool(
            [
                "tools.release_bom", "validate",
                "--bom", str(FIXTURES / "release_bom_invalid.json"),
                "--mode", "draft",
                "--source-sha", head,
                "--observed-at", OBSERVED,
            ]
        )
        self.assertEqual(invalid.returncode, 1)
        payload = json.loads(invalid.stdout)
        self.assertEqual(payload["status"], "FAIL")
        codes = {f["code"] for f in payload["findings"]}
        self.assertIn("INVALID_GIT_SHA", codes)
        self.assertIn("UNPINNED_DEPENDENCY", codes)
        draft = _run_tool(
            [
                "tools.release_bom", "validate",
                "--bom", str(ROOT / "tests" / "fixtures" / "release_bom" / "draft_bom.json"),
                "--mode", "draft",
                "--source-sha", head,
                "--observed-at", OBSERVED,
            ]
        )
        self.assertEqual(draft.returncode, 0, draft.stderr)
        draft_payload = json.loads(draft.stdout)
        self.assertEqual(draft_payload["verdict"], "DRAFT_VALID")
        self.assertEqual(draft_payload["acceptance_status"], "NOT_RUN")
        rc_bom = _run_tool(
            [
                "tools.release_bom", "validate",
                "--bom", str(ROOT / "tests" / "fixtures" / "release_bom" / "release_candidate_bom.json"),
                "--mode", "release_candidate",
                "--artifact-root", str(ROOT / "tests" / "fixtures" / "release_bom" / "artifacts"),
                "--source-sha", head,
                "--observed-at", OBSERVED,
            ]
        )
        self.assertEqual(rc_bom.returncode, 0, rc_bom.stderr)
        rc_payload = json.loads(rc_bom.stdout)
        self.assertEqual(rc_payload["verdict"], "RELEASE_CANDIDATE_VALID")

    def test_evidence_manifest_verification_accepts_valid_and_rejects_negatives(self) -> None:
        schema = _schema()
        valid = _run_tool(
            [
                "tools.architecture_qualification", "verify-evidence",
                "--root", str(ROOT),
                "--manifest", str(FIXTURES / "evidence_valid.json"),
                "--source-sha", SOURCE_SHA,
                "--observed-at", VERIFY_OBSERVED,
                "--max-age-hours", "24",
            ]
        )
        self.assertEqual(valid.returncode, 0, valid.stdout + valid.stderr)
        valid_payload = json.loads(valid.stdout)
        self.assertEqual(valid_payload["status"], "ACCEPTED")
        self.assertTrue(valid_payload["accepted"])
        self.assertEqual(aq.validate_against_schema(valid_payload, schema), [])

        expectations = (
            ("evidence_missing.json", {"MISSING_EVIDENCE"}),
            ("evidence_stale.json", {"STALE_EVIDENCE", "EVIDENCE_STALE"}),
            ("evidence_wrong_sha.json", {"WRONG_SOURCE_SHA"}),
            ("evidence_pipeline_only_claim.json", {"PIPELINE_ONLY_CLAIM"}),
            ("evidence_docs_folder_claim.json", {"NON_INDEPENDENT_CLAIM"}),
        )
        for name, expected_codes in expectations:
            with self.subTest(fixture=name):
                proc = _run_tool(
                    [
                        "tools.architecture_qualification", "verify-evidence",
                        "--root", str(ROOT),
                        "--manifest", str(FIXTURES / name),
                        "--source-sha", SOURCE_SHA,
                        "--observed-at", VERIFY_OBSERVED,
                        "--max-age-hours", "24",
                    ]
                )
                self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                payload = json.loads(proc.stdout)
                self.assertEqual(payload["status"], "REJECTED")
                self.assertFalse(payload["accepted"])
                self.assertEqual(aq.validate_against_schema(payload, schema), [])
                codes = {f["code"] for f in payload["findings"]}
                self.assertTrue(codes & expected_codes, codes)

        # Tampered digest in a temp manifest is rejected.
        manifest = json.loads((FIXTURES / "evidence_valid.json").read_text(encoding="utf-8"))
        manifest["evidence"][0]["sha256"] = "f" * 64
        with tempfile.TemporaryDirectory(prefix="aq-ev-") as td:
            path = Path(td) / "tampered.json"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            proc = _run_tool(
                [
                    "tools.architecture_qualification", "verify-evidence",
                    "--root", str(ROOT),
                    "--manifest", str(path),
                    "--source-sha", SOURCE_SHA,
                    "--observed-at", VERIFY_OBSERVED,
                ]
            )
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertIn("EVIDENCE_DIGEST_MISMATCH", {f["code"] for f in payload["findings"]})

            # Missing manifest and malformed manifest are deterministic input errors (exit 2).
            missing = _run_tool(
                [
                    "tools.architecture_qualification", "verify-evidence",
                    "--root", str(ROOT),
                    "--manifest", str(Path(td) / "does-not-exist.json"),
                    "--source-sha", SOURCE_SHA,
                    "--observed-at", VERIFY_OBSERVED,
                ]
            )
            self.assertEqual(missing.returncode, 2)
            self.assertEqual(json.loads(missing.stdout)["status"], "INPUT_ERROR")
            malformed = Path(td) / "malformed.json"
            malformed.write_text("{not json", encoding="utf-8")
            bad = _run_tool(
                [
                    "tools.architecture_qualification", "verify-evidence",
                    "--root", str(ROOT),
                    "--manifest", str(malformed),
                    "--source-sha", SOURCE_SHA,
                    "--observed-at", VERIFY_OBSERVED,
                ]
            )
            self.assertEqual(bad.returncode, 2)
            self.assertEqual(json.loads(bad.stdout)["status"], "INPUT_ERROR")

    def test_schema_contract_shape_for_checks_verdict_blockers_evidence(self) -> None:
        schema = _schema()
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(len(schema["oneOf"]), 3)
        receipt_def = schema["$defs"]["qualification_receipt"]
        for key in (
            "source_sha",
            "observed_at",
            "status",
            "verdict",
            "qualification_state",
            "checks",
            "negative_controls",
            "blockers",
            "risks",
            "evidence",
            "preservation",
            "historical_baseline",
            "dependency_analysis",
        ):
            self.assertIn(key, receipt_def["required"])
            self.assertIn(key, receipt_def["properties"])
        self.assertIn("claims", schema["$defs"])
        self.assertIn("evidence_manifest", schema["$defs"])
        self.assertIn("evidence_verification_receipt", schema["$defs"])
        for fixture in sorted(FIXTURES.glob("evidence_*.json")):
            manifest = json.loads(fixture.read_text(encoding="utf-8"))
            errors = aq.validate_against_schema(manifest, schema)
            self.assertEqual(errors, [], f"{fixture.name}: {errors}")


if __name__ == "__main__":
    unittest.main()
