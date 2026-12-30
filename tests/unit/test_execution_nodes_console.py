"""Tests for the execution-node monitoring block in AlphaDev Console."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts import alphadev_console as ac
from tests.unit.test_alphadev_console import _load_schema, _validate

ROOT = Path(__file__).resolve().parents[2]
SHA = "a" * 40


class ExecutionNodesConsoleTests(unittest.TestCase):
    def _snapshot(self) -> dict:
        return {
            "schema": "alphadev.execution-nodes/1",
            "observed_at": "2026-12-25T10:20:00Z",
            "source_sha": SHA,
            "nodes": [
                {
                    "node_id": "macbook-pro", "node_label": "MacBook Pro", "placement": "local",
                    "availability": "LOCAL", "ssh_reachable": None, "worker_ready": None,
                    "direct_executor_ready": True,
                    "resources": {"architecture": "UNKNOWN", "cpu_cores": None, "memory_bytes": None,
                                  "memory_available_bytes": None, "storage_available_bytes": None,
                                  "load1": None, "capacity_status": "NOT_MEASURED"},
                    "last_heartbeat_at": "2026-12-25T10:20:00Z",
                    "auth": {"codex": "UNKNOWN", "opencode": "UNKNOWN"},
                    "active_runs": [], "recent_runs": [],
                    "notes": ["Local capacity is not inferred from host hardware in this snapshot."],
                },
                {
                    "node_id": "imac", "node_label": "iMac", "placement": "remote",
                    "availability": "SSH_PASS", "ssh_reachable": True, "worker_ready": False,
                    "direct_executor_ready": True,
                    "resources": {"architecture": "arm64", "cpu_cores": 10, "memory_bytes": 17179869184,
                                  "memory_available_bytes": 5000000000, "storage_available_bytes": 104493031424,
                                  "load1": 1.2, "capacity_status": "OBSERVED"},
                    "last_heartbeat_at": "2026-12-25T10:19:55Z",
                    "auth": {"codex": "logged_in", "opencode": "none"},
                    "active_runs": [{
                        "run_id": "run-1", "task_id": "task-1", "node_id": "imac",
                        "agent_id": "local-master", "role_id": "AD-04", "parent_task_id": None,
                        "session_id": "ses-1", "source_sha": SHA, "status": "RUNNING",
                        "branch": "factory/task-1", "worktree": "/remote/wt",
                        "heartbeat_at": "2026-12-25T10:19:55Z", "elapsed_seconds": 3.2,
                        "commit_sha": None, "log_path": "/remote/task.log", "runner": "sleep",
                        "exit_code": None, "error": "", "queued_at": "2026-12-25T10:19:50Z",
                        "started_at": "2026-12-25T10:19:51Z", "finished_at": None, "delegation_depth": 0,
                    }],
                    "recent_runs": [],
                    "notes": [],
                },
            ],
            "qualification": {"SSH_ACCESS_PASS": True, "REMOTE_EXECUTION_PASS": False},
            "notes": [],
        }

    def test_execution_nodes_block_and_schema_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "execution-nodes.json"
            path.write_text(json.dumps(self._snapshot(), indent=2) + "\n")
            model = ac.build_view_model(execution_nodes_path=path, as_of="2026-12-25T10:30:00Z")
            schema = _load_schema()
            self.assertEqual(_validate(model, schema, schema), [])
            block = model["execution_nodes"]
            self.assertEqual(block["state"], "OK")
            self.assertEqual([n["node_id"] for n in block["nodes"]], ["macbook-pro", "imac"])
            self.assertEqual(block["nodes"][0]["resources"]["capacity_status"], "NOT_MEASURED")
            self.assertIs(block["nodes"][1]["ssh_reachable"], True)
            self.assertIs(block["nodes"][1]["worker_ready"], False)
            self.assertEqual(len(block["active_runs"]), 1)
            run = block["active_runs"][0]
            self.assertEqual((run["task_id"], run["status"], run["runner"]), ("task-1", "RUNNING", "sleep"))
            self.assertEqual(run["log_path"], "/remote/task.log")
            self.assertEqual(block["qualification"]["SSH_ACCESS_PASS"], True)

    def test_disconnected_and_absent_blocks_are_explicit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "execution-nodes.json"
            doc = self._snapshot()
            doc["nodes"][1]["availability"] = "SSH_UNREACHABLE"
            doc["nodes"][1]["ssh_reachable"] = False
            path.write_text(json.dumps(doc))
            model = ac.build_view_model(execution_nodes_path=path, as_of="2026-12-25T10:30:00Z")
            self.assertEqual(model["execution_nodes"]["nodes"][1]["availability"], "SSH_UNREACHABLE")
            self.assertIs(model["execution_nodes"]["nodes"][1]["ssh_reachable"], False)
        absent = ac.build_view_model(as_of="2026-12-25T10:30:00Z")
        self.assertNotIn("execution_nodes", absent)
        js = (ROOT / "console" / "app.js").read_text()
        self.assertGreaterEqual(js.count("renderExecutionNodesBlock(vm.execution_nodes"), 2)


if __name__ == "__main__":
    unittest.main()
