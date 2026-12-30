"""AD-03C Wave 2 in-process coverage for tools/service_topology.py.

Tests pure helpers, derivation matrices, validation error branches and CLI
behaviour directly in process (no subprocess-only assertions).
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import service_topology as st

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_REPO = ROOT / "tests" / "fixtures" / "service_connectivity" / "repo"
SHA_A = "a" * 40
SHA_B = "b" * 40
SHA256 = "c" * 64
OBSERVED = "2026-12-24T15:00:00Z"


def _proc(stdout: str = "", stderr: str = "", returncode: int = 0) -> SimpleNamespace:
    return SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)


def _write_json(path: Path, data: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# generic helpers and git snapshot
# ---------------------------------------------------------------------------


def test_generic_helpers_and_credential_sanitization(monkeypatch, tmp_path) -> None:
    assert st._verification_method_for("git") == "test_local_git_links_use_readonly_probe"
    assert st._verification_method_for("temporal") == "test_runtime_links_stay_blocked_and_reasons_present"
    assert st._verification_method_for("harness2") != ""
    assert st._verification_method_for("x-plan") != ""
    assert st._verification_method_for("postgresql") != ""
    assert st._verification_method_for("other") == "test_release_links_trace_to_bom_and_integration"
    assert st._verification_ref("git").startswith("python3 -m unittest tests.unit.test_service_topology")

    assert st._sanitize(None) == ""
    assert st._sanitize("  a\n b  ") == "a b"
    assert "[REDACTED]" in st._sanitize("Authorization: bearer abcdefgh12345")
    assert "[REDACTED]" in st._sanitize("api_key=supersecret")
    assert "[REDACTED_KEY]" in st._sanitize("sk_live_1234567890")
    assert "[REDACTED_KEY]" in st._sanitize("-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----")
    long = st._sanitize("x" * 500, limit=10)
    assert len(long) == 10 and long.endswith("…")
    assert st._needle(None) is None
    assert st._needle("  ") is None
    assert st._needle("ok") == "ok"
    assert st._sha_or_unknown(SHA_A) == SHA_A
    assert st._sha_or_unknown("bad") == "UNKNOWN"
    assert st._sha_or_none(SHA_A) == SHA_A
    assert st._sha_or_none("bad") is None
    assert st._sha256_bytes(b"x") == hashlib.sha256(b"x").hexdigest()

    assert st._parse_ts(None) is None
    assert st._parse_ts("") is None
    assert st._parse_ts("not-a-time") is None
    assert st._parse_ts("2026-01-01T00:00:00").tzinfo is not None
    assert st._parse_ts("2026-01-01T00:00:00Z") is not None
    assert st._normalize_ts("2026-01-01T02:00:00+02:00") == "2026-01-01T00:00:00Z"
    assert st._normalize_ts("bad") is None

    assert st._freshness(None, OBSERVED, 10)[0] == "UNKNOWN"
    assert st._freshness(SHA_A and OBSERVED, OBSERVED, 10, candidate_match=False)[0] == "STALE"
    assert st._freshness(None, OBSERVED, 10)[0] == "UNKNOWN"
    assert st._freshness(OBSERVED, None, 10)[1] == "no reference observed_at for freshness calculation"
    assert st._freshness("bad", OBSERVED, 10)[1] == "invalid timestamp for freshness calculation"
    assert st._freshness(OBSERVED, "2026-12-25T00:00:00Z", 10)[0] == "STALE"
    assert st._freshness(OBSERVED, OBSERVED, 10)[0] == "CURRENT"

    missing = tmp_path / "missing"
    assert st._read_bytes(missing) == (None, "file not found")
    monkeypatch.setattr(st, "MAX_FILE_BYTES", 4)
    big = tmp_path / "big"
    big.write_bytes(b"12345")
    assert "exceeds bound" in st._read_bytes(big)[1]
    monkeypatch.setattr(st, "MAX_FILE_BYTES", 4 * 1024 * 1024)
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{nope", encoding="utf-8")
    data, digest, error = st._read_json(bad_json)
    assert data is None and digest is not None and "invalid JSON" in error
    binary = tmp_path / "binary.txt"
    binary.write_bytes(b"\xff\xfe")
    text, digest, error = st._read_text(binary)
    assert text is not None and digest is not None and error is None
    assert st._read_json(missing)[1:] == (None, "file not found")
    assert st._safe_repo_ref(tmp_path / "my repo") == "my repo"
    assert st._safe_repo_ref(Path("/")) == "repository"

    # _read_bytes OSError branch
    weird = tmp_path / "weird"
    weird.write_text("x", encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(Path, "is_file", lambda self, *args, **kwargs: True)
        mp.setattr(Path, "stat", lambda self, *args, **kwargs: (_ for _ in ()).throw(OSError("stat boom")))
        assert "unreadable" in st._read_bytes(weird)[1]

    # _git_readonly success and OSError branches
    monkeypatch.setattr(
        st.subprocess,
        "run",
        lambda *a, **k: _proc(stdout="out", stderr="err", returncode=0),
    )
    assert st._git_readonly(tmp_path, ["status"]) == (0, "out", "err")
    monkeypatch.setattr(
        st.subprocess,
        "run",
        lambda *a, **k: (_ for _ in ()).throw(OSError("no git")),
    )
    assert st._git_readonly(tmp_path, ["status"])[0] == 127


def test_git_snapshot_branches(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(st, "_git_snapshot", st._git_snapshot)
    monkeypatch.setattr(st, "_safe_repo_ref", lambda root: "repo-ref")
    calls = {"n": 0}
    responses = [
        (1, "", "not git"),
    ]
    monkeypatch.setattr(st, "_git_readonly", lambda repo, args, timeout=15.0: responses.pop(0))
    snap = st._git_snapshot(tmp_path)
    assert snap["available"] is False and snap["head_sha"] == "UNKNOWN"

    responses = [
        (0, "true\n", ""),
        (0, SHA_A + "\n", ""),
        (0, "main\n", ""),
        (0, " M x\n?? y\n", ""),
        (0, "2026-12-24T01:02:03+00:00\nsubject line\n", ""),
        (0, ".git\n", ""),
    ]
    monkeypatch.setattr(st, "_git_readonly", lambda repo, args, timeout=15.0: responses.pop(0))
    snap = st._git_snapshot(tmp_path)
    assert snap["available"] is True
    assert snap["head_sha"] == SHA_A
    assert snap["branch"] == "main"
    assert snap["dirty"] is True and snap["dirty_count"] == 2
    assert snap["head_ts"] == "2026-12-24T01:02:03Z"
    assert snap["head_subject"] == "subject line"
    assert snap["repo_ref"] == tmp_path.name

    responses = [
        (0, "true", ""),
        (1, "", ""),
        (1, "", ""),
        (1, "", ""),
        (1, "", ""),
        (0, "/tmp/other/.git\n", ""),
    ]
    monkeypatch.setattr(st, "_git_readonly", lambda repo, args, timeout=15.0: responses.pop(0))
    snap2 = st._git_snapshot(tmp_path)
    assert snap2["available"] is True
    assert snap2["head_sha"] == "UNKNOWN"
    assert snap2["branch"] is None
    assert snap2["dirty"] is None
    assert snap2["head_subject"] is None
    assert snap2["repo_ref"] == "other"


# ---------------------------------------------------------------------------
# parsers, loaders, discovery
# ---------------------------------------------------------------------------


def test_parse_runtime_registry_and_contract_discovery(monkeypatch, tmp_path) -> None:
    text = """
