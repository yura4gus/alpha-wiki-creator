"""AD-03E Wave 3 in-process tests for tools/governance_data.py uncovered branches.

All JSON artifacts and outputs live under tmp_path. governance_data is a pure
stdlib JSON normalizer; no databases, network or user telemetry stores are used.
"""

from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from tools import governance_data as gd

SHA = "1" * 40
SHA2 = "2" * 40
SHA3 = "3" * 40
DIGEST64 = "a" * 64
AS_OF = "2026-12-23T21:00:00Z"
OBS = "2026-12-23T20:30:00Z"


def _write_json(path: Path, payload: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return path


def _base_artifact(**overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "schema": "custom.wave3-receipt/v1",
        "source_id": "wave3-test-source",
        "project": "X2B",
        "observed_at_utc": OBS,
        "source_sha": SHA,
        "candidate_sha": SHA,
        "evidence": [{"kind": "receipt", "reference": "evidence/wave3/receipt.json", "status": "VERIFIED"}],
    }
    doc.update(overrides)
    return doc


def _ctx_for(source_id: str = "src", observed_at: str | None = OBS) -> dict[str, Any]:
    return {
        "source_id": source_id,
        "source_path": f"/virtual/{source_id}.json",
        "content_digest": "d" * 64,
        "artifact_schema": "test/v1",
        "observed_at": observed_at,
        "source_sha": SHA,
        "candidate_sha": SHA,
        "project_id": "X2B",
        "historical": False,
        "max_age_seconds": 86400,
        "evidence_refs": [],
        "record_refs": set(),
    }


def _norm(as_of: str | None = AS_OF, candidate: str | None = None) -> gd._Normalizer:
    return gd._Normalizer(as_of=as_of, target_candidate_sha=candidate, max_age_seconds=3600)


# ---------------------------------------------------------------------------
# Primitive helpers
# ---------------------------------------------------------------------------


def test_primitive_sanitize_first_text_int_float_bool() -> None:
    long_text = "x" * 50
    assert gd._sanitize(long_text, limit=10) == "x" * 9 + "…"
    assert gd._sanitize("ghp_" + "a" * 20 + " rest", limit=400) == "[REDACTED] rest"
    assert gd._sanitize(None) == ""

    assert gd._first_text(True, None, "  ", 42, "later") == "42"
    assert gd._first_text(3.25) == "3.25"
    assert gd._first_text(True, None, "") is None

    assert gd._int_or_none(True) is None
    assert gd._int_or_none(None) is None
    assert gd._int_or_none(5) == 5
    assert gd._int_or_none(-1) is None
    assert gd._int_or_none(4.0) == 4
    assert gd._int_or_none(4.5) is None
    assert gd._int_or_none(-2.0) is None
    assert gd._int_or_none(float("inf")) is None
    assert gd._int_or_none(" 017 ") == 17
    assert gd._int_or_none("-3") is None
    assert gd._int_or_none("abc") is None
    assert gd._int_or_none([]) is None

    assert gd._float_or_none(False) is None
    assert gd._float_or_none(None) is None
    assert gd._float_or_none(" 85.5% ") == 85.5
    assert gd._float_or_none(" % ") is None
    assert gd._float_or_none("not-a-number") is None
    assert gd._float_or_none(float("nan")) is None
    assert gd._float_or_none("inf") is None
    assert gd._float_or_none([]) is None
    assert gd._float_or_none(12) == 12.0

    assert gd._bool_or_none(True) is True
    assert gd._bool_or_none(1) is True
    assert gd._bool_or_none(0) is False
    assert gd._bool_or_none("Yes") is True
    assert gd._bool_or_none("ON") is True
    assert gd._bool_or_none("n") is False
    assert gd._bool_or_none(" Off ") is False
    assert gd._bool_or_none(2) is None
    assert gd._bool_or_none("maybe") is None


def test_primitive_parse_dt_and_iso_variants() -> None:
    assert gd._parse_dt(True) is None
    assert gd._parse_dt(0) is None
    assert gd._parse_dt(-10) is None
    assert gd._parse_dt(1_700_000_000) == datetime.fromtimestamp(1_700_000_000, tz=timezone.utc)
    # Millisecond epoch (> 1e11) converted by dividing by 1000.
    assert gd._parse_dt(1_700_000_000_000) == datetime.fromtimestamp(1_700_000_000, tz=timezone.utc)
    assert gd._parse_dt(1e25) is None  # OverflowError / ValueError handled

    assert gd._parse_dt([]) is None
    assert gd._parse_dt("   ") is None
    assert gd._parse_dt("not-a-date") is None
    naive = gd._parse_dt("2026-12-23T20:00:00")
    assert naive is not None and naive.tzinfo == timezone.utc
    assert gd._normalize_iso("2026-12-23T20:00:00z") == "2026-12-23T20:00:00Z"
    assert gd._normalize_iso("bad") is None


def test_project_sha_status_historical_extractors() -> None:
    assert gd._first_key_value("not-dict", ["a"]) == (None, None)
    assert gd._first_key_value({"a": None, "b": 2}, ["a", "b"]) == ("b", 2)
    assert gd._first_key_value({"a": None}, ["a"]) == (None, None)

    assert gd._normalize_project({"key": "x2b"}) == "X2B"
    assert gd._normalize_project({"name": "ai-infra"}) == "AI-Infra"
    assert gd._extract_project({"repository": {"project": "4prime"}}) == "4Prime"
    assert gd._extract_project({"repo": {"project_id": "alpha-wiki"}}) == "Alpha-Wiki"
    assert gd._extract_project({"project": "", "repo": {"project": "unknown-proj"}}) == "unknown-proj"

    ids = gd._extract_project_ids(
        {"projects": ["x2b", {"id": "4prime"}, "x2b", None], "project_ids": "ai-infra", "projectId": "4Prime"}
    )
    assert ids == ["4Prime", "X2B", "AI-Infra"]
    assert gd._extract_project_ids({}) == []

    assert gd._extract_observed_at({"meta": {"timestamp": "2026-12-23T18:00:00Z"}}) == "2026-12-23T18:00:00Z"
    assert gd._extract_observed_at({"metadata": {"observed_at": "invalid"}}) is None

    assert gd._extract_source_sha("not-dict") is None
    assert gd._extract_source_sha({"git": {"sha": SHA.upper(), "head_sha": SHA2}}) == SHA
    assert gd._extract_source_sha({"source": {"commit": "bad"}}) is None
    assert gd._extract_candidate_sha(123) is None
    assert gd._extract_candidate_sha({"candidate": {"commit_sha": SHA3}}) == SHA3
    assert gd._extract_candidate_sha({"change": {"head_sha": SHA2}}) == SHA2

    assert gd._verification_status(True) == "PASS"
    assert gd._verification_status(False) == "FAIL"
    assert gd._verification_status("fail-fast") == "FAIL"
    assert gd._verification_status("weird-unknown-value", default="NOT_RUN") == "NOT_RUN"
    assert gd._verification_for("not-a-dict", {"status": "OK"}, default="UNKNOWN") == "PASS"
    assert gd._verification_for(None, None, default="BLOCKED") == "BLOCKED"

    assert gd._is_historical({"report_type": "historical-audit"}) is True
    assert gd._is_historical({"scope": "HISTORICAL"}) is True
    assert gd._is_historical({"current": False}) is True
    assert gd._is_historical({"current": True, "status": "PASS"}) is False


# ---------------------------------------------------------------------------
# Items, refs, evidence, resource/quality signals and findings
# ---------------------------------------------------------------------------


def test_as_items_and_collect_items_variants() -> None:
    single = {"status": "PASS", "extra": 1}
    assert gd._as_items(single) == [single]

    mapped = {"b": {"status": "FAIL"}, "a": {"name": "named", "status": "PASS"}}
    out = gd._as_items(mapped)
    assert [e["id"] for e in out if "id" in e] == ["b"]
    assert out[0] == {"name": "named", "status": "PASS"}

    hint_map = {"k": "v"}
    assert gd._as_items(hint_map, key_hint="governance") == [hint_map]
    assert gd._as_items({}) == [{}]
    assert gd._as_items(None) == []
    assert gd._as_items(42) == []

    items = gd._collect_items({"canons": [{"id": "c1"}], "canonical_docs": ["doc.md"]}, ("canons", "canonical_docs"))
    assert items == [{"id": "c1"}, "doc.md"]


def test_evidence_kinds_statuses_dedupe_and_refs() -> None:
    assert gd._infer_ref_kind(DIGEST64.upper()) == "HASH"
    assert gd._infer_ref_kind("https://example.invalid/x") == "URI"
    assert gd._infer_ref_kind("git:abc") == "URI"
    assert gd._infer_ref_kind("receipt-bundle") == "RECEIPT"
    assert gd._infer_ref_kind("dir/file.json") == "FILE"
    assert gd._infer_ref_kind("artifact.json") == "FILE"
    assert gd._infer_ref_kind("baretoken") == "OTHER"

    assert gd._map_evidence_status(None) == ("PRESENT", False)
    assert gd._map_evidence_status("   ") == ("PRESENT", False)
    assert gd._map_evidence_status("verified") == ("VERIFIED", True)
    assert gd._map_evidence_status("ok") == ("VERIFIED", True)
    assert gd._map_evidence_status("ABSENT") == ("MISSING", True)
    assert gd._map_evidence_status("expired") == ("STALE", True)
    assert gd._map_evidence_status("mystery") == ("UNKNOWN", True)

    assert gd._evidence_from_value(None) == []
    assert gd._evidence_from_value("   ") == []
    str_refs = gd._evidence_from_value("reports/r.json")
    assert str_refs == [
        {"reference": "reports/r.json", "evidence_kind": "FILE", "sha256": None, "status": "PRESENT", "status_explicit": False}
    ]
    list_refs = gd._evidence_from_value(["a.json", ["b.json"]])
    assert len(list_refs) == 2

    dict_val = {
        "path": "dir/result.json",
        "kind": "RECEIPT",
        "status": "VERIFIED",
        "digest": DIGEST64,
        "evidence": ["extra.json"],
        "items": [{"ref": "third.json", "status": "EXPIRED"}],
    }
    refs = gd._evidence_from_value(dict_val)
    assert len(refs) == 3
    assert refs[0]["sha256"] == DIGEST64 and refs[0]["status"] == "VERIFIED"
    assert refs[2]["status"] == "STALE" and refs[2]["status_explicit"] is True

    assert gd._collect_evidence_refs("not-dict") == []
    merged = gd._dedupe_refs(
        [
            {"reference": None},
            {"reference": "a.json", "status": "PRESENT", "status_explicit": False, "sha256": None},
            {"reference": "a.json", "status": "VERIFIED", "status_explicit": True, "sha256": DIGEST64},
        ]
    )
    assert merged == [
        {"reference": "a.json", "status": "VERIFIED", "status_explicit": True, "sha256": DIGEST64}
    ]


def test_resource_usage_quality_metrics_signals_and_findings() -> None:
    assert gd._normalize_resource_usage("nope") is None
    assert gd._normalize_resource_usage({"not_allowed": 1}) is None
    usage = gd._normalize_resource_usage(
        {"wall_seconds": 12.5, "not_allowed": 99, "input_tokens": float("inf"), "cost_status": "  billed  ", "flag": True}
    )
    assert usage == {"wall_seconds": 12.5, "cost_status": "billed"}

    assert gd._normalize_quality_metrics({"not_dict": 5}) is None
    qm = gd._normalize_quality_metrics(
        {
            "q1": {"status": "PASS", "value": float("nan"), "unit": "pct", "evidence": ["e1", 7, {"bad": 1}]},
            "q2": "not-dict",
        }
    )
    assert "q2" not in qm
    assert qm["q1"]["value"] is None
    assert qm["q1"]["evidence"] == ["e1", "7"]

    assert gd._extract_signals(None) == gd._empty_signals()
    # context_retention bool -> breaks loop, stays None; compliance bool -> stays None.
    s_bool = gd._extract_signals({"context_retention": True, "context_retention_rate": 0.5, "governance_compliance": True})
    assert s_bool["context_retention"] is None
    assert s_bool["governance_compliance"] is None

    s_str = gd._extract_signals({"context_retention": " 0.93 ", "compliance": 0.97})
    assert s_str["context_retention"] == "0.93"
    assert s_str["governance_compliance"] == 0.97

    s_rate = gd._extract_signals({"compliance_rate": " 98% "})
    assert s_rate["governance_compliance"] == "98%"

    findings = gd._normalize_findings(
        [123, {"severity": "WARN", "message": "warn-msg"}, {"level": "low", "description": "low-msg"}, {"code": "X", "text": "t"}]
    )
    assert len(findings) == 3
    assert findings[0]["severity"] == "WARNING"
    assert findings[1]["severity"] == "INFO"
    assert findings[2]["severity"] == "UNKNOWN" and findings[2]["rule"] == "X"
    assert gd._normalize_findings(None) is None

    assert gd._combine_statuses([]) == "UNKNOWN"
    assert gd._combine_statuses(["PASS", "PARTIAL"]) == "PARTIAL"
    assert gd._combine_statuses(["NOT_APPLICABLE"]) == "NOT_APPLICABLE"
    assert gd._combine_statuses(["PASS", "BLOCKED"]) == "BLOCKED"


# ---------------------------------------------------------------------------
# _Normalizer record dedupe, freshness, envelope, evidence registry
# ---------------------------------------------------------------------------


def test_normalizer_put_record_dedupes_prefers_newer_observation() -> None:
    n = _norm()
    ctx1 = _ctx_for("s1", "2026-12-23T20:00:00Z")
    ctx2 = _ctx_for("s2", "2026-12-23T20:30:00Z")
    ctx3 = _ctx_for("s3", "2026-12-23T19:00:00Z")
    common = dict(entity="canon_refs", kind="canon_ref", verification_status="PASS", extra={"x": 1})
    n.make_record(ctx1, record_id="r1", **common)
    n.make_record(ctx2, record_id="r1", **common)
    assert n.records["canon_refs"]["r1"]["source_id"] == "s2"
    n.make_record(ctx3, record_id="r1", **common)  # older -> not replaced
    assert n.records["canon_refs"]["r1"]["source_id"] == "s2"
    assert n.duplicate_records_deduped == 2
    assert ("canon_refs", "r1") in ctx3["record_refs"]


def test_normalizer_freshness_edge_branches() -> None:
    n_no_asof = _norm(as_of=None)
    fresh, flag = n_no_asof._freshness(OBS, 100, False)
    assert fresh["status"] == "UNKNOWN" and fresh["reason"] == "as_of unavailable" and flag is None

    n = _norm()
    fresh_bad_obs, flag = n._freshness("not-a-date", 100, False)
    assert fresh_bad_obs["status"] == "UNKNOWN" and fresh_bad_obs["reason"] == "observed_at unavailable" and flag is None

    fresh_future, flag = n._freshness("2026-12-23T22:00:00Z", 3600, False)
    assert fresh_future["status"] == "UNKNOWN" and fresh_future["reason"] == "observed_at after as_of"
    assert flag == "OBSERVED_AFTER_AS_OF"

    fresh_hist, flag = n._freshness(OBS, 3600, True)
    assert fresh_hist["status"] == "HISTORICAL" and fresh_hist["age_seconds"] == 1800 and flag is None

    fresh_stale, _ = n._freshness("2026-12-23T19:00:00Z", 60, False)
    assert fresh_stale["status"] == "STALE" and fresh_stale["age_seconds"] == 7200


def test_envelope_fallbacks_flags_and_candidate_unknown() -> None:
    # No observed_at in item/ctx and no as_of -> epoch fallback.
    n = _norm(as_of=None, candidate=SHA2)
    ctx = _ctx_for(observed_at=None)
    env = n._envelope(
        ctx,
        record_id="test:1",
        item={"path": "sub/thing.json"},
        verification_status="NOT_A_STATUS",
        evidence_status_override="INVALID_STATUS",
        source_sha=None,
    )
    assert env["observed_at"] == "1970-01-01T00:00:00Z"
    assert env["evidence_status"] == "MISSING"  # evidence_ref None forces MISSING
    assert env["verification_status"] == "UNKNOWN"
    assert env["provenance"]["git_path"] == "sub/thing.json"

    # With an evidence ref present, invalid override maps to UNKNOWN; observed after as_of flag and CANDIDATE_UNKNOWN set.
    env2 = n._envelope(
        ctx,
        record_id="test:2",
        item={"evidence_ref": "ev.json"},
        observed_at="2026-12-23T23:00:00Z",
        evidence_status_override="INVALID_STATUS",
    )
    assert env2["evidence_status"] == "UNKNOWN"
    assert "CANDIDATE_UNKNOWN" not in env2["flags"]
    assert env2["provenance"]["git_path"] is None

    # Both OBSERVED_AFTER_AS_OF and CANDIDATE_UNKNOWN flags when as_of set and ctx candidate UNKNOWN.
    n_flags = _norm(as_of=AS_OF, candidate=SHA2)
    ctx_flags = _ctx_for()
    ctx_flags["candidate_sha"] = "UNKNOWN"
    env3 = n_flags._envelope(
        ctx_flags,
        record_id="test:3",
        item={"evidence_ref": "ev.json"},
        observed_at="2026-12-23T23:00:00Z",
    )
    assert "OBSERVED_AFTER_AS_OF" in env3["flags"]
    assert "CANDIDATE_UNKNOWN" in env3["flags"]

    # Evidence status STALE -> EVIDENCE_STALE flag in registry + registration dedupe update.
    ctx_s = _ctx_for()
    base_ref = {"reference": "stale.json", "evidence_kind": "FILE", "sha256": None, "status": "STALE", "status_explicit": False}
    n._register_evidence_ref(
        ctx_s, base_ref, project="X2B", observed_at=OBS, source_sha=SHA, candidate_sha=SHA,
        historical=False, max_age_seconds=3600, git_commit_sha=None, git_path=None,
    )
    # Re-register with explicit status updates existing entry; also non-reference returns early.
    n._register_evidence_ref(
        ctx_s, {"reference": ""}, project="X2B", observed_at=OBS, source_sha=SHA, candidate_sha=SHA,
        historical=False, max_age_seconds=3600, git_commit_sha=None, git_path=None,
    )
    updated_ref = dict(base_ref, status="VERIFIED", status_explicit=True)
    n._register_evidence_ref(
        ctx_s, updated_ref, project="X2B", observed_at=OBS, source_sha=SHA, candidate_sha=SHA,
        historical=False, max_age_seconds=3600, git_commit_sha=None, git_path=None,
    )
    assert n.evidence_registry["stale.json"]["status"] == "VERIFIED"
    n._register_evidence_ref(
        ctx_s, dict(base_ref), project="X2B", observed_at=OBS, source_sha=SHA, candidate_sha=SHA,
        historical=False, max_age_seconds=3600, git_commit_sha=None, git_path=None,
    )
    stale_rec = n.records["evidence_refs"]["evidence:stale.json"]
    assert stale_rec["verification_status"] == "FAIL"
    assert stale_rec["status"] == "STALE"
    assert "EVIDENCE_STALE" in stale_rec["flags"]


# ---------------------------------------------------------------------------
# Canons and contracts extractors
# ---------------------------------------------------------------------------


def test_extract_canons_statuses_and_skips() -> None:
    n = _norm()
    ctx = _ctx_for()
    data = _base_artifact(
        canons=[
            "docs/architecture.md",
            123,
            {"version": "1.0"},  # no id -> skip
            {"id": "canon-sup", "status": "SUPERSEDED"},
            {"id": "canon-arc", "lifecycle": "ARCHIVED"},
            {"id": "canon-miss", "state": "ABSENT"},
            {"id": "canon-act", "status": "CURRENT"},
        ]
    )
    gd._extract_canons(n, ctx, data)
    refs = {r["canon_id"]: r for r in n.records["canon_refs"].values()}
    assert len(refs) == 5
    assert refs["docs/architecture.md"]["status"] == "UNKNOWN"
    assert refs["canon-sup"]["status"] == "SUPERSEDED"
    assert refs["canon-arc"]["status"] == "SUPERSEDED"
    assert refs["canon-miss"]["status"] == "MISSING"
    assert refs["canon-act"]["status"] == "ACTIVE"
    assert any(l["target_type"] == "git_source" and l["status"] == "RESOLVED" for l in n.lineage.values())


def test_contract_items_shapes_and_fallbacks() -> None:
    single = gd._contract_items({"contracts": {"id": "c1", "version": "1"}})
    assert single == [{"id": "c1", "version": "1"}]

    mapped = gd._contract_items({"contract_refs": {"c2": {"version": "2"}, "c1": "PASS"}})
    assert mapped == [{"id": "c1", "status": "PASS"}, {"id": "c2", "version": "2"}]

    lst = gd._contract_items({"contracts": ["c3", 42, {"id": "c4"}], "contract": {"id": "c5"}})
    assert lst == [{"id": "c3"}, {"id": "c4"}, {"id": "c5"}]

    fallback = gd._contract_items({"contract_id": "c-self", "version": "1.0"})
    assert fallback == [{"contract_id": "c-self", "version": "1.0"}]
    hint_fallback = gd._contract_items({"schema": "my-contract-receipt", "version": "2", "consumers": []})
    assert hint_fallback == [{"schema": "my-contract-receipt", "version": "2", "consumers": []}]
    assert gd._contract_items({}) == []


def test_extract_contracts_revisions_consumers_and_lineage() -> None:
    n = _norm()
    ctx = _ctx_for()
    data = _base_artifact(
        contracts=[
            {
                "id": "c1",
                "path": "contracts/c1.json",
                "lineage_status": "RESOLVED",
                "version": "1.0",
                "consumers": ["svc-a", 999],
            },
            {"id": "c2", "lineage_status": "UNKNOWN"},
            {"id": "c3", "lineage_status": "UNRESOLVED", "git_commit_sha": SHA, "git_path": "contracts/c3.json"},
            {"description": "no-id-item"},
        ],
        revisions=[
            "not-a-dict-rev",
            {"contract_id": "c1", "version": "1.1", "change": "ADD", "path": "contracts/c1.json"},
            {"contract_id": "c1", "revision_id": "r-mod", "action": "update"},
            {"contract_id": "c1", "version": "1.3", "change_type": "DELETE"},
            {"version": "no-contract-1", "change_type": "MODIFY"},
            {"version": "no-contract-2", "change_type": "NOOP"},
        ],
        consumers=[{"consumer_id": "svc-b", "relation": "implements", "contract_id": "c2"}, {"consumer_id": "no-contract"}, 999],
    )
    gd._extract_contracts(n, ctx, data)

    crefs = {r["contract_id"]: r for r in n.records["contract_refs"].values()}
    assert set(crefs) == {"c1", "c2", "c3"}
    assert crefs["c1"]["lineage_status"] == "RESOLVED_TO_GIT"
    assert crefs["c2"]["lineage_status"] == "UNKNOWN"
    assert crefs["c3"]["lineage_status"] == "UNRESOLVED"

    revs = {r["revision_id"]: r for r in n.records["contract_revisions"].values()}
    assert revs["1.1"]["change_type"] == "ADDED"
    assert revs["r-mod"]["change_type"] == "MODIFIED"
    assert revs["1.3"]["change_type"] == "REMOVED"

    cons_by_cid = {(c["contract_id"], c["consumer_id"]): c for c in n.records["contract_consumers"].values()}
    assert ("c1", "svc-a") in cons_by_cid
    assert cons_by_cid[("c1", "svc-a")]["relation"] == "UNKNOWN"
    assert cons_by_cid[("c2", "svc-b")]["relation"] == "IMPLEMENTS"
    assert len(cons_by_cid) == 2

    # Lineage statuses include RESOLVED and UNRESOLVED/UNKNOWN targets.
    statuses = {l["status"] for l in n.lineage.values()}
    assert "RESOLVED" in statuses and ("UNRESOLVED" in statuses or "UNKNOWN" in statuses)


def test_extract_contracts_change_types_and_emit_consumer_direct() -> None:
    n = _norm()
    ctx = _ctx_for()
    # Nested revisions inside contract item -> change_type mapping branch L1537-1543.
    data = {
        "contracts": [
            {
                "id": "nc1",
                "revisions": [
                    123,  # non-dict revision skipped (L1513)
                    {"version": "v1", "change_type": "NEW"},
                    {"version": "v2", "change_type": "UNCHANGED"},
                    {"version": "v3", "change_type": "REMOVE"},
                    {"version": "v4", "change_type": "WEIRD"},
                ],
                "consumers": ["nested-consumer"],
            }
        ],
        # Top-level revision fallback to sole parent_contract_ids[0] (L1587) and consumer fallback (L1657).
        "contract_revisions": [{"version": "top-1", "change_type": "CREATE"}],
        "contract_consumers": ["top-consumer"],
    }
    gd._extract_contracts(n, ctx, data)
    revs = {r["revision_id"]: r for r in n.records["contract_revisions"].values()}
    assert revs["v1"]["change_type"] == "ADDED"
    assert revs["v2"]["change_type"] == "UNCHANGED"
    assert revs["v3"]["change_type"] == "REMOVED"
    assert revs["v4"]["change_type"] == "UNKNOWN"
    assert revs["top-1"]["contract_id"] == "nc1"
    cons_ids = {c["consumer_id"] for c in n.records["contract_consumers"].values()}
    assert {"nested-consumer", "top-consumer"} <= cons_ids

    # Multi-parent top revisions without contract_id skipped; with contract_id processed.
    n2 = _norm()
    data2 = {
        "contracts": [{"id": "p1"}, {"id": "p2"}],
        "contract_revisions": [{"version": "amb"}, {"contract_id": "p2", "version": "v-noop", "change_type": "NOOP"}],
        "consumers": [{"consumer_id": "explicit-c", "contract": "p2", "relation": "depends_on"}],
    }
    gd._extract_contracts(n2, ctx, data2)
    top_revs = {r["revision_id"]: r for r in n2.records["contract_revisions"].values()}
    assert set(top_revs) == {"v-noop"}
    assert top_revs["v-noop"]["change_type"] == "UNCHANGED"
    rels = {c["relation"] for c in n2.records["contract_consumers"].values()}
    assert "CONSUMES" in rels

    # Direct _emit_consumer relation fallbacks.
    n3 = _norm()
    gd._emit_consumer(n3, ctx, {}, {"consumer_id": "u1"}, "c-default", 0, "PASS")
    assert list(n3.records["contract_consumers"].values())[0]["relation"] == "UNKNOWN"
    gd._emit_consumer(n3, ctx, {}, {"consumer_id": "u2", "contract_id": "c-x", "relation": "consumes-api"}, None, 1, "PASS")
    rel_map = {c["consumer_id"]: c["relation"] for c in n3.records["contract_consumers"].values()}
    assert rel_map["u2"] == "CONSUMES"


# ---------------------------------------------------------------------------
# Architecture, schema observations, migrations, coverage
# ---------------------------------------------------------------------------


def test_extract_architecture_branches_and_status_inference() -> None:
    # architecture_checks explicit list with non-dict element.
    n1 = _norm()
    gd._extract_architecture(
        n1, _ctx_for(), _base_artifact(architecture_checks=[123, {"check_id": "ac1", "status": "PASS"}])
    )
    assert len(n1.records["architecture_checks"]) == 1

    # data["architecture"] list and dict variants.
    n2 = _norm()
    gd._extract_architecture(
        n2,
        _ctx_for(),
        _base_artifact(
            kind="architecture-review",
            findings=[{"severity": "WARN", "message": "global warning"}],
            architecture=[
                "not-dict",
                {"id": "list-item"},
            ],
        ),
    )
    r_list = list(n2.records["architecture_checks"].values())[0]
    # findings inherited from top-level data -> PARTIAL, severity WARNING, type OTHER.
    assert r_list["verification_status"] == "PARTIAL"
    assert r_list["severity"] == "WARNING"
    assert r_list["check_type"] == "OTHER"

    n3 = _norm()
    gd._extract_architecture(n3, _ctx_for(), _base_artifact(architecture={"id": "dict-arch", "violations_count": 4}))
    r3 = list(n3.records["architecture_checks"].values())[0]
    assert r3["violations_count"] == 4 and r3["verification_status"] == "UNKNOWN"

    n4 = _norm()
    gd._extract_architecture(
        n4, _ctx_for(), _base_artifact(architecture={"checks": [{"id": "nested-c", "violations": []}]}, status="OK")
    )
    r4 = list(n4.records["architecture_checks"].values())[0]
    # item has violations=[] (had_findings_key), explicit_status from data.status "OK" -> PASS.
    assert r4["verification_status"] == "PASS"

    # Findings-based verification: FAIL on ERROR, PASS on empty findings, UNKNOWN without findings/status.
    n5 = _norm()
    gd._extract_architecture(
        n5,
        _ctx_for(),
        _base_artifact(
            architecture=[
                {"id": "f-fail", "findings": [{"severity": "CRITICAL", "message": "m"}], "severity": "INFO"},
                {"id": "f-pass", "findings": []},
                {"id": "f-unk"},
                {"id": "f-info", "findings": [{"severity": "INFO", "message": "info"}]},
                {"id": "v-item", "violations": [{"severity": "WARN", "message": "w"}]},
                {"id": "sev-warn", "severity": "warn", "status": "PASS"},
            ],
        ),
    )
    by_id = {r["check_id"]: r for r in n5.records["architecture_checks"].values()}
    assert by_id["f-fail"]["verification_status"] == "FAIL"
    assert by_id["f-fail"]["severity"] == "INFO"
    assert by_id["f-pass"]["verification_status"] == "PASS"
    assert by_id["f-unk"]["verification_status"] == "UNKNOWN"
    assert by_id["f-info"]["severity"] == "INFO"
    assert by_id["v-item"]["verification_status"] == "PARTIAL"
    assert by_id["v-item"]["violations_count"] == 1
    assert by_id["sev-warn"]["severity"] == "WARNING"

    # Severity INFO and explicit data status fallback (L1818-1819).
    n6 = _norm()
    gd._extract_architecture(
        n6, _ctx_for(), _base_artifact(kind="architecture", checks=[{"id": "c-info", "findings": [{"severity": "low", "message": "i"}]}], verdict="ACCEPTED")
    )
    r6 = list(n6.records["architecture_checks"].values())[0]
    assert r6["severity"] == "INFO" and r6["verification_status"] == "PASS"


def test_schema_fingerprint_scope_and_drift_details() -> None:
    assert gd._schema_payload_fingerprint({"hash": "  ABCDEF  "}) == "abcdef"
    assert gd._schema_payload_fingerprint({"ddl": "CREATE TABLE t (id int)"}) == gd._sha256_bytes(b"CREATE TABLE t (id int)")
    assert gd._schema_payload_fingerprint({"columns": {"a": "int"}}) == gd._canonical_digest({"a": "int"})
    assert gd._schema_payload_fingerprint({}) is None

    assert gd._scope_from_value(None) is None
    assert gd._scope_from_value("intended-state") == "EXPECTED"
    assert gd._scope_from_value("fixture-dump") == "REPRODUCED"
    assert gd._scope_from_value("live-cluster") == "RUNTIME"
    assert gd._scope_from_value("other-scope") == "OTHER"
    assert gd._scope_from_value("mystery") is None

    assert gd._drift_details(None) == []
    assert gd._drift_details("  detail  ") == ["detail"]
    assert gd._drift_details("   ") == []
    assert gd._drift_details(["b", "a", "b", {"message": "msg"}, {"detail": "d"}, {}]) == sorted({"b", "a", "msg", "d"})
    assert gd._drift_details({"col2": "int", "col1": "text"}) == ["col1: text", "col2: int"]
    assert gd._drift_details(12345) == []


def test_file_scope_and_extract_schema_observations_comprehensive() -> None:
    assert gd._file_scope({"scope": "snapshot"}) == "REPRODUCED"
    assert gd._file_scope({}) is None

    # databases list & tables dict containers.
    n_db = _norm()
    gd._extract_schema_observations(
        n_db,
        _ctx_for(),
        {
            "databases": [{"subject": "db1", "schema": {"t": 1}}, "bad-item"],
            "tables": {"users": {"drift": "MISMATCH"}},
        },
    )
    scopes = {r["subject"]: r for r in n_db.records["schema_observations"].values()}
    assert "db1" in scopes and "users" in scopes
    assert scopes["users"]["drift_status"] == "DRIFT"
    assert scopes["users"]["verification_status"] == "FAIL"

    # Multi-database test because dict iteration of databases/tables: run tables separately to ensure dict branch.
    n_tbl = _norm()
    gd._extract_schema_observations(n_tbl, _ctx_for(), {"tables": {"orders": {"drift": True}}})
    assert list(n_tbl.records["schema_observations"].values())[0]["subject"] == "orders"

    # keys_present True with empty items and no database hints -> returns without adding schema domain.
    n_empty = _norm()
    gd._extract_schema_observations(n_empty, _ctx_for(), {"observations": []})
    assert "schema" not in n_empty.domains

    # database_hints fallback when items empty.
    n_hint = _norm()
    gd._extract_schema_observations(n_hint, _ctx_for(), {"schema": "postgres-audit", "status": "PASS"})
    assert "schema" in n_hint.domains

    # Expected + runtime payload expansion, schema_name too long, scope resolution, drift variants.
    long_name = "s" * 201
    n = _norm()
    gd._extract_schema_observations(
        n,
        _ctx_for(),
        {
            "schema_name": "default-subject",
            "expected_schema": {"root": 1},
            "drift": True,
            "drift_details": ["root table added"],
            "observations": [
                # Only expected via literal "expected_schema" -> scope EXPECTED, expected_fingerprint computed at L2118.
                {"id": "exp-only", "expected_schema": {"c": 1}, "schema_name": long_name},
                # Only expected via non-bool "expected" key (L2044).
                {"id": "exp-bare", "expected": {"b": 2}, "scope": "expected"},
                # Only runtime via "actual" -> single["schema"] = runtime_payload (L2068).
                {"id": "run-only", "actual": {"c": 1}, "scope": "live", "match": "yes"},
                # drift_status explicit MATCH / DRIFT strings.
                {"id": "d-match", "observation_scope": "RUNTIME", "drift_status": "NO_DRIFT"},
                {"id": "d-mismatch", "observation_scope": "RUNTIME", "drift": "DIFF"},
                # scope from secondary key "mode" when "scope" unrecognized; bool drift_detected.
                {"id": "bool-drift", "scope": "unrecognized-scope", "mode": "actual-live", "drift_detected": "true"},
                # matches_expected False -> bool_drift True -> DRIFT.
                {"id": "me-false", "mode": "runtime", "matches_expected": False},
                # Fingerprint comparison path (no explicit_drift, no bool drift) -> DRIFT and MATCH.
                {"id": "fp-diff", "scope": "runtime", "schema": {"a": 1}, "expected_schema": {"a": 2}},
                {"id": "fp-same", "scope": "runtime", "schema": {"a": 1}, "expected_fingerprint": gd._canonical_digest({"a": 1})},
                # RUNTIME unknown drift -> verification UNKNOWN (L2170).
                {"id": "run-unk", "scope": "runtime"},
                # Non-RUNTIME explicit status -> verification mapped.
                {"id": "exp-st", "scope": "expected", "status": "OK"},
            ],
        },
    )
    by_id = {r["observation_id"]: r for r in n.records["schema_observations"].values()}
    assert by_id["exp-only"]["schema_name"] is None  # >200 chars -> None
    assert by_id["exp-only"]["expected_fingerprint"] == gd._canonical_digest({"c": 1})
    assert by_id["run-only"]["observation_scope"] == "RUNTIME"
    assert by_id["run-only"]["drift_status"] == "MATCH"
    assert by_id["run-only"]["verification_status"] == "PASS"
    assert by_id["d-match"]["drift_status"] == "MATCH" and by_id["d-match"]["verification_status"] == "PASS"
    assert by_id["d-mismatch"]["drift_status"] == "DRIFT" and by_id["d-mismatch"]["verification_status"] == "FAIL"
    assert by_id["bool-drift"]["observation_scope"] == "RUNTIME" and by_id["bool-drift"]["drift_status"] == "DRIFT"
    assert by_id["me-false"]["drift_status"] == "DRIFT"
    assert by_id["fp-diff"]["drift_status"] == "DRIFT"
    assert by_id["fp-same"]["drift_status"] == "MATCH"
    assert by_id["run-unk"]["drift_status"] == "UNKNOWN" and by_id["run-unk"]["verification_status"] == "UNKNOWN"
    assert by_id["exp-st"]["verification_status"] == "PASS"
    assert by_id["exp-bare"]["observation_scope"] == "EXPECTED"
    assert by_id["exp-bare"]["fingerprint"] == gd._canonical_digest({"b": 2})
    # Top-level drift bool item appended (L2012).
    drift_bool = [r for r in n.records["schema_observations"].values() if r["drift_details"] == ["root table added"]]
    assert len(drift_bool) == 1
    assert drift_bool[0]["observation_scope"] == "RUNTIME" and drift_bool[0]["drift_status"] == "UNKNOWN"
    assert drift_bool[0]["verification_status"] == "UNKNOWN"
    assert drift_bool[0]["expected_fingerprint"] == gd._canonical_digest({"root": 1})


def test_schema_pair_expansion_without_colliding_ids() -> None:
    n = _norm()
    gd._extract_schema_observations(
        n,
        _ctx_for(),
        {
            "observations": [
                {"subject": "items", "expected_schema": {"x": 1}, "actual_schema": None, "runtime_schema": {"x": 2}},
            ]
        },
    )
    recs = list(n.records["schema_observations"].values())
    assert len(recs) == 2
    by_scope = {r["observation_scope"]: r for r in recs}
    assert set(by_scope) == {"EXPECTED", "RUNTIME"}
    assert by_scope["RUNTIME"]["expected_fingerprint"] == by_scope["EXPECTED"]["fingerprint"]
    assert by_scope["RUNTIME"]["drift_status"] == "DRIFT"
    assert "EXPECTED_SCHEMA" in by_scope["EXPECTED"]["flags"]


def test_extract_migrations_branches() -> None:
    n1 = _norm()
    gd._extract_migrations(n1, _ctx_for(), {"migration_id": "m001", "status": "PASS", "is_reversible": True, "up_tested": True, "data_loss": False})
    recs = list(n1.records["migration_checks"].values())
    assert len(recs) == 1
    assert recs[0]["reversible"] is True and recs[0]["forward_tested"] is True and recs[0]["destructive"] is False

    n2 = _norm()
    gd._extract_migrations(n2, _ctx_for(), {"kind": "database-migration", "status": "FAIL", "migrations": [123, {"id": "m2"}]})
    assert len(n2.records["migration_checks"]) == 1

    n3 = _norm()
    gd._extract_migrations(n3, _ctx_for(), {"kind": "migration-run"})
    assert len(n3.records["migration_checks"]) == 0

    # Hint contains migration and status present -> items = [data] (L2227).
    n4 = _norm()
    gd._extract_migrations(n4, _ctx_for(), {"kind": "migration-run", "status": "PASS"})
    assert len(n4.records["migration_checks"]) == 1


def test_coverage_items_and_extract_coverage_branches() -> None:
    assert gd._coverage_items_from("scalar") == []
    lst = gd._coverage_items_from([[{"covered": 1, "total": 2}], {"branch": {"percent": 70}, "line": 80.0}])
    metrics = sorted(str(i.get("metric")) for i in lst)
    assert "branch" in metrics and "line" in metrics

    # Top-level counts in data without coverage wrapper -> L2340.
    n1 = _norm()
    gd._extract_coverage(n1, _ctx_for(), _base_artifact(covered=0, total=100))
    r1 = list(n1.records["coverage_reports"].values())[0]
    assert r1["percent"] == 0.0 and r1["aggregation_eligible"] is True

    # "coverage" hint in schema/kind without counts -> item [data] with missing counts.
    n2 = _norm()
    gd._extract_coverage(n2, _ctx_for(), {"kind": "coverage-summary", "percent": "85%"})
    r2 = list(n2.records["coverage_reports"].values())[0]
    assert "MISSING_COUNTS" in r2["flags"] and r2["reported_percent"] == 85.0

    # Metric inferred from covered_<metric> key inside an item recognized via "covered".
    n3 = _norm()
    gd._extract_coverage(n3, _ctx_for(), {"coverage_reports": [{"covered": 1, "covered_function": 3, "total": 4}]})
    r3 = list(n3.records["coverage_reports"].values())[0]
    assert r3["metric"] == "functions" and r3["covered"] == 1 and r3["total"] == 4 and r3["percent"] == 25.0

    # covered_count/total_count are skipped during metric-prefix inference -> metric stays "unknown".
    n3b = _norm()
    gd._extract_coverage(n3b, _ctx_for(), {"coverage_reports": [{"covered_count": 1, "total_count": 2}]})
    assert list(n3b.records["coverage_reports"].values())[0]["metric"] == "unknown"

    # Metric aliases mapping.
    for alias, canonical in (
        ("line", "lines"), ("line_coverage", "lines"), ("branch", "branches"), ("branch_coverage", "branches"),
        ("function", "functions"), ("function_coverage", "functions"), ("statement", "statements"),
        ("statement_coverage", "statements"), ("file", "files"), ("file_coverage", "files"),
    ):
        n = _norm()
        gd._extract_coverage(n, _ctx_for(), {"coverage_reports": [{"metric": alias, "covered": 1, "total": 2}]})
        rec = list(n.records["coverage_reports"].values())[0]
        assert rec["metric"] == canonical, alias

    # counts nested dict fallback (outer item kept intact via reported percent trigger) and ZERO_DENOMINATOR flag.
    n4 = _norm()
    gd._extract_coverage(n4, _ctx_for(), {"coverage_reports": [{"metric": "lines", "percent": 80.0, "counts": {"covered": 8, "total": 10}}]})
    r4 = list(n4.records["coverage_reports"].values())[0]
    assert r4["covered"] == 8 and r4["total"] == 10 and r4["percent"] == 80.0 and r4["reported_percent"] == 80.0

    n5 = _norm()
    gd._extract_coverage(n5, _ctx_for(), {"coverage_reports": [{"metric": "lines", "covered": 0, "total": 0}]})
    r5 = list(n5.records["coverage_reports"].values())[0]
    assert "ZERO_DENOMINATOR" in r5["flags"] and r5["aggregation_eligible"] is False


# ---------------------------------------------------------------------------
# Governance extractors, gate items, analytics snapshots, quality receipts
# ---------------------------------------------------------------------------


def test_emit_governance_item_kinds_statuses_signals_and_ids() -> None:
    n = _norm()
    ctx = _ctx_for()
    # Kind normalization OTHER vs explicit kind, data status fallback, findings-based status.
    r_other = gd._emit_governance_item(n, ctx, {}, {"id": "g1", "kind": "custom-kind"}, record_key="0")
    assert r_other["result_kind"] == "OTHER"
    r_known = gd._emit_governance_item(n, ctx, {}, {"id": "g2", "kind": "contract-check"}, record_key="1")
    assert r_known["result_kind"] == "CONTRACT_CHECK"

    r_data_st = gd._emit_governance_item(n, ctx, {"status": "PASS"}, {"id": "g3"}, record_key="2")
    assert r_data_st["verification_status"] == "PASS"

    r_f_fail = gd._emit_governance_item(n, ctx, {}, {"id": "g4", "findings": [{"severity": "ERROR", "message": "e"}]}, record_key="3")
    r_f_part = gd._emit_governance_item(n, ctx, {}, {"id": "g5", "violations": [{"severity": "WARN", "message": "w"}]}, record_key="4")
    r_f_pass = gd._emit_governance_item(n, ctx, {}, {"id": "g6", "findings": []}, record_key="5")
    assert r_f_fail["verification_status"] == "FAIL"
    assert r_f_part["verification_status"] == "PARTIAL"
    assert r_f_pass["verification_status"] == "PASS"

    r_sig = gd._emit_governance_item(
        n,
        ctx,
        {"first_pass": True, "rework_iterations": 2, "session_ids": ["s1", "s2"], "run_ids": ["r1"]},
        {"id": "g7", "status": "PASS", "session_id": "s1", "run_id": "r2"},
        record_key="6",
    )
    assert r_sig["signals"]["first_pass"] is True
    assert r_sig["signals"]["rework_iterations"] == 2
    assert r_sig["session_ids"] == ["s1", "s2"]
    assert r_sig["run_ids"] == ["r1", "r2"]


def test_extract_governance_quality_receipt_and_critical_fail() -> None:
    n = _norm()
    ctx = _ctx_for()
    data = _base_artifact(
        **{
            "schema": gd.QUALITY_SCHEMA,
            "receipt_id": "qr-1",
            "task_id": "TASK-1",
            "verdict": "ACCEPT",
            "quality_verdict": "PASS",
            "resource_verdict": "PASS",
            "metrics": {"Q01": 0.95},  # non-dict raw metric -> _normalize_quality_metrics returns None -> L2619 executes
            "critical_gates": {"security": "FAIL", "style": {"status": "PASS"}},
            "accepted": True,
        }
    )
    gd._extract_governance(n, ctx, data)
    qrec = n.records["governance_results"]["governance:qr-1"]
    assert qrec["result_kind"] == "QUALITY_RECEIPT"
    assert qrec["verification_status"] == "FAIL"  # critical gate FAIL overrides quality verdict
    assert qrec["current_pass_eligible"] is False
    assert qrec["critical_gates"]["security"] == "FAIL"
    gate_recs = [r for r in n.records["governance_results"].values() if r.get("gate") in {"security", "style"}]
    assert len(gate_recs) == 2

    # Quality receipt without metrics dict key at all (metrics not dict).
    n2 = _norm()
    gd._extract_governance(n2, _ctx_for(), {"schema": gd.QUALITY_SCHEMA, "verdict": "ACCEPT", "metrics": "none"})
    assert n2.records["governance_results"]


def test_extract_governance_analytics_snapshot_branches() -> None:
    n = _norm()
    ctx = _ctx_for()
    snap = _base_artifact(
        **{
            "schema": gd.ANALYTICS_SCHEMA,
            "snapshot_id": "snap-42",
            "filters": {"projects": ["x2b"]},
            "quality": {
                "metrics": {"m1": {"status": "PASS", "value": 1}},
                "verdicts": {"quality_verdict": "PASS", "resource_verdict": "PARTIAL", "overall_verdict": "PASS"},
            },
        }
    )
    assert gd._is_analytics_snapshot(snap) is True
    gd._extract_governance(n, ctx, snap)
    rec = n.records["governance_results"]["governance:analytics:snap-42"]
    assert rec["result_kind"] == "ANALYTICS_SNAPSHOT"
    assert rec["project_id"] == "X2B"
    assert rec["verification_status"] == "PASS"
    assert rec["signals"]["quality_verdict"] == "PASS"
    assert rec["signals"]["quality_metrics"]["m1"]["value"] == 1

    # Multiple filter projects -> project stays None -> envelope uses project "UNKNOWN" (or ctx).
    n2 = _norm()
    snap2 = dict(snap, snapshot_id="snap-multi", filters={"projects": ["x2b", "4prime"]}, quality={})
    gd._extract_governance(n2, ctx, snap2)
    rec2 = n2.records["governance_results"]["governance:analytics:snap-multi"]
    assert rec2["verification_status"] == "UNKNOWN"
    assert rec2["signals"]["quality_verdict"] is None


def test_extract_governance_explicit_shapes_gates_and_gate_items() -> None:
    # Complex governance_results / gates shapes.
    docs = [
        {"governance_results": {"gates": {"g1": "PASS"}, "results": [{"gate": "g2", "status": "FAIL"}]}},
        {"governance_results": {"gate": "g3", "status": "PASS"}},
        {"governance_results": {"ga": "PASS", "gb": {"status": "FAIL"}}},
        {"governance_results": [{"id": "r1", "result": "WARN"}]},
        {"governance_results": "ignored-string"},
        {"governance": {"gates": {"gg1": "PASS"}}},
        {"governance": {"results": [{"gate": "gg2", "status": "PASS"}]}},
        {"governance": {"gate": "gg3", "result": "BLOCKED"}},
    ]
    for idx, extra in enumerate(docs):
        n = _norm()
        data = _base_artifact(**extra)
        gd._extract_governance(n, _ctx_for(f"s{idx}"), data)
        assert len(n.records["governance_results"]) >= 1, extra

    # gates passed via gate_results key -> _gate_items directly.
    n_gr = _norm()
    gd._extract_governance(n_gr, _ctx_for(), {"gate_results": {"g_a": "PASS", "g_b": {"verdict": "FAIL"}}})
    assert len(n_gr.records["governance_results"]) == 2

    # _gate_items direct branches.
    items_list = gd._gate_items([123, {"name": "by-name", "status": "PASS"}, {"check_id": "cid", "verdict": "OK"}])
    assert items_list[0]["gate"] == "by-name" and items_list[1]["gate"] == "cid"
    assert gd._gate_items({"status": "PASS"}) == [{"status": "PASS"}]
    mapped_g = gd._gate_items({"g1": {"result": "FAIL"}, "g2": "PASS", "g3": 99})
    assert mapped_g == [{"gate": "g1", "result": "FAIL"}, {"gate": "g2", "status": "PASS"}]
    assert gd._gate_items(42) == []

    # Default kind VALIDATOR_RESULT (dict appended directly without gate) vs GOVERNANCE_GATE.
    n_def = _norm()
    gd._extract_governance(n_def, _ctx_for(), {"governance_results": {"id": "no-gate-item", "status": "PASS"}})
    kinds = {r["result_id"]: r["result_kind"] for r in n_def.records["governance_results"].values()}
    assert kinds["no-gate-item"] == "VALIDATOR_RESULT"

    n_def2 = _norm()
    gd._extract_governance(n_def2, _ctx_for(), {"results": [{"gate": "has-gate", "status": "PASS"}]})
    assert list(n_def2.records["governance_results"].values())[0]["result_kind"] == "GOVERNANCE_GATE"

    # _quality_verification fallback UNKNOWN when no recognizable verdict.
    assert gd._quality_verification({}) == "UNKNOWN"
    assert gd._quality_verification({"quality_verdict": "unknownish", "overall_verdict": "PASS"}) == "PASS"


# ---------------------------------------------------------------------------
# Input expansion, source ids, summaries, coverage/task summaries
# ---------------------------------------------------------------------------


def test_expand_inputs_and_normalize_artifact_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="input path not found"):
        gd._expand_inputs([tmp_path / "missing"])

    special = tmp_path / "special_node"
    special.write_text("x", encoding="utf-8")
    orig_is_file = Path.is_file

    def fake_is_file(self: Path) -> bool:
        if self == special:
            return False
        return orig_is_file(self)

    monkeypatch.setattr(Path, "is_file", fake_is_file)
    with pytest.raises(ValueError, match="unsupported input path"):
        gd._expand_inputs([special])

    assert gd._normalize_artifact_data({"a": 1}) == {"a": 1}
    assert gd._normalize_artifact_data([1]) is None
    assert gd._normalize_artifact_data("str") is None


