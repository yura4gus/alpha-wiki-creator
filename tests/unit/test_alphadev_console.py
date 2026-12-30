"""Focused tests for the AlphaDev governance console view model and read-only server (AD-07-UI V4)."""

from __future__ import annotations

import contextlib
import copy
import http.client
import json
import os
import re
import select
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from scripts import alphadev_console as ac
from tools import governance_data as gd

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "contracts" / "console-view-model.schema.json"
SCRIPT_PATH = REPO_ROOT / "scripts" / "alphadev_console.py"
CONSOLE_DIR = REPO_ROOT / "console"
GOV_FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "governance_telemetry"
UI_FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "console_ui"
SERVICE_FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "service_connectivity" / "repo"
ANALYTICS_FIXTURE = UI_FIXTURE_DIR / "analytics-snapshot.json"
COVERAGE_A = UI_FIXTURE_DIR / "coverage-receipt-a.json"
COVERAGE_B = UI_FIXTURE_DIR / "coverage-receipt-b.json"
COVERAGE_NOT_RUN = UI_FIXTURE_DIR / "coverage-receipt-not-run.json"
QUALITY_FIXTURE = UI_FIXTURE_DIR / "quality-receipt.json"
AS_OF = "2026-12-23T21:00:00Z"
CANDIDATE = "1" * 40
WRONG_CANDIDATE = "3" * 40

FORBIDDEN_SCORING_KEYS = {
    "rank",
    "ranking",
    "rankings",
    "score",
    "scores",
    "quality_score",
    "composite_score",
    "overall_score",
    "agent_score",
    "leaderboard",
    "leaderboards",
}
MEASUREMENT_KEYS = {
    "id",
    "label",
    "value",
    "unit",
    "status",
    "display",
    "provenance",
    "drilldown",
    "notes",
}
PROVENANCE_KEYS = {
    "source_ids",
    "source_paths",
    "evidence_refs",
    "source_shas",
    "candidate_shas",
    "observed_at",
    "freshness",
    "stale",
    "candidate_match",
    "content_digests",
    "sha_status",
}
MISSING_STATUSES = {
    "UNKNOWN",
    "NOT_RUN",
    "DISCONNECTED",
    "INVALID",
    "NOT_APPLICABLE",
    "BLOCKED",
    "STALE",
}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _load_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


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


def _validate(instance: object, schema: dict, root: dict, path: str = "$") -> list[str]:
    """Minimal JSON Schema validator for the keywords used by console-view-model.schema.json."""
    errors: list[str] = []
    if not isinstance(schema, dict):
        return errors
    if "$ref" in schema:
        return _validate(instance, _resolve_ref(root, schema["$ref"]), root, path)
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
            errors.append(f"{path}: longer than maxLength ({len(instance)} > {schema['maxLength']})")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: below minimum {schema['minimum']}")
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{path}: fewer than minItems {schema['minItems']}")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errors.append(f"{path}: more than maxItems {schema['maxItems']}")
        if "items" in schema:
            for index, item in enumerate(instance):
                errors.extend(_validate(item, schema["items"], root, f"{path}[{index}]"))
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
    return errors


