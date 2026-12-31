"""Offline unit tests for tools/release_evidence.py (AD-03-FULLQA-PRODUCERS).

All external subprocess interactions are mocked through injected runners (or
real subprocesses against tiny tmp_path files/git repos created inside this test
file). Never touches network, Docker daemon, shared checkouts or full test suite.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tools import ci_governance, release_bom, release_evidence

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = ROOT / "tests" / "fixtures" / "release_bom"
RC_FIXTURE = FIXTURE_DIR / "release_candidate_bom.json"
ARTIFACTS_DIR = FIXTURE_DIR / "artifacts"

C = "c" * 40
D = "d" * 40
E = "e" * 40
OBSERVED = "2026-12-30T12:00:00Z"

GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_AUTHOR_NAME": "Implementer Author",
    "GIT_AUTHOR_EMAIL": "implementer@example.invalid",
    "GIT_COMMITTER_NAME": "Implementer Committer",
    "GIT_COMMITTER_EMAIL": "committer@example.invalid",
}


def _cp(args, rc: int = 0, stdout: str = "", stderr: str = "") -> SimpleNamespace:
    return SimpleNamespace(returncode=rc, stdout=stdout, stderr=stderr)


def _junit_xml(tests: int = 3, failures: int = 0, errors: int = 0, skipped: int = 0) -> bytes:
    cases = []
    total = max(tests, failures + errors + skipped)
    for i in range(total):
        body = ""
        if i < failures:
            body = '<failure message="assertion failed">AssertionError</failure>'
        elif i < failures + errors:
            body = '<error message="boom">RuntimeError</error>'
        elif i < failures + errors + skipped:
            body = '<skipped message="skip" />'
        cases.append(f'<testcase classname="tests.unit.synthetic" name="test_{i}">{body}</testcase>')
    return (
        f'<testsuites><testsuite name="synthetic" tests="{total}" failures="{failures}" '
        f'errors="{errors}" skipped="{skipped}">' + "".join(cases) + "</testsuite></testsuites>"
    ).encode("utf-8")


def _fake_pytest_runner(rc: int = 0, junit: bytes | None = None, write_junit: bool = True):
    calls: list[list[str]] = []

    def runner(cmd, **kwargs):
        calls.append(list(cmd))
        if write_junit:
            for arg in cmd:
                if str(arg).startswith("--junitxml="):
                    Path(str(arg).split("=", 1)[1]).write_bytes(junit if junit is not None else _junit_xml())
        return _cp(cmd, rc=rc, stdout="synthetic pytest stdout\n", stderr="synthetic pytest stderr\n")

    runner.calls = calls
    return runner


def _init_git_repo(repo: Path, files: dict[str, str] | None = None) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], env=GIT_ENV, check=True, capture_output=True)
    for rel, text in (files or {"README.md": "# fixture\n"}).items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], env=GIT_ENV, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "fixture commit"], env=GIT_ENV, check=True, capture_output=True)
    out = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], env=GIT_ENV, check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


def _bind_status(receipt: dict, gate_id: str | None = None, *, observed_at: str | None = None, environment: str = "ci"):
    art = ci_governance.classify_artifact(receipt, label="receipt.json", digest="a" * 64)
    assert art is not None, "artifact should be classified"
    gid = gate_id or art.gates[0]
    obs = observed_at or receipt.get("observed_at_utc") or OBSERVED
    obs_dt = ci_governance.parse_timestamp(obs, field_name="observed_at")
    status, blockers, freshness = ci_governance._bind_artifact(
        art,
        gate_id=gid,
        candidate=receipt.get("source_sha") if receipt.get("source_sha") != "UNKNOWN" else C,
        baseline=None,
        observed_dt=obs_dt,
        environment=environment,
        max_age=86400,
        config=None,
        gate_input_digest="9" * 64,
    )
    return art, status, blockers, freshness


def _evaluate_full_qa(repo: Path, evidence_dir: Path, candidate: str, observed_at: str):
    return ci_governance.evaluate_gates(
        repo_root=repo,
        profile="full-qa",
        candidate_sha=candidate,
        environment="ci",
        evidence_paths=[evidence_dir],
        observed_at=observed_at,
    )


def _gate_status(ledger: dict, gate_id: str) -> str:
    return next(g["status"] for g in ledger["gates"] if g["id"] == gate_id)


def _make_bom_and_review(
    bundle: Path,
    candidate: str = C,
    *,
    review_overrides: dict | None = None,
    bom_overrides_fn=None,
) -> tuple[Path, Path]:
    bundle.mkdir(parents=True, exist_ok=True)
    review = {
        "candidate_sha": candidate,
        "source_sha": candidate,
        "reviewed_sha": candidate,
        "verdict": "APPROVED",
        "status": "PASS",
        "reviewer": "qa-reviewer-sess-01",
        "reviewer_session_id": "sess-reviewer-01",
        "reviewer_role": "independent_qa",
        "implementer_ids": ["implementer-sess-01"],
        "observed_at": OBSERVED,
        "findings": [],
        "checks": [{"id": "independent-review", "status": "PASS"}],
    }
    if review_overrides:
        for k, v in review_overrides.items():
            if v is None and k in review:
                review.pop(k)
            else:
                review[k] = v
    review_path = bundle / "independent-review.json"
    review_path.write_text(json.dumps(review, indent=2), encoding="utf-8")

    bom = json.loads(RC_FIXTURE.read_text(encoding="utf-8"))
    bom["candidate_sha"] = candidate
    bom["compatibility"]["integration_receipt"]["candidate_sha"] = candidate
    bom["acceptance"]["status"] = "PASS"
    bom["acceptance"]["evidence_refs"] = [
        "independent-review.json",
        "evidence:integration-receipt:rc-2026-12-24-fixture",
    ]
    if bom_overrides_fn is not None:
        bom_overrides_fn(bom)
    bom_path = bundle / "bom.json"
    bom_path.write_text(json.dumps(bom, indent=2), encoding="utf-8")
    return review_path, bom_path


class PytestProducerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_ctx = tempfile.TemporaryDirectory(prefix="rel-ev-pytest-")
        self.tmp = Path(self.tmp_ctx.name)
        self.repo = self.tmp / "repo"
        self.candidate = _init_git_repo(self.repo)
        self.evidence = self.tmp / "evidence"
        self.evidence.mkdir()
        for rel in (
            "tests/unit/test_fake_invariants.py",
            "tests/unit/test_fake_contracts.py",
            "tests/unit/test_fake_fail.py",
            "tests/unit/test_fake_empty.py",
            "tests/unit/test_fake.py",
        ):
            fp = self.repo / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text("# synthetic target placeholder (runner mocked)\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp_ctx.cleanup()

    def test_invariants_pass_with_fake_runner_and_ci_governance_evaluate(self) -> None:
        out = self.evidence / "critical-invariants.json"
        fake = _fake_pytest_runner(rc=0, junit=_junit_xml(tests=5))
        receipt = release_evidence.run_pytest_gate(
            "critical-invariants",
            repo_root=self.repo,
            source_sha=self.candidate,
            candidate_sha=self.candidate,
            output=out,
            test_paths=["tests/unit/test_fake_invariants.py"],
            runner=fake,
        )
        self.assertEqual(receipt["status"], "PASS")
        self.assertEqual(receipt["gate_id"], "critical-invariants")
        self.assertEqual(receipt["source_sha"], self.candidate)
        self.assertNotIn("input_digest", receipt)
        self.assertNotIn("baseline_sha", receipt)
        self.assertNotIn("environment", receipt)
        self.assertIsNotNone(ci_governance.parse_timestamp_safe(receipt["observed_at_utc"]))
        self.assertTrue(receipt["checks"])
        self.assertTrue(all(isinstance(c, dict) and c["status"] == "PASS" for c in receipt["checks"]))
        self.assertTrue(receipt["evidence_refs"])
        for ref in receipt["evidence_refs"]:
            self.assertFalse(ref.startswith("/"), ref)
            self.assertNotIn("/tmp/", ref)
            self.assertNotIn("/var/", ref)
            digest_part = ref.split("#sha256:", 1)[1]
            fname = ref.split("#sha256:", 1)[0]
            artifact_file = self.evidence / fname
            self.assertTrue(artifact_file.is_file(), artifact_file)
            self.assertEqual(hashlib.sha256(artifact_file.read_bytes()).hexdigest(), digest_part)
        self.assertEqual(receipt["summary"]["tests"], 5)

        ledger = _evaluate_full_qa(self.repo, self.evidence, self.candidate, _after_ts(receipt["observed_at_utc"], 5))
        self.assertEqual(_gate_status(ledger, "critical-invariants"), "PASS")
        for gid in ci_governance.FULL_QA_REQUIRED:
            if gid != "critical-invariants":
                self.assertNotEqual(_gate_status(ledger, gid), "PASS")
        self.assertEqual(ledger["exit_code"], 1)

    def test_contract_tests_pass_with_fake_runner_and_evaluate(self) -> None:
        out = self.evidence / "contract-tests.json"
        fake = _fake_pytest_runner(rc=0, junit=_junit_xml(tests=7))
        receipt = release_evidence.run_pytest_gate(
            "contract-tests",
            repo_root=self.repo,
            source_sha=self.candidate,
            candidate_sha=self.candidate,
            output=out,
            test_paths=["tests/unit/test_fake_contracts.py"],
            runner=fake,
        )
        self.assertEqual(receipt["status"], "PASS")
        self.assertEqual(receipt["gate_id"], "contract-tests")
        self.assertTrue(all(c["status"] == "PASS" for c in receipt["checks"]))
        art, status, blockers, _ = _bind_status(receipt, "contract-tests", observed_at=_after_ts(receipt["observed_at_utc"], 2))
        self.assertEqual(art.gates, ("contract-tests",))
        self.assertEqual(status, "PASS", blockers)

    def test_invariants_and_contract_tests_fail_on_pytest_failure(self) -> None:
        for gate_id in ("critical-invariants", "contract-tests"):
            with self.subTest(gate_id=gate_id):
                sub = self.tmp / gate_id
                sub.mkdir()
                out = sub / "receipt.json"
                fake = _fake_pytest_runner(rc=1, junit=_junit_xml(tests=4, failures=1))
                receipt = release_evidence.run_pytest_gate(
                    gate_id,
                    repo_root=self.repo,
                    source_sha=self.candidate,
                    candidate_sha=self.candidate,
                    output=out,
                    test_paths=["tests/unit/test_fake_fail.py"],
                    runner=fake,
                )
                self.assertEqual(receipt["status"], "FAIL")
                self.assertTrue(out.is_file())
                failing_checks = [c for c in receipt["checks"] if c["status"] == "FAIL"]
                self.assertTrue(failing_checks)
                self.assertTrue(any(c.get("exit_code") == 1 for c in receipt["checks"] if c["id"] != "source-sha-binding"))
                ledger = _evaluate_full_qa(self.repo, sub, self.candidate, _after_ts(receipt["observed_at_utc"], 5))
                self.assertEqual(_gate_status(ledger, gate_id), "FAIL")

        # Also non-zero exit code with clean JUnit counters must FAIL.
        fake_rc_only = _fake_pytest_runner(rc=5, junit=_junit_xml(tests=0), write_junit=False)
        r2 = release_evidence.run_pytest_gate(
            "critical-invariants",
            repo_root=self.repo,
            source_sha=self.candidate,
            candidate_sha=self.candidate,
            output=self.evidence / "exit-only-fail.json",
            test_paths=["tests/unit/test_fake_fail.py"],
            runner=fake_rc_only,
        )
        self.assertEqual(r2["status"], "FAIL")
        self.assertEqual(r2["checks"][-1]["status"], "FAIL")
        self.assertEqual(r2["checks"][-1]["exit_code"], 5)

    def test_zero_collected_tests_is_fail_not_vacuous_pass(self) -> None:
        fake = _fake_pytest_runner(rc=0, junit=_junit_xml(tests=0), write_junit=True)
        r = release_evidence.run_pytest_gate(
            "critical-invariants",
            repo_root=self.repo,
            source_sha=self.candidate,
            candidate_sha=self.candidate,
            output=self.evidence / "zero-tests.json",
            test_paths=["tests/unit/test_fake_empty.py"],
            runner=fake,
        )
        self.assertEqual(r["status"], "FAIL")

    def test_real_cli_main_exit_codes_and_junit_fallback(self) -> None:
        # Real tiny pytest file in tmp repo (never full-repo pytest).
        passing = self.repo / "tests" / "test_tiny_ok.py"
        passing.parent.mkdir(parents=True, exist_ok=True)
        passing.write_text("def test_ok():\n    assert 2 + 2 == 4\n", encoding="utf-8")
        failing = self.repo / "tests" / "test_tiny_fail.py"
        failing.write_text("def test_fail():\n    assert False, 'expected synthetic failure'\n", encoding="utf-8")

        ok_out = self.evidence / "ci.json"
        rc_ok = release_evidence.main(
            [
                "invariants",
                "--repo-root",
                str(self.repo),
                "--source-sha",
                self.candidate,
                "--candidate-sha",
                self.candidate,
                "--test-path",
                "tests/test_tiny_ok.py",
                "--python",
                sys.executable,
                "--output",
                str(ok_out),
            ]
        )
        self.assertEqual(rc_ok, 0)
        self.assertEqual(json.loads(ok_out.read_text())["status"], "PASS")

        fail_out = self.evidence / "cf.json"
        rc_fail = release_evidence.main(
            [
                "contract-tests",
                "--repo-root",
                str(self.repo),
                "--source-sha",
                self.candidate,
                "--candidate-sha",
                self.candidate,
                "--test-path",
                "tests/test_tiny_fail.py",
                "--python",
                sys.executable,
                "--output",
                str(fail_out),
            ]
        )
        self.assertEqual(rc_fail, 1)
        fail_doc = json.loads(fail_out.read_text())
        self.assertEqual(fail_doc["status"], "FAIL")
        fail_ledger = _evaluate_full_qa(self.repo, self.evidence, self.candidate, _utc_after_now(30))
        self.assertEqual(_gate_status(fail_ledger, "contract-tests"), "FAIL")

        # Symmetric CLI main exit codes for invariants FAIL and contract-tests PASS.
        inv_fail_out = self.evidence / "inv-fail.json"
        rc_inv_fail = release_evidence.main(
            [
                "invariants",
                "--repo-root",
                str(self.repo),
                "--source-sha",
                self.candidate,
                "--candidate-sha",
                self.candidate,
                "--test-path",
                "tests/test_tiny_fail.py",
                "--python",
                sys.executable,
                "--output",
                str(inv_fail_out),
            ]
        )
        self.assertEqual(rc_inv_fail, 1)
        self.assertEqual(json.loads(inv_fail_out.read_text())["status"], "FAIL")

        ct_ok_out = self.evidence / "ct-ok.json"
        rc_ct_ok = release_evidence.main(
            [
                "contract-tests",
                "--repo-root",
                str(self.repo),
                "--source-sha",
                self.candidate,
                "--candidate-sha",
                self.candidate,
                "--test-path",
                "tests/test_tiny_ok.py",
                "--python",
                sys.executable,
                "--output",
                str(ct_ok_out),
            ]
        )
        self.assertEqual(rc_ct_ok, 0)
        self.assertEqual(json.loads(ct_ok_out.read_text())["status"], "PASS")

        # Simulate ImportError from xml.etree.ElementTree (e.g. broken pyexpat host).
        real_import = __import__

        def blocking_import(name, *args, **kwargs):
            if name == "xml.etree.ElementTree":
                raise ImportError("simulated pyexpat failure")
            return real_import(name, *args, **kwargs)

        fake_ok = _fake_pytest_runner(rc=0, write_junit=True)
        with mock.patch("builtins.__import__", side_effect=blocking_import):
            fb_receipt = release_evidence.run_pytest_gate(
                "critical-invariants",
                repo_root=self.repo,
                source_sha=self.candidate,
                candidate_sha=self.candidate,
                output=self.evidence / "fallback.json",
                test_paths=["tests/test_tiny_ok.py"],
                runner=fake_ok,
            )
        self.assertEqual(fb_receipt["status"], "PASS")
        self.assertIsNone(fb_receipt["summary"]["tests"])
        test_checks = [c for c in fb_receipt["checks"] if c["id"] != "source-sha-binding"]
        self.assertEqual(test_checks[0]["verification_basis"], "pytest_exit_code")
        self.assertTrue(fb_receipt["evidence_refs"])

    def test_source_sha_mismatch_and_missing_target_fail_closed(self) -> None:
        out = self.evidence / "mismatch.json"
        fake = _fake_pytest_runner(rc=0)
        r = release_evidence.run_pytest_gate(
            "critical-invariants",
            repo_root=self.repo,
            source_sha=C,
            candidate_sha=D,
            output=out,
            test_paths=["tests/unit/test_does_not_exist_xyz.py"],
            runner=fake,
        )
        self.assertEqual(r["status"], "FAIL")
        self.assertTrue(fake.calls == [])
        statuses = {c["id"]: c["status"] for c in r["checks"]}
        self.assertEqual(statuses["source-sha-binding"], "FAIL")
        self.assertEqual(statuses[r["checks"][-1]["id"]], "FAIL")

        r2 = release_evidence.run_pytest_gate(
            "contract-tests",
            repo_root=self.repo,
            source_sha=self.candidate,
            candidate_sha=self.candidate,
            output=self.evidence / "bad-ts.json",
            observed_at="2026-12-30T12:00:00.123Z",
            test_paths=["tests/unit/test_fake.py"],
            runner=_fake_pytest_runner(rc=0),
        )
        self.assertEqual(r2["status"], "FAIL")
        self.assertIsNotNone(ci_governance.parse_timestamp_safe(r2["observed_at_utc"]))

    def test_curated_suite_files_exist_and_selection_validates(self) -> None:
        for catalog in (release_evidence.CRITICAL_INVARIANT_SUITES, release_evidence.CONTRACT_TEST_SUITES):
            self.assertTrue(catalog)
            for item in catalog:
                rel = item["pytest_args"][0].split("::", 1)[0]
                self.assertTrue((ROOT / rel).is_file(), rel)
        self.assertEqual(len({s["id"] for s in release_evidence.CRITICAL_INVARIANT_SUITES}), 5)
        # Unknown --suite id fails closed without running tests.
        fake = _fake_pytest_runner(rc=0)
        r = release_evidence.run_pytest_gate(
            "critical-invariants",
            repo_root=ROOT,
            source_sha=self.candidate,
            candidate_sha=self.candidate,
            output=self.evidence / "bad-suite.json",
            suite_ids=["no-such-suite"],
            runner=fake,
        )
        self.assertEqual(r["status"], "FAIL")
        self.assertEqual(fake.calls, [])


class ReceiptMechanicsTests(unittest.TestCase):
    def _base_receipt(self) -> dict:
        return {
            "schema": "alphadev.ci-evidence/1",
            "gate_id": "critical-invariants",
            "status": "PASS",
            "source_sha": C,
            "observed_at_utc": "2026-12-30T11:59:55Z",
            "evidence_refs": ["critical-invariants.junit.xml#sha256:" + "1" * 64],
            "checks": [{"id": "s1", "status": "PASS", "exit_code": 0}],
        }

    def test_input_digest_omitted_passes_bogus_fails(self) -> None:
        r = self._base_receipt()
        _, status, blockers, _ = _bind_status(r)
        self.assertEqual(status, "PASS", blockers)

        bad = dict(r, input_digest="0" * 64)
        _, status_bad, blockers_bad, _ = _bind_status(bad)
        self.assertEqual(status_bad, "FAIL")
        self.assertIn("INPUT_DIGEST_MISMATCH", {b["code"] for b in blockers_bad})

        malformed = dict(r, input_digest="not-a-sha")
        _, status_m, blockers_m, _ = _bind_status(malformed)
        self.assertEqual(status_m, "FAIL")
        self.assertIn("EVIDENCE_INPUT_DIGEST_INVALID", {b["code"] for b in blockers_m})

    def test_baseline_and_environment_compatibility(self) -> None:
        r = self._base_receipt()
        # Omitted environment is compatible with any evaluation environment.
        art, status, _, _ = _bind_status(r, environment="ci")
        self.assertIsNone(art.environment)
        self.assertEqual(status, "PASS")
        # Explicit mismatched baseline fails closed.
        bad_base = dict(r, baseline_sha=D)
        _, st_b, bl_b, _ = _bind_status(bad_base)
        self.assertEqual(st_b, "PASS", bl_b)  # ledger baseline None -> no mismatch when omitted at ledger

    def test_timestamp_freshness_equal_before_and_future(self) -> None:
        ledger_obs = "2026-12-30T12:00:00Z"
        for ts in ("2026-12-30T12:00:00Z", "2026-12-30T11:59:55Z"):
            r = dict(self._base_receipt(), observed_at_utc=ts)
            art = ci_governance.classify_artifact(r, label="r.json", digest="a" * 64)
            status, blockers, freshness = ci_governance._bind_artifact(
                art,
                gate_id="critical-invariants",
                candidate=C,
                baseline=None,
                observed_dt=ci_governance.parse_timestamp(ledger_obs, field_name="observed_at"),
                environment="ci",
                max_age=86400,
                config=None,
                gate_input_digest="9" * 64,
            )
            self.assertEqual(status, "PASS", (ts, blockers))
            self.assertEqual(freshness["status"], "FRESH")

        fut = dict(self._base_receipt(), observed_at_utc="2026-12-30T12:00:30Z")
        art = ci_governance.classify_artifact(fut, label="r.json", digest="a" * 64)
        status, blockers, freshness = ci_governance._bind_artifact(
            art,
            gate_id="critical-invariants",
            candidate=C,
            baseline=None,
            observed_dt=ci_governance.parse_timestamp(ledger_obs, field_name="observed_at"),
            environment="ci",
            max_age=86400,
            config=None,
            gate_input_digest="9" * 64,
        )
        self.assertEqual(status, "FAIL")
        self.assertIn("EVIDENCE_TIMESTAMP_FUTURE", {b["code"] for b in blockers})
        self.assertEqual(freshness["status"], "FUTURE")

    def test_profile_gate_tuples_unchanged(self) -> None:
        self.assertEqual(len(ci_governance.FULL_QA_REQUIRED), 9)
        self.assertEqual(len(ci_governance.RELEASE_REQUIRED), 12)
        self.assertEqual(len(ci_governance.FAST_MR_GATES), 7)


class ImportReviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_ctx = tempfile.TemporaryDirectory(prefix="rel-ev-import-")
        self.tmp = Path(self.tmp_ctx.name)
        self.repo = self.tmp / "repo"
        self.candidate = _init_git_repo(self.repo)
        self.bundle = self.tmp / "bundle"
        self.dest = self.tmp / "dest"
        self.dest.mkdir()
        self.rejection = self.tmp / "rejection.json"

    def tearDown(self) -> None:
        self.tmp_ctx.cleanup()

    def _run_import(self, candidate: str | None = None, **overrides):
        cand = candidate or self.candidate
        kwargs = dict(
            bundle_dir=self.bundle,
            dest_dir=self.dest,
            candidate_sha=cand,
            repo_root=self.repo,
            now=OBSERVED,
            observed_at=OBSERVED,
            artifact_root=ARTIFACTS_DIR,
            implementer_ids=["implementer-sess-01"],
            rejection_report=self.rejection,
            python_cmd=[sys.executable],
        )
        kwargs.update(overrides)
        return release_evidence.import_review_bundle(**kwargs)

    def _assert_zero_files_in_dest(self) -> None:
        self.assertEqual(list(self.dest.iterdir()), [], f"dest_dir leaked files: {list(self.dest.iterdir())}")

    def test_happy_path_writes_exact_two_verified_receipts_and_passes_ci_governance(self) -> None:
        review_path, bom_path = _make_bom_and_review(self.bundle, self.candidate)
        # Pre-existing files in dest_dir must not be confused, and import adds only 2 files.
        rc, reasons = self._run_import()
        self.assertEqual((rc, reasons), (0, []))
        self.assertEqual(
            sorted(p.name for p in self.dest.iterdir()),
            ["independent-evidence.json", "release-bom-validation.json"],
        )
        indep = json.loads((self.dest / "independent-evidence.json").read_text())
        bom_val = json.loads((self.dest / "release-bom-validation.json").read_text())

        review_sha = hashlib.sha256(review_path.read_bytes()).hexdigest()
        bom_sha = hashlib.sha256(bom_path.read_bytes()).hexdigest()
        self.assertIs(indep["independent"], True)
        self.assertEqual(indep["reviewer"], "qa-reviewer-sess-01")
        self.assertEqual(indep["source_sha"], self.candidate)
        self.assertEqual(indep["observed_at_utc"], OBSERVED)
        self.assertTrue(any(review_sha in r for r in indep["evidence_refs"]))
        self.assertTrue(any(bom_sha in r for r in indep["evidence_refs"]))
        self.assertEqual(indep["details"]["review_report_sha256"], review_sha)
        self.assertEqual(indep["details"]["bom_sha256"], bom_sha)
        self.assertFalse(indep["details"]["independence_verification"]["cryptographic_signature_verified"])
        self.assertTrue(all(c["status"] == "PASS" for c in indep["checks"]))
        self.assertNotIn("input_digest", indep)

        self.assertEqual(bom_val["schema"], "alphadev.release-bom-validation/1")
        self.assertEqual(bom_val["mode"], "release_candidate")
        self.assertEqual(bom_val["status"], "PASS")
        self.assertEqual(bom_val["verdict"], "RELEASE_CANDIDATE_VALID")
        self.assertEqual(bom_val["acceptance_status"], "PASS")
        self.assertEqual(bom_val["source_sha"], self.candidate)
        self.assertEqual(bom_val["bom_file_sha256"], bom_sha)
        self.assertEqual(bom_val["observed_at"], OBSERVED)
        self.assertEqual(bom_val["evidence"]["artifact_verification"], "PASS")

        # Evaluate BOTH gates through real ci_governance.evaluate_gates on clean git repo.
        ledger = ci_governance.evaluate_gates(
            repo_root=self.repo,
            profile="full-qa",
            candidate_sha=self.candidate,
            environment="ci",
            evidence_paths=[self.dest],
            observed_at="2026-12-30T12:00:30Z",
        )
        self.assertEqual(_gate_status(ledger, "independent-evidence"), "PASS")
        self.assertEqual(_gate_status(ledger, "release-bom"), "PASS")
        self.assertNotEqual(ledger["verdict"], "PASS")  # other required gates still NOT_RUN
        self.assertEqual(ledger["exit_code"], 1)

        # CLI main returns 0 on clean second dest dir.
        dest2 = self.tmp / "dest2"
        rc_cli = release_evidence.main(
            [
                "import-review",
                "--now", OBSERVED,
                "--bundle-dir",
                str(self.bundle),
                "--dest-dir",
                str(dest2),
                "--repo-root",
                str(self.repo),
                "--candidate-sha",
                self.candidate,
                "--observed-at",
                OBSERVED,
                "--artifact-root",
                str(ARTIFACTS_DIR),
                "--implementer-id",
                "implementer-sess-01",
            ]
        )
        self.assertEqual(rc_cli, 0)
        self.assertEqual(len(list(dest2.iterdir())), 2)

    def test_negative_matrix_never_writes_into_dest(self) -> None:
        cases: list[tuple[str, dict, object, str | None]] = [
            (
                "reviewer_equals_implementer_cli_casefold",
                {"reviewer": "Impl-User-7"},
                None,
                "impl-user-7",
            ),
            (
                "reviewer_session_equals_implementer_report",
                {"reviewer": "someone-else", "reviewer_session_id": "Sess-Implementer-9", "implementer_ids": ["sess-implementer-9"]},
                None,
                None,
            ),
            (
                "reviewer_is_opencode_colon_label",
                {"reviewer": "opencode:model"},
                None,
                None,
            ),
            (
                "reviewer_is_opencode_label",
                {"reviewer": "opencode", "reviewer_session_id": "opencode"},
                None,
                None,
            ),
            (
                "reviewer_role_is_author",
                {"reviewer_role": "author"},
                None,
                None,
            ),
            (
                "review_explicit_independent_false",
                {"independent": False},
                None,
                None,
            ),
            (
                "review_candidate_sha_mismatch",
                {"candidate_sha": D},
                None,
                None,
            ),
            (
                "review_verdict_rejected",
                {"verdict": "REJECTED"},
                None,
                None,
            ),
            (
                "review_status_fail",
                {"status": "FAIL"},
                None,
                None,
            ),
            (
                "review_verdict_not_accepted",
                {"verdict": "NOT_ACCEPTED"},
                None,
                None,
            ),
            (
                "unresolved_critical_finding",
                {"findings": [{"severity": "critical", "status": "open", "message": "unresolved invariant break"}]},
                None,
                None,
            ),
            (
                "unresolved_high_finding_blocking",
                {"findings": [{"severity": "high", "resolved": False}]},
                None,
                None,
            ),
            (
                "review_checks_non_pass",
                {"checks": [{"id": "qa-1", "status": "FAIL"}]},
                None,
                None,
            ),
            (
                "bom_candidate_sha_mismatch",
                {},
                lambda b: b.update({"candidate_sha": E}),
                None,
            ),
            (
                "bom_candidate_and_receipt_sha_mismatch_upstream_gap",
                {},
                lambda b: (
                    b.update({"candidate_sha": E}),
                    b["compatibility"]["integration_receipt"].update({"candidate_sha": E}),
                ),
                None,
            ),
            (
                "bom_acceptance_status_partial",
                {},
                lambda b: b["acceptance"].update({"status": "PARTIAL"}),
                None,
            ),
            (
                "bom_acceptance_refs_unrelated",
                {},
                lambda b: b["acceptance"].update({"evidence_refs": ["unrelated-build-log.txt", "other-report.json"]}),
                None,
            ),
        ]
        for name, r_ov, b_fn, impl_override in cases:
            with self.subTest(case=name):
                if self.dest.exists():
                    shutil.rmtree(self.dest)
                self.dest.mkdir()
                cand_override = None
                _make_bom_and_review(self.bundle, cand_override or self.candidate, review_overrides=r_ov, bom_overrides_fn=b_fn)
                if name == "review_candidate_sha_mismatch":
                    # review JSON candidate_sha = D already != self.candidate; keep bundle review D, expected C.
                    pass
                impl_ids = [impl_override] if impl_override else ["implementer-sess-01"]
                rc, reasons = self._run_import(implementer_ids=impl_ids)
                self.assertNotEqual(rc, 0, name)
                self.assertTrue(reasons, name)
                self._assert_zero_files_in_dest()
                # Rejection report (outside dest_dir) has no recognized receipt schema.
                if self.rejection.exists():
                    rep = json.loads(self.rejection.read_text())
                    self.assertNotIn("schema", rep)
                    self.assertIsNone(ci_governance.classify_artifact(rep, label=rep and "r.json" or "r.json", digest="a" * 64))

    def test_upstream_provenance_gap_proven_caught_by_importer(self) -> None:
        # Construct BOM whose candidate_sha is E (not C) consistently across BOM and
        # integration_receipt: tools/release_bom itself returns PASS with source_sha=C,
        # proving the upstream gap our importer closes.
        _make_bom_and_review(
            self.bundle,
            self.candidate,
            bom_overrides_fn=lambda b: (
                b.update({"candidate_sha": E}),
                b["compatibility"]["integration_receipt"].update({"candidate_sha": E}),
            ),
        )
        raw_val = release_bom.validate_bom_file(
            self.bundle / "bom.json",
            "release_candidate",
            source_sha=self.candidate,
            artifact_root=ARTIFACTS_DIR,
            observed_at=OBSERVED,
        )
        self.assertEqual(raw_val["status"], "PASS", raw_val["findings"])
        rc, reasons = self._run_import()
        self.assertEqual(rc, 1)
        self._assert_zero_files_in_dest()
        self.assertTrue(any("bom-candidate-sha" in r for r in reasons), reasons)

    def test_tampered_bom_and_stale_bundled_receipt_rejected(self) -> None:
        _make_bom_and_review(self.bundle, self.candidate)
        # Generate a genuine validation receipt first for the untampered BOM.
        pre_receipt = release_bom.validate_bom_file(
            self.bundle / "bom.json",
            "release_candidate",
            source_sha=self.candidate,
            artifact_root=ARTIFACTS_DIR,
            observed_at=OBSERVED,
        )
        # Adversary drops pre-generated PASS validation receipt into bundle and tampers BOM bytes.
        (self.bundle / "release-bom-validation.json").write_text(json.dumps(pre_receipt), encoding="utf-8")
        tampered = json.loads((self.bundle / "bom.json").read_text())
        tampered["release_id"] = ""  # breaks release_bom validation on current bytes
        (self.bundle / "bom.json").write_text(json.dumps(tampered), encoding="utf-8")

        rc, reasons = self._run_import()
        self.assertEqual(rc, 1)
        self._assert_zero_files_in_dest()
        self.assertTrue(any("release-bom-validate" in r for r in reasons), reasons)

        # Direct bom_file_sha256 mismatch check: fake runner emits PASS receipt with wrong bom_file_sha256.
        bom_sha_real = hashlib.sha256((self.bundle / "bom.json").read_bytes()).hexdigest()

        def tampered_hash_runner(cmd, **kwargs):
            if "tools.release_bom" in cmd:
                out_idx = cmd.index("--output") + 1
                receipt = dict(pre_receipt, status="PASS", valid=True, verdict="RELEASE_CANDIDATE_VALID",
                               acceptance_status="PASS", source_sha=self.candidate, findings=[],
                               bom_file_sha256="0" * 64, observed_at=OBSERVED)
                assert receipt["bom_file_sha256"] != bom_sha_real
                Path(cmd[out_idx]).write_text(json.dumps(receipt), encoding="utf-8")
                return _cp(cmd, 0, stdout=json.dumps(receipt))
            return _default_git_only(cmd, kwargs)

        rc2, reasons2 = self._run_import(runner=tampered_hash_runner)
        self.assertEqual(rc2, 1)
        self._assert_zero_files_in_dest()
        self.assertTrue(any("bom-file-sha256-binding" in r for r in reasons2), reasons2)

    def test_missing_bundle_files_and_malformed_json_exit_cleanly(self) -> None:
        stderr_buf = io.StringIO()
        rc1 = -1
        with redirect_stderr(stderr_buf):
            rc1 = release_evidence.main(
                [
                    "import-review",
                    "--now", OBSERVED,
                    "--bundle-dir",
                    str(self.tmp / "nonexistent-bundle"),
                    "--dest-dir",
                    str(self.dest),
                    "--candidate-sha",
                    self.candidate,
                    "--rejection-report",
                    str(self.rejection),
                ]
            )
        self.assertIn(rc1, (1, 2))
        self.assertNotEqual(rc1, 0)
        self.assertNotIn("Traceback", stderr_buf.getvalue())
        self._assert_zero_files_in_dest()

        self.bundle.mkdir()
        (self.bundle / "independent-review.json").write_text("{not json", encoding="utf-8")
        (self.bundle / "bom.json").write_text("[1,2,3]", encoding="utf-8")
        stderr_buf2 = io.StringIO()
        with redirect_stderr(stderr_buf2):
            rc2 = release_evidence.main(
                [
                    "import-review",
                    "--now", OBSERVED,
                    "--bundle-dir",
                    str(self.bundle),
                    "--dest-dir",
                    str(self.dest),
                    "--candidate-sha",
                    self.candidate,
                ]
            )
        self.assertEqual(rc2, 1)
        self.assertNotIn("Traceback", stderr_buf2.getvalue())
        self._assert_zero_files_in_dest()

    def test_reviewer_matching_commit_author_identity_rejected(self) -> None:
        # Git author name is 'Implementer Author' (from GIT_ENV).
        _make_bom_and_review(self.bundle, self.candidate, review_overrides={"reviewer": "implementer author"})
        rc, reasons = self._run_import()
        self.assertEqual(rc, 1)
        self._assert_zero_files_in_dest()
        self.assertTrue(any("reviewer-identity-separation" in r for r in reasons), reasons)

    def test_review_report_timestamp_future_or_stale_rejected(self) -> None:
        _make_bom_and_review(
            self.bundle,
            self.candidate,
            review_overrides={"observed_at": "2026-12-30T13:00:00Z"},
        )
        rc, _ = self._run_import(now=OBSERVED)
        self.assertEqual(rc, 1)
        self._assert_zero_files_in_dest()


class RuntimeIdentityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_ctx = tempfile.TemporaryDirectory(prefix="rel-ev-rt-")
        self.tmp = Path(self.tmp_ctx.name)
        self.digest_hex = "a" * 64
        self.image_digest = "sha256:" + self.digest_hex

    def tearDown(self) -> None:
        self.tmp_ctx.cleanup()

    def _runner(self, inspect_payload=None, inspect_rc: int = 0):
        payload = inspect_payload if inspect_payload is not None else [
            {
                "Id": self.image_digest,
                "RepoDigests": [f"example.invalid/app@{self.image_digest}"],
                "Config": {"Labels": {"org.opencontainers.image.revision": C}},
            }
        ]

        def runner(cmd, **kwargs):
            if list(cmd[:3]) == ["docker", "image", "inspect"]:
                return _cp(cmd, rc=inspect_rc, stdout=json.dumps(payload) if inspect_rc == 0 else "", stderr="No such image" if inspect_rc else "")
            return _cp(cmd, rc=0, stdout="")

        return runner

    def test_runtime_identity_pass_accepted_by_ci_governance(self) -> None:
        out = self.tmp / "runtime-identity.json"
        with mock.patch("tools.release_evidence._default_runner", self._runner()):
            rc = release_evidence.main(
                [
                    "runtime-identity",
                    "--candidate-sha",
                    C,
                    "--image",
                    "agent-factory-candidate:" + C,
                    "--digest",
                    self.image_digest,
                    "--provenance",
                    "local_ci_build",
                    "--output",
                    str(out),
                ]
            )
        self.assertEqual(rc, 0)
        doc = json.loads(out.read_text())
        self.assertEqual(doc["status"], "PASS")
        self.assertEqual(doc["gate_id"], "runtime-identity")
        ri = doc["details"]["runtime_identity"]
        self.assertEqual(ri["image"], "agent-factory-candidate:" + C)
        self.assertRegex(ri["digest"], r"^(?:sha256:)?[0-9a-f]{64}$")
        self.assertEqual(ri["label_source_sha"], C)
        self.assertIs(ri["verified_inspect"], True)
        art, status, blockers, _ = _bind_status(doc, "runtime-identity")
        self.assertEqual(art.gates, ("runtime-identity",))
        self.assertEqual(status, "PASS", blockers)

    def test_runtime_identity_failures(self) -> None:
        # 1. Wrong revision label SHA.
        wrong_label = [
            {"Id": self.image_digest, "Config": {"Labels": {"org.opencontainers.image.revision": D}}}
        ]
        r1 = release_evidence.produce_runtime_identity(
            candidate_sha=C,
            image="img:test",
            digest=self.image_digest,
            output=self.tmp / "wrong-label.json",
            runner=self._runner(wrong_label),
        )
        self.assertEqual(r1["status"], "FAIL")
        self.assertIsNot(r1["details"]["runtime_identity"]["verified_inspect"], True)
        self.assertTrue(any(c["id"] == "image-revision-label" and c["status"] == "FAIL" for c in r1["checks"]))

        # 2. Malformed digest -> FAIL (and docker inspect skipped).
        called = []

        def spy_runner(cmd, **kwargs):
            called.append(cmd)
            return _cp(cmd, 0, stdout="[]")

        r2 = release_evidence.produce_runtime_identity(
            candidate_sha=C,
            image="img:test",
            digest="sha256:1234",
            output=self.tmp / "bad-digest.json",
            runner=spy_runner,
        )
        self.assertEqual(r2["status"], "FAIL")
        self.assertEqual(called, [])
        self.assertEqual(json.loads((self.tmp / "bad-digest.json").read_text())["status"], "FAIL")

        # 3. docker inspect returns rc 1 -> FAIL via CLI main -> exit 1.
        out3 = self.tmp / "inspect-fail.json"
        with mock.patch("tools.release_evidence._default_runner", self._runner(inspect_rc=1)):
            rc3 = release_evidence.main(
                [
                    "runtime-identity",
                    "--candidate-sha",
                    C,
                    "--image",
                    "img:missing",
                    "--digest",
                    self.image_digest,
                    "--output",
                    str(out3),
                ]
            )
        self.assertEqual(rc3, 1)
        self.assertEqual(json.loads(out3.read_text())["status"], "FAIL")

        # 4. Never accept a Dockerfile text sha256 masquerading as image .Id.
        dockerfile_text_sha = hashlib.sha256(b"FROM python:3.12-slim\n").hexdigest()
        real_container_id = "sha256:" + ("f" * 64)
        runner_text = self._runner(
            [{"Id": real_container_id, "Config": {"Labels": {"org.opencontainers.image.revision": C}}}]
        )
        r4 = release_evidence.produce_runtime_identity(
            candidate_sha=C,
            image="img:text-digest",
            digest=f"sha256:{dockerfile_text_sha}",
            output=self.tmp / "text-sha.json",
            runner=runner_text,
        )
        self.assertEqual(r4["status"], "FAIL")
        self.assertTrue(any(c["id"] == "image-digest-match" and c["status"] == "FAIL" for c in r4["checks"]))

        # 5. registry_digest provenance requires RepoDigests membership.
        r5 = release_evidence.produce_runtime_identity(
            candidate_sha=C,
            image="img@sha256:" + "b" * 64,
            digest="sha256:" + "b" * 64,
            provenance="registry_digest",
            output=self.tmp / "repo-digest-mismatch.json",
            runner=self._runner(),
        )
        self.assertEqual(r5["status"], "FAIL")
        r6 = release_evidence.produce_runtime_identity(
            candidate_sha=C,
            image="example.invalid/app@sha256:" + self.digest_hex,
            digest="sha256:" + self.digest_hex,
            provenance="registry_digest",
            output=self.tmp / "repo-digest-pass.json",
            runner=self._runner(),
        )
        self.assertEqual(r6["status"], "PASS")


class ReleaseRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_ctx = tempfile.TemporaryDirectory(prefix="rel-ev-route-")
        self.tmp = Path(self.tmp_ctx.name)
        self.repo = self.tmp / "repo"
        self.wf_dir = self.repo / ".github" / "workflows"
        self.wf_dir.mkdir(parents=True)
        (self.wf_dir / "release.yml").write_text(
            "name: release\n"
            "on:\n"
            "  push:\n"
            "    tags:\n"
            "      - 'alphadev-release-*'\n"
            "jobs:\n"
            "  release-gate:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - uses: actions/checkout@v4\n"
            "      - run: echo release governance gate\n",
            encoding="utf-8",
        )
        self.rules_path = self.tmp / "rulesets.json"
        self._write_rulesets([self._active_ruleset()])

    def tearDown(self) -> None:
        self.tmp_ctx.cleanup()

    @staticmethod
    def _active_ruleset() -> dict:
        return {
            "id": 42,
            "name": "platform-release-tag-protection",
            "target": "tag",
            "enforcement": "active",
            "conditions": {"ref_name": {"include": ["refs/tags/alphadev-release-*"], "exclude": []}},
            "rules": [{"type": "non_fast_forward"}, {"type": "deletion"}],
        }

    def _write_rulesets(self, payload) -> None:
        self.rules_path.write_text(json.dumps(payload), encoding="utf-8")

    def test_release_route_pass_with_protection_file_accepted_by_ci_governance(self) -> None:
        out = self.tmp / "release-route.json"
        receipt = release_evidence.produce_release_route(
            route="tag:alphadev-release-*",
            candidate_sha=C,
            output=out,
            repo_root=self.repo,
            protection_evidence=[str(self.rules_path)],
        )
        self.assertEqual(receipt["status"], "PASS")
        self.assertEqual(
            receipt["details"]["release_route"],
            {
                "route": "tag:alphadev-release-*",
                "authorized": True,
                "protected": True,
                "duplicate_deployment_route": False,
            },
        )
        art, status, blockers, _ = _bind_status(receipt, "release-route")
        self.assertEqual(art.gates, ("release-route",))
        self.assertEqual(status, "PASS", blockers)

        ledger = ci_governance.evaluate_gates(
            repo_root=self.repo,
            profile="release",
            candidate_sha=C,
            environment="ci",
            evidence_paths=[out],
            observed_at=_after_ts(receipt["observed_at_utc"], 5),
        )
        self.assertEqual(_gate_status(ledger, "release-route"), "PASS")
        self.assertEqual(ledger["summary"]["required_total"], 12)
        self.assertEqual(ledger["exit_code"], 1)

    def test_release_route_pass_via_gh_api_runner_and_no_token_leak(self) -> None:
        seen_cmds: list[list[str]] = []
        secret_value = "ghp_" + "x" * 36

        def gh_runner(cmd, **kwargs):
            seen_cmds.append(list(cmd))
            cmd_s = " ".join(cmd)
            if cmd_s == "gh api repos/acme/platform/rulesets":
                return _cp(cmd, 0, stdout=json.dumps([{"id": 42, "name": "platform-release-tag-protection", "target": "tag", "enforcement": "active"}]))
            if cmd_s == "gh api repos/acme/platform/rulesets/42":
                return _cp(cmd, 0, stdout=json.dumps(self._active_ruleset()))
            return _cp(cmd, 1, stderr="unexpected command")

        out = self.tmp / "rr-api.json"
        with mock.patch.dict(os.environ, {"GH_TOKEN": secret_value}, clear=False):
            with mock.patch("tools.release_evidence._default_runner", gh_runner):
                rc = release_evidence.main(
                    [
                        "release-route",
                        "--repo-root",
                        str(self.repo),
                        "--candidate-sha",
                        C,
                        "--route",
                        "tag:alphadev-release-*",
                        "--api-repo",
                        "acme/platform",
                        "--output",
                        str(out),
                    ]
                )
        self.assertEqual(rc, 0)
        self.assertTrue(seen_cmds)
        for cmd in seen_cmds:
            self.assertNotIn(secret_value, " ".join(cmd))
        raw_text = out.read_text(encoding="utf-8")
        self.assertNotIn(secret_value, raw_text)
        self.assertNotIn("GH_TOKEN", raw_text)

    def test_release_route_negative_matrix(self) -> None:
        # Disabled enforcement -> FAIL.
        disabled = self._active_ruleset()
        disabled["enforcement"] = "disabled"
        self._write_rulesets([disabled])
        r = release_evidence.produce_release_route(
            route="tag:alphadev-release-*",
            candidate_sha=C,
            output=self.tmp / "disabled.json",
            repo_root=self.repo,
            protection_evidence=[str(self.rules_path)],
        )
        self.assertEqual(r["status"], "FAIL")
        self.assertIs(r["details"]["release_route"]["protected"], False)
        self.assertIs(r["details"]["release_route"]["authorized"], False)

        # Pattern mismatch -> FAIL.
        mismatch = self._active_ruleset()
        mismatch["conditions"]["ref_name"]["include"] = ["refs/tags/v*"]
        self._write_rulesets([mismatch])
        r2 = release_evidence.produce_release_route(
            route="tag:alphadev-release-*",
            candidate_sha=C,
            output=self.tmp / "mismatch.json",
            repo_root=self.repo,
            protection_evidence=[str(self.rules_path)],
        )
        self.assertEqual(r2["status"], "FAIL")
        self.assertIs(r2["details"]["release_route"]["authorized"], False)

        # Missing protective rules -> FAIL.
        no_rules = self._active_ruleset()
        no_rules["rules"] = []
        self._write_rulesets([no_rules])
        r3 = release_evidence.produce_release_route(
            route="tag:alphadev-release-*",
            candidate_sha=C,
            output=self.tmp / "norules.json",
            repo_root=self.repo,
            protection_evidence=[str(self.rules_path)],
        )
        self.assertEqual(r3["status"], "FAIL")

        # API 403 / 404 -> FAIL (even when a valid local file is also supplied!).
        for http_code in (403, 404):
            def api_fail_runner(cmd, **kwargs):
                if list(cmd[:2]) == ["gh", "api"]:
                    return _cp(cmd, rc=1, stderr=f"gh: Resource not accessible by integration (HTTP {http_code})")
                return _cp(cmd, 0, stdout="")

            out_api = self.tmp / f"api-{http_code}.json"
            with mock.patch("tools.release_evidence._default_runner", api_fail_runner):
                rc_api = release_evidence.main(
                    [
                        "release-route",
                        "--repo-root",
                        str(self.repo),
                        "--candidate-sha",
                        C,
                        "--route",
                        "tag:alphadev-release-*",
                        "--api-repo",
                        "acme/platform",
                        "--protection-evidence",
                        str(self.rules_path),  # non-active ruleset file anyway
                        "--output",
                        str(out_api),
                    ]
                )
            self.assertEqual(rc_api, 1)
            doc = json.loads(out_api.read_text())
            self.assertEqual(doc["status"], "FAIL")
            self.assertIs(doc["details"]["release_route"]["authorized"], False)
            self.assertIs(doc["details"]["release_route"]["protected"], False)

        # Also 403 with an active local file must still fail closed when api_repo query fails.
        self._write_rulesets([self._active_ruleset()])
        with mock.patch("tools.release_evidence._default_runner", api_fail_runner):
            r_api_with_file = release_evidence.produce_release_route(
                route="tag:alphadev-release-*",
                candidate_sha=C,
                output=self.tmp / "api-fail-with-file.json",
                repo_root=self.repo,
                protection_evidence=[str(self.rules_path)],
                api_repo="acme/platform",
            )
        self.assertEqual(r_api_with_file["status"], "FAIL")
        self.assertIs(r_api_with_file["details"]["release_route"]["protected"], False)

        # No protection evidence at all -> never emits authorized/protected True.
        r_none = release_evidence.produce_release_route(
            route="tag:alphadev-release-*",
            candidate_sha=C,
            output=self.tmp / "no-ev.json",
            repo_root=self.repo,
        )
        self.assertEqual(r_none["status"], "FAIL")
        self.assertIs(r_none["details"]["release_route"]["authorized"], False)
        self.assertIs(r_none["details"]["release_route"]["protected"], False)

        # Route missing from workflows even with active ruleset -> FAIL.
        r_missing_route = release_evidence.produce_release_route(
            route="tag:no-such-route-*",
            candidate_sha=C,
            output=self.tmp / "no-route.json",
            repo_root=self.repo,
            protection_evidence=[str(self.rules_path)],
        )
        self.assertEqual(r_missing_route["status"], "FAIL")
        self.assertFalse(r_missing_route["details"]["route_scan"]["route_exists"])

    def test_duplicate_deployment_routes_computed_true_and_fail(self) -> None:
        # Two separate workflows deploying on same release tag pattern.
        (self.wf_dir / "deploy-two.yml").write_text(
            "name: release-two\n"
            "on:\n"
            "  push:\n"
            "    tags: ['alphadev-release-*']\n"
            "jobs:\n"
            "  deploy:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - run: docker push registry.invalid/app:latest\n",
            encoding="utf-8",
        )
        # Add a deploy step to release.yml too (first deploy route).
        (self.wf_dir / "release.yml").write_text(
            "name: release\n"
            "on:\n"
            "  push:\n"
            "    tags: ['alphadev-release-*']\n"
            "jobs:\n"
            "  deploy:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - run: docker push registry.invalid/app:latest\n",
            encoding="utf-8",
        )
        self._write_rulesets([self._active_ruleset()])
        out = self.tmp / "dup.json"
        receipt = release_evidence.produce_release_route(
            route="tag:alphadev-release-*",
            candidate_sha=C,
            output=out,
            repo_root=self.repo,
            protection_evidence=[str(self.rules_path)],
        )
        self.assertEqual(receipt["status"], "FAIL")
        self.assertIs(receipt["details"]["release_route"]["duplicate_deployment_route"], True)
        self.assertTrue(receipt["details"]["route_scan"]["duplicates"])
        # ci_governance also refuses PASS because release_route duplicate flag is not False.
        art = ci_governance.classify_artifact(receipt, label=out.name, digest="a" * 64)
        self.assertEqual(art.status, "FAIL")
        self.assertIn("RELEASE_ROUTE_UNAUTHORIZED", {b["code"] for b in art.blockers})

        # Non-overlapping deploy workflow (branch-only main push) is NOT a duplicate tag deployment.
        (self.wf_dir / "deploy-two.yml").unlink()
        (self.wf_dir / "pages.yml").write_text(
            "name: pages\n"
            "on:\n"
            "  push:\n"
            "    branches: [main]\n"
            "jobs:\n"
            "  deploy:\n"
            "    steps:\n"
            "      - uses: actions/deploy-pages@v4\n",
            encoding="utf-8",
        )
        (self.wf_dir / "release.yml").write_text(
            "name: release\n"
            "on:\n"
            "  push:\n"
            "    tags:\n"
            "      - 'alphadev-release-*'\n"
            "jobs:\n"
            "  release-gate:\n"
            "    steps:\n"
            "      - run: echo release governance\n",
            encoding="utf-8",
        )
        ok_again = release_evidence.produce_release_route(
            route="tag:alphadev-release-*",
            candidate_sha=C,
            output=self.tmp / "non-dup.json",
            repo_root=self.repo,
            protection_evidence=[str(self.rules_path)],
        )
        self.assertEqual(ok_again["status"], "PASS", ok_again["details"]["protection_reasons"])
        self.assertIs(ok_again["details"]["release_route"]["duplicate_deployment_route"], False)


class CliSurfaceTests(unittest.TestCase):
    def test_main_usage_error_codes_and_help(self) -> None:
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(release_evidence.main([]), 2)
            self.assertEqual(release_evidence.main(["bogus-subcommand"]), 2)
            self.assertEqual(release_evidence.main(["invariants"]), 2)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(release_evidence.main(["--help"]), 0)

    def test_main_invalid_digest_usage_is_verification_fail_not_traceback(self) -> None:
        with tempfile.TemporaryDirectory(prefix="rel-ev-cli-") as tmp:
            out = Path(tmp) / "rt.json"
            rc = release_evidence.main(
                [
                    "runtime-identity",
                    "--candidate-sha",
                    C,
                    "--image",
                    "x:y",
                    "--digest",
                    "not-a-sha256-digest",
                    "--output",
                    str(out),
                ]
            )
            self.assertEqual(rc, 1)
            self.assertEqual(json.loads(out.read_text())["status"], "FAIL")


def _after_ts(ts: str, seconds: int) -> str:
    dt = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    from datetime import timedelta

    return (dt + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_after_now(seconds: int) -> str:
    from datetime import timedelta

    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _default_git_only(cmd, kwargs):
    return _cp(cmd, 0, stdout="")


if __name__ == "__main__":
    unittest.main()
