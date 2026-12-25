"""Unit tests for the execution-node port, SSH adapter and delegation gates."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FACTORY_SRC = ROOT / "factory" / "src"
if str(FACTORY_SRC) not in sys.path:
    sys.path.insert(0, str(FACTORY_SRC))

from agent_factory.execution_node import (  # noqa: E402
    DelegationLimitError,
    DuplicateRunError,
    ExecutionNodeError,
    ExecutionNodeTransportError,
    ScopeViolation,
    StaleSourceError,
    TaskAssignment,
    validate_assignment,
    validate_delegation_plan,
)
from agent_factory.execution_node_ssh import SshExecutionNodeAdapter  # noqa: E402
from agent_factory.models import TaskSpec, validate_delegation_specs  # noqa: E402

SHA = "a" * 40
SHA2 = "b" * 40


def assignment(**overrides):
    base = {
        "task_id": "task-1",
        "run_id": "run-1",
        "node_id": "imac",
        "repo": "alpha-wiki-creator",
        "source_sha": SHA,
        "owned_paths": ["app/calc.py"],
        "runner": "unittest",
        "test_module": "tests.test_calc",
        "timeout_seconds": 60,
        "acceptance_criteria": ["tests pass"],
    }
    base.update(overrides)
    return TaskAssignment(**base)


class FakeTransport:
    def __init__(self, responses=None):
        self.responses = responses or {}
        self.calls = []

    def run_script(self, alias, script, timeout=60):
        op = script.splitlines()[0].split(":", 1)[1]
        self.calls.append((alias, op, timeout, script))
        if op in self.responses:
            value = self.responses[op]
            return value(script) if callable(value) else value
        if op == "inspect":
            return json.dumps({
                "ok": True, "node_id": "imac", "node_label": "iMac",
                "observed_at": "2026-12-25T10:00:00Z", "direct_executor_ready": True,
                "worker_ready": False, "worker_detail": "worker absent",
                "resources": {"architecture": "arm64", "cpu_cores": 10, "memory_bytes": 17179869184,
                              "storage_available_bytes": 100, "load1": 0.5},
                "auth": {"codex": {"logged_in": True}, "opencode": {"authenticated_integrations": 0}},
                "tmux_sessions": [], "active_runs": [], "heartbeat": {"observed_at": "2026-12-25T09:59:50Z"},
            })
        if op == "sync":
            return json.dumps({"ok": True, "source_sha": SHA, "repo_path": "/remote/repo.git",
                               "bundle_verified": True, "ref": "refs/heads/main", "previous_main_sha": None})
        if op == "dispatch":
            return json.dumps({"ok": True, "state": {"status": "QUEUED", "run_id": "run-1"}})
        if op == "status":
            return json.dumps({"ok": True, "state": {"status": "PASSED", "run_id": "run-1"}})
        if op == "logs":
            return json.dumps({"ok": True, "state": {"status": "PASSED"}, "log_tail": "ok", "log_bytes": 2,
                               "log_sha256": "0" * 64})
        if op == "cancel":
            return json.dumps({"ok": True, "state": {"status": "CANCELED"}, "already_terminal": False})
        if op == "collect":
            return json.dumps({"ok": True, "state": {"status": "PASSED"}, "log_tail": "ok"})
        if op == "export_bundle":
            return json.dumps({"ok": True, "branch": "factory/task-1", "head_sha": SHA,
                               "bundle_b64": "ZmFrZQ=="})
        raise AssertionError(f"unexpected op {op}")


class ExecutionNodePortTests(unittest.TestCase):
    def test_valid_assignment_normalized_and_bounded_fields(self):
        doc = validate_assignment(assignment(agent_id="agent-1", role_id="AD-04",
                                             delegation_depth=1, max_delegation_depth=2,
                                             parent_task_id="parent-1", parent_run_id="parent-run-1",
                                             acceptance_criteria=["real test passes"]))
        self.assertEqual(doc["schema"], "agent-factory.execution-node/1")
        self.assertEqual(doc["delegation_depth"], 1)
        self.assertEqual(doc["source_sha"], SHA)
        self.assertEqual(doc["owned_paths"], ["app/calc.py"])

    def test_stale_sha_and_unsafe_scope_rejected(self):
        with self.assertRaises(StaleSourceError):
            validate_assignment(assignment(source_sha="HEAD"))
        with self.assertRaises(ScopeViolation):
            validate_assignment(assignment(owned_paths=["../outside"]))
        with self.assertRaises(ScopeViolation):
            validate_assignment(assignment(owned_paths=["/etc/passwd"]))
        with self.assertRaises(ScopeViolation):
            validate_assignment(assignment(runner="shell"))

    def test_delegation_bounds_and_requirements(self):
        with self.assertRaises(DelegationLimitError):
            validate_assignment(assignment(delegation_depth=3, max_delegation_depth=2,
                                           parent_task_id="p", parent_run_id="r"))
        with self.assertRaises(ScopeViolation):
            validate_assignment(assignment(delegation_depth=1, max_delegation_depth=2,
                                           parent_task_id="p"))
        with self.assertRaises(ScopeViolation):
            validate_assignment(assignment(delegation_depth=1, max_delegation_depth=2,
                                           parent_task_id="p", parent_run_id="r",
                                           acceptance_criteria=[]))
        with self.assertRaises(StaleSourceError):
            validate_assignment(assignment(delegation_depth=1, max_delegation_depth=2,
                                           parent_task_id="p", parent_run_id="r",
                                           source_sha=None))

    def test_batch_rejects_duplicates_cycles_and_ownership_overlap(self):
        with self.assertRaises(DuplicateRunError):
            validate_delegation_plan([assignment(), assignment(task_id="task-2", run_id="run-1")])
        a = assignment(task_id="task-a", run_id="run-a", owned_paths=["app/a.py"])
        b = assignment(task_id="task-b", run_id="run-b", owned_paths=["app/a.py"])
        with self.assertRaises(ScopeViolation):
            validate_delegation_plan([a, b])
        # cycle through parent references in one plan
        p = assignment(task_id="p", run_id="rp", delegation_depth=1, parent_task_id="c",
                       parent_run_id="rc", acceptance_criteria=["ok"], max_delegation_depth=2)
        c = assignment(task_id="c", run_id="rc", delegation_depth=1, parent_task_id="p",
                       parent_run_id="rp", acceptance_criteria=["ok"], max_delegation_depth=2)
        with self.assertRaises(DelegationLimitError):
            validate_delegation_plan([p, c])

    def test_adapter_inspect_and_ops_with_fake_transport(self):
        fake = FakeTransport()
        adapter = SshExecutionNodeAdapter("imac", transport=fake)
        snap = adapter.inspect("imac")
        self.assertTrue(snap.ssh_reachable)
        self.assertEqual(snap.resources.cpu_cores, 10)
        self.assertEqual(snap.last_heartbeat_at, "2026-12-25T09:59:50Z")
        self.assertEqual(fake.calls[-1][1], "inspect")

        assignment_doc = validate_assignment(assignment())
        dispatched = adapter.dispatch("imac", assignment_doc)
        self.assertEqual(dispatched["state"]["status"], "QUEUED")
        self.assertEqual(adapter.status("imac", "run-1")["state"]["status"], "PASSED")
        self.assertEqual(adapter.logs("imac", "run-1")["log_tail"], "ok")
        self.assertEqual(adapter.cancel("imac", "run-1")["state"]["status"], "CANCELED")
        self.assertEqual(adapter.collect("imac", "run-1")["state"]["status"], "PASSED")

    def test_adapter_rejects_unknown_node_and_remote_errors(self):
        fake = FakeTransport({"status": json.dumps({"ok": False, "code": "STALE_SOURCE_SHA", "error": "missing"})})
        adapter = SshExecutionNodeAdapter("imac", transport=fake)
        with self.assertRaises(ScopeViolation):
            adapter.cancel("other", "run-1")
        with self.assertRaises(StaleSourceError):
            adapter.status("imac", "run-1")
        broken = SshExecutionNodeAdapter("imac", transport=object())
        snap = broken.inspect("imac")
        self.assertFalse(snap.ssh_reachable)
        self.assertEqual(snap.access, "SSH_UNREACHABLE")

    def test_adapter_sync_source_builds_bundle_from_temp_ref(self):
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
            (repo / "a.txt").write_text("a\n")
            subprocess.run(["git", "-C", str(repo), "add", "a.txt"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "seed"], check=True)
            sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                                 capture_output=True, text=True, check=True).stdout.strip()
            fake = FakeTransport()
            adapter = SshExecutionNodeAdapter("imac", transport=fake)
            result = adapter.sync_source("imac", str(repo), sha)
            self.assertTrue(result.ok)
            self.assertTrue(result.bundle_verified)
            op, script = fake.calls[-1][1], fake.calls[-1][3]
            self.assertEqual(op, "sync")
            self.assertIn(sha, script)
            with self.assertRaises(StaleSourceError):
                adapter.sync_source("imac", str(repo), "c" * 40)


class TaskSpecDelegationTests(unittest.TestCase):
    def _spec(self, **kw):
        base = dict(task_id="t1", repo="/tmp/repo.git",
                    agent_steps=[["true"]], test_command=["true"], owned_paths=["app/a.py"])
        base.update(kw)
        return TaskSpec(**base)

    def test_legacy_spec_still_valid(self):
        validate_delegation_specs([self._spec()])

    def test_delegated_spec_requires_explicit_fields(self):
        # missing agent/acceptance rejected
        with self.assertRaises(ValueError):
            validate_delegation_specs([self._spec(source_sha=SHA, execution_node="imac",
                                                  parent_task_id="p", parent_run_id="pr",
                                                  delegation_depth=1, max_delegation_depth=2,
                                                  result_destination="local")])
        # valid
        validate_delegation_specs([self._spec(source_sha=SHA, execution_node="imac",
                                              parent_task_id="p", parent_run_id="pr",
                                              delegation_depth=1, max_delegation_depth=2,
                                              agent_id="a", role_id="AD-04",
                                              acceptance_criteria=["ok"], result_destination="local")])


if __name__ == "__main__":
    unittest.main()
