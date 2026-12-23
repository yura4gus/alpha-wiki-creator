"""Tests for AD-02-CONTRACT: Git-native canon/contract registry and validator."""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import canon_registry as cr

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "canon_registry"
SCHEMA_PATH = ROOT / "contracts" / "canon-registry.schema.json"
FIXED_NOW = "2026-12-23T12:00:00Z"
SECRET_VALUE = "sk-test-very-secret-value-0123456789abcdef"


def _git(repo: Path, *args: str, date: str | None = None) -> str:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    if date:
        env["GIT_AUTHOR_DATE"] = date
        env["GIT_COMMITTER_DATE"] = date
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return result.stdout.strip()


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_json(path: Path, data: object) -> None:
    _write(path, json.dumps(data, indent=2) + "\n")


def _make_repo(root: Path, files: dict[str, str], message: str = "initial commit") -> str:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "canon-test@example.test")
    _git(root, "config", "user.name", "Canon Test")
    for name, content in files.items():
        _write(root / name, content)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", message, date="2026-12-23T10:00:00+00:00")
    return _git(root, "rev-parse", "HEAD")


def _load_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def _schema() -> dict:
    return _load_json(SCHEMA_PATH)


def _sample_openapi(version: str = "1.0.0", *, owner: str | None = "platform-team", consumers=None) -> dict:
    doc = {
        "openapi": "3.0.3",
        "info": {"title": "Sample API", "version": version},
        "paths": {
            "/items": {
                "get": {
                    "operationId": "listItems",
                    "responses": {
                        "200": {
                            "description": "ok",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {"id": {"type": "string"}},
                                        "required": ["id"],
                                    }
                                }
                            },
                        }
                    },
                }
            }
        },
    }
    if owner is not None:
        doc["info"]["x-owner"] = owner
    if consumers is not None:
        doc["x-consumers"] = consumers
    return doc


def _sample_yaml_policy_json(owner: str = "standards-team") -> str:
    return json.dumps(
        {
            "owner": owner,
            "version": "1.0",
            "consumers": ["svc-a"],
            "exception_policy": "docs/exceptions.md",
            "rules": {"strict": True},
        }
    )


def _valid_repo_files() -> dict[str, str]:
    return {
        "contracts/openapi.json": json.dumps(
            _sample_openapi(consumers=["web", "mobile"]), indent=2
        )
        + "\n",
        "contracts/event.schema.json": json.dumps(
            {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "title": "SampleEvent",
                "type": "object",
                "properties": {"id": {"type": "string"}},
                "required": ["id"],
            },
            indent=2,
        )
        + "\n",
        "policies/review.yaml": _sample_yaml_policy_json(),
        "AGENTS.md": "# Sample Project Instructions\n\n- Owner: project-team\n- Version: 1.0\n\nFollow tests.\n",
        "migrations/001_create_items.sql": "-- migration: 001\nCREATE TABLE items (id TEXT PRIMARY KEY);\n",
        "docs/ADR-010-sample.md": "# ADR-010 — Sample\n\n- Status: Accepted\n- Date: 2026-12-23\n- Owner: architecture-team\n\n## Context\n\nSample.\n",
    }


def _assert_valid_receipt(test: unittest.TestCase, receipt: dict) -> None:
    schema = _schema()
    violations = cr.validate_instance_against_schema(
        receipt, schema["$defs"]["receipt"], root_schema=schema
    )
    test.assertEqual(violations, [], f"receipt schema violations: {violations}")
    required_violation_keys = {"code", "severity", "path", "rule", "message", "evidence"}
    for violation in receipt["violations"]:
        test.assertTrue(required_violation_keys <= set(violation))
        test.assertIsInstance(violation["evidence"], list)


def _assert_valid_registry(test: unittest.TestCase, registry: dict) -> None:
    schema = _schema()
    violations = cr.validate_instance_against_schema(registry, schema)
    test.assertEqual(violations, [], f"registry schema violations: {violations}")


class CanonRegistrySchemaTests(unittest.TestCase):
    def test_schema_document_is_structurally_valid_and_versioned(self) -> None:
        schema = _schema()
        self.assertEqual(cr.validate_json_schema_document(schema, "contracts/canon-registry.schema.json"), [])
        self.assertEqual(schema["properties"]["schema"]["const"], cr.REGISTRY_SCHEMA)
        self.assertEqual(schema["properties"]["schema"]["const"], "alphadev.canon-registry/1")
        self.assertEqual(schema["$defs"]["receipt"]["properties"]["schema"]["const"], cr.RECEIPT_SCHEMA)
        record_required = set(schema["$defs"]["record"]["required"])
        for field in (
            "contract_id",
            "project_id",
            "repository_id",
            "source_path",
            "commit_sha",
            "blob_sha",
            "content_sha256",
            "contract_type",
            "owner",
            "version",
            "consumers",
            "validation_rule",
            "validation_method",
            "enforcement_status",
            "exception_policy",
            "evidence_refs",
            "discovered_at",
        ):
            self.assertIn(field, record_required)
        self.assertEqual(
            set(schema["$defs"]["contract_type"]["enum"]),
            set(cr.CONTRACT_TYPES),
        )
        for contract_type in (
            "yaml_policy",
            "openapi",
            "event_schema",
            "json_schema",
            "sql_schema",
            "migration",
            "adr",
            "agents_standard",
            "coverage_policy",
            "other",
        ):
            self.assertIn(contract_type, schema["$defs"]["contract_type"]["enum"])

    def test_stdlib_schema_validator_rejects_bad_registry_documents(self) -> None:
        schema = _schema()
        registry = cr.discover_repository(
            ROOT,
            project_id="alpha-wiki",
            repository_id="alpha-wiki-creator",
            observed_at=FIXED_NOW,
        )
        _assert_valid_registry(self, registry)
        broken = copy.deepcopy(registry)
        broken["schema"] = "wrong"
        broken["records"] = "not-a-list"
        violations = cr.validate_instance_against_schema(broken, schema)
        self.assertTrue(any("schema" in v["path"] or "schema" in v["message"] for v in violations))
        self.assertTrue(any("records" in v["message"] or "records" in v["path"] for v in violations))


