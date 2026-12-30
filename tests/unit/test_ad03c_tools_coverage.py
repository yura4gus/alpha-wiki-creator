"""AD-03C tools coverage: defensive branches, CLI failures and direct-script fallbacks.

These tests execute behavior that was previously protected by
``# pragma: no cover`` directives in tools owned by AD-03C.  Direct-script
fallbacks are exercised in-process with ``runpy`` while package imports are
selectively blocked, so coverage records the fallback imports without relying
on subprocess coverage collection.
"""

from __future__ import annotations

import builtins
import json
import runpy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = ROOT / "tools"
OBSERVED_AT = "2026-12-30T00:00:00Z"


def _load_direct_module_without_tools(monkeypatch, module_name: str) -> dict[str, object]:
    """Execute ``tools/<module_name>`` as a direct script while blocking ``tools.*`` imports."""
    path = TOOLS_DIR / module_name
    monkeypatch.syspath_prepend(str(TOOLS_DIR))
    real_import = builtins.__import__

    def blocked_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level == 0 and (name == "tools" or name.startswith("tools.")):
            raise ImportError(f"simulated direct-script execution without {name}")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", blocked_import)
    return runpy.run_path(str(path), run_name=f"_ad03c_{path.stem}")


def test_architecture_governance_invalid_yaml_profile_raises_profile_error(tmp_path, monkeypatch):
    from tools import architecture_governance as ag

    profile_path = tmp_path / "profile.yaml"
    profile_path.write_text("profile: [broken\n", encoding="utf-8")

    class BrokenYaml:
        @staticmethod
        def safe_load(text: str):
            raise RuntimeError("simulated YAML parser failure")

    monkeypatch.setattr(ag.importlib, "import_module", lambda name: BrokenYaml())

    with pytest.raises(ag.ProfileError, match="invalid YAML profile: simulated YAML parser failure") as excinfo:
        ag.load_profile(profile_path)
    assert isinstance(excinfo.value.__cause__, RuntimeError)


def test_data_boundaries_replay_unexpected_exception_is_recorded_and_redacted(tmp_path, monkeypatch):
    from tools import data_boundaries as db

    def synthetic_failure(*args, **kwargs):
        raise RuntimeError("synthetic replay failure password=hunter2")

    monkeypatch.setattr(db.shutil, "which", lambda name: f"/imaginary/{name}")
    monkeypatch.setattr(db.subprocess, "run", synthetic_failure)

    result = db.replay_disposable(ROOT, temp_root=tmp_path)

    assert result["status"] == "FAIL"
    assert result["cleanup_removed"] is True
    assert list(tmp_path.glob("advpg-*")) == []
    violations = [item for item in result["violations"] if item["code"] == "REPLAY_UNEXPECTED_ERROR"]
    assert len(violations) == 1
    assert violations[0]["check"] == "replay.disposable_cluster"
    assert violations[0]["message"] == "RuntimeError: synthetic replay failure password=[REDACTED]"
    cleanup = next(check for check in result["checks"] if check["id"] == "replay.cleanup")
    assert cleanup["status"] == "PASS"


def test_doctor_graph_refresh_exception_reports_failed_check(tmp_path, monkeypatch):
    from tools import doctor

    wiki_dir = tmp_path / "wiki"
    wiki_dir.mkdir()
    (wiki_dir / "index.md").write_text("# Index\n", encoding="utf-8")
    (wiki_dir / "log.md").write_text("# Log\n", encoding="utf-8")

    def broken_rebuild(_wiki_dir):
        raise RuntimeError("synthetic graph rebuild failure")

    monkeypatch.setattr(doctor, "rebuild_edges", broken_rebuild)

    checks = doctor._check_wiki(tmp_path, wiki_dir, refresh=True, platform="claude")

    graph_check = next(check for check in checks if check.name == "graph refresh")
    assert graph_check.status == doctor.FAIL
    assert graph_check.message == "graph rebuild failed: synthetic graph rebuild failure"


def test_governance_store_direct_script_import_fallback(monkeypatch):
    namespace = _load_direct_module_without_tools(monkeypatch, "governance_store.py")

    assert callable(namespace["canonical_json"])
    assert callable(namespace["sha256_text"])
    assert namespace["SCHEMA"] == "alphadev.governance-telemetry/1"
    assert namespace["PROJECTOR_NAME"] == "governance_telemetry"
    assert namespace["_governance_data"].__name__ == "governance_data"