def test_source_id_for_variants(tmp_path: Path) -> None:
    p = tmp_path / "f.json"
    assert gd._source_id_for({"source": {"id": "src-id", "name": "src-name"}}, p) == "src-id"
    assert gd._source_id_for({"source": {"name": "only-name"}}, p) == "only-name"
    assert gd._source_id_for({"source": "str-source"}, p) == "str-source"
    assert gd._source_id_for({"schema": "my-schema/v1"}, p) == "my-schema/v1"
    assert gd._source_id_for({}, p) == "unattributed"


def _minimal_envelope_dict(record_id: str, **over: Any) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "record_id": record_id,
        "kind": "governance_result",
        "project_id": "X2B",
        "source_id": "s1",
        "source_path": "/tmp/s1.json",
        "source_sha": SHA,
        "candidate_sha": SHA,
        "observed_at": OBS,
        "evidence_ref": "e.json",
        "evidence_status": "PRESENT",
        "evidence_refs": ["e.json"],
        "freshness": {"status": "CURRENT", "as_of": AS_OF, "observed_at": OBS, "age_seconds": 1800, "max_age_seconds": 3600, "reason": None},
        "verification_status": "PASS",
        "current_pass_eligible": True,
        "flags": [],
        "provenance": {"source_id": "s1", "source_path": "/tmp/s1.json", "source_sha": SHA, "content_digest": "d" * 64, "artifact_schema": None, "git_commit_sha": SHA, "git_path": None},
    }
    rec.update(over)
    return rec


