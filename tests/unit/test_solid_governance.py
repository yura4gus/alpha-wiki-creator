"""Stdlib unittest coverage for AD-02-SOLID governance (V5)."""
from __future__ import annotations

import ast
import copy
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import module_architecture as ma  # noqa: E402
from tools import solid_governance as sg  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "solid_governance"
POLICY_PATH = ROOT / "architecture" / "solid-policy.json"
SCHEMA_PATH = ROOT / "contracts" / "solid-engineering-policy.schema.json"
TOOL_PATH = ROOT / "tools" / "solid_governance.py"
MODULE_POLICY = ROOT / "architecture" / "module-boundaries.json"
OBSERVED_AT = "2026-12-24T00:00:00Z"


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {result.stderr}")
    return result.stdout.strip()


def _init_git_repo(repo: Path) -> str:
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "SOLID Test")
    _git(repo, "config", "user.email", "solid-test@example.invalid")
    _git(repo, "config", "commit.gpgsign", "false")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "fixture baseline")
    return _git(repo, "rev-parse", "HEAD")


def _commit_all(repo: Path, message: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", message)
    return _git(repo, "rev-parse", "HEAD")


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_module_from_path(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise AssertionError(f"cannot load module {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SolidTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="alphadev-solid-")
        self.addCleanup(self._temp.cleanup)
        self.temp_root = Path(self._temp.name)
        self.policy = sg.load_policy(POLICY_PATH)

    def clone_fixture(
        self, name: str, *, git: bool = True
    ) -> tuple[Path, str | None]:
        target = self.temp_root / f"{name}-{len(list(self.temp_root.iterdir()))}"
        shutil.copytree(FIXTURES / name, target)
        sha = _init_git_repo(target) if git else None
        return target, sha

    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "tools.solid_governance", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def check(self, repo: Path, profile: str = "backend-hexagonal", **kwargs):
        kwargs.setdefault("observed_at", OBSERVED_AT)
        kwargs.setdefault("evidence_ref", "evidence:solid-test")
        return sg.check_repository(repo, self.policy, profile, **kwargs)


class SchemaAndPolicyTests(SolidTestBase):
    def test_schema_contract_has_required_refs_profiles_and_null_percentage(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(
            schema["$id"],
            "https://alpha-wiki.local/contracts/solid-engineering-policy.schema.json",
        )
        defs = schema["$defs"]

        def walk(value: object) -> None:
            if isinstance(value, dict):
                ref = value.get("$ref")
                if isinstance(ref, str) and ref.startswith("#/$defs/"):
                    self.assertIn(ref.removeprefix("#/$defs/"), defs, f"unresolved ref {ref}")
                for item in value.values():
                    walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)

        walk(schema)
        for name in ("policy", "profile", "receipt", "adoption_baseline", "contract_receipt"):
            self.assertIn(name, defs)
        policy_def = defs["policy"]
        for field in (
            "schema",
            "policy_id",
            "version",
            "default_profile",
            "solid_compliance_percentage",
            "solid_compliance_claimed",
            "principles",
            "qualitative_review_items",
            "profiles",
            "adoption",
        ):
            self.assertIn(field, policy_def["required"])
        self.assertEqual(policy_def["properties"]["solid_compliance_percentage"], {"type": "null"})
        self.assertEqual(policy_def["properties"]["solid_compliance_claimed"], {"const": False})
        self.assertEqual(
            set(policy_def["properties"]["profiles"]["required"]),
            {
                "backend-hexagonal",
                "frontend",
                "library",
                "infrastructure",
                "documentation",
            },
        )
        self.assertEqual(defs["policy"]["properties"]["default_profile"]["$ref"], "#/$defs/profileName")
        self.assertEqual(
            defs["profileName"]["enum"],
            ["backend-hexagonal", "frontend", "library", "infrastructure", "documentation"],
        )
        exception = defs["exception"]
        for field in ("owner", "reason", "scope", "expires_at", "approval_ref"):
            self.assertIn(field, exception["required"])
        finding = defs["finding"]
        for field in ("rule", "principle", "path", "message", "severity", "evidence_refs"):
            self.assertIn(field, finding["required"])
        self.assertEqual(
            defs["receipt"]["properties"]["status"]["enum"],
            ["PASS", "FAIL", "PARTIAL", "NOT_RUN", "UNKNOWN"],
        )
        self.assertEqual(
            defs["receipt"]["properties"]["claims"]["properties"]["solid_compliance_percentage"],
            {"type": "null"},
        )
        self.assertIn("deterministicRule", defs)
        self.assertIn("qualitativeReviewItem", defs)
        self.assertEqual(
            defs["contract_receipt"]["properties"]["claims"]["properties"]["solid_compliance_percentage"],
            {"type": "null"},
        )

    def test_policy_profiles_principles_deterministic_vs_qualitative_split(self) -> None:
        policy = self.policy
        self.assertEqual(policy["schema"], sg.SCHEMA_POLICY)
        self.assertEqual(policy["default_profile"], "backend-hexagonal")
        self.assertEqual(set(policy["profiles"]), set(sg.PROFILES))
        self.assertIsNone(policy["solid_compliance_percentage"])
        self.assertIs(policy["solid_compliance_claimed"], False)
        self.assertEqual(
            [item["id"] for item in policy["principles"]],
            list(sg.REQUIRED_PRINCIPLES),
        )
        qualitative_ids = {item["review_id"] for item in policy["qualitative_review_items"]}
        self.assertTrue(qualitative_ids)
        for name, profile in policy["profiles"].items():
            with self.subTest(profile=name):
                self.assertTrue(profile["deterministic_rules"])
                self.assertTrue(profile["qualitative_review_item_ids"])
                self.assertTrue(set(profile["qualitative_review_item_ids"]) <= qualitative_ids)
                self.assertIn("architecture_profile", profile)
                self.assertIn("thresholds", profile)
                self.assertIn("adapter_contract", profile)
                self.assertIn("exceptions", profile)
                checks = {rule["check"] for rule in profile["deterministic_rules"]}
                self.assertTrue(checks <= sg.CHECKS)
                self.assertTrue(checks & {"architecture_governance"})
                # Deterministic rules and qualitative review items are separate collections.
                self.assertFalse(
                    set(rule["rule_id"] for rule in profile["deterministic_rules"])
                    & qualitative_ids
                )
        baseline = policy["adoption_baseline"]
        self.assertEqual(baseline["schema"], sg.SCHEMA_BASELINE)
        self.assertEqual(baseline["profile"], "library")
        self.assertEqual(baseline["policy_digest_sha256"], sg.policy_digest(policy))
        self.assertGreaterEqual(len(baseline["baseline_violations"]), 5)

    def test_policy_validation_rejects_fabricated_percentage_and_invalid_parts(self) -> None:
        self.assertEqual(sg.validate_policy(self.policy)["schema"], sg.SCHEMA_POLICY)
        mutations = [
            lambda p: p.__setitem__("solid_compliance_percentage", 87.5),
            lambda p: p.__setitem__("solid_compliance_percentage", "high"),
            lambda p: p.__setitem__("solid_compliance_claimed", True),
            lambda p: p.__setitem__("default_profile", "unknown"),
            lambda p: p["profiles"].pop("documentation"),
            lambda p: p["profiles"]["backend-hexagonal"].pop("deterministic_rules"),
            lambda p: p["profiles"]["backend-hexagonal"]["architecture_profile"].__setitem__(
                "exceptions",
                [
                    {
                        "id": "EX-NESTED",
                        "owner": "o",
                        "reason": "r",
                        "scope": {"path": "domain/order.py", "rule": "FORBIDDEN_DEPENDENCY"},
                        "expires_at": "2099-01-01T00:00:00Z",
                        "approval_ref": "a",
                    }
                ],
            ),
            lambda p: p["profiles"]["backend-hexagonal"]["exceptions"].append(
                {
                    "id": "EX-MISSING-OWNER",
                    "reason": "r",
                    "scope": {"path": "domain/order.py", "rule": "FORBIDDEN_DEPENDENCY"},
                    "expires_at": "2099-01-01T00:00:00Z",
                    "approval_ref": "a",
                }
            ),
            lambda p: p["profiles"]["backend-hexagonal"]["exceptions"].append(
                {
                    "id": "EX-MISSING-APPROVAL",
                    "owner": "o",
                    "reason": "r",
                    "scope": {"path": "domain/order.py", "rule": "FORBIDDEN_DEPENDENCY"},
                    "expires_at": "2099-01-01T00:00:00Z",
                }
            ),
            lambda p: p["profiles"]["backend-hexagonal"]["exceptions"].append(
                {
                    "id": "EX-NO-TZ",
                    "owner": "o",
                    "reason": "r",
                    "scope": {"path": "domain/order.py", "rule": "FORBIDDEN_DEPENDENCY"},
                    "expires_at": "2099-01-01T00:00:00",
                    "approval_ref": "a",
                }
            ),
            lambda p: p["profiles"]["backend-hexagonal"]["deterministic_rules"][0].__setitem__(
                "check", "heuristic"
            ),
            lambda p: p["profiles"]["backend-hexagonal"]["adapter_contract"].pop(
                "composition_layer"
            ),
            lambda p: p["profiles"]["backend-hexagonal"]["qualitative_review_item_ids"].append(
                "REVIEW-UNKNOWN-01"
            ),
            lambda p: p["profiles"]["backend-hexagonal"]["thresholds"].__setitem__(
                "isp_max_port_methods", 0
            ),
        ]
        for index, mutate in enumerate(mutations):
            candidate = copy.deepcopy(self.policy)
            mutate(candidate)
            with self.subTest(mutation=index):
                with self.assertRaises(sg.PolicyError):
                    sg.validate_policy(candidate)

    def test_policy_digest_tracks_enforcement_rules_not_notes_or_baseline(self) -> None:
        digest = sg.policy_digest(self.policy)
        notes_changed = copy.deepcopy(self.policy)
        notes_changed["notes"].append("narrative note only")
        notes_changed["adoption_baseline"]["notes"].append("baseline note only")
        self.assertEqual(digest, sg.policy_digest(notes_changed))
        changed = copy.deepcopy(self.policy)
        changed["profiles"]["backend-hexagonal"]["thresholds"]["isp_max_port_methods"] = 5
        self.assertNotEqual(digest, sg.policy_digest(changed))
        changed_exception = copy.deepcopy(self.policy)
        changed_exception["profiles"]["backend-hexagonal"]["exceptions"].append(
            {
                "id": "EX-DIGEST",
                "owner": "Owner",
                "reason": "Approved temporary exception",
                "scope": {"path": "ports/repository.py", "rule": "SOLID_ISP_FAT_INTERFACE"},
                "expires_at": "2099-12-31T23:59:59Z",
                "approval_ref": "ADR-2099",
            }
        )
        self.assertNotEqual(digest, sg.policy_digest(changed_exception))


class StaticRepositoryTests(SolidTestBase):
    def test_valid_hexagonal_fixture_pass_exact_sha_and_deterministic(self) -> None:
        repo, sha = self.clone_fixture("valid_hexagonal")
        assert sha is not None
        first = self.check(
            repo,
            baseline_sha=sha,
            evidence_ref="evidence:valid-hexagonal",
        )
        second = self.check(
            repo,
            baseline_sha=sha,
            evidence_ref="evidence:valid-hexagonal",
        )
        self.assertEqual(first, second)
        self.assertEqual(sg.receipt_to_json(first), sg.receipt_to_json(second))
        self.assertEqual(first["schema"], sg.SCHEMA_RECEIPT)
        self.assertEqual(first["status"], "PASS")
        self.assertEqual(first["source_sha"], sha)
        self.assertEqual(first["baseline_sha"], sha)
        self.assertEqual(first["repository"]["commit_sha"], sha)
        self.assertEqual(first["observed_at"], OBSERVED_AT)
        self.assertEqual(first["findings"], [])
        self.assertEqual(first["baseline_comparison"]["new_violation_count"], 0)
        self.assertTrue(first["baseline_comparison"]["ratchet_ok"])
        check_statuses = {item["id"]: item["status"] for item in first["checks"]}
        for check_id in (
            "provenance",
            "architecture_policy",
            "solid_isp_interfaces",
            "solid_adapter_contracts_static",
            "adoption_ratchet",
            "exceptions_lifecycle",
        ):
            self.assertEqual(check_statuses[check_id], "PASS", check_id)
        self.assertEqual(first["metrics"]["port_interface_count"], 1)
        self.assertEqual(
            first["metrics"]["port_method_counts"],
            {"ports/repository.py:OrderRepository": 2},
        )
        self.assertEqual(first["metrics"]["adapter_class_count"], 1)
        self.assertEqual(first["metrics"]["registered_adapter_count"], 1)
        self.assertEqual(first["adapter_contract"]["static"]["status"], "PASS")
        self.assertIsNone(first["adapter_contract"]["behavioral"])
        self.assertEqual(first["adapter_contract"]["static"]["applicability"], "checked")
        self.assertIsNone(first["claims"]["solid_compliance_percentage"])
        self.assertIs(first["claims"]["solid_compliance_claimed"], False)
        self.assertEqual(len(first["qualitative_review_items"]), 11)
        for item in first["qualitative_review_items"]:
            self.assertEqual(item["status"], "REVIEW_REQUIRED")
        serialized = sg.receipt_to_json(first)
        self.assertNotIn(str(repo), serialized)
        self.assertNotIn(str(self.temp_root), serialized)
        self.assertEqual(_git(repo, "status", "--porcelain"), "")

    def test_forbidden_domain_import_fails_with_dip_and_leak_findings(self) -> None:
        repo, sha = self.clone_fixture("forbidden_domain_import")
        receipt = self.check(repo, evidence_ref="evidence:forbidden-domain")
        self.assertEqual(receipt["status"], "FAIL")
        self.assertEqual(receipt["source_sha"], sha)
        self.assertEqual(receipt["baseline_comparison"]["reason"], "new_violations_without_baseline")
        codes = {item["code"] for item in receipt["findings"]}
        rules = {item["rule"] for item in receipt["findings"]}
        principles = {item["principle"] for item in receipt["findings"]}
        self.assertIn("FORBIDDEN_DEPENDENCY", codes)
        self.assertIn("FORBIDDEN_BOUNDARY", codes)
        self.assertIn("DOMAIN_IO_LEAK", codes)
        self.assertIn("DOMAIN_LAYER_LEAK", codes)
        self.assertIn("FORBIDDEN_IMPORT", codes)
        self.assertIn("SOLID_DIP_LAYER_DEPENDENCY", rules)
        self.assertIn("SOLID_DIP_INFRASTRUCTURE_LEAK", rules)
        self.assertIn("SOLID_SOC_FORBIDDEN_BOUNDARY", rules)
        self.assertIn("DIP", principles)
        self.assertIn("SoC", principles)
        for item in receipt["findings"]:
            self.assertEqual(item["path"], "domain/order.py")
            self.assertEqual(item["severity"], "error")
            self.assertEqual(item["baseline_status"], "new")
            self.assertTrue(item["evidence_refs"])
        checks = {item["id"]: item for item in receipt["checks"]}
        self.assertEqual(checks["architecture_policy"]["status"], "FAIL")
        self.assertEqual(checks["adoption_ratchet"]["status"], "FAIL")
        self.assertNotIn(str(repo), sg.receipt_to_json(receipt))

    def test_dip_composition_root_injection_pass_vs_domain_to_infra_fail(self) -> None:
        valid_repo, _ = self.clone_fixture("valid_hexagonal")
        valid_receipt = self.check(valid_repo, evidence_ref="evidence:dip-pass")
        self.assertEqual(valid_receipt["status"], "PASS")
        valid_architecture = (valid_repo / "application" / "service.py").read_text(encoding="utf-8")
        self.assertIn("from ports.repository import OrderRepository", valid_architecture)
        self.assertNotIn("adapters.", valid_architecture)
        composition = (valid_repo / "composition" / "main.py").read_text(encoding="utf-8")
        self.assertIn("SqliteOrderRepository", composition)
        forbidden_repo, _ = self.clone_fixture("forbidden_domain_import")
        forbidden = self.check(forbidden_repo, evidence_ref="evidence:dip-fail")
        self.assertEqual(forbidden["status"], "FAIL")
        dip_findings = [item for item in forbidden["findings"] if item["principle"] == "DIP"]
        self.assertTrue(dip_findings)
        self.assertTrue(
            any(item["code"] == "FORBIDDEN_DEPENDENCY" for item in dip_findings)
        )

    def test_circular_dependency_fails_as_low_coupling(self) -> None:
        repo, _ = self.clone_fixture("circular_dependency")
        receipt = self.check(repo, evidence_ref="evidence:cycle")
        self.assertEqual(receipt["status"], "FAIL")
        cycles = [
            item
            for item in receipt["findings"]
            if item["rule"] == "SOLID_LOW_COUPLING_CYCLE"
        ]
        self.assertEqual(len(cycles), 1)
        self.assertEqual(cycles[0]["code"], "CIRCULAR_DEPENDENCY")
        self.assertEqual(cycles[0]["principle"], "LOW_COUPLING")
        self.assertIn("domain/a.py", cycles[0]["cycle"])
        self.assertIn("domain/b.py", cycles[0]["cycle"])
        self.assertEqual(cycles[0]["severity"], "error")

    def test_isp_split_interfaces_pass_and_fat_interface_fails(self) -> None:
        split_repo, _ = self.clone_fixture("isp_split_interfaces")
        split = self.check(split_repo, evidence_ref="evidence:isp-split")
        self.assertEqual(split["status"], "PASS", split["findings"])
        self.assertEqual(split["metrics"]["port_interface_count"], 2)
        self.assertEqual(
            split["metrics"]["port_method_counts"],
            {
                "ports/order_reader.py:OrderReader": 2,
                "ports/order_writer.py:OrderWriter": 2,
            },
        )
        self.assertEqual(split["adapter_contract"]["static"]["registered_adapter_count"], 1)

        fat_repo, _ = self.clone_fixture("fat_interface")
        fat = self.check(fat_repo, evidence_ref="evidence:isp-fat")
        self.assertEqual(fat["status"], "FAIL")
        fat_findings = [
            item for item in fat["findings"] if item["rule"] == "SOLID_ISP_FAT_INTERFACE"
        ]
        self.assertEqual(len(fat_findings), 1)
        finding = fat_findings[0]
        self.assertEqual(finding["code"], "ISP_FAT_INTERFACE")
        self.assertEqual(finding["principle"], "ISP")
        self.assertEqual(finding["path"], "ports/repository.py")
        self.assertEqual(finding["target"], "OrderStore")
        self.assertIn("6 public methods", finding["message"])
        self.assertIn("isp_max_port_methods=4", finding["message"])
        self.assertIn("surface-size indicator", finding["message"])
        checks = {item["id"]: item for item in fat["checks"]}
        self.assertEqual(checks["solid_isp_interfaces"]["status"], "FAIL")
        isp_reviews = [
            item
            for item in fat["qualitative_review_items"]
            if item["principle"] == "ISP"
        ]
        self.assertTrue(isp_reviews)
        self.assertEqual(isp_reviews[0]["status"], "REVIEW_REQUIRED")
        self.assertTrue(any("surface-size" in text for text in fat["limitations"]))
        self.assertIsNone(fat["claims"]["solid_compliance_percentage"])

    def test_unregistered_and_incomplete_adapters_fail(self) -> None:
        unregistered_repo, _ = self.clone_fixture("unregistered_adapter")
        unregistered = self.check(unregistered_repo, evidence_ref="evidence:unregistered")
        self.assertEqual(unregistered["status"], "FAIL")
        reg_findings = [
            item
            for item in unregistered["findings"]
            if item["rule"] == "SOLID_DIP_ADAPTER_REGISTRATION"
        ]
        self.assertEqual(len(reg_findings), 1)
        self.assertEqual(reg_findings[0]["code"], "ADAPTER_NOT_REGISTERED")
        self.assertEqual(reg_findings[0]["principle"], "DIP")
        self.assertEqual(reg_findings[0]["target"], "MemoryOrderRepository")
        self.assertEqual(unregistered["metrics"]["adapter_class_count"], 2)
        self.assertEqual(unregistered["metrics"]["registered_adapter_count"], 1)
        self.assertEqual(unregistered["metrics"]["unregistered_adapter_count"], 1)

        incomplete_repo, _ = self.clone_fixture("incomplete_adapter")
        incomplete = self.check(incomplete_repo, evidence_ref="evidence:incomplete")
        self.assertEqual(incomplete["status"], "FAIL")
        lsp_findings = [
            item
            for item in incomplete["findings"]
            if item["rule"] == "SOLID_LSP_ADAPTER_PORT_METHODS"
        ]
        self.assertEqual(len(lsp_findings), 1)
        self.assertEqual(lsp_findings[0]["code"], "ADAPTER_PORT_METHOD_MISSING")
        self.assertEqual(lsp_findings[0]["principle"], "LSP")
        self.assertIn("save", lsp_findings[0]["message"])
        self.assertEqual(lsp_findings[0]["target"], "SqliteOrderRepository->OrderRepository")

    def test_ocp_extension_adds_adapter_without_core_changes(self) -> None:
        repo, _ = self.clone_fixture("valid_hexagonal")
        core_paths = sorted(
            path
            for folder in ("domain", "application", "ports")
            for path in (repo / folder).glob("*.py")
        )
        before = {path.relative_to(repo).as_posix(): _sha256_file(path) for path in core_paths}
        (repo / "adapters" / "memory_repository.py").write_text(
            "from domain.order import Order\n"
            "from ports.repository import OrderRepository\n\n\n"
            "class MemoryOrderRepository(OrderRepository):\n"
            "    def __init__(self) -> None:\n"
            "        self._orders: dict[str, Order] = {}\n\n"
            "    def get(self, order_id: str) -> Order | None:\n"
            "        return self._orders.get(order_id)\n\n"
            "    def save(self, order: Order) -> None:\n"
            "        self._orders[order.order_id] = order\n",
            encoding="utf-8",
        )
        main_path = repo / "composition" / "main.py"
        main_path.write_text(
            main_path.read_text(encoding="utf-8")
            + "\nfrom adapters.memory_repository import MemoryOrderRepository\n\n\n"
            + "def memory_service() -> OrderService:\n"
            + "    return OrderService(MemoryOrderRepository())\n",
            encoding="utf-8",
        )
        _commit_all(repo, "add second adapter without core edits")
        after = {path.relative_to(repo).as_posix(): _sha256_file(path) for path in core_paths}
        self.assertEqual(before, after)
        receipt = self.check(repo, evidence_ref="evidence:ocp-extension")
        self.assertEqual(receipt["status"], "PASS", receipt["findings"])
        self.assertEqual(receipt["metrics"]["adapter_class_count"], 2)
        self.assertEqual(receipt["metrics"]["registered_adapter_count"], 2)
        self.assertEqual(receipt["findings"], [])

    def test_approved_scoped_exception_and_expired_or_out_of_scope_failure(self) -> None:
        repo, _ = self.clone_fixture("fat_interface")
        exception = {
            "id": "EX-SOLID-001",
            "owner": "Architecture Lead",
            "reason": "Interface split scheduled and tracked",
            "scope": {"path": "ports/repository.py", "rule": "SOLID_ISP_FAT_INTERFACE"},
            "expires_at": "2099-12-31T23:59:59Z",
            "approval_ref": "ADR-0002 approved 2026-12-24",
        }
        policy = copy.deepcopy(self.policy)
        policy["profiles"]["backend-hexagonal"]["exceptions"] = [exception]
        approved = sg.check_repository(
            repo,
            policy,
            "backend-hexagonal",
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:exception-approved",
        )
        self.assertEqual(approved["status"], "PASS", approved["findings"])
        self.assertEqual(approved["findings"], [])
        self.assertEqual(len(approved["exceptions"]["applied"]), 1)
        self.assertEqual(approved["exceptions"]["applied"][0]["id"], "EX-SOLID-001")
        self.assertEqual(approved["exceptions"]["applied"][0]["matched_count"], 1)
        self.assertEqual(len(approved["exceptions"]["suppressed_findings"]), 1)
        suppressed = approved["exceptions"]["suppressed_findings"][0]
        self.assertEqual(suppressed["exception_id"], "EX-SOLID-001")
        self.assertEqual(suppressed["finding"]["rule"], "SOLID_ISP_FAT_INTERFACE")
        self.assertEqual(suppressed["approval_ref"], "ADR-0002 approved 2026-12-24")
        self.assertEqual(
            {item["id"]: item["status"] for item in approved["checks"]}["exceptions_lifecycle"],
            "PASS",
        )

        expired_policy = copy.deepcopy(policy)
        expired_policy["profiles"]["backend-hexagonal"]["exceptions"][0]["expires_at"] = (
            "2020-01-01T00:00:00Z"
        )
        expired = sg.check_repository(
            repo,
            expired_policy,
            "backend-hexagonal",
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:exception-expired",
        )
        self.assertEqual(expired["status"], "FAIL")
        self.assertIn(
            "SOLID_ISP_FAT_INTERFACE",
            [item["rule"] for item in expired["findings"]],
        )
        self.assertEqual(expired["exceptions"]["applied"], [])
        self.assertEqual(expired["exceptions"]["suppressed_findings"], [])
        self.assertEqual(len(expired["exceptions"]["expired"]), 1)
        self.assertEqual(expired["exceptions"]["expired"][0]["matched_findings"], 1)
        self.assertEqual(
            {item["id"]: item["status"] for item in expired["checks"]}["exceptions_lifecycle"],
            "FAIL",
        )

        out_of_scope_policy = copy.deepcopy(policy)
        out_of_scope_policy["profiles"]["backend-hexagonal"]["exceptions"][0]["scope"]["path"] = (
            "ports/other.py"
        )
        out_of_scope = sg.check_repository(
            repo,
            out_of_scope_policy,
            "backend-hexagonal",
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:exception-scope",
        )
        self.assertEqual(out_of_scope["status"], "FAIL")
        self.assertIn(
            "SOLID_ISP_FAT_INTERFACE",
            [item["rule"] for item in out_of_scope["findings"]],
        )
        self.assertEqual(out_of_scope["exceptions"]["applied"], [])
        self.assertEqual(out_of_scope["exceptions"]["unused"][0]["id"], "EX-SOLID-001")
        self.assertEqual(
            {item["id"]: item["status"] for item in out_of_scope["checks"]}["exceptions_lifecycle"],
            "PARTIAL",
        )

        wrong_rule_policy = copy.deepcopy(policy)
        wrong_rule_policy["profiles"]["backend-hexagonal"]["exceptions"][0]["scope"]["rule"] = (
            "SOLID_DIP_LAYER_DEPENDENCY"
        )
        wrong_rule = sg.check_repository(
            repo,
            wrong_rule_policy,
            "backend-hexagonal",
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:exception-rule",
        )
        self.assertEqual(wrong_rule["status"], "FAIL")
        self.assertIn(
            "SOLID_ISP_FAT_INTERFACE",
            [item["rule"] for item in wrong_rule["findings"]],
        )
        self.assertEqual(wrong_rule["exceptions"]["applied"], [])

    def test_ratchet_allows_baseline_debt_and_rejects_new_violation(self) -> None:
        repo, sha = self.clone_fixture("forbidden_domain_import")
        assert sha is not None
        first = self.check(repo, evidence_ref="evidence:ratchet-initial")
        self.assertEqual(first["status"], "FAIL")
        self.assertEqual(first["baseline_comparison"]["reason"], "new_violations_without_baseline")
        baseline = sg.build_adoption_baseline(
            self.policy, "backend-hexagonal", first, observed_at=OBSERVED_AT
        )
        self.assertEqual(baseline["schema"], sg.SCHEMA_BASELINE)
        self.assertEqual(baseline["profile"], "backend-hexagonal")
        self.assertEqual(baseline["policy_digest_sha256"], sg.policy_digest(self.policy))
        self.assertEqual(len(baseline["baseline_violations"]), 5)

        with_baseline = self.check(
            repo,
            adoption_baseline=baseline,
            evidence_ref="evidence:ratchet-pass",
        )
        self.assertEqual(with_baseline["status"], "PASS", with_baseline["findings"])
        self.assertEqual(len(with_baseline["findings"]), 5)
        for finding in with_baseline["findings"]:
            self.assertEqual(finding["baseline_status"], "baselined")
        comparison = with_baseline["baseline_comparison"]
        self.assertTrue(comparison["baseline_present"])
        self.assertEqual(comparison["baseline_source"], "explicit")
        self.assertTrue(comparison["policy_digest_match"])
        self.assertEqual(comparison["baseline_violation_count"], 5)
        self.assertEqual(comparison["current_violation_count"], 5)
        self.assertEqual(comparison["unchanged_violation_count"], 5)
        self.assertEqual(comparison["new_violation_count"], 0)
        self.assertEqual(comparison["resolved_violation_count"], 0)
        self.assertTrue(comparison["ratchet_ok"])
        self.assertEqual(comparison["reason"], "ok")
        self.assertEqual(with_baseline["source_sha"], sha)

        (repo / "domain" / "extra.py").write_text("import subprocess\n", encoding="utf-8")
        _commit_all(repo, "add new unauthorized domain dependency")
        rejected = self.check(
            repo,
            adoption_baseline=baseline,
            evidence_ref="evidence:ratchet-fail",
        )
        self.assertEqual(rejected["status"], "FAIL")
        rejected_comparison = rejected["baseline_comparison"]
        self.assertFalse(rejected_comparison["ratchet_ok"])
        self.assertEqual(rejected_comparison["reason"], "new_violations")
        self.assertGreater(rejected_comparison["new_violation_count"], 0)
        self.assertTrue(
            any("domain/extra.py" in key for key in rejected_comparison["new_violation_keys"])
        )
        new_findings = [
            item for item in rejected["findings"] if item["baseline_status"] == "new"
        ]
        self.assertTrue(new_findings)
        self.assertTrue(all(item["path"] == "domain/extra.py" for item in new_findings))

        (repo / "domain" / "extra.py").unlink()
        _commit_all(repo, "remove new violation")
        resolved_new_only = self.check(
            repo,
            adoption_baseline=baseline,
            evidence_ref="evidence:ratchet-new-removed",
        )
        self.assertEqual(resolved_new_only["status"], "PASS")
        self.assertEqual(resolved_new_only["baseline_comparison"]["new_violation_count"], 0)
        self.assertEqual(resolved_new_only["baseline_comparison"]["resolved_violation_count"], 0)

        (repo / "domain" / "order.py").write_text(
            "from domain.money import Money\n\n\n"
            "class Order:\n"
            "    def __init__(self, order_id: str, total: Money) -> None:\n"
            "        self.order_id = order_id\n"
            "        self.total = total\n",
            encoding="utf-8",
        )
        _commit_all(repo, "remove legacy domain dependency")
        resolved = self.check(
            repo,
            adoption_baseline=baseline,
            evidence_ref="evidence:ratchet-resolved",
        )
        self.assertEqual(resolved["status"], "PASS", resolved["findings"])
        self.assertEqual(resolved["findings"], [])
        self.assertEqual(resolved["baseline_comparison"]["new_violation_count"], 0)
        self.assertEqual(resolved["baseline_comparison"]["resolved_violation_count"], 5)
        self.assertTrue(resolved["baseline_comparison"]["resolved_violation_keys"])

    def test_baseline_profile_and_digest_mismatch_fail_closed(self) -> None:
        repo, _ = self.clone_fixture("forbidden_domain_import")
        first = self.check(repo, evidence_ref="evidence:mismatch")
        baseline = sg.build_adoption_baseline(
            self.policy, "backend-hexagonal", first, observed_at=OBSERVED_AT
        )
        wrong_profile = copy.deepcopy(baseline)
        wrong_profile["profile"] = "frontend"
        profile_mismatch = self.check(
            repo,
            adoption_baseline=wrong_profile,
            evidence_ref="evidence:profile-mismatch",
        )
        self.assertEqual(profile_mismatch["status"], "FAIL")
        self.assertEqual(
            profile_mismatch["baseline_comparison"]["reason"], "baseline_profile_mismatch"
        )

        changed_policy = copy.deepcopy(self.policy)
        changed_policy["profiles"]["backend-hexagonal"]["thresholds"]["isp_max_port_methods"] = 5
        digest_mismatch = sg.check_repository(
            repo,
            changed_policy,
            "backend-hexagonal",
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:digest-mismatch",
            adoption_baseline=baseline,
        )
        self.assertEqual(digest_mismatch["status"], "FAIL")
        self.assertEqual(
            digest_mismatch["baseline_comparison"]["reason"], "policy_digest_mismatch"
        )
        self.assertFalse(digest_mismatch["baseline_comparison"]["policy_digest_match"])
        ignored = sg.check_repository(
            repo,
            changed_policy,
            "backend-hexagonal",
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:digest-ignored",
            adoption_baseline=baseline,
            ignore_policy_digest=True,
        )
        self.assertEqual(ignored["status"], "PASS")

    def test_module_architecture_reuse_ratchet(self) -> None:
        repo, _ = self.clone_fixture("module_debt")
        (repo / "scripts").mkdir(exist_ok=True)
        (repo / "factory" / "src").mkdir(parents=True, exist_ok=True)
        _baseline_receipt, module_baseline_doc = ma.write_baseline(
            repo,
            MODULE_POLICY,
            "architecture/dependency-baseline.json",
            observed_at=OBSERVED_AT,
        )
        self.assertEqual(len(module_baseline_doc["baseline_violations"]), 1)
        _commit_all(repo, "commit module architecture baseline")
        baseline_path = repo / "architecture" / "dependency-baseline.json"

        receipt = sg.check_repository(
            repo,
            self.policy,
            "library",
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:module-ratchet",
            module_policy=MODULE_POLICY,
            module_baseline=baseline_path,
            use_embedded_baseline=False,
        )
        self.assertEqual(receipt["status"], "PASS", receipt["findings"])
        module_summary = receipt["module_architecture"]
        self.assertIsNotNone(module_summary)
        self.assertEqual(module_summary["status"], "PASS")
        self.assertEqual(module_summary["violation_count"], 1)
        self.assertEqual(module_summary["baseline_violation_count"], 1)
        self.assertEqual(module_summary["new_violation_count"], 0)
        self.assertTrue(module_summary["ratchet_ok"])
        module_findings = [
            item for item in receipt["findings"] if item["source_check"] == "module_architecture"
        ]
        self.assertEqual(len(module_findings), 1)
        self.assertEqual(module_findings[0]["code"], "FORBIDDEN_CROSS_CONTEXT")
        self.assertEqual(module_findings[0]["principle"], "SoC")
        self.assertEqual(module_findings[0]["baseline_status"], "baselined")
        self.assertEqual(module_findings[0]["key"].split("|")[0], "module")
        self.assertEqual(
            {item["id"]: item["status"] for item in receipt["checks"]}["module_architecture"],
            "PASS",
        )
        # Static SOLID checks are explicitly skipped, not claimed as PASS, when no ports exist.
        self.assertEqual(receipt["adapter_contract"]["static"]["status"], "SKIPPED")
        self.assertNotIn(str(repo), sg.receipt_to_json(receipt))

        (repo / "tools" / "handoff.py").write_text(
            "from tools.wiki_engine import parse_page\n\n\n"
            "def handoff() -> str:\n"
            "    return parse_page('x')\n",
            encoding="utf-8",
        )
        _commit_all(repo, "add new cross-context import")
        rejected = sg.check_repository(
            repo,
            self.policy,
            "library",
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:module-ratchet-fail",
            module_policy=MODULE_POLICY,
            module_baseline=baseline_path,
            use_embedded_baseline=False,
        )
        self.assertEqual(rejected["status"], "FAIL")
        self.assertEqual(rejected["module_architecture"]["status"], "FAIL")
        self.assertEqual(rejected["module_architecture"]["new_violation_count"], 1)
        new_module = [
            item
            for item in rejected["findings"]
            if item["source_check"] == "module_architecture"
            and item["baseline_status"] == "new"
        ]
        self.assertEqual(len(new_module), 1)
        self.assertEqual(new_module[0]["code"], "FORBIDDEN_CROSS_CONTEXT")
        self.assertEqual(new_module[0]["path"], "tools/handoff.py")

    def test_non_git_dirty_and_no_source_states_never_pass(self) -> None:
        no_git_repo, _ = self.clone_fixture("valid_hexagonal", git=False)
        no_git = self.check(no_git_repo, evidence_ref="evidence:no-git")
        self.assertEqual(no_git["source_sha"], "UNKNOWN")
        self.assertEqual(no_git["status"], "PARTIAL")
        self.assertNotEqual(no_git["status"], "PASS")
        self.assertIn(
            "SOURCE_SHA_UNKNOWN",
            [item["code"] for item in no_git["findings"]],
        )

        dirty_repo, _ = self.clone_fixture("valid_hexagonal")
        (dirty_repo / "domain" / "money.py").write_text(
            "class Money:\n    pass\n", encoding="utf-8"
        )
        dirty = self.check(dirty_repo, evidence_ref="evidence:dirty")
        self.assertEqual(dirty["status"], "PARTIAL")
        self.assertIn("SOURCE_WORKTREE_DIRTY", [item["code"] for item in dirty["findings"]])

        empty_repo = self.temp_root / "empty-repo"
        empty_repo.mkdir()
        (empty_repo / "README.md").write_text("# docs only\n", encoding="utf-8")
        _init_git_repo(empty_repo)
        not_run = self.check(empty_repo, evidence_ref="evidence:no-source")
        self.assertEqual(not_run["status"], "NOT_RUN")
        self.assertIn(
            "NO_SOURCE_FILES",
            [item["code"] for item in not_run["findings"]],
        )

        with self.assertRaises(sg.RepositoryError):
            self.check(dirty_repo, observed_at="2026-12-24T00:00:00")
        with self.assertRaises(sg.RepositoryError):
            self.check(dirty_repo, baseline_sha="not-a-sha")


class ContractAndCliTests(SolidTestBase):
    def _contract_suite(self) -> sg.ContractSuite:
        suite = sg.ContractSuite(
            "order-repository-contract-v1",
            "ports.repository.OrderRepository",
            required_capabilities=("get", "save"),
        )

        @suite.case("missing_returns_none")
        def missing(adapter) -> None:
            assert adapter.get("missing") is None

        @suite.case("save_then_get_roundtrip")
        def roundtrip(adapter) -> None:
            order = {"order_id": "o-1", "amount": 100}
            adapter.save(order)
            assert adapter.get("o-1") == order

        @suite.case("overwrite_replaces_value")
        def overwrite(adapter) -> None:
            adapter.save({"order_id": "o-2", "amount": 1})
            adapter.save({"order_id": "o-2", "amount": 2})
            assert adapter.get("o-2")["amount"] == 2

        return suite

    def test_contract_suite_compatible_pass_and_incompatible_adapter_fail(self) -> None:
        compatible = _load_module_from_path(
            "solid_compatible_adapter",
            FIXTURES / "adapter_contracts" / "compatible_adapter.py",
        )
        incompatible = _load_module_from_path(
            "solid_incompatible_adapter",
            FIXTURES / "adapter_contracts" / "incompatible_adapter.py",
        )
        suite = self._contract_suite()
        self.assertEqual(len(suite.cases), 3)
        good_one = sg.run_adapter_contracts(
            suite,
            {"memory": compatible.MemoryOrderRepository()},
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:contract-compatible",
        )
        good_two = sg.run_adapter_contracts(
            suite,
            {"memory": compatible.MemoryOrderRepository()},
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:contract-compatible",
        )
        self.assertEqual(good_one, good_two)
        self.assertEqual(good_one["schema"], sg.SCHEMA_CONTRACT)
        self.assertEqual(good_one["status"], "PASS")
        self.assertEqual(good_one["findings"], [])
        self.assertEqual(good_one["adapter_results"][0]["status"], "PASS")
        self.assertEqual(good_one["suite"]["case_count"], 3)
        self.assertIsNone(good_one["claims"]["solid_compliance_percentage"])
        self.assertIs(good_one["claims"]["solid_compliance_claimed"], False)
        self.assertNotIn(str(FIXTURES), sg.receipt_to_json(good_one))

        bad = sg.run_adapter_contracts(
            suite,
            {
                "lossy": incompatible.LossyOrderRepository(),
                "getonly": incompatible.GetOnlyRepository(),
            },
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:contract-incompatible",
        )
        self.assertEqual(bad["status"], "FAIL")
        self.assertEqual(len(bad["adapter_results"]), 2)
        codes = {item["code"] for item in bad["findings"]}
        self.assertIn("ADAPTER_CAPABILITY_MISSING", codes)
        self.assertIn("ADAPTER_CONTRACT_CASE_FAILED", codes)
        for item in bad["findings"]:
            self.assertEqual(item["rule"], "SOLID_LSP_BEHAVIORAL_CONTRACT")
            self.assertEqual(item["principle"], "LSP")
            self.assertEqual(item["severity"], "error")
        capability = next(
            item for item in bad["findings"] if item["code"] == "ADAPTER_CAPABILITY_MISSING"
        )
        self.assertEqual(capability["path"], "getonly")
        self.assertEqual(capability["target"], "save")
        lossy_case = next(
            item
            for item in bad["findings"]
            if item["code"] == "ADAPTER_CONTRACT_CASE_FAILED"
            and item["path"] == "lossy"
        )
        self.assertEqual(lossy_case["target"], "overwrite_replaces_value")
        self.assertIsNone(bad["claims"]["solid_compliance_percentage"])

        empty_suite = sg.ContractSuite("empty", "ports.repository.OrderRepository")
        empty = sg.run_adapter_contracts(
            empty_suite,
            {"memory": compatible.MemoryOrderRepository()},
            observed_at=OBSERVED_AT,
        )
        self.assertEqual(empty["status"], "PARTIAL")
        self.assertEqual(empty["adapter_results"][0]["status"], "NOT_RUN")
        self.assertIn(
            "ADAPTER_CONTRACT_NO_CASES",
            [item["code"] for item in empty["findings"]],
        )
        with self.assertRaises(sg.ContractError):
            sg.run_adapter_contracts(suite, {})

    def test_behavioral_contract_results_compose_into_repository_receipt(self) -> None:
        compatible = _load_module_from_path(
            "solid_compatible_adapter_compose",
            FIXTURES / "adapter_contracts" / "compatible_adapter.py",
        )
        incompatible = _load_module_from_path(
            "solid_incompatible_adapter_compose",
            FIXTURES / "adapter_contracts" / "incompatible_adapter.py",
        )
        suite = self._contract_suite()
        good = sg.run_adapter_contracts(
            suite,
            {"memory": compatible.MemoryOrderRepository()},
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:contract-compose",
        )
        bad = sg.run_adapter_contracts(
            suite,
            {"lossy": incompatible.LossyOrderRepository()},
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:contract-compose",
        )
        repo, _ = self.clone_fixture("valid_hexagonal")
        passing = self.check(repo, contract_results=good)
        self.assertEqual(passing["status"], "PASS", passing["findings"])
        self.assertEqual(passing["adapter_contract"]["behavioral"]["status"], "PASS")
        failing = self.check(repo, contract_results=bad)
        self.assertEqual(failing["status"], "FAIL")
        self.assertEqual(failing["adapter_contract"]["behavioral"]["status"], "FAIL")
        contract_findings = [
            item for item in failing["findings"] if item["source_check"] == "adapter_contract"
        ]
        self.assertTrue(contract_findings)
        self.assertTrue(
            any(item["rule"] == "SOLID_LSP_BEHAVIORAL_CONTRACT" for item in contract_findings)
        )

    def test_cli_exit_codes_validate_policy_and_explicit_out_only(self) -> None:
        repo, sha = self.clone_fixture("valid_hexagonal")
        assert sha is not None
        output = self.temp_root / "out" / "receipt.json"
        valid = self.run_cli(
            "check",
            "--root",
            str(repo),
            "--profile",
            "backend-hexagonal",
            "--observed-at",
            OBSERVED_AT,
            "--baseline-sha",
            sha,
            "--evidence-ref",
            "evidence:cli-valid",
            "--out",
            str(output),
        )
        self.assertEqual(valid.returncode, 0, valid.stderr)
        payload = json.loads(valid.stdout)
        self.assertEqual(payload["status"], "PASS")
        self.assertEqual(payload["source_sha"], sha)
        self.assertEqual(payload["baseline_sha"], sha)
        self.assertEqual(output.read_text(encoding="utf-8"), valid.stdout)
        self.assertEqual(_git(repo, "status", "--porcelain"), "")
        self.assertFalse((repo / "out").exists())

        forbidden_repo, _ = self.clone_fixture("forbidden_domain_import")
        forbidden = self.run_cli(
            "check",
            "--root",
            str(forbidden_repo),
            "--profile",
            "backend-hexagonal",
            "--observed-at",
            OBSERVED_AT,
            "--evidence-ref",
            "evidence:cli-forbidden",
        )
        self.assertEqual(forbidden.returncode, 1)
        forbidden_payload = json.loads(forbidden.stdout)
        self.assertEqual(forbidden_payload["status"], "FAIL")
        self.assertTrue(forbidden_payload["findings"])

        invalid_policy = self.temp_root / "invalid-policy.json"
        invalid_payload = copy.deepcopy(self.policy)
        invalid_payload["solid_compliance_percentage"] = 100
        invalid_policy.write_text(json.dumps(invalid_payload), encoding="utf-8")
        invalid = self.run_cli(
            "check",
            "--root",
            str(repo),
            "--policy",
            str(invalid_policy),
            "--observed-at",
            OBSERVED_AT,
        )
        self.assertEqual(invalid.returncode, 2)
        self.assertEqual(invalid.stdout, "")
        error_payload = json.loads(invalid.stderr)
        self.assertEqual(error_payload["status"], "ERROR")
        self.assertEqual(error_payload["error"], "PolicyError")

        bad_observed = self.run_cli(
            "check",
            "--root",
            str(repo),
            "--observed-at",
            "not-a-timestamp",
        )
        self.assertEqual(bad_observed.returncode, 2)

        policy_valid = self.run_cli("validate-policy", "--policy", str(POLICY_PATH))
        self.assertEqual(policy_valid.returncode, 0, policy_valid.stderr)
        policy_payload = json.loads(policy_valid.stdout)
        self.assertTrue(policy_payload["valid"])
        self.assertIsNone(policy_payload["solid_compliance_percentage"])
        policy_invalid = self.run_cli(
            "validate-policy", "--policy", str(invalid_policy)
        )
        self.assertEqual(policy_invalid.returncode, 2)

        baseline_output = self.temp_root / "baseline.json"
        baseline_cli = self.run_cli(
            "baseline",
            "--root",
            str(forbidden_repo),
            "--profile",
            "backend-hexagonal",
            "--observed-at",
            OBSERVED_AT,
            "--out",
            str(baseline_output),
        )
        self.assertEqual(baseline_cli.returncode, 0, baseline_cli.stderr)
        baseline_doc = json.loads(baseline_output.read_text(encoding="utf-8"))
        self.assertEqual(baseline_doc["schema"], sg.SCHEMA_BASELINE)
        self.assertEqual(baseline_doc["profile"], "backend-hexagonal")

    def test_real_repository_probe_is_read_only_sanitized_and_ratcheted(self) -> None:
        source_before = _git(ROOT, "status", "--porcelain")
        head_before = _git(ROOT, "rev-parse", "HEAD")
        receipt = sg.check_repository(
            ROOT,
            self.policy,
            "library",
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:real-repo-architecture-only",
        )
        second = sg.check_repository(
            ROOT,
            self.policy,
            "library",
            observed_at=OBSERVED_AT,
            evidence_ref="evidence:real-repo-architecture-only",
        )
        self.assertEqual(receipt, second)
        self.assertEqual(_git(ROOT, "rev-parse", "HEAD"), head_before)
        self.assertEqual(_git(ROOT, "status", "--porcelain"), source_before)
        self.assertRegex(receipt["source_sha"], r"^[0-9a-f]{40}$")
        self.assertEqual(receipt["source_sha"], head_before)
        self.assertIn(receipt["status"], {"PASS", "PARTIAL"})
        self.assertNotEqual(receipt["status"], "FAIL")
        error_findings = [
            item for item in receipt["findings"] if item["severity"] == "error"
        ]
        self.assertGreaterEqual(len(error_findings), 5)
        for item in error_findings:
            self.assertEqual(item["baseline_status"], "baselined")
        comparison = receipt["baseline_comparison"]
        self.assertTrue(comparison["baseline_present"])
        self.assertEqual(comparison["baseline_source"], "policy_embedded")
        self.assertEqual(comparison["new_violation_count"], 0)
        self.assertTrue(comparison["ratchet_ok"])
        self.assertIsNone(receipt["claims"]["solid_compliance_percentage"])
        serialized = sg.receipt_to_json(receipt)
        self.assertNotIn(str(ROOT), serialized)

    def test_tool_is_stdlib_only_no_network_or_environment_access(self) -> None:
        source = TOOL_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        allowed = set(sys.stdlib_module_names) | {"__future__", "tools"}
        self.assertTrue(imported <= allowed, imported - allowed)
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
        self.assertNotIn("api_key", source.lower())


if __name__ == "__main__":
    unittest.main()
