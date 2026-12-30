import hashlib
import io
import json
import re
import subprocess
import tarfile
import tomllib
import zipfile
from pathlib import Path

import pytest
from click.testing import CliRunner

from tools.release_smoke import (
    ARTIFACT_NOT_RUN,
    ARTIFACT_SMOKE_SCHEMA,
    LIFECYCLE_SMOKE_SCHEMA,
    SmokeResult,
    cli,
    run_artifact_smoke,
    run_release_smoke,
)


ROOT = Path(__file__).resolve().parents[2]


def _pyproject_version(path: Path) -> str:
    return tomllib.loads(path.read_text(encoding="utf-8"))["project"]["version"]


def test_release_smoke_passes_on_fresh_project(tmp_path: Path):
    result = run_release_smoke(base_dir=tmp_path / "lifecycle")
    report = result.to_markdown()

    assert result.passed
    assert "Smoke verdict: PASS" in report
    assert "Claude/Codex doctor" in report
    assert "Ingest/query/status/review" in report
    assert "Render exports" in report

    expected_version = _pyproject_version(ROOT / "pyproject.toml")
    assert result.version == expected_version
    assert f"- Version: `{expected_version}`" in report
    assert result.source_sha == "" or re.fullmatch(r"[0-9a-f]{40}", result.source_sha)
    assert f"- Source SHA: `{result.source_sha or 'UNKNOWN'}`" in report
    dirty_str = "UNKNOWN" if result.worktree_dirty is None else ("true" if result.worktree_dirty else "false")
    assert f"- Worktree dirty: `{dirty_str}`" in report

    receipt = result.to_receipt()
    assert receipt["schema"] == LIFECYCLE_SMOKE_SCHEMA
    assert receipt["version"] == expected_version
    assert receipt["source_sha"] == result.source_sha
    assert receipt["worktree_dirty"] == result.worktree_dirty
    assert receipt["observed_at"].endswith("Z")
    assert receipt["status"] == "PASS"
    assert all(set(c) == {"name", "status", "message"} for c in receipt["checks"])


def test_smoke_result_defaults_keep_legacy_construction_compatible(tmp_path: Path):
    result = SmokeResult(
        project_dir=tmp_path / "p",
        codex_home=tmp_path / "c",
        checks=[("Claude/Codex doctor", "PASS", "ok")],
    )

    assert result.version == ""
    assert result.source_sha == ""
    assert result.worktree_dirty is None
    report = result.to_markdown()
    assert "- Version: `UNKNOWN`" in report
    assert "- Source SHA: `UNKNOWN`" in report
    assert "- Worktree dirty: `UNKNOWN`" in report
    assert result.to_receipt()["observed_at"].endswith("Z")


def _sample_smoke_result(dirty: bool | None = False, passed: bool = True) -> SmokeResult:
    sha = "1a238e5a97a38d44bc80bdd462cfa25db99ff2c0"
    checks = [
        ("Claude/Codex doctor", "PASS" if passed else "FAIL", "20 pass, 0 warn, 0 fail"),
        ("Ingest/query/status/review", "PASS", "1 ingested page(s)"),
        ("Render exports", "PASS", "Mermaid, DOT, and static HTML exports exist"),
    ]
    return SmokeResult(
        project_dir=Path("/tmp/ephemeral/project"),
        codex_home=Path("/tmp/ephemeral/.codex"),
        checks=checks,
        version="0.8.2",
        source_sha=sha,
        worktree_dirty=dirty,
        observed_at="2026-12-30T12:00:00Z",
    )


def test_lifecycle_cli_preserves_default_and_base_dir_behavior(monkeypatch):
    seen: list[Path | None] = []

    def fake_run(base_dir: Path | None = None) -> SmokeResult:
        seen.append(base_dir)
        return _sample_smoke_result(dirty=True)

    monkeypatch.setattr("tools.release_smoke.run_release_smoke", fake_run)
    runner = CliRunner()

    default_result = runner.invoke(cli, [])
    assert default_result.exit_code == 0
    assert "Smoke verdict: PASS" in default_result.output
    assert "- Version: `0.8.2`" in default_result.output
    assert seen[-1] is None

    base_result = runner.invoke(cli, ["--base-dir", "/tmp/custom-smoke-base"])
    assert base_result.exit_code == 0
    assert seen[-1] == Path("/tmp/custom-smoke-base")


