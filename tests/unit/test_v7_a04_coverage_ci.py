"""V7-A04 workflow/wrapper structural and local-entrypoint tests.

These tests are read-only with respect to the repository under test. The
wrapper evaluation tests use temporary git repositories and temporary
evidence/ledger directories; they do not run the full test suite, touch the
network, install packages or deploy anything.
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import yaml
except Exception:  # pragma: no cover - PyYAML is a project dependency
    yaml = None

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "governance.yml"
PLUGIN_CI = ROOT / ".github" / "workflows" / "plugin-ci.yml"
PAGES = ROOT / ".github" / "workflows" / "pages.yml"
WRAPPER = ROOT / "scripts" / "run_governance_local.sh"
POLICY = ROOT / "quality" / "coverage-policy.json"
README = ROOT / "ci" / "README.md"
DOC = ROOT / "docs" / "architecture" / "V7-A04-COVERAGE-CI.md"
BASE_SHA = "9e16934e7352be05a6cbf9a85d24c055b5b79e87"

GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
}


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env={
            **GIT_ENV,
            "GIT_AUTHOR_NAME": "V7 A04 Test",
            "GIT_AUTHOR_EMAIL": "v7-a04@example.invalid",
            "GIT_COMMITTER_NAME": "V7 A04 Test",
            "GIT_COMMITTER_EMAIL": "v7-a04@example.invalid",
        },
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc.stdout.strip()


def _init_repo(repo: Path, files: dict[str, str]) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "V7 A04 Test")
    _git(repo, "config", "user.email", "v7-a04@example.invalid")
    _git(repo, "config", "commit.gpgsign", "false")
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "fixture baseline")
    return _git(repo, "rev-parse", "HEAD")


def _load_workflow() -> dict:
    assert yaml is not None
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _triggers(data: dict) -> dict:
    if "on" in data:
        return data["on"]
    return data[True]


def _job_runs(job: dict) -> str:
    return "\n".join(str(step.get("run", "")) for step in job.get("steps", []))


class WorkflowStructureTests(unittest.TestCase):
    def test_workflow_yaml_jobs_triggers_and_permissions(self) -> None:
        data = _load_workflow()
        triggers = _triggers(data)
        self.assertEqual(
            set(triggers),
            {"pull_request", "push", "schedule", "workflow_dispatch"},
        )
        self.assertEqual(triggers["push"]["branches"], ["main"])
        self.assertEqual(triggers["push"]["tags"], ["alphadev-release-*"])
        self.assertNotIn("v*", triggers["push"]["tags"])
        self.assertEqual(triggers["schedule"][0]["cron"], "0 3 * * 1")
        self.assertEqual(data["permissions"], {"contents": "read"})
        self.assertIn("concurrency", data)
        self.assertEqual(data["env"]["PYTHONDONTWRITEBYTECODE"], "1")

        jobs = data["jobs"]
        self.assertEqual(
            set(jobs),
            {
                "collect-evidence",
                "governance-fast-mr",
                "governance-full-qa",
                "governance-release",
            },
        )
        self.assertEqual(jobs["governance-fast-mr"]["needs"], "collect-evidence")
        self.assertEqual(jobs["governance-full-qa"]["needs"], "collect-evidence")
        self.assertEqual(
            jobs["governance-release"]["needs"],
            ["collect-evidence", "governance-full-qa"],
        )
        self.assertIn("pull_request", jobs["governance-fast-mr"]["if"])
        self.assertIn("pull_request", jobs["governance-full-qa"]["if"])
        self.assertIn("startsWith(github.ref, 'refs/tags/alphadev-release-')", jobs["governance-release"]["if"])
        self.assertNotIn("startsWith(github.ref, 'refs/tags/v')", jobs["governance-release"]["if"])
        self.assertIn("always()", jobs["governance-release"]["if"])
        for job in jobs.values():
            self.assertEqual(job["runs-on"], "ubuntu-latest")
            self.assertIn("timeout-minutes", job)
            self.assertNotIn("environment", job)
            self.assertNotIn("services", job)

    def test_no_deploy_secret_or_network_surface(self) -> None:
        data = _load_workflow()
        text = WORKFLOW.read_text(encoding="utf-8")
        non_comment = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
        self.assertNotIn("secrets.", text)
        self.assertNotRegex(text, r"(?m)^\s*environment:\s*")
        self.assertNotRegex(text, r"(?m)^\s*services:\s*")
        self.assertNotRegex(non_comment, r"(?i)(curl\s|wget\s|https?://|git\s+push|kubectl\s|docker\s+push|ssh\s)")
        for job_id, job in data["jobs"].items():
            self.assertNotIn("deploy", job_id)
            self.assertNotIn("deploy", str(job.get("name", "")).lower())
        uses = [
            step.get("uses")
            for job in data["jobs"].values()
            for step in job.get("steps", [])
            if step.get("uses")
        ]
        self.assertTrue(set(uses))
        for action in uses:
            self.assertRegex(
                action,
                r"^actions/(checkout@v4|setup-python@v5|upload-artifact@v4|download-artifact@v4)$",
            )
        checkout_steps = [
            step
            for job in data["jobs"].values()
            for step in job.get("steps", [])
            if str(step.get("uses", "")).startswith("actions/checkout")
        ]
        self.assertGreaterEqual(len(checkout_steps), 4)
        for step in checkout_steps:
            self.assertIs(step.get("with", {}).get("persist-credentials"), False)

    def test_workflow_invokes_real_commands_and_profiles(self) -> None:
        data = _load_workflow()
        jobs = data["jobs"]
        collect = _job_runs(jobs["collect-evidence"])
        for required in (
            "uv sync --dev --locked",
            "python -m coverage run --branch --source=tools,scripts --omit='tests/*' -m pytest -q",
            "python -m coverage combine",
            "python -m coverage json",
            "COVERAGE_PROCESS_START",
            "sitecustomize.py",
            "coverage.process_startup()",
            "parallel = True",
            "relative_files = True",
            "coverage_subprocess_plugin",
            "trap cleanup_cov_tmp EXIT",
            "python -m tools.coverage_governance",
            '--source-sha "$CANDIDATE_SHA"',
            "python -m tools.canon_registry",
            "python -m tools.module_architecture check",
            "python -m tools.architecture_governance",
            "python -m tools.data_boundaries validate",
            "targeted-tests.json",
            "test-exit-code.txt",
        ):
            self.assertIn(required, collect, required)
        self.assertNotIn("TODO", collect)
        self.assertNotIn("FIXME", collect)

        fast = _job_runs(jobs["governance-fast-mr"])
        for required in (
            "python3 -m tools.ci_governance evaluate",
            "--profile fast-mr",
            "--baseline-sha \"$BASELINE_SHA\"",
            "--candidate-sha \"$CANDIDATE_SHA\"",
            "--evidence \"$EVIDENCE_DIR\"",
            "--output governance-ledgers/fast-mr-ledger.json",
            "test-exit-code.txt",
        ):
            self.assertIn(required, fast, required)

        full = _job_runs(jobs["governance-full-qa"])
        for required in (
            "python3 -m tools.ci_governance evaluate",
            "--profile full-qa",
            "--candidate-sha \"$CANDIDATE_SHA\"",
            "--evidence \"$EVIDENCE_DIR\"",
            "--output governance-ledgers/full-qa-ledger.json",
            "test-exit-code.txt",
        ):
            self.assertIn(required, full, required)

        release = _job_runs(jobs["governance-release"])
        for required in (
            "python3 -m tools.ci_governance evaluate",
            "--profile release",
            "--candidate-sha \"$CANDIDATE_SHA\"",
            "--evidence \"$EVIDENCE_DIR\"",
            "--prior-ledger",
            "--output governance-ledgers/release-ledger.json",
            "test-exit-code.txt",
        ):
            self.assertIn(required, release, required)

        # Every referenced Python tool module exists and answers --help.
        for module in (
            "coverage_governance",
            "canon_registry",
            "module_architecture",
            "architecture_governance",
            "data_boundaries",
            "ci_governance",
            "release_evidence",
        ):
            self.assertTrue((ROOT / "tools" / f"{module}.py").is_file(), module)
            proc = subprocess.run(
                [sys.executable, "-m", f"tools.{module}", "--help"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, (module, proc.stderr))

    def test_run_blocks_bash_syntax_and_embedded_python_parse(self) -> None:
        data = _load_workflow()
        blocks: list[tuple[str, str]] = []
        for job_id, job in data["jobs"].items():
            for index, step in enumerate(job.get("steps", [])):
                if step.get("run"):
                    blocks.append((f"{job_id}:{index}", str(step["run"])))
        self.assertEqual(len(blocks), 5)
        for name, block in blocks:
            proc = subprocess.run(
                ["bash", "-n"],
                input=block,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, f"{name}: {proc.stderr}")

        collect = _job_runs(data["jobs"]["collect-evidence"])
        match = re.search(r"<<'PY'\n(.*?)\nPY\n", collect, flags=re.DOTALL)
        self.assertIsNotNone(match)
        ast.parse(match.group(1))

    def test_existing_workflows_and_policy_preserved(self) -> None:
        plugin = PLUGIN_CI.read_text(encoding="utf-8")
        pages = PAGES.read_text(encoding="utf-8")
        self.assertIn("name: plugin-ci", plugin)
        for job in ("test:", "openflowkit:", "factory:"):
            self.assertIn(job, plugin)
        self.assertNotIn("tools.ci_governance", plugin)
        self.assertNotIn("tools.ci_governance", pages)
        self.assertNotIn("plugin-ci.yml", WORKFLOW.read_text(encoding="utf-8"))
        self.assertNotIn("pages.yml", WORKFLOW.read_text(encoding="utf-8"))

        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        self.assertEqual(policy["thresholds"]["line_minimum"], 80)
        self.assertEqual(policy["thresholds"]["branch_minimum"], 75)
        self.assertEqual(policy["thresholds"]["changed_lines_minimum"], 90)
        self.assertFalse(policy["thresholds"]["regression_allowed"])
        self.assertEqual(policy["critical"]["thresholds"]["line_minimum"], 90)
        self.assertEqual(policy["critical"]["thresholds"]["branch_minimum"], 85)
        self.assertEqual(policy["critical"]["thresholds"]["changed_lines_minimum"], 95)
        self.assertEqual(policy["exclusions"]["allowed_patterns"], [])
        self.assertEqual(policy["exclusions"]["approved"], [])

    def test_readme_documents_workflow_wrapper_and_honest_scope(self) -> None:
        text = README.read_text(encoding="utf-8")
        for required in (
            ".github/workflows/governance.yml",
            "scripts/run_governance_local.sh",
            "collect-evidence",
            "governance-fast-mr",
            "governance-full-qa",
            "governance-release",
            "--policy quality/coverage-policy.json",
            "NOT_RUN",
            "hosted",
        ):
            self.assertIn(required, text, required)


class SubprocessCoverageIntegrationTests(unittest.TestCase):
    REQUIRED_MARKERS = (
        "COVERAGE_PROCESS_START",
        "sitecustomize.py",
        "coverage.process_startup()",
        "parallel = True",
        "relative_files = True",
        "coverage combine",
        "coverage_subprocess_plugin",
        "trap cleanup_cov_tmp EXIT",
    )

    def test_workflow_and_wrapper_share_subprocess_coverage_contract(self) -> None:
        workflow = WORKFLOW.read_text(encoding="utf-8")
        wrapper = WRAPPER.read_text(encoding="utf-8")
        for label, text in (("workflow", workflow), ("wrapper", wrapper)):
            for marker in self.REQUIRED_MARKERS:
                self.assertIn(marker, text, f"{label} missing {marker}")
            self.assertIn(
                'rm -f "$EVIDENCE_DIR/.coverage" "$EVIDENCE_DIR"/.coverage.*',
                text,
                f"{label} must remove stale coverage data before collection",
            )
            self.assertIn("branch = True", text, f"{label} must keep branch coverage")
            self.assertRegex(
                text,
                r"source =\s*\n\s*tools\s*\n\s*scripts",
                f"{label} must keep source identity",
            )
            self.assertRegex(
                text,
                r"omit =\s*\n\s*tests/\*",
                f"{label} must keep test omission",
            )

    def test_real_cli_subprocess_coverage_merges_with_relative_paths(self) -> None:
        wrapper_text = WRAPPER.read_text(encoding="utf-8")
        match = re.search(
            r"cat > \"\$COV_TMP/plugin/coverage_subprocess_plugin\.py\" <<'PY'\n(.*?)\nPY\n",
            wrapper_text,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(match, "wrapper subprocess coverage plugin missing")
        plugin_source = match.group(1)

        with tempfile.TemporaryDirectory(prefix="ad03d-subprocess-coverage-") as tmp:
            root = Path(tmp)
            hook_dir = root / "hook"
            plugin_dir = root / "plugin"
            data_dir = root / "data"
            hook_dir.mkdir()
            plugin_dir.mkdir()
            data_dir.mkdir()
            (hook_dir / "sitecustomize.py").write_text(
                "import coverage\ncoverage.process_startup()\n",
                encoding="utf-8",
            )
            (plugin_dir / "coverage_subprocess_plugin.py").write_text(
                plugin_source + "\n",
                encoding="utf-8",
            )
            data_file = data_dir / ".coverage"
            rcfile = root / "coveragerc"
            rcfile.write_text(
                "\n".join(
                    [
                        "[run]",
                        "branch = True",
                        "source =",
                        "    tools",
                        "    scripts",
                        "omit =",
                        "    tests/*",
                        "parallel = True",
                        "relative_files = True",
                        f"data_file = {data_file}",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            ignored = {
                "COVERAGE_PROCESS_START",
                "COVERAGE_RCFILE",
                "COVERAGE_FILE",
                "COVERAGE_SUBPROCESS_RC",
                "COVERAGE_SUBPROCESS_HOOK",
                "COVERAGE_CORE",
                "COV_CORE_CONFIG",
                "COV_CORE_DATAFILE",
                "COV_CORE_SOURCE",
                "COV_CORE_BRANCH",
                "COV_CORE_CONTEXT",
            }
            env = {
                key: value
                for key, value in os.environ.items()
                if key not in ignored and key != "PYTHONPATH"
            }
            env.update(
                {
                    "TZ": "UTC",
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "COVERAGE_FILE": str(data_file),
                    "COVERAGE_RCFILE": str(rcfile),
                    "COVERAGE_SUBPROCESS_RC": str(rcfile),
                    "COVERAGE_SUBPROCESS_HOOK": str(hook_dir),
                    "PYTHONPATH": f"{plugin_dir}:{ROOT}",
                }
            )
            node = (
                "tests/unit/test_tool_decisions.py::ToolDecisionCliTests::"
                "test_validate_cli_exit_zero_and_deterministic_json"
            )
            run = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "coverage",
                    "run",
                    "--branch",
                    "--source=tools,scripts",
                    "--omit=tests/*",
                    "-m",
                    "pytest",
                    "-q",
                    "-p",
                    "no:cacheprovider",
                    "-p",
                    "coverage_subprocess_plugin",
                    node,
                ],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            parallel_files = sorted(data_dir.glob(".coverage.*"))
            self.assertGreaterEqual(len(parallel_files), 2, parallel_files)

            combine = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "coverage",
                    "combine",
                    "--rcfile",
                    str(rcfile),
                ],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            self.assertEqual(combine.returncode, 0, combine.stdout + combine.stderr)
            self.assertIn("Combined data file", combine.stdout)
            self.assertIn("Skipping duplicate data", combine.stdout)
            self.assertTrue(data_file.is_file())
            self.assertEqual(sorted(data_dir.glob(".coverage.*")), [])

            json_path = root / "coverage.json"
            report = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "coverage",
                    "json",
                    "--rcfile",
                    str(rcfile),
                    "-o",
                    str(json_path),
                ],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            self.assertEqual(report.returncode, 0, report.stdout + report.stderr)
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            files = payload["files"]
            self.assertTrue(files)
            for key in files:
                self.assertFalse(key.startswith("/"), key)
                self.assertTrue(key.startswith(("tools/", "scripts/")), key)
                self.assertNotIn(str(ROOT), key)
                self.assertNotIn(str(root), key)
            target = files["tools/tool_decisions.py"]["summary"]
            self.assertGreaterEqual(target["covered_lines"], 300)
            self.assertGreaterEqual(target["covered_branches"], 100)


class LocalWrapperTests(unittest.TestCase):
    def test_wrapper_script_surface_and_help(self) -> None:
        self.assertTrue(WRAPPER.is_file())
        self.assertTrue(os.access(WRAPPER, os.X_OK))
        proc = subprocess.run(["bash", "-n", str(WRAPPER)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        text = WRAPPER.read_text(encoding="utf-8")
        self.assertIn("set -euo pipefail", text)
        for forbidden in ("curl ", "wget ", "pip install", "git push", "https://", "http://"):
            self.assertNotIn(forbidden, text, forbidden)
        help_proc = subprocess.run(
            [str(WRAPPER), "--help"], capture_output=True, text=True, cwd=ROOT
        )
        self.assertEqual(help_proc.returncode, 0, help_proc.stderr)
        for word in ("validate", "collect", "evaluate", "all", "--evidence-dir", "--candidate-sha"):
            self.assertIn(word, help_proc.stdout)

        bad = subprocess.run(
            [str(WRAPPER), "evaluate", "--repo-root", str(ROOT), "--profile", "invalid", "--evidence-dir", str(ROOT)],
            capture_output=True,
            text=True,
            cwd=ROOT,
        )
        self.assertEqual(bad.returncode, 2)
        self.assertIn("invalid profile", bad.stderr)

        bad_sha = subprocess.run(
            [
                str(WRAPPER),
                "evaluate",
                "--repo-root",
                str(ROOT),
                "--candidate-sha",
                "not-a-sha",
                "--evidence-dir",
                tempfile.mkdtemp(prefix="v7-a04-bad-sha-"),
            ],
            capture_output=True,
            text=True,
            cwd=ROOT,
        )
        self.assertEqual(bad_sha.returncode, 2)
        self.assertIn("candidate SHA", bad_sha.stderr)

    def test_wrapper_validate_reports_real_structure(self) -> None:
        proc = subprocess.run(
            [str(WRAPPER), "validate", "--python", sys.executable],
            capture_output=True,
            text=True,
            cwd=ROOT,
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["schema"], "alphadev.governance-workflow-validation/1")
        self.assertTrue(result["valid"], result["errors"])
        self.assertEqual(result["errors"], [])
        self.assertTrue(all(result["checks"].values()))
        self.assertEqual(result["run_blocks"], 5)
        self.assertIn("NOT_RUN", result["hosted_ci_run"])

    def test_wrapper_evaluate_fails_closed_with_missing_evidence(self) -> None:
        with tempfile.TemporaryDirectory(prefix="v7-a04-evaluate-") as tmp:
            tmp_path = Path(tmp)
            repo = tmp_path / "repo"
            candidate = _init_repo(repo, {"README.md": "# fixture\n"})
            evidence = tmp_path / "evidence"
            evidence.mkdir()
            ledgers = tmp_path / "ledgers"
            proc = subprocess.run(
                [
                    str(WRAPPER),
                    "evaluate",
                    "--repo-root",
                    str(repo),
                    "--evidence-dir",
                    str(evidence),
                    "--ledger-dir",
                    str(ledgers),
                    "--profile",
                    "full-qa",
                    "--candidate-sha",
                    candidate,
                    "--observed-at",
                    "2026-12-24T00:00:00Z",
                    "--python",
                    sys.executable,
                ],
                capture_output=True,
                text=True,
                cwd=ROOT,
                timeout=120,
            )
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            ledger_path = ledgers / "full-qa-ledger.json"
            self.assertTrue(ledger_path.is_file())
            ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
            self.assertEqual(ledger["schema"], "alphadev.ci-governance-ledger/1")
            self.assertEqual(ledger["profile"], "full-qa")
            self.assertEqual(ledger["verdict"], "NOT_RUN")
            self.assertEqual(ledger["exit_code"], 1)
            summary = ledger["summary"]
            self.assertEqual(summary["required_total"], 9)
            self.assertEqual(summary["required_not_run"], 9)
            self.assertEqual(summary["required_passed"], 0)
            self.assertEqual(ledger["repository"]["candidate_sha"], candidate)
            for gate in ledger["gates"]:
                if gate["required"]:
                    self.assertNotEqual(gate["status"], "PASS", gate["id"])

    def test_wrapper_evaluate_fast_mr_uses_baseline_diff(self) -> None:
        with tempfile.TemporaryDirectory(prefix="v7-a04-fast-mr-") as tmp:
            tmp_path = Path(tmp)
            repo = tmp_path / "repo"
            baseline = _init_repo(repo, {"README.md": "# fixture\n"})
            candidate_file = repo / "src" / "app.py"
            candidate_file.parent.mkdir(parents=True, exist_ok=True)
            candidate_file.write_text("def main():\n    return 0\n", encoding="utf-8")
            _git(repo, "add", "-A")
            _git(repo, "commit", "-qm", "fixture candidate")
            candidate = _git(repo, "rev-parse", "HEAD")
            evidence = tmp_path / "evidence"
            evidence.mkdir()
            ledgers = tmp_path / "ledgers"
            proc = subprocess.run(
                [
                    str(WRAPPER),
                    "evaluate",
                    "--repo-root",
                    str(repo),
                    "--evidence-dir",
                    str(evidence),
                    "--ledger-dir",
                    str(ledgers),
                    "--profile",
                    "fast-mr",
                    "--baseline-sha",
                    baseline,
                    "--candidate-sha",
                    candidate,
                    "--observed-at",
                    "2026-12-24T00:00:00Z",
                    "--python",
                    sys.executable,
                ],
                capture_output=True,
                text=True,
                cwd=ROOT,
                timeout=120,
            )
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            ledger = json.loads((ledgers / "fast-mr-ledger.json").read_text(encoding="utf-8"))
            self.assertEqual(ledger["profile"], "fast-mr")
            self.assertEqual(ledger["verdict"], "NOT_RUN")
            self.assertEqual(ledger["exit_code"], 1)
            gate_ids = [gate["id"] for gate in ledger["gates"]]
            self.assertEqual(gate_ids, ["architecture-dependency", "targeted-tests", "coverage"])
            self.assertNotIn("module-boundary", gate_ids)
            self.assertNotIn("database-migration", gate_ids)
            required = [gate for gate in ledger["gates"] if gate["required"]]
            self.assertTrue(required)
            for gate in required:
                self.assertEqual(gate["status"], "NOT_RUN", gate["id"])
                self.assertTrue(gate["blockers"])

    def test_docs_record_exact_sha_scope_and_blockers(self) -> None:
        text = DOC.read_text(encoding="utf-8")
        for required in (
            BASE_SHA,
            "docs/architecture/V7-A04-COVERAGE-CI.md",
            "scripts/run_governance_local.sh",
            "quality/coverage-policy.json",
            "EVIDENCE_MANIFEST.json",
            "hosted",
            "NOT_RUN",
            "Factory",
            "X2B",
            "4Prime",
        ):
            self.assertIn(required, text, required)


class FullQaProducerWiringTests(unittest.TestCase):
    """AD-03-FULLQA-PRODUCERS structural and workflow/local parity checks."""

    def test_producer_commands_and_timestamp_order_parity(self) -> None:
        data = _load_workflow()
        collect = _job_runs(data["jobs"]["collect-evidence"])
        wrapper = WRAPPER.read_text(encoding="utf-8")

        for marker in (
            "critical-invariants.exit",
            "contract-tests.exit",
        ):
            self.assertIn(marker, collect, f"workflow missing {marker}")
            self.assertIn(marker, wrapper, f"wrapper missing {marker}")
        wrapper_collect_body = wrapper[wrapper.index("collect_evidence() {") :]
        for label, text, root_flag in (
            ("workflow", collect, "--repo-root ."),
            ("wrapper", wrapper_collect_body, '--repo-root "$TARGET_ROOT"'),
        ):
            for marker in (
                "tools.release_evidence invariants",
                "tools.release_evidence contract-tests",
                "tools.release_evidence import-review",
                "critical-invariants.json",
                "contract-tests.json",
                "imported-review",
            ):
                self.assertIn(marker, text, f"{label} missing {marker}")
            self.assertIn(root_flag, text, label)

            # Producers run before final observed-at.txt refresh; targeted-tests
            # heredoc runs after observed-at.txt is written.
            inv_pos = text.index("tools.release_evidence invariants")
            ct_pos = text.index("tools.release_evidence contract-tests")
            ir_pos = text.index("tools.release_evidence import-review")
            obs_write_pos = text.index('printf \'%s\\n\' "$OBSERVED_AT" > "$EVIDENCE_DIR/observed-at.txt"', inv_pos)
            targeted_pos = text.index("targeted-tests.json", obs_write_pos)
            self.assertLess(inv_pos, ct_pos, label)
            self.assertLess(ct_pos, ir_pos, label)
            self.assertLess(ir_pos, obs_write_pos, f"{label}: observed-at.txt must be written after producers")
            self.assertLess(obs_write_pos, targeted_pos, f"{label}: targeted-tests must follow observed-at.txt")

            # test-exit-code.txt remains full pytest TEST_RC before producers.
            self.assertIn("test-exit-code.txt", text)
            self.assertLess(text.index("test-exit-code.txt"), inv_pos, label)

    def test_workflow_review_bundle_inputs_download_and_no_self_signing(self) -> None:
        data = _load_workflow()
        triggers = _triggers(data)
        inputs = triggers["workflow_dispatch"]["inputs"]
        for key in ("review_bundle_run_id", "review_bundle_artifact_name"):
            self.assertIn(key, inputs)
            self.assertEqual(inputs[key]["default"], "")
            self.assertIs(inputs[key]["required"], False)
        self.assertEqual(inputs["collect_release_evidence"]["default"], False)

        self.assertEqual(data["permissions"], {"contents": "read"})
        collect_job = data["jobs"]["collect-evidence"]
        self.assertEqual(collect_job["permissions"], {"contents": "read", "actions": "read"})
        self.assertNotIn("environment", collect_job)

        download_steps = [
            s
            for s in collect_job["steps"]
            if s.get("uses") == "actions/download-artifact@v4"
            and "external-review-bundle" in str(s.get("with", {}).get("path", ""))
        ]
        self.assertEqual(len(download_steps), 1)
        step = download_steps[0]
        self.assertIs(step.get("continue-on-error"), True)
        self.assertIn("workflow_dispatch", step["if"])
        self.assertIn("inputs.review_bundle_run_id != ''", step["if"])
        self.assertIn("inputs.review_bundle_artifact_name != ''", step["if"])
        self.assertEqual(step["with"]["run-id"], "${{ inputs.review_bundle_run_id }}")
        self.assertEqual(step["with"]["github-token"], "${{ github.token }}")
        self.assertEqual(step["with"]["path"], "${{ runner.temp }}/external-review-bundle")
        # Bundle path is outside governance-evidence EVIDENCE_DIR.
        self.assertNotIn("governance-evidence", str(step["with"]["path"]))

        collect = _job_runs(collect_job)
        self.assertIn('if [ -n "${REVIEW_BUNDLE_RUN_ID:-}" ]; then', collect)
        self.assertIn('--dest-dir "$EVIDENCE_DIR/imported-review"', collect)
        self.assertIn('--rejection-report "${RUNNER_TEMP:-/tmp}/review-import-rejection.json"', collect)
        self.assertNotIn('"gate_id": "independent-evidence"', collect)
        self.assertNotIn('"gate_id": "release-bom"', collect)
        self.assertNotIn('"independent": true', collect)
        self.assertNotIn('"independent": True', collect)
        # Profile jobs still pass EVIDENCE_DIR recursively and fail on EVAL_RC/TEST_RC.
        for job_id, prof in (("governance-full-qa", "full-qa"), ("governance-release", "release")):
            jtext = _job_runs(data["jobs"][job_id])
            self.assertIn(f"--profile {prof}", jtext)
            self.assertIn('--evidence "$EVIDENCE_DIR"', jtext)
            self.assertIn('if [ "$EVAL_RC" -ne 0 ] || [ "$TEST_RC" -ne 0 ]; then', jtext)

    def test_workflow_release_only_producers_gated_and_real(self) -> None:
        data = _load_workflow()
        collect = _job_runs(data["jobs"]["collect-evidence"])
        self.assertIn("RELEASE_INTENT=0", collect)
        self.assertIn('refs/tags/*', collect)
        self.assertIn('DISPATCH_COLLECT_RELEASE', collect)
        self.assertIn('if [ "$RELEASE_INTENT" -eq 1 ]; then', collect)
        for marker in (
            "docker build",
            '--build-arg "SOURCE_SHA=$CANDIDATE_SHA"',
            '--label "org.opencontainers.image.revision=$CANDIDATE_SHA"',
            "-f factory/Dockerfile",
            "docker image inspect --format '{{.Id}}'",
            "tools.release_evidence runtime-identity",
            "tools.release_evidence release-route",
            "--provenance local_ci_build",
            "--build-label-sha \"$CANDIDATE_SHA\"",
            '--api-repo "$GITHUB_REPOSITORY"',
        ):
            self.assertIn(marker, collect, marker)
        self.assertNotIn("docker push", collect)
        # Release route is selected from explicit tag namespaces.
        self.assertIn("refs/tags/alphadev-release-*) RELEASE_ROUTE=\"tag:alphadev-release-*\"", collect)
        self.assertIn("refs/tags/v*) RELEASE_ROUTE=\"tag:v*\"", collect)

        # Local wrapper supports review bundle and opt-in release flags in help.
        help_proc = subprocess.run(
            [str(WRAPPER), "--help"], capture_output=True, text=True, cwd=ROOT
        )
        self.assertEqual(help_proc.returncode, 0, help_proc.stderr)
        for word in ("--review-bundle-dir", "--implementer-id", "--collect-release-evidence", "--release-route", "--protection-evidence"):
            self.assertIn(word, help_proc.stdout, word)

    def test_wrapper_validate_includes_new_producer_checks(self) -> None:
        proc = subprocess.run(
            [str(WRAPPER), "validate", "--python", sys.executable],
            capture_output=True,
            text=True,
            cwd=ROOT,
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertTrue(result["valid"], result["errors"])
        checks = result["checks"]
        for module in ("tools.release_evidence", "release_evidence"):
            key = f"real_command:{module}" if module.startswith("tools.") else f"module_file:{module}"
            self.assertIn(key, checks)
            self.assertIs(checks[key], True, key)
        self.assertTrue(any(k.startswith("workflow_producer_marker:") for k in checks))
        self.assertTrue(any(k.startswith("script_producer_marker:") for k in checks))
        for key, ok in checks.items():
            if key.startswith(("workflow_producer_marker:", "script_producer_marker:")):
                self.assertIs(ok, True, key)

    def test_release_evidence_cli_help_and_gate_specs_unchanged(self) -> None:
        for args in (
            ["--help"],
            ["invariants", "--help"],
            ["contract-tests", "--help"],
            ["import-review", "--help"],
            ["runtime-identity", "--help"],
            ["release-route", "--help"],
        ):
            proc = subprocess.run(
                [sys.executable, "-m", "tools.release_evidence", *args],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, (args, proc.stderr))

        from tools import ci_governance

        self.assertEqual(
            ci_governance.FULL_QA_REQUIRED,
            (
                "canon-contracts",
                "architecture-dependency",
                "module-boundary",
                "database-migration",
                "critical-invariants",
                "full-coverage",
                "contract-tests",
                "independent-evidence",
                "release-bom",
            ),
        )
        self.assertEqual(len(ci_governance.RELEASE_REQUIRED), 12)
        self.assertEqual(
            ci_governance.RELEASE_REQUIRED,
            ci_governance.FULL_QA_REQUIRED
            + ("schema-compatibility", "runtime-identity", "release-route"),
        )
        self.assertEqual(
            ci_governance.FAST_MR_GATES,
            (
                "contract-schema",
                "contract-compatibility",
                "architecture-dependency",
                "module-boundary",
                "database-migration",
                "targeted-tests",
                "coverage",
            ),
        )

    def test_readme_documents_producers_review_contract_and_owner_flags(self) -> None:
        text = README.read_text(encoding="utf-8")
        for required in (
            "tools.release_evidence",
            "critical-invariants",
            "contract-tests",
            "import-review",
            "independent-review.json",
            "independent-evidence.json",
            "release-bom-validation.json",
            "bom_file_sha256",
            "candidate_sha",
            "verdict",
            "reviewer_session_id",
            "findings",
            "EVIDENCE_TIMESTAMP_FUTURE",
            "observed-at.txt",
            "INPUT_DIGEST_MISMATCH",
            "runtime-identity",
            "release-route",
            "duplicate_deployment_route",
            "alphadev-release-*",
            "vX.Y.Z",
            "ruleset",
            "NOT_RUN",
            "cryptographic_signature_verified",
        ):
            self.assertIn(required, text, required)


if __name__ == "__main__":
    unittest.main()


def test_optional_producer_arg_arrays_are_nounset_safe_on_bash32() -> None:
    """Bash 3.2 (macOS /bin/bash) treats bare "${arr[@]}" on empty arrays as unbound under set -u."""
    import subprocess

    script_text = (Path(__file__).resolve().parents[2] / "scripts" / "run_governance_local.sh").read_text(encoding="utf-8")
    unsafe_patterns = (
        r'(?<![+])"\$\{producer_ts_args\[@\]\}"',
        r'(?<![+])"\$\{impl_args\[@\]\}"',
        r'(?<![+])"\$\{IMPLEMENTER_IDS\[@\]\}"',
        r'(?<![+])"\$\{PROTECTION_EVIDENCE_FILES\[@\]\}"',
    )
    for pattern in unsafe_patterns:
        assert not re.search(pattern, script_text), f"unsafe nounset array expansion remains: {pattern}"

    snippet = (
        'set -u\n'
        'producer_ts_args=()\n'
        'IMPLEMENTER_IDS=()\n'
        'PROTECTION_EVIDENCE_FILES=()\n'
        'impl_args=()\n'
        'set -- ${producer_ts_args[@]+"${producer_ts_args[@]}"} '
        '${impl_args[@]+"${impl_args[@]}"}\n'
        'test "$#" -eq 0\n'
        'for iid in ${IMPLEMENTER_IDS[@]+"${IMPLEMENTER_IDS[@]}"}; do exit 9; done\n'
        'for pe in ${PROTECTION_EVIDENCE_FILES[@]+"${PROTECTION_EVIDENCE_FILES[@]}"}; do exit 10; done\n'
        'producer_ts_args=(--observed-at "2026-12-30T22:00:00Z")\n'
        'set -- ${producer_ts_args[@]+"${producer_ts_args[@]}"}\n'
        'test "$#" -eq 2 && test "$1" = "--observed-at" && test "$2" = "2026-12-30T22:00:00Z"\n'
    )
    proc = subprocess.run(["/bin/bash", "-u", "-c", snippet], capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0, proc.stderr