def _walk(node: object, path: str = "$"):
    if isinstance(node, dict):
        yield path, node
        for key, value in node.items():
            yield from _walk(value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, item in enumerate(node):
            yield from _walk(item, f"{path}[{index}]")


def _measurements(model: dict) -> list[tuple[str, dict]]:
    return [(path, node) for path, node in _walk(model) if isinstance(node, dict) and set(node.keys()) == MEASUREMENT_KEYS]


def _assert_no_forbidden_keys(test: unittest.TestCase, node: object, path: str = "$") -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            test.assertNotIn(str(key).lower(), FORBIDDEN_SCORING_KEYS, f"forbidden scoring key at {path}.{key}")
            _assert_no_forbidden_keys(test, value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            _assert_no_forbidden_keys(test, value, f"{path}[{index}]")


def _assert_measurement_envelopes(test: unittest.TestCase, model: dict) -> None:
    found = _measurements(model)
    test.assertGreater(len(found), 0)
    for path, m in found:
        test.assertEqual(set(m.keys()), MEASUREMENT_KEYS, path)
        test.assertIsInstance(m["provenance"], dict, path)
        test.assertEqual(set(m["provenance"].keys()), PROVENANCE_KEYS, path)
        test.assertIn(m["provenance"]["sha_status"], ("VALUE", "PARTIAL", "UNKNOWN"), path)
        test.assertGreaterEqual(len(m["provenance"]["source_shas"]), 1, path)
        test.assertGreaterEqual(len(m["provenance"]["candidate_shas"]), 1, path)
        fresh = m["provenance"]["freshness"]
        test.assertIn(fresh["status"], ("CURRENT", "STALE", "HISTORICAL", "UNKNOWN"), path)
        test.assertIsInstance(m["drilldown"], dict, path)
        test.assertGreaterEqual(len(m["drilldown"]["references"]), 1, path)
        for ref in m["drilldown"]["references"]:
            test.assertIn("kind", ref, path)
            test.assertIn("ref", ref, path)
        if m["status"] in ("UNKNOWN", "NOT_RUN", "DISCONNECTED", "INVALID", "NOT_APPLICABLE"):
            test.assertIsNone(m["value"], f"{path}: missing status {m['status']} must have null value")
        if m["status"] == "STALE":
            test.assertIn("STALE", m["display"], path)


def _build_telemetry(
    tmp: Path,
    *,
    name: str = "telemetry.json",
    as_of: str = AS_OF,
    candidate: str = CANDIDATE,
    include_quality: bool = True,
) -> Path:
    inputs_dir = GOV_FIXTURE_DIR
    if not include_quality:
        inputs_dir = tmp / "gov-inputs-no-quality"
        inputs_dir.mkdir(parents=True, exist_ok=True)
        for path in GOV_FIXTURE_DIR.glob("*.json"):
            if path.name != "quality.json":
                shutil.copy2(path, inputs_dir / path.name)
    model = gd.build_read_model([str(inputs_dir)], as_of=as_of, candidate_sha=candidate)
    target = tmp / name
    _write_json(target, model)
    return target


def _render_fixture(tmp: Path, **overrides) -> dict:
    telemetry = overrides.pop("telemetry_path", None)
    if telemetry is None:
        telemetry = _build_telemetry(tmp)
    analytics = overrides.pop("analytics_path", ANALYTICS_FIXTURE)
    coverage = overrides.pop("coverage_receipt_paths", [str(COVERAGE_A), str(COVERAGE_B)])
    quality = overrides.pop("quality_receipt_paths", [str(QUALITY_FIXTURE)])
    return ac.build_view_model(
        telemetry_path=telemetry,
        analytics_path=analytics,
        coverage_receipt_paths=coverage,
        quality_receipt_paths=quality,
        **overrides,
    )


def _run_cli(*args: str, cwd: Path = REPO_ROOT, timeout: float = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.update(
        {
            "GIT_AUTHOR_NAME": "Local Test",
            "GIT_AUTHOR_EMAIL": "local-test@example.invalid",
            "GIT_COMMITTER_NAME": "Local Test",
            "GIT_COMMITTER_EMAIL": "local-test@example.invalid",
            "GIT_AUTHOR_DATE": "2026-12-24T01:02:03Z",
            "GIT_COMMITTER_DATE": "2026-12-24T01:02:03Z",
            "GIT_OPTIONAL_LOCKS": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env=env, timeout=30)


def _make_local_repo(tmp: Path, *, name: str = "local-repo", external_evidence: Path | None = None) -> tuple[Path, str]:
    repo = tmp / name
    repo.mkdir(parents=True, exist_ok=True)
    _write_json(
        repo / "architecture" / "module-boundaries.json",
        {
            "schema": "alphadev.module-architecture-policy/v1",
            "policy_id": "local-test-policy",
            "version": 1,
            "scope_roots": ["tools", "scripts"],
            "bounded_contexts": [
                {"id": "core", "name": "Core", "layer": 0, "target_repo": "target-core", "status": "partial_in_monorepo", "presence": "partial"},
                {"id": "tooling", "name": "Tooling", "layer": 1, "target_repo": "target-tools", "status": "proposed_not_created", "presence": "future"},
            ],
            "target_repositories": [
                {"repo": "target-core", "status": "proposed_not_created", "exists_today": False},
                {"repo": "target-tools", "status": "proposed_not_created", "exists_today": False},
            ],
            "responsibility_matrix": [{"component": "Core", "bounded_context": "core", "target_repo": "target-core"}],
            "rules": {"status_semantics": "ratchet only"},
        },
    )
    _write_json(repo / "architecture" / "solid-policy.json", {"schema": "alphadev.solid-engineering-policy/v1", "policy_id": "local-solid", "solid_compliance_percentage": None})
    _write_json(repo / "architecture" / "dependency-baseline.json", {"schema": "alphadev.module-architecture-baseline/v1", "baseline_violations": []})
    _write_json(
        repo / "database" / "alphadev" / "ownership.json",
        {
            "schema": "alphadev.data-ownership/v1",
            "modules": [
                {
                    "name": "core",
                    "schema": "core",
                    "role": "alphadev_core",
                    "migrations": ["core/migrations/0001_init.sql"],
                    "tables": [{"name": "projects", "columns": ["project_id"]}],
                    "views": [{"name": "v_projects"}],
                }
            ],
            "roles": {"module_roles": {"core": "alphadev_core"}},
        },
    )
    (repo / "database" / "alphadev" / "core" / "migrations").mkdir(parents=True, exist_ok=True)
    (repo / "database" / "alphadev" / "core" / "migrations" / "0001_init.sql").write_text(
        "-- local fixture migration\nCREATE TABLE core.projects (project_id text primary key);\n", encoding="utf-8"
    )
    (repo / "AGENTS.md").write_text(
        "# Local Agent Contract\n\nOwnership directions: AD-01 Architecture, AD-02 Standards, AD-03 DevOps/CI, AD-04 Agent Engineering, AD-05 Knowledge, AD-06 Quality & Performance, AD-07 Product & Data (X-Plan Native + AlphaDev Analytics), AD-08 Independent QA.\n",
        encoding="utf-8",
    )
    (repo / "docs" / "operations").mkdir(parents=True, exist_ok=True)
    (repo / "docs" / "operations" / "READINESS_GATES.md").write_text(
        "# Readiness Gates\n\nRuntime is BLOCKED under EX-02; ITSPlan API is BLOCKED_AUTH under EX-01 (HTTP 401).\n",
        encoding="utf-8",
    )
    entries = [
        {"id": "EV-LOCAL-FILE", "kind": "report", "project": "AlphaDev", "status": "CURRENT_LOCAL", "evidence_path": "docs/operations/READINESS_GATES.md"},
        {"id": "EV-LOCAL-MISSING", "kind": "report", "project": "AlphaDev", "status": "MISSING_LOCAL", "evidence_path": "docs/operations/missing.md"},
    ]
    if external_evidence is not None:
        entries.append(
            {
                "id": "EV-LOCAL-EXTERNAL",
                "kind": "receipt",
                "project": "AlphaDev",
                "status": "PRESENT_LOCAL",
                "evidence_path": str(external_evidence),
                "source_sha": "a" * 40,
            }
        )
    _write_json(
        repo / "docs" / "operations" / "EVIDENCE_INDEX.json",
        {"schema": "alpha-wiki.operations.evidence-index/v1", "generated_at": "2026-12-24", "entries": entries},
    )
    self_result = _git(repo, "init", "-q")
    assert self_result.returncode == 0, self_result.stderr
    _git(repo, "config", "user.email", "local-test@example.invalid")
    _git(repo, "config", "user.name", "Local Test")
    add_result = _git(repo, "add", ".")
    assert add_result.returncode == 0, add_result.stderr
    commit_result = _git(repo, "commit", "-q", "-m", "fixture: local repo")
    assert commit_result.returncode == 0, commit_result.stderr
    head = _git(repo, "rev-parse", "HEAD").stdout.strip()
    assert re.fullmatch(r"[0-9a-f]{40}", head), head
    return repo, head


def _coverage_receipt(
    path: Path,
    *,
    receipt_id: str,
    source_sha: str,
    observed_at: str = "2026-12-24T01:00:00Z",
    line: tuple[int | None, int | None] = (1533, 2187),
    branch: tuple[int | None, int | None] = (762, 1258),
    changed: tuple[int | None, int | None] = (None, None),
    status: str = "FAIL",
    gate_status: str = "FAIL",
    project_id: str = "AlphaDev",
    repository_id: str = "local-repo",
) -> Path:
    base = json.loads(COVERAGE_A.read_text(encoding="utf-8"))
    base["receipt_id"] = receipt_id
    base["project_id"] = project_id
    base["repository_id"] = repository_id
    base["source_sha"] = source_sha
    base["observed_at_utc"] = observed_at
    base["status"] = status
    base["gate_status"] = gate_status
    base["evidence_ref"] = str(path)
    base["artifact_ref"] = str(path)
    base["freshness"] = {"status": "CURRENT", "observed_at_utc": observed_at, "max_age_seconds": 86400}
    base["summary"] = {"covered": line[0], "total": line[1], "percent": round(line[0] / line[1] * 100, 2) if line[0] is not None and line[1] else None, "status": "VALUE" if line[0] is not None else "NOT_RUN", "unit": "lines"}
    base["breakouts"] = {
        "line": base["summary"],
        "branch": {"covered": branch[0], "total": branch[1], "percent": round(branch[0] / branch[1] * 100, 2) if branch[0] is not None and branch[1] else None, "status": "VALUE" if branch[0] is not None else "NOT_RUN"},
        "function": {"covered": None, "total": None, "percent": None, "status": "UNKNOWN"},
    }
    base["changed_lines"] = {
        "changed_files": 1 if changed[0] is not None else None,
        "covered": changed[0],
        "total": changed[1],
        "percent": round(changed[0] / changed[1] * 100, 2) if changed[0] is not None and changed[1] else None,
        "status": "VALUE" if changed[0] is not None else "NOT_RUN",
        "source": "unified-diff" if changed[0] is not None else "none",
        "reason": None if changed[0] is not None else "no diff supplied",
    }
    _write_json(path, base)
    return path


def _qualification_receipt(path: Path, *, source_sha: str, observed_at: str = "2026-12-24T01:01:00Z", verdict: str = "NOT_QUALIFIED") -> Path:
    _write_json(
        path,
        {
            "schema": "alphadev.governance-qualification/1",
            "record_type": "governance_qualification_receipt",
            "task_id": "AD-08-QA",
            "observed_at": observed_at,
            "source_sha": source_sha,
            "baseline_sha": source_sha,
            "status": "COMPLETED_WITH_FINDINGS",
            "verdict": verdict,
            "verdict_detail": "LOCAL_GOVERNANCE_COMPONENTS_PASS / FULL_ENGINEERING_QUALIFICATION_INSUFFICIENT_EVIDENCE",
            "summary": {
                "checks_total": 48,
                "checks_passed": 35,
                "checks_failed": 2,
                "checks_partial": 1,
                "checks_not_run": 8,
                "checks_unknown": 1,
                "checks_blocked": 1,
                "negative_controls_rejected": 43,
                "negative_controls_total": 43,
                "blockers_total": 1,
                "required_checks_not_pass": 13,
                "risks_total": 1,
            },
            "blockers": [
                {
                    "id": "RUNTIME-01",
                    "category": "runtime",
                    "status": "BLOCKED",
                    "title": "Live runtime blocked (EX-02)",
                    "detail": "Railway/Temporal/Harness runtime blocked EX-02; no live probe performed.",
                    "owner": "Owner/DevOps",
                    "required_action": "Restore runtime and pollers; verify /api/agents.",
                    "evidence_refs": ["docs/operations/READINESS_GATES.md"],
                }
            ],
            "risks": [{"id": "RISK-01", "severity": "high", "title": "Fixture evidence is local-only", "detail": "Local fixture."}],
        },
    )
    return path


def _xplan_snapshot(path: Path) -> Path:
    _write_json(
        path,
        [
            {"id": 1, "identifier": "X2B-1", "title": "Task one", "column": {"name": "Done", "stateType": "completed"}, "updatedAt": "2026-12-23T10:00:00.000Z"},
            {"id": 2, "identifier": "X2B-2", "title": "Task two", "column": {"name": "In Progress", "stateType": "started"}, "updatedAt": "2026-12-23T11:00:00.000Z"},
            {"id": 3, "identifier": "X2B-3", "title": "Task three", "column": {"name": "Todo", "stateType": "unstarted"}, "updatedAt": "2026-12-23T09:00:00.000Z"},
        ],
    )
    return path


def _data_boundaries_receipt(path: Path, *, source_sha: str, observed_at: str = "2026-12-24T00:30:00Z") -> Path:
    _write_json(
        path,
        {
            "schema": "alphadev.data-boundaries.receipt/v1",
            "task_id": "AD-01-DATA-BOUNDARIES",
            "mode": "replay",
            "status": "PASS",
            "source_sha": source_sha,
            "baseline_sha": source_sha,
            "observed_at_utc": observed_at,
            "summary": {"checks_total": 21, "checks_passed": 21, "checks_failed": 0, "checks_not_run": 0, "violations": 0},
            "disposable_replay": {"status": "PASS", "cleanup_removed": True, "network_listener": False},
            "checks": [{"id": "fixture.check", "status": "PASS"}],
        },
    )
    return path


def _collect_cli(repo: Path, *extra: str, timeout: float = 120.0) -> subprocess.CompletedProcess[str]:
    return _run_cli("collect-local", "--repo-root", str(repo), *extra, timeout=timeout)


def _all_refs(model: dict) -> list[tuple[str, dict]]:
    found: list[tuple[str, dict]] = []

    def walk(node: object, path: str = "$") -> None:
        if isinstance(node, dict):
            if "references" in node and isinstance(node["references"], list):
                for index, ref in enumerate(node["references"]):
                    if isinstance(ref, dict):
                        found.append((f"{path}.references[{index}]", ref))
            for key, value in node.items():
                walk(value, f"{path}.{key}")
        elif isinstance(node, list):
            for index, item in enumerate(node):
                walk(item, f"{path}[{index}]")

    walk(model)
    return found


class AlphadevConsoleTests(unittest.TestCase):
    maxDiff = None

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # ------------------------------------------------------------------
    # schema & fixture validation
    # ------------------------------------------------------------------

    def test_schema_contract_and_rendered_view_model_validation(self) -> None:
        schema = _load_schema()
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(schema["properties"]["schema"]["const"], "alphadev.console-view-model/1")
        for key in ("provenance", "measurement", "source_row", "reference", "drilldown", "quality_block", "overview_block", "code_block", "agents_block", "models_block"):
            self.assertIn(key, schema["$defs"])
        # No scoring/ranking/leaderboard keys exist in the schema itself.
        for path, node in _walk(schema):
            if isinstance(node, dict) and "properties" in node and isinstance(node["properties"], dict):
                for prop in node["properties"]:
                    self.assertNotIn(str(prop).lower(), FORBIDDEN_SCORING_KEYS, f"{path}.properties.{prop}")

        model = _render_fixture(self.tmp, dataset_label="SYNTHETIC FIXTURE")
        self.assertEqual(ac.validate_view_model(model), [])
        self.assertEqual(_validate(model, schema, schema), [])
        self.assertEqual(model["schema"], "alphadev.console-view-model/1")
        self.assertEqual(model["dataset_label"], "SYNTHETIC FIXTURE")
        self.assertEqual(model["connection"]["status"], "DISCONNECTED")
        self.assertEqual(model["connection"]["mode"], "READ_ONLY_SNAPSHOT")
        self.assertEqual([n["id"] for n in model["navigation"]], ["overview", "code", "agents", "models"])
        self.assertEqual([n["label"] for n in model["navigation"]], ["Overview", "Code", "Agents", "Models"])
        for item in model["navigation"]:
            self.assertIn(item["state"], ac.SCREEN_STATES)
        _assert_no_forbidden_keys(self, model)
        _assert_measurement_envelopes(self, model)

        # Every source row preserves provenance/freshness/digest fields.
        self.assertGreaterEqual(len(model["sources"]), 5)
        for src in model["sources"]:
            self.assertIn(src["status"], ("OK", "MISSING", "INVALID", "PARTIAL", "STALE", "UNKNOWN", "NOT_RUN"))
            self.assertIn(src["freshness"]["status"], ("CURRENT", "STALE", "HISTORICAL", "UNKNOWN"))
            self.assertTrue(src["source_shas"] and src["candidate_shas"])
        for path, node in _walk(model):
            if isinstance(node, dict) and "freshness" in node and path.endswith(".provenance"):
                self.assertIn(node["freshness"]["status"], ("CURRENT", "STALE", "HISTORICAL", "UNKNOWN"), path)

        # Schema validation actually catches missing provenance, drill-down, and missing references.
        broken = copy.deepcopy(model)
        del broken["overview"]["metrics"][0]["provenance"]
        self.assertTrue(_validate(broken, schema, schema))
        broken = copy.deepcopy(model)
        del broken["code"]["coverage"]["metrics"][0]["drilldown"]
        self.assertTrue(_validate(broken, schema, schema))
        broken = copy.deepcopy(model)
        broken["overview"]["metrics"][0]["drilldown"]["references"] = []
        self.assertTrue(_validate(broken, schema, schema))

    # ------------------------------------------------------------------
    # governance telemetry fixture states
    # ------------------------------------------------------------------

    def test_governance_fixtures_preserve_statuses_and_weighted_coverage(self) -> None:
        schema = _load_schema()
        telemetry = _build_telemetry(self.tmp)
        model = ac.build_view_model(telemetry_path=telemetry)
        self.assertEqual(_validate(model, schema, schema), [])
        _assert_measurement_envelopes(self, model)
        _assert_no_forbidden_keys(self, model)

        # Projects.
        project_ids = [row["id"] for row in model["overview"]["projects"]["items"]]
        self.assertEqual(project_ids, ["X2B"])
        self.assertEqual(model["overview"]["projects"]["status"], "VALUE")

        # Governance gates preserve PASS/FAIL/BLOCKED/NOT_RUN/UNKNOWN and current eligibility.
        gates = {row["gate"]: row for row in model["overview"]["governance"]["gates"]["items"]}
        expected = {
            "architecture_integrity": ("FAIL", False),
            "critical_false_safe": ("PASS", True),
            "exact_sha_evidence_integrity": ("PASS", True),
            "financial_integrity": ("PASS", True),
            "mandatory_acceptance_criteria": ("PASS", True),
            "mandatory_tests": ("PASS", True),
            "production_authorization": ("BLOCKED", False),
            "required_independent_review": ("UNKNOWN", False),
            "security": ("NOT_RUN", False),
            "unauthorized_external_effects": ("PASS", True),
        }
        for gate, (status, eligible) in expected.items():
            self.assertIn(gate, gates)
            self.assertEqual(gates[gate]["status"], status)
            self.assertEqual(gates[gate]["current_candidate_pass"], eligible, gate)
            self.assertEqual(gates[gate]["provenance"]["freshness"]["status"], "CURRENT")
        gate_measurements = {m["id"]: m for m in model["overview"]["governance"]["gates"]["measurements"]}
        self.assertEqual(gate_measurements["gates_pass"]["value"], 6)  # 6 current PASS rows
        self.assertEqual(gate_measurements["gates_fail"]["value"], 1)
        self.assertEqual(gate_measurements["gates_blocked"]["value"], 1)
        self.assertEqual(gate_measurements["gates_not_run"]["value"], 1)
        self.assertEqual(gate_measurements["gates_unknown"]["value"], 1)

        # Architecture checks / findings (SOLID has no fabricated percentage).
        arch = model["overview"]["governance"]["architecture"]
        self.assertEqual(arch["state"], "PARTIAL")
        arch_measurements = {m["id"]: m for m in arch["measurements"]}
        self.assertEqual(arch_measurements["architecture_checks"]["value"], 2)
        self.assertEqual(arch_measurements["architecture_findings"]["value"], 1)
        self.assertEqual(arch_measurements["architecture_errors"]["value"], 1)
        self.assertEqual(arch_measurements["solid_review"]["status"], "NOT_RUN")
        self.assertIsNone(arch_measurements["solid_review"]["value"])
        finding = arch["findings"][0]
        self.assertEqual((finding["rule"], finding["severity"], finding["path"], finding["line"]), ("no-domain-to-sdk", "ERROR", "src/domain/order.ts", 12))
        self.assertIn("rule", finding["drilldown"]["references"][-1])

        # SQL observations, runtime drift and migration checks.
        sql = model["overview"]["governance"]["sql"]
        sql_measurements = {m["id"]: m for m in sql["measurements"]}
        self.assertEqual(sql_measurements["schema_observations"]["value"], 4)
        self.assertEqual(sql_measurements["runtime_schema_drift"]["value"], 2)
        self.assertEqual(sql_measurements["migration_checks"]["value"], 1)
        self.assertEqual(sql_measurements["migrations_rollback_tested"]["value"], 0)
        drift_items = [item for item in sql["items"] if item["kind"] == "schema_observation" and item["drift_status"] == "DRIFT"]
        self.assertGreaterEqual(len(drift_items), 1)
        migration_items = [item for item in sql["items"] if item["kind"] == "migration_check"]
        self.assertEqual(migration_items[0]["rollback_tested"], False)
        self.assertEqual(migration_items[0]["verification_status"], "PARTIAL")

        # Contracts and canons.
        contracts = model["overview"]["governance"]["contracts"]
        cvals = {m["id"]: m["value"] for m in contracts["measurements"]}
        self.assertEqual(cvals, {
            "contract_refs": 2,
            "contract_revisions": 1,
            "contract_consumers": 1,
            "contracts_resolved_to_git": 1,
            "contracts_unresolved_lineage": 1,
        })
        self.assertEqual(contracts["state"], "PARTIAL")
        lineage = [item["lineage_status"] for item in contracts["items"] if item["kind"] == "contract_ref"]
        self.assertIn("RESOLVED_TO_GIT", lineage)
        self.assertIn("UNRESOLVED", lineage)
        canons = model["overview"]["governance"]["canons"]
        self.assertEqual(canons["measurements"][0]["value"], 1)
        self.assertEqual(canons["items"][0]["canon_id"], "docs/roadmap-execution.md")

        # Continuity & independent acceptance.
        continuity = model["overview"]["governance"]["continuity"]
        c_measurements = {m["id"]: m for m in continuity["measurements"]}
        self.assertEqual(c_measurements["context_retention"]["value"], 0.78)
        self.assertEqual(c_measurements["context_retention"]["status"], "VALUE")
        self.assertEqual(c_measurements["Q07"]["status"], "PASS")
        independent = model["overview"]["governance"]["independent_acceptance"]
        i_meas = {m["id"]: m for m in independent["measurements"]}
        self.assertEqual(i_meas["required_independent_review"]["status"], "UNKNOWN")
        self.assertEqual(i_meas["production_authorization"]["status"], "BLOCKED")
        self.assertEqual(i_meas["mandatory_acceptance_criteria"]["status"], "PASS")
        self.assertEqual(i_meas["exact_sha_evidence_integrity"]["status"], "PASS")
        self.assertEqual(i_meas["accepted_outcomes"]["value"], "ACCEPT")

        # Coverage weighted values from governance telemetry fixture (never averaged, UNKNOWN not zero).
        coverage = model["code"]["coverage"]
        coverage_metrics = {m["id"]: m for m in coverage["metrics"]}
        self.assertEqual(coverage_metrics["coverage_lines"]["value"], 90.0)
        self.assertEqual(coverage_metrics["coverage_lines"]["status"], "VALUE")
        self.assertIn("900/1000", coverage_metrics["coverage_lines"]["display"])
        self.assertEqual(coverage_metrics["coverage_branches"]["value"], 40.0)
        self.assertEqual(coverage_metrics["coverage_branches"]["status"], "VALUE")
        self.assertEqual(coverage_metrics["coverage_functions"]["status"], "UNKNOWN")
        self.assertIsNone(coverage_metrics["coverage_functions"]["value"])
        self.assertEqual(coverage_metrics["coverage_functions"]["display"], "UNKNOWN")
        self.assertEqual(coverage_metrics["coverage_changed_lines"]["status"], "NOT_RUN")
        self.assertIsNone(coverage_metrics["coverage_changed_lines"]["value"])
        self.assertEqual(coverage_metrics["coverage_regression"]["status"], "NOT_RUN")
        self.assertIsNone(coverage_metrics["coverage_regression"]["value"])
        gov_rows = {row["metric"]: row for row in coverage["governance_rows"]}
        self.assertEqual((gov_rows["lines"]["status"], gov_rows["lines"]["covered"], gov_rows["lines"]["total"], gov_rows["lines"]["percent"]), ("VALUE", 900, 1000, 90.0))
        self.assertEqual((gov_rows["branches"]["status"], gov_rows["branches"]["covered"], gov_rows["branches"]["total"], gov_rows["branches"]["percent"]), ("VALUE", 40, 100, 40.0))
        self.assertEqual((gov_rows["functions"]["status"], gov_rows["functions"]["covered"], gov_rows["functions"]["total"], gov_rows["functions"]["percent"]), ("UNKNOWN", None, None, None))
        self.assertEqual(coverage["state"], "PARTIAL")

        # Quality metrics preserve PASS with null value, FAIL, UNKNOWN and NOT_RUN.
        quality = model["quality"]
        q_metrics = {m["id"]: m for m in quality["metrics"]}
        self.assertEqual((q_metrics["Q01"]["status"], q_metrics["Q01"]["value"]), ("PASS", 0.95))
        self.assertEqual((q_metrics["Q03"]["status"], q_metrics["Q03"]["value"]), ("PASS", None))
        self.assertEqual((q_metrics["Q04"]["status"], q_metrics["Q04"]["value"]), ("FAIL", 0.5))
        self.assertEqual((q_metrics["Q06"]["status"], q_metrics["Q06"]["value"]), ("UNKNOWN", None))
        self.assertEqual((q_metrics["Q10"]["status"], q_metrics["Q10"]["value"]), ("NOT_RUN", None))
        verdicts = {m["id"]: m for m in quality["verdicts"]}
        self.assertEqual(verdicts["quality_verdict"]["value"], "PASS")
        self.assertEqual(verdicts["resource_verdict"]["value"], "UNKNOWN")
        self.assertEqual(verdicts["overall_verdict"]["value"], "ACCEPT")
        q_gates = {m["id"]: m["status"] for m in quality["critical_gates"]}
        self.assertEqual(q_gates["required_independent_review"], "UNKNOWN")
        self.assertEqual(q_gates["production_authorization"], "NOT_RUN")
        self.assertEqual(q_gates["mandatory_tests"], "PASS")
        self.assertEqual(quality["state"], "PARTIAL")

        # Missing analytics => explicit UNKNOWN/PARTIAL, accepted_tasks from task_outcomes.
        kpis = {m["id"]: m for m in model["overview"]["metrics"]}
        self.assertEqual((kpis["accepted_tasks"]["value"], kpis["accepted_tasks"]["status"]), (1, "VALUE"))
        self.assertEqual((kpis["commits"]["status"], kpis["commits"]["value"]), ("UNKNOWN", None))
        self.assertEqual((kpis["provider_cost_usd"]["status"], kpis["provider_cost_usd"]["value"]), ("UNKNOWN", None))
        self.assertEqual(model["agents"]["state"], "UNKNOWN")
        self.assertEqual(model["agents"]["rows"], [])
        self.assertIsNone(model["agents"]["total_count"])
        self.assertEqual(model["models"]["state"], "PARTIAL")
        self.assertEqual(model["models"]["profiles"], [])
        self.assertEqual(model["models"]["comparisons"], [])
        self.assertEqual(model["code"]["repositories_commits"]["commits"], [])
        self.assertIn(model["code"]["state"], ("PARTIAL",))
        # Blockers include gates, architecture finding, data integrity issues.
        blockers = model["overview"]["blockers"]
        self.assertGreater(blockers["total_count"], 0)
        kinds = {item["kind"] for item in blockers["items"]}
        self.assertIn("governance_gate", kinds)
        self.assertIn("architecture_finding", kinds)
        self.assertIn("data_integrity_issue", kinds)
        self.assertEqual(blockers["state"], "PARTIAL")

    # ------------------------------------------------------------------
    # coverage weighted aggregation
    # ------------------------------------------------------------------

    def test_coverage_receipts_weighted_counts_never_averaged(self) -> None:
        schema = _load_schema()
        model = ac.build_view_model(coverage_receipt_paths=[str(COVERAGE_A), str(COVERAGE_B)])
        self.assertEqual(_validate(model, schema, schema), [])
        coverage = model["code"]["coverage"]
        rows = {row["metric"]: row for row in coverage["rows"]}
        # Weighted: lines (9+10)/(10+20)=19/30=63.33, NEVER average (90+50)/2=70.
        self.assertEqual((rows["lines"]["status"], rows["lines"]["covered"], rows["lines"]["total"], rows["lines"]["percent"]), ("VALUE", 19, 30, 63.33))
        self.assertEqual((rows["branches"]["status"], rows["branches"]["covered"], rows["branches"]["total"], rows["branches"]["percent"]), ("VALUE", 5, 10, 50.0))
        self.assertNotEqual(rows["branches"]["percent"], 66.67)
        self.assertEqual((rows["changed_lines"]["status"], rows["changed_lines"]["covered"], rows["changed_lines"]["total"], rows["changed_lines"]["percent"]), ("VALUE", 3, 4, 75.0))
        self.assertEqual((rows["functions"]["status"], rows["functions"]["covered"], rows["functions"]["total"]), ("UNKNOWN", None, None))
        self.assertEqual((rows["regression"]["status"], rows["regression"]["regression_flag"]), ("PASS", False))
        self.assertEqual((rows["lines"]["report_count"], rows["lines"]["counted_report_count"]), (2, 2))
        self.assertIn("never averaged", " ".join(rows["lines"]["notes"]).lower())
        metrics = {m["id"]: m for m in coverage["metrics"]}
        self.assertEqual((metrics["coverage_lines"]["value"], metrics["coverage_lines"]["status"]), (63.33, "VALUE"))
        self.assertIn("19/30", metrics["coverage_lines"]["display"])
        self.assertEqual((metrics["coverage_branches"]["value"], metrics["coverage_branches"]["status"]), (50.0, "VALUE"))
        self.assertEqual((metrics["coverage_changed_lines"]["value"], metrics["coverage_changed_lines"]["status"]), (75.0, "VALUE"))
        self.assertEqual((metrics["coverage_functions"]["status"], metrics["coverage_functions"]["value"]), ("UNKNOWN", None))
        self.assertEqual((metrics["coverage_regression"]["status"], metrics["coverage_regression"]["value"], metrics["coverage_regression"]["display"]), ("PASS", False, "No regression"))
        self.assertEqual(coverage["state"], "PARTIAL")  # functions UNKNOWN => not complete
        self.assertEqual(len(coverage["receipts"]), 2)
        receipt_ids = sorted(row["receipt_id"] for row in coverage["receipts"])
        self.assertEqual(receipt_ids, ["cr-05ec4b2a609d5f51", "cr-1dad0e7436a84d92"])
        for row in coverage["receipts"]:
            self.assertEqual(row["source_sha"], CANDIDATE)
            self.assertIn("sha", row["drilldown"]["references"][1])

        # Add a NOT_RUN receipt with null counts: aggregation stays PARTIAL, never zero-filled.
        model3 = ac.build_view_model(coverage_receipt_paths=[str(COVERAGE_A), str(COVERAGE_B), str(COVERAGE_NOT_RUN)])
        self.assertEqual(_validate(model3, schema, schema), [])
        cov3 = model3["code"]["coverage"]
        rows3 = {row["metric"]: row for row in cov3["rows"]}
        self.assertEqual((rows3["lines"]["status"], rows3["lines"]["covered"], rows3["lines"]["total"], rows3["lines"]["percent"]), ("PARTIAL", 19, 30, 63.33))
        self.assertEqual((rows3["lines"]["report_count"], rows3["lines"]["counted_report_count"], rows3["lines"]["not_run_report_count"]), (3, 2, 1))
        self.assertEqual((rows3["changed_lines"]["status"], rows3["changed_lines"]["covered"], rows3["changed_lines"]["total"]), ("PARTIAL", 3, 4))
        metrics3 = {m["id"]: m for m in cov3["metrics"]}
        self.assertEqual((metrics3["coverage_lines"]["status"], metrics3["coverage_lines"]["value"]), ("PARTIAL", 63.33))
        self.assertIn("PARTIAL", metrics3["coverage_lines"]["display"])
        self.assertEqual((metrics3["coverage_branches"]["status"], metrics3["coverage_branches"]["value"]), ("PARTIAL", 50.0))
        self.assertEqual((metrics3["coverage_functions"]["status"], metrics3["coverage_functions"]["value"]), ("UNKNOWN", None))
        self.assertEqual(cov3["state"], "PARTIAL")

        # Only NOT_RUN receipt: explicit NOT_RUN/nulls, never 0/PASS.
        model4 = ac.build_view_model(coverage_receipt_paths=[str(COVERAGE_NOT_RUN)])
        self.assertEqual(_validate(model4, schema, schema), [])
        cov4 = model4["code"]["coverage"]
        rows4 = {row["metric"]: row for row in cov4["rows"]}
        self.assertEqual((rows4["lines"]["status"], rows4["lines"]["covered"], rows4["lines"]["total"], rows4["lines"]["percent"]), ("NOT_RUN", None, None, None))
        self.assertEqual((rows4["branches"]["status"], rows4["branches"]["covered"]), ("NOT_RUN", None))
        self.assertEqual((rows4["regression"]["status"], rows4["regression"]["regression_flag"]), ("NOT_RUN", None))
        metrics4 = {m["id"]: m for m in cov4["metrics"]}
        self.assertEqual((metrics4["coverage_lines"]["status"], metrics4["coverage_lines"]["value"], metrics4["coverage_lines"]["display"]), ("NOT_RUN", None, "NOT_RUN"))
        self.assertEqual((metrics4["coverage_regression"]["status"], metrics4["coverage_regression"]["value"]), ("NOT_RUN", None))
        self.assertEqual(cov4["state"], "NOT_RUN")

    # ------------------------------------------------------------------
    # missing / invalid inputs
    # ------------------------------------------------------------------

    def test_missing_inputs_explicit_states_no_fake_zero(self) -> None:
        schema = _load_schema()

        # No inputs at all => DISCONNECTED everywhere, NOT_RUN quality/coverage, null values.
        model = ac.build_view_model()
        self.assertEqual(_validate(model, schema, schema), [])
        self.assertEqual(ac.validate_view_model(model), [])
        self.assertEqual(model["state"], "DISCONNECTED")
        self.assertEqual(model["connection"]["status"], "DISCONNECTED")
        self.assertEqual([n["state"] for n in model["navigation"]], ["DISCONNECTED"] * 4)
        self.assertEqual(model["overview"]["state"], "DISCONNECTED")
        self.assertEqual(model["code"]["state"], "DISCONNECTED")
        self.assertEqual(model["agents"]["state"], "DISCONNECTED")
        self.assertEqual(model["models"]["state"], "DISCONNECTED")
        self.assertEqual(model["quality"]["state"], "NOT_RUN")
        self.assertEqual(model["code"]["coverage"]["state"], "NOT_RUN")
        self.assertEqual(model["overview"]["blockers"]["state"], "DISCONNECTED")
        self.assertEqual(model["overview"]["blockers"]["status"], "DISCONNECTED")
        self.assertEqual(model["overview"]["projects"]["state"], "DISCONNECTED")
        self.assertEqual(model["overview"]["projects"]["items"], [])
        self.assertEqual([s["status"] for s in model["sources"]], ["MISSING", "MISSING", "NOT_RUN", "NOT_RUN"])
        for path, m in _measurements(model):
            self.assertIn(m["status"], ("DISCONNECTED", "NOT_RUN", "UNKNOWN"), path)
            self.assertIsNone(m["value"], path)
        self.assertNotIn('"value": 0', json.dumps(model, sort_keys=True))
        self.assertFalse(any(m["value"] == 0 for _, m in _measurements(model)))
        _assert_measurement_envelopes(self, model)

        # Missing explicit paths => MISSING sources, UNKNOWN screens, no fabricated values.
        missing = ac.build_view_model(
            telemetry_path=self.tmp / "missing-telemetry.json",
            analytics_path=self.tmp / "missing-analytics.json",
            coverage_receipt_paths=[str(self.tmp / "missing-coverage.json")],
            quality_receipt_paths=[str(self.tmp / "missing-quality.json")],
        )
        self.assertEqual(_validate(missing, schema, schema), [])
        self.assertEqual(missing["state"], "UNKNOWN")
        self.assertEqual([s["status"] for s in missing["sources"]], ["MISSING"] * 4)
        for key in ("overview", "code", "agents", "models"):
            self.assertEqual(missing[key]["state"], "UNKNOWN", key)
        self.assertEqual(missing["overview"]["blockers"]["status"], "UNKNOWN")
        self.assertEqual(missing["quality"]["state"], "UNKNOWN")
        self.assertEqual(missing["code"]["coverage"]["state"], "UNKNOWN")
        for path, m in _measurements(missing):
            if m["status"] in ("UNKNOWN", "NOT_RUN"):
                self.assertIsNone(m["value"], path)

        # Malformed JSON input => INVALID source, explicit INVALID/UNKNOWN states.
        bad_json = self.tmp / "bad.json"
        bad_json.write_text("{not valid json", encoding="utf-8")
        invalid = ac.build_view_model(telemetry_path=bad_json)
        self.assertEqual(_validate(invalid, schema, schema), [])
        self.assertEqual(invalid["sources"][0]["status"], "INVALID")
        self.assertIn("Invalid JSON", invalid["sources"][0]["detail"])
        self.assertIn(invalid["state"], ("INVALID", "UNKNOWN"))
        self.assertIn(invalid["overview"]["state"], ("INVALID", "UNKNOWN"))
        self.assertEqual(invalid["overview"]["projects"]["status"], "UNKNOWN")

        # Wrong schema (analytics summary is not a snapshot) => INVALID analytics source.
        summary_like = self.tmp / "summary.json"
        _write_json(summary_like, {"schema": "alphadev-analytics.summary/v1", "generated_at_utc": AS_OF})
        wrong_schema = ac.build_view_model(analytics_path=summary_like)
        self.assertEqual(wrong_schema["sources"][1]["status"], "INVALID")
        self.assertIn("Unsupported schema", wrong_schema["sources"][1]["detail"])
        self.assertIn(wrong_schema["models"]["state"], ("INVALID", "UNKNOWN"))
        self.assertEqual(wrong_schema["models"]["profiles"], [])

        # Telemetry-only: analytics-dependent values are UNKNOWN, never 0.
        telemetry = _build_telemetry(self.tmp)
        telemetry_only = ac.build_view_model(telemetry_path=telemetry)
        self.assertEqual(_validate(telemetry_only, schema, schema), [])
        kpis = {m["id"]: m for m in telemetry_only["overview"]["metrics"]}
        for mid in ("commits", "merge_requests", "deployments", "tokens_input", "tokens_output", "provider_cost_usd"):
            self.assertEqual(kpis[mid]["status"], "UNKNOWN", mid)
            self.assertIsNone(kpis[mid]["value"], mid)
        self.assertEqual(telemetry_only["agents"]["state"], "UNKNOWN")
        self.assertEqual(telemetry_only["models"]["state"], "PARTIAL")

    # ------------------------------------------------------------------
    # stale / wrong-SHA evidence preservation
    # ------------------------------------------------------------------

    def test_stale_and_wrong_sha_evidence_not_current(self) -> None:
        schema = _load_schema()
        stale_telemetry = _build_telemetry(
            self.tmp,
            name="stale-telemetry.json",
            as_of="2026-12-25T21:00:00Z",
            candidate=WRONG_CANDIDATE,
        )
        model = ac.build_view_model(
            telemetry_path=stale_telemetry,
            coverage_receipt_paths=[str(COVERAGE_A)],
            quality_receipt_paths=[str(QUALITY_FIXTURE)],
        )
        self.assertEqual(_validate(model, schema, schema), [])
        _assert_measurement_envelopes(self, model)

        sources = {src["kind"]: src for src in model["sources"]}
        self.assertEqual(sources["governance_telemetry"]["status"], "STALE")
        self.assertEqual(sources["governance_telemetry"]["freshness"]["status"], "STALE")
        self.assertEqual(sources["coverage_receipt"]["status"], "STALE")
        self.assertEqual(sources["coverage_receipt"]["freshness"]["status"], "STALE")
        self.assertEqual(sources["quality_receipt"]["status"], "STALE")
        self.assertEqual(sources["quality_receipt"]["freshness"]["status"], "STALE")
        self.assertNotEqual(model["state"], "OK")

        # Gates from stale/wrong-candidate telemetry stay STALE and are never current PASS.
        gates = {row["gate"]: row for row in model["overview"]["governance"]["gates"]["items"]}
        self.assertEqual(gates["architecture_integrity"]["status"], "STALE")
        self.assertFalse(gates["architecture_integrity"]["current_candidate_pass"])
        self.assertEqual(gates["architecture_integrity"]["freshness"]["status"], "STALE")
        for gate in gates.values():
            self.assertFalse(gate["current_candidate_pass"])
            self.assertIn(gate["status"], ("STALE",))
        gate_measurements = {m["id"]: m for m in model["overview"]["governance"]["gates"]["measurements"]}
        self.assertEqual(gate_measurements["gates_pass"]["value"], 0)
        self.assertEqual(gate_measurements["gates_stale"]["value"], 10)

        # Contract lineage records preserve candidate_match=false / current_pass_eligible=false.
        contract_items = model["overview"]["governance"]["contracts"]["items"]
        self.assertGreater(len(contract_items), 0)
        self.assertTrue(any(item.get("candidate_match") is False for item in contract_items))
        for item in contract_items:
            self.assertIs(item.get("current_pass_eligible"), False)
        canon_items = model["overview"]["governance"]["canons"]["items"]
        self.assertTrue(all(item.get("candidate_match") is False for item in canon_items))
        self.assertTrue(all(item.get("current_pass_eligible") is False for item in canon_items))

        # Stale quality receipt metrics/verdicts are demoted to STALE (original status preserved in notes).
        q_metrics = {m["id"]: m for m in model["quality"]["metrics"]}
        for qid in ("Q01", "Q04"):
            self.assertEqual(q_metrics[qid]["status"], "STALE", qid)
            self.assertIn("STALE", q_metrics[qid]["display"])
            self.assertTrue(any("Original status" in note for note in q_metrics[qid]["notes"]))
        verdicts = {m["id"]: m for m in model["quality"]["verdicts"]}
        self.assertEqual(verdicts["overall_verdict"]["status"], "STALE")
        independent = {m["id"]: m for m in model["overview"]["governance"]["independent_acceptance"]["measurements"]}
        self.assertEqual(independent["required_independent_review"]["status"], "STALE")
        self.assertEqual(model["quality"]["state"], "STALE")

        # Stale coverage receipt measurements demoted to STALE and block state STALE.
        coverage = model["code"]["coverage"]
        self.assertEqual(coverage["metrics"][0]["status"], "STALE")
        self.assertIn("STALE", coverage["metrics"][0]["display"])
        self.assertEqual(coverage["state"], "STALE")
        self.assertEqual(coverage["rows"][0]["freshness"]["status"], "STALE")

        # Data integrity issues collapse into explicit blocker rows with counts.
        integrity_blockers = [item for item in model["overview"]["blockers"]["items"] if item["kind"] == "data_integrity_issue"]
        self.assertGreaterEqual(len(integrity_blockers), 1)
        self.assertTrue(any(item.get("issue_count", 0) >= 1 for item in integrity_blockers))
        self.assertLess(len(integrity_blockers), 10)

        # Screen states reflect stale evidence (STALE/PARTIAL, never OK).
        self.assertIn(model["overview"]["state"], ("STALE", "PARTIAL"))
        self.assertIn(model["code"]["state"], ("STALE", "PARTIAL"))

    # ------------------------------------------------------------------
    # analytics snapshot / agents / models / code
    # ------------------------------------------------------------------

    def test_analytics_fixture_code_agents_models_and_no_scoring(self) -> None:
        schema = _load_schema()
        model = _render_fixture(self.tmp)
        self.assertEqual(_validate(model, schema, schema), [])
        _assert_measurement_envelopes(self, model)
        _assert_no_forbidden_keys(self, model)

        # Overview projects combine telemetry (X2B) and analytics-only (4Prime).
        projects = {row["id"]: row for row in model["overview"]["projects"]["items"]}
        self.assertEqual(sorted(projects), ["4Prime", "X2B"])
        self.assertEqual(projects["X2B"]["source_origin"], "governance_telemetry")
        self.assertEqual(projects["4Prime"]["source_origin"], "analytics_snapshot")
        self.assertEqual(projects["X2B"].get("analytics_source_id"), "analytics_snapshot:" + str(ANALYTICS_FIXTURE))
        kpis = {m["id"]: m for m in model["overview"]["metrics"]}
        self.assertEqual((kpis["accepted_tasks"]["value"], kpis["accepted_tasks"]["status"]), (1, "VALUE"))
        self.assertEqual((kpis["first_pass_acceptance"]["value"], kpis["first_pass_acceptance"]["status"]), (1.0, "VALUE"))
        self.assertEqual((kpis["active_agent_runs"]["value"], kpis["active_agent_runs"]["status"]), (1, "VALUE"))
        self.assertEqual((kpis["completed_agent_runs"]["value"], kpis["completed_agent_runs"]["status"]), (2, "PARTIAL"))
        self.assertEqual((kpis["commits"]["value"], kpis["commits"]["status"]), (2, "VALUE"))
        self.assertEqual((kpis["provider_cost_usd"]["status"], kpis["provider_cost_usd"]["value"]), ("UNKNOWN", None))
        self.assertEqual((kpis["deployments"]["status"], kpis["deployments"]["value"]), ("UNKNOWN", None))

        # Code: commits/MRs/pipelines/evidence + code metrics.
        code = model["code"]
        code_measurements = {m["id"]: m for m in code["measurements"]}
        self.assertEqual(code_measurements["loc_added"]["value"], 50)
        self.assertEqual(code_measurements["merge_requests_total"]["value"], 2)
        self.assertEqual(code_measurements["complexity"]["status"], "UNKNOWN")
        self.assertEqual(code_measurements["duplication_ratio"]["status"], "NOT_RUN")
        rc = code["repositories_commits"]
        self.assertEqual(rc["total_commits"], 2)
        self.assertEqual(len(rc["commits"]), 2)
        self.assertEqual(rc["total_repositories"], 2)
        commit_shas = sorted(row["sha"] for row in rc["commits"])
        self.assertEqual(commit_shas, ["c" * 40, "d" * 40])
        self.assertEqual(sorted({row["repository"] for row in rc["commits"]}), ["4prime/fixture-app", "x2b/fixture-repo"])
        self.assertIn("sha", [ref["kind"] for ref in rc["commits"][0]["drilldown"]["references"]])
        ci = code["ci_mr_evidence"]
        self.assertEqual(len(ci["merge_requests"]), 2)
        self.assertEqual(len(ci["pipelines"]), 2)
        self.assertGreaterEqual(len(ci["evidence"]), 1)
        self.assertEqual(sorted(mr["iid"] for mr in ci["merge_requests"]), [7, 25])
        self.assertEqual(sorted(p["pipeline_id"] for p in ci["pipelines"]), ["9001", "9002"])
        self.assertEqual(ci["merge_requests"][0]["provenance"]["freshness"]["status"], "CURRENT")

        # Agents: persistent AgentID/RoleID/TeamID, task, contracts/canons, context, violations, quality links.
        agents = model["agents"]
        self.assertEqual(agents["total_count"], 2)
        rows = {row["agent_id"]: row for row in agents["rows"]}
        self.assertEqual(sorted(rows), ["agent:executor:backend", "agent:reviewer:independent"])
        executor = rows["agent:executor:backend"]
        self.assertEqual(executor["role_id"], "executor")
        self.assertEqual(executor["team_id"], "UNKNOWN")
        self.assertEqual(executor["current_task"], "X2B-100")
        self.assertEqual(executor["current_task_status"], "VALUE")
        self.assertEqual(executor["task_class"], "Backend")
        self.assertEqual(executor["run_count"], 2)
        self.assertEqual(executor["run_status_counts"], {"COMPLETED": 2})
        self.assertEqual(executor["session_count"], 2)
        self.assertEqual(executor["model_profile_ids"], ["fixture-provider/deepseek-fixture[variant=max]"])
        self.assertEqual(executor["git"]["sha"], "c" * 40)
        self.assertEqual(executor["git"]["sha_status"], "VALUE")
        self.assertEqual(executor["git"]["branch"], None)
        self.assertEqual(executor["git"]["branch_status"], "UNKNOWN")
        self.assertEqual(executor["context"]["freshness"]["status"], "CURRENT")
        self.assertEqual(executor["context"]["checkpoint"]["status"], "UNKNOWN")
        self.assertEqual(executor["context"]["compaction"]["status"], "UNKNOWN")
        self.assertEqual(executor["contracts"]["owned"]["status"], "UNKNOWN")
        self.assertEqual(executor["contracts"]["consumed"]["status"], "UNKNOWN")
        self.assertEqual(executor["canons"]["status"], "VALUE")
        self.assertEqual(executor["canons"]["items"][0]["canon_id"], "docs/roadmap-execution.md")
        self.assertEqual(executor["violations"]["status"], "UNKNOWN")
        self.assertEqual(executor["quality_links"]["status"], "VALUE")
        self.assertGreaterEqual(len(executor["quality_links"]["items"]), 1)
        self.assertTrue(any(item.get("overall_verdict") == "ACCEPT" for item in executor["quality_links"]["items"]))
        self.assertIn("evidence/quality/quality-receipt.json", executor["evidence_links"])
        self.assertEqual(executor["quality_links"]["items"][0]["provenance"]["source_shas"][0], "2" * 40)
        reviewer = rows["agent:reviewer:independent"]
        self.assertEqual(reviewer["role_id"], "reviewer")
        self.assertEqual(reviewer["current_task"], "X2B-69")
        self.assertEqual(reviewer["task_class"], "DevOps")
        self.assertEqual(reviewer["run_count"], 1)
        self.assertEqual(reviewer["status"], "RUNNING")
        self.assertEqual(reviewer["quality_links"]["status"], "UNKNOWN")
        self.assertEqual(reviewer["model_profile_ids"], ["fixture-provider/claude-fixture[reasoning=high]"])
        agent_measurements = {m["id"]: m for m in agents["measurements"]}
        self.assertEqual((agent_measurements["unique_agents"]["value"], agent_measurements["unique_agents"]["status"]), (2, "VALUE"))
        self.assertEqual((agent_measurements["context_retention"]["status"], agent_measurements["context_retention"]["value"]), ("NOT_RUN", None))
        self.assertEqual((agent_measurements["recovery"]["status"], agent_measurements["recovery"]["value"]), ("UNKNOWN", None))
        self.assertEqual((agent_measurements["running_subagent_jobs"]["value"], agent_measurements["running_subagent_jobs"]["status"]), (0, "VALUE"))

        # Models: profiles, usage UNKNOWN, actual cost UNKNOWN, quality attribution UNKNOWN, comparison n=1.
        models = model["models"]
        profiles = {row["profile_id"]: row for row in models["profiles"]}
        self.assertEqual(sorted(profiles), [
            "fixture-provider/claude-fixture[reasoning=high]",
            "fixture-provider/deepseek-fixture[variant=max]",
        ])
        deepseek = profiles["fixture-provider/deepseek-fixture[variant=max]"]
        self.assertEqual(deepseek["provider"], "fixture-provider")
        self.assertEqual(deepseek["model_ids"], ["deepseek-fixture"])
        self.assertEqual(deepseek["version"], "2026-12")
        self.assertEqual(deepseek["reasoning_profile"], "max")
        self.assertEqual(deepseek["variant"], "max")
        self.assertEqual(deepseek["roles"], ["executor"])
        self.assertEqual(deepseek["task_classes"], ["DevOps"])
        self.assertEqual(len(deepseek["usage"]), 6)
        for usage_metric in deepseek["usage"]:
            self.assertEqual(usage_metric["status"], "UNKNOWN")
            self.assertIsNone(usage_metric["value"])
        qa = {m["id"]: m for m in deepseek["quality_attribution"]}
        for mid in ("accepted_outcomes", "quality_verdict", "first_pass", "rework_iterations", "context_retention"):
            self.assertEqual((qa[mid]["status"], qa[mid]["value"]), ("UNKNOWN", None), mid)
        claude = profiles["fixture-provider/claude-fixture[reasoning=high]"]
        self.assertEqual(claude["roles"], ["reviewer"])
        self.assertIsNone(claude["version"])
        self.assertEqual(claude["reasoning_profile"], "high")
        model_metrics = {m["id"]: m for m in models["measurements"]}
        self.assertEqual((model_metrics["opencode_tokens_input"]["value"], model_metrics["opencode_tokens_input"]["status"]), (1600, "VALUE"))
        self.assertEqual(model_metrics["opencode_tokens_reasoning"]["value"], 100)
        self.assertEqual((model_metrics["opencode_provider_cost_usd"]["status"], model_metrics["opencode_provider_cost_usd"]["value"]), ("UNKNOWN", None))
        self.assertEqual(model_metrics["benchmark_overall_verdict"]["value"], "INSUFFICIENT_EVIDENCE")
        self.assertEqual(model_metrics["benchmark_quality_verdict"]["value"], "INSUFFICIENT_EVIDENCE")
        self.assertEqual(model_metrics["benchmark_provider_cost_usd"]["status"], "UNKNOWN")
        self.assertEqual(len(models["comparisons"]), 1)
        comparison = models["comparisons"][0]
        self.assertEqual(comparison["dataset_id"], "fixture-bench-01")
        self.assertEqual(comparison["status"], "INSUFFICIENT_EVIDENCE")
        self.assertFalse(comparison["sufficient_evidence"])
        self.assertEqual(comparison["n_per_arm_min"], 1)
        self.assertEqual(comparison["arm_count"], 2)
        self.assertEqual(models["comparison_state"], "PARTIAL")
        for arm in comparison["arms"]:
            self.assertNotIn("rank", arm.get("blind_review") or {})
            self.assertEqual(arm["provider_cost_status"], "UNKNOWN")
            self.assertIsNone(arm["provider_cost_usd"])
            self.assertEqual(arm["oracle"]["status"], "PASS")

        # No rank/score/leaderboard keys or fields anywhere in the model or comparison text.
        _assert_no_forbidden_keys(self, model)
        self.assertNotIn('"rank"', json.dumps(model, sort_keys=True))
        self.assertNotIn('"quality_score"', json.dumps(model, sort_keys=True))
        self.assertNotIn("leaderboard", json.dumps(model, sort_keys=True).lower())

    def test_analytics_partial_zero_preserved_and_sufficient_comparison(self) -> None:
        schema = _load_schema()
        snapshot = json.loads(ANALYTICS_FIXTURE.read_text(encoding="utf-8"))
        snapshot["metrics"]["overview"]["accepted_tasks"]["value"] = 0
        snapshot["metrics"]["overview"]["accepted_tasks"]["status"] = "PARTIAL"
        snapshot["metrics"]["overview"]["accepted_tasks"]["notes"] = ["fixture: partial accepted evidence keeps zero explicit"]
        snapshot["metrics"]["agents"]["context_retention"]["status"] = "NOT_RUN"
        snapshot["metrics"]["agents"]["context_retention"]["value"] = None
        snapshot["metrics"]["agents"]["recovery"]["status"] = "UNKNOWN"
        snapshot["metrics"]["agents"]["recovery"]["value"] = None
        # Make benchmark repeated comparable records (n=2 per arm, PASS verdicts) for comparison gating.
        for bench in snapshot["benchmarks"]:
            bench["n_per_arm"] = 2
            bench["quality_verdict"] = "PASS"
            bench["resource_verdict"] = "PASS"
            bench["overall_verdict"] = "ACCEPT"
            bench["blind_review"] = {"label": "r", "verdict": "ACCEPT", "rank": 1, "score": 99}
        snap_path = self.tmp / "analytics-modified.json"
        _write_json(snap_path, snapshot)
        model = ac.build_view_model(analytics_path=snap_path)
        self.assertEqual(_validate(model, schema, schema), [])
        kpis = {m["id"]: m for m in model["overview"]["metrics"]}
        self.assertEqual((kpis["accepted_tasks"]["value"], kpis["accepted_tasks"]["status"], kpis["accepted_tasks"]["display"]), (0, "PARTIAL", "0 tasks (PARTIAL)"))
        agents = {m["id"]: m for m in model["agents"]["measurements"]}
        self.assertEqual((agents["context_retention"]["status"], agents["context_retention"]["value"], agents["context_retention"]["display"]), ("NOT_RUN", None, "NOT_RUN"))
        self.assertEqual((agents["recovery"]["status"], agents["recovery"]["value"], agents["recovery"]["display"]), ("UNKNOWN", None, "UNKNOWN"))
        # Comparison becomes COMPARABLE when repeated comparable evidence exists; still no ranking.
        comparisons = model["models"]["comparisons"]
        self.assertEqual(len(comparisons), 1)
        self.assertTrue(comparisons[0]["sufficient_evidence"])
        self.assertEqual(comparisons[0]["status"], "COMPARABLE")
        self.assertEqual(model["models"]["comparison_state"], "OK")
        self.assertNotIn("rank", comparisons[0]["arms"][0]["blind_review"])
        self.assertNotIn("score", comparisons[0]["arms"][0]["blind_review"])
        _assert_no_forbidden_keys(self, model)
        self.assertNotIn('"rank"', json.dumps(model, sort_keys=True))
        # Screen state for models still PARTIAL because per-profile attribution is UNKNOWN and quality is NOT_RUN.
        self.assertEqual(model["models"]["state"], "PARTIAL")

    # ------------------------------------------------------------------
    # quality receipts & invalid quality handling
    # ------------------------------------------------------------------

    def test_quality_receipt_input_and_missing_quality_states(self) -> None:
        schema = _load_schema()
        receipt = json.loads(QUALITY_FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(receipt["schema"], "alpha-wiki.engineering-quality.v1")
        self.assertIn("quality_score", receipt)  # source fixture contains scoring fields to prove stripping
        self.assertIn("rank", receipt)

        model = ac.build_view_model(quality_receipt_paths=[str(QUALITY_FIXTURE)])
        self.assertEqual(_validate(model, schema, schema), [])
        _assert_no_forbidden_keys(self, model)
        quality = model["quality"]
        self.assertEqual(quality["state"], "PARTIAL")
        self.assertEqual(quality["critical_gates"][0]["provenance"]["freshness"]["status"], "CURRENT")
        q = {m["id"]: m for m in quality["metrics"]}
        self.assertEqual((q["Q01"]["value"], q["Q01"]["status"]), (0.95, "PASS"))
        self.assertEqual((q["Q03"]["value"], q["Q03"]["status"]), (None, "PASS"))
        self.assertEqual((q["Q04"]["value"], q["Q04"]["status"]), (0.5, "FAIL"))
        self.assertEqual((q["Q10"]["status"], q["Q10"]["value"]), ("NOT_RUN", None))
        gates = {m["id"]: m["status"] for m in quality["critical_gates"]}
        self.assertEqual(gates["required_independent_review"], "UNKNOWN")
        self.assertEqual(gates["production_authorization"], "NOT_RUN")
        self.assertEqual(gates["mandatory_tests"], "PASS")
        self.assertEqual(len(quality["receipts"]), 1)
        receipt_row = quality["receipts"][0]
        self.assertEqual(receipt_row["task_id"], "X2B-100")
        self.assertEqual(receipt_row["first_pass"], True)
        self.assertEqual(receipt_row["rework_iterations"], 0)
        self.assertEqual(receipt_row["provenance"]["source_shas"][0], "2" * 40)
        self.assertEqual(receipt_row["provenance"]["candidate_shas"][0], CANDIDATE)
        self.assertIn("task", [ref["kind"] for ref in receipt_row["drilldown"]["references"]])
        # Blocker/quality text must not leak fixture scoring/ranking fields.
        raw = json.dumps(model, sort_keys=True)
        self.assertNotIn('"quality_score"', raw)
        self.assertNotIn('"rank"', raw)

        # Telemetry fixture without quality artifact => quality NOT_RUN (never PASS/zero).
        telemetry_no_quality = _build_telemetry(self.tmp, name="telemetry-no-quality.json", include_quality=False)
        missing_quality = ac.build_view_model(telemetry_path=telemetry_no_quality)
        self.assertEqual(_validate(missing_quality, schema, schema), [])
        self.assertEqual(missing_quality["quality"]["state"], "NOT_RUN")
        self.assertEqual(missing_quality["overview"]["quality"]["state"], "NOT_RUN")
        for qid, m in ((m["id"], m) for m in missing_quality["quality"]["metrics"]):
            self.assertEqual((m["status"], m["value"]), ("NOT_RUN", None), qid)
            self.assertEqual(m["display"], "NOT_RUN")
        for v in missing_quality["quality"]["verdicts"]:
            self.assertEqual((v["status"], v["value"]), ("NOT_RUN", None))
        for gate in missing_quality["quality"]["critical_gates"]:
            self.assertEqual((gate["status"], gate["value"]), ("NOT_RUN", None))

        # Invalid quality receipt (schema matches but required fields missing) => INVALID source/state.
        invalid_receipt = self.tmp / "invalid-quality.json"
        _write_json(invalid_receipt, {"schema": "alpha-wiki.engineering-quality.v1", "task_id": "X2B-100"})
        invalid = ac.build_view_model(quality_receipt_paths=[str(invalid_receipt)])
        self.assertEqual(_validate(invalid, schema, schema), [])
        self.assertEqual(invalid["sources"][3]["status"], "INVALID")
        self.assertIn("validation failed", invalid["sources"][3]["detail"])
        self.assertEqual(invalid["quality"]["state"], "INVALID")
        for m in invalid["quality"]["metrics"]:
            self.assertEqual((m["status"], m["value"]), ("NOT_RUN", None))

    # ------------------------------------------------------------------
    # CLI render
    # ------------------------------------------------------------------

    def test_cli_render_deterministic_output_exit_codes_and_safety(self) -> None:
        telemetry = _build_telemetry(self.tmp)
        out1 = self.tmp / "out" / "view-model-1.json"
        out2 = self.tmp / "out" / "view-model-2.json"
        common = [
            "render",
            "--telemetry", str(telemetry),
            "--analytics", str(ANALYTICS_FIXTURE),
            "--quality-receipt", str(QUALITY_FIXTURE),
            "--dataset-label", "SYNTHETIC FIXTURE CLI",
        ]
        result1 = _run_cli(*common, "--coverage-receipt", str(COVERAGE_A), "--coverage-receipt", str(COVERAGE_B), "--output", str(out1))
        self.assertEqual(result1.returncode, 0, result1.stderr)
        self.assertEqual(result1.stdout, "")
        self.assertTrue(out1.is_file())
        schema = _load_schema()
        model1 = json.loads(out1.read_text(encoding="utf-8"))
        self.assertEqual(_validate(model1, schema, schema), [])
        self.assertEqual(model1["dataset_label"], "SYNTHETIC FIXTURE CLI")
        # Reversed receipt flag order still yields identical bytes (deterministic input ordering).
        result2 = _run_cli(*common, "--coverage-receipt", str(COVERAGE_B), "--coverage-receipt", str(COVERAGE_A), "--output", str(out2))
        self.assertEqual(result2.returncode, 0, result2.stderr)
        self.assertEqual(out1.read_bytes(), out2.read_bytes())
        # Stdout render without --output emits the same bytes.
        stdout_result = _run_cli(*common, "--coverage-receipt", str(COVERAGE_A), "--coverage-receipt", str(COVERAGE_B))
        self.assertEqual(stdout_result.returncode, 0, stdout_result.stderr)
        self.assertEqual(stdout_result.stdout.encode("utf-8"), out1.read_bytes())
        # No volatile wall-clock timestamp appears; as_of comes from telemetry.
        self.assertEqual(model1["as_of"], AS_OF)

        # No inputs => exit 0, explicit DISCONNECTED output.
        empty_out = self.tmp / "empty.json"
        empty_result = _run_cli("render", "--output", str(empty_out))
        self.assertEqual(empty_result.returncode, 0, empty_result.stderr)
        empty_model = json.loads(empty_out.read_text(encoding="utf-8"))
        self.assertEqual(empty_model["state"], "DISCONNECTED")
        self.assertEqual(_validate(empty_model, schema, schema), [])

        # Missing paths => exit 0, explicit UNKNOWN/MISSING states.
        missing_out = self.tmp / "missing.json"
        missing_result = _run_cli(
            "render",
            "--telemetry", str(self.tmp / "does-not-exist.json"),
            "--analytics", str(self.tmp / "does-not-exist-analytics.json"),
            "--output", str(missing_out),
        )
        self.assertEqual(missing_result.returncode, 0, missing_result.stderr)
        missing_model = json.loads(missing_out.read_text(encoding="utf-8"))
        self.assertEqual(missing_model["state"], "UNKNOWN")
        self.assertEqual(missing_model["sources"][0]["status"], "MISSING")

        # Malformed JSON input => exit 1, output still emitted with INVALID source/state.
        bad_input = self.tmp / "bad-input.json"
        bad_input.write_text("{broken", encoding="utf-8")
        bad_out = self.tmp / "bad-out.json"
        bad_result = _run_cli("render", "--telemetry", str(bad_input), "--output", str(bad_out))
        self.assertEqual(bad_result.returncode, 1, bad_result.stderr)
        self.assertTrue(bad_out.is_file())
        bad_model = json.loads(bad_out.read_text(encoding="utf-8"))
        self.assertEqual(bad_model["sources"][0]["status"], "INVALID")

        # Usage errors => exit 2.
        self.assertEqual(_run_cli("render", "--as-of", "not-a-timestamp").returncode, 2)
        self.assertEqual(_run_cli("render", "--max-age-seconds", "-5").returncode, 2)
        self.assertEqual(_run_cli("bogus-command").returncode, 2)
        self.assertEqual(_run_cli("render", "--unknown-flag").returncode, 2)

        # Output must not overwrite an input source path.
        source_copy = self.tmp / "telemetry-copy.json"
        shutil.copy2(telemetry, source_copy)
        original_bytes = source_copy.read_bytes()
        overwrite_result = _run_cli("render", "--telemetry", str(source_copy), "--output", str(source_copy))
        self.assertEqual(overwrite_result.returncode, 2)
        self.assertIn("must not overwrite", overwrite_result.stderr)
        self.assertEqual(source_copy.read_bytes(), original_bytes)

        # Output write failure (target is a directory) => exit 2.
        dir_target = self.tmp / "a-directory"
        dir_target.mkdir()
        fail_result = _run_cli("render", "--telemetry", str(telemetry), "--output", str(dir_target))
        self.assertEqual(fail_result.returncode, 2)
        self.assertIn("error:", fail_result.stderr)

    # ------------------------------------------------------------------
    # HTTP server
    # ------------------------------------------------------------------

    def test_http_server_assets_api_404_traversal_and_loopback_only(self) -> None:
        telemetry = _build_telemetry(self.tmp)
        model = ac.build_view_model(telemetry_path=telemetry, analytics_path=ANALYTICS_FIXTURE)
        schema = _load_schema()
        self.assertEqual(_validate(model, schema, schema), [])

        # Non-loopback binds are refused.
        for bad_host in ("0.0.0.0", "192.168.1.10", "::", "example.com", ""):
            with self.assertRaises(ValueError, msg=bad_host):
                ac.make_server(bad_host, 0, model, CONSOLE_DIR)
        with self.assertRaises(ValueError):
            ac.make_server("127.0.0.1", 0, {"schema": "wrong"}, CONSOLE_DIR)
        with self.assertRaises(FileNotFoundError):
            ac.make_server("127.0.0.1", 0, model, self.tmp / "missing-console")

        server = ac.make_server("127.0.0.1", 0, model, CONSOLE_DIR, quiet=True)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"
        try:
            # Static assets.
            with urllib.request.urlopen(base + "/", timeout=5) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("text/html", response.headers["Content-Type"])
                self.assertEqual(response.headers["Cache-Control"], "no-cache")
                self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
                self.assertIn("Content-Security-Policy", response.headers)
                html = response.read().decode("utf-8")
                for needle in ("Overview", "Code", "Agents", "Models", "theme-toggle", "evidence-drawer", "app.js", "styles.css"):
                    self.assertIn(needle, html)
            with urllib.request.urlopen(base + "/styles.css", timeout=5) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("text/css", response.headers["Content-Type"])
                self.assertIn("--primary", response.read().decode("utf-8"))
            with urllib.request.urlopen(base + "/app.js", timeout=5) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("javascript", response.headers["Content-Type"])
                self.assertIn("/api/view-model", response.read().decode("utf-8"))
            # API view model.
            with urllib.request.urlopen(base + "/api/view-model", timeout=5) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("application/json", response.headers["Content-Type"])
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
                api_model = json.loads(response.read().decode("utf-8"))
                self.assertEqual(api_model, model)
                self.assertEqual(_validate(api_model, schema, schema), [])
            # Query string on API is ignored safely.
            with urllib.request.urlopen(base + "/api/view-model?x=1", timeout=5) as response:
                self.assertEqual(response.status, 200)
            # 404 for unknown paths.
            for bad_path in ("/nope", "/api/other", "/console/app.js", "/index.htm", "/app.js.map"):
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(base + bad_path, timeout=5)
                try:
                    self.assertEqual(caught.exception.code, 404, bad_path)
                finally:
                    caught.exception.close()
            # Traversal / encoded traversal attempts are blocked and never leak files.
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                for raw_path in (
                    "/..%2fscripts%2falphadev_console.py",
                    "/%2e%2e/scripts/alphadev_console.py",
                    "/console/../scripts/alphadev_console.py",
                    "/api/view-model/../../etc/passwd",
                    "/%2e%2e%2fconsole%2fapp.js",
                    "/..\\scripts\\alphadev_console.py",
                    "/%2e%2e%5cscripts%5calphadev_console.py",
                    "/etc/passwd%00.js",
                ):
                    connection.request("GET", raw_path)
                    resp = connection.getresponse()
                    body = resp.read().decode("utf-8", "replace")
                    self.assertIn(resp.status, (400, 404), raw_path)
                    self.assertNotIn("def build_view_model", body, raw_path)
                    self.assertNotIn("root:", body, raw_path)
                # Only GET/HEAD are allowed.
                connection.request("POST", "/api/view-model", body=b"{}")
                resp = connection.getresponse()
                resp.read()
                self.assertEqual(resp.status, 405)
                self.assertEqual(resp.getheader("Allow"), "GET, HEAD")
                # HEAD returns headers without body.
                connection.request("HEAD", "/api/view-model")
                resp = connection.getresponse()
                head_body = resp.read()
                self.assertEqual(resp.status, 200)
                self.assertEqual(head_body, b"")
                self.assertGreater(int(resp.getheader("Content-Length")), 0)
                self.assertEqual(resp.getheader("Cache-Control"), "no-store")
            finally:
                connection.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_cli_serve_validation_and_ephemeral_start(self) -> None:
        telemetry = _build_telemetry(self.tmp)
        model = ac.build_view_model(telemetry_path=telemetry)
        vm_path = self.tmp / "view-model.json"
        _write_json(vm_path, model)

        # Invalid startup configurations exit 2.
        self.assertEqual(_run_cli("serve", "--view-model", str(self.tmp / "absent.json"), "--port", "0").returncode, 2)
        self.assertEqual(_run_cli("serve", "--view-model", str(vm_path), "--host", "0.0.0.0", "--port", "0").returncode, 2)
        self.assertEqual(_run_cli("serve", "--view-model", str(vm_path), "--port", "70000").returncode, 2)
        self.assertEqual(_run_cli("serve", "--view-model", str(vm_path), "--console-dir", str(self.tmp / "no-console"), "--port", "0").returncode, 2)
        bad_vm = self.tmp / "bad-view-model.json"
        bad_vm.write_text('{"schema": "wrong"}', encoding="utf-8")
        self.assertEqual(_run_cli("serve", "--view-model", str(bad_vm), "--port", "0").returncode, 2)

        # Directory accept: view-model.json inside directory (and ambiguous directories rejected).
        dir_ok = self.tmp / "vm-dir"
        dir_ok.mkdir()
        _write_json(dir_ok / "view-model.json", model)
        self.assertEqual(ac._load_view_model_path(dir_ok)["schema"], "alphadev.console-view-model/1")
        dir_many = self.tmp / "vm-many"
        _write_json(dir_many / "a.json", model)
        _write_json(dir_many / "b.json", model)
        with self.assertRaises(ValueError):
            ac._load_view_model_path(dir_many)

        # CLI serve with ephemeral port: parse listening URL, GET /api/view-model, then terminate.
        proc = subprocess.Popen(
            [sys.executable, str(SCRIPT_PATH), "serve", "--view-model", str(vm_path), "--port", "0"],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            ready, _, _ = select.select([proc.stdout], [], [], 15)
            self.assertTrue(ready, "serve did not print listening URL in time")
            line = proc.stdout.readline().strip()
            self.assertIn("http://127.0.0.1:", line)
            match = re.search(r"http://127\.0\.0\.1:(\d+)/", line)
            self.assertIsNotNone(match, line)
            port = int(match.group(1))
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/view-model", timeout=5) as response:
                self.assertEqual(response.status, 200)
                served = json.loads(response.read().decode("utf-8"))
                self.assertEqual(served["schema"], "alphadev.console-view-model/1")
                self.assertEqual(served["overview"]["projects"]["items"][0]["id"], "X2B")
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as response:
                self.assertIn("AlphaDev Console", response.read().decode("utf-8"))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()

    # ------------------------------------------------------------------
    # frontend static contracts & syntax
    # ------------------------------------------------------------------

    def test_frontend_static_contracts_no_demo_data_and_js_syntax(self) -> None:
        index = (CONSOLE_DIR / "index.html").read_text(encoding="utf-8")
        app_js = (CONSOLE_DIR / "app.js").read_text(encoding="utf-8")
        styles = (CONSOLE_DIR / "styles.css").read_text(encoding="utf-8")
        schema = SCHEMA_PATH.read_text(encoding="utf-8")

        # HTML: four primary screens, theme toggle, evidence drawer, accessible semantics, CSP, no external URLs.
        for screen in ("overview", "code", "agents", "models"):
            self.assertIn(f'data-screen="{screen}"', index)
            self.assertIn(f'data-nav-state="{screen}"', index)
        for label in ("Overview", "Code", "Agents", "Models"):
            self.assertIn(f">{label}<", index)
        self.assertIn('id="theme-toggle"', index)
        self.assertIn('aria-pressed="false"', index)
        self.assertIn("<dialog", index)
        self.assertIn('id="evidence-drawer"', index)
        self.assertIn('aria-live="polite"', index)
        self.assertIn('Content-Security-Policy', index)
        self.assertIn('connect-src \'self\'', index)
        self.assertNotIn("http://", index)
        self.assertNotIn("https://", index)
        self.assertNotIn("onclick=", index.lower())
        self.assertNotIn("style=", index.lower())
        script_tags = re.findall(r"<script[^>]*>", index)
        self.assertEqual(len(script_tags), 1)
        self.assertIn('src="app.js"', script_tags[0])
        self.assertNotIn("innerHTML", index)

        # JS: no unsafe HTML sinks, only relative API fetch, theme persistence, drawer, states, safe URL validation.
        for forbidden in ("innerHTML", "outerHTML", "document.write", "eval(", "new Function", "insertAdjacentHTML", "srcdoc"):
            self.assertNotIn(forbidden, app_js)
        fetch_targets = re.findall(r"fetch\(([^,)]*)", app_js)
        self.assertEqual(len(fetch_targets), 1)
        self.assertEqual(fetch_targets[0].strip().strip('"').strip("'"), "/api/view-model")
        self.assertNotIn("http://", app_js)
        self.assertNotIn("https://", app_js)
        for needle in (
            "localStorage",
            "showModal",
            "textContent",
            "createTextNode",
            "safeUrl",
            "UNKNOWN",
            "NOT_RUN",
            "DISCONNECTED",
            "STALE",
            "PARTIAL",
            "ERROR",
            "Loading",
            "renderOverview",
            "renderCode",
            "renderAgents",
            "renderModels",
            "Evidence",
            "aria-label",
            "sourceHref",
            "role_assignment",
            "task_snapshot",
            "candidate_match",
            "X-Console-Source-Links",
            "api/source",
            "verification_status",
            "required_action",
        ):
            self.assertIn(needle, app_js, needle)
        self.assertIn("THEME_KEY", app_js)
        self.assertIn("alphadev-console-theme", app_js)
        # No hardcoded demo/fixture values or synthetic identifiers in UI assets.
        demo_tokens = ("X2B", "4Prime", "Alpha-Wiki", "fixture-provider", "900/1000", "63.33", "99%", "deepseek-fixture", "analytics-snapshot.json")
        for token in demo_tokens:
            self.assertNotIn(token, index, token)
            self.assertNotIn(token, app_js, token)
            self.assertNotIn(token, styles, token)

        # CSS: Shadcn-inspired variables, Indigo primary, light/dark, compact desktop-first, no external imports.
        self.assertIn("--primary: #4f46e5", styles)
        self.assertIn('[data-theme="dark"]', styles)
        self.assertIn("--background:", styles)
        self.assertIn("--border:", styles)
        self.assertIn("@media", styles)
        self.assertIn("prefers-reduced-motion", styles)
        self.assertNotIn("@import", styles)
        self.assertNotIn("url(http", styles)
        self.assertNotIn("http://", styles)
        self.assertNotIn("https://", styles)

        # Schema itself carries no scoring/ranking/leaderboard properties.
        schema_obj = json.loads(schema)
        _assert_no_forbidden_keys(self, schema_obj)

        # No secrets or credentials in new implementation files.
        secret_patterns = (
            re.compile(r"sk_(?:live|test)_[A-Za-z0-9]{8,}"),
            re.compile(r"BEGIN [A-Z ]*PRIVATE KEY"),
            re.compile(r"(?i)(api[_-]?key|access[_-]?token|password)\s*=\s*['\"][^'\"]{6,}['\"]"),
            re.compile(r"ghp_[A-Za-z0-9]{20,}"),
        )
        for name, content in (("scripts/alphadev_console.py", Path(ac.__file__).read_text(encoding="utf-8")), ("index.html", index), ("app.js", app_js), ("styles.css", styles), ("schema", schema)):
            for pattern in secret_patterns:
                self.assertIsNone(pattern.search(content), f"{name} matched {pattern.pattern}")

        # Python script makes no outbound network calls (only serves read-only local HTTP / read-only local validators).
        script_text = Path(ac.__file__).read_text(encoding="utf-8")
        for forbidden in ("urllib.request", "http.client", "requests.", "socket.create_connection", "curl ", "wget "):
            self.assertNotIn(forbidden, script_text, forbidden)
        self.assertIn("ThreadingHTTPServer", script_text)
        self.assertIn('LOOPBACK_HOSTS = {"127.0.0.1": "127.0.0.1", "localhost": "127.0.0.1", "::1": "::1"}', script_text)
        self.assertIn("_collect_local_view_model", script_text)
        self.assertIn("_collect_source_allowlist", script_text)

        # JS syntax check via node --check when node is available.
        node = shutil.which("node")
        if node is None:
            self.skipTest("node not available for node --check; static JS checks passed")
        result = subprocess.run([node, "--check", str(CONSOLE_DIR / "app.js")], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    # ------------------------------------------------------------------
    # V6-A10 local collector / live local wiring
    # ------------------------------------------------------------------

    def test_collect_local_fixture_deterministic_schema_and_source_links(self) -> None:
        schema = _load_schema()
        ext = self.tmp / "external-evidence.json"
        _write_json(ext, {"schema": "local.external/1", "note": "fixture external evidence"})
        repo, head = _make_local_repo(self.tmp, external_evidence=ext)
        out1 = self.tmp / "out1.json"
        out2 = self.tmp / "out2.json"
        first = _collect_cli(repo, "--no-validators", "--output", str(out1))
        self.assertEqual(first.returncode, 0, first.stderr)
        second = _collect_cli(repo, "--no-validators", "--output", str(out2))
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(out1.read_bytes(), out2.read_bytes(), "collect-local must be deterministic for unchanged inputs")
        model = json.loads(out1.read_text(encoding="utf-8"))
        self.assertEqual(_validate(model, schema, schema), [])
        self.assertEqual(ac.validate_view_model(model), [])
        _assert_measurement_envelopes(self, model)
        _assert_no_forbidden_keys(self, model)

        self.assertIn("REAL LOCAL REPOSITORY SNAPSHOT", model["dataset_label"])
        self.assertEqual(model["filters"]["candidate_sha"], head)
        self.assertEqual(model["as_of"], "2026-12-24T01:02:03Z")
        sources = {s["kind"]: s for s in model["sources"]}
        self.assertEqual(sources["governance_telemetry"]["status"], "OK")
        self.assertEqual(sources["governance_telemetry"]["freshness"]["status"], "CURRENT")
        self.assertEqual(sources["analytics_snapshot"]["status"], "MISSING")
        self.assertEqual(sources["coverage_receipt"]["status"], "NOT_RUN")
        self.assertEqual(sources["quality_receipt"]["status"], "NOT_RUN")
        self.assertTrue(all(s["candidate_shas"] for s in model["sources"]))

        metrics = {m["id"]: m for m in model["overview"]["metrics"]}
        self.assertEqual((metrics["runtime_status"]["status"], metrics["runtime_status"]["value"]), ("BLOCKED", "BLOCKED"))
        self.assertEqual((metrics["live_runtime_probe"]["status"], metrics["live_runtime_probe"]["value"]), ("NOT_RUN", None))
        self.assertEqual(metrics["accepted_tasks"]["status"], "UNKNOWN")
        self.assertIsNone(metrics["accepted_tasks"]["value"])

        repo_rows = model["code"]["repositories_commits"]["repositories"]
        self.assertEqual([row["kind"] for row in repo_rows].count("bounded_context"), 2)
        self.assertEqual(model["code"]["repositories_commits"]["total_repositories"], 2)
        repo_metrics = {m["id"]: m for m in model["code"]["repositories_commits"]["measurements"]}
        self.assertEqual((repo_metrics["repository_bounded_contexts"]["status"], repo_metrics["repository_bounded_contexts"]["value"]), ("VALUE", 2))
        self.assertEqual((repo_metrics["repository_modules"]["status"], repo_metrics["repository_modules"]["value"]), ("UNKNOWN", None))

        sql_metrics = {m["id"]: m for m in model["code"]["sql"]["measurements"]}
        self.assertEqual((sql_metrics["runtime_schema_drift"]["status"], sql_metrics["runtime_schema_drift"]["value"]), ("NOT_RUN", None))
        self.assertEqual((sql_metrics["migrations_rollback_tested"]["status"], sql_metrics["migrations_rollback_tested"]["value"]), ("UNKNOWN", None))
        self.assertEqual(sql_metrics["migration_checks"]["value"], 1)
        runtime_item = [i for i in model["code"]["sql"]["items"] if i.get("observation_id") == "runtime_schema_catalog"][0]
        self.assertEqual((runtime_item["drift_status"], runtime_item["verification_status"], runtime_item["freshness"]["status"]), ("NOT_RUN", "NOT_RUN", "UNKNOWN"))

        self.assertEqual(model["code"]["coverage"]["state"], "NOT_RUN")
        cov_metrics = {m["id"]: m for m in model["code"]["coverage"]["metrics"]}
        self.assertEqual(cov_metrics["coverage_lines"]["status"], "NOT_RUN")
        self.assertIsNone(cov_metrics["coverage_lines"]["value"])

        # Declared roles from AGENTS.md; agent/team/task bindings stay UNKNOWN.
        role_rows = [r for r in model["agents"]["rows"] if r.get("kind") == "role_assignment"]
        self.assertEqual(len(role_rows), 8)
        self.assertEqual(role_rows[0]["team_id"], "UNKNOWN")
        self.assertEqual(role_rows[0]["agent_id"], "UNKNOWN")
        self.assertEqual(role_rows[0]["task_links"], "UNKNOWN")
        self.assertIsNone(model["agents"]["total_count"])
        self.assertEqual(model["agents"]["state"], "PARTIAL")
        agent_metrics = {m["id"]: m for m in model["agents"]["measurements"]}
        self.assertEqual(agent_metrics["declared_ownership_roles"]["value"], 8)
        self.assertEqual(agent_metrics["declared_teams"]["status"], "UNKNOWN")

        # Evidence index rows preserve PRESENT/MISSING and external paths as provenance refs.
        evidence = {row["evidence_id"]: row for row in model["code"]["ci_mr_evidence"]["evidence"] if row.get("evidence_id")}
        self.assertEqual(evidence["EV-LOCAL-FILE"]["status"], "PRESENT")
        self.assertEqual(evidence["EV-LOCAL-MISSING"]["status"], "MISSING")
        self.assertEqual(evidence["EV-LOCAL-EXTERNAL"]["status"], "PRESENT")
        external_refs = [ref for _, ref in _all_refs(model) if ref.get("ref") == str(ext)]
        self.assertTrue(external_refs)
        self.assertTrue(all(ref["kind"] == "evidence" for ref in external_refs))

        # Source links: every relative source/contract/canon reference resolves in the repo.
        checked = 0
        for path, ref in _all_refs(model):
            if ref.get("kind") in ("source_file", "contract", "canon") and isinstance(ref.get("path"), str):
                ref_path = ref["path"]
                if ref_path.startswith("/") or ref_path == "(not provided)" or ":" in ref_path:
                    # External evidence artifacts / source labels are provenance refs, not relative source links.
                    if ref_path.startswith("/"):
                        self.assertTrue(Path(ref_path).exists(), f"{path}: external provenance ref missing {ref_path}")
                    continue
                self.assertTrue((repo / ref_path).exists(), f"{path}: broken relative source link {ref_path}")
                checked += 1
            if ref.get("kind") == "source_file" and isinstance(ref.get("ref"), str):
                ref_path = ref["ref"]
                if ref_path == "(not provided)" or ":" in ref_path:
                    continue
                if ref_path.startswith("/"):
                    self.assertTrue(Path(ref_path).exists(), f"{path}: external provenance ref missing {ref_path}")
                    continue
                self.assertTrue((repo / ref_path).exists(), f"{path}: broken source_file ref {ref_path}")
                checked += 1
        self.assertGreater(checked, 0)

        # Notes label limitations explicitly.
        notes = "\n".join(model["notes"])
        self.assertIn("Local architecture/SOLID/canon/SQL validators not executed", notes)
        self.assertIn("No live X-Plan/ITSPlan", notes)

    def test_collect_local_receipts_weighted_coverage_stale_qualification_and_tasks(self) -> None:
        schema = _load_schema()
        repo, head = _make_local_repo(self.tmp)
        artifacts = self.tmp / "artifacts"
        artifacts.mkdir(parents=True, exist_ok=True)
        cov_a = _coverage_receipt(artifacts / "coverage-a.json", receipt_id="cr-a", source_sha=head, line=(10, 20), branch=(2, 4), changed=(5, 10))
        cov_b = _coverage_receipt(artifacts / "coverage-b.json", receipt_id="cr-b", source_sha=head, observed_at="2026-12-24T01:00:10Z", line=(30, 40), branch=(3, 6), changed=(15, 20), repository_id="local-repo")
        qual = _qualification_receipt(artifacts / "qualification.json", source_sha="e" * 40)
        xplan = _xplan_snapshot(artifacts / "xplan-board.json")
        replay = _data_boundaries_receipt(artifacts / "replay.json", source_sha="d" * 40)
        out = self.tmp / "collect-artifacts.json"
        result = _collect_cli(
            repo,
            "--no-validators",
            "--coverage-receipt", str(cov_a),
            "--coverage-receipt", str(cov_b),
            "--qualification-receipt", str(qual),
            "--xplan-snapshot", str(xplan),
            "--data-boundaries-receipt", str(replay),
            "--output", str(out),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        model = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(_validate(model, schema, schema), [])
        _assert_no_forbidden_keys(self, model)
        _assert_measurement_envelopes(self, model)

        # Weighted counts across receipts (never averaged percentages: 66.67 != 62.5).
        cov = model["code"]["coverage"]
        rows = {row["metric"]: row for row in cov["rows"]}
        self.assertEqual((rows["lines"]["covered"], rows["lines"]["total"], rows["lines"]["percent"]), (40, 60, 66.67))
        self.assertEqual((rows["branches"]["covered"], rows["branches"]["total"], rows["branches"]["percent"]), (5, 10, 50.0))
        self.assertEqual((rows["changed_lines"]["covered"], rows["changed_lines"]["total"], rows["changed_lines"]["percent"]), (20, 30, 66.67))
        self.assertEqual(rows["lines"]["status"], "VALUE")
        self.assertEqual({r["gate_status"] for r in cov["receipts"]}, {"FAIL"})
        self.assertNotEqual(cov["state"], "OK")
        cov_metrics = {m["id"]: m for m in cov["metrics"]}
        self.assertEqual(cov_metrics["coverage_lines"]["value"], 66.67)
        self.assertEqual(cov_metrics["coverage_changed_lines"]["value"], 66.67)

        # Qualification receipt bound to an older SHA is stale/wrong-SHA; blockers and task snapshot are surfaced.
        overview_metrics = {m["id"]: m for m in model["overview"]["metrics"]}
        q_metric = overview_metrics["governance_qualification"]
        self.assertEqual(q_metric["value"], "NOT_QUALIFIED")
        self.assertEqual(q_metric["status"], "STALE")
        self.assertIn("STALE", q_metric["display"])
        self.assertEqual(overview_metrics["governance_qualification_checks"]["value"], 35)
        self.assertEqual(overview_metrics["xplan_board_tasks"]["value"], 3)
        self.assertIn("Done 1", overview_metrics["xplan_board_tasks"]["display"])
        blockers = model["overview"]["blockers"]["items"]
        q_blockers = [item for item in blockers if item.get("kind") == "qualification_blocker"]
        self.assertEqual(len(q_blockers), 1)
        self.assertEqual(q_blockers[0]["owner"], "Owner/DevOps")
        self.assertEqual(q_blockers[0]["required_action"], "Restore runtime and pollers; verify /api/agents.")
        self.assertEqual(q_blockers[0]["status"], "BLOCKED")
        x2b = [row for row in model["overview"]["projects"]["items"] if row["id"] == "X2B"][0]
        self.assertEqual(x2b["task_snapshot"]["total"], 3)
        self.assertEqual(x2b["task_snapshot"]["counts"], {"Done": 1, "In Progress": 1, "Todo": 1})
        self.assertEqual(x2b["task_snapshot"]["acceptance_status"], "UNKNOWN")
        acceptance = [r for r in model["overview"]["acceptance"]["records"] if r.get("evidence_kind") == "governance_qualification_receipt"]
        self.assertEqual(len(acceptance), 1)
        self.assertFalse(acceptance[0]["candidate_match"])
        self.assertEqual(acceptance[0]["status"], "NOT_QUALIFIED")

        # Replay receipt is historical/wrong-SHA (STALE) while static validation is NOT_RUN because validators were skipped.
        sql_items = {item.get("observation_id"): item for item in model["code"]["sql"]["items"] if item.get("kind") == "schema_observation"}
        replay_item = sql_items["data_boundaries_replay_receipt"]
        self.assertEqual((replay_item["drift_status"], replay_item["verification_status"], replay_item["freshness"]["status"], replay_item["candidate_match"]), ("NO_DRIFT", "PASS", "STALE", False))
        gates = {g["gate"]: g for g in model["overview"]["governance"]["gates"]["items"]}
        self.assertEqual((gates["data_boundaries_replay"]["status"], gates["data_boundaries_replay"]["current_candidate_pass"]), ("STALE", False))
        self.assertEqual((gates["runtime_live_services"]["status"], gates["runtime_live_services"]["current_candidate_pass"]), ("BLOCKED", False))
        self.assertEqual((gates["independent_governance_qualification"]["status"], gates["independent_governance_qualification"]["freshness"]["status"]), ("FAIL", "STALE"))

        # Wrong-SHA coverage receipt: STALE, candidate_match=false, original FAIL status/percentages preserved.
        wrong_cov = _coverage_receipt(artifacts / "coverage-old-sha.json", receipt_id="cr-old", source_sha="9" * 40)
        old_out = self.tmp / "collect-old-sha.json"
        old_res = _collect_cli(repo, "--no-validators", "--coverage-receipt", str(wrong_cov), "--output", str(old_out))
        self.assertEqual(old_res.returncode, 0, old_res.stderr)
        old_model = json.loads(old_out.read_text(encoding="utf-8"))
        self.assertEqual(_validate(old_model, schema, schema), [])
        old_sources = {s["kind"]: s for s in old_model["sources"]}
        self.assertEqual(old_sources["coverage_receipt"]["status"], "STALE")
        self.assertEqual(old_sources["coverage_receipt"]["freshness"]["status"], "STALE")
        self.assertIn("candidate_sha", old_sources["coverage_receipt"]["freshness"]["reason"] or "")
        old_cov = old_model["code"]["coverage"]
        self.assertEqual(old_cov["state"], "STALE")
        old_receipt = old_cov["receipts"][0]
        self.assertEqual((old_receipt["gate_status"], old_receipt["candidate_match"], old_receipt["freshness"]["status"]), ("FAIL", False, "STALE"))
        self.assertEqual(old_receipt["provenance"]["candidate_match"], False)
        old_rows = {r["metric"]: r for r in old_cov["rows"]}
        self.assertEqual((old_rows["lines"]["percent"], old_rows["branches"]["percent"], old_rows["changed_lines"]["status"]), (70.1, 60.57, "NOT_RUN"))
        self.assertEqual(old_rows["lines"]["freshness"]["status"], "STALE")
        old_metrics = {m["id"]: m for m in old_cov["metrics"]}
        self.assertEqual(old_metrics["coverage_lines"]["status"], "STALE")
        self.assertEqual(old_metrics["coverage_lines"]["value"], 70.1)
        self.assertIn("STALE", old_metrics["coverage_lines"]["display"])
        self.assertTrue(any("Original status" in note for note in old_metrics["coverage_lines"]["notes"]))

        # Stale by age (future reference timestamp) demotes measurements and source freshness.
        future_out = self.tmp / "collect-future.json"
        future_res = _collect_cli(repo, "--no-validators", "--as-of", "2026-12-27T00:00:00Z", "--xplan-snapshot", str(xplan), "--output", str(future_out))
        self.assertEqual(future_res.returncode, 0, future_res.stderr)
        future_model = json.loads(future_out.read_text(encoding="utf-8"))
        future_sources = {s["kind"]: s for s in future_model["sources"]}
        self.assertEqual(future_sources["governance_telemetry"]["status"], "STALE")
        self.assertEqual(future_model["overview"]["metrics"][0]["provenance"]["freshness"]["status"], "STALE")
        self.assertEqual(future_model["overview"]["projects"]["state"], "STALE")

        # Missing explicit coverage receipt remains MISSING/UNKNOWN, never zero.
        missing_out = self.tmp / "collect-missing.json"
        missing_res = _collect_cli(repo, "--no-validators", "--coverage-receipt", str(self.tmp / "does-not-exist.json"), "--output", str(missing_out))
        self.assertEqual(missing_res.returncode, 0, missing_res.stderr)
        missing_model = json.loads(missing_out.read_text(encoding="utf-8"))
        self.assertEqual(_validate(missing_model, schema, schema), [])
        missing_sources = {s["kind"]: s for s in missing_model["sources"]}
        self.assertEqual(missing_sources["coverage_receipt"]["status"], "MISSING")
        self.assertIn(missing_model["code"]["coverage"]["state"], ("UNKNOWN", "NOT_RUN"))
        missing_metrics = {m["id"]: m for m in missing_model["code"]["coverage"]["metrics"]}
        self.assertIsNone(missing_metrics["coverage_lines"]["value"])

        # Invalid/malformed supplied receipt is INVALID, exits 1, and is never silently accepted.
        bad = self.tmp / "bad-coverage.json"
        bad.write_text("{not json", encoding="utf-8")
        invalid_res = _collect_cli(repo, "--no-validators", "--coverage-receipt", str(bad))
        self.assertEqual(invalid_res.returncode, 1, invalid_res.stderr)
        invalid_model = json.loads(invalid_res.stdout)
        self.assertEqual(_validate(invalid_model, schema, schema), [])
        self.assertTrue(any(s["kind"] == "coverage_receipt" and s["status"] == "INVALID" for s in invalid_model["sources"]))
        self.assertEqual(invalid_model["code"]["coverage"]["state"], "INVALID")

    def test_collect_local_repository_guardrails_and_bad_usage(self) -> None:
        repo, head = _make_local_repo(self.tmp)
        inside = _collect_cli(repo, "--no-validators", "--output", str(repo / "should-not-write.json"))
        self.assertEqual(inside.returncode, 2)
        self.assertIn("outside --repo-root", inside.stderr)
        self.assertFalse((repo / "should-not-write.json").exists())
        bad_as_of = _collect_cli(repo, "--no-validators", "--as-of", "not-a-timestamp")
        self.assertEqual(bad_as_of.returncode, 2)
        negative = _collect_cli(repo, "--no-validators", "--max-age-seconds", "-1")
        self.assertEqual(negative.returncode, 2)
        missing_root = _collect_cli(self.tmp / "no-such-repo", "--no-validators")
        self.assertEqual(missing_root.returncode, 2)
        self.assertIn("not a directory", missing_root.stderr)
        self.assertEqual(_git(repo, "status", "--porcelain").stdout.strip(), "", "collection must not write to the repository")
        self.assertEqual(_git(repo, "rev-parse", "HEAD").stdout.strip(), head)

    def test_collect_local_real_repository_validators_and_source_links(self) -> None:
        schema = _load_schema()
        out = self.tmp / "real-repo.json"
        result = _collect_cli(REPO_ROOT, "--no-evidence-index", "--output", str(out), timeout=180.0)
        self.assertEqual(result.returncode, 0, result.stderr)
        model = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(_validate(model, schema, schema), [])
        self.assertEqual(ac.validate_view_model(model), [])
        _assert_measurement_envelopes(self, model)
        _assert_no_forbidden_keys(self, model)
        head = subprocess.run(["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=15).stdout.strip()
        self.assertEqual(model["filters"]["candidate_sha"], head)
        self.assertIn(head, model["dataset_label"] + json.dumps(model["sources"][0]))
        sources = {s["kind"]: s for s in model["sources"]}
        self.assertEqual(sources["governance_telemetry"]["status"], "OK")
        self.assertEqual(sources["analytics_snapshot"]["status"], "MISSING")
        source_links = {
            (ref.get("kind"), ref.get("path") or ref.get("ref"))
            for _, ref in _all_refs(model)
            if ref.get("kind") == "source_file" and isinstance(ref.get("path"), str)
        }
        self.assertIn(("source_file", "architecture/module-boundaries.json"), source_links)
        self.assertIn(("source_file", "AGENTS.md"), source_links)

        baseline_doc = json.loads((REPO_ROOT / "architecture" / "dependency-baseline.json").read_text(encoding="utf-8"))
        baseline_snapshot = baseline_doc["inventory_snapshot"]
        repo_rows = [row for row in model["code"]["repositories_commits"]["repositories"] if row.get("kind") == "repository_inventory"]
        self.assertEqual(len(repo_rows), 1)
        repo_row = repo_rows[0]
        self.assertEqual(repo_row["commit_sha"], head)
        self.assertGreaterEqual(repo_row["modules"], 90)
        self.assertEqual(repo_row["bounded_contexts"], 11)
        self.assertEqual(repo_row["target_repositories_proposed"], 11)
        self.assertFalse(repo_row["physical_split_performed"])
        self.assertEqual(len([r for r in model["code"]["repositories_commits"]["repositories"] if r.get("kind") == "bounded_context"]), 11)

        arch = model["code"]["architecture_solid"]
        checks = {item["check_id"]: item for item in arch["items"]}
        self.assertEqual(checks["module_architecture_ratchet"]["verification_status"], "PASS")
        self.assertEqual(
            checks["module_architecture_ratchet"]["violations_count"],
            len(baseline_doc["baseline_violations"]),
        )
        self.assertEqual(checks["architecture_governance"]["verification_status"], "PASS")
        self.assertEqual(checks["architecture_governance"]["violations_count"], 0)
        self.assertEqual(checks["solid_governance_static_ratchet"]["verification_status"], "PASS")
        self.assertEqual(checks["solid_governance_static_ratchet"]["findings_count"], 0)
        self.assertEqual(arch["findings"], [])
        arch_metrics = {m["id"]: m for m in arch["measurements"]}
        self.assertEqual(arch_metrics["solid_review"]["status"], "NOT_RUN")
        self.assertIsNone(arch_metrics["solid_review"]["value"])
        repo_metrics = {m["id"]: m for m in model["code"]["repositories_commits"]["measurements"]}
        self.assertEqual(
            (
                repo_metrics["repository_modules"]["value"],
                repo_metrics["repository_baseline_violations"]["value"],
                repo_metrics["repository_new_violations"]["value"],
            ),
            (
                baseline_snapshot["module_count"],
                baseline_snapshot["violation_count"],
                0,
            ),
        )

        canon_items = model["overview"]["governance"]["canons"]["items"]
        contract_items = model["code"]["contracts"]["items"]
        self.assertGreaterEqual(len(canon_items), 40)
        self.assertTrue(any(item.get("contract_id") == "contracts/console-view-model.schema.json" for item in contract_items))
        self.assertTrue(any(item.get("kind") == "contract_revision" for item in contract_items))
        self.assertTrue(any(item.get("kind") == "contract_ref" and item.get("lineage_status") == "RESOLVED_TO_GIT" for item in contract_items))

        sql_metrics = {m["id"]: m for m in model["code"]["sql"]["measurements"]}
        self.assertEqual((sql_metrics["schema_observations"]["value"], sql_metrics["runtime_schema_drift"]["status"], sql_metrics["runtime_schema_drift"]["value"]), (2, "NOT_RUN", None))
        migration_files = list((REPO_ROOT / "database" / "alphadev").glob("*/migrations/*.sql"))
        self.assertEqual((sql_metrics["migration_checks"]["value"], sql_metrics["migrations_rollback_tested"]["status"], sql_metrics["migrations_rollback_tested"]["value"]), (len(migration_files), "UNKNOWN", None))
        static_obs = [i for i in model["code"]["sql"]["items"] if i.get("observation_id") == "data_boundaries_static"][0]
        self.assertEqual((static_obs["drift_status"], static_obs["verification_status"], static_obs["freshness"]["status"]), ("NO_DRIFT", "PASS", "CURRENT"))
        runtime_obs = [i for i in model["code"]["sql"]["items"] if i.get("observation_id") == "runtime_schema_catalog"][0]
        self.assertEqual((runtime_obs["drift_status"], runtime_obs["verification_status"], runtime_obs["freshness"]["status"]), ("NOT_RUN", "NOT_RUN", "UNKNOWN"))

        role_rows = [r for r in model["agents"]["rows"] if r.get("kind") == "role_assignment"]
        self.assertEqual(len(role_rows), 8)
        overview_metrics = {m["id"]: m for m in model["overview"]["metrics"]}
        self.assertEqual((overview_metrics["runtime_status"]["status"], overview_metrics["runtime_status"]["value"]), ("BLOCKED", "BLOCKED"))
        self.assertEqual((overview_metrics["live_runtime_probe"]["status"], overview_metrics["live_runtime_probe"]["value"]), ("NOT_RUN", None))
        self.assertEqual(model["code"]["coverage"]["state"], "NOT_RUN")

        # Every repo-relative source/contract/canon link in the real view model must resolve.
        checked = 0
        for path, ref in _all_refs(model):
            if ref.get("kind") in ("source_file", "contract", "canon"):
                ref_path = ref.get("path") or ref.get("ref")
                if isinstance(ref_path, str) and not ref_path.startswith(("/", "http://", "https://")) and "://" not in ref_path and ":" not in ref_path and ref_path != "(not provided)":
                    if ref_path.endswith("@") or "@" in ref_path:
                        continue
                    self.assertTrue((REPO_ROOT / ref_path).exists(), f"{path}: broken source link {ref_path}")
                    checked += 1
                if isinstance(ref.get("path"), str):
                    self.assertFalse(ref["path"].startswith("/"), f"{path}: absolute path on source link")
        self.assertGreater(checked, 10)

    def test_serve_repo_root_allowlisted_source_endpoint_and_no_repo_fallback(self) -> None:
        repo, head = _make_local_repo(self.tmp)
        out = self.tmp / "serve-model.json"
        result = _collect_cli(repo, "--no-validators", "--output", str(out))
        self.assertEqual(result.returncode, 0, result.stderr)
        model = json.loads(out.read_text(encoding="utf-8"))
        unlisted = repo / "UNLISTED.txt"
        unlisted.write_text("not referenced by the view model\n", encoding="utf-8")
        server = ac.make_server("127.0.0.1", 0, model, CONSOLE_DIR, quiet=True, repo_root=repo)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        port = server.server_address[1]

        def request(path: str) -> tuple[int, dict[str, str], bytes]:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                conn.request("GET", path)
                resp = conn.getresponse()
                body = resp.read()
                headers = {k.lower(): v for k, v in resp.getheaders()}
                return resp.status, headers, body
            finally:
                conn.close()

        try:
            status, headers, _body = request("/api/view-model")
            self.assertEqual(status, 200)
            self.assertEqual(headers.get("x-console-source-links"), "enabled")
            status, headers, body = request("/api/source?path=AGENTS.md")
            self.assertEqual(status, 200)
            self.assertIn("text/plain", headers.get("content-type", ""))
            self.assertIn(b"Ownership directions", body)
            status, _headers, body = request("/api/source?path=architecture/module-boundaries.json")
            self.assertEqual(status, 200)
            self.assertIn(b"alphadev.module-architecture-policy/v1", body)
            for bad in (
                "/api/source?path=../outside.txt",
                "/api/source?path=%2e%2e%2foutside.txt",
                "/api/source?path=docs/operations/missing.md",
                "/api/source?path=UNLISTED.txt",
                "/api/source?path=/etc/passwd",
                "/api/source",
            ):
                status, _headers, _body = request(bad)
                self.assertEqual(status, 404, bad)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        server2 = ac.make_server("127.0.0.1", 0, model, CONSOLE_DIR, quiet=True)
        thread2 = threading.Thread(target=server2.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread2.start()
        port2 = server2.server_address[1]
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port2, timeout=10)
            try:
                conn.request("GET", "/api/view-model")
                resp = conn.getresponse()
                resp.read()
                headers = {k.lower(): v for k, v in resp.getheaders()}
                self.assertEqual(resp.status, 200)
                self.assertNotIn("x-console-source-links", headers)
                conn.request("GET", "/api/source?path=AGENTS.md")
                resp2 = conn.getresponse()
                resp2.read()
                self.assertEqual(resp2.status, 404)
            finally:
                conn.close()
        finally:
            server2.shutdown()
            server2.server_close()
            thread2.join(timeout=5)

    def test_schema_rejects_forbidden_scoring_fields_and_invalid_structure(self) -> None:
        schema = _load_schema()
        model = ac.build_view_model()
        # Top-level extra property rejected (additionalProperties false).
        broken = copy.deepcopy(model)
        broken["rank"] = 1
        self.assertTrue(_validate(broken, schema, schema))
        broken = copy.deepcopy(model)
        broken["schema"] = "something-else"
        self.assertTrue(_validate(broken, schema, schema))
        broken = copy.deepcopy(model)
        broken["overview"]["state"] = "SUPER_READY"
        self.assertTrue(_validate(broken, schema, schema))
        # Invalid provenance SHA rejected.
        good = _render_fixture(self.tmp)
        self.assertEqual(_validate(good, schema, schema), [])
        broken = copy.deepcopy(good)
        broken["overview"]["metrics"][0]["provenance"]["source_shas"] = ["not-a-sha"]
        self.assertTrue(_validate(broken, schema, schema))


    # ------------------------------------------------------------------
    # V7-A01 service connectivity view block
    # ------------------------------------------------------------------

    def _make_service_fixture_repo(self) -> tuple[Path, str]:
        repo = self.tmp / "service-fixture-repo"
        shutil.copytree(SERVICE_FIXTURE_DIR, repo)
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

    def test_services_block_missing_inputs_stays_not_run_and_schema_valid(self) -> None:
        schema = _load_schema()
        self.assertIn("services", schema["required"])
        self.assertIn("services", schema["properties"])
        self.assertIn("services_block", schema["$defs"])
        model = ac.build_view_model()
        self.assertEqual(_validate(model, schema, schema), [])
        self.assertEqual(ac.validate_view_model(model), [])
        services = model["services"]
        self.assertEqual(services["state"], "NOT_RUN")
        self.assertEqual(services["dataset_schema"], "alphadev.service-connectivity/1")
        self.assertIsNone(services["service_count"])
        self.assertIsNone(services["required_service_count"])
        self.assertIsNone(services["link_count"])
        self.assertIsNone(services["required_link_count"])
        self.assertEqual(services["services"], [])
        self.assertEqual(services["links"], [])
        self.assertEqual(services["measurements"][0]["status"], "NOT_RUN")
        self.assertIsNone(services["measurements"][0]["value"])

        rendered = _render_fixture(self.tmp)
        self.assertEqual(_validate(rendered, schema, schema), [])
        self.assertEqual(rendered["services"]["state"], "NOT_RUN")
        _assert_measurement_envelopes(self, rendered)
        _assert_no_forbidden_keys(self, rendered)

    def test_collect_local_fixture_services_view_model_deterministic_and_traceable(self) -> None:
        schema = _load_schema()
        repo, head = self._make_service_fixture_repo()
        as_of = "2026-12-24T15:00:00Z"
        out1 = self.tmp / "service-model-1.json"
        out2 = self.tmp / "service-model-2.json"
        first = _collect_cli(repo, "--no-validators", "--as-of", as_of, "--output", str(out1))
        self.assertEqual(first.returncode, 0, first.stderr)
        second = _collect_cli(repo, "--no-validators", "--as-of", as_of, "--output", str(out2))
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(out1.read_bytes(), out2.read_bytes(), "service view collection must be deterministic")
        model = json.loads(out1.read_text(encoding="utf-8"))
        self.assertEqual(_validate(model, schema, schema), [])
        self.assertEqual(ac.validate_view_model(model), [])
        _assert_measurement_envelopes(self, model)
        _assert_no_forbidden_keys(self, model)
        self.assertEqual(model["filters"]["candidate_sha"], head)
        self.assertEqual(model["as_of"], as_of)

        services = model["services"]
        self.assertEqual(services["state"], "PARTIAL")
        self.assertEqual(services["observed_at"], as_of)
        self.assertEqual(services["service_count"], 20)
        self.assertEqual(services["required_service_count"], 18)
        self.assertEqual(services["link_count"], 40)
        self.assertEqual(services["required_link_count"], 39)
        self.assertEqual(len(services["services"]), 20)
        self.assertEqual(len(services["links"]), 40)
        self.assertEqual(services["dataset_schema"], "alphadev.service-connectivity/1")

        measurements = {m["id"]: m for m in services["measurements"]}
        self.assertEqual(measurements["service_connectivity_services"]["value"], 20)
        self.assertEqual(measurements["service_connectivity_required_services"]["value"], 18)
        self.assertEqual(measurements["service_connectivity_links"]["value"], 40)
        self.assertEqual(measurements["service_connectivity_required_links"]["value"], 39)
        self.assertEqual(measurements["service_connectivity_links_blocked"]["value"], 5)
        self.assertEqual(measurements["service_connectivity_links_partial"]["value"], 14)
        self.assertEqual(measurements["service_connectivity_links_pass"]["value"], 20)
        self.assertEqual(measurements["service_connectivity_links_not_run"]["value"], 1)
        self.assertEqual(measurements["service_connectivity_end_to_end_pass"]["value"], 0)
        self.assertEqual(measurements["service_connectivity_services_ready"]["value"], 1)
        self.assertEqual(measurements["service_connectivity_services_blocked"]["value"], 4)
        self.assertEqual(measurements["service_connectivity_links"]["status"], "VALUE")

        service_rows = {row["service_id"]: row for row in services["services"]}
        link_rows = {row["id"]: row for row in services["links"]}
        self.assertEqual(service_rows["temporal"]["runtime"]["readiness"], "DEGRADED")
        self.assertEqual(service_rows["railway"]["runtime"]["readiness"], "BLOCKED")
        self.assertEqual(service_rows["harness2"]["runtime"]["readiness"], "BLOCKED")
        self.assertEqual(service_rows["agent-factory"]["runtime"]["readiness"], "BLOCKED")
        self.assertEqual(service_rows["postgresql"]["runtime"]["readiness"], "BLOCKED")
        self.assertEqual(service_rows["git"]["runtime"]["readiness"], "READY")
        self.assertEqual(service_rows["x-plan"]["runtime"]["readiness"], "DEGRADED")
        for row in services["services"]:
            self.assertEqual(row["kind"], "service")
            self.assertIn("provenance", row)
            self.assertIn("drilldown", row)
            for key in ("latency_p50_ms", "latency_p95_ms", "error_rate", "recovery_time_ms"):
                self.assertIsNone(row["performance"][key], row["service_id"])
            self.assertNotEqual(row["qualification"]["end_to_end"], "PASS", row["service_id"])

        # Stale / wrong-SHA handling is explicit and preserves original statuses.
        console_row = service_rows["console"]
        self.assertEqual(console_row["provenance"]["candidate_match"], False)
        self.assertEqual(console_row["provenance"]["freshness"]["status"], "STALE")
        self.assertEqual(console_row["git_sha"], "5" * 40)
        self.assertNotEqual(console_row["runtime"]["readiness"], "UNKNOWN")  # original derived readiness retained
        self.assertTrue(any("STALE" in note for note in console_row["notes"]))
        runtime_row = service_rows["temporal"]
        self.assertEqual(runtime_row["provenance"]["freshness"]["status"], "STALE")
        self.assertEqual(runtime_row["runtime"]["readiness"], "DEGRADED")
        self.assertEqual(service_rows["git"]["provenance"]["candidate_match"], True)
        self.assertEqual(service_rows["git"]["provenance"]["freshness"]["status"], "CURRENT")

        temporal_link = link_rows["link:agent-factory->temporal"]
        self.assertEqual(temporal_link["connectivity"], "BLOCKED")
        self.assertEqual(temporal_link["owner"], "Owner/DevOps")
        self.assertIn("0 pollers", temporal_link["reason"])
        self.assertIn("python3 -m unittest tests.unit.test_service_topology", temporal_link["verification"]["ref"])
        self.assertEqual(temporal_link["provenance"]["freshness"]["status"], "STALE")
        harness_link = link_rows["link:platform->harness2"]
        self.assertEqual(harness_link["connectivity"], "BLOCKED")
        self.assertIn("SSH_TRANSPORT_UNAVAILABLE", harness_link["reason"])
        pg_link = link_rows["link:governance->postgresql"]
        self.assertEqual(pg_link["connectivity"], "BLOCKED")
        self.assertIn("OWNER_DSN_AUTHORIZATION_REQUIRED", pg_link["reason"])
        contract_link = link_rows["link:console->contracts"]
        self.assertEqual(contract_link["connectivity"], "PASS")
        self.assertIn("Release candidate BOM pins build dependency", contract_link["reason"])
        self.assertEqual(contract_link["evidence_ref"], "release/integration-receipt.json#checks.dependency_graph")

        # Source-file drill-down links resolve in the fixture repo and are allowlisted.
        allowlist = ac._collect_source_allowlist(model, repo)
        self.assertIn("docs/operations/RUNTIME_REGISTRY.md", allowlist)
        self.assertIn("release/integration-receipt.json", allowlist)
        checked = 0
        for _path, ref in _all_refs(model):
            if ref.get("kind") in ("source_file", "contract", "canon") and isinstance(ref.get("path"), str):
                ref_path = ref["path"]
                if ref_path.startswith("/") or ref_path == "(not provided)" or ":" in ref_path:
                    continue
                if ref_path and not ref_path.startswith("contracts/"):
                    self.assertTrue((repo / ref_path).exists(), f"broken service source link {ref_path}")
                    checked += 1
            if ref.get("kind") == "source_file" and isinstance(ref.get("ref"), str):
                ref_path = ref["ref"]
                if ref_path.startswith("/") or ref_path == "(not provided)" or ":" in ref_path:
                    continue
                if ref_path and "*" not in ref_path:
                    self.assertTrue((repo / ref_path).exists(), f"broken service source ref {ref_path}")
                    checked += 1
        self.assertGreater(checked, 0)
        # No absolute path or secret values leak into the generated service block/measurements.
        service_text = json.dumps(services, sort_keys=True)
        self.assertNotIn(str(self.tmp), service_text)
        self.assertNotIn("/Users/", service_text)
        self.assertNotIn("/private/var/", service_text)
        self.assertTrue(any("Service connectivity derived read-only" in note for note in model["notes"]))

    def test_services_view_missing_evidence_not_pass_and_stale_rows_explicit(self) -> None:
        schema = _load_schema()
        repo, _head = self._make_service_fixture_repo()
        shutil.rmtree(repo / "evidence")
        (repo / "docs" / "operations" / "EVIDENCE_INDEX.json").unlink()
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "fixture: remove evidence")
        out = self.tmp / "service-model-missing-evidence.json"
        result = _collect_cli(repo, "--no-validators", "--as-of", "2026-12-24T15:00:00Z", "--output", str(out))
        self.assertEqual(result.returncode, 0, result.stderr)
        model = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(_validate(model, schema, schema), [])
        _assert_measurement_envelopes(self, model)
        services = model["services"]
        rows = {row["service_id"]: row for row in services["services"]}
        links = {row["id"]: row for row in services["links"]}
        self.assertEqual(rows["temporal"]["runtime"]["readiness"], "UNKNOWN")
        self.assertEqual(rows["railway"]["runtime"]["readiness"], "UNKNOWN")
        self.assertEqual(rows["harness2"]["runtime"]["readiness"], "UNKNOWN")
        self.assertEqual(rows["postgresql"]["runtime"]["readiness"], "UNKNOWN")
        self.assertEqual(rows["x-plan"]["runtime"]["readiness"], "UNKNOWN")
        self.assertEqual(rows["harness2"]["qualification"]["live_integration"], "UNKNOWN")
        for link_id in (
            "link:agent-factory->temporal",
            "link:agent-factory->railway",
            "link:platform->harness2",
            "link:governance->postgresql",
            "link:platform->postgresql",
            "link:x-plan->gitlab",
        ):
            link = links[link_id]
            self.assertNotEqual(link["connectivity"], "PASS", link_id)
            self.assertIn(link["connectivity"], ("UNKNOWN", "NOT_RUN"), link_id)
            self.assertTrue(link["reason"])
        self.assertEqual(rows["console"]["provenance"]["candidate_match"], False)
        self.assertEqual(rows["console"]["provenance"]["freshness"]["status"], "STALE")
        metrics = {m["id"]: m for m in services["measurements"]}
        self.assertEqual(metrics["service_connectivity_links_blocked"]["value"], 0)
        self.assertEqual(metrics["service_connectivity_end_to_end_pass"]["value"], 0)
        self.assertTrue(any("EVIDENCE_INDEX.json missing/disabled" in note for note in services["notes"]))

    def test_services_schema_and_frontend_static_contracts(self) -> None:
        schema = _load_schema()
        block = schema["$defs"]["services_block"]
        self.assertEqual(block["type"], "object")
        self.assertEqual(block["additionalProperties"], False)
        for field in ("state", "dataset_schema", "service_count", "measurements", "services", "links", "provenance", "drilldown", "notes"):
            self.assertIn(field, block["required"])
        app_js = (CONSOLE_DIR / "app.js").read_text(encoding="utf-8")
        index = (CONSOLE_DIR / "index.html").read_text(encoding="utf-8")
        for needle in (
            "renderServicesBlock",
            "Service connectivity",
            "Dependency links & executable verification",
            "renderLinkDetail",
            "latency_p50_ms",
            "recovery_time_ms",
            "WRONG_SHA",
            "candidate_match",
            "performanceText",
            "Qualification statuses",
        ):
            self.assertIn(needle, app_js, needle)
        # Four primary screens are preserved; no fifth nav entry.
        self.assertEqual(index.count("data-screen="), 4)
        for screen in ("overview", "code", "agents", "models"):
            self.assertIn(f'data-screen="{screen}"', index)
        for token in ("X2B", "4Prime", "Alpha-Wiki"):
            self.assertNotIn(token, app_js, token)

        # Invalid service block state/schema rejected by schema validator.
        model = ac.build_view_model()
        broken = copy.deepcopy(model)
        broken["services"]["state"] = "SUPER_READY"
        self.assertTrue(_validate(broken, schema, schema))
        broken = copy.deepcopy(model)
        del broken["services"]["provenance"]
        self.assertTrue(_validate(broken, schema, schema))
        broken = copy.deepcopy(model)
        broken["services"]["service_count"] = -1
        self.assertTrue(_validate(broken, schema, schema))


if __name__ == "__main__":
    unittest.main()