def test_lifecycle_cli_writes_markdown_json_and_enforces_strict_clean_source(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(
        "tools.release_smoke.run_release_smoke",
        lambda base_dir=None: _sample_smoke_result(dirty=True, passed=True),
    )
    md_path = tmp_path / "nested" / "smoke.md"
    json_path = tmp_path / "nested" / "receipt" / "smoke.json"
    runner = CliRunner()

    ok_default = runner.invoke(cli, ["--output-md", str(md_path), "--json-output", str(json_path)])
    assert ok_default.exit_code == 0
    assert md_path.read_text(encoding="utf-8") + "\n" == ok_default.output
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["schema"] == LIFECYCLE_SMOKE_SCHEMA
    assert payload["version"] == "0.8.2"
    assert payload["source_sha"] == "1a238e5a97a38d44bc80bdd462cfa25db99ff2c0"
    assert payload["worktree_dirty"] is True
    assert payload["observed_at"] == "2026-12-30T12:00:00Z"
    assert payload["status"] == "PASS"
    assert payload["checks"][0] == {"name": "Claude/Codex doctor", "status": "PASS", "message": "20 pass, 0 warn, 0 fail"}

    strict_dirty = runner.invoke(cli, ["--strict-clean-source"])
    assert strict_dirty.exit_code == 1

    monkeypatch.setattr(
        "tools.release_smoke.run_release_smoke",
        lambda base_dir=None: _sample_smoke_result(dirty=False, passed=True),
    )
    assert runner.invoke(cli, ["--strict-clean-source"]).exit_code == 0

    monkeypatch.setattr(
        "tools.release_smoke.run_release_smoke",
        lambda base_dir=None: _sample_smoke_result(dirty=False, passed=False),
    )
    failed = runner.invoke(cli, ["--json-output", str(json_path)])
    assert failed.exit_code == 1
    assert "Smoke verdict: FAIL" in failed.output
    assert json.loads(json_path.read_text(encoding="utf-8"))["status"] == "FAIL"


def _add_tar_bytes(tf: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    tf.addfile(info, io.BytesIO(data))


class _FakeArtifactRunner:
    """Offline subprocess fake for run_artifact_smoke unit tests."""

    def __init__(self, work_dir: Path, plugin_version: str, factory_version: str):
        self.work_dir = work_dir.resolve()
        self.plugin_version = plugin_version
        self.factory_version = factory_version
        self.calls: list[tuple[list[str], dict]] = []
        self.fail_build: set[str] = set()
        self.omit_wheel: set[str] = set()
        self.corrupt_sdist: set[str] = set()
        self.fail_offline_only = False
        self.always_fail_install = False
        self.fail_python_match = ""
        self.child_env_checks = 0

    def __call__(self, cmd, **kwargs):
        cmd = [str(part) for part in cmd]
        self.calls.append((cmd, kwargs))

        env = kwargs.get("env")
        assert env is not None, "runner must receive explicit child env"
        assert "PYTHONPATH" not in env, "PYTHONPATH must be stripped from child env"
        assert kwargs.get("capture_output") is True

        exe_name = Path(cmd[0]).name
        if exe_name == "uv" and cmd[1] == "build":
            out_dir = Path(cmd[cmd.index("--out-dir") + 1])
            src = Path(cmd[-1])
            key = "factory" if src.name == "factory" else "plugin"
            if self.fail_offline_only and "--offline" in cmd:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="offline cache miss: hatchling")
            if key in self.fail_build:
                return subprocess.CompletedProcess(cmd, 2, stdout="", stderr=f"simulated {key} build failure")
            out_dir.mkdir(parents=True, exist_ok=True)
            if key == "plugin":
                name, norm, ver = "alpha-wiki", "alpha_wiki", self.plugin_version
            else:
                name, norm, ver = "agent-factory", "agent_factory", self.factory_version
            if key not in self.omit_wheel:
                whl = out_dir / f"{norm}-{ver}-py3-none-any.whl"
                with zipfile.ZipFile(whl, "w") as zf:
                    zf.writestr(
                        f"{norm}-{ver}.dist-info/METADATA",
                        f"Metadata-Version: 2.1\nName: {name}\nVersion: {ver}\n\n",
                    )
            sdist_ver = "0.0.0-corrupt" if key in self.corrupt_sdist else ver
            with tarfile.open(out_dir / f"{norm}-{ver}.tar.gz", "w:gz") as tf:
                _add_tar_bytes(tf, f"{norm}-{ver}/pyproject.toml", f'[project]\nname = "{name}"\nversion = "{sdist_ver}"\n'.encode())
                _add_tar_bytes(tf, f"{norm}-{ver}/PKG-INFO", f"Metadata-Version: 2.1\nName: {name}\nVersion: {sdist_ver}\n\n".encode())
            return subprocess.CompletedProcess(cmd, 0, stdout=f"built {key}\n", stderr="")

        if exe_name == "uv" and cmd[1] == "venv":
            venv_dir = Path(cmd[2])
            (venv_dir / "bin").mkdir(parents=True, exist_ok=True)
            (venv_dir / "bin" / "python").write_text("#!/bin/sh\n")
            return subprocess.CompletedProcess(cmd, 0, stdout="venv ready\n", stderr="")

        if exe_name == "uv" and cmd[1] == "pip":
            if self.fail_offline_only and "--offline" in cmd:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="offline resolution failed: temporalio")
            if self.always_fail_install:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="simulated pip failure")
            return subprocess.CompletedProcess(cmd, 0, stdout="installed\n", stderr="")

        assert cmd[0].startswith(str(self.work_dir)), f"unexpected non-work-dir command: {cmd}"
        assert cmd[1] in ("-c", "-m")
        assert Path(kwargs["cwd"]).resolve() == self.work_dir / "empty-cwd"
        self.child_env_checks += 1
        joined = " ".join(cmd)
        if self.fail_python_match and self.fail_python_match in joined:
            return subprocess.CompletedProcess(
                cmd, 1, stdout="", stderr="Traceback (most recent call last):\nAssertionError: simulated packaging bug\n"
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="SMOKE_OK\n", stderr="")


