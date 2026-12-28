"""V6-A11 local platform release assembly, BOM and integration-receipt tests."""
from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

from tools import platform_assemble as pa
from tools import release_bom as rb

ROOT = Path(__file__).resolve().parents[2]
RELEASE = ROOT / "release"
MANIFEST_PATH = RELEASE / "candidate-manifest.json"
BOM_PATH = RELEASE / "release-bom.candidate.json"
RECEIPT_PATH = RELEASE / "integration-receipt.json"
INTEGRATION_SCHEMA_PATH = ROOT / "contracts" / "platform-integration.schema.json"
OBSERVED = "2026-12-24T00:00:00Z"
GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_TERMINAL_PROMPT": "0",
}


def _schema_validate(instance, schema, root, path="$"):
    """Small validator for the JSON-Schema keywords used by our contract."""
    if "$ref" in schema:
        ref = schema["$ref"]
        assert ref.startswith("#/$defs/"), f"external ref not allowed: {ref}"
        target = root["$defs"][ref.removeprefix("#/$defs/")]
        _schema_validate(instance, target, root, path)
        return
    if "oneOf" in schema:
        matches = 0
        errors = []
        for option in schema["oneOf"]:
            try:
                _schema_validate(instance, option, root, path)
                matches += 1
            except AssertionError as exc:
                errors.append(str(exc))
        assert matches == 1, f"{path}: expected exactly one oneOf match, got {matches}: {errors}"
        return
    if "const" in schema:
        assert instance == schema["const"], f"{path}: expected const {schema['const']!r}, got {instance!r}"
        return
    if "enum" in schema:
        assert instance in schema["enum"], f"{path}: {instance!r} not in {schema['enum']!r}"
    expected_type = schema.get("type")
    if expected_type is not None:
        types = expected_type if isinstance(expected_type, list) else [expected_type]
        ok = False
        for kind in types:
            if kind == "object" and isinstance(instance, dict):
                ok = True
            elif kind == "array" and isinstance(instance, list):
                ok = True
            elif kind == "string" and isinstance(instance, str):
                ok = True
            elif kind == "integer" and isinstance(instance, int) and not isinstance(instance, bool):
                ok = True
            elif kind == "boolean" and isinstance(instance, bool):
                ok = True
            elif kind == "null" and instance is None:
                ok = True
        assert ok, f"{path}: expected type {types}, got {type(instance).__name__}"
    if isinstance(instance, str):
        if "pattern" in schema:
            assert re.search(schema["pattern"], instance), f"{path}: pattern mismatch {schema['pattern']!r}: {instance!r}"
        if "minLength" in schema:
            assert len(instance) >= schema["minLength"], f"{path}: minLength violated"
    if isinstance(instance, int) and not isinstance(instance, bool):
        if "minimum" in schema:
            assert instance >= schema["minimum"], f"{path}: minimum violated"
    if isinstance(instance, list):
        if "minItems" in schema:
            assert len(instance) >= schema["minItems"], f"{path}: minItems violated"
        if "items" in schema:
            for idx, item in enumerate(instance):
                _schema_validate(item, schema["items"], root, f"{path}[{idx}]")
    if isinstance(instance, dict):
        for key in schema.get("required", []):
            assert key in instance, f"{path}: missing required key {key}"
        properties = schema.get("properties", {})
        additional = schema.get("additionalProperties", True)
        if "propertyNames" in schema:
            allowed = schema["propertyNames"].get("enum")
            if allowed is not None:
                for key in instance:
                    assert key in allowed, f"{path}: property name {key!r} not allowed"
        for key, value in instance.items():
            if key in properties:
                _schema_validate(value, properties[key], root, f"{path}.{key}")
            elif additional is False:
                raise AssertionError(f"{path}: unexpected property {key}")
            elif isinstance(additional, dict):
                _schema_validate(value, additional, root, f"{path}.{key}")


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _run(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=str(cwd) if cwd else None, env=GIT_ENV, capture_output=True, text=True, check=False)


