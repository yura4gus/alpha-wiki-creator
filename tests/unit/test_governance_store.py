"""Tests for V6-A07 governance telemetry read-model persistence adapter."""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools import governance_data as gd
from tools import governance_store as gs

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "governance_telemetry"
APPROVED_TMP = Path("/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode")
PG_BINARIES = ("initdb", "pg_ctl", "psql")


def _clean_env() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    return env


class GovernanceStoreModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.model = gd.build_read_model([FIXTURE_DIR])

    def test_validate_digest_and_projection_status(self) -> None:
        self.assertEqual(gs.validate_model(self.model), [])
        self.assertEqual(self.model["schema"], gs.SCHEMA)
        first = gs.model_digest(self.model)
        second = gs.model_digest(json.loads(json.dumps(self.model)))
        self.assertRegex(first, r"^[0-9a-f]{64}$")
        self.assertEqual(first, second)
        self.assertEqual(gs.canonical_model_json(self.model), gs.canonical_model_json(json.loads(json.dumps(self.model))))
        self.assertEqual(gs.projection_status(self.model), "PARTIAL")
        self.assertEqual(gs.projection_status({"data_integrity": {"status": "OK"}}), "OK")
        self.assertEqual(gs.projection_status({"data_integrity": {"status": "UNKNOWN"}}), "UNKNOWN")
        self.assertEqual(gs.projection_status({"data_integrity": {"status": "UNEXPECTED"}}), "UNKNOWN")

        errors = gs.validate_model({"schema": "wrong"})
        self.assertTrue(errors)
        self.assertTrue(any("schema" in error for error in errors))
        bad = json.loads(json.dumps(self.model))
        bad["summary"]["projects"][0]["project_id"] = ""
        self.assertTrue(any("project_id" in error for error in gs.validate_model(bad)))
        with self.assertRaises(ValueError):
            gs.ingest_read_model(None, {"schema": "wrong"})  # type: ignore[arg-type]

    def test_project_metrics_preserve_unknown_not_zero_and_provenance(self) -> None:
        rows = gs.project_metric_rows(
            self.model,
            ["x2b"],
            project_id_map={"X2B": "x2b"},
        )
        self.assertTrue(rows)
        by_id = {row["metric_id"]: row for row in rows}
        self.assertEqual(len(by_id), len(rows))
        self.assertTrue(all(metric_id.startswith(gs.GOVERNANCE_METRIC_PREFIX) for metric_id in by_id))
        self.assertTrue(all(not any(token in metric_id for token in ("score", "rank", "leaderboard")) for metric_id in by_id))
        self.assertEqual(by_id["governance_entity_canon_refs"]["value_numeric"], 1)
        self.assertEqual(by_id["governance_entity_canon_refs"]["project_id"], "x2b")
        self.assertEqual(by_id["governance_coverage_branches_percent"]["value_numeric"], 40.0)
        self.assertEqual(by_id["governance_task_sessions"]["value_numeric"], 2)
        # Fixture agent_runs is null/UNKNOWN and must not be coerced to zero.
        self.assertEqual(by_id["governance_task_agent_runs"]["status"], "UNKNOWN")
        self.assertIsNone(by_id["governance_task_agent_runs"]["value_numeric"])
        self.assertTrue(
            all(
                row["source_sha"] == "2" * 40
                for row in rows
                if row["source_sha"] is not None
            )
        )
        self.assertTrue(all(row["computed_at"] == self.model["as_of"] for row in rows))

        self.assertEqual(gs.project_metric_rows(self.model, []), [])
        self.assertEqual(gs.project_metric_rows(self.model, ["other"], project_id_map={"X2B": "x2b"}), [])

        mapping, unregistered = gs.resolve_project_ids(
            self.model,
            [{"project_id": "x2b", "project_key": "X2B", "name": "X2B", "status": "ACTIVE"}],
        )
        self.assertEqual(mapping, {"X2B": "x2b"})
        self.assertEqual(unregistered, [])

        missing_mapping, missing_unregistered = gs.resolve_project_ids(
            self.model,
            [{"project_id": "other", "project_key": "OTHER", "name": "Other", "status": "ACTIVE"}],
        )
        self.assertEqual(missing_mapping, {})
        self.assertEqual(missing_unregistered, ["X2B"])

        provenance = gs.build_provenance(
            self.model,
            registered_projects=["x2b"],
            unregistered_projects=[],
            metric_ids=[row["metric_id"] for row in rows],
            project_id_mapping={"X2B": "x2b"},
        )
        self.assertEqual(provenance["schema"], gs.SCHEMA)
        self.assertEqual(provenance["model_digest"], gs.model_digest(self.model))
        self.assertEqual(provenance["source_ids"], [source["source_id"] for source in self.model["sources"]])
        self.assertEqual(provenance["entity_counts"], self.model["summary"]["entity_counts"])
        self.assertEqual(provenance["project_id_mapping"], {"X2B": "x2b"})

    def test_credential_sanitization(self) -> None:
        message = "psql failed password=super-secret postgresql://user:other-secret@host/db"
        sanitized = gs._sanitize(message)
        self.assertNotIn("super-secret", sanitized)
        self.assertNotIn("other-secret", sanitized)


class GovernanceStorePostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.binaries = {name: shutil.which(name) for name in PG_BINARIES}
        if not all(cls.binaries.values()):
            raise unittest.SkipTest("PostgreSQL local binaries initdb/pg_ctl/psql unavailable")
        if not APPROVED_TMP.is_dir() or APPROVED_TMP.is_symlink():
            raise unittest.SkipTest("approved temp directory unavailable")

        cls.cluster_dir = Path(tempfile.mkdtemp(prefix="advpg-", dir=str(APPROVED_TMP)))
        cls.data_dir = cls.cluster_dir / "d"
        cls.sock_dir = cls.cluster_dir / "s"
        cls.log_file = cls.cluster_dir / "p.log"
        cls.port = 55434
        cls.sock_dir.mkdir(mode=0o700)
        try:
            cls._run(
                [
                    str(cls.binaries["initdb"]),
                    "-D",
                    str(cls.data_dir),
                    "-U",
                    "bootstrap_superuser",
                    "--auth=trust",
                    "--no-sync",
                    "--encoding=UTF8",
                    "--locale=C",
                ]
            )
            config_lines = [
                "listen_addresses = ''",
                f"unix_socket_directories = '{str(cls.sock_dir).replace(chr(39), chr(39) + chr(39))}'",
                "unix_socket_permissions = 0700",
                f"port = {cls.port}",
                "ssl = off",
                "fsync = off",
                "synchronous_commit = off",
                "full_page_writes = off",
            ]
            with (cls.data_dir / "postgresql.conf").open("a", encoding="utf-8") as handle:
                handle.write("\n# advanced governance store test settings\n")
                handle.write("\n".join(config_lines) + "\n")
            cls._run(
                [
                    str(cls.binaries["pg_ctl"]),
                    "-D",
                    str(cls.data_dir),
                    "-l",
                    str(cls.log_file),
                    "-w",
                    "-t",
                    "30",
                    "start",
                ]
            )
            cls.psql_base = [
                str(cls.binaries["psql"]),
                "-X",
                "-q",
                "-w",
                "-v",
                "ON_ERROR_STOP=1",
                "-h",
                str(cls.sock_dir),
                "-p",
                str(cls.port),
                "-U",
                "bootstrap_superuser",
                "-d",
                "postgres",
            ]
            cls._apply_schema()
            cls._seed_projects()
            cls.client = gs.PsqlClient(
                host=str(cls.sock_dir),
                port=cls.port,
                user="bootstrap_superuser",
                dbname="postgres",
                role="alphadev_analytics",
                psql=str(cls.binaries["psql"]),
                timeout=30,
            )
            cls.model = gd.build_read_model([FIXTURE_DIR])
        except Exception:
            cls._teardown_cluster()
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        cls._teardown_cluster()

    @classmethod
    def _run(cls, argv: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            check=False,
            env=_clean_env(),
            timeout=60,
        )

    @classmethod
    def _psql(cls, sql: str, *, role: str | None = None) -> str:
        statement = f"SET ROLE {role};\n{sql}" if role else sql
        completed = subprocess.run(
            [*cls.psql_base, "-At"],
            input=statement,
            capture_output=True,
            text=True,
            check=False,
            env=_clean_env(),
            timeout=60,
        )
        if completed.returncode != 0:
            raise AssertionError(f"psql failed: {completed.stderr.strip()[:300]}")
        return completed.stdout

    @classmethod
    def _apply_schema(cls) -> None:
        base = REPO_ROOT / "database" / "alphadev"
        ownership = json.loads((base / "ownership.json").read_text(encoding="utf-8"))
        files: list[Path] = []
        for rel_path in ownership["roles"]["role_files"]:
            files.append(base / rel_path)
        for module_name in ownership["module_order"]:
            module = next(item for item in ownership["modules"] if item["name"] == module_name)
            for rel_path in module["migrations"]:
                files.append(base / rel_path)
        for rel_path in ownership["roles"]["grant_files"]:
            files.append(base / rel_path)
        for path in files:
            completed = subprocess.run(
                [*cls.psql_base, "--single-transaction", "-f", str(path)],
                capture_output=True,
                text=True,
                check=False,
                env=_clean_env(),
                timeout=60,
            )
            if completed.returncode != 0:
                raise AssertionError(f"failed applying {path}: {completed.stderr.strip()[:300]}")

    @classmethod
    def _seed_projects(cls) -> None:
        cls._psql(
            "INSERT INTO core.projects (project_id, project_key, name, status) "
            "VALUES ('x2b', 'X2B', 'X2B', 'ACTIVE');",
            role="alphadev_core",
        )

    @classmethod
    def _teardown_cluster(cls) -> None:
        data_dir = getattr(cls, "data_dir", None)
        cluster_dir = getattr(cls, "cluster_dir", None)
        if data_dir is not None and Path(data_dir).exists():
            subprocess.run(
                [
                    str(cls.binaries.get("pg_ctl") or "pg_ctl"),
                    "-D",
                    str(data_dir),
                    "-m",
                    "immediate",
                    "-w",
                    "-t",
                    "20",
                    "stop",
                ],
                capture_output=True,
                text=True,
                check=False,
                env=_clean_env(),
                timeout=30,
            )
        if cluster_dir is not None:
            shutil.rmtree(cluster_dir, ignore_errors=True)

    def setUp(self) -> None:
        self._psql("DELETE FROM analytics.project_metrics; DELETE FROM analytics.projection_state;")

    def _client_for_role(self, role: str) -> gs.PsqlClient:
        return dataclasses.replace(self.client, role=role)

    def test_disposable_postgres_idempotent_ingest_readback_and_consistency(self) -> None:
        model = self.model
        digest = gs.model_digest(model)
        expected_rows = gs.expected_metric_rows_for(
            model, ["x2b"], project_id_map={"X2B": "x2b"}
        )
        expected_metric_ids = sorted({row["metric_id"] for row in expected_rows})

        first = gs.ingest_read_model(self.client, model)
        second = gs.ingest_read_model(self.client, model)
        for receipt in (first, second):
            self.assertEqual(receipt["status"], "PASS")
            self.assertEqual(receipt["model_digest"], digest)
            self.assertEqual(receipt["projection_status"], "PARTIAL")
            self.assertEqual(receipt["metrics_upserted"], len(expected_rows))
            self.assertEqual(receipt["project_id_mapping"], {"X2B": "x2b"})
            self.assertEqual(receipt["unregistered_projects"], [])

        # Inserting the same model twice leaves exactly one projection row and
        # one row per (project_id, metric_id), with no duplicates.
        self.assertEqual(
            self._psql(
                "SELECT count(*) FROM analytics.projection_state "
                "WHERE projector_name = 'governance_telemetry';"
            ).strip(),
            "1",
        )
        self.assertEqual(
            self._psql(
                "SELECT count(*) FROM analytics.project_metrics "
                "WHERE metric_id LIKE 'governance\\_%' ESCAPE '\\';"
            ).strip(),
            str(len(expected_rows)),
        )
        self.assertEqual(
            self._psql(
                "SELECT count(DISTINCT (project_id, metric_id)) FROM analytics.project_metrics "
                "WHERE metric_id LIKE 'governance\\_%' ESCAPE '\\';"
            ).strip(),
            str(len(expected_rows)),
        )

        projection = gs.read_projection(self.client)
        self.assertIsNotNone(projection)
        assert projection is not None
        self.assertEqual(projection["projector_name"], "governance_telemetry")
        self.assertEqual(projection["status"], "PARTIAL")
        self.assertEqual(projection["watermark_at"], model["as_of"])
        self.assertEqual(projection["updated_at"], model["as_of"])
        self.assertEqual(projection["last_event_id"], digest)
        self.assertEqual(projection["model_digest"], digest)
        self.assertEqual(projection["model"], model)
        self.assertEqual(gs.model_digest(projection["model"]), digest)
        provenance = projection["provenance"]
        self.assertEqual(provenance["schema"], gs.SCHEMA)
        self.assertEqual(provenance["model_digest"], digest)
        self.assertEqual(provenance["as_of"], model["as_of"])
        self.assertEqual(provenance["filters"], model["filters"])
        self.assertEqual(provenance["data_integrity_status"], model["data_integrity"]["status"])
        self.assertEqual(provenance["source_ids"], [source["source_id"] for source in model["sources"]])
        self.assertEqual(provenance["entity_counts"], model["summary"]["entity_counts"])
        self.assertEqual(provenance["evidence_ref_count"], model["summary"]["evidence_ref_count"])
        self.assertEqual(provenance["evidence_refs"], model["summary"]["evidence_refs"])
        self.assertEqual(provenance["registered_projects"], ["x2b"])
        self.assertEqual(provenance["unregistered_projects"], [])
        self.assertEqual(provenance["project_id_mapping"], {"X2B": "x2b"})
        self.assertEqual(provenance["metric_ids"], expected_metric_ids)

        self.assertEqual(gs.read_model(self.client), model)
        self.assertEqual(gs.read_project_metrics(self.client, "X2B"), expected_rows)
        self.assertEqual(gs.read_project_metrics(self.client, "x2b"), expected_rows)
        self.assertEqual(gs.read_summary(self.client), model["summary"])
        self.assertEqual(gs.read_summary(self.client, "X2B"), model["summary"]["projects"][0])
        self.assertEqual(gs.read_summary(self.client, "x2b"), model["summary"]["projects"][0])
        self.assertIsNone(gs.read_summary(self.client, "missing-project"))

        self.assertEqual(gs.verify_read_model_consistency(self.client)["status"], "PASS")

        # Existing analytics projection-view consistency remains intact for its
        # four project metrics and does not conflict with governance metrics.
        self.client.execute("SELECT analytics.refresh_project_metrics('x2b');")
        self.assertEqual(
            self._psql(
                "SELECT count(*) FROM analytics.v_project_metric_consistency "
                "WHERE consistency <> 'OK';",
                role="alphadev_analytics",
            ).strip(),
            "0",
        )
        self.assertEqual(
            self._psql(
                "SELECT count(*) FROM analytics.project_metrics WHERE metric_id LIKE 'governance\\_%' ESCAPE '\\';"
            ).strip(),
            str(len(expected_rows)),
        )
        after_refresh = gs.read_projection(self.client)
        self.assertEqual(after_refresh["provenance"], provenance)
        self.assertEqual(gs.read_project_metrics(self.client, "X2B"), expected_rows)
        self.assertEqual(gs.verify_read_model_consistency(self.client)["status"], "PASS")

    def test_unregistered_project_and_invalid_model_do_not_fabricate_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            artifact = Path(tmp) / "zeta.json"
            artifact.write_text(
                json.dumps(
                    {
                        "schema": "custom.governance-receipt/v1",
                        "source_id": "zeta-source",
                        "project": "Zeta Project",
                        "observed_at_utc": "2026-12-24T01:00:00Z",
                        "source_sha": "3" * 40,
                        "candidate_sha": "4" * 40,
                        "evidence": [{"kind": "receipt", "reference": "evidence/zeta.json"}],
                    }
                ),
                encoding="utf-8",
            )
            model = gd.build_read_model([artifact])
        self.assertEqual(gs.validate_model(model), [])
        receipt = gs.ingest_read_model(self.client, model)
        self.assertEqual(receipt["status"], "PASS")
        self.assertEqual(receipt["metrics_upserted"], 0)
        self.assertEqual(receipt["unregistered_projects"], ["Zeta Project"])
        self.assertEqual(gs.read_model(self.client), model)
        self.assertEqual(gs.read_project_metrics(self.client, "Zeta Project"), [])
        self.assertEqual(
            self._psql("SELECT count(*) FROM analytics.project_metrics;").strip(),
            "0",
        )
        projection = gs.read_projection(self.client)
        self.assertIsNotNone(projection)
        assert projection is not None
        self.assertEqual(projection["provenance"]["unregistered_projects"], ["Zeta Project"])
        self.assertEqual(gs.verify_read_model_consistency(self.client)["status"], "PASS")

        before = self._psql("SELECT last_event_id FROM analytics.projection_state;").strip()
        with self.assertRaises(ValueError):
            gs.ingest_read_model(self.client, {"schema": "alphadev.governance-telemetry/1"})
        self.assertEqual(
            self._psql("SELECT last_event_id FROM analytics.projection_state;").strip(),
            before,
        )

    def test_cross_module_write_denial_and_least_privilege_reads(self) -> None:
        self.assertEqual(gs.ingest_read_model(self.client, self.model)["status"], "PASS")
        before_projection = self._psql(
            "SELECT count(*) FROM analytics.projection_state;"
        ).strip()
        before_metrics = self._psql("SELECT count(*) FROM analytics.project_metrics;").strip()

        denied = (
            ("alphadev_core", "INSERT INTO analytics.projection_state (projector_name, status) VALUES ('denied', 'UNKNOWN');"),
            (
                "alphadev_core",
                "INSERT INTO analytics.project_metrics (project_id, metric_id, status, definition) "
                "VALUES ('x2b', 'denied_metric', 'UNKNOWN', 'denied');",
            ),
            (
                "alphadev_governance",
                "UPDATE analytics.projection_state SET status = 'ERROR' WHERE projector_name = 'governance_telemetry';",
            ),
            ("alphadev_factory", "DELETE FROM analytics.project_metrics;"),
            (
                "alphadev_analytics",
                "INSERT INTO governance.checks (check_id, check_key, status, source_sha) "
                "VALUES ('denied-check', 'denied-check', 'PASS', 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa');",
            ),
            (
                "alphadev_analytics",
                "UPDATE quality.quality_receipts SET overall_verdict = 'REWORK';",
            ),
            ("alphadev_analytics", "SELECT count(*) FROM core.projects;"),
        )
        for role, sql in denied:
            with self.subTest(role=role, sql=sql[:60]):
                client = self._client_for_role(role)
                with self.assertRaises(gs.PsqlExecutionError) as ctx:
                    client.execute(sql)
                self.assertIn("permission denied", str(ctx.exception).lower())

        allowed_client = self._client_for_role("alphadev_analytics")
        self.assertEqual(
            allowed_client.execute("SELECT count(*) FROM core.v_analytics_projects;", read_only=True).strip(),
            "1",
        )
        self.assertEqual(
            allowed_client.execute("SELECT count(*) FROM governance.v_analytics_canons;", read_only=True).strip(),
            "0",
        )
        self.assertEqual(
            allowed_client.execute(
                "SELECT count(*) FROM analytics.projection_state;", read_only=True
            ).strip(),
            "1",
        )
        self.assertEqual(
            self._psql("SELECT count(*) FROM analytics.projection_state;").strip(),
            before_projection,
        )
        self.assertEqual(
            self._psql("SELECT count(*) FROM analytics.project_metrics;").strip(),
            before_metrics,
        )


if __name__ == "__main__":
    unittest.main()
