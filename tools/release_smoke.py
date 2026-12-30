"""Fresh-project release smoke and clean-artifact package smoke for Alpha-Wiki."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable

import click

from scripts.bootstrap import bootstrap
from scripts.install_codex import install_codex
from scripts.interview import InterviewConfig
from tools.doctor import run_doctor
from tools.document_worker import check_document_governance, record_change
from tools.ingest_pipeline import ingest_files
from tools.render_dot import write_dot
from tools.render_html import render_html
from tools.render_mermaid import write_mermaid
from tools.review import review_report
from tools.status import status_report
from tools.wiki_search import search_wiki

LIFECYCLE_SMOKE_SCHEMA = "alphadev.release-lifecycle-smoke/1"
ARTIFACT_SMOKE_SCHEMA = "alphadev.package-artifact-smoke/1"
ARTIFACT_NOT_RUN = [
    "Railway deployment/runtime smoke",
    "live Temporal Cloud workflow execution",
    "paid model calls",
]
HARNESS_SDK_PIN_VERSION = "0.17.0"

_PLUGIN_VENV_SCRIPT = """
import importlib.metadata as md, sys
from pathlib import Path
expected, venv_root_s = sys.argv[1], sys.argv[2]
import tools.doctor, tools.lint, tools.status, tools.release_audit
venv_root = Path(venv_root_s).resolve()
actual = md.version("alpha-wiki")
assert actual == expected, f"alpha-wiki version {actual!r} != {expected!r}"
for m in (tools, tools.doctor, tools.lint, tools.status, tools.release_audit):
    p = Path(m.__file__).resolve()
    assert p.is_relative_to(venv_root), f"{m.__name__} loaded from {p} outside {venv_root}"
print(f"PLUGIN_VENV_OK alpha-wiki={actual} venv={venv_root}")
""".strip()

_FACTORY_BASE_SCRIPT = """
import importlib.metadata as md, importlib.util, sys
from pathlib import Path
expected, venv_root_s = sys.argv[1], sys.argv[2]
import agent_factory
import agent_factory.models, agent_factory.workflows, agent_factory.client, agent_factory.launcher
venv_root = Path(venv_root_s).resolve()
actual = md.version("agent-factory")
assert actual == expected, f"agent-factory version {actual!r} != {expected!r}"
assert importlib.util.find_spec("temporal_agent_kit") is None, "temporal_agent_kit present in base install"
for m in (agent_factory, agent_factory.models, agent_factory.workflows, agent_factory.client, agent_factory.launcher):
    p = Path(m.__file__).resolve()
    assert p.is_relative_to(venv_root), f"{m.__name__} loaded from {p} outside {venv_root}"
