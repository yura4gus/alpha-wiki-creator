from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile

import pytest

from scripts import openflowkit_pilot as pilot
from scripts import scip_lookup
from tests.scip_fixture import SOURCE_SHA, write_fixture

SHA = SOURCE_SHA
SNAPSHOT_FILES = {
    "src/contracts.ts": "interface Renderer { render(): void }\n",
    "src/core.ts": "class Widget implements Renderer {\n  render(): void {}\n}\n",
    "src/service.ts": "import Widget from './core';\nclass Service {\n  run() {}\n}\n",
    "src/index.ts": "import Service from './service';\nfunction createService() {}\n",
}


def _tar_bytes(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, content in files.items():
            data = content.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def install_fake_tools(monkeypatch, repo: Path, sha: str, *,
                       drift_result: bool = False,
                       snapshot_files: dict[str, str] | None = None):
    events = []
    files = SNAPSHOT_FILES if snapshot_files is None else snapshot_files

    def fake_run(*args, allow_drift=False):
        events.append(("run", list(args)))
        if args[0] != "git":
            raise AssertionError(f"unexpected subprocess {args}")
        git_args = list(args[3:])
        stdout = ""
        returncode = 0
        if git_args[:2] == ["rev-parse", "--show-toplevel"]:
            stdout = str(repo.resolve())
        elif git_args == ["rev-parse", "HEAD"]:
            stdout = sha
        elif git_args[:2] == ["status", "--porcelain"]:
            stdout = ""
        elif git_args[:3] == ["rev-parse", "--path-format=absolute", "--git-common-dir"]:
            stdout = str(repo.resolve() / ".git")
        elif git_args[0] == "archive":
            output = next(item.split("=", 1)[1] for item in git_args if item.startswith("--output="))
            Path(output).write_bytes(_tar_bytes(files))
        elif git_args[-1] == sha:
            stdout = sha
        else:
            raise AssertionError(f"unexpected git call {git_args}")
        return subprocess.CompletedProcess(args, returncode, stdout + ("\n" if stdout else ""), "")

    def fake_ofk(*args, allow_drift=False):
        events.append(("ofk", list(args)))
        command = args[0]
        if command == "--version":
            return subprocess.CompletedProcess(args, 0, "openflowkit 0.3.0\n", "")
        if command == "discover":
            out = Path(args[args.index("--out") + 1])
            out.write_text(
                "%% ofk 1\narchitecture\n"
                "// discovered by openflowkit — 1 units, 0 relations, 1 evidence lines\n"
                "model {\n  system fixture {\n    container alpha-fixture\n  }\n}\n"
                "views {\n  view container of fixture\n}\n")
            return subprocess.CompletedProcess(args, 0, f"wrote {out}\n", "")
        if command == "map":
            html = Path(args[args.index("--html") + 1])
            html.write_text("<html>map</html>\n")
            return subprocess.CompletedProcess(args, 0, "mapped\n", "")
        if command == "drift":
            report = {
                "model": args[2],
                "units": 2 if drift_result else 1,
                "checked": 2,
                "drift": drift_result,
                "missing": [{"id": "drift-fixture", "name": "drift-fixture",
                             "evidence": [{"file": "compose.yaml", "line": 4,
                                           "text": "drift-fixture:"}]}] if drift_result else [],
                "undrawn": [],
                "changed": [],
            }
            return subprocess.CompletedProcess(
                args, 1 if drift_result else 0, json.dumps(report), "")
        if command == "build":
            out = Path(args[args.index("--out") + 1])
            out.mkdir(parents=True, exist_ok=True)
            (out / "index.html").write_text("<html>canvas</html>\n")
            return subprocess.CompletedProcess(args, 0, "built\n", "")
        return subprocess.CompletedProcess(args, 0, "ok\n", "")

    monkeypatch.setattr(pilot, "run", fake_run)
    monkeypatch.setattr(pilot, "ofk", fake_ofk)
    return events


def run_pilot(monkeypatch, argv: list[str]) -> int:
    monkeypatch.setattr(sys, "argv", ["openflowkit_pilot.py", *argv])
    return pilot.main()


def make_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    return repo


def report_for(out: Path) -> dict:
    return json.loads((out / "report.json").read_text())


def test_scip_extension_is_additive_and_keeps_model_canvas_drift_contract(
        tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    fixture = write_fixture(tmp_path / "scip", source_sha=SHA)
    baseline_out = tmp_path / "baseline"
    events = install_fake_tools(monkeypatch, repo, SHA)
    assert run_pilot(monkeypatch, [str(repo), "--sha", SHA, "--out", str(baseline_out)]) == 0
    baseline_report = report_for(baseline_out)
    baseline_events = list(events)
    baseline_model = (baseline_out / "discovery.ofk").read_bytes()
    baseline_files = sorted(path.name for path in baseline_out.iterdir())
    assert "scip" not in baseline_report
    assert set(baseline_report) == {
        "result", "kind", "source", "baseline_sha", "model_sha256",
        "tool", "drift", "next_action"}
    assert baseline_report["result"] == "PASS"
    assert (baseline_out / "canvas-site" / "index.html").is_file()
    assert (baseline_out / "repo-map.html").is_file()
    assert any(kind == "ofk" and args[0] == "build" for kind, args in baseline_events)

    scip_out = tmp_path / "scip-out"
    events.clear()
    assert run_pilot(monkeypatch, [
        str(repo), "--sha", SHA, "--out", str(scip_out),
        "--scip", str(fixture["scip"]),
        "--scip-max-references", "0",
        "--scip-critical-anchors", str(fixture["dataset"]),
    ]) == 0
    scip_report = report_for(scip_out)
    assert set(scip_report) == set(baseline_report) | {"scip"}
    for key in ("result", "kind", "baseline_sha", "model_sha256", "tool", "next_action"):
        assert scip_report[key] == baseline_report[key], key
    assert scip_report["source"] == baseline_report["source"]
    assert (scip_out / "discovery.ofk").read_bytes() == baseline_model
    scip_files = sorted(path.name for path in scip_out.iterdir())
    assert sorted(set(scip_files) - {"scip-references.json"}) == baseline_files
    assert (scip_out / "canvas-site" / "index.html").is_file()

    def command_shape(records):
        return [args[0] for kind, args in records if kind == "ofk"]
    assert command_shape(events) == command_shape(baseline_events)

    scip = scip_report["scip"]
    assert scip["decision"] == "NATIVE_SCIP_QUALIFIED"
    assert scip["source_sha"] == SHA
    assert scip["provenance"] == "scip"
    assert scip["limitations"]["full_call_graph"] is False
    assert scip["metrics"]["recall"] >= 0.95
    assert scip["metrics"]["precision"] >= 0.90
    assert scip["references"]
    references_bytes = (scip_out / "scip-references.json").read_bytes()
    assert scip["references_sha256"] == hashlib.sha256(references_bytes).hexdigest()
    references_doc = json.loads(references_bytes)
    assert references_doc["schema"] == "alpha-wiki.openflowkit-scip-references/v1"
    for reference in scip["references"]:
        assert reference["provenance"] == "scip"
        assert reference["source_sha"] == SHA
        assert reference["artifact_sha256"] == scip["artifact"]["sha256"]
    assert references_doc["references"] == scip["references"]
    assert any(ref["path"] == "src/core.ts" and ref["line"] == 2
               for ref in scip["references"])


def test_pilot_scip_drift_baseline_remains_compatible(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    fixture = write_fixture(tmp_path / "scip", source_sha=SHA)
    baseline_out = tmp_path / "baseline"
    install_fake_tools(monkeypatch, repo, SHA)
    assert run_pilot(monkeypatch, [str(repo), "--sha", SHA, "--out", str(baseline_out)]) == 0
    baseline_hash = hashlib.sha256((baseline_out / "report.json").read_bytes()).hexdigest()

    drift_out = tmp_path / "drift"
    events = install_fake_tools(monkeypatch, repo, SHA, drift_result=True)
    rc = run_pilot(monkeypatch, [
        str(repo), "--sha", SHA, "--out", str(drift_out),
        "--baseline", str(baseline_out / "report.json"),
        "--scip", str(fixture["scip"]),
        "--scip-symbol", "Widget#render()",
    ])
    assert rc == 1
    report = report_for(drift_out)
    assert report["result"] == "DRIFT"
    assert report["kind"] == "repo-drift"
    assert report["baseline_sha"] == SHA
    assert report["scip"]["decision"] == "NATIVE_SCIP_QUALIFIED"
    assert [args[0] for kind, args in events if kind == "ofk"] == ["--version", "drift"]
    assert not (drift_out / "canvas-site").exists()
    assert {ref["path"] for ref in report["scip"]["references"]} == {
        "src/core.ts", "src/service.ts"}
    assert hashlib.sha256((baseline_out / "report.json").read_bytes()).hexdigest() == baseline_hash


def test_pilot_scip_rejects_stale_sidecar_and_missing_snapshot_path(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    stale = write_fixture(tmp_path / "stale", source_sha="f" * 40)
    install_fake_tools(monkeypatch, repo, SHA)
    out = tmp_path / "stale-out"
    assert run_pilot(monkeypatch, [
        str(repo), "--sha", SHA, "--out", str(out), "--scip", str(stale["scip"])
    ]) == 2
    failure = report_for(out)
    assert failure["result"] == "UNKNOWN"
    assert "does not match" in failure["diagnostic"]

    fixture = write_fixture(tmp_path / "good", source_sha=SHA)
    out2 = tmp_path / "missing-out"
    install_fake_tools(monkeypatch, repo, SHA,
                       snapshot_files={"src/core.ts": "class Widget {}\n"})
    assert run_pilot(monkeypatch, [
        str(repo), "--sha", SHA, "--out", str(out2), "--scip", str(fixture["scip"])
    ]) == 2
    failure2 = report_for(out2)
    assert failure2["result"] == "UNKNOWN"
    assert "not in the pinned snapshot" in failure2["diagnostic"]


def test_build_scip_extension_selection_truncation_and_no_model_mutation(tmp_path):
    paths = write_fixture(tmp_path / "scip")
    index, source_sha, basis = scip_lookup.load_scip(paths["scip"])
    out = tmp_path / "out"
    out.mkdir()
    model = out / "discovery.ofk"
    model.write_text("%% ofk 1\narchitecture\ntitle: untouched\n")
    before = model.read_bytes()
    extension = pilot.build_scip_extension(
        index, source_sha=source_sha, artifact_path=paths["scip"],
        binding_basis=basis, out=out, max_references=2)
    assert model.read_bytes() == before
    assert sorted(path.name for path in out.iterdir()) == [
        "discovery.ofk", "scip-references.json"]
    assert extension["reference_count"] == 2
    assert extension["total_references"] == 15
    assert extension["references_truncated"] is True
    assert extension["unmatched_symbols"] == []
    references_doc = json.loads((out / "scip-references.json").read_text())
    assert references_doc["selection"] == {
        "symbols": [], "unmatched_symbols": [], "max_references": 2,
        "total": 15, "selected": 2, "truncated": True}
    assert len(extension["references"]) == 2
    assert all(ref["provenance"] == "scip" and ref["source_sha"] == source_sha
               for ref in extension["references"])
    assert extension["references_sha256"] == hashlib.sha256(
        (out / "scip-references.json").read_bytes()).hexdigest()

    out2 = tmp_path / "filtered"
    out2.mkdir()
    filtered = pilot.build_scip_extension(
        index, source_sha=source_sha, artifact_path=paths["scip"],
        binding_basis=basis, out=out2,
        symbols=["Widget#render()", "MissingSymbol#"], max_references=0)
    assert filtered["unmatched_symbols"] == ["MissingSymbol#"]
    assert filtered["total_references"] == 2
    assert {(ref["path"], ref["line"]) for ref in filtered["references"]} == {
        ("src/core.ts", 2), ("src/service.ts", 6)}

    out3 = tmp_path / "implementations"
    out3.mkdir()
    implemented = pilot.build_scip_extension(
        index, source_sha=source_sha, artifact_path=paths["scip"],
        binding_basis=basis, out=out3,
        symbols=["Renderer#render()"])
    assert {(ref["path"], ref["line"]) for ref in implemented["references"]} == {
        ("src/contracts.ts", 2), ("src/core.ts", 2)}

    with pytest.raises(ValueError, match="cannot be negative"):
        pilot.build_scip_extension(
            index, source_sha=source_sha, artifact_path=paths["scip"],
            binding_basis=basis, out=out, max_references=-1)
