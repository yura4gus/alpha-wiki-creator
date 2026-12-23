"""Focused tests for the read-only AlphaDev Analytics snapshot collector (A07.3)."""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from scripts import alphadev_analytics as analytics

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "contracts" / "alphadev-analytics.schema.json"
NOW = "2026-12-23T21:00:00Z"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _git(repo: Path, *args: str, date: str | None = None) -> str:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    if date:
        env["GIT_AUTHOR_DATE"] = date
        env["GIT_COMMITTER_DATE"] = date
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True, capture_output=True, text=True, env=env,
    )
    return result.stdout.strip()


def _make_git_repo(repo: Path, files: dict[str, str], message: str = "initial commit",
                   date: str | None = "2026-12-20T10:00:00+00:00") -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "analytics-test@example.test")
    _git(repo, "config", "user.name", "Analytics Test")
    for name, content in files.items():
        _write(repo / name, content)
        _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", message, date=date)
    return _git(repo, "rev-parse", "HEAD")


def _make_fixture(root: Path) -> dict[str, Path]:
    root.mkdir(parents=True, exist_ok=True)
    repo = root / "repo"
    repo_head = _make_git_repo(repo, {"src/app.py": "line1\nline2\n"})
    workspace = root / "post-v46-acceptance-20261223"
    workspace.mkdir(parents=True, exist_ok=True)
    _write_json(workspace / "pipeline.json", {
        "id": 3237228430, "status": "success", "ref": "backend-v1.0.19",
        "sha": "011aa204bbfa925d362e78a926efcaaf85f53561",
        "source": "push", "finished_at": "2026-12-23T05:27:41.937Z",
    })
    # X-Plan board snapshot
    xplan = workspace / "xplan"
    _write_json(xplan / "project.json", {
        "project": {"key": "X2B", "name": "X2B"},
        "labels": [{"id": 1, "name": "backend"}, {"id": 2, "name": "security"}],
        "customFields": [],
    })
    _write_json(xplan / "board-after-r9-closure.json", [
        {
            "id": 637, "identifier": "X2B-69", "title": "CI toolchain task",
            "column": {"name": "Todo", "stateType": "unstarted"},
            "columnId": 7, "archived": False,
            "createdAt": "2026-11-20T21:00:00.666Z",
            "updatedAt": "2026-11-20T23:09:07.414Z",
            "statusSince": "2026-11-20T23:09:07.442Z",
            "completedAt": None, "labelIds": [], "parentId": None,
        },
        {
            "id": 638, "identifier": "X2B-100", "title": "Done board task",
            "column": {"name": "Done", "stateType": "completed"},
            "archived": False, "createdAt": "2026-12-20T10:00:00.000Z",
            "updatedAt": "2026-12-23T10:00:00.000Z",
            "completedAt": "2026-12-23T10:00:00.000Z", "labelIds": [1],
        },
        {
            "id": 639, "identifier": "X2B-101", "title": "Active board task",
            "column": {"name": "In Progress", "stateType": "started"},
            "archived": False, "createdAt": "2026-12-22T10:00:00.000Z",
            "updatedAt": "2026-12-23T11:00:00.000Z", "completedAt": None,
        },
        {
            "id": 640, "identifier": "X2B-102", "title": "Backlog board task",
            "column": {"name": "Backlog", "stateType": "backlog"},
            "archived": False, "createdAt": "2026-12-22T10:00:00.000Z",
            "updatedAt": "2026-12-23T12:00:00.000Z", "completedAt": None,
        },
    ])
    # Benchmark arm repo with exact baseline..candidate diff
    bench = root / "bench-x2b-69-20261223"
    arm_repo = bench / "worktrees" / "arm-a"
    baseline = _make_git_repo(arm_repo, {"src/tool.py": "one\n"}, message="base", date="2026-12-23T10:00:00+00:00")
    _write(arm_repo / "src/tool.py", "one\ntwo\n")
    _write(arm_repo / "infra/ci/new.sh", "#!/bin/sh\necho hi\n")
    _git(arm_repo, "add", "src/tool.py", "infra/ci/new.sh")
    _git(arm_repo, "commit", "-q", "-m", "CI-04 candidate", date="2026-12-23T11:00:00+00:00")
    candidate = _git(arm_repo, "rev-parse", "HEAD")
    session_id = "ses_arm_a"
    comparison = {
        "schema": "bench.x2b69-comparison/v1",
        "benchmark_id": "BENCH-06",
        "generated_at_utc": "2026-12-23T18:08:44Z",
        "task": {"issue": "X2B-69", "baseline_sha": baseline, "task_brief": "task-brief.md"},
        "model": "opencode-go/deepseek-v4.1-flash variant max",
        "arms": [{
            "arm": "arm-a", "session_id": session_id,
            "model": {"id": "deepseek-v4.1-flash", "providerID": "opencode-go", "variant": "max"},
            "wall_seconds": 340.529, "time_to_first_edit_seconds": 182.367,
            "tokens": {
                "uncached_input": 123501, "output": 22768, "reasoning": 23972,
                "cache_read": 2128384, "total_combined_input_output_reasoning": 170241,
            },
            "provider_cost_reported": 0,
            "provider_cost_status": "UNKNOWN (stored 0; actual billing not reported)",
            "tool_calls": 59, "messages": 29,
            "candidate_sha": candidate, "blind_label": "c1",
            "oracle": {"status": "PASS", "passed": 9, "total": 9, "file": "evidence/oracle-arm-a.json"},
            "blind_review": {"arm": "arm-a", "verdict": "ACCEPT", "rank": 1, "notes": "strong"},
            "files_changed": 2, "loc_added": 3, "loc_deleted": 0,
        }],
        "oracle_summary": {"arm-a": "PASS 9/9"},
        "blind_review": {"c1": {"arm": "arm-a", "verdict": "ACCEPT", "rank": 1}},
        "decision": {"provider_selection_for_this_task_class": "RETAIN_NATIVE_BASELINE"},
        "caveats": ["n=1 per arm; screening only, not statistical proof", "provider cost unknown; stored cost 0"],
        "evidence_root": str(bench),
    }
    _write_json(bench / "BENCH-06" / "comparison.json", comparison)
    _write_json(bench / "evidence" / "oracle-arm-a.json", {
        "schema": "bench.x2b69-oracle/v1", "task": "X2B-69",
        "baseline_sha": baseline, "candidate_head": candidate,
        "checked_at_utc": "2026-12-23T17:30:00Z",
        "status": "PASS", "mandatory_passed": 9, "mandatory_checks": 9,
    })
    _write_json(bench / "evidence" / "session-arm-a.json", {
        "info": {
            "id": session_id, "parentID": "ses_root", "agent": "general",
            "model": {"id": "deepseek-v4.1-flash", "providerID": "opencode-go", "variant": "max"},
            "cost": 0,
            "time": {"created": 1798048177383, "updated": 1798048517912},
            "tokens": {"input": 123501, "output": 22768, "reasoning": 23972,
                       "cache": {"read": 2128384, "write": 0}},
        },
        "messages": [{"text": "SECRET_SESSION_EXPORT_MESSAGE"}],
    })
    # A4 evidence bundle
    a4_dir = root / "a4-4prime-real-task-20261223" / "evidence"
    a4_task = "a4-4prime-cardsflow-overflow-20261223"
    a4_base = "65a5fb24575fae3d6eabbe26d5a1b45500edfbc6"
    a4_candidate = "a6d4bbfb8dc8c9283887bfcd3d3bff6702fc7433"
    _write_json(a4_dir / "evidence-manifest.json", {
        "schema": "4prime-real-task.evidence-manifest/1",
        "run_id": "a4-run", "task_id": a4_task,
        "generated_at_utc": "2026-12-23T13:19:30Z",
        "decision": "4PRIME_REAL_TASK_READY_FOR_REVIEW",
        "mr": {"iid": 25, "web_url": "https://gitlab.com/x2b-group/4prime-app/-/merge_requests/25",
               "state": "opened", "draft": False, "sha": a4_candidate},
    })
    _write_json(a4_dir / "task-spec.json", {
        "schema": "agent-factory.task-spec/1", "task_id": a4_task,
        "created_at_utc": "2026-12-23T10:30:00Z",
        "project": {"issue_id": "4PRIME-BACKLOG-CARDSFLOW-LAYOUT"},
    })
    _write_json(a4_dir / "mr-final.json", {
        "iid": 25, "project_id": 88405238, "state": "opened", "draft": False,
        "created_at": "2026-12-23T12:54:40.170Z", "updated_at": "2026-12-23T13:19:07.856Z",
        "merged_at": None, "source_branch": "fix/cards-flow-node-overflow-20261223",
        "target_branch": "main", "sha": a4_candidate,
        "web_url": "https://gitlab.com/x2b-group/4prime-app/-/merge_requests/25",
        "diff_refs": {"base_sha": a4_base, "head_sha": a4_candidate},
        "head_pipeline": {"id": 3238884646, "sha": a4_candidate, "status": "success"},
    })
    _write_json(a4_dir / "ci-pipeline.json", {
        "id": 3238884646, "project_id": 88405238, "sha": a4_candidate,
        "ref": "refs/merge-requests/25/head", "status": "success",
        "source": "merge_request_event", "created_at": "2026-12-23T12:54:41.369Z",
        "finished_at": "2026-12-23T13:18:19.215Z", "duration": 1408,
    })
    _write_json(a4_dir / "metrics.json", {"schema": "4prime-real-task.metrics/1", "task_id": a4_task})
    _write_json(a4_dir / "itsplan-reconciliation.json", {
        "schema": "alpha-wiki.itsplan-reconciliation/1", "task_id": a4_task,
        "itsplan_binding": {"has_4prime_project": False},
        "issue_reference": {"baseline_sha": a4_base, "candidate_sha": a4_candidate},
    })
    # OpenCode DB
    oc_db = root / "opencode.db"
    conn = sqlite3.connect(oc_db)
    try:
        conn.execute(
            "CREATE TABLE session_v2 (id TEXT PRIMARY KEY, parent_id TEXT, fork_session_id TEXT, "
            "directory TEXT, agent TEXT, model TEXT, cost REAL, tokens_input INTEGER, "
            "tokens_output INTEGER, tokens_reasoning INTEGER, tokens_cache_read INTEGER, "
            "tokens_cache_write INTEGER, time_created INTEGER, time_updated INTEGER, "
            "time_archived INTEGER, resume_attempts INTEGER, idle_outcome TEXT, title TEXT)"
        )
        conn.execute(
            "CREATE TABLE session (id TEXT PRIMARY KEY, parent_id TEXT, fork_session_id TEXT, "
            "directory TEXT, agent TEXT, model TEXT, cost REAL, tokens_input INTEGER, "
            "tokens_output INTEGER, tokens_reasoning INTEGER, tokens_cache_read INTEGER, "
            "tokens_cache_write INTEGER, time_created INTEGER, time_updated INTEGER, "
            "time_archived INTEGER, title TEXT)"
        )
        conn.execute(
            "CREATE TABLE job (id TEXT PRIMARY KEY, session_id TEXT, child_session_id TEXT, "
            "kind TEXT, title TEXT, status TEXT, recovery TEXT, time_created INTEGER, time_updated INTEGER)"
        )
        model_max = json.dumps({"id": "deepseek-v4.1-flash", "providerID": "opencode-go", "variant": "max"})
        conn.executemany(
            "INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                ("ses_root", None, None, "/tmp/alpha-wiki-creator", "general", model_max,
                 1.5, 1000, 200, 50, 10, 5, 1798000000000, 1798000100000, None, 0, None,
                 "SECRET_OPENCODE_TITLE"),
                ("ses_child", "ses_root", None, "/tmp/alpha-wiki-creator", "explore", model_max,
                 0.0, 500, 100, 20, 5, 0, 1798000005000, 1798000200000, None, 1, "idle",
                 "child title"),
                ("ses_arm_a", "ses_root", None, "/tmp/bench-x2b-69-20261223/worktrees/arm-a",
                 "general", model_max, 0.0, 123501, 22768, 23972, 2128384, 0,
                 1798000030000, 1798000400000, None, 0, None, "arm title"),
                ("ses_nomodel", None, None, "/tmp/alpha-wiki", "plan", None,
                 0.0, 10, 1, 0, 0, 0, 1798000020000, 1798000300000, None, 0, None, "nomodel"),
            ],
        )
        conn.execute(
            "INSERT INTO session VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("ses_root", None, None, "/tmp/alpha-wiki-creator", "general", model_max,
             777.7, 777777, 77777, 7777, 777, 77, 1798000000000, 1798000100000, None,
             "SECRET_LEGACY_TITLE"),
        )
        conn.executemany(
            "INSERT INTO job VALUES (?,?,?,?,?,?,?,?,?)",
            [
                ("job_1", "ses_root", None, "subagent", "private subagent title", "running",
                 json.dumps({"kind": "subagent", "parentSessionID": "ses_root",
                             "childSessionID": None, "agent": "General",
                             "description": "PRIVATE_JOB_DESCRIPTION"}), 1798000050000, 1798000400000),
                ("job_shell", "ses_root", None, "shell", "SECRET_SHELL_TITLE export TOKEN=abc", "running",
                 json.dumps({"kind": "shell"}), 1798000060000, 1798000400000),
            ],
        )
        conn.commit()
    finally:
        conn.close()
    # Codex state + rollout
    codex_db = root / "codex-state.sqlite"
    codex_sessions = root / "codex-sessions"
    t1 = "11111111-1111-1111-1111-111111111111"
    t2 = "22222222-2222-2222-2222-222222222222"
    rollout = codex_sessions / "2026" / "12" / "23" / f"rollout-2026-12-23T00-00-00-{t1}.jsonl"
    lines = [
        {"type": "session_meta", "payload": {
            "id": t1, "cwd": "/tmp/alpha-wiki-creator", "model_provider": "openai",
            "source": "cli", "originator": "codex_exec", "cli_version": "0.164.0"}},
        {"type": "turn_context", "payload": {"model": "gpt-6.1-sol", "effort": "medium"}},
        {"type": "token_usage_record", "payload": {
            "response_id": "resp_1", "turn_id": "turn_1",
            "usage": {"input_tokens": 1000, "cached_input_tokens": 400,
                      "cache_write_input_tokens": 10, "output_tokens": 100,
                      "reasoning_output_tokens": 20, "total_tokens": 1100},
            "turn_token_usage": {"input_tokens": 1000, "cached_input_tokens": 400,
                                 "cache_write_input_tokens": 10, "output_tokens": 100,
                                 "reasoning_output_tokens": 20, "total_tokens": 1100},
            "thread_token_usage": {"input_tokens": 999999, "output_tokens": 999999},
        }},
        {"type": "token_usage_record", "payload": {
            "response_id": "resp_1", "turn_id": "turn_1",
            "usage": {"input_tokens": 99999, "cached_input_tokens": 0,
                      "cache_write_input_tokens": 0, "output_tokens": 99999,
                      "reasoning_output_tokens": 99999, "total_tokens": 99999},
        }},
        {"type": "token_usage_record", "payload": {
            "response_id": "resp_2", "turn_id": "turn_2",
            "usage": {"input_tokens": 500, "cached_input_tokens": 100,
                      "cache_write_input_tokens": 0, "output_tokens": 50,
                      "reasoning_output_tokens": 5, "total_tokens": 550},
        }},
        {"type": "event_msg", "payload": {"type": "token_count", "info": {
            "total_token_usage": {"input_tokens": 987654321, "output_tokens": 987654321}}}},
        {"type": "response_item", "payload": {
            "type": "message", "content": [{"text": "SECRET_CODEX_MESSAGE"}]}},
    ]
    _write(rollout, "\n".join(json.dumps(line) for line in lines) + "\n")
    conn = sqlite3.connect(codex_db)
    try:
        conn.execute(
            "CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT, created_at INTEGER, "
            "updated_at INTEGER, source TEXT, model_provider TEXT, cwd TEXT, tokens_used INTEGER, "
            "archived INTEGER, git_sha TEXT, git_branch TEXT, agent_nickname TEXT, "
            "model TEXT, reasoning_effort TEXT, title TEXT)"
        )
        conn.execute(
            "CREATE TABLE thread_spawn_edges (parent_thread_id TEXT, child_thread_id TEXT, status TEXT)"
        )
        conn.executemany(
            "INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (t1, str(rollout), 1798000000, 1798001000, "cli", "openai",
                 "/tmp/alpha-wiki-creator", 999999999999, 0, None, "main", None,
                 "gpt-6.1-sol", "medium", "SECRET_CODEX_TITLE"),
                (t2, str(codex_sessions / "missing" / f"rollout-{t2}.jsonl"), 1798000000,
                 1798000900, "subagent", "openai", "/tmp/alpha-wiki-creator",
                 888888888888, 0, None, "main", "Kepler", "gpt-6.1-sol", "low", "SECRET_CODEX_TITLE2"),
            ],
        )
        conn.execute("INSERT INTO thread_spawn_edges VALUES (?,?,?)", (t1, t2, "open"))
        conn.commit()
    finally:
        conn.close()
    return {
        "root": root, "repo": repo, "workspace": workspace, "bench": bench,
        "a4": a4_dir, "opencode_db": oc_db, "codex_db": codex_db,
        "codex_sessions": codex_sessions, "repo_head": repo_head,
        "benchmark_baseline": baseline, "benchmark_candidate": candidate,
        "a4_task": a4_task, "a4_candidate": a4_candidate, "t1": t1, "t2": t2,
        "arm_session": session_id,
    }


