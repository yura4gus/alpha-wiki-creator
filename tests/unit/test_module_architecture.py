"""Stdlib unittest coverage for AD-01-MODULAR module architecture tooling."""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import module_architecture as ma  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "module_architecture"
POLICY_PATH = ROOT / "architecture" / "module-boundaries.json"
BASELINE_PATH = ROOT / "architecture" / "dependency-baseline.json"
SCHEMA_PATH = ROOT / "contracts" / "module-architecture.schema.json"


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {result.stderr}")
    return result


def _init_git_repo(repo: Path) -> str:
    _git(repo, "init")
    _git(repo, "config", "user.email", "alpha-wiki@example.test")
    _git(repo, "config", "user.name", "Alpha-Wiki Test")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "fixture baseline")
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _fixture_repo(base: Path, fixture: str, *, git: bool = True) -> tuple[Path, str | None]:
    repo = base / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    shutil.copytree(FIXTURES / fixture, repo, dirs_exist_ok=True)
    sha = _init_git_repo(repo) if git else None
    return repo, sha


class PolicyAndSchemaTests(unittest.TestCase):
    def test_policy_is_valid_and_maps_all_contexts(self) -> None:
        policy = ma.load_policy(POLICY_PATH)
        self.assertEqual(policy["schema"], ma.SCHEMA_POLICY)
        self.assertEqual(len(policy["bounded_contexts"]), 11)
        self.assertEqual(len(policy["target_repositories"]), 11)
        repo_names = {item["repo"] for item in policy["target_repositories"]}
        self.assertIn("alpha-wiki-creator", repo_names)
        for item in policy["target_repositories"]:
            self.assertFalse(item["created_by_this_task"])
            if item["repo"] == "alpha-wiki-creator":
                self.assertTrue(item["exists_today"])
                self.assertEqual(item["status"], "existing_repository_target_scope_proposed")
            else:
                self.assertFalse(item["exists_today"])
                self.assertEqual(item["status"], "proposed_not_created")
        self.assertFalse(policy["physical_repository_split_performed"])

    def test_schema_refs_resolve_and_documented_required_fields_exist(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(
            schema["$id"],
            "https://alpha-wiki.local/contracts/module-architecture.schema.json",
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
        for key in ("receipt", "baseline", "policy"):
            self.assertIn(key, defs)
        self.assertEqual(defs["receipt"]["properties"]["schema"]["const"], ma.SCHEMA_RECEIPT)
        self.assertEqual(defs["baseline"]["properties"]["schema"]["const"], ma.SCHEMA_BASELINE)
        self.assertEqual(defs["policy"]["properties"]["schema"]["const"], ma.SCHEMA_POLICY)

    def test_policy_digest_changes_with_enforcement_rules(self) -> None:
        policy = ma.load_policy(POLICY_PATH)
        original = ma.policy_digest(policy)
        changed = copy.deepcopy(policy)
        for context in changed["bounded_contexts"]:
            if context["id"] == "analytics":
                context["allowed_dependencies"].append("agent_factory")
        self.assertNotEqual(original, ma.policy_digest(changed))
        narrative_changed = copy.deepcopy(policy)
        narrative_changed["created_for"] = "narrative-only edit"
        self.assertEqual(original, ma.policy_digest(narrative_changed))

    def test_v8_agent_artifacts_are_owned_by_platform_composition(self) -> None:
        policy = ma.load_policy(POLICY_PATH)
        owners = {
            context["id"]: context.get("owned_paths", [])
            for context in policy["bounded_contexts"]
        }
        required = (
            "agents/**",
            "agents/roles.json",
            "agents/model-registry.json",
            "docs/architecture/V8-AGENT-ENGINEERING-STANDARD.md",
        )
        for path in required:
            self.assertIn(path, owners["platform_composition"], path)
            claiming = [ctx for ctx, paths in owners.items() if path in paths]
            self.assertEqual(claiming, ["platform_composition"], path)


class FixtureFailureTests(unittest.TestCase):
    def test_forbidden_cross_context_dependency_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = _fixture_repo(Path(tmp), "forbidden_dependency", git=False)
            receipt = ma.inventory_repository(
                repo, POLICY_PATH, observed_at="2026-12-24T00:00:00Z"
            )
            keys = {item["key"] for item in receipt["violations"]}
            self.assertIn(
                "edge|tools.document_worker->tools.wiki_engine|FORBIDDEN_CROSS_CONTEXT",
                keys,
            )
            self.assertIn("tools.document_worker", {m["module"] for m in receipt["modules"]})
            self.assertEqual(receipt["status"], "INVENTORY")
            self.assertIsNone(receipt["claims"]["solid_compliance_percentage"])

    def test_module_cycle_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = _fixture_repo(Path(tmp), "cycle", git=False)
            receipt = ma.inventory_repository(repo, POLICY_PATH, observed_at="2026-12-24T00:00:00Z")
            cycle_modules = [cycle["modules"] for cycle in receipt["cycles"]["module"]]
            self.assertIn(
                ["tools.document_maintenance", "tools.document_worker"],
                cycle_modules,
            )
            keys = {item["key"] for item in receipt["violations"]}
            self.assertIn(
                "cycle:module|tools.document_maintenance,tools.document_worker",
                keys,
            )

    def test_cross_boundary_and_layer_violation_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = _fixture_repo(Path(tmp), "cross_boundary_layer", git=False)
            receipt = ma.inventory_repository(repo, POLICY_PATH, observed_at="2026-12-24T00:00:00Z")
            violation = next(
                item for item in receipt["violations"] if item.get("source") == "tools.wiki_engine"
            )
            self.assertEqual(
                violation["key"],
                "edge|tools.wiki_engine->scripts.bootstrap|FORBIDDEN_CROSS_CONTEXT,LAYER_VIOLATION",
            )
            self.assertEqual(
                violation["rule_ids"],
                ["FORBIDDEN_CROSS_CONTEXT", "LAYER_VIOLATION"],
            )
            self.assertEqual(violation["source_context"], "alpha_wiki_knowledge")
            self.assertEqual(violation["target_context"], "platform_composition")

    def test_unmapped_module_is_violation_and_fails_ownership(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = _fixture_repo(Path(tmp), "unmapped", git=False)
            receipt = ma.inventory_repository(repo, POLICY_PATH, observed_at="2026-12-24T00:00:00Z")
            keys = {item["key"] for item in receipt["violations"]}
            self.assertIn("module|tools.mystery_module|UNMAPPED_MODULE", keys)
            ownership = next(item for item in receipt["checks"] if item["id"] == "module_ownership")
            self.assertEqual(ownership["status"], "FAIL")

    def test_external_dependencies_and_entrypoints_measured(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            (repo / "tools").mkdir(parents=True)
            (repo / "tools" / "__init__.py").write_text("", encoding="utf-8")
            (repo / "tools" / "wiki_engine.py").write_text(
                "import json\nimport click\nfrom tools._models import Page\n"
                "if __name__ == '__main__':\n    pass\n",
                encoding="utf-8",
            )
            (repo / "tools" / "_models.py").write_text("class Page: pass\n", encoding="utf-8")
            receipt = ma.inventory_repository(repo, POLICY_PATH, observed_at="2026-12-24T00:00:00Z")
            external = {item["name"]: item for item in receipt["external_dependencies"]}
            self.assertIn("click", external)
            self.assertEqual(external["click"]["importers"], ["tools.wiki_engine"])
            self.assertNotIn("json", external)
            entrypoints = {item["module"]: item for item in receipt["entrypoints"]}
            self.assertIn("tools.wiki_engine", entrypoints)
            self.assertIn('if __name__ == "__main__"', entrypoints["tools.wiki_engine"]["reasons"])


class GitAndRatchetTests(unittest.TestCase):
    def test_inventory_receipt_binds_exact_git_sha_and_dirty_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, sha = _fixture_repo(Path(tmp), "clean")
            assert sha is not None
            receipt = ma.inventory_repository(
                repo,
                POLICY_PATH,
                observed_at="2026-12-24T01:02:03Z",
            )
            self.assertEqual(receipt["observed_at"], "2026-12-24T01:02:03Z")
            self.assertEqual(receipt["repository"]["commit_sha"], sha)
            self.assertIn(receipt["repository"]["branch"], {"main", "master", "HEAD"})
            self.assertFalse(receipt["repository"]["dirty"])
            self.assertTrue(receipt["repository"]["git_available"])
            self.assertNotIn(str(repo), json.dumps(receipt))

            (repo / "tools" / "wiki_engine.py").write_text("x = 1\n", encoding="utf-8")
            dirty = ma.inventory_repository(repo, POLICY_PATH)
            self.assertTrue(dirty["repository"]["dirty"])
            self.assertEqual(dirty["repository"]["commit_sha"], sha)
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "modified")
            new_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
            self.assertNotEqual(new_sha, sha)
            after = ma.inventory_repository(repo, POLICY_PATH)
            self.assertEqual(after["repository"]["commit_sha"], new_sha)

    def test_baseline_ratchet_passes_with_debt_and_fails_on_new_violation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, sha = _fixture_repo(Path(tmp), "forbidden_dependency")
            assert sha is not None
            receipt, baseline = ma.write_baseline(
                repo,
                POLICY_PATH,
                "architecture/dependency-baseline.json",
                observed_at="2026-12-24T02:00:00Z",
            )
            self.assertEqual(receipt["status"], "BASELINE_WRITTEN")
            self.assertEqual(baseline["generated_commit_sha"], sha)
            self.assertEqual(len(baseline["baseline_violations"]), 1)
            baseline_path = repo / "architecture" / "dependency-baseline.json"
            self.assertTrue(baseline_path.is_file())
            self.assertEqual(
                baseline["policy_digest_sha256"], ma.policy_digest(ma.load_policy(POLICY_PATH))
            )

            first = ma.check_repository(
                repo,
                POLICY_PATH,
                baseline_path,
                observed_at="2026-12-24T02:01:00Z",
            )
            self.assertEqual(first["status"], "PASS")
            self.assertEqual(first["baseline_comparison"]["baseline_violation_count"], 1)
            self.assertEqual(first["baseline_comparison"]["new_violation_count"], 0)
            self.assertEqual(first["baseline_comparison"]["unchanged_violation_count"], 1)
            self.assertTrue(first["baseline_comparison"]["ratchet_ok"])
            self.assertEqual(len(first["violations"]), 1)  # debt remains visible

            (repo / "tools" / "handoff.py").write_text(
                "from tools.wiki_engine import parse\n\ndef handoff():\n    return parse()\n",
                encoding="utf-8",
            )
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "add forbidden dependency")
            second = ma.check_repository(repo, POLICY_PATH, baseline_path)
            self.assertEqual(second["status"], "FAIL")
            self.assertFalse(second["baseline_comparison"]["ratchet_ok"])
            self.assertEqual(second["baseline_comparison"]["new_violation_count"], 1)
            self.assertIn(
                "edge|tools.handoff->tools.wiki_engine|FORBIDDEN_CROSS_CONTEXT",
                second["baseline_comparison"]["new_violation_keys"],
            )
            self.assertEqual(second["baseline_comparison"]["reason"], "new_violations")

            # Remove the new module and verify the ratchet recovers.
            (repo / "tools" / "handoff.py").unlink()
            third = ma.check_repository(repo, POLICY_PATH, baseline_path)
            self.assertEqual(third["status"], "PASS")
            self.assertEqual(third["baseline_comparison"]["new_violation_count"], 0)

    def test_resolved_baseline_violation_is_reported_not_hidden(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = _fixture_repo(Path(tmp), "forbidden_dependency")
            _, baseline = ma.write_baseline(
                repo, POLICY_PATH, "architecture/dependency-baseline.json"
            )
            self.assertEqual(len(baseline["baseline_violations"]), 1)
            (repo / "tools" / "document_worker.py").write_text(
                "def check():\n    return 'ok'\n", encoding="utf-8"
            )
            result = ma.check_repository(
                repo, POLICY_PATH, repo / "architecture" / "dependency-baseline.json"
            )
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(result["baseline_comparison"]["resolved_violation_count"], 1)
            self.assertEqual(result["baseline_comparison"]["new_violation_count"], 0)
            self.assertIn(
                "edge|tools.document_worker->tools.wiki_engine|FORBIDDEN_CROSS_CONTEXT",
                result["baseline_comparison"]["resolved_violation_keys"],
            )

    def test_new_cycle_against_clean_baseline_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = _fixture_repo(Path(tmp), "clean")
            _, baseline = ma.write_baseline(
                repo, POLICY_PATH, "architecture/dependency-baseline.json"
            )
            self.assertEqual(baseline["baseline_violations"], [])
            shutil.copytree(FIXTURES / "cycle", repo, dirs_exist_ok=True)
            result = ma.check_repository(
                repo, POLICY_PATH, repo / "architecture" / "dependency-baseline.json"
            )
            self.assertEqual(result["status"], "FAIL")
            self.assertIn(
                "cycle:module|tools.document_maintenance,tools.document_worker",
                result["baseline_comparison"]["new_violation_keys"],
            )

    def test_policy_digest_mismatch_fails_unless_explicitly_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = _fixture_repo(Path(tmp), "clean")
            ma.write_baseline(repo, POLICY_PATH, "architecture/dependency-baseline.json")
            modified = copy.deepcopy(ma.load_policy(POLICY_PATH))
            for context in modified["bounded_contexts"]:
                if context["id"] == "analytics":
                    context["allowed_dependencies"].append("agent_factory")
            result = ma.check_repository(
                repo,
                modified,
                repo / "architecture" / "dependency-baseline.json",
                policy_path="modified-policy.json",
            )
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(result["baseline_comparison"]["reason"], "policy_digest_mismatch")
            self.assertFalse(result["baseline_comparison"]["policy_digest_match"])
            ignored = ma.check_repository(
                repo,
                modified,
                repo / "architecture" / "dependency-baseline.json",
                policy_path="modified-policy.json",
                ignore_policy_digest=True,
            )
            self.assertEqual(ignored["status"], "PASS")
            self.assertFalse(ignored["baseline_comparison"]["policy_digest_match"])

    def test_missing_baseline_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = _fixture_repo(Path(tmp), "clean")
            result = ma.check_repository(
                repo,
                POLICY_PATH,
                repo / "architecture" / "missing-baseline.json",
            )
            self.assertEqual(result["status"], "FAIL")
            self.assertFalse(result["baseline_comparison"]["baseline_present"])
            self.assertEqual(result["baseline_comparison"]["reason"], "baseline_missing")

    def test_cli_check_exit_codes_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = _fixture_repo(Path(tmp), "forbidden_dependency")
            ma.write_baseline(repo, POLICY_PATH, "architecture/dependency-baseline.json")
            baseline_path = repo / "architecture" / "dependency-baseline.json"
            command = [
                sys.executable,
                "-m",
                "tools.module_architecture",
                "check",
                "--root",
                str(repo),
                "--policy",
                str(POLICY_PATH),
                "--baseline",
                str(baseline_path),
                "--json",
                "--observed-at",
                "2026-12-24T03:00:00Z",
            ]
            passing = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(passing.returncode, 0, passing.stderr)
            payload = json.loads(passing.stdout)
            self.assertEqual(payload["status"], "PASS")
            self.assertEqual(payload["observed_at"], "2026-12-24T03:00:00Z")
            self.assertEqual(
                payload["repository"]["commit_sha"],
                _git(repo, "rev-parse", "HEAD").stdout.strip(),
            )

            (repo / "tools" / "handoff.py").write_text(
                "from tools.wiki_engine import parse\n", encoding="utf-8"
            )
            failing = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(failing.returncode, 1, failing.stderr)
            failed_payload = json.loads(failing.stdout)
            self.assertEqual(failed_payload["status"], "FAIL")
            self.assertEqual(failed_payload["baseline_comparison"]["new_violation_count"], 1)


class RepositoryBaselineTests(unittest.TestCase):
    def test_repo_inventory_reports_measured_bounded_context_findings(self) -> None:
        receipt = ma.inventory_repository(ROOT, POLICY_PATH, observed_at="2026-12-24T00:00:00Z")
        self.assertEqual(receipt["status"], "INVENTORY")
        summary = receipt["summary"]
        self.assertGreaterEqual(summary["module_count"], 97)
        self.assertGreaterEqual(summary["module_edge_count"], 164)
        self.assertGreaterEqual(summary["entrypoint_count"], 44)
        self.assertEqual(summary["module_cycle_count"], 0)
        self.assertEqual(summary["context_cycle_count"], 0)
        self.assertEqual(summary["violation_count"], 0)
        violations = {item["key"] for item in receipt["violations"]}
        self.assertEqual(violations, set())
        external = {item["name"] for item in receipt["external_dependencies"]}
        self.assertTrue({"click", "yaml", "temporalio"}.issubset(external))
        self.assertIsNone(receipt["claims"]["solid_compliance_percentage"])
        self.assertFalse(receipt["claims"]["architecture_compliance_claimed"])

    def test_checked_in_baseline_matches_current_policy_and_prevents_new_debt(self) -> None:
        self.assertTrue(BASELINE_PATH.is_file(), "dependency baseline file must exist")
        baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        self.assertEqual(baseline["schema"], ma.SCHEMA_BASELINE)
        self.assertEqual(baseline["status"], "MEASURED")
        self.assertEqual(baseline["baseline_violations"], [])
        self.assertEqual(
            baseline["policy_digest_sha256"],
            ma.policy_digest(ma.load_policy(POLICY_PATH)),
        )
        receipt = ma.check_repository(
            ROOT,
            POLICY_PATH,
            BASELINE_PATH,
            observed_at="2026-12-24T00:00:00Z",
        )
        self.assertEqual(receipt["status"], "PASS", receipt["baseline_comparison"])
        self.assertEqual(receipt["baseline_comparison"]["new_violation_count"], 0)
        self.assertEqual(receipt["baseline_comparison"]["baseline_violation_count"], 0)
        self.assertEqual(receipt["baseline_comparison"]["current_violation_count"], 0)
        self.assertEqual(receipt["baseline_comparison"]["resolved_violation_count"], 0)
        self.assertEqual(receipt["command"], "check")
        self.assertEqual(receipt["observed_at"], "2026-12-24T00:00:00Z")
        self.assertRegex(receipt["repository"]["commit_sha"], r"^[0-9a-f]{40}$")
        self.assertNotIn(str(ROOT), json.dumps(receipt))


if __name__ == "__main__":
    unittest.main()
