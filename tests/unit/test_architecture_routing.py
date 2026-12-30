from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from scripts import architecture_routing as routing
from scripts import scip_lookup
from tests.scip_fixture import SOURCE_SHA, write_fixture

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def workspace(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.py").write_text("def hello():\n    return 'greet'\n")
    (root / "src" / "b.py").write_text("known file without query hit\n")
    (root / "wiki" / "graph").mkdir(parents=True)
    (root / "wiki" / "graph" / "context_brief.md").write_text("# context brief\n")
    (root / "AGENTS.md").write_text("# agents contract\n")
    (root / "docs").mkdir()
    (root / "docs" / "requirements.md").write_text("# requirement\n")
    (root / "docs" / "ADR-001.md").write_text("# decision\n")
    paths = write_fixture(tmp_path / "scip")
    index, sha, _ = scip_lookup.load_scip(paths["scip"])
    report = root / "openflowkit-report.json"
    report.write_text(json.dumps({
        "kind": "repo-observed",
        "result": "PASS",
        "source": {"sha": sha},
        "model_sha256": "b" * 64,
        "tool": "openflowkit 0.3.0",
    }, indent=2) + "\n")
    return {"root": root, "paths": paths, "index": index, "sha": sha,
            "report": report}


class ProviderSpy:
    def __init__(self, *, available=True, result=None, error=None):
        self.available_value = available
        self.result = result
        self.error = error
        self.available_calls = 0
        self.query_calls = 0

    def available(self):
        self.available_calls += 1
        return self.available_value

    def query(self, query, *, source_sha):
        self.query_calls += 1
        if self.error is not None:
            raise self.error
        if self.result is not None:
            return self.result
        return {"references": [{
            "path": "src/service.ts",
            "line": 6,
            "symbol": "Widget#render()",
            "source_sha": source_sha,
        }], "query": query}


class ExplodingScip:
    def lookup(self, **kwargs):
        raise AssertionError("FAST must not touch SCIP")


def deep_task(**extra):
    task = {
        "mode": "deep",
        "symbol": "Widget#render()",
        "needs_dependencies": True,
        "requirements": ["docs/requirements.md"],
        "adrs": ["docs/ADR-001.md"],
    }
    task.update(extra)
    return task


def test_fast_route_uses_native_search_with_zero_graph_calls(workspace):
    provider = ProviderSpy()
    receipt = routing.execute_route(
        {"mode": "fast", "query": "greet",
         "files": ["src/a.py", "src/b.py"]},
        source_sha=workspace["sha"], repo_root=workspace["root"],
        scip_index=ExplodingScip(), alpha_wiki_root=workspace["root"],
        openflowkit_report=workspace["report"], provider=provider)
    assert receipt["mode"] == "FAST"
    assert receipt["status"] == "PASS"
    assert receipt["graph_calls"] == 0
    assert receipt["graph_call_budget"] == 0
    assert provider.available_calls == 0 and provider.query_calls == 0
    assert receipt["tools_used"] == ["native-search", "known-files"]
    assert receipt["provider"] is None
    assert receipt["new_architecture_map"] is False
    assert receipt["new_memory_system"] is False
    by_provenance = {ref["provenance"] for ref in receipt["references"]}
    assert by_provenance == {"native-search", "known-files"}
    assert all(ref["source_sha"] == workspace["sha"]
               for ref in receipt["references"])
    a_refs = [ref for ref in receipt["references"] if ref["path"] == "src/a.py"]
    assert a_refs and a_refs[0]["line"] == 2 and a_refs[0]["sha256"]

    plan = routing.plan_route({"mode": "fast", "files": ["src/a.py"]},
                              provider_available=True)
    assert plan["mode"] == "FAST"
    assert plan["graph_call_budget"] == 0
    assert plan["tools"] == ["native-search", "known-files"]
    assert plan["optional_provider"] is None


def test_smart_route_uses_alpha_wiki_openflowkit_and_scip_not_provider(workspace):
    provider = ProviderSpy()
    receipt = routing.execute_route(
        {"mode": "smart", "symbol": "Widget#render()"},
        source_sha=workspace["sha"], repo_root=workspace["root"],
        scip_index=workspace["index"], alpha_wiki_root=workspace["root"],
        openflowkit_report=workspace["report"], provider=provider)
    assert receipt["mode"] == "SMART"
    assert receipt["status"] == "PASS"
    assert receipt["graph_calls"] == 0
    assert provider.available_calls == 0 and provider.query_calls == 0
    assert receipt["tools_used"] == ["alpha-wiki", "openflowkit", "scip"]
    provenances = {ref["provenance"] for ref in receipt["references"]}
    assert provenances == {"alpha-wiki", "openflowkit", "scip"}
    for ref in receipt["references"]:
        assert ref["source_sha"] == workspace["sha"], ref
        assert ref["provenance"] in routing.SAFE_REF_PROVENANCE
    assert receipt["context"]["openflowkit"]["source_sha"] == workspace["sha"]
    assert receipt["context"]["openflowkit"]["result"] == "PASS"
    assert receipt["context"]["scip"]["found"] is True
    assert receipt["context"]["scip"]["limitations"]["full_call_graph"] is False
    assert any(ref["path"] == "src/core.ts" and ref["line"] == 2
               and ref["provenance"] == "scip"
               for ref in receipt["references"])
    assert receipt["new_architecture_map"] is False
    assert receipt["new_memory_system"] is False

    plan = routing.plan_route({"mode": "smart", "symbol": "Widget#"},
                              provider_available=True)
    assert plan["tools"] == ["alpha-wiki", "openflowkit", "scip"]
    assert plan["graph_call_budget"] == 0


def test_smart_route_rejects_stale_openflowkit_receipt_but_continues(workspace):
    stale = workspace["root"] / "stale-report.json"
    stale.write_text(json.dumps({
        "kind": "repo-observed", "result": "PASS",
        "source": {"sha": "f" * 40}, "model_sha256": "b" * 64,
    }))
    receipt = routing.execute_route(
        {"mode": "smart", "symbol": "Widget#render()"},
        source_sha=workspace["sha"], repo_root=workspace["root"],
        scip_index=workspace["index"], alpha_wiki_root=workspace["root"],
        openflowkit_report=stale)
    assert "openflowkit:stale-source-sha" in receipt["fallbacks"]
    assert receipt["status"] == "PARTIAL"
    assert all(ref["provenance"] != "openflowkit"
               for ref in receipt["references"])
    assert any(ref["provenance"] == "scip" for ref in receipt["references"])


def test_deep_route_adds_requirements_adr_dependencies_and_optional_provider(workspace):
    provider = ProviderSpy()
    receipt = routing.execute_route(
        deep_task(needs_spannercg=True),
        source_sha=workspace["sha"], repo_root=workspace["root"],
        scip_index=workspace["index"], alpha_wiki_root=workspace["root"],
        openflowkit_report=workspace["report"], provider=provider)
    assert receipt["mode"] == "DEEP"
    assert receipt["status"] == "PASS"
    assert receipt["graph_calls"] == 1
    assert provider.available_calls == 1 and provider.query_calls == 1
    assert receipt["provider"]["status"] == "USED"
    assert "spannercg" in receipt["tools_used"]
    provenances = {ref["provenance"] for ref in receipt["references"]}
    assert {"scip", "requirements", "adr", "alpha-wiki", "openflowkit",
            "spannercg"} <= provenances
    for ref in receipt["references"]:
        assert ref["source_sha"] == workspace["sha"], ref
    assert receipt["dependencies"]
    dependency = receipt["dependencies"][0]
    assert dependency["provenance"] == "scip"
    assert dependency["source_sha"] == workspace["sha"]
    assert dependency["relationships"]
    assert receipt["provider"]["required"] is False


def test_deep_continues_when_optional_provider_is_unavailable(workspace):
    receipt = routing.execute_route(
        deep_task(needs_spannercg=True),
        source_sha=workspace["sha"], repo_root=workspace["root"],
        scip_index=workspace["index"], alpha_wiki_root=workspace["root"],
        openflowkit_report=workspace["report"], provider=None)
    assert receipt["status"] == "PASS"
    assert receipt["graph_calls"] == 0
    assert receipt["provider"]["status"] == "UNAVAILABLE"
    assert receipt["provider"]["required"] is False
    exception = receipt["provider"]["exception"]
    assert exception["exception_class"] == "EX-05 OPTIONAL_PROVIDER_UNAVAILABLE"
    assert exception["exception_id"] == "EX-05"
    assert exception["disposition"] == "FALLBACK"
    assert exception["task_id"] == "A2"
    assert exception["exact_sha"] == workspace["sha"]
    assert exception["fallback"] == "scip-and-native-search"
    assert "spannercg:unavailable:not-configured" in receipt["fallbacks"]
    provenances = {ref["provenance"] for ref in receipt["references"]}
    assert {"scip", "requirements", "adr"} <= provenances
    assert "spannercg" not in provenances
    assert receipt["new_architecture_map"] is False

    plan = routing.plan_route(deep_task(needs_spannercg=True),
                              provider_available=False)
    assert plan["graph_call_budget"] == 0
    assert all(not tool.startswith("spannercg") for tool in plan["tools"])
    not_needed = routing.plan_route(deep_task(needs_spannercg=False),
                                    provider_available=True)
    assert not_needed["graph_call_budget"] == 0
    assert all(not tool.startswith("spannercg") for tool in not_needed["tools"])


def test_deep_provider_failure_is_sanitized_and_falls_back(workspace):
    secret = "TOPSECRET_PROVIDER_ERROR"
    provider = ProviderSpy(error=RuntimeError(secret))
    receipt = routing.execute_route(
        deep_task(needs_spannercg=True),
        source_sha=workspace["sha"], repo_root=workspace["root"],
        scip_index=workspace["index"], alpha_wiki_root=workspace["root"],
        openflowkit_report=workspace["report"], provider=provider)
    assert secret not in json.dumps(receipt)
    assert receipt["status"] == "PASS"
    assert receipt["graph_calls"] == 0
    assert provider.query_calls == 1
    assert receipt["provider"]["status"] == "ERROR_FALLBACK"
    assert receipt["provider"]["exception"]["exception_class"] == (
        "EX-05 OPTIONAL_PROVIDER_UNAVAILABLE")
    assert "spannercg:query-failed" in receipt["fallbacks"]
    assert any(ref["provenance"] == "scip" for ref in receipt["references"])

    unbound = ProviderSpy(result={"references": [{
        "path": "src/service.ts", "line": 6, "source_sha": "f" * 40}]})
    receipt2 = routing.execute_route(
        deep_task(needs_spannercg=True),
        source_sha=workspace["sha"], repo_root=workspace["root"],
        scip_index=workspace["index"], alpha_wiki_root=workspace["root"],
        openflowkit_report=workspace["report"], provider=unbound)
    assert "spannercg:unbound-reference" in receipt2["fallbacks"]
    assert all(ref["provenance"] != "spannercg"
               for ref in receipt2["references"])
    assert receipt2["provider"]["status"] == "ERROR_FALLBACK"


def test_deep_rejects_unsafe_requirement_paths(workspace):
    receipt = routing.execute_route(
        deep_task(requirements=["../../etc/passwd"]),
        source_sha=workspace["sha"], repo_root=workspace["root"],
        scip_index=workspace["index"], alpha_wiki_root=workspace["root"],
        openflowkit_report=workspace["report"])
    assert any(fallback.startswith("requirements:unsafe-path")
               for fallback in receipt["fallbacks"])
    assert all(ref["path"] != "../../etc/passwd"
               for ref in receipt["references"])


def test_auto_mode_selection_and_capability_inventory(workspace):
    assert routing.choose_mode({"files": ["src/a.py"], "query": "small local edit"}) == "FAST"
    assert routing.choose_mode({"query": "find callers of render"}) == "SMART"
    assert routing.choose_mode({"query": "ledger migration requirements"}) == "DEEP"
    assert routing.choose_mode({"mode": "sMaRt", "query": "anything"}) == "SMART"
    with pytest.raises(routing.RouteError):
        routing.choose_mode({"mode": "ULTRA"})

    caps = scip_lookup.capabilities_inventory()
    assert caps["framework_required"] is False
    assert caps["new_database_required"] is False
    assert caps["new_memory_system"] is False
    assert caps["mandatory_cloud_graph_database"] is False
    assert caps["duplicate_architecture_map"] is False
    available = caps["available_without_new_framework"]
    assert available["native-search"]["graph_calls"] == 0
    assert available["openflowkit"]["status"] == "AVAILABLE"
    assert available["scip"]["cloud_required"] is False
    assert available["spannercg"]["required"] is False
    assert caps["scip_limitations"]["full_call_graph"] is False

    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/architecture_routing.py"), "--capabilities"],
        text=True, capture_output=True, check=True)
    assert json.loads(result.stdout)["schema"] == "alpha-wiki.native-scip-capabilities/v1"