@pytest.fixture()
def artifact_fixture(tmp_path: Path):
    repo = (tmp_path / "repo").resolve()
    (repo / "factory").mkdir(parents=True)
    (repo / "pyproject.toml").write_text('[project]\nname = "alpha-wiki"\nversion = "0.9.5"\n')
    (repo / "factory" / "pyproject.toml").write_text('[project]\nname = "agent-factory"\nversion = "0.4.2"\n')
    work_dir = (tmp_path / "outside-work").resolve()
    fake = _FakeArtifactRunner(work_dir, "0.9.5", "0.4.2")
    return repo, work_dir, fake


def test_artifact_smoke_happy_path_offline(tmp_path: Path, artifact_fixture):
    repo, work_dir, fake = artifact_fixture
    receipt = run_artifact_smoke(repo, work_dir=work_dir, offline=True, runner=fake)

    assert receipt["schema"] == ARTIFACT_SMOKE_SCHEMA
    assert receipt["status"] == "PASS"
    assert receipt["plugin_version"] == "0.9.5"
    assert receipt["factory_version"] == "0.4.2"
    assert receipt["offline_requested"] is True
    assert receipt["offline_fallback_used"] is False
    assert receipt["offline_attempts"] == []
    assert receipt["not_run"] == ARTIFACT_NOT_RUN
    assert receipt["worktree_dirty"] is False
    assert isinstance(receipt["source_sha"], str)

    assert {a["kind"] for a in receipt["artifacts"]} == {
        "plugin_wheel", "plugin_sdist", "factory_wheel", "factory_sdist"
    }
    for entry in receipt["artifacts"]:
        assert set(entry) == {"kind", "filename", "sha256", "size_bytes"}
        assert "/" not in entry["filename"]
        matches = list(work_dir.glob(f"dist-*/{entry['filename']}"))
        assert len(matches) == 1
        data = matches[0].read_bytes()
        assert entry["sha256"] == hashlib.sha256(data).hexdigest()
        assert entry["size_bytes"] == len(data)

    assert all(c["status"] == "PASS" and c["exit_code"] == 0 for c in receipt["checks"])
    assert all(
        set(c) == {"name", "command", "exit_code", "status", "duration_seconds", "stdout_tail"}
        for c in receipt["checks"]
    )
    assert fake.child_env_checks == 5

    pip_cmds = [cmd for cmd, _ in fake.calls if Path(cmd[0]).name == "uv" and cmd[1] == "pip"]
    assert len(pip_cmds) == 3
    assert all("--offline" in cmd for cmd in pip_cmds)
    venv_install_args = [cmd[-1] for cmd in pip_cmds]
    assert venv_install_args[0].endswith(".whl") and "[harness]" not in venv_install_args[0]
    assert venv_install_args[1].endswith(".whl") and "[harness]" not in venv_install_args[1]
    assert venv_install_args[2].endswith(".whl[harness]")