def test_build_sources_missing_record_and_source_summaries_partials() -> None:
    n = _norm()
    ctx = _ctx_for()
    ctx["record_refs"].add(("canon_refs", "missing-record-id"))
    arts = [{"ctx": ctx, "artifact_refs": []}]
    rows = gd._build_sources(n, arts, {})
    assert rows[0]["record_count"] == 0 and rows[0]["status"] == "UNKNOWN"

    # _source_summaries: project_id filter skipping unrelated artifacts + UNKNOWN + PARTIAL transitions.
    valid_art = {
        "invalid": False,
        "_norm": n,
        "ctx": {
            "source_id": "src-a",
            "source_path": "/virtual/a.json",
            "content_digest": "c1",
            "observed_at": OBS,
            "max_age_seconds": 3600,
            "historical": False,
            "source_sha": SHA,
        },
    }
    invalid_art = {
        "invalid": True,
        "source_id": "src-a",
        "detail": "broken",
        "ctx": None,
    }
    # With project_id given, invalid artifacts are skipped (L3116-3117).
    s_proj = gd._source_summaries([invalid_art], [], project_id="X2B")
    assert s_proj == []

    # Valid entry but no matching records -> status UNKNOWN (L3189).
    s_unk = gd._source_summaries([valid_art], [], project_id=None)
    assert s_unk[0]["status"] == "UNKNOWN"

    # Valid entry with matching record + invalid entry sharing source_id -> status PARTIAL (L3191).
    rec = _minimal_envelope_dict("r1", provenance={"content_digest": "c1"}, source_id="src-a", source_path="/virtual/a.json")
    s_part = gd._source_summaries([valid_art, invalid_art], [rec], project_id=None)
    assert s_part[0]["status"] == "PARTIAL"
    assert s_part[0]["artifact_count"] == 2


