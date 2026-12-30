"""AD-03E Wave 3 offline tests for tools/release_evidence.py uncovered branches.

Uses injectable fake runners for git/gh/docker/pytest, plus tiny tmp_path pytest
files for real JUnit/subprocess paths. Never calls real docker or GitHub network.
All writes are confined to tmp_path (outside the worktree).
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import runpy
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tools import release_evidence as re_ev

C = "c" * 40
D = "d" * 40
B = "b" * 40
OBSERVED = "2026-12-30T12:00:00Z"


def _cp(cmd: Any, rc: int = 0, stdout: Any = "", stderr: Any = "") -> SimpleNamespace:
    return SimpleNamespace(returncode=rc, stdout=stdout, stderr=stderr)


def _junit(tests: int = 1, failures: int = 0) -> bytes:
    cases = []
    for i in range(tests):
        body = '<failure message="fail">AssertionError</failure>' if i < failures else ""
        cases.append(f'<testcase classname="t" name="case_{i}">{body}</testcase>')
    return (
        f'<testsuite name="s" tests="{tests}" failures="{failures}" errors="0" skipped="0">'
        + "".join(cases)
        + "</testsuite>"
    ).encode("utf-8")


# ---------------------------------------------------------------------------
# Low-level helpers
# ---------------------------------------------------------------------------


def test_parse_ts_git_head_and_call_runner_edges() -> None:
    assert re_ev._parse_ts("2026-02-30T12:00:00Z") is None  # regex matches, strptime ValueError
    assert re_ev._parse_ts("2026-13-01T00:00:00Z") is None
    assert re_ev._parse_ts("not-a-ts") is None

    def failing_runner(cmd: Any, **kw: Any) -> Any:
        raise RuntimeError("git failed to spawn")

    assert re_ev._git_head(Path("."), runner=failing_runner) is None

    # _call_runner: non-int returncode -> 1; bytes decoded.
    r_nonint = re_ev._call_runner(lambda cmd, **kw: _cp(cmd, rc="bad", stdout=b"out-bytes\xff", stderr=b"err-bytes"), ["x"], cwd=None)
    assert r_nonint.returncode == 1
    assert "out-bytes" in r_nonint.stdout and r_nonint.stdout.endswith("\ufffd")
    assert r_nonint.stderr.startswith("err-bytes")

    # _call_runner: TimeoutExpired with bytes and with str payloads.
    def timeout_runner(cmd: Any, **kw: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=kw.get("timeout") or 1, output=b"partial-out", stderr=b"partial-err")

    rt = re_ev._call_runner(timeout_runner, ["slow"], cwd=None, timeout=5)
    assert rt.returncode == 124 and rt.error == "timeout"
    assert rt.stdout == "partial-out" and "partial-err" in rt.stderr and "timed out after 5s" in rt.stderr

    def timeout_str_runner(cmd: Any, **kw: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=2, output="str-out", stderr=None)

    rt2 = re_ev._call_runner(timeout_str_runner, ["slow"], cwd=None, timeout=3)
    assert rt2.returncode == 124 and rt2.stdout == "str-out"

    # _call_runner: OSError / ValueError -> 127 with redacted stderr.
    def os_err_runner(cmd: Any, **kw: Any) -> Any:
        raise OSError("token=ghp_1234567890abcdefghij missing binary")

    ro = re_ev._call_runner(os_err_runner, ["missing"], cwd=None)
    assert ro.returncode == 127 and ro.error == "OSError"
    assert "ghp_1234567890abcdefghij" not in ro.stderr


def test_write_json_atomic_cleanup_on_replace_and_unlink_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = tmp_path / "sub" / "receipt.json"

    with monkeypatch.context() as m:
        m.setattr(re_ev.os, "replace", lambda src, dst: (_ for _ in ()).throw(OSError("replace failed")))
        with pytest.raises(OSError, match="replace failed"):
            re_ev._write_json_atomic(out, {"ok": True})
    assert not out.exists()
    assert list(out.parent.iterdir()) == []  # temp file cleaned up

    # Inner os.unlink OSError swallowed while re-raising original replace error.
    with monkeypatch.context() as m:
        m.setattr(re_ev.os, "replace", lambda src, dst: (_ for _ in ()).throw(OSError("replace failed 2")))
        m.setattr(re_ev.os, "unlink", lambda p: (_ for _ in ()).throw(OSError("cannot unlink tmp")))
        with pytest.raises(OSError, match="replace failed 2"):
            re_ev._write_json_atomic(out, {"ok": True})
    assert not out.exists()
    for leftover in out.parent.iterdir():
        leftover.unlink()


def test_parse_junit_counts_invalid_xml_and_bad_attrs() -> None:
    assert re_ev._parse_junit_counts(b"<not-valid-xml") is None
    xml = b'<testsuite tests="abc" failures="-5" errors="x"><testcase classname="c" name="n"><failure/></testcase></testsuite>'
    counts = re_ev._parse_junit_counts(xml)
    assert counts is not None
    assert counts["tests"] == 1  # max(attr 0, len(testcases) 1)
    assert counts["failures"] == 1  # tc_failures 1 wins over max(0, 1)
    assert counts["failed_tests"] == ["c::n"]


# ---------------------------------------------------------------------------
# run_pytest_gate
# ---------------------------------------------------------------------------


def test_run_pytest_gate_selection_argv_and_metadata(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unsupported pytest gate_id"):
        re_ev.run_pytest_gate("unknown-gate", repo_root=tmp_path, output=tmp_path / "x.json")

    # Explicit python_cmd whitespace -> shlex [] -> fallback [sys.executable]; suite selection + no junit file.
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    (tmp_path / "tests" / "unit" / "test_fake_bom.py").write_text("# placeholder\n", encoding="utf-8")
    (tmp_path / "test_p.py").write_text("# placeholder\n", encoding="utf-8")
    seen_cmds: list[list[str]] = []

    def fake_runner(cmd: list[str], **kw: Any) -> SimpleNamespace:
        seen_cmds.append(list(cmd))
        return _cp(cmd, rc=0, stdout="pytest ok\n", stderr="")

    rec = re_ev.run_pytest_gate(
        "critical-invariants",
        repo_root=tmp_path,
        output=tmp_path / "out" / "rec.json",
        artifact_dir=tmp_path / "artifacts",
        test_paths=["test_p.py::test_one"],
        python_cmd="   ",
        source_sha=C,
        candidate_sha=C,
        baseline_sha=B,
        environment="staging",
        runner=fake_runner,
        observed_at=OBSERVED,
    )
    # target_file for test_paths "test_p.py::test_one" exists, so fake runner executed.
    assert seen_cmds and seen_cmds[0][0] == sys.executable
    assert rec["status"] == "PASS"
    assert rec["baseline_sha"] == B and rec["environment"] == "staging"
    # JUnit not written by fake runner -> pytest_exit_code basis, tests None in summary.
    assert rec["summary"]["tests"] is None
    assert rec["summary"]["verification_basis"] == "mixed_or_pytest_exit_code"

    # suite_ids selection uses catalog entry (L389).
    (tmp_path / "tests" / "unit" / "test_release_bom.py").write_text("# bom tests\n", encoding="utf-8")
    suite_calls: list[list[str]] = []

    def fake_runner_junit(cmd: list[str], **kw: Any) -> SimpleNamespace:
        suite_calls.append(list(cmd))
        for a in cmd:
            if str(a).startswith("--junitxml="):
                Path(str(a).split("=", 1)[1]).write_bytes(_junit(tests=2))
        return _cp(cmd, rc=0, stdout="ok", stderr="")

    rec2 = re_ev.run_pytest_gate(
        "critical-invariants",
        repo_root=tmp_path,
        output=tmp_path / "rec2.json",
        suite_ids=["bom-state-machine", "unknown-suite-id"],
        python_cmd=[sys.executable, "-X", "dev"],
        source_sha=C,
        candidate_sha=C,
        runner=fake_runner_junit,
        observed_at="bad-timestamp",
    )
    assert len(suite_calls) == 1
    assert "tests/unit/test_release_bom.py" in suite_calls[0]
    assert suite_calls[0][:3] == [sys.executable, "-X", "dev"]
    assert rec2["status"] == "FAIL"  # suite-selection unknown id + invalid observed-at checks fail
    check_ids = {c["id"] for c in rec2["checks"]}
    assert "suite-selection" in check_ids and "observed-at-format" in check_ids

    # Default catalog selection when neither suite_ids nor test_paths passed (L391).
    for suite in re_ev.CRITICAL_INVARIANT_SUITES:
        target_rel = suite["pytest_args"][0].split("::", 1)[0]
        f = tmp_path / target_rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("# stub\n", encoding="utf-8")
    default_calls: list[list[str]] = []

    def counting_runner(cmd: list[str], **kw: Any) -> SimpleNamespace:
        default_calls.append(list(cmd))
        return _cp(cmd, rc=1, stdout="", stderr="boom failure output")

    rec3 = re_ev.run_pytest_gate(
        "critical-invariants",
        repo_root=tmp_path,
        output=tmp_path / "rec3.json",
        python_cmd=[sys.executable],
        source_sha=C,
        candidate_sha=D,  # mismatched source/candidate -> binding FAIL too
        runner=counting_runner,
    )
    assert len(default_calls) == len(re_ev.CRITICAL_INVARIANT_SUITES)
    assert rec3["summary"]["suites_total"] == len(re_ev.CRITICAL_INVARIANT_SUITES)
    assert rec3["status"] == "FAIL"
    assert any("output_tail" in c for c in rec3["checks"] if c["id"].startswith("target-") or c.get("exit_code") == 1)


def test_run_pytest_gate_real_pytest_subprocess_on_tiny_tmp_tests(tmp_path: Path) -> None:
    # Tiny real pytest files inside tmp_path (1 pass + 1 fail, then 1 pass). Fast (~1-2s each).
    tdir = tmp_path / "tests"
    tdir.mkdir()
    mixed = tdir / "test_mixed_tiny.py"
    mixed.write_text("def test_ok():\n    assert 1 + 1 == 2\n\ndef test_fails():\n    assert 2 + 2 == 5\n", encoding="utf-8")
    passing = tdir / "test_pass_tiny.py"
    passing.write_text("def test_pass():\n    assert True\n", encoding="utf-8")

    rec_fail = re_ev.run_pytest_gate(
        "contract-tests",
        repo_root=tmp_path,
        output=tmp_path / "receipt_fail.json",
        artifact_dir=tmp_path / "artifacts",
        test_paths=["tests/test_mixed_tiny.py"],
        python_cmd=sys.executable,
        source_sha=C,
        candidate_sha=C,
        timeout_seconds=60,
    )
    assert rec_fail["status"] == "FAIL"
    assert rec_fail["summary"]["tests"] == 2
    assert rec_fail["summary"]["failures"] == 1
    assert rec_fail["summary"]["errors"] == 0
    suite_check = next(c for c in rec_fail["checks"] if c["id"].startswith("target-"))
    assert suite_check["status"] == "FAIL" and suite_check["exit_code"] == 1
    assert any("test_fails" in name for name in suite_check.get("failed_tests", []))
    junit_file = tmp_path / "artifacts" / suite_check["junit_artifact"]
    assert junit_file.is_file()

    rec_pass = re_ev.run_pytest_gate(
        "contract-tests",
        repo_root=tmp_path,
        output=tmp_path / "receipt_pass.json",
        artifact_dir=tmp_path / "artifacts_pass",
        test_paths=["tests/test_pass_tiny.py"],
        python_cmd=sys.executable,
        source_sha=C,
        candidate_sha=C,
        timeout_seconds=60,
    )
    assert rec_pass["status"] == "PASS"
    assert rec_pass["summary"]["tests"] == 1 and rec_pass["summary"]["failures"] == 0


# ---------------------------------------------------------------------------
# Identity and finding helpers
# ---------------------------------------------------------------------------


def test_identity_and_open_finding_helpers() -> None:
    assert re_ev._is_adapter_identity(None) is True
    assert re_ev._is_adapter_identity(123) is True
    assert re_ev._is_adapter_identity("ab") is True
    assert re_ev._is_adapter_identity("opencode:session-1") is True
    assert re_ev._is_adapter_identity("Independent-QA-Reviewer-42") is False

    ids = re_ev._collect_report_implementer_ids({"implementer_ids": ["Impl-One", 42, "  "], "implementer_id": "Impl-Two"})
    assert ids == {"impl-one", "impl-two"}

    assert re_ev._is_open_blocking_finding("not-a-map") is False
    assert re_ev._is_open_blocking_finding({"severity": "low", "status": "open"}) is False
    assert re_ev._is_open_blocking_finding({"severity": "high", "resolved": True}) is False
    assert re_ev._is_open_blocking_finding({"severity": "critical", "status": "CLOSED"}) is False
    assert re_ev._is_open_blocking_finding({"severity": "medium", "blocking": True, "status": "open"}) is True

    assert re_ev._commit_identities(Path("."), "not-sha", lambda *a, **k: None) == set()
    assert re_ev._commit_identities(Path("/nonexistent-dir-xyz"), C, lambda *a, **k: None) == set()
    assert re_ev._commit_identities(Path("."), C, lambda cmd, **kw: _cp(cmd, rc=1, stdout="")) == set()
    got = re_ev._commit_identities(Path("."), C, lambda cmd, **kw: _cp(cmd, rc=0, stdout="Author Name\x1fAuthor@Example.com\x1fComm Name\x1fcomm@example.com\n"))
    assert got == {"author name", "author@example.com", "comm name", "comm@example.com"}


# ---------------------------------------------------------------------------
# verify_review_bundle and import_review_bundle
# ---------------------------------------------------------------------------


def _make_bundle(
    root: Path,
    candidate: str = C,
    *,
    review_overrides: dict[str, Any] | None = None,
    bom_overrides: dict[str, Any] | None = None,
    raw_review: bytes | None = None,
    raw_bom: bytes | None = None,
) -> tuple[Path, str]:
    bundle = root / "bundle"
    bundle.mkdir(parents=True, exist_ok=True)
    review: dict[str, Any] = {
        "candidate_sha": candidate,
        "source_sha": candidate,
        "reviewed_sha": candidate,
        "verdict": "APPROVED",
        "status": "PASS",
        "reviewer": "external-qa-reviewer-01",
        "reviewer_session_id": "sess-ext-qa-1",
        "reviewer_role": "independent_qa",
        "implementer_ids": ["impl-sess-01"],
        "observed_at": OBSERVED,
        "findings": [],
        "checks": [{"id": "review-check", "status": "PASS"}],
    }
    if review_overrides:
        for k, v in review_overrides.items():
            if v is None:
                review.pop(k, None)
            else:
                review[k] = v
    review_bytes = raw_review if raw_review is not None else json.dumps(review, indent=2).encode("utf-8")
    (bundle / "independent-review.json").write_bytes(review_bytes)
    review_sha = hashlib.sha256(review_bytes).hexdigest()

    bom: dict[str, Any] = {
        "candidate_sha": candidate,
        "acceptance": {"status": "PASS", "evidence_refs": ["independent-review.json", "evidence:other"]},
    }
    if bom_overrides:
        bom.update(bom_overrides)
    bom_bytes = raw_bom if raw_bom is not None else json.dumps(bom, indent=2).encode("utf-8")
    (bundle / "bom.json").write_bytes(bom_bytes)
    bom_sha = hashlib.sha256(bom_bytes).hexdigest()
    return bundle, bom_sha


def _valid_bom_receipt(candidate: str, bom_sha: str) -> dict[str, Any]:
    return {
        "schema": re_ev.SCHEMA_BOM_VALIDATION,
        "mode": "release_candidate",
        "status": "PASS",
        "verdict": "RELEASE_CANDIDATE_VALID",
        "valid": True,
        "acceptance_status": "PASS",
        "source_sha": candidate,
        "bom_file_sha256": bom_sha,
        "observed_at": OBSERVED,
        "findings": [],
        "bom_sha256": "e" * 64,
        "release_id": "release-wave3-rc",
        "evidence": {"artifact_verification": {"ok": True}},
    }


def _bom_runner(
    bom_receipt: dict[str, Any] | None,
    *,
    write_valid_file: bool = True,
    file_bytes: bytes | None = None,
    bom_rc: int = 0,
    bom_stdout: str = "",
    commit_rc: int = 1,
    commit_out: str = "",
    captured_cmds: list[list[str]] | None = None,
):
    def runner(cmd: list[str], **kwargs: Any) -> SimpleNamespace:
        if captured_cmds is not None:
            captured_cmds.append(list(cmd))
        if cmd and cmd[0] == "git":
            return _cp(cmd, rc=commit_rc, stdout=commit_out, stderr="")
        out_path: Path | None = None
        if "--output" in cmd:
            out_path = Path(cmd[cmd.index("--output") + 1])
        if out_path is not None:
            if write_valid_file and bom_receipt is not None:
                out_path.write_text(json.dumps(bom_receipt), encoding="utf-8")
            elif file_bytes is not None:
                out_path.write_bytes(file_bytes)
        return _cp(cmd, rc=bom_rc, stdout=bom_stdout, stderr="bom stderr")

    return runner


def test_verify_review_bundle_pass_and_output_fallbacks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(re_ev, "_git_head", lambda repo_root, runner=None: C)
    bundle, bom_sha = _make_bundle(tmp_path)
    good_receipt = _valid_bom_receipt(C, bom_sha)

    # 1. Standard PASS with receipt written to --output file.
    ok, reasons, indep, bom_val = re_ev.verify_review_bundle(
        bundle_dir=bundle,
        candidate_sha=C,
        repo_root=tmp_path,
        observed_at=OBSERVED,
        now=OBSERVED,
        runner=_bom_runner(good_receipt),
    )
    assert ok is True and reasons == []
    assert indep is not None and bom_val == good_receipt
    assert indep["gate_id"] == "independent-evidence" and indep["independent"] is True
    assert indep["reviewer"] == "external-qa-reviewer-01"
    assert "release-bom:release-wave3-rc" in indep["evidence_refs"]
    assert indep["details"]["artifact_verification"] == {"ok": True}

    # 2. tmp_out has invalid JSON bytes -> L962-963 fallback parses valid proc.stdout (L965-966).
    ok2, reasons2, indep2, _ = re_ev.verify_review_bundle(
        bundle_dir=bundle,
        candidate_sha=C,
        repo_root=tmp_path,
        observed_at=OBSERVED,
        now=OBSERVED,
        runner=_bom_runner(None, write_valid_file=False, file_bytes=b"{corrupt-json", bom_rc=0, bom_stdout=json.dumps(good_receipt)),
    )
    assert ok2 is True and reasons2 == [] and indep2 is not None

    # 3. tmp_out missing + proc.stdout non-JSON -> L967-968 JSONDecodeError -> bom_receipt None -> FAIL.
    ok3, reasons3, _, _ = re_ev.verify_review_bundle(
        bundle_dir=bundle,
        candidate_sha=C,
        repo_root=tmp_path,
        observed_at=OBSERVED,
        now=OBSERVED,
        runner=_bom_runner(None, write_valid_file=False, bom_rc=1, bom_stdout="not json stdout"),
    )
    assert ok3 is False
    assert any("release-bom-validate" in r for r in reasons3)

    # 4. Auto-detected bundle/artifacts dir passed as --artifact-root (L886).
    (bundle / "artifacts").mkdir()
    cmds: list[list[str]] = []
    ok4, _, _, _ = re_ev.verify_review_bundle(
        bundle_dir=bundle,
        candidate_sha=C,
        repo_root=tmp_path,
        observed_at=OBSERVED,
        now=OBSERVED,
        runner=_bom_runner(good_receipt, captured_cmds=cmds),
    )
    assert ok4 is True
    bom_cmd = next(c for c in cmds if "-m" in c and "tools.release_bom" in c)
    assert "--artifact-root" in bom_cmd
    assert bom_cmd[bom_cmd.index("--artifact-root") + 1] == str((bundle / "artifacts").resolve())
    assert "--repo-root" in bom_cmd  # head_at_repo == candidate_sha branch (L952-953)


@pytest.mark.parametrize(
    ("case_name", "kwargs", "expect_substr"),
    [
        ("bad_observed_at", {"call_kwargs": {"observed_at": "2026-12-30 12:00"}}, "invalid --observed-at"),
        ("review_root_array", {"raw_review": b"[1, 2, 3]"}, "review report root is not a JSON object"),
        ("source_sha_alias_mismatch", {"review_overrides": {"source_sha": D}}, "review candidate_sha/source_sha mismatch"),
        ("findings_not_list", {"review_overrides": {"findings": "oops"}}, "review-findings-clear"),
        ("checks_not_list", {"review_overrides": {"checks": {"a": 1}}}, "review-checks-pass"),
        ("bom_invalid_json", {"raw_bom": b"{bad bom bytes"}, "bom-json"),
    ],
)
def test_verify_review_bundle_rejection_reasons(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case_name: str, kwargs: dict[str, Any], expect_substr: str
) -> None:
    monkeypatch.setattr(re_ev, "_git_head", lambda repo_root, runner=None: None)
    bundle, bom_sha = _make_bundle(
        tmp_path,
        review_overrides=kwargs.get("review_overrides"),
        raw_review=kwargs.get("raw_review"),
        raw_bom=kwargs.get("raw_bom"),
    )
    call_kwargs = dict(kwargs.get("call_kwargs") or {})
    if "observed_at" not in call_kwargs:
        call_kwargs["observed_at"] = OBSERVED
    ok, reasons, indep, bom_val = re_ev.verify_review_bundle(
        bundle_dir=bundle,
        candidate_sha=C,
        repo_root=tmp_path,
        now=OBSERVED,
        runner=_bom_runner(_valid_bom_receipt(C, bom_sha)),
        **call_kwargs,
    )
    assert ok is False and indep is None and bom_val is None
    assert any(expect_substr in r for r in reasons), reasons


def test_verify_review_bundle_finding_and_review_counts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(re_ev, "_git_head", lambda repo_root, runner=None: None)
    bundle, bom_sha = _make_bundle(
        tmp_path,
        review_overrides={
            "findings": [
                {"severity": "HIGH", "status": "open"},
                {"severity": "critical", "blocking": True},
                {"severity": "high", "resolved": True},
                {"severity": "high", "status": "fixed"},
                {"severity": "low", "status": "open"},
            ]
        },
    )
    ok, reasons, _, _ = re_ev.verify_review_bundle(
        bundle_dir=bundle,
        candidate_sha=C,
        repo_root=tmp_path,
        observed_at=OBSERVED,
        now=OBSERVED,
        runner=_bom_runner(_valid_bom_receipt(C, bom_sha)),
    )
    assert ok is False
    assert any("2 unresolved critical/high" in r for r in reasons)


def test_import_review_bundle_pass_rollback_and_rejection_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(re_ev, "_git_head", lambda repo_root, runner=None: C)

    # 1. Full PASS import writes both receipts into dest_dir.
    bundle, bom_sha = _make_bundle(tmp_path / "pass")
    dest = tmp_path / "pass" / "dest"
    rc, reasons = re_ev.import_review_bundle(
        bundle_dir=bundle,
        dest_dir=dest,
        candidate_sha=C,
        repo_root=tmp_path,
        observed_at=OBSERVED,
        now=OBSERVED,
        runner=_bom_runner(_valid_bom_receipt(C, bom_sha)),
    )
    assert rc == 0 and reasons == []
    assert (dest / "independent-evidence.json").is_file()
    assert (dest / "release-bom-validation.json").is_file()

    # 2. Atomic replace failure on 2nd file rolls back 1st target, with unlink OSError tolerated.
    bundle2, bom_sha2 = _make_bundle(tmp_path / "rollback")
    dest2 = tmp_path / "rollback" / "dest"
    real_replace = os.replace
    calls = {"n": 0}

    def fail_second_replace(src: Any, dst: Any) -> None:
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("simulated replace failure")
        return real_replace(src, dst)

    real_unlink = Path.unlink
    unlink_failed_once: set[Path] = set()

    def flaky_unlink(self: Path, *a: Any, **kw: Any) -> None:
        # Fail once on replaced target cleanup and once on tmp file cleanup (L1130, L1138).
        if self not in unlink_failed_once and (self.name == "independent-evidence.json" or self.name.startswith(".import-")):
            unlink_failed_once.add(self)
            raise OSError("simulated unlink failure")
        return real_unlink(self, *a, **kw)

    with monkeypatch.context() as m:
        m.setattr(re_ev.os, "replace", fail_second_replace)
        m.setattr(Path, "unlink", flaky_unlink)
        rc_rb, reasons_rb = re_ev.import_review_bundle(
            bundle_dir=bundle2,
            dest_dir=dest2,
            candidate_sha=C,
            repo_root=tmp_path,
            observed_at=OBSERVED,
            now=OBSERVED,
            rejection_report=tmp_path / "rollback" / "outside-reject.json",
            runner=_bom_runner(_valid_bom_receipt(C, bom_sha2)),
        )
    assert rc_rb == 1
    assert any("atomic write failed: OSError" in r for r in reasons_rb)
    assert (tmp_path / "rollback" / "outside-reject.json").is_file()
    # Clean up simulated leftover unlinks.
    for p in dest2.glob("*"):
        p.unlink()

    # 3. Rejection report inside dest_dir is suppressed; OSError from resolve also suppresses (L1152-1153).
    bundle3, bom_sha3 = _make_bundle(tmp_path / "rej", review_overrides={"verdict": "REJECT"})
    dest3 = tmp_path / "rej" / "clean-dest"
    inside_rep = dest3 / "reject.json"
    rc_in, _ = re_ev.import_review_bundle(
        bundle_dir=bundle3,
        dest_dir=dest3,
        candidate_sha=C,
        observed_at=OBSERVED,
        now=OBSERVED,
        rejection_report=inside_rep,
        runner=_bom_runner(_valid_bom_receipt(C, bom_sha3)),
    )
    assert rc_in == 1
    assert not dest3.exists() and not inside_rep.exists()

    real_resolve = Path.resolve

    def failing_resolve(self: Path, *a: Any, **kw: Any) -> Path:
        if self.name == "resolve-fails.json":
            raise OSError("resolve failed")
        return real_resolve(self, *a, **kw)

    with monkeypatch.context() as m:
        m.setattr(Path, "resolve", failing_resolve)
        rep_fail = tmp_path / "resolve-fails.json"
        rc_rf, _ = re_ev.import_review_bundle(
            bundle_dir=bundle3,
            dest_dir=tmp_path / "rej" / "dest-rf",
            candidate_sha=C,
            observed_at=OBSERVED,
            now=OBSERVED,
            rejection_report=rep_fail,
            runner=_bom_runner(_valid_bom_receipt(C, bom_sha3)),
        )
    assert rc_rf == 1 and not (tmp_path / "resolve-fails.json").exists()

    # Rejection report write raising OSError is swallowed (L1165-1166).
    blocker_file = tmp_path / "blocker"
    blocker_file.write_text("i am a regular file", encoding="utf-8")
    bad_rep = blocker_file / "cannot-create-parent" / "reject.json"
    rc_bad_rep, reasons_bad_rep = re_ev.import_review_bundle(
        bundle_dir=bundle3,
        dest_dir=tmp_path / "rej" / "dest-br",
        candidate_sha=C,
        observed_at=OBSERVED,
        now=OBSERVED,
        rejection_report=bad_rep,
        runner=_bom_runner(_valid_bom_receipt(C, bom_sha3)),
    )
    assert rc_bad_rep == 1 and reasons_bad_rep

    # External rejection report written with sanitized reasons.
    good_rep = tmp_path / "written-rejection.json"
    rc_gr, _ = re_ev.import_review_bundle(
        bundle_dir=bundle3,
        dest_dir=tmp_path / "rej" / "dest-gr",
        candidate_sha="short-sha",
        observed_at=OBSERVED,
        now=OBSERVED,
        rejection_report=good_rep,
        runner=_bom_runner(_valid_bom_receipt("short-sha", bom_sha3)),
    )
    assert rc_gr == 1
    rep_doc = json.loads(good_rep.read_text(encoding="utf-8"))
    assert rep_doc["status"] == "REJECTED" and rep_doc["candidate_sha"] is None


# ---------------------------------------------------------------------------
# runtime identity
# ---------------------------------------------------------------------------


def test_produce_runtime_identity_bad_json_and_registry_pass(tmp_path: Path) -> None:
    digest = "sha256:" + "9" * 64
    out1 = tmp_path / "rt-bad.json"
    r1 = re_ev.produce_runtime_identity(
        candidate_sha=C,
        image="registry.example.invalid/img:latest",
        digest=digest,
        output=out1,
        environment="prod",
        runner=lambda cmd, **kw: _cp(cmd, rc=0, stdout="not json inspect", stderr=""),
    )
    assert r1["status"] == "FAIL"
    assert r1["environment"] == "prod"
    assert next(c for c in r1["checks"] if c["id"] == "docker-image-inspect")["status"] == "FAIL"

    inspect_payload = [
        {
            "Id": digest,
            "RepoDigests": [f"registry.example.invalid/img@{digest}"],
            "Config": {"Labels": {"org.opencontainers.image.revision": C}},
        }
    ]
    r2 = re_ev.produce_runtime_identity(
        candidate_sha=C,
        image="registry.example.invalid/img:latest",
        digest=digest,
        provenance="registry_digest",
        output=tmp_path / "rt-ok.json",
        runner=lambda cmd, **kw: _cp(cmd, rc=0, stdout=json.dumps(inspect_payload), stderr=""),
    )
    assert r2["status"] == "PASS"
    assert r2["details"]["runtime_identity"]["verified_inspect"] is True
    assert json.loads((tmp_path / "rt-ok.json").read_text(encoding="utf-8"))["status"] == "PASS"


# ---------------------------------------------------------------------------
# Globs, YAML list scanner, workflow route scanning
# ---------------------------------------------------------------------------


def test_glob_and_ref_pattern_helpers() -> None:
    rx = re_ev._glob_regex("refs/tags/v**/?")
    assert rx.fullmatch("refs/tags/v1.0/x") is not None
    assert rx.fullmatch("refs/tags/v1.0/xy") is None
    assert rx.fullmatch("refs/tags/other/x") is None

    assert re_ev._globs_overlap("*", "refs/tags/v1") is True
    assert re_ev._globs_overlap("refs/tags/v*", "refs/tags/v1.2") is True
    assert re_ev._globs_overlap("refs/tags/alpha", "refs/tags/beta") is False
    assert re_ev._glob_covers("~ALL", "refs/tags/v1") is True
    assert re_ev._glob_covers("*", "refs/tags/v1") is True
    assert re_ev._normalize_ref_pattern("v1.*") == "refs/tags/v1.*"
    assert re_ev._normalize_ref_pattern("refs/tags/v*") == "refs/tags/v*"
    assert re_ev._normalize_ref_pattern("~ALL") == "~ALL"


def test_list_items_after_key_inline_quoted_blank_lines() -> None:
    lines = [
        "tags: 'v1.0'",
        "",
        "  - 'v2.*' # trailing comment",
        "   ",
        "  - v3.0",
        "next_key: value",
    ]
    assert re_ev._list_items_after_key(lines, "tags") == ["v1.0", "v2.*", "v3.0"]
    assert re_ev._list_items_after_key(["branches: [main, 'dev', \"\"]"], "branches") == ["main", "dev"]
    assert re_ev._list_items_after_key(["tags: []"], "tags") == []


def _write_workflows(root: Path) -> Path:
    wf = root / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "tag-release.yml").write_text(
        "# leading comment line\n"
        "name: tag-release\n"
        "on:\n"
        "  push:\n"
        "    tags:\n"
        "      - 'refs/tags/v*'\n"
        "      - refs/tags/release-1\n"
        "jobs:\n"
        "  release:\n"
        "    if: github.ref == 'refs/tags/v1.2.3'\n"
        "    environment: production\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - run: helm upgrade my-release ./chart\n"
        "  staging-job:\n"
        "    environment:\n"
        "\n"
        "      name: \"staging-env\"\n"
        "    runs-on: ubuntu-latest\n",
        encoding="utf-8",
    )
    (wf / "env-deploy.yaml").write_text(
        "name: env-deploy\n"
        "on:\n"
        "  workflow_dispatch:\n"
        "jobs:\n"
        "  publish:\n"
        "    environment:\n"
        "      name: prod-env\n"
        "    steps:\n"
        "      - uses: docker/build-push-action@v6\n"
        "        with:\n"
        "          push: true\n"
        "      - run: helm upgrade second ./chart\n",
        encoding="utf-8",
    )
    return wf


def test_scan_single_workflow_and_scan_release_routes(tmp_path: Path) -> None:
    _write_workflows(tmp_path)

    single = re_ev._scan_single_workflow(tmp_path / ".github" / "workflows" / "tag-release.yml", ".github/workflows/tag-release.yml")
    assert "v*" in single["tag_globs"]
    assert "v1.2.3" in single["tag_globs"]
    assert "release-1*" in single["tag_globs"]
    assert set(single["environment_names"]) == {"production", "staging-env"}
    targets = [s["target"] for s in single["deploy_sites"]]
    assert targets == ["helm-deploy"]  # no docker build-push without push: true

    tag_scan = re_ev.scan_release_routes(tmp_path, "tag:refs/tags/v1.2.3")
    assert tag_scan["kind"] == "tag" and tag_scan["pattern"] == "v1.2.3"
    assert tag_scan["route_exists"] is True and tag_scan["matching_workflow_count"] == 1
    assert "production" in tag_scan["route_environment_names"]

    env_scan = re_ev.scan_release_routes(tmp_path, "github-environment:production")
    assert env_scan["kind"] == "environment" and env_scan["pattern"] == "production"
    assert env_scan["route_exists"] is True and env_scan["matching_workflows"] == [".github/workflows/tag-release.yml"]

    env_miss = re_ev.scan_release_routes(tmp_path, "github-environment:no-such-env")
    assert env_miss["route_exists"] is False

    branch_scan = re_ev.scan_release_routes(tmp_path, "branch:main")
    assert branch_scan["kind"] == "branch" and branch_scan["pattern"] == "main"
    assert branch_scan["matching_workflow_count"] == 2  # both workflows
    assert branch_scan["duplicate_deployment_route"] is True
    assert branch_scan["duplicates"][0]["target"] == "helm-deploy"
    assert branch_scan["duplicates"][0]["site_count"] == 2

    # Empty/nonexistent workflows dir -> route_exists False.
    empty_scan = re_ev.scan_release_routes(tmp_path / "empty", "tag:v1")
    assert empty_scan["workflows_scanned"] == 0 and empty_scan["route_exists"] is False


# ---------------------------------------------------------------------------
# Rulesets and protection files
# ---------------------------------------------------------------------------


def test_ruleset_covers_tag_and_protection_file_loaders(tmp_path: Path) -> None:
    ok, why = re_ev._ruleset_covers_tag({"target": "branch"}, "v1")
    assert ok is False and why == "target is not tag"

    ok, why = re_ev._ruleset_covers_tag({"target": "tag", "enforcement": "evaluate"}, "v1")
    assert ok is False and "enforcement is evaluate" in why

    ok, why = re_ev._ruleset_covers_tag(
        {"target": "tag", "enforcement": "active", "conditions": {"ref_name": {"include": ["main"]}}}, "v1"
    )
    assert ok is False and "do not cover" in why

    active_excl = {
        "target": "tag",
        "enforcement": "active",
        "conditions": {"ref_name": {"include": ["v*"], "exclude": ["v1-beta"]}},
        "rules": [{"type": "non_fast_forward"}],
    }
    ok, why = re_ev._ruleset_covers_tag(active_excl, "v1-beta")
    assert ok is False and "overlaps route ref pattern" in why

    ok, why = re_ev._ruleset_covers_tag(
        {"target": "tag", "enforcement": "active", "conditions": {"ref_name": {"include": ["v*"]}}, "rules": []}, "v1"
    )
    assert ok is False and "lacks protective rules" in why

    ok, why = re_ev._ruleset_covers_tag(
        {
            "target": "tag",
            "enforcement": "active",
            "conditions": {"ref_name": {"include": ["v*"], "exclude": ["internal-*"]}},
            "rules": [{"type": "deletion"}],
        },
        "v1.0",
    )
    assert ok is True and "protective rules" in why

    missing = tmp_path / "missing.json"
    invalid = tmp_path / "invalid.json"
    invalid.write_text("{broken json", encoding="utf-8")
    valid = tmp_path / "valid.json"
    valid.write_text('{"ok": 1}', encoding="utf-8")
    docs, errors = re_ev._load_protection_files([str(missing), str(invalid), str(valid)])
    assert docs == [{"ok": 1}] and len(errors) == 2
    assert any("protection evidence file missing" in e for e in errors)
    assert any("protection evidence file invalid JSON" in e and "JSONDecodeError" in e for e in errors)

    rs1 = {"target": "tag", "rules": [{"type": "deletion"}], "name": "rs1"}
    rs_no_target = {"name": "no-target-rs", "rules": [{"type": "deletion"}], "conditions": {"ref_name": {}}}
    collected = re_ev._collect_rulesets_from_docs(
        [[rs1], {"rulesets": [rs1, "skip-non-dict"]}, rs1, rs_no_target, {"rules": []}]
    )
    assert len(collected) == 3  # rs1 from list, rulesets wrapper, and bare dict; rs_no_target filtered out by target check

    env_docs = [
        "not-mapping-doc",
        [{"name": "other", "protection_rules": [{"type": "required_reviewers"}]}, "str-in-list"],
        {"environment": "production", "protection_rules": ["str-rule", {"type": "required_reviewers"}]},
    ]
    assert re_ev._env_protection_verified(env_docs, ["production"]) == (True, ["production"])
    assert re_ev._env_protection_verified(env_docs, ["production", "staging"]) == (False, ["production"])


# ---------------------------------------------------------------------------
# produce_release_route (API, branch, environment, evidence paths)
# ---------------------------------------------------------------------------


def _route_check(receipt: dict[str, Any], check_id: str) -> dict[str, Any]:
    return next(c for c in receipt["checks"] if c["id"] == check_id)


def test_produce_release_route_basic_and_api_errors(tmp_path: Path) -> None:
    _write_workflows(tmp_path)

    # Invalid SHA and invalid api_repo format.
    r_bad = re_ev.produce_release_route(
        route="tag:v1", candidate_sha="short", output=tmp_path / "r1.json", repo_root=tmp_path, api_repo="bad format!"
    )
    assert r_bad["status"] == "FAIL"
    assert "candidate SHA must be exact 40-hex" in r_bad["details"]["protection_reasons"]
    assert any("invalid --api-repo format" in x for x in _route_check(r_bad, "release-route-protection-verified")["api_errors"])

    # Empty route -> default scan, route_exists False.
    r_empty = re_ev.produce_release_route(
        route="  ", candidate_sha=C, output=tmp_path / "r0.json", repo_root=tmp_path
    )
    assert r_empty["details"]["release_route"]["route"] == "UNSPECIFIED"
    assert r_empty["status"] == "FAIL"

    # gh api rulesets non-JSON output.
    runner_nonjson = lambda cmd, **kw: _cp(cmd, rc=0, stdout="non json output", stderr="")  # noqa: E731
    r_nj = re_ev.produce_release_route(
        route="tag:v1", candidate_sha=C, output=tmp_path / "r2.json", repo_root=tmp_path,
        api_repo="owner/repo", runner=runner_nonjson,
    )
    assert "gh api rulesets returned non-JSON output" in _route_check(r_nj, "release-route-protection-verified")["api_errors"]

    # Mixed list response: non-dict skipped, inline ruleset appended, numeric id detail failures.
    listed = [
        "non-dict-item",
        {
            "name": "inline-tag-rs",
            "target": "tag",
            "enforcement": "active",
            "conditions": {"ref_name": {"include": ["refs/tags/v*"]}},
            "rules": [{"type": "non_fast_forward"}],
        },
        {"id": 123},
        {"id": "456"},
        {"id": "789"},
    ]
    inline_rs = listed[1]

    def runner_mixed(cmd: list[str], **kw: Any) -> SimpleNamespace:
        if cmd[:3] == ["gh", "api", "repos/owner/repo/rulesets"]:
            return _cp(cmd, rc=0, stdout=json.dumps(listed), stderr="")
        if cmd[2] == "repos/owner/repo/rulesets/123":
            return _cp(cmd, rc=1, stdout="", stderr="HTTP 403: forbidden ghp_1234567890abcdefgh")
        if cmd[2] == "repos/owner/repo/rulesets/456":
            return _cp(cmd, rc=0, stdout="bad detail json", stderr="")
        if cmd[2] == "repos/owner/repo/rulesets/789":
            return _cp(cmd, rc=0, stdout=json.dumps(inline_rs), stderr="")
        return _cp(cmd, rc=1, stdout="", stderr="unexpected")

    r_mixed = re_ev.produce_release_route(
        route="tag:v1", candidate_sha=C, output=tmp_path / "r3.json", repo_root=tmp_path,
        api_repo="owner/repo", runner=runner_mixed, environment="ci",
    )
    api_errors = _route_check(r_mixed, "release-route-protection-verified")["api_errors"]
    assert any("gh api ruleset 123 failed rc=1" in e for e in api_errors)
    assert "ghp_1234567890abcdefgh" not in " ".join(api_errors)
    assert any("gh api ruleset 456 returned invalid JSON" in e for e in api_errors)
    # Inline and 789 rulesets qualify, but api_errors non-empty -> protection_verified False.
    assert _route_check(r_mixed, "release-route-protection-verified")["qualifying_rulesets"] == ["inline-tag-rs", "inline-tag-rs"]
    assert r_mixed["environment"] == "ci"

    # gh api rulesets list response not a list -> expected list response error.
    r_notlist = re_ev.produce_release_route(
        route="tag:v1", candidate_sha=C, output=tmp_path / "r4.json", repo_root=tmp_path,
        api_repo="owner/repo", runner=lambda cmd, **kw: _cp(cmd, rc=0, stdout='{"not": "list"}', stderr=""),
    )
    assert "gh api rulesets expected list response" in _route_check(r_notlist, "release-route-protection-verified")["api_errors"]


def test_produce_release_route_environment_and_tag_env_api(tmp_path: Path) -> None:
    _write_workflows(tmp_path)

    # Environment route (L1748 env_names_required = [pattern]).
    def runner_env_fail(cmd: list[str], **kw: Any) -> SimpleNamespace:
        if cmd[2] == "repos/owner/repo/rulesets":
            return _cp(cmd, rc=0, stdout="[]", stderr="")
        if cmd[2] == "repos/owner/repo/environments/production":
            return _cp(cmd, rc=1, stdout="", stderr="HTTP 404 not found")
        return _cp(cmd, rc=1, stdout="", stderr="unexpected")

    r_env_fail = re_ev.produce_release_route(
        route="github-environment:production", candidate_sha=C, output=tmp_path / "e1.json",
        repo_root=tmp_path, api_repo="owner/repo", runner=runner_env_fail,
    )
    assert any("gh api environment production failed rc=1" in e for e in _route_check(r_env_fail, "release-route-protection-verified")["api_errors"])

    # Env invalid JSON response.
    def runner_env_badjson(cmd: list[str], **kw: Any) -> SimpleNamespace:
        if cmd[2] == "repos/owner/repo/rulesets":
            return _cp(cmd, rc=0, stdout="[]", stderr="")
        return _cp(cmd, rc=0, stdout="not-json-env", stderr="")

    r_env_bj = re_ev.produce_release_route(
        route="github-environment:production", candidate_sha=C, output=tmp_path / "e2.json",
        repo_root=tmp_path, api_repo="owner/repo", runner=runner_env_badjson,
    )
    assert any("gh api environment production returned invalid JSON" in e for e in _route_check(r_env_bj, "release-route-protection-verified")["api_errors"])

    # Env protection verified via API response -> environment route PASS.
    def runner_env_ok(cmd: list[str], **kw: Any) -> SimpleNamespace:
        if cmd[2] == "repos/owner/repo/rulesets":
            return _cp(cmd, rc=0, stdout="[]", stderr="")
        if cmd[2] == "repos/owner/repo/environments/production":
            return _cp(cmd, rc=0, stdout=json.dumps({"name": "production", "protection_rules": [{"type": "wait_timer"}]}), stderr="")
        return _cp(cmd, rc=1, stdout="", stderr="unexpected")

    r_env_ok = re_ev.produce_release_route(
        route="github-environment:production", candidate_sha=C, output=tmp_path / "e3.json",
        repo_root=tmp_path, api_repo="owner/repo", runner=runner_env_ok, environment="stage",
    )
    assert r_env_ok["status"] == "PASS", r_env_ok["details"]["protection_reasons"]
    assert _route_check(r_env_ok, "release-route-protection-verified")["environment_protection_verified"] == ["production"]
    assert r_env_ok["environment"] == "stage"

    # Tag route with workflow environment names -> L1750 env_names_required from route_environment_names.
    def runner_tag_env(cmd: list[str], **kw: Any) -> SimpleNamespace:
        if cmd[2] == "repos/owner/repo/rulesets":
            rs = {
                "name": "tag-rs", "target": "tag", "enforcement": "active",
                "conditions": {"ref_name": {"include": ["v*"]}}, "rules": [{"type": "non_fast_forward"}],
            }
            return _cp(cmd, rc=0, stdout=json.dumps([rs]), stderr="")
        if cmd[2] in {"repos/owner/repo/environments/production", "repos/owner/repo/environments/staging-env"}:
            env_name = cmd[2].rsplit("/", 1)[-1]
            return _cp(cmd, rc=0, stdout=json.dumps({"name": env_name, "protection_rules": [{"type": "required_reviewers"}]}), stderr="")
        return _cp(cmd, rc=1, stdout="", stderr="unexpected")

    r_tag_env = re_ev.produce_release_route(
        route="tag:v1.0", candidate_sha=C, output=tmp_path / "e4.json",
        repo_root=tmp_path, api_repo="owner/repo", runner=runner_tag_env,
    )
    assert r_tag_env["status"] == "PASS", _route_check(r_tag_env, "release-route-protection-verified")
    assert _route_check(r_tag_env, "release-route-protection-verified")["environment_protection_verified"] == ["production", "staging-env"]


def test_produce_release_route_branch_protection_file_and_dup_fail(tmp_path: Path) -> None:
    _write_workflows(tmp_path)
    prot_paths: list[str] = []
    for name, payload in (
        ("prot_a", {"name": "main-rule", "branch": "main", "required_status_checks": {"strict": True}}),
        ("prot_b", {"name": "other-rule", "branch": "develop", "required_status_checks": {}}),
        ("prot_c", {"name": "no-branch-rule", "enforce_admins": {"enabled": True}}),
        ("prot_d", "non-mapping-json-value"),
    ):
        p = tmp_path / f"{name}.json"
        p.write_text(json.dumps(payload), encoding="utf-8")
        prot_paths.append(str(p))

    r_branch = re_ev.produce_release_route(
        route="branch:main",
        candidate_sha=C,
        output=tmp_path / "branch.json",
        repo_root=tmp_path,
        protection_evidence=[*prot_paths, str(tmp_path / "absent-prot.json")],
        environment="production-branch",
    )
    assert r_branch["status"] == "FAIL"  # absent-prot.json file_error + duplicate helm-deploy routes + env rules
    prot_check = _route_check(r_branch, "release-route-protection-verified")
    assert prot_check["qualifying_rulesets"] == ["main-rule", "no-branch-rule"]
    assert any("protection evidence file missing" in x for x in prot_check["file_errors"])
    assert _route_check(r_branch, "duplicate-deployment-route-check")["status"] == "FAIL"
    assert r_branch["environment"] == "production-branch"
    assert any("protection-evidence:prot_a.json#sha256:" in r for r in r_branch["evidence_refs"])

    # Clean branch route without duplicate deployments -> PASS.
    wf_dir = tmp_path / "clean-repo" / ".github" / "workflows"
    wf_dir.mkdir(parents=True)
    (wf_dir / "main.yml").write_text("name: main\non:\n  push:\n    branches: [main]\njobs:\n  deploy:\n    steps:\n      - run: echo ok\n", encoding="utf-8")
    r_clean = re_ev.produce_release_route(
        route="branch:main", candidate_sha=C, output=tmp_path / "branch-clean.json",
        repo_root=tmp_path / "clean-repo", protection_evidence=[prot_paths[0], prot_paths[2]],
    )
    assert r_clean["status"] == "PASS", r_clean


# ---------------------------------------------------------------------------
# CLI main
# ---------------------------------------------------------------------------


def test_release_evidence_main_error_codes_and_module_entry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def raise_value_error(*args: Any, **kwargs: Any) -> Any:
        raise ValueError("invalid producer option")

    monkeypatch.setattr(re_ev, "run_pytest_gate", raise_value_error)
    rc = re_ev.main(["invariants", "--output", str(tmp_path / "out.json")])
    assert rc == 1
    assert "release_evidence error: ValueError: invalid producer option" in capsys.readouterr().err

    # Unknown command after parsing falls through to return 2 (L2003).
    class FakeParser:
        def parse_args(self, argv: Any = None) -> Any:
            return SimpleNamespace(command="unhandled-command")

    monkeypatch.setattr(re_ev, "_build_parser", lambda: FakeParser())
    assert re_ev.main([]) == 2

    # Direct SystemExit handling using fresh module namespace (also covers L2007 __main__ guard).
    monkeypatch.setattr(sys, "argv", ["tools.release_evidence", "--help"])
    with pytest.raises(SystemExit) as exc_info:
        runpy.run_path(str(Path(re_ev.__file__)), run_name="__main__")
    assert exc_info.value.code == 0
    capsys.readouterr()  # drain help output


def test_release_evidence_main_argparse_exit_code_direct() -> None:
    # Parse error (missing required subcommand) returns exit code 2 via main's SystemExit handler.
    assert re_ev.main([]) == 2
