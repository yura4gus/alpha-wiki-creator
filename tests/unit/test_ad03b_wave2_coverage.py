"""AD-03B Wave 2 in-process coverage tests.

These tests exercise real behavior, error paths, CLI entrypoints and contracts
for the AD-03B script ownership set without subprocess-only assertions.
"""

from __future__ import annotations

import builtins
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import alphadev_analytics as analytics
from scripts import alphadev_console as console
from scripts import alphadev_imac as imac
from scripts import architecture_routing as routing
from scripts import openflowkit_pilot as pilot
from scripts import operator_dashboard as dashboard
from scripts import scip_lookup

from agent_factory.execution_node import (
    ExecutionNodeError,
    NodeResources,
    NodeSnapshot,
    SyncResult,
)

from tests.scip_fixture import (
    CRITICAL_ANCHORS,
    PKG,
    SOURCE_SHA,
    _document,
    _field_bytes,
    _field_str,
    _field_varint,
    _occurrence,
    _packed_int,
    _relationship,
    _symbol_info,
    build_tiny_scip,
    write_fixture,
)

SHA = SOURCE_SHA


# ---------------------------------------------------------------------------
# scripts/alphadev_imac.py
# ---------------------------------------------------------------------------


class _FakeImacAdapter:
    def __init__(self, snap=None, *, sync_ok=True, collect_ok=True,
                 context_passed=True, error=None):
        self.snap = snap
        self.sync_ok = sync_ok
        self.collect_ok = collect_ok
        self.context_passed = context_passed
        self.error = error
        self.calls = []

    def inspect(self, node_id):
        self.calls.append(("inspect", node_id))
        if self.error is not None:
            raise self.error
        return self.snap

    def start_heartbeat(self, node_id):
        self.calls.append(("heartbeat_start", node_id))
        return {"ok": True, "node_id": node_id}

    def sync_source(self, node_id, repo_root, source_sha):
        self.calls.append(("sync", node_id, repo_root, source_sha))
        return SyncResult(
            ok=self.sync_ok, node_id=node_id, source_sha=source_sha,
            repo_path="/remote/repo.git", bundle_verified=self.sync_ok)

    def collect_branch(self, node_id, repo_id, task_id, repo_root):
        self.calls.append(("collect_branch", node_id, repo_id, task_id, repo_root))
        return {"ok": self.collect_ok, "branch": f"factory/{task_id}"}

    def dispatch(self, node_id, assignment):
        self.calls.append(("dispatch", node_id, assignment.task_id))
        return {"ok": True, "state": {"status": "QUEUED", "run_id": assignment.run_id}}

    def status(self, node_id, run_id):
        self.calls.append(("status", node_id, run_id))
        return {"ok": True, "state": {"status": "PASSED", "run_id": run_id}}

    def logs(self, node_id, run_id, max_bytes=20000):
        self.calls.append(("logs", node_id, run_id, max_bytes))
        return {"ok": True, "log_tail": "ok", "log_bytes": 2}

    def cancel(self, node_id, run_id):
        self.calls.append(("cancel", node_id, run_id))
        return {"ok": True, "state": {"status": "CANCELED"}}

    def collect(self, node_id, run_id):
        self.calls.append(("collect", node_id, run_id))
        return {"ok": True, "state": {"status": "PASSED"}}

    def verify_context(self, node_id, repo_id, source_sha, expected):
        self.calls.append(("verify_context", node_id, repo_id, source_sha, expected))
        return {"ok": True, "passed": self.context_passed, "checked": len(expected)}


def _imac_snapshot(*, reachable=True, worker_ready=True, direct_executor_ready=True,
                   auth=None, active_runs=None, recent_runs=None):
    resources = NodeResources(
        architecture="arm64", cpu_cores=10, memory_bytes=17179869184,
        storage_available_bytes=100, load1=0.5)
    return NodeSnapshot(
        node_id="imac", node_label="iMac", ssh_reachable=reachable,
        worker_ready=worker_ready, direct_executor_ready=direct_executor_ready,
        resources=resources, access="SSH_PASS" if reachable else "SSH_UNREACHABLE",
        auth=auth if auth is not None else {
            "codex": {"logged_in": True},
            "opencode": {"authenticated_integrations": 1},
        },
        tmux_sessions=["alphadev-heartbeat"],
        last_heartbeat_at="2026-12-30T00:00:00Z",
        active_runs=active_runs if active_runs is not None else [
            {"run_id": "run-1", "task_id": "task-1", "status": "RUNNING"}],
        recent_runs=recent_runs if recent_runs is not None else [
            {"run_id": "run-0", "task_id": "task-0", "status": "PASSED"}],
        notes=["fixture note"])


def _imac_assignment(**overrides):
    spec = {
        "task_id": "task-1", "run_id": "run-1", "node_id": "imac",
        "repo": "alpha-wiki-creator", "source_sha": SHA,
        "owned_paths": ["scripts/alphadev_imac.py"], "runner": "unittest",
        "test_module": "tests.unit.test_ad03b_wave2_coverage",
        "timeout_seconds": 60, "acceptance_criteria": ["tests pass"],
        "agent_id": "agent-1", "role_id": "AD-03B",
    }
    spec.update(overrides)
    return spec


