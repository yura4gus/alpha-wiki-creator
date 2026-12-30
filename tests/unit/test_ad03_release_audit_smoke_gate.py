import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from tools.release_audit import AuditFinding, PASS, FAIL, _smoke_check, cli, release_audit_report, run_release_audit


ROOT = Path(__file__).parents[2]


def test_release_audit_reports_current_release_gates():
    findings = run_release_audit(ROOT)
    by_gate = {finding.gate: finding for finding in findings}

    assert by_gate["skill-command-surface"].status == "PASS"
    assert by_gate["deterministic-tools"].status == "PASS"
    assert by_gate["packaging"].status == "PASS"
    assert by_gate["version-metadata"].status == "PASS"
    assert by_gate["trust-depth"].status == "PASS"
    assert by_gate["platform"].status == "PASS"
    # fresh-install-smoke intentionally fails closed on stale pre-bump smoke docs and
    # passes once a fresh post-bump smoke doc is committed; verify it never crashes.
    assert by_gate["fresh-install-smoke"].status in {"PASS", "FAIL"}
    assert by_gate["fresh-install-smoke"].message


def test_release_audit_report_is_ready_when_trust_tools_exist(monkeypatch):
    monkeypatch.setattr(
        "tools.release_audit._smoke_check",
        lambda root: AuditFinding("fresh-install-smoke", PASS, "recorded in fixture fresh smoke"),
    )
    report = release_audit_report(ROOT)

    assert "Verdict: READY" in report
    assert "quickstart and changelog exist" in report
    assert "fresh-install-smoke" in report
    assert "version-metadata" in report
    assert "claim/contract/contradiction tools exist" in report


def test_release_audit_cli_exits_zero_when_only_warnings_remain(monkeypatch):
    monkeypatch.setattr(
        "tools.release_audit._smoke_check",
        lambda root: AuditFinding("fresh-install-smoke", PASS, "recorded in fixture fresh smoke"),
    )
    result = CliRunner().invoke(cli, ["--root", str(ROOT)])

    assert result.exit_code == 0
    assert "Alpha-Wiki Release Audit" in result.output


def test_release_audit_blocks_and_exits_nonzero_when_smoke_gate_fails(monkeypatch):
    monkeypatch.setattr(
        "tools.release_audit._smoke_check",
        lambda root: AuditFinding("fresh-install-smoke", FAIL, "smoke Version mismatch: expected 1.0.0, found ['0.6.0']"),
    )
    report = release_audit_report(ROOT)
    result = CliRunner().invoke(cli, ["--root", str(ROOT)])

    assert "Verdict: BLOCKED" in report
    assert result.exit_code == 1


def _write_smoke_root(root: Path, version: str = "1.2.3") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text(f'[project]\nname = "alpha-wiki"\nversion = "{version}"\n')
    (root / "docs").mkdir(exist_ok=True)
    return root


def _smoke_text(
    version_line: str | None = "- Version: `1.2.3`",
    sha_line: str | None = "- Source SHA: `" + "a" * 40 + "`",
    omit_phrase: str | None = None,
) -> str:
    phrases = [
        "Smoke verdict: PASS",
        "Claude/Codex doctor",
        "Ingest/query/status/review",
        "Render exports",
    ]
    lines = ["# Alpha-Wiki Release Smoke", ""]
    if version_line is not None:
        lines.append(version_line)
    if sha_line is not None:
        lines.append(sha_line)
    lines.append("- Smoke verdict: PASS")
    lines.extend(f"- PASS `{p}`: ok" for p in phrases if p != omit_phrase)
    return "\n".join(lines) + "\n"


def _write_smoke_doc(root: Path, text: str, name: str = "release-smoke-2026-12-30.md") -> Path:
    path = root / "docs" / name
    path.write_text(text)
    return path


def test_smoke_check_passes_fresh_metadata_in_non_git_fixture(tmp_path: Path):
    root = _write_smoke_root(tmp_path / "non-git")
    _write_smoke_doc(root, _smoke_text())

    finding = _smoke_check(root)

    assert finding.status == PASS
    assert "1.2.3" in finding.message
    assert "provenance limitation" in finding.message


def test_smoke_check_accepts_plain_unbackticked_version_and_sha(tmp_path: Path):
    root = _write_smoke_root(tmp_path / "plain")
    sha = "b" * 40
    _write_smoke_doc(root, _smoke_text(f"- Version: 1.2.3", f"- Source SHA: {sha}"))

    assert _smoke_check(root).status == PASS


@pytest.mark.parametrize("stale_version", ["0.6.0", "0.8.1", "9.9.9"])
def test_smoke_check_fails_on_stale_version(tmp_path: Path, stale_version: str):
    root = _write_smoke_root(tmp_path / "stale")
    _write_smoke_doc(root, _smoke_text(version_line=f"- Version: `{stale_version}`"))

    finding = _smoke_check(root)

    assert finding.status == FAIL
    assert stale_version in finding.message
    assert "1.2.3" in finding.message
    assert finding.action and "tools/release_smoke.py" in finding.action


