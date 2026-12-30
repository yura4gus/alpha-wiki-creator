"""Integrated Factory <-> canon-aware context and continuity scenarios (V6-A08).

Run with::

    python3 -m unittest tests.unit.test_factory_context_integration -v

Uses only stdlib ``unittest`` plus local temporary Git repositories seeded from
the current repository's relevant canonical files. The only runtime dependency
that is unavailable offline (``temporalio``) is stubbed minimally so the real
Factory activities/workflow classes can be imported and exercised locally; no
network, secrets, Temporal server or live X-Plan writes are used.
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import dataclasses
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

from agent_factory import governance_context  # noqa: E402
from agent_factory.models import ContextResult, TaskResult, TaskSpec, TestResult, ReviewResult  # noqa: E402
from tools import context_continuity as cc  # noqa: E402
from tools import prompt_library as pl  # noqa: E402

FIXTURE_REPO = ROOT / "tests" / "fixtures" / "context_continuity" / "repo"
TASKSPEC_FIELDS = [field.name for field in dataclasses.fields(TaskSpec)]
SCHEMA_PATH = ROOT / "factory" / "harness" / "FactoryCoordinatorAgent.schema.json"
HARNESS_MODELS_PATH = ROOT / "factory" / "src" / "agent_factory" / "harness" / "models.py"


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


def init_repo(repo: Path, message: str = "seed") -> str:
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "test@example.test")
    git(repo, "config", "user.name", "AlphaDev Test")
    git(repo, "config", "commit.gpgsign", "false")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def copy_fixture_repo(destination: Path) -> tuple[Path, str]:
    repo = destination / "repo"
    shutil.copytree(FIXTURE_REPO, repo)
    return repo, init_repo(repo, "fixture initial")


def registry_source_paths() -> set[str]:
    registry = json.loads((ROOT / "references" / "prompts" / "registry.json").read_text(encoding="utf-8"))
    paths: set[str] = {"references/prompts/registry.json"}

    def walk(value: object) -> None:
        if isinstance(value, dict):
            if isinstance(value.get("path"), str) and "sha256" in value:
                paths.add(value["path"])
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(registry)
    return paths


def seed_repo_from_current(destination: Path) -> tuple[Path, str]:
    """Create a real Git repo from current repository canon files/commits.

    Copies the current repository's canonical contract/canon/code files and
    every file referenced by the live prompt registry, then adds small
    OpenAPI/event contract and alphadev.yaml fixtures so contract revisions and
    a non-default project profile are resolved too.
    """
    repo = destination / "repo"
    repo.mkdir(parents=True)
    for directory in ("contracts", "database", "architecture", "references/prompts"):
        shutil.copytree(ROOT / directory, repo / directory, dirs_exist_ok=True)
    for rel in (
        "AGENTS.md",
        "pyproject.toml",
        "docs/roadmap-execution.md",
        "docs/architecture/AD-04-AD-05-CONTEXT.md",
        "docs/operations/QUALITY_METRICS.md",
        "wiki/graph/context_brief.md",
        *sorted(registry_source_paths()),
    ):
        source = ROOT / rel
        if source.is_file():
            target = repo / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    (repo / "alphadev.yaml").write_text(
        'version: "1"\nprofile: backend-hexagonal\nproject:\n  name: v6-a08-seeded\n',
        encoding="utf-8",
    )
    (repo / "contracts" / "openapi.json").write_text(json.dumps({
        "openapi": "3.0.3",
        "info": {"title": "V6 Seeded API", "version": "2.0.0"},
        "paths": {"/health": {"get": {"responses": {"200": {"description": "ok"}}}}},
    }, indent=2) + "\n", encoding="utf-8")
    event_path = repo / "contracts" / "events" / "seeded-event.schema.json"
    event_path.parent.mkdir(parents=True, exist_ok=True)
    event_path.write_text(json.dumps({
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://seeded.local/events/seeded-event",
        "title": "SeededEvent",
        "version": "1.0.0",
        "type": "object",
        "properties": {"version": {"const": "1.0.0"}},
    }, indent=2) + "\n", encoding="utf-8")
    return repo, init_repo(repo, "seeded current-repo context baseline")


def commit_change(repo: Path, changes: dict[str, str], message: str,
                  *, base_sha: str | None = None, branch: str | None = None) -> str:
    if branch:
        git(repo, "checkout", "-q", "-B", branch, base_sha or "HEAD")
    for rel, text in changes.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    sha = git(repo, "rev-parse", "HEAD")
    if branch:
        git(repo, "checkout", "-q", "main")
    return sha


def make_spec(repo: Path, *, task_id: str = "v6-a08-task", prompt_stage: str = "plan",
              **overrides) -> TaskSpec:
    params = dict(
        task_id=task_id,
        repo=str(repo),
        agent_steps=[["true"]],
        test_command=["python3", "-m", "unittest", "discover", "-q"],
        owned_paths=["src", "tests"],
        base_ref="main",
        prompt_stage=prompt_stage,
        task_brief="Integrate pinned context and continuity into the Factory.",
        project_profile={"team": "platform"},
        acceptance_criteria=["Pinned context is complete", "Continuity survives restart"],
        required_tests=["python3 -m unittest tests.test_acceptance -q"],
        canon_refs=[{"id": "roadmap", "path": "docs/roadmap-execution.md"},
                    {"id": "agents", "path": "AGENTS.md"}],
        authorization={"approved_by": "owner", "scope": "local-seeded-fixture"},
        agent_id="agent-v6-a08-1",
        role_id="role-engineer",
        team_id="team-platform",
        run_id="run-v6-a08-1",
        session_id="session-v6-a08-1",
    )
    params.update(overrides)
    return TaskSpec(**params)


def ensure_temporalio_stub() -> bool:
    """Install a minimal temporalio stub only when the real package is absent.

    Returns True when the active module is our stub. Existing minimal stubs
    installed by other stdlib tests are upgraded with the workflow/common
    attributes needed to import the real Factory workflows module.
    """
    try:
        import temporalio  # type: ignore

        if not getattr(temporalio, "_v6_a08_stub", False) and hasattr(temporalio, "workflow"):
            return False
    except Exception:
        temporalio = types.ModuleType("temporalio")
        sys.modules["temporalio"] = temporalio

    # Mutate the existing activity object in place: another test may already
    # have imported agent_factory.activities with this object bound to it.
    activity = getattr(temporalio, "activity", None) or sys.modules.get("temporalio.activity")
    if activity is None:
        activity = types.ModuleType("temporalio.activity")
    info_state = {"workflow_id": "task-v6-a08-task"}

    def activity_info():
        return types.SimpleNamespace(workflow_id=info_state["workflow_id"])

    if not hasattr(activity, "defn"):
        activity.defn = lambda fn: fn
    if not hasattr(activity, "heartbeat"):
        activity.heartbeat = lambda *args, **kwargs: None
    activity.info = activity_info
    activity._v6_a08_info_state = info_state

    exceptions = sys.modules.get("temporalio.exceptions") or types.ModuleType("temporalio.exceptions")
    if not hasattr(exceptions, "ApplicationError"):
        class ApplicationError(RuntimeError):
            def __init__(self, *args, **kwargs):
                super().__init__(*args)
                self.type = kwargs.get("type")
                self.non_retryable = kwargs.get("non_retryable", False)
        exceptions.ApplicationError = ApplicationError
    if not hasattr(exceptions, "ActivityError"):
        class ActivityError(RuntimeError):
            def __init__(self, *args, **kwargs):
                super().__init__(*args)
                self.cause = kwargs.get("cause", RuntimeError("stub activity failure"))
                self.activity_type = kwargs.get("activity_type", "activity")
        exceptions.ActivityError = ActivityError
    if not hasattr(exceptions, "is_cancelled_exception"):
        exceptions.is_cancelled_exception = lambda exc: isinstance(exc, asyncio.CancelledError)

    common = sys.modules.get("temporalio.common") or types.ModuleType("temporalio.common")
    if not hasattr(common, "RetryPolicy"):
        class RetryPolicy:
            def __init__(self, **kwargs):
                self.kwargs = kwargs
        common.RetryPolicy = RetryPolicy

    workflow = sys.modules.get("temporalio.workflow") or types.ModuleType("temporalio.workflow")

    def update(fn):
        def validator(_fn):
            return _fn
        fn.validator = validator
        return fn

    workflow.defn = getattr(workflow, "defn", lambda cls: cls)
    workflow.query = getattr(workflow, "query", lambda fn: fn)
    workflow.update = getattr(workflow, "update", update)
    workflow.run = getattr(workflow, "run", lambda fn: fn)
    workflow.unsafe = types.SimpleNamespace(
        imports_passed_through=lambda: contextlib.nullcontext(),
        is_replaying=lambda: False)
    workflow.patched = getattr(workflow, "patched", lambda _patch_id: True)
    workflow.ActivityCancellationType = types.SimpleNamespace(
        WAIT_CANCELLATION_COMPLETED="WAIT_CANCELLATION_COMPLETED")
    workflow.info = lambda: types.SimpleNamespace(workflow_id=info_state["workflow_id"])
    workflow.wait_condition = getattr(workflow, "wait_condition", lambda *a, **k: None)

    async def _no_default_execute_activity(*args, **kwargs):
        raise AssertionError("workflow.execute_activity must be patched by the test")

    workflow.execute_activity = _no_default_execute_activity

    temporalio.activity = activity
    temporalio.exceptions = exceptions
    temporalio.common = common
    temporalio.workflow = workflow
    temporalio._v6_a08_stub = True
    sys.modules["temporalio"] = temporalio
    if isinstance(activity, types.ModuleType):
        sys.modules["temporalio.activity"] = activity
    sys.modules["temporalio.exceptions"] = exceptions
    sys.modules["temporalio.common"] = common
    sys.modules["temporalio.workflow"] = workflow
    return True


def canonical_sha256(value: object) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class FakeWorkflowRuntime:
    """Deterministic in-process stand-in for Temporal workflow primitives."""

    def __init__(self, test: unittest.TestCase, *, base_sha: str, task_id: str,
                 captured_contexts: list[ContextResult],
                 patched_ids: dict[str, bool] | None = None,
                 review_session_id: str = "", review_role_id: str = "",
                 review_label: str = "stub-rule-based"):
        self.test = test
        self.base_sha = base_sha
        self.task_id = task_id
        self.captured_contexts = captured_contexts
        self.patched_ids = dict(patched_ids or {})
        self.review_session_id = review_session_id
        self.review_role_id = review_role_id
        self.review_label = review_label
        self.records: list[tuple[str, dict]] = []
        self._activity_info_state = sys.modules["temporalio"].activity._v6_a08_info_state

    def info(self):
        return types.SimpleNamespace(workflow_id=f"task-{self.task_id}")

    def patched(self, patch_id: str) -> bool:
        return self.patched_ids.get(patch_id, True)

    async def wait_condition(self, predicate, timeout=None):
        return True

    async def execute_activity(self, activity_fn, *args, **kwargs):
        from agent_factory import activities
        name = getattr(activity_fn, "__name__", "")
        call_args = list(kwargs.pop("args", args))
        if name == "load_role_policy_activity":
            return await activities.load_role_policy_activity(*call_args)
        if name == "pin_snapshot":
            return self.base_sha
        if name == "build_context":
            result = await activities.build_context(*call_args)
            self.captured_contexts.append(result)
            return result
        if name == "record_step":
            self._activity_info_state["workflow_id"] = f"task-{self.task_id}"
            self.records.append((call_args[0], json.loads(call_args[1])))
            return await activities.record_step(*call_args)
        if name == "run_tests":
            return TestResult(True, 0, "ok", 0.01)
        if name == "collect_evidence":
            return await activities.collect_evidence(*call_args)
        if name == "review":
            request = call_args[1]
            return ReviewResult("APPROVE", "scoped and tested", self.review_label,
                                request.head_sha, diff_sha256="d" * 64,
                                role_id=self.review_role_id,
                                session_id=self.review_session_id)
        if name == "open_pr":
            request = call_args[1]
            return {"number": 1, "head": f"factory/{self.task_id}",
                    "head_sha": request.head_sha, "title": "factory"}
        if name == "reconcile_dry_run":
            return {"decision": "SKIPPED", "reason": "no xPlan binding supplied",
                    "mode": "dry_run"}
        if name == "cleanup_worktree":
            return await activities.cleanup_worktree(*call_args)
        if name == "finalize_receipt":
            self._activity_info_state["workflow_id"] = f"task-{self.task_id}"
            return await activities.finalize_receipt(*call_args)
        raise AssertionError(f"unexpected workflow activity {name!r}")


class FactoryContextIntegrationTests(unittest.TestCase):
    def test_real_current_repo_binding_and_build_context_record_every_surface(self) -> None:
        ensure_temporalio_stub()
        from agent_factory import activities

        tmp = tempfile.TemporaryDirectory(prefix="v6-a08-real-")
        self.addCleanup(tmp.cleanup)
        repo, base_sha = seed_repo_from_current(Path(tmp.name))
        work_root = Path(tmp.name) / "work"
        state_dir = Path(tmp.name) / "state"
        with mock.patch.dict(os.environ, {
            "FACTORY_WORK_ROOT": str(work_root),
            "FACTORY_STATE_DIR": str(state_dir),
        }):
            spec = make_spec(repo, prompt_stage="plan")
            ctx = asyncio.run(activities.build_context(spec, base_sha))

        # Prompt library itself must verify the seeded registry, and the
        # resolver reports the same primary/registry references.
        verified = pl.verify_registry(root=repo)
        self.assertTrue(verified["ok"], verified["issues"])
        resolved_stage = pl.resolve_stage(spec.prompt_stage, root=repo)
        self.assertEqual(resolved_stage["stage"], "plan")
        self.assertEqual(resolved_stage["base_prompt"]["status"], "RESOLVED")

        binding = ctx.binding
        self.assertIsInstance(binding, dict)
        self.assertEqual(governance_context.validate_binding(binding), [])
        self.assertEqual(binding["schema"], "alphadev.agent-context-binding/1")
        self.assertEqual(binding["base_sha"], base_sha)
        self.assertEqual(binding["repo"], str(repo))
        self.assertEqual(binding["prompt_stage"], "plan")
        for key, expected in (
            ("agent_id", spec.agent_id),
            ("role_id", spec.role_id),
            ("team_id", spec.team_id),
            ("task_id", spec.task_id),
            ("run_id", spec.run_id),
            ("session_id", spec.session_id),
        ):
            self.assertEqual(binding[key], expected)
        self.assertEqual(binding["identity_status"], "RESOLVED")

        # Pinned prompt stage.
        bundle = binding["prompt_bundle"]
        self.assertEqual(bundle["status"], "RESOLVED", bundle.get("detail"))
        self.assertEqual(bundle["verification"], "PASS")
        self.assertEqual(bundle["stage"], "plan")
        self.assertIn(f"@{base_sha}#sha256:", bundle["registry"]["source_ref"])
        self.assertEqual(bundle["registry"]["path"], "references/prompts/registry.json")
        self.assertTrue(bundle["primary"]["source_ref"].startswith("references/prompts/stages/plan.md@"))
        self.assertIn(f"@{base_sha}", bundle["primary"]["source_ref"])
        self.assertEqual(str(bundle["registry"]["version"]), str(verified["registry"]["version"]))
        self.assertIn(
            f"{bundle['primary']['path']}@sha256:{bundle['primary']['sha256']}",
            bundle["pointers"],
        )

        # Project standard + profile.
        standard = binding["project_standard"]
        self.assertEqual(standard["status"], "RESOLVED")
        standard_paths = {ref["path"] for ref in standard["files"]}
        self.assertIn("AGENTS.md", standard_paths)
        self.assertIn("alphadev.yaml", standard_paths)
        self.assertEqual(binding["project_profile"]["profile_id"], "backend-hexagonal")
        self.assertEqual(binding["project_profile"]["status"], "RESOLVED")
        self.assertEqual(binding["project_profile"]["source"], "merged")

        # Contracts, SQL, architecture, coverage, canon refs all pinned at SHA.
        contracts = binding["contract_revisions"]
        self.assertEqual(contracts["status"], "RESOLVED", contracts.get("detail"))
        self.assertEqual([ref["version"] for ref in contracts["openapi"]], ["2.0.0"])
        self.assertEqual([ref["version"] for ref in contracts["events"]], ["1.0.0"])
        for block in (binding["sql_schema_revision"],
                      binding["architecture_profile_revision"],
                      binding["coverage_policy_revision"]):
            self.assertEqual(block["status"], "RESOLVED", block.get("detail"))
            self.assertTrue(block["files"])
            for ref in block["files"]:
                self.assertIn(f"@{base_sha}", ref["source_ref"])
        sql_paths = {ref["path"] for ref in binding["sql_schema_revision"]["files"]}
        self.assertIn("database/alphadev/context/migrations/0001_init.sql", sql_paths)
        arch_paths = {ref["path"] for ref in binding["architecture_profile_revision"]["files"]}
        self.assertIn("architecture/module-boundaries.json", arch_paths)
        coverage_paths = {ref["path"] for ref in binding["coverage_policy_revision"]["files"]}
        self.assertIn("pyproject.toml", coverage_paths)
        canon_contracts = [ref for ref in binding["canon_refs"]
                           if ref["kind"] == "contract"]
        self.assertIn("contracts/agent-context-binding.schema.json",
                      {ref["path"] for ref in canon_contracts})
        self.assertIn("docs/roadmap-execution.md",
                      {ref["path"] for ref in binding["canon_refs"]})
        for ref in binding["canon_refs"]:
            if ref["status"] == "RESOLVED":
                self.assertIn(f"@{base_sha}", ref["source_ref"])

        # Historical Alpha-Wiki is stale/non-authoritative; GitHub canon wins.
        wiki = binding["alpha_wiki_context"]
        self.assertEqual(wiki["authority"], "HISTORICAL_NON_AUTHORITATIVE")
        self.assertEqual(wiki["freshness"], "STALE")
        self.assertTrue(all(ref["authoritative"] is False and ref["freshness"] == "STALE"
                            for ref in wiki["files"]))
        self.assertEqual(binding["freshness"]["policy"], "current_git_canon_authoritative")
        self.assertEqual(binding["freshness"]["wiki_status"], "STALE")
        self.assertEqual(binding["acceptance_criteria"], list(spec.acceptance_criteria))
        self.assertEqual(binding["required_tests"], [
            "python3 -m unittest discover -q", *spec.required_tests])
        self.assertEqual(binding["authorization"]["approved_by"], "owner")
        self.assertEqual(binding["authorization"]["scope"], "local-seeded-fixture")
        self.assertEqual(binding["checkpoint_handoff_ref"]["status"], "NOT_RUN")

        # Rendered context has every required section and pinned reference.
        text = ctx.text
        for heading in (
            "## Base prompt", "## Project Standard", "## Task Specification",
            "## Acceptance criteria", "## Alpha-Wiki context",
            "## Repo state", "## Governance refs & revisions", "## Sources",
        ):
            self.assertIn(heading, text)
        for needle in (
            "Stage: plan", "owned_paths: src, tests",
            "task_brief", spec.task_brief,
            spec.acceptance_criteria[0], spec.acceptance_criteria[1],
            "authorization: RESOLVED by owner scope=local-seeded-fixture",
            f"references/prompts/stages/plan.md@sha256:{bundle['primary']['sha256']}",
            f"contracts/openapi.json@{base_sha}",
            f"contracts/events/seeded-event.schema.json@{base_sha}",
            f"database/alphadev/context/migrations/0001_init.sql@{base_sha}",
            f"architecture/module-boundaries.json@{base_sha}",
            f"pyproject.toml@{base_sha}",
            f"docs/roadmap-execution.md@{base_sha}",
            "HISTORICAL/STALE",
        ):
            self.assertIn(needle, text)
        self.assertIn(f"contracts/agent-context-binding.schema.json@{base_sha}", text)
        self.assertEqual(
            (work_root / spec.task_id / "context.md").read_text(encoding="utf-8"), text)

        # Sources list (recorded by the workflow) covers every role and SHA.
        roles = {source["role"] for source in ctx.sources}
        self.assertTrue({"prompt_registry", "prompt_source", "project_standard",
                         "canon", "contract", "openapi", "event_contract",
                         "sql_migration", "architecture_policy", "coverage_policy",
                         "wiki_context"} <= roles, roles)
        for source in ctx.sources:
            if source.get("source_type") == "git":
                self.assertEqual(source["git_sha"], base_sha)
                self.assertIn(f"@{base_sha}", source["git_ref"])
        self.assertTrue(any(s["path"] == "AGENTS.md" for s in ctx.sources))

        # Binding receipt links to checkpoint digest and records all surfaces.
        receipt = ctx.binding_receipt
        self.assertIsNotNone(receipt)
        self.assertEqual(receipt["schema"], governance_context.RECEIPT_SCHEMA)
        self.assertEqual(receipt["binding_id"], binding["binding_id"])
        self.assertEqual(receipt["binding_digest"], canonical_sha256(binding))
        checkpoint = cc.create_checkpoint(binding)
        self.assertEqual(checkpoint["binding_id"], receipt["binding_id"])
        self.assertEqual(checkpoint["binding_digest"], receipt["binding_digest"])
        self.assertEqual(receipt["identity"]["agent_id"], "agent-v6-a08-1")
        self.assertEqual(receipt["identity"]["session_id"], "session-v6-a08-1")
        self.assertEqual(receipt["prompt_stage"], "plan")
        self.assertEqual(receipt["project_standard"]["status"], "RESOLVED")
        self.assertEqual(receipt["contract_revisions"]["openapi"][0]["path"],
                         "contracts/openapi.json")
        self.assertEqual(receipt["sql_schema_revision"]["files"][0]["sha256"],
                         binding["sql_schema_revision"]["files"][0]["sha256"])
        self.assertTrue(receipt["architecture_profile_revision"]["files"])
        self.assertTrue(receipt["coverage_policy_revision"]["files"])
        self.assertIn("contracts/agent-context-binding.schema.json",
                      {ref["path"] for ref in receipt["canon_refs"]})
        self.assertEqual(receipt["acceptance_criteria"], list(spec.acceptance_criteria))
        self.assertEqual(receipt["authorization"]["scope"], "local-seeded-fixture")
        self.assertEqual(receipt["task_spec"]["owned_paths"], ["src", "tests"])
        self.assertEqual(receipt["task_spec"]["task_brief"], spec.task_brief)
        self.assertEqual(receipt["alpha_wiki_context"]["authority"],
                         "HISTORICAL_NON_AUTHORITATIVE")
        self.assertEqual(receipt["sources_count"], len(ctx.sources))
        serialized = json.dumps(receipt)
        self.assertNotIn("Fixture Project Agent Contract", serialized)

        # A Factory build_context binding keeps the stable repo identity, so a
        # later Git delta propagates to this agent/checkpoint (not skipped due
        # to a worker-local cache path).
        new_sha = commit_change(
            repo,
            {"docs/roadmap-execution.md": (
                (repo / "docs" / "roadmap-execution.md").read_text(encoding="utf-8")
                + "\n<!-- v6-a08 post-binding canon delta -->\n")},
            "v6-a08 post-binding canon delta",
            base_sha=base_sha, branch="delta-from-build-context")
        propagation = cc.propagate_delta(repo, base_sha, new_sha, [checkpoint])
        self.assertEqual(propagation["status"], "PROPAGATED", propagation)
        self.assertEqual(propagation["affected_agents"], ["agent-v6-a08-1"])
        self.assertIn("context_reload", propagation["affected"][0]["required_checks"])
        self.assertIn("canon_refs", propagation["affected"][0]["invalidated"])

    def test_real_repo_continuity_identity_compaction_handoff_and_acceptance_gate(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="v6-a08-cont-")
        self.addCleanup(tmp.cleanup)
        repo, base_sha = seed_repo_from_current(Path(tmp.name))
        spec = make_spec(repo)
        resolved = governance_context.resolve_context(
            spec, repo_path=repo, plugin_root=ROOT, base_sha=base_sha)
        binding = resolved["binding"]
        self.assertEqual(cc.validate_binding(binding, repo=repo)["status"], "PASS")

        checkpoint = cc.create_checkpoint(binding, note="v6 continuity checkpoint",
                                          evidence_refs=["receipt:seed"])
        self.assertEqual(cc.validate_checkpoint(checkpoint, binding=binding, repo=repo)["status"],
                         "PASS")
        for key in ("agent_id", "role_id", "team_id", "task_id", "run_id", "session_id"):
            self.assertEqual(checkpoint[key], binding[key])
        self.assertEqual(checkpoint["acceptance_gate"]["status"], "PENDING")
        self.assertTrue(checkpoint["acceptance_gate"]["required"])

        handoff = cc.create_handoff(
            checkpoint, to_agent="agent-v6-a08-2",
            summary="Continue after simulated session replacement.",
            next_action="Verify acceptance evidence before writes.",
            evidence_refs=["receipt:seed"])
        self.assertEqual(cc.validate_handoff(handoff, checkpoint=checkpoint, repo=repo)["status"],
                         "PASS")
        self.assertEqual(handoff["agent_id"], checkpoint["agent_id"])
        self.assertEqual(handoff["session_id"], checkpoint["session_id"])
        self.assertEqual(handoff["run_id"], checkpoint["run_id"])
        self.assertEqual(handoff["team_id"], checkpoint["team_id"])
        self.assertEqual(handoff["role_id"], checkpoint["role_id"])
        self.assertEqual(handoff["to_agent"], "agent-v6-a08-2")

        # Compaction/session replacement keeps identity, exact revisions and gate.
        resumed = cc.resume(
            handoff, repo=repo, head_sha=base_sha, compaction=True,
            new_session_id="session-v6-a08-replaced", intent="continue")
        self.assertEqual(resumed["status"], "PASS", resumed["blockers"])
        self.assertEqual(resumed["decision"], "RESUME")
        self.assertEqual(resumed["identity"]["agent_id"], "agent-v6-a08-1")
        self.assertEqual(resumed["identity"]["role_id"], "role-engineer")
        self.assertEqual(resumed["identity"]["team_id"], "team-platform")
        self.assertEqual(resumed["identity"]["task_id"], "v6-a08-task")
        self.assertEqual(resumed["identity"]["run_id"], "run-v6-a08-1")
        self.assertEqual(resumed["identity"]["session_id"], "session-v6-a08-1")
        self.assertEqual(resumed["identity"]["effective_session_id"],
                         "session-v6-a08-replaced")
        self.assertTrue(resumed["compaction"])
        self.assertEqual(resumed["effective_revisions_digest"], checkpoint["revisions_digest"])
        self.assertEqual(resumed["acceptance_gate"]["status"], "PENDING")

        # Restart/compaction/override can never pass a pending acceptance gate.
        bypass = cc.resume(
            checkpoint, repo=repo, head_sha=base_sha, compaction=True,
            new_session_id="session-v6-a08-replaced", intent="accept",
            acceptance_override="PASSED")
        self.assertEqual(bypass["status"], "BLOCKED")
        self.assertTrue(bypass["bypass_attempt"])
        self.assertEqual(bypass["context_status"], "CURRENT")
        self.assertIn("ACCEPTANCE_GATE_BYPASS_BLOCKED",
                      [blocker["code"] for blocker in bypass["blockers"]])
        self.assertEqual(bypass["acceptance_gate"]["status"], "PENDING")
        self.assertEqual(bypass["acceptance_gate_effective_status"], "PENDING")
        pending = cc.resume(
            checkpoint, repo=repo, head_sha=base_sha, compaction=True,
            new_session_id="session-v6-a08-replaced", intent="complete")
        self.assertEqual(pending["status"], "BLOCKED")
        self.assertEqual(pending["reason_code"], "ACCEPTANCE_GATE_PENDING")
        handoff_bypass = cc.resume(
            handoff, repo=repo, head_sha=base_sha, compaction=True,
            new_session_id="session-v6-a08-replaced", intent="complete",
            acceptance_override={"status": "PASSED"})
        self.assertEqual(handoff_bypass["status"], "BLOCKED")
        self.assertTrue(handoff_bypass["bypass_attempt"])

        # Acceptance requires explicit evidence and exact SHA.
        with self.assertRaises(cc.ContextContinuityError):
            cc.record_acceptance(checkpoint, accepted_by="owner",
                                 evidence_refs=["tests:pass"], git_sha="0" * 40)
        accepted = cc.record_acceptance(
            checkpoint, accepted_by="owner",
            evidence_refs=["tests:pass@seed", "receipt:seed"], git_sha=base_sha)
        self.assertEqual(accepted["acceptance_gate"]["status"], "PASSED")
        self.assertEqual(accepted["acceptance_gate"]["accepted_sha"], base_sha)
        self.assertNotEqual(accepted["checkpoint_id"], checkpoint["checkpoint_id"])
        self.assertEqual(cc.validate_checkpoint(accepted, binding=binding, repo=repo)["status"],
                         "PASS")
        accepted_resume = cc.resume(
            accepted, repo=repo, head_sha=base_sha, compaction=True,
            new_session_id="session-v6-a08-replaced", intent="accept")
        self.assertEqual(accepted_resume["status"], "PASS", accepted_resume["blockers"])
        self.assertFalse(accepted_resume["bypass_attempt"])
        self.assertEqual(accepted_resume["acceptance_gate"]["status"], "PASSED")
        self.assertEqual(accepted_resume["acceptance_gate"]["accepted_sha"], base_sha)
        accepted_handoff = cc.create_handoff(
            accepted, to_agent="agent-v6-a08-3", next_action="Integrate accepted work.")
        self.assertEqual(accepted_handoff["acceptance_gate"]["status"], "PASSED")
        self.assertEqual(cc.validate_handoff(accepted_handoff, checkpoint=accepted, repo=repo)["status"],
                         "PASS")

    def test_real_repo_delta_categories_invalidate_resume_and_propagate_agents(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="v6-a08-delta-")
        self.addCleanup(tmp.cleanup)
        repo, base_sha = seed_repo_from_current(Path(tmp.name))
        spec_a = make_spec(repo, task_id="v6-a08-task-a", agent_id="agent-v6-a08-a",
                           session_id="session-v6-a08-a")
        spec_b = make_spec(repo, task_id="v6-a08-task-b", agent_id="agent-v6-a08-b",
                           session_id="session-v6-a08-b", role_id="role-architect",
                           run_id="run-v6-a08-2")
        binding_a = governance_context.resolve_context(
            spec_a, repo_path=repo, plugin_root=ROOT, base_sha=base_sha)["binding"]
        binding_b = governance_context.resolve_context(
            spec_b, repo_path=repo, plugin_root=ROOT, base_sha=base_sha)["binding"]
        cp_a = cc.create_checkpoint(binding_a)
        cp_b = cc.create_checkpoint(binding_b)
        self.assertEqual(cp_a["revisions"]["contract_revisions"]["status"], "RESOLVED")
        self.assertEqual(cp_a["revisions"]["sql_schema_revision"]["status"], "RESOLVED")
        self.assertEqual(cp_a["revisions"]["architecture_profile_revision"]["status"], "RESOLVED")
        self.assertEqual(cp_a["revisions"]["coverage_policy_revision"]["status"], "RESOLVED")

        openapi = json.loads((repo / "contracts" / "openapi.json").read_text(encoding="utf-8"))
        openapi["info"]["version"] = "3.0.0"
        architecture = json.loads(
            (repo / "architecture" / "module-boundaries.json").read_text(encoding="utf-8"))
        architecture["version"] = int(architecture.get("version", 1)) + 1
        scenarios = [
            ("contract", {
                "contracts/openapi.json": json.dumps(openapi, indent=2) + "\n",
            }, "openapi", {"consumer_compatibility_check"},
             {"contract_revisions.openapi", "canon_refs"}),
            ("canon", {
                "docs/roadmap-execution.md": (
                    (repo / "docs" / "roadmap-execution.md").read_text(encoding="utf-8")
                    + "\n<!-- v6-a08 delta canon marker -->\n"),
            }, "canon_docs", {"context_reload"}, {"canon_refs"}),
            ("standard", {
                "AGENTS.md": (
                    (repo / "AGENTS.md").read_text(encoding="utf-8")
                    + "\n- v6-a08 delta standard marker\n"),
            }, "agents_standard", {"context_reload"},
             {"project_standard", "canon_refs"}),
            ("sql", {
                "database/alphadev/context/migrations/0002_v6_a08.sql":
                    "ALTER TABLE context_receipts ADD COLUMN canonical_revision TEXT;\n",
            }, "sql", {"sql_dependency_check"}, {"sql_schema_revision"}),
            ("architecture", {
                "architecture/module-boundaries.json": json.dumps(architecture, indent=2) + "\n",
            }, "architecture_rules", {"architecture_dependency_check"},
             {"architecture_profile_revision", "canon_refs"}),
            ("coverage", {
                "pyproject.toml": (
                    (repo / "pyproject.toml").read_text(encoding="utf-8")
                    + "\n[tool.coverage.report]\nfail_under = 81\n"),
            }, "coverage_policy", {"coverage_policy_reload"},
             {"coverage_policy_revision"}),
            ("wiki", {
                "wiki/graph/context_brief.md": (
                    (repo / "wiki" / "graph" / "context_brief.md").read_text(encoding="utf-8")
                    + "\nHistorical note updated after baseline.\n"),
            }, "wiki_context", {"wiki_context_refresh"}, {"alpha_wiki_context"}),
        ]
        current_main = base_sha
        for name, changes, category, checks, invalidated in scenarios:
            sha = commit_change(repo, changes, f"v6-a08 delta {name}",
                                base_sha=base_sha, branch=f"delta-{name}")
            delta = cc.detect_delta(repo, base_sha, sha)
            self.assertIn(category, delta["categories"], name)
            self.assertTrue(checks <= set(delta["required_checks"]), (name, delta["required_checks"]))
            self.assertTrue(invalidated <= set(delta["invalidates"]), (name, delta["invalidates"]))
            self.assertTrue(delta["requires_reconciliation"], name)
            resumed = cc.resume(cp_a, repo=repo, head_sha=sha, intent="write")
            self.assertEqual(resumed["status"], "BLOCKED", name)
            self.assertEqual(resumed["reason_code"], "RECONCILIATION_REQUIRED", name)
            self.assertEqual(resumed["context_status"], "STALE", name)
            self.assertTrue(invalidated <= set(resumed["invalidated"]), (name, resumed["invalidated"]))
            self.assertTrue(checks <= set(resumed["required_checks"]), (name, resumed["required_checks"]))
            self.assertEqual(resumed["effective_revisions_digest"], cp_a["revisions_digest"])
            read_resume = cc.resume(cp_a, repo=repo, head_sha=sha, intent="read")
            self.assertEqual(read_resume["status"], "RECONCILE_REQUIRED", name)
            self.assertFalse(read_resume["blocked"], name)
            if category != "wiki_context":
                propagation = cc.propagate_delta(
                    repo, base_sha, sha, [cp_a, cp_b, binding_a])
                self.assertEqual(propagation["status"], "PROPAGATED", name)
                self.assertTrue({binding_a["agent_id"], binding_b["agent_id"]}
                                <= set(propagation["affected_agents"]), name)
                self.assertEqual(len(propagation["affected"]), 3, name)
                for entry in propagation["affected"]:
                    self.assertTrue(checks <= set(entry["required_checks"]),
                                    (name, entry["required_checks"]))
                    self.assertTrue(invalidated <= set(entry["invalidated"]),
                                    (name, entry["invalidated"]))
                    self.assertEqual(entry["action"],
                                     "reconcile_context_before_write_or_integration")
                    self.assertTrue(entry["reasons"], name)
                # Identity is propagated per affected entry.
                identities = {(e["agent_id"], e["task_id"], e["session_id"], e["run_id"])
                              for e in propagation["affected"]}
                self.assertIn((spec_a.agent_id, spec_a.task_id, spec_a.session_id,
                               spec_a.run_id), identities)
                self.assertIn((spec_b.agent_id, spec_b.task_id, spec_b.session_id,
                               spec_b.run_id), identities)
            else:
                # Wiki context is historical/non-authoritative and does not reach agents.
                self.assertEqual(cc.affected_bindings(delta, [binding_a])["status"],
                                 "NO_AFFECTED_AGENTS")
            self.assertEqual(current_main, base_sha)

    def test_workflow_records_binding_receipt_and_preserves_legacy_mode(self) -> None:
        self.assertTrue(ensure_temporalio_stub())
        from agent_factory import activities, receipts, workflows

        tmp = tempfile.TemporaryDirectory(prefix="v6-a08-wf-")
        self.addCleanup(tmp.cleanup)
        repo, base_sha = copy_fixture_repo(Path(tmp.name))
        work_root = Path(tmp.name) / "work"
        state_dir = Path(tmp.name) / "state"
        with mock.patch.dict(os.environ, {
            "FACTORY_WORK_ROOT": str(work_root),
            "FACTORY_STATE_DIR": str(state_dir),
            "FACTORY_PLUGIN_ROOT": str(ROOT),
        }):
            # Enriched TaskSpec: real build_context + binding receipt + workflow.
            spec = TaskSpec(
                task_id="v6-wf-enriched",
                repo=str(repo),
                agent_steps=[],
                test_command=["true"],
                owned_paths=["src"],
                base_ref="main",
                prompt_stage="implement",
                task_brief="Workflow records binding.",
                project_profile={"team": "platform"},
                acceptance_criteria=["Context binding is receipted"],
                required_tests=["python3 -m unittest -q"],
                canon_refs=[{"id": "roadmap", "path": "docs/roadmap-execution.md"}],
                authorization={"approved_by": "owner", "scope": "workflow"},
                agent_id="agent-wf-1",
                role_id="role-engineer",
                team_id="team-platform",
                run_id="run-wf-1",
                session_id="session-wf-1",
                plugin_root=str(ROOT),
                require_approval=False,
            )
            # (a) Pre-SoD legacy history (no SOD_PATCH_ID marker): a historical
            # non-library role label ("role-engineer") is not re-validated against
            # the current role library during replay; context receipt preserved.
            captured: list[ContextResult] = []
            fake = FakeWorkflowRuntime(
                self, base_sha=base_sha, task_id=spec.task_id,
                captured_contexts=captured,
                patched_ids={workflows.SOD_PATCH_ID: False})
            original_workflow = workflows.workflow
            workflows.workflow = fake
            try:
                result = asyncio.run(
                    workflows.TaskWorkflow()._run(spec, TaskResult(status="RUNNING")))
            finally:
                workflows.workflow = original_workflow
            self.assertEqual(result.status, "PR_OPEN")
            self.assertEqual(len(captured), 1)
            self.assertIsNotNone(captured[0].binding_receipt)
            self.assertEqual(result.context_binding, captured[0].binding_receipt)
            checkpoint = cc.create_checkpoint(captured[0].binding)
            self.assertEqual(result.context_binding["binding_id"], checkpoint["binding_id"])
            self.assertEqual(result.context_binding["binding_digest"],
                             checkpoint["binding_digest"])
            receipt = json.loads(Path(result.receipt_path).read_text(encoding="utf-8"))
            self.assertEqual(receipts.validate(receipt), [])
            context_entry = receipt["entries"]["context"]
            self.assertIn("binding", context_entry)
            self.assertEqual(context_entry["binding"], result.context_binding)
            self.assertEqual(context_entry["binding"]["identity"]["agent_id"], "agent-wf-1")
            self.assertEqual(context_entry["binding"]["identity"]["session_id"],
                             "session-wf-1")
            self.assertEqual(context_entry["sources"], captured[0].sources)
            self.assertTrue(captured[0].sources)

            # (b) Same context inputs on a NEW SoD-enforced workflow history:
            # map implementer to a real role_library role and supply structured
            # reviewer session + independent reviewer role from roles.json.
            sod_spec = dataclasses.replace(
                spec, task_id="v6-wf-sod-enriched", role_id="backend-engineer")
            sod_captured: list[ContextResult] = []
            sod_fake = FakeWorkflowRuntime(
                self, base_sha=base_sha, task_id=sod_spec.task_id,
                captured_contexts=sod_captured,
                patched_ids={workflows.SOD_PATCH_ID: True},
                review_session_id="reviewer-session-sod-1",
                review_role_id="independent-reviewer",
                review_label="independent-reviewer-runtime")
            workflows.workflow = sod_fake
            try:
                sod_result = asyncio.run(
                    workflows.TaskWorkflow()._run(sod_spec, TaskResult(status="RUNNING")))
            finally:
                workflows.workflow = original_workflow
            self.assertEqual(sod_result.status, "PR_OPEN", sod_result.error)
            self.assertEqual(len(sod_captured), 1)
            self.assertEqual(sod_result.context_binding, sod_captured[0].binding_receipt)
            sod_receipt = json.loads(
                Path(sod_result.receipt_path).read_text(encoding="utf-8"))
            self.assertEqual(receipts.validate(sod_receipt), [])
            self.assertEqual(
                sod_receipt["entries"]["context"]["binding"]["identity"]["agent_id"],
                "agent-wf-1")
            self.assertIn("review_audit", sod_receipt["entries"])
            self.assertEqual(
                sod_receipt["entries"]["review_audit"]["reviewer_identity_verified"],
                True)

            # Legacy TaskSpec: no optional context inputs => legacy minimal entry.
            legacy = TaskSpec(
                task_id="v6-wf-legacy",
                repo=str(repo),
                agent_steps=[],
                test_command=["true"],
                owned_paths=["src"],
                base_ref="main",
                require_approval=False,
            )
            legacy_captured: list[ContextResult] = []
            # Legacy TaskSpec shape (no context role/policy inputs) on a new
            # SoD-patched history: minimal context entry keys stay {sources}.
            fake_legacy = FakeWorkflowRuntime(
                self, base_sha=base_sha, task_id=legacy.task_id,
                captured_contexts=legacy_captured,
                patched_ids={workflows.SOD_PATCH_ID: True})
            workflows.workflow = fake_legacy
            try:
                legacy_result = asyncio.run(
                    workflows.TaskWorkflow()._run(legacy, TaskResult(status="RUNNING")))
            finally:
                workflows.workflow = original_workflow
            self.assertEqual(legacy_result.status, "PR_OPEN", legacy_result.error)
            self.assertIsNone(legacy_result.context_binding)
            self.assertIsNone(legacy_captured[0].binding)
            self.assertIsNone(legacy_captured[0].binding_receipt)
            legacy_receipt = json.loads(Path(legacy_result.receipt_path).read_text(encoding="utf-8"))
            self.assertEqual(receipts.validate(legacy_receipt), [])
            legacy_entry = legacy_receipt["entries"]["context"]
            self.assertEqual(set(legacy_entry), {"sources"})
            self.assertEqual({source["path"] for source in legacy_entry["sources"]},
                             {"AGENTS.md", "wiki/graph/context_brief.md"})

    def test_harness_model_and_coordinator_schema_mirror_taskspec_fields(self) -> None:
        tree = ast.parse(HARNESS_MODELS_PATH.read_text(encoding="utf-8"))
        factory_cls = next(node for node in ast.walk(tree)
                           if isinstance(node, ast.ClassDef) and node.name == "FactoryTaskSpec")
        harness_fields = [
            node.target.id for node in factory_cls.body
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
        ]
        self.assertEqual(harness_fields, TASKSPEC_FIELDS)
        self.assertIn("agent_id", harness_fields)
        self.assertIn("role_id", harness_fields)
        self.assertIn("team_id", harness_fields)
        self.assertIn("run_id", harness_fields)
        self.assertIn("session_id", harness_fields)
        self.assertIn("parent_session_id", harness_fields)
        self.assertIn("candidate_sha", harness_fields)
        self.assertIn("model_policy", harness_fields)
        self.assertIn("source_sha", harness_fields)
        self.assertIn("result_destination", harness_fields)

        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        defs = schema["$defs"]
        spec_schema = defs["FactoryTaskSpec"]
        self.assertEqual(list(spec_schema["properties"]), TASKSPEC_FIELDS)
        self.assertEqual(spec_schema["required"], [
            "task_id", "repo", "agent_steps", "test_command", "owned_paths"])
        self.assertEqual(spec_schema["properties"]["prompt_stage"],
                         {"default": "implement", "title": "Prompt Stage", "type": "string"})
        self.assertEqual(spec_schema["properties"]["task_brief"],
                         {"default": "", "title": "Task Brief", "type": "string"})
        for field in ("acceptance_criteria", "required_tests"):
            self.assertEqual(spec_schema["properties"][field]["type"], "array")
            self.assertEqual(spec_schema["properties"][field]["items"], {"type": "string"})
            self.assertNotIn("default", spec_schema["properties"][field])
        self.assertEqual(spec_schema["properties"]["canon_refs"]["items"],
                         {"additionalProperties": True, "type": "object"})
        for field in ("project_profile", "model_policy", "authorization"):
            self.assertEqual(spec_schema["properties"][field]["anyOf"][0],
                             {"additionalProperties": True, "type": "object"})
            self.assertEqual(spec_schema["properties"][field]["anyOf"][1], {"type": "null"})
            self.assertIsNone(spec_schema["properties"][field]["default"])
        for field in ("agent_id", "role_id", "team_id", "run_id", "session_id",
                      "parent_session_id", "checkpoint_ref", "handoff_ref", "candidate_sha"):
            prop = spec_schema["properties"][field]
            self.assertEqual(prop["anyOf"], [{"type": "string"}, {"type": "null"}])
            self.assertIsNone(prop["default"])
        # Coordinator submit_task message carries the same schema end-to-end.
        self.assertEqual(defs["SubmitTask"]["properties"]["spec"]["$ref"],
                         "#/$defs/FactoryTaskSpec")
        self.assertEqual(schema["handlers"]["submit_task"]["input"]["$ref"],
                         "#/$defs/SubmitTask")

        # Optional defaults on TaskSpec preserve legacy constructor behavior.
        legacy = TaskSpec(task_id="t", repo="r", agent_steps=[["true"]],
                          test_command=["true"], owned_paths=["src"])
        self.assertFalse(governance_context.uses_governance_context(legacy))
        self.assertEqual(legacy.prompt_stage, "implement")
        self.assertEqual(legacy.task_brief, "")
        self.assertIsNone(legacy.agent_id)
        self.assertIsNone(legacy.project_profile)
        self.assertEqual(legacy.acceptance_criteria, [])
        self.assertEqual(legacy.canon_refs, [])
        enriched = TaskSpec(task_id="t", repo="r", agent_steps=[["true"]],
                            test_command=["true"], owned_paths=["src"],
                            agent_id="agent-1")
        self.assertTrue(governance_context.uses_governance_context(enriched))


if __name__ == "__main__":
    unittest.main()
