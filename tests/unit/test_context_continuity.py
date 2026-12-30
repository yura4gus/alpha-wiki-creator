"""Unit tests for context continuity, delta invalidation and resume gates (AD-04/05 V4).

Run with ``python3 -m unittest tests.unit.test_context_continuity -q``.
Uses only stdlib unittest and temporary local Git repositories; no network or
external services.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FACTORY_SRC = ROOT / "factory" / "src"
if str(FACTORY_SRC) not in sys.path:
    sys.path.insert(0, str(FACTORY_SRC))

from agent_factory import governance_context  # noqa: E402
from agent_factory.models import TaskSpec  # noqa: E402
from tools import context_continuity as cc  # noqa: E402

FIXTURE_REPO = ROOT / "tests" / "fixtures" / "context_continuity" / "repo"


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
    tmp = tempfile.TemporaryDirectory(prefix="ctx-cont-")
    repo = Path(tmp.name) / "repo"
    shutil.copytree(FIXTURE_REPO, repo)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "test@example.test")
    git(repo, "config", "user.name", "AlphaDev Test")
    git(repo, "config", "commit.gpgsign", "false")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "fixture initial")
    return tmp, repo, git(repo, "rev-parse", "HEAD")


def commit_changes(repo: Path, changes: dict[str, str], message: str = "change") -> str:
    for rel, text in changes.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def make_binding(repo: Path, base_sha: str, **overrides):
    params = dict(
        task_id="ctx-cont-task",
        repo=str(repo),
        agent_steps=[["true"]],
        test_command=["python3", "-m", "unittest", "discover", "-s", "tests", "-q"],
        owned_paths=["src", "tests"],
        base_ref="main",
        prompt_stage="implement",
        task_brief="Bounded fixture task with continuity.",
        project_profile={"team": "platform"},
        acceptance_criteria=["All fixture tests pass", "No out-of-scope edits"],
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
    spec = TaskSpec(**params)
    resolved = governance_context.resolve_context(
        spec, repo_path=repo, plugin_root=ROOT, base_sha=base_sha)
    return resolved["binding"]


def assert_no_scoring_keys(test: unittest.TestCase, value) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            test.assertNotIn(str(key).lower(), {"score", "scores", "ranking", "rank", "rating"})
            assert_no_scoring_keys(test, item)
    elif isinstance(value, list):
        for item in value:
            assert_no_scoring_keys(test, item)


class ContextContinuityTests(unittest.TestCase):
    def test_valid_binding_passes_and_historical_wiki_is_stale(self) -> None:
        tmp, repo, base_sha = make_repo()
        self.addCleanup(tmp.cleanup)
        binding = make_binding(repo, base_sha)
        receipt = cc.validate_binding(binding, repo=repo)
        self.assertEqual(receipt["schema"], "alphadev.context-validation-receipt/1")
        self.assertEqual(receipt["kind"], "binding")
        self.assertEqual(receipt["status"], "PASS", receipt["issues"])
        self.assertEqual(receipt["base_sha"], base_sha)
        check_map = {item["id"]: item["status"] for item in receipt["checks"]}
        self.assertEqual(check_map["shape"], "PASS")
        self.assertEqual(check_map["pinned_git_sources"], "PASS")
        self.assertEqual(check_map["wiki_historical_non_authoritative"], "PASS")
        self.assertEqual(check_map["canon_authoritative"], "PASS")
        self.assertEqual(check_map["no_secrets"], "PASS")
        again = cc.validate_binding(binding, repo=repo)
        self.assertEqual(again, receipt)
        assert_no_scoring_keys(self, binding)
        assert_no_scoring_keys(self, receipt)
        # Historical wiki is stale/non-authoritative while Git canon is current.
        self.assertEqual(binding["alpha_wiki_context"]["freshness"], "STALE")
        self.assertEqual(binding["alpha_wiki_context"]["authority"],
                         "HISTORICAL_NON_AUTHORITATIVE")
        self.assertEqual(binding["freshness"]["canon_status"], "CURRENT")
        self.assertEqual(binding["freshness"]["wiki_status"], "STALE")
        tampered = json.loads(json.dumps(binding))
        tampered["binding_id"] = "acb-0000000000000000"
        failed = cc.validate_binding(tampered, repo=repo)
        self.assertEqual(failed["status"], "FAIL")
        self.assertTrue(any("binding_id mismatch" in issue for issue in failed["issues"]))

    def test_checkpoint_and_handoff_create_validate_deterministically(self) -> None:
        tmp, repo, base_sha = make_repo()
        self.addCleanup(tmp.cleanup)
        binding = make_binding(repo, base_sha)
        cp1 = cc.create_checkpoint(binding, note="first checkpoint")
        cp2 = cc.create_checkpoint(binding, note="first checkpoint")
        self.assertEqual(cp1, cp2)
        self.assertEqual(cp1["schema"], "alphadev.context-checkpoint/1")
        self.assertTrue(cp1["checkpoint_id"].startswith("cp-"))
        self.assertEqual(cp1["base_sha"], base_sha)
        self.assertEqual(cp1["binding_id"], binding["binding_id"])
        self.assertEqual(cp1["revisions"]["contract_revisions"]["openapi"][0]["version"], "2.0.0")
        self.assertEqual(cp1["revisions"]["sql_schema_revision"]["status"], "RESOLVED")
        self.assertEqual(cp1["acceptance_gate"]["status"], "PENDING")
        self.assertTrue(cp1["acceptance_gate"]["required"])
        validation = cc.validate_checkpoint(cp1, binding=binding, repo=repo)
        self.assertEqual(validation["status"], "PASS", validation["issues"])
        self.assertEqual(validation, cc.validate_checkpoint(cp2, binding=binding, repo=repo))

        handoff = cc.create_handoff(
            cp1, to_agent="agent-fixture-2", summary="Continue bounded task.",
            next_action="Run the remaining acceptance tests.")
        self.assertEqual(handoff["schema"], "alphadev.context-handoff/1")
        self.assertTrue(handoff["handoff_id"].startswith("ho-"))
        self.assertEqual(handoff["checkpoint_id"], cp1["checkpoint_id"])
        self.assertEqual(handoff["checkpoint_digest"], cp1["digest"])
        self.assertEqual(handoff["revisions_digest"], cp1["revisions_digest"])
        self.assertEqual(handoff["acceptance_gate"], cp1["acceptance_gate"])
        ho_validation = cc.validate_handoff(handoff, checkpoint=cp1, repo=repo)
        self.assertEqual(ho_validation["status"], "PASS", ho_validation["issues"])
        assert_no_scoring_keys(self, cp1)
        assert_no_scoring_keys(self, handoff)
        tampered = dict(handoff)
        tampered["next_action"] = "tampered"
        self.assertEqual(cc.validate_handoff(tampered, checkpoint=cp1)["status"], "FAIL")
        bad_gate = json.loads(json.dumps(handoff))
        bad_gate["acceptance_gate"]["status"] = "PASSED"
        bad_gate = cc._seal(bad_gate)
        gate_validation = cc.validate_handoff(bad_gate, checkpoint=cp1)
        self.assertEqual(gate_validation["status"], "FAIL")
        self.assertTrue(any("acceptance" in issue.lower()
                            for issue in gate_validation["issues"]))

    def test_resume_after_compaction_with_matching_revision_passes(self) -> None:
        tmp, repo, base_sha = make_repo()
        self.addCleanup(tmp.cleanup)
        binding = make_binding(repo, base_sha)
        checkpoint = cc.create_checkpoint(binding)
        receipt = cc.resume(
            checkpoint, repo=repo, head_sha=base_sha, compaction=True,
            new_session_id="session-after-compaction", intent="continue")
        self.assertEqual(receipt["schema"], "alphadev.context-resume/1")
        self.assertEqual(receipt["status"], "PASS", receipt["blockers"])
        self.assertEqual(receipt["decision"], "RESUME")
        self.assertEqual(receipt["context_status"], "CURRENT")
        self.assertFalse(receipt["reconciliation_required"])
        self.assertFalse(receipt["blocked"])
        self.assertFalse(receipt["bypass_attempt"])
        self.assertEqual(receipt["effective_revisions"], checkpoint["revisions"])
        self.assertEqual(receipt["effective_revisions_digest"], checkpoint["revisions_digest"])
        self.assertEqual(
            receipt["effective_revisions"]["contract_revisions"],
            checkpoint["revisions"]["contract_revisions"])
        self.assertEqual(receipt["acceptance_gate"]["status"], "PENDING")
        self.assertTrue(receipt["compaction"])
        self.assertEqual(receipt["identity"]["session_id"], "session-fixture-1")
        self.assertEqual(receipt["identity"]["effective_session_id"], "session-after-compaction")
        self.assertEqual(receipt, cc.resume(
            checkpoint, repo=repo, head_sha=base_sha, compaction=True,
            new_session_id="session-after-compaction", intent="continue"))

        # Matching binding + equal base SHA resumes without stale findings.
        receipt_with_binding = cc.resume(
            checkpoint, repo=repo, head_sha=base_sha, binding=binding, intent="continue")
        self.assertEqual(receipt_with_binding["status"], "PASS", receipt_with_binding["blockers"])
        self.assertEqual(receipt_with_binding["revision_changes"], [])
        self.assertEqual(receipt_with_binding["effective_revisions_digest"],
                         checkpoint["revisions_digest"])

    def test_changed_api_invalidates_stale_consumer_context(self) -> None:
        tmp, repo, base_sha = make_repo()
        self.addCleanup(tmp.cleanup)
        binding = make_binding(repo, base_sha)
        checkpoint = cc.create_checkpoint(binding)
        new_sha = commit_changes(repo, {
            "contracts/openapi.json": json.dumps({
                "openapi": "3.0.3",
                "info": {"title": "Fixture Orders API", "version": "3.0.0"},
                "paths": {"/orders/v2": {"get": {"responses": {"200": {"description": "ok"}}}}},
            }, indent=2) + "\n",
        }, "breaking API change")
        delta = cc.detect_delta(repo, base_sha, new_sha)
        self.assertEqual(delta["status"], "STALE")
        self.assertTrue(delta["requires_reconciliation"])
        self.assertIn("openapi", delta["categories"])
        self.assertIn("contract_revisions.openapi", delta["invalidates"])
        self.assertIn("consumer_compatibility_check", delta["required_checks"])
        self.assertIn("contracts/openapi.json", delta["category_paths"]["openapi"])
        self.assertEqual(delta["old_sha"], base_sha)
        self.assertEqual(delta["new_sha"], new_sha)

        stale_write = cc.resume(checkpoint, repo=repo, head_sha=new_sha, intent="write")
        self.assertEqual(stale_write["status"], "BLOCKED")
        self.assertEqual(stale_write["decision"], "BLOCK")
        self.assertEqual(stale_write["reason_code"], "RECONCILIATION_REQUIRED")
        self.assertEqual(stale_write["context_status"], "STALE")
        self.assertIn("contract_revisions.openapi", stale_write["invalidated"])
        self.assertTrue(stale_write["reconciliation_required"])
        self.assertTrue(stale_write["blocked"])
        self.assertEqual(stale_write["effective_revisions"], checkpoint["revisions"])

        stale_read = cc.resume(checkpoint, repo=repo, head_sha=new_sha, intent="read")
        self.assertEqual(stale_read["status"], "RECONCILE_REQUIRED")
        self.assertEqual(stale_read["decision"], "RECONCILE")
        self.assertFalse(stale_read["blocked"])
        self.assertEqual(stale_read["context_status"], "STALE")

        new_binding = make_binding(repo, new_sha)
        # Even a fresh binding cannot bypass explicit reconciliation for writes.
        blocked_without_reconcile = cc.resume(
            checkpoint, repo=repo, head_sha=new_sha, binding=new_binding, intent="write")
        self.assertEqual(blocked_without_reconcile["status"], "BLOCKED")
        self.assertTrue(any(change["component"] == "contract_revisions"
                            for change in blocked_without_reconcile["revision_changes"]))

        reconciliation = cc.reconcile(checkpoint, new_binding, repo=repo, head_sha=new_sha)
        self.assertEqual(reconciliation["status"], "RECONCILED", reconciliation["issues"])
        self.assertEqual(reconciliation["new_binding_id"], new_binding["binding_id"])
        self.assertEqual(reconciliation["previous_revisions_digest"],
                         checkpoint["revisions_digest"])
        self.assertNotEqual(reconciliation["new_revisions_digest"],
                            checkpoint["revisions_digest"])
        resumed = cc.resume(
            checkpoint, repo=repo, head_sha=new_sha, binding=new_binding,
            intent="write", reconciliation=reconciliation)
        self.assertEqual(resumed["status"], "PASS", resumed["blockers"])
        self.assertTrue(resumed["reconciled"])
        self.assertFalse(resumed["reconciliation_required"])
        self.assertEqual(resumed["context_status"], "CURRENT")
        self.assertEqual(resumed["effective_revisions_digest"],
                         reconciliation["new_revisions_digest"])
        self.assertEqual(
            resumed["effective_revisions"]["contract_revisions"]["openapi"][0]["version"],
            "3.0.0")
        self.assertEqual(
            resumed["effective_revisions"]["contract_revisions"]["revision"],
            new_binding["contract_revisions"]["revision"])
        self.assertEqual(resumed["effective_revisions"], cc.snapshot_revisions(new_binding))

    def test_changed_sql_triggers_dependency_check(self) -> None:
        tmp, repo, base_sha = make_repo()
        self.addCleanup(tmp.cleanup)
        binding = make_binding(repo, base_sha)
        checkpoint = cc.create_checkpoint(binding)
        new_sha = commit_changes(repo, {
            "database/migrations/0002_orders_due.sql": (
                "ALTER TABLE orders ADD COLUMN due_at TEXT;\n"
                "CREATE OR REPLACE FUNCTION order_count() RETURNS INTEGER "
                "LANGUAGE SQL AS $$ SELECT COUNT(*)::INTEGER FROM orders $$;\n"
            ),
        }, "sql migration and function change")
        delta = cc.detect_delta(repo, base_sha, new_sha)
        self.assertEqual(delta["categories"], ["sql"])
        self.assertIn("sql_schema_revision", delta["invalidates"])
        self.assertEqual(delta["required_checks"], ["sql_dependency_check"])
        self.assertEqual(delta["affected_scope"], "sql_dependents")
        self.assertEqual(delta["category_paths"]["sql"],
                         ["database/migrations/0002_orders_due.sql"])
        resumed = cc.resume(checkpoint, repo=repo, head_sha=new_sha, intent="write")
        self.assertEqual(resumed["status"], "BLOCKED")
        self.assertEqual(resumed["reason_code"], "RECONCILIATION_REQUIRED")
        self.assertIn("sql_dependency_check", resumed["required_checks"])
        self.assertIn("sql_schema_revision", resumed["invalidated"])
        propagation = cc.affected_bindings(delta, [checkpoint])
        self.assertEqual(propagation["status"], "PROPAGATED")
        self.assertIn("agent-fixture-1", propagation["affected_agents"])
        entry = propagation["affected"][0]
        self.assertIn("sql_dependency_check", entry["required_checks"])
        self.assertIn("sql_schema_revision", entry["invalidated"])
        self.assertTrue(any(reason.startswith(("references_changed_path:",
                                                "potential_dependent_for:"))
                            for reason in entry["reasons"]))

    def test_changed_architecture_policy_reaches_affected_agents(self) -> None:
        tmp, repo, base_sha = make_repo()
        self.addCleanup(tmp.cleanup)
        binding_a = make_binding(
            repo, base_sha, task_id="ctx-cont-a", agent_id="agent-fixture-1")
        binding_b = make_binding(
            repo, base_sha, task_id="ctx-cont-b", agent_id="agent-fixture-2",
            session_id="session-fixture-2", role_id="role-architect")
        cp_a = cc.create_checkpoint(binding_a)
        cp_b = cc.create_checkpoint(binding_b)
        new_sha = commit_changes(repo, {
            "architecture/module-boundaries.json": json.dumps({
                "schema": "alphadev.module-architecture-policy/v1",
                "policy_id": "fixture-modular",
                "version": 2,
                "status": "PROPOSED",
                "allowed_dependencies": {"domain": ["domain"], "application": ["domain"]},
            }, indent=2) + "\n",
        }, "architecture policy change")
        propagation = cc.propagate_delta(repo, base_sha, new_sha, [cp_a, cp_b, binding_a])
        self.assertEqual(propagation["status"], "PROPAGATED")
        self.assertEqual(propagation["scope"], "all_agents")
        self.assertEqual(propagation["affected_agents"],
                         ["agent-fixture-1", "agent-fixture-2"])
        self.assertEqual(len(propagation["affected"]), 3)
        for entry in propagation["affected"]:
            self.assertIn("architecture_dependency_check", entry["required_checks"])
            self.assertIn("architecture_profile_revision", entry["invalidated"])
            self.assertTrue(any(reason.startswith("global_canon_change:architecture_rules")
                                for reason in entry["reasons"]))
            self.assertTrue(any(reason.startswith(
                "references_changed_path:architecture/module-boundaries.json")
                for reason in entry["reasons"]))
        for checkpoint in (cp_a, cp_b):
            resumed = cc.resume(checkpoint, repo=repo, head_sha=new_sha, intent="write")
            self.assertEqual(resumed["status"], "BLOCKED")
            self.assertIn("architecture_profile_revision", resumed["invalidated"])
            self.assertIn("architecture_dependency_check", resumed["required_checks"])
            self.assertEqual(resumed["context_status"], "STALE")

    def test_acceptance_gate_bypass_attempt_blocked(self) -> None:
        tmp, repo, base_sha = make_repo()
        self.addCleanup(tmp.cleanup)
        binding = make_binding(repo, base_sha)
        checkpoint = cc.create_checkpoint(binding)
        self.assertEqual(checkpoint["acceptance_gate"]["status"], "PENDING")
        bypass = cc.resume(
            checkpoint, repo=repo, head_sha=base_sha, intent="accept",
            compaction=True, new_session_id="compacted-session",
            acceptance_override="PASSED")
        self.assertEqual(bypass["status"], "BLOCKED")
        self.assertEqual(bypass["decision"], "BLOCK")
        self.assertTrue(bypass["bypass_attempt"])
        self.assertIn("ACCEPTANCE_GATE_BYPASS_BLOCKED",
                      [blocker["code"] for blocker in bypass["blockers"]])
        self.assertEqual(bypass["acceptance_gate"]["status"], "PENDING")
        self.assertEqual(bypass["acceptance_gate_effective_status"], "PENDING")
        self.assertEqual(bypass["source"]["digest"], checkpoint["digest"])
        pending = cc.resume(
            checkpoint, repo=repo, head_sha=base_sha, intent="accept",
            compaction=True, new_session_id="compacted-session")
        self.assertEqual(pending["status"], "BLOCKED")
        self.assertEqual(pending["reason_code"], "ACCEPTANCE_GATE_PENDING")
        self.assertEqual(pending["acceptance_gate"]["status"], "PENDING")
        continue_receipt = cc.resume(
            checkpoint, repo=repo, head_sha=base_sha, intent="continue",
            compaction=True, new_session_id="compacted-session")
        self.assertEqual(continue_receipt["status"], "PASS", continue_receipt["blockers"])
        self.assertEqual(continue_receipt["acceptance_gate"]["status"], "PENDING")
        # Acceptance must be recorded explicitly with evidence and exact SHA.
        with self.assertRaises(cc.ContextContinuityError):
            cc.record_acceptance(checkpoint, accepted_by="owner",
                                 evidence_refs=["evidence:tests"], git_sha="0" * 40)
        accepted = cc.record_acceptance(
            checkpoint, accepted_by="owner", evidence_refs=["evidence:tests@sha"],
            git_sha=base_sha)
        self.assertEqual(accepted["acceptance_gate"]["status"], "PASSED")
        self.assertEqual(accepted["acceptance_gate"]["accepted_sha"], base_sha)
        self.assertTrue(accepted["checkpoint_id"].startswith("cp-"))
        self.assertNotEqual(accepted["checkpoint_id"], checkpoint["checkpoint_id"])
        self.assertEqual(cc.validate_checkpoint(accepted, binding=binding, repo=repo)["status"],
                         "PASS")
        resumed = cc.resume(
            accepted, repo=repo, head_sha=base_sha, intent="accept",
            compaction=True, new_session_id="compacted-session")
        self.assertEqual(resumed["status"], "PASS", resumed["blockers"])
        self.assertEqual(resumed["acceptance_gate"]["status"], "PASSED")
        self.assertEqual(resumed["acceptance_gate"]["accepted_sha"], base_sha)
        self.assertFalse(resumed["bypass_attempt"])

    def test_handoff_resume_preserves_revisions_and_gate(self) -> None:
        tmp, repo, base_sha = make_repo()
        self.addCleanup(tmp.cleanup)
        binding = make_binding(repo, base_sha)
        checkpoint = cc.create_checkpoint(binding)
        handoff = cc.create_handoff(
            checkpoint, to_agent="agent-fixture-2", summary="Preserve exact contract revision.",
            next_action="Continue tests without bypassing acceptance gate.",
            evidence_refs=["receipt:ctx-cont-task"])
        receipt = cc.resume(
            handoff, repo=repo, head_sha=base_sha, compaction=True,
            new_session_id="session-handoff-2", intent="continue")
        self.assertEqual(receipt["status"], "PASS", receipt["blockers"])
        self.assertEqual(receipt["source"]["kind"], "handoff")
        self.assertEqual(receipt["source"]["id"], handoff["handoff_id"])
        self.assertEqual(receipt["effective_revisions_digest"], checkpoint["revisions_digest"])
        self.assertEqual(
            receipt["effective_revisions"]["contract_revisions"]["revision"],
            checkpoint["revisions"]["contract_revisions"]["revision"])
        self.assertEqual(receipt["acceptance_gate"], checkpoint["acceptance_gate"])
        blocked = cc.resume(
            handoff, repo=repo, head_sha=base_sha, intent="complete",
            compaction=True, new_session_id="session-handoff-2",
            acceptance_override="PASSED")
        self.assertEqual(blocked["status"], "BLOCKED")
        self.assertTrue(blocked["bypass_attempt"])

    def test_delta_categories_cover_required_canon_surfaces(self) -> None:
        tmp, repo, base_sha = make_repo()
        self.addCleanup(tmp.cleanup)
        new_sha = commit_changes(repo, {
            "AGENTS.md": "# Updated contract\nCurrent canon.\n",
            "alphadev.yaml": 'version: "2"\nprofile: backend-hexagonal\n',
            "contracts/openapi.json": json.dumps({
                "openapi": "3.0.3", "info": {"title": "API", "version": "3.0.0"}, "paths": {}}),
            "contracts/events/order-created.schema.json": json.dumps({
                "$id": "https://fixture.local/events/order-created", "version": "1.1.0"}),
            "database/migrations/0002_add_index.sql": "CREATE INDEX idx_orders_status ON orders(status);\n",
            "src/domain/order.py": "class Order:\n    def total(self) -> int:\n        return 1\n",
            "architecture/module-boundaries.json": json.dumps({
                "schema": "alphadev.module-architecture-policy/v1", "version": 2}),
            "coverage-policy.yaml": 'version: "2"\npolicy: line-and-branch\n',
            "references/prompts/stages/implement.md": "# Implement Stage\nUpdated wrapper.\n",
            "tests/test_acceptance.py": "import unittest\nclass T(unittest.TestCase):\n    pass\n",
            "wiki/graph/context_brief.md": "# Updated history\n",
        }, "multi-surface canon change")
        delta = cc.detect_delta(repo, base_sha, new_sha)
        expected = {
            "agents_standard", "yaml_canon", "openapi", "event_contracts",
            "contracts", "sql", "domain_invariants", "architecture_rules",
            "coverage_policy", "prompt_registry", "acceptance_tests", "wiki_context",
        }
        self.assertTrue(expected.issubset(set(delta["categories"])), delta["categories"])
        for check in (
            "consumer_compatibility_check", "sql_dependency_check",
            "domain_invariant_check", "architecture_dependency_check",
            "context_reload", "coverage_policy_reload", "prompt_bundle_reload",
            "acceptance_recheck", "wiki_context_refresh",
        ):
            self.assertIn(check, delta["required_checks"])
        for component in (
            "contract_revisions.openapi", "contract_revisions.events",
            "sql_schema_revision", "architecture_profile_revision",
            "coverage_policy_revision", "project_standard", "canon_refs",
            "acceptance_criteria", "required_tests", "prompt_bundle",
        ):
            self.assertIn(component, delta["invalidates"])
        self.assertEqual(delta, cc.detect_delta(repo, base_sha, new_sha))
        self.assertTrue(delta["digest"])
        assert_no_scoring_keys(self, delta)

    def test_sanitized_receipts_do_not_leak_secrets(self) -> None:
        tmp, repo, base_sha = make_repo()
        self.addCleanup(tmp.cleanup)
        fake_token = "sk-testsecret1234567890abcdef"
        fake_password = "supersecretpassword42"
        secret_files = {
            "AGENTS.md": f"# Contract\ntoken={fake_token}\npassword={fake_password}\n",
            "wiki/graph/context_brief.md": f"# Wiki\ntoken={fake_token}\n",
        }
        new_sha = commit_changes(repo, secret_files, "secret sanitize fixture")
        old_env = os.environ.get("FACTORY_TEST_SECRET")
        os.environ["FACTORY_TEST_SECRET"] = "env-secret-never-print"
        self.addCleanup(lambda: os.environ.__setitem__("FACTORY_TEST_SECRET", old_env)
                        if old_env is not None else os.environ.pop("FACTORY_TEST_SECRET", None))
        binding = make_binding(
            repo, new_sha, task_brief=f"Brief {fake_token}",
            acceptance_criteria=[f"Criterion password={fake_password}", "Normal criterion"])
        serialized_binding = json.dumps(binding)
        self.assertNotIn(fake_token, serialized_binding)
        self.assertNotIn(fake_password, serialized_binding)
        checkpoint = cc.create_checkpoint(
            binding, note=f"note {fake_token}", evidence_refs=["evidence:ok"])
        handoff = cc.create_handoff(
            checkpoint, to_agent="agent-fixture-2",
            summary=f"summary password={fake_password}", next_action="continue")
        resumed = cc.resume(
            handoff, repo=repo, head_sha=new_sha, intent="continue")
        reconciliation = cc.reconcile(checkpoint, binding, repo=repo, head_sha=new_sha)
        propagation = cc.propagate_delta(repo, base_sha, new_sha, [checkpoint])
        for payload in (checkpoint, handoff, resumed, reconciliation, propagation):
            serialized = json.dumps(payload)
            self.assertNotIn(fake_token, serialized)
            self.assertNotIn(fake_password, serialized)
            self.assertNotIn("env-secret-never-print", serialized)
        self.assertIn("[REDACTED]", checkpoint["note"])
        self.assertIn("[REDACTED]", handoff["summary"])
        self.assertEqual(resumed["status"], "PASS", resumed["blockers"])


if __name__ == "__main__":
    unittest.main()
