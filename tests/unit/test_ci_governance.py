"""Tests for AD-03-CI reusable CI engineering governance gates (stdlib only)."""
from __future__ import annotations

import ast
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools import ci_governance as cg

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "ci_governance"
EVIDENCE_TEMPLATES = FIXTURES / "evidence"
SCHEMA_PATH = ROOT / "contracts" / "ci-governance.schema.json"
TEMPLATE_PATH = ROOT / "ci" / "governance-gates.gitlab-ci.yml"
TOOL_PATH = ROOT / "tools" / "ci_governance.py"

OBSERVED = "2026-12-24T00:00:00Z"
GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
}


def _run(args: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=str(cwd or ROOT),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def _git(repo: Path, *args: str, date: str = "2026-12-23T00:00:00Z") -> str:
    env = {
        **GIT_ENV,
        "GIT_AUTHOR_DATE": date,
        "GIT_COMMITTER_DATE": date,
        "GIT_AUTHOR_NAME": "Fixture Author",
        "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
        "GIT_COMMITTER_NAME": "Fixture Committer",
        "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
    }
    proc = _run(["git", "-C", str(repo), *args], env=env)
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc.stdout.strip()


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _copy_generic_evidence(dest: Path, *, candidate: str, baseline: str, observed: str = OBSERVED) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for template in sorted(EVIDENCE_TEMPLATES.glob("*.json")):
        data = _load_json(template)
        data["source_sha"] = candidate
        data["baseline_sha"] = baseline
        data["observed_at_utc"] = observed
        data["environment"] = "ci"
        _write_json(dest / template.name, data)


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "Fixture Author")
    _git(repo, "config", "user.email", "fixture@example.invalid")
    _git(repo, "config", "commit.gpgsign", "false")


def _commit_all(repo: Path, message: str, *, date: str = "2026-12-23T00:00:00Z") -> str:
    _git(repo, "add", "-A", date=date)
    _git(repo, "commit", "-qm", message, date=date)
    return _git(repo, "rev-parse", "HEAD")


def _build_workspace() -> dict:
    """Create a temp git fixture repo and real validator receipts for it."""
    tmp = Path(tempfile.mkdtemp(prefix="ci-governance-test-"))
    repo = tmp / "repo"
    shutil.copytree(FIXTURES / "repo", repo)
    shutil.copyfile(
        ROOT / "tests" / "fixtures" / "canon_registry" / "openapi" / "baseline.json",
        repo / "contracts" / "openapi.json",
    )
    _init_git_repo(repo)
    baseline = _commit_all(repo, "fixture baseline", date="2026-12-23T00:00:00Z")

    shutil.copyfile(
        ROOT / "tests" / "fixtures" / "canon_registry" / "openapi" / "target-additive.json",
        repo / "contracts" / "openapi.json",
    )
    wiki = repo / "tools" / "wiki_engine.py"
    wiki.write_text(wiki.read_text(encoding="utf-8") + "\n# fixture candidate change\n", encoding="utf-8")
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_fixture.py").write_text(
        "def test_fixture() -> None:\n    assert True\n", encoding="utf-8"
    )
    candidate = _commit_all(repo, "fixture candidate", date="2026-12-23T01:00:00Z")

    evidence = tmp / "evidence"
    evidence.mkdir()

    # Architecture governance receipt (real validator CLI).
    arch = _run(
        [
            sys.executable,
            str(ROOT / "tools" / "architecture_governance.py"),
            "validate",
            "--repo",
            str(repo),
            "--profile",
            str(repo / "architecture" / "profile.json"),
            "--baseline-sha",
            baseline,
            "--observed-at",
            OBSERVED,
            "--out",
            str(evidence / "architecture.json"),
        ]
    )
    if arch.returncode != 0:
        raise AssertionError(f"architecture validator failed: {arch.stdout} {arch.stderr}")
    if _load_json(evidence / "architecture.json")["status"] != "PASS":
        raise AssertionError("architecture fixture receipt not PASS")

    # Module architecture receipt (real baseline + check).
    module_baseline = tmp / "module-baseline.json"
    base_proc = _run(
        [
            sys.executable,
            "-m",
            "tools.module_architecture",
            "baseline",
            "--root",
            str(repo),
            "--policy",
            str(ROOT / "architecture" / "module-boundaries.json"),
            "--output",
            str(module_baseline),
        ]
    )
    if base_proc.returncode != 0:
        raise AssertionError(f"module baseline failed: {base_proc.stderr}")
    mod = _run(
        [
            sys.executable,
            "-m",
            "tools.module_architecture",
            "check",
            "--root",
            str(repo),
            "--policy",
            str(ROOT / "architecture" / "module-boundaries.json"),
            "--baseline",
            str(module_baseline),
            "--observed-at",
            OBSERVED,
            "--json",
        ]
    )
    if mod.returncode != 0:
        raise AssertionError(f"module check failed: {mod.stdout} {mod.stderr}")
    (evidence / "module.json").write_text(mod.stdout, encoding="utf-8")
    if _load_json(evidence / "module.json")["status"] != "PASS":
        raise AssertionError("module fixture receipt not PASS")

    # Canon validation receipt (real validator CLI).
    canon = _run(
        [
            sys.executable,
            "-m",
            "tools.canon_registry",
            "validate",
            "--repo",
            str(repo),
            "--project-id",
            "fixture",
            "--repository-id",
            "fixture",
            "--baseline-sha",
            baseline,
            "--observed-at",
            OBSERVED,
        ]
    )
    if canon.returncode != 0:
        raise AssertionError(f"canon validate failed: {canon.stdout} {canon.stderr}")
    (evidence / "canon.json").write_text(canon.stdout, encoding="utf-8")
    if _load_json(evidence / "canon.json")["status"] != "PASS":
        raise AssertionError("canon fixture receipt not PASS")

    # Canon openapi diff receipt (real validator CLI, additive).
    diff_proc = _run(
        [
            sys.executable,
            "-m",
            "tools.canon_registry",
            "diff",
            "--kind",
            "openapi",
            "--baseline",
            str(ROOT / "tests" / "fixtures" / "canon_registry" / "openapi" / "baseline.json"),
            "--target",
            str(ROOT / "tests" / "fixtures" / "canon_registry" / "openapi" / "target-additive.json"),
            "--baseline-sha",
            baseline,
            "--target-sha",
            candidate,
            "--project-id",
            "fixture",
            "--repository-id",
            "fixture",
            "--observed-at",
            OBSERVED,
        ]
    )
    if diff_proc.returncode != 0:
        raise AssertionError(f"canon diff failed: {diff_proc.stdout} {diff_proc.stderr}")
    (evidence / "canon-diff.json").write_text(diff_proc.stdout, encoding="utf-8")
    diff_receipt = _load_json(evidence / "canon-diff.json")
    if diff_receipt["status"] != "PASS" or diff_receipt["diff"]["breaking"]:
        raise AssertionError("canon diff fixture receipt not non-breaking PASS")

    # Database governance receipt (real validator CLI, generic migration fixture).
    db_proc = _run(
        [
            sys.executable,
            "-m",
            "tools.database_governance",
            "validate",
            "--profile",
            "generic-postgres",
            "--manifest",
            str(ROOT / "tests" / "fixtures" / "database_governance" / "generic" / "manifest.json"),
            "--migrations-dir",
            str(ROOT / "tests" / "fixtures" / "database_governance" / "generic" / "migrations"),
            "--source-sha",
            candidate,
            "--baseline-sha",
            baseline,
            "--project",
            "fixture",
            "--observed-at",
            OBSERVED,
        ]
    )
    if db_proc.returncode != 0:
        raise AssertionError(f"database validate failed: {db_proc.stdout} {db_proc.stderr}")
    (evidence / "database.json").write_text(db_proc.stdout, encoding="utf-8")
    if _load_json(evidence / "database.json")["status"] != "PASS":
        raise AssertionError("database fixture receipt not PASS")

    # Coverage baseline + candidate receipts (real coverage validator CLI).
    cov_base_path = tmp / "coverage-baseline.json"
    cov_base = _run(
        [
            sys.executable,
            "-m",
            "tools.coverage_governance",
            "--report",
            str(ROOT / "tests" / "fixtures" / "coverage_governance" / "coverage_py_report.json"),
            "--project-id",
            "fixture",
            "--repository-id",
            "fixture",
            "--source-sha",
            baseline,
            "--observed-at",
            OBSERVED,
            "--policy",
            str(ROOT / "tests" / "fixtures" / "coverage_governance" / "policy_critical.json"),
            "--output",
            str(cov_base_path),
        ]
    )
    if cov_base.returncode != 0:
        raise AssertionError(f"coverage baseline failed: {cov_base.stderr}")
    cov = _run(
        [
            sys.executable,
            "-m",
            "tools.coverage_governance",
            "--report",
            str(ROOT / "tests" / "fixtures" / "coverage_governance" / "coverage_py_report.json"),
            "--project-id",
            "fixture",
            "--repository-id",
            "fixture",
            "--source-sha",
            candidate,
            "--baseline-sha",
            baseline,
            "--baseline-receipt",
            str(cov_base_path),
            "--observed-at",
            OBSERVED,
            "--policy",
            str(ROOT / "tests" / "fixtures" / "coverage_governance" / "policy_critical.json"),
        ]
    )
    if cov.returncode != 0:
        raise AssertionError(f"coverage candidate failed: {cov.stderr}")
    (evidence / "coverage.json").write_text(cov.stdout, encoding="utf-8")
    cov_receipt = _load_json(evidence / "coverage.json")
    if cov_receipt["status"] != "PASS" or cov_receipt["regression_flag"]:
        raise AssertionError("coverage fixture receipt not PASS/non-regressing")

    # Release BOM validation receipt (real validator CLI, fixture artifacts).
    bom = _load_json(ROOT / "tests" / "fixtures" / "release_bom" / "release_candidate_bom.json")
    bom["candidate_sha"] = candidate
    bom["compatibility"]["integration_receipt"]["candidate_sha"] = candidate
    bom_path = tmp / "release-candidate-bom.json"
    _write_json(bom_path, bom)
    bom_proc = _run(
        [
            sys.executable,
            "-m",
            "tools.release_bom",
            "validate",
            "--bom",
            str(bom_path),
            "--mode",
            "release_candidate",
            "--artifact-root",
            str(ROOT / "tests" / "fixtures" / "release_bom" / "artifacts"),
            "--source-sha",
            candidate,
            "--observed-at",
            OBSERVED,
        ]
    )
    if bom_proc.returncode != 0:
        raise AssertionError(f"release bom validate failed: {bom_proc.stdout} {bom_proc.stderr}")
    (evidence / "release-bom.json").write_text(bom_proc.stdout, encoding="utf-8")
    if _load_json(evidence / "release-bom.json")["status"] != "PASS":
        raise AssertionError("release BOM fixture receipt not PASS")

    # Governance telemetry snapshot (real normalizer CLI) for optional gate.
    gov_src = tmp / "gov-source"
    gov_src.mkdir()
    _write_json(
        gov_src / "governance-receipt.json",
        {
            "schema": "alphadev-governance.governance-receipt/1",
            "source_id": "fixture-governance",
            "project": "fixture",
            "observed_at_utc": OBSERVED,
            "source_sha": candidate,
            "candidate_sha": candidate,
            "evidence": [{"kind": "receipt", "reference": "fixture:evidence/gates.json"}],
            "gates": {
                "architecture_integrity": {"status": "PASS"},
                "mandatory_tests": {"status": "PASS"},
            },
        },
    )
    telemetry = _run(
        [
            sys.executable,
            "-m",
            "tools.governance_data",
            str(gov_src),
            "--candidate-sha",
            candidate,
            "--as-of",
            OBSERVED,
            "--json",
        ]
    )
    if telemetry.returncode != 0:
        raise AssertionError(f"governance_data failed: {telemetry.stderr}")
    (evidence / "governance-telemetry.json").write_text(telemetry.stdout, encoding="utf-8")

    # Documented synthetic generic evidence shapes, bound to the real fixture SHA.
    _copy_generic_evidence(evidence, candidate=candidate, baseline=baseline, observed=OBSERVED)

    return {
        "tmp": tmp,
        "repo": repo,
        "evidence_dir": evidence,
        "baseline": baseline,
        "candidate": candidate,
    }


