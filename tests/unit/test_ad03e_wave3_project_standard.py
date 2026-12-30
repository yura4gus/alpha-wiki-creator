"""AD-03E Wave 3 in-process tests for tools/project_standard.py uncovered branches.

All filesystem-mutating operations run exclusively on isolated tmp_path directories.
Never targets the real repository root for init/adopt/apply operations.
"""

from __future__ import annotations

import builtins
import copy
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tools import project_standard as ps

SECRET_TEXT = "sk-abcdefghijklmnopqrstuvwx"
SHA_A = "a" * 40


def _base_doc(profile: str = "backend-hexagonal", **overrides: Any) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "project_id": "sample-service",
        "name": "Sample Service",
        "repository_id": "sample-service",
        "description": "Sample backend service",
        "profile": profile,
        "database_profile": None,
        "mode": "new-project",
        "existing_paths": set(),
    }
    kwargs.update(overrides)
    doc, _ = ps.render_artifacts(**kwargs)
    return doc


def _init_project(tmp_path: Path, name: str = "proj", profile: str = "backend-hexagonal", **kwargs: Any) -> Path:
    target = tmp_path / name
    result = ps.init_project(target, project_id=kwargs.pop("project_id", f"{name}-id"), profile=profile, **kwargs)
    assert result["status"] == "OK"
    return target


def _read_profile(target: Path) -> dict[str, Any]:
    return json.loads((target / "alphadev.yaml").read_text(encoding="utf-8"))


def _write_profile(target: Path, doc: dict[str, Any]) -> None:
    (target / "alphadev.yaml").write_text(json.dumps(doc, indent=2), encoding="utf-8")


def _codes(items: list[dict[str, str]]) -> set[str]:
    return {item["code"] for item in items}


def _init_git_repo(path: Path) -> str:
    env = {
        **os.environ,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
    }
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "Wave3 Test"], env=env, check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "wave3@example.invalid"], env=env, check=True)
    subprocess.run(["git", "-C", str(path), "config", "commit.gpgsign", "false"], env=env, check=True)
    subprocess.run(["git", "-C", str(path), "add", "-A"], env=env, check=True)
    subprocess.run(["git", "-C", str(path), "commit", "-qm", "baseline"], env=env, check=True)
    out = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "HEAD"], env=env, check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


# ---------------------------------------------------------------------------
# YAML subset parser and emitter
# ---------------------------------------------------------------------------


def test_yaml_comments_and_colon_scanner_quote_bracket_handling() -> None:
    assert ps._strip_yaml_comment("key: 'it''s' # real comment") == "key: 'it''s' "
    assert ps._strip_yaml_comment('"# not comment" # yes') == '"# not comment" '
    assert ps._strip_yaml_comment('a: "esc \\" # still inside"') == 'a: "esc \\" # still inside"'
    assert ps._strip_yaml_comment("# whole line") == ""
    assert ps._strip_yaml_comment("url#fragment") == "url#fragment"

    # Colon inside flow list / mapping depth and quotes is ignored.
    assert ps._find_yaml_colon("k: [a: 1, 'b: c', \"d\\\" : e\"]", 1) == 1
    assert ps._find_yaml_colon('"a\\"b:c": [1, {a: 2}]', 1) == 8
    assert ps._find_yaml_colon("'k:v': 1", 3) == 5
    assert ps._find_yaml_colon("{[x]}: val", 1) == 5
    with pytest.raises(ps.YamlSubsetError, match="expected 'key: value'"):
        ps._find_yaml_colon("no colon here", 4)
    assert ps._looks_like_yaml_key_line("a: 1") is True
    assert ps._looks_like_yaml_key_line("- item") is False
    assert ps._looks_like_yaml_key_line("-") is False
    assert ps._looks_like_yaml_key_line("") is False
    assert ps._looks_like_yaml_key_line("plain") is False


def test_yaml_flow_parsing_and_scalar_variants() -> None:
    text = (
        "flow: [\"a,b\", 'c:d', \"esc\\\"aped\", {k: [1, 2], \"q:k\": \"v,1\"}, 3.5, -2, null, true, false, ~]\n"
        "empty_list: []\n"
        "empty_map: {}\n"
        "empty_val: {a: , b: 0}\n"
        "float_num: -12.25\n"
        "apostrophe: 'it''s fine'\n"
    )
    doc = ps.parse_yaml_document(text)
    assert doc["flow"] == ["a,b", "c:d", 'esc"aped', {"k": [1, 2], "q:k": "v,1"}, 3.5, -2, None, True, False, None]
    assert doc["empty_list"] == []
    assert doc["empty_map"] == {}
    assert doc["empty_val"] == {"a": None, "b": 0}
    assert doc["float_num"] == -12.25
    assert doc["apostrophe"] == "it's fine"
    assert ps._parse_yaml_scalar("   ", 1) is None
    assert ps._split_flow_items("") == []
    assert ps._split_flow_items("a, [b, c], {x: 1}") == ["a", "[b, c]", "{x: 1}"]


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("k: |", "block scalars are not supported"),
        ("k: >", "block scalars are not supported"),
        ('k: "unclosed', "invalid quoted string"),
        ("k: 'unclosed", "unterminated single-quoted string"),
        ("k: [1, 2", "unterminated flow list"),
        ("k: {a: 1", "unterminated flow mapping"),
        ("k: {a}", "expected 'key: value'"),
        ('k: {"": 1}', "flow mapping key must be a string"),
        ("k: &anchor", "YAML tags/anchors/aliases are not supported"),
        ("k: *alias", "YAML tags/anchors/aliases are not supported"),
        ("!tag value", "expected mapping or sequence block"),
        ("a: 1\n\tb: 2", "tabs are not allowed for indentation"),
        ("---\n# only comments\n...", "profile contains no YAML content"),
        ("", "profile is empty"),
        ("{bad json", "invalid JSON-compatible YAML"),
        ("- a\nkey: val", "unexpected trailing content"),
        ("- a\n    - b", "unexpected indentation in sequence"),
        ("a: 1\n  b: 2", "unexpected indentation in mapping"),
        ("a: 1\na: 2", "duplicate mapping key"),
        ("a: 1\n- b", None),
        ("a: 1\nplain line", "expected 'key: value' mapping entry"),
        ("- a: 1\n   extra: 2", "unexpected indentation in sequence mapping"),
        ("-\n  plain-scalar", "expected mapping or sequence block"),
        ("- a: 1\n  - b", "unexpected indentation in sequence"),
        ("- a: 1\n  plain-line", "expected mapping entry in sequence item"),
        ("a: 1\n: bad", "empty mapping key"),
        ("'' : bad", "mapping keys must be non-empty strings"),
        ("just plain scalar", "expected mapping or sequence block"),
        ("k: v\n  - unexpected", "unexpected indentation in mapping"),
    ],
)
def test_yaml_parse_error_branches(text: str, match: str | None) -> None:
    with pytest.raises(ps.YamlSubsetError) as exc_info:
        ps.parse_yaml_document(text)
    if match is not None:
        assert match in str(exc_info.value)


def test_yaml_sequence_nested_forms_and_non_string_root() -> None:
    text = (
        "seq:\n"
        "  -\n"
        "    nested_a: 1\n"
        "  -\n"
        "  - first:\n"
        "      deep: yes\n"
        "    second:\n"
        "      x: 2\n"
        "    empty_inner:\n"
        "  - k:\n"
        "  - bare\n"
        "nil_value:\n"
        "next_key: 1\n"
    )
    doc = ps.parse_yaml_document(text)
    assert doc["seq"] == [
        {"nested_a": 1},
        None,
        {"first": {"deep": "yes"}, "second": {"x": 2}, "empty_inner": None},
        {"k": None},
        "bare",
    ]
    assert doc["nil_value"] is None
    assert doc["next_key"] == 1

    with pytest.raises(ps.YamlSubsetError, match="profile text must be a string"):
        ps.parse_yaml_document(123)  # type: ignore[arg-type]


def test_yaml_dump_handles_empty_and_nested_containers_and_rejects_bad_types() -> None:
    obj = {
        "empty_map": {},
        "empty_list": [],
        "weird key:1": "needs quote",
        "items": [
            {},
            {"a": {}, "b": {"x": 1}, "c": [], "d": [1, {"y": 2}], "e": "s"},
            [],
            [[1, 2], []],
            "scalar",
        ],
    }
    dumped = ps.dump_yaml_document(obj)
    assert '"weird key:1": needs quote' in dumped
    assert "- {}" in dumped
    assert "- []" in dumped
    assert "    -" in dumped
    parsed = ps.parse_yaml_document(dumped)
    assert parsed["empty_map"] == {}
    assert parsed["empty_list"] == []
    assert parsed["weird key:1"] == "needs quote"
    assert parsed["items"][0] == {}
    assert parsed["items"][1] == obj["items"][1]
    assert parsed["items"][2] == []
    assert parsed["items"][3] == [[1, 2], []]
    assert parsed["items"][4] == "scalar"

    with pytest.raises(ps.ProjectStandardError, match="root must be a mapping"):
        ps.dump_yaml_document([1, 2])
    with pytest.raises(ps.ProjectStandardError, match="cannot serialize value of type set"):
        ps._yaml_scalar({1, 2})


# ---------------------------------------------------------------------------
# Safe text / relpath / slug / version / git helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "match"),
    [
        (123, "must be a string"),
        ("   ", "must be non-empty"),
        ("x" * 150, "exceeds 100 characters"),
        ("bad\nvalue", "control characters"),
        (SECRET_TEXT, "secret-like material"),
    ],
)
def test_safe_text_rejections(value: Any, match: str) -> None:
    with pytest.raises(ps.ProfileError, match=match):
        ps._safe_text(value, "field", max_length=100)


@pytest.mark.parametrize(
    ("value", "allow_root", "match"),
    [
        (None, False, "must be a string"),
        ("", False, "must be non-empty"),
        ("a" * 401, False, "exceeds 400 characters"),
        ("a\nb", False, "control characters"),
        (".", False, "must not be the repository root"),
        ("/abs/path", False, "not absolute"),
        ("~/path", False, "not absolute"),
        ("C:foo", False, "not absolute"),
        ("a\\b", False, "normalized POSIX"),
        ("a//b", False, "normalized POSIX"),
        ("a/b/", False, "normalized POSIX"),
        ("a/../b", False, "empty, current or parent"),
        ("a/./b", False, "empty, current or parent"),
        ("config/" + SECRET_TEXT + ".key", False, "secret-like material"),
    ],
)
def test_safe_relpath_rejections(value: Any, allow_root: bool, match: str) -> None:
    with pytest.raises(ps.ProfileError, match=match):
        ps._safe_relpath(value, "rel", allow_root=allow_root)


