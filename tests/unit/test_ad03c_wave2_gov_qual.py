"""AD-03C Wave 2 in-process coverage for tools/governance_qualification.py.

Exercises the harness control/evaluation logic and CLI helpers directly in
process with fake subprocess and Git boundaries. Subprocess-only paths in the
existing integration tests are complemented here so coverage.py records the
governance qualification logic itself.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import governance_qualification as gq

ROOT = Path(__file__).resolve().parents[2]
SHA_A = "a" * 40
SHA_B = "b" * 40
SHA256 = "c" * 64
OBSERVED = "2026-12-24T00:00:00Z"


def _proc(stdout: str = "", stderr: str = "", returncode: int = 0) -> SimpleNamespace:
    return SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)


def _harness(monkeypatch, root: Path | None = None, **attrs) -> gq.GovernanceQualificationHarness:
    harness = gq.GovernanceQualificationHarness.__new__(gq.GovernanceQualificationHarness)
    defaults = {
        "root": Path(root) if root is not None else ROOT,
        "python_exe": "python3",
        "observed_at": OBSERVED,
        "max_age_hours": 24.0,
        "run_replay": False,
        "evidence_manifest": None,
        "baseline_sha": gq.BASE_BRANCH_COMMIT,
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
        "schema": None,
        "dependency_analysis": None,
        "yamL_interpreter": None,
        "project_profile": {
            "alphadev_yaml_present": False,
            "manifest_present": False,
            "real_repo_validation_status": "NOT_RUN",
            "real_repo_finding_codes": [],
            "real_repo_render_context_status": "NOT_RUN",
            "adoption_applied": False,
            "fixture_public_web_seo_verified": False,
            "unknowns": [],
        },
    }
    defaults.update(attrs)
    for key, value in defaults.items():
        setattr(harness, key, value)
    return harness


# ---------------------------------------------------------------------------
# helpers and constructor
# ---------------------------------------------------------------------------


def test_helpers_constructor_and_primitives(monkeypatch, tmp_path) -> None:
    calls: list[tuple] = []

    def fake_git(root, *args, **kwargs):
        calls.append((root, args))
        if args and args[0] == "ls-tree":
            return _proc(
                stdout=(
                    "100644 blob aaa\ttests/unit/test_one.py\n"
                    "100644 blob bbb\ttests/helpers/test_helper.py\n"
                    "100644 blob ccc\ttests/data/fixture.json\n"
                    "badline\n"
                    "short\tparts\n"
                )
            )
        if args and args[0] == "rev-parse":
            return _proc(stdout=SHA_A + "\n")
        return _proc()

    monkeypatch.setattr(gq, "_git", fake_git)
    files = gq._git_test_files(tmp_path, "HEAD")
    assert files == {
        "tests/unit/test_one.py": "aaa",
        "tests/helpers/test_helper.py": "bbb",
    }
    monkeypatch.setattr(gq, "_git", lambda *a, **k: _proc(returncode=1))
    assert gq._git_test_files(tmp_path, "HEAD") == {}

    monkeypatch.setattr(gq, "_git", fake_git)
    gq._git_init_fixed(tmp_path)
    assert ("init", "-q", "-b", "main") in [c[1] for c in calls]
    monkeypatch.setattr(gq, "_git", lambda root, *args, **kw: _proc(returncode=1, stderr="nothing to commit", stdout=""))
    gq._git_init_fixed(tmp_path)
    monkeypatch.setattr(gq, "_git", lambda root, *args, **kw: _proc(returncode=1, stderr="boom"))
    with pytest.raises(gq.QualificationInputError):
        gq._git_init_fixed(tmp_path)

    commit_calls: list[tuple] = []

    def commit_git(root, *args, **kwargs):
        commit_calls.append(args)
        if args[0] == "rev-parse":
            return _proc(stdout=SHA_A + "\n")
        return _proc()

    monkeypatch.setattr(gq, "_git", commit_git)
    assert gq._git_commit_all(tmp_path, "message") == SHA_A
    assert ("commit", "-q", "-m", "message") in commit_calls
    monkeypatch.setattr(gq, "_git", lambda root, *args, **kw: _proc(returncode=1, stderr="fail"))
    with pytest.raises(gq.QualificationInputError):
        gq._git_commit_all(tmp_path, "message")

    # Constructor validation + explicit/head/dirty branches.
    monkeypatch.setattr(gq, "_clean_env", lambda: {})
    monkeypatch.setattr(gq, "_load_schema", lambda root: {"schema": "stub"})
    monkeypatch.setattr(gq, "_git_output", lambda root, *args: "main")
    monkeypatch.setattr(gq, "_git", lambda root, *args, **kw: _proc(stdout=SHA_A + "\n"))
    with pytest.raises(gq.QualificationInputError):
        gq.GovernanceQualificationHarness(tmp_path, observed_at="bad")
    with pytest.raises(gq.QualificationInputError):
        gq.GovernanceQualificationHarness(tmp_path, observed_at=OBSERVED, max_age_hours=0)
    with pytest.raises(gq.QualificationInputError):
        gq.GovernanceQualificationHarness(tmp_path, observed_at=OBSERVED, baseline_sha="bad")
    monkeypatch.setattr(gq, "_git", lambda root, *args, **kw: _proc(returncode=1, stderr="no repo"))
    with pytest.raises(gq.QualificationInputError):
        gq.GovernanceQualificationHarness(tmp_path, observed_at=OBSERVED)
    monkeypatch.setattr(gq, "_git", lambda root, *args, **kw: _proc(stdout="bad\n"))
    with pytest.raises(gq.QualificationInputError):
        gq.GovernanceQualificationHarness(tmp_path, observed_at=OBSERVED)

    def status_git(root, *args, **kw):
        if args and args[0] == "status":
            return _proc(stdout="?? dirty.py\n")
        return _proc(stdout=SHA_A + "\n")

    monkeypatch.setattr(gq, "_git", status_git)
    with pytest.raises(gq.QualificationInputError):
        gq.GovernanceQualificationHarness(tmp_path, observed_at=OBSERVED, source_sha="bad")
    with pytest.raises(gq.QualificationInputError):
        gq.GovernanceQualificationHarness(tmp_path, observed_at=OBSERVED, source_sha=SHA_B)

    h = gq.GovernanceQualificationHarness(tmp_path, observed_at=OBSERVED)
    assert h.source_sha == SHA_A and h.source_sha_origin == "git_head"
    assert h.worktree_clean is False and h.dirty_entry_count == 1
    assert h.schema == {"schema": "stub"}
    assert h.project_profile["alphadev_yaml_present"] is False
    h2 = gq.GovernanceQualificationHarness(
        tmp_path, observed_at=OBSERVED, source_sha=SHA_A, python_exe="/custom/python"
    )
    assert h2.source_sha_origin == "explicit_matches_head"
    h3 = gq.GovernanceQualificationHarness(
        tmp_path, observed_at=OBSERVED, source_sha=SHA_B, enforce_source_matches_head=False
    )
    assert h3.source_sha_origin == "explicit"
    monkeypatch.setattr(gq, "_git_output", lambda root, *args: "")
    assert gq.GovernanceQualificationHarness(tmp_path, observed_at=OBSERVED).branch == "DETACHED"

    # Primitives: run_python, run_script, parsers, add_check/control, copy tree.
    harness = _harness(monkeypatch, root=tmp_path)
    captured: dict[str, object] = {}

    def fake_run(args, **kwargs):
        captured.update(args=args, kwargs=kwargs)
        return _proc(stdout='{"ok": true}')

    monkeypatch.setattr(gq, "_run", fake_run)
    proc, display = harness.run_python(
        "tools.example",
        ["a", "b"],
        display_args=["a", "<tmp>"],
        cwd=tmp_path,
        timeout=9,
        interpreter="/custom/py",
        display_interpreter="python3.15",
    )
    assert proc.returncode == 0
    assert captured["args"] == ["/custom/py", "-m", "tools.example", "a", "b"]
    assert captured["kwargs"]["timeout"] == 9
    assert display.startswith("python3.15 -m tools.example a ")
    assert harness.commands == [display]
    harness.run_python(
        "tools.example",
        ["a", "b"],
        display_args=["a", "<tmp>"],
        interpreter="/custom/py",
        display_interpreter="python3.15",
    )
    assert len(harness.commands) == 1

    script, script_display = harness.run_script(
        "scripts/example.py", ["--x", "1"], display_args=["--x", "1"], timeout=5
    )
    assert script.returncode == 0
    assert captured["args"] == ["python3", str(tmp_path / "scripts/example.py"), "--x", "1"]
    assert "scripts/example.py" in script_display
    assert len(harness.commands) == 2
    assert harness._parse_json(_proc(stdout='{"a": 1}')) == {"a": 1}
    assert harness._parse_json(_proc(stdout="[1]")) is None
    assert harness._parse_json(_proc(stdout="nope")) is None

    check = harness.add_check("id", "title", "cat", "control", "PASS", detail="ok", details={"a": 1})
    assert check["required_for_qualification"] is True
    control = harness.add_negative_control(
        "nid", "tool", "fixture", expected_outcome="FAIL", observed_status="FAIL",
        rejected=True, exit_code=1, detail="rej", command="cmd",
    )
    assert control["rejected"] is True
    src = tmp_path / "src_tree"
    src.mkdir()
    (src / "a.txt").write_text("x", encoding="utf-8")
    dest_td = tmp_path / "dest"
    dest_td.mkdir()
    copied = harness._copy_tree_to_temp("src_tree", dest_td, "copy")
    assert copied == dest_td / "copy"
    assert (copied / "a.txt").read_text(encoding="utf-8") == "x"


def test_check_preservation_pass_and_fail(monkeypatch, tmp_path) -> None:
    h = _harness(monkeypatch, root=tmp_path)
    monkeypatch.setattr(gq, "_git_commit_exists", lambda root, sha: True)
    monkeypatch.setattr(gq, "_git_is_ancestor", lambda root, sha, ref="HEAD": True)
    monkeypatch.setattr(gq, "_git_output", lambda root, *args: "subject")
    monkeypatch.setattr(gq, "_git_test_files", lambda root, rev: {"tests/unit/test_a.py": "h1"})
    result = h.check_preservation()
    assert result["all_required_commits_present_and_ancestors"] is True
    assert result["baseline_test_files_preserved"] is True
    assert result["worktree_clean"] is True
    assert all(c["status"] == "PASS" for c in h.checks)

    h2 = _harness(monkeypatch, root=tmp_path, worktree_clean=False, dirty_entry_count=2)
    monkeypatch.setattr(gq, "_git_commit_exists", lambda root, sha: False)
    monkeypatch.setattr(gq, "_git_is_ancestor", lambda root, sha, ref="HEAD": False)
    base = {"tests/unit/test_a.py": "h1", "tests/unit/test_b.py": "h2"}
    head = {"tests/unit/test_a.py": "changed"}
    monkeypatch.setattr(gq, "_git_test_files", lambda root, rev: base if rev == gq.BASE_COMMIT else head)
    result2 = h2.check_preservation()
    assert result2["all_required_commits_present_and_ancestors"] is False
    assert result2["baseline_test_files_missing"] == ["tests/unit/test_b.py"]
    assert result2["baseline_test_files_changed"] == ["tests/unit/test_a.py"]
    statuses = {c["id"]: c["status"] for c in h2.checks}
    assert statuses["preservation.required_commits"] == "FAIL"
    assert statuses["preservation.baseline_ancestor"] == "FAIL"
    assert statuses["preservation.worktree_clean"] == "FAIL"
    assert statuses["preservation.baseline_tests_preserved"] == "FAIL"


def test_yaml_interpreter_and_canon_contracts(monkeypatch) -> None:
    # _yaml_interpreter tries candidates, skips non-zero/empty output and finds working one.
    original_is_file = gq.Path.is_file
    monkeypatch.setattr(gq.Path, "is_file", lambda self, *args, **kwargs: True)
    h = _harness(monkeypatch, root=ROOT)
    responses = iter([_proc(returncode=1), _proc(returncode=0, stdout="6.0.3\n3.9.6\n")])
    monkeypatch.setattr(gq, "_run", lambda args, **kwargs: next(responses))
    exe, version = h._yaml_interpreter()
    assert exe == h.python_exe
    assert version == "6.0.3 (python 3.9.6)"
    responses = iter([_proc(returncode=1), _proc(returncode=0, stdout="")])
    monkeypatch.setattr(gq, "_run", lambda args, **kwargs: next(responses))
    assert h._yaml_interpreter() == (None, "unavailable")
    monkeypatch.setattr(gq, "_run", lambda args, **kwargs: _proc(returncode=0, stdout="6.0.3\n3.9.6\n"))
    exe_first, version_first = h._yaml_interpreter()
    assert exe_first == "/usr/bin/python3"
    assert version_first == "6.0.3 (python 3.9.6)"
    monkeypatch.setattr(gq, "_run", lambda args, **kwargs: _proc(returncode=1))
    assert h._yaml_interpreter() == (None, "unavailable")
    monkeypatch.setattr(gq.Path, "is_file", original_is_file)

    registry_payload = {
        "schema": "alphadev.canon-registry/1",
        "commit_sha": SHA_A,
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
            {"source_path": "AGENTS.md", "content_sha256": gq._sha256_file(ROOT / "AGENTS.md")},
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
                    "summary": {"skipped_secret_like": 1, "skipped_too_large": 1},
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
                return _proc(returncode=1, stdout=json.dumps({"status": "FAIL", "violations": [{"code": "YAML_DUPLICATE_KEY"}]})), "dup"
            if (repo / "policies" / "invalid.yaml").is_file():
                return _proc(returncode=1, stdout=json.dumps({"status": "FAIL", "violations": [{"code": "YAML_INVALID"}]})), "invalid yaml"
            return _proc(stdout=json.dumps({"status": "PASS", "violations": []})), "validate temp"
        if command == "diff":
            target = args[args.index("--target") + 1]
            if target.endswith("target-breaking.json"):
                return _proc(returncode=1, stdout=json.dumps({"status": "FAIL", "violations": [{"code": "API_PATH_REMOVED"}]})), "diff breaking"
            if target.endswith("breaking.json"):
                return _proc(returncode=1, stdout=json.dumps({"status": "FAIL", "violations": [{"code": "EVENT_SCHEMA_TYPE_CHANGED"}]})), "diff event breaking"
            summary = {"additive_changes": 1} if target.endswith("target-additive.json") else {}
            return _proc(stdout=json.dumps({"status": "PASS", "violations": [], "summary": summary})), "diff ok"
        if command == "verify":
            if "--client-manifest" in args:
                return _proc(returncode=1, stdout=json.dumps({"status": "FAIL", "violations": [{"code": "CLIENT_GENERATED_FROM_STALE"}]})), "verify client"
            return (
                _proc(
                    returncode=1,
                    stdout=json.dumps(
                        {"status": "FAIL", "violations": [{"code": "SOURCE_CONTENT_CHANGED"}, {"code": "STALE_REFERENCE"}]}
                    ),
                ),
                "verify stale",
            )
        raise AssertionError(args)

    monkeypatch.setattr(gq, "_git_init_fixed", lambda repo, message="x": None)
    h.run_python = fake_run_python
    h._yaml_interpreter = lambda: (None, "unavailable")
    h.check_canon_contracts()
    statuses = {c["id"]: c["status"] for c in h.checks}
    assert statuses["canon.discovery_real_repo"] == "PASS"
    assert statuses["canon.validation_real_repo"] == "NOT_RUN"
    assert statuses["canon.secret_large_skips"] == "PASS"
    assert statuses["contracts.openapi_additive_compatible"] == "PASS"
    assert statuses["contracts.event_compatible"] == "PASS"
    assert statuses["contracts.live_projects_unknown"] == "UNKNOWN"
    control_ids = {c["id"] for c in h.negative_controls}
    assert control_ids == {
        "nc.invalid_yaml",
        "nc.breaking_api_change",
        "nc.breaking_event_schema",
        "nc.stale_generated_client",
        "nc.stale_reference",
    }
    assert all(c["rejected"] is True for c in h.negative_controls)

    # PyYAML interpreter branch adds real validation and real-YAML negative control.
    h2 = _harness(monkeypatch, root=ROOT)
    h2.run_python = fake_run_python
    h2._yaml_interpreter = lambda: ("/usr/bin/python3", "6.0.3 (python 3.9.6)")
    h2.check_canon_contracts()
    statuses2 = {c["id"]: c["status"] for c in h2.checks}
    assert statuses2["canon.validation_real_repo"] == "PASS"
    assert "nc.invalid_yaml_real_pyyaml" in {c["id"] for c in h2.negative_controls}
    assert len(h2.negative_controls) == 6
    assert all(c["rejected"] is True for c in h2.negative_controls)

    # Mismatched record digest fails discovery and discovery failure still records controls.
    bad_payload = json.loads(json.dumps(registry_payload))
    bad_payload["records"][0]["content_sha256"] = "f" * 64
    h3 = _harness(monkeypatch, root=ROOT)
    h3._yaml_interpreter = lambda: (None, "unavailable")

    def bad_run_python(module, args, **kwargs):
        if args[0] == "discover" and args[args.index("--repo") + 1] == ".":
            return _proc(stdout=json.dumps(bad_payload)), "discover mismatch"
        if args[0] == "discover":
            return _proc(returncode=1, stderr="discover failed"), "discover fail"
        return fake_run_python(module, args, **kwargs)

    h3.run_python = bad_run_python
    h3.check_canon_contracts()
    statuses3 = {c["id"]: c["status"] for c in h3.checks}
    assert statuses3["canon.discovery_real_repo"] == "FAIL"
    stale = next(c for c in h3.negative_controls if c["id"] in ("nc.stale_generated_client", "nc.stale_reference"))
    assert stale["rejected"] is False


def test_check_project_profile_missing_and_adopted_paths(monkeypatch, tmp_path) -> None:
    fixture_tree = ROOT / "tests" / "fixtures" / "project_standard" / "existing_project"
    root = tmp_path / "repo"
    fixture_dest = root / "tests" / "fixtures" / "project_standard" / "existing_project"
    fixture_dest.parent.mkdir(parents=True)
    shutil.copytree(fixture_tree, fixture_dest)
    (root / "alphadev.yaml").write_text("profile: utility\n", encoding="utf-8")
    (root / ".alphadev").mkdir()
    (root / ".alphadev" / "manifest.json").write_text("{}\n", encoding="utf-8")

    def make_public_web(target: Path) -> None:
        target.mkdir(parents=True, exist_ok=True)
        (target / "alphadev.yaml").write_text(
            json.dumps(
                {
                    "roles": [
                        {
                            "id": "growth-seo",
                            "required": True,
                            "required_for_project": True,
                            "mandatory_for_profiles": ["public-web"],
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        (target / ".alphadev").mkdir(parents=True, exist_ok=True)
        (target / ".alphadev" / "manifest.json").write_text("{}\n", encoding="utf-8")
        (target / "architecture").mkdir(exist_ok=True)
        (target / "architecture" / "profile.json").write_text("{}\n", encoding="utf-8")
        (target / "agents").mkdir(exist_ok=True)
        (target / "agents" / "roles.json").write_text(
            json.dumps({"roles": [{"id": "growth-seo", "required_for_project": True, "mandatory_for_profiles": ["public-web"]}]}),
            encoding="utf-8",
        )
        (target / "AGENTS.md").write_text("# Public Web SEO Mandate\n", encoding="utf-8")
        (target / "ci").mkdir(exist_ok=True)
        (target / "ci" / "gates.json").write_text("{}\n", encoding="utf-8")

    def fake_run_python(module, args, **kwargs):
        if module == "tools.architecture_governance":
            return _proc(returncode=0, stdout="valid"), "arch profile"
        assert module == "tools.project_standard"
        command = args[0]
        target = Path(args[args.index("--target") + 1])
        if command == "validate" and target == Path("."):
            return _proc(returncode=0, stdout=json.dumps({"status": "PASS", "findings": []})), "validate real"
        if command == "render-context" and target == Path("."):
            return (
                _proc(returncode=0, stdout=json.dumps({"status": "PASS", "profile_ref": "p", "manifest_ref": "m"})),
                "render real",
            )
        if command == "init":
            make_public_web(target)
            return _proc(returncode=0, stdout=json.dumps({"status": "OK"})), "init"
        if command == "validate":
            profile_doc = json.loads((target / "alphadev.yaml").read_text(encoding="utf-8"))
            seo = next(r for r in profile_doc["roles"] if r["id"] == "growth-seo")
            if seo.get("required") is False:
                return (
                    _proc(returncode=1, stdout=json.dumps({"status": "FAIL", "findings": [{"code": "PUBLIC_WEB_SEO_ROLE_REQUIRED"}]})),
                    "validate missing seo",
                )
            return _proc(returncode=0, stdout=json.dumps({"status": "PASS", "findings": []})), "validate fixture"
        if command == "render-context":
            return (
                _proc(returncode=0, stdout=json.dumps({"status": "PASS", "schema": "alphadev.project-context/1"})),
                "render fixture",
            )
        if command == "adopt":
            doc = {
                "status": "OK",
                "mode": "dry-run",
                "write": False,
                "delta": {"planned_creates": ["a", "b"]},
                "preserved_existing": ["keep.txt"],
                "unknown_paths": ["x"],
            }
            return _proc(returncode=0, stdout=json.dumps(doc)), "adopt"
        raise AssertionError(args)

    h = _harness(monkeypatch, root=root)
    h.run_python = fake_run_python
    h.check_project_profile()
    statuses = {c["id"]: c["status"] for c in h.checks}
    assert statuses["project_profile.real_repo"] == "PASS"
    assert statuses["project_profile.public_web_fixture"] == "PASS"
    assert statuses["project_profile.existing_adoption_dry_run"] == "PASS"
    assert h.project_profile["adoption_applied"] is True
    assert h.project_profile["fixture_public_web_seo_verified"] is True
    assert len(h.negative_controls) == 1
    assert h.negative_controls[0]["rejected"] is True

    # Missing real adoption path reports NOT_RUN, and failures report UNKNOWN/FAIL.
    missing_root = tmp_path / "missing-repo"
    missing_fixture = missing_root / "tests" / "fixtures" / "project_standard" / "existing_project"
    missing_fixture.parent.mkdir(parents=True)
    shutil.copytree(fixture_tree, missing_fixture)

    def missing_run_python(module, args, **kwargs):
        if module == "tools.architecture_governance":
            return _proc(returncode=0, stdout="valid"), "arch"
        command = args[0]
        target = Path(args[args.index("--target") + 1])
        if command == "validate" and target == Path("."):
            return (
                _proc(
                    returncode=1,
                    stdout=json.dumps(
                        {"status": "FAIL", "findings": [{"code": "PROFILE_INVALID"}, {"code": "MANIFEST_MISSING"}]}
                    ),
                ),
                "validate missing",
            )
        if command == "render-context" and target == Path("."):
            return _proc(returncode=2, stdout=json.dumps({"status": "FAIL"})), "render missing"
        if command == "init":
            make_public_web(target)
            return _proc(returncode=0, stdout=json.dumps({"status": "OK"})), "init"
        if command == "validate":
            return _proc(returncode=0, stdout=json.dumps({"status": "PASS", "findings": []})), "validate"
        if command == "render-context":
            return (
                _proc(returncode=0, stdout=json.dumps({"status": "PASS", "schema": "alphadev.project-context/1"})),
                "render",
            )
        if command == "adopt":
            return (
                _proc(
                    returncode=0,
                    stdout=json.dumps(
                        {"status": "OK", "write": False, "delta": {"planned_creates": ["a"]}, "preserved_existing": ["b"], "unknown_paths": ["c"]}
                    ),
                ),
                "adopt",
            )
        raise AssertionError(args)

    h2 = _harness(monkeypatch, root=missing_root)
    h2.run_python = missing_run_python
    h2.check_project_profile()
    statuses2 = {c["id"]: c["status"] for c in h2.checks}
    assert statuses2["project_profile.real_repo"] == "NOT_RUN"
    assert statuses2["project_profile.public_web_fixture"] == "PASS"
    assert h2.project_profile["adoption_applied"] is False

    # Unexpected shapes -> UNKNOWN real check and failed fixtures/controls.
    h3 = _harness(monkeypatch, root=missing_root)

    def weird_run_python(module, args, **kwargs):
        if "init" in args:
            create_target = Path(args[args.index("--target") + 1])
            create_target.mkdir(parents=True, exist_ok=True)
            (create_target / "alphadev.yaml").write_text(
                json.dumps({"roles": [{"id": "growth-seo"}]}), encoding="utf-8"
            )
        return _proc(returncode=3, stdout=json.dumps({"status": "WEIRD", "findings": []})), "weird"

    h3.run_python = weird_run_python
    h3.check_project_profile()
    statuses3 = {c["id"]: c["status"] for c in h3.checks}
    assert statuses3["project_profile.real_repo"] == "UNKNOWN"
    assert statuses3["project_profile.public_web_fixture"] == "FAIL"
    assert statuses3["project_profile.existing_adoption_dry_run"] == "FAIL"
    assert h3.negative_controls[0]["rejected"] is False


# ---------------------------------------------------------------------------
# database, architecture/solid, coverage checks
# ---------------------------------------------------------------------------


def test_check_database_static_replay_and_controls(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(gq, "_git_init_fixed", lambda repo, message="x": None)
    probe = tmp_path / "x2b-db-probe.json"
    probe.write_text(
        json.dumps(
            {
                "status": "PARTIAL",
                "static_probe": {
                    "destructive_findings_total": 82,
                    "transaction_wrapped_count": 46,
                    "transaction_unwrapped_versions": [],
                    "parse_warnings_total": 0,
                },
                "registry_facts": {
                    "postgres_migration_version": 46,
                    "registered_migration_count": 46,
                    "manifest_registry_sha256_matches": True,
                },
                "database_execution": {
                    "live_db_mutated": False,
                    "live_probe_status": "NOT_RUN",
                },
            }
        ),
        encoding="utf-8",
    )
    evidence = dict(gq.EXTERNAL_PRIOR_EVIDENCE)
    evidence["db_probe"] = probe
    monkeypatch.setattr(gq, "EXTERNAL_PRIOR_EVIDENCE", evidence)

    def fake_run_python(module, args, **kwargs):
        if module == "tools.database_governance":
            if any(str(a).endswith("observed-drift.json") for a in args):
                return _proc(returncode=1, stdout=json.dumps({"status": "FAIL", "violations": [{"code": "SCHEMA_DRIFT_COLUMN_TYPE"}]})), "db drift"
            if "--manifest" in args:
                receipt = {
                    "status": "PASS",
                    "violations": [],
                    "live_inspection": {"status": "NOT_RUN"},
                }
                return _proc(stdout=json.dumps(receipt)), "db fixture"
            if "--migrations-dir" in args:
                migrations = args[args.index("--migrations-dir") + 1]
                if "destructive" in migrations:
                    code = "DESTRUCTIVE_CHANGE_UNAPPROVED"
                elif "--approvals" in args:
                    code = "UPGRADE_COLUMN_TYPE_INCOMPATIBLE"
                else:
                    code = "CRITICAL_CONSTRAINT_MISSING"
                return _proc(returncode=1, stdout=json.dumps({"status": "FAIL", "violations": [{"code": code}]})), "db negative"
            if "--observed-catalog" in args:
                return _proc(returncode=1, stdout=json.dumps({"status": "FAIL", "violations": [{"code": "SCHEMA_DRIFT_COLUMN_TYPE"}]})), "db drift"
            raise AssertionError(args)
        assert module == "tools.data_boundaries"
        if "replay" in args:
            if "--output" in args:
                out = Path(args[args.index("--output") + 1])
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
                out.write_text(json.dumps(receipt), encoding="utf-8")
                return _proc(stdout=json.dumps(receipt)), "replay"
            receipt = {
                "status": "PASS",
                "disposable_replay": {
                    "status": "PASS",
                    "cleanup_removed": True,
                    "existing_server_used": False,
                    "network_listener": False,
                },
                "checks": [{"id": "x", "status": "PASS"}] * 21,
            }
            return _proc(stdout=json.dumps(receipt)), "replay stdout"
        repo_arg = args[args.index("--root") + 1]
        if repo_arg == ".":
            receipt = {
                "status": "PASS",
                "summary": {"violations": 0, "checks_failed": 0, "checks_passed": 5, "checks_total": 5},
                "checks": [{"id": "sql.xplan_task_authority", "status": "PASS"}],
            }
            return _proc(stdout=json.dumps(receipt)), "db static"
        receipt = {
            "status": "FAIL",
            "violations": [
                {"code": "CROSS_MODULE_WRITE_GRANT"},
                {"code": "MISSING_MIGRATION_FILE"},
                {"code": "XPLAN_WRITABLE_STATE_COLUMNS"},
            ],
        }
        return _proc(returncode=1, stdout=json.dumps(receipt)), "db negative boundaries"

    h = _harness(monkeypatch, root=ROOT, run_replay=True)
    h.run_python = fake_run_python
    assert h.check_database() == "PASS"
    statuses = {c["id"]: c["status"] for c in h.checks}
    assert statuses["database.governance_fixtures"] == "PASS"
    assert statuses["database.data_boundaries_static"] == "PASS"
    assert statuses["database.data_boundaries_replay"] == "PASS"
    assert statuses["database.x2b_probe_evidence"] == "NOT_RUN"
    assert len(h.negative_controls) == 7
    assert all(c["rejected"] is True for c in h.negative_controls)
    probe_check = next(c for c in h.checks if c["id"] == "database.x2b_probe_evidence")
    assert probe_check["details"]["registered_migration_count"] == 46
    replay_check = next(c for c in h.checks if c["id"] == "database.data_boundaries_replay")
    assert len(replay_check["details"]["required_replay_checks_passed"]) == 5
    assert replay_check["details"]["leftover_clusters"] == []
    assert replay_check["details"]["temp_cleanup_ok"] is True
    assert replay_check["details"]["live_db_touched"] is False

    # Skip replay and missing probe file branches.
    evidence_missing = dict(evidence)
    evidence_missing["db_probe"] = tmp_path / "absent-probe.json"
    monkeypatch.setattr(gq, "EXTERNAL_PRIOR_EVIDENCE", evidence_missing)
    h2 = _harness(monkeypatch, root=ROOT, run_replay=False)
    h2.run_python = fake_run_python
    assert h2.check_database() == "NOT_RUN"
    replay2 = next(c for c in h2.checks if c["id"] == "database.data_boundaries_replay")
    assert replay2["status"] == "NOT_RUN"
    assert replay2["details"] == {"skipped_by_flag": True}
    probe2 = next(c for c in h2.checks if c["id"] == "database.x2b_probe_evidence")
    assert probe2["details"]["present"] is False


def test_check_architecture_and_solid_matrix(monkeypatch) -> None:
    monkeypatch.setattr(gq, "_git_init_fixed", lambda repo, message="x": None)
    monkeypatch.setattr(gq, "_git_output", lambda root, *args: SHA_A)
    h = _harness(monkeypatch, root=ROOT)
    last_copied = {"rel": ""}
    original_copy = h._copy_tree_to_temp

    def tracking_copy(rel, td, name="repo"):
        last_copied["rel"] = rel
        return original_copy(rel, td, name)

    h._copy_tree_to_temp = tracking_copy

    def fake_arch_fixture(fixture_rel, *, mutate_profile=None, profile_rel="profile.json"):
        if "valid_hexagonal" in fixture_rel:
            return 0, "arch valid", {"status": "PASS", "violations": []}
        if "approved_exception" in fixture_rel:
            if mutate_profile is not None:
                return 1, "arch mutated", {"status": "FAIL", "violations": [{"code": "FORBIDDEN_DEPENDENCY"}]}
            return (
                0,
                "arch approved",
                {"status": "PASS", "violations": [], "details": {"exceptions": {"applied": [{"id": "EXC-1"}]}}},
            )
        if "forbidden_dependency" in fixture_rel:
            return 1, "arch forbidden", {"status": "FAIL", "violations": [{"code": "FORBIDDEN_DEPENDENCY"}]}
        if "circular_dependency" in fixture_rel:
            return 1, "arch circular", {"status": "FAIL", "violations": [{"code": "CIRCULAR_DEPENDENCY"}]}
        if "infrastructure_leak" in fixture_rel:
            return 1, "arch leak", {"status": "FAIL", "violations": [{"code": "DOMAIN_IO_LEAK"}]}
        return 1, "arch unknown", {"status": "FAIL", "violations": []}

    h._arch_fixture = fake_arch_fixture

    def fake_run_python(module, args, **kwargs):
        if module == "tools.architecture_governance":
            profile = args[args.index("--profile") + 1] if "--profile" in args else ""
            if "invalid_profile" in profile:
                return _proc(returncode=2, stderr="ProfileError: invalid"), "arch invalid profile"
            return _proc(stdout=json.dumps({"status": "PASS", "violations": []})), "arch real"
        if module == "tools.module_architecture":
            if args[0] == "inventory":
                payload = {
                    "summary": {
                        "module_count": 10,
                        "module_edge_count": 4,
                        "violation_count": 0,
                        "module_cycle_count": 0,
                        "context_cycle_count": 0,
                    },
                    "violations": [],
                    "internal_edges": [],
                }
                return _proc(stdout=json.dumps(payload)), "module inventory"
            return (
                _proc(
                    stdout=json.dumps(
                        {
                            "status": "PASS",
                            "baseline_comparison": {
                                "ratchet_ok": True,
                                "new_violation_keys": [],
                                "resolved_violation_keys": [],
                                "update": "none",
                                "baseline_violation_count": 0,
                                "current_violation_count": 0,
                                "new_violation_count": 0,
                            },
                        }
                    )
                ),
                "module check",
            )
        assert module == "tools.solid_governance"
        if args[0] == "validate-policy":
            return (
                _proc(
                    stdout=json.dumps(
                        {
                            "valid": True,
                            "principles": [{} for _ in range(11)],
                            "profiles": {},
                            "solid_compliance_percentage": None,
                        }
                    )
                ),
                "solid policy",
            )
        if args[0] == "check":
            root_arg = args[args.index("--root") + 1]
            if root_arg == ".":
                return (
                    _proc(
                        returncode=1,
                        stdout=json.dumps(
                            {
                                "status": "FAIL",
                                "findings": [{"code": "SOLID_FINDING"}],
                                "baseline_comparison": {"new_violation_count": 0, "ratchet_ok": True},
                                "claims": {"solid_compliance_percentage": None},
                            }
                        ),
                    ),
                    "solid real",
                )
            if "forbidden_domain_import" in last_copied["rel"]:
                return (
                    _proc(
                        returncode=1,
                        stdout=json.dumps(
                            {
                                "status": "FAIL",
                                "findings": [{"code": "FORBIDDEN_DEPENDENCY"}, {"code": "DOMAIN_IO_LEAK"}],
                                "claims": {"solid_compliance_percentage": None},
                            }
                        ),
                    ),
                    "solid forbidden",
                )
            return (
                _proc(
                    stdout=json.dumps(
                        {
                            "status": "PASS",
                            "findings": [],
                            "source_sha": SHA_A,
                            "claims": {
                                "solid_compliance_percentage": None,
                                "solid_compliance_claimed": False,
                            },
                            "checks": [{"id": "adapter", "status": "PASS"}],
                        }
                    )
                ),
                "solid valid",
            )
        raise AssertionError(args)

    h.run_python = fake_run_python
    result = h.check_architecture_and_solid()
    assert result["architecture_baseline_status"] == "FAIL"
    statuses = {c["id"]: c["status"] for c in h.checks}
    assert statuses["architecture.valid_fixture"] == "PASS"
    assert statuses["architecture.approved_exception"] == "PASS"
    assert statuses["architecture.alphadev_baseline"] == "PASS"
    assert statuses["module_architecture.baseline_debt"] == "PASS"
    assert statuses["module_architecture.ratchet"] == "PASS"
    assert statuses["solid.policy_valid"] == "PASS"
    assert statuses["solid.valid_hexagonal"] == "PASS"
    assert statuses["solid.adapter_contracts"] == "PASS"
    assert statuses["solid.real_repo_probe"] == "FAIL"
    control_ids = {c["id"] for c in h.negative_controls}
    assert control_ids == {
        "nc.forbidden_domain_dependency",
        "nc.circular_dependency",
        "nc.infrastructure_leak",
        "nc.expired_exception",
        "nc.out_of_scope_exception",
        "nc.invalid_architecture_profile",
        "nc.solid_forbidden_domain_import",
        "nc.solid_incompatible_adapter",
    }
    assert all(c["rejected"] is True for c in h.negative_controls)
    assert h.dependency_analysis is not None
    assert h.dependency_analysis["after"]["module_count"] == 10


def test_arch_helpers_and_solid_adapter_error(monkeypatch, tmp_path) -> None:
    h = _harness(monkeypatch, root=ROOT)
    h.run_python = lambda module, args, **kw: (_proc(stdout=json.dumps({"status": "PASS"})), "cmd")
    proc, cmd, receipt = h._run_arch(".", "profile.json", display_repo=".", display_profile="profile.json")
    assert receipt == {"status": "PASS"} and cmd == "cmd"

    monkeypatch.setattr(gq, "_git_init_fixed", lambda repo, message="x": None)
    observed_profiles = []

    def fake_run_python(module, args, **kwargs):
        profile_path = Path(args[args.index("--profile") + 1])
        observed_profiles.append(json.loads(profile_path.read_text(encoding="utf-8")))
        return _proc(stdout=json.dumps({"status": "PASS", "violations": []})), "arch"

    h2 = _harness(monkeypatch, root=ROOT)
    h2.run_python = fake_run_python
    rc, cmd, receipt = h2._arch_fixture("tests/fixtures/architecture_governance/valid_hexagonal")
    assert rc == 0 and receipt["status"] == "PASS"
    assert observed_profiles[0].get("mutated") is None
    rc2, _, _ = h2._arch_fixture(
        "tests/fixtures/architecture_governance/valid_hexagonal",
        mutate_profile=lambda profile: profile.__setitem__("mutated", True),
    )
    assert rc2 == 0 and observed_profiles[1]["mutated"] is True

    monkeypatch.setattr(
        gq.importlib,
        "import_module",
        lambda name: (_ for _ in ()).throw(RuntimeError("import boom")),
    )
    failure = h2._run_solid_adapter_controls()
    assert failure["ok"] is False
    assert "RuntimeError: import boom" in failure["error"]


def test_check_coverage_fixtures_controls_and_evidence(monkeypatch, tmp_path) -> None:
    coverage_receipt = tmp_path / "module-coverage.json"
    coverage_receipt.write_text(
        json.dumps(
            {
                "status": "FAIL",
                "gate_status": "FAIL",
                "source_sha": SHA_B,
                "project_id": "alpha-wiki-creator",
                "breakouts": {
                    "line": {"covered": 1533, "total": 2187, "percentage": 70.1},
                    "branch": {"covered": 762, "total": 1258, "percentage": 60.57},
                },
            }
        ),
        encoding="utf-8",
    )
    evidence = dict(gq.EXTERNAL_PRIOR_EVIDENCE)
    evidence["coverage_receipt"] = coverage_receipt
    monkeypatch.setattr(gq, "EXTERNAL_PRIOR_EVIDENCE", evidence)
    h = _harness(monkeypatch, root=ROOT)
    expected = {
        "coverage_py_report.json": (80.0, 12, 15),
        "cobertura_report.xml": (83.33, 5, 6),
        "lcov.info": (75.0, 6, 8),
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
            return _proc(stdout=json.dumps({"status": "PASS"})), "baseline"
        if "--policy" in args:
            policy = args[args.index("--policy") + 1]
            if policy.endswith("policy_strict_thresholds.json"):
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
            if policy.endswith("policy_partial_approval.json"):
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
            if "policy-critical-module" in policy:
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
                                "diagnostics": ["counts only"],
                            }
                        )
                    ),
                    "counts",
                )
            if report in expected:
                pct, num, den = expected[report]
                receipt = {
                    "status": "VALUE",
                    "gate_status": "PASS",
                    "summary": {
                        "status": "VALUE",
                        "percentage": pct,
                        "numerator": num,
                        "denominator": den,
                        "covered": num,
                        "total": den,
                    },
                }
                return _proc(stdout=json.dumps(receipt)), f"fixture {report}"
        return (
            _proc(
                stdout=json.dumps(
                    {
                        "status": "NOT_RUN",
                        "gate_status": "NOT_RUN",
                        "summary": {"percentage": None, "numerator": None},
                    }
                )
            ),
            "no report",
        )

    h.run_python = fake_run_python
    monkeypatch.setattr(gq, "_run", lambda args, **kwargs: _proc(returncode=0, stdout=""))
    h.check_coverage()
    statuses = {c["id"]: c["status"] for c in h.checks}
    assert statuses["coverage.fixture_formats"] == "PASS"
    assert statuses["coverage.changed_lines"] == "PASS"
    assert statuses["coverage.missing_report_and_real_project"] == "NOT_RUN"
    assert statuses["coverage.module_scoped_evidence"] == "FAIL"
    assert len(h.negative_controls) == 5
    assert all(c["rejected"] is True for c in h.negative_controls)

    # Missing module-scoped evidence and unexpected tracked coverage file.
    evidence_missing = dict(evidence)
    evidence_missing["coverage_receipt"] = tmp_path / "missing-coverage.json"
    monkeypatch.setattr(gq, "EXTERNAL_PRIOR_EVIDENCE", evidence_missing)
    monkeypatch.setattr(gq, "_run", lambda args, **kwargs: _proc(returncode=0, stdout="coverage.xml\n"))
    h2 = _harness(monkeypatch, root=ROOT)
    h2.run_python = fake_run_python
    h2.check_coverage()
    statuses2 = {c["id"]: c["status"] for c in h2.checks}
    assert statuses2["coverage.missing_report_and_real_project"] == "UNKNOWN"
    assert statuses2["coverage.module_scoped_evidence"] == "UNKNOWN"

    # Unparseable fixture reports fail the fixture control and baseline regression control.
    h3 = _harness(monkeypatch, root=ROOT)
    h3.run_python = lambda module, args, **kw: (
        _proc(returncode=0, stdout=json.dumps({"status": "WEIRD", "summary": {}})),
        "bad",
    )
    monkeypatch.setattr(gq, "_run", lambda args, **kwargs: _proc(returncode=0, stdout=""))
    h3.check_coverage()
    statuses3 = {c["id"]: c["status"] for c in h3.checks}
    assert statuses3["coverage.fixture_formats"] == "FAIL"
    assert statuses3["coverage.changed_lines"] == "FAIL"
    assert all(c["rejected"] is False for c in h3.negative_controls)


# ---------------------------------------------------------------------------
# context continuity, console, release BOM
# ---------------------------------------------------------------------------


def test_check_context_continuity_full_matrix(monkeypatch) -> None:
    monkeypatch.setattr(gq, "_git_init_fixed", lambda repo, message="x": None)
    monkeypatch.setattr(gq, "_git_commit_all", lambda repo, message: SHA_B)
    monkeypatch.setattr(gq, "_git_output", lambda root, *args: SHA_A)
    entries = [
        ("nc.changed_sql_invalidation", "sql_schema_revision", "sql_dependency_check", "sql"),
        ("nc.changed_architecture_invalidation", "architecture_profile_revision", "architecture_dependency_check", "architecture_rules"),
        ("nc.changed_coverage_invalidation", "coverage_policy_revision", "coverage_policy_reload", "coverage_policy"),
    ]

    def make_harness(pytest_available: bool) -> gq.GovernanceQualificationHarness:
        h = _harness(monkeypatch, root=ROOT)

        def init_repo(td: Path):
            repo = td / "repo"
            repo.mkdir(parents=True, exist_ok=True)
            (repo / "contracts").mkdir(exist_ok=True)
            (repo / "contracts" / "openapi.json").write_text("{}\n", encoding="utf-8")
            return repo, SHA_A

        def create_checkpoint(binding, path: Path):
            checkpoint = {
                "revisions_digest": "d" * 64,
                "revisions": {"contract_revisions": {"openapi": {"revision": "r1"}}},
            }
            path.write_text(json.dumps(checkpoint), encoding="utf-8")
            return checkpoint

        h._init_context_repo = init_repo
        h._make_context_binding = lambda repo, base_sha, **overrides: {
            "alpha_wiki_context": {"freshness": "STALE", "authority": "HISTORICAL_NON_AUTHORITATIVE"},
            "freshness": {"canon_status": "CURRENT"},
        }
        h._create_context_checkpoint = create_checkpoint
        state = {"resume": 0, "delta": 0}

        def fake_run_python(module, args, **kwargs):
            assert module == "tools.context_continuity"
            command = args[0]
            if command == "validate":
                return _proc(stdout=json.dumps({"status": "PASS"})), f"validate {args[1]}"
            if command == "delta":
                _, invalidated, checks, category = entries[state["delta"]]
                state["delta"] += 1
                return (
                    _proc(stdout=json.dumps({"categories": [category], "invalidates": [invalidated]})),
                    "delta",
                )
            assert command == "resume"
            state["resume"] += 1
            n = state["resume"]
            if n == 1:
                receipt = {
                    "status": "PASS",
                    "decision": "RESUME",
                    "compaction": True,
                    "effective_revisions_digest": "d" * 64,
                    "effective_revisions": {"contract_revisions": {"openapi": {"revision": "r1"}}},
                    "acceptance_gate": {"status": "PENDING"},
                }
                return _proc(stdout=json.dumps(receipt)), "resume pass"
            if n == 2:
                receipt = {
                    "status": "BLOCKED",
                    "decision": "BLOCK",
                    "reason_code": "RECONCILIATION_REQUIRED",
                    "context_status": "STALE",
                    "invalidated": ["contract_revisions.openapi"],
                    "blockers": [],
                }
                return _proc(returncode=1, stdout=json.dumps(receipt)), "resume stale"
            if n == 3:
                receipt = {
                    "status": "BLOCKED",
                    "decision": "BLOCK",
                    "bypass_attempt": True,
                    "blockers": [{"code": "ACCEPTANCE_GATE_BYPASS_BLOCKED"}],
                    "acceptance_gate": {"status": "PENDING"},
                    "acceptance_gate_effective_status": "PENDING",
                }
                return _proc(returncode=1, stdout=json.dumps(receipt)), "resume accept"
            _, invalidated, checks, _category = entries[n - 4]
            receipt = {
                "status": "BLOCKED",
                "context_status": "STALE",
                "invalidated": [invalidated],
                "required_checks": [checks],
                "blockers": [],
            }
            return _proc(returncode=1, stdout=json.dumps(receipt)), f"resume change {n}"

        h.run_python = fake_run_python
        monkeypatch.setattr(gq.importlib.util, "find_spec", lambda name: object() if pytest_available else None)
        monkeypatch.setattr(gq, "_run", lambda args, **kwargs: _proc(returncode=0))
        return h

    h = make_harness(True)
    h.check_context_continuity()
    statuses = {c["id"]: c["status"] for c in h.checks}
    assert statuses["context_continuity.binding_validation"] == "PASS"
    assert statuses["context_continuity.compaction_resume"] == "PASS"
    assert statuses["context_continuity.existing_regression_tests"] == "PASS"
    control_ids = {c["id"] for c in h.negative_controls}
    assert control_ids == {
        "nc.stale_contract_after_compaction",
        "nc.acceptance_bypass_blocked",
        "nc.changed_sql_invalidation",
        "nc.changed_architecture_invalidation",
        "nc.changed_coverage_invalidation",
    }
    assert all(c["rejected"] is True for c in h.negative_controls)

    h2 = make_harness(False)
    h2.check_context_continuity()
    statuses2 = {c["id"]: c["status"] for c in h2.checks}
    assert statuses2["context_continuity.existing_regression_tests"] == "NOT_RUN"

    # _run_context_resume optional flag branches.
    captured = {}
    def fake_run_python(module, args, **kwargs):
        captured["args"] = args
        return _proc(stdout=json.dumps({"status": "PASS"})), "resume optional"

    h2.run_python = fake_run_python
    rc, cmd, receipt = h2._run_context_resume(
        Path("/tmp/repo"), Path("/tmp/cp.json"), SHA_A,
        intent="write", compaction=False, new_session_id=None,
        acceptance_override="PASSED", display_repo="<tmp>/r", display_checkpoint="<tmp>/c",
    )
    assert rc == 0 and receipt["status"] == "PASS"
    assert "--compaction" not in captured["args"]
    assert "--new-session-id" not in captured["args"]
    assert "--acceptance-override" in captured["args"]


def test_check_console_full_render_matrix(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(gq, "_git_init_fixed", lambda repo, message="x": None)
    normal_sources = [
        {
            "kind": kind,
            "status": "OK",
            "content_digest": "a" * 64,
            "evidence_refs": ["ref"],
            "observed_at": OBSERVED,
        }
        for kind in ("governance_telemetry", "analytics_snapshot", "coverage_receipt", "quality_receipt")
    ]
    normal_model = {
        "schema": "alphadev.console-view-model/1",
        "state": "PARTIAL",
        "dataset_label": "SYNTHETIC FIXTURE AD-08-QA CONTROL",
        "connection": {"status": "DISCONNECTED"},
        "navigation": [{"id": name} for name in ("overview", "code", "agents", "models")],
        "sources": normal_sources,
        "code": {
            "coverage": {
                "state": "FRESH",
                "rows": [{"metric": "lines", "covered": 19, "total": 30, "percent": 63.33}],
                "metrics": [{"id": "coverage_lines", "value": 63.33, "display": "63.33%"}],
            }
        },
        "quality": {
            "metrics": [
                {"id": "Q01", "status": "PASS", "value": 0.95},
                {"id": "Q03", "status": "PASS", "value": None},
                {"id": "Q04", "status": "FAIL", "value": None},
                {"id": "Q06", "status": "UNKNOWN", "value": None},
                {"id": "Q10", "status": "NOT_RUN", "value": None},
            ],
            "receipts": [{"id": "r"}],
            "critical_gates": [
                {"id": "production_authorization", "status": "NOT_RUN"},
                {"id": "required_independent_review", "status": "UNKNOWN"},
            ],
            "verdicts": [{"id": "overall_verdict", "value": "ACCEPT"}],
        },
        "overview": {"governance": {"gates": {"items": []}}},
    }
    stale_model = {
        "state": "PARTIAL",
        "sources": [
            {"kind": "governance_telemetry", "status": "STALE"},
            {"kind": "coverage_receipt", "status": "STALE"},
            {"kind": "quality_receipt", "status": "STALE"},
        ],
        "overview": {
            "governance": {
                "gates": {"items": [{"status": "STALE", "current_candidate_pass": False}]}
            }
        },
        "quality": {
            "metrics": [{"id": "Q01", "status": "STALE", "notes": ["Original status preserved"]}]
        },
        "code": {"coverage": {"state": "STALE"}},
    }
    empty_model = {
        "state": "DISCONNECTED",
        "navigation": [{"id": n, "state": "DISCONNECTED"} for n in ("overview", "code", "agents", "models")],
    }
    missing_model = {
        "state": "UNKNOWN",
        "sources": [{"kind": "analytics_snapshot", "status": "MISSING"}],
    }
    ui_dir = tmp_path / "ui"
    ui_dir.mkdir()
    (ui_dir / "screen.png").write_bytes(b"png")
    ui_notes = tmp_path / "ui-notes.md"
    ui_notes.write_text("mobile NOT RUN; live APIs unknown\n", encoding="utf-8")
    evidence = dict(gq.EXTERNAL_PRIOR_EVIDENCE)
    evidence["ui_dir"] = ui_dir
    evidence["ui_notes"] = ui_notes
    monkeypatch.setattr(gq, "EXTERNAL_PRIOR_EVIDENCE", evidence)
    h = _harness(monkeypatch, root=ROOT)

    def fake_run_python(module, args, **kwargs):
        assert module == "tools.governance_data"
        if "--output" in args:
            out = Path(args[args.index("--output") + 1])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text("{}\n", encoding="utf-8")
        return _proc(returncode=0, stdout=json.dumps({"status": "OK"})), "telemetry"

    def fake_run_script(script_rel, args, **kwargs):
        assert script_rel == "scripts/alphadev_console.py"
        if args and args[0] == "serve":
            return _proc(returncode=2, stdout="", stderr="loopback host required"), "serve"
        joined = " ".join(args)
        if "does-not-exist" in joined:
            return _proc(stdout=json.dumps(missing_model)), "missing render"
        if "--telemetry" not in args:
            return _proc(stdout=json.dumps(empty_model)), "empty render"
        if "--max-age-seconds" in args:
            return _proc(stdout=json.dumps(stale_model)), "stale render"
        return _proc(returncode=0, stdout=json.dumps(normal_model)), "normal render"

    h.run_python = fake_run_python
    h.run_script = fake_run_script
    h.check_console()
    statuses = {c["id"]: c["status"] for c in h.checks}
    assert statuses["console.fixture_render_integrity"] == "PASS"
    assert statuses["console.stale_wrong_sha_preserved"] == "PASS"
    assert statuses["console.missing_inputs_explicit"] == "PASS"
    assert statuses["console.loopback_and_static"] == "PASS"
    assert statuses["console.ui_evidence_boundaries"] == "NOT_RUN"

    # Broken render outputs mark the controls FAIL without raising.
    h2 = _harness(monkeypatch, root=ROOT)
    h2.run_python = fake_run_python
    h2.run_script = lambda script_rel, args, **kwargs: (_proc(returncode=1, stdout="{}"), "broken")
    h2.check_console()
    statuses2 = {c["id"]: c["status"] for c in h2.checks}
    assert statuses2["console.fixture_render_integrity"] == "FAIL"
    assert statuses2["console.stale_wrong_sha_preserved"] == "FAIL"
    assert statuses2["console.missing_inputs_explicit"] == "FAIL"
    assert statuses2["console.loopback_and_static"] == "FAIL"


def test_check_release_bom_controls_and_candidate_scan(monkeypatch, tmp_path) -> None:
    h = _harness(monkeypatch, root=ROOT)
    draft_fixture = "tests/fixtures/release_bom/draft_bom.json"
    rc_fixture = "tests/fixtures/release_bom/release_candidate_bom.json"
    artifact_checks = [{"status": "PASS"} for _ in range(11)]

    def fake_run_python(module, args, **kwargs):
        assert module == "tools.release_bom"
        bom = args[args.index("--bom") + 1]
        mode = args[args.index("--mode") + 1]
        if "--repo-root" in args:
            return _proc(returncode=1, stdout=json.dumps({"status": "FAIL", "findings": [{"code": "SOURCE_SHA_MISMATCH"}]})), "wrong source"
        if bom == draft_fixture:
            return (
                _proc(
                    stdout=json.dumps(
                        {
                            "status": "PASS",
                            "verdict": "DRAFT_VALID",
                            "acceptance_status": "NOT_RUN",
                        }
                    )
                ),
                "draft",
            )
        if bom == rc_fixture and mode == "release_candidate":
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
            return (
                _proc(
                    returncode=1,
                    stdout=json.dumps(
                        {
                            "status": "FAIL",
                            "findings": [{"code": "INVALID_GIT_SHA"}, {"code": "UNPINNED_DEPENDENCY"}],
                        }
                    ),
                ),
                "invalid",
            )
        if "wrong-candidate" in bom:
            return _proc(returncode=1, stdout=json.dumps({"status": "FAIL", "findings": [{"code": "STALE_INTEGRATION_RECEIPT_SHA"}]})), "wrong candidate"
        return (
            _proc(
                returncode=1,
                stdout=json.dumps(
                    {
                        "status": "FAIL",
                        "findings": [{"code": "UNPINNED_DEPENDENCY"}, {"code": "MISSING_VERSION"}],
                    }
                ),
            ),
            "unpinned",
        )

    h.run_python = fake_run_python
    monkeypatch.setattr(gq, "_run", lambda args, **kwargs: _proc(returncode=0, stdout=""))
    h.check_release_bom()
    statuses = {c["id"]: c["status"] for c in h.checks}
    assert statuses["release_bom.draft_fixture"] == "PASS"
    assert statuses["release_bom.rc_fixture"] == "PASS"
    assert statuses["release_bom.real_platform_candidate"] == "NOT_RUN"
    assert len(h.negative_controls) == 4
    assert all(c["rejected"] is True for c in h.negative_controls)

    # Failed validations and real candidate discovery (when repo has a release BOM).
    h2 = _harness(monkeypatch, root=ROOT)
    h2.run_python = lambda module, args, **kw: (
        _proc(returncode=1, stdout=json.dumps({"status": "FAIL", "findings": []})),
        "fail",
    )
    candidate = ROOT / "release" / "release-bom.candidate.json"
    tracked = "release/release-bom.candidate.json" if candidate.is_file() else ""
    monkeypatch.setattr(gq, "_run", lambda args, **kwargs: _proc(returncode=0, stdout=tracked))
    h2.check_release_bom()
    statuses2 = {c["id"]: c["status"] for c in h2.checks}
    assert statuses2["release_bom.draft_fixture"] == "FAIL"
    assert statuses2["release_bom.rc_fixture"] == "FAIL"
    if tracked:
        assert statuses2["release_bom.real_platform_candidate"] == "PARTIAL"
    assert all(c["rejected"] is False for c in h2.negative_controls)


# ---------------------------------------------------------------------------
# evidence controls, preservation misc, blockers/risks/refs
# ---------------------------------------------------------------------------


def test_check_evidence_controls_accept_and_reject(monkeypatch) -> None:
    h = _harness(monkeypatch, root=ROOT)
    code_map = {
        "evidence_valid.json": None,
        "evidence_missing.json": ["MISSING_EVIDENCE"],
        "evidence_stale.json": ["STALE_EVIDENCE", "EVIDENCE_STALE"],
        "evidence_wrong_sha.json": ["WRONG_SOURCE_SHA"],
        "evidence_tampered_digest.json": ["EVIDENCE_DIGEST_MISMATCH"],
        "evidence_pipeline_only_claim.json": ["PIPELINE_ONLY_CLAIM"],
        "evidence_docs_folder_claim.json": ["NON_INDEPENDENT_CLAIM"],
        "evidence_missing_ref.json": ["MISSING_EVIDENCE_REF"],
    }

    def fake_run_python(module, args, **kwargs):
        assert module == "tools.governance_qualification"
        manifest = args[args.index("--manifest") + 1]
        codes = code_map[Path(manifest).name]
        if codes is None:
            receipt = {
                "status": "ACCEPTED",
                "accepted": True,
                "verdict": "ACCEPTED",
                "summary": {"findings_count": 0},
                "findings": [],
            }
            return _proc(stdout=json.dumps(receipt)), "accepted"
        receipt = {
            "status": "REJECTED",
            "accepted": False,
            "verdict": "REJECTED",
            "findings": [{"code": code} for code in codes],
        }
        return _proc(returncode=1, stdout=json.dumps(receipt)), "rejected"

    h.run_python = fake_run_python
    h.check_evidence_controls()
    statuses = {c["id"]: c["status"] for c in h.checks}
    assert statuses["evidence.valid_manifest_control"] == "PASS"
    assert len(h.negative_controls) == 7
    bad_controls = [c["id"] for c in h.negative_controls if c["rejected"] is not True]
    assert bad_controls == [], bad_controls

    h2 = _harness(monkeypatch, root=ROOT)
    h2.run_python = lambda module, args, **kw: (
        _proc(returncode=1, stdout=json.dumps({"status": "BAD", "accepted": False, "findings": []})),
        "bad",
    )
    h2.check_evidence_controls()
    assert h2.checks[-1]["status"] == "FAIL"
    assert all(c["rejected"] is False for c in h2.negative_controls)


def test_check_preservation_and_misc_branches(monkeypatch, tmp_path) -> None:
    root = tmp_path / "repo"
    (root / "docs" / "operations").mkdir(parents=True)
    (root / "docs" / "operations" / "READINESS_GATES.md").write_text(
        "EX-02 Railway trial expired, QUAL-13 NOT_RUN\n", encoding="utf-8"
    )
    (root / "docs" / "operations" / "ENGINEERING_BACKLOG.md").write_text(
        "QUAL-05 QUAL-13\n", encoding="utf-8"
    )
    runtime_report = tmp_path / "runtime-report.md"
    runtime_report.write_text("report\n", encoding="utf-8")
    evidence = dict(gq.EXTERNAL_PRIOR_EVIDENCE)
    evidence["runtime_report"] = runtime_report
    monkeypatch.setattr(gq, "EXTERNAL_PRIOR_EVIDENCE", evidence)
    h = _harness(monkeypatch, root=root)
    h.check_preservation_and_misc()
    statuses = {c["id"]: c["status"] for c in h.checks}
    assert statuses["preservation.baseline_test_suites"] == "NOT_RUN"
    assert statuses["runtime.live_environment"] == "BLOCKED"
    assert statuses["independent_acceptance.qualification_gates"] == "NOT_RUN"
    runtime = next(c for c in h.checks if c["id"] == "runtime.live_environment")
    assert runtime["details"]["readiness_doc_contains_ex02"] is True
    assert runtime["details"]["prior_runtime_report_present"] is True
    acceptance = next(c for c in h.checks if c["id"] == "independent_acceptance.qualification_gates")
    assert acceptance["details"]["qual_13_not_run_reference_present"] is True

    empty = tmp_path / "empty"
    empty.mkdir()
    evidence2 = dict(evidence)
    evidence2["runtime_report"] = tmp_path / "missing-runtime.md"
    monkeypatch.setattr(gq, "EXTERNAL_PRIOR_EVIDENCE", evidence2)
    h2 = _harness(monkeypatch, root=empty)
    h2.check_preservation_and_misc()
    statuses2 = {c["id"]: c["status"] for c in h2.checks}
    assert statuses2["runtime.live_environment"] == "UNKNOWN"
    assert h2.checks[1]["details"]["prior_runtime_report_present"] is False


def test_build_blockers_risks_and_evidence_refs(monkeypatch, tmp_path) -> None:
    root = tmp_path / "repo"
    (root / "architecture").mkdir(parents=True)
    (root / "contracts").mkdir(parents=True)
    (root / "tests" / "fixtures" / "governance_qualification").mkdir(parents=True)
    (root / "tools").mkdir()
    (root / "contracts" / "governance-qualification.schema.json").write_text("{}", encoding="utf-8")
    (root / "tests" / "fixtures" / "governance_qualification" / "evidence_target.txt").write_text("x", encoding="utf-8")
    (root / "tools" / "solid_governance.py").write_text("", encoding="utf-8")
    (root / "tools" / "context_continuity.py").write_text("", encoding="utf-8")
    h = _harness(monkeypatch, root=root)
    h.checks = [
        {"id": "architecture.alphadev_baseline", "status": "FAIL"},
        {"id": "module_architecture.baseline_debt", "status": "FAIL"},
        {"id": "module_architecture.ratchet", "status": "FAIL"},
    ]
    h.dependency_analysis = {
        "after": {"violation_count": 1, "module_cycle_count": 1, "context_cycle_count": 0},
        "new_violation_keys": ["new-key"],
        "missing_baseline_debt_keys": ["missing-key"],
        "dynamic_coupling": [{"source_module": "a.b"}],
    }
    blockers = h.build_blockers()
    ids = {b["id"] for b in blockers}
    assert {"RUNTIME-01", "LIVE-PROJECTS-01", "COVERAGE-01", "DB-LIVE-01", "SOLID-01", "CONTEXT-01", "STD-01", "UI-01", "RELEASE-01", "ACCEPTANCE-01"} <= ids
    assert {"ARCH-DEBT-01", "ARCH-DEBT-02", "INTEGRATION-01"} <= ids
    assert "CONTEXT-01" in ids

    # Adopted profile + mapped policy + clean dependency graph remove those blockers.
    root2 = tmp_path / "clean"
    (root2 / "architecture").mkdir(parents=True)
    (root2 / ".alphadev").mkdir()
    (root2 / "alphadev.yaml").write_text("profile: utility\n", encoding="utf-8")
    (root2 / ".alphadev" / "manifest.json").write_text("{}\n", encoding="utf-8")
    (root2 / "architecture" / "module-boundaries.json").write_text(
        json.dumps(
            {"bounded_contexts": [{"id": "ctx", "owned_module_patterns": ["tools.governance_qualification"]}]}
        ),
        encoding="utf-8",
    )
    h2 = _harness(monkeypatch, root=root2)
    h2.checks = [
        {"id": "architecture.alphadev_baseline", "status": "PASS"},
        {"id": "module_architecture.baseline_debt", "status": "PASS"},
        {"id": "module_architecture.ratchet", "status": "PASS"},
    ]
    h2.dependency_analysis = {
        "after": {"violation_count": 0, "module_cycle_count": 0, "context_cycle_count": 0},
        "new_violation_keys": [],
        "missing_baseline_debt_keys": [],
        "dynamic_coupling": [],
    }
    blockers2 = h2.build_blockers()
    ids2 = {b["id"] for b in blockers2}
    assert "STD-01" not in ids2
    assert "ARCH-DEBT-01" not in ids2
    assert "ARCH-DEBT-02" not in ids2
    assert "INTEGRATION-01" not in ids2
    assert {"RUNTIME-01", "LIVE-PROJECTS-01", "ACCEPTANCE-01"} <= ids2

    # Malformed policy file falls back to unmapped -> integration blocker.
    (root2 / "architecture" / "module-boundaries.json").write_text("{broken", encoding="utf-8")
    blockers3 = h2.build_blockers()
    assert "INTEGRATION-01" in {b["id"] for b in blockers3}

    risks = h.build_risks()
    assert all({"id", "title", "severity", "detail", "evidence_refs"} <= set(r) for r in risks)
    assert any(r["id"] == "RISK-EVIDENCE-01" for r in risks)
    refs = h.build_evidence_refs()
    by_id = {entry["id"]: entry for entry in refs}
    assert by_id["e-schema"]["sha256"] is not None
    assert by_id["e-fixture-target"]["sha256"] is not None
    assert by_id["e-prior-db"]["sha256"] is None


# ---------------------------------------------------------------------------
# evidence verification, summary, render, qualify, CLI, run_all
# ---------------------------------------------------------------------------


def test_manifest_verification_and_evaluation_delegation(monkeypatch, tmp_path) -> None:
    h = _harness(monkeypatch, root=tmp_path, schema={"type": "object"})
    captured: dict[str, object] = {}

    def fake_eval(manifest, **kwargs):
        captured.update(manifest=manifest, kwargs=kwargs)
        return {"status": "ACCEPTED", "accepted": True}, 0

    monkeypatch.setattr(gq, "_evaluate_evidence_manifest", fake_eval)
    manifest = tmp_path / "evidence.json"
    manifest.write_text('{"schema": "x"}\n', encoding="utf-8")
    receipt, rc = h.verify_manifest_file(manifest, expected_source_sha=SHA_A)
    assert receipt["accepted"] is True and rc == 0
    assert captured["manifest"] == {"schema": "x"}
    assert captured["kwargs"]["manifest_label"] == "evidence.json"
    assert captured["kwargs"]["expected_source_sha"] == SHA_A
    assert captured["kwargs"]["manifest_sha256"] == gq._sha256_bytes(manifest.read_bytes())
    assert captured["kwargs"]["schema"] == {"type": "object"}
    assert captured["kwargs"]["task_id"] == gq.TASK_ID

    outside = tmp_path.parent / f"{tmp_path.name}-outside.json"
    outside.write_text("{}", encoding="utf-8")
    try:
        h.verify_manifest_file(outside, expected_source_sha=SHA_A)
        assert captured["kwargs"]["manifest_label"] == outside.name
        evaluation, eval_rc = h.evaluate_evidence_manifest(
            {"manifest": 1},
            manifest_sha256=SHA256,
            manifest_label="label.json",
            expected_source_sha=SHA_A,
        )
        assert evaluation["status"] == "ACCEPTED" and eval_rc == 0
        assert captured["manifest"] == {"manifest": 1}
        assert captured["kwargs"]["manifest_label"] == "label.json"
    finally:
        outside.unlink(missing_ok=True)

    with pytest.raises(gq.QualificationInputError):
        h.verify_manifest_file(tmp_path / "missing.json", expected_source_sha=SHA_A)
    bad = tmp_path / "bad.json"
    bad.write_text("{broken", encoding="utf-8")
    with pytest.raises(gq.QualificationInputError):
        h.verify_manifest_file(bad, expected_source_sha=SHA_A)


def test_summary_render_text_and_qualify_wrapper(monkeypatch, tmp_path) -> None:
    checks = [
        {"id": "a", "status": "PASS", "kind": "control", "required_for_qualification": True},
        {"id": "b", "status": "FAIL", "kind": "state", "required_for_qualification": True},
        {"id": "c", "status": "NOT_RUN", "kind": "state", "required_for_qualification": False},
    ]
    summary = gq._summary(checks, [{"rejected": True}, {"rejected": False}], [{"id": "B"}], [{"id": "R"}])
    assert summary["checks_total"] == 3
    assert summary["checks_passed"] == 1
    assert summary["checks_failed"] == 1
    assert summary["checks_not_run"] == 1
    assert summary["required_checks_not_pass"] == 1
    assert summary["negative_controls_rejected"] == 1
    assert summary["blockers_total"] == 1 and summary["risks_total"] == 1

    rendered = gq.render_text(
        {
            "task_id": gq.TASK_ID,
            "task_version": gq.TASK_VERSION,
            "source_sha": SHA_A,
            "baseline_sha": gq.BASE_BRANCH_COMMIT,
            "branch": "main",
            "source_state": {"worktree_clean": True},
            "observed_at": OBSERVED,
            "verdict": "NOT_QUALIFIED",
            "qualification_state": "INSUFFICIENT_EVIDENCE",
            "verdict_detail": "detail",
            "local_governance_component": {"status": "PASS"},
            "full_engineering_qualification_achieved": False,
            "controlled_operational_ready_achieved": False,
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

    recorded: dict[str, object] = {}

    class StubHarness:
        def __init__(self, root, **kwargs):
            recorded["root"] = root
            recorded["kwargs"] = kwargs

        def run_all(self):
            return {"verdict": "NOT_QUALIFIED"}

    monkeypatch.setattr(gq, "GovernanceQualificationHarness", StubHarness)
    result = gq.qualify(
        tmp_path,
        observed_at=OBSERVED,
        source_sha=SHA_A,
        baseline_sha=gq.BASE_BRANCH_COMMIT,
        run_replay=False,
        evidence_manifest=tmp_path / "m.json",
        max_age_hours=12.0,
        python_exe="/custom/python",
    )
    assert result == {"verdict": "NOT_QUALIFIED"}
    assert recorded["root"] == tmp_path
    assert recorded["kwargs"]["run_replay"] is False
    assert recorded["kwargs"]["max_age_hours"] == 12.0
    assert recorded["kwargs"]["evidence_manifest"] == tmp_path / "m.json"


def test_dispatch_verify_evidence_and_main_cli(monkeypatch, tmp_path, capsys) -> None:
    with pytest.raises(gq.QualificationInputError):
        gq._dispatch_verify_evidence(
            SimpleNamespace(root=str(tmp_path / "missing"), observed_at=None, source_sha=None, manifest="m.json", out=None, format="json", max_age_hours=24.0)
        )
    with pytest.raises(gq.QualificationInputError):
        gq._dispatch_verify_evidence(
            SimpleNamespace(root=str(tmp_path), observed_at="bad", source_sha=None, manifest="m.json", out=None, format="json", max_age_hours=24.0)
        )
    with pytest.raises(gq.QualificationInputError):
        gq._dispatch_verify_evidence(
            SimpleNamespace(root=str(tmp_path), observed_at=OBSERVED, source_sha="bad", manifest="m.json", out=None, format="json", max_age_hours=24.0)
        )
    monkeypatch.setattr(gq, "_git", lambda root, *args, **kw: _proc(returncode=1))
    with pytest.raises(gq.QualificationInputError):
        gq._dispatch_verify_evidence(
            SimpleNamespace(root=str(tmp_path), observed_at=OBSERVED, source_sha=None, manifest="m.json", out=None, format="json", max_age_hours=24.0)
        )
    monkeypatch.setattr(gq, "_git", lambda root, *args, **kw: _proc(stdout="bad\n"))
    with pytest.raises(gq.QualificationInputError):
        gq._dispatch_verify_evidence(
            SimpleNamespace(root=str(tmp_path), observed_at=OBSERVED, source_sha=None, manifest="m.json", out=None, format="json", max_age_hours=24.0)
        )
    monkeypatch.setattr(gq, "_git", lambda root, *args, **kw: _proc(stdout=SHA_A + "\n"))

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

    monkeypatch.setattr(gq, "GovernanceQualificationHarness", StubHarness)
    out_path = tmp_path / "out" / "receipt.json"
    rc = gq._dispatch_verify_evidence(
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
    rc_json = gq._dispatch_verify_evidence(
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

    # main() input error and CLI paths.
    missing_root = tmp_path / "does-not-exist"
    assert gq.main(["qualify", "--root", str(missing_root)]) == 2
    err = json.loads(capsys.readouterr().out)
    assert err["status"] == "INPUT_ERROR"
    monkeypatch.setattr(
        gq,
        "_dispatch_verify_evidence",
        lambda args: (_ for _ in ()).throw(gq.QualificationInputError("verify failed")),
    )
    assert gq.main(["verify-evidence", "--root", str(tmp_path), "--manifest", "m.json"]) == 2
    assert "verify failed" in capsys.readouterr().out

    receipt = {"verdict": "NOT_QUALIFIED", "task_id": gq.TASK_ID}
    captured_qualify: dict[str, object] = {}

    def fake_qualify(root, **kwargs):
        captured_qualify.update(root=root, kwargs=kwargs)
        return receipt

    monkeypatch.setattr(gq, "qualify", fake_qualify)
    out_file = tmp_path / "emit" / "nested" / "receipt.json"
    assert gq.main(["qualify", "--root", str(tmp_path), "--out", str(out_file), "--format", "json", "--skip-replay"]) == 1
    assert json.loads(out_file.read_text(encoding="utf-8"))["verdict"] == "NOT_QUALIFIED"
    assert '"verdict": "NOT_QUALIFIED"' in capsys.readouterr().out
    assert captured_qualify["kwargs"]["run_replay"] is False
    assert gq.main(["qualify", "--root", str(tmp_path), "--format", "text"]) == 1
    assert "Task:" in capsys.readouterr().out
    monkeypatch.setattr(gq, "qualify", lambda root, **kwargs: {"verdict": "QUALIFIED", "task_id": gq.TASK_ID})
    assert gq.main(["qualify", "--root", str(tmp_path), "--observed-at", OBSERVED, "--evidence-manifest", str(tmp_path / "m.json")]) == 0
    capsys.readouterr()


def test_run_all_orchestration_and_schema_branches(monkeypatch, tmp_path) -> None:
    def build_harness(root: Path, **attrs) -> gq.GovernanceQualificationHarness:
        h = _harness(monkeypatch, root=root, **attrs)
        h.project_profile["alphadev_yaml_present"] = False
        h.check_preservation = lambda: {"required_commits": []}

        def stub_canon():
            h.add_check("canon.discovery_real_repo", "t", "canon", "control", "PASS", detail="ok")
            h.add_check("canon.secret_large_skips", "t", "canon", "control", "PASS", detail="ok")
            h.add_check("contracts.openapi_additive_compatible", "t", "contracts", "control", "PASS", detail="ok")
            h.add_check("contracts.event_compatible", "t", "contracts", "control", "PASS", detail="ok")
            h.add_negative_control(
                "nc.one", "tool", "fixture", expected_outcome="FAIL", observed_status="FAIL",
                rejected=True, exit_code=1, detail="rej", command="cmd",
            )

        h.check_canon_contracts = stub_canon
        h.check_project_profile = lambda: None

        def stub_database():
            h.add_check("database.governance_fixtures", "t", "database", "control", "PASS", detail="ok")
            h.add_check("database.data_boundaries_replay", "t", "database", "control", "PASS", detail="ok")
            return "PASS"

        h.check_database = stub_database

        def stub_arch_solid():
            h.add_check("architecture.alphadev_baseline", "t", "architecture", "state", "PASS", detail="ok")
            h.add_check("module_architecture.baseline_debt", "t", "architecture", "state", "PASS", detail="ok")
            h.add_check("module_architecture.ratchet", "t", "architecture", "state", "PASS", detail="ok")
            h.add_check("module_architecture.dynamic_coupling", "t", "architecture", "state", "PASS", detail="ok")
            return {"module_summary": {}, "architecture_baseline_status": "PASS"}

        h.check_architecture_and_solid = stub_arch_solid
        h.check_coverage = lambda: None
        h.check_context_continuity = lambda: None
        h.check_console = lambda: None
        h.check_release_bom = lambda: None
        h.check_evidence_controls = lambda: None
        h.check_preservation_and_misc = lambda: None
        return h

    root = tmp_path / "repo"
    root.mkdir()
    schema_calls = {"n": 0}

    def schema_valid(receipt, schema):
        schema_calls["n"] += 1
        return []

    monkeypatch.setattr(gq, "validate_against_schema", schema_valid)
    h = build_harness(root, schema={"type": "object"})
    receipt = h.run_all()
    assert receipt["verdict"] == "NOT_QUALIFIED"
    assert receipt["qualification_state"] == "INSUFFICIENT_EVIDENCE"
    assert receipt["status"] == "COMPLETED"
    assert receipt["local_governance_component"]["status"] == "PASS"
    assert receipt["full_engineering_qualification_achieved"] is False
    assert receipt["controlled_operational_ready_achieved"] is False
    assert receipt["claims"]["local_component_validation_claimed"] is True
    check_ids = {c["id"] for c in receipt["checks"]}
    assert "negative_controls.all_rejected" in check_ids
    assert "harness.receipt_schema" in check_ids
    assert receipt["blockers"]
    assert schema_calls["n"] == 2

    # Evidence manifest accepted branch.
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    h2 = build_harness(root, schema=None, evidence_manifest=manifest)
    h2.verify_manifest_file = lambda path, *, expected_source_sha: (
        {"accepted": True, "verdict": "ACCEPTED", "status": "ACCEPTED", "findings": [], "manifest_label": "manifest.json"},
        0,
    )
    receipt2 = h2.run_all()
    assert receipt2["provided_evidence_verification"]["accepted"] is True
    assert receipt2["checks"][-1]["id"] == "evidence.provided_manifest"
    assert receipt2["checks"][-1]["status"] == "PASS"

    # Evidence manifest rejected branch adds EVIDENCE-01 blocker and fails local status.
    h3 = build_harness(root, schema=None, evidence_manifest=manifest)
    h3.verify_manifest_file = lambda path, *, expected_source_sha: (
        {"accepted": False, "verdict": "REJECTED", "status": "REJECTED", "findings": [{"code": "STALE"}], "manifest_label": "manifest.json"},
        1,
    )
    receipt3 = h3.run_all()
    assert "EVIDENCE-01" in {b["id"] for b in receipt3["blockers"]}
    assert receipt3["qualification_state"] == "GOVERNANCE_QUALIFICATION_NOT_ACHIEVED"
    assert receipt3["checks"][-1]["status"] == "FAIL"

    # Initial schema failure branch.
    monkeypatch.setattr(gq, "validate_against_schema", lambda receipt, schema: ["schema error"])
    h4 = build_harness(root, schema={"type": "object"})
    receipt4 = h4.run_all()
    check4 = {c["id"]: c["status"] for c in receipt4["checks"]}
    assert check4["harness.receipt_schema"] == "FAIL"
    assert check4["harness.receipt_schema_final"] == "FAIL"
    assert receipt4["status"] == "COMPLETED_WITH_FINDINGS"

    # Initial schema pass + final schema failure branch.
    calls = {"n": 0}

    def final_fail(receipt, schema):
        calls["n"] += 1
        return [] if calls["n"] == 1 else ["final schema error"]

    monkeypatch.setattr(gq, "validate_against_schema", final_fail)
    h5 = build_harness(root, schema={"type": "object"})
    receipt5 = h5.run_all()
    check5 = {c["id"]: c["status"] for c in receipt5["checks"]}
    assert check5["harness.receipt_schema"] == "PASS"
    assert check5["harness.receipt_schema_final"] == "FAIL"
    assert receipt5["status"] == "COMPLETED_WITH_FINDINGS"