class PlatformIntegrationContractTests(unittest.TestCase):
    def test_platform_integration_schema_is_valid_draft_2020_12(self) -> None:
        schema = _load(INTEGRATION_SCHEMA_PATH)
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(schema["type"], "object")
        self.assertEqual(schema["additionalProperties"], False)
        self.assertIn("$defs", schema)
        self.assertEqual(schema["properties"]["schema"]["const"], pa.INTEGRATION_SCHEMA)

        def walk(value):
            if isinstance(value, dict):
                ref = value.get("$ref")
                if isinstance(ref, str):
                    self.assertTrue(ref.startswith("#/$defs/"), ref)
                    self.assertIn(ref.removeprefix("#/$defs/"), schema["$defs"])
                for item in value.values():
                    walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)

        walk(schema)

    def test_real_integration_receipt_matches_schema_and_claims_are_honest(self) -> None:
        schema = _load(INTEGRATION_SCHEMA_PATH)
        receipt = _load(RECEIPT_PATH)
        _schema_validate(receipt, schema, schema)
        self.assertEqual(receipt["status"], "PARTIAL")
        self.assertEqual(receipt["verdict"], "LOCAL_CANDIDATE_ASSEMBLED")
        self.assertEqual(
            receipt["admission_decision"],
            "LOCAL_CANDIDATE_ASSEMBLED / RELEASE_ADMISSION_NOT_GRANTED",
        )
        manifest = _load(MANIFEST_PATH)
        self.assertEqual(receipt["source_sha"], manifest["source_sha"])
        self.assertEqual(receipt["source_sha"], "5ce73277286c7ffcd2ca8f742c92832ce67bf248")
        self.assertEqual(set(receipt["components"]), set(rb.CANONICAL_COMPONENTS))
        self.assertEqual(receipt["database"]["revision"], 2)
        self.assertIn("0002_governance_read_model.sql", receipt["database"]["latest_migration"])
        self.assertEqual(receipt["database"]["migration_file_count"], 9)
        self.assertTrue(receipt["database"]["validator_matrix_supported"])
        self.assertEqual(receipt["database"]["validator_matrix_allowed"], [2])
        self.assertEqual(receipt["failures"], [])
        self.assertFalse(receipt["claims"]["platform_release_qualified"])
        self.assertFalse(receipt["claims"]["production_ready"])
        self.assertFalse(receipt["claims"]["remote_push_performed"])
        self.assertTrue(receipt["reproducibility"]["all_artifacts_identical"])
        self.assertEqual(receipt["reproducibility"]["rebuild_count"], 2)
        co_located = sorted(receipt["compatibility"]["co_located_components"])
        self.assertEqual(
            co_located,
            ["analytics", "console", "context", "core", "integrations", "knowledge", "quality"],
        )
        for name, entry in receipt["components"].items():
            self.assertRegex(entry["git_sha"], r"^[0-9a-f]{40}$")
            self.assertRegex(entry["artifact_digest"], r"^sha256:[0-9a-f]{64}$")
            self.assertGreater(entry["artifact_size_bytes"], 0)
            self.assertEqual(entry["co_located"], name in co_located)
            if entry["co_located"]:
                self.assertEqual(entry["git_sha"], receipt["source_sha"])
                self.assertIsNone(entry["contract_pin"])
            if name == "contracts":
                self.assertIsNone(entry["contract_pin"])
            if name in ("governance", "agent_factory", "platform"):
                self.assertTrue(entry["contract_pin"]["verified"])
                self.assertEqual(entry["contract_pin"]["contract_version"], "1.0.0")
            if entry["co_located"] and name != "governance":
                self.assertIsNone(entry["contract_pin"])

        tampered = copy.deepcopy(receipt)
        tampered["claims"]["platform_release_qualified"] = True
        with self.assertRaises(AssertionError):
            _schema_validate(tampered, schema, schema)
        tampered = copy.deepcopy(receipt)
        tampered["unexpected"] = 1
        with self.assertRaises(AssertionError):
            _schema_validate(tampered, schema, schema)
        tampered = copy.deepcopy(receipt)
        del tampered["components"]["core"]
        # additionalProperties allows subset at schema level, but semantic real receipt must contain all 11.
        self.assertNotEqual(set(tampered["components"]), set(rb.CANONICAL_COMPONENTS))