def _build_fixture_snapshot(fx: dict[str, Path], **overrides) -> dict:
    kwargs = {
        "repo_root": fx["repo"],
        "workspace": fx["workspace"],
        "opencode_db": fx["opencode_db"],
        "codex_db": fx["codex_db"],
        "codex_sessions": fx["codex_sessions"],
        "benchmark_root": fx["bench"],
        "now": NOW,
    }
    kwargs.update(overrides)
    return analytics.build_snapshot(**kwargs)


# ---------------------------------------------------------------------------
# minimal JSON Schema 2020-12 subset validator (stdlib only)
# ---------------------------------------------------------------------------


def _resolve_ref(root: dict, ref: str) -> dict:
    assert ref.startswith("#/"), ref
    node: object = root
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        assert isinstance(node, dict) and part in node, f"unresolved $ref {ref}"
        node = node[part]
    assert isinstance(node, dict)
    return node


def _type_ok(instance: object, expected: str) -> bool:
    if expected == "object":
        return isinstance(instance, dict)
    if expected == "array":
        return isinstance(instance, list)
    if expected == "string":
        return isinstance(instance, str)
    if expected == "integer":
        return isinstance(instance, int) and not isinstance(instance, bool)
    if expected == "number":
        return isinstance(instance, (int, float)) and not isinstance(instance, bool)
    if expected == "boolean":
        return isinstance(instance, bool)
    if expected == "null":
        return instance is None
    return True


