"""Deterministic local coordination primitives for agent sessions (no LLM in loop).

Small stdlib-only building blocks for AlphaDev / Alpha-Wiki agent operations:
* private atomic JSON mailbox/cursor writes (mode ``0600``) and sha256 file refs;
* non-blocking single-instance ``fcntl.flock`` guard;
* single-fire ``O_CREAT|O_EXCL`` claim marker created ONLY AFTER validation passes;
* pure session idle / inbox-signature / bounded failure-recovery decision helpers;
* bounded local-only file event watcher suitable for ``shell(background=True)``
  (the harness ``<background-result kind="shell">`` notification wakes the model
  turn on process exit, spending zero LLM tokens while waiting).

Boundaries:
* This module is NOT a task manager, workflow engine or daemon supervisor. X-Plan
  remains sole task authority, Temporal remains durable workflow state for Factory
  workflows, and no parallel task/queue framework is created here.
* Local files only: no network calls, no subprocess execution, no Stage/GitLab/X-Plan
  mutations, and no restart of OpenCode service or any existing daemons/proxies.
* Pattern source: knowledge transfer playbook
  ``DEV_AUTOMATION_PLAYBOOK_FOR_ALPHADEV_OPS_20261231.md``
  sha256 ``eef69746735dc135a21b4115c89efd8577e47599d6820fa97dbd008134b2ab28``
  (patterns adapted to AlphaDev boundaries; transfer grants no new permissions).
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import math
import os
import stat
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

MAX_DEFAULT_FAILURE_RESUMES = 2


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path | str) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_ref(path: Path | str) -> dict[str, Any]:
    """Return hash-pinned file reference; reject directories and missing paths.

    Uses ``Path.is_file()`` (never bare ``.exists()`` where ``Path("")`` resolves
    to ``.`` and is a directory whose read would raise ``IsADirectoryError``).
    """
    p = Path(path)
    if not p.is_file():
        raise ValueError(f"not a regular file: {str(p)!r}")
    st = p.stat()
    return {
        "path": str(p),
        "sha256": sha256_file(p),
        "bytes": st.st_size,
        "mode": oct(stat.S_IMODE(st.st_mode)),
    }


def verify_file_ref(ref: Mapping[str, Any], *, require_private_mode: bool = False) -> Path:
    """Re-verify path, byte count and sha256 on disk; raise ValueError on mismatch."""
    if not isinstance(ref, Mapping):
        raise ValueError("file ref must be an object")
    raw_path = ref.get("path")
    if not isinstance(raw_path, str) or not raw_path:
        raise ValueError("file ref missing non-empty path")
    for key in ("sha256", "bytes"):
        if key not in ref:
            raise ValueError(f"file ref missing {key}")
    actual = file_ref(raw_path)
    if actual["sha256"] != str(ref["sha256"]).lower():
        raise ValueError(f"sha256 mismatch for {raw_path}")
    if int(actual["bytes"]) != int(ref["bytes"]):
        raise ValueError(f"byte size mismatch for {raw_path}")
    if require_private_mode and actual["mode"] != "0o600":
        raise ValueError(f"mode mismatch for {raw_path}: expected 0o600, got {actual['mode']}")
    return Path(raw_path)


def atomic_write_private_json(
    path: Path | str,
    payload: Any,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Write strict JSON atomically in the same directory with mode ``0600``.

    When ``overwrite=False`` (default, for immutable mailbox/receipt messages),
    publishes via POSIX ``os.link`` after fsync so an existing target is NEVER
    replaced and readers never see a partial file. ``overwrite=True`` uses
    ``os.replace`` atomically (for cursors/heartbeats owned by one writer).
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.tmp.", dir=str(target.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        if overwrite:
            os.replace(tmp, target)
        else:
            os.link(tmp, target)  # fails atomically with FileExistsError if target exists
            os.unlink(tmp)
        os.chmod(target, 0o600)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return file_ref(target)


@contextlib.contextmanager
def exclusive_flock(lock_path: Path | str):
    """Non-blocking exclusive flock context; yields True if acquired else False.

    The lock file is intentionally never unlinked on exit: unlinking a shared flock
    inode can let another process lock a new inode while the first still holds the
    old one. Lock file permissions are kept at ``0600``.
    """
    p = Path(lock_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(p), os.O_CREAT | os.O_RDWR, 0o600)
    acquired = False
    try:
        os.fchmod(fd, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except OSError:
            acquired = False
        yield acquired
    finally:
        if acquired:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


def claim_once(
    marker_path: Path | str,
    *,
    validate: Callable[[], Any],
    claim_text: str = "",
    already_done: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Single-fire claim via ``O_CREAT|O_EXCL`` created ONLY AFTER ``validate()`` passes.

    Idempotency order: (1) ``already_done`` check and existing marker check before
    validation side effects; (2) all validation assertions run first — if any
    assertion raises (or ``validate`` returns ``False``), NO marker is created so a
    later valid attempt is not blocked by a burnt marker; (3) exclusive atomic
    marker creation handles concurrent racers.
    """
    marker = Path(marker_path)
    if already_done is not None and already_done():
        return {"claimed": False, "reason": "already_completed", "marker_path": str(marker)}
    if marker.is_file():
        return {"claimed": False, "reason": "claim_exists", "marker_path": str(marker)}
    outcome = validate()
    if outcome is False:
        raise ValueError("claim validation returned False; marker not created")

    record = json.dumps(
        {"created_at": _utc_now(), "claim_text": str(claim_text)},
        ensure_ascii=False,
        sort_keys=True,
    ) + "\n"
    try:
        fd = os.open(str(marker), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return {"claimed": False, "reason": "claim_exists", "marker_path": str(marker)}
    try:
        os.fchmod(fd, 0o600)
        data = record.encode("utf-8")
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    return {"claimed": True, "reason": "claimed", "marker": file_ref(marker)}


def command_already_seen(tool_parts: Iterable[Mapping[str, Any]], needle: str) -> bool:
    """True only if a tool ``state.input.command`` string contains ``needle``.

    Never inspects file text being ``read`` or tool output strings: reading an
    approval script whose source contains ``--execute`` must not be mistaken for
    having executed it.
    """
    if not needle:
        return False
    for part in tool_parts:
        if not isinstance(part, Mapping):
            continue
        body = part.get("data") if isinstance(part.get("data"), Mapping) else part
        state = body.get("state") if isinstance(body.get("state"), Mapping) else {}
        inp = state.get("input") if isinstance(state.get("input"), Mapping) else {}
        cmd = inp.get("command")
        if isinstance(cmd, str) and needle in cmd:
            return True
    return False


def _unwrap_message(message: Mapping[str, Any]) -> Mapping[str, Any]:
    data = message.get("data")
    if isinstance(data, Mapping) and any(k in data for k in ("type", "finish", "time", "retry")):
        return data
    return message


def _message_created_key(message: Mapping[str, Any]) -> float:
    body = _unwrap_message(message)
    t = body.get("time")
    val = t.get("created") if isinstance(t, Mapping) else None
    if val is None:
        val = body.get("time_created")
    if val is None and body is not message:
        val = message.get("time_created")
    try:
        return float(val) if val is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def is_idle_messages(messages: Iterable[Mapping[str, Any]]) -> bool:
    """IDLE predicate on session messages sorted by ``time.created`` (never trust order).

    IDLE iff last message has ``type == "idle"`` or ``finish == "stop"`` AND is not
    ``retry`` and not ``type == "compaction"``. Empty list is NOT idle.
    """
    items = [m for m in messages if isinstance(m, Mapping)]
    if not items:
        return False
    last = _unwrap_message(sorted(items, key=_message_created_key)[-1])
    if last.get("retry") or last.get("type") == "compaction":
        return False
    return last.get("type") == "idle" or last.get("finish") == "stop"


def inbox_signature(message_ids: Iterable[str]) -> str:
    """Deterministic sha256 over sorted unread inbox message IDs and count."""
    ids = sorted(str(i) for i in message_ids if i is not None)
    payload = json.dumps({"count": len(ids), "ids": ids}, separators=(",", ":"), sort_keys=True)
    return _sha256_bytes(payload.encode("utf-8"))


def should_wake_for_inbox(
    cursor: Mapping[str, Any],
    session_id: str,
    message_ids: Iterable[str],
    *,
    is_idle: bool,
) -> bool:
    """Wake an IDLE session only once per distinct non-empty unread inbox signature."""
    ids = list(message_ids)
    if not is_idle or not ids:
        return False
    sigs = cursor.get("inbox_sig") if isinstance(cursor.get("inbox_sig"), Mapping) else {}
    return sigs.get(session_id) != inbox_signature(ids)


def should_recover_failure(
    cursor: Mapping[str, Any],
    session_id: str,
    failure_marker: str | int | None,
    *,
    is_idle: bool,
    outcome: str | None,
    retry_active: bool = False,
    compaction_active: bool = False,
    max_resumes: int = MAX_DEFAULT_FAILURE_RESUMES,
) -> bool:
    """Bounded crash recovery: outcome=='failed' & IDLE, never retry/compaction, <= cap per marker."""
    if max_resumes < 0 or failure_marker in (None, ""):
        return False
    if not is_idle or outcome != "failed" or retry_active or compaction_active:
        return False
    store = cursor.get("failure_resumes")
    entry = store.get(session_id) if isinstance(store, Mapping) else None
    used = 0
    if isinstance(entry, Mapping) and entry.get("marker") == str(failure_marker):
        try:
            used = int(entry.get("count", 0))
        except (TypeError, ValueError):
            used = 0
    return used < max_resumes


def record_failure_resume(
    cursor: Mapping[str, Any],
    session_id: str,
    failure_marker: str | int,
) -> dict[str, Any]:
    """Return updated cursor copy recording one VERIFIED recovery send (caller saves after send)."""
    updated = json.loads(json.dumps(dict(cursor)))
    store = updated.setdefault("failure_resumes", {})
    entry = store.get(session_id)
    count = 0
    if isinstance(entry, Mapping) and entry.get("marker") == str(failure_marker):
        count = int(entry.get("count", 0))
    store[session_id] = {"marker": str(failure_marker), "count": count + 1}
    return updated


def record_inbox_wake(cursor: Mapping[str, Any], session_id: str, message_ids: Iterable[str]) -> dict[str, Any]:
    """Return updated cursor copy recording inbox signature AFTER verified send."""
    updated = json.loads(json.dumps(dict(cursor)))
    sigs = updated.setdefault("inbox_sig", {})
    sigs[session_id] = inbox_signature(message_ids)
    return updated


def load_cursor(path: Path | str) -> dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        return {}
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"cursor file is not a JSON object: {p}")
    return data


