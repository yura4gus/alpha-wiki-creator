"""AD-03B coverage tests for previously excluded defensive script branches.

These tests exercise the specific error-handling and dual-import paths in the
five AD-03B script modules without suppressing or excluding production code.
"""

from __future__ import annotations

import builtins
import importlib.util
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import alphadev_analytics as analytics
from scripts import alphadev_console as console
from scripts import operator_dashboard as dashboard

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "scripts"


def _load_in_direct_script_mode(monkeypatch, script_name: str, module_name: str):
    """Execute a script module while simulating top-level ``scripts`` absence."""
    script_path = SCRIPTS_DIR / script_name
    saved_scip_lookup = sys.modules.pop("scip_lookup", None)
    monkeypatch.syspath_prepend(str(SCRIPTS_DIR))
    real_import = builtins.__import__

    def blocked_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "scripts" and fromlist and "scip_lookup" in fromlist:
            raise ImportError("simulated direct-script execution")
        return real_import(name, globals, locals, fromlist, level)

    spec = importlib.util.spec_from_file_location(module_name, script_path)
    module = importlib.util.module_from_spec(spec)
    try:
        with monkeypatch.context() as patch_ctx:
            patch_ctx.setattr(builtins, "__import__", blocked_import)
            spec.loader.exec_module(module)
    finally:
        sys.modules.pop("scip_lookup", None)
        if saved_scip_lookup is not None:
            sys.modules["scip_lookup"] = saved_scip_lookup
    return module


def test_codex_rollout_parse_exception_is_reported_and_sanitized(tmp_path, monkeypatch):
    db_path = tmp_path / "state.sqlite"
    sessions_dir = tmp_path / "sessions"
    thread_id = "11111111-1111-1111-1111-111111111111"
    rollout = (
        sessions_dir / "2026" / "12" / "30"
        / f"rollout-2026-12-30T00-00-00-{thread_id}.jsonl"
    )
    rollout.parent.mkdir(parents=True, exist_ok=True)
    rollout.write_text('{"type": "session_meta"}\n', encoding="utf-8")

    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT, "
            "created_at INTEGER, updated_at INTEGER, source TEXT, "
            "model_provider TEXT, cwd TEXT, tokens_used INTEGER, archived INTEGER, "
            "git_sha TEXT, git_branch TEXT, model TEXT, reasoning_effort TEXT, "
            "agent_nickname TEXT)"
        )
        conn.execute(
            "INSERT INTO threads (id, rollout_path) VALUES (?, ?)",
            (thread_id, str(rollout)),
        )
        conn.commit()
    finally:
        conn.close()

    def explode(_path, _zstd_bin):
        raise ValueError("rollout parse failed token=SECRET_ROLLOUT")

    monkeypatch.setattr(analytics, "_parse_rollout", explode)
    viewed_at = "2026-12-30T12:00:00Z"
    result = analytics._collect_codex(db_path, sessions_dir, viewed_at, {})

    assert result["available"] is True
    rows = {row["source_id"]: row for row in result["source_rows"]}
    assert rows["codex_local_state"]["status"] == "OK"
    session_row = rows["codex_session_files"]
    assert session_row["status"] == "ERROR"
    assert "parse error: ValueError: rollout parse failed token=[REDACTED]" in session_row["detail"]
    assert "SECRET_ROLLOUT" not in session_row["detail"]
    assert result["meta"]["rollout_files"] == 1
    assert result["meta"]["rollout_parsed_threads"] == 0
    assert result["meta"]["parse_errors"] == 0
    assert result["meta"]["measured_threads"] == 0


def test_operator_dashboard_collect_tasks_records_parser_exceptions(tmp_path, monkeypatch):
    repo_root = tmp_path / "repo"
    workspace = tmp_path / "workspace"
    ops_dir = repo_root / "docs" / "operations"
    ops_dir.mkdir(parents=True)
    (ops_dir / "ENGINEERING_BACKLOG.md").write_text("# Backlog\n", encoding="utf-8")
    (ops_dir / "READINESS_GATES.md").write_text("# Gates\n", encoding="utf-8")
    workspace.mkdir()

    def fail_backlog(_text):
        raise ValueError("backlog parse failed")

    def fail_gates(_text):
        raise KeyError("gates parse failed")

    monkeypatch.setattr(dashboard, "parse_backlog", fail_backlog)
    monkeypatch.setattr(dashboard, "parse_readiness_gates", fail_gates)

    data = dashboard.collect_tasks(repo_root, workspace)

    sources = {row["id"]: row for row in data["sources"]}
    backlog = sources["engineering_backlog"]
    assert backlog["status"] == "ERROR"
    assert backlog["detail"] == "ValueError: backlog parse failed"
    gates = sources["readiness_gates"]
    assert gates["status"] == "ERROR"
    assert gates["detail"] == "KeyError: 'gates parse failed'"
    assert data["backlog"]["tasks"] == []
    assert data["backlog"]["programs"] == []
    assert data["gates"] == []
    assert data["criteria"] == []
    assert data["gate_exceptions"] == []