def test_safe_relpath_root_allowed_and_secret_path() -> None:
    assert ps._safe_relpath(".", "rel", allow_root=True) == "."
    assert ps._safe_relpath("docs/guide.md", "rel") == "docs/guide.md"


def test_slug_and_version_validation_edges() -> None:
    assert ps._slugify("Hello World!") == "hello-world"
    assert ps._slugify("日本語") == "project"
    with pytest.raises(ps.ProfileError, match="secret-like material"):
        ps._validate_slug(SECRET_TEXT, "id")
    with pytest.raises(ps.ProfileError, match="short version token"):
        ps._validate_version("bad version!", "v")
    with pytest.raises(ps.ProfileError, match="short version token"):
        ps._validate_version(12, "v")
    assert ps._validate_version("1.2.3-rc.1", "v") == "1.2.3-rc.1"


def test_run_git_handles_os_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args: Any, **kwargs: Any) -> Any:
        raise OSError("git executable missing")

    monkeypatch.setattr(subprocess, "run", boom)
    assert ps._run_git(Path("."), "status") is None


def test_repository_state_non_hex_sha_and_status_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_git(target: Path, *args: str, **kwargs: Any) -> Any:
        if args and args[0] == "status":
            return subprocess.CompletedProcess(args, 128, "", "fatal")
        if "--abbrev-ref" in args:
            return subprocess.CompletedProcess(args, 0, "main\n", "")
        return subprocess.CompletedProcess(args, 0, "not-a-40-hex-sha\n", "")

    monkeypatch.setattr(ps, "_run_git", fake_git)
    state = ps.repository_state(Path("/nonexistent-git-dir"))
    assert state["git_available"] is True
    assert state["commit_sha"] == "UNKNOWN"
    assert state["branch"] == "main"
    assert state["dirty"] is None
    assert state["source_state"] == "UNKNOWN"


def test_repository_state_rename_and_dirty_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_git(target: Path, *args: str, **kwargs: Any) -> Any:
        if args and args[0] == "status":
            out = "R  new.py\0old.py\0?? untracked.txt\0 M mod.py\0x\0"
            return subprocess.CompletedProcess(args, 0, out, "")
        if "--abbrev-ref" in args:
            return subprocess.CompletedProcess(args, 1, "", "")
        return subprocess.CompletedProcess(args, 0, SHA_A + "\n", "")

    monkeypatch.setattr(ps, "_run_git", fake_git)
    state = ps.repository_state(Path("/tmp"))
    assert state["branch"] == "UNKNOWN"
    assert state["modified_count"] == 2
    assert state["untracked_count"] == 1
    assert state["dirty"] is True
    assert state["dirty_paths"] == ["mod.py", "new.py", "untracked.txt"]


def test_repository_state_real_git_repo_clean_and_dirty(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    head = _init_git_repo(repo)
    clean = ps.repository_state(repo)
    assert clean["commit_sha"] == head
    assert clean["source_state"] == "CLEAN"
    assert clean["dirty"] is False

    (repo / "new.txt").write_text("x", encoding="utf-8")
    (repo / "README.md").write_text("changed\n", encoding="utf-8")
    dirty = ps.repository_state(repo)
    assert dirty["source_state"] == "DIRTY"
    assert dirty["modified_count"] == 1
    assert dirty["untracked_count"] == 1


# ---------------------------------------------------------------------------
# Profile document construction and manifest planning / scanning
# ---------------------------------------------------------------------------


def test_build_profile_document_database_and_profile_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ps.ProfileError, match="profile must be one of"):
        _base_doc(profile="not-a-profile")
    with pytest.raises(ps.ProfileError, match="database profile must be one of"):
        _base_doc(database_profile="oracle")

    doc = _base_doc(profile="backend-hexagonal", database_profile="none")
    assert doc["database"]["applicable"] is False
    assert doc["database"]["profile"] == "none"
    assert doc["database"]["engine"] == "none"

    seo_doc = _base_doc(profile="public-web")
    seo_role = next(r for r in seo_doc["roles"] if r["id"] == "growth-seo")
    assert seo_role["required"] is True
    assert "public-web" in seo_role["mandatory_for_profiles"]

    # Ensure explicit public-web mandate re-adds profile when definition omitted it.
    orig_role_entry = ps._role_entry_for_profile

    def stripped_role_entry(definition: Any, profile: str) -> dict[str, Any]:
        entry = orig_role_entry(definition, profile)
        if entry["id"] == "growth-seo":
            entry["mandatory_for_profiles"] = []
        return entry

    with monkeypatch.context() as mp:
        mp.setattr(ps, "_role_entry_for_profile", stripped_role_entry)
        doc_m = ps._build_profile_document(
            project_id="seo-x",
            name="SEO X",
            repository_id="seo-x",
            description="",
            profile="public-web",
            database_profile=None,
            mode="new-project",
            existing_paths=set(),
        )
    seo_role_m = next(r for r in doc_m["roles"] if r["id"] == "growth-seo")
    assert seo_role_m["mandatory_for_profiles"] == ["public-web"]


def test_hash_entries_and_git_status_map(monkeypatch: pytest.MonkeyPatch) -> None:
    hashed = ps._hash_entries({"a.txt": "alpha", "b.txt": "beta"})
    assert hashed["a.txt"] == hashlib.sha256(b"alpha").hexdigest()
    assert hashed["b.txt"] == hashlib.sha256(b"beta").hexdigest()

    out = "R  renamed.py\0orig.py\0?? new.py\0 M dirty.py\0   clean.py\0ab\0"
    monkeypatch.setattr(
        ps, "_run_git", lambda target, *args, **kw: subprocess.CompletedProcess(args, 0, out, "")
    )
    mapping = ps._git_status_map(Path("/tmp"))
    assert mapping == {
        "renamed.py": "tracked_dirty",
        "new.py": "untracked",
        "dirty.py": "tracked_dirty",
        "clean.py": "tracked_clean",
    }

    monkeypatch.setattr(ps, "_run_git", lambda target, *args, **kw: None)
    assert ps._git_status_map(Path("/tmp")) == {}


def test_scan_manifests_sha_failure_fixtures_exclusion_and_truncation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "scan"
    (target / "tests" / "fixtures").mkdir(parents=True)
    (target / "tests" / "fixtures" / "AGENTS.md").write_text("fixture agents", encoding="utf-8")
    (target / "node_modules" / "pkg").mkdir(parents=True)
    (target / "node_modules" / "pkg" / "package.json").write_text("{}", encoding="utf-8")
    (target / "contracts").mkdir()
    (target / "AGENTS.md").write_text("root agents", encoding="utf-8")
    (target / "broken.md").write_text("x", encoding="utf-8")

    orig_sha = ps._sha256_file

    def flaky_sha(path: Path) -> str:
        if path.name == "AGENTS.md" and path.parent == target:
            raise OSError("read denied")
        return orig_sha(path)

    monkeypatch.setattr(ps, "_sha256_file", flaky_sha)
    scan = ps._scan_manifests(target, set())
    paths = [item["path"] for item in scan["detected_manifests"]]
    assert "AGENTS.md" in paths
    assert "contracts" in paths
    assert "tests/fixtures/AGENTS.md" not in paths
    assert "node_modules/pkg/package.json" not in paths
    agents_entry = next(i for i in scan["detected_manifests"] if i["path"] == "AGENTS.md")
    assert agents_entry["sha256"] == "UNKNOWN"
    dir_entry = next(i for i in scan["detected_manifests"] if i["path"] == "contracts")
    assert dir_entry["kind"] == "directory"

    for idx in range(105):
        pkg_dir = target / f"pkg{idx:03d}"
        pkg_dir.mkdir()
        (pkg_dir / "package.json").write_text("{}", encoding="utf-8")
    truncated = ps._scan_manifests(target, set())
    assert truncated["scan_truncated"] is True
    discovered_pkg = [
        i["path"] for i in truncated["detected_manifests"] if i["path"].endswith("package.json")
    ]
    assert len(discovered_pkg) == 100


def test_file_exists_rel_handles_oserror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    f = tmp_path / "exists.txt"
    f.write_text("x", encoding="utf-8")
    assert ps._file_exists_rel(tmp_path, "exists.txt") is True
    assert ps._file_exists_rel(tmp_path, "missing.txt") is False
    monkeypatch.setattr(Path, "exists", lambda self, *args, **kwargs: (_ for _ in ()).throw(OSError("stat failed")))
    assert ps._file_exists_rel(tmp_path, "exists.txt") is False


def test_planned_manifest_entries_non_file_and_preserved_status(tmp_path: Path) -> None:
    (tmp_path / "alphadev.yaml").mkdir()
    entries, actions, planned_creates, preserved = ps._planned_manifest_entries(
        tmp_path, {"alphadev.yaml": "content", "new.txt": "new"}, None
    )
    assert actions["alphadev.yaml"] == "preserve"
    assert actions["new.txt"] == "create"
    assert planned_creates == ["new.txt"]
    non_file = next(e for e in entries if e["path"] == "alphadev.yaml")
    assert non_file == {"path": "alphadev.yaml", "sha256": "UNKNOWN", "status": "preserved-existing"}
    assert preserved[0]["reason"] == "existing non-file path preserved; never overwritten"

    # Missing file whose previous status was preserved-existing keeps that status in entry.
    existing_manifest = {"managed_files": [{"path": "missing.txt", "status": "preserved-existing"}]}
    entries2, _, _, _ = ps._planned_manifest_entries(tmp_path, {"missing.txt": "x"}, existing_manifest)
    assert entries2[0]["status"] == "preserved-existing"


# ---------------------------------------------------------------------------
# init_project and adopt_project branches
# ---------------------------------------------------------------------------