def test_coverage_and_task_outcomes_summaries_edge_cases(tmp_path: Path) -> None:
    # covered == 0 and total > 0 -> covered_out == 0 and percent 0.0, status VALUE.
    f1 = _write_json(
        tmp_path / "cov_zero_covered.json",
        _base_artifact(coverage_reports=[{"metric": "lines", "covered": 0, "total": 120, "status": "PASS"}]),
    )
    # NOT_RUN coverage report without counts -> coverage summary status NOT_RUN (L3352).
    f2 = _write_json(
        tmp_path / "cov_not_run.json",
        _base_artifact(
            project="4Prime",
            coverage_reports=[{"metric": "branches", "status": "NOT_RUN", "percent": 50.0}],
        ),
    )
    model = gd.build_read_model([f1, f2], as_of=AS_OF, candidate_sha=SHA)
    cov_rows = model["summary"]["coverage"]
    by_metric = {(r["project_id"], r["metric"]): r for r in cov_rows}
    assert by_metric[("X2B", "lines")]["covered"] == 0
    assert by_metric[("X2B", "lines")]["percent"] == 0.0
    assert by_metric[("4Prime", "branches")]["status"] == "NOT_RUN"

    # Task outcomes: task_id present with accepted True for one and undetermined for another.
    f3 = _write_json(
        tmp_path / "tasks.json",
        _base_artifact(
            gates=[
                {"gate": "g-acc", "task_id": "T-acc", "status": "PASS", "accepted": True},
                {"gate": "g-und", "task_id": "T-und", "status": "PASS"},
            ]
        ),
    )
    m3 = gd.build_read_model([f3], as_of=AS_OF, candidate_sha=SHA)
    ps = m3["summary"]["projects"][0]
    assert ps["task_outcomes"]["status"] == "PARTIAL"
    assert ps["task_outcomes"]["accepted_tasks"] == 1
    assert ps["task_outcomes"]["task_records"] == 2

    # Only undetermined tasks -> determined == 0 -> UNKNOWN and accepted_tasks None (L3499-3500).
    f4 = _write_json(
        tmp_path / "tasks_und.json",
        _base_artifact(gates=[{"gate": "g-und", "task_id": "T-und", "status": "PASS"}]),
    )
    m4 = gd.build_read_model([f4], as_of=AS_OF, candidate_sha=SHA)
    ps4 = m4["summary"]["projects"][0]
    assert ps4["task_outcomes"]["status"] == "UNKNOWN"
    assert ps4["task_outcomes"]["accepted_tasks"] is None
    assert ps4["task_outcomes"]["task_records"] == 1


