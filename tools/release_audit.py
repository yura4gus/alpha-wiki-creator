"""Deterministic release-readiness audit for Alpha-Wiki."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path

import click


PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"

EXPECTED_COMMANDS = {
    "init", "doctor", "ingest", "query", "lint", "evolve",
    "status", "spawn-agent", "render", "review", "rollup", "audit-project",
    "orchestrate", "backlog", "handoff", "release-check",
}

EXPECTED_TOOLS = {
    "_agentops.py",
    "doctor.py",
    "ingest_pipeline.py",
    "init_audit.py",
    "project_audit.py",
    "security.py",
    "wiki_search.py",
    "lint.py",
    "status.py",
    "review.py",
    "rollup.py",
    "wiki_engine.py",
    "render_mermaid.py",
    "render_dot.py",
    "render_html.py",
    "release_smoke.py",
    "claims_check.py",
    "contracts_check.py",
    "contradiction_detector.py",
    "worktree_snapshot.py",
    "orchestrate.py",
    "backlog.py",
    "handoff.py",
    "release_check.py",
    "document_worker.py",
}

RELEASE_DOCS = {
    "README.md",
    "docs/final-release-hardening-plan.md",
    "docs/alpha-wiki-lifecycle-automation-audit-2026-05-01.md",
    "docs/platform-compatibility-matrix.md",
}

PACKAGING_DOCS = {
    "CHANGELOG.md",
    "docs/quickstart.md",
}


@dataclass(frozen=True)
class AuditFinding:
    gate: str
    status: str
    message: str
    action: str | None = None


def run_release_audit(root: Path) -> list[AuditFinding]:
    return [
        _surface_check(root),
        _tools_check(root),
        _docs_check(root),
        _packaging_check(root),
        _smoke_check(root),
        _version_check(root),
        _trust_check(root),
        _platform_check(root),
    ]


def release_audit_report(root: Path) -> str:
    findings = run_release_audit(root)
    verdict = "BLOCKED" if any(item.status == FAIL for item in findings) else "READY_WITH_WARNINGS"
    if all(item.status == PASS for item in findings):
        verdict = "READY"
    lines = [
        "# Alpha-Wiki Release Audit",
        "",
        f"- Verdict: {verdict}",
        f"- Pass: {sum(1 for item in findings if item.status == PASS)}",
        f"- Warn: {sum(1 for item in findings if item.status == WARN)}",
        f"- Fail: {sum(1 for item in findings if item.status == FAIL)}",
        "",
        "## Gates",
        "",
    ]
    for item in findings:
        lines.append(f"- {item.status} `{item.gate}`: {item.message}")
        if item.action:
            lines.append(f"  Action: {item.action}")
    return "\n".join(lines) + "\n"


def _surface_check(root: Path) -> AuditFinding:
    missing_skills = sorted(name for name in EXPECTED_COMMANDS if not (root / "skills" / name / "SKILL.md").exists())
    missing_commands = sorted(name for name in EXPECTED_COMMANDS if not (root / "commands" / f"{name}.md").exists())
    if missing_skills or missing_commands:
        return AuditFinding(
            "skill-command-surface",
            FAIL,
            f"missing skills={missing_skills} commands={missing_commands}",
            "Restore one skill and one command per Alpha-Wiki operation.",
        )
    return AuditFinding("skill-command-surface", PASS, f"{len(EXPECTED_COMMANDS)} skills and commands present")


def _tools_check(root: Path) -> AuditFinding:
    missing = sorted(name for name in EXPECTED_TOOLS if not (root / "tools" / name).exists())
    if missing:
        return AuditFinding("deterministic-tools", FAIL, f"missing tools: {', '.join(missing)}")
    return AuditFinding("deterministic-tools", PASS, f"{len(EXPECTED_TOOLS)} release-critical tools present")


def _docs_check(root: Path) -> AuditFinding:
    missing = sorted(path for path in RELEASE_DOCS if not (root / path).exists())
    if missing:
        return AuditFinding("release-docs", FAIL, f"missing docs: {', '.join(missing)}")
    return AuditFinding("release-docs", PASS, "core release docs and compatibility matrix exist")


def _packaging_check(root: Path) -> AuditFinding:
    missing = sorted(path for path in PACKAGING_DOCS if not (root / path).exists())
    if missing:
        return AuditFinding(
            "packaging",
            FAIL,
            f"missing packaging docs: {', '.join(missing)}",
            "Add quickstart and changelog before tagging a public release.",
        )
    return AuditFinding("packaging", PASS, "quickstart and changelog exist")


_SMOKE_VERSION_LINE = re.compile(r"(?m)^[ \t]*-[ \t]*Version:[ \t]*`?([0-9A-Za-z][0-9A-Za-z.+-]*)`?[ \t]*$")
_SMOKE_SHA_LINE = re.compile(r"(?m)^[ \t]*-[ \t]*Source SHA:[ \t]*`?([^\s`]+)`?[ \t]*$")


def _git_probe(root: Path, *args: str) -> int | None:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.returncode


def _smoke_check(root: Path) -> AuditFinding:
    smoke_docs = sorted((root / "docs").glob("release-smoke-*.md"))
    if not smoke_docs:
        return AuditFinding(
            "fresh-install-smoke",
            FAIL,
            "no release smoke evidence document found",
            "Run tools/release_smoke.py and record the result in docs/release-smoke-YYYY-MM-DD.md.",
        )
    latest = smoke_docs[-1]
    rel = latest.relative_to(root)
    text = latest.read_text()
    required = [
        "Smoke verdict: PASS",
        "Claude/Codex doctor",
        "Ingest/query/status/review",
        "Render exports",
    ]
    missing = [phrase for phrase in required if phrase not in text]
    if missing:
        return AuditFinding(
            "fresh-install-smoke",
            FAIL,
            f"{latest} is missing smoke evidence: {', '.join(missing)}",
            "Regenerate the smoke evidence from tools/release_smoke.py.",
        )

    project_version = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    versions = _SMOKE_VERSION_LINE.findall(text)
    if not versions:
        return AuditFinding(
            "fresh-install-smoke",
            FAIL,
            f"{rel} has no standalone '- Version: <version>' line (expected {project_version})",
            "Run tools/release_smoke.py on the release commit after version bump and write docs/release-smoke-YYYY-MM-DD.md.",
        )
    if any(found != project_version for found in versions):
        return AuditFinding(
            "fresh-install-smoke",
            FAIL,
            f"{rel} smoke Version mismatch: expected {project_version}, found {sorted(set(versions))}",
            "Regenerate smoke evidence with tools/release_smoke.py on the release commit after version bump.",
        )

    shas = _SMOKE_SHA_LINE.findall(text)
    if not shas or any(not re.fullmatch(r"[0-9a-f]{40}", sha) for sha in shas):
        return AuditFinding(
            "fresh-install-smoke",
            FAIL,
            f"{rel} missing or malformed '- Source SHA: <40hex>' line (found {shas})",
            "Run tools/release_smoke.py on the release commit so Source SHA is recorded, and commit the smoke doc.",
        )

    provenance = "format-only Source SHA check (provenance limitation: git work tree or git binary unavailable)"
    if (root / ".git").exists() and shutil.which("git") is not None and _git_probe(root, "rev-parse", "--git-dir") == 0:
        for sha in sorted(set(shas)):
            if _git_probe(root, "cat-file", "-e", f"{sha}^{{commit}}") != 0:
                return AuditFinding(
                    "fresh-install-smoke",
                    FAIL,
                    f"{rel} Source SHA {sha} is not an existing commit object in this repository",
                    "Regenerate smoke evidence from a real commit in this repository.",
                )
            if _git_probe(root, "merge-base", "--is-ancestor", sha, "HEAD") != 0:
                return AuditFinding(
                    "fresh-install-smoke",
                    FAIL,
                    f"{rel} Source SHA {sha} is not an ancestor of HEAD",
                    "Run tools/release_smoke.py on an ancestor of the release HEAD (not an unrelated commit).",
                )
        provenance = f"Source SHA {', '.join(sorted(set(shas)))} verified as commit object and ancestor of HEAD"

    return AuditFinding("fresh-install-smoke", PASS, f"recorded in {rel} (version {project_version}; {provenance})")


def _version_check(root: Path) -> AuditFinding:
    pyproject = tomllib.loads((root / "pyproject.toml").read_text())
    plugin = json.loads((root / ".claude-plugin" / "plugin.json").read_text())
    codex_plugin = json.loads((root / ".codex-plugin" / "plugin.json").read_text())
    marketplace = json.loads((root / ".claude-plugin" / "marketplace.json").read_text())

    project_version = pyproject["project"]["version"]
    plugin_version = plugin["version"]
    marketplace_version = marketplace.get("metadata", {}).get("version")
    listed = marketplace.get("plugins", [{}])[0]
    listed_version = listed.get("version")
    versions = {
        "pyproject": project_version,
        "plugin": plugin_version,
        "codex plugin": codex_plugin["version"],
        "marketplace": marketplace_version,
        "marketplace plugin": listed_version,
    }
    if len(set(versions.values())) != 1:
        return AuditFinding(
            "version-metadata",
            FAIL,
            f"version mismatch: {versions}",
            "Align pyproject, plugin.json, marketplace metadata, and marketplace plugin version.",
        )

    changelog = (root / "CHANGELOG.md").read_text() if (root / "CHANGELOG.md").exists() else ""
    if f"## [{project_version}]" not in changelog and f"## {project_version}" not in changelog:
        return AuditFinding(
            "version-metadata",
            FAIL,
            f"CHANGELOG.md has no entry for {project_version}",
            "Add a changelog section for the packaged version.",
        )

    description = listed.get("description", "")
    if "16 skills" not in description and "16 slash commands" not in description:
        return AuditFinding(
            "version-metadata",
            FAIL,
            "marketplace description does not mention the current 16-command surface",
            "Update marketplace metadata so users see the full command set.",
        )

    return AuditFinding("version-metadata", PASS, f"version {project_version} metadata and changelog are aligned")


def _trust_check(root: Path) -> AuditFinding:
    missing = [
        path for path in [
            "tools/claims_check.py",
            "tools/contracts_check.py",
            "tools/contradiction_detector.py",
        ]
        if not (root / path).exists()
    ]
    if missing:
        return AuditFinding(
            "trust-depth",
            WARN,
            f"deterministic sanity-check tools are missing: {', '.join(missing)}",
            "Keep release scoped as beta or implement claim/contract checks before v1.0.",
        )
    return AuditFinding(
        "trust-depth",
        PASS,
        "claim/contract/contradiction tools exist as deterministic sanity checks",
    )


def _platform_check(root: Path) -> AuditFinding:
    required = {
        "docs/codex-adapter.md",
        "scripts/install_codex.py",
        "scripts/bootstrap_cli.py",
        ".codex-plugin/plugin.json",
        "assets/agents-md.j2",
        "assets/codex-hooks/hooks.json.j2",
        "assets/codex-hooks/alpha_wiki_hook.py",
        "references/codex-subagent-orchestration.md",
        "docs/examples/codex-parallel-audit-prompt.md",
    }
    missing = sorted(path for path in required if not (root / path).exists())
    if missing:
        return AuditFinding("platform", FAIL, f"missing Codex integration files: {', '.join(missing)}")
    manifest = json.loads((root / ".codex-plugin" / "plugin.json").read_text())
    if manifest.get("name") != "alpha-wiki" or manifest.get("skills") != "./skills/":
        return AuditFinding("platform", FAIL, "Codex plugin manifest does not expose the Alpha-Wiki skill package")
    hooks = (root / "assets" / "codex-hooks" / "hooks.json.j2").read_text()
    if '"SubagentStart"' not in hooks:
        return AuditFinding("platform", FAIL, "Codex hook package does not inject the Alpha-Wiki subagent contract")
    return AuditFinding(
        "platform",
        PASS,
        "Claude and Codex plugin, instructions, native subagent hooks, installer, and docs are packaged",
    )


@click.command()
@click.option("--root", type=click.Path(path_type=Path, exists=True, file_okay=False), default=Path("."), show_default=True)
def cli(root: Path) -> None:
    report = release_audit_report(root)
    click.echo(report)
    if "Verdict: BLOCKED" in report:
        raise SystemExit(1)


if __name__ == "__main__":
    cli()
