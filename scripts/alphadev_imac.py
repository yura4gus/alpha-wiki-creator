#!/usr/bin/env python3
"""Authorized iMac execution-node CLI (OpenCode remote permission boundary).

This is the only command OpenCode is permitted to use for remote-node access.
Every remote operation is a fixed, validated SSH operation behind the
``ExecutionNodePort``; there is no arbitrary remote shell subcommand.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "factory" / "src"))

from agent_factory.execution_node import (  # noqa: E402
    ExecutionNodeError,
    ExecutionNodePort,
    TaskAssignment,
    validate_assignment,
    validate_delegation_plan,
)
from agent_factory.execution_node_ssh import SshExecutionNodeAdapter  # noqa: E402

NODE_ID = "imac"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _adapter() -> SshExecutionNodeAdapter:
    return SshExecutionNodeAdapter(NODE_ID, ssh_alias=NODE_ID)


def _print(data: object) -> None:
    print(json.dumps(data, indent=2, sort_keys=True))


def _local_node(repo_root: str) -> dict:
    return {
        "node_id": "macbook-pro",
        "node_label": "MacBook Pro",
        "placement": "local",
        "availability": "LOCAL",
        "ssh_reachable": None,
        "worker_ready": None,
        "direct_executor_ready": bool(shutil.which("git")),
        "resources": {
            "cpu_cores": None,
            "memory_bytes": None,
            "memory_available_bytes": None,
            "storage_available_bytes": None,
            "load1": None,
            "capacity_status": "NOT_MEASURED",
        },
        "last_heartbeat_at": _now(),
        "active_runs": [],
        "recent_runs": [],
        "notes": ["Local capacity is not inferred from host hardware in this snapshot."],
    }


def cmd_status(args: argparse.Namespace) -> int:
    snap = _adapter().inspect(NODE_ID)
    if args.json:
        _print(snap.to_dict())
    else:
        res = snap.resources
        print(f"node={snap.node_id} label={snap.node_label} access={snap.access} "
              f"ssh_reachable={snap.ssh_reachable} worker_ready={snap.worker_ready} "
              f"direct_executor_ready={snap.direct_executor_ready}")
        print(f"resources arch={res.architecture} cpu_cores={res.cpu_cores} "
              f"memory_bytes={res.memory_bytes} storage_available_bytes={res.storage_available_bytes} "
              f"load1={res.load1}")
        print(f"auth={json.dumps(snap.auth, sort_keys=True)} last_heartbeat_at={snap.last_heartbeat_at}")
        print(f"tmux={snap.tmux_sessions}")
    return 0 if snap.ssh_reachable else 1


def cmd_doctor(args: argparse.Namespace) -> int:
    adapter = _adapter()
    snap = adapter.inspect(NODE_ID)
    checks = {
        "ssh_reachable": snap.ssh_reachable,
        "direct_executor_ready": snap.direct_executor_ready,
        "worker_ready": snap.worker_ready,
        "codex_authenticated": bool((snap.auth.get("codex") or {}).get("logged_in")),
        "opencode_authenticated": (snap.auth.get("opencode") or {}).get("authenticated_integrations", 0) > 0,
    }
    result = {
        "schema": "alphadev.imac-doctor/1",
        "observed_at": _now(),
        "status": "PASS" if snap.ssh_reachable and snap.direct_executor_ready else "FAIL",
        "checks": checks,
        "node": snap.to_dict(),
        "scope": "read-only SSH inspection; no model call, no worker start, no credential access",
    }
    if args.json:
        _print(result)
    else:
        print(f"doctor status={result['status']} checks={json.dumps(checks, sort_keys=True)}")
    return 0 if result["status"] == "PASS" else 1


def cmd_heartbeat_start(args: argparse.Namespace) -> int:
    _print(_adapter().start_heartbeat(NODE_ID))
    return 0


def cmd_git_sync(args: argparse.Namespace) -> int:
    result = _adapter().sync_source(NODE_ID, args.repo_root, args.source_sha)
    _print({"ok": result.ok, **result.__dict__})
    return 0 if result.ok else 1


def cmd_git_collect(args: argparse.Namespace) -> int:
    result = _adapter().collect_branch(NODE_ID, args.repo_id, args.task_id, args.repo_root)
    _print(result)
    return 0 if result.get("ok") else 1


def cmd_task_run(args: argparse.Namespace) -> int:
    spec = json.loads(Path(args.spec).read_text())
    if isinstance(spec, list):
        assignments = validate_delegation_plan(spec)
        if len(assignments) != 1:
            print("error: single task dispatch accepts one assignment; use one spec per run", file=sys.stderr)
            return 2
        spec = assignments[0]
    else:
        spec = validate_assignment(spec)
    assignment = TaskAssignment(**spec)
    _print(_adapter().dispatch(NODE_ID, assignment))
    return 0


def cmd_task_status(args: argparse.Namespace) -> int:
    _print(_adapter().status(NODE_ID, args.run_id))
    return 0


def cmd_task_logs(args: argparse.Namespace) -> int:
    _print(_adapter().logs(NODE_ID, args.run_id, max_bytes=args.max_bytes))
    return 0


def cmd_task_cancel(args: argparse.Namespace) -> int:
    _print(_adapter().cancel(NODE_ID, args.run_id))
    return 0


def cmd_task_collect(args: argparse.Namespace) -> int:
    _print(_adapter().collect(NODE_ID, args.run_id))
    return 0


CONTEXT_PATHS = (
    "AGENTS.md",
    "wiki/graph/context_brief.md",
    "architecture/profile.json",
    "architecture/module-boundaries.json",
    ".alpha-wiki/config.yaml",
    "references/prompts/registry.json",
    "docs/operations/STARTUP.md",
)


def _git_show_sha(root: str, sha: str, rel: str) -> str | None:
    p = subprocess.run(
        ["git", "-C", root, "show", f"{sha}:{rel}"],
        capture_output=True, text=True, timeout=30,
    )
    if p.returncode != 0:
        return None
    return hashlib.sha256(p.stdout.encode("utf-8")).hexdigest()


def cmd_context_verify(args: argparse.Namespace) -> int:
    expected = {}
    missing = []
    for rel in CONTEXT_PATHS:
        digest = _git_show_sha(args.repo_root, args.source_sha, rel)
        if digest is None:
            missing.append(rel)
        else:
            expected[rel] = digest
    if missing:
        _print({"ok": False, "code": "LOCAL_SOURCE_MISSING", "missing": missing, "source_sha": args.source_sha})
        return 1
    result = _adapter().verify_context(NODE_ID, args.repo_id, args.source_sha, expected)
    result["local_context_files"] = expected
    _print(result)
    return 0 if result.get("passed") else 1


def cmd_monitoring_snapshot(args: argparse.Namespace) -> int:
    adapter = _adapter()
    snap = adapter.inspect(NODE_ID)
    source_sha = args.source_sha
    if not source_sha:
        p = subprocess.run(["git", "-C", args.repo_root, "rev-parse", "HEAD"],
                           capture_output=True, text=True, timeout=15)
        source_sha = p.stdout.strip() if p.returncode == 0 else "UNKNOWN"
    remote = {
        "node_id": snap.node_id,
        "node_label": snap.node_label,
        "placement": "remote",
        "availability": snap.access,
        "ssh_reachable": snap.ssh_reachable,
        "worker_ready": snap.worker_ready,
        "direct_executor_ready": snap.direct_executor_ready,
        "resources": {
            "architecture": snap.resources.architecture,
            "cpu_cores": snap.resources.cpu_cores,
            "memory_bytes": snap.resources.memory_bytes,
            "memory_available_bytes": None,
            "storage_available_bytes": snap.resources.storage_available_bytes,
            "load1": snap.resources.load1,
            "capacity_status": "OBSERVED" if snap.ssh_reachable else "UNKNOWN",
        },
        "last_heartbeat_at": snap.last_heartbeat_at,
        "auth": snap.auth,
        "active_runs": [
            {
                "run_id": r.get("run_id"),
                "task_id": r.get("task_id"),
                "node_id": r.get("node_id"),
                "agent_id": r.get("agent_id"),
                "role_id": r.get("role_id"),
                "parent_task_id": r.get("parent_task_id"),
                "session_id": r.get("session_id"),
                "source_sha": r.get("source_sha"),
                "status": r.get("status"),
                "branch": r.get("branch"),
                "worktree": r.get("worktree"),
                "heartbeat_at": r.get("heartbeat_at"),
                "elapsed_seconds": r.get("elapsed_seconds"),
                "commit_sha": r.get("commit_sha"),
                "log_path": r.get("log_path"),
                "runner": r.get("runner"),
                "exit_code": r.get("exit_code"),
                "error": r.get("error"),
                "queued_at": r.get("queued_at"),
                "started_at": r.get("started_at"),
                "finished_at": r.get("finished_at"),
                "delegation_depth": r.get("delegation_depth"),
            }
            for r in snap.active_runs
        ],
        "recent_runs": [
            {
                "run_id": r.get("run_id"),
                "task_id": r.get("task_id"),
                "node_id": r.get("node_id"),
                "agent_id": r.get("agent_id"),
                "role_id": r.get("role_id"),
                "parent_task_id": r.get("parent_task_id"),
                "session_id": r.get("session_id"),
                "source_sha": r.get("source_sha"),
                "status": r.get("status"),
                "branch": r.get("branch"),
                "worktree": r.get("worktree"),
                "heartbeat_at": r.get("heartbeat_at"),
                "elapsed_seconds": r.get("elapsed_seconds"),
                "commit_sha": r.get("commit_sha"),
                "log_path": r.get("log_path"),
                "runner": r.get("runner"),
                "exit_code": r.get("exit_code"),
                "error": r.get("error"),
                "queued_at": r.get("queued_at"),
                "started_at": r.get("started_at"),
                "finished_at": r.get("finished_at"),
                "delegation_depth": r.get("delegation_depth"),
            }
            for r in snap.recent_runs
        ],
        "notes": snap.notes,
    }
    doc = {
        "schema": "alphadev.execution-nodes/1",
        "observed_at": _now(),
        "source_sha": source_sha,
        "nodes": [_local_node(args.repo_root), remote],
        "ssh_access": {
            "macbook-pro": "LOCAL",
            "imac": "PASS" if snap.ssh_reachable else "UNREACHABLE",
        },
        "worker_readiness": {
            "macbook-pro": "UNKNOWN",
            "imac": "READY" if snap.worker_ready else "NOT_RUN",
        },
        "qualification": {
            "SSH_ACCESS_PASS": bool(snap.ssh_reachable),
            "REMOTE_EXECUTION_PASS": False,
            "DISTRIBUTED_DELEGATION_PASS": False,
            "FACTORY_INTEGRATION_PASS": False,
            "TEMPORAL_INTEGRATION_PASS": False,
            "MONITORING_PASS": False,
            "DISTRIBUTED_QUALIFICATION_PASS": False,
            "reason": "Only node observation is included in this snapshot; live run qualification is recorded separately.",
        },
        "notes": [
            "SSH reachability, worker readiness and machine availability are separate fields.",
            "Active runs come from execution-node run state, not inferred from tmux sessions.",
        ],
    }
    text = json.dumps(doc, indent=2, sort_keys=True) + "\n"
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text)
        os_chmod_600(out)
        print(json.dumps({"ok": True, "out": str(out), "nodes": [n["node_id"] for n in doc["nodes"]]}, sort_keys=True))
    else:
        print(text, end="")
    return 0


def os_chmod_600(path: Path) -> None:
    try:
        path.chmod(0o600)
    except OSError:
        pass


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="alphadev-imac", description="Authorized AlphaDev iMac execution-node CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    st = sub.add_parser("status", help="read-only node status")
    st.add_argument("--json", action="store_true")
    st.set_defaults(func=cmd_status)

    dr = sub.add_parser("doctor", help="bounded read-only node checks")
    dr.add_argument("--json", action="store_true")
    dr.set_defaults(func=cmd_doctor)

    hb = sub.add_parser("heartbeat-start", help="start the tmux node heartbeat beacon")
    hb.set_defaults(func=cmd_heartbeat_start)

    gitp = sub.add_parser("git", help="bounded Git transfer operations")
    gs = gitp.add_subparsers(dest="git_cmd", required=True)
    sync = gs.add_parser("sync", help="export exact local SHA and sync remote bare repository")
    sync.add_argument("--source-sha", required=True)
    sync.add_argument("--repo-root", default=str(REPO_ROOT))
    sync.set_defaults(func=cmd_git_sync)
    collect = gs.add_parser("collect", help="fetch a remote task branch into refs/remotes/imac/<task>")
    collect.add_argument("--task-id", required=True)
    collect.add_argument("--repo-id", default="alpha-wiki-creator")
    collect.add_argument("--repo-root", default=str(REPO_ROOT))
    collect.set_defaults(func=cmd_git_collect)

    task = sub.add_parser("task", help="bounded direct execution-node task operations")
    ts = task.add_subparsers(dest="task_cmd", required=True)
    run = ts.add_parser("run", help="dispatch a validated TaskAssignment")
    run.add_argument("--spec", required=True)
    run.set_defaults(func=cmd_task_run)
    status = ts.add_parser("status")
    status.add_argument("--run-id", required=True)
    status.set_defaults(func=cmd_task_status)
    logs = ts.add_parser("logs")
    logs.add_argument("--run-id", required=True)
    logs.add_argument("--max-bytes", type=int, default=20000)
    logs.set_defaults(func=cmd_task_logs)
    cancel = ts.add_parser("cancel")
    cancel.add_argument("--run-id", required=True)
    cancel.set_defaults(func=cmd_task_cancel)
    collect_t = ts.add_parser("collect")
    collect_t.add_argument("--run-id", required=True)
    collect_t.set_defaults(func=cmd_task_collect)

    mon = sub.add_parser("monitoring", help="monitoring read-model snapshots")
    ms = mon.add_subparsers(dest="mon_cmd", required=True)
    snap = ms.add_parser("snapshot", help="emit execution-node monitoring snapshot")
    snap.add_argument("--out", default=None)
    snap.add_argument("--repo-root", default=str(REPO_ROOT))
    snap.add_argument("--source-sha", default=None)
    snap.set_defaults(func=cmd_monitoring_snapshot)

    ctx = sub.add_parser("context", help="context provenance checks across nodes")
    cs = ctx.add_subparsers(dest="ctx_cmd", required=True)
    verify = cs.add_parser("verify", help="verify canonical context files on node at exact SHA")
    verify.add_argument("--source-sha", required=True)
    verify.add_argument("--repo-id", default="alpha-wiki-creator")
    verify.add_argument("--repo-root", default=str(REPO_ROOT))
    verify.set_defaults(func=cmd_context_verify)
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return int(args.func(args))
    except ExecutionNodeError as exc:
        print(json.dumps({"ok": False, "code": exc.code, "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
