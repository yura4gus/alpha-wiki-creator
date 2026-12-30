"""Focused tests for the governance telemetry read model normalizer (AD-07-DATA V4)."""

from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools import governance_data as gd

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "contracts" / "governance-telemetry.schema.json"
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "governance_telemetry"
AS_OF = "2026-12-23T21:00:00Z"
CANDIDATE = "1" * 40
SOURCE = "2" * 40
WRONG = "3" * 40
EVIDENCE_SHA = "a" * 64

ENVELOPE_FIELDS = (
    "record_id",
    "project_id",
    "source_id",
    "source_path",
    "source_sha",
    "candidate_sha",
    "observed_at",
    "evidence_ref",
    "evidence_status",
    "evidence_refs",
    "freshness",
    "verification_status",
    "current_pass_eligible",
    "flags",
    "provenance",
)

FORBIDDEN_SCORING_KEYS = {
    "score",
    "quality_score",
    "composite_score",
    "overall_score",
    "agent_score",
    "rank",
    "ranking",
    "leaderboard",
}


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")


def _base_artifact(**overrides: object) -> dict[str, object]:
    artifact: dict[str, object] = {
        "schema": "custom.governance-receipt/v1",
        "source_id": "test-governance",
        "project": "X2B",
        "observed_at_utc": "2026-12-23T20:00:00Z",
        "source_sha": SOURCE,
        "candidate_sha": CANDIDATE,
        "evidence": [{"kind": "receipt", "reference": "evidence/test/receipt.json"}],
    }
    artifact.update(overrides)
    return artifact


def _resolve_ref(root: dict, ref: str) -> dict:
    assert ref.startswith("#/")
    node: object = root
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        assert isinstance(node, dict)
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


def _validate(instance: object, schema: dict, root: dict, path: str = "$") -> list[str]:
    """Minimal JSON Schema validator for the keywords used by repo contracts."""
    errors: list[str] = []
    if not isinstance(schema, dict):
        return errors
    if "$ref" in schema:
        target = _resolve_ref(root, schema["$ref"])
        errors.extend(_validate(instance, target, root, path))
        return errors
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
            errors.append(f"{path}: {instance!r} does not match pattern {schema['pattern']}")
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: shorter than minLength")
        if schema.get("format") == "date-time":
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(Z|[+-]\d{2}:\d{2})", instance):
                errors.append(f"{path}: invalid date-time {instance!r}")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: below minimum")
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{path}: fewer than minItems")
        if "items" in schema:
            for idx, item in enumerate(instance):
                errors.extend(_validate(item, schema["items"], root, f"{path}[{idx}]"))
    if isinstance(instance, dict):
        for req in schema.get("required", []):
            if req not in instance:
                errors.append(f"{path}: missing required {req}")
        props = schema.get("properties", {})
        for key, value in instance.items():
            if key in props:
                errors.extend(_validate(value, props[key], root, f"{path}.{key}"))
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: additional property {key}")
            elif isinstance(schema.get("additionalProperties"), dict):
                errors.extend(_validate(value, schema["additionalProperties"], root, f"{path}.{key}"))
    for sub in schema.get("allOf", []):
        errors.extend(_validate(instance, sub, root, path))
    return errors


def _walk_keys(value: object) -> set[str]:
    keys: set[str] = set()
    if isinstance(value, dict):
        for key, child in value.items():
            keys.add(str(key))
            keys.update(_walk_keys(child))
    elif isinstance(value, list):
        for child in value:
            keys.update(_walk_keys(child))
    return keys


class GovernanceDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="ad07-governance-")
        cls.tmp = Path(cls._tmp.name)
        cls.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        cls.model = gd.build_read_model(
            [FIXTURE_DIR], as_of=AS_OF, candidate_sha=CANDIDATE, max_age_seconds=86400
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _build(self, directory: Path, **kwargs: object) -> dict:
        defaults = {"as_of": AS_OF, "candidate_sha": CANDIDATE, "max_age_seconds": 86400}
        defaults.update(kwargs)
        return gd.build_read_model([directory], **defaults)

    def test_schema_shape_and_sample_validates(self) -> None:
        self.assertEqual(
            self.schema.get("$schema"), "https://json-schema.org/draft/2020-12/schema"
        )
        self.assertEqual(self.schema["properties"]["schema"]["const"], gd.SCHEMA)

        def walk(node: object) -> None:
            if isinstance(node, dict):
                if "$ref" in node:
                    target = _resolve_ref(self.schema, node["$ref"])
                    self.assertIsInstance(target, dict)
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(self.schema)

        entities_schema = self.schema["$defs"]["entities"]
        self.assertEqual(set(entities_schema["required"]), set(gd.ENTITY_NAMES))
        self.assertEqual(set(entities_schema["properties"]), set(gd.ENTITY_NAMES))
        base_required = set(self.schema["$defs"]["base_record"]["required"])
        for field in (
            "source_id",
            "source_path",
            "source_sha",
            "observed_at",
            "evidence_ref",
            "freshness",
            "verification_status",
        ):
            self.assertIn(field, base_required)
        self.assertEqual(set(self.schema["$defs"]["freshness"]["required"]), {
            "status", "as_of", "observed_at", "age_seconds", "max_age_seconds", "reason"
        })
        errors = _validate(self.model, self.schema, self.schema)
        self.assertEqual(errors, [], "\n".join(errors[:20]))
        self.assertEqual(gd.validate_read_model(self.model), [])
        tampered = copy.deepcopy(self.model)
        tampered["entities"]["canon_refs"][0]["verification_status"] = "BOGUS"
        self.assertTrue(gd.validate_read_model(tampered))

    def test_generic_ingestion_sample_receipts_and_envelopes(self) -> None:
        entities = self.model["entities"]
        expected_counts = {
            "canon_refs": 1,
            "contract_refs": 2,
            "contract_revisions": 1,
            "contract_consumers": 1,
            "architecture_checks": 2,
            "schema_observations": 4,
            "migration_checks": 1,
            "coverage_reports": 3,
            "evidence_refs": 6,
        }
        for name, count in expected_counts.items():
            self.assertEqual(len(entities[name]), count, name)
        self.assertGreaterEqual(len(entities["governance_results"]), 10)

        for entity in gd.ENTITY_NAMES:
            for record in entities[entity]:
                for field in ENVELOPE_FIELDS:
                    self.assertIn(field, record, f"{entity}:{field}")
                self.assertTrue(
                    re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", record["observed_at"]),
                    record["observed_at"],
                )
                self.assertIn(record["verification_status"], gd.VERIFICATION_STATUSES)
                self.assertIn(record["evidence_status"], gd.EVIDENCE_STATUSES)
                self.assertIn(record["freshness"]["status"], gd.FRESHNESS_STATUSES)
                self.assertRegex(record["source_sha"], r"^(?:UNKNOWN|[0-9a-f]{40})$")
                self.assertRegex(record["provenance"]["content_digest"], r"^[0-9a-f]{64}$")
                self.assertIsNotNone(record["evidence_ref"])
                self.assertEqual(record["evidence_status"], "PRESENT")
                self.assertTrue(record["provenance"]["source_path"])

        checks = {r["check_id"]: r for r in entities["architecture_checks"]}
        self.assertEqual(checks["arch-layer-boundaries"]["verification_status"], "PASS")
        self.assertEqual(checks["arch-layer-boundaries"]["violations_count"], 0)
        self.assertEqual(checks["arch-forbidden-import"]["verification_status"], "FAIL")
        self.assertEqual(checks["arch-forbidden-import"]["violations_count"], 1)
        self.assertEqual(checks["arch-forbidden-import"]["severity"], "ERROR")
        finding = checks["arch-forbidden-import"]["findings"][0]
        self.assertEqual(finding["rule"], "no-domain-to-sdk")
        self.assertEqual(finding["severity"], "ERROR")
        self.assertEqual(finding["path"], "src/domain/order.ts")
        self.assertEqual(finding["line"], 12)

        migration = entities["migration_checks"][0]
        self.assertEqual(migration["migration_id"], "m001-add-users")
        self.assertIs(migration["reversible"], True)
        self.assertIs(migration["forward_tested"], True)
        self.assertIs(migration["rollback_tested"], False)
        self.assertIs(migration["destructive"], False)
        self.assertEqual(migration["verification_status"], "PARTIAL")

        quality = [
            r for r in entities["governance_results"]
            if r["result_kind"] == "QUALITY_RECEIPT"
        ]
        self.assertEqual(len(quality), 1)
        self.assertEqual(quality[0]["task_id"], "X2B-100")
        self.assertEqual(quality[0]["quality_verdict"], "PASS")
        self.assertEqual(quality[0]["overall_verdict"], "ACCEPT")
        self.assertEqual(quality[0]["signals"]["quality_metrics"]["Q04"]["status"], "FAIL")
        self.assertEqual(quality[0]["signals"]["first_pass"], True)
        self.assertEqual(quality[0]["signals"]["rework_iterations"], 0)
        self.assertEqual(quality[0]["signals"]["context_retention"], 0.78)

        summary = self.model["summary"]
        self.assertEqual([p["project_id"] for p in summary["projects"]], ["X2B"])
        project = summary["projects"][0]
        self.assertEqual(project["contracts"]["contract_refs"], 2)
        self.assertEqual(project["canons"]["canon_refs"], 1)
        self.assertEqual(project["evidence_refs"], sorted(project["evidence_refs"]))
        self.assertEqual(project["evidence_ref_count"], 6)
        self.assertEqual(project["last_observed"], "2026-12-23T20:30:00Z")
        self.assertEqual(summary["last_observed"], "2026-12-23T20:30:00Z")
        self.assertEqual(summary["evidence_ref_count"], 6)
        self.assertEqual(project["task_outcomes"]["accepted_tasks"], 1)
        self.assertEqual(project["task_outcomes"]["sessions"], 2)
        self.assertIsNone(project["task_outcomes"]["agent_runs"])

        # Generic findings/violations receipt without a domain-specific schema.
        generic_dir = self.tmp / "generic-findings"
        _write_json(
            generic_dir / "receipt.json",
            _base_artifact(
                schema="acme.validator/2",
                source_id="generic-findings-validator",
                findings=[
                    {"rule": "r1", "severity": "error", "message": "bad edge", "path": "a.py", "line": 3},
                    "raw generic finding",
                ],
            ),
        )
        generic = self._build(generic_dir)
        self.assertEqual(len(generic["entities"]["architecture_checks"]), 1)
        gc = generic["entities"]["architecture_checks"][0]
        self.assertEqual(gc["violations_count"], 2)
        self.assertEqual(gc["verification_status"], "FAIL")
        self.assertEqual(gc["findings"][1]["message"], "raw generic finding")
        self.assertEqual(_validate(generic, self.schema, self.schema), [])

    def test_idempotent_dedupe_and_duplicate_artifacts(self) -> None:
        model2 = gd.build_read_model(
            [FIXTURE_DIR], as_of=AS_OF, candidate_sha=CANDIDATE, max_age_seconds=86400
        )
        self.assertEqual(
            json.dumps(self.model, sort_keys=True), json.dumps(model2, sort_keys=True)
        )
        self.assertEqual(
            {k: len(v) for k, v in self.model["entities"].items()},
            {k: len(v) for k, v in model2["entities"].items()},
        )

        # Same directory plus a duplicate copy of one receipt must not change entity counts.
        dup_dir = self.tmp / "dup-fixture"
        for path in sorted(FIXTURE_DIR.glob("*.json")):
            target = dup_dir / path.name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(path.read_bytes())
        (dup_dir / "architecture-copy.json").write_bytes(
            (FIXTURE_DIR / "architecture.json").read_bytes()
        )
        deduped = self._build(dup_dir)
        self.assertEqual(
            {k: [r["record_id"] for r in v] for k, v in self.model["entities"].items()},
            {k: [r["record_id"] for r in v] for k, v in deduped["entities"].items()},
        )
        self.assertEqual(deduped["data_integrity"]["checks"]["duplicate_artifacts_skipped"], 1)
        self.assertEqual(
            {k: len(v) for k, v in deduped["entities"].items()},
            {k: len(v) for k, v in self.model["entities"].items()},
        )

        # Duplicate canon/contract/consumer entries inside receipts are deduped.
        self.assertEqual(len(self.model["entities"]["canon_refs"]), 1)
        self.assertEqual(len(self.model["entities"]["contract_refs"]), 2)
        self.assertEqual(len(self.model["entities"]["contract_consumers"]), 1)
        self.assertGreaterEqual(
            self.model["data_integrity"]["checks"]["duplicate_records_deduped"], 3
        )

    def test_coverage_weighted_math_no_averaging_and_missing_counts(self) -> None:
        cov_dir = self.tmp / "coverage-weighted"
        _write_json(
            cov_dir / "a.json",
            _base_artifact(
                schema="acme.coverage/v1",
                source_id="coverage-a",
                observed_at_utc="2026-12-23T20:00:00Z",
                coverage={
                    "lines": {"covered": 90, "total": 100, "percent": 90},
                    "branches": {"covered": 10, "total": 20, "percent": 50},
                },
            ),
        )
        _write_json(
            cov_dir / "b.json",
            _base_artifact(
                schema="acme.coverage/v1",
                source_id="coverage-b",
                observed_at_utc="2026-12-23T20:05:00Z",
                coverage={"lines": {"covered": 10, "total": 20, "percent": 50}},
            ),
        )
        _write_json(
            cov_dir / "percent-only.json",
            _base_artifact(
                schema="acme.coverage/v1",
                source_id="coverage-percent-only",
                observed_at_utc="2026-12-23T20:10:00Z",
                coverage={
                    "lines": {"percent": 80},
                    "functions": {"percent": 60},
                },
            ),
        )
        _write_json(
            cov_dir / "stale.json",
            _base_artifact(
                schema="acme.coverage/v1",
                source_id="coverage-stale",
                observed_at_utc="2026-12-18T00:00:00Z",
                coverage={"lines": {"covered": 999, "total": 1000, "percent": 99.9}},
            ),
        )
        _write_json(
            cov_dir / "other-project.json",
            _base_artifact(
                schema="acme.coverage/v1",
                source_id="coverage-b",
                project="4Prime",
                observed_at_utc="2026-12-23T20:15:00Z",
                coverage={"lines": {"covered": 25, "total": 50}},
            ),
        )
        model = self._build(cov_dir)
        rows = {(r["project_id"], r["metric"]): r for r in model["summary"]["coverage"]}
        lines = rows[("X2B", "lines")]
        self.assertEqual(lines["status"], "PARTIAL")
        self.assertEqual(lines["covered"], 100)
        self.assertEqual(lines["total"], 120)
        self.assertAlmostEqual(lines["percent"], 83.333333, places=6)
        self.assertNotEqual(lines["percent"], 70.0)  # never average percentages
        self.assertEqual(lines["report_count"], 4)
        self.assertEqual(lines["current_record_count"], 3)
        self.assertEqual(lines["non_current_record_count"], 1)
        self.assertEqual(lines["counted_report_count"], 2)
        self.assertEqual(lines["missing_counts_report_count"], 1)
        self.assertIn("never averaged", " ".join(lines["notes"]))
        self.assertIn("excluded from current aggregate", " ".join(lines["notes"]))

        branches = rows[("X2B", "branches")]
        self.assertEqual(branches["status"], "VALUE")
        self.assertEqual(branches["covered"], 10)
        self.assertEqual(branches["total"], 20)
        self.assertEqual(branches["percent"], 50.0)

        functions = rows[("X2B", "functions")]
        self.assertEqual(functions["status"], "UNKNOWN")
        self.assertIsNone(functions["covered"])
        self.assertIsNone(functions["total"])
        self.assertIsNone(functions["percent"])
        self.assertEqual(functions["missing_counts_report_count"], 1)

        fresh = rows[("4Prime", "lines")]
        self.assertEqual(fresh["status"], "VALUE")
        self.assertEqual(fresh["percent"], 50.0)

        records = model["entities"]["coverage_reports"]
        percent_only = [r for r in records if r["metric"] == "functions"]
        self.assertEqual(len(percent_only), 1)
        self.assertFalse(percent_only[0]["aggregation_eligible"])
        self.assertIsNone(percent_only[0]["covered"])
        self.assertIsNone(percent_only[0]["total"])
        self.assertEqual(percent_only[0]["reported_percent"], 60.0)
        self.assertIn("MISSING_COUNTS", percent_only[0]["flags"])
        self.assertEqual(model["data_integrity"]["checks"]["coverage_missing_counts_records"], 2)
        self.assertEqual(_validate(model, self.schema, self.schema), [])

    def test_missing_counts_unknown_not_zero_and_missing_data_explicit(self) -> None:
        only_cov = self.tmp / "coverage-unknown-only"
        _write_json(
            only_cov / "coverage.json",
            _base_artifact(
                schema="acme.coverage/v1",
                source_id="coverage-only-percent",
                coverage={"lines": {"percent": 81.5}},
            ),
        )
        model = self._build(only_cov)
        summary = model["summary"]
        project = summary["projects"][0]
        row = project["coverage"][0]
        self.assertEqual(row["status"], "UNKNOWN")
        self.assertIsNone(row["covered"])
        self.assertIsNone(row["total"])
        self.assertIsNone(row["percent"])
        self.assertEqual(project["contracts"]["status"], "UNKNOWN")
        self.assertIsNone(project["contracts"]["contract_refs"])
        self.assertEqual(project["canons"]["status"], "UNKNOWN")
        self.assertIsNone(project["canons"]["canon_refs"])
        self.assertEqual(project["task_outcomes"]["status"], "UNKNOWN")
        self.assertIsNone(project["task_outcomes"]["accepted_tasks"])
        self.assertIsNone(project["task_outcomes"]["agent_runs"])
        self.assertIsNone(project["task_outcomes"]["sessions"])
        # Raw percentage stays on the coverage record; never promoted to aggregate value.
        record = model["entities"]["coverage_reports"][0]
        self.assertEqual(record["reported_percent"], 81.5)
        self.assertIsNone(record["percent"])

        # Missing evidence is explicit (null reference + MISSING + issue/flag).
        no_evidence_dir = self.tmp / "no-evidence"
        artifact = _base_artifact(
            schema="acme.governance-receipt/v1",
            source_id="no-evidence-validator",
            gates={"security": {"status": "PASS"}},
        )
        artifact.pop("evidence")
        _write_json(no_evidence_dir / "receipt.json", artifact)
        no_ev = self._build(no_evidence_dir)
        result = no_ev["entities"]["governance_results"][0]
        self.assertIsNone(result["evidence_ref"])
        self.assertEqual(result["evidence_status"], "MISSING")
        self.assertIn("MISSING_EVIDENCE", result["flags"])
        self.assertFalse(result["current_pass_eligible"])
        self.assertGreaterEqual(
            no_ev["data_integrity"]["checks"]["missing_evidence_records"], 1
        )
        self.assertTrue(
            any(issue["code"] == "MISSING_EVIDENCE" for issue in no_ev["data_integrity"]["issues"])
        )
        gate = no_ev["summary"]["governance_gates"][0]
        self.assertFalse(gate["current_candidate_pass"])
        self.assertEqual(gate["status"], "UNKNOWN")

    def test_stale_historical_and_wrong_candidate_excluded_from_current_pass(self) -> None:
        case_dir = self.tmp / "freshness-candidates"
        _write_json(
            case_dir / "good.json",
            _base_artifact(
                source_id="gov-good",
                observed_at_utc="2026-12-23T20:30:00Z",
                gates={"good_gate": {"status": "PASS"}},
            ),
        )
        _write_json(
            case_dir / "stale.json",
            _base_artifact(
                source_id="gov-stale",
                observed_at_utc="2026-12-18T00:00:00Z",
                candidate_sha=CANDIDATE,
                gates={"stale_gate": {"status": "PASS"}},
            ),
        )
        _write_json(
            case_dir / "historical.json",
            _base_artifact(
                source_id="gov-historical",
                observed_at_utc="2026-12-23T20:20:00Z",
                historical=True,
                gates={"historical_gate": {"status": "PASS"}},
            ),
        )
        _write_json(
            case_dir / "wrong.json",
            _base_artifact(
                source_id="gov-wrong",
                observed_at_utc="2026-12-23T20:25:00Z",
                candidate_sha=WRONG,
                gates={"wrong_gate": {"status": "PASS"}},
            ),
        )
        model = self._build(case_dir)
        results = {r["gate"]: r for r in model["entities"]["governance_results"]}

        good = results["good_gate"]
        self.assertEqual(good["freshness"]["status"], "CURRENT")
        self.assertIs(good["candidate_match"], True)
        self.assertTrue(good["current_pass_eligible"])

        stale = results["stale_gate"]
        self.assertEqual(stale["freshness"]["status"], "STALE")
        self.assertIn("STALE", stale["flags"])
        self.assertFalse(stale["current_pass_eligible"])

        historical = results["historical_gate"]
        self.assertEqual(historical["freshness"]["status"], "HISTORICAL")
        self.assertIn("HISTORICAL", historical["flags"])
        self.assertFalse(historical["current_pass_eligible"])

        wrong = results["wrong_gate"]
        self.assertEqual(wrong["freshness"]["status"], "CURRENT")
        self.assertIs(wrong["candidate_match"], False)
        self.assertIn("WRONG_CANDIDATE", wrong["flags"])
        self.assertFalse(wrong["current_pass_eligible"])

        gates = {g["gate"]: g for g in model["summary"]["governance_gates"]}
        self.assertTrue(gates["good_gate"]["current_candidate_pass"])
        self.assertEqual(gates["good_gate"]["status"], "PASS")
        self.assertEqual(gates["good_gate"]["current_counts"]["PASS"], 1)

        for name in ("stale_gate", "historical_gate", "wrong_gate"):
            gate = gates[name]
            self.assertFalse(gate["current_candidate_pass"], name)
            self.assertEqual(gate["counts"]["PASS"], 1, name)
            self.assertEqual(gate["current_counts"]["PASS"], 0, name)
            self.assertEqual(gate["status"], "STALE", name)
            self.assertIn("NO_CURRENT_CANDIDATE_EVIDENCE", gate["flags"], name)

        checks = model["data_integrity"]["checks"]
        self.assertEqual(checks["stale_records"], 1)
        self.assertEqual(checks["historical_records"], 1)
        self.assertEqual(checks["wrong_candidate_records"], 1)
        codes = {issue["code"] for issue in model["data_integrity"]["issues"]}
        self.assertTrue({"STALE_RECORD", "HISTORICAL_RECORD", "WRONG_CANDIDATE"} <= codes)
        self.assertEqual(_validate(model, self.schema, self.schema), [])

    def test_runtime_drift_distinct_from_expected_and_reproduced_schema(self) -> None:
        observations = self.model["entities"]["schema_observations"]
        by_scope: dict[str, list[dict]] = {}
        for record in observations:
            by_scope.setdefault(record["observation_scope"], []).append(record)
        self.assertEqual(len(by_scope["EXPECTED"]), 1)
        self.assertEqual(len(by_scope["REPRODUCED"]), 1)
        self.assertGreaterEqual(len(by_scope["RUNTIME"]), 1)

        expected = by_scope["EXPECTED"][0]
        reproduced = by_scope["REPRODUCED"][0]
        runtime = [r for r in by_scope["RUNTIME"] if r["drift_status"] == "DRIFT"][0]
        self.assertEqual(expected["drift_status"], "NOT_APPLICABLE")
        self.assertEqual(reproduced["drift_status"], "NOT_APPLICABLE")
        self.assertEqual(expected["verification_status"], "NOT_APPLICABLE")
        self.assertIn("EXPECTED_SCHEMA", expected["flags"])
        self.assertIn("REPRODUCED_SCHEMA", reproduced["flags"])
        self.assertEqual(expected["fingerprint"], reproduced["fingerprint"])
        self.assertNotEqual(runtime["fingerprint"], expected["fingerprint"])
        self.assertEqual(runtime["drift_status"], "DRIFT")
        self.assertEqual(runtime["verification_status"], "FAIL")
        self.assertIn("RUNTIME_DRIFT", runtime["flags"])
        self.assertIn("extra column legacy_flag", runtime["drift_details"])
        self.assertEqual(len({r["record_id"] for r in observations}), len(observations))
        checks = self.model["data_integrity"]["checks"]
        self.assertEqual(checks["expected_schema_observations"], 1)
        self.assertEqual(checks["reproduced_schema_observations"], 1)
        self.assertEqual(checks["runtime_drift_observations"], 2)
        self.assertTrue(
            any(issue["code"] == "RUNTIME_DRIFT" for issue in self.model["data_integrity"]["issues"])
        )

    def test_contract_lineage_resolved_and_unresolved_explicit(self) -> None:
        contracts = {
            r["contract_id"]: r for r in self.model["entities"]["contract_refs"]
        }
        resolved = contracts["contracts/engineering-quality.schema.json"]
        self.assertEqual(resolved["lineage_status"], "RESOLVED_TO_GIT")
        self.assertEqual(resolved["source_sha"], SOURCE)
        self.assertEqual(resolved["git_commit_sha"], SOURCE)
        self.assertEqual(resolved["git_path"], "contracts/engineering-quality.schema.json")
        self.assertNotIn("UNRESOLVED_LINEAGE", resolved["flags"])

        unresolved = contracts["contracts/unresolved-ghost.json"]
        self.assertEqual(unresolved["lineage_status"], "UNRESOLVED")
        self.assertIsNone(unresolved["git_path"])
        self.assertIn("UNRESOLVED_LINEAGE", unresolved["flags"])

        lineage = {(e["subject_type"], e["subject_id"]): e for e in self.model["lineage"]}
        resolved_edge = lineage[("contract_ref", "contracts/engineering-quality.schema.json")]
        self.assertEqual(resolved_edge["status"], "RESOLVED")
        self.assertEqual(resolved_edge["target_type"], "git_source")
        self.assertEqual(
            resolved_edge["target"], f"{SOURCE}:contracts/engineering-quality.schema.json"
        )
        unresolved_edge = lineage[("contract_ref", "contracts/unresolved-ghost.json")]
        self.assertEqual(unresolved_edge["status"], "UNRESOLVED")
        self.assertEqual(unresolved_edge["target_type"], "UNKNOWN")
        self.assertEqual(unresolved_edge["target"], "UNKNOWN")
        self.assertGreaterEqual(
            self.model["data_integrity"]["checks"]["unresolved_lineage_records"], 1
        )

        # Missing source commit SHA is explicitly UNKNOWN, never fabricated.
        no_sha_dir = self.tmp / "contract-no-sha"
        artifact = _base_artifact(
            schema="acme.contract-receipt/v1",
            source_id="contract-no-sha",
            contracts=[
                {"contract_id": "contracts/ghost.schema.json", "path": "contracts/ghost.schema.json"}
            ],
        )
        artifact.pop("source_sha")
        _write_json(no_sha_dir / "contracts.json", artifact)
        no_sha = self._build(no_sha_dir)
        contract = no_sha["entities"]["contract_refs"][0]
        self.assertEqual(contract["source_sha"], "UNKNOWN")
        self.assertEqual(contract["git_commit_sha"], "UNKNOWN")
        self.assertEqual(contract["lineage_status"], "UNRESOLVED")
        self.assertIn("UNKNOWN_SOURCE_SHA", contract["flags"])
        self.assertIn("UNRESOLVED_LINEAGE", contract["flags"])
        self.assertEqual(no_sha["lineage"][0]["status"], "UNRESOLVED")
        self.assertEqual(no_sha["lineage"][0]["target"], "UNKNOWN")

    def test_no_scoring_fields_or_ranking_and_signals_preserved(self) -> None:
        keys = _walk_keys(self.model)
        self.assertEqual(keys & FORBIDDEN_SCORING_KEYS, set())
        quality = [
            r for r in self.model["entities"]["governance_results"]
            if r["result_kind"] == "QUALITY_RECEIPT"
        ][0]
        signals = quality["signals"]
        self.assertEqual(signals["quality_metrics"]["Q01"]["status"], "PASS")
        self.assertEqual(signals["quality_metrics"]["Q04"]["status"], "FAIL")
        self.assertEqual(signals["quality_metrics"]["Q10"]["status"], "NOT_RUN")
        self.assertIs(signals["first_pass"], True)
        self.assertEqual(signals["rework_iterations"], 0)
        self.assertEqual(signals["context_retention"], 0.78)
        self.assertIs(signals["accepted"], True)
        self.assertEqual(signals["resource_usage"]["wall_seconds"], 120.5)
        self.assertEqual(signals["resource_usage"]["uncached_input_tokens"], 5000)
        self.assertIsNone(signals["resource_usage"]["provider_cost_usd"])
        self.assertEqual(signals["resource_usage"]["provider_cost_status"], "UNKNOWN")
        # No derived aggregate scoring/ranking in summary either.
        self.assertFalse(keys & {"composite", "rating", "leaderboard_position", "agent_rank"})
        self.assertNotIn("score", json.dumps(self.model["summary"]).lower())

    def test_accepted_tasks_not_conflated_with_runs_or_sessions(self) -> None:
        case_dir = self.tmp / "task-vs-runs"
        _write_json(
            case_dir / "quality.json",
            {
                "schema": "alpha-wiki.engineering-quality.v1",
                "generated_at_utc": "2026-12-23T20:00:00Z",
                "project": "X2B",
                "task_id": "X2B-777",
                "source_sha": SOURCE,
                "candidate_sha": CANDIDATE,
                "session_ids": ["ses_1", "ses_2"],
                "run_ids": ["run_1", "run_2", "run_3"],
                "accepted": True,
                "first_pass": True,
                "quality_verdict": "PASS",
                "resource_verdict": "UNKNOWN",
                "verdict": "ACCEPT",
                "metrics": {"Q01": {"status": "PASS", "value": 1}},
                "critical_gates": {"mandatory_tests": {"status": "PASS"}},
                "evidence": [{"kind": "receipt", "reference": "evidence/quality/q.json"}],
            },
        )
        model = self._build(case_dir)
        outcomes = model["summary"]["projects"][0]["task_outcomes"]
        self.assertEqual(outcomes["accepted_tasks"], 1)
        self.assertEqual(outcomes["task_records"], 1)
        self.assertEqual(outcomes["sessions"], 2)
        self.assertEqual(outcomes["agent_runs"], 3)
        self.assertNotEqual(outcomes["accepted_tasks"], outcomes["sessions"])
        self.assertNotEqual(outcomes["accepted_tasks"], outcomes["agent_runs"])
        self.assertEqual(_validate(model, self.schema, self.schema), [])

    def test_deterministic_cli_json_human_output_and_exit_codes(self) -> None:
        cmd = [
            sys.executable,
            str(REPO_ROOT / "tools" / "governance_data.py"),
            str(FIXTURE_DIR),
            "--as-of",
            AS_OF,
            "--candidate-sha",
            CANDIDATE,
            "--json",
        ]
        first = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        second = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, second.stdout)
        parsed = json.loads(first.stdout)
        self.assertEqual(parsed, self.model)
        self.assertEqual(
            first.stdout,
            json.dumps(self.model, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
        )
        self.assertEqual(_validate(parsed, self.schema, self.schema), [])

        human = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "tools" / "governance_data.py"),
                str(FIXTURE_DIR),
                "--as-of",
                AS_OF,
                "--candidate-sha",
                CANDIDATE,
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertIn("AlphaDev Governance Telemetry", human.stdout)
        self.assertIn("coverage:", human.stdout)
        self.assertIn("contracts:", human.stdout)

        out_path = self.tmp / "out" / "model.json"
        written = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "tools" / "governance_data.py"),
                str(FIXTURE_DIR),
                "--as-of",
                AS_OF,
                "--candidate-sha",
                CANDIDATE,
                "--output",
                str(out_path),
                "--json",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(written.returncode, 0, written.stderr)
        self.assertEqual(json.loads(out_path.read_text(encoding="utf-8")), self.model)
        self.assertFalse(out_path.with_suffix(".json.tmp").exists())

        bad_as_of = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "tools" / "governance_data.py"),
                str(FIXTURE_DIR),
                "--as-of",
                "not-a-timestamp",
                "--json",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(bad_as_of.returncode, 2)
        self.assertIn("error:", bad_as_of.stderr)

        bad_sha = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "tools" / "governance_data.py"),
                str(FIXTURE_DIR),
                "--candidate-sha",
                "xyz",
                "--json",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(bad_sha.returncode, 2)

        missing = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "tools" / "governance_data.py"),
                str(self.tmp / "does-not-exist.json"),
                "--json",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(missing.returncode, 2)

        # Malformed JSON is recorded as INVALID with an explicit integrity issue.
        bad_dir = self.tmp / "malformed"
        bad_dir.mkdir(parents=True, exist_ok=True)
        (bad_dir / "broken.json").write_text("{not json", encoding="utf-8")
        malformed = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "tools" / "governance_data.py"),
                str(bad_dir),
                "--as-of",
                AS_OF,
                "--json",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(malformed.returncode, 0, malformed.stderr)
        bad_model = json.loads(malformed.stdout)
        self.assertEqual(bad_model["sources"][0]["status"], "INVALID")
        self.assertEqual(bad_model["data_integrity"]["status"], "ISSUES")
        self.assertTrue(
            any(issue["code"] == "INVALID_ARTIFACT" for issue in bad_model["data_integrity"]["issues"])
        )
        self.assertEqual(_validate(bad_model, self.schema, self.schema), [])

        # Missing observed_at is explicit INVALID/MISSING_OBSERVED_AT, never fabricated.
        no_ts_dir = self.tmp / "no-timestamp"
        artifact = _base_artifact(source_id="no-ts", gates={"x": {"status": "PASS"}})
        artifact.pop("observed_at_utc")
        _write_json(no_ts_dir / "receipt.json", artifact)
        no_ts = self._build(no_ts_dir)
        self.assertEqual(no_ts["sources"][0]["status"], "INVALID")
        self.assertTrue(
            any(issue["code"] == "MISSING_OBSERVED_AT" for issue in no_ts["data_integrity"]["issues"])
        )
        self.assertEqual(no_ts["entities"]["governance_results"], [])
        self.assertEqual(_validate(no_ts, self.schema, self.schema), [])
        self.assertEqual(no_ts["summary"]["sources"][0]["status"], "INVALID")


if __name__ == "__main__":
    unittest.main()