def test_init_project_precondition_and_description_errors(tmp_path: Path) -> None:
    file_target = tmp_path / "a-file"
    file_target.write_text("x", encoding="utf-8")
    with pytest.raises(ps.ProjectStandardError, match="target exists and is not a directory"):
        ps.init_project(file_target)
    with pytest.raises(ps.ProjectStandardError, match="not a directory"):
        ps._fresh_target_check(file_target)

    for bad_desc in ("line1\nline2", "x" * 1001, 123):
        with pytest.raises(ps.ProfileError, match="short single-line string"):
            ps.init_project(tmp_path / "d1", description=bad_desc)  # type: ignore[arg-type]
    with pytest.raises(ps.ProfileError, match="secret-like material"):
        ps.init_project(tmp_path / "d2", description=SECRET_TEXT)
    with pytest.raises(ps.ProfileError, match="profile must be one of"):
        ps.init_project(tmp_path / "d3", profile="bad-profile")

    non_empty = tmp_path / "nonempty"
    non_empty.mkdir()
    (non_empty / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    with pytest.raises(ps.ProjectStandardError, match="use 'adopt'"):
        ps.init_project(non_empty)


def test_init_project_manifest_unreadable_drift_dry_run_and_conflicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = _init_project(tmp_path, "initproj")

    # Unreadable existing manifest JSON.
    manifest_path = target / ps.MANAGED_MANIFEST
    manifest_path.write_text("{broken json", encoding="utf-8")
    with pytest.raises(ps.ProjectStandardError, match="existing manifest is unreadable"):
        ps.init_project(target, project_id="initproj-id")

    # OSError on current manifest text read while _read_json_file is patched to succeed.
    manifest_path.write_text(json.dumps({"managed_files": []}), encoding="utf-8")
    orig_read_text = Path.read_text

    def fail_manifest_read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        if self.name == "manifest.json" and self.parent.name == ".alphadev":
            raise OSError("simulated read failure")
        return orig_read_text(self, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, "read_text", fail_manifest_read_text)
        m.setattr(ps, "_read_json_file", lambda path: {"managed_files": []})
        with pytest.raises(ps.ProjectStandardError, match="existing manifest is unreadable"):
            ps.init_project(target, project_id="initproj-id")

    dry_target = tmp_path / "dry-proj"
    dry = ps.init_project(dry_target, project_id="dry-proj", dry_run=True)
    assert dry["status"] == "DRY_RUN"
    assert dry["changed"] is False
    assert not dry_target.exists()

    real = _init_project(tmp_path, "conflict-proj")
    # Modify a generated managed file to cause preserved drift on repeat init.
    (real / "AGENTS.md").write_text("custom user change\n", encoding="utf-8")
    conflict = ps.init_project(real, project_id="conflict-proj-id")
    assert conflict["status"] == "CONFLICT"
    assert conflict["changed"] is False
    assert conflict["conflicts"][0]["path"] == ps.MANAGED_MANIFEST
    assert (real / "AGENTS.md").read_text(encoding="utf-8") == "custom user change\n"

    # Unchanged manifest drift with differing manifest file content only.
    unchanged = _init_project(tmp_path, "manifest-drift")
    manifest_file = unchanged / ps.MANAGED_MANIFEST
    data = json.loads(manifest_file.read_text(encoding="utf-8"))
    manifest_file.write_text(json.dumps(data, indent=4) + "\n\n", encoding="utf-8")
    m_conflict = ps.init_project(unchanged, project_id="manifest-drift-id")
    assert m_conflict["status"] == "CONFLICT"
    assert m_conflict["conflicts"][0]["path"] == ps.MANAGED_MANIFEST


def test_init_project_refuses_race_overwrite_of_artifact_and_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target1 = tmp_path / "race-artifact"
    orig_planned = ps._planned_manifest_entries

    def inject_artifact(*args: Any, **kwargs: Any) -> Any:
        result = orig_planned(*args, **kwargs)
        target1.mkdir(parents=True, exist_ok=True)
        (target1 / "AGENTS.md").write_text("racer\n", encoding="utf-8")
        return result

    monkeypatch.setattr(ps, "_planned_manifest_entries", inject_artifact)
    with pytest.raises(ps.ProjectStandardError, match="refusing to overwrite existing file: AGENTS.md"):
        ps.init_project(target1, project_id="race-artifact")

    monkeypatch.setattr(ps, "_planned_manifest_entries", orig_planned)
    target2 = tmp_path / "race-manifest"
    orig_json_text = ps._json_text

    def inject_manifest(payload: Any) -> str:
        text = orig_json_text(payload)
        if isinstance(payload, dict) and payload.get("schema") == ps.MANIFEST_SCHEMA:
            mdir = target2 / ".alphadev"
            mdir.mkdir(parents=True, exist_ok=True)
            (mdir / "manifest.json").write_text("racer manifest\n", encoding="utf-8")
        return text

    monkeypatch.setattr(ps, "_json_text", inject_manifest)
    with pytest.raises(ps.ProjectStandardError, match="refusing to overwrite existing manifest"):
        ps.init_project(target2, project_id="race-manifest")


def test_adopt_project_errors_drift_and_race_safety(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ps.ProjectStandardError, match="adopt target must be an existing directory"):
        ps.adopt_project(tmp_path / "missing-dir")

    bad_dir = tmp_path / "bad-desc"
    bad_dir.mkdir()
    with pytest.raises(ps.ProfileError, match="short single-line string"):
        ps.adopt_project(bad_dir, description="bad\x00desc")
    with pytest.raises(ps.ProfileError, match="secret-like material"):
        ps.adopt_project(bad_dir, description=SECRET_TEXT)
    with pytest.raises(ps.ProfileError, match="profile must be one of"):
        ps.adopt_project(bad_dir, profile="bogus")

    # Existing manifest root not a dict.
    (bad_dir / ".alphadev").mkdir()
    (bad_dir / ".alphadev" / "manifest.json").write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ps.ProjectStandardError, match="existing manifest is unreadable"):
        ps.adopt_project(bad_dir)

    # Valid adoption then manifest drift -> CONFLICT, and read_text OSError -> drift.
    adopt_dir = tmp_path / "adopt-existing"
    adopt_dir.mkdir()
    (adopt_dir / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    plan = ps.adopt_project(adopt_dir, project_id="adopt-existing")
    assert plan["status"] == "PLANNED"
    assert not (adopt_dir / "alphadev.yaml").exists()

    applied = ps.adopt_project(adopt_dir, project_id="adopt-existing", write=True)
    assert applied["status"] == "APPLIED"
    assert applied["changed"] is True
    assert (adopt_dir / "pyproject.toml").read_text(encoding="utf-8") == "[project]\nname='x'\n"
    assert (adopt_dir / "alphadev.yaml").is_file()

    manifest_file = adopt_dir / ".alphadev" / "manifest.json"
    manifest_file.write_text(json.dumps({"schema": "other", "managed_files": []}), encoding="utf-8")
    conflict = ps.adopt_project(adopt_dir, project_id="adopt-existing", write=True)
    assert conflict["status"] == "CONFLICT"
    assert conflict["manifest"]["drift"] is True
    assert conflict["manifest"]["action"] == "preserve-drift"
    assert conflict["delta"]["conflicts"]

    # Simulate OSError reading manifest text -> current_text = "" -> drift CONFLICT.
    monkeypatch.setattr(ps, "_read_json_file", lambda path: {"managed_files": []})
    monkeypatch.setattr(
        Path, "read_text", lambda self, *a, **k: (_ for _ in ()).throw(OSError("io error"))
    )
    drift_receipt = ps.adopt_project(adopt_dir, project_id="adopt-existing")
    assert drift_receipt["status"] == "CONFLICT"
    assert drift_receipt["manifest"]["action"] == "preserve-drift"


def test_adopt_project_write_skips_racing_and_file_exists_targets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adopt_dir = tmp_path / "race-adopt"
    adopt_dir.mkdir()
    orig_scan = ps._scan_manifests

    def create_racing_file(target: Path, managed_paths: set[str]) -> dict[str, Any]:
        result = orig_scan(target, managed_paths)
        # AGENTS.md is missing at planning time but created before the write loop.
        (target / "AGENTS.md").write_text("RACING CONTENT\n", encoding="utf-8")
        return result

    monkeypatch.setattr(ps, "_scan_manifests", create_racing_file)
    orig_open = Path.open

    def flaky_open(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if mode == "x" and self.name == "README.md" and self.parent.name == "database":
            raise FileExistsError("racing file create")
        if mode == "x" and self.name == "manifest.json":
            raise FileExistsError("racing manifest")
        return orig_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", flaky_open)
    receipt = ps.adopt_project(adopt_dir, project_id="race-adopt", write=True)
    assert receipt["status"] == "APPLIED"
    assert (adopt_dir / "AGENTS.md").read_text(encoding="utf-8") == "RACING CONTENT\n"
    assert "AGENTS.md" not in receipt["created"]
    assert ps.MANAGED_MANIFEST not in receipt["created"]
    assert "database/README.md" not in receipt["created"]
    assert "alphadev.yaml" in receipt["created"]


# ---------------------------------------------------------------------------
# _validate_profile_document deep mutation matrix
# ---------------------------------------------------------------------------


def _set_in(doc: dict[str, Any], path: tuple[Any, ...], value: Any) -> None:
    node: Any = doc
    for part in path[:-1]:
        node = node[part]
    node[path[-1]] = value


PROFILE_MUTATION_CASES: list[tuple[str, tuple[Any, ...] | Any, Any, set[str]]] = [
    ("non_mapping_root", None, ["list"], {"FIELD_TYPE_INVALID"}),
    ("schema_version", ("schema_version",), "bad", {"PROFILE_SCHEMA_VERSION_INVALID"}),
    ("kind", ("kind",), "other", {"PROFILE_KIND_INVALID"}),
    ("standard_id", ("standard", "id"), "OTHER", {"STANDARD_ID_INVALID"}),
    ("standard_name", ("standard", "name"), "Wrong", {"STANDARD_NAME_INVALID"}),
    ("standard_version", ("standard", "version"), "1.0", {"STANDARD_VERSION_INVALID"}),
    ("bootstrap_mode", ("bootstrap", "mode"), "other", {"BOOTSTRAP_MODE_INVALID"}),
    (
        "bootstrap_default_overwrite",
        ("bootstrap", "new_project_defaults", "overwrite_existing"),
        True,
        {"BOOTSTRAP_POLICY_INVALID"},
    ),
    ("bootstrap_defaults_type", ("bootstrap", "new_project_defaults"), None, {"FIELD_TYPE_INVALID"}),
    (
        "bootstrap_inc_delete",
        ("bootstrap", "existing_project_incremental", "delete_existing"),
        True,
        {"BOOTSTRAP_POLICY_INVALID"},
    ),
    ("bootstrap_inc_type", ("bootstrap", "existing_project_incremental"), [], {"FIELD_TYPE_INVALID"}),
    ("managed_manifest_path", ("bootstrap", "managed_manifest"), "other.json", {"MANIFEST_PATH_INVALID"}),
    ("managed_manifest_schema", ("bootstrap", "managed_manifest_schema"), "x", {"MANIFEST_SCHEMA_INVALID"}),
    ("project_id_invalid", ("project", "id"), "BAD SLUG", {"PROJECT_ID_INVALID"}),
    ("repo_id_invalid", ("project", "repository_id"), "Bad Repo", {"PROJECT_ID_INVALID"}),
    ("project_name_empty", ("project", "name"), "  ", {"PROJECT_NAME_INVALID"}),
    ("project_desc_newline", ("project", "description"), "a\nb", {"FIELD_VALUE_INVALID"}),
    ("project_desc_secret", ("project", "description"), SECRET_TEXT, {"SECRET_LIKE_VALUE"}),
    ("authority_git", ("authority", "git_contracts_authoritative"), False, {"AUTHORITY_INVALID"}),
    ("task_authority", ("authority", "planning", "task_authority"), "local", {"TASK_AUTHORITY_INVALID"}),
    ("dup_task_mgr", ("authority", "planning", "duplicate_task_manager"), True, {"DUPLICATE_TASK_MANAGER_FORBIDDEN"}),
    ("control_plane_empty", ("authority", "planning", "control_plane"), "", {"FIELD_VALUE_INVALID"}),
    ("canon_rev_policy", ("authority", "canon_revision_policy"), 123, {"FIELD_VALUE_INVALID"}),
    ("source_rules_not_list", ("authority", "source_rules"), "str", {"FIELD_TYPE_INVALID"}),
    ("source_rules_empty", ("authority", "source_rules"), [], {"FIELD_EMPTY"}),
    ("source_rules_items", ("authority", "source_rules"), ["", "x" * 301, SECRET_TEXT], {"FIELD_VALUE_INVALID", "SECRET_LIKE_VALUE"}),
    ("arch_policy_ref", ("architecture", "policy_ref"), "x.json", {"ARCHITECTURE_POLICY_REF_INVALID"}),
    ("arch_schema_ver", ("architecture", "schema_version"), "v0", {"ARCHITECTURE_SCHEMA_INVALID"}),
    ("arch_profile_unknown", ("architecture", "architecture_profile"), "bogus", {"ARCHITECTURE_PROFILE_INVALID"}),
    ("arch_profile_mismatch", ("architecture", "architecture_profile"), "frontend", {"ARCHITECTURE_PROFILE_MAPPING_MISMATCH"}),
    ("arch_boundaries_path", ("architecture", "boundaries_doc"), "../b.md", {"PATH_INVALID"}),
    ("overlay_refs_type", ("architecture", "overlay_mapping", "overlay_refs"), "x", {"FIELD_TYPE_INVALID"}),
    ("overlay_refs_path", ("architecture", "overlay_mapping", "overlay_refs"), ["../x"], {"PATH_INVALID"}),
    ("layer_dirs_empty", ("architecture", "overlay_mapping", "layer_directories"), {}, {"FIELD_TYPE_INVALID"}),
    ("layer_dirs_bad_list", ("architecture", "overlay_mapping", "layer_directories"), {"domain": []}, {"FIELD_TYPE_INVALID"}),
    ("layer_dirs_bad_item", ("architecture", "overlay_mapping", "layer_directories"), {"domain": ["../d"]}, {"PATH_INVALID"}),
    ("overlay_notes", ("architecture", "overlay_mapping", "notes"), "", {"FIELD_VALUE_INVALID"}),
    ("gov_validator", ("architecture", "governance_validator"), "", {"FIELD_VALUE_INVALID"}),
    ("canons_empty", ("canon_bindings",), [], {"CANON_BINDINGS_INVALID"}),
    ("canon_not_dict", ("canon_bindings", 0), "str-item", {"FIELD_TYPE_INVALID"}),
    ("canon_bad_id", ("canon_bindings", 0, "id"), "BAD ID", {"CANON_BINDING_INVALID"}),
    ("canon_bad_path", ("canon_bindings", 0, "path"), "../p", {"PATH_INVALID"}),
    ("canon_bad_ver", ("canon_bindings", 0, "version"), "", {"CANON_BINDING_INVALID"}),
    ("canon_required_type", ("canon_bindings", 0, "required"), "yes", {"CANON_BINDING_INVALID"}),
    ("canon_kind", ("canon_bindings", 0, "kind"), "unknown-kind", {"CANON_BINDING_INVALID"}),
    ("canon_desc", ("canon_bindings", 0, "description"), "", {"FIELD_VALUE_INVALID"}),
    ("contracts_auth", ("contracts", "authority"), "local", {"CONTRACTS_AUTHORITY_INVALID"}),
    ("contracts_reg_schema", ("contracts", "registry_schema"), "bad", {"CONTRACTS_SCHEMA_INVALID"}),
    ("api_format", ("contracts", "api", "format"), "soap", {"CONTRACT_API_FORMAT_INVALID"}),
    ("api_version", ("contracts", "api", "version"), "", {"FIELD_VALUE_INVALID"}),
    ("api_spec_path", ("contracts", "api", "spec_path"), "../api.yaml", {"PATH_INVALID"}),
    ("api_status", ("contracts", "api", "status"), "weird", {"CONTRACT_STATUS_INVALID"}),
    ("api_draft_fake", ("contracts", "api", "spec_path"), "api.yaml", {"DRAFT_CONTRACT_FAKE_SPEC"}),
    ("api_policy", ("contracts", "api", "breaking_change_policy"), "", {"FIELD_VALUE_INVALID"}),
    ("ev_format", ("contracts", "events", "format"), "xml", {"CONTRACT_EVENT_FORMAT_INVALID"}),
    ("ev_schema_path", ("contracts", "events", "schema_path"), "../e.json", {"PATH_INVALID"}),
    ("ev_status", ("contracts", "events", "status"), "weird", {"CONTRACT_STATUS_INVALID"}),
    ("ev_draft_fake", ("contracts", "events", "schema_path"), "events.json", {"DRAFT_CONTRACT_FAKE_SPEC"}),
    ("ev_naming", ("contracts", "events", "naming_policy"), "", {"FIELD_VALUE_INVALID"}),
    ("db_applicable_type", ("database", "applicable"), "yes", {"DATABASE_PROFILE_INVALID"}),
    ("db_profile", ("database", "profile"), "mysql", {"DATABASE_PROFILE_INVALID"}),
    ("db_engine", ("database", "engine"), "sqlite", {"DATABASE_PROFILE_INVALID"}),
    ("db_mig_dir", ("database", "migrations_dir"), "/abs", {"PATH_INVALID"}),
    ("db_design_refs", ("database", "design_refs"), [], {"FIELD_TYPE_INVALID"}),
    ("db_design_item", ("database", "design_refs"), ["../d.md"], {"PATH_INVALID"}),
    ("db_fn_pattern", ("database", "migration_rules", "filename_pattern"), "", {"FIELD_VALUE_INVALID"}),
    ("db_pad", ("database", "migration_rules", "revision_zero_pad"), 0, {"FIELD_VALUE_INVALID"}),
    ("db_bool_rule", ("database", "migration_rules", "require_forward_order"), "true", {"FIELD_TYPE_INVALID"}),
    ("db_destructive_fields", ("database", "migration_rules", "destructive_change_approval_fields"), [123], {"FIELD_VALUE_INVALID"}),
    ("db_val_cmd", ("database", "validation_command"), "echo validate", {"VALIDATOR_COMMAND_INVALID"}),
    ("db_val_cmd_type", ("database", "validation_command"), "", {"FIELD_VALUE_INVALID"}),
    ("thresholds_not_dict", ("quality", "thresholds"), "bad", {"FIELD_TYPE_INVALID"}),
    ("threshold_reg_type", ("quality", "thresholds", "regression_allowed"), "no", {"THRESHOLD_INVALID"}),
    ("threshold_line_bad", ("quality", "thresholds", "line_minimum"), 150, {"THRESHOLD_INVALID"}),
    ("threshold_order_line", ("quality", "thresholds", "line_minimum"), 99, {"THRESHOLD_ORDER_INVALID"}),
    (
        "threshold_order_reg",
        ("quality", "critical_thresholds", "regression_allowed"),
        True,
        {"THRESHOLD_ORDER_INVALID"},
    ),
    ("quality_receipt_schema", ("quality", "quality_receipt_schema"), "bad", {"QUALITY_SCHEMA_INVALID"}),
    ("cov_receipt_schema_q", ("quality", "coverage_receipt_schema"), "bad", {"QUALITY_SCHEMA_INVALID"}),
    ("quality_cov_ref", ("quality", "coverage_policy_ref"), "../p.json", {"PATH_INVALID"}),
    ("legacy_app_type", ("quality", "legacy_adoption", "applicable"), "yes", {"LEGACY_ADOPTION_INVALID"}),
    ("legacy_app_mode", ("quality", "legacy_adoption", "applicable"), True, {"LEGACY_ADOPTION_MODE_MISMATCH"}),
    ("legacy_debt_type", ("quality", "legacy_adoption", "allow_existing_debt"), "no", {"LEGACY_ADOPTION_INVALID"}),
    ("legacy_debt_mismatch", ("quality", "legacy_adoption", "allow_existing_debt"), True, {"LEGACY_ADOPTION_MODE_MISMATCH"}),
    ("legacy_gated", ("quality", "legacy_adoption", "new_changed_lines_gated"), False, {"LEGACY_ADOPTION_INVALID"}),
    ("legacy_notes", ("quality", "legacy_adoption", "notes"), "", {"FIELD_VALUE_INVALID"}),
    ("testing_plan_ref", ("testing", "plan_ref"), "../plan.json", {"PATH_INVALID"}),
    ("testing_cmds_empty", ("testing", "required_commands"), [], {"REQUIRED_COMMANDS_INVALID"}),
    ("testing_cmd_not_dict", ("testing", "required_commands", 0), "cmd", {"FIELD_TYPE_INVALID"}),
    ("testing_cmd_bad_id", ("testing", "required_commands", 0, "id"), "BAD", {"REQUIRED_COMMAND_INVALID"}),
    ("testing_cmd_cmd", ("testing", "required_commands", 0, "command"), "", {"FIELD_VALUE_INVALID"}),
    ("testing_cmd_req_type", ("testing", "required_commands", 0, "required"), "yes", {"REQUIRED_COMMAND_INVALID"}),
    ("cov_rc_schema", ("coverage", "receipt_schema"), "x", {"COVERAGE_SCHEMA_INVALID"}),
    ("cov_pol_ref", ("coverage", "policy_ref"), "../c.json", {"PATH_INVALID"}),
    ("cov_formats", ("coverage", "report_formats"), ["xml"], {"COVERAGE_FORMAT_INVALID"}),
    ("cov_metrics", ("coverage", "required_metrics"), ["size"], {"COVERAGE_METRICS_INVALID"}),
    ("cov_changed_src", ("coverage", "changed_lines_source"), "bad", {"FIELD_VALUE_INVALID"}),
    ("cov_exact_sha", ("coverage", "exact_source_sha"), False, {"COVERAGE_SHA_POLICY_INVALID"}),
    ("cov_missing_policy", ("coverage", "missing_data_policy"), "ZERO", {"COVERAGE_UNKNOWN_POLICY_INVALID"}),
    ("cov_val_cmd", ("coverage", "validation_command"), "echo cov", {"VALIDATOR_COMMAND_INVALID"}),
    ("cov_rep_cmd", ("coverage", "report_command"), "", {"FIELD_VALUE_INVALID"}),
    ("sec_in_repo", ("security", "secrets_in_repository"), True, {"SECURITY_POLICY_INVALID"}),
    ("sec_scan", ("security", "secret_scan_required"), False, {"SECURITY_POLICY_INVALID"}),
    ("sec_network", ("security", "network_in_tests"), True, {"SECURITY_POLICY_INVALID"}),
    ("sec_policy_text", ("security", "provider_call_policy"), "", {"FIELD_VALUE_INVALID"}),
    ("ci_provider", ("ci", "provider"), "github", {"CI_PROVIDER_INVALID"}),
    ("ci_gh_adapter", ("ci", "github_adapter"), "mandatory", {"CI_PROVIDER_INVALID"}),
    ("ci_gate_ref", ("ci", "gate_config_ref"), "../gates.json", {"PATH_INVALID"}),
    ("ci_flow", ("ci", "flow"), ["validate", "unknown-stage"], {"CI_FLOW_INVALID"}),
    ("ci_one_build", ("ci", "one_build_per_exact_sha"), False, {"CI_POLICY_INVALID"}),
    ("ci_manual", ("ci", "manual_protected_deploy_only"), False, {"CI_POLICY_INVALID"}),
    ("ci_dup_routes", ("ci", "no_duplicate_deploy_routes"), False, {"CI_POLICY_INVALID"}),
    ("ci_gates_empty", ("ci", "governance_gates"), [], {"CI_GATES_INVALID"}),
    ("ci_gate_not_dict", ("ci", "governance_gates", 0), "bad", {"FIELD_TYPE_INVALID"}),
    ("ci_gate_bad_id", ("ci", "governance_gates", 0, "id"), "BAD ID", {"CI_GATE_INVALID"}),
    ("ci_gate_validator", ("ci", "governance_gates", 0, "validator"), "unknown.validator", {"CI_GATE_INVALID", "CI_VALIDATOR_MISSING"}),
    ("ci_gate_cmd_ref", ("ci", "governance_gates", 0, "command"), "echo test", {"VALIDATOR_COMMAND_INVALID"}),
    ("ci_gate_cmd_type", ("ci", "governance_gates", 0, "command"), "", {"FIELD_VALUE_INVALID"}),
    ("ci_gate_req_type", ("ci", "governance_gates", 0, "required"), "yes", {"CI_GATE_INVALID"}),
    ("ci_gate_app_type", ("ci", "governance_gates", 0, "applicable"), "yes", {"CI_GATE_INVALID"}),
    ("ci_gate_stage", ("ci", "governance_gates", 0, "stage"), "mars", {"CI_GATE_INVALID"}),
    ("ci_gate_cond_path", ("ci", "governance_gates", 0, "condition_path"), "../cond", {"PATH_INVALID"}),
    ("acc_authority", ("acceptance", "task_authority"), "gitlab", {"ACCEPTANCE_AUTHORITY_INVALID"}),
    ("acc_lifecycle", ("acceptance", "lifecycle"), ["BACKLOG"], {"ACCEPTANCE_LIFECYCLE_INVALID"}),
    ("acc_ver_states", ("acceptance", "verification_states"), [], {"ACCEPTANCE_VERIFICATION_INVALID"}),
    ("acc_schema", ("acceptance", "quality_receipt_schema"), "x", {"ACCEPTANCE_SCHEMA_INVALID"}),
    ("acc_ev_mode", ("acceptance", "evidence", "mode"), "loose", {"ACCEPTANCE_EVIDENCE_INVALID"}),
    ("acc_ev_sha", ("acceptance", "evidence", "exact_sha_required"), False, {"ACCEPTANCE_EVIDENCE_INVALID"}),
    ("roles_not_list", ("roles",), "roles", {"ROLES_INVALID"}),
    ("role_not_dict", ("roles", 0), 123, {"FIELD_TYPE_INVALID"}),
    ("role_id_bad", ("roles", 0, "id"), "unknown-role", {"ROLE_ID_INVALID"}),
    ("role_title_bad", ("roles", 0, "title"), "Wrong Title", {"ROLE_TITLE_INVALID"}),
    ("role_ref_bad", ("roles", 0, "profile_ref"), "wrong.json", {"ROLE_PROFILE_REF_INVALID"}),
    ("role_title_empty", ("roles", 0, "title"), "", {"FIELD_VALUE_INVALID"}),
    ("role_req_type", ("roles", 0, "required"), "yes", {"ROLE_INVALID"}),
    ("role_mandatory_bad", ("roles", 0, "mandatory_for_profiles"), ["bad"], {"ROLE_INVALID"}),
    ("role_mandatory_mismatch", ("roles", 0, "mandatory_for_profiles"), ["frontend"], {"ROLE_MANDATORY_MISMATCH"}),
]


@pytest.mark.parametrize(
    ("case_id", "path", "value", "expected_codes"),
    PROFILE_MUTATION_CASES,
    ids=[c[0] for c in PROFILE_MUTATION_CASES],
)
def test_validate_profile_document_mutations(
    case_id: str, path: tuple[Any, ...] | Any, value: Any, expected_codes: set[str]
) -> None:
    doc = _base_doc()
    if case_id == "non_mapping_root":
        profile: Any = value
    else:
        assert path is not None
        _set_in(doc, path, value)
        profile = doc
    errors, _warnings, _summary = ps._validate_profile_document(profile)
    found = _codes(errors)
    missing = expected_codes - found
    assert not missing, f"{case_id}: expected {expected_codes}, got {sorted(found)}"


def test_validate_profile_document_special_structural_cases() -> None:
    # Duplicate canon id and path.
    doc = _base_doc()
    dup_id = copy.deepcopy(doc["canon_bindings"][0])
    dup_id["path"] = "other/path.md"
    dup_path = copy.deepcopy(doc["canon_bindings"][1])
    dup_path["id"] = "unique-canon-id"
    doc["canon_bindings"].extend([dup_id, dup_path])
    errors, _, _ = ps._validate_profile_document(doc)
    assert {"CANON_ID_DUPLICATE", "CANON_PATH_DUPLICATE"} <= _codes(errors)

    # Active contract without path for api and events.
    doc = _base_doc()
    doc["contracts"]["api"]["status"] = "active"
    doc["contracts"]["api"]["spec_path"] = None
    doc["contracts"]["events"]["status"] = "active"
    doc["contracts"]["events"]["schema_path"] = ""
    errors, _, _ = ps._validate_profile_document(doc)
    assert sum(1 for e in errors if e["code"] == "ACTIVE_CONTRACT_MISSING_PATH") == 2

    # Database consistency violations (applicable vs engine/profile).
    doc = _base_doc()
    doc["database"]["engine"] = "none"
    errors, _, _ = ps._validate_profile_document(doc)
    assert "DATABASE_PROFILE_INCONSISTENT" in _codes(errors)

    doc2 = _base_doc()
    doc2["database"]["applicable"] = False
    errors, _, _ = ps._validate_profile_document(doc2)
    assert "DATABASE_PROFILE_INCONSISTENT" in _codes(errors)

    # Required commands: all optional -> invalid; duplicate id -> duplicate.
    doc3 = _base_doc()
    for cmd in doc3["testing"]["required_commands"]:
        cmd["required"] = False
    doc3["testing"]["required_commands"][1]["id"] = doc3["testing"]["required_commands"][0]["id"]
    errors, _, _ = ps._validate_profile_document(doc3)
    assert "REQUIRED_COMMANDS_INVALID" in _codes(errors)
    assert "REQUIRED_COMMAND_DUPLICATE" in _codes(errors)

    # Duplicate CI gate id.
    doc4 = _base_doc()
    doc4["ci"]["governance_gates"][1]["id"] = doc4["ci"]["governance_gates"][0]["id"]
    errors, _, _ = ps._validate_profile_document(doc4)
    assert "CI_GATE_DUPLICATE" in _codes(errors)

    # Database gate applicability mismatch vs database.applicable.
    util_doc = _base_doc(profile="utility")
    db_gate = next(g for g in util_doc["ci"]["governance_gates"] if g["id"] == "database")
    assert util_doc["database"]["applicable"] is False
    db_gate["applicable"] = True
    errors, _, _ = ps._validate_profile_document(util_doc)
    assert "CI_DATABASE_GATE_MISMATCH" in _codes(errors)

    # Roles length != 9 and duplicate role ids -> ROLE_MISSING.
    doc5 = _base_doc()
    doc5["roles"][0]["id"] = doc5["roles"][1]["id"]
    doc5["roles"] = doc5["roles"][:5]
    errors, _, summary = ps._validate_profile_document(doc5)
    assert "ROLE_DUPLICATE" in _codes(errors)
    assert "ROLES_INVALID" in _codes(errors)
    assert "ROLE_MISSING" in _codes(errors)
    assert summary["role_ids"]

    # public-web SEO missing completely -> fallback check at end adds PUBLIC_WEB_SEO_ROLE_REQUIRED.
    seo_doc = _base_doc(profile="public-web")
    seo_doc["roles"] = [r for r in seo_doc["roles"] if r["id"] != "growth-seo"]
    errors, _, _ = ps._validate_profile_document(seo_doc)
    assert "PUBLIC_WEB_SEO_ROLE_REQUIRED" in _codes(errors)

    # public-web SEO present but required=False -> per-role check adds it once.
    seo_doc2 = _base_doc(profile="public-web")
    for r in seo_doc2["roles"]:
        if r["id"] == "growth-seo":
            r["required"] = False
    errors, _, _ = ps._validate_profile_document(seo_doc2)
    assert sum(1 for e in errors if e["code"] == "PUBLIC_WEB_SEO_ROLE_REQUIRED") == 1

    # Non-mapping root returns early with empty summary.
    errors, warnings, summary = ps._validate_profile_document("string-root")
    assert summary == {}
    assert warnings == []
    assert _codes(errors) == {"FIELD_TYPE_INVALID"}


def test_validate_helpers_direct() -> None:
    errors: list[dict[str, str]] = []
    assert ps._expect_mapping([], "thing", errors, "p") is None
    assert errors[0]["code"] == "FIELD_TYPE_INVALID"

    errors = []
    ps._validate_string_list(None, "lst", errors, "p")
    assert errors[0]["code"] == "FIELD_TYPE_INVALID"

    errors = []
    assert ps._validate_thresholds(None, "t", errors, "p") is None
    errors = []
    out = ps._validate_thresholds({"line_minimum": -1, "branch_minimum": 80, "changed_lines_minimum": 90, "regression_allowed": "x"}, "t", errors, "p")
    assert "line_minimum" not in out
    assert "regression_allowed" not in out
    assert sum(1 for e in errors if e["code"] == "THRESHOLD_INVALID") == 2


# ---------------------------------------------------------------------------
# Target cross-validation (_validate_profile_against_target) and manifest validation
# ---------------------------------------------------------------------------


def test_validate_against_target_non_mapping_and_canons(tmp_path: Path) -> None:
    target = _init_project(tmp_path, "refproj")
    errors, warnings, refs = ps._validate_profile_against_target(target, "not-a-mapping", {})
    assert errors == [] and warnings == []

    doc = _read_profile(target)
    doc["canon_bindings"][0]["path"] = "../escape.md"
    doc["canon_bindings"].insert(1, "not-a-mapping-entry")
    optional_canon = copy.deepcopy(doc["canon_bindings"][2])
    optional_canon["id"] = "optional-missing-doc"
    optional_canon["path"] = "docs/optional-missing.md"
    optional_canon["required"] = False
    doc["canon_bindings"].append(optional_canon)

    errors, warnings, refs = ps._validate_profile_against_target(target, doc, {"profile": "backend-hexagonal"})
    assert "PATH_INVALID" in _codes(errors)
    assert "OPTIONAL_REFERENCE_MISSING" in _codes(warnings)
    # Non-mapping canon skipped cleanly; present canons have sha256.
    existing_refs = [c for c in refs["canons"] if c.get("id") is not None]
    assert any(c["exists"] is True and c["sha256"] for c in existing_refs)


def _patch_import_for_modules(
    monkeypatch: pytest.MonkeyPatch, module_leaf: str, *, outer_fail: bool, relative_fail: bool
) -> None:
    real_import = builtins.__import__

    def custom_import(name: str, globals: Any = None, locals: Any = None, fromlist: Any = (), level: int = 0) -> Any:
        wants = module_leaf in str(name) or (fromlist and any(module_leaf in str(f) for f in fromlist))
        if wants:
            if level > 0 and relative_fail:
                raise ImportError(f"blocked relative {module_leaf}")
            if level == 0 and name == "tools" and outer_fail:
                raise ImportError(f"blocked absolute tools.{module_leaf}")
            if level == 0 and name.endswith(module_leaf) and outer_fail:
                raise ImportError(f"blocked {name}")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", custom_import)


def test_validate_against_target_architecture_variants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Missing policy file but boundaries doc exists -> refs architecture exists False.
    t1 = _init_project(tmp_path, "arch-missing")
    d1 = _read_profile(t1)
    d1["architecture"]["policy_ref"] = "architecture/does-not-exist.json"
    errs, _, refs = ps._validate_profile_against_target(t1, d1, d1["project"] | {"profile": d1["project"]["profile"]})
    summary = {"project_id": d1["project"]["id"], "repository_id": d1["project"]["repository_id"], "profile": "backend-hexagonal"}
    errs, _, refs = ps._validate_profile_against_target(t1, d1, summary)
    assert refs["architecture"] == {"path": None, "exists": False, "valid": False}
    assert "REQUIRED_REFERENCE_MISSING" in _codes(errs)

    # Invalid JSON policy -> ARCHITECTURE_PROFILE_INVALID and refs valid False exists True.
    t2 = _init_project(tmp_path, "arch-bad-json")
    (t2 / "architecture" / "profile.json").write_text("{not json", encoding="utf-8")
    d2 = _read_profile(t2)
    errs, _, refs = ps._validate_profile_against_target(t2, d2, summary)
    assert "ARCHITECTURE_PROFILE_INVALID" in _codes(errs)
    assert refs["architecture"]["exists"] is True and refs["architecture"]["valid"] is False

    d_ok = _read_profile(t2)
    _, arts = ps.render_artifacts(
        project_id=d_ok["project"]["id"],
        name=d_ok["project"]["name"],
        repository_id=d_ok["project"]["repository_id"],
        description=d_ok["project"].get("description", ""),
        profile="backend-hexagonal",
        database_profile=None,
        mode="new-project",
        existing_paths=set(),
    )
    (t2 / "architecture" / "profile.json").write_text(arts["architecture/profile.json"], encoding="utf-8")

    # Fallback import: outer absolute fails, relative succeeds.
    with monkeypatch.context() as m:
        _patch_import_for_modules(m, "architecture_governance", outer_fail=True, relative_fail=False)
        ps._validate_profile_against_target(t2, d_ok, summary)

        # Both imports fail -> _ag None -> required_keys check on incomplete doc.
        _patch_import_for_modules(m, "architecture_governance", outer_fail=True, relative_fail=True)
        (t2 / "architecture" / "profile.json").write_text('{"schema_version": "other"}', encoding="utf-8")
        errs, _, refs = ps._validate_profile_against_target(t2, d_ok, summary)
        assert any("missing keys:" in e["message"] for e in errs)
        assert refs["architecture"]["valid"] is False

        # With all required keys present, fallback passes key check but flags mismatches.
        required_keys = {
            "schema_version": "alphadev.engineering-architecture/1",
            "profile": "frontend",
            "project_id": "other-project",
            "repository_id": "other-repo",
            "layers": {},
            "allowed_dependencies": {},
            "forbidden_imports": [],
            "forbidden_boundaries": [],
            "cycles_policy": {},
            "domain_isolation": {},
            "exceptions": [],
            "validation_method": {},
            "enforcement_level": "advisory",
        }
        (t2 / "architecture" / "profile.json").write_text(json.dumps(required_keys), encoding="utf-8")
        errs, _, refs = ps._validate_profile_against_target(t2, d_ok, summary)
        codes = _codes(errs)
        assert not any("missing keys:" in e["message"] for e in errs)
        assert "ARCHITECTURE_PROFILE_MISMATCH" in codes
        assert "ARCHITECTURE_PROJECT_MISMATCH" in codes
        assert "ARCHITECTURE_REPO_MISMATCH" in codes
        assert refs["architecture"]["valid"] is True

    # _ag present and validate_profile raises -> compatible False.
    from tools import architecture_governance as ag

    def reject_profile(doc: Any) -> Any:
        raise ValueError("custom arch rejection")

    monkeypatch.setattr(ag, "validate_profile", reject_profile)
    (t2 / "architecture" / "profile.json").write_text(arts["architecture/profile.json"], encoding="utf-8")
    errs, _, refs = ps._validate_profile_against_target(t2, d_ok, summary)
    assert refs["architecture"]["valid"] is False
    assert any("architecture profile rejected: custom arch rejection" in e["message"] for e in errs)


def test_validate_against_target_contracts_db_quality_testing_ci(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = _init_project(tmp_path, "cross-proj")
    base = _read_profile(target)
    summary = {
        "project_id": base["project"]["id"],
        "repository_id": base["project"]["repository_id"],
        "profile": "backend-hexagonal",
    }

    # Draft template markers missing + OSError on read for both api and events templates.
    (target / "contracts" / "templates" / "openapi.yaml.template").write_text("no markers", encoding="utf-8")
    orig_read_text = Path.read_text

    def event_template_oserror(self: Path, *a: Any, **kw: Any) -> str:
        if self.name in {"event.schema.json.template", "openapi.yaml.template"}:
            raise OSError("unreadable template")
        return orig_read_text(self, *a, **kw)

    monkeypatch.setattr(Path, "read_text", event_template_oserror)
    doc = copy.deepcopy(base)
    doc["contracts"]["events"]["schema_path"] = "contracts/missing-event.json"
    doc["database"]["migrations_dir"] = "database/nonexistent-migrations"
    errs, warns, _ = ps._validate_profile_against_target(target, doc, summary)
    assert "DRAFT_TEMPLATE_NOT_MARKED" in _codes(warns)
    assert sum(1 for w in warns if w["code"] == "DRAFT_TEMPLATE_NOT_MARKED") == 2
    assert sum(1 for e in errs if e["code"] == "REQUIRED_REFERENCE_MISSING") >= 2

    # migrations_dir invalid relpath -> ProfileError swallowed.
    doc2 = copy.deepcopy(base)
    doc2["database"]["migrations_dir"] = "../outside"
    errs2, _, _ = ps._validate_profile_against_target(target, doc2, summary)
    assert all("database.migrations_dir directory is missing" not in e["message"] for e in errs2)
    monkeypatch.setattr(Path, "read_text", orig_read_text)

    # Quality coverage policy invalid JSON.
    cov_path = target / "quality" / "coverage-policy.json"
    orig_cov = cov_path.read_text(encoding="utf-8")
    cov_path.write_text("{bad", encoding="utf-8")
    errs3, _, _ = ps._validate_profile_against_target(target, base, summary)
    assert "COVERAGE_POLICY_INVALID" in _codes(errs3)

    # Quality policy fallback imports and normalize_policy failure / None canonical.
    cov_path.write_text(orig_cov, encoding="utf-8")
    with monkeypatch.context() as m:
        _patch_import_for_modules(m, "coverage_governance", outer_fail=True, relative_fail=False)
        errs4, _, refs4 = ps._validate_profile_against_target(target, base, summary)
        assert refs4["quality"]["coverage_policy_ref"] == "quality/coverage-policy.json"

        _patch_import_for_modules(m, "coverage_governance", outer_fail=True, relative_fail=True)
        errs5, _, _ = ps._validate_profile_against_target(target, base, summary)
        assert not [e for e in errs5 if e["code"] == "COVERAGE_POLICY_INVALID"]

    # Normalize_policy raises -> COVERAGE_POLICY_INVALID "coverage policy rejected".
    from tools import coverage_governance as cg

    def bad_normalize(p: Any) -> Any:
        raise ValueError("policy structure invalid")

    monkeypatch.setattr(cg, "normalize_policy", bad_normalize)
    errs6, _, _ = ps._validate_profile_against_target(target, base, summary)
    assert any("coverage policy rejected: policy structure invalid" in e["message"] for e in errs6)

    # Threshold mismatch when canonical returned dict differs from quality.thresholds.
    def diff_normalize(p: Any) -> Any:
        return {"thresholds": {"line_minimum": 1, "branch_minimum": 1, "changed_lines_minimum": 1, "regression_allowed": True}}

    monkeypatch.setattr(cg, "normalize_policy", diff_normalize)
    errs7, _, _ = ps._validate_profile_against_target(target, base, summary)
    assert sum(1 for e in errs7 if e["code"] == "COVERAGE_POLICY_THRESHOLD_MISMATCH") == 4

    # Test plan invalid JSON, wrong schema, drift.
    plan_path = target / "quality" / "test-plan.json"
    plan_path.write_text("[not-json", encoding="utf-8")
    errs8, _, _ = ps._validate_profile_against_target(target, base, summary)
    assert "TEST_PLAN_INVALID" in _codes(errs8)

    plan_path.write_text(json.dumps({"schema": "wrong", "required_commands": []}), encoding="utf-8")
    errs9, _, _ = ps._validate_profile_against_target(target, base, summary)
    assert "TEST_PLAN_INVALID" in _codes(errs9) and "TEST_PLAN_DRIFT" in _codes(errs9)

    # Coverage validation command missing validator -> VALIDATOR_COMMAND_INVALID.
    doc3 = copy.deepcopy(base)
    doc3["coverage"]["validation_command"] = "echo nothing"
    errs10, _, _ = ps._validate_profile_against_target(target, doc3, summary)
    assert "VALIDATOR_COMMAND_INVALID" in _codes(errs10)

    # Mapping raising on .get("validation_command") triggers the exception-swallowing branch.
    class ExplodingCov(dict[str, Any]):
        def get(self, key: Any, default: Any = None) -> Any:
            if key == "validation_command":
                raise RuntimeError("boom get")
            return super().get(key, default)

    doc4 = copy.deepcopy(base)
    doc4["coverage"] = ExplodingCov(doc4["coverage"])
    ps._validate_profile_against_target(target, doc4, summary)


def test_validate_against_target_ci_gates_cross_checks(tmp_path: Path) -> None:
    target = _init_project(tmp_path, "ci-proj")
    base = _read_profile(target)
    summary = {"profile": "backend-hexagonal", "project_id": base["project"]["id"], "repository_id": base["project"]["repository_id"]}
    gate_file = target / "ci" / "gates.json"

    gate_file.write_text("{broken", encoding="utf-8")
    errs, _, _ = ps._validate_profile_against_target(target, base, summary)
    assert "CI_GATES_INVALID" in _codes(errs)

    gate_doc = json.loads(json.dumps(base["ci"]["governance_gates"]))
    gate_file.write_text(json.dumps({"schema": "wrong-schema", "governance_gates": gate_doc}), encoding="utf-8")
    errs, _, _ = ps._validate_profile_against_target(target, base, summary)
    assert "CI_GATES_INVALID" in _codes(errs)

    # Drift + non-mapping gate item + bad validator command + condition cases.
    mod_doc = json.loads(json.dumps(base))
    gates = mod_doc["ci"]["governance_gates"]
    # Modify gate_doc on disk so drift triggers and condition paths are evaluated from profile doc.
    gate_doc_wrong = copy.deepcopy(gates)
    gate_doc_wrong[0]["command"] = "python3 -m different"
    gate_file.write_text(json.dumps({"schema": ps.CI_GATES_SCHEMA, "governance_gates": gate_doc_wrong}), encoding="utf-8")

    mod_gates = gates + ["non-mapping-gate"]
    mod_gates[0] = dict(gates[0], command="echo invalid-command")
    # non-mapping entry in ci.governance_gates: refs['gates'] comprehensions guard isinstance too.
    mod_doc["ci"]["governance_gates"] = mod_gates
    # Use separate clean-mapping case for condition checks so loops don't trip over string items:
    errs1, _, refs1 = ps._validate_profile_against_target(target, mod_doc, summary)
    assert "CI_GATES_DRIFT" in _codes(errs1)
    assert "VALIDATOR_COMMAND_INVALID" in _codes(errs1)

    mod_doc2 = copy.deepcopy(base)
    g = mod_doc2["ci"]["governance_gates"]
    # Find module-architecture gate for condition tests.
    ma_idx = next(i for i, item in enumerate(g) if item["id"] == "module-architecture")
    g[ma_idx] = dict(g[ma_idx], applicable=True, condition_path="architecture/missing-condition.json")
    g[0] = dict(g[0], condition_path="../bad-condition")
    mod_doc2["ci"]["governance_gates"] = g
    errs2, _, _ = ps._validate_profile_against_target(target, mod_doc2, summary)
    assert "CI_GATE_CONDITION_MISSING" in _codes(errs2)

    mod_doc3 = copy.deepcopy(base)
    g3 = mod_doc3["ci"]["governance_gates"]
    ma_idx3 = next(i for i, item in enumerate(g3) if item["id"] == "module-architecture")
    g3[ma_idx3] = dict(g3[ma_idx3], applicable=False, condition_path="architecture/profile.json")
    errs3, warns3, _ = ps._validate_profile_against_target(target, mod_doc3, summary)
    assert "CI_GATE_CONDITION_PRESENT" in _codes(warns3)

    # Direct non-Mapping item in profile gates skips inner validation loop (L3941).
    gate_file.write_text(json.dumps({"schema": ps.CI_GATES_SCHEMA, "governance_gates": []}), encoding="utf-8")
    mod_doc4 = copy.deepcopy(base)
    mod_doc4["ci"]["governance_gates"] = [123]
    ps._validate_profile_against_target(target, mod_doc4, summary)


def test_validate_against_target_roles_and_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = _init_project(tmp_path, "roles-proj", profile="backend-hexagonal")
    base = _read_profile(target)
    summary = {"profile": "backend-hexagonal", "project_id": base["project"]["id"], "repository_id": base["project"]["repository_id"]}
    roles_path = target / "agents" / "roles.json"

    roles_path.write_text("{bad roles", encoding="utf-8")
    errs, _, _ = ps._validate_profile_against_target(target, base, summary)
    assert "ROLES_PROFILE_INVALID" in _codes(errs)

    roles_doc = json.loads(json.dumps(ps._roles_document("backend-hexagonal")))
    roles_path.write_text(json.dumps({**roles_doc, "schema": "bad"}), encoding="utf-8")
    errs, _, _ = ps._validate_profile_against_target(target, base, summary)
    assert "ROLES_PROFILE_INVALID" in _codes(errs)

    # Less than nine roles in roles.json.
    roles_path.write_text(json.dumps({**roles_doc, "roles": roles_doc["roles"][:3]}), encoding="utf-8")
    errs, _, _ = ps._validate_profile_against_target(target, base, summary)
    assert "ROLES_PROFILE_INVALID" in _codes(errs)

    # Invalid role_library triggers validate_role_standard -> ROLES_STANDARD_INVALID.
    roles_path.write_text(json.dumps({**roles_doc, "role_library": []}), encoding="utf-8")
    errs, _, _ = ps._validate_profile_against_target(target, base, summary)
    assert "ROLES_STANDARD_INVALID" in _codes(errs)

    # Nine roles but wrong ids and changed title and wrong required_for_project.
    rd2 = copy.deepcopy(roles_doc)
    rd2["roles"][0]["id"] = "wrong-role-id"
    rd2["roles"][1]["title"] = "Changed Engineering Title"
    rd2["roles"][2]["required_for_project"] = not base["roles"][2]["required"]
    roles_path.write_text(json.dumps(rd2), encoding="utf-8")
    errs, _, _ = ps._validate_profile_against_target(target, base, summary)
    assert "ROLES_PROFILE_INVALID" in _codes(errs)
    assert "ROLES_PROFILE_MISMATCH" in _codes(errs)
    assert "ROLES_PROFILE_DRIFT" in _codes(errs)

    # Profile role item id not in doc_by_id -> continue in cross-check loop (L4014).
    roles_path.write_text(json.dumps(roles_doc), encoding="utf-8")
    doc_skip = copy.deepcopy(base)
    doc_skip["roles"][1] = dict(doc_skip["roles"][1], id="absent-role-id")
    ps._validate_profile_against_target(target, doc_skip, summary)

    # public-web roles profile where growth-seo required_for_project is False -> PUBLIC_WEB_SEO_ROLE_REQUIRED (L4031).
    seo_target = _init_project(tmp_path, "seo-roles-proj", profile="public-web")
    seo_base = _read_profile(seo_target)
    seo_roles_doc = json.loads((seo_target / "agents" / "roles.json").read_text(encoding="utf-8"))
    seo_roles_doc["roles"] = [
        dict(r, required_for_project=False) if r["id"] == "growth-seo" else r for r in seo_roles_doc["roles"]
    ]
    (seo_target / "agents" / "roles.json").write_text(json.dumps(seo_roles_doc), encoding="utf-8")
    seo_profile = copy.deepcopy(seo_base)
    seo_profile["roles"] = [
        dict(r, required=False) if r["id"] == "growth-seo" else r for r in seo_profile["roles"]
    ]
    errs_seo, _, _ = ps._validate_profile_against_target(
        seo_target, seo_profile, {"profile": "public-web", "project_id": "x", "repository_id": "y"}
    )
    assert "PUBLIC_WEB_SEO_ROLE_REQUIRED" in _codes(errs_seo)

    # Model registry ref invalid / missing / invalid JSON / drift.
    reg_doc_bad_ref = copy.deepcopy(roles_doc)
    reg_doc_bad_ref["model_policy"]["model_registry_ref"] = "../outside-registry.json"
    roles_path.write_text(json.dumps(reg_doc_bad_ref), encoding="utf-8")
    errs_ref, _, _ = ps._validate_profile_against_target(target, base, summary)
    assert "MODEL_REGISTRY_REF_INVALID" in _codes(errs_ref)

    reg_doc_missing = copy.deepcopy(roles_doc)
    reg_doc_missing["model_policy"]["model_registry_ref"] = "agents/no-such-registry.json"
    roles_path.write_text(json.dumps(reg_doc_missing), encoding="utf-8")
    errs_miss, _, _ = ps._validate_profile_against_target(target, base, summary)
    assert "MODEL_REGISTRY_MISSING" in _codes(errs_miss)

    reg_doc_bad_file = copy.deepcopy(roles_doc)
    roles_path.write_text(json.dumps(reg_doc_bad_file), encoding="utf-8")
    reg_file = target / ps.MODEL_REGISTRY_REL
    orig_reg = reg_file.read_text(encoding="utf-8")
    reg_file.write_text("{broken", encoding="utf-8")
    errs_bad, _, refs_bad = ps._validate_profile_against_target(target, base, summary)
    assert "MODEL_REGISTRY_INVALID" in _codes(errs_bad)
    assert "model_registry" not in refs_bad

    drifted_reg = json.loads(orig_reg)
    drifted_reg["status"] = "DRIFTED_STATUS"
    reg_file.write_text(json.dumps(drifted_reg), encoding="utf-8")
    errs_drift, _, _ = ps._validate_profile_against_target(target, base, summary)
    assert "MODEL_REGISTRY_DRIFT" in _codes(errs_drift)


def test_manifest_validation_states(tmp_path: Path) -> None:
    t = tmp_path / "manifest-case"
    t.mkdir()
    mpath = t / ps.MANAGED_MANIFEST

    errs, _, info = ps._manifest_validation(t)
    assert errs[0]["code"] == "MANIFEST_MISSING" and info["status"] == "MISSING"

    mpath.parent.mkdir(parents=True)
    mpath.write_text("{bad", encoding="utf-8")
    errs, _, info = ps._manifest_validation(t)
    assert "MANIFEST_INVALID" in _codes(errs) and info["status"] == "INVALID"

    mpath.write_text("[]", encoding="utf-8")
    errs, _, info = ps._manifest_validation(t)
    assert info["status"] == "INVALID" and any("root must be an object" in e["message"] for e in errs)

    mpath.write_text(json.dumps({"schema": "wrong", "managed_files": {}}), encoding="utf-8")
    errs, _, info = ps._manifest_validation(t)
    assert info["status"] == "INVALID"
    assert sum(1 for e in errs if e["code"] == "MANIFEST_INVALID") == 2

    entries = [
        "not-a-mapping",
        {"path": "../escape", "status": "generated"},
        {"path": "missing-gen.txt", "status": "generated", "sha256": "a" * 64},
        {"path": "bad-hash.txt", "status": "generated", "sha256": "zz"},
        {"path": "AGENTS.md", "status": "generated", "sha256": "b" * 64},
        {"path": "missing-preserved.txt", "status": "preserved-existing", "sha256": "UNKNOWN"},
        {"path": "preserved-changed.txt", "status": "preserved-existing", "sha256": "c" * 64},
        {"path": "unknown-status.txt", "status": "mystery"},
    ]
    (t / "AGENTS.md").write_text("different content\n", encoding="utf-8")
    (t / "preserved-changed.txt").write_text("also changed\n", encoding="utf-8")
    (t / "bad-hash.txt").write_text("exists\n", encoding="utf-8")
    mpath.write_text(json.dumps({"schema": ps.MANIFEST_SCHEMA, "managed_files": entries}), encoding="utf-8")
    errs, warns, info = ps._manifest_validation(t)
    codes_e = _codes(errs)
    codes_w = _codes(warns)
    assert "MANIFEST_INVALID" in codes_e
    assert "MANIFEST_MANAGED_FILE_MISSING" in codes_e
    assert "MANIFEST_PRESERVED_FILE_MISSING" in codes_w
    assert "MANIFEST_PRESERVED_HASH_CHANGED" in codes_w
    assert "MANIFEST_HASH_DRIFT" in codes_w
    assert info["status"] == "DRIFT"
    assert info["generated_count"] == 3 and info["preserved_count"] == 2
    assert set(info["drifted_paths"]) == {
        "missing-gen.txt", "AGENTS.md", "missing-preserved.txt", "preserved-changed.txt"
    }


# ---------------------------------------------------------------------------
# validate_project, render_context and CLI main
# ---------------------------------------------------------------------------


def test_load_profile_and_validate_project_error_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    t = _init_project(tmp_path, "val-proj")
    with pytest.raises(ps.ProjectStandardError, match="validate target must be an existing directory"):
        ps.validate_project(tmp_path / "no-such-dir")

    r_bad_rel = ps.validate_project(t, profile_path="../escape.yaml")
    assert r_bad_rel["status"] == "FAIL"
    assert "PROFILE_INVALID" in _codes(r_bad_rel["findings"])

    r_missing = ps.validate_project(t, profile_path="missing-profile.yaml")
    assert r_missing["status"] == "FAIL"
    assert any("profile not found" in f["message"] for f in r_missing["findings"])

    orig_read_text = Path.read_text

    def fail_alpha(self: Path, *a: Any, **kw: Any) -> str:
        if self.name == "alphadev.yaml":
            raise OSError("locked file")
        return orig_read_text(self, *a, **kw)

    monkeypatch.setattr(Path, "read_text", fail_alpha)
    r_unread = ps.validate_project(t)
    assert r_unread["status"] == "FAIL"
    assert any("cannot read profile" in f["message"] for f in r_unread["findings"])


def test_validate_project_passes_on_fresh_init_and_context_render(tmp_path: Path) -> None:
    t = _init_project(tmp_path, "pass-proj", profile="public-web")
    head = _init_git_repo(t)
    receipt = ps.validate_project(t)
    assert receipt["status"] == "PASS", receipt["findings"]
    assert receipt["repository"]["commit_sha"] == head
    assert receipt["manifest"]["status"] == "MATCH"

    ctx = ps.render_context(t)
    assert ctx["schema"] == ps.CONTEXT_SCHEMA
    assert ctx["context_limits"] == {"repo_dump": False, "file_contents_included": False, "secrets_included": False}
    assert ctx["project"]["profile"] == "public-web"
    assert ctx["repository"]["commit_sha"] == head
    assert len(ctx["roles"]) == 9
    assert ctx["role_standard"]["model_registry_ref"]["sha256"]
    assert ctx["validation"]["status"] == "PASS"

    # CLI validate and render-context and init dry-run.
    import io
    from contextlib import redirect_stdout

    payloads: list[dict[str, Any]] = []
    rcs: list[int] = []
    for argv in (
        ["validate", "--target", str(t)],
        ["render-context", "--target", str(t)],
        ["init", "--target", str(tmp_path / "cli-dry"), "--dry-run"],
    ):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rcs.append(ps.main(argv))
        payloads.append(json.loads(buf.getvalue()))
    assert rcs == [0, 0, 0]
    assert payloads[0]["status"] == "PASS"
    assert payloads[1]["schema"] == ps.CONTEXT_SCHEMA
    assert payloads[2]["status"] == "DRY_RUN"


def test_render_context_failure_and_exception_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bad = tmp_path / "bad-render"
    bad.mkdir()
    with pytest.raises(ps.ProjectStandardError, match="cannot render context: profile validation failed"):
        ps.render_context(bad)

    # Secret check on rendered context.
    t = _init_project(tmp_path, "secret-ctx")
    orig_looks_secret = ps._looks_secret
    monkeypatch.setattr(ps, "_looks_secret", lambda s: True if len(s) > 500 else orig_looks_secret(s))
    with pytest.raises(ps.ProjectStandardError, match="secret-like material detected"):
        ps.render_context(t)
    monkeypatch.setattr(ps, "_looks_secret", orig_looks_secret)

    # coverage_policy_ref _safe_relpath fails inside render_context only (2nd call for that field).
    orig_safe_relpath = ps._safe_relpath
    counts: dict[str, int] = {}

    def flaky_safe_relpath(value: Any, field: str, *, allow_root: bool = False) -> str:
        counts[field] = counts.get(field, 0) + 1
        # 3rd call for coverage_policy_ref happens in render_context (1st schema, 2nd target check).
        if field == "quality.coverage_policy_ref" and counts[field] == 3:
            raise ps.ProfileError("simulated relpath reject")
        # 2nd call for model_registry_ref happens in render_context.
        if field == "roles.model_policy.model_registry_ref" and counts[field] == 2:
            raise ps.ProfileError("simulated registry ref reject")
        return orig_safe_relpath(value, field, allow_root=allow_root)

    monkeypatch.setattr(ps, "_safe_relpath", flaky_safe_relpath)
    ctx_cov = ps.render_context(t)
    assert ctx_cov["quality"]["coverage_policy_ref"]["sha256"] is None
    assert ctx_cov["role_standard"]["model_registry_ref"]["path"] == ps.MODEL_REGISTRY_REL
    monkeypatch.setattr(ps, "_safe_relpath", orig_safe_relpath)

    # roles.json _read_json_file raises ValueError on 2nd read (inside render_context after validate PASS).
    orig_read_json = ps._read_json_file
    role_reads: dict[str, int] = {}

    def flaky_read_json(path: Path) -> Any:
        if path.name == "roles.json":
            role_reads["n"] = role_reads.get("n", 0) + 1
            if role_reads["n"] >= 2:
                raise ValueError("corrupted roles json on second read")
        return orig_read_json(path)

    monkeypatch.setattr(ps, "_read_json_file", flaky_read_json)
    ctx_roles = ps.render_context(t)
    assert ctx_roles["role_standard"]["model_policy"] == {}
    assert ctx_roles["role_standard"]["role_library_count"] == 0


def test_project_standard_main_error_and_unknown_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io
    from contextlib import redirect_stdout, redirect_stderr

    def raise_oserror(*args: Any, **kwargs: Any) -> Any:
        raise OSError("disk unavailable")

    monkeypatch.setattr(ps, "validate_project", raise_oserror)
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = ps.main(["validate", "--target", str(tmp_path)])
    assert rc == 2
    payload = json.loads(buf.getvalue())
    assert payload["status"] == "FAIL" and payload["error"] == "OSError"

    # Unknown command falls through to parser.error and return 2 when parser.error returns.
    class FakeParser:
        def __init__(self) -> None:
            self.error_messages: list[str] = []

        def parse_args(self, argv: Any = None) -> Any:
            return SimpleNamespace(command="unexpected-cmd")

        def error(self, message: str) -> None:
            self.error_messages.append(message)

    fake = FakeParser()
    monkeypatch.setattr(ps, "_build_parser", lambda: fake)
    buf2 = io.StringIO()
    with redirect_stderr(buf2):
        rc2 = ps.main([])
    assert rc2 == 2
    assert fake.error_messages == ["unknown command: unexpected-cmd"]
