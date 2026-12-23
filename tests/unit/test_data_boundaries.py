"""Tests for AD-01-DATA-BOUNDARIES static validator and disposable PostgreSQL replay."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import data_boundaries

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "data_boundaries"
APPROVED_TMP = Path("/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode")
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"},
    )
    return result.stdout.strip()


def _make_repo(tmp_path: Path, *, git_repo: bool = True) -> Path:
    repo = tmp_path / "repo"
    shutil.copytree(ROOT / "database", repo / "database")
    (repo / "contracts").mkdir(parents=True)
    shutil.copy2(
        ROOT / "contracts" / "data-ownership.schema.json",
        repo / "contracts" / "data-ownership.schema.json",
    )
    (repo / "docs" / "architecture").mkdir(parents=True)
    shutil.copy2(
        ROOT / "docs" / "architecture" / "AD-01-DATA-BOUNDARIES.md",
        repo / "docs" / "architecture" / "AD-01-DATA-BOUNDARIES.md",
    )
    if git_repo:
        _git(repo, "init", "-q")
        _git(repo, "config", "user.email", "data-boundaries@example.test")
        _git(repo, "config", "user.name", "Data Boundaries Test")
        _git(repo, "add", ".")
        _git(repo, "commit", "-q", "-m", "fixture baseline")
    return repo


def _codes(result: dict) -> set[str]:
    return {violation["code"] for violation in result["violations"]}


def _check(result: dict, check_id: str) -> dict:
    return next(check for check in result["checks"] if check["id"] == check_id)


def _append(path: Path, text: str) -> None:
    path.write_text(path.read_text(encoding="utf-8") + "\n" + text, encoding="utf-8")


def _load_ownership(repo: Path) -> dict:
    return json.loads((repo / "database" / "alphadev" / "ownership.json").read_text(encoding="utf-8"))


def _save_ownership(repo: Path, data: dict) -> None:
    (repo / "database" / "alphadev" / "ownership.json").write_text(
        json.dumps(data, indent=2) + "\n", encoding="utf-8"
    )


class DataBoundariesStaticTests(unittest.TestCase):
    def test_ownership_matrix_erd_and_contract_pass(self) -> None:
        result = data_boundaries.validate_repository(ROOT)
        self.assertEqual(result["status"], "PASS", result["violations"])
        self.assertTrue(all(check["status"] == "PASS" for check in result["checks"]))
        ownership = json.loads(
            (ROOT / "database" / "alphadev" / "ownership.json").read_text(encoding="utf-8")
        )
        schema = json.loads(
            (ROOT / "contracts" / "data-ownership.schema.json").read_text(encoding="utf-8")
        )
        self.assertEqual(data_boundaries.validate_json_schema(ownership, schema), [])
        self.assertEqual(tuple(ownership["module_order"]), data_boundaries.REQUIRED_MODULES)
        self.assertEqual(len(ownership["modules"]), 8)
        self.assertEqual(ownership["task_authority"]["system"], "X-PLAN")
        self.assertEqual(ownership["task_authority"]["writable_tables"], [])
        tables = {
            f"{module['schema']}.{table['name']}"
            for module in ownership["modules"]
            for table in module["tables"]
        }
        views = {
            f"{module['schema']}.{view['name']}"
            for module in ownership["modules"]
            for view in module["views"]
        }
        self.assertEqual(len(tables), 37)
        self.assertEqual(len(views), 15)
        self.assertIn("core.external_task_refs", tables)
        self.assertIn("integrations.ingestion_events", tables)
        self.assertIn("analytics.project_metrics", tables)
        readme = (ROOT / "database" / "alphadev" / "README.md").read_text(encoding="utf-8")
        self.assertIn("```mermaid", readme)
        self.assertIn("erDiagram", readme)
        for qualified in tables | views:
            self.assertIn(qualified, readme)
        for role in data_boundaries.MODULE_ROLES.values():
            self.assertIn(role, readme)
        self.assertEqual(result["evidence"]["role_count"], 8)
        self.assertEqual(result["evidence"]["table_count"], 37)
        self.assertEqual(result["evidence"]["view_count"], 15)

    def test_docs_erd_matrix_drift_is_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            readme = repo / "database" / "alphadev" / "README.md"
            readme.write_text(
                readme.read_text(encoding="utf-8").replace("integrations.ingestion_events", "ingestion_events_removed"),
                encoding="utf-8",
            )
            result = data_boundaries.validate_repository(repo)
            self.assertEqual(result["status"], "FAIL")
            self.assertIn("README_MISSING_OBJECT", _codes(result))
            self.assertEqual(_check(result, "docs.erd_matrix")["status"], "FAIL")

    def test_ownership_schema_rejects_incomplete_fixture_and_missing_module(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            shutil.copy2(
                FIXTURES / "invalid" / "ownership_minimal_incomplete.json",
                repo / "database" / "alphadev" / "ownership.json",
            )
            result = data_boundaries.validate_repository(repo)
            self.assertEqual(result["status"], "FAIL")
            self.assertIn("OWNERSHIP_SCHEMA_VIOLATION", _codes(result))
            self.assertEqual(_check(result, "contract.ownership_schema")["status"], "FAIL")

            repo2 = _make_repo(Path(tmp) / "second")
            ownership = _load_ownership(repo2)
            ownership["modules"] = [m for m in ownership["modules"] if m["name"] != "factory"]
            ownership["module_order"] = [m for m in ownership["module_order"] if m != "factory"]
            _save_ownership(repo2, ownership)
            result2 = data_boundaries.validate_repository(repo2)
            self.assertEqual(result2["status"], "FAIL")
            self.assertIn("OWNERSHIP_SCHEMA_VIOLATION", _codes(result2))
            self.assertIn("MISSING_MODULE", _codes(result2))

    def test_migration_order_duplicates_and_missing_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _make_repo(base / "dup")
            (repo / "database" / "alphadev" / "core" / "migrations" / "0001_dup.sql").write_text(
                (FIXTURES / "mutations" / "duplicate_prefix_0001_dup.sql").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            result = data_boundaries.validate_repository(repo)
            self.assertIn("DUPLICATE_MIGRATION_PREFIX", _codes(result))
            self.assertIn("UNLISTED_MIGRATION_FILE", _codes(result))
            self.assertEqual(_check(result, "migrations.naming_order")["status"], "FAIL")

            repo_extra = _make_repo(base / "extra")
            (repo_extra / "database" / "alphadev" / "core" / "migrations" / "0002_extra.sql").write_text(
                (FIXTURES / "mutations" / "unlisted_migration_0002_extra.sql").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            result_extra = data_boundaries.validate_repository(repo_extra)
            self.assertIn("UNLISTED_MIGRATION_FILE", _codes(result_extra))
            self.assertEqual(_check(result_extra, "migrations.naming_order")["status"], "FAIL")

            repo_gap = _make_repo(base / "gap")
            migrations = repo_gap / "database" / "alphadev" / "core" / "migrations"
            (migrations / "0001_init.sql").rename(migrations / "0002_init.sql")
            result_gap = data_boundaries.validate_repository(repo_gap)
            self.assertIn("NON_SEQUENTIAL_MIGRATION_PREFIXES", _codes(result_gap))
            self.assertIn("MISSING_MIGRATION_FILE", _codes(result_gap))

            repo_missing = _make_repo(base / "missing")
            (repo_missing / "database" / "alphadev" / "context" / "migrations" / "0001_init.sql").unlink()
            result_missing = data_boundaries.validate_repository(repo_missing)
            self.assertIn("MISSING_MIGRATION_FILE", _codes(result_missing))
            self.assertIn("MISSING_SQL_TABLE", _codes(result_missing))

            repo_dup_path = _make_repo(base / "duppath")
            ownership = _load_ownership(repo_dup_path)
            ownership["modules"][0]["migrations"].append(ownership["modules"][0]["migrations"][0])
            _save_ownership(repo_dup_path, ownership)
            result_dup_path = data_boundaries.validate_repository(repo_dup_path)
            self.assertIn("DUPLICATE_MIGRATION_PATH", _codes(result_dup_path))
            self.assertIn("OWNERSHIP_SCHEMA_VIOLATION", _codes(result_dup_path))

    def test_cross_module_write_and_grant_restrictions_are_rejected(self) -> None:
        cases = (
            ("cross_module_grant.sql", "grants", "CROSS_MODULE_WRITE_GRANT", "grants.least_privilege"),
            ("analytics_factory_write_grant.sql", "grants", "CROSS_MODULE_WRITE_GRANT", "grants.least_privilege"),
            ("analytics_base_read_grant.sql", "grants", "CROSS_MODULE_BASE_TABLE_READ_GRANT", "grants.least_privilege"),
            ("public_grant.sql", "grants", "PUBLIC_GRANT", "grants.least_privilege"),
            ("unqualified_ddl.sql", "core", "UNQUALIFIED_DDL_OBJECT", "cross_module.ownership"),
            ("cross_schema_write.sql", "core", "CROSS_SCHEMA_WRITE_STATEMENT", "cross_module.ownership"),
        )
        with tempfile.TemporaryDirectory() as tmp:
            for index, (fixture_name, target_kind, expected_code, expected_check) in enumerate(cases):
                repo = _make_repo(Path(tmp) / f"case-{index}")
                fixture_text = (FIXTURES / "mutations" / fixture_name).read_text(encoding="utf-8")
                if target_kind == "grants":
                    target = repo / "database" / "alphadev" / "grants" / "0001_module_grants.sql"
                else:
                    target = repo / "database" / "alphadev" / target_kind / "migrations" / "0001_init.sql"
                _append(target, fixture_text)
                result = data_boundaries.validate_repository(repo)
                with self.subTest(fixture=fixture_name):
                    self.assertEqual(result["status"], "FAIL")
                    self.assertIn(expected_code, _codes(result))
                    self.assertEqual(_check(result, expected_check)["status"], "FAIL")

    def test_missing_constraint_and_task_authority_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _make_repo(base / "unique")
            path = repo / "database" / "alphadev" / "integrations" / "migrations" / "0001_init.sql"
            text = path.read_text(encoding="utf-8")
            replaced = text.replace("    CONSTRAINT ingestion_events_dedupe UNIQUE (source_kind, source_event_id),\n", "")
            self.assertNotEqual(text, replaced)
            path.write_text(replaced, encoding="utf-8")
            result = data_boundaries.validate_repository(repo)
            self.assertIn("MISSING_IDEMPOTENCY_CONSTRAINT", _codes(result))
            self.assertIn("MISSING_UNIQUE_KEY", _codes(result))
            self.assertEqual(_check(result, "sql.idempotency_constraints")["status"], "FAIL")

            repo_quality = _make_repo(base / "qualityunique")
            qpath = repo_quality / "database" / "alphadev" / "quality" / "migrations" / "0001_init.sql"
            qtext = qpath.read_text(encoding="utf-8")
            qreplaced = qtext.replace("    CONSTRAINT quality_receipts_sha_unique UNIQUE (receipt_sha256)\n", "")
            self.assertNotEqual(qtext, qreplaced)
            qpath.write_text(qreplaced.rstrip().replace(",\n);", "\n);"), encoding="utf-8")
            result_q = data_boundaries.validate_repository(repo_quality)
            self.assertIn("MISSING_IDEMPOTENCY_CONSTRAINT", _codes(result_q))

            repo_deferred = _make_repo(base / "deferred")
            dpath = repo_deferred / "database" / "alphadev" / "quality" / "migrations" / "0001_init.sql"
            dpath.write_text(
                dpath.read_text(encoding="utf-8").replace("DEFERRABLE INITIALLY DEFERRED", "DEFERRABLE INITIALLY IMMEDIATE"),
                encoding="utf-8",
            )
            result_d = data_boundaries.validate_repository(repo_deferred)
            self.assertIn("MISSING_DEFERRED_ACCEPTANCE_TRIGGER", _codes(result_d))

            repo_task = _make_repo(base / "task")
            ownership = _load_ownership(repo_task)
            core_module = next(m for m in ownership["modules"] if m["name"] == "core")
            ext = next(t for t in core_module["tables"] if t["name"] == "external_task_refs")
            ext["columns"].insert(ext["columns"].index("identifier") + 1, "status")
            _save_ownership(repo_task, ownership)
            tpath = repo_task / "database" / "alphadev" / "core" / "migrations" / "0001_init.sql"
            tpath.write_text(
                tpath.read_text(encoding="utf-8").replace("    identifier text,\n", "    identifier text,\n    status text,\n"),
                encoding="utf-8",
            )
            result_task = data_boundaries.validate_repository(repo_task)
            self.assertIn("XPLAN_WRITABLE_STATE_COLUMNS", _codes(result_task))
            self.assertEqual(_check(result_task, "sql.xplan_task_authority")["status"], "FAIL")

    def test_secret_redaction_and_no_secret_material(self) -> None:
        result = data_boundaries.validate_repository(ROOT)
        self.assertEqual(_check(result, "security.no_secret_material")["status"], "PASS")
        scan_paths = sorted(
            path
            for pattern in ("**/*.sql", "**/*.json", "**/*.md")
            for path in (ROOT / "database" / "alphadev").glob(pattern)
        )
        scan_paths.extend([
            ROOT / "contracts" / "data-ownership.schema.json",
            ROOT / "docs" / "architecture" / "AD-01-DATA-BOUNDARIES.md",
        ])
        for path in scan_paths:
            text = path.read_text(encoding="utf-8")
            self.assertEqual(data_boundaries.redact_text(text), text, f"secret-like token in {path}")

        secret = "api_" + "key=" + "abc123456789"
        self.assertNotIn("abc123456789", data_boundaries.redact_text(secret))
        bearer = "Bear" + "er abcdefgh12345"
        self.assertNotIn("abcdefgh12345", data_boundaries.redact_text(bearer))
        private_key = "-----BEGIN " + "PRIVATE KEY-----\nabc\n-----END " + "PRIVATE KEY-----"
        self.assertIn("[REDACTED_PRIVATE_KEY]", data_boundaries.redact_text(private_key))
        sanitized = data_boundaries.sanitize_payload({"nested": [secret, {"note": bearer}]})
        self.assertNotIn("abc123456789", json.dumps(sanitized))
        self.assertNotIn("abcdefgh12345", json.dumps(sanitized))

        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            readme = repo / "database" / "alphadev" / "README.md"
            _append(readme, f"\nSynthetic leak: {secret}\n")
            result_leak = data_boundaries.validate_repository(repo)
            self.assertIn("SECRET_PATTERN_DETECTED", _codes(result_leak))
            self.assertEqual(_check(result_leak, "security.no_secret_material")["status"], "FAIL")

    def test_static_receipt_exact_sha_determinism_and_cli_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            head = _git(repo, "rev-parse", "HEAD")
            self.assertRegex(head, SHA40_RE)
            receipt = data_boundaries.build_receipt(repo)
            self.assertEqual(receipt["schema"], "alphadev.data-boundaries.receipt/v1")
            self.assertEqual(receipt["task_id"], "AD-01-DATA-BOUNDARIES")
            self.assertEqual(receipt["status"], "PASS")
            self.assertEqual(receipt["source_sha"], head)
            self.assertEqual(receipt["baseline_sha"], head)
            self.assertFalse(receipt["worktree_dirty"])
            self.assertRegex(receipt["observed_at_utc"], UTC_RE)
            self.assertEqual(receipt["violations"], [])
            self.assertEqual(receipt["summary"]["violations"], 0)
            self.assertEqual(data_boundaries.render_receipt_json(receipt), data_boundaries.render_receipt_json(receipt))
            first = data_boundaries.validate_repository(repo)
            second = data_boundaries.validate_repository(repo)
            self.assertEqual(first, second)

            baseline = "1" * 40
            receipt_baseline = data_boundaries.build_receipt(repo, baseline_sha=baseline)
            self.assertEqual(receipt_baseline["source_sha"], head)
            self.assertEqual(receipt_baseline["baseline_sha"], baseline)

            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                rc = data_boundaries.main(["validate", "--root", str(repo), "--format", "json"])
            self.assertEqual(rc, 0)
            parsed = json.loads(stdout.getvalue())
            self.assertEqual(parsed["status"], "PASS")
            self.assertEqual(parsed["source_sha"], head)

            broken = _make_repo(Path(tmp) / "broken")
            (broken / "database" / "alphadev" / "grants" / "0001_module_grants.sql").write_text(
                (broken / "database" / "alphadev" / "grants" / "0001_module_grants.sql").read_text(encoding="utf-8")
                + "\n" + (FIXTURES / "mutations" / "cross_module_grant.sql").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            with contextlib.redirect_stdout(io.StringIO()):
                rc_broken = data_boundaries.main(["validate", "--root", str(broken)])
            self.assertEqual(rc_broken, 1)

            no_git = _make_repo(Path(tmp) / "nogit", git_repo=False)
            receipt_no_git = data_boundaries.build_receipt(no_git)
            self.assertEqual(receipt_no_git["status"], "FAIL")
            self.assertIn("INVALID_SOURCE_SHA", _codes(receipt_no_git))
            with contextlib.redirect_stdout(io.StringIO()):
                rc_no_git = data_boundaries.main(["validate", "--root", str(no_git)])
            self.assertEqual(rc_no_git, 1)


class DataBoundariesReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.binaries_available = all(
            shutil.which(name) for name in ("initdb", "pg_ctl", "psql")
        )
        cls.approved_tmp_available = APPROVED_TMP.is_dir() and not APPROVED_TMP.is_symlink()
        cls.temp_root_ctx = None
        cls.temp_root: Path | None = None

    def setUp(self) -> None:
        if not self.binaries_available:
            self.skipTest("PostgreSQL local binaries initdb/pg_ctl/psql unavailable")
        if not self.approved_tmp_available:
            self.skipTest("approved temp directory unavailable")

    def _workdir(self) -> Path:
        # Use the approved temp directory for worktree copies as well.
        if self.temp_root is None:
            self.temp_root = Path(tempfile.mkdtemp(prefix="advdb-test-", dir=str(APPROVED_TMP)))
            type(self).temp_root_ctx = self.temp_root
        sub = Path(tempfile.mkdtemp(prefix="case-", dir=str(self.temp_root)))
        return sub

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.temp_root is not None and cls.temp_root.exists():
            shutil.rmtree(cls.temp_root, ignore_errors=True)

    def test_disposable_postgres_replay_pass(self) -> None:
        work = self._workdir()
        repo = _make_repo(work)
        head = _git(repo, "rev-parse", "HEAD")
        before = set(APPROVED_TMP.glob("advpg-*"))
        receipt = data_boundaries.build_receipt(repo, mode="replay", temp_root=APPROVED_TMP)
        after = set(APPROVED_TMP.glob("advpg-*"))
        self.assertEqual(after, before, "disposable cluster directory was not cleaned")
        self.assertEqual(receipt["status"], "PASS", receipt["violations"])
        self.assertEqual(receipt["violations"], [])
        self.assertEqual(receipt["source_sha"], head)
        self.assertEqual(receipt["baseline_sha"], head)
        self.assertEqual(receipt["summary"]["checks_total"], 21)
        self.assertTrue(all(check["status"] == "PASS" for check in receipt["checks"]))
        self.assertEqual(receipt["disposable_replay"]["status"], "PASS")
        self.assertTrue(receipt["disposable_replay"]["cleanup_removed"])
        self.assertFalse(receipt["disposable_replay"]["existing_server_used"])
        self.assertFalse(receipt["disposable_replay"]["network_listener"])
        self.assertIn("12 cross-module", _check(receipt, "replay.cross_module_write_denied")["detail"])
        self.assertIn("idempotency", _check(receipt, "replay.idempotent_upserts")["detail"])
        self.assertIn("failed at commit", _check(receipt, "replay.quality_deferred_constraint")["detail"])
        self.assertIn("0 mismatches", _check(receipt, "replay.read_model_consistency")["detail"])
        self.assertEqual(_check(receipt, "replay.cleanup")["status"], "PASS")
        rendered = data_boundaries.render_receipt_json(receipt)
        self.assertNotIn(str(APPROVED_TMP), rendered)
        self.assertNotIn("advpg-", rendered)
        self.assertEqual(data_boundaries.redact_text(rendered), rendered)

    def test_disposable_replay_failure_cleans_cluster(self) -> None:
        work = self._workdir()
        repo = _make_repo(work)
        migration = repo / "database" / "alphadev" / "core" / "migrations" / "0001_init.sql"
        _append(migration, (FIXTURES / "mutations" / "replay_failure.sql").read_text(encoding="utf-8"))
        before = set(APPROVED_TMP.glob("advpg-*"))
        result = data_boundaries.replay_disposable(repo, temp_root=APPROVED_TMP)
        after = set(APPROVED_TMP.glob("advpg-*"))
        self.assertEqual(after, before, "disposable cluster leaked after failure")
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(result["cleanup_removed"])
        self.assertEqual(_check(result, "replay.cleanup")["status"], "PASS")
        self.assertEqual(_check(result, "replay.apply_roles_migrations_grants")["status"], "FAIL")
        self.assertFalse(result["cleanup_removed"] is False)
        self.assertNotIn(str(APPROVED_TMP), json.dumps(result))

    def test_missing_postgres_binaries_returns_not_run(self) -> None:
        work = self._workdir()
        repo = _make_repo(work)
        with mock.patch("tools.data_boundaries.shutil.which", return_value=None):
            result = data_boundaries.replay_disposable(repo, temp_root=APPROVED_TMP)
            self.assertEqual(result["status"], "NOT_RUN")
            self.assertEqual(_check(result, "replay.postgres_binaries")["status"], "NOT_RUN")
            receipt = data_boundaries.build_receipt(repo, mode="replay", temp_root=APPROVED_TMP)
            self.assertEqual(receipt["status"], "NOT_RUN")
            self.assertNotEqual(receipt["status"], "PASS")
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                rc = data_boundaries.main(["replay", "--root", str(repo), "--temp-root", str(APPROVED_TMP)])
            self.assertEqual(rc, 2)
            self.assertIn("NOT_RUN", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
