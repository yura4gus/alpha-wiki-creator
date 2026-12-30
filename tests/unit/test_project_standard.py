"""Stdlib unittest coverage for AD-02-STD unified project standard bootstrap/adoption."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import architecture_governance as ag  # noqa: E402
from tools import coverage_governance as cg  # noqa: E402
from tools import project_standard as ps  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "project_standard"
SCHEMA_PATH = ROOT / "contracts" / "engineering-profile.schema.json"
GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
}


def _run(args: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        env={**GIT_ENV, "PYTHONDONTWRITEBYTECODE": "1"},
        check=False,
    )


def _git(repo: Path, *args: str) -> str:
    proc = _run(["git", "-C", str(repo), *args])
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc.stdout.strip()


def _init_git(repo: Path) -> str:
    proc = _run(["git", "init", "-q", "-b", "main", str(repo)])
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)
    _git(repo, "config", "user.name", "Project Standard Test")
    _git(repo, "config", "user.email", "project-standard-test@example.invalid")
    _git(repo, "config", "commit.gpgsign", "false")
    _git(repo, "config", "tag.gpgsign", "false")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "baseline")
    return _git(repo, "rev-parse", "HEAD")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _snapshot_tree(root: Path) -> dict[str, str]:
    snapshot: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if ".git" in path.parts:
            continue
        if path.is_file():
            snapshot[path.relative_to(root).as_posix()] = _sha256(path)
    return snapshot


def _expected_managed() -> set[str]:
    return set(json.loads((FIXTURES / "expected_managed_files.json").read_text(encoding="utf-8")))


def _valid_profile(target: Path) -> dict:
    return ps.parse_yaml_document((target / "alphadev.yaml").read_text(encoding="utf-8"))


def _write_profile(target: Path, doc: dict) -> None:
    (target / "alphadev.yaml").write_text(ps.dump_yaml_document(doc), encoding="utf-8")


def _finding_codes(receipt: dict) -> set[str]:
    return {item["code"] for item in receipt["findings"]}


def _check_against_schema(instance: object, schema: dict, root: dict, path: str = "$") -> list[str]:
    """Small JSON Schema subset checker for the generated profile contract (stdlib only)."""
    errors: list[str] = []
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/$defs/"):
            return [f"{path}: unsupported ref {ref}"]
        target = root["$defs"].get(ref.removeprefix("#/$defs/"))
        if target is None:
            return [f"{path}: unresolved ref {ref}"]
        return _check_against_schema(instance, target, root, path)
    if "oneOf" in schema:
        branch_errors = [
            _check_against_schema(instance, branch, root, path) for branch in schema["oneOf"]
        ]
        if not any(not item for item in branch_errors):
            return [f"{path}: does not match oneOf branches"]
        return []
    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: expected const {schema['const']!r}, got {instance!r}")
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: value {instance!r} not in enum")
    expected = schema.get("type")
    if expected is not None:
        types = expected if isinstance(expected, list) else [expected]
        checks = {
            "object": isinstance(instance, dict),
            "array": isinstance(instance, list),
            "string": isinstance(instance, str),
            "integer": isinstance(instance, int) and not isinstance(instance, bool),
            "number": isinstance(instance, (int, float)) and not isinstance(instance, bool),
            "boolean": isinstance(instance, bool),
            "null": instance is None,
        }
        if not any(checks.get(item, False) for item in types):
            errors.append(f"{path}: expected type {expected}, got {type(instance).__name__}")
            return errors
    if isinstance(instance, dict):
        properties = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(f"{path}: missing required key {key}")
        if isinstance(schema.get("minProperties"), int) and len(instance) < schema["minProperties"]:
            errors.append(f"{path}: too few properties")
        additional = schema.get("additionalProperties", True)
        for key, value in instance.items():
            if key in properties:
                errors.extend(_check_against_schema(value, properties[key], root, f"{path}.{key}"))
            elif additional is False:
                errors.append(f"{path}: unexpected key {key}")
            elif isinstance(additional, dict):
                errors.extend(_check_against_schema(value, additional, root, f"{path}.{key}"))
    if isinstance(instance, list):
        if isinstance(schema.get("minItems"), int) and len(instance) < schema["minItems"]:
            errors.append(f"{path}: too few items")
        if isinstance(schema.get("maxItems"), int) and len(instance) > schema["maxItems"]:
            errors.append(f"{path}: too many items")
        if schema.get("uniqueItems") and len({json.dumps(item, sort_keys=True) for item in instance}) != len(instance):
            errors.append(f"{path}: duplicate items")
        items_schema = schema.get("items")
        if isinstance(items_schema, dict):
            for index, item in enumerate(instance):
                errors.extend(_check_against_schema(item, items_schema, root, f"{path}[{index}]"))
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: below minimum")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: above maximum")
    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: shorter than minLength")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append(f"{path}: longer than maxLength")
        if "pattern" in schema and not __import__("re").fullmatch(schema["pattern"], instance):
            errors.append(f"{path}: does not match pattern {schema['pattern']}")
    return errors


class SchemaContractTests(unittest.TestCase):
    def test_schema_declares_contract_fields_profiles_roles_and_safe_bootstrap(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(
            schema["$id"],
            "https://alpha-wiki.local/contracts/engineering-profile.schema.json",
        )
        self.assertEqual(schema["properties"]["schema_version"]["const"], ps.SCHEMA_VERSION)
        self.assertEqual(set(schema["required"]), set(ps.SCHEMA_KEYS))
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
        self.assertEqual(
            schema["properties"]["roles"]["items"]["$ref"], "#/$defs/role"
        )
        self.assertEqual(tuple(defs["profileName"]["enum"]), ps.PROFILES)
        self.assertEqual(tuple(defs["roleId"]["enum"]), ps.ROLE_IDS)
        self.assertEqual(
            tuple(defs["architectureProfileName"]["enum"]), ps.ARCHITECTURE_PROFILES
        )
        self.assertEqual(defs["thresholds"]["properties"]["line_minimum"]["default"], 80)
        self.assertEqual(defs["thresholds"]["properties"]["branch_minimum"]["default"], 75)
        self.assertEqual(
            defs["thresholds"]["properties"]["changed_lines_minimum"]["default"], 90
        )
        self.assertEqual(
            defs["bootstrap"]["properties"]["new_project_defaults"]["properties"][
                "overwrite_existing"
            ]["const"],
            False,
        )
        self.assertEqual(
            defs["bootstrap"]["properties"]["existing_project_incremental"]["properties"][
                "delete_existing"
            ]["const"],
            False,
        )
        self.assertEqual(defs["quality"]["properties"]["quality_receipt_schema"]["const"], "alpha-wiki.engineering-quality.v1")
        self.assertEqual(len(defs["acceptance"]["properties"]["lifecycle"]["const"]), 7)
        self.assertEqual(len(defs["acceptance"]["properties"]["verification_states"]["const"]), 7)

    def test_generated_profiles_conform_to_schema_contract(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        for profile in ("backend-hexagonal", "public-web", "documentation", "utility", "frontend"):
            with self.subTest(profile=profile), tempfile.TemporaryDirectory() as tmp:
                target = Path(tmp) / "service"
                ps.init_project(target, project_id=f"schema-{profile}", profile=profile)
                doc = _valid_profile(target)
                self.assertEqual(_check_against_schema(doc, schema, schema), [])


class FreshInitTests(unittest.TestCase):
    def test_fresh_init_generates_expected_managed_files_canons_roles_and_gates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "service"
            result = ps.init_project(
                target,
                project_id="sample-service",
                name="Sample Service",
                description="Sample backend service",
                profile="backend-hexagonal",
            )
            self.assertEqual(result["status"], "OK")
            self.assertTrue(result["changed"])
            expected_files = _expected_managed()
            actual_files = {
                path.relative_to(target).as_posix()
                for path in target.rglob("*")
                if path.is_file()
            }
            self.assertEqual(actual_files, expected_files | {".alphadev/manifest.json"})
            self.assertEqual(set(result["created"]), expected_files | {".alphadev/manifest.json"})

            doc = _valid_profile(target)
            self.assertEqual(doc["schema_version"], ps.SCHEMA_VERSION)
            self.assertEqual(doc["bootstrap"]["mode"], "new-project")
            self.assertEqual(doc["project"]["profile"], "backend-hexagonal")
            self.assertEqual(doc["database"]["profile"], "generic-postgres")
            self.assertTrue(doc["database"]["applicable"])
            self.assertFalse(doc["quality"]["legacy_adoption"]["applicable"])
            self.assertEqual(doc["quality"]["thresholds"]["line_minimum"], 80)
            self.assertEqual(doc["quality"]["thresholds"]["branch_minimum"], 75)
            self.assertEqual(doc["quality"]["thresholds"]["changed_lines_minimum"], 90)
            self.assertEqual(len(doc["roles"]), 9)
            self.assertEqual([role["id"] for role in doc["roles"]], list(ps.ROLE_IDS))
            self.assertEqual(
                {role["title"] for role in doc["roles"]},
                {"Product", "Engineering", "Database", "Architecture", "DevOps", "Security", "QA", "AI/Knowledge", "Growth/SEO"},
            )
            seo = next(role for role in doc["roles"] if role["id"] == "growth-seo")
            self.assertFalse(seo["required"])
            self.assertIn("public-web", seo["mandatory_for_profiles"])
            self.assertTrue(all(canon["required"] for canon in doc["canon_bindings"]))
            canon_ids = {canon["id"] for canon in doc["canon_bindings"]}
            self.assertIn("project-agents-contract", canon_ids)
            self.assertIn("architecture-policy", canon_ids)
            self.assertIn("roles-profile", canon_ids)

            validators = {gate["validator"] for gate in doc["ci"]["governance_gates"]}
            self.assertEqual(validators, set(ps.VALIDATORS))
            gates = {gate["id"]: gate for gate in doc["ci"]["governance_gates"]}
            for gate_id in ("architecture", "contracts", "database", "coverage"):
                self.assertTrue(gates[gate_id]["applicable"], gate_id)
                self.assertIn(f"python3 -m {gates[gate_id]['validator']}", gates[gate_id]["command"])
            self.assertFalse(gates["module-architecture"]["applicable"])
            self.assertEqual(gates["module-architecture"]["condition_path"], "architecture/module-boundaries.json")
            self.assertFalse(gates["release-bom"]["applicable"])
            self.assertEqual(gates["release-bom"]["condition_path"], "release-bom.json")

            architecture = json.loads((target / "architecture/profile.json").read_text(encoding="utf-8"))
            self.assertEqual(architecture["profile"], "backend-hexagonal")
            self.assertEqual(ag.validate_profile(architecture), architecture)
            self.assertIn("core/entities/**", architecture["layers"]["domain"])
            self.assertEqual(architecture["cycles_policy"]["policy"], "forbid")
            self.assertEqual(architecture["enforcement_level"], "blocking")

            policy = cg.normalize_policy(target / "quality/coverage-policy.json")
            self.assertEqual(policy["thresholds"]["line_minimum"], 80)
            self.assertEqual(policy["thresholds"]["branch_minimum"], 75)
            self.assertEqual(policy["thresholds"]["changed_lines_minimum"], 90)
            self.assertFalse(policy["thresholds"]["regression_allowed"])

            agents = (target / "AGENTS.md").read_text(encoding="utf-8")
            for heading in (
                "Architecture & SOLID Canon",
                "Database Canon",
                "Contracts Canon",
                "Quality, Tests and Coverage",
                "Security",
                "CI Governance Gates",
                "Roles",
                "Acceptance and Evidence",
            ):
                self.assertIn(heading, agents)
            self.assertIn("X-Plan / ITSPlan is the only task authority", agents)
            self.assertIn("draft skeletons only", agents)

            self.assertFalse((target / "contracts/openapi.yaml").exists())
            self.assertFalse((target / "contracts/openapi.schema.json").exists())
            openapi_template = (target / "contracts/templates/openapi.yaml.template").read_text(encoding="utf-8")
            event_template = (target / "contracts/templates/event.schema.json.template").read_text(encoding="utf-8")
            self.assertIn("DRAFT", openapi_template)
            self.assertIn("TODO", openapi_template)
            self.assertIn("DRAFT", event_template)
            self.assertIn("TODO", event_template)
            self.assertTrue((target / "database/README.md").is_file())
            self.assertTrue((target / "database/domain-model.md").is_file())
            self.assertTrue((target / "database/erd.md").is_file())
            self.assertTrue((target / "database/schema.sql.template").is_file())
            self.assertTrue((target / "database/migrations/README.md").is_file())
            self.assertFalse(any((target / "database/migrations").glob("*.sql")))

            roles_doc = json.loads((target / "agents/roles.json").read_text(encoding="utf-8"))
            self.assertEqual(roles_doc["schema"], ps.ROLES_SCHEMA)
            self.assertEqual(len(roles_doc["roles"]), 9)
            self.assertEqual(
                next(role for role in roles_doc["roles"] if role["id"] == "growth-seo")["required_for_project"],
                False,
            )
            manifest = json.loads((target / ".alphadev/manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["schema"], ps.MANIFEST_SCHEMA)
            self.assertEqual(manifest["mode"], "new-project")
            for entry in manifest["managed_files"]:
                self.assertEqual(entry["status"], "generated")
                self.assertEqual(_sha256(target / entry["path"]), entry["sha256"])

            validation = ps.validate_project(target)
            self.assertEqual(validation["status"], "PASS")
            self.assertEqual(validation["findings"], [])
            self.assertEqual(validation["warnings"], [])
            self.assertEqual(validation["project"]["profile"], "backend-hexagonal")
            self.assertEqual(validation["references"]["roles"]["count"], 9)
            self.assertEqual(validation["manifest"]["status"], "MATCH")
            self.assertEqual(validation["profile_sha256"], _sha256(target / "alphadev.yaml"))

    def test_repeat_init_is_idempotent_and_does_not_duplicate_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "service"
            first = ps.init_project(target, project_id="repeat-service", profile="backend-hexagonal")
            self.assertEqual(first["status"], "OK")
            snapshot = _snapshot_tree(target)
            second = ps.init_project(target, project_id="repeat-service", profile="backend-hexagonal")
            self.assertEqual(second["status"], "UNCHANGED")
            self.assertFalse(second["changed"])
            self.assertEqual(second["created"], [])
            self.assertEqual(second["planned_creates"], [])
            self.assertEqual(second["preserved_existing"], [])
            self.assertEqual(_snapshot_tree(target), snapshot)
            self.assertEqual(
                len({path.relative_to(target).as_posix() for path in target.rglob("*") if path.is_file()}),
                len(_expected_managed()) + 1,
            )
            self.assertEqual(ps.validate_project(target)["status"], "PASS")

    def test_init_refuses_non_empty_directory_without_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "existing"
            target.mkdir()
            marker = target / "keep.txt"
            marker.write_text("existing content\n", encoding="utf-8")
            with self.assertRaises(ps.ProjectStandardError):
                ps.init_project(target, project_id="existing", profile="utility")
            self.assertEqual(marker.read_text(encoding="utf-8"), "existing content\n")
            self.assertEqual([path.name for path in target.iterdir()], ["keep.txt"])

    def test_public_web_requires_seo_role_and_frontend_architecture_mapping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "site"
            ps.init_project(target, project_id="public-site", profile="public-web")
            doc = _valid_profile(target)
            seo = next(role for role in doc["roles"] if role["id"] == "growth-seo")
            self.assertTrue(seo["required"])
            self.assertIn("public-web", seo["mandatory_for_profiles"])
            self.assertEqual(doc["architecture"]["architecture_profile"], "frontend")
            self.assertIn("Public Web SEO Mandate", (target / "AGENTS.md").read_text(encoding="utf-8"))
            roles_doc = json.loads((target / "agents/roles.json").read_text(encoding="utf-8"))
            self.assertTrue(
                next(role for role in roles_doc["roles"] if role["id"] == "growth-seo")["required_for_project"]
            )
            self.assertEqual(ps.validate_project(target)["status"], "PASS")


class InvalidProfileTests(unittest.TestCase):
    def _assert_invalid(self, mutator, expected_code: str) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "service"
            ps.init_project(target, project_id="invalid-check", profile="backend-hexagonal")
            doc = _valid_profile(target)
            mutator(doc)
            _write_profile(target, doc)
            receipt = ps.validate_project(target)
            self.assertEqual(receipt["status"], "FAIL")
            self.assertIn(expected_code, _finding_codes(receipt))

    def test_invalid_schema_version_rejected(self) -> None:
        self._assert_invalid(lambda doc: doc.__setitem__("schema_version", "alphadev.engineering-profile/99"), "PROFILE_SCHEMA_VERSION_INVALID")

    def test_unknown_profile_rejected(self) -> None:
        self._assert_invalid(lambda doc: doc["project"].__setitem__("profile", "mobile"), "PROFILE_NAME_INVALID")

    def test_invalid_threshold_rejected(self) -> None:
        self._assert_invalid(lambda doc: doc["quality"]["thresholds"].__setitem__("line_minimum", 150), "THRESHOLD_INVALID")

    def test_unknown_top_level_and_missing_project_id_rejected(self) -> None:
        def mutate(doc: dict) -> None:
            doc["extra_field"] = True
            del doc["project"]["id"]

        self._assert_invalid(mutate, "PROFILE_UNKNOWN_FIELD")
        self._assert_invalid(mutate, "PROFILE_MISSING_FIELD")

    def test_unsafe_bootstrap_overwrite_rejected(self) -> None:
        self._assert_invalid(
            lambda doc: doc["bootstrap"]["existing_project_incremental"].__setitem__("overwrite_existing", True),
            "BOOTSTRAP_POLICY_INVALID",
        )

    def test_architecture_profile_mapping_mismatch_rejected(self) -> None:
        self._assert_invalid(
            lambda doc: doc["architecture"].__setitem__("architecture_profile", "documentation"),
            "ARCHITECTURE_PROFILE_MAPPING_MISMATCH",
        )

    def test_draft_contract_with_active_spec_path_rejected(self) -> None:
        self._assert_invalid(
            lambda doc: doc["contracts"]["api"].__setitem__("spec_path", "contracts/openapi.yaml"),
            "DRAFT_CONTRACT_FAKE_SPEC",
        )

    def test_duplicate_or_missing_roles_rejected(self) -> None:
        def duplicate(doc: dict) -> None:
            doc["roles"].append(copy.deepcopy(doc["roles"][0]))

        def missing(doc: dict) -> None:
            doc["roles"] = [role for role in doc["roles"] if role["id"] != "qa"]

        self._assert_invalid(duplicate, "ROLES_INVALID")
        self._assert_invalid(missing, "ROLE_MISSING")

    def test_required_canon_missing_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "service"
            ps.init_project(target, project_id="missing-canon", profile="backend-hexagonal")
            (target / "AGENTS.md").unlink()
            receipt = ps.validate_project(target)
            self.assertEqual(receipt["status"], "FAIL")
            self.assertIn("REQUIRED_REFERENCE_MISSING", _finding_codes(receipt))
            self.assertIn("MANIFEST_MANAGED_FILE_MISSING", _finding_codes(receipt))

    def test_public_web_without_required_seo_role_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "site"
            ps.init_project(target, project_id="site-no-seo", profile="public-web")
            doc = _valid_profile(target)
            seo = next(role for role in doc["roles"] if role["id"] == "growth-seo")
            seo["required"] = False
            _write_profile(target, doc)
            receipt = ps.validate_project(target)
            self.assertEqual(receipt["status"], "FAIL")
            self.assertIn("PUBLIC_WEB_SEO_ROLE_REQUIRED", _finding_codes(receipt))

    def test_malformed_yaml_profile_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "service"
            ps.init_project(target, project_id="bad-yaml", profile="utility")
            (target / "alphadev.yaml").write_text("schema_version: [unterminated\n", encoding="utf-8")
            receipt = ps.validate_project(target)
            self.assertEqual(receipt["status"], "FAIL")
            self.assertIn("PROFILE_INVALID", _finding_codes(receipt))


class AdoptionTests(unittest.TestCase):
    def _existing_repo(self, base: Path) -> Path:
        repo = base / "existing"
        shutil.copytree(FIXTURES / "existing_project", repo)
        _init_git(repo)
        with (repo / "src/app.py").open("a", encoding="utf-8") as stream:
            stream.write("\n# dirty tracked edit\n")
        (repo / "notes.txt").write_text("untracked user note\n", encoding="utf-8")
        return repo

    def test_adopt_dry_run_preserves_repo_and_reports_delta_and_unknown_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._existing_repo(Path(tmp))
            head_before = _git(repo, "rev-parse", "HEAD")
            status_before = _git(repo, "status", "--porcelain")
            snapshot_before = _snapshot_tree(repo)
            result = ps.adopt_project(
                repo,
                project_id="existing-project",
                name="Existing Project",
                profile="utility",
                write=False,
            )
            self.assertEqual(result["status"], "PLANNED")
            self.assertFalse(result["write"])
            self.assertFalse(result["changed"])
            self.assertTrue(result["would_change"])
            self.assertEqual(result["created"], [])
            self.assertEqual(_snapshot_tree(repo), snapshot_before)
            self.assertEqual(_git(repo, "rev-parse", "HEAD"), head_before)
            self.assertEqual(_git(repo, "status", "--porcelain"), status_before)
            self.assertEqual(result["target"]["commit_sha"], head_before)
            self.assertTrue(result["target"]["dirty"])
            self.assertEqual(result["target"]["source_state"], "DIRTY")

            planned = set(result["delta"]["planned_creates"])
            self.assertIn("alphadev.yaml", planned)
            self.assertIn("architecture/profile.json", planned)
            self.assertIn("contracts/templates/openapi.yaml.template", planned)
            self.assertNotIn("AGENTS.md", planned)
            self.assertNotIn("contracts/README.md", planned)
            preserved = {item["path"]: item for item in result["delta"]["preserved_existing"]}
            self.assertEqual(set(preserved), {"AGENTS.md", "contracts/README.md"})
            self.assertEqual(preserved["AGENTS.md"]["sha256"], _sha256(repo / "AGENTS.md"))
            self.assertEqual(preserved["contracts/README.md"]["sha256"], _sha256(repo / "contracts/README.md"))
            unknown_paths = {item["path"] for item in result["delta"]["unknown_paths"]}
            self.assertIn("AGENTS.md", unknown_paths)
            self.assertIn("contracts/README.md", unknown_paths)
            self.assertIn("pyproject.toml", unknown_paths)
            self.assertIn(".gitlab-ci.yml", unknown_paths)
            self.assertTrue(all(item["conformance"] == "UNKNOWN" for item in result["delta"]["unknown_paths"]))
            detected = {item["path"] for item in result["scan"]["detected_manifests"]}
            self.assertTrue({"AGENTS.md", "pyproject.toml", ".gitlab-ci.yml", "contracts"} <= detected)
            self.assertEqual(
                {gate["validator"] for gate in result["integration_plan"]["gates"]},
                set(ps.VALIDATORS),
            )

    def test_adopt_write_preserves_all_existing_files_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._existing_repo(Path(tmp))
            head_before = _git(repo, "rev-parse", "HEAD")
            existing_hashes = {
                rel: _hash
                for rel, _hash in _snapshot_tree(repo).items()
                if rel != ".git"
            }
            dirty_before = _git(repo, "diff", "--", "src/app.py")
            result = ps.adopt_project(
                repo,
                project_id="existing-project",
                name="Existing Project",
                profile="utility",
                write=True,
            )
            self.assertEqual(result["status"], "APPLIED")
            self.assertTrue(result["changed"])
            self.assertTrue((repo / "alphadev.yaml").is_file())
            self.assertTrue((repo / ".alphadev/manifest.json").is_file())
            # Every pre-existing file (including dirty tracked and untracked files) is byte-identical.
            for rel, expected_hash in existing_hashes.items():
                self.assertEqual(_sha256(repo / rel), expected_hash, rel)
            self.assertEqual(_git(repo, "rev-parse", "HEAD"), head_before)
            self.assertIn("dirty tracked edit", (repo / "src/app.py").read_text(encoding="utf-8"))
            self.assertEqual((repo / "notes.txt").read_text(encoding="utf-8"), "untracked user note\n")
            self.assertEqual(_git(repo, "diff", "--", "src/app.py"), dirty_before)
            self.assertEqual(
                (repo / "AGENTS.md").read_text(encoding="utf-8"),
                (FIXTURES / "existing_project/AGENTS.md").read_text(encoding="utf-8"),
            )
            self.assertEqual(
                (repo / "contracts/README.md").read_text(encoding="utf-8"),
                (FIXTURES / "existing_project/contracts/README.md").read_text(encoding="utf-8"),
            )
            manifest = json.loads((repo / ".alphadev/manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["mode"], "existing-project-incremental")
            by_path = {entry["path"]: entry for entry in manifest["managed_files"]}
            self.assertEqual(by_path["AGENTS.md"]["status"], "preserved-existing")
            self.assertEqual(by_path["contracts/README.md"]["status"], "preserved-existing")
            self.assertEqual(by_path["alphadev.yaml"]["status"], "generated")
            doc = _valid_profile(repo)
            self.assertEqual(doc["bootstrap"]["mode"], "existing-project-incremental")
            self.assertTrue(doc["quality"]["legacy_adoption"]["applicable"])
            self.assertTrue(doc["quality"]["legacy_adoption"]["baseline_required"])
            self.assertTrue(doc["quality"]["legacy_adoption"]["allow_existing_debt"])

            validation = ps.validate_project(repo)
            self.assertEqual(validation["status"], "PASS")
            self.assertEqual(validation["findings"], [])
            self.assertEqual(validation["manifest"]["status"], "MATCH")

            snapshot_after_first = _snapshot_tree(repo)
            second = ps.adopt_project(
                repo,
                project_id="existing-project",
                name="Existing Project",
                profile="utility",
                write=True,
            )
            self.assertEqual(second["status"], "UNCHANGED")
            self.assertFalse(second["changed"])
            self.assertEqual(second["created"], [])
            self.assertEqual(second["delta"]["planned_creates"], [])
            self.assertEqual(_snapshot_tree(repo), snapshot_after_first)

            context = ps.render_context(repo)
            self.assertEqual(context["repository"]["commit_sha"], head_before)
            self.assertEqual(context["validation"]["status"], "PASS")
            self.assertEqual(len(context["roles"]), 9)

    def test_adopt_never_overwrites_existing_incompatible_architecture_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "existing"
            (repo / "architecture").mkdir(parents=True)
            custom = '{"schema_version": "custom/v0", "owner": "keep-me"}\n'
            (repo / "architecture/profile.json").write_text(custom, encoding="utf-8")
            _init_git(repo)
            result = ps.adopt_project(repo, project_id="existing", profile="backend-hexagonal", write=True)
            self.assertEqual(result["status"], "APPLIED")
            self.assertEqual((repo / "architecture/profile.json").read_text(encoding="utf-8"), custom)
            self.assertIn("architecture/profile.json", {item["path"] for item in result["preserved_existing"]})
            validation = ps.validate_project(repo)
            self.assertEqual(validation["status"], "FAIL")
            self.assertIn("ARCHITECTURE_PROFILE_INVALID", _finding_codes(validation))
            manifest = json.loads((repo / ".alphadev/manifest.json").read_text(encoding="utf-8"))
            entries = {entry["path"]: entry for entry in manifest["managed_files"]}
            self.assertEqual(entries["architecture/profile.json"]["status"], "preserved-existing")

    def test_adopt_without_git_reports_unknown_repo_state_and_unknown_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "plain"
            repo.mkdir()
            (repo / "README.md").write_text("# Plain project\n", encoding="utf-8")
            result = ps.adopt_project(repo, project_id="plain", profile="utility", write=False)
            self.assertEqual(result["status"], "PLANNED")
            self.assertEqual(result["target"]["commit_sha"], "UNKNOWN")
            self.assertEqual(result["target"]["source_state"], "UNKNOWN")
            self.assertFalse(result["target"]["git_available"])
            self.assertTrue(
                any(item["path"] == "." and item["conformance"] == "UNKNOWN" for item in result["delta"]["unknown_paths"])
            )
            self.assertEqual(result["created"], [])
            self.assertFalse((repo / "alphadev.yaml").exists())


class ContextAndDeterminismTests(unittest.TestCase):
    def test_render_context_has_exact_sha_hashes_refs_gates_roles_and_no_dump_or_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "service"
            ps.init_project(
                repo,
                project_id="context-service",
                name="Context Service",
                description="internal description should not be dumped",
                profile="backend-hexagonal",
            )
            sha = _init_git(repo)
            secret_sentinel = "SUPER_SECRET_SENTINEL_7f3a9b1c2d"
            (repo / "src").mkdir()
            (repo / "src/config.py").write_text(
                f'API_TOKEN = "{secret_sentinel}"\n# repository body should not be dumped\n',
                encoding="utf-8",
            )
            context = ps.render_context(repo)
            self.assertEqual(context["schema"], ps.CONTEXT_SCHEMA)
            self.assertEqual(context["repository"]["commit_sha"], sha)
            self.assertEqual(context["repository"]["source_state"], "DIRTY")
            self.assertTrue(context["repository"]["dirty"])
            self.assertEqual(context["profile_ref"]["path"], "alphadev.yaml")
            self.assertEqual(context["profile_ref"]["sha256"], _sha256(repo / "alphadev.yaml"))
            self.assertEqual(
                context["manifest_ref"]["sha256"], _sha256(repo / ".alphadev/manifest.json")
            )
            self.assertEqual(
                context["architecture_ref"]["sha256"], _sha256(repo / "architecture/profile.json")
            )
            self.assertEqual(context["architecture_ref"]["profile"], "backend-hexagonal")
            self.assertEqual(len(context["canon_refs"]), len(ps._canon_bindings()))
            for canon in context["canon_refs"]:
                self.assertTrue(canon["exists"], canon["path"])
                self.assertEqual(canon["sha256"], _sha256(repo / canon["path"]))
                self.assertNotIn("description", canon)
            self.assertEqual(len(context["required_gates"]), 6)
            self.assertEqual(
                {gate["validator"] for gate in context["required_gates"]},
                set(ps.VALIDATORS),
            )
            self.assertEqual(len(context["roles"]), 9)
            self.assertEqual([role["id"] for role in context["roles"]], list(ps.ROLE_IDS))
            self.assertEqual(
                context["quality"]["coverage_policy_ref"]["sha256"],
                _sha256(repo / "quality/coverage-policy.json"),
            )
            self.assertEqual(
                context["context_limits"],
                {"repo_dump": False, "file_contents_included": False, "secrets_included": False},
            )
            rendered = json.dumps(context, sort_keys=True)
            self.assertNotIn(secret_sentinel, rendered)
            self.assertNotIn(str(repo), rendered)
            self.assertNotIn("internal description should not be dumped", rendered)
            self.assertNotIn("Generated and hash-tracked by AlphaDev", rendered)
            self.assertNotIn("write_text", rendered)
            self.assertLess(len(rendered), 20000)
            first = ps._canonical_json(context)
            second = ps._canonical_json(ps.render_context(repo))
            self.assertEqual(first, second)

            (repo / "src/config.py").unlink()
            (repo / "README.md").write_text("# committed change\n", encoding="utf-8")
            _git(repo, "add", "-A")
            _git(repo, "commit", "-q", "-m", "second commit")
            new_sha = _git(repo, "rev-parse", "HEAD")
            self.assertNotEqual(new_sha, sha)
            updated = ps.render_context(repo)
            self.assertEqual(updated["repository"]["commit_sha"], new_sha)
            self.assertEqual(updated["repository"]["source_state"], "CLEAN")

    def test_cli_commands_and_validator_integration_are_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cli-service"
            init = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.project_standard",
                    "init",
                    "--target",
                    str(target),
                    "--project-id",
                    "cli-service",
                    "--profile",
                    "backend-hexagonal",
                ],
                cwd=ROOT,
            )
            self.assertEqual(init.returncode, 0, init.stderr)
            init_payload = json.loads(init.stdout)
            self.assertEqual(init_payload["status"], "OK")
            repeat = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.project_standard",
                    "init",
                    "--target",
                    str(target),
                    "--project-id",
                    "cli-service",
                    "--profile",
                    "backend-hexagonal",
                ],
                cwd=ROOT,
            )
            self.assertEqual(repeat.returncode, 0, repeat.stderr)
            self.assertEqual(json.loads(repeat.stdout)["status"], "UNCHANGED")

            validate = _run(
                [sys.executable, "-m", "tools.project_standard", "validate", "--target", str(target)],
                cwd=ROOT,
            )
            self.assertEqual(validate.returncode, 0, validate.stderr)
            validation = json.loads(validate.stdout)
            self.assertEqual(validation["status"], "PASS")
            self.assertEqual(validation["repository"]["commit_sha"], "UNKNOWN")

            context = _run(
                [sys.executable, "-m", "tools.project_standard", "render-context", "--target", str(target)],
                cwd=ROOT,
            )
            self.assertEqual(context.returncode, 0, context.stderr)
            self.assertEqual(json.loads(context.stdout)["schema"], ps.CONTEXT_SCHEMA)

            arch = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.architecture_governance",
                    "validate-profile",
                    str(target / "architecture/profile.json"),
                    "--format",
                    "text",
                ],
                cwd=ROOT,
            )
            self.assertEqual(arch.returncode, 0, arch.stderr)
            self.assertIn("VALID profile=backend-hexagonal", arch.stdout)

            # Canon registry validation works with stdlib-only parsing because alphadev.yaml is JSON-compatible YAML.
            _init_git(target)
            canon = _run(
                [sys.executable, "-m", "tools.canon_registry", "validate", "--repo", str(target)],
                cwd=ROOT,
            )
            self.assertEqual(canon.returncode, 0, canon.stdout + canon.stderr)
            self.assertEqual(json.loads(canon.stdout)["status"], "PASS")

            doc = _valid_profile(target)
            doc["project"]["profile"] = "not-a-profile"
            _write_profile(target, doc)
            invalid = _run(
                [sys.executable, "-m", "tools.project_standard", "validate", "--target", str(target)],
                cwd=ROOT,
            )
            self.assertEqual(invalid.returncode, 1)
            self.assertIn("PROFILE_NAME_INVALID", {item["code"] for item in json.loads(invalid.stdout)["findings"]})

            missing = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.project_standard",
                    "adopt",
                    "--target",
                    str(Path(tmp) / "missing-target"),
                    "--profile",
                    "utility",
                ],
                cwd=ROOT,
            )
            self.assertEqual(missing.returncode, 2)
            self.assertEqual(json.loads(missing.stdout)["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