def test_contract_canon_summary_unknown_lineage_and_data_integrity_dedupe() -> None:
    n = _norm()
    recs = [
        {"kind": "contract_ref", "lineage_status": "CUSTOM_STATUS", "source_id": "s", "source_sha": SHA, "observed_at": OBS, "evidence_refs": [], "verification_status": "PASS", "freshness": {"status": "CURRENT", "max_age_seconds": 3600}},
    ]
    contracts, canons = gd._contract_canon_summary(n, recs)
    assert contracts["lineage_status_counts"]["UNKNOWN"] == 1
    assert contracts["unresolved_lineage"] == 1
    assert canons["status"] == "UNKNOWN"

    # Data integrity dedupe of repeated load_issues (L3648) and repeated record flag issues (L3660).
    norm = _norm()
    norm.add_issue("DUP_CODE", "WARNING", "same message", source_id="s1", record_id="r1")
    norm.add_issue("DUP_CODE", "WARNING", "same message", source_id="s1", record_id="r1")
    rec = _minimal_envelope_dict("same-rec-id", kind="canon_ref", flags=["STALE"])
    integrity = gd._build_data_integrity(norm, {"canon_refs": [rec, dict(rec)]}, [])
    codes = [i["code"] for i in integrity["issues"]]
    assert codes.count("DUP_CODE") == 1
    assert codes.count("STALE_RECORD") == 1
    assert integrity["status"] == "ISSUES"


