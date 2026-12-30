"""AD-03B Wave 2 in-process coverage tests for scripts/alphadev_analytics.py."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import alphadev_analytics as analytics
from tests.unit.test_alphadev_analytics import (
    NOW,
    _build_fixture_snapshot,
    _make_fixture,
    _write,
    _write_json,
)

SHA = "a" * 40
SHA2 = "b" * 40


def _valid_quality_receipt(**overrides):
    receipt = {
        "schema": analytics.QUALITY_SCHEMA,
        "generated_at_utc": "2026-12-23T12:00:00Z",
        "task_id": "X2B-100",
        "project": "X2B",
        "source_sha": SHA,
        "candidate_sha": SHA2,
        "metrics": {
            qid: {"status": "PASS", "value": 1, "unit": "cycles", "evidence": ["ev.md"]}
            for qid in analytics.QUALITY_METRIC_IDS
        },
        "critical_gates": {
            gate: {"status": "PASS", "evidence": "ok"}
            for gate in analytics.QUALITY_GATE_NAMES
        },
        "quality_verdict": "PASS",
        "resource_verdict": "PASS",
        "verdict": "ACCEPT",
        "evidence": [{"kind": "test", "reference": "receipt.json"}],
        "resource_metrics": {"wall_seconds": 12.0},
    }
    receipt.update(overrides)
    return receipt


# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------


def test_analytics_generic_helpers_cover_edge_branches(tmp_path):
    assert analytics._sanitize("token=SECRET bearer ABCDEFGH", 400) == (
        "token=[REDACTED] bearer [REDACTED]")
    assert analytics._sanitize("abcdef", 4) == "abc…"
    assert analytics._int_or_none(True) is None
    assert analytics._int_or_none(None) is None
    assert analytics._int_or_none("bad") is None
    assert analytics._int_or_none("-5") == 0
    assert analytics._int_or_none("7") == 7
    assert analytics._float_or_none(True) is None
    assert analytics._float_or_none(None) is None
    assert analytics._float_or_none("nan") is None
    assert analytics._float_or_none("inf") is None
    assert analytics._float_or_none("bad") is None
    assert analytics._float_or_none("1.5") == 1.5
    assert analytics._parse_dt(None) is None
    assert analytics._parse_dt(" ") is None
    assert analytics._parse_dt("bad") is None
    assert analytics._normalize_iso("2026-12-30") == "2026-12-30T00:00:00Z"
    assert analytics._normalize_iso("2026-12-30T10:00:00") == "2026-12-30T10:00:00Z"
    assert analytics._normalize_iso("2026-12-30T10:00:00+02:00") == "2026-12-30T08:00:00Z"
    assert analytics._epoch_to_iso(None) is None
    assert analytics._epoch_to_iso(True) is None
    assert analytics._epoch_to_iso("bad") is None
    assert analytics._epoch_to_iso(0) is None
    assert analytics._epoch_to_iso(1798000000000) == "2026-12-23T04:26:40Z"
    assert analytics._epoch_to_iso(1798000000000000, unit="us") == "2026-12-23T04:26:40Z"
    assert analytics._epoch_to_iso(1e30) is None
    assert analytics._now_utc(NOW) == NOW
    with pytest.raises(ValueError, match="invalid --now timestamp"):
        analytics._now_utc("bad")
    assert analytics._now_utc().endswith("Z")

    assert analytics._file_freshness(NOW, None) is None
    assert analytics._file_freshness(NOW, tmp_path / "missing") is None
    assert analytics._file_freshness("bad", tmp_path) is None
    assert analytics._file_freshness(NOW, tmp_path) >= 0

    small = tmp_path / "small.txt"
    small.write_text("data", encoding="utf-8")
    assert analytics._sha256(small) == analytics._sha256(small)
    assert analytics._sha256(tmp_path / "missing") is None
    large = tmp_path / "large.bin"
    with large.open("wb") as handle:
        handle.truncate(5_000_001)
    assert analytics._sha256(large) is None

    metric = analytics._metric(
        "m", "UNKNOWN", 5, "u", "def", ["b", "a", "a", ""],
        label="label", sample_size=-1, denominator=2, secondary=True, notes=["note", ""])
    assert metric["value"] is None and metric["evidence_refs"] == ["a", "b"]
    assert metric["sample_size"] == 0 and metric["secondary"] is True
    assert metric["notes"] == ["note"]
    metric2 = analytics._metric("m", "VALUE", 5, "u", "def", [])
    assert metric2["value"] == 5 and "label" not in metric2

    prov = analytics._provenance(
        "sid", "path", "method", NOW, record_id=7, observed_at="obs", confidence="EXACT")
    assert prov["source_record_id"] == "7" and prov["observed_at_utc"] == "obs"
    assert prov["confidence"] == "EXACT"
    assert analytics._provenance("s", "p", "m", NOW)["confidence"] == "PARSED"

    row = analytics._source_row(
        "id", "kind", "path", "BOGUS", NOW, "detail", auth_status="AUTH",
        freshness_seconds=-5)
    assert row["status"] == "UNKNOWN" and row["freshness_seconds"] == 0
    assert row["auth_status"] == "AUTH"

    assert analytics._final_bool("OK") is True
    assert analytics._final_bool("PARTIAL") is True
    assert analytics._final_bool("STALE") is True
    assert analytics._final_bool("MISSING") is False
    assert analytics._final_bool(None) is False
    source_map = {"ok": {"status": "OK"}, "bad": {"status": "MISSING"}}
    assert analytics._source_ok(source_map, "ok") is True
    assert analytics._source_ok(source_map, "bad") is False
    assert analytics._source_ok(source_map, "missing") is False
    assert analytics._source_status(source_map, "ok") == "OK"
    assert analytics._source_status(source_map, "missing") == "MISSING"

    assert analytics._project_from_directory(None) is None
    assert analytics._project_from_directory("") is None
    assert analytics._project_from_directory("/tmp/a4-4prime-x") == "4Prime"
    assert analytics._project_from_directory("/Users/yuragus/Documents/GitLab/4prime/app") == "X2B"
    assert analytics._project_from_directory("/tmp/post-v46-acceptance") == "X2B"
    assert analytics._project_from_directory("/tmp/alpha-wiki-creator") == "Alpha-Wiki"
    assert analytics._project_from_directory("/tmp/ai-infra-market") == "AI-Infra"
    assert analytics._project_from_directory("/tmp/other") is None
    assert analytics._project_name("ALL") == "ALL"
    assert analytics._project_name("*") == "ALL"
    assert analytics._project_name("x2b") == "X2B"
    assert analytics._project_name("4prime-app") == "4Prime"
    assert analytics._project_name("alpha-wiki-creator") == "Alpha-Wiki"
    assert analytics._project_name("ai-infra-market") == "AI-Infra"
    assert analytics._project_name("mystery") == "UNKNOWN"

    assert analytics._bench_metric("m", True, "u", "d", [])["status"] == "UNKNOWN"
    assert analytics._bench_metric("m", None, "u", "d", [])["status"] == "UNKNOWN"
    assert analytics._bench_metric("m", 1.5, "u", "d", [])["status"] == "VALUE"


def test_analytics_model_profiles_and_project_map():
    assert analytics._model_profile_id(None, None) is None
    assert analytics._model_profile_id("p", None) == "p/UNKNOWN"
    assert analytics._model_profile_id(None, "m") == "UNKNOWN/m"
    assert analytics._model_profile_id("p", "m", "", " ") == "p/m"
    assert analytics._model_profile_id("p", "m", "max", "high") == "p/m[variant=max,reasoning=high]"

    profiles = {}
    prov = {"source_id": "x"}
    analytics._register_profile(profiles, None, "p", "m", None, None, "executor", prov)
    assert profiles == {}
    analytics._register_profile(profiles, "p/m", "p", "m", None, None, "executor", prov)
    analytics._register_profile(profiles, "p/m", "other", "other", "v", "high", "reviewer", prov)
    assert profiles["p/m"]["provider"] == "p"
    assert profiles["p/m"]["variant"] == "v"
    assert profiles["p/m"]["roles"] == {"executor", "reviewer"}
    analytics._register_profile(profiles, "p/m", "p", "m", "v2", None, "bogus", prov)
    assert "bogus" not in profiles["p/m"]["roles"]

    assert analytics._parse_opencode_model(None) == (None, None, None)
    assert analytics._parse_opencode_model("not-json") == (None, None, None)
    assert analytics._parse_opencode_model([]) == (None, None, None)
    assert analytics._parse_opencode_model('{"providerID":"p","id":"m","variant":" max "}') == (
        "p", "m", "max")
    assert analytics._parse_opencode_model({"provider": "p", "modelID": "m", "variant": " "}) == (
        "p", "m", None)
    assert analytics._parse_opencode_model({"model": "m"}) == (None, "m", None)

    direct = {"a": "X2B", "b": None, "c": None, "d": None}
    parents = {"b": "a", "c": "missing", "d": "e", "e": "d"}
    resolved = analytics._resolve_project_map(direct, parents)
    assert resolved["a"] == "X2B"
    assert resolved["b"] == "X2B"
    assert resolved["c"] is None
    assert resolved["d"] is None
    assert analytics._resolve_project_map({"a": None}, {"a": "b", "b": "a"})["a"] is None


def test_analytics_task_state_period_and_benchmark_scope():
    assert analytics._map_task_state("Backlog", None) == "BACKLOG"
    assert analytics._map_task_state("To Do", None) == "READY"
    assert analytics._map_task_state("In Progress", None) == "IN_PROGRESS"
    assert analytics._map_task_state("Doing", None) == "IN_PROGRESS"
    assert analytics._map_task_state("Review", None) == "IN_REVIEW"
    assert analytics._map_task_state("Verifying", None) == "IN_REVIEW"
    assert analytics._map_task_state("Completed", None) == "DONE"
    assert analytics._map_task_state("Canceled", None) == "CANCELED"
    assert analytics._map_task_state("CANCELLED", None) == "CANCELED"
    assert analytics._map_task_state(None, "completed") == "DONE"
    assert analytics._map_task_state(None, "started") == "IN_PROGRESS"
    # "started" is checked before "unstarted", so the substring match wins here.
    assert analytics._map_task_state(None, "unstarted") == "IN_PROGRESS"
    assert analytics._map_task_state(None, "backlog") == "BACKLOG"
    assert analytics._map_task_state(None, "canceled") == "CANCELED"
    assert analytics._map_task_state(None, None) == "UNKNOWN"
    assert analytics._task_class_for("X2B-69")["primary"] == "DevOps"
    assert analytics._task_class_for("OTHER")["primary"] == "UNCLASSIFIED"

    assert analytics._parse_period(None) == (None, None)
    assert analytics._parse_period(" ") == (None, None)
    assert analytics._parse_period("..") == (None, None)
    assert analytics._parse_period("2026-12-23/2026-12-24") == (
        "2026-12-23T00:00:00Z", "2026-12-24T23:59:59Z")
    assert analytics._parse_period("2026-12-23") == (
        "2026-12-23T00:00:00Z", "2026-12-23T23:59:59Z")
    assert analytics._parse_period("2026-12-23T10:00:00Z") == (
        "2026-12-23T10:00:00Z", "2026-12-23T10:00:00Z")
    assert analytics._parse_period("2026-12-23..") == ("2026-12-23T00:00:00Z", None)
    assert analytics._parse_period("..2026-12-24") == (None, "2026-12-24T23:59:59Z")
    with pytest.raises(ValueError, match="invalid period"):
        analytics._parse_period("bad")
    with pytest.raises(ValueError, match="invalid period start"):
        analytics._parse_period("bad..2026-12-24")
    with pytest.raises(ValueError, match="invalid period end"):
        analytics._parse_period("2026-12-23..bad")
    with pytest.raises(ValueError, match="start is after"):
        analytics._parse_period("2026-12-24..2026-12-23")

    assert analytics._ts_in_period("2026-12-23T10:00:00Z", None, None) is True
    assert analytics._ts_in_period("bad", "2026-12-23T00:00:00Z", None) is False
    assert analytics._ts_in_period("2026-12-22T10:00:00Z", "2026-12-23T00:00:00Z", None) is False
    assert analytics._ts_in_period("2026-12-24T10:00:00Z", None, "2026-12-23T23:59:59Z") is False
    assert analytics._ts_in_period("2026-12-23T10:00:00Z",
                                   "2026-12-23T00:00:00Z", "2026-12-23T23:59:59Z") is True
    assert analytics._any_ts_in_period([None], None, None) is True
    assert analytics._any_ts_in_period([None, "bad"], "2026-12-23T00:00:00Z", None) is False

    record = {"dataset_id": "d", "arm": "a", "model_profile_id": "p/m",
              "task_class": "DevOps"}
    state = {"benchmark": {"recorded_at_map": {("d", "a"): "2026-12-23T10:00:00Z"}}}
    no_period = {"period": {"from_utc": None, "to_utc": None}}
    assert analytics._benchmark_in_scope(record, state, no_period, ["nope"], None, None) is False
    assert analytics._benchmark_in_scope(record, state, no_period, ["p/"], None, None) is True
    assert analytics._benchmark_in_scope(record, state, no_period, None, ["reviewer"], None) is False
    assert analytics._benchmark_in_scope(record, state, no_period, None, ["executor"], None) is True
    assert analytics._benchmark_in_scope(record, state, no_period, None, None, ["Backend"]) is False
    assert analytics._benchmark_in_scope(record, state, no_period, None, None, ["DevOps"]) is True
    period = {"period": {"from_utc": "2026-12-24T00:00:00Z", "to_utc": None}}
    assert analytics._benchmark_in_scope(record, state, period, None, None, None) is False
    period_ok = {"period": {"from_utc": "2026-12-23T00:00:00Z", "to_utc": None}}
    assert analytics._benchmark_in_scope(record, state, period_ok, None, None, None) is True


# ---------------------------------------------------------------------------
# xplan / itsplan / a4 evidence
# ---------------------------------------------------------------------------


def test_analytics_xplan_collection_variants(tmp_path, monkeypatch):
    workspace = tmp_path / "ws"
    repo = tmp_path / "repo"
    workspace.mkdir()
    repo.mkdir()

    missing = analytics._collect_xplan(workspace, repo, NOW, None)
    assert missing["source_rows"][0]["status"] == "MISSING"

    explicit_missing = analytics._collect_xplan(
        workspace, repo, NOW, tmp_path / "not-there.json")
    assert explicit_missing["source_rows"][0]["status"] == "ERROR"

    xplan_dir = workspace / "xplan"
    xplan_dir.mkdir()
    _write(xplan_dir / "board-old.json", json.dumps([
        "bad", {"identifier": ""},
        {"id": 1, "identifier": "X2B-1", "title": "one",
         "column": {"name": "In Progress", "stateType": "started"},
         "createdAt": "2026-12-20T00:00:00Z", "updatedAt": "2026-12-20T00:00:00Z",
         "labels": ["backend", {"name": "security"}, 1, 99],
         "labelIds": [2, 1], "parentId": 9},
        {"id": 2, "identifier": "X2B-2", "title": "two",
         "columnName": "Done", "updatedAt": "2026-12-19T00:00:00Z"},
    ]))
    _write(xplan_dir / "board-new.json", json.dumps({
        "issues": [
            {"id": 9, "identifier": "X2B-9", "column": {"name": "Done",
                                                       "stateType": "completed"},
             "labels": [1], "updatedAt": "2026-12-22T00:00:00Z"},
            {"identifier": "X2B-10", "column": {"name": "In Review"},
             "updatedAt": "2026-12-21T00:00:00Z"},
        ]}))
    _write(xplan_dir / "project.json", json.dumps({
        "labels": [{"id": 1, "name": "backend"}, {"id": 2, "name": "security"},
                   "bad", {"id": None, "name": "x"}]}))
    result = analytics._collect_xplan(workspace, repo, NOW, None)
    assert result["available"] is True
    assert result["meta"]["snapshot"] == str(xplan_dir / "board-new.json")
    tasks = {task["task_id"]: task for task in result["tasks"]}
    assert tasks["X2B-9"]["state"] == "DONE"
    assert tasks["X2B-9"]["labels"] == ["backend"]
    assert tasks["X2B-10"]["state"] == "IN_REVIEW"
    assert result["source_rows"][0]["status"] == "OK"

    # dict with tasks container and labels by id incl parent mapping
    _write(xplan_dir / "board-old.json", json.dumps({
        "tasks": [
            {"id": 1, "identifier": "X2B-1", "title": "parent",
             "column": {"name": "Todo"}, "updatedAt": "2026-12-25T00:00:00Z"},
            {"id": 3, "identifier": "X2B-3", "title": "child",
             "column": {"name": "Todo"}, "parentId": 1,
             "labels": [2], "labelIds": [2],
             "updatedAt": "2026-12-24T00:00:00Z"},
        ]}))
    result2 = analytics._collect_xplan(workspace, repo, NOW, None)
    assert result2["meta"]["snapshot"] == str(xplan_dir / "board-old.json")
    child = next(task for task in result2["tasks"] if task["task_id"] == "X2B-3")
    assert child["parent_task_id"] == "X2B-1"
    assert child["labels"] == ["security"]

    # all candidates unreadable -> ERROR
    _write(xplan_dir / "board-old.json", "{bad")
    _write(xplan_dir / "board-new.json", json.dumps({"not": "tasks"}))
    (xplan_dir / "project.json").unlink()
    result3 = analytics._collect_xplan(workspace, repo, NOW, None)
    assert result3["available"] is False
    assert result3["source_rows"][0]["status"] == "ERROR"

    # glob OSError -> no candidates -> MISSING
    other = tmp_path / "ws-glob"
    (other / "xplan").mkdir(parents=True)
    original_glob = Path.glob

    def broken_glob(self, pattern):
        if self == other / "xplan":
            raise OSError("denied")
        return original_glob(self, pattern)

    monkeypatch.setattr(Path, "glob", broken_glob)
    glob_fail = analytics._collect_xplan(other, repo, NOW, None)
    assert glob_fail["source_rows"][0]["status"] == "MISSING"


def test_analytics_itsplan_run_and_live_collection(tmp_path, monkeypatch):
    monkeypatch.setattr(analytics, "DEFAULT_ITSAPLAN", tmp_path / "missing-cli")
    assert analytics._run_itsplan(["projects"]) == (None, "itsaplan-4prime CLI not found")

    cli = tmp_path / "itsaplan"
    cli.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(analytics, "DEFAULT_ITSAPLAN", cli)
    monkeypatch.setattr(analytics.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(
        OSError("cannot exec")))
    assert "OSError" in analytics._run_itsplan(["projects"])[1]
    monkeypatch.setattr(analytics.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=1, stdout="", stderr="denied"))
    assert "exit 1" in analytics._run_itsplan(["projects"])[1]
    monkeypatch.setattr(analytics.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout="{bad", stderr=""))
    assert "not JSON" in analytics._run_itsplan(["projects"])[1]
    monkeypatch.setattr(analytics.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout='{"ok": true}', stderr=""))
    assert analytics._run_itsplan(["projects"]) == ({"ok": True}, None)

    calls = []

    def fake_run(args, timeout=10.0):
        calls.append(args)
        if args == ["projects"]:
            return None, "projects denied"
        raise AssertionError(args)

    monkeypatch.setattr(analytics, "_run_itsplan", fake_run)
    failed = analytics._collect_itsplan_live(NOW)
    assert failed["live_used"] is False
    assert [row["source_id"] for row in failed["source_rows"]] == [
        "itsplan_live", "itsplan_4prime"]
    assert all(row["status"] == "UNKNOWN" for row in failed["source_rows"])

    def fake_live(args, timeout=10.0):
        if args == ["projects"]:
            return [{"key": "4prime-app"}, {"name": "x2b"}], None
        return {"identifier": "X2B-69", "column": {"name": "In Progress"},
                "completedAt": None, "id": 69}, None

    monkeypatch.setattr(analytics, "_run_itsplan", fake_live)
    live = analytics._collect_itsplan_live(NOW)
    assert live["live_used"] is True and live["has_4prime_project"] is True
    assert live["issue"]["identifier"] == "X2B-69"
    assert live["source_rows"][0]["status"] == "OK"
    assert live["source_rows"][1]["status"] == "OK"

    def fake_partial(args, timeout=10.0):
        if args == ["projects"]:
            return [{"key": "x2b"}], None
        return None, "issue failed"

    monkeypatch.setattr(analytics, "_run_itsplan", fake_partial)
    partial = analytics._collect_itsplan_live(NOW)
    assert partial["live_used"] is False
    assert partial["has_4prime_project"] is False
    assert partial["source_rows"][0]["status"] == "PARTIAL"
    assert partial["source_rows"][1]["status"] == "UNKNOWN"


def test_analytics_a4_evidence_variants(tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    missing = analytics._collect_a4_evidence(workspace, NOW)
    assert missing["available"] is False and missing["source_rows"][0]["status"] == "MISSING"

    evidence_dir = workspace.parent / "a4-4prime-real-task-20261223" / "evidence"
    evidence_dir.mkdir(parents=True)
    empty = analytics._collect_a4_evidence(workspace, NOW)
    assert empty["available"] is False and empty["source_rows"][0]["status"] == "PARTIAL"

    for name in ("evidence-manifest.json", "task-spec.json", "mr-final.json",
                 "ci-pipeline.json", "itsplan-reconciliation.json", "metrics.json"):
        _write(evidence_dir / name, "{bad")
    invalid = analytics._collect_a4_evidence(workspace, NOW)
    assert invalid["source_rows"][0]["status"] == "PARTIAL"

    # valid manifest MR summary + pipeline + invalid sha fields
    manifest = {
        "task_id": "a4-task", "generated_at_utc": "2026-12-23T13:00:00Z",
        "decision": "READY",
        "mr": {"iid": 25, "sha": SHA, "web_url": "not-a-url",
               "head_pipeline": {"id": 99}},
    }
    _write_json(evidence_dir / "evidence-manifest.json", manifest)
    _write_json(evidence_dir / "task-spec.json", {
        "created_at_utc": "2026-12-23T10:00:00Z",
        "project": {"issue_id": "ISSUE-1"}})
    _write(evidence_dir / "mr-final.json", "{bad")
    _write_json(evidence_dir / "ci-pipeline.json", {
        "id": 99, "sha": SHA, "status": "success", "ref": None,
        "created_at": "2026-12-23T12:54:00Z", "finished_at": "2026-12-23T13:00:00Z",
        "duration": 100})
    _write_json(evidence_dir / "itsplan-reconciliation.json", {
        "itsplan_binding": {"has_4prime_project": False},
        "issue_reference": {"baseline_sha": "not-a-sha", "candidate_sha": "bad"}})
    _write_json(evidence_dir / "metrics.json", {"schema": "m", "tokens": {}})
    _write(evidence_dir / "exception-receipt-ex02.json", "{}")
    _write(evidence_dir / "candidate.diff", "diff")
    result = analytics._collect_a4_evidence(workspace, NOW)
    assert result["available"] is True
    assert result["task_id"] == "a4-task"
    # reconciliation baseline is invalid; manifest MR sha is a valid candidate
    assert result["baseline_sha"] is None and result["candidate_sha"] == SHA
    assert result["merge_requests"][0]["iid"] == 25
    assert result["merge_requests"][0]["repository"] == "x2b-group/4prime-app"
    assert result["merge_requests"][0]["pipeline_id"] == "99"
    pipeline = result["pipelines"][0]
    assert pipeline["mr_iid"] == 25  # ref falsy -> fallback to merge request iid
    assert result["meta"]["has_4prime_project"] is False
    assert any(name == "exception-receipt-ex02.json"
               for name, _path in result["evidence_files"])

    # mr-final takes priority, web_url repository parse, head pipeline fallback
    _write_json(evidence_dir / "mr-final.json", {
        "iid": 25, "sha": SHA2, "state": "opened", "draft": False,
        "created_at": "2026-12-23T12:00:00Z", "updated_at": "2026-12-23T12:30:00Z",
        "web_url": "https://gitlab.com/x2b-group/4prime-app/-/merge_requests/25",
        "source_branch": "fix/x", "target_branch": "main",
        "diff_refs": {"base_sha": SHA},
    })
    _write(evidence_dir / "evidence-manifest.json", json.dumps({
        "task_id": "a4-task", "decision": "READY", "generated_at_utc": "bad"}))
    _write_json(evidence_dir / "ci-pipeline.json", {
        "id": 100, "sha": SHA2, "status": "success",
        "ref": "refs/merge_requests/25/head", "created_at": "bad"})
    mr_result = analytics._collect_a4_evidence(workspace, NOW)
    mr = mr_result["merge_requests"][0]
    assert mr["repository"] == "x2b-group/4prime-app"
    assert mr["head_sha"] == SHA2
    assert mr["pipeline_id"] == "100"
    assert mr_result["pipelines"][0]["mr_iid"] == 25
    assert mr_result["baseline_sha"] == SHA
    assert mr_result["candidate_sha"] == SHA2

    # manifest-only MR without head pipeline and no ci id -> pipeline fallback
    (evidence_dir / "mr-final.json").unlink()
    _write(evidence_dir / "ci-pipeline.json", "{bad")
    _write(evidence_dir / "evidence-manifest.json", json.dumps({
        "task_id": "a4-task", "decision": "READY",
        "mr": {"iid": 25, "sha": SHA, "web_url": "https://example.test/grp/proj/-/merge_requests/25"},
        "generated_at_utc": "2026-12-23T13:00:00Z"}))
    manifest_only = analytics._collect_a4_evidence(workspace, NOW)
    assert manifest_only["merge_requests"][0]["pipeline_id"] is None
    assert manifest_only["merge_requests"][0]["repository"] == "grp/proj"
    assert manifest_only["pipelines"] == []


# ---------------------------------------------------------------------------
# quality receipts
# ---------------------------------------------------------------------------


def test_analytics_quality_validation_errors():
    assert analytics._validate_quality_receipt([]) == ["receipt must be a JSON object"]
    assert analytics._validate_quality_receipt(_valid_quality_receipt()) == []

    data = _valid_quality_receipt(schema="wrong")
    assert any("unsupported schema" in error for error in analytics._validate_quality_receipt(data))
    assert "task_id must be a non-empty string" in analytics._validate_quality_receipt(
        _valid_quality_receipt(task_id=""))
    empty = analytics._validate_quality_receipt({})
    for expected in (
        "missing required field: task_id", "missing required field: project",
        "missing required field: source_sha", "missing required field: candidate_sha",
        "missing required field: metrics", "missing required field: critical_gates",
        "missing required field: quality_verdict", "missing required field: resource_verdict",
        "missing required field: verdict", "missing required field: evidence",
    ):
        assert expected in empty
    assert "project must be a non-empty string" in analytics._validate_quality_receipt(
        _valid_quality_receipt(project=" "))
    assert "source_sha must be a string or null" in analytics._validate_quality_receipt(
        _valid_quality_receipt(source_sha=123))
    assert "candidate_sha must be a string or null" in analytics._validate_quality_receipt(
        _valid_quality_receipt(candidate_sha=" "))
    assert "metrics must be an object" in analytics._validate_quality_receipt(
        _valid_quality_receipt(metrics=[]))
    bad_metrics = dict(_valid_quality_receipt()["metrics"])
    bad_metrics["Q01"] = "bad"
    bad_metrics["Q02"] = {"status": "BOGUS"}
    metric_errors = analytics._validate_quality_receipt(
        _valid_quality_receipt(metrics=bad_metrics))
    assert "metrics.Q01 must be an object" in metric_errors
    assert any("metrics.Q02.status invalid" in error for error in metric_errors)
    assert "critical_gates must be an object" in analytics._validate_quality_receipt(
        _valid_quality_receipt(critical_gates=[]))
    bad_gates = dict(_valid_quality_receipt()["critical_gates"])
    bad_gates["security"] = "bad"
    bad_gates["tests"] = {"status": "BOGUS"}
    gate_errors = analytics._validate_quality_receipt(
        _valid_quality_receipt(critical_gates=bad_gates))
    assert "critical_gates.security must be an object" in gate_errors
    assert any("critical_gates.tests.status invalid" in error for error in gate_errors)
    assert any("quality_verdict invalid" in error for error in analytics._validate_quality_receipt(
        _valid_quality_receipt(quality_verdict="BAD")))
    assert any("resource_verdict invalid" in error for error in analytics._validate_quality_receipt(
        _valid_quality_receipt(resource_verdict="BAD")))
    assert any("verdict invalid" in error for error in analytics._validate_quality_receipt(
        _valid_quality_receipt(verdict="BAD")))
    assert "evidence must be a non-empty array" in analytics._validate_quality_receipt(
        _valid_quality_receipt(evidence=[]))
    ev_errors = analytics._validate_quality_receipt(
        _valid_quality_receipt(evidence=["bad", {"kind": "", "reference": ""}]))
    assert "evidence[0] must be an object" in ev_errors
    assert "evidence[1].kind must be a non-empty string" in ev_errors
    assert "evidence[1].reference must be a non-empty string" in ev_errors


def test_analytics_iter_quality_files_and_collect_quality_status_matrix(tmp_path, monkeypatch):
    assert analytics._iter_quality_files(tmp_path / "missing") == []
    root = tmp_path / "root"
    root.mkdir()
    _write_json(root / "ok.json", {})
    _write_json(root / "a" / "b" / "c" / "d" / "too-deep.json", {})
    assert [path.name for path in analytics._iter_quality_files(root)] == ["ok.json"]

    outside = tmp_path / "outside.json"
    _write_json(outside, {})
    original_rglob = Path.rglob
    monkeypatch.setattr(Path, "rglob", lambda self, pattern, *args, **kwargs: [outside, Path("x")])
    # outside path not relative to root is skipped; Path("x") also fails relative_to
    assert analytics._iter_quality_files(root) == []
    monkeypatch.setattr(Path, "rglob", lambda self, pattern, *args, **kwargs: (_ for _ in ()).throw(OSError("denied")))
    assert analytics._iter_quality_files(root) == []
    monkeypatch.setattr(Path, "rglob",
                        lambda self, pattern, *args, **kwargs: [root / f"f{i}.json" for i in range(205)])
    assert len(analytics._iter_quality_files(root)) == 200
    monkeypatch.setattr(Path, "rglob", original_rglob)

    # empty roots existing -> OK 0 matched
    empty_root = tmp_path / "empty"
    empty_root.mkdir()
    empty = analytics._collect_quality(tmp_path / "repo", tmp_path / "ws", NOW, [empty_root])
    assert empty["source_row"]["status"] == "OK"
    assert "0 quality receipt JSON files matched" in empty["source_row"]["detail"]
    missing = analytics._collect_quality(
        tmp_path / "repo", tmp_path / "ws", NOW, [tmp_path / "absent"])
    assert missing["source_row"]["status"] == "MISSING"

    # root is a file containing valid receipt
    receipt_file = tmp_path / "receipt.json"
    _write_json(receipt_file, _valid_quality_receipt())
    file_result = analytics._collect_quality(
        tmp_path / "repo", tmp_path / "ws", NOW, [receipt_file])
    assert file_result["source_row"]["status"] == "OK"
    assert file_result["receipt_paths"] == [str(receipt_file)]

    # invalid JSON only -> PARTIAL branch with 0 valid
    bad_only = tmp_path / "bad-only"
    bad_only.mkdir()
    _write(bad_only / "bad.json", "{bad")
    _write_json(bad_only / "wrong.json", {"schema": "other"})
    _write(bad_only / "empty.json", "[]")
    bad_result = analytics._collect_quality(
        tmp_path / "repo", tmp_path / "ws", NOW, [bad_only])
    assert bad_result["source_row"]["status"] == "PARTIAL"
    assert "0 valid, 1 invalid" in bad_result["source_row"]["detail"]

    # mixed valid/invalid -> PARTIAL
    mixed = tmp_path / "mixed"
    mixed.mkdir()
    _write_json(mixed / "bad.json", _valid_quality_receipt(evidence=[]))
    mixed_result = analytics._collect_quality(
        tmp_path / "repo", tmp_path / "ws", NOW, [mixed])
    assert mixed_result["source_row"]["status"] == "PARTIAL"
    assert "0 valid, 1 invalid" in mixed_result["source_row"]["detail"]

    # valid only -> OK; metric statuses normalize invalid -> UNKNOWN; NOT_RUN-only metrics
    valid_dir = tmp_path / "valid"
    valid_dir.mkdir()
    receipt = _valid_quality_receipt()
    receipt["metrics"] = {
        "Q01": {"status": "PASS"}, "Q02": {"status": "PARTIAL"},
        "Q03": {"status": "NOT_RUN"},
    }
    receipt["critical_gates"] = {
        "financial_integrity": {"status": "FAIL"},
        "security": {"status": "PASS"},
    }
    receipt["resource_verdict"] = "PARTIAL"
    receipt["quality_verdict"] = "PARTIAL"
    receipt["verdict"] = "REWORK"
    _write_json(valid_dir / "r1.json", receipt)
    valid_result = analytics._collect_quality(
        tmp_path / "repo", tmp_path / "ws", NOW, [valid_dir])
    assert valid_result["source_row"]["status"] == "OK"
    summary = valid_result["summary"]
    assert summary["metrics"]["Q01"]["status"] == "VALUE"
    assert summary["metrics"]["Q01"]["value"] == "PASS=1"
    assert summary["metrics"]["Q02"]["status"] == "VALUE"
    assert summary["metrics"]["Q02"]["value"] == "PARTIAL=1"
    assert summary["metrics"]["Q03"]["status"] == "NOT_RUN"
    assert summary["critical_gates"]["financial_integrity"]["status"] == "FAIL"
    assert summary["critical_gates"]["security"]["status"] == "PASS"
    assert summary["critical_gates"]["mandatory_tests"]["status"] == "NOT_RUN"
    assert summary["verdicts"]["overall_verdict"] == "REJECT"
    assert summary["verdicts"]["quality_verdict"] == "FAIL"  # critical gate failure
    assert summary["verdicts"]["resource_verdict"] == "PARTIAL"

    # gate aggregation states and verdict combinations across directories
    scenarios = [
        ({"critical_gates": {"security": {"status": "UNKNOWN"}},
          "quality_verdict": "BLOCKED", "resource_verdict": "FAIL", "verdict": "BLOCKED"},
         "UNKNOWN", "FAIL", "BLOCKED", "BLOCKED"),
        ({"critical_gates": {"security": {"status": "NOT_APPLICABLE"}},
          "quality_verdict": "INSUFFICIENT_EVIDENCE",
          "resource_verdict": "INSUFFICIENT_EVIDENCE", "verdict": "INSUFFICIENT_EVIDENCE"},
         "NOT_APPLICABLE", "INSUFFICIENT_EVIDENCE", "INSUFFICIENT_EVIDENCE",
         "INSUFFICIENT_EVIDENCE"),
        ({"critical_gates": {"security": {"status": "NOT_RUN"}},
          "quality_verdict": "PASS", "resource_verdict": "PASS", "verdict": "ACCEPT"},
         "NOT_RUN", "PASS", "PASS", "ACCEPT"),
        ({"critical_gates": {"security": {"status": "PASS"}},
          "quality_verdict": "FAIL", "resource_verdict": "UNKNOWN", "verdict": "REWORK"},
         "PASS", "UNKNOWN", "FAIL", "REWORK"),
        ({"critical_gates": {"security": {"status": "PASS"}},
          "quality_verdict": "PASS", "resource_verdict": "FAIL", "verdict": "BLOCKED"},
         "PASS", "FAIL", "PASS", "BLOCKED"),
    ]
    for index, (overrides, gate_status, resource_verdict, quality_verdict, overall) in enumerate(scenarios):
        case_dir = tmp_path / f"case-{index}"
        case_dir.mkdir()
        _write_json(case_dir / "r.json", _valid_quality_receipt(**overrides))
        case = analytics._collect_quality(
            tmp_path / "repo", tmp_path / "ws", NOW, [case_dir])
        assert case["summary"]["critical_gates"]["security"]["status"] == gate_status
        assert case["summary"]["verdicts"]["resource_verdict"] == resource_verdict
        assert case["summary"]["verdicts"]["quality_verdict"] == quality_verdict
        assert case["summary"]["verdicts"]["overall_verdict"] == overall

    # invalid gate definition and metric missing in one of two receipts
    combo_dir = tmp_path / "combo"
    combo_dir.mkdir()
    r1 = _valid_quality_receipt()
    r1["critical_gates"] = {"security": "bad"}
    r2 = _valid_quality_receipt()
    r2["metrics"] = {"Q01": {"status": "PASS"}}
    _write_json(combo_dir / "r1.json", r1)
    _write_json(combo_dir / "r2.json", r2)
    combo = analytics._collect_quality(
        tmp_path / "repo", tmp_path / "ws", NOW, [combo_dir])
    assert combo["summary"]["metrics"]["Q01"]["status"] == "VALUE"
    assert combo["summary"]["verdicts"]["quality_verdict"] == "PASS"
    assert combo["summary"]["verdicts"]["resource_verdict"] == "PASS"
    assert combo["summary"]["verdicts"]["overall_verdict"] == "ACCEPT"


# ---------------------------------------------------------------------------
# git collection
# ---------------------------------------------------------------------------


def test_analytics_git_helpers_and_diff_stats(tmp_path, monkeypatch):
    counts = analytics._parse_porcelain_counts(
        b" M a\0?? b\0AA c\0R  old\0new\0DD d\0\x01\0")
    assert counts["entries"] == 5 and counts["untracked"] == 1
    assert counts["staged"] == 3 and counts["modified"] == 3
    assert counts["conflicted"] == 2 and counts["deleted"] == 1
    for path, category in (
        ("package-lock.json", "lockfiles"),
        ("sub/foo.lock", "lockfiles"),
        ("foo-lock.json", "lockfiles"),
        ("dist/app.js", "generated"),
        ("src/x.min.js", "generated"),
        ("tests/test_x.py", "tests"),
        ("docs/readme.md", "docs"),
        (".github/workflows/ci.yml", "ci_infra"),
        ("src/app.py", "source"),
        ("config.json", "config"),
        (".env", "config"),
        ("unknown.bin", "other"),
    ):
        assert analytics._git_file_category(path) == category, path

    responses = {
        ("diff", "--name-status", "base", "sha"): (
            "R100\told.py\tnew.py\nC1\torig.py\tcopy.py\nA\tadded.py\nD\tdeleted.py\n"
            "M\tmod.py\nT\ttype.py\nX\tweird.py\nmalformed\n", ""),
        ("diff", "--numstat", "base", "sha"): (
            "10\t2\tnew.py\n5\t0\tdocs/{old => new}.md\n-\t-\timage.png\n"
            "bad\tline\n", ""),
    }

    def fake_run_git_text(repo, args, timeout=10.0):
        return responses.get(tuple(args), (None, "unexpected"))

    monkeypatch.setattr(analytics, "_run_git_text", fake_run_git_text)
    files, loc, categories, extra, error = analytics._diff_stats(
        tmp_path, "sha", "base")
    assert error is None
    assert files == {"created": 1, "modified": 4, "deleted": 1, "renamed": 1, "total": 7}
    assert loc == {"added": 15, "deleted": 2, "binary_files": 1}
    assert categories["source"]["added"] == 10
    assert extra == {"added": 0, "deleted": 0}

    monkeypatch.setattr(analytics, "_run_git_text", lambda *a, **k: (None, "diff failed"))
    files2, loc2, categories2, _, error2 = analytics._diff_stats(tmp_path, "sha", None)
    assert error2 == "diff failed"
    assert files2["total"] == 0 and loc2["added"] == 0 and categories2 == {}

    monkeypatch.setattr(analytics.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout=b"hello", stderr=b""))
    assert analytics._run_git(tmp_path, ["status"]) == ("hello", b"hello", "")
    monkeypatch.setattr(analytics.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=1, stdout=b"", stderr=b"denied"))
    text, raw, err = analytics._run_git(tmp_path, ["status"])
    assert text is None and raw is None and err == "denied"
    monkeypatch.setattr(analytics.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=1, stdout=b"", stderr=b""))
    assert "git exit 1" in analytics._run_git(tmp_path, ["status"])[2]
    monkeypatch.setattr(analytics.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(
        OSError("git missing")))
    assert "OSError" in analytics._run_git(tmp_path, ["status"])[2]
    env = analytics._git_env()
    assert env["GIT_OPTIONAL_LOCKS"] == "0"
    assert "GIT_DIR" not in env


def test_analytics_discover_repo_specs_and_inspect_head(tmp_path, monkeypatch):
    repo = tmp_path / "alpha-wiki-creator"
    repo.mkdir()
    workspace = tmp_path / "workspace"
    (workspace / "work").mkdir(parents=True)
    monkeypatch.setattr(analytics, "__file__", str(repo / "scripts" / "alphadev_analytics.py"))

    wt_dir = tmp_path / "wts" / "worktree"
    wt_dir.mkdir(parents=True)
    wt_other = tmp_path / "wts" / "feature"
    wt_other.mkdir(parents=True)
    prunable = tmp_path / "wts" / "prunable"
    prunable.mkdir(parents=True)
    missing_wt = tmp_path / "wts" / "missing"
    worktree_out = "\n".join([
        f"worktree {repo}", "",
        f"worktree {wt_dir}", "",
        f"worktree {wt_other}", "",
        f"worktree {prunable}", "prunable", "",
        f"worktree {missing_wt}", "",
    ])
    monkeypatch.setattr(analytics, "_run_git_text", lambda r, args, **k: (
        (worktree_out, "") if args[:1] == ["worktree"] else (None, "no")))

    x2b = tmp_path / "x2b"
    x2b.mkdir()
    ai = tmp_path / "ai"
    ai.mkdir()
    monkeypatch.setattr(analytics, "DEFAULT_X2B_CHECKOUT", x2b)
    monkeypatch.setattr(analytics, "DEFAULT_AI_INFRA_REPO", ai)
    for index in range(13):
        child = workspace / "work" / f"child-{index:02d}"
        (child / "wt").mkdir(parents=True)
        (child / "wt" / ".git").write_text("gitdir: x\n", encoding="utf-8")
    main_child = workspace / "work" / "main-direct"
    main_child.mkdir()
    (main_child / ".git").write_text("gitdir: x\n", encoding="utf-8")
    (workspace / "work" / "plain").write_text("x", encoding="utf-8")

    a4_base = workspace.parent / "a4-4prime-real-task-20261223"
    for folder in ("app", "design-system", "site"):
        (a4_base / folder).mkdir(parents=True)
        (a4_base / folder / ".git").write_text("gitdir: x\n", encoding="utf-8")
    benchmark = tmp_path / "bench"
    for name in ("arm-a", "arm-b"):
        (benchmark / "worktrees" / name).mkdir(parents=True)
        (benchmark / "worktrees" / name / ".git").write_text("gitdir: x\n", encoding="utf-8")
    extra_dir = tmp_path / "extra"
    extra_dir.mkdir()
    extra_default = tmp_path / "extra-default"
    extra_default.mkdir()
    specs = analytics._discover_repo_specs(
        repo, workspace, benchmark,
        [{"project": "Extra", "path": str(extra_dir)}, {"name": "default"},
         {"path": str(extra_default)}, "bad"])
    names = {(spec["project"], spec["name"]) for spec in specs}
    assert ("Alpha-Wiki", "alpha-wiki-creator") in names
    assert ("Alpha-Wiki", "wts/worktree") in names
    assert ("Alpha-Wiki", "worktree:feature") in names  # not prunable
    assert ("Alpha-Wiki", "worktree:prunable") not in names
    assert ("Alpha-Wiki", "worktree:missing") not in names
    assert ("X2B", "x2b-shared-checkout") in names
    assert ("AI-Infra", "ai-infra-market") in names
    assert sum(1 for spec in specs if spec["name"].startswith("work/")) == 12
    assert ("4Prime", "4prime-app") in names
    assert ("X2B", "benchmark-arm-a") in names
    assert ("Extra", "extra") in names
    assert ("UNKNOWN", "extra-default") in names
    assert specs == sorted(specs, key=lambda s: (
        analytics.PROJECT_ORDER.get(s.get("project", ""), 99), str(s.get("path"))))

    # OSError while listing work and benchmark worktrees
    original_iterdir = Path.iterdir

    def broken_iterdir(self):
        if self in (workspace / "work", benchmark / "worktrees"):
            raise OSError("denied")
        return original_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", broken_iterdir)
    specs2 = analytics._discover_repo_specs(repo, workspace, benchmark, None)
    assert specs2 and all(not spec["name"].startswith("work/") for spec in specs2)
    monkeypatch.setattr(Path, "iterdir", original_iterdir)

    # _inspect_repo_head error paths
    assert analytics._inspect_repo_head({"path": str(tmp_path / "missing")})["status"] == "MISSING"
    plain = tmp_path / "plain"
    plain.mkdir()
    assert analytics._inspect_repo_head({"path": str(plain)})["status"] == "NOT_GIT"

    git_repo = tmp_path / "git"
    git_repo.mkdir()
    (git_repo / ".git").write_text("gitdir: x\n", encoding="utf-8")
    calls = []

    def fake_text(repo_path, args, **kwargs):
        calls.append(tuple(args))
        if args == ["rev-parse", "--path-format=absolute", "--git-common-dir"]:
            return None, "unsupported"
        if args == ["rev-parse", "--git-common-dir"]:
            return ".git", ""
        if args == ["rev-parse", "HEAD"]:
            return None, "head failed"
        raise AssertionError(args)

    monkeypatch.setattr(analytics, "_run_git_text", fake_text)
    failed = analytics._inspect_repo_head({"path": str(git_repo)})
    assert failed["status"] == "ERROR"
    assert "head failed" in failed["error"]
    assert ("rev-parse", "--git-common-dir") in calls

    def fake_head(repo_path, args, **kwargs):
        if args == ["rev-parse", "--path-format=absolute", "--git-common-dir"]:
            return "", ""
        if args == ["rev-parse", "--abbrev-ref", "HEAD"]:
            return None, ""
        if args == ["rev-parse", "HEAD"]:
            return SHA, ""
        if args[:1] == ["show"]:
            return None, "show failed"
        raise AssertionError(args)

    monkeypatch.setattr(analytics, "_run_git_text", fake_head)
    monkeypatch.setattr(analytics, "_run_git", lambda *a, **k: (None, None, "status failed"))
    partial = analytics._inspect_repo_head({"path": str(git_repo)})
    assert partial["status"] == "PARTIAL"
    assert partial["repository"] == str(git_repo.resolve())
    assert partial["head_sha"] == SHA
    assert partial["branch"] is None

    def fake_commit(repo_path, args, **kwargs):
        if args == ["rev-parse", "--path-format=absolute", "--git-common-dir"]:
            return "not-absolute", ""
        if args == ["rev-parse", "--abbrev-ref", "HEAD"]:
            return "main\n", ""
        if args == ["rev-parse", "HEAD"]:
            return SHA, ""
        if args[:1] == ["show"]:
            return f"{SHA}\x1f{SHA2}\x1f2026-12-23T00:00:00Z\x1fsubject", ""
        raise AssertionError(args)

    monkeypatch.setattr(analytics, "_run_git_text", fake_commit)
    monkeypatch.setattr(analytics, "_run_git", lambda *a, **k: (" M a\0", b" M a\0", ""))
    ok = analytics._inspect_repo_head({"path": str(git_repo)})
    assert ok["status"] == "OK"
    assert ok["branch"] == "main"
    assert ok["dirty_entries"] == 1
    assert ok["commit"]["parents"] == [SHA2]
    assert ok["commit"]["committed_at"] == "2026-12-23T00:00:00Z"


def test_analytics_collect_git_variants(tmp_path, monkeypatch):
    empty = analytics._collect_git(
        tmp_path / "missing", tmp_path / "ws", None, NOW, {}, {}, None)
    assert empty["source_row"]["status"] == "MISSING"

    specs = [
        {"project": "Alpha-Wiki", "name": "a", "path": tmp_path / "a"},
        {"project": "X2B", "name": "b", "path": tmp_path / "b"},
        {"project": "X2B", "name": "c", "path": tmp_path / "c"},
    ]
    monkeypatch.setattr(analytics, "_discover_repo_specs", lambda *a, **k: specs)
    records = [
        {"spec": specs[0], "status": "OK", "error": None, "repository": "/repo",
         "head_sha": SHA, "branch": "main", "dirty_entries": 1,
         "commit": {"sha": SHA, "parents": [SHA2], "committed_at": "2026-12-23T00:00:00Z",
                    "subject": "one"}},
        {"spec": specs[1], "status": "PARTIAL", "error": "show failed", "repository": "/repo",
         "head_sha": SHA, "branch": "feature", "dirty_entries": 0,
         "commit": {"sha": SHA, "parents": [], "committed_at": "2026-12-23T00:00:00Z",
                    "subject": "one"}},
        {"spec": specs[2], "status": "ERROR", "error": "missing", "repository": None,
         "head_sha": None, "branch": None, "dirty_entries": None, "commit": None},
    ]
    monkeypatch.setattr(analytics, "_inspect_repo_head",
                        lambda spec: records[specs.index(spec)])
    calls = []

    def fake_diff(repo, sha, base):
        calls.append((repo, sha, base))
        return ({"created": 1, "modified": 0, "deleted": 0, "renamed": 0, "total": 1},
                {"added": 2, "deleted": 0, "binary_files": 0},
                {"source": {"added": 2, "deleted": 0}},
                {"added": 0, "deleted": 0}, "diff failed")

    monkeypatch.setattr(analytics, "_diff_stats", fake_diff)
    result = analytics._collect_git(
        tmp_path, tmp_path / "ws", None, NOW, {SHA: None}, {SHA: {"X2B-69"}}, None)
    assert result["source_row"]["status"] == "PARTIAL"
    assert "diff stat error" in result["source_row"]["detail"]
    assert "dirty entries observed" in result["source_row"]["detail"]
    assert result["meta"]["readable"] == 2
    assert len(result["meta"]["stats_errors"]) == 1
    commit = result["commits"][0]
    assert commit["files"]["total"] is None
    assert commit["loc"]["added"] is None
    assert "category_breakdown" not in commit
    assert commit["branch"] == "feature"  # lexicographically smallest branch
    assert commit["task_ids"] == ["X2B-69"]
    assert len(commit["worktrees"]) == 2
    assert commit["dirty_worktrees"] == 1
    assert result["repo_project_map"] == {"/repo": ["Alpha-Wiki", "X2B"]}

    # all failures -> ERROR
    monkeypatch.setattr(analytics, "_inspect_repo_head", lambda spec: records[2])
    failed = analytics._collect_git(
        tmp_path, tmp_path / "ws", None, NOW, {}, {}, None)
    assert failed["source_row"]["status"] == "ERROR"


# ---------------------------------------------------------------------------
# GitLab API + collection
# ---------------------------------------------------------------------------


def test_analytics_glab_api_and_collect_gitlab(tmp_path, monkeypatch):
    monkeypatch.setattr(analytics.shutil, "which", lambda name: None)
    assert analytics._glab_api("projects") == (None, "glab CLI not found")

    config = tmp_path / "glab-config"
    config.mkdir()
    monkeypatch.setattr(analytics, "DEFAULT_GLAB_CONFIG", config)
    monkeypatch.setattr(analytics.shutil, "which", lambda name: "/usr/bin/glab")
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured["env"] = kwargs["env"]
        return SimpleNamespace(returncode=0, stdout='{"id": 1}', stderr="")

    monkeypatch.setattr(analytics.subprocess, "run", fake_run)
    assert analytics._glab_api("projects/1") == ({"id": 1}, None)
    assert captured["argv"] == ["/usr/bin/glab", "api", "projects/1"]
    assert captured["env"]["GLAB_CONFIG_DIR"] == str(config)

    monkeypatch.setattr(analytics.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("cmd", 1)))
    error = analytics._glab_api("projects/1")[1]
    assert "TimeoutExpired" in error
    monkeypatch.setattr(analytics.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=1, stdout="", stderr="denied"))
    assert "glab exit 1" in analytics._glab_api("projects/1")[1]
    monkeypatch.setattr(analytics.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout="not-json", stderr=""))
    assert "not JSON" in analytics._glab_api("projects/1")[1]

    # workspace pipeline.json invalid/valid + offline only (live disabled)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _write(workspace / "pipeline.json", "{bad")
    result_bad = analytics._collect_gitlab(workspace, NOW, False, [], [])
    assert result_bad["pipelines"] == []
    assert {row["source_id"]: row["status"] for row in result_bad["source_rows"]}[
        "gitlab_api_readonly"] == "NOT_RUN"

    _write_json(workspace / "pipeline.json", {
        "id": 123, "sha": "bad", "status": "success"})
    result_badsha = analytics._collect_gitlab(workspace, NOW, False, [], [])
    assert result_badsha["pipelines"] == []

    _write_json(workspace / "pipeline.json", {
        "id": 123, "sha": SHA, "ref": "main", "status": "success",
        "source": "push", "created_at": "2026-12-23T00:00:00Z",
        "finished_at": "2026-12-23T01:00:00Z", "duration": 60})
    result_offline = analytics._collect_gitlab(
        workspace, NOW, False, [], [{"project_id": "4Prime", "pipeline_id": "1"}])
    assert [(p["project_id"], p["pipeline_id"]) for p in result_offline["pipelines"]] == [
        ("4Prime", "1"), ("X2B", "123")]
    ws_pipe = result_offline["pipelines"][1]
    assert ws_pipe["sha"] == SHA and ws_pipe["status"] == "success"
    assert ws_pipe["duration_seconds"] == 60
    rows = {row["source_id"]: row for row in result_offline["source_rows"]}
    assert rows["gitlab_evidence_snapshots"]["status"] == "OK"
    assert "1 offline pipeline snapshot" in rows["gitlab_evidence_snapshots"]["detail"] or (
        "2 offline pipeline snapshot" in rows["gitlab_evidence_snapshots"]["detail"])

    # existing MRs only -> offline evidence row without files
    existing_mr = {
        "project_id": "4Prime", "iid": 25, "head_sha": SHA,
        "provenance": {"confidence": "PARSED"}}
    existing_only = analytics._collect_gitlab(workspace, NOW, False, [existing_mr], [])
    assert existing_only["merge_requests"][0]["iid"] == 25
    assert any(row["source_id"] == "gitlab_evidence_snapshots"
               for row in existing_only["source_rows"])

    # Live API: one project returns MR list with varying shapes, other errors
    def fake_api(endpoint, timeout=10.0):
        if endpoint.startswith("projects/88226300/merge_requests?"):
            return [
                "bad",
                {"iid": 999, "sha": "bad"},
                {"iid": 1, "sha": SHA, "state": "opened", "draft": False,
                 "source_branch": "feature-X2B-69", "target_branch": "main",
                 "web_url": "https://gitlab.com/x2b-group/x2b/-/merge_requests/1",
                 "created_at": "2026-12-23T00:00:00Z",
                 "updated_at": "2026-12-23T01:00:00Z",
                 "head_pipeline": {"id": 500}},
                {"iid": 2, "sha": SHA2, "state": "opened", "work_in_progress": True,
                 "source_branch": None,
                 "web_url": "https://example.test/not-matching",
                 "created_at": None, "updated_at": "bad"},
            ], None
        if endpoint.startswith("projects/88405238/merge_requests?"):
            return {"not": "list"}, None
        if endpoint.endswith("!1/pipelines?per_page=5") or "/merge_requests/1/pipelines" in endpoint:
            return [
                {"id": 999, "sha": "bad"},
                {"id": 501, "sha": SHA, "status": "success", "ref": "main",
                 "created_at": "2026-12-23T00:00:00Z",
                 "finished_at": "2026-12-23T02:00:00Z", "duration": 30},
            ], None
        if "/merge_requests/2/pipelines" in endpoint:
            return None, "pipeline denied"
        raise AssertionError(endpoint)

    monkeypatch.setattr(analytics, "_glab_api", fake_api)
    live = analytics._collect_gitlab(workspace, NOW, True, [], [])
    assert live["live"] is True
    assert [mr["iid"] for mr in live["merge_requests"]] == [1, 2]
    mrs = {mr["iid"]: mr for mr in live["merge_requests"] if mr["project_id"] == "X2B"}
    assert mrs[1]["pipeline_id"] == "500"
    assert mrs[1]["task_ids"] == ["X2B-69"]
    assert mrs[2]["draft"] is True
    assert mrs[2]["repository"] == "gitlab-project-88226300"
    pipelines = {p["pipeline_id"]: p for p in live["pipelines"] if p["project_id"] == "X2B"}
    assert "501" in pipelines and pipelines["501"]["mr_iid"] == 1
    row = next(row for row in live["source_rows"] if row["source_id"] == "gitlab_api_readonly")
    assert row["status"] == "PARTIAL"
    assert "unexpected MR list response" in row["detail"]

    # all projects fail -> UNKNOWN source row
    monkeypatch.setattr(analytics, "_glab_api", lambda endpoint, timeout=10.0: (None, "down"))
    failed_live = analytics._collect_gitlab(workspace, NOW, True, [], [])
    row = next(row for row in failed_live["source_rows"] if row["source_id"] == "gitlab_api_readonly")
    assert row["status"] == "UNKNOWN"
    assert failed_live["live"] is False

    # no errors -> OK row and pipeline matching by head sha when mr pipeline id missing
    def fake_api_ok(endpoint, timeout=10.0):
        if endpoint.startswith("projects/88226300/merge_requests?"):
            return [{
                "iid": 3, "sha": SHA, "state": "opened",
                "source_branch": "X2B-69", "web_url": "https://gitlab.com/g/p/-/merge_requests/3",
                "created_at": "2026-12-23T00:00:00Z",
            }], None
        if endpoint.startswith("projects/88405238/merge_requests?"):
            return [], None
        if "/merge_requests/3/pipelines" in endpoint:
            return [{"id": 700, "sha": SHA, "status": "running",
                     "created_at": "2026-12-23T00:00:00Z"}], None
        raise AssertionError(endpoint)

    monkeypatch.setattr(analytics, "_glab_api", fake_api_ok)
    ok_live = analytics._collect_gitlab(workspace, NOW, True, [], [])
    assert ok_live["merge_requests"][0]["pipeline_id"] == "700"
    row = next(row for row in ok_live["source_rows"] if row["source_id"] == "gitlab_api_readonly")
    assert row["status"] == "OK"
    assert ok_live["live"] is True


# ---------------------------------------------------------------------------
# benchmark
# ---------------------------------------------------------------------------


def test_analytics_collect_benchmark_error_and_variant_paths(tmp_path, monkeypatch):
    profiles = {}
    missing_root = analytics._collect_benchmark(None, NOW, profiles)
    assert missing_root["source_rows"][0]["status"] == "MISSING"
    no_dir = analytics._collect_benchmark(tmp_path / "missing", NOW, profiles)
    assert no_dir["source_rows"][0]["status"] == "MISSING"

    bench = tmp_path / "bench"
    bench.mkdir()
    no_comp = analytics._collect_benchmark(bench, NOW, profiles)
    assert no_comp["source_rows"][0]["status"] == "MISSING"
    _write(bench / "BENCH-07" / "comparison.json", "{bad")
    bad = analytics._collect_benchmark(bench, NOW, profiles)
    assert bad["source_rows"][0]["status"] == "ERROR"
    _write_json(bench / "BENCH-07" / "comparison.json", {"schema": "wrong"})
    wrong = analytics._collect_benchmark(bench, NOW, profiles)
    assert wrong["source_rows"][0]["status"] == "PARTIAL"

    # glob fallback returns comparison under non-BENCH-06 directory
    comparison = bench / "BENCH-07" / "comparison.json"
    _write_json(comparison, {
        "schema": analytics.BENCH_SCHEMA,
        "benchmark_id": "BENCH-07",
        "generated_at_utc": "bad",  # fallback to observed
        "task": {"issue": "X2B-69", "baseline_sha": "bad-sha"},
        "model": "opencode-go/deepseek-v4.1-flash",
        "arms": [
            "bad",
            {
                "arm": "arm-a", "session_id": "ses_a",
                "candidate_sha": "bad-sha",
                "model": {"providerID": "p", "id": "m", "variant": "max"},
                "wall_seconds": "bad", "tool_calls": True,
                "tokens": {"uncached_input": 10, "output": 5, "reasoning": 1,
                           "cache_read": 2, "total_combined_input_output_reasoning": 16},
                "oracle": {"status": "PASS", "file": "evidence/oracle-arm-a.json",
                           "passed": "bad", "total": 2},
                "blind_label": "c1",
                "context_system": "custom",
            },
            {
                "arm": "arm-b", "session_id": "ses_b",
                "oracle": {"file": "evidence/missing-oracle.json"},
                "blind_review": {"label": "c2", "verdict": "ACCEPT", "rank": 1},
            },
            {
                "arm": "arm-c",
                "oracle": {},
                "blind_label": "missing-label",
            },
        ],
        "blind_review": {"c1": {"arm": "arm-a", "verdict": "ACCEPT", "rank": 2}},
        "caveats": ["extra caveat", 5],
    })
    _write(bench / "evidence" / "oracle-arm-a.json", "{bad")
    (bench / "worktrees" / "arm-a").mkdir(parents=True)
    result = analytics._collect_benchmark(bench, NOW, profiles)
    assert result["available"] is True
    assert result["meta"]["arms"] == 3
    assert result["meta"]["oracle_files_ok"] == 0
    assert result["meta"]["export_files_ok"] == 0
    assert result["baseline_map"] == {}
    assert result["candidate_task_map"] == {}
    by_arm = {record["arm"]: record for record in result["benchmarks"]}
    assert "extra caveat" in by_arm["arm-a"]["caveats"]
    assert "oracle evidence file unreadable; comparison summary used" in by_arm["arm-a"]["caveats"]
    assert "blind review record missing" in by_arm["arm-c"]["caveats"]
    assert by_arm["arm-a"]["oracle"]["passed"] is None
    assert by_arm["arm-a"]["blind_review"]["label"] == "c1"
    assert by_arm["arm-a"]["context_system"] == "custom"
    assert by_arm["arm-b"]["blind_review"]["verdict"] == "ACCEPT"
    assert by_arm["arm-b"]["caveats"]
    assert result["source_rows"][0]["status"] == "PARTIAL"
    assert any(row["source_id"] == "opencode_session_exports"
               and row["status"] == "PARTIAL" for row in result["source_rows"])
    assert result["recorded_at_map"][("x2b-69-bench-07", "arm-a")] == NOW

    # complete dataset with oracle + session export files and mismatches
    _write_json(bench / "BENCH-06" / "comparison.json", {
        "schema": analytics.BENCH_SCHEMA,
        "benchmark_id": "BENCH-06",
        "generated_at_utc": "2026-12-23T18:08:44Z",
        "task": {"issue": "X2B-69", "baseline_sha": SHA},
        "model": "opencode-go/deepseek-v4.1-flash variant max",
        "arms": [{
            "arm": "arm-a", "session_id": "ses_a", "candidate_sha": SHA2,
            "wall_seconds": 10.0, "time_to_first_edit_seconds": 2.0,
            "tool_calls": 3, "messages": 4, "files_changed": 1,
            "loc_added": 2, "loc_deleted": 1,
            "tokens": {"uncached_input": 100, "output": 10, "reasoning": 5,
                       "cache_read": 50, "total_combined_input_output_reasoning": 115},
            "oracle": {"status": "PASS", "passed": 1, "total": 2,
                       "file": "evidence/oracle-arm-a.json"},
            "blind_label": "c1",
            "blind_review": {"label": "c1", "verdict": "ACCEPT", "rank": 1},
        }],
        "blind_review": {"c1": {"arm": "arm-a", "verdict": "REWORK", "rank": 2}},
    })
    _write_json(bench / "evidence" / "oracle-arm-a.json", {
        "status": "PASS", "mandatory_passed": None, "mandatory_checks": None,
        "candidate_head": SHA, "baseline_sha": SHA2,
        "checked_at_utc": "2026-12-23T17:30:00Z",
    })
    _write_json(bench / "evidence" / "session-arm-a.json", {
        "info": {"id": "ses_other", "time": {"created": 1798000000000, "updated": 1798000100000}}})
    complete = analytics._collect_benchmark(bench, NOW, profiles)
    assert complete["meta"]["oracle_files_ok"] == 1
    assert complete["meta"]["export_files_ok"] == 1
    assert complete["source_rows"][0]["status"] == "OK"
    record = complete["benchmarks"][0]
    assert record["blind_review"]["label"] == "c1"
    assert "oracle candidate_head differs from comparison candidate_sha" in record["caveats"]
    assert "oracle baseline_sha differs from comparison baseline_sha" in record["caveats"]
    assert "session export id differs from comparison session_id" in record["caveats"]
    assert complete["agent_runs"][0]["started_at"] is not None
    assert complete["acceptance_evidence"]

    # glob OSError handled and exports status row when arms exist but no exports
    class _BrokenGlob:
        pass

    bench2 = tmp_path / "bench2"
    bench2.mkdir()
    original_glob = Path.glob

    def broken_glob(self, pattern):
        if self == bench2:
            raise OSError("denied")
        return original_glob(self, pattern)

    monkeypatch.setattr(Path, "glob", broken_glob)
    glob_fail = analytics._collect_benchmark(bench2, NOW, profiles)
    assert glob_fail["source_rows"][0]["status"] == "MISSING"


# ---------------------------------------------------------------------------
# OpenCode + Codex collectors
# ---------------------------------------------------------------------------


def test_analytics_collect_opencode_fallback_and_error_paths(tmp_path, monkeypatch):
    profiles = {}
    missing = analytics._collect_opencode(tmp_path / "missing.db", NOW, profiles)
    assert missing["source_row"]["status"] == "MISSING"

    fake_db = tmp_path / "fake.db"
    fake_db.write_bytes(b"db")
    monkeypatch.setattr(analytics.sqlite3, "connect",
                        lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
    failed = analytics._collect_opencode(fake_db, NOW, profiles)
    assert failed["source_row"]["status"] == "ERROR"
    assert "OperationalError" in failed["source_row"]["detail"]
    monkeypatch.undo()

    class _BrokenConn:
        row_factory = None

        def execute(self, *a, **k):
            raise sqlite3.OperationalError("query failed")

        def close(self):
            raise sqlite3.Error("close failed")

    monkeypatch.setattr(analytics.sqlite3, "connect", lambda *a, **k: _BrokenConn())
    query_failed = analytics._collect_opencode(fake_db, NOW, profiles)
    assert query_failed["source_row"]["status"] == "ERROR"
    assert "query failed" in query_failed["source_row"]["detail"]
    monkeypatch.undo()

    # DB with no session tables
    empty_db = tmp_path / "empty.db"
    conn = sqlite3.connect(empty_db)
    conn.execute("CREATE TABLE other (id TEXT)")
    conn.commit()
    conn.close()
    no_table = analytics._collect_opencode(empty_db, NOW, profiles)
    assert no_table["source_row"]["status"] == "ERROR"
    assert "no session_v2" in no_table["source_row"]["detail"]

    # Legacy session table only, fallback path
    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy_db)
    conn.execute(
        "CREATE TABLE session (id TEXT, parent_id TEXT, fork_session_id TEXT, "
        "directory TEXT, agent TEXT, model TEXT, cost REAL, tokens_input INTEGER, "
        "tokens_output INTEGER, tokens_reasoning INTEGER, tokens_cache_read INTEGER, "
        "tokens_cache_write INTEGER, time_created INTEGER, time_updated INTEGER, "
        "time_archived INTEGER)")
    conn.execute(
        "CREATE TABLE job (id TEXT, session_id TEXT, child_session_id TEXT, kind TEXT, "
        "status TEXT, recovery TEXT, time_created INTEGER, time_updated INTEGER)")
    conn.executemany(
        "INSERT INTO session VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            ("", None, None, "/tmp/alpha", "build", "m", 0, 1, 1, 0, 0, 0, 1, 1, None),
            ("ses_legacy", None, None, "/tmp/alpha-wiki", "build", "free-model",
             0, 10, 2, 1, 0, 0, 1798000000000, 1798000100000, None),
            ("ses_child", "ses_legacy", None, None, "explore", "bad-json",
             None, 0, 0, 0, 0, 0, 1798000000000, 1798000200000, None),
            ("ses_fork", "ses_legacy", "ses_legacy", None, "build", None,
             0, 0, 0, 0, 0, 0, 1798000000000, 1798000300000, 1798000400000),
            ("ses_cycle_a", "ses_cycle_b", None, None, "build", None,
             0, 0, 0, 0, 0, 0, 1, 1, None),
            ("ses_cycle_b", "ses_cycle_a", None, None, "build", None,
             0, 0, 0, 0, 0, 0, 1, 1, None),
        ])
    conn.executemany(
        "INSERT INTO job VALUES (?,?,?,?,?,?,?,?)",
        [
            ("job_shell", "ses_legacy", None, "shell", "running", None, 1, 2),
            ("job_sub_bad_json", "ses_legacy", "ses_child", "subagent", "running",
             "{bad", 1, 2),
            ("job_sub_dict", "ses_legacy", None, "subagent", "running",
             json.dumps({"parentSessionID": "ses_legacy", "agent": "General"}), 1, 3),
            ("job_other", "ses_legacy", None, "other", "running", None, 1, 4),
        ])
    conn.commit()
    conn.close()
    legacy = analytics._collect_opencode(legacy_db, NOW, profiles)
    assert legacy["source_row"]["status"] == "PARTIAL"
    assert "fell back to session" in legacy["source_row"]["detail"]
    sessions = {s["session_id"]: s for s in legacy["sessions"]}
    assert "" not in sessions and "ses_legacy" in sessions
    assert sessions["ses_child"]["relation"] == "child"
    assert sessions["ses_fork"]["relation"] == "fork"
    # cycle is detected as UNKNOWN base with depth 2, which maps to grandchild
    assert sessions["ses_cycle_a"]["relation"] == "grandchild"
    assert sessions["ses_cycle_b"]["relation"] == "grandchild"
    assert legacy["meta"]["legacy_duplicates_dropped"] == 0
    jobs = {run["run_id"]: run for run in legacy["agent_runs"] if run["run_id"].startswith("opencode-job:")}
    assert "opencode-job:job_sub_dict" in jobs
    role = jobs["opencode-job:job_sub_dict"]["role"]
    assert role == "subagent"

    # session_v2 with legacy overlap + non-overlap, job recovery dict, non-running filtered
    v2_db = tmp_path / "v2.db"
    conn = sqlite3.connect(v2_db)
    conn.execute(
        "CREATE TABLE session_v2 (id TEXT, parent_id TEXT, fork_session_id TEXT, "
        "directory TEXT, agent TEXT, model TEXT, cost REAL, tokens_input INTEGER, "
        "tokens_output INTEGER, tokens_reasoning INTEGER, tokens_cache_read INTEGER, "
        "tokens_cache_write INTEGER, time_created INTEGER, time_updated INTEGER, "
        "time_archived INTEGER)")
    conn.execute(
        "CREATE TABLE session (id TEXT, parent_id TEXT, directory TEXT, agent TEXT, "
        "model TEXT, cost REAL, tokens_input INTEGER, tokens_output INTEGER, "
        "time_created INTEGER, time_updated INTEGER)")
    conn.execute(
        "CREATE TABLE job (id TEXT, session_id TEXT, child_session_id TEXT, kind TEXT, "
        "status TEXT, recovery TEXT, time_created INTEGER, time_updated INTEGER)")
    conn.executemany(
        "INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            ("ses_root", None, None, "/tmp/alpha-wiki", "build",
             json.dumps({"providerID": "p", "id": "m", "variant": "max"}),
             1.5, 100, 20, 5, 0, 0, 1798000000000, 1798000100000, None),
            ("ses_child", "ses_root", None, None, "explore", None,
             0, 0, 0, 0, 0, 0, 1798000000000, 1798000200000, None),
        ])
    conn.executemany(
        "INSERT INTO session VALUES (?,?,?,?,?,?,?,?,?,?)",
        [
            ("ses_root", None, "/tmp/alpha", "build", "m", 1, 1, 1, 1, 1),
            ("", None, "/tmp/alpha", "build", "m", 0, 0, 0, 1, 1),
            ("ses_legacy_only", None, "/tmp/alpha-wiki", "build", "m", 0, 5, 1, 1, 1),
        ])
    conn.executemany(
        "INSERT INTO job VALUES (?,?,?,?,?,?,?,?)",
        [
            ("job_dict", "ses_root", None, "subagent", "running",
             json.dumps({"parentSessionID": "ses_root", "agent": "Reviewer"}), 1, 2),
            ("job_done", "ses_root", None, "subagent", "completed", None, 1, 3),
        ])
    conn.commit()
    conn.close()
    v2 = analytics._collect_opencode(v2_db, NOW, profiles)
    assert v2["source_row"]["status"] == "OK"
    assert v2["meta"]["legacy_duplicates_dropped"] == 1
    assert v2["meta"]["legacy_nonoverlap_used"] == 1
    assert "non-overlapping legacy rows included" in v2["source_row"]["detail"]
    assert any(s["session_id"] == "ses_legacy_only" for s in v2["sessions"])
    assert any(run["run_id"] == "opencode-job:job_dict" for run in v2["agent_runs"])


def test_analytics_rollout_parser_and_codex_collector_edges(tmp_path, monkeypatch):
    # _codex_source_kind branches
    assert analytics._codex_source_kind(None) is None
    assert analytics._codex_source_kind("  ") is None
    assert analytics._codex_source_kind('{"kind":"subagent"}') == "subagent"
    assert analytics._codex_source_kind('{"kind":"cli"}') == "structured"
    assert analytics._codex_source_kind("SubAgent") == "subagent"
    assert analytics._codex_source_kind("cli") == "cli"

    # _parse_rollout malformed and metadata branches
    tid = "44444444-4444-4444-4444-444444444444"
    rollout = tmp_path / f"rollout-2026-12-23-{tid}.jsonl"
    rollout.write_text("\n".join([
        "",
        "not json but no marker",
        '{"type":"other","payload":{"x":1}}',
        "{bad-json-token_usage_record",
        "[]",
        json.dumps({"type": "session_meta", "payload": {
            "id": tid, "cwd": "/tmp/alpha-wiki", "model_provider": "openai",
            "source": "cli", "originator": "x", "cli_version": "1", "ignored": 5}}),
        json.dumps({"type": "turn_context", "payload": {"model": "m1", "effort": "high"}}),
        json.dumps({"type": "turn_context", "payload": {"model": "m1", "effort": "high"}}),
        json.dumps({"type": "turn_context", "payload": {"payload": "no model"}}),
        json.dumps({"type": "token_usage_record", "payload": {
            "response_id": "r1", "usage": {
                "input_tokens": 100, "cached_input_tokens": 40,
                "cache_write_input_tokens": 5, "output_tokens": 10,
                "reasoning_output_tokens": 2}}}),
        json.dumps({"type": "token_usage_record", "payload": {
            "response_id": "r1", "usage": {"input_tokens": 999}}}),
        json.dumps({"type": "token_usage_record", "payload": {
            "turn_id": "turn2", "turn_token_usage": {
                "input_tokens": 50, "cached_input_tokens": 0,
                "output_tokens": 5, "reasoning_output_tokens": 1}}}),
        json.dumps({"type": "token_usage_record", "payload": {"usage": {}}}),
        json.dumps({"type": "token_usage_record", "payload": {"usage": "bad"}}),
    ]) + "\n", encoding="utf-8")
    parsed = analytics._parse_rollout(rollout, None)
    assert parsed["thread_id"] == tid
    assert parsed["meta"]["cwd"] == "/tmp/alpha-wiki"
    assert parsed["turn_models"] == [["m1", "high"]]
    assert parsed["usage"]["events"] == 2
    assert parsed["usage"]["input_tokens"] == 60 + 50
    assert parsed["usage"]["cache_read_tokens"] == 40
    assert parsed["usage"]["cache_write_tokens"] == 5
    assert parsed["usage"]["output_tokens"] == 15
    assert parsed["usage"]["reasoning_tokens"] == 3

    # filename without thread id derives id from session_meta
    no_id = tmp_path / "rollout-anon.jsonl"
    no_id.write_text(json.dumps({"type": "session_meta", "payload": {
        "session_id": "from-meta", "cwd": "/tmp/x"}}) + "\n"
        + json.dumps({"type": "token_usage_record", "payload": {"usage": {
            "input_tokens": 5}}}) + "\n", encoding="utf-8")
    parsed_no_id = analytics._parse_rollout(no_id, None)
    assert parsed_no_id["thread_id"] == "from-meta"
    assert parsed_no_id["usage"]["events"] == 1

    # zstd unavailable and other RuntimeError and OSError
    zst = tmp_path / "rollout-x.jsonl.zst"
    zst.write_bytes(b"x")
    unavailable = analytics._parse_rollout(zst, None)
    assert unavailable["zstd_unavailable"] is True
    assert unavailable["error"] == "zstd_unavailable"

    monkeypatch.setattr(analytics, "_iter_rollout_lines",
                        lambda path, zbin: (_ for _ in ()).throw(RuntimeError("boom")))
    assert "boom" in analytics._parse_rollout(zst, "zstd")["error"]
    monkeypatch.setattr(analytics, "_iter_rollout_lines",
                        lambda path, zbin: (_ for _ in ()).throw(OSError("io")))
    assert "OSError" in analytics._parse_rollout(zst, "zstd")["error"]

    # _collect_codex missing db and sqlite errors
    profiles = {}
    missing = analytics._collect_codex(tmp_path / "missing.sqlite", tmp_path / "sessions", NOW, profiles)
    assert missing["source_rows"][0]["status"] == "MISSING"
    fake_db = tmp_path / "state.sqlite"
    fake_db.write_bytes(b"x")
    monkeypatch.setattr(analytics.sqlite3, "connect",
                        lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
    open_error = analytics._collect_codex(fake_db, tmp_path / "sessions", NOW, profiles)
    assert open_error["source_rows"][0]["status"] == "ERROR"
    assert "read-only open failed" in open_error["source_rows"][0]["detail"]
    monkeypatch.undo()

    class _BrokenConn:
        row_factory = None

        def execute(self, *a, **k):
            raise sqlite3.OperationalError("query failed")

        def close(self):
            raise sqlite3.Error("close failed")

    monkeypatch.setattr(analytics.sqlite3, "connect", lambda *a, **k: _BrokenConn())
    query_error = analytics._collect_codex(fake_db, tmp_path / "sessions", NOW, profiles)
    assert query_error["source_rows"][0]["status"] == "ERROR"
    assert "read-only query failed" in query_error["source_rows"][0]["detail"]
    monkeypatch.undo()

    # DB without threads table
    no_threads = tmp_path / "no_threads.sqlite"
    conn = sqlite3.connect(no_threads)
    conn.execute("CREATE TABLE other (id TEXT)")
    conn.commit()
    conn.close()
    no_thread_state = analytics._collect_codex(no_threads, tmp_path / "sessions", NOW, profiles)
    assert no_thread_state["source_rows"][0]["status"] == "ERROR"
    assert "threads table not found" in no_thread_state["source_rows"][0]["detail"]

    # Comprehensive codex DB with rollouts edge cases
    db = tmp_path / "codex.sqlite"
    sessions_dir = tmp_path / "sessions"
    sessions_dir.mkdir()
    t1 = "11111111-1111-1111-1111-111111111111"
    t2 = "22222222-2222-2222-2222-222222222222"
    t3 = "33333333-3333-3333-3333-333333333333"
    t4 = "55555555-5555-5555-5555-555555555555"
    t5 = "66666666-6666-6666-6666-666666666666"
    # t1 has malformed rollout (no usage events) -> error? parse with no events reason
    (sessions_dir / f"rollout-a-{t1}.jsonl").write_text(
        json.dumps({"type": "turn_context", "payload": {"model": "turn-model", "effort": "low"}}) + "\n",
        encoding="utf-8")
    # t2 has valid usage -> measured
    (sessions_dir / f"rollout-b-{t2}.jsonl").write_text(
        json.dumps({"type": "token_usage_record", "payload": {"response_id": "r",
                    "usage": {"input_tokens": 10, "output_tokens": 2}}}) + "\n",
        encoding="utf-8")
    # t3 has a zst file (will be unavailable)
    (sessions_dir / f"rollout-c-{t3}.jsonl.zst").write_bytes(b"x")
    # file without uuid ignored
    (sessions_dir / "rollout-misc.jsonl").write_text("", encoding="utf-8")
    # t4 rollout with error marker
    rollout_t4 = sessions_dir / f"rollout-d-{t4}.jsonl"
    rollout_t4.write_bytes(b"")
    rollout_t4.chmod(0)
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE threads (id TEXT, rollout_path TEXT, created_at INTEGER, "
        "updated_at INTEGER, source TEXT, model_provider TEXT, cwd TEXT, tokens_used INTEGER, "
        "archived INTEGER, git_sha TEXT, model TEXT, reasoning_effort TEXT, agent_nickname TEXT)")
    conn.execute(
        "CREATE TABLE thread_spawn_edges (parent_thread_id TEXT, child_thread_id TEXT, status TEXT)")
    rows = [
        ("", None, 1798000000, 1798000000, "cli", "openai", "/tmp/x", 0, 0, None, None, None, None),
        (t1, str(sessions_dir / f"rollout-a-{t1}.jsonl"), 1798000000, 1798000100, "cli",
         "openai", "/tmp/alpha-wiki", 123, 0, SHA, None, None, "nick"),
        (t2, str(sessions_dir / f"rollout-b-{t2}.jsonl"), 1798000000, 1798000200,
         '{"kind":"subagent"}', "openai", "/tmp/x", 0, 1, None, None, None, None),
        (t3, str(sessions_dir / f"rollout-c-{t3}.jsonl"), 1798000000, 1798000300, "cli",
         "openai", "/tmp/x", 0, 0, None, None, None, None),
        (t4, str(rollout_t4), 1798000000, 1798000350, "cli", "openai", "/tmp/x",
         0, 0, None, None, None, None),
        (t5, str(sessions_dir / "missing.jsonl"), 1798000000, 1798000400, "cli",
         "openai", "/tmp/x", 0, 0, None, None, None, None),
        ("t6", str(sessions_dir / "missing.jsonl"), 1798000000, 1798000500, "cli",
         "openai", "/tmp/x", 0, 0, None, None, None, None),
        ("t7", str(sessions_dir / "missing.jsonl"), 1798000000, 1798000600, "cli",
         "openai", "/tmp/x", 0, 0, None, None, None, None),
    ]
    conn.executemany("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.executemany("INSERT INTO thread_spawn_edges VALUES (?,?,?)", [
        ("t6", "t6", None),
        ("t6", t5, "open"),
        ("t7", t5, "closed"),
    ])
    conn.commit()
    conn.close()
    monkeypatch.setattr(analytics, "_zstd_binary", lambda: None)
    try:
        codex = analytics._collect_codex(db, sessions_dir, NOW, profiles)
    finally:
        rollout_t4.chmod(0o600)
        monkeypatch.undo()
    assert codex["available"] is True
    assert codex["meta"]["threads"] == 8
    assert codex["meta"]["zstd_unavailable_count"] == 1
    statuses = {row["source_id"]: row for row in codex["source_rows"]}
    assert statuses["codex_session_files"]["status"] == "PARTIAL"
    assert "zstd unavailable" in statuses["codex_session_files"]["detail"]
    sessions = {s["session_id"]: s for s in codex["sessions"]}
    assert sessions[t1]["relation"] == "root"
    assert sessions[t1]["model_profile_id"] and "turn-model" in sessions[t1]["model_profile_id"]
    assert "no token_usage_record events found" in sessions[t1]["usage"]["notes"][0]
    assert sessions[t2]["relation"] == "root"
    assert sessions[t2]["role"] == "subagent"
    assert sessions[t3]["usage"]["notes"][0].startswith("zstd unavailable")
    assert sessions[t5]["relation"] == "grandchild"
    assert sessions["t6"]["relation"] == "UNKNOWN"
    assert sessions["t7"]["relation"] == "root"

    # sessions dir missing -> MISSING row; no rollout files -> MISSING row
    no_sessions = analytics._collect_codex(db, tmp_path / "no-sessions", NOW, profiles)
    row = next(r for r in no_sessions["source_rows"] if r["source_id"] == "codex_session_files")
    assert row["status"] == "MISSING"
    empty_sessions = tmp_path / "empty-sessions"
    empty_sessions.mkdir()
    no_files = analytics._collect_codex(db, empty_sessions, NOW, profiles)
    row = next(r for r in no_files["source_rows"] if r["source_id"] == "codex_session_files")
    assert row["status"] == "MISSING"

    # sessions dir rglob OSError -> no files; parse error -> ERROR row
    monkeypatch.setattr(Path, "rglob", lambda self, pattern, *args, **kwargs: (_ for _ in ()).throw(OSError("denied")))
    rglob_fail = analytics._collect_codex(db, sessions_dir, NOW, profiles)
    row = next(r for r in rglob_fail["source_rows"] if r["source_id"] == "codex_session_files")
    assert row["status"] == "MISSING"
    monkeypatch.undo()
    monkeypatch.setattr(analytics, "_parse_rollout",
                        lambda path, zbin: (_ for _ in ()).throw(ValueError("parse exploded")))
    parse_fail = analytics._collect_codex(db, sessions_dir, NOW, profiles)
    row = next(r for r in parse_fail["source_rows"] if r["source_id"] == "codex_session_files")
    assert row["status"] == "MISSING" or row["status"] == "ERROR"


# ---------------------------------------------------------------------------
# filters / lineage / snapshot / rendering / CLI
# ---------------------------------------------------------------------------


def test_analytics_apply_filters_branches():
    state = {
        "projects": [{"project_id": "X2B"}, {"project_id": "4Prime"}],
        "tasks": [
            {"task_id": "T1", "project_id": "X2B",
             "task_class": {"primary": "DevOps", "secondary": ["Backend"]},
             "created_at": "2026-12-23T00:00:00Z", "updated_at": "2026-12-23T01:00:00Z"},
            {"task_id": "T2", "project_id": "X2B",
             "task_class": {"primary": "Frontend", "secondary": []},
             "created_at": "2026-12-23T00:00:00Z", "updated_at": "2026-12-23T01:00:00Z"},
            {"task_id": "T3", "project_id": "4Prime",
             "task_class": None, "created_at": None, "updated_at": None},
        ],
        "sessions": [
            {"session_id": "S1", "project_id": "X2B", "model_profile_id": "p/m",
             "role": "executor", "task_id": "T1", "started_at": "2026-12-23T00:00:00Z"},
            {"session_id": "S2", "project_id": None, "model_profile_id": None,
             "role": "unknown", "task_id": None, "started_at": "2026-12-23T00:00:00Z"},
            {"session_id": "S3", "project_id": "4Prime", "model_profile_id": "p/m",
             "role": "executor", "task_id": "T3", "started_at": "2026-12-23T00:00:00Z"},
        ],
        "agent_runs": [
            {"run_id": "R1", "project_id": "X2B", "agent_key": "a:p/m",
             "role": "executor", "task_id": "T1", "started_at": "2026-12-23T00:00:00Z"},
            {"run_id": "R2", "project_id": None, "agent_key": "a:other",
             "role": "reviewer", "task_id": None, "started_at": "2026-12-23T00:00:00Z"},
        ],
        "commits": [
            {"commit_id": "C1", "project_ids": ["X2B"], "task_ids": ["T1"],
             "committed_at": "2026-12-23T00:00:00Z"},
            {"commit_id": "C2", "project_ids": [], "task_ids": [],
             "committed_at": "2026-12-23T00:00:00Z"},
        ],
        "merge_requests": [
            {"project_id": "X2B", "iid": 1, "task_ids": ["T1"],
             "created_at": "2026-12-23T00:00:00Z"},
            {"project_id": "4Prime", "iid": 2, "task_ids": ["T3"],
             "created_at": "2026-12-23T00:00:00Z"},
        ],
        "pipelines": [
            {"project_id": "X2B", "pipeline_id": "1", "task_ids": [],
             "mr_iid": 1, "created_at": "2026-12-23T00:00:00Z"},
            {"project_id": "4Prime", "pipeline_id": "2", "task_ids": [],
             "created_at": "2026-12-23T00:00:00Z"},
        ],
        "benchmarks": [
            {"dataset_id": "d", "arm": "a", "project_id": "X2B",
             "model_profile_id": "p/m", "task_class": "DevOps"},
            {"dataset_id": "d", "arm": "b", "project_id": "4Prime",
             "model_profile_id": None, "task_class": "Frontend"},
        ],
        "benchmark": {"recorded_at_map": {("d", "a"): "2026-12-23T05:00:00Z",
                                          ("d", "b"): "2026-12-20T05:00:00Z"}},
        "acceptance_evidence": [
            {"evidence_id": "E1", "project_id": "X2B", "task_id": "T1",
             "recorded_at": "2026-12-23T05:00:00Z", "model_profile_ids": ["p/m"]},
            {"evidence_id": "E2", "project_id": "4Prime", "task_id": "T3",
             "recorded_at": "2026-12-20T05:00:00Z", "model_profile_ids": []},
        ],
        "models": [
            {"profile_id": "p/m", "project_id": "X2B"},
            {"profile_id": "unused", "project_id": "X2B"},
        ],
    }
    entities, filters, benchmarks = analytics._apply_filters(
        state, project="all", period=None, model_filter=None,
        role_filter=None, task_class_filter=None)
    assert {s["session_id"] for s in entities["sessions"]} == {"S1", "S2", "S3"}
    assert {r["run_id"] for r in entities["agent_runs"]} == {"R1", "R2"}
    assert {c["commit_id"] for c in entities["commits"]} == {"C1", "C2"}
    assert filters == {"projects": list(analytics.PROJECTS), "period": {
        "from_utc": None, "to_utc": None}}

    entities2, filters2, benchmarks2 = analytics._apply_filters(
        state, project="X2B", period="2026-12-23T00:00:00Z..2026-12-23T23:59:59Z",
        model_filter=["p/"], role_filter=["executor"], task_class_filter=["DevOps"])
    assert [t["task_id"] for t in entities2["tasks"]] == ["T1"]
    assert [s["session_id"] for s in entities2["sessions"]] == ["S1"]
    assert [r["run_id"] for r in entities2["agent_runs"]] == ["R1"]
    assert [c["commit_id"] for c in entities2["commits"]] == ["C1"]
    assert [m["iid"] for m in entities2["merge_requests"]] == [1]
    assert [p["pipeline_id"] for p in entities2["pipelines"]] == ["1"]
    assert [b["arm"] for b in benchmarks2] == ["a"]
    assert [e["evidence_id"] for e in entities2["acceptance_evidence"]] == ["E1"]
    assert [m["profile_id"] for m in entities2["models"]] == ["p/m"]
    assert filters2["models"] == ["p/"]
    assert filters2["agent_roles"] == ["executor"]
    assert filters2["task_classes"] == ["DevOps"]

    # mismatched model filter drops sessions, runs, models and benchmarks
    entities3, _, benchmarks3 = analytics._apply_filters(
        state, project="all", period=None, model_filter=["nomatch"],
        role_filter=["reviewer"], task_class_filter=None)
    assert entities3["sessions"] == []
    assert entities3["agent_runs"] == []
    assert entities3["models"] == []
    assert benchmarks3 == []
    # non-executor role keeps only the reviewer run and drops benchmarks
    entities_role, _, benchmarks_role = analytics._apply_filters(
        state, project="all", period=None, model_filter=None,
        role_filter=["reviewer"], task_class_filter=None)
    assert entities_role["sessions"] == []
    assert entities_role["agent_runs"] == [state["agent_runs"][1]]
    assert benchmarks_role == []
    # unlinked session/run/commit dropped for specific project
    entities4, _, _ = analytics._apply_filters(
        state, project="4Prime", period=None, model_filter=None,
        role_filter=None, task_class_filter=None)
    assert {s["session_id"] for s in entities4["sessions"]} == {"S3"}
    assert entities4["agent_runs"] == []
    assert entities4["commits"] == []


def test_analytics_build_lineage_variants():
    entities = {
        "projects": [{"project_id": "X2B", "provenance": {"id": "p"}}],
        "tasks": [{
            "task_id": "T1", "project_id": "X2B", "provenance": {"id": "t1"},
            "links": {
                "session_ids": ["missing-session"],
                "commit_shas": ["missing-sha"],
                "merge_request_iids": ["bad", "1"],
                "quality_receipts": ["receipt.json"],
                "agent_run_ids": ["R1"],
                "pipeline_ids": ["P1"],
            },
        }, {
            "task_id": "T2", "project_id": "X2B", "provenance": {"id": "t2"},
            "links": {"session_ids": [], "merge_request_iids": [], "agent_run_ids": []},
        }],
        "agent_runs": [
            {"run_id": "R1", "source": "opencode", "task_id": "T1",
             "root_session_id": "S1", "provenance": {"id": "r1"}},
            {"run_id": "opencode-job:job1", "source": "opencode", "task_id": None,
             "root_session_id": None, "provenance": {"id": "r2"}},
            {"run_id": "R3", "source": "opencode", "task_id": None,
             "root_session_id": "missing", "parent_run_id": "R1",
             "provenance": {"id": "r3"}},
            {"run_id": "R4", "source": "codex", "task_id": None,
             "root_session_id": None, "provenance": {"id": "r4"}},
        ],
        "sessions": [
            {"session_id": "S1", "project_id": "X2B", "task_id": "T1",
             "model_profile_id": "M1", "parent_session_id": None,
             "relation": "root", "provenance": {"id": "s1"}},
            {"session_id": "S2", "project_id": "X2B", "task_id": None,
             "model_profile_id": None, "parent_session_id": "S1",
             "relation": "fork", "provenance": {"id": "s2"}},
        ],
        "models": [{"profile_id": "M1"}],
        "commits": [{
            "commit_id": "C1", "sha": SHA, "project_ids": ["X2B"],
            "provenance": {"id": "c1"}}],
        "merge_requests": [{
            "project_id": "X2B", "iid": 1, "head_sha": SHA,
            "pipeline_id": "P1", "provenance": {"confidence": "INFERRED", "id": "m1"}}],
        "pipelines": [{
            "project_id": "X2B", "pipeline_id": "P1", "sha": SHA,
            "mr_iid": None, "provenance": {"id": "pl1"}}],
        "acceptance_evidence": [{
            "evidence_id": "E1", "task_id": "T1", "candidate_sha": SHA,
            "session_ids": ["S1"], "model_profile_ids": ["M1", "missing"],
            "provenance": {"id": "e1"}}],
    }
    edges = analytics._build_lineage(entities)
    relations = {(e["from_type"], e["relation"], e["to_id"], e["link_status"])
                 for e in edges}
    assert ("task", "task_session", "UNKNOWN", "UNKNOWN") in relations
    assert ("task", "task_candidate_commit", "UNKNOWN", "UNKNOWN") in relations
    assert ("task", "task_merge_request", "X2B:!1", "INFERRED") in relations
    assert ("agent_run", "parent_session", "UNKNOWN", "UNKNOWN") in relations
    assert ("agent_run", "uses_session", "UNKNOWN", "UNKNOWN") in relations
    assert ("session", "forked_from", "S2", "EXPLICIT") in relations
    assert ("commit", "merge_request_head", "X2B:!1", "EXPLICIT") in relations
    assert ("commit", "pipeline_sha", "X2B:P1", "EXPLICIT") in relations
    assert ("merge_request", "mr_pipeline", "X2B:P1", "EXPLICIT") in relations
    assert edges == sorted(edges, key=lambda e: (
        e["from_type"], e["from_id"], e["to_type"], e["to_id"], e["relation"], e["link_status"]))

    # MR without matching pipeline yields UNKNOWN mr_pipeline edge
    entities["pipelines"] = []
    entities["tasks"] = []
    entities["agent_runs"] = []
    entities["sessions"] = []
    entities["acceptance_evidence"] = []
    edges_empty = analytics._build_lineage(entities)
    assert any(e["relation"] == "mr_pipeline" and e["to_id"] == "UNKNOWN"
               for e in edges_empty)


def test_analytics_build_snapshot_variants_and_errors(tmp_path, monkeypatch):
    fx = _make_fixture(tmp_path / "fixture")
    with pytest.raises(ValueError, match="unknown project"):
        analytics.build_snapshot(project="bad", repo_root=fx["repo"],
                                 workspace=fx["workspace"], now=NOW)
    with pytest.raises(ValueError, match="unknown agent role"):
        analytics.build_snapshot(role_filter=["bad"], repo_root=fx["repo"],
                                 workspace=fx["workspace"], now=NOW)
    with pytest.raises(ValueError, match="unknown task class"):
        analytics.build_snapshot(task_class_filter=["bad"], repo_root=fx["repo"],
                                 workspace=fx["workspace"], now=NOW)

    disabled = analytics.build_snapshot(
        repo_root=fx["repo"], workspace=fx["workspace"],
        opencode_db=fx["opencode_db"], codex_db=fx["codex_db"],
        codex_sessions=fx["codex_sessions"], benchmark_root=fx["bench"],
        now=NOW, include_rollouts=False)
    codex_rows = {row["source_id"]: row for row in disabled["source_status"]
                  if row["source_id"].startswith("codex")}
    assert codex_rows["codex_local_state"]["status"] == "NOT_RUN"
    assert codex_rows["codex_session_files"]["status"] == "NOT_RUN"

    # workspace auto-resolution: EVIDENCE_INDEX temp_root + invalid JSON fallback
    repo = tmp_path / "auto-repo"
    ops = repo / "docs" / "operations"
    ops.mkdir(parents=True)
    temp_root = tmp_path / "temp"
    (temp_root / analytics.DEFAULT_WORKSPACE_NAME).mkdir(parents=True)
    _write_json(ops / "EVIDENCE_INDEX.json", {
        "temp_root": str(temp_root), "entries": []})
    seen_workspaces = []
    original_xplan = analytics._collect_xplan

    def spy_xplan(workspace, repo_root, observed, xplan_snapshot):
        seen_workspaces.append(workspace)
        return original_xplan(workspace, repo_root, observed, xplan_snapshot)

    monkeypatch.setattr(analytics, "_collect_xplan", spy_xplan)
    analytics.build_snapshot(
        repo_root=repo, opencode_db=tmp_path / "none.db",
        codex_db=tmp_path / "none.sqlite", codex_sessions=tmp_path / "none",
        benchmark_root=tmp_path / "none-bench", now=NOW)
    assert seen_workspaces[-1] == temp_root / analytics.DEFAULT_WORKSPACE_NAME
    _write(ops / "EVIDENCE_INDEX.json", "{bad")
    analytics.build_snapshot(
        repo_root=repo, opencode_db=tmp_path / "none.db",
        codex_db=tmp_path / "none.sqlite", codex_sessions=tmp_path / "none",
        benchmark_root=tmp_path / "none-bench", now=NOW)
    assert seen_workspaces[-1] in (
        Path("/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode")
        / analytics.DEFAULT_WORKSPACE_NAME,
        repo.parent / analytics.DEFAULT_WORKSPACE_NAME,
    )

    # default benchmark dir detection + itsplan live override + quality ALL project
    bench_default = tmp_path / "bench-default"
    ws = tmp_path / "post-v46-acceptance-20261223"
    ws.mkdir()
    default_bench = ws.parent / analytics.DEFAULT_BENCHMARK_NAME
    default_bench.mkdir()
    _write_json(default_bench / "BENCH-06" / "comparison.json", {
        "schema": analytics.BENCH_SCHEMA, "benchmark_id": "BENCH-06",
        "task": {"issue": "X2B-69", "baseline_sha": SHA},
        "arms": [{"arm": "arm-a", "session_id": "ses_a", "oracle": {},
                  "blind_review": {"verdict": "ACCEPT", "rank": 1}}]})
    (default_bench / "BENCH-06" / "comparison.json").exists()

    live_itsplan = {
        "source_rows": [], "projects": [], "has_4prime_project": False,
        "live_used": True,
        "issue": {"id": 69, "identifier": "X2B-69", "updatedAt": "2026-12-24T00:00:00Z",
                  "createdAt": "2026-12-20T00:00:00Z", "completedAt": None,
                  "columnId": 7},
    }
    monkeypatch.setattr(analytics, "_collect_itsplan_live", lambda observed: live_itsplan)
    quality_dir = tmp_path / "quality"
    _write_json(quality_dir / "r.json", _valid_quality_receipt(
        project="all", task_id="X2B-100", verdict="ACCEPT",
        quality_verdict="PASS", resource_verdict="PASS"))
    customized = analytics.build_snapshot(
        project="all", repo_root=fx["repo"], workspace=fx["workspace"],
        opencode_db=fx["opencode_db"], codex_db=fx["codex_db"],
        codex_sessions=fx["codex_sessions"], benchmark_root=fx["bench"],
        quality_roots=[quality_dir], itsplan_live=True, now=NOW)
    task69 = next(task for task in customized["entities"]["tasks"]
                  if task["task_id"] == "X2B-69")
    assert task69["source"] == "itsplan_live"
    assert task69["state"] == "READY"
    assert task69["external_id"] == "69"
    # receipt project "all" maps to UNKNOWN, which is filtered out of project=all entities,
    # so the quality summary resets to NOT_RUN for this receipt
    acceptance = [ev for ev in customized["entities"]["acceptance_evidence"]
                  if ev["kind"] == "quality_receipt"]
    assert acceptance == []
    assert customized["quality"]["receipt_count"] == 0
    assert customized["quality"]["verdicts"]["quality_verdict"] == "NOT_RUN"
    quality_dir_x2b = tmp_path / "quality-x2b"
    _write_json(quality_dir_x2b / "r.json", _valid_quality_receipt(
        project="X2B", task_id="X2B-69", verdict="ACCEPT",
        quality_verdict="PASS", resource_verdict="PASS"))
    customized_x2b = analytics.build_snapshot(
        project="X2B", repo_root=fx["repo"], workspace=fx["workspace"],
        opencode_db=fx["opencode_db"], codex_db=fx["codex_db"],
        codex_sessions=fx["codex_sessions"], benchmark_root=fx["bench"],
        quality_roots=[quality_dir_x2b], itsplan_live=True, now=NOW)
    acceptance_x2b = [ev for ev in customized_x2b["entities"]["acceptance_evidence"]
                      if ev["kind"] == "quality_receipt"]
    assert customized_x2b["quality"]["receipt_count"] == 1
    assert acceptance_x2b and acceptance_x2b[0]["project_id"] == "X2B"
    assert acceptance_x2b[0]["evidence_id"].startswith("quality:X2B-69:")

    # project filter that excludes all quality receipts resets summary to empty
    filtered = analytics.build_snapshot(
        project="X2B", repo_root=tmp_path / "no-repo", workspace=tmp_path / "no-ws",
        opencode_db=tmp_path / "none.db", codex_db=tmp_path / "none.sqlite",
        codex_sessions=tmp_path / "none", benchmark_root=tmp_path / "none-bench",
        quality_roots=[quality_dir], now=NOW)
    assert filtered["quality"]["receipt_count"] == 0
    assert filtered["quality"]["verdicts"]["quality_verdict"] == "NOT_RUN"


def test_analytics_render_human_and_cli_main(tmp_path, capsys, monkeypatch):
    fixture = write_fixture_snapshot = _make_fixture(tmp_path / "fixture")
    snapshot = _build_fixture_snapshot(fixture, project="all")
    human = analytics._render_human(snapshot)
    assert "AlphaDev Analytics snapshot" in human
    assert "Benchmarks:" in human and "x2b-69-bench-06" in human
    assert "Sources:" in human and "Overview" in human

    empty = {
        "snapshot_id": "id", "schema": analytics.SCHEMA,
        "generated_at_utc": NOW,
        "filters": {"projects": ["X2B"], "period": {"from_utc": "x", "to_utc": None}},
        "entities": {}, "lineage": [], "benchmarks": [],
        "source_status": [], "metrics": {"overview": {}},
        "quality": {"receipt_count": 0, "verdicts": {
            "quality_verdict": "NOT_RUN", "resource_verdict": "UNKNOWN",
            "overall_verdict": "NOT_RUN"}},
    }
    empty_text = analytics._render_human(empty)
    assert "Period: x .. ..." in empty_text
    assert "NOT_RUN/UNKNOWN (no benchmark dataset)" in empty_text

    parser = analytics._build_parser()
    args = parser.parse_args(["--project", "X2B", "--json", "--model", "a",
                              "--role", "executor", "--task-class", "DevOps",
                              "--gitlab-live", "--itsplan-live",
                              "--no-codex-rollouts"])
    assert args.project == "X2B" and args.as_json is True
    assert args.model == ["a"] and args.role == ["executor"]

    # invalid argparse choice exits with status 2
    with pytest.raises(SystemExit) as excinfo:
        analytics.main(["--project", "bad", "--now", NOW])
    assert excinfo.value.code == 2
    capsys.readouterr()
    # runtime validation error from build_snapshot is sanitized and returns 2
    assert analytics.main(["--now", "bad"]) == 2
    assert "error:" in capsys.readouterr().err

    # main success paths: json to stdout, human to stdout, output file + human
    base = [
        "--project", "X2B", "--now", NOW,
        "--repo-root", str(fixture["repo"]),
        "--workspace", str(fixture["workspace"]),
        "--opencode-db", str(fixture["opencode_db"]),
        "--codex-db", str(fixture["codex_db"]),
        "--codex-sessions", str(fixture["codex_sessions"]),
        "--benchmark-root", str(fixture["bench"]),
    ]
    assert analytics.main(base + ["--json"]) == 0
    assert json.loads(capsys.readouterr().out)["filters"]["projects"] == ["X2B"]
    assert analytics.main(base) == 0
    assert "AlphaDev Analytics snapshot" in capsys.readouterr().out

    out = tmp_path / "nested" / "snapshot.json"
    assert analytics.main(base + ["--output", str(out)]) == 0
    captured = capsys.readouterr().out
    assert "Snapshot written:" in captured
    assert json.loads(out.read_text())["filters"]["projects"] == ["X2B"]
    assert analytics.main(base + ["--output", str(out), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["filters"]["projects"] == ["X2B"]

    # main catches ValueError from build_snapshot sanitized
    def explode(**kwargs):
        raise ValueError("bad token=SECRET")

    monkeypatch.setattr(analytics, "build_snapshot", explode)
    assert analytics.main(["--now", NOW]) == 2
    err = capsys.readouterr().err
    assert "SECRET" not in err and "[REDACTED]" in err
