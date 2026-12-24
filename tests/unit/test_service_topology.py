"""Tests for read-only service connectivity contract, collector and executable link checks (V7-A01)."""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools import service_topology as st

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "contracts" / "service-connectivity.schema.json"
FIXTURE_REPO = REPO_ROOT / "tests" / "fixtures" / "service_connectivity" / "repo"
OBSERVED_AT = "2026-12-24T15:00:00Z"


def _resolve_ref(root: dict, ref: str) -> dict:
    assert ref.startswith("#/")
    node: object = root
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        assert isinstance(node, dict), part
        node = node[part]
    assert isinstance(node, dict)
    return node


def _type_ok(instance: object, type_name: str) -> bool:
    if type_name == "object":
        return isinstance(instance, dict)
    if type_name == "array":
        return isinstance(instance, list)
    if type_name == "string":
        return isinstance(instance, str)
    if type_name == "boolean":
        return isinstance(instance, bool)
    if type_name == "integer":
        return isinstance(instance, int) and not isinstance(instance, bool)
    if type_name == "number":
        return isinstance(instance, (int, float)) and not isinstance(instance, bool)
    if type_name == "null":
        return instance is None
    raise AssertionError(type_name)


def _validate_schema(instance: object, schema: dict, root: dict, path: str = "$") -> list[str]:
    """Minimal JSON Schema validator for the keywords used by service-connectivity.schema.json."""
    errors: list[str] = []
    if not isinstance(schema, dict):
        return errors
    if "$ref" in schema:
        return _validate_schema(instance, _resolve_ref(root, schema["$ref"]), root, path)
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(instance, t) for t in types):
            errors.append(f"{path}: expected type {types}, got {type(instance).__name__}")
            return errors
    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: const mismatch {instance!r} != {schema['const']!r}")
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: {instance!r} not in enum {schema['enum']!r}")
    if isinstance(instance, str):
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append(f"{path}: {instance[:80]!r} does not match pattern {schema['pattern']}")
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: shorter than minLength")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append(f"{path}: longer than maxLength")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: above maximum {schema['maximum']}")
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{path}: fewer than minItems {schema['minItems']}")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errors.append(f"{path}: more than maxItems {schema['maxItems']}")
        if schema.get("uniqueItems") is True:
            serialised = [json.dumps(item, sort_keys=True) for item in instance]
            if len(serialised) != len(set(serialised)):
                errors.append(f"{path}: items not unique")
        if "items" in schema:
            for index, item in enumerate(instance):
                errors.extend(_validate_schema(item, schema["items"], root, f"{path}[{index}]"))
    if isinstance(instance, dict):
        for req in schema.get("required", []):
            if req not in instance:
                errors.append(f"{path}: missing required key {req}")
        props = schema.get("properties", {})
        for key, value in instance.items():
            if key in props:
                errors.extend(_validate_schema(value, props[key], root, f"{path}.{key}"))
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected property {key}")
    return errors


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.update(
        {
            "GIT_AUTHOR_NAME": "Fixture",
            "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
            "GIT_COMMITTER_NAME": "Fixture",
            "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
            "GIT_AUTHOR_DATE": "2026-12-24T01:02:03Z",
            "GIT_COMMITTER_DATE": "2026-12-24T01:02:03Z",
            "GIT_OPTIONAL_LOCKS": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env=env, timeout=30)


def _links_by_key(doc: dict) -> dict[tuple[str, str], dict]:
    return {(link["service_id"], link["dependency_service_id"]): link for link in st.iter_links(doc)}


def _services_by_id(doc: dict) -> dict[str, dict]:
    return {service["id"]: service for service in doc["services"]}


class ServiceTopologyTests(unittest.TestCase):
    maxDiff = None

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_fixture_repo(self) -> tuple[Path, str]:
        repo = self.tmp / "fixture-repo"
        shutil.copytree(FIXTURE_REPO, repo)
        init = _git(repo, "init", "-q")
        self.assertEqual(init.returncode, 0, init.stderr)
        _git(repo, "config", "user.email", "fixture@example.invalid")
        _git(repo, "config", "user.name", "Fixture")
        add = _git(repo, "add", ".")
        self.assertEqual(add.returncode, 0, add.stderr)
        commit = _git(repo, "commit", "-q", "-m", "fixture: service connectivity repo")
        self.assertEqual(commit.returncode, 0, commit.stderr)
        head = _git(repo, "rev-parse", "HEAD").stdout.strip()
        self.assertRegex(head, r"^[0-9a-f]{40}$")
        return repo, head

    def _collect(self, repo: Path, **kwargs) -> dict:
        return st.collect_service_connectivity(repo, observed_at=OBSERVED_AT, **kwargs)

    # ------------------------------------------------------------------
    # schema & positive fixture
    # ------------------------------------------------------------------

    def test_schema_contract_and_collect_fixture_deterministic(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(schema["properties"]["schema"]["const"], "alphadev.service-connectivity/1")
        for key in (
            "service_record",
            "dependency_record",
            "runtime_record",
            "performance_record",
            "qualification_record",
            "source_row",
            "summary",
        ):
            self.assertIn(key, schema["$defs"])

        repo, head = self._make_fixture_repo()
        doc1 = self._collect(repo)
        doc2 = self._collect(repo)
        bytes1 = json.dumps(doc1, sort_keys=True, indent=2, ensure_ascii=False).encode("utf-8")
        bytes2 = json.dumps(doc2, sort_keys=True, indent=2, ensure_ascii=False).encode("utf-8")
        self.assertEqual(bytes1, bytes2, "collection must be deterministic for unchanged inputs")
        self.assertEqual(_validate_schema(doc1, schema, schema), [])
        self.assertEqual(st.validate_service_connectivity(doc1), [])
        self.assertEqual(doc1["validation"]["status"], "PASS")

        self.assertEqual(doc1["candidate_sha"], head)
        self.assertEqual(doc1["observed_at"], OBSERVED_AT)
        self.assertEqual(doc1["repository"]["ref"], "fixture-repo")
        self.assertEqual(doc1["repository"]["dirty"], False)
        self.assertEqual(len(doc1["services"]), len(st.SERVICE_CATALOG))
        self.assertEqual(doc1["summary"]["services_total"], len(st.SERVICE_CATALOG))
        self.assertEqual(doc1["summary"]["links_total"], len(st.iter_links(doc1)))

        for service in doc1["services"]:
            for field in (
                "id",
                "component",
                "required",
                "repository_ref",
                "git_sha",
                "artifact_digest",
                "contracts",
                "dependencies",
                "runtime",
                "performance",
                "qualification",
                "evidence_refs",
                "source_refs",
            ):
                self.assertIn(field, service, service.get("id"))
            self.assertEqual(set(service["performance"]), {"latency_p50_ms", "latency_p95_ms", "error_rate", "recovery_time_ms", "measurement_status", "reason"})
            for key in ("latency_p50_ms", "latency_p95_ms", "error_rate", "recovery_time_ms"):
                self.assertIsNone(service["performance"][key], f"{service['id']} performance must stay null without real measurement")
            self.assertEqual(service["qualification"]["end_to_end"] in ("NOT_RUN", "BLOCKED"), True, service["id"])

        # No absolute path or secret values leak into the generated receipt.
        text = bytes1.decode("utf-8")
        self.assertNotIn(str(self.tmp), text)
        self.assertNotIn("/private/var/", text)
        self.assertNotIn("/Users/", text)
        for pattern in (r"sk_(?:live|test)_[A-Za-z0-9]{8,}", r"BEGIN [A-Z ]*PRIVATE KEY", r"ghp_[A-Za-z0-9]{20,}"):
            self.assertIsNone(re.search(pattern, text), pattern)

        # Fixture evidence source rows trace to registry/contracts/release/evidence.
        source_refs = {row["ref"] for row in doc1["sources"]}
        self.assertIn("docs/operations/RUNTIME_REGISTRY.md", source_refs)
        self.assertIn("contracts/*.schema.json", source_refs)
        self.assertIn("release/release-bom.candidate.json", source_refs)
        self.assertIn("release/integration-receipt.json", source_refs)
        self.assertIn("EVIDENCE_INDEX:EV-V6-A04-RUNTIME:runtime-status-receipt.json", source_refs)
        self.assertIn("EVIDENCE_INDEX:EV-V6-A07-SQL-LIVE:evidence-summary.json", source_refs)
        self.assertIn("EVIDENCE_INDEX:EV-V6-A12-FINAL-QA:final-qualification-receipt.json", source_refs)

    def test_required_services_links_and_executable_verification_refs(self) -> None:
        repo, _head = self._make_fixture_repo()
        doc = self._collect(repo)
        services = _services_by_id(doc)
        expected_services = {
            "agent-factory",
            "temporal",
            "railway",
            "harness2",
            "x-plan",
            "postgresql",
            "git",
            "gitlab",
            "github",
            "alpha-wiki",
            "document-worker",
            "console",
            "analytics",
            "ci",
            "opencode",
            "codex",
            "contracts",
            "governance",
            "platform",
            "multi-repo",
        }
        self.assertTrue(expected_services.issubset(services))
        self.assertEqual(len(services), len(doc["services"]), "service ids must be unique")
        self.assertEqual([s["id"] for s in doc["services"]], [s["id"] for s in st.SERVICE_CATALOG])

        links = st.iter_links(doc)
        keys = [(link["service_id"], link["dependency_service_id"]) for link in links]
        self.assertEqual(len(keys), len(set(keys)), "dependency links must not duplicate")
        for link in links:
            self.assertIn(link["dependency_service_id"], services)
            self.assertNotEqual(link["service_id"], link["dependency_service_id"])
            self.assertTrue(link["evidence_ref"])
            self.assertTrue(link["reason"])
            verification = link["verification"]
            self.assertEqual(verification["status"], link["connectivity"])
            self.assertEqual(verification["kind"], "local_test")
            self.assertIn("tests.unit.test_service_topology.ServiceTopologyTests.", verification["ref"])
            method = verification["ref"].split(".ServiceTopologyTests.", 1)[1].split(" ", 1)[0]
            self.assertTrue(hasattr(ServiceTopologyTests, method), f"missing executable test method {method}")
            self.assertTrue(verification["reason"])
            if link["connectivity"] in ("BLOCKED", "NOT_RUN", "FAIL"):
                self.assertIsInstance(link.get("owner"), str)
                self.assertTrue(link["owner"])
            if link["required"] is True:
                self.assertTrue(verification["ref"] or verification["reason"])

        # Every required catalog edge exists exactly once and has a local test/check ref.
        required_pairs = {
            (service["id"], target)
            for service in st.SERVICE_CATALOG
            for target, required, _kind in service["dependencies"]
            if required
        }
        present_pairs = {(link["service_id"], link["dependency_service_id"]) for link in links if link["required"]}
        self.assertEqual(present_pairs, required_pairs)
        # No missing/extra catalog edges.
        all_pairs = {
            (service["id"], target)
            for service in st.SERVICE_CATALOG
            for target, _required, _kind in service["dependencies"]
        }
        self.assertEqual(set(keys), all_pairs)

        for service in doc["services"]:
            self.assertTrue(service["source_refs"], service["id"])
            self.assertTrue(service["evidence_refs"], service["id"])
            self.assertIsInstance(service["runtime"]["readiness"], str)
            for key in ("static", "local_integration", "live_integration", "end_to_end"):
                self.assertIn(service["qualification"][key], ("PASS", "PARTIAL", "FAIL", "NOT_RUN", "BLOCKED", "UNKNOWN"))

    def test_runtime_links_stay_blocked_and_reasons_present(self) -> None:
        repo, _head = self._make_fixture_repo()
        doc = self._collect(repo)
        services = _services_by_id(doc)
        links = _links_by_key(doc)

        self.assertEqual(services["temporal"]["runtime"]["readiness"], "DEGRADED")
        self.assertIn("ZERO_POLLERS", services["temporal"]["runtime"]["health"])
        self.assertEqual(services["railway"]["runtime"]["readiness"], "BLOCKED")
        self.assertIn("CRASHED", services["railway"]["runtime"]["health"])
        self.assertEqual(services["agent-factory"]["runtime"]["readiness"], "BLOCKED")
        self.assertEqual(services["agent-factory"]["qualification"]["live_integration"], "BLOCKED")
        self.assertEqual(services["agent-factory"]["qualification"]["end_to_end"], "BLOCKED")
        self.assertEqual(services["agent-factory"]["qualification"]["local_integration"], "PARTIAL")
        self.assertEqual(services["temporal"]["qualification"]["end_to_end"], "BLOCKED")
        self.assertEqual(services["railway"]["qualification"]["end_to_end"], "BLOCKED")

        temporal = links[("agent-factory", "temporal")]
        self.assertEqual(temporal["connectivity"], "BLOCKED")
        self.assertEqual(temporal["owner"], "Owner/DevOps")
        self.assertIn("0 pollers", temporal["reason"])
        self.assertIn("EX-02", temporal["reason"])
        self.assertIn(temporal["evidence_ref"], temporal["evidence_refs"])
        railway = links[("agent-factory", "railway")]
        self.assertEqual(railway["connectivity"], "BLOCKED")
        self.assertIn("CRASHED", railway["reason"])
        opencode = links[("agent-factory", "opencode")]
        self.assertEqual(opencode["connectivity"], "PARTIAL")
        self.assertIn("no provider", opencode["reason"].lower())
        self.assertEqual(links[("agent-factory", "codex")]["required"], False)
        self.assertEqual(links[("agent-factory", "codex")]["connectivity"], "PARTIAL")

        for sid in ("agent-factory", "temporal", "railway", "harness2"):
            self.assertEqual(services[sid]["provenance"]["candidate_match"], False, sid)
            self.assertEqual(services[sid]["provenance"]["freshness"], "STALE", sid)
        # No runtime/E2E PASS is fabricated anywhere.
        for service in doc["services"]:
            self.assertNotEqual(service["qualification"]["end_to_end"], "PASS")

    def test_release_links_trace_to_bom_and_integration(self) -> None:
        repo, _head = self._make_fixture_repo()
        doc = self._collect(repo)
        services = _services_by_id(doc)
        links = _links_by_key(doc)

        for pair in (
            ("governance", "contracts"),
            ("agent-factory", "contracts"),
            ("console", "contracts"),
            ("console", "analytics"),
            ("analytics", "contracts"),
            ("platform", "contracts"),
            ("platform", "agent-factory"),
            ("platform", "analytics"),
            ("platform", "console"),
            ("platform", "governance"),
        ):
            link = links[pair]
            self.assertEqual(link["connectivity"], "PASS", pair)
            self.assertEqual(link["evidence_ref"], "release/integration-receipt.json#checks.dependency_graph")
            self.assertIn("Release candidate BOM pins build dependency", link["reason"])
            self.assertIn("not runtime", link["reason"].lower())
            self.assertEqual(link["verification"]["kind"], "local_test")
            self.assertTrue(link["verification"]["ref"])

        self.assertEqual(services["contracts"]["repository_ref"], "alphadev-contracts")
        self.assertEqual(services["contracts"]["git_sha"], "a" * 40)
        self.assertEqual(services["contracts"]["artifact_digest"], "sha256:" + "a" * 64)
        self.assertIn("alphadev.service-connectivity/1", services["contracts"]["contracts"]["provided"])
        self.assertIn("alphadev.console-view-model/1", services["contracts"]["contracts"]["provided"])
        self.assertIn("contracts/*.schema.json", services["contracts"]["evidence_refs"])
        self.assertIn("contracts/*.schema.json", services["contracts"]["source_refs"])

        self.assertIn("alphadev.console-view-model/1", services["console"]["contracts"]["provided"])
        self.assertIn("alphadev.service-connectivity/1", services["console"]["contracts"]["consumed"])
        self.assertEqual(services["console"]["repository_ref"], "fixture-repo")
        self.assertEqual(services["console"]["git_sha"], "5" * 40)
        self.assertEqual(services["console"]["provenance"]["candidate_match"], False)
        self.assertEqual(services["console"]["provenance"]["freshness"], "STALE")
        self.assertEqual(services["governance"]["git_sha"], "b" * 40)
        self.assertEqual(services["governance"]["provenance"]["freshness"], "CURRENT")
        self.assertEqual(services["governance"]["provenance"]["candidate_match"], None)
        for rel in (
            "release/candidate-manifest.json#components.governance",
            "release/release-bom.candidate.json#components.governance",
            "release/integration-receipt.json#components.governance",
        ):
            self.assertIn(rel, services["governance"]["source_refs"])
        self.assertEqual(services["platform"]["release_component"], "platform")
        self.assertEqual(services["platform"]["qualification"]["local_integration"], "PARTIAL")
        self.assertEqual(services["governance"]["qualification"]["local_integration"], "PASS")
        self.assertEqual(services["contracts"]["qualification"]["local_integration"], "PASS")

    def test_data_store_links_trace_to_sql_evidence_and_blocker(self) -> None:
        repo, _head = self._make_fixture_repo()
        doc = self._collect(repo)
        services = _services_by_id(doc)
        links = _links_by_key(doc)

        pg = services["postgresql"]
        self.assertEqual(pg["runtime"]["readiness"], "BLOCKED")
        self.assertIn("LIVE_CATALOG_BLOCKED", pg["runtime"]["health"])
        self.assertEqual(pg["qualification"]["static"], "PASS")
        self.assertEqual(pg["qualification"]["local_integration"], "PARTIAL")
        self.assertEqual(pg["qualification"]["live_integration"], "BLOCKED")
        self.assertEqual(pg["qualification"]["end_to_end"], "BLOCKED")
        self.assertEqual(pg["provenance"]["candidate_match"], False)
        self.assertEqual(pg["provenance"]["freshness"], "STALE")
        self.assertIn("EVIDENCE_INDEX:EV-V6-A07-SQL-LIVE:evidence-summary.json", pg["evidence_refs"])
        self.assertIn("EVIDENCE_INDEX:EV-V6-A07-SQL-LIVE:x2b-live-catalog-blocker.json", pg["evidence_refs"])
        self.assertIn("database/alphadev/ownership.json", pg["evidence_refs"])

        for pair in (("governance", "postgresql"), ("platform", "postgresql")):
            link = links[pair]
            self.assertEqual(link["connectivity"], "BLOCKED", pair)
            self.assertEqual(link["owner"], "Owner/Data")
            self.assertIn("OWNER_DSN_AUTHORIZATION_REQUIRED", link["reason"])
            self.assertEqual(link["evidence_ref"], "EVIDENCE_INDEX:EV-V6-A07-SQL-LIVE:x2b-live-catalog-blocker.json")
            self.assertEqual(link["verification"]["status"], "BLOCKED")
            self.assertEqual(link["verification"]["kind"], "local_test")

    def test_control_plane_links_trace_to_live_readonly_evidence(self) -> None:
        repo, _head = self._make_fixture_repo()
        doc = self._collect(repo)
        services = _services_by_id(doc)
        links = _links_by_key(doc)

        xplan = services["x-plan"]
        self.assertEqual(xplan["runtime"]["readiness"], "DEGRADED")
        self.assertIn("READ_ONLY_AUTH_VERIFIED", xplan["runtime"]["health"])
        self.assertEqual(xplan["qualification"]["live_integration"], "PARTIAL")
        self.assertEqual(xplan["qualification"]["end_to_end"], "BLOCKED")
        self.assertIn("EVIDENCE_INDEX:EV-V6-A09-XPLAN-OPERATIONAL:xplan-live-auth-readonly.json", xplan["evidence_refs"])
        self.assertIn("EVIDENCE_INDEX:EV-V6-A09-XPLAN-OPERATIONAL:xplan-reconciliation-live-X2B-69.json", xplan["evidence_refs"])
        self.assertEqual(links[("x-plan", "gitlab")]["connectivity"], "PARTIAL")
        self.assertEqual(
            links[("x-plan", "gitlab")]["evidence_ref"],
            "EVIDENCE_INDEX:EV-V6-A09-XPLAN-OPERATIONAL:gitlab-live-readonly.json",
        )
        self.assertEqual(links[("platform", "x-plan")]["connectivity"], "PARTIAL")
        self.assertEqual(links[("platform", "x-plan")]["owner"], "Owner/Operations")
        self.assertEqual(services["gitlab"]["runtime"]["readiness"], "DEGRADED")
        self.assertEqual(services["gitlab"]["qualification"]["live_integration"], "PARTIAL")
        self.assertEqual(services["github"]["runtime"]["readiness"], "UNKNOWN")
        self.assertEqual(services["github"]["qualification"]["live_integration"], "NOT_RUN")
        self.assertEqual(links[("ci", "github")]["connectivity"], "NOT_RUN")
        self.assertEqual(links[("ci", "github")]["owner"], "Owner/Operations")

    def test_verification_links_trace_to_harness2_evidence(self) -> None:
        repo, _head = self._make_fixture_repo()
        doc = self._collect(repo)
        services = _services_by_id(doc)
        links = _links_by_key(doc)

        harness = services["harness2"]
        self.assertEqual(harness["qualification"]["static"], "PASS")
        self.assertEqual(harness["qualification"]["local_integration"], "PASS")
        self.assertEqual(harness["qualification"]["live_integration"], "BLOCKED")
        self.assertEqual(harness["qualification"]["end_to_end"], "BLOCKED")
        self.assertIn("LIVE_AUTH_BLOCKED", harness["runtime"]["health"])
        hlink = links[("platform", "harness2")]
        self.assertEqual(hlink["connectivity"], "BLOCKED")
        self.assertEqual(hlink["owner"], "Owner/DevOps")
        self.assertIn("SSH_TRANSPORT_UNAVAILABLE", hlink["reason"])
        self.assertEqual(
            hlink["evidence_ref"],
            "EVIDENCE_INDEX:EV-V6-A04-RUNTIME:runtime-status-receipt.json#checks.harness2_auth_status",
        )
        self.assertEqual(
            hlink["verification"]["ref"],
            "python3 -m unittest tests.unit.test_service_topology.ServiceTopologyTests.test_verification_links_trace_to_harness2_evidence -q",
        )

    def test_local_git_links_use_readonly_probe(self) -> None:
        repo, head = self._make_fixture_repo()
        doc = self._collect(repo)
        services = _services_by_id(doc)
        links = _links_by_key(doc)
        git = services["git"]
        self.assertEqual(git["runtime"]["readiness"], "READY")
        self.assertEqual(git["runtime"]["health"], "LOCAL_READONLY_PROBE_OK")
        self.assertEqual(git["qualification"]["static"], "PASS")
        self.assertEqual(git["qualification"]["local_integration"], "PASS")
        self.assertEqual(git["qualification"]["live_integration"], "NOT_RUN")
        self.assertEqual(git["provenance"]["candidate_match"], True)
        self.assertEqual(git["provenance"]["freshness"], "CURRENT")
        git_links = [link for link in links.values() if link["dependency_service_id"] == "git"]
        self.assertGreaterEqual(len(git_links), 8)
        for link in git_links:
            self.assertEqual(link["connectivity"], "PASS")
            self.assertEqual(link["evidence_ref"], "local-probe:git.readonly")
            self.assertIn("no remote fetch/push", link["reason"])
            self.assertEqual(link["verification"]["kind"], "local_test")
            self.assertIn("test_local_git_links_use_readonly_probe", link["verification"]["ref"])
        self.assertEqual(git["source_refs"].count("local-probe:git.readonly"), 1)

    def test_missing_evidence_stays_unknown_or_not_run_not_pass(self) -> None:
        repo, _head = self._make_fixture_repo()
        shutil.rmtree(repo / "evidence")
        (repo / "docs" / "operations" / "EVIDENCE_INDEX.json").unlink()
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "fixture: remove evidence")
        doc = self._collect(repo)
        self.assertEqual(st.validate_service_connectivity(doc), [])
        services = _services_by_id(doc)
        links = _links_by_key(doc)

        self.assertEqual(services["temporal"]["runtime"]["readiness"], "UNKNOWN")
        self.assertEqual(services["railway"]["runtime"]["readiness"], "UNKNOWN")
        self.assertEqual(services["harness2"]["runtime"]["readiness"], "UNKNOWN")
        self.assertEqual(services["agent-factory"]["runtime"]["readiness"], "UNKNOWN")
        self.assertEqual(services["harness2"]["qualification"]["live_integration"], "UNKNOWN")
        self.assertEqual(services["postgresql"]["runtime"]["readiness"], "UNKNOWN")
        self.assertEqual(services["postgresql"]["qualification"]["live_integration"], "UNKNOWN")
        self.assertEqual(services["x-plan"]["runtime"]["readiness"], "UNKNOWN")
        self.assertEqual(services["x-plan"]["qualification"]["live_integration"], "UNKNOWN")
        self.assertEqual(services["gitlab"]["runtime"]["readiness"], "UNKNOWN")
        for pair in (
            ("agent-factory", "temporal"),
            ("agent-factory", "railway"),
            ("agent-factory", "opencode"),
            ("platform", "harness2"),
            ("platform", "x-plan"),
            ("governance", "postgresql"),
            ("platform", "postgresql"),
            ("x-plan", "gitlab"),
        ):
            link = links[pair]
            self.assertNotEqual(link["connectivity"], "PASS", pair)
            self.assertIn(link["connectivity"], ("UNKNOWN", "NOT_RUN"), pair)
            self.assertTrue(link["reason"])
        self.assertTrue(any(row["status"] == "MISSING" or row["status"] == "UNKNOWN" for row in doc["sources"]))
        self.assertEqual(doc["validation"]["status"], "PASS")

        # Also remove release evidence: no release-pinned service/release link becomes PASS.
        shutil.rmtree(repo / "release")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "fixture: remove release evidence")
        no_release = self._collect(repo)
        self.assertEqual(st.validate_service_connectivity(no_release), [])
        nr_services = _services_by_id(no_release)
        nr_links = _links_by_key(no_release)
        self.assertEqual(nr_services["contracts"]["git_sha"], "UNKNOWN")
        self.assertIsNone(nr_services["contracts"]["artifact_digest"])
        self.assertEqual(nr_services["console"]["repository_ref"], None)
        self.assertNotEqual(nr_links[("governance", "contracts")]["connectivity"], "PASS")
        self.assertNotEqual(nr_links[("console", "analytics")]["connectivity"], "PASS")
        self.assertNotEqual(nr_links[("platform", "console")]["connectivity"], "PASS")
        self.assertEqual(nr_services["platform"]["runtime"]["health"], "PLATFORM_SOURCE_PRESENT_EVIDENCE_MISSING")

    def test_negative_fixtures_reject_missing_dependency_bad_qualification_duplicate_service(self) -> None:
        repo, _head = self._make_fixture_repo()
        doc = self._collect(repo)
        self.assertEqual(st.validate_service_connectivity(doc), [])

        # 1. Missing required dependency link.
        missing_dep = copy.deepcopy(doc)
        console = _services_by_id(missing_dep)["console"]
        console["dependencies"] = [d for d in console["dependencies"] if d["service_id"] != "contracts"]
        missing_dep["summary"] = st._validate_generated_summary(missing_dep["services"])
        errors = st.validate_service_connectivity(missing_dep)
        self.assertTrue(any("missing required dependency link console->contracts" in e for e in errors), errors)

        # 2. Missing required service / dangling dependency target.
        missing_service = copy.deepcopy(doc)
        missing_service["services"] = [s for s in missing_service["services"] if s["id"] != "git"]
        missing_service["summary"] = st._validate_generated_summary(missing_service["services"])
        errors = st.validate_service_connectivity(missing_service)
        self.assertTrue(any("required catalog service missing: git" in e for e in errors), errors)
        self.assertTrue(any("dependency target missing from services: git" in e for e in errors), errors)

        # 3. Duplicate service id.
        dup_service = copy.deepcopy(doc)
        dup_service["services"].append(copy.deepcopy(_services_by_id(doc)["console"]))
        dup_service["summary"] = st._validate_generated_summary(dup_service["services"])
        errors = st.validate_service_connectivity(dup_service)
        self.assertTrue(any("duplicate service id: console" in e for e in errors), errors)

        # 4. Duplicate dependency link inside a service.
        dup_link = copy.deepcopy(doc)
        console = _services_by_id(dup_link)["console"]
        console["dependencies"].append(copy.deepcopy(console["dependencies"][0]))
        dup_link["summary"] = st._validate_generated_summary(dup_link["services"])
        errors = st.validate_service_connectivity(dup_link)
        self.assertTrue(any("duplicate dependency link" in e for e in errors), errors)

        # 5. Bad qualification / runtime readiness / connectivity / performance / verification mismatch.
        bad_qual = copy.deepcopy(doc)
        _services_by_id(bad_qual)["temporal"]["qualification"]["static"] = "MAYBE"
        self.assertTrue(any("qualification.static invalid" in e for e in st.validate_service_connectivity(bad_qual)))

        bad_ready = copy.deepcopy(doc)
        _services_by_id(bad_ready)["railway"]["runtime"]["readiness"] = "HEALTHY"
        self.assertTrue(any("runtime.readiness invalid" in e for e in st.validate_service_connectivity(bad_ready)))

        bad_conn = copy.deepcopy(doc)
        bad_conn_link = next(
            dep
            for service in bad_conn["services"]
            if service["id"] == "agent-factory"
            for dep in service["dependencies"]
            if dep["service_id"] == "temporal"
        )
        bad_conn_link["connectivity"] = "STALE"
        self.assertTrue(any("connectivity invalid" in e for e in st.validate_service_connectivity(bad_conn)))

        bad_perf = copy.deepcopy(doc)
        _services_by_id(bad_perf)["console"]["performance"]["error_rate"] = 1.5
        self.assertTrue(any("error_rate" in e for e in st.validate_service_connectivity(bad_perf)))

        bad_verify = copy.deepcopy(doc)
        bad_verify_link = next(
            dep
            for service in bad_verify["services"]
            if service["id"] == "governance"
            for dep in service["dependencies"]
            if dep["service_id"] == "contracts"
        )
        bad_verify_link["verification"]["status"] = "BLOCKED"
        self.assertTrue(any("verification.status must match connectivity" in e for e in st.validate_service_connectivity(bad_verify)))

        # 6. Schema also rejects invalid enum/structure.
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertTrue(_validate_schema(bad_qual, schema, schema))
        self.assertTrue(_validate_schema(bad_conn, schema, schema))

    def test_cli_collect_validate_list_services_and_read_only_guardrails(self) -> None:
        repo, head = self._make_fixture_repo()
        before = _git(repo, "status", "--porcelain").stdout
        out = self.tmp / "service-connectivity.json"
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.service_topology",
                "collect",
                "--repo-root",
                str(repo),
                "--observed-at",
                OBSERVED_AT,
                "--output",
                str(out),
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(out.is_file())
        doc = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(doc["candidate_sha"], head)
        self.assertEqual(doc["validation"]["status"], "PASS")
        self.assertEqual(_git(repo, "status", "--porcelain").stdout, before, "collect must not write the repository")
        self.assertEqual(_git(repo, "rev-parse", "HEAD").stdout.strip(), head)

        # stdout mode writes nothing and equals deterministic file output.
        stdout_run = subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.service_topology",
                "collect",
                "--repo-root",
                str(repo),
                "--observed-at",
                OBSERVED_AT,
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(stdout_run.returncode, 0, stdout_run.stderr)
        self.assertEqual(stdout_run.stdout, out.read_text(encoding="utf-8"))

        validate_ok = subprocess.run(
            [sys.executable, "-m", "tools.service_topology", "validate", "--input", str(out)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(validate_ok.returncode, 0, validate_ok.stderr)
        summary = json.loads(validate_ok.stdout)
        self.assertEqual(summary["valid"], True)
        self.assertEqual(summary["errors"], [])

        bad_path = self.tmp / "bad-service-connectivity.json"
        bad_doc = copy.deepcopy(doc)
        bad_doc["services"][0]["qualification"]["static"] = "BROKEN"
        _write_json(bad_path, bad_doc)
        validate_bad = subprocess.run(
            [sys.executable, "-m", "tools.service_topology", "validate", "--input", str(bad_path)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(validate_bad.returncode, 1)
        self.assertEqual(json.loads(validate_bad.stdout)["valid"], False)

        listing = subprocess.run(
            [sys.executable, "-m", "tools.service_topology", "list-services", "--repo-root", str(repo)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(listing.returncode, 0, listing.stderr)
        listed = json.loads(listing.stdout)
        self.assertEqual(len(listed["services"]), len(st.SERVICE_CATALOG))
        self.assertTrue(all(item["registry_row_present"] is True for item in listed["services"] if item["registry_rows"]))

        bad_usage = subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.service_topology",
                "collect",
                "--repo-root",
                str(repo),
                "--observed-at",
                "not-a-timestamp",
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(bad_usage.returncode, 2)
        self.assertIn("observed_at", bad_usage.stderr)

    def test_real_repository_collection_trace_and_no_absolute_paths(self) -> None:
        doc = st.collect_service_connectivity(REPO_ROOT, observed_at=OBSERVED_AT, use_evidence_index=False)
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(_validate_schema(doc, schema, schema), [])
        self.assertEqual(st.validate_service_connectivity(doc), [])
        self.assertEqual(doc["validation"]["status"], "PASS")
        head = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=15
        ).stdout.strip()
        self.assertEqual(doc["candidate_sha"], head)
        services = _services_by_id(doc)
        self.assertIn("alphadev.service-connectivity/1", services["contracts"]["contracts"]["provided"])
        self.assertIn("alphadev.console-view-model/1", services["contracts"]["contracts"]["provided"])
        self.assertIn("alphadev.service-connectivity/1", services["console"]["contracts"]["consumed"])
        self.assertIn("contracts/*.schema.json", services["contracts"]["source_refs"])
        self.assertIn("docs/operations/RUNTIME_REGISTRY.md#services-and-endpoints", services["agent-factory"]["evidence_refs"])
        registry_source = next(row for row in doc["sources"] if row["ref"] == "docs/operations/RUNTIME_REGISTRY.md")
        self.assertEqual(registry_source["status"], "PRESENT")
        release_source = next(row for row in doc["sources"] if row["ref"] == "release/integration-receipt.json")
        self.assertEqual(release_source["status"], "PRESENT")
        text = json.dumps(doc, sort_keys=True)
        self.assertNotIn("/Users/", text)
        self.assertNotIn("/private/", text)
        self.assertNotIn(str(REPO_ROOT), text)
        # With evidence disabled, external links never get fabricated PASS.
        links = _links_by_key(doc)
        for target in ("temporal", "railway", "harness2", "postgresql", "x-plan", "gitlab", "github", "opencode", "codex"):
            for (source, dep), link in links.items():
                if dep == target:
                    self.assertNotEqual(link["connectivity"], "PASS", f"{source}->{dep} without evidence")


if __name__ == "__main__":
    unittest.main()
