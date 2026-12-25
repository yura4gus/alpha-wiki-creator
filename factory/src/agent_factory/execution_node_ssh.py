"""SSH/tmux adapter for the execution-node port (no Temporal dependency).

Domain validation lives in ``execution_node.py``.  This adapter turns a
validated assignment into a bounded remote execution inside an isolated Git
worktree on the authorized node, using only stdlib Python and deterministic
remote scripts sent over SSH stdin.  No remote orchestration server, shared
credential, or hard-coded host address is stored here; the SSH alias and remote
binary paths are configuration.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Mapping

from .execution_node import (
    DuplicateRunError,
    ExecutionNodeError,
    ExecutionNodePort,
    ExecutionNodeTransportError,
    NodeResources,
    NodeSnapshot,
    ScopeViolation,
    StaleSourceError,
    SyncResult,
    TaskAssignment,
    validate_assignment,
)

_REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_NODE_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")
_MAX_SCRIPT_BYTES = 24 * 1024 * 1024
_MAX_BUNDLE_BYTES = 16 * 1024 * 1024


class SshCommandTransport:
    """Real subprocess transport; tests inject a fake with the same method."""

    def __init__(self, ssh_binary: str = "ssh", connect_timeout: int = 10) -> None:
        self.ssh_binary = ssh_binary
        self.connect_timeout = connect_timeout

    def run_script(self, alias: str, script: str, timeout: int = 60) -> str:
        argv = [
            self.ssh_binary,
            "-o", "BatchMode=yes",
            "-o", f"ConnectTimeout={self.connect_timeout}",
            alias,
            "/opt/homebrew/bin/python3.12 -",
        ]
        try:
            proc = subprocess.run(
                argv,
                input=script,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ExecutionNodeTransportError(f"ssh transport failed: {type(exc).__name__}") from exc
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip().splitlines()
            raise ExecutionNodeTransportError(
                f"ssh remote command exited {proc.returncode}: {(detail[-1] if detail else 'no detail')[:200]}"
            )
        return proc.stdout


_REMOTE_COMMON = r'''
import base64, hashlib, json, os, re, shutil, signal, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

PATH = "/Users/yuragus/.local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
os.environ["PATH"] = PATH
HOME = Path.home()
BASE = HOME / ".local/share/alphadev-imac"
REPOS = BASE / "repos"
RUNS = BASE / "runs"
NODE_DIR = BASE / "node"
HEARTBEAT = NODE_DIR / "heartbeat.json"
PYTHON = "/opt/homebrew/bin/python3.12"
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
NODE_ID = "__NODE_ID__"
OP = "__OP__"
REQUEST = __REQUEST__

def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def run(argv, cwd=None, timeout=60, env=None):
    e = dict(os.environ)
    if env:
        e.update(env)
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=e)

def write_json(path, obj, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp." + str(os.getpid()))
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n")
    os.chmod(tmp, mode)
    os.replace(tmp, path)

def read_json(path, default=None):
    try:
        return json.loads(path.read_text())
    except Exception:
        return default

def git_bin():
    return shutil.which("git") or "/usr/bin/git"

def tmux_bin():
    return shutil.which("tmux") or "/opt/homebrew/bin/tmux"

def repo_path(repo_id):
    if not isinstance(repo_id, str) or not REPO_RE.fullmatch(repo_id):
        raise ValueError("invalid repository alias")
    return REPOS / (repo_id + ".git")

def run_id_valid(run_id):
    if not isinstance(run_id, str) or not ID_RE.fullmatch(run_id):
        raise ValueError("invalid run_id")
    return run_id

def resources():
    arch = run(["uname", "-m"]).stdout.strip() or "UNKNOWN"
    cpu = None
    mem = None
    try:
        p = run(["sysctl", "-n", "hw.ncpu", "hw.memsize"])
        parts = p.stdout.split()
        if len(parts) >= 2:
            cpu, mem = int(parts[0]), int(parts[1])
        elif len(parts) == 1:
            cpu = int(parts[0])
    except Exception:
        pass
    free_disk = None
    try:
        free_disk = shutil.disk_usage(HOME).free
    except Exception:
        pass
    try:
        load1 = os.getloadavg()[0]
    except Exception:
        load1 = None
    return {"architecture": arch, "cpu_cores": cpu, "memory_bytes": mem,
            "storage_available_bytes": free_disk, "load1": load1}

def memory_available():
    try:
        text = run(["vm_stat"]).stdout
        m = re.search(r"page size of (\d+) bytes", text)
        page = int(m.group(1)) if m else 4096
        total = 0
        for name in ("Pages free", "Pages inactive", "Pages speculative"):
            mm = re.search(rf"^{name}:\s+(\d+)\.", text, re.M)
            if mm:
                total += int(mm.group(1)) * page
        return total or None
    except Exception:
        return None

def auth_status():
    codex = {"logged_in": False, "status": "UNKNOWN"}
    try:
        p = run(["codex", "login", "status"], timeout=15)
        out = (p.stdout + p.stderr).strip()
        codex = {"logged_in": p.returncode == 0 and "Logged in" in out,
                 "status": "logged_in" if p.returncode == 0 and "Logged in" in out else "not_logged_in"}
    except Exception as exc:
        codex = {"logged_in": False, "status": "UNKNOWN"}
    opencode = {"authenticated_integrations": 0, "status": "UNKNOWN"}
    try:
        p = run(["opencode", "auth", "list", "--format", "json"], timeout=15)
        data = json.loads(p.stdout or "[]")
        count = len(data) if isinstance(data, list) else 0
        opencode = {"authenticated_integrations": count, "status": "authenticated" if count else "none"}
    except Exception:
        pass
    return {"codex": codex, "opencode": opencode}

def tmux_sessions():
    try:
        p = run([tmux_bin(), "ls"], timeout=10)
        names = []
        for line in p.stdout.splitlines():
            if ":" in line:
                names.append(line.split(":", 1)[0].strip())
        return names
    except Exception:
        return []

def worker_ready():
    sessions = tmux_sessions()
    if not any(name == "alphadev-imac-worker" for name in sessions):
        return False, "temporal worker tmux session absent"
    try:
        p = run(["pgrep", "-f", "agent_factory.worker"], timeout=5)
        return (p.returncode == 0, "worker process observed" if p.returncode == 0 else "worker process absent")
    except Exception:
        return False, "worker process check unavailable"

def scan_runs(include_terminal=False):
    out = []
    if not RUNS.exists():
        return out
    for d in sorted(RUNS.iterdir()):
        if not d.is_dir():
            continue
        state = read_json(d / "state.json", {})
        if not state:
            continue
        if not include_terminal and state.get("status") not in {"QUEUED", "RUNNING"}:
            continue
        out.append(state)
    return out

def perform_inspect_common():
    res = resources()
    sessions = tmux_sessions()
    wready, wreason = worker_ready()
    hb = read_json(HEARTBEAT)
    auth = auth_status()
    active = scan_runs(include_terminal=False)
    return {
        "node_id": NODE_ID,
        "node_label": "iMac",
        "observed_at": now(),
        "resources": res,
        "memory_available_bytes": memory_available(),
        "tmux_sessions": sessions,
        "worker_ready": wready,
        "worker_detail": wreason,
        "direct_executor_ready": bool(shutil.which("git") and shutil.which("tmux") and Path(PYTHON).exists()),
        "auth": auth,
        "heartbeat": hb,
        "active_runs": active,
        "recent_runs": sorted(scan_runs(include_terminal=True), key=lambda s: str(s.get("finished_at") or s.get("started_at") or s.get("queued_at") or ""), reverse=True)[:20],
    }
'''

_RUNNER_SOURCE = r'''import json, os, signal, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

RUN_DIR = Path(__file__).resolve().parent
ASSIGNMENT = json.loads((RUN_DIR / "assignment.json").read_text())
RUNTIME = json.loads((RUN_DIR / "runtime.json").read_text())
STATE = RUN_DIR / "state.json"
LOG = RUN_DIR / "task.log"
WT = RUN_DIR / "wt"
PATH = "/Users/yuragus/.local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
os.environ["PATH"] = PATH


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_state(**updates):
    cur = {}
    try:
        cur = json.loads(STATE.read_text())
    except Exception:
        cur = {}
    if cur.get("status") in {"CANCELED"} and "status" not in updates:
        return
    cur.update(updates)
    tmp = STATE.with_suffix(".tmp." + str(os.getpid()))
    tmp.write_text(json.dumps(cur, indent=2, sort_keys=True) + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, STATE)


def run(argv, cwd=None, timeout=60, env=None):
    e = dict(os.environ)
    if env:
        e.update(env)
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=e)


def append_log(text):
    if not text:
        return
    with open(LOG, "ab") as fh:
        fh.write(text.encode("utf-8", errors="replace"))
        if not text.endswith("\n"):
            fh.write(b"\n")


def check_owned(changed, owned):
    outside = []
    for path in changed:
        ok = any(path == p.rstrip("/") or path.startswith(p.rstrip("/") + "/") for p in owned)
        if not ok:
            outside.append(path)
    return outside


def main():
    started = time.time()
    started_at = now()
    write_state(status="RUNNING", pid=os.getpid(), started_at=started_at, heartbeat_at=started_at, error="")
    runner = ASSIGNMENT["runner"]
    if runner == "codex":
        model = ASSIGNMENT.get("model", "gpt-5.6-sol")
        codex = os.environ.get("ALPHADEV_CODEX_BIN", "/Users/yuragus/.local/bin/codex")
        cmd = [codex, "exec", "--skip-git-repo-check", "--sandbox", "workspace-write",
               "-c", 'approval_policy="never"', "-c", 'model_provider="openai"',
               "-m", model, ASSIGNMENT["prompt"]]
    elif runner == "unittest":
        cmd = [sys.executable, "-m", "unittest", ASSIGNMENT["test_module"], "-q"]
    elif runner == "sleep":
        cmd = [sys.executable, "-c", f"import time; time.sleep({int(ASSIGNMENT['sleep_seconds'])})"]
    else:
        raise ValueError("unsupported runner")
    timeout = int(ASSIGNMENT["timeout_seconds"])
    timed_out = False
    proc = None
    try:
        with open(LOG, "ab") as log:
            log.write((f"[{started_at}] runner={runner} task={ASSIGNMENT['task_id']} run={ASSIGNMENT['run_id']} sha={ASSIGNMENT['source_sha']}\n").encode())
            proc = subprocess.Popen(cmd, cwd=WT, stdout=log, stderr=subprocess.STDOUT)
            while proc.poll() is None:
                elapsed = time.time() - started
                if elapsed > timeout:
                    timed_out = True
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except Exception:
                        proc.kill()
                    break
                write_state(heartbeat_at=now(), pid=os.getpid(), elapsed_seconds=round(elapsed, 3))
                time.sleep(1)
        rc = proc.returncode if proc is not None else -1
        status = "TIMEOUT" if timed_out else ("PASSED" if rc == 0 else "FAILED")
        git = os.path.join(PATH.split(":")[0], "git")
        if not os.path.exists(git):
            git = "git"
        changed = []
        p = run([git, "status", "--porcelain"], cwd=WT)
        if p.returncode == 0:
            for line in p.stdout.splitlines():
                if len(line) > 3:
                    changed.append(line[3:].strip().strip('"'))
        # Exclude generated caches from authored changes.
        ignored_suffixes = (".pyc",)
        changed = [p for p in changed if not p.endswith(ignored_suffixes) and "__pycache__/" not in p]
        commit_sha = None
        branch = None
        if rc == 0 and changed:
            owned = ASSIGNMENT.get("owned_paths") or []
            outside = check_owned(changed, owned)
            if outside:
                status = "REJECTED_SCOPE"
                append_log(f"ownership violation: changed outside {owned}: {outside}\n")
            else:
                env = {"GIT_AUTHOR_NAME": "AlphaDev Execution Node", "GIT_AUTHOR_EMAIL": "agent@localhost",
                       "GIT_COMMITTER_NAME": "AlphaDev Execution Node", "GIT_COMMITTER_EMAIL": "agent@localhost"}
                run([git, "add", "--", *changed], cwd=WT, env=env)
                run([git, "-c", "user.name=AlphaDev Execution Node", "-c", "user.email=agent@localhost",
                     "commit", "-q", "-m", f"factory({ASSIGNMENT['task_id']}): direct run {ASSIGNMENT['run_id']}"],
                    cwd=WT, env=env)
                hs = run([git, "rev-parse", "HEAD"], cwd=WT)
                commit_sha = hs.stdout.strip() if hs.returncode == 0 else None
                branch = f"factory/{ASSIGNMENT['task_id']}"
                if commit_sha:
                    repo = RUNTIME["repo_path"]
                    pr = run([git, "push", "--quiet", repo, f"{commit_sha}:refs/heads/{branch}"], cwd=WT)
                    if pr.returncode != 0:
                        status = "FAILED"
                        append_log(f"git push failed: {pr.stderr.strip()[:300]}\n")
        write_state(status=status, exit_code=rc, finished_at=now(), heartbeat_at=now(),
                    elapsed_seconds=round(time.time() - started, 3), commit_sha=commit_sha,
                    branch=branch, changed_files=changed, worktree=str(WT),
                    timed_out=timed_out, error="")
    except Exception as exc:
        append_log(f"runner exception: {type(exc).__name__}: {exc}\n")
        write_state(status="ERROR", exit_code=-1, finished_at=now(), heartbeat_at=now(),
                    error=f"{type(exc).__name__}: {str(exc)[:300]}")


if __name__ == "__main__":
    main()
'''


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _script(op: str, node_id: str, request: Mapping[str, Any]) -> str:
    body = f"# ALPHADEV_NODE_OP:{op}\n{_REMOTE_COMMON}\n{_OP_HANDLERS[op]}\n"
    return (
        body.replace("__NODE_ID__", node_id)
        .replace("__OP__", op)
        .replace("__REQUEST__", repr(json.loads(json.dumps(dict(request)))))
    )


_OP_INSPECT = r'''
if OP == "inspect":
    data = perform_inspect_common()
    data["ok"] = True
    print(json.dumps(data, sort_keys=True))
'''

_OP_HEARTBEAT_START = r'''
if OP == "heartbeat_start":
    NODE_DIR.mkdir(parents=True, exist_ok=True)
    hb_script = NODE_DIR / "heartbeat.py"
    hb_script.write_text(r"""
