"""Tests for the AlphaDev V4 architecture governance validator (AD-01-ARCH)."""

from __future__ import annotations

import ast
import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import architecture_governance as ag

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/architecture_governance"
SCHEMA_PATH = ROOT / "contracts/engineering-architecture.schema.json"
TOOL_PATH = ROOT / "tools/architecture_governance.py"
OBSERVED_AT = "2026-12-23T00:00:00Z"


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _init_git_repo(repo: Path) -> str:
    subprocess.run(
        ["git", "init", "-q", str(repo)], check=True, capture_output=True, text=True
    )
    _git(repo, "add", "-A")
    _git(
        repo,
        "-c",
        "user.name=Architecture Test",
        "-c",
        "user.email=arch-test@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-qm",
        "fixture baseline",
    )
    return _git(repo, "rev-parse", "HEAD")


def _commit_all(repo: Path, message: str = "fixture change") -> str:
    _git(repo, "add", "-A")
    _git(
        repo,
        "-c",
        "user.name=Architecture Test",
        "-c",
        "user.email=arch-test@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-qm",
        message,
    )
    return _git(repo, "rev-parse", "HEAD")


class ArchitectureGovernanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="alphadev-arch-")
        self.addCleanup(self._temp.cleanup)
        self.temp_root = Path(self._temp.name)

    def clone_fixture(self, name: str, *, init_git: bool = True) -> tuple[Path, str | None]:
        target = self.temp_root / f"{name}-{len(list(self.temp_root.iterdir()))}"
        shutil.copytree(FIXTURES / name, target)
        sha = _init_git_repo(target) if init_git else None
        return target, sha

    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(TOOL_PATH), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_schema_contract_has_profiles_receipt_fields_and_statuses(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertIn("$defs", schema)
        profile = schema["$defs"]["profile"]
        receipt = schema["$defs"]["receipt"]
        for field in (
            "schema_version",
            "profile",
            "project_id",
            "repository_id",
            "layers",
            "allowed_dependencies",
            "forbidden_imports",
            "forbidden_boundaries",
            "cycles_policy",
            "domain_isolation",
            "exceptions",
            "validation_method",
            "enforcement_level",
        ):
            self.assertIn(field, profile["properties"])
            self.assertIn(field, profile["required"])
        self.assertEqual(
            profile["properties"]["profile"]["enum"],
            ["backend-hexagonal", "frontend", "documentation", "utility"],
        )
        for layer in ("domain", "application", "ports", "adapters", "composition"):
            self.assertIn(layer, schema["$defs"]["layer"]["enum"])
        exception_props = profile["properties"]["exceptions"]["items"]["properties"]
        for field in ("owner", "reason", "scope", "expires_at", "approval_ref"):
            self.assertIn(field, exception_props)
            self.assertIn(field, profile["properties"]["exceptions"]["items"]["required"])
        for field in (
            "schema_version",
            "record_type",
            "profile",
            "project_id",
            "repository_id",
            "source_sha",
            "baseline_sha",
            "observed_at",
            "status",
            "enforcement_level",
            "violations",
            "evidence_ref",
            "details",
        ):
            self.assertIn(field, receipt["required"])
        self.assertEqual(
            receipt["properties"]["status"]["enum"],
            ["PASS", "FAIL", "PARTIAL", "BLOCKED", "NOT_RUN", "UNKNOWN"],
        )
        finding = schema["$defs"]["finding"]
        for field in ("code", "path", "rule", "message", "source"):
            self.assertIn(field, finding["required"])

    def test_valid_hexagonal_fixture_pass_exact_sha_and_deterministic_receipt(self) -> None:
        repo, sha = self.clone_fixture("valid_hexagonal")
        self.assertIsNotNone(sha)
        profile = ag.load_profile(repo / "profile.json")
        first = ag.validate_repository(
            repo,
            profile,
            observed_at=OBSERVED_AT,
            baseline_sha=sha,
            evidence_ref="evidence:valid-hexagonal",
        )
        second = ag.validate_repository(
            repo,
            profile,
            observed_at=OBSERVED_AT,
            baseline_sha=sha,
            evidence_ref="evidence:valid-hexagonal",
        )
        self.assertEqual(first, second)
        self.assertEqual(ag.receipt_to_json(first), ag.receipt_to_json(second))
        self.assertEqual(first["status"], "PASS")
        self.assertEqual(first["schema_version"], ag.SCHEMA_VERSION)
        self.assertEqual(first["record_type"], "receipt")
        self.assertEqual(first["source_sha"], sha)
        self.assertEqual(first["baseline_sha"], sha)
        self.assertEqual(first["observed_at"], OBSERVED_AT)
        self.assertEqual(first["violations"], [])
        self.assertEqual(first["details"]["source_state"], "clean")
        self.assertTrue(first["details"]["baseline_matches_source"])
        self.assertEqual(first["details"]["file_count"], 6)
        self.assertEqual(first["details"]["edge_count"], 10)
        self.assertEqual(first["details"]["external_import_count"], 2)
        self.assertEqual(first["details"]["exceptions"]["applied"], [])
        self.assertEqual(first["details"]["exceptions"]["suppressed_findings"], [])
        self.assertEqual(_git(repo, "status", "--porcelain"), "")

    def test_cli_validate_exit_codes_and_out_writes_only_receipt(self) -> None:
        repo, sha = self.clone_fixture("valid_hexagonal")
        output = self.temp_root / "out" / "valid-receipt.json"
        result = self.run_cli(
            "validate",
            "--repo",
            str(repo),
            "--profile",
            str(repo / "profile.json"),
            "--observed-at",
            OBSERVED_AT,
            "--evidence-ref",
            "evidence:cli-valid",
            "--out",
            str(output),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "PASS")
        self.assertEqual(payload["source_sha"], sha)
        self.assertEqual(output.read_text(encoding="utf-8"), result.stdout)
        self.assertEqual(_git(repo, "status", "--porcelain"), "")
        self.assertFalse((repo / "out").exists())

        forbidden_repo, _ = self.clone_fixture("forbidden_dependency")
        forbidden_result = self.run_cli(
            "validate",
            "--repo",
            str(forbidden_repo),
            "--profile",
            str(forbidden_repo / "profile.json"),
            "--observed-at",
            OBSERVED_AT,
        )
        self.assertEqual(forbidden_result.returncode, 1)
        forbidden_payload = json.loads(forbidden_result.stdout)
        self.assertEqual(forbidden_payload["status"], "FAIL")
        self.assertIn(
            "FORBIDDEN_DEPENDENCY",
            [item["code"] for item in forbidden_payload["violations"]],
        )

        invalid_result = self.run_cli(
            "validate",
            "--repo",
            str(repo),
            "--profile",
            str(FIXTURES / "invalid_profile.json"),
        )
        self.assertEqual(invalid_result.returncode, 2)
        self.assertEqual(invalid_result.stdout, "")
        error_payload = json.loads(invalid_result.stderr)
        self.assertEqual(error_payload["status"], "FAIL")
        self.assertEqual(error_payload["error"], "ProfileError")

    def test_cli_preset_default_backend_hexagonal_passes_valid_fixture(self) -> None:
        repo, sha = self.clone_fixture("valid_hexagonal")
        result = self.run_cli(
            "validate",
            "--repo",
            str(repo),
            "--observed-at",
            OBSERVED_AT,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["profile"], "backend-hexagonal")
        self.assertEqual(payload["status"], "PASS")
        self.assertEqual(payload["source_sha"], sha)

    def test_forbidden_dependency_fails_with_structured_finding(self) -> None:
        repo, _ = self.clone_fixture("forbidden_dependency")
        profile = ag.load_profile(repo / "profile.json")
        receipt = ag.validate_repository(
            repo, profile, observed_at=OBSERVED_AT, evidence_ref="evidence:forbidden"
        )
        self.assertEqual(receipt["status"], "FAIL")
        findings = [
            item
            for item in receipt["violations"]
            if item["code"] == "FORBIDDEN_DEPENDENCY"
        ]
        self.assertEqual(len(findings), 1)
        finding = findings[0]
        self.assertEqual(finding["path"], "application/service.py")
        self.assertEqual(finding["rule"], "allowed_dependencies")
        self.assertEqual(finding["source"], "application")
        self.assertEqual(finding["line"], 1)
        self.assertIn("adapters", finding["message"])
        for key in ("code", "path", "rule", "message", "source", "severity"):
            self.assertIn(key, finding)

    def test_circular_dependency_fails_and_allow_policy_reports_cycle_only(self) -> None:
        repo, _ = self.clone_fixture("circular_dependency")
        profile = ag.load_profile(repo / "profile.json")
        receipt = ag.validate_repository(
            repo, profile, observed_at=OBSERVED_AT, evidence_ref="evidence:cycle"
        )
        self.assertEqual(receipt["status"], "FAIL")
        cycles = [item for item in receipt["violations"] if item["code"] == "CIRCULAR_DEPENDENCY"]
        self.assertEqual(len(cycles), 1)
        self.assertEqual(cycles[0]["cycle"], ["domain/a.py", "domain/b.py"])
        self.assertEqual(cycles[0]["rule"], "cycles_policy")
        self.assertEqual(receipt["details"]["cycles"], [["domain/a.py", "domain/b.py"]])

        allowed_profile = copy.deepcopy(profile)
        allowed_profile["cycles_policy"] = {"policy": "allow", "scope": "module"}
        allowed = ag.validate_repository(
            repo,
            allowed_profile,
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:cycle-allowed",
        )
        self.assertEqual(allowed["status"], "PASS")
        self.assertEqual(allowed["violations"], [])
        self.assertEqual(allowed["details"]["cycles"], [["domain/a.py", "domain/b.py"]])

    def test_infrastructure_leak_into_domain_fails(self) -> None:
        repo, _ = self.clone_fixture("infrastructure_leak")
        profile = ag.load_profile(repo / "profile.json")
        receipt = ag.validate_repository(
            repo, profile, observed_at=OBSERVED_AT, evidence_ref="evidence:leak"
        )
        self.assertEqual(receipt["status"], "FAIL")
        codes = {item["code"] for item in receipt["violations"]}
        self.assertIn("DOMAIN_IO_LEAK", codes)
        self.assertIn("DOMAIN_LAYER_LEAK", codes)
        self.assertIn("FORBIDDEN_IMPORT", codes)
        self.assertIn("FORBIDDEN_BOUNDARY", codes)
        self.assertIn("FORBIDDEN_DEPENDENCY", codes)
        for item in receipt["violations"]:
            self.assertEqual(item["path"], "domain/order.py")
            self.assertEqual(item["source"], "domain")
            self.assertTrue(item["severity"] == "error")
            self.assertTrue(item["message"])

    def test_approved_scoped_exception_pass_and_expired_or_out_of_scope_fail(self) -> None:
        repo, _ = self.clone_fixture("approved_exception")
        profile = ag.load_profile(repo / "profile.json")
        receipt = ag.validate_repository(
            repo, profile, observed_at=OBSERVED_AT, evidence_ref="evidence:exception"
        )
        self.assertEqual(receipt["status"], "PASS")
        self.assertEqual(receipt["violations"], [])
        applied = receipt["details"]["exceptions"]["applied"]
        self.assertEqual(len(applied), 1)
        self.assertEqual(applied[0]["id"], "EX-APP-001")
        self.assertEqual(applied[0]["matched_count"], 1)
        suppressed = receipt["details"]["exceptions"]["suppressed_findings"]
        self.assertEqual(len(suppressed), 1)
        self.assertEqual(suppressed[0]["exception_id"], "EX-APP-001")
        self.assertEqual(suppressed[0]["finding"]["code"], "FORBIDDEN_DEPENDENCY")
        self.assertEqual(suppressed[0]["finding"]["path"], "application/service.py")
        self.assertEqual(suppressed[0]["approval_ref"], "ADR-0001 approved 2026-12-23")

        expired_profile = copy.deepcopy(profile)
        expired_profile["exceptions"][0]["expires_at"] = "2020-01-01T00:00:00Z"
        expired = ag.validate_repository(
            repo,
            expired_profile,
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:exception-expired",
        )
        self.assertEqual(expired["status"], "FAIL")
        self.assertIn(
            "FORBIDDEN_DEPENDENCY",
            [item["code"] for item in expired["violations"]],
        )
        self.assertEqual(expired["details"]["exceptions"]["applied"], [])
        self.assertEqual(expired["details"]["exceptions"]["suppressed_findings"], [])
        expired_details = expired["details"]["exceptions"]["expired"]
        self.assertEqual(len(expired_details), 1)
        self.assertEqual(expired_details[0]["id"], "EX-APP-001")
        self.assertEqual(expired_details[0]["matched_findings"], 1)

        out_of_scope_profile = copy.deepcopy(profile)
        out_of_scope_profile["exceptions"][0]["scope"]["path"] = "application/other.py"
        out_of_scope = ag.validate_repository(
            repo,
            out_of_scope_profile,
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:exception-scope",
        )
        self.assertEqual(out_of_scope["status"], "FAIL")
        self.assertIn(
            "FORBIDDEN_DEPENDENCY",
            [item["code"] for item in out_of_scope["violations"]],
        )
        self.assertEqual(out_of_scope["details"]["exceptions"]["applied"], [])
        self.assertEqual(
            out_of_scope["details"]["exceptions"]["unused"][0]["id"], "EX-APP-001"
        )

        wrong_rule_profile = copy.deepcopy(profile)
        wrong_rule_profile["exceptions"][0]["scope"]["rule"] = "FORBIDDEN_BOUNDARY"
        wrong_rule = ag.validate_repository(
            repo,
            wrong_rule_profile,
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:exception-rule",
        )
        self.assertEqual(wrong_rule["status"], "FAIL")
        self.assertIn(
            "FORBIDDEN_DEPENDENCY",
            [item["code"] for item in wrong_rule["violations"]],
        )
        self.assertEqual(wrong_rule["details"]["exceptions"]["applied"], [])

    def test_unmapped_and_unresolved_modules_are_explicit_not_pass(self) -> None:
        repo, _ = self.clone_fixture("valid_hexagonal")
        (repo / "misc").mkdir()
        (repo / "misc" / "orphan.py").write_text("VALUE = 1\n", encoding="utf-8")
        (repo / "application" / "bad_import.py").write_text(
            "from .missing import thing\n", encoding="utf-8"
        )
        _commit_all(repo, "add unmapped and unresolved modules")
        profile = ag.load_profile(repo / "profile.json")
        # An exception must not be able to hide unresolved/unknown findings.
        profile["exceptions"] = [
            {
                "id": "EX-HIDE-UNKNOWN",
                "owner": "Architecture Lead",
                "reason": "attempt to hide unresolved findings",
                "scope": {"path": "misc/orphan.py", "rule": "UNMAPPED_MODULE"},
                "expires_at": "2099-12-31T23:59:59Z",
                "approval_ref": "should-not-apply",
            }
        ]
        receipt = ag.validate_repository(
            repo, profile, observed_at=OBSERVED_AT, evidence_ref="evidence:unresolved"
        )
        self.assertEqual(receipt["status"], "PARTIAL")
        codes = {item["code"] for item in receipt["violations"]}
        self.assertIn("UNMAPPED_MODULE", codes)
        self.assertIn("UNRESOLVED_IMPORT", codes)
        self.assertEqual(receipt["details"]["unmapped_modules"], ["misc/orphan.py"])
        self.assertEqual(len(receipt["details"]["unresolved_imports"]), 1)
        self.assertEqual(
            receipt["details"]["unresolved_imports"][0]["path"],
            "application/bad_import.py",
        )
        self.assertEqual(receipt["details"]["exceptions"]["applied"], [])
        self.assertEqual(receipt["details"]["exceptions"]["suppressed_findings"], [])
        unmapped = next(item for item in receipt["violations"] if item["code"] == "UNMAPPED_MODULE")
        self.assertEqual(unmapped["source"], "UNKNOWN")
        self.assertIn("UNRESOLVED", unmapped["message"])

    def test_no_source_files_is_not_run_and_not_pass(self) -> None:
        repo, _ = self.clone_fixture("valid_hexagonal")
        profile = ag.load_profile(repo / "profile.json")
        profile["validation_method"]["source_roots"] = ["nonexistent"]
        receipt = ag.validate_repository(
            repo, profile, observed_at=OBSERVED_AT, evidence_ref="evidence:not-run"
        )
        self.assertEqual(receipt["status"], "NOT_RUN")
        codes = {item["code"] for item in receipt["violations"]}
        self.assertIn("NO_SOURCE_FILES", codes)
        self.assertIn("SOURCE_ROOT_MISSING", codes)
        cli = self.run_cli(
            "validate-profile",
            str(FIXTURES / "valid_hexagonal" / "profile.json"),
            "--format",
            "text",
        )
        self.assertEqual(cli.returncode, 0)

    def test_non_git_source_sha_is_unknown_and_not_pass(self) -> None:
        repo, _ = self.clone_fixture("valid_hexagonal", init_git=False)
        profile = ag.load_profile(repo / "profile.json")
        receipt = ag.validate_repository(
            repo,
            profile,
            observed_at=OBSERVED_AT,
            baseline_sha="0" * 40,
            evidence_ref="evidence:no-git",
        )
        self.assertEqual(receipt["source_sha"], "UNKNOWN")
        self.assertEqual(receipt["status"], "PARTIAL")
        self.assertFalse(receipt["details"]["baseline_matches_source"])
        self.assertIn(
            "SOURCE_SHA_UNKNOWN",
            [item["code"] for item in receipt["violations"]],
        )

    def test_js_ts_frontend_profile_pass_and_forbidden_import_fails(self) -> None:
        repo, _ = self.clone_fixture("frontend_ts")
        profile = ag.load_profile(repo / "profile.json")
        receipt = ag.validate_repository(
            repo, profile, observed_at=OBSERVED_AT, evidence_ref="evidence:frontend"
        )
        self.assertEqual(receipt["status"], "PASS")
        self.assertEqual(receipt["profile"], "frontend")
        self.assertEqual(receipt["details"]["file_count"], 5)
        self.assertEqual(receipt["details"]["edge_count"], 3)
        self.assertEqual(receipt["details"]["unresolved_imports"], [])
        self.assertEqual(receipt["details"]["external_import_count"], 1)

        (repo / "src" / "application" / "bad.ts").write_text(
            'import { MemoryOrderRepository } from "../adapters/repository.js";\n'
            "export const leak = MemoryOrderRepository;\n",
            encoding="utf-8",
        )
        (repo / "src" / "domain" / "bad_io.ts").write_text(
            'import fs from "node:fs";\nexport const value = fs;\n',
            encoding="utf-8",
        )
        _commit_all(repo, "add js/ts violations")
        failing = ag.validate_repository(
            repo, profile, observed_at=OBSERVED_AT, evidence_ref="evidence:frontend-fail"
        )
        self.assertEqual(failing["status"], "FAIL")
        codes = {item["code"] for item in failing["violations"]}
        self.assertIn("FORBIDDEN_DEPENDENCY", codes)
        self.assertIn("DOMAIN_IO_LEAK", codes)
        self.assertIn("FORBIDDEN_IMPORT", codes)
        paths = {item["path"] for item in failing["violations"]}
        self.assertIn("src/application/bad.ts", paths)
        self.assertIn("src/domain/bad_io.ts", paths)

    def test_invalid_profile_fails_validation_and_cli(self) -> None:
        with self.assertRaises(ag.ProfileError):
            ag.load_profile(FIXTURES / "invalid_profile.json")
        base = ag.load_profile(FIXTURES / "valid_hexagonal" / "profile.json")

        mutations = [
            lambda p: p.__setitem__("schema_version", "alphadev.engineering-architecture/2"),
            lambda p: p.__setitem__("profile", "unknown-profile"),
            lambda p: p.__setitem__("extra_key", True),
            lambda p: p.pop("layers"),
            lambda p: p["layers"].__setitem__("domain", ["/absolute/path.py"]),
            lambda p: p["layers"].pop("ports"),
            lambda p: p["allowed_dependencies"].__setitem__("application", ["unknown"]),
            lambda p: p.__setitem__("enforcement_level", "strict"),
            lambda p: p.__setitem__("cycles_policy", {"policy": "sometimes"}),
            lambda p: p["domain_isolation"].__setitem__("enabled", "yes"),
            lambda p: p["validation_method"].__setitem__("languages", ["ruby"]),
            lambda p: p["exceptions"].append(
                {
                    "id": "EX-BAD-DATE",
                    "owner": "Owner",
                    "reason": "missing timezone",
                    "scope": {"path": "domain/order.py", "rule": "FORBIDDEN_DEPENDENCY"},
                    "expires_at": "2099-01-01T00:00:00",
                    "approval_ref": "ADR-1",
                }
            ),
            lambda p: p["exceptions"].append(
                {
                    "id": "EX-BAD-SCOPE",
                    "owner": "Owner",
                    "reason": "missing rule",
                    "scope": {"path": "domain/order.py"},
                    "expires_at": "2099-01-01T00:00:00Z",
                    "approval_ref": "ADR-1",
                }
            ),
        ]
        for index, mutate in enumerate(mutations):
            candidate = copy.deepcopy(base)
            mutate(candidate)
            with self.subTest(index=index):
                with self.assertRaises(ag.ProfileError):
                    ag.validate_profile(candidate)

        for name in ag.PROFILES:
            preset = ag.default_profile(
                name, project_id="p", repository_id="r"
            )
            self.assertEqual(ag.validate_profile(preset), preset)
            self.assertEqual(preset["profile"], name)

    def test_cli_validate_profile_and_error_exit_code_2(self) -> None:
        valid = self.run_cli(
            "validate-profile",
            str(FIXTURES / "valid_hexagonal" / "profile.json"),
        )
        self.assertEqual(valid.returncode, 0)
        self.assertEqual(json.loads(valid.stdout)["profile"], "backend-hexagonal")
        invalid = self.run_cli(
            "validate-profile",
            str(FIXTURES / "invalid_profile.json"),
        )
        self.assertEqual(invalid.returncode, 2)
        self.assertEqual(json.loads(invalid.stderr)["status"], "FAIL")

    def test_yaml_profile_without_optional_pyyaml_has_clear_error(self) -> None:
        yaml_path = self.temp_root / "profile.yaml"
        yaml_path.write_text(
            "schema_version: alphadev.engineering-architecture/1\n", encoding="utf-8"
        )
        with mock.patch.object(
            ag.importlib, "import_module", side_effect=ImportError("missing yaml")
        ):
            with self.assertRaises(ag.ProfileError) as context:
                ag.load_profile(yaml_path)
        self.assertIn("PyYAML", str(context.exception))
        self.assertIn("JSON", str(context.exception))

    def test_baseline_and_observed_at_errors_are_reported(self) -> None:
        repo, _ = self.clone_fixture("valid_hexagonal")
        profile = ag.load_profile(repo / "profile.json")
        with self.assertRaises(ag.RepositoryError):
            ag.validate_repository(repo, profile, baseline_sha="not-a-sha")
        with self.assertRaises(ag.RepositoryError):
            ag.validate_repository(repo, profile, observed_at="2026-12-23T00:00:00")
        with self.assertRaises(ag.RepositoryError):
            ag.validate_repository(self.temp_root / "missing-repo", profile)

    def test_tool_is_stdlib_only_and_does_not_read_environment_or_network(self) -> None:
        source = TOOL_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertTrue(imported <= (set(sys.stdlib_module_names) | {"__future__"}))
        self.assertFalse(
            imported
            & {
                "socket",
                "urllib",
                "http",
                "requests",
                "httpx",
                "ssl",
                "ftplib",
                "smtplib",
                "yaml",
            }
        )
        self.assertNotIn("os.environ", source)
        self.assertNotIn("getenv", source)

    def test_real_alphadev_repository_read_only_evaluation(self) -> None:
        profile = ag.load_profile(FIXTURES / "alphadev-profile.json")
        actual_sha = _git(ROOT, "rev-parse", "HEAD")
        status_before = _git(ROOT, "status", "--porcelain")
        first = ag.validate_repository(
            ROOT,
            profile,
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:alphadev-real",
        )
        second = ag.validate_repository(
            ROOT,
            profile,
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:alphadev-real",
        )
        status_after = _git(ROOT, "status", "--porcelain")
        self.assertEqual(first, second)
        self.assertEqual(status_before, status_after)
        self.assertEqual(first["source_sha"], actual_sha)
        self.assertNotEqual(first["status"], "NOT_RUN")
        self.assertNotEqual(first["status"], "UNKNOWN")
        self.assertIn(first["status"], ag.STATUSES)
        details = first["details"]
        self.assertGreaterEqual(details["file_count"], 60)
        self.assertGreaterEqual(details["edge_count"], 100)
        self.assertGreater(details["layer_counts"]["application"], 0)
        self.assertGreater(details["layer_counts"]["composition"], 0)
        self.assertGreater(details["layer_counts"]["adapters"], 0)
        self.assertEqual(details["validation_method"]["name"], "static-import-graph")
        self.assertEqual(details["profile_sha256"], ag._sha256_text(ag._canonical_json(profile)))
        for item in first["violations"]:
            for key in ("code", "path", "rule", "message", "source", "severity"):
                self.assertIn(key, item)
        serialized = ag.receipt_to_json(first)
        self.assertNotIn("/Users/", serialized)
        self.assertNotIn(str(ROOT), serialized)


if __name__ == "__main__":
    unittest.main()
