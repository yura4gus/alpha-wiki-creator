"""Tests for V6-A03 local repository extraction tooling."""
from __future__ import annotations

import contextlib
import io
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

from tools import repo_extraction as rex  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "repo_extraction"
SCHEMA_PATH = ROOT / "contracts" / "repository-extraction.schema.json"
OBSERVED = "2026-12-24T00:00:00Z"

GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_TERMINAL_PROMPT": "0",
    # Hosted runners have no global git identity; fixture commits must not rely on one.
    "GIT_AUTHOR_NAME": "Extraction Test",
    "GIT_AUTHOR_EMAIL": "extraction-test@example.invalid",
    "GIT_COMMITTER_NAME": "Extraction Test",
    "GIT_COMMITTER_EMAIL": "extraction-test@example.invalid",
}


def _run(args: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        env=GIT_ENV,
        check=False,
    )


def _git(repo: Path, *args: str) -> str:
    proc = _run(["git", "-C", str(repo), *args])
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc.stdout.strip()


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    proc = _run(["git", "init", "-q", "-b", "main", str(repo)])
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)
    _git(repo, "config", "user.name", "Extraction Test")
    _git(repo, "config", "user.email", "extraction-test@example.invalid")
    _git(repo, "config", "commit.gpgsign", "false")
    _git(repo, "config", "tag.gpgsign", "false")


def _commit(repo: Path, message: str, files: dict[str, str]) -> str:
    for rel, content in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _fixture_repo(base: Path) -> Path:
    repo = base / "source"
    _init_repo(repo)
    _commit(repo, "feat: add package and docs", {"pkg/__init__.py": '"""pkg"""\n', "pkg/a.py": "VALUE = 1\n", "docs/notes.md": "# Notes\n", "other/ignored.txt": "ignore\n"})
    _commit(repo, "feat: update package", {"pkg/a.py": "VALUE = 2\n"})
    _commit(repo, "docs: update notes", {"docs/notes.md": "# Notes v2\n"})
    _commit(repo, "chore: unrelated change", {"other/ignored.txt": "changed\n"})
    return repo


def _sample_spec(**overrides: object) -> dict:
    spec = json.loads((FIXTURES / "sample-spec.json").read_text(encoding="utf-8"))
    spec["overlay_dir"] = str(FIXTURES / "overlay")
    spec.update(overrides)
    return spec