def test_artifact_smoke_can_skip_factory_harness_extra(artifact_fixture):
    repo, work_dir, fake = artifact_fixture
    receipt = run_artifact_smoke(
        repo, work_dir=work_dir, include_factory_harness_extra=False, runner=fake
    )

    assert receipt["status"] == "PASS"
    assert receipt["include_factory_harness_extra"] is False
    assert not any(c["name"].startswith("venv-factory-harness") for c in receipt["checks"])
    assert fake.child_env_checks == 4


def test_artifact_smoke_expected_version_overrides_must_match_pyproject(artifact_fixture):
    repo, work_dir, fake = artifact_fixture
    mismatch = run_artifact_smoke(
        repo, work_dir=work_dir, expected_plugin_version="9.9.9", runner=fake
    )
    assert mismatch["status"] == "FAIL"
    by_name = {c["name"]: c for c in mismatch["checks"]}
    assert by_name["version-expectation-plugin"]["status"] == "FAIL"
    assert not any(Path(cmd[0]).name == "uv" and cmd[1] == "build" for cmd, _ in fake.calls)

    fake_ok = _FakeArtifactRunner(work_dir, "0.9.5", "0.4.2")
    matched = run_artifact_smoke(
        repo,
        work_dir=work_dir,
        expected_plugin_version="0.9.5",
        expected_factory_version="0.4.2",
        runner=fake_ok,
    )
    assert matched["status"] == "PASS"


def test_artifact_smoke_build_failure_marks_receipt_fail(artifact_fixture):
    repo, work_dir, fake = artifact_fixture
    fake.fail_build.add("factory")

    receipt = run_artifact_smoke(repo, work_dir=work_dir, runner=fake)

    assert receipt["status"] == "FAIL"
    by_name = {c["name"]: c for c in receipt["checks"]}
    assert by_name["build-factory"]["status"] == "FAIL"
    assert by_name["build-factory"]["exit_code"] == 2
    assert "simulated factory build failure" in by_name["build-factory"]["stdout_tail"]
    assert by_name["venv-factory-base-install-wheel"]["status"] == "FAIL"
    assert by_name["venv-plugin-import-and-version"]["status"] == "PASS"


@pytest.mark.parametrize(
    "mutator,failed_check",
    [
        (lambda f: f.omit_wheel.add("plugin"), "verify-artifacts-plugin"),
        (lambda f: f.corrupt_sdist.add("factory"), "verify-artifacts-factory"),
    ],
)
def test_artifact_smoke_missing_or_bad_artifact_marks_fail(artifact_fixture, mutator, failed_check):
    repo, work_dir, fake = artifact_fixture
    mutator(fake)

    receipt = run_artifact_smoke(repo, work_dir=work_dir, runner=fake)

    assert receipt["status"] == "FAIL"
    by_name = {c["name"]: c for c in receipt["checks"]}
    assert by_name[failed_check]["status"] == "FAIL"


def test_artifact_smoke_child_subprocess_nonzero_marks_fail(artifact_fixture):
    repo, work_dir, fake = artifact_fixture
    fake.fail_python_match = "agent_factory.client --help"

    receipt = run_artifact_smoke(repo, work_dir=work_dir, runner=fake)

    assert receipt["status"] == "FAIL"
    by_name = {c["name"]: c for c in receipt["checks"]}
    failed = by_name["venv-factory-base-client-help"]
    assert failed["status"] == "FAIL"
    assert failed["exit_code"] == 1
    assert "AssertionError: simulated packaging bug" in failed["stdout_tail"]