import json, os, shutil, subprocess, time
from datetime import datetime, timezone
from pathlib import Path
PATH = "/Users/yuragus/.local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
os.environ["PATH"] = PATH
HOME = Path.home()
HB = HOME / ".local/share/alphadev-imac/node/heartbeat.json"
def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
def run(argv):
    return subprocess.run(argv, capture_output=True, text=True, timeout=10, env=os.environ)
while True:
    try:
        cpu = run(["sysctl", "-n", "hw.ncpu"]).stdout.strip()
        mem = run(["sysctl", "-n", "hw.memsize"]).stdout.strip()
        load = os.getloadavg()[0]
        free = shutil.disk_usage(HOME).free
        doc = {"node_id": "__NODE_ID__", "observed_at": now(), "cpu_cores": int(cpu) if cpu.isdigit() else None,
               "memory_bytes": int(mem) if mem.isdigit() else None, "load1": round(load, 3),
               "storage_available_bytes": free}
        tmp = HB.with_suffix(".tmp." + str(os.getpid()))
        tmp.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, HB)
    except Exception:
        pass
    time.sleep(5)
""".lstrip())
    os.chmod(hb_script, 0o700)
    tmux = tmux_bin()
    sessions = tmux_sessions()
    if "alphadev-imac-heartbeat" not in sessions:
        subprocess.run([tmux, "new-session", "-d", "-s", "alphadev-imac-heartbeat", PYTHON, str(hb_script)], check=False)
    print(json.dumps({"ok": True, "session": "alphadev-imac-heartbeat", "started": "alphadev-imac-heartbeat" not in sessions}, sort_keys=True))
'''

_OP_SYNC = r'''
if OP == "sync":
    sha = REQUEST.get("source_sha")
    if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
        print(json.dumps({"ok": False, "code": "STALE_SOURCE_SHA", "error": "source_sha must be 40-hex"}))
        raise SystemExit(0)
    repo_id = REQUEST.get("repo_id")
    repo = repo_path(repo_id)
    try:
        bundle = base64.b64decode(REQUEST["bundle_b64"])
    except Exception:
        print(json.dumps({"ok": False, "code": "INVALID_BUNDLE", "error": "bundle decode failed"}))
        raise SystemExit(0)
    if len(bundle) > 16 * 1024 * 1024:
        print(json.dumps({"ok": False, "code": "INVALID_BUNDLE", "error": "bundle limit exceeded"}))
        raise SystemExit(0)
    REPOS.mkdir(parents=True, exist_ok=True)
    bundle_path = REPOS / (".incoming-" + sha + ".bundle")
    bundle_path.write_bytes(bundle)
    os.chmod(bundle_path, 0o600)
    try:
        if not repo.exists():
            subprocess.run([git_bin(), "init", "--bare", "-q", str(repo)], check=True)
        verify = run([git_bin(), "-C", str(repo), "bundle", "verify", str(bundle_path)], timeout=60)
        if verify.returncode != 0:
            print(json.dumps({"ok": False, "code": "INVALID_BUNDLE", "error": verify.stderr.strip()[:300]}))
            raise SystemExit(0)
        heads = run([git_bin(), "-C", str(repo), "bundle", "list-heads", str(bundle_path)])
        refs = [line.split()[1] for line in heads.stdout.splitlines() if len(line.split()) >= 2]
        ref = "refs/alphadev/export/" + sha
        if ref not in refs:
            print(json.dumps({"ok": False, "code": "INVALID_BUNDLE", "error": "bundle lacks expected export ref", "refs": refs[:5]}))
            raise SystemExit(0)
        if run([git_bin(), "-C", str(repo), "cat-file", "-e", sha + "^{commit}"]).returncode != 0:
            fetched = run([git_bin(), "-C", str(repo), "fetch", "--quiet", str(bundle_path), f"{ref}:{ref}"], timeout=120)
            if fetched.returncode != 0:
                print(json.dumps({"ok": False, "code": "SYNC_FAILED", "error": fetched.stderr.strip()[:300]}))
                raise SystemExit(0)
        old_main = run([git_bin(), "--git-dir", str(repo), "rev-parse", "--verify", "-q", "refs/heads/main"]).stdout.strip() or None
        if old_main and old_main != sha:
            anc = run([git_bin(), "-C", str(repo), "merge-base", "--is-ancestor", old_main, sha])
            if anc.returncode != 0:
                print(json.dumps({"ok": False, "code": "NON_FAST_FORWARD", "error": "remote main is not an ancestor of source_sha", "previous_main_sha": old_main}))
                raise SystemExit(0)
        run([git_bin(), "-C", str(repo), "update-ref", "refs/heads/main", sha])
        if run([git_bin(), "-C", str(repo), "cat-file", "-e", sha + "^{commit}"]).returncode != 0:
            print(json.dumps({"ok": False, "code": "STALE_SOURCE_SHA", "error": "commit not present after sync"}))
            raise SystemExit(0)
        count = run([git_bin(), "--git-dir", str(repo), "rev-list", "--count", sha]).stdout.strip()
        print(json.dumps({"ok": True, "source_sha": sha, "repo_path": str(repo), "bundle_verified": True,
                          "ref": "refs/heads/main", "previous_main_sha": old_main, "commit_count": count,
                          "detail": "git bundle verified and fetched over SSH stdin"}, sort_keys=True))
    finally:
        try:
            bundle_path.unlink()
        except FileNotFoundError:
            pass
'''

_OP_DISPATCH = r'''
if OP == "dispatch":
    assignment = REQUEST["assignment"]
    run_id = assignment["run_id"]
    task_id = assignment["task_id"]
    sha = assignment["source_sha"]
    repo = repo_path(assignment["repo"])
    run_dir = RUNS / run_id
    if run_dir.exists():
        print(json.dumps({"ok": False, "code": "DUPLICATE_RUN", "error": f"run {run_id} already exists"}))
        raise SystemExit(0)
    if not repo.exists() or run([git_bin(), "-C", str(repo), "cat-file", "-e", sha + "^{commit}"]).returncode != 0:
        print(json.dumps({"ok": False, "code": "STALE_SOURCE_SHA", "error": f"source_sha {sha} is not present in {repo}"}))
        raise SystemExit(0)
    for active in scan_runs(include_terminal=False):
        if active.get("repo_path") == str(repo):
            def owned_overlap(a, b):
                aa, bb = a.rstrip("/") + "/", b.rstrip("/") + "/"
                return aa.startswith(bb) or bb.startswith(aa)
            if any(owned_overlap(pa, pb) for pa in assignment.get("owned_paths", []) for pb in active.get("owned_paths", [])):
                print(json.dumps({"ok": False, "code": "SCOPE_CONFLICT", "error": f"active run {active.get('run_id')} overlaps ownership"}))
                raise SystemExit(0)
    RUNS.mkdir(parents=True, exist_ok=True)
    run_dir.mkdir(parents=False, exist_ok=False)
    wt = run_dir / "wt"
    add = run([git_bin(), "-C", str(repo), "worktree", "add", "--detach", str(wt), sha], timeout=120)
    if add.returncode != 0:
        shutil.rmtree(run_dir, ignore_errors=True)
        print(json.dumps({"ok": False, "code": "WORKTREE_FAILED", "error": add.stderr.strip()[:300]}))
        raise SystemExit(0)
    (run_dir / "assignment.json").write_text(json.dumps(assignment, indent=2, sort_keys=True) + "\n")
    os.chmod(run_dir / "assignment.json", 0o600)
    runtime = {"repo_path": str(repo), "node_id": NODE_ID, "main_sha": sha}
    (run_dir / "runtime.json").write_text(json.dumps(runtime, indent=2, sort_keys=True) + "\n")
    os.chmod(run_dir / "runtime.json", 0o600)
    runner = run_dir / "runner.py"
    runner.write_text(base64.b64decode(REQUEST["runner_b64"]).decode("utf-8"))
    os.chmod(runner, 0o700)
    (run_dir / "task.log").write_text("", encoding="utf-8")
    os.chmod(run_dir / "task.log", 0o600)
    state = {
        "schema": "agent-factory.execution-run/1",
        "task_id": task_id, "run_id": run_id, "node_id": NODE_ID,
        "source_sha": sha, "repo": assignment["repo"], "repo_path": str(repo),
        "owned_paths": assignment.get("owned_paths", []),
        "runner": assignment["runner"], "agent_id": assignment.get("agent_id"),
        "role_id": assignment.get("role_id"), "parent_task_id": assignment.get("parent_task_id"),
        "parent_run_id": assignment.get("parent_run_id"),
        "delegation_depth": assignment.get("delegation_depth", 0),
        "max_delegation_depth": assignment.get("max_delegation_depth", 2),
        "acceptance_criteria": assignment.get("acceptance_criteria", []),
        "result_destination": assignment.get("result_destination"),
        "session_id": assignment.get("session_id"), "parent_session_id": assignment.get("parent_session_id"),
        "model": assignment.get("model"),
        "status": "QUEUED", "queued_at": now(), "heartbeat_at": now(),
        "worktree": str(wt), "branch": None, "commit_sha": None, "exit_code": None,
        "changed_files": [], "elapsed_seconds": 0, "tmux_session": None, "error": "",
        "log_path": str(run_dir / "task.log"),
    }
    session = "alphadev-imac-run-" + run_id[:40]
    state["tmux_session"] = session
    write_json(run_dir / "state.json", state)
    tmux = tmux_bin()
    started = subprocess.run([tmux, "new-session", "-d", "-s", session, PYTHON, str(runner)], capture_output=True, text=True)
    if started.returncode != 0:
        write_json(run_dir / "state.json", {**state, "status": "ERROR", "error": (started.stderr or "tmux start failed")[:300], "finished_at": now()})
        print(json.dumps({"ok": False, "code": "DISPATCH_FAILED", "error": (started.stderr or "tmux failed")[:300]}))
        raise SystemExit(0)
    print(json.dumps({"ok": True, "state": state}, sort_keys=True))
'''

_OP_STATUS = r'''
if OP == "status":
    run_id = run_id_valid(REQUEST.get("run_id"))
    state = read_json(RUNS / run_id / "state.json")
    if state is None:
        print(json.dumps({"ok": False, "code": "RUN_NOT_FOUND", "error": f"run {run_id} not found"}))
        raise SystemExit(0)
    hb = state.get("heartbeat_at")
    age = None
    if hb:
        try:
            age = round((datetime.now(timezone.utc) - datetime.fromisoformat(hb.replace("Z", "+00:00"))).total_seconds(), 3)
        except Exception:
            pass
    state["heartbeat_age_seconds"] = age
    print(json.dumps({"ok": True, "state": state}, sort_keys=True))
'''

_OP_LOGS = r'''
if OP == "logs":
    run_id = run_id_valid(REQUEST.get("run_id"))
    max_bytes = int(REQUEST.get("max_bytes", 20000))
    if max_bytes < 1 or max_bytes > 200000:
        max_bytes = 20000
    log = RUNS / run_id / "task.log"
    state = read_json(RUNS / run_id / "state.json")
    if state is None or not log.exists():
        print(json.dumps({"ok": False, "code": "RUN_NOT_FOUND", "error": f"run {run_id} not found"}))
        raise SystemExit(0)
    data = log.read_bytes()
    text = data[-max_bytes:].decode("utf-8", errors="replace")
    print(json.dumps({"ok": True, "state": state, "log_tail": text, "log_bytes": len(data),
                      "log_sha256": hashlib.sha256(data).hexdigest()}, sort_keys=True))
'''

_OP_CANCEL = r'''
if OP == "cancel":
    run_id = run_id_valid(REQUEST.get("run_id"))
    state_path = RUNS / run_id / "state.json"
    state = read_json(state_path)
    if state is None:
        print(json.dumps({"ok": False, "code": "RUN_NOT_FOUND", "error": f"run {run_id} not found"}))
        raise SystemExit(0)
    if state.get("status") in {"PASSED", "FAILED", "TIMEOUT", "CANCELED", "ERROR", "REJECTED_SCOPE"}:
        print(json.dumps({"ok": True, "state": state, "already_terminal": True}, sort_keys=True))
        raise SystemExit(0)
    pid = state.get("pid")
    killed = False
    if isinstance(pid, int) and pid > 1:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(os.getpgid(pid), sig)
                killed = True
            except ProcessLookupError:
                break
            except Exception:
                try:
                    os.kill(pid, sig)
                    killed = True
                except Exception:
                    break
            time.sleep(0.3)
    sess = state.get("tmux_session")
    if isinstance(sess, str) and sess.startswith("alphadev-imac-run-"):
        subprocess.run([tmux_bin(), "kill-session", "-t", sess], capture_output=True)
    state.update({"status": "CANCELED", "finished_at": now(), "heartbeat_at": now(),
                  "exit_code": state.get("exit_code") if state.get("exit_code") is not None else -15,
                  "error": "canceled via execution-node adapter"})
    write_json(state_path, state)
    with open(RUNS / run_id / "task.log", "ab") as fh:
        fh.write((f"[{now()}] canceled by operator request; process_killed={killed}\n").encode())
    print(json.dumps({"ok": True, "state": state, "already_terminal": False}, sort_keys=True))
'''

_OP_COLLECT = r'''
if OP == "collect":
    run_id = run_id_valid(REQUEST.get("run_id"))
    max_bytes = int(REQUEST.get("max_bytes", 20000))
    state = read_json(RUNS / run_id / "state.json")
    log = RUNS / run_id / "task.log"
    if state is None:
        print(json.dumps({"ok": False, "code": "RUN_NOT_FOUND", "error": f"run {run_id} not found"}))
        raise SystemExit(0)
    text = ""
    if log.exists():
        data = log.read_bytes()
        text = data[-max_bytes:].decode("utf-8", errors="replace")
    print(json.dumps({"ok": True, "state": state, "log_tail": text}, sort_keys=True))
'''

_OP_EXPORT_BUNDLE = r'''
if OP == "export_bundle":
    repo = repo_path(REQUEST.get("repo_id"))
    task_id = REQUEST.get("task_id")
    if not isinstance(task_id, str) or not ID_RE.fullmatch(task_id):
        print(json.dumps({"ok": False, "code": "UNAUTHORIZED_SCOPE", "error": "invalid task_id"}))
        raise SystemExit(0)
    branch = "refs/heads/factory/" + task_id
    if not repo.exists() or run([git_bin(), "-C", str(repo), "rev-parse", "--verify", "-q", branch]).returncode != 0:
        print(json.dumps({"ok": False, "code": "BRANCH_NOT_FOUND", "error": f"branch factory/{task_id} not found"}))
        raise SystemExit(0)
    tmp = REPOS / (".export-" + task_id + ".bundle")
    try:
        p = run([git_bin(), "-C", str(repo), "bundle", "create", str(tmp), branch], timeout=120)
        if p.returncode != 0:
            print(json.dumps({"ok": False, "code": "EXPORT_FAILED", "error": p.stderr.strip()[:300]}))
            raise SystemExit(0)
        data = tmp.read_bytes()
        if len(data) > 16 * 1024 * 1024:
            print(json.dumps({"ok": False, "code": "BUNDLE_LIMIT", "error": "bundle exceeds 16 MiB"}))
            raise SystemExit(0)
        sha = run([git_bin(), "-C", str(repo), "rev-parse", branch]).stdout.strip()
        print(json.dumps({"ok": True, "bundle_b64": base64.b64encode(data).decode("ascii"),
                          "branch": "factory/" + task_id, "head_sha": sha}, sort_keys=True))
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
'''

_OP_CONTEXT_VERIFY = r'''
if OP == "context_verify":
    sha = REQUEST.get("source_sha")
    if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
        print(json.dumps({"ok": False, "code": "STALE_SOURCE_SHA", "error": "source_sha must be 40-hex"}))
        raise SystemExit(0)
    repo = repo_path(REQUEST.get("repo_id"))
    if not repo.exists() or run([git_bin(), "-C", str(repo), "cat-file", "-e", sha + "^{commit}"]).returncode != 0:
        print(json.dumps({"ok": False, "code": "STALE_SOURCE_SHA", "error": "source_sha not present on node"}))
        raise SystemExit(0)
    expected = REQUEST.get("expected") or {}
    checked = {}
    passed = True
    for rel, exp in sorted(expected.items()):
        p = run([git_bin(), "-C", str(repo), "show", f"{sha}:{rel}"], timeout=30)
        if p.returncode != 0:
            checked[rel] = {"status": "MISSING", "expected": exp, "actual": None}
            passed = False
            continue
        actual = hashlib.sha256(p.stdout.encode("utf-8")).hexdigest()
        ok = actual == exp
        checked[rel] = {"status": "MATCH" if ok else "MISMATCH", "expected": exp, "actual": actual}
        passed = passed and ok
    print(json.dumps({"ok": True, "passed": passed, "source_sha": sha, "repo_path": str(repo),
                      "files": checked}, sort_keys=True))
'''

_OP_HANDLERS = {
    "inspect": _OP_INSPECT,
    "heartbeat_start": _OP_HEARTBEAT_START,
    "sync": _OP_SYNC,
    "dispatch": _OP_DISPATCH,
    "status": _OP_STATUS,
    "logs": _OP_LOGS,
    "cancel": _OP_CANCEL,
    "collect": _OP_COLLECT,
    "export_bundle": _OP_EXPORT_BUNDLE,
    "context_verify": _OP_CONTEXT_VERIFY,
}

_RUNNER_B64 = _b64(_RUNNER_SOURCE)


class SshExecutionNodeAdapter:
    """ExecutionNodePort implementation over SSH + detached tmux."""

    def __init__(
        self,
        node_id: str,
        *,
        ssh_alias: str | None = None,
        transport: SshCommandTransport | Any | None = None,
        remote_python: str = "/opt/homebrew/bin/python3.12",
    ) -> None:
        if not isinstance(node_id, str) or not _NODE_RE.fullmatch(node_id):
            raise ScopeViolation("invalid node_id")
        self.node_id = node_id
        self.ssh_alias = ssh_alias or node_id
        self.transport = transport or SshCommandTransport()
        self.remote_python = remote_python
        self._repo_roots: dict[str, str] = {}

    def _call(self, op: str, request: Mapping[str, Any], timeout: int = 60) -> dict[str, Any]:
        script = _script(op, self.node_id, request)
        if len(script.encode("utf-8")) > _MAX_SCRIPT_BYTES:
            raise ExecutionNodeError("remote request exceeds script size limit")
        raw = self.transport.run_script(self.ssh_alias, script, timeout=timeout)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ExecutionNodeTransportError("remote response was not valid JSON") from exc
        if not isinstance(data, dict):
            raise ExecutionNodeTransportError("remote response was not a JSON object")
        if data.get("ok") is False:
            code = data.get("code")
            message = str(data.get("error") or code or "remote operation failed")[:400]
            if code == "STALE_SOURCE_SHA":
                raise StaleSourceError(message)
            if code == "DUPLICATE_RUN":
                raise DuplicateRunError(message)
            if code in {"UNAUTHORIZED_SCOPE", "SCOPE_CONFLICT", "NON_FAST_FORWARD"}:
                raise ScopeViolation(message)
            if code == "INVALID_BUNDLE":
                raise ExecutionNodeError(message)
            raise ExecutionNodeError(message)
        return data

    def _node_check(self, node_id: str) -> None:
        if node_id != self.node_id:
            raise ScopeViolation(f"unknown execution node {node_id!r}")

    def inspect(self, node_id: str) -> NodeSnapshot:
        self._node_check(node_id)
        try:
            data = self._call("inspect", {}, timeout=30)
        except Exception as exc:
            return NodeSnapshot(
                node_id=node_id,
                node_label="iMac" if node_id == "imac" else node_id,
                ssh_reachable=False,
                worker_ready=False,
                direct_executor_ready=False,
                access="SSH_UNREACHABLE",
                observed_at=None,
                notes=[f"{type(exc).__name__}: {str(exc)[:160]}"],
            )
        res = data.get("resources") or {}
        resources = NodeResources(
            architecture=str(res.get("architecture") or "UNKNOWN"),
            cpu_cores=res.get("cpu_cores") if isinstance(res.get("cpu_cores"), int) else None,
            memory_bytes=res.get("memory_bytes") if isinstance(res.get("memory_bytes"), int) else None,
            storage_available_bytes=res.get("storage_available_bytes") if isinstance(res.get("storage_available_bytes"), int) else None,
            load1=res.get("load1") if isinstance(res.get("load1"), (int, float)) else None,
        )
        hb = data.get("heartbeat") if isinstance(data.get("heartbeat"), Mapping) else {}
        return NodeSnapshot(
            node_id=node_id,
            node_label=str(data.get("node_label") or node_id),
            ssh_reachable=True,
            worker_ready=bool(data.get("worker_ready")),
            direct_executor_ready=bool(data.get("direct_executor_ready")),
            resources=resources,
            access="SSH_PASS",
            auth=dict(data.get("auth") or {}),
            tmux_sessions=list(data.get("tmux_sessions") or []),
            last_heartbeat_at=hb.get("observed_at") if isinstance(hb.get("observed_at"), str) else None,
            observed_at=data.get("observed_at"),
            active_runs=list(data.get("active_runs") or []),
            recent_runs=list(data.get("recent_runs") or []),
            notes=[str(data.get("worker_detail") or "")] if data.get("worker_detail") else [],
        )

    def start_heartbeat(self, node_id: str) -> dict[str, Any]:
        self._node_check(node_id)
        return self._call("heartbeat_start", {}, timeout=30)

    def sync_source(self, node_id: str, repo_root: str, source_sha: str) -> SyncResult:
        self._node_check(node_id)
        if not isinstance(source_sha, str) or not _SHA_RE.fullmatch(source_sha):
            raise StaleSourceError("source_sha must be 40-hex")
        root = Path(repo_root).resolve()
        repo_id = root.name
        if not _REPO_RE.fullmatch(repo_id):
            repo_id = "repo"
        if shutil.which("git") is None:
            raise ExecutionNodeError("local git binary unavailable")
        resolved = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", source_sha + "^{commit}"],
                                  capture_output=True, text=True)
        if resolved.returncode != 0 or resolved.stdout.strip() != source_sha:
            raise StaleSourceError("source_sha is not a commit in the local repository")
        ref = f"refs/alphadev/export/{source_sha}"
        with tempfile.TemporaryDirectory(prefix="alphadev-bundle-") as td:
            bundle = Path(td) / "source.bundle"
            subprocess.run(["git", "-C", str(root), "update-ref", ref, source_sha], check=True,
                           capture_output=True, text=True)
            try:
                proc = subprocess.run(["git", "-C", str(root), "bundle", "create", str(bundle), ref],
                                      capture_output=True, text=True, timeout=120)
                if proc.returncode != 0:
                    raise ExecutionNodeError(f"git bundle create failed: {proc.stderr.strip()[:200]}")
                data = bundle.read_bytes()
            finally:
                subprocess.run(["git", "-C", str(root), "update-ref", "-d", ref],
                               capture_output=True, text=True)
        if len(data) > _MAX_BUNDLE_BYTES:
            raise ExecutionNodeError("git bundle exceeds transfer limit")
        result = self._call("sync", {
            "repo_id": repo_id,
            "source_sha": source_sha,
            "bundle_b64": base64.b64encode(data).decode("ascii"),
        }, timeout=180)
        self._repo_roots[node_id] = repo_id
        return SyncResult(
            ok=True,
            node_id=node_id,
            source_sha=str(result.get("source_sha") or source_sha),
            repo_path=str(result.get("repo_path") or ""),
            bundle_verified=bool(result.get("bundle_verified")),
            ref=result.get("ref"),
            previous_main_sha=result.get("previous_main_sha"),
            detail=str(result.get("detail") or ""),
        )

    def dispatch(self, node_id: str, assignment: TaskAssignment | Mapping[str, Any]) -> dict[str, Any]:
        self._node_check(node_id)
        norm = validate_assignment(assignment)
        if norm["node_id"] != node_id:
            raise ScopeViolation("assignment target does not match adapter node")
        if not _REPO_RE.fullmatch(str(norm["repo"])):
            raise ScopeViolation("repo must be a registered repository alias")
        request = {"assignment": norm, "runner_b64": _RUNNER_B64}
        data = self._call("dispatch", request, timeout=90)
        return data

    def status(self, node_id: str, run_id: str) -> dict[str, Any]:
        self._node_check(node_id)
        if not isinstance(run_id, str) or not _ID_RE.fullmatch(run_id):
            raise ScopeViolation("invalid run_id")
        return self._call("status", {"run_id": run_id}, timeout=30)

    def logs(self, node_id: str, run_id: str, max_bytes: int = 20000) -> dict[str, Any]:
        self._node_check(node_id)
        if not isinstance(run_id, str) or not _ID_RE.fullmatch(run_id):
            raise ScopeViolation("invalid run_id")
        return self._call("logs", {"run_id": run_id, "max_bytes": max_bytes}, timeout=30)

    def cancel(self, node_id: str, run_id: str) -> dict[str, Any]:
        self._node_check(node_id)
        if not isinstance(run_id, str) or not _ID_RE.fullmatch(run_id):
            raise ScopeViolation("invalid run_id")
        return self._call("cancel", {"run_id": run_id}, timeout=30)

    def collect(self, node_id: str, run_id: str) -> dict[str, Any]:
        self._node_check(node_id)
        if not isinstance(run_id, str) or not _ID_RE.fullmatch(run_id):
            raise ScopeViolation("invalid run_id")
        return self._call("collect", {"run_id": run_id}, timeout=30)

    def verify_context(
        self,
        node_id: str,
        repo_id: str,
        source_sha: str,
        expected_hashes: Mapping[str, str],
    ) -> dict[str, Any]:
        self._node_check(node_id)
        if not isinstance(repo_id, str) or not _REPO_RE.fullmatch(repo_id):
            raise ScopeViolation("invalid repo_id")
        if not isinstance(source_sha, str) or not _SHA_RE.fullmatch(source_sha):
            raise StaleSourceError("source_sha must be 40-hex")
        if not isinstance(expected_hashes, Mapping):
            raise ScopeViolation("expected hashes must be a mapping")
        clean = {}
        for key, value in expected_hashes.items():
            if not isinstance(key, str) or not key or key.startswith("/") or ".." in key.split("/"):
                raise ScopeViolation("unsafe context path")
            if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
                raise ScopeViolation("expected hashes must be 64-hex")
            clean[key] = value
        return self._call(
            "context_verify",
            {"repo_id": repo_id, "source_sha": source_sha, "expected": clean},
            timeout=60,
        )

    def collect_branch(self, node_id: str, repo_id: str, task_id: str, local_repo_root: str) -> dict[str, Any]:
        self._node_check(node_id)
        if not isinstance(task_id, str) or not _ID_RE.fullmatch(task_id):
            raise ScopeViolation("invalid task_id")
        if not isinstance(repo_id, str) or not _REPO_RE.fullmatch(repo_id):
            raise ScopeViolation("invalid repo_id")
        result = self._call("export_bundle", {"repo_id": repo_id, "task_id": task_id}, timeout=120)
        bundle = base64.b64decode(result["bundle_b64"])
        if len(bundle) > _MAX_BUNDLE_BYTES:
            raise ExecutionNodeError("exported bundle exceeds limit")
        root = Path(local_repo_root).resolve()
        if shutil.which("git") is None:
            raise ExecutionNodeError("local git binary unavailable")
        with tempfile.TemporaryDirectory(prefix="alphadev-import-") as td:
            path = Path(td) / "remote.bundle"
            path.write_bytes(bundle)
            verify = subprocess.run(["git", "-C", str(root), "bundle", "verify", str(path)],
                                    capture_output=True, text=True, timeout=60)
            if verify.returncode != 0:
                raise ExecutionNodeError(f"remote bundle verify failed: {verify.stderr.strip()[:200]}")
            local_ref = f"refs/remotes/imac/{task_id}"
            proc = subprocess.run(
                ["git", "-C", str(root), "fetch", "--quiet", str(path),
                 f"refs/heads/factory/{task_id}:{local_ref}"],
                capture_output=True, text=True, timeout=120,
            )
            if proc.returncode != 0:
                raise ExecutionNodeError(f"git fetch failed: {proc.stderr.strip()[:200]}")
            head = subprocess.run(["git", "-C", str(root), "rev-parse", local_ref],
                                  capture_output=True, text=True)
        return {
            "ok": True,
            "node_id": node_id,
            "task_id": task_id,
            "local_ref": local_ref,
            "head_sha": head.stdout.strip(),
            "remote_head_sha": result.get("head_sha"),
            "branch": result.get("branch"),
        }
