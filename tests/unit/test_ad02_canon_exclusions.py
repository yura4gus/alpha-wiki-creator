"""Focused coverage for canon_registry defensive fallbacks (AD-02)."""
from __future__ import annotations

import hashlib
from types import SimpleNamespace

from tools import canon_registry as cr


def test_git_blob_sha_falls_back_when_sha1_usedforsecurity_is_unsupported(monkeypatch) -> None:
    expected = hashlib.sha1(b"blob 3\0abc").hexdigest()
    real_sha1 = hashlib.sha1

    def fake_sha1(*args, **kwargs):
        if kwargs.get("usedforsecurity") is False:
            raise TypeError("usedforsecurity unsupported")
        return real_sha1(*args, **kwargs)

    monkeypatch.setattr(cr.hashlib, "sha1", fake_sha1)
    assert cr.git_blob_sha(b"abc") == expected


def test_git_head_info_decodes_text_stdout_fallback(tmp_path, monkeypatch) -> None:
    head = "a" * 40
    blob = "b" * 40

    def fake_run_git(root, args, check=False, text=True):
        if args[:2] == ["rev-parse", "--show-toplevel"]:
            return SimpleNamespace(returncode=0, stdout=str(tmp_path), stderr="")
        if args[:2] == ["rev-parse", "--verify"]:
            return SimpleNamespace(returncode=0, stdout=head, stderr="")
        if args[:2] == ["ls-tree", "-r"]:
            return SimpleNamespace(returncode=0, stdout=f"100644 blob {blob}\tfoo.txt\0", stderr="")
        raise AssertionError(args)

    monkeypatch.setattr(cr, "_run_git", fake_run_git)
    toplevel, head_sha, blobs = cr.git_head_info(tmp_path)
    assert toplevel == tmp_path.resolve()
    assert head_sha == head
    assert blobs == {"foo.txt": blob}


def test_git_show_blob_decodes_text_stdout_fallback(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        cr,
        "_run_git",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="hello", stderr=""),
    )
    assert cr._git_show_blob(tmp_path, "a" * 40, "foo.txt") == b"hello"
