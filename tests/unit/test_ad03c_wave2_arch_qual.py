"""AD-03C Wave 2 in-process coverage for tools/architecture_qualification.py.

Exercises the harness helpers, evaluation logic, check builders and CLI
dispatch directly in-process with fake subprocess/probe boundaries so
coverage.py records the behaviour under test.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import architecture_qualification as aq

ROOT = Path(__file__).resolve().parents[2]
SHA_A = "a" * 40
SHA_B = "b" * 40
SHA256 = "c" * 64
OBSERVED = "2026-12-24T00:00:00Z"


def _proc(stdout: str = "", stderr: str = "", returncode: int = 0) -> SimpleNamespace:
    return SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)


def _harness(monkeypatch, root: Path | None = None, **attrs) -> aq.QualificationHarness:
    harness = aq.QualificationHarness.__new__(aq.QualificationHarness)
    defaults = {
        "root": Path(root) if root is not None else ROOT,
        "python_exe": "python3",
        "observed_at": OBSERVED,
        "max_age_hours": 24.0,
        "run_baseline_tests": False,
        "run_replay": False,
        "evidence_manifest": None,
        "baseline_sha": aq.INTEGRATED_BASE_COMMIT,
        "source_sha": SHA_A,
        "head_sha": SHA_A,
        "source_sha_origin": "git_head",
        "branch": "main",
        "dirty_entry_count": 0,
        "worktree_clean": True,
        "checks": [],
        "negative_controls": [],
        "commands": [],
        "env": {},
        "_schema": None,
    }
    defaults.update(attrs)
    for key, value in defaults.items():
        setattr(harness, key, value)
    return harness


# ---------------------------------------------------------------------------
# module helpers and constructor
# ---------------------------------------------------------------------------


def test_git_test_files_and_constructor_validation(monkeypatch, tmp_path) -> None:
    calls: list[tuple] = []

    def fake_git(root, *args, **kwargs):
        calls.append((root, args))
        return _proc(
            stdout=(
                "100644 blob aaa\ttests/unit/test_one.py\n"
                "100644 blob bbb\ttests/helpers/not_a_test.py\n"
                "100644 blob ccc\ttests/data/fixture.json\n"
                "badline-without-tab\n"
                "only two\tparts\n"
                "100644 blob ddd\ttests/unit/test_two.py\n"
            )
        )

    monkeypatch.setattr(aq, "_git", fake_git)
    files = aq._git_test_files(tmp_path, "HEAD")
    assert files == {
        "tests/unit/test_one.py": "aaa",
        "tests/unit/test_two.py": "ddd",
    }
    assert calls and calls[0][1][0] == "ls-tree"

    monkeypatch.setattr(aq, "_git", lambda *a, **k: _proc(returncode=1, stderr="bad"))
    assert aq._git_test_files(tmp_path, "HEAD") == {}

    # Constructor validation and explicit-SHA/branch/dirty paths.
    monkeypatch.setattr(aq, "_clean_env", lambda: {"GIT_CONFIG_GLOBAL": "/dev/null"})
    monkeypatch.setattr(aq, "_load_schema", lambda root: {"schema": "stub"})
    monkeypatch.setattr(aq, "_git_output", lambda root, *args: "main")
    monkeypatch.setattr(aq, "_git", lambda root, *args, **kw: _proc(stdout=SHA_A + "\n"))
    with pytest.raises(aq.QualificationInputError):
        aq.QualificationHarness(tmp_path, observed_at="not-a-time")
    with pytest.raises(aq.QualificationInputError):
        aq.QualificationHarness(tmp_path, observed_at=OBSERVED, max_age_hours=0)
    with pytest.raises(aq.QualificationInputError):
        aq.QualificationHarness(tmp_path, observed_at=OBSERVED, baseline_sha="nope")

    monkeypatch.setattr(aq, "_git", lambda root, *args, **kw: _proc(returncode=1, stderr="no repo"))
    with pytest.raises(aq.QualificationInputError):
        aq.QualificationHarness(tmp_path, observed_at=OBSERVED)
    monkeypatch.setattr(aq, "_git", lambda root, *args, **kw: _proc(stdout="not-a-sha\n"))
    with pytest.raises(aq.QualificationInputError):
        aq.QualificationHarness(tmp_path, observed_at=OBSERVED)

    def status_git(root, *args, **kw):
        if args[0] == "status":
            return _proc(stdout=" M a.py\n?? b.py\n")
        return _proc(stdout=SHA_A + "\n")

    monkeypatch.setattr(aq, "_git", status_git)
    with pytest.raises(aq.QualificationInputError):
        aq.QualificationHarness(tmp_path, observed_at=OBSERVED, source_sha="bad")
    with pytest.raises(aq.QualificationInputError):
        aq.QualificationHarness(tmp_path, observed_at=OBSERVED, source_sha=SHA_B)

    h = aq.QualificationHarness(tmp_path, observed_at=OBSERVED)
    assert h.source_sha == SHA_A
    assert h.source_sha_origin == "git_head"
    assert h.worktree_clean is False
    assert h.dirty_entry_count == 2
    assert h.branch == "main"
    assert h._schema == {"schema": "stub"}

    h2 = aq.QualificationHarness(
        tmp_path, observed_at=OBSERVED, source_sha=SHA_A, python_exe="/custom/python"
    )
    assert h2.source_sha_origin == "explicit_matches_head"
    h3 = aq.QualificationHarness(
        tmp_path,
        observed_at=OBSERVED,
        source_sha=SHA_B,
        enforce_source_matches_head=False,
    )
    assert h3.source_sha_origin == "explicit"
    monkeypatch.setattr(aq, "_git_output", lambda root, *args: "")
    h4 = aq.QualificationHarness(tmp_path, observed_at=OBSERVED)
    assert h4.branch == "DETACHED"
    assert h4.python_exe.endswith("python") or "python" in Path(h4.python_exe).name


def test_harness_primitives_and_parsers(monkeypatch) -> None:
    h = _harness(monkeypatch)
    captured: dict[str, object] = {}

    def fake_run(args, **kwargs):
        captured.update(args=args, kwargs=kwargs)
        return _proc(stdout="{}")

    monkeypatch.setattr(aq, "_run", fake_run)
    proc, display = h.run_python(
        "tools.example",
        ["one", "--flag"],
        display_args=["one", "<tmp>"],
        cwd=Path("/tmp"),
        timeout=7,
        interpreter="/custom/py",
        display_interpreter="python3.15",
    )
    assert proc.returncode == 0
    assert captured["args"] == ["/custom/py", "-m", "tools.example", "one", "--flag"]
    assert captured["kwargs"]["cwd"] == Path("/tmp")
    assert captured["kwargs"]["timeout"] == 7
    assert display.startswith("python3.15 -m tools.example one ")
    assert "tools.example" in display
    # Duplicate commands are recorded once.
    h.run_python("tools.example", ["one", "--flag"], display_args=["one", "<tmp>"], interpreter="/custom/py", display_interpreter="python3.15")
    assert h.commands == [display]

    check = h.add_check(
        "id.one",
        "Title",
        "cat",
        "control",
        "PASS",
        detail="ok",
        command="cmd",
        exit_code=0,
        evidence_refs=["ref"],
        details={"k": 1},
    )
    assert check["required_for_qualification"] is True
    control = h.add_negative_control(
        "nc.one",
        "tool",
        "fixture",
        expected_outcome="FAIL",
        observed_status="FAIL",
        rejected=True,
        exit_code=1,
        detail="rejected",
        command="cmd",
    )
    assert control["rejected"] is True
    assert h._parse_json_output(_proc(stdout='{"a": 1}'), "label") == {"a": 1}
    assert h._parse_json_output(_proc(stdout="[1, 2]"), "label") is None
    assert h._parse_json_output(_proc(stdout="not json"), "label") is None
    assert h._parse_json_output(_proc(stdout=""), "label") is None


def test_git_init_fixed_success_and_failure(monkeypatch, tmp_path) -> None:
    seen: list[tuple] = []

    def ok_git(repo, *args, **kwargs):
        seen.append(args)
        return _proc()

    monkeypatch.setattr(aq, "_git", ok_git)
    monkeypatch.setattr(aq, "_clean_env", lambda: {})
    aq._git_init_fixed(tmp_path)
    assert ("init", "-q", "-b", "main") in seen
    assert ("commit", "-q", "-m", "fixture baseline") in seen
    assert len(seen) == 7

    monkeypatch.setattr(aq, "_git", lambda repo, *args, **kw: _proc(returncode=1, stderr="boom"))
    with pytest.raises(aq.QualificationInputError, match="temporary git setup failed"):
        aq._git_init_fixed(tmp_path)


# ---------------------------------------------------------------------------
# preservation and baseline tests
# ---------------------------------------------------------------------------


def test_check_preservation_pass_and_fail_branches(monkeypatch, tmp_path) -> None:
    h = _harness(monkeypatch, root=tmp_path, worktree_clean=True)
    monkeypatch.setattr(aq, "_git_commit_exists", lambda root, sha: True)
    monkeypatch.setattr(aq, "_git_is_ancestor", lambda root, sha, ref="HEAD": True)
    monkeypatch.setattr(aq, "_git_output", lambda root, *args: "subject")
    monkeypatch.setattr(
        aq,
        "_git_test_files",
        lambda root, rev: {"tests/unit/test_a.py": "h1", "tests/unit/test_b.py": "h2"},
    )
    (tmp_path / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    for name in aq.BASELINE_TEST_MODULES:
        (tmp_path / "tests" / "unit" / f"{name}.py").write_text("", encoding="utf-8")

    result = h.check_preservation()
    assert result["all_required_commits_present_and_ancestors"] is True
    assert result["baseline_ancestor"] is True
    assert result["baseline_test_files_preserved"] is True
    assert result["foundation_test_modules_present"] is True
    assert all(c["status"] == "PASS" for c in h.checks)

    # Failure branches: missing commit/ancestor, dirty tree, changed+missing tests, missing modules.
    h2 = _harness(monkeypatch, root=tmp_path, worktree_clean=False, dirty_entry_count=3)
    monkeypatch.setattr(aq, "_git_commit_exists", lambda root, sha: False)
    monkeypatch.setattr(aq, "_git_is_ancestor", lambda root, sha, ref="HEAD": False)
    base = {"tests/unit/test_a.py": "h1", "tests/unit/test_b.py": "h2"}
    head = {"tests/unit/test_a.py": "changed"}
    monkeypatch.setattr(aq, "_git_test_files", lambda root, rev: base if rev == aq.BASE_COMMIT else head)
    (tmp_path / "tests" / "unit" / "test_module_architecture.py").unlink()
    result2 = h2.check_preservation()
    assert result2["all_required_commits_present_and_ancestors"] is False
    assert result2["baseline_test_files_missing"] == ["tests/unit/test_b.py"]
    assert result2["baseline_test_files_changed"] == ["tests/unit/test_a.py"]
    assert result2["foundation_test_modules_present"] is False
    statuses = {c["id"]: c["status"] for c in h2.checks}
    assert statuses["preservation.required_commits"] == "FAIL"
    assert statuses["preservation.worktree_clean"] == "FAIL"
    assert statuses["preservation.baseline_tests_preserved"] == "FAIL"
    assert statuses["preservation.foundation_test_modules"] == "FAIL"


def test_check_historical_baseline_verified_and_unverified(monkeypatch, tmp_path) -> None:
    h = _harness(monkeypatch, root=tmp_path)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "audit-verified-inventory.md").write_text(
        "# Audit\n49 test files verified\nVerified test files: 49\n", encoding="utf-8"
    )
    monkeypatch.setattr(aq, "_git_commit_exists", lambda root, sha: True)
    monkeypatch.setattr(aq, "_git_test_files", lambda root, rev: {f"tests/unit/test_{i}.py": str(i) for i in range(49)})
    monkeypatch.setattr(aq, "_git_output", lambda root, *args: "historical subject" if "%s" in args else "2026-04-30")
    preservation = {"baseline_test_files_at_base": 10, "baseline_test_files_at_head": 12}
    verified = h.check_historical_baseline(preservation)
    assert verified["status"] == "PASS"
    assert verified["resolution"] == "HISTORICAL_TEST_FILE_COUNT_NOT_CURRENT_RUNNABLE_49_TEST_BASELINE"
    assert verified["test_files_at_that_commit"] == 49
    assert h.checks[-1]["status"] == "PASS"

    monkeypatch.setattr(aq, "_git_commit_exists", lambda root, sha: False)
    monkeypatch.setattr(aq, "_git_output", lambda root, *args: "")
    missing = h.check_historical_baseline(preservation)
    assert missing["status"] == "UNKNOWN"
    assert missing["search_result"] == "FOUND"
    assert missing["resolution"] == "UNRESOLVED_HISTORICAL_49_REFERENCE"
    assert h.checks[-1]["status"] == "UNKNOWN"

    (docs / "audit-verified-inventory.md").unlink()
    missing2 = h.check_historical_baseline(preservation)
    assert missing2["search_result"] == "NOT_FOUND"


def test_check_baseline_tests_skipped_pass_and_fail(monkeypatch, tmp_path) -> None:
    h = _harness(monkeypatch, root=tmp_path, run_baseline_tests=False)
    skipped = h.check_baseline_tests()
    assert skipped["skipped_by_flag"] is True
    assert skipped["modules_passed"] == 0
    assert len(h.checks) == len(aq.BASELINE_TEST_MODULES)
    assert all(c["status"] == "NOT_RUN" for c in h.checks)

    h2 = _harness(monkeypatch, root=tmp_path, run_baseline_tests=True)
    calls = {"n": 0}

    def fake_run(args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            return _proc(
                returncode=1,
                stdout="Ran 2 tests in 0.1s\nFAIL: test_alpha (tests.unit.x)\n",
                stderr="",
            )
        return _proc(stdout="Ran 4 tests in 0.2s\n\nOK (skipped=1)\n", stderr="")

    monkeypatch.setattr(aq, "_run", fake_run)
    result = h2.check_baseline_tests()
    assert result["modules_total"] == len(aq.BASELINE_TEST_MODULES)
    assert result["modules_passed"] == len(aq.BASELINE_TEST_MODULES) - 1
    assert result["skipped_by_flag"] is False
    failed = [c for c in h2.checks if c["status"] == "FAIL"]
    assert len(failed) == 1
    assert failed[0]["details"]["tests_run"] == 2
    assert failed[0]["details"]["failed_tests"] == ["test_alpha"]
    assert any(c["exit_code"] == 0 and c["details"]["skipped"] == 1 for c in h2.checks)
    assert "unittest" in h2.commands[0]


# ---------------------------------------------------------------------------
# module architecture check and architecture governance checks
# ---------------------------------------------------------------------------


def test_check_module_architecture_success_and_failure_branches(monkeypatch, tmp_path) -> None:
    root = tmp_path
    (root / "architecture").mkdir()
    (root / "architecture" / "dependency-baseline.json").write_text(
        json.dumps(
            {
                "baseline_violations": [],
                "inventory_snapshot": {
                    "module_count": 4,
                    "module_edge_count": 3,
                    "violation_count": 0,
                    "module_cycle_count": 0,
                    "context_cycle_count": 0,
                    "package_count": 2,
                    "entrypoint_count": 1,
                    "internal_import_occurrences": 5,
                    "external_dependency_count": 0,
                    "unresolved_internal_import_count": 0,
                },
            }
        ),
        encoding="utf-8",
    )
    xplan = root / "factory" / "src" / "agent_factory" / "xplan.py"
    xplan.parent.mkdir(parents=True)
    xplan.write_text("# spec_from_file_location('x', path)\n", encoding="utf-8")

    h = _harness(monkeypatch, root=root)
    inventory_payload = {
        "summary": {
            "module_count": 12,
            "module_edge_count": 8,
            "violation_count": 0,
            "module_cycle_count": 0,
            "context_cycle_count": 0,
            "package_count": 3,
            "entrypoint_count": 2,
            "internal_import_occurrences": 15,
            "external_dependency_count": 1,
            "unresolved_internal_import_count": 0,
        },
        "violations": [],
        "claims": {},
        "internal_edges": [],
    }
    ratchet_payload = {
        "status": "PASS",
        "baseline_comparison": {
            "ratchet_ok": True,
            "new_violation_keys": [],
            "resolved_violation_keys": [],
            "baseline_violation_count": 0,
            "current_violation_count": 0,
        },
    }

    def fake_run_python(module, args, **kwargs):
        assert module == "tools.module_architecture"
        if args[0] == "inventory":
            return _proc(stdout=json.dumps(inventory_payload)), "module_architecture inventory"
        return _proc(stdout=json.dumps(ratchet_payload)), "module_architecture check"

    h.run_python = fake_run_python
    inv, dep, chk = h.check_module_architecture()
    assert inv["summary"]["module_count"] == 12
    assert chk["status"] == "PASS"
    assert dep["dynamic_coupling"][0]["line"] == 1
    assert dep["delta"]["module_count"] == 8
    statuses = {c["id"]: c["status"] for c in h.checks}
    assert statuses["module_architecture.inventory"] == "PASS"
    assert statuses["module_architecture.baseline_debt"] == "PASS"
    assert statuses["module_architecture.ratchet"] == "PASS"
    assert statuses["module_architecture.dynamic_coupling"] == "PARTIAL"
    assert h.checks[-1]["details"]["dynamic_coupling"][0]["registered_static_edge"] is False

    # Failure/unmapped-ratchet/debt branch.
    h2 = _harness(monkeypatch, root=root)
    inventory_payload2 = copy.deepcopy(inventory_payload)
    inventory_payload2["summary"]["violation_count"] = 1
    inventory_payload2["violations"] = [{"key": "edge|a->b|FORBIDDEN_CROSS_CONTEXT"}]
    inventory_payload2["internal_edges"] = [
        {"source": "agent_factory.xplan", "target": "tools.xplan_dry_run"}
    ]
    ratchet_payload2 = {
        "status": "FAIL",
        "baseline_comparison": {
            "ratchet_ok": False,
            "new_violation_keys": ["module|tools.architecture_qualification|UNMAPPED_MODULE"],
            "resolved_violation_keys": ["old-key"],
            "reason": "new violations",
        },
    }

    def fake_run_python2(module, args, **kwargs):
        if args[0] == "inventory":
            return _proc(stdout=json.dumps(inventory_payload2)), "inv"
        return _proc(returncode=1, stdout=json.dumps(ratchet_payload2)), "chk"

    h2.run_python = fake_run_python2
    _inv2, dep2, _chk2 = h2.check_module_architecture()
    statuses2 = {c["id"]: c["status"] for c in h2.checks}
    assert statuses2["module_architecture.baseline_debt"] == "FAIL"
    assert statuses2["module_architecture.ratchet"] == "FAIL"
    ratchet_check = next(c for c in h2.checks if c["id"] == "module_architecture.ratchet")
    assert "UNMAPPED_MODULE" in ratchet_check["detail"]
    assert ratchet_check["details"]["unmapped_new_tool_pending_integration"] is True
    assert dep2["dynamic_coupling"][0]["registered_static_edge"] is True
    assert dep2["missing_baseline_debt_keys"] == []

    # Inventory failure raises a qualification input error.
    h3 = _harness(monkeypatch, root=root)
    h3.run_python = lambda module, args, **kw: (_proc(returncode=1, stdout="not-json"), "inv")
    with pytest.raises(aq.QualificationInputError):
        h3.check_module_architecture()
    assert h3.checks[-1]["status"] == "FAIL"


def test_check_architecture_governance_fixture_matrix(monkeypatch) -> None:
    monkeypatch.setattr(aq, "_git_init_fixed", lambda repo: None)
    monkeypatch.setattr(aq, "_is_under", lambda *a, **k: False)
    h = _harness(monkeypatch, root=ROOT)
    expected_codes = {
        "forbidden_dependency": "FORBIDDEN_DEPENDENCY",
        "circular_dependency": "CIRCULAR_DEPENDENCY",
        "infrastructure_leak": "DOMAIN_IO_LEAK",
    }

    def fake_run_python(module, args, **kwargs):
        assert module == "tools.architecture_governance"
        profile = args[args.index("--profile") + 1]
        if "invalid_profile" in profile:
            return _proc(returncode=2, stderr="ProfileError: invalid"), "arch invalid"
        if "alphadev-profile" in profile:
            return (
                _proc(stdout=json.dumps({"status": "PASS", "violations": [], "source_sha": SHA_A})),
                "arch real",
            )
        profile_path = Path(profile)
        profile_doc = json.loads(profile_path.read_text(encoding="utf-8"))
        project_id = str(profile_doc.get("project_id", ""))
        for name, code in expected_codes.items():
            fixture_project = "fixture-" + name.replace("_", "-")
            if project_id == fixture_project or name in profile:
                return (
                    _proc(returncode=1, stdout=json.dumps({"status": "FAIL", "violations": [{"code": code}]})),
                    f"arch {name}",
                )
        exceptions = profile_doc.get("exceptions") or []
        if exceptions:
            exc = exceptions[0]
            if str(exc.get("expires_at", "")).startswith("2020"):
                return (
                    _proc(returncode=1, stdout=json.dumps({"status": "FAIL", "violations": [{"code": "FORBIDDEN_DEPENDENCY"}]})),
                    "arch expired",
                )
            if (exc.get("scope") or {}).get("path") == "application/other.py":
                return (
                    _proc(returncode=1, stdout=json.dumps({"status": "FAIL", "violations": [{"code": "FORBIDDEN_DEPENDENCY"}]})),
                    "arch out-of-scope",
                )
            return (
                _proc(
                    returncode=0,
                    stdout=json.dumps(
                        {
                            "status": "PASS",
                            "violations": [],
                            "details": {"exceptions": {"applied": [{"id": "EXC-1"}]}},
                        }
                    ),
                ),
                "arch approved",
            )
        return (
            _proc(returncode=0, stdout=json.dumps({"status": "PASS", "violations": []})),
            "arch valid",
        )

    h.run_python = fake_run_python
    result = h.check_architecture_governance()
    assert result == {"real_validation_status": "PASS"}
    statuses = {c["id"]: c["status"] for c in h.checks}
    assert statuses["architecture_governance.valid_hexagonal"] == "PASS"
    assert statuses["architecture_governance.approved_exception"] == "PASS"
    assert statuses["architecture_governance.alphadev_baseline"] == "PASS"
    control_ids = {c["id"] for c in h.negative_controls}
    assert control_ids == {
        "arch_gov.forbidden_dependency",
        "arch_gov.circular_dependency",
        "arch_gov.infrastructure_leak",
        "arch_gov.expired_exception",
        "arch_gov.out_of_scope_exception",
        "arch_gov.invalid_profile",
    }
    assert all(c["rejected"] is True for c in h.negative_controls)

    # Unexpected results are recorded as FAIL rather than rewritten to PASS.
    h2 = _harness(monkeypatch, root=ROOT)
    h2.run_python = lambda module, args, **kw: (_proc(returncode=9, stdout="{}"), "bad")
    h2.check_architecture_governance()
    statuses2 = {c["id"]: c["status"] for c in h2.checks}
    assert statuses2["architecture_governance.valid_hexagonal"] == "FAIL"
    assert statuses2["architecture_governance.approved_exception"] == "FAIL"
    assert all(c["rejected"] is False for c in h2.negative_controls)


def test_check_module_architecture_controls_matrix(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(aq, "_git_init_fixed", lambda repo: None)
    h = _harness(monkeypatch, root=ROOT)
    expected_keys = {
        "forbidden_dependency": "edge|tools.document_worker->tools.wiki_engine|FORBIDDEN_CROSS_CONTEXT",
        "cycle": "cycle:module|tools.document_maintenance,tools.document_worker",
        "unmapped": "module|tools.mystery_module|UNMAPPED_MODULE",
    }

    def fake_run_python(module, args, **kwargs):
        assert module == "tools.module_architecture"
        root_arg = args[args.index("--root") + 1]
        name = Path(root_arg).name
        if args[0] == "inventory":
            return _proc(stdout=json.dumps({"policy": {"digest_sha256": "d" * 64}})), "inv"
        return (
            _proc(
                returncode=1,
                stdout=json.dumps(
                    {
                        "status": "FAIL",
                        "baseline_comparison": {"new_violation_keys": [expected_keys[name]]},
                    }
                ),
            ),
            "chk",
        )

    h.run_python = fake_run_python
    h.check_module_architecture_controls()
    assert len(h.negative_controls) == 3
    assert all(c["rejected"] is True for c in h.negative_controls)
    assert {c["id"] for c in h.negative_controls} == {
        "module_arch.forbidden_dependency",
        "module_arch.cycle",
        "module_arch.unmapped",
    }

    h2 = _harness(monkeypatch, root=ROOT)

    def passing_run_python(module, args, **kwargs):
        if args[0] == "inventory":
            return _proc(stdout=json.dumps({"policy": {"digest_sha256": "d" * 64}})), "inv"
        return (
            _proc(
                returncode=0,
                stdout=json.dumps({"status": "PASS", "baseline_comparison": {"new_violation_keys": []}}),
            ),
            "chk",
        )

    h2.run_python = passing_run_python
    h2.check_module_architecture_controls()
    assert all(c["rejected"] is False for c in h2.negative_controls)


# ---------------------------------------------------------------------------
# database, contracts, coverage, release BOM checks
# ---------------------------------------------------------------------------


def test_check_database_static_replay_and_negative_controls(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(aq, "_git_init_fixed", lambda repo: None)
    monkeypatch.setattr(aq, "_is_under", lambda *a, **k: False)
    h = _harness(monkeypatch, root=ROOT)
    h.run_replay = True

    def fake_run_python(module, args, **kwargs):
        assert module == "tools.data_boundaries"
        if "replay" in args:
            out_path = Path(args[args.index("--output") + 1])
            receipt = {
                "status": "PASS",
                "summary": {"checks_total": 21},
                "disposable_replay": {
                    "status": "PASS",
                    "cleanup_removed": True,
                    "existing_server_used": False,
                    "network_listener": False,
                },
                "checks": [
                    {"id": "replay.cross_module_write_denied", "status": "PASS", "detail": "denied"},
                    {"id": "replay.idempotent_upserts", "status": "PASS"},
                    {"id": "replay.quality_deferred_constraint", "status": "PASS"},
                    {"id": "replay.read_model_consistency", "status": "PASS"},
                    {"id": "replay.cleanup", "status": "PASS"},
                    *[{"id": f"replay.extra_{i}", "status": "PASS"} for i in range(16)],
                ],
            }
            out_path.write_text(json.dumps(receipt), encoding="utf-8")
            return _proc(stdout=json.dumps(receipt)), "replay"
        if "validate" in args and "--root" in args:
            repo_arg = args[args.index("--root") + 1]
            if repo_arg == ".":
                receipt = {
                    "status": "PASS",
                    "summary": {
                        "violations": 0,
                        "checks_failed": 0,
                        "checks_passed": 5,
                        "checks_total": 5,
                    },
                    "checks": [
                        {"id": "sql.xplan_task_authority", "status": "PASS"},
                        {"id": "sql.other", "status": "PASS"},
                    ],
                }
                return _proc(stdout=json.dumps(receipt)), "static"
            receipt = {
                "status": "FAIL",
                "violations": [
                    {"code": "CROSS_MODULE_WRITE_GRANT"},
                    {"code": "MISSING_MIGRATION_FILE"},
                    {"code": "XPLAN_WRITABLE_STATE_COLUMNS"},
                ],
            }
            return _proc(returncode=1, stdout=json.dumps(receipt)), "negative"
        raise AssertionError(f"unexpected args {args}")

    h.run_python = fake_run_python
    result = h.check_database()
    assert result[0] == {"static_status": "PASS"}
    assert result[1] == "PASS"
    statuses = {c["id"]: c["status"] for c in h.checks}
    assert statuses["database.static_validation"] == "PASS"
    assert statuses["database.xplan_task_authority"] == "PASS"
    assert statuses["database.replay"] == "PASS"
    assert len(h.negative_controls) == 3
    assert all(c["rejected"] is True for c in h.negative_controls)
    replay_check = next(c for c in h.checks if c["id"] == "database.replay")
    assert replay_check["details"]["cluster_leak_free"] is True
    assert "replay.cross_module_write_denied" in replay_check["details"]["checks"][0]["id"]

    # Skip-replay branch keeps replay NOT_RUN.
    h2 = _harness(monkeypatch, root=ROOT)
    h2.run_replay = False
    h2.run_python = lambda module, args, **kw: (
        (
            _proc(stdout=json.dumps({"status": "PASS", "summary": {"violations": 0, "checks_failed": 0}, "checks": [{"id": "sql.xplan_task_authority", "status": "PASS"}]})),
            "static",
        )
        if args[args.index("--root") + 1] == "."
        else (
            _proc(
                returncode=1,
                stdout=json.dumps(
                    {
                        "status": "FAIL",
                        "violations": [
                            {"code": "CROSS_MODULE_WRITE_GRANT"},
                            {"code": "MISSING_MIGRATION_FILE"},
                            {"code": "XPLAN_WRITABLE_STATE_COLUMNS"},
                        ],
                    }
                ),
            ),
            "negative",
        )
    )
    result2 = h2.check_database()
    assert result2[1] == "NOT_RUN"
    replay2 = next(c for c in h2.checks if c["id"] == "database.replay")
    assert replay2["status"] == "NOT_RUN"
    assert replay2["details"] == {}


def test_check_contracts_controls_and_real_yaml_branch(monkeypatch) -> None:
    monkeypatch.setattr(aq, "_git_init_fixed", lambda repo: None)
    monkeypatch.setattr(aq, "_is_under", lambda *a, **k: False)
    h = _harness(monkeypatch, root=ROOT)
    registry_payload = {
        "schema": "alphadev.canon-registry/1",
        "commit_sha": h.source_sha,
        "summary": {
            "record_count": 70,
            "owner_unknown": 2,
            "consumers_unresolved": 3,
            "by_type": {"openapi": 1},
            "tracked": True,
            "untracked": False,
            "skipped_secret_like": 0,
            "skipped_too_large": 0,
        },
        "records": [
            {
                "source_path": "AGENTS.md",
                "content_sha256": aq._sha256_file(ROOT / "AGENTS.md"),
            },
            *[{"source_path": f"missing/{i}.txt", "content_sha256": "0" * 64} for i in range(69)],
        ],
        "gaps": [],
    }

    def fake_run_python(module, args, **kwargs):
        assert module == "tools.canon_registry"
        command = args[0]
        if command == "discover":
            repo_arg = args[args.index("--repo") + 1]
            if repo_arg == ".":
                return _proc(stdout=json.dumps(registry_payload)), "discover real"
            repo = Path(repo_arg)
            if (repo / "secrets").is_dir():
                payload = {
                    "summary": {
                        "skipped_secret_like": 1,
                        "skipped_too_large": 1,
                    },
                    "gaps": ["secret_like_files_skipped:1", "large_files_skipped:1"],
                }
            else:
                payload = {"schema": "alphadev.canon-registry/1", "records": []}
            return _proc(stdout=json.dumps(payload)), "discover temp"
        if command == "validate":
            repo_arg = args[args.index("--repo") + 1]
            if repo_arg == ".":
                return _proc(stdout=json.dumps({"status": "PASS", "violations": []})), "validate real"
            repo = Path(repo_arg)
            if (repo / "policies" / "duplicate.yaml").is_file():
                receipt = {"status": "FAIL", "violations": [{"code": "YAML_DUPLICATE_KEY"}]}
                return _proc(returncode=1, stdout=json.dumps(receipt)), "validate dup"
            if (repo / "policies" / "invalid.yaml").is_file():
                receipt = {"status": "FAIL", "violations": [{"code": "YAML_INVALID"}]}
                return _proc(returncode=1, stdout=json.dumps(receipt)), "validate invalid yaml"
            if (repo / "contracts" / "openapi.json").is_file():
                receipt = {"status": "FAIL", "violations": [{"code": "OPENAPI_INVALID_SCHEMA"}]}
                return _proc(returncode=1, stdout=json.dumps(receipt)), "validate openapi"
            return _proc(returncode=0, stdout=json.dumps({"status": "PASS", "violations": []})), "validate temp"
        if command == "diff":
            target = args[args.index("--target") + 1]
            if target.endswith("target-breaking.json"):
                receipt = {"status": "FAIL", "violations": [{"code": "API_PATH_REMOVED"}]}
                return _proc(returncode=1, stdout=json.dumps(receipt)), "diff breaking"
            if target.endswith("breaking.json"):
                receipt = {"status": "FAIL", "violations": [{"code": "EVENT_SCHEMA_TYPE_CHANGED"}]}
                return _proc(returncode=1, stdout=json.dumps(receipt)), "diff event breaking"
            summary = {"additive_changes": 2} if target.endswith("target-additive.json") else {}
            return _proc(stdout=json.dumps({"status": "PASS", "violations": [], "summary": summary})), "diff ok"
        if command == "verify":
            if "--client-manifest" in args:
                receipt = {"status": "FAIL", "violations": [{"code": "CLIENT_GENERATED_FROM_STALE"}]}
            else:
                receipt = {
                    "status": "FAIL",
                    "violations": [{"code": "SOURCE_CONTENT_CHANGED"}, {"code": "STALE_REFERENCE"}],
                }
            return _proc(returncode=1, stdout=json.dumps(receipt)), "verify"
        raise AssertionError(args)

    h.run_python = fake_run_python
    monkeypatch.setattr(aq, "_run", lambda args, **kwargs: _proc(returncode=1, stderr="no yaml"))
    result = h.check_contracts()
    assert result["discovery_records"] == 70
    statuses = {c["id"]: c["status"] for c in h.checks}
    assert statuses["contracts.canon_discovery"] == "PASS"
    assert statuses["contracts.unknown_ownership_explicit"] == "PASS"
    assert statuses["contracts.canon_invalid_yaml_real"] == "NOT_RUN"
    control_ids = {c["id"] for c in h.negative_controls}
    assert {
        "contracts.invalid_openapi",
        "contracts.invalid_yaml",
        "contracts.breaking_openapi_diff",
        "contracts.stale_reference",
    } <= control_ids
    assert all(c["rejected"] is True for c in h.negative_controls)

    # Direct canonical YAML branch and failure controls for diff/verify.
    h2 = _harness(monkeypatch, root=ROOT)
    h2.run_python = fake_run_python
    h2._yaml_interpreter = lambda: ("/usr/bin/python3", "6.0 (python 3.9)")
    monkeypatch.setattr(
        aq,
        "_run",
        lambda args, **kwargs: _proc(returncode=0, stdout="6.0.0\n3.9.6\n"),
    )
    result2 = h2.check_contracts()
    statuses2 = {c["id"]: c["status"] for c in h2.checks}
    assert result2["discovery_records"] == 70
    assert statuses2["contracts.canon_invalid_yaml_real"] == "PASS"
    assert len(h2.negative_controls) == 4
    assert all(c["rejected"] is True for c in h2.negative_controls)


def test_check_coverage_fixtures_controls_and_missing_report(monkeypatch) -> None:
    h = _harness(monkeypatch, root=ROOT)
    expected_summary = {
        "coverage_py_report.json": {"percentage": 80.0, "numerator": 12, "denominator": 15},
        "cobertura_report.xml": {"percentage": 83.33, "numerator": 5, "denominator": 6},
        "lcov.info": {"percentage": 75.0, "numerator": 6, "denominator": 8},
    }

    def fake_run_python(module, args, **kwargs):
        assert module == "tools.coverage_governance"
        if "--unified-diff" in args:
            return (
                _proc(
                    returncode=1,
                    stdout=json.dumps(
                        {
                            "status": "FAIL",
                            "changed_lines": {"percentage": 50.0},
                            "gate_checks": [{"id": "changed_lines_threshold", "status": "FAIL"}],
                        }
                    ),
                ),
                "changed lines",
            )
        if "--policy" in args and args[args.index("--policy") + 1].endswith("policy_strict_thresholds.json"):
            return (
                _proc(
                    returncode=1,
                    stdout=json.dumps(
                        {
                            "status": "FAIL",
                            "gate_checks": [
                                {"id": "line_threshold", "status": "FAIL", "actual": 80.0, "threshold": 90},
                                {"id": "branch_threshold", "status": "FAIL", "actual": 60.0, "threshold": 85},
                            ],
                        }
                    ),
                ),
                "strict",
            )
        if "--policy" in args and args[args.index("--policy") + 1].endswith("policy_partial_approval.json"):
            return (
                _proc(
                    returncode=1,
                    stdout=json.dumps(
                        {
                            "status": "FAIL",
                            "exclusions": {
                                "policy_authorized": False,
                                "files": [{"status": "UNAUTHORIZED"}],
                            },
                            "gate_checks": [{"id": "exclusion_policy", "status": "FAIL"}],
                        }
                    ),
                ),
                "exclusions",
            )
        if "--policy" in args and "/policy.json" not in args[args.index("--policy") + 1] and "policy-critical-module" in args[args.index("--policy") + 1]:
            return (
                _proc(
                    returncode=1,
                    stdout=json.dumps(
                        {
                            "status": "FAIL",
                            "critical_modules": [{"path": "src/module_a.py", "status": "FAIL"}],
                        }
                    ),
                ),
                "critical",
            )
        if "--baseline-receipt" in args:
            return (
                _proc(
                    returncode=1,
                    stdout=json.dumps(
                        {
                            "status": "FAIL",
                            "regression_flag": True,
                            "gate_checks": [{"id": "coverage_regression", "status": "FAIL"}],
                        }
                    ),
                ),
                "regression",
            )
        if "--output" in args:
            out = Path(args[args.index("--output") + 1])
            out.write_text("{}\n", encoding="utf-8")
            return _proc(returncode=0, stdout=json.dumps({"status": "PASS"})), "baseline"
        if "--policy" in args and args[args.index("--policy") + 1].endswith("policy-critical-module.json"):
            return (
                _proc(
                    returncode=1,
                    stdout=json.dumps(
                        {
                            "status": "FAIL",
                            "critical_modules": [{"path": "src/module_a.py", "status": "FAIL"}],
                        }
                    ),
                ),
                "critical",
            )
        if "--report" in args:
            report = Path(args[args.index("--report") + 1]).name
            if report == "test_counts_only.json":
                return (
                    _proc(
                        stdout=json.dumps(
                            {
                                "status": "UNKNOWN",
                                "summary": {"percentage": None, "numerator": None, "denominator": None},
                                "diagnostics": ["test counts only"],
                            }
                        )
                    ),
                    "test counts",
                )
            summary = expected_summary.get(report)
            if summary is not None:
                receipt = {
                    "status": "VALUE",
                    "gate_status": "PASS",
                    "summary": {
                        "status": "VALUE",
                        "percentage": summary["percentage"],
                        "numerator": summary["numerator"],
                        "denominator": summary["denominator"],
                        "covered": summary["numerator"],
                        "total": summary["denominator"],
                    },
                }
                return _proc(stdout=json.dumps(receipt)), f"fixture {report}"
        return (
            _proc(
                stdout=json.dumps(
                    {
                        "status": "NOT_RUN",
                        "gate_status": "NOT_RUN",
                        "summary": {"percentage": None, "numerator": None, "status": "UNKNOWN"},
                    }
                )
            ),
            "no report",
        )

    h.run_python = fake_run_python
    monkeypatch.setattr(aq, "_run", lambda args, **kwargs: _proc(returncode=0, stdout=""))
    result = h.check_coverage()
    assert result == {"real_status": "NOT_RUN", "fixture_reports_parsed": True}
    statuses = {c["id"]: c["status"] for c in h.checks}
    assert statuses["coverage.fixture_cases"] == "PASS"
    assert statuses["coverage.real_project"] == "NOT_RUN"
    assert len(h.negative_controls) == 1
    assert h.negative_controls[0]["rejected"] is True

    # Branch where a fixture report does not parse and no-report status is UNKNOWN.
    h2 = _harness(monkeypatch, root=ROOT)
    h2.run_python = lambda module, args, **kw: (
        _proc(returncode=0, stdout=json.dumps({"status": "PASS", "summary": {}})),
        "unexpected",
    )
    monkeypatch.setattr(aq, "_run", lambda args, **kwargs: _proc(returncode=0, stdout=""))
    result2 = h2.check_coverage()
    assert result2["fixture_reports_parsed"] is False
    statuses2 = {c["id"]: c["status"] for c in h2.checks}
    assert statuses2["coverage.fixture_cases"] == "FAIL"
    assert statuses2["coverage.real_project"] == "UNKNOWN"
    assert h2.negative_controls[0]["rejected"] is False


def test_check_release_bom_contracts_controls_and_candidates(monkeypatch, tmp_path) -> None:
    h = _harness(monkeypatch, root=ROOT)
    draft_fixture = "tests/fixtures/release_bom/draft_bom.json"
    rc_fixture = "tests/fixtures/release_bom/release_candidate_bom.json"
    artifact_checks = [{"status": "PASS"} for _ in range(11)]

    def fake_run_python(module, args, **kwargs):
        assert module == "tools.release_bom"
        bom = args[args.index("--bom") + 1]
        mode = args[args.index("--mode") + 1]
        if bom == draft_fixture:
            return (
                _proc(
                    stdout=json.dumps(
                        {
                            "status": "PASS",
                            "verdict": "DRAFT_VALID",
                            "acceptance_status": "NOT_RUN",
                            "valid": True,
                        }
                    )
                ),
                "draft",
            )
        if bom == rc_fixture:
            return (
                _proc(
                    stdout=json.dumps(
                        {
                            "status": "PASS",
                            "verdict": "RELEASE_CANDIDATE_VALID",
                            "evidence": {
                                "artifact_verification": "PASS",
                                "artifact_checks": artifact_checks,
                            },
                        }
                    )
                ),
                "rc",
            )
        if "release_bom_invalid" in bom:
            receipt = {
                "status": "FAIL",
                "findings": [{"code": "INVALID_GIT_SHA"}, {"code": "UNPINNED_DEPENDENCY"}],
            }
            return _proc(returncode=1, stdout=json.dumps(receipt)), "invalid"
        if "--repo-root" in args:
            receipt = {"status": "FAIL", "findings": [{"code": "SOURCE_SHA_MISMATCH"}]}
            return _proc(returncode=1, stdout=json.dumps(receipt)), "wrong source"
        receipt = {
            "status": "FAIL",
            "findings": [
                {"code": "STALE_INTEGRATION_RECEIPT_SHA"},
                {"code": "UNPINNED_DEPENDENCY"},
                {"code": "MISSING_VERSION"},
            ],
        }
        return _proc(returncode=1, stdout=json.dumps(receipt)), "mutated"

    h.run_python = fake_run_python
    monkeypatch.setattr(aq, "_run", lambda args, **kwargs: _proc(returncode=0, stdout=""))
    result = h.check_release_bom()
    assert result == {"real_candidates": []}
    statuses = {c["id"]: c["status"] for c in h.checks}
    assert statuses["release_bom.draft_contract"] == "PASS"
    assert statuses["release_bom.rc_fixture_contract"] == "PASS"
    assert statuses["release_bom.real_platform_candidate"] == "NOT_RUN"
    assert len(h.negative_controls) == 1
    assert all(c["rejected"] is True for c in h.negative_controls)

    # Failure/unexpected fixture branch and candidate BOM discovery branch.
    h2 = _harness(monkeypatch, root=tmp_path)
    h2.run_python = lambda module, args, **kw: (
        _proc(returncode=1, stdout=json.dumps({"status": "FAIL", "findings": []})),
        "fail",
    )
    leftover = sorted((ROOT / "release").glob("*.json"))
    tracked = "release/release-bom.candidate.json" if leftover else ""
    monkeypatch.setattr(aq, "_run", lambda args, **kwargs: _proc(returncode=0, stdout=tracked))
    h2.root = ROOT
    result2 = h2.check_release_bom()
    statuses2 = {c["id"]: c["status"] for c in h2.checks}
    assert statuses2["release_bom.draft_contract"] == "FAIL"
    assert statuses2["release_bom.rc_fixture_contract"] == "FAIL"
    if tracked:
        assert result2["real_candidates"] == [tracked]
        assert statuses2["release_bom.real_platform_candidate"] == "PARTIAL"
    assert all(c["rejected"] is False for c in h2.negative_controls)


# ---------------------------------------------------------------------------
# external projects, evidence controls, remaining dimensions
# ---------------------------------------------------------------------------


def test_check_external_projects_present_and_missing(monkeypatch, tmp_path) -> None:
    prior = tmp_path / "prior"
    runtime = tmp_path / "runtime"
    prior.mkdir()
    runtime.mkdir()
    monkeypatch.setattr(aq, "EXTERNAL_PRIOR_EVIDENCE", prior)
    monkeypatch.setattr(aq, "EXTERNAL_RUNTIME_EVIDENCE", runtime)
    (prior / "probe-summary.json").write_text(
        json.dumps(
            {
                "probes": [
                    {"project": "X2B-Project", "status": "PARTIAL", "violations": 2559, "finding_summary": {}},
                    {"project": "4Prime-Project", "status": "FAIL", "violations": 12, "finding_summary": {}},
                ]
            }
        ),
        encoding="utf-8",
    )
    (prior / "x2b-native-architecture-check.txt").write_text(
        "ARCHITECTURE_BOUNDARIES=PASS\nAPPLICATION_LAYERS=PASS\n", encoding="utf-8"
    )
    (runtime / "REPORT.md").write_text("runtime report\n", encoding="utf-8")
    root = tmp_path / "repo"
    (root / "docs" / "operations").mkdir(parents=True)
    (root / "docs" / "operations" / "READINESS_GATES.md").write_text(
        "EX-02 blocked: Railway trial expired\n", encoding="utf-8"
    )
    h = _harness(monkeypatch, root=root)
    result = h.check_external_projects()
    assert result["x2b_status"] == "PARTIAL"
    assert result["runtime_blocked"] is True
    statuses = {c["id"]: c["status"] for c in h.checks}
    assert statuses["external_projects.x2b_architecture_evidence"] == "PARTIAL"
    assert statuses["external_projects.4prime_architecture_evidence"] == "UNKNOWN"
    assert statuses["runtime.live_environment"] == "BLOCKED"

    # Missing prior evidence and unreadable JSON remain UNKNOWN, never PASS.
    (prior / "probe-summary.json").unlink()
    monkeypatch.setattr(aq, "EXTERNAL_PRIOR_EVIDENCE", tmp_path / "missing-prior")
    h2 = _harness(monkeypatch, root=root)
    result2 = h2.check_external_projects()
    assert result2["x2b_status"] == "UNKNOWN"
    assert h2.checks[0]["status"] == "UNKNOWN"

    bad_prior = tmp_path / "bad-prior"
    bad_prior.mkdir()
    (bad_prior / "probe-summary.json").write_text("{not-json", encoding="utf-8")
    monkeypatch.setattr(aq, "EXTERNAL_PRIOR_EVIDENCE", bad_prior)
    h3 = _harness(monkeypatch, root=root)
    h3.check_external_projects()
    assert h3.checks[0]["status"] == "UNKNOWN"

    empty_root = tmp_path / "empty-root"
    empty_root.mkdir()
    h4 = _harness(monkeypatch, root=empty_root)
    h4.check_external_projects()
    runtime_check = next(c for c in h4.checks if c["id"] == "runtime.live_environment")
    assert runtime_check["status"] == "UNKNOWN"


def test_check_evidence_controls_valid_and_rejections(monkeypatch) -> None:
    h = _harness(monkeypatch, root=ROOT)
    code_by_fixture = {
        "evidence_valid.json": None,
        "evidence_missing.json": ["MISSING_EVIDENCE"],
        "evidence_stale.json": ["STALE_EVIDENCE"],
        "evidence_wrong_sha.json": ["WRONG_SOURCE_SHA"],
        "evidence_pipeline_only_claim.json": ["PIPELINE_ONLY_CLAIM"],
        "evidence_docs_folder_claim.json": ["NON_INDEPENDENT_CLAIM"],
    }

    def fake_run_python(module, args, **kwargs):
        assert module == "tools.architecture_qualification"
        manifest = args[args.index("--manifest") + 1]
        name = Path(manifest).name
        codes = code_by_fixture[name]
        if codes is None:
            receipt = {
                "status": "ACCEPTED",
                "accepted": True,
                "verdict": "ACCEPTED",
                "summary": {"findings_count": 0},
                "findings": [],
            }
            return _proc(returncode=0, stdout=json.dumps(receipt)), f"verify {name}"
        receipt = {
            "status": "REJECTED",
            "accepted": False,
            "verdict": "REJECTED",
            "findings": [{"code": code} for code in codes],
        }
        return _proc(returncode=1, stdout=json.dumps(receipt)), f"verify {name}"

    h.run_python = fake_run_python
    result = h.check_evidence_controls()
    assert result == {"valid_control_ok": True}
    assert h.checks[-1]["status"] == "PASS"
    assert len(h.negative_controls) == 5
    assert all(c["rejected"] is True for c in h.negative_controls)

    # Unexpected valid acceptance / rejected fixture failure paths.
    h2 = _harness(monkeypatch, root=ROOT)
    h2.run_python = lambda module, args, **kw: (
        _proc(
            returncode=1,
            stdout=json.dumps({"status": "UNEXPECTED", "accepted": False, "findings": []}),
        ),
        "bad",
    )
    h2.check_evidence_controls()
    assert h2.checks[-1]["status"] == "FAIL"
    assert all(c["rejected"] is False for c in h2.negative_controls)


def test_check_remaining_dimensions_present_and_absent(monkeypatch, tmp_path) -> None:
    root = tmp_path / "full"
    (root / "tools").mkdir(parents=True)
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "docs" / "operations").mkdir(parents=True)
    (root / "tools" / "solid_governance.py").write_text("", encoding="utf-8")
    (root / "tools" / "context_continuity.py").write_text("", encoding="utf-8")
    (root / "tests" / "unit" / "test_solid_governance.py").write_text("", encoding="utf-8")
    (root / "tests" / "unit" / "test_context_continuity.py").write_text("", encoding="utf-8")
    (root / "docs" / "operations" / "READINESS_GATES.md").write_text("QUAL-13\n", encoding="utf-8")
    (root / "docs" / "operations" / "ENGINEERING_BACKLOG.md").write_text("QUAL-13\n", encoding="utf-8")
    h = _harness(monkeypatch, root=root)
    result = h.check_remaining_dimensions()
    assert result == {"solid_not_run": True, "context_not_run": True}
    statuses = {c["id"]: c["status"] for c in h.checks}
    assert statuses["solid.adapter_contracts"] == "NOT_RUN"
    assert statuses["context_continuity.compaction_staleness"] == "NOT_RUN"
    assert statuses["independent_acceptance.qualification_gates"] == "NOT_RUN"
    assert h.checks[0]["details"]["integrated_tool_found"] is True
    assert h.checks[2]["details"]["qual13_reference_present"] is True

    empty = tmp_path / "empty"
    empty.mkdir()
    h2 = _harness(monkeypatch, root=empty)
    h2.check_remaining_dimensions()
    assert h2.checks[0]["details"]["integrated_tool_found"] is False
    assert h2.checks[1]["details"]["integrated_tool_found"] is False
    assert h2.checks[2]["details"]["qual13_reference_present"] is False


# ---------------------------------------------------------------------------
# evidence verification, blockers, risks, summary, CLI
# ---------------------------------------------------------------------------


def test_manifest_verification_and_evaluation_delegation(monkeypatch, tmp_path) -> None:
    h = _harness(monkeypatch, root=tmp_path)
    captured: dict[str, object] = {}

    def fake_eval(manifest, **kwargs):
        captured.update(manifest=manifest, kwargs=kwargs)
        return {"status": "ACCEPTED", "accepted": True}, 0

    monkeypatch.setattr(aq, "_evaluate_evidence_manifest", fake_eval)
    manifest = tmp_path / "evidence.json"
    manifest.write_text('{"schema": "x"}\n', encoding="utf-8")
    receipt, rc = h.verify_manifest_file(manifest, expected_source_sha=SHA_A)
    assert receipt["accepted"] is True and rc == 0
    assert captured["manifest"] == {"schema": "x"}
    assert captured["kwargs"]["manifest_label"] == "evidence.json"
    assert captured["kwargs"]["expected_source_sha"] == SHA_A
    assert captured["kwargs"]["require_digest"] is True
    assert captured["kwargs"]["manifest_sha256"] == aq._sha256_bytes(manifest.read_bytes())

    outside = tmp_path.parent / f"{tmp_path.name}-outside-manifest.json"
    outside.write_text("{}", encoding="utf-8")
    try:
        h.verify_manifest_file(outside, expected_source_sha=SHA_A, require_digest=False)
        assert captured["kwargs"]["manifest_label"] == outside.name
        assert captured["kwargs"]["require_digest"] is False
        evaluation, eval_rc = h.evaluate_evidence_manifest(
            {"manifest": 1},
            manifest_sha256=SHA256,
            manifest_label="label.json",
            expected_source_sha=SHA_A,
            require_digest=False,
        )
        assert evaluation["status"] == "ACCEPTED" and eval_rc == 0
        assert captured["kwargs"]["schema"] is None
        assert captured["kwargs"]["task_id"] == aq.TASK_ID
    finally:
        outside.unlink(missing_ok=True)

    with pytest.raises(aq.QualificationInputError):
        h.verify_manifest_file(tmp_path / "missing.json", expected_source_sha=SHA_A)
    bad = tmp_path / "bad.json"
    bad.write_text("{broken", encoding="utf-8")
    with pytest.raises(aq.QualificationInputError):
        h.verify_manifest_file(bad, expected_source_sha=SHA_A)


def test_build_blockers_risks_and_evidence_refs(monkeypatch, tmp_path) -> None:
    root = tmp_path / "repo"
    (root / "architecture").mkdir(parents=True)
    (root / "contracts").mkdir(parents=True)
    (root / "tests" / "fixtures" / "architecture_qualification").mkdir(parents=True)
    (root / "contracts" / "independent-qualification.schema.json").write_text("{}", encoding="utf-8")
    (root / "tests" / "fixtures" / "architecture_qualification" / "evidence_target.txt").write_text(
        "x", encoding="utf-8"
    )
    (root / "tools").mkdir()
    (root / "tools" / "solid_governance.py").write_text("", encoding="utf-8")
    (root / "tools" / "context_continuity.py").write_text("", encoding="utf-8")
    h = _harness(monkeypatch, root=root)
    h.checks = [
        {"id": "module_architecture.baseline_debt", "status": "FAIL"},
        {"id": "module_architecture.ratchet", "status": "FAIL"},
        {"id": "architecture_governance.alphadev_baseline", "status": "FAIL"},
    ]
    dep = {
        "after": {"violation_count": 2, "module_cycle_count": 1, "context_cycle_count": 0},
        "new_violation_keys": ["module|tools.architecture_qualification|UNMAPPED_MODULE"],
        "missing_baseline_debt_keys": ["missing"],
        "dynamic_coupling": [{"source_module": "a.b"}],
    }
    blockers = h.build_blockers(dep)
    ids = {b["id"] for b in blockers}
    assert {"EX-02-RUNTIME", "LIVE-PROJECTS-01", "COVERAGE-01", "RELEASE-01", "ACCEPTANCE-01"} <= ids
    assert {"ARCH-DEBT-01", "ARCH-DEBT-02", "INTEGRATION-01"} <= ids
    hardcoded = next(b for b in blockers if b["id"] == "EX-02-RUNTIME")
    assert hardcoded["status"] == "BLOCKED"
    assert "SOLID V5 tool/tests are present" in next(b for b in blockers if b["id"] == "SOLID-01")["detail"]
    assert "Context continuity/compaction tooling is present" in next(b for b in blockers if b["id"] == "CONTEXT-01")["detail"]

    # Empty root + clean dependencies omit architecture/integration blockers and use absent messages.
    empty_root = tmp_path / "empty-repo"
    empty_root.mkdir()
    h2 = _harness(monkeypatch, root=empty_root)
    h2.checks = [
        {"id": "module_architecture.baseline_debt", "status": "PASS"},
        {"id": "module_architecture.ratchet", "status": "PASS"},
        {"id": "architecture_governance.alphadev_baseline", "status": "PASS"},
    ]
    blockers2 = h2.build_blockers({"after": {}})
    ids2 = {b["id"] for b in blockers2}
    assert "ARCH-DEBT-01" not in ids2
    assert "ARCH-DEBT-02" not in ids2
    assert "INTEGRATION-01" not in ids2
    assert "SOLID V5 adapter contract tool/tests are absent" in next(b for b in blockers2 if b["id"] == "SOLID-01")["detail"]
    assert "not integrated at base" in next(b for b in blockers2 if b["id"] == "CONTEXT-01")["detail"]

    # Dependency with only unmapped key still surfaces architecture debt + integration blocker.
    blockers3 = h2.build_blockers(
        {"after": {"violation_count": 0, "module_cycle_count": 0, "context_cycle_count": 0}, "new_violation_keys": ["module|tools.architecture_qualification|UNMAPPED_MODULE"]}
    )
    assert {"ARCH-DEBT-01", "INTEGRATION-01"} <= {b["id"] for b in blockers3}

    risks = h.build_risks()
    assert all({"id", "title", "severity", "detail", "evidence_refs"} <= set(r) for r in risks)
    assert any(r["id"] == "RISK-ARCH-02" for r in risks)
    refs = h.build_evidence_refs()
    by_id = {entry["id"]: entry for entry in refs}
    assert by_id["e-schema"]["sha256"] is not None
    assert by_id["e-evidence-target"]["sha256"] is not None
    assert by_id["e-prior-probe"]["sha256"] is None


def test_summary_local_component_status_and_render_text(monkeypatch) -> None:
    checks = [
        {"id": "a", "status": "PASS", "kind": "control", "required_for_qualification": True},
        {"id": "b", "status": "FAIL", "kind": "state", "required_for_qualification": True},
        {"id": "baseline_tests.x", "status": "NOT_RUN", "kind": "control", "required_for_qualification": True},
        {"id": "contracts.canon_invalid_yaml_real", "status": "NOT_RUN", "kind": "control", "required_for_qualification": False},
    ]
    controls = [{"rejected": True}, {"rejected": False}]
    summary = aq._summary(checks, controls, [{"id": "B"}], [{"id": "R"}])
    assert summary["checks_passed"] == 1
    assert summary["checks_failed"] == 1
    assert summary["required_checks_not_pass"] == 2
    assert summary["negative_controls_rejected"] == 1
    assert summary["blockers_total"] == 1

    good_controls = [{"rejected": True}]
    failing_control_check = [{"id": "x", "status": "FAIL", "kind": "control"}]
    assert aq._local_component_status([], controls, "PASS", {}) == "FAIL"
    assert aq._local_component_status(failing_control_check, good_controls, "PASS", {}) == "FAIL"
    assert aq._local_component_status([], good_controls, "PASS", {"skipped_by_flag": True}) == "PARTIAL"
    assert aq._local_component_status([], good_controls, "NOT_RUN", {"modules_passed": 8, "modules_total": 8}) == "PARTIAL"
    baseline_fail_checks = [
        {"id": "baseline_tests.test_module_architecture", "status": "FAIL", "kind": "control"},
        {"id": "module_architecture.ratchet", "status": "FAIL", "kind": "state", "details": {"new_violation_keys": ["module|tools.architecture_qualification|UNMAPPED_MODULE"]}},
    ]
    assert aq._local_component_status(
        baseline_fail_checks,
        good_controls,
        "PASS",
        {"modules_passed": 7, "modules_total": 8},
    ) == "PARTIAL"
    other_baseline_fail = [
        {"id": "baseline_tests.test_module_architecture", "status": "FAIL", "kind": "control"},
        {"id": "module_architecture.ratchet", "status": "PASS", "kind": "state", "details": {"new_violation_keys": []}},
    ]
    assert aq._local_component_status(
        other_baseline_fail,
        good_controls,
        "PASS",
        {"modules_passed": 7, "modules_total": 8},
    ) == "FAIL"
    assert aq._local_component_status([], good_controls, "FAIL", {"modules_passed": 8, "modules_total": 8}) == "FAIL"
    assert aq._local_component_status([], good_controls, "PASS", {"modules_passed": 8, "modules_total": 8}) == "PASS"

    rendered = aq.render_text(
        {
            "task_id": aq.TASK_ID,
            "task_version": aq.TASK_VERSION,
            "source_sha": SHA_A,
            "branch": "main",
            "source_state": {"worktree_clean": True},
            "observed_at": OBSERVED,
            "verdict": "NOT_QUALIFIED",
            "qualification_state": "ARCHITECTURE_QUALIFICATION_NOT_ACHIEVED",
            "verdict_detail": "detail",
            "local_governance_component": {"status": "PARTIAL"},
            "architecture_qualification_achieved": False,
            "platform_qualification_achieved": False,
            "checks": [{"status": "PASS", "id": "c1", "detail": "ok"}],
            "negative_controls": [{"rejected": True, "id": "n1", "observed_status": "FAIL", "detail": "rej"}],
            "blockers": [{"status": "BLOCKED", "id": "b1", "title": "title"}],
            "risks": [{"severity": "high", "id": "r1", "title": "risk"}],
        }
    )
    assert "Verdict: NOT_QUALIFIED" in rendered
    assert "[    PASS] c1: ok" in rendered
    assert "[REJECTED] n1" in rendered
    assert "[BLOCKED] b1: title" in rendered
    assert "[high] r1: risk" in rendered


def test_module_forwarding_helpers(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(aq, "load_json_schema", lambda root, name: {"root": str(root), "name": name})
    assert aq._load_schema(tmp_path) == {"root": str(tmp_path), "name": aq.SCHEMA_FILE}
    monkeypatch.setattr(aq, "_common_clean_env", lambda: {"clean": "1"})
    assert aq._clean_env() == {"clean": "1"}
    monkeypatch.setattr(aq, "run_command", lambda args, **kw: _proc(stdout="run"))
    assert aq._run(["x"]).stdout == "run"
    monkeypatch.setattr(aq, "_common_git", lambda root, *args, **kw: _proc(stdout="git"))
    assert aq._git(tmp_path, "status").stdout == "git"
    monkeypatch.setattr(aq, "_common_git_output", lambda root, *args, **kw: "out")
    assert aq._git_output(tmp_path, "rev-parse") == "out"
    monkeypatch.setattr(aq, "_common_git_commit_exists", lambda root, sha, **kw: True)
    assert aq._git_commit_exists(tmp_path, SHA_A) is True
    monkeypatch.setattr(aq, "_common_git_is_ancestor", lambda root, sha, ref, **kw: True)
    assert aq._git_is_ancestor(tmp_path, SHA_A) is True


def test_dispatch_verify_evidence_and_cli_main(monkeypatch, tmp_path, capsys) -> None:
    with pytest.raises(aq.QualificationInputError):
        aq._dispatch_verify_evidence(
            SimpleNamespace(root=str(tmp_path / "missing"), observed_at=None, source_sha=None, manifest="m.json", out=None, format="json", max_age_hours=24.0)
        )
    with pytest.raises(aq.QualificationInputError):
        aq._dispatch_verify_evidence(
            SimpleNamespace(root=str(tmp_path), observed_at="bad", source_sha=None, manifest="m.json", out=None, format="json", max_age_hours=24.0)
        )
    with pytest.raises(aq.QualificationInputError):
        aq._dispatch_verify_evidence(
            SimpleNamespace(root=str(tmp_path), observed_at=OBSERVED, source_sha="bad", manifest="m.json", out=None, format="json", max_age_hours=24.0)
        )
    monkeypatch.setattr(aq, "_git", lambda root, *args, **kw: _proc(returncode=1))
    with pytest.raises(aq.QualificationInputError):
        aq._dispatch_verify_evidence(
            SimpleNamespace(root=str(tmp_path), observed_at=OBSERVED, source_sha=None, manifest="m.json", out=None, format="json", max_age_hours=24.0)
        )
    monkeypatch.setattr(aq, "_git", lambda root, *args, **kw: _proc(stdout="not-a-sha\n"))
    with pytest.raises(aq.QualificationInputError):
        aq._dispatch_verify_evidence(
            SimpleNamespace(root=str(tmp_path), observed_at=OBSERVED, source_sha=None, manifest="m.json", out=None, format="json", max_age_hours=24.0)
        )
    monkeypatch.setattr(aq, "_git", lambda root, *args, **kw: _proc(stdout=SHA_A + "\n"))

    recorded: dict[str, object] = {}

    class StubHarness:
        def __init__(self, root, **kwargs):
            recorded["root"] = root
            recorded["kwargs"] = kwargs

        def verify_manifest_file(self, manifest, *, expected_source_sha):
            recorded["manifest"] = manifest
            recorded["expected_source_sha"] = expected_source_sha
            return (
                {
                    "status": "REJECTED",
                    "verdict": "REJECTED",
                    "findings": [{"severity": "high", "code": "C1", "message": "bad"}],
                },
                1,
            )

    monkeypatch.setattr(aq, "QualificationHarness", StubHarness)
    out_path = tmp_path / "out" / "receipt.json"
    rc = aq._dispatch_verify_evidence(
        SimpleNamespace(
            root=str(tmp_path),
            observed_at=OBSERVED,
            source_sha=None,
            manifest="m.json",
            out=str(out_path),
            format="text",
            max_age_hours=12.0,
        )
    )
    assert rc == 1
    assert recorded["expected_source_sha"] == SHA_A
    assert recorded["manifest"] == tmp_path / "m.json"
    assert out_path.is_file()
    assert "Evidence verification: REJECTED" in capsys.readouterr().out
    rc_json = aq._dispatch_verify_evidence(
        SimpleNamespace(
            root=str(tmp_path),
            observed_at=OBSERVED,
            source_sha=SHA_A,
            manifest=str(tmp_path / "m.json"),
            out=None,
            format="json",
            max_age_hours=12.0,
        )
    )
    assert rc_json == 1
    assert '"status": "REJECTED"' in capsys.readouterr().out

    # main() input error and qualify rendering/output paths.
    missing_root = tmp_path / "does-not-exist"
    assert aq.main(["qualify", "--root", str(missing_root)]) == 2
    err = json.loads(capsys.readouterr().out)
    assert err["status"] == "INPUT_ERROR"
    monkeypatch.setattr(
        aq,
        "_dispatch_verify_evidence",
        lambda args: (_ for _ in ()).throw(aq.QualificationInputError("verify failed")),
    )
    assert aq.main(["verify-evidence", "--root", str(tmp_path), "--manifest", "m.json"]) == 2
    assert "verify failed" in capsys.readouterr().out

    receipt = {"verdict": "NOT_QUALIFIED", "task_id": aq.TASK_ID}
    monkeypatch.setattr(aq, "qualify", lambda root, **kwargs: receipt)
    out_dir = tmp_path / "emit" / "nested"
    out_file = out_dir / "receipt.json"
    assert aq.main(["qualify", "--root", str(tmp_path), "--out", str(out_file), "--format", "json"]) == 1
    assert json.loads(out_file.read_text(encoding="utf-8"))["verdict"] == "NOT_QUALIFIED"
    assert '"verdict": "NOT_QUALIFIED"' in capsys.readouterr().out
    assert aq.main(["qualify", "--root", str(tmp_path), "--format", "text"]) == 1
    assert "Task:" in capsys.readouterr().out
    monkeypatch.setattr(aq, "qualify", lambda root, **kwargs: {"verdict": "QUALIFIED", "task_id": aq.TASK_ID})
    assert aq.main(["qualify", "--root", str(tmp_path), "--observed-at", OBSERVED, "--skip-baseline-tests", "--skip-replay"]) == 0
    capsys.readouterr()
