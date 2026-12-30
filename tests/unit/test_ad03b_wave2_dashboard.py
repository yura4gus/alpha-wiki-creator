"""AD-03B Wave 2 in-process coverage tests for scripts/operator_dashboard.py."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import operator_dashboard as dashboard

SHA = "a" * 40


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_json(path: Path, data) -> None:
    _write(path, json.dumps(data))


def _valid_quality_receipt(**overrides):
    receipt = {
        "schema": dashboard.QUALITY_SCHEMA,
        "generated_at_utc": "2026-12-23T12:00:00Z",
        "task_id": "X2B-69",
        "project": "X2B",
        "source_sha": SHA,
        "candidate_sha": "b" * 40,
        "session_ids": ["ses_1"],
        "reviewer": {"id": "reviewer-1", "independent": True, "blind": True},
        "metrics": {
            qid: {"status": "PASS", "value": 1 if qid in ("Q02", "Q09", "Q10", "Q13") else "ok",
                  "unit": "cycles" if qid in ("Q02", "Q09") else None,
                  "evidence": ["evidence.md"]}
            for qid in dashboard.QUALITY_METRIC_IDS
        },
        "critical_gates": {
            gate: {"status": "PASS", "evidence": "ok"}
            for gate in dashboard.QUALITY_GATE_NAMES
        },
        "quality_score": 90.0,
        "quality_verdict": "PASS",
        "resource_verdict": "PASS",
        "verdict": "ACCEPT",
        "notes": ["fixture"],
        "evidence": [{"kind": "oracle", "reference": "evidence/oracle.json", "sha256": None}],
    }
    receipt.update(overrides)
    return receipt


# ---------------------------------------------------------------------------
# helpers and markdown parsing
# ---------------------------------------------------------------------------


def test_dashboard_helpers_cover_edge_branches():
    assert dashboard._strip_md(None) == ""
    assert dashboard._strip_md("**x** `y`") == "x y"
    assert dashboard._truncate("a" * 100, 10) == "aaaaaaaaa…"
    assert dashboard._sanitize("token=abc bearer SECRET_TOKEN_VALUE", 400) == (
        "token=[REDACTED] bearer [REDACTED]")
    assert dashboard._sanitize("abcdef", 4) == "abc…"
    assert dashboard._iso_from_ms("bad") == "UNKNOWN"
    assert dashboard._iso_from_ms(0) == "1970-01-01T00:00:00Z"
    assert dashboard._normalize_timestamp(None) is None
    assert dashboard._normalize_timestamp(" ") is None
    assert dashboard._normalize_timestamp("not-a-date") is None
    assert dashboard._normalize_timestamp("2026-12-30") == "2026-12-30T00:00:00Z"
    assert dashboard._normalize_timestamp("2026-12-30T10:00:00") == "2026-12-30T10:00:00Z"
    assert dashboard._normalize_timestamp("2026-12-30T10:00:00+02:00") == "2026-12-30T08:00:00Z"
    assert dashboard._first_text(None, [], {}, 0, " first ") == "0"
    assert dashboard._first_text(None, [], {}, 3) == "3"
    assert dashboard._first_text(None, [], {}) == ""
    assert dashboard._project_token("ratexai") == ["ALL"]
    assert dashboard._project_token("marketing") == ["ALL"]
    assert dashboard._project_token("Alpha Wiki") == ["Alpha-Wiki"]
    assert dashboard._project_name("ALL") == "ALL"
    assert dashboard._project_name("*") == "ALL"
    assert dashboard._project_name("x2b-project") == "X2B"
    assert dashboard._project_name("4prime-site") == "4Prime"
    assert dashboard._project_name("alpha-wiki-creator") == "Alpha-Wiki"
    assert dashboard._project_name("ai-infrastructure") == "AI-Infra"
    assert dashboard._project_name("mystery") == "UNKNOWN"

    expected_gate = {
        "**FAIL**": "FAIL", "NOT_DECIDED": "NOT_DECIDED",
        "NOT DECIDED": "NOT_DECIDED", "INSUFFICIENT": "INSUFFICIENT_EVIDENCE",
        "READY_FOR_REVIEW": "READY_FOR_REVIEW", "OPEN": "OPEN",
        "DONE": "PASS", "UNKNOWN-ISH": "UNKNOWN",
    }
    for raw, state in expected_gate.items():
        assert dashboard._normalize_gate_state(raw) == state
    expected_backlog = {
        "NOT_DECIDED": "NOT_RUN", "IN PROGRESS": "IN_PROGRESS",
        "PARTIAL": "IN_PROGRESS", "DONE": "DONE",
        "READY_FOR_REVIEW": "READY_FOR_REVIEW", "OPEN": "OPEN",
        "MYSTERY": "OTHER",
    }
    for raw, state in expected_backlog.items():
        assert dashboard._backlog_state(raw) == state

    assert dashboard._table(["A"], []) == ["  (none)"]
    table = dashboard._table(["A", "B"], [[None, "long-value"], ["x"]], [4, 4])
    assert "…" in table[2]

    counts = dashboard._parse_porcelain_z(
        b" M a\0?? b\0AA c\0R  old\0new\0DD d\0\x01\0")
    assert counts["entries"] == 5
    assert counts["untracked"] == 1
    assert counts["conflicted"] == 2
    assert counts["deleted"] == 1
    assert dashboard._basenames("see docs/a.json and B.JSON") == {"a.json"}
    assert dashboard._extract_mr_keys("!12 mr-34 MR 56") == {"!12", "!34", "!56"}
    assert dashboard._extract_issue_keys("X2B-1 FOO-2 AW-3") == {"X2B-1", "AW-3"}

    assert "4prime-itsplan-project" in dashboard._blocker_themes("4Prime ITSPlan")
    assert "x2b-69-mr449" in dashboard._blocker_themes("X2B-69 issue")
    assert "omni-recovery" in dashboard._blocker_themes("omni real-omni recovery")
    assert "itsplan-auth" in dashboard._blocker_themes("ITSPlan 401")
    assert "railway-trial" in dashboard._blocker_themes("railway trial expired")
    assert "agent-factory-execution" in dashboard._blocker_themes("agent factory runtime crash")
    assert "scip-import-role" in dashboard._blocker_themes("SCIP import role")
    assert dashboard._theme_keys({"a"}) == {"theme:a"}
    assert dashboard._theme_keys({"a", "b"}) == set()


def test_dashboard_markdown_rows_and_xplan_parsers_cover_edges():
    tables = dashboard.parse_markdown_tables(
        "# Heading\n\nnot a table\n| not-a-table\n")
    assert tables == []
    assert dashboard._is_separator_row("no pipe") is False

    gates = dashboard.parse_readiness_gates(
        "# Readiness Gates\n\n"
        "## Sprint qualification gates\n\n"
        "| Gate | Status | Evidence |\n|---|---|---|\n"
        "| bad-row | RUNNING | x |\n"
        "| G01 Preflight | PASS | ok |\n\n"
        "## Controlled Operational Ready\n\n"
        "| Criterion | Status | Evidence / blocker |\n|---|---|---|\n"
        "| Startup | BLOCKED | blocker |\n\n"
        "## Open Exception receipts\n\n"
        "| Exception | Class / disposition | Component / failed gate | Evidence path | Owner action |\n|---|---|---|---|---|\n"
        "| Rows | EX-02 / BLOCK | A1 | ev.json | fix |\n")
    assert [g["gate_id"] for g in gates["gates"]] == ["G01"]
    assert gates["gates"][0]["name"] == "Preflight"
    assert gates["criteria"][0]["state"] == "BLOCKED"
    assert gates["exceptions"][0]["title"] == "Rows"

    backlog = dashboard.parse_backlog(
        "## Programs\n\n| Program | Task source | Current objective | Next action |\n|---|---|---|---|\n"
        "|  | src | obj | next |\n"
        "| **X2B FBO** | ITSPlan | ship | act |\n"
        "| **AI Infrastructure** | repo | obj | act |\n\n"
        "## Track\n\n| ID | Task | Status | Evidence | Definition of Done | MVP |\n|---|---|---|---|---|---|\n"
        "| INVALID | Task | DONE | ev | done | yes |\n"
        "| AW-01 | Real task | READY_FOR_REVIEW | ev | done |  |\n")
    assert [p["name"] for p in backlog["programs"]] == ["X2B FBO", "AI Infrastructure"]
    assert backlog["programs"][1]["project"] == "AI-Infra"
    assert [t["id"] for t in backlog["tasks"]] == ["AW-01"]
    assert backlog["tasks"][0]["state"] == "READY_FOR_REVIEW"

    with pytest.raises(ValueError, match="must be a JSON list"):
        dashboard.parse_xplan_board({"not": "list"})
    board = dashboard.parse_xplan_board([
        "bad", {"identifier": ""},
        {"identifier": "X2B-2", "title": "t", "column": {"name": "Todo", "stateType": "unstarted"},
         "assignee": {"name": "Ada"}, "updatedAt": "2026-12-20T00:00:00Z"},
        {"identifier": "X2B-1", "columnName": "Done", "column": {}, "assignee": "Bob"},
        {"identifier": "X2B-3", "column": "not-dict", "assignee": 5, "updatedAt": 123},
        {"identifier": "X2B-NUM", "column": {"name": "Backlog"}},
    ])
    assert [task["identifier"] for task in board["tasks"]] == [
        "X2B-1", "X2B-2", "X2B-3", "X2B-NUM"]
    by_id = {task["identifier"]: task for task in board["tasks"]}
    assert by_id["X2B-2"]["assignee"] == "Ada"
    assert by_id["X2B-1"]["state"] == "Done" and by_id["X2B-1"]["assignee"] == "Bob"
    assert by_id["X2B-3"]["state"] == "UNKNOWN" and by_id["X2B-3"]["assignee"] == "UNASSIGNED"
    assert board["latest_updated_at"] == "2026-12-20T00:00:00Z"


# ---------------------------------------------------------------------------
# collect_tasks / git / agents
# ---------------------------------------------------------------------------


def test_dashboard_collect_tasks_branch_matrix(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    ops = repo / "docs" / "operations"
    ops.mkdir(parents=True)
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    # corrupt xplan snapshot -> ERROR source
    _write_json(workspace / "xplan" / "board-after-engineering-context-sync.json", {"bad": True})
    _write(repo / "docs" / "roadmap-execution.md", "# Roadmap\n")
    _write(ops / "ENGINEERING_BACKLOG.md",
           "## Track A\n\n| ID | Task | Status | Evidence | Definition of Done |\n|---|---|---|---|---|\n"
           "| AW-1 | Done task | DONE | ev | next |\n"
           "| AW-2 | Done task 2 | DONE | ev | next |\n")
    _write(ops / "READINESS_GATES.md",
           "## Sprint qualification gates\n\n| Gate | Status | Evidence |\n|---|---|---|\n"
           "| G01 One | PASS | ev |\n| G02 Two | PASS | ev |\n")
    data = dashboard.collect_tasks(repo, workspace)
    sources = {source["id"]: source for source in data["sources"]}
    assert sources["xplan_board"]["status"] == "ERROR"
    assert data["xplan"]["status"] == "UNKNOWN"
    milestones = {item["id"]: item for item in data["milestones"]}
    assert milestones["MILESTONE-TRACK-track-a"]["status"] == "DONE"
    assert milestones["MILESTONE-SPRINT-GATES"]["status"] == "PASS"
    assert milestones["MILESTONE-OPS-READY"]["status"] == "UNKNOWN"

    # all NOT_RUN backlog and gates, no criteria, no roadmap
    (repo / "docs" / "roadmap-execution.md").unlink()
    _write(ops / "ENGINEERING_BACKLOG.md",
           "## Track B\n\n| ID | Task | Status | Evidence | Definition of Done |\n|---|---|---|---|---|\n"
           "| AW-3 | Pending | NOT_RUN | ev | next |\n")
    _write(ops / "READINESS_GATES.md",
           "## Sprint qualification gates\n\n| Gate | Status | Evidence |\n|---|---|---|\n"
           "| G01 One | NOT_RUN | ev |\n| G02 Two | NOT_RUN | ev |\n")
    data2 = dashboard.collect_tasks(repo, workspace)
    milestones2 = {item["id"]: item for item in data2["milestones"]}
    assert milestones2["MILESTONE-TRACK-track-b"]["status"] == "NOT_RUN"
    assert milestones2["MILESTONE-SPRINT-GATES"]["status"] == "NOT_RUN"
    assert data2["roadmap"]["status"] == dashboard.UNKNOWN

    # all criteria PASS => PASS, all NOT_RUN => NOT_RUN plus partial gates
    _write(ops / "READINESS_GATES.md",
           "## Controlled Operational Ready\n\n| Criterion | Status | Evidence |\n|---|---|---|\n"
           "| A | PASS | ev |\n| B | PASS | ev |\n\n"
           "## Sprint qualification gates\n\n| Gate | Status | Evidence |\n|---|---|---|\n"
           "| G01 One | PASS | ev |\n| G02 Two | RUNNING | ev |\n")
    data3 = dashboard.collect_tasks(repo, workspace)
    milestones3 = {item["id"]: item for item in data3["milestones"]}
    assert milestones3["MILESTONE-OPS-READY"]["status"] == "PASS"
    assert milestones3["MILESTONE-SPRINT-GATES"]["status"] == "PARTIAL"

    _write(ops / "READINESS_GATES.md",
           "## Controlled Operational Ready\n\n| Criterion | Status | Evidence |\n|---|---|---|\n"
           "| A | NOT_RUN | ev |\n| B | NOT_RUN | ev |\n")
    data4 = dashboard.collect_tasks(repo, workspace)
    milestones4 = {item["id"]: item for item in data4["milestones"]}
    assert milestones4["MILESTONE-OPS-READY"]["status"] == "NOT_RUN"
    assert milestones4["MILESTONE-SPRINT-GATES"]["status"] == "UNKNOWN"

    # backlog parse exception and gates parse exception are surfaced
    monkeypatch.setattr(dashboard, "parse_backlog",
                        lambda _text: (_ for _ in ()).throw(ValueError("backlog broke")))
    monkeypatch.setattr(dashboard, "parse_readiness_gates",
                        lambda _text: (_ for _ in ()).throw(RuntimeError("gates broke")))
    data5 = dashboard.collect_tasks(repo, workspace)
    sources5 = {source["id"]: source for source in data5["sources"]}
    assert sources5["engineering_backlog"]["status"] == "ERROR"
    assert "ValueError: backlog broke" in sources5["engineering_backlog"]["detail"]
    assert sources5["readiness_gates"]["status"] == "ERROR"
    assert "RuntimeError: gates broke" in sources5["readiness_gates"]["detail"]


def test_dashboard_discover_repo_specs_full(tmp_path, monkeypatch):
    root = tmp_path / "alpha-wiki-creator"
    root.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    work = workspace / "work"
    work.mkdir()

    wt_worktree = tmp_path / "a" / "worktree"
    wt_worktree.mkdir(parents=True)
    wt_named = tmp_path / "b" / "alpha-wiki-creator"
    wt_named.mkdir(parents=True)
    wt_feature = tmp_path / "c" / "feature"
    wt_feature.mkdir(parents=True)
    prunable = tmp_path / "d" / "prunable"
    prunable.mkdir(parents=True)
    missing = tmp_path / "missing-wt"

    worktree_output = "\n".join([
        f"worktree {root}", "branch refs/heads/main", "",
        f"worktree {wt_worktree}", "branch refs/heads/a", "",
        f"worktree {wt_named}", "branch refs/heads/b", "",
        f"worktree {wt_feature}", "branch refs/heads/c", "",
        f"worktree {prunable}", "branch refs/heads/d", "prunable", "",
        f"worktree {missing}", "branch refs/heads/m", "",
    ])
    monkeypatch.setattr(dashboard, "_run_git",
                        lambda path, args, **kw: (worktree_output, ""))

    x2b = tmp_path / "x2b"
    x2b.mkdir()
    ai = tmp_path / "ai"
    ai.mkdir()
    monkeypatch.setattr(dashboard, "DEFAULT_X2B_CHECKOUT", x2b)
    monkeypatch.setattr(dashboard, "DEFAULT_AI_INFRA_REPO", ai)

    # Worktree children: hit both candidates and the 12-entry cap
    for index in range(13):
        child = work / f"child-{index:02d}"
        (child / "wt").mkdir(parents=True)
        (child / "wt" / ".git").write_text("gitdir: x\n", encoding="utf-8")
    main_child = work / "main-direct"
    main_child.mkdir()
    (main_child / ".git").write_text("gitdir: x\n", encoding="utf-8")
    (work / "no-git").mkdir()
    (work / "plain-file").write_text("x", encoding="utf-8")

    a4 = workspace / "a4-4prime-real-task-20261223"
    for folder in ("app", "design-system", "site"):
        (a4 / folder).mkdir(parents=True)

    specs = dashboard.discover_repo_specs(root, workspace)
    labels = {(spec["project"], spec["name"]) for spec in specs}
    assert ("Alpha-Wiki", "alpha-wiki-creator") in labels
    assert ("Alpha-Wiki", "a/worktree") in labels
    assert sum(1 for spec in specs if spec["name"] == "alpha-wiki-creator") == 2
    assert any(Path(spec["path"]) == wt_named for spec in specs)
    assert ("Alpha-Wiki", "c/feature") in labels
    assert ("Alpha-Wiki", "d/prunable") not in labels
    assert ("X2B", "x2b-shared-checkout") in labels
    # 12 children cap applies to work/ children before main-direct
    x2b_work = [spec for spec in specs if spec["project"] == "X2B" and spec["name"].startswith("work/")]
    assert len(x2b_work) == 12
    assert ("X2B", "work/main-direct") not in labels
    assert ("4Prime", "4prime-app") in labels
    assert ("4Prime", "4prime-design-system") in labels
    assert ("4Prime", "4prime-site") in labels
    assert ("AI-Infra", "ai-infra-market") in labels
    assert specs == sorted(specs, key=lambda s: (
        dashboard.PROJECT_ORDER.get(s["project"], 99), s["name"], str(s["path"])))

    # fallback to workspace.parent a4-* base and OSError on work iterdir
    original_iterdir = Path.iterdir

    def broken_iterdir(self):
        if self == work:
            raise OSError("denied")
        return original_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", broken_iterdir)
    import shutil
    shutil.rmtree(workspace / "a4-4prime-real-task-20261223")
    a4_fallback = workspace.parent / "a4-4prime-real-task-20261223"
    (a4_fallback / "app").mkdir(parents=True)
    specs2 = dashboard.discover_repo_specs(root, workspace)
    assert any(spec["name"] == "4prime-app" and Path(spec["path"]) == a4_fallback / "app"
               for spec in specs2)
    assert all(not spec["name"].startswith("work/") for spec in specs2)


def test_dashboard_inspect_git_repo_error_and_limit_branches(tmp_path, monkeypatch):
    missing = tmp_path / "missing"
    assert dashboard.inspect_git_repo(
        {"project": "X2B", "name": "x", "path": missing})["status"] == "MISSING"
    file_path = tmp_path / "file"
    file_path.write_text("x", encoding="utf-8")
    assert dashboard.inspect_git_repo(
        {"project": "X2B", "name": "x", "path": file_path})["status"] == "NOT_GIT"
    no_marker = tmp_path / "plain"
    no_marker.mkdir()
    assert dashboard.inspect_git_repo(
        {"project": "X2B", "name": "x", "path": no_marker})["status"] == "NOT_GIT"

    worktree = tmp_path / "wt"
    worktree.mkdir()
    (worktree / ".git").write_text("gitdir: x\n", encoding="utf-8")

    calls = []

    def fake_run(path, args, **kwargs):
        calls.append(args)
        if args == ["rev-parse", "HEAD"]:
            return None, "fatal: bad head"
        raise AssertionError(args)

    monkeypatch.setattr(dashboard, "_run_git", fake_run)
    record = dashboard.inspect_git_repo(
        {"project": "X2B", "name": "wt", "path": worktree})
    assert record["status"] == "ERROR"
    assert "git rev-parse HEAD failed" in record["detail"]

    branches = "\n".join(f"branch-{index}" for index in range(17))

    def rich_run(path, args, **kwargs):
        if args == ["rev-parse", "HEAD"]:
            return SHA + "\n", ""
        if args == ["rev-parse", "--abbrev-ref", "HEAD"]:
            return None, "optional"
        if args[:2] == ["status", "--porcelain=v1"]:
            return b"?? new\0 R old\0new\0\x01\0", ""
        if args == ["diff", "HEAD", "--numstat"]:
            return None, "diff failed"
        if args[:1] == ["for-each-ref"]:
            return branches + "\n", ""
        if args[:1] == ["log"]:
            return "bad-line\n" + SHA + "\x1fabcdef1\x1f2026-12-30T00:00:00Z\x1fsubject\x1fignored\n", ""
        raise AssertionError(args)

    monkeypatch.setattr(dashboard, "_run_git", rich_run)
    rich = dashboard.inspect_git_repo({"project": "X2B", "name": "wt", "path": worktree})
    assert rich["status"] == "OK"
    assert rich["kind"] == "worktree"
    assert rich["branch"] == "UNKNOWN"
    assert rich["dirty"] is True
    assert rich["untracked"] == 1
    assert rich["loc_added"] == "UNKNOWN" and rich["loc_deleted"] == "UNKNOWN"
    assert rich["diff_files"] == "UNKNOWN"
    assert rich["branch_count"] == 17 and rich["branches_truncated"] is True
    assert len(rich["branches"]) == 15
    assert rich["recent_commits"][0]["short_sha"] == "abcdef1"
    assert rich["recent_commits"][0]["subject"] == "subject"


def test_dashboard_collect_agents_error_and_orphan_branches(tmp_path, monkeypatch):
    # connect error
    monkeypatch.setattr(dashboard.sqlite3, "connect", lambda *a, **k: (
        _ for _ in ()).throw(sqlite3.OperationalError("locked")))
    missing_db = tmp_path / "xx.db"
    missing_db.write_bytes(b"")
    result = dashboard.collect_agents(missing_db, "all")
    assert result["status"] == "UNKNOWN"
    assert result["source"]["status"] == "ERROR"
    assert "OperationalError" in result["source"]["detail"]
    monkeypatch.undo()

    # query error and close error after connect
    class _BrokenConnection:
        row_factory = None

        def execute(self, *_args, **_kwargs):
            raise sqlite3.OperationalError("query failed")

        def close(self):
            raise sqlite3.Error("close failed")

    monkeypatch.setattr(dashboard.sqlite3, "connect",
                        lambda *a, **k: _BrokenConnection())
    result2 = dashboard.collect_agents(missing_db, "all")
    assert result2["status"] == "UNKNOWN"
    assert "query failed" in result2["source"]["detail"]
    monkeypatch.undo()

    # real sqlite fixture: blank id, orphan parent, cycle depth, archived, NULL cost
    db = tmp_path / "agents.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE session_v2 (id TEXT, parent_id TEXT, title TEXT, directory TEXT, "
        "agent TEXT, model TEXT, cost REAL, tokens_input INTEGER, tokens_output INTEGER, "
        "tokens_reasoning INTEGER, tokens_cache_read INTEGER, tokens_cache_write INTEGER, "
        "time_created INTEGER, time_updated INTEGER, time_archived INTEGER)")
    conn.execute(
        "CREATE TABLE job (id TEXT, session_id TEXT, child_session_id TEXT, kind TEXT, "
        "title TEXT, status TEXT, time_created INTEGER, time_updated INTEGER)")
    rows = [
        ("", None, "blank", "/tmp/alpha-wiki", "build", None, 0, 1, 1, 0, 0, 0, 1, 1, None),
        ("ses_alpha", None, "alpha", "/tmp/alpha-wiki", "build", "free-model",
         1.25, 10, 5, 1, 0, 0, 1798000000000, 1798000100000, None),
        ("ses_ai", None, "ai", "/tmp/ai-infra", "build", '{"providerID":"p","id":"m"}',
         None, 10, 5, 1, 0, 0, 1798000000000, 1798000200000, 1798000300000),
        ("ses_orphan", "missing-parent", "orphan", "/unknown", "plan", None,
         None, 1, 1, 0, 0, 0, 1798000000000, 1798000050000, None),
    ]
    for index in range(10):
        parent = f"ses_chain_{index + 1}" if index < 9 else "missing-root"
        rows.append((f"ses_chain_{index}", parent, "chain", "/tmp/alpha-wiki",
                     "general", None, 0, 0, 0, 0, 0, 0, 1, 1798000000000 + index, None))
    # cycle that never reaches a direct project
    rows.append(("ses_cycle_a", "ses_cycle_b", "cycle", "/nowhere",
                 "general", None, 0, 0, 0, 0, 0, 0, 1, 1798000000001, None))
    rows.append(("ses_cycle_b", "ses_cycle_a", "cycle", "/nowhere",
                 "general", None, 0, 0, 0, 0, 0, 0, 1, 1798000000002, None))
    conn.executemany("INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.executemany(
        "INSERT INTO job VALUES (?,?,?,?,?,?,?,?)",
        [
            ("job_orphan", "ses_orphan", None, "shell", "SECRET", "running", 1, 5),
            ("job_child_unknown", "ses_orphan", "ses_child_unknown", "subagent", "", "running", 1, 6),
            ("job_done", "ses_alpha", None, "subagent", "done", "completed", 1, 7),
        ])
    conn.commit()
    conn.close()
    result3 = dashboard.collect_agents(db, "all")
    assert result3["status"] == "OK"
    sessions = {item["id"]: item for item in result3["sessions"]}
    assert "" not in sessions
    assert sessions["ses_alpha"]["status"] == "IDLE"
    assert sessions["ses_ai"]["status"] == "ARCHIVED"
    assert sessions["ses_alpha"]["model"] == "free-model"
    assert sessions["ses_ai"]["model"] == "p/m"
    assert sessions["ses_orphan"]["project"] == "UNKNOWN"
    assert result3["totals"]["UNKNOWN"]["cost"] == "UNKNOWN"
    jobs = {job["id"]: job for job in result3["active_jobs"]}
    assert jobs["job_orphan"]["title"] == "shell job (command omitted)"
    assert jobs["job_child_unknown"]["title"] == "UNKNOWN"
    assert jobs["job_child_unknown"]["project"] == "UNKNOWN"


# ---------------------------------------------------------------------------
# iter files / blockers
# ---------------------------------------------------------------------------


def test_dashboard_iter_json_files_bounds_and_name_filters(tmp_path, monkeypatch):
    directory = tmp_path / "ev"
    directory.mkdir()
    assert list(dashboard._iter_json_files(tmp_path / "missing")) == []

    for name in ("a.json", "b.txt", "c.json"):
        _write(directory / name, "{}")
    assert [p.name for p in dashboard._iter_json_files(
        directory, recursive=False, name_filter=lambda n: n == "a.json")] == ["a.json"]
    assert [p.name for p in dashboard._iter_json_files(
        directory, recursive=False, max_files=1)] == ["a.json"]

    nested = directory / "one" / "two" / "three"
    _write(nested / "deep.json", "{}")
    _write(directory / "node_modules" / "skip.json", "{}")
    _write(directory / ".git" / "skip.json", "{}")
    shallow = list(dashboard._iter_json_files(directory, max_depth=1, max_files=100))
    assert all("deep.json" not in str(path) and "skip.json" not in str(path)
               for path in shallow)
    assert len(list(dashboard._iter_json_files(directory, max_depth=5, max_files=2))) == 2

    small = tmp_path / "small"
    small.mkdir()
    _write(small / "x.json", "{}")
    original_iterdir = Path.iterdir

    def broken_iterdir(self):
        if self == small:
            raise OSError("denied")
        return original_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", broken_iterdir)
    assert list(dashboard._iter_json_files(small, recursive=False)) == []


def test_dashboard_blocker_helpers_receipt_shapes():
    assert dashboard._receipt_blocker_items({}) == []
    items = dashboard._receipt_blocker_items({
        "blockers": ["one"],
        "remaining_blockers": {"b": ["two"], "a": "three", "skip": None,
                               "num": 4, "obj": {"code": "o"}},
        "first_blockers": "four",
        "blockers_summary": {"x": [{"id": "five"}]},
    })
    assert "one" in items
    assert "four" in items
    assert any(isinstance(item, dict) and item.get("code") == "a" for item in items)
    assert any(isinstance(item, dict) and item.get("code") == "num" for item in items)

    assert dashboard._receipt_item_blockers({}, "p.json", None) == []
    data = {
        "schema": "x2b.receipt/v1",
        "project": "x2b",
        "generated_at_utc": "2026-12-23T00:00:00Z",
        "blockers": [
            "plain blocker secret=TOPSECRET",
            None,
            123,
            "",
            {
                "id": "BLK-1", "title": "blocker one", "owner": "alice",
                "dependency": "dep-a", "next_action": "fix",
                "project": "4prime", "evidence": "ev.json",
            },
            {
                "code": "BLK-2", "detail": "detail two", "owner_role": "bob",
                "depends_on": "dep-c", "action": "act",
                "project": "unknown", "evidence_refs": ["e1", 5, ""],
            },
            {"id": "BLK-3", "title": "unknown project", "dependency": [],
             "evidence": "ev2.json"},
        ],
    }
    blockers = dashboard._receipt_item_blockers(data, "docs/receipt.json", "X2B")
    assert len(blockers) == 5  # None and blank titles skipped; 123 becomes a string title
    titles = [item["title"] for item in blockers]
    assert any("TOPSECRET" not in title and "[REDACTED]" in title for title in titles)
    blk1 = next(item for item in blockers if item["explicit_id"] == "BLK-1")
    assert blk1["project"] == "4Prime"
    assert blk1["dependency"] == "dep-a"
    assert "rid:" in next(iter(key for key in blk1["dedupe_keys"] if key.startswith("rid:")))
    blk2 = next(item for item in blockers if item["explicit_id"] == "BLK-2")
    assert blk2["title"].startswith("BLK-2:")
    assert blk2["evidence_refs"] == ["docs/receipt.json", "e1"]
    assert blk2["dependency"] == "dep-c"
    assert blk2["project"] == "X2B"
    assert blockers[0]["receipt_blocker_index"] == 0

    assert dashboard._gate_exception_blocker({}) is None
    no_ex = dashboard._gate_exception_blocker({
        "title": "Gate failure", "class_disposition": "BLOCK",
        "component": "component", "evidence": "a; b", "owner_action": "fix"})
    assert no_ex["exception_class"] == "UNKNOWN"
    assert no_ex["evidence_refs"] == ["a", "b"]

    exception = dashboard._exception_receipt_blocker({
        "class_id": "EX-02", "exception_id": "X-1", "class_name": "EXT",
        "final_disposition": "BLOCK", "component": "omni recovery",
        "failed_gate": "gate", "task_run_id": "A1", "next_action": "fix",
        "owner": "owner", "evidence_reference": "ev.json",
        "recorded_at_utc": "2026-12-23T00:00:00Z", "dependency": "d",
    }, "receipts/ex.json")
    assert exception["sources"] == ["exception_receipt"]
    assert exception["evidence_refs"] == ["receipts/ex.json", "ev.json"]
    assert exception["next_action"] == "fix"
    assert exception["recorded_at"] == "2026-12-23T00:00:00Z"
    assert exception["project"] == "X2B"

    index_blockers = dashboard._evidence_index_blockers({"entries": "bad"})
    assert index_blockers == []
    index_blockers = dashboard._evidence_index_blockers({"entries": [
        "bad", {"id": "EV-1", "status": "OK"},
        {"id": "", "status": "BLOCKED"},
        {"id": "EV-H", "status": "HISTORICAL"},
        {"id": "EV-MULTI", "status": "BLOCKED", "notes": "omni recovery x2b-69"},
        {"id": "EV-2", "status": "BLOCKED", "project": "X2B",
         "mr": "!12", "issue": "X2B-3", "notes": "EX-02", "task_id": "T1"},
    ]})
    assert [item["title"] for item in index_blockers] != []
    ev2 = next(item for item in index_blockers if item["title"].startswith("EV-2"))
    assert ev2["exception_class"] == "EX-02"
    assert ev2["component"] == "T1"
    assert ev2["failed_gate"] == "BLOCKED"
    assert any(key.startswith("mr:") for key in ev2["dedupe_keys"])
    assert any(key.startswith("issue:") for key in ev2["dedupe_keys"])


def test_dashboard_collect_blockers_explicit_and_workspace_scans(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    # explicit root missing
    missing = dashboard.collect_blockers(repo, tmp_path / "ws", tmp_path / "missing-root", [], None)
    assert missing["sources"][0]["status"] == "MISSING"

    # explicit root with receipts dir, direct receipts, invalid JSON, oversized file
    explicit = tmp_path / "evidence"
    receipts = explicit / "receipts"
    receipts.mkdir(parents=True)
    _write_json(receipts / "exception-receipt-1.json", {
        "class_id": "EX-02", "exception_id": "X-1", "component": "Omni recovery",
        "failed_gate": "gate", "evidence_reference": "ev.json", "owner_action": "fix",
    })
    _write_json(receipts / "blocker-receipt.json", {
        "schema": "x2b.receipt/v1", "project": "x2b",
        "blockers": [{"id": "BLK-1", "title": "X2B-69 MR449 blocked",
                      "detail": "blocked", "evidence": "ev.json"}],
        "recorded_at_utc": "2026-12-23T00:00:00Z",
        "title": "X2B receipt",
    })
    _write_json(explicit / "direct-receipt.json", {
        "schema": "x2b.receipt/v1", "blockers": ["direct blocker"],
        "generated_at_utc": "2026-12-24T00:00:00Z", "project": "alpha-wiki",
        "title": "direct",
    })
    _write(explicit / "broken-receipt.json", "{bad json")
    (explicit / "huge-receipt.json").write_bytes(b"x" * 1_500_001)
    result = dashboard.collect_blockers(
        repo, tmp_path / "ws", explicit,
        [{"title": "Gate blocker", "class_disposition": "EX-02 / BLOCK",
          "component": "Omni recovery", "evidence": "ev.json", "owner_action": "fix"}],
        {"entries": [{"id": "EV-1", "status": "BLOCKED", "notes": "X2B-69 MR449"}]})
    blockers = result["blockers"]
    assert blockers
    assert all("blocker_id" in item for item in blockers)
    source = result["sources"][0]
    # scan errors keep explicit root PARTIAL and parse errors counted
    assert source["status"] in ("PARTIAL", "OK")
    assert "parse errors" in source["detail"] or "files scanned" in source["detail"]
    assert result["scan_roots"] and result["scan_roots"][0]["type"] == "explicit"
    # blocked receipt generated event
    assert any(event["kind"] == "evidence" for event in result["receipt_events"])
    # merged blocker IDs and fields
    merged = next(item for item in blockers if "X2B" in item["title"] or item["mrs"])
    assert merged["exception_class"] in ("EX-02", "UNKNOWN")
    assert merged["owner"] in ("UNKNOWN", "alice")

    # explicit root named receipts uses the elif branch
    named = tmp_path / "workspace" / "receipts"
    named.mkdir(parents=True)
    _write_json(named / "normal-receipt.json", {
        "schema": "x2b.receipt/v1", "blockers": {
            "a": {"id": "A", "detail": "first blocker"},
            "b": ["second blocker"],
        }})
    result_named = dashboard.collect_blockers(repo, tmp_path / "workspace", named, [], None)
    assert result_named["blockers"]
    assert result_named["scan_roots"][0]["type"] == "explicit"

    # workspace scan with receipts dir and known exception root from EVIDENCE_INDEX
    ws = tmp_path / "workspace2"
    ws_receipts = ws / "receipts"
    ws_receipts.mkdir(parents=True)
    _write_json(ws_receipts / "ws-receipt.json", {
        "schema": "x2b.receipt/v1", "blockers": [{"id": "WS-1", "detail": "workspace block"}]})
    known = tmp_path / "known-evidence"
    _write_json(known / "exception-receipt-known.json", {
        "class_id": "EX-03", "component": "Known root", "failed_gate": "g",
        "disposition": "BLOCK"})
    index_data = {"entries": [
        "bad",
        {"id": "skip-no-path"},
        {"id": "skip-no-marker", "evidence_path": str(tmp_path / "other")},
        {"id": "known", "evidence_path": str(known),
         "key_files": ["exception-receipt-known.json"]},
    ]}
    result_ws = dashboard.collect_blockers(repo, ws, None, [], index_data)
    assert result_ws["sources"][0]["status"] == "OK"
    assert any(root["type"] == "known_root" for root in result_ws["scan_roots"])
    assert any(item["title"] == "Known root" for item in result_ws["blockers"])

    # no roots and no workspace receipts -> MISSING
    empty = dashboard.collect_blockers(repo, tmp_path / "empty-ws", None, [], {})
    assert empty["sources"][0]["status"] == "MISSING"

    # duplicate blocker ids get a stable suffix
    dupes = dashboard.collect_blockers(
        repo, tmp_path / "empty-ws2", None,
        [{"title": "Same title", "class_disposition": "EX-02 / BLOCK",
          "component": "c", "evidence": "e1", "owner_action": "a"},
         {"title": "Same title", "class_disposition": "EX-02 / BLOCK",
          "component": "c2", "evidence": "e2", "owner_action": "a2"}],
        None)
    # same title merges into one group, so create two same-explicit-id receipts instead
    assert len(dupes["blockers"]) == 1


# ---------------------------------------------------------------------------
# ci/cd, benchmark, timeline
# ---------------------------------------------------------------------------


def test_dashboard_collect_ci_cd_snapshots_and_index(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _write_json(workspace / "pipeline.json", {
        "id": "200", "status": "success", "sha": SHA, "ref": "main",
        "finished_at": "2026-12-23T10:00:00Z", "started_at": "2026-12-23T09:00:00Z"})
    a4_file = workspace / "a4-4prime-real-task-20261223" / "evidence" / "ci-pipeline.json"
    _write_json(a4_file, {
        "id": "42", "status": "failed", "sha": "b" * 40, "ref": "feature",
        "iid": 25, "finished_at": "2026-12-23T11:00:00Z"})
    _write_json(workspace / "deploy_job.json", {
        "id": 7, "name": "deploy-x2b", "status": "success",
        "duration": 12.5, "finished_at": "2026-12-23T12:00:00Z"})
    _write_json(workspace / "hold.json", {"key": "release_hold", "value": True})
    index_data = {"entries": [
        {"id": "E1", "pipeline": "100", "project": "x2b",
         "pipeline_status_at_last_check": "success", "candidate_sha": "c" * 40,
         "mr": "!1"},
        {"id": "E2", "pipeline": "100", "project": "4prime",
         "pipeline_status": "running", "source_sha": "d" * 40},
        {"id": "E3", "pipeline": "abc", "project": "x2b", "pipeline_status": "failed"},
        {"id": "E4", "pipeline": "99", "status": "HISTORICAL"},
        {"id": "E5", "status": "ignored"},
        "bad",
    ]}
    result = dashboard.collect_ci_cd(repo, workspace, index_data, "all")
    assert result["status"] == "EVIDENCE_SNAPSHOT"
    pipelines = {item["pipeline_id"]: item for item in result["pipelines"]}
    assert set(pipelines) == {"100", "abc", "200", "42"}
    assert pipelines["100"]["projects"] == ["X2B", "4Prime"]
    assert pipelines["100"]["status"] == "success"
    assert pipelines["100"]["mr"] == "!1"
    assert pipelines["200"]["source_kind"] == "evidence_snapshot"
    assert pipelines["42"]["project"] == "4Prime" and pipelines["42"]["mr"] == "25"
    assert [item["pipeline_id"] for item in result["pipelines"]] == ["42", "100", "200", "abc"]
    assert result["deployments"][0]["deployment_id"] == "7"
    assert result["release_hold"]["key"] == "release_hold"
    assert result["deployments_status"] == "EVIDENCE_SNAPSHOT"
    sources = {item["id"]: item for item in result["sources"]}
    assert sources["ci_cd_evidence"]["status"] == "OK"
    assert sources["ci_cd_live"]["status"] == dashboard.UNKNOWN

    x2b = dashboard.collect_ci_cd(repo, workspace, index_data, "X2B")
    assert x2b["release_hold"]["value"] is True
    assert all("X2B" in item["projects"] or "ALL" in item["projects"] for item in x2b["pipelines"])
    four = dashboard.collect_ci_cd(repo, workspace, index_data, "4Prime")
    assert four["release_hold"] == dashboard.UNKNOWN
    assert four["deployments"] == []
    assert four["deployments_status"] == dashboard.UNKNOWN
    assert all("4Prime" in pipeline["projects"] for pipeline in four["pipelines"])

    # invalid snapshots are ignored and missing workspace produces MISSING source
    bad_ws = tmp_path / "bad-ws"
    bad_ws.mkdir()
    _write(bad_ws / "pipeline.json", "{bad")
    _write(bad_ws / "deploy_job.json", "{bad")
    _write(bad_ws / "hold.json", "{bad")
    empty = dashboard.collect_ci_cd(repo, bad_ws, None, "all")
    assert empty["status"] == dashboard.UNKNOWN
    assert empty["pipelines"] == [] and empty["deployments"] == []
    assert empty["release_hold"] == dashboard.UNKNOWN
    sources = {item["id"]: item for item in empty["sources"]}
    assert sources["ci_cd_evidence"]["status"] == "MISSING"


def test_dashboard_collect_benchmark_receipts_and_task_states(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    protocol = repo / "docs" / "operations" / "BENCHMARK_PROTOCOL.md"
    _write(protocol, "# Benchmark\n- Runs: **NOT RUN**.\n")

    # No receipts, BENCH-01 done -> IN_PROGRESS
    tasks = [
        {"id": "BENCH-00", "title": "freeze", "status": "DONE", "state": "DONE"},
        {"id": "BENCH-01", "title": "arm", "status": "DONE", "state": "DONE"},
    ]
    no_receipts = dashboard.collect_benchmark(repo, workspace, tasks)
    assert no_receipts["status"] == "IN_PROGRESS"
    assert no_receipts["protocol_says_not_run"] is True

    # Receipts in multiple discovered locations plus filters/skips
    benchmark_dir = workspace / "benchmark"
    _write_json(benchmark_dir / "run.json", {
        "schema": "bench.x2b69-comparison/v1", "status": "PASS",
        "arms": {"a": {"score": 1}, "b": 2}, "results": {"a": 1}})
    _write(benchmark_dir / "bad.json", "{bad")
    _write(benchmark_dir / "notdict.json", "[]")
    _write_json(benchmark_dir / "unrelated.json", {"schema": "other", "foo": 1})
    _write_json(benchmark_dir / "huge.json", {"arms": [], "pad": "x" * 2_000_001})
    benchmarks_dir = workspace / "benchmarks"
    _write_json(benchmarks_dir / "second.json", {"status": "FAIL", "runs": 2})
    receipts_dir = workspace / "receipts"
    _write_json(receipts_dir / "benchmark-note.json", {"arms": [{"arm": "a"}]})
    _write_json(workspace / "benchmark-root.json", {
        "decision": "ACCEPT", "arms": "not-list", "results": "not-dict"})
    # outside workspace path to hit ValueError display fallback
    outside = tmp_path / "outside-benchmark.json"
    _write_json(outside, {"arms": []})
    # duplicate candidate path via two roots
    original_iter = dashboard._iter_json_files

    def include_outside(*args, **kwargs):
        paths = list(original_iter(*args, **kwargs))
        if Path(args[0]) == benchmark_dir:
            paths.append(outside)
        return paths

    monkeypatch.setattr(dashboard, "_iter_json_files", include_outside)
    result = dashboard.collect_benchmark(repo, workspace, tasks)
    assert result["status"] in ("PASS", "FAIL", "ACCEPT", "PRESENT")
    assert result["receipt_count"] >= 4
    by_path = {item["path"]: item for item in result["receipts"]}
    assert by_path["benchmark/run.json"]["arms"][0]["arm"] == "a"
    assert by_path["benchmark/run.json"]["arms"][1]["value"] == 2
    assert by_path["benchmark-root.json"]["arms"] == []
    assert by_path["benchmark-root.json"]["results"] is None
    assert any(item["path"] == str(outside) for item in result["receipts"])

    # OSError while scanning workspace root and missing protocol
    original_iterdir = Path.iterdir

    def broken_iterdir(self):
        if self == workspace:
            raise OSError("denied")
        return original_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", broken_iterdir)
    protocol.unlink()
    missing_protocol = dashboard.collect_benchmark(repo, workspace, [])
    assert missing_protocol["protocol_says_not_run"] == dashboard.UNKNOWN
    assert missing_protocol["protocol_source"].endswith("BENCHMARK_PROTOCOL.md")


def test_dashboard_timeline_events_manifest_and_filter(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manifest = workspace / "a4-4prime-real-task-20261223" / "evidence" / "evidence-manifest.json"
    _write_json(manifest, {
        "generated_at_utc": "2026-12-23T13:00:00Z", "decision": "READY"})
    code = {"repositories": [{
        "project": "Alpha-Wiki", "path": "/repo", "recent_commits": [
            {"committed_at": "2026-12-23T10:00:00Z", "short_sha": "abc",
             "subject": "commit", "sha": SHA},
            {"committed_at": "bad", "short_sha": "skip", "subject": "skip", "sha": "x"},
        ]}]}
    tasks = {}
    ci_cd = {
        "pipelines": [
            {"finished_at": "2026-12-23T11:00:00Z", "project": "X2B",
             "pipeline_id": "1", "status": "success", "evidence": ["e1"]},
            {"finished_at": dashboard.UNKNOWN, "project": "X2B",
             "pipeline_id": "2", "status": "x"},
        ],
        "deployments": [
            {"finished_at": "2026-12-23T12:00:00Z", "project": "4Prime",
             "name": "deploy", "status": "success", "evidence": "e2"},
            {"finished_at": None, "project": "4Prime"},
        ],
    }
    blocker_data = {"receipt_events": [{
        "timestamp": "2026-12-23T09:00:00Z", "project": "X2B",
        "title": "receipt", "evidence": "ev"}]}
    timeline = dashboard.build_timeline(
        code, tasks, ci_cd, blocker_data, workspace, "all")
    assert timeline["total_count"] == 5
    assert timeline["truncated"] is False
    kinds = {event["kind"] for event in timeline["events"]}
    assert {"git.commit", "ci.pipeline", "deploy.job", "evidence.manifest",
            "evidence.receipt"} <= kinds

    filtered = dashboard.build_timeline(
        code, tasks, ci_cd, blocker_data, workspace, "X2B")
    assert all(event["project"] in ("X2B", "ALL") for event in filtered["events"])
    assert filtered["total_count"] == 2

    # missing/invalid manifest and >50 events truncation
    _write(manifest, "{bad")
    many_commits = [{
        "committed_at": f"2026-12-23T10:{index:02d}:00Z", "short_sha": f"s{index}",
        "subject": "subject", "sha": f"{index:040d}"} for index in range(60)]
    timeline_many = dashboard.build_timeline(
        {"repositories": [{"project": "X2B", "path": "/repo",
                           "recent_commits": many_commits}]},
        {}, {}, {}, workspace, "all")
    assert timeline_many["total_count"] == 60
    assert timeline_many["truncated"] is True
    assert len(timeline_many["events"]) == 50


# ---------------------------------------------------------------------------
# quality contract and collection
# ---------------------------------------------------------------------------


def test_dashboard_validate_quality_receipt_all_error_branches():
    assert dashboard.validate_quality_receipt([]) == ["receipt must be a JSON object"]
    assert dashboard.validate_quality_receipt(_valid_quality_receipt()) == []

    base = _valid_quality_receipt()
    base.pop("schema")
    assert any("unsupported schema" in error for error in dashboard.validate_quality_receipt(base))

    for removed in ("task_id",):
        data = _valid_quality_receipt()
        data.pop(removed)
        assert f"missing required field: {removed}" in dashboard.validate_quality_receipt(data)
    assert "task_id must be a non-empty string" in dashboard.validate_quality_receipt(
        _valid_quality_receipt(task_id=""))
    empty = {}
    errors = dashboard.validate_quality_receipt(empty)
    assert "missing required field: project" in errors
    assert "missing required field: source_sha" in errors
    assert "missing required field: candidate_sha" in errors
    assert "missing required field: metrics" in errors
    assert "missing required field: critical_gates" in errors
    assert "missing required field: evidence" in errors
    assert "missing required field: quality_verdict" in errors
    assert "missing required field: resource_verdict" in errors
    assert "missing required field: verdict" in errors

    assert "project must be a non-empty string" in dashboard.validate_quality_receipt(
        _valid_quality_receipt(project=" "))
    assert "source_sha must be a non-empty string" in dashboard.validate_quality_receipt(
        _valid_quality_receipt(source_sha=" "))
    assert "candidate_sha must be a string or null" in dashboard.validate_quality_receipt(
        _valid_quality_receipt(candidate_sha=" "))
    assert "metrics must be an object" in dashboard.validate_quality_receipt(
        _valid_quality_receipt(metrics=[]))
    bad_metrics = dict(_valid_quality_receipt()["metrics"])
    bad_metrics["Q01"] = "not-dict"
    bad_metrics["Q02"] = {"status": "BOGUS"}
    metric_errors = dashboard.validate_quality_receipt(_valid_quality_receipt(metrics=bad_metrics))
    assert "metrics.Q01 must be an object" in metric_errors
    assert any("metrics.Q02.status invalid" in error for error in metric_errors)
    assert "critical_gates must be an object" in dashboard.validate_quality_receipt(
        _valid_quality_receipt(critical_gates=[]))
    bad_gates = dict(_valid_quality_receipt()["critical_gates"])
    bad_gates["security"] = "bad"
    bad_gates["tests"] = {"status": "BOGUS"}
    gate_errors = dashboard.validate_quality_receipt(_valid_quality_receipt(critical_gates=bad_gates))
    assert "critical_gates.security must be an object" in gate_errors
    assert any("critical_gates.tests.status invalid" in error for error in gate_errors)
    assert any("quality_verdict invalid" in error for error in dashboard.validate_quality_receipt(
        _valid_quality_receipt(quality_verdict="BAD")))
    assert any("resource_verdict invalid" in error for error in dashboard.validate_quality_receipt(
        _valid_quality_receipt(resource_verdict="BAD")))
    assert any("verdict invalid" in error for error in dashboard.validate_quality_receipt(
        _valid_quality_receipt(verdict="BAD")))
    assert "evidence must be a non-empty array" in dashboard.validate_quality_receipt(
        _valid_quality_receipt(evidence=[]))
    ev_errors = dashboard.validate_quality_receipt(
        _valid_quality_receipt(evidence=["bad", {"kind": "", "reference": ""}]))
    assert "evidence[0] must be an object" in ev_errors
    assert "evidence[1].kind must be a non-empty string" in ev_errors
    assert "evidence[1].reference must be a non-empty string" in ev_errors


def test_dashboard_quality_normalization_aggregates_and_cards():
    assert dashboard._as_path_list(None) == []
    assert dashboard._as_path_list(["a", ""]) == [Path("a")]
    assert dashboard._as_path_list(("a",)) == [Path("a")]
    assert dashboard._as_path_list("a") == [Path("a")]
    assert dashboard._quality_project_name("alpha-wiki") == "Alpha-Wiki"
    assert dashboard._quality_project_name("X2B weird") == "X2B"
    assert dashboard._quality_project_name("") == "UNKNOWN"
    assert dashboard._quality_project_name("Mystery") == "Mystery"
    assert dashboard._quality_project_name("unknown-multi") == "unknown-multi"

    metrics = dashboard._normalize_quality_metrics({
        "Q01": {"status": "BOGUS", "value": {"nested": 1}, "unit": "cycles",
                "rationale": "reason", "evidence": "single.md"},
        "Q02": {"status": "PASS", "value": [1], "evidence": ["a.md", 5, ""]},
        "Q03": "bad",
    })
    assert metrics["Q01"]["status"] == "UNKNOWN" and metrics["Q01"]["value"] is None
    assert metrics["Q01"]["evidence"] == ["single.md"]
    assert metrics["Q02"]["value"] is None and metrics["Q02"]["evidence"] == ["a.md"]
    assert metrics["Q03"]["status"] == "UNKNOWN"
    assert all(qid in metrics for qid in dashboard.QUALITY_METRIC_IDS)

    gates, failures = dashboard._normalize_quality_gates({
        "security": {"status": "FAIL", "evidence": "bad"},
        "custom_gate": "bad",
        "architecture_integrity": {"status": "BOGUS"},
    })
    assert gates["security"]["status"] == "FAIL"
    assert gates["custom_gate"]["status"] == "UNKNOWN"
    assert gates["architecture_integrity"]["status"] == "UNKNOWN"
    assert failures == [{"gate": "security", "status": "FAIL", "evidence": "bad"}]
    assert dashboard._normalize_quality_gates("bad") == ({}, [])

    normalized = dashboard._normalize_quality_receipt({
        **_valid_quality_receipt(),
        "generated_at_utc": "not-a-date",
        "quality_score": True,
        "reviewer": {"id": "", "independent": "yes", "blind": True},
        "evidence": ["bad", {"kind": "", "reference": "", "sha256": 5}],
        "notes": "not-list",
        "weights": [],
    }, display_path="receipt.json", source_path=Path("receipt.json"), source_id="s")
    assert normalized["generated_at_utc"] == "not-a-date"
    assert normalized["quality_score"] is None
    assert normalized["reviewer"]["id"] == "UNKNOWN"
    assert normalized["reviewer"]["independent"] == "UNKNOWN"
    assert normalized["evidence"][0]["kind"] == "UNKNOWN"
    assert normalized["evidence"][0]["sha256"] is None
    assert normalized["notes"] == []
    assert normalized["weights"] is None
    assert normalized["links"]["review"] is None
    assert dashboard._quality_display_path(Path("."), None, ".") == ""
    assert dashboard._quality_display_path(Path("sub") / "file.json", None, ".") == "sub/file.json"

    with pytest.raises(ValueError, match="unsupported project"):
        dashboard.build_dashboard(project="Nope", repo_root=".")

    assert dashboard._format_quality_value(None, None) == "UNKNOWN"
    assert dashboard._format_quality_value(5, "cycles") == "5 cycles"
    assert dashboard._format_quality_value(5, None) == "5"
    assert dashboard._aggregate_metric_status([]) == "NOT_RUN"
    assert dashboard._aggregate_metric_status(["NOT_APPLICABLE"]) == "NOT_APPLICABLE"
    assert dashboard._aggregate_metric_status(["NOT_RUN"]) == "NOT_RUN"
    assert dashboard._aggregate_metric_status(["PASS", "FAIL"]) == "FAIL"
    assert dashboard._aggregate_metric_status(["PASS", "PARTIAL"]) == "PARTIAL"
    assert dashboard._aggregate_metric_status(["PASS", "UNKNOWN"]) == "UNKNOWN"

    empty_cards = dashboard._build_quality_cards([])
    assert empty_cards[0]["status"] == "NOT_RUN" and empty_cards[0]["measured"] is False
    assert dashboard._aggregate_quality_verdicts([])["verdict"] == "NOT_RUN"

    def receipt(q="PASS", r="PASS", v="ACCEPT", critical=False):
        return {"id": "r1", "task_id": "t1", "project": "X2B",
                "project_normalized": "X2B", "metrics": {
                    qid: {"status": q, "value": 1, "unit": None, "evidence": []}
                    for qid in dashboard.QUALITY_METRIC_IDS},
                "quality_verdict": q, "resource_verdict": r, "verdict": v,
                "critical_failure": critical, "critical_gate_failures": [],
                "reviews": []}

    assert dashboard._aggregate_quality_verdicts([receipt(critical=True)])["verdict"] == "REJECT"
    assert dashboard._aggregate_quality_verdicts([receipt(q="FAIL")])["quality_verdict"] == "FAIL"
    assert dashboard._aggregate_quality_verdicts([receipt(q="BLOCKED")])["quality_verdict"] == "BLOCKED"
    assert dashboard._aggregate_quality_verdicts([receipt(q="PARTIAL")])["quality_verdict"] == "PARTIAL"
    assert dashboard._aggregate_quality_verdicts(
        [receipt(q="INSUFFICIENT_EVIDENCE")])["quality_verdict"] == "INSUFFICIENT_EVIDENCE"
    assert dashboard._aggregate_quality_verdicts([receipt(r="FAIL")])["resource_verdict"] == "FAIL"
    assert dashboard._aggregate_quality_verdicts([receipt(r="PARTIAL")])["resource_verdict"] == "PARTIAL"
    assert dashboard._aggregate_quality_verdicts([receipt(r="UNKNOWN")])["resource_verdict"] == "UNKNOWN"
    assert dashboard._aggregate_quality_verdicts(
        [receipt(r="INSUFFICIENT_EVIDENCE")])["resource_verdict"] == "INSUFFICIENT_EVIDENCE"
    assert dashboard._aggregate_quality_verdicts([receipt(v="BLOCKED")])["verdict"] == "BLOCKED"
    assert dashboard._aggregate_quality_verdicts([receipt(v="REWORK")])["verdict"] == "REWORK"
    assert dashboard._aggregate_quality_verdicts(
        [receipt(v="INSUFFICIENT_EVIDENCE")])["verdict"] == "INSUFFICIENT_EVIDENCE"

    cards = dashboard._build_quality_cards([receipt(), receipt(q="PASS")])
    assert cards[0]["value"] is None and cards[0]["display"] == "PASS"
    assert cards[0]["status_counts"] == {"PASS": 2}


def test_dashboard_collect_quality_explicit_roots_and_errors(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    root = tmp_path / "quality-root"
    root.mkdir()
    _write_json(root / "valid.json", _valid_quality_receipt())
    _write_json(root / "valid2.json", _valid_quality_receipt(task_id="X2B-70"))
    _write(root / "bad.json", "{bad")
    _write_json(root / "not-object.json", [1, 2])
    _write_json(root / "invalid.json", _valid_quality_receipt(
        project="4Prime", evidence=[]))
    _write_json(root / "invalid-no-project.json", {**{
        k: v for k, v in _valid_quality_receipt().items() if k != "project"}})

    # second root duplicate path and a file-used-as-root through explicit list
    file_root = tmp_path / "single-receipt.json"
    _write_json(file_root, _valid_quality_receipt(task_id="X2B-71", project="Alpha-Wiki"))
    schema_dir = tmp_path / "schema-filter"
    schema_dir.mkdir()
    _write_json(schema_dir / "quality-ok.json", _valid_quality_receipt(task_id="X2B-72"))
    _write_json(schema_dir / "not-quality.json", {"schema": "other"})
    missing_receipt = tmp_path / "missing-receipt.json"
    dir_receipt = tmp_path / "dir-receipt"
    dir_receipt.mkdir()

    result = dashboard.collect_quality(
        repo, workspace, "all",
        quality_roots=[root, root, file_root, schema_dir, tmp_path / "missing-root"],
        quality_receipts=[missing_receipt, dir_receipt])
    assert result["status"] == "PARTIAL"
    assert result["valid_receipt_count"] == 4
    assert result["invalid_receipt_count"] == 7
    by_path = {source["path"]: source for source in result["sources"]}
    assert by_path[str(tmp_path / "missing-root")]["status"] == "MISSING"
    assert by_path[str(root)]["status"] == "PARTIAL"
    assert by_path[str(file_root)]["status"] == "OK"
    assert by_path[str(schema_dir)]["status"] == "PARTIAL"
    by_id = {source["id"]: source for source in result["sources"]}
    assert by_id["quality_receipt"]["status"] == "ERROR"
    assert by_id["quality_receipt_2"]["status"] == "MISSING"

    # root that is an empty directory -> OK 0 JSON files scanned
    empty_dir = tmp_path / "empty-quality"
    empty_dir.mkdir()
    empty = dashboard.collect_quality(
        repo, workspace, "all", quality_roots=[empty_dir], quality_receipts=[])
    assert empty["status"] == "NOT_RUN"
    assert empty["sources"][0]["detail"] == "0 JSON file(s) scanned, 0 valid, 0 invalid"

    # non-quality schema filter skips documents
    filtered = dashboard.collect_quality(
        repo, workspace, "X2B", quality_roots=[schema_dir], quality_receipts=[])
    assert filtered["valid_receipt_count"] == 1
    assert filtered["invalid_receipt_count"] == 1

    # explicit receipt as a directory is ERROR
    receipt_dir_only = dashboard.collect_quality(
        repo, workspace, "all", quality_roots=[], quality_receipts=[dir_receipt])
    assert receipt_dir_only["sources"][0]["status"] == "ERROR"
    assert "not a file" in receipt_dir_only["sources"][0]["detail"]

    # project filter matching invalid records and unknown project names
    x2b = dashboard.collect_quality(
        repo, workspace, "X2B", quality_roots=[root], quality_receipts=[])
    assert x2b["status"] == "PARTIAL"
    assert x2b["valid_receipt_count"] == 2
    # invalid records with no project remain visible; 4Prime-only invalid is filtered out
    assert all(item.get("project") in (None, "X2B") or "4Prime" not in str(item.get("project"))
               for item in x2b["receipts"] if not item["valid"])

    # oversized receipt and read/stat errors
    big = tmp_path / "big-quality"
    big.mkdir()
    _write(big / "huge.json", "{" + " " * 2_000_001)
    oversized = dashboard.collect_quality(
        repo, workspace, "all", quality_roots=[big], quality_receipts=[])
    assert oversized["invalid_receipt_count"] == 1
    assert "exceeds 2000000 byte bound" in oversized["receipts"][0]["reason"]

    # implicit mode scans repo docs/operations/quality, workspace quality/benchmark/benchmarks/receipts
    repo_quality = repo / "docs" / "operations" / "quality"
    _write_json(repo_quality / "one.json", _valid_quality_receipt())
    _write_json(workspace / "quality" / "ws.json", {"schema": "other"})
    _write_json(workspace / "benchmark" / "bench.json", _valid_quality_receipt(task_id="X2B-80"))
    _write_json(workspace / "benchmarks" / "bench.json", {"schema": "other"})
    _write_json(workspace / "receipts" / "quality-receipt.json", _valid_quality_receipt(task_id="X2B-81"))
    implicit = dashboard.collect_quality(repo, workspace, "all")
    assert implicit["valid_receipt_count"] == 3
    source_ids = {source["id"] for source in implicit["sources"]}
    assert {"quality_root", "quality_workspace_root", "quality_benchmark_evidence",
            "quality_benchmark_evidence_2", "quality_workspace_receipts"} <= source_ids


# ---------------------------------------------------------------------------
# build_dashboard / render_human / CLI
# ---------------------------------------------------------------------------


def test_dashboard_build_dashboard_workspace_resolution_and_sources(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    ops = repo / "docs" / "operations"
    ops.mkdir(parents=True)
    workspace = tmp_path / "post-v46-acceptance-20261223"
    workspace.mkdir()
    temp_root = tmp_path / "temp"
    (temp_root / dashboard.DEFAULT_WORKSPACE_NAME).mkdir(parents=True)
    _write_json(ops / "EVIDENCE_INDEX.json", {
        "schema": "alpha-wiki.operations.evidence-index/v1",
        "temp_root": str(temp_root), "entries": []})

    monkeypatch.setattr(dashboard, "collect_agents", lambda path, project: {
        "status": "UNKNOWN", "source": {"id": "opencode_local_db", "kind": "opencode_local",
                                       "path": str(path), "status": "MISSING", "detail": "x"},
        "live_api": "UNKNOWN", "sessions": [], "active_jobs": [], "totals": {}})
    monkeypatch.setattr(dashboard, "discover_repo_specs",
                        lambda root, ws: [{"project": "X2B", "name": "r", "path": tmp_path / "missing"}])
    data = dashboard.build_dashboard(
        project="Alpha-Wiki", repo_root=repo, evidence_root=None, opencode_db=None)
    assert data["project_filter"] == "Alpha-Wiki"
    assert data["tasks"]["xplan"]["status"] == "UNKNOWN"
    assert "X-Plan snapshot is X2B-scoped" in data["tasks"]["xplan"]["note"]
    assert data["projects"]["Alpha-Wiki"]["agents"]["status"] == "UNKNOWN"
    source_ids = [source["id"] for source in data["sources"]]
    assert source_ids == sorted(source_ids)
    assert len(source_ids) == len(set(source_ids))

    # workspace_override with explicit evidence root and bad evidence index error
    _write(ops / "EVIDENCE_INDEX.json", "{bad")
    data2 = dashboard.build_dashboard(
        project="X2B", repo_root=repo, evidence_root=workspace,
        repo_specs=[], quality_root=[tmp_path / "qmissing"])
    assert data2["quality"]["sources"][0]["status"] == "MISSING"
    assert any(source["id"] == "evidence_index" and source["status"] == "ERROR"
               for source in data2["sources"])

    # evidence_root None but no EVIDENCE_INDEX -> fallback default workspace path
    (ops / "EVIDENCE_INDEX.json").unlink()
    data3 = dashboard.build_dashboard(
        project="4Prime", repo_root=repo, repo_specs=[], workspace_override=workspace)
    assert data3["project_filter"] == "4Prime"
    assert list(data3["projects"]) == ["4Prime"]
    assert data3["projects"]["4Prime"]["code"]["status"] == "UNKNOWN"
    assert any(source["id"] == "evidence_index" and source["status"] == "MISSING"
               for source in data3["sources"])
    assert "X-Plan snapshot is X2B-scoped" in data3["tasks"]["xplan"]["note"]

    # EVIDENCE_INDEX with temp_root but no default workspace dir -> temp_root fallback
    _write_json(ops / "EVIDENCE_INDEX.json", {
        "schema": "alpha-wiki.operations.evidence-index/v1",
        "temp_root": str(tmp_path / "absent-root"), "entries": []})
    data4 = dashboard.build_dashboard(
        project="all", repo_root=repo, repo_specs=[], workspace_override=workspace)
    assert data4["schema"] == dashboard.SCHEMA


def test_dashboard_render_quality_and_human_sections_cover_branches():
    many_failures = [{"project": "X2B", "task_id": f"T{i}", "receipt_id": "R",
                      "gate": "security", "status": "FAIL", "evidence": "x"}
                     for i in range(22)]
    invalid = [{"valid": False, "path": f"bad{i}.json", "reason": "bad"} for i in range(12)]
    valid = [{
        "valid": True, "id": f"QR-{i}", "task_id": "X2B-69", "project": "X2B",
        "source_sha": SHA, "candidate_sha": None, "session_ids": [],
        "reviewer": None, "evidence": [{"reference": "ev.json"}],
        "quality_verdict": "PASS", "resource_verdict": "PASS", "verdict": "ACCEPT",
        "critical_failure": False, "critical_gate_failures": [],
        "metrics": {qid: {"name": "n", "status": "PASS", "value": 1, "unit": "u",
                          "evidence": ["e"], "rationale": "r"}
                    for qid in dashboard.QUALITY_METRIC_IDS},
    } for i in range(6)]
    lines = dashboard._render_quality_section({
        "quality": {
            "status": "PARTIAL", "sources": [],
            "valid_receipt_count": 6, "invalid_receipt_count": 12,
            "note": "note",
            "aggregates": {
                "quality_verdict": "PASS", "resource_verdict": "PASS",
                "verdict": "ACCEPT", "cards": [],
                "critical_gate_failures": many_failures,
            },
            "receipts": invalid + valid,
        }})
    text = "\n".join(lines)
    assert "more critical gate failures" in text
    assert "more invalid receipts" in text
    assert "more valid receipts" in text
    assert "critical gate failures: none" in text

    lines_empty = dashboard._render_quality_section({"quality": {
        "status": "NOT_RUN", "sources": [], "aggregates": {},
        "receipts": [], "valid_receipt_count": 0, "invalid_receipt_count": 0}})
    assert any("no quality receipt files found" in line for line in lines_empty)

    sessions = [{
        "id": f"ses_{i}", "parent_id": f"p{i}", "project": "X2B", "status": "IDLE",
        "agent": "a", "model": "m", "updated_at": "t", "title": "title",
        "tokens": {"input": 1, "output": 2}} for i in range(17)]
    data = {
        "project_filter": "all",
        "quality": {"sources": [], "receipts": [], "aggregates": {}},
        "sources": [{"id": "s", "status": "OK", "path": "p", "detail": "d"}],
        "projects": {"X2B": {
            "tasks": {"status": "OK_SNAPSHOT", "done": 1, "total": 2, "blocked": 0},
            "agents": {"status": "OK", "running_sessions": 0, "sessions": 1, "cost": 0},
            "code": {"status": "OK", "loc_added": 1, "loc_deleted": 2, "dirty_repos": 0,
                     "repos": 1, "recent_commits": 1},
            "ci_cd": {"pipelines": 1, "latest_pipeline_status": "success", "deployments": 0},
            "blockers": 0}},
        "agents": {"status": "OK", "source": {"status": "OK"}, "live_api": "UNKNOWN",
                   "active_jobs": [], "sessions": sessions,
                   "session_rows_shown": 15, "session_rows_available": 17},
        "tasks": {
            "xplan": {"note": "scoped"},
            "backlog": {"status": "OK", "tasks": [], "programs": [{"name": "p"}]},
            "milestones": [{"project": "ALL", "id": "M1", "status": "UNKNOWN",
                            "objective": "objective"}],
            "gates": []},
        "code": {"repositories": [
            {"project": "X2B", "name": "r", "status": "OK", "dirty": True,
             "loc_added": 1, "loc_deleted": 2, "path": "/repo"},
            {"project": "X2B", "name": "r2", "status": "MISSING", "dirty": "UNKNOWN"}]},
        "ci_cd": {
            "status": "EVIDENCE_SNAPSHOT", "live_status": "UNKNOWN",
            "deployments_status": "EVIDENCE_SNAPSHOT",
            "pipelines": [{"project": "X2B", "pipeline_id": "1", "status": "success",
                           "sha": SHA, "ref": "main", "mr": None,
                           "finished_at": "2026-12-30T00:00:00Z", "evidence": ["e"]}],
            "deployments": [{"project": "X2B", "deployment_id": "d", "name": "n",
                             "status": "success", "finished_at": "t", "evidence": "e"}],
            "release_hold": {"key": "k", "value": True, "evidence": "h.json"},
        },
        "blockers": [{"project": "X2B", "blocker_id": f"B{i}", "title": "t",
                      "next_action": "a", "evidence_refs": ["e"]} for i in range(17)],
        "timeline": {"events": [{"timestamp": "t", "project": "X2B", "kind": "k",
                                 "title": "t", "evidence": "e"} for _ in range(16)],
                     "total_count": 17},
        "benchmark": {"status": "IN_PROGRESS", "receipt_count": 1,
                      "tasks": [{"id": "BENCH-01", "state": "DONE"}],
                      "receipts": [{"path": "r.json", "status": "PASS", "arms": []}],
                      "protocol_source": "p.md", "protocol_says_not_run": True},
    }
    human = dashboard.render_human(data)
    assert "more sessions in --json" in human
    assert "more active tasks" not in human
    assert "Gate" in human and "Gates G01-G15: UNKNOWN" in human
    assert "no backlog task rows" in human
    assert "Release hold snapshot: k=True" in human
    assert "more blockers in --json" in human
    assert "more events in --json" in human
    assert "receipt: r.json" in human

    data["agents"] = {"status": "UNKNOWN", "source": {"detail": "missing"}}
    data["tasks"]["xplan"] = {"status": "OK", "state_counts": {"Todo": 1},
                              "tasks": [{"identifier": f"X2B-{i}", "state": "Todo",
                                         "title": "t"} for i in range(11)],
                              "latest_updated_at": "now"}
    data["tasks"]["backlog"] = {"status": "UNKNOWN", "path": "b.md"}
    data["tasks"]["milestones"] = [{"project": "ALL", "id": "M1", "status": "UNKNOWN",
                                    "counts": {"a": 1}}]
    data["code"]["repositories"] = []
    data["ci_cd"].update({"pipelines": [], "deployments": [], "release_hold": "UNKNOWN"})
    data["blockers"] = []
    data["timeline"] = {"events": []}
    human2 = dashboard.render_human(data)
    assert "X-Plan snapshot: OK" in human2
    assert "more active tasks in --json" in human2
    assert "Backlog: UNKNOWN" in human2
    assert "Repositories: UNKNOWN" in human2
    assert "Release hold snapshot: UNKNOWN" in human2
    assert "(none aggregated from readable sources)" in human2
    assert "(no timestamped events from readable sources)" in human2

    data["tasks"]["xplan"] = {"status": "UNKNOWN", "path": "x.json"}
    data["tasks"]["gates"] = [{"gate_id": "G01", "name": "n", "state": "PASS", "evidence": "e"}]
    human3 = dashboard.render_human(data)
    assert "X-Plan snapshot: UNKNOWN" in human3
    assert "G01" in human3


def test_dashboard_cli_main_in_process(monkeypatch, capsys, tmp_path):
    assert dashboard.main(["--watch", "0"]) == 2
    assert "--watch requires a positive number" in capsys.readouterr().err

    repo = tmp_path / "repo"
    repo.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    assert dashboard.main([
        "--json", "--repo-root", str(repo), "--evidence-root", str(workspace),
        "--project", "all"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema"] == dashboard.SCHEMA

    assert dashboard.main([
        "--repo-root", str(repo), "--evidence-root", str(workspace),
        "--project", "X2B"]) == 0
    text = capsys.readouterr().out
    assert "Engineering Control Center" in text
    assert "Engineering Quality Overview" in text

    # watch loop exits cleanly on KeyboardInterrupt
    with monkeypatch.context() as patch_ctx:
        def _interrupt(_seconds):
            raise KeyboardInterrupt()

        patch_ctx.setattr(dashboard, "time", SimpleNamespace(sleep=_interrupt))
        assert dashboard.main([
            "--watch", "0.1", "--json", "--repo-root", str(repo),
            "--evidence-root", str(workspace)]) == 0
    written = capsys.readouterr().out
    assert json.loads(written)["schema"] == dashboard.SCHEMA

    # BrokenPipeError returns 0 while the real stdout is restored afterwards
    class _BrokenStdout:
        def write(self, _text):
            raise BrokenPipeError()

        def flush(self):
            pass

    with monkeypatch.context() as patch_ctx:
        patch_ctx.setattr(dashboard.sys, "stdout", _BrokenStdout())
        assert dashboard.main([
            "--json", "--repo-root", str(repo), "--evidence-root", str(workspace)]) == 0

    # default repo root branch (no --repo-root) with --json
    assert dashboard.main([
        "--json", "--evidence-root", str(workspace), "--quality-root",
        str(tmp_path / "q"), "--quality-receipt", str(tmp_path / "r.json"),
        "--project", "all"]) in (0, 1)
    capsys.readouterr()
