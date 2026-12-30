"""AD-03C Wave 2 in-process coverage for governance tooling.

These tests exercise core helpers, evaluation paths, parsers and error
branches directly in-process with temporary fixtures and monkeypatching.
They are intentionally independent from the subprocess-heavy integration
suites so coverage.py records the behaviour under test.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import ci_governance as cg

ROOT = Path(__file__).resolve().parents[2]
SHA_A = "a" * 40
SHA_B = "b" * 40
SHA256 = "c" * 64
OBSERVED = "2026-12-24T00:00:00Z"


def _write_json(path: Path, data: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    return path


def _evidence(gate_id: str = "targeted-tests", **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema": cg.SCHEMA_EVIDENCE,
        "gate_id": gate_id,
        "status": "PASS",
        "source_sha": SHA_A,
        "observed_at_utc": OBSERVED,
        "environment": "ci",
        "evidence_refs": ["docs/evidence.md"],
        "checks": [{"name": "check", "status": "PASS"}],
    }
    payload.update(overrides)
    return payload


def _base_config(**overrides: object) -> dict[str, object]:
    config: dict[str, object] = {
        "schema": cg.SCHEMA_CONFIG,
        "version": 1,
        "environment": "ci",
        "max_evidence_age_seconds": 3600,
        "compatible_environments": {"ci": ["staging"]},
        "gates": {},
        "timing_projection_seconds": {},
    }
    config.update(overrides)
    return config


def _artifact(
    *,
    schema: str = cg.SCHEMA_EVIDENCE,
    status: str = "PASS",
    source_sha: str | None = SHA_A,
    baseline_sha: str | None = None,
    observed_at: str | None = OBSERVED,
    environment: str | None = "ci",
    data: dict[str, object] | None = None,
    blockers: list[dict[str, str]] | None = None,
    freshness_status: str | None = None,
) -> cg.ParsedArtifact:
    return cg.ParsedArtifact(
        schema=schema,
        label="artifact.json",
        sha256=SHA256,
        artifact_ref=f"artifact.json#sha256:{SHA256}",
        data=data if data is not None else _evidence(),
        gates=("targeted-tests",),
        status=status,
        source_sha=source_sha,
        baseline_sha=baseline_sha,
        observed_at=observed_at,
        environment=environment,
        evidence_refs=["docs/evidence.md"],
        blockers=list(blockers or []),
        freshness_status=freshness_status,
    )


class TestCiGovernancePrimitives:
    def test_json_hash_timestamp_and_status_helpers(self) -> None:
        assert cg.canonical_json({"b": 1, "a": 2}) == '{"a":2,"b":1}'
        assert cg.sha256_bytes(b"abc") == cg.sha256_text("abc")
        assert len(cg.sha256_text("abc")) == 64
        assert cg.utc_now().endswith("Z")
        dt = cg.parse_timestamp("2026-12-24T00:00:00Z", field_name="observed_at")
        assert dt == datetime(2026, 12, 24, tzinfo=timezone.utc)
        assert cg.format_timestamp(dt) == "2026-12-24T00:00:00Z"

        with pytest.raises(cg.InputError) as excinfo:
            cg.parse_timestamp("2026-12-24", field_name="observed_at")
        assert excinfo.value.code == "INVALID_TIMESTAMP"
        with pytest.raises(ValueError, match="ts must be"):
            cg.parse_timestamp("bad", field_name="ts", error_cls=ValueError)
        assert cg.parse_timestamp_safe("2026-12-24T00:00:00Z") == dt
        assert cg.parse_timestamp_safe("2026-13-40T99:00:00Z") is None
        assert cg.parse_timestamp_safe("not-a-timestamp") is None
        assert cg.parse_timestamp_safe(None) is None

        assert cg._is_sha40(SHA_A)
        assert not cg._is_sha40("short")
        assert cg._is_sha256(SHA256)
        assert not cg._is_sha256("short")
        assert cg._is_int(1)
        assert not cg._is_int(True)

        assert cg._worst_status(["PASS", "UNKNOWN", "FAIL"]) == "FAIL"
        assert cg._worst_status([]) == "PASS"
        assert cg._normalize_status("pass") == "PASS"
        assert cg._normalize_status("bogus") == "UNKNOWN"
        assert cg._normalize_status(None) == "UNKNOWN"
        assert cg._blocker("CODE", "x" * 900)["message"] == "x" * 800

    def test_safe_ref_sanitizes_host_paths_and_control_characters(self) -> None:
        assert cg._safe_ref(None) is None
        assert cg._safe_ref("   ") is None
        assert cg._safe_ref("/Users/example/secret/file.json") == "file.json"
        assert cg._safe_ref("C:\\Users\\example\\file.json") == "file.json"
        assert cg._safe_ref("\\\\server\\share\\file.json") == "file.json"
        assert cg._safe_ref("docs/a\x00b\tc.md") == "docs/a?b?c.md"
        assert cg._safe_ref("x" * 20, max_length=5) == "xxxxx"

    def test_git_helpers_monkeypatched_branches(self, tmp_path, monkeypatch) -> None:
        calls: list[tuple[str, ...]] = []

        def fake_run(repo, *args, timeout=20.0):
            calls.append(args)
            if args[:2] == ("rev-parse", "HEAD"):
                return 0, SHA_A + "\n", ""
            if args == ("rev-parse", "--is-inside-work-tree"):
                return 0, "true\n", ""
            if args[:2] == ("cat-file", "-e"):
                return 0, "", ""
            if args[:2] == ("rev-parse", "--verify"):
                return 0, SHA_B + "\n", ""
            if args[:1] == ("diff",):
                return 0, "b.py\na.py\na.py\n", ""
            if args[:1] == ("status",):
                return 0, " M tools/x.py\n", ""
            raise AssertionError(args)

        monkeypatch.setattr(cg, "_run_git", fake_run)
        assert cg.git_head(tmp_path) == SHA_A
        assert cg.git_is_repo(tmp_path) is True
        assert cg.git_commit_exists(tmp_path, SHA_A) is True
        assert cg.git_parent_commit(tmp_path, SHA_A) == SHA_B
        assert cg.git_changed_files(tmp_path, SHA_A, SHA_B) == ["a.py", "b.py"]
        assert cg.git_tracked_worktree_status(tmp_path) == (False, "modified")

        monkeypatch.setattr(cg, "_run_git", lambda *a, **k: (1, "nope", "bad"))
        assert cg.git_head(tmp_path) is None
        assert cg.git_is_repo(tmp_path) is False
        assert cg.git_commit_exists(tmp_path, SHA_A) is False
        assert cg.git_parent_commit(tmp_path, SHA_A) is None
        assert cg.git_tracked_worktree_status(tmp_path) == (None, "not_git")
        with pytest.raises(cg.InputError) as excinfo:
            cg.git_changed_files(tmp_path, SHA_A, SHA_B)
        assert excinfo.value.code == "GIT_DIFF_FAILED"

        monkeypatch.setattr(
            cg,
            "_run_git",
            lambda *a, **k: (0, "true\n", "") if a[1:3] == ("rev-parse", "--is-inside-work-tree") else (0, "", ""),
        )
        assert cg.git_tracked_worktree_status(tmp_path) == (True, "clean")
        assert cg.git_parent_commit(tmp_path, SHA_A) is None

    def test_run_git_handles_oserror_and_clean_git_env(self, tmp_path, monkeypatch) -> None:
        def boom(*args, **kwargs):
            raise OSError("no git binary")

        monkeypatch.setattr(cg.subprocess, "run", boom)
        assert cg._run_git(tmp_path, "status")[0] == 127
        env = cg._clean_git_env()
        assert env["GIT_CONFIG_NOSYSTEM"] == "1"
        assert env["GIT_TERMINAL_PROMPT"] == "0"

    def test_glob_matching_and_input_digest_cache(self, tmp_path, monkeypatch) -> None:
        assert cg.match_glob("tools/a.py", "tools/*.py")
        assert not cg.match_glob("tools/sub/a.py", "tools/*.py")
        assert cg.match_glob("tools/sub/a.py", "tools/**/*.py")
        assert cg.match_glob("a.py", "**/*.py")
        assert cg.match_glob("docs/a.md", "./docs/a.md")
        assert cg.match_glob("docs/a.md", "docs/?.md")
        assert cg.match_glob("docs/ab.md", "docs/**")

        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "a.md").write_text("hello", encoding="utf-8")
        (tmp_path / ".git").mkdir()
        (tmp_path / ".git" / "HEAD").write_text("ignored", encoding="utf-8")
        (tmp_path / "__pycache__").mkdir()
        (tmp_path / "__pycache__" / "x.pyc").write_bytes(b"ignored")
        (tmp_path / ".alpha-wiki" / "runtime").mkdir(parents=True)
        (tmp_path / ".alpha-wiki" / "runtime" / "x.txt").write_text("ignored", encoding="utf-8")
        outside = tmp_path.parent / "ad03c-outside.txt"
        outside.write_text("outside", encoding="utf-8")
        (tmp_path / "link.txt").symlink_to(outside)

        cache = cg.InputDigestCache(tmp_path)
        files = cache.files()
        assert files == ["docs/a.md"]
        assert cache.files() == files
        first = cache.digest("docs/a.md")
        assert cache.digest("docs/a.md") == first

        digest_one = cg.compute_input_digest(tmp_path, "targeted-tests", ["**/*.md", " ", ""], cache)
        digest_two = cg.compute_input_digest(tmp_path, "targeted-tests", [" ", "**/*.md"], cache)
        assert digest_one == digest_two
        assert cg.compute_input_digest(tmp_path, "coverage", ["**/*.md"], cache) != digest_one


class TestCiGovernanceConfigAndArtifacts:
    def test_validate_config_errors_and_valid_normalization(self, tmp_path) -> None:
        valid = cg._validate_config(
            _base_config(
                gates={
                    "coverage": {
                        "required": False,
                        "inputs": ["tests/**"],
                        "commands": [["pytest", "-q"]],
                        "max_age_seconds": 60,
                        "timeout_seconds": 30,
                    }
                },
                timing_projection_seconds={"fast-mr": 12},
            )
        )
        assert valid["environment"] == "ci"
        assert valid["gates"]["coverage"]["commands"] == (("pytest", "-q"),)
        assert valid["gates"]["coverage"]["inputs"] == ("tests/**",)
        assert len(valid["digest"]) == 64

        bad_payloads = [
            (["not-object"], "config must be a JSON object"),
            (_base_config(extra=1), "unknown config field"),
            (_base_config(schema="wrong"), "config schema must be"),
            (_base_config(version=2), "config version must be 1"),
            (_base_config(environment="  "), "environment must be a non-empty string"),
            (_base_config(max_evidence_age_seconds=0), "max_evidence_age_seconds must be a positive integer"),
            (_base_config(compatible_environments=[]), "compatible_environments must be an object"),
            (_base_config(compatible_environments={" ": ["ci"]}), "compatible_environments keys"),
            (_base_config(compatible_environments={"ci": []}), "compatible_environments.ci"),
            (_base_config(compatible_environments={"ci": [1]}), "compatible_environments.ci"),
            (_base_config(gates=[]), "gates must be an object"),
            (_base_config(gates={"nope": {}}), "unknown gate in config"),
            (_base_config(gates={"coverage": []}), "gates.coverage must be an object"),
            (_base_config(gates={"coverage": {"extra": 1}}), "unknown field(s) in gates.coverage"),
            (_base_config(gates={"coverage": {"required": "yes"}}), "gates.coverage.required must be boolean"),
            (_base_config(gates={"coverage": {"inputs": []}}), "gates.coverage.inputs"),
            (_base_config(gates={"coverage": {"commands": []}}), "gates.coverage.commands must be a non-empty list"),
            (_base_config(gates={"coverage": {"commands": [[]]}}), "gates.coverage.commands[0] must be a non-empty argv list"),
            (_base_config(gates={"coverage": {"commands": [[""]]}}), "gates.coverage.commands[0] tokens"),
            (_base_config(gates={"coverage": {"max_age_seconds": 0}}), "gates.coverage.max_age_seconds"),
            (_base_config(gates={"coverage": {"timeout_seconds": "x"}}), "gates.coverage.timeout_seconds"),
            (_base_config(timing_projection_seconds=[]), "timing_projection_seconds must be an object"),
            (_base_config(timing_projection_seconds={"other": 1}), "unknown profile"),
            (_base_config(timing_projection_seconds={"fast-mr": -1}), "timing_projection_seconds.fast-mr"),
        ]
        for payload, expected in bad_payloads:
            with pytest.raises(cg.InputError) as excinfo:
                cg._validate_config(payload)
            assert excinfo.value.code == "INVALID_CONFIG"
            assert expected in excinfo.value.message

    def test_load_config_missing_invalid_and_valid(self, tmp_path) -> None:
        assert cg.load_config(None) is None
        with pytest.raises(cg.InputError) as excinfo:
            cg.load_config(tmp_path / "missing.json")
        assert excinfo.value.code == "CONFIG_NOT_FOUND"
        bad = tmp_path / "bad.json"
        bad.write_text("{broken", encoding="utf-8")
        with pytest.raises(cg.InputError) as excinfo:
            cg.load_config(bad)
        assert excinfo.value.code == "INVALID_CONFIG"
        good = _write_json(tmp_path / "config.json", _base_config())
        loaded = cg.load_config(good)
        assert loaded is not None and loaded["schema"] == cg.SCHEMA_CONFIG

    def test_extract_evidence_refs_all_shapes(self) -> None:
        refs = cg._extract_evidence_refs(
            {
                "evidence_refs": ["b.md", "/abs/a.md", "", 7],
                "evidence_ref": "single.md",
                "evidence": [
                    "str.md",
                    {"reference": "/tmp/ref.md"},
                    {"ref": "ref2.md"},
                    {"path": "path3.md"},
                    {"none": "x"},
                    9,
                ],
                "artifact_refs": ["artifact.md", None],
                "diff": {
                    "files": [
                        "not-a-dict",
                        {"evidence_refs": ["diff1.md", ""]},
                    ]
                },
            }
        )
        assert refs == sorted(
            {
                "b.md",
                "a.md",
                "single.md",
                "str.md",
                "ref.md",
                "ref2.md",
                "path3.md",
                "artifact.md",
                "diff1.md",
            }
        )
        assert cg._extract_evidence_refs({}) == []

    def test_classify_architecture_and_module_receipts(self) -> None:
        assert cg.classify_artifact(["not", "dict"], label="x", digest="d") is None
        assert cg.classify_artifact({"schema": "unknown"}, label="x", digest="d") is None
        assert (
            cg.classify_artifact(
                {"schema_version": cg.ARCH_SCHEMA, "record_type": "other"}, label="x", digest="d"
            )
            is None
        )

        arch = cg.classify_artifact(
            {
                "schema_version": cg.ARCH_SCHEMA,
                "record_type": "receipt",
                "status": "PASS",
                "source_sha": SHA_A,
                "observed_at": OBSERVED,
                "violations": [{"code": "X"}],
                "evidence_refs": ["arch.md"],
            },
            label="arch.json",
            digest="digest1",
        )
        assert arch is not None
        assert arch.status == "FAIL"
        assert arch.gates == ("architecture-dependency",)
        assert {b["code"] for b in arch.blockers} == {"ARCHITECTURE_VIOLATIONS_PRESENT"}
        assert arch.artifact_ref == "arch.json#sha256:digest1"

        malformed_arch = cg.classify_artifact(
            {"schema_version": cg.ARCH_SCHEMA, "record_type": "receipt"}, label="a", digest="d"
        )
        assert malformed_arch is not None and malformed_arch.status == "FAIL"
        assert {b["code"] for b in malformed_arch.blockers} == {"MALFORMED_RECEIPT"}

        clean_module = cg.classify_artifact(
            {
                "schema": cg.MODULE_SCHEMA,
                "status": "PASS",
                "repository": {"commit_sha": SHA_A, "dirty": False},
                "baseline_comparison": {"ratchet_ok": True},
                "checks": [{"status": "PASS"}],
                "observed_at": OBSERVED,
            },
            label="module.json",
            digest="d",
        )
        assert clean_module is not None and clean_module.status == "PASS"
        assert clean_module.source_sha == SHA_A
        assert clean_module.gates == ("module-boundary",)

        bad_module = cg.classify_artifact(
            {
                "schema": cg.MODULE_SCHEMA,
                "status": "PASS",
                "repository": {"commit_sha": SHA_A, "dirty": True},
                "checks": [{"status": "FAIL"}],
            },
            label="module.json",
            digest="d",
        )
        assert bad_module is not None and bad_module.status == "FAIL"
        assert {b["code"] for b in bad_module.blockers} == {
            "EVIDENCE_WORKTREE_DIRTY",
            "MODULE_CHECKS_FAILED",
        }
        ratchet_module = cg.classify_artifact(
            {
                "schema": cg.MODULE_SCHEMA,
                "status": "PASS",
                "repository": {"commit_sha": SHA_A, "dirty": False},
                "baseline_comparison": {"ratchet_ok": False},
            },
            label="module.json",
            digest="d",
        )
        assert ratchet_module is not None and ratchet_module.status == "FAIL"
        assert {b["code"] for b in ratchet_module.blockers} == {"MODULE_RATCHET_FAILED"}
        no_repo_module = cg.classify_artifact(
            {"schema": cg.MODULE_SCHEMA, "status": "PASS", "repository": []},
            label="module.json",
            digest="d",
        )
        assert no_repo_module is not None and no_repo_module.status == "FAIL"

    @pytest.mark.parametrize(
        ("operation", "expected_gates"),
        [
            ("validate", ("canon-contracts", "contract-schema")),
            ("diff", ("contract-compatibility", "schema-compatibility")),
            ("verify", ("canon-contracts",)),
            (None, ("canon-contracts", "contract-schema", "contract-compatibility", "schema-compatibility")),
        ],
    )
    def test_classify_canon_receipt_operations(self, operation, expected_gates) -> None:
        artifact = cg.classify_artifact(
            {
                "schema": cg.CANON_RECEIPT_SCHEMA,
                "operation": operation,
                "status": "PASS",
                "source_sha": SHA_A,
                "observed_at": OBSERVED,
            },
            label="canon.json",
            digest="d",
        )
        assert artifact is not None
        assert artifact.gates == expected_gates
        assert artifact.status == "PASS"

    def test_classify_canon_breaking_errors_and_malformed(self) -> None:
        breaking = cg.classify_artifact(
            {
                "schema": cg.CANON_RECEIPT_SCHEMA,
                "operation": "diff",
                "status": "PASS",
                "source_sha": SHA_A,
                "observed_at": OBSERVED,
                "diff": {"breaking": True},
                "violations": [{"severity": "ERROR"}],
            },
            label="canon.json",
            digest="d",
        )
        assert breaking is not None and breaking.status == "FAIL"
        assert {b["code"] for b in breaking.blockers} == {"CONTRACT_BREAKING_CHANGE"}
        violations = cg.classify_artifact(
            {
                "schema": cg.CANON_RECEIPT_SCHEMA,
                "operation": "validate",
                "status": "PASS",
                "source_sha": SHA_A,
                "observed_at": OBSERVED,
                "violations": [{"severity": "ERROR"}],
            },
            label="canon.json",
            digest="d",
        )
        assert violations is not None and violations.status == "FAIL"
        assert {b["code"] for b in violations.blockers} == {"CONTRACT_VIOLATIONS_PRESENT"}
        malformed = cg.classify_artifact(
            {"schema": cg.CANON_RECEIPT_SCHEMA, "status": "PASS"},
            label="canon.json",
            digest="d",
        )
        assert malformed is not None and malformed.status == "FAIL"
        assert any(b["code"] == "MALFORMED_RECEIPT" for b in malformed.blockers)

    def test_classify_database_and_data_boundaries_receipts(self) -> None:
        assert (
            cg.classify_artifact(
                {"schema": cg.DB_SCHEMA, "kind": "not-receipt"}, label="db.json", digest="d"
            )
            is None
        )
        db_bad = cg.classify_artifact(
            {
                "schema": cg.DB_SCHEMA,
                "kind": "receipt",
                "status": "PASS",
                "source_sha": SHA_A,
                "violations": [{"code": "V"}],
                "migration_validation": {"status": "FAIL"},
                "observed_at_utc": OBSERVED,
            },
            label="db.json",
            digest="d",
        )
        assert db_bad is not None and db_bad.status == "FAIL"
        assert {b["code"] for b in db_bad.blockers} == {
            "DATABASE_VIOLATIONS_PRESENT",
            "DATABASE_MIGRATION_NOT_PASS",
        }
        db_no_sha = cg.classify_artifact(
            {
                "schema": cg.DB_SCHEMA,
                "kind": "receipt",
                "status": "PASS",
                "source_sha": "short",
                "observed_at_utc": OBSERVED,
            },
            label="db.json",
            digest="d",
        )
        assert db_no_sha is not None and db_no_sha.status == "FAIL"
        assert {b["code"] for b in db_no_sha.blockers} == {"EVIDENCE_SOURCE_SHA_UNRESOLVED"}
        assert db_bad.observed_at == OBSERVED
        db_good = cg.classify_artifact(
            {
                "schema": cg.DB_SCHEMA,
                "kind": "receipt",
                "status": "PASS",
                "source_sha": SHA_A,
                "migration_validation": {"status": "PASS"},
                "observed_at": OBSERVED,
            },
            label="db.json",
            digest="d",
        )
        assert db_good is not None and db_good.status == "PASS"
        assert db_good.gates == ("database-migration",)

        boundaries_bad = cg.classify_artifact(
            {
                "schema": cg.DATA_BOUNDARIES_SCHEMA,
                "status": "PASS",
                "source_sha": None,
                "worktree_dirty": True,
                "violations": [{"code": "V"}],
                "observed_at_utc": OBSERVED,
            },
            label="boundaries.json",
            digest="d",
        )
        assert boundaries_bad is not None and boundaries_bad.status == "FAIL"
        assert {b["code"] for b in boundaries_bad.blockers} == {
            "EVIDENCE_SOURCE_SHA_UNRESOLVED",
            "EVIDENCE_WORKTREE_DIRTY",
        }
        boundaries_violation = cg.classify_artifact(
            {
                "schema": cg.DATA_BOUNDARIES_SCHEMA,
                "status": "PASS",
                "source_sha": SHA_A,
                "violations": [{"code": "V"}],
                "observed_at_utc": OBSERVED,
            },
            label="boundaries.json",
            digest="d",
        )
        assert boundaries_violation is not None and boundaries_violation.status == "FAIL"
        assert {b["code"] for b in boundaries_violation.blockers} == {
            "DATABASE_VIOLATIONS_PRESENT"
        }

    def test_classify_coverage_receipt_branches(self) -> None:
        good = cg.classify_artifact(
            {
                "schema": cg.COVERAGE_SCHEMA,
                "status": "PASS",
                "gate_status": "PASS",
                "source_sha": SHA_A,
                "verification": {"status": "VERIFIED"},
                "freshness": {"status": "FRESH"},
                "receipt_id": "cr-1",
                "observed_at_utc": OBSERVED,
            },
            label="coverage.json",
            digest="d",
        )
        assert good is not None and good.status == "PASS"
        assert good.gates == ("full-coverage", "coverage")
        assert "coverage-receipt:cr-1" in good.evidence_refs
        assert good.freshness_status == "FRESH"

        bad = cg.classify_artifact(
            {
                "schema": cg.COVERAGE_SCHEMA,
                "status": "PASS",
                "gate_status": "FAIL",
                "regression_flag": True,
                "source_sha": SHA_A,
                "verification": {"status": "UNVERIFIED"},
                "freshness": {"status": "STALE"},
                "observed_at_utc": OBSERVED,
            },
            label="coverage.json",
            digest="d",
        )
        assert bad is not None and bad.status == "FAIL"
        assert {b["code"] for b in bad.blockers} == {
            "COVERAGE_GATE_NOT_PASS",
            "COVERAGE_REGRESSION",
        }
        assert bad.freshness_status == "STALE"
        unverified = cg.classify_artifact(
            {
                "schema": cg.COVERAGE_SCHEMA,
                "status": "PASS",
                "source_sha": SHA_A,
                "verification": {"status": "UNVERIFIED"},
                "observed_at_utc": OBSERVED,
            },
            label="coverage.json",
            digest="d",
        )
        assert unverified is not None and unverified.status == "FAIL"
        assert {b["code"] for b in unverified.blockers} == {"COVERAGE_UNVERIFIED"}

    def test_classify_release_bom_and_telemetry_receipts(self) -> None:
        draft = cg.classify_artifact(
            {
                "schema": cg.BOM_VALIDATION_SCHEMA,
                "status": "PASS",
                "mode": "draft",
                "source_sha": SHA_A,
                "observed_at": OBSERVED,
            },
            label="bom.json",
            digest="d",
        )
        assert draft is not None and draft.status == "FAIL"
        assert draft.blockers[0]["code"] == "DRAFT_BOM_NOT_RELEASE_CANDIDATE"

        invalid_bom = cg.classify_artifact(
            {
                "schema": cg.BOM_VALIDATION_SCHEMA,
                "status": "PASS",
                "mode": "release_candidate",
                "valid": False,
                "verdict": "RELEASE_CANDIDATE_INVALID",
                "acceptance_status": "NOT_RUN",
                "findings": [{"severity": "ERROR"}],
                "release_id": "rel-1",
                "source_sha": SHA_A,
                "observed_at": OBSERVED,
            },
            label="bom.json",
            digest="d",
        )
        assert invalid_bom is not None and invalid_bom.status == "FAIL"
        assert {b["code"] for b in invalid_bom.blockers} == {
            "RELEASE_BOM_INVALID",
            "RELEASE_BOM_ACCEPTANCE_NOT_PASS",
            "RELEASE_BOM_FINDINGS",
        }
        assert "release-bom:rel-1" in invalid_bom.evidence_refs

        telemetry_bad = cg.classify_artifact(
            {
                "schema": cg.GOV_TELEMETRY_SCHEMA,
                "sources": [],
                "data_integrity": {"checks": {"stale_records": 2, "invalid_artifacts": 0}},
                "filters": {"candidate_sha": SHA_A, "as_of": OBSERVED},
                "summary": {"evidence_refs": ["summary.md"]},
            },
            label="telemetry.json",
            digest="d",
        )
        assert telemetry_bad is not None and telemetry_bad.status == "FAIL"
        assert {b["code"] for b in telemetry_bad.blockers} == {
            "TELEMETRY_NO_SOURCES",
            "TELEMETRY_INTEGRITY_FAILED",
        }
        assert telemetry_bad.source_sha == SHA_A
        assert telemetry_bad.observed_at == OBSERVED
        assert "summary.md" in telemetry_bad.evidence_refs

        telemetry_good = cg.classify_artifact(
            {"schema": cg.GOV_TELEMETRY_SCHEMA, "sources": [{"id": "s"}], "data_integrity": {}},
            label="telemetry.json",
            digest="d",
        )
        assert telemetry_good is not None and telemetry_good.status == "PASS"

    def test_classify_generic_evidence_validation_and_gate_specific_rules(self) -> None:
        with pytest.raises(cg.InputError) as excinfo:
            cg.classify_artifact({"schema": cg.SCHEMA_EVIDENCE}, label="e.json", digest="d")
        assert excinfo.value.code == "EVIDENCE_GATE_ID_UNKNOWN"

        malformed = cg.classify_artifact(
            {"schema": cg.SCHEMA_EVIDENCE, "gate_id": "targeted-tests", "status": "PASS"},
            label="e.json",
            digest="d",
        )
        assert malformed is not None and malformed.status == "FAIL"
        assert {b["code"] for b in malformed.blockers} >= {
            "MALFORMED_RECEIPT",
            "EVIDENCE_REFS_MISSING",
            "GATE_CHECKS_REQUIRED",
        }

        failed_checks = cg.classify_artifact(
            _evidence("critical-invariants", checks=[{"status": "PASS"}, {"status": "FAIL"}]),
            label="e.json",
            digest="d",
        )
        assert failed_checks is not None and failed_checks.status == "FAIL"
        assert {b["code"] for b in failed_checks.blockers} == {
            "EVIDENCE_CHECKS_FAILED",
            "GATE_CHECKS_REQUIRED",
        }

        independent_bad = cg.classify_artifact(
            _evidence("independent-evidence", checks=[{"status": "PASS"}]),
            label="e.json",
            digest="d",
        )
        assert independent_bad is not None and independent_bad.status == "FAIL"
        assert independent_bad.blockers[0]["code"] == "INDEPENDENT_EVIDENCE_REQUIRED"
        independent_good = cg.classify_artifact(
            _evidence("independent-evidence", independent=True, reviewer="QA Lead"),
            label="e.json",
            digest="d",
        )
        assert independent_good is not None and independent_good.status == "PASS"

        runtime_bad = cg.classify_artifact(
            _evidence("runtime-identity", details={"runtime_identity": {"image": "img", "digest": "bad"}}),
            label="e.json",
            digest="d",
        )
        assert runtime_bad is not None and runtime_bad.status == "FAIL"
        assert runtime_bad.blockers[0]["code"] == "RUNTIME_IDENTITY_INCOMPLETE"
        runtime_good = cg.classify_artifact(
            _evidence(
                "runtime-identity",
                details={"runtime_identity": {"image": "img", "digest": "sha256:" + SHA256}},
            ),
            label="e.json",
            digest="d",
        )
        assert runtime_good is not None and runtime_good.status == "PASS"

        route_bad = cg.classify_artifact(
            _evidence(
                "release-route",
                details={
                    "release_route": {
                        "route": "manual",
                        "authorized": True,
                        "protected": True,
                        "duplicate_deployment_route": True,
                    }
                },
            ),
            label="e.json",
            digest="d",
        )
        assert route_bad is not None and route_bad.status == "FAIL"
        assert route_bad.blockers[0]["code"] == "RELEASE_ROUTE_UNAUTHORIZED"
        route_good = cg.classify_artifact(
            _evidence(
                "release-route",
                details={
                    "release_route": {
                        "route": "manual",
                        "authorized": True,
                        "protected": True,
                        "duplicate_deployment_route": False,
                    }
                },
            ),
            label="e.json",
            digest="d",
        )
        assert route_good is not None and route_good.status == "PASS"

    def test_load_evidence_artifacts_files_dirs_duplicates_invalid_and_fallback(self, tmp_path) -> None:
        _write_json(
            tmp_path / "a.json",
            _evidence("targeted-tests"),
        )
        _write_json(
            tmp_path / "sub" / "b.json",
            {
                "schema": cg.CANON_RECEIPT_SCHEMA,
                "operation": "validate",
                "status": "PASS",
                "source_sha": SHA_A,
                "observed_at": OBSERVED,
            },
        )
        _write_json(tmp_path / "ignored.json", {"hello": "world"})
        _write_json(tmp_path / "nested.json", _evidence("targeted-tests"))
        shutil_duplicate = tmp_path / "sub" / "a.json"
        shutil_duplicate.write_bytes((tmp_path / "a.json").read_bytes())

        recognized, meta, ignored = cg._load_evidence_artifacts([tmp_path])
        assert sorted(a.label for a in recognized) == ["a.json", "b.json", "nested.json"]
        assert all(a.evidence_refs for a in recognized)
        assert len(ignored) == 1 and ignored[0]["reason"] == "unrecognized_or_non_receipt_artifact"
        assert len(meta) == len(recognized)
        assert any(item["matched_gates"] == ["targeted-tests"] for item in meta)

        with pytest.raises(cg.InputError) as excinfo:
            cg._load_evidence_artifacts([tmp_path / "missing.json"])
        assert excinfo.value.code == "EVIDENCE_PATH_MISSING"
        bad_json = tmp_path / "bad.json"
        bad_json.write_text("{nope", encoding="utf-8")
        with pytest.raises(cg.InputError) as excinfo:
            cg._load_evidence_artifacts([bad_json])
        assert excinfo.value.code == "INVALID_EVIDENCE_JSON"

    def test_load_prior_ledgers_errors_and_success(self, tmp_path) -> None:
        ledger = {
            "schema": cg.SCHEMA_LEDGER,
            "gates": [{"id": "coverage", "status": "PASS"}],
        }
        good = _write_json(tmp_path / "prior.json", ledger)
        loaded = cg._load_prior_ledgers([good])
        assert loaded[0]["label"] == "prior.json"
        assert loaded[0]["data"] == ledger

        with pytest.raises(cg.InputError) as excinfo:
            cg._load_prior_ledgers([tmp_path / "missing.json"])
        assert excinfo.value.code == "PRIOR_LEDGER_NOT_FOUND"
        bad = tmp_path / "bad.json"
        bad.write_text("{broken", encoding="utf-8")
        with pytest.raises(cg.InputError) as excinfo:
            cg._load_prior_ledgers([bad])
        assert excinfo.value.code == "INVALID_PRIOR_LEDGER"
        wrong_schema = _write_json(tmp_path / "wrong.json", {"schema": "other", "gates": []})
        with pytest.raises(cg.InputError) as excinfo:
            cg._load_prior_ledgers([wrong_schema])
        assert excinfo.value.code == "INVALID_PRIOR_LEDGER"
        no_gates = _write_json(tmp_path / "nogates.json", {"schema": cg.SCHEMA_LEDGER, "gates": {}})
        with pytest.raises(cg.InputError) as excinfo:
            cg._load_prior_ledgers([no_gates])
        assert excinfo.value.code == "INVALID_PRIOR_LEDGER"


class TestCiGovernanceSelectionAndEvaluation:
    def test_gate_config_helpers_and_environment_compatibility(self) -> None:
        config = _base_config(
            gates={
                "coverage": {
                    "required": True,
                    "inputs": ["only/**"],
                    "commands": [["echo", "ok"]],
                    "max_age_seconds": 120,
                    "timeout_seconds": 45,
                }
            }
        )
        validated = cg._validate_config(config)
        assert cg._gate_input_globs("coverage", validated) == ("only/**",)
        assert cg._gate_input_globs("coverage", None) == cg.GATE_SPECS["coverage"].input_globs
        assert cg._gate_input_globs("targeted-tests", validated) == cg.GATE_SPECS["targeted-tests"].input_globs
        assert cg._gate_commands("coverage", validated) == (("echo", "ok"),)
        assert cg._gate_commands("coverage", None) == ()
        assert cg._gate_commands("targeted-tests", validated) == ()
        assert cg._gate_max_age("coverage", 99, validated) == 120
        assert cg._gate_max_age("coverage", 99, None) == 99
        assert cg._gate_timeout("coverage", validated) == 45
        assert cg._gate_timeout("coverage", None) == cg.DEFAULT_COMMAND_TIMEOUT_SECONDS
        assert cg._environment_compatible("ci", "ci", None)
        assert cg._environment_compatible("staging", "ci", validated)
        assert not cg._environment_compatible("prod", "ci", validated)
        assert not cg._environment_compatible("staging", "ci", None)
        assert cg._expected_evidence_list("targeted-tests") == [f"{cg.SCHEMA_EVIDENCE}:targeted-tests"]
        assert cg._expected_evidence_list("coverage") == [cg.COVERAGE_SCHEMA]

        assert cg._apply_config_requirement("coverage", False, None) is False
        assert cg._apply_config_requirement("coverage", False, validated) is True
        assert cg._apply_config_requirement("coverage", True, validated) is True
        with pytest.raises(cg.InputError) as excinfo:
            cg._apply_config_requirement(
                "coverage", True, {"gates": {"coverage": {"required": False}}}
            )
        assert excinfo.value.code == "REQUIRED_GATE_DEMOTION_FORBIDDEN"

    def test_resolve_common_errors_and_variants(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(cg, "git_is_repo", lambda root: True)
        monkeypatch.setattr(cg, "git_head", lambda root: SHA_A)
        monkeypatch.setattr(cg, "git_parent_commit", lambda root, sha: SHA_B)
        monkeypatch.setattr(cg, "git_tracked_worktree_status", lambda root: (True, "clean"))

        base = dict(
            repo_root=tmp_path,
            profile="fast-mr",
            baseline_sha=None,
            candidate_sha=None,
            environment=None,
            config_path=None,
            observed_at=OBSERVED,
            max_evidence_age_seconds=None,
        )
        ctx = cg._resolve_common(**base)
        assert ctx["candidate"] == SHA_A and ctx["candidate_origin"] == "git_head"
        assert ctx["baseline"] == SHA_B and ctx["baseline_origin"] == "git_parent"
        assert ctx["environment"] == "local"
        assert ctx["config_digest"] is None

        config_path = _write_json(tmp_path / "config.json", _base_config())
        ctx2 = cg._resolve_common(**{**base, "config_path": config_path, "max_evidence_age_seconds": 42})
        assert ctx2["environment"] == "ci"
        assert ctx2["max_age"] == 42
        ctx3 = cg._resolve_common(
            **{
                **base,
                "config_path": config_path,
                "observed_at": None,
                "candidate_sha": SHA_A,
                "baseline_sha": SHA_B,
                "environment": "staging",
            }
        )
        assert ctx3["max_age"] == 3600
        assert ctx3["candidate_origin"] == "explicit_argument"
        assert ctx3["baseline_origin"] == "explicit_argument"
        assert ctx3["environment"] == "staging"

        errors = [
            ({"profile": "bogus"}, "INVALID_PROFILE"),
            ({"repo_root": tmp_path / "missing"}, "REPO_ROOT_MISSING"),
            ({"environment": "   "}, "INVALID_ENVIRONMENT"),
            ({"max_evidence_age_seconds": 0}, "INVALID_MAX_AGE"),
            ({"observed_at": "bad"}, "INVALID_TIMESTAMP"),
            ({"candidate_sha": "short"}, "INVALID_CANDIDATE_SHA"),
            ({"candidate_sha": SHA_B}, "CANDIDATE_SHA_MISMATCH_HEAD"),
            ({"baseline_sha": "short"}, "INVALID_BASELINE_SHA"),
        ]
        for overrides, code in errors:
            with pytest.raises(cg.InputError) as excinfo:
                cg._resolve_common(**{**base, **overrides})
            assert excinfo.value.code == code

        monkeypatch.setattr(cg, "git_is_repo", lambda root: False)
        with pytest.raises(cg.InputError) as excinfo:
            cg._resolve_common(**base)
        assert excinfo.value.code == "CANDIDATE_SHA_REQUIRED"
        ctx_no_git = cg._resolve_common(
            **{
                **base,
                "profile": "full-qa",
                "candidate_sha": SHA_A,
                "baseline_sha": None,
                "observed_at": OBSERVED,
            }
        )
        assert ctx_no_git["baseline"] is None and ctx_no_git["baseline_origin"] == "absent"

        monkeypatch.setattr(cg, "git_is_repo", lambda root: True)
        monkeypatch.setattr(cg, "git_head", lambda root: SHA_A)
        monkeypatch.setattr(cg, "git_parent_commit", lambda root, sha: None)
        ctx_single = cg._resolve_common(**{**base, "profile": "full-qa"})
        assert ctx_single["baseline"] is None

    def test_fast_mr_and_profile_selection(self, tmp_path, monkeypatch) -> None:
        with pytest.raises(cg.InputError) as excinfo:
            cg._fast_mr_selection(tmp_path, SHA_A, None, None)
        assert excinfo.value.code == "BASELINE_REQUIRED_FOR_CHANGE_IMPACT"

        monkeypatch.setattr(
            cg,
            "git_changed_files",
            lambda root, baseline, candidate: [
                "tools/x.py",
                "tests/test_x.py",
                "docs/readme.md",
            ],
        )
        selected, excluded = cg._fast_mr_selection(tmp_path, SHA_A, SHA_B, None)
        selected_ids = {gate_id for gate_id, _, _ in selected}
        assert {"architecture-dependency", "module-boundary", "targeted-tests", "coverage"} <= selected_ids
        assert any(item["id"] == "contract-schema" for item in excluded)
        matches = dict((gate_id, matched) for gate_id, _, matched in selected)
        assert "tools/x.py" in matches["targeted-tests"]

        config = cg._validate_config(_base_config(gates={"coverage": {"required": True}}))
        selected_cfg, _ = cg._fast_mr_selection(tmp_path, SHA_A, SHA_B, config)
        assert dict((gate_id, req) for gate_id, req, _ in selected_cfg)["coverage"] is True

        full_selected, full_excluded = cg._profile_selection("full-qa", None)
        assert [g for g, _, _ in full_selected] == sorted(
            list(cg.FULL_QA_REQUIRED) + ["governance-telemetry"], key=cg.GATE_ORDER.index
        )
        assert {item["id"] for item in full_excluded} == {
            "contract-schema",
            "contract-compatibility",
            "targeted-tests",
            "coverage",
        }
        release_selected, _ = cg._profile_selection("release", None)
        assert {g for g, _, _ in release_selected} == set(cg.RELEASE_REQUIRED) | {"governance-telemetry"}
        optional_cfg = cg._validate_config(
            _base_config(gates={"governance-telemetry": {"required": True}})
        )
        promoted, _ = cg._profile_selection("release", optional_cfg)
        assert dict((g, req) for g, req, _ in promoted)["governance-telemetry"] is True
        with pytest.raises(cg.InputError):
            cg._profile_selection(
                "release",
                cg._validate_config(_base_config(gates={"full-coverage": {"required": False}})),
            )

    def test_timing_projection_and_repository_state(self) -> None:
        selected = [("coverage", True, ["x"]), ("targeted-tests", False, ["y"])]
        projection = cg._timing_projection("fast-mr", selected, None)
        assert projection["required_projection_seconds"] == cg.GATE_SPECS["coverage"].projection_seconds
        assert projection["total_projection_seconds"] == sum(
            cg.GATE_SPECS[gate].projection_seconds for gate in ("coverage", "targeted-tests")
        )
        config = cg._validate_config(_base_config(timing_projection_seconds={"fast-mr": 7}))
        overridden = cg._timing_projection("fast-mr", selected, config)
        assert overridden["total_projection_seconds"] == 7
        state = cg._repository_state(
            {
                "git_available": True,
                "candidate": SHA_A,
                "candidate_origin": "git_head",
                "baseline": SHA_B,
                "baseline_origin": "git_parent",
                "tracked_clean": True,
                "worktree_status": "clean",
            },
            ["a.py"],
            "git_diff",
        )
        assert state["changed_files"] == ["a.py"] and state["tracked_worktree_clean"] is True

    def test_plan_gates_fast_mr_full_qa_and_release(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(cg, "git_is_repo", lambda root: True)
        monkeypatch.setattr(cg, "git_head", lambda root: SHA_A)
        monkeypatch.setattr(cg, "git_parent_commit", lambda root, sha: SHA_B)
        monkeypatch.setattr(cg, "git_tracked_worktree_status", lambda root: (True, "clean"))
        monkeypatch.setattr(cg, "git_changed_files", lambda root, baseline, candidate: ["tools/x.py"])
        monkeypatch.setattr(cg, "git_commit_exists", lambda root, sha: True)

        fast = cg.plan_gates(
            repo_root=tmp_path,
            profile="fast-mr",
            observed_at=OBSERVED,
            environment="ci",
        )
        assert fast["schema"] == cg.SCHEMA_PLAN
        assert fast["status"] == "NOT_RUN" and fast["exit_code"] == 0
        gate_ids = [gate["id"] for gate in fast["gates"]]
        assert gate_ids == sorted(gate_ids, key=cg.GATE_ORDER.index)
        assert "coverage" in gate_ids
        coverage = next(gate for gate in fast["gates"] if gate["id"] == "coverage")
        assert coverage["status"] == "NOT_RUN" and coverage["evidence_status"] == "UNKNOWN"
        assert coverage["timing_projection_seconds"] == cg.GATE_SPECS["coverage"].projection_seconds
        assert fast["repository"]["changed_files_origin"] == "git_diff"

        config_path = _write_json(
            tmp_path / "config.json",
            _base_config(
                gates={"full-coverage": {"commands": [["pytest", "-q"], ["echo", "done"]]}},
                timing_projection_seconds={"full-qa": 99},
            ),
        )
        full = cg.plan_gates(
            repo_root=tmp_path,
            profile="full-qa",
            config_path=config_path,
            observed_at=OBSERVED,
        )
        assert full["repository"]["changed_files_origin"] == "git_diff"
        assert full["timing_projection"]["total_projection_seconds"] == 99
        assert full["summary"]["selected_required"] == len(cg.FULL_QA_REQUIRED)
        assert full["summary"]["selected_optional"] == 1
        targeted = next(gate for gate in full["gates"] if gate["id"] == "full-coverage")
        assert targeted["commands_configured"] == 2
        assert "configured_command:full-coverage" in targeted["missing_evidence"]

        def broken_diff(root, baseline, candidate):
            raise cg.InputError("GIT_DIFF_FAILED", "boom")

        monkeypatch.setattr(cg, "git_changed_files", broken_diff)
        monkeypatch.setattr(cg, "git_commit_exists", lambda root, sha: True)
        release = cg.plan_gates(
            repo_root=tmp_path,
            profile="release",
            observed_at=OBSERVED,
        )
        assert release["repository"]["changed_files"] == []
        assert release["repository"]["changed_files_origin"] == "not_required"

    def test_bind_artifact_pass_and_all_failure_modes(self) -> None:
        observed_dt = datetime(2026, 12, 24, 1, 0, tzinfo=timezone.utc)
        kwargs = dict(
            gate_id="targeted-tests",
            candidate=SHA_A,
            baseline=SHA_B,
            observed_dt=observed_dt,
            environment="ci",
            max_age=3600,
            config=None,
            gate_input_digest=SHA256,
        )
        status, blockers, freshness = cg._bind_artifact(_artifact(), **kwargs)
        assert status == "PASS" and blockers == [] and freshness["status"] == "FRESH"
        assert freshness["age_seconds"] == 3600

        no_sha = _artifact(source_sha=None)
        status, blockers, _ = cg._bind_artifact(no_sha, **kwargs)
        assert status == "FAIL"
        assert blockers[0]["code"] == "EVIDENCE_SOURCE_SHA_UNRESOLVED"

        invalid_sha = _artifact(source_sha="not-a-sha")
        status, blockers, _ = cg._bind_artifact(invalid_sha, **kwargs)
        assert blockers[0]["code"] == "EVIDENCE_SHA_INVALID"

        wrong_sha = _artifact(source_sha=SHA_B)
        status, blockers, _ = cg._bind_artifact(wrong_sha, **kwargs)
        assert "EVIDENCE_SHA_MISMATCH" in {b["code"] for b in blockers}

        failed_artifact = _artifact(status="FAIL")
        status, blockers, _ = cg._bind_artifact(failed_artifact, **kwargs)
        assert status == "FAIL" and blockers[0]["code"] == "EVIDENCE_FAIL"

        stale_ts = (observed_dt - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        status, blockers, freshness = cg._bind_artifact(
            _artifact(observed_at=stale_ts), **kwargs
        )
        assert status == "FAIL" and freshness["status"] == "STALE"
        assert "EVIDENCE_STALE" in {b["code"] for b in blockers}

        future_ts = (observed_dt + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        status, blockers, freshness = cg._bind_artifact(
            _artifact(observed_at=future_ts), **kwargs
        )
        assert status == "FAIL" and freshness["status"] == "FUTURE"
        assert "EVIDENCE_TIMESTAMP_FUTURE" in {b["code"] for b in blockers}

        status, blockers, freshness = cg._bind_artifact(
            _artifact(observed_at=None), **kwargs
        )
        assert status == "FAIL" and freshness["status"] == "UNKNOWN"
        assert "EVIDENCE_TIMESTAMP_MISSING" in {b["code"] for b in blockers}

        status, blockers, _ = cg._bind_artifact(
            _artifact(environment="prod"), **kwargs
        )
        assert status == "BLOCKED"
        assert "ENVIRONMENT_INCOMPATIBLE" in {b["code"] for b in blockers}

        reported_stale = _artifact(freshness_status="STALE")
        status, blockers, freshness = cg._bind_artifact(reported_stale, **kwargs)
        assert status == "FAIL" and freshness["status"] == "STALE"
        assert reported_stale.blockers == []

        status, blockers, _ = cg._bind_artifact(
            _artifact(
                schema=cg.SCHEMA_EVIDENCE,
                data=_evidence("targeted-tests", input_digest="bad"),
            ),
            **kwargs,
        )
        assert "EVIDENCE_INPUT_DIGEST_INVALID" in {b["code"] for b in blockers}
        status, blockers, _ = cg._bind_artifact(
            _artifact(
                schema=cg.SCHEMA_EVIDENCE,
                data=_evidence("targeted-tests", input_digest="d" * 64),
            ),
            **kwargs,
        )
        assert "INPUT_DIGEST_MISMATCH" in {b["code"] for b in blockers}
        status, blockers, _ = cg._bind_artifact(
            _artifact(
                schema=cg.SCHEMA_EVIDENCE,
                data=_evidence("targeted-tests", input_digest=SHA256),
            ),
            **kwargs,
        )
        assert status == "PASS" and blockers == []

    def test_bind_artifact_baseline_rules(self) -> None:
        observed_dt = datetime(2026, 12, 24, 1, 0, tzinfo=timezone.utc)
        base_kwargs = dict(
            candidate=SHA_A,
            baseline=SHA_B,
            observed_dt=observed_dt,
            environment="ci",
            max_age=3600,
            config=None,
            gate_input_digest=SHA256,
        )
        with pytest.raises(KeyError):
            # Sanity: invalid gate id is rejected by spec lookup before binding.
            cg._bind_artifact(_artifact(), gate_id="missing", **base_kwargs)
        contract = _artifact(schema=cg.CANON_RECEIPT_SCHEMA, baseline_sha=None)
        status, blockers, _ = cg._bind_artifact(
            contract, gate_id="contract-compatibility", **base_kwargs
        )
        assert status == "FAIL" and "BASELINE_SHA_MISSING" in {b["code"] for b in blockers}
        status, blockers, _ = cg._bind_artifact(
            contract,
            gate_id="contract-compatibility",
            **{**base_kwargs, "baseline": None},
        )
        assert "BASELINE_SHA_REQUIRED" in {b["code"] for b in blockers}
        wrong_baseline = _artifact(schema=cg.CANON_RECEIPT_SCHEMA, baseline_sha=SHA_A)
        status, blockers, _ = cg._bind_artifact(
            wrong_baseline, gate_id="contract-compatibility", **base_kwargs
        )
        assert "BASELINE_SHA_MISMATCH" in {b["code"] for b in blockers}
        matching_baseline = _artifact(schema=cg.CANON_RECEIPT_SCHEMA, baseline_sha=SHA_B)
        status, blockers, _ = cg._bind_artifact(
            matching_baseline, gate_id="contract-compatibility", **base_kwargs
        )
        assert status == "PASS" and blockers == []

        optional_baseline_wrong = _artifact(baseline_sha=SHA_A)
        status, blockers, _ = cg._bind_artifact(
            optional_baseline_wrong, gate_id="targeted-tests", **base_kwargs
        )
        assert status == "FAIL" and "BASELINE_SHA_MISMATCH" in {b["code"] for b in blockers}
        status, _, _ = cg._bind_artifact(
            optional_baseline_wrong,
            gate_id="targeted-tests",
            **{**base_kwargs, "baseline": None},
        )
        assert status == "PASS"

    def test_aggregate_gate_evidence_empty_mixed_and_dedup(self) -> None:
        observed_dt = datetime(2026, 12, 24, 1, 0, tzinfo=timezone.utc)
        kwargs = dict(
            gate_id="targeted-tests",
            candidate=SHA_A,
            baseline=SHA_B,
            observed_dt=observed_dt,
            environment="ci",
            max_age=3600,
            config=None,
            gate_input_digest=SHA256,
        )
        empty = cg._aggregate_gate_evidence(**kwargs, artifacts=[])
        assert empty["status"] == "NOT_RUN"
        assert empty["freshness"]["status"] == "UNKNOWN"
        assert empty["source_sha"] == "UNKNOWN"

        first = _artifact()
        second = _artifact(source_sha=SHA_B, status="FAIL")
        mixed = cg._aggregate_gate_evidence(**kwargs, artifacts=[first, second])
        assert mixed["status"] == "FAIL"
        assert mixed["source_sha"] == "UNKNOWN"
        assert mixed["execution"]["artifact_count"] == 2
        assert mixed["execution"]["mode"] == "receipt"
        codes = [b["code"] for b in mixed["blockers"]]
        assert len(codes) == len(set(codes))
        assert "EVIDENCE_SHA_MISMATCH" in codes

        stale_artifact = _artifact(observed_at="2026-12-23T00:00:00Z")
        stale = cg._aggregate_gate_evidence(**kwargs, artifacts=[stale_artifact])
        assert stale["status"] == "FAIL" and stale["freshness"]["status"] == "STALE"

        good = cg._aggregate_gate_evidence(**kwargs, artifacts=[first])
        assert good["status"] == "PASS"
        assert good["source_sha"] == SHA_A
        assert good["freshness"]["status"] == "FRESH"
        assert good["freshness"]["age_seconds"] == 3600

    def test_reuse_from_prior_ledgers_success_and_mismatch_paths(self) -> None:
        observed_dt = datetime(2026, 12, 24, 1, 0, tzinfo=timezone.utc)
        base_entry = {
            "id": "coverage",
            "status": "PASS",
            "source_sha": SHA_A,
            "baseline_sha": SHA_B,
            "environment": "ci",
            "observed_at_utc": OBSERVED,
            "evidence_refs": ["coverage.json"],
            "input_digest": SHA256,
            "receipt_schemas": [cg.COVERAGE_SCHEMA],
        }
        ledger = {
            "label": "prior.json",
            "sha256": "d" * 64,
            "artifact_ref": "prior.json#sha256:" + "d" * 64,
            "data": {
                "schema": cg.SCHEMA_LEDGER,
                "environment": "ci",
                "repository": {"candidate_sha": SHA_A},
                "gates": [base_entry],
            },
        }
        kwargs = dict(
            candidate=SHA_A,
            baseline=SHA_B,
            observed_dt=observed_dt,
            environment="ci",
            max_age=86400,
            config=None,
            gate_input_digest=SHA256,
        )
        assert cg._reuse_from_prior_ledgers("targeted-tests", [ledger], **kwargs) is None
        reused = cg._reuse_from_prior_ledgers("coverage", [ledger], **kwargs)
        assert reused is not None and reused["reused"] is True
        assert reused["status"] == "PASS" and reused["source_sha"] == SHA_A
        assert reused["baseline_sha"] == SHA_B

        wrong_baseline = cg._reuse_from_prior_ledgers(
            "coverage", [ledger], **{**kwargs, "baseline": SHA_A}
        )
        assert wrong_baseline is not None and wrong_baseline["status"] == "FAIL"
        assert wrong_baseline["blockers"][0]["code"] == "BASELINE_SHA_MISMATCH"
        assert wrong_baseline["reused"] is False

        def mutate(**entry_overrides):
            entry = {**base_entry, **entry_overrides}
            return {
                **ledger,
                "data": {**ledger["data"], "gates": [entry]},
            }

        wrong_candidate = cg._reuse_from_prior_ledgers(
            "coverage", [mutate(source_sha=SHA_B)], **kwargs
        )
        assert wrong_candidate is not None
        assert "EVIDENCE_SHA_MISMATCH" in {b["code"] for b in wrong_candidate["blockers"]}

        env_mismatch = cg._reuse_from_prior_ledgers(
            "coverage", [mutate(environment="prod")], **kwargs
        )
        assert env_mismatch is not None and env_mismatch["status"] == "BLOCKED"
        assert env_mismatch["blockers"][0]["code"] == "ENVIRONMENT_INCOMPATIBLE"

        prior_fail = cg._reuse_from_prior_ledgers(
            "coverage",
            [mutate(status="FAIL", blockers=[{"code": "X", "message": "boom"}, {"bad": 1}])],
            **kwargs,
        )
        assert prior_fail is not None and prior_fail["status"] == "FAIL"
        assert {b["code"] for b in prior_fail["blockers"]} == {"PRIOR_GATE_NOT_PASS", "X"}

        missing_refs = cg._reuse_from_prior_ledgers(
            "coverage", [mutate(evidence_refs=[])], **kwargs
        )
        assert "EVIDENCE_REFS_MISSING" in {b["code"] for b in missing_refs["blockers"]}

        bad_digest = cg._reuse_from_prior_ledgers(
            "coverage", [mutate(input_digest="short")], **kwargs
        )
        assert "EVIDENCE_INPUT_DIGEST_MISSING" in {b["code"] for b in bad_digest["blockers"]}

        missing_ts = cg._reuse_from_prior_ledgers(
            "coverage", [mutate(observed_at_utc=None)], **kwargs
        )
        assert "EVIDENCE_TIMESTAMP_MISSING" in {b["code"] for b in missing_ts["blockers"]}

        future = cg._reuse_from_prior_ledgers(
            "coverage", [mutate(observed_at_utc="2026-12-25T00:00:00Z")], **kwargs
        )
        assert "EVIDENCE_TIMESTAMP_FUTURE" in {b["code"] for b in future["blockers"]}

        stale = cg._reuse_from_prior_ledgers(
            "coverage", [mutate(observed_at_utc="2026-12-20T00:00:00Z")], **kwargs
        )
        assert "EVIDENCE_STALE" in {b["code"] for b in stale["blockers"]}

        rerun = cg._reuse_from_prior_ledgers(
            "coverage", [mutate(input_digest="e" * 64)], **kwargs
        )
        assert rerun is not None and rerun["status"] == "NOT_RUN"
        assert rerun["needs_rerun"] is True
        assert rerun["blockers"][0]["code"] == "INPUT_DIGEST_MISMATCH_REQUIRES_RERUN"

        unknown_baseline = cg._reuse_from_prior_ledgers(
            "coverage", [mutate(baseline_sha=None)], **kwargs
        )
        assert unknown_baseline is not None and unknown_baseline["status"] == "PASS"
        assert unknown_baseline["baseline_sha"] == "UNKNOWN"
        bad_baseline_value = cg._reuse_from_prior_ledgers(
            "coverage", [mutate(baseline_sha="not-a-sha")], **kwargs
        )
        assert bad_baseline_value is not None
        assert bad_baseline_value["baseline_sha"] == "UNKNOWN"

    def test_execute_commands_success_failure_timeout_and_oserror(self, tmp_path, monkeypatch) -> None:
        calls: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            return SimpleNamespace(returncode=0, stdout=b"ok", stderr=b"")

        monkeypatch.setattr(cg.subprocess, "run", fake_run)
        result = cg._execute_commands(
            "coverage", [("pytest", "-q"), ("echo", "done")], repo_root=tmp_path, timeout=5
        )
        assert result["status"] == "PASS"
        assert len(result["command_results"]) == 2
        assert result["command_results"][0]["stdout_sha256"] == cg.sha256_bytes(b"ok")
        assert result["command_sha256"] == cg.sha256_text(
            cg.canonical_json([["pytest", "-q"], ["echo", "done"]])
        )

        monkeypatch.setattr(
            cg.subprocess,
            "run",
            lambda cmd, **kwargs: SimpleNamespace(returncode=3, stdout=None, stderr=b"bad"),
        )
        failed = cg._execute_commands("coverage", [("false",)], repo_root=tmp_path, timeout=5)
        assert failed["status"] == "FAIL"
        assert failed["blockers"][0]["code"] == "COMMAND_FAILED"
        assert failed["command_results"][0]["stderr_sha256"] == cg.sha256_bytes(b"bad")

        def timeout_run(*args, **kwargs):
            raise cg.subprocess.TimeoutExpired(cmd=["sleep"], timeout=1)

        monkeypatch.setattr(cg.subprocess, "run", timeout_run)
        timed_out = cg._execute_commands("coverage", [("sleep", "10")], repo_root=tmp_path, timeout=1)
        assert timed_out["status"] == "FAIL"
        assert timed_out["blockers"][0]["code"] == "COMMAND_TIMEOUT"
        assert timed_out["command_results"][0]["exit_code"] == 124

        def oserror_run(*args, **kwargs):
            raise OSError("not executable")

        monkeypatch.setattr(cg.subprocess, "run", oserror_run)
        oserror = cg._execute_commands("coverage", [("missing",)], repo_root=tmp_path, timeout=1)
        assert oserror["status"] == "FAIL"
        assert oserror["blockers"][0]["code"] == "COMMAND_NOT_EXECUTABLE"
        assert oserror["command_results"][0]["exit_code"] == 127

    def test_evaluate_gates_fast_mr_direct_missing_and_worktree_blocker(
        self, tmp_path, monkeypatch
    ) -> None:
        monkeypatch.setattr(cg, "git_is_repo", lambda root: True)
        monkeypatch.setattr(cg, "git_head", lambda root: SHA_A)
        monkeypatch.setattr(cg, "git_parent_commit", lambda root, sha: SHA_B)
        monkeypatch.setattr(cg, "git_tracked_worktree_status", lambda root: (True, "clean"))
        monkeypatch.setattr(
            cg,
            "FAST_MR_GATES",
            ("targeted-tests", "coverage"),
        )
        monkeypatch.setattr(
            cg,
            "COMPILED_PATH_RULES",
            {"targeted-tests": (cg.re.compile(r"\.py$"),), "coverage": (cg.re.compile(r"\.py$"),)},
        )
        monkeypatch.setattr(
            cg,
            "git_changed_files",
            lambda root, baseline, candidate: ["tools/x.py"],
        )

        evidence_dir = tmp_path / "evidence"
        _write_json(evidence_dir / "targeted.json", _evidence("targeted-tests"))
        ledger = cg.evaluate_gates(
            repo_root=tmp_path,
            profile="fast-mr",
            evidence_paths=[evidence_dir / "targeted.json"],
            observed_at=OBSERVED,
            environment="ci",
            max_evidence_age_seconds=86400,
        )
        by_id = {entry["id"]: entry for entry in ledger["gates"]}
        assert by_id["targeted-tests"]["status"] == "PASS"
        assert by_id["targeted-tests"]["next_action"] is None
        assert by_id["coverage"]["status"] == "NOT_RUN"
        assert by_id["coverage"]["blockers"][0]["code"] == "EVIDENCE_MISSING"
        assert ledger["verdict"] == "NOT_RUN"
        assert ledger["exit_code"] == 1
        assert ledger["summary"]["required_total"] == 2
        assert ledger["summary"]["required_passed"] == 1
        assert ledger["summary"]["required_not_run"] == 1
        assert any(item["gate"] == "coverage" for item in ledger["action_plan"])

        monkeypatch.setattr(cg, "git_tracked_worktree_status", lambda root: (False, "modified"))
        blocked = cg.evaluate_gates(
            repo_root=tmp_path,
            profile="fast-mr",
            evidence_paths=[evidence_dir / "targeted.json"],
            observed_at=OBSERVED,
            environment="ci",
        )
        assert blocked["verdict"] == "BLOCKED"
        assert blocked["blockers"][0]["code"] == "TRACKED_WORKTREE_MODIFIED"
        assert blocked["action_plan"][0]["priority"] == 0

    def test_evaluate_gates_command_path_and_prior_reuse(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(cg, "git_is_repo", lambda root: True)
        monkeypatch.setattr(cg, "git_head", lambda root: SHA_A)
        monkeypatch.setattr(cg, "git_parent_commit", lambda root, sha: SHA_B)
        monkeypatch.setattr(cg, "git_tracked_worktree_status", lambda root: (True, "clean"))
        monkeypatch.setattr(
            cg,
            "_profile_selection",
            lambda profile, config: (
                [("targeted-tests", True, [f"profile:{profile}"])],
                [],
            ),
        )
        config_path = _write_json(
            tmp_path / "config.json",
            _base_config(
                gates={"targeted-tests": {"commands": [["echo", "ok"]]}},
                compatible_environments={"ci": ["staging"]},
            ),
        )
        monkeypatch.setattr(
            cg.subprocess,
            "run",
            lambda cmd, **kwargs: SimpleNamespace(returncode=0, stdout=b"", stderr=b""),
        )
        ledger = cg.evaluate_gates(
            repo_root=tmp_path,
            profile="full-qa",
            config_path=config_path,
            observed_at=OBSERVED,
            environment="ci",
        )
        entry = ledger["gates"][0]
        assert entry["status"] == "PASS"
        assert entry["execution"]["mode"] == "command"
        assert ledger["summary"]["executed_commands"] == 1
        assert ledger["verdict"] == "PASS" and ledger["exit_code"] == 0

        prior_entry = {
            "id": "targeted-tests",
            "status": "PASS",
            "source_sha": SHA_A,
            "baseline_sha": SHA_B,
            "environment": "ci",
            "observed_at_utc": OBSERVED,
            "evidence_refs": ["docs/evidence.md"],
            "input_digest": SHA256,
            "receipt_schemas": [cg.SCHEMA_EVIDENCE],
        }
        prior_path = _write_json(
            tmp_path / "prior.json",
            {
                "schema": cg.SCHEMA_LEDGER,
                "repository": {"candidate_sha": SHA_A},
                "environment": "ci",
                "gates": [prior_entry],
            },
        )
        # No file matches the configured inputs of targeted-tests in an empty
        # tmp_path, so the computed digest is deterministic; patch it to the
        # prior digest to exercise the reuse branch.
        monkeypatch.setattr(cg, "compute_input_digest", lambda *a, **k: SHA256)
        reused = cg.evaluate_gates(
            repo_root=tmp_path,
            profile="release",
            config_path=config_path,
            prior_ledger_paths=[prior_path],
            observed_at=OBSERVED,
            environment="ci",
        )
        assert reused["gates"][0]["reused"] is True
        assert reused["summary"]["reused_gates"] == 1

        rerun_prior = _write_json(
            tmp_path / "rerun.json",
            {
                "schema": cg.SCHEMA_LEDGER,
                "repository": {"candidate_sha": SHA_A},
                "environment": "ci",
                "gates": [{**prior_entry, "input_digest": "e" * 64}],
            },
        )
        monkeypatch.setattr(
            cg.subprocess,
            "run",
            lambda cmd, **kwargs: SimpleNamespace(returncode=1, stdout=b"", stderr=b"bad"),
        )
        rerun = cg.evaluate_gates(
            repo_root=tmp_path,
            profile="release",
            config_path=config_path,
            prior_ledger_paths=[rerun_prior],
            observed_at=OBSERVED,
            environment="ci",
        )
        assert rerun["gates"][0]["execution"]["mode"] == "command"
        assert rerun["gates"][0]["status"] == "FAIL"

        with pytest.raises(cg.InputError) as excinfo:
            cg.evaluate_gates(
                repo_root=tmp_path,
                profile="full-qa",
                prior_ledger_paths=[prior_path],
            )
        assert excinfo.value.code == "PRIOR_LEDGER_PROFILE_UNSUPPORTED"

    def test_parser_emit_and_main_paths(self, tmp_path, monkeypatch, capsys) -> None:
        parser = cg._build_parser()
        args = parser.parse_args(["plan", "--profile", "full-qa"])
        assert args.command == "plan" and args.profile == "full-qa"
        eval_args = parser.parse_args(
            ["evaluate", "--evidence", "a.json", "--evidence-dir", "dir", "--prior-ledger", "p.json"]
        )
        assert eval_args.evidence == ["a.json"] and eval_args.evidence_dir == ["dir"]
        assert eval_args.prior_ledger == ["p.json"]

        payload = {"ok": True}
        out = tmp_path / "nested" / "out.json"
        cg._emit(payload, str(out))
        captured = capsys.readouterr()
        assert json.loads(captured.out) == payload
        assert json.loads(out.read_text(encoding="utf-8")) == payload

        with pytest.raises(cg.InputError) as excinfo:
            cg._emit(payload, str(tmp_path))
        assert excinfo.value.code == "OUTPUT_WRITE_FAILED"

        monkeypatch.setattr(cg, "git_is_repo", lambda root: False)
        rc = cg.main(["plan", "--repo-root", str(tmp_path)])
        captured = capsys.readouterr()
        assert rc == 2
        error = json.loads(captured.err)
        assert error["code"] == "CANDIDATE_SHA_REQUIRED"
        assert captured.out == ""

        monkeypatch.setattr(cg, "plan_gates", lambda **kwargs: {"ok": "plan"})
        out_path = tmp_path / "plan.json"
        rc = cg.main(["plan", "--repo-root", str(tmp_path), "--output", str(out_path)])
        captured = capsys.readouterr()
        assert rc == 0
        assert json.loads(captured.out) == {"ok": "plan"}
        assert json.loads(out_path.read_text(encoding="utf-8")) == {"ok": "plan"}

        monkeypatch.setattr(
            cg,
            "evaluate_gates",
            lambda **kwargs: {"exit_code": 1, "gates": [], "kwargs": kwargs},
        )
        rc = cg.main(
            [
                "evaluate",
                "--repo-root",
                str(tmp_path),
                "--evidence",
                "a.json",
                "--evidence-dir",
                "dir",
                "--prior-ledger",
                "p.json",
                "--max-evidence-age-seconds",
                "10",
            ]
        )
        captured = capsys.readouterr()
        assert rc == 1
        emitted = json.loads(captured.out)
        assert emitted["kwargs"]["evidence_paths"] == ["a.json", "dir"]
        assert emitted["kwargs"]["prior_ledger_paths"] == ["p.json"]
        assert emitted["kwargs"]["max_evidence_age_seconds"] == 10

        def broken_emit(*args, **kwargs):
            raise OSError("disk full")

        monkeypatch.setattr(cg, "_emit", broken_emit)
        rc = cg.main(["evaluate", "--repo-root", str(tmp_path)])
        captured = capsys.readouterr()
        assert rc == 2
        assert json.loads(captured.err)["code"] == "IO_ERROR"


# ---------------------------------------------------------------------------
# platform_assemble
# ---------------------------------------------------------------------------

from tools import platform_assemble as pa  # noqa: E402
from tools import release_bom as rb  # noqa: E402


def _platform_entry(name: str) -> dict[str, object]:
    if name in ("contracts", "governance"):
        entry: dict[str, object] = {
            "version": "1.0.0",
            "kind": "extracted",
            "git_sha": "b" * 40,
            "artifact_file": f"{name}.tar.gz",
            "source_paths": ["contracts" if name == "contracts" else "database"],
            "dependencies": {} if name == "contracts" else {"contracts": "==1.0.0"},
            "candidate_dir": f"candidate-{name}",
            "branch": f"candidate/{name}",
        }
        return entry
    return {
        "version": "1.0.0",
        "kind": "co-located",
        "git_sha": "a" * 40,
        "artifact_file": f"{name}.tar.gz",
        "source_paths": ["docs/example.md"],
        "dependencies": {} if name == "contracts" else {"contracts": "==1.0.0"},
    }


def _platform_manifest() -> dict[str, object]:
    return {
        "schema": pa.MANIFEST_SCHEMA,
        "release_id": "rel-test",
        "source_repository": "source-repo",
        "source_sha": "a" * 40,
        "source_branch": "main",
        "candidate_sha": "c" * 40,
        "contract_version": "1.0.0",
        "contract_range": "1.x",
        "database": {"revision": 2},
        "components": {name: _platform_entry(name) for name in rb.CANONICAL_COMPONENTS},
        "integration_receipt_ref": "release/integration.json",
        "acceptance_evidence_refs": ["release/readme.md"],
    }


def _completed(stdout: bytes = b"", stderr: bytes = b"", returncode: int = 0):
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


class TestPlatformAssembleHelpers:
    def test_normalize_observed_at_git_helpers_and_json_io(self, tmp_path, monkeypatch) -> None:
        assert pa._normalize_observed_at(OBSERVED) == OBSERVED
        assert pa._normalize_observed_at(None).endswith("Z")
        with pytest.raises(pa.AssembleError) as excinfo:
            pa._normalize_observed_at("bad")
        assert excinfo.value.code == "INVALID_OBSERVED_AT"

        captured: dict[str, object] = {}

        def fake_subprocess_run(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["env"] = kwargs["env"]
            return _completed(b"out\n")

        monkeypatch.setattr(pa.subprocess, "run", fake_subprocess_run)
        proc = pa._run_git(["status"], cwd=tmp_path, env={"CUSTOM": "1"})
        assert proc.stdout == b"out\n"
        assert captured["cmd"] == ["git", "-C", str(tmp_path), "status"]
        assert captured["env"]["GIT_TERMINAL_PROMPT"] == "0"
        assert captured["env"]["CUSTOM"] == "1"
        assert pa._git_text(["status"]) == "out\n"

        monkeypatch.setattr(
            pa.subprocess, "run", lambda *a, **k: _completed(b"bad", b"err", returncode=1)
        )
        with pytest.raises(pa.AssembleError) as excinfo:
            pa._git_text(["status"])
        assert excinfo.value.code == "GIT_FAILED"
        assert pa._git_commit_exists(tmp_path, "a" * 40) is False
        assert pa._git_head(tmp_path) is None

        monkeypatch.setattr(
            pa.subprocess, "run", lambda *a, **k: _completed(b"a" * 40 + b"\n")
        )
        assert pa._git_head(tmp_path) == "a" * 40
        monkeypatch.setattr(pa.subprocess, "run", lambda *a, **k: _completed(b"not-a-sha\n"))
        assert pa._git_head(tmp_path) is None

        target = tmp_path / "dir" / "data.json"
        pa.write_json(target, {"b": 1, "a": 2})
        assert pa.load_json(target) == {"a": 2, "b": 1}
        bad = tmp_path / "bad.json"
        bad.write_text("{nope", encoding="utf-8")
        with pytest.raises(pa.AssembleError) as excinfo:
            pa.load_json(bad)
        assert excinfo.value.code == "INVALID_JSON"

    def test_load_manifest_validation_and_success(self, tmp_path) -> None:
        manifest = _platform_manifest()
        path = tmp_path / "manifest.json"
        pa.write_json(path, manifest)
        loaded = pa.load_manifest(path)
        assert loaded == manifest

        with pytest.raises(FileNotFoundError):
            pa.load_manifest(tmp_path / "missing.json")

        bad_cases = [
            ([], "manifest root must be an object"),
            ({"schema": pa.MANIFEST_SCHEMA}, "manifest missing keys"),
            ({**manifest, "schema": "wrong"}, "manifest schema must be"),
            ({**manifest, "source_sha": "short"}, "source_sha must be"),
            ({**manifest, "candidate_sha": "short"}, "candidate_sha must be"),
            ({**manifest, "components": {}}, "must describe all eleven"),
            ({**manifest, "components": []}, "must describe all eleven"),
        ]
        for index, (payload, expected) in enumerate(bad_cases):
            bad_path = tmp_path / f"bad-{index}.json"
            pa.write_json(bad_path, payload)
            with pytest.raises(pa.AssembleError) as excinfo:
                pa.load_manifest(bad_path)
            assert excinfo.value.code == "INVALID_MANIFEST"
            assert expected in excinfo.value.message

    def test_validate_relative_path(self) -> None:
        assert pa._validate_relative_path("docs/a.md", field="x") == "docs/a.md"
        assert pa._validate_relative_path("docs/a/", field="x") == "docs/a/"
        for value in ("", None, 5, "/abs", "a\\b", "a/../b", "a//b", "a/./b"):
            with pytest.raises(pa.AssembleError) as excinfo:
                pa._validate_relative_path(value, field="x")
            assert excinfo.value.code == "INVALID_MANIFEST"

    def test_slice_artifact_errors_and_success(self, tmp_path, monkeypatch) -> None:
        with pytest.raises(pa.AssembleError) as excinfo:
            pa.build_slice_artifact(tmp_path, "bad", ["docs"], tmp_path / "a.tar.gz", observed_at=OBSERVED)
        assert excinfo.value.code == "INVALID_COMMIT"
        with pytest.raises(pa.AssembleError) as excinfo:
            pa.build_slice_artifact(tmp_path, "a" * 40, [], tmp_path / "a.tar.gz", observed_at=OBSERVED)
        assert excinfo.value.code == "INVALID_MANIFEST"
        with pytest.raises(pa.AssembleError) as excinfo:
            pa.build_slice_artifact(tmp_path, "a" * 40, ["/abs"], tmp_path / "a.tar.gz", observed_at=OBSERVED)
        assert excinfo.value.code == "INVALID_MANIFEST"

        monkeypatch.setattr(pa, "_git_commit_exists", lambda repo, sha: False)
        with pytest.raises(pa.AssembleError) as excinfo:
            pa.build_slice_artifact(tmp_path, "a" * 40, ["docs"], tmp_path / "a.tar.gz", observed_at=OBSERVED)
        assert excinfo.value.code == "COMMIT_UNAVAILABLE"

        monkeypatch.setattr(pa, "_git_commit_exists", lambda repo, sha: True)
        monkeypatch.setattr(pa, "_run_git", lambda *a, **k: _completed(returncode=1))
        with pytest.raises(pa.AssembleError) as excinfo:
            pa.build_slice_artifact(tmp_path, "a" * 40, ["docs"], tmp_path / "a.tar.gz", observed_at=OBSERVED)
        assert excinfo.value.code == "GIT_ARCHIVE_FAILED"

        monkeypatch.setattr(pa, "_run_git", lambda *a, **k: _completed(b"not-a-tar"))
        with pytest.raises(pa.AssembleError) as excinfo:
            pa.build_slice_artifact(tmp_path, "a" * 40, ["docs"], tmp_path / "a.tar.gz", observed_at=OBSERVED)
        assert excinfo.value.code == "ARCHIVE_PARSE_FAILED"

        import io
        import tarfile

        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as archive:
            for name, kind in (("docs/a.md", tarfile.REGTYPE), ("docs/link", tarfile.SYMTYPE), ("docs", tarfile.DIRTYPE)):
                info = tarfile.TarInfo(name)
                info.type = kind
                if kind == tarfile.REGTYPE:
                    data = b"hello"
                    info.size = len(data)
                    archive.addfile(info, io.BytesIO(data))
                elif kind == tarfile.SYMTYPE:
                    info.linkname = "a.md"
                    archive.addfile(info)
                else:
                    archive.addfile(info)
        tar_bytes = buf.getvalue()
        monkeypatch.setattr(pa, "_run_git", lambda *a, **k: _completed(tar_bytes))
        out = tmp_path / "nested" / "slice.tar.gz"
        receipt = pa.build_slice_artifact(
            tmp_path, "a" * 40, ["docs/"], out, observed_at=OBSERVED
        )
        assert receipt["status"] == "PASS"
        assert receipt["verdict"] == "ARTIFACT_CREATED"
        assert receipt["entry_count"] == 2
        assert receipt["source_paths"] == ["docs"]
        assert receipt["artifact_file"] == "slice.tar.gz"
        assert receipt["artifact_path"] == str(out)
        assert receipt["artifact_digest"].startswith("sha256:")
        assert out.is_file()
        # deterministic gzip header
        assert out.read_bytes()[4:8] == b"\x00\x00\x00\x00"

    def test_component_entry_validation_and_candidate_repo(self) -> None:
        manifest = _platform_manifest()
        with pytest.raises(pa.AssembleError) as excinfo:
            pa._component_entry(manifest, "missing")
        assert excinfo.value.code == "INVALID_MANIFEST"
        bad = json.loads(json.dumps(manifest))
        bad["components"]["platform"] = []
        with pytest.raises(pa.AssembleError):
            pa._component_entry(bad, "platform")

        cases = [
            ({"missing": "version"}, "missing version"),
            ({**manifest["components"]["platform"], "kind": "other"}, "kind must be"),
            ({**manifest["components"]["platform"], "version": "bad"}, "version must be semver"),
            ({**manifest["components"]["platform"], "git_sha": "short"}, "git_sha must be 40-hex"),
            ({**manifest["components"]["platform"], "artifact_file": "/abs"}, "safe relative path"),
            ({**manifest["components"]["platform"], "source_paths": []}, "source_paths must be a non-empty list"),
            ({**manifest["components"]["platform"], "source_paths": ["/abs"]}, "safe relative path"),
            ({**manifest["components"]["platform"], "dependencies": []}, "dependencies must be an object"),
            (
                {"version": "1.0.0", "kind": "extracted", "git_sha": "a" * 40,
                 "artifact_file": "x.tar.gz", "source_paths": ["docs"], "dependencies": {}},
                "requires candidate_dir",
            ),
        ]
        for entry, expected in cases:
            broken = json.loads(json.dumps(manifest))
            broken["components"]["platform"] = entry
            with pytest.raises(pa.AssembleError) as excinfo:
                pa._component_entry(broken, "platform")
            assert expected in excinfo.value.message

        assert pa._candidate_repo(manifest, "contracts", "/tmp/ev") == Path("/tmp/ev/candidate-contracts")
        with pytest.raises(pa.AssembleError) as excinfo:
            pa._candidate_repo(manifest, "platform", "/tmp/ev")
        assert excinfo.value.code == "INVALID_MANIFEST"

    def test_build_component_and_all_artifacts(self, tmp_path, monkeypatch) -> None:
        manifest = _platform_manifest()
        evidence = tmp_path / "evidence"
        artifacts = tmp_path / "artifacts"
        source = tmp_path / "source"
        # extracted missing candidate directory
        with pytest.raises(pa.AssembleError) as excinfo:
            pa.build_component_artifact(
                manifest, "contracts", evidence_root=evidence, artifact_root=artifacts,
                source_repo=source, observed_at=OBSERVED,
            )
        assert excinfo.value.code == "CANDIDATE_MISSING"

        candidate = evidence / "candidate-contracts"
        candidate.mkdir(parents=True)
        monkeypatch.setattr(pa, "_git_head", lambda repo: "c" * 40)
        with pytest.raises(pa.AssembleError) as excinfo:
            pa.build_component_artifact(
                manifest, "contracts", evidence_root=evidence, artifact_root=artifacts,
                source_repo=source, observed_at=OBSERVED,
            )
        assert excinfo.value.code == "CANDIDATE_SHA_MISMATCH"

        monkeypatch.setattr(pa, "_git_head", lambda repo: "b" * 40)
        seen: list[tuple] = []

        def fake_build_artifact(repo, sha, out_path, observed_at=None):
            seen.append(("rxt", repo, sha, out_path, observed_at))
            return {"artifact_digest": "sha256:" + "d" * 64}

        monkeypatch.setattr(pa.rxt, "build_artifact", fake_build_artifact)
        receipt = pa.build_component_artifact(
            manifest, "contracts", evidence_root=evidence, artifact_root=artifacts,
            source_repo=source, observed_at=OBSERVED,
        )
        assert receipt["component"] == "contracts"
        assert seen[0][1] == candidate

        # co-located SHA mismatch
        broken = json.loads(json.dumps(manifest))
        broken["components"]["platform"]["git_sha"] = "d" * 40
        with pytest.raises(pa.AssembleError) as excinfo:
            pa.build_component_artifact(
                broken, "platform", evidence_root=evidence, artifact_root=artifacts,
                source_repo=source, observed_at=OBSERVED,
            )
        assert excinfo.value.code == "INVALID_MANIFEST"

        calls: list[tuple[str, str]] = []

        def fake_build_component(manifest_arg, name, **kwargs):
            calls.append((name, kwargs["observed_at"]))
            return {
                "component": name,
                "artifact_digest": "sha256:" + "e" * 64,
                "artifact_path": str(kwargs["artifact_root"] / f"{name}.tar.gz"),
            }

        monkeypatch.setattr(pa, "build_component_artifact", fake_build_component)
        result = pa.build_all_artifacts(
            manifest, evidence_root=evidence, artifact_root=artifacts,
            source_repo=source, observed_at=OBSERVED,
        )
        assert result["schema"] == "alphadev.platform-artifact-build/1"
        assert result["status"] == "PASS"
        assert len(result["receipts"]) == len(rb.CANONICAL_COMPONENTS) == 11
        assert all(item[1] == OBSERVED for item in calls)

    def test_find_cycles_and_check_dependencies(self) -> None:
        assert pa._find_cycles({"a": ["b"], "b": []}) == []
        assert pa._find_cycles({"a": ["b"], "b": ["a"]}) == [["a", "b"]]
        assert pa._find_cycles({"a": ["a"]}) == [["a"]]
        assert pa._find_cycles({"a": ["missing"], "b": ["c"], "c": ["b"]}) == [["b", "c"]]
        two = pa._find_cycles({"a": ["b"], "b": ["a"], "c": ["d"], "d": ["c"]})
        assert two == [["a", "b"], ["c", "d"]]

        manifest = _platform_manifest()
        exact, acyclic, errors = pa.check_dependencies(manifest["components"])
        assert (exact, acyclic, errors) == (True, True, [])
        bad_components = json.loads(json.dumps(manifest["components"]))
        bad_components["contracts"]["dependencies"] = {"governance": "==9.9.9"}
        bad_components["governance"]["dependencies"] = {"contracts": "==1.0.0"}
        del bad_components["analytics"]["dependencies"]
        bad_components["console"]["dependencies"] = {"contracts": "==9.9.9"}
        bad_components["core"]["dependencies"] = {"platform": "==1.0.0"}
        bad_components["platform"]["dependencies"] = {"contracts": ">=1.0.0"}
        bad_components["knowledge"]["dependencies"] = {"nope": "==1.0.0", "contracts": "==1.0.0"}
        bad_components["integrations"]["dependencies"] = {"contracts": "==1.0.0"}
        del bad_components["context"]
        missing = object()
        bad_components["quality"] = missing
        exact2, acyclic2, errors2 = pa.check_dependencies(bad_components)
        assert exact2 is False and acyclic2 is False
        assert any("dependency cycle" in e for e in errors2)
        assert any("missing component context" in e for e in errors2)
        assert any("missing component quality" in e for e in errors2)
        assert any("dependencies must be an object" in e for e in errors2)
        assert any("unknown component" in e for e in errors2)
        assert any("pin must be exact" in e for e in errors2)
        assert any("pin 9.9.9 != 1.0.0" in e for e in errors2)
        assert errors2 == sorted(errors2)

        cyclic = json.loads(json.dumps(manifest["components"]))
        cyclic["contracts"]["dependencies"] = {"governance": "==1.0.0"}
        exact3, acyclic3, errors3 = pa.check_dependencies(cyclic)
        assert exact3 is True and acyclic3 is False
        assert any("dependency cycle" in e for e in errors3)

    def test_collect_database_state_errors_and_success(self, tmp_path, monkeypatch) -> None:
        def run_fail(args, **kwargs):
            return _completed(b"", b"err", returncode=1)

        monkeypatch.setattr(pa, "_run_git", run_fail)
        with pytest.raises(pa.AssembleError) as excinfo:
            pa.collect_database_state(tmp_path, "a" * 40)
        assert excinfo.value.code == "DATABASE_STATE_UNAVAILABLE"

        def make_runner(overrides):
            def runner(args, **kwargs):
                key = tuple(args[:2])
                if key in overrides:
                    value = overrides[key]
                    return value(args) if callable(value) else value
                if args[:1] == ["ls-tree"]:
                    return _completed(b"")
                raise AssertionError(args)
            return runner

        monkeypatch.setattr(
            pa, "_run_git",
            make_runner({("show", "a" * 40 + ":database/alphadev/ownership.json"): _completed(b'{"module_order": []}')}),
        )
        with pytest.raises(pa.AssembleError) as excinfo:
            pa.collect_database_state(tmp_path, "a" * 40)
        assert excinfo.value.code == "DATABASE_STATE_INVALID"

        monkeypatch.setattr(
            pa,
            "_run_git",
            make_runner(
                {
                    ("show", "a" * 40 + ":database/alphadev/ownership.json"): _completed(b'{"module_order": ["alpha"]}'),
                    ("ls-tree", "-r"): _completed(b"", b"err", returncode=1),
                }
            ),
        )
        with pytest.raises(pa.AssembleError) as excinfo:
            pa.collect_database_state(tmp_path, "a" * 40)
        assert excinfo.value.code == "DATABASE_STATE_UNAVAILABLE"

        paths = (
            "database/alphadev/alpha/migrations/0001_one.sql\n"
            "database/alphadev/alpha/migrations/0003_gap.sql\n"
        ).encode()
        monkeypatch.setattr(
            pa,
            "_run_git",
            make_runner(
                {
                    ("show", "a" * 40 + ":database/alphadev/ownership.json"): _completed(b'{"module_order": ["alpha"]}'),
                    ("ls-tree", "-r"): _completed(paths),
                    ("show", "a" * 40 + ":database/alphadev/alpha/migrations/0001_one.sql"): _completed(b"one"),
                    ("show", "a" * 40 + ":database/alphadev/alpha/migrations/0003_gap.sql"): _completed(b"three"),
                }
            ),
        )
        with pytest.raises(pa.AssembleError) as excinfo:
            pa.collect_database_state(tmp_path, "a" * 40)
        assert excinfo.value.code == "DATABASE_STATE_INVALID"
        assert "non-contiguous" in excinfo.value.message

        good_paths = (
            "database/alphadev/alpha/migrations/0001_one.sql\n"
            "database/alphadev/alpha/migrations/0002_two.sql\n"
            "database/alphadev/beta/migrations/0001_beta.sql\n"
        ).encode()

        def good_run(args, **kwargs):
            if args[:2] == ["show", "a" * 40 + ":database/alphadev/ownership.json"]:
                return _completed(b'{"module_order": ["beta", "alpha"]}')
            if args[:1] == ["ls-tree"]:
                return _completed(good_paths)
            if args[0] != "show":
                return _completed(b"", returncode=1)
            path = args[1].split(":", 1)[1]
            if path.endswith("0001_one.sql"):
                return _completed(b"one")
            if path.endswith("0002_two.sql"):
                return _completed(b"two")
            if path.endswith("0001_beta.sql"):
                return _completed(b"beta")
            return _completed(b"", b"missing", returncode=1)

        monkeypatch.setattr(pa, "_run_git", good_run)
        state = pa.collect_database_state(tmp_path, "a" * 40)
        assert state["revision"] == 2
        assert state["migration_file_count"] == 3
        assert state["latest_migration"].endswith("0002_two.sql")
        assert state["per_module"] == {"alpha": [1, 2], "beta": [1]}
        assert state["ownership_sha256"].startswith("sha256:")
        assert state["migrations"][0]["sha256"].startswith("sha256:")
        # beta ordered before alpha because of module_order
        assert state["migrations"][0]["module"] == "beta"

        # blob read failure
        def blob_fail_run(args, **kwargs):
            if args[:2] == ["show", "a" * 40 + ":database/alphadev/ownership.json"]:
                return _completed(b'{"module_order": ["alpha"]}')
            if args[:1] == ["ls-tree"]:
                return _completed(b"database/alphadev/alpha/migrations/0001_one.sql\n")
            return _completed(b"", b"nope", returncode=1)

        monkeypatch.setattr(pa, "_run_git", blob_fail_run)
        with pytest.raises(pa.AssembleError) as excinfo:
            pa.collect_database_state(tmp_path, "a" * 40)
        assert excinfo.value.code == "DATABASE_STATE_UNAVAILABLE"

    def test_bom_object_pyproject_contract_pin_helpers(self, tmp_path, monkeypatch) -> None:
        manifest = _platform_manifest()
        artifacts = tmp_path / "artifacts"
        artifacts.mkdir()
        with pytest.raises(pa.AssembleError) as excinfo:
            pa.build_bom_object(
                manifest, evidence_root=tmp_path, artifact_root=artifacts, source_repo=tmp_path
            )
        assert excinfo.value.code == "ARTIFACT_MISSING"
        for name in rb.CANONICAL_COMPONENTS:
            (artifacts / f"{name}.tar.gz").write_bytes(f"artifact-{name}".encode())
        bom = pa.build_bom_object(
            manifest, evidence_root=tmp_path, artifact_root=artifacts, source_repo=tmp_path
        )
        assert bom["schema_version"] == rb.SCHEMA_VERSION
        assert set(bom["components"]) == set(rb.CANONICAL_COMPONENTS)
        assert bom["compatibility"]["integration_receipt"]["status"] == "UNKNOWN"
        assert bom["compatibility"]["database_revision"] == 2
        assert bom["acceptance"]["status"] == "NOT_RUN"

        assert pa._package_version_from_pyproject('[project]\nversion = "1.2.3"\n') == "1.2.3"
        assert pa._package_version_from_pyproject("[broken") is None
        assert pa._package_version_from_pyproject('[project]\nversion = "nope"\n') is None
        assert pa._package_version_from_pyproject("[project]\nname = 'x'\n") is None

        evidence = tmp_path / "evidence"
        candidate = evidence / "candidate-governance"
        contracts = evidence / "candidate-contracts"
        contracts.mkdir(parents=True)
        candidate.mkdir(parents=True)
        # co-located returns None
        assert pa._contract_pin(manifest, "platform", evidence) == (None, [])
        # extracted without pin file
        assert pa._contract_pin(manifest, "governance", evidence) == (None, [])

        pin = {
            "component": "governance",
            "contract_version": "1.0.0",
            "contracts_git_sha": "b" * 40,
            "contracts_artifact_digest": "sha256:" + "d" * 64,
            "required_schemas": {"schema.json": "sha256:" + "e" * 64},
        }
        (contracts / "schemas").mkdir(parents=True)
        (contracts / "schemas" / "schema.json").write_text("schema", encoding="utf-8")
        manifest["components"]["contracts"]["candidate_dir"] = "candidate-contracts"
        # use contracts test target? _contract_pin returns None for contract? It doesn't skip contracts; it checks entry kind extracted.
        (candidate / "contracts.pin.json").write_text(json.dumps(pin), encoding="utf-8")
        # the contracts repo for schemas lookup is candidate-contracts; pin says component contracts
        # _candidate_repo(manifest,"contracts") is candidate-contracts; contracts.pin read from candidate (governance)
        import hashlib

        actual = hashlib.sha256(b"schema").hexdigest()
        pin["required_schemas"] = {"schema.json": "sha256:" + actual}
        (candidate / "contracts.pin.json").write_text(json.dumps(pin), encoding="utf-8")
        fixup, errors = pa._contract_pin(manifest, "governance", evidence)
        assert errors == []
        assert fixup["verified"] is True
        assert fixup["required_schema_count"] == 1

        bad_pin = {
            "component": "wrong",
            "contract_version": "9.9.9",
            "contracts_git_sha": "f" * 40,
            "contracts_artifact_digest": None,
            "required_schemas": {"missing.json": "sha256:" + "0" * 64, "schema.json": "sha256:" + "0" * 64},
        }
        (candidate / "contracts.pin.json").write_text(json.dumps(bad_pin), encoding="utf-8")
        fixup_bad, errors_bad = pa._contract_pin(manifest, "governance", evidence)
        assert fixup_bad["verified"] is False
        assert any("component mismatch" in e for e in errors_bad)
        assert any("contract pin version" in e for e in errors_bad)
        assert any("contracts_git_sha mismatch" in e for e in errors_bad)
        assert any("missing contracts_artifact_digest" in e for e in errors_bad)
        assert any("missing schema missing.json" in e for e in errors_bad)
        assert any("schema digest mismatch for schema.json" in e for e in errors_bad)
        (candidate / "contracts.pin.json").write_text(
            json.dumps({**bad_pin, "required_schemas": {}}), encoding="utf-8"
        )
        _, errors_missing = pa._contract_pin(manifest, "governance", evidence)
        assert any("required_schemas missing" in e for e in errors_missing)

    def test_parse_test_summary_and_run_component_test(self, tmp_path, monkeypatch) -> None:
        assert pa._parse_test_summary("") == ""
        assert pa._parse_test_summary("hello world") == "hello world"
        assert pa._parse_test_summary("Ran 5 tests in 0.123s\n\nOK") == "Ran 5 tests OK"
        assert pa._parse_test_summary("Ran 2 tests\nFAILED (failures=1)") == "Ran 2 tests FAILED (failures=1)"
        long = "x" * 400
        assert len(pa._parse_test_summary(long)) == 240

        manifest = _platform_manifest()
        evidence = tmp_path / "evidence"
        result = pa._run_component_test(manifest, "platform", evidence)
        assert result["status"] == "NOT_RUN"
        assert result["command"] is None

        manifest["components"]["platform"]["test"] = {
            "command": ["python3", "run.py", "$EVIDENCE"],
            "env": {"CUSTOM": "$EVIDENCE/x", "BAD_KEY": 5, 1: "x"},
        }
        captured: dict[str, object] = {}

        def fake_run(command, **kwargs):
            captured.update(command=command, **kwargs)
            return SimpleNamespace(returncode=0, stdout="Ran 3 tests in 0.2s\n\nOK\n", stderr="")

        monkeypatch.setattr(pa.subprocess, "run", fake_run)
        result = pa._run_component_test(manifest, "platform", evidence)
        assert result["status"] == "PASS"
        assert result["detail"].startswith("exit=0; Ran 3 tests OK")
        assert captured["cwd"] == str(evidence)
        assert captured["env"]["CUSTOM"] == str(evidence) + "/x"
        assert "BAD_KEY" not in captured["env"]

        manifest["components"]["governance"]["test"] = {"command": ["python3", "run.py"]}

        def fake_run_extracted(command, **kwargs):
            captured["cwd"] = kwargs["cwd"]
            return SimpleNamespace(returncode=1, stdout="", stderr="boom")

        monkeypatch.setattr(pa.subprocess, "run", fake_run_extracted)
        result = pa._run_component_test(manifest, "governance", evidence)
        assert result["status"] == "FAIL"
        assert captured["cwd"] == str(evidence / "candidate-governance")
        assert "boom" in result["detail"]

        def timeout_run(*args, **kwargs):
            raise pa.subprocess.TimeoutExpired(cmd=["x"], timeout=1)

        monkeypatch.setattr(pa.subprocess, "run", timeout_run)
        timed_out = pa._run_component_test(manifest, "platform", evidence)
        assert timed_out["status"] == "FAIL" and "TimeoutExpired" in timed_out["detail"]

        def os_run(*args, **kwargs):
            raise OSError("missing")

        monkeypatch.setattr(pa.subprocess, "run", os_run)
        failed = pa._run_component_test(manifest, "platform", evidence)
        assert failed["status"] == "FAIL" and "OSError" in failed["detail"]

    def test_assemble_bom_and_emit_inputs_parser(self, tmp_path, capsys, monkeypatch) -> None:
        manifest = _platform_manifest()
        artifacts = tmp_path / "artifacts"
        artifacts.mkdir()
        for name in rb.CANONICAL_COMPONENTS:
            (artifacts / f"{name}.tar.gz").write_bytes(b"data")
        monkeypatch.setattr(
            pa.rb,
            "validate_bom_file",
            lambda path, mode, **kwargs: {"status": "PASS", "mode": mode, "kwargs": kwargs},
        )
        bom, validation = pa.assemble_bom(
            manifest, evidence_root=tmp_path, artifact_root=artifacts,
            source_repo=tmp_path, observed_at=OBSERVED,
        )
        assert bom["schema_version"] == rb.SCHEMA_VERSION
        assert validation["status"] == "PASS"

        out = tmp_path / "out.json"
        pa._emit({"a": 1}, str(out))
        assert json.loads(out.read_text(encoding="utf-8")) == {"a": 1}
        assert json.loads(capsys.readouterr().out) == {"a": 1}

        manifest_path = tmp_path / "manifest.json"
        pa.write_json(manifest_path, manifest)
        args = SimpleNamespace(manifest=str(manifest_path), observed_at=OBSERVED)
        loaded, observed = pa._load_inputs(args)
        assert loaded == manifest and observed == OBSERVED
        bad_args = SimpleNamespace(manifest=str(manifest_path), observed_at="bad")
        with pytest.raises(pa.AssembleError):
            pa._load_inputs(bad_args)

        parser = pa.build_parser()
        parsed = parser.parse_args(
            ["verify", "--manifest", "m", "--bom", "b", "--evidence-root", "e",
             "--artifact-root", "a", "--no-tests", "--no-reproducibility"]
        )
        assert parsed.command == "verify" and parsed.no_tests and parsed.no_reproducibility

    def test_main_cli_paths(self, tmp_path, monkeypatch, capsys) -> None:
        manifest = _platform_manifest()
        manifest_path = tmp_path / "manifest.json"
        pa.write_json(manifest_path, manifest)
        base_args = [
            "build-artifacts",
            "--manifest", str(manifest_path),
            "--evidence-root", str(tmp_path / "ev"),
            "--artifact-root", str(tmp_path / "art"),
            "--observed-at", OBSERVED,
        ]
        # input error path -> NOT_RUN JSON, rc 2
        bad_manifest = tmp_path / "bad.json"
        bad_manifest.write_text("{broken", encoding="utf-8")
        rc = pa.main(["build-artifacts", "--manifest", str(bad_manifest), "--evidence-root", "e", "--artifact-root", "a", "--observed-at", OBSERVED])
        payload = json.loads(capsys.readouterr().out)
        assert rc == 2 and payload["status"] == "NOT_RUN" and payload["code"] == "INVALID_JSON"

        # build-artifacts success
        monkeypatch.setattr(pa, "load_manifest", lambda path: manifest)
        monkeypatch.setattr(pa, "_normalize_observed_at", lambda value: OBSERVED)
        monkeypatch.setattr(
            pa,
            "build_all_artifacts",
            lambda manifest_arg, **kwargs: {"status": "PASS", "kwargs": kwargs},
        )
        out = tmp_path / "build.json"
        rc = pa.main([*base_args, "--output", str(out)])
        payload = json.loads(capsys.readouterr().out)
        assert rc == 0 and payload["status"] == "PASS"
        assert json.loads(out.read_text(encoding="utf-8")) == payload

        # assemble-bom success
        monkeypatch.setattr(pa, "assemble_bom", lambda manifest_arg, **kwargs: ({"bom": 1}, {"validation": 1}))
        bom_out = tmp_path / "bom.json"
        val_out = tmp_path / "val.json"
        rc = pa.main(
            [
                "assemble-bom",
                "--manifest", str(manifest_path),
                "--evidence-root", "e",
                "--artifact-root", "a",
                "--bom-output", str(bom_out),
                "--validation-output", str(val_out),
            ]
        )
        payload = json.loads(capsys.readouterr().out)
        assert rc == 0 and payload["status"] == "PASS"
        assert json.loads(bom_out.read_text(encoding="utf-8")) == {"bom": 1}
        assert json.loads(val_out.read_text(encoding="utf-8")) == {"validation": 1}

        # verify exit codes
        monkeypatch.setattr(
            pa,
            "verify_integration",
            lambda manifest_arg, bom, **kwargs: {"status": kwargs.get("status", "PARTIAL")},
        )
        for status, expected_rc in (("PASS", 0), ("PARTIAL", 0), ("FAIL", 1)):
            monkeypatch.setattr(pa, "verify_integration", lambda manifest_arg, bom, _s=status, **kwargs: {"status": _s})
            rc = pa.main(
                [
                    "verify",
                    "--manifest", str(manifest_path),
                    "--bom", str(bom_out),
                    "--evidence-root", "e",
                    "--artifact-root", "a",
                    "--no-tests",
                    "--no-reproducibility",
                ]
            )
            capsys.readouterr()
            assert rc == expected_rc

        # AssembleError and BomInputError inside action -> rc 2
        def broken(*args, **kwargs):
            raise pa.AssembleError("NOPE", "failed action")

        monkeypatch.setattr(pa, "build_all_artifacts", broken)
        rc = pa.main(base_args)
        payload = json.loads(capsys.readouterr().out)
        assert rc == 2 and payload["code"] == "NOPE"

        def bom_error(*args, **kwargs):
            raise rb.BomInputError("BOM_BAD", "bom message")

        monkeypatch.setattr(pa, "assemble_bom", bom_error)
        rc = pa.main(
            [
                "assemble-bom",
                "--manifest", str(manifest_path),
                "--evidence-root", "e",
                "--artifact-root", "a",
                "--bom-output", str(tmp_path / "b2.json"),
            ]
        )
        payload = json.loads(capsys.readouterr().out)
        assert rc == 2 and payload["code"] == "BOM_BAD"


class TestPlatformAssembleVerifyIntegration:
    def _setup_workspace(self, tmp_path, monkeypatch):
        import hashlib

        manifest = _platform_manifest()
        source = tmp_path / "source"
        evidence = tmp_path / "evidence"
        artifacts = tmp_path / "artifacts"
        source.mkdir()
        artifacts.mkdir()
        contracts = evidence / "candidate-contracts"
        governance = evidence / "candidate-governance"
        contracts.mkdir(parents=True)
        governance.mkdir(parents=True)
        (contracts / "VERSION").write_text("1.0.0\n", encoding="utf-8")
        (governance / "pyproject.toml").write_text(
            '[project]\nversion = "1.0.0"\n', encoding="utf-8"
        )
        migration_paths = [
            "database/alphadev/governance/migrations/0001_initial.sql",
            "database/alphadev/governance/migrations/0002_governance_read_model.sql",
        ]
        blobs = {path: f"sql-{index}".encode() for index, path in enumerate(migration_paths)}
        for path, content in blobs.items():
            file_path = governance / path
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_bytes(content)
        ownership = json.dumps({"module_order": ["governance"]}).encode()
        digests: dict[str, str] = {}
        for name in rb.CANONICAL_COMPONENTS:
            content = f"artifact-{name}".encode()
            (artifacts / f"{name}.tar.gz").write_bytes(content)
            digests[name] = "sha256:" + hashlib.sha256(content).hexdigest()

        bom = {
            "schema_version": rb.SCHEMA_VERSION,
            "release_id": manifest["release_id"],
            "candidate_sha": manifest["candidate_sha"],
            "components": {
                name: {
                    "version": "1.0.0",
                    "git_sha": _platform_entry(name)["git_sha"],
                    "artifact_digest": digests[name],
                    "artifact_file": f"{name}.tar.gz",
                    "dependencies": _platform_entry(name)["dependencies"],
                }
                for name in rb.CANONICAL_COMPONENTS
            },
            "compatibility": {
                "contract_version": "1.0.0",
                "database_revision": 2,
            },
        }
        bom_path = tmp_path / "bom.json"
        pa.write_json(bom_path, bom)

        behavior = {"hygiene_dirty": False, "source_missing": False}

        def fake_run_git(args, cwd=None, **kwargs):
            cwd_str = str(cwd or "")
            if args[:2] == ["rev-parse", "--verify"]:
                return _completed(("b" * 40 + "\n").encode())
            if args[:1] == ["remote"]:
                return _completed(b"origin\n" if behavior["hygiene_dirty"] else b"")
            if args[:1] == ["for-each-ref"]:
                name = Path(cwd_str).name.removeprefix("candidate-")
                prefix = "refs/heads/stale\n" if behavior["hygiene_dirty"] else ""
                return _completed((prefix + f"refs/heads/candidate/{name}\n").encode())
            if args[:1] == ["status"]:
                return _completed(b" M dirty.py\n" if behavior["hygiene_dirty"] else b"")
            if args[:1] == ["fsck"]:
                return _completed(b"dangling" if behavior["hygiene_dirty"] else b"")
            if args[:2] == ["cat-file", "-e"]:
                if cwd_str == str(source):
                    return _completed(returncode=1 if behavior["source_missing"] else 0)
                return _completed(returncode=1)
            if args[:1] == ["ls-tree"]:
                return _completed(("\n".join(migration_paths) + "\n").encode())
            if args == ["show", f"{manifest['source_sha']}:database/alphadev/ownership.json"]:
                return _completed(ownership)
            if args[:1] == ["show"]:
                ref = args[1]
                if ":" in ref:
                    path = ref.split(":", 1)[1]
                    if path in blobs:
                        return _completed(blobs[path])
                if ref.endswith(":pyproject.toml"):
                    return _completed(b'[project]\nversion = "1.0.0"\n')
            return _completed(b"", b"unexpected", returncode=1)

        monkeypatch.setattr(pa, "_run_git", fake_run_git)
        monkeypatch.setattr(
            pa.rb,
            "validate_bom_file",
            lambda *args, **kwargs: {
                "status": "PASS",
                "verdict": "DRAFT_VALID",
                "findings": [],
                "evidence": {
                    "artifact_checks": [{"status": "PASS"}],
                    "artifact_verification": "PASS",
                },
            },
        )
        monkeypatch.setattr(
            pa,
            "build_component_artifact",
            lambda manifest_arg, name, **kwargs: {"artifact_digest": digests[name]},
        )
        return manifest, bom_path, evidence, artifacts, source, digests, behavior

    def test_verify_integration_success_with_reproducibility_and_component_tests(
        self, tmp_path, monkeypatch
    ) -> None:
        manifest, bom_path, evidence, artifacts, source, digests, behavior = self._setup_workspace(
            tmp_path, monkeypatch
        )
        receipt = pa.verify_integration(
            manifest,
            bom_path,
            evidence_root=evidence,
            artifact_root=artifacts,
            source_repo=source,
            observed_at=OBSERVED,
            run_component_tests=False,
            check_reproducibility=True,
        )
        assert receipt["schema"] == pa.INTEGRATION_SCHEMA
        assert receipt["status"] == "PARTIAL"
        assert receipt["verdict"] == "LOCAL_CANDIDATE_ASSEMBLED"
        assert receipt["admission_decision"] == pa.ADMISSION_NOT_GRANTED
        assert receipt["failures"] == []
        checks = {check["id"]: check for check in receipt["checks"]}
        assert checks["source_sha_binding"]["status"] == "PASS"
        assert checks["component_versions"]["status"] == "PASS"
        assert checks["component_git_shas"]["status"] == "PASS"
        assert checks["candidate_git_hygiene"]["status"] == "PASS"
        assert checks["contract_pins"]["status"] == "PASS"
        assert checks["artifact_digests"]["status"] == "PASS"
        assert checks["dependency_graph"]["status"] == "PASS"
        assert checks["contract_version_compatibility"]["status"] == "PASS"
        assert checks["database_migrations"]["status"] == "PASS"
        assert checks["artifact_reproducibility"]["status"] == "PASS"
        assert checks["bom_validation"]["status"] == "PASS"
        assert checks["component_tests"]["status"] == "NOT_RUN"
        assert checks["component_isolation"]["status"] == "PARTIAL"
        assert receipt["reproducibility"]["all_artifacts_identical"] is True
        assert receipt["reproducibility"]["rebuild_count"] == 2
        assert receipt["reproducibility"]["artifact_digests"] == digests
        assert receipt["components"]["contracts"]["co_located"] is False
        assert receipt["components"]["platform"]["co_located"] is True
        assert receipt["compatibility"]["co_located_components"] == [
            name for name in rb.CANONICAL_COMPONENTS if name not in ("contracts", "governance")
        ]
        assert receipt["database"]["revision"] == 2
        assert receipt["database"]["latest_migration"].endswith("0002_governance_read_model.sql")
        assert receipt["database"]["validator_matrix_supported"] is True
        assert any(item["id"] == "component_tests" for item in receipt["not_run"])
        assert any(item["id"] == "runtime_qualification" for item in receipt["not_run"])
        assert receipt["claims"]["platform_release_qualified"] is False

        # run_component_tests=True with absent specs produces 11 NOT_RUN checks.
        with_tests = pa.verify_integration(
            manifest,
            bom_path,
            evidence_root=evidence,
            artifact_root=artifacts,
            source_repo=source,
            observed_at=OBSERVED,
            run_component_tests=True,
            check_reproducibility=False,
        )
        ids = {check["id"] for check in with_tests["checks"]}
        assert "component_test.platform" in ids and "component_test.contracts" in ids
        assert with_tests["reproducibility"]["rebuild_count"] == 0
        repro = next(
            check for check in with_tests["checks"] if check["id"] == "artifact_reproducibility"
        )
        assert repro["status"] == "PARTIAL"
        assert any(item["id"] == "artifact_reproducibility" for item in with_tests["not_run"])

    def test_verify_integration_failure_branches(self, tmp_path, monkeypatch) -> None:
        manifest, bom_path, evidence, artifacts, source, digests, behavior = self._setup_workspace(
            tmp_path, monkeypatch
        )
        bad_bom = pa.load_json(bom_path)
        bad_bom["components"]["platform"]["artifact_digest"] = "sha256:" + "0" * 64
        bad_bom["components"]["platform"]["version"] = "9.9.9"
        bad_bom["components"]["ledger"] = bad_bom["components"].pop("analytics")
        pa.write_json(bom_path, bad_bom)
        behavior["hygiene_dirty"] = True
        behavior["source_missing"] = True

        receipt = pa.verify_integration(
            manifest,
            bom_path,
            evidence_root=evidence,
            artifact_root=artifacts,
            source_repo=source,
            observed_at=OBSERVED,
            run_component_tests=False,
            check_reproducibility=False,
        )
        assert receipt["status"] == "FAIL"
        assert receipt["verdict"] == "REJECTED"
        failed_ids = {item["id"] for item in receipt["failures"]}
        assert {
            "SOURCE_SHA_BINDING",
            "COMPONENT_VERSIONS",
            "CANDIDATE_GIT_HYGIENE",
            "ARTIFACT_DIGESTS",
            "DEPENDENCY_GRAPH",
        } <= failed_ids
        checks = {check["id"]: check for check in receipt["checks"]}
        assert checks["candidate_git_hygiene"]["status"] == "FAIL"
        assert "remotes present" in checks["candidate_git_hygiene"]["detail"]
        assert checks["dependency_graph"]["status"] == "FAIL"

        # Invalid BOM root and missing source commit.
        non_object = tmp_path / "list-bom.json"
        pa.write_json(non_object, [])
        with pytest.raises(pa.AssembleError) as excinfo:
            pa.verify_integration(
                manifest,
                non_object,
                evidence_root=evidence,
                artifact_root=artifacts,
                source_repo=source,
                observed_at=OBSERVED,
                run_component_tests=False,
                check_reproducibility=False,
            )
        assert excinfo.value.code == "INVALID_BOM"

    def test_verify_integration_matrix_mismatch_and_reproducibility_error(
        self, tmp_path, monkeypatch
    ) -> None:
        manifest, bom_path, evidence, artifacts, source, digests, behavior = self._setup_workspace(
            tmp_path, monkeypatch
        )
        monkeypatch.setattr(
            pa.rb,
            "validate_bom_file",
            lambda *args, **kwargs: {
                "status": "FAIL",
                "verdict": "REJECTED",
                "findings": [
                    {
                        "code": "INCOMPATIBLE_DATABASE_REVISION",
                        "message": "matrix mismatch",
                    }
                ],
                "evidence": {
                    "artifact_checks": [{"status": "PASS"}, {"status": "FAIL"}],
                    "artifact_verification": "FAIL",
                },
            },
        )
        matrix = pa.verify_integration(
            manifest,
            bom_path,
            evidence_root=evidence,
            artifact_root=artifacts,
            source_repo=source,
            observed_at=OBSERVED,
            run_component_tests=False,
            check_reproducibility=False,
        )
        assert matrix["status"] == "PARTIAL"
        assert matrix["bom_validation"]["mode"] == "draft"
        assert matrix["bom_validation"]["artifact_checks_passed"] == 1
        assert matrix["bom_validation"]["artifact_checks_total"] == 2
        assert any(
            item["id"] == "BOM_VALIDATOR_INCOMPATIBLE_DATABASE_REVISION"
            for item in matrix["failures"]
        )
        bom_check = next(
            check for check in matrix["checks"] if check["id"] == "bom_validation"
        )
        assert bom_check["status"] == "PARTIAL"
        assert any("matrix" in reason for reason in matrix["admission_reasons"])

        # reproducibility mismatch fails the check and records failures
        monkeypatch.setattr(
            pa,
            "build_component_artifact",
            lambda manifest_arg, name, **kwargs: {
                "artifact_digest": "sha256:" + ("f" * 64 if name == "platform" else "0" * 64)
            },
        )
        repro = pa.verify_integration(
            manifest,
            bom_path,
            evidence_root=evidence,
            artifact_root=artifacts,
            source_repo=source,
            observed_at=OBSERVED,
            run_component_tests=False,
            check_reproducibility=True,
        )
        assert repro["status"] == "FAIL"
        assert repro["reproducibility"]["all_artifacts_identical"] is False
        assert any(item["id"] == "ARTIFACT_REPRODUCIBILITY" for item in repro["failures"])


# ---------------------------------------------------------------------------
# governance_store
# ---------------------------------------------------------------------------

import copy  # noqa: E402

from tools import governance_data as gd  # noqa: E402
from tools import governance_store as gs  # noqa: E402

_STORE_MODEL_CACHE: dict[str, object] | None = None


def _store_model() -> dict[str, object]:
    global _STORE_MODEL_CACHE
    if _STORE_MODEL_CACHE is None:
        _STORE_MODEL_CACHE = gd.build_read_model([ROOT / "tests" / "fixtures" / "governance_telemetry"])
    return copy.deepcopy(_STORE_MODEL_CACHE)


class FakePsqlClient:
    def __init__(self, *, json_handler=None, text_handler=None, execute_error=None):
        self.json_handler = json_handler
        self.text_handler = text_handler
        self.execute_error = execute_error
        self.json_queries: list[str] = []
        self.text_queries: list[str] = []
        self.executed: list[tuple[str, dict[str, object]]] = []

    def query_json(self, sql: str):
        self.json_queries.append(sql)
        if self.json_handler is None:
            return None
        return self.json_handler(sql)

    def query_text(self, sql: str):
        self.text_queries.append(sql)
        if self.text_handler is None:
            return None
        return self.text_handler(sql)

    def execute(self, sql: str, **kwargs: object) -> str:
        self.executed.append((sql, kwargs))
        if self.execute_error is not None:
            raise self.execute_error
        return ""


class TestGovernanceStorePureHelpers:
    def test_validate_model_and_sanitize_edge_cases(self) -> None:
        model = _store_model()
        assert gs.validate_model(model) == []
        bad = {"schema": "wrong", "as_of": "not-a-date", "summary": {"projects": "nope"}, "data_integrity": {"status": "BOGUS"}}
        errors = gs.validate_model(bad)
        assert any("schema must be" in e for e in errors)
        assert any("as_of must be" in e for e in errors)
        assert any("summary.projects must be an array" in e for e in errors)
        assert any("data_integrity.status" in e for e in errors)

        bad_project = {
            "schema": gs.SCHEMA,
            "as_of": "2026-12-24T00:00:00Z",
            "summary": {
                "projects": [
                    "not-a-dict",
                    {"project_id": ""},
                    {"project_id": "dup"},
                    {"project_id": "dup"},
                    {"project_id": "ok", "entity_counts": []},
                ],
                "entity_counts": [],
            },
        }
        project_errors = gs.validate_model(bad_project)
        assert "summary.projects[0] must be an object" in project_errors
        assert any("project_id must be a non-empty string" in e for e in project_errors)
        assert any("duplicates 'dup'" in e for e in project_errors)
        assert "summary.projects[4].entity_counts must be an object" in project_errors
        assert "summary.entity_counts must be an object" in project_errors

        unserializable = {"schema": gs.SCHEMA, "as_of": None, "data_integrity": {}, "bad": float("nan")}
        nan_errors = gs.validate_model(unserializable)
        assert any("not stably JSON serializable" in e for e in nan_errors)

        assert gs._sanitize(None) == ""
        assert "…" in gs._sanitize("x" * 500, 10)
        assert "Bearer [REDACTED]" in gs._sanitize("Authorization: Bearer abcdefghijklmnop")

    def test_numeric_and_metric_row_helpers(self) -> None:
        assert gs._is_int(1) and not gs._is_int(True) and not gs._is_int(1.5)
        assert gs._is_number(1) and gs._is_number(1.5)
        assert not gs._is_number(True)
        assert not gs._is_number(float("inf"))
        assert not gs._is_number(float("nan"))
        assert gs._clean_slug("Hello World!!") == "hello_world"
        assert gs._clean_slug("") == "unknown"
        assert gs._clean_slug(None) == "unknown"

        assert gs._project_source_sha({"source_status": [{"source_shas": ["a" * 40]}]}) == "a" * 40
        assert gs._project_source_sha({"source_status": "bad"}) is None
        assert gs._project_source_sha({"source_status": [{"source_shas": ["a" * 40, "b" * 40]}]}) is None
        assert gs._project_source_sha({"source_status": [{"source_shas": ["not-sha"]}]}) is None

        unknown = gs._metric_row("m", "d", value_numeric=5, value_text="x", status="UNKNOWN")
        assert unknown["value_numeric"] is None and unknown["value_text"] is None
        coerced = gs._metric_row("m", "d", value_numeric=5, status="BOGUS")
        assert coerced["status"] == "UNKNOWN" and coerced["value_numeric"] is None
        partial = gs._metric_row(
            "m", "d", value_numeric=1.23456, status="PARTIAL", unit="percent",
            sample_size=-1, source_sha="bad",
        )
        assert partial["sample_size"] is None and partial["source_sha"] is None
        with pytest.raises(ValueError, match="both numeric and text"):
            gs._metric_row("m", "d", value_numeric=1, value_text="x")
        with pytest.raises(ValueError, match="not finite"):
            gs._metric_row("m", "d", value_numeric=float("nan"))
        with pytest.raises(ValueError, match="not finite"):
            gs._metric_row("m", "d", value_numeric=True)

        counted = gs._count_metric(
            "c", "d", 3, unit="records", source_sha="a" * 40, partial=True
        )
        assert counted["status"] == "PARTIAL" and counted["sample_size"] == 3
        assert gs._count_metric("c", "d", None, unit="records", source_sha=None)["status"] == "UNKNOWN"
        assert gs._count_metric("c", "d", -1, unit="records", source_sha=None)["status"] == "UNKNOWN"
        task = gs._task_metric(
            "t", "d", 2, "PARTIAL", unit="tasks", source_sha="a" * 40
        )
        assert task["status"] == "PARTIAL"
        assert gs._task_metric("t", "d", None, "PARTIAL", unit="tasks", source_sha=None)["status"] == "UNKNOWN"

        cov_float = gs._coverage_metric(
            "cov", "lines", {"status": "PARTIAL", "percent": 70.123456, "report_count": 2},
            source_sha="a" * 40,
        )
        assert cov_float["status"] == "PARTIAL" and cov_float["value_numeric"] == 70.1235
        assert cov_float["sample_size"] == 2
        cov_int = gs._coverage_metric("cov", "lines", {"status": "VALUE", "percent": 80}, source_sha=None)
        assert cov_int["value_numeric"] == 80 and cov_int["sample_size"] is None
        cov_unknown = gs._coverage_metric(
            "cov", "lines", {"status": "NOT_RUN", "percent": None}, source_sha=None
        )
        assert cov_unknown["status"] == "NOT_RUN"
        cov_invalid = gs._coverage_metric(
            "cov", "lines", {"status": "WEIRD", "percent": "bad"}, source_sha=None
        )
        assert cov_invalid["status"] == "UNKNOWN"

    def test_project_metric_rows_branches_and_provenance(self) -> None:
        model = {
            "as_of": "2026-12-24T00:00:00Z",
            "summary": {
                "projects": [
                    "not-a-project",
                    {
                        "project_id": "X2B",
                        "source_status": [
                            {"freshness": {"status": "CURRENT"}},
                            {"freshness": {"status": "STALE"}},
                            "bad",
                        ],
                        "source_ids": ["s1", "s2"],
                        "entity_counts": {"canon_refs": 2},
                        "evidence_ref_count": 4,
                        "governance_gates": [
                            {"status": "PASS"},
                            {"status": "PASS"},
                            {"status": "FAIL"},
                            "bad",
                        ],
                        "coverage": [
                            {"metric": "lines", "status": "VALUE", "percent": 80},
                            {"metric": "lines", "status": "VALUE", "percent": 90},
                            {"metric": "branches", "status": "PARTIAL", "percent": 70.5},
                            "bad",
                        ],
                        "task_outcomes": {"status": "PARTIAL", "accepted_tasks": 1, "sessions": None},
                        "contracts": {"contract_refs": 3, "unresolved_lineage": 1},
                        "canons": {"canon_refs": 2},
                    },
                    {
                        "project_id": "OTHER",
                        "governance_gates": None,
                        "source_status": None,
                        "task_outcomes": None,
                    },
                    {"project_id": "UNREGISTERED"},
                ]
            },
            "data_integrity": {"status": "OK"},
            "sources": [
                {"source_id": "s1", "source_sha": "a" * 40},
                {"source_id": "s2", "source_sha": "a" * 40},
                {"source_sha": 5},
                "bad",
            ],
            "filters": {"candidate_sha": "a" * 40},
        }
        rows = gs.project_metric_rows(
            model, ["x2b"], project_id_map={"X2B": "x2b"}, computed_at="2026-12-25T00:00:00Z"
        )
        by_id = {row["metric_id"]: row for row in rows}
        assert by_id["governance_entity_canon_refs"]["value_numeric"] == 2
        assert by_id["governance_sources_current_total"]["value_numeric"] == 1
        assert by_id["governance_gates_total"]["value_numeric"] == 4
        assert by_id["governance_gates_pass"]["value_numeric"] == 2
        assert by_id["governance_gates_fail"]["value_numeric"] == 1
        assert by_id["governance_gates_unknown"]["value_numeric"] == 0
        assert by_id["governance_coverage_lines_percent"]["value_numeric"] == 80
        assert by_id["governance_coverage_branches_percent"]["status"] == "PARTIAL"
        assert by_id["governance_task_accepted_tasks"]["status"] == "PARTIAL"
        assert by_id["governance_task_sessions"]["status"] == "UNKNOWN"
        assert by_id["governance_contracts_contract_refs"]["value_numeric"] == 3
        assert by_id["governance_canons_canon_refs"]["value_numeric"] == 2
        assert all(row["project_id"] == "x2b" for row in rows)
        assert all(row["computed_at"] == "2026-12-25T00:00:00Z" for row in rows)
        assert all(row["metric_id"].startswith(gs.GOVERNANCE_METRIC_PREFIX) for row in rows)

        other = gs.project_metric_rows(model, {"OTHER"})
        other_by_id = {row["metric_id"]: row for row in other}
        assert other_by_id["governance_gates_total"]["status"] == "UNKNOWN"
        assert other_by_id["governance_gates_pass"]["status"] == "UNKNOWN"
        assert other_by_id["governance_sources_current_total"]["value_numeric"] == 0
        assert other_by_id["governance_task_accepted_tasks"]["status"] == "UNKNOWN"
        assert other_by_id["governance_contracts_contract_refs"]["status"] == "UNKNOWN"
        assert "governance_coverage_lines_percent" not in other_by_id

        provenance = gs.build_provenance(
            model,
            digest="d" * 64,
            registered_projects=["x2b", "x2b"],
            unregistered_projects=["U", "U"],
            metric_ids=["b", "a", "a"],
            project_id_mapping={"X2B": "x2b"},
        )
        assert provenance["model_digest"] == "d" * 64
        assert provenance["registered_projects"] == ["x2b"]
        assert provenance["unregistered_projects"] == ["U"]
        assert provenance["metric_ids"] == ["a", "b"]
        assert provenance["source_ids"] == ["s1", "s2"]
        assert provenance["source_shas"] == ["a" * 40]
        assert provenance["data_integrity_status"] == "OK"
        minimal = gs.build_provenance({})
        assert minimal["source_ids"] == [] and minimal["source_shas"] == []
        assert minimal["data_integrity_status"] is None and minimal["entity_counts"] is None
        assert minimal["source_ids"] == [] and minimal["project_id_mapping"] == {}

    def test_sql_literal_helpers_and_client_command_errors(self, tmp_path, monkeypatch) -> None:
        assert gs._sql_text_literal(None) == "NULL"
        assert gs._sql_text_literal("O'Reilly") == "'O''Reilly'"
        with pytest.raises(ValueError, match="NUL"):
            gs._sql_text_literal("a\x00b")
        encoded = gs._sql_jsonb_expr({"b": 1, "a": 2})
        assert "convert_from(decode(" in encoded and "::jsonb" in encoded
        assert gs._sql_timestamp("2026-12-24T00:00:00Z").endswith("::timestamptz")
        assert gs._sql_timestamp("bad") == "NULL"
        assert gs._sql_timestamp(None) == "NULL"
        assert gs._sql_number(None) == "NULL"
        assert gs._sql_number(3) == "3"
        assert gs._sql_number(1.23456) == "1.2346"
        with pytest.raises(ValueError, match="boolean"):
            gs._sql_number(True)
        with pytest.raises(ValueError, match="non-finite"):
            gs._sql_number(float("inf"))

        with pytest.raises(ValueError, match="role"):
            gs.PsqlClient(role="bad role")
        with pytest.raises(ValueError, match="port"):
            gs.PsqlClient(port=0)
        with pytest.raises(ValueError, match="port"):
            gs.PsqlClient(port="5432")

        script = tmp_path / "psql"
        script.write_text("#!/bin/sh\n", encoding="utf-8")
        script.chmod(0o755)
        client = gs.PsqlClient(psql=str(script), host="h", port=5432, user="u", dbname="d")
        assert client._resolve_psql() == str(script)
        command = client._command()
        assert command[:2] == [str(script), "-X"]
        assert command[-8:] == ["-h", "h", "-p", "5432", "-U", "u", "-d", "d"][-8:]
        dsn_client = gs.PsqlClient(psql=str(script), dsn="postgresql://db")
        assert dsn_client._command()[-2:] == ["-d", "postgresql://db"]

        missing = tmp_path / "missing-psql"
        with pytest.raises(gs.PsqlUnavailable, match="binary not executable"):
            gs.PsqlClient(psql=str(missing))._resolve_psql()
        noexec = tmp_path / "noexec"
        noexec.write_text("x", encoding="utf-8")
        noexec.chmod(0o644)
        with pytest.raises(gs.PsqlUnavailable, match="binary not executable"):
            gs.PsqlClient(psql=str(noexec))._resolve_psql()
        monkeypatch.setattr(gs.shutil, "which", lambda name: None)
        with pytest.raises(gs.PsqlUnavailable, match="binary not found"):
            gs.PsqlClient(psql="psql")._resolve_psql()
        monkeypatch.setattr(gs.shutil, "which", lambda name: "/usr/bin/psql")
        assert gs.PsqlClient(psql="psql")._resolve_psql() == "/usr/bin/psql"

    def test_psql_client_execute_query_json_and_query_text(self, monkeypatch) -> None:
        client = gs.PsqlClient(psql="/path/does/not/matter", timeout=5, role="analytics_role")
        monkeypatch.setattr(gs.PsqlClient, "_resolve_psql", lambda self: "psql")
        captured: dict[str, object] = {}

        def fake_run(command, **kwargs):
            captured.update(command=command, **kwargs)
            return SimpleNamespace(returncode=0, stdout="42\n", stderr="")

        monkeypatch.setattr(gs.subprocess, "run", fake_run)
        output = client.execute("SELECT 1;", read_only=True, single_transaction=True)
        assert output == "42\n"
        assert "--single-transaction" in captured["command"]
        script = captured["input"]
        assert "SET default_transaction_read_only = on;" in script
        assert "SET ROLE analytics_role;" in script
        assert script.endswith("SELECT 1;")
        assert captured["env"]["PGCONNECT_TIMEOUT"] == "10"

        monkeypatch.setattr(
            gs.subprocess,
            "run",
            lambda *a, **k: SimpleNamespace(returncode=0, stdout="[1, 2]", stderr=""),
        )
        assert client.query_json("SELECT 1;") == [1, 2]
        monkeypatch.setattr(
            gs.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout="  ", stderr="")
        )
        assert client.query_json("SELECT 1;") is None
        client_plain = gs.PsqlClient(psql="psql")
        monkeypatch.setattr(
            gs.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout=" ", stderr="")
        )
        assert client_plain.query_text("SELECT 1;") is None
        monkeypatch.setattr(
            gs.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout=" value \n", stderr="")
        )
        assert client_plain.query_text("SELECT 1;") == "value"

        monkeypatch.setattr(
            gs.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout="{bad", stderr="")
        )
        with pytest.raises(gs.GovernanceStoreError, match="invalid JSON"):
            client_plain.query_json("SELECT 1;")

        def timeout(*args, **kwargs):
            raise gs.subprocess.TimeoutExpired(cmd=["psql"], timeout=5)

        monkeypatch.setattr(gs.subprocess, "run", timeout)
        with pytest.raises(gs.GovernanceStoreError, match="timeout"):
            client_plain.execute("SELECT 1;")

        def oserror(*args, **kwargs):
            raise OSError("missing")

        monkeypatch.setattr(gs.subprocess, "run", oserror)
        with pytest.raises(gs.PsqlUnavailable, match="invocation failed"):
            client_plain.execute("SELECT 1;")

        monkeypatch.setattr(
            gs.subprocess,
            "run",
            lambda *a, **k: SimpleNamespace(
                returncode=2, stdout="out", stderr="password=secret postgresql://u:pw@h/db"
            ),
        )
        with pytest.raises(gs.PsqlExecutionError) as excinfo:
            client_plain.execute("SELECT 1;")
        assert excinfo.value.returncode == 2
        assert "secret" not in str(excinfo.value)
        assert "pw" not in str(excinfo.value)

        monkeypatch.setattr(
            gs.subprocess,
            "run",
            lambda *a, **k: SimpleNamespace(returncode=0, stdout=None, stderr=None),
        )
        assert client_plain.execute("SELECT 1;") == ""

    def test_registered_projects_resolve_ids_and_insert_values(self) -> None:
        client = FakePsqlClient(json_handler=lambda sql: ["x2b", "other", 5])
        assert gs.registered_projects(client) == ["x2b", "other"]
        rows_client = FakePsqlClient(
            json_handler=lambda sql: [
                {"project_id": "x2b", "project_key": "X2B"},
                {"project_id": "", "project_key": "EMPTY"},
                "bad",
            ]
        )
        assert gs.registered_project_rows(rows_client) == [
            {"project_id": "x2b", "project_key": "X2B"}
        ]
        assert gs.registered_projects(FakePsqlClient(json_handler=lambda sql: None)) == []
        assert gs.registered_project_rows(FakePsqlClient(json_handler=lambda sql: {})) == []

        model = {
            "summary": {
                "projects": [
                    {"project_id": "x2b"},
                    {"project_id": "X2B"},
                    {"project_id": "KEY"},
                    {"project_id": "MixedCase"},
                    {"project_id": "lkey"},
                    {"project_id": "by-id"},
                    {"project_id": "missing"},
                    "bad",
                ]
            }
        }
        rows = [
            {"project_id": "x2b", "project_key": "X2B"},
            {"project_id": "upper", "project_key": "KEY"},
            {"project_id": "mixedcase", "project_key": "MKEY"},
            {"project_id": "other", "project_key": "LKEY"},
            {"project_id": "by-id", "project_key": ""},
            {"project_id": ""},
            "bad",
        ]
        mapping, unregistered = gs.resolve_project_ids(model, rows)
        assert mapping == {
            "X2B": "x2b",
            "KEY": "upper",
            "MixedCase": "mixedcase",
            "lkey": "other",
        }
        assert unregistered == ["missing"]
        # exact matches produce no mapping entry
        exact_mapping, exact_unregistered = gs.resolve_project_ids(
            {"summary": {"projects": [{"project_id": "by-id"}]}}, rows
        )
        assert exact_mapping == {} and exact_unregistered == []

        values = gs._metric_insert_values(
            "proj",
            {
                "metric_id": "m",
                "value_numeric": 1.5,
                "value_text": None,
                "status": "VALUE",
                "unit": "percent",
                "sample_size": 4,
                "definition": "d",
                "source_sha": "a" * 40,
                "computed_at": "2026-12-24T00:00:00Z",
            },
            None,
        )
        assert values.startswith("('proj', 'm', 1.5, NULL, 'VALUE'")
        assert "::timestamptz" in values
        values_invalid_ts = gs._metric_insert_values(
            "proj",
            {
                "metric_id": "m",
                "value_numeric": None,
                "value_text": "text",
                "status": "UNKNOWN",
                "unit": None,
                "sample_size": True,
                "definition": "d",
                "source_sha": None,
                "computed_at": None,
            },
            "bad-ts",
        )
        assert values_invalid_ts.endswith("now())")
        assert "NULL, 'text'" in values_invalid_ts
        assert ", NULL, 'd', NULL, now())" in values_invalid_ts

    def test_build_ingest_sql_variants(self) -> None:
        model = {"as_of": "2026-12-24T00:00:00Z"}
        rows = [
            {"project_id": "p1", "metric_id": "governance_b", "value_numeric": 1, "status": "VALUE", "definition": "d"},
            {"project_id": "p1", "metric_id": "governance_a", "value_numeric": 2, "status": "VALUE", "definition": "d"},
            {"project_id": "p2", "metric_id": "governance_c", "value_numeric": None, "status": "UNKNOWN", "definition": "d"},
        ]
        sql = gs._build_ingest_sql(
            model, digest="d" * 64, status="PARTIAL",
            payload={"model": model}, metric_rows=rows, model_projects=["p1", "p2"], computed_at=None,
        )
        assert "INSERT INTO analytics.projection_state" in sql
        assert "INSERT INTO analytics.project_metrics" in sql
        assert sql.count("DELETE FROM analytics.project_metrics") == 3
        assert "ARRAY['governance_a', 'governance_b']" in sql
        assert "ARRAY['p1', 'p2']" in sql
        assert "::timestamptz" in sql

        no_metrics = gs._build_ingest_sql(
            model, digest="d" * 64, status="UNKNOWN",
            payload={"model": model}, metric_rows=[], model_projects=[], computed_at=None,
        )
        assert "INSERT INTO analytics.project_metrics" not in no_metrics
        assert "WHERE metric_id LIKE 'governance\\_%' ESCAPE '\\';" in no_metrics

        bad_ts_model = {"as_of": "bad"}
        bad_ts = gs._build_ingest_sql(
            bad_ts_model, digest="d" * 64, status="OK",
            payload={"model": bad_ts_model}, metric_rows=[], model_projects=["p"], computed_at=None,
        )
        assert "now()" in bad_ts

    def test_ingest_load_model_and_read_helpers(self, tmp_path) -> None:
        model = _store_model()
        digest = gs.model_digest(model)
        mapping = {"X2B": "x2b"}
        metric_rows = gs.project_metric_rows(
            model, {"x2b"}, project_id_map=mapping, computed_at=model["as_of"]
        )
        registered_rows = [{"project_id": "x2b", "project_key": "X2B", "name": "X2B", "status": "ACTIVE"}]

        def json_handler(sql):
            if "row_to_json" in sql:
                return registered_rows
            return None

        client = FakePsqlClient(json_handler=json_handler)
        result = gs.ingest_read_model(client, model)
        assert result["status"] == "PASS"
        assert result["operation"] == "ingest"
        assert result["model_digest"] == digest
        assert result["registered_projects"] == ["x2b"]
        assert result["project_id_mapping"] == mapping
        assert result["metrics_upserted"] == len(metric_rows)
        assert client.executed and client.executed[0][1] == {"single_transaction": True}
        sql = client.executed[0][0]
        assert "INSERT INTO analytics.projection_state" in sql
        assert "INSERT INTO analytics.project_metrics" in sql

        with pytest.raises(ValueError, match="invalid governance telemetry model"):
            gs.ingest_read_model(client, {"schema": "wrong"})
        with pytest.raises(ValueError, match="model must be a JSON object"):
            gs.ingest_read_model(client, "not-a-model")  # type: ignore[arg-type]

        model_file = tmp_path / "model.json"
        model_file.write_text(json.dumps(model), encoding="utf-8")
        assert gs.load_model_file(model_file) == model
        with pytest.raises(ValueError, match="cannot read model file"):
            gs.load_model_file(tmp_path / "missing.json")
        bad_json = tmp_path / "bad.json"
        bad_json.write_text("{broken", encoding="utf-8")
        with pytest.raises(ValueError, match="not valid JSON"):
            gs.load_model_file(bad_json)
        list_json = tmp_path / "list.json"
        list_json.write_text("[]", encoding="utf-8")
        with pytest.raises(ValueError, match="root must be a JSON object"):
            gs.load_model_file(list_json)
        file_result = gs.ingest_file(client, model_file)
        assert file_result["status"] == "PASS"

        assert gs._parse_metric_numeric(None, None) is None
        assert gs._parse_metric_numeric("bad", "count") is None
        assert gs._parse_metric_numeric("12.5", "percent") == 12.5
        assert gs._parse_metric_numeric("12", "count") == 12
        assert gs._parse_metric_numeric("12.5", "count") == 12.5

    def test_read_projection_summary_metrics_and_resolution(self) -> None:
        row = {
            "projector_name": gs.PROJECTOR_NAME,
            "watermark_at": OBSERVED,
            "last_event_id": "d" * 64,
            "status": "OK",
            "updated_at": OBSERVED,
            "source_status": {
                "model_digest": "d" * 64,
                "provenance": {"model_digest": "d" * 64},
                "model": {"schema": gs.SCHEMA},
            },
        }
        client = FakePsqlClient(json_handler=lambda sql: row)
        projection = gs.read_projection(client)
        assert projection is not None
        assert projection["model_digest"] == "d" * 64
        assert projection["model"] == {"schema": gs.SCHEMA}
        assert gs.read_model(client) == {"schema": gs.SCHEMA}

        minimal_client = FakePsqlClient(json_handler=lambda sql: {"projector_name": "x", "source_status": "bad"})
        minimal = gs.read_projection(minimal_client)
        assert minimal is not None
        assert minimal["provenance"] is None and minimal["model"] is None and minimal["model_digest"] is None
        assert gs.read_model(minimal_client) is None
        assert gs.read_projection(FakePsqlClient(json_handler=lambda sql: [])) is None
        model_non_dict = FakePsqlClient(
            json_handler=lambda sql: {"source_status": {"model": []}}
        )
        assert gs.read_model(model_non_dict) is None

        summary_client = FakePsqlClient(json_handler=lambda sql: {"x": 1})
        assert gs.read_summary(summary_client) == {"x": 1}
        assert summary_client.json_queries[0].startswith("SELECT COALESCE((SELECT source_status")
        assert gs.read_summary(FakePsqlClient(json_handler=lambda sql: [])) is None
        scoped = FakePsqlClient(json_handler=lambda sql: {"project_id": "X2B"})
        assert gs.read_summary(scoped, "X'2B") == {"project_id": "X2B"}
        assert "lower('X''2B')" in scoped.json_queries[0]
        assert gs.read_summary(FakePsqlClient(json_handler=lambda sql: None), "x") is None

        resolve_client = FakePsqlClient(text_handler=lambda sql: "x2b")
        assert gs._resolve_project_id_for_read(resolve_client, "X2B") == "x2b"
        assert "project_id_mapping" in resolve_client.text_queries[0]
        assert gs._resolve_project_id_for_read(FakePsqlClient(text_handler=lambda sql: ""), "X2B") == "X2B"
        assert gs._resolve_project_id_for_read(FakePsqlClient(text_handler=lambda sql: None), "X2B") == "X2B"

        rows = [
            {
                "project_id": "x2b",
                "metric_id": "governance_entity_canon_refs",
                "value_numeric": "12",
                "value_text": None,
                "status": "VALUE",
                "unit": "records",
                "sample_size": 12,
                "definition": "d",
                "source_sha": None,
                "computed_at": OBSERVED,
            },
            {
                "project_id": "x2b",
                "metric_id": "governance_coverage_lines_percent",
                "value_numeric": "70.5",
                "value_text": None,
                "status": "VALUE",
                "unit": "percent",
                "sample_size": None,
                "definition": "d",
                "source_sha": None,
                "computed_at": OBSERVED,
            },
            "bad",
        ]
        metrics_client = FakePsqlClient(
            text_handler=lambda sql: "x2b",
            json_handler=lambda sql: rows,
        )
        normalized = gs.read_project_metrics(metrics_client, "X2B")
        assert [item["metric_id"] for item in normalized] == [
            "governance_entity_canon_refs", "governance_coverage_lines_percent"
        ]
        assert normalized[0]["value_numeric"] == 12
        assert normalized[1]["value_numeric"] == 70.5
        sql = metrics_client.json_queries[0]
        assert "project_id = 'x2b'" in sql
        assert "LIKE 'governance\\_%'" in sql

        no_prefix_client = FakePsqlClient(
            text_handler=lambda sql: "x2b", json_handler=lambda sql: {}
        )
        assert gs.read_project_metrics(no_prefix_client, "x", metric_prefix=None) == []
        assert "LIKE" not in no_prefix_client.json_queries[0]
        assert gs.read_project_metrics(no_prefix_client, "x", metric_prefix="a%b_c\\") == []
        assert "LIKE 'a\\%b\\_c\\\\%'" in no_prefix_client.json_queries[-1]

        model = _store_model()
        expected = gs.expected_metric_rows_for(
            model, {"x2b"}, project_id_map={"X2B": "x2b"}, computed_at=model["as_of"]
        )
        assert expected == sorted(expected, key=lambda item: (item["project_id"], item["metric_id"]))
        assert all(
            set(item) == {
                "project_id", "metric_id", "value_numeric", "value_text", "status",
                "unit", "sample_size", "definition", "source_sha", "computed_at",
            }
            for item in expected
        )

    def test_verify_read_model_consistency_variants(self) -> None:
        model = _store_model()
        digest = gs.model_digest(model)
        mapping = {"X2B": "x2b"}
        expected_rows = gs.expected_metric_rows_for(
            model, {"x2b"}, project_id_map=mapping, computed_at=model["as_of"]
        )
        provenance = gs.build_provenance(
            model,
            digest=digest,
            registered_projects=["x2b"],
            unregistered_projects=[],
            metric_ids=[row["metric_id"] for row in expected_rows],
            project_id_mapping=mapping,
        )
        raw_row = {
            "projector_name": gs.PROJECTOR_NAME,
            "watermark_at": model["as_of"],
            "last_event_id": digest,
            "status": "PARTIAL",
            "updated_at": model["as_of"],
            "source_status": {
                "model_digest": digest,
                "provenance": provenance,
                "model": model,
            },
        }
        registered_rows = [{"project_id": "x2b", "project_key": "X2B", "name": "X2B", "status": "ACTIVE"}]
        state = {"raw": raw_row, "registered": registered_rows, "observed_ids": ["x2b"]}

        def json_handler(sql):
            if "json_build_object" in sql:
                return state["raw"]
            if "json_agg(row_to_json(m)" in sql:
                # parse project_id literal
                marker = "project_id = '"
                project_id = sql.split(marker, 1)[1].split("'", 1)[0] if marker in sql else ""
                rows = []
                for row in expected_rows:
                    if row["project_id"] != project_id:
                        continue
                    item = dict(row)
                    item["value_numeric"] = (
                        None if row["value_numeric"] is None else str(row["value_numeric"])
                    )
                    rows.append(item)
                return rows
            if "row_to_json" in sql:
                return state["registered"]
            if "DISTINCT project_id" in sql:
                return state["observed_ids"]
            return None

        client = FakePsqlClient(
            json_handler=json_handler,
            text_handler=lambda sql: "x2b",
        )
        consistent = gs.verify_read_model_consistency(client)
        assert consistent["status"] == "PASS"
        assert consistent["model_digest"] == digest
        assert consistent["digest_matches"] is True
        assert consistent["provenance_matches"] is True
        assert consistent["model_valid"] is True
        assert consistent["projects_checked"] == ["x2b"]
        assert consistent["metrics_expected"] == len(expected_rows)
        assert consistent["metrics_observed"] == len(expected_rows)
        assert consistent["missing_metrics"] == []

        # No persisted projection.
        no_projection = gs.verify_read_model_consistency(
            FakePsqlClient(json_handler=lambda sql: None)
        )
        assert no_projection == {
            "status": "NOT_RUN",
            "reason": "no governance_telemetry projection persisted",
        }

        # Persisted model missing.
        missing_model = gs.verify_read_model_consistency(
            FakePsqlClient(json_handler=lambda sql: {"source_status": {"model": []}})
        )
        assert missing_model["status"] == "FAIL"
        assert "persisted model missing" in missing_model["errors"][0]

        # Invalid model, digest mismatch, provenance mismatch, non-list observed ids,
        # missing stored mapping fallback, and metric mismatches.
        bad_raw = copy.deepcopy(raw_row)
        bad_model = copy.deepcopy(model)
        bad_model["schema"] = "wrong"
        bad_raw["source_status"]["model"] = bad_model
        bad_raw["last_event_id"] = "e" * 64
        bad_raw["source_status"]["provenance"] = None
        state = {
            "raw": bad_raw,
            "registered": {"not": "a list"},
            "observed_ids": "not-a-list",
        }
        # no registered projects -> means expected rows empty; observed metric mismatch via observed ids
        state["observed_ids"] = ["x2b"]
        # Provide observed row with missing/unexpected/mismatched metrics
        bad_expected = expected_rows
        state_rows = []
        for index, row in enumerate(bad_expected):
            if index == 0:
                continue  # missing metric
            item = dict(row)
            item["value_numeric"] = None if row["value_numeric"] is None else str(row["value_numeric"])
            if index == 1:
                item["definition"] = "tampered"
            state_rows.append(item)
        state_rows.append(
            {
                "project_id": "x2b",
                "metric_id": "governance_unexpected",
                "value_numeric": "1",
                "value_text": None,
                "status": "VALUE",
                "unit": "records",
                "sample_size": 1,
                "definition": "d",
                "source_sha": None,
                "computed_at": model["as_of"],
            }
        )

        def bad_handler(sql):
            if "json_build_object" in sql:
                return bad_raw
            if "json_agg(row_to_json(m)" in sql:
                return state_rows
            if "row_to_json" in sql:
                return registered_rows
            if "DISTINCT project_id" in sql:
                return ["x2b"]
            return None

        bad = gs.verify_read_model_consistency(
            FakePsqlClient(json_handler=bad_handler, text_handler=lambda sql: "x2b")
        )
        assert bad["status"] == "FAIL"
        assert bad["digest_matches"] is False
        assert bad["provenance_matches"] is False
        assert bad["model_valid"] is False
        assert len(bad["missing_metrics"]) == 1
        assert len(bad["mismatched_metrics"]) == 1
        assert len(bad["unexpected_metrics"]) == 1
        assert any("metric projection inconsistency" in e for e in bad["errors"])
        assert any("provenance missing or digest differs" in e for e in bad["errors"])

        # Stored mapping path and non-list observed ids branch.
        stored_raw = copy.deepcopy(raw_row)
        stored_raw["source_status"]["provenance"]["project_id_mapping"] = mapping
        def mapped_handler(sql):
            if "json_build_object" in sql:
                return stored_raw
            if "json_agg(row_to_json(m)" in sql:
                return []
            if "row_to_json" in sql:
                return registered_rows
            if "DISTINCT" in sql:
                return "bad"
            return []

        mapped = gs.verify_read_model_consistency(
            FakePsqlClient(json_handler=mapped_handler, text_handler=lambda sql: "x2b")
        )
        assert mapped["status"] == "FAIL"  # missing expected metrics because read rows []
        assert mapped["provenance_matches"] is True

    def test_cli_parser_emit_and_main_paths(self, tmp_path, monkeypatch, capsys) -> None:
        parser = gs._build_parser()
        args = parser.parse_args(
            [
                "ingest", "model.json", "--host", "h", "--port", "5432", "--user", "u",
                "--dbname", "d", "--dsn", None or "", "--role", "analytics_role",
                "--psql", "psql", "--timeout", "7", "--json",
            ]
        )
        assert args.command == "ingest" and args.port == 5432 and args.timeout == 7
        client = gs._client_from_args(
            SimpleNamespace(
                host="h", port=5432, user="u", dbname="d", dsn=None,
                role="analytics_role", psql="psql", timeout=7,
            )
        )
        assert client.host == "h" and client.role == "analytics_role"
        for command in ("show", "summary", "metrics", "verify"):
            extra = ["--project", "X2B"] if command in ("summary", "metrics") else []
            parsed = parser.parse_args([command, *extra, "--json"])
            assert parsed.command == command and parsed.as_json is True

        gs._emit({"a": 1}, as_json=True)
        assert json.loads(capsys.readouterr().out) == {"a": 1}
        gs._emit({"a": 1}, as_json=False)
        assert json.loads(capsys.readouterr().out) == {"a": 1}

        fake_client = FakePsqlClient()
        monkeypatch.setattr(gs, "_client_from_args", lambda args: fake_client)
        monkeypatch.setattr(gs, "ingest_file", lambda client, path: {"ingested": path})
        rc = gs.main(["ingest", "model.json", "--json"])
        assert rc == 0 and json.loads(capsys.readouterr().out) == {"ingested": "model.json"}

        monkeypatch.setattr(gs, "ingest_file", lambda client, path: (_ for _ in ()).throw(ValueError("bad model password=secret")))
        rc = gs.main(["ingest", "model.json"])
        assert rc == 1
        err = capsys.readouterr().err
        assert "bad model" in err and "secret" not in err

        monkeypatch.setattr(
            gs, "ingest_file", lambda client, path: (_ for _ in ()).throw(gs.PsqlUnavailable("psql not found"))
        )
        rc = gs.main(["ingest", "model.json"])
        assert rc == 2 and "NOT_RUN" in capsys.readouterr().err

        monkeypatch.setattr(gs, "read_projection", lambda client: {"model": 1})
        rc = gs.main(["show", "--json"])
        payload = json.loads(capsys.readouterr().out)
        assert rc == 0 and payload["status"] == "FOUND"
        monkeypatch.setattr(gs, "read_projection", lambda client: None)
        rc = gs.main(["show"])
        assert rc == 2 and json.loads(capsys.readouterr().out)["status"] == "NOT_RUN"

        monkeypatch.setattr(gs, "read_summary", lambda client, project: {"summary": project})
        rc = gs.main(["summary", "--project", "X2B", "--json"])
        payload = json.loads(capsys.readouterr().out)
        assert rc == 0 and payload["summary"] == {"summary": "X2B"}
        monkeypatch.setattr(gs, "read_summary", lambda client, project: None)
        rc = gs.main(["summary"])
        assert rc == 2
        capsys.readouterr()

        monkeypatch.setattr(gs, "read_project_metrics", lambda client, project: [{"metric": "m"}])
        rc = gs.main(["metrics", "--project", "X2B", "--json"])
        payload = json.loads(capsys.readouterr().out)
        assert rc == 0 and payload["status"] == "PASS" and payload["project_id"] == "X2B"

        monkeypatch.setattr(gs, "verify_read_model_consistency", lambda client: {"status": "PASS"})
        rc = gs.main(["verify", "--json"])
        assert rc == 0 and json.loads(capsys.readouterr().out)["status"] == "PASS"
        monkeypatch.setattr(gs, "verify_read_model_consistency", lambda client: {"status": "FAIL"})
        rc = gs.main(["verify"])
        assert rc == 1

        monkeypatch.setattr(
            gs, "verify_read_model_consistency", lambda client: (_ for _ in ()).throw(gs.GovernanceStoreError("store broken"))
        )
        rc = gs.main(["verify"])
        assert rc == 1 and "FAIL" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# release_bom
# ---------------------------------------------------------------------------

from tools import release_bom as rb  # noqa: E402

_BOM_FIXTURES = ROOT / "tests" / "fixtures" / "release_bom"


def _draft_bom() -> dict[str, object]:
    return json.loads((_BOM_FIXTURES / "draft_bom.json").read_text(encoding="utf-8"))


def _rc_bom() -> dict[str, object]:
    return json.loads((_BOM_FIXTURES / "release_candidate_bom.json").read_text(encoding="utf-8"))


def _bom_codes(receipt: dict[str, object]) -> set[str]:
    return {finding["code"] for finding in receipt["findings"]}


class TestReleaseBomHelpersAndLoading:
    def test_normalize_and_duplicate_parsers_and_yaml(self, monkeypatch) -> None:
        assert rb._normalize_observed_at(OBSERVED) == OBSERVED
        assert rb._normalize_observed_at(None).endswith("Z")
        with pytest.raises(ValueError):
            rb._normalize_observed_at("bad")
        with pytest.raises(ValueError):
            rb._normalize_observed_at(123)

        data, duplicates = rb._parse_json_with_duplicates('{"a":1,"a":2,"b":{"c":1,"c":2}}')
        assert data == {"a": 2, "b": {"c": 2}}
        assert set(duplicates) == {"a", "c"}

        load_bom = rb.load_bom_text('{"a": 1, "a": 2}', suffix=".json")
        assert load_bom.format == "json"
        assert load_bom.duplicate_keys == ("a",)
        assert len(load_bom.raw_sha256) == 64
        json_fallback = rb.load_bom_text('{"a": 1}', suffix=".yaml")
        assert json_fallback.format == "json"
        assert rb.load_bom_text('{"a": 1}', suffix=None).format == "json"

        with pytest.raises(rb.BomInputError) as excinfo:
            rb.load_bom_text("{broken", suffix=".json")
        assert excinfo.value.code == "JSON_PARSE_ERROR"
        assert "line 1 column 2" in excinfo.value.message
        with pytest.raises(rb.BomInputError) as excinfo:
            rb.load_bom_text("", suffix=".json")
        assert excinfo.value.code == "JSON_PARSE_ERROR"

        pytest.importorskip("yaml")
        yaml_loaded = rb.load_bom_text("schema_version: x\nitems:\n  - a: 1\n", suffix=".yml")
        assert yaml_loaded.format == "yaml"
        assert yaml_loaded.data["schema_version"] == "x"
        dup_yaml = rb.load_bom_text("a: 1\na: 2\n", suffix=".yaml")
        assert dup_yaml.duplicate_keys == ("a",)
        with pytest.raises(rb.BomInputError) as excinfo:
            rb.load_bom_text("[unclosed\n", suffix=".yaml")
        assert excinfo.value.code == "YAML_PARSE_ERROR"

        # YAML unavailable raises a BomInputError with the dedicated code.
        monkeypatch.setitem(__import__("sys").modules, "yaml", None)
        with pytest.raises(rb.BomInputError) as excinfo:
            rb.load_bom_text("a: 1\n", suffix=".yaml")
        assert excinfo.value.code == "YAML_UNAVAILABLE"

    def test_load_bom_file_errors_and_success(self, tmp_path) -> None:
        with pytest.raises(rb.BomInputError) as excinfo:
            rb.load_bom_file(tmp_path / "missing.json")
        assert excinfo.value.code == "INPUT_FILE_ERROR"
        bad_utf8 = tmp_path / "bad.json"
        bad_utf8.write_bytes(b"\xff\xfe")
        with pytest.raises(rb.BomInputError) as excinfo:
            rb.load_bom_file(bad_utf8)
        assert excinfo.value.code == "INPUT_ENCODING_ERROR"
        good = tmp_path / "good.json"
        good.write_text('{"schema_version": "x"}', encoding="utf-8")
        loaded = rb.load_bom_file(good)
        assert loaded.data == {"schema_version": "x"}
        assert loaded.format == "json"

    def test_git_helpers_and_run_git(self, tmp_path, monkeypatch) -> None:
        captured: dict[str, object] = {}

        def fake_run(cmd, **kwargs):
            captured.update(cmd=cmd, **kwargs)
            return SimpleNamespace(returncode=0, stdout="out\n", stderr="")

        monkeypatch.setattr(rb.subprocess, "run", fake_run)
        proc = rb._run_git(["status"], cwd=tmp_path, timeout=5, extra_env={"X": "1"})
        assert proc.stdout == "out\n"
        assert captured["cmd"] == ["git", "-C", str(tmp_path), "status"]
        assert captured["env"]["GIT_TERMINAL_PROMPT"] == "0"
        assert captured["env"]["X"] == "1"
        assert captured["timeout"] == 5
        rb._run_git(["status"])

        for helper, kwargs in (
            (rb.git_head, {}),
            (rb.git_branch, {}),
            (rb.git_status_porcelain, {}),
            (rb.git_commits_for_path, {"rel_path": "x"}),
        ):
            monkeypatch.setattr(rb, "_run_git", lambda *a, **k: (_ for _ in ()).throw(OSError("no git")))
            result = helper(tmp_path, kwargs["rel_path"]) if kwargs else helper(tmp_path)
            assert result == ([] if kwargs else None)
        monkeypatch.setattr(
            rb, "_run_git", lambda *a, **k: (_ for _ in ()).throw(rb.subprocess.SubprocessError("bad"))
        )
        assert rb.git_head(tmp_path) is None
        assert rb.git_branch(tmp_path) is None
        assert rb.git_status_porcelain(tmp_path) is None
        assert rb.git_commits_for_path(tmp_path, "x") == []

        monkeypatch.setattr(rb, "_run_git", lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr=""))
        assert rb.git_head(tmp_path) is None
        assert rb.git_branch(tmp_path) is None
        assert rb.git_status_porcelain(tmp_path) is None
        assert rb.git_commits_for_path(tmp_path, "x") == []
        assert rb._git_subjects_for_path(tmp_path, "x") == []

        monkeypatch.setattr(rb, "_run_git", lambda *a, **k: SimpleNamespace(returncode=0, stdout="not-a-sha\n", stderr=""))
        assert rb.git_head(tmp_path) is None
        monkeypatch.setattr(rb, "_run_git", lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr=""))
        assert rb.git_branch(tmp_path) is None
        assert rb.git_status_porcelain(tmp_path) == ""
        assert rb.git_commits_for_path(tmp_path, "x") == []
        assert rb._git_subjects_for_path(tmp_path, "x") == []
        monkeypatch.setattr(
            rb,
            "_run_git",
            lambda *a, **k: SimpleNamespace(returncode=0, stdout=SHA_A + "\n", stderr=""),
        )
        assert rb.git_head(tmp_path) == SHA_A
        monkeypatch.setattr(
            rb,
            "_run_git",
            lambda *a, **k: SimpleNamespace(returncode=0, stdout="main\n", stderr=""),
        )
        assert rb.git_branch(tmp_path) == "main"
        monkeypatch.setattr(
            rb,
            "_run_git",
            lambda *a, **k: SimpleNamespace(returncode=0, stdout=" M x\n", stderr=""),
        )
        assert rb.git_status_porcelain(tmp_path) == " M x\n"
        monkeypatch.setattr(
            rb,
            "_run_git",
            lambda *a, **k: SimpleNamespace(
                returncode=0, stdout=f"{SHA_A}\nbad\n{SHA_B}\n", stderr=""
            ),
        )
        assert rb.git_commits_for_path(tmp_path, "x") == [SHA_A, SHA_B]
        assert rb._git_subjects_for_path(tmp_path, "x") == [SHA_A, "bad", SHA_B]

        monkeypatch.setattr(rb, "_run_git", lambda *a, **k: SimpleNamespace(returncode=0, stdout="s1\n\ns2\n", stderr=""))
        assert rb._git_subjects_for_path(tmp_path, "x") == ["s1", "s2"]

    def test_findings_and_small_predicates(self) -> None:
        findings = rb._Findings()
        findings.add("Z", "WARN", "msg", component="c", field="f")
        findings.add("A", "ERROR", "err", component="b")
        findings.add("B", "ERROR", "err2", component="a", field="x")
        findings.add("A", "ERROR", "err", component="b")
        findings.add("INFO", "INFO", "info")
        ordered = findings.all()
        assert len(ordered) == 4
        assert [item["code"] for item in ordered] == ["B", "A", "Z", "INFO"]
        assert findings.has_errors() is True
        assert findings.has_input_errors() is False
        findings.add("INVALID_SOURCE_SHA", "ERROR", "bad sha")
        assert findings.has_input_errors() is True
        plain = rb._Findings()
        plain.add("WARN_ONLY", "WARN", "w")
        assert plain.has_errors() is False

        assert rb._normalize_mode("release-candidate") == "release_candidate"
        assert rb._normalize_mode("rc") == "release_candidate"
        assert rb._normalize_mode("draft") == "draft"
        assert rb._normalize_mode("release_candidate") == "release_candidate"
        if rb.MODE_ALIASES:
            alias, expected = next(iter(rb.MODE_ALIASES.items()))
            assert rb._normalize_mode(alias) == expected
        with pytest.raises(ValueError, match="unsupported mode"):
            rb._normalize_mode("bogus")
        assert rb._is_nonempty_str("x")
        assert not rb._is_nonempty_str(" ")
        assert not rb._is_nonempty_str(1)
        assert rb._is_int(1) and not rb._is_int(True)
        for bad in ("", None, 5, "/abs", "a\\b", "a//b", "a/./b", "x" * 256, "a b"):
            assert rb._is_safe_artifact_file(bad) is False
        assert rb._is_safe_artifact_file("dir/core.tar.gz")
        assert rb._semver_supported("1.0.0")
        assert not rb._semver_supported("not-a-version")
        assert rb._canonical_artifact_candidates("core")[0] == "core.tar.gz"
        assert rb._canonical_artifact_candidates("core")[-1] == "core"
        assert rb._find_cycles({"a": ["b"], "b": ["a"], "c": []}) == [("a", "b")]
        assert rb._empty_evidence()["artifact_verification"] == "NOT_RUN"

    def test_validate_bom_defensive_error_matrix(self, tmp_path, monkeypatch) -> None:
        draft = _draft_bom()
        rc = _rc_bom()
        base = dict(source_sha=SHA_A, observed_at=OBSERVED)

        receipt = rb.validate_bom(["not-a-dict"], "draft", **base)
        assert receipt["status"] == "FAIL"
        assert "INVALID_BOM" in _bom_codes(receipt)

        monkeypatch.setattr(rb, "git_head", lambda root: SHA_A)
        receipt_bad_sha = rb.validate_bom(draft, "draft", source_sha="bad", repo_root=tmp_path, observed_at=OBSERVED)
        assert "INVALID_SOURCE_SHA" in _bom_codes(receipt_bad_sha)
        assert receipt_bad_sha["source_sha"] == SHA_A
        assert receipt_bad_sha["source_sha_origin"] == "git_head"
        receipt_mismatch = rb.validate_bom(draft, "draft", source_sha=SHA_B, repo_root=tmp_path, observed_at=OBSERVED)
        assert "SOURCE_SHA_MISMATCH" in _bom_codes(receipt_mismatch)
        receipt_git_head = rb.validate_bom(draft, "draft", repo_root=tmp_path, observed_at=OBSERVED)
        assert receipt_git_head["source_sha"] == SHA_A
        assert receipt_git_head["source_sha_origin"] == "git_head"

        receipt_dups = rb.validate_bom(draft, "draft", duplicate_keys=["core", "other"], **base)
        assert {"DUPLICATE_COMPONENT", "DUPLICATE_KEY"} <= _bom_codes(receipt_dups)

        empty_receipt = rb.validate_bom({}, "draft", **base)
        assert {
            "MISSING_FIELD", "UNSUPPORTED_SCHEMA_VERSION", "INVALID_RELEASE_ID",
            "INVALID_COMPONENTS", "INVALID_COMPATIBILITY", "INVALID_ACCEPTANCE",
        } <= _bom_codes(empty_receipt)

        bad_component = copy.deepcopy(draft)
        bad_component["components"]["core"] = "not-an-object"
        assert "INVALID_COMPONENT" in _bom_codes(rb.validate_bom(bad_component, "draft", **base))
        extra_component = copy.deepcopy(draft)
        extra_component["components"]["core"]["extra"] = 1
        assert "UNKNOWN_FIELD" in _bom_codes(rb.validate_bom(extra_component, "draft", **base))
        missing_component_field = copy.deepcopy(draft)
        del missing_component_field["components"]["core"]["version"]
        assert "MISSING_FIELD" in _bom_codes(rb.validate_bom(missing_component_field, "draft", **base))

        null_deps = copy.deepcopy(draft)
        null_deps["components"]["core"]["dependencies"] = None
        assert "INVALID_DEPENDENCIES" in _bom_codes(rb.validate_bom(null_deps, "draft", **base))
        list_deps = copy.deepcopy(draft)
        list_deps["components"]["core"]["dependencies"] = []
        assert "INVALID_DEPENDENCIES" in _bom_codes(rb.validate_bom(list_deps, "draft", **base))
        unknown_dep = copy.deepcopy(draft)
        unknown_dep["components"]["core"]["dependencies"] = {"ghost": "==1.0.0"}
        assert "UNKNOWN_COMPONENT" in _bom_codes(rb.validate_bom(unknown_dep, "draft", **base))

        rc_missing_fields = copy.deepcopy(rc)
        for key in ("version", "git_sha", "artifact_digest"):
            del rc_missing_fields["components"]["core"][key]
        codes = _bom_codes(rb.validate_bom(rc_missing_fields, "release_candidate", **base))
        assert {"MISSING_VERSION", "MISSING_GIT_SHA", "MISSING_ARTIFACT_DIGEST"} <= codes

        compat_non_dict = copy.deepcopy(draft)
        compat_non_dict["compatibility"] = "bad"
        assert "INVALID_COMPATIBILITY" in _bom_codes(rb.validate_bom(compat_non_dict, "draft", **base))
        compat_unknown = copy.deepcopy(draft)
        compat_unknown["compatibility"]["extra"] = 1
        assert "UNKNOWN_FIELD" in _bom_codes(rb.validate_bom(compat_unknown, "draft", **base))
        compat_missing = copy.deepcopy(draft)
        del compat_missing["compatibility"]["contract_version"]
        del compat_missing["compatibility"]["database_revision"]
        del compat_missing["compatibility"]["integration_receipt"]
        assert "MISSING_FIELD" in _bom_codes(rb.validate_bom(compat_missing, "draft", **base))
        compat_bad_version = copy.deepcopy(draft)
        compat_bad_version["compatibility"]["contract_version"] = "bad"
        assert "INVALID_CONTRACT_VERSION" in _bom_codes(rb.validate_bom(compat_bad_version, "draft", **base))

        rc_missing_compat = copy.deepcopy(rc)
        rc_missing_compat["compatibility"]["contract_version"] = None
        rc_missing_compat["compatibility"]["database_revision"] = None
        rc_missing_compat["compatibility"]["integration_receipt"] = None
        rc_missing_compat["candidate_sha"] = None
        codes = _bom_codes(rb.validate_bom(rc_missing_compat, "release_candidate", **base))
        assert {
            "MISSING_CONTRACT_VERSION", "MISSING_DATABASE_REVISION",
            "MISSING_INTEGRATION_RECEIPT", "MISSING_CANDIDATE_SHA",
        } <= codes

        receipt_non_dict = copy.deepcopy(draft)
        receipt_non_dict["compatibility"]["integration_receipt"] = "bad"
        assert "INVALID_INTEGRATION_RECEIPT" in _bom_codes(rb.validate_bom(receipt_non_dict, "draft", **base))

        def receipt_mut(**overrides):
            payload = copy.deepcopy(draft)
            payload["compatibility"]["integration_receipt"] = {
                **(payload["compatibility"].get("integration_receipt") or {}),
                **overrides,
            }
            if "integration_receipt" not in payload["compatibility"]:
                payload["compatibility"]["integration_receipt"] = overrides
            return payload

        receipt_unknown = copy.deepcopy(draft)
        receipt_unknown["compatibility"]["integration_receipt"] = {"extra": 1, "status": "NOT_RUN"}
        codes = _bom_codes(rb.validate_bom(receipt_unknown, "draft", **base))
        assert "UNKNOWN_FIELD" in codes

        rc_receipt_missing = copy.deepcopy(rc)
        for key in ("receipt_id", "candidate_sha", "component_shas", "status", "evidence_ref"):
            del rc_receipt_missing["compatibility"]["integration_receipt"][key]
        codes = _bom_codes(rb.validate_bom(rc_receipt_missing, "release_candidate", **base))
        assert {"MISSING_FIELD", "MISSING_RECEIPT_ID", "MISSING_INTEGRATION_EVIDENCE"} <= codes
        assert "STALE_INTEGRATION_RECEIPT_SHA" in codes

        invalid_receipt = copy.deepcopy(draft)
        invalid_receipt["compatibility"]["integration_receipt"] = {
            "receipt_id": 5,
            "evidence_ref": 6,
            "status": None,
            "candidate_sha": "bad",
            "component_shas": "bad",
        }
        codes = _bom_codes(rb.validate_bom(invalid_receipt, "draft", **base))
        assert {
            "INVALID_INTEGRATION_RECEIPT", "INVALID_RECEIPT_CANDIDATE_SHA",
            "INVALID_RECEIPT_COMPONENT_SHAS",
        } <= codes
        invalid_status_code = copy.deepcopy(invalid_receipt)
        invalid_status_code["compatibility"]["integration_receipt"]["status"] = "BOGUS"
        assert "INVALID_STATUS" in _bom_codes(
            rb.validate_bom(invalid_status_code, "draft", **base)
        )

        invalid_status = copy.deepcopy(draft)
        invalid_status["compatibility"]["integration_receipt"] = {"status": "BOGUS"}
        assert "INVALID_STATUS" in _bom_codes(rb.validate_bom(invalid_status, "draft", **base))
        draft_pass_status = copy.deepcopy(rc)
        draft_pass_status["compatibility"]["integration_receipt"]["status"] = "PASS"
        draft_pass_status["acceptance"]["status"] = "NOT_RUN"
        assert "DRAFT_STATUS_NOT_ALLOWED" in _bom_codes(rb.validate_bom(draft_pass_status, "draft", **base))

        draft_stale_candidate = copy.deepcopy(draft)
        draft_stale_candidate["candidate_sha"] = SHA_A
        draft_stale_candidate["compatibility"]["integration_receipt"] = {
            "candidate_sha": SHA_B,
            "component_shas": {"core": SHA_B},
        }
        draft_stale_candidate["components"]["core"]["git_sha"] = SHA_A
        codes = _bom_codes(rb.validate_bom(draft_stale_candidate, "draft", **base))
        assert "STALE_INTEGRATION_RECEIPT_SHA" in codes

        rc_bad_component_shas = copy.deepcopy(rc)
        rc_bad_component_shas["compatibility"]["integration_receipt"]["component_shas"] = {
            "core": "bad",
            "ghost": SHA_A,
        }
        codes = _bom_codes(rb.validate_bom(rc_bad_component_shas, "release_candidate", **base))
        assert {"UNKNOWN_COMPONENT", "INVALID_RECEIPT_COMPONENT_SHA"} <= codes

        acceptance_non_dict = copy.deepcopy(draft)
        acceptance_non_dict["acceptance"] = "bad"
        assert "INVALID_ACCEPTANCE" in _bom_codes(rb.validate_bom(acceptance_non_dict, "draft", **base))
        acceptance_extra = copy.deepcopy(draft)
        acceptance_extra["acceptance"]["extra"] = 1
        assert "UNKNOWN_FIELD" in _bom_codes(rb.validate_bom(acceptance_extra, "draft", **base))
        acceptance_missing = copy.deepcopy(draft)
        del acceptance_missing["acceptance"]["status"]
        del acceptance_missing["acceptance"]["evidence_refs"]
        assert "MISSING_FIELD" in _bom_codes(rb.validate_bom(acceptance_missing, "draft", **base))
        acceptance_none = copy.deepcopy(draft)
        acceptance_none["acceptance"]["status"] = None
        assert "INVALID_ACCEPTANCE_STATUS" in _bom_codes(rb.validate_bom(acceptance_none, "draft", **base))
        acceptance_bogus = copy.deepcopy(draft)
        acceptance_bogus["acceptance"]["status"] = "BOGUS"
        assert "INVALID_ACCEPTANCE_STATUS" in _bom_codes(rb.validate_bom(acceptance_bogus, "draft", **base))
        rc_acceptance_none = copy.deepcopy(rc)
        rc_acceptance_none["acceptance"]["status"] = "NOT_RUN"
        assert "ACCEPTANCE_NOT_PASS" in _bom_codes(rb.validate_bom(rc_acceptance_none, "release_candidate", **base))
        rc_acceptance_evidence = copy.deepcopy(rc)
        rc_acceptance_evidence["acceptance"]["evidence_refs"] = None
        assert "MISSING_ACCEPTANCE_EVIDENCE" in _bom_codes(rb.validate_bom(rc_acceptance_evidence, "release_candidate", **base))
        acceptance_bad_refs = copy.deepcopy(draft)
        acceptance_bad_refs["acceptance"]["evidence_refs"] = "not-list"
        assert "INVALID_ACCEPTANCE_EVIDENCE" in _bom_codes(rb.validate_bom(acceptance_bad_refs, "draft", **base))

    def test_validate_bom_artifact_checks_skip_symlink_and_missing_root(self, tmp_path) -> None:
        draft = _draft_bom()
        skipped = rb.validate_bom(
            draft, "draft", source_sha=SHA_A, observed_at=OBSERVED, artifact_root=tmp_path
        )
        assert skipped["evidence"]["artifact_verification"] == "PARTIAL"
        assert all(
            check["status"] == "SKIPPED" for check in skipped["evidence"]["artifact_checks"]
        )

        empty_components = {
            "schema_version": rb.SCHEMA_VERSION,
            "release_id": "r",
            "components": {},
            "compatibility": {
                "contract_version": None,
                "database_revision": None,
                "integration_receipt": None,
            },
            "acceptance": {"status": "NOT_RUN", "evidence_refs": []},
        }
        no_checks = rb.validate_bom(
            empty_components, "draft", source_sha=SHA_A, observed_at=OBSERVED, artifact_root=tmp_path
        )
        assert no_checks["evidence"]["artifact_verification"] == "NOT_RUN"
        assert no_checks["evidence"]["artifact_checks"] == []

        artifacts = tmp_path / "artifacts"
        artifacts.mkdir()
        outside = tmp_path / "outside.bin"
        outside.write_bytes(b"outside")
        (artifacts / "core.tar.gz").symlink_to(outside)
        payload = copy.deepcopy(draft)
        payload["components"]["core"] = {
            "version": None,
            "git_sha": None,
            "artifact_digest": "sha256:" + "1" * 64,
            "artifact_file": "core.tar.gz",
            "dependencies": {},
        }
        receipt = rb.validate_bom(
            payload, "draft", source_sha=SHA_A, observed_at=OBSERVED, artifact_root=artifacts
        )
        assert "ARTIFACT_MISSING" in _bom_codes(receipt)
        core_check = next(
            check for check in receipt["evidence"]["artifact_checks"] if check["component"] == "core"
        )
        assert core_check["status"] == "MISSING"

        # Draft mode with artifact_root missing root path does not add missing error
        # warning unless release candidate; missing root still yields MISSING.
        missing_root = tmp_path / "no-root"
        receipt_missing_root = rb.validate_bom(
            payload, "draft", source_sha=SHA_A, observed_at=OBSERVED, artifact_root=missing_root
        )
        core_root_check = next(
            check for check in receipt_missing_root["evidence"]["artifact_checks"]
            if check["component"] == "core"
        )
        assert core_root_check["reason"] == "artifact_root_missing"

    def test_build_extraction_plan_errors_and_mutation(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(rb, "git_head", lambda root: None)
        with pytest.raises(rb.BomInputError) as excinfo:
            rb.build_extraction_plan(tmp_path, observed_at=OBSERVED)
        assert excinfo.value.code == "SOURCE_NOT_GIT_REPO"

        calls = {"head": 0}
        monkeypatch.setattr(rb, "git_head", lambda root: (calls.__setitem__("head", calls["head"] + 1), SHA_A)[1] if calls["head"] == 0 else SHA_B)
        monkeypatch.setattr(rb, "git_branch", lambda root: "main")
        monkeypatch.setattr(rb, "git_status_porcelain", lambda root: "")
        monkeypatch.setattr(rb, "git_commits_for_path", lambda root, path: [SHA_A])
        with pytest.raises(rb.BomInputError) as excinfo:
            rb.build_extraction_plan(tmp_path, observed_at=OBSERVED)
        assert excinfo.value.code == "SOURCE_MUTATED"

    def test_extract_candidate_validation_and_error_branches(self, tmp_path, monkeypatch) -> None:
        target = tmp_path / "target"
        orig_commits_for_path = rb.git_commits_for_path
        orig_subjects_for_path = rb._git_subjects_for_path
        for bad_path in ("", "/abs", "../parent", "a\\b"):
            receipt = rb.extract_candidate(
                tmp_path, bad_path, target, repo_name="x", observed_at=OBSERVED
            )
            assert receipt["status"] == "NOT_RUN"
            assert receipt["reason"] == "INVALID_SOURCE_PATH"

        monkeypatch.setattr(rb, "git_head", lambda root: None)
        receipt = rb.extract_candidate(tmp_path, "pkg", target, repo_name="x", observed_at=OBSERVED)
        assert receipt["reason"] == "SOURCE_NOT_GIT_REPO"

        monkeypatch.setattr(rb, "git_head", lambda root: SHA_A)
        monkeypatch.setattr(rb, "git_branch", lambda root: "main")
        monkeypatch.setattr(rb, "git_status_porcelain", lambda root: "")

        monkeypatch.setattr(rb, "_run_git", lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr=""))
        receipt = rb.extract_candidate(tmp_path, "pkg", target, repo_name="x", observed_at=OBSERVED)
        assert receipt["reason"] == "SOURCE_PATH_NOT_IN_HEAD"

        def probe_ok(*args, **kwargs):
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        monkeypatch.setattr(rb, "_run_git", probe_ok)
        monkeypatch.setattr(rb, "git_commits_for_path", lambda root, path: [])
        receipt = rb.extract_candidate(tmp_path, "pkg", target, repo_name="x", observed_at=OBSERVED)
        assert receipt["reason"] == "NO_COMMITS_TOUCHING_SOURCE_PATH"

        monkeypatch.setattr(rb, "git_commits_for_path", lambda root, path: [SHA_A])
        monkeypatch.setattr(rb, "_git_subjects_for_path", lambda root, path: ["subject"])
        target.mkdir()
        receipt = rb.extract_candidate(tmp_path, "pkg", target, repo_name="x", observed_at=OBSERVED)
        assert receipt["reason"] == "TARGET_ALREADY_EXISTS"
        target.rmdir()

        # target parent is an existing file -> mkdir fails
        blocker = tmp_path / "blocker"
        blocker.write_text("x", encoding="utf-8")
        receipt = rb.extract_candidate(
            tmp_path, "pkg", blocker / "child", repo_name="x", observed_at=OBSERVED
        )
        assert receipt["reason"] == "TARGET_PARENT_UNWRITABLE"

        def clone_timeout(*args, **kwargs):
            if args[0][:1] == ["clone"]:
                raise rb.subprocess.TimeoutExpired(cmd=args[0], timeout=1)
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        monkeypatch.setattr(rb, "_run_git", clone_timeout)
        receipt = rb.extract_candidate(tmp_path, "pkg", target, repo_name="x", observed_at=OBSERVED)
        assert receipt["reason"] == "EXTRACTION_TIMEOUT"
        assert receipt["details"]["stage"] == "clone"

        def clone_oserror(*args, **kwargs):
            if args[0][:1] == ["clone"]:
                raise OSError("no git")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        monkeypatch.setattr(rb, "_run_git", clone_oserror)
        receipt = rb.extract_candidate(tmp_path, "pkg", target, repo_name="x", observed_at=OBSERVED)
        assert receipt["reason"] == "GIT_UNAVAILABLE"

        def clone_fail(*args, **kwargs):
            if args[0][:1] == ["clone"]:
                return SimpleNamespace(returncode=1, stdout="", stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        monkeypatch.setattr(rb, "_run_git", clone_fail)
        receipt = rb.extract_candidate(tmp_path, "pkg", target, repo_name="x", observed_at=OBSERVED)
        assert receipt["reason"] == "CLONE_FAILED"

        def make_runner(clone_creates=True, checkout_rc=0, filter_behavior="ok"):
            def runner(args, **kwargs):
                cwd = str(kwargs.get("cwd") or "")
                if args[:1] == ["clone"]:
                    if clone_creates:
                        target.mkdir(parents=True, exist_ok=True)
                    return SimpleNamespace(returncode=0, stdout="", stderr="")
                if args[:1] == ["checkout"]:
                    return SimpleNamespace(returncode=checkout_rc, stdout="", stderr="")
                if args[:2] == ["remote", "remove"]:
                    return SimpleNamespace(returncode=0, stdout="", stderr="")
                if args[:1] == ["for-each-ref"]:
                    return SimpleNamespace(
                        returncode=0,
                        stdout="refs/heads/candidate/x\nrefs/original/refs/heads/candidate/x\n",
                        stderr="",
                    )
                if args[:1] == ["update-ref"]:
                    return SimpleNamespace(returncode=0, stdout="", stderr="")
                if args[:1] == ["filter-branch"]:
                    if filter_behavior == "timeout":
                        raise rb.subprocess.TimeoutExpired(cmd=args, timeout=1)
                    if filter_behavior == "oserror":
                        raise OSError("no git")
                    if filter_behavior == "fail":
                        return SimpleNamespace(returncode=2, stdout="", stderr="")
                    return SimpleNamespace(returncode=0, stdout="", stderr="")
                if args[:1] == ["rev-parse"]:
                    return SimpleNamespace(returncode=0, stdout=SHA_A + "\n", stderr="")
                if args[:1] == ["log"] and args[:2] == ["log", "--format=%H"]:
                    return SimpleNamespace(returncode=0, stdout=SHA_A + "\n", stderr="")
                if args[:1] == ["log"] and args[:2] == ["log", "--format=%s"]:
                    return SimpleNamespace(returncode=0, stdout="subject\n", stderr="")
                if args[:1] == ["log"] and args[1] == "--all":
                    return SimpleNamespace(returncode=0, stdout=SHA_A + "\n", stderr="")
                if args[:1] == ["ls-tree"]:
                    return SimpleNamespace(returncode=0, stdout="pkg/a.py\n", stderr="")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            return runner

        monkeypatch.setattr(rb, "_run_git", make_runner(checkout_rc=1))
        receipt = rb.extract_candidate(tmp_path, "pkg", target, repo_name="x", observed_at=OBSERVED)
        assert receipt["reason"] == "CANDIDATE_BRANCH_FAILED"
        assert not target.exists()

        monkeypatch.setattr(rb, "_run_git", make_runner(filter_behavior="timeout"))
        receipt = rb.extract_candidate(tmp_path, "pkg", target, repo_name="x", observed_at=OBSERVED)
        assert receipt["reason"] == "EXTRACTION_TIMEOUT"
        assert receipt["details"]["stage"] == "filter_branch"

        monkeypatch.setattr(rb, "_run_git", make_runner(filter_behavior="oserror"))
        receipt = rb.extract_candidate(tmp_path, "pkg", target, repo_name="x", observed_at=OBSERVED)
        assert receipt["reason"] == "GIT_UNAVAILABLE"

        monkeypatch.setattr(rb, "_run_git", make_runner(filter_behavior="fail"))
        receipt = rb.extract_candidate(tmp_path, "pkg", target, repo_name="x", observed_at=OBSERVED)
        assert receipt["reason"] == "EXTRACTION_FAILED"

        # Successful extraction receipt shape
        monkeypatch.setattr(rb, "_run_git", make_runner())
        success = rb.extract_candidate(tmp_path, "pkg/", target, repo_name="x", observed_at=OBSERVED)
        assert success["status"] == "PASS"
        assert success["verdict"] == "EXTRACTION_CANDIDATE_PRESERVED"
        assert success["candidate_head_sha"] == SHA_A
        assert success["history_preserved"] is True
        assert success["source_path"] == "pkg"
        assert success["candidate_branch"] == "candidate/x"

        # Failure reasons: source mutated, counts/messages mismatch, invalid head,
        # and extra ref commits.
        head_state = {"calls": 0}

        def mutated_head(root):
            head_state["calls"] += 1
            return SHA_A if head_state["calls"] == 1 else SHA_B

        monkeypatch.setattr(rb, "git_head", mutated_head)

        def failing_runner(args, **kwargs):
            if args[:1] == ["clone"]:
                target.mkdir(parents=True, exist_ok=True)
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            if args[:1] == ["rev-parse"]:
                return SimpleNamespace(returncode=1, stdout="", stderr="")
            if args[:1] == ["log"] and args[:2] == ["log", "--format=%H"]:
                output = f"{SHA_A}\n{SHA_B}\n" if "--" in args else f"{SHA_B}\n"
                return SimpleNamespace(returncode=0, stdout=output, stderr="")
            if args[:1] == ["log"] and args[:2] == ["log", "--format=%s"]:
                output = f"source-a\nsource-b\n" if "--" in args else "different\n"
                return SimpleNamespace(returncode=0, stdout=output, stderr="")
            if args[:1] == ["log"] and args[1] == "--all":
                return SimpleNamespace(returncode=0, stdout=SHA_B + "\n" + SHA_A + "\n", stderr="")
            if args[:1] == ["for-each-ref"]:
                return SimpleNamespace(returncode=0, stdout="refs/heads/candidate/x\n", stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        monkeypatch.setattr(rb, "git_commits_for_path", orig_commits_for_path)
        monkeypatch.setattr(rb, "_git_subjects_for_path", orig_subjects_for_path)
        monkeypatch.setattr(rb, "_run_git", failing_runner)
        # target may still exist from previous success; ensure it is removed
        import shutil as _shutil

        _shutil.rmtree(target, ignore_errors=True)
        failed = rb.extract_candidate(tmp_path, "pkg", target, repo_name="x", observed_at=OBSERVED)
        assert failed["status"] == "FAIL"
        assert set(failed["reason"].split(",")) == {
            "SOURCE_MUTATED",
            "COMMIT_COUNT_MISMATCH",
            "COMMIT_MESSAGES_MISMATCH",
            "CANDIDATE_HEAD_INVALID",
            "CANDIDATE_REFS_NOT_CLEAN",
        }

    def test_release_bom_cli_input_receipt_emit_parser_and_main(self, tmp_path, monkeypatch, capsys) -> None:
        assert rb._exit_for_status("PASS") == 0
        assert rb._exit_for_status("FAIL") == 1
        assert rb._exit_for_status("NOT_RUN") == 2

        monkeypatch.setattr(rb, "git_head", lambda root: SHA_A)
        receipt = rb._input_receipt(
            schema=rb.VALIDATION_SCHEMA, mode="draft", code="X", message="m",
            observed_at=OBSERVED, repo_root=tmp_path, source_sha="bad", bom_filename="b.json",
        )
        assert receipt["source_sha"] == SHA_A
        assert receipt["source_sha_origin"] == "git_head"
        assert rb._input_receipt(
            schema=rb.VALIDATION_SCHEMA, mode=None, code="X", message="m",
            observed_at=OBSERVED, source_sha=SHA_A,
        )["source_sha_origin"] == "explicit"
        assert rb._input_receipt(
            schema=rb.VALIDATION_SCHEMA, mode=None, code="X", message="m",
            observed_at=OBSERVED,
        )["source_sha"] is None

        out = tmp_path / "out.json"
        rb._emit({"a": 1}, str(out))
        assert json.loads(out.read_text(encoding="utf-8")) == {"a": 1}
        assert json.loads(capsys.readouterr().out) == {"a": 1}

        parser = rb.build_parser()
        parsed_validate = parser.parse_args(
            ["validate", "--bom", "b.json", "--mode", "release_candidate", "--artifact-root", "a",
             "--repo-root", "r", "--source-sha", SHA_A, "--observed-at", OBSERVED, "--output", "o"]
        )
        assert parsed_validate.command == "validate"
        parsed_plan = parser.parse_args(["plan-extraction", "--repo-root", "r", "--observed-at", OBSERVED])
        assert parsed_plan.command == "plan-extraction"
        parsed_extract = parser.parse_args(
            ["extract-candidate", "--path", "p", "--repo-name", "n", "--target", "t", "--timeout", "5"]
        )
        assert parsed_extract.command == "extract-candidate" and parsed_extract.timeout == 5

        # _cli_validate error branches
        def validate_args(**overrides):
            values = dict(
                bom="b.json", mode="draft", artifact_root=None, repo_root=None,
                source_sha=SHA_A, observed_at=OBSERVED, output=None,
            )
            values.update(overrides)
            return SimpleNamespace(**values)

        rc = rb._cli_validate(validate_args(observed_at="bad"))
        payload = json.loads(capsys.readouterr().out)
        assert rc == 2 and payload["findings"][0]["code"] == "INVALID_OBSERVED_AT"

        def raise_bom(*args, **kwargs):
            raise rb.BomInputError("YAML_UNAVAILABLE", "no yaml")

        monkeypatch.setattr(rb, "validate_bom_file", raise_bom)
        rc = rb._cli_validate(validate_args())
        payload = json.loads(capsys.readouterr().out)
        assert rc == 2 and payload["findings"][0]["code"] == "YAML_UNAVAILABLE"

        monkeypatch.setattr(
            rb, "validate_bom_file",
            lambda *a, **k: (_ for _ in ()).throw(ValueError("bad input")),
        )
        rc = rb._cli_validate(validate_args())
        payload = json.loads(capsys.readouterr().out)
        assert rc == 2 and payload["findings"][0]["code"] == "INPUT_ERROR"

        for status, expected in (("PASS", 0), ("FAIL", 1), ("NOT_RUN", 2)):
            monkeypatch.setattr(rb, "validate_bom_file", lambda *a, _s=status, **k: {"status": _s, "findings": []})
            rc = rb._cli_validate(validate_args(output=str(out)))
            capsys.readouterr()
            assert rc == expected
            assert json.loads(out.read_text(encoding="utf-8"))["status"] == status

        # _cli_plan error and success branches
        plan_args = SimpleNamespace(repo_root="r", observed_at="bad", output=None)
        assert rb._cli_plan(plan_args) == 2
        capsys.readouterr()
        monkeypatch.setattr(
            rb, "build_extraction_plan",
            lambda *a, **k: (_ for _ in ()).throw(rb.BomInputError("SOURCE_NOT_GIT_REPO", "not git")),
        )
        plan_args = SimpleNamespace(repo_root="r", observed_at=OBSERVED, output=None)
        assert rb._cli_plan(plan_args) == 2
        payload = json.loads(capsys.readouterr().out)
        assert payload["reason"] == "SOURCE_NOT_GIT_REPO"
        monkeypatch.setattr(rb, "build_extraction_plan", lambda *a, **k: {"schema": rb.PLAN_SCHEMA, "status": "PASS"})
        assert rb._cli_plan(plan_args) == 0
        assert json.loads(capsys.readouterr().out)["status"] == "PASS"

        # _cli_extract error and status branches
        extract_args = SimpleNamespace(
            repo_root="r", path="p", target="t", repo_name="n", branch=None,
            timeout=10, observed_at="bad", output=None,
        )
        assert rb._cli_extract(extract_args) == 2
        capsys.readouterr()
        monkeypatch.setattr(
            rb, "extract_candidate",
            lambda *a, _s="PASS", **k: {"status": _s, "schema": rb.EXTRACTION_SCHEMA},
        )
        for status, expected in (("PASS", 0), ("FAIL", 1), ("NOT_RUN", 2)):
            extract_args.observed_at = OBSERVED
            monkeypatch.setattr(
                rb, "extract_candidate",
                lambda *a, _s=status, **k: {"status": _s, "schema": rb.EXTRACTION_SCHEMA},
            )
            assert rb._cli_extract(extract_args) == expected
            capsys.readouterr()

        # main success + broken pipe
        monkeypatch.setattr(rb, "validate_bom_file", lambda *a, **k: {"status": "PASS", "findings": []})
        rc = rb.main(
            ["validate", "--bom", "b.json", "--source-sha", SHA_A, "--observed-at", OBSERVED]
        )
        capsys.readouterr()
        assert rc == 0
        monkeypatch.setattr(
            rb, "build_parser",
            lambda: SimpleNamespace(
                parse_args=lambda argv: SimpleNamespace(
                    func=lambda args: (_ for _ in ()).throw(BrokenPipeError())
                )
            ),
        )
        assert rb.main([]) == 0