# ---------------------------------------------------------------------------
# build_read_model loading edge cases and validate_read_model
# ---------------------------------------------------------------------------


def test_build_read_model_validation_and_loading_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="max_age_seconds must be a non-negative integer"):
        gd.build_read_model([], max_age_seconds=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="max_age_seconds must be a non-negative integer"):
        gd.build_read_model([], max_age_seconds=-5)
    with pytest.raises(ValueError, match="invalid as_of timestamp"):
        gd.build_read_model([], as_of="not-a-time")
    with pytest.raises(ValueError, match="invalid candidate_sha"):
        gd.build_read_model([], candidate_sha="xyz")

    # OSError reading file -> L3779-3787; non-object JSON root -> L3802-3809.
    bad_io = _write_json(tmp_path / "unreadable.json", {"a": 1})
    non_obj = _write_json(tmp_path / "list_root.json", [1, 2, 3])
    missing_obs = _write_json(tmp_path / "no_obs.json", {"project": "X2B", "status": "PASS"})

    orig_read_bytes = Path.read_bytes

    def fail_read_bytes(self: Path) -> bytes:
        if self == bad_io:
            raise OSError("simulated permission denied")
        return orig_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", fail_read_bytes)
    model = gd.build_read_model([tmp_path], as_of=AS_OF)
    integrity = model["data_integrity"]
    assert integrity["status"] == "ISSUES"
    issue_codes = {i["code"] for i in integrity["issues"]}
    assert "INVALID_ARTIFACT" in issue_codes
    assert "MISSING_OBSERVED_AT" in issue_codes

    invalid_sources = [s for s in model["sources"] if s["status"] == "INVALID"]
    details = [s["detail"] or "" for s in invalid_sources]
    assert any("read error:" in d and "simulated permission denied" in d for d in details)
    assert any("artifact root is not a JSON object" in d for d in details)
    assert integrity["checks"]["invalid_artifacts"] == 3


