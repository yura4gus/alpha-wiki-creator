"""Tests for AD-01-DB database governance validator (stdlib-only)."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import database_governance as dg

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "database_governance"
SCHEMA_PATH = ROOT / "contracts" / "database-governance.schema.json"
NOW = "2026-12-24T00:00:00Z"


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_json(path: Path, data: object) -> None:
    _write(path, json.dumps(data, indent=2, sort_keys=True) + "\n")


def _git(repo: Path, *args: str, env_extra: dict | None = None) -> str:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", **(env_extra or {})}
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True, capture_output=True, text=True, env=env,
    )
    return result.stdout.strip()


def _make_git_repo(repo: Path, files: dict[str, str], message: str) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "db-governance-test@example.test")
    _git(repo, "config", "user.name", "DB Governance Test")
    for name, content in files.items():
        _write(repo / name, content)
        _git(repo, "add", name)
    env = {"GIT_AUTHOR_DATE": "2026-12-20T10:00:00+00:00", "GIT_COMMITTER_DATE": "2026-12-20T10:00:00+00:00"}
    _git(repo, "commit", "-q", "-m", message, env_extra=env)
    return _git(repo, "rev-parse", "HEAD")


def _assert_receipt_matches_contract(test: unittest.TestCase, receipt: dict, schema: dict) -> None:
    receipt_schema = schema["$defs"]["receipt"]
    test.assertEqual(set(receipt), set(receipt_schema["properties"]))
    test.assertTrue(set(receipt_schema["required"]) <= set(receipt))
    test.assertEqual(receipt["schema"], dg.RECEIPT_SCHEMA)
    test.assertEqual(receipt["kind"], "receipt")
    test.assertIn(receipt["status"], ("PASS", "FAIL", "PARTIAL", "BLOCKED", "NOT_RUN", "UNKNOWN"))
    test.assertEqual(set(receipt["scope"]), set(receipt_schema["properties"]["scope"]["properties"]))
    test.assertEqual(set(receipt["live_inspection"]), set(schema["$defs"]["live_inspection"]["properties"]))
    test.assertEqual(set(receipt["migration_validation"]), set(schema["$defs"]["migration_validation"]["properties"]))
    test.assertEqual(set(receipt["upgrade_compatibility"]), set(schema["$defs"]["upgrade_compatibility"]["properties"]))
    test.assertEqual(set(receipt["catalog_fingerprint"]), set(receipt_schema["properties"]["catalog_fingerprint"]["properties"]))
    for key in ("expected", "reproduced", "observed"):
        test.assertEqual(set(receipt["catalogs"][key]), set(schema["$defs"]["catalog_state"]["properties"]))
    for entry in receipt["registry"]:
        test.assertEqual(set(entry), set(schema["$defs"]["registry_entry"]["properties"]))
    for violation in receipt["violations"]:
        test.assertEqual(set(violation), set(schema["$defs"]["violation"]["properties"]))
        test.assertIn(violation["severity"], ("CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"))
    for item in receipt["evidence"]:
        test.assertEqual(set(item), {"kind", "reference", "sha256"})
    test.assertTrue(receipt["evidence"])
    test.assertEqual(receipt["live_inspection"]["credentials_stored"], False)
    test.assertEqual(receipt["scope"]["live_db_mutated"], False)
    test.assertEqual(receipt["scope"]["financial_rules_are_policy_only"], True)


class TestDatabaseGovernance(unittest.TestCase):
    def test_schema_contract_and_profiles(self):
        schema = _read_json(SCHEMA_PATH)
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertIn("profile", schema["$defs"])
        self.assertIn("receipt", schema["$defs"])
        self.assertEqual(schema["$defs"]["schema_id"]["const"], "alphadev.database-governance/1")
        profile_props = set(schema["$defs"]["profile"]["properties"])
        self.assertTrue({"migration_rules", "catalog", "checks", "compatibility",
                         "financial_controls", "evidence_policy"} <= profile_props)
        self.assertIn("destructive_change", schema["$defs"]["migration_rules"]["properties"])
        controls = schema["$defs"]["financial_controls"]["required"]
        for concept in ("ledger_invariants", "idempotent_operations", "atomic_postings",
                        "balance_hold_integrity", "writer_guard", "tenant_isolation",
                        "protected_release_compatibility"):
            self.assertIn(concept, controls)

        generic = dg.get_profile("generic-postgres")
        financial = dg.get_profile("financial-postgres")
        for profile in (generic, financial):
            self.assertEqual(dg.validate_profile(profile), [])
            self.assertEqual(set(profile), profile_props)
            self.assertEqual(profile["schema"], dg.PROFILE_SCHEMA)
            self.assertEqual(profile["kind"], "profile")
            self.assertEqual(profile["scope"], {"profile_only": True, "claims_live_verification": False})
        self.assertIsNone(generic["financial_controls"])
        self.assertIsNotNone(financial["financial_controls"])
        for concept, control in financial["financial_controls"].items():
            self.assertIs(control["policy_only"], True)
            self.assertIs(control["x2b_verification_claimed"], False)
            self.assertTrue(control["enforced_by"])
        self.assertEqual(financial["financial_controls"]["protected_release_compatibility"]["rollback_policy"],
                         "forward_repair_or_same_schema_feature_off")
        self.assertIs(financial["financial_controls"]["protected_release_compatibility"]["allow_destructive_rollback"], False)
        self.assertTrue(financial["checks"]["critical_constraints"])
        self.assertTrue(financial["checks"]["critical_indexes"])
        self.assertTrue(financial["checks"]["critical_functions"])
        self.assertTrue(financial["checks"]["forbidden_grants"])

        # Profiles are deep-copied; callers cannot mutate the built-in template.
        generic["checks"]["require_primary_key"].append({"table": "public.polluted"})
        self.assertEqual(dg.get_profile("generic-postgres")["checks"]["require_primary_key"], [])
        self.assertEqual(dg.get_profile("financial-postgres")["checks"]["require_primary_key"],
                         financial["checks"]["require_primary_key"])

    def test_clean_migration_replay_pass(self):
        schema = _read_json(SCHEMA_PATH)
        for kind, profile in (("generic", "generic-postgres"), ("financial", "financial-postgres")):
            discovery = dg.discover_migrations(FIXTURES / kind / "migrations")
            self.assertEqual(discovery.violations, [])
            self.assertEqual([m.version for m in discovery.migrations], [1, 2])
            receipt = dg.replay_migrations(
                FIXTURES / kind / "migrations", profile,
                schema_version="2", observed_at=NOW,
            )
            _assert_receipt_matches_contract(self, receipt, schema)
            self.assertEqual(receipt["status"], "PASS")
            self.assertEqual(receipt["verdict"], "PASS")
            self.assertEqual(receipt["violations"], [])
            self.assertEqual(receipt["migration_validation"]["status"], "PASS")
            self.assertEqual(receipt["migration_validation"]["execution_mode"], "static_analysis_only")
            self.assertIs(receipt["migration_validation"]["live_execution_performed"], False)
            self.assertEqual(receipt["migration_validation"]["sequence"],
                             {"contiguous": True, "duplicates": [], "gaps": [], "out_of_order": []})
            self.assertEqual(receipt["scope"]["mode"], "static_analysis_only")
            self.assertEqual(receipt["live_inspection"]["status"], "NOT_RUN")
            self.assertEqual(receipt["catalogs"]["observed"]["status"], "NOT_RUN")
            self.assertEqual(receipt["catalogs"]["expected"]["schema_version"], "2")
            self.assertRegex(receipt["catalogs"]["expected"]["fingerprint"], r"^[0-9a-f]{64}$")
            self.assertEqual([entry["version"] for entry in receipt["registry"]], [1, 2])
            for entry in receipt["registry"]:
                self.assertEqual(entry["affected_api_contracts"], ["UNRESOLVED"])
                self.assertEqual(entry["affected_tasks"], ["UNRESOLVED"])
                self.assertEqual(entry["affected_agents"], ["UNRESOLVED"])
                self.assertEqual(entry["commit_sha"], "UNRESOLVED")
                self.assertEqual(len(entry["source_sha"]), 40)
                self.assertEqual(len(entry["content_sha256"]), 64)

        financial = dg.replay_migrations(
            FIXTURES / "financial" / "migrations", "financial-postgres",
            schema_version="2", observed_at=NOW,
        )
        self.assertEqual(financial["catalogs"]["expected"]["table_count"], 4)
        self.assertEqual(financial["catalogs"]["expected"]["function_count"], 2)
        self.assertEqual(financial["catalogs"]["expected"]["trigger_count"], 2)
        self.assertEqual(financial["catalogs"]["expected"]["grant_count"], 2)
        self.assertEqual(financial["catalogs"]["expected"]["index_count"], 2)
        all_checks = {item["id"]: item["status"] for item in financial["checks"]}
        self.assertEqual(all_checks["migration_sequence"], "PASS")
        self.assertEqual(all_checks["transaction_wrappers"], "PASS")
        self.assertEqual(all_checks["destructive_change"], "PASS")
        self.assertEqual(all_checks["critical_checks"], "PASS")
        self.assertEqual(all_checks["upgrade_compatibility"], "NOT_RUN")

    def test_manifest_catalog_comparison_pass(self):
        schema = _read_json(SCHEMA_PATH)
        for kind, profile in (("generic", "generic-postgres"), ("financial", "financial-postgres")):
            receipt = dg.evaluate_governance(
                profile,
                manifest_path=FIXTURES / kind / "manifest.json",
                reproduced_catalog=FIXTURES / kind / "catalogs" / "reproduced.json",
                observed_catalog=FIXTURES / kind / "catalogs" / "observed.json",
                observed_at=NOW,
            )
            _assert_receipt_matches_contract(self, receipt, schema)
            self.assertEqual(receipt["status"], "PASS")
            self.assertEqual(receipt["violations"], [])
            self.assertEqual(receipt["migration_validation"]["target_revision"], "0002")
            self.assertEqual(receipt["migration_validation"]["schema_version"], "2")
            self.assertEqual(receipt["catalog_fingerprint"]["match"],
                             {"expected_reproduced": True, "expected_observed": True,
                              "reproduced_observed": True})
            self.assertEqual(receipt["catalogs"]["expected"]["source"], "sql_migrations")
            self.assertEqual(receipt["catalogs"]["reproduced"]["source"], "reproduced_snapshot")
            self.assertEqual(receipt["catalogs"]["observed"]["source"], "observed_snapshot")
            first, second = receipt["registry"]
            self.assertEqual(first["affected_api_contracts"], ["UNRESOLVED"])
            expected_api = "api.accounts.v1" if kind == "generic" else "api.ledger.posting.v1"
            self.assertEqual(second["affected_api_contracts"], [expected_api])
            self.assertEqual(second["affected_tasks"], ["AD-01-DB"])
            self.assertEqual(second["affected_agents"], ["alpha-wiki-agent"])
            self.assertEqual(second["evidence_ref"], f"fixture:{kind}:manifest-second-migration")
            self.assertEqual(receipt["scope"]["mode"], "catalog_snapshot")

    def test_catalog_fingerprint_deterministic_and_normalized(self):
        generic = dg.normalize_catalog(FIXTURES / "generic" / "catalogs" / "observed.json")
        fp1 = dg.catalog_fingerprint(generic)
        fp2 = dg.catalog_fingerprint(FIXTURES / "generic" / "catalogs" / "observed.json")
        self.assertEqual(fp1, fp2)
        self.assertRegex(fp1, r"^[0-9a-f]{64}$")
        table = generic["tables"]["public.accounts"]
        reordered = {
            "tables": [{
                "name": "public.accounts",
                "columns": list(table["columns"]),
                "constraints": list(reversed(table["constraints"])),
                "indexes": list(table["indexes"]),
                "rls_enabled": False,
            }],
            "functions": [],
            "grants": [],
            "schema_version": "2",
        }
        # Reversing table/constraint lists and dropping metadata must not change the canonical fingerprint.
        self.assertEqual(dg.catalog_fingerprint(reordered), fp1)
        self.assertEqual(dg.catalog_counts(generic),
                         {"table_count": 1, "constraint_count": 2, "index_count": 1,
                          "function_count": 0, "trigger_count": 0, "grant_count": 0})
        mutated = dg.normalize_catalog(generic)
        mutated["tables"]["public.accounts"]["constraints"] = [
            c for c in mutated["tables"]["public.accounts"]["constraints"]
            if c["name"] != "accounts_status_check"
        ]
        self.assertNotEqual(dg.catalog_fingerprint(mutated), fp1)

        # X2B-style exported objects list normalizes into the same canonical catalog model.
        objects_export = {
            "schema_version": "1",
            "objects": [
                {"kind": "relation", "name": "accounts", "definition": {"kind": "r"}},
                {"kind": "column", "name": "accounts.id",
                 "definition": {"position": 1, "type": "text", "not_null": True}},
                {"kind": "column", "name": "accounts.tenant_id",
                 "definition": {"position": 2, "type": "text", "not_null": True}},
                {"kind": "constraint", "name": "accounts.accounts_pkey",
                 "definition": {"definition": "PRIMARY KEY (id)"}},
                {"kind": "constraint", "name": "accounts.accounts_balance_check",
                 "definition": {"definition": "CHECK ((balance_minor >= 0))"}},
            ],
        }
        normalized_export = dg.normalize_catalog(objects_export)
        self.assertIn("public.accounts", normalized_export["tables"])
        columns = normalized_export["tables"]["public.accounts"]["columns"]
        self.assertEqual([c["name"] for c in columns], ["id", "tenant_id"])
        self.assertTrue(columns[0]["not_null"])
        constraints = {c["name"]: c for c in normalized_export["tables"]["public.accounts"]["constraints"]}
        self.assertEqual(constraints["accounts_pkey"]["kind"], "primary_key")
        self.assertEqual(constraints["accounts_pkey"]["columns"], ["id"])
        self.assertEqual(constraints["accounts_balance_check"]["kind"], "check")
        self.assertEqual(dg.catalog_fingerprint(normalized_export),
                         dg.catalog_fingerprint(dg.normalize_catalog(normalized_export)))

    def test_deliberate_schema_drift_detected(self):
        schema = _read_json(SCHEMA_PATH)
        observed = dg.normalize_catalog(FIXTURES / "generic" / "catalogs" / "observed.json")
        observed["tables"]["public.accounts"]["columns"][0]["type"] = "integer"
        receipt = dg.evaluate_governance(
            "generic-postgres",
            migrations_dir=FIXTURES / "generic" / "migrations",
            observed_catalog=observed, schema_version="2", observed_at=NOW,
        )
        _assert_receipt_matches_contract(self, receipt, schema)
        self.assertEqual(receipt["status"], "FAIL")
        self.assertEqual(receipt["catalogs"]["observed"]["status"], "FAIL")
        codes = {v["code"] for v in receipt["violations"]}
        self.assertIn("SCHEMA_DRIFT_COLUMN_TYPE", codes)
        edge = next(v for v in receipt["violations"] if v["code"] == "SCHEMA_DRIFT_COLUMN_TYPE")
        self.assertEqual(edge["path"], "observed")
        self.assertEqual(edge["rule"], "comparison.expected_vs_observed.columns")

        version_drift = dg.normalize_catalog(FIXTURES / "generic" / "catalogs" / "observed.json")
        version_drift["schema_version"] = "3"
        receipt_v = dg.evaluate_governance(
            "generic-postgres", migrations_dir=FIXTURES / "generic" / "migrations",
            observed_catalog=version_drift, schema_version="2", observed_at=NOW,
        )
        self.assertEqual(receipt_v["status"], "FAIL")
        self.assertIn("CATALOG_SCHEMA_VERSION_MISMATCH", {v["code"] for v in receipt_v["violations"]})

        grant_drift = dg.normalize_catalog(FIXTURES / "generic" / "catalogs" / "observed.json")
        grant_drift["grants"].append({
            "role": "app_user", "object_type": "table",
            "object": "public.accounts", "privileges": ["INSERT"],
        })
        receipt_g = dg.evaluate_governance(
            "generic-postgres", migrations_dir=FIXTURES / "generic" / "migrations",
            observed_catalog=grant_drift, schema_version="2", observed_at=NOW,
        )
        self.assertEqual(receipt_g["status"], "FAIL")
        self.assertIn("SCHEMA_DRIFT_GRANT_UNEXPECTED", {v["code"] for v in receipt_g["violations"]})

        financial_grant = dg.normalize_catalog(FIXTURES / "financial" / "catalogs" / "observed.json")
        for grant in financial_grant["grants"]:
            if grant["role"] == "x2b_financial_app" and grant["object"] == "public.ledger_postings":
                grant["privileges"] = sorted(set(grant["privileges"]) | {"INSERT"})
        receipt_fg = dg.evaluate_governance(
            "financial-postgres", migrations_dir=FIXTURES / "financial" / "migrations",
            observed_catalog=financial_grant, schema_version="2", observed_at=NOW,
        )
        self.assertEqual(receipt_fg["status"], "FAIL")
        fg_codes = {v["code"] for v in receipt_fg["violations"]}
        self.assertIn("SCHEMA_DRIFT_GRANT_EXCESSIVE", fg_codes)
        self.assertIn("CRITICAL_GRANT_FORBIDDEN", fg_codes)

        reproduced_drift = dg.normalize_catalog(FIXTURES / "generic" / "catalogs" / "reproduced.json")
        reproduced_drift["tables"]["public.accounts"]["indexes"] = []
        receipt_r = dg.evaluate_governance(
            "generic-postgres", migrations_dir=FIXTURES / "generic" / "migrations",
            reproduced_catalog=reproduced_drift, schema_version="2", observed_at=NOW,
        )
        self.assertEqual(receipt_r["status"], "FAIL")
        self.assertEqual(receipt_r["catalogs"]["reproduced"]["status"], "FAIL")
        self.assertIn("SCHEMA_DRIFT_INDEX_MISSING", {v["code"] for v in receipt_r["violations"]})

    def test_missing_critical_constraint_index_function_detected(self):
        observed = dg.normalize_catalog(FIXTURES / "financial" / "catalogs" / "observed.json")
        postings = observed["tables"]["public.ledger_postings"]
        postings["constraints"] = [
            c for c in postings["constraints"] if c["name"] != "ledger_postings_amount_positive"
        ]
        postings["indexes"] = []
        observed["functions"].pop("public.x2b_post_ledger(text,text,text,bigint)", None)
        receipt = dg.evaluate_governance(
            "financial-postgres",
            migrations_dir=FIXTURES / "financial" / "migrations",
            observed_catalog=observed, schema_version="2", observed_at=NOW,
        )
        self.assertEqual(receipt["status"], "FAIL")
        codes = {v["code"] for v in receipt["violations"]}
        self.assertIn("CRITICAL_CONSTRAINT_MISSING", codes)
        self.assertIn("CRITICAL_INDEX_MISSING", codes)
        self.assertIn("CRITICAL_FUNCTION_MISSING", codes)
        critical_check = next(c for c in receipt["checks"] if c["id"] == "critical_checks")
        self.assertEqual(critical_check["status"], "FAIL")
        self.assertGreaterEqual(critical_check["violations"], 3)

        # Missing critical constraint in the candidate SQL itself is rejected statically.
        with tempfile.TemporaryDirectory() as td:
            mig = Path(td) / "migrations"
            mig.mkdir()
            core = (FIXTURES / "financial" / "migrations" / "0001_ledger_core.sql").read_text(encoding="utf-8")
            core = core.replace("CONSTRAINT ledger_postings_amount_positive CHECK (amount_minor > 0),", "")
            _write(mig / "0001_ledger_core.sql", core)
            _write(mig / "0002_add_hold_expiry.sql",
                   (FIXTURES / "financial" / "migrations" / "0002_add_hold_expiry.sql").read_text(encoding="utf-8"))
            static = dg.replay_migrations(mig, "financial-postgres", schema_version="2", observed_at=NOW)
            self.assertEqual(static["status"], "FAIL")
            self.assertIn("CRITICAL_CONSTRAINT_MISSING", {v["code"] for v in static["violations"]})

    def test_missing_structural_checks_configured(self):
        with tempfile.TemporaryDirectory() as td:
            mig = Path(td) / "migrations"
            mig.mkdir()
            _write(mig / "0001_bad.sql",
                   "BEGIN;\nCREATE TABLE public.bad (id text, note text);\nCOMMIT;\n")
            default_receipt = dg.replay_migrations(mig, "generic-postgres", observed_at=NOW)
            self.assertEqual(default_receipt["status"], "PASS")
            profile = dg.get_profile("generic-postgres")
            profile["checks"]["require_primary_key"] = [{"table": "public.bad"}]
            profile["checks"]["require_not_null"] = [{"table": "public.bad", "column": "id"}]
            profile["checks"]["require_unique"] = [{"table": "public.bad", "columns": ["id"]}]
            profile["checks"]["require_check"] = [{"table": "public.bad", "columns": ["note"]}]
            profile["checks"]["require_foreign_key"] = [{"table": "public.bad", "column": "id"}]
            receipt = dg.replay_migrations(mig, profile, observed_at=NOW)
            self.assertEqual(receipt["status"], "FAIL")
            codes = {v["code"] for v in receipt["violations"]}
            self.assertEqual(codes, {
                "MISSING_PRIMARY_KEY", "MISSING_NOT_NULL", "MISSING_UNIQUE_CONSTRAINT",
                "MISSING_CHECK_CONSTRAINT", "MISSING_FOREIGN_KEY",
            })

    def test_destructive_migration_approval_policy(self):
        schema = _read_json(SCHEMA_PATH)
        unapproved = dg.replay_migrations(
            FIXTURES / "destructive" / "migrations", "generic-postgres", observed_at=NOW,
        )
        _assert_receipt_matches_contract(self, unapproved, schema)
        self.assertEqual(unapproved["status"], "FAIL")
        self.assertIn("DESTRUCTIVE_CHANGE_UNAPPROVED", {v["code"] for v in unapproved["violations"]})
        destructive = unapproved["migration_validation"]["destructive"]
        self.assertEqual(len(destructive), 1)
        self.assertEqual(destructive[0]["code"], "DESTRUCTIVE_DROP_COLUMN")
        self.assertEqual(destructive[0]["object"], "public.notes.legacy_note")
        self.assertIs(destructive[0]["approved"], False)

        approved = dg.replay_migrations(
            FIXTURES / "destructive" / "migrations", "generic-postgres",
            approvals=FIXTURES / "destructive" / "approvals_valid.json", observed_at=NOW,
        )
        _assert_receipt_matches_contract(self, approved, schema)
        self.assertEqual(approved["status"], "PASS")
        self.assertEqual(approved["violations"], [])
        self.assertIs(approved["migration_validation"]["destructive"][0]["approved"], True)
        self.assertEqual(approved["migration_validation"]["destructive"][0]["approval_ref"], "CR-2026-001")
        self.assertEqual(len(approved["migration_validation"]["approved_destructive"]), 1)
        self.assertEqual(approved["approvals"]["used"][0]["approval_ref"], "CR-2026-001")

        invalid = dg.replay_migrations(
            FIXTURES / "destructive" / "migrations", "generic-postgres",
            approvals=FIXTURES / "destructive" / "approvals_invalid.json", observed_at=NOW,
        )
        self.assertEqual(invalid["status"], "FAIL")
        self.assertIn("DESTRUCTIVE_CHANGE_UNAPPROVED", {v["code"] for v in invalid["violations"]})
        self.assertTrue(any("missing=reason" in item for item in invalid["approvals"]["invalid"]))

        with tempfile.TemporaryDirectory() as td:
            mig = Path(td) / "migrations"
            mig.mkdir()
            _write(mig / "0001_base.sql",
                   "BEGIN;\nCREATE TABLE public.accounts (id text PRIMARY KEY, balance_minor bigint NOT NULL);\nCOMMIT;\n")
            _write(mig / "0002_narrow.sql",
                   "BEGIN;\nALTER TABLE public.accounts ALTER COLUMN balance_minor TYPE integer;\nCOMMIT;\n")
            narrow = dg.replay_migrations(mig, "generic-postgres", observed_at=NOW)
            self.assertEqual(narrow["status"], "FAIL")
            codes = {v["code"] for v in narrow["violations"]}
            self.assertIn("DESTRUCTIVE_ALTER_TYPE_NARROWING", codes)
            self.assertIn("DESTRUCTIVE_CHANGE_UNAPPROVED", codes)
            approval = [{
                "migration_version": 2, "approved_by": "owner",
                "approval_ref": "CR-NARROW", "reason": "reviewed narrowing",
            }]
            narrow_approved = dg.replay_migrations(
                mig, "generic-postgres", approvals=approval, observed_at=NOW,
            )
            self.assertEqual(narrow_approved["status"], "PASS")

            _write(mig / "0003_truncate.sql", "BEGIN;\nTRUNCATE public.accounts;\nCOMMIT;\n")
            truncate = dg.replay_migrations(
                mig, "generic-postgres",
                approvals=approval + [{
                    "migration_version": 3, "approved_by": "owner",
                    "approval_ref": "CR-TRUNC", "reason": "reviewed truncate",
                }],
                observed_at=NOW,
            )
            self.assertEqual(truncate["status"], "PASS")
            self.assertIn("DESTRUCTIVE_TRUNCATE",
                          {item["code"] for item in truncate["migration_validation"]["destructive"]})

    def test_duplicate_out_of_order_gaps_and_wrappers_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            dup = base / "dup"
            dup.mkdir()
            _write(dup / "0001_a.sql", "BEGIN;\nCREATE TABLE public.a (id text PRIMARY KEY);\nCOMMIT;\n")
            _write(dup / "0001_b.sql", "BEGIN;\nCREATE TABLE public.b (id text PRIMARY KEY);\nCOMMIT;\n")
            r_dup = dg.replay_migrations(dup, "generic-postgres", observed_at=NOW)
            self.assertEqual(r_dup["status"], "FAIL")
            self.assertIn("MIGRATION_DUPLICATE_VERSION", {v["code"] for v in r_dup["violations"]})
            self.assertEqual(r_dup["migration_validation"]["sequence"]["duplicates"], [1])

            gap = base / "gap"
            gap.mkdir()
            _write(gap / "0001_a.sql", "BEGIN;\nCREATE TABLE public.a (id text PRIMARY KEY);\nCOMMIT;\n")
            _write(gap / "0003_c.sql", "BEGIN;\nCREATE TABLE public.c (id text PRIMARY KEY);\nCOMMIT;\n")
            r_gap = dg.replay_migrations(gap, "generic-postgres", observed_at=NOW)
            self.assertEqual(r_gap["status"], "FAIL")
            self.assertIn("MIGRATION_VERSION_GAP", {v["code"] for v in r_gap["violations"]})
            self.assertEqual(r_gap["migration_validation"]["sequence"]["gaps"], [2])

            order_dir = base / "order"
            order_dir.mkdir()
            _write(order_dir / "0001_a.sql", "BEGIN;\nCREATE TABLE public.a (id text PRIMARY KEY);\nCOMMIT;\n")
            _write(order_dir / "0002_b.sql", "BEGIN;\nCREATE TABLE public.b (id text PRIMARY KEY);\nCOMMIT;\n")
            manifest = base / "order_manifest.json"
            _write_json(manifest, {
                "schema": dg.MIGRATION_MANIFEST_SCHEMA,
                "migrations": [
                    {"version": 2, "path": "order/0002_b.sql", "name": "b"},
                    {"version": 1, "path": "order/0001_a.sql", "name": "a"},
                ],
            })
            r_order = dg.replay_migrations(manifest, "generic-postgres", observed_at=NOW)
            self.assertEqual(r_order["status"], "FAIL")
            self.assertIn("MIGRATION_OUT_OF_ORDER", {v["code"] for v in r_order["violations"]})
            self.assertEqual(r_order["migration_validation"]["sequence"]["out_of_order"], [1])

            wrapper = base / "wrapper"
            wrapper.mkdir()
            _write(wrapper / "0001_nowrap.sql", "CREATE TABLE public.a (id text PRIMARY KEY);\n")
            r_wrap = dg.replay_migrations(wrapper, "generic-postgres", observed_at=NOW)
            self.assertEqual(r_wrap["status"], "FAIL")
            self.assertIn("MIGRATION_TRANSACTION_WRAPPER_MISSING",
                          {v["code"] for v in r_wrap["violations"]})

            unbalanced_dir = base / "unbalanced"
            unbalanced_dir.mkdir()
            _write(unbalanced_dir / "0001_bad.sql",
                   "BEGIN;\nCREATE TABLE public.a (id text PRIMARY KEY);\n")
            r_unbalanced = dg.replay_migrations(unbalanced_dir, "generic-postgres", observed_at=NOW)
            self.assertEqual(r_unbalanced["status"], "FAIL")
            self.assertIn("MIGRATION_TRANSACTION_WRAPPER_UNBALANCED",
                          {v["code"] for v in r_unbalanced["violations"]})

            mismatch = base / "mismatch_manifest.json"
            _write_json(mismatch, {
                "schema": dg.MIGRATION_MANIFEST_SCHEMA,
                "migrations": [{
                    "version": 1, "path": "order/0001_a.sql", "name": "a", "sha256": "0" * 64,
                }],
            })
            r_hash = dg.replay_migrations(mismatch, "generic-postgres", observed_at=NOW)
            self.assertEqual(r_hash["status"], "FAIL")
            self.assertIn("MIGRATION_CONTENT_HASH_MISMATCH",
                          {v["code"] for v in r_hash["violations"]})

    def test_upgrade_compatibility_pass_and_incompatible_detected(self):
        base_catalog = _read_json(FIXTURES / "upgrade" / "base_catalog.json")
        profile = dg.get_profile("generic-postgres", overrides={
            "compatibility": {
                "supported_base_revisions": ["1"],
                "supported_target_revisions": ["2"],
            },
        })
        upgraded = dg.evaluate_governance(
            profile,
            manifest_path=FIXTURES / "upgrade" / "manifest.json",
            base_catalog=base_catalog,
            observed_at=NOW,
        )
        self.assertEqual(upgraded["status"], "PASS")
        self.assertEqual(upgraded["violations"], [])
        self.assertEqual(upgraded["upgrade_compatibility"]["status"], "PASS")
        self.assertEqual(upgraded["upgrade_compatibility"]["base_revision"], "1")
        self.assertEqual(upgraded["upgrade_compatibility"]["target_revision"], "2")
        self.assertEqual(upgraded["upgrade_compatibility"]["violation_codes"], [])

        helper = dg.check_upgrade_compatibility(
            base_catalog, FIXTURES / "upgrade" / "migrations" / "0002_add_display_name.sql",
            profile, target_schema_version="2", observed_at=NOW,
        )
        self.assertEqual(helper["status"], "PASS")
        self.assertIn("public.accounts", helper["target_catalog"]["tables"])
        self.assertIn("display_name", [
            c["name"] for c in helper["target_catalog"]["tables"]["public.accounts"]["columns"]
        ])

        unsupported = dg.get_profile("generic-postgres", overrides={
            "compatibility": {
                "supported_base_revisions": ["99"],
                "supported_target_revisions": ["2"],
            },
        })
        bad_base = dg.check_upgrade_compatibility(
            base_catalog, FIXTURES / "upgrade" / "manifest.json",
            unsupported, observed_at=NOW,
        )
        self.assertEqual(bad_base["status"], "FAIL")
        self.assertIn("UPGRADE_UNSUPPORTED_BASE_REVISION",
                      {v["code"] for v in bad_base["violations"]})

        with tempfile.TemporaryDirectory() as td:
            mig = Path(td) / "migrations"
            mig.mkdir()
            _write(mig / "0002_narrow.sql",
                   "BEGIN;\nALTER TABLE public.accounts ALTER COLUMN balance_minor TYPE integer;\nCOMMIT;\n")
            narrow = dg.evaluate_governance(
                profile, migrations_dir=mig, base_catalog=base_catalog,
                schema_version="2",
                approvals=[{
                    "migration_version": 2, "approved_by": "owner",
                    "approval_ref": "CR-UP", "reason": "upgrade test",
                }],
                observed_at=NOW,
            )
            self.assertEqual(narrow["status"], "FAIL")
            self.assertEqual(narrow["upgrade_compatibility"]["status"], "FAIL")
            self.assertIn("UPGRADE_COLUMN_TYPE_INCOMPATIBLE",
                          {v["code"] for v in narrow["violations"]})

            mig2 = Path(td) / "migrations2"
            mig2.mkdir()
            _write(mig2 / "0002_drop.sql",
                   "BEGIN;\nALTER TABLE public.accounts DROP COLUMN tenant_id;\nCOMMIT;\n")
            dropped = dg.evaluate_governance(
                profile, migrations_dir=mig2, base_catalog=base_catalog,
                schema_version="2",
                approvals=[{
                    "migration_version": 2, "approved_by": "owner",
                    "approval_ref": "CR-UP2", "reason": "upgrade drop test",
                }],
                observed_at=NOW,
            )
            self.assertEqual(dropped["status"], "FAIL")
            self.assertIn("UPGRADE_COLUMN_REMOVED", {v["code"] for v in dropped["violations"]})

    def test_financial_invariant_violations_and_profile_isolation(self):
        schema = _read_json(SCHEMA_PATH)
        core = (FIXTURES / "financial" / "migrations" / "0001_ledger_core.sql").read_text(encoding="utf-8")
        second = (FIXTURES / "financial" / "migrations" / "0002_add_hold_expiry.sql").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as td:
            mig = Path(td) / "migrations"
            mig.mkdir()
            writer_grant = core.replace(
                "GRANT SELECT ON TABLE public.ledger_postings TO x2b_financial_app;",
                "GRANT SELECT, INSERT ON TABLE public.ledger_postings TO x2b_financial_app;",
            )
            _write(mig / "0001_ledger_core.sql", writer_grant)
            _write(mig / "0002_add_hold_expiry.sql", second)
            financial = dg.replay_migrations(
                mig, "financial-postgres", schema_version="2", observed_at=NOW,
            )
            _assert_receipt_matches_contract(self, financial, schema)
            self.assertEqual(financial["status"], "FAIL")
            codes = {v["code"] for v in financial["violations"]}
            self.assertIn("CRITICAL_GRANT_FORBIDDEN", codes)
            # Financial rules apply only to the financial profile.
            generic = dg.replay_migrations(mig, "generic-postgres", schema_version="2", observed_at=NOW)
            self.assertEqual(generic["status"], "PASS")
            self.assertNotIn("CRITICAL_GRANT_FORBIDDEN", {v["code"] for v in generic["violations"]})

            insecure = core.replace(
                "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $fn$",
                "LANGUAGE plpgsql SET search_path = public AS $fn$",
            )
            _write(mig / "0001_ledger_core.sql", insecure)
            insecure_receipt = dg.replay_migrations(
                mig, "financial-postgres", schema_version="2", observed_at=NOW,
            )
            self.assertEqual(insecure_receipt["status"], "FAIL")
            self.assertIn("CRITICAL_FUNCTION_INSECURE",
                          {v["code"] for v in insecure_receipt["violations"]})

            no_rls = core.replace(
                "ALTER TABLE public.ledger_postings ENABLE ROW LEVEL SECURITY;\n", "",
            ).replace(
                "ALTER TABLE public.ledger_holds ENABLE ROW LEVEL SECURITY;\n", "",
            )
            _write(mig / "0001_ledger_core.sql", no_rls)
            rls_receipt = dg.replay_migrations(
                mig, "financial-postgres", schema_version="2", observed_at=NOW,
            )
            self.assertEqual(rls_receipt["status"], "FAIL")
            self.assertIn("MISSING_ROW_LEVEL_SECURITY",
                          {v["code"] for v in rls_receipt["violations"]})

            nullable = core.replace(
                "CREATE TABLE public.ledger_holds (\n  id text PRIMARY KEY,\n  tenant_id text NOT NULL,",
                "CREATE TABLE public.ledger_holds (\n  id text PRIMARY KEY,\n  tenant_id text,",
            )
            _write(mig / "0001_ledger_core.sql", nullable)
            nullable_receipt = dg.replay_migrations(
                mig, "financial-postgres", schema_version="2", observed_at=NOW,
            )
            self.assertEqual(nullable_receipt["status"], "FAIL")
            self.assertIn("CRITICAL_COLUMN_NOT_NULL",
                          {v["code"] for v in nullable_receipt["violations"]})

            _write(mig / "0001_ledger_core.sql", core)
            _write(mig / "0003_truncate.sql", "BEGIN;\nTRUNCATE public.ledger_postings;\nCOMMIT;\n")
            trunc = dg.replay_migrations(
                mig, "financial-postgres", schema_version="3", observed_at=NOW,
            )
            self.assertEqual(trunc["status"], "FAIL")
            self.assertIn("CRITICAL_OBJECT_DESTRUCTION", {v["code"] for v in trunc["violations"]})
            self.assertIn("DESTRUCTIVE_CHANGE_UNAPPROVED", {v["code"] for v in trunc["violations"]})
            approved = dg.replay_migrations(
                mig, "financial-postgres", schema_version="3",
                approvals=[{
                    "migration_version": 3, "approved_by": "owner",
                    "approval_ref": "CR-CRITICAL", "reason": "attempted critical approval",
                }],
                observed_at=NOW,
            )
            self.assertEqual(approved["status"], "FAIL")
            self.assertIn("CRITICAL_OBJECT_DESTRUCTION",
                          {v["code"] for v in approved["violations"]})

    def test_exact_git_sha_registry_and_affected_inputs(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            base_sql = "BEGIN;\nCREATE TABLE public.accounts (id text PRIMARY KEY, tenant_id text NOT NULL);\nCOMMIT;\n"
            base_sha = _make_git_repo(repo, {"migrations/0001_base.sql": base_sql}, "base")
            cand_sql = "BEGIN;\nALTER TABLE public.accounts ADD COLUMN display_name text;\nCOMMIT;\n"
            _write(repo / "migrations/0002_add.sql", cand_sql)
            _git(repo, "add", "migrations/0002_add.sql")
            env = {"GIT_AUTHOR_DATE": "2026-12-21T10:00:00+00:00", "GIT_COMMITTER_DATE": "2026-12-21T10:00:00+00:00"}
            _git(repo, "commit", "-q", "-m", "candidate", env_extra=env)
            head_sha = _git(repo, "rev-parse", "HEAD")
            blob_sha = _git(repo, "hash-object", "migrations/0002_add.sql")

            receipt = dg.evaluate_governance(
                "generic-postgres",
                migrations_dir=repo / "migrations", repo=repo,
                baseline_sha=base_sha, schema_version="2", observed_at=NOW,
                project="alpha-wiki-creator",
                affected_api_contracts=["api.accounts.v1"],
                affected_tasks=["AD-01-DB"],
                affected_agents=["alpha-wiki-agent"],
            )
            _assert_receipt_matches_contract(self, receipt, _read_json(SCHEMA_PATH))
            self.assertEqual(receipt["source_sha"], head_sha)
            self.assertEqual(receipt["baseline_sha"], base_sha)
            self.assertEqual(receipt["project"], "alpha-wiki-creator")
            self.assertEqual(receipt["repo"], str(repo))
            entry = receipt["registry"][1]
            self.assertEqual(entry["source_path"], "migrations/0002_add.sql")
            self.assertEqual(entry["source_sha"], blob_sha)
            self.assertEqual(entry["commit_sha"], head_sha)
            self.assertEqual(entry["content_sha256"], hashlib.sha256(cand_sql.encode()).hexdigest())
            self.assertEqual(entry["affected_api_contracts"], ["api.accounts.v1"])
            self.assertEqual(entry["affected_tasks"], ["AD-01-DB"])
            self.assertEqual(entry["affected_agents"], ["alpha-wiki-agent"])
            self.assertEqual(receipt["registry"][0]["affected_api_contracts"], ["api.accounts.v1"])
            self.assertEqual(receipt["registry"][0]["commit_sha"], head_sha)

            invalid = dg.evaluate_governance(
                "generic-postgres", migrations_dir=repo / "migrations", repo=repo,
                source_sha="not-a-sha", baseline_sha="also-bad", schema_version="2", observed_at=NOW,
            )
            self.assertEqual(invalid["status"], "FAIL")
            self.assertIn("SOURCE_SHA_INVALID", {v["code"] for v in invalid["violations"]})
            self.assertIn("BASELINE_SHA_INVALID", {v["code"] for v in invalid["violations"]})
            self.assertIsNone(dg.resolve_git_sha(repo / "missing"))

    def test_live_probe_missing_not_pass_and_readonly_fake_psql(self):
        self.assertEqual(dg.probe_live_catalog(None)["status"], "NOT_RUN")
        with mock.patch.object(dg.shutil, "which", return_value=None):
            missing = dg.probe_live_catalog("postgresql://user:secret@127.0.0.1:1/db")
            self.assertEqual(missing["status"], "NOT_RUN")
            self.assertEqual(missing["reason"], "psql_unavailable")
            receipt = dg.evaluate_governance(
                "generic-postgres",
                manifest_path=FIXTURES / "generic" / "manifest.json",
                dsn="postgresql://user:secret@127.0.0.1:1/db",
                require_live=True, observed_at=NOW,
            )
            self.assertNotEqual(receipt["status"], "PASS")
            self.assertEqual(receipt["status"], "BLOCKED")
            self.assertIn(receipt["live_inspection"]["status"], ("NOT_RUN", "UNKNOWN"))
            self.assertIs(receipt["live_inspection"]["credentials_stored"], False)
            self.assertNotIn("secret", json.dumps(receipt))
            required = dg.evaluate_governance(
                "generic-postgres",
                manifest_path=FIXTURES / "generic" / "manifest.json",
                observed_catalog=FIXTURES / "generic" / "catalogs" / "observed.json",
                dsn="postgresql://user:secret@127.0.0.1:1/db",
                require_live=False, observed_at=NOW,
            )
            self.assertEqual(required["status"], "PARTIAL")
            self.assertNotEqual(required["status"], "PASS")
            self.assertIn(required["live_inspection"]["status"], ("NOT_RUN", "UNKNOWN"))
            self.assertNotIn("secret", json.dumps(required))

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            log_path = tmp / "psql-log.jsonl"
            payload_path = tmp / "payload.json"
            _write_json(payload_path, _read_json(FIXTURES / "generic" / "catalogs" / "observed.json"))
            fake = tmp / "psql"
            _write(fake, f"""#!{sys.executable}