def _validate(instance: object, schema: dict, root: dict, path: str = "$") -> list[str]:
    errors: list[str] = []
    if not isinstance(schema, dict):
        return errors
    if "$ref" in schema:
        try:
            target = _resolve_ref(root, schema["$ref"])
        except AssertionError as exc:
            return [f"{path}: {exc}"]
        errors.extend(_validate(instance, target, root, path))
        return errors
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(instance, t) for t in types):
            errors.append(f"{path}: expected type {types}, got {type(instance).__name__}")
            return errors
    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: const mismatch {instance!r} != {schema['const']!r}")
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: {instance!r} not in enum")
    if isinstance(instance, str):
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append(f"{path}: {instance!r} does not match pattern {schema['pattern']}")
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: shorter than minLength")
        if schema.get("format") == "date-time":
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(Z|[+-]\d{2}:\d{2})", instance):
                errors.append(f"{path}: invalid date-time {instance!r}")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: below minimum")
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{path}: fewer than minItems")
        if "items" in schema:
            for idx, item in enumerate(instance):
                errors.extend(_validate(item, schema["items"], root, f"{path}[{idx}]"))
    if isinstance(instance, dict):
        for req in schema.get("required", []):
            if req not in instance:
                errors.append(f"{path}: missing required {req}")
        props = schema.get("properties", {})
        for key, value in instance.items():
            if key in props:
                errors.extend(_validate(value, props[key], root, f"{path}.{key}"))
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: additional property {key}")
            elif isinstance(schema.get("additionalProperties"), dict):
                errors.extend(_validate(value, schema["additionalProperties"], root, f"{path}.{key}"))
        if "propertyNames" in schema and isinstance(schema["propertyNames"], dict):
            pat = schema["propertyNames"].get("pattern")
            if pat:
                for key in instance:
                    if not re.search(pat, key):
                        errors.append(f"{path}: propertyName {key} fails pattern")
    for sub in schema.get("allOf", []):
        errors.extend(_validate(instance, sub, root, path))
    if "if" in schema:
        if not _validate(instance, schema["if"], root, path):
            if "then" in schema:
                errors.extend(_validate(instance, schema["then"], root, path))
    return errors


class AlphaDevAnalyticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="a07-3-analytics-")
        cls.fx = _make_fixture(Path(cls._tmp.name))
        cls.snapshot = _build_fixture_snapshot(cls.fx)
        cls.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_schema_is_draft_2020_12_valid_json_and_refs_resolve(self) -> None:
        self.assertEqual(self.schema.get("$schema"), "https://json-schema.org/draft/2020-12/schema")
        for def_name, definition in self.schema.get("$defs", {}).items():
            self.assertIsInstance(definition, dict, def_name)

        def walk(node: object) -> None:
            if isinstance(node, dict):
                if "$ref" in node:
                    target = _resolve_ref(self.schema, node["$ref"])
                    self.assertIsInstance(target, dict)
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(self.schema)
        errors = _validate(self.snapshot, self.schema, self.schema)
        self.assertEqual(errors, [], "\n".join(errors[:20]))

    def test_opencode_legacy_duplicates_dropped_and_no_content_leaked(self) -> None:
        sessions = self.snapshot["entities"]["sessions"]
        open_sessions = [s for s in sessions if s["source"] == "opencode"]
        ids = {s["session_id"] for s in open_sessions}
        self.assertEqual(ids, {"ses_root", "ses_child", "ses_arm_a", "ses_nomodel"})
        self.assertEqual(len(open_sessions), 4)
        text = json.dumps(self.snapshot)
        self.assertNotIn("777777", text)
        self.assertNotIn("SECRET_", text)
        self.assertNotIn("PRIVATE_JOB_DESCRIPTION", text)
        self.assertNotIn("SECRET_SESSION_EXPORT_MESSAGE", text)
        source = next(row for row in self.snapshot["source_status"] if row["source_id"] == "opencode_local_db")
        self.assertIn("legacy session duplicates dropped: 1", source["detail"])
        self.assertEqual(source["status"], "OK")

    def test_opencode_parent_child_own_usage_not_double_counted(self) -> None:
        open_sessions = {
            s["session_id"]: s for s in self.snapshot["entities"]["sessions"]
            if s["source"] == "opencode"
        }
        self.assertEqual(open_sessions["ses_root"]["relation"], "root")
        self.assertEqual(open_sessions["ses_child"]["relation"], "child")
        self.assertEqual(open_sessions["ses_child"]["parent_session_id"], "ses_root")
        self.assertEqual(open_sessions["ses_child"]["root_session_id"], "ses_root")
        self.assertEqual(open_sessions["ses_root"]["usage"]["input_tokens"], 1000)
        self.assertEqual(open_sessions["ses_child"]["usage"]["input_tokens"], 500)
        expected_open_input = 1000 + 500 + 123501 + 10
        self.assertEqual(
            sum(s["usage"]["input_tokens"] for s in open_sessions.values()),
            expected_open_input,
        )
        # Combined OpenCode + measured Codex tokens = 125011 + 1000
        tokens = self.snapshot["metrics"]["overview"]["tokens_input"]
        self.assertEqual(tokens["value"], expected_open_input + 1000)
        self.assertEqual(tokens["status"], "PARTIAL")  # Codex t2 unmeasured
        self.assertEqual(tokens["sample_size"], 5)
        self.assertEqual(tokens["denominator"], 6)
        self.assertIn("excluded as UNKNOWN", " ".join(tokens.get("notes", [])))

    def test_cost_partial_and_stored_zero_preserved_unknown(self) -> None:
        open_sessions = {
            s["session_id"]: s for s in self.snapshot["entities"]["sessions"]
            if s["source"] == "opencode"
        }
        self.assertEqual(open_sessions["ses_root"]["reported_cost"]["status"], "REPORTED")
        self.assertEqual(open_sessions["ses_root"]["reported_cost"]["value"], 1.5)
        self.assertEqual(open_sessions["ses_child"]["reported_cost"]["status"], "UNKNOWN")
        self.assertIsNone(open_sessions["ses_child"]["reported_cost"]["value"])
        cost = self.snapshot["metrics"]["overview"]["provider_cost_usd"]
        self.assertEqual(cost["value"], 1.5)
        self.assertEqual(cost["status"], "PARTIAL")
        self.assertEqual(cost["sample_size"], 1)
        self.assertEqual(cost["denominator"], 6)
        notes = " ".join(cost.get("notes", []))
        self.assertIn("stored-0", notes)
        self.assertIn("billing", notes.lower())
        cost_sessions = self.snapshot["metrics"]["models"]["opencode_sessions_cost_reported"]
        unknown_sessions = self.snapshot["metrics"]["models"]["opencode_sessions_cost_unknown"]
        self.assertEqual(cost_sessions["value"], 1)
        self.assertEqual(unknown_sessions["value"], 3)

    def test_codex_unverified_tokens_used_excluded_and_structured_usage_used(self) -> None:
        sessions = [s for s in self.snapshot["entities"]["sessions"] if s["source"] == "codex"]
        self.assertEqual(len(sessions), 2)
        by_id = {s["session_id"]: s for s in sessions}
        t1 = by_id[self.fx["t1"]]
        t2 = by_id[self.fx["t2"]]
        self.assertEqual(t1["usage"]["granularity"], "TURN_USAGE_EVENT")
        self.assertEqual(t1["usage"]["input_tokens"], 1000)  # (1000-400)+(500-100)
        self.assertEqual(t1["usage"]["output_tokens"], 150)
        self.assertEqual(t1["usage"]["reasoning_tokens"], 25)
        self.assertEqual(t1["usage"]["cache_read_tokens"], 500)
        self.assertEqual(t1["usage"]["cache_write_tokens"], 10)
        self.assertEqual(t2["usage"]["granularity"], "UNKNOWN")
        self.assertIsNone(t2["usage"]["input_tokens"])
        self.assertIsNone(t2["usage"]["output_tokens"])
        text = json.dumps(self.snapshot)
        self.assertNotIn("999999999999", text)
        self.assertNotIn("888888888888", text)
        self.assertNotIn("987654321", text)
        self.assertNotIn("123456789012", text)
        files_row = next(row for row in self.snapshot["source_status"] if row["source_id"] == "codex_session_files")
        self.assertEqual(files_row["status"], "PARTIAL")
        self.assertIn("measured for 1/2 threads", files_row["detail"])
        state_row = next(row for row in self.snapshot["source_status"] if row["source_id"] == "codex_local_state")
        self.assertIn("EXCLUDED", state_row["detail"])
        codex_tokens = self.snapshot["metrics"]["models"]["codex_tokens_input"]
        self.assertEqual(codex_tokens["value"], 1000)
        self.assertEqual(codex_tokens["status"], "PARTIAL")

    def test_x2b69_benchmark_n1_ingestion_and_commit_stats(self) -> None:
        benchmarks = self.snapshot["benchmarks"]
        self.assertEqual(len(benchmarks), 1)
        record = benchmarks[0]
        self.assertEqual(record["dataset_id"], "x2b-69-bench-06")
        self.assertEqual(record["task_id"], "X2B-69")
        self.assertEqual(record["task_class"], "DevOps")
        self.assertEqual(record["secondary_task_classes"], ["Backend"])
        self.assertEqual(record["arm"], "arm-a")
        self.assertEqual(record["context_system"], "Native")
        self.assertEqual(record["n_per_arm"], 1)
        self.assertEqual(record["model_profile_id"], "opencode-go/deepseek-v4.1-flash[variant=max]")
        self.assertEqual(record["baseline_sha"], self.fx["benchmark_baseline"])
        self.assertEqual(record["candidate_sha"], self.fx["benchmark_candidate"])
        self.assertEqual(record["session_ids"], [self.fx["arm_session"]])
        self.assertEqual(record["role"], "executor")
        self.assertEqual(record["oracle"]["status"], "PASS")
        self.assertEqual(record["oracle"]["passed"], 9)
        self.assertEqual(record["oracle"]["total"], 9)
        self.assertEqual(record["blind_review"]["verdict"], "ACCEPT")
        self.assertEqual(record["blind_review"]["rank"], 1)
        self.assertEqual(record["quality_verdict"], "INSUFFICIENT_EVIDENCE")
        self.assertEqual(record["resource_verdict"], "INSUFFICIENT_EVIDENCE")
        self.assertEqual(record["overall_verdict"], "INSUFFICIENT_EVIDENCE")
        cost_metric = record["metrics"]["provider_cost_usd"]
        self.assertEqual(cost_metric["status"], "UNKNOWN")
        self.assertIsNone(cost_metric["value"])
        self.assertTrue(any("n=1" in c for c in record["caveats"]))
        self.assertEqual(record["metrics"]["wall_seconds"]["value"], 340.529)
        # task link + acceptance evidence
        task = next(t for t in self.snapshot["entities"]["tasks"] if t["task_id"] == "X2B-69")
        self.assertEqual(task["state"], "READY")
        self.assertIs(task["accepted"], False)
        self.assertEqual(task["task_class"]["primary"], "DevOps")
        self.assertIn(self.fx["arm_session"], task["links"]["session_ids"])
        self.assertIn(self.fx["benchmark_candidate"], task["links"]["commit_shas"])
        arm_session = next(s for s in self.snapshot["entities"]["sessions"] if s["session_id"] == self.fx["arm_session"])
        self.assertEqual(arm_session["task_id"], "X2B-69")
        self.assertEqual(arm_session["role"], "executor")
        arm_run = next(r for r in self.snapshot["entities"]["agent_runs"] if r["source"] == "benchmark_arm")
        self.assertEqual(arm_run["task_id"], "X2B-69")
        self.assertEqual(arm_run["status"], "COMPLETED")
        evidence_kinds = {e["kind"] for e in self.snapshot["entities"]["acceptance_evidence"]}
        self.assertTrue({"oracle", "blind_review", "benchmark_comparison"} <= evidence_kinds)
        # commit stats for exact baseline..candidate diff
        commit = next(c for c in self.snapshot["entities"]["commits"]
                      if c["sha"] == self.fx["benchmark_candidate"])
        self.assertEqual(commit["files"], {"created": 1, "modified": 1, "deleted": 0, "renamed": 0, "total": 2})
        self.assertEqual(commit["loc"], {"added": 3, "deleted": 0, "binary_files": 0})
        self.assertEqual(commit["loc"]["added"], 3)
        self.assertEqual(commit["category_breakdown"]["source"], {"added": 1, "deleted": 0})
        self.assertEqual(commit["category_breakdown"]["ci_infra"], {"added": 2, "deleted": 0})
        self.assertIn("X2B-69", commit["task_ids"])
        lineage = self.snapshot["lineage"]
        self.assertTrue(any(e["from_type"] == "task" and e["from_id"] == "X2B-69"
                            and e["to_type"] == "agent_run" and e["link_status"] == "EXPLICIT"
                            for e in lineage))
        self.assertTrue(any(e["from_type"] == "task" and e["from_id"] == "X2B-69"
                            and e["to_type"] == "commit" and e["link_status"] == "EXPLICIT"
                            for e in lineage))

    def test_project_filter_and_4prime_itsplan_absence(self) -> None:
        x2b = _build_fixture_snapshot(self.fx, project="X2B")
        self.assertEqual(x2b["filters"]["projects"], ["X2B"])
        self.assertEqual([p["project_id"] for p in x2b["entities"]["projects"]], ["X2B"])
        self.assertEqual({t["task_id"] for t in x2b["entities"]["tasks"]}, {"X2B-69", "X2B-100", "X2B-101", "X2B-102"})
        self.assertEqual({s["session_id"] for s in x2b["entities"]["sessions"]}, {"ses_arm_a"})
        self.assertEqual(len(x2b["benchmarks"]), 1)
        self.assertEqual(x2b["metrics"]["overview"]["opencode_sessions"]["value"], 1)
        self.assertEqual(x2b["metrics"]["overview"]["tokens_input"]["value"], 123501)
        errors = _validate(x2b, self.schema, self.schema)
        self.assertEqual(errors, [], "\n".join(errors[:10]))
        four = _build_fixture_snapshot(self.fx, project="4Prime")
        self.assertEqual({t["task_id"] for t in four["entities"]["tasks"]}, {self.fx["a4_task"]})
        self.assertEqual([m["iid"] for m in four["entities"]["merge_requests"]], [25])
        self.assertEqual([p["pipeline_id"] for p in four["entities"]["pipelines"]], ["3238884646"])
        itsplan = next(row for row in four["source_status"] if row["source_id"] == "itsplan_4prime")
        self.assertEqual(itsplan["status"], "UNKNOWN")
        self.assertIn("NOT_FOUND", itsplan["detail"])
        self.assertEqual(errors, [], "\n".join(errors[:10]))

    def test_missing_sources_are_unknown_not_zero(self) -> None:
        missing_root = Path(self._tmp.name) / "empty" / "repo"
        workspace = Path(self._tmp.name) / "empty" / "ws"
        snap = analytics.build_snapshot(
            repo_root=missing_root, workspace=workspace,
            opencode_db=missing_root / "none.db",
            codex_db=missing_root / "none.sqlite",
            codex_sessions=missing_root / "none-sessions",
            benchmark_root=missing_root / "none-bench",
            quality_roots=[workspace / "quality"],
            now=NOW,
        )
        for key in ("tokens_input", "tokens_output", "provider_cost_usd", "sessions_total",
                    "opencode_sessions", "codex_threads", "commits", "accepted_tasks"):
            metric = snap["metrics"]["overview"][key]
            self.assertIn(metric["status"], ("UNKNOWN", "NOT_RUN"), key)
            self.assertIsNone(metric["value"], key)
        self.assertEqual(snap["quality"]["receipt_count"], 0)
        self.assertEqual(snap["quality"]["verdicts"]["quality_verdict"], "NOT_RUN")
        self.assertEqual(snap["quality"]["verdicts"]["overall_verdict"], "NOT_RUN")
        self.assertEqual(snap["quality"]["metrics"]["Q01"]["status"], "NOT_RUN")
        status_by_id = {row["source_id"]: row for row in snap["source_status"]}
        for sid in ("opencode_local_db", "codex_local_state", "xplan_snapshots", "benchmark_x2b69", "quality_receipts"):
            self.assertIn(status_by_id[sid]["status"], ("MISSING", "ERROR", "PARTIAL", "UNKNOWN"), sid)
        errors = _validate(snap, self.schema, self.schema)
        self.assertEqual(errors, [], "\n".join(errors[:10]))

    def test_deterministic_output_and_cli(self) -> None:
        first = _build_fixture_snapshot(self.fx, project="X2B")
        second = _build_fixture_snapshot(self.fx, project="X2B")
        self.assertEqual(first, second)
        self.assertEqual(first["snapshot_id"], second["snapshot_id"])
        self.assertEqual(
            json.dumps(first, sort_keys=True),
            json.dumps(second, sort_keys=True),
        )
        out1 = Path(self._tmp.name) / "out1.json"
        out2 = Path(self._tmp.name) / "out2.json"
        script = REPO_ROOT / "scripts" / "alphadev_analytics.py"
        base_args = [
            sys.executable, str(script),
            "--project", "X2B", "--now", NOW, "--json",
            "--repo-root", str(self.fx["repo"]),
            "--workspace", str(self.fx["workspace"]),
            "--opencode-db", str(self.fx["opencode_db"]),
            "--codex-db", str(self.fx["codex_db"]),
            "--codex-sessions", str(self.fx["codex_sessions"]),
            "--benchmark-root", str(self.fx["bench"]),
        ]
        r1 = subprocess.run(base_args + ["--output", str(out1)], capture_output=True, text=True, check=True)
        r2 = subprocess.run(base_args + ["--output", str(out2)], capture_output=True, text=True, check=True)
        self.assertEqual(r1.returncode, 0)
        self.assertEqual(out1.read_text(encoding="utf-8"), out2.read_text(encoding="utf-8"))
        parsed_stdout = json.loads(r1.stdout)
        parsed_file = json.loads(out1.read_text(encoding="utf-8"))
        self.assertEqual(parsed_stdout, parsed_file)
        self.assertEqual(parsed_file["filters"]["projects"], ["X2B"])
        # human summary works and includes no secrets
        human = subprocess.run(
            [a for a in base_args if a != "--json"],
            capture_output=True, text=True, check=True,
        )
        self.assertIn("Overview", human.stdout)
        self.assertNotIn("SECRET_", human.stdout)
        self.assertNotIn("999999999999", human.stdout)

    def test_quality_receipt_when_present_marks_acceptance(self) -> None:
        quality_dir = Path(self._tmp.name) / "quality-fixture"
        hashes = ["0" * 64]
        receipt = {
            "schema": "alpha-wiki.engineering-quality.v1",
            "generated_at_utc": "2026-12-23T12:00:00Z",
            "task_id": "X2B-100",
            "project": "X2B",
            "source_sha": "1" * 40,
            "candidate_sha": "2" * 40,
            "metrics": {
                qid: {"status": "PASS" if qid in ("Q01", "Q02", "Q12") else "NOT_RUN",
                      "value": None, "unit": None, "evidence": []}
                for qid in analytics.QUALITY_METRIC_IDS
            },
            "critical_gates": {gate: {"status": "PASS", "evidence": "receipt"}
                              for gate in analytics.QUALITY_GATE_NAMES},
            "quality_verdict": "PASS",
            "resource_verdict": "PARTIAL",
            "verdict": "ACCEPT",
            "evidence": [{"kind": "test", "reference": "quality-fixture/receipt.json"}],
            "resource_metrics": {"wall_seconds": 12.0},
            "hashes": hashes,
        }
        _write_json(quality_dir / "receipt.json", receipt)
        snap = _build_fixture_snapshot(self.fx, project="X2B", quality_roots=[quality_dir])
        self.assertEqual(snap["quality"]["receipt_count"], 1)
        self.assertEqual(snap["quality"]["verdicts"]["quality_verdict"], "PASS")
        self.assertEqual(snap["quality"]["verdicts"]["resource_verdict"], "PARTIAL")
        self.assertEqual(snap["quality"]["verdicts"]["overall_verdict"], "ACCEPT")
        self.assertEqual(snap["quality"]["metrics"]["Q01"]["status"], "VALUE")
        task = next(t for t in snap["entities"]["tasks"] if t["task_id"] == "X2B-100")
        self.assertIs(task["accepted"], True)
        self.assertEqual(task["state"], "ACCEPTED")
        self.assertTrue(any(e["kind"] == "quality_receipt" for e in snap["entities"]["acceptance_evidence"]))
        errors = _validate(snap, self.schema, self.schema)
        self.assertEqual(errors, [], "\n".join(errors[:10]))

    def test_unlinked_session_retained_in_all_and_explicit_unknown_lineage(self) -> None:
        root = Path(self._tmp.name) / "unlinked-fixture"
        db = root / "opencode.db"
        db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db)
        try:
            conn.execute(
                "CREATE TABLE session_v2 (id TEXT PRIMARY KEY, parent_id TEXT, directory TEXT, "
                "agent TEXT, model TEXT, cost REAL, tokens_input INTEGER, tokens_output INTEGER, "
                "tokens_reasoning INTEGER, tokens_cache_read INTEGER, tokens_cache_write INTEGER, "
                "time_created INTEGER, time_updated INTEGER, time_archived INTEGER)"
            )
            conn.execute(
                "INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("ses_unmapped", None, "/tmp/no-project-match", "general", None, 0.0,
                 5, 2, 0, 0, 0, 1798000000000, 1798000100000, None),
            )
            conn.commit()
        finally:
            conn.close()
        workspace = root / "ws"
        snap_all = analytics.build_snapshot(
            repo_root=root / "no-repo", workspace=workspace,
            opencode_db=db, codex_db=root / "no-codex.sqlite",
            codex_sessions=root / "no-sessions", benchmark_root=root / "no-bench",
            quality_roots=[workspace / "no-quality"], now=NOW,
        )
        self.assertEqual(len(snap_all["entities"]["sessions"]), 1)
        session = snap_all["entities"]["sessions"][0]
        self.assertEqual(session["session_id"], "ses_unmapped")
        self.assertIsNone(session["project_id"])
        self.assertIsNone(session["model_profile_id"])
        self.assertEqual(snap_all["metrics"]["overview"]["opencode_sessions"]["value"], 1)
        self.assertTrue(any(
            edge["to_type"] == "session" and edge["to_id"] == "ses_unmapped"
            and edge["link_status"] == "UNKNOWN"
            for edge in snap_all["lineage"]
        ))
        self.assertTrue(any(
            edge["from_type"] == "session" and edge["from_id"] == "ses_unmapped"
            and edge["to_type"] == "model" and edge["to_id"] == "UNKNOWN"
            and edge["link_status"] == "UNKNOWN"
            for edge in snap_all["lineage"]
        ))
        self.assertEqual(_validate(snap_all, self.schema, self.schema), [])
        snap_x2b = analytics.build_snapshot(
            project="X2B", repo_root=root / "no-repo", workspace=workspace,
            opencode_db=db, codex_db=root / "no-codex.sqlite",
            codex_sessions=root / "no-sessions", benchmark_root=root / "no-bench",
            quality_roots=[workspace / "no-quality"], now=NOW,
        )
        self.assertEqual(snap_x2b["entities"]["sessions"], [])
        self.assertEqual(snap_x2b["metrics"]["overview"]["opencode_sessions"]["value"], 0)
        self.assertEqual(snap_x2b["metrics"]["overview"]["opencode_sessions"]["status"], "VALUE")

    def test_filters_period_model_role_and_schema(self) -> None:
        snap = _build_fixture_snapshot(
            self.fx, project="X2B",
            period="2026-12-23T00:00:00Z..2026-12-23T23:59:59Z",
            model_filter=["variant=max"], role_filter=["executor"],
        )
        self.assertEqual(snap["filters"]["projects"], ["X2B"])
        self.assertEqual(snap["filters"]["period"]["from_utc"], "2026-12-23T00:00:00Z")
        self.assertEqual(snap["filters"]["period"]["to_utc"], "2026-12-23T23:59:59Z")
        self.assertEqual(snap["filters"]["models"], ["variant=max"])
        self.assertEqual(snap["filters"]["agent_roles"], ["executor"])
        self.assertEqual({s["session_id"] for s in snap["entities"]["sessions"]}, {self.fx["arm_session"]})
        self.assertEqual({t["task_id"] for t in snap["entities"]["tasks"]}, {"X2B-100", "X2B-101", "X2B-102"})
        self.assertEqual(len(snap["benchmarks"]), 1)
        self.assertEqual(snap["metrics"]["overview"]["opencode_sessions"]["value"], 1)
        errors = _validate(snap, self.schema, self.schema)
        self.assertEqual(errors, [], "\n".join(errors[:10]))
        with self.assertRaises(ValueError):
            analytics.build_snapshot(
                repo_root=self.fx["repo"], workspace=self.fx["workspace"],
                opencode_db=self.fx["opencode_db"], codex_db=self.fx["codex_db"],
                codex_sessions=self.fx["codex_sessions"], benchmark_root=self.fx["bench"],
                now=NOW, period="not-a-period",
            )
        task_class = _build_fixture_snapshot(self.fx, project="all", task_class_filter=["DevOps"])
        self.assertEqual({t["task_id"] for t in task_class["entities"]["tasks"]}, {"X2B-69"})
        self.assertEqual({s["session_id"] for s in task_class["entities"]["sessions"]}, {self.fx["arm_session"]})
        self.assertEqual(len(task_class["benchmarks"]), 1)
        self.assertEqual(_validate(task_class, self.schema, self.schema), [])

    def test_zstd_rollout_support_and_unavailable_fallback(self) -> None:
        zstd = shutil.which("zstd")
        if not zstd:
            self.skipTest("zstd binary not available on this host")
        root = Path(self._tmp.name) / "zstd-fixture"
        tid = "33333333-3333-3333-3333-333333333333"
        rollout = root / "sessions" / f"rollout-2026-12-23T00-00-00-{tid}.jsonl"
        lines = [
            {"type": "session_meta", "payload": {"id": tid, "cwd": "/tmp/alpha-wiki-creator",
                                                 "model_provider": "openai"}},
            {"type": "turn_context", "payload": {"model": "gpt-6.1-sol", "effort": "high"}},
            {"type": "token_usage_record", "payload": {
                "response_id": "r-zstd", "usage": {
                    "input_tokens": 300, "cached_input_tokens": 100,
                    "cache_write_input_tokens": 0, "output_tokens": 40,
                    "reasoning_output_tokens": 6, "total_tokens": 340}}},
        ]
        raw = ("\n".join(json.dumps(x) for x in lines) + "\n").encode()
        rollout.parent.mkdir(parents=True, exist_ok=True)
        comp = subprocess.run([zstd, "-q", "-o", str(rollout) + ".zst", "-"], input=raw, check=True)
        self.assertEqual(comp.returncode, 0)
        self.assertTrue(Path(str(rollout) + ".zst").is_file())
        rollout.unlink(missing_ok=True)
        db = root / "state.sqlite"
        conn = sqlite3.connect(db)
        try:
            conn.execute(
                "CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT, created_at INTEGER, "
                "updated_at INTEGER, source TEXT, model_provider TEXT, cwd TEXT, tokens_used INTEGER, "
                "archived INTEGER, git_sha TEXT, git_branch TEXT, agent_nickname TEXT, model TEXT, "
                "reasoning_effort TEXT)"
            )
            conn.execute(
                "INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (tid, str(rollout), 1798000000, 1798000100, "cli", "openai",
                 "/tmp/alpha-wiki-creator", 123456789, 0, None, "main", None,
                 "gpt-6.1-sol", "high"),
            )
            conn.commit()
        finally:
            conn.close()
        snap = analytics.build_snapshot(
            repo_root=root / "no-repo", workspace=root / "ws",
            opencode_db=root / "none.db", codex_db=db, codex_sessions=root / "sessions",
            benchmark_root=root / "none-bench", now=NOW,
        )
        self.assertEqual(snap["metrics"]["models"]["codex_tokens_input"]["value"], 200)
        self.assertEqual(snap["metrics"]["models"]["codex_tokens_output"]["value"], 40)
        files_row = next(r for r in snap["source_status"] if r["source_id"] == "codex_session_files")
        self.assertEqual(files_row["status"], "OK")
        original = analytics._zstd_binary
        try:
            analytics._zstd_binary = lambda: None
            snap2 = analytics.build_snapshot(
                repo_root=root / "no-repo", workspace=root / "ws",
                opencode_db=root / "none.db", codex_db=db, codex_sessions=root / "sessions",
                benchmark_root=root / "none-bench", now=NOW,
            )
        finally:
            analytics._zstd_binary = original
        files_row2 = next(r for r in snap2["source_status"] if r["source_id"] == "codex_session_files")
        self.assertEqual(files_row2["status"], "PARTIAL")
        self.assertIn("zstd unavailable", files_row2["detail"])
        tokens2 = snap2["metrics"]["models"]["codex_tokens_input"]
        self.assertEqual(tokens2["status"], "UNKNOWN")
        self.assertIsNone(tokens2["value"])
        self.assertEqual(_validate(snap2, self.schema, self.schema), [])


if __name__ == "__main__":
    unittest.main()