def _evaluate_cli(
    ws: dict,
    profile: str,
    *,
    evidence: list[Path] | None = None,
    prior: list[Path] | None = None,
    config: Path | None = None,
    observed: str = OBSERVED,
    environment: str = "ci",
    baseline: str | None = None,
    candidate: str | None = None,
    repo: Path | None = None,
    max_age: int | None = None,
) -> subprocess.CompletedProcess[str]:
    args = [
        sys.executable,
        "-m",
        "tools.ci_governance",
        "evaluate",
        "--repo-root",
        str(repo or ws["repo"]),
        "--profile",
        profile,
        "--baseline-sha",
        baseline if baseline is not None else ws["baseline"],
        "--candidate-sha",
        candidate if candidate is not None else ws["candidate"],
        "--environment",
        environment,
        "--observed-at",
        observed,
    ]
    if evidence is not None:
        for path in evidence:
            args += ["--evidence", str(path)]
    else:
        args += ["--evidence", str(ws["evidence_dir"])]
    if prior:
        for path in prior:
            args += ["--prior-ledger", str(path)]
    if config is not None:
        args += ["--config", str(config)]
    if max_age is not None:
        args += ["--max-evidence-age-seconds", str(max_age)]
    return _run(args)


def _plan_cli(
    ws: dict,
    profile: str,
    *,
    observed: str = OBSERVED,
    config: Path | None = None,
    repo: Path | None = None,
    baseline: str | None = None,
    candidate: str | None = None,
) -> subprocess.CompletedProcess[str]:
    args = [
        sys.executable,
        "-m",
        "tools.ci_governance",
        "plan",
        "--repo-root",
        str(repo or ws["repo"]),
        "--profile",
        profile,
        "--baseline-sha",
        baseline if baseline is not None else ws["baseline"],
        "--candidate-sha",
        candidate if candidate is not None else ws["candidate"],
        "--environment",
        "ci",
        "--observed-at",
        observed,
    ]
    if config is not None:
        args += ["--config", str(config)]
    return _run(args)


def _gate(ledger: dict, gate_id: str) -> dict:
    for entry in ledger["gates"]:
        if entry["id"] == gate_id:
            return entry
    raise AssertionError(f"gate {gate_id} missing from ledger: {[g['id'] for g in ledger['gates']]}")


def _blocker_codes(entry: dict) -> set[str]:
    return {blocker["code"] for blocker in entry["blockers"]}