def test_read_summary_and_validate_read_model_errors(tmp_path: Path) -> None:
    assert gd.read_summary({}) == {}
    assert gd.read_summary({"summary": "bad"}) == {}
    assert gd.read_summary({"summary": {"x": 1}}) == {"x": 1}

    art = _write_json(
        tmp_path / "valid.json",
        _base_artifact(
            canons=[{"id": "canon-1", "path": "docs/a.md", "status": "ACTIVE"}],
            coverage_reports=[{"metric": "lines", "covered": 90, "total": 100}],
        ),
    )
    model = gd.build_read_model([art], as_of=AS_OF, candidate_sha=SHA)
    assert gd.validate_read_model(model) == []

    m = copy.deepcopy(model)
    m["as_of"] = 12345
    assert "as_of must be a UTC timestamp string or null" in gd.validate_read_model(m)

    m = copy.deepcopy(model)
    m["entities"]["canon_refs"] = "not-array"
    assert "entities.canon_refs must be an array" in gd.validate_read_model(m)

    m = copy.deepcopy(model)
    m["entities"]["canon_refs"] = [123]
    assert "entities.canon_refs[0] must be an object" in gd.validate_read_model(m)

    m = copy.deepcopy(model)
    rec = m["entities"]["canon_refs"][0]
    del rec["kind"]
    rec["source_sha"] = "bad-sha"
    rec["observed_at"] = "2026-12-23"
    rec["evidence_status"] = "BAD_EV"
    rec["freshness"] = {"status": "NOPE"}
    errs = gd.validate_read_model(m)
    assert any("missing kind" in e for e in errs)
    assert any("invalid source_sha" in e for e in errs)
    assert any("observed_at must be UTC Z timestamp" in e for e in errs)
    assert any("invalid evidence_status" in e for e in errs)
    assert any("invalid freshness object" in e for e in errs)

    m2 = copy.deepcopy(model)
    m2["summary"] = {}
    m2["data_integrity"] = {"status": "BAD", "issues": "no", "checks": []}
    errs2 = gd.validate_read_model(m2)
    assert any("summary: missing as_of" in e for e in errs2)
    assert "data_integrity.status invalid" in errs2
    assert "data_integrity issues/checks missing" in errs2
    assert gd.validate_read_model(None) == ["model must be a JSON object"]


