"""Wave 3 in-process coverage tests for tools.canon_registry (AD-03E-WAVE3-DB-CANON).

Uses tmp_path git repositories and mocked subprocess/git/network boundaries only.
Never mutates the host repository and never performs network access.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Mapping
from datetime import timezone
from pathlib import Path

import pytest

from tools import canon_registry as cr

NOW = "2026-12-31T00:00:00Z"
SCHEMA_PATH = Path(__file__).resolve().parents[2] / "contracts" / "canon-registry.schema.json"


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _write_json(path: Path, data: object) -> Path:
    return _write(path, json.dumps(data, indent=2, sort_keys=True) + "\n")


def _git(repo: Path, *args: str) -> str:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    proc = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env)
    return proc.stdout.strip()


def _make_repo(root: Path, files: dict[str, str]) -> str:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "wave3-canon@example.test")
    _git(root, "config", "user.name", "Wave3 Canon Test")
    for rel, content in files.items():
        _write(root / rel, content)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "initial")
    return _git(root, "rev-parse", "HEAD")


def _commit_all(repo: Path, message: str = "update") -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _codes(violations) -> set[str]:
    return {v["code"] for v in violations}


def _messages(violations) -> str:
    return "\n".join(v["message"] for v in violations)


def _sample_openapi(version: str = "1.0.0") -> dict:
    return {
        "openapi": "3.0.3",
        "info": {"title": "Sample API", "version": version, "x-owner": "team-a"},
        "paths": {
            "/items": {
                "get": {
                    "operationId": "listItems",
                    "responses": {
                        "200": {
                            "description": "ok",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {"id": {"type": "string"}},
                                        "required": ["id"],
                                    }
                                }
                            },
                        }
                    },
                }
            }
        },
    }


def _valid_overlay_entry(path: str = "contracts/event.schema.json", sha256: str | None = None) -> dict:
    return {
        "source_path": path,
        "owner": "team-a",
        "owner_status": "EXPLICIT",
        "consumers": ["svc-a"],
        "consumers_status": "EXPLICIT",
        "content_sha256": sha256 or ("a" * 64),
        "evidence_refs": ["docs/owners.md"],
    }


def _valid_overlay(entries: list[dict] | None = None) -> dict:
    return {
        "schema": cr.OWNERSHIP_OVERLAY_SCHEMA,
        "version": 1,
        "entries": entries if entries is not None else [_valid_overlay_entry()],
    }


# ---------------------------------------------------------------------------
# Generic helpers, timestamps, paths, git helpers
# ---------------------------------------------------------------------------


def test_generic_helpers_timestamps_and_relative_paths(tmp_path: Path) -> None:
    dup = cr._DuplicateKeyError("dup-key")
    assert dup.key == "dup-key" and "duplicate key" in str(dup)

    sanitized = cr._sanitize_text("hello\nworld\x7f " + "x" * 600, limit=50)
    assert len(sanitized) <= 50 and sanitized.endswith("...[truncated]")
    assert "\n" not in sanitized
    assert "[REDACTED]" in cr._sanitize_text("token is sk-abcdefghijklmnopqrstuvwx")

    assert cr._safe_metadata_text(True) is None
    assert cr._safe_metadata_text(None) is None
    assert cr._safe_metadata_text(42) == "42"
    assert cr._safe_metadata_text(["x"]) is None  # 242
    assert cr._safe_metadata_text("") is None
    assert cr._safe_metadata_text("x" * 201, limit=200) is None
    assert cr._safe_metadata_text("bad\x01ctrl") is None  # 247
    assert cr._safe_metadata_text("password = 1234567890abcdefghij") is None  # 249

    assert cr._is_secret_path("folder/sk-abcdefghijklmnopqrstuvwx.json") is True  # 259
    assert cr._is_secret_path(".ssh/config.json") is True  # 262
    assert cr._is_secret_path(".aws/credentials") is True
    assert cr._is_secret_path("contracts/openapi.json") is False

    assert cr.sha256_text("abc") == hashlib.sha256(b"abc").hexdigest()  # 272
    f = _write(tmp_path / "blob.txt", "hello")
    assert cr.sha256_file(f) == cr.sha256_text("hello")

    with pytest.raises(ValueError, match="non-empty string"):
        cr._parse_timestamp("   ")  # 312
    dt = cr._parse_timestamp("2026-12-23")
    assert (dt.hour, dt.minute, dt.second, dt.tzinfo) == (23, 59, 59, timezone.utc)  # 315-318
    assert cr._parse_timestamp("2026-12-23T10:00:00z").tzinfo is timezone.utc
    assert cr._parse_timestamp("2026-12-23T12:00:00+02:00").hour == 10
    with pytest.raises(ValueError, match="UTC offset or Z"):
        cr._parse_timestamp("2026-12-23T10:00:00")  # 323

    assert cr.normalize_timestamp("2026-12-23") == "2026-12-23T23:59:59Z"
    with pytest.raises(cr.UsageError, match="observed_at must be a valid UTC ISO-8601 timestamp"):
        cr.normalize_timestamp("bad-date", field="observed_at")  # 332-333

    with pytest.raises(cr.UsageError, match="non-empty repository-relative path"):
        cr._validate_relative_path("")  # 347
    with pytest.raises(cr.UsageError, match="invalid characters"):
        cr._validate_relative_path("a" * 401)  # 349
    with pytest.raises(cr.UsageError, match="must be repository-relative"):
        cr._validate_relative_path("/abs/path.json")  # 351
    with pytest.raises(cr.UsageError, match="must be repository-relative"):
        cr._validate_relative_path("C:/win.json")
    with pytest.raises(cr.UsageError, match="normalized POSIX separators"):
        cr._validate_relative_path("a\\b.json")  # 353
    with pytest.raises(cr.UsageError, match="normalized POSIX separators"):
        cr._validate_relative_path("a//b.json")
    with pytest.raises(cr.UsageError, match="empty, current or parent segment"):
        cr._validate_relative_path("a/../b.json")  # 356
    assert cr._validate_relative_path("contracts/a.json") == "contracts/a.json"

    assert cr._excluded_rel("") is False  # 362
    assert cr._excluded_rel("tests/fixtures") is True


def test_git_helpers_error_and_edge_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def raise_oserror(*a, **k):
        raise OSError("exec failed")

    monkeypatch.setattr(cr.subprocess, "run", raise_oserror)
    with pytest.raises(cr.CanonRegistryError, match="cannot execute git: exec failed"):
        cr._run_git(tmp_path, ["status"])  # 398-399

    cp_bytes_err = subprocess.CompletedProcess(args=[], returncode=128, stdout=b"", stderr=b"line1\nfatal: bad object")
    monkeypatch.setattr(cr.subprocess, "run", lambda *a, **k: cp_bytes_err)
    with pytest.raises(cr.CanonRegistryError, match="git command failed: fatal: bad object"):
        cr._run_git(tmp_path, ["rev-parse"], text=False)

    cp_empty_err = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="")
    monkeypatch.setattr(cr.subprocess, "run", lambda *a, **k: cp_empty_err)
    with pytest.raises(cr.CanonRegistryError, match="git command failed: unknown error"):
        cr._run_git(tmp_path, ["rev-parse"])
    assert cr._run_git(tmp_path, ["rev-parse"], check=False) is cp_empty_err

    file_path = _write(tmp_path / "afile.txt", "x")
    with pytest.raises(cr.CanonRegistryError, match="not a directory"):
        cr.git_head_info(file_path)  # 415
    with pytest.raises(cr.CanonRegistryError, match="does not exist"):
        cr.git_head_info(tmp_path / "missing")

    def fake_run_seq(results):
        it = iter(results)
        return lambda *a, **k: next(it)

    monkeypatch.setattr(cr, "_run_git", fake_run_seq([
        subprocess.CompletedProcess([], 1, stdout="", stderr=""),
    ]))
    with pytest.raises(cr.CanonRegistryError, match=r"\(git error\)"):
        cr.git_head_info(tmp_path)

    monkeypatch.setattr(cr, "_run_git", fake_run_seq([
        subprocess.CompletedProcess([], 0, stdout=str(tmp_path) + "\n", stderr=""),
        subprocess.CompletedProcess([], 1, stdout="", stderr=""),
    ]))
    with pytest.raises(cr.CanonRegistryError, match="no HEAD commit"):
        cr.git_head_info(tmp_path)

    monkeypatch.setattr(cr, "_run_git", fake_run_seq([
        subprocess.CompletedProcess([], 0, stdout=str(tmp_path) + "\n", stderr=""),
        subprocess.CompletedProcess([], 0, stdout="not-hex\n", stderr=""),
    ]))
    with pytest.raises(cr.CanonRegistryError, match="invalid HEAD SHA"):
        cr.git_head_info(tmp_path)

    sha40 = "b" * 40
    tree_text = f"100644 blob {sha40}\tgood/file.json\0no-tab-here\0badmeta\tx\0 100644 tree {sha40}\tsubdir\0"
    monkeypatch.setattr(cr, "_run_git", fake_run_seq([
        subprocess.CompletedProcess([], 0, stdout=str(tmp_path) + "\n", stderr=""),
        subprocess.CompletedProcess([], 0, stdout=sha40 + "\n", stderr=""),
        subprocess.CompletedProcess([], 0, stdout=tree_text, stderr=""),
    ]))
    _top, head, blobs = cr.git_head_info(tmp_path)
    assert head == sha40 and blobs == {"good/file.json": sha40}


def test_yaml_and_json_loader_edges(monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as m:
        m.setitem(sys.modules, "yaml", None)
        assert cr._import_yaml() is None  # 471-472
        assert cr.yaml_available() is False
        doc, v = cr._load_yaml_document("owner: team\n", "policies/a.yaml")
        assert doc is None and _codes(v) == {"DEPENDENCY_MISSING"}
        doc2, v2 = cr._load_yaml_document('{"ok": 1}', "policies/a.yaml")
        assert doc2 == {"ok": 1} and v2 == []
        doc3, v3 = cr._load_yaml_document("{broken", "policies/a.yaml")
        assert doc3 is None and _codes(v3) == {"YAML_INVALID"}  # 582-592
        doc4, v4 = cr._load_yaml_document('{"a": 1, "a": 2}', "policies/a.yaml")
        assert doc4 is None and _codes(v4) == {"YAML_DUPLICATE_KEY"}

    yaml_mod = cr._import_yaml()
    if yaml_mod is not None:
        # Unhashable mapping key triggers line 487-493.
        doc5, v5 = cr._load_yaml_document("? [a, b]\n: 1\n", "policies/unhash.yaml")
        assert doc5 is None and _codes(v5) == {"YAML_INVALID"}
        doc6, v6 = cr._load_yaml_document("a: 1\na: 2\n", "policies/dup.yaml")
        assert doc6 is None and _codes(v6) == {"YAML_DUPLICATE_KEY"}
        assert cr._format_yaml_error(yaml_mod, Exception("plain failure")) == "plain failure"  # 515

    dup_v = cr._json_error_violation("a.json", cr._DuplicateJSONKeyError("k"))
    assert dup_v["code"] == "JSON_DUPLICATE_KEY"  # 534
    generic_v = cr._json_error_violation("a.json", ValueError("weird"), code="CUSTOM_JSON")
    assert generic_v["code"] == "CUSTOM_JSON" and "weird" in generic_v["message"]  # 551

    doc7, v7 = cr._load_json_document('{"x": 1}', "a.json")
    assert doc7 == {"x": 1} and v7 == []


def test_field_metadata_adr_consumers_and_policy_extraction() -> None:
    text = (
        "---\n"
        "owner: 'team-front'\n"
        "version: 2.3.1\n"
        "status: Accepted\n"
        "not a colon line\n"
        "---\n"
        "# Body\n"
        "- Maintainer: ignored-second-owner\n"
    )
    meta = cr._field_metadata(text)
    assert meta["owner"] == "team-front" and meta["version"] == "2.3.1" and meta["status"] == "Accepted"  # 650-659

    meta_bad_v = cr._field_metadata("---\nversion: 'not a version!!'\n---\n")
    assert "version" not in meta_bad_v  # 672
    meta_bad_v2 = cr._field_metadata("-- version: bad version value\n")
    assert "version" not in meta_bad_v2
    assert cr._field_metadata("---\nowner: sql-side\n") == {"owner": "sql-side"}  # unclosed frontmatter

    assert cr._adr_identifier("docs/ADR-010-topic.md", "") == "ADR-010"
    assert cr._adr_identifier("docs/topic.md", "\n\n# Decision ADR_042 details\n") == "ADR-042"  # 681-684
    assert cr._adr_identifier("docs/topic.md", "") is None  # 685
    assert cr._adr_identifier("docs/topic.md", "   \nplain heading\n") is None

    # _extract_consumers branches.
    assert cr._extract_consumers("   ") == ([], "UNRESOLVED")  # 691-692
    assert cr._extract_consumers("unknown") == ([], "UNKNOWN")  # 693-694
    assert cr._extract_consumers("unresolved") == ([], "UNRESOLVED")
    assert cr._extract_consumers("svc-a") == (["svc-a"], "EXPLICIT")
    assert cr._extract_consumers("sk-abcdefghijklmnopqrstuvwx") == ([], "UNRESOLVED")  # 698
    assert cr._extract_consumers(["a", "a", "", True, "b"]) == (["a", "b"], "EXPLICIT")
    assert cr._extract_consumers([True, None]) == ([], "UNRESOLVED")
    assert cr._extract_consumers({"status": "EXPLICIT", "items": ["x", "x", True, "y"]}) == (["x", "y"], "EXPLICIT")  # 713-718
    assert cr._extract_consumers({"status": "UNRESOLVED", "consumers": []}) == ([], "UNRESOLVED")
    assert cr._extract_consumers({"status": "UNKNOWN", "consumers": []}) == ([], "UNKNOWN")
    assert cr._extract_consumers({"status": "OTHER", "items": "not-list"}) == ([], "UNRESOLVED")  # 721
    assert cr._extract_consumers(123) == ([], "UNRESOLVED")

    # _extract_exception_policy branches.
    default = {"status": "UNKNOWN", "policy_ref": None, "exceptions_allowed": None}
    assert cr._extract_exception_policy("UNKNOWN") == default
    assert cr._extract_exception_policy("sk-abcdefghijklmnopqrstuvwx") == default  # 730
    assert cr._extract_exception_policy("docs/exceptions.md") == {
        "status": "DEFINED", "policy_ref": "docs/exceptions.md", "exceptions_allowed": None,
    }
    ep = cr._extract_exception_policy({"ref": "docs/e.md", "exceptions_allowed": True})  # 733-744
    assert ep == {"status": "DEFINED", "policy_ref": "docs/e.md", "exceptions_allowed": True}
    ep2 = cr._extract_exception_policy({"status": "DEFINED", "exceptions_allowed": "not-bool"})
    assert ep2 == {"status": "DEFINED", "policy_ref": None, "exceptions_allowed": None}
    ep3 = cr._extract_exception_policy({"exceptions_allowed": False})
    assert ep3["status"] == "DEFINED" and ep3["exceptions_allowed"] is False
    assert cr._extract_exception_policy({"status": "OTHER"}) == default

    # _extract_metadata invalid UTF-8 (761-762).
    m_bad = cr._extract_metadata("yaml_policy", "policies/a.yaml", b"\xff\xfe")
    assert m_bad["owner"] == "UNKNOWN" and m_bad["owner_status"] == "UNKNOWN"


def test_classify_file_and_validation_method_edges(monkeypatch: pytest.MonkeyPatch) -> None:
    assert cr._is_adr_path("docs/adr/decision.md") is True  # 840
    assert cr._is_adr_path("foo-adr-1.md") is True
    assert cr._is_adr_path("README.md") is False

    assert cr._classify_file("README.md", b"# hi") is None  # 906
    assert cr._classify_file(".coveragerc", b"[run]\n") == "coverage_policy"  # 913
    assert cr._classify_file("notes.txt", b"hello") is None  # 915
    assert cr._classify_file("contracts/bad.json", b"\xff\xfe") is None  # 918-919
    assert cr._classify_file("contracts/a.json", b'{"asyncapi": "2.6.0"}') == "asyncapi"  # 938
    assert cr._classify_file("my-openapi.json", b'{"info": {}}') == "openapi"  # 940
    assert cr._classify_file("my-asyncapi.json", b'{"info": {}}') == "asyncapi"  # 942

    # JSON root not a dict -> name-based fallbacks (958-966).
    assert cr._classify_file("api-openapi.json", b"[]") == "openapi"  # 958
    assert cr._classify_file("api-swagger.json", b"[]") == "openapi"
    assert cr._classify_file("api-asyncapi.json", b"[]") == "asyncapi"  # 960
    assert cr._classify_file("codecov.json", b"[]") == "coverage_policy"  # 962
    assert cr._classify_file("event_schema.json", b"[]") == "event_schema"  # 964
    assert cr._classify_file("contracts/thing.json", b"[]") == "json_schema"  # 966
    assert cr._classify_file("random.json", b"[]") is None

    # YAML filename/content classification (972-986).
    assert cr._classify_file("api-openapi.yaml", b"foo: bar\n") == "openapi"  # 972
    assert cr._classify_file("api-asyncapi.yml", b"foo: bar\n") == "asyncapi"  # 974
    if cr.yaml_available():
        assert cr._classify_file("policies/e.yaml", b"x-event-schema: true\n") == "event_schema"  # 981
        with monkeypatch.context() as m:
            m.setattr(cr, "_yaml_load_unique", lambda *a, **k: None)
            assert cr._classify_file("policies/o.yaml", b"openapi: '3.0.3'\n") == "openapi"  # 984
            assert cr._classify_file("policies/a.yaml", b"asyncapi: 2.6.0\n") == "asyncapi"  # 986

    assert cr._validation_method(".coveragerc") == "text-ini"  # 1017-1018
    assert cr._validation_method("file.customext") == "text"  # 1019


# ---------------------------------------------------------------------------
# Discovery internal edges and ownership overlay validation/merge
# ---------------------------------------------------------------------------


def test_discovery_internal_skips_and_overlay_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    _make_repo(repo, {
        "contracts/real.schema.json": '{"type": "object"}\n',
        "contracts/stat_fail.yaml": "owner: a\n",
        "contracts/read_fail.yaml": "owner: b\n",
        "contracts/virtual_isfile.yaml": "owner: c\n",
        "contracts/bin.schema.json": '{"a": 1}\n',
        "contracts/badutf8.json": '{"a": 1}\n',
        "contracts/credentials.json": '{"owner": "x"}\n',
        "policies/secret-content.yaml": 'password = "1234567890abcdef1234"\n',
        "policies/large.schema.json": '{"owner": "' + "x" * 500 + '"}\n',
        "README.txt": "not a contract\n",
    })
    # Modify files in worktree after commit to inject binary/invalid UTF8 without committing secrets.
    (repo / "contracts/bin.schema.json").write_bytes(b'{"a": 1}\x00')
    (repo / "contracts/badutf8.json").write_bytes(b"\xff\xfe")
    # Symlinks: directory symlink (1096) and file symlink (1107).
    (repo / "linkdir").symlink_to(repo / "contracts", target_is_directory=True)
    (repo / "linkfile.yaml").symlink_to(repo / "contracts/stat_fail.yaml")

    orig_is_file = Path.is_file
    orig_stat = Path.stat
    orig_read_bytes = Path.read_bytes

    def fake_is_file(self: Path):
        if self.name == "virtual_isfile.yaml":
            return False  # 1114-1115
        return orig_is_file(self)

    def fake_stat(self: Path, *a, **k):
        # Raise only on the direct size-check `path.stat()` call; let lstat()
        # (is_symlink -> stat(follow_symlinks=False)) and is_file() delegate so
        # Python 3.12 pathlib internal stat() calls do not trigger early errors.
        if self.name == "stat_fail.yaml" and not a and not k:
            raise OSError("stat denied")  # 1117-1118
        return orig_stat(self, *a, **k)

    def fake_read_bytes(self: Path):
        if self.name == "read_fail.yaml":
            raise OSError("read denied")  # 1126-1127
        return orig_read_bytes(self)

    monkeypatch.setattr(Path, "is_file", fake_is_file)
    monkeypatch.setattr(Path, "stat", fake_stat)
    monkeypatch.setattr(Path, "read_bytes", fake_read_bytes)

    registry, report, resolutions, v = cr._discover_repository_internal(
        repo, project_id=None, repository_id=None, observed_at=NOW,
        max_file_bytes=200, extra_excludes=["contracts/virtual_isfile.yaml", "contracts"],
        ownership_overlay=None,
    )
    assert report is None and v == []
    # All contract files were excluded by extra_excludes=["contracts"] or skipped -> records from policies/secret etc.
    # Let's run a cleaner pass without contracts-wide exclude so specific skip branches are observed:
    reg2, _, _, _ = cr._discover_repository_internal(
        repo, project_id="p1", repository_id="r1", observed_at=NOW,
        max_file_bytes=200, extra_excludes=["contracts/virtual_isfile.yaml"],
    )
    summary = reg2["summary"]
    assert summary["skipped_secret_like"] >= 2  # credentials.json path + secret-content.yaml body
    assert summary["skipped_too_large"] >= 1  # policies/large.json
    paths = {r["source_path"] for r in reg2["records"]}
    assert "contracts/real.schema.json" in paths
    assert "contracts/bin.schema.json" not in paths  # NUL byte skipped (1129)
    assert "contracts/badutf8.json" not in paths  # non-UTF8 skipped (1133)
    assert "linkdir/real.schema.json" not in paths  # symlink dir skipped (1096)
    assert "linkfile.yaml" not in paths  # symlink file skipped (1107)

    # Invalid project_id / repository_id.
    with pytest.raises(cr.UsageError, match="project_id must be a non-empty string"):
        cr.discover_repository(repo, project_id="   ", observed_at=NOW)  # 1071
    with pytest.raises(cr.UsageError, match="repository_id must be a non-empty string"):
        cr.discover_repository(repo, repository_id="   ", project_id="p", observed_at=NOW)  # 1073
    with pytest.raises(cr.UsageError, match="repository_id must be a non-empty string"):
        cr.discover_repository(repo, repository_id=123, project_id="p", observed_at=NOW)  # type: ignore[arg-type]

    # Invalid overlay read violations (1186-1187) and schema violations (1189-1191).
    with pytest.raises(cr.UsageError, match="invalid ownership overlay"):
        cr.discover_repository(repo, ownership_overlay="does-not-exist-overlay.json", observed_at=NOW)
    with pytest.raises(cr.UsageError, match="invalid ownership overlay"):
        cr.discover_repository(repo, ownership_overlay={"schema": "wrong", "version": 2, "entries": []}, observed_at=NOW)

    # Repository with no supported contracts -> no_supported_contracts_found gap (1218).
    empty_repo = tmp_path / "empty_repo"
    _make_repo(empty_repo, {"README.txt": "nothing supported here\n"})
    reg_empty = cr.discover_repository(empty_repo, observed_at=NOW)
    assert reg_empty["records"] == [] and "no_supported_contracts_found" in reg_empty["gaps"]


def test_overlay_text_and_validate_ownership_overlay_document_errors() -> None:
    assert cr._overlay_text_ok(123, 10) is None  # 1323
    assert cr._overlay_text_ok("   ", 10) is None  # 1326
    assert cr._overlay_text_ok("x" * 11, 10) is None
    assert cr._overlay_text_ok("a\x01b", 10) is None  # 1328
    assert cr._overlay_text_ok("sk-abcdefghijklmnopqrstuvwx", 100) is None  # 1330
    assert cr._overlay_text_ok("  ok  ", 10) == "ok"

    v_nonmap = cr.validate_ownership_overlay_document([1])
    assert _codes(v_nonmap) == {"OWNERSHIP_OVERLAY_SCHEMA_INVALID"}  # 1351

    bad_top = {"schema": "wrong", "version": True, "description": "x" * 1001, "extra_key": 1, "entries": []}
    msgs = _messages(cr.validate_ownership_overlay_document(bad_top))
    assert "unknown ownership overlay field(s)" in msgs
    assert "ownership overlay schema must be" in msgs
    assert "ownership overlay version must be" in msgs  # bool version rejected
    assert "description must be a string" in msgs
    assert "entries must be a non-empty list" in msgs

    assert "description must be a string" in _messages(
        cr.validate_ownership_overlay_document({**_valid_overlay(), "description": 123})
    )

    entries = [
        "not-a-mapping",  # 1386-1388
        {},  # missing all required fields -> display=label, continue (1399-1407)
        {**_valid_overlay_entry(), "source_path": ""},  # empty path -> _validate_relative_path raises UsageError
        {**_valid_overlay_entry(path="contracts/dup.json")},  # duplicate source_path later
        {**_valid_overlay_entry(path="contracts/dup.json")},
        {**_valid_overlay_entry(), "extra_entry_field": True},  # extra entry key (1391-1398)
        {**_valid_overlay_entry(path="contracts/o1.json"), "owner": 123},  # invalid owner (1424-1425)
        {**_valid_overlay_entry(path="contracts/o2.json"), "owner_status": "BAD"},  # 1427-1428
        {**_valid_overlay_entry(path="contracts/o3.json"), "owner": "named", "owner_status": "UNKNOWN"},  # 1430-1431
        {**_valid_overlay_entry(path="contracts/o4.json"), "owner": "UNKNOWN", "owner_status": "EXPLICIT"},  # 1432-1433
        {**_valid_overlay_entry(path="contracts/c1.json"), "consumers": "not-list"},  # 1437-1439
        {**_valid_overlay_entry(path="contracts/c2.json"), "consumers": [f"c{i}" for i in range(101)]},  # 1440-1441
        {**_valid_overlay_entry(path="contracts/c3.json"), "consumers": ["ok", "ok", 42]},  # dup + invalid consumer
        {**_valid_overlay_entry(path="contracts/c4.json"), "consumers_status": "BAD"},  # 1455-1456
        {**_valid_overlay_entry(path="contracts/c5.json"), "consumers": [], "consumers_status": "EXPLICIT"},  # 1457-1458
        {**_valid_overlay_entry(path="contracts/c6.json"), "consumers": ["a"], "consumers_status": "UNRESOLVED"},  # 1459-1460
        {**_valid_overlay_entry(path="contracts/h.json"), "content_sha256": "BADSHA"},  # 1463-1464
        {**_valid_overlay_entry(path="contracts/ev1.json"), "evidence_refs": "not-list"},  # 1468-1470
        {**_valid_overlay_entry(path="contracts/ev2.json"), "evidence_refs": [f"e{i}" for i in range(51)]},  # 1471-1472
        {**_valid_overlay_entry(path="contracts/ev3.json"), "evidence_refs": [""], "owner_status": "EXPLICIT"},  # 1474-1480 + 1483-1488
        {**_valid_overlay_entry(path="contracts/r1.json"), "rationale": ""},  # 1491-1492
        {**_valid_overlay_entry(path="contracts/r2.json"), "rationale": "sk-abcdefghijklmnopqrstuvwx"},
        {**_valid_overlay_entry(path="contracts/r3.json"), "rationale": "Valid rationale."},  # valid rationale
    ]
    entries.append({**_valid_overlay_entry(), "source_path": 123})
    violations = cr.validate_ownership_overlay_document(_valid_overlay(entries))
    msg = _messages(violations)
    assert "overlay entry must be an object" in msg
    assert "missing required field(s)" in msg
    assert "invalid source_path:" in msg
    assert _codes(violations) >= {"OWNERSHIP_OVERLAY_SCHEMA_INVALID", "OWNERSHIP_OVERLAY_DUPLICATE_PATH"}
    for fragment in (
        "unknown overlay entry field(s)",
        "owner must be a safe non-empty string",
        "owner_status must be EXPLICIT or UNKNOWN",
        "owner must be UNKNOWN when owner_status is UNKNOWN",
        "owner_status EXPLICIT requires a concrete owner reference",
        "consumers must be a list",
        "consumers exceeds 100 entries",
        "consumers[2] must be a safe non-empty string",
        "duplicate consumer reference: ok",
        "consumers_status must be EXPLICIT",
        "consumers_status EXPLICIT requires at least one consumer",
        "consumers must be empty unless consumers_status is EXPLICIT",
        "content_sha256 must be 64 lowercase",
        "evidence_refs must be a list",
        "evidence_refs exceeds 50 entries",
        "evidence_refs[0] must be a safe non-empty string",
        "requires at least one evidence_refs entry",
        "rationale must be a safe non-empty string",
    ):
        assert fragment in msg, fragment

    # All-UNKNOWN owner/consumers valid entry with no evidence needed.
    unknown_entry = {
        "source_path": "contracts/u.json", "owner": "UNKNOWN", "owner_status": "UNKNOWN",
        "consumers": [], "consumers_status": "UNRESOLVED", "content_sha256": "b" * 64, "evidence_refs": [],
    }
    assert cr.validate_ownership_overlay_document(_valid_overlay([unknown_entry])) == []


def test_read_and_load_ownership_overlay_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "repo"
    _make_repo(root, {"contracts/a.schema.json": '{"type": "object"}\n'})
    head_sha = _git(root, "rev-parse", "HEAD")

    assert cr._read_ownership_overlay(root, None, head_sha) == (None, None, [])
    assert cr._read_ownership_overlay(root, False, head_sha) == (None, None, [])

    doc_inline, meta_inline, v_inline = cr._read_ownership_overlay(root, _valid_overlay(), head_sha)
    assert v_inline == [] and meta_inline["repo_relative"] is False and meta_inline["entry_count"] == 1
    doc_inline2, meta_inline2, _ = cr._read_ownership_overlay(
        root, {"schema": 123, "version": True, "entries": "bad"}, head_sha
    )
    assert meta_inline2["schema"] is None and meta_inline2["version"] is None and meta_inline2["entry_count"] == 0

    # auto when default file absent (1525).
    doc_auto, meta_auto, v_auto = cr._read_ownership_overlay(root, True, head_sha)
    assert doc_auto is None and v_auto == [] and meta_auto["enabled"] is False and meta_auto["present"] is False
    doc_auto2, meta_auto2, _ = cr._read_ownership_overlay(root, "AUTO", head_sha)
    assert doc_auto2 is None and meta_auto2["enabled"] is False

    # Invalid spec type (1528-1538) and missing path (1542-1553).
    _, _, v_type = cr._read_ownership_overlay(root, 123, head_sha)
    assert _codes(v_type) == {"OWNERSHIP_OVERLAY_SCHEMA_INVALID"}
    _, _, v_missing = cr._read_ownership_overlay(root, "nope/overlay.json", head_sha)
    assert _codes(v_missing) == {"OWNERSHIP_OVERLAY_MISSING"}

    # Default auto file present inside repo.
    auto_file = root / cr.DEFAULT_OWNERSHIP_OVERLAY
    _write_json(auto_file, _valid_overlay())
    _commit_all(root, "add default overlay")
    new_head = _git(root, "rev-parse", "HEAD")
    doc_f, meta_f, v_f = cr._read_ownership_overlay(root, "auto", new_head)
    assert v_f == [] and meta_f["repo_relative"] is True and meta_f["commit_sha"] == new_head
    assert meta_f["path"] == cr.DEFAULT_OWNERSHIP_OVERLAY and meta_f["blob_sha"]

    # Outside-root overlay path -> repo_relative False (1571-1573).
    outside_file = _write_json(tmp_path / "outside-overlay.json", _valid_overlay())
    _, meta_out, v_out = cr._read_ownership_overlay(root, outside_file, new_head)
    assert v_out == [] and meta_out["repo_relative"] is False and meta_out["path"] == "outside-overlay.json"
    assert meta_out["commit_sha"] is None

    # Size limit exceeded (monkeypatch MAX_FILE_BYTES).
    with monkeypatch.context() as m:
        m.setattr(cr, "MAX_FILE_BYTES", 10)
        _, _, v_big = cr._read_ownership_overlay(root, outside_file, new_head)
        assert _codes(v_big) == {"OWNERSHIP_OVERLAY_INVALID"}
        assert "exceeds 10 bytes" in _messages(v_big)

    # Non-UTF8 overlay (1597-1607).
    bad_utf8 = root / "bad-utf8-overlay.json"
    bad_utf8.write_bytes(b"\xff\xfe")
    _, _, v_u8 = cr._read_ownership_overlay(root, bad_utf8, new_head)
    assert "not valid UTF-8" in _messages(v_u8)

    # Secret-like text inside overlay (1608-1618).
    sec_overlay = _write(root / "sec-overlay.json", '{"owner": "password = 1234567890abcdef1234"}')
    _, _, v_sec = cr._read_ownership_overlay(root, sec_overlay, new_head)
    assert "secret-like text" in _messages(v_sec)

    # Duplicate JSON key and JSONDecodeError details (1620-1636).
    dup_overlay = _write(root / "dup-overlay.json", '{"a": 1, "a": 2}')
    _, _, v_dup = cr._read_ownership_overlay(root, dup_overlay, new_head)
    assert "duplicate JSON key 'a'" in _messages(v_dup)
    syn_overlay = _write(root / "syn-overlay.json", "{\n  bad")
    _, _, v_syn = cr._read_ownership_overlay(root, syn_overlay, new_head)
    assert "at line" in _messages(v_syn)

    # Valid JSON non-dict root -> returns doc as-is with default metadata (1637 False, 1644).
    arr_overlay = _write(root / "arr-overlay.json", "[1, 2]")
    doc_arr, meta_arr, v_arr = cr._read_ownership_overlay(root, arr_overlay, new_head)
    assert doc_arr == [1, 2] and v_arr == [] and meta_arr["entry_count"] == 0

    # Unreadable overlay (resolve/read_bytes OSError at 1554-1567).
    with monkeypatch.context() as m:
        def boom_read(self: Path):
            if self.name == "outside-overlay.json":
                raise OSError("permission denied")
            return orig_read(self)

        orig_read = Path.read_bytes
        m.setattr(Path, "read_bytes", boom_read)
        _, _, v_unr = cr._read_ownership_overlay(root, outside_file, new_head)
        assert "is unreadable" in _messages(v_unr)

    # load_ownership_overlay on non-git root (git_head_info raises CanonRegistryError -> head_sha None at 1655-1657).
    nongit = tmp_path / "nongit"
    nongit.mkdir()
    with pytest.raises(cr.UsageError, match="ownership overlay not found"):
        cr.load_ownership_overlay("auto", root=nongit)  # 1661-1662
    valid_ol_file = _write_json(nongit / "ol.json", _valid_overlay())
    doc_ok, meta_ok = cr.load_ownership_overlay(valid_ol_file, root=nongit)
    assert meta_ok["valid"] is True and meta_ok["commit_sha"] is None and meta_ok["version"] == 1
    with pytest.raises(cr.UsageError, match="invalid ownership overlay"):
        cr.load_ownership_overlay({"bad": True}, root=nongit)  # 1659-1660
    with pytest.raises(cr.UsageError, match="invalid ownership overlay"):
        cr.load_ownership_overlay(_valid_overlay([{"owner": 1}]), root=nongit)  # schema violations in load (1663-1665)


def test_apply_ownership_overlay_merge_paths() -> None:
    records = [
        "not-a-record",  # skipped at 1704
        {"source_path": 123},  # non-str source_path not indexed in by_path
        {
            "source_path": "contracts/a.json", "contract_id": "canon-a",
            "owner": "src-owner", "owner_status": "EXPLICIT",
            "consumers": ["c1"], "consumers_status": "EXPLICIT",
            "content_sha256": "1" * 64, "evidence_refs": ["e1"],
        },
        {
            "source_path": "contracts/b.json", "contract_id": "canon-b",
            "owner": "UNKNOWN", "owner_status": "UNKNOWN",
            "consumers": [], "consumers_status": "UNRESOLVED",
            "content_sha256": "2" * 64, "evidence_refs": None,
        },
        {
            "source_path": "contracts/c.json", "contract_id": None,
            "owner": "UNKNOWN", "owner_status": "UNKNOWN",
            "consumers": [], "consumers_status": "UNRESOLVED",
            "content_sha256": "3" * 64,
        },
    ]
    # entries not a list -> stats entries_total 0.
    res0, res_map0, v0, st0 = cr._apply_ownership_overlay(records, {"entries": "bad"}, None)
    assert st0["entries_total"] == 0 and res_map0 == {} and v0 == []

    meta = {"path": "governance/canon-ownership.json", "sha256": "f" * 64, "repo_relative": True}
    entries = [
        "not-mapping",  # skipped 1738
        {"source_path": 123},  # skipped 1741
        {**_valid_overlay_entry("contracts/unknown.json")},  # unknown path
        {**_valid_overlay_entry("contracts/a.json", sha256="9" * 64)},  # stale
        # Conflict: owner explicit mismatch
        {**_valid_overlay_entry("contracts/a.json", sha256="1" * 64), "owner": "other-owner"},
        # Conflict: overlay owner UNKNOWN vs source EXPLICIT
        {**_valid_overlay_entry("contracts/a.json", sha256="1" * 64), "owner": "UNKNOWN", "owner_status": "UNKNOWN",
         "consumers_status": "UNRESOLVED", "consumers": []},
        # Conflict: consumers explicit mismatch on fresh record with consumers EXPLICIT
        {**_valid_overlay_entry("contracts/a.json", sha256="1" * 64), "owner": "src-owner", "consumers": ["different-consumer"]},
        # Conflict: consumers_status UNRESOLVED vs source EXPLICIT consumers
        {**_valid_overlay_entry("contracts/a.json", sha256="1" * 64), "owner": "src-owner", "consumers_status": "UNRESOLVED", "consumers": []},
        # Applied on b.json with explicit owner/consumers and missing evidence_refs list on record
        {**_valid_overlay_entry("contracts/b.json", sha256="2" * 64), "owner": "overlay-owner", "consumers": ["svc-1"], "consumers_status": "EXPLICIT"},
        # Applied on c.json with UNKNOWN owner and UNRESOLVED consumers -> unknown_owner_entries and unresolved_consumer_entries
        {**_valid_overlay_entry("contracts/c.json", sha256="3" * 64), "owner": "UNKNOWN", "owner_status": "UNKNOWN",
         "consumers": [], "consumers_status": "UNRESOLVED"},
    ]
    # c.json can only be processed once; add d.json for UNKNOWN consumers_status variant.
    rec_d = {
        "source_path": "contracts/d.json", "contract_id": "canon-d",
        "owner": "UNKNOWN", "owner_status": "UNKNOWN",
        "consumers": [], "consumers_status": "UNRESOLVED",
        "content_sha256": "4" * 64, "evidence_refs": ["governance/canon-ownership.json@" + "f" * 64],
    }
    records_with_d = [*records, rec_d]
    entries.append({
        **_valid_overlay_entry("contracts/d.json"),
        "owner": "UNKNOWN", "owner_status": "UNKNOWN", "consumers": [], "consumers_status": "UNKNOWN",
        "content_sha256": "4" * 64,
    })
    resolved, res_map, viols, stats = cr._apply_ownership_overlay(records_with_d, {"entries": entries}, meta)
    # First entry for contracts/a.json (stale sha) consumed the non-stale branch; subsequent a.json entries re-evaluated independently.
    codes = _codes(viols)
    assert "OWNERSHIP_OVERLAY_UNKNOWN_PATH" in codes
    assert "OWNERSHIP_OVERLAY_STALE" in codes
    assert "OWNERSHIP_OVERLAY_CONFLICT" in codes
    assert stats["unknown_paths"] == 1
    assert stats["conflicts"] == 4  # owner mismatch, owner UNKNOWN vs EXPLICIT, consumers differ, consumers_status unresolved
    assert stats["applied"] == 3  # b.json, c.json, d.json
    by_path = {r["source_path"]: r for r in resolved if isinstance(r, Mapping) and isinstance(r.get("source_path"), str)}
    assert by_path["contracts/b.json"]["owner"] == "overlay-owner"
    expected_ref = "governance/canon-ownership.json@" + "f" * 64
    assert expected_ref in by_path["contracts/b.json"]["evidence_refs"]
    assert by_path["contracts/c.json"]["owner_status"] == "UNKNOWN"
    assert by_path["contracts/d.json"]["consumers_status"] == "UNKNOWN"
    # overlay_ref already present on d.json -> not duplicated.
    assert by_path["contracts/d.json"]["evidence_refs"].count(expected_ref) == 1
    assert set(res_map) == {"contracts/b.json", "contracts/c.json", "contracts/d.json"}
    assert res_map["contracts/b.json"]["overlay_ref"] == expected_ref
    # Non-repo-relative metadata yields overlay_ref None.
    _, rm_no_ref, _, _ = cr._apply_ownership_overlay(
        [records_with_d[3]], {"entries": [{**_valid_overlay_entry("contracts/b.json", sha256="2" * 64)}]}, None
    )
    assert rm_no_ref["contracts/b.json"]["overlay_ref"] is None


# ---------------------------------------------------------------------------
# JSON Schema instance validation and structural schema validation
# ---------------------------------------------------------------------------


def test_resolve_local_ref_pointer_rules() -> None:
    doc = {"a/b": {"~key": [{"type": "string"}]}, "plain": 1}
    assert cr._resolve_local_ref(doc, "other.json#/a") is cr._NO_DEPENDENCIES  # 1952-1953
    assert cr._resolve_local_ref(doc, 123) is cr._NO_DEPENDENCIES
    assert cr._resolve_local_ref(doc, "#") == doc  # 1955-1956
    assert cr._resolve_local_ref(doc, "#anchor") is cr._NO_DEPENDENCIES  # 1957-1958
    assert cr._resolve_local_ref(doc, "#/a~1b/~0key/0") == {"type": "string"}  # 1960-1965
    assert cr._resolve_local_ref(doc, "#/a~1b/~0key/99") is cr._NO_DEPENDENCIES  # 1966-1967
    assert cr._resolve_local_ref(doc, "#/a~1b/~0key/notnum") is cr._NO_DEPENDENCIES
    assert cr._resolve_local_ref(doc, "#/missing/deep") is cr._NO_DEPENDENCIES


def test_validate_instance_against_schema_all_keywords() -> None:
    # Boolean and non-dict schemas.
    v_false = cr.validate_instance_against_schema("anything", False, root_schema={})
    assert _codes(v_false) == {"SCHEMA_VALIDATION_ERROR"} and "false schema" in v_false[0]["message"]  # 1998-2008
    assert cr.validate_instance_against_schema("x", True, root_schema={}) == []
    assert cr.validate_instance_against_schema("x", "not-a-schema-dict", root_schema={}) == []  # 2010-2011

    # $ref unresolved external/local and resolved local.
    root_s = {
        "$defs": {
            "pos": {"type": "integer", "minimum": 5},
            "shared": {"type": "string", "minLength": 3},
        }
    }
    assert _codes(cr.validate_instance_against_schema(1, {"$ref": "#/defs/missing"}, root_schema=root_s)) == {
        "SCHEMA_UNRESOLVED_REF"
    }
    assert "SCHEMA_UNRESOLVED_REF" in _codes(
        cr.validate_instance_against_schema(1, {"$ref": "https://example.com/s.json"}, root_schema=root_s)
    )
    assert cr.validate_instance_against_schema(7, {"$ref": "#/$defs/pos"}, root_schema=root_s) == []
    assert "minimum 5" in _messages(cr.validate_instance_against_schema(2, {"$ref": "#/$defs/pos"}, root_schema=root_s))

    # const and enum and type.
    assert "const" in _messages(cr.validate_instance_against_schema("b", {"const": "a"}))
    assert cr.validate_instance_against_schema("a", {"const": "a"}) == []
    assert "value must be one of" in _messages(cr.validate_instance_against_schema("z", {"enum": ["a", "b"]}))
    assert cr.validate_instance_against_schema("b", {"enum": ["a", "b"]}) == []
    assert cr.validate_instance_against_schema(None, {"type": ["string", "null"]}) == []
    assert "expected type" in _messages(cr.validate_instance_against_schema(5, {"type": ["string", "null"]}))
    assert cr.validate_instance_against_schema(5, {"type": 123}) == []  # type_list empty

    # String keywords.
    s_schema = {
        "type": "string", "minLength": 3, "maxLength": 6, "pattern": "^[A-Z]+$",
        "format": "date-time",
    }
    v_str = cr.validate_instance_against_schema("ab", s_schema)
    msg_str = _messages(v_str)
    assert "shorter than minLength 3" in msg_str and "does not match pattern" in msg_str and "RFC3339 date-time" in msg_str
    assert "longer than maxLength 6" in _messages(cr.validate_instance_against_schema("ABCDEFG", {"maxLength": 6}))
    # Invalid regex in pattern is ignored via re.error except block (2104-2105).
    assert cr.validate_instance_against_schema("abc", {"pattern": "["}) == []
    assert cr.validate_instance_against_schema("2026-12-31T00:00:00Z", {"format": "date-time"}) == []
    assert "YYYY-MM-DD" in _messages(cr.validate_instance_against_schema("31-12-2026", {"format": "date"}))
    assert cr.validate_instance_against_schema("2026-12-31", {"format": "date"}) == []

    # Numeric minimum/maximum (bool is excluded from numeric checks).
    assert "below minimum 5" in _messages(cr.validate_instance_against_schema(2, {"minimum": 5}))
    assert "above maximum 5" in _messages(cr.validate_instance_against_schema(7, {"maximum": 5}))
    assert cr.validate_instance_against_schema(True, {"minimum": 5, "maximum": 0}) == []

    # Array keywords.
    arr_schema = {"type": "array", "minItems": 3, "maxItems": 4, "uniqueItems": True, "items": {"type": "integer"}}
    v_arr = cr.validate_instance_against_schema(["a", "a"], {**arr_schema, "maxItems": 2, "minItems": 3, "items": {"type": "integer"}})
    msg_arr = _messages(v_arr)
    assert "shorter than minItems 3" in msg_arr or "array items are not unique" in msg_arr
    v_arr2 = cr.validate_instance_against_schema([1, "x", "y", "z", "w"], arr_schema)
    msg_arr2 = _messages(v_arr2)
    assert "longer than maxItems 4" in msg_arr2 and "expected type" in msg_arr2
    assert "items are not unique" in _messages(cr.validate_instance_against_schema([{"k": 1}, {"k": 1}], {"uniqueItems": True}))
    item_path_v = cr.validate_instance_against_schema([1, "bad"], {"items": {"type": "integer"}})
    assert item_path_v[0]["path"] == "$[1]"  # 2192-2198

    # Object keywords: required, properties, propertyNames, additionalProperties false and schema.
    obj_schema = {
        "type": "object",
        "required": ["must_have"],
        "properties": {"known": {"type": "string", "minLength": 5}},
        "propertyNames": {"pattern": "^[a-z_]+$"},
        "additionalProperties": False,
    }
    v_obj = cr.validate_instance_against_schema({"known": "ab", "Bad-Extra": 1}, obj_schema)
    msg_obj = _messages(v_obj)
    assert "missing required property 'must_have'" in msg_obj
    assert "string shorter than minLength 5" in msg_obj
    assert "additional property 'Bad-Extra' is not allowed" in msg_obj  # 2241-2250
    # propertyNames failure produces path with <key:...>.
    pn_v = cr.validate_instance_against_schema({"UPPER": 1}, {"propertyNames": {"pattern": "^[a-z]+$"}})
    assert pn_v and "<key:UPPER>" in pn_v[0]["path"]  # 2227-2235

    addl_schema_v = cr.validate_instance_against_schema({"extra": "bad"}, {"additionalProperties": {"type": "integer"}})
    assert addl_schema_v and "expected type" in addl_schema_v[0]["message"]  # 2251-2258
    assert cr.validate_instance_against_schema({"known": "ok"}, obj_schema) == [] or "additional property" not in _messages(
        cr.validate_instance_against_schema({"known": "valid_str"}, {**obj_schema, "additionalProperties": {"type": "integer"}})
    )
    # Explicit additionalProperties schema success:
    assert cr.validate_instance_against_schema({"extra": 3}, {"additionalProperties": {"type": "integer"}}) == []

    # allOf / anyOf / oneOf.
    assert "minimum" in _messages(cr.validate_instance_against_schema(1, {"allOf": [{"minimum": 5}]}))
    anyof_v = cr.validate_instance_against_schema(1, {"anyOf": [{"type": "string"}, {"minimum": 5}]})
    assert "does not match any anyOf branch" in _messages(anyof_v)  # 2270-2280
    assert cr.validate_instance_against_schema("ok", {"anyOf": [{"type": "string"}, {"minimum": 5}]}) == []
    oneof_v0 = cr.validate_instance_against_schema(True, {"oneOf": [{"type": "string"}, {"type": "integer"}]})
    assert "value matches 0 oneOf branches, expected 1" in _messages(oneof_v0)  # 2281-2291
    oneof_v2 = cr.validate_instance_against_schema(5, {"oneOf": [{"type": "integer"}, {"minimum": 1}]})
    assert "value matches 2 oneOf branches, expected 1" in _messages(oneof_v2)

    # if / then / else.
    cond_schema = {
        "if": {"properties": {"kind": {"const": "a"}}, "required": ["kind"]},
        "then": {"required": ["a_field"]},
        "else": {"required": ["b_field"]},
    }
    then_v = cr.validate_instance_against_schema({"kind": "a"}, cond_schema)
    else_v = cr.validate_instance_against_schema({"kind": "b"}, cond_schema)
    assert any("a_field" in v["message"] for v in then_v)  # 2292-2297
    assert any("b_field" in v["message"] for v in else_v)


def test_validate_json_schema_document_structural_errors() -> None:
    assert _codes(cr.validate_json_schema_document(42, "s.json")) == {"JSON_SCHEMA_INVALID"}
    assert _codes(cr.validate_json_schema_document({"$schema": 123}, "s.json")) == {"JSON_SCHEMA_VERSION_INVALID"}
    assert cr.validate_json_schema_document(True, "s.json") == []  # boolean root schema allowed

    doc = {
        "$ref": 123,  # non-str ref -> JSON_SCHEMA_REF_INVALID (2339-2342)
        "type": "not-a-json-type",  # 2360
        "required": ["a", "a"],  # duplicate required -> 2381
        "enum": [],  # empty enum -> 2393-2403
        "properties": {"bad_node": 123},  # non-dict subschema -> 2326-2335
        "patternProperties": "not-a-dict",  # non-dict mapping -> 2408-2419
        "additionalProperties": "invalid-addl",  # 2503-2512
        "pattern": 999,  # non-str pattern -> 2515-2525
        "minLength": -1,  # negative bound -> 2541-2551
        "maxItems": True,  # bool bound -> 2541-2551
    }
    v = cr.validate_json_schema_document(doc, "contracts/bad.schema.json")
    codes = _codes(v)
    assert {
        "JSON_SCHEMA_REF_INVALID", "JSON_SCHEMA_TYPE_INVALID", "JSON_SCHEMA_REQUIRED_INVALID",
        "JSON_SCHEMA_ENUM_INVALID", "JSON_SCHEMA_INVALID", "JSON_SCHEMA_MAPPING_INVALID",
        "JSON_SCHEMA_ADDITIONAL_PROPERTIES_INVALID", "JSON_SCHEMA_PATTERN_INVALID", "JSON_SCHEMA_BOUND_INVALID",
    } <= codes, codes

    doc2 = {
        "type": ["string", "invalid_type"],  # list type with invalid member -> 2362-2373
        "required": [1, 2],  # non-str required items
        "enum": "not-a-list",
        "$defs": "not-dict",  # $defs non-dict mapping
        "definitions": {"ok_def": {"$ref": "#/definitions/missing"}},  # unresolved local ref (2343-2355)
        "patternProperties": {"[": {"type": "string"}},  # invalid regex property name (2421-2435)
        "items": [{"type": "string"}, 77],  # list items with invalid node (2447-2456)
        "not": False,  # boolean schema node -> early return at 2323-2324
        "if": {"type": "object"},
        "then": {"type": "object"},
        "else": {"type": "string"},
        "contains": {"type": "string"},
        "propertyNames": {"type": "string"},
        "allOf": [],  # empty combinator (2469-2479)
        "anyOf": "not-list",  # non-list combinator
        "oneOf": [5],  # combinator containing invalid schema node (2481-2489)
        "additionalProperties": {"type": "integer"},  # dict additionalProperties recursed (2493-2501)
        "properties": {"p_bad_pattern": {"pattern": "("}},  # invalid regex pattern (2527-2539)
    }
    v2 = cr.validate_json_schema_document(doc2, "contracts/bad2.schema.json")
    codes2 = _codes(v2)
    assert {
        "JSON_SCHEMA_TYPE_INVALID", "JSON_SCHEMA_REQUIRED_INVALID", "JSON_SCHEMA_ENUM_INVALID",
        "JSON_SCHEMA_MAPPING_INVALID", "JSON_SCHEMA_UNRESOLVED_REF", "JSON_SCHEMA_PATTERN_INVALID",
        "JSON_SCHEMA_INVALID", "JSON_SCHEMA_COMBINATOR_INVALID", "JSON_SCHEMA_PATTERN_INVALID",
    } <= codes2, codes2

    # Valid $ref to root '#' resolves without unresolved error.
    assert cr.validate_json_schema_document({"$ref": "#", "type": "object"}, "s.json") == []


# ---------------------------------------------------------------------------
# OpenAPI / AsyncAPI structural validation
# ---------------------------------------------------------------------------


def test_openapi_schema_parameters_response_validation() -> None:
    # Direct _check_openapi_schema tests for schema-level edge branches.
    viols: list[dict] = []
    doc = {"$defs": {"Str": {"type": "string"}}}
    cr._check_openapi_schema(doc, True, "/s_bool", "api.json", "rule", viols)
    assert viols == []  # boolean schema (2596-2597)
    cr._check_openapi_schema(doc, "bad", "/s_nonobj", "api.json", "rule", viols)
    assert "OPENAPI_SCHEMA_INVALID" in _codes(viols)  # 2601

    viols.clear()
    schema_bad = {
        "$ref": "",  # empty ref -> OPENAPI_REF_INVALID
        "type": ["string", 123],  # invalid type list -> OPENAPI_SCHEMA_TYPE_INVALID
        "properties": "not-dict",  # properties non-dict -> OPENAPI_SCHEMA_PROPERTIES_INVALID
        "required": [1],  # non-str required -> OPENAPI_SCHEMA_REQUIRED_INVALID
        "enum": "not-list",  # enum non-list -> OPENAPI_SCHEMA_ENUM_INVALID
        "allOf": [],  # empty combinator
        "oneOf": "not-list",  # non-list combinator
        "additionalProperties": 42,  # invalid additionalProperties
        "items": "not-schema",  # items non-schema
    }
    cr._check_openapi_schema(doc, schema_bad, "/s", "api.json", "rule", viols)
    codes = _codes(viols)
    assert {
        "OPENAPI_REF_INVALID", "OPENAPI_SCHEMA_TYPE_INVALID", "OPENAPI_SCHEMA_PROPERTIES_INVALID",
        "OPENAPI_SCHEMA_REQUIRED_INVALID", "OPENAPI_SCHEMA_ENUM_INVALID", "OPENAPI_SCHEMA_COMBINATOR_INVALID",
        "OPENAPI_SCHEMA_ADDITIONAL_PROPERTIES_INVALID", "OPENAPI_SCHEMA_ITEMS_INVALID",
    } <= codes, codes

    # $ref variants: unresolved local, external warning, valid local recursion, cycle guard.
    viols2: list[dict] = []
    doc_ref = {"components": {"schemas": {"Node": {"type": "object", "properties": {"child": {"$ref": "#/components/schemas/Node"}}}}}}
    cr._check_openapi_schema(doc_ref, {"$ref": "#/components/schemas/Node"}, "/r", "api.json", "rule", viols2)
    assert viols2 == []  # self-referencing schema terminates via seen_refs
    cr._check_openapi_schema(doc_ref, {"$ref": "#/components/schemas/Missing"}, "/m", "api.json", "rule", viols2)
    assert "OPENAPI_UNRESOLVED_REF" in _codes(viols2)
    viols3: list[dict] = []
    cr._check_openapi_schema(doc_ref, {"$ref": "https://external.example/schema.json"}, "/e", "api.json", "rule", viols3)
    assert _codes(viols3) == {"OPENAPI_EXTERNAL_REF_UNVERIFIED"} and viols3[0]["severity"] == "WARNING"  # 2628-2637

    # Valid properties/items/combinators/additionalProperties dict recursion.
    viols4: list[dict] = []
    cr._check_openapi_schema(
        doc_ref,
        {
            "type": "object",
            "properties": {"a": {"type": "string"}},
            "required": ["a"],
            "enum": ["x"],
            "items": False,
            "oneOf": [{"type": "string"}],
            "additionalProperties": {"type": "integer"},
        },
        "/ok", "api.json", "rule", viols4,
    )
    assert viols4 == []

    # _check_openapi_parameters all branches.
    doc_p = {"components": {"parameters": {"Limit": {"name": "limit", "in": "query", "required": False, "schema": {"type": "integer"}}}}}
    pv: list[dict] = []
    cr._check_openapi_parameters(doc_p, "not-a-list", "/p", "api.json", "rule", pv)
    assert _codes(pv) == {"OPENAPI_PARAMETERS_INVALID"}  # 2744-2747

    pv.clear()
    params = [
        "not-dict",  # 2752-2754
        {"$ref": "#/components/parameters/Missing"},  # unresolved parameter ref (2756-2769)
        {"$ref": "#/components/parameters/Limit"},  # resolved parameter dict (2770-2771)
        {"name": "", "in": "invalid_loc", "required": "yes"},  # name missing, bad location, non-bool required
        {"name": "id", "in": "path", "required": False},  # path parameter not required True (2787-2798)
        {"name": "id", "in": "path", "required": True},  # second id/path -> duplicate parameter (2803-2816)
        {"name": "id", "in": "path", "required": True},
        {"name": "q", "in": "query", "schema": {"type": "bogus_type"}},  # schema checked (2817-2818)
    ]
    cr._check_openapi_parameters(doc_p, params, "/p", "api.json", "rule", pv)
    pcodes = _codes(pv)
    assert {
        "OPENAPI_PARAMETER_INVALID", "OPENAPI_UNRESOLVED_REF", "OPENAPI_PARAMETER_NAME_MISSING",
        "OPENAPI_PARAMETER_LOCATION_INVALID", "OPENAPI_PARAMETER_REQUIRED_INVALID",
        "OPENAPI_PATH_PARAMETER_NOT_REQUIRED", "OPENAPI_DUPLICATE_PARAMETER", "OPENAPI_SCHEMA_TYPE_INVALID",
    } <= pcodes, pcodes

    # _check_openapi_response branches.
    doc_r = {"components": {"responses": {"Ok": {"description": "resolved ok", "content": {"application/json": {"schema": {"type": "string"}}}}}}}
    rv: list[dict] = []
    cr._check_openapi_response(doc_r, "not-dict", "/r0", "api.json", "rule", rv)
    assert _codes(rv) == {"OPENAPI_RESPONSE_INVALID"}  # 2831
    rv.clear()
    cr._check_openapi_response(doc_r, {"$ref": "#/components/responses/Missing"}, "/r1", "api.json", "rule", rv)
    assert "OPENAPI_UNRESOLVED_REF" in _codes(rv) and "description is required" in _messages(rv)  # 2835-2860
    rv.clear()
    cr._check_openapi_response(doc_r, {"$ref": "#/components/responses/Ok"}, "/r2", "api.json", "rule", rv)
    assert rv == []  # resolved response description/content valid (2847-2848)
    rv.clear()
    cr._check_openapi_response(
        doc_r,
        {"description": "   ", "content": {"application/json": "bad-media"}, "extra": 1},
        "/r3", "api.json", "rule", rv,
    )
    assert {"OPENAPI_RESPONSE_DESCRIPTION_MISSING", "OPENAPI_MEDIA_TYPE_INVALID"} <= _codes(rv)
    rv.clear()
    cr._check_openapi_response(doc_r, {"description": "ok", "content": "bad-content"}, "/r4", "api.json", "rule", rv)
    assert "OPENAPI_CONTENT_INVALID" in _codes(rv)
    rv.clear()
    cr._check_openapi_response(doc_r, {"description": "ok", "content": {"application/json": {"schema": {"type": 5}}}}, "/r5", "api.json", "rule", rv)
    assert "OPENAPI_SCHEMA_TYPE_INVALID" in _codes(rv)  # 2880-2888


def test_validate_openapi_document_all_sections() -> None:
    assert _codes(cr.validate_openapi_document("not-dict", "api.json")) == {"OPENAPI_ROOT_INVALID"}

    doc = {
        "openapi": "2.0.0",  # invalid version
        "info": {"title": "  ", "version": None},  # missing title/version
        "paths": {
            "no-leading-slash": {  # invalid path key (2931-2934)
                "get": {"operationId": "dupOp", "responses": {"999": {"description": "weird"}, "abc": {"description": "bad"}}},
                "post": {"operationId": "dupOp", "responses": {}},  # duplicate operationId + empty responses
                "put": "not-an-operation",  # operation non-dict (2952-2954)
            },
            "/item-not-dict": "string-item",  # path item non-dict (2935-2937)
            "/bad-ref": {"$ref": "#/nowhere", "parameters": "not-list"},  # unresolved path ref + parameters invalid
            "/bad-op-id": {"get": {"operationId": "  ", "responses": {"200": "not-dict"}, "requestBody": "bad-rb"}},
            "/rb-ref": {
                "post": {
                    "operationId": "okOp",
                    "parameters": [{"name": "q", "in": "query"}],
                    "requestBody": {"$ref": "#/components/requestBodies/Missing", "required": "yes", "content": "bad"},
                    "responses": {"default": {"description": "ok"}, "2XX": {"description": "ok2"}, 201: {"description": "created"}},
                },
            },
            "/rb-resolved": {
                "post": {
                    "requestBody": {"$ref": "#/components/requestBodies/Good"},
                    "responses": {},
                }
            },
        },
        "components": {
            "schemas": {"Good": {"type": "object"}},
            "parameters": [{"$ref": "#/components/parameters/P1"}, {"name": "p", "in": "header"}],
            "responses": {"R1": {"description": "ok"}},
            "bad-section-type": {},
            "schemas_extra": {},
            "unknownSection": {},
            "x-custom": "ignored extension",
        },
        "servers": [{"url": ""}, "bad-server"],
        "tags": [{"name": ""}, {}],
    }
    # components.bad-section-type is a dict so components loop iterates its keys; add non-dict section under known section name too.
    doc["components"]["schemas_bad_extra"] = {}
    doc["components"]["examples"] = ["not-a-dict"]
    doc["components"]["schemas"]["BadSchema"] = {"type": "nope"}
    # Fix paths['no-leading-slash'] parameters so put branch etc. exercised.
    v = cr.validate_openapi_document(doc, "contracts/api.json")
    codes = _codes(v)
    assert {
        "OPENAPI_VERSION_INVALID", "OPENAPI_INFO_TITLE_MISSING", "OPENAPI_INFO_VERSION_MISSING",
        "OPENAPI_PATH_INVALID", "OPENAPI_PATH_ITEM_INVALID", "OPENAPI_UNRESOLVED_REF",
        "OPENAPI_PARAMETERS_INVALID", "OPENAPI_OPERATION_INVALID", "OPENAPI_DUPLICATE_OPERATION_ID",
        "OPENAPI_OPERATION_ID_INVALID", "OPENAPI_RESPONSES_MISSING", "OPENAPI_RESPONSE_CODE_INVALID",
        "OPENAPI_RESPONSE_INVALID", "OPENAPI_REQUEST_BODY_INVALID", "OPENAPI_REQUEST_BODY_REQUIRED_INVALID",
        "OPENAPI_CONTENT_INVALID", "OPENAPI_COMPONENTS_SECTION_INVALID", "OPENAPI_COMPONENT_SECTION_UNKNOWN",
        "OPENAPI_SERVER_INVALID", "OPENAPI_TAG_INVALID",
    } <= codes, codes
    # servers non-list and tags non-list and components non-dict variants.
    v2 = cr.validate_openapi_document({"openapi": "3.1.0", "info": {"title": "T", "version": "1"}, "paths": "bad", "servers": "bad", "tags": "bad", "components": []}, "a.json")
    assert {"OPENAPI_PATHS_MISSING", "OPENAPI_SERVERS_INVALID", "OPENAPI_TAGS_INVALID", "OPENAPI_COMPONENTS_INVALID"} <= _codes(v2)

    # Valid minimal OpenAPI document with default response and header parameter passes cleanly.
    clean = _sample_openapi()
    clean["paths"]["/items"]["get"]["parameters"] = [{"name": "X-Trace", "in": "header", "schema": {"type": "string"}}]
    clean["paths"]["/items"]["get"]["responses"]["default"] = {"description": "fallback"}
    assert cr.validate_openapi_document(clean, "clean.json") == []

    # Path item $ref non-string triggers OPENAPI_UNRESOLVED_REF (2940-2943).
    v3 = cr.validate_openapi_document({"openapi": "3.0.3", "info": {"title": "T", "version": "1"}, "paths": {"/p": {"$ref": 123}}}, "p.json")
    assert "OPENAPI_UNRESOLVED_REF" in _codes(v3)


def test_validate_asyncapi_document_branches() -> None:
    assert _codes(cr.validate_asyncapi_document([], "a.json")) == {"ASYNCAPI_ROOT_INVALID"}
    v = cr.validate_asyncapi_document(
        {
            "asyncapi": "1.0.0",  # invalid version
            "info": {"title": "OnlyTitle"},  # missing version
            "channels": {
                "goodChan": {"messages": {"m1": {"payload": {"type": "object"}}, "m2": {"messages": "x"}}},
                "badChannel": "string-channel",  # channel non-dict (3110-3112)
                "badMessages": {"messages": "not-dict"},  # messages non-dict (3115-3116)
                "badMsg": {"messages": {"m_bad": "string-message"}},  # message non-dict (3120-3121)
            },
        },
        "asyncapi.json",
    )
    assert {
        "ASYNCAPI_VERSION_INVALID", "ASYNCAPI_INFO_INVALID", "ASYNCAPI_CHANNEL_INVALID",
        "ASYNCAPI_MESSAGES_INVALID", "ASYNCAPI_MESSAGE_INVALID",
    } <= _codes(v)
    assert "ASYNCAPI_CHANNELS_MISSING" in _codes(cr.validate_asyncapi_document({"asyncapi": "3.0.0", "info": {"title": "a", "version": "1"}}, "a.json"))
    ok_doc = {"asyncapi": "2.6.0", "info": {"title": "Ev", "version": "1.0.0"}, "channels": {"c": {"messages": {}}}}
    assert cr.validate_asyncapi_document(ok_doc, "ok.json") == []


# ---------------------------------------------------------------------------
# Content, contract file, YAML policy and exceptions
# ---------------------------------------------------------------------------


def test_validate_coverage_policy_content_and_contract_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Coverage policy INI/JSON/YAML branches (3219-3254).
    assert cr._validate_coverage_policy_text("[run]\nbranch = true\n", ".coveragerc", "coverage_policy") == []
    assert "section" in _messages(cr._validate_coverage_policy_text("branch = true", "setup.cfg", "coverage_policy"))
    assert _codes(cr._validate_coverage_policy_text("{bad", "quality/coverage.json", "coverage_policy")) == {"JSON_INVALID"}
    assert _codes(cr._validate_coverage_policy_text("{}", "quality/coverage.json", "coverage_policy")) == {"COVERAGE_POLICY_INVALID"}
    assert _codes(cr._validate_coverage_policy_text("[1]", "quality/coverage.json", "coverage_policy")) == {"COVERAGE_POLICY_INVALID"}
    assert cr._validate_coverage_policy_text('{"branch": true}', "quality/coverage.json", "coverage_policy") == []
    if cr.yaml_available():
        assert cr._validate_coverage_policy_text("branch: true\n", "quality/coverage.yaml", "coverage_policy") == []
        assert cr._validate_coverage_policy_text("{bad", "quality/coverage.yaml", "coverage_policy")  # load violations returned

    # _validate_content all dispatch branches and non-UTF8 fallback.
    assert _codes(cr._validate_content("openapi", "contracts/a.json", b"\xff")) == {"SOURCE_NOT_UTF8"}  # 3275-3286
    assert cr._validate_content("openapi", "contracts/a.json", json.dumps(_sample_openapi()).encode()) == []
    assert cr._validate_content("openapi", "contracts/a.yaml", b"{broken")  # load violations path
    asyncapi_ok = {"asyncapi": "2.6.0", "info": {"title": "E", "version": "1"}, "channels": {}}
    assert cr._validate_content("asyncapi", "contracts/asyncapi.json", json.dumps(asyncapi_ok).encode()) == []
    assert cr._validate_content("asyncapi", "contracts/asyncapi.yaml", b"{broken")
    assert cr._validate_content("json_schema", "contracts/s.json", b'{"type": "object"}') == []
    assert cr._validate_content("json_schema", "contracts/s.json", b"{bad")
    assert cr._validate_content("event_schema", "contracts/e.json", b'{"type": "object"}') == []
    if cr.yaml_available():
        assert cr._validate_content("event_schema", "contracts/e.yaml", b"type: object\n") == []
        assert cr._validate_content("event_schema", "contracts/e.yaml", b"{broken")
        assert cr._validate_content("yaml_policy", "policies/p.yaml", b"rule: 1\n") == []
        assert cr._validate_content("yaml_policy", "policies/p.yaml", b"[]\n")  # YAML root invalid
    assert cr._validate_content("yaml_policy", "policies/p.yaml", b'{"rule": 1}') == []
    assert cr._validate_content("yaml_policy", "policies/p.yaml", b"{broken")
    assert cr._validate_content("coverage_policy", "coverage.json", b'{"branch": true}') == []
    assert cr._validate_content("sql_schema", "schema.sql", b"CREATE TABLE x (id int);") == []
    assert cr._validate_content("migration", "migrations/001_x.sql", b"-- migration: 1\nSELECT 1;") == []
    assert cr._validate_content("adr", "ADR-1-x.md", b"# ADR-1 X\n\n- Status: Accepted\n- Date: 2026-12-31\n") == []
    assert cr._validate_content("agents_standard", "AGENTS.md", b"# Project\n") == []
    assert _codes(cr._validate_content("other", "other.txt", b"   ")) == {"CONTRACT_EMPTY"}  # 3328-3329
    assert cr._validate_content("other", "other.txt", b"non-empty") == []  # 3330

    # validate_contract_file branches.
    r_missing = cr.validate_contract_file(tmp_path / "missing.json", "openapi")
    assert r_missing["status"] == "FAIL" and _codes(r_missing["violations"]) == {"SOURCE_MISSING"}  # 3341-3351

    unreadable = _write(tmp_path / "unreadable.json", '{"openapi": "3.0.3"}')
    with monkeypatch.context() as m:
        orig_rb = Path.read_bytes
        m.setattr(Path, "read_bytes", lambda self, *args, **kwargs: (_ for _ in ()).throw(OSError("denied")) if self == unreadable else orig_rb(self))
        r_unr = cr.validate_contract_file(unreadable, "openapi")
        assert r_unr["status"] == "FAIL" and _codes(r_unr["violations"]) == {"SOURCE_UNREADABLE"}  # 3354-3364

    sec_file = _write(tmp_path / "secret.yaml", "password = 1234567890abcdefghij\n")
    r_sec = cr.validate_contract_file(sec_file, "yaml_policy")
    assert r_sec["status"] == "FAIL" and _codes(r_sec["violations"]) == {"SECRET_LIKE_SOURCE"}  # 3365-3382

    # Auto-classified valid OpenAPI file with source_path override.
    oa_file = _write_json(tmp_path / "openapi.json", _sample_openapi())
    r_auto = cr.validate_contract_file(oa_file, source_path="contracts/openapi.json")
    assert r_auto["contract_type"] == "openapi" and r_auto["status"] == "PASS" and r_auto["violations"] == []  # 3383-3394

    bad_ct = _write(tmp_path / "custom.txt", "hello")
    with pytest.raises(cr.UsageError, match="unknown contract type"):
        cr.validate_contract_file(bad_ct, "bogus_contract_type")

    # SQL text edge branches (empty, comments only, invalid keyword, migration version warning).
    assert _codes(cr._validate_sql_text("  ", "m.sql", "sql_schema")) == {"SQL_EMPTY"}
    assert _codes(cr._validate_sql_text("-- c\n/* b */", "m.sql", "sql_schema")) == {"SQL_EMPTY"}
    assert "SQL_INVALID" in _codes(cr._validate_sql_text("FOOBAR 123", "m.sql", "sql_schema"))
    assert "MIGRATION_VERSION_MISSING" in _codes(cr._validate_sql_text("CREATE TABLE x (a int);", "plain.sql", "migration"))
    assert cr._validate_sql_text("CREATE TABLE x (a int);", "001_x.sql", "migration") == []

    # ADR and AGENTS text edge branches.
    assert _codes(cr._validate_adr_text("", "a.md")) == {"ADR_EMPTY"}
    assert {"ADR_TITLE_MISSING", "ADR_METADATA_MISSING"} <= _codes(cr._validate_adr_text("no title here\n", "a.md"))
    assert _codes(cr._validate_agents_text("", "AGENTS.md")) == {"AGENTS_STANDARD_EMPTY"}
    assert _codes(cr._validate_agents_text("body without h1\n", "AGENTS.md")) == {"AGENTS_STANDARD_HEADING_MISSING"}

    # validate_yaml_policy_text (3407).
    if cr.yaml_available():
        assert cr.validate_yaml_policy_text("a: 1\n", "p.yaml") == []
        assert _codes(cr.validate_yaml_policy_text("[]\n", "p.yaml")) == {"YAML_POLICY_ROOT_INVALID"}
        assert cr.validate_yaml_policy_text("[]\n", "p.yaml") != []


def test_apply_exceptions_validation_and_matching() -> None:
    with pytest.raises(cr.UsageError, match="exceptions must be a JSON list"):
        cr.apply_exceptions([], "not-exceptions", observed_at=NOW)  # 3425

    base_fields = {
        "owner": "team-owner", "reason": "temporary waiver", "scope": "contracts/openapi.json",
        "expires_at": "2027-12-31T00:00:00Z", "approval_ref": "CHG-100",
    }
    entries = [
        "not-a-dict",  # 3443-3444
        {**base_fields, "exception_id": "sk-abcdefghijklmnopqrstuvwx"},  # secret-bearing id (3447-3449)
        {**base_fields, "exception_id": True},  # bool id -> invalid (3447-3449)
        {**base_fields, "exception_id": "EX-MISSING-F", "owner": "", "reason": 123, "scope": "sk-abcdefghijklmnopqrstuvwx"},  # missing fields (3457-3471)
        {**base_fields, "exception_id": "EX-GLOBAL", "scope": "*"},  # global scope (3473-3482)
        {**base_fields, "exception_id": "EX-BADTIME", "expires_at": "tomorrow-ish"},  # 3485-3494
        {**base_fields, "exception_id": "EX-EXP", "expires_at": "2026-01-01T00:00:00Z"},  # expired (3495-3504)
        {**base_fields, "exception_id": "EX-CODES-BAD", "codes": "NOT_A_LIST"},  # 3508-3519
        {**base_fields, "exception_id": "EX-CODES-EMPTY", "violation_codes": ["OK", "  "]},  # empty code item
        # Auto-id when no exception_id given (3451) and unexpired valid entry with matched_violations=0:
        {**base_fields, "scope": "code:NO_SUCH_CODE", "codes": ["ALSO_NO_MATCH"]},
        # Matchers for the violations below:
        {**base_fields, "exception_id": "EX-BY-CODE", "scope": "code:API_*", "codes": ["API_PATH_*"]},  # 3540-3541
        {**base_fields, "exception_id": "EX-BY-CONTRACT", "scope": "contract:canon-abc*", "codes": []},  # 3543-3544
        {**base_fields, "exception_id": "EX-BY-PATH", "scope": "contracts/event.schema.json", "codes": []},  # base path match (3545-3548)
        {**base_fields, "exception_id": "EX-BY-CID-GLOB", "scope": "canon-xyz*", "codes": []},  # cid fnmatch fallback (3549-3550)
    ]
    violations = [
        {"code": "API_PATH_REMOVED", "path": "other/file.json#/paths/~1x", "message": "m1", "evidence": ["e1"]},
        {"code": "API_PATH_ADDED", "path": "x.json", "message": "m2", "evidence": []},  # code matches API_* scope? NO: codes ["API_PATH_*"] matches! use OTHER_CODE
        {"code": "OTHER_CODE", "contract_id": "canon-abc-123", "path": "y.json", "message": "m3", "evidence": []},
        {"code": "OTHER_CODE2", "contract_id": "canon-abc-123", "path": "z.json", "message": "m3b", "evidence": []},  # second code-only viol not suppressed by contract? It IS suppressed by contract exception
        {"code": "OPENAPI_UNRESOLVED_REF", "path": "contracts/event.schema.json#/paths", "message": "m4", "evidence": []},
        {"code": "CUSTOM_WARN", "contract_id": "canon-xyz-9", "path": "p.json", "message": "m5", "evidence": []},
        {"code": "NO_MATCH_CODE", "path": "unmatched.json", "message": "m6", "evidence": []},
    ]
    result, report = cr.apply_exceptions(violations, {"exceptions": entries}, observed_at=NOW)  # dict wrapper (3423-3424)
    assert report["provided"] == len(entries)
    rejected_ids = {r["exception_id"] for r in report["rejected"]}
    assert {None, "EX-MISSING-F", "EX-GLOBAL", "EX-BADTIME", "EX-EXP", "EX-CODES-BAD", "EX-CODES-EMPTY"} <= rejected_ids
    messages_rej = "\n".join(r["message"] for r in report["rejected"])
    assert "exception_id is invalid or secret-bearing" in messages_rej
    assert "scope(invalid)" in messages_rej  # 3460
    assert "scope must be specific" in messages_rej
    assert "expires_at is not a valid UTC ISO-8601 timestamp" in messages_rej
    assert "codes/violation_codes must be a list of non-empty strings" in messages_rej
    assert any(r["code"] == "EXPIRED" for r in report["rejected"])

    by_msg = {v["message"]: v for v in result}
    assert by_msg["m1"].get("suppressed_by") == "EX-BY-CODE"
    assert by_msg["m2"].get("suppressed_by") == "EX-BY-CODE"  # API_PATH_ADDED matches code:API_* and API_PATH_*
    assert by_msg["m3"].get("suppressed_by") == "EX-BY-CONTRACT"
    assert by_msg["m4"].get("suppressed_by") == "EX-BY-PATH"
    assert by_msg["m5"].get("suppressed_by") == "EX-BY-CID-GLOB"
    assert "suppressed_by" not in by_msg["m6"]
    # Evidence list copied (not shared reference with input).
    assert result[0]["evidence"] is not violations[0]["evidence"]

    applied_map = {a["exception_id"]: a["matched_violations"] for a in report["applied"]}
    assert applied_map["EX-BY-CODE"] == 2
    # Auto-generated exception EX-11 (index 10) matched 0 violations -> present in applied with matched_violations 0.
    auto_entries = [a["exception_id"] for a in report["applied"] if a["exception_id"].startswith("EX-") and a["matched_violations"] == 0]
    assert len(auto_entries) == 1

    # scope "*" rejection does not suppress violations; exception_id missing -> EX-1 auto naming verified directly.
    res_single, rep_single = cr.apply_exceptions(
        [{"code": "C", "path": "p", "message": "x", "evidence": []}],
        [{**base_fields, "scope": "p"}],  # no exception_id -> EX-1
        observed_at=NOW,
    )
    assert res_single[0]["suppressed_by"] == "EX-1"
    assert rep_single["applied"][0]["exception_id"] == "EX-1" and rep_single["applied"][0]["matched_violations"] == 1


# ---------------------------------------------------------------------------
# _finalize_receipt / receipt_exit_code and reference/source verification
# ---------------------------------------------------------------------------


def test_finalize_receipt_and_exit_codes() -> None:
    assert cr._empty_receipt_summary(7)["records_checked"] == 7  # 3588
    sha = "a" * 40
    base_kwargs = dict(
        operation="validate", observed_at=NOW, project_id="p", repository_id="r",
        source_sha=sha, baseline_sha=None, exceptions_report=cr._empty_exceptions_report(), checks=[],
    )
    dep_v = [{"code": "DEPENDENCY_MISSING", "severity": "ERROR", "path": "p", "rule": "r", "message": "m", "evidence": []}]
    r_dep = cr._finalize_receipt(**base_kwargs, violations=dep_v)
    assert r_dep["status"] == "BLOCKED" and r_dep["ok"] is False and cr.receipt_exit_code(r_dep) == 2  # 3630, 3682

    r_empty = cr._finalize_receipt(**base_kwargs, violations=[], empty=True)
    assert r_empty["status"] == "NOT_RUN" and cr.receipt_exit_code(r_empty) == 2  # 3632

    warn_v = [{"code": "W", "severity": "WARNING", "path": "p", "rule": "r", "message": "m", "evidence": []}]
    r_warn = cr._finalize_receipt(**base_kwargs, violations=warn_v)
    assert r_warn["status"] == "PARTIAL" and r_warn["ok"] is True and cr.receipt_exit_code(r_warn) == 0  # 3634
    assert cr.receipt_exit_code({"status": "FAIL"}) == 1

    # Suppressed violations excluded from active error counts.
    supp_v = [{"code": "E", "severity": "ERROR", "path": "p", "rule": "r", "message": "m", "evidence": [], "suppressed_by": "EX-1"}]
    r_supp = cr._finalize_receipt(**base_kwargs, violations=supp_v)
    assert r_supp["status"] == "PASS" and r_supp["summary"]["suppressed"] == 1


def _base_record_for(repo: Path, rel_path: str, head_sha: str, head_blobs: dict[str, str]) -> dict:
    data = (repo / rel_path).read_bytes()
    cid = cr.contract_id_for("p", "r", rel_path)
    return {
        "contract_id": cid, "project_id": "p", "repository_id": "r", "source_path": rel_path,
        "commit_sha": head_sha, "blob_sha": cr.git_blob_sha(data), "content_sha256": cr.sha256_bytes(data),
        "contract_type": cr._classify_file(rel_path, data) or "other",
        "owner": "o", "owner_status": "EXPLICIT", "version": "1", "consumers": [], "consumers_status": "UNRESOLVED",
        "validation_rule": "r", "validation_method": "stdlib-json", "enforcement_status": "ENFORCED",
        "exception_policy": {"status": "UNKNOWN", "policy_ref": None, "exceptions_allowed": None},
        "evidence_refs": [f"{rel_path}@{head_sha}"], "discovered_at": NOW,
    }


def test_verify_path_sha_and_evidence_refs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    sha_v1 = _make_repo(repo, {"contracts/a.json": '{"v": 1}\n', "docs/readme.md": "hi\n"})
    top, head_v1, blobs_v1 = cr.git_head_info(repo)
    blob_v1 = blobs_v1["contracts/a.json"]

    assert cr._verify_path_sha(repo, head_v1, blobs_v1, "contracts/a.json", "badsha") == "INVALID"  # 3694
    assert cr._verify_path_sha(repo, head_v1, blobs_v1, "../outside", "a" * 40) == "INVALID"  # 3697-3698
    assert cr._verify_path_sha(repo, head_v1, blobs_v1, "missing.json", "a" * 40) == "MISSING"  # 3703

    outside_file = _write(tmp_path / "outside.txt", "outside")
    link_out = repo / "link_out.json"
    link_out.symlink_to(outside_file)
    assert cr._verify_path_sha(repo, head_v1, blobs_v1, "link_out.json", "a" * 40) == "INVALID"  # 3706-3707
    assert cr._verify_path_sha(repo, head_v1, blobs_v1, "docs", "a" * 40) == "MISSING"  # directory not file (3708-3709)

    with monkeypatch.context() as m:
        orig_resolve = Path.resolve
        def fake_resolve(self: Path, *a, **k):
            if self.name == "resolve_oserror.json":
                raise PermissionError("denied")  # OSError not FileNotFoundError (3704-3705)
            return orig_resolve(self, *a, **k)
        m.setattr(Path, "resolve", fake_resolve)
        assert cr._verify_path_sha(repo, head_v1, blobs_v1, "resolve_oserror.json", "a" * 40) == "INVALID"

    with monkeypatch.context() as m:
        orig_rb = Path.read_bytes
        m.setattr(Path, "read_bytes", lambda self, *args, **kwargs: (_ for _ in ()).throw(OSError("no read")) if self.name == "a.json" else orig_rb(self))
        assert cr._verify_path_sha(repo, head_v1, blobs_v1, "contracts/a.json", "a" * 40) == "INVALID"  # 3712-3713

    # 64-char sha256 OK and STALE (3717).
    sha256_cur = cr.sha256_bytes((repo / "contracts/a.json").read_bytes())
    assert cr._verify_path_sha(repo, head_v1, blobs_v1, "contracts/a.json", sha256_cur) == "OK"  # 3717
    assert cr._verify_path_sha(repo, head_v1, blobs_v1, "contracts/a.json", "0" * 64) == "STALE"
    assert cr._verify_path_sha(repo, head_v1, blobs_v1, "contracts/a.json", blob_v1) == "OK"  # 3719
    assert cr._verify_path_sha(repo, head_v1, blobs_v1, "contracts/a.json", head_v1) == "OK"  # head_blobs match (3721)

    # Modify worktree file so head_sha reference becomes STALE (3721 False branch).
    _write(repo / "contracts/a.json", '{"v": 2}\n')
    assert cr._verify_path_sha(repo, head_v1, blobs_v1, "contracts/a.json", head_v1) == "STALE"
    # Historical blob v1 (still exists in git object store) != current blob -> STALE (3727 False).
    assert cr._verify_path_sha(repo, head_v1, blobs_v1, "contracts/a.json", blob_v1) == "STALE"
    # Restore file to v1 -> historical blob v1 via cat-file -t blob matches current -> OK (3727 True branch).
    _write(repo / "contracts/a.json", '{"v": 1}\n')
    assert cr._verify_path_sha(repo, head_v1, blobs_v1, "contracts/a.json", blob_v1) == "OK"  # 3727

    # Non-blob non-commit object (tree SHA) -> STALE (3733).
    tree_sha = _git(repo, "rev-parse", "HEAD^{tree}")
    assert cr._verify_path_sha(repo, head_v1, blobs_v1, "contracts/a.json", tree_sha) == "STALE"

    # Commit sha different from head_sha -> rev-parse {sha}:{rel} branches (3728-3732).
    # Add commit v2 adding new file docs/new.json and changing contracts/a.json.
    _write(repo / "docs/new.json", '{"new": true}\n')
    _write(repo / "contracts/a.json", '{"v": 2}\n')
    sha_v2 = _commit_all(repo, "second")
    # Pass commit sha_v1 (not HEAD sha_v2): contracts/a.json in v1 matches current file? Current is v2 -> STALE (3732 False).
    assert cr._verify_path_sha(repo, sha_v2, blobs_v1, "contracts/a.json", sha_v1) == "STALE"
    # Path docs/new.json does not exist in commit v1 -> rev.returncode != 0 -> STALE (3731).
    assert cr._verify_path_sha(repo, sha_v2, blobs_v1, "docs/new.json", sha_v1) == "STALE"
    # Path docs/new.json at commit sha_v2? sha_v2 == current HEAD so caught by line 3720; use a third commit to make sha_v2 historical and matching.
    _git(repo, "commit", "-q", "--allow-empty", "-m", "third")
    sha_v3 = _git(repo, "rev-parse", "HEAD")
    blobs_now = cr.git_head_info(repo)[2]
    assert cr._verify_path_sha(repo, sha_v3, blobs_now, "docs/new.json", sha_v2) == "OK"  # 3732 True

    # _parse_path_ref branches (3738, 3740, 3743, 3745).
    assert cr._parse_path_ref(123) is None
    assert cr._parse_path_ref("no-at-sign") is None
    assert cr._parse_path_ref("sha256:" + "a" * 64) is None  # 3740
    assert cr._parse_path_ref("https://example.com/x@abcdef1") is None
    assert cr._parse_path_ref("@abcdef1") is None and cr._parse_path_ref("path@") is None  # 3743
    assert cr._parse_path_ref("path@short") is None and cr._parse_path_ref("path@" + "z" * 40) is None  # 3745
    assert cr._parse_path_ref("dir/a.json@ABCDEF1234") == ("dir/a.json", "abcdef1234")

    # _verify_evidence_refs branches: non-str/no-@ skipped (3761), invalid ref, INVALID status from _verify_path_sha.
    rec = {"contract_id": "c1", "source_path": "contracts/a.json",
           "evidence_refs": [123, "plain-string", "badref@xyz", f"../outside.json@{'a' * 40}",
                             f"missing.json@{'a' * 40}", f"contracts/a.json@{'0' * 40}"]}
    ev_v, statuses = cr._verify_evidence_refs(repo, sha_v3, blobs_now, rec)
    st_codes = _codes(ev_v)
    assert {"REFERENCE_INVALID", "REFERENCE_MISSING", "STALE_REFERENCE"} <= st_codes
    assert len(statuses) == 4 and len(ev_v) == 4  # 2 non-ref entries skipped at 3761
    assert sum(1 for s in statuses if s["status"] == "INVALID") == 2  # covers 3785-3787 INVALID code branch


def test_check_record_source_all_error_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    head_sha = _make_repo(repo, {
        "contracts/ok.json": '{"type": "object"}\n',
        "sql/bad.sql": "FOOBAR;\n",
    })
    _t, hsha, hblobs = cr.git_head_info(repo)
    base_rec = _base_record_for(repo, "contracts/ok.json", hsha, hblobs)

    # Invalid source_path -> SOURCE_PATH_INVALID and data None (3817-3832).
    vs, data = cr._check_record_source(repo, hsha, hblobs, {**base_rec, "source_path": "../escape.json"}, validate_content=True)
    assert data is None and _codes(vs) == {"SOURCE_PATH_INVALID"}  # 3818-3819

    # Invalid commit_sha format (3835) and stale commit warning (3846-3857).
    vs_c1, _ = cr._check_record_source(repo, hsha, hblobs, {**base_rec, "commit_sha": "bad"}, validate_content=False)
    assert "REGISTRY_SCHEMA_INVALID" in _codes(vs_c1)
    vs_c2, _ = cr._check_record_source(repo, hsha, hblobs, {**base_rec, "commit_sha": "0" * 40}, validate_content=False)
    assert "SOURCE_COMMIT_STALE" in _codes(vs_c2)

    # Missing file (3862-3873).
    vs_m, d_m = cr._check_record_source(repo, hsha, hblobs, {**base_rec, "source_path": "contracts/absent.json"}, validate_content=True)
    assert d_m is None and _codes(vs_m) == {"SOURCE_MISSING"}

    # OSError during resolve (3874-3886).
    with monkeypatch.context() as m:
        orig_resolve = Path.resolve
        m.setattr(Path, "resolve", lambda self, *a, **k: (_ for _ in ()).throw(PermissionError("no")) if self.name == "resolve_fail.json" else orig_resolve(self, *a, **k))
        vs_r, d_r = cr._check_record_source(repo, hsha, hblobs, {**base_rec, "source_path": "contracts/resolve_fail.json"}, validate_content=True)
        assert d_r is None and _codes(vs_r) == {"SOURCE_UNREADABLE"}

    # Symlink outside root -> SOURCE_OUTSIDE_REPOSITORY (3888-3899).
    outside = _write(tmp_path / "outside.json", "{}")
    (repo / "contracts/link_outside.json").symlink_to(outside)
    vs_out, d_out = cr._check_record_source(repo, hsha, hblobs, {**base_rec, "source_path": "contracts/link_outside.json"}, validate_content=False)
    assert d_out is None and "SOURCE_OUTSIDE_REPOSITORY" in _codes(vs_out)

    # Directory source path -> SOURCE_MISSING not a regular file (3900-3912).
    vs_dir, d_dir = cr._check_record_source(repo, hsha, hblobs, {**base_rec, "source_path": "contracts"}, validate_content=False)
    assert d_dir is None and _codes(vs_dir) == {"SOURCE_MISSING"}
    assert any("not a regular file" in v["message"] for v in vs_dir)

    # read_bytes OSError (3913-3927).
    with monkeypatch.context() as m:
        orig_rb = Path.read_bytes
        m.setattr(Path, "read_bytes", lambda self, *args, **kwargs: (_ for _ in ()).throw(OSError("no")) if self.name == "ok.json" else orig_rb(self))
        vs_rb, d_rb = cr._check_record_source(repo, hsha, hblobs, base_rec, validate_content=False)
        assert d_rb is None and _codes(vs_rb) == {"SOURCE_UNREADABLE"}

    # content_sha256 invalid format (3931) and content changed (3944) and content validation + contract_id tagging (3954-3973).
    vs_fmt, _ = cr._check_record_source(repo, hsha, hblobs, {**base_rec, "content_sha256": "bad"}, validate_content=False)
    assert "REGISTRY_SCHEMA_INVALID" in _codes(vs_fmt)
    vs_chg, _ = cr._check_record_source(repo, hsha, hblobs, {**base_rec, "content_sha256": "0" * 64}, validate_content=False)
    assert "SOURCE_CONTENT_CHANGED" in _codes(vs_chg)

    bad_sql_rec = {**_base_record_for(repo, "sql/bad.sql", hsha, hblobs), "contract_type": "sql_schema"}
    vs_sql, _ = cr._check_record_source(repo, hsha, hblobs, bad_sql_rec, validate_content=True)
    content_errs = [v for v in vs_sql if v["code"] == "SQL_INVALID"]
    assert content_errs and all(v["contract_id"] == bad_sql_rec["contract_id"] for v in content_errs)  # 3958-3960

    bad_type_rec = {**base_rec, "contract_type": "not-a-real-type"}
    vs_bt, _ = cr._check_record_source(repo, hsha, hblobs, bad_type_rec, validate_content=True)
    assert any("unknown contract_type" in v["message"] for v in vs_bt)  # 3963-3973

    # _record_status branches.
    assert cr._record_status([], None) == "PASS"  # 3979
    assert cr._record_status(vs_chg, base_rec["contract_id"]) == "FAIL"


def test_verify_clients_all_generated_from_variants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    head_sha = _make_repo(repo, {
        "contracts/openapi.json": json.dumps(_sample_openapi()) + "\n",
        "clients/gen_client.py": "# generated client\n",
    })
    _t, hsha, hblobs = cr.git_head_info(repo)
    reg = cr.discover_repository(repo, project_id="p", repository_id="r", observed_at=NOW)
    records = reg["records"]
    oa_rec = next(r for r in records if r["source_path"] == "contracts/openapi.json")

    # _normalize_client_manifests (3986-4005).
    assert cr._normalize_client_manifests(None) == []  # 3988
    with pytest.raises(cr.UsageError, match="client_manifests must be a list or object"):
        cr._normalize_client_manifests("bad")  # 3998
    assert cr._normalize_client_manifests({"clients": [{"path": "a"}]}) == [{"path": "a"}]
    norm_mixed = cr._normalize_client_manifests([{"path": "b"}, "not-dict"])
    assert norm_mixed[1] == {"__invalid__": True, "__index__": 1}  # 4002

    assert cr._verify_clients(repo, hsha, hblobs, records, None) == ([], {"provided": 0, "checks": []})  # 4017

    valid_pin = {"contract_id": oa_rec["contract_id"], "commit_sha": oa_rec["commit_sha"], "content_sha256": oa_rec["content_sha256"]}
    manifests = [
        "invalid-entry",  # normalized to __invalid__ -> CLIENT_MANIFEST_INVALID (4035-4040)
        # client_path outside root via ../.. -> artifact_ok False (4050-4051) and source_violations present? give valid generated_from so only artifact violation.
        {"path": "../outside.py", "generated_from": valid_pin},
        # client_path resolves outside root via symlink -> 4046-4047
        {"path": "link_client.py", "generated_from": valid_pin},
        # client_path points to directory -> not is_file -> 4048-4049 and no source_violations -> status MISSING (4255-4256)
        {"path": "clients", "generated_from": valid_pin},
        # missing generated_from -> CLIENT_GENERATED_FROM_MISSING UNKNOWN (4068-4079)
        {"path": "clients/gen_client.py"},
        # invalid path@sha string -> CLIENT_GENERATED_FROM_INVALID INVALID (4081-4093)
        {"path": "clients/gen_client.py", "generated_from": "not-a-path-ref"},
        # contract path not in registry -> CLIENT_CONTRACT_UNKNOWN UNKNOWN (4096-4108)
        {"path": "clients/gen_client.py", "generated_from": f"contracts/missing.json@{oa_rec['content_sha256']}"},
        # valid path@sha string with content_sha256 (64 hex) -> OK (4129-4130)
        {"path": "clients/gen_client.py", "generated_from": f"{oa_rec['source_path']}@{oa_rec['content_sha256']}"},
        # valid path@sha string with blob_sha (40 hex) -> OK
        {"path": "clients/gen_client.py", "generated_from": f"{oa_rec['source_path']}@{oa_rec['blob_sha']}"},
        # generated_from string with nonexistent sha256 (all zeros) -> _verify_path_sha MISSING -> STALE (4116-4128)
        {"path": "clients/gen_client.py", "generated_from": f"{oa_rec['source_path']}@{'0' * 64}"},
        # dict generated_from: unknown ref -> CLIENT_CONTRACT_UNKNOWN (4143-4157)
        {"path": "clients/gen_client.py", "generated_from": {"contract_id": "canon-nonexistent"}},
        # dict generated_from via source_path fallback (4141-4142) unpinned -> CLIENT_GENERATED_FROM_UNPINNED (4226-4238)
        {"path": "clients/gen_client.py", "generated_from": {"source_path": oa_rec["source_path"]}},
        # dict via contract_path fallback + commit_sha invalid format (4165-4177)
        {"path": "clients/gen_client.py", "generated_from": {"contract_path": oa_rec["source_path"], "commit_sha": "short"}},
        # dict commit_sha stale mismatch -> CLIENT_GENERATED_FROM_STALE (4178-4190)
        {"path": "clients/gen_client.py", "generated_from": {"path": oa_rec["source_path"], "source_sha": "0" * 40}},
        # dict content_sha256 invalid format (4194-4206)
        {"path": "clients/gen_client.py", "generated_from": {"contract_id": oa_rec["contract_id"], "sha256": "bad"}},
        # dict content_sha256 mismatching -> STALE (4213-4225)
        {"path": "clients/gen_client.py", "generated_from": {"contract_id": oa_rec["contract_id"], "content_sha256": "0" * 64}},
        # valid full pin OK (4239-4240)
        {"path": "clients/gen_client.py", "generated_from": valid_pin},
        # generated_from unsupported type int -> INVALID (4241-4252)
        {"path": "clients/gen_client.py", "generated_from": 12345},
        # generated_from path@sha where _verify_path_sha returns INVALID -> INVALID code/status (4128 else branch, 4116)
        {"path": "clients/gen_client.py", "generated_from": f"{oa_rec['source_path']}@{'1' * 40}"},
    ]
    (repo / "link_client.py").symlink_to(tmp_path / "outside_link_target.py")
    _write(tmp_path / "outside_link_target.py", "x")

    v, report = cr._verify_clients(repo, hsha, hblobs, records, {"clients": manifests})
    codes = _codes(v)
    assert {
        "CLIENT_MANIFEST_INVALID", "CLIENT_ARTIFACT_MISSING", "CLIENT_GENERATED_FROM_MISSING",
        "CLIENT_GENERATED_FROM_INVALID", "CLIENT_CONTRACT_UNKNOWN", "CLIENT_GENERATED_FROM_STALE",
        "CLIENT_GENERATED_FROM_UNPINNED",
    } <= codes, codes
    statuses = [c["status"] for c in report["checks"]]
    assert "INVALID" in statuses and "MISSING" in statuses and "STALE" in statuses and "UNKNOWN" in statuses and "OK" in statuses
    # Check MISSING entry has artifact_ok False and no source_violations (index 3).
    assert report["checks"][3]["status"] == "MISSING"

    # Force check == 'OK' but sha not in record's sha set -> check forced STALE (4112-4114), and check == 'INVALID' via _verify_path_sha mock.
    other_blob_sha = "c" * 40
    with monkeypatch.context() as m:
        m.setattr(cr, "_verify_path_sha", lambda *a, **k: "OK")
        _, rep_forced = cr._verify_clients(
            repo, hsha, hblobs, records,
            [{"path": "clients/gen_client.py", "generated_from": f"{oa_rec['source_path']}@{other_blob_sha}"}],
        )
        assert rep_forced["checks"][0]["status"] == "STALE"
        m.setattr(cr, "_verify_path_sha", lambda *a, **k: "INVALID")
        v_inv, rep_inv = cr._verify_clients(
            repo, hsha, hblobs, records,
            [{"path": "clients/gen_client.py", "generated_from": f"{oa_rec['source_path']}@{other_blob_sha}"}],
        )
        assert rep_inv["checks"][0]["status"] == "INVALID"
        assert _codes(v_inv) == {"CLIENT_GENERATED_FROM_INVALID"}

    # read_bytes OSError during content_sha256 check -> actual_sha None (4211-4212) -> STALE.
    with monkeypatch.context() as m:
        orig_rb = Path.read_bytes
        m.setattr(Path, "read_bytes", lambda self, *args, **kwargs: (_ for _ in ()).throw(OSError("gone")) if self.name == "openapi.json" else orig_rb(self))
        v_os, rep_os = cr._verify_clients(
            repo, hsha, hblobs, records,
            [{"path": "clients/gen_client.py", "generated_from": {"contract_id": oa_rec["contract_id"], "content_sha256": oa_rec["content_sha256"]}}],
        )
        assert rep_os["checks"][0]["status"] == "STALE"


def test_validate_registry_document_all_field_errors(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _make_repo(repo, {"contracts/a.json": '{"type": "object"}\n'})
    good_reg = cr.discover_repository(repo, project_id="p", repository_id="r", observed_at=NOW)

    assert _codes(cr._validate_registry_document("not-dict")) == {"REGISTRY_SCHEMA_INVALID"}
    v_recs_bad = cr._validate_registry_document({**good_reg, "records": "not-list"})
    assert "records must be a list" in _messages(v_recs_bad)

    r0 = copy.deepcopy(good_reg["records"][0])
    rec_bad1 = {**r0, "project_id": 123, "owner": 42}  # expected_id None because project_id not str; owner not str
    # Duplicate records to trigger duplicate source and duplicate contract_id and mismatched contract_id:
    r_dup_path = {**r0, "contract_id": "canon-custom-1", "project_id": "p2"}
    r_dup_cid = {**r0, "contract_id": "canon-custom-1", "source_path": "contracts/b.json"}
    r_missing_fields = {"source_path": "contracts/c.json", "contract_id": 123}  # missing fields + non-str contract_id (4369 else None)

    records = [
        "not-a-dict",  # 4356-4358
        r_missing_fields,
        rec_bad1,
        r_dup_path,
        r_dup_cid,
        {**r0, "contract_id": "wrong-id-format", "source_path": "contracts/d.json"},  # contract_id mismatch vs expected stable id (4405-4416)
        {**r0, "source_path": "contracts/e.json", "contract_type": "bad_ct"},
        {**r0, "source_path": "contracts/f.json", "consumers_status": "BAD"},
        {**r0, "source_path": "contracts/g.json", "enforcement_status": "BAD"},
        {**r0, "source_path": "contracts/h.json", "blob_sha": "short", "content_sha256": "short"},
        {**r0, "source_path": "contracts/i.json", "discovered_at": "not-a-date"},
        {**r0, "source_path": "contracts/j.json", "exception_policy": {"status": "BAD"}},
    ]
    bad_reg = {**good_reg, "schema": "wrong", "version": 99, "commit_sha": "bad", "records": records}
    v = cr._validate_registry_document(bad_reg)
    codes = _codes(v)
    assert {
        "REGISTRY_SCHEMA_INVALID", "REGISTRY_DUPLICATE_SOURCE", "REGISTRY_DUPLICATE_CONTRACT_ID",
        "REGISTRY_CONTRACT_ID_MISMATCH",
    } <= codes, codes
    msg = _messages(v)
    for frag in (
        "record must be an object", "record missing required fields", "duplicate source_path",
        "duplicate contract_id", "does not match stable path identity", "unknown contract_type",
        "owner/owner_status must be", "consumers must be a list", "invalid enforcement_status",
        "blob_sha has invalid hash format", "content_sha256 has invalid hash format",
        "discovered_at must be an RFC3339", "exception_policy must be an object",
    ):
        assert frag in msg, frag

    # Top-level registry schema/version/commit_sha error messages (4283-4317).
    top_msg = _messages(cr._validate_registry_document({"schema": "x", "version": 2, "commit_sha": "y", "records": []}))
    assert "registry schema must be" in top_msg and "registry version must be" in top_msg and "registry commit_sha must be" in top_msg


# ---------------------------------------------------------------------------
# Remaining small helper branches
# ---------------------------------------------------------------------------


def test_remaining_small_helper_branches(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    assert cr._status_for_violations([], empty=True) == "NOT_RUN"  # 1925
    assert cr._doc_path("s.json", "no-slash") == "s.json#/no-slash"  # 1947
    assert cr._doc_path("s.json", "") == "s.json#"

    assert cr._type_matches(3.5, "number") is True  # 1981
    assert cr._type_matches(3, "number") is True
    assert cr._type_matches(True, "number") is False
    assert cr._type_matches("x", "unknown_custom_type") is False  # 1986

    assert cr._normalize_client_manifests({"path": "one.json"}) == [{"path": "one.json"}]  # 3996

    with pytest.raises(cr.UsageError, match="cannot read JSON file"):
        cr.load_json_file(tmp_path / "missing.json")  # 6122-6123
    dup_f = _write(tmp_path / "dup.json", '{"a": 1, "a": 2}')
    with pytest.raises(cr.UsageError, match="contains duplicate key 'a'"):
        cr.load_json_file(dup_f)  # 6126-6127
    bad_f = _write(tmp_path / "bad.json", "{bad\n")
    with pytest.raises(cr.UsageError, match="is not valid JSON"):
        cr.load_json_file(bad_f)  # 6128-6129
    ok_f = _write(tmp_path / "ok.json", '{"ok": true}')
    assert cr.load_json_file(ok_f, label="test file") == {"ok": True}

    assert cr.load_exceptions_file(ok_f) == {"ok": True}  # 6135
    with pytest.raises(cr.UsageError, match="registry JSON must be an object"):
        cr.load_registry_file(_write(tmp_path / "arr_reg.json", "[1, 2]"))  # 6145
    assert cr.load_registry_file(ok_f) == {"ok": True}

    # _load_document_bytes_for_diff formats and unsupported kind.
    d_nonutf, v_nonutf = cr._load_document_bytes_for_diff(b"\xff", "a.json", "openapi")
    assert d_nonutf is None and _codes(v_nonutf) == {"SOURCE_NOT_UTF8"}  # 6152-6153
    d1, v1 = cr._load_document_bytes_for_diff(b"type: object\n", "s.yaml", "event_schema")
    if cr.yaml_available():
        assert v1 == [] and d1 == {"type": "object"}
    else:
        assert _codes(v1) == {"DEPENDENCY_MISSING"}
    d2, v2 = cr._load_document_bytes_for_diff(b'{"type": "object"}', "s.json", "json_schema")
    assert d2 == {"type": "object"} and v2 == []
    d3, v3 = cr._load_document_bytes_for_diff(b'{"asyncapi": "2.6.0"}', "a.json", "asyncapi")
    assert d3 == {"asyncapi": "2.6.0"} and v3 == []
    d4, v4 = cr._load_document_bytes_for_diff(b'{"asyncapi": "2.6.0"}', "a.yaml", "asyncapi")
    assert d4 == {"asyncapi": "2.6.0"} and v4 == []  # starts with { -> JSON loader (6169-6170)
    if cr.yaml_available():
        d5, v5 = cr._load_document_bytes_for_diff(b"asyncapi: 2.6.0\n", "a.yaml", "asyncapi")
        assert v5 == [] and d5 == {"asyncapi": "2.6.0"}  # 6171
        d6, v6 = cr._load_document_bytes_for_diff(b"openapi: 3.0.3\n", "o.yaml", "openapi")
        assert v6 == [] and d6 == {"openapi": "3.0.3"}  # 6175
    d7, v7 = cr._load_document_bytes_for_diff(b'{"openapi": "3.0.3"}', "o.json", "openapi")
    assert d7 == {"openapi": "3.0.3"} and v7 == []
    d8, v8 = cr._load_document_bytes_for_diff(b"{}", "x.json", "unsupported_kind")
    assert d8 is None and _codes(v8) == {"CONTRACT_KIND_UNSUPPORTED"}  # 6176-6185

    with pytest.raises(cr.UsageError, match="cannot read openapi document"):
        cr._load_document_file_for_diff(tmp_path / "none.json", "openapi")
    with pytest.raises(cr.UsageError, match="invalid JSON"):
        cr._load_document_file_for_diff(_write(tmp_path / "badjson.json", "{bad"), "openapi")  # 6195

    assert cr._path_excluded_from_repo_diff(".venv/contracts/a.json") is True  # 6261
    assert cr._path_excluded_from_repo_diff("tests/fixtures/a.json") is True  # 6263
    assert cr._path_excluded_from_repo_diff("contracts/.env.json") is True  # secret path

    # _load_overlay_for_receipt branches (1677, 1680, 1685).
    root = tmp_path / "repo"
    head_sha = _make_repo(root, {"contracts/a.json": '{"type": "object"}\n'})
    assert cr._load_overlay_for_receipt(root, None, head_sha) == (None, None, [])  # 1677 disabled
    assert cr._load_overlay_for_receipt(root, False, head_sha) == (None, None, [])
    _, _, rv_v = cr._load_overlay_for_receipt(root, "missing-overlay.json", head_sha)
    assert rv_v and _codes(rv_v) == {"OWNERSHIP_OVERLAY_MISSING"}  # 1680 read violations
    _, _, sv_v = cr._load_overlay_for_receipt(root, {"schema": "bad", "entries": []}, head_sha)
    assert sv_v and _codes(sv_v) == {"OWNERSHIP_OVERLAY_SCHEMA_INVALID"}  # 1685 schema violations
    ov_doc, ov_meta, ov_v = cr._load_overlay_for_receipt(root, _valid_overlay(), head_sha)
    assert ov_doc is not None and ov_meta["valid"] is True and ov_v == []  # 1685

    with pytest.raises(cr.UsageError, match="invalid ownership overlay"):
        cr.load_ownership_overlay("missing-file.json", root=root)  # 1660 read_violations branch

    # _collect_client_manifests list/dict/single-dict files (7223-7235).
    f_list = _write_json(tmp_path / "c_list.json", [{"path": "c1"}, {"path": "c2"}])
    f_clients = _write_json(tmp_path / "c_obj.json", {"clients": [{"path": "c3"}]})
    f_single = _write_json(tmp_path / "c_one.json", {"path": "c4"})
    collected = cr._collect_client_manifests([f_list, f_clients, f_single])
    assert collected == [{"path": "c1"}, {"path": "c2"}, {"path": "c3"}, {"path": "c4"}]
    assert cr._collect_client_manifests([]) is None

    # _registry_file_sha (7240, 7244-7245).
    assert cr._registry_file_sha(None) is None
    assert cr._registry_file_sha(str(tmp_path / "no-such.json")) is None
    assert cr._registry_file_sha(str(ok_f)) == hashlib.sha256(ok_f.read_bytes()).hexdigest()

    # _git_show_blob missing file returns None (6215).
    assert cr._git_show_blob(root, head_sha, "contracts/nonexistent.json") is None

    # Mutually exclusive CLI overlay flags -> parser.error SystemExit (7152).
    with pytest.raises(SystemExit) as exc_info:
        cr.main(["discover", "--repo", str(root), "--ownership-overlay", "a.json", "--no-ownership-overlay"])
    assert exc_info.value.code == 2
    assert "mutually exclusive" in capsys.readouterr().err

    # Remaining OpenAPI lines 2916, 3014-3015, 3027, 3064.
    v_info_missing = cr.validate_openapi_document({"openapi": "3.0.3", "paths": {}}, "i.json")
    assert "OPENAPI_INFO_MISSING" in _codes(v_info_missing)  # 2916

    doc_rb = _sample_openapi()
    doc_rb["components"] = {
        "requestBodies": {
            "GoodBody": {"required": True, "content": {"application/json": {"schema": {"type": "object"}}}},
        },
        "parameters": {
            "P_good": {"name": "limit", "in": "query", "schema": {"type": "integer"}},
            "P_bad": {"name": "q", "in": "bad_loc"},
        },
    }
    doc_rb["paths"]["/rb"] = {
        "post": {
            "requestBody": {"$ref": "#/components/requestBodies/GoodBody"},
            "responses": {"200": {"description": "ok"}},
        }
    }
    doc_rb["paths"]["/rb-media"] = {
        "post": {
            "requestBody": {"content": {"application/json": "media-not-dict"}},
            "responses": {"200": {"description": "ok"}},
        }
    }
    v_rb = cr.validate_openapi_document(doc_rb, "rb.json")
    assert "OPENAPI_MEDIA_TYPE_INVALID" in _codes(v_rb)  # 3027
    # Resolved GoodBody produces no unresolved-ref error; only P_bad and media-not-dict produce errors.
    rb_errors = [v for v in v_rb if v["severity"] == "ERROR"]
    assert len(rb_errors) == 2
    assert _codes(rb_errors) == {"OPENAPI_PARAMETER_LOCATION_INVALID", "OPENAPI_MEDIA_TYPE_INVALID"}


# ---------------------------------------------------------------------------
# Compatibility policy and schema diff rules
# ---------------------------------------------------------------------------


def test_policy_normalization_and_resolve_schema_helpers() -> None:
    with pytest.raises(cr.UsageError, match="policy must be a JSON object"):
        cr._normalize_policy("bad", cr.DEFAULT_OPENAPI_POLICY)  # 4881
    with pytest.raises(cr.UsageError, match="unknown compatibility policy flag"):
        cr._normalize_policy({"no_such_flag": True}, cr.DEFAULT_OPENAPI_POLICY)  # 4884
    with pytest.raises(cr.UsageError, match="must be boolean"):
        cr._normalize_policy({"allow_additive": 1}, cr.DEFAULT_OPENAPI_POLICY)  # 4886
    assert cr._normalize_policy(None, cr.DEFAULT_EVENT_POLICY) == cr.DEFAULT_EVENT_POLICY
    assert cr._policy_allows({"allow_additive": False, "allow_new_paths": True}, "allow_new_paths") is False

    doc = {"$defs": {"A": {"$ref": "#/$defs/B"}, "B": {"$ref": "#/$defs/A"}}}
    circular = cr._resolve_schema(doc, {"$ref": "#/$defs/A"})
    assert circular == {"$ref": "#/$defs/A"}  # 4961 cycle detected
    unresolved = cr._resolve_schema(doc, {"$ref": "#/defs/missing"})
    assert unresolved == {"$ref": "#/defs/missing"}  # 4965 unresolved ref returned as current
    assert cr._resolve_schema(doc, {"$ref": "#/$defs/B"}) == {"$ref": "#/$defs/B"}
    assert cr._resolve_schema(doc, True) is True

    # _schema_types branches (4970-4984).
    assert cr._schema_types(None) is None and cr._schema_types(True) is None  # 4972
    assert cr._schema_types({"type": ["string", 1, "null"]}) == {"string", "null"}
    assert cr._schema_types({"type": 123}) is None  # 4979
    assert cr._schema_types({"properties": {}}) == {"object"}  # 4980-4981
    assert cr._schema_types({"required": []}) == {"object"}
    assert cr._schema_types({"additionalProperties": False}) == {"object"}
    assert cr._schema_types({"items": {"type": "string"}}) == {"array"}  # 4982-4983
    assert cr._schema_types({}) is None  # 4984


def _compare(b_schema, t_schema, *, context="request", kind="openapi", policy=None, baseline_doc=None, target_doc=None):
    changes: list[dict] = []
    cr._compare_schemas(
        baseline_doc or {}, target_doc or {}, b_schema, t_schema, "#/root",
        context=context, kind=kind, changes=changes,
        policy=policy if policy is not None else dict(cr.DEFAULT_OPENAPI_POLICY if kind == "openapi" else cr.DEFAULT_EVENT_POLICY),
    )
    return changes


def _change_codes(changes) -> set[str]:
    return {c["code"] for c in changes}


def _classifications(changes) -> set[str]:
    return {c["classification"] for c in changes}


def test_compare_schemas_exhaustive_rules() -> None:
    # Both non-dict -> no changes (5007-5008).
    assert _compare(True, False) == []  # 5008
    # Unresolved baseline/target $ref -> BREAKING (5012-5021, 5023-5032).
    b_unres = _compare({"$ref": "#/missing_a"}, {"type": "string"})
    assert _change_codes(b_unres) == {"API_SCHEMA_REF_UNRESOLVED"} and _classifications(b_unres) == {"BREAKING"}  # 5012, 5021
    t_unres = _compare({"type": "string"}, {"$ref": "#/missing_b"})
    assert _change_codes(t_unres) == {"API_SCHEMA_REF_UNRESOLVED"}  # 5023, 5032
    # Shape mismatch one dict vs non-dict -> TYPE_CHANGED (5034-5044).
    shape = _compare({"type": "string"}, True)
    assert _change_codes(shape) == {"API_SCHEMA_TYPE_CHANGED"}  # 5034-5035, 5044

    # Type narrowing/widening/changed/removed/added.
    narrowed = _compare({"type": ["string", "null"]}, {"type": "string"})
    assert _change_codes(narrowed) == {"API_SCHEMA_TYPE_NARROWED"} and narrowed[0]["classification"] == "BREAKING"
    wid_ok = _compare({"type": "string"}, {"type": ["string", "null"]})
    assert wid_ok[0]["classification"] == "COMPATIBLE" and wid_ok[0]["code"] == "API_SCHEMA_TYPE_WIDENED"
    wid_bad = _compare({"type": "string"}, {"type": ["string", "null"]}, policy={"allow_type_widening": False})
    assert wid_bad[0]["classification"] == "BREAKING" and wid_bad[0]["rule"] == "compatibility-policy"  # 5071
    changed = _compare({"type": "string"}, {"type": "integer"})
    assert changed[0]["code"] == "API_SCHEMA_TYPE_CHANGED" and changed[0]["classification"] == "BREAKING"
    removed_c = _compare({"type": "string"}, {})
    assert removed_c[0]["code"] == "API_SCHEMA_TYPE_WIDENED" and removed_c[0]["classification"] == "COMPATIBLE"  # 5091
    added_c = _compare({}, {"type": "string"}, kind="event")
    assert added_c[0]["code"] == "EVENT_SCHEMA_TYPE_NARROWED" and added_c[0]["classification"] == "BREAKING"  # 5101

    # Enum rules.
    enum_v = _compare({"enum": ["a", "b"]}, {"enum": ["b", "c"]})
    ecodes = _change_codes(enum_v)
    assert "API_ENUM_VALUE_REMOVED" in ecodes and "API_ENUM_VALUE_ADDED" in ecodes
    assert next(c for c in enum_v if c["code"] == "API_ENUM_VALUE_ADDED")["classification"] == "ADDITIVE"
    enum_strict = _compare({"enum": ["a"]}, {"enum": ["b"]}, policy={"allow_enum_expansion": False})
    add_ch = next(c for c in enum_strict if c["code"] == "API_ENUM_VALUE_ADDED")
    assert add_ch["classification"] == "BREAKING" and add_ch["rule"] == "compatibility-policy"
    enum_removed = _compare({"enum": ["a"]}, {})
    assert enum_removed[0]["code"] == "API_SCHEMA_TYPE_WIDENED" and enum_removed[0]["classification"] == "COMPATIBLE"  # 5133-5134
    enum_added = _compare({}, {"enum": ["a"]})
    assert enum_added[0]["code"] == "API_SCHEMA_TYPE_NARROWED" and enum_added[0]["classification"] == "BREAKING"  # 5143-5144

    # Field removed across request/response/event contexts.
    b_obj = {"type": "object", "properties": {"old_f": {"type": "string"}}, "required": []}
    t_obj = {"type": "object", "properties": {}, "required": []}
    assert _change_codes(_compare(b_obj, t_obj, context="response")) == {"API_RESPONSE_FIELD_REMOVED"}
    req_rem_break = _compare(b_obj, t_obj, context="request")  # default allow_request_field_removal False
    assert req_rem_break[0]["code"] == "API_REQUEST_FIELD_REMOVED" and req_rem_break[0]["classification"] == "BREAKING"  # 5174-5176
    req_rem_ok = _compare(b_obj, t_obj, context="request", policy={"allow_request_field_removal": True})
    assert req_rem_ok[0]["classification"] == "COMPATIBLE"  # 5186
    ev_rem_break = _compare(b_obj, t_obj, context="event", kind="event")  # allow_remove_optional_fields False default
    assert ev_rem_break[0]["code"] == "EVENT_PROPERTY_REMOVED" and ev_rem_break[0]["classification"] == "BREAKING"
    ev_rem_ok = _compare(b_obj, t_obj, context="event", kind="event", policy={"allow_remove_optional_fields": True})
    assert ev_rem_ok[0]["classification"] == "COMPATIBLE"

    # Required field added (new property) across contexts (use matching object inference without type field).
    empty_props = {"properties": {}, "required": []}
    t_req_new = {"properties": {"nf": {"type": "string"}}, "required": ["nf"]}
    assert _change_codes(_compare(empty_props, t_req_new, context="request")) == {"API_REQUEST_REQUIRED_FIELD_ADDED"}
    assert _change_codes(_compare(empty_props, t_req_new, context="response")) == {"API_RESPONSE_REQUIRED_FIELD_ADDED"}
    assert _change_codes(_compare(empty_props, t_req_new, context="event", kind="event")) == {"EVENT_REQUIRED_PROPERTY_ADDED"}

    # Optional field added across contexts with flag True and False.
    t_opt = {"properties": {"opt": {"type": "string"}}, "required": []}
    assert _change_codes(_compare(empty_props, t_opt, context="request")) == {"API_OPTIONAL_REQUEST_FIELD_ADDED"}
    assert _classifications(_compare(empty_props, t_opt, context="request", policy={"allow_optional_request_fields": False})) == {"BREAKING"}
    assert _change_codes(_compare(empty_props, t_opt, context="response")) == {"API_RESPONSE_FIELD_ADDED"}
    assert _classifications(_compare(empty_props, t_opt, context="response", policy={"allow_response_field_addition": False})) == {"BREAKING"}
    assert _change_codes(_compare(empty_props, t_opt, context="event", kind="event")) == {"EVENT_OPTIONAL_PROPERTY_ADDED"}
    assert _classifications(_compare(empty_props, t_opt, context="event", kind="event", policy={"allow_optional_event_fields": False})) == {"BREAKING"}

    # Common property requiredness transitions.
    b_prop = {"type": "object", "properties": {"f": {"type": "string"}}}
    b_req = {**b_prop, "required": ["f"]}
    t_opt_f = {**b_prop, "required": []}
    assert _change_codes(_compare(b_prop, b_req, context="request")) == {"API_REQUEST_REQUIRED_FIELD_ADDED"}
    now_req_resp = _compare(b_prop, b_req, context="response")
    assert now_req_resp[0]["code"] == "API_RESPONSE_FIELD_NOW_REQUIRED" and now_req_resp[0]["classification"] == "COMPATIBLE"
    assert _change_codes(_compare(b_prop, b_req, context="event", kind="event")) == {"EVENT_REQUIRED_PROPERTY_ADDED"}
    assert _classifications(_compare(b_prop, b_req, context="event", kind="event")) == {"BREAKING"}
    assert _change_codes(_compare(b_req, t_opt_f, context="response")) == {"API_RESPONSE_FIELD_NO_LONGER_REQUIRED"}
    assert _change_codes(_compare(b_req, t_opt_f, context="event", kind="event")) == {"EVENT_REQUIRED_PROPERTY_REMOVED"}
    assert _change_codes(_compare(b_req, t_opt_f, context="request")) == {"API_REQUEST_FIELD_NO_LONGER_REQUIRED"}

    # Required without schema property (5330-5345).
    b_rp = {"required": [], "properties": {}}
    t_rp = {"required": ["ghost"], "properties": {}}
    for ctx, expected_code in (("request", "API_REQUEST_REQUIRED_FIELD_ADDED"), ("response", "API_RESPONSE_REQUIRED_FIELD_ADDED"), ("event", "EVENT_REQUIRED_PROPERTY_ADDED")):
        res = _compare(b_rp, t_rp, context=ctx)
        assert _change_codes(res) == {expected_code} and "without schema property" in res[0]["message"]

    # items and additionalProperties.
    items_added = _compare({"type": "array"}, {"type": "array", "items": {"type": "string"}})
    assert _change_codes(items_added) == {"API_SCHEMA_TYPE_NARROWED"}
    items_both = _compare({"type": "array", "items": {"type": "integer"}}, {"type": "array", "items": {"type": "string"}})
    assert _change_codes(items_both) == {"API_SCHEMA_TYPE_CHANGED"}  # items recursed
    addl_closed = _compare({"additionalProperties": True}, {"additionalProperties": False})
    assert _change_codes(addl_closed) == {"API_ADDITIONAL_PROPERTIES_DISALLOWED"}
    addl_opened = _compare({"additionalProperties": False}, {"additionalProperties": True})
    assert _change_codes(addl_opened) == {"API_ADDITIONAL_PROPERTIES_ALLOWED"}

    # $defs / definitions removed/added/changed (5396-5434).
    b_defs = {"$defs": {"Gone": {"type": "string"}, "New": {"type": "string"}}, "definitions": {"D1": {"type": "integer"}}}
    t_defs = {"$defs": {"New2": {"type": "string"}}, "definitions": {"D1": {"type": "string"}}}
    # Note New exists only in baseline -> removed.
    defs_changes = _compare(b_defs, t_defs)
    dcodes = _change_codes(defs_changes)
    assert "API_SCHEMA_DEFINITION_REMOVED" in dcodes
    assert "API_SCHEMA_DEFINITION_ADDED" in dcodes
    assert "API_SCHEMA_TYPE_CHANGED" in dcodes  # D1 changed inside definitions
    # Def added with allow_additive False -> BREAKING.
    strict_def = _compare({}, {"$defs": {"NewDef": {"type": "string"}}}, policy={"allow_additive": False})
    assert strict_def[0]["code"] == "API_SCHEMA_DEFINITION_ADDED" and strict_def[0]["classification"] == "BREAKING"


def test_diff_media_openapi_documents_and_asyncapi_channels() -> None:
    policy = dict(cr.DEFAULT_OPENAPI_POLICY)

    # _diff_params non-dict resolved parameter (5494-5495).
    assert cr._diff_params({}, {"parameters": [True, {"$ref": "#/missing"}]}, {}) == {}  # 5495
    params_map = cr._diff_params({}, {"parameters": [{"name": "a", "in": "query"}]}, {"parameters": [{"name": "a", "in": "header"}]})
    assert set(params_map) == {("query", "a"), ("header", "a")}

    # _diff_media_content branches (5503-5590).
    ch: list[dict] = []
    cr._diff_media_content({}, {}, {"content": {"application/json": {}}}, {"content": {}}, "#/req", context="request", changes=ch, policy=policy)
    assert _change_codes(ch) == {"API_REQUEST_CONTENT_REMOVED"}  # 5517, 5526
    ch.clear()
    cr._diff_media_content({}, {}, {"content": {"application/json": {}}}, {}, "#/resp", context="response", changes=ch, policy=policy)
    assert _change_codes(ch) == {"API_RESPONSE_SCHEMA_REMOVED"}
    ch.clear()
    b_item = {"content": {"application/json": {"schema": {"type": "string"}}, "text/plain": {"schema": {"type": "string"}}}}
    t_item = {"content": {"application/json": {}, "application/xml": {}}}
    cr._diff_media_content({}, {}, b_item, t_item, "#/req", context="request", changes=ch, policy=policy)
    mcodes = _change_codes(ch)
    assert {"API_REQUEST_CONTENT_REMOVED", "API_REQUEST_SCHEMA_REMOVED", "API_REQUEST_CONTENT_ADDED"} <= mcodes  # 5530, 5545, 5578-5581
    ch.clear()
    cr._diff_media_content({}, {}, b_item, t_item, "#/resp", context="response", changes=ch, policy=policy)
    assert {"API_RESPONSE_CONTENT_REMOVED", "API_RESPONSE_SCHEMA_REMOVED", "API_RESPONSE_CONTENT_ADDED"} <= _change_codes(ch)
    # schema not in b_media but in t_media -> API_SCHEMA_TYPE_NARROWED (5567-5568).
    ch.clear()
    cr._diff_media_content(
        {}, {}, {"content": {"application/json": {}}}, {"content": {"application/json": {"schema": {"type": "string"}}}},
        "#/r", context="response", changes=ch, policy=policy,
    )
    assert _change_codes(ch) == {"API_SCHEMA_TYPE_NARROWED"}  # 5567-5568

    # _diff_openapi_documents direct call to hit defensive non-dict items (5628, 5662).
    direct = cr._diff_openapi_documents(
        {"paths": {"/non-dict-item": "string", "/non-dict-op": {"get": "not-dict"}}},
        {"paths": {"/non-dict-item": {"get": {}}, "/non-dict-op": {"get": {"responses": {}}}}},
        policy,
    )
    assert direct == []  # 5628 and 5662 both hit without producing changes

    # Full realistic OpenAPI diff via diff_openapi (valid baseline/target documents).
    b_oa = _sample_openapi("1.0.0")
    b_oa["paths"]["/old"] = {"get": {"responses": {"200": {"description": "ok"}}}}
    b_oa["paths"]["/items"]["get"]["parameters"] = [
        {"name": "goneReq", "in": "query", "required": True, "schema": {"type": "string"}},
        {"name": "optParam", "in": "query", "required": False, "schema": {"type": "string"}},
        {"name": "becomeReq", "in": "query", "required": False, "schema": {"type": "string"}},
        {"name": "becomeOpt", "in": "query", "required": True, "schema": {"type": "string"}},
    ]
    b_oa["paths"]["/items"]["post"] = {
        "operationId": "createItem",
        "requestBody": {"required": False, "content": {"application/json": {"schema": {"type": "object", "properties": {"x": {"type": "string"}}, "required": []}}}},
        "responses": {"200": {"description": "ok"}},
    }
    b_oa["paths"]["/items"]["delete"] = {"operationId": "delItem", "responses": {"204": {"description": "no content"}}}

    t_oa = _sample_openapi("2.0.0")
    t_oa["paths"]["/new"] = {"get": {"responses": {"200": {"description": "ok"}}}}
    # Remove delete method and add put/post methods on /items; modify get params.
    t_oa["paths"]["/items"]["put"] = {"operationId": "putItem", "responses": {"200": {"description": "ok"}}}
    t_oa["paths"]["/items"]["post"] = copy.deepcopy(b_oa["paths"]["/items"]["post"])
    t_oa["paths"]["/items"]["get"]["parameters"] = [
        {"name": "becomeReq", "in": "query", "required": True, "schema": {"type": "string"}},
        {"name": "becomeOpt", "in": "query", "required": False, "schema": {"type": "string"}},
        {"name": "newReqParam", "in": "query", "required": True, "schema": {"type": "string"}},
        {"name": "newOptParam", "in": "query", "required": False, "schema": {"type": "string"}},
    ]
    # Post requestBody becomes required and content changes (media removed/added/schema added).
    t_oa["paths"]["/items"]["post"]["requestBody"] = {
        "required": True,
        "content": {
            "application/xml": {"schema": {"type": "string"}},
        },
    }
    t_oa["paths"]["/items"]["post"]["responses"] = {"201": {"description": "created"}, "200": {"description": "ok"}}
    t_oa["paths"]["/items"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]["properties"]["extra"] = {"type": "string"}
    t_oa["paths"]["/items"]["get"]["responses"]["200"]["content"]["text/plain"] = {"schema": {"type": "string"}}  # response media added

    diff_r = cr.diff_openapi(b_oa, t_oa, observed_at=NOW, project_id="p", repository_id="r")
    change_codes = {c["code"] for c in diff_r["diff"]["changes"]}
    assert {
        "API_PATH_REMOVED", "API_PATH_ADDED", "API_OPERATION_REMOVED", "API_OPERATION_ADDED",
        "API_REQUIRED_PARAMETER_REMOVED", "API_PARAMETER_REMOVED", "API_REQUIRED_PARAMETER_ADDED",
        "API_OPTIONAL_PARAMETER_ADDED", "API_PARAMETER_NOW_REQUIRED", "API_PARAMETER_NO_LONGER_REQUIRED",
        "API_REQUEST_BODY_NOW_REQUIRED", "API_REQUEST_CONTENT_REMOVED", "API_REQUEST_CONTENT_ADDED",
        "API_RESPONSE_ADDED", "API_RESPONSE_FIELD_ADDED", "API_RESPONSE_CONTENT_ADDED",
    } <= change_codes, change_codes
    assert diff_r["diff"]["breaking"] is True and diff_r["status"] == "FAIL"

    # Additional OpenAPI body/requestBody branches via direct _diff_openapi_documents:
    # b_rb present t_rb None (5768), b_rb None t_rb required (5778-5780), t_rb optional (5790).
    base_doc = {"paths": {"/a": {"get": {"requestBody": {"content": {}}, "responses": {}}}, "/b": {"get": {"responses": {}}}, "/c": {"get": {"responses": {}}}}}
    targ_doc = {"paths": {"/a": {"get": {"responses": {}}}, "/b": {"get": {"requestBody": {"required": True}, "responses": {}}}, "/c": {"get": {"requestBody": {}, "responses": {}}}}}
    ch_doc = cr._diff_openapi_documents(base_doc, targ_doc, policy)
    cdoc_codes = {c["code"] for c in ch_doc}
    assert {"API_REQUEST_BODY_REMOVED", "API_REQUEST_BODY_REQUIRED_ADDED", "API_OPTIONAL_REQUEST_BODY_ADDED"} <= cdoc_codes
    assert {"API_REQUEST_BODY_REMOVED"} <= _change_codes(cr._diff_openapi_documents(base_doc, targ_doc, policy))

    # Non-dict requestBody resolved in _resolve_schema (5803 false branch) via direct call:
    b_nb = {"paths": {"/nb": {"post": {"requestBody": True, "responses": {}}}}}
    t_nb = {"paths": {"/nb": {"post": {"requestBody": True, "responses": {}}}}}
    assert cr._diff_openapi_documents(b_nb, t_nb, policy) == []  # 5803 skips non-dict rb docs without error

    # Optional parameter removal disallowed by policy (5690-5699) -> API_PARAMETER_REMOVED BREAKING.
    opt_b = {"paths": {"/p": {"get": {"parameters": [{"name": "opt", "in": "query", "required": False}]}}}}
    opt_t = {"paths": {"/p": {"get": {"parameters": []}}}}
    opt_rem_strict = cr._diff_openapi_documents(opt_b, opt_t, {"allow_optional_parameter_removal": False})
    assert _change_codes(opt_rem_strict) == {"API_PARAMETER_REMOVED"} and opt_rem_strict[0]["classification"] == "BREAKING"  # 5691


def test_asyncapi_channel_diff_and_event_schema_diffs() -> None:
    policy = dict(cr.DEFAULT_EVENT_POLICY)
    # Direct _diff_asyncapi_channels branches.
    b_async = {
        "channels": {
            "gone": {"messages": {}},
            "common": {"messages": {"m_gone": {"payload": {}}, "m_same": {"$ref": "#/payloadA"}, "m_nonobj": {"$ref": "#/nonDict"}}},
            "non_dict_ch": "bad",
        },
        "payloadA": {"type": "object", "properties": {"x": {"type": "string"}}},
        "nonDict": True,
    }
    t_async = {
        "channels": {
            "added": {"messages": {}},
            "common": {"messages": {
                "m_added": {"payload": {}},
                "m_same": {"payload": {"type": "object", "properties": {"y": {"type": "string"}}}},
                "m_nonobj": {"payload": {"type": "object"}},
            }},
            "non_dict_ch": {"messages": {}},
        },
    }
    ch: list[dict] = []
    # Note m_same baseline resolves to payloadA with no 'payload' key so b_payload is None -> payload compare skipped.
    # Pass m_same messages with direct 'payload' dicts for payload comparison:
    b_async["channels"]["common"]["messages"]["m_same"] = {"payload": {"type": "object", "properties": {"x": {"type": "string"}}}}
    ch_direct = cr._diff_asyncapi_channels(b_async, t_async, policy)
    accodes = _change_codes(ch_direct)
    assert {"EVENT_CHANNEL_REMOVED", "EVENT_CHANNEL_ADDED", "EVENT_MESSAGE_REMOVED", "EVENT_MESSAGE_ADDED"} <= accodes
    assert cr._diff_asyncapi_channels({"channels": {"non_dict_ch": "x"}}, {"channels": {"non_dict_ch": "y"}}, policy) == []  # 5992

    # Replace above with clean non-dict resolved message check via _resolve_schema returning non-dict:
    nonobj_diff = cr._diff_asyncapi_channels(
        {"nonDict": True, "channels": {"c": {"messages": {"m": {"$ref": "#/nonDict"}}}}},
        {"nonDict": True, "channels": {"c": {"messages": {"m": {"payload": {"type": "object"}}}}}},
        policy,
    )
    assert nonobj_diff == []  # 6014-6015 b_msg resolved to bool True -> skipped

    # End-to-end diff_event_schemas for asyncapi (valid and invalid) and event_schema/json_schema.
    a_base = {"asyncapi": "2.6.0", "info": {"title": "A", "version": "1"}, "channels": {
        "user.created": {"messages": {"Created": {"payload": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}}}},
        "user.deleted": {"messages": {}},
    }}
    a_targ = {"asyncapi": "2.6.0", "info": {"title": "A", "version": "2"}, "channels": {
        "user.created": {"messages": {"Created": {"payload": {"type": "object", "properties": {"id": {"type": "string"}, "extra": {"type": "integer"}}, "required": ["id", "extra"]}}}},
        "user.updated": {"messages": {}},
    }}
    r_a = cr.diff_event_schemas(a_base, a_targ, kind="asyncapi", observed_at=NOW)
    assert r_a["diff"]["kind"] == "asyncapi" and r_a["diff"]["breaking"] is True
    assert "EVENT_CHANNEL_REMOVED" in {c["code"] for c in r_a["diff"]["changes"]}

    # Invalid asyncapi doc triggers validation early return (6054).
    r_a_bad = cr.diff_event_schemas({"asyncapi": "1.0"}, a_targ, kind="asyncapi", observed_at=NOW)
    assert r_a_bad["status"] == "FAIL" and r_a_bad["diff"]["changes"] == []

    # Invalid event_schema / json_schema doc triggers validation early return (6079) with kind fallback for non-standard kind.
    r_e_bad = cr.diff_event_schemas({"type": "not-json-type"}, {"type": "object"}, kind="custom_kind", observed_at=NOW)
    assert r_e_bad["diff"]["kind"] == "event_schema" and r_e_bad["status"] == "FAIL"  # 6080 fallback

    # Valid event_schema diff through _compare_schemas context='event'.
    e_base = {"type": "object", "properties": {"id": {"type": "string"}, "opt": {"type": "number"}}, "required": ["id"]}
    e_targ = {"type": "object", "properties": {"id": {"type": "string"}, "must_new": {"type": "boolean"}}, "required": ["id", "must_new"]}
    r_e = cr.diff_event_schemas(e_base, e_targ, kind="json_schema", observed_at=NOW)
    e_codes = {c["code"] for c in r_e["diff"]["changes"]}
    assert "EVENT_PROPERTY_REMOVED" in e_codes and "EVENT_REQUIRED_PROPERTY_ADDED" in e_codes
    assert r_e["diff"]["kind"] == "json_schema" and r_e["status"] == "FAIL"


# ---------------------------------------------------------------------------
# _diff_contract_content and repository compatibility diff helpers
# ---------------------------------------------------------------------------


def test_diff_contract_content_and_scope_and_policy_validation(tmp_path: Path) -> None:
    base_kwargs = dict(
        kind="openapi", policy={}, observed_at=NOW, project_id="p", repository_id="r",
        baseline_sha="a" * 40, candidate_sha="b" * 40,
    )
    # Load violations in baseline/target -> rewritten violations and no changes (6466-6470).
    ch_bad, v_bad, pol_bad = cr._diff_contract_content(
        baseline_path="contracts/bad.json", target_path="contracts/bad2.json",
        baseline_raw=b"{broken", target_raw=json.dumps(_sample_openapi()).encode(), **base_kwargs,
    )
    assert ch_bad == [] and v_bad and all(v["path"].startswith("contracts/") for v in v_bad)
    assert pol_bad["allow_additive"] is True

    # Valid OpenAPI with breaking change -> raw_changes non-empty -> validation_violations [] (6473, 6497-6498).
    t_break = _sample_openapi()
    t_break["paths"] = {}
    ch_br, v_br, _ = cr._diff_contract_content(
        baseline_path="contracts/api.json", target_path="contracts/api.json",
        baseline_raw=json.dumps(_sample_openapi()).encode(), target_raw=json.dumps(t_break).encode(), **base_kwargs,
    )
    assert ch_br and v_br == []
    assert all(c["path"].startswith("contracts/api.json#") for c in ch_br)

    # Identical OpenAPI -> no raw_changes -> validation_violations from receipt (empty list) via comprehension (6500-6503).
    ch_same, v_same, _ = cr._diff_contract_content(
        baseline_path="contracts/api.json", target_path="contracts/api.json",
        baseline_raw=json.dumps(_sample_openapi()).encode(), target_raw=json.dumps(_sample_openapi()).encode(), **base_kwargs,
    )
    assert ch_same == [] and v_same == []

    # event_schema kind routes through diff_event_schemas (6484).
    ch_ev, v_ev, _ = cr._diff_contract_content(
        baseline_path="e.json", target_path="e.json", kind="event_schema",
        baseline_raw=b'{"type": "object", "properties": {"a": {"type": "string"}}}',
        target_raw=b'{"type": "object", "properties": {}}',
        policy={}, observed_at=NOW, project_id="p", repository_id="r",
        baseline_sha="a" * 40, candidate_sha="b" * 40,
    )
    assert ch_ev and v_ev == [] and ch_ev[0]["code"] == "EVENT_PROPERTY_REMOVED"

    # _scope_change_path branches (6314-6321).
    assert cr._scope_change_path("#/paths", "c.json") == "c.json#/paths"
    assert cr._scope_change_path("/paths", "c.json") == "c.json#/paths"  # 6317-6318
    assert cr._scope_change_path("baseline", "c.json") == "c.json"  # 6319-6320
    assert cr._scope_change_path("target", "c.json") == "c.json"
    assert cr._scope_change_path("custom", "c.json") == "custom"  # 6321

    # _rewrite_violation all branches (6342-6374).
    v_in = {
        "code": "X", "severity": "ERROR", "path": "baseline#/a", "rule": "r", "message": "m",
        "evidence": ["baseline#/e1", "target#/e2", "baseline", "target", "#/e3", "plain-ev"],
    }
    rw = cr._rewrite_violation(v_in, "contracts/base.json", "contracts/target.json")
    assert rw["path"] == "contracts/base.json#/a"
    assert rw["evidence"] == [
        "contracts/base.json#/e1", "contracts/target.json#/e2", "contracts/base.json",
        "contracts/target.json", "contracts/target.json#/e3", "plain-ev",
    ]
    assert cr._rewrite_violation({"path": "target#/x", "evidence": []}, None, "t.json")["path"] == "t.json#/x"
    assert cr._rewrite_violation({"path": "baseline", "evidence": []}, "b.json", None)["path"] == "b.json"
    assert cr._rewrite_violation({"path": "target", "evidence": []}, None, "t.json")["path"] == "t.json"
    assert cr._rewrite_violation({"path": "#/y", "evidence": ["#/z"]}, "b.json", None) == {
        "path": "b.json#/y", "evidence": ["b.json#/z"],
    }
    assert cr._rewrite_violation({"path": "#/y", "evidence": []}, None, None)["path"] == "#/y"

    # _validate_repo_policy errors (6296, 6301, 6303).
    with pytest.raises(cr.UsageError, match="policy must be a JSON object of boolean flags"):
        cr._validate_repo_policy(["not", "mapping"])  # 6296
    with pytest.raises(cr.UsageError, match="unknown compatibility policy flag"):
        cr._validate_repo_policy({"made_up_flag": True})  # 6301
    with pytest.raises(cr.UsageError, match="must be boolean"):
        cr._validate_repo_policy({"allow_additive": "yes"})  # 6303
    assert cr._validate_repo_policy(None) == {}
    assert cr._validate_repo_policy({"allow_additive": True}) == {"allow_additive": True}


def test_load_repo_contract_blob_skip_reasons(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    sha = _make_repo(repo, {
        "contracts/normal.schema.json": '{"type": "object"}\n',
        "contracts/binary.schema.json": "bin\n",
        "contracts/nonutf8.schema.json": "utf8\n",
        "contracts/seclike.schema.json": "sec\n",
        "contracts/too_big.schema.json": "small\n",
        "notes.txt": "plain text\n",
        "node_modules/skip.json": '{"type": "object"}\n',
    })
    # Overwrite committed binary/non-utf8 files and commit again for exact git blobs.
    (repo / "contracts/binary.schema.json").write_bytes(b'{"a": 1}\x00')
    (repo / "contracts/nonutf8.schema.json").write_bytes(b"\xff\xfe\xfa")
    _write(repo / "contracts/seclike.schema.json", "password = 1234567890abcdef1234\n")
    _write(repo / "contracts/too_big.schema.json", '{"data": "' + "y" * 300 + '"}\n')
    sha = _commit_all(repo, "special blobs")

    assert cr._load_repo_contract_blob(repo, sha, "") == (None, None, None)  # 6271-6272
    assert cr._load_repo_contract_blob(repo, sha, "notes.txt") == (None, None, None)
    assert cr._load_repo_contract_blob(repo, sha, "node_modules/skip.json") == (None, None, None)
    assert cr._load_repo_contract_blob(repo, sha, "contracts/seclike.schema.json")[2] == "secret_like_skipped"  # 6287
    assert cr._load_repo_contract_blob(repo, sha, "contracts/binary.schema.json")[2] == "binary_skipped"  # 6281
    assert cr._load_repo_contract_blob(repo, sha, "contracts/nonutf8.schema.json")[2] == "not_utf8_skipped"  # 6284-6285

    with monkeypatch.context() as m:
        m.setattr(cr, "MAX_FILE_BYTES", 50)
        ct, raw, skip = cr._load_repo_contract_blob(repo, sha, "contracts/too_big.schema.json")
        assert ct is None and raw is not None and skip == "too_large_skipped"  # 6279

    ct_ok, raw_ok, skip_ok = cr._load_repo_contract_blob(repo, sha, "contracts/normal.schema.json")
    assert ct_ok == "json_schema" and raw_ok is not None and skip_ok is None  # 6288-6289

    # Blob missing at commit for supported candidate path raises UsageError (6276-6277).
    with pytest.raises(cr.UsageError, match="cannot read contracts/not_there.json at commit"):
        cr._load_repo_contract_blob(repo, sha, "contracts/not_there.json")


# ---------------------------------------------------------------------------
# validate_repository / verify_repository edge paths
# ---------------------------------------------------------------------------


def _assert_receipt_schema_valid(receipt: dict) -> None:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    v = cr.validate_instance_against_schema(receipt, schema["$defs"]["receipt"], root_schema=schema)
    assert v == [], f"receipt schema violations: {v}"


def test_validate_and_verify_repository_edge_branches(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    head_sha = _make_repo(repo, {
        "contracts/openapi.json": json.dumps(_sample_openapi()) + "\n",
        "policies/rule.yaml": '{"owner": "team-p", "version": "1", "consumers": ["svc"]}\n',
    })
    reg = cr.discover_repository(repo, project_id="p", repository_id="r", observed_at=NOW)
    r0 = reg["records"][0]
    sha_rec = r0["content_sha256"]

    # Overlay invalid JSON file with registry=None -> pre_violations branch in validate_repository (4583-4596).
    bad_overlay_file = _write(repo / "bad-overlay.json", "{bad json")
    rec_val = cr.validate_repository(repo, ownership_overlay="bad-overlay.json", observed_at=NOW)
    assert rec_val["status"] == "FAIL" and "OWNERSHIP_OVERLAY_INVALID" in _codes(rec_val["violations"])
    _assert_receipt_schema_valid(rec_val)

    # registry Mapping provided + valid ownership_overlay Mapping -> merge into records (4613-4629).
    # Find record matching contracts/openapi.json to build non-conflicting overlay entry.
    oa_rec = next(r for r in reg["records"] if r["source_path"] == "contracts/openapi.json")
    # Make overlay owner UNKNOWN? Source owner of _sample_openapi is 'team-a' EXPLICIT -> use EXPLICIT 'team-a' to avoid conflict,
    # or use a path with UNKNOWN owner (policy file has explicit owner too; create record without owner).
    custom_reg = copy.deepcopy(reg)
    for r in custom_reg["records"]:
        if r["source_path"] == "policies/rule.yaml":
            r["owner"] = "UNKNOWN"
            r["owner_status"] = "UNKNOWN"
            r["consumers"] = []
            r["consumers_status"] = "UNRESOLVED"
    pol_rec = next(r for r in custom_reg["records"] if r["source_path"] == "policies/rule.yaml")
    ov_entry = {
        "source_path": "policies/rule.yaml", "owner": "overlay-team", "owner_status": "EXPLICIT",
        "consumers": ["svc-1"], "consumers_status": "EXPLICIT", "content_sha256": pol_rec["content_sha256"],
        "evidence_refs": ["policies/rule.yaml"],
    }
    valid_ov = _valid_overlay([ov_entry])
    rec_val2 = cr.validate_repository(
        repo, registry=custom_reg, ownership_overlay=valid_ov, client_manifests=[{"path": "clients/c.py", "generated_from": None}],
        expected_ownership_overlay_sha256="0" * 64, observed_at=NOW,
    )
    assert _codes(rec_val2["violations"]) >= {"OWNERSHIP_OVERLAY_HASH_MISMATCH", "CLIENT_GENERATED_FROM_MISSING"}
    assert rec_val2["summary"]["ownership_overlay"]["applied"] == 1  # 4621-4629 merged + summary fields
    _assert_receipt_schema_valid(rec_val2)

    # registry Mapping provided + overlay invalid JSON file -> overlay_report from overlay_meta (4630-4631).
    rec_val3 = cr.validate_repository(repo, registry=custom_reg, ownership_overlay="bad-overlay.json", observed_at=NOW)
    assert rec_val3["status"] == "FAIL"

    # records_for_overlay not a list in validate_repository with registry provided and overlay Mapping:
    reg_bad_records = {"schema": cr.REGISTRY_SCHEMA, "records": "not-a-list"}
    rec_val4 = cr.validate_repository(repo, registry=reg_bad_records, ownership_overlay=valid_ov, observed_at=NOW)
    assert rec_val4["status"] == "FAIL"
    assert "NO_CONTRACTS_FOUND" in _codes(rec_val4["violations"])  # 4680-4681 empty records -> gaps + warning
    assert "no_supported_contracts_found" in rec_val4["gaps"]

    # records list containing non-dict item -> skipped at 4652 and 4668.
    rec_val5 = cr.validate_repository(repo, registry={**reg, "records": ["bad-item", *reg["records"]]}, observed_at=NOW)
    assert rec_val5["summary"]["records_checked"] == len(reg["records"])
    _assert_receipt_schema_valid(rec_val5)

    # verify_repository branches.
    with pytest.raises(cr.UsageError, match="registry must be a JSON object"):
        cr.verify_repository(repo, "not-a-mapping")  # 4729
    rec_ver1 = cr.verify_repository(repo, reg, ownership_overlay="bad-overlay.json", observed_at=NOW)
    assert rec_ver1["status"] == "FAIL"  # 4758-4759 overlay_meta branch

    rec_ver2 = cr.verify_repository(repo, {"schema": cr.REGISTRY_SCHEMA, "records": "not-list"}, observed_at=NOW)
    assert rec_ver2["status"] != "PASS" and "NO_CONTRACTS_FOUND" in _codes(rec_ver2["violations"])  # 4768, 4811-4812
    assert "no_supported_contracts_found" in rec_ver2["gaps"]
    _assert_receipt_schema_valid(rec_ver2)

    # Non-dict record in records for verify_repository -> skipped at 4772 and 4795.
    rec_ver3 = cr.verify_repository(repo, {**reg, "records": [42, *reg["records"]]}, observed_at=NOW)
    assert rec_ver3["summary"]["records_checked"] == len(reg["records"])
    _assert_receipt_schema_valid(rec_ver3)


# ---------------------------------------------------------------------------
# diff_repository (real git commits + explicit mocked statuses for C/R variants)
# ---------------------------------------------------------------------------


def test_diff_repository_real_git_end_to_end(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    # Simpler clean repo for real-git diff without intermediate commits confusing baseline.
    base_files = {
        "contracts/api.json": json.dumps(_sample_openapi("1.0.0")) + "\n",
        "contracts/delete_me.schema.json": '{"type": "object"}\n',
        "db/old.sql": "CREATE TABLE x (a int);\n",
        "policies/from_policy.yaml": "owner: t\n",
        "policies/to_policy.yaml": "openapi: 3.0.3\ninfo: {title: T, version: '1'}\npaths: {}\n",
        "contracts/type_swap.yaml": "openapi: 3.0.3\ninfo: {title: T, version: '1'}\npaths: {}\n",
        "contracts/plain_modify.sql": "CREATE TABLE y (a int);\n",
    }
    sha_base = _make_repo(repo, base_files)

    # Candidate modifications.
    (repo / "contracts/delete_me.schema.json").unlink()
    (repo / "db/old.sql").unlink()
    _write(repo / "contracts/added_openapi.yaml", "openapi: 3.0.3\ninfo: {title: N, version: '1'}\npaths: {}\n")
    _write(repo / "contracts/api.json", json.dumps(_sample_openapi("2.0.0")) + "\n")
    _write(repo / "policies/from_policy.yaml", "openapi: 3.0.3\ninfo: {title: P, version: '1'}\npaths: {}\n")  # new_supported (6977)
    _write(repo / "policies/to_policy.yaml", "owner: changed\n")  # old_supported -> yaml_policy (6939)
    _write(repo / "contracts/plain_modify.sql", "CREATE TABLE y2 (a int);\n")  # sql_schema both -> 6590-6600
    sha_cand = _commit_all(repo, "candidate")

    # Invalid arguments (6561, 6568-6576, 6296-6303).
    with pytest.raises(cr.UsageError, match="baseline_sha must be"):
        cr.diff_repository(repo, baseline_sha="bad", candidate_sha=sha_cand)
    with pytest.raises(cr.UsageError, match="project_id must be a non-empty string"):
        cr.diff_repository(repo, baseline_sha=sha_base, candidate_sha=sha_cand, project_id="  ")  # 6569
    with pytest.raises(cr.UsageError, match="repository_id must be a non-empty string"):
        cr.diff_repository(repo, baseline_sha=sha_base, candidate_sha=sha_cand, project_id="valid-proj", repository_id=" ")  # 6571
    with pytest.raises(cr.UsageError, match="baseline commit not found"):
        cr.diff_repository(repo, baseline_sha="0" * 40, candidate_sha=sha_cand)  # 6574-6576
    with pytest.raises(cr.UsageError, match="candidate commit not found"):
        cr.diff_repository(repo, baseline_sha=sha_base, candidate_sha="1" * 40)
    with pytest.raises(cr.UsageError, match="unknown compatibility policy flag"):
        cr.diff_repository(repo, baseline_sha=sha_base, candidate_sha=sha_cand, policy={"bogus": True})

    artifact = cr.diff_repository(repo, baseline_sha=sha_base, candidate_sha=sha_cand, observed_at=NOW)
    # Mixed kinds (openapi, json_schema) -> CI_EVIDENCE_SCHEMA shape (7105-7124).
    assert artifact["schema"] == cr.CI_EVIDENCE_SCHEMA and artifact["gate_id"] == "contract-compatibility"
    assert artifact["source_sha"] == sha_cand and artifact["baseline_sha"] == sha_base
    kinds = set(artifact["details"]["compatibility_kinds"])
    assert kinds == {"json_schema", "openapi"}
    skipped_reasons = {s["reason"] for s in artifact["details"]["skipped_files"]}
    assert any(r.startswith("contract_type_not_compatibility_applicable:sql_schema") for r in skipped_reasons)
    file_changes = {f["path"]: f["change"] for f in artifact["details"]["files"]}
    assert file_changes["contracts/delete_me.schema.json"] == "deleted"
    assert file_changes["contracts/added_openapi.yaml"] == "added"
    assert file_changes["policies/from_policy.yaml"] == "added"
    assert file_changes["policies/to_policy.yaml"] == "type_changed"
    assert file_changes["contracts/api.json"] == "modified"
    assert artifact["details"]["no_changed_contracts"] is False
    assert any(c["id"].startswith("contract-diff:") for c in artifact["checks"])

    # No changed contracts -> CI_EVIDENCE_SCHEMA PASS with single 'contract-diff' check and fallback evidence_refs (7093-7104, 7074-7075).
    no_change = cr.diff_repository(repo, baseline_sha=sha_base, candidate_sha=sha_base, observed_at=NOW)
    assert no_change["schema"] == cr.CI_EVIDENCE_SCHEMA and no_change["status"] == "PASS"
    assert no_change["evidence_refs"] == [f"git-diff:{sha_base}..{sha_base}"]
    assert no_change["details"]["no_changed_contracts"] is True
    assert no_change["checks"] == [{
        "id": "contract-diff", "status": "PASS",
        "detail": "no changed compatible contract files (openapi/asyncapi/event_schema/json_schema) between baseline and candidate",
    }]

    # Single-kind diff -> returns RECEIPT_SCHEMA with diff payload (7030-7067).
    _write(repo / "contracts/api.json", json.dumps(_sample_openapi("3.0.0")) + "\n")
    _write(repo / "contracts/extra_openapi.yaml", "openapi: 3.0.3\ninfo: {title: E, version: '1'}\npaths: {}\n")
    sha_one_kind = _commit_all(repo, "only openapi changes")
    # Also add one ignored non-contract file in same commit so skipped_files non-empty in single-kind receipt (7052, 7066).
    single_kind = cr.diff_repository(repo, baseline_sha=sha_cand, candidate_sha=sha_one_kind, observed_at=NOW)
    assert single_kind["schema"] == cr.RECEIPT_SCHEMA
    assert single_kind["diff"]["kind"] == "openapi" and "files" in single_kind["diff"]
    _assert_receipt_schema_valid(single_kind)


def test_diff_repository_rename_copy_type_and_skip_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    # Build commits with blobs we can reference under arbitrary status tuples via mocked _git_changed_statuses.
    b_oa = json.dumps(_sample_openapi("1.0.0"), indent=2)
    t_oa = json.dumps(_sample_openapi("2.0.0"), indent=2)
    sha1 = _make_repo(repo, {
        "contracts/orig.json": b_oa + "\n",
        "contracts/same_kind.json": b_oa + "\n",
        "contracts/to_policy_src.yaml": "openapi: 3.0.3\ninfo: {title: T, version: '1'}\npaths: {}\n",
        "contracts/non_sup_src.txt": "x",
        "policies/non_sup_src.yaml": "owner: o\n",
        "contracts/copy_src.json": b_oa + "\n",
        "contracts/skip_bin.schema.json": "bin",
        "contracts/keep_mod.json": b_oa + "\n",
    })
    # Write blobs needed at candidate commit.
    _write(repo / "contracts/renamed_dst.json", t_oa + "\n")
    _write(repo / "contracts/new_kind_dst.yaml", "rules: {}\n")  # yaml_policy non-compatibility
    _write(repo / "contracts/added_from_non_sup.json", b_oa + "\n")
    _write(repo / "contracts/copy_dst.json", b_oa + "\n")
    (repo / "contracts/skip_bin.schema.json").write_bytes(b"\x00binary")
    _write(repo / "contracts/keep_mod.json", t_oa + "\n")
    sha2 = _commit_all(repo, "candidate blobs")

    # Status sequence covering D unsupported (6605-6606), A unsupported (6645-6646),
    # R same kind (6687-6738), R old_supported -> unsupported (6739-6776), R non-supported -> supported (6777-6816),
    # C copy (6817-6857), M both supported same kind with _diff_contract_content load violations (6862-6901),
    # M both supported different kinds (6903-6938), and skip reasons (6586).
    statuses = [
        # D where old_path is unsupported and new_path is supported (skips 6590 pair check -> hits D guard 6605-6606).
        ("D", "policies/non_sup_src.yaml", "contracts/copy_dst.json"),
        # A where old_path is supported and new_path is unsupported (skips 6590 pair check -> hits A guard 6645-6646).
        ("A", "contracts/copy_src.json", "policies/non_sup_src.yaml"),
        ("R", "contracts/orig.json", "contracts/renamed_dst.json"),  # R same kind json_schema/openapi? orig.json has openapi key -> kind openapi; renamed_dst.json also openapi -> same kind!
        ("R", "contracts/to_policy_src.yaml", "contracts/new_kind_dst.yaml"),  # R openapi -> yaml_policy -> old_supported branch (6739)
        ("R", "policies/non_sup_src.yaml", "contracts/added_from_non_sup.json"),  # R yaml_policy -> openapi -> elif new_supported branch (6777)
        ("C", "contracts/copy_src.json", "contracts/copy_dst.json"),  # C status (6817-6857)
        ("M", "contracts/skip_bin.schema.json", "contracts/skip_bin.schema.json"),  # binary skip -> ignored_files reason (6585-6586) + neither supported (6590-6599)
        ("M", "contracts/keep_mod.json", "contracts/keep_mod.json"),  # M both supported same kind openapi (6862-6901)
    ]
    monkeypatch.setattr(cr, "_git_changed_statuses", lambda root, b, c: statuses)
    art = cr.diff_repository(repo, baseline_sha=sha1, candidate_sha=sha2, observed_at=NOW)
    # skip_bin.schema.json is json_schema at baseline and skipped at candidate -> yields a type_changed json_schema receipt,
    # so kinds span {openapi, json_schema} and aggregation uses CI_EVIDENCE_SCHEMA.
    assert art["schema"] == cr.CI_EVIDENCE_SCHEMA

    # Add a json_schema change so per_file_receipts spans 2 kinds -> exercises 7077-7092 (checks list) and status PASS/FAIL aggregation.
    # Put real json_schema blobs on disk and commit them so git show can read them at the candidate commit:
    _write(repo / "contracts/pure_schema.json", '{"type": "object", "properties": {"a": {"type": "string"}}}\n')
    _write(repo / "contracts/pure_schema_v2.json", '{"type": "object", "properties": {"a": {"type": "integer"}}}\n')
    # Commit these so git show can read them at candidate (sha2 is fixed above -> amend into a new commit and use that as candidate).
    sha3 = _commit_all(repo, "add pure schema blobs")
    # Need baseline blobs for M to exist at sha1: pure_schema.json was not in sha1! Add via A status instead (kind json_schema) -> kinds {openapi, json_schema}.
    statuses_mixed = [*statuses, ("A", "", "contracts/pure_schema.json")]
    # pure_schema.json must exist at candidate sha (sha3); use baseline sha1 and candidate sha3.
    monkeypatch.setattr(cr, "_git_changed_statuses", lambda root, b, c: statuses_mixed)
    art_mixed = cr.diff_repository(repo, baseline_sha=sha1, candidate_sha=sha3, observed_at=NOW)
    assert art_mixed["schema"] == cr.CI_EVIDENCE_SCHEMA
    assert set(art_mixed["details"]["compatibility_kinds"]) == {"json_schema", "openapi"}
    assert len(art_mixed["checks"]) == len(art_mixed["details"]["files"])
    assert art_mixed["status"] == "FAIL"  # breaking rename/type changes make some receipts FAIL

    # Type changed on M (6902-6938): file with both kinds supported but old_kind != new_kind at different paths in tuple.
    monkeypatch.setattr(cr, "_git_changed_statuses", lambda root, b, c: [
        ("M", "contracts/pure_schema.json", "contracts/copy_dst.json"),
    ])
    # pure_schema.json not at sha1 -> load old_raw via monkeypatch of _load_repo_contract_blob for this focused test:
    real_load = cr._load_repo_contract_blob
    raw_schema = b'{"type": "object"}\n'
    raw_oa = (b_oa + "\n").encode()
    def fake_blob(root, commit, rel):
        if rel == "contracts/pure_schema.json":
            return "json_schema", raw_schema, None
        if rel == "contracts/copy_dst.json":
            return "openapi", raw_oa, None
        return real_load(root, commit, rel)
    monkeypatch.setattr(cr, "_load_repo_contract_blob", fake_blob)
    art_tc = cr.diff_repository(repo, baseline_sha=sha1, candidate_sha=sha3, observed_at=NOW)
    assert art_tc["schema"] == cr.RECEIPT_SCHEMA
    assert any(c["code"] == "CONTRACT_TYPE_CHANGED" for c in art_tc["diff"]["changes"])
    assert art_tc["diff"]["files"][0]["change"] == "type_changed"

    # _diff_contract_content load-violations branch inside diff_repository M same-kind (via fake_blob with broken JSON raw):
    def fake_blob_broken(root, commit, rel):
        return "openapi", b"{broken json", None
    monkeypatch.setattr(cr, "_load_repo_contract_blob", fake_blob_broken)
    art_broken = cr.diff_repository(repo, baseline_sha=sha1, candidate_sha=sha3, observed_at=NOW)
    assert art_broken["schema"] == cr.RECEIPT_SCHEMA and art_broken["status"] == "FAIL"
    assert art_broken["diff"]["changes"] == [] and art_broken["violations"]


# ---------------------------------------------------------------------------
# canon_registry CLI main() in-process coverage
# ---------------------------------------------------------------------------


def test_canon_cli_main_diff_repo_and_error_paths(tmp_path: Path, capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    sha1 = _make_repo(repo, {"contracts/api.json": json.dumps(_sample_openapi()) + "\n"})
    _write(repo / "contracts/other.json", json.dumps(_sample_openapi("1.1.0")) + "\n")
    sha2 = _commit_all(repo, "add other openapi")

    # diff-repo without --output -> prints JSON, returns 0 for PASS (mixed json_schema? both files are openapi -> single kind!)
    # contracts/other.json is in contracts/ with 'openapi' in doc -> kind openapi for both -> RECEIPT_SCHEMA (7359-7360).
    rc = cr.main(["diff-repo", "--repo", str(repo), "--baseline-sha", sha1, "--candidate-sha", sha2, "--observed-at", NOW])
    out = capsys.readouterr().out
    doc = json.loads(out)
    assert doc["schema"] == cr.RECEIPT_SCHEMA and rc in (0, 1)

    # Empty diff (no changed contracts) -> CI_EVIDENCE_SCHEMA PASS -> main prints and returns 0 at 7358 and 7361 True branch.
    rc_pass = cr.main(["diff-repo", "--repo", str(repo), "--baseline-sha", sha2, "--candidate-sha", sha2, "--observed-at", NOW])
    out_pass = capsys.readouterr().out
    assert json.loads(out_pass)["schema"] == cr.CI_EVIDENCE_SCHEMA and rc_pass == 0

    # Mixed-kind deletions (json_schema + openapi) -> CI_EVIDENCE_SCHEMA FAIL -> main returns 1 at 7361 False branch.
    _write(repo / "contracts/new_schema.json", '{"type": "object"}\n')
    _write(repo / "contracts/api_break.json", '{"openapi": "3.0.3", "info": {"title": "B", "version": "1"}, "paths": {"/a": {"get": {"responses": {"200": {"description": "ok"}}}}}}\n')
    sha4 = _commit_all(repo, "add mixed contracts before breaking")
    (repo / "contracts/new_schema.json").unlink()
    (repo / "contracts/api_break.json").unlink()
    sha5 = _commit_all(repo, "mixed kind breaking deletion")
    rc_fail = cr.main(["diff-repo", "--repo", str(repo), "--baseline-sha", sha4, "--candidate-sha", sha5, "--observed-at", NOW])
    assert rc_fail == 1  # CI_EVIDENCE FAIL -> exit 1 at 7361 False
    out_fail = json.loads(capsys.readouterr().out)
    assert out_fail["schema"] == cr.CI_EVIDENCE_SCHEMA and out_fail["status"] == "FAIL"

    # diff-repo --output write OSError -> UsageError (7355-7356) -> caught by main UsageError handler -> return 2, stderr message.
    with monkeypatch.context() as m:
        def fail_write(self: Path, *a, **k):
            if self.name == "cannot_write_out.json":
                raise OSError("disk full")
            return orig_write(self, *a, **k)
        orig_write = Path.write_text
        m.setattr(Path, "write_text", fail_write)
        rc_werr = cr.main([
            "diff-repo", "--repo", str(repo), "--baseline-sha", sha1, "--candidate-sha", sha5,
            "--observed-at", NOW, "--output", str(tmp_path / "cannot_write_out.json"),
        ])
    assert rc_werr == 2
    assert "cannot write output" in capsys.readouterr().err

    # Unknown command fallback: fake parser whose error() records message without raising -> hits 7368 and 7369.
    class FakeParser:
        def __init__(self):
            self.error_msg = None
        def parse_args(self, argv):
            import argparse
            return argparse.Namespace(command="totally-unknown")
        def error(self, msg):
            self.error_msg = msg

    fp = FakeParser()
    monkeypatch.setattr(cr, "_build_parser", lambda: fp)
    assert cr.main([]) == 2  # 7369
    assert fp.error_msg == "unknown command: totally-unknown"  # 7368