class SchemaAndTemplateTests(unittest.TestCase):
    def test_schema_is_versioned_and_matches_tool_constants(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(schema["$id"], "https://alpha-wiki.local/contracts/ci-governance.schema.json")
        defs = schema["$defs"]
        for key in ("ledger", "plan", "config", "evidence", "gate_entry", "gate_status", "profile"):
            self.assertIn(key, defs)
        self.assertEqual(defs["ledger"]["properties"]["schema"]["const"], cg.SCHEMA_LEDGER)
        self.assertEqual(defs["plan"]["properties"]["schema"]["const"], cg.SCHEMA_PLAN)
        self.assertEqual(defs["config"]["properties"]["schema"]["const"], cg.SCHEMA_CONFIG)
        self.assertEqual(defs["evidence"]["properties"]["schema"]["const"], cg.SCHEMA_EVIDENCE)
        self.assertEqual(tuple(defs["gate_id"]["enum"]), cg.GATE_ORDER)
        self.assertEqual(tuple(defs["gate_status"]["enum"]), cg.STATUS_VALUES)
        self.assertEqual(tuple(defs["profile"]["enum"]), cg.PROFILES)

        def walk(node: object) -> None:
            if isinstance(node, dict):
                ref = node.get("$ref")
                if isinstance(ref, str) and ref.startswith("#/$defs/"):
                    self.assertIn(ref.removeprefix("#/$defs/"), defs)
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(schema)

    def test_template_structure_rules_no_deploy_no_secrets(self) -> None:
        text = TEMPLATE_PATH.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertTrue(lines)
        top_level = []
        for raw in lines:
            if not raw.strip() or raw.lstrip().startswith("#"):
                continue
            indent = len(raw) - len(raw.lstrip(" "))
            self.assertNotIn("\t", raw)
            self.assertEqual(indent % 2, 0, raw)
            if indent == 0:
                self.assertTrue(re.match(r"^[A-Za-z0-9_.:-]+:\s*$", raw), raw)
                top_level.append(raw[:-1])
        self.assertEqual(
            top_level,
            ["stages", "variables", ".governance-gates-base", "governance:fast-mr", "governance:full-qa", "governance:release"],
        )
        for required in ("stages:", "variables:", ".governance-gates-base:", "governance:fast-mr:", "governance:full-qa:", "governance:release:"):
            self.assertIn(required, text)

        # Extract each top-level block.
        blocks: dict[str, str] = {}
        current = None
        current_lines: list[str] = []
        for raw in lines:
            if raw and not raw.startswith(" ") and not raw.startswith("#") and raw.rstrip().endswith(":"):
                if current is not None:
                    blocks[current] = "\n".join(current_lines)
                current = raw.rstrip()[:-1]
                current_lines = []
            elif current is not None:
                current_lines.append(raw)
        if current is not None:
            blocks[current] = "\n".join(current_lines)

        self.assertIn("- validate", blocks["stages"])
        self.assertIn("- test", blocks["stages"])
        self.assertIn("- build", blocks["stages"])
        self.assertIn("- verify", blocks["stages"])
        self.assertIn("x2b-railway-ci", blocks[".governance-gates-base"])
        self.assertIn("GIT_DEPTH", text)

        expected_profiles = {
            "governance:fast-mr": "fast-mr",
            "governance:full-qa": "full-qa",
            "governance:release": "release",
        }
        for job, profile in expected_profiles.items():
            block = blocks[job]
            self.assertIn("extends: .governance-gates-base", block)
            self.assertIn("stage:", block)
            self.assertIn("rules:", block)
            self.assertIn("- if:", block)
            self.assertIn("script:", block)
            self.assertIn("python3 -m tools.ci_governance evaluate", block)
            self.assertIn(f"--profile {profile}", block)
            self.assertIn("--candidate-sha \"$CI_COMMIT_SHA\"", block)
            self.assertIn("artifacts:", block)
            self.assertIn("when: always", block)
            self.assertIn(f"governance-ledger", block)
        self.assertIn("--baseline-sha", blocks["governance:fast-mr"])
        self.assertIn("CI_MERGE_REQUEST_DIFF_BASE_SHA", blocks["governance:fast-mr"])
        self.assertIn("--prior-ledger", blocks["governance:release"])
        self.assertIn("full-qa-ledger.json", blocks["governance:release"])

        # No duplicate deployment route/job, no services/environment blocks.
        for job in expected_profiles:
            self.assertNotIn("deploy", job)
        self.assertNotRegex(text, r"(?m)^\s*(deploy|deploy:prod|services|environment):")
        self.assertNotIn("stage: deploy", text)
        self.assertIn("No deployment job", text)
        self.assertIn("existing protected manual route", text)
        self.assertIn("X2B/4Prime", text)

        non_comment = "\n".join(line.split("#", 1)[0] for line in lines)
        for forbidden in (
            "curl ",
            "wget ",
            "http://",
            "https://",
            "CI_JOB_TOKEN",
            "PRIVATE KEY",
            "AWS_SECRET",
            "password=",
            "token=",
        ):
            self.assertNotIn(forbidden, non_comment, forbidden)

    def test_tool_has_no_network_imports_or_secret_patterns(self) -> None:
        source = TOOL_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imports: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split(".")[0])
        self.assertFalse(
            imports
            & {
                "socket",
                "urllib",
                "http",
                "requests",
                "httpx",
                "ftplib",
                "smtplib",
                "telnetlib",
                "xmlrpc",
            }
        )
        for forbidden in ("https://", "http://", "curl ", "wget ", "CI_JOB_TOKEN", "BEGIN PRIVATE KEY"):
            self.assertNotIn(forbidden, source)
        env = cg._command_env()
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", env)
        self.assertNotIn("CI_JOB_TOKEN", env)
        self.assertEqual(env["PYTHONDONTWRITEBYTECODE"], "1")


class FixturePositiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ws = _build_workspace()
        cls.addClassCleanup(shutil.rmtree, cls.ws["tmp"], True)

    def _assert_schema_keys(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        defs = schema["$defs"]
        self.assertEqual(set(defs["ledger"]["properties"]), {
            "schema", "version", "profile", "observed_at_utc", "environment", "scope",
            "config_digest_sha256", "repository", "gates", "summary", "verdict", "status",
            "exit_code", "blockers", "action_plan", "timing_projection", "evidence_artifacts",
            "ignored_artifacts",
        })
        self.assertEqual(set(defs["gate_entry"]["properties"]), {
            "id", "title", "required", "status", "source_sha", "baseline_sha",
            "expected_candidate_sha", "expected_baseline_sha", "input_digest",
            "observed_at_utc", "environment", "reused", "reused_from", "execution",
            "evidence_refs", "artifact_refs", "receipt_schemas", "blockers", "freshness",
            "timing_projection_seconds", "next_action",
        })
        self.assertEqual(set(defs["plan"]["properties"]), {
            "schema", "version", "profile", "observed_at_utc", "environment", "scope",
            "config_digest_sha256", "repository", "gates", "excluded_gates", "summary",
            "status", "verdict", "exit_code", "deployment", "timing_projection", "note",
        })

    def test_valid_candidate_passes_complete_receipt_set_full_qa_and_release(self) -> None:
        full = _evaluate_cli(self.ws, "full-qa")
        self.assertEqual(full.returncode, 0, full.stderr)
        ledger = json.loads(full.stdout)
        self._assert_schema_keys()
        self.assertEqual(ledger["schema"], cg.SCHEMA_LEDGER)
        self.assertEqual(ledger["verdict"], "PASS")
        self.assertEqual(ledger["exit_code"], 0)
        self.assertEqual(ledger["repository"]["candidate_sha"], self.ws["candidate"])
        self.assertEqual(ledger["repository"]["baseline_sha"], self.ws["baseline"])
        self.assertEqual(ledger["summary"]["required_passed"], ledger["summary"]["required_total"])
        selected_ids = [gate["id"] for gate in ledger["gates"]]
        self.assertEqual(selected_ids, sorted(selected_ids, key=cg.GATE_ORDER.index))
        self.assertNotIn("runtime-identity", selected_ids)
        self.assertEqual(_gate(ledger, "governance-telemetry")["status"], "PASS")
        for gate in ledger["gates"]:
            if gate["required"]:
                self.assertEqual(gate["status"], "PASS", gate)
            if gate["status"] == "PASS":
                self.assertEqual(gate["source_sha"], self.ws["candidate"])
                self.assertTrue(gate["evidence_refs"], gate)
                self.assertTrue(gate["artifact_refs"], gate)
                self.assertIsNone(gate["next_action"])
        self.assertEqual(_gate(ledger, "canon-contracts")["baseline_sha"], self.ws["baseline"])
        self.assertEqual(_gate(ledger, "architecture-dependency")["blockers"], [])
        self.assertEqual(ledger["evidence_artifacts"][0]["schema"] is not None, True)

        release = _evaluate_cli(self.ws, "release")
        self.assertEqual(release.returncode, 0, release.stderr)
        rel = json.loads(release.stdout)
        self.assertEqual(rel["verdict"], "PASS")
        self.assertEqual(rel["summary"]["required_total"], len(cg.RELEASE_REQUIRED))
        self.assertEqual(rel["summary"]["required_passed"], len(cg.RELEASE_REQUIRED))
        for gate_id in ("schema-compatibility", "runtime-identity", "release-route", "release-bom"):
            self.assertEqual(_gate(rel, gate_id)["status"], "PASS", gate_id)
        # No absolute fixture paths in sanitized output.
        self.assertNotIn(str(self.ws["tmp"]), release.stdout)
        self.assertNotIn(str(ROOT), release.stdout)

    def test_fast_mr_targeted_selection_and_pass(self) -> None:
        proc = _evaluate_cli(self.ws, "fast-mr")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ledger = json.loads(proc.stdout)
        self.assertEqual(ledger["verdict"], "PASS")
        gate_ids = [gate["id"] for gate in ledger["gates"]]
        for expected in (
            "contract-schema",
            "contract-compatibility",
            "architecture-dependency",
            "module-boundary",
            "targeted-tests",
            "coverage",
        ):
            self.assertIn(expected, gate_ids)
        self.assertNotIn("database-migration", gate_ids)
        self.assertNotIn("release-bom", gate_ids)
        self.assertNotIn("independent-evidence", gate_ids)
        self.assertTrue(all(gate["required"] for gate in ledger["gates"]))
        self.assertIn("contracts/openapi.json", ledger["repository"]["changed_files"])
        self.assertIn("tools/wiki_engine.py", ledger["repository"]["changed_files"])

    def test_cli_determinism_and_output_file(self) -> None:
        out1 = self.ws["tmp"] / "ledger-a.json"
        out2 = self.ws["tmp"] / "ledger-b.json"
        base_args = [
            sys.executable,
            "-m",
            "tools.ci_governance",
            "evaluate",
            "--repo-root",
            str(self.ws["repo"]),
            "--profile",
            "full-qa",
            "--baseline-sha",
            self.ws["baseline"],
            "--candidate-sha",
            self.ws["candidate"],
            "--environment",
            "ci",
            "--observed-at",
            OBSERVED,
            "--evidence",
            str(self.ws["evidence_dir"]),
        ]
        first = _run(base_args + ["--output", str(out1)])
        second = _run(base_args + ["--output", str(out2)])
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual(out1.read_text(encoding="utf-8"), out2.read_text(encoding="utf-8"))
        self.assertEqual(out1.read_text(encoding="utf-8"), first.stdout)

        plan1 = _plan_cli(self.ws, "fast-mr")
        plan2 = _plan_cli(self.ws, "fast-mr")
        self.assertEqual(plan1.returncode, 0)
        self.assertEqual(plan1.stdout, plan2.stdout)
        plan = json.loads(plan1.stdout)
        self.assertEqual(plan["status"], "NOT_RUN")
        self.assertEqual(plan["verdict"], "NOT_RUN")
        self.assertEqual(plan["exit_code"], 0)
        self.assertNotIn(str(self.ws["tmp"]), plan1.stdout)
        for gate in plan["gates"]:
            self.assertEqual(gate["status"], "NOT_RUN")
            self.assertEqual(gate["evidence_status"], "UNKNOWN")
            self.assertTrue(gate["missing_evidence"])
        self.assertFalse(plan["deployment"]["jobs_created"])

    def test_plan_profiles_select_required_and_optional_gates(self) -> None:
        full = json.loads(_plan_cli(self.ws, "full-qa").stdout)
        self.assertEqual({g["id"] for g in full["gates"] if g["required"]}, set(cg.FULL_QA_REQUIRED))
        self.assertIn("governance-telemetry", {g["id"] for g in full["gates"] if not g["required"]})
        release = json.loads(_plan_cli(self.ws, "release").stdout)
        self.assertEqual({g["id"] for g in release["gates"] if g["required"]}, set(cg.RELEASE_REQUIRED))
        self.assertTrue(all(g["status"] == "NOT_RUN" for g in release["gates"]))
        self.assertTrue(all(g["evidence_status"] == "UNKNOWN" for g in release["gates"]))
        self.assertFalse(release["deployment"]["jobs_created"])

    def test_draft_bom_evidence_rejected_for_release(self) -> None:
        tmp_ev = self.ws["tmp"] / "draft-bom-evidence"
        if tmp_ev.exists():
            shutil.rmtree(tmp_ev)
        shutil.copytree(self.ws["evidence_dir"], tmp_ev)
        (tmp_ev / "release-bom.json").unlink()
        draft = _run(
            [
                sys.executable,
                "-m",
                "tools.release_bom",
                "validate",
                "--bom",
                str(ROOT / "tests" / "fixtures" / "release_bom" / "draft_bom.json"),
                "--mode",
                "draft",
                "--source-sha",
                self.ws["candidate"],
                "--observed-at",
                OBSERVED,
            ]
        )
        self.assertEqual(draft.returncode, 0, draft.stderr)
        draft_receipt = json.loads(draft.stdout)
        self.assertEqual(draft_receipt["status"], "PASS")
        self.assertEqual(draft_receipt["mode"], "draft")
        _write_json(tmp_ev / "draft-release-bom.json", draft_receipt)
        proc = _evaluate_cli(self.ws, "release", evidence=[tmp_ev])
        self.assertEqual(proc.returncode, 1)
        ledger = json.loads(proc.stdout)
        gate = _gate(ledger, "release-bom")
        self.assertEqual(gate["status"], "FAIL")
        self.assertIn("DRAFT_BOM_NOT_RELEASE_CANDIDATE", _blocker_codes(gate))
        self.assertEqual(ledger["verdict"], "FAIL")

    def test_release_reuses_same_sha_valid_evidence_without_rerunning(self) -> None:
        full = _evaluate_cli(self.ws, "full-qa")
        self.assertEqual(full.returncode, 0, full.stderr)
        full_ledger = json.loads(full.stdout)
        prior_path = self.ws["tmp"] / "prior-full-qa-ledger.json"
        _write_json(prior_path, full_ledger)

        # Release evidence only contains release-specific receipts; earlier
        # Full QA evidence must be reused from the prior ledger for same SHA.
        release_ev = self.ws["tmp"] / "release-only-evidence"
        if release_ev.exists():
            shutil.rmtree(release_ev)
        release_ev.mkdir()
        for name in (
            "canon-diff.json",
            "runtime-identity.json",
            "release-route.json",
            "schema-compatibility.json",
        ):
            shutil.copyfile(self.ws["evidence_dir"] / name, release_ev / name)
        marker = self.ws["tmp"] / "command-should-not-run.txt"
        config = {
            "schema": cg.SCHEMA_CONFIG,
            "version": 1,
            "environment": "ci",
            "gates": {
                gate_id: {
                    "commands": [
                        [
                            sys.executable,
                            "-c",
                            "import pathlib,sys; pathlib.Path(sys.argv[1]).write_text('ran'); sys.exit(1)",
                            str(marker),
                        ]
                    ]
                }
                for gate_id in cg.FULL_QA_REQUIRED
            },
        }
        config_path = self.ws["tmp"] / "reuse-config.json"
        _write_json(config_path, config)
        proc = _evaluate_cli(
            self.ws,
            "release",
            evidence=[release_ev],
            prior=[prior_path],
            config=config_path,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ledger = json.loads(proc.stdout)
        self.assertEqual(ledger["verdict"], "PASS")
        self.assertFalse(marker.exists(), "reused gates must not execute configured commands")
        self.assertEqual(ledger["summary"]["executed_commands"], 0)
        self.assertGreaterEqual(ledger["summary"]["reused_gates"], len(cg.FULL_QA_REQUIRED))
        for gate_id in cg.FULL_QA_REQUIRED:
            gate = _gate(ledger, gate_id)
            self.assertEqual(gate["status"], "PASS", gate_id)
            self.assertTrue(gate["reused"], gate_id)
            self.assertEqual(gate["execution"]["mode"], "prior_ledger", gate_id)
            self.assertIn("prior-full-qa-ledger.json", gate["reused_from"] or "")
        for gate_id in ("schema-compatibility", "runtime-identity", "release-route"):
            gate = _gate(ledger, gate_id)
            self.assertEqual(gate["status"], "PASS", gate_id)
            self.assertFalse(gate["reused"], gate_id)
            self.assertEqual(gate["execution"]["mode"], "receipt", gate_id)

    def test_changed_inputs_force_rerun_and_input_digest_is_used(self) -> None:
        # Copy repo with git metadata so candidate SHA stays identical while an
        # untracked configured input file changes between evaluations.
        copy_root = Path(tempfile.mkdtemp(prefix="ci-governance-inputs-"))
        self.addCleanup(shutil.rmtree, copy_root, True)
        repo = copy_root / "repo"
        shutil.copytree(self.ws["repo"], repo)
        (repo / "inputs.txt").write_text("v1\n", encoding="utf-8")
        config_base = {
            "schema": cg.SCHEMA_CONFIG,
            "version": 1,
            "environment": "ci",
            "gates": {
                "critical-invariants": {"inputs": ["inputs.txt"]},
                "independent-evidence": {"inputs": ["AGENTS.md"]},
            },
        }
        config_path = copy_root / "config.json"
        _write_json(config_path, config_base)
        evidence = copy_root / "evidence"
        shutil.copytree(self.ws["evidence_dir"], evidence)
        # make receipts still valid: repo .git copied, candidate SHA unchanged
        full = _evaluate_cli(
            self.ws,
            "full-qa",
            repo=repo,
            evidence=[evidence],
            config=config_path,
        )
        self.assertEqual(full.returncode, 0, full.stderr)
        full_ledger = json.loads(full.stdout)
        prior = copy_root / "prior-ledger.json"
        _write_json(prior, full_ledger)
        digest_v1 = _gate(full_ledger, "critical-invariants")["input_digest"]

        release_ev = copy_root / "release-evidence"
        release_ev.mkdir()
        for name in (
            "canon-diff.json",
            "runtime-identity.json",
            "release-route.json",
            "schema-compatibility.json",
        ):
            shutil.copyfile(self.ws["evidence_dir"] / name, release_ev / name)
        marker = copy_root / "rerun-marker.txt"
        config_rerun = copy.deepcopy(config_base)
        config_rerun["gates"]["critical-invariants"]["commands"] = [
            [
                sys.executable,
                "-c",
                "import pathlib,sys; pathlib.Path(sys.argv[1]).write_text('rerun'); sys.exit(0)",
                str(marker),
            ]
        ]
        config_rerun_path = copy_root / "config-rerun.json"
        _write_json(config_rerun_path, config_rerun)

        (repo / "inputs.txt").write_text("v2 changed input\n", encoding="utf-8")
        proc = _evaluate_cli(
            self.ws,
            "release",
            repo=repo,
            evidence=[release_ev],
            prior=[prior],
            config=config_rerun_path,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ledger = json.loads(proc.stdout)
        gate = _gate(ledger, "critical-invariants")
        self.assertNotEqual(gate["input_digest"], digest_v1)
        self.assertEqual(gate["status"], "PASS")
        self.assertFalse(gate["reused"])
        self.assertEqual(gate["execution"]["mode"], "command")
        self.assertTrue(marker.exists(), "changed inputs must force configured rerun")
        self.assertGreaterEqual(ledger["summary"]["executed_commands"], 1)
        # Other full QA gates with unchanged inputs are still reused.
        self.assertTrue(_gate(ledger, "canon-contracts")["reused"])

        # Without a configured command, changed inputs cannot reuse old evidence.
        config_no_cmd_path = copy_root / "config-no-cmd.json"
        _write_json(config_no_cmd_path, config_base)
        no_cmd = _evaluate_cli(
            self.ws,
            "release",
            repo=repo,
            evidence=[release_ev],
            prior=[prior],
            config=config_no_cmd_path,
        )
        self.assertEqual(no_cmd.returncode, 1)
        no_cmd_ledger = json.loads(no_cmd.stdout)
        gate_no_cmd = _gate(no_cmd_ledger, "critical-invariants")
        self.assertEqual(gate_no_cmd["status"], "NOT_RUN")
        self.assertIn("INPUT_DIGEST_MISMATCH_REQUIRES_RERUN", _blocker_codes(gate_no_cmd))
        self.assertEqual(no_cmd_ledger["verdict"], "NOT_RUN")


class GeneratedContractDiffGateTests(unittest.TestCase):
    def _repo_with_contracts(self, tmp: Path, *, breaking: bool) -> tuple[Path, str, str]:
        repo = tmp / "repo"
        _init_git_repo(repo)
        base_doc = {
            "type": "object",
            "properties": {"id": {"type": "string"}, "amount": {"type": "integer"}},
            "required": ["id", "amount"],
        }
        _write_json(repo / "contracts/item.schema.json", base_doc)
        baseline = _commit_all(repo, "fixture baseline", date="2026-12-23T00:00:00Z")
        target_doc = copy.deepcopy(base_doc)
        if breaking:
            target_doc["properties"]["amount"]["type"] = "string"
        else:
            target_doc["properties"]["note"] = {"type": "string"}
        _write_json(repo / "contracts/item.schema.json", target_doc)
        candidate = _commit_all(repo, "fixture candidate", date="2026-12-23T01:00:00Z")
        return repo, baseline, candidate

    def _generate_and_evaluate(self, tmp: Path, *, breaking: bool) -> tuple[subprocess.CompletedProcess, dict, dict]:
        repo, baseline, candidate = self._repo_with_contracts(tmp, breaking=breaking)
        evidence = tmp / "evidence"
        evidence.mkdir()
        artifact_path = evidence / "contract-compatibility.json"
        generated = _run(
            [
                sys.executable,
                "-m",
                "tools.canon_registry",
                "diff-repo",
                "--repo",
                str(repo),
                "--baseline-sha",
                baseline,
                "--candidate-sha",
                candidate,
                "--project-id",
                "fixture",
                "--repository-id",
                "fixture",
                "--observed-at",
                OBSERVED,
                "--output",
                str(artifact_path),
            ]
        )
        expected_rc = 1 if breaking else 0
        self.assertEqual(generated.returncode, expected_rc, generated.stdout + generated.stderr)
        artifact = _load_json(artifact_path)
        evaluated = _run(
            [
                sys.executable,
                "-m",
                "tools.ci_governance",
                "evaluate",
                "--repo-root",
                str(repo),
                "--profile",
                "fast-mr",
                "--environment",
                "ci",
                "--baseline-sha",
                baseline,
                "--candidate-sha",
                candidate,
                "--observed-at",
                OBSERVED,
                "--evidence",
                str(evidence),
            ]
        )
        ledger = json.loads(evaluated.stdout)
        return evaluated, ledger, artifact

    def test_real_generated_non_breaking_receipt_passes_contract_compatibility_gate(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ci-governance-contract-diff-") as tmp:
            evaluated, ledger, artifact = self._generate_and_evaluate(Path(tmp), breaking=False)
            self.assertEqual(artifact["schema"], cg.CANON_RECEIPT_SCHEMA)
            self.assertEqual(artifact["operation"], "diff")
            self.assertEqual(artifact["status"], "PASS")
            self.assertEqual(evaluated.returncode, 1)  # contract-schema evidence is intentionally absent
            gate = _gate(ledger, "contract-compatibility")
            self.assertEqual(gate["status"], "PASS", gate)
            self.assertEqual(gate["source_sha"], artifact["source_sha"])
            self.assertEqual(gate["baseline_sha"], artifact["baseline_sha"])
            self.assertTrue(gate["evidence_refs"])
            self.assertIn(
                f"contracts/item.schema.json@{artifact['source_sha']}",
                gate["evidence_refs"],
            )
            self.assertEqual(gate["blockers"], [])

    def test_real_generated_breaking_receipt_fails_contract_compatibility_gate(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ci-governance-contract-diff-") as tmp:
            evaluated, ledger, artifact = self._generate_and_evaluate(Path(tmp), breaking=True)
            self.assertEqual(artifact["status"], "FAIL")
            self.assertTrue(artifact["diff"]["breaking"])
            self.assertEqual(evaluated.returncode, 1)
            gate = _gate(ledger, "contract-compatibility")
            self.assertEqual(gate["status"], "FAIL", gate)
            self.assertIn("CONTRACT_BREAKING_CHANGE", _blocker_codes(gate))


class NegativeEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ws = _build_workspace()
        cls.addClassCleanup(shutil.rmtree, cls.ws["tmp"], True)

    def test_missing_evidence_reports_not_run_not_pass(self) -> None:
        proc = _evaluate_cli(self.ws, "release", evidence=[])
        self.assertEqual(proc.returncode, 1)
        ledger = json.loads(proc.stdout)
        self.assertEqual(ledger["verdict"], "NOT_RUN")
        self.assertEqual(ledger["summary"]["required_passed"], 0)
        self.assertEqual(ledger["summary"]["required_not_run"], len(cg.RELEASE_REQUIRED))
        for gate in ledger["gates"]:
            if gate["required"]:
                self.assertEqual(gate["status"], "NOT_RUN")
                self.assertIn("EVIDENCE_MISSING", _blocker_codes(gate))
                self.assertEqual(gate["source_sha"], "UNKNOWN")
                self.assertEqual(gate["execution"]["mode"], "not_run")
        self.assertTrue(ledger["action_plan"])

    def test_wrong_sha_evidence_blocks_release(self) -> None:
        tmp_ev = self.ws["tmp"] / "wrong-sha-evidence"
        if tmp_ev.exists():
            shutil.rmtree(tmp_ev)
        shutil.copytree(self.ws["evidence_dir"], tmp_ev)
        canon = _load_json(tmp_ev / "canon.json")
        canon["source_sha"] = "f" * 40
        _write_json(tmp_ev / "canon.json", canon)
        proc = _evaluate_cli(self.ws, "release", evidence=[tmp_ev])
        self.assertEqual(proc.returncode, 1)
        ledger = json.loads(proc.stdout)
        gate = _gate(ledger, "canon-contracts")
        self.assertEqual(gate["status"], "FAIL")
        self.assertIn("EVIDENCE_SHA_MISMATCH", _blocker_codes(gate))
        self.assertEqual(ledger["verdict"], "FAIL")
        self.assertNotEqual(ledger["summary"]["required_passed"], ledger["summary"]["required_total"])

    def test_stale_evidence_blocks_release(self) -> None:
        # Receipts observed 2026-12-24T00:00:00Z; evaluate two days later.
        proc = _evaluate_cli(self.ws, "release", observed="2026-12-26T00:00:00Z")
        self.assertEqual(proc.returncode, 1)
        ledger = json.loads(proc.stdout)
        gate = _gate(ledger, "architecture-dependency")
        self.assertEqual(gate["status"], "FAIL")
        self.assertIn("EVIDENCE_STALE", _blocker_codes(gate))
        self.assertEqual(gate["freshness"]["status"], "STALE")
        self.assertEqual(ledger["verdict"], "FAIL")

    def test_wrong_sha_or_stale_prior_ledger_blocks_reuse(self) -> None:
        full = _evaluate_cli(self.ws, "full-qa")
        self.assertEqual(full.returncode, 0, full.stderr)
        prior = self.ws["tmp"] / "prior-base-ledger.json"
        _write_json(prior, json.loads(full.stdout))
        release_ev = self.ws["tmp"] / "release-ev-only"
        release_ev.mkdir(exist_ok=True)
        for name in (
            "canon-diff.json",
            "runtime-identity.json",
            "release-route.json",
            "schema-compatibility.json",
        ):
            shutil.copyfile(self.ws["evidence_dir"] / name, release_ev / name)

        wrong = json.loads(full.stdout)
        wrong["repository"]["candidate_sha"] = "e" * 40
        wrong["gates"][0]["source_sha"] = "e" * 40
        wrong_path = self.ws["tmp"] / "prior-wrong-sha-ledger.json"
        _write_json(wrong_path, wrong)
        proc = _evaluate_cli(self.ws, "release", evidence=[release_ev], prior=[wrong_path])
        self.assertEqual(proc.returncode, 1)
        ledger = json.loads(proc.stdout)
        gate = _gate(ledger, "canon-contracts")
        self.assertEqual(gate["status"], "FAIL")
        self.assertIn("EVIDENCE_SHA_MISMATCH", _blocker_codes(gate))
        self.assertFalse(gate["reused"])

        stale = _evaluate_cli(
            self.ws,
            "release",
            evidence=[release_ev],
            prior=[prior],
            observed="2026-12-26T00:00:00Z",
        )
        self.assertEqual(stale.returncode, 1)
        stale_ledger = json.loads(stale.stdout)
        stale_gate = _gate(stale_ledger, "canon-contracts")
        self.assertEqual(stale_gate["status"], "FAIL")
        self.assertIn("EVIDENCE_STALE", _blocker_codes(stale_gate))
        self.assertFalse(stale_gate["reused"])

    def test_invalid_contract_blocks_canon_gate(self) -> None:
        tmp_root = Path(tempfile.mkdtemp(prefix="ci-governance-invalid-contract-"))
        self.addCleanup(shutil.rmtree, tmp_root, True)
        repo = tmp_root / "repo"
        shutil.copytree(FIXTURES / "repo", repo)
        _init_git_repo(repo)
        baseline = _commit_all(repo, "baseline", date="2026-12-23T00:00:00Z")
        # Invalid OpenAPI contract (missing required info.title/paths shape).
        _write_json(repo / "contracts" / "openapi.json", {"openapi": "3.0.3", "info": {"version": "1.0.0"}})
        candidate = _commit_all(repo, "invalid contract", date="2026-12-23T01:00:00Z")
        receipt = _run(
            [
                sys.executable,
                "-m",
                "tools.canon_registry",
                "validate",
                "--repo",
                str(repo),
                "--observed-at",
                OBSERVED,
            ]
        )
        self.assertEqual(receipt.returncode, 1, receipt.stderr)
        ev = tmp_root / "evidence"
        ev.mkdir()
        (ev / "canon-invalid.json").write_text(receipt.stdout, encoding="utf-8")
        result = _evaluate_cli(
            self.ws,
            "full-qa",
            repo=repo,
            evidence=[ev],
            baseline=baseline,
            candidate=candidate,
            max_age=100000,
            observed=OBSERVED,
        )
        self.assertEqual(result.returncode, 1)
        ledger = json.loads(result.stdout)
        gate = _gate(ledger, "canon-contracts")
        self.assertEqual(gate["status"], "FAIL")
        self.assertEqual(ledger["verdict"], "FAIL")
        self.assertIn("artifact_refs", gate)

    def test_forbidden_architecture_dependency_blocks_gate(self) -> None:
        tmp_root = Path(tempfile.mkdtemp(prefix="ci-governance-invalid-arch-"))
        self.addCleanup(shutil.rmtree, tmp_root, True)
        repo = tmp_root / "repo"
        shutil.copytree(ROOT / "tests" / "fixtures" / "architecture_governance" / "forbidden_dependency", repo)
        _init_git_repo(repo)
        candidate = _commit_all(repo, "forbidden dependency", date="2026-12-23T00:00:00Z")
        receipt = _run(
            [
                sys.executable,
                str(ROOT / "tools" / "architecture_governance.py"),
                "validate",
                "--repo",
                str(repo),
                "--profile",
                str(repo / "profile.json"),
                "--observed-at",
                OBSERVED,
            ]
        )
        self.assertEqual(receipt.returncode, 1, receipt.stderr)
        ev = tmp_root / "evidence"
        ev.mkdir()
        (ev / "architecture-invalid.json").write_text(receipt.stdout, encoding="utf-8")
        result = _evaluate_cli(
            self.ws,
            "full-qa",
            repo=repo,
            evidence=[ev],
            baseline=None,
            candidate=candidate,
        )
        self.assertEqual(result.returncode, 1)
        ledger = json.loads(result.stdout)
        gate = _gate(ledger, "architecture-dependency")
        self.assertEqual(gate["status"], "FAIL")
        self.assertEqual(ledger["verdict"], "FAIL")

    def test_invalid_migration_blocks_database_gate(self) -> None:
        tmp_root = Path(tempfile.mkdtemp(prefix="ci-governance-invalid-db-"))
        self.addCleanup(shutil.rmtree, tmp_root, True)
        migrations = tmp_root / "migrations"
        shutil.copytree(ROOT / "tests" / "fixtures" / "database_governance" / "generic" / "migrations", migrations)
        manifest = _load_json(ROOT / "tests" / "fixtures" / "database_governance" / "generic" / "manifest.json")
        # Tamper the migration content so manifest digest/ordering validation fails.
        (migrations / "0002_add_index.sql").write_text(
            "BEGIN;\nCREATE TABLE broken (;\nCOMMIT;\n", encoding="utf-8"
        )
        manifest_path = tmp_root / "manifest.json"
        _write_json(manifest_path, manifest)
        candidate = "a" * 40
        proc = _run(
            [
                sys.executable,
                "-m",
                "tools.database_governance",
                "validate",
                "--profile",
                "generic-postgres",
                "--manifest",
                str(manifest_path),
                "--migrations-dir",
                str(migrations),
                "--source-sha",
                candidate,
                "--baseline-sha",
                "b" * 40,
                "--observed-at",
                OBSERVED,
            ]
        )
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        receipt = json.loads(proc.stdout)
        self.assertEqual(receipt["status"], "FAIL")
        ev = tmp_root / "evidence"
        ev.mkdir()
        _write_json(ev / "database-invalid.json", receipt)
        # Plain directory evaluation with explicit candidate SHA (no git HEAD check).
        result = _evaluate_cli(
            self.ws,
            "full-qa",
            repo=tmp_root,
            evidence=[ev],
            baseline="b" * 40,
            candidate=candidate,
        )
        self.assertEqual(result.returncode, 1)
        ledger = json.loads(result.stdout)
        gate = _gate(ledger, "database-migration")
        self.assertEqual(gate["status"], "FAIL")
        self.assertEqual(ledger["verdict"], "FAIL")

    def test_coverage_regression_blocks_full_coverage_gate(self) -> None:
        tmp_root = Path(tempfile.mkdtemp(prefix="ci-governance-coverage-regression-"))
        self.addCleanup(shutil.rmtree, tmp_root, True)
        baseline_sha = "1" * 40
        candidate = "2" * 40
        baseline_proc = _run(
            [
                sys.executable,
                "-m",
                "tools.coverage_governance",
                "--report",
                str(ROOT / "tests" / "fixtures" / "coverage_governance" / "coverage_py_with_sha.json"),
                "--project-id",
                "fixture",
                "--repository-id",
                "fixture",
                "--source-sha",
                baseline_sha,
                "--observed-at",
                OBSERVED,
            ]
        )
        self.assertEqual(baseline_proc.returncode, 0, baseline_proc.stderr)
        baseline_receipt = json.loads(baseline_proc.stdout)
        self.assertEqual(baseline_receipt["status"], "PASS")
        baseline_path = tmp_root / "baseline-coverage.json"
        _write_json(baseline_path, baseline_receipt)
        candidate_proc = _run(
            [
                sys.executable,
                "-m",
                "tools.coverage_governance",
                "--report",
                str(ROOT / "tests" / "fixtures" / "coverage_governance" / "coverage_py_report.json"),
                "--project-id",
                "fixture",
                "--repository-id",
                "fixture",
                "--source-sha",
                candidate,
                "--baseline-sha",
                baseline_sha,
                "--baseline-receipt",
                str(baseline_path),
                "--observed-at",
                OBSERVED,
            ]
        )
        self.assertIn(candidate_proc.returncode, (0, 1), candidate_proc.stderr)
        receipt = json.loads(candidate_proc.stdout)
        self.assertTrue(receipt["regression_flag"])
        self.assertEqual(receipt["status"], "FAIL")
        ev = tmp_root / "evidence"
        ev.mkdir()
        _write_json(ev / "coverage-regression.json", receipt)
        result = _evaluate_cli(
            self.ws,
            "full-qa",
            repo=tmp_root,
            evidence=[ev],
            baseline=baseline_sha,
            candidate=candidate,
        )
        self.assertEqual(result.returncode, 1)
        ledger = json.loads(result.stdout)
        gate = _gate(ledger, "full-coverage")
        self.assertEqual(gate["status"], "FAIL")
        self.assertIn("COVERAGE_REGRESSION", _blocker_codes(gate))
        self.assertEqual(ledger["verdict"], "FAIL")

    def test_independent_evidence_requires_independent_reviewer(self) -> None:
        tmp_ev = self.ws["tmp"] / "bad-independent-evidence"
        if tmp_ev.exists():
            shutil.rmtree(tmp_ev)
        shutil.copytree(self.ws["evidence_dir"], tmp_ev)
        receipt = _load_json(tmp_ev / "independent-evidence.json")
        receipt["independent"] = False
        receipt["reviewer"] = None
        _write_json(tmp_ev / "independent-evidence.json", receipt)
        proc = _evaluate_cli(self.ws, "full-qa", evidence=[tmp_ev])
        self.assertEqual(proc.returncode, 1)
        ledger = json.loads(proc.stdout)
        gate = _gate(ledger, "independent-evidence")
        self.assertEqual(gate["status"], "FAIL")
        self.assertIn("INDEPENDENT_EVIDENCE_REQUIRED", _blocker_codes(gate))

    def test_runtime_identity_and_release_route_validation(self) -> None:
        tmp_ev = self.ws["tmp"] / "bad-release-evidence"
        if tmp_ev.exists():
            shutil.rmtree(tmp_ev)
        shutil.copytree(self.ws["evidence_dir"], tmp_ev)
        rt = _load_json(tmp_ev / "runtime-identity.json")
        rt["details"] = {"runtime_identity": {"image": "fixture/runtime:1.0.0", "digest": "not-a-digest"}}
        _write_json(tmp_ev / "runtime-identity.json", rt)
        route = _load_json(tmp_ev / "release-route.json")
        route["details"] = {
            "release_route": {
                "route": "new-duplicate-deploy",
                "authorized": False,
                "protected": False,
                "duplicate_deployment_route": True,
            }
        }
        _write_json(tmp_ev / "release-route.json", route)
        proc = _evaluate_cli(self.ws, "release", evidence=[tmp_ev])
        self.assertEqual(proc.returncode, 1)
        ledger = json.loads(proc.stdout)
        rt_gate = _gate(ledger, "runtime-identity")
        route_gate = _gate(ledger, "release-route")
        self.assertEqual(rt_gate["status"], "FAIL")
        self.assertIn("RUNTIME_IDENTITY_INCOMPLETE", _blocker_codes(rt_gate))
        self.assertEqual(route_gate["status"], "FAIL")
        self.assertIn("RELEASE_ROUTE_UNAUTHORIZED", _blocker_codes(route_gate))

    def test_environment_mismatch_blocks_prior_reuse(self) -> None:
        full = _evaluate_cli(self.ws, "full-qa")
        self.assertEqual(full.returncode, 0, full.stderr)
        prior = self.ws["tmp"] / "prior-env-ledger.json"
        _write_json(prior, json.loads(full.stdout))
        release_ev = self.ws["tmp"] / "release-env-ev"
        release_ev.mkdir(exist_ok=True)
        for name in (
            "canon-diff.json",
            "runtime-identity.json",
            "release-route.json",
            "schema-compatibility.json",
        ):
            shutil.copyfile(self.ws["evidence_dir"] / name, release_ev / name)
        proc = _evaluate_cli(
            self.ws,
            "release",
            evidence=[release_ev],
            prior=[prior],
            environment="production",
        )
        self.assertEqual(proc.returncode, 1)
        ledger = json.loads(proc.stdout)
        gate = _gate(ledger, "canon-contracts")
        self.assertEqual(gate["status"], "BLOCKED")
        self.assertIn("ENVIRONMENT_INCOMPATIBLE", _blocker_codes(gate))
        self.assertFalse(gate["reused"])


class ConfigAndErrorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ws = _build_workspace()
        cls.addClassCleanup(shutil.rmtree, cls.ws["tmp"], True)

    def test_exit_code_2_for_config_and_input_errors(self) -> None:
        bad_config = self.ws["tmp"] / "bad-config.json"
        bad_config.write_text("{not json", encoding="utf-8")
        proc = _run(
            [
                sys.executable,
                "-m",
                "tools.ci_governance",
                "evaluate",
                "--repo-root",
                str(self.ws["repo"]),
                "--profile",
                "release",
                "--baseline-sha",
                self.ws["baseline"],
                "--candidate-sha",
                self.ws["candidate"],
                "--config",
                str(bad_config),
            ]
        )
        self.assertEqual(proc.returncode, 2)
        err = json.loads(proc.stderr)
        self.assertEqual(err["schema"], cg.SCHEMA_ERROR)
        self.assertEqual(err["code"], "INVALID_CONFIG")

        missing_ev = self.ws["tmp"] / "does-not-exist"
        proc2 = _evaluate_cli(self.ws, "full-qa", evidence=[missing_ev])
        self.assertEqual(proc2.returncode, 2)
        self.assertEqual(json.loads(proc2.stderr)["code"], "EVIDENCE_PATH_MISSING")

        proc3 = _run(
            [
                sys.executable,
                "-m",
                "tools.ci_governance",
                "evaluate",
                "--repo-root",
                str(self.ws["repo"]),
                "--profile",
                "release",
                "--candidate-sha",
                "not-a-sha",
            ]
        )
        self.assertEqual(proc3.returncode, 2)
        self.assertEqual(json.loads(proc3.stderr)["code"], "INVALID_CANDIDATE_SHA")

        proc4 = _run(
            [
                sys.executable,
                "-m",
                "tools.ci_governance",
                "evaluate",
                "--repo-root",
                str(self.ws["repo"]),
                "--profile",
                "unknown-profile",
            ]
        )
        self.assertEqual(proc4.returncode, 2)

    def test_config_cannot_demote_required_release_gate(self) -> None:
        config = {
            "schema": cg.SCHEMA_CONFIG,
            "version": 1,
            "gates": {"independent-evidence": {"required": False}},
        }
        path = self.ws["tmp"] / "demote-config.json"
        _write_json(path, config)
        proc = _evaluate_cli(self.ws, "release", config=path)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stderr)["code"], "REQUIRED_GATE_DEMOTION_FORBIDDEN")

    def test_prior_ledger_only_for_release_and_missing_prior_error(self) -> None:
        missing = self.ws["tmp"] / "missing-ledger.json"
        proc = _evaluate_cli(self.ws, "full-qa", prior=[missing])
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stderr)["code"], "PRIOR_LEDGER_PROFILE_UNSUPPORTED")
        proc2 = _evaluate_cli(self.ws, "release", prior=[missing])
        self.assertEqual(proc2.returncode, 2)
        self.assertEqual(json.loads(proc2.stderr)["code"], "PRIOR_LEDGER_NOT_FOUND")

    def test_configured_command_pass_and_fail_are_bound_to_candidate(self) -> None:
        marker = self.ws["tmp"] / "command-ran.txt"
        config = {
            "schema": cg.SCHEMA_CONFIG,
            "version": 1,
            "environment": "ci",
            "gates": {
                "canon-contracts": {
                    "commands": [
                        [
                            sys.executable,
                            "-c",
                            "import pathlib,sys; pathlib.Path(sys.argv[1]).write_text('ok'); sys.exit(0)",
                            str(marker),
                        ]
                    ]
                }
            },
        }
        path = self.ws["tmp"] / "command-config.json"
        _write_json(path, config)
        proc = _evaluate_cli(self.ws, "full-qa", evidence=[], config=path)
        self.assertEqual(proc.returncode, 1)
        ledger = json.loads(proc.stdout)
        gate = _gate(ledger, "canon-contracts")
        self.assertEqual(gate["status"], "PASS")
        self.assertEqual(gate["execution"]["mode"], "command")
        self.assertEqual(gate["source_sha"], self.ws["candidate"])
        self.assertTrue(marker.exists())
        self.assertNotIn(str(marker), proc.stdout)
        self.assertEqual(ledger["summary"]["executed_commands"], 1)
        # Remaining required gates have no evidence -> NOT_RUN, never PASS.
        self.assertEqual(ledger["verdict"], "NOT_RUN")

        fail_config = copy.deepcopy(config)
        fail_config["gates"]["canon-contracts"]["commands"] = [
            [sys.executable, "-c", "import sys; sys.exit(1)"]
        ]
        fail_path = self.ws["tmp"] / "command-fail-config.json"
        _write_json(fail_path, fail_config)
        failed = _evaluate_cli(self.ws, "full-qa", evidence=[], config=fail_path)
        self.assertEqual(failed.returncode, 1)
        failed_gate = _gate(json.loads(failed.stdout), "canon-contracts")
        self.assertEqual(failed_gate["status"], "FAIL")
        self.assertIn("COMMAND_FAILED", _blocker_codes(failed_gate))

    def test_change_impact_mapping_does_not_run_unrelated_checks(self) -> None:
        tmp_root = Path(tempfile.mkdtemp(prefix="ci-governance-impact-"))
        self.addCleanup(shutil.rmtree, tmp_root, True)
        repo = tmp_root / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        (repo / "README.md").write_text("fixture\n", encoding="utf-8")
        baseline = _commit_all(repo, "baseline", date="2026-12-23T00:00:00Z")

        # Candidate 1: database migration only.
        (repo / "database" / "migrations").mkdir(parents=True)
        (repo / "database" / "migrations" / "0001_init.sql").write_text(
            "CREATE TABLE items (id TEXT);\n", encoding="utf-8"
        )
        candidate1 = _commit_all(repo, "db change", date="2026-12-23T01:00:00Z")
        plan1 = json.loads(
            _plan_cli(
                {"repo": repo},
                "fast-mr",
                baseline=baseline,
                candidate=candidate1,
            ).stdout
        )
        self.assertEqual([g["id"] for g in plan1["gates"]], ["database-migration"])
        self.assertEqual(plan1["gates"][0]["selected_by"], ["database/migrations/0001_init.sql"])
        self.assertTrue(any(g["id"] == "architecture-dependency" for g in plan1["excluded_gates"]))

        # Candidate 2: Python tool/source change only.
        (repo / "tools").mkdir()
        (repo / "tools" / "sample.py").write_text("def value():\n    return 1\n", encoding="utf-8")
        candidate2 = _commit_all(repo, "tool change", date="2026-12-23T02:00:00Z")
        plan2 = json.loads(
            _plan_cli(
                {"repo": repo},
                "fast-mr",
                baseline=candidate1,
                candidate=candidate2,
            ).stdout
        )
        self.assertEqual(
            [g["id"] for g in plan2["gates"]],
            ["architecture-dependency", "module-boundary", "targeted-tests", "coverage"],
        )
        self.assertNotIn("database-migration", [g["id"] for g in plan2["gates"]])

        # Candidate 3: contract/YAML change only.
        (repo / "contracts").mkdir()
        (repo / "contracts" / "openapi.json").write_text(
            json.dumps({"openapi": "3.0.3"}), encoding="utf-8"
        )
        candidate3 = _commit_all(repo, "contract change", date="2026-12-23T03:00:00Z")
        plan3 = json.loads(
            _plan_cli(
                {"repo": repo},
                "fast-mr",
                baseline=candidate2,
                candidate=candidate3,
            ).stdout
        )
        self.assertEqual(
            [g["id"] for g in plan3["gates"]],
            ["contract-schema", "contract-compatibility"],
        )


if __name__ == "__main__":
    unittest.main()