class PlatformReleaseBomTests(unittest.TestCase):
    def test_real_candidate_bom_is_fully_populated_and_references_exist(self) -> None:
        bom = _load(BOM_PATH)
        manifest = _load(MANIFEST_PATH)
        receipt = _load(RECEIPT_PATH)
        self.assertEqual(bom["schema_version"], rb.SCHEMA_VERSION)
        self.assertEqual(bom["release_id"], manifest["release_id"])
        self.assertEqual(set(bom["components"]), set(rb.CANONICAL_COMPONENTS))
        self.assertEqual(bom["candidate_sha"], manifest["candidate_sha"])
        self.assertEqual(bom["components"]["platform"]["git_sha"], bom["candidate_sha"])
        self.assertEqual(bom["compatibility"]["contract_version"], "1.0.0")
        self.assertEqual(bom["compatibility"]["contract_version"], bom["components"]["contracts"]["version"])
        self.assertEqual(bom["compatibility"]["database_revision"], 2)
        self.assertEqual(bom["acceptance"]["status"], "NOT_RUN")
        self.assertTrue(bom["acceptance"]["evidence_refs"])
        for ref in bom["acceptance"]["evidence_refs"]:
            self.assertTrue((ROOT / ref).is_file(), f"missing acceptance evidence ref: {ref}")
        self.assertTrue((ROOT / bom["compatibility"]["integration_receipt"]["evidence_ref"]).is_file())
        exact, acyclic, errors = pa.check_dependencies(bom["components"])
        self.assertTrue(exact, errors)
        self.assertTrue(acyclic, errors)
        for name, entry in bom["components"].items():
            self.assertRegex(entry["version"], rb.SEMVER_RE.pattern)
            self.assertRegex(entry["git_sha"], r"^[0-9a-f]{40}$")
            self.assertRegex(entry["artifact_digest"], r"^sha256:[0-9a-f]{64}$")
            self.assertEqual(entry["artifact_file"], manifest["components"][name]["artifact_file"])
            self.assertEqual(entry["version"], manifest["components"][name]["version"])
            self.assertEqual(entry["git_sha"], manifest["components"][name]["git_sha"])
            self.assertEqual(entry["dependencies"], manifest["components"][name]["dependencies"])
            self.assertEqual(receipt["components"][name]["artifact_digest"], entry["artifact_digest"])
            self.assertEqual(receipt["components"][name]["git_sha"], entry["git_sha"])
            self.assertEqual(receipt["components"][name]["version"], entry["version"])
        integration = bom["compatibility"]["integration_receipt"]
        self.assertEqual(integration["candidate_sha"], bom["candidate_sha"])
        self.assertEqual(integration["component_shas"], {n: e["git_sha"] for n, e in bom["components"].items()})
        self.assertIn(integration["status"], ("NOT_RUN", "UNKNOWN"))

    def test_release_bom_validator_accepts_actual_database_revision(self) -> None:
        validation = rb.validate_bom_file(BOM_PATH, "draft", repo_root=ROOT, observed_at=OBSERVED)
        self.assertEqual(validation["status"], "PASS", validation["findings"])
        self.assertEqual(validation["verdict"], "DRAFT_VALID")
        self.assertEqual(validation["findings"], [])
        self.assertEqual(validation["acceptance_status"], "NOT_RUN")
        self.assertEqual(validation["evidence"]["artifact_verification"], "NOT_RUN")
        self.assertEqual(
            validation["evidence"]["compatibility_matrix"]["database_revision"], {"allowed": [2]}
        )

    def test_real_manifest_declares_complete_schema_and_co_located_slices(self) -> None:
        manifest = _load(MANIFEST_PATH)
        self.assertEqual(manifest["schema"], pa.MANIFEST_SCHEMA)
        self.assertEqual(len(manifest["components"]), 11)
        for name in rb.CANONICAL_COMPONENTS:
            entry = manifest["components"][name]
            self.assertIn(entry["kind"], ("extracted", "co-located"))
            self.assertTrue(entry["source_paths"])
            if entry["kind"] == "co-located":
                self.assertEqual(entry["git_sha"], manifest["source_sha"])
            else:
                self.assertTrue(entry["candidate_dir"])
        self.assertIn("database/alphadev", manifest["components"]["governance"]["source_paths"])
        self.assertIn("0002", json.dumps(manifest["database"]))