def test_governance_store_parse_metric_numeric_invalid_value_returns_none():
    from tools import governance_store as gs

    assert gs._parse_metric_numeric("not-a-number", "count") is None
    assert gs._parse_metric_numeric("12", "count") == 12
    assert gs._parse_metric_numeric("12.5", "percent") == 12.5


def test_platform_assemble_direct_script_import_fallbacks(monkeypatch):
    namespace = _load_direct_module_without_tools(monkeypatch, "platform_assemble.py")

    assert namespace["MANIFEST_SCHEMA"] == "alphadev.platform-candidate-manifest/1"
    assert namespace["rb"].__name__ == "release_bom"
    assert namespace["rxt"].__name__ == "repo_extraction"
    assert callable(namespace["_canonical_json_bytes"])
    assert callable(namespace["_file_sha256"])


def test_release_bom_direct_script_import_fallback(monkeypatch):
    namespace = _load_direct_module_without_tools(monkeypatch, "release_bom.py")

    assert callable(namespace["_canonical_json_bytes"])
    assert callable(namespace["_file_sha256"])
    assert namespace["SUPPORTED_CONTRACT_MAJOR"] == 1
    assert namespace["SUPPORTED_DATABASE_REVISIONS"] == (2,)
    assert namespace["CompatibilityPolicy"].__name__ == "CompatibilityPolicy"


def test_release_bom_yaml_unavailable_raises_bom_input_error(monkeypatch):
    from tools import release_bom as rb

    monkeypatch.setitem(sys.modules, "yaml", None)

    with pytest.raises(rb.BomInputError) as excinfo:
        rb._parse_yaml_with_duplicates("services: []\n")

    assert excinfo.value.code == "YAML_UNAVAILABLE"
    assert "PyYAML is not available (ModuleNotFoundError)" in excinfo.value.message
    assert isinstance(excinfo.value.__cause__, ImportError)


def test_service_topology_unknown_service_derivation_branch(tmp_path):
    from tools import service_topology as st

    (tmp_path / "present.txt").write_text("ok\n", encoding="utf-8")
    service = {"id": "unlisted-service", "source_paths": ["present.txt"]}
    facts = {
        "runtime": {},
        "xplan": {},
        "sql": {},
        "release": {},
        "qualification": {"governance_qual_present": False},
        "git": {},
        "contracts": {"invalid": []},
        "observed_at": OBSERVED_AT,
    }

    profile = st._derive_service_profile(service, facts, tmp_path)

    assert profile["static"] == "PASS"
    assert profile["local_integration"] == "NOT_RUN"
    assert profile["live_integration"] == "NOT_RUN"
    assert profile["end_to_end"] == "NOT_RUN"
    assert profile["runtime"]["readiness"] == "UNKNOWN"
    assert profile["runtime"]["health"] == "UNKNOWN"
    assert "No derivation branch for service; remains UNKNOWN/NOT_RUN." in profile["notes"]


def test_service_topology_cli_unexpected_error_returns_2(tmp_path, monkeypatch, capsys):
    from tools import service_topology as st

    def broken_collect(*args, **kwargs):
        raise RuntimeError("synthetic topology failure")

    monkeypatch.setattr(st, "collect_service_connectivity", broken_collect)

    rc = st.main(["collect", "--repo-root", str(tmp_path), "--max-age-seconds", "0"])

    assert rc == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error: synthetic topology failure" in captured.err


def test_solid_governance_cli_unexpected_error_returns_2_with_json(monkeypatch, capsys):
    from tools import solid_governance as sg

    def broken_load_policy(*args, **kwargs):
        raise RuntimeError("synthetic solid governance failure")

    monkeypatch.setattr(sg, "load_policy", broken_load_policy)

    rc = sg.main(["list-profiles"])

    assert rc == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    payload = json.loads(captured.err)
    assert payload == {
        "schema": sg.SCHEMA_POLICY,
        "status": "ERROR",
        "error": "RuntimeError",
        "message": "synthetic solid governance failure",
    }


def test_xplan_reconcile_direct_script_import_fallback(monkeypatch):
    namespace = _load_direct_module_without_tools(monkeypatch, "xplan_reconcile.py")

    assert callable(namespace["canonical_json"])
    assert callable(namespace["sha256_bytes"])
    assert callable(namespace["sha256_text"])
    assert namespace["RECONCILIATION_SCHEMA"] == "alphadev.xplan-reconciliation/1"