def test_governance_data_cli_main_output_modes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    art = _write_json(
        tmp_path / "cli_input.json",
        _base_artifact(
            gates=[{"gate": "ci-gate", "status": "PASS"}],
            coverage_reports=[{"metric": "lines", "covered": 80, "total": 100}],
        ),
    )
    out_file = tmp_path / "out" / "model.json"
    rc = gd.main([str(art), "--as-of", AS_OF, "--output", str(out_file)])
    assert rc == 0
    captured = capsys.readouterr()
    assert "Read model written:" in captured.out
    assert "AlphaDev Governance Telemetry" in captured.out
    written = json.loads(out_file.read_text(encoding="utf-8"))
    assert gd.validate_read_model(written) == []

    # With --output and --json: writes file and stdout JSON (does not print human text).
    rc2 = gd.main([str(art), "--as-of", AS_OF, "--output", str(out_file), "--json"])
    assert rc2 == 0
    cap2 = capsys.readouterr()
    assert json.loads(cap2.out)["schema"] == gd.SCHEMA

    # Error path: non-existent input -> ValueError -> return 2, stderr message.
    rc3 = gd.main([str(tmp_path / "does-not-exist.json")])
    assert rc3 == 2
    cap3 = capsys.readouterr()
    assert "error:" in cap3.err