def test_artifact_smoke_offline_fallback_is_recorded_honestly(artifact_fixture):
    repo, work_dir, fake = artifact_fixture
    fake.fail_offline_only = True

    receipt = run_artifact_smoke(repo, work_dir=work_dir, offline=True, runner=fake)

    assert receipt["status"] == "PASS"
    assert receipt["offline_fallback_used"] is True
    # 2 builds + 3 installs attempted offline first and fell back online
    assert len(receipt["offline_attempts"]) == 5
    assert all(c["status"] == "PASS" for c in receipt["checks"])

    # online mode never passes --offline and never sets fallback
    fake_online = _FakeArtifactRunner(work_dir, "0.9.5", "0.4.2")
    fake_online.fail_offline_only = True
    online_receipt = run_artifact_smoke(repo, work_dir=work_dir, offline=False, runner=fake_online)
    assert online_receipt["status"] == "PASS"
    assert online_receipt["offline_requested"] is False
    assert online_receipt["offline_fallback_used"] is False


def test_artifact_smoke_persistent_install_failure_still_fails_after_fallback(artifact_fixture):
    repo, work_dir, fake = artifact_fixture
    fake.always_fail_install = True

    receipt = run_artifact_smoke(repo, work_dir=work_dir, offline=True, runner=fake)

    assert receipt["status"] == "FAIL"
    assert receipt["offline_fallback_used"] is True
    assert any(c["name"] == "venv-factory-base-install-wheel" and c["status"] == "FAIL" for c in receipt["checks"])


def test_artifact_smoke_rejects_bad_paths_and_missing_pyproject(tmp_path: Path):
    repo = tmp_path / "empty-repo"
    repo.mkdir()
    with pytest.raises(FileNotFoundError):
        run_artifact_smoke(repo, work_dir=tmp_path / "w")

    repo_with_pyproject = tmp_path / "repo"
    (repo_with_pyproject / "factory").mkdir(parents=True)
    (repo_with_pyproject / "pyproject.toml").write_text('[project]\nname = "alpha-wiki"\nversion = "1.0.0"\n')
    with pytest.raises(ValueError):
        run_artifact_smoke(repo_with_pyproject, work_dir=repo_with_pyproject / "build-work")


def test_artifacts_cli_exit_codes_and_flags(tmp_path: Path, monkeypatch):
    runner = CliRunner()

    # Real bad-input path: repo_root exists but has no pyproject.toml -> exit 2
    bad_repo = tmp_path / "bad-repo"
    bad_repo.mkdir()
    bad_input = runner.invoke(
        cli,
        ["artifacts", "--repo-root", str(bad_repo), "--work-dir", str(tmp_path / "w"), "--json-output", str(tmp_path / "o.json")],
    )
    assert bad_input.exit_code == 2

    # work-dir pointing to an existing file -> click validation exit 2
    file_path = tmp_path / "not-a-dir"
    file_path.write_text("x")
    bad_dir = runner.invoke(
        cli, ["artifacts", "--work-dir", str(file_path), "--json-output", str(tmp_path / "o2.json")]
    )
    assert bad_dir.exit_code == 2

    captured: dict = {}

    def fake_artifact(repo_root, **kwargs):
        captured["repo_root"] = repo_root
        captured.update(kwargs)
        return {"schema": ARTIFACT_SMOKE_SCHEMA, "status": "PASS", "checks": []}

    monkeypatch.setattr("tools.release_smoke.run_artifact_smoke", fake_artifact)
    out_json = tmp_path / "out" / "receipt.json"
    ok = runner.invoke(
        cli,
        [
            "artifacts",
            "--repo-root",
            str(ROOT),
            "--work-dir",
            str(tmp_path / "wd"),
            "--json-output",
            str(out_json),
            "--online",
            "--no-factory-harness-extra",
        ],
    )
    assert ok.exit_code == 0
    assert json.loads(out_json.read_text())["status"] == "PASS"
    assert captured["offline"] is False
    assert captured["include_factory_harness_extra"] is False

    def fake_fail(repo_root, **kwargs):
        return {"schema": ARTIFACT_SMOKE_SCHEMA, "status": "FAIL", "checks": []}

    monkeypatch.setattr("tools.release_smoke.run_artifact_smoke", fake_fail)
    fail = runner.invoke(
        cli, ["artifacts", "--work-dir", str(tmp_path / "wd"), "--json-output", str(out_json)]
    )
    assert fail.exit_code == 1
    assert json.loads(out_json.read_text())["status"] == "FAIL"
