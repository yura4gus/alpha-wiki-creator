"""Offline unit tests for tools.agent_ops_bridge (no network, no daemons, fast)."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from tools import agent_ops_bridge as b


def test_atomic_write_private_json_non_overwrite_and_mode(tmp_path: Path) -> None:
    target = tmp_path / "inbox" / "msg-1.json"
    ref = b.atomic_write_private_json(target, {"hello": "мир", "n": 1})
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert ref["mode"] == "0o600" and ref["bytes"] == target.stat().st_size
    assert ref["sha256"] == b.sha256_file(target)
    assert json.loads(target.read_text(encoding="utf-8")) == {"hello": "мир", "n": 1}

    # Non-overwrite default refuses to replace immutable message
    with pytest.raises(FileExistsError):
        b.atomic_write_private_json(target, {"replaced": True}, overwrite=False)
    assert json.loads(target.read_text(encoding="utf-8"))["n"] == 1

    # Atomic cursor overwrite updates mode and removes stale fields
    b.atomic_write_private_json(target, {"cursor": 2}, overwrite=True)
    assert json.loads(target.read_text(encoding="utf-8")) == {"cursor": 2}
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert not list(target.parent.glob(f".{target.name}.tmp.*"))


def test_atomic_write_rejects_nan_and_cleans_temp(tmp_path: Path) -> None:
    target = tmp_path / "bad.json"
    with pytest.raises(ValueError):
        b.atomic_write_private_json(target, {"x": float("nan")})
    assert not target.exists()
    assert not list(tmp_path.glob("*.tmp.*")) and not list(tmp_path.glob(".*.tmp.*"))


def test_file_ref_and_verify_reject_directory_and_tamper(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not a regular file"):
        b.file_ref(tmp_path)
    # Path("") resolves to '.' directory -> is_file() False -> clean ValueError, never IsADirectoryError
    with pytest.raises(ValueError, match="not a regular file"):
        b.file_ref(Path(""))

    f = tmp_path / "receipt.json"
    ref = b.atomic_write_private_json(f, {"status": "PASS"})
    b.verify_file_ref(ref, require_private_mode=True)
    assert b.verify_file_ref(ref) == f

    tampered = dict(ref, sha256="0" * 64)
    with pytest.raises(ValueError, match="sha256 mismatch"):
        b.verify_file_ref(tampered)
    f.chmod(0o644)
    with pytest.raises(ValueError, match="mode mismatch"):
        b.verify_file_ref(ref, require_private_mode=True)


def test_claim_once_creates_marker_only_after_validation(tmp_path: Path) -> None:
    marker = tmp_path / "claim.lock.json"

    def bad_validate():
        raise AssertionError("template placeholder unresolved")

    with pytest.raises(AssertionError):
        b.claim_once(marker, validate=bad_validate)
    assert not marker.exists(), "validation failure must NOT burn claim marker"

    with pytest.raises(ValueError):
        b.claim_once(marker, validate=lambda: False)
    assert not marker.exists()

    res1 = b.claim_once(marker, validate=lambda: True, claim_text="run A")
    assert res1["claimed"] is True and res1["reason"] == "claimed"
    assert stat.S_IMODE(marker.stat().st_mode) == 0o600

    res2 = b.claim_once(marker, validate=lambda: True, claim_text="run A again")
    assert res2["claimed"] is False and res2["reason"] == "claim_exists"
    assert "run A again" not in marker.read_text(encoding="utf-8")


def test_claim_once_already_done_short_circuit(tmp_path: Path) -> None:
    marker = tmp_path / "claim.json"
    called = {"validate": 0}

    def validate():
        called["validate"] += 1

    out = b.claim_once(marker, validate=validate, already_done=lambda: True)
    assert out["claimed"] is False and out["reason"] == "already_completed"
    assert called["validate"] == 0 and not marker.exists()


def test_command_already_seen_only_checks_input_command_not_read_content() -> None:
    parts = [
        {
            "type": "tool",
            "tool": "read",
            "state": {
                "status": "completed",
                "input": {"filePath": "/tmp/approved_script.py"},
                "output": "python run.py --execute --confirm-window",
            },
        },
        {
            "type": "text",
            "text": "The approval mentions python run.py --execute --confirm-window",
        },
        {
            "type": "tool",
            "tool": "bash",
            "state": {
                "status": "completed",
                "input": {"command": "ls -la /tmp"},
                "output": "ok",
            },
        },
    ]
    assert b.command_already_seen(parts, "--execute --confirm-window") is False
    parts.append({
        "type": "tool",
        "data": {"tool": "bash", "state": {"input": {"command": "python run.py --execute --confirm-window"}}},
    })
    assert b.command_already_seen(parts, "--execute --confirm-window") is True
    assert b.command_already_seen(parts, "") is False


def test_is_idle_messages_sorted_and_retry_compaction_excluded() -> None:
    idle_msg = {"type": "idle", "time": {"created": 300}}
    msgs = [
        {"type": "assistant", "finish": "tool-calls", "time": {"created": 100}},
        {"type": "user", "time": {"created": 200}},
        idle_msg,
    ]
    # Deliberately pass out of order — must sort by time.created
    assert b.is_idle_messages(list(reversed(msgs))) is True
    assert b.is_idle_messages([{"type": "assistant", "finish": "stop", "time": {"created": 1}}]) is True
    assert b.is_idle_messages([{"type": "assistant", "finish": "tool-calls", "time": {"created": 1}}]) is False
    assert b.is_idle_messages([]) is False
    assert b.is_idle_messages([idle_msg, {"type": "compaction", "time": {"created": 400}}]) is False
    assert b.is_idle_messages([idle_msg, {"type": "assistant", "retry": True, "time": {"created": 400}}]) is False
    # SQLite / wrapped data shape also works via time_created fallback
    assert b.is_idle_messages([
        {"data": {"type": "idle"}, "time_created": 50},
        {"data": {"type": "assistant", "finish": "tool-calls"}, "time_created": 10},
    ]) is True


def test_inbox_signature_and_wake_once_dedup() -> None:
    ids1 = ["m2", "m1"]
    ids2 = ["m1", "m2"]
    assert b.inbox_signature(ids1) == b.inbox_signature(ids2)
    assert b.inbox_signature(ids1) != b.inbox_signature(["m1", "m2", "m3"])

    cur = {}
    assert b.should_wake_for_inbox(cur, "ses_a", ids1, is_idle=True) is True
    assert b.should_wake_for_inbox(cur, "ses_a", ids1, is_idle=False) is False
    cur = b.record_inbox_wake(cur, "ses_a", ids1)
    assert b.should_wake_for_inbox(cur, "ses_a", ids2, is_idle=True) is False
    assert b.should_wake_for_inbox(cur, "ses_a", ids1 + ["m3"], is_idle=True) is True
    assert b.should_wake_for_inbox(cur, "ses_a", [], is_idle=True) is False


def test_failure_recovery_bounded_never_retry_or_compaction() -> None:
    cur = {}
    kw = dict(is_idle=True, outcome="failed", retry_active=False, compaction_active=False)
    assert b.should_recover_failure(cur, "ses_f", "marker-1", **kw) is True
    cur = b.record_failure_resume(cur, "ses_f", "marker-1")
    assert b.should_recover_failure(cur, "ses_f", "marker-1", **kw) is True
    cur = b.record_failure_resume(cur, "ses_f", "marker-1")
    assert b.should_recover_failure(cur, "ses_f", "marker-1", **kw) is False
    # New failure timestamp resets the bound
    assert b.should_recover_failure(cur, "ses_f", "marker-2", **kw) is True
    assert b.should_recover_failure(cur, "ses_f", "marker-2", **dict(kw, retry_active=True)) is False
    assert b.should_recover_failure(cur, "ses_f", "marker-2", **dict(kw, compaction_active=True)) is False
    assert b.should_recover_failure(cur, "ses_f", "marker-2", is_idle=False, outcome="failed") is False
    assert b.should_recover_failure(cur, "ses_f", "marker-2", is_idle=True, outcome="succeeded") is False


def test_cursor_persistence_atomic_0600(tmp_path: Path) -> None:
    p = tmp_path / "cursor.json"
    assert b.load_cursor(p) == {}
    cur = b.record_inbox_wake({}, "ses_1", ["m1"])
    ref = b.save_cursor(p, cur)
    assert ref["mode"] == "0o600"
    assert b.load_cursor(p) == cur


def test_verify_script_self_hash_avoids_circular_pin(tmp_path: Path) -> None:
    script = tmp_path / "wrapper.py"
    script.write_text("print('ok')\n", encoding="utf-8")
    digest = b.sha256_file(script)
    assert b.verify_script_self_hash(script, digest) is True
    assert b.verify_script_self_hash(script, digest.upper()) is True
    assert b.verify_script_self_hash(script, "z" * 64) is False
    assert b.verify_script_self_hash(script, "abc") is False
    assert b.verify_script_self_hash(tmp_path / "missing.py", digest) is False


def test_exclusive_flock_cross_process_single_instance(tmp_path: Path) -> None:
    lock = tmp_path / "supervisor.lock"
    code = (
        "import sys\n"
        "from tools import agent_ops_bridge as b\n"
        f"with b.exclusive_flock({str(lock)!r}) as locked:\n"
        "    print('ACQUIRED' if locked else 'BUSY')\n"
    )
    env = dict(os.environ, PYTHONPATH=str(Path(b.__file__).resolve().parents[1]), PYTHONDONTWRITEBYTECODE="1")
    with b.exclusive_flock(lock) as held:
        assert held is True
        assert stat.S_IMODE(lock.stat().st_mode) == 0o600
        child = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=15)
        assert child.returncode == 0, child.stderr
        assert "BUSY" in child.stdout and "ACQUIRED" not in child.stdout

    # After release lock is free again and lock file was NOT unlinked
    assert lock.is_file()
    with b.exclusive_flock(lock) as held2:
        assert held2 is True


def test_wait_for_files_match_deadline_stop_and_min_mtime(tmp_path: Path) -> None:
    target = tmp_path / "result.json"
    old = tmp_path / "old.json"
    old.write_text('{"old": true}', encoding="utf-8")
    old_time = time.time() - 3600
    os.utime(old, (old_time, old_time))

    # min_mtime skips old file and times out with JSON summary (CLI exit 2)
    t0 = time.monotonic()
    res_timeout = b.wait_for_files(
        [tmp_path / "missing.json", old], timeout_seconds=0.2, poll_seconds=0.02, min_mtime=time.time() - 5
    )
    assert res_timeout["matched"] is False and res_timeout["reason"] == "deadline_exceeded"
    assert time.monotonic() - t0 < 1.5

    # Background thread writes valid target after short delay -> matched
    def producer():
        time.sleep(0.12)
        b.atomic_write_private_json(target, {"status": "DONE"})

    th = threading.Thread(target=producer)
    th.start()
    try:
        res = b.wait_for_files([target], timeout_seconds=3.0, poll_seconds=0.02)
    finally:
        th.join(timeout=5)
    assert res["matched"] is True and res["file"]["sha256"] == b.sha256_file(target)

    # stop-file exits early with reason=stop_file (CLI exit 3)
    stop = tmp_path / "stop.flag"
    stop.write_text("stop", encoding="utf-8")
    res_stop = b.wait_for_files(
        [tmp_path / "never.json"], timeout_seconds=5.0, poll_seconds=0.5, stop_file=stop
    )
    assert res_stop["matched"] is False and res_stop["reason"] == "stop_file"


def test_wait_for_files_predicate_errors_are_logged_visibly(tmp_path: Path, capsys) -> None:
    target = tmp_path / "ready.json"
    target.write_text("{}", encoding="utf-8")
    log_file = tmp_path / "watch.log"

    def broken_predicate(p: Path):
        raise RuntimeError("schema key missing")

    res = b.wait_for_files(
        [target], predicate=broken_predicate, timeout_seconds=0.08, poll_seconds=0.02, log_file=log_file
    )
    assert res["matched"] is False and res["predicate_errors"] >= 1
    assert "schema key missing" in capsys.readouterr().err
    assert log_file.is_file() and "schema key missing" in log_file.read_text(encoding="utf-8")
    assert stat.S_IMODE(log_file.stat().st_mode) == 0o600


def test_cli_watch_lock_and_exit_codes(tmp_path: Path, capsys) -> None:
    target = tmp_path / "msg.json"
    target.write_text("{}", encoding="utf-8")
    lock = tmp_path / "watcher.lock"

    rc0 = b.main(["watch-files", "--path", str(target), "--timeout-seconds", "1", "--poll-seconds", "0.05",
                  "--lock-file", str(lock)])
    out0 = json.loads(capsys.readouterr().out.strip())
    assert rc0 == 0 and out0["matched"] is True

    # Hold lock in parent and invoke CLI in-process -> duplicate instance exits 0 immediately
    with b.exclusive_flock(lock) as held:
        assert held is True
        rc_dup = b.main(["watch-files", "--path", str(tmp_path / "never.json"),
                         "--timeout-seconds", "10", "--lock-file", str(lock)])
        out_dup = json.loads(capsys.readouterr().out.strip())
        assert rc_dup == 0 and out_dup["reason"] == "duplicate_instance_skipped"

    rc2 = b.main(["watch-files", "--path", str(tmp_path / "never.json"), "--timeout-seconds", "0.05",
                  "--poll-seconds", "0.01"])
    out2 = json.loads(capsys.readouterr().out.strip())
    assert rc2 == 2 and out2["matched"] is False and out2["reason"] == "deadline_exceeded"

    stop = tmp_path / "stop"
    stop.write_text("x", encoding="utf-8")
    rc3 = b.main(["watch-files", "--path", str(tmp_path / "never.json"), "--timeout-seconds", "1",
                  "--stop-file", str(stop)])
    out3 = json.loads(capsys.readouterr().out.strip())
    assert rc3 == 3 and out3["reason"] == "stop_file"


def test_cli_put_verify_and_self_hash(tmp_path: Path, capsys) -> None:
    src = tmp_path / "payload.json"
    src.write_text('{"k": "v"}', encoding="utf-8")
    dst = tmp_path / "box" / "m.json"
    assert b.main(["put-json", "--target", str(dst), "--json-file", str(src)]) == 0
    ref_out = json.loads(capsys.readouterr().out.strip())
    assert ref_out["ok"] is True and ref_out["ref"]["mode"] == "0o600"

    # Immutable second put without --overwrite exits 1
    assert b.main(["put-json", "--target", str(dst), "--json-file", str(src)]) == 1
    capsys.readouterr()

    ref_file = tmp_path / "ref.json"
    ref_file.write_text(json.dumps(ref_out["ref"]), encoding="utf-8")
    assert b.main(["verify-ref", "--ref-json", str(ref_file), "--require-private-mode"]) == 0
    capsys.readouterr()

    script = tmp_path / "s.py"
    script.write_text("x = 1\n", encoding="utf-8")
    sha = b.sha256_file(script)
    assert b.main(["self-hash", "--script", str(script), "--expected-sha256", sha]) == 0
    capsys.readouterr()
    assert b.main(["self-hash", "--script", str(script), "--expected-sha256", "f" * 64]) == 1
    capsys.readouterr()