print(f"FACTORY_BASE_OK agent-factory={actual} temporal_agent_kit=absent venv={venv_root}")
""".strip()

_FACTORY_HARNESS_SCRIPT = """
import importlib.metadata as md, sys
from pathlib import Path
expected, venv_root_s = sys.argv[1], sys.argv[2]
import agent_factory.harness
import agent_factory.harness.tools as harness_tools
venv_root = Path(venv_root_s).resolve()
actual_f = md.version("agent-factory")
actual_tak = md.version("temporal-agent-kit")
assert actual_f == expected, f"agent-factory version {actual_f!r} != {expected!r}"
assert actual_tak == "0.17.0", f"temporal-agent-kit {actual_tak!r} != '0.17.0'"
assert Path(agent_factory.harness.__file__).resolve().is_relative_to(venv_root)
assert Path(harness_tools.__file__).resolve().is_relative_to(venv_root)
print(f"FACTORY_HARNESS_OK agent-factory={actual_f} temporal-agent-kit={actual_tak} venv={venv_root}")
""".strip()


@dataclass(frozen=True)
class SmokeResult:
    project_dir: Path
    codex_home: Path
    checks: list[tuple[str, str, str]]
    version: str = ""
    source_sha: str = ""
    worktree_dirty: bool | None = None
    observed_at: str = ""

    @property
    def passed(self) -> bool:
        return all(status == "PASS" for _, status, _ in self.checks)

    def to_markdown(self) -> str:
        dirty = "UNKNOWN" if self.worktree_dirty is None else ("true" if self.worktree_dirty else "false")
        lines = [
            "# Alpha-Wiki Release Smoke",
            "",
            f"- Date: {date.today().isoformat()}",
            f"- Version: `{self.version or 'UNKNOWN'}`",
            f"- Source SHA: `{self.source_sha or 'UNKNOWN'}`",
            f"- Worktree dirty: `{dirty}`",
            f"- Smoke verdict: {'PASS' if self.passed else 'FAIL'}",
            f"- Project: `{self.project_dir}`",
            f"- Codex home: `{self.codex_home}`",
            "",
            "## Checks",
            "",
        ]
        for name, status, message in self.checks:
            lines.append(f"- {status} `{name}`: {message}")
        return "\n".join(lines) + "\n"

    def to_receipt(self) -> dict:
        return {
            "schema": LIFECYCLE_SMOKE_SCHEMA,
            "version": self.version,
            "source_sha": self.source_sha,
            "worktree_dirty": self.worktree_dirty,
            "observed_at": self.observed_at or _utc_now_iso(),
            "status": "PASS" if self.passed else "FAIL",
            "checks": [
                {"name": name, "status": status, "message": message}
                for name, status, message in self.checks
            ],
        }


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _repo_version(repo_root: Path) -> str:
    try:
        data = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
        return str(data.get("project", {}).get("version") or "")
    except (OSError, tomllib.TOMLDecodeError):
        return ""


def _git_output(root: Path, *args: str) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def _repo_metadata(repo_root: Path) -> tuple[str, str, bool | None]:
    version = _repo_version(repo_root)
    sha_out = _git_output(repo_root, "rev-parse", "HEAD")
    source_sha = sha_out if sha_out and re.fullmatch(r"[0-9a-f]{40}", sha_out) else ""
    status_out = _git_output(repo_root, "status", "--porcelain")
    worktree_dirty = (bool(status_out) if status_out is not None else None)
    return version, source_sha, worktree_dirty


def run_release_smoke(base_dir: Path | None = None) -> SmokeResult:
    repo_root = Path(__file__).resolve().parents[1]
    version, source_sha, worktree_dirty = _repo_metadata(repo_root)
    observed_at = _utc_now_iso()

    if base_dir is None:
        temp = tempfile.TemporaryDirectory(prefix="alpha-wiki-release-smoke-")
        base = Path(temp.name)
    else:
        temp = None
        base = base_dir
        base.mkdir(parents=True, exist_ok=True)

    try:
        project = base / "project"
        codex_home = base / ".codex"
        codex_skills = base / ".agents" / "skills"
        codex_plugin = base / "plugins" / "alpha-wiki"
        codex_marketplace = base / ".agents" / "plugins" / "marketplace.json"
        checks: list[tuple[str, str, str]] = []

        cfg = InterviewConfig(
            project_name="alpha-wiki-release-smoke",
            project_description="Fresh install release smoke",
            wiki_dir="wiki",
            preset="software-project",
            overlay="none",
            custom_entity_types=None,
            i18n_languages=["en"],
            hooks="all",
            ci=True,
            schema_evolve_mode="gated",
        )
        bootstrap(target=project, config=cfg)
        _git(project, "init")
        _git(project, "config", "user.email", "alpha-wiki@example.test")
        _git(project, "config", "user.name", "Alpha Wiki")
        _git(project, "add", ".")
        _git(project, "commit", "-m", "bootstrap")
        install_codex(
            skills_target=codex_skills,
            plugin_dir=codex_plugin,
            marketplace_path=codex_marketplace,
            activate=False,
        )
        env_names = {
            "CODEX_HOME": str(codex_home),
            "ALPHA_WIKI_CODEX_SKILLS_DIR": str(codex_skills),
            "ALPHA_WIKI_CODEX_PLUGIN_DIR": str(codex_plugin),
            "ALPHA_WIKI_CODEX_MARKETPLACE": str(codex_marketplace),
        }
        old_env = {name: os.environ.get(name) for name in env_names}
        os.environ.update(env_names)
        try:
            doctor = run_doctor(project, platform="both", refresh=True)
        finally:
            for name, value in old_env.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
        _record(checks, "Claude/Codex doctor", not doctor.failures, f"{len(doctor.passes)} pass, {len(doctor.warnings)} warn, {len(doctor.failures)} fail")

        wiki = project / "wiki"
        _write_page(
            wiki / "modules" / "smoke-service.md",
            "title: Smoke Service\nslug: smoke-service\nstatus: stable\ndate_updated: 2026-05-05\nsource: [[release-smoke]]",
            "# Smoke Service\n",
        )
        _write_page(
            wiki / "modules" / "smoke-module.md",
            "title: Smoke Module\nslug: smoke-module\nstatus: stable\ndate_updated: 2026-05-05\nbelongs_to: [[smoke-service]]\nsource: [[release-smoke]]",
            "# Smoke Module\n",
        )
        _append_index_links(wiki, ["smoke-service", "smoke-module"])
        record_change(
            project,
            project / ".alpha-wiki" / "config.yaml",
            (
                wiki / "modules" / "smoke-service.md",
                wiki / "modules" / "smoke-module.md",
            ),
            "Register release smoke architecture fixtures",
            allow_new=True,
        )
        source = project / "raw" / "docs" / "release-smoke-prd.md"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text(
            "# Release Smoke PRD\n\n"
            "The release smoke verifies bootstrap, Codex adapter install, ingest, query, status, review, and render exports.\n"
        )
        ingest = ingest_files(wiki, [source], slot="specs", belongs_to="smoke-service")
        document_findings = check_document_governance(
            project,
            project / ".alpha-wiki" / "config.yaml",
        )
        hits = search_wiki(wiki, "release smoke", limit=3)
        status = status_report(wiki)
        review = review_report(wiki)
        _record(
            checks,
            "Ingest/query/status/review",
            bool(ingest) and bool(hits) and "Wiki Status Report" in status and "Wiki Review" in review,
            f"{len(ingest)} ingested page(s), {len(hits)} query hit(s)",
        )
        _record(
            checks,
            "Canonical document worker",
            not document_findings,
            "document edits and wiki/log.md are synchronized" if not document_findings else "; ".join(document_findings),
        )

        mermaid = write_mermaid(wiki)
        dot = write_dot(wiki)
        html = render_html(wiki)
        _record(
            checks,
            "Render exports",
            mermaid.exists() and dot.exists() and (html / "index.html").exists(),
            "Mermaid, DOT, and static HTML exports exist",
        )

        return SmokeResult(
            project_dir=project,
            codex_home=codex_home,
            checks=checks,
            version=version,
            source_sha=source_sha,
            worktree_dirty=worktree_dirty,
            observed_at=observed_at,
        )
    finally:
        if temp is not None:
            temp.cleanup()


def _record(checks: list[tuple[str, str, str]], name: str, passed: bool, message: str) -> None:
    checks.append((name, "PASS" if passed else "FAIL", message))


def _write_page(path: Path, frontmatter: str, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\n{frontmatter.strip()}\n---\n{body}")


def _append_index_links(wiki: Path, slugs: list[str]) -> None:
    index = wiki / "index.md"
    text = index.read_text() if index.exists() else "# Index\n"
    additions = [f"- [[{slug}]]" for slug in slugs if f"[[{slug}]]" not in text]
    if additions:
        index.write_text(text.rstrip() + "\n\n## Smoke Fixtures\n" + "\n".join(additions) + "\n")


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )


def _read_pyproject_version(pyproject_path: Path) -> str:
    if not pyproject_path.is_file():
        raise FileNotFoundError(f"missing pyproject.toml: {pyproject_path}")
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    version = data.get("project", {}).get("version")
    if not isinstance(version, str) or not version:
        raise ValueError(f"missing [project].version in {pyproject_path}")
    return version


def _clean_child_env(offline: bool) -> dict[str, str]:
    env = dict(os.environ)
    for key in ("PYTHONPATH", "VIRTUAL_ENV", "UV_PYTHON"):
        env.pop(key, None)
    if not offline:
        env.pop("UV_OFFLINE", None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _call_runner(
    runner: Callable,
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: float = 600.0,
) -> tuple[int, str, float]:
    started = time.monotonic()
    rc = 1
    out = ""
    err = ""
    try:
        proc = runner(
            [str(part) for part in cmd],
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        rc = int(proc.returncode)
        out = proc.stdout if isinstance(proc.stdout, str) else (proc.stdout or b"").decode("utf-8", "replace")
        err = proc.stderr if isinstance(proc.stderr, str) else (proc.stderr or b"").decode("utf-8", "replace")
    except subprocess.TimeoutExpired as exc:
        rc = 124
        err = f"command timed out after {timeout}s: {exc}"
    except OSError as exc:
        rc = 127
        err = f"failed to execute {cmd[0]}: {exc}"
    duration = round(time.monotonic() - started, 4)
    tail = out[-2000:]
    if rc != 0 and err:
        tail = (tail + "\n[stderr]\n" + err[-2000:]).strip()[-3000:]
    return rc, tail, duration


def _check_entry(
    name: str,
    cmd: list[str] | str,
    exit_code: int,
    passed: bool,
    duration_seconds: float,
    stdout_tail: str,
) -> dict:
    command_str = cmd if isinstance(cmd, str) else shlex.join(str(part) for part in cmd)
    return {
        "name": name,
        "command": command_str,
        "exit_code": int(exit_code),
        "status": "PASS" if passed else "FAIL",
        "duration_seconds": round(float(duration_seconds), 4),
        "stdout_tail": stdout_tail[-3000:],
    }


def _not_run_entry(name: str, reason: str) -> dict:
    return _check_entry(name, "NOT_RUN", -1, False, 0.0, f"NOT_RUN: {reason}")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_email_headers(text: str) -> dict[str, str]:
    headers: dict[str, str] = {}
    last_key: str | None = None
    for line in text.splitlines():
        if not line.strip():
            break
        if line[:1] in (" ", "\t") and last_key:
            headers[last_key] += " " + line.strip()
            continue
        if ":" in line:
            key, value = line.split(":", 1)
            last_key = key.strip().lower()
            headers[last_key] = value.strip()
    return headers


def _verify_wheel_metadata(wheel_path: Path, expected_name: str, expected_version: str) -> tuple[bool, str]:
    try:
        with zipfile.ZipFile(wheel_path) as zf:
            meta_names = [n for n in zf.namelist() if n.endswith(".dist-info/METADATA")]
            if len(meta_names) != 1:
                return False, f"{wheel_path.name}: expected 1 .dist-info/METADATA, found {meta_names}"
            raw = zf.read(meta_names[0]).decode("utf-8", errors="replace")
    except (OSError, zipfile.BadZipFile) as exc:
        return False, f"{wheel_path.name}: unreadable wheel zip: {exc}"
    headers = _parse_email_headers(raw)
    name = headers.get("name")
    version = headers.get("version")
    ok = name == expected_name and version == expected_version
    return ok, f"{wheel_path.name}: METADATA Name={name!r} Version={version!r} (expected {expected_name!r} {expected_version!r})"


def _verify_sdist_metadata(sdist_path: Path, expected_name: str, expected_version: str) -> tuple[bool, str]:
    pyproject_meta: list[tuple[object, object]] = []
    pkg_versions: list[object] = []
    try:
        with tarfile.open(sdist_path, "r:gz") as tf:
            for member in tf.getmembers():
                if not member.isfile() or member.name.count("/") != 1:
                    continue
                if member.name.endswith("/pyproject.toml"):
                    extracted = tf.extractfile(member)
                    if extracted is not None:
                        data = tomllib.loads(extracted.read().decode("utf-8"))
                        project = data.get("project", {})
                        pyproject_meta.append((project.get("name"), project.get("version")))
                elif member.name.endswith("/PKG-INFO"):
                    extracted = tf.extractfile(member)
                    if extracted is not None:
                        headers = _parse_email_headers(extracted.read().decode("utf-8", errors="replace"))
                        pkg_versions.append(headers.get("version"))
    except (OSError, tarfile.TarError, tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        return False, f"{sdist_path.name}: unreadable sdist tar.gz: {exc}"
    ok = (
        bool(pyproject_meta or pkg_versions)
        and all(name == expected_name and ver == expected_version for name, ver in pyproject_meta)
        and all(ver == expected_version for ver in pkg_versions)
    )
    return ok, (
        f"{sdist_path.name}: sdist pyproject={pyproject_meta!r} PKG-INFO versions={pkg_versions!r} "
        f"(expected {expected_name!r} {expected_version!r})"
    )


def _venv_python(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def run_artifact_smoke(
    repo_root: Path,
    *,
    work_dir: Path,
    expected_plugin_version: str | None = None,
    expected_factory_version: str | None = None,
    offline: bool = True,
    include_factory_harness_extra: bool = True,
    runner: Callable | None = None,
) -> dict:
    run_cmd = runner if runner is not None else subprocess.run
    repo_root = Path(repo_root).resolve()
    work_dir = Path(work_dir).resolve()
    if work_dir == repo_root or work_dir.is_relative_to(repo_root):
        raise ValueError(f"work_dir must be outside repo_root (got {work_dir} under {repo_root})")

    plugin_version = _read_pyproject_version(repo_root / "pyproject.toml")
    factory_version = _read_pyproject_version(repo_root / "factory" / "pyproject.toml")
    _repo_ver, source_sha, worktree_dirty = _repo_metadata(repo_root)

    checks: list[dict] = []
    artifacts: list[dict] = []
    artifact_paths: list[Path] = []
    artifact_digests_ok = True
    offline_attempts: list[dict] = []
    offline_fallback_used = False

    checks.append(_check_entry(
        "version-expectation-plugin",
        f"pyproject.toml [project].version ({plugin_version}) == expected_plugin_version ({expected_plugin_version or plugin_version})",
        0 if (expected_plugin_version is None or expected_plugin_version == plugin_version) else 1,
        expected_plugin_version is None or expected_plugin_version == plugin_version,
        0.0,
        f"pyproject plugin version={plugin_version}, override={expected_plugin_version!r}",
    ))
    checks.append(_check_entry(
        "version-expectation-factory",
        f"factory/pyproject.toml [project].version ({factory_version}) == expected_factory_version ({expected_factory_version or factory_version})",
        0 if (expected_factory_version is None or expected_factory_version == factory_version) else 1,
        expected_factory_version is None or expected_factory_version == factory_version,
        0.0,
        f"pyproject factory version={factory_version}, override={expected_factory_version!r}",
    ))
    if checks[0]["status"] != "PASS" or checks[1]["status"] != "PASS":
        return {
            "schema": ARTIFACT_SMOKE_SCHEMA,
            "repo_root": str(repo_root),
            "work_dir": str(work_dir),
            "source_sha": source_sha or "UNKNOWN",
            "worktree_dirty": bool(worktree_dirty),
            "plugin_version": plugin_version,
            "factory_version": factory_version,
            "offline_requested": bool(offline),
            "offline_fallback_used": False,
            "include_factory_harness_extra": bool(include_factory_harness_extra),
            "python_executable": sys.executable,
            "artifacts": artifacts,
            "checks": checks,
            "status": "FAIL",
            "not_run": list(ARTIFACT_NOT_RUN),
        }

    work_dir.mkdir(parents=True, exist_ok=True)
    env_online = _clean_child_env(offline=False)
    env_offline = _clean_child_env(offline=True)

    def run_logged(name: str, cmd: list[str], *, cwd: Path, allow_fallback: bool = False) -> bool:
        nonlocal offline_fallback_used
        if allow_fallback and offline:
            offline_cmd = [*cmd[:-1], "--offline", cmd[-1]]
            rc, tail, dur = _call_runner(run_cmd, offline_cmd, cwd=cwd, env=env_offline)
            if rc == 0:
                checks.append(_check_entry(name, offline_cmd, rc, True, dur, tail))
                return True
            offline_attempts.append(_check_entry(f"{name}-offline-attempt", offline_cmd, rc, False, dur, tail))
            rc2, tail2, dur2 = _call_runner(run_cmd, cmd, cwd=cwd, env=env_online)
            offline_fallback_used = True
            combined = f"[offline attempt failed rc={rc}; online fallback used] {tail2}"[-3000:]
            checks.append(_check_entry(name, cmd, rc2, rc2 == 0, round(dur + dur2, 4), combined))
            return rc2 == 0
        rc, tail, dur = _call_runner(run_cmd, cmd, cwd=cwd, env=env_online)
        checks.append(_check_entry(name, cmd, rc, rc == 0, dur, tail))
        return rc == 0

    def run_if(name: str, prereq_ok: bool, cmd: list[str], *, cwd: Path, allow_fallback: bool = False) -> bool:
        if not prereq_ok:
            checks.append(_not_run_entry(name, "prerequisite failed"))
            return False
        return run_logged(name, cmd, cwd=cwd, allow_fallback=allow_fallback)

    def check_artifacts(
        name: str,
        prereq_ok: bool,
        dist_dir: Path,
        expected_name: str,
        expected_version: str,
        wheel_kind: str,
        sdist_kind: str,
    ) -> tuple[bool, Path | None]:
        if not prereq_ok:
            checks.append(_not_run_entry(name, "build failed"))
            return False, None
        wheels = sorted(dist_dir.glob("*.whl"))
        sdists = sorted(dist_dir.glob("*.tar.gz"))
        detail_lines: list[str] = []
        ok = len(wheels) == 1 and len(sdists) == 1
        if not ok:
            detail_lines.append(f"expected 1 wheel and 1 .tar.gz in {dist_dir}, found wheels={[w.name for w in wheels]} sdists={[s.name for s in sdists]}")
        local_artifacts: list[dict] = []
        local_paths: list[Path] = []
        if len(wheels) == 1:
            w = wheels[0]
            local_artifacts.append({"kind": wheel_kind, "filename": w.name, "sha256": _sha256_file(w), "size_bytes": w.stat().st_size})
            local_paths.append(w)
            w_ok, w_msg = _verify_wheel_metadata(w, expected_name, expected_version)
            ok = ok and w_ok and w.stat().st_size > 0
            detail_lines.append(w_msg)
        if len(sdists) == 1:
            s = sdists[0]
            local_artifacts.append({"kind": sdist_kind, "filename": s.name, "sha256": _sha256_file(s), "size_bytes": s.stat().st_size})
            local_paths.append(s)
            s_ok, s_msg = _verify_sdist_metadata(s, expected_name, expected_version)
            ok = ok and s_ok and s.stat().st_size > 0
            detail_lines.append(s_msg)
        checks.append(_check_entry(name, f"sha256+metadata verification in {dist_dir}", 0 if ok else 1, ok, 0.0, "\n".join(detail_lines)))
        artifacts.extend(local_artifacts)
        artifact_paths.extend(local_paths)
        return ok, (wheels[0] if ok and len(wheels) == 1 else None)

    uv_bin = shutil.which("uv") or "uv"
    plugin_dist = work_dir / "dist-plugin"
    factory_dist = work_dir / "dist-factory"
    for sub in (plugin_dist, factory_dist, work_dir / "venv-plugin", work_dir / "venv-factory-base", work_dir / "venv-factory-harness"):
        if sub.exists():
            shutil.rmtree(sub)
        sub.mkdir(parents=True, exist_ok=True)
    empty_cwd = work_dir / "empty-cwd"
    empty_cwd.mkdir(parents=True, exist_ok=True)

    plugin_built = run_logged(
        "build-plugin",
        [uv_bin, "build", "--wheel", "--sdist", "--out-dir", str(plugin_dist), str(repo_root)],
        cwd=work_dir,
        allow_fallback=True,
    )
    factory_built = run_logged(
        "build-factory",
        [uv_bin, "build", "--wheel", "--sdist", "--out-dir", str(factory_dist), str(repo_root / "factory")],
        cwd=work_dir,
        allow_fallback=True,
    )

    plugin_artifacts_ok, plugin_wheel = check_artifacts(
        "verify-artifacts-plugin", plugin_built, plugin_dist, "alpha-wiki", plugin_version, "plugin_wheel", "plugin_sdist"
    )
    factory_artifacts_ok, factory_wheel = check_artifacts(
        "verify-artifacts-factory", factory_built, factory_dist, "agent-factory", factory_version, "factory_wheel", "factory_sdist"
    )

    # Clean venv 1: alpha-wiki wheel only
    venv1 = work_dir / "venv-plugin"
    venv1_py = _venv_python(venv1)
    v1_created = run_if("venv-plugin-create", plugin_artifacts_ok, [uv_bin, "venv", str(venv1), "--python", sys.executable], cwd=work_dir)
    v1_installed = run_if(
        "venv-plugin-install-wheel",
        v1_created and plugin_wheel is not None,
        [uv_bin, "pip", "install", "--python", str(venv1_py), str(plugin_wheel)] if plugin_wheel else [],
        cwd=work_dir,
        allow_fallback=True,
    )
    run_if(
        "venv-plugin-import-and-version",
        v1_installed,
        [str(venv1_py), "-c", _PLUGIN_VENV_SCRIPT, plugin_version, str(venv1)],
        cwd=empty_cwd,
    )

    # Clean venv 2: agent-factory base wheel only (no harness extra)
    venv2 = work_dir / "venv-factory-base"
    venv2_py = _venv_python(venv2)
    v2_created = run_if("venv-factory-base-create", factory_artifacts_ok, [uv_bin, "venv", str(venv2), "--python", sys.executable], cwd=work_dir)
    v2_installed = run_if(
        "venv-factory-base-install-wheel",
        v2_created and factory_wheel is not None,
        [uv_bin, "pip", "install", "--python", str(venv2_py), str(factory_wheel)] if factory_wheel else [],
        cwd=work_dir,
        allow_fallback=True,
    )
    run_if(
        "venv-factory-base-import-and-version",
        v2_installed,
        [str(venv2_py), "-c", _FACTORY_BASE_SCRIPT, factory_version, str(venv2)],
        cwd=empty_cwd,
    )
    run_if(
        "venv-factory-base-client-help",
        v2_installed,
        [str(venv2_py), "-m", "agent_factory.client", "--help"],
        cwd=empty_cwd,
    )
    run_if(
        "venv-factory-base-launcher-help",
        v2_installed,
        [str(venv2_py), "-m", "agent_factory.launcher", "--help"],
        cwd=empty_cwd,
    )

    # Clean venv 3: optional agent-factory[harness] wheel extra
    if include_factory_harness_extra:
        venv3 = work_dir / "venv-factory-harness"
        venv3_py = _venv_python(venv3)
        v3_created = run_if("venv-factory-harness-create", factory_artifacts_ok, [uv_bin, "venv", str(venv3), "--python", sys.executable], cwd=work_dir)
        harness_spec = f"{factory_wheel}[harness]" if factory_wheel is not None else ""
        v3_installed = run_if(
            "venv-factory-harness-install-wheel-extra",
            v3_created and factory_wheel is not None,
            [uv_bin, "pip", "install", "--python", str(venv3_py), harness_spec],
            cwd=work_dir,
            allow_fallback=True,
        )
        run_if(
            "venv-factory-harness-import-and-version",
            v3_installed,
            [str(venv3_py), "-c", _FACTORY_HARNESS_SCRIPT, factory_version, str(venv3)],
            cwd=empty_cwd,
        )

    # Confirm recorded artifact digests still match actual file bytes on disk.
    for item, artifact_path in zip(artifacts, artifact_paths):
        if not artifact_path.is_file() or _sha256_file(artifact_path) != item["sha256"] or artifact_path.stat().st_size != item["size_bytes"]:
            artifact_digests_ok = False
    if len(artifacts) != 4:
        artifact_digests_ok = False

    status = "PASS" if (all(c["status"] == "PASS" for c in checks) and artifact_digests_ok) else "FAIL"
    receipt = {
        "schema": ARTIFACT_SMOKE_SCHEMA,
        "repo_root": str(repo_root),
        "work_dir": str(work_dir),
        "source_sha": source_sha or "UNKNOWN",
        "worktree_dirty": bool(worktree_dirty),
        "plugin_version": plugin_version,
        "factory_version": factory_version,
        "offline_requested": bool(offline),
        "offline_fallback_used": bool(offline_fallback_used),
        "include_factory_harness_extra": bool(include_factory_harness_extra),
        "python_executable": sys.executable,
        "artifacts": artifacts,
        "checks": checks,
        "status": status,
        "not_run": list(ARTIFACT_NOT_RUN),
        "offline_attempts": offline_attempts,
    }
    return receipt


@click.group(invoke_without_command=True)
@click.option("--base-dir", type=click.Path(path_type=Path, file_okay=False), help="Optional directory for smoke artifacts.")
@click.option("--output-md", type=click.Path(path_type=Path, dir_okay=False), default=None, help="Also write lifecycle smoke markdown to this path.")
@click.option("--json-output", type=click.Path(path_type=Path, dir_okay=False), default=None, help="Also write lifecycle smoke JSON receipt to this path.")
@click.option("--strict-clean-source", is_flag=True, default=False, help="Fail with non-zero exit code when the source worktree is dirty.")
@click.pass_context
def cli(
    ctx: click.Context,
    base_dir: Path | None,
    output_md: Path | None,
    json_output: Path | None,
    strict_clean_source: bool,
) -> None:
    if ctx.invoked_subcommand is not None:
        return
    result = run_release_smoke(base_dir=base_dir)
    markdown = result.to_markdown()
    click.echo(markdown)
    if output_md is not None:
        output_md.parent.mkdir(parents=True, exist_ok=True)
        output_md.write_text(markdown, encoding="utf-8")
    if json_output is not None:
        json_output.parent.mkdir(parents=True, exist_ok=True)
        json_output.write_text(json.dumps(result.to_receipt(), indent=2) + "\n", encoding="utf-8")
    dirty_failed = strict_clean_source and result.worktree_dirty is True
    if not result.passed or dirty_failed:
        if dirty_failed:
            click.echo("Strict clean source check failed: worktree_dirty is true.", err=True)
        raise SystemExit(1)


@cli.command("artifacts")
@click.option("--repo-root", type=click.Path(path_type=Path, exists=True, file_okay=False), default=None, help="Repository root (defaults to running tools package root).")
@click.option("--work-dir", type=click.Path(path_type=Path, file_okay=False), required=True, help="Directory outside the repo for builds and clean venvs.")
@click.option("--json-output", type=click.Path(path_type=Path, dir_okay=False), required=True, help="Path for machine-readable JSON receipt.")
@click.option("--offline/--online", default=True, show_default=True, help="Pass --offline to uv build/install (one online fallback per failed offline step is recorded in receipt).")
@click.option("--no-factory-harness-extra", is_flag=True, default=False, help="Skip clean venv smoke for agent-factory[harness] extra.")
@click.option("--expected-plugin-version", default=None, help="Expected alpha-wiki version (must match pyproject.toml if set).")
@click.option("--expected-factory-version", default=None, help="Expected agent-factory version (must match factory/pyproject.toml if set).")
def artifacts_cli(
    repo_root: Path | None,
    work_dir: Path,
    json_output: Path,
    offline: bool,
    no_factory_harness_extra: bool,
    expected_plugin_version: str | None,
    expected_factory_version: str | None,
) -> None:
    root = repo_root if repo_root is not None else Path(__file__).resolve().parents[1]
    try:
        receipt = run_artifact_smoke(
            root,
            work_dir=work_dir,
            expected_plugin_version=expected_plugin_version,
            expected_factory_version=expected_factory_version,
            offline=offline,
            include_factory_harness_extra=not no_factory_harness_extra,
        )
        json_output.parent.mkdir(parents=True, exist_ok=True)
        json_output.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError, ValueError, tomllib.TOMLDecodeError) as exc:
        raise click.UsageError(str(exc)) from exc
    except OSError as exc:
        raise click.UsageError(f"cannot write artifact smoke outputs: {exc}") from exc
    click.echo(json.dumps({"status": receipt["status"], "json_output": str(json_output), "checks_failed": sum(1 for c in receipt["checks"] if c["status"] != "PASS")}))
    if receipt["status"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    cli()
