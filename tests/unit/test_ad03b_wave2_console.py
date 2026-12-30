"""AD-03B Wave 2 in-process coverage tests for scripts/alphadev_console.py."""

from __future__ import annotations

import argparse
import io
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import alphadev_console as console
from tests.unit.test_alphadev_console import (
    ANALYTICS_FIXTURE,
    COVERAGE_A,
    COVERAGE_B,
    QUALITY_FIXTURE,
    _build_telemetry,
    _make_local_repo,
    _write_json as _write_json_raw,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
UI_FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "console_ui"


def _write_json(path: Path, data) -> Path:
    _write_json_raw(path, data)
    return path


def _copy_json_with(path: Path, target: Path, **updates) -> Path:
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(updates)
    _write_json(target, data)
    return target


def _valid_telemetry_data(tmp_path: Path) -> dict:
    telemetry_path = _build_telemetry(tmp_path)
    return json.loads(telemetry_path.read_text(encoding="utf-8"))


def _fake_validator(repo_root, module, args, timeout=60.0):
    if module == "module_architecture":
        data = {
            "schema": console.MODULE_ARCH_SCHEMA,
            "status": "PASS",
            "summary": {
                "module_count": 3,
                "context_cycle_count": 0,
                "module_edge_count": 2,
                "external_dependency_count": 1,
                "file_count": 4,
                "total_lines": 120,
                "baseline_violation_count": 1,
                "new_violation_count": 0,
                "unchanged_violation_count": 1,
            },
            "bounded_contexts": [
                {"id": "core", "name": "Core", "layer": 0, "target_repo": "target-core",
                 "status": "partial_in_monorepo", "presence": "partial", "module_count": 2,
                 "module_names": ["m1", "m2"], "lines": 100, "file_count": 3,
                 "entrypoint_count": 1},
            ],
            "repository_inventory": [
                {"id": "g1", "files": 4, "python_files": 4, "bytes": 1000},
                "bad",
            ],
            "violations": [
                {"kind": "layer", "rule_ids": ["R1", "R2"],
                 "locations": [{"path": "tools/a.py", "line": 3}], "detail": "detail-a"},
                {"kind": "module-edge", "modules": ["m1", "m2"], "key": "k1"},
                {"kind": "context-edge", "contexts": ["c1", "c2"]},
                {"kind": "source", "source": "tools/b.py", "rule_ids": []},
                {"kind": "bare"},
            ],
        }
    elif module == "architecture_governance":
        data = {
            "schema_version": console.ARCHITECTURE_SCHEMA,
            "status": "PARTIAL",
            "profile": "utility",
            "details": {"file_count": 4, "edge_count": 6},
            "violations": [
                {"severity": "ERROR", "rule": "arch-layer", "code": "A1",
                 "message": "bad layer", "path": "tools/x.py", "line": 7},
                {"severity": "WARNING", "rule": "arch-cycle", "code": "A2",
                 "message": "cycle", "path": "tools/y.py", "line": "n/a"},
                {"severity": "info", "message": "other"},
            ],
        }
    elif module == "solid_governance":
        data = {
            "schema": console.SOLID_SCHEMA,
            "status": "PARTIAL",
            "profile": "library",
            "baseline_comparison": {
                "baseline_source": None,
                "current_violation_count": 2,
                "baseline_violation_count": 0,
                "new_violation_count": 2,
            },
            "metrics": {"architecture_file_count": 4},
            "findings": [
                {"severity": "ERROR", "rule": "SRP", "principle": "SRP", "code": "S1",
                 "message": "god module", "path": "tools/x.py", "line": 2},
                {"severity": "low", "rule": "OCP", "code": "S2", "message": "warn",
                 "path": "tools/y.py", "line": "n/a"},
                {"baseline_status": "baselined", "severity": "ERROR", "rule": "LSP",
                 "code": "S3", "message": "baselined"},
            ],
        }
    elif module == "canon_registry" and args and args[0] == "discover":
        records = [
            {"source_path": "AGENTS.md", "contract_id": "C-AGENTS",
             "contract_type": "agents_standard", "version": "1",
             "version_status": "DECLARED", "content_sha256": "a" * 64,
             "evidence_refs": ["AGENTS.md"], "project_id": "AlphaDev",
             "owner_status": "DECLARED", "consumers_status": "UNKNOWN"},
            {"source_path": "docs/adr/0001.md", "contract_id": "C-ADR",
             "contract_type": "adr", "version": None,
             "version_status": "UNKNOWN", "content_sha256": "b" * 64,
             "evidence_refs": [], "project_id": "AlphaDev"},
            {"source_path": "alphadev.yaml", "contract_id": "C-POLICY",
             "contract_type": "yaml_policy", "version": "1",
             "version_status": "DECLARED", "content_sha256": "c" * 64,
             "evidence_refs": ["alphadev.yaml"], "project_id": "AlphaDev",
             "owner_status": "DECLARED", "consumers_status": "RESOLVED"},
            {"source_path": "contracts/a.schema.json", "contract_id": "C-SCHEMA",
             "contract_type": "json_schema", "version": "1",
             "version_status": "DECLARED", "content_sha256": "d" * 64,
             "blob_sha": "e" * 40, "tracked": True,
             "evidence_refs": ["contracts/a.schema.json"]},
            {"source_path": "quality/coverage-policy.json", "contract_id": "C-COV",
             "contract_type": "coverage_policy", "version": "1",
             "version_status": "DECLARED", "content_sha256": "f" * 64,
             "blob_sha": "1" * 40, "tracked": True,
             "evidence_refs": ["quality/coverage-policy.json"]},
            {"source_path": "docs/unknown.txt", "contract_id": "C-UNKNOWN",
             "contract_type": "unclassified"},
            {"contract_id": "C-NO-PATH", "contract_type": "adr"},
        ]
        data = {"schema": console.CANON_REGISTRY_SCHEMA, "records": records,
                "summary": {"record_count": len(records)}}
    elif module == "canon_registry" and args and args[0] == "validate":
        data = {
            "schema": console.CANON_VALIDATION_SCHEMA,
            "summary": {"records_checked": 5, "violations_total": 1},
            "checks": [
                {"contract_id": "C-AGENTS", "status": "PASS"},
                {"contract_id": "C-ADR", "status": "PASS"},
                {"contract_id": "C-POLICY", "status": "BLOCKED"},
                {"contract_id": "C-SCHEMA", "status": "PASS"},
                {"contract_id": "C-COV", "status": "FAIL"},
                {"status": "PASS"},
            ],
        }
    elif module == "data_boundaries":
        data = {
            "schema": console.DATA_BOUNDARIES_SCHEMA,
            "status": "PASS",
            "checks": [
                {"id": "ownership", "status": "PASS"},
                {"id": "grants", "status": "PASS"},
                "bad",
            ],
        }
    else:
        return {"available": False, "rc": None, "data": None,
                "error": "unexpected module"}
    return {"available": True, "rc": 0, "data": data, "error": None}


def _execution_nodes_doc(head_sha: str, observed_at: str) -> dict:
    return {
        "schema": "alphadev.execution-nodes/1",
        "observed_at": observed_at,
        "source_sha": head_sha,
        "nodes": [
            {
                "node_id": "imac",
                "node_label": "iMac",
                "placement": "local",
                "availability": "AVAILABLE",
                "ssh_reachable": True,
                "worker_ready": True,
                "direct_executor_ready": True,
                "resources": {
                    "architecture": "arm64",
                    "cpu_cores": 10,
                    "memory_bytes": 16 * 1024 ** 3,
                    "memory_available_bytes": 8 * 1024 ** 3,
                    "storage_available_bytes": 100 * 1024 ** 3,
                    "load1": 1.25,
                    "capacity_status": "OK",
                },
                "last_heartbeat_at": observed_at,
                "auth": {
                    "codex": {"status": "AUTHENTICATED"},
                    "opencode": {"status": "AUTHENTICATED"},
                },
                "active_runs": [
                    {
                        "run_id": "run-1", "task_id": "AD-03B", "agent_id": "codex",
                        "status": "RUNNING", "started_at": observed_at,
                        "heartbeat_at": observed_at, "elapsed_seconds": 12.5,
                        "exit_code": 0,
                    },
                    "bad",
                ],
                "recent_runs": [
                    {
                        "run_id": "run-0", "task_id": "AD-03B", "agent_id": "codex",
                        "status": "PASS", "finished_at": observed_at,
                    }
                ],
                "notes": ["node note", 5],
            },
            "bad-node",
        ],
        "qualification": {"status": "PASS", "note": "ok", "nested": {"ignored": 1}},
    }


def _qualification_doc(head_sha: str, observed_at: str) -> dict:
    return {
        "schema": console.QUALIFICATION_SCHEMA,
        "status": "FAIL",
        "verdict": "NOT_QUALIFIED",
        "verdict_detail": "1 blocker",
        "source_sha": head_sha,
        "observed_at": observed_at,
        "summary": {
            "checks_passed": 5,
            "checks_total": 8,
            "checks_failed": 1,
            "checks_partial": 1,
            "checks_not_run": 1,
            "checks_unknown": 0,
            "checks_blocked": 0,
            "blockers_total": 2,
            "negative_controls_rejected": 2,
            "negative_controls_total": 2,
        },
        "blockers": [
            {
                "id": "RUNTIME-01",
                "title": "Runtime blocked",
                "detail": "EX-02 runtime blocked",
                "required_action": "restore runtime",
                "status": "BLOCKED",
                "category": "runtime",
                "owner": "ops",
                "evidence_refs": ["docs/operations/READINESS_GATES.md"],
            },
            {
                "id": "EX-01",
                "title": "ITSPlan auth blocked",
                "detail": "401 itsplan",
                "required_action": "authenticate",
                "status": "OPEN",
            },
        ],
    }


def _xplan_doc(observed_at: str) -> list:
    return [
        {"identifier": "X2B-69", "title": "Fix coverage", "column": {"name": "Done"},
         "updatedAt": observed_at},
        {"identifier": "X2B-70", "title": "Second task", "column": {"name": "In Progress"},
         "updatedAt": "2026-12-23T00:00:00Z"},
        {"identifier": "X2B-71", "title": "Third", "column": "bad", "updatedAt": "bad"},
        {"id": 72, "title": "Fourth", "column": {"name": "Ready"},
         "updatedAt": "2026-12-22T00:00:00Z"},
        "not-a-dict",
        {"title": "missing id"},
    ]


def test_console_collect_local_main_happy_path_and_output_modes(tmp_path, monkeypatch, capsys):
    repo, head = _make_local_repo(tmp_path)

    out1 = tmp_path / "out1.json"
    out2 = tmp_path / "out2.json"
    assert console.main([
        "collect-local", "--repo-root", str(repo),
        "--no-validators", "--output", str(out1),
    ]) == 0
    assert console.main([
        "collect-local", "--repo-root", str(repo),
        "--no-validators", "--output", str(out2),
    ]) == 0
    assert out1.read_bytes() == out2.read_bytes()

    model = json.loads(out1.read_text(encoding="utf-8"))
    assert model["schema"] == console.SCHEMA
    assert model["filters"]["candidate_sha"] == head
    assert console.validate_view_model(model) == []
    assert "REAL LOCAL REPOSITORY SNAPSHOT" in model["dataset_label"]
    sources = {s["kind"]: s for s in model["sources"]}
    assert sources["governance_telemetry"]["status"] == "OK"
    assert sources["analytics_snapshot"]["status"] == "MISSING"
    assert sources["coverage_receipt"]["status"] == "NOT_RUN"
    assert sources["quality_receipt"]["status"] == "NOT_RUN"
    role_rows = [r for r in model["agents"]["rows"] if r.get("kind") == "role_assignment"]
    assert len(role_rows) == 8
    metrics = {m["id"]: m for m in model["overview"]["metrics"]}
    assert metrics["runtime_status"]["status"] == "BLOCKED"
    assert metrics["live_runtime_probe"]["status"] == "NOT_RUN"

    # stdout mode with explicit dataset label, plus BrokenPipeError handling
    class _Buffer:
        def __init__(self):
            self.data = bytearray()

        def write(self, chunk):
            self.data.extend(chunk)

        def flush(self):
            pass

    fake_stdout = SimpleNamespace(buffer=_Buffer())
    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(console.sys, "stdout", fake_stdout)
        assert console.main([
            "collect-local", "--repo-root", str(repo), "--no-validators",
            "--dataset-label", "CUSTOM LOCAL LABEL",
        ]) == 0
    stdout_model = json.loads(bytes(fake_stdout.buffer.data).decode("utf-8"))
    assert stdout_model["dataset_label"] == "CUSTOM LOCAL LABEL"
    assert console.validate_view_model(stdout_model) == []

    class _BrokenBuffer:
        def write(self, chunk):
            raise BrokenPipeError()

        def flush(self):
            pass

    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(console.sys, "stdout", SimpleNamespace(buffer=_BrokenBuffer()))
        assert console.main([
            "collect-local", "--repo-root", str(repo), "--no-validators",
        ]) == 2
    capsys.readouterr()


def test_console_collect_local_errors_and_non_git_repo(tmp_path, capsys):
    assert console.main(["collect-local", "--repo-root", str(tmp_path / "missing")]) == 2
    assert "--repo-root is not a directory" in capsys.readouterr().err

    repo, head = _make_local_repo(tmp_path)
    assert console.main([
        "collect-local", "--repo-root", str(repo),
        "--no-validators", "--output", str(repo / "inside.json"),
    ]) == 2
    assert "outside --repo-root" in capsys.readouterr().err
    assert console.main([
        "collect-local", "--repo-root", str(repo), "--max-age-seconds", "-1",
    ]) == 2
    assert "--max-age-seconds" in capsys.readouterr().err
    assert console.main([
        "collect-local", "--repo-root", str(repo), "--as-of", "not-a-timestamp",
    ]) == 2
    assert "--as-of" in capsys.readouterr().err

    target_dir = tmp_path / "target-dir"
    target_dir.mkdir()
    assert console.main([
        "collect-local", "--repo-root", str(repo), "--no-validators",
        "--output", str(target_dir),
    ]) == 2
    assert "unable to write output" in capsys.readouterr().err

    # explicit missing execution-nodes and evidence-index artifacts add notes
    missing_exec = tmp_path / "missing-exec.json"
    missing_index = tmp_path / "missing-index.json"
    out = tmp_path / "missing-exec-out.json"
    assert console.main([
        "collect-local", "--repo-root", str(repo), "--no-validators",
        "--evidence-index", str(missing_index),
        "--execution-nodes", str(missing_exec),
        "--output", str(out),
    ]) == 0
    model = json.loads(out.read_text(encoding="utf-8"))
    notes = "\n".join(model["notes"])
    assert "Execution-nodes path not found" in notes
    assert "Evidence index path not found" in notes
    assert "execution_nodes" not in model
    capsys.readouterr()

    # non-git directory: collector stays explicit UNKNOWN/ISSUES, no crash
    plain = tmp_path / "plain-repo"
    plain.mkdir()
    plain_out = tmp_path / "plain-out.json"
    assert console.main([
        "collect-local", "--repo-root", str(plain), "--no-validators",
        "--output", str(plain_out),
    ]) == 0
    plain_model = json.loads(plain_out.read_text(encoding="utf-8"))
    sources = {s["kind"]: s for s in plain_model["sources"]}
    assert sources["governance_telemetry"]["status"] == "OK"
    assert plain_model["filters"]["candidate_sha"] is None
    assert console.validate_view_model(plain_model) == []


def test_console_discover_local_artifacts_scan_and_explicit_overrides(tmp_path):
    repo = tmp_path / "repo"
    docs = repo / "docs" / "operations"
    docs.mkdir(parents=True)
    artifacts = tmp_path / "artifacts"
    (artifacts / "nested").mkdir(parents=True)

    analytics_a = _copy_json_with(
        ANALYTICS_FIXTURE, artifacts / "analytics-a.json",
        generated_at_utc="2026-12-23T20:00:00Z")
    analytics_b = _copy_json_with(
        ANALYTICS_FIXTURE, artifacts / "analytics-b.json",
        generated_at_utc="2026-12-24T00:00:00Z")
    analytics_c = _copy_json_with(
        ANALYTICS_FIXTURE, artifacts / "analytics-c.json",
        generated_at_utc="2026-12-24T00:00:00Z")
    coverage_a = _copy_json_with(COVERAGE_A, artifacts / "coverage-a.json")
    coverage_b = _copy_json_with(COVERAGE_B, artifacts / "nested" / "coverage-b.json")
    quality = _copy_json_with(QUALITY_FIXTURE, artifacts / "quality.json")
    qualification = _write_json(artifacts / "qualification.json", {
        "schema": console.QUALIFICATION_SCHEMA,
        "observed_at": "2026-12-24T01:00:00Z",
        "source_sha": "a" * 40,
    })
    data_receipt = _write_json(artifacts / "data-receipt.json", {
        "schema": console.DATA_BOUNDARIES_SCHEMA,
        "observed_at_utc": "2026-12-24T01:00:00Z",
        "source_sha": "a" * 40,
    })
    xplan = _write_json(artifacts / "xplan.json", _xplan_doc("2026-12-24T01:00:00Z"))
    (artifacts / "bad.json").write_text("{bad", encoding="utf-8")
    (artifacts / "ignored.txt").write_text("{}", encoding="utf-8")
    _write_json(artifacts / "other-schema.json", {"schema": "other"})

    namespace = argparse.Namespace(
        evidence_index=None,
        no_evidence_index=False,
        analytics=None,
        qualification_receipt=None,
        xplan_snapshot=None,
        data_boundaries_receipt=None,
        coverage_receipt=None,
        quality_receipt=None,
        artifacts_dir=[str(artifacts), str(tmp_path / "missing-dir")],
    )
    notes = []
    result = console._discover_local_artifacts(repo, namespace, notes)

    # later timestamp wins; equal timestamp retains first lexicographic path
    assert result["analytics_path"] == str(analytics_b)
    assert analytics_a.is_file() and analytics_c.is_file()
    assert set(result["coverage_paths"]) == {str(coverage_a), str(coverage_b)}
    assert result["quality_paths"] == [str(quality)]
    assert result["qualification_path"] == str(qualification)
    assert result["data_receipt_path"] == str(data_receipt)
    assert result["xplan_path"] == str(xplan)
    assert result["observed"][str(analytics_b)] == "2026-12-24T00:00:00Z"
    assert result["observed"][str(xplan)] == "2026-12-24T01:00:00Z"
    notes_text = "\n".join(notes)
    assert "Artifact bad.json: invalid JSON" in notes_text
    assert "Artifacts directory not found" in notes_text

    # explicit paths override discovered values; explicit EVIDENCE_INDEX loads
    explicit_analytics = _copy_json_with(
        ANALYTICS_FIXTURE, tmp_path / "explicit-analytics.json",
        generated_at_utc="2026-01-01T00:00:00Z")
    explicit_qualification = _write_json(tmp_path / "explicit-qualification.json", {
        "schema": console.QUALIFICATION_SCHEMA,
        "observed_at": "2026-12-24T02:00:00Z",
    })
    explicit_xplan = _write_json(tmp_path / "explicit-xplan.json",
                                 _xplan_doc("2026-12-24T02:00:00Z"))
    explicit_data = _write_json(tmp_path / "explicit-data.json", {
        "schema": console.DATA_BOUNDARIES_SCHEMA,
        "observed_at_utc": "2026-12-24T02:00:00Z",
    })
    explicit_coverage = _copy_json_with(COVERAGE_A, tmp_path / "explicit-coverage.json")
    explicit_quality = _copy_json_with(QUALITY_FIXTURE, tmp_path / "explicit-quality.json")
    index_path = docs / "EVIDENCE_INDEX.json"
    _write_json(index_path, {
        "schema": console.EVIDENCE_INDEX_SCHEMA,
        "entries": [],
    })
    namespace2 = argparse.Namespace(
        evidence_index=str(index_path),
        no_evidence_index=False,
        analytics=str(explicit_analytics),
        qualification_receipt=str(explicit_qualification),
        xplan_snapshot=str(explicit_xplan),
        data_boundaries_receipt=str(explicit_data),
        coverage_receipt=[str(explicit_coverage)],
        quality_receipt=[str(explicit_quality)],
        artifacts_dir=None,
    )
    notes2 = []
    result2 = console._discover_local_artifacts(repo, namespace2, notes2)
    assert result2["evidence_index_path"] == str(index_path)
    assert result2["evidence_index_digest"]
    assert result2["analytics_path"] == str(explicit_analytics)
    assert result2["qualification_path"] == str(explicit_qualification)
    assert result2["xplan_path"] == str(explicit_xplan)
    assert result2["data_receipt_path"] == str(explicit_data)
    assert result2["coverage_paths"] == [str(explicit_coverage)]
    assert result2["quality_paths"] == [str(explicit_quality)]

    # invalid evidence index schema and bad JSON are reported and ignored
    _write_json(index_path, {"schema": "other", "entries": []})
    notes3 = []
    result3 = console._discover_local_artifacts(repo, argparse.Namespace(
        evidence_index=str(index_path), no_evidence_index=False,
        analytics=None, qualification_receipt=None, xplan_snapshot=None,
        data_boundaries_receipt=None, coverage_receipt=None,
        quality_receipt=None, artifacts_dir=None), notes3)
    assert result3["evidence_index"] is None
    assert any("schema mismatch" in note for note in notes3)
    index_path.write_text("{bad", encoding="utf-8")
    notes4 = []
    console._discover_local_artifacts(repo, argparse.Namespace(
        evidence_index=None, no_evidence_index=True,
        analytics=None, qualification_receipt=None, xplan_snapshot=None,
        data_boundaries_receipt=None, coverage_receipt=None,
        quality_receipt=None, artifacts_dir=None), notes4)
    assert notes4 == []


def test_console_discover_local_artifacts_from_evidence_index(tmp_path):
    repo = tmp_path / "repo"
    docs = repo / "docs" / "operations"
    docs.mkdir(parents=True)
    coverage_dir = repo / "evidence" / "coverage"
    coverage_dir.mkdir(parents=True)
    coverage = _copy_json_with(
        COVERAGE_A, coverage_dir / "alpha-wiki-coverage-governance-module.coverage-receipt.json")
    analytics_dir = repo / "evidence" / "analytics"
    analytics_dir.mkdir(parents=True)
    analytics = _copy_json_with(ANALYTICS_FIXTURE, analytics_dir / "snapshot-unfiltered.json")
    qualification_dir = repo / "evidence" / "qualification"
    qualification_dir.mkdir(parents=True)
    qualification = _write_json(qualification_dir / "qualification-receipt-integrated.json", {
        "schema": console.QUALIFICATION_SCHEMA,
        "observed_at": "2026-12-24T01:00:00Z",
    })
    xplan = _write_json(repo / "evidence" / "xplan.json", _xplan_doc("2026-12-24T01:00:00Z"))
    data_dir = repo / "evidence" / "data"
    data_dir.mkdir(parents=True)
    data_receipt = _write_json(data_dir / "receipt.json", {
        "schema": console.DATA_BOUNDARIES_SCHEMA,
        "observed_at_utc": "2026-12-24T01:00:00Z",
    })
    index_path = docs / "EVIDENCE_INDEX.json"
    _write_json(index_path, {
        "schema": console.EVIDENCE_INDEX_SCHEMA,
        "entries": [
            "bad",
            {"id": "EV-AD06-COVERAGE-V4", "evidence_path": str(coverage_dir),
             "key_files": ["alpha-wiki-coverage-governance-module.coverage-receipt.json"]},
            {"id": "EV-A07-3-NATIVE-TELEMETRY", "evidence_path": str(analytics_dir),
             "key_files": ["snapshot-unfiltered.json"]},
            {"id": "EV-AD08-QA-V4", "evidence_path": str(qualification_dir),
             "key_files": ["qualification-receipt-integrated.json"]},
            {"id": "EV-XPLAN-BOARD-SNAPSHOT-20261223", "evidence_path": str(xplan)},
            {"id": "EV-AD01-DATA-BOUNDARIES-V5", "evidence_path": str(data_dir),
             "key_files": ["receipt.json"]},
            {"id": "EV-MISSING", "evidence_path": str(tmp_path / "missing")},
        ],
    })
    notes = []
    result = console._discover_local_artifacts(repo, argparse.Namespace(
        evidence_index=None, no_evidence_index=False,
        analytics=None, qualification_receipt=None, xplan_snapshot=None,
        data_boundaries_receipt=None, coverage_receipt=None,
        quality_receipt=None, artifacts_dir=None), notes)
    assert result["evidence_index_path"] == str(index_path)
    assert result["coverage_paths"] == [str(coverage)]
    assert result["analytics_path"] == str(analytics)
    assert result["qualification_path"] == str(qualification)
    assert result["xplan_path"] == str(xplan)
    assert result["data_receipt_path"] == str(data_receipt)
    assert notes == []


def test_console_collect_local_with_validators_artifacts_and_execution_nodes(tmp_path, monkeypatch):
    repo, head = _make_local_repo(tmp_path)
    # profile file present + dirty worktree branch
    _write_json(repo / "tests/fixtures/architecture_governance/alphadev-profile.json", {
        "schema": "alphadev.architecture-profile/1"})

    git = console._collect_git_snapshot(repo)
    head_ts = git["head_ts"]
    assert head_ts

    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    _copy_json_with(ANALYTICS_FIXTURE, artifacts / "analytics.json",
                    generated_at_utc=head_ts)
    _copy_json_with(COVERAGE_A, artifacts / "coverage-a.json",
                    source_sha=head, observed_at_utc=head_ts, gate_status="FAIL")
    _copy_json_with(COVERAGE_B, artifacts / "coverage-b.json",
                    source_sha="f" * 40, observed_at_utc=head_ts, gate_status="PASS")
    _copy_json_with(QUALITY_FIXTURE, artifacts / "quality.json")
    _write_json(artifacts / "qualification.json", _qualification_doc(head, head_ts))
    _write_json(artifacts / "data-receipt.json", {
        "schema": console.DATA_BOUNDARIES_SCHEMA,
        "status": "PASS",
        "source_sha": "b" * 40,
        "observed_at_utc": head_ts,
        "summary": {"checks_passed": 3, "checks_total": 3},
        "disposable_replay": {"status": "PASS"},
    })
    _write_json(artifacts / "xplan.json", _xplan_doc(head_ts))
    exec_path = _write_json(tmp_path / "execution-nodes.json",
                            _execution_nodes_doc(head, head_ts))

    monkeypatch.setattr(console, "_run_readonly_validator", _fake_validator)
    out = tmp_path / "collect-full.json"
    assert console.main([
        "collect-local", "--repo-root", str(repo),
        "--artifacts-dir", str(artifacts),
        "--execution-nodes", str(exec_path),
        "--as-of", head_ts,
        "--max-age-seconds", "86400",
        "--output", str(out),
    ]) == 0
    model = json.loads(out.read_text(encoding="utf-8"))
    assert console.validate_view_model(model) == []
    assert model["filters"]["candidate_sha"] == head
    assert model["code"]["architecture_solid"]["state"] in ("OK", "PARTIAL", "STALE")
    checks = {i["check_id"]: i for i in model["code"]["architecture_solid"]["items"]}
    assert "module_architecture_ratchet" in checks
    assert "architecture_governance" in checks
    assert "solid_governance_static_ratchet" in checks
    sql_items = {i.get("observation_id"): i for i in model["code"]["sql"]["items"]
                 if isinstance(i, dict)}
    assert "data_boundaries_static" in sql_items
    assert "data_boundaries_replay_receipt" in sql_items
    assert "runtime_schema_catalog" in sql_items
    assert model["execution_nodes"]["state"] == "OK"
    assert len(model["execution_nodes"]["nodes"]) == 1
    assert model["execution_nodes"]["nodes"][0]["node_id"] == "imac"
    overview_metrics = {m["id"]: m for m in model["overview"]["metrics"]}
    assert "xplan_board_tasks" in overview_metrics
    assert overview_metrics["xplan_board_tasks"]["value"] == 4
    assert model["quality"]["state"] == "STALE"
    assert any(s["kind"] == "quality_receipt" and s["status"] in ("OK", "STALE")
               for s in model["sources"])
    # stale/wrong-SHA coverage and replay receipts stay explicit, not PASS
    gates = {g["gate"]: g for g in model["overview"]["governance"]["gates"]["items"]}
    assert gates["coverage_module_scoped"]["status"] == "STALE"
    assert gates["data_boundaries_replay"]["status"] == "STALE"
    assert gates["independent_governance_qualification"]["status"] == "FAIL"
    notes = "\n".join(model["notes"])
    assert "Worktree had" in notes
    assert "Canon/contract registry discovery" in notes

    # invalid execution-nodes schema marks block INVALID but still validates
    invalid_exec = _write_json(tmp_path / "invalid-exec.json", {"schema": "wrong"})
    invalid_out = tmp_path / "collect-invalid-exec.json"
    assert console.main([
        "collect-local", "--repo-root", str(repo), "--no-validators",
        "--execution-nodes", str(invalid_exec),
        "--output", str(invalid_out),
    ]) in (0, 1)
    invalid_model = json.loads(invalid_out.read_text(encoding="utf-8"))
    assert invalid_model["execution_nodes"]["state"] == "INVALID"
    assert console.validate_view_model(invalid_model) == []


def test_console_load_input_and_input_source_from_data(tmp_path):
    telemetry_data = _valid_telemetry_data(tmp_path)

    placeholder = console._load_input("analytics_snapshot", None)
    assert placeholder.status == "MISSING"
    placeholder_cov = console._load_input("coverage_receipt", None)
    assert placeholder_cov.status == "NOT_RUN"

    missing = console._load_input("analytics_snapshot", tmp_path / "missing.json")
    assert missing.status == "MISSING"
    directory = tmp_path / "dir-input"
    directory.mkdir()
    assert console._load_input("analytics_snapshot", directory).status == "INVALID"
    (tmp_path / "bad.json").write_text("{bad", encoding="utf-8")
    assert "Invalid JSON" in console._load_input("analytics_snapshot", tmp_path / "bad.json").detail
    (tmp_path / "array.json").write_text("[]", encoding="utf-8")
    assert "must be an object" in console._load_input("analytics_snapshot", tmp_path / "array.json").detail
    _write_json(tmp_path / "wrong.json", {"schema": "other"})
    assert "Unsupported schema" in console._load_input("analytics_snapshot", tmp_path / "wrong.json").detail
    _write_json(tmp_path / "invalid-telemetry.json", {"schema": console.TELEMETRY_SCHEMA})
    assert "Input validation failed" in console._load_input(
        "governance_telemetry", tmp_path / "invalid-telemetry.json").detail
    valid_path = _write_json(tmp_path / "valid-telemetry.json", telemetry_data)
    loaded = console._load_input("governance_telemetry", valid_path)
    assert loaded.status == "OK" and loaded.valid is True and loaded.data == telemetry_data

    source = console._input_source_from_data(
        "governance_telemetry", "label", {"schema": "wrong"})
    assert source.status == "INVALID" and "Unsupported schema" in source.detail
    invalid_source = console._input_source_from_data(
        "governance_telemetry", "label", {"schema": console.TELEMETRY_SCHEMA})
    assert invalid_source.status == "INVALID" and "Input validation failed" in invalid_source.detail
    valid_source = console._input_source_from_data(
        "governance_telemetry", "label", telemetry_data,
        observed_at="2026-12-23T21:00:00Z", source_id="custom-id",
        detail="detail token=SECRET123", content_digest="a" * 64)
    assert valid_source.status == "OK" and valid_source.valid is True
    assert valid_source.source_id == "custom-id"
    assert valid_source.observed_at == "2026-12-23T21:00:00Z"
    assert valid_source.content_digest == "a" * 64
    assert "SECRET123" not in valid_source.detail and "[REDACTED]" in valid_source.detail
    invalid_obs = console._input_source_from_data(
        "governance_telemetry", "label", telemetry_data,
        observed_at="not-a-timestamp")
    assert invalid_obs.observed_at == loaded.observed_at


def test_console_validators_and_read_helpers(tmp_path, monkeypatch):
    # direct validator functions cover missing/wrong-type branches
    telemetry_errors = console._validate_telemetry({})
    assert "missing required field schema" in telemetry_errors
    assert "sources must be an array" in telemetry_errors
    assert "entities must be an object" in telemetry_errors
    assert "summary must be an object" in telemetry_errors
    assert "data_integrity must be an object" in telemetry_errors
    telemetry_bad_entities = console._validate_telemetry({
        "schema": console.TELEMETRY_SCHEMA, "sources": [],
        "entities": {"canon_refs": {}}, "summary": {}, "data_integrity": {}})
    assert "entities.contract_refs must be an array" in telemetry_bad_entities

    analytics_errors = console._validate_analytics({})
    assert "missing required field generated_at_utc" in analytics_errors
    assert "entities must be an object" in analytics_errors
    assert "metrics must be an object" in analytics_errors
    assert "quality must be an object" in analytics_errors
    assert "benchmarks must be an array" in analytics_errors
    assert "source_status must be an array" in analytics_errors
    analytics_bad = console._validate_analytics({
        "entities": {"projects": {}}, "metrics": {"overview": {}},
        "quality": {}, "benchmarks": [], "source_status": [], "filters": {}})
    assert "entities.tasks must be an array" in analytics_bad
    assert "metrics.code must be an object" in analytics_bad

    coverage_errors = console._validate_coverage_receipt({})
    assert "missing required field schema" in coverage_errors
    assert "summary must be an object" in coverage_errors
    assert "breakouts must be an object" in coverage_errors
    assert "changed_lines must be an object" in coverage_errors
    assert "observed_at_utc must be a UTC timestamp" in coverage_errors

    assert console._normalize_ts("2026-12-24T01:02:03.123456+02:00") == "2026-12-23T23:02:03Z"
    assert console._normalize_ts("2026-12-24T01:02:03") == "2026-12-24T01:02:03Z"
    assert console._normalize_ts("not-a-time") is None
    assert console._normalize_ts(123) is None

    # _run_readonly_validator: missing module, timeout, OSError, JSON/no-JSON outputs
    missing_repo = tmp_path / "repo"
    missing_repo.mkdir()
    absent = console._run_readonly_validator(missing_repo, "nope", [])
    assert absent["available"] is False
    (missing_repo / "tools").mkdir()
    (missing_repo / "tools" / "fake_validator.py").write_text("", encoding="utf-8")

    monkeypatch.setattr(console.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(
                            subprocess.TimeoutExpired("cmd", 5)))
    timed = console._run_readonly_validator(missing_repo, "fake_validator", [], timeout=5)
    assert timed["error"] == "timeout after 5s"
    monkeypatch.setattr(console.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("missing binary")))
    os_err = console._run_readonly_validator(missing_repo, "fake_validator", [])
    assert os_err["available"] is True and "missing binary" in os_err["error"]

    monkeypatch.setattr(console.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout='{"status": "PASS"}', stderr=""))
    parsed = console._run_readonly_validator(missing_repo, "fake_validator", [])
    assert parsed == {"available": True, "rc": 0, "data": {"status": "PASS"}, "error": None}
    monkeypatch.setattr(console.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=2, stdout="plain text", stderr="boom token=SECRET"))
    no_json = console._run_readonly_validator(missing_repo, "fake_validator", [])
    assert no_json["rc"] == 2 and "SECRET" not in no_json["error"] and "[REDACTED]" in no_json["error"]
    monkeypatch.setattr(console.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout="{bad", stderr=""))
    bad_json = console._run_readonly_validator(missing_repo, "fake_validator", [])
    assert bad_json["error"] == "no JSON output"

    # _read_json_bounded and artifact lookup helpers
    missing_file = tmp_path / "missing.json"
    assert console._read_json_bounded(missing_file)[2] == "file not found"
    oversized = tmp_path / "big.json"
    oversized.write_text("1234567890", encoding="utf-8")
    assert "exceeds bound" in console._read_json_bounded(oversized, max_bytes=4)[2]
    binary = tmp_path / "binary.json"
    binary.write_bytes(b"\xff\xfe")
    assert "invalid JSON" in console._read_json_bounded(binary)[2]
    bad_json_file = tmp_path / "bad.json"
    bad_json_file.write_text("{bad", encoding="utf-8")
    assert "invalid JSON" in console._read_json_bounded(bad_json_file)[2]
    good = _write_json(tmp_path / "good.json", {"ok": 1})
    data, digest, err = console._read_json_bounded(good)
    assert data == {"ok": 1} and len(digest) == 64 and err is None

    artifact_dir = tmp_path / "artifact-dir"
    artifact_dir.mkdir()
    wanted = _write_json(artifact_dir / "receipt.json", {"ok": 1})
    other = _write_json(artifact_dir / "other.json", {"ok": 2})
    assert console._entry_artifact_path({"evidence_path": str(good)}) == good
    assert console._entry_artifact_path({"evidence_path": str(artifact_dir)}) is None
    assert console._entry_artifact_path({
        "evidence_path": str(artifact_dir),
    }, ("receipt.json",)) == wanted
    assert other.is_file()
    assert console._entry_artifact_path({
        "evidence_path": str(artifact_dir),
        "key_files": ["receipt.json", 5],
    }, ("receipt.json",)) == wanted
    assert console._entry_artifact_path({"evidence_path": 5}) is None
    assert console._entry_artifact_path({"evidence_path": str(tmp_path / "absent")}) is None
    assert console._artifact_path_from_index({"entries": "bad"}, "X") is None
    assert console._artifact_path_from_index(
        {"entries": ["bad", {"id": "X", "evidence_path": str(good)}]}, "X") == good
    qualification_latest = _write_json(artifact_dir / "qualification.json", {
        "schema": console.QUALIFICATION_SCHEMA, "source_sha": "a" * 40})
    assert console._latest_qualification_from_index({"entries": "bad"}) is None
    assert console._latest_qualification_from_index({"entries": [
        "bad",
        {"id": "Q", "evidence_path": str(artifact_dir),
         "key_files": ["qualification.json"]},
    ]}) == qualification_latest
    assert console._latest_qualification_from_index({"entries": [
        {"evidence_path": str(bad_json_file)},
    ]}) is None

    # _collect_git_snapshot with mocked git outputs covers relative common dir
    def fake_git(repo_root, args, timeout=15.0):
        if args == ["rev-parse", "--is-inside-work-tree"]:
            return 0, "true\n", ""
        if args == ["rev-parse", "HEAD"]:
            return 0, "a" * 40 + "\n", ""
        if args == ["rev-parse", "--abbrev-ref", "HEAD"]:
            return 0, "main\n", ""
        if args[0] == "status":
            return 0, " M file.py\n?? new.py\n", ""
        if args[0] == "show":
            return 0, "2026-12-24T01:02:03+00:00\nsubject line\n" + "b" * 40 + "\n", ""
        if args == ["rev-parse", "--git-common-dir"]:
            return 0, ".git\n", ""
        raise AssertionError(args)

    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(console, "_git_readonly", fake_git)
        snapshot = console._collect_git_snapshot(tmp_path / "repo")
    assert snapshot["git_available"] is True
    assert snapshot["head_sha"] == "a" * 40
    assert snapshot["branch"] == "main"
    assert snapshot["dirty"] is True and snapshot["dirty_count"] == 2
    assert snapshot["head_ts"] == "2026-12-24T01:02:03Z"
    assert snapshot["head_subject"] == "subject line"
    assert snapshot["head_parents"] == ["b" * 40]
    assert snapshot["common_dir"].endswith(".git")

    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(console, "_git_readonly",
                          lambda *a, **k: (127, "", "denied"))
        failed = console._collect_git_snapshot(tmp_path / "repo")
    assert failed["git_available"] is False
    assert failed["head_sha"] == "UNKNOWN"

    # _git_readonly error handling
    monkeypatch.setattr(console.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("no git")))
    rc, out, err = console._git_readonly(tmp_path, ["status"])
    assert rc == 127 and out == "" and "no git" in err