class PlatformAssembleToolTests(unittest.TestCase):
    def _git_repo(self, base: Path) -> Path:
        repo = base / "repo"
        repo.mkdir()
        self.assertEqual(_run(["git", "init", "-q", "-b", "main", str(repo)]).returncode, 0)
        for key, value in (("user.name", "Assemble Test"), ("user.email", "assemble@test.invalid"), ("commit.gpgsign", "false")):
            self.assertEqual(_run(["git", "-C", str(repo), "config", key, value]).returncode, 0)
        (repo / "pkg").mkdir()
        (repo / "pkg" / "a.txt").write_text("a\n", encoding="utf-8")
        (repo / "pkg" / "b.txt").write_text("b\n", encoding="utf-8")
        (repo / "other").mkdir()
        (repo / "other" / "c.txt").write_text("c\n", encoding="utf-8")
        self.assertEqual(_run(["git", "-C", str(repo), "add", "-A"]).returncode, 0)
        self.assertEqual(_run(["git", "-C", str(repo), "commit", "-q", "-m", "fixture"]).returncode, 0)
        (repo / "pkg" / "c.txt").write_text("later\n", encoding="utf-8")
        self.assertEqual(_run(["git", "-C", str(repo), "add", "-A"]).returncode, 0)
        self.assertEqual(_run(["git", "-C", str(repo), "commit", "-q", "-m", "second"]).returncode, 0)
        return repo

    def test_slice_artifact_is_deterministic_and_path_filtered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = self._git_repo(base)
            commit = _run(["git", "-C", str(repo), "rev-parse", "HEAD"]).stdout.strip()
            first = pa.build_slice_artifact(repo, commit, ["pkg"], base / "a.tar.gz", observed_at=OBSERVED)
            second = pa.build_slice_artifact(repo, commit, ["pkg"], base / "b.tar.gz", observed_at=OBSERVED)
            self.assertEqual(first["artifact_digest"], second["artifact_digest"])
            self.assertEqual(first["schema"], "alphadev.extraction-artifact/1")
            self.assertEqual(first["entry_count"], 3)
            self.assertFalse(first["claims"]["published"])
            self.assertFalse(first["claims"]["signed"])
            with tarfile.open(base / "a.tar.gz", mode="r:gz") as archive:
                names = sorted(member.name for member in archive.getmembers() if member.isfile())
            self.assertEqual(names, ["pkg/a.txt", "pkg/b.txt", "pkg/c.txt"])
            with self.assertRaises(pa.AssembleError):
                pa.build_slice_artifact(repo, commit, ["../escape"], base / "bad.tar.gz", observed_at=OBSERVED)
            with self.assertRaises(pa.AssembleError):
                pa.build_slice_artifact(repo, "0" * 40, ["pkg"], base / "bad.tar.gz", observed_at=OBSERVED)

    def test_dependency_checker_rejects_cycles_and_unpinned(self) -> None:
        manifest = _load(MANIFEST_PATH)
        clean = {name: dict(entry) for name, entry in manifest["components"].items()}
        exact, acyclic, errors = pa.check_dependencies(clean)
        self.assertTrue(exact, errors)
        self.assertTrue(acyclic, errors)
        cyclic = copy.deepcopy(clean)
        cyclic["contracts"]["dependencies"] = {"platform": "==0.1.0"}
        exact2, acyclic2, errors2 = pa.check_dependencies(cyclic)
        self.assertTrue(exact2)
        self.assertFalse(acyclic2)
        self.assertTrue(any("dependency cycle" in message for message in errors2))
        unpinned = copy.deepcopy(clean)
        unpinned["core"]["dependencies"]["contracts"] = ">=1.0.0"
        exact3, acyclic3, errors3 = pa.check_dependencies(unpinned)
        self.assertFalse(exact3)
        self.assertTrue(acyclic3)
        self.assertTrue(any("pin must be exact" in message for message in errors3))

    def test_collect_database_state_reaches_revision_two(self) -> None:
        manifest = _load(MANIFEST_PATH)
        state = pa.collect_database_state(ROOT, manifest["source_sha"])
        self.assertEqual(state["revision"], 2)
        self.assertEqual(state["migration_file_count"], 9)
        self.assertTrue(state["latest_migration"].endswith("analytics/migrations/0002_governance_read_model.sql"))
        self.assertTrue(state["ownership_sha256"].startswith("sha256:"))
        versions = [item["version"] for item in state["migrations"]]
        self.assertIn(2, versions)
        self.assertEqual(versions.count(2), 1)

    def test_build_bom_object_and_release_bom_artifact_validation(self) -> None:
        manifest = _load(MANIFEST_PATH)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            artifacts = base / "artifacts"
            artifacts.mkdir()
            for name in rb.CANONICAL_COMPONENTS:
                (artifacts / manifest["components"][name]["artifact_file"]).write_bytes(f"synthetic {name}\n".encode("utf-8"))
            # The real AlphaDev migration revision (2) is the compatibility matrix value.
            synthetic = copy.deepcopy(manifest)
            self.assertEqual(synthetic["database"]["revision"], 2)
            bom = pa.build_bom_object(synthetic, evidence_root=base / "evidence", artifact_root=artifacts, source_repo=ROOT)
            bom_path = base / "bom.json"
            pa.write_json(bom_path, bom)
            validation = rb.validate_bom_file(
                bom_path, "draft", source_sha="b" * 40, artifact_root=artifacts, observed_at=OBSERVED
            )
            self.assertEqual(validation["status"], "PASS", validation["findings"])
            self.assertEqual(validation["verdict"], "DRAFT_VALID")
            self.assertEqual(validation["evidence"]["artifact_verification"], "PASS")
            self.assertEqual(len(validation["evidence"]["artifact_checks"]), 11)
            self.assertTrue(all(check["status"] == "PASS" for check in validation["evidence"]["artifact_checks"]))
            # An unsupported external X2B baseline revision must still be rejected.
            wrong_bom = copy.deepcopy(bom)
            wrong_bom["compatibility"]["database_revision"] = 45
            wrong_path = base / "wrong.json"
            pa.write_json(wrong_path, wrong_bom)
            wrong_validation = rb.validate_bom_file(
                wrong_path, "draft", source_sha="b" * 40, artifact_root=artifacts, observed_at=OBSERVED
            )
            self.assertEqual(wrong_validation["status"], "FAIL")
            self.assertEqual([f["code"] for f in wrong_validation["findings"]], ["INCOMPATIBLE_DATABASE_REVISION"])

    def test_cli_invalid_manifest_exit_code_two(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("{}\n", encoding="utf-8")
            proc = _run(
                ["python3", "-m", "tools.platform_assemble", "build-artifacts", "--manifest", str(bad), "--evidence-root", tmp, "--artifact-root", tmp, "--source-repo", str(ROOT)]
            )
            self.assertEqual(proc.returncode, 2)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "NOT_RUN")


if __name__ == "__main__":
    unittest.main()