def test_smoke_check_fails_on_missing_version_line(tmp_path: Path):
    root = _write_smoke_root(tmp_path / "no-version")
    _write_smoke_doc(root, _smoke_text(version_line=None))

    finding = _smoke_check(root)

    assert finding.status == FAIL
    assert "Version" in finding.message


def test_smoke_check_ignores_non_standalone_version_prose_lines(tmp_path: Path):
    root = _write_smoke_root(tmp_path / "prose")
    text = _smoke_text(version_line=None) + "\n- Version: `1.2.3`; isolated release worktree prose.\n"
    _write_smoke_doc(root, text)

    assert _smoke_check(root).status == FAIL


def test_smoke_check_fails_on_missing_source_sha(tmp_path: Path):
    root = _write_smoke_root(tmp_path / "no-sha")
    _write_smoke_doc(root, _smoke_text(sha_line=None))

    finding = _smoke_check(root)

    assert finding.status == FAIL
    assert "Source SHA" in finding.message


@pytest.mark.parametrize("bad_sha", ["abc123", "a" * 39, "a" * 41, "UNKNOWN", "A" * 40])
def test_smoke_check_fails_on_malformed_source_sha(tmp_path: Path, bad_sha: str):
    root = _write_smoke_root(tmp_path / "bad-sha")
    _write_smoke_doc(root, _smoke_text(sha_line=f"- Source SHA: `{bad_sha}`"))

    assert _smoke_check(root).status == FAIL


def test_smoke_check_still_enforces_original_phrases_and_file_presence(tmp_path: Path):
    root = _write_smoke_root(tmp_path / "phrases")
    assert _smoke_check(root).status == FAIL

    _write_smoke_doc(root, _smoke_text(omit_phrase="Render exports"))
    finding = _smoke_check(root)
    assert finding.status == FAIL
    assert "Render exports" in finding.message


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=Smoke Test", "-c", "user.email=smoke@example.test", *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_git_repo(path: Path) -> tuple[Path, str, str, str]:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", "main")
    (path / "tracked.txt").write_text("one\n")
    _git(path, "add", "tracked.txt")
    _git(path, "commit", "-q", "-m", "commit one")
    sha1 = _git(path, "rev-parse", "HEAD")
    (path / "tracked.txt").write_text("two\n")
    _git(path, "add", "tracked.txt")
    _git(path, "commit", "-q", "-m", "commit two")
    sha2 = _git(path, "rev-parse", "HEAD")

    _git(path, "checkout", "-q", "--orphan", "unrelated")
    (path / "orphan.txt").write_text("orphan\n")
    _git(path, "add", "orphan.txt")
    _git(path, "commit", "-q", "-m", "orphan commit")
    unrelated_sha = _git(path, "rev-parse", "HEAD")
    _git(path, "checkout", "-q", "main")
    return path, sha1, sha2, unrelated_sha


def test_smoke_check_git_ancestry_accepts_ancestor_and_head(tmp_path: Path):
    repo, sha1, sha2, _ = _init_git_repo(tmp_path / "repo")
    _write_smoke_root(repo)
    _write_smoke_doc(repo, _smoke_text(sha_line=f"- Source SHA: `{sha1}`"))

    finding_ancestor = _smoke_check(repo)
    assert finding_ancestor.status == PASS
    assert "ancestor of HEAD" in finding_ancestor.message

    _write_smoke_doc(repo, _smoke_text(sha_line=f"- Source SHA: `{sha2}`"))
    finding_head = _smoke_check(repo)
    assert finding_head.status == PASS


def test_smoke_check_git_ancestry_rejects_non_ancestor_commit(tmp_path: Path):
    repo, _sha1, _sha2, unrelated_sha = _init_git_repo(tmp_path / "repo")
    _write_smoke_root(repo)
    _write_smoke_doc(repo, _smoke_text(sha_line=f"- Source SHA: `{unrelated_sha}`"))

    finding = _smoke_check(repo)

    assert finding.status == FAIL
    assert "not an ancestor of HEAD" in finding.message


def test_smoke_check_git_ancestry_rejects_nonexistent_commit(tmp_path: Path):
    repo, _sha1, _sha2, _ = _init_git_repo(tmp_path / "repo")
    _write_smoke_root(repo)
    missing_sha = "0123456789abcdef0123456789abcdef01234567"
    _write_smoke_doc(repo, _smoke_text(sha_line=f"- Source SHA: `{missing_sha}`"))

    finding = _smoke_check(repo)

    assert finding.status == FAIL
    assert "not an existing commit object" in finding.message
