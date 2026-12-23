"""Tests for AD-03-MULTIREPO release BOM validation and extraction planning."""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools import release_bom

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = ROOT / "tests" / "fixtures" / "release_bom"
ARTIFACT_ROOT = FIXTURE_DIR / "artifacts"
OBSERVED = "2026-12-24T00:00:00Z"
SOURCE_SHA = "b" * 40

GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_TERMINAL_PROMPT": "0",
}


def _run(args: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def _git(repo: Path, *args: str) -> str:
    proc = _run(["git", "-C", str(repo), *args], env=GIT_ENV)
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc.stdout.strip()


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    proc = _run(["git", "init", "-q", "-b", "main", str(repo)], env=GIT_ENV)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)
    _git(repo, "config", "user.name", "Release BOM Test")
    _git(repo, "config", "user.email", "release-bom-test@example.invalid")
    _git(repo, "config", "commit.gpgsign", "false")
    _git(repo, "config", "tag.gpgsign", "false")


def _commit(repo: Path, message: str, files: dict[str, str]) -> str:
    for rel_path, content in files.items():
        path = repo / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _fixture(name: str) -> dict:
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


def _codes(receipt: dict) -> set[str]:
    return {finding["code"] for finding in receipt["findings"]}


class ReleaseBomTest(unittest.TestCase):
    def assert_valid(self, receipt: dict, *, verdict: str = "DRAFT_VALID") -> None:
        self.assertEqual(receipt["status"], "PASS", receipt["findings"])
        self.assertEqual(receipt["verdict"], verdict)
        self.assertTrue(receipt["valid"])
        self.assertFalse([f for f in receipt["findings"] if f["severity"] == "ERROR"], receipt["findings"])

    def assert_rejected(self, receipt: dict, code: str | None = None) -> None:
        self.assertEqual(receipt["status"], "FAIL", receipt)
        self.assertFalse(receipt["valid"])
        self.assertTrue(any(f["severity"] == "ERROR" for f in receipt["findings"]))
        if code is not None:
            self.assertIn(code, _codes(receipt), receipt["findings"])

    def test_schema_matches_validator_constants(self) -> None:
        schema = json.loads((ROOT / "contracts" / "release-bom.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["schema_version"]["const"], release_bom.SCHEMA_VERSION)
        self.assertEqual(
            list(schema["properties"]["components"]["propertyNames"]["enum"]),
            list(release_bom.CANONICAL_COMPONENTS),
        )
        self.assertEqual(set(schema["required"]), {"schema_version", "release_id", "components", "compatibility", "acceptance"})
        self.assertEqual(schema["properties"]["acceptance"]["$ref"], "#/$defs/acceptance")
        self.assertEqual(
            schema["$defs"]["acceptance"]["properties"]["status"]["enum"],
            ["NOT_RUN", "PARTIAL", "PASS", "FAIL", "UNKNOWN"],
        )
        validation_ref = schema["properties"]["compatibility"]
        self.assertEqual(validation_ref["$ref"], "#/$defs/compatibility")

    def test_valid_draft_bom(self) -> None:
        draft = _fixture("draft_bom.json")
        receipt = release_bom.validate_bom(draft, "draft", source_sha=SOURCE_SHA, observed_at=OBSERVED)
        self.assert_valid(receipt)
        self.assertEqual(receipt["source_sha"], SOURCE_SHA)
        self.assertEqual(receipt["source_sha_origin"], "explicit")
        self.assertEqual(receipt["observed_at"], OBSERVED)
        self.assertEqual(receipt["acceptance_status"], "NOT_RUN")
        self.assertEqual(receipt["evidence"]["artifact_verification"], "NOT_RUN")
        self.assertEqual(receipt["evidence"]["components"].__len__(), len(release_bom.CANONICAL_COMPONENTS))

        unknown = copy.deepcopy(draft)
        unknown["acceptance"]["status"] = "UNKNOWN"
        receipt_unknown = release_bom.validate_bom(unknown, "draft", source_sha=SOURCE_SHA, observed_at=OBSERVED)
        self.assert_valid(receipt_unknown)
        self.assertEqual(receipt_unknown["acceptance_status"], "UNKNOWN")

    def test_valid_draft_does_not_claim_pass(self) -> None:
        draft = _fixture("draft_bom.json")
        draft["acceptance"]["status"] = "PASS"
        receipt = release_bom.validate_bom(draft, "draft", source_sha=SOURCE_SHA, observed_at=OBSERVED)
        self.assert_rejected(receipt, "DRAFT_STATUS_NOT_ALLOWED")

    def test_valid_static_release_candidate_fixture(self) -> None:
        rc = _fixture("release_candidate_bom.json")
        receipt = release_bom.validate_bom(
            rc,
            "release_candidate",
            source_sha=SOURCE_SHA,
            artifact_root=ARTIFACT_ROOT,
            observed_at=OBSERVED,
        )
        self.assert_valid(receipt, verdict="RELEASE_CANDIDATE_VALID")
        self.assertEqual(receipt["status"], "PASS")
        self.assertEqual(receipt["acceptance_status"], "PASS")
        self.assertEqual(receipt["evidence"]["artifact_verification"], "PASS")
        self.assertEqual(len(receipt["evidence"]["artifact_checks"]), len(release_bom.CANONICAL_COMPONENTS))
        self.assertTrue(all(check["status"] == "PASS" for check in receipt["evidence"]["artifact_checks"]))
        self.assertEqual(receipt["findings"], [])

    def test_valid_release_candidate_with_temp_git_repo_and_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            repo = temp / "source"
            _init_repo(repo)
            component_shas: dict[str, str] = {}
            for component in release_bom.CANONICAL_COMPONENTS:
                sha = _commit(repo, f"component {component}", {f"markers/{component}.txt": component + "\n"})
                component_shas[component] = sha

            artifacts = temp / "artifacts"
            artifacts.mkdir()
            rc = _fixture("release_candidate_bom.json")
            for component in release_bom.CANONICAL_COMPONENTS:
                content = f"temp artifact for {component}\n".encode("utf-8")
                (artifacts / f"{component}.tar.gz").write_bytes(content)
                rc["components"][component]["artifact_digest"] = "sha256:" + hashlib.sha256(content).hexdigest()
                rc["components"][component]["git_sha"] = component_shas[component]
            head = _git(repo, "rev-parse", "HEAD")
            rc["candidate_sha"] = head
            rc["compatibility"]["integration_receipt"]["candidate_sha"] = head
            rc["compatibility"]["integration_receipt"]["component_shas"] = dict(component_shas)

            receipt = release_bom.validate_bom(
                rc,
                "release_candidate",
                repo_root=repo,
                artifact_root=artifacts,
                observed_at=OBSERVED,
            )
            self.assert_valid(receipt, verdict="RELEASE_CANDIDATE_VALID")
            self.assertEqual(receipt["source_sha"], head)
            self.assertEqual(receipt["source_sha_origin"], "git_head")
            self.assertEqual(receipt["evidence"]["artifact_verification"], "PASS")

            rc_path = temp / "release_candidate_bom.json"
            rc_path.write_text(json.dumps(rc, indent=2), encoding="utf-8")
            cli_proc = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.release_bom",
                    "validate",
                    "--bom",
                    str(rc_path),
                    "--mode",
                    "release_candidate",
                    "--repo-root",
                    str(repo),
                    "--artifact-root",
                    str(artifacts),
                    "--observed-at",
                    OBSERVED,
                ],
                cwd=ROOT,
                env=GIT_ENV,
            )
            self.assertEqual(cli_proc.returncode, 0, cli_proc.stderr)
            cli_receipt = json.loads(cli_proc.stdout)
            self.assertEqual(cli_receipt["status"], "PASS")
            self.assertEqual(cli_receipt["verdict"], "RELEASE_CANDIDATE_VALID")
            self.assertEqual(cli_receipt["source_sha"], head)
            self.assertEqual(cli_receipt["acceptance_status"], "PASS")
            self.assertEqual(cli_receipt["evidence"]["artifact_verification"], "PASS")

    def test_rejects_missing_component(self) -> None:
        rc = _fixture("release_candidate_bom.json")
        del rc["components"]["console"]
        receipt = release_bom.validate_bom(
            rc, "release_candidate", source_sha=SOURCE_SHA, artifact_root=ARTIFACT_ROOT, observed_at=OBSERVED
        )
        self.assert_rejected(receipt, "MISSING_COMPONENT")

    def test_rejects_unknown_component_and_unknown_field(self) -> None:
        rc = _fixture("release_candidate_bom.json")
        rc["components"]["mystery"] = copy.deepcopy(rc["components"]["core"])
        rc["mystery_field"] = True
        receipt = release_bom.validate_bom(
            rc, "release_candidate", source_sha=SOURCE_SHA, artifact_root=ARTIFACT_ROOT, observed_at=OBSERVED
        )
        self.assert_rejected(receipt, "UNKNOWN_COMPONENT")
        self.assertIn("UNKNOWN_FIELD", _codes(receipt))

    def test_rejects_bad_shas_and_unpinned_versions(self) -> None:
        rc = _fixture("release_candidate_bom.json")
        rc["components"]["core"]["git_sha"] = "main"
        rc["components"]["quality"]["version"] = "latest"
        rc["components"]["analytics"]["version"] = None
        rc["components"]["context"]["artifact_digest"] = "md5:abc"
        rc["candidate_sha"] = "c0" * 19 + "z"
        receipt = release_bom.validate_bom(
            rc, "release_candidate", source_sha=SOURCE_SHA, artifact_root=ARTIFACT_ROOT, observed_at=OBSERVED
        )
        self.assert_rejected(receipt, "INVALID_GIT_SHA")
        codes = _codes(receipt)
        self.assertIn("INVALID_VERSION", codes)
        self.assertIn("MISSING_VERSION", codes)
        self.assertIn("INVALID_ARTIFACT_DIGEST", codes)
        self.assertIn("INVALID_CANDIDATE_SHA", codes)

        short_sha = _fixture("release_candidate_bom.json")
        short_sha["components"]["core"]["git_sha"] = "abc1234"
        receipt_short = release_bom.validate_bom(
            short_sha, "release_candidate", source_sha=SOURCE_SHA, artifact_root=ARTIFACT_ROOT, observed_at=OBSERVED
        )
        self.assert_rejected(receipt_short, "INVALID_GIT_SHA")

    def test_rejects_unpinned_dependencies_and_pin_mismatch(self) -> None:
        for bad_pin in ("latest", "^1.0.0", "~1.0.0", ">=1.0.0 <2.0.0", "main", "*", "1.0.0", "https://example.invalid/pkg"):
            with self.subTest(pin=bad_pin):
                rc = _fixture("release_candidate_bom.json")
                rc["components"]["core"]["dependencies"]["contracts"] = bad_pin
                receipt = release_bom.validate_bom(
                    rc, "release_candidate", source_sha=SOURCE_SHA, artifact_root=ARTIFACT_ROOT, observed_at=OBSERVED
                )
                self.assert_rejected(receipt, "UNPINNED_DEPENDENCY")

        mismatch = _fixture("release_candidate_bom.json")
        mismatch["components"]["core"]["dependencies"]["contracts"] = "==2.0.0"
        receipt_mismatch = release_bom.validate_bom(
            mismatch, "release_candidate", source_sha=SOURCE_SHA, artifact_root=ARTIFACT_ROOT, observed_at=OBSERVED
        )
        self.assert_rejected(receipt_mismatch, "DEPENDENCY_PIN_MISMATCH")

        draft = _fixture("draft_bom.json")
        draft["components"]["core"]["dependencies"]["contracts"] = "latest"
        receipt_draft = release_bom.validate_bom(draft, "draft", source_sha=SOURCE_SHA, observed_at=OBSERVED)
        self.assert_rejected(receipt_draft, "UNPINNED_DEPENDENCY")

    def test_rejects_dependency_cycle_and_self_dependency(self) -> None:
        rc = _fixture("release_candidate_bom.json")
        rc["components"]["contracts"]["dependencies"] = {"core": "==1.0.0"}
        receipt = release_bom.validate_bom(
            rc, "release_candidate", source_sha=SOURCE_SHA, artifact_root=ARTIFACT_ROOT, observed_at=OBSERVED
        )
        self.assert_rejected(receipt, "DEPENDENCY_CYCLE")

        self_cycle = _fixture("release_candidate_bom.json")
        self_cycle["components"]["contracts"]["dependencies"] = {"contracts": "==1.0.0"}
        receipt_self = release_bom.validate_bom(
            self_cycle, "release_candidate", source_sha=SOURCE_SHA, artifact_root=ARTIFACT_ROOT, observed_at=OBSERVED
        )
        self.assert_rejected(receipt_self, "DEPENDENCY_CYCLE")

    def test_rejects_duplicate_component_via_json_text(self) -> None:
        rc = _fixture("release_candidate_bom.json")
        text = json.dumps(rc)
        core_json = json.dumps(rc["components"]["core"])
        duplicate_text = text.replace('"components": {', '"components": {"core": ' + core_json + ', ', 1)
        receipt = release_bom.validate_bom_text(
            duplicate_text,
            "release_candidate",
            filename="duplicate.json",
            source_sha=SOURCE_SHA,
            artifact_root=ARTIFACT_ROOT,
            observed_at=OBSERVED,
        )
        self.assert_rejected(receipt, "DUPLICATE_COMPONENT")

    def test_rejects_incompatible_contract_and_database_matrix(self) -> None:
        for contract_version in ("2.0.0", "0.9.0"):
            with self.subTest(contract_version=contract_version):
                rc = _fixture("release_candidate_bom.json")
                rc["compatibility"]["contract_version"] = contract_version
                receipt = release_bom.validate_bom(
                    rc, "release_candidate", source_sha=SOURCE_SHA, artifact_root=ARTIFACT_ROOT, observed_at=OBSERVED
                )
                self.assert_rejected(receipt, "INCOMPATIBLE_CONTRACT_VERSION")

        mismatch = _fixture("release_candidate_bom.json")
        mismatch["components"]["contracts"]["version"] = "1.1.0"
        mismatch["compatibility"]["contract_version"] = "1.0.0"
        # Keep dependency pins exact and matching to isolate the contract mismatch.
        for entry in mismatch["components"].values():
            if "contracts" in entry["dependencies"]:
                entry["dependencies"]["contracts"] = "==1.1.0"
        receipt_mismatch = release_bom.validate_bom(
            mismatch, "release_candidate", source_sha=SOURCE_SHA, artifact_root=ARTIFACT_ROOT, observed_at=OBSERVED
        )
        self.assert_rejected(receipt_mismatch, "CONTRACT_VERSION_MISMATCH")

        for revision in (43, 46):
            with self.subTest(revision=revision):
                rc = _fixture("release_candidate_bom.json")
                rc["compatibility"]["database_revision"] = revision
                receipt = release_bom.validate_bom(
                    rc, "release_candidate", source_sha=SOURCE_SHA, artifact_root=ARTIFACT_ROOT, observed_at=OBSERVED
                )
                self.assert_rejected(receipt, "INCOMPATIBLE_DATABASE_REVISION")

        zero_rev = _fixture("release_candidate_bom.json")
        zero_rev["compatibility"]["database_revision"] = 0
        zero_receipt = release_bom.validate_bom(
            zero_rev, "release_candidate", source_sha=SOURCE_SHA, artifact_root=ARTIFACT_ROOT, observed_at=OBSERVED
        )
        self.assert_rejected(zero_receipt, "INVALID_DATABASE_REVISION")

        string_rev = _fixture("release_candidate_bom.json")
        string_rev["compatibility"]["database_revision"] = "45"
        receipt_str = release_bom.validate_bom(
            string_rev, "release_candidate", source_sha=SOURCE_SHA, artifact_root=ARTIFACT_ROOT, observed_at=OBSERVED
        )
        self.assert_rejected(receipt_str, "INVALID_DATABASE_REVISION")

    def test_rejects_stale_integration_receipt_shas(self) -> None:
        stale_candidate = _fixture("release_candidate_bom.json")
        stale_candidate["compatibility"]["integration_receipt"]["candidate_sha"] = "d" * 40
        receipt = release_bom.validate_bom(
            stale_candidate,
            "release_candidate",
            source_sha=SOURCE_SHA,
            artifact_root=ARTIFACT_ROOT,
            observed_at=OBSERVED,
        )
        self.assert_rejected(receipt, "STALE_INTEGRATION_RECEIPT_SHA")

        stale_component = _fixture("release_candidate_bom.json")
        stale_component["compatibility"]["integration_receipt"]["component_shas"]["core"] = "e" * 40
        receipt_component = release_bom.validate_bom(
            stale_component,
            "release_candidate",
            source_sha=SOURCE_SHA,
            artifact_root=ARTIFACT_ROOT,
            observed_at=OBSERVED,
        )
        self.assert_rejected(receipt_component, "STALE_INTEGRATION_RECEIPT_SHA")

        missing_component = _fixture("release_candidate_bom.json")
        del missing_component["compatibility"]["integration_receipt"]["component_shas"]["console"]
        receipt_missing = release_bom.validate_bom(
            missing_component,
            "release_candidate",
            source_sha=SOURCE_SHA,
            artifact_root=ARTIFACT_ROOT,
            observed_at=OBSERVED,
        )
        self.assert_rejected(receipt_missing, "STALE_INTEGRATION_RECEIPT_SHA")

        not_pass = _fixture("release_candidate_bom.json")
        not_pass["compatibility"]["integration_receipt"]["status"] = "UNKNOWN"
        receipt_not_pass = release_bom.validate_bom(
            not_pass,
            "release_candidate",
            source_sha=SOURCE_SHA,
            artifact_root=ARTIFACT_ROOT,
            observed_at=OBSERVED,
        )
        self.assert_rejected(receipt_not_pass, "INTEGRATION_RECEIPT_NOT_PASS")

    def test_rejects_non_pass_acceptance_and_missing_evidence(self) -> None:
        for status in ("NOT_RUN", "UNKNOWN", "PARTIAL", "FAIL"):
            with self.subTest(status=status):
                rc = _fixture("release_candidate_bom.json")
                rc["acceptance"]["status"] = status
                receipt = release_bom.validate_bom(
                    rc, "release_candidate", source_sha=SOURCE_SHA, artifact_root=ARTIFACT_ROOT, observed_at=OBSERVED
                )
                self.assert_rejected(receipt, "ACCEPTANCE_NOT_PASS")

        no_evidence = _fixture("release_candidate_bom.json")
        no_evidence["acceptance"]["evidence_refs"] = []
        receipt_no_evidence = release_bom.validate_bom(
            no_evidence, "release_candidate", source_sha=SOURCE_SHA, artifact_root=ARTIFACT_ROOT, observed_at=OBSERVED
        )
        self.assert_rejected(receipt_no_evidence, "MISSING_ACCEPTANCE_EVIDENCE")

        bad_evidence = _fixture("release_candidate_bom.json")
        bad_evidence["acceptance"]["evidence_refs"] = [""]
        receipt_bad = release_bom.validate_bom(
            bad_evidence, "release_candidate", source_sha=SOURCE_SHA, artifact_root=ARTIFACT_ROOT, observed_at=OBSERVED
        )
        self.assert_rejected(receipt_bad, "INVALID_ACCEPTANCE_EVIDENCE")

    def test_artifact_digest_verification_mismatch_and_missing(self) -> None:
        rc = _fixture("release_candidate_bom.json")
        with tempfile.TemporaryDirectory() as tmp:
            mismatch_root = Path(tmp) / "mismatch"
            shutil.copytree(ARTIFACT_ROOT, mismatch_root)
            with (mismatch_root / "core.tar.gz").open("ab") as handle:
                handle.write(b"tampered\n")
            receipt_mismatch = release_bom.validate_bom(
                rc,
                "release_candidate",
                source_sha=SOURCE_SHA,
                artifact_root=mismatch_root,
                observed_at=OBSERVED,
            )
            self.assert_rejected(receipt_mismatch, "ARTIFACT_DIGEST_MISMATCH")
            self.assertEqual(receipt_mismatch["status"], "FAIL")
            self.assertEqual(receipt_mismatch["evidence"]["artifact_verification"], "FAIL")
            core_check = next(item for item in receipt_mismatch["evidence"]["artifact_checks"] if item["component"] == "core")
            self.assertEqual(core_check["status"], "MISMATCH")

            missing_root = Path(tmp) / "missing"
            shutil.copytree(ARTIFACT_ROOT, missing_root)
            (missing_root / "contracts.tar.gz").unlink()
            receipt_missing = release_bom.validate_bom(
                rc,
                "release_candidate",
                source_sha=SOURCE_SHA,
                artifact_root=missing_root,
                observed_at=OBSERVED,
            )
            self.assert_rejected(receipt_missing, "ARTIFACT_MISSING")
            self.assertEqual(receipt_missing["status"], "FAIL")
            self.assertNotEqual(receipt_missing["status"], "PASS")
            contracts_check = next(
                item for item in receipt_missing["evidence"]["artifact_checks"] if item["component"] == "contracts"
            )
            self.assertEqual(contracts_check["status"], "MISSING")

            nonexistent_root = Path(tmp) / "does-not-exist"
            receipt_nonexistent = release_bom.validate_bom(
                rc,
                "release_candidate",
                source_sha=SOURCE_SHA,
                artifact_root=nonexistent_root,
                observed_at=OBSERVED,
            )
            self.assert_rejected(receipt_nonexistent, "ARTIFACT_MISSING")

            bad_file = copy.deepcopy(rc)
            bad_file["components"]["core"]["artifact_file"] = "../core.tar.gz"
            receipt_bad_file = release_bom.validate_bom(
                bad_file,
                "release_candidate",
                source_sha=SOURCE_SHA,
                artifact_root=ARTIFACT_ROOT,
                observed_at=OBSERVED,
            )
            self.assert_rejected(receipt_bad_file, "INVALID_ARTIFACT_FILE")

    def test_missing_artifact_root_is_warn_not_verified(self) -> None:
        rc = _fixture("release_candidate_bom.json")
        receipt = release_bom.validate_bom(
            rc, "release_candidate", source_sha=SOURCE_SHA, observed_at=OBSERVED
        )
        self.assert_valid(receipt, verdict="RELEASE_CANDIDATE_VALID")
        self.assertEqual(receipt["evidence"]["artifact_verification"], "NOT_RUN")
        self.assertIn("ARTIFACT_VERIFICATION_NOT_RUN", _codes(receipt))

    def test_source_sha_binding_and_unavailable_source(self) -> None:
        draft = _fixture("draft_bom.json")
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            non_git = temp / "not-a-repo"
            non_git.mkdir()
            unavailable = release_bom.validate_bom(draft, "draft", repo_root=non_git, observed_at=OBSERVED)
            self.assertEqual(unavailable["status"], "NOT_RUN")
            self.assertIn("SOURCE_SHA_UNAVAILABLE", _codes(unavailable))
            self.assertIsNone(unavailable["source_sha"])

            repo = temp / "repo"
            _init_repo(repo)
            head = _commit(repo, "initial", {"a.txt": "a\n"})
            matched = release_bom.validate_bom(draft, "draft", repo_root=repo, observed_at=OBSERVED)
            self.assert_valid(matched)
            self.assertEqual(matched["source_sha"], head)
            self.assertEqual(matched["source_sha_origin"], "git_head")

            # Without explicit repo_root/source_sha, bind to current directory HEAD if available.
            default_bound = release_bom.validate_bom(draft, "draft", observed_at=OBSERVED)
            self.assert_valid(default_bound)
            self.assertEqual(default_bound["source_sha"], _git(ROOT, "rev-parse", "HEAD"))
            self.assertEqual(default_bound["source_sha_origin"], "git_head")

            mismatch = release_bom.validate_bom(
                draft, "draft", repo_root=repo, source_sha="f" * 40, observed_at=OBSERVED
            )
            self.assert_rejected(mismatch, "SOURCE_SHA_MISMATCH")

            invalid_source = release_bom.validate_bom(
                draft, "draft", source_sha="not-a-sha", observed_at=OBSERVED
            )
            self.assertEqual(invalid_source["status"], "NOT_RUN")
            self.assertIn("INVALID_SOURCE_SHA", _codes(invalid_source))

    def test_yaml_optional_fallback_and_json_content_yaml(self) -> None:
        draft_text = (FIXTURE_DIR / "draft_bom.json").read_text(encoding="utf-8")
        loaded_json = release_bom.load_bom_text(draft_text, suffix=".yaml")
        self.assertEqual(loaded_json.format, "json")
        self.assertEqual(loaded_json.data["schema_version"], release_bom.SCHEMA_VERSION)

        yaml_text = "schema_version: alphadev.release-bom/1\nrelease_id: yaml-test\n"
        if importlib.util.find_spec("yaml") is None:
            with self.assertRaises(release_bom.BomInputError) as ctx:
                release_bom.load_bom_text(yaml_text, suffix=".yaml")
            self.assertEqual(ctx.exception.code, "YAML_UNAVAILABLE")
            with tempfile.TemporaryDirectory() as tmp:
                temp = Path(tmp)
                yaml_path = temp / "bom.yaml"
                yaml_path.write_text(yaml_text, encoding="utf-8")
                cli_proc = _run(
                    [
                        sys.executable,
                        "-m",
                        "tools.release_bom",
                        "validate",
                        "--bom",
                        str(yaml_path),
                        "--mode",
                        "draft",
                        "--repo-root",
                        str(temp),
                        "--source-sha",
                        SOURCE_SHA,
                        "--observed-at",
                        OBSERVED,
                    ],
                    cwd=ROOT,
                    env=GIT_ENV,
                )
                self.assertEqual(cli_proc.returncode, 2, cli_proc.stderr)
                receipt = json.loads(cli_proc.stdout)
                self.assertEqual(receipt["status"], "NOT_RUN")
                self.assertEqual(receipt["verdict"], "INPUT_ERROR")
                self.assertIn("YAML_UNAVAILABLE", _codes(receipt))
        else:  # pragma: no cover - environment-dependent optional path
            loaded_yaml = release_bom.load_bom_text(yaml_text, suffix=".yaml")
            self.assertEqual(loaded_yaml.format, "yaml")
            self.assertEqual(loaded_yaml.data["release_id"], "yaml-test")

    def test_deterministic_receipts_with_fixed_observed_at(self) -> None:
        rc = _fixture("release_candidate_bom.json")
        kwargs = dict(source_sha=SOURCE_SHA, artifact_root=ARTIFACT_ROOT, observed_at=OBSERVED)
        first = release_bom.validate_bom(rc, "release_candidate", **kwargs)
        second = release_bom.validate_bom(rc, "release_candidate", **kwargs)
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))

        invalid = _fixture("release_candidate_bom.json")
        del invalid["components"]["console"]
        bad_first = release_bom.validate_bom(invalid, "release_candidate", **kwargs)
        bad_second = release_bom.validate_bom(invalid, "release_candidate", **kwargs)
        self.assertEqual(json.dumps(bad_first, sort_keys=True), json.dumps(bad_second, sort_keys=True))
        finding_keys = [(f["code"], f.get("component", ""), f.get("field", ""), f["message"]) for f in bad_first["findings"]]
        self.assertEqual(finding_keys, sorted(finding_keys))

    def test_extraction_candidate_preserves_history_in_temp_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            repo = temp / "source"
            _init_repo(repo)
            _commit(repo, "seed module and other", {"module/a.txt": "one\n", "other/keep.txt": "other\n"})
            _commit(repo, "other only change", {"other/only.txt": "only other\n"})
            _commit(repo, "second module change", {"module/a.txt": "two\n"})
            _commit(repo, "third module change", {"module/b.txt": "b\n", "other/keep.txt": "changed\n"})

            head_before = _git(repo, "rev-parse", "HEAD")
            branch_before = _git(repo, "branch", "--show-current")
            status_before = _git(repo, "status", "--porcelain")
            _git(repo, "tag", "v-test")
            target = temp / "extraction" / "alphadev-module"

            receipt = release_bom.extract_candidate(
                repo,
                "module",
                target,
                repo_name="alphadev-module",
                observed_at=OBSERVED,
                timeout=60,
            )
            self.assertEqual(receipt["status"], "PASS", receipt)
            self.assertEqual(receipt["verdict"], "EXTRACTION_CANDIDATE_PRESERVED")
            self.assertTrue(receipt["source_unchanged"])
            self.assertTrue(receipt["history_preserved"])
            self.assertTrue(receipt["commit_messages_preserved"])
            self.assertTrue(receipt["candidate_all_refs_module_only"])
            self.assertEqual(receipt["source_sha"], head_before)
            self.assertEqual(receipt["source_commit_count"], 3)
            self.assertEqual(receipt["candidate_commit_count"], 3)
            self.assertEqual(receipt["candidate_branch"], "candidate/alphadev-module")
            self.assertEqual(
                receipt["mapping"],
                {"source_path": "module", "target_repo": "alphadev-module", "candidate_branch": "candidate/alphadev-module"},
            )
            self.assertEqual(
                receipt["commit_messages"],
                ["third module change", "second module change", "seed module and other"],
            )
            self.assertEqual(receipt["commit_messages"], receipt["source_commit_messages"])
            self.assertRegex(receipt["candidate_head_sha"], r"^[0-9a-f]{40}$")

            # Candidate history and tree are module-only and local (no remote).
            self.assertEqual(
                _git(target, "log", "--format=%s"),
                "third module change\nsecond module change\nseed module and other",
            )
            self.assertEqual(_git(target, "remote"), "")
            self.assertEqual(_git(target, "branch", "--format=%(refname:short)"), "candidate/alphadev-module")
            self.assertEqual(_git(target, "tag", "-l"), "")
            self.assertEqual((target / "a.txt").read_text(encoding="utf-8"), "two\n")
            self.assertEqual((target / "b.txt").read_text(encoding="utf-8"), "b\n")
            self.assertFalse((target / "other").exists())
            # Original source commit must not remain reachable/available in the cleaned candidate.
            old_commit = _run(["git", "-C", str(target), "cat-file", "-e", head_before], env=GIT_ENV)
            self.assertNotEqual(old_commit.returncode, 0)

            # Source repository is untouched.
            self.assertEqual(_git(repo, "rev-parse", "HEAD"), head_before)
            self.assertEqual(_git(repo, "branch", "--show-current"), branch_before)
            self.assertEqual(_git(repo, "status", "--porcelain"), status_before)
            self.assertTrue((repo / "other" / "keep.txt").exists())
            self.assertEqual(_git(repo, "tag", "-l"), "v-test")

            # Existing target is refused with explicit NOT_RUN; no overwrite.
            repeat = release_bom.extract_candidate(
                repo, "module", target, repo_name="alphadev-module", observed_at=OBSERVED, timeout=60
            )
            self.assertEqual(repeat["status"], "NOT_RUN")
            self.assertEqual(repeat["reason"], "TARGET_ALREADY_EXISTS")
            self.assertFalse(repeat["history_preserved"])

            missing_path = release_bom.extract_candidate(
                repo, "missing/module", temp / "extraction" / "missing", repo_name="missing", observed_at=OBSERVED, timeout=60
            )
            self.assertEqual(missing_path["status"], "NOT_RUN")
            self.assertEqual(missing_path["reason"], "SOURCE_PATH_NOT_IN_HEAD")

    def test_extraction_plan_is_read_only_and_complete(self) -> None:
        head_before = _git(ROOT, "rev-parse", "HEAD")
        branch_before = _git(ROOT, "branch", "--show-current")
        status_before = _git(ROOT, "status", "--porcelain")

        plan = release_bom.build_extraction_plan(ROOT, observed_at=OBSERVED)
        again = release_bom.build_extraction_plan(ROOT, observed_at=OBSERVED)

        self.assertEqual(plan, again)
        self.assertEqual(plan["schema"], release_bom.PLAN_SCHEMA)
        self.assertEqual(plan["status"], "PASS")
        self.assertTrue(plan["read_only"])
        self.assertEqual(plan["source_sha"], head_before)
        self.assertEqual(plan["observed_at"], OBSERVED)
        self.assertEqual(plan["proposed_repositories"], 11)
        expected_order = [
            "alphadev-contracts",
            "alphadev-platform",
            "alphadev-agent-factory",
            "alpha-wiki-creator",
            "alphadev-context",
            "alphadev-core",
            "alphadev-governance",
            "alphadev-quality",
            "alphadev-analytics",
            "alphadev-integrations",
            "alphadev-console",
        ]
        self.assertEqual(plan["extraction_order"], expected_order)
        self.assertEqual(len(plan["repositories"]), 11)
        by_repo = {item["repo"]: item for item in plan["repositories"]}
        factory = by_repo["alphadev-agent-factory"]
        self.assertEqual(factory["phase"], 2)
        self.assertEqual(factory["action"], "EXTRACT_PROOF")
        factory_path = next(item for item in factory["candidate_paths"] if item["path"] == "factory/")
        self.assertTrue(factory_path["exists"])
        self.assertGreater(factory_path["commit_count"], 0)
        self.assertTrue(all(release_bom.SHA40_RE.match(sha) for sha in factory_path["commits"]))
        self.assertEqual(by_repo["alphadev-console"]["action"], "FUTURE")
        self.assertEqual(by_repo["alpha-wiki-creator"]["action"], "RETAIN_AND_PACKAGE")
        self.assertIn("proposals; none have been created", " ".join(plan["notes"]))

        self.assertEqual(_git(ROOT, "rev-parse", "HEAD"), head_before)
        self.assertEqual(_git(ROOT, "branch", "--show-current"), branch_before)
        self.assertEqual(_git(ROOT, "status", "--porcelain"), status_before)

    def test_cli_validate_exit_codes_and_deterministic_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            repo = temp / "source"
            _init_repo(repo)
            head = _commit(repo, "initial", {"README.md": "test\n"})
            draft_path = FIXTURE_DIR / "draft_bom.json"

            env = {**GIT_ENV, "RELEASE_BOM_TEST_SECRET": "super-secret-marker-do-not-leak"}
            first = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.release_bom",
                    "validate",
                    "--bom",
                    str(draft_path),
                    "--mode",
                    "draft",
                    "--repo-root",
                    str(repo),
                    "--observed-at",
                    OBSERVED,
                ],
                cwd=ROOT,
                env=env,
            )
            self.assertEqual(first.returncode, 0, first.stderr)
            second = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.release_bom",
                    "validate",
                    "--bom",
                    str(draft_path),
                    "--mode",
                    "draft",
                    "--repo-root",
                    str(repo),
                    "--observed-at",
                    OBSERVED,
                ],
                cwd=ROOT,
                env=env,
            )
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertEqual(first.stdout, second.stdout)
            self.assertNotIn("super-secret-marker-do-not-leak", first.stdout + first.stderr)
            receipt = json.loads(first.stdout)
            self.assertEqual(receipt["status"], "PASS")
            self.assertEqual(receipt["verdict"], "DRAFT_VALID")
            self.assertEqual(receipt["source_sha"], head)
            self.assertEqual(receipt["observed_at"], OBSERVED)

            # Invalid BOM -> exit 1 with FAIL receipt.
            rc = json.loads((FIXTURE_DIR / "release_candidate_bom.json").read_text(encoding="utf-8"))
            del rc["components"]["console"]
            bad_path = temp / "bad.json"
            bad_path.write_text(json.dumps(rc), encoding="utf-8")
            invalid = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.release_bom",
                    "validate",
                    "--bom",
                    str(bad_path),
                    "--mode",
                    "release_candidate",
                    "--repo-root",
                    str(repo),
                    "--artifact-root",
                    str(ARTIFACT_ROOT),
                    "--observed-at",
                    OBSERVED,
                ],
                cwd=ROOT,
                env=GIT_ENV,
            )
            self.assertEqual(invalid.returncode, 1, invalid.stderr)
            invalid_receipt = json.loads(invalid.stdout)
            self.assertEqual(invalid_receipt["status"], "FAIL")
            self.assertIn("MISSING_COMPONENT", _codes(invalid_receipt))

            # Duplicate JSON key -> exit 1 with DUPLICATE_COMPONENT.
            rc_full = json.loads((FIXTURE_DIR / "release_candidate_bom.json").read_text(encoding="utf-8"))
            text = json.dumps(rc_full)
            duplicate_text = text.replace('"components": {', '"components": {"core": ' + json.dumps(rc_full["components"]["core"]) + ', ', 1)
            dup_path = temp / "duplicate.json"
            dup_path.write_text(duplicate_text, encoding="utf-8")
            dup = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.release_bom",
                    "validate",
                    "--bom",
                    str(dup_path),
                    "--mode",
                    "release_candidate",
                    "--repo-root",
                    str(repo),
                    "--artifact-root",
                    str(ARTIFACT_ROOT),
                    "--observed-at",
                    OBSERVED,
                ],
                cwd=ROOT,
                env=GIT_ENV,
            )
            self.assertEqual(dup.returncode, 1, dup.stderr)
            dup_receipt = json.loads(dup.stdout)
            self.assertEqual(dup_receipt["status"], "FAIL")
            self.assertIn("DUPLICATE_COMPONENT", _codes(dup_receipt))

            # Missing artifact file -> exit 1 FAIL, never PASS.
            missing_artifacts = temp / "artifacts-missing"
            shutil.copytree(ARTIFACT_ROOT, missing_artifacts)
            (missing_artifacts / "platform.tar.gz").unlink()
            rc_path = FIXTURE_DIR / "release_candidate_bom.json"
            artifact_missing = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.release_bom",
                    "validate",
                    "--bom",
                    str(rc_path),
                    "--mode",
                    "release_candidate",
                    "--repo-root",
                    str(repo),
                    "--artifact-root",
                    str(missing_artifacts),
                    "--source-sha",
                    head,
                    "--observed-at",
                    OBSERVED,
                ],
                cwd=ROOT,
                env=GIT_ENV,
            )
            self.assertEqual(artifact_missing.returncode, 1, artifact_missing.stderr)
            artifact_receipt = json.loads(artifact_missing.stdout)
            self.assertEqual(artifact_receipt["status"], "FAIL")
            self.assertIn("ARTIFACT_MISSING", _codes(artifact_receipt))

            # Input errors -> exit 2 with NOT_RUN receipt.
            missing_file = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.release_bom",
                    "validate",
                    "--bom",
                    str(temp / "absent.json"),
                    "--mode",
                    "draft",
                    "--repo-root",
                    str(repo),
                    "--observed-at",
                    OBSERVED,
                ],
                cwd=ROOT,
                env=GIT_ENV,
            )
            self.assertEqual(missing_file.returncode, 2, missing_file.stderr)
            missing_receipt = json.loads(missing_file.stdout)
            self.assertEqual(missing_receipt["status"], "NOT_RUN")
            self.assertEqual(missing_receipt["verdict"], "INPUT_ERROR")
            self.assertIn("INPUT_FILE_ERROR", _codes(missing_receipt))

            malformed = temp / "malformed.json"
            malformed.write_text("{not valid json", encoding="utf-8")
            malformed_proc = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.release_bom",
                    "validate",
                    "--bom",
                    str(malformed),
                    "--mode",
                    "draft",
                    "--repo-root",
                    str(repo),
                ],
                cwd=ROOT,
                env=GIT_ENV,
            )
            self.assertEqual(malformed_proc.returncode, 2, malformed_proc.stderr)
            self.assertEqual(json.loads(malformed_proc.stdout)["status"], "NOT_RUN")

            # Invalid mode is a usage/input error (exit 2 from argparse).
            bad_mode = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.release_bom",
                    "validate",
                    "--bom",
                    str(draft_path),
                    "--mode",
                    "production",
                ],
                cwd=ROOT,
                env=GIT_ENV,
            )
            self.assertEqual(bad_mode.returncode, 2)

    def test_cli_plan_and_extract_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            repo = temp / "repo"
            _init_repo(repo)
            first = _commit(repo, "add module", {"factory/app.py": "print('ok')\n"})
            second = _commit(repo, "module docs", {"factory/README.md": "docs\n"})
            before = _git(repo, "rev-parse", "HEAD")
            plan_proc = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.release_bom",
                    "plan-extraction",
                    "--repo-root",
                    str(repo),
                    "--observed-at",
                    OBSERVED,
                ],
                cwd=ROOT,
                env=GIT_ENV,
            )
            self.assertEqual(plan_proc.returncode, 0, plan_proc.stderr)
            plan = json.loads(plan_proc.stdout)
            self.assertEqual(plan["status"], "PASS")
            self.assertEqual(plan["source_sha"], before)
            factory = next(item for item in plan["repositories"] if item["repo"] == "alphadev-agent-factory")
            factory_path = next(item for item in factory["candidate_paths"] if item["path"] == "factory/")
            self.assertEqual(factory_path["commits"], [second, first])
            self.assertEqual(_git(repo, "rev-parse", "HEAD"), before)

            target = temp / "candidate"
            extract_proc = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.release_bom",
                    "extract-candidate",
                    "--repo-root",
                    str(repo),
                    "--path",
                    "factory",
                    "--repo-name",
                    "alphadev-agent-factory",
                    "--target",
                    str(target),
                    "--observed-at",
                    OBSERVED,
                    "--timeout",
                    "60",
                ],
                cwd=ROOT,
                env=GIT_ENV,
            )
            self.assertEqual(extract_proc.returncode, 0, extract_proc.stderr)
            extraction = json.loads(extract_proc.stdout)
            self.assertEqual(extraction["status"], "PASS")
            self.assertTrue(extraction["history_preserved"])
            self.assertEqual(extraction["candidate_commit_count"], 2)
            self.assertEqual(extraction["mapping"]["target_repo"], "alphadev-agent-factory")
            self.assertEqual(_git(repo, "rev-parse", "HEAD"), before)
            self.assertEqual((target / "app.py").read_text(encoding="utf-8"), "print('ok')\n")


if __name__ == "__main__":
    unittest.main()
