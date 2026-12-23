#!/usr/bin/env python3
"""Automated test coverage intelligence and governance (AD-06-COVERAGE).

Standard library only. Coverage is accepted exclusively from native coverage
report artifacts in three formats:

- coverage.py JSON (``coverage.py-json``)
- Cobertura XML (``cobertura-xml``)
- LCOV (``lcov``)

Core invariants
---------------
* Every metric retains ``numerator`` / ``denominator`` / ``covered`` /
  ``total`` / ``percentage``. Percentages are never averaged across files or
  modules with incompatible denominators; totals are weighted count sums.
* Passing test counts are never converted into coverage. A JSON file that only
  contains test results is rejected as an unsupported report format.
* Missing or unsupported fields are ``UNKNOWN`` / ``PARTIAL`` / ``NOT_RUN``,
  never reported as zero. Explicitly measured zero branches (for example
  ``BRF:0 BRH:0`` or ``branch_coverage=true`` with zero branches) are
  ``NOT_APPLICABLE`` with ``0/0`` and a null percentage.
* Candidate reports are bound to an exact 40-character source SHA. A report
  with embedded SHA metadata that does not match the candidate SHA is rejected
  (receipt status ``BLOCKED``). Without embedded metadata the explicit
  ``source_sha`` argument binds the artifact.
* Duplicate report ingestion is deduplicated by artifact digest and by
  ``(tool, source_sha, test_suite)``; duplicates are reported explicitly and
  never inflate totals.
* Changed-line coverage is computed from unified diff added/modified lines
  (directly supplied, or read-only ``git diff baseline..source``). Files
  without coverage data are reported as explicit ``UNKNOWN`` files.

This module does not write to source repositories, CI systems, or external
services. The CLI only reads report/policy/diff/baseline files (and optional
read-only Git commands inside ``--repo-root``).
"""
from __future__ import annotations

import argparse
import copy
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Mapping, Sequence

SCHEMA = "alphadev.coverage-receipt/1"

FORMAT_COVERAGE_PY = "coverage.py-json"
FORMAT_COBERTURA = "cobertura-xml"
FORMAT_LCOV = "lcov"
FORMAT_NONE = "none"
SUPPORTED_FORMATS = (FORMAT_COVERAGE_PY, FORMAT_COBERTURA, FORMAT_LCOV)

METRIC_STATUSES = ("VALUE", "PARTIAL", "UNKNOWN", "NOT_RUN", "NOT_APPLICABLE")
RECEIPT_STATUSES = ("PASS", "FAIL", "PARTIAL", "NOT_RUN", "UNKNOWN", "BLOCKED")
CHECK_STATUSES = (
    "PASS",
    "FAIL",
    "PARTIAL",
    "UNKNOWN",
    "NOT_RUN",
    "NOT_APPLICABLE",
    "BLOCKED",
)

SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SHA40_ANY_CASE_RE = re.compile(r"^[0-9a-fA-F]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
UTC_PATTERN = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

DEFAULT_THRESHOLDS = {
    "line_minimum": 80,
    "branch_minimum": 75,
    "changed_lines_minimum": 90,
    "regression_allowed": False,
}
DEFAULT_CRITICAL_THRESHOLDS = {
    "line_minimum": 90,
    "branch_minimum": 85,
    "changed_lines_minimum": 95,
    "regression_allowed": False,
}
DEFAULT_CRITICAL_PATTERNS = [
    "**/critical/**",
    "**/security/**",
    "**/financial/**",
]
DEFAULT_POLICY = {
    "profile_id": "alphadev-backend-default",
    "thresholds": copy.deepcopy(DEFAULT_THRESHOLDS),
    "critical": {
        "patterns": list(DEFAULT_CRITICAL_PATTERNS),
        "thresholds": copy.deepcopy(DEFAULT_CRITICAL_THRESHOLDS),
    },
    "exclusions": {"allowed_patterns": [], "approved": []},
    "freshness": {"max_age_seconds": 86400},
}

RECEIPT_REQUIRED_FIELDS = (
    "schema",
    "receipt_id",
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
    "critical_modules",
    "baseline_delta",
    "regression_flag",
    "gate_checks",
    "gate_status",
    "status",
    "artifact_ref",
    "artifact_sha256",
    "evidence_ref",
    "observed_at_utc",
    "freshness",
    "verification",
    "duplicates",
    "diagnostics",
)


class CoverageGovernanceError(ValueError):
    """Base error for coverage governance input/policy/report failures."""


class ReportFormatError(CoverageGovernanceError):
    """Raised when a coverage artifact cannot be parsed as a supported format."""


class PolicyError(CoverageGovernanceError):
    """Raised when a coverage policy profile is invalid."""


# ---------------------------------------------------------------------------
# Normalized data structures
# ---------------------------------------------------------------------------


@dataclass
class FileCoverage:
    path: str
    executed_lines: set[int] = field(default_factory=set)
    missing_lines: set[int] = field(default_factory=set)
    line_detail: bool = False
    line_covered_fallback: int | None = None
    line_total_fallback: int | None = None
    excluded_lines: set[int] = field(default_factory=set)
    excluded_count_fallback: int = 0
    branch_covered: int | None = None
    branch_total: int | None = None
    function_covered: int | None = None
    function_total: int | None = None
    function_unknown: int = 0


@dataclass
class ParsedReport:
    format: str
    tool_name: str
    tool_version: str | None = None
    report_timestamp: datetime | None = None
    timestamp_source: str = "none"
    report_source_sha: str | None = None
    report_source_sha_error: str | None = None
    branch_measured: bool = False
    function_measured: bool = False
    files: dict[str, FileCoverage] = field(default_factory=dict)
    fallback_lines: tuple[int, int] | None = None
    fallback_branches: tuple[int, int] | None = None
    fallback_functions: tuple[int, int] | None = None
    branch_unknown_reason: str | None = None
    function_unknown_reason: str | None = None
    diagnostics: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class _LoadedArtifact:
    path_ref: str
    path: Path
    sha256: str
    byte_size: int
    parsed: ParsedReport


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def _normalize_path(path: Any) -> str:
    if path is None:
        return ""
    text = str(path).strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text


def _matches_pattern(path: str, pattern: str) -> bool:
    normalized_path = _normalize_path(path)
    normalized_pattern = _normalize_path(pattern)
    if not normalized_path or not normalized_pattern:
        return False
    candidates = [normalized_pattern]
    if normalized_pattern.startswith("**/"):
        candidates.append(normalized_pattern[3:])
    if "/**/" in normalized_pattern:
        candidates.append(normalized_pattern.replace("/**/", "/"))
    return any(fnmatch.fnmatchcase(normalized_path, candidate) for candidate in candidates)


def _first_matching_pattern(path: str, patterns: Sequence[str]) -> str | None:
    for pattern in patterns:
        if _matches_pattern(path, pattern):
            return pattern
    return None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        text = str(value).strip()
        if not text:
            return None
        return int(text)
    except (TypeError, ValueError):
        return None


def _parse_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        text = str(value).strip()
        if not text:
            return None
        return float(text)
    except (TypeError, ValueError):
        return None


def _parse_bool_or_none(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "yes", "1"):
            return True
        if low in ("false", "no", "0"):
            return False
    return None


def _is_true(value: Any) -> bool:
    return _parse_bool_or_none(value) is True


def _int_list(value: Any) -> list[int]:
    if not isinstance(value, (list, tuple, set)):
        return []
    result: list[int] = []
    for item in value:
        number = _parse_int(item)
        if number is not None and number > 0:
            result.append(number)
    return result


def _parse_iso_utc(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip()
        if not text:
            raise ValueError("timestamp must not be empty")
        normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
        try:
            parsed = datetime.fromisoformat(normalized)
        except ValueError:
            try:
                parsed = datetime.fromisoformat(text + "T00:00:00+00:00")
            except ValueError as exc:
                raise ValueError(f"invalid ISO-8601 timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_report_timestamp(value: Any) -> datetime | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        return _parse_iso_utc(value)
    if isinstance(value, (int, float)):
        number = float(value)
        if number > 1e14:
            number /= 1_000_000.0
        elif number > 1e11:
            number /= 1000.0
        try:
            return datetime.fromtimestamp(number, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return _parse_report_timestamp(float(text))
    try:
        return _parse_iso_utc(text)
    except ValueError:
        return None


def _normalize_sha_argument(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not SHA40_ANY_CASE_RE.match(value.strip()):
        raise ValueError(f"{field_name} must be an exact 40-character hexadecimal SHA")
    return value.strip().lower()


def _extract_sha_from_mapping(mapping: Mapping[str, Any] | None) -> tuple[str | None, str | None]:
    if not isinstance(mapping, Mapping):
        return None, None
    lowered: dict[str, Any] = {}
    for key, value in mapping.items():
        lowered[str(key).strip().lower().replace("-", "_")] = value
    found: dict[str, str] = {}
    for key in ("source_sha", "git_sha", "commit_sha", "git_commit", "sha"):
        if key not in lowered:
            continue
        raw = lowered[key]
        if raw is None:
            continue
        if isinstance(raw, str) and not raw.strip():
            continue
        text = str(raw).strip()
        if not SHA40_ANY_CASE_RE.match(text):
            return None, f"invalid SHA metadata {key}={text!r}"
        found[key] = text.lower()
    values = set(found.values())
    if len(values) > 1:
        return None, f"conflicting SHA metadata keys: {sorted(found.items())}"
    if values:
        return next(iter(values)), None
    return None, None


def _metric_unknown(status: str = "UNKNOWN") -> dict[str, Any]:
    if status not in ("UNKNOWN", "NOT_RUN"):
        status = "UNKNOWN"
    return {
        "status": status,
        "numerator": None,
        "denominator": None,
        "covered": None,
        "total": None,
        "percentage": None,
    }


def _metric_not_applicable() -> dict[str, Any]:
    return {
        "status": "NOT_APPLICABLE",
        "numerator": 0,
        "denominator": 0,
        "covered": 0,
        "total": 0,
        "percentage": None,
    }


def _metric_value(numerator: Any, denominator: Any, *, status: str = "VALUE") -> dict[str, Any]:
    if not _is_int(numerator) or not _is_int(denominator):
        return _metric_unknown("UNKNOWN")
    num = int(numerator)
    den = int(denominator)
    if num < 0 or den < 0 or num > den:
        return _metric_unknown("UNKNOWN")
    if den == 0:
        if status in ("UNKNOWN", "NOT_RUN"):
            return _metric_unknown(status)
        return _metric_not_applicable()
    pct = round((num / den) * 100.0, 2)
    effective_status = status if status in ("VALUE", "PARTIAL") else "VALUE"
    return {
        "status": effective_status,
        "numerator": num,
        "denominator": den,
        "covered": num,
        "total": den,
        "percentage": pct,
    }


def _summary_metric(metric: Mapping[str, Any], unit: str = "lines") -> dict[str, Any]:
    return {
        "status": metric.get("status", "UNKNOWN"),
        "unit": unit,
        "numerator": metric.get("numerator"),
        "denominator": metric.get("denominator"),
        "covered": metric.get("covered"),
        "total": metric.get("total"),
        "percentage": metric.get("percentage"),
    }


def _file_line_metric(fc: FileCoverage) -> dict[str, Any]:
    if fc.line_detail:
        covered = len(fc.executed_lines)
        total = covered + len(fc.missing_lines)
        if total == 0:
            return _metric_not_applicable()
        return _metric_value(covered, total)
    if fc.line_covered_fallback is not None and fc.line_total_fallback is not None:
        if fc.line_total_fallback == 0:
            return _metric_not_applicable()
        return _metric_value(fc.line_covered_fallback, fc.line_total_fallback)
    return _metric_unknown("UNKNOWN")


def _file_branch_metric(fc: FileCoverage, parsed: ParsedReport) -> dict[str, Any]:
    if not parsed.branch_measured:
        return _metric_unknown("UNKNOWN")
    if fc.branch_covered is None or fc.branch_total is None:
        return _metric_unknown("UNKNOWN")
    if fc.branch_total == 0:
        return _metric_not_applicable()
    return _metric_value(fc.branch_covered, fc.branch_total)


def _file_function_metric(fc: FileCoverage, parsed: ParsedReport) -> dict[str, Any]:
    if not parsed.function_measured:
        return _metric_unknown("UNKNOWN")
    if fc.function_covered is None or fc.function_total is None:
        return _metric_unknown("UNKNOWN")
    if fc.function_total == 0:
        if fc.function_unknown > 0:
            return _metric_unknown("UNKNOWN")
        return _metric_not_applicable()
    if fc.function_unknown > 0:
        return _metric_value(fc.function_covered, fc.function_total, status="PARTIAL")
    return _metric_value(fc.function_covered, fc.function_total)


def aggregate_metrics(parsed: ParsedReport) -> dict[str, dict[str, Any]]:
    """Aggregate normalized file records into weighted line/branch/function metrics."""
    files = list(parsed.files.values())

    known_covered = 0
    known_total = 0
    known_files = 0
    unknown_files = 0
    for fc in files:
        if fc.line_detail:
            covered = len(fc.executed_lines)
            total = covered + len(fc.missing_lines)
            known_covered += covered
            known_total += total
            known_files += 1
        elif fc.line_covered_fallback is not None and fc.line_total_fallback is not None:
            if 0 <= fc.line_covered_fallback <= fc.line_total_fallback:
                known_covered += fc.line_covered_fallback
                known_total += fc.line_total_fallback
                known_files += 1
            else:
                unknown_files += 1
        else:
            unknown_files += 1

    if files and known_files > 0:
        if unknown_files > 0:
            line = _metric_value(known_covered, known_total, status="PARTIAL")
        elif known_total == 0:
            line = _metric_not_applicable()
        else:
            line = _metric_value(known_covered, known_total)
    elif parsed.fallback_lines is not None:
        fallback_covered, fallback_total = parsed.fallback_lines
        if fallback_total == 0:
            line = _metric_not_applicable()
        else:
            # Report-level totals without per-file data are partial evidence.
            line = _metric_value(
                fallback_covered,
                fallback_total,
                status="PARTIAL" if files else "VALUE",
            )
    else:
        line = _metric_unknown("UNKNOWN")

    if not parsed.branch_measured:
        branch = _metric_unknown("UNKNOWN")
    else:
        branch_pairs: list[tuple[int, int]] = []
        branch_unknown = 0
        for fc in files:
            if fc.branch_covered is not None and fc.branch_total is not None:
                if 0 <= fc.branch_covered <= fc.branch_total:
                    branch_pairs.append((fc.branch_covered, fc.branch_total))
                else:
                    branch_unknown += 1
            else:
                branch_unknown += 1
        if branch_pairs:
            covered_sum = sum(pair[0] for pair in branch_pairs)
            total_sum = sum(pair[1] for pair in branch_pairs)
            if total_sum == 0 and branch_unknown == 0:
                branch = _metric_not_applicable()
            elif total_sum == 0 and branch_unknown > 0:
                branch = _metric_unknown("UNKNOWN")
            else:
                status = "PARTIAL" if branch_unknown > 0 else "VALUE"
                branch = _metric_value(covered_sum, total_sum, status=status)
        elif parsed.fallback_branches is not None:
            covered_sum, total_sum = parsed.fallback_branches
            branch = (
                _metric_not_applicable()
                if total_sum == 0
                else _metric_value(covered_sum, total_sum)
            )
        else:
            branch = _metric_unknown("UNKNOWN")

    if not parsed.function_measured:
        function = _metric_unknown("UNKNOWN")
    else:
        function_pairs: list[tuple[int, int]] = []
        function_unknown = 0
        unknown_methods = 0
        for fc in files:
            if fc.function_covered is not None and fc.function_total is not None:
                if 0 <= fc.function_covered <= fc.function_total:
                    function_pairs.append((fc.function_covered, fc.function_total))
                    unknown_methods += fc.function_unknown
                else:
                    function_unknown += 1
            else:
                function_unknown += 1
        if function_pairs:
            covered_sum = sum(pair[0] for pair in function_pairs)
            total_sum = sum(pair[1] for pair in function_pairs)
            has_unknown = function_unknown > 0 or unknown_methods > 0
            if total_sum == 0:
                if has_unknown:
                    function = _metric_unknown("UNKNOWN")
                else:
                    function = _metric_not_applicable()
            else:
                status = "PARTIAL" if has_unknown else "VALUE"
                function = _metric_value(covered_sum, total_sum, status=status)
        elif parsed.fallback_functions is not None:
            covered_sum, total_sum = parsed.fallback_functions
            function = (
                _metric_not_applicable()
                if total_sum == 0
                else _metric_value(covered_sum, total_sum)
            )
        else:
            function = _metric_unknown("UNKNOWN")

    return {"line": line, "branch": branch, "function": function}


# ---------------------------------------------------------------------------
# Parsers
# ---------------------------------------------------------------------------


def _decode_source(source: Any) -> str:
    if isinstance(source, bytes):
        try:
            return source.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ReportFormatError(f"report is not valid UTF-8: {exc}") from exc
    if isinstance(source, Path):
        try:
            return source.read_text(encoding="utf-8-sig")
        except OSError as exc:
            raise CoverageGovernanceError(f"cannot read report {source}: {exc}") from exc
    return str(source)


def _load_json_source(source: Any) -> dict[str, Any]:
    if isinstance(source, Mapping):
        return dict(source)
    text = _decode_source(source)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ReportFormatError(f"invalid JSON report: {exc}") from exc
    if not isinstance(data, dict):
        raise ReportFormatError("JSON coverage report must be a JSON object")
    return data


def parse_coverage_py_json(source: Any) -> ParsedReport:
    """Parse a coverage.py JSON report (format versions 1-3 structurally)."""
    data = _load_json_source(source)
    files_raw = data.get("files")
    if not isinstance(files_raw, Mapping):
        raise ReportFormatError(
            "unsupported JSON report: expected coverage.py JSON with a 'files' object"
        )
    meta = data.get("meta") if isinstance(data.get("meta"), Mapping) else {}
    totals = data.get("totals") if isinstance(data.get("totals"), Mapping) else None
    coverage_keys = {
        "covered_lines",
        "num_statements",
        "executed_lines",
        "missing_lines",
        "excluded_lines",
        "summary",
        "executed_branches",
        "missing_branches",
    }

    def looks_like_file_entry(entry: Any) -> bool:
        return isinstance(entry, Mapping) and any(key in entry for key in coverage_keys)

    if files_raw and not any(looks_like_file_entry(entry) for entry in files_raw.values()):
        raise ReportFormatError(
            "unsupported JSON report: files do not contain coverage.py coverage data"
        )
    if not files_raw and not meta and not (
        totals and any(key in totals for key in ("covered_lines", "num_statements"))
    ):
        raise ReportFormatError(
            "unsupported JSON report: not a coverage.py JSON coverage report"
        )

    diagnostics: list[str] = []
    format_version = meta.get("format")
    if format_version is not None and format_version not in (1, 2, 3):
        diagnostics.append(
            f"coverage.py JSON meta.format {format_version!r} is not a known format version (1/2/3); parsed structurally"
        )
    tool_version_raw = meta.get("version", data.get("version"))
    tool_version = str(tool_version_raw) if tool_version_raw is not None else None
    branch_meta = _parse_bool_or_none(meta.get("branch_coverage"))
    report_ts = _parse_report_timestamp(meta.get("timestamp"))
    if report_ts is None and data.get("timestamp") is not None:
        report_ts = _parse_report_timestamp(data.get("timestamp"))

    sha_meta, err_meta = _extract_sha_from_mapping(meta)
    sha_top, err_top = _extract_sha_from_mapping(
        {key: value for key, value in data.items() if key != "files"}
    )
    if err_meta or err_top:
        sha = None
        sha_error = err_meta or err_top
    elif sha_meta and sha_top and sha_meta != sha_top:
        sha = None
        sha_error = f"conflicting SHA metadata: meta={sha_meta} top_level={sha_top}"
    else:
        sha = sha_meta or sha_top
        sha_error = None

    files: dict[str, FileCoverage] = {}
    any_branch_pair = False
    for raw_path, entry in files_raw.items():
        path = _normalize_path(raw_path)
        if not path:
            diagnostics.append("coverage.py JSON contains an empty file path; skipped")
            continue
        if not isinstance(entry, Mapping):
            diagnostics.append(f"{path}: coverage entry is not an object; line coverage UNKNOWN")
            files[path] = FileCoverage(path=path)
            continue
        if path in files:
            diagnostics.append(f"{path}: duplicate normalized path; later entry ignored")
            continue
        fc = FileCoverage(path=path)
        executed_raw = entry.get("executed_lines")
        missing_raw = entry.get("missing_lines")
        excluded_raw = entry.get("excluded_lines")
        summary = entry.get("summary") if isinstance(entry.get("summary"), Mapping) else None

        executed = _int_list(executed_raw) if isinstance(executed_raw, list) else None
        missing = _int_list(missing_raw) if isinstance(missing_raw, list) else None
        excluded = _int_list(excluded_raw) if isinstance(excluded_raw, list) else None

        if executed is not None and missing is not None:
            fc.line_detail = True
            fc.executed_lines = set(executed)
            fc.missing_lines = set(missing) - fc.executed_lines
            if set(missing) & fc.executed_lines:
                diagnostics.append(
                    f"{path}: lines present in both executed_lines and missing_lines; treated as executed"
                )
        elif summary is not None:
            covered_s = summary.get("covered_lines")
            total_s = summary.get("num_statements")
            if _is_int(covered_s) and _is_int(total_s):
                fc.line_covered_fallback = int(covered_s)
                fc.line_total_fallback = int(total_s)

        if fc.line_detail and summary is not None:
            covered_calc = len(fc.executed_lines)
            total_calc = covered_calc + len(fc.missing_lines)
            covered_s = summary.get("covered_lines")
            total_s = summary.get("num_statements")
            if _is_int(covered_s) and _is_int(total_s) and (
                int(covered_s) != covered_calc or int(total_s) != total_calc
            ):
                diagnostics.append(
                    f"{path}: summary line counts ({covered_s}/{total_s}) disagree with line lists "
                    f"({covered_calc}/{total_calc}); line lists used"
                )
        if (
            not fc.line_detail
            and fc.line_covered_fallback is None
            and (executed is not None or missing is not None or summary is not None)
        ):
            diagnostics.append(f"{path}: line total/counts incomplete; file line coverage UNKNOWN")

        if excluded is not None:
            fc.excluded_lines = set(excluded)
        elif summary is not None and _is_int(summary.get("excluded_lines")):
            fc.excluded_count_fallback = max(0, int(summary["excluded_lines"]))
        if (
            excluded is not None
            and summary is not None
            and _is_int(summary.get("excluded_lines"))
            and len(fc.excluded_lines) != int(summary["excluded_lines"])
        ):
            diagnostics.append(
                f"{path}: excluded_lines list length {len(fc.excluded_lines)} differs from "
                f"summary.excluded_lines {summary['excluded_lines']}; list length used"
            )

        executed_branches_raw = entry.get("executed_branches")
        missing_branches_raw = entry.get("missing_branches")
        if isinstance(executed_branches_raw, list) or isinstance(missing_branches_raw, list):
            eb = executed_branches_raw if isinstance(executed_branches_raw, list) else []
            mb = missing_branches_raw if isinstance(missing_branches_raw, list) else []
            fc.branch_covered = len(eb)
            fc.branch_total = len(eb) + len(mb)
            any_branch_pair = True
        elif summary is not None and _is_int(summary.get("covered_branches")) and _is_int(
            summary.get("num_branches")
        ):
            covered_b = int(summary["covered_branches"])
            total_b = int(summary["num_branches"])
            if 0 <= covered_b <= total_b:
                fc.branch_covered = covered_b
                fc.branch_total = total_b
                any_branch_pair = True
            else:
                diagnostics.append(f"{path}: invalid branch summary counts; branch coverage UNKNOWN")
        files[path] = fc

    branch_measured = False
    if branch_meta is True:
        branch_measured = True
    elif any(fc.branch_total is not None and fc.branch_total > 0 for fc in files.values()):
        branch_measured = True
        if branch_meta is False:
            diagnostics.append(
                "branch data present despite meta.branch_coverage=false; branch data used"
            )
    else:
        branch_measured = False
        if branch_meta is False:
            diagnostics.append(
                "meta.branch_coverage is false; branch coverage UNKNOWN (not reported as 0)"
            )
        elif branch_meta is None and any_branch_pair:
            diagnostics.append(
                "branch fields are empty and meta.branch_coverage is missing; branch coverage UNKNOWN"
            )

    fallback_lines: tuple[int, int] | None = None
    fallback_branches: tuple[int, int] | None = None
    if totals is not None:
        tc = totals.get("covered_lines")
        tt = totals.get("num_statements")
        if _is_int(tc) and _is_int(tt) and 0 <= int(tc) <= int(tt):
            fallback_lines = (int(tc), int(tt))
        bc = totals.get("covered_branches")
        bt = totals.get("num_branches")
        if branch_measured and _is_int(bc) and _is_int(bt) and 0 <= int(bc) <= int(bt):
            fallback_branches = (int(bc), int(bt))

    return ParsedReport(
        format=FORMAT_COVERAGE_PY,
        tool_name="coverage.py",
        tool_version=tool_version,
        report_timestamp=report_ts,
        timestamp_source="report_metadata" if report_ts else "none",
        report_source_sha=sha,
        report_source_sha_error=sha_error,
        branch_measured=branch_measured,
        function_measured=False,
        files=files,
        fallback_lines=fallback_lines,
        fallback_branches=fallback_branches,
        fallback_functions=None,
        function_unknown_reason="coverage.py JSON has no function-level coverage data",
        diagnostics=diagnostics,
        metadata={"format_version": format_version, "branch_coverage_meta": branch_meta},
    )


def _local_tag(tag: Any) -> str:
    text = str(tag)
    if "}" in text:
        text = text.rsplit("}", 1)[-1]
    if ":" in text:
        text = text.rsplit(":", 1)[-1]
    return text


class _XmlNode:
    """Minimal XML element used when pyexpat is unavailable in the runtime."""

    __slots__ = ("tag", "attrib", "children")

    def __init__(self, tag: str, attrs: Any) -> None:
        self.tag = tag
        self.attrib: dict[str, str] = {}
        if isinstance(attrs, Mapping):
            for key, value in attrs.items():
                self.attrib[str(key)] = "" if value is None else str(value)
        else:
            for key, value in attrs:
                self.attrib[str(key)] = "" if value is None else str(value)
        self.children: list[_XmlNode] = []

    def __iter__(self):
        return iter(self.children)

    def iter(self):
        yield self
        for child in self.children:
            yield from child.iter()


class _CoberturaXmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root: _XmlNode | None = None
        self.stack: list[_XmlNode] = []

    def _add(self, node: _XmlNode) -> None:
        if self.stack:
            self.stack[-1].children.append(node)
        elif self.root is None:
            self.root = node

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        node = _XmlNode(tag, attrs)
        self._add(node)
        self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: Any) -> None:
        self._add(_XmlNode(tag, attrs))

    def handle_endtag(self, tag: str) -> None:
        target = tag.lower()
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index].tag.lower() == target:
                del self.stack[index:]
                return


def _parse_xml_tree_fallback(text: str) -> _XmlNode:
    parser = _CoberturaXmlParser()
    try:
        parser.feed(text)
        parser.close()
    except Exception as exc:  # noqa: BLE001 - normalize XML parser failures
        raise ReportFormatError(f"invalid Cobertura XML: {exc}") from exc
    if parser.root is None:
        raise ReportFormatError("invalid Cobertura XML: no root element")
    return parser.root


def _parse_xml_tree(text: str) -> Any:
    try:
        return ET.fromstring(text)
    except ImportError:
        return _parse_xml_tree_fallback(text)
    except ET.ParseError as exc:
        raise ReportFormatError(f"invalid Cobertura XML: {exc}") from exc


def _attr_ci(element: Any, name: str) -> str | None:
    target = name.lower()
    for key, value in element.attrib.items():
        local = _local_tag(key).lower()
        if local == target or str(key).lower() == target:
            return value
    return None


def _normalized_attr_mapping(element: Any) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for key, value in element.attrib.items():
        local = _local_tag(key).strip().lower().replace("-", "_")
        mapping[local] = value
    return mapping


def _parse_condition_coverage(value: Any) -> tuple[int, int] | None:
    if value is None:
        return None
    match = re.search(r"\((\d+)\s*/\s*(\d+)\)", str(value))
    if not match:
        return None
    covered = int(match.group(1))
    total = int(match.group(2))
    if covered < 0 or total < 0 or covered > total:
        return None
    return covered, total


def _parse_rate(value: Any) -> float | None:
    number = _parse_float(value)
    if number is None:
        return None
    if number > 1.0 and number <= 100.0:
        number /= 100.0
    return number


def parse_cobertura_xml(source: Any) -> ParsedReport:
    """Parse a Cobertura XML report (lines, branches, methods where present)."""
    text = _decode_source(source)
    root = _parse_xml_tree(text)
    if _local_tag(root.tag).lower() != "coverage":
        raise ReportFormatError(
            f"unsupported XML report: expected <coverage> root, got <{_local_tag(root.tag)}>"
        )

    diagnostics: list[str] = []
    root_map = _normalized_attr_mapping(root)
    version = root_map.get("version")
    report_ts = _parse_report_timestamp(root_map.get("timestamp"))
    sha, sha_error = _extract_sha_from_mapping(root_map)

    builders: dict[str, dict[str, Any]] = {}
    for class_elem in root.iter():
        if _local_tag(class_elem.tag).lower() != "class":
            continue
        filename = _normalize_path(_attr_ci(class_elem, "filename") or "")
        if not filename:
            diagnostics.append("Cobertura <class> without filename skipped")
            continue
        builder = builders.setdefault(
            filename,
            {
                "lines": {},
                "class_names": [],
                "method_keys": set(),
                "method_known_total": 0,
                "method_covered": 0,
                "method_unknown": 0,
            },
        )
        class_name = _attr_ci(class_elem, "name") or ""
        builder["class_names"].append(class_name)

        for line_elem in class_elem.iter():
            if _local_tag(line_elem.tag).lower() != "line":
                continue
            number = _parse_int(_attr_ci(line_elem, "number"))
            if number is None or number < 1:
                diagnostics.append(f"{filename}: invalid Cobertura line number ignored")
                continue
            hits_raw = _parse_int(_attr_ci(line_elem, "hits"))
            if hits_raw is None:
                diagnostics.append(
                    f"{filename}:{number}: missing/invalid hits attribute; treated as 0"
                )
                hits = 0
            else:
                hits = max(0, hits_raw)
            condition = _parse_condition_coverage(_attr_ci(line_elem, "condition-coverage"))
            branch_flag = _is_true(_attr_ci(line_elem, "branch"))
            existing = builder["lines"].setdefault(
                number, {"hits": 0, "condition": None, "branch_flag": False}
            )
            existing["hits"] = max(existing["hits"], hits)
            if condition is not None:
                if existing["condition"] is None:
                    existing["condition"] = condition
                elif existing["condition"] != condition:
                    diagnostics.append(
                        f"{filename}:{number}: conflicting condition-coverage values; keeping first"
                    )
            if branch_flag:
                existing["branch_flag"] = True

        method_elems: list[Any] = []
        for child in class_elem:
            if _local_tag(child.tag).lower() == "methods":
                for method in child:
                    if _local_tag(method.tag).lower() == "method":
                        method_elems.append(method)
        for method in method_elems:
            name = _attr_ci(method, "name") or ""
            signature = _attr_ci(method, "signature") or ""
            method_key = (class_name, name, signature)
            if method_key in builder["method_keys"]:
                continue
            builder["method_keys"].add(method_key)
            covered: bool | None = None
            hits_value = _parse_int(_attr_ci(method, "hits"))
            if hits_value is not None:
                covered = hits_value > 0
            if covered is None:
                rate = _parse_rate(_attr_ci(method, "line-rate"))
                if rate is not None:
                    covered = rate >= 1.0 - 1e-9
            if covered is None:
                method_hits: list[int] = []
                for sub in method.iter():
                    if _local_tag(sub.tag).lower() == "line":
                        hits = _parse_int(_attr_ci(sub, "hits"))
                        if hits is not None:
                            method_hits.append(max(0, hits))
                if method_hits:
                    covered = all(hit > 0 for hit in method_hits)
            if covered is None:
                builder["method_unknown"] += 1
            else:
                builder["method_known_total"] += 1
                if covered:
                    builder["method_covered"] += 1

    files: dict[str, FileCoverage] = {}
    branch_pairs_by_file: dict[str, tuple[int, int]] = {}
    line_conditions_any = False
    branch_flag_any = False
    derived_line_cov = 0
    derived_line_total = 0
    for filename in sorted(builders):
        builder = builders[filename]
        lines_map: dict[int, dict[str, Any]] = builder["lines"]
        fc = FileCoverage(path=filename)
        if lines_map:
            fc.line_detail = True
            fc.executed_lines = {n for n, info in lines_map.items() if info["hits"] > 0}
            fc.missing_lines = {n for n, info in lines_map.items() if info["hits"] <= 0}
            fc.line_covered_fallback = None
            fc.line_total_fallback = None
            derived_line_cov += len(fc.executed_lines)
            derived_line_total += len(fc.executed_lines) + len(fc.missing_lines)
        else:
            diagnostics.append(
                f"{filename}: Cobertura class has no <line> elements; line data UNKNOWN/PARTIAL"
            )
        condition_covered = 0
        condition_total = 0
        for info in lines_map.values():
            if info["condition"] is not None:
                condition_covered += info["condition"][0]
                condition_total += info["condition"][1]
                line_conditions_any = True
            if info["branch_flag"]:
                branch_flag_any = True
        branch_pairs_by_file[filename] = (condition_covered, condition_total)
        if builder["method_known_total"] > 0 or builder["method_unknown"] > 0:
            fc.function_total = builder["method_known_total"]
            fc.function_covered = builder["method_covered"]
            fc.function_unknown = builder["method_unknown"]
        files[filename] = fc

    root_line_covered = _parse_int(root_map.get("lines_covered"))
    root_line_valid = _parse_int(root_map.get("lines_valid"))
    root_branch_covered = _parse_int(root_map.get("branches_covered"))
    root_branch_valid = _parse_int(root_map.get("branches_valid"))
    root_branch_attrs = "branches_covered" in root_map or "branches_valid" in root_map
    root_branch_pair: tuple[int, int] | None = None
    if (
        root_branch_covered is not None
        and root_branch_valid is not None
        and 0 <= root_branch_covered <= root_branch_valid
    ):
        root_branch_pair = (root_branch_covered, root_branch_valid)
    fallback_branches: tuple[int, int] | None = None
    branch_measured = False
    branch_unknown_reason: str | None = None
    if line_conditions_any:
        branch_measured = True
        for filename, fc in files.items():
            cov, tot = branch_pairs_by_file.get(filename, (0, 0))
            fc.branch_covered = cov
            fc.branch_total = tot
        if root_branch_pair is not None:
            summed_cov = sum(pair[0] for pair in branch_pairs_by_file.values())
            summed_tot = sum(pair[1] for pair in branch_pairs_by_file.values())
            if root_branch_pair != (summed_cov, summed_tot):
                diagnostics.append(
                    f"Cobertura root branch counts {root_branch_pair} disagree with line "
                    f"condition-coverage sum {(summed_cov, summed_tot)}; line details used"
                )
        elif root_branch_attrs:
            diagnostics.append("Cobertura root branch counts missing/invalid; line details used")
    elif root_branch_pair is not None:
        branch_measured = True
        fallback_branches = root_branch_pair
    elif branch_flag_any or root_branch_attrs:
        branch_measured = True
        branch_unknown_reason = (
            "Cobertura report marks branch coverage but provides no usable branch counts"
        )
        diagnostics.append(branch_unknown_reason)
    else:
        diagnostics.append("Cobertura report has no branch data; branch coverage UNKNOWN")

    fallback_lines: tuple[int, int] | None = None
    if (
        root_line_covered is not None
        and root_line_valid is not None
        and 0 <= root_line_covered <= root_line_valid
    ):
        if derived_line_total > 0:
            if (root_line_covered, root_line_valid) != (
                derived_line_cov,
                derived_line_total,
            ):
                diagnostics.append(
                    f"Cobertura root line counts {(root_line_covered, root_line_valid)} disagree with "
                    f"<line> elements {(derived_line_cov, derived_line_total)}; line elements used"
                )
        else:
            fallback_lines = (root_line_covered, root_line_valid)
    elif derived_line_total == 0 and root_map.get("line_rate") is not None:
        diagnostics.append(
            "Cobertura report has line-rate but no line counts/elements; line coverage UNKNOWN"
        )

    function_measured = any(
        builder["method_known_total"] > 0 or builder["method_unknown"] > 0
        for builder in builders.values()
    )
    if not function_measured:
        diagnostics.append("Cobertura report has no method data; function coverage UNKNOWN")

    return ParsedReport(
        format=FORMAT_COBERTURA,
        tool_name="cobertura",
        tool_version=str(version) if version is not None else None,
        report_timestamp=report_ts,
        timestamp_source="report_metadata" if report_ts else "none",
        report_source_sha=sha,
        report_source_sha_error=sha_error,
        branch_measured=branch_measured,
        function_measured=function_measured,
        files=files,
        fallback_lines=fallback_lines,
        fallback_branches=fallback_branches,
        function_unknown_reason=None if function_measured else "no method data",
        branch_unknown_reason=branch_unknown_reason,
        diagnostics=diagnostics,
        metadata={"root_attributes": root_map},
    )


def _new_lcov_builder(path: str) -> dict[str, Any]:
    return {
        "path": path,
        "lines": {},
        "lf": None,
        "lh": None,
        "branches": {},
        "brf": None,
        "brh": None,
        "functions": {},
        "fnf": None,
        "fnh": None,
        "has_da": False,
        "has_brda": False,
        "has_fn": False,
    }


def parse_lcov(source: Any) -> ParsedReport:
    """Parse an LCOV report, merging repeated SF records without double counting."""
    text = _decode_source(source)
    raw_lines = text.splitlines()
    diagnostics: list[str] = []
    tool_version: str | None = None
    report_ts: datetime | None = None
    sha: str | None = None
    sha_error: str | None = None
    test_names: list[str] = []

    for raw in raw_lines:
        stripped = raw.strip()
        if not stripped.startswith("#"):
            continue
        body = stripped.lstrip("#").strip()
        match = re.match(r"(?i)^lcov\s+version\s*[:=]\s*(.+)$", body)
        if match and tool_version is None:
            tool_version = match.group(1).strip()
            continue
        match = re.match(r"(?i)^tool_version\s*[:=]\s*(.+)$", body)
        if match and tool_version is None:
            tool_version = match.group(1).strip()
            continue
        match = re.match(r"(?i)^timestamp\s*[:=]\s*(.+)$", body)
        if match and report_ts is None:
            report_ts = _parse_report_timestamp(match.group(1).strip())
            continue
        match = re.match(
            r"(?i)^(source_sha|git_sha|commit_sha|git_commit|sha)\s*[:=]\s*(\S+)$", body
        )
        if match:
            key = match.group(1).lower()
            raw_sha = match.group(2).strip()
            if not SHA40_ANY_CASE_RE.match(raw_sha):
                sha_error = f"invalid SHA metadata {key}={raw_sha!r}"
            else:
                normalized = raw_sha.lower()
                if sha is None:
                    sha = normalized
                elif sha != normalized and sha_error is None:
                    sha_error = f"conflicting SHA metadata keys: {sha} != {normalized}"
    if sha_error is not None:
        sha = None

    builders: dict[str, dict[str, Any]] = {}

    def finish_record(record_path: str, record: dict[str, Any], *, ended: bool) -> None:
        if not ended:
            diagnostics.append(
                f"LCOV record for {record_path} missing end_of_record; finalized at next SF/EOF"
            )
        if record["lines"]:
            derived_cov = sum(1 for hits in record["lines"].values() if hits > 0)
            derived_tot = len(record["lines"])
            if record["lf"] is not None and record["lf"] != derived_tot:
                diagnostics.append(
                    f"{record_path}: LF={record['lf']} differs from DA line count {derived_tot}"
                )
            if record["lh"] is not None and record["lh"] != derived_cov:
                diagnostics.append(
                    f"{record_path}: LH={record['lh']} differs from DA hit line count {derived_cov}"
                )
        if record["has_brda"] or record["branches"]:
            derived_cov = sum(1 for covered in record["branches"].values() if covered)
            derived_tot = len(record["branches"])
            if record["brf"] is not None and record["brf"] != derived_tot:
                diagnostics.append(
                    f"{record_path}: BRF={record['brf']} differs from BRDA branch count {derived_tot}"
                )
            if record["brh"] is not None and record["brh"] != derived_cov:
                diagnostics.append(
                    f"{record_path}: BRH={record['brh']} differs from covered BRDA count {derived_cov}"
                )
        if record["functions"]:
            derived_cov = sum(1 for covered in record["functions"].values() if covered)
            derived_tot = len(record["functions"])
            if record["fnf"] is not None and record["fnf"] != derived_tot:
                diagnostics.append(
                    f"{record_path}: FNF={record['fnf']} differs from function count {derived_tot}"
                )
            if record["fnh"] is not None and record["fnh"] != derived_cov:
                diagnostics.append(
                    f"{record_path}: FNH={record['fnh']} differs from covered function count {derived_cov}"
                )
        target = builders.get(record_path)
        if target is not None:
            diagnostics.append(
                f"{record_path}: repeated SF record merged without double counting"
            )
        else:
            target = _new_lcov_builder(record_path)
            builders[record_path] = target
        for line_no, hits in record["lines"].items():
            target["lines"][line_no] = max(target["lines"].get(line_no, 0), max(0, hits))
            target["has_da"] = True
        if not record["lines"] and record["lf"] is not None and record["lh"] is not None:
            if target["lf"] is None:
                target["lf"] = record["lf"]
                target["lh"] = record["lh"]
            elif (target["lf"], target["lh"]) != (record["lf"], record["lh"]):
                diagnostics.append(
                    f"{record_path}: conflicting summary-only LF/LH records; first values kept"
                )
        for key, covered in record["branches"].items():
            target["branches"][key] = bool(target["branches"].get(key, False) or covered)
            target["has_brda"] = True
        if record["brf"] is not None and target["brf"] is None:
            target["brf"] = record["brf"]
            target["brh"] = record["brh"]
        for name, covered in record["functions"].items():
            target["functions"][name] = bool(target["functions"].get(name, False) or covered)
            target["has_fn"] = True
        if record["fnf"] is not None and target["fnf"] is None:
            target["fnf"] = record["fnf"]
            target["fnh"] = record["fnh"]

    current: dict[str, Any] | None = None
    for raw in raw_lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("TN:"):
            name = stripped[3:].strip()
            if name:
                test_names.append(name)
            continue
        if stripped.startswith("SF:"):
            if current is not None:
                finish_record(current["path"], current, ended=False)
            path = _normalize_path(stripped[3:].strip())
            if not path:
                diagnostics.append("LCOV SF record with empty path ignored")
                current = None
            else:
                current = _new_lcov_builder(path)
            continue
        if stripped == "end_of_record":
            if current is None:
                diagnostics.append("LCOV end_of_record without an open SF record ignored")
            else:
                finish_record(current["path"], current, ended=True)
                current = None
            continue
        if current is None:
            if stripped.startswith("VER:"):
                continue
            diagnostics.append(f"LCOV data outside SF record ignored: {stripped[:80]}")
            continue
        key, separator, rest = stripped.partition(":")
        if not separator:
            diagnostics.append(f"LCOV malformed line ignored: {stripped[:80]}")
            continue
        key = key.strip()
        if key == "DA":
            parts = rest.split(",")
            if len(parts) < 2:
                diagnostics.append(f"{current['path']}: malformed DA line ignored")
                continue
            line_no = _parse_int(parts[0])
            hits = _parse_int(parts[1])
            if line_no is None or line_no < 1 or hits is None:
                diagnostics.append(f"{current['path']}: invalid DA line ignored")
                continue
            current["lines"][line_no] = max(
                current["lines"].get(line_no, 0), max(0, hits)
            )
            current["has_da"] = True
        elif key == "LF":
            value = _parse_int(rest)
            if value is None or value < 0:
                diagnostics.append(f"{current['path']}: invalid LF value ignored")
            else:
                current["lf"] = value
        elif key == "LH":
            value = _parse_int(rest)
            if value is None or value < 0:
                diagnostics.append(f"{current['path']}: invalid LH value ignored")
            else:
                current["lh"] = value
        elif key == "BRDA":
            parts = rest.split(",")
            if len(parts) < 4:
                diagnostics.append(f"{current['path']}: malformed BRDA line ignored")
                continue
            line_no = _parse_int(parts[0])
            if line_no is None or line_no < 1:
                diagnostics.append(f"{current['path']}: invalid BRDA line number ignored")
                continue
            block = parts[1].strip()
            branch = parts[2].strip()
            taken_text = parts[3].strip()
            covered = False
            if taken_text not in ("", "-"):
                taken = _parse_int(taken_text)
                covered = bool(taken is not None and taken > 0)
            branch_key = (line_no, block, branch)
            current["branches"][branch_key] = bool(
                current["branches"].get(branch_key, False) or covered
            )
            current["has_brda"] = True
        elif key == "BRF":
            value = _parse_int(rest)
            if value is None or value < 0:
                diagnostics.append(f"{current['path']}: invalid BRF value ignored")
            else:
                current["brf"] = value
        elif key == "BRH":
            value = _parse_int(rest)
            if value is None or value < 0:
                diagnostics.append(f"{current['path']}: invalid BRH value ignored")
            else:
                current["brh"] = value
        elif key == "FN":
            parts = rest.split(",")
            if len(parts) >= 3 and _parse_int(parts[1]) is not None:
                name = ",".join(parts[2:]).strip()
            elif len(parts) >= 2:
                name = ",".join(parts[1:]).strip()
            else:
                name = ""
            if not name:
                diagnostics.append(f"{current['path']}: FN without function name ignored")
                continue
            current["functions"].setdefault(name, False)
            current["has_fn"] = True
        elif key == "FNDA":
            parts = rest.split(",", 1)
            if len(parts) < 2:
                diagnostics.append(f"{current['path']}: malformed FNDA line ignored")
                continue
            count = _parse_int(parts[0])
            name = parts[1].strip()
            if count is None or not name:
                diagnostics.append(f"{current['path']}: invalid FNDA line ignored")
                continue
            current["functions"][name] = bool(
                current["functions"].get(name, False) or count > 0
            )
            current["has_fn"] = True
        elif key == "FNF":
            value = _parse_int(rest)
            if value is None or value < 0:
                diagnostics.append(f"{current['path']}: invalid FNF value ignored")
            else:
                current["fnf"] = value
        elif key == "FNH":
            value = _parse_int(rest)
            if value is None or value < 0:
                diagnostics.append(f"{current['path']}: invalid FNH value ignored")
            else:
                current["fnh"] = value
        elif key in ("VER",):
            continue
        else:
            # Unknown LCOV extensions are ignored; they do not create coverage counts.
            continue
    if current is not None:
        finish_record(current["path"], current, ended=False)

    any_branch_measured = any(
        builder["has_brda"]
        or builder["brf"] is not None
        or builder["brh"] is not None
        for builder in builders.values()
    )
    any_function_measured = any(
        builder["has_fn"]
        or builder["fnf"] is not None
        or builder["fnh"] is not None
        for builder in builders.values()
    )
    files: dict[str, FileCoverage] = {}
    for path in sorted(builders):
        builder = builders[path]
        fc = FileCoverage(path=path)
        if builder["lines"]:
            fc.line_detail = True
            fc.executed_lines = {
                line_no for line_no, hits in builder["lines"].items() if hits > 0
            }
            fc.missing_lines = {
                line_no for line_no, hits in builder["lines"].items() if hits <= 0
            }
        elif builder["lf"] is not None and builder["lh"] is not None:
            if 0 <= builder["lh"] <= builder["lf"]:
                fc.line_covered_fallback = builder["lh"]
                fc.line_total_fallback = builder["lf"]
            else:
                diagnostics.append(f"{path}: LH exceeds LF; line coverage UNKNOWN")
        elif builder["lf"] is not None or builder["lh"] is not None:
            diagnostics.append(f"{path}: LF/LH incomplete; line coverage UNKNOWN")
        else:
            diagnostics.append(f"{path}: no DA/LF/LH records; line coverage UNKNOWN")

        if any_branch_measured:
            if builder["has_brda"] or builder["branches"]:
                fc.branch_covered = sum(
                    1 for covered in builder["branches"].values() if covered
                )
                fc.branch_total = len(builder["branches"])
            elif builder["brf"] is not None and builder["brh"] is not None:
                if 0 <= builder["brh"] <= builder["brf"]:
                    fc.branch_covered = builder["brh"]
                    fc.branch_total = builder["brf"]
                else:
                    diagnostics.append(f"{path}: BRH exceeds BRF; branch coverage UNKNOWN")
            elif builder["brf"] is not None or builder["brh"] is not None:
                diagnostics.append(f"{path}: BRF/BRH incomplete; branch coverage UNKNOWN")
            else:
                fc.branch_covered = 0
                fc.branch_total = 0
        if any_function_measured:
            if builder["functions"]:
                fc.function_covered = sum(
                    1 for covered in builder["functions"].values() if covered
                )
                fc.function_total = len(builder["functions"])
            elif builder["fnf"] is not None and builder["fnh"] is not None:
                if 0 <= builder["fnh"] <= builder["fnf"]:
                    fc.function_covered = builder["fnh"]
                    fc.function_total = builder["fnf"]
                else:
                    diagnostics.append(f"{path}: FNH exceeds FNF; function coverage UNKNOWN")
            elif builder["fnf"] is not None or builder["fnh"] is not None:
                diagnostics.append(f"{path}: FNF/FNH incomplete; function coverage UNKNOWN")
            else:
                fc.function_covered = 0
                fc.function_total = 0
        files[path] = fc

    return ParsedReport(
        format=FORMAT_LCOV,
        tool_name="lcov",
        tool_version=tool_version,
        report_timestamp=report_ts,
        timestamp_source="report_metadata" if report_ts else "none",
        report_source_sha=sha,
        report_source_sha_error=sha_error,
        branch_measured=any_branch_measured,
        function_measured=any_function_measured,
        files=files,
        diagnostics=diagnostics,
        metadata={"test_names": sorted(set(test_names))},
    )


def _normalize_format_hint(format_hint: str | None) -> str | None:
    if format_hint is None:
        return None
    hint = str(format_hint).strip().lower()
    if hint in ("", "auto"):
        return None
    if hint in ("coverage.py-json", "coverage.py", "coveragepy", "json"):
        return FORMAT_COVERAGE_PY
    if hint in ("cobertura-xml", "cobertura", "xml"):
        return FORMAT_COBERTURA
    if hint == "lcov":
        return FORMAT_LCOV
    raise ValueError(f"unsupported report format hint: {format_hint!r}")


def detect_report_format(data: bytes | str, format_hint: str | None = None) -> str:
    hint = _normalize_format_hint(format_hint)
    if hint is not None:
        return hint
    text = data.decode("utf-8-sig", errors="replace") if isinstance(data, bytes) else str(data)
    stripped = text.lstrip()
    if stripped.startswith("{"):
        return FORMAT_COVERAGE_PY
    if stripped.startswith("<"):
        return FORMAT_COBERTURA
    if re.search(r"(?m)^\s*(SF:|TN:|DA:|end_of_record\s*$)", text):
        return FORMAT_LCOV
    raise ReportFormatError("could not detect coverage report format")


def parse_report_bytes(data: bytes | str, format_hint: str | None = None) -> ParsedReport:
    fmt = detect_report_format(data, format_hint)
    if fmt == FORMAT_COVERAGE_PY:
        return parse_coverage_py_json(data)
    if fmt == FORMAT_COBERTURA:
        return parse_cobertura_xml(data)
    if fmt == FORMAT_LCOV:
        return parse_lcov(data)
    raise ReportFormatError(f"unsupported report format: {fmt}")


def parse_report(path: str | Path, format_hint: str | None = None) -> ParsedReport:
    report_path = Path(path)
    try:
        data = report_path.read_bytes()
    except OSError as exc:
        raise CoverageGovernanceError(f"cannot read coverage report {report_path}: {exc}") from exc
    parsed = parse_report_bytes(data, format_hint)
    if parsed.report_timestamp is None:
        try:
            mtime = datetime.fromtimestamp(report_path.stat().st_mtime, tz=timezone.utc)
        except OSError:
            mtime = None
        if mtime is not None:
            parsed.report_timestamp = mtime
            parsed.timestamp_source = "artifact_mtime"
    return parsed


# ---------------------------------------------------------------------------
# Policy profiles
# ---------------------------------------------------------------------------


def default_policy() -> dict[str, Any]:
    return copy.deepcopy(DEFAULT_POLICY)


def _validate_threshold_value(name: str, value: Any) -> int | float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PolicyError(f"threshold {name} must be a number between 0 and 100 or null")
    if value < 0 or value > 100:
        raise PolicyError(f"threshold {name} must be between 0 and 100")
    return value


def normalize_policy(source: Any = None) -> dict[str, Any]:
    policy = default_policy()
    if source is None:
        return policy
    if isinstance(source, (str, Path)):
        path = Path(source)
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except OSError as exc:
            raise PolicyError(f"cannot read policy profile {path}: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise PolicyError(f"invalid policy profile JSON {path}: {exc}") from exc
        source = raw
    if not isinstance(source, Mapping):
        raise PolicyError("policy profile must be a JSON object")

    if "profile_id" in source:
        profile_id = source["profile_id"]
        if not isinstance(profile_id, str) or not profile_id.strip():
            raise PolicyError("policy profile_id must be a non-empty string")
        policy["profile_id"] = profile_id.strip()

    threshold_keys = {
        "line_minimum",
        "branch_minimum",
        "changed_lines_minimum",
        "regression_allowed",
    }
    if "thresholds" in source:
        thresholds = source["thresholds"]
        if not isinstance(thresholds, Mapping):
            raise PolicyError("policy thresholds must be an object")
        for key, value in thresholds.items():
            if key not in threshold_keys:
                raise PolicyError(f"unsupported threshold key: {key}")
            if key == "regression_allowed":
                if not isinstance(value, bool):
                    raise PolicyError("threshold regression_allowed must be boolean")
                policy["thresholds"][key] = value
            else:
                policy["thresholds"][key] = _validate_threshold_value(key, value)

    if "critical" in source:
        critical = source["critical"]
        if not isinstance(critical, Mapping):
            raise PolicyError("policy critical must be an object")
        if "patterns" in critical:
            patterns = critical["patterns"]
            if not isinstance(patterns, list) or any(
                not isinstance(pattern, str) or not pattern.strip() for pattern in patterns
            ):
                raise PolicyError("critical.patterns must be an array of non-empty strings")
            policy["critical"]["patterns"] = [pattern.strip() for pattern in patterns]
        if "thresholds" in critical:
            crit_thresholds = critical["thresholds"]
            if not isinstance(crit_thresholds, Mapping):
                raise PolicyError("critical.thresholds must be an object")
            for key, value in crit_thresholds.items():
                if key not in threshold_keys:
                    raise PolicyError(f"unsupported critical threshold key: {key}")
                if key == "regression_allowed":
                    if not isinstance(value, bool):
                        raise PolicyError("critical regression_allowed must be boolean")
                    policy["critical"]["thresholds"][key] = value
                else:
                    validated = _validate_threshold_value(key, value)
                    if validated is None:
                        validated = policy["thresholds"][key]
                    policy["critical"]["thresholds"][key] = validated

    for key in ("line_minimum", "branch_minimum", "changed_lines_minimum"):
        base_value = policy["thresholds"][key]
        crit_value = policy["critical"]["thresholds"][key]
        if base_value is not None and crit_value is None:
            raise PolicyError(f"critical threshold {key} cannot disable base threshold")
        if base_value is not None and crit_value is not None and crit_value < base_value:
            raise PolicyError(
                f"critical threshold {key} ({crit_value}) must be >= base threshold ({base_value})"
            )
    if policy["thresholds"]["regression_allowed"] is False and policy["critical"]["thresholds"][
        "regression_allowed"
    ] is True:
        raise PolicyError("critical regression policy cannot be laxer than base policy")

    if "exclusions" in source:
        exclusions = source["exclusions"]
        if not isinstance(exclusions, Mapping):
            raise PolicyError("policy exclusions must be an object")
        if "allowed_patterns" in exclusions:
            patterns = exclusions["allowed_patterns"]
            if not isinstance(patterns, list) or any(
                not isinstance(pattern, str) or not pattern.strip() for pattern in patterns
            ):
                raise PolicyError("exclusions.allowed_patterns must be non-empty strings")
            policy["exclusions"]["allowed_patterns"] = [p.strip() for p in patterns]
        if "approved" in exclusions:
            approved_raw = exclusions["approved"]
            if not isinstance(approved_raw, list):
                raise PolicyError("exclusions.approved must be an array")
            approved: list[dict[str, Any]] = []
            for index, item in enumerate(approved_raw):
                if not isinstance(item, Mapping):
                    raise PolicyError(f"exclusions.approved[{index}] must be an object")
                path = item.get("path")
                approved_by = item.get("approved_by")
                if not isinstance(path, str) or not path.strip():
                    raise PolicyError(f"exclusions.approved[{index}].path must be non-empty")
                if not isinstance(approved_by, str) or not approved_by.strip():
                    raise PolicyError(
                        f"exclusions.approved[{index}].approved_by must be non-empty"
                    )
                lines_value = item.get("lines")
                lines: list[int] | None
                if lines_value is None:
                    lines = None
                else:
                    if not isinstance(lines_value, list) or any(
                        isinstance(number, bool)
                        or not isinstance(number, int)
                        or number < 1
                        for number in lines_value
                    ):
                        raise PolicyError(
                            f"exclusions.approved[{index}].lines must be positive integers or null"
                        )
                    lines = sorted(set(lines_value))
                reason = item.get("reason", "")
                reference = item.get("reference", "")
                if not isinstance(reason, str) or not isinstance(reference, str):
                    raise PolicyError(
                        f"exclusions.approved[{index}] reason/reference must be strings"
                    )
                approved.append(
                    {
                        "path": _normalize_path(path),
                        "lines": lines,
                        "approved_by": approved_by.strip(),
                        "reason": reason,
                        "reference": reference.strip(),
                    }
                )
            policy["exclusions"]["approved"] = approved

    if "freshness" in source:
        freshness = source["freshness"]
        if not isinstance(freshness, Mapping):
            raise PolicyError("policy freshness must be an object")
        if "max_age_seconds" in freshness:
            value = freshness["max_age_seconds"]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise PolicyError("freshness.max_age_seconds must be a non-negative number")
            policy["freshness"]["max_age_seconds"] = value

    return policy


def load_policy(source: Any = None) -> dict[str, Any]:
    return normalize_policy(source)


# ---------------------------------------------------------------------------
# Exclusions, changed lines, baseline
# ---------------------------------------------------------------------------


def _evaluate_exclusions(parsed: ParsedReport, policy: Mapping[str, Any]) -> dict[str, Any]:
    allowed_patterns = list(policy["exclusions"]["allowed_patterns"])
    approvals = copy.deepcopy(policy["exclusions"]["approved"])
    files_out: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    total_count = 0

    for path in sorted(parsed.files):
        fc = parsed.files[path]
        lines = sorted(fc.excluded_lines)
        fallback_count = max(0, int(fc.excluded_count_fallback or 0))
        count = len(lines) if lines else fallback_count
        if count <= 0 and not lines:
            continue
        total_count += count
        matched_pattern = _first_matching_pattern(path, allowed_patterns)
        approval_refs: list[str] = []
        status = "AUTHORIZED"
        if matched_pattern is None:
            whole_file_approved = False
            authorized_lines: set[int] = set()
            for approval in approvals:
                if not _matches_pattern(path, approval["path"]):
                    continue
                ref = approval.get("reference") or approval.get("approved_by") or "approval"
                if approval.get("lines") is None:
                    whole_file_approved = True
                    approval_refs.append(ref)
                elif lines:
                    overlap = set(lines) & set(approval["lines"])
                    if overlap:
                        authorized_lines |= overlap
                        approval_refs.append(ref)
            if lines:
                unauthorized_lines = (
                    [] if whole_file_approved else sorted(set(lines) - authorized_lines)
                )
                authorized = whole_file_approved or not unauthorized_lines
            else:
                unauthorized_lines = []
                authorized = whole_file_approved
            if not authorized:
                status = "UNAUTHORIZED"
                violation_lines = unauthorized_lines if lines else []
                violation_count = len(violation_lines) if lines else fallback_count
                if violation_count == 0 and count > 0:
                    violation_count = count
                violations.append(
                    {
                        "path": path,
                        "lines": violation_lines,
                        "count": violation_count,
                        "reason": "excluded_lines_not_matched_by_allowed_pattern_or_approval",
                    }
                )
        files_out.append(
            {
                "path": path,
                "lines": lines,
                "count": count,
                "status": status,
                "matched_pattern": matched_pattern,
                "approval_refs": sorted(set(approval_refs)),
            }
        )

    return {
        "count": total_count,
        "patterns": allowed_patterns,
        "policy_authorized": len(violations) == 0,
        "approvals": approvals,
        "files": files_out,
        "violations": violations,
    }


def _unquote_diff_path(value: str) -> str:
    text = value.strip()
    if text.startswith('"') and text.endswith('"') and len(text) >= 2:
        inner = text[1:-1]
        inner = inner.replace('\\"', '"').replace("\\\\", "\\").replace("\\t", "\t")
        return inner
    return text


def parse_unified_diff(diff_text: str) -> dict[str, list[int]]:
    """Return newly added/modified line numbers per path from a unified diff."""
    lines = str(diff_text).splitlines()
    changed: dict[str, set[int]] = {}
    current_path: str | None = None
    index = 0
    while index < len(lines):
        raw = lines[index]
        if raw.startswith("diff --git "):
            current_path = None
            index += 1
            continue
        if raw.startswith("+++ "):
            target = _unquote_diff_path(raw[4:].split("\t", 1)[0])
            if target == "/dev/null":
                current_path = None
            else:
                if target.startswith("b/"):
                    target = target[2:]
                current_path = _normalize_path(target) or None
            index += 1
            continue
        match = HUNK_RE.match(raw)
        if not match:
            index += 1
            continue
        old_count = int(match.group(2)) if match.group(2) is not None else 1
        new_start = int(match.group(3))
        new_count = int(match.group(4)) if match.group(4) is not None else 1
        old_left = old_count
        new_left = new_count
        new_line = new_start
        index += 1
        while index < len(lines) and (old_left > 0 or new_left > 0):
            line = lines[index]
            if line.startswith("\\"):
                index += 1
                continue
            prefix = line[:1]
            if prefix == "+":
                if current_path is not None:
                    changed.setdefault(current_path, set()).add(new_line)
                new_line += 1
                new_left -= 1
            elif prefix == "-":
                old_left -= 1
            elif prefix == " " or line == "":
                old_left -= 1
                new_left -= 1
                new_line += 1
            else:
                # Unexpected line ends the hunk early; let the outer loop process it.
                break
            index += 1
    return {path: sorted(numbers) for path, numbers in sorted(changed.items())}


def _run_git(repo: Path, args: Sequence[str], timeout: float = 20.0) -> tuple[int, str, str]:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CoverageGovernanceError(f"git command failed: {exc}") from exc
    return result.returncode, result.stdout, result.stderr


def git_changed_lines(
    repo_root: str | Path, baseline_sha: str, source_sha: str
) -> dict[str, list[int]]:
    """Read-only git diff baseline..source; returns added/modified new line numbers."""
    repo = Path(repo_root)
    if not repo.exists():
        raise CoverageGovernanceError(f"repo_root does not exist: {repo}")
    for label, value in (("baseline_sha", baseline_sha), ("source_sha", source_sha)):
        if not _is_int(value) and (
            not isinstance(value, str) or not SHA40_RE.match(value)
        ):
            raise CoverageGovernanceError(
                f"git_changed_lines requires lowercase 40-hex {label}"
            )
    for label, sha in (("baseline", baseline_sha), ("source", source_sha)):
        code, _out, err = _run_git(repo, ["cat-file", "-e", f"{sha}^{{commit}}"])
        if code != 0:
            raise CoverageGovernanceError(
                f"git cannot resolve {label} commit {sha}: {err.strip()[:160]}"
            )
    code, out, err = _run_git(
        repo,
        [
            "diff",
            "--unified=0",
            "--no-color",
            "--no-ext-diff",
            "--no-renames",
            f"{baseline_sha}..{source_sha}",
            "--",
        ],
    )
    if code != 0:
        raise CoverageGovernanceError(f"git diff failed: {err.strip()[:160]}")
    return parse_unified_diff(out)


def _lookup_report_file(
    files: Mapping[str, FileCoverage], path: str, repo_root: str | Path | None = None
) -> tuple[str | None, FileCoverage | None]:
    normalized = _normalize_path(path)
    if normalized in files:
        return normalized, files[normalized]
    if repo_root:
        try:
            repo_norm = _normalize_path(Path(repo_root).resolve())
            if normalized.startswith(repo_norm + "/"):
                relative = normalized[len(repo_norm) + 1 :]
                if relative in files:
                    return relative, files[relative]
        except OSError:
            pass
    candidates: list[str] = []
    for report_path in files:
        report_norm = _normalize_path(report_path)
        if report_norm.endswith("/" + normalized) or normalized.endswith("/" + report_norm):
            candidates.append(report_path)
    if len(candidates) == 1:
        return candidates[0], files[candidates[0]]
    return None, None


def _changed_file_entry(
    path: str,
    changed_count: int,
    status: str,
    numerator: int | None = None,
    denominator: int | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    entry = {
        "path": path,
        "status": status,
        "changed_lines": changed_count,
        "numerator": None,
        "denominator": None,
        "covered": None,
        "total": None,
        "percentage": None,
        "reason": reason,
    }
    if status == "VALUE":
        metric = _metric_value(numerator, denominator)
        if metric["status"] == "VALUE":
            entry.update(
                {
                    "status": "VALUE",
                    "numerator": metric["numerator"],
                    "denominator": metric["denominator"],
                    "covered": metric["covered"],
                    "total": metric["total"],
                    "percentage": metric["percentage"],
                }
            )
        elif metric["status"] == "NOT_APPLICABLE":
            entry.update(
                {
                    "status": "NOT_APPLICABLE",
                    "numerator": 0,
                    "denominator": 0,
                    "covered": 0,
                    "total": 0,
                    "percentage": None,
                    "reason": reason or "no_executable_changed_lines",
                }
            )
        else:
            entry.update({"status": "UNKNOWN", "reason": reason or "invalid_changed_line_counts"})
    return entry


def _changed_lines_doc(
    status: str,
    *,
    numerator: int | None = None,
    denominator: int | None = None,
    source: str = "none",
    changed_files: int | None = None,
    files: list[dict[str, Any]] | None = None,
    unknown_files: list[str] | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    base = {
        "status": status,
        "numerator": None,
        "denominator": None,
        "covered": None,
        "total": None,
        "percentage": None,
        "source": source,
        "changed_files": changed_files,
        "files": list(files or []),
        "unknown_files": sorted(unknown_files or []),
        "reason": reason,
    }
    if status in ("VALUE", "PARTIAL"):
        metric = _metric_value(numerator, denominator, status=status)
        base.update(
            {
                "status": metric["status"],
                "numerator": metric["numerator"],
                "denominator": metric["denominator"],
                "covered": metric["covered"],
                "total": metric["total"],
                "percentage": metric["percentage"],
            }
        )
    elif status == "NOT_APPLICABLE":
        base.update(
            {
                "status": "NOT_APPLICABLE",
                "numerator": 0,
                "denominator": 0,
                "covered": 0,
                "total": 0,
                "percentage": None,
            }
        )
    else:
        base["status"] = status if status in ("UNKNOWN", "NOT_RUN") else "UNKNOWN"
    return base


def compute_changed_lines_coverage(
    parsed: ParsedReport,
    changed_lines: Mapping[str, Sequence[int]],
    *,
    source: str,
    repo_root: str | Path | None = None,
) -> dict[str, Any]:
    """Compute weighted changed-line coverage; files without line data are explicit UNKNOWN."""
    normalized_changes: dict[str, set[int]] = {}
    for path, numbers in changed_lines.items():
        norm = _normalize_path(path)
        if not norm:
            continue
        normalized_changes.setdefault(norm, set()).update(
            number for number in _int_list(numbers) if number > 0
        )
    if not normalized_changes:
        return _changed_lines_doc(
            "NOT_APPLICABLE",
            source=source,
            changed_files=0,
            files=[],
            unknown_files=[],
            reason="diff contains no added or modified lines",
        )

    file_entries: list[dict[str, Any]] = []
    unknown_files: list[str] = []
    representable_covered = 0
    representable_total = 0
    for path in sorted(normalized_changes):
        numbers = normalized_changes[path]
        changed_count = len(numbers)
        lookup_key, fc = _lookup_report_file(parsed.files, path, repo_root)
        if fc is None:
            unknown_files.append(path)
            file_entries.append(
                _changed_file_entry(
                    path,
                    changed_count,
                    "UNKNOWN",
                    reason="file_not_in_coverage_report",
                )
            )
            continue
        if not fc.line_detail:
            unknown_files.append(path)
            file_entries.append(
                _changed_file_entry(
                    path,
                    changed_count,
                    "UNKNOWN",
                    reason="line_level_detail_missing_in_report",
                )
            )
            continue
        executable = fc.executed_lines | fc.missing_lines
        eligible = set(numbers) & executable
        if not eligible:
            file_entries.append(
                _changed_file_entry(
                    path,
                    changed_count,
                    "NOT_APPLICABLE",
                    reason="no_executable_changed_lines",
                )
            )
            continue
        covered = eligible & fc.executed_lines
        representable_covered += len(covered)
        representable_total += len(eligible)
        file_entries.append(
            _changed_file_entry(
                path,
                changed_count,
                "VALUE",
                len(covered),
                len(eligible),
            )
        )

    changed_files = len(normalized_changes)
    if unknown_files:
        if representable_total > 0:
            return _changed_lines_doc(
                "PARTIAL",
                numerator=representable_covered,
                denominator=representable_total,
                source=source,
                changed_files=changed_files,
                files=file_entries,
                unknown_files=unknown_files,
                reason="some changed files have no line-level coverage data; explicit UNKNOWN files listed",
            )
        return _changed_lines_doc(
            "UNKNOWN",
            source=source,
            changed_files=changed_files,
            files=file_entries,
            unknown_files=unknown_files,
            reason="no representable changed lines; changed files lack line-level coverage data",
        )
    if representable_total == 0:
        return _changed_lines_doc(
            "NOT_APPLICABLE",
            source=source,
            changed_files=changed_files,
            files=file_entries,
            unknown_files=[],
            reason="no changed lines were executable in the coverage report",
        )
    return _changed_lines_doc(
        "VALUE",
        numerator=representable_covered,
        denominator=representable_total,
        source=source,
        changed_files=changed_files,
        files=file_entries,
        unknown_files=[],
    )


def _load_baseline_receipt(
    source: Any,
) -> tuple[dict[str, Any] | None, str | None]:
    if source is None:
        return None, None
    if isinstance(source, Mapping):
        data = dict(source)
    else:
        path = Path(source)
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except OSError as exc:
            return None, f"cannot read baseline receipt {path}: {exc}"
        except json.JSONDecodeError as exc:
            return None, f"invalid baseline receipt JSON {path}: {exc}"
    if not isinstance(data, dict):
        return None, "baseline receipt must be a JSON object"
    errors = validate_receipt(data)
    if errors:
        return None, "invalid baseline receipt: " + "; ".join(errors[:3])
    return data, None


def _evaluate_baseline(
    current_summary: Mapping[str, Any],
    *,
    tool_name: str,
    project_id: str,
    repository_id: str,
    test_suite: str,
    baseline_data: Mapping[str, Any] | None,
    baseline_error: str | None,
    explicit_baseline_sha: str | None,
    receipt_baseline_sha: str | None,
) -> tuple[dict[str, Any], bool]:
    candidate_pct = current_summary.get("percentage")
    if baseline_error is not None:
        return (
            {
                "status": "UNKNOWN",
                "comparable": False,
                "baseline_source_sha": receipt_baseline_sha,
                "baseline_percentage": None,
                "candidate_percentage": candidate_pct,
                "delta_percentage_points": None,
                "reason": baseline_error,
            },
            False,
        )
    if baseline_data is None:
        if receipt_baseline_sha is None:
            return (
                {
                    "status": "NOT_RUN",
                    "comparable": False,
                    "baseline_source_sha": None,
                    "baseline_percentage": None,
                    "candidate_percentage": candidate_pct,
                    "delta_percentage_points": None,
                    "reason": "no baseline receipt or baseline SHA supplied",
                },
                False,
            )
        return (
            {
                "status": "NOT_RUN",
                "comparable": False,
                "baseline_source_sha": receipt_baseline_sha,
                "baseline_percentage": None,
                "candidate_percentage": candidate_pct,
                "delta_percentage_points": None,
                "reason": "baseline SHA declared but no baseline receipt supplied",
            },
            False,
        )

    base_summary = baseline_data.get("summary") if isinstance(baseline_data.get("summary"), Mapping) else {}
    base_sha = baseline_data.get("source_sha")
    base_pct = base_summary.get("percentage")
    reasons: list[str] = []
    if explicit_baseline_sha is not None and base_sha != explicit_baseline_sha:
        reasons.append("baseline receipt source_sha does not match baseline_sha argument")
    if not isinstance(base_sha, str) or not SHA40_RE.match(base_sha):
        reasons.append("baseline receipt has no valid source_sha")
    if baseline_data.get("project_id") != project_id:
        reasons.append("project_id mismatch")
    if baseline_data.get("repository_id") != repository_id:
        reasons.append("repository_id mismatch")
    if baseline_data.get("test_suite") != test_suite:
        reasons.append("test_suite mismatch")
    base_tool = (
        baseline_data.get("tool", {}).get("name")
        if isinstance(baseline_data.get("tool"), Mapping)
        else None
    )
    if base_tool != tool_name:
        reasons.append(f"tool mismatch ({base_tool!r} != {tool_name!r})")
    if base_summary.get("unit") != "lines":
        reasons.append("baseline summary unit is not lines")
    if base_summary.get("status") != "VALUE" or base_pct is None:
        reasons.append("baseline summary coverage unavailable or partial")
    if current_summary.get("status") != "VALUE" or candidate_pct is None:
        reasons.append("candidate summary coverage unavailable or partial")
    base_num = base_summary.get("numerator")
    base_den = base_summary.get("denominator")
    cand_num = current_summary.get("numerator")
    cand_den = current_summary.get("denominator")
    if not (
        _is_int(base_num)
        and _is_int(base_den)
        and _is_int(cand_num)
        and _is_int(cand_den)
        and base_den > 0
        and cand_den > 0
    ):
        reasons.append("missing numerator/denominator counts for delta")
    if reasons:
        return (
            {
                "status": "INCOMPARABLE",
                "comparable": False,
                "baseline_source_sha": base_sha if isinstance(base_sha, str) else receipt_baseline_sha,
                "baseline_percentage": base_pct if isinstance(base_pct, (int, float)) else None,
                "candidate_percentage": candidate_pct if isinstance(candidate_pct, (int, float)) else None,
                "delta_percentage_points": None,
                "reason": "; ".join(reasons),
            },
            False,
        )
    exact_delta = ((cand_num / cand_den) - (base_num / base_den)) * 100.0
    delta = round(exact_delta, 2)
    regression = exact_delta < 0
    return (
        {
            "status": "VALUE",
            "comparable": True,
            "baseline_source_sha": base_sha,
            "baseline_percentage": round(base_pct, 2),
            "candidate_percentage": round(candidate_pct, 2),
            "delta_percentage_points": delta,
            "reason": None,
        },
        regression,
    )


# ---------------------------------------------------------------------------
# Gate evaluation and receipt construction
# ---------------------------------------------------------------------------


def _threshold_check(
    check_id: str,
    metric: Mapping[str, Any],
    threshold: Any,
    label: str,
) -> dict[str, Any]:
    status = metric.get("status", "UNKNOWN")
    if threshold is None:
        return {
            "id": check_id,
            "status": "NOT_APPLICABLE",
            "actual": metric.get("percentage"),
            "threshold": None,
            "detail": f"{label}: threshold disabled by policy",
        }
    if status in ("VALUE", "PARTIAL"):
        actual = metric.get("percentage")
        passed = isinstance(actual, (int, float)) and actual + 1e-9 >= float(threshold)
        if not passed:
            return {
                "id": check_id,
                "status": "FAIL",
                "actual": actual,
                "threshold": threshold,
                "detail": f"{label}: {actual}% is below required minimum {threshold}%",
            }
        if status == "PARTIAL":
            return {
                "id": check_id,
                "status": "PARTIAL",
                "actual": actual,
                "threshold": threshold,
                "detail": f"{label}: {actual}% meets {threshold}% but coverage data is partial",
            }
        return {
            "id": check_id,
            "status": "PASS",
            "actual": actual,
            "threshold": threshold,
            "detail": f"{label}: {actual}% meets required minimum {threshold}%",
        }
    if status == "NOT_APPLICABLE":
        return {
            "id": check_id,
            "status": "NOT_APPLICABLE",
            "actual": None,
            "threshold": threshold,
            "detail": f"{label}: not applicable (no measurable items)",
        }
    if status == "NOT_RUN":
        return {
            "id": check_id,
            "status": "NOT_RUN",
            "actual": None,
            "threshold": threshold,
            "detail": f"{label}: NOT_RUN; threshold {threshold}% cannot be evaluated",
        }
    return {
        "id": check_id,
        "status": "UNKNOWN",
        "actual": None,
        "threshold": threshold,
        "detail": f"{label}: UNKNOWN (not reported as zero); threshold {threshold}% cannot be evaluated",
    }


def _git_list_files(
    repo_root: str | Path, source_sha: str
) -> tuple[list[str] | None, str | None]:
    if not source_sha or not SHA40_RE.match(source_sha):
        return None, "invalid source_sha for repository file scan"
    repo = Path(repo_root)
    code, out, err = _run_git(repo, ["ls-tree", "-r", "--name-only", source_sha])
    if code != 0:
        return None, err.strip()[:160]
    return [_normalize_path(line.strip()) for line in out.splitlines() if line.strip()], None


def _metric_from_changed_entry(entry: Mapping[str, Any] | None) -> dict[str, Any]:
    if entry is None:
        return _metric_unknown("NOT_RUN")
    status = entry.get("status")
    if status == "VALUE":
        return _metric_value(entry.get("numerator"), entry.get("denominator"))
    if status == "NOT_APPLICABLE":
        return _metric_not_applicable()
    return _metric_unknown("UNKNOWN")


def _evaluate_critical_modules(
    parsed: ParsedReport,
    policy: Mapping[str, Any],
    changed_lines_map: Mapping[str, Sequence[int]] | None,
    changed_doc: Mapping[str, Any],
    repo_root: str | Path | None,
    source_sha: str | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    patterns = list(policy["critical"]["patterns"])
    if not patterns:
        return [], [], []
    critical_thresholds = policy["critical"]["thresholds"]
    diagnostics: list[str] = []
    critical_paths: set[str] = set()
    for report_path in parsed.files:
        if _first_matching_pattern(report_path, patterns):
            critical_paths.add(_normalize_path(report_path))
    if changed_lines_map:
        for changed_path in changed_lines_map:
            normalized = _normalize_path(changed_path)
            if _first_matching_pattern(normalized, patterns):
                critical_paths.add(normalized)
    if repo_root is not None and source_sha is not None:
        listed, error = _git_list_files(repo_root, source_sha)
        if listed is None:
            diagnostics.append(f"critical module repository scan failed: {error}")
        else:
            for tracked_path in listed:
                if _first_matching_pattern(tracked_path, patterns):
                    critical_paths.add(tracked_path)

    changed_by_path: dict[str, Mapping[str, Any]] = {}
    for entry in changed_doc.get("files", []):
        changed_by_path[_normalize_path(entry.get("path"))] = entry

    entries: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    for path in sorted(critical_paths):
        matched_pattern = _first_matching_pattern(path, patterns)
        lookup_key, fc = _lookup_report_file(parsed.files, path, repo_root)
        if fc is None:
            reason = "critical_module_not_in_coverage_report"
            entries.append(
                {
                    "path": path,
                    "matched_pattern": matched_pattern,
                    "status": "FAIL",
                    "reason": reason,
                    "line": _metric_unknown("UNKNOWN"),
                    "branch": _metric_unknown("UNKNOWN"),
                    "changed_lines": _metric_unknown("UNKNOWN"),
                }
            )
            checks.append(
                {
                    "id": f"critical_uncovered:{path}",
                    "status": "FAIL",
                    "actual": None,
                    "threshold": critical_thresholds["line_minimum"],
                    "detail": f"critical module {path}: no coverage data in report",
                }
            )
            continue

        line_metric = _file_line_metric(fc)
        branch_metric = _file_branch_metric(fc, parsed)
        changed_entry = changed_by_path.get(path) or changed_by_path.get(lookup_key or "")
        changed_metric = _metric_from_changed_entry(changed_entry)
        changed_is_tracked = changed_entry is not None or (
            changed_lines_map is not None
            and (
                path in {_normalize_path(p) for p in changed_lines_map}
                or lookup_key in changed_lines_map
            )
        )

        line_check = _threshold_check(
            f"critical_line:{path}",
            line_metric,
            critical_thresholds["line_minimum"],
            f"critical module {path} line coverage",
        )
        branch_check = _threshold_check(
            f"critical_branch:{path}",
            branch_metric,
            critical_thresholds["branch_minimum"],
            f"critical module {path} branch coverage",
        )
        local_checks = [line_check, branch_check]
        if changed_is_tracked:
            changed_check = _threshold_check(
                f"critical_changed_lines:{path}",
                changed_metric,
                critical_thresholds["changed_lines_minimum"],
                f"critical module {path} changed-lines coverage",
            )
            local_checks.append(changed_check)
        checks.extend(local_checks)
        local_statuses = [check["status"] for check in local_checks]
        if "FAIL" in local_statuses:
            entry_status = "FAIL"
            entry_reason = "critical_module_threshold_failed"
        elif any(status in ("PARTIAL", "UNKNOWN", "NOT_RUN") for status in local_statuses):
            entry_status = "PARTIAL"
            entry_reason = "critical_module_coverage_partial_or_unknown"
        else:
            entry_status = "PASS"
            entry_reason = None
        entries.append(
            {
                "path": path,
                "matched_pattern": matched_pattern,
                "status": entry_status,
                "reason": entry_reason,
                "line": line_metric,
                "branch": branch_metric,
                "changed_lines": changed_metric,
            }
        )
    return entries, checks, diagnostics


def _regression_check(
    baseline_delta: Mapping[str, Any],
    regression_flag: bool,
    regression_allowed: bool,
    baseline_declared: bool,
) -> dict[str, Any]:
    status = baseline_delta.get("status")
    if status == "VALUE" and baseline_delta.get("comparable"):
        delta = baseline_delta.get("delta_percentage_points")
        sha = baseline_delta.get("baseline_source_sha")
        if regression_flag and not regression_allowed:
            return {
                "id": "coverage_regression",
                "status": "FAIL",
                "actual": delta,
                "threshold": 0,
                "detail": (
                    f"coverage regressed by {delta} percentage points vs comparable baseline "
                    f"{sha}; regression_allowed=false"
                ),
            }
        if regression_flag and regression_allowed:
            return {
                "id": "coverage_regression",
                "status": "PASS",
                "actual": delta,
                "threshold": None,
                "detail": (
                    f"coverage regressed by {delta} percentage points vs baseline {sha}, "
                    "but regression_allowed=true"
                ),
            }
        return {
            "id": "coverage_regression",
            "status": "PASS",
            "actual": delta,
            "threshold": None,
            "detail": f"coverage delta {delta} percentage points vs comparable baseline {sha}; no regression",
        }
    if status == "NOT_RUN" and not baseline_declared:
        return {
            "id": "coverage_regression",
            "status": "NOT_APPLICABLE",
            "actual": None,
            "threshold": None,
            "detail": f"no baseline declared: {baseline_delta.get('reason')}",
        }
    return {
        "id": "coverage_regression",
        "status": "UNKNOWN" if status in ("UNKNOWN", "INCOMPARABLE") else "NOT_RUN",
        "actual": None,
        "threshold": None,
        "detail": f"baseline comparison unavailable ({status}): {baseline_delta.get('reason')}",
    }


def _freshness_doc(
    parsed: ParsedReport | None, observed_dt: datetime, observed_str: str, policy: Mapping[str, Any]
) -> tuple[dict[str, Any], list[str]]:
    max_age = policy["freshness"]["max_age_seconds"]
    diagnostics: list[str] = []
    if parsed is None or parsed.report_timestamp is None:
        return (
            {
                "status": "UNKNOWN",
                "observed_at_utc": observed_str,
                "report_timestamp_utc": None,
                "age_seconds": None,
                "max_age_seconds": max_age,
                "timestamp_source": "none",
            },
            diagnostics,
        )
    report_dt = parsed.report_timestamp.astimezone(timezone.utc)
    age = int(max(0.0, (observed_dt - report_dt).total_seconds()))
    if report_dt > observed_dt:
        diagnostics.append("report timestamp is after observed_at; age clamped to 0")
    status = "FRESH" if age <= max_age else "STALE"
    source = parsed.timestamp_source
    if source not in ("report_metadata", "artifact_mtime"):
        source = "report_metadata"
    return (
        {
            "status": status,
            "observed_at_utc": observed_str,
            "report_timestamp_utc": _format_utc(report_dt),
            "age_seconds": age,
            "max_age_seconds": max_age,
            "timestamp_source": source,
        },
        diagnostics,
    )


def _receipt_id(
    *,
    project_id: str,
    repository_id: str,
    source_sha: str | None,
    baseline_sha: str | None,
    test_suite: str,
    artifact_sha256: str | None,
    observed_at_utc: str,
) -> str:
    seed = json.dumps(
        {
            "schema": SCHEMA,
            "project_id": project_id,
            "repository_id": repository_id,
            "source_sha": source_sha,
            "baseline_sha": baseline_sha,
            "test_suite": test_suite,
            "artifact_sha256": artifact_sha256,
            "observed_at_utc": observed_at_utc,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return "cr-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def _empty_exclusions(policy: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "count": 0,
        "patterns": list(policy["exclusions"]["allowed_patterns"]),
        "policy_authorized": True,
        "approvals": copy.deepcopy(policy["exclusions"]["approved"]),
        "files": [],
        "violations": [],
    }


def _placeholder_receipt(
    *,
    status: str,
    metric_status: str,
    project_id: str,
    repository_id: str,
    source_sha: str | None,
    baseline_sha: str | None,
    pipeline_id: str | None,
    test_suite: str,
    policy: Mapping[str, Any],
    observed_str: str,
    artifact_ref: str | None,
    artifact_sha256: str | None,
    evidence_ref: str | None,
    reason: str,
    tool: Mapping[str, Any] | None = None,
    verification_status: str = "NO_REPORT",
    verification_basis: str = "none",
    report_source_sha: str | None = None,
    freshness: Mapping[str, Any] | None = None,
    exclusions: Mapping[str, Any] | None = None,
    gate_checks: list[dict[str, Any]] | None = None,
    diagnostics: list[str] | None = None,
    baseline_delta: Mapping[str, Any] | None = None,
    regression_flag: bool = False,
    duplicates: list[dict[str, Any]] | None = None,
    critical_modules: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if metric_status not in ("NOT_RUN", "UNKNOWN"):
        metric_status = "UNKNOWN"
    empty_metric = _metric_unknown(metric_status)
    summary = _summary_metric(empty_metric)
    breakouts = {
        "line": _metric_unknown(metric_status),
        "branch": _metric_unknown(metric_status),
        "function": _metric_unknown(metric_status),
    }
    changed = _changed_lines_doc(
        metric_status,
        source="none",
        changed_files=None,
        files=[],
        unknown_files=[],
        reason=reason,
    )
    effective_tool = dict(tool) if tool is not None else {
        "name": "none",
        "version": None,
        "format": FORMAT_NONE,
    }
    effective_freshness = (
        dict(freshness)
        if freshness is not None
        else {
            "status": "UNKNOWN",
            "observed_at_utc": observed_str,
            "report_timestamp_utc": None,
            "age_seconds": None,
            "max_age_seconds": policy["freshness"]["max_age_seconds"],
            "timestamp_source": "none",
        }
    )
    effective_exclusions = (
        dict(exclusions) if exclusions is not None else _empty_exclusions(policy)
    )
    effective_delta = (
        dict(baseline_delta)
        if baseline_delta is not None
        else {
            "status": "NOT_RUN",
            "comparable": False,
            "baseline_source_sha": baseline_sha,
            "baseline_percentage": None,
            "candidate_percentage": None,
            "delta_percentage_points": None,
            "reason": reason,
        }
    )
    checks = (
        list(gate_checks)
        if gate_checks is not None
        else [
            {
                "id": "coverage_report",
                "status": status if status in ("NOT_RUN", "UNKNOWN", "BLOCKED") else "UNKNOWN",
                "actual": None,
                "threshold": None,
                "detail": reason,
            }
        ]
    )
    receipt_id = _receipt_id(
        project_id=project_id,
        repository_id=repository_id,
        source_sha=source_sha,
        baseline_sha=baseline_sha,
        test_suite=test_suite,
        artifact_sha256=artifact_sha256,
        observed_at_utc=observed_str,
    )
    return {
        "schema": SCHEMA,
        "receipt_id": receipt_id,
        "project_id": project_id,
        "repository_id": repository_id,
        "source_sha": source_sha,
        "baseline_sha": baseline_sha,
        "pipeline_id": pipeline_id,
        "test_suite": test_suite,
        "tool": effective_tool,
        "summary": summary,
        "breakouts": breakouts,
        "changed_lines": changed,
        "exclusions": effective_exclusions,
        "policy": copy.deepcopy(dict(policy)),
        "critical_modules": list(critical_modules or []),
        "baseline_delta": effective_delta,
        "regression_flag": bool(regression_flag),
        "gate_checks": checks,
        "gate_status": status,
        "status": status,
        "artifact_ref": artifact_ref,
        "artifact_sha256": artifact_sha256,
        "evidence_ref": evidence_ref if evidence_ref is not None else f"coverage-receipt:{receipt_id}",
        "observed_at_utc": observed_str,
        "freshness": effective_freshness,
        "verification": {
            "status": verification_status,
            "basis": verification_basis,
            "report_source_sha": report_source_sha,
            "candidate_source_sha": source_sha,
        },
        "duplicates": list(duplicates or []),
        "diagnostics": sorted(set(diagnostics or [])),
    }


def _load_artifacts(
    report_list: Sequence[str | Path], format_hint: str | None
) -> tuple[list[_LoadedArtifact], list[str]]:
    loaded: list[_LoadedArtifact] = []
    errors: list[str] = []
    for item in report_list:
        ref = str(item)
        path = Path(item)
        try:
            raw = path.read_bytes()
        except OSError as exc:
            errors.append(f"report {ref}: cannot read: {exc}")
            continue
        digest = hashlib.sha256(raw).hexdigest()
        try:
            parsed = parse_report_bytes(raw, format_hint)
            if parsed.report_timestamp is None:
                try:
                    mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
                except OSError:
                    mtime = None
                if mtime is not None:
                    parsed.report_timestamp = mtime
                    parsed.timestamp_source = "artifact_mtime"
        except CoverageGovernanceError as exc:
            errors.append(f"report {ref}: {exc}")
            continue
        loaded.append(
            _LoadedArtifact(
                path_ref=ref,
                path=path,
                sha256=digest,
                byte_size=len(raw),
                parsed=parsed,
            )
        )
    return loaded, errors


def _timestamp_sort_key(value: datetime | None) -> float:
    if value is None:
        return 0.0
    return value.astimezone(timezone.utc).timestamp()


def collect_coverage_receipt(
    reports: Sequence[str | Path] | str | Path | None = None,
    *,
    project_id: str,
    repository_id: str,
    source_sha: str | None = None,
    baseline_sha: str | None = None,
    pipeline_id: str | None = None,
    test_suite: str = "default",
    policy: Mapping[str, Any] | str | Path | None = None,
    baseline_receipt: Mapping[str, Any] | str | Path | None = None,
    repo_root: str | Path | None = None,
    unified_diff: str | None = None,
    observed_at: str | datetime | None = None,
    artifact_ref: str | None = None,
    evidence_ref: str | None = None,
    format_hint: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """Build a schema-conformant coverage governance receipt."""
    if not isinstance(project_id, str) or not project_id.strip():
        raise ValueError("project_id must be a non-empty string")
    if not isinstance(repository_id, str) or not repository_id.strip():
        raise ValueError("repository_id must be a non-empty string")
    project_id = project_id.strip()
    repository_id = repository_id.strip()
    test_suite = (test_suite or "default").strip() if isinstance(test_suite, str) else "default"
    if not test_suite:
        test_suite = "default"
    normalized_policy = normalize_policy(policy)
    observed_dt = (
        _parse_iso_utc(observed_at)
        if observed_at is not None
        else datetime.now(timezone.utc).replace(microsecond=0)
    )
    observed_str = _format_utc(observed_dt)
    normalized_source_sha = _normalize_sha_argument(source_sha, "source_sha")
    normalized_baseline_arg = _normalize_sha_argument(baseline_sha, "baseline_sha")

    if reports is None:
        report_list: list[str | Path] = []
    elif isinstance(reports, (str, Path)):
        report_list = [reports]
    else:
        report_list = list(reports)

    baseline_data, baseline_error = _load_baseline_receipt(baseline_receipt)
    baseline_receipt_sha: str | None = None
    if isinstance(baseline_data, Mapping):
        candidate_sha = baseline_data.get("source_sha")
        if isinstance(candidate_sha, str) and SHA40_RE.match(candidate_sha):
            baseline_receipt_sha = candidate_sha
    receipt_baseline_sha = normalized_baseline_arg or baseline_receipt_sha
    baseline_declared = baseline_receipt is not None or normalized_baseline_arg is not None

    if report_list and normalized_source_sha is None:
        raise ValueError("source_sha is required when coverage reports are supplied")

    if not report_list:
        placeholder_reason = reason or "no coverage report supplied"
        delta = {
            "status": "NOT_RUN",
            "comparable": False,
            "baseline_source_sha": receipt_baseline_sha,
            "baseline_percentage": None,
            "candidate_percentage": None,
            "delta_percentage_points": None,
            "reason": "no coverage report supplied",
        }
        return _placeholder_receipt(
            status="NOT_RUN",
            metric_status="NOT_RUN",
            project_id=project_id,
            repository_id=repository_id,
            source_sha=normalized_source_sha,
            baseline_sha=receipt_baseline_sha,
            pipeline_id=pipeline_id,
            test_suite=test_suite,
            policy=normalized_policy,
            observed_str=observed_str,
            artifact_ref=artifact_ref,
            artifact_sha256=None,
            evidence_ref=evidence_ref,
            reason=placeholder_reason,
            diagnostics=[placeholder_reason] + ([reason] if reason and reason != placeholder_reason else []),
            baseline_delta=delta,
        )

    loaded, load_errors = _load_artifacts(report_list, format_hint)
    if not loaded:
        placeholder_reason = reason or "coverage report artifact could not be parsed"
        diagnostics = list(load_errors)
        if reason:
            diagnostics.append(reason)
        if not diagnostics:
            diagnostics.append(placeholder_reason)
        return _placeholder_receipt(
            status="UNKNOWN",
            metric_status="UNKNOWN",
            project_id=project_id,
            repository_id=repository_id,
            source_sha=normalized_source_sha,
            baseline_sha=receipt_baseline_sha,
            pipeline_id=pipeline_id,
            test_suite=test_suite,
            policy=normalized_policy,
            observed_str=observed_str,
            artifact_ref=artifact_ref if artifact_ref is not None else str(report_list[0]),
            artifact_sha256=None,
            evidence_ref=evidence_ref,
            reason=placeholder_reason,
            verification_status="UNVERIFIED",
            verification_basis="none",
            diagnostics=diagnostics,
            gate_checks=[
                {
                    "id": "coverage_report",
                    "status": "UNKNOWN",
                    "actual": None,
                    "threshold": None,
                    "detail": "; ".join(load_errors) or placeholder_reason,
                }
            ],
            baseline_delta={
                "status": "NOT_RUN",
                "comparable": False,
                "baseline_source_sha": receipt_baseline_sha,
                "baseline_percentage": None,
                "candidate_percentage": None,
                "delta_percentage_points": None,
                "reason": "no parsed coverage report",
            },
        )

    # Reject any report whose embedded SHA metadata is invalid or mismatched.
    sorted_loaded_for_sha = sorted(loaded, key=lambda a: (a.path_ref, a.sha256))
    for artifact in sorted_loaded_for_sha:
        parsed = artifact.parsed
        if parsed.report_source_sha_error:
            rejection = parsed.report_source_sha_error
            freshness, freshness_diag = _freshness_doc(
                parsed, observed_dt, observed_str, normalized_policy
            )
            diagnostics = [rejection] + list(load_errors) + list(parsed.diagnostics) + freshness_diag
            if reason:
                diagnostics.append(reason)
            return _placeholder_receipt(
                status="BLOCKED",
                metric_status="UNKNOWN",
                project_id=project_id,
                repository_id=repository_id,
                source_sha=normalized_source_sha,
                baseline_sha=receipt_baseline_sha,
                pipeline_id=pipeline_id,
                test_suite=test_suite,
                policy=normalized_policy,
                observed_str=observed_str,
                artifact_ref=artifact_ref if artifact_ref is not None else artifact.path_ref,
                artifact_sha256=artifact.sha256,
                evidence_ref=evidence_ref,
                reason=rejection,
                tool={
                    "name": parsed.tool_name,
                    "version": parsed.tool_version,
                    "format": parsed.format,
                },
                verification_status="INVALID",
                verification_basis="report_metadata",
                report_source_sha=None,
                freshness=freshness,
                exclusions=_evaluate_exclusions(parsed, normalized_policy),
                gate_checks=[
                    {
                        "id": "exact_sha_verification",
                        "status": "BLOCKED",
                        "actual": None,
                        "threshold": normalized_source_sha,
                        "detail": rejection,
                    }
                ],
                diagnostics=diagnostics,
                baseline_delta={
                    "status": "NOT_RUN",
                    "comparable": False,
                    "baseline_source_sha": receipt_baseline_sha,
                    "baseline_percentage": None,
                    "candidate_percentage": None,
                    "delta_percentage_points": None,
                    "reason": "candidate report rejected by SHA verification",
                },
            )
        if parsed.report_source_sha and parsed.report_source_sha != normalized_source_sha:
            rejection = (
                f"report source_sha {parsed.report_source_sha} does not match candidate "
                f"source_sha {normalized_source_sha} (stale/mismatched report rejected)"
            )
            freshness, freshness_diag = _freshness_doc(
                parsed, observed_dt, observed_str, normalized_policy
            )
            diagnostics = [rejection] + list(load_errors) + list(parsed.diagnostics) + freshness_diag
            if reason:
                diagnostics.append(reason)
            return _placeholder_receipt(
                status="BLOCKED",
                metric_status="UNKNOWN",
                project_id=project_id,
                repository_id=repository_id,
                source_sha=normalized_source_sha,
                baseline_sha=receipt_baseline_sha,
                pipeline_id=pipeline_id,
                test_suite=test_suite,
                policy=normalized_policy,
                observed_str=observed_str,
                artifact_ref=artifact_ref if artifact_ref is not None else artifact.path_ref,
                artifact_sha256=artifact.sha256,
                evidence_ref=evidence_ref,
                reason=rejection,
                tool={
                    "name": parsed.tool_name,
                    "version": parsed.tool_version,
                    "format": parsed.format,
                },
                verification_status="MISMATCH",
                verification_basis="report_metadata",
                report_source_sha=parsed.report_source_sha,
                freshness=freshness,
                exclusions=_evaluate_exclusions(parsed, normalized_policy),
                gate_checks=[
                    {
                        "id": "exact_sha_verification",
                        "status": "BLOCKED",
                        "actual": parsed.report_source_sha,
                        "threshold": normalized_source_sha,
                        "detail": rejection,
                    }
                ],
                diagnostics=diagnostics,
                baseline_delta={
                    "status": "NOT_RUN",
                    "comparable": False,
                    "baseline_source_sha": receipt_baseline_sha,
                    "baseline_percentage": None,
                    "candidate_percentage": None,
                    "delta_percentage_points": None,
                    "reason": "candidate report rejected by SHA verification",
                },
            )

    # Deduplicate by artifact digest, then by (tool, source_sha, test_suite).
    sorted_loaded = sorted(loaded, key=lambda a: (a.sha256, a.path_ref))
    by_digest: dict[str, _LoadedArtifact] = {}
    duplicates: list[dict[str, Any]] = []
    for artifact in sorted_loaded:
        if artifact.sha256 in by_digest:
            duplicates.append(
                {
                    "artifact_ref": artifact.path_ref,
                    "sha256": artifact.sha256,
                    "reason": "identical_artifact_digest",
                    "selected": False,
                }
            )
            continue
        by_digest[artifact.sha256] = artifact
    unique_artifacts = list(by_digest.values())
    groups: dict[tuple[str, str | None, str], list[_LoadedArtifact]] = {}
    for artifact in unique_artifacts:
        key = (artifact.parsed.tool_name, normalized_source_sha, test_suite)
        groups.setdefault(key, []).append(artifact)
    selected_groups: list[tuple[tuple[str, str | None, str], _LoadedArtifact]] = []
    conflict_detected = False
    for key in sorted(groups):
        items = sorted(
            groups[key],
            key=lambda a: (
                _timestamp_sort_key(a.parsed.report_timestamp),
                a.sha256,
            ),
            reverse=True,
        )
        winner = items[0]
        for other in items[1:]:
            conflict_detected = True
            duplicates.append(
                {
                    "artifact_ref": other.path_ref,
                    "sha256": other.sha256,
                    "reason": "conflicting_artifact_for_dedupe_key",
                    "selected": False,
                }
            )
        selected_groups.append((key, winner))
    incompatible_groups = False
    if len(selected_groups) > 1:
        incompatible_groups = True
        selected_groups.sort(key=lambda item: (item[0], item[1].sha256))
        selected = selected_groups[0][1]
        for _key, other in selected_groups[1:]:
            duplicates.append(
                {
                    "artifact_ref": other.path_ref,
                    "sha256": other.sha256,
                    "reason": "incompatible_report_group_ignored",
                    "selected": False,
                }
            )
    else:
        selected = selected_groups[0][1]
    duplicates.sort(key=lambda item: (item["artifact_ref"], item["sha256"], item["reason"]))

    parsed = selected.parsed
    diagnostics: list[str] = list(load_errors) + list(parsed.diagnostics)
    if load_errors:
        diagnostics.append("one or more supplied reports could not be read/parsed and were excluded")
    if conflict_detected:
        diagnostics.append(
            "conflicting report artifacts shared the same dedupe key; deterministic winner selected"
        )
    if incompatible_groups:
        diagnostics.append(
            "multiple incompatible report groups supplied; one deterministic primary selected"
        )
    if not parsed.report_source_sha:
        diagnostics.append(
            "report has no embedded source SHA; bound by explicit source_sha argument"
        )
    if reason:
        diagnostics.append(reason)

    metrics = aggregate_metrics(parsed)
    summary = _summary_metric(metrics["line"], unit="lines")
    breakouts = {
        "line": dict(metrics["line"]),
        "branch": dict(metrics["branch"]),
        "function": dict(metrics["function"]),
    }
    exclusions = _evaluate_exclusions(parsed, normalized_policy)
    freshness, freshness_diag = _freshness_doc(
        parsed, observed_dt, observed_str, normalized_policy
    )
    diagnostics.extend(freshness_diag)

    baseline_delta, regression_flag = _evaluate_baseline(
        summary,
        tool_name=parsed.tool_name,
        project_id=project_id,
        repository_id=repository_id,
        test_suite=test_suite,
        baseline_data=baseline_data,
        baseline_error=baseline_error,
        explicit_baseline_sha=normalized_baseline_arg,
        receipt_baseline_sha=receipt_baseline_sha,
    )

    changed_map: dict[str, list[int]] | None = None
    changed_source = "none"
    changed_error: str | None = None
    changed_requested = False
    changed_unavailable_reason: str | None = None
    if unified_diff is not None:
        changed_requested = True
        changed_source = "unified_diff"
        try:
            changed_map = parse_unified_diff(unified_diff)
        except Exception as exc:  # noqa: BLE001 - convert to UNKNOWN evidence
            changed_error = str(exc)
    elif receipt_baseline_sha is not None:
        if repo_root is not None:
            changed_requested = True
            changed_source = "git_diff"
            try:
                changed_map = git_changed_lines(
                    repo_root, receipt_baseline_sha, normalized_source_sha or ""
                )
            except CoverageGovernanceError as exc:
                changed_error = str(exc)
        elif normalized_baseline_arg is not None:
            changed_requested = True
            changed_unavailable_reason = (
                "baseline_sha provided without repo_root or unified diff; changed-line coverage not computed"
            )

    if changed_error is not None:
        changed_doc = _changed_lines_doc(
            "UNKNOWN",
            source=changed_source,
            changed_files=None,
            files=[],
            unknown_files=[],
            reason=f"changed-line coverage unavailable: {changed_error}",
        )
        diagnostics.append(f"changed-line coverage unavailable: {changed_error}")
    elif changed_map is not None:
        changed_doc = compute_changed_lines_coverage(
            parsed, changed_map, source=changed_source, repo_root=repo_root
        )
    else:
        changed_doc = _changed_lines_doc(
            "NOT_RUN",
            source="none",
            changed_files=None,
            files=[],
            unknown_files=[],
            reason=changed_unavailable_reason
            or "no baseline diff or unified diff supplied",
        )

    critical_modules, critical_checks, critical_diagnostics = _evaluate_critical_modules(
        parsed,
        normalized_policy,
        changed_map if changed_map is not None else None,
        changed_doc,
        repo_root,
        normalized_source_sha,
    )
    diagnostics.extend(critical_diagnostics)

    verification_basis = "report_metadata" if parsed.report_source_sha else "explicit_argument"
    verification = {
        "status": "VERIFIED",
        "basis": verification_basis,
        "report_source_sha": parsed.report_source_sha,
        "candidate_source_sha": normalized_source_sha,
    }

    checks: list[dict[str, Any]] = [
        {
            "id": "exact_sha_verification",
            "status": "PASS",
            "actual": parsed.report_source_sha,
            "threshold": normalized_source_sha,
            "detail": (
                f"report metadata source_sha matches candidate {normalized_source_sha}"
                if parsed.report_source_sha
                else f"report bound to candidate {normalized_source_sha} by explicit source_sha argument"
            ),
        }
    ]
    if freshness["status"] == "FRESH":
        checks.append(
            {
                "id": "report_freshness",
                "status": "PASS",
                "actual": freshness["age_seconds"],
                "threshold": normalized_policy["freshness"]["max_age_seconds"],
                "detail": (
                    f"report age {freshness['age_seconds']}s within max "
                    f"{normalized_policy['freshness']['max_age_seconds']}s"
                ),
            }
        )
    elif freshness["status"] == "STALE":
        checks.append(
            {
                "id": "report_freshness",
                "status": "FAIL",
                "actual": freshness["age_seconds"],
                "threshold": normalized_policy["freshness"]["max_age_seconds"],
                "detail": (
                    f"report age {freshness['age_seconds']}s exceeds max "
                    f"{normalized_policy['freshness']['max_age_seconds']}s"
                ),
            }
        )
    else:
        checks.append(
            {
                "id": "report_freshness",
                "status": "UNKNOWN",
                "actual": freshness["age_seconds"],
                "threshold": normalized_policy["freshness"]["max_age_seconds"],
                "detail": "report freshness UNKNOWN (no report/artifact timestamp)",
            }
        )
    checks.append(
        _threshold_check(
            "line_threshold",
            summary,
            normalized_policy["thresholds"]["line_minimum"],
            "line coverage",
        )
    )
    checks.append(
        _threshold_check(
            "branch_threshold",
            breakouts["branch"],
            normalized_policy["thresholds"]["branch_minimum"],
            "branch coverage",
        )
    )
    changed_check = _threshold_check(
        "changed_lines_threshold",
        changed_doc,
        normalized_policy["thresholds"]["changed_lines_minimum"],
        "changed-lines coverage",
    )
    if (
        changed_doc["status"] == "NOT_RUN"
        and not changed_requested
        and changed_check["status"] == "NOT_RUN"
    ):
        changed_check = {
            "id": "changed_lines_threshold",
            "status": "NOT_APPLICABLE",
            "actual": None,
            "threshold": normalized_policy["thresholds"]["changed_lines_minimum"],
            "detail": "changed-lines coverage not requested (no baseline diff or unified diff supplied)",
        }
    checks.append(changed_check)
    checks.append(
        _regression_check(
            baseline_delta,
            regression_flag,
            normalized_policy["thresholds"]["regression_allowed"],
            baseline_declared,
        )
    )
    if exclusions["violations"]:
        violation_paths = ", ".join(
            violation["path"] for violation in exclusions["violations"]
        )
        checks.append(
            {
                "id": "exclusion_policy",
                "status": "FAIL",
                "actual": exclusions["count"],
                "threshold": 0,
                "detail": (
                    f"unauthorized exclusion(s) detected in {len(exclusions['violations'])} file(s): "
                    f"{violation_paths}"
                ),
            }
        )
    else:
        checks.append(
            {
                "id": "exclusion_policy",
                "status": "PASS",
                "actual": exclusions["count"],
                "threshold": 0,
                "detail": (
                    f"{exclusions['count']} excluded line(s); all authorized by policy patterns/approvals"
                ),
            }
        )
    checks.extend(critical_checks)
    if load_errors or conflict_detected or incompatible_groups:
        checks.append(
            {
                "id": "report_integrity",
                "status": "PARTIAL",
                "actual": len(load_errors),
                "threshold": None,
                "detail": (
                    "one or more report artifacts were invalid, conflicting, or incompatible; "
                    "only the deterministic selected report contributed to totals"
                ),
            }
        )

    if any(check["status"] == "FAIL" for check in checks):
        gate_status = "FAIL"
    elif any(check["status"] == "BLOCKED" for check in checks):
        gate_status = "BLOCKED"
    elif summary["status"] == "UNKNOWN":
        gate_status = "UNKNOWN"
    elif summary["status"] == "NOT_RUN":
        gate_status = "NOT_RUN"
    elif any(
        check["status"] in ("PARTIAL", "UNKNOWN", "NOT_RUN") for check in checks
    ):
        gate_status = "PARTIAL"
    elif summary["status"] != "VALUE":
        gate_status = "PARTIAL"
    else:
        gate_status = "PASS"

    artifact_sha256 = selected.sha256
    receipt_id = _receipt_id(
        project_id=project_id,
        repository_id=repository_id,
        source_sha=normalized_source_sha,
        baseline_sha=receipt_baseline_sha,
        test_suite=test_suite,
        artifact_sha256=artifact_sha256,
        observed_at_utc=observed_str,
    )
    receipt = {
        "schema": SCHEMA,
        "receipt_id": receipt_id,
        "project_id": project_id,
        "repository_id": repository_id,
        "source_sha": normalized_source_sha,
        "baseline_sha": receipt_baseline_sha,
        "pipeline_id": pipeline_id,
        "test_suite": test_suite,
        "tool": {
            "name": parsed.tool_name,
            "version": parsed.tool_version,
            "format": parsed.format,
        },
        "summary": summary,
        "breakouts": breakouts,
        "changed_lines": changed_doc,
        "exclusions": exclusions,
        "policy": copy.deepcopy(normalized_policy),
        "critical_modules": critical_modules,
        "baseline_delta": baseline_delta,
        "regression_flag": bool(regression_flag),
        "gate_checks": checks,
        "gate_status": gate_status,
        "status": gate_status,
        "artifact_ref": artifact_ref if artifact_ref is not None else selected.path_ref,
        "artifact_sha256": artifact_sha256,
        "evidence_ref": (
            evidence_ref if evidence_ref is not None else f"coverage-receipt:{receipt_id}"
        ),
        "observed_at_utc": observed_str,
        "freshness": freshness,
        "verification": verification,
        "duplicates": duplicates,
        "diagnostics": sorted(set(diagnostics)),
    }
    return receipt


# ---------------------------------------------------------------------------
# Receipt validation (no external jsonschema dependency)
# ---------------------------------------------------------------------------


def _validate_metric_obj(
    value: Any,
    path: str,
    errors: list[str],
    *,
    summary: bool = False,
) -> None:
    if not isinstance(value, Mapping):
        errors.append(f"{path} must be an object")
        return
    required = ["status", "numerator", "denominator", "covered", "total", "percentage"]
    if summary:
        required.append("unit")
    for key in required:
        if key not in value:
            errors.append(f"{path}.{key} missing")
    status = value.get("status")
    if status not in METRIC_STATUSES:
        errors.append(f"{path}.status invalid: {status!r}")
    if summary and value.get("unit") != "lines":
        errors.append(f"{path}.unit must be lines")
    num = value.get("numerator")
    den = value.get("denominator")
    cov = value.get("covered")
    total = value.get("total")
    pct = value.get("percentage")
    if status in ("UNKNOWN", "NOT_RUN"):
        for key, item in (
            ("numerator", num),
            ("denominator", den),
            ("covered", cov),
            ("total", total),
            ("percentage", pct),
        ):
            if item is not None:
                errors.append(f"{path}.{key} must be null when status={status}")
    elif status == "NOT_APPLICABLE":
        if (num, den, cov, total, pct) != (0, 0, 0, 0, None):
            errors.append(f"{path} must be 0/0 with null percentage when NOT_APPLICABLE")
    elif status in ("VALUE", "PARTIAL"):
        if not all(_is_int(item) for item in (num, den, cov, total)):
            errors.append(f"{path} counts must be integers when status={status}")
            return
        if num != cov or den != total:
            errors.append(f"{path} covered/total must equal numerator/denominator")
        if den <= 0 or num < 0 or num > den:
            errors.append(f"{path} requires 0 <= numerator <= denominator and denominator > 0")
        if not isinstance(pct, (int, float)) or isinstance(pct, bool):
            errors.append(f"{path}.percentage must be numeric when status={status}")
        elif den > 0:
            expected = round((num / den) * 100.0, 2)
            if abs(float(pct) - expected) > 0.011:
                errors.append(
                    f"{path}.percentage {pct!r} does not match weighted counts {expected}"
                )


def validate_receipt(receipt: Any) -> list[str]:
    """Validate core receipt schema invariants without external packages."""
    errors: list[str] = []
    if not isinstance(receipt, Mapping):
        return ["receipt must be a JSON object"]
    for key in RECEIPT_REQUIRED_FIELDS:
        if key not in receipt:
            errors.append(f"missing required field: {key}")
    if receipt.get("schema") != SCHEMA:
        errors.append(f"schema must be {SCHEMA}")
    if not isinstance(receipt.get("receipt_id"), str) or not re.match(
        r"^cr-[0-9a-f]{16}$", str(receipt.get("receipt_id"))
    ):
        errors.append("receipt_id must match ^cr-[0-9a-f]{16}$")
    for key in ("project_id", "repository_id", "test_suite"):
        if not isinstance(receipt.get(key), str) or not str(receipt.get(key)).strip():
            errors.append(f"{key} must be a non-empty string")
    for key in ("source_sha", "baseline_sha"):
        value = receipt.get(key)
        if value is not None and (not isinstance(value, str) or not SHA40_RE.match(value)):
            errors.append(f"{key} must be null or 40 lowercase hex characters")
    if not isinstance(receipt.get("pipeline_id"), (str, type(None))):
        errors.append("pipeline_id must be string or null")
    tool = receipt.get("tool")
    if not isinstance(tool, Mapping):
        errors.append("tool must be an object")
    else:
        if not isinstance(tool.get("name"), str) or not tool.get("name"):
            errors.append("tool.name must be a non-empty string")
        if not isinstance(tool.get("version"), (str, type(None))):
            errors.append("tool.version must be string or null")
        if tool.get("format") not in (
            FORMAT_COVERAGE_PY,
            FORMAT_COBERTURA,
            FORMAT_LCOV,
            FORMAT_NONE,
        ):
            errors.append("tool.format invalid")
    summary = receipt.get("summary")
    _validate_metric_obj(summary, "summary", errors, summary=True)
    breakouts = receipt.get("breakouts")
    if not isinstance(breakouts, Mapping):
        errors.append("breakouts must be an object")
    else:
        for key in ("line", "branch", "function"):
            if key not in breakouts:
                errors.append(f"breakouts.{key} missing")
            else:
                _validate_metric_obj(breakouts[key], f"breakouts.{key}", errors)
        if isinstance(summary, Mapping) and isinstance(breakouts.get("line"), Mapping):
            for key in ("status", "numerator", "denominator", "covered", "total", "percentage"):
                if summary.get(key) != breakouts["line"].get(key):
                    errors.append(f"summary.{key} must equal breakouts.line.{key}")
    changed = receipt.get("changed_lines")
    if not isinstance(changed, Mapping):
        errors.append("changed_lines must be an object")
    else:
        for key in (
            "status",
            "numerator",
            "denominator",
            "covered",
            "total",
            "percentage",
            "source",
            "changed_files",
            "files",
            "unknown_files",
            "reason",
        ):
            if key not in changed:
                errors.append(f"changed_lines.{key} missing")
        _validate_metric_obj(
            {
                "status": changed.get("status"),
                "numerator": changed.get("numerator"),
                "denominator": changed.get("denominator"),
                "covered": changed.get("covered"),
                "total": changed.get("total"),
                "percentage": changed.get("percentage"),
            },
            "changed_lines",
            errors,
        )
        if changed.get("source") not in ("git_diff", "unified_diff", "none"):
            errors.append("changed_lines.source invalid")
        if not isinstance(changed.get("files"), list):
            errors.append("changed_lines.files must be an array")
        else:
            for index, entry in enumerate(changed["files"]):
                prefix = f"changed_lines.files[{index}]"
                if not isinstance(entry, Mapping):
                    errors.append(f"{prefix} must be an object")
                    continue
                for key in (
                    "path",
                    "status",
                    "changed_lines",
                    "numerator",
                    "denominator",
                    "covered",
                    "total",
                    "percentage",
                    "reason",
                ):
                    if key not in entry:
                        errors.append(f"{prefix}.{key} missing")
                if not isinstance(entry.get("path"), str) or not entry.get("path"):
                    errors.append(f"{prefix}.path invalid")
                if entry.get("status") not in ("VALUE", "UNKNOWN", "NOT_APPLICABLE"):
                    errors.append(f"{prefix}.status invalid")
                if not _is_int(entry.get("changed_lines")) or entry.get("changed_lines", -1) < 0:
                    errors.append(f"{prefix}.changed_lines invalid")
                if entry.get("status") == "VALUE":
                    if not all(
                        _is_int(entry.get(key)) for key in ("numerator", "denominator", "covered", "total")
                    ):
                        errors.append(f"{prefix} VALUE counts must be integers")
                    else:
                        if entry["numerator"] != entry["covered"] or entry["denominator"] != entry["total"]:
                            errors.append(f"{prefix} covered/total mismatch")
                        if entry["denominator"] <= 0 or entry["numerator"] > entry["denominator"]:
                            errors.append(f"{prefix} invalid VALUE denominator/numerator")
                        expected = round(
                            (entry["numerator"] / entry["denominator"]) * 100.0, 2
                        )
                        if not isinstance(entry.get("percentage"), (int, float)) or abs(
                            float(entry["percentage"]) - expected
                        ) > 0.011:
                            errors.append(f"{prefix}.percentage mismatch")
                elif entry.get("status") == "NOT_APPLICABLE":
                    if (
                        entry.get("numerator"),
                        entry.get("denominator"),
                        entry.get("covered"),
                        entry.get("total"),
                        entry.get("percentage"),
                    ) != (0, 0, 0, 0, None):
                        errors.append(f"{prefix} NOT_APPLICABLE must be 0/0 with null percentage")
                else:
                    if any(
                        entry.get(key) is not None
                        for key in ("numerator", "denominator", "covered", "total", "percentage")
                    ):
                        errors.append(f"{prefix} UNKNOWN counts must be null")
        if not isinstance(changed.get("unknown_files"), list):
            errors.append("changed_lines.unknown_files must be an array")

    exclusions = receipt.get("exclusions")
    if not isinstance(exclusions, Mapping):
        errors.append("exclusions must be an object")
    else:
        for key in (
            "count",
            "patterns",
            "policy_authorized",
            "approvals",
            "files",
            "violations",
        ):
            if key not in exclusions:
                errors.append(f"exclusions.{key} missing")
        if not _is_int(exclusions.get("count")) or exclusions.get("count", -1) < 0:
            errors.append("exclusions.count invalid")
        if not isinstance(exclusions.get("patterns"), list):
            errors.append("exclusions.patterns must be an array")
        if not isinstance(exclusions.get("policy_authorized"), bool):
            errors.append("exclusions.policy_authorized must be boolean")
        if not isinstance(exclusions.get("approvals"), list):
            errors.append("exclusions.approvals must be an array")
        for index, item in enumerate(exclusions.get("files", []) if isinstance(exclusions.get("files"), list) else []):
            prefix = f"exclusions.files[{index}]"
            if not isinstance(item, Mapping):
                errors.append(f"{prefix} must be an object")
                continue
            for key in ("path", "lines", "count", "status", "matched_pattern", "approval_refs"):
                if key not in item:
                    errors.append(f"{prefix}.{key} missing")
            if item.get("status") not in ("AUTHORIZED", "UNAUTHORIZED"):
                errors.append(f"{prefix}.status invalid")
        if not isinstance(exclusions.get("files"), list):
            errors.append("exclusions.files must be an array")
        if not isinstance(exclusions.get("violations"), list):
            errors.append("exclusions.violations must be an array")

    policy = receipt.get("policy")
    if not isinstance(policy, Mapping):
        errors.append("policy must be an object")
    else:
        if not isinstance(policy.get("profile_id"), str) or not policy.get("profile_id"):
            errors.append("policy.profile_id invalid")
        for section in ("thresholds", "critical", "exclusions", "freshness"):
            if section not in policy:
                errors.append(f"policy.{section} missing")
        thresholds = policy.get("thresholds")
        if isinstance(thresholds, Mapping):
            for key in (
                "line_minimum",
                "branch_minimum",
                "changed_lines_minimum",
                "regression_allowed",
            ):
                if key not in thresholds:
                    errors.append(f"policy.thresholds.{key} missing")
            for key in ("line_minimum", "branch_minimum", "changed_lines_minimum"):
                value = thresholds.get(key)
                if value is not None and (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or value < 0
                    or value > 100
                ):
                    errors.append(f"policy.thresholds.{key} invalid")
            if not isinstance(thresholds.get("regression_allowed"), bool):
                errors.append("policy.thresholds.regression_allowed must be boolean")
        else:
            errors.append("policy.thresholds must be an object")

    critical_modules = receipt.get("critical_modules")
    if not isinstance(critical_modules, list):
        errors.append("critical_modules must be an array")
    else:
        for index, entry in enumerate(critical_modules):
            prefix = f"critical_modules[{index}]"
            if not isinstance(entry, Mapping):
                errors.append(f"{prefix} must be an object")
                continue
            for key in (
                "path",
                "matched_pattern",
                "status",
                "reason",
                "line",
                "branch",
                "changed_lines",
            ):
                if key not in entry:
                    errors.append(f"{prefix}.{key} missing")
            if entry.get("status") not in (
                "PASS",
                "FAIL",
                "PARTIAL",
                "UNKNOWN",
                "NOT_APPLICABLE",
            ):
                errors.append(f"{prefix}.status invalid")
            for key in ("line", "branch", "changed_lines"):
                if key in entry:
                    _validate_metric_obj(entry[key], f"{prefix}.{key}", errors)

    delta = receipt.get("baseline_delta")
    if not isinstance(delta, Mapping):
        errors.append("baseline_delta must be an object")
    else:
        for key in (
            "status",
            "comparable",
            "baseline_source_sha",
            "baseline_percentage",
            "candidate_percentage",
            "delta_percentage_points",
            "reason",
        ):
            if key not in delta:
                errors.append(f"baseline_delta.{key} missing")
        if delta.get("status") not in ("VALUE", "INCOMPARABLE", "UNKNOWN", "NOT_RUN"):
            errors.append("baseline_delta.status invalid")
        if not isinstance(delta.get("comparable"), bool):
            errors.append("baseline_delta.comparable must be boolean")

    if not isinstance(receipt.get("regression_flag"), bool):
        errors.append("regression_flag must be boolean")
    if receipt.get("status") not in RECEIPT_STATUSES:
        errors.append("status invalid")
    if receipt.get("gate_status") not in RECEIPT_STATUSES:
        errors.append("gate_status invalid")
    for key in ("artifact_ref", "evidence_ref"):
        if not isinstance(receipt.get(key), (str, type(None))):
            errors.append(f"{key} must be string or null")
    artifact_sha = receipt.get("artifact_sha256")
    if artifact_sha is not None and (
        not isinstance(artifact_sha, str) or not SHA256_RE.match(artifact_sha)
    ):
        errors.append("artifact_sha256 must be null or 64 lowercase hex characters")
    observed = receipt.get("observed_at_utc")
    if not isinstance(observed, str) or not UTC_PATTERN.match(observed):
        errors.append("observed_at_utc must be a UTC timestamp ending in Z")
    else:
        try:
            _parse_iso_utc(observed)
        except ValueError:
            errors.append("observed_at_utc is not a valid timestamp")

    freshness = receipt.get("freshness")
    if not isinstance(freshness, Mapping):
        errors.append("freshness must be an object")
    else:
        for key in (
            "status",
            "observed_at_utc",
            "report_timestamp_utc",
            "age_seconds",
            "max_age_seconds",
            "timestamp_source",
        ):
            if key not in freshness:
                errors.append(f"freshness.{key} missing")
        if freshness.get("status") not in ("FRESH", "STALE", "UNKNOWN"):
            errors.append("freshness.status invalid")
        if freshness.get("timestamp_source") not in (
            "report_metadata",
            "artifact_mtime",
            "none",
        ):
            errors.append("freshness.timestamp_source invalid")
        report_ts = freshness.get("report_timestamp_utc")
        if report_ts is not None and (
            not isinstance(report_ts, str) or not UTC_PATTERN.match(report_ts)
        ):
            errors.append("freshness.report_timestamp_utc invalid")
        age = freshness.get("age_seconds")
        if age is not None and (not _is_int(age) or age < 0):
            errors.append("freshness.age_seconds invalid")
        max_age = freshness.get("max_age_seconds")
        if isinstance(max_age, bool) or not isinstance(max_age, (int, float)) or max_age < 0:
            errors.append("freshness.max_age_seconds invalid")

    verification = receipt.get("verification")
    if not isinstance(verification, Mapping):
        errors.append("verification must be an object")
    else:
        for key in (
            "status",
            "basis",
            "report_source_sha",
            "candidate_source_sha",
        ):
            if key not in verification:
                errors.append(f"verification.{key} missing")
        if verification.get("status") not in (
            "VERIFIED",
            "MISMATCH",
            "INVALID",
            "UNVERIFIED",
            "NO_REPORT",
        ):
            errors.append("verification.status invalid")
        if verification.get("basis") not in (
            "report_metadata",
            "explicit_argument",
            "report_metadata_and_explicit_argument",
            "none",
        ):
            errors.append("verification.basis invalid")
        for key in ("report_source_sha", "candidate_source_sha"):
            value = verification.get(key)
            if value is not None and (
                not isinstance(value, str) or not SHA40_RE.match(value)
            ):
                errors.append(f"verification.{key} invalid")

    checks = receipt.get("gate_checks")
    if not isinstance(checks, list):
        errors.append("gate_checks must be an array")
    else:
        for index, check in enumerate(checks):
            prefix = f"gate_checks[{index}]"
            if not isinstance(check, Mapping):
                errors.append(f"{prefix} must be an object")
                continue
            for key in ("id", "status", "actual", "threshold", "detail"):
                if key not in check:
                    errors.append(f"{prefix}.{key} missing")
            if not isinstance(check.get("id"), str) or not check.get("id"):
                errors.append(f"{prefix}.id invalid")
            if check.get("status") not in CHECK_STATUSES:
                errors.append(f"{prefix}.status invalid")
            if not isinstance(check.get("detail"), str):
                errors.append(f"{prefix}.detail must be a string")
    duplicates = receipt.get("duplicates")
    if not isinstance(duplicates, list):
        errors.append("duplicates must be an array")
    else:
        for index, duplicate in enumerate(duplicates):
            prefix = f"duplicates[{index}]"
            if not isinstance(duplicate, Mapping):
                errors.append(f"{prefix} must be an object")
                continue
            for key in ("artifact_ref", "sha256", "reason", "selected"):
                if key not in duplicate:
                    errors.append(f"{prefix}.{key} missing")
            if not isinstance(duplicate.get("artifact_ref"), str) or not duplicate.get("artifact_ref"):
                errors.append(f"{prefix}.artifact_ref invalid")
            if not isinstance(duplicate.get("sha256"), str) or not SHA256_RE.match(
                str(duplicate.get("sha256"))
            ):
                errors.append(f"{prefix}.sha256 invalid")
            if not isinstance(duplicate.get("reason"), str) or not duplicate.get("reason"):
                errors.append(f"{prefix}.reason invalid")
            if not isinstance(duplicate.get("selected"), bool):
                errors.append(f"{prefix}.selected must be boolean")
    diagnostics = receipt.get("diagnostics")
    if not isinstance(diagnostics, list) or any(
        not isinstance(item, str) for item in diagnostics
    ):
        errors.append("diagnostics must be an array of strings")
    return errors


# ---------------------------------------------------------------------------
# Rendering + CLI
# ---------------------------------------------------------------------------


def render_text(receipt: Mapping[str, Any]) -> str:
    summary = receipt.get("summary", {})
    breakouts = receipt.get("breakouts", {})
    changed = receipt.get("changed_lines", {})
    exclusions = receipt.get("exclusions", {})
    delta = receipt.get("baseline_delta", {})
    lines = [
        f"Coverage receipt {receipt.get('receipt_id')} ({receipt.get('schema')})",
        f"Project: {receipt.get('project_id')} | Repository: {receipt.get('repository_id')}",
        f"Source SHA: {receipt.get('source_sha')} | Baseline SHA: {receipt.get('baseline_sha')}",
        f"Tool: {receipt.get('tool', {}).get('name')} {receipt.get('tool', {}).get('version')} "
        f"({receipt.get('tool', {}).get('format')})",
        f"Status: {receipt.get('status')} | Gate: {receipt.get('gate_status')} | "
        f"Verification: {receipt.get('verification', {}).get('status')} "
        f"({receipt.get('verification', {}).get('basis')}) | "
        f"Freshness: {receipt.get('freshness', {}).get('status')}",
        f"Summary (lines): {summary.get('status')} "
        f"{summary.get('covered')}/{summary.get('total')} {summary.get('percentage')}%",
        f"Breakouts: line={breakouts.get('line', {}).get('status')} "
        f"branch={breakouts.get('branch', {}).get('status')} "
        f"{breakouts.get('branch', {}).get('covered')}/{breakouts.get('branch', {}).get('total')} "
        f"function={breakouts.get('function', {}).get('status')} "
        f"{breakouts.get('function', {}).get('covered')}/{breakouts.get('function', {}).get('total')}",
        f"Changed lines: {changed.get('status')} "
        f"{changed.get('covered')}/{changed.get('total')} {changed.get('percentage')}% "
        f"(source={changed.get('source')}, unknown_files={len(changed.get('unknown_files', []))})",
        f"Exclusions: {exclusions.get('count')} line(s) | "
        f"policy_authorized={exclusions.get('policy_authorized')} | "
        f"violations={len(exclusions.get('violations', []))}",
        f"Baseline delta: {delta.get('status')} comparable={delta.get('comparable')} "
        f"delta={delta.get('delta_percentage_points')} | regression_flag={receipt.get('regression_flag')}",
        "",
        "Gate checks:",
    ]
    for check in receipt.get("gate_checks", []):
        lines.append(
            f"  [{check.get('status')}] {check.get('id')}: {check.get('detail')}"
        )
    if receipt.get("diagnostics"):
        lines.append("")
        lines.append("Diagnostics:")
        for item in receipt["diagnostics"]:
            lines.append(f"  - {item}")
    return "\n".join(lines) + "\n"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="coverage_governance.py",
        description=(
            "Collect, normalize, validate and gate native coverage reports into an "
            "alphadev.coverage-receipt/1 JSON receipt (stdlib only)."
        ),
        epilog=(
            "Exit codes: 0 for PASS/PARTIAL/NOT_RUN/UNKNOWN receipts; 1 for FAIL/BLOCKED "
            "gate results; 2 for input/CLI errors."
        ),
    )
    parser.add_argument(
        "--report",
        action="append",
        default=None,
        metavar="PATH",
        help="native coverage report path (repeatable; duplicates are deduplicated)",
    )
    parser.add_argument(
        "--format",
        default="auto",
        choices=["auto", FORMAT_COVERAGE_PY, FORMAT_COBERTURA, FORMAT_LCOV],
        help="report format (default: auto-detect)",
    )
    parser.add_argument("--project-id", required=True, help="project identifier")
    parser.add_argument("--repository-id", required=True, help="repository identifier")
    parser.add_argument(
        "--source-sha",
        default=None,
        help="candidate exact 40-hex source SHA (required with --report)",
    )
    parser.add_argument("--baseline-sha", default=None, help="baseline exact 40-hex SHA")
    parser.add_argument("--pipeline-id", default=None, help="pipeline or local run identifier")
    parser.add_argument("--test-suite", default="default", help="test suite identifier")
    parser.add_argument("--policy", default=None, metavar="PATH", help="policy profile JSON path")
    parser.add_argument(
        "--baseline-receipt", default=None, metavar="PATH", help="baseline coverage receipt JSON"
    )
    parser.add_argument("--repo-root", default=None, metavar="PATH", help="Git repo for diff/scan")
    parser.add_argument(
        "--unified-diff",
        "--diff",
        dest="unified_diff",
        default=None,
        metavar="PATH",
        help="unified diff file for changed-line coverage",
    )
    parser.add_argument(
        "--observed-at",
        default=None,
        metavar="ISO",
        help="fixed UTC observation timestamp for deterministic output/tests",
    )
    parser.add_argument("--artifact-ref", default=None, help="override artifact reference string")
    parser.add_argument("--evidence-ref", default=None, help="override evidence reference string")
    parser.add_argument("--reason", default=None, help="reason recorded for NOT_RUN/UNKNOWN")
    parser.add_argument("--output", default=None, metavar="PATH", help="write receipt JSON to PATH")
    parser.add_argument(
        "--human",
        action="store_true",
        help="render a concise human summary instead of JSON on stdout",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        policy = load_policy(args.policy) if args.policy else None
    except PolicyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    unified_diff_text: str | None = None
    if args.unified_diff:
        try:
            unified_diff_text = Path(args.unified_diff).read_text(encoding="utf-8-sig")
        except OSError as exc:
            print(f"error: cannot read unified diff {args.unified_diff}: {exc}", file=sys.stderr)
            return 2
    reports = args.report or []
    if reports and not args.source_sha:
        print("error: --source-sha is required when --report is supplied", file=sys.stderr)
        return 2
    try:
        receipt = collect_coverage_receipt(
            reports=reports or None,
            project_id=args.project_id,
            repository_id=args.repository_id,
            source_sha=args.source_sha,
            baseline_sha=args.baseline_sha,
            pipeline_id=args.pipeline_id,
            test_suite=args.test_suite,
            policy=policy,
            baseline_receipt=args.baseline_receipt,
            repo_root=args.repo_root,
            unified_diff=unified_diff_text,
            observed_at=args.observed_at,
            artifact_ref=args.artifact_ref,
            evidence_ref=args.evidence_ref,
            format_hint=None if args.format == "auto" else args.format,
            reason=args.reason,
        )
    except (CoverageGovernanceError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    payload = json.dumps(receipt, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        output_path = Path(args.output).expanduser()
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = output_path.with_suffix(output_path.suffix + ".tmp")
            tmp.write_text(payload, encoding="utf-8")
            tmp.replace(output_path)
        except OSError as exc:
            print(f"error: cannot write receipt {output_path}: {exc}", file=sys.stderr)
            return 2
    if args.human:
        sys.stdout.write(render_text(receipt))
        if args.output:
            sys.stdout.write(f"\nReceipt written: {args.output}\n")
    else:
        sys.stdout.write(payload)
    if receipt["gate_status"] in ("FAIL", "BLOCKED"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
