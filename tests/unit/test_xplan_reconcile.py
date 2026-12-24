"""Unit tests for the read-only X-Plan reconciliation contract (V6-A09).

Run with ``python3 -m unittest tests.unit.test_xplan_reconcile -q``.
Only stdlib/unittest are used; there is no network access in production code
or tests (network targets are patched to fail if touched).
"""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import xplan_reconcile as rx

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "xplan_reconcile"
SCHEMA_PATH = ROOT / "contracts" / "xplan-sync.schema.json"
SHA_A = "a" * 40
SHA_B = "b" * 40
FIXED_TIME = "2026-12-24T00:00:00Z"


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


SNAPSHOT = load_json(FIXTURES / "snapshot-board.json")
BINDINGS = load_json(FIXTURES / "bindings.json")
FACTORY_BOUND = load_json(FIXTURES / "factory-bound.json")
SCHEMA = load_json(SCHEMA_PATH)


def _type_matches(value, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return type(value) is int
    if expected == "boolean":
        return type(value) is bool
    if expected == "null":
        return value is None
    raise AssertionError(f"unsupported schema type {expected}")


def _resolve_ref(ref: str, root: dict) -> dict:
    assert ref.startswith("#/$defs/"), ref
    return root["$defs"][ref.split("/", 2)[2]]


def validate_schema(instance, schema: dict, root: dict, path: str = "$") -> None:
    """Small deterministic JSON-Schema subset validator (stdlib only)."""
    if "$ref" in schema:
        validate_schema(instance, _resolve_ref(schema["$ref"], root), root, path)
        return
    if "oneOf" in schema:
        matches = 0
        for option in schema["oneOf"]:
            try:
                validate_schema(instance, option, root, path)
                matches += 1
            except AssertionError:
                pass
        assert matches == 1, f"{path}: expected exactly one oneOf match, got {matches}"
        return
    if "const" in schema:
        assert instance == schema["const"], f"{path}: expected const {schema['const']!r}"
    if "enum" in schema:
        assert instance in schema["enum"], f"{path}: {instance!r} not in enum"
    if "type" in schema:
        expected = schema["type"]
        options = expected if isinstance(expected, list) else [expected]
        assert any(_type_matches(instance, option) for option in options), (
            f"{path}: expected type {expected}, got {type(instance).__name__}"
        )
    if isinstance(instance, dict):
        for key in schema.get("required", []):
            assert key in instance, f"{path}: missing required key {key}"
        properties = schema.get("properties", {})
        for key, value in instance.items():
            if key in properties:
                validate_schema(value, properties[key], root, f"{path}.{key}")
            else:
                extra = schema.get("additionalProperties", True)
                if extra is False:
                    raise AssertionError(f"{path}: unexpected key {key}")
                if isinstance(extra, dict):
                    validate_schema(value, extra, root, f"{path}.{key}")
    if isinstance(instance, list):
        if "minItems" in schema:
            assert len(instance) >= schema["minItems"], f"{path}: too few items"
        if "items" in schema:
            for index, value in enumerate(instance):
                validate_schema(value, schema["items"], root, f"{path}[{index}]")
    if isinstance(instance, str):
        if "minLength" in schema:
            assert len(instance) >= schema["minLength"], f"{path}: too short"
        if "maxLength" in schema:
            assert len(instance) <= schema["maxLength"], f"{path}: too long"
        if "pattern" in schema:
            assert re.search(schema["pattern"], instance), f"{path}: pattern mismatch"
    if type(instance) is int:
        if "minimum" in schema:
            assert instance >= schema["minimum"], f"{path}: below minimum"
        if "maximum" in schema:
            assert instance <= schema["maximum"], f"{path}: above maximum"


def valid_acceptance(**overrides) -> dict:
    acceptance = {
        "verdict": "ACCEPT",
        "accepted_by": "owner",
        "accepted_at": "2026-12-24T10:00:00Z",
        "git_sha": SHA_A,
        "required_delivery_level": 3,
        "verified_delivery_level": 3,
        "review": {
            "verdict": "ACCEPT",
            "git_sha": SHA_A,
            "evidence_ref": "evidence/review.json",
        },
        "evidence_refs": ["evidence/tests.json", "evidence/review.json"],
    }
    acceptance.update(overrides)
    return acceptance


def binding_with_acceptance(acceptance: dict | None = None) -> dict:
    binding = copy.deepcopy(BINDINGS["bindings"][0])
    binding["alphadev"]["candidate_sha"] = SHA_A
    if acceptance is not None:
        binding["acceptance"] = acceptance
    return binding


def set_issue(snapshot: dict, identifier: str, **changes) -> dict:
    doc = copy.deepcopy(snapshot)
    for issue in doc["issues"]:
        if issue["identifier"] == identifier:
            issue.update(changes)
            return doc
    raise AssertionError(identifier)


class XPlanReconcileTests(unittest.TestCase):
    def test_mapping_is_idempotent_and_deduplicates_duplicate_bindings(self):
        first = rx.reconcile(
            SNAPSHOT, BINDINGS, generated_at=FIXED_TIME,
            snapshot_source_sha256="1" * 64,
        )
        second = rx.reconcile(
            SNAPSHOT, BINDINGS, generated_at=FIXED_TIME,
            snapshot_source_sha256="1" * 64,
        )
        self.assertEqual(first, second)
        self.assertEqual(first["schema"], rx.RECONCILIATION_SCHEMA)
        self.assertEqual(first["summary"]["items"], 1)
        self.assertEqual(first["summary"]["unmapped_native_count"], 2)
        item = first["items"][0]
        self.assertEqual(item["alphadev"]["task_id"], "x2b-69")
        self.assertEqual(item["alphadev"]["workflow_id"], "task-x2b-69")
        self.assertEqual(item["alphadev"]["run_id"], "run-fixture-1")
        self.assertEqual(item["alphadev"]["session_id"], "ses-fixture-1")
        self.assertEqual(item["alphadev"]["evidence_refs"], ["evidence/fixture/receipt.json"])
        self.assertEqual(item["decision"], "NO_CHANGE")
        self.assertEqual(item["acceptance"]["status"], "NOT_ACCEPTED")
        self.assertFalse(item["native"]["board_done"])
        self.assertEqual(first["diffs"][0]["decision"], "NO_CHANGE")
        validate_schema(first, SCHEMA, SCHEMA)

        other_time = rx.reconcile(
            SNAPSHOT, BINDINGS, generated_at="2026-12-25T00:00:00Z",
            snapshot_source_sha256="1" * 64,
        )
        self.assertEqual(first["receipt_id"], other_time["receipt_id"])

        duplicated = {"bindings": BINDINGS["bindings"] + copy.deepcopy(BINDINGS["bindings"])}
        deduped = rx.reconcile(SNAPSHOT, duplicated, generated_at=FIXED_TIME)
        self.assertEqual(deduped["summary"]["bindings_input"], 2)
        self.assertEqual(deduped["summary"]["bindings_deduplicated"], 1)
        self.assertEqual(deduped["summary"]["items"], 1)
        validate_schema(deduped, SCHEMA, SCHEMA)

    def test_native_binding_is_factory_compatible_and_schema_valid(self):
        bound = rx.make_native_binding(
            SNAPSHOT,
            identifier="X2B-69",
            run_id="run-a09",
            session_id="ses-a09",
            evidence_refs=["evidence/receipt.json"],
        )
        self.assertEqual(bound["schema"], rx.NATIVE_BINDING_SCHEMA)
        self.assertEqual(bound["alphadev"]["task_id"], "x2b-69")
        self.assertEqual(bound["alphadev"]["workflow_id"], "task-x2b-69")
        fragment = bound["factory_task_spec_fragment"]
        self.assertEqual(set(fragment), {"task_id", "xplan"})
        self.assertEqual(fragment["task_id"], "x2b-69")
        self.assertEqual(fragment["xplan"]["binding"]["issue"]["id"], 637)
        self.assertEqual(fragment["xplan"]["binding"]["columns"]["DONE"], 9)
        self.assertEqual(fragment["xplan"]["binding"]["required_delivery_level"], 3)
        self.assertEqual(fragment["xplan"]["binding"]["worker"], "opencode")
        self.assertEqual(fragment["xplan"]["observed"]["identifier"], "X2B-69")
        self.assertTrue(bound["read_only"])
        self.assertFalse(bound["writes_performed"])
        self.assertFalse(bound["network_used"])
        validate_schema(bound, SCHEMA, SCHEMA)

        with self.assertRaises(rx.XPlanReconcileError):
            rx.make_native_binding(SNAPSHOT, identifier="X2B-999")

    def test_factory_bound_document_is_accepted_as_reconciliation_input(self):
        result = rx.reconcile(SNAPSHOT, FACTORY_BOUND, generated_at=FIXED_TIME)
        self.assertEqual(result["summary"]["items"], 1)
        item = result["items"][0]
        self.assertEqual(item["alphadev"]["task_id"], "x2b-69")
        self.assertEqual(item["alphadev"]["run_id"], "run-fixture-factory")
        self.assertEqual(item["decision"], "NO_CHANGE")
        assert item["acceptance"]["status"] == "NOT_ACCEPTED"
        validate_schema(result, SCHEMA, SCHEMA)

    def test_board_done_is_not_acceptance(self):
        done_snapshot = set_issue(
            SNAPSHOT, "X2B-69", columnId=9, updatedAt="2026-11-23T00:00:00.000Z"
        )
        binding = binding_with_acceptance(None)
        binding["native"]["updated_at"] = "2026-11-23T00:00:00.000Z"
        binding["native"]["column_id"] = 9
        result = rx.reconcile(
            done_snapshot, {"bindings": [binding]}, generated_at=FIXED_TIME,
            authorize_planned_writes=True, authorized_by="owner",
        )
        item = result["items"][0]
        self.assertTrue(item["native"]["board_done"])
        self.assertEqual(item["decision"], "GATE_PENDING")
        self.assertEqual(item["acceptance"]["status"], "NOT_ACCEPTED")
        self.assertTrue(item["board_done_without_acceptance"])
        self.assertIsNone(item["planned_write"])
        self.assertEqual(result["planned_writes"], [])
        self.assertEqual(result["summary"]["board_done_not_accepted"], 1)
        self.assertEqual(result["blockers"][0]["code"], "BOARD_DONE_NOT_ACCEPTED")
        self.assertFalse(result["writes_performed"])
        validate_schema(result, SCHEMA, SCHEMA)

        incomplete = valid_acceptance()
        del incomplete["accepted_by"]
        del incomplete["accepted_at"]
        incomplete["evidence_refs"] = []
        binding_incomplete = binding_with_acceptance(incomplete)
        binding_incomplete["native"]["updated_at"] = "2026-11-23T00:00:00.000Z"
        binding_incomplete["native"]["column_id"] = 9
        result_incomplete = rx.reconcile(
            done_snapshot, {"bindings": [binding_incomplete]}, generated_at=FIXED_TIME,
        )
        gap_item = result_incomplete["items"][0]
        self.assertEqual(gap_item["decision"], "GATE_PENDING")
        self.assertEqual(gap_item["acceptance"]["status"], "NOT_ACCEPTED")
        gaps = "\n".join(gap_item["acceptance"]["gaps"])
        self.assertIn("accepted_by", gaps)
        self.assertIn("accepted_at", gaps)
        self.assertIn("evidence_refs", gaps)
        self.assertTrue(gap_item["board_done_without_acceptance"])

        accepted = binding_with_acceptance(valid_acceptance())
        accepted["native"]["updated_at"] = "2026-11-23T00:00:00.000Z"
        accepted["native"]["column_id"] = 9
        result_accepted = rx.reconcile(
            done_snapshot, {"bindings": [accepted]}, generated_at=FIXED_TIME,
            authorize_planned_writes=True,
        )
        accepted_item = result_accepted["items"][0]
        self.assertEqual(accepted_item["acceptance"]["status"], "ACCEPTED")
        self.assertFalse(accepted_item["board_done_without_acceptance"])
        self.assertEqual(accepted_item["decision"], "NO_CHANGE")
        self.assertEqual(result_accepted["planned_writes"], [])
        self.assertEqual(result_accepted["summary"]["acceptance_counts"]["ACCEPTED"], 1)

    def test_stale_sha_rejects_acceptance_and_planned_writes(self):
        binding = binding_with_acceptance(valid_acceptance())
        binding["alphadev"]["candidate_sha"] = SHA_B
        result = rx.reconcile(
            SNAPSHOT, {"bindings": [binding]}, generated_at=FIXED_TIME,
            authorize_planned_writes=True,
        )
        item = result["items"][0]
        self.assertEqual(item["decision"], "STALE_SHA")
        self.assertEqual(item["acceptance"]["status"], "STALE")
        self.assertIsNone(item["planned_write"])
        self.assertEqual(result["planned_writes"], [])
        self.assertEqual(result["blockers"][0]["code"], "STALE_SHA")
        validate_schema(result, SCHEMA, SCHEMA)

        review_stale = binding_with_acceptance(
            valid_acceptance(review={"verdict": "ACCEPT", "git_sha": SHA_B,
                                     "evidence_ref": "evidence/review.json"})
        )
        result_review = rx.reconcile(
            SNAPSHOT, {"bindings": [review_stale]}, generated_at=FIXED_TIME,
            authorize_planned_writes=True,
        )
        self.assertEqual(result_review["items"][0]["decision"], "STALE_SHA")
        self.assertEqual(result_review["items"][0]["acceptance"]["status"], "STALE")
        self.assertEqual(result_review["planned_writes"], [])

    def test_skip_conflict_and_unknown_never_create_or_write(self):
        changed = binding_with_acceptance(valid_acceptance())
        changed["native"]["updated_at"] = "2026-11-20T23:09:07.999Z"
        result = rx.reconcile(
            SNAPSHOT, {"bindings": [changed]}, generated_at=FIXED_TIME,
            authorize_planned_writes=True,
        )
        self.assertEqual(result["items"][0]["decision"], "SKIP_CONFLICT")
        self.assertFalse(result["items"][0]["revision_match"])
        self.assertEqual(result["planned_writes"], [])
        self.assertEqual(result["blockers"][0]["code"], "SKIP_CONFLICT")

        duplicate_binding = copy.deepcopy(changed)
        duplicate_binding["native"]["updated_at"] = "2026-11-20T23:09:07.414Z"
        duplicate_binding["alphadev"]["task_id"] = "x2b-69-alt"
        result_dup = rx.reconcile(
            SNAPSHOT, {"bindings": [binding_with_acceptance(valid_acceptance()),
                                    duplicate_binding]},
            generated_at=FIXED_TIME, authorize_planned_writes=True,
        )
        self.assertEqual(result_dup["summary"]["items"], 2)
        self.assertEqual(result_dup["summary"]["decision_counts"]["SKIP_CONFLICT"], 2)
        self.assertEqual(result_dup["planned_writes"], [])

        dup_snapshot = copy.deepcopy(SNAPSHOT)
        dup_snapshot["issues"].append(copy.deepcopy(dup_snapshot["issues"][0]))
        result_dup_snapshot = rx.reconcile(
            dup_snapshot, BINDINGS, generated_at=FIXED_TIME,
            authorize_planned_writes=True,
        )
        self.assertEqual(result_dup_snapshot["items"][0]["decision"], "SKIP_CONFLICT")
        self.assertEqual(result_dup_snapshot["planned_writes"], [])

        missing_binding = binding_with_acceptance(valid_acceptance())
        missing_binding["native"]["issue_id"] = 9999
        missing_binding["native"]["identifier"] = "X2B-999"
        missing_binding["alphadev"]["task_id"] = "x2b-999"
        result_unknown = rx.reconcile(
            SNAPSHOT, {"bindings": [missing_binding]}, generated_at=FIXED_TIME,
            authorize_planned_writes=True,
        )
        unknown_item = result_unknown["items"][0]
        self.assertEqual(unknown_item["decision"], "UNKNOWN")
        self.assertEqual(unknown_item["alphadev"]["task_id"], "x2b-999")
        self.assertIsNone(unknown_item["planned_write"])
        self.assertEqual(result_unknown["planned_writes"], [])
        self.assertEqual(result_unknown["blockers"][0]["code"], "UNKNOWN")
        self.assertIn("no task or backlog item was created", unknown_item["reason"])
        validate_schema(result_unknown, SCHEMA, SCHEMA)

    def test_planned_write_payload_requires_explicit_authorization_flag(self):
        binding = binding_with_acceptance(valid_acceptance())
        default = rx.reconcile(SNAPSHOT, {"bindings": [binding]}, generated_at=FIXED_TIME)
        item = default["items"][0]
        self.assertEqual(item["decision"], "PROPOSE")
        self.assertEqual(item["proposed_status"], "DONE")
        self.assertEqual(item["proposed_column_id"], 9)
        self.assertEqual(item["write_plan_status"], "AUTHORIZATION_REQUIRED")
        self.assertIsNone(item["planned_write"])
        self.assertEqual(default["planned_writes"], [])
        self.assertFalse(default["authorization"]["planned_writes_authorized"])
        self.assertEqual(default["blockers"][0]["code"], "WRITE_AUTHORIZATION_REQUIRED")
        validate_schema(default, SCHEMA, SCHEMA)

        authorized = rx.reconcile(
            SNAPSHOT, {"bindings": [binding]}, generated_at=FIXED_TIME,
            authorize_planned_writes=True, authorized_by="owner",
        )
        item = authorized["items"][0]
        self.assertEqual(item["decision"], "PROPOSE")
        self.assertEqual(item["write_plan_status"], "DRY_RUN_PAYLOAD")
        self.assertEqual(len(authorized["planned_writes"]), 1)
        payload = authorized["planned_writes"][0]
        self.assertTrue(payload["dry_run"])
        self.assertFalse(payload["executed"])
        self.assertFalse(payload["network"])
        self.assertEqual(payload["method"], "PATCH")
        self.assertEqual(payload["path"], "/issues/637")
        self.assertEqual(payload["body"], {"columnId": 9})
        self.assertEqual(payload["expected_updated_at"], "2026-11-20T23:09:07.414Z")
        self.assertEqual(payload["expected_column_id"], 7)
        self.assertEqual(payload["authorization"]["authorized_by"], "owner")
        self.assertNotIn("POST", payload["method"])
        self.assertFalse(authorized["writes_performed"])
        self.assertFalse(authorized["network_used"])
        self.assertFalse(authorized["live_calls_performed"])
        self.assertTrue(authorized["authorization"]["planned_writes_authorized"])
        self.assertFalse(authorized["authorization"]["writes_allowed"])
        validate_schema(authorized, SCHEMA, SCHEMA)

        # Re-running against the already-transitioned state is a no-op and emits no write plan.
        moved_snapshot = set_issue(
            SNAPSHOT, "X2B-69", columnId=9, updatedAt="2026-11-24T00:00:00.000Z"
        )
        moved_binding = copy.deepcopy(binding)
        moved_binding["native"]["updated_at"] = "2026-11-24T00:00:00.000Z"
        moved_binding["native"]["column_id"] = 9
        rerun = rx.reconcile(
            moved_snapshot, {"bindings": [moved_binding]}, generated_at=FIXED_TIME,
            authorize_planned_writes=True, authorized_by="owner",
        )
        self.assertEqual(rerun["items"][0]["decision"], "NO_CHANGE")
        self.assertEqual(rerun["items"][0]["acceptance"]["status"], "ACCEPTED")
        self.assertEqual(rerun["planned_writes"], [])
        validate_schema(rerun, SCHEMA, SCHEMA)

    def test_existing_xplan_dry_run_planner_is_reused(self):
        binding = copy.deepcopy(BINDINGS["bindings"][0])
        binding["event"] = {
            "kind": "started",
            "git_sha": SHA_A,
            "evidence_refs": ["evidence/fixture/receipt.json"],
        }
        result = rx.reconcile(
            SNAPSHOT, {"bindings": [binding]}, generated_at=FIXED_TIME,
            authorize_planned_writes=True,
        )
        item = result["items"][0]
        self.assertEqual(item["decision"], "PROPOSE")
        self.assertEqual(item["proposed_status"], "IN_PROGRESS")
        self.assertEqual(item["proposed_column_id"], 8)
        self.assertEqual(result["planned_writes"][0]["body"], {"columnId": 8})

        owner = copy.deepcopy(BINDINGS["bindings"][0])
        owner["event"] = {
            "kind": "needs_owner",
            "git_sha": SHA_A,
            "evidence_refs": ["evidence/fixture/receipt.json"],
            "question": "Which repo owns app/?",
        }
        owner_result = rx.reconcile(SNAPSHOT, {"bindings": [owner]}, generated_at=FIXED_TIME)
        self.assertEqual(owner_result["items"][0]["decision"], "NEEDS_OWNER")
        self.assertEqual(owner_result["planned_writes"], [])

        # Accepted event alone is not explicit acceptance evidence.
        event_only = copy.deepcopy(owner)
        event_only["event"] = {
            "kind": "accepted",
            "git_sha": SHA_A,
            "verified_delivery_level": 3,
            "review": {"verdict": "ACCEPT", "git_sha": SHA_A,
                       "evidence_ref": "evidence/review.json"},
            "evidence_refs": ["evidence/tests.json"],
        }
        event_result = rx.reconcile(
            SNAPSHOT, {"bindings": [event_only]}, generated_at=FIXED_TIME,
            authorize_planned_writes=True,
        )
        self.assertEqual(event_result["items"][0]["decision"], "GATE_PENDING")
        self.assertEqual(event_result["items"][0]["acceptance"]["status"], "NOT_ACCEPTED")
        self.assertEqual(event_result["planned_writes"], [])

    def test_no_network_and_no_default_file_write(self):
        source = Path(rx.__file__).read_text(encoding="utf-8")
        imports = re.findall(r"^(?:from|import)\s+([a-zA-Z0-9_.]+)", source, re.M)
        forbidden = ("urllib", "http", "requests", "socket", "httpx", "aiohttp", "subprocess")
        for module in imports:
            self.assertFalse(
                module.startswith(forbidden),
                f"tools/xplan_reconcile.py must not import network module {module}",
            )

        binding = binding_with_acceptance(valid_acceptance())
        with mock.patch("socket.socket", side_effect=AssertionError("network attempted")), \
                mock.patch("urllib.request.urlopen", side_effect=AssertionError("network attempted")):
            result = rx.reconcile(
                SNAPSHOT, {"bindings": [binding]}, generated_at=FIXED_TIME,
                authorize_planned_writes=True, authorized_by="owner",
            )
        self.assertEqual(len(result["planned_writes"]), 1)
        self.assertFalse(result["network_used"])
        self.assertFalse(result["writes_performed"])

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            snapshot_path = tmp_path / "snapshot.json"
            bindings_path = tmp_path / "bindings.json"
            snapshot_path.write_text(json.dumps(SNAPSHOT), encoding="utf-8")
            bindings_path.write_text(
                json.dumps({"bindings": [binding]}), encoding="utf-8"
            )
            before = {path.name for path in tmp_path.iterdir()}
            env = dict(os.environ)
            env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
            proc = subprocess.run(
                [sys.executable, "-m", "tools.xplan_reconcile", "reconcile",
                 str(snapshot_path), "--bindings", str(bindings_path),
                 "--generated-at", FIXED_TIME],
                cwd=tmp_path, capture_output=True, text=True, timeout=30, env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            plain = json.loads(proc.stdout)
            self.assertEqual(plain["planned_writes"], [])
            self.assertEqual(plain["items"][0]["decision"], "PROPOSE")
            self.assertEqual({path.name for path in tmp_path.iterdir()}, before)

            proc_auth = subprocess.run(
                [sys.executable, "-m", "tools.xplan_reconcile", "reconcile",
                 str(snapshot_path), "--bindings", str(bindings_path),
                 "--generated-at", FIXED_TIME, "--authorize-planned-writes",
                 "--authorized-by", "owner"],
                cwd=tmp_path, capture_output=True, text=True, timeout=30, env=env,
            )
            self.assertEqual(proc_auth.returncode, 0, proc_auth.stderr)
            planned = json.loads(proc_auth.stdout)
            self.assertEqual(len(planned["planned_writes"]), 1)
            self.assertTrue(planned["planned_writes"][0]["dry_run"])
            self.assertFalse(planned["writes_performed"])
            self.assertEqual({path.name for path in tmp_path.iterdir()}, before)

            proc_bind = subprocess.run(
                [sys.executable, "-m", "tools.xplan_reconcile", "bind",
                 str(snapshot_path), "--identifier", "X2B-69"],
                cwd=tmp_path, capture_output=True, text=True, timeout=30, env=env,
            )
            self.assertEqual(proc_bind.returncode, 0, proc_bind.stderr)
            bound = json.loads(proc_bind.stdout)
            self.assertEqual(bound["factory_task_spec_fragment"]["task_id"], "x2b-69")
            validate_schema(bound, SCHEMA, SCHEMA)
            self.assertEqual({path.name for path in tmp_path.iterdir()}, before)


if __name__ == "__main__":
    unittest.main()