import json, os, sys
args = sys.argv[1:]
with open({str(log_path)!r}, "a", encoding="utf-8") as handle:
    handle.write(json.dumps({{"args": args, "pgoptions": os.environ.get("PGOPTIONS", "")}}) + "\\n")
if "default_transaction_read_only=on" not in os.environ.get("PGOPTIONS", ""):
    sys.exit(3)
cmd_index = args.index("-c")
sql = args[cmd_index + 1]
if not sql.lstrip().upper().startswith("SELECT "):
    sys.exit(4)
with open({str(payload_path)!r}, encoding="utf-8") as handle:
    sys.stdout.write(handle.read())
""")
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            probe = dg.probe_live_catalog(
                "postgresql://user:secret@127.0.0.1:1/db", psql=str(fake),
            )
            self.assertEqual(probe["status"], "PASS")
            self.assertIs(probe["read_only"], True)
            self.assertIs(probe["credentials_stored"], False)
            self.assertEqual(dg.catalog_fingerprint(probe["catalog"]),
                             dg.catalog_fingerprint(FIXTURES / "generic" / "catalogs" / "observed.json"))
            self.assertNotIn("secret", json.dumps(probe))
            lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
            self.assertEqual(len(lines), 1)
            self.assertIn("default_transaction_read_only=on", lines[0]["pgoptions"])
            sql = lines[0]["args"][lines[0]["args"].index("-c") + 1]
            self.assertTrue(sql.lstrip().upper().startswith("SELECT "))
            self.assertNotIn("INSERT INTO", sql.upper())
            self.assertNotIn("DELETE FROM", sql.upper())
            self.assertNotIn("TRUNCATE", sql.upper())

            # End-to-end evaluate with a live read-only observed catalog.
            env = {
                **os.environ,
                "PATH": f"{tmp}:{os.environ.get('PATH', '')}",
            }
            with mock.patch.dict(os.environ, env, clear=True):
                live_receipt = dg.evaluate_governance(
                    "generic-postgres",
                    manifest_path=FIXTURES / "generic" / "manifest.json",
                    dsn="postgresql://user:secret@127.0.0.1:1/db",
                    require_live=True, observed_at=NOW,
                )
            self.assertEqual(live_receipt["status"], "PASS")
            self.assertEqual(live_receipt["scope"]["mode"], "live_read_only")
            self.assertEqual(live_receipt["live_inspection"]["status"], "PASS")
            self.assertEqual(live_receipt["catalogs"]["observed"]["source"], "live_read_only")
            self.assertIs(live_receipt["catalog_fingerprint"]["match"]["expected_observed"], True)
            self.assertNotIn("secret", json.dumps(live_receipt))

    def test_cli_exit_codes_determinism_and_output_file(self):
        base_cmd = [sys.executable, "tools/database_governance.py", "validate"]
        pass_args = [
            "--profile", "generic-postgres",
            "--manifest", str(FIXTURES / "generic" / "manifest.json"),
            "--reproduced-catalog", str(FIXTURES / "generic" / "catalogs" / "reproduced.json"),
            "--observed-catalog", str(FIXTURES / "generic" / "catalogs" / "observed.json"),
            "--observed-at", NOW,
        ]
        first = subprocess.run(base_cmd + pass_args, cwd=ROOT, capture_output=True, text=True)
        second = subprocess.run(base_cmd + pass_args, cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(first.stdout, second.stdout)
        receipt = json.loads(first.stdout)
        self.assertEqual(receipt["status"], "PASS")
        _assert_receipt_matches_contract(self, receipt, _read_json(SCHEMA_PATH))

        fail = subprocess.run(
            base_cmd + [
                "--profile", "generic-postgres",
                "--migrations-dir", str(FIXTURES / "destructive" / "migrations"),
                "--observed-at", NOW,
            ],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertEqual(fail.returncode, 1)
        self.assertEqual(json.loads(fail.stdout)["status"], "FAIL")
        self.assertIn("DESTRUCTIVE_CHANGE_UNAPPROVED",
                      {v["code"] for v in json.loads(fail.stdout)["violations"]})

        with tempfile.TemporaryDirectory() as td:
            empty_path = Path(td) / "empty-bin"
            empty_path.mkdir()
            env = {**os.environ, "PATH": str(empty_path)}
            incomplete = subprocess.run(
                base_cmd + [
                    "--profile", "generic-postgres",
                    "--manifest", str(FIXTURES / "generic" / "manifest.json"),
                    "--observed-catalog", str(FIXTURES / "generic" / "catalogs" / "observed.json"),
                    "--dsn", "postgresql://user:secret@127.0.0.1:1/db",
                    "--observed-at", NOW,
                ],
                cwd=ROOT, env=env, capture_output=True, text=True,
            )
            self.assertEqual(incomplete.returncode, 2)
            inc_receipt = json.loads(incomplete.stdout)
            self.assertEqual(inc_receipt["status"], "PARTIAL")
            self.assertEqual(inc_receipt["live_inspection"]["status"], "NOT_RUN")
            self.assertNotIn("secret", incomplete.stdout)

            blocked = subprocess.run(
                base_cmd + [
                    "--profile", "generic-postgres",
                    "--manifest", str(FIXTURES / "generic" / "manifest.json"),
                    "--observed-catalog", str(FIXTURES / "generic" / "catalogs" / "observed.json"),
                    "--dsn", "postgresql://user:secret@127.0.0.1:1/db",
                    "--require-live", "--observed-at", NOW,
                ],
                cwd=ROOT, env=env, capture_output=True, text=True,
            )
            self.assertEqual(blocked.returncode, 2)
            self.assertEqual(json.loads(blocked.stdout)["status"], "BLOCKED")

            out_path = Path(td) / "receipt.json"
            with_output = subprocess.run(
                base_cmd + pass_args + ["--output", str(out_path)],
                cwd=ROOT, capture_output=True, text=True,
            )
            self.assertEqual(with_output.returncode, 0)
            self.assertEqual(out_path.read_text(encoding="utf-8"), with_output.stdout)

        profile = subprocess.run(
            [sys.executable, "tools/database_governance.py", "profile", "--name", "financial-postgres"],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertEqual(profile.returncode, 0)
        self.assertEqual(json.loads(profile.stdout)["profile"], "financial-postgres")
        fingerprint = subprocess.run(
            [sys.executable, "tools/database_governance.py", "fingerprint",
             "--catalog", str(FIXTURES / "generic" / "catalogs" / "observed.json")],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertEqual(fingerprint.returncode, 0)
        self.assertRegex(json.loads(fingerprint.stdout)["fingerprint"], r"^[0-9a-f]{64}$")

    def test_fixtures_no_secrets_and_module_is_stdlib_only(self):
        secret_pattern = re.compile(
            r"(?i)(?:password\s*[:=]|passwd\s*[:=]|secret\s*[:=]|api[_-]?key\s*[:=]|"
            r"bearer\s+[A-Za-z0-9._-]{8,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
            r"postgres(?:ql)?://[^\s/:]+:[^\s/@]+@|sk-[A-Za-z0-9]{8,})"
        )
        absolute_path_pattern = re.compile(r"(?:/Users/|/private/var/|/var/folders/|/home/|/root/)")
        for path in sorted(FIXTURES.rglob("*")):
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8")
            self.assertIsNone(secret_pattern.search(text), f"secret-like content in {path}")
            self.assertIsNone(absolute_path_pattern.search(text), f"absolute path in {path}")

        source = (ROOT / "tools" / "database_governance.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertTrue(imported <= (set(sys.stdlib_module_names) | {"__future__"}), imported)
        self.assertFalse(imported & {"jsonschema", "psycopg", "psycopg2", "requests", "sqlalchemy", "yaml", "click"})


if __name__ == "__main__":
    unittest.main()