def test_console_collect_evidence_rows_variants(tmp_path):
    repo = tmp_path / "repo"
    (repo / "docs" / "operations").mkdir(parents=True)
    present = repo / "docs" / "operations" / "READINESS_GATES.md"
    present.write_text("# Gates\n", encoding="utf-8")
    head = "a" * 40
    other_sha = "b" * 40
    index_path = repo / "docs" / "operations" / "EVIDENCE_INDEX.json"
    _write_json(index_path, {"schema": console.EVIDENCE_INDEX_SCHEMA, "entries": []})
    entries = [
        "bad",
        {
            "id": "EV-1", "kind": "report", "project": "X2B / 4Prime",
            "status": "CURRENT", "evidence_path": "docs/operations/READINESS_GATES.md",
            "source_sha": head, "candidate_sha": other_sha,
            "task_ids": ["X2B-69"], "key_files": ["a.md"], "notes": "note",
            "mr": "!1", "pipeline": "P1", "url": "https://gitlab.com/g/p/-/merge_requests/1",
        },
        {
            "id": "EV-2", "kind": "receipt", "project": "AlphaDev",
            "evidence_path": "docs/operations/READINESS_GATES.md;docs/operations/missing.md",
        },
        {
            "id": "EV-3", "kind": "receipt", "project": "AlphaDev",
            "evidence_path": "docs/operations/missing-a.md;docs/operations/missing-b.md",
        },
        {
            "id": "EV-4", "kind": "link", "evidence_path": "https://example.test/receipt",
            "url": "https://example.test/mr/1", "status": "OPEN",
        },
        {"id": "EV-5", "kind": "artifact", "evidence_path": None},
        {
            "id": "EV-6", "kind": "report", "evidence_path": str(tmp_path / "external.md"),
            "source_sha": "bad", "candidate_sha": head,
        },
    ]
    rows, summary = console._collect_evidence_rows(
        repo, {"entries": entries}, head, "2026-12-24T01:00:00Z",
        "2026-12-24T01:00:00Z", 86400, "local-collector:repo",
        str(index_path), "c" * 64)
    by_id = {row["evidence_id"]: row for row in rows}
    assert by_id["EV-1"]["status"] == "PRESENT"
    assert by_id["EV-1"]["project_id"] == "X2B / 4Prime"
    assert by_id["EV-1"]["source_sha"] == head and by_id["EV-1"]["candidate_sha"] == other_sha
    assert by_id["EV-2"]["status"] == "PARTIAL"
    assert by_id["EV-3"]["status"] == "MISSING"
    assert by_id["EV-4"]["status"] == "UNKNOWN"
    assert by_id["EV-5"]["status"] == "UNKNOWN"
    assert by_id["EV-6"]["status"] == "MISSING"
    assert by_id["EV-6"]["source_sha"] is None
    refs_ev1 = by_id["EV-1"]["drilldown"]["references"]
    assert any(ref.get("kind") == "source_file" and ref.get("path") == "docs/operations/EVIDENCE_INDEX.json"
               for ref in refs_ev1)
    assert any(ref.get("kind") == "merge_request" for ref in refs_ev1)
    assert any(ref.get("kind") == "evidence" and ref.get("path") == "docs/operations/READINESS_GATES.md"
               for ref in refs_ev1)
    assert any(ref.get("kind") == "evidence" and ref.get("ref") == "https://example.test/receipt"
               for ref in by_id["EV-4"]["drilldown"]["references"])
    assert any(ref.get("kind") == "evidence" and ref.get("label") == "external evidence path (provenance ref)"
               for ref in by_id["EV-6"]["drilldown"]["references"])
    assert summary["count"] == 6
    assert summary["projects"] == ["4Prime", "AlphaDev", "X2B"]

    # index path outside repo uses fallback filename ref; None index returns UNKNOWN summary
    rows_out, summary_out = console._collect_evidence_rows(
        repo, {"entries": [{"id": "EV-7", "evidence_path": "docs/operations/READINESS_GATES.md"}]},
        head, None, None, 86400, "local-collector:repo",
        str(tmp_path / "external-index.json"), None)
    assert rows_out[0]["drilldown"]["references"][0]["ref"] == "external-index.json"
    assert summary_out["freshness"]["status"] == "UNKNOWN"
    empty_rows, empty_summary = console._collect_evidence_rows(
        repo, None, head, None, None, 86400, "local-collector:repo", None, None)
    assert empty_rows == []
    assert empty_summary == {"count": None, "status": "UNKNOWN", "projects": []}


