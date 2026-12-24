"""Additional V6 unit tests for coverage governance edge cases and validation.

All synthetic reports/XML/LCOV in this module are TEST FIXTURES only and are
not real project coverage. Stdlib unittest (pytest compatible).
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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


def _make_repo(repo: Path, files: dict[str, str]) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "coverage-v6-test@example.invalid")
    _git(repo, "config", "user.name", "Coverage V6 Test")
    for name, content in files.items():
        _write(repo / name, content)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "fixture commit")
    return _git(repo, "rev-parse", "HEAD")


def _commit_files(repo: Path, files: dict[str, str], message: str) -> str:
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
    total = len(executed) + len(missing)
    return {
        "executed_lines": list(executed),
        "missing_lines": list(missing),
        "excluded_lines": list(excluded or []),
        "executed_branches": [[i + 1, i + 2] for i in range(branch_covered)],
        "missing_branches": [[i + 1, i + 2] for i in range(max(0, branch_total - branch_covered))],
        "summary": {
            "covered_lines": len(executed),
            "num_statements": total,
            "percent_covered": round(len(executed) / total * 100.0, 2) if total else 0.0,
            "percent_covered_display": "fixture",
            "missing_lines": len(missing),
            "excluded_lines": len(excluded or []),
            "num_branches": branch_total,
            "num_partial_branches": 0,
            "covered_branches": branch_covered,
            "missing_branches": max(0, branch_total - branch_covered),
        },
    }


def _py_report(
    files: dict[str, dict[str, object]],
    *,
    timestamp: object = "2026-12-23T10:00:00Z",
    branch_coverage: object = True,
    source_sha: object = None,
    version: str = "7.10.7",
    format_version: object = 3,
    totals: object = None,
    top_sha: object = None,
) -> dict[str, object]:
    meta: dict[str, object] = {
        "format": format_version,
        "version": version,
        "branch_coverage": branch_coverage,
        "show_contexts": False,
    }
    if timestamp is not None:
        meta["timestamp"] = timestamp
    if source_sha is not None:
        meta["source_sha"] = source_sha
    data: dict[str, object] = {
        "_fixture_notice": "TEST FIXTURE - NOT real project coverage",
        "meta": meta,
        "files": files,
    }
    if top_sha is not None:
        data["source_sha"] = top_sha
    if totals is not None:
        data["totals"] = totals
    return data


def _valid_receipt() -> dict:
    return cg.collect_coverage_receipt(
        [FIXTURES / "coverage_py_report.json"],
        project_id="demo-project",
        repository_id="demo-repo",
        source_sha=SHA_A,
        test_suite="unit",
        policy=FIXTURES / "policy_critical.json",
        observed_at=OBSERVED,
    )


class HelperAndMetricTests(unittest.TestCase):
    def test_normalization_and_pattern_helpers(self) -> None:
        self.assertEqual(cg._normalize_path(None), "")
        self.assertEqual(cg._normalize_path("./a\\b/c"), "a/b/c")
        self.assertEqual(cg._normalize_path("  src/x.py  "), "src/x.py")
        self.assertFalse(cg._matches_pattern("", "**/*.py"))
        self.assertFalse(cg._matches_pattern("a.py", ""))
        self.assertTrue(cg._matches_pattern("src/core/a.py", "**/critical/**") is False)
        self.assertTrue(cg._matches_pattern("src/critical/a.py", "**/critical/**"))
        self.assertTrue(cg._matches_pattern("a/b/c.py", "a/**/b/*.py"))
        self.assertTrue(cg._matches_pattern("a/b/c.py", "a/**/c.py"))
        self.assertTrue(cg._matches_pattern("a/x/b/c.py", "a/**/c.py"))
        self.assertEqual(cg._first_matching_pattern("a.py", ["*.py", "a.*"]), "*.py")
        self.assertIsNone(cg._first_matching_pattern("a.py", []))

    def test_parsing_scalar_helpers(self) -> None:
        self.assertTrue(cg._is_int(3))
        self.assertFalse(cg._is_int(True))
        self.assertFalse(cg._is_int("3"))
        self.assertIsNone(cg._parse_int(True))
        self.assertIsNone(cg._parse_int(None))
        self.assertEqual(cg._parse_int(4), 4)
        self.assertEqual(cg._parse_int(" 42 "), 42)
        self.assertIsNone(cg._parse_int(""))
        self.assertIsNone(cg._parse_int("x"))
        self.assertIsNone(cg._parse_float(False))
        self.assertIsNone(cg._parse_float(None))
        self.assertEqual(cg._parse_float(" 1.5 "), 1.5)
        self.assertIsNone(cg._parse_float(""))
        self.assertIsNone(cg._parse_float("nan?"))
        for raw, expected in (
            (True, True),
            (False, False),
            ("true", True),
            ("yes", True),
            ("1", True),
            ("false", False),
            ("no", False),
            ("0", False),
            ("maybe", None),
            (1, None),
        ):
            self.assertEqual(cg._parse_bool_or_none(raw), expected)
        self.assertIs(cg._is_true("TRUE"), True)
        self.assertEqual(cg._int_list(None), [])
        self.assertEqual(cg._int_list([1, "2", True, 0, -3, "x"]), [1, 2])

    def test_timestamp_helpers(self) -> None:
        self.assertEqual(
            cg._format_utc(cg._parse_iso_utc("2026-12-23T10:00:00Z")),
            "2026-12-23T10:00:00Z",
        )
        self.assertEqual(cg._format_utc(cg._parse_iso_utc("2026-12-23")), "2026-12-23T00:00:00Z")
        naive = dt.datetime(2026, 12, 23, 10, 0, 0)
        self.assertEqual(cg._format_utc(cg._parse_iso_utc(naive)), "2026-12-23T10:00:00Z")
        aware = dt.datetime(2026, 12, 23, 10, 0, 0, tzinfo=dt.timezone.utc)
        self.assertEqual(cg._format_utc(cg._parse_iso_utc(aware)), "2026-12-23T10:00:00Z")
        with self.assertRaises(ValueError):
            cg._parse_iso_utc("")
        with self.assertRaises(ValueError):
            cg._parse_iso_utc("not-a-date")
        self.assertIsNone(cg._parse_report_timestamp(None))
        self.assertIsNone(cg._parse_report_timestamp(True))
        self.assertEqual(
            cg._format_utc(cg._parse_report_timestamp(aware)), "2026-12-23T10:00:00Z"
        )
        # seconds / milliseconds / microseconds epoch inputs
        self.assertEqual(cg._format_utc(cg._parse_report_timestamp(0)), "1970-01-01T00:00:00Z")
        self.assertEqual(
            cg._format_utc(cg._parse_report_timestamp(1_700_000_000_000)), "2023-11-14T22:13:20Z"
        )
        self.assertEqual(
            cg._format_utc(cg._parse_report_timestamp(1_700_000_000_000_000)),
            "2023-11-14T22:13:20Z",
        )
        self.assertEqual(
            cg._format_utc(cg._parse_report_timestamp("1700000000")),
            "2023-11-14T22:13:20Z",
        )
        self.assertEqual(
            cg._format_utc(cg._parse_report_timestamp("2026-12-23T10:00:00Z")),
            "2026-12-23T10:00:00Z",
        )
        self.assertIsNone(cg._parse_report_timestamp(""))
        self.assertIsNone(cg._parse_report_timestamp("not-a-timestamp"))

    def test_sha_metadata_helpers(self) -> None:
        self.assertIsNone(cg._normalize_sha_argument(None, "source_sha"))
        self.assertEqual(cg._normalize_sha_argument(SHA_A.upper(), "source_sha"), SHA_A)
        with self.assertRaises(ValueError):
            cg._normalize_sha_argument("bad", "source_sha")
        with self.assertRaises(ValueError):
            cg._normalize_sha_argument(123, "source_sha")
        self.assertEqual(cg._extract_sha_from_mapping(None), (None, None))
        self.assertEqual(cg._extract_sha_from_mapping([]), (None, None))
        self.assertEqual(cg._extract_sha_from_mapping({"git-sha": SHA_A}), (SHA_A, None))
        self.assertEqual(cg._extract_sha_from_mapping({"source_sha": "  "}), (None, None))
        self.assertEqual(cg._extract_sha_from_mapping({"sha": None}), (None, None))
        sha, err = cg._extract_sha_from_mapping({"sha": "bad"})
        self.assertIsNone(sha)
        self.assertIn("invalid SHA metadata", err or "")
        sha, err = cg._extract_sha_from_mapping({"source_sha": SHA_A, "commit_sha": SHA_B})
        self.assertIsNone(sha)
        self.assertIn("conflicting SHA metadata", err or "")

    def test_metric_helpers_and_aggregation_branches(self) -> None:
        self.assertEqual(cg._metric_unknown("NOT_RUN")["status"], "NOT_RUN")
        self.assertEqual(cg._metric_unknown("garbage")["status"], "UNKNOWN")
        na = cg._metric_not_applicable()
        self.assertEqual((na["status"], na["numerator"], na["denominator"]), ("NOT_APPLICABLE", 0, 0))
        self.assertEqual(cg._metric_value(True, 2)["status"], "UNKNOWN")
        self.assertEqual(cg._metric_value(3, 2)["status"], "UNKNOWN")
        self.assertEqual(cg._metric_value(-1, 2)["status"], "UNKNOWN")
        self.assertEqual(cg._metric_value(0, 0)["status"], "NOT_APPLICABLE")
        self.assertEqual(cg._metric_value(0, 0, status="UNKNOWN")["status"], "UNKNOWN")
        self.assertEqual(cg._metric_value(1, 2, status="PARTIAL")["status"], "PARTIAL")
        self.assertEqual(cg._metric_value(1, 2, status="bogus")["status"], "VALUE")

        line_fc = cg.FileCoverage(path="a.py")
        self.assertEqual(cg._file_line_metric(line_fc)["status"], "UNKNOWN")
        line_fc.line_detail = True
        self.assertEqual(cg._file_line_metric(line_fc)["status"], "NOT_APPLICABLE")
        line_fc.line_detail = False
        line_fc.line_covered_fallback = 1
        line_fc.line_total_fallback = 0
        self.assertEqual(cg._file_line_metric(line_fc)["status"], "NOT_APPLICABLE")
        line_fc.line_total_fallback = 2
        self.assertEqual(cg._file_line_metric(line_fc)["percentage"], 50.0)

        parsed = cg.ParsedReport(format=cg.FORMAT_COVERAGE_PY, tool_name="coverage.py")
        branch_fc = cg.FileCoverage(path="a.py")
        self.assertEqual(cg._file_branch_metric(branch_fc, parsed)["status"], "UNKNOWN")
        parsed.branch_measured = True
        self.assertEqual(cg._file_branch_metric(branch_fc, parsed)["status"], "UNKNOWN")
        branch_fc.branch_covered = 0
        branch_fc.branch_total = 0
        self.assertEqual(cg._file_branch_metric(branch_fc, parsed)["status"], "NOT_APPLICABLE")
        branch_fc.branch_covered = 1
        branch_fc.branch_total = 2
        self.assertEqual(cg._file_branch_metric(branch_fc, parsed)["percentage"], 50.0)

        func_fc = cg.FileCoverage(path="a.py")
        self.assertEqual(cg._file_function_metric(func_fc, parsed)["status"], "UNKNOWN")
        parsed.function_measured = True
        self.assertEqual(cg._file_function_metric(func_fc, parsed)["status"], "UNKNOWN")
        func_fc.function_covered = 0
        func_fc.function_total = 0
        self.assertEqual(cg._file_function_metric(func_fc, parsed)["status"], "NOT_APPLICABLE")
        func_fc.function_unknown = 1
        self.assertEqual(cg._file_function_metric(func_fc, parsed)["status"], "UNKNOWN")
        func_fc.function_covered = 1
        func_fc.function_total = 2
        self.assertEqual(cg._file_function_metric(func_fc, parsed)["status"], "PARTIAL")
        func_fc.function_unknown = 0
        self.assertEqual(cg._file_function_metric(func_fc, parsed)["status"], "VALUE")

        # Aggregation with mixed known/unknown files and fallback totals.
        parsed2 = cg.ParsedReport(format=cg.FORMAT_COVERAGE_PY, tool_name="coverage.py")
        parsed2.files["known.py"] = cg.FileCoverage(
            path="known.py",
            line_detail=True,
            executed_lines={1, 2},
            missing_lines={3},
            branch_covered=1,
            branch_total=2,
            function_covered=1,
            function_total=2,
        )
        parsed2.files["unknown.py"] = cg.FileCoverage(path="unknown.py")
        parsed2.branch_measured = True
        parsed2.function_measured = True
        metrics = cg.aggregate_metrics(parsed2)
        self.assertEqual(metrics["line"]["status"], "PARTIAL")
        self.assertEqual(metrics["branch"]["status"], "PARTIAL")
        self.assertEqual(metrics["function"]["status"], "PARTIAL")

        # Invalid fallback counts / zero totals / no branch pairs.
        parsed3 = cg.ParsedReport(
            format=cg.FORMAT_COVERAGE_PY,
            tool_name="coverage.py",
            branch_measured=True,
            function_measured=True,
        )
        parsed3.files["bad.py"] = cg.FileCoverage(
            path="bad.py",
            line_covered_fallback=5,
            line_total_fallback=2,
            branch_covered=5,
            branch_total=2,
            function_covered=5,
            function_total=2,
        )
        metrics3 = cg.aggregate_metrics(parsed3)
        self.assertEqual(metrics3["line"]["status"], "UNKNOWN")
        self.assertEqual(metrics3["branch"]["status"], "UNKNOWN")
        self.assertEqual(metrics3["function"]["status"], "UNKNOWN")

        parsed4 = cg.ParsedReport(
            format=cg.FORMAT_COVERAGE_PY,
            tool_name="coverage.py",
            branch_measured=True,
            function_measured=True,
            fallback_lines=(2, 4),
            fallback_branches=(1, 0),
            fallback_functions=(0, 0),
        )
        metrics4 = cg.aggregate_metrics(parsed4)
        self.assertEqual(metrics4["line"]["status"], "VALUE")
        self.assertEqual(metrics4["line"]["percentage"], 50.0)
        self.assertEqual(metrics4["branch"]["status"], "NOT_APPLICABLE")
        self.assertEqual(metrics4["function"]["status"], "NOT_APPLICABLE")

        parsed5 = cg.ParsedReport(
            format=cg.FORMAT_COVERAGE_PY,
            tool_name="coverage.py",
            branch_measured=True,
            function_measured=True,
            fallback_lines=(0, 0),
        )
        parsed5.files["zero.py"] = cg.FileCoverage(
            path="zero.py",
            line_detail=True,
            branch_covered=0,
            branch_total=0,
            function_covered=0,
            function_total=0,
            function_unknown=1,
        )
        metrics5 = cg.aggregate_metrics(parsed5)
        self.assertEqual(metrics5["line"]["status"], "NOT_APPLICABLE")
        self.assertEqual(metrics5["branch"]["status"], "NOT_APPLICABLE")
        self.assertEqual(metrics5["function"]["status"], "UNKNOWN")

        parsed6 = cg.ParsedReport(
            format=cg.FORMAT_COVERAGE_PY,
            tool_name="coverage.py",
            branch_measured=True,
            function_measured=True,
            fallback_functions=(3, 4),
        )
        parsed6.files["unknown_branch.py"] = cg.FileCoverage(
            path="unknown_branch.py", branch_covered=0, branch_total=0
        )
        metrics6 = cg.aggregate_metrics(parsed6)
        self.assertEqual(metrics6["branch"]["status"], "NOT_APPLICABLE")
        self.assertEqual(metrics6["function"]["status"], "VALUE")
        self.assertEqual(metrics6["function"]["percentage"], 75.0)


class ReportParserTests(unittest.TestCase):
    def test_decode_and_load_json_source_errors(self) -> None:
        self.assertEqual(cg._decode_source(b"\xef\xbb\xbfhello"), "hello")
        with self.assertRaises(cg.ReportFormatError):
            cg._decode_source(b"\xff\xfe")
        with self.assertRaises(cg.CoverageGovernanceError):
            cg._decode_source(Path("/nonexistent/coverage-report.json"))
        self.assertEqual(cg._load_json_source({"a": 1}), {"a": 1})
        with self.assertRaises(cg.ReportFormatError):
            cg._load_json_source("{bad json")
        with self.assertRaises(cg.ReportFormatError):
            cg._load_json_source("[]")

    def test_coverage_py_json_edge_branches(self) -> None:
        with self.assertRaises(cg.ReportFormatError):
            cg.parse_coverage_py_json({"files": []})
        with self.assertRaises(cg.ReportFormatError):
            cg.parse_coverage_py_json({"files": {"a.py": {"unrelated": 1}}})
        with self.assertRaises(cg.ReportFormatError):
            cg.parse_coverage_py_json({})

        parsed = cg.parse_coverage_py_json(
            {
                "meta": {"format": 3, "version": "7.10.7", "branch_coverage": True},
                "files": {
                    "src/not_map.py": "broken",
                    "src/good.py": {
                        "executed_lines": [1, 2, 2],
                        "missing_lines": [2, 3],
                        "excluded_lines": [4],
                        "summary": {
                            "covered_lines": 99,
                            "num_statements": 99,
                            "excluded_lines": 0,
                        },
                    },
                    "": {"executed_lines": [1]},
                    "./src/good.py": {"executed_lines": [9]},
                    "src/incomplete.py": {"executed_lines": [1]},
                    "src/fallback.py": {
                        "summary": {"covered_lines": 1, "num_statements": 2, "excluded_lines": 2}
                    },
                    "src/badbranch.py": {
                        "executed_lines": [1],
                        "missing_lines": [],
                        "summary": {"covered_branches": 5, "num_branches": 2},
                    },
                    "src/branchlist.py": {
                        "executed_lines": [1],
                        "missing_lines": [],
                        "executed_branches": [[1, 2]],
                        "missing_branches": [[1, 3]],
                    },
                },
                "totals": {
                    "covered_lines": 4,
                    "num_statements": 5,
                    "covered_branches": 2,
                    "num_branches": 3,
                },
            }
        )
        self.assertEqual(parsed.metadata["format_version"], 3)
        self.assertTrue(parsed.branch_measured)
        self.assertIn("src/not_map.py", parsed.files)
        self.assertEqual(parsed.files["src/good.py"].executed_lines, {1, 2})
        self.assertEqual(parsed.files["src/good.py"].missing_lines, {3})
        self.assertEqual(parsed.files["src/fallback.py"].excluded_count_fallback, 2)
        self.assertTrue(any("both executed_lines and missing_lines" in d for d in parsed.diagnostics))
        self.assertTrue(any("summary line counts" in d for d in parsed.diagnostics))
        self.assertTrue(any("excluded_lines list length" in d for d in parsed.diagnostics))
        self.assertTrue(any("incomplete" in d for d in parsed.diagnostics))
        self.assertTrue(any("invalid branch summary counts" in d for d in parsed.diagnostics))
        self.assertTrue(any("empty file path" in d for d in parsed.diagnostics))
        self.assertTrue(any("duplicate normalized path" in d for d in parsed.diagnostics))
        self.assertTrue(any("non-object" in d or "not an object" in d for d in parsed.diagnostics))
        self.assertEqual(parsed.fallback_lines, (4, 5))
        self.assertEqual(parsed.fallback_branches, (2, 3))

        parsed_unmeasured = cg.parse_coverage_py_json(
            _py_report(
                {"src/a.py": _py_file([1], [2])},
                branch_coverage=False,
                timestamp=1234567890,
                source_sha=SHA_A,
            )
        )
        self.assertFalse(parsed_unmeasured.branch_measured)
        self.assertTrue(any("branch_coverage is false" in d for d in parsed_unmeasured.diagnostics))
        self.assertEqual(parsed_unmeasured.timestamp_source, "report_metadata")

        parsed_missing_branch_meta = cg.parse_coverage_py_json(
            {
                "files": {
                    "src/a.py": {
                        "executed_lines": [1, 2],
                        "missing_lines": [3],
                        "executed_branches": [],
                        "missing_branches": [],
                    }
                },
                "meta": {},
            }
        )
        self.assertFalse(parsed_missing_branch_meta.branch_measured)
        self.assertTrue(
            any("branch fields are empty" in d for d in parsed_missing_branch_meta.diagnostics)
        )

        # Branch data present despite meta.branch_coverage=false.
        no_branch_meta = {
            "files": {
                "src/a.py": {
                    "executed_lines": [1],
                    "missing_lines": [],
                    "executed_branches": [[1, 2]],
                    "missing_branches": [[1, 3]],
                }
            },
            "meta": {"branch_coverage": False},
        }
        parsed_branch_despite_meta = cg.parse_coverage_py_json(no_branch_meta)
        self.assertTrue(parsed_branch_despite_meta.branch_measured)
        self.assertTrue(
            any("despite meta.branch_coverage=false" in d for d in parsed_branch_despite_meta.diagnostics)
        )

        # Conflicting/invalid SHA metadata paths.
        conflict = _py_report(
            {"src/a.py": _py_file([1], [])}, source_sha=SHA_A, top_sha=SHA_B
        )
        parsed_conflict = cg.parse_coverage_py_json(conflict)
        self.assertIsNone(parsed_conflict.report_source_sha)
        self.assertIn("conflicting SHA metadata", parsed_conflict.report_source_sha_error or "")
        bad_meta = _py_report({"src/a.py": _py_file([1], [])}, source_sha="bad")
        parsed_bad = cg.parse_coverage_py_json(bad_meta)
        self.assertIsNone(parsed_bad.report_source_sha)
        self.assertIn("invalid SHA metadata", parsed_bad.report_source_sha_error or "")
        valid_top = _py_report({"src/a.py": _py_file([1], [])}, top_sha=SHA_B.upper())
        parsed_top = cg.parse_coverage_py_json(valid_top)
        self.assertEqual(parsed_top.report_source_sha, SHA_B)

    def test_cobertura_conditions_methods_and_fallback_xml(self) -> None:
        xml = """
        <!-- TEST FIXTURE ONLY -->
        <coverage xmlns:ext="urn:test" ext:version="1.2" timestamp="2026-12-23T10:00:00Z"
                  source_sha="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
                  lines-covered="1" lines-valid="9" branches-covered="0" branches-valid="9">
          <packages><package name="p"><classes>
            <class name="C" filename="src/x.py">
              <methods>
                <method name="m1" signature="()" hits="1"/>
                <method name="m2" signature="()" line-rate="0.5"/>
                <method name="m3" signature="()"><lines><line number="5" hits="0"/></lines></method>
                <method name="m4" signature="()"><lines><line number="5" hits="1"/></lines></method>
                <method name="m5" signature="()"/>
                <method name="m1" signature="()" hits="0"/>
              </methods>
              <lines>
                <line number="1" hits="1" condition-coverage="50% (1/2)" branch="true"/>
                <line number="2" hits="0" condition-coverage="0% (0/2)"/>
                <line number="3" hits="bad"/>
                <line number="0" hits="1"/>
                <line number="1" hits="2" condition-coverage="100% (2/2)"/>
              </lines>
            </class>
            <class name="Empty" filename="src/empty.py"><lines/></class>
            <class name="NoFile"><lines/></class>
          </classes></package></packages>
        </coverage>
        """
        parsed = cg.parse_cobertura_xml(xml)
        self.assertEqual(parsed.tool_version, "1.2")
        self.assertEqual(parsed.report_source_sha, SHA_A)
        self.assertEqual(parsed.files["src/x.py"].executed_lines, {1, 5})
        self.assertEqual(parsed.files["src/x.py"].missing_lines, {2, 3})
        self.assertEqual(parsed.files["src/x.py"].branch_covered, 1)
        self.assertEqual(parsed.files["src/x.py"].branch_total, 4)
        self.assertEqual(parsed.files["src/x.py"].function_covered, 2)
        self.assertEqual(parsed.files["src/x.py"].function_total, 4)
        self.assertEqual(parsed.files["src/x.py"].function_unknown, 1)
        self.assertIn("src/empty.py", parsed.files)
        self.assertTrue(any("missing/invalid hits" in d for d in parsed.diagnostics))
        self.assertTrue(any("invalid Cobertura line number" in d for d in parsed.diagnostics))
        self.assertTrue(any("conflicting condition-coverage" in d for d in parsed.diagnostics))
        self.assertTrue(any("without filename skipped" in d for d in parsed.diagnostics))
        self.assertTrue(any("no <line> elements" in d for d in parsed.diagnostics))
        no_methods = cg.parse_cobertura_xml(
            "<coverage><packages><package><classes>"
            "<class filename='src/nm.py'><lines><line number='1' hits='1'/></lines></class>"
            "</classes></package></packages></coverage>"
        )
        self.assertTrue(any("no method data" in d for d in no_methods.diagnostics))
        self.assertTrue(any("disagree with line condition-coverage" in d for d in parsed.diagnostics))
        self.assertTrue(any("disagree with <line> elements" in d for d in parsed.diagnostics))

        # Fallback root branch counts, root line fallback, line-rate-only diagnostic.
        xml_fallback = """
        <coverage version="1.0" line-rate="0.5" branches-covered="2" branches-valid="3">
          <packages><package name="p"><classes>
            <class name="C" filename="src/y.py"><lines/></class>
          </classes></package></packages>
        </coverage>
        """
        fallback = cg.parse_cobertura_xml(xml_fallback)
        self.assertEqual(fallback.branch_measured, True)
        self.assertEqual(fallback.fallback_branches, (2, 3))
        self.assertIsNone(fallback.fallback_lines)
        self.assertTrue(any("line-rate but no line counts" in d for d in fallback.diagnostics))

        # Branch flag / missing counts -> branch UNKNOWN; no class -> no data.
        xml_unknown_branch = """
        <coverage version="1" branch-rate="0.5">
          <packages><package name="p"><classes>
            <class name="C" filename="src/z.py"><lines>
              <line number="1" hits="1" branch="true"/>
              <line number="2" hits="0"/>
            </lines></class>
          </classes></package></packages>
        </coverage>
        """
        unknown = cg.parse_cobertura_xml(xml_unknown_branch)
        self.assertTrue(unknown.branch_measured)
        self.assertIsNotNone(unknown.branch_unknown_reason)
        self.assertTrue(any("no branch data" in d or "no usable branch counts" in d for d in unknown.diagnostics))
        self.assertEqual(cg.aggregate_metrics(unknown)["branch"]["status"], "UNKNOWN")

        xml_root_lines_only = """
        <coverage lines-covered="2" lines-valid="4">
          <packages><package name="p"><classes>
            <class name="C" filename="src/root.py"><lines/></class>
          </classes></package></packages>
        </coverage>
        """
        root_lines = cg.parse_cobertura_xml(xml_root_lines_only)
        self.assertEqual(root_lines.fallback_lines, (2, 4))
        self.assertFalse(root_lines.branch_measured)

        with self.assertRaises(cg.ReportFormatError):
            cg.parse_cobertura_xml("<not-xml")
        with self.assertRaises(cg.ReportFormatError):
            cg.parse_cobertura_xml("<report></report>")
        with self.assertRaises(cg.ReportFormatError):
            cg.parse_cobertura_xml("")

    def test_cobertura_xml_fallback_parser_and_helpers(self) -> None:
        node = cg._XmlNode("tag", {"a": 1, "b": None})
        self.assertEqual(node.attrib, {"a": "1", "b": ""})
        node2 = cg._XmlNode("child", [("x", "y")])
        node.children.append(node2)
        self.assertEqual(list(iter(node)), [node2])
        self.assertEqual([n.tag for n in node.iter()], ["tag", "child"])
        self.assertEqual(cg._local_tag("{urn:x}tag"), "tag")
        self.assertEqual(cg._local_tag("ext:tag"), "tag")
        self.assertEqual(cg._local_tag("plain"), "plain")
        self.assertEqual(cg._parse_condition_coverage("50% (1/2)"), (1, 2))
        self.assertIsNone(cg._parse_condition_coverage(None))
        self.assertIsNone(cg._parse_condition_coverage("none"))
        self.assertIsNone(cg._parse_condition_coverage("x (5/2)"))
        self.assertAlmostEqual(cg._parse_rate("85"), 0.85)
        self.assertAlmostEqual(cg._parse_rate("0.75"), 0.75)
        self.assertIsNone(cg._parse_rate(None))
        self.assertIsNone(cg._parse_rate("bad"))

        with mock.patch.object(cg.ET, "fromstring", side_effect=ImportError("no xml")):
            parsed = cg.parse_cobertura_xml(
                "<coverage version='1'><packages><package><classes>"
                "<class filename='src/fallback.py'><lines>"
                "<line number='1' hits='1'/>"
                "</lines></class></classes></package></packages></coverage>"
            )
            self.assertEqual(parsed.files["src/fallback.py"].executed_lines, {1})
        with mock.patch.object(cg.ET, "fromstring", side_effect=ImportError("no xml")):
            with self.assertRaises(cg.ReportFormatError):
                cg.parse_cobertura_xml("")
        # Direct fallback parser end-tag matching / mismatch behavior.
        fallback = cg._parse_xml_tree_fallback("<a><b></b></a>")
        self.assertEqual(len(fallback.children), 1)
        with self.assertRaises(cg.ReportFormatError):
            cg._parse_xml_tree_fallback("<!-- comment only -->")
        with mock.patch.object(cg.ET, "fromstring", side_effect=ImportError("no xml")):
            self.assertEqual(cg._parse_xml_tree("<a/>").tag, "a")

    def test_lcov_parser_rich_edges(self) -> None:
        lcov = """
        # LCOV version: 2.0.test
        # timestamp: 2026-12-23T10:00:00Z
        # source_sha: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
        TN:test-a
        TN:
        SF:src/a.py
        DA:1,2
        DA:2,0
        DA:bad
        DA:0,1
        DA:3
        LF:2
        LH:1
        BRDA:1,0,0,1
        BRDA:1,0,1,-
        BRDA:2,0,0,
        BRDA:bad,0,0,1
        BRDA:3,0,0
        BRF:3
        BRH:1
        FN:1,foo
        FN:2,bar,baz
        FN:
        FNDA:1,foo
        FNDA:0,bar,baz
        FNDA:bad,foo
        FNDA:1,
        FNF:2
        FNH:1
        unknown:stuff
        VER:1
        end_of_record
        SF:src/b.py
        DA:1,0
        LF:5
        LH:5
        BRF:10
        BRH:0
        FNF:4
        FNH:4
        end_of_record
        SF:src/c.py
        LF:2
        LH:2
        BRF:3
        BRH:2
        FNF:1
        FNH:1
        end_of_record
        SF:src/a.py
        DA:4,1
        LF:9
        LH:9
        BRF:9
        BRH:9
        FNF:9
        FNH:9
        end_of_record
        SF:src/invalid_lh.py
        LF:2
        LH:5
        end_of_record
        SF:src/invalid_brh.py
        DA:1,1
        BRF:2
        BRH:5
        end_of_record
        SF:src/invalid_fnh.py
        FNF:1
        FNH:2
        end_of_record
        SF:src/incomplete.py
        LF:1
        BRF:1
        FNF:1
        end_of_record
        SF:
        end_of_record
        malformed line without colon
        DA:1,1
        SF:src/unclosed.py
        DA:5,1
        SF:src/outside.py
        LF:bad
        LH:bad
        BRF:bad
        BRH:bad
        FNF:bad
        FNH:bad
        LF:-1
        LH:-1
        BRF:-1
        BRH:-1
        FNF:-1
        FNH:-1
        DA:1
        BRDA:1,0
        FN:
        FNDA:1
        """
        parsed = cg.parse_lcov(lcov)
        self.assertEqual(parsed.tool_version, "2.0.test")
        self.assertEqual(parsed.report_source_sha, SHA_A)
        self.assertEqual(parsed.metadata["test_names"], ["test-a"])
        self.assertEqual(parsed.files["src/a.py"].executed_lines, {1, 4})
        self.assertEqual(parsed.files["src/a.py"].missing_lines, {2})
        self.assertEqual(parsed.files["src/a.py"].branch_covered, 1)
        self.assertEqual(parsed.files["src/a.py"].branch_total, 3)
        self.assertEqual(parsed.files["src/a.py"].function_covered, 1)
        self.assertEqual(parsed.files["src/a.py"].function_total, 2)
        self.assertEqual(parsed.files["src/c.py"].line_covered_fallback, 2)
        self.assertEqual(parsed.files["src/c.py"].branch_covered, 2)
        self.assertEqual(parsed.files["src/invalid_lh.py"].line_covered_fallback is None, True)
        self.assertEqual(parsed.files["src/invalid_brh.py"].branch_covered is None, True)
        self.assertEqual(parsed.files["src/invalid_fnh.py"].function_covered is None, True)
        self.assertTrue(any("repeated SF record" in d for d in parsed.diagnostics))
        self.assertTrue(any("missing end_of_record" in d for d in parsed.diagnostics))
        self.assertTrue(any("malformed" in d for d in parsed.diagnostics))
        self.assertTrue(any("LF=" in d for d in parsed.diagnostics))
        self.assertTrue(any("LH exceeds LF" in d for d in parsed.diagnostics))
        self.assertTrue(any("BRH exceeds BRF" in d for d in parsed.diagnostics))
        self.assertTrue(any("FNH exceeds FNF" in d for d in parsed.diagnostics))
        self.assertTrue(any("incomplete" in d for d in parsed.diagnostics))
        self.assertTrue(any("outside SF" in d for d in parsed.diagnostics))
        self.assertTrue(any("empty path ignored" in d for d in parsed.diagnostics))

        # Minimal LCOV without branch/function metadata.
        minimal = cg.parse_lcov("SF:src/min.py\nDA:1,1\nDA:2,0\nend_of_record\n")
        self.assertFalse(minimal.branch_measured)
        self.assertFalse(minimal.function_measured)
        self.assertEqual(minimal.files["src/min.py"].executed_lines, {1})

        # Metadata error/conflict paths and tool_version alias.
        invalid_meta = cg.parse_lcov(
            "# tool_version: 9.9\n# timestamp: bad\n# source_sha: bad\nSF:src/m.py\nDA:1,1\n"
        )
        self.assertEqual(invalid_meta.tool_version, "9.9")
        self.assertIsNone(invalid_meta.report_source_sha)
        self.assertIn("invalid SHA metadata", invalid_meta.report_source_sha_error or "")
        self.assertIsNone(invalid_meta.report_timestamp)
        conflict_meta = cg.parse_lcov(
            f"# source_sha: {SHA_A}\n# commit_sha: {SHA_B}\nSF:src/m.py\nDA:1,1\n"
        )
        self.assertIsNone(conflict_meta.report_source_sha)
        self.assertIn("conflicting SHA metadata", conflict_meta.report_source_sha_error or "")
        # Lines present but LF/LH disagree, BRDA present but BRF/BRH disagree, FN/FNDA disagreement.
        mismatch = cg.parse_lcov(
            "SF:src/mm.py\nDA:1,1\nLF:5\nLH:5\nBRDA:1,0,0,1\nBRF:5\nBRH:5\n"
            "FN:1,f\nFNDA:1,f\nFNF:5\nFNH:5\nend_of_record\n"
        )
        self.assertTrue(any("LF=5" in d for d in mismatch.diagnostics))
        self.assertTrue(any("BRF=5" in d for d in mismatch.diagnostics))
        self.assertTrue(any("BRH=5" in d for d in mismatch.diagnostics))
        self.assertTrue(any("FNF=5" in d for d in mismatch.diagnostics))
        # Summary-only repeated SF conflict and function name variants.
        repeated = cg.parse_lcov(
            "SF:src/sum.py\nLF:2\nLH:1\nFNDA:1,g\nFNF:1\nFNH:1\nend_of_record\n"
            "SF:src/sum.py\nLF:3\nLH:1\nFNDA:1,g\nFNF:1\nFNH:1\nend_of_record\n"
        )
        self.assertTrue(any("conflicting summary-only LF/LH" in d for d in repeated.diagnostics))
        self.assertTrue(
            any("line coverage UNKNOWN" in d for d in cg.parse_lcov("SF:src/nodata.py\nend_of_record\n").diagnostics)
        )
        self.assertTrue(
            any(
                "BRF/BRH incomplete" in d
                for d in cg.parse_lcov(
                    "SF:src/b1.py\nBRDA:1,0,0,1\nend_of_record\n"
                    "SF:src/b2.py\nBRF:1\nend_of_record\n"
                ).diagnostics
            )
        )
        self.assertTrue(
            any(
                "FNF/FNH incomplete" in d
                for d in cg.parse_lcov(
                    "SF:src/f1.py\nFNDA:1,f\nend_of_record\n"
                    "SF:src/f2.py\nFNF:1\nend_of_record\n"
                ).diagnostics
            )
        )

    def test_format_detection_parse_report_and_mtime(self) -> None:
        self.assertIsNone(cg._normalize_format_hint(None))
        self.assertIsNone(cg._normalize_format_hint(""))
        self.assertIsNone(cg._normalize_format_hint("auto"))
        for alias, expected in (
            ("coverage.py-json", cg.FORMAT_COVERAGE_PY),
            ("coverage.py", cg.FORMAT_COVERAGE_PY),
            ("coveragepy", cg.FORMAT_COVERAGE_PY),
            ("json", cg.FORMAT_COVERAGE_PY),
            ("cobertura-xml", cg.FORMAT_COBERTURA),
            ("cobertura", cg.FORMAT_COBERTURA),
            ("xml", cg.FORMAT_COBERTURA),
            ("lcov", cg.FORMAT_LCOV),
            ("LCOV", cg.FORMAT_LCOV),
        ):
            self.assertEqual(cg._normalize_format_hint(alias), expected)
        with self.assertRaises(ValueError):
            cg._normalize_format_hint("unknown")
        self.assertEqual(cg.detect_report_format("{ }"), cg.FORMAT_COVERAGE_PY)
        self.assertEqual(cg.detect_report_format(b" <coverage/>"), cg.FORMAT_COBERTURA)
        self.assertEqual(cg.detect_report_format("TN:x\nSF:a.py\n"), cg.FORMAT_LCOV)
        with self.assertRaises(cg.ReportFormatError):
            cg.detect_report_format("plain text")
        self.assertEqual(
            cg.parse_report_bytes('{"files": {"a.py": {"executed_lines": [1], "missing_lines": []}}}').format,
            cg.FORMAT_COVERAGE_PY,
        )
        with self.assertRaises(ValueError):
            cg.parse_report_bytes("x", format_hint="bogus")

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        # Report without timestamp gets artifact_mtime.
        report = root / "no-ts.json"
        _write_json(report, _py_report({"src/a.py": _py_file([1], [])}, timestamp=None))
        parsed = cg.parse_report(report)
        self.assertEqual(parsed.timestamp_source, "artifact_mtime")
        self.assertIsNotNone(parsed.report_timestamp)
        with self.assertRaises(cg.CoverageGovernanceError):
            cg.parse_report(root / "missing.json")

        # mtime fallback in _load_artifacts for timestamp-less valid artifacts.
        loaded, errors = cg._load_artifacts([report], None)
        self.assertEqual(errors, [])
        self.assertEqual(loaded[0].parsed.timestamp_source, "artifact_mtime")
        bad = root / "bad.json"
        bad.write_text("{broken", encoding="utf-8")
        loaded2, errors2 = cg._load_artifacts([root / "missing.json", bad], None)
        self.assertEqual(loaded2, [])
        self.assertEqual(len(errors2), 2)
        self.assertEqual(cg._timestamp_sort_key(None), 0.0)
        self.assertGreater(cg._timestamp_sort_key(dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)), 0.0)


class PolicyExclusionAndDiffTests(unittest.TestCase):
    def test_policy_validation_branches(self) -> None:
        default = cg.default_policy()
        self.assertEqual(default["profile_id"], "alphadev-backend-default")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(cg.PolicyError):
                cg.load_policy(root / "missing.json")
            bad = root / "bad.json"
            bad.write_text("{bad", encoding="utf-8")
            with self.assertRaises(cg.PolicyError):
                cg.load_policy(bad)
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy([])
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"profile_id": "  "})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"profile_id": 3})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"thresholds": []})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"thresholds": {"unknown": 1}})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"thresholds": {"regression_allowed": "yes"}})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"thresholds": {"line_minimum": True}})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"thresholds": {"line_minimum": -1}})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"thresholds": {"line_minimum": 101}})
            with self.assertRaises(cg.PolicyError):
                cg._validate_threshold_value("line_minimum", "80")
            with self.assertRaises(cg.PolicyError):
                cg._validate_threshold_value("line_minimum", 101)
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"critical": []})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"critical": {"patterns": "x"}})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"critical": {"patterns": [""]}})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"critical": {"thresholds": []}})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"critical": {"thresholds": {"unknown": 1}}})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"critical": {"thresholds": {"regression_allowed": "no"}}})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"critical": {"thresholds": {"line_minimum": 70}}})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"thresholds": {"line_minimum": 80}, "critical": {"thresholds": {"line_minimum": 70}}})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy(
                    {"thresholds": {"regression_allowed": False}, "critical": {"thresholds": {"regression_allowed": True}}}
                )
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"exclusions": []})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"exclusions": {"allowed_patterns": "x"}})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"exclusions": {"allowed_patterns": [""]}})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"exclusions": {"approved": "x"}})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"exclusions": {"approved": ["x"]}})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"exclusions": {"approved": [{"path": "", "approved_by": "x"}]}})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"exclusions": {"approved": [{"path": "a.py", "approved_by": ""}]}})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy(
                    {"exclusions": {"approved": [{"path": "a.py", "approved_by": "x", "lines": "1"}]}}
                )
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy(
                    {"exclusions": {"approved": [{"path": "a.py", "approved_by": "x", "lines": [0]}]}}
                )
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy(
                    {"exclusions": {"approved": [{"path": "a.py", "approved_by": "x", "lines": [True]}]}}
                )
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy(
                    {"exclusions": {"approved": [{"path": "a.py", "approved_by": "x", "reason": 1}]}}
                )
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"freshness": []})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"freshness": {"max_age_seconds": -1}})
            with self.assertRaises(cg.PolicyError):
                cg.normalize_policy({"freshness": {"max_age_seconds": True}})

        custom = cg.normalize_policy(
            {
                "profile_id": " custom ",
                "thresholds": {
                    "line_minimum": 70,
                    "branch_minimum": None,
                    "changed_lines_minimum": 90,
                    "regression_allowed": True,
                },
                "critical": {
                    "patterns": [" critical/** "],
                    "thresholds": {
                        "line_minimum": 75,
                        "branch_minimum": None,
                        "changed_lines_minimum": None,
                        "regression_allowed": False,
                    },
                },
                "exclusions": {
                    "allowed_patterns": [" generated/** "],
                    "approved": [
                        {
                            "path": "./src/a.py",
                            "gold": 1,
                            "approved_by": " reviewer ",
                            "lines": [3, 2, 3],
                            "reason": "generated",
                            "reference": " REF-1 ",
                        },
                        {
                            "path": "src/b.py",
                            "approved_by": "reviewer",
                            "lines": None,
                        },
                    ],
                },
                "freshness": {"max_age_seconds": 0},
            }
        )
        self.assertEqual(custom["profile_id"], "custom")
        self.assertEqual(custom["exclusions"]["allowed_patterns"], ["generated/**"])
        self.assertEqual(custom["exclusions"]["approved"][0]["lines"], [2, 3])
        self.assertEqual(custom["exclusions"]["approved"][1]["lines"], None)
        self.assertEqual(custom["freshness"]["max_age_seconds"], 0)

    def test_exclusion_evaluation_approvals_and_fallbacks(self) -> None:
        parsed = cg.ParsedReport(
            format=cg.FORMAT_COVERAGE_PY,
            tool_name="coverage.py",
            files={
                "src/gen.py": cg.FileCoverage(path="src/gen.py", excluded_lines={1, 2}),
                "src/approved.py": cg.FileCoverage(path="src/approved.py", excluded_lines={4, 5}),
                "src/partial.py": cg.FileCoverage(path="src/partial.py", excluded_lines={7, 8}),
                "src/whole.py": cg.FileCoverage(path="src/whole.py", excluded_lines={9}),
                "src/fallback.py": cg.FileCoverage(
                    path="src/fallback.py", excluded_count_fallback=3
                ),
                "src/none.py": cg.FileCoverage(path="src/none.py", excluded_count_fallback=0),
            },
        )
        policy = cg.normalize_policy(
            {
                "exclusions": {
                    "allowed_patterns": ["src/gen.py"],
                    "approved": [
                        {"path": "src/approved.py", "approved_by": "rev", "lines": [4]},
                        {"path": "src/partial.py", "approved_by": "rev", "lines": [7]},
                        {"path": "src/whole.py", "approved_by": "rev", "lines": None, "reference": "REF-9"},
                        {"path": "src/fallback.py", "approved_by": "rev", "lines": None},
                        {"path": "src/other.py", "approved_by": "rev", "lines": None},
                    ],
                }
            }
        )
        result = cg._evaluate_exclusions(parsed, policy)
        by_path = {entry["path"]: entry for entry in result["files"]}
        self.assertEqual(by_path["src/gen.py"]["status"], "AUTHORIZED")
        self.assertEqual(by_path["src/approved.py"]["status"], "UNAUTHORIZED")
        self.assertEqual(by_path["src/partial.py"]["status"], "UNAUTHORIZED")
        self.assertEqual(by_path["src/whole.py"]["status"], "AUTHORIZED")
        self.assertEqual(by_path["src/whole.py"]["approval_refs"], ["REF-9"])
        self.assertEqual(by_path["src/fallback.py"]["status"], "AUTHORIZED")
        self.assertNotIn("src/none.py", by_path)
        self.assertFalse(result["policy_authorized"])
        violations = {entry["path"]: entry for entry in result["violations"]}
        self.assertEqual(violations["src/approved.py"]["lines"], [5])
        self.assertEqual(violations["src/partial.py"]["lines"], [8])
        self.assertEqual(violations["src/approved.py"]["count"], 1)

        # Fallback count violation path (no lines list).
        parsed_fallback = cg.ParsedReport(
            format=cg.FORMAT_COVERAGE_PY,
            tool_name="coverage.py",
            files={"src/fb.py": cg.FileCoverage(path="src/fb.py", excluded_count_fallback=2)},
        )
        res2 = cg._evaluate_exclusions(parsed_fallback, cg.default_policy())
        self.assertEqual(res2["violations"][0]["count"], 2)
        self.assertEqual(res2["violations"][0]["lines"], [])
        self.assertTrue(res2["policy_authorized"] is False)

    def test_unified_diff_parser_quoting_and_markers(self) -> None:
        self.assertEqual(cg._unquote_diff_path('"a\\tb.py"'), "a\tb.py")
        self.assertEqual(cg._unquote_diff_path('"a\\"b.py"'), 'a"b.py')
        self.assertEqual(cg._unquote_diff_path("plain.py"), "plain.py")
        self.assertEqual(cg._unquote_diff_path('"unterminated'), '"unterminated')
        diff = "\n".join(
            [
                "diff --git a/src/new.py b/src/new.py",
                "--- /dev/null",
                "+++ b/src/new.py",
                "@@ -0,0 +1,2 @@",
                "+one",
                "+two",
                "diff --git a/src/q.py b/src/q.py",
                "--- a/src/q.py",
                '+++ "b/src/q\\tfile.py"\t2026-01-01',
                "@@ -1 +1,2 @@",
                "-old",
                "+new",
                " context",
                "diff --git a/src/deleted.py b/src/deleted.py",
                "--- a/src/deleted.py",
                "+++ /dev/null",
                "@@ -1,2 +0,0 @@",
                "-gone",
                "-gone2",
                "diff --git a/src/misc.py b/src/misc.py",
                "--- a/src/misc.py",
                "+++ b/src/misc.py",
                "@@ -1,2 +1,2 @@",
                "\\ No newline at end of file",
                "-x",
                "+y",
                "z sudden non-diff line",
                "+ignored",
            ]
        )
        changes = cg.parse_unified_diff(diff)
        self.assertEqual(changes["src/new.py"], [1, 2])
        self.assertEqual(changes["src/q\tfile.py"], [1])
        self.assertNotIn("src/deleted.py", changes)
        self.assertEqual(changes["src/misc.py"], [1])
        self.assertEqual(cg.parse_unified_diff(""), {})

    def test_git_helpers_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            base = _make_repo(repo, {"a.py": "one\ntwo\n"})
            cand = _commit_files(repo, {"a.py": "one\nchanged\n", "b.py": "new\n"}, "candidate")
            changed = cg.git_changed_lines(repo, base, cand)
            self.assertEqual(changed, {"a.py": [2], "b.py": [1]})
            with self.assertRaises(cg.CoverageGovernanceError):
                cg.git_changed_lines(root / "missing", base, cand)
            with self.assertRaises(cg.CoverageGovernanceError):
                cg.git_changed_lines(repo, "bad", cand)
            with self.assertRaises(cg.CoverageGovernanceError):
                cg.git_changed_lines(repo, base, "0" * 40)
            with self.assertRaises(cg.CoverageGovernanceError):
                cg.git_changed_lines(repo, "0" * 40, cand)
            with mock.patch.object(cg, "_run_git", return_value=(1, "", "diff failed")):
                with self.assertRaises(cg.CoverageGovernanceError):
                    cg.git_changed_lines(repo, base, cand)
            with mock.patch.object(cg.subprocess, "run", side_effect=OSError("exec fail")):
                with self.assertRaises(cg.CoverageGovernanceError):
                    cg._run_git(repo, ["status"])
            with mock.patch.object(
                cg.subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 1)
            ):
                with self.assertRaises(cg.CoverageGovernanceError):
                    cg._run_git(repo, ["status"])

            files = {
                "src/a.py": cg.FileCoverage(path="src/a.py", line_detail=True, executed_lines={1}),
                "x/a.py": cg.FileCoverage(path="x/a.py", line_detail=True, executed_lines={2}),
            }
            self.assertEqual(cg._lookup_report_file(files, "src/a.py")[0], "src/a.py")
            self.assertIsNone(cg._lookup_report_file(files, "missing.py")[0])
            abs_lookup, fc = cg._lookup_report_file(
                {"src/a.py": files["src/a.py"]}, f"{repo}/src/a.py", repo
            )
            self.assertEqual(abs_lookup, "src/a.py")
            self.assertIsNotNone(fc)
            self.assertEqual(cg._lookup_report_file(files, "a.py")[0], None)
            suffix_files = {"src/only.py": cg.FileCoverage(path="src/only.py")}
            self.assertEqual(cg._lookup_report_file(suffix_files, "only.py")[0], "src/only.py")

            listed, err = cg._git_list_files(repo, cand)
            self.assertIsNone(err)
            self.assertIn("a.py", listed or [])
            self.assertIsNone(cg._git_list_files(repo, "bad")[0])
            listed_missing, err_missing = cg._git_list_files(repo, "0" * 40)
            self.assertIsNone(listed_missing)
            self.assertIsNotNone(err_missing)

    def test_changed_lines_and_baseline_edge_cases(self) -> None:
        self.assertEqual(
            cg._changed_file_entry("a.py", 1, "VALUE", 1, 2)["percentage"], 50.0
        )
        na = cg._changed_file_entry("a.py", 1, "VALUE", 0, 0)
        self.assertEqual(na["status"], "NOT_APPLICABLE")
        self.assertEqual(na["reason"], "no_executable_changed_lines")
        na_custom = cg._changed_file_entry("a.py", 1, "VALUE", 0, 0, reason="custom")
        self.assertEqual(na_custom["reason"], "custom")
        invalid = cg._changed_file_entry("a.py", 1, "VALUE", 3, 2)
        self.assertEqual(invalid["status"], "UNKNOWN")
        self.assertEqual(invalid["reason"], "invalid_changed_line_counts")
        unknown = cg._changed_file_entry("a.py", 1, "UNKNOWN", reason="missing")
        self.assertEqual(unknown["status"], "UNKNOWN")
        self.assertIsNone(unknown["numerator"])

        doc_na = cg._changed_lines_doc("NOT_APPLICABLE", reason="none")
        self.assertEqual(doc_na["numerator"], 0)
        self.assertEqual(doc_na["percentage"], None)
        doc_bad = cg._changed_lines_doc("weird", reason="x")
        self.assertEqual(doc_bad["status"], "UNKNOWN")
        doc_partial = cg._changed_lines_doc("PARTIAL", numerator=1, denominator=2, source="unified_diff")
        self.assertEqual(doc_partial["status"], "PARTIAL")
        self.assertEqual(doc_partial["percentage"], 50.0)

        parsed = cg.ParsedReport(
            format=cg.FORMAT_COVERAGE_PY,
            tool_name="coverage.py",
            files={
                "src/covered.py": cg.FileCoverage(
                    path="src/covered.py", line_detail=True, executed_lines={1, 2}, missing_lines={3}
                ),
                "src/no_detail.py": cg.FileCoverage(
                    path="src/no_detail.py", line_covered_fallback=1, line_total_fallback=1
                ),
                "src/nonexec.py": cg.FileCoverage(
                    path="src/nonexec.py", line_detail=True, executed_lines={1}, missing_lines=set()
                ),
            },
        )
        self.assertEqual(
            cg.compute_changed_lines_coverage(parsed, {}, source="unified_diff")["status"],
            "NOT_APPLICABLE",
        )
        partial = cg.compute_changed_lines_coverage(
            parsed,
            {"src/covered.py": [1, 3], "src/no_detail.py": [1], "src/missing.py": [1]},
            source="unified_diff",
        )
        self.assertEqual(partial["status"], "PARTIAL")
        self.assertEqual((partial["numerator"], partial["denominator"]), (1, 2))
        self.assertEqual(
            sorted(partial["unknown_files"]), ["src/missing.py", "src/no_detail.py"]
        )
        unknown_only = cg.compute_changed_lines_coverage(
            parsed, {"src/missing.py": [1]}, source="unified_diff"
        )
        self.assertEqual(unknown_only["status"], "UNKNOWN")
        no_exec = cg.compute_changed_lines_coverage(
            parsed, {"src/nonexec.py": [9]}, source="unified_diff"
        )
        self.assertEqual(no_exec["status"], "NOT_APPLICABLE")
        # Whitespace/empty path normalized away; numeric string lines accepted.
        normalized = cg.compute_changed_lines_coverage(
            parsed, {" src/covered.py ": ["1", "3"]}, source="unified_diff"
        )
        self.assertEqual((normalized["numerator"], normalized["denominator"]), (1, 2))

        # _load_baseline_receipt errors and invalid shapes.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.assertEqual(cg._load_baseline_receipt(None), (None, None))
        valid_mapping = _valid_receipt()
        self.assertEqual(cg._load_baseline_receipt(valid_mapping)[0], valid_mapping)
        self.assertIn("invalid baseline receipt", cg._load_baseline_receipt({"a": 1})[1] or "")
        self.assertIn("cannot read baseline receipt", cg._load_baseline_receipt(root / "missing")[1] or "")
        bad_json = root / "bad.json"
        bad_json.write_text("{bad", encoding="utf-8")
        self.assertIn("invalid baseline receipt JSON", cg._load_baseline_receipt(bad_json)[1] or "")
        list_json = root / "list.json"
        list_json.write_text("[]", encoding="utf-8")
        self.assertEqual(cg._load_baseline_receipt(list_json)[1], "baseline receipt must be a JSON object")
        invalid_receipt = root / "invalid.json"
        _write_json(invalid_receipt, {"schema": "wrong"})
        self.assertIn("invalid baseline receipt:", cg._load_baseline_receipt(invalid_receipt)[1] or "")

        valid = _valid_receipt()
        summary = valid["summary"]
        baseline_cases = [
            (None, None, "no baseline receipt or baseline SHA supplied"),
            (None, SHA_2, "baseline SHA declared but no baseline receipt supplied"),
        ]
        for data, explicit, reason in baseline_cases:
            delta, reg = cg._evaluate_baseline(
                summary,
                tool_name="coverage.py",
                project_id="demo-project",
                repository_id="demo-repo",
                test_suite="unit",
                baseline_data=data,
                baseline_error=None,
                explicit_baseline_sha=explicit,
                receipt_baseline_sha=explicit,
            )
            self.assertEqual(delta["status"], "NOT_RUN")
            self.assertIn(reason, delta["reason"])
            self.assertFalse(reg)
        delta, reg = cg._evaluate_baseline(
            summary,
            tool_name="coverage.py",
            project_id="p",
            repository_id="r",
            test_suite="unit",
            baseline_data=valid,
            baseline_error="bad baseline",
            explicit_baseline_sha=None,
            receipt_baseline_sha=SHA_A,
        )
        self.assertEqual(delta["status"], "UNKNOWN")
        self.assertEqual(delta["reason"], "bad baseline")

        # Trigger each comparability reason.
        base = copy.deepcopy(valid)
        base["summary"]["unit"] = "statements"
        delta, reg = cg._evaluate_baseline(
            summary,
            tool_name="coverage.py",
            project_id="demo-project",
            repository_id="demo-repo",
            test_suite="unit",
            baseline_data=base,
            baseline_error=None,
            explicit_baseline_sha=None,
            receipt_baseline_sha=SHA_A,
        )
        self.assertEqual(delta["status"], "INCOMPARABLE")
        self.assertIn("unit", delta["reason"])
        base = copy.deepcopy(valid)
        base["source_sha"] = "bad"
        base["project_id"] = "other"
        base["repository_id"] = "other"
        base["test_suite"] = "other"
        base["tool"]["name"] = "lcov"
        base["summary"]["status"] = "UNKNOWN"
        base["summary"]["percentage"] = None
        base["summary"]["numerator"] = None
        base["summary"]["denominator"] = None
        delta, _ = cg._evaluate_baseline(
            {**summary, "status": "UNKNOWN", "percentage": None, "numerator": None, "denominator": None},
            tool_name="coverage.py",
            project_id="demo-project",
            repository_id="demo-repo",
            test_suite="unit",
            baseline_data=base,
            baseline_error=None,
            explicit_baseline_sha=SHA_B,
            receipt_baseline_sha=SHA_A,
        )
        self.assertEqual(delta["status"], "INCOMPARABLE")
        for expected in (
            "does not match baseline_sha",
            "no valid source_sha",
            "project_id mismatch",
            "repository_id mismatch",
            "test_suite mismatch",
            "tool mismatch",
            "baseline summary coverage unavailable",
            "candidate summary coverage unavailable",
            "missing numerator/denominator",
        ):
            self.assertIn(expected, delta["reason"])
        # Comparable positive/negative delta rounding and regression flag.
        base = copy.deepcopy(valid)
        base["summary"].update(
            {
                "numerator": 8,
                "denominator": 10,
                "covered": 8,
                "total": 10,
                "percentage": 80.0,
            }
        )
        base["breakouts"]["line"] = copy.deepcopy(base["summary"])
        base["breakouts"]["line"].pop("unit", None)
        candidate_summary = copy.deepcopy(summary)
        candidate_summary.update(
            {"numerator": 9, "denominator": 10, "covered": 9, "total": 10, "percentage": 90.0}
        )
        delta, reg = cg._evaluate_baseline(
            candidate_summary,
            tool_name="coverage.py",
            project_id="demo-project",
            repository_id="demo-repo",
            test_suite="unit",
            baseline_data=base,
            baseline_error=None,
            explicit_baseline_sha=SHA_A,
            receipt_baseline_sha=SHA_A,
        )
        self.assertEqual(delta["status"], "VALUE")
        self.assertEqual(delta["delta_percentage_points"], 10.0)
        self.assertFalse(reg)
        candidate_summary.update(
            {"numerator": 7, "denominator": 10, "covered": 7, "total": 10, "percentage": 70.0}
        )
        delta2, reg2 = cg._evaluate_baseline(
            candidate_summary,
            tool_name="coverage.py",
            project_id="demo-project",
            repository_id="demo-repo",
            test_suite="unit",
            baseline_data=base,
            baseline_error=None,
            explicit_baseline_sha=SHA_A,
            receipt_baseline_sha=SHA_A,
        )
        self.assertEqual(delta2["delta_percentage_points"], -10.0)
        self.assertTrue(reg2)

    def test_threshold_regression_critical_and_freshness_edges(self) -> None:
        metric = {"status": "VALUE", "percentage": 80.0}
        self.assertEqual(cg._threshold_check("c", metric, None, "x")["status"], "NOT_APPLICABLE")
        self.assertEqual(cg._threshold_check("c", metric, 80, "x")["status"], "PASS")
        self.assertEqual(cg._threshold_check("c", metric, 90, "x")["status"], "FAIL")
        self.assertEqual(
            cg._threshold_check("c", {**metric, "status": "PARTIAL"}, 80, "x")["status"],
            "PARTIAL",
        )
        self.assertEqual(
            cg._threshold_check("c", {**metric, "status": "PARTIAL"}, 90, "x")["status"],
            "FAIL",
        )
        self.assertEqual(
            cg._threshold_check("c", {"status": "NOT_APPLICABLE"}, 80, "x")["status"],
            "NOT_APPLICABLE",
        )
        self.assertEqual(
            cg._threshold_check("c", {"status": "NOT_RUN"}, 80, "x")["status"], "NOT_RUN"
        )
        self.assertEqual(
            cg._threshold_check("c", {"status": "UNKNOWN"}, 80, "x")["status"], "UNKNOWN"
        )
        self.assertEqual(
            cg._threshold_check("c", {"status": "VALUE", "percentage": "bad"}, 80, "x")["status"],
            "FAIL",
        )

        self.assertEqual(cg._metric_from_changed_entry(None)["status"], "NOT_RUN")
        self.assertEqual(cg._metric_from_changed_entry({"status": "VALUE", "numerator": 1, "denominator": 2})["percentage"], 50.0)
        self.assertEqual(cg._metric_from_changed_entry({"status": "NOT_APPLICABLE"})["status"], "NOT_APPLICABLE")
        self.assertEqual(cg._metric_from_changed_entry({"status": "UNKNOWN"})["status"], "UNKNOWN")

        value_delta = {
            "status": "VALUE",
            "comparable": True,
            "delta_percentage_points": -1.0,
            "baseline_source_sha": SHA_A,
        }
        self.assertEqual(cg._regression_check(value_delta, False, False, True)["status"], "PASS")
        self.assertEqual(cg._regression_check(value_delta, True, False, True)["status"], "FAIL")
        self.assertEqual(cg._regression_check(value_delta, True, True, True)["status"], "PASS")
        self.assertEqual(cg._regression_check({"status": "NOT_RUN", "reason": "none"}, False, False, False)["status"], "NOT_APPLICABLE")
        self.assertEqual(cg._regression_check({"status": "NOT_RUN", "reason": "none"}, False, False, True)["status"], "NOT_RUN")
        self.assertEqual(cg._regression_check({"status": "UNKNOWN", "reason": "?"}, False, False, True)["status"], "UNKNOWN")
        self.assertEqual(cg._regression_check({"status": "INCOMPARABLE", "reason": "?"}, False, False, True)["status"], "UNKNOWN")

        # Freshness edge cases.
        policy = cg.default_policy()
        observed = cg._parse_iso_utc(OBSERVED)
        doc, diag = cg._freshness_doc(None, observed, OBSERVED, policy)
        self.assertEqual(doc["status"], "UNKNOWN")
        parsed = cg.ParsedReport(
            format=cg.FORMAT_COVERAGE_PY,
            tool_name="coverage.py",
            report_timestamp=dt.datetime(2026, 12, 23, 13, 0, tzinfo=dt.timezone.utc),
            timestamp_source="weird",
        )
        doc2, diag2 = cg._freshness_doc(parsed, observed, OBSERVED, policy)
        self.assertEqual(doc2["status"], "FRESH")
        self.assertEqual(doc2["age_seconds"], 0)
        self.assertEqual(doc2["timestamp_source"], "report_metadata")
        self.assertTrue(any("after observed_at" in item for item in diag2))
        parsed.report_timestamp = dt.datetime(2026, 12, 20, tzinfo=dt.timezone.utc)
        doc3, _ = cg._freshness_doc(parsed, observed, OBSERVED, policy)
        self.assertEqual(doc3["status"], "STALE")

    def test_critical_modules_edge_paths(self) -> None:
        parsed = cg.ParsedReport(
            format=cg.FORMAT_COVERAGE_PY,
            tool_name="coverage.py",
            files={
                "src/critical/ok.py": cg.FileCoverage(
                    path="src/critical/ok.py",
                    line_detail=True,
                    executed_lines={1, 2, 3, 4},
                    missing_lines={5},
                    branch_covered=3,
                    branch_total=4,
                ),
                "src/critical/partial.py": cg.FileCoverage(
                    path="src/critical/partial.py",
                    line_detail=True,
                    executed_lines={1},
                    missing_lines={2},
                ),
            },
        )
        parsed.branch_measured = True
        parsed.function_measured = True
        policy = cg.normalize_policy(
            {
                "thresholds": {"line_minimum": 80, "branch_minimum": 75, "changed_lines_minimum": 90},
                "critical": {
                    "patterns": ["**/critical/**"],
                    "thresholds": {
                        "line_minimum": 80,
                        "branch_minimum": 75,
                        "changed_lines_minimum": 90,
                    },
                },
            }
        )
        entries, checks, diagnostics = cg._evaluate_critical_modules(
            parsed, policy, {"src/critical/changed.py": [1]}, {"files": []}, None, None
        )
        self.assertEqual(diagnostics, [])
        paths = {entry["path"]: entry for entry in entries}
        self.assertEqual(paths["src/critical/ok.py"]["status"], "PASS")
        self.assertEqual(paths["src/critical/partial.py"]["status"], "FAIL")
        self.assertEqual(paths["src/critical/changed.py"]["status"], "FAIL")
        self.assertTrue(any(check["id"] == "critical_uncovered:src/critical/changed.py" for check in checks))

        # No patterns returns empty lists.
        no_patterns = cg.normalize_policy({"critical": {"patterns": []}})
        self.assertEqual(cg._evaluate_critical_modules(parsed, no_patterns, None, {}, None, None), ([], [], []))

        # Repo scan failure diagnostic and changed tracked threshold checks.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            _make_repo(repo, {"src/critical/a.py": "one\ntwo\n"})
            changed_doc = {
                "files": [
                    {
                        "path": "src/critical/a.py",
                        "status": "VALUE",
                        "numerator": 1,
                        "denominator": 2,
                        "covered": 1,
                        "total": 2,
                        "percentage": 50.0,
                    }
                ]
            }
            entries2, checks2, diags2 = cg._evaluate_critical_modules(
                parsed,
                policy,
                {"src/critical/ok.py": [1, 2]},
                {
                    "files": [
                        {
                            "path": "src/critical/ok.py",
                            "status": "VALUE",
                            "numerator": 1,
                            "denominator": 2,
                            "covered": 1,
                            "total": 2,
                            "percentage": 50.0,
                        }
                    ]
                },
                repo,
                "0" * 40,
            )
            self.assertTrue(any("repository scan failed" in item for item in diags2))
            changed_checks = [check for check in checks2 if check["id"].startswith("critical_changed_lines:")]
            self.assertTrue(changed_checks)
            self.assertEqual(changed_checks[0]["status"], "FAIL")

        # _placeholder_receipt defaults and custom paths.
        placeholder = cg._placeholder_receipt(
            status="NOT_RUN",
            metric_status="bogus",
            project_id="p",
            repository_id="r",
            source_sha=None,
            baseline_sha=None,
            pipeline_id=None,
            test_suite="unit",
            policy=policy,
            observed_str=OBSERVED,
            artifact_ref=None,
            artifact_sha256=None,
            evidence_ref=None,
            reason="none",
        )
        self.assertEqual(placeholder["summary"]["status"], "UNKNOWN")
        self.assertEqual(placeholder["tool"]["format"], "none")
        self.assertEqual(placeholder["baseline_delta"]["status"], "NOT_RUN")
        self.assertIn("coverage-receipt:", placeholder["evidence_ref"])
        self.assertEqual(cg._empty_exclusions(policy)["count"], 0)


class CollectAndValidationTests(unittest.TestCase):
    def test_collect_input_validation_and_artifact_errors(self) -> None:
        with self.assertRaises(ValueError):
            cg.collect_coverage_receipt([FIXTURES / "coverage_py_report.json"], project_id="", repository_id="r", source_sha=SHA_A)
        with self.assertRaises(ValueError):
            cg.collect_coverage_receipt([FIXTURES / "coverage_py_report.json"], project_id="p", repository_id=" ", source_sha=SHA_A)
        with self.assertRaises(ValueError):
            cg.collect_coverage_receipt([FIXTURES / "coverage_py_report.json"], project_id="p", repository_id="r")
        with self.assertRaises(ValueError):
            cg.collect_coverage_receipt([FIXTURES / "coverage_py_report.json"], project_id="p", repository_id="r", source_sha="bad")
        with self.assertRaises(ValueError):
            cg.collect_coverage_receipt(None, project_id="p", repository_id="r", baseline_sha="bad")
        with self.assertRaises(ValueError):
            cg.collect_coverage_receipt(None, project_id="p", repository_id="r", observed_at="bad")

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        missing = root / "missing.json"
        bad = root / "bad.json"
        bad.write_text("{bad", encoding="utf-8")

        receipt = cg.collect_coverage_receipt(
            [missing],
            project_id="p",
            repository_id="r",
            source_sha=SHA_A,
            observed_at=OBSERVED,
            reason="custom reason",
        )
        self.assertEqual(receipt["status"], "UNKNOWN")
        self.assertEqual(receipt["verification"]["status"], "UNVERIFIED")
        self.assertEqual(receipt["baseline_delta"]["status"], "NOT_RUN")
        self.assertIn("custom reason", receipt["diagnostics"])
        self.assertEqual(cg.validate_receipt(receipt), [])

        bad_receipt = cg.collect_coverage_receipt(
            [bad],
            project_id="p",
            repository_id="r",
            source_sha=SHA_A,
            observed_at=OBSERVED,
        )
        self.assertEqual(bad_receipt["status"], "UNKNOWN")
        self.assertEqual(bad_receipt["artifact_ref"], str(bad))
        self.assertTrue(any("invalid JSON" in item for item in bad_receipt["diagnostics"]))
        self.assertEqual(cg.validate_receipt(bad_receipt), [])

        # Valid plus unreadable report -> PARTIAL report_integrity.
        mixed = cg.collect_coverage_receipt(
            [FIXTURES / "coverage_py_report.json", missing],
            project_id="p",
            repository_id="r",
            source_sha=SHA_A,
            observed_at=OBSERVED,
        )
        self.assertEqual(mixed["summary"]["numerator"], 12)
        self.assertTrue(any(check["id"] == "report_integrity" for check in mixed["gate_checks"]))
        self.assertEqual(cg.validate_receipt(mixed), [])

        # Incompatible report groups (coverage.py and Cobertura) -> deterministic selection + PARTIAL.
        incompatible = cg.collect_coverage_receipt(
            [FIXTURES / "coverage_py_report.json", FIXTURES / "cobertura_report.xml"],
            project_id="p",
            repository_id="r",
            source_sha=SHA_A,
            observed_at=OBSERVED,
        )
        self.assertEqual(len(incompatible["duplicates"]), 1)
        self.assertEqual(incompatible["duplicates"][0]["reason"], "incompatible_report_group_ignored")
        self.assertTrue(any("multiple incompatible report groups" in d for d in incompatible["diagnostics"]))
        self.assertEqual(cg.validate_receipt(incompatible), [])

        # Blocked invalid embedded SHA.
        bad_sha_report = root / "bad-sha.json"
        _write_json(bad_sha_report, _py_report({"src/a.py": _py_file([1], [])}, source_sha="bad"))
        blocked = cg.collect_coverage_receipt(
            [bad_sha_report], project_id="p", repository_id="r", source_sha=SHA_A, observed_at=OBSERVED
        )
        self.assertEqual(blocked["status"], "BLOCKED")
        self.assertEqual(blocked["verification"]["status"], "INVALID")
        self.assertEqual(blocked["gate_checks"][0]["status"], "BLOCKED")
        self.assertEqual(cg.validate_receipt(blocked), [])

        # Mismatched embedded SHA.
        mismatch = cg.collect_coverage_receipt(
            [FIXTURES / "coverage_py_with_sha.json"],
            project_id="p",
            repository_id="r",
            source_sha=SHA_2,
            observed_at=OBSERVED,
        )
        self.assertEqual(mismatch["status"], "BLOCKED")
        self.assertEqual(mismatch["verification"]["status"], "MISMATCH")
        self.assertEqual(cg.validate_receipt(mismatch), [])

        # Report without embedded SHA and artifact_ref/evidence_ref overrides.
        override = cg.collect_coverage_receipt(
            [FIXTURES / "coverage_py_report.json"],
            project_id="p",
            repository_id="r",
            source_sha=SHA_A,
            observed_at=OBSERVED,
            artifact_ref="custom/artifact.json",
            evidence_ref="custom/evidence.json",
            pipeline_id="pipe-1",
        )
        self.assertEqual(override["artifact_ref"], "custom/artifact.json")
        self.assertEqual(override["evidence_ref"], "custom/evidence.json")
        self.assertEqual(override["pipeline_id"], "pipe-1")
        self.assertEqual(cg.validate_receipt(override), [])

    def test_collect_changed_and_baseline_failure_paths(self) -> None:
        # unified_diff parse failure converted to UNKNOWN changed-lines.
        with mock.patch.object(cg, "parse_unified_diff", side_effect=RuntimeError("boom")):
            receipt = cg.collect_coverage_receipt(
                [FIXTURES / "coverage_py_report.json"],
                project_id="p",
                repository_id="r",
                source_sha=SHA_A,
                observed_at=OBSERVED,
                unified_diff="diff",
            )
        self.assertEqual(receipt["changed_lines"]["status"], "UNKNOWN")
        self.assertIn("boom", receipt["changed_lines"]["reason"])
        self.assertEqual(receipt["status"], "PARTIAL")
        self.assertEqual(cg.validate_receipt(receipt), [])

        # baseline_sha without repo_root/diff -> NOT_RUN with explicit reason.
        no_diff = cg.collect_coverage_receipt(
            [FIXTURES / "coverage_py_report.json"],
            project_id="p",
            repository_id="r",
            source_sha=SHA_A,
            baseline_sha=SHA_B,
            observed_at=OBSERVED,
        )
        self.assertEqual(no_diff["changed_lines"]["status"], "NOT_RUN")
        self.assertIn("baseline_sha provided without repo_root", no_diff["changed_lines"]["reason"])
        check = next(item for item in no_diff["gate_checks"] if item["id"] == "changed_lines_threshold")
        self.assertEqual(check["status"], "NOT_RUN")

        # git diff failure -> UNKNOWN.
        git_fail = cg.collect_coverage_receipt(
            [FIXTURES / "coverage_py_report.json"],
            project_id="p",
            repository_id="r",
            source_sha=SHA_A,
            baseline_sha=SHA_B,
            repo_root="/nonexistent/repo",
            observed_at=OBSERVED,
        )
        self.assertEqual(git_fail["changed_lines"]["status"], "UNKNOWN")
        self.assertTrue(any("changed-line coverage unavailable" in d for d in git_fail["diagnostics"]))

        # Baseline receipt path errors are recorded as UNKNOWN baseline delta; no crash.
        bad_baseline = cg.collect_coverage_receipt(
            [FIXTURES / "coverage_py_report.json"],
            project_id="p",
            repository_id="r",
            source_sha=SHA_A,
            baseline_sha=SHA_B,
            baseline_receipt="/nonexistent/baseline.json",
            observed_at=OBSERVED,
        )
        self.assertEqual(bad_baseline["baseline_delta"]["status"], "UNKNOWN")
        self.assertIn("cannot read baseline receipt", bad_baseline["baseline_delta"]["reason"])
        self.assertEqual(cg.validate_receipt(bad_baseline), [])

        # Stale report timestamp => FAIL report_freshness.
        stale = cg.collect_coverage_receipt(
            [FIXTURES / "coverage_py_report.json"],
            project_id="p",
            repository_id="r",
            source_sha=SHA_A,
            observed_at="2026-12-26T00:00:00Z",
        )
        self.assertEqual(stale["freshness"]["status"], "STALE")
        self.assertEqual(stale["status"], "FAIL")
        self.assertEqual(cg.validate_receipt(stale), [])

        # Report with no timestamp => freshness UNKNOWN, gate UNKNOWN/PARTIAL.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        no_ts = root / "no-ts.json"
        _write_json(no_ts, _py_report({"src/a.py": _py_file([1, 2], [3])}, timestamp=None))
        unknown_fresh = cg.collect_coverage_receipt(
            [no_ts], project_id="p", repository_id="r", source_sha=SHA_A, observed_at=OBSERVED
        )
        self.assertEqual(unknown_fresh["freshness"]["timestamp_source"], "artifact_mtime")
        self.assertIn(unknown_fresh["freshness"]["status"], ("FRESH", "STALE"))

        # Report with files but unknown line data => summary UNKNOWN, gate UNKNOWN.
        unknown_report_path = root / "unknown-summary.json"
        _write_json(unknown_report_path, {"files": {"src/a.py": {"summary": {}}}})
        unknown_summary = cg.collect_coverage_receipt(
            [unknown_report_path],
            project_id="p",
            repository_id="r",
            source_sha=SHA_A,
            observed_at=OBSERVED,
        )
        self.assertEqual(unknown_summary["summary"]["status"], "UNKNOWN")
        self.assertEqual(unknown_summary["status"], "UNKNOWN")
        self.assertEqual(cg.validate_receipt(unknown_summary), [])

        # Single string/Path report input is normalized to a list.
        single = cg.collect_coverage_receipt(
            str(FIXTURES / "coverage_py_report.json"),
            project_id="p",
            repository_id="r",
            source_sha=SHA_A,
            observed_at=OBSERVED,
        )
        self.assertEqual(single["summary"]["numerator"], 12)

        # Placeholder NOT_RUN with reason and no report; no duplicate reason diagnostic.
        not_run = cg.collect_coverage_receipt(
            None, project_id="p", repository_id="r", source_sha=SHA_A, observed_at=OBSERVED, reason="nothing"
        )
        self.assertEqual(not_run["diagnostics"], ["nothing"])
        self.assertEqual(cg.validate_receipt(not_run), [])

    def test_validate_receipt_metric_and_field_errors(self) -> None:
        valid = _valid_receipt()
        self.assertEqual(cg.validate_receipt(valid), [])
        self.assertEqual(cg.validate_receipt(None), ["receipt must be a JSON object"])

        errors: list[str] = []
        cg._validate_metric_obj("x", "m", errors)
        self.assertIn("m must be an object", errors)
        errors = []
        cg._validate_metric_obj(
            {
                "status": "VALUE",
                "numerator": 1,
                "denominator": 2,
                "covered": 2,
                "total": 2,
                "percentage": 99.0,
            },
            "m",
            errors,
        )
        self.assertTrue(any("covered/total must equal" in e for e in errors))
        self.assertTrue(any("does not match weighted counts" in e for e in errors))
        errors = []
        cg._validate_metric_obj(
            {
                "status": "UNKNOWN",
                "numerator": 1,
                "denominator": 2,
                "covered": 1,
                "total": 2,
                "percentage": 50.0,
            },
            "m",
            errors,
        )
        self.assertTrue(any("must be null" in e for e in errors))
        errors = []
        cg._validate_metric_obj(
            {
                "status": "NOT_APPLICABLE",
                "numerator": 1,
                "denominator": 0,
                "covered": 0,
                "total": 0,
                "percentage": None,
            },
            "m",
            errors,
        )
        self.assertTrue(any("must be 0/0" in e for e in errors))
        errors = []
        cg._validate_metric_obj({"status": "VALUE"}, "m", errors)
        self.assertTrue(any("counts must be integers" in e for e in errors))
        errors = []
        cg._validate_metric_obj({"status": "BOGUS"}, "s", errors, summary=True)
        self.assertTrue(any("status invalid" in e for e in errors))
        self.assertTrue(any("unit must be lines" in e for e in errors))
        self.assertTrue(any("status invalid" in e for e in errors))

        def mutated(mutator) -> list[str]:
            data = copy.deepcopy(valid)
            mutator(data)
            return cg.validate_receipt(data)

        cases = [
            (lambda r: r.pop("schema"), "missing required field: schema"),
            (lambda r: r.__setitem__("schema", "bad"), "schema must be"),
            (lambda r: r.__setitem__("receipt_id", "bad"), "receipt_id must match"),
            (lambda r: r.__setitem__("receipt_id", 3), "receipt_id must match"),
            (lambda r: r.__setitem__("project_id", " "), "project_id must be a non-empty"),
            (lambda r: r.__setitem__("repository_id", ""), "repository_id must be a non-empty"),
            (lambda r: r.__setitem__("test_suite", 3), "test_suite must be a non-empty"),
            (lambda r: r.__setitem__("source_sha", "bad"), "source_sha must be null or 40"),
            (lambda r: r.__setitem__("baseline_sha", "bad"), "baseline_sha must be null or 40"),
            (lambda r: r.__setitem__("pipeline_id", 3), "pipeline_id must be string or null"),
            (lambda r: r.__setitem__("tool", []), "tool must be an object"),
            (lambda r: r["tool"].__setitem__("name", ""), "tool.name must be a non-empty"),
            (lambda r: r["tool"].__setitem__("version", 1), "tool.version must be string or null"),
            (lambda r: r["tool"].__setitem__("format", "bad"), "tool.format invalid"),
            (lambda r: r.__setitem__("summary", []), "summary must be an object"),
            (lambda r: r.__setitem__("breakouts", []), "breakouts must be an object"),
            (lambda r: r["breakouts"].pop("line"), "breakouts.line missing"),
            (lambda r: r["breakouts"].__setitem__("branch", []), "breakouts.branch must be an object"),
            (lambda r: r["summary"].__setitem__("percentage", 1.0), "summary.percentage must equal"),
            (lambda r: r.__setitem__("changed_lines", []), "changed_lines must be an object"),
            (lambda r: r["changed_lines"].pop("status"), "changed_lines.status missing"),
            (lambda r: r["changed_lines"].__setitem__("status", "BAD"), "changed_lines.status invalid"),
            (lambda r: r["changed_lines"].__setitem__("source", "bad"), "changed_lines.source invalid"),
            (lambda r: r["changed_lines"].__setitem__("files", "x"), "changed_lines.files must be an array"),
            (
                lambda r: r["changed_lines"].__setitem__(
                    "files",
                    [
                        "bad",
                        {},
                        {
                            "path": "",
                            "status": "BAD",
                            "changed_lines": "x",
                            "numerator": None,
                            "denominator": None,
                            "covered": None,
                            "total": None,
                            "percentage": None,
                            "reason": None,
                        },
                    ],
                ),
                "changed_lines.files[0] must be an object",
            ),
            (
                lambda r: r["changed_lines"]["files"].append(
                    {
                        "path": "a.py",
                        "status": "VALUE",
                        "changed_lines": 1,
                        "numerator": 1,
                        "denominator": 2,
                        "covered": 2,
                        "total": 2,
                        "percentage": 99.0,
                        "reason": None,
                    }
                ),
                "changed_lines.files[0].percentage mismatch",
            ),
            (
                lambda r: r["changed_lines"]["files"].append(
                    {
                        "path": "a.py",
                        "status": "VALUE",
                        "changed_lines": 1,
                        "numerator": "1",
                        "denominator": 2,
                        "covered": 1,
                        "total": 2,
                        "percentage": 50.0,
                        "reason": None,
                    }
                ),
                "changed_lines.files[0] VALUE counts must be integers",
            ),
            (
                lambda r: r["changed_lines"]["files"].append(
                    {
                        "path": "a.py",
                        "status": "VALUE",
                        "changed_lines": 1,
                        "numerator": 2,
                        "denominator": 2,
                        "covered": 2,
                        "total": 2,
                        "percentage": 100.0,
                        "reason": None,
                    }
                ),
                None,
            ),
            (
                lambda r: r["changed_lines"]["files"].append(
                    {
                        "path": "a.py",
                        "status": "NOT_APPLICABLE",
                        "changed_lines": 1,
                        "numerator": 1,
                        "denominator": 0,
                        "covered": 0,
                        "total": 0,
                        "percentage": None,
                        "reason": None,
                    }
                ),
                "NOT_APPLICABLE must be 0/0",
            ),
            (
                lambda r: r["changed_lines"]["files"].append(
                    {
                        "path": "a.py",
                        "status": "UNKNOWN",
                        "changed_lines": 1,
                        "numerator": 1,
                        "denominator": None,
                        "covered": None,
                        "total": None,
                        "percentage": None,
                        "reason": None,
                    }
                ),
                "UNKNOWN counts must be null",
            ),
            (lambda r: r["changed_lines"].__setitem__("unknown_files", "x"), "changed_lines.unknown_files must be an array"),
            (lambda r: r.__setitem__("exclusions", []), "exclusions must be an object"),
            (lambda r: r["exclusions"].pop("count"), "exclusions.count missing"),
            (lambda r: r["exclusions"].__setitem__("count", -1), "exclusions.count invalid"),
            (lambda r: r["exclusions"].__setitem__("patterns", "x"), "exclusions.patterns must be an array"),
            (lambda r: r["exclusions"].__setitem__("policy_authorized", "x"), "exclusions.policy_authorized must be boolean"),
            (lambda r: r["exclusions"].__setitem__("approvals", "x"), "exclusions.approvals must be an array"),
            (lambda r: r["exclusions"].__setitem__("files", "x"), "exclusions.files must be an array"),
            (
                lambda r: r["exclusions"].__setitem__("files", ["bad", {}, {"path": "a.py", "lines": [], "count": 0, "status": "BAD", "matched_pattern": None, "approval_refs": []}]),
                "exclusions.files[0] must be an object",
            ),
            (lambda r: r["exclusions"].__setitem__("violations", "x"), "exclusions.violations must be an array"),
            (lambda r: r.__setitem__("policy", []), "policy must be an object"),
            (lambda r: r["policy"].__setitem__("profile_id", ""), "policy.profile_id invalid"),
            (lambda r: r["policy"].pop("thresholds"), "policy.thresholds missing"),
            (lambda r: r["policy"].__setitem__("thresholds", []), "policy.thresholds must be an object"),
            (lambda r: r["policy"]["thresholds"].pop("line_minimum"), "policy.thresholds.line_minimum missing"),
            (lambda r: r["policy"]["thresholds"].__setitem__("line_minimum", True), "policy.thresholds.line_minimum invalid"),
            (lambda r: r["policy"]["thresholds"].__setitem__("line_minimum", 101), "policy.thresholds.line_minimum invalid"),
            (lambda r: r["policy"]["thresholds"].__setitem__("regression_allowed", "no"), "policy.thresholds.regression_allowed must be boolean"),
            (lambda r: r.__setitem__("critical_modules", "x"), "critical_modules must be an array"),
            (
                lambda r: r.__setitem__("critical_modules", ["bad", {}, {"path": "a.py", "matched_pattern": "x", "status": "BAD", "reason": None, "line": {}, "branch": {}, "changed_lines": {}}]),
                "critical_modules[0] must be an object",
            ),
            (lambda r: r.__setitem__("baseline_delta", []), "baseline_delta must be an object"),
            (lambda r: r["baseline_delta"].pop("status"), "baseline_delta.status missing"),
            (lambda r: r["baseline_delta"].__setitem__("status", "BAD"), "baseline_delta.status invalid"),
            (lambda r: r["baseline_delta"].__setitem__("comparable", "yes"), "baseline_delta.comparable must be boolean"),
            (lambda r: r.__setitem__("regression_flag", "no"), "regression_flag must be boolean"),
            (lambda r: r.__setitem__("status", "BAD"), "status invalid"),
            (lambda r: r.__setitem__("gate_status", "BAD"), "gate_status invalid"),
            (lambda r: r.__setitem__("artifact_ref", 1), "artifact_ref must be string or null"),
            (lambda r: r.__setitem__("evidence_ref", 1), "evidence_ref must be string or null"),
            (lambda r: r.__setitem__("artifact_sha256", "bad"), "artifact_sha256 must be null or 64"),
            (lambda r: r.__setitem__("observed_at_utc", "2026-12-23"), "observed_at_utc must be a UTC timestamp"),
            (lambda r: r.__setitem__("observed_at_utc", "2026-13-99T99:99:99Z"), "observed_at_utc is not a valid timestamp"),
            (lambda r: r.__setitem__("freshness", []), "freshness must be an object"),
            (lambda r: r["freshness"].pop("status"), "freshness.status missing"),
            (lambda r: r["freshness"].__setitem__("status", "BAD"), "freshness.status invalid"),
            (lambda r: r["freshness"].__setitem__("timestamp_source", "bad"), "freshness.timestamp_source invalid"),
            (lambda r: r["freshness"].__setitem__("report_timestamp_utc", "bad"), "freshness.report_timestamp_utc invalid"),
            (lambda r: r["freshness"].__setitem__("age_seconds", -1), "freshness.age_seconds invalid"),
            (lambda r: r["freshness"].__setitem__("max_age_seconds", "x"), "freshness.max_age_seconds invalid"),
            (lambda r: r.__setitem__("verification", []), "verification must be an object"),
            (lambda r: r["verification"].pop("status"), "verification.status missing"),
            (lambda r: r["verification"].__setitem__("status", "BAD"), "verification.status invalid"),
            (lambda r: r["verification"].__setitem__("basis", "bad"), "verification.basis invalid"),
            (lambda r: r["verification"].__setitem__("report_source_sha", "bad"), "verification.report_source_sha invalid"),
            (lambda r: r["verification"].__setitem__("candidate_source_sha", "bad"), "verification.candidate_source_sha invalid"),
            (lambda r: r.__setitem__("gate_checks", "x"), "gate_checks must be an array"),
            (lambda r: r.__setitem__("gate_checks", ["bad", {}, {"id": "", "status": "BAD", "actual": None, "threshold": None, "detail": 1}]), "gate_checks[0] must be an object"),
            (lambda r: r.__setitem__("duplicates", "x"), "duplicates must be an array"),
            (lambda r: r.__setitem__("duplicates", ["bad", {}, {"artifact_ref": "", "sha256": "bad", "reason": "", "selected": "x"}]), "duplicates[0] must be an object"),
            (lambda r: r.__setitem__("diagnostics", "x"), "diagnostics must be an array of strings"),
            (lambda r: r.__setitem__("diagnostics", [1]), "diagnostics must be an array of strings"),
        ]
        for mutator, expected in cases:
            errors = mutated(mutator)
            if expected is None:
                self.assertEqual(errors, [], f"expected no errors, got {errors}")
                continue
            self.assertTrue(errors, f"expected validation errors for {expected}")
            self.assertTrue(any(expected in error for error in errors), (expected, errors))

    def test_render_text_and_cli_paths(self) -> None:
        valid = _valid_receipt()
        rendered = cg.render_text(valid)
        self.assertIn("Coverage receipt", rendered)
        self.assertIn("Gate checks:", rendered)
        with_diag = copy.deepcopy(valid)
        with_diag["diagnostics"] = ["diagnostic one"]
        self.assertIn("diagnostic one", cg.render_text(with_diag))
        self.assertIn("Coverage receipt None", cg.render_text({}))

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        out = root / "nested" / "receipt.json"
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.coverage_governance",
                "--report",
                str(FIXTURES / "coverage_py_report.json"),
                "--project-id",
                "p",
                "--repository-id",
                "r",
                "--source-sha",
                SHA_A,
                "--observed-at",
                OBSERVED,
                "--output",
                str(out),
                "--human",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Coverage receipt", proc.stdout)
        self.assertIn("Receipt written:", proc.stdout)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["status"], "PASS")

        # Error paths: invalid policy path, unreadable diff, report without source SHA,
        # invalid report JSON, invalid source SHA, unwritable output, missing source SHA.
        cases = [
            (
                ["--project-id", "p", "--repository-id", "r", "--policy", str(root / "missing.json")],
                2,
                "error:",
            ),
            (
                ["--project-id", "p", "--repository-id", "r", "--unified-diff", str(root / "missing.diff")],
                2,
                "error:",
            ),
            (
                ["--report", str(FIXTURES / "coverage_py_report.json"), "--project-id", "p", "--repository-id", "r"],
                2,
                "--source-sha is required",
            ),
            (
                ["--project-id", "p", "--repository-id", "r", "--source-sha", "bad"],
                2,
                "error:",
            ),
            (
                [
                    "--project-id",
                    "p",
                    "--repository-id",
                    "r",
                    "--source-sha",
                    SHA_A,
                    "--output",
                    str(root),
                    "--observed-at",
                    OBSERVED,
                ],
                2,
                "error:",
            ),
            (
                ["--project-id", "p", "--repository-id", "r", "--observed-at", "bad"],
                2,
                "error:",
            ),
        ]
        for args, code, text in cases:
            proc = subprocess.run(
                [sys.executable, "-m", "tools.coverage_governance", *args],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, code, (args, proc.stdout, proc.stderr))
            self.assertIn(text, proc.stderr)

        # Unreadable/invalid report artifacts yield structured UNKNOWN receipts (exit 0),
        # not CLI crashes.
        for extra in (
            ["--report", str(root / "missing.json"), "--source-sha", SHA_A],
            [
                "--report",
                str(FIXTURES / "coverage_py_report.json"),
                "--source-sha",
                SHA_A,
                "--observed-at",
                OBSERVED,
                "--format",
                "cobertura-xml",
            ],
        ):
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "tools.coverage_governance",
                    "--project-id",
                    "p",
                    "--repository-id",
                    "r",
                    *extra,
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["status"], "UNKNOWN")

        # NOT_RUN human with reason and optional path.
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.coverage_governance",
                "--project-id",
                "p",
                "--repository-id",
                "r",
                "--observed-at",
                OBSERVED,
                "--reason",
                "no native report",
                "--human",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Status: NOT_RUN", proc.stdout)
        self.assertIn("no native report", proc.stdout)

        with self.assertRaises(SystemExit):
            subprocess.run(
                [sys.executable, "-m", "tools.coverage_governance", "--help"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
            )
            cg.main(["--project-id", "p", "--repository-id", "r", "--format", "bad"])
        # Direct main() return values for argparse errors / policy errors.
        with self.assertRaises(SystemExit):
            cg.main(["--project-id", "p", "--repository-id", "r", "--format", "bad"])
        rc = cg.main(
            [
                "--project-id",
                "p",
                "--repository-id",
                "r",
                "--policy",
                str(root / "missing-policy.json"),
            ]
        )
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