def test_build_services_validation_exception_marks_services_invalid(monkeypatch):
    class ExplodingTopology:
        def validate_service_connectivity(self, _doc):
            raise RuntimeError("validator exploded token=SECRET_VALIDATOR")

    monkeypatch.setattr(console, "_service_topology_module", lambda: ExplodingTopology())
    candidate_sha = "a" * 40
    doc = {
        "schema": console.SERVICE_CONNECTIVITY_SCHEMA,
        "observed_at": "2026-12-30T00:00:00Z",
        "candidate_sha": candidate_sha,
        "sources": [],
        "services": [],
        "links": [],
        "summary": {},
        "notes": [],
    }
    model = console.build_view_model(
        local={"service_connectivity": doc},
        candidate_sha=candidate_sha,
        as_of="2026-12-30T01:00:00Z",
    )

    services = model["services"]
    assert services["state"] == "INVALID"
    notes = "\n".join(services["notes"])
    assert "service connectivity validation failed: validator exploded token=[REDACTED]" in notes
    assert "SECRET_VALIDATOR" not in notes
    refs = services["drilldown"]["references"]
    assert any(
        ref.get("ref") == "service-connectivity:document" and ref.get("status") == "INVALID"
        for ref in refs
    )
    assert console.validate_view_model(model) == []


def test_render_cli_reports_unexpected_build_exception(monkeypatch, capsys):
    def explode(**_kwargs):
        raise RuntimeError("render exploded token=SECRET_RENDER")

    monkeypatch.setattr(console, "build_view_model", explode)
    assert console.main(["render"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "error: render exploded token=[REDACTED]\n"


def test_collect_local_cli_reports_unexpected_collection_exception(tmp_path, monkeypatch, capsys):
    def explode(_args):
        raise RuntimeError("collect exploded token=SECRET_COLLECT")

    monkeypatch.setattr(console, "_collect_local_view_model", explode)
    assert console.main(["collect-local", "--repo-root", str(tmp_path)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "error: collect exploded token=[REDACTED]\n"


def test_architecture_routing_imports_scip_lookup_in_direct_script_mode(monkeypatch):
    module = _load_in_direct_script_mode(
        monkeypatch, "architecture_routing.py", "ad03b_architecture_routing_direct"
    )
    assert module.scip_lookup.__name__ == "scip_lookup"
    assert Path(module.scip_lookup.__file__).resolve() == (SCRIPTS_DIR / "scip_lookup.py").resolve()
    assert module.scip_lookup.capabilities_inventory()["framework_required"] is False
    assert module.choose_mode({"query": "small local edit", "files": ["src/a.py"]}) == "FAST"


def test_openflowkit_pilot_imports_scip_lookup_in_direct_script_mode(monkeypatch):
    module = _load_in_direct_script_mode(
        monkeypatch, "openflowkit_pilot.py", "ad03b_openflowkit_pilot_direct"
    )
    assert module.scip_lookup.__name__ == "scip_lookup"
    assert Path(module.scip_lookup.__file__).resolve() == (SCRIPTS_DIR / "scip_lookup.py").resolve()
    assert module.scip_lookup.SCHEMA == "alpha-wiki.scip-lookup/v1"
    assert module.PACKAGE == "openflowkit@0.3.0"


@pytest.mark.parametrize(
    ("script_name", "args"),
    [
        ("architecture_routing.py", ["--capabilities"]),
        ("openflowkit_pilot.py", ["--help"]),
    ],
)
def test_scripts_run_directly_from_scripts_directory(tmp_path, script_name, args):
    result = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / script_name), *args],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "ModuleNotFoundError" not in result.stderr
