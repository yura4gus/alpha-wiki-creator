from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from scripts import scip_lookup
from tests.scip_fixture import (
    CRITICAL_ANCHORS,
    SOURCE_SHA,
    build_tiny_scip,
    write_fixture,
)

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def loaded(tmp_path):
    paths = write_fixture(tmp_path / "scip")
    index, source_sha, basis = scip_lookup.load_scip(paths["scip"])
    return paths, index, source_sha, basis


def test_direct_scip_lookup_covers_symbol_operations_and_binding(loaded, tmp_path):
    paths, index, source_sha, basis = loaded
    assert basis == "sidecar" and source_sha == SOURCE_SHA
    assert index.metadata.tool_name == "scip-typescript"
    assert index.metadata.tool_version == "0.6.2"
    assert [doc.relative_path for doc in index.documents] == [
        "src/contracts.ts", "src/core.ts", "src/service.ts", "src/index.ts"]

    render = index.lookup(source_sha=source_sha, symbol="Widget#render()")
    assert render["found"] is True
    block = render["symbols"][0]
    assert block["symbol"].endswith("/Widget#render().")
    assert block["kind"] == "Method"
    assert [(a["path"], a["line"]) for a in block["definitions"]] == [
        ("src/core.ts", 2)]
    assert [(a["path"], a["line"]) for a in block["references"]] == [
        ("src/service.ts", 6)]
    assert render["limitations"]["full_call_graph"] is False
    assert "does not prove" in render["limitations"]["note"]
    for anchor in block["definitions"] + block["references"]:
        assert anchor["provenance"] == "scip"
        assert anchor["source_sha"] == source_sha
        assert anchor["artifact_sha256"] == index.artifact_sha256

    interface = index.lookup(source_sha=source_sha, symbol="Renderer#render()")
    implementations = interface["symbols"][0]["implementations"]
    assert [item["symbol"] for item in implementations] == [block["symbol"]]
    assert implementations[0]["definitions"][0]["path"] == "src/core.ts"
    assert implementations[0]["definitions"][0]["line"] == 2
    assert implementations[0]["relationships"][0]["is_implementation"] is True

    widget = index.lookup(source_sha=source_sha, symbol="Widget#")
    widget_block = widget["symbols"][0]
    assert [(a["path"], a["line"], a["is_import"])
            for a in widget_block["imports"]] == [("src/service.ts", 1, True)]
    assert {(a["path"], a["line"]) for a in widget_block["references"]} == {
        ("src/service.ts", 1), ("src/index.ts", 4)}
    assert widget_block["cross_file"] is True

    load_ref = index.lookup(source_sha=source_sha, symbol="Widget#load()")
    assert [(a["path"], a["line"]) for a in load_ref["symbols"][0]["references"]] == [
        ("src/service.ts", 8)]  # typed single_line_range occurrence

    navigation = index.lookup(source_sha=source_sha,
                              path="src/service.ts", line=6)
    assert navigation["found"] is True
    hit = navigation["navigations"][0]
    assert hit["from"]["provenance"] == "scip"
    assert hit["from"]["source_sha"] == source_sha
    assert hit["cross_file"] is True
    assert [(d["path"], d["line"]) for d in hit["definitions"]] == [
        ("src/core.ts", 2)]

    file_lookup = index.lookup(source_sha=source_sha, path="src/index.ts")
    assert file_lookup["found"] is True
    assert all(anchor["source_sha"] == source_sha
               and anchor["provenance"] == "scip"
               for anchor in file_lookup["anchors"])


def test_qualification_verifies_capabilities_and_critical_anchor_metrics(loaded):
    paths, index, source_sha, basis = loaded
    report = scip_lookup.qualify(
        index, source_sha, artifact_path=str(paths["scip"]),
        binding_basis=basis, dataset=CRITICAL_ANCHORS)
    assert report["decision"] == "NATIVE_SCIP_QUALIFIED"
    assert report["exception"] is None
    assert report["spannercg"] == {
        "required": False, "used": False, "status": "OPTIONAL_NOT_REQUIRED"}
    for name in ("definitions", "symbol_identity", "references",
                 "implementations", "imports", "cross_file_navigation",
                 "canonical_source_paths"):
        assert report["capabilities"][name]["available"] is True, name
        assert report["capabilities"][name]["count"] > 0, name
    assert report["capabilities"]["full_call_graph"]["available"] is False
    assert report["limitations"]["full_call_graph"] is False
    metrics = report["metrics"]
    assert metrics["expected"] == 11 and metrics["matched"] == 11
    assert metrics["recall"] >= 0.95
    assert metrics["precision"] >= 0.90
    assert metrics["pass"] is True
    assert report["source_sha"] == source_sha
    assert report["artifact"]["sha256"] == index.artifact_sha256
    assert report["gates"]["no_cloud_graph"] is True


def test_missing_sha_or_sidecar_mismatch_fails_closed(tmp_path):
    paths = write_fixture(tmp_path / "scip", with_sidecar=False)
    with pytest.raises(scip_lookup.ScipError, match="source SHA binding is required"):
        scip_lookup.load_scip(paths["scip"])
    index, source_sha, basis = scip_lookup.load_scip(
        paths["scip"], source_sha=SOURCE_SHA)
    assert basis == "argument" and source_sha == SOURCE_SHA
    meta = tmp_path / "scip" / "tiny.scip.meta.json"
    meta.write_text(json.dumps({"sourceSha": "f" * 40}))
    with pytest.raises(scip_lookup.ScipError, match="does not match"):
        scip_lookup.load_scip(paths["scip"], source_sha=SOURCE_SHA)
    with pytest.raises(scip_lookup.ScipError, match="source SHA must be"):
        scip_lookup.validate_source_sha("not-a-sha")
    with pytest.raises(scip_lookup.ScipError, match="source SHA must be"):
        index.lookup(source_sha="short", symbol="Widget#")