## Other
| a | b | c | d | e |
## Services and Endpoints
| Component | Endpoint | Version | Verification | State |
| --- | --- | --- | --- | --- |
| api | https://x | 1.0 | check | PASS |
| short | row |
"""
    rows = st.parse_runtime_registry(text)
    assert len(rows) == 1
    assert rows[0]["component"] == "api"
    assert rows[0]["state"] == "PASS"

    nested = {"a": ["alpha-wiki.foo/bar", "plain"], "b": {"c": "alphadev.x.v1"}}
    assert st._collect_contract_ids(nested) == {"alpha-wiki.foo/bar", "alphadev.x.v1"}
    assert st._is_contract_id_candidate("alphadev.foo/bar") is True
    assert st._is_contract_id_candidate("alphadev.foo.v1") is True
    assert st._is_contract_id_candidate("alphadev.foo.py") is False
    assert st._is_contract_id_candidate("bad") is False

    contracts = tmp_path / "contracts"
    contracts.mkdir()
    (contracts / "good.schema.json").write_text(
        json.dumps({"$id": "alphadev.good.v1", "items": [{"$id": "alpha-wiki.other/thing"}]}),
        encoding="utf-8",
    )
    (contracts / "bad.schema.json").write_text("{broken", encoding="utf-8")
    (contracts / "nonobject.schema.json").write_text("[]", encoding="utf-8")
    info = st._discover_contracts(tmp_path)
    assert info["present"] is True
    assert info["file_count"] == 1
    assert info["ids"] == ["alpha-wiki.other/thing", "alphadev.good.v1"]
    assert len(info["invalid"]) == 2
    assert info["aggregate_sha256"] is not None

    # _scan_contract_ids file branches including too-large file
    src = tmp_path / "src" / "mod.py"
    src.parent.mkdir()
    src.write_text("uses alphadev.good.v1 and alphadev.unknown/ref and plain", encoding="utf-8")
    unknown_file = tmp_path / "src" / "ignored.bin"
    unknown_file.write_text("alphadev.good.v1", encoding="utf-8")
    huge = tmp_path / "src" / "huge.py"
    huge.write_text("x" * 300, encoding="utf-8")
    monkeypatch.setattr(st, "MAX_FILE_BYTES", 200)
    found = st._scan_contract_ids(tmp_path, ["src", "missing"], {"alphadev.good.v1"})
    assert found == {"alphadev.good.v1", "alphadev.unknown/ref"}
    monkeypatch.setattr(st, "MAX_FILE_BYTES", 4 * 1024 * 1024)

    # _factory_contract_ids
    (tmp_path / "factory" / "pkg").mkdir(parents=True)
    (tmp_path / "factory" / "pkg" / "a.py").write_text(
        'CONTRACT = "agent-factory.core/thing"\nIGNORED = "not-factory"\n', encoding="utf-8"
    )
    (tmp_path / "factory" / "pkg" / "skip.bin").write_text("agent-factory.ignored/bin", encoding="utf-8")
    assert st._factory_contract_ids(tmp_path) == {"agent-factory.core/thing"}
    assert st._factory_contract_ids(tmp_path / "without-factory") == set()


def test_evidence_release_and_repo_loaders(monkeypatch, tmp_path) -> None:
    # _load_evidence_index variants
    docs = tmp_path / "docs" / "operations"
    docs.mkdir(parents=True)
    idx_path = docs / "EVIDENCE_INDEX.json"
    idx_path.write_text(json.dumps({"schema": "wrong", "entries": []}), encoding="utf-8")
    assert st._load_evidence_index(tmp_path, None)[0] is None
    _write_json(idx_path, {"schema": "alpha-wiki.operations.evidence-index/v1", "entries": []})
    data, digest, error = st._load_evidence_index(tmp_path, None)
    assert data["schema"] == "alpha-wiki.operations.evidence-index/v1"
    assert digest is not None and error is None
    idx_path.unlink()
    evidence_root = tmp_path / "evroot"
    _write_json(evidence_root / "EVIDENCE_INDEX.json", {"schema": "alpha-wiki.operations.evidence-index/v1", "entries": []})
    fallback = st._load_evidence_index(tmp_path, evidence_root)
    assert fallback[0] is not None
    assert st._load_evidence_index(tmp_path, None)[0] is None

    # _resolve_evidence_path branches
    ev_dir = tmp_path / "evidence" / "EV1"
    ev_dir.mkdir(parents=True)
    file_in_dir = ev_dir / "receipt.json"
    file_in_dir.write_text(json.dumps({"schema": "expected/1"}), encoding="utf-8")
    index = {
        "entries": [
            {"id": "EV1", "evidence_path": "evidence/EV1"},
            {"id": "EV2", "evidence_path": "evidence/EV1/receipt.json", "key_files": ["other.json"]},
            {"id": "EV3", "key_files": ["x.json"]},
        ]
    }
    assert st._resolve_evidence_path(tmp_path, index, "EV1", "receipt.json", None) == file_in_dir
    assert st._resolve_evidence_path(tmp_path, index, "EV2", "receipt.json", None) == file_in_dir
    assert st._resolve_evidence_path(tmp_path, index, "EV3", "x.json", None) is None
    missing_index = {"entries": "bad"}
    assert st._resolve_evidence_path(tmp_path, missing_index, "EV1", "receipt.json", None) is None
    root_file = tmp_path / "direct" / "file.json"
    root_file.parent.mkdir()
    root_file.write_text("{}", encoding="utf-8")
    idx2 = {"entries": [{"id": "E4", "evidence_path": "direct/file.json"}]}
    assert st._resolve_evidence_path(tmp_path, idx2, "E4", "file.json", None) == root_file
    assert st._resolve_evidence_path(tmp_path, idx2, "E5", "missing.json", ev_dir) is None
    _write_json(evidence_root / "EV9" / "fallback.json", {"x": 1})
    assert st._resolve_evidence_path(tmp_path, None, "EV9", "fallback.json", evidence_root) == evidence_root / "EV9" / "fallback.json"

    # receipt timestamp / bound SHA helpers
    assert st._receipt_observed_at("bad") is None
    assert st._receipt_observed_at({"completed_at_utc": "2026-01-01T00:00:00Z"}) == "2026-01-01T00:00:00Z"
    assert st._receipt_observed_at({"repository": {"generated_at_utc": "2026-01-02T00:00:00Z"}}) == "2026-01-02T00:00:00Z"
    assert st._receipt_observed_at({"observed_at": "bad"}) is None
    assert st._receipt_bound_sha("bad") is None
    assert st._receipt_bound_sha({"source_sha": SHA_A}) == SHA_A
    assert st._receipt_bound_sha({"repository": {"head_sha": SHA_B}}) == SHA_B
    assert st._receipt_bound_sha({"source_sha": "bad"}) is None

    # _load_external_evidence variants with small spec subset
    monkeypatch.setattr(
        st,
        "EVIDENCE_SPECS",
        (
            ("runtime", "EV1", "receipt.json", "expected/1"),
            ("xplan_auth", "EV2", "xplan.json", "expected/1"),
        ),
    )
    ev_index = {"entries": [{"id": "EV1", "evidence_path": "evidence/EV1"}]}
    loaded = st._load_external_evidence(tmp_path, ev_index, None)
    assert loaded["runtime"]["present"] is True
    assert loaded["runtime"]["observed_at"] is None
    assert loaded["xplan_auth"]["present"] is False
    # wrong schema / non-object / invalid JSON
    _write_json(ev_dir / "receipt.json", {"schema": "wrong"})
    _write_json(ev_dir / "xplan.json", [])
    index_wrong = {
        "entries": [
            {"id": "EV1", "evidence_path": "evidence/EV1"},
            {"id": "EV2", "evidence_path": "evidence/EV1", "key_files": ["xplan.json"]},
        ]
    }
    loaded2 = st._load_external_evidence(tmp_path, index_wrong, None)
    assert "unexpected schema" in loaded2["runtime"]["error"]
    (ev_dir / "xplan.json").write_text("{broken", encoding="utf-8")
    loaded3 = st._load_external_evidence(tmp_path, index_wrong, None)
    assert "invalid JSON" in loaded3["xplan_auth"]["error"]
    _write_json(ev_dir / "xplan.json", {"schema": "wrong"})
    loaded4 = st._load_external_evidence(tmp_path, index_wrong, None)
    assert "unexpected schema" in loaded4["xplan_auth"]["error"]
    (ev_dir / "xplan.json").write_text("[]", encoding="utf-8")
    loaded5 = st._load_external_evidence(tmp_path, index_wrong, None)
    assert loaded5["xplan_auth"]["error"] == "evidence JSON is not an object"

    # _load_release variants
    empty_rel = st._load_release(tmp_path)
    assert empty_rel["present"] is False
    assert empty_rel["errors"]
    rel_dir = tmp_path / "release"
    rel_dir.mkdir()
    _write_json(
        rel_dir / "candidate-manifest.json",
        {
            "schema": "alphadev.platform-candidate-manifest/1",
            "source_sha": SHA_A,
            "candidate_sha": SHA_A,
            "components": {"core": {"git_sha": SHA_A, "kind": "co-located"}},
        },
    )
    _write_json(
        rel_dir / "release-bom.candidate.json",
        {
            "schema_version": "alphadev.release-bom/1",
            "components": {"core": {"git_sha": SHA_A, "dependencies": {"contracts": "==1.0.0"}}},
        },
    )
    _write_json(
        rel_dir / "integration-receipt.json",
        {
            "schema": "alphadev.platform-integration/1",
            "source_sha": SHA_A,
            "candidate_sha": SHA_A,
            "observed_at": "2026-12-24T00:00:00Z",
            "checks": [{"id": "c1", "status": "PASS"}, "bad"],
            "not_run": [{"id": "n1"}, "bad"],
            "components": {"core": {"git_sha": SHA_A, "co_located": True}},
            "admission_decision": "NOT_GRANTED",
            "admission_reasons": ["reason"],
        },
    )
    rel = st._load_release(tmp_path)
    assert rel["present"] is True
    assert rel["source_sha"] == SHA_A
    assert rel["observed_at"] == "2026-12-24T00:00:00Z"
    assert "c1" in rel["checks"] and "n1" in rel["not_run"]
    assert rel["admission_decision"] == "NOT_GRANTED"

    # _load_architecture / ownership / registry
    _write_json(
        tmp_path / "architecture" / "module-boundaries.json",
        {
            "schema": "alphadev.module-architecture-policy/v1",
            "bounded_contexts": [{"id": "ctx"}, "bad"],
            "runtime_services": [{"id": "rt"}, "bad"],
        },
    )
    arch = st._load_architecture(tmp_path)
    assert arch["valid"] is True and arch["bounded_context_ids"] == ["ctx"]
    assert st._load_ownership(tmp_path)["valid"] is False
    _write_json(tmp_path / "database" / "alphadev" / "ownership.json", {"modules": [{"name": "core"}]})
    ownership = st._load_ownership(tmp_path)
    assert ownership["valid"] is True and ownership["migration_count"] == 0
    assert st._load_registry(tmp_path)["present"] is False
    (tmp_path / "docs" / "operations").mkdir(parents=True, exist_ok=True)
    (tmp_path / "docs" / "operations" / "RUNTIME_REGISTRY.md").write_text(
        "## Services and Endpoints\n| Component | Endpoint | Version | Verification | State |\n|---|---|---|---|---|\n| api | e | 1 | ok | PASS |\n",
        encoding="utf-8",
    )
    registry = st._load_registry(tmp_path)
    assert registry["present"] is True and "api" in registry["by_component"]
    assert st._paths_present(tmp_path, ["docs", "missing"]) == (False, ["missing"])
    assert st._paths_present(tmp_path, []) == (False, [])
    assert st._paths_present(tmp_path, ["docs"]) == (True, [])
    assert st._release_check_status({"checks": {"c": {"status": "PASS", "detail": "ok"}}}, "c") == ("PASS", "ok")
    assert st._release_check_status({"checks": {"c": {"status": "WEIRD"}}}, "c") == ("UNKNOWN", None)
    assert st._release_check_status({}, "c") == ("NOT_RUN", None)
    assert st._release_check_status({"checks": {"c": "bad"}}, "c") == ("NOT_RUN", None)
    assert st._qualification_record("PASS", "BAD", "NOT_RUN", "UNKNOWN") == {
        "static": "PASS",
        "local_integration": "UNKNOWN",
        "live_integration": "NOT_RUN",
        "end_to_end": "UNKNOWN",
    }
    perf = st._performance_record()
    assert perf["measurement_status"] == "NOT_RUN" and perf["latency_p50_ms"] is None
    rt = st._runtime_record("ok", "READY", OBSERVED, evidence_ref="ref", reason="why", evidence_refs=["b", "a", "a", ""])
    assert rt["health"] == "ok" and rt["evidence_refs"] == ["a", "b"] and rt["reason"] == "why"
    assert st._runtime_record("", "BAD", None)["readiness"] == "UNKNOWN"
    assert st.release_component_ref({"release_component": "core"}) == "release/integration-receipt.json#components.core"
    assert st.release_component_ref({}, "explicit") == "release/integration-receipt.json#components.explicit"
    assert st.release_component_ref({}) == "release/integration-receipt.json"
    assert st._unique_strings(["a", "a", "", None, "b"], limit=1) == ["a"]


# ---------------------------------------------------------------------------
# facts derivation from temp repo + evidence
# ---------------------------------------------------------------------------


def _make_full_repo(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "repo"
    _write_json(
        root / "architecture" / "module-boundaries.json",
        {
            "schema": "alphadev.module-architecture-policy/v1",
            "bounded_contexts": [{"id": "ctx-a"}, {"id": "ctx-b"}],
            "runtime_services": [{"id": "rt-a"}],
        },
    )
    _write_json(
        root / "database" / "alphadev" / "ownership.json",
        {"modules": [{"name": "core", "tables": [], "views": []}]},
    )
    (root / "database" / "alphadev" / "core" / "migrations").mkdir(parents=True)
    (root / "database" / "alphadev" / "core" / "migrations" / "0001.sql").write_text("-- sql\n", encoding="utf-8")
    docs = root / "docs" / "operations"
    docs.mkdir(parents=True)
    (docs / "RUNTIME_REGISTRY.md").write_text(
        "## Services and Endpoints\n"
        "| Component | Endpoint | Version | Verification | State |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| api | https://example | 1.0 | check | PASS |\n",
        encoding="utf-8",
    )
    _write_json(docs / "EVIDENCE_INDEX.json", {"schema": "alpha-wiki.operations.evidence-index/v1", "entries": []})
    (root / "contracts").mkdir()
    _write_json(
        root / "contracts" / "sample.schema.json",
        {"$id": "alphadev.sample.v1", "properties": {"ref": {"const": "alpha-wiki.sample/ref"}}},
    )
    (root / "factory" / "src").mkdir(parents=True)
    (root / "factory" / "src" / "mod.py").write_text(
        'CONTRACT = "agent-factory.core.contract"\n', encoding="utf-8"
    )
    rel_dir = root / "release"
    rel_dir.mkdir()
    _write_json(
        rel_dir / "candidate-manifest.json",
        {
            "schema": "alphadev.platform-candidate-manifest/1",
            "source_sha": SHA_A,
            "candidate_sha": SHA_A,
            "components": {"core": {"git_sha": SHA_A, "kind": "co-located"}},
        },
    )
    _write_json(
        rel_dir / "release-bom.candidate.json",
        {
            "schema_version": "alphadev.release-bom/1",
            "components": {"core": {"git_sha": SHA_A, "dependencies": {"contracts": "==1.0.0"}}},
        },
    )
    _write_json(
        rel_dir / "integration-receipt.json",
        {
            "schema": "alphadev.platform-integration/1",
            "source_sha": SHA_A,
            "candidate_sha": SHA_A,
            "observed_at": OBSERVED,
            "checks": [
                {"id": "component_test.core", "status": "PASS", "detail": "ok"},
                {"id": "dependency_graph", "status": "PASS", "detail": "ok"},
                {"id": "contract_pins", "status": "PASS", "detail": "ok"},
                {"id": "bom_validation", "status": "FAIL", "detail": "db matrix"},
            ],
            "not_run": [{"id": "factory_full_offline_sync"}],
            "components": {"core": {"git_sha": SHA_A, "co_located": True}},
            "admission_decision": "NOT_GRANTED",
            "admission_reasons": ["db matrix"],
        },
    )
    ev_root = tmp_path / "evidence-root"
    ev_root.mkdir()
    files = {
        "runtime-status-receipt.json": {
            "schema": "alphadev.v6-a04-runtime-status-receipt/v1",
            "completed_at_utc": OBSERVED,
            "source_sha": SHA_A,
            "temporal": {
                "queues": {
                    "q1": {
                        "workflow": {"poller_count": 1},
                        "activity": {"poller_count": 2},
                    },
                    "bad": "ignored",
                }
            },
            "railway": {
                "services": {
                    "agent-factory-runtime": {
                        "latest_deployment": {"status": "SUCCESS", "deployment_stopped": False}
                    },
                    "agent-factory-harness": {"latest_deployment": {"status": "RUNNING"}},
                }
            },
            "checks": {
                "harness_api_localhost": {"exit_code": 0},
                "harness_local_api_ssh": {"exit_code": 0},
                "harness2_auth_status": {
                    "parsed": {"status": "PASS", "error": {"code": "NONE"}}
                },
                "harness2_profile_check": {"exit_code": 0},
            },
            "local_tools": {
                "opencode": {
                    "exit_code": 0,
                    "finished_at_utc": OBSERVED,
                    "sanitized_output": "1.0.0",
                },
                "codex": {"exit_code": 1},
                "invalid": "ignored",
            },
            "verdict": {"overall": "BLOCKED"},
        },
        "xplan-live-auth-readonly.json": {
            "observed_at_utc": OBSERVED,
            "source_sha": SHA_A,
            "key_present": True,
            "probes": {"a": {"status": 200}},
        },
        "xplan-snapshot-probe.json": {
            "observed_at": OBSERVED,
            "source_sha": SHA_A,
            "board_status": 200,
            "project_status": 200,
            "issue_count": 5,
        },
        "xplan-reconciliation-live-X2B-69.json": {
            "schema": "alphadev.xplan-reconciliation/1",
            "completed_at_utc": OBSERVED,
            "source_sha": SHA_A,
            "writes_performed": False,
            "live_calls_performed": False,
        },
        "gitlab-live-readonly.json": {
            "observed_at": OBSERVED,
            "source_sha": SHA_A,
            "probes": {"a": {"returncode": 0}},
        },
        "evidence-summary.json": {
            "schema": "alphadev.sql-live-evidence-summary/1",
            "observed_at": OBSERVED,
            "source_sha": SHA_A,
            "local_disposable_replay": "PASS",
            "data_boundaries_validate_status": 0,
            "data_boundaries_replay_status": 0,
            "x2b_live_catalog": "BLOCKED",
        },
        "x2b-live-catalog-blocker.json": {
            "observed_at": OBSERVED,
            "source_sha": SHA_A,
            "x2b_live_catalog_status": "BLOCKED",
            "blocker": {"code": "LIVE_CATALOG_BLOCKED"},
        },
        "final-qualification-receipt.json": {
            "schema": "alphadev.v6-a12-final-qualification/1",
            "observed_at": OBSERVED,
            "source_sha": SHA_A,
            "final_verdict": "NOT_QUALIFIED",
            "release_admission": "NOT_GRANTED",
            "coverage_ci_checks": {"workflow": "valid / NOT_RUN"},
        },
        "governance-qualification.json": {
            "schema": "alphadev.governance-qualification/1",
            "observed_at": OBSERVED,
            "source_sha": SHA_A,
            "verdict": "NOT_QUALIFIED",
        },
        "architecture-qualification.json": {
            "schema": "alphadev.independent-qualification/1",
            "observed_at": OBSERVED,
            "source_sha": SHA_A,
            "verdict": "NOT_QUALIFIED",
        },
    }
    for name, payload in files.items():
        _write_json(ev_root / name, payload)
    return root, ev_root


def test_derive_facts_and_prepare_facts_present_and_absent(monkeypatch, tmp_path) -> None:
    root, ev_root = _make_full_repo(tmp_path)
    def fake_snapshot(repo_root: Path) -> dict:
        if repo_root == root:
            return {
                "available": True,
                "head_sha": SHA_A,
                "branch": "main",
                "dirty": False,
                "dirty_count": 0,
                "head_ts": OBSERVED,
                "head_subject": "fixture",
                "repo_ref": "repo",
            }
        return {
            "available": False,
            "head_sha": "UNKNOWN",
            "branch": None,
            "dirty": None,
            "dirty_count": None,
            "head_ts": None,
            "head_subject": None,
            "repo_ref": "nothing",
        }

    monkeypatch.setattr(st, "_git_snapshot", fake_snapshot)
    facts = st._derive_facts(
        root,
        observed_at=OBSERVED,
        evidence_root=ev_root,
        max_age_seconds=86400,
        use_evidence_index=True,
    )
    assert facts["candidate_sha"] == SHA_A
    assert facts["runtime"]["present"] is True
    assert facts["runtime"]["pollers"] == {"q1": 3}
    assert facts["runtime"]["any_pollers"] is True
    assert facts["runtime"]["all_zero_pollers"] is False
    assert facts["runtime"]["runtime_deployment_status"] == "SUCCESS"
    assert facts["runtime"]["harness_deployment_status"] == "RUNNING"
    assert facts["runtime"]["harness_api_ok"] is True
    assert facts["runtime"]["harness2_auth_status"] == "PASS"
    assert facts["runtime"]["harness2_profile_exit"] == 0
    assert facts["runtime"]["local_tools"]["opencode"]["exit_code"] == 0
    assert facts["xplan"]["read_auth_verified"] is True
    assert facts["xplan"]["snapshot_ok"] is True
    assert facts["xplan"]["snapshot_issue_count"] == 5
    assert facts["xplan"]["recon_writes_performed"] is False
    assert facts["xplan"]["gitlab_read_verified"] is True
    assert facts["sql"]["summary_present"] is True
    assert facts["sql"]["blocker_present"] is True
    assert facts["sql"]["live_blocked"] is True
    assert facts["sql"]["local_replay_pass"] is True
    assert facts["sql"]["static_pass"] is True
    assert facts["sql"]["blocker_code"] == "LIVE_CATALOG_BLOCKED"
    assert facts["qualification"]["final_verdict"] == "NOT_QUALIFIED"
    assert facts["qualification"]["governance_qual_present"] is True
    assert facts["qualification"]["architecture_qual_present"] is True
    assert facts["qualification"]["coverage_ci_workflow"] == "valid / NOT_RUN"
    assert facts["contracts"]["present"] is True
    assert facts["release"]["present"] is True
    assert facts["evidence_index"] is not None

    prepared = st._prepare_facts(
        root,
        observed_at=OBSERVED,
        evidence_root=ev_root,
        max_age_seconds=86400,
        use_evidence_index=True,
    )
    assert prepared["_repo_root"] == root
    assert prepared["factory_contract_ids"] == {"agent-factory.core.contract"}
    assert isinstance(prepared["_scan_cache"], dict)

    # Absent/malformed evidence and disabled index branches.
    empty = tmp_path / "empty-repo"
    empty.mkdir()
    facts_missing = st._derive_facts(
        empty,
        observed_at=OBSERVED,
        evidence_root=None,
        max_age_seconds=86400,
        use_evidence_index=False,
    )
    assert facts_missing["candidate_sha"] is None
    assert facts_missing["runtime"]["present"] is False
    assert facts_missing["xplan"]["auth_present"] is False
    assert facts_missing["sql"]["summary_present"] is False
    assert facts_missing["qualification"]["final_present"] is False
    assert facts_missing["contracts"]["present"] is False
    assert facts_missing["release"]["present"] is False
    assert facts_missing["evidence_index"] is None

    # Runtime present but sparse/malformed values; xplan present but unverified; sql not blocked.
    bad_ev = tmp_path / "bad-evidence"
    bad_ev.mkdir()
    _write_json(
        bad_ev / "runtime-status-receipt.json",
        {
            "schema": "alphadev.v6-a04-runtime-status-receipt/v1",
            "completed_at_utc": OBSERVED,
            "source_sha": SHA_B,
            "temporal": {
                "queues": {
                    "q1": {"workflow": {"poller_count": True}, "activity": "bad"}
                }
            },
            "railway": {"services": {"agent-factory-runtime": {"latest_deployment": {"status": "CRASHED"}}}},
            "checks": {
                "harness_api_localhost": {"exit_code": 1},
                "harness2_auth_status": {"parsed": {"status": "BLOCKED", "error": {"code": "AUTH"}}},
                "harness2_profile_check": {"exit_code": 2},
            },
            "local_tools": {"opencode": {"exit_code": 1}},
        },
    )
    _write_json(
        bad_ev / "xplan-live-auth-readonly.json",
        {"observed_at_utc": OBSERVED, "source_sha": SHA_B, "key_present": False, "probes": {"a": {"status": 401}}},
    )
    _write_json(bad_ev / "xplan-snapshot-probe.json", {"observed_at": OBSERVED, "source_sha": SHA_B, "board_status": 500, "issue_count": True})
    _write_json(bad_ev / "xplan-reconciliation-live-X2B-69.json", {"schema": "alphadev.xplan-reconciliation/1", "observed_at": OBSERVED, "source_sha": SHA_B, "writes_performed": "no"})
    _write_json(bad_ev / "gitlab-live-readonly.json", {"schema": "alpha-wiki.wrong/1", "observed_at": OBSERVED, "source_sha": SHA_B})
    _write_json(
        bad_ev / "evidence-summary.json",
        {
            "schema": "alphadev.sql-live-evidence-summary/1",
            "observed_at": OBSERVED,
            "source_sha": SHA_B,
            "local_disposable_replay": "FAIL",
            "data_boundaries_validate_status": 1,
            "data_boundaries_replay_status": 1,
            "x2b_live_catalog": "UNKNOWN",
        },
    )
    _write_json(bad_ev / "x2b-live-catalog-blocker.json", {"observed_at": OBSERVED, "source_sha": SHA_B, "blocker": {}})
    _write_json(bad_ev / "final-qualification-receipt.json", {"schema": "alphadev.v6-a12-final-qualification/1", "observed_at": OBSERVED, "source_sha": SHA_B, "coverage_ci_checks": "bad"})
    facts_bad = st._derive_facts(
        empty,
        observed_at=OBSERVED,
        evidence_root=bad_ev,
        max_age_seconds=86400,
        use_evidence_index=True,
    )
    assert facts_bad["runtime"]["present"] is True
    assert facts_bad["runtime"]["pollers"] == {"q1": 0}
    assert facts_bad["runtime"]["all_zero_pollers"] is True
    assert facts_bad["runtime"]["harness_api_ok"] is False
    assert facts_bad["runtime"]["harness2_auth_status"] == "BLOCKED"
    assert facts_bad["xplan"]["read_auth_verified"] is False
    assert facts_bad["xplan"]["snapshot_ok"] is False
    assert facts_bad["xplan"]["snapshot_issue_count"] is None
    assert facts_bad["xplan"]["recon_writes_performed"] is None
    assert facts_bad["xplan"]["gitlab_present"] is True
    assert facts_bad["xplan"]["gitlab_read_verified"] is False
    assert facts_bad["sql"]["live_blocked"] is False
    assert facts_bad["sql"]["static_pass"] is False
    assert facts_bad["sql"]["local_replay_pass"] is False
    assert facts_bad["qualification"]["coverage_ci_workflow"] is None
    assert facts_bad["release"]["present"] is False


# ---------------------------------------------------------------------------
# synthetic facts, service profile and dependency derivation matrices
# ---------------------------------------------------------------------------


def _synthetic_facts(kind: str) -> dict:
    base = {
        "git": {
            "available": kind in ("healthy", "mixed"),
            "head_ts": OBSERVED if kind in ("healthy", "mixed") else None,
            "branch": "main",
        },
        "repo_ref": "fixture-repo",
        "candidate_sha": SHA_A if kind in ("healthy", "mixed", "blocked") else None,
        "observed_at": OBSERVED,
        "max_age_seconds": 86400,
        "registry": {"present": True, "rows": [], "by_component": {}, "digest": SHA256, "error": None},
        "architecture": {"valid": True, "bounded_context_ids": [], "runtime_service_ids": [], "digest": SHA256},
        "ownership": {"valid": True, "migration_count": 1, "digest": SHA256},
        "contracts": {
            "present": kind != "empty",
            "invalid": ["bad"] if kind == "blocked" else [],
            "file_count": 1 if kind != "empty" else 0,
            "ids": ["alphadev.sample.v1"] if kind != "empty" else [],
            "aggregate_sha256": SHA256 if kind != "empty" else None,
        },
        "release": {
            "present": kind in ("healthy", "blocked", "mixed"),
            "manifest_ok": kind in ("healthy", "blocked", "mixed"),
            "observed_at": OBSERVED if kind in ("healthy", "blocked", "mixed") else None,
            "source_sha": SHA_A if kind in ("healthy", "blocked", "mixed") else None,
            "candidate_sha": SHA_A if kind in ("healthy", "blocked", "mixed") else None,
            "manifest_digest": SHA256 if kind in ("healthy", "blocked", "mixed") else None,
            "bom_digest": SHA256 if kind in ("healthy", "blocked", "mixed") else None,
            "receipt_digest": SHA256 if kind in ("healthy", "blocked", "mixed") else None,
            "components": {
                "core": {"git_sha": SHA_A, "co_located": True},
                "analytics": {"git_sha": SHA_B, "co_located": False},
            }
            if kind in ("healthy", "blocked", "mixed")
            else {},
            "bom_components": {
                "core": {"git_sha": SHA_A, "artifact_digest": "sha256:" + "d" * 64}
            }
            if kind in ("healthy", "blocked", "mixed")
            else {},
            "manifest_components": {
                "core": {"git_sha": SHA_A, "kind": "co-located"},
                "analytics": {"repo_name": "alphadev-analytics"},
            }
            if kind in ("healthy", "blocked", "mixed")
            else {},
            "checks": {},
            "not_run": set(),
            "admission_decision": "NOT_GRANTED" if kind in ("healthy", "blocked", "mixed") else None,
            "admission_reasons": ["db"] if kind in ("healthy", "blocked", "mixed") else [],
        },
        "runtime": {
            "present": kind in ("healthy", "blocked", "mixed"),
            "observed_at": OBSERVED if kind in ("healthy", "blocked", "mixed") else None,
            "bound_sha": SHA_A if kind in ("healthy", "blocked", "mixed") else None,
            "all_zero_pollers": kind == "blocked",
            "any_pollers": kind in ("healthy", "mixed"),
            "runtime_deployment_status": "CRASHED" if kind == "blocked" else ("SUCCESS" if kind == "healthy" else "UNKNOWN"),
            "runtime_deployment_stopped": kind == "blocked",
            "harness_api_ok": kind == "healthy",
            "harness2_auth_status": "BLOCKED" if kind == "blocked" else ("PASS" if kind == "healthy" else None),
            "harness2_auth_error_code": "AUTH" if kind == "blocked" else None,
            "harness2_profile_exit": 1 if kind == "blocked" else (0 if kind == "healthy" else None),
            "local_tools": {
                "opencode": {"exit_code": 0, "finished_at_utc": OBSERVED, "version": "1.0"},
                "codex": {"exit_code": 0 if kind == "healthy" else 1, "finished_at_utc": OBSERVED, "version": "2.0"},
            },
        },
        "xplan": {
            "auth_present": kind in ("healthy", "blocked", "mixed"),
            "auth_checked_at": OBSERVED if kind in ("healthy", "blocked", "mixed") else None,
            "read_auth_verified": kind in ("healthy", "mixed"),
            "snapshot_present": kind in ("healthy", "mixed"),
            "recon_present": kind in ("healthy", "blocked", "mixed"),
            "recon_writes_performed": False if kind in ("healthy", "mixed") else (True if kind == "blocked" else None),
            "gitlab_present": kind in ("healthy", "blocked", "mixed"),
            "gitlab_checked_at": OBSERVED if kind in ("healthy", "blocked", "mixed") else None,
            "gitlab_read_verified": kind in ("healthy", "mixed"),
        },
        "sql": {
            "summary_present": kind in ("healthy", "blocked", "mixed"),
            "blocker_present": kind in ("healthy", "blocked", "mixed"),
            "summary_observed_at": OBSERVED if kind in ("healthy", "blocked", "mixed") else None,
            "blocker_observed_at": OBSERVED if kind in ("healthy", "blocked", "mixed") else None,
            "summary_source_sha": SHA_B if kind == "blocked" else SHA_A,
            "live_blocked": kind in ("healthy", "blocked"),
            "blocker_code": "LIVE_CATALOG_BLOCKED" if kind in ("healthy", "blocked") else None,
            "local_replay_pass": kind in ("healthy", "blocked"),
        },
        "qualification": {
            "final_present": kind in ("healthy", "blocked", "mixed"),
            "final_observed_at": OBSERVED if kind in ("healthy", "blocked", "mixed") else None,
            "final_verdict": "NOT_QUALIFIED" if kind in ("healthy", "blocked", "mixed") else None,
            "governance_qual_present": kind in ("healthy", "blocked", "mixed"),
            "governance_qual_observed_at": OBSERVED if kind in ("healthy", "blocked", "mixed") else None,
            "governance_verdict": "NOT_QUALIFIED" if kind in ("healthy", "blocked", "mixed") else None,
            "architecture_qual_present": kind in ("healthy", "blocked"),
            "architecture_verdict": "NOT_QUALIFIED" if kind in ("healthy", "blocked") else None,
            "coverage_ci_workflow": "valid / NOT_RUN" if kind in ("healthy", "blocked", "mixed") else None,
        },
        "evidence_index": {"schema": "alpha-wiki.operations.evidence-index/v1", "entries": []}
        if kind in ("healthy", "blocked")
        else None,
    }
    if kind == "healthy":
        base["release"]["checks"] = {
            "component_test.core": {"status": "PASS", "detail": "ok"},
            "component_test.governance": {"status": "PASS"},
            "component_test.agent_factory": {"status": "PASS"},
            "component_test.console": {"status": "PASS"},
            "component_test.analytics": {"status": "PASS"},
            "component_test.contracts": {"status": "PASS"},
            "bom_validation": {"status": "PASS"},
            "dependency_graph": {"status": "PASS"},
            "contract_pins": {"status": "PASS"},
        }
        base["evidence_index"]["entries"] = [
            {"id": "EV-V6-A10-CONSOLE-LIVE", "status": "LOCAL_PASS_STALE"}
        ]
    elif kind == "blocked":
        base["release"]["checks"] = {
            "component_test.core": {"status": "FAIL", "detail": "failed"},
            "component_test.governance": {"status": "PARTIAL"},
            "component_test.agent_factory": {"status": "PASS"},
            "component_test.console": {"status": "NOT_RUN"},
            "component_test.analytics": {"status": "PARTIAL"},
            "component_test.contracts": {"status": "FAIL"},
            "bom_validation": {"status": "FAIL"},
            "dependency_graph": {"status": "FAIL"},
            "contract_pins": {"status": "PARTIAL"},
        }
        base["release"]["not_run"] = {"factory_full_offline_sync"}
        base["sql"]["summary_source_sha"] = SHA_B
    elif kind == "mixed":
        base["release"]["checks"] = {
            "component_test.core": {"status": "PASS"},
            "component_test.platform": {"status": "PASS"},
            "component_test.multi-repo": {"status": "PASS"},
            "bom_validation": {"status": "FAIL"},
            "dependency_graph": {"status": "PASS"},
            "contract_pins": {"status": "PASS"},
        }
        base["runtime"]["all_zero_pollers"] = False
        base["runtime"]["any_pollers"] = False
        base["sql"]["summary_source_sha"] = SHA_A
    return base


def test_derive_service_profile_and_service_contracts_matrix(monkeypatch, tmp_path) -> None:
    services = list(st.SERVICE_CATALOG) + [
        {"id": "unknown-service", "name": "Unknown", "source_paths": []}
    ]
    for kind in ("empty", "healthy", "blocked", "mixed"):
        facts = _synthetic_facts(kind)
        root = tmp_path if kind == "empty" else ROOT
        for service in services:
            profile = st._derive_service_profile(service, facts, root)
            assert set(profile) == {
                "static",
                "local_integration",
                "live_integration",
                "end_to_end",
                "runtime",
                "evidence_refs",
                "notes",
            }
            assert profile["runtime"]["health"]
            assert profile["runtime"]["readiness"] in st.READINESS_STATUSES

    # Explicit branch coverage for contracts metadata + contract scan modes and cache.
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "mod.py").write_text(
        "refs alphadev.sample.v1 alphadev.other/thing alphadev.factory.item\n", encoding="utf-8"
    )
    facts = _synthetic_facts("healthy")
    facts["_repo_root"] = root
    facts["_scan_cache"] = {}
    facts["factory_contract_ids"] = {"alphadev.factory.item"}
    facts["evidence_index"] = {
        "schema": "alpha-wiki.operations.evidence-index/v1",
        "entries": [],
        "provided": ["not-known"],
    }
    svc_contracts = {
        "id": "contracts",
        "provided_mode": "all_schema_ids",
        "source_paths": ["src"],
        "consume_paths": ["src"],
    }
    got = st._service_contracts(svc_contracts, facts)
    assert got["provided"] == ["alphadev.sample.v1"]
    assert got["consumed"] == []
    # second call exercises cache hit
    assert st._service_contracts(svc_contracts, facts)["provided"] == ["alphadev.sample.v1"]

    factory_svc = {
        "id": "factory-svc",
        "provided_mode": "factory_source",
        "source_paths": ["src"],
    }
    assert st._service_contracts(factory_svc, facts)["provided"] == ["alphadev.factory.item"]

    literal_svc = {
        "id": "literal",
        "provided_mode": "source_literals",
        "provided_contracts": [
            "alphadev.sample.v1",
            "alphadev.other/thing",
            "alphadev.unknown/thing",
        ],
        "source_paths": ["src"],
    }
    assert st._service_contracts(literal_svc, facts)["provided"] == [
        "alphadev.other/thing",
        "alphadev.sample.v1",
    ]

    other_svc = {
        "id": "other",
        "provided_contracts": ["alphadev.sample.v1", "alphadev.nope/none"],
        "source_paths": ["src"],
    }
    other = st._service_contracts(other_svc, facts)
    assert other["provided"] == ["alphadev.sample.v1"]
    assert other["consumed"] == ["alphadev.other/thing"]

    no_cache_facts = dict(facts)
    no_cache_facts["_scan_cache"] = None
    assert st._scan_contract_ids_for_facts(no_cache_facts, "x", ["src"], set()) == set()
    assert st._scan_contract_ids_for_facts({"id": "x"}, "x", ["src"], set()) == set()

    # _release_info variants
    svc_release = {
        "id": "contracts",
        "repo_mode": "release",
        "release_component": "core",
    }
    info = st._release_info(svc_release, facts)
    assert info["git_sha"] == SHA_A and info["candidate_match"] is True
    assert "contracts/*.schema.json" in info["source_refs"]
    ext = st._release_info(
        {"id": "analytics", "repo_mode": "release", "release_component": "analytics"}, facts
    )
    assert ext["repository_ref"] == "alphadev-analytics"
    assert ext["co_located"] is False
    cur = st._release_info({"id": "git", "repo_mode": "current"}, facts)
    assert cur["candidate_match"] is True and st.LOCAL_GIT_PROBE_REF in cur["source_refs"]
    missing_release = dict(facts)
    missing_release["release"] = {"present": False}
    empty_release = st._release_info(svc_release, missing_release)
    assert empty_release["git_sha"] == "UNKNOWN"




def test_bom_dependency_check_and_derive_dependency_matrix(monkeypatch, tmp_path) -> None:
    root = ROOT
    # Direct BOM dependency check branches.
    source = {"id": "src", "release_component": "core"}
    target = {"id": "tgt", "release_component": "contracts"}
    assert st._bom_dependency_check(source, target, {"release": {"present": False}}) == (False, [], None)
    assert st._bom_dependency_check({"id": "src"}, target, {"release": {"present": True}}) == (False, [], None)
    release_base = {
        "present": True,
        "source_sha": SHA_A,
        "observed_at": OBSERVED,
        "bom_components": {"core": {"dependencies": {"contracts": "==1.0.0"}}},
        "checks": {},
    }
    ok0, refs0, reason0 = st._bom_dependency_check(source, target, {"release": release_base})
    assert ok0 is False and refs0 == ["release/integration-receipt.json#checks.dependency_graph"]
    assert "dependency_graph status=NOT_RUN" in reason0
    no_dep_release = copy.deepcopy(release_base)
    no_dep_release["bom_components"]["core"]["dependencies"] = {}
    assert st._bom_dependency_check(source, target, {"release": no_dep_release}) == (False, [], None)
    failed_graph = copy.deepcopy(release_base)
    failed_graph["checks"] = {"dependency_graph": {"status": "FAIL"}}
    ok, refs, reason = st._bom_dependency_check(source, target, {"release": failed_graph})
    assert ok is False and "dependency_graph status=FAIL" in reason
    pass_graph = copy.deepcopy(release_base)
    pass_graph["checks"] = {"dependency_graph": {"status": "PASS"}, "contract_pins": {"status": "PASS"}}
    ok2, refs2, reason2 = st._bom_dependency_check(source, target, {"release": pass_graph})
    assert ok2 is True and any("contract_pins" in ref for ref in refs2)
    assert "build dependency core->contracts" in reason2
    no_pins = copy.deepcopy(release_base)
    no_pins["checks"] = {"dependency_graph": {"status": "PASS"}}
    ok3, refs3, _ = st._bom_dependency_check(source, target, {"release": no_pins})
    assert ok3 is True and len(refs3) == 2

    all_targets = [
        "contracts",
        "git",
        "temporal",
        "railway",
        "harness2",
        "opencode",
        "codex",
        "gitlab",
        "github",
        "postgresql",
        "x-plan",
        "alpha-wiki",
        "platform",
        "governance",
        "console",
        "analytics",
        "multi-repo",
        "document-worker",
        "ci",
        "missing-service",
    ]
    for kind in ("empty", "healthy", "blocked", "mixed"):
        facts = _synthetic_facts(kind)
        if kind in ("healthy", "blocked", "mixed"):
            facts["release"]["checks"]["contract_pins"] = {"status": "PASS"}
            facts["release"]["checks"]["dependency_graph"] = {"status": "PASS"}
        profiles = {
            svc["id"]: st._derive_service_profile(
                svc, facts, ROOT if kind != "empty" else tmp_path
            )
            for svc in st.SERVICE_CATALOG
        }
        for svc in st.SERVICE_CATALOG:
            for dep_target, required, dep_kind in svc.get("dependencies", []):
                record = st._derive_dependency(
                    svc, dep_target, required, dep_kind, facts, profiles, profiles
                )
                assert record["service_id"] == dep_target
                assert record["connectivity"] in st.SERVICE_STATUSES
                assert record["verification"]["status"] == record["connectivity"]
                if record["connectivity"] in ("BLOCKED", "NOT_RUN", "FAIL"):
                    assert isinstance(record["owner"], str)
        source_svc = {"id": "source", "release_component": "core"}
        for target_id in all_targets:
            record = st._derive_dependency(
                source_svc, target_id, True, "runtime", facts, profiles, profiles
            )
            assert record["service_id"] == target_id
            assert record["reason"]
            assert record["evidence_refs"]

    # BOM fallback override and generic target readiness branches.
    facts = _synthetic_facts("healthy")
    facts["release"]["components"] = {"core": {"git_sha": SHA_A, "co_located": True}}
    facts["release"]["bom_components"] = {
        "core": {"git_sha": SHA_A, "dependencies": {"console": "==1.0.0"}}
    }
    facts["release"]["checks"]["dependency_graph"] = {"status": "PASS"}
    facts["release"]["checks"]["contract_pins"] = {"status": "PASS"}
    profiles = {
        svc["id"]: st._derive_service_profile(svc, facts, ROOT)
        for svc in st.SERVICE_CATALOG
    }
    bom_edge = st._derive_dependency(
        {"id": "source", "release_component": "core"},
        "console",
        True,
        "build",
        facts,
        profiles,
        profiles,
    )
    assert bom_edge["connectivity"] == "PASS"
    assert "Release candidate BOM pins" in bom_edge["reason"]

    custom_profiles = {
        "t-ready": {"runtime": {"readiness": "READY", "evidence_ref": "ref-r"}},
        "t-degraded": {
            "runtime": {
                "readiness": "DEGRADED",
                "reason": "degraded reason",
                "observed_at": OBSERVED,
                "evidence_ref": "ref-d",
            }
        },
        "t-blocked": {
            "runtime": {"readiness": "BLOCKED", "reason": "blocked reason"}
        },
        "t-not-run": {
            "runtime": {"readiness": "NOT_RUN", "reason": "not-run reason"}
        },
        "t-unknown": {"runtime": {"readiness": "UNKNOWN"}},
    }
    for target_id, expected in (
        ("t-ready", "PASS"),
        ("t-degraded", "PARTIAL"),
        ("t-blocked", "BLOCKED"),
        ("t-not-run", "NOT_RUN"),
        ("t-unknown", "UNKNOWN"),
    ):
        record = st._derive_dependency(
            {"id": "source"}, target_id, False, "runtime", facts, custom_profiles, custom_profiles
        )
        assert record["connectivity"] == expected

    # Alpha-wiki/document-worker/ci profile branches in else/readiness paths.
    for target_id, readiness in (
        ("alpha-wiki", "DEGRADED"),
        ("alpha-wiki", "UNKNOWN"),
        ("document-worker", "DEGRADED"),
        ("document-worker", "UNKNOWN"),
        ("ci", "NOT_RUN"),
        ("ci", "UNKNOWN"),
        ("governance", "DEGRADED"),
        ("governance", "UNKNOWN"),
    ):
        custom = {target_id: {"runtime": {"readiness": readiness, "evidence_ref": "ref"}}}
        record = st._derive_dependency(
            {"id": "source"}, target_id, True, "runtime", facts, custom, custom
        )
        assert record["connectivity"] in st.SERVICE_STATUSES


# module-level alias for tests referencing local ref string
def test_source_rows_record_provenance_and_summary_validator(monkeypatch, tmp_path) -> None:
    root, ev_root = _make_full_repo(tmp_path)
    def fake_snapshot(repo_root: Path) -> dict:
        if repo_root == root:
            return {
                "available": True,
                "head_sha": SHA_A,
                "branch": "main",
                "dirty": False,
                "dirty_count": 0,
                "head_ts": OBSERVED,
                "head_subject": "fixture",
                "repo_ref": "repo",
            }
        return {
            "available": False,
            "head_sha": "UNKNOWN",
            "branch": None,
            "dirty": None,
            "dirty_count": None,
            "head_ts": None,
            "head_subject": None,
            "repo_ref": "nothing",
        }

    monkeypatch.setattr(st, "_git_snapshot", fake_snapshot)
    facts = st._derive_facts(
        root,
        observed_at=OBSERVED,
        evidence_root=ev_root,
        max_age_seconds=86400,
        use_evidence_index=True,
    )
    rows = st._source_rows(facts, root)
    assert any(row["ref"] == "docs/operations/RUNTIME_REGISTRY.md" and row["status"] == "PRESENT" for row in rows)
    assert any(row["ref"] == "contracts/*.schema.json" and row["status"] == "PRESENT" for row in rows)
    evidence_row = next(row for row in rows if row["ref"].endswith("runtime-status-receipt.json"))
    assert evidence_row["freshness"] == "CURRENT" and evidence_row["candidate_match"] is True

    # Missing repository files and stale/wrong-SHA evidence branch.
    missing_facts = st._derive_facts(
        tmp_path / "nothing",
        observed_at=OBSERVED,
        evidence_root=None,
        max_age_seconds=10,
        use_evidence_index=True,
    )
    missing_rows = st._source_rows(missing_facts, tmp_path)
    assert all(row["status"] in ("MISSING", "UNKNOWN") for row in missing_rows)
    stale_facts = st._derive_facts(
        root,
        observed_at="2026-12-30T00:00:00Z",
        evidence_root=ev_root,
        max_age_seconds=10,
        use_evidence_index=True,
    )
    stale_evidence = next(
        row
        for row in st._source_rows(stale_facts, root)
        if row["ref"].endswith("runtime-status-receipt.json")
    )
    assert stale_evidence["freshness"] == "STALE" and stale_evidence["status"] == "STALE"
    wrong_sha_facts = copy.deepcopy(facts)
    wrong_sha_facts["evidence"]["runtime"]["bound_sha"] = SHA_B
    wrong_sha_row = next(
        row
        for row in st._source_rows(wrong_sha_facts, root)
        if row["ref"].endswith("runtime-status-receipt.json")
    )
    assert wrong_sha_row["candidate_match"] is False
    assert "wrong-SHA" in wrong_sha_row["detail"]

    prov = st._record_provenance(
        observed_at=OBSERVED,
        bound_sha=SHA_A,
        candidate_match=True,
        candidate_sha=SHA_A,
        doc_observed_at=OBSERVED,
        max_age_seconds=86400,
    )
    assert prov["freshness"] == "CURRENT" and prov["bound_sha"] == SHA_A
    prov2 = st._record_provenance(
        observed_at=None,
        bound_sha="bad",
        candidate_match="bad",
        candidate_sha=SHA_A,
        doc_observed_at=OBSERVED,
        max_age_seconds=86400,
    )
    assert prov2["freshness"] == "UNKNOWN" and prov2["bound_sha"] is None and prov2["candidate_match"] is None

    summary = st._validate_generated_summary(
        [
            {
                "required": True,
                "runtime": {"readiness": "READY"},
                "dependencies": [
                    {"required": True, "connectivity": "PASS"},
                    {"required": False, "connectivity": "UNKNOWN"},
                    "not-a-dict",
                ],
            },
            {"required": False, "runtime": {"readiness": "WEIRD"}, "dependencies": []},
        ]
    )
    assert summary["services_total"] == 2
    assert summary["links_total"] == 2 and summary["required_links_total"] == 1
    assert summary["connectivity_counts"]["PASS"] == 1
    assert summary["readiness_counts"]["READY"] == 1


# ---------------------------------------------------------------------------
# collection, validation, CLI
# ---------------------------------------------------------------------------


def test_catalog_self_check_errors_and_scan_edges(monkeypatch, tmp_path) -> None:
    import os

    invalid_catalogs = [
        ({"id": "Bad"},),
        ({"id": "a"}, {"id": "a"}),
        ({"id": "a", "dependencies": [("missing", True, "runtime")]},),
        ({"id": "a", "dependencies": [("a", True, "runtime")]},),
        ({"id": "a", "dependencies": [("b", "yes", "runtime")]}, {"id": "b"}),
        ({"id": "a", "dependencies": [("b", True, "bogus")]}, {"id": "b"}),
    ]
    for catalog in invalid_catalogs:
        with monkeypatch.context() as mp:
            mp.setattr(st, "SERVICE_CATALOG", catalog)
            with pytest.raises(ValueError):
                st._catalog_self_check()

    # scan edges: direct file, unreadable file, scan limit
    root = tmp_path
    src = root / "src"
    src.mkdir()
    (src / "a.py").write_text("alphadev.sample.v1", encoding="utf-8")
    (src / "b.py").write_text("alphadev.other/thing", encoding="utf-8")
    assert st._scan_contract_ids(root, ["src/a.py"], {"alphadev.sample.v1"}) == {"alphadev.sample.v1"}
    with monkeypatch.context() as mp:
        mp.setattr(st, "MAX_SCAN_FILES", 1)
        assert st._scan_contract_ids(root, ["src"], {"alphadev.sample.v1"}) == {"alphadev.sample.v1"}

    original_read_text = Path.read_text
    original_stat = Path.stat

    def flaky_read_text(self, *args, **kwargs):
        if self.name == "b.py":
            raise OSError("unreadable")
        return original_read_text(self, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "read_text", flaky_read_text)
        assert st._scan_contract_ids(root, ["src"], {"alphadev.sample.v1"}) == {"alphadev.sample.v1"}

    # factory oversized and unreadable skip branches (Python 3.12/3.14 stat contract safe)
    factory = root / "factory"
    factory.mkdir()
    (factory / "big.py").write_text("agent-factory.big/item", encoding="utf-8")
    (factory / "bad.toml").write_text("agent-factory.bad/toml", encoding="utf-8")
    (factory / "good.md").write_text("agent-factory.good/doc", encoding="utf-8")

    def oversized_factory_stat(self, *args, **kwargs):
        real_st = original_stat(self, *args, **kwargs)
        if self.name == "big.py":
            values = list(real_st)
            values[6] = 2 * 1024 * 1024  # os.stat_result index 6 is st_size
            return os.stat_result(tuple(values))
        return real_st

    def flaky_factory_read(self, *args, **kwargs):
        if self.name == "bad.toml":
            raise OSError("unreadable")
        return original_read_text(self, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "stat", oversized_factory_stat)
        mp.setattr(Path, "read_text", flaky_factory_read)
        assert st._factory_contract_ids(root) == {"agent-factory.good/doc"}


def test_collect_service_connectivity_errors_and_branches(monkeypatch, tmp_path) -> None:
    with pytest.raises(ValueError, match="repository root is not a directory"):
        st.collect_service_connectivity(tmp_path / "missing", observed_at=OBSERVED)
    with pytest.raises(ValueError, match="max_age_seconds"):
        st.collect_service_connectivity(FIXTURE_REPO, observed_at=OBSERVED, max_age_seconds=-1)
    with pytest.raises(ValueError, match="max_age_seconds"):
        st.collect_service_connectivity(FIXTURE_REPO, observed_at=OBSERVED, max_age_seconds=True)
    with pytest.raises(ValueError, match="observed_at must be"):
        st.collect_service_connectivity(FIXTURE_REPO, observed_at="bad", max_age_seconds=10)

    monkeypatch.setattr(
        st,
        "_git_snapshot",
        lambda repo: {
            "available": False,
            "head_sha": "UNKNOWN",
            "branch": None,
            "dirty": None,
            "dirty_count": None,
            "head_ts": None,
            "head_subject": None,
            "repo_ref": "empty",
        },
    )
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ValueError, match="observed_at is required"):
        st.collect_service_connectivity(empty)
    doc = st.collect_service_connectivity(empty, observed_at=OBSERVED, max_age_seconds=10)
    assert doc["candidate_sha"] == "UNKNOWN"
    assert doc["validation"]["status"] == "PASS", doc["validation"]["errors"]
    assert any("RUNTIME_REGISTRY.md not found" in note for note in doc["notes"])
    assert any("Release candidate manifest" in note for note in doc["notes"])
    assert any("EVIDENCE_INDEX.json missing" in note for note in doc["notes"])
    git_service = next(s for s in doc["services"] if s["id"] == "git")
    assert git_service["runtime"]["health"] == "GIT_UNAVAILABLE"
    assert git_service["qualification"]["static"] == "UNKNOWN"
    assert st.validate_service_connectivity(st.collect(FIXTURE_REPO, observed_at=OBSERVED)) == []

    # Present everything: full repo + evidence root from helper.
    root, ev_root = _make_full_repo(tmp_path / "fullcase")

    def snapshot(repo: Path) -> dict:
        if repo == root:
            return {
                "available": True,
                "head_sha": SHA_A,
                "branch": "main",
                "dirty": False,
                "dirty_count": 0,
                "head_ts": OBSERVED,
                "head_subject": "fixture",
                "repo_ref": "repo",
            }
        return {
            "available": False,
            "head_sha": "UNKNOWN",
            "branch": None,
            "dirty": None,
            "dirty_count": None,
            "head_ts": None,
            "head_subject": None,
            "repo_ref": "repo",
        }

    monkeypatch.setattr(st, "_git_snapshot", snapshot)
    full = st.collect_service_connectivity(
        root,
        observed_at=OBSERVED,
        evidence_root=ev_root,
        max_age_seconds=86400,
        use_evidence_index=True,
    )
    assert full["candidate_sha"] == SHA_A
    services = {s["id"]: s for s in full["services"]}
    assert set(services["contracts"]["contracts"]["provided"]) == {
        "alpha-wiki.sample/ref",
        "alphadev.sample.v1",
    }
    assert services["temporal"]["runtime"]["readiness"] == "READY"
    assert services["railway"]["runtime"]["readiness"] == "READY"
    assert services["x-plan"]["runtime"]["health"] == "READ_ONLY_AUTH_VERIFIED_WRITES_NOT_AUTHORIZED"
    assert services["postgresql"]["runtime"]["readiness"] == "BLOCKED"
    assert full["validation"]["status"] == "PASS", full["validation"]["errors"]

    # Evidence root as Path and use_evidence_index False branch.
    full_no_index = st.collect_service_connectivity(
        root,
        observed_at=OBSERVED,
        evidence_root=str(ev_root),
        max_age_seconds=86400,
        use_evidence_index=False,
    )
    assert full_no_index["validation"]["status"] == "PASS"
    assert any(row["ref"] == "EVIDENCE_INDEX:EV-V6-A04-RUNTIME:runtime-status-receipt.json" for row in full_no_index["sources"])


def test_validate_service_connectivity_error_matrix(monkeypatch) -> None:
    base = st.collect_service_connectivity(FIXTURE_REPO, observed_at=OBSERVED)
    assert st.validate_service_connectivity(base) == []
    assert st.validate_service_connectivity([]) == ["document must be a JSON object"]

    def errors(mutator) -> list[str]:
        doc = copy.deepcopy(base)
        mutator(doc)
        return st.validate_service_connectivity(doc)

    def expect(mutator, needle: str) -> None:
        found = errors(mutator)
        assert any(needle in err for err in found), (needle, found)

    expect(lambda d: d.__setitem__("schema", "bad"), "schema must be")
    expect(lambda d: d.__setitem__("observed_at", "bad"), "observed_at must be a UTC timestamp")
    expect(lambda d: d.__setitem__("candidate_sha", "bad"), "candidate_sha must be 40-hex")
    expect(lambda d: d.pop("sources"), "missing top-level field sources")
    expect(lambda d: d.__setitem__("score", 1), "forbidden scoring key at $.score")
    expect(lambda d: d["services"][0].__setitem__("ranking", {"overall_score": 1}), "forbidden scoring key")

    expect(lambda d: d.__setitem__("sources", []), "sources must be a non-empty array")
    expect(lambda d: d.__setitem__("sources", ["bad"]), "sources[0] must be an object")
    expect(lambda d: d["sources"][0].pop("ref"), "sources[0] missing ref")
    expect(lambda d: d["sources"][0].__setitem__("status", "BAD"), "sources[0].status invalid")
    expect(lambda d: d["sources"][0].__setitem__("sha256", "bad"), "sources[0].sha256 invalid")
    expect(lambda d: d["sources"][0].__setitem__("observed_at", "bad"), "sources[0].observed_at invalid")
    expect(lambda d: d["sources"][0].__setitem__("freshness", "BAD"), "sources[0].freshness invalid")

    expect(lambda d: d.__setitem__("services", []), "services must be a non-empty array")
    expect(lambda d: d["services"].append("not-a-service"), "services[20] must be an object")

    def mutate_service_field(mutator, needle):
        def apply(doc):
            service = next(s for s in doc["services"] if s.get("dependencies"))
            mutator(service)
        expect(apply, needle)

    mutate_service_field(lambda s: s.__setitem__("id", "Bad ID"), ".id invalid")
    expect(lambda d: d["services"].append(copy.deepcopy(d["services"][0])), "duplicate service id")
    mutate_service_field(lambda s: s.pop("name"), "missing required field name")
    mutate_service_field(lambda s: s.__setitem__("name", ""), "name must be non-empty string")
    mutate_service_field(lambda s: s.__setitem__("component", ""), "component must be non-empty string")
    mutate_service_field(lambda s: s.__setitem__("required", "yes"), "required must be boolean")
    mutate_service_field(lambda s: s.__setitem__("repository_ref", 5), "repository_ref must be string or null")
    mutate_service_field(lambda s: s.__setitem__("git_sha", "bad"), "git_sha invalid")
    mutate_service_field(lambda s: s.__setitem__("artifact_digest", "bad"), "artifact_digest invalid")
    mutate_service_field(lambda s: s.__setitem__("contracts", []), "contracts must be object")
    mutate_service_field(lambda s: s["contracts"].__setitem__("provided", "bad"), "contracts.provided must be array of strings")
    mutate_service_field(lambda s: s["contracts"].__setitem__("provided", ["a", "a"]), "contains duplicate contract ids")
    mutate_service_field(lambda s: s["contracts"].__setitem__("consumed", [1]), "contracts.consumed must be array of strings")
    mutate_service_field(lambda s: s.__setitem__("dependencies", {}), "dependencies must be array")
    mutate_service_field(lambda s: s["dependencies"].append("bad"), "dependencies[3] must be object")
    mutate_service_field(lambda s: s["dependencies"][0].__setitem__("service_id", "bad id"), "service_id invalid")
    mutate_service_field(lambda s: s["dependencies"][0].__setitem__("service_id", s["id"]), "self dependency")
    mutate_service_field(lambda s: s["dependencies"].append(copy.deepcopy(s["dependencies"][0])), "duplicate dependency link")
    mutate_service_field(lambda s: s["dependencies"][0].__setitem__("required", "yes"), "required must be boolean")
    mutate_service_field(lambda s: s["dependencies"][0].__setitem__("connectivity", "BAD"), "connectivity invalid")
    mutate_service_field(lambda s: s["dependencies"][0].pop("evidence_ref"), "evidence_ref must be non-empty string")
    mutate_service_field(lambda s: s["dependencies"][0].__setitem__("observed_at", "bad"), "observed_at invalid")
    mutate_service_field(lambda s: s["dependencies"][0].__setitem__("verification", "bad"), "verification must be object")
    mutate_service_field(lambda s: s["dependencies"][0]["verification"].__setitem__("kind", "bad"), "verification.kind invalid")
    mutate_service_field(lambda s: s["dependencies"][0]["verification"].__setitem__("status", "BAD"), "verification.status invalid")
    mutate_service_field(lambda s: s["dependencies"][0]["verification"].__setitem__("status", "BLOCKED" if s["dependencies"][0]["connectivity"] != "BLOCKED" else "PASS"), "verification.status must match connectivity")
    mutate_service_field(lambda s: s["dependencies"][0]["verification"].__setitem__("ref", 5), "verification.ref must be string or null")
    mutate_service_field(lambda s: s["dependencies"][0]["verification"].__setitem__("reason", ""), "verification.reason must be non-empty string")
    mutate_service_field(
        lambda s: s["dependencies"][0].update(
            {
                "required": True,
                "connectivity": "PASS",
                "verification": {**s["dependencies"][0]["verification"], "status": "PASS", "ref": ""},
            }
        ),
        "required link needs executable test/check ref or explicit BLOCKED/NOT_RUN reason",
    )
    mutate_service_field(
        lambda s: s["dependencies"][0].update(
            {
                "required": True,
                "connectivity": "PASS",
                "evidence_ref": "",
                "verification": {**s["dependencies"][0]["verification"], "status": "PASS", "ref": "r", "reason": "ok"},
            }
        ),
        "required PASS link",
    )
    mutate_service_field(
        lambda s: s["dependencies"][0].update(
            {
                "connectivity": "BLOCKED",
                "verification": {**s["dependencies"][0]["verification"], "status": "BLOCKED", "reason": "blocked", "ref": "r"},
            }
        ),
        "blocked/not-run/fail link must state owner",
    )

    # The summary validator assumes each service has a dict runtime; patch it
    # only for the malformed-runtime type branch so the structural error is observable.
    zero_summary = {
        "services_total": 0,
        "required_services_total": 0,
        "links_total": 0,
        "required_links_total": 0,
        "connectivity_counts": {},
        "readiness_counts": {},
    }
    monkeypatch.setattr(st, "_validate_generated_summary", lambda services: zero_summary)
    mutate_service_field(lambda s: s.__setitem__("runtime", "bad"), "runtime must be object")
    monkeypatch.undo()
    mutate_service_field(lambda s: s["runtime"].__setitem__("health", ""), "runtime.health must be non-empty string")
    mutate_service_field(lambda s: s["runtime"].__setitem__("readiness", "BAD"), "runtime.readiness invalid")
    mutate_service_field(lambda s: s["runtime"].__setitem__("observed_at", "bad"), "runtime.observed_at invalid")
    mutate_service_field(lambda s: s.__setitem__("performance", "bad"), "performance must be object")
    mutate_service_field(lambda s: s["performance"].__setitem__("latency_p50_ms", -1), "latency_p50_ms must be null or non-negative number")
    mutate_service_field(lambda s: s["performance"].__setitem__("error_rate", 1.5), "error_rate must be <= 1")
    mutate_service_field(lambda s: s.__setitem__("qualification", "bad"), "qualification must be object")
    mutate_service_field(lambda s: s["qualification"].__setitem__("static", "BAD"), "qualification.static invalid")
    mutate_service_field(lambda s: s.__setitem__("evidence_refs", []), "evidence_refs must be non-empty array of strings")
    mutate_service_field(lambda s: s.__setitem__("source_refs", [1]), "source_refs must be non-empty array of strings")
    mutate_service_field(lambda s: s.__setitem__("provenance", "bad"), "provenance must be object")
    mutate_service_field(lambda s: s["provenance"].__setitem__("freshness", "BAD"), "provenance.freshness invalid")
    mutate_service_field(lambda s: s["provenance"].__setitem__("observed_at", "bad"), "provenance.observed_at invalid")
    mutate_service_field(lambda s: s["provenance"].__setitem__("bound_sha", "bad"), "provenance.bound_sha invalid")

    # Cross-service target missing, required flag mismatch, missing required dependency.
    def unknown_target(doc):
        svc = next(s for s in doc["services"] if s.get("dependencies"))
        svc["dependencies"][0]["service_id"] = "ghost-service"

    expect(unknown_target, "dependency target missing from services: ghost-service")

    catalog = {c["id"]: c for c in st.SERVICE_CATALOG}
    target_service = None
    required_dep = None
    for svc in base["services"]:
        for target, required, kind in catalog[svc["id"]].get("dependencies", []):
            if required:
                target_service = svc["id"]
                required_dep = src_dep = (target, kind)
                break
        if target_service:
            break
    assert target_service and required_dep
    target, _kind = required_dep

    def flag_mismatch(doc):
        svc = next(s for s in doc["services"] if s["id"] == target_service)
        dep = next(d for d in svc["dependencies"] if d["service_id"] == target)
        dep["required"] = not dep["required"]

    expect(flag_mismatch, f"dependency link {target_service}->{target} required flag mismatch")

    def missing_required_dep(doc):
        svc = next(s for s in doc["services"] if s["id"] == target_service)
        svc["dependencies"] = [d for d in svc["dependencies"] if d["service_id"] != target]

    expect(missing_required_dep, f"missing required dependency link {target_service}->{target}")

    def missing_service(doc):
        doc["services"] = [s for s in doc["services"] if s["id"] != "git"]

    expect(missing_service, "required catalog service missing: git")

    expect(lambda d: d.__setitem__("summary", "bad"), "summary must be object")
    expect(lambda d: d["summary"].__setitem__("services_total", -1), "summary.services_total must be non-negative integer")
    expect(lambda d: d["summary"].__setitem__("services_total", True), "summary.services_total must be non-negative integer")
    expect(lambda d: d["summary"].__setitem__("connectivity_counts", "bad"), "summary.connectivity_counts must be object")
    expect(lambda d: d["summary"].__setitem__("readiness_counts", "bad"), "summary.readiness_counts must be object")
    for key in ("services_total", "required_services_total", "links_total", "required_links_total"):
        expect(lambda d, k=key: d["summary"].__setitem__(k, d["summary"][k] + 100), f"summary.{key} does not match")
    expect(
        lambda d: d["summary"]["connectivity_counts"].__setitem__("PASS", d["summary"]["connectivity_counts"].get("PASS", 0) + 1),
        "summary.connectivity_counts does not match",
    )
    expect(
        lambda d: d["summary"]["readiness_counts"].__setitem__("READY", d["summary"]["readiness_counts"].get("READY", 0) + 1),
        "summary.readiness_counts does not match",
    )
    expect(lambda d: d.__setitem__("notes", "bad"), "notes must be array of strings")
    expect(lambda d: d.__setitem__("notes", [1]), "notes must be array of strings")
    expect(lambda d: d.__setitem__("validation", "bad"), "validation must be object")
    expect(lambda d: d["validation"].__setitem__("status", "BAD"), "validation.status invalid")
    expect(lambda d: d["validation"].__setitem__("errors", "bad"), "validation.errors must be array")


def test_iter_links_list_services_atomic_write_and_cli(monkeypatch, tmp_path, capsys) -> None:
    assert st.iter_links(None) == []
    assert st.iter_links({"services": "bad"}) == []
    links = st.iter_links({"services": ["bad", {"id": "a", "dependencies": [1, {"service_id": "b"}]}]})
    assert links == [{"service_id": "a", "dependency_service_id": "b"}]
    assert st._json_bytes({"b": 1, "a": 2}) == b'{\n  "a": 2,\n  "b": 1\n}\n'
    target = tmp_path / "out" / "doc.json"
    st._atomic_write(target, b"{}\n")
    assert target.read_bytes() == b"{}\n"
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(OSError):
        st._atomic_write(blocker / "child.json", b"{}")

    no_root = st.list_services()
    assert len(no_root) == len(st.SERVICE_CATALOG)
    assert all(item["registry_row_present"] is None for item in no_root)
    listed = st.list_services(FIXTURE_REPO)
    assert any(item["registry_row_present"] for item in listed if item["registry_rows"])
    missing = st.list_services(tmp_path / "does-not-exist")
    assert all(item["registry_row_present"] is False for item in missing)

    # CLI collect branches
    assert st.main(["collect", "--max-age-seconds", "-1"]) == 2
    assert "must be >= 0" in capsys.readouterr().err
    assert st.main(["collect", "--repo-root", str(FIXTURE_REPO), "--observed-at", "bad"]) == 2
    assert "observed_at" in capsys.readouterr().err
    monkeypatch.setattr(
        st, "collect_service_connectivity", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    assert st.main(["collect", "--repo-root", str(FIXTURE_REPO)]) == 2
    assert "boom" in capsys.readouterr().err
    monkeypatch.undo()

    out = tmp_path / "collect.json"
    assert st.main(
        ["collect", "--repo-root", str(FIXTURE_REPO), "--observed-at", OBSERVED, "--output", str(out)]
    ) == 0
    collected = json.loads(out.read_text(encoding="utf-8"))
    assert collected["schema"] == st.SCHEMA
    assert "boom" not in capsys.readouterr().err

    buf = io.BytesIO()
    monkeypatch.setattr(st.sys, "stdout", SimpleNamespace(buffer=buf))
    assert st.main(["collect", "--repo-root", str(FIXTURE_REPO), "--observed-at", OBSERVED]) == 0
    assert json.loads(buf.getvalue().decode("utf-8"))["schema"] == st.SCHEMA
    monkeypatch.undo()

    blocker2 = tmp_path / "blocker2"
    blocker2.write_text("x", encoding="utf-8")
    assert st.main(
        ["collect", "--repo-root", str(FIXTURE_REPO), "--observed-at", OBSERVED, "--output", str(blocker2 / "x.json")]
    ) == 2
    assert "unable to write output" in capsys.readouterr().err

    # CLI validate branches
    doc_path = out
    assert st.main(["validate", "--input", str(tmp_path / "missing.json")]) == 2
    assert "file not found" in capsys.readouterr().err
    broken = tmp_path / "broken.json"
    broken.write_text("{bad", encoding="utf-8")
    assert st.main(["validate", "--input", str(broken)]) == 2
    invalid_doc = copy.deepcopy(collected)
    invalid_doc["schema"] = "bad"
    invalid_path = tmp_path / "invalid.json"
    _write_json(invalid_path, invalid_doc)
    assert st.main(["validate", "--input", str(invalid_path)]) == 1
    out_summary = tmp_path / "validate.json"
    assert st.main(["validate", "--input", str(doc_path), "--output", str(out_summary)]) == 0
    assert json.loads(out_summary.read_text(encoding="utf-8"))["valid"] is True
    buf2 = io.BytesIO()
    monkeypatch.setattr(st.sys, "stdout", SimpleNamespace(buffer=buf2))
    assert st.main(["validate", "--input", str(doc_path)]) == 0
    assert json.loads(buf2.getvalue().decode("utf-8"))["valid"] is True
    monkeypatch.undo()
    assert st.main(["validate", "--input", str(doc_path), "--output", str(blocker2 / "s.json")]) == 2
    assert "unable to write output" in capsys.readouterr().err

    # CLI list-services branches
    out_list = tmp_path / "services.json"
    assert st.main(["list-services", "--repo-root", str(FIXTURE_REPO), "--output", str(out_list)]) == 0
    assert len(json.loads(out_list.read_text(encoding="utf-8"))["services"]) == len(st.SERVICE_CATALOG)
    buf3 = io.BytesIO()
    monkeypatch.setattr(st.sys, "stdout", SimpleNamespace(buffer=buf3))
    assert st.main(["list-services", "--repo-root", str(FIXTURE_REPO)]) == 0
    assert "services" in json.loads(buf3.getvalue().decode("utf-8"))
    monkeypatch.undo()
    assert st.main(["list-services", "--repo-root", str(FIXTURE_REPO), "--output", str(blocker2 / "l.json")]) == 2
    assert "unable to write output" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        st.main([])