class DiscoveryTests(unittest.TestCase):
    def test_real_repository_discovery_is_idempotent_with_exact_head_and_hashes(self) -> None:
        first = cr.discover_repository(
            ROOT,
            project_id="alpha-wiki",
            repository_id="alpha-wiki-creator",
            observed_at=FIXED_NOW,
        )
        second = cr.discover_repository(
            ROOT,
            project_id="alpha-wiki",
            repository_id="alpha-wiki-creator",
            observed_at=FIXED_NOW,
        )
        self.assertEqual(
            json.dumps(first, sort_keys=True),
            json.dumps(second, sort_keys=True),
        )
        _assert_valid_registry(self, first)
        head = _git(ROOT, "rev-parse", "HEAD")
        self.assertEqual(first["commit_sha"], head)
        self.assertEqual(first["schema"], cr.REGISTRY_SCHEMA)
        self.assertEqual(first["project_id"], "alpha-wiki")
        self.assertEqual(first["repository_id"], "alpha-wiki-creator")
        self.assertGreater(len(first["records"]), 10)

        paths = [r["source_path"] for r in first["records"]]
        self.assertEqual(paths, sorted(paths))
        ids = [r["contract_id"] for r in first["records"]]
        self.assertEqual(len(ids), len(set(ids)))
        for record in first["records"]:
            self.assertEqual(
                record["contract_id"],
                cr.contract_id_for("alpha-wiki", "alpha-wiki-creator", record["source_path"]),
            )
            self.assertEqual(record["commit_sha"], head)
            self.assertEqual(record["discovered_at"], FIXED_NOW)
            self.assertIn(record["contract_type"], cr.CONTRACT_TYPES)
            self.assertTrue(record["validation_rule"])
            self.assertTrue(record["validation_method"])
            self.assertIn(record["enforcement_status"], cr.ENFORCEMENT_STATUSES)
            self.assertIn("exception_policy", record)
            self.assertIsInstance(record["evidence_refs"], list)

        by_path = {r["source_path"]: r for r in first["records"]}
        quality = by_path["contracts/engineering-quality.schema.json"]
        data = (ROOT / "contracts/engineering-quality.schema.json").read_bytes()
        self.assertEqual(quality["contract_type"], "json_schema")
        self.assertEqual(quality["content_sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(quality["blob_sha"], cr.git_blob_sha(data))
        self.assertEqual(quality["owner"], "UNKNOWN")
        self.assertEqual(quality["owner_status"], "UNKNOWN")
        self.assertIn(quality["consumers_status"], {"UNRESOLVED", "UNKNOWN"})
        self.assertEqual(quality["tracked"], True)
        self.assertEqual(quality["worktree_status"], "CLEAN")
        self.assertEqual(by_path["AGENTS.md"]["contract_type"], "agents_standard")
        self.assertEqual(by_path["docs/ADR-001-alpha-wiki-agentops-boundary.md"]["contract_type"], "adr")
        self.assertEqual(by_path["contracts/canon-registry.schema.json"]["contract_type"], "json_schema")
        # No file bodies are copied into the registry.
        dumped = json.dumps(first, sort_keys=True)
        self.assertNotIn("Machine-readable Quality First assessment receipt", dumped)
        self.assertNotIn("Document Worker is present here", dumped)

    def test_temp_git_repo_exact_sha_hash_dirty_state_and_secret_exclusion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            head = _make_repo(
                repo,
                {
                    **_valid_repo_files(),
                    ".env": f"API_KEY={SECRET_VALUE}\n",
                    "policies/credentials.yaml": f"api_key: {SECRET_VALUE}\n",
                    "notes.txt": "not a supported contract\n",
                },
            )
            registry = cr.discover_repository(
                repo,
                project_id="demo",
                repository_id="demo-repo",
                observed_at=FIXED_NOW,
            )
            _assert_valid_registry(self, registry)
            self.assertEqual(registry["commit_sha"], head)
            by_path = {r["source_path"]: r for r in registry["records"]}
            self.assertIn("contracts/openapi.json", by_path)
            self.assertNotIn("notes.txt", by_path)
            self.assertNotIn(".env", by_path)
            self.assertNotIn("policies/credentials.yaml", by_path)
            self.assertEqual(registry["summary"]["skipped_secret_like"], 1)
            dumped = json.dumps(registry, sort_keys=True)
            self.assertNotIn(SECRET_VALUE, dumped)
            self.assertNotIn("API_KEY=", dumped)
            self.assertNotIn(".env", dumped)

            openapi_record = by_path["contracts/openapi.json"]
            data = (repo / "contracts/openapi.json").read_bytes()
            self.assertEqual(openapi_record["commit_sha"], head)
            self.assertEqual(openapi_record["blob_sha"], cr.git_blob_sha(data))
            self.assertEqual(openapi_record["content_sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(openapi_record["tracked"], True)
            self.assertEqual(openapi_record["worktree_status"], "CLEAN")
            self.assertEqual(openapi_record["owner"], "platform-team")
            self.assertEqual(openapi_record["owner_status"], "EXPLICIT")
            self.assertEqual(openapi_record["consumers"], ["web", "mobile"])
            self.assertEqual(openapi_record["consumers_status"], "EXPLICIT")
            self.assertEqual(openapi_record["evidence_refs"], [f"contracts/openapi.json@{head}"])

            yaml_record = by_path["policies/review.yaml"]
            self.assertEqual(yaml_record["contract_type"], "yaml_policy")
            self.assertEqual(yaml_record["owner"], "standards-team")
            self.assertEqual(yaml_record["version"], "1.0")
            self.assertEqual(yaml_record["consumers_status"], "EXPLICIT")
            self.assertEqual(yaml_record["exception_policy"]["status"], "DEFINED")

            # Modify a tracked file and add an untracked contract; HEAD stays exact.
            modified = _sample_openapi(version="1.1.0")
            _write_json(repo / "contracts/openapi.json", modified)
            _write_json(
                repo / "contracts/extra.schema.json",
                {
                    "type": "object",
                    "properties": {"value": {"type": "string"}},
                },
            )
            dirty = cr.discover_repository(
                repo,
                project_id="demo",
                repository_id="demo-repo",
                observed_at=FIXED_NOW,
            )
            self.assertEqual(dirty["commit_sha"], head)
            dirty_by_path = {r["source_path"]: r for r in dirty["records"]}
            modified_record = dirty_by_path["contracts/openapi.json"]
            modified_bytes = (repo / "contracts/openapi.json").read_bytes()
            self.assertEqual(modified_record["commit_sha"], head)
            self.assertEqual(modified_record["worktree_status"], "MODIFIED")
            self.assertEqual(modified_record["content_sha256"], hashlib.sha256(modified_bytes).hexdigest())
            self.assertEqual(modified_record["blob_sha"], cr.git_blob_sha(modified_bytes))
            self.assertEqual(
                modified_record["evidence_refs"],
                [f"contracts/openapi.json@{modified_record['blob_sha']}"],
            )
            extra_record = dirty_by_path["contracts/extra.schema.json"]
            self.assertEqual(extra_record["tracked"], False)
            self.assertEqual(extra_record["worktree_status"], "UNTRACKED")
            self.assertEqual(dirty["summary"]["untracked"], 1)
            # Repeated discovery over unchanged working tree is idempotent.
            dirty_again = cr.discover_repository(
                repo,
                project_id="demo",
                repository_id="demo-repo",
                observed_at=FIXED_NOW,
            )
            self.assertEqual(json.dumps(dirty, sort_keys=True), json.dumps(dirty_again, sort_keys=True))

    def test_missing_owner_and_consumers_are_explicit_unknown_or_unresolved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            _make_repo(
                repo,
                {
                    "contracts/openapi.json": json.dumps(
                        _sample_openapi(owner=None, consumers=None), indent=2
                    )
                    + "\n",
                    "policies/plain.yaml": json.dumps({"rules": {"strict": True}}),
                    "AGENTS.md": "# Agent Instructions\n\nNo owner or version metadata here.\n",
                },
            )
            registry = cr.discover_repository(
                repo,
                project_id="demo",
                repository_id="demo-repo",
                observed_at=FIXED_NOW,
            )
            _assert_valid_registry(self, registry)
            by_path = {r["source_path"]: r for r in registry["records"]}
            for name in ("contracts/openapi.json", "policies/plain.yaml", "AGENTS.md"):
                record = by_path[name]
                self.assertEqual(record["owner"], "UNKNOWN")
                self.assertEqual(record["owner_status"], "UNKNOWN")
                self.assertEqual(record["consumers"], [])
                self.assertIn(record["consumers_status"], {"UNRESOLVED", "UNKNOWN"})
                self.assertEqual(record["version"], "1.0.0" if name.endswith(".json") else "UNKNOWN")
                self.assertEqual(
                    record["exception_policy"],
                    {"status": "UNKNOWN", "policy_ref": None, "exceptions_allowed": None},
                )
            self.assertGreaterEqual(registry["summary"]["owner_unknown"], 3)
            self.assertGreaterEqual(registry["summary"]["consumers_unresolved"], 3)
            self.assertIn("owners_unknown:3", registry["gaps"])
            self.assertTrue(any(g.startswith("consumers_unresolved:") for g in registry["gaps"]))

    def test_explicit_consumers_status_unknown_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            doc = _sample_openapi(consumers={"status": "UNKNOWN"})
            _make_repo(repo, {"contracts/openapi.json": json.dumps(doc)})
            registry = cr.discover_repository(
                repo, project_id="p", repository_id="r", observed_at=FIXED_NOW
            )
            record = registry["records"][0]
            self.assertEqual(record["consumers"], [])
            self.assertEqual(record["consumers_status"], "UNKNOWN")


class ValidationTests(unittest.TestCase):
    def test_yaml_policy_validation_dependency_missing_and_duplicate_json_subset(self) -> None:
        valid = cr.validate_contract_file(
            FIXTURES / "yaml/valid-policy-json.yaml",
            "yaml_policy",
            source_path="policies/valid-policy.yaml",
        )
        self.assertEqual(valid["status"], "PASS")
        self.assertEqual(valid["violations"], [])

        duplicate = cr.validate_contract_file(
            FIXTURES / "yaml/duplicate-policy-json.yaml",
            "yaml_policy",
            source_path="policies/duplicate.yaml",
        )
        self.assertEqual(duplicate["status"], "FAIL")
        self.assertEqual(duplicate["violations"][0]["code"], "YAML_DUPLICATE_KEY")
        self.assertIn("duplicate YAML key 'owner'", duplicate["violations"][0]["message"])

        real_yaml = "owner: standards\nrules:\n  require_review: true\n"
        with mock.patch.object(cr, "_import_yaml", return_value=None):
            dependent = cr.validate_yaml_policy_text(real_yaml, "policies/real.yaml")
        self.assertEqual(len(dependent), 1)
        self.assertEqual(dependent[0]["code"], "DEPENDENCY_MISSING")
        self.assertEqual(dependent[0]["severity"], "ERROR")
        self.assertEqual(dependent[0]["rule"], "yaml-policy-syntax")
        self.assertIn("PyYAML", dependent[0]["message"])
        self.assertEqual(cr._status_for_violations(dependent), "BLOCKED")

        coverage = cr.validate_contract_file(
            FIXTURES / "coverage/coverage-policy.yaml",
            source_path="coverage-policy.yaml",
        )
        self.assertEqual(coverage["status"], "PASS")
        self.assertEqual(coverage["contract_type"], "coverage_policy")

        sql_ok = cr.validate_contract_file(
            FIXTURES / "sql/001_create_users.sql", "migration", source_path="migrations/001_create_users.sql"
        )
        self.assertEqual(sql_ok["status"], "PASS")
        sql_bad = cr.validate_contract_file(
            FIXTURES / "sql/invalid-empty.sql", "sql_schema", source_path="schema.sql"
        )
        self.assertEqual(sql_bad["status"], "FAIL")
        self.assertIn("SQL_EMPTY", {v["code"] for v in sql_bad["violations"]})
        with tempfile.TemporaryDirectory() as tmp_unversioned:
            unversioned = Path(tmp_unversioned) / "create_users.sql"
            unversioned.write_text("CREATE TABLE users (id TEXT PRIMARY KEY);\n", encoding="utf-8")
            migration_unversioned = cr.validate_contract_file(
                unversioned, "migration", source_path="migrations/create_users.sql"
            )
        self.assertEqual(migration_unversioned["status"], "PARTIAL")
        self.assertIn("MIGRATION_VERSION_MISSING", {v["code"] for v in migration_unversioned["violations"]})

        adr_ok = cr.validate_contract_file(
            FIXTURES / "adr/valid-adr.md", "adr", source_path="docs/ADR-101-example.md"
        )
        self.assertEqual(adr_ok["status"], "PASS")
        adr_bad = cr.validate_contract_file(
            FIXTURES / "adr/invalid-adr.md", "adr", source_path="docs/ADR-102-bad.md"
        )
        self.assertEqual(adr_bad["status"], "FAIL")
        self.assertEqual(
            {"ADR_METADATA_MISSING", "ADR_TITLE_MISSING"},
            {v["code"] for v in adr_bad["violations"]},
        )
        agents_ok = cr.validate_contract_file(
            FIXTURES / "agents/AGENTS.md", "agents_standard", source_path="AGENTS.md"
        )
        self.assertEqual(agents_ok["status"], "PASS")

    @unittest.skipUnless(cr.yaml_available(), "PyYAML not installed; real YAML parser tests skipped")
    def test_real_yaml_invalid_and_duplicate_keys_rejected_with_exact_diagnostic(self) -> None:
        invalid = cr.validate_contract_file(
            FIXTURES / "yaml/invalid-policy.yaml", "yaml_policy", source_path="policies/invalid.yaml"
        )
        self.assertEqual(invalid["status"], "FAIL")
        self.assertEqual(invalid["violations"][0]["code"], "YAML_INVALID")
        self.assertIn("line", invalid["violations"][0]["message"])
        duplicate = cr.validate_contract_file(
            FIXTURES / "yaml/duplicate-policy-real.yaml",
            "yaml_policy",
            source_path="policies/duplicate-real.yaml",
        )
        self.assertEqual(duplicate["status"], "FAIL")
        self.assertEqual(duplicate["violations"][0]["code"], "YAML_DUPLICATE_KEY")
        self.assertIn("duplicate YAML key 'owner'", duplicate["violations"][0]["message"])
        self.assertIn("line 2", duplicate["violations"][0]["message"])

    def test_invalid_openapi_rejected_with_exact_diagnostics(self) -> None:
        baseline = cr.validate_contract_file(
            FIXTURES / "openapi/baseline.json", "openapi", source_path="openapi/baseline.json"
        )
        self.assertEqual(baseline["status"], "PASS")
        invalid = cr.validate_contract_file(
            FIXTURES / "openapi/semantic-invalid.json",
            "openapi",
            source_path="openapi/semantic-invalid.json",
        )
        self.assertEqual(invalid["status"], "FAIL")
        codes = {v["code"] for v in invalid["violations"]}
        self.assertEqual(
            {
                "OPENAPI_INFO_VERSION_MISSING",
                "OPENAPI_PATH_PARAMETER_NOT_REQUIRED",
                "OPENAPI_RESPONSES_MISSING",
                "OPENAPI_COMPONENTS_INVALID",
            },
            codes,
        )
        for violation in invalid["violations"]:
            self.assertTrue(violation["path"].startswith("openapi/semantic-invalid.json#"))
            self.assertEqual(violation["rule"], "openapi-3.x-structure")
            self.assertTrue(violation["message"])
            self.assertIsInstance(violation["evidence"], list)
        syntax = cr.validate_contract_file(
            FIXTURES / "openapi/invalid-syntax.json",
            "openapi",
            source_path="openapi/invalid-syntax.json",
        )
        self.assertEqual(syntax["status"], "FAIL")
        self.assertEqual(syntax["violations"][0]["code"], "JSON_INVALID")
        self.assertIn("line 5 column 1", syntax["violations"][0]["message"])
        self.assertEqual(syntax["violations"][0]["rule"], "json-syntax")

    def test_openapi_yaml_dependency_missing_is_graceful(self) -> None:
        yaml_text = (
            "openapi: 3.0.3\n"
            "info:\n  title: YAML API\n  version: 1.0.0\n"
            "paths:\n  /ping:\n    get:\n      responses:\n        '200':\n          description: ok\n"
        )
        with mock.patch.object(cr, "_import_yaml", return_value=None):
            violations = cr._validate_content("openapi", "api.yaml", yaml_text.encode())
        self.assertEqual([v["code"] for v in violations], ["DEPENDENCY_MISSING"])
        self.assertEqual(cr._status_for_violations(violations), "BLOCKED")


class OpenApiDiffTests(unittest.TestCase):
    def setUp(self) -> None:
        self.baseline = _load_json(FIXTURES / "openapi/baseline.json")
        self.breaking = _load_json(FIXTURES / "openapi/target-breaking.json")
        self.additive = _load_json(FIXTURES / "openapi/target-additive.json")

    def _diff(self, target: dict, policy: dict | None = None) -> dict:
        receipt = cr.diff_openapi(
            self.baseline,
            target,
            policy=policy,
            baseline_sha="1" * 40,
            target_sha="2" * 40,
            project_id="demo",
            repository_id="demo-repo",
            observed_at=FIXED_NOW,
        )
        _assert_valid_receipt(self, receipt)
        return receipt

    def test_breaking_openapi_changes_are_detected(self) -> None:
        receipt = self._diff(self.breaking)
        self.assertEqual(receipt["status"], "FAIL")
        self.assertFalse(receipt["ok"])
        self.assertEqual(receipt["source_sha"], "2" * 40)
        self.assertEqual(receipt["baseline_sha"], "1" * 40)
        self.assertTrue(receipt["diff"]["breaking"])
        codes = {change["code"] for change in receipt["diff"]["changes"]}
        required = {
            "API_PATH_REMOVED",
            "API_OPERATION_REMOVED",
            "API_REQUIRED_PARAMETER_REMOVED",
            "API_REQUIRED_PARAMETER_ADDED",
            "API_REQUEST_REQUIRED_FIELD_ADDED",
            "API_RESPONSE_REMOVED",
            "API_RESPONSE_FIELD_REMOVED",
            "API_SCHEMA_TYPE_CHANGED",
            "API_ENUM_VALUE_REMOVED",
        }
        self.assertTrue(required <= codes, f"missing: {sorted(required - codes)}")
        for code in required:
            self.assertIn(code, {v["code"] for v in receipt["violations"]})
        for violation in receipt["violations"]:
            self.assertEqual(violation["severity"], "ERROR")
            self.assertEqual(violation["rule"], "openapi-compatibility")
            self.assertTrue(violation["path"].startswith("#/paths/"))
        # Deterministic output.
        again = self._diff(self.breaking)
        self.assertEqual(json.dumps(receipt, sort_keys=True), json.dumps(again, sort_keys=True))

    def test_compatible_additive_change_accepted_when_policy_permits(self) -> None:
        receipt = self._diff(self.additive)
        self.assertEqual(receipt["status"], "PASS")
        self.assertTrue(receipt["ok"])
        self.assertEqual(receipt["violations"], [])
        self.assertFalse(receipt["diff"]["breaking"])
        changes = receipt["diff"]["changes"]
        self.assertTrue(changes)
        self.assertTrue(all(change["classification"] == "ADDITIVE" for change in changes))
        codes = {change["code"] for change in changes}
        for expected in (
            "API_PATH_ADDED",
            "API_OPERATION_ADDED",
            "API_OPTIONAL_PARAMETER_ADDED",
            "API_OPTIONAL_REQUEST_FIELD_ADDED",
            "API_RESPONSE_FIELD_ADDED",
            "API_RESPONSE_ADDED",
            "API_ENUM_VALUE_ADDED",
        ):
            self.assertIn(expected, codes)

        denied = self._diff(self.additive, policy={"allow_new_paths": False})
        self.assertEqual(denied["status"], "FAIL")
        path_added = [c for c in denied["diff"]["changes"] if c["code"] == "API_PATH_ADDED"]
        self.assertEqual(len(path_added), 1)
        self.assertEqual(path_added[0]["classification"], "BREAKING")
        self.assertEqual(path_added[0]["rule"], "compatibility-policy")
        self.assertIn("API_PATH_ADDED", {v["code"] for v in denied["violations"]})

        denied_all = self._diff(self.additive, policy={"allow_additive": False})
        self.assertEqual(denied_all["status"], "FAIL")
        self.assertTrue(all(c["classification"] == "BREAKING" for c in denied_all["diff"]["changes"]))

    def test_openapi_diff_refuses_invalid_documents(self) -> None:
        invalid = _load_json(FIXTURES / "openapi/semantic-invalid.json")
        receipt = cr.diff_openapi(
            invalid,
            self.baseline,
            baseline_sha="1" * 40,
            target_sha="2" * 40,
            observed_at=FIXED_NOW,
        )
        self.assertEqual(receipt["status"], "FAIL")
        _assert_valid_receipt(self, receipt)
        self.assertIn("OPENAPI_INFO_VERSION_MISSING", {v["code"] for v in receipt["violations"]})
        self.assertEqual(receipt["diff"]["changes"], [])


class EventSchemaDiffTests(unittest.TestCase):
    def setUp(self) -> None:
        self.baseline = _load_json(FIXTURES / "events/baseline.json")
        self.breaking = _load_json(FIXTURES / "events/breaking.json")
        self.compatible = _load_json(FIXTURES / "events/compatible.json")

    def test_event_schema_breaking_required_type_enum_changes_detected(self) -> None:
        receipt = cr.diff_event_schemas(
            self.baseline,
            self.breaking,
            baseline_sha="a" * 40,
            target_sha="b" * 40,
            observed_at=FIXED_NOW,
        )
        _assert_valid_receipt(self, receipt)
        self.assertEqual(receipt["status"], "FAIL")
        self.assertTrue(receipt["diff"]["breaking"])
        codes = {change["code"] for change in receipt["diff"]["changes"]}
        self.assertEqual(
            {
                "EVENT_REQUIRED_PROPERTY_ADDED",
                "EVENT_SCHEMA_TYPE_CHANGED",
                "EVENT_ENUM_VALUE_REMOVED",
            },
            codes,
        )
        self.assertEqual(codes, {v["code"] for v in receipt["violations"]})

    def test_event_schema_compatible_additive_change_respects_policy(self) -> None:
        receipt = cr.diff_event_schemas(
            self.baseline,
            self.compatible,
            baseline_sha="a" * 40,
            target_sha="b" * 40,
            observed_at=FIXED_NOW,
        )
        _assert_valid_receipt(self, receipt)
        self.assertEqual(receipt["status"], "PASS")
        self.assertEqual(receipt["violations"], [])
        codes = {change["code"] for change in receipt["diff"]["changes"]}
        self.assertIn("EVENT_OPTIONAL_PROPERTY_ADDED", codes)
        self.assertIn("EVENT_ENUM_VALUE_ADDED", codes)
        self.assertIn("EVENT_SCHEMA_TYPE_WIDENED", codes)
        self.assertTrue(all(change["classification"] in {"ADDITIVE", "COMPATIBLE"} for change in receipt["diff"]["changes"]))

        denied = cr.diff_event_schemas(
            self.baseline,
            self.compatible,
            policy={"allow_optional_event_fields": False},
            baseline_sha="a" * 40,
            target_sha="b" * 40,
            observed_at=FIXED_NOW,
        )
        self.assertEqual(denied["status"], "FAIL")
        self.assertIn("EVENT_OPTIONAL_PROPERTY_ADDED", {v["code"] for v in denied["violations"]})

    def test_asyncapi_removed_channel_is_breaking(self) -> None:
        baseline = {
            "asyncapi": "2.6.0",
            "info": {"title": "Events", "version": "1.0.0"},
            "channels": {
                "orders": {"messages": {"created": {"payload": self.baseline}}},
                "audit": {"messages": {"logged": {"payload": self.baseline}}},
            },
        }
        target = copy.deepcopy(baseline)
        del target["channels"]["audit"]
        receipt = cr.diff_event_schemas(
            baseline,
            target,
            kind="asyncapi",
            baseline_sha="a" * 40,
            target_sha="b" * 40,
            observed_at=FIXED_NOW,
        )
        self.assertEqual(receipt["status"], "FAIL")
        self.assertIn("EVENT_CHANNEL_REMOVED", {v["code"] for v in receipt["violations"]})
        _assert_valid_receipt(self, receipt)


class ReferenceAndClientVerificationTests(unittest.TestCase):
    def _registry(self, repo: Path, observed_at: str = FIXED_NOW) -> dict:
        registry = cr.discover_repository(
            repo, project_id="demo", repository_id="demo-repo", observed_at=observed_at
        )
        _assert_valid_registry(self, registry)
        return registry

    def test_verify_clean_registry_and_stale_or_missing_references(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            head = _make_repo(repo, _valid_repo_files())
            registry = self._registry(repo)
            receipt = cr.verify_repository(
                repo,
                registry,
                observed_at=FIXED_NOW,
                registry_path="registry.json",
                registry_sha256="c" * 64,
            )
            _assert_valid_receipt(self, receipt)
            self.assertEqual(receipt["status"], "PASS", receipt["violations"])
            self.assertEqual(receipt["operation"], "verify")
            self.assertEqual(receipt["source_sha"], head)
            self.assertEqual(receipt["baseline_sha"], head)
            self.assertEqual(receipt["summary"]["records_checked"], len(registry["records"]))
            self.assertTrue(all(check["status"] == "PASS" for check in receipt["checks"]))

            # Uncommitted content change -> stale content and stale path@sha evidence.
            changed = _sample_openapi(version="1.1.0")
            _write_json(repo / "contracts/openapi.json", changed)
            stale = cr.verify_repository(repo, registry, observed_at=FIXED_NOW)
            _assert_valid_receipt(self, stale)
            self.assertEqual(stale["status"], "FAIL")
            codes = {v["code"] for v in stale["violations"]}
            self.assertIn("SOURCE_CONTENT_CHANGED", codes)
            self.assertIn("STALE_REFERENCE", codes)
            by_path = {c["source_path"]: c for c in stale["checks"]}
            self.assertEqual(by_path["contracts/openapi.json"]["status"], "FAIL")

            # Committing creates a stale commit pin warning; cleaning afterwards passes.
            _git(repo, "add", "contracts/openapi.json")
            _git(repo, "commit", "-q", "-m", "change api", date="2026-12-23T11:00:00+00:00")
            head2 = _git(repo, "rev-parse", "HEAD")
            self.assertNotEqual(head, head2)
            stale_commit = cr.verify_repository(repo, registry, observed_at=FIXED_NOW)
            codes = {v["code"] for v in stale_commit["violations"]}
            self.assertIn("SOURCE_COMMIT_STALE", codes)
            self.assertIn("SOURCE_CONTENT_CHANGED", codes)
            self.assertEqual(stale_commit["source_sha"], head2)
            self.assertEqual(stale_commit["baseline_sha"], head)
            fresh_registry = self._registry(repo)
            clean = cr.verify_repository(repo, fresh_registry, observed_at=FIXED_NOW)
            self.assertEqual(clean["status"], "PASS")
            self.assertEqual(clean["source_sha"], head2)

            # Missing file and malformed/missing evidence refs are explicit failures.
            (repo / "AGENTS.md").unlink()
            fresh_registry["records"][0]["evidence_refs"] = [
                "contracts/openapi.json@" + "0" * 40,
                "missing.yaml@" + "1" * 40,
                "bad-ref@xyz",
            ]
            missing = cr.verify_repository(repo, fresh_registry, observed_at=FIXED_NOW)
            _assert_valid_receipt(self, missing)
            codes = {v["code"] for v in missing["violations"]}
            self.assertIn("SOURCE_MISSING", codes)
            self.assertIn("REFERENCE_MISSING", codes)
            self.assertIn("STALE_REFERENCE", codes)
            self.assertIn("REFERENCE_INVALID", codes)
            self.assertEqual(missing["status"], "FAIL")

    def test_generated_client_manifest_references(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            head = _make_repo(
                repo,
                {**_valid_repo_files(), "clients/sdk.json": '{"generated": true}\n'},
            )
            registry = self._registry(repo)
            openapi_record = next(
                r for r in registry["records"] if r["source_path"] == "contracts/openapi.json"
            )
            valid_object_manifest = {
                "path": "clients/sdk.json",
                "generated_from": {
                    "path": "contracts/openapi.json",
                    "commit_sha": head,
                    "content_sha256": openapi_record["content_sha256"],
                },
            }
            valid_string_manifest = {
                "path": "clients/sdk.json",
                "generated_from": f"contracts/openapi.json@{head}",
            }
            ok = cr.verify_repository(
                repo,
                registry,
                client_manifests=[valid_object_manifest, valid_string_manifest],
                observed_at=FIXED_NOW,
            )
            _assert_valid_receipt(self, ok)
            self.assertEqual(ok["status"], "PASS", ok["violations"])
            self.assertEqual(ok["clients"]["provided"], 2)
            self.assertTrue(all(check["status"] == "OK" for check in ok["clients"]["checks"]))

            stale_manifest = {
                "path": "clients/sdk.json",
                "generated_from": {
                    "path": "contracts/openapi.json",
                    "commit_sha": "f" * 40,
                    "content_sha256": "e" * 64,
                },
            }
            stale = cr.verify_repository(
                repo, registry, client_manifests=[stale_manifest], observed_at=FIXED_NOW
            )
            _assert_valid_receipt(self, stale)
            self.assertEqual(stale["status"], "FAIL")
            codes = {v["code"] for v in stale["violations"]}
            self.assertIn("CLIENT_GENERATED_FROM_STALE", codes)

            unknown = cr.verify_repository(
                repo,
                registry,
                client_manifests=[
                    {
                        "path": "clients/sdk.json",
                        "generated_from": "contracts/unknown.json@" + head,
                    }
                ],
                observed_at=FIXED_NOW,
            )
            self.assertIn("CLIENT_CONTRACT_UNKNOWN", {v["code"] for v in unknown["violations"]})
            self.assertEqual(unknown["clients"]["checks"][0]["status"], "UNKNOWN")

            missing = cr.verify_repository(
                repo,
                registry,
                client_manifests=[{"path": "clients/sdk.json"}],
                observed_at=FIXED_NOW,
            )
            self.assertIn("CLIENT_GENERATED_FROM_MISSING", {v["code"] for v in missing["violations"]})
            self.assertEqual(missing["clients"]["checks"][0]["status"], "UNKNOWN")
            self.assertIn("linkage=UNKNOWN", json.dumps(missing))


class ExceptionLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "repo"
        invalid_openapi = {
            "openapi": "3.0.3",
            "info": {"title": "Broken API"},
            "paths": {"/pets": {"get": {"responses": {}}}},
        }
        _make_repo(
            self.repo,
            {
                "contracts/api.yaml": json.dumps(invalid_openapi) + "\n",
                "contracts/other.json": json.dumps(_sample_openapi()) + "\n",
            },
        )
        self.registry = cr.discover_repository(
            self.repo, project_id="demo", repository_id="demo-repo", observed_at=FIXED_NOW
        )
        self.base_receipt = cr.validate_repository(
            self.repo, registry=self.registry, observed_at=FIXED_NOW
        )
        self.assertEqual(self.base_receipt["status"], "FAIL")
        self.assertIn(
            "OPENAPI_RESPONSES_MISSING",
            {v["code"] for v in self.base_receipt["violations"]},
        )

    def _validate(self, exceptions: list[dict] | None = None) -> dict:
        receipt = cr.validate_repository(
            self.repo,
            registry=self.registry,
            exceptions=exceptions,
            observed_at=FIXED_NOW,
        )
        _assert_valid_receipt(self, receipt)
        return receipt

    def test_valid_scoped_exception_suppresses_matching_failures(self) -> None:
        exception = {
            "exception_id": "EX-VALID",
            "owner": "standards-team",
            "reason": "Scoped temporary exception for API contract repair.",
            "scope": "contracts/api.yaml",
            "expires_at": "2026-12-31T23:59:59Z",
            "approval_ref": "APPROVAL-42",
        }
        receipt = self._validate([exception])
        self.assertEqual(receipt["status"], "PASS")
        self.assertEqual(cr.receipt_exit_code(receipt), 0)
        self.assertTrue(receipt["violations"])
        self.assertTrue(all(v.get("suppressed_by") == "EX-VALID" for v in receipt["violations"]))
        self.assertEqual(receipt["exceptions"]["provided"], 1)
        self.assertEqual(receipt["exceptions"]["applied"][0]["exception_id"], "EX-VALID")
        self.assertGreater(receipt["exceptions"]["applied"][0]["matched_violations"], 0)
        self.assertEqual(receipt["exceptions"]["rejected"], [])

        same = self._validate([exception])
        self.assertEqual(json.dumps(receipt, sort_keys=True), json.dumps(same, sort_keys=True))

    def test_code_filtered_exception_suppresses_only_matching_code(self) -> None:
        exception = {
            "exception_id": "EX-CODE",
            "owner": "standards-team",
            "reason": "Only the missing responses violation is scoped.",
            "scope": "contracts/api.yaml",
            "expires_at": "2026-12-31T23:59:59Z",
            "approval_ref": "APPROVAL-43",
            "codes": ["OPENAPI_RESPONSES_MISSING"],
        }
        receipt = self._validate([exception])
        self.assertEqual(receipt["status"], "FAIL")
        suppressed = [v for v in receipt["violations"] if v.get("suppressed_by")]
        active_errors = [
            v
            for v in receipt["violations"]
            if not v.get("suppressed_by") and v["severity"] == "ERROR"
        ]
        self.assertTrue(suppressed)
        self.assertTrue(all(v["code"] == "OPENAPI_RESPONSES_MISSING" for v in suppressed))
        self.assertTrue(active_errors)
        self.assertTrue(all(v["code"] != "OPENAPI_RESPONSES_MISSING" for v in active_errors))

    def test_expired_or_invalid_exception_never_suppresses_failures(self) -> None:
        expired = {
            "exception_id": "EX-EXPIRED",
            "owner": "standards-team",
            "reason": "Expired exception.",
            "scope": "contracts/api.yaml",
            "expires_at": "2026-12-01T00:00:00Z",
            "approval_ref": "APPROVAL-OLD",
        }
        receipt = self._validate([expired])
        self.assertEqual(receipt["status"], "FAIL")
        self.assertEqual(cr.receipt_exit_code(receipt), 1)
        self.assertTrue(receipt["violations"])
        self.assertTrue(all(not v.get("suppressed_by") for v in receipt["violations"]))
        self.assertEqual(receipt["exceptions"]["rejected"][0]["code"], "EXPIRED")
        self.assertEqual(receipt["exceptions"]["applied"], [])

        invalid = {
            "exception_id": "EX-INVALID",
            "owner": "standards-team",
            "reason": "Missing approval reference.",
            "scope": "contracts/api.yaml",
            "expires_at": "2026-12-31T23:59:59Z",
        }
        invalid_receipt = self._validate([invalid])
        self.assertEqual(invalid_receipt["status"], "FAIL")
        self.assertEqual(invalid_receipt["exceptions"]["rejected"][0]["code"], "INVALID_EXCEPTION")
        self.assertIn("approval_ref", invalid_receipt["exceptions"]["rejected"][0]["message"])
        self.assertTrue(all(not v.get("suppressed_by") for v in invalid_receipt["violations"]))

        broad = {
            "exception_id": "EX-BROAD",
            "owner": "standards-team",
            "reason": "Global scope must be rejected.",
            "scope": "*",
            "expires_at": "2026-12-31T23:59:59Z",
            "approval_ref": "APPROVAL-BROAD",
        }
        broad_receipt = self._validate([broad])
        self.assertEqual(broad_receipt["status"], "FAIL")
        self.assertEqual(broad_receipt["exceptions"]["rejected"][0]["code"], "INVALID_EXCEPTION")
        self.assertIn("scope", broad_receipt["exceptions"]["rejected"][0]["message"])

        wrong_scope = {
            "exception_id": "EX-OTHER",
            "owner": "standards-team",
            "reason": "Different path only.",
            "scope": "contracts/other.json",
            "expires_at": "2026-12-31T23:59:59Z",
            "approval_ref": "APPROVAL-OTHER",
        }
        wrong_receipt = self._validate([wrong_scope])
        self.assertEqual(wrong_receipt["status"], "FAIL")
        self.assertEqual(wrong_receipt["exceptions"]["applied"][0]["matched_violations"], 0)
        self.assertTrue(all(not v.get("suppressed_by") for v in wrong_receipt["violations"]))

    def test_fixture_exceptions_load_and_apply(self) -> None:
        valid = json.loads((FIXTURES / "exceptions/valid.json").read_text(encoding="utf-8"))
        # Fixture scope is contracts/api.yaml and code filter API_PATH_REMOVED -> valid but unused here.
        receipt = self._validate(valid)
        self.assertEqual(receipt["status"], "FAIL")
        self.assertEqual(receipt["exceptions"]["applied"][0]["matched_violations"], 0)
        expired = json.loads((FIXTURES / "exceptions/expired.json").read_text(encoding="utf-8"))
        expired_receipt = self._validate(expired)
        self.assertEqual(expired_receipt["exceptions"]["rejected"][0]["code"], "EXPIRED")


class CliAndDeterminismTests(unittest.TestCase):
    def _run(self, args: list[str], cwd: Path = ROOT) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(ROOT / "tools" / "canon_registry.py"), *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
        )

    def test_cli_discover_validate_diff_verify_exit_codes_and_determinism(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            _make_repo(repo, _valid_repo_files())
            first = self._run(
                [
                    "discover",
                    "--repo",
                    str(repo),
                    "--project-id",
                    "demo",
                    "--repository-id",
                    "demo-repo",
                    "--observed-at",
                    FIXED_NOW,
                ]
            )
            self.assertEqual(first.returncode, 0, first.stderr)
            second = self._run(
                [
                    "discover",
                    "--repo",
                    str(repo),
                    "--project-id",
                    "demo",
                    "--repository-id",
                    "demo-repo",
                    "--observed-at",
                    FIXED_NOW,
                ]
            )
            self.assertEqual(first.returncode, 0)
            self.assertEqual(first.stdout, second.stdout)
            registry = json.loads(first.stdout)
            _assert_valid_registry(self, registry)
            registry_path = Path(tmp) / "registry.json"
            registry_path.write_text(first.stdout, encoding="utf-8")

            validate = self._run(
                [
                    "validate",
                    "--repo",
                    str(repo),
                    "--registry",
                    str(registry_path),
                    "--observed-at",
                    FIXED_NOW,
                ]
            )
            self.assertEqual(validate.returncode, 0, validate.stderr)
            receipt = json.loads(validate.stdout)
            _assert_valid_receipt(self, receipt)
            self.assertEqual(receipt["status"], "PASS", receipt["violations"])
            self.assertEqual(receipt["registry"]["path"], str(registry_path))

            verify = self._run(
                [
                    "verify",
                    "--repo",
                    str(repo),
                    "--registry",
                    str(registry_path),
                    "--observed-at",
                    FIXED_NOW,
                ]
            )
            self.assertEqual(verify.returncode, 0, verify.stderr)
            verify_receipt = json.loads(verify.stdout)
            _assert_valid_receipt(self, verify_receipt)
            self.assertEqual(verify_receipt["status"], "PASS")
            self.assertEqual(verify_receipt["operation"], "verify")

            additive = self._run(
                [
                    "diff",
                    "--kind",
                    "openapi",
                    "--baseline",
                    str(FIXTURES / "openapi/baseline.json"),
                    "--target",
                    str(FIXTURES / "openapi/target-additive.json"),
                    "--observed-at",
                    FIXED_NOW,
                    "--project-id",
                    "demo",
                    "--repository-id",
                    "demo-repo",
                ]
            )
            self.assertEqual(additive.returncode, 0, additive.stderr)
            additive_receipt = json.loads(additive.stdout)
            _assert_valid_receipt(self, additive_receipt)
            self.assertEqual(additive_receipt["status"], "PASS")
            self.assertRegex(additive_receipt["source_sha"], r"^[0-9a-f]{40}$")
            self.assertRegex(additive_receipt["baseline_sha"], r"^[0-9a-f]{40}$")

            breaking = self._run(
                [
                    "diff",
                    "--kind",
                    "openapi",
                    "--baseline",
                    str(FIXTURES / "openapi/baseline.json"),
                    "--target",
                    str(FIXTURES / "openapi/target-breaking.json"),
                    "--observed-at",
                    FIXED_NOW,
                ]
            )
            self.assertEqual(breaking.returncode, 1)
            breaking_receipt = json.loads(breaking.stdout)
            _assert_valid_receipt(self, breaking_receipt)
            self.assertEqual(breaking_receipt["status"], "FAIL")

            event_breaking = self._run(
                [
                    "diff",
                    "--kind",
                    "event_schema",
                    "--baseline",
                    str(FIXTURES / "events/baseline.json"),
                    "--target",
                    str(FIXTURES / "events/breaking.json"),
                    "--observed-at",
                    FIXED_NOW,
                ]
            )
            self.assertEqual(event_breaking.returncode, 1)
            self.assertEqual(json.loads(event_breaking.stdout)["status"], "FAIL")

            # Breaking change after source edit -> validate/verify exit 1.
            _write_json(repo / "contracts/openapi.json", _sample_openapi(version="2.0.0"))
            # Keep registry clean but break the changed contract structure -> validate fails.
            broken_doc = _sample_openapi()
            broken_doc["paths"] = {"bad": {}}
            _write_json(repo / "contracts/openapi.json", broken_doc)
            failed_validate = self._run(
                [
                    "validate",
                    "--repo",
                    str(repo),
                    "--registry",
                    str(registry_path),
                    "--observed-at",
                    FIXED_NOW,
                ]
            )
            self.assertEqual(failed_validate.returncode, 1)
            self.assertEqual(json.loads(failed_validate.stdout)["status"], "FAIL")

            failed_verify = self._run(
                [
                    "verify",
                    "--repo",
                    str(repo),
                    "--registry",
                    str(registry_path),
                    "--observed-at",
                    FIXED_NOW,
                ]
            )
            self.assertEqual(failed_verify.returncode, 1)

            # Usage/input errors exit 2.
            missing_repo = self._run(["discover", "--repo", str(Path(tmp) / "missing")])
            self.assertEqual(missing_repo.returncode, 2)
            self.assertIn("error:", missing_repo.stderr)
            missing_diff = self._run(
                [
                    "diff",
                    "--kind",
                    "openapi",
                    "--baseline",
                    str(Path(tmp) / "absent.json"),
                    "--target",
                    str(FIXTURES / "openapi/baseline.json"),
                ]
            )
            self.assertEqual(missing_diff.returncode, 2)

    def test_dependency_missing_cli_returns_blocked_exit_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            _make_repo(
                repo,
                {
                    "policies/review.yaml": "owner: standards\nrules:\n  strict: true\n",
                },
            )
            result = self._run(
                [
                    "validate",
                    "--repo",
                    str(repo),
                    "--observed-at",
                    FIXED_NOW,
                ]
            )
            receipt = json.loads(result.stdout)
            _assert_valid_receipt(self, receipt)
            if cr.yaml_available():
                # With PyYAML the policy is valid; status may be PASS.
                self.assertIn(receipt["status"], {"PASS", "FAIL"})
            else:
                self.assertEqual(receipt["status"], "BLOCKED")
                self.assertEqual(result.returncode, 2)
                self.assertIn("DEPENDENCY_MISSING", {v["code"] for v in receipt["violations"]})

    def test_no_secrets_in_discovery_validation_or_diff_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            _make_repo(
                repo,
                {
                    "contracts/openapi.json": json.dumps(
                        _sample_openapi(consumers=["web"]), indent=2
                    )
                    + "\n",
                    "contracts/event.schema.json": json.dumps(
                        {
                            "type": "object",
                            "properties": {"id": {"type": "string"}},
                        }
                    ),
                    ".env": f"TOKEN={SECRET_VALUE}\n",
                    "policies/secret-policy.yaml": f"owner: {SECRET_VALUE}\n",
                    "policies/leaky.yaml": json.dumps({"api_key": SECRET_VALUE}),
                },
            )
            discover = self._run(
                ["discover", "--repo", str(repo), "--observed-at", FIXED_NOW]
            )
            self.assertEqual(discover.returncode, 0, discover.stderr)
            self.assertNotIn(SECRET_VALUE, discover.stdout)
            self.assertNotIn("TOKEN=", discover.stdout)
            registry = json.loads(discover.stdout)
            openapi_record = next(
                r for r in registry["records"] if r["source_path"] == "contracts/openapi.json"
            )
            self.assertEqual(openapi_record["owner"], "platform-team")
            self.assertEqual(openapi_record["owner_status"], "EXPLICIT")
            self.assertGreaterEqual(registry["summary"]["skipped_secret_like"], 2)
            self.assertNotIn("policies/leaky.yaml", {r["source_path"] for r in registry["records"]})
            self.assertNotIn("policies/secret-policy.yaml", {r["source_path"] for r in registry["records"]})

            receipt = cr.validate_repository(
                repo,
                project_id="demo",
                repository_id="demo-repo",
                observed_at=FIXED_NOW,
            )
            _assert_valid_receipt(self, receipt)
            self.assertNotIn(SECRET_VALUE, json.dumps(receipt, sort_keys=True))

    def test_tool_uses_stdlib_only_and_no_network_modules(self) -> None:
        source = (ROOT / "tools" / "canon_registry.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        allowed = set(sys.stdlib_module_names) | {"__future__", "yaml"}
        self.assertTrue(imported <= allowed, f"unexpected imports: {sorted(imported - allowed)}")
        self.assertFalse(imported & {"socket", "urllib", "http", "requests", "httpx", "aiohttp"})
        # Optional PyYAML import stays lazy inside the helper.
        yaml_top_level = [
            node
            for node in tree.body
            if isinstance(node, (ast.Import, ast.ImportFrom))
            and any(
                (alias.name.split(".")[0] == "yaml")
                for alias in (node.names if isinstance(node, ast.Import) else [])
            )
        ]
        self.assertEqual(yaml_top_level, [])


if __name__ == "__main__":
    unittest.main()