def test_noncanonical_paths_and_missing_capabilities_fail_qualification(tmp_path):
    bad_path = "src/../escape.ts"
    paths = write_fixture(tmp_path / "badpath",
                          scip_bytes=build_tiny_scip(noncanonical_path=bad_path))
    with pytest.raises(scip_lookup.ScipError, match="noncanonical SCIP source path"):
        scip_lookup.load_scip(paths["scip"], source_sha=SOURCE_SHA)
    index, source_sha, basis = scip_lookup.load_scip(
        paths["scip"], source_sha=SOURCE_SHA, strict_paths=False)
    report = scip_lookup.qualify(index, source_sha, artifact_path=str(paths["scip"]),
                                 binding_basis=basis)
    assert report["decision"] == "NATIVE_SCIP_NOT_QUALIFIED"
    assert report["capabilities"]["canonical_source_paths"]["available"] is False
    assert report["capabilities"]["canonical_source_paths"]["invalid_paths"] == [bad_path]
    assert report["exception"]["exception_class"] == "EX-07 INTEGRITY_VIOLATION"
    assert report["exception"]["exception_id"] == "EX-07"
    assert report["exception"]["disposition"] == "BLOCK"

    partial = write_fixture(tmp_path / "partial",
                            scip_bytes=build_tiny_scip(imports=False,
                                                       implementations=False))
    index2, sha2, basis2 = scip_lookup.load_scip(partial["scip"])
    report2 = scip_lookup.qualify(index2, sha2, artifact_path=str(partial["scip"]),
                                  binding_basis=basis2)
    assert report2["decision"] == "NATIVE_SCIP_NOT_QUALIFIED"
    assert report2["capabilities"]["imports"]["available"] is False
    assert report2["capabilities"]["implementations"]["available"] is False
    assert report2["exception"]["exception_class"] == "EX-06 VERIFICATION_FAILED"
    for field in ("task_id", "run_id", "component", "exact_sha", "failed_gate",
                  "root_cause", "evidence_reference", "impact",
                  "retry_eligibility", "fallback", "owner_action",
                  "resolution_criteria", "expiration_review_point",
                  "disposition"):
        assert report2["exception"][field], field

    bad_dataset = json.loads(json.dumps(CRITICAL_ANCHORS))
    bad_dataset["queries"][0]["expected"].append({"path": "src/unknown.ts", "line": 9})
    index3, sha3, basis3 = scip_lookup.load_scip(loaded_path(tmp_path))
    report3 = scip_lookup.qualify(index3, sha3, artifact_path="fixture",
                                  binding_basis=basis3, dataset=bad_dataset)
    assert report3["metrics"]["recall"] < 0.95
    assert report3["decision"] == "NATIVE_SCIP_NOT_QUALIFIED"
    assert report3["exception"]["failed_gate"] == "critical_anchor_metrics"


def loaded_path(tmp_path):
    paths = write_fixture(tmp_path / "good")
    return paths["scip"]


def test_malformed_and_empty_scip_artifacts_raise(tmp_path):
    with pytest.raises(scip_lookup.ScipError, match="empty"):
        scip_lookup.ScipIndex.parse(b"")
    with pytest.raises(scip_lookup.ScipError):
        scip_lookup.ScipIndex.parse(b"\x80" * 20)
    with pytest.raises(scip_lookup.ScipError):
        scip_lookup.ScipIndex.parse(b"\x0a\x05abc")
    path = tmp_path / "missing.scip"
    with pytest.raises(scip_lookup.ScipError, match="cannot read"):
        scip_lookup.ScipIndex.from_file(path)


def test_scip_cli_lookup_verify_and_capabilities(tmp_path):
    paths = write_fixture(tmp_path / "fixture")
    lookup = subprocess.run(
        [sys.executable, str(ROOT / "scripts/scip_lookup.py"), "lookup",
         "--scip", str(paths["scip"]), "--symbol", "Widget#render()"],
        text=True, capture_output=True, check=True)
    result = json.loads(lookup.stdout)
    assert result["found"] is True
    assert result["source_sha"] == SOURCE_SHA
    assert result["symbols"][0]["definitions"][0]["provenance"] == "scip"

    verify = subprocess.run(
        [sys.executable, str(ROOT / "scripts/scip_lookup.py"), "verify",
         "--scip", str(paths["scip"]), "--dataset", str(paths["dataset"])],
        text=True, capture_output=True)
    assert verify.returncode == 0, verify.stderr
    report = json.loads(verify.stdout)
    assert report["decision"] == "NATIVE_SCIP_QUALIFIED"
    assert report["metrics"]["recall"] >= 0.95
    assert report["metrics"]["precision"] >= 0.90

    caps = subprocess.run(
        [sys.executable, str(ROOT / "scripts/scip_lookup.py"), "capabilities"],
        text=True, capture_output=True, check=True)
    capabilities = json.loads(caps.stdout)
    assert capabilities["framework_required"] is False
    assert capabilities["new_database_required"] is False
    assert capabilities["new_memory_system"] is False
    assert capabilities["mandatory_cloud_graph_database"] is False
    available = capabilities["available_without_new_framework"]
    assert available["scip"]["cloud_required"] is False
    assert available["scip"]["call_graph_claim"] is False
    assert available["spannercg"]["required"] is False