def test_console_source_allowlist_and_main_render_serve_paths(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    (repo / "docs" / "guide.md").write_text("guide\n", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    model = {
        "references": [
            {"kind": "source_file", "path": "docs/guide.md", "ref": "docs/guide.md"},
            {"kind": "source_file", "path": "../outside.txt"},
            {"kind": "source_file", "path": "/etc/passwd"},
            {"kind": "source_file", "path": "https://example.test/x"},
            {"kind": "source_file", "path": "docs\\guide.md"},
            {"kind": "source_file", "path": "docs/../outside.txt"},
            {"kind": "source_file", "path": "docs/missing.md"},
            {"kind": "other", "path": "docs/guide.md"},
            {"kind": "source_file", "path": 5},
            "bad",
        ],
        "nested": {"kind": "source_file", "ref": "docs/guide.md"},
    }
    allowlist = console._collect_source_allowlist(model, repo)
    assert set(allowlist) == {"docs/guide.md"}
    assert console._collect_source_allowlist(model, None) == {}
    assert console._collect_source_allowlist(model, tmp_path / "absent") == {}
    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(Path, "resolve", lambda self: (_ for _ in ()).throw(OSError("boom")))
        assert console._collect_source_allowlist(model, repo) == {}
    # deep nesting walk stops beyond depth limit
    deep = {"kind": "source_file", "path": "docs/guide.md"}
    for _ in range(14):
        deep = {"child": deep}
    assert console._collect_source_allowlist(deep, repo) == {}

    # _load_view_model_path variants
    telemetry = _build_telemetry(tmp_path)
    view_model = console.build_view_model(telemetry_path=telemetry)
    vm_dir = tmp_path / "vm-dir"
    vm_dir.mkdir()
    preferred = _write_json(vm_dir / "view-model.json", view_model)
    assert console._load_view_model_path(vm_dir) == view_model
    preferred.unlink()
    single = _write_json(vm_dir / "only.json", view_model)
    assert console._load_view_model_path(vm_dir) == view_model
    _write_json(vm_dir / "second.json", view_model)
    with pytest.raises(ValueError, match="exactly one JSON file"):
        console._load_view_model_path(vm_dir)
    with pytest.raises(FileNotFoundError):
        console._load_view_model_path(tmp_path / "missing-vm.json")
    bad_vm = tmp_path / "bad-vm.json"
    bad_vm.write_text("{bad", encoding="utf-8")
    with pytest.raises(ValueError, match="Unable to read view model JSON"):
        console._load_view_model_path(bad_vm)
    wrong_vm = _write_json(tmp_path / "wrong-vm.json", {"schema": "wrong"})
    with pytest.raises(ValueError, match="Invalid view model"):
        console._load_view_model_path(wrong_vm)
    assert console._load_view_model_path(single) == view_model

    # main render validation, overwrite, write failure, stdout and BrokenPipe
    assert console.main(["render", "--max-age-seconds", "-1"]) == 2
    assert "--max-age-seconds" in capsys.readouterr().err
    assert console.main(["render", "--as-of", "bad"]) == 2
    assert "--as-of" in capsys.readouterr().err
    source_copy = _copy_json_with(Path(telemetry), tmp_path / "telemetry-copy.json")
    original = source_copy.read_bytes()
    assert console.main([
        "render", "--telemetry", str(source_copy), "--output", str(source_copy),
    ]) == 2
    assert "must not overwrite" in capsys.readouterr().err
    assert source_copy.read_bytes() == original
    render_out = tmp_path / "render-out.json"
    assert console.main([
        "render", "--telemetry", str(telemetry), "--output", str(render_out),
    ]) == 0
    assert json.loads(render_out.read_text(encoding="utf-8"))["schema"] == console.SCHEMA
    target_dir = tmp_path / "render-dir"
    target_dir.mkdir()
    assert console.main([
        "render", "--telemetry", str(telemetry), "--output", str(target_dir),
    ]) == 2
    assert "unable to write output" in capsys.readouterr().err
    bad_input = tmp_path / "bad-input.json"
    bad_input.write_text("{broken", encoding="utf-8")
    assert console.main(["render", "--telemetry", str(bad_input)]) == 1
    capsys.readouterr()

    class _BrokenBuffer:
        def write(self, chunk):
            raise BrokenPipeError()

        def flush(self):
            pass

    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(console.sys, "stdout", SimpleNamespace(buffer=_BrokenBuffer()))
        assert console.main(["render", "--telemetry", str(telemetry)]) == 2

    # main serve error branches and graceful KeyboardInterrupt shutdown
    assert console.main(["serve", "--view-model", str(tmp_path / "missing-vm.json"),
                         "--port", "70000"]) == 2
    assert "--port" in capsys.readouterr().err
    assert console.main(["serve", "--view-model", str(tmp_path / "missing-vm.json"),
                         "--port", "0"]) == 2
    assert "error:" in capsys.readouterr().err

    closed = {"closed": False}

    class _FakeServer:
        server_address = ("127.0.0.1", 4321)

        def serve_forever(self, poll_interval=0.2):
            raise KeyboardInterrupt()

        def server_close(self):
            closed["closed"] = True

    monkeypatch.setattr(console, "make_server", lambda *a, **k: _FakeServer())
    assert console.main(["serve", "--view-model", str(single), "--port", "0"]) == 0
    output = capsys.readouterr().out
    assert "listening on http://127.0.0.1:4321/" in output
    assert closed["closed"] is True
