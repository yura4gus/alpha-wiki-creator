import hashlib
import json

import pytest

from agent_factory import integrations
from agent_factory.models import TaskSpec


def spec(root=None, **kw):
    base = dict(task_id="t", repo="r", agent_steps=[["true"]], test_command=["true"],
                owned_paths=["app"], plugin_root=str(root) if root else None)
    base.update(kw)
    return TaskSpec(**base)


def write(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc))
    return path


def harness(result="PASS", **kw):
    return {"profile": "alpha-wiki", "executor": "deterministic", "result": result,
            "engine_receipt": "runs/x/summary.json",
            "cases": {"train": {"candidate_pass": result == "PASS"}}, **kw}


def openflow(result="PASS", **kw):
    return {"kind": "repo-observed", "result": result, "tool": "openflowkit 0.3.0",
            "source": {"sha": "a" * 40}, "model_sha256": "b" * 64, **kw}


def scip_block(**kw):
    block = {
        "schema": "alpha-wiki.scip-qualification/v1",
        "provenance": "scip",
        "decision": "NATIVE_SCIP_QUALIFIED",
        "source_sha": "a" * 40,
        "artifact": {"sha256": "c" * 64},
        "references": [{
            "path": "src/app.py", "line": 3, "provenance": "scip",
            "source_sha": "a" * 40, "artifact_sha256": "c" * 64,
        }],
        "references_sha256": "d" * 64,
        "metrics": {"recall": 1.0, "precision": 1.0, "pass": True},
    }
    block.update(kw)
    return block


def test_no_evidence_is_missing_not_a_failure(tmp_path):
    got = integrations.read_evidence(spec(tmp_path))
    assert got.status == "MISSING" and got.refs == [] and "not a failure" not in got.note


def test_passing_receipts_are_bound_by_hash(tmp_path):
    h = write(tmp_path / "h2.json", harness())
    o = write(tmp_path / "ofk.json", openflow())
    got = integrations.read_evidence(spec(tmp_path, harness2_evaluation="h2.json",
                                         openflowkit_report="ofk.json"))
    assert got.status == "PASS" and len(got.sources) == 2
    assert got.sources[0]["sha256"] == hashlib.sha256(h.read_bytes()).hexdigest()
    assert got.sources[1]["sha"] == "a" * 40
    assert got.sources[1]["model_sha256"] == "b" * 64
    assert all(ref.endswith(got.sources[i]["sha256"][:16]) for i, ref in enumerate(got.refs))


def test_drift_and_unknown_are_reported_without_blocking_the_factory(tmp_path):
    write(tmp_path / "h2.json", harness("DRIFT"))
    write(tmp_path / "ofk.json", openflow("UNKNOWN"))
    got = integrations.read_evidence(spec(tmp_path, harness2_evaluation="h2.json",
                                         openflowkit_report="ofk.json"))
    assert got.status == "DRIFT" and "openflowkit: UNKNOWN" in got.note and len(got.refs) == 2


def test_bad_receipts_are_invalid_not_trusted(tmp_path):
    write(tmp_path / "h2.json", {"result": "PASS"})
    write(tmp_path / "ofk.json", openflow(source={}))
    got = integrations.read_evidence(spec(tmp_path, harness2_evaluation="h2.json",
                                         openflowkit_report="ofk.json"))
    assert got.status == "INVALID" and len(got.sources) == 2
    assert all(s["reason"] for s in got.sources)


def test_missing_optional_path_is_reported(tmp_path):
    got = integrations.read_evidence(spec(tmp_path, harness2_evaluation="absent.json"))
    assert got.status == "MISSING" and "missing absent.json" in got.note


def test_bound_scip_references_extend_openflowkit_evidence(tmp_path):
    report = write(tmp_path / "ofk.json", openflow(scip=scip_block()))
    status, detail = integrations.read_openflowkit(report)
    assert status == "PASS"
    assert detail["scip"]["decision"] == "NATIVE_SCIP_QUALIFIED"
    assert detail["scip"]["source_sha"] == "a" * 40
    assert detail["scip"]["reference_count"] == 1
    assert detail["scip"]["artifact_sha256"] == "c" * 64
    assert detail["scip"]["metrics"]["recall"] == 1.0
    got = integrations.read_evidence(spec(tmp_path, openflowkit_report="ofk.json"))
    assert got.status == "PASS" and len(got.sources) == 1
    assert got.sources[0]["scip"]["provenance"] == "scip"
    assert got.refs[0].startswith("openflowkit:PASS@")


@pytest.mark.parametrize("mutate,reason", [
    (lambda b: {**b, "provenance": "manual"}, "invalid SCIP evidence block"),
    (lambda b: {**b, "source_sha": "b" * 40}, "SCIP evidence source SHA mismatch"),
    (lambda b: {**b, "decision": "NATIVE_SCIP_NOT_QUALIFIED"}, "not qualified"),
    (lambda b: {**b, "decision": "PASS"}, "no qualification decision"),
    (lambda b: {**b, "references": [{"path": "x", "line": 1}]},
     "lacks provenance or exact source SHA"),
    (lambda b: {**b, "references": [{"path": "x", "line": 1, "provenance": "scip",
                                     "source_sha": "b" * 40}]},
     "lacks provenance or exact source SHA"),
    (lambda b: {**b, "references": "not-a-list"}, "invalid SCIP references"),
])
def test_invalid_or_unbound_scip_evidence_is_rejected(tmp_path, mutate, reason):
    report = write(tmp_path / "ofk.json",
                    openflow(scip=mutate(scip_block())))
    status, detail = integrations.read_openflowkit(report)
    assert status == "INVALID", detail
    assert reason in detail["reason"]


def test_scip_field_must_be_object_and_no_scip_keeps_detail_shape(tmp_path):
    report = write(tmp_path / "bad.json", openflow(scip=["not", "a", "block"]))
    status, detail = integrations.read_openflowkit(report)
    assert status == "INVALID" and "invalid SCIP evidence block" in detail["reason"]
    plain = write(tmp_path / "plain.json", openflow())
    status, detail = integrations.read_openflowkit(plain)
    assert status == "PASS" and "scip" not in detail
    assert set(detail) == {"kind", "result", "kind_detail", "sha", "model_sha256", "tool"}


def test_boundaries_name_each_authority():
    assert set(integrations.BOUNDARIES) == {
        "execution", "models", "context", "task_state", "quality", "architecture", "delivery"}
    assert "read-only" in integrations.BOUNDARIES["task_state"]
