"""Unit tests for canon-aware context assembly and binding (AD-04/AD-05 V4).

Run with ``python3 -m unittest tests.unit.test_governance_context -q``.
Only stdlib/unittest are required; temporalio is stubbed for the build_context
activity test when it is not installed in the system interpreter.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
FACTORY_SRC = ROOT / "factory" / "src"
if str(FACTORY_SRC) not in sys.path:
    sys.path.insert(0, str(FACTORY_SRC))

from agent_factory import governance_context, xplan  # noqa: E402
from agent_factory.models import TaskSpec  # noqa: E402

FIXTURE_REPO = ROOT / "tests" / "fixtures" / "context_continuity" / "repo"
SCHEMA_PATH = ROOT / "contracts" / "agent-context-binding.schema.json"


def git(repo: Path, *args: str) -> str:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "LC_ALL": "C",
    }
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    return proc.stdout.strip()


def make_repo() -> tuple[tempfile.TemporaryDirectory[str], Path, str]:
    tmp = tempfile.TemporaryDirectory(prefix="gov-ctx-")
    repo = Path(tmp.name) / "repo"
    shutil.copytree(FIXTURE_REPO, repo)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "test@example.test")
    git(repo, "config", "user.name", "AlphaDev Test")
    git(repo, "config", "commit.gpgsign", "false")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "fixture initial")
    base_sha = git(repo, "rev-parse", "HEAD")
    return tmp, repo, base_sha


def commit_change(repo: Path, rel: str, text: str, message: str = "change") -> str:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def new_spec(repo: Path, *, task_id: str = "ctx-task", prompt_stage: str = "implement", **overrides) -> TaskSpec:
    params = dict(
        task_id=task_id,
        repo=str(repo),
        agent_steps=[["true"]],
        test_command=["python3", "-m", "unittest", "discover", "-s", "tests", "-q"],
        owned_paths=["src", "tests"],
        base_ref="main",
        prompt_stage=prompt_stage,
        task_brief="Implement the bounded fixture task.",
        project_profile={"team": "platform"},
        acceptance_criteria=["All fixture tests pass", "Only owned paths change"],
        required_tests=["python3 -m unittest tests.test_acceptance -q"],
        canon_refs=[{"id": "roadmap", "path": "docs/roadmap-execution.md"}],
        authorization={"approved_by": "owner", "scope": "local-fixture"},
        agent_id="agent-fixture-1",
        role_id="role-engineer",
        team_id="team-fixture",
        run_id="run-fixture-1",
        session_id="session-fixture-1",
    )
    params.update(overrides)
    return TaskSpec(**params)


def install_temporalio_stub() -> None:
    if "temporalio" in sys.modules:
        return
    try:
        import temporalio  # noqa: F401
        return
    except Exception:
        pass
    temporalio = types.ModuleType("temporalio")
    activity = types.SimpleNamespace(
        defn=lambda fn: fn,
        heartbeat=lambda *args, **kwargs: None,
        info=lambda: types.SimpleNamespace(workflow_id="task-ctx-task"),
    )

    class ApplicationError(RuntimeError):
        def __init__(self, *args, **kwargs):
            super().__init__(*args)
            self.type = kwargs.get("type")
            self.non_retryable = kwargs.get("non_retryable", False)

    exceptions = types.ModuleType("temporalio.exceptions")
    exceptions.ApplicationError = ApplicationError
    temporalio.activity = activity
    temporalio.exceptions = exceptions
    sys.modules["temporalio"] = temporalio
    sys.modules["temporalio.exceptions"] = exceptions


class GovernanceContextTests(unittest.TestCase):
    def test_schema_and_binding_are_aligned(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["schema"]["const"], "alphadev.agent-context-binding/1")
        self.assertIn("canon_refs", schema["required"])
        self.assertIn("acceptance_criteria", schema["required"])
        tmp, repo, base_sha = make_repo()
        self.addCleanup(tmp.cleanup)
        result = governance_context.resolve_context(new_spec(repo), repo_path=repo, base_sha=base_sha)
        binding = result["binding"]
        self.assertEqual(set(binding), set(schema["required"]) | {"model_policy"})
        self.assertIn("model_policy", schema["properties"])
        self.assertEqual(governance_context.validate_binding(binding), [])
        self.assertEqual(binding["verification"]["status"], "PASS")
        self.assertEqual(binding["schema"], "alphadev.agent-context-binding/1")
        self.assertEqual(binding["model_policy"]["status"], "NOT_RUN")

    def test_model_policy_passes_through_taskspec_binding_receipt_and_render(self) -> None:
        tmp, repo, base_sha = make_repo()
        self.addCleanup(tmp.cleanup)
        policy_input = {
            "profile": "specialist",
            "level": "L2",
            "task_class": "code-review",
            "escalation_reason": "high-risk change requires independent review",
            "policy_status": "TARGET_POLICY_UNQUALIFIED",
        }
        spec = new_spec(repo, model_policy=policy_input)
        self.assertTrue(governance_context.uses_governance_context(spec))
        result = governance_context.resolve_context(spec, repo_path=repo, base_sha=base_sha)
        binding = result["binding"]
        policy = binding["model_policy"]
        self.assertEqual(policy["status"], "RESOLVED")
        self.assertEqual(policy["source"], "task_spec")
        self.assertEqual(policy["profile"], "specialist")
        self.assertEqual(policy["level"], "L2")
        self.assertEqual(policy["task_class"], "code-review")
        self.assertEqual(policy["escalation_reason"], policy_input["escalation_reason"])
        self.assertEqual(policy["policy_status"], "TARGET_POLICY_UNQUALIFIED")
        self.assertEqual(governance_context.validate_binding(binding), [])
        self.assertIn("## Model policy", result["rendered"])
        self.assertIn("code-review", result["rendered"])
        receipt = governance_context.binding_receipt(binding, spec=spec)
        self.assertEqual(receipt["model_policy"]["profile"], "specialist")
        self.assertEqual(receipt["task_spec"]["model_policy_input"]["task_class"], "code-review")

        minimal = TaskSpec(
            task_id="policy-only",
            repo=str(repo),
            agent_steps=[["true"]],
            test_command=["true"],
            owned_paths=["src"],
            model_policy={"profile": "execution", "level": "L1", "task_class": "bug-fix"},
        )
        self.assertTrue(governance_context.uses_governance_context(minimal))

        invalid = new_spec(repo, model_policy={"profile": "not-a-profile"})
        with self.assertRaises(governance_context.GovernanceContextError):
            governance_context.resolve_context(invalid, repo_path=repo, base_sha=base_sha)

    def test_resolves_canon_contracts_sql_architecture_coverage_and_prompt_bundle(self) -> None:
        tmp, repo, base_sha = make_repo()
        self.addCleanup(tmp.cleanup)
        result = governance_context.resolve_context(
            new_spec(repo), repo_path=repo, plugin_root=ROOT, base_sha=base_sha)
        binding = result["binding"]
        self.assertEqual(binding["agent_id"], "agent-fixture-1")
        self.assertEqual(binding["role_id"], "role-engineer")
        self.assertEqual(binding["team_id"], "team-fixture")
        self.assertEqual(binding["task_id"], "ctx-task")
        self.assertEqual(binding["run_id"], "run-fixture-1")
        self.assertEqual(binding["session_id"], "session-fixture-1")
        self.assertEqual(binding["base_sha"], base_sha)
        self.assertIsNone(binding["candidate_sha"])
        self.assertEqual(binding["identity_status"], "RESOLVED")
        self.assertEqual(binding["project_profile"]["profile_id"], "backend-hexagonal")
        self.assertEqual(binding["project_profile"]["status"], "RESOLVED")
        self.assertIn("AGENTS.md", {ref["path"] for ref in binding["project_standard"]["files"]})
        self.assertIn("alphadev.yaml", {ref["path"] for ref in binding["project_standard"]["files"]})

        bundle = binding["prompt_bundle"]
        self.assertEqual(bundle["status"], "RESOLVED")
        self.assertEqual(bundle["verification"], "PASS")
        self.assertEqual(bundle["stage"], "implement")
        self.assertEqual(bundle["registry"]["path"], "references/prompts/registry.json")
        self.assertIn(f"@{base_sha}#sha256:", bundle["registry"]["source_ref"])
        self.assertEqual(bundle["primary"]["path"], "references/prompts/stages/implement.md")
        self.assertEqual(bundle["primary"]["status"], "RESOLVED")
        self.assertTrue(bundle["supports"])
        self.assertTrue(bundle["pointers"])

        contracts = binding["contract_revisions"]
        self.assertEqual(contracts["status"], "RESOLVED")
        self.assertEqual(len(contracts["openapi"]), 1)
        self.assertEqual(contracts["openapi"][0]["version"], "2.0.0")
        self.assertEqual(len(contracts["events"]), 1)
        self.assertEqual(contracts["events"][0]["version"], "1.0.0")
        self.assertRegex(contracts["revision"], r"^[0-9a-f]{64}$")
        self.assertEqual(binding["sql_schema_revision"]["status"], "RESOLVED")
        self.assertRegex(binding["sql_schema_revision"]["revision"], r"^[0-9a-f]{64}$")
        self.assertEqual(binding["architecture_profile_revision"]["status"], "RESOLVED")
        self.assertEqual(binding["coverage_policy_revision"]["status"], "RESOLVED")
        self.assertEqual(binding["acceptance_criteria"], [
            "All fixture tests pass", "Only owned paths change"])
        self.assertEqual(binding["acceptance_criteria_status"], "RESOLVED")
        self.assertTrue(binding["required_tests"])
        self.assertEqual(binding["authorization"]["status"], "RESOLVED")
        self.assertEqual(binding["authorization"]["approved_by"], "owner")
        violations = binding["unresolved_governance_violations"]
        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0]["status"], "BASELINED")
        self.assertIn("architecture/dependency-baseline.json", violations[0]["source_ref"])

        # Source metadata uses path@SHA#sha256 and never stores file bodies.
        agents_source = next(s for s in binding["sources"] if s["path"] == "AGENTS.md")
        expected_agents_sha = hashlib.sha256((repo / "AGENTS.md").read_bytes()).hexdigest()
        self.assertEqual(agents_source["sha256"], expected_agents_sha)
        self.assertEqual(agents_source["git_sha"], base_sha)
        self.assertEqual(
            agents_source["git_ref"], f"AGENTS.md@{base_sha}#sha256:{expected_agents_sha}")
        for source in binding["sources"]:
            self.assertNotIn("body", source)
            self.assertNotIn("content", source)
        self.assertNotIn("Fixture Project Agent Contract", json.dumps(binding))

        rendered = result["rendered"]
        for heading in (
            "## Base prompt", "## Project Standard", "## Task Specification",
            "## Acceptance criteria", "## Alpha-Wiki context",
            "## Repo state", "## Governance refs & revisions",
        ):
            self.assertIn(heading, rendered)
        self.assertIn("references/prompts/stages/implement.md", rendered)
        self.assertIn(base_sha, rendered)

        again = governance_context.resolve_context(
            new_spec(repo), repo_path=repo, plugin_root=ROOT, base_sha=base_sha)
        self.assertEqual(again["binding"], binding)
        self.assertEqual(again["rendered"], rendered)

    def test_historical_wiki_context_is_stale_and_non_authoritative(self) -> None:
        tmp, repo, base_sha = make_repo()
        self.addCleanup(tmp.cleanup)
        result = governance_context.resolve_context(
            new_spec(repo), repo_path=repo, base_sha=base_sha)
        binding = result["binding"]
        wiki = binding["alpha_wiki_context"]
        self.assertEqual(wiki["status"], "RESOLVED")
        self.assertEqual(wiki["authority"], "HISTORICAL_NON_AUTHORITATIVE")
        self.assertEqual(wiki["freshness"], "STALE")
        self.assertEqual(len(wiki["files"]), 1)
        self.assertEqual(wiki["files"][0]["freshness"], "STALE")
        self.assertFalse(wiki["files"][0]["authoritative"])
        self.assertEqual(binding["freshness"]["canon_status"], "CURRENT")
        self.assertEqual(binding["freshness"]["wiki_status"], "STALE")
        self.assertEqual(binding["freshness"]["policy"], "current_git_canon_authoritative")
        canon = binding["canon_refs"]
        self.assertTrue(canon)
        self.assertTrue(all(ref["freshness"] == "CURRENT" and ref["authoritative"] for ref in canon))
        rendered = result["rendered"]
        wiki_header = rendered.index("## Alpha-Wiki context (historical, non-authoritative")
        wiki_text = rendered.index("Old remembered API: POST /v0/orders")
        task_header = rendered.index("## Task Specification")
        self.assertLess(task_header, wiki_header)
        self.assertLess(wiki_header, wiki_text)
        self.assertIn("STALE", rendered[wiki_header:wiki_text])
        self.assertIn("2.0.0", rendered)

    def test_missing_refs_are_explicit_unknown_not_run(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="gov-min-")
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name) / "repo"
        repo.mkdir()
        (repo / "AGENTS.md").write_text("# Minimal contract\n", encoding="utf-8")
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.email", "t@example.test")
        git(repo, "config", "user.name", "T")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "minimal")
        base_sha = git(repo, "rev-parse", "HEAD")
        spec = TaskSpec(
            task_id="min-task", repo=str(repo), agent_steps=[["true"]],
            test_command=["true"], owned_paths=["src"], base_ref="main",
            task_brief="Minimal repo without canon extras.",
        )
        result = governance_context.resolve_context(
            spec, repo_path=repo, plugin_root=repo, base_sha=base_sha)
        binding = result["binding"]
        self.assertEqual(binding["repo_state"]["status"], "RESOLVED")
        self.assertEqual(binding["project_standard"]["status"], "RESOLVED")
        self.assertEqual(binding["prompt_bundle"]["status"], "UNKNOWN")
        self.assertEqual(binding["prompt_bundle"]["verification"], "NOT_RUN")
        self.assertIsNone(binding["prompt_bundle"]["registry"])
        self.assertEqual(binding["contract_revisions"]["status"], "UNKNOWN")
        self.assertEqual(binding["contract_revisions"]["openapi"], [])
        self.assertEqual(binding["contract_revisions"]["events"], [])
        self.assertIsNone(binding["contract_revisions"]["revision"])
        self.assertIn("NOT_RUN", binding["contract_revisions"]["detail"])
        for key in ("sql_schema_revision", "architecture_profile_revision",
                    "coverage_policy_revision"):
            self.assertEqual(binding[key]["status"], "UNKNOWN")
            self.assertEqual(binding[key]["files"], [])
            self.assertIsNone(binding[key]["revision"])
            self.assertIn("NOT_RUN", binding[key]["detail"])
        self.assertEqual(binding["alpha_wiki_context"]["status"], "UNKNOWN")
        self.assertEqual(binding["alpha_wiki_context"]["freshness"], "NOT_RUN")
        self.assertEqual(binding["acceptance_criteria_status"], "UNKNOWN")
        self.assertEqual(binding["verification"]["status"], "PARTIAL")
        for missing_id in (
            "prompt_bundle", "contract_revisions", "sql_schema_revision",
            "architecture_profile_revision", "coverage_policy_revision",
            "alpha_wiki_context", "acceptance_criteria",
        ):
            self.assertIn(missing_id, binding["verification"]["missing"])
        check_map = {item["id"]: item for item in binding["verification"]["checks"]}
        self.assertEqual(check_map["prompt_bundle"]["status"], "UNKNOWN")
        self.assertIn("NOT_RUN", check_map["contract_revisions"]["detail"])
        self.assertEqual(governance_context.validate_binding(binding), [])

    def test_sanitizes_secrets_and_limits_content(self) -> None:
        tmp, repo, base_sha = make_repo()
        self.addCleanup(tmp.cleanup)
        fake_sk = "sk-testsecret1234567890abcdef"
        fake_password = "supersecretpassword42"
        huge = "A" * 40000
        agents_text = (
            "# Contract with secret-like sample\n"
            f"api_key = {fake_sk}\n"
            f"password: {fake_password}\n"
            "-----BEGIN PRIVATE KEY-----\nMIIBOgIBAAJBAKfake\n-----END PRIVATE KEY-----\n"
            f"{huge}\n"
        )
        wiki_text = (
            "# Wiki\n"
            f"token={fake_sk}\n"
            f"{huge}\n"
        )
        commit_change(repo, "AGENTS.md", agents_text, "agents secret fixture")
        new_sha = commit_change(repo, "wiki/graph/context_brief.md", wiki_text, "wiki secret fixture")
        old_env = os.environ.get("FACTORY_TEST_SECRET")
        os.environ["FACTORY_TEST_SECRET"] = "env-secret-value-never-print"
        self.addCleanup(lambda: os.environ.__setitem__("FACTORY_TEST_SECRET", old_env)
                        if old_env is not None else os.environ.pop("FACTORY_TEST_SECRET", None))
        spec = new_spec(
            repo, task_brief=f"Brief with {fake_sk} and API_KEY={fake_password}",
            acceptance_criteria=[f"Criterion with token={fake_sk}", "No out of scope edits"])
        result = governance_context.resolve_context(
            spec, repo_path=repo, plugin_root=ROOT, base_sha=new_sha)
        rendered = result["rendered"]
        serialized_binding = json.dumps(result["binding"])
        for secret in (fake_sk, fake_password, "env-secret-value-never-print",
                       "MIIBOgIBAAJBAKfake"):
            self.assertNotIn(secret, rendered)
            self.assertNotIn(secret, serialized_binding)
        self.assertIn("[REDACTED]", rendered)
        self.assertLessEqual(len(rendered), governance_context.MAX_RENDER_CHARS)
        self.assertIn("[truncated]", rendered)
        self.assertEqual(governance_context.validate_binding(result["binding"]), [])
        # The exact pinned hash still covers the original file bytes.
        agents_source = next(s for s in result["binding"]["sources"] if s["path"] == "AGENTS.md")
        self.assertEqual(
            agents_source["sha256"], hashlib.sha256(agents_text.encode()).hexdigest())

    def test_build_context_legacy_and_enriched_modes(self) -> None:
        install_temporalio_stub()
        from agent_factory import activities
        tmp, repo, base_sha = make_repo()
        self.addCleanup(tmp.cleanup)
        origin = Path(tmp.name) / "origin.git"
        subprocess.run(["git", "clone", "-q", "--bare", str(repo), str(origin)], check=True)
        work_root = Path(tmp.name) / "work"
        state_dir = Path(tmp.name) / "state"
        old_work, old_state = os.environ.get("FACTORY_WORK_ROOT"), os.environ.get("FACTORY_STATE_DIR")
        os.environ["FACTORY_WORK_ROOT"] = str(work_root)
        os.environ["FACTORY_STATE_DIR"] = str(state_dir)
        self.addCleanup(lambda: os.environ.__setitem__("FACTORY_WORK_ROOT", old_work)
                        if old_work is not None else os.environ.pop("FACTORY_WORK_ROOT", None))
        self.addCleanup(lambda: os.environ.__setitem__("FACTORY_STATE_DIR", old_state)
                        if old_state is not None else os.environ.pop("FACTORY_STATE_DIR", None))

        legacy = TaskSpec(
            task_id="legacy-ctx", repo=str(origin), agent_steps=[["true"]],
            test_command=["true"], owned_paths=["src"])
        legacy_result = asyncio.run(activities.build_context(legacy, base_sha))
        self.assertIsNone(legacy_result.binding)
        self.assertEqual({source["path"] for source in legacy_result.sources},
                         {"AGENTS.md", "wiki/graph/context_brief.md"})
        self.assertTrue(legacy_result.text.startswith("# Task legacy-ctx\n"))
        self.assertEqual(
            (work_root / "legacy-ctx" / "context.md").read_text(encoding="utf-8"),
            legacy_result.text)

        enriched = new_spec(origin, plugin_root=str(ROOT))
        enriched.owned_paths = ["src"]
        enriched_result = asyncio.run(activities.build_context(enriched, base_sha))
        self.assertIsNotNone(enriched_result.binding)
        self.assertEqual(governance_context.validate_binding(enriched_result.binding), [])
        self.assertIn("## Base prompt", enriched_result.text)
        self.assertIn("## Project Standard", enriched_result.text)
        self.assertIn("## Task Specification", enriched_result.text)
        self.assertIn("## Acceptance criteria", enriched_result.text)
        self.assertIn("## Alpha-Wiki context", enriched_result.text)
        self.assertIn("## Repo state", enriched_result.text)
        self.assertIn("## Governance refs & revisions", enriched_result.text)
        self.assertGreater(len(enriched_result.sources), 2)
        self.assertTrue(any(s["path"] == "AGENTS.md" for s in enriched_result.sources))
        self.assertEqual(
            (work_root / "ctx-task" / "context.md").read_text(encoding="utf-8"),
            enriched_result.text)

    def test_xplan_preserves_optional_acceptance_criteria(self) -> None:
        snapshot = {
            "schema": xplan.SNAPSHOT_SCHEMA,
            "project": {"id": 1, "name": "Fixture"},
            "issue": {
                "id": 7,
                "identifier": "FIX-7",
                "title": "Add context binding",
                "description": "Preserve acceptance criteria without writes.",
                "columnId": 1,
                "updatedAt": "2026-12-24T00:00:00Z",
                "dependencies": [],
                "required_delivery_level": 3,
                "worker": "opencode",
                "acceptance_criteria": ["Tests pass", "Dry-run stays read-only"],
            },
            "columns": {"TODO": 1, "IN_PROGRESS": 2, "DONE": 3, "REWORK": 4},
            "run_id": "run-7",
            "approved_by": "owner",
        }
        validated = xplan.validate_snapshot(snapshot)
        self.assertEqual(validated["issue"]["acceptance_criteria"],
                         ["Tests pass", "Dry-run stays read-only"])
        bound = xplan.bind_issue(snapshot)
        self.assertEqual(bound["requirements"]["acceptance_criteria"],
                         ["Tests pass", "Dry-run stays read-only"])

        fake_client = types.ModuleType("agent_factory.client")
        fake_client.validate_batch = lambda specs: None
        with mock.patch.dict(sys.modules, {"agent_factory.client": fake_client}):
            spec = xplan.task_spec(
                bound, repo="/tmp/origin.git", agent_steps=[["true"]],
                test_command=["true"], owned_paths=["src"])
        self.assertEqual(spec["acceptance_criteria"],
                         ["Tests pass", "Dry-run stays read-only"])
        plain = {k: v for k, v in snapshot.items() if k != "issue"}
        plain["issue"] = {k: v for k, v in snapshot["issue"].items()
                          if k != "acceptance_criteria"}
        with mock.patch.dict(sys.modules, {"agent_factory.client": fake_client}):
            plain_spec = xplan.task_spec(
                xplan.bind_issue(plain), repo="/tmp/origin.git", agent_steps=[["true"]],
                test_command=["true"], owned_paths=["src"])
        self.assertNotIn("acceptance_criteria", plain_spec)

        invalid = json.loads(json.dumps(snapshot))
        invalid["issue"]["acceptance_criteria"] = ["", "bad"]
        with self.assertRaises(xplan.XPlanError):
            xplan.validate_snapshot(invalid)


if __name__ == "__main__":
    unittest.main()
