#!/usr/bin/env python3
"""Deterministic producers and strict importers for CI governance gate evidence.

Scope (AD-03-FULLQA-PRODUCERS):
- ``invariants`` and ``contract-tests`` run real pytest subprocess suites and emit
  ``alphadev.ci-evidence/1`` receipts from real exit codes and JUnit XML counts,
  saving JUnit XML and pytest logs alongside the receipt as evidence artifacts.
- ``import-review`` is a fail-closed, verify-then-copy importer for an EXTERNAL
  independent reviewer bundle. It never self-signs review evidence: receipts are
  written only when an external review report and release-candidate BOM both bind
  to the exact candidate SHA, reviewer identity separation holds, BOM acceptance
  references the review report, and ``tools.release_bom validate`` re-validates the
  exact BOM bytes. On rejection it writes ZERO files into ``--dest-dir``.
- ``runtime-identity`` binds a real ``docker image inspect`` image ID / repo digest
  and OCI revision label to the candidate SHA.
- ``release-route`` verifies an existing release route in repository workflows,
  computes duplicate deployment routes from static workflow evidence, and checks
  real GitHub ruleset/protection evidence (exported JSON or read-only ``gh api``).
  403/404/missing protection always fails closed.

Trust anchor and limitations:
- All external process and CLI calls go through an injectable ``runner`` so tests
  are offline. ``release-route`` protection verification via ``gh api`` is a
  read-only GitHub REST call; tokens are never accepted on argv, printed, or stored
  in receipts (``gh`` reads ``GH_TOKEN``/``GITHUB_TOKEN`` from environment).
- ``independent=True`` on ``independent-evidence.json`` asserts that this verifier
  validated an external review report (not produced by this job) bound by exact
  SHA-256 of its bytes, matching candidate SHA, non-adapter reviewer identity
  disjoint from implementer IDs and candidate commit author/committer identities,
  and clear findings/checks. It does NOT claim a cryptographic human signature;
  organizational reviewer independence comes from producing the bundle in a
  separate reviewer session/workflow outside the implementer/CI job.

Receipt compatibility rules (tools/ci_governance.py):
- One ``ci-evidence/1`` file per ``gate_id``; never emit placeholder FAIL files for
  ``independent-evidence`` alongside imported PASS files (emit none when absent).
- ``input_digest`` and ``baseline_sha`` are omitted unless explicitly requested;
  ``environment`` is omitted by default so receipts are environment-compatible.
- Producers stamp real UTC completion timestamps by default; callers must write
  ``observed-at.txt`` (ledger ``--observed-at``) AFTER producers finish so receipt
  timestamps are never later than ledger evaluation time (no FUTURE timestamps).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Mapping, Sequence

SCHEMA_EVIDENCE = "alphadev.ci-evidence/1"
SCHEMA_BOM_VALIDATION = "alphadev.release-bom-validation/1"

SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
DIGEST_RE = re.compile(r"^(?:sha256:)?[0-9a-f]{64}$")
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MODULE_ROOT = Path(__file__).resolve().parents[1]

ALLOWED_REVIEW_VERDICTS = frozenset({"PASS", "PASS_FOR_RELEASE_CANDIDATE", "APPROVED"})
ADAPTER_LABELS = frozenset(
    {
        "opencode",
        "codex",
        "claude",
        "ci",
        "ci-governance",
        "governance",
        "github-actions",
        "github_actions",
        "self",
        "author",
        "unknown",
        "none",
        "null",
        "agent",
        "bot",
        "reviewer",
    }
)
ADAPTER_PREFIXES = ("opencode:", "codex:", "claude:", "adapter:", "stub", "model:", "self:")
IMPLEMENTER_ROLES = frozenset({"author", "implementer", "self", "executor", "writer"})
OPEN_STATUS_EXCLUDED = frozenset({"resolved", "closed", "fixed", "dismissed"})
PROTECTIVE_RULESET_RULES = frozenset(
    {
        "non_fast_forward",
        "deletion",
        "update",
        "pull_request",
        "required_status_checks",
        "required_signatures",
        "creation",
        "tag_name_pattern",
    }
)

# Curated offline suites (verified fast and free of live DB/network/model calls).
# PostgreSQL disposable replay stays in the full pytest run (targeted-tests /
# full-coverage); DataBoundariesStaticTests selects only static SQL boundary tests.
CRITICAL_INVARIANT_SUITES: tuple[dict[str, Any], ...] = (
    {
        "id": "bom-state-machine",
        "description": "BOM state machine, pins, digests and receipt integrity",
        "pytest_args": ["tests/unit/test_release_bom.py"],
    },
    {
        "id": "sod-role-separation",
        "description": "Separation of duties, role library and model policy invariants",
        "pytest_args": ["tests/unit/test_role_standard.py"],
    },
    {
        "id": "release-guardrails",
        "description": "Release guardrails and immutable authority boundaries",
        "pytest_args": ["tests/unit/test_release_guardrails.py"],
    },
    {
        "id": "database-static-invariants",
        "description": "Static SQL/data-boundary invariants (no live PostgreSQL replay)",
        "pytest_args": ["tests/unit/test_data_boundaries.py::DataBoundariesStaticTests"],
    },
    {
        "id": "sql-migration-governance",
        "description": "SQL migration ordering, schema and grant validators (offline)",
        "pytest_args": ["tests/unit/test_database_governance.py"],
    },
)

CONTRACT_TEST_SUITES: tuple[dict[str, Any], ...] = (
    {
        "id": "contracts-check",
        "description": "Repository contract consistency checks",
        "pytest_args": ["tests/unit/test_contracts_check.py"],
    },
    {
        "id": "canon-schema-and-diff",
        "description": "JSON Schema/OpenAPI/AsyncAPI validation and breaking-change diff contracts",
        "pytest_args": [
            "tests/unit/test_canon_registry.py",
            "-k",
            "CanonRegistrySchemaTests or ValidationTests or OpenApiDiffTests or EventSchemaDiffTests or RepositoryDiffTests",
        ],
    },
    {
        "id": "bom-contract-schema",
        "description": "Release BOM schema and contract compatibility matrix contracts",
        "pytest_args": ["tests/unit/test_release_bom.py", "-k", "schema or contract"],
    },
)

Runner = Callable[..., Any]

_REDACT_PATTERNS = (
    (re.compile(r"(?i)(authorization\s*:\s*(?:bearer|token)\s+)[A-Za-z0-9._\-]+"), r"\1<REDACTED>"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}\b"), "<REDACTED_TOKEN>"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}\b"), "<REDACTED_TOKEN>"),
    (re.compile(r"(?i)(--token[=\s]+)[^\s\"']+"), r"\1<REDACTED>"),
)


def _redact(text: Any) -> str:
    value = text if isinstance(text, str) else str(text)
    for pattern, replacement in _REDACT_PATTERNS:
        value = pattern.sub(replacement, value)
    return value


def _redact_command(cmd: Sequence[Any]) -> list[str]:
    return [_redact(arg) for arg in cmd]


def _is_sha40(value: Any) -> bool:
    return isinstance(value, str) and bool(SHA40_RE.fullmatch(value))


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _utc_now_str() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not TS_RE.fullmatch(value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_.-]+", "-", value.strip()).strip("-._")
    return slug[:80] or "suite"


def _git_head(repo_root: Path, runner: Runner | None = None) -> str | None:
    run = runner or _default_runner
    try:
        proc = run(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except Exception:
        return None
    out = (getattr(proc, "stdout", "") or "").strip()
    return out if _is_sha40(out) else None


def _default_runner(args: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess:
    kwargs.setdefault("check", False)
    return subprocess.run(list(args), **kwargs)


def _call_runner(
    runner: Runner,
    args: Sequence[str],
    *,
    cwd: Path | str | None,
    env: Mapping[str, str] | None = None,
    timeout: float | None = 300,
) -> SimpleNamespace:
    """Invoke an injectable runner, converting process/timeout errors to results."""
    cmd = [str(a) for a in args]
    try:
        proc = runner(
            cmd,
            cwd=str(cwd) if cwd is not None else None,
            env=dict(env) if env is not None else None,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        rc = getattr(proc, "returncode", None)
        if not isinstance(rc, int):
            rc = 1
        stdout = getattr(proc, "stdout", "")
        stderr = getattr(proc, "stderr", "")
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", errors="replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", errors="replace")
        return SimpleNamespace(
            returncode=rc,
            stdout=stdout or "",
            stderr=stderr or "",
            error=None,
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return SimpleNamespace(
            returncode=124,
            stdout=out,
            stderr=(err + f"\ncommand timed out after {timeout}s").strip(),
            error="timeout",
        )
    except (OSError, subprocess.SubprocessError, ValueError, TypeError) as exc:
        return SimpleNamespace(
            returncode=127,
            stdout="",
            stderr=_redact(f"{type(exc).__name__}: {exc}")[:500],
            error=type(exc).__name__,
        )


def _clean_child_env(repo_root: Path, *, include_pythonpath: bool = True) -> dict[str, str]:
    drop_exact = {
        "COVERAGE_PROCESS_START",
        "COVERAGE_RCFILE",
        "COVERAGE_FILE",
        "COVERAGE_SUBPROCESS_RC",
        "COVERAGE_SUBPROCESS_HOOK",
        "COV_CORE_SOURCE",
        "COV_CORE_BRANCH",
        "COV_CORE_CONFIG",
        "COV_CORE_DATAFILE",
    }
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("FACTORY_LIVE") and key not in drop_exact
    }
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["TZ"] = "UTC"
    env["GIT_TERMINAL_PROMPT"] = "0"
    if include_pythonpath:
        root_str = str(Path(repo_root).resolve())
        existing = env.get("PYTHONPATH", "")
        parts = [p for p in existing.split(os.pathsep) if p and Path(p).resolve() != Path(root_str).resolve()]
        env["PYTHONPATH"] = os.pathsep.join([root_str, *parts])
    return env


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _parse_junit_counts(xml_bytes: bytes) -> dict[str, Any] | None:
    """Parse pytest JUnit XML via stdlib ElementTree; None on ImportError/parse error."""
    try:
        import xml.etree.ElementTree as ET
    except ImportError:
        return None
    try:
        root = ET.fromstring(xml_bytes)
    except Exception:
        return None

    def _int_attr(elem: Any, name: str) -> int:
        try:
            return max(0, int(elem.get(name, "0") or "0"))
        except (TypeError, ValueError):
            return 0

    suites = [elem for elem in root.iter("testsuite")]
    testcases = list(root.iter("testcase"))
    tc_failures = sum(1 for tc in testcases if tc.find("failure") is not None)
    tc_errors = sum(1 for tc in testcases if tc.find("error") is not None)
    tc_skipped = sum(1 for tc in testcases if tc.find("skipped") is not None)
    attr_tests = sum(_int_attr(s, "tests") for s in suites)
    attr_failures = sum(_int_attr(s, "failures") for s in suites)
    attr_errors = sum(_int_attr(s, "errors") for s in suites)
    attr_skipped = sum(_int_attr(s, "skipped") for s in suites)
    failed_tests: list[str] = []
    for tc in testcases:
        if tc.find("failure") is not None or tc.find("error") is not None:
            label = f"{tc.get('classname') or ''}::{tc.get('name') or ''}".strip(":")
            failed_tests.append(_redact(label)[:200])
    return {
        "tests": max(attr_tests, len(testcases)),
        "failures": max(attr_failures, tc_failures),
        "errors": max(attr_errors, tc_errors),
        "skipped": max(attr_skipped, tc_skipped),
        "failed_tests": failed_tests[:10],
    }


def _resolve_suites(
    gate_id: str,
    *,
    suite_ids: Sequence[str] | None,
    test_paths: Sequence[str] | None,
) -> tuple[list[dict[str, Any]], list[str]]:
    catalog = CRITICAL_INVARIANT_SUITES if gate_id == "critical-invariants" else CONTRACT_TEST_SUITES
    by_id = {item["id"]: item for item in catalog}
    errors: list[str] = []
    selected: list[dict[str, Any]] = []
    if test_paths:
        for idx, target in enumerate(test_paths):
            stem = Path(target.split("::", 1)[0]).stem
            selected.append(
                {
                    "id": f"target-{idx + 1}-{_slug(stem)[:50]}",
                    "description": f"Explicit test target {target}",
                    "pytest_args": [target],
                }
            )
    elif suite_ids:
        for sid in suite_ids:
            if sid not in by_id:
                errors.append(f"unknown suite id: {sid}")
            else:
                selected.append(dict(by_id[sid]))
    else:
        selected = [dict(item) for item in catalog]
    return selected, errors


def run_pytest_gate(
    gate_id: str,
    *,
    repo_root: Path | str,
    output: Path | str,
    source_sha: str | None = None,
    candidate_sha: str | None = None,
    artifact_dir: Path | str | None = None,
    suite_ids: Sequence[str] | None = None,
    test_paths: Sequence[str] | None = None,
    python_cmd: str | Sequence[str] = sys.executable,
    observed_at: str | None = None,
    baseline_sha: str | None = None,
    environment: str | None = None,
    runner: Runner | None = None,
    timeout_seconds: float = 300.0,
) -> dict[str, Any]:
    """Run real pytest suites and write a ``ci-evidence/1`` receipt for ``gate_id``."""
    runner = runner or _default_runner
    if gate_id not in {"critical-invariants", "contract-tests"}:
        raise ValueError(f"unsupported pytest gate_id: {gate_id}")
    root = Path(repo_root)
    out_path = Path(output)
    art_dir = Path(artifact_dir) if artifact_dir is not None else out_path.parent

    git_head = _git_head(root, runner=runner) if (source_sha is None or candidate_sha is None) else None
    resolved_source = source_sha if source_sha is not None else git_head
    resolved_candidate = candidate_sha if candidate_sha is not None else (source_sha if source_sha is not None else git_head)

    ts_valid = True
    if observed_at is not None and _parse_ts(observed_at) is None:
        ts_valid = False
    receipt_ts = observed_at if (observed_at is not None and ts_valid) else None

    suites, suite_errors = _resolve_suites(gate_id, suite_ids=suite_ids, test_paths=test_paths)
    py_argv = shlex.split(python_cmd) if isinstance(python_cmd, str) else [str(a) for a in python_cmd]
    if not py_argv:
        py_argv = [sys.executable]

    env = _clean_child_env(root)
    checks: list[dict[str, Any]] = []
    evidence_refs: list[str] = []

    sha_binding_ok = _is_sha40(resolved_source) and resolved_source == resolved_candidate
    checks.append(
        {
            "id": "source-sha-binding",
            "status": "PASS" if sha_binding_ok else "FAIL",
            "source_sha": resolved_source if isinstance(resolved_source, str) else None,
            "candidate_sha": resolved_candidate if isinstance(resolved_candidate, str) else None,
        }
    )
    if not ts_valid:
        checks.append(
            {
                "id": "observed-at-format",
                "status": "FAIL",
                "detail": "explicit --observed-at must be UTC YYYY-MM-DDTHH:MM:SSZ",
            }
        )
    for err in suite_errors:
        checks.append({"id": "suite-selection", "status": "FAIL", "detail": err})

    total_tests = 0
    total_failures = 0
    total_errors = 0
    total_skipped = 0
    unknown_count_suites = 0

    for suite in suites:
        sid = suite["id"]
        pytest_args = list(suite["pytest_args"])
        target_file = pytest_args[0].split("::", 1)[0] if pytest_args else ""
        if not target_file or not (root / target_file).is_file():
            checks.append(
                {
                    "id": sid,
                    "status": "FAIL",
                    "exit_code": 1,
                    "tests": 0,
                    "failures": 0,
                    "errors": 1,
                    "skipped": 0,
                    "error": f"test target file not found: {target_file}",
                    "command": _redact_command([*py_argv, "-m", "pytest", *pytest_args]),
                }
            )
            continue

        junit_name = f"{gate_id}-{sid}.junit.xml"
        log_name = f"{gate_id}-{sid}.pytest.log"
        with tempfile.TemporaryDirectory(prefix="release-evidence-junit-") as tmp:
            tmp_junit = Path(tmp) / "junit.xml"
            cmd = [
                *py_argv,
                "-m",
                "pytest",
                "-p",
                "no:cacheprovider",
                "-o",
                "addopts=",
                "-q",
                "--tb=short",
                f"--junitxml={tmp_junit}",
                *pytest_args,
            ]
            recorded_cmd = [
                junit_name if a == f"--junitxml={tmp_junit}" else a for a in cmd
            ]
            proc = _call_runner(runner, cmd, cwd=root, env=env, timeout=timeout_seconds)
            exit_code = int(proc.returncode)

            log_text = f"$ {_redact_command(recorded_cmd)}\n--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}\n"
            log_bytes = log_text.encode("utf-8", errors="replace")
            log_bytes = _redact(log_bytes.decode("utf-8", errors="replace")).encode("utf-8")
            art_dir.mkdir(parents=True, exist_ok=True)
            (art_dir / log_name).write_bytes(log_bytes)
            log_ref = f"{log_name}#sha256:{_sha256_hex(log_bytes)}"
            evidence_refs.append(log_ref)

            junit_counts: dict[str, Any] | None = None
            junit_present = False
            junit_ref: str | None = None
            if tmp_junit.is_file():
                junit_present = True
                junit_bytes = tmp_junit.read_bytes()
                (art_dir / junit_name).write_bytes(junit_bytes)
                junit_ref = f"{junit_name}#sha256:{_sha256_hex(junit_bytes)}"
                evidence_refs.append(junit_ref)
                junit_counts = _parse_junit_counts(junit_bytes)

            check_item: dict[str, Any] = {
                "id": sid,
                "command": _redact_command(recorded_cmd),
                "exit_code": exit_code,
                "junit_artifact": junit_name if junit_present else None,
                "log_artifact": log_name,
            }
            if junit_counts is not None:
                tests = int(junit_counts["tests"])
                failures = int(junit_counts["failures"])
                errors = int(junit_counts["errors"])
                skipped = int(junit_counts["skipped"])
                ok = exit_code == 0 and failures == 0 and errors == 0 and tests > 0
                check_item.update(
                    {
                        "tests": tests,
                        "failures": failures,
                        "errors": errors,
                        "skipped": skipped,
                        "verification_basis": "pytest_junit_xml_and_exit_code",
                    }
                )
                if junit_counts["failed_tests"]:
                    check_item["failed_tests"] = junit_counts["failed_tests"]
                if tests == 0:
                    check_item["error"] = "pytest reported zero tests for target"
                total_tests += tests
                total_failures += failures
                total_errors += errors
                total_skipped += skipped
            else:
                ok = exit_code == 0
                unknown_count_suites += 1
                check_item.update(
                    {
                        "tests": None,
                        "failures": None,
                        "errors": None,
                        "skipped": None,
                        "verification_basis": "pytest_exit_code",
                        "note": "JUnit XML unavailable (ImportError/parse failure or missing file); PASS requires pytest exit code 0 only",
                    }
                )
            check_item["status"] = "PASS" if ok else "FAIL"
            if not ok and "error" not in check_item:
                tail = _redact((proc.stderr or proc.stdout or "").strip())[-400:]
                if tail:
                    check_item["output_tail"] = tail
            checks.append(check_item)

    status = "PASS" if checks and all(c["status"] == "PASS" for c in checks) else "FAIL"
    if receipt_ts is None:
        receipt_ts = _utc_now_str()

    receipt: dict[str, Any] = {
        "schema": SCHEMA_EVIDENCE,
        "gate_id": gate_id,
        "status": status,
        "source_sha": resolved_source if isinstance(resolved_source, str) else "UNKNOWN",
        "observed_at_utc": receipt_ts,
        "evidence_refs": evidence_refs or [f"{out_path.name}#unresolved"],
        "checks": checks,
        "summary": {
            "tests": None if unknown_count_suites else total_tests,
            "failures": None if unknown_count_suites else total_failures,
            "errors": None if unknown_count_suites else total_errors,
            "skipped": None if unknown_count_suites else total_skipped,
            "suites_total": len(suites),
            "suites_passed": sum(1 for c in checks if c.get("id") != "source-sha-binding" and c.get("status") == "PASS"),
            "verification_basis": (
                "pytest_junit_xml_and_exit_code" if unknown_count_suites == 0 else "mixed_or_pytest_exit_code"
            ),
        },
    }
    if _is_sha40(baseline_sha):
        receipt["baseline_sha"] = baseline_sha
    if environment:
        receipt["environment"] = environment
    _write_json_atomic(out_path, receipt)
    return receipt


# ---------------------------------------------------------------------------
# External review bundle verification and atomic import
# ---------------------------------------------------------------------------


def _is_adapter_identity(value: Any) -> bool:
    if not isinstance(value, str):
        return True
    norm = value.strip().casefold()
    if len(norm) < 3 or norm in ADAPTER_LABELS:
        return True
    return any(norm.startswith(prefix) for prefix in ADAPTER_PREFIXES)


def _identity_strings(report: Mapping[str, Any]) -> list[str]:
    result: list[str] = []
    for key in ("reviewer", "reviewer_session_id"):
        value = report.get(key)
        if isinstance(value, str) and value.strip():
            cleaned = value.strip()
            if cleaned not in result:
                result.append(cleaned)
    return result


def _collect_report_implementer_ids(report: Mapping[str, Any]) -> set[str]:
    ids: set[str] = set()
    for key in ("implementer_id", "implementer_session_id", "author_session_id"):
        value = report.get(key)
        if isinstance(value, str) and value.strip():
            ids.add(value.strip().casefold())
    for key in ("implementer_ids", "implementer_session_ids"):
        value = report.get(key)
        if isinstance(value, list):
            for item in value:
                if isinstance(item, str) and item.strip():
                    ids.add(item.strip().casefold())
    return ids


def _is_open_blocking_finding(item: Any) -> bool:
    if not isinstance(item, Mapping):
        return False
    severity = str(item.get("severity", "")).strip().casefold()
    blocking = severity in {"critical", "high"} or item.get("blocking") is True
    if not blocking:
        return False
    if item.get("resolved") is True:
        return False
    status = str(item.get("status", "")).strip().casefold()
    if status in OPEN_STATUS_EXCLUDED:
        return False
    return True


def _commit_identities(repo_root: Path, candidate_sha: str, runner: Runner) -> set[str]:
    if not _is_sha40(candidate_sha) or not Path(repo_root).is_dir():
        return set()
    proc = _call_runner(
        runner,
        ["git", "-C", str(repo_root), "show", "-s", "--format=%an%x1f%ae%x1f%cn%x1f%ce", candidate_sha],
        cwd=str(repo_root),
        timeout=30,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return set()
    first_line = proc.stdout.strip().splitlines()[0]
    return {part.strip().casefold() for part in first_line.split("\x1f") if part and part.strip()}


def _artifact_ref_matches_review(ref: Any, review_filename: str, review_sha256: str) -> bool:
    return isinstance(ref, str) and (review_filename in ref or review_sha256 in ref)


def verify_review_bundle(
    *,
    bundle_dir: Path | str,
    candidate_sha: str,
    repo_root: Path | str = ".",
    observed_at: str | None = None,
    bom_name: str = "bom.json",
    bom_file: Path | str | None = None,
    review_name: str = "independent-review.json",
    artifact_root: Path | str | None = None,
    implementer_ids: Sequence[str] = (),
    max_age_seconds: int = 86400,
    now: str | None = None,
    runner: Runner | None = None,
    python_cmd: Sequence[str] | None = None,
) -> tuple[bool, list[str], dict[str, Any] | None, dict[str, Any] | None]:
    """Verify an external review bundle without writing anything to dest_dir."""
    runner = runner or _default_runner
    reasons: list[str] = []
    checks: list[dict[str, Any]] = []
    bundle = Path(bundle_dir)
    repo = Path(repo_root)
    commit_impl: set[str] = set()

    ts_explicit = observed_at is not None
    if ts_explicit and _parse_ts(observed_at) is None:
        reasons.append("invalid --observed-at (expected UTC YYYY-MM-DDTHH:MM:SSZ)")
        receipt_ts = _utc_now_str()
    elif ts_explicit and isinstance(observed_at, str):
        receipt_ts = observed_at
    else:
        receipt_ts = _utc_now_str()

    def record(check_id: str, ok: bool, detail: str) -> None:
        checks.append({"id": check_id, "status": "PASS" if ok else "FAIL", "detail": detail})
        if not ok:
            reasons.append(f"{check_id}: {detail}")

    # 1. Candidate SHA format.
    record(
        "candidate-sha-format",
        _is_sha40(candidate_sha),
        "candidate SHA is exact 40-hex" if _is_sha40(candidate_sha) else f"invalid candidate SHA: {candidate_sha!r}",
    )

    # 2. Review report existence/JSON.
    review_path = bundle / review_name
    review_bytes: bytes | None = None
    review_sha: str | None = None
    report: dict[str, Any] | None = None
    if not bundle.is_dir():
        record("bundle-dir-exists", False, f"bundle directory not found: {bundle.name}")
    else:
        record("bundle-dir-exists", True, "bundle directory exists")
    if not review_path.is_file():
        record("review-report-present", False, f"missing review report {review_name}")
    else:
        review_bytes = review_path.read_bytes()
        review_sha = _sha256_hex(review_bytes)
        try:
            loaded = json.loads(review_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            record("review-report-json", False, f"invalid review report JSON: {type(exc).__name__}")
        else:
            if isinstance(loaded, dict):
                report = loaded
                record("review-report-json", True, "review report parsed as JSON object")
            else:
                record("review-report-json", False, "review report root is not a JSON object")

    # 3. Review report semantic checks.
    if report is not None:
        r_cand = report.get("candidate_sha")
        sha_ok = _is_sha40(r_cand) and r_cand == candidate_sha
        for alias in ("source_sha", "reviewed_sha"):
            extra = report.get(alias)
            if extra is not None and extra != candidate_sha:
                sha_ok = False
        record(
            "review-candidate-sha",
            sha_ok,
            "review report candidate_sha binds exact C" if sha_ok else f"review candidate_sha/source_sha mismatch (candidate_sha={r_cand!r})",
        )

        verdicts = [v for v in (report.get("verdict"), report.get("status")) if v is not None]
        verdict_ok = bool(verdicts) and all(
            isinstance(v, str) and v.strip().upper() in ALLOWED_REVIEW_VERDICTS for v in verdicts
        )
        record(
            "review-verdict-pass",
            verdict_ok,
            f"verdict/status in {sorted(ALLOWED_REVIEW_VERDICTS)}" if verdict_ok else f"non-pass review verdict/status: {verdicts!r}",
        )

        identities = _identity_strings(report)
        ident_format_ok = bool(identities) and all(not _is_adapter_identity(i) for i in identities)
        record(
            "reviewer-identity-not-adapter",
            ident_format_ok,
            f"reviewer identity non-empty and not adapter label: {identities}" if ident_format_ok else f"missing or adapter-label reviewer identity: {identities!r}",
        )

        explicit_impl = {s.strip().casefold() for s in implementer_ids if isinstance(s, str) and s.strip()}
        report_impl = _collect_report_implementer_ids(report)
        commit_impl = _commit_identities(repo, candidate_sha, runner)
        all_impl = explicit_impl | report_impl | commit_impl
        overlap = {i.casefold() for i in identities} & all_impl
        role_ok = True
        reviewer_role = report.get("reviewer_role")
        if isinstance(reviewer_role, str) and reviewer_role.strip().casefold() in IMPLEMENTER_ROLES:
            role_ok = False
        if report.get("independent") is False:
            role_ok = False
        separation_ok = ident_format_ok and not overlap and role_ok
        record(
            "reviewer-identity-separation",
            separation_ok,
            "reviewer identity disjoint from implementer/commit identities and non-author role"
            if separation_ok
            else f"reviewer independence failed (overlap={sorted(overlap)}, reviewer_role={reviewer_role!r}, independent={report.get('independent')!r})",
        )

        findings = report.get("findings")
        findings_ok = True
        blocking_count = 0
        if findings is not None and not isinstance(findings, list):
            findings_ok = False
        elif isinstance(findings, list):
            blocking_count = sum(1 for item in findings if _is_open_blocking_finding(item))
            findings_ok = blocking_count == 0
        record(
            "review-findings-clear",
            findings_ok,
            "no unresolved critical/high findings" if findings_ok else f"{blocking_count} unresolved critical/high/blocking finding(s) or malformed findings",
        )

        r_checks = report.get("checks")
        checks_ok = True
        if r_checks is not None:
            if not isinstance(r_checks, list):
                checks_ok = False
            else:
                for item in r_checks:
                    if not isinstance(item, Mapping) or str(item.get("status", "")).upper() != "PASS":
                        checks_ok = False
                        break
        record(
            "review-checks-pass",
            checks_ok,
            "all reported review checks PASS" if checks_ok else "review report checks contain non-PASS items or malformed checks",
        )

        # Optional review report timestamp freshness when field is present.
        report_ts_raw = report.get("observed_at") or report.get("reviewed_at")
        if report_ts_raw is not None:
            obs_dt = _parse_ts(report_ts_raw)
            now_dt = _parse_ts(now) if now is not None else datetime.now(timezone.utc).replace(microsecond=0)
            ts_fresh = obs_dt is not None and now_dt is not None and timedelta(0) <= (now_dt - obs_dt) <= timedelta(seconds=max_age_seconds)
            record(
                "review-report-freshness",
                ts_fresh,
                "review report observed_at within freshness window" if ts_fresh else f"review report timestamp missing/stale/future: {report_ts_raw!r}",
            )
    else:
        for cid in (
            "review-candidate-sha",
            "review-verdict-pass",
            "reviewer-identity-not-adapter",
            "reviewer-identity-separation",
            "review-findings-clear",
            "review-checks-pass",
        ):
            record(cid, False, "skipped: review report unavailable")

    # 4. BOM structure, candidate binding and acceptance-to-review linkage.
    bom_path = Path(bom_file) if bom_file is not None else bundle / bom_name
    bom_bytes: bytes | None = None
    bom_sha: str | None = None
    bom_data: dict[str, Any] | None = None
    if not bom_path.is_file():
        record("bom-present", False, f"missing BOM file: {bom_path.name}")
    else:
        bom_bytes = bom_path.read_bytes()
        bom_sha = _sha256_hex(bom_bytes)
        try:
            loaded_bom = json.loads(bom_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            record("bom-json", False, f"invalid BOM JSON: {type(exc).__name__}")
        else:
            if isinstance(loaded_bom, dict):
                bom_data = loaded_bom
                record("bom-json", True, "BOM parsed as JSON object")
            else:
                record("bom-json", False, "BOM root is not a JSON object")

    resolved_artifact_root: Path | None = None
    if artifact_root is not None:
        resolved_artifact_root = Path(artifact_root)
        record(
            "artifact-root-present",
            resolved_artifact_root.is_dir(),
            "artifact root directory exists" if resolved_artifact_root.is_dir() else f"artifact root directory missing: {resolved_artifact_root.name}",
        )
    elif bundle.is_dir() and (bundle / "artifacts").is_dir():
        resolved_artifact_root = bundle / "artifacts"

    if bom_data is not None:
        b_cand = bom_data.get("candidate_sha")
        record(
            "bom-candidate-sha",
            _is_sha40(b_cand) and b_cand == candidate_sha,
            "BOM candidate_sha == C" if b_cand == candidate_sha else f"BOM candidate_sha {b_cand!r} != expected C",
        )
        acc = bom_data.get("acceptance")
        acc_status = acc.get("status") if isinstance(acc, Mapping) else None
        acc_refs = acc.get("evidence_refs") if isinstance(acc, Mapping) else None
        refs_valid = isinstance(acc_refs, list) and bool(acc_refs) and all(
            isinstance(r, str) and r.strip() for r in acc_refs
        )
        record(
            "bom-acceptance-pass",
            acc_status == "PASS" and refs_valid,
            "BOM acceptance.status PASS with non-empty evidence_refs"
            if acc_status == "PASS" and refs_valid
            else f"BOM acceptance invalid (status={acc_status!r})",
        )
        linked = False
        if refs_valid and review_sha is not None:
            linked = any(_artifact_ref_matches_review(r, review_path.name, review_sha) for r in acc_refs)
        record(
            "bom-acceptance-review-linkage",
            linked,
            "BOM acceptance.evidence_refs references review report basename or sha256"
            if linked
            else "BOM acceptance.evidence_refs does not reference the verified review report",
        )
    else:
        record("bom-candidate-sha", False, "BOM unavailable")
        record("bom-acceptance-pass", False, "BOM unavailable")
        record("bom-acceptance-review-linkage", False, "BOM unavailable")

    # 5. Independent release_bom CLI re-validation of exact BOM bytes.
    bom_receipt: dict[str, Any] | None = None
    bom_rc: int | None = None
    if bom_bytes is not None and _parse_ts(receipt_ts) is not None and _is_sha40(candidate_sha):
        py_bin = list(python_cmd) if python_cmd else [sys.executable]
        head_at_repo = _git_head(repo) if repo.is_dir() else None
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["GIT_TERMINAL_PROMPT"] = "0"
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(MODULE_ROOT) + (os.pathsep + existing_pp if existing_pp else "")
        with tempfile.TemporaryDirectory(prefix="release-evidence-bom-") as tmp:
            tmp_out = Path(tmp) / "bom-validation.json"
            cmd = [
                *py_bin,
                "-m",
                "tools.release_bom",
                "validate",
                "--bom",
                str(bom_path.resolve()),
                "--mode",
                "release_candidate",
                "--source-sha",
                candidate_sha,
                "--observed-at",
                receipt_ts,
                "--output",
                str(tmp_out),
            ]
            if head_at_repo == candidate_sha and repo.is_dir():
                cmd.extend(["--repo-root", str(repo.resolve())])
            if resolved_artifact_root is not None:
                cmd.extend(["--artifact-root", str(resolved_artifact_root.resolve())])
            proc = _call_runner(runner, cmd, cwd=str(repo) if repo.is_dir() else str(bundle), env=env, timeout=120)
            bom_rc = proc.returncode
            raw_receipt: Any = None
            if tmp_out.is_file():
                try:
                    raw_receipt = json.loads(tmp_out.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    raw_receipt = None
            if raw_receipt is None and proc.stdout.strip():
                try:
                    raw_receipt = json.loads(proc.stdout)
                except json.JSONDecodeError:
                    raw_receipt = None
            if isinstance(raw_receipt, dict):
                bom_receipt = raw_receipt

    bom_valid_ok = False
    bom_hash_ok = False
    if bom_receipt is not None and bom_sha is not None:
        error_findings = [
            f for f in (bom_receipt.get("findings") or [])
            if isinstance(f, Mapping) and f.get("severity") == "ERROR"
        ]
        bom_valid_ok = (
            bom_rc == 0
            and bom_receipt.get("schema") == SCHEMA_BOM_VALIDATION
            and bom_receipt.get("mode") == "release_candidate"
            and bom_receipt.get("status") == "PASS"
            and bom_receipt.get("verdict") == "RELEASE_CANDIDATE_VALID"
            and bom_receipt.get("valid") is True
            and bom_receipt.get("acceptance_status") == "PASS"
            and bom_receipt.get("source_sha") == candidate_sha
            and not error_findings
            and _parse_ts(bom_receipt.get("observed_at")) is not None
        )
        bom_hash_ok = bom_receipt.get("bom_file_sha256") == bom_sha
        record(
            "release-bom-validate",
            bom_valid_ok,
            f"release_bom validate rc={bom_rc} verdict={bom_receipt.get('verdict')} status={bom_receipt.get('status')}"
            if bom_valid_ok
            else f"release_bom validate failed (rc={bom_rc}, status={bom_receipt.get('status')}, errors={len(error_findings)})",
        )
        record(
            "bom-file-sha256-binding",
            bom_hash_ok,
            "validated receipt bom_file_sha256 matches exact bundle BOM bytes"
            if bom_hash_ok
            else "bom_file_sha256 mismatch or missing (BOM tampered or mismatched)",
        )
    else:
        record("release-bom-validate", False, f"release_bom validation not runnable or produced no receipt (rc={bom_rc})")
        record("bom-file-sha256-binding", False, "no validated bom_file_sha256 binding")

    if receipt_ts is None:
        receipt_ts = _utc_now_str()

    if reasons or report is None or bom_receipt is None or review_sha is None or bom_sha is None or bom_bytes is None:
        return False, reasons, None, None

    primary_reviewer = identities[0]
    session_id = report.get("reviewer_session_id") if isinstance(report.get("reviewer_session_id"), str) else None
    artifact_verification = (bom_receipt.get("evidence") or {}).get("artifact_verification") if isinstance(bom_receipt.get("evidence"), Mapping) else None
    release_id = bom_receipt.get("release_id")

    indep_refs = [
        f"{review_path.name}#sha256:{review_sha}",
        f"{bom_path.name}#sha256:{bom_sha}",
    ]
    if isinstance(release_id, str) and release_id.strip():
        indep_refs.append(f"release-bom:{release_id}")

    indep_receipt = {
        "schema": SCHEMA_EVIDENCE,
        "gate_id": "independent-evidence",
        "status": "PASS",
        "source_sha": candidate_sha,
        "observed_at_utc": receipt_ts,
        "independent": True,
        "reviewer": primary_reviewer,
        "evidence_refs": indep_refs,
        "checks": [c for c in checks if c["status"] == "PASS"],
        "details": {
            "review_report_sha256": review_sha,
            "review_report_filename": review_path.name,
            "reviewer_session_id": session_id,
            "bom_sha256": bom_sha,
            "bom_file_sha256": bom_sha,
            "bom_canonical_sha256": bom_receipt.get("bom_sha256"),
            "bom_release_id": release_id if isinstance(release_id, str) else None,
            "artifact_verification": artifact_verification,
            "independence_verification": {
                "basis": "external_review_report_sha256_and_candidate_binding_plus_identity_separation",
                "fields_checked": [
                    "candidate_sha",
                    "verdict/status",
                    "reviewer/reviewer_session_id",
                    "reviewer_role",
                    "independent",
                    "findings",
                    "checks",
                    "acceptance.evidence_refs",
                ],
                "implementer_ids_from_cli_count": len([s for s in implementer_ids if s]),
                "implementer_ids_from_report_count": len(_collect_report_implementer_ids(report)),
                "commit_author_committer_overlap_checked": bool(commit_impl),
                "reviewer_disjoint_from_implementers": True,
                "cryptographic_signature_verified": False,
                "trust_anchor_note": "CI verifies structure, identity separation and SHA/byte binding; organizational independence requires review produced in a separate reviewer session/workflow.",
            },
        },
    }
    return True, [], indep_receipt, bom_receipt


def import_review_bundle(
    *,
    bundle_dir: Path | str,
    dest_dir: Path | str,
    candidate_sha: str,
    repo_root: Path | str = ".",
    observed_at: str | None = None,
    bom_name: str = "bom.json",
    bom_file: Path | str | None = None,
    review_name: str = "independent-review.json",
    artifact_root: Path | str | None = None,
    implementer_ids: Sequence[str] = (),
    max_age_seconds: int = 86400,
    now: str | None = None,
    rejection_report: Path | str | None = None,
    runner: Runner | None = None,
    python_cmd: Sequence[str] | None = None,
) -> tuple[int, list[str]]:
    """Verify external bundle first; write to dest_dir only on full PASS."""
    ok, reasons, indep_receipt, bom_receipt = verify_review_bundle(
        bundle_dir=bundle_dir,
        candidate_sha=candidate_sha,
        repo_root=repo_root,
        observed_at=observed_at,
        bom_name=bom_name,
        bom_file=bom_file,
        review_name=review_name,
        artifact_root=artifact_root,
        implementer_ids=implementer_ids,
        max_age_seconds=max_age_seconds,
        now=now,
        runner=runner,
        python_cmd=python_cmd,
    )
    dest = Path(dest_dir)

    if ok and indep_receipt is not None and bom_receipt is not None:
        try:
            dest.mkdir(parents=True, exist_ok=True)
            payloads = {
                dest / "independent-evidence.json": indep_receipt,
                dest / "release-bom-validation.json": bom_receipt,
            }
            temp_files: list[tuple[Path, Path]] = []
            for target, payload in payloads.items():
                data = (json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n").encode("utf-8")
                fd, tmp_name = tempfile.mkstemp(prefix=".import-", suffix=".tmp", dir=str(dest))
                with os.fdopen(fd, "wb") as fh:
                    fh.write(data)
                temp_files.append((Path(tmp_name), target))
            replaced: list[Path] = []
            try:
                for tmp_path, target in temp_files:
                    os.replace(tmp_path, target)
                    replaced.append(target)
            except OSError:
                for target in replaced:
                    try:
                        target.unlink()
                    except OSError:
                        pass
                raise
            finally:
                for tmp_path, _ in temp_files:
                    if tmp_path.exists():
                        try:
                            tmp_path.unlink()
                        except OSError:
                            pass
        except OSError as exc:
            ok = False
            reasons.append(f"atomic write failed: {type(exc).__name__}: {_redact(exc)}")

    if not ok:
        if rejection_report is not None:
            rep_path = Path(rejection_report)
            # Never write a rejection report inside dest_dir (keeps dest_dir clean).
            try:
                rep_resolved = rep_path.resolve()
                dest_resolved = dest.resolve()
                inside_dest = rep_resolved == dest_resolved or dest_resolved in rep_resolved.parents
            except OSError:
                inside_dest = True
            if not inside_dest:
                report_doc = {
                    "report_kind": "release-evidence-import-rejection",
                    "gate_ids": ["independent-evidence", "release-bom"],
                    "candidate_sha": candidate_sha if _is_sha40(candidate_sha) else None,
                    "observed_at_utc": _utc_now_str(),
                    "status": "REJECTED",
                    "reasons": [_redact(r)[:500] for r in reasons],
                }
                try:
                    _write_json_atomic(rep_path, report_doc)
                except OSError:
                    pass
        return 1, reasons
    return 0, []


# ---------------------------------------------------------------------------
# runtime-identity producer
# ---------------------------------------------------------------------------


def _norm_digest(value: Any) -> str | None:
    if not isinstance(value, str) or not DIGEST_RE.fullmatch(value.strip()):
        return None
    hex_part = value.strip().split(":", 1)[-1]
    return f"sha256:{hex_part}"


def produce_runtime_identity(
    *,
    candidate_sha: str,
    image: str,
    digest: str,
    output: Path | str,
    provenance: str = "local_ci_build",
    build_label_sha: str | None = None,
    label_key: str = "org.opencontainers.image.revision",
    repo_root: Path | str = ".",
    observed_at: str | None = None,
    environment: str | None = None,
    runner: Runner | None = None,
) -> dict[str, Any]:
    """Verify a real docker image inspect .Id/repo digest and revision label."""
    runner = runner or _default_runner
    out_path = Path(output)
    checks: list[dict[str, Any]] = []
    evidence_refs: list[str] = []

    sha_ok = _is_sha40(candidate_sha)
    checks.append({"id": "candidate-sha-format", "status": "PASS" if sha_ok else "FAIL"})
    provenance_ok = provenance in {"local_ci_build", "registry_digest"}
    checks.append({"id": "provenance-valid", "status": "PASS" if provenance_ok else "FAIL", "provenance": provenance})
    norm_expected = _norm_digest(digest)
    digest_fmt_ok = norm_expected is not None
    checks.append(
        {
            "id": "image-digest-format",
            "status": "PASS" if digest_fmt_ok else "FAIL",
            "digest": digest if isinstance(digest, str) else None,
        }
    )

    expected_label_sha = build_label_sha if build_label_sha is not None else candidate_sha
    label_val: str | None = None
    verified_inspect = False
    inspect_json_sha: str | None = None

    if digest_fmt_ok and isinstance(image, str) and image.strip():
        proc = _call_runner(
            runner,
            ["docker", "image", "inspect", image],
            cwd=str(repo_root),
            timeout=60,
        )
        inspect_rc_ok = proc.returncode == 0
        parsed: Any = None
        if inspect_rc_ok:
            try:
                parsed = json.loads(proc.stdout)
            except json.JSONDecodeError:
                parsed = None
        inspect_obj = parsed[0] if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict) else None
        inspect_ok = inspect_rc_ok and inspect_obj is not None
        checks.append(
            {
                "id": "docker-image-inspect",
                "status": "PASS" if inspect_ok else "FAIL",
                "exit_code": int(proc.returncode),
            }
        )
        if inspect_ok and inspect_obj is not None:
            raw_inspect = proc.stdout.encode("utf-8")
            inspect_json_sha = _sha256_hex(raw_inspect)
            evidence_refs.append(f"docker-inspect:{image}#sha256:{inspect_json_sha}")
            actual_id = _norm_digest(inspect_obj.get("Id"))
            repo_digests = inspect_obj.get("RepoDigests") if isinstance(inspect_obj.get("RepoDigests"), list) else []
            repo_digest_match = any(
                isinstance(entry, str) and _norm_digest(entry.split("@")[-1]) == norm_expected for entry in repo_digests
            )
            if provenance == "registry_digest":
                digest_match = repo_digest_match
            else:
                digest_match = actual_id == norm_expected
            checks.append(
                {
                    "id": "image-digest-match",
                    "status": "PASS" if digest_match else "FAIL",
                    "expected_digest": norm_expected,
                    "inspect_id": actual_id,
                    "provenance": provenance,
                }
            )
            config = inspect_obj.get("Config") if isinstance(inspect_obj.get("Config"), Mapping) else {}
            labels = config.get("Labels") if isinstance(config.get("Labels"), Mapping) else {}
            raw_label = labels.get(label_key)
            label_val = raw_label if isinstance(raw_label, str) else None
            label_ok = label_val == expected_label_sha and label_val == candidate_sha
            checks.append(
                {
                    "id": "image-revision-label",
                    "status": "PASS" if label_ok else "FAIL",
                    "label_key": label_key,
                    "label_source_sha": label_val,
                    "expected_label_sha": expected_label_sha,
                }
            )
            verified_inspect = all(c["status"] == "PASS" for c in checks)
    else:
        checks.append(
            {
                "id": "docker-image-inspect",
                "status": "FAIL",
                "detail": "skipped docker inspect because digest format or image ref is invalid",
            }
        )
        checks.append({"id": "image-digest-match", "status": "FAIL"})
        checks.append({"id": "image-revision-label", "status": "FAIL"})

    status = "PASS" if checks and all(c["status"] == "PASS" for c in checks) else "FAIL"
    receipt: dict[str, Any] = {
        "schema": SCHEMA_EVIDENCE,
        "gate_id": "runtime-identity",
        "status": status,
        "source_sha": candidate_sha if isinstance(candidate_sha, str) else "UNKNOWN",
        "observed_at_utc": observed_at if _parse_ts(observed_at) is not None else _utc_now_str(),
        "evidence_refs": evidence_refs or [f"docker-inspect-request:{_slug(str(image))}:{str(norm_expected or digest)[:24]}"],
        "checks": checks,
        "details": {
            "runtime_identity": {
                "image": str(image or ""),
                "digest": norm_expected if norm_expected is not None else str(digest or ""),
                "provenance": provenance,
                "label_key": label_key,
                "label_source_sha": label_val,
                "verified_inspect": verified_inspect,
            }
        },
    }
    if environment:
        receipt["environment"] = environment
    _write_json_atomic(out_path, receipt)
    return receipt


# ---------------------------------------------------------------------------
# release-route verification
# ---------------------------------------------------------------------------

_DEPLOY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("docker-push", re.compile(r"\bdocker\s+push\b")),
    ("docker-build-push-action", re.compile(r"docker/build-push-action@")),
    ("github-release", re.compile(r"\bgh\s+release\s+(?:create|upload)\b|softprops/action-gh-release@")),
    ("gh-pages-deploy", re.compile(r"actions/deploy-pages@|peaceiris/actions-gh-pages@")),
    ("kubernetes-deploy", re.compile(r"\bkubectl\s+(?:apply|rollout|set\s+image)\b")),
    ("helm-deploy", re.compile(r"\bhelm\s+(?:upgrade|install)\b")),
    ("railway-deploy", re.compile(r"\brailway\s+(?:up|deploy)\b")),
    ("pypi-publish", re.compile(r"\btwine\s+upload\b")),
    ("wrangler-deploy", re.compile(r"\bwrangler\s+deploy\b")),
    ("fly-deploy", re.compile(r"\b(?:flyctl|fly)\s+deploy\b")),
    ("vercel-deploy", re.compile(r"\bvercel\s+deploy\b")),
)


def _glob_regex(pattern: str) -> re.Pattern[str]:
    out: list[str] = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "*":
            if i + 1 < len(pattern) and pattern[i + 1] == "*":
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif ch == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(ch))
        i += 1
    return re.compile("^" + "".join(out) + "$")


def _prefix_of(pattern: str) -> str:
    return re.split(r"[*?[]", pattern, maxsplit=1)[0]


def _globs_overlap(a: str, b: str) -> bool:
    if a == b or a == "*" or b == "*":
        return True
    if _glob_regex(a).fullmatch(b) or _glob_regex(b).fullmatch(a):
        return True
    pa, pb = _prefix_of(a), _prefix_of(b)
    return bool(pa and pb and (pa.startswith(pb) or pb.startswith(pa)))


def _glob_covers(parent_pattern: str, child_pattern: str) -> bool:
    if parent_pattern in {"~ALL", "*"}:
        return True
    if _glob_regex(parent_pattern).fullmatch(child_pattern):
        return True
    pa, pc = _prefix_of(parent_pattern), _prefix_of(child_pattern)
    return bool(pa and pc and pc.startswith(pa) and "*" not in pa)


def _list_items_after_key(lines: Sequence[str], key: str) -> list[str]:
    values: list[str] = []
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        m = re.match(rf"^(\s*){re.escape(key)}:\s*(.*)$", line)
        if not m:
            idx += 1
            continue
        base_indent = len(m.group(1))
        rest = m.group(2).strip()
        if rest.startswith("[") and rest.endswith("]"):
            for part in rest[1:-1].split(","):
                cleaned = part.strip().strip("'\"")
                if cleaned:
                    values.append(cleaned)
        elif rest and not rest.startswith("#"):
            cleaned = rest.strip("'\"")
            if cleaned:
                values.append(cleaned)
        j = idx + 1
        while j < len(lines):
            nxt = lines[j]
            if not nxt.strip():
                j += 1
                continue
            indent = len(nxt) - len(nxt.lstrip(" "))
            if indent <= base_indent:
                break
            item_m = re.match(r"^\s*-\s*(.+?)\s*$", nxt)
            if item_m:
                raw = item_m.group(1).strip()
                cleaned = raw.split("#", 1)[0].strip().strip("'\"")
                if cleaned:
                    values.append(cleaned)
            j += 1
        idx = j
    return values


def _scan_single_workflow(path: Path, rel_name: str) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    non_comment_lines = []
    for line in raw.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("#"):
            continue
        non_comment_lines.append(line.split("#", 1)[0])
    text_nc = "\n".join(non_comment_lines)

    tag_globs: set[str] = set(_list_items_after_key(non_comment_lines, "tags"))
    for m in re.finditer(r"refs/tags/([A-Za-z0-9_.*\-/]+)", text_nc):
        tok = m.group(1)
        start = m.start()
        same_stmt = text_nc[max(0, start - 60) : m.end() + 10]
        if "*" in tok or "?" in tok:
            tag_globs.add(tok)
        elif "==" in same_stmt:
            tag_globs.add(tok)
        else:
            tag_globs.add(tok + "*")

    env_names: set[str] = set()
    for m in re.finditer(r"(?m)^\s*environment:\s*([A-Za-z0-9_.-]+)\s*$", text_nc):
        env_names.add(m.group(1))
    lines_nc = text_nc.splitlines()
    for idx, line in enumerate(lines_nc):
        if re.match(r"^\s*environment:\s*$", line):
            base = len(line) - len(line.lstrip(" "))
            for j in range(idx + 1, len(lines_nc)):
                nxt = lines_nc[j]
                if not nxt.strip():
                    continue
                indent = len(nxt) - len(nxt.lstrip(" "))
                if indent <= base:
                    break
                nm = re.match(r"^\s*name:\s*['\"]?([^'\"\s]+)['\"]?\s*$", nxt)
                if nm:
                    env_names.add(nm.group(1))

    deploy_sites: list[dict[str, Any]] = []
    push_true = bool(re.search(r"(?m)^\s*push:\s*true\s*$", text_nc))
    for line_no, line in enumerate(lines_nc, start=1):
        for target, pattern in _DEPLOY_PATTERNS:
            if target == "docker-build-push-action" and not push_true:
                continue
            if pattern.search(line):
                deploy_sites.append(
                    {
                        "file": rel_name,
                        "line": line_no,
                        "target": target,
                        "evidence": line.strip()[:160],
                    }
                )

    return {
        "file": rel_name,
        "tag_globs": sorted(tag_globs),
        "environment_names": sorted(env_names),
        "deploy_sites": deploy_sites,
    }


def scan_release_routes(repo_root: Path | str, route: str) -> dict[str, Any]:
    """Statically scan repository workflows for route existence and deploy duplicates."""
    root = Path(repo_root)
    route_text = (route or "").strip()
    kind = "tag"
    pattern = route_text
    if route_text.startswith("tag:"):
        pattern = route_text.split(":", 1)[1]
    elif route_text.startswith("github-environment:"):
        kind = "environment"
        pattern = route_text.split(":", 1)[1]
    elif route_text.startswith("branch:"):
        kind = "branch"
        pattern = route_text.split(":", 1)[1]
    if kind == "tag" and pattern.startswith("refs/tags/"):
        pattern = pattern[len("refs/tags/") :]

    wf_dir = root / ".github" / "workflows"
    workflows: list[dict[str, Any]] = []
    if wf_dir.is_dir():
        files = sorted(list(wf_dir.glob("*.yml")) + list(wf_dir.glob("*.yaml")))
        for wf in files:
            if wf.is_file():
                workflows.append(_scan_single_workflow(wf, wf.relative_to(root).as_posix()))

    matching: list[dict[str, Any]] = []
    for wf in workflows:
        if kind == "tag":
            if pattern and any(_globs_overlap(pattern, tg) for tg in wf["tag_globs"]):
                matching.append(wf)
        elif kind == "environment":
            if pattern and pattern in wf["environment_names"]:
                matching.append(wf)
        elif kind == "branch":
            matching.append(wf)  # branch routes validated via branch protection evidence

    route_deploy_sites = [site for wf in matching for site in wf["deploy_sites"]]
    by_target: dict[str, list[dict[str, Any]]] = {}
    for site in route_deploy_sites:
        by_target.setdefault(site["target"], []).append(site)
    duplicates: list[dict[str, Any]] = []
    for target, sites in sorted(by_target.items()):
        if len(sites) > 1:
            duplicates.append(
                {
                    "target": target,
                    "site_count": len(sites),
                    "files": sorted({s["file"] for s in sites}),
                    "sites": sites,
                }
            )

    env_names_on_route = sorted({env for wf in matching for env in wf["environment_names"]})
    return {
        "kind": kind,
        "pattern": pattern,
        "route_exists": bool(matching),
        "matching_workflow_count": len(matching),
        "matching_workflows": [wf["file"] for wf in matching],
        "deployment_site_count": len(route_deploy_sites),
        "duplicates": duplicates,
        "duplicate_deployment_route": len(duplicates) > 0,
        "route_environment_names": env_names_on_route,
        "workflows_scanned": len(workflows),
    }


def _normalize_ref_pattern(pattern: str) -> str:
    p = pattern.strip()
    if p.startswith("refs/") or p.startswith("~"):
        return p
    return f"refs/tags/{p}"


def _ruleset_covers_tag(ruleset: Mapping[str, Any], tag_pattern: str) -> tuple[bool, str]:
    if str(ruleset.get("target", "")).lower() != "tag":
        return False, "target is not tag"
    enforcement = str(ruleset.get("enforcement", "")).lower()
    if enforcement != "active":
        return False, f"enforcement is {enforcement or 'missing'} (must be active)"
    conditions = ruleset.get("conditions") if isinstance(ruleset.get("conditions"), Mapping) else {}
    ref_name = conditions.get("ref_name") if isinstance(conditions.get("ref_name"), Mapping) else {}
    include = ref_name.get("include") if isinstance(ref_name.get("include"), list) else []
    exclude = ref_name.get("exclude") if isinstance(ref_name.get("exclude"), list) else []
    route_ref_glob = f"refs/tags/{tag_pattern}"

    includes = [_normalize_ref_pattern(x) for x in include if isinstance(x, str) and x.strip()]
    covered = any(_glob_covers(inc, route_ref_glob) for inc in includes)
    if not covered:
        return False, f"include patterns {include!r} do not cover {route_ref_glob}"
    excludes = [_normalize_ref_pattern(x) for x in exclude if isinstance(x, str) and x.strip()]
    for exc in excludes:
        if _globs_overlap(exc, route_ref_glob):
            return False, f"exclude pattern {exc} overlaps route ref pattern {route_ref_glob}"

    rules = ruleset.get("rules") if isinstance(ruleset.get("rules"), list) else []
    rule_types = {str(r.get("type", "")).lower() for r in rules if isinstance(r, Mapping)}
    if not rule_types or not (rule_types & PROTECTIVE_RULESET_RULES):
        return False, f"ruleset lacks protective rules (found {sorted(rule_types)})"
    return True, "active tag ruleset covers route and has protective rules"


def _load_protection_files(paths: Sequence[str]) -> tuple[list[Any], list[str]]:
    docs: list[Any] = []
    errors: list[str] = []
    for raw in paths:
        p = Path(raw)
        if not p.is_file():
            errors.append(f"protection evidence file missing: {p.name}")
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"protection evidence file invalid JSON ({p.name}): {type(exc).__name__}")
            continue
        docs.append(data)
    return docs, errors


def _collect_rulesets_from_docs(docs: Sequence[Any]) -> list[dict[str, Any]]:
    rulesets: list[dict[str, Any]] = []
    for doc in docs:
        items: list[Any] = []
        if isinstance(doc, list):
            items = doc
        elif isinstance(doc, Mapping):
            if isinstance(doc.get("rulesets"), list):
                items = list(doc["rulesets"])
            elif "rules" in doc and "target" in doc:
                items = [doc]
            elif "rules" in doc and isinstance(doc.get("name"), str) and isinstance(doc.get("conditions"), Mapping):
                items = [doc]
        for item in items:
            if isinstance(item, dict) and "rules" in item and "target" in item:
                rulesets.append(item)
    return rulesets


def _env_protection_verified(docs: Sequence[Any], env_names: Sequence[str]) -> tuple[bool, list[str]]:
    verified: list[str] = []
    for env_name in env_names:
        ok = False
        for doc in docs:
            candidates = doc if isinstance(doc, list) else [doc]
            for item in candidates:
                if not isinstance(item, Mapping):
                    continue
                name = item.get("name") or item.get("environment")
                if name != env_name:
                    continue
                rules = item.get("protection_rules")
                if isinstance(rules, list) and rules:
                    rule_types = {str(r.get("type", "")) for r in rules if isinstance(r, Mapping)}
                    if rule_types & {"required_reviewers", "wait_timer", "branch_policy"}:
                        ok = True
        if ok:
            verified.append(env_name)
    return len(verified) == len(list(env_names)), verified


def produce_release_route(
    *,
    route: str,
    candidate_sha: str,
    output: Path | str,
    repo_root: Path | str = ".",
    protection_evidence: Sequence[str] = (),
    api_repo: str | None = None,
    observed_at: str | None = None,
    environment: str | None = None,
    runner: Runner | None = None,
) -> dict[str, Any]:
    """Verify release route existence, protection and duplicate deployments."""
    runner = runner or _default_runner
    out_path = Path(output)
    route_str = (route or "").strip()
    scan = scan_release_routes(repo_root, route_str) if route_str else {
        "kind": "tag",
        "pattern": "",
        "route_exists": False,
        "matching_workflow_count": 0,
        "matching_workflows": [],
        "deployment_site_count": 0,
        "duplicates": [],
        "duplicate_deployment_route": False,
        "route_environment_names": [],
        "workflows_scanned": 0,
    }

    checks: list[dict[str, Any]] = []
    reasons: list[str] = []
    evidence_refs: list[str] = []

    sha_ok = _is_sha40(candidate_sha)
    checks.append({"id": "candidate-sha-format", "status": "PASS" if sha_ok else "FAIL"})
    if not sha_ok:
        reasons.append("candidate SHA must be exact 40-hex")

    route_ok = bool(route_str) and bool(scan["route_exists"])
    checks.append(
        {
            "id": "release-route-exists",
            "status": "PASS" if route_ok else "FAIL",
            "route": route_str,
            "matching_workflows": scan["matching_workflows"],
        }
    )
    if not route_ok:
        reasons.append(f"release route {route_str!r} does not match an explicit trigger/environment in .github/workflows")

    docs, file_errors = _load_protection_files(protection_evidence)
    for path_str in protection_evidence:
        p = Path(path_str)
        if p.is_file():
            evidence_refs.append(f"protection-evidence:{p.name}#sha256:{_sha256_hex(p.read_bytes())}")
    reasons.extend(file_errors)

    api_errors: list[str] = []
    if api_repo and route_str:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", api_repo):
            api_errors.append(f"invalid --api-repo format: {api_repo!r}")
        else:
            proc = _call_runner(
                runner,
                ["gh", "api", f"repos/{api_repo}/rulesets"],
                cwd=str(repo_root),
                timeout=30,
            )
            if proc.returncode != 0:
                err_tail = _redact(proc.stderr.strip())[-300:]
                api_errors.append(f"gh api rulesets failed rc={proc.returncode}: {err_tail}")
            else:
                try:
                    listed = json.loads(proc.stdout)
                except json.JSONDecodeError:
                    listed = None
                    api_errors.append("gh api rulesets returned non-JSON output")
                if isinstance(listed, list):
                    for item in listed:
                        if not isinstance(item, dict):
                            continue
                        if "conditions" in item and "rules" in item:
                            docs.append(item)
                        elif isinstance(item.get("id"), int) or str(item.get("id", "")).isdigit():
                            detail_proc = _call_runner(
                                runner,
                                ["gh", "api", f"repos/{api_repo}/rulesets/{item['id']}"],
                                cwd=str(repo_root),
                                timeout=30,
                            )
                            if detail_proc.returncode != 0:
                                err_tail = _redact(detail_proc.stderr.strip())[-300:]
                                api_errors.append(f"gh api ruleset {item['id']} failed rc={detail_proc.returncode}: {err_tail}")
                            else:
                                try:
                                    detail_doc = json.loads(detail_proc.stdout)
                                    if isinstance(detail_doc, dict):
                                        docs.append(detail_doc)
                                except json.JSONDecodeError:
                                    api_errors.append(f"gh api ruleset {item['id']} returned invalid JSON")
                elif listed is not None:
                    api_errors.append("gh api rulesets expected list response")

    env_names_required: list[str] = []
    if scan["kind"] == "environment":
        env_names_required = [scan["pattern"]] if scan["pattern"] else []
    elif scan["route_environment_names"]:
        env_names_required = list(scan["route_environment_names"])

    if env_names_required and api_repo and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", api_repo):
        for env_name in env_names_required:
            env_proc = _call_runner(
                runner,
                ["gh", "api", f"repos/{api_repo}/environments/{env_name}"],
                cwd=str(repo_root),
                timeout=30,
            )
            if env_proc.returncode != 0:
                err_tail = _redact(env_proc.stderr.strip())[-300:]
                api_errors.append(f"gh api environment {env_name} failed rc={env_proc.returncode}: {err_tail}")
            else:
                try:
                    env_doc = json.loads(env_proc.stdout)
                    if isinstance(env_doc, dict):
                        docs.append(env_doc)
                except json.JSONDecodeError:
                    api_errors.append(f"gh api environment {env_name} returned invalid JSON")

    reasons.extend(api_errors)
    api_ok = not api_errors and not file_errors

    rulesets = _collect_rulesets_from_docs(docs)
    qualifying_rulesets: list[dict[str, Any]] = []
    ruleset_eval_notes: list[str] = []
    if scan["kind"] == "tag":
        for rs in rulesets:
            ok, why = _ruleset_covers_tag(rs, scan["pattern"])
            ruleset_eval_notes.append(f"{rs.get('name', rs.get('id', '?'))}: {why}")
            if ok:
                qualifying_rulesets.append(rs)
    elif scan["kind"] == "branch" and route_str:
        branch_name = route_str.split(":", 1)[1]
        for doc in docs:
            if isinstance(doc, Mapping) and ("required_status_checks" in doc or "enforce_admins" in doc):
                if doc.get("branch") in (None, branch_name):
                    qualifying_rulesets.append(dict(doc))

    env_prot_ok, env_prot_verified = _env_protection_verified(docs, env_names_required)
    ruleset_ok = bool(qualifying_rulesets) if scan["kind"] in {"tag", "branch"} else True

    protection_verified = bool(api_ok and ruleset_ok and env_prot_ok and (route_ok))
    protected = protection_verified
    authorized = bool(protection_verified)

    duplicate_deployment = bool(scan["duplicate_deployment_route"])
    dup_ok = not duplicate_deployment

    checks.append(
        {
            "id": "release-route-protection-verified",
            "status": "PASS" if protection_verified else "FAIL",
            "qualifying_rulesets": [rs.get("name") for rs in qualifying_rulesets if rs.get("name")],
            "environment_protection_verified": env_prot_verified,
            "ruleset_notes": ruleset_eval_notes,
            "api_errors": api_errors,
            "file_errors": file_errors,
        }
    )
    checks.append(
        {
            "id": "duplicate-deployment-route-check",
            "status": "PASS" if dup_ok else "FAIL",
            "duplicates": scan["duplicates"],
        }
    )

    overall_ok = route_ok and authorized and protected and dup_ok and all(c["status"] == "PASS" for c in checks)
    status = "PASS" if overall_ok else "FAIL"
    receipt: dict[str, Any] = {
        "schema": SCHEMA_EVIDENCE,
        "gate_id": "release-route",
        "status": status,
        "source_sha": candidate_sha if isinstance(candidate_sha, str) else "UNKNOWN",
        "observed_at_utc": observed_at if _parse_ts(observed_at) is not None else _utc_now_str(),
        "evidence_refs": evidence_refs or [f"workflow-route-scan:{_slug(route_str)}:{scan['matching_workflow_count']}-{scan['deployment_site_count']}"],
        "checks": checks,
        "details": {
            "release_route": {
                "route": route_str or "UNSPECIFIED",
                "authorized": bool(authorized),
                "protected": bool(protected),
                "duplicate_deployment_route": bool(duplicate_deployment),
            },
            "route_scan": scan,
            "protection_reasons": reasons,
            "verification_basis": "static workflow route/deployment scan plus exported or gh api GitHub ruleset/protection evidence",
        },
    }
    if environment:
        receipt["environment"] = environment
    _write_json_atomic(out_path, receipt)
    return receipt


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.release_evidence",
        description="Deterministic CI gate producers and strict external review bundle importer.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_pytest_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--repo-root", default=".")
        p.add_argument("--source-sha", default=None)
        p.add_argument("--candidate-sha", default=None)
        p.add_argument("--baseline-sha", default=None)
        p.add_argument("--observed-at", default=None)
        p.add_argument("--environment", default=None)
        p.add_argument("--output", required=True)
        p.add_argument("--artifact-dir", default=None)
        p.add_argument("--python", dest="python_cmd", default=sys.executable)
        p.add_argument("--suite", action="append", default=None, dest="suites")
        p.add_argument("--test-path", action="append", default=None, dest="test_paths")
        p.add_argument("--timeout-seconds", type=float, default=300.0)

    inv = sub.add_parser("invariants", help="Run curated critical invariant pytest suites and emit critical-invariants receipt")
    add_pytest_args(inv)

    ct = sub.add_parser("contract-tests", help="Run curated contract pytest suites and emit contract-tests receipt")
    add_pytest_args(ct)

    imp = sub.add_parser("import-review", help="Verify external review bundle and import verified receipts atomically")
    imp.add_argument("--bundle-dir", required=True)
    imp.add_argument("--dest-dir", required=True)
    imp.add_argument("--repo-root", default=".")
    imp.add_argument("--candidate-sha", required=True)
    imp.add_argument("--observed-at", default=None)
    imp.add_argument("--bom", default="bom.json", help="BOM filename inside bundle directory (or path)")
    imp.add_argument("--bom-file", default=None, help="Explicit BOM file path overriding --bom")
    imp.add_argument("--review-name", default="independent-review.json")
    imp.add_argument("--artifact-root", default=None)
    imp.add_argument("--implementer-id", action="append", default=[], dest="implementer_ids")
    imp.add_argument("--max-age-seconds", type=int, default=86400)
    imp.add_argument("--now", default=None)
    imp.add_argument("--rejection-report", default=None)

    rt = sub.add_parser("runtime-identity", help="Verify real docker image identity and emit runtime-identity receipt")
    rt.add_argument("--repo-root", default=".")
    rt.add_argument("--candidate-sha", required=True)
    rt.add_argument("--image", required=True)
    rt.add_argument("--digest", required=True)
    rt.add_argument("--provenance", choices=("local_ci_build", "registry_digest"), default="local_ci_build")
    rt.add_argument("--build-label-sha", "--source-sha-label", dest="build_label_sha", default=None)
    rt.add_argument("--label-key", default="org.opencontainers.image.revision")
    rt.add_argument("--observed-at", default=None)
    rt.add_argument("--environment", default=None)
    rt.add_argument("--output", required=True)

    rr = sub.add_parser("release-route", help="Verify authorized protected release route and no duplicate deployment")
    rr.add_argument("--repo-root", default=".")
    rr.add_argument("--candidate-sha", required=True)
    rr.add_argument("--route", required=True)
    rr.add_argument("--protection-evidence", action="append", default=[], dest="protection_evidence")
    rr.add_argument("--api-repo", default=None)
    rr.add_argument("--observed-at", default=None)
    rr.add_argument("--environment", default=None)
    rr.add_argument("--output", required=True)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        code = exc.code
        return int(code) if isinstance(code, int) else (0 if code is None else 2)

    try:
        if args.command in {"invariants", "contract-tests"}:
            gate_id = "critical-invariants" if args.command == "invariants" else "contract-tests"
            receipt = run_pytest_gate(
                gate_id,
                repo_root=args.repo_root,
                output=args.output,
                source_sha=args.source_sha,
                candidate_sha=args.candidate_sha,
                artifact_dir=args.artifact_dir,
                suite_ids=args.suites,
                test_paths=args.test_paths,
                python_cmd=args.python_cmd,
                observed_at=args.observed_at,
                baseline_sha=args.baseline_sha,
                environment=args.environment,
            )
            sys.stdout.write(json.dumps({"gate_id": gate_id, "status": receipt["status"], "output": args.output}, sort_keys=True) + "\n")
            return 0 if receipt["status"] == "PASS" else 1

        if args.command == "import-review":
            rc, reasons = import_review_bundle(
                bundle_dir=args.bundle_dir,
                dest_dir=args.dest_dir,
                candidate_sha=args.candidate_sha,
                repo_root=args.repo_root,
                observed_at=args.observed_at,
                bom_name=args.bom,
                bom_file=args.bom_file,
                review_name=args.review_name,
                artifact_root=args.artifact_root,
                implementer_ids=args.implementer_ids,
                max_age_seconds=args.max_age_seconds,
                now=args.now,
                rejection_report=args.rejection_report,
            )
            if rc != 0:
                for reason in reasons:
                    sys.stderr.write(f"import-review rejected: {_redact(reason)}\n")
            else:
                sys.stdout.write(json.dumps({"status": "PASS", "dest_dir": args.dest_dir}, sort_keys=True) + "\n")
            return int(rc)

        if args.command == "runtime-identity":
            receipt = produce_runtime_identity(
                candidate_sha=args.candidate_sha,
                image=args.image,
                digest=args.digest,
                output=args.output,
                provenance=args.provenance,
                build_label_sha=args.build_label_sha,
                label_key=args.label_key,
                repo_root=args.repo_root,
                observed_at=args.observed_at,
                environment=args.environment,
            )
            sys.stdout.write(json.dumps({"gate_id": "runtime-identity", "status": receipt["status"], "output": args.output}, sort_keys=True) + "\n")
            return 0 if receipt["status"] == "PASS" else 1

        if args.command == "release-route":
            receipt = produce_release_route(
                route=args.route,
                candidate_sha=args.candidate_sha,
                output=args.output,
                repo_root=args.repo_root,
                protection_evidence=args.protection_evidence,
                api_repo=args.api_repo,
                observed_at=args.observed_at,
                environment=args.environment,
            )
            sys.stdout.write(json.dumps({"gate_id": "release-route", "status": receipt["status"], "output": args.output}, sort_keys=True) + "\n")
            return 0 if receipt["status"] == "PASS" else 1
    except (ValueError, OSError) as exc:
        sys.stderr.write(f"release_evidence error: {_redact(f'{type(exc).__name__}: {exc}')[:300]}\n")
        return 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