def save_cursor(path: Path | str, cursor: Mapping[str, Any]) -> dict[str, Any]:
    return atomic_write_private_json(path, dict(cursor), overwrite=True)


def verify_script_self_hash(script_path: Path | str, expected_sha256: str) -> bool:
    """Check script's own sha256 against receipt's wrapper-sha field (avoids circular pin).

    Never embed a script's own sha inside itself when its receipt pins that script;
    instead the wrapper computes ``sha256_file(__file__)`` at runtime and compares
    to the external approval receipt's ``wrapper_sha256`` field.
    """
    expected = str(expected_sha256 or "").strip().lower()
    if len(expected) != 64 or not all(c in "0123456789abcdef" for c in expected):
        return False
    p = Path(script_path)
    return p.is_file() and sha256_file(p) == expected


def _log_exception(log_file: Path | str | None, message: str) -> None:
    line = f"{_utc_now()} {message}\n"
    sys.stderr.write(line)
    sys.stderr.flush()
    if log_file is not None:
        p = Path(log_file)
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, line.encode("utf-8"))
        finally:
            os.close(fd)


def wait_for_files(
    paths: Iterable[Path | str],
    *,
    predicate: Callable[[Path], bool] | None = None,
    timeout_seconds: float,
    poll_seconds: float = 1.0,
    min_mtime: float | None = None,
    stop_file: Path | str | None = None,
    log_file: Path | str | None = None,
) -> dict[str, Any]:
    """Bounded local-only file event wait (zero network/subprocess calls).

    Polls only ``Path.is_file()`` / ``stat()`` and an optional pure file predicate.
    Skips ``*.sha256`` sidecars and files older than ``min_mtime``. Exceptions from
    predicate/stat are logged visibly (stderr + optional ``0600`` log file), never
    silently swallowed in an empty ``except: sleep`` loop. Returns a summary dict on
    both match and deadline so callers exiting with stdout JSON give the model a
    complete ``<background-result>`` payload.
    """
    t_out = float(timeout_seconds)
    t_poll = float(poll_seconds)
    if not math.isfinite(t_out) or t_out <= 0:
        raise ValueError("timeout_seconds must be a positive finite number")
    if not math.isfinite(t_poll) or t_poll <= 0:
        raise ValueError("poll_seconds must be a positive finite number")

    targets = [Path(p) for p in paths]
    started = time.monotonic()
    deadline = started + t_out
    checks = 0
    errors = 0

    while True:
        if stop_file is not None and Path(stop_file).is_file():
            return {
                "matched": False,
                "reason": "stop_file",
                "elapsed_seconds": round(time.monotonic() - started, 4),
                "checks": checks,
                "predicate_errors": errors,
            }
        for candidate in targets:
            try:
                if candidate.name.endswith(".sha256"):
                    continue
                if not candidate.is_file():
                    continue
                if min_mtime is not None and candidate.stat().st_mtime < min_mtime:
                    continue
                checks += 1
                if predicate is None or predicate(candidate):
                    ref = file_ref(candidate)
                    return {
                        "matched": True,
                        "reason": "matched",
                        "path": str(candidate),
                        "file": ref,
                        "elapsed_seconds": round(time.monotonic() - started, 4),
                        "checks": checks,
                        "predicate_errors": errors,
                    }
            except Exception as exc:  # visible logging, never silent swallow
                errors += 1
                _log_exception(log_file, f"watch predicate error on {candidate}: {type(exc).__name__}: {exc}")

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(t_poll, remaining))

    return {
        "matched": False,
        "reason": "deadline_exceeded",
        "elapsed_seconds": round(time.monotonic() - started, 4),
        "checks": checks,
        "predicate_errors": errors,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.agent_ops_bridge",
        description="Local-only atomic 0600 mailbox primitives and bounded flock-protected event watchers.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    watch = sub.add_parser("watch-files", help="Bounded local-only watch for file events (prints JSON summary, exits)")
    watch.add_argument("--path", dest="paths", action="append", required=True, help="Candidate file path (repeatable)")
    watch.add_argument("--timeout-seconds", type=float, default=1200.0, help="Hard wall-clock budget in seconds")
    watch.add_argument("--poll-seconds", type=float, default=2.0, help="Local stat poll interval in seconds")
    watch.add_argument("--min-mtime", type=float, default=None, help="Skip files with st_mtime older than this epoch")
    watch.add_argument("--expect-sha256", default=None, help="Match only files whose sha256 equals this hex digest")
    watch.add_argument("--stop-file", default=None, help="Exit early with reason=stop_file when this file exists (exit 3)")
    watch.add_argument("--log-file", default=None, help="Optional 0600 log file for predicate exceptions")
    watch.add_argument("--lock-file", default=None, help="Optional flock path; duplicate instance exits 0 immediately")

    put = sub.add_parser("put-json", help="Atomic 0600 JSON write (immutable by default; --overwrite for cursors)")
    put.add_argument("--target", required=True)
    put.add_argument("--json-file", required=True)
    put.add_argument("--overwrite", action="store_true")

    ver = sub.add_parser("verify-ref", help="Verify a {path, sha256, bytes} file reference")
    ver.add_argument("--ref-json", required=True)
    ver.add_argument("--require-private-mode", action="store_true")

    sh = sub.add_parser("self-hash", help="Verify script file sha256 equals expected wrapper sha256")
    sh.add_argument("--script", required=True)
    sh.add_argument("--expected-sha256", required=True)

    return parser


def main(argv: Iterable[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "watch-files":
        predicate = None
        if args.expect_sha256:
            expected = args.expect_sha256.strip().lower()
            predicate = lambda p: sha256_file(p) == expected

        def run_watch() -> int:
            result = wait_for_files(
                args.paths,
                predicate=predicate,
                timeout_seconds=args.timeout_seconds,
                poll_seconds=args.poll_seconds,
                min_mtime=args.min_mtime,
                stop_file=args.stop_file,
                log_file=args.log_file,
            )
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
            if result["matched"]:
                return 0
            if result["reason"] == "stop_file":
                return 3
            return 2

        if args.lock_file:
            with exclusive_flock(args.lock_file) as locked:
                if not locked:
                    print(json.dumps({
                        "matched": False,
                        "reason": "duplicate_instance_skipped",
                        "lock_file": args.lock_file,
                    }, sort_keys=True))
                    return 0
                return run_watch()
        return run_watch()

    if args.command == "put-json":
        try:
            payload = json.loads(Path(args.json_file).read_text(encoding="utf-8"))
            ref = atomic_write_private_json(args.target, payload, overwrite=args.overwrite)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, sort_keys=True), file=sys.stderr)
            return 1
        print(json.dumps({"ok": True, "ref": ref}, sort_keys=True))
        return 0

    if args.command == "verify-ref":
        try:
            ref = json.loads(Path(args.ref_json).read_text(encoding="utf-8"))
            verify_file_ref(ref, require_private_mode=args.require_private_mode)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, sort_keys=True), file=sys.stderr)
            return 1
        print(json.dumps({"ok": True, "sha256": ref["sha256"]}, sort_keys=True))
        return 0

    if args.command == "self-hash":
        ok = verify_script_self_hash(args.script, args.expected_sha256)
        print(json.dumps({
            "ok": ok,
            "script": args.script,
            "actual_sha256": sha256_file(args.script) if Path(args.script).is_file() else None,
        }, sort_keys=True))
        return 0 if ok else 1

    parser.error(f"unknown command {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