def test_imac_status_json_human_and_unreachable(monkeypatch, capsys):
    snap = _imac_snapshot()
    adapter = _FakeImacAdapter(snap)
    monkeypatch.setattr(imac, "_adapter", lambda: adapter)
    assert imac.main(["status", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["node_id"] == "imac"
    assert payload["ssh_reachable"] is True
    assert imac.main(["status"]) == 0
    human = capsys.readouterr().out
    assert "node=imac label=iMac access=SSH_PASS" in human
    assert "auth=" in human and "tmux=" in human

    unreachable = _imac_snapshot(reachable=False)
    monkeypatch.setattr(imac, "_adapter", lambda: _FakeImacAdapter(unreachable))
    assert imac.main(["status"]) == 1
    assert "ssh_reachable=False" in capsys.readouterr().out


def test_imac_doctor_pass_fail_and_json(monkeypatch, capsys):
    adapter = _FakeImacAdapter(_imac_snapshot())
    monkeypatch.setattr(imac, "_adapter", lambda: adapter)
    assert imac.main(["doctor", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["schema"] == "alphadev.imac-doctor/1"
    assert result["status"] == "PASS"
    assert result["checks"]["codex_authenticated"] is True
    assert result["checks"]["opencode_authenticated"] is True

    assert imac.main(["doctor"]) == 0
    assert "doctor status=PASS" in capsys.readouterr().out

    failed = _imac_snapshot(reachable=False, direct_executor_ready=False,
                            auth={"codex": {"logged_in": False}})
    monkeypatch.setattr(imac, "_adapter", lambda: _FakeImacAdapter(failed))
    assert imac.main(["doctor"]) == 1
    assert "doctor status=FAIL" in capsys.readouterr().out


def test_imac_heartbeat_git_sync_and_collect(monkeypatch, capsys, tmp_path):
    adapter = _FakeImacAdapter(_imac_snapshot())
    monkeypatch.setattr(imac, "_adapter", lambda: adapter)
    assert imac.main(["heartbeat-start"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    assert ("heartbeat_start", "imac") in adapter.calls

    assert imac.main(["git", "sync", "--source-sha", SHA, "--repo-root", str(tmp_path)]) == 0
    sync_out = json.loads(capsys.readouterr().out)
    assert sync_out["ok"] is True and sync_out["bundle_verified"] is True
    assert ("sync", "imac", str(tmp_path), SHA) in adapter.calls

    adapter.sync_ok = False
    assert imac.main(["git", "sync", "--source-sha", SHA, "--repo-root", str(tmp_path)]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False

    assert imac.main(["git", "collect", "--task-id", "task-1", "--repo-root", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["branch"] == "factory/task-1"
    adapter.collect_ok = False
    assert imac.main(["git", "collect", "--task-id", "task-1", "--repo-root", str(tmp_path)]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_imac_task_commands_dispatch_status_logs_cancel_collect(monkeypatch, capsys, tmp_path):
    adapter = _FakeImacAdapter(_imac_snapshot())
    monkeypatch.setattr(imac, "_adapter", lambda: adapter)
    single_spec = tmp_path / "spec.json"
    single_spec.write_text(json.dumps(_imac_assignment()), encoding="utf-8")
    assert imac.main(["task", "run", "--spec", str(single_spec)]) == 0
    dispatched = json.loads(capsys.readouterr().out)
    assert dispatched["state"]["status"] == "QUEUED"
    assert ("dispatch", "imac", "task-1") in adapter.calls

    plan_spec = tmp_path / "plan.json"
    plan_spec.write_text(json.dumps([_imac_assignment()]), encoding="utf-8")
    assert imac.main(["task", "run", "--spec", str(plan_spec)]) == 0
    capsys.readouterr()

    multi_spec = tmp_path / "multi.json"
    multi_spec.write_text(json.dumps([
        _imac_assignment(),
        _imac_assignment(task_id="task-2", run_id="run-2",
                         owned_paths=["scripts/operator_dashboard.py"]),
    ]), encoding="utf-8")
    assert imac.main(["task", "run", "--spec", str(multi_spec)]) == 2
    assert "single task dispatch accepts one assignment" in capsys.readouterr().err

    assert imac.main(["task", "status", "--run-id", "run-1"]) == 0
    assert json.loads(capsys.readouterr().out)["state"]["status"] == "PASSED"
    assert imac.main(["task", "logs", "--run-id", "run-1", "--max-bytes", "99"]) == 0
    assert json.loads(capsys.readouterr().out)["log_tail"] == "ok"
    assert ("logs", "imac", "run-1", 99) in adapter.calls
    assert imac.main(["task", "cancel", "--run-id", "run-1"]) == 0
    assert json.loads(capsys.readouterr().out)["state"]["status"] == "CANCELED"
    assert imac.main(["task", "collect", "--run-id", "run-1"]) == 0
    assert json.loads(capsys.readouterr().out)["state"]["status"] == "PASSED"


def test_imac_context_verify_paths(monkeypatch, capsys, tmp_path):
    adapter = _FakeImacAdapter(_imac_snapshot())
    monkeypatch.setattr(imac, "_adapter", lambda: adapter)
    monkeypatch.setattr(imac, "_git_show_sha", lambda root, sha, rel: None)
    assert imac.main(["context", "verify", "--source-sha", SHA, "--repo-root", str(tmp_path)]) == 1
    missing = json.loads(capsys.readouterr().out)
    assert missing["code"] == "LOCAL_SOURCE_MISSING"
    assert set(missing["missing"]) == set(imac.CONTEXT_PATHS)

    monkeypatch.setattr(imac, "_git_show_sha", lambda root, sha, rel: "a" * 64)
    assert imac.main(["context", "verify", "--source-sha", SHA, "--repo-root", str(tmp_path)]) == 0
    passed = json.loads(capsys.readouterr().out)
    assert passed["passed"] is True
    assert passed["local_context_files"] == {rel: "a" * 64 for rel in imac.CONTEXT_PATHS}
    adapter.context_passed = False
    assert imac.main(["context", "verify", "--source-sha", SHA, "--repo-root", str(tmp_path)]) == 1
    assert json.loads(capsys.readouterr().out)["passed"] is False


def test_imac_git_show_sha_subprocess_and_error(monkeypatch, tmp_path):
    class _Proc:
        def __init__(self, rc, stdout=""):
            self.returncode = rc
            self.stdout = stdout

    def fake_run(argv, **kwargs):
        assert argv[:3] == ["git", "-C", str(tmp_path)]
        assert argv[3] == "show"
        return _Proc(0 if argv[4].endswith(":AGENTS.md") else 1, "content\n")

    monkeypatch.setattr(imac.subprocess, "run", fake_run)
    assert imac._git_show_sha(str(tmp_path), SHA, "AGENTS.md") == imac.hashlib.sha256(b"content\n").hexdigest()
    assert imac._git_show_sha(str(tmp_path), SHA, "missing.md") is None


def test_imac_monitoring_snapshot_stdout_and_out(monkeypatch, capsys, tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    snap = _imac_snapshot()
    adapter = _FakeImacAdapter(snap)
    monkeypatch.setattr(imac, "_adapter", lambda: adapter)
    monkeypatch.setattr(imac.subprocess, "run", lambda argv, **kwargs: SimpleNamespace(
        returncode=0, stdout="b" * 40 + "\n", stderr=""))
    monkeypatch.setattr(imac.shutil, "which", lambda name: "/usr/bin/git")

    assert imac.main(["monitoring", "snapshot", "--repo-root", str(source)]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["schema"] == "alphadev.execution-nodes/1"
    assert doc["source_sha"] == "b" * 40
    assert doc["nodes"][0]["node_id"] == "macbook-pro"
    assert doc["nodes"][0]["placement"] == "local"
    assert doc["nodes"][0]["direct_executor_ready"] is True
    assert doc["nodes"][1]["active_runs"][0]["run_id"] == "run-1"
    assert doc["nodes"][1]["recent_runs"][0]["run_id"] == "run-0"
    assert doc["ssh_access"] == {"macbook-pro": "LOCAL", "imac": "PASS"}
    assert doc["worker_readiness"]["imac"] == "READY"
    assert doc["qualification"]["SSH_ACCESS_PASS"] is True

    out = tmp_path / "nested" / "monitoring.json"
    assert imac.main([
        "monitoring", "snapshot", "--repo-root", str(source),
        "--source-sha", "c" * 40, "--out", str(out)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed == {"ok": True, "out": str(out), "nodes": ["macbook-pro", "imac"]}
    saved = json.loads(out.read_text())
    assert saved["source_sha"] == "c" * 40
    assert oct(out.stat().st_mode & 0o777) == "0o600"

    # git rev-parse failure yields UNKNOWN source SHA
    monkeypatch.setattr(imac.subprocess, "run", lambda argv, **kwargs: SimpleNamespace(
        returncode=1, stdout="", stderr="not a repo"))
    assert imac.main(["monitoring", "snapshot", "--repo-root", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["source_sha"] == "UNKNOWN"

    # unreachable node reports UNREACHABLE / NOT_RUN
    unreachable = _imac_snapshot(reachable=False, worker_ready=False)
    monkeypatch.setattr(imac, "_adapter", lambda: _FakeImacAdapter(unreachable))
    assert imac.main(["monitoring", "snapshot", "--repo-root", str(tmp_path),
                      "--source-sha", SHA]) == 0
    doc2 = json.loads(capsys.readouterr().out)
    assert doc2["ssh_access"]["imac"] == "UNREACHABLE"
    assert doc2["worker_readiness"]["imac"] == "NOT_RUN"
    assert doc2["nodes"][1]["resources"]["capacity_status"] == "UNKNOWN"


def test_imac_os_chmod_swallows_oserror_and_execution_error(monkeypatch, capsys, tmp_path):
    class _BrokenPath:
        def chmod(self, mode):
            raise OSError("read-only")

    assert imac.os_chmod_600(_BrokenPath()) is None

    monkeypatch.setattr(imac, "_adapter", lambda: _FakeImacAdapter(
        error=ExecutionNodeError("denied")))
    assert imac.main(["status"]) == 1
    err = capsys.readouterr().err
    assert json.loads(err)["ok"] is False
    assert json.loads(err)["error"] == "denied"


# ---------------------------------------------------------------------------
# scripts/openflowkit_pilot.py
# ---------------------------------------------------------------------------


def test_pilot_run_and_ofk_wrappers(monkeypatch):
    real_run = pilot.subprocess.run
    calls = []

    def fake_subprocess(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=1, stderr="bad tool", stdout="")

    monkeypatch.setattr(pilot.subprocess, "run", fake_subprocess)
    with pytest.raises(ValueError, match="bad tool"):
        pilot.run("tool", "arg")
    assert calls[0][0] == ("tool", "arg")
    assert calls[0][1]["timeout"] == 120

    monkeypatch.setattr(pilot.subprocess, "run", lambda args, **kwargs: SimpleNamespace(
        returncode=2, stderr="", stdout="stdout failure"))
    with pytest.raises(ValueError, match="stdout failure"):
        pilot.run("tool")

    monkeypatch.setattr(pilot.subprocess, "run", lambda args, **kwargs: SimpleNamespace(
        returncode=3, stderr="", stdout=""))
    with pytest.raises(ValueError, match="tool failed"):
        pilot.run("tool")

    monkeypatch.setattr(pilot.subprocess, "run", lambda args, **kwargs: SimpleNamespace(
        returncode=1, stderr="drift", stdout="{}"))
    assert pilot.run("ofk", "drift", allow_drift=True).returncode == 1

    captured = {}

    def fake_run(*args, allow_drift=False):
        captured["args"] = args
        captured["allow_drift"] = allow_drift
        return "result"

    monkeypatch.setattr(pilot, "run", fake_run)
    assert pilot.ofk("validate", "model", allow_drift=True) == "result"
    assert captured["args"] == ("npx", "--yes", pilot.PACKAGE, "validate", "model")
    assert captured["allow_drift"] is True
    monkeypatch.setattr(pilot.subprocess, "run", real_run)


def test_pilot_checkout_and_drift_validation_errors(monkeypatch, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    monkeypatch.setattr(pilot, "git", lambda r, *args: str(tmp_path / "elsewhere"))
    with pytest.raises(ValueError, match="root of a Git checkout"):
        pilot.check_checkout(repo, SHA)

    monkeypatch.setattr(pilot, "git", lambda r, *args: str(repo) if args[:2] == (
        "rev-parse", "--show-toplevel") else "f" * 40)
    with pytest.raises(ValueError, match="HEAD must match"):
        pilot.check_checkout(repo, SHA)
    with pytest.raises(ValueError, match="HEAD must match"):
        pilot.check_checkout(repo, "short")

    def clean_repo_git(r, *args):
        if args[:2] == ("rev-parse", "--show-toplevel"):
            return str(repo)
        if args[:2] == ("rev-parse", "HEAD"):
            return SHA
        return " M dirty.py"

    monkeypatch.setattr(pilot, "git", clean_repo_git)
    with pytest.raises(ValueError, match="clean checkout"):
        pilot.check_checkout(repo, SHA)

    monkeypatch.setattr(pilot, "ofk", lambda *args, allow_drift=False: SimpleNamespace(
        returncode=0, stdout='{"drift": "no"}', stderr=""))
    with pytest.raises(ValueError, match="consistent drift report"):
        pilot.drift(tmp_path, tmp_path / "model.ofk")

    monkeypatch.setattr(pilot, "ofk", lambda *args, allow_drift=False: SimpleNamespace(
        returncode=1, stdout='{"drift": false}', stderr=""))
    with pytest.raises(ValueError, match="consistent drift report"):
        pilot.drift(tmp_path, tmp_path / "model.ofk")

    monkeypatch.setattr(pilot, "ofk", lambda *args, allow_drift=False: SimpleNamespace(
        returncode=1, stdout='{"drift": true, "units": 1}', stderr=""))
    assert pilot.drift(tmp_path, tmp_path / "model.ofk")["drift"] is True


def test_pilot_git_sha256_and_render_contract(monkeypatch, tmp_path):
    captured = []

    def fake_run(*args, **kwargs):
        captured.append((args, kwargs))
        return SimpleNamespace(returncode=0, stdout="  main  \n", stderr="")

    monkeypatch.setattr(pilot, "run", fake_run)
    assert pilot.git(tmp_path, "branch", "--show-current") == "main"
    assert captured[0][0] == ("git", "-C", str(tmp_path), "branch", "--show-current")

    target = tmp_path / "file.txt"
    target.write_bytes(b"hello")
    assert pilot.sha256(target) == pilot.hashlib.sha256(b"hello").hexdigest()

    rendered = []
    monkeypatch.setattr(pilot, "ofk", lambda *args, allow_drift=False: rendered.append(args))
    model = tmp_path / "diagram.ofk"
    out = tmp_path / "out"
    pilot.render(model, out)
    assert [cmd[0] for cmd in rendered] == ["validate", "render", "convert"]
    assert rendered[1][-2:] == ("-o", str(out / "diagram.svg"))
    assert rendered[2][-2:] == ("-o", str(out / "diagram.openflow.json"))


def test_pilot_main_version_output_gitdir_baseline_and_write_failures(
        monkeypatch, capsys, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git_dir = tmp_path / "git-common"
    git_dir.mkdir()
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", [
        "openflowkit_pilot.py", str(repo), "--sha", SHA, "--out", str(out)])
    monkeypatch.setattr(pilot, "check_checkout", lambda r, sha: None)
    monkeypatch.setattr(pilot, "git", lambda r, *args: str(git_dir))
    monkeypatch.setattr(pilot, "ofk", lambda *args, allow_drift=False: SimpleNamespace(
        returncode=0, stdout="openflowkit 0.3.0\n", stderr=""))
    original_write_text = Path.write_text

    def fail_report_write(self, *args, **kwargs):
        if self.name == "report.json":
            raise OSError("disk full")
        return original_write_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_report_write)
    monkeypatch.setattr(pilot.tempfile, "TemporaryDirectory",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("no temp dir")))
    assert pilot.main() == 2
    err = capsys.readouterr().err
    assert "could not save the failure receipt: disk full" in err
    assert "UNKNOWN no temp dir" in err
    monkeypatch.setattr(Path, "write_text", original_write_text)

    # version check failure before output creation
    monkeypatch.setattr(pilot.tempfile, "TemporaryDirectory", pilot.tempfile.TemporaryDirectory)
    monkeypatch.setattr(pilot, "ofk", lambda *args, allow_drift=False: SimpleNamespace(
        returncode=0, stdout="openflowkit 9.9.9\n", stderr=""))
    assert pilot.main() == 2
    assert "unexpected CLI version" in capsys.readouterr().err

    # baseline not passing from same repo
    baseline = tmp_path / "baseline" / "report.json"
    baseline.parent.mkdir()
    baseline.write_text(json.dumps({
        "kind": "repo-observed", "result": "FAIL",
        "source": {"git_common_dir": str(git_dir)},
        "model_sha256": "0" * 64,
    }), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [
        "openflowkit_pilot.py", str(repo), "--sha", SHA,
        "--out", str(out), "--baseline", str(baseline)])
    assert pilot.main() == 2
    assert "baseline must be a passing" in capsys.readouterr().err

    # output inside Git metadata
    inside_git = git_dir / "out"
    monkeypatch.setattr(sys, "argv", [
        "openflowkit_pilot.py", str(repo), "--sha", SHA, "--out", str(inside_git)])
    assert pilot.main() == 2
    assert "outside Git metadata" in capsys.readouterr().err

    # output inside the source checkout
    inside_repo = repo / "out"
    monkeypatch.setattr(sys, "argv", [
        "openflowkit_pilot.py", str(repo), "--sha", SHA, "--out", str(inside_repo)])
    assert pilot.main() == 2
    assert "outside the source and harness checkouts" in capsys.readouterr().err

    # old Python version guard
    monkeypatch.setattr(pilot.sys, "version_info", (3, 11))
    assert pilot.main() == 2
    assert "use Python 3.12 or later" in capsys.readouterr().err


def test_pilot_main_unexpected_failure_without_report_path(monkeypatch, capsys, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", [
        "openflowkit_pilot.py", str(repo), "--sha", SHA, "--out", str(out)])
    monkeypatch.setattr(pilot, "check_checkout", lambda r, sha: None)
    monkeypatch.setattr(pilot, "git", lambda r, *args: (_ for _ in ()).throw(
        ValueError("git exploded")))
    assert pilot.main() == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "UNKNOWN git exploded" in captured.err


# ---------------------------------------------------------------------------
# scripts/architecture_routing.py
# ---------------------------------------------------------------------------


def test_routing_choose_mode_and_plan_route_edge_branches():
    with pytest.raises(routing.RouteError, match="task must be an object"):
        routing.choose_mode("not-a-dict")
    assert routing.choose_mode({}) == "SMART"
    assert routing.choose_mode({
        "files": ["src/a.py"], "local_edit": True,
        "unknown_entrypoint": True}) == "FAST"
    assert routing.choose_mode({"files": ["src/a.py"], "unknown_entrypoint": True}) == "SMART"
    assert routing.choose_mode({"title": "find callers"}) == "SMART"

    deep = {"mode": "deep", "needs_spannercg": True}
    plan = routing.plan_route(deep, provider_available=True)
    assert plan["graph_call_budget"] == 4
    assert any(tool.startswith("spannercg") for tool in plan["tools"])
    assert plan["optional_provider"]["available"] is True
    plan_auto = routing.plan_route(deep)
    assert plan_auto["graph_call_budget"] == 4
    assert plan_auto["optional_provider"]["available"] is None
    plan_none = routing.plan_route({"mode": "deep"}, provider_available=True)
    assert plan_none["graph_call_budget"] == 0
    assert plan_none["optional_provider"]["needed"] is False


def test_routing_path_and_source_ref_validation(tmp_path):
    with pytest.raises(routing.RouteError, match="non-empty string"):
        routing._contained_path(tmp_path, "")
    with pytest.raises(routing.RouteError, match="non-empty string"):
        routing._contained_path(tmp_path, 123)
    with pytest.raises(routing.RouteError, match="escapes repository root"):
        routing._contained_path(tmp_path, "../escape.py")
    target = tmp_path / "a.py"
    target.write_text("x", encoding="utf-8")
    assert routing._contained_path(tmp_path, "a.py") == target.resolve()

    with pytest.raises(routing.RouteError, match="unsupported provenance"):
        routing._source_ref("a.py", provenance="unknown", source_sha=SHA)
    ref = routing._source_ref("a.py", provenance="scip", source_sha=SHA,
                              symbol="sym", sha256="0" * 64, extra="value")
    assert ref["symbol"] == "sym" and ref["sha256"] == "0" * 64 and ref["extra"] == "value"

    receipt = {"source_sha": SHA, "references": []}
    routing._append_unique(receipt, ref)
    routing._append_unique(receipt, dict(ref))
    assert len(receipt["references"]) == 1
    with pytest.raises(routing.RouteError, match="does not match"):
        routing._append_unique(receipt, {**ref, "source_sha": "f" * 40})
    with pytest.raises(routing.RouteError, match="lacks supported provenance"):
        routing._append_unique(receipt, {"source_sha": SHA, "provenance": "bogus"})


def test_routing_native_search_files_errors_and_query_scan(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_text("needle\n" * 25, encoding="utf-8")
    (root / "b.py").write_text("nothing\n", encoding="utf-8")
    (root / ".git").mkdir()
    (root / ".git" / "hidden.txt").write_text("needle\n", encoding="utf-8")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "pkg.txt").write_text("needle\n", encoding="utf-8")
    (root / "huge.txt").write_text("x" * 1_000_001, encoding="utf-8")

    no_root = routing._native_search(
        {"files": "src/a.py", "query": "needle"}, source_sha=SHA, repo_root=None)
    assert no_root["refs"][0]["provenance"] == "known-files"
    assert no_root["refs"][0]["path"] == "src/a.py"
    assert no_root["queries"] == ["needle"]
    noncanon = routing._native_search(
        {"files": ["../bad.py"]}, source_sha=SHA, repo_root=None)
    assert noncanon["refs"] == []

    matched = routing._native_search(
        {"files": ["a.py", "b.py"], "query": "needle"}, source_sha=SHA, repo_root=root)
    native_refs = [ref for ref in matched["refs"] if ref["provenance"] == "native-search"]
    known_refs = [ref for ref in matched["refs"] if ref["provenance"] == "known-files"]
    assert len(native_refs) == 20
    assert len(known_refs) == 1 and known_refs[0]["path"] == "b.py"

    errors = routing._native_search(
        {"files": ["missing.py", "../escape.py"]}, source_sha=SHA, repo_root=root)
    assert any(err.startswith("known-file-missing:missing.py") for err in errors["errors"])
    assert any(err.startswith("unsafe-or-unreadable:../escape.py") for err in errors["errors"])

    scanned = routing._native_search(
        {"query": "needle"}, source_sha=SHA, repo_root=root)
    paths = {ref["path"] for ref in scanned["refs"]}
    assert paths == {"a.py"}
    assert all(ref["line"] == 1 for ref in scanned["refs"])

    original_read_text = Path.read_text

    def flaky_read_text(self, *args, **kwargs):
        if self.name == "b.py":
            raise OSError("unreadable")
        return original_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", flaky_read_text)
    flaky = routing._native_search(
        {"files": ["b.py"], "query": "needle"}, source_sha=SHA, repo_root=root)
    assert flaky["refs"][0]["provenance"] == "known-files"
    scanned_flaky = routing._native_search(
        {"query": "nothing"}, source_sha=SHA, repo_root=root)
    assert all(ref["path"] != "b.py" for ref in scanned_flaky["refs"])


def test_routing_context_openflowkit_and_scip_evidence(tmp_path, monkeypatch):
    refs, fallbacks = routing._read_context(None, source_sha=SHA)
    assert refs == [] and fallbacks == ["alpha-wiki:not-configured"]
    empty = tmp_path / "empty"
    empty.mkdir()
    refs, fallbacks = routing._read_context(empty, source_sha=SHA)
    assert refs == [] and fallbacks == ["alpha-wiki:context-not-found"]

    meta, ref, fallbacks = routing._read_openflowkit(None, source_sha=SHA)
    assert meta is None and ref is None
    assert fallbacks == ["openflowkit:receipt-not-configured"]
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")
    assert routing._read_openflowkit(bad_json, source_sha=SHA)[2] == [
        "openflowkit:receipt-unreadable:JSONDecodeError"]
    unscoped = tmp_path / "unscoped.json"
    unscoped.write_text(json.dumps({"kind": "other"}), encoding="utf-8")
    assert routing._read_openflowkit(unscoped, source_sha=SHA)[2] == [
        "openflowkit:not-a-repo-scoped-receipt"]
    unknown_result = tmp_path / "unknown.json"
    unknown_result.write_text(json.dumps({
        "kind": "repo-observed", "result": "WEIRD", "source": {"sha": SHA}}),
        encoding="utf-8")
    assert routing._read_openflowkit(unknown_result, source_sha=SHA)[2] == [
        "openflowkit:unknown-result"]

    class _FakeIndex:
        def __init__(self, result=None, error=None):
            self.result = result
            self.error = error
            self.calls = []

        def lookup(self, **kwargs):
            self.calls.append(kwargs)
            if self.error is not None:
                raise self.error
            return self.result

    assert routing._scip_evidence({}, source_sha=SHA, scip_index=None)[2] == [
        "scip:unavailable"]
    no_query = _FakeIndex()
    assert routing._scip_evidence({}, source_sha=SHA, scip_index=no_query)[2] == [
        "scip:no-query"]
    path_line_index = _FakeIndex(result={"symbols": [], "found": False})
    routing._scip_evidence({"file": "src/a.py", "line": 2}, source_sha=SHA,
                           scip_index=path_line_index)
    assert path_line_index.calls == [{"source_sha": SHA, "path": "src/a.py", "line": 2}]
    path_index = _FakeIndex(result={"symbols": [], "found": False})
    routing._scip_evidence({"file": "src/a.py"}, source_sha=SHA, scip_index=path_index)
    assert path_index.calls == [{"source_sha": SHA, "path": "src/a.py"}]
    symbol_index = _FakeIndex(result={"symbols": [], "found": True})
    routing._scip_evidence({"symbol": "Widget#"}, source_sha=SHA, scip_index=symbol_index)
    assert symbol_index.calls == [{"source_sha": SHA, "symbol": "Widget#"}]
    error_index = _FakeIndex(error=ValueError("bad lookup"))
    assert routing._scip_evidence({"symbol": "x"}, source_sha=SHA,
                                  scip_index=error_index)[2] == [
        "scip:lookup-failed:ValueError"]

    flattened = routing._flatten_scip_result({
        "symbols": [{
            "definitions": [{"path": "d"}],
            "references": [{"path": "r"}],
            "imports": [{"path": "i"}],
            "implementations": [{"definitions": [{"path": "impl"}]}],
        }],
        "anchors": [{"path": "anchor"}],
        "navigations": [
            {"from": {"path": "from"}, "definitions": [{"path": "navdef"}]},
            {"definitions": [{"path": "onlydef"}]},
        ],
    })
    assert [item["path"] for item in flattened] == [
        "d", "r", "i", "impl", "anchor", "from", "navdef", "onlydef"]


def test_routing_requirement_paths_and_provider_errors(tmp_path):
    refs, fallbacks = routing._read_requirement_paths({}, root=tmp_path, source_sha=SHA)
    assert refs == [] and fallbacks == ["requirements:not-provided"]
    refs, fallbacks = routing._read_requirement_paths(
        {"requirements": ["docs/req.md"]}, root=None, source_sha=SHA)
    assert refs == [] and fallbacks == ["requirements:root-not-provided"]
    (tmp_path / "req.md").write_text("req", encoding="utf-8")
    refs, fallbacks = routing._read_requirement_paths(
        {"requirements": ["req.md", "missing.md", "../escape.md"],
         "adrs": ["req.md"]}, root=tmp_path, source_sha=SHA)
    assert [ref["provenance"] for ref in refs] == ["requirements", "adr"]
    assert "requirements:missing:missing.md" in fallbacks
    assert "requirements:unsafe-path:../escape.md" in fallbacks

    class _BadAvailableSpy:
        def available(self):
            raise RuntimeError("SECRET_AVAILABILITY")

    class _BoolProvider:
        available = False

    class _ExplodingQuery:
        def available(self):
            return True

        def query(self, query, *, source_sha):
            raise RuntimeError("SECRET_QUERY")

    class _ResponseProvider:
        def __init__(self, result):
            self.result = result

        available = True

        def query(self, query, *, source_sha):
            return self.result

    task = {"needs_spannercg": True, "query": "trace"}
    assert routing._optional_spannercg(task, source_sha=SHA, provider=None, query="q")[2] == [
        "spannercg:unavailable:not-configured"]
    info, refs, fallbacks = routing._optional_spannercg(
        task, source_sha=SHA, provider=_BadAvailableSpy(), query="q")
    assert info["status"] == "UNAVAILABLE"
    assert "SECRET" not in json.dumps(info)
    assert fallbacks == ["spannercg:unavailable:availability-error"]
    info, _, fallbacks = routing._optional_spannercg(
        task, source_sha=SHA, provider=_BoolProvider(), query="q")
    assert info["reason"] == "reported-unavailable"
    assert fallbacks == ["spannercg:unavailable:reported-unavailable"]
    info, _, fallbacks = routing._optional_spannercg(
        task, source_sha=SHA, provider=_ExplodingQuery(), query="q")
    assert info["reason"] == "query-error:RuntimeError"
    assert fallbacks == ["spannercg:query-failed"]
    info, _, fallbacks = routing._optional_spannercg(
        task, source_sha=SHA, provider=_ResponseProvider(["not-dict"]), query="q")
    assert info["reason"] == "invalid-response"
    assert fallbacks == ["spannercg:invalid-response"]
    info, _, fallbacks = routing._optional_spannercg(
        task, source_sha=SHA, provider=_ResponseProvider({"references": "bad"}), query="q")
    assert info["reason"] == "invalid-references"
    assert fallbacks == ["spannercg:invalid-references"]
    info, _, fallbacks = routing._optional_spannercg(
        task, source_sha=SHA, provider=_ResponseProvider({"references": ["bad"]}), query="q")
    assert info["reason"] == "invalid-reference"
    assert fallbacks == ["spannercg:invalid-reference"]
    info, _, fallbacks = routing._optional_spannercg(
        task, source_sha=SHA,
        provider=_ResponseProvider({"references": [{"source_sha": "f" * 40}]}), query="q")
    assert info["reason"] == "unbound-reference"
    assert fallbacks == ["spannercg:unbound-reference"]
    info, refs, fallbacks = routing._optional_spannercg(
        task, source_sha=SHA,
        provider=_ResponseProvider({"references": [{
            "path": "src/a.py", "line": 1, "source_sha": SHA}], "summary": "ok"}),
        query="q")
    assert info["status"] == "USED" and refs[0]["provider"] == "spannercg"
    assert fallbacks == []
    info, _, _ = routing._optional_spannercg(
        {"query": "x"}, source_sha=SHA, provider=None, query="x")
    assert info["status"] == "NOT_NEEDED"


def test_routing_execute_route_edge_cases(tmp_path):
    with pytest.raises(routing.RouteError, match="task must be an object"):
        routing.execute_route("bad", source_sha=SHA)

    fast_empty = routing.execute_route(
        {"mode": "fast"}, source_sha=SHA, repo_root=None)
    assert fast_empty["status"] == "PARTIAL"
    assert routing.refs_or_ok({"references": []}, {"errors": ["x"], "refs": []}) is False
    assert routing.refs_or_ok({"references": []}, {"errors": [], "refs": [{"path": "a"}]}) is True

    smart_empty = routing.execute_route(
        {"mode": "smart"}, source_sha=SHA, repo_root=tmp_path,
        alpha_wiki_root=None, openflowkit_report=None, scip_index=None)
    assert smart_empty["status"] == "PARTIAL"
    assert smart_empty["context"]["openflowkit"]["available"] is False
    assert smart_empty["context"]["scip"]["available"] is False

    # FAST with known file but no query still PASSES via known-files
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("content\n", encoding="utf-8")
    fast_known = routing.execute_route(
        {"mode": "fast", "files": ["a.py"]}, source_sha=SHA, repo_root=repo)
    assert fast_known["status"] == "PASS"
    assert fast_known["references"][0]["provenance"] == "known-files"


def test_routing_cli_main_in_process(monkeypatch, capsys, tmp_path):
    assert routing.main(["--capabilities"]) == 0
    caps = json.loads(capsys.readouterr().out)
    assert caps["schema"] == "alpha-wiki.native-scip-capabilities/v1"

    assert routing.main([]) == 2
    assert "source SHA binding is required" in capsys.readouterr().err

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("hello\n", encoding="utf-8")
    assert routing.main([
        "--mode", "fast", "--query", "hello", "--files", "a.py",
        "--source-sha", SHA, "--repo-root", str(repo)]) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["schema"] == routing.SCHEMA
    assert receipt["status"] == "PASS"

    fixture = write_fixture(tmp_path / "scip")
    assert routing.main([
        "--mode", "smart", "--symbol", "Widget#render()",
        "--source-sha", SHA, "--scip", str(fixture["scip"]),
        "--repo-root", str(repo)]) == 0
    smart = json.loads(capsys.readouterr().out)
    assert smart["mode"] == "SMART"
    assert smart["context"]["scip"]["found"] is True

    assert routing.main(["--mode", "fast", "--source-sha", "bad"]) == 2
    err = json.loads(capsys.readouterr().err)
    assert err["status"] == "UNKNOWN"
    assert "source SHA" in err["error"]

    def explode(*args, **kwargs):
        raise routing.RouteError("route exploded")

    monkeypatch.setattr(routing, "execute_route", explode)
    assert routing.main(["--mode", "fast", "--source-sha", SHA]) == 2
    assert json.loads(capsys.readouterr().err)["error"] == "route exploded"


# ---------------------------------------------------------------------------
# scripts/scip_lookup.py
# ---------------------------------------------------------------------------


def test_scip_canonical_paths_and_sha256_file(tmp_path):
    target = tmp_path / "data.bin"
    target.write_bytes(b"data")
    assert scip_lookup.sha256_file(target) == scip_lookup.sha256_bytes(b"data")
    for bad in (None, "", "/abs/path", "a\\b", "C:/x", "a/../b", "a//b", "a/./b"):
        assert scip_lookup.is_canonical_path(bad) is False
    assert scip_lookup.is_canonical_path("src/a.py") is True
    with pytest.raises(scip_lookup.ScipError, match="noncanonical"):
        scip_lookup.canonical_path("../bad")


def test_scip_wire_reader_error_paths():
    with pytest.raises(scip_lookup.ScipError, match="invalid SCIP wire bounds"):
        scip_lookup.WireReader(b"", pos=-1)
    with pytest.raises(scip_lookup.ScipError, match="invalid SCIP wire bounds"):
        scip_lookup.WireReader(b"abc", end=4)
    with pytest.raises(scip_lookup.ScipError, match="truncated SCIP varint"):
        scip_lookup.WireReader(b"").varint()
    with pytest.raises(scip_lookup.ScipError, match="exceeds 64 bits"):
        scip_lookup.WireReader(b"\x80" * 10).varint()
    with pytest.raises(scip_lookup.ScipError, match="invalid SCIP field number 0"):
        scip_lookup.WireReader(b"\x00").tag()
    with pytest.raises(scip_lookup.ScipError, match="truncated SCIP length-delimited"):
        scip_lookup.WireReader(b"\x05ab").bytes()
    with pytest.raises(scip_lookup.ScipError, match="not valid UTF-8"):
        scip_lookup.WireReader(b"\x01\xff").text()
    with pytest.raises(scip_lookup.ScipError, match="unsupported SCIP wire type"):
        scip_lookup.WireReader(b"").skip(3)
    with pytest.raises(scip_lookup.ScipError, match="truncated SCIP fixed field"):
        scip_lookup.WireReader(b"").skip(1)
    with pytest.raises(scip_lookup.ScipError, match="truncated SCIP fixed field"):
        scip_lookup.WireReader(b"").skip(5)

    reader = scip_lookup.WireReader(b"\x01" + b"0" * 8 + b"\x02ab" + b"0" * 4)
    reader.skip(0)
    reader.skip(1)
    reader.skip(2)
    reader.skip(5)
    assert reader.done is True


def test_scip_range_helpers_edge_cases():
    single = scip_lookup._read_single_line_range(scip_lookup.WireReader(
        _field_varint(1, 3) + _field_varint(2, 4) + _field_varint(3, 8)
        + _field_varint(9, 1)))
    assert single.as_list() == [3, 4, 3, 8]
    assert single.line_1based == 4
    assert single.covers_line_0based(3) is True

    multi = scip_lookup._read_multi_line_range(scip_lookup.WireReader(
        _field_varint(1, 1) + _field_varint(2, 2) + _field_varint(3, 5)
        + _field_varint(4, 7) + _field_varint(9, 1)))
    assert multi.as_list() == [1, 2, 5, 7]

    assert scip_lookup._range_from_ints([]) is None
    assert scip_lookup._range_from_ints([1, 2, 3]).as_list() == [1, 2, 1, 3]
    assert scip_lookup._range_from_ints([1, 2, 3, 4]).as_list() == [1, 2, 3, 4]
    with pytest.raises(scip_lookup.ScipError, match="arity 2"):
        scip_lookup._range_from_ints([1, 2])


def test_scip_primitive_readers_handle_all_fields():
    rel = scip_lookup._read_relationship(scip_lookup.WireReader(
        _field_str(1, "sym") + _field_varint(2, 1) + _field_varint(3, 1)
        + _field_varint(4, 1) + _field_varint(5, 1) + _field_varint(9, 1)))
    assert rel.symbol == "sym" and rel.is_reference and rel.is_implementation
    assert rel.is_type_definition is True and rel.is_definition is True

    info = scip_lookup._read_symbol_info(scip_lookup.WireReader(
        _field_str(1, "sym") + _field_str(3, "doc") + _field_bytes(4, _relationship("other"))
        + _field_varint(5, 26) + _field_str(6, "Display") + _field_str(8, "enclosing")
        + _field_varint(9, 1)))
    assert info.symbol == "sym" and info.documentation == ("doc",)
    assert info.relationships[0].symbol == "other"
    assert info.display_name == "Display" and info.enclosing_symbol == "enclosing"

    metadata = scip_lookup._read_metadata(scip_lookup.WireReader(
        _field_varint(1, 0)
        + _field_bytes(2, _field_str(1, "tool") + _field_str(2, "1.0")
                       + _field_str(3, "arg") + _field_varint(9, 1))
        + _field_str(3, "file:///root") + _field_varint(4, 1) + _field_varint(9, 1)))
    assert metadata.tool_name == "tool" and metadata.tool_arguments == ("arg",)
    assert metadata.project_root == "file:///root"


def test_scip_occurrence_and_document_error_paths():
    def occurrence_reader(payload: bytes):
        return scip_lookup._read_occurrence(scip_lookup.WireReader(payload), "src/a.ts")

    with pytest.raises(scip_lookup.ScipError, match="range wire type"):
        occurrence_reader(b"\x09" + b"0" * 8)
    with pytest.raises(scip_lookup.ScipError, match="enclosing_range wire type"):
        occurrence_reader(b"\x39" + b"0" * 8)
    with pytest.raises(scip_lookup.ScipError, match="has no source range"):
        occurrence_reader(_field_str(2, "sym"))
    with pytest.raises(scip_lookup.ScipError, match="negative or inverted range"):
        occurrence_reader(_packed_int(1, (5, 0, 2, 2)))

    occ = occurrence_reader(
        _field_varint(1, 1) + _field_varint(1, 0) + _field_varint(1, 3)
        + _field_str(2, "sym") + _field_varint(3, 1) + _field_varint(5, 2)
        + _field_varint(7, 0) + _field_varint(7, 4) + _field_varint(7, 1)
        + _field_bytes(8, _field_varint(1, 0) + _field_varint(2, 0) + _field_varint(3, 3))
        + _field_bytes(10, _field_varint(1, 0) + _field_varint(2, 0) + _field_varint(3, 2))
        + _field_varint(9, 1))
    assert occ.range.as_list() == [0, 0, 0, 3]
    assert occ.enclosing_range is not None

    occ_multi = occurrence_reader(
        _packed_int(1, (0, 0, 1, 2))
        + _field_str(2, "sym")
        + _field_bytes(9, _field_varint(1, 0) + _field_varint(2, 0)
                       + _field_varint(3, 1) + _field_varint(4, 2))
        + _field_bytes(11, _field_varint(1, 0) + _field_varint(2, 0)
                       + _field_varint(3, 1) + _field_varint(4, 2)))
    assert occ_multi.range.end_line == 1
    assert occ_multi.enclosing_range is not None

    with pytest.raises(scip_lookup.ScipError, match="no relative_path"):
        scip_lookup._read_document(scip_lookup.WireReader(_field_str(4, "python")))
    # occurrence emitted before the path field gets rebound
    doc_bytes = (_field_bytes(2, _occurrence("sym", 0, 0, 2, 1))
                 + _field_str(1, "src/a.ts") + _field_str(4, "python")
                 + _field_varint(9, 1))
    document = scip_lookup._read_document(scip_lookup.WireReader(doc_bytes))
    assert document.relative_path == "src/a.ts"
    assert document.occurrences[0].path == "src/a.ts"


def test_scip_index_lookup_branches_and_external_symbols(tmp_path):
    paths = write_fixture(tmp_path / "fixture")
    index, sha, _ = scip_lookup.load_scip(paths["scip"])
    assert index.lookup(source_sha=sha, symbol="Widget#render()", path="src/core.ts")[
        "symbols"][0]["references"] == []
    with pytest.raises(scip_lookup.ScipError, match="requires --symbol"):
        index.lookup(source_sha=sha)
    with pytest.raises(scip_lookup.ScipError, match="1-based"):
        index.navigate("src/core.ts", 0, sha)
    with pytest.raises(scip_lookup.ScipError, match="noncanonical"):
        index.lookup(source_sha=sha, path="../escape.ts")
    assert index.find_symbols("") == []
    assert index.find_symbols("MissingSymbol") == []
    assert set(index.find_symbols("render")) == {
        PKG + "src/`core.ts`/Widget#render().",
        PKG + "src/`contracts.ts`/Renderer#render().",
    }

    # symbol without definitions still resolves via occurrence map
    lookup = index.lookup(source_sha=sha, symbol=PKG + "src/`service.ts`/Service#run().")
    assert lookup["found"] is True

    # Build an index with an external symbol implementing an interface
    interface = PKG + "src/`contracts.ts`/Renderer#render()."
    external = scip_lookup.SymbolInfo(
        symbol="external/Impl#render().",
        display_name="render",
        kind=26,
        relationships=(scip_lookup.Relationship(
            symbol=interface, is_implementation=True),),
    )
    anon_doc = scip_lookup._read_document(scip_lookup.WireReader(
        _field_str(1, "src/anon.ts") + _field_bytes(2, _occurrence("", 0, 0, 1, 1))))
    augmented = scip_lookup.ScipIndex(
        metadata=index.metadata, documents=index.documents + [anon_doc],
        external_symbols=[external])
    caps = scip_lookup.inspect_capabilities(augmented, sha)
    assert caps["implementations"]["count"] >= 2
    blocks = augmented.lookup_symbol(interface, sha)["symbols"]
    assert any(item["symbol"] == "external/Impl#render()." for item in blocks[0]["implementations"])

    # lookup_file for path with no document and navigate with no hits
    assert index.lookup_file("src/missing.ts", sha)["found"] is False
    assert index.navigate("src/missing.ts", 1, sha)["found"] is False

    # metadata sidecar errors
    bad_meta = tmp_path / "bad.meta.json"
    bad_meta.write_text("{bad", encoding="utf-8")
    with pytest.raises(scip_lookup.ScipError, match="invalid SCIP metadata sidecar"):
        scip_lookup.load_scip(paths["scip"], meta_path=bad_meta)
    empty_meta = tmp_path / "empty.meta.json"
    empty_meta.write_text("{}", encoding="utf-8")
    with pytest.raises(scip_lookup.ScipError, match="source SHA binding is required"):
        scip_lookup.load_scip(paths["scip"], meta_path=empty_meta)
    index2, sha2, basis2 = scip_lookup.load_scip(
        paths["scip"], source_sha=sha, meta_path=empty_meta)
    assert sha2 == sha and basis2 == "argument"


def test_scip_dataset_validation_and_qualify_meta_sha(tmp_path):
    paths = write_fixture(tmp_path / "fixture")
    index, sha, basis = scip_lookup.load_scip(paths["scip"])
    bad_datasets = [
        None,
        {"schema": "wrong"},
        {"schema": scip_lookup.ANCHOR_DATASET_SCHEMA},
        {"schema": scip_lookup.ANCHOR_DATASET_SCHEMA, "queries": []},
        {"schema": scip_lookup.ANCHOR_DATASET_SCHEMA, "queries": ["bad"]},
        {"schema": scip_lookup.ANCHOR_DATASET_SCHEMA,
         "queries": [{"id": "q", "symbol": "Widget#render()", "expected": []}]},
        {"schema": scip_lookup.ANCHOR_DATASET_SCHEMA,
         "queries": [{"id": "q", "expected": [{"path": "src/core.ts", "line": 2}]}]},
        {"schema": scip_lookup.ANCHOR_DATASET_SCHEMA,
         "queries": [{"id": "q", "symbol": "Widget#render()",
                      "expected": [{"path": "src/core.ts"}]}]},
    ]
    for dataset in bad_datasets:
        with pytest.raises(scip_lookup.ScipError):
            scip_lookup.evaluate_anchor_dataset(index, dataset, sha)

    duplicate = {"schema": scip_lookup.ANCHOR_DATASET_SCHEMA, "queries": [
        {"id": "dup", "symbol": "Widget#render()",
         "expected": [{"path": "src/core.ts", "line": 2}]},
        {"id": "dup", "symbol": "Widget#render()",
         "expected": [{"path": "src/core.ts", "line": 2}]},
    ]}
    with pytest.raises(scip_lookup.ScipError, match="duplicate"):
        scip_lookup.evaluate_anchor_dataset(index, duplicate, sha)

    navigation_dataset = {
        "schema": scip_lookup.ANCHOR_DATASET_SCHEMA,
        "queries": [{
            "id": "nav", "path": "src/service.ts", "line": 6,
            "kinds": ["definitions", "references"],
            "expected": [{"path": "src/core.ts", "line": 2},
                         {"path": "src/service.ts", "line": 6}],
        }],
    }
    metrics = scip_lookup.evaluate_anchor_dataset(index, navigation_dataset, sha)
    assert metrics["matched"] == 2
    assert metrics["predicted"] == 2

    report = scip_lookup.qualify(
        index, sha, artifact_path=str(paths["scip"]), binding_basis=basis,
        meta_sha256="d" * 64)
    assert report["artifact"]["meta_sha256"] == "d" * 64

    with pytest.raises(ValueError, match="unknown exception class"):
        scip_lookup._exception_receipt(
            class_id="EX-99", root_cause="x", source_sha=sha,
            evidence_reference="e", failed_gate="g")

    with pytest.raises(scip_lookup.ScipError, match="cannot read anchor dataset"):
        scip_lookup._load_dataset(tmp_path / "missing.json")
    assert scip_lookup._load_dataset(None) is None


def test_scip_cli_main_in_process(tmp_path, capsys):
    fixture = write_fixture(tmp_path / "fixture")
    scip_path = str(fixture["scip"])
    dataset = str(fixture["dataset"])

    assert scip_lookup.main(["capabilities"]) == 0
    caps = json.loads(capsys.readouterr().out)
    assert caps["schema"] == scip_lookup.CAPABILITIES_SCHEMA

    assert scip_lookup.main([
        "lookup", "--scip", scip_path, "--symbol", "Widget#render()"]) == 0
    lookup = json.loads(capsys.readouterr().out)
    assert lookup["found"] is True
    assert lookup["source_sha"] == SHA

    assert scip_lookup.main([
        "lookup", "--scip", scip_path, "--symbol", "Widget#render()",
        "--dataset", dataset]) == 0
    assert json.loads(capsys.readouterr().out)["metrics"]["matched"] == 11

    assert scip_lookup.main([
        "lookup", "--scip", scip_path, "--navigate", "src/service.ts:6"]) == 0
    assert json.loads(capsys.readouterr().out)["found"] is True

    assert scip_lookup.main([
        "lookup", "--scip", scip_path, "--file", "src/index.ts"]) == 0
    assert json.loads(capsys.readouterr().out)["found"] is True

    assert scip_lookup.main([
        "lookup", "--scip", scip_path, "--navigate", "bad"]) == 2
    error = json.loads(capsys.readouterr().err)
    assert error["decision"] == scip_lookup.DECISION_NOT_QUALIFIED
    assert "--navigate expects PATH:LINE" in error["error"]

    assert scip_lookup.main(["lookup", "--scip", scip_path]) == 2
    error = json.loads(capsys.readouterr().err)
    assert "lookup requires --symbol" in error["error"]

    assert scip_lookup.main([
        "verify", "--scip", scip_path, "--dataset", dataset]) == 0
    verify = json.loads(capsys.readouterr().out)
    assert verify["decision"] == scip_lookup.DECISION_QUALIFIED

    # missing SHA error classified as EX-04
    no_sidecar = write_fixture(tmp_path / "nosidecar", with_sidecar=False)
    assert scip_lookup.main(["verify", "--scip", str(no_sidecar["scip"])]) == 2
    error = json.loads(capsys.readouterr().err)
    assert error["exception"]["exception_id"] == "EX-04"

    # noncanonical path error classified as EX-07 (lookup uses strict paths)
    bad = write_fixture(tmp_path / "badpath",
                        scip_bytes=build_tiny_scip(noncanonical_path="src/../escape.ts"))
    assert scip_lookup.main([
        "lookup", "--scip", str(bad["scip"]), "--symbol", "Widget#render()"]) == 2
    error = json.loads(capsys.readouterr().err)
    assert error["exception"]["exception_id"] == "EX-07"
    # verify relaxes path strictness and reports the qualification failure
    assert scip_lookup.main(["verify", "--scip", str(bad["scip"])]) == 1
    verify_bad = json.loads(capsys.readouterr().out)
    assert verify_bad["decision"] == scip_lookup.DECISION_NOT_QUALIFIED
    assert verify_bad["exception"]["exception_id"] == "EX-07"

    bad_dataset = tmp_path / "bad-dataset.json"
    bad_dataset.write_text("{bad", encoding="utf-8")
    assert scip_lookup.main([
        "verify", "--scip", scip_path, "--dataset", str(bad_dataset)]) == 2
    assert "cannot read anchor dataset" in json.loads(capsys.readouterr().err)["error"]