class SchemaTests(unittest.TestCase):
    def test_schema_is_valid_json_and_refs_resolve(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(schema["$id"], "https://alpha-wiki.local/contracts/repository-extraction.schema.json")
        defs = schema["$defs"]
        for key in ("extraction_spec", "extraction_receipt", "manifest_receipt", "artifact_receipt"):
            self.assertIn(key, defs)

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
        self.assertEqual(defs["extraction_receipt"]["properties"]["schema"]["const"], rex.SCHEMA_RECEIPT)
        self.assertEqual(defs["manifest_receipt"]["properties"]["schema"]["const"], rex.SCHEMA_MANIFEST)
        self.assertEqual(defs["artifact_receipt"]["properties"]["schema"]["const"], rex.SCHEMA_ARTIFACT)

    def test_spec_validation_rejects_unsafe_paths_and_unknown_fields(self) -> None:
        spec = _sample_spec()
        self.assertEqual(rex.validate_spec(spec)["repo_name"], "sample-component")
        for bad in ("../escape", "/absolute", "a/../b", "a\\b", "-leading"):
            with self.assertRaises(rex.ExtractionError):
                rex.validate_spec({**spec, "source_paths": [bad]})
        with self.assertRaises(rex.ExtractionError):
            rex.validate_spec({**spec, "unexpected": True})
        with self.assertRaises(rex.ExtractionError):
            rex.validate_spec({**spec, "repo_name": "Bad Name"})
        with self.assertRaises(rex.ExtractionError):
            rex.validate_spec({**spec, "branch": "-bad"})

    def test_load_fixture_spec_resolves_overlay_relative_to_spec(self) -> None:
        spec = rex.load_spec(FIXTURES / "sample-spec.json")
        self.assertEqual(spec["overlay_dir"], str(FIXTURES / "overlay"))
        self.assertEqual(spec["source_paths"], ["pkg", "docs"])


class ExtractionTests(unittest.TestCase):
    def test_extract_preserves_history_content_and_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _fixture_repo(base)
            head_before = _git(repo, "rev-parse", "HEAD")
            status_before = _git(repo, "status", "--porcelain")
            target = base / "candidate"
            receipt = rex.extract_candidate(repo, _sample_spec(), target, observed_at=OBSERVED)
            self.assertEqual(receipt["status"], "PASS", receipt)
            self.assertEqual(receipt["verdict"], "EXTRACTION_CANDIDATE_PRESERVED")
            self.assertTrue(receipt["history_preserved"])
            self.assertTrue(receipt["commit_messages_preserved"])
            self.assertTrue(receipt["source_unchanged"])
            self.assertTrue(receipt["candidate_refs_clean"])
            self.assertTrue(receipt["candidate_working_tree_clean"])
            self.assertTrue(receipt["candidate_old_source_commit_absent"])
            self.assertTrue(receipt["candidate_object_store_clean"])
            self.assertEqual(receipt["candidate_unreachable_object_count"], 0)
            self.assertEqual(_git(target, "fsck", "--unreachable", "--no-reflogs", "--no-progress"), "")
            self.assertEqual(receipt["source_commit_count"], 3)
            self.assertEqual(receipt["preserved_commit_count"], 3)
            self.assertEqual(receipt["candidate_commit_count"], 4)
            self.assertEqual(len(receipt["overlay_commits"]), 1)
            self.assertEqual(receipt["source_file_count"], 3)
            self.assertEqual(receipt["missing_source_files"], [])
            self.assertEqual(receipt["content_mismatches"], [])
            self.assertEqual(receipt["candidate_refs"], ["refs/heads/candidate/sample-component"])
            self.assertEqual(_git(repo, "rev-parse", "HEAD"), head_before)
            self.assertEqual(_git(repo, "status", "--porcelain"), status_before)
            self.assertTrue((target / "README.md").is_file())
            self.assertTrue((target / "pkg" / "a.py").is_file())
            self.assertFalse((target / "other" / "ignored.txt").exists())
            self.assertEqual(_git(target, "status", "--porcelain"), "")
            messages = _git(target, "log", "--reverse", "--format=%s").splitlines()
            self.assertEqual(messages[:3], ["feat: add package and docs", "feat: update package", "docs: update notes"])
            self.assertEqual(messages[3], "chore: add sample candidate overlay (fixture)")
            self.assertEqual(
                _git(target, "log", "--format=%s", "--", "pkg/a.py").splitlines(),
                ["feat: update package", "feat: add package and docs"],
            )
            # Required schema fields are present on a PASS receipt.
            schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
            required = set(schema["$defs"]["extraction_receipt"]["required"])
            self.assertTrue(required <= set(receipt), required - set(receipt))

    def test_relocation_layout_and_verify(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "source"
            _init_repo(repo)
            _commit(repo, "feat: add contract schemas", {"contracts/a.schema.json": '{"type": "object"}\n', "contracts/b.schema.json": '{"type": "array"}\n', "other/x.txt": "x\n"})
            _commit(repo, "docs: note schema", {"contracts/a.schema.json": '{"type": "object", "title": "A"}\n'})
            overlay = base / "overlay"
            overlay.mkdir()
            (overlay / "VERSION").write_text("1.0.0\n", encoding="utf-8")
            target = base / "candidate-contracts"
            spec = {
                "schema": "alphadev.repository-extraction-spec/1",
                "repo_name": "alphadev-contracts",
                "component": "contracts",
                "version": "1.0.0",
                "source_paths": ["contracts"],
                "branch": "candidate/alphadev-contracts",
                "overlay_dir": str(overlay),
                "overlay_commit_message": "chore: add schemas layout",
                "relocations": [{"from": "contracts", "to": "schemas"}],
            }
            receipt = rex.extract_candidate(repo, spec, target, observed_at=OBSERVED)
            self.assertEqual(receipt["status"], "PASS", receipt)
            self.assertEqual(len(receipt["relocated_files"]), 2)
            self.assertEqual(receipt["preserved_source_file_count"], 2)
            self.assertFalse((target / "contracts").exists())
            self.assertTrue((target / "schemas" / "a.schema.json").is_file())
            self.assertEqual((target / "VERSION").read_text(encoding="utf-8"), "1.0.0\n")
            verified = rex.verify_candidate(repo, target, spec, observed_at=OBSERVED)
            self.assertEqual(verified["status"], "PASS", verified)
            self.assertEqual(verified["verdict"], "CANDIDATE_VERIFIED")

    def test_flatten_subtree_to_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "source"
            _init_repo(repo)
            _commit(repo, "feat: add factory", {"factory/pyproject.toml": "[project]\nname='x'\n", "factory/src/x.py": "X = 1\n", "other/file.txt": "nope\n"})
            target = base / "candidate"
            spec = {
                "schema": "alphadev.repository-extraction-spec/1",
                "repo_name": "candidate-x",
                "source_paths": ["factory"],
                "branch": "candidate/candidate-x",
                "relocations": [{"from": "factory", "to": "."}],
            }
            receipt = rex.extract_candidate(repo, spec, target, observed_at=OBSERVED)
            self.assertEqual(receipt["status"], "PASS", receipt)
            self.assertTrue((target / "pyproject.toml").is_file())
            self.assertTrue((target / "src" / "x.py").is_file())
            self.assertEqual(receipt["overlay_commits"], [receipt["candidate_head_sha"]])

    def test_existing_target_and_overlay_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _fixture_repo(base)
            existing = base / "existing"
            existing.mkdir()
            receipt = rex.extract_candidate(repo, _sample_spec(), existing, observed_at=OBSERVED)
            self.assertEqual(receipt["status"], "NOT_RUN")
            self.assertEqual(receipt["reason"], "TARGET_ALREADY_EXISTS")

            overlay = base / "conflicting-overlay"
            (overlay / "pkg").mkdir(parents=True)
            (overlay / "pkg" / "a.py").write_text("VALUE = 99\n", encoding="utf-8")
            spec = _sample_spec(overlay_dir=str(overlay))
            target = base / "candidate-conflict"
            with self.assertRaises(rex.ExtractionError) as ctx:
                rex.extract_candidate(repo, spec, target, observed_at=OBSERVED)
            self.assertEqual(ctx.exception.code, "OVERLAY_FILE_CONFLICT")
            self.assertFalse(target.exists())

            allowed_spec = _sample_spec(overlay_dir=str(overlay), allow_overwrite=["pkg/a.py"])
            allowed_target = base / "candidate-allowed"
            allowed = rex.extract_candidate(repo, allowed_spec, allowed_target, observed_at=OBSERVED)
            self.assertEqual(allowed["status"], "PASS", allowed)
            self.assertEqual(allowed["overlay_modified_source_files"], ["pkg/a.py"])
            self.assertEqual((allowed_target / "pkg" / "a.py").read_text(encoding="utf-8"), "VALUE = 99\n")
            verified = rex.verify_candidate(repo, allowed_target, allowed_spec, observed_at=OBSERVED)
            self.assertEqual(verified["status"], "PASS", verified)

    def test_extraction_is_deterministic_for_fixed_observation_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _fixture_repo(base)
            first = rex.extract_candidate(repo, _sample_spec(), base / "first", observed_at=OBSERVED)
            second = rex.extract_candidate(repo, _sample_spec(), base / "second", observed_at=OBSERVED)
            self.assertEqual(first["status"], "PASS", first)
            self.assertEqual(first["candidate_head_sha"], second["candidate_head_sha"])
            self.assertEqual(first["overlay_commits"], second["overlay_commits"])

    def test_verify_detects_tampered_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _fixture_repo(base)
            target = base / "candidate"
            spec = _sample_spec()
            receipt = rex.extract_candidate(repo, spec, target, observed_at=OBSERVED)
            self.assertEqual(receipt["status"], "PASS")
            (target / "pkg" / "a.py").write_text("VALUE = 999\n", encoding="utf-8")
            dirty = rex.verify_candidate(repo, target, spec, observed_at=OBSERVED)
            self.assertEqual(dirty["status"], "FAIL")
            self.assertFalse(dirty["candidate_working_tree_clean"])
            _git(target, "add", "pkg/a.py")
            _git(target, "commit", "-q", "-m", "tamper")
            committed = rex.verify_candidate(repo, target, spec, observed_at=OBSERVED)
            self.assertEqual(committed["status"], "FAIL")
            self.assertEqual(committed["content_mismatches"][0]["path"], "pkg/a.py")

    def test_apply_overlay_commit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _fixture_repo(base)
            target = base / "candidate"
            rex.extract_candidate(repo, _sample_spec(), target, observed_at=OBSERVED)
            head_before = _git(target, "rev-parse", "HEAD")
            overlay = base / "second"
            (overlay / "manifests").mkdir(parents=True)
            (overlay / "manifests" / "wave.json").write_text('{"wave": 1}\n', encoding="utf-8")
            receipt = rex.apply_overlay(target, overlay, "chore: add release metadata", observed_at=OBSERVED)
            self.assertEqual(receipt["status"], "PASS", receipt)
            self.assertEqual(receipt["verdict"], "OVERLAY_COMMITTED")
            self.assertNotEqual(receipt["overlay_commit_sha"], head_before)
            self.assertEqual(_git(target, "rev-parse", "HEAD"), receipt["head_sha"])
            self.assertTrue((target / "manifests" / "wave.json").is_file())
            self.assertEqual(_git(target, "status", "--porcelain"), "")


class ArtifactTests(unittest.TestCase):
    def test_artifact_is_deterministic_and_commit_bound(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _fixture_repo(base)
            first_path = base / "artifacts" / "first.tar.gz"
            second_path = base / "artifacts" / "second.tar.gz"
            first = rex.build_artifact(repo, "HEAD", first_path, observed_at=OBSERVED)
            second = rex.build_artifact(repo, "HEAD", second_path, observed_at=OBSERVED)
            self.assertEqual(first["status"], "PASS", first)
            self.assertEqual(first["schema"], rex.SCHEMA_ARTIFACT)
            self.assertEqual(first["artifact_digest"], second["artifact_digest"])
            self.assertEqual(first_path.read_bytes(), second_path.read_bytes())
            self.assertTrue(first_path.read_bytes()[:2] == b"\x1f\x8b")
            self.assertIn("artifact_digest", first)
            self.assertRegex(first["artifact_digest"], rex.DIGEST_RE)
            _commit(repo, "feat: new commit", {"pkg/a.py": "VALUE = 3\n"})
            third = rex.build_artifact(repo, "HEAD", base / "artifacts" / "third.tar.gz", observed_at=OBSERVED)
            self.assertNotEqual(first["artifact_digest"], third["artifact_digest"])
            self.assertEqual(first["claims"]["published"], False)

    def test_cli_extract_verify_and_artifact_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _fixture_repo(base)
            spec_path = base / "spec.json"
            spec = _sample_spec()
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            target = base / "candidate"
            extract_proc = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.repo_extraction",
                    "extract",
                    "--repo-root",
                    str(repo),
                    "--spec",
                    str(spec_path),
                    "--target",
                    str(target),
                    "--observed-at",
                    OBSERVED,
                ],
                cwd=ROOT,
            )
            self.assertEqual(extract_proc.returncode, 0, extract_proc.stderr + extract_proc.stdout)
            extract_receipt = json.loads(extract_proc.stdout)
            self.assertEqual(extract_receipt["status"], "PASS")
            verify_proc = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.repo_extraction",
                    "verify",
                    "--repo-root",
                    str(repo),
                    "--spec",
                    str(spec_path),
                    "--target",
                    str(target),
                    "--observed-at",
                    OBSERVED,
                ],
                cwd=ROOT,
            )
            self.assertEqual(verify_proc.returncode, 0, verify_proc.stderr + verify_proc.stdout)
            artifact_path = base / "candidate.tar.gz"
            artifact_proc = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.repo_extraction",
                    "artifact",
                    "--repo",
                    str(target),
                    "--commit",
                    "HEAD",
                    "--artifact-path",
                    str(artifact_path),
                    "--observed-at",
                    OBSERVED,
                ],
                cwd=ROOT,
            )
            self.assertEqual(artifact_proc.returncode, 0, artifact_proc.stderr + artifact_proc.stdout)
            self.assertEqual(json.loads(artifact_proc.stdout)["status"], "PASS")
            bad_spec = base / "bad.json"
            bad_spec.write_text('{"repo_name": "Bad Name", "source_paths": ["x"]}', encoding="utf-8")
            bad_proc = _run(
                [
                    sys.executable,
                    "-m",
                    "tools.repo_extraction",
                    "extract",
                    "--repo-root",
                    str(repo),
                    "--spec",
                    str(bad_spec),
                    "--target",
                    str(base / "bad-target"),
                    "--observed-at",
                    OBSERVED,
                ],
                cwd=ROOT,
            )
            self.assertEqual(bad_proc.returncode, 2)
            self.assertEqual(json.loads(bad_proc.stdout)["status"], "NOT_RUN")

    def test_receipt_contains_no_environment_secret(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _fixture_repo(base)
            marker = "v6a03secretmarker" + "123"
            old = os.environ.get("ALPHADEV_TEST_SECRET")
            os.environ["ALPHADEV_TEST_SECRET"] = marker
            try:
                receipt = rex.extract_candidate(repo, _sample_spec(), base / "candidate", observed_at=OBSERVED)
            finally:
                if old is None:
                    os.environ.pop("ALPHADEV_TEST_SECRET", None)
                else:
                    os.environ["ALPHADEV_TEST_SECRET"] = old
            serialized = json.dumps(receipt)
            self.assertNotIn(marker, serialized)
            self.assertFalse(receipt["claims"]["remote_repository_created"])
            self.assertFalse(receipt["claims"]["remote_push_performed"])
            self.assertFalse(receipt["claims"]["platform_release_qualified"])

    def test_invalid_source_path_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _fixture_repo(base)
            spec = _sample_spec(source_paths=["does-not-exist"])
            receipt = rex.extract_candidate(repo, spec, base / "candidate", observed_at=OBSERVED)
            self.assertEqual(receipt["status"], "NOT_RUN")
            self.assertEqual(receipt["reason"], "SOURCE_PATH_EMPTY")


if __name__ == "__main__":
    unittest.main()
