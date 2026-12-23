"""Tests for automated test coverage intelligence & governance (AD-06-COVERAGE).

Uses stdlib unittest (also pytest compatible). All fixtures under
tests/fixtures/coverage_governance are synthetic TEST FIXTURES, not real
project coverage.
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools import coverage_governance as cg

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "coverage_governance"
SCHEMA_PATH = REPO_ROOT / "contracts" / "coverage-receipt.schema.json"
OBSERVED = "2026-12-23T12:00:00Z"
SHA_A = "a" * 40
SHA_B = "b" * 40
SHA_1 = "1" * 40
SHA_2 = "2" * 40


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_json(path: Path, data: object) -> None:
    _write(path, json.dumps(data, indent=2, sort_keys=True))


def _git(repo: Path, *args: str) -> str:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return result.stdout.strip()


def _make_git_repo(repo: Path, files: dict[str, str], message: str = "initial commit") -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "coverage-governance-test@example.invalid")
    _git(repo, "config", "user.name", "Coverage Governance Test")
    for name, content in files.items():
        _write(repo / name, content)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _commit_all(repo: Path, files: dict[str, str], message: str) -> str:
    for name, content in files.items():
        _write(repo / name, content)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _py_file(
    executed: list[int],
    missing: list[int],
    *,
    branch_covered: int = 0,
    branch_total: int = 0,
    excluded: list[int] | None = None,
) -> dict[str, object]:
    total_lines = len(executed) + len(missing)
    executed_branches = [[index + 1, index + 2] for index in range(branch_covered)]
    missing_branches = [
        [index + 1, index + 2] for index in range(max(0, branch_total - branch_covered))
    ]
    excluded_lines = list(excluded or [])
    return {
        "executed_lines": list(executed),
        "missing_lines": list(missing),
        "excluded_lines": excluded_lines,
        "executed_branches": executed_branches,
        "missing_branches": missing_branches,
        "summary": {
            "covered_lines": len(executed),
            "num_statements": total_lines,
            "percent_covered": round(len(executed) / total_lines * 100.0, 2)
            if total_lines
            else 0.0,
            "percent_covered_display": "fixture",
            "missing_lines": len(missing),
            "excluded_lines": len(excluded_lines),
            "num_branches": branch_total,
            "num_partial_branches": 0,
            "covered_branches": branch_covered,
            "missing_branches": max(0, branch_total - branch_covered),
        },
    }


def _py_report(
    files: dict[str, dict[str, object]],
    *,
    timestamp: str = "2026-12-23T10:00:00Z",
    branch_coverage: bool = True,
    source_sha: str | None = None,
    version: str = "7.10.7",
) -> dict[str, object]:
    meta: dict[str, object] = {
        "format": 3,
        "version": version,
        "timestamp": timestamp,
        "branch_coverage": branch_coverage,
        "show_contexts": False,
    }
    if source_sha is not None:
        meta["source_sha"] = source_sha
    return {
        "_fixture_notice": "TEST FIXTURE GENERATED IN UNIT TEST - NOT real project coverage",
        "meta": meta,
        "files": files,
    }


def _receipt(
    report: Path,
    *,
    policy: Path | dict | None = None,
    source_sha: str = SHA_A,
    test_suite: str = "unit",
    observed_at: str = OBSERVED,
    project_id: str = "demo-project",
    repository_id: str = "demo-repo",
    **kwargs,
) -> dict:
    return cg.collect_coverage_receipt(
        [report],
        project_id=project_id,
        repository_id=repository_id,
        source_sha=source_sha,
        test_suite=test_suite,
        policy=policy if policy is not None else FIXTURES / "policy_critical.json",
        observed_at=observed_at,
        **kwargs,
    )


class CoverageGovernanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    # ------------------------------------------------------------------
    # Report parsing and weighted aggregation
    # ------------------------------------------------------------------

    def test_parse_coverage_py_json_weighted_and_breakouts(self) -> None:
        parsed = cg.parse_report(FIXTURES / "coverage_py_report.json")
        self.assertEqual(parsed.format, cg.FORMAT_COVERAGE_PY)
        self.assertEqual(parsed.tool_name, "coverage.py")
        self.assertEqual(parsed.tool_version, "7.10.7")
        self.assertTrue(parsed.branch_measured)
        self.assertFalse(parsed.function_measured)
        self.assertIsNone(parsed.report_source_sha)
        self.assertEqual(set(parsed.files), {"src/module_a.py", "src/module_b.py"})

        metrics = cg.aggregate_metrics(parsed)
        line = metrics["line"]
        self.assertEqual(line["status"], "VALUE")
        self.assertEqual((line["numerator"], line["denominator"]), (12, 15))
        self.assertEqual((line["covered"], line["total"]), (12, 15))
        self.assertEqual(line["percentage"], 80.0)
        branch = metrics["branch"]
        self.assertEqual((branch["numerator"], branch["denominator"]), (5, 6))
        self.assertEqual(branch["percentage"], 83.33)
        function = metrics["function"]
        self.assertEqual(function["status"], "UNKNOWN")
        self.assertIsNone(function["numerator"])
        self.assertIsNone(function["denominator"])
        self.assertIsNone(function["percentage"])

    def test_coverage_py_missing_or_partial_fields_not_zero(self) -> None:
        no_branch = cg.parse_report(FIXTURES / "coverage_py_no_branch.json")
        metrics = cg.aggregate_metrics(no_branch)
        self.assertEqual(metrics["line"]["status"], "VALUE")
        self.assertEqual((metrics["line"]["numerator"], metrics["line"]["denominator"]), (4, 5))
        self.assertEqual(metrics["branch"]["status"], "UNKNOWN")
        self.assertEqual(metrics["branch"]["numerator"], None)
        self.assertEqual(metrics["branch"]["denominator"], None)
        self.assertEqual(metrics["branch"]["percentage"], None)
        self.assertEqual(metrics["function"]["status"], "UNKNOWN")
        r = _receipt(FIXTURES / "coverage_py_no_branch.json")
        self.assertEqual(r["breakouts"]["branch"]["status"], "UNKNOWN")
        self.assertEqual(r["status"], "PARTIAL")
        self.assertEqual(cg.validate_receipt(r), [])

        partial = cg.parse_report(FIXTURES / "coverage_py_partial.json")
        partial_metrics = cg.aggregate_metrics(partial)
        self.assertEqual(partial_metrics["line"]["status"], "PARTIAL")
        self.assertEqual(
            (partial_metrics["line"]["numerator"], partial_metrics["line"]["denominator"]),
            (7, 9),
        )
        self.assertEqual(partial_metrics["line"]["percentage"], 77.78)
        self.assertTrue(any("incomplete" in item for item in partial.diagnostics))

    def test_coverage_py_format_versions_and_missing_branch_meta(self) -> None:
        data_v2 = _py_report(
            {"src/a.py": _py_file([1, 2, 3], [4], branch_covered=1, branch_total=2)},
            branch_coverage=True,
        )
        data_v2["meta"]["format"] = 2
        parsed_v2 = cg.parse_coverage_py_json(data_v2)
        self.assertEqual(parsed_v2.metadata["format_version"], 2)
        self.assertEqual(parsed_v2.diagnostics, [])
        metrics_v2 = cg.aggregate_metrics(parsed_v2)
        self.assertEqual(
            (metrics_v2["line"]["numerator"], metrics_v2["line"]["denominator"]), (3, 4)
        )
        self.assertEqual(
            (metrics_v2["branch"]["numerator"], metrics_v2["branch"]["denominator"]), (1, 2)
        )

        data_future = copy.deepcopy(data_v2)
        data_future["meta"]["format"] = 99
        parsed_future = cg.parse_coverage_py_json(data_future)
        self.assertTrue(any("not a known format version" in d for d in parsed_future.diagnostics))

        data_no_meta = {
            "files": {
                "src/b.py": {
                    "executed_lines": [1, 2],
                    "missing_lines": [3],
                    "excluded_lines": [],
                    "summary": {
                        "covered_lines": 2,
                        "num_statements": 3,
                        "covered_branches": 0,
                        "num_branches": 0,
                    },
                }
            }
        }
        parsed_no_meta = cg.parse_coverage_py_json(data_no_meta)
        metrics_no_meta = cg.aggregate_metrics(parsed_no_meta)
        self.assertEqual(metrics_no_meta["line"]["percentage"], 66.67)
        self.assertEqual(metrics_no_meta["branch"]["status"], "UNKNOWN")
        self.assertIsNone(metrics_no_meta["branch"]["percentage"])

    def test_parse_cobertura_xml_counts_dedupe_and_methods(self) -> None:
        parsed = cg.parse_report(FIXTURES / "cobertura_report.xml")
        self.assertEqual(parsed.format, cg.FORMAT_COBERTURA)
        self.assertEqual(parsed.tool_name, "cobertura")
        self.assertEqual(parsed.tool_version, "7.10.7")
        self.assertTrue(parsed.branch_measured)
        self.assertTrue(parsed.function_measured)
        self.assertEqual(set(parsed.files), {"src/mod_a.py", "src/mod_b.py"})
        mod_a = parsed.files["src/mod_a.py"]
        # Method lines duplicate the class lines; they must not be double counted.
        self.assertEqual(mod_a.executed_lines, {1, 2, 3})
        self.assertEqual(mod_a.missing_lines, {4})

        metrics = cg.aggregate_metrics(parsed)
        self.assertEqual((metrics["line"]["numerator"], metrics["line"]["denominator"]), (5, 6))
        self.assertEqual(metrics["line"]["percentage"], 83.33)
        self.assertEqual((metrics["branch"]["numerator"], metrics["branch"]["denominator"]), (3, 4))
        self.assertEqual(metrics["branch"]["percentage"], 75.0)
        self.assertEqual(
            (metrics["function"]["numerator"], metrics["function"]["denominator"]), (2, 3)
        )
        self.assertEqual(metrics["function"]["percentage"], 66.67)
        r = _receipt(FIXTURES / "cobertura_report.xml")
        self.assertEqual(r["status"], "PASS")
        self.assertEqual(cg.validate_receipt(r), [])

    def test_cobertura_without_branch_data_is_unknown_not_zero(self) -> None:
        xml = """
        <!-- TEST FIXTURE ONLY - synthetic Cobertura XML without branch data -->
        <coverage line-rate="0.6667" branch-rate="0.0" lines-covered="2" lines-valid="3" version="7.10.7" timestamp="2026-12-23T10:00:00Z">
          <packages><package name="src"><classes>
            <class name="src.a" filename="src/a.py" line-rate="0.6667" branch-rate="0.0">
              <methods/>
              <lines>
                <line number="1" hits="1" branch="false"/>
                <line number="2" hits="1" branch="false"/>
                <line number="3" hits="0" branch="false"/>
              </lines>
            </class>
          </classes></package></packages>
        </coverage>
        """
        parsed = cg.parse_cobertura_xml(xml)
        metrics = cg.aggregate_metrics(parsed)
        self.assertEqual(metrics["line"]["percentage"], 66.67)
        self.assertEqual(metrics["branch"]["status"], "UNKNOWN")
        self.assertIsNone(metrics["branch"]["numerator"])
        self.assertIsNone(metrics["branch"]["denominator"])
        self.assertEqual(metrics["function"]["status"], "UNKNOWN")

    def test_parse_lcov_multiple_records_and_dedupe(self) -> None:
        parsed = cg.parse_report(FIXTURES / "lcov.info")
        self.assertEqual(parsed.format, cg.FORMAT_LCOV)
        self.assertEqual(parsed.tool_name, "lcov")
        self.assertEqual(parsed.tool_version, "2.0.test-fixture")
        self.assertTrue(parsed.branch_measured)
        self.assertTrue(parsed.function_measured)
        self.assertEqual(set(parsed.files), {"src/lcov_a.py", "src/lcov_b.py"})
        metrics = cg.aggregate_metrics(parsed)
        self.assertEqual((metrics["line"]["numerator"], metrics["line"]["denominator"]), (6, 8))
        self.assertEqual(metrics["line"]["percentage"], 75.0)
        self.assertEqual((metrics["branch"]["numerator"], metrics["branch"]["denominator"]), (1, 3))
        self.assertEqual(metrics["branch"]["percentage"], 33.33)
        self.assertEqual(
            (metrics["function"]["numerator"], metrics["function"]["denominator"]), (2, 3)
        )
        self.assertEqual(metrics["function"]["percentage"], 66.67)

        duplicate = cg.parse_report(FIXTURES / "lcov_duplicate_records.info")
        self.assertEqual(set(duplicate.files), {"src/dup.py"})
        dup_metrics = cg.aggregate_metrics(duplicate)
        self.assertEqual((dup_metrics["line"]["numerator"], dup_metrics["line"]["denominator"]), (2, 3))
        self.assertEqual(dup_metrics["line"]["percentage"], 66.67)
        self.assertEqual(
            (dup_metrics["branch"]["numerator"], dup_metrics["branch"]["denominator"]), (2, 3)
        )
        self.assertEqual(
            (dup_metrics["function"]["numerator"], dup_metrics["function"]["denominator"]), (1, 2)
        )
        self.assertTrue(any("repeated SF record" in item for item in duplicate.diagnostics))

    def test_weighted_aggregation_is_not_naive_percentage_average(self) -> None:
        py_metrics = cg.aggregate_metrics(cg.parse_report(FIXTURES / "coverage_py_report.json"))
        # Files: 9/10 (90%) and 3/5 (60%); naive average would be 75%.
        self.assertEqual(py_metrics["line"]["percentage"], 80.0)
        self.assertNotEqual(py_metrics["line"]["percentage"], 75.0)
        self.assertEqual(py_metrics["branch"]["percentage"], 83.33)
        self.assertNotEqual(py_metrics["branch"]["percentage"], 87.5)

        cob_metrics = cg.aggregate_metrics(cg.parse_report(FIXTURES / "cobertura_report.xml"))
        # Files: 3/4 (75%) and 2/2 (100%); naive average would be 87.5%.
        self.assertEqual(cob_metrics["line"]["percentage"], 83.33)
        self.assertNotEqual(cob_metrics["line"]["percentage"], 87.5)

        lcov_metrics = cg.aggregate_metrics(cg.parse_report(FIXTURES / "lcov.info"))
        # Files: 4/5 (80%) and 2/3 (66.67%); naive average would be 73.33%.
        self.assertEqual(lcov_metrics["line"]["percentage"], 75.0)
        self.assertNotEqual(lcov_metrics["line"]["percentage"], 73.33)

    # ------------------------------------------------------------------
    # Exact SHA, freshness, dedupe, missing reports
    # ------------------------------------------------------------------

    def test_exact_sha_validation_metadata_explicit_and_temp_git_repo(self) -> None:
        repo = self.tmp / "sha-repo"
        head = _make_git_repo(repo, {"src/module_a.py": "line1\n"})
        report_data = _py_report(
            {"src/module_a.py": _py_file(list(range(1, 10)), [10], branch_covered=3, branch_total=4)},
            source_sha=head,
        )
        report_path = self.tmp / "sha-report.json"
        _write_json(report_path, report_data)
        r_meta = _receipt(report_path, source_sha=head, baseline_sha=None)
        self.assertEqual(r_meta["verification"]["status"], "VERIFIED")
        self.assertEqual(r_meta["verification"]["basis"], "report_metadata")
        self.assertEqual(r_meta["verification"]["report_source_sha"], head)
        self.assertEqual(r_meta["source_sha"], head)
        self.assertEqual(r_meta["status"], "PASS")
        self.assertEqual(cg.validate_receipt(r_meta), [])

        r_meta_fixture = _receipt(FIXTURES / "coverage_py_with_sha.json", source_sha=SHA_1)
        self.assertEqual(r_meta_fixture["verification"]["status"], "VERIFIED")
        self.assertEqual(r_meta_fixture["verification"]["basis"], "report_metadata")
        self.assertEqual(cg.validate_receipt(r_meta_fixture), [])

        r_explicit = _receipt(FIXTURES / "coverage_py_report.json", source_sha=SHA_A)
        self.assertEqual(r_explicit["verification"]["status"], "VERIFIED")
        self.assertEqual(r_explicit["verification"]["basis"], "explicit_argument")
        self.assertIsNone(r_explicit["verification"]["report_source_sha"])
        self.assertTrue(any("bound by explicit source_sha" in d for d in r_explicit["diagnostics"]))
        self.assertEqual(cg.validate_receipt(r_explicit), [])

    def test_stale_or_mismatched_sha_rejected(self) -> None:
        r = _receipt(FIXTURES / "coverage_py_with_sha.json", source_sha=SHA_2)
        self.assertEqual(r["status"], "BLOCKED")
        self.assertEqual(r["gate_status"], "BLOCKED")
        self.assertEqual(r["verification"]["status"], "MISMATCH")
        self.assertEqual(r["verification"]["report_source_sha"], SHA_1)
        self.assertEqual(r["verification"]["candidate_source_sha"], SHA_2)
        self.assertEqual(r["summary"]["status"], "UNKNOWN")
        self.assertIsNone(r["summary"]["numerator"])
        self.assertIsNone(r["summary"]["denominator"])
        self.assertIsNone(r["summary"]["percentage"])
        self.assertEqual(r["breakouts"]["branch"]["status"], "UNKNOWN")
        self.assertTrue(any("stale/mismatched" in d for d in r["diagnostics"]))
        self.assertEqual(cg.validate_receipt(r), [])

        invalid_report = self.tmp / "invalid-sha.json"
        data = _py_report(
            {"src/a.py": _py_file([1, 2, 3, 4], [5], branch_covered=1, branch_total=1)},
            source_sha="not-a-valid-sha",
        )
        _write_json(invalid_report, data)
        r_invalid = _receipt(invalid_report, source_sha=SHA_A)
        self.assertEqual(r_invalid["status"], "BLOCKED")
        self.assertEqual(r_invalid["verification"]["status"], "INVALID")
        self.assertEqual(cg.validate_receipt(r_invalid), [])

    def test_freshness_status(self) -> None:
        fresh = _receipt(FIXTURES / "coverage_py_report.json", observed_at="2026-12-23T12:00:00Z")
        self.assertEqual(fresh["freshness"]["status"], "FRESH")
        self.assertEqual(fresh["freshness"]["timestamp_source"], "report_metadata")
        self.assertEqual(fresh["freshness"]["age_seconds"], 7200)
        self.assertEqual(fresh["observed_at_utc"], "2026-12-23T12:00:00Z")
        self.assertEqual(cg.validate_receipt(fresh), [])

        stale = _receipt(FIXTURES / "coverage_py_report.json", observed_at="2026-12-25T12:00:00Z")
        self.assertEqual(stale["freshness"]["status"], "STALE")
        self.assertEqual(stale["observed_at_utc"], "2026-12-25T12:00:00Z")
        self.assertEqual(stale["status"], "FAIL")
        self.assertEqual(stale["gate_status"], "FAIL")
        freshness_check = next(
            check for check in stale["gate_checks"] if check["id"] == "report_freshness"
        )
        self.assertEqual(freshness_check["status"], "FAIL")
        self.assertEqual(cg.validate_receipt(stale), [])

    def test_missing_report_not_run_unknown_and_test_counts_not_coverage(self) -> None:
        not_run = cg.collect_coverage_receipt(
            [],
            project_id="demo-project",
            repository_id="demo-repo",
            source_sha=SHA_A,
            observed_at=OBSERVED,
        )
        self.assertEqual(not_run["status"], "NOT_RUN")
        self.assertEqual(not_run["gate_status"], "NOT_RUN")
        self.assertEqual(not_run["summary"]["status"], "NOT_RUN")
        self.assertIsNone(not_run["summary"]["numerator"])
        self.assertIsNone(not_run["summary"]["percentage"])
        self.assertEqual(not_run["verification"]["status"], "NO_REPORT")
        self.assertEqual(cg.validate_receipt(not_run), [])

        missing_path = self.tmp / "does-not-exist.json"
        unknown = cg.collect_coverage_receipt(
            [missing_path],
            project_id="demo-project",
            repository_id="demo-repo",
            source_sha=SHA_A,
            observed_at=OBSERVED,
        )
        self.assertEqual(unknown["status"], "UNKNOWN")
        self.assertEqual(unknown["gate_status"], "UNKNOWN")
        self.assertEqual(unknown["summary"]["status"], "UNKNOWN")
        self.assertIsNone(unknown["summary"]["covered"])
        self.assertEqual(unknown["artifact_ref"], str(missing_path))
        self.assertTrue(any("cannot read" in d for d in unknown["diagnostics"]))
        self.assertEqual(cg.validate_receipt(unknown), [])

        test_counts = _receipt(FIXTURES / "test_counts_only.json")
        self.assertEqual(test_counts["status"], "UNKNOWN")
        self.assertEqual(test_counts["summary"]["status"], "UNKNOWN")
        self.assertIsNone(test_counts["summary"]["numerator"])
        self.assertIsNone(test_counts["summary"]["denominator"])
        self.assertIsNone(test_counts["summary"]["percentage"])
        self.assertTrue(any("unsupported JSON report" in d for d in test_counts["diagnostics"]))
        self.assertEqual(cg.validate_receipt(test_counts), [])

        with self.assertRaises(cg.ReportFormatError):
            cg.parse_coverage_py_json(
                json.dumps({"tests_passed": 42, "tests_total": 42})
            )

    def test_duplicate_report_ingestion_does_not_inflate_totals(self) -> None:
        single = _receipt(FIXTURES / "coverage_py_report.json")
        duplicate = cg.collect_coverage_receipt(
            [FIXTURES / "coverage_py_report.json", FIXTURES / "coverage_py_report.json"],
            project_id="demo-project",
            repository_id="demo-repo",
            source_sha=SHA_A,
            test_suite="unit",
            policy=FIXTURES / "policy_critical.json",
            observed_at=OBSERVED,
        )
        self.assertEqual(duplicate["summary"], single["summary"])
        self.assertEqual(
            (duplicate["summary"]["numerator"], duplicate["summary"]["denominator"]), (12, 15)
        )
        self.assertEqual(duplicate["status"], "PASS")
        self.assertEqual(len(duplicate["duplicates"]), 1)
        self.assertEqual(duplicate["duplicates"][0]["reason"], "identical_artifact_digest")
        self.assertFalse(duplicate["duplicates"][0]["selected"])
        self.assertEqual(cg.validate_receipt(duplicate), [])

        copy_path = self.tmp / "copied-report.json"
        copy_path.write_bytes((FIXTURES / "coverage_py_report.json").read_bytes())
        duplicate_copy = cg.collect_coverage_receipt(
            [FIXTURES / "coverage_py_report.json", copy_path],
            project_id="demo-project",
            repository_id="demo-repo",
            source_sha=SHA_A,
            test_suite="unit",
            policy=FIXTURES / "policy_critical.json",
            observed_at=OBSERVED,
        )
        self.assertEqual(duplicate_copy["summary"], single["summary"])
        self.assertEqual(len(duplicate_copy["duplicates"]), 1)
        self.assertEqual(duplicate_copy["duplicates"][0]["artifact_ref"], str(copy_path))

    def test_conflicting_duplicate_deterministic_selection_and_report(self) -> None:
        first = self.tmp / "first.json"
        second = self.tmp / "second.json"
        _write_json(
            first,
            _py_report(
                {"src/mod.py": _py_file([1, 2, 3, 4], [5, 6], branch_covered=2, branch_total=4)},
                timestamp="2026-12-23T10:00:00Z",
            ),
        )
        _write_json(
            second,
            _py_report(
                {"src/mod.py": _py_file([1, 2, 3, 4, 5], [6], branch_covered=3, branch_total=4)},
                timestamp="2026-12-23T11:00:00Z",
            ),
        )
        r1 = cg.collect_coverage_receipt(
            [first, second],
            project_id="demo-project",
            repository_id="demo-repo",
            source_sha=SHA_A,
            test_suite="unit",
            policy=FIXTURES / "policy_critical.json",
            observed_at=OBSERVED,
        )
        r2 = cg.collect_coverage_receipt(
            [second, first],
            project_id="demo-project",
            repository_id="demo-repo",
            source_sha=SHA_A,
            test_suite="unit",
            policy=FIXTURES / "policy_critical.json",
            observed_at=OBSERVED,
        )
        self.assertEqual(r1, r2)
        # Newer timestamp wins deterministically; totals are never summed.
        self.assertEqual(r1["summary"]["numerator"], 5)
        self.assertEqual(r1["summary"]["denominator"], 6)
        self.assertEqual(len(r1["duplicates"]), 1)
        self.assertEqual(r1["duplicates"][0]["reason"], "conflicting_artifact_for_dedupe_key")
        self.assertEqual(len(r1["duplicates"]), 1)
        self.assertTrue(any(check["id"] == "report_integrity" for check in r1["gate_checks"]))
        self.assertEqual(r1["gate_status"], "PARTIAL")
        self.assertEqual(cg.validate_receipt(r1), [])

    # ------------------------------------------------------------------
    # Changed-line coverage and Git diff
    # ------------------------------------------------------------------

    def test_changed_line_coverage_from_git_diff_and_unified_diff(self) -> None:
        repo = self.tmp / "diff-repo"
        baseline_files = {
            "src/module_a.py": "line1\nline3\nline4\nline5\nline6\nline7\nline8\nline9\n",
            "src/module_b.py": "line1\nline2\n",
        }
        baseline_sha = _make_git_repo(repo, baseline_files, message="baseline")
        candidate_files = {
            "src/module_a.py": "line1\nline2 added\nline3\nline4\nline5\nline6\nline7\nline8\nline9\nline10 added\n",
            "src/module_b.py": "line1\nline2\nline3 added\nline4 added\n",
        }
        candidate_sha = _commit_all(repo, candidate_files, "candidate changes")
        changed = cg.git_changed_lines(repo, baseline_sha, candidate_sha)
        self.assertEqual(
            changed,
            {"src/module_a.py": [2, 10], "src/module_b.py": [3, 4]},
        )

        r_git = _receipt(
            FIXTURES / "coverage_py_report.json",
            source_sha=candidate_sha,
            baseline_sha=baseline_sha,
            repo_root=repo,
        )
        changed_doc = r_git["changed_lines"]
        self.assertEqual(changed_doc["status"], "VALUE")
        self.assertEqual(changed_doc["source"], "git_diff")
        self.assertEqual((changed_doc["numerator"], changed_doc["denominator"]), (2, 4))
        self.assertEqual(changed_doc["percentage"], 50.0)
        self.assertEqual(changed_doc["changed_files"], 2)
        self.assertEqual(changed_doc["unknown_files"], [])
        self.assertEqual(
            [(entry["path"], entry["status"], entry["numerator"], entry["denominator"]) for entry in changed_doc["files"]],
            [
                ("src/module_a.py", "VALUE", 1, 2),
                ("src/module_b.py", "VALUE", 1, 2),
            ],
        )
        self.assertEqual(r_git["baseline_delta"]["comparable"], False)
        self.assertEqual(cg.validate_receipt(r_git), [])

        r_diff = _receipt(
            FIXTURES / "coverage_py_report.json",
            source_sha=candidate_sha,
            unified_diff=(FIXTURES / "changed.diff").read_text(encoding="utf-8"),
        )
        diff_doc = r_diff["changed_lines"]
        self.assertEqual(diff_doc["status"], "VALUE")
        self.assertEqual(diff_doc["source"], "unified_diff")
        self.assertEqual((diff_doc["numerator"], diff_doc["denominator"]), (2, 4))
        self.assertEqual(diff_doc["percentage"], 50.0)
        self.assertEqual(cg.validate_receipt(r_diff), [])

        # Changed file without coverage data must be explicit UNKNOWN, not ignored.
        candidate2_sha = _commit_all(
            repo,
            {"src/new_file.py": "one\ntwo\n"},
            "add uncovered file",
        )
        r_unknown = _receipt(
            FIXTURES / "coverage_py_report.json",
            source_sha=candidate2_sha,
            baseline_sha=baseline_sha,
            repo_root=repo,
        )
        unknown_doc = r_unknown["changed_lines"]
        self.assertEqual(unknown_doc["status"], "PARTIAL")
        self.assertEqual((unknown_doc["numerator"], unknown_doc["denominator"]), (2, 4))
        self.assertEqual(unknown_doc["percentage"], 50.0)
        self.assertEqual(unknown_doc["unknown_files"], ["src/new_file.py"])
        unknown_entry = next(
            entry for entry in unknown_doc["files"] if entry["path"] == "src/new_file.py"
        )
        self.assertEqual(unknown_entry["status"], "UNKNOWN")
        self.assertEqual(unknown_entry["reason"], "file_not_in_coverage_report")
        self.assertIsNone(unknown_entry["numerator"])
        self.assertIsNone(unknown_entry["denominator"])
        self.assertEqual(cg.validate_receipt(r_unknown), [])

    def test_changed_lines_threshold_failure(self) -> None:
        # default policy requires changed_lines_minimum 90; fixture diff is 50%.
        r_default = cg.collect_coverage_receipt(
            [FIXTURES / "coverage_py_report.json"],
            project_id="demo-project",
            repository_id="demo-repo",
            source_sha=SHA_A,
            test_suite="unit",
            unified_diff=(FIXTURES / "changed.diff").read_text(encoding="utf-8"),
            observed_at=OBSERVED,
        )
        self.assertEqual(r_default["changed_lines"]["percentage"], 50.0)
        self.assertEqual(r_default["status"], "FAIL")
        check = next(
            item for item in r_default["gate_checks"] if item["id"] == "changed_lines_threshold"
        )
        self.assertEqual(check["status"], "FAIL")
        self.assertEqual(check["actual"], 50.0)
        self.assertEqual(check["threshold"], 90)
        self.assertEqual(cg.validate_receipt(r_default), [])

    # ------------------------------------------------------------------
    # Policy thresholds, regression, critical modules
    # ------------------------------------------------------------------

    def test_default_policy_values_and_configurable_validation(self) -> None:
        policy = cg.default_policy()
        self.assertEqual(policy["thresholds"]["line_minimum"], 80)
        self.assertEqual(policy["thresholds"]["branch_minimum"], 75)
        self.assertEqual(policy["thresholds"]["changed_lines_minimum"], 90)
        self.assertEqual(policy["thresholds"]["regression_allowed"], False)
        self.assertGreaterEqual(
            policy["critical"]["thresholds"]["line_minimum"], policy["thresholds"]["line_minimum"]
        )
        with self.assertRaises(cg.PolicyError):
            cg.normalize_policy(
                {
                    "thresholds": {"line_minimum": 80, "branch_minimum": 75},
                    "critical": {"thresholds": {"line_minimum": 70}},
                }
            )
        default_receipt = cg.collect_coverage_receipt(
            [FIXTURES / "coverage_py_report.json"],
            project_id="demo-project",
            repository_id="demo-repo",
            source_sha=SHA_A,
            test_suite="unit",
            observed_at=OBSERVED,
        )
        self.assertEqual(
            default_receipt["policy"]["thresholds"],
            {
                "line_minimum": 80,
                "branch_minimum": 75,
                "changed_lines_minimum": 90,
                "regression_allowed": False,
            },
        )
        self.assertEqual(default_receipt["status"], "PASS")
        self.assertEqual(cg.validate_receipt(default_receipt), [])

    def test_policy_threshold_failure(self) -> None:
        r = _receipt(FIXTURES / "coverage_py_report.json", policy=FIXTURES / "policy_strict_thresholds.json")
        self.assertEqual(r["status"], "FAIL")
        self.assertEqual(r["gate_status"], "FAIL")
        checks = {check["id"]: check for check in r["gate_checks"]}
        self.assertEqual(checks["line_threshold"]["status"], "FAIL")
        self.assertEqual(checks["line_threshold"]["actual"], 80.0)
        self.assertEqual(checks["line_threshold"]["threshold"], 90)
        self.assertEqual(checks["branch_threshold"]["status"], "FAIL")
        self.assertEqual(checks["branch_threshold"]["actual"], 83.33)
        self.assertEqual(checks["branch_threshold"]["threshold"], 90)
        self.assertEqual(cg.validate_receipt(r), [])

    def test_regression_detection_and_allowed_policy(self) -> None:
        base_policy = {
            "profile_id": "test-regression",
            "thresholds": {
                "line_minimum": 80,
                "branch_minimum": 75,
                "changed_lines_minimum": None,
                "regression_allowed": False,
            },
            "critical": {
                "patterns": [],
                "thresholds": {
                    "line_minimum": 90,
                    "branch_minimum": 85,
                    "changed_lines_minimum": None,
                    "regression_allowed": False,
                },
            },
        }
        baseline = _receipt(
            FIXTURES / "coverage_py_with_sha.json",
            source_sha=SHA_1,
            policy=base_policy,
        )
        self.assertEqual(baseline["status"], "PASS")
        self.assertEqual(baseline["summary"]["percentage"], 90.0)

        candidate = cg.collect_coverage_receipt(
            [FIXTURES / "coverage_py_report.json"],
            project_id="demo-project",
            repository_id="demo-repo",
            source_sha=SHA_2,
            baseline_sha=SHA_1,
            test_suite="unit",
            policy=base_policy,
            baseline_receipt=baseline,
            observed_at=OBSERVED,
        )
        self.assertEqual(candidate["baseline_delta"]["status"], "VALUE")
        self.assertTrue(candidate["baseline_delta"]["comparable"])
        self.assertEqual(candidate["baseline_delta"]["baseline_percentage"], 90.0)
        self.assertEqual(candidate["baseline_delta"]["candidate_percentage"], 80.0)
        self.assertEqual(candidate["baseline_delta"]["delta_percentage_points"], -10.0)
        self.assertTrue(candidate["regression_flag"])
        self.assertEqual(candidate["status"], "FAIL")
        regression_check = next(
            check for check in candidate["gate_checks"] if check["id"] == "coverage_regression"
        )
        self.assertEqual(regression_check["status"], "FAIL")
        self.assertEqual(cg.validate_receipt(candidate), [])

        allowed_policy = copy.deepcopy(base_policy)
        allowed_policy["thresholds"]["regression_allowed"] = True
        allowed = cg.collect_coverage_receipt(
            [FIXTURES / "coverage_py_report.json"],
            project_id="demo-project",
            repository_id="demo-repo",
            source_sha=SHA_2,
            baseline_sha=SHA_1,
            test_suite="unit",
            policy=allowed_policy,
            baseline_receipt=baseline,
            observed_at=OBSERVED,
        )
        self.assertTrue(allowed["regression_flag"])
        allowed_check = next(
            check for check in allowed["gate_checks"] if check["id"] == "coverage_regression"
        )
        self.assertEqual(allowed_check["status"], "PASS")
        self.assertEqual(allowed["status"], "PASS")
        self.assertEqual(cg.validate_receipt(allowed), [])

        # Incomparable baseline (different test_suite) must not fabricate a delta/regression.
        incomparable = cg.collect_coverage_receipt(
            [FIXTURES / "coverage_py_report.json"],
            project_id="demo-project",
            repository_id="demo-repo",
            source_sha=SHA_2,
            baseline_sha=SHA_1,
            test_suite="different-suite",
            policy=base_policy,
            baseline_receipt=baseline,
            observed_at=OBSERVED,
        )
        self.assertEqual(incomparable["baseline_delta"]["status"], "INCOMPARABLE")
        self.assertFalse(incomparable["baseline_delta"]["comparable"])
        self.assertFalse(incomparable["regression_flag"])
        self.assertIsNone(incomparable["baseline_delta"]["delta_percentage_points"])
        self.assertIn("test_suite mismatch", incomparable["baseline_delta"]["reason"])
        self.assertEqual(cg.validate_receipt(incomparable), [])

        # Explicit baseline_sha mismatch with baseline receipt must be incomparable.
        sha_mismatch = cg.collect_coverage_receipt(
            [FIXTURES / "coverage_py_report.json"],
            project_id="demo-project",
            repository_id="demo-repo",
            source_sha=SHA_2,
            baseline_sha=SHA_A,
            test_suite="unit",
            policy=base_policy,
            baseline_receipt=baseline,
            observed_at=OBSERVED,
        )
        self.assertEqual(sha_mismatch["baseline_delta"]["status"], "INCOMPARABLE")
        self.assertIn("does not match baseline_sha", sha_mismatch["baseline_delta"]["reason"])
        self.assertFalse(sha_mismatch["regression_flag"])

    def test_critical_module_failure(self) -> None:
        report_path = self.tmp / "critical-report.json"
        _write_json(
            report_path,
            _py_report(
                {
                    "src/critical/core.py": _py_file(
                        [1, 2, 3, 4], [5], branch_covered=3, branch_total=4
                    ),
                    "src/other.py": _py_file(
                        list(range(1, 10)), [], branch_covered=0, branch_total=0
                    ),
                }
            ),
        )
        r = _receipt(report_path, policy=FIXTURES / "policy_critical.json")
        self.assertEqual(r["status"], "FAIL")
        self.assertEqual(len(r["critical_modules"]), 1)
        entry = r["critical_modules"][0]
        self.assertEqual(entry["path"], "src/critical/core.py")
        self.assertEqual(entry["status"], "FAIL")
        self.assertEqual(entry["line"]["percentage"], 80.0)
        self.assertEqual(entry["branch"]["percentage"], 75.0)
        checks = {check["id"]: check for check in r["gate_checks"]}
        self.assertEqual(checks["critical_line:src/critical/core.py"]["status"], "FAIL")
        self.assertEqual(checks["critical_line:src/critical/core.py"]["threshold"], 90)
        self.assertEqual(checks["critical_branch:src/critical/core.py"]["status"], "FAIL")
        self.assertEqual(checks["critical_branch:src/critical/core.py"]["threshold"], 85)
        self.assertEqual(cg.validate_receipt(r), [])

    def test_critical_uncovered_module_failure(self) -> None:
        repo = self.tmp / "critical-repo"
        source_sha = _make_git_repo(
            repo,
            {
                "src/critical/core.py": "line1\nline2\n",
                "src/other.py": "line1\n",
            },
        )
        r = _receipt(
            FIXTURES / "coverage_py_report.json",
            source_sha=source_sha,
            repo_root=repo,
            policy=FIXTURES / "policy_critical.json",
        )
        self.assertEqual(r["status"], "FAIL")
        uncovered = [
            entry
            for entry in r["critical_modules"]
            if entry["path"] == "src/critical/core.py"
        ]
        self.assertEqual(len(uncovered), 1)
        self.assertEqual(uncovered[0]["status"], "FAIL")
        self.assertEqual(uncovered[0]["reason"], "critical_module_not_in_coverage_report")
        checks = {check["id"]: check for check in r["gate_checks"]}
        self.assertEqual(checks["critical_uncovered:src/critical/core.py"]["status"], "FAIL")
        self.assertEqual(cg.validate_receipt(r), [])

    # ------------------------------------------------------------------
    # Exclusions governance
    # ------------------------------------------------------------------

    def test_unauthorized_exclusion_detection(self) -> None:
        r = _receipt(
            FIXTURES / "coverage_py_exclusions_unauthorized.json",
            policy=FIXTURES / "policy_partial_approval.json",
        )
        exclusions = r["exclusions"]
        self.assertEqual(exclusions["count"], 2)
        self.assertFalse(exclusions["policy_authorized"])
        self.assertEqual(exclusions["files"][0]["path"], "src/core/ledger.py")
        self.assertEqual(exclusions["files"][0]["status"], "UNAUTHORIZED")
        self.assertEqual(exclusions["files"][0]["approval_refs"], ["FIXTURE-WAIVER-2"])
        self.assertEqual(len(exclusions["violations"]), 1)
        violation = exclusions["violations"][0]
        self.assertEqual(violation["path"], "src/core/ledger.py")
        self.assertEqual(violation["lines"], [7])
        self.assertEqual(violation["count"], 1)
        check = next(item for item in r["gate_checks"] if item["id"] == "exclusion_policy")
        self.assertEqual(check["status"], "FAIL")
        self.assertEqual(r["status"], "FAIL")
        self.assertEqual(cg.validate_receipt(r), [])

        # No allowed patterns and no approvals also triggers unauthorized exclusions.
        strict = _receipt(
            FIXTURES / "coverage_py_exclusions_unauthorized.json",
            policy=FIXTURES / "policy_strict_thresholds.json",
        )
        self.assertFalse(strict["exclusions"]["policy_authorized"])
        self.assertEqual(strict["exclusions"]["violations"][0]["lines"], [6, 7])
        self.assertEqual(strict["status"], "FAIL")

    def test_approved_exclusion_handled(self) -> None:
        by_pattern = _receipt(
            FIXTURES / "coverage_py_exclusions_authorized.json",
            policy=FIXTURES / "policy_critical.json",
        )
        self.assertEqual(by_pattern["exclusions"]["count"], 2)
        self.assertTrue(by_pattern["exclusions"]["policy_authorized"])
        self.assertEqual(by_pattern["exclusions"]["patterns"], ["src/generated/**"])
        file_entry = by_pattern["exclusions"]["files"][0]
        self.assertEqual(file_entry["path"], "src/generated/schema.py")
        self.assertEqual(file_entry["status"], "AUTHORIZED")
        self.assertEqual(file_entry["matched_pattern"], "src/generated/**")
        self.assertEqual(by_pattern["exclusions"]["violations"], [])
        self.assertEqual(by_pattern["status"], "PASS")
        self.assertEqual(cg.validate_receipt(by_pattern), [])

        by_approval = _receipt(
            FIXTURES / "coverage_py_exclusions_unauthorized.json",
            policy=FIXTURES / "policy_critical.json",
        )
        self.assertTrue(by_approval["exclusions"]["policy_authorized"])
        approval_entry = by_approval["exclusions"]["files"][0]
        self.assertEqual(approval_entry["status"], "AUTHORIZED")
        self.assertEqual(approval_entry["approval_refs"], ["FIXTURE-WAIVER-1"])
        self.assertEqual(by_approval["exclusions"]["violations"], [])
        self.assertEqual(by_approval["status"], "PASS")
        self.assertEqual(cg.validate_receipt(by_approval), [])

    # ------------------------------------------------------------------
    # Schema, determinism, CLI
    # ------------------------------------------------------------------

    def test_receipt_schema_fields_and_invariants(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(schema["properties"]["schema"]["const"], "alphadev.coverage-receipt/1")
        self.assertEqual(
            set(schema["$defs"]["receipt_status"]["enum"]),
            {"PASS", "FAIL", "PARTIAL", "NOT_RUN", "UNKNOWN", "BLOCKED"},
        )
        metric_required = set(schema["$defs"]["metric"]["required"])
        self.assertTrue({"status", "numerator", "denominator", "percentage"} <= metric_required)
        summary_fields = set(schema["$defs"]["summary"]["required"])
        self.assertTrue({"covered", "total", "percentage", "numerator", "denominator"} <= summary_fields)
        required = set(schema["required"])
        for field in (
            "project_id",
            "repository_id",
            "source_sha",
            "baseline_sha",
            "pipeline_id",
            "test_suite",
            "tool",
            "summary",
            "breakouts",
            "changed_lines",
            "exclusions",
            "policy",
            "baseline_delta",
            "regression_flag",
            "gate_status",
            "status",
            "artifact_ref",
            "evidence_ref",
            "observed_at_utc",
            "freshness",
            "verification",
        ):
            self.assertIn(field, required)

        receipt = _receipt(FIXTURES / "coverage_py_report.json")
        self.assertEqual(set(receipt.keys()), required)
        self.assertEqual(cg.validate_receipt(receipt), [])
        self.assertEqual(receipt["schema"], "alphadev.coverage-receipt/1")
        self.assertEqual(receipt["policy"]["thresholds"]["line_minimum"], 80)
        self.assertEqual(receipt["policy"]["thresholds"]["branch_minimum"], 75)
        self.assertEqual(receipt["policy"]["thresholds"]["changed_lines_minimum"], None)
        self.assertEqual(receipt["policy"]["thresholds"]["regression_allowed"], False)
        self.assertRegex(receipt["artifact_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(receipt["artifact_ref"], str(FIXTURES / "coverage_py_report.json"))
        self.assertTrue(receipt["observed_at_utc"].endswith("Z"))
        self.assertIn("freshness", receipt)
        self.assertIn("verification", receipt)
        for key in ("line", "branch", "function"):
            metric = receipt["breakouts"][key]
            self.assertIn("numerator", metric)
            self.assertIn("denominator", metric)
            self.assertIn("covered", metric)
            self.assertIn("total", metric)

    def test_deterministic_output(self) -> None:
        kwargs = dict(
            project_id="demo-project",
            repository_id="demo-repo",
            source_sha=SHA_A,
            test_suite="unit",
            policy=FIXTURES / "policy_critical.json",
            observed_at=OBSERVED,
            unified_diff=(FIXTURES / "changed.diff").read_text(encoding="utf-8"),
        )
        r1 = cg.collect_coverage_receipt([FIXTURES / "coverage_py_report.json"], **kwargs)
        r2 = cg.collect_coverage_receipt([FIXTURES / "coverage_py_report.json"], **kwargs)
        self.assertEqual(r1, r2)
        self.assertEqual(
            json.dumps(r1, sort_keys=True),
            json.dumps(r2, sort_keys=True),
        )
        self.assertEqual(r1["receipt_id"], r2["receipt_id"])
        self.assertRegex(r1["receipt_id"], r"^cr-[0-9a-f]{16}$")

    def test_cli_collect_fail_output_diff_and_no_report(self) -> None:
        base_cmd = [
            sys.executable,
            "-m",
            "tools.coverage_governance",
            "--report",
            str(FIXTURES / "coverage_py_report.json"),
            "--project-id",
            "demo-project",
            "--repository-id",
            "demo-repo",
            "--source-sha",
            SHA_A,
            "--test-suite",
            "unit",
            "--observed-at",
            OBSERVED,
        ]
        ok = subprocess.run(
            base_cmd + ["--policy", str(FIXTURES / "policy_critical.json")],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(ok.returncode, 0, ok.stderr)
        payload = json.loads(ok.stdout)
        self.assertEqual(payload["status"], "PASS")
        self.assertEqual(payload["gate_status"], "PASS")
        self.assertEqual(cg.validate_receipt(payload), [])

        output_path = self.tmp / "receipt-out.json"
        ok_output = subprocess.run(
            base_cmd
            + [
                "--policy",
                str(FIXTURES / "policy_critical.json"),
                "--output",
                str(output_path),
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(ok_output.returncode, 0, ok_output.stderr)
        self.assertEqual(json.loads(output_path.read_text(encoding="utf-8")), payload)

        fail = subprocess.run(
            base_cmd + ["--policy", str(FIXTURES / "policy_strict_thresholds.json")],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(fail.returncode, 1)
        fail_payload = json.loads(fail.stdout)
        self.assertEqual(fail_payload["status"], "FAIL")
        self.assertEqual(fail_payload["gate_status"], "FAIL")
        self.assertEqual(cg.validate_receipt(fail_payload), [])

        no_report = subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.coverage_governance",
                "--project-id",
                "demo-project",
                "--repository-id",
                "demo-repo",
                "--source-sha",
                SHA_A,
                "--observed-at",
                OBSERVED,
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(no_report.returncode, 0, no_report.stderr)
        no_report_payload = json.loads(no_report.stdout)
        self.assertEqual(no_report_payload["status"], "NOT_RUN")
        self.assertEqual(no_report_payload["summary"]["status"], "NOT_RUN")
        self.assertEqual(cg.validate_receipt(no_report_payload), [])

        diff_run = subprocess.run(
            base_cmd
            + [
                "--unified-diff",
                str(FIXTURES / "changed.diff"),
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(diff_run.returncode, 1)
        diff_payload = json.loads(diff_run.stdout)
        self.assertEqual(diff_payload["changed_lines"]["source"], "unified_diff")
        self.assertEqual(diff_payload["changed_lines"]["percentage"], 50.0)
        self.assertEqual(diff_payload["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
