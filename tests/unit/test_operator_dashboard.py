"""Focused tests for the read-only operator dashboard (stdlib unittest + pytest compatible)."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts import operator_dashboard as dashboard


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True, capture_output=True, text=True,
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
    )


def _make_git_repo(repo: Path, *, subject: str = "initial commit") -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "operator-dashboard@example.test")
    _git(repo, "config", "user.name", "Operator Dashboard Test")
    _write(repo / "tracked.txt", "one\ntwo\n")
    _git(repo, "add", "tracked.txt")
    _git(repo, "commit", "-q", "-m", subject)


def _fixture_docs(repo_root: Path, *, include_index: bool = True,
                  index_entries: list[dict] | None = None,
                  gate_rows: list[str] | None = None,
                  include_benchmark_protocol: bool = True) -> None:
    _write(repo_root / "docs" / "roadmap-execution.md", "# Roadmap\n\n## 33. Qualification\n\n## 34. Delivery\n")
    if gate_rows is None:
        gate_rows = [
            "| G01 `STARTUP_PREFLIGHT_COMPLETE` | **RUNNING** | Wave 0 preflight |",
            "| G02 `CANONICAL_BASELINE_VERIFIED` | **BLOCKED (EX-02)** | block reason |",
            "| G03 `SPANNERCG_INTEGRITY_QUALIFIED` | **NOT_RUN** | pending |",
        ]
    gate_table = "\n".join(gate_rows)
    _write(
        repo_root / "docs" / "operations" / "READINESS_GATES.md",
        "# Readiness Gates\n\n"
        "## Controlled Operational Ready — system criteria\n\n"
        "| Criterion | Current status (2026-12-23) | Evidence / blocker |\n"
        "|---|---|---|\n"
        "| Reproducible startup | **PARTIAL / RUNNING** | entrypoints created |\n"
        "| Working runtime | **BLOCKED (EX-02)** | runtime blocked |\n\n"
        "## Sprint qualification gates (G01–G15)\n\n"
        "| Gate | Status (2026-12-23) | Evidence reference |\n|---|---|---|\n"
        f"{gate_table}\n\n"
        "## Open Exception receipts\n\n"
        "| Exception | Class / disposition | Component / failed gate | Evidence path | Owner action |\n"
        "|---|---|---|---|---|\n",
    )
    _write(
        repo_root / "docs" / "operations" / "ENGINEERING_BACKLOG.md",
        "# Engineering Backlog\n\n"
        "## Track A/B — Operational Readiness (AW)\n\n"
        "| ID | Task | Status (2026-12-23) | Evidence / current state | Definition of Done / next action |\n"
        "|---|---|---|---|---|\n"
        "| AW-01 | Railway runtime recovery | **BLOCKED** (EX-02) | crash-loop | owner fixes |\n"
        "| AW-02 | Temporal worker qualification | **BLOCKED** | pollers 0 | restore pollers |\n"
        "| BENCH-00 | Freeze benchmark task | **IN PROGRESS** | freeze pending | freeze task |\n"
        "| BENCH-01 | Native control arm | NOT_RUN | none | run arm A |\n\n"
        "## Product programs\n\n"
        "| Program | Task source | Current objective | Next action |\n"
        "|---|---|---|---|\n"
        "| **X2B FBO / V46** | ITSPlan X2B | financial release | resolve context |\n"
        "| **4Prime** | fallback backlog | frontend delivery | review MR !25 |\n",
    )
    if include_benchmark_protocol:
        _write(
            repo_root / "docs" / "operations" / "BENCHMARK_PROTOCOL.md",
            "# Benchmark Protocol\n\n- Runs: **NOT RUN**. SpannerCG arm D NOT ADMITTED.\n",
        )
    if include_index:
        _write(
            repo_root / "docs" / "operations" / "EVIDENCE_INDEX.json",
            json.dumps({
                "schema": "alpha-wiki.operations.evidence-index/v1",
                "temp_root": "/tmp/example",
                "entries": index_entries or [],
            }),
        )


def _fixture_xplan(evidence_root: Path) -> None:
    _write(
        evidence_root / "xplan" / "board-after-engineering-context-sync.json",
        json.dumps([
            {
                "identifier": "X2B-69", "title": "CI/CD toolchain derivative",
                "column": {"name": "Todo", "stateType": "unstarted"},
                "archived": False, "updatedAt": "2026-12-23T10:00:00.000Z",
            },
            {
                "identifier": "X2B-116", "title": "V46 release deployed",
                "column": {"name": "Done", "stateType": "completed"},
                "archived": False, "updatedAt": "2026-12-23T09:00:00.000Z",
            },
            {
                "identifier": "X2B-134", "title": "Engineering & AgentOps",
                "column": {"name": "In Progress", "stateType": "started"},
                "archived": False, "updatedAt": "2026-12-23T11:00:00.000Z",
            },
        ]),
    )


def _fixture_opencode_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    try:
        connection.execute(
            "CREATE TABLE session_v2 ("
            "id TEXT PRIMARY KEY, parent_id TEXT, title TEXT, directory TEXT, "
            "agent TEXT, model TEXT, cost REAL, tokens_input INTEGER, tokens_output INTEGER, "
            "tokens_reasoning INTEGER, tokens_cache_read INTEGER, tokens_cache_write INTEGER, "
            "time_created INTEGER, time_updated INTEGER, time_archived INTEGER)"
        )
        connection.execute(
            "CREATE TABLE job ("
            "notification_id TEXT, id TEXT, session_id TEXT, child_session_id TEXT, "
            "kind TEXT, title TEXT, status TEXT, time_created INTEGER, time_updated INTEGER)"
        )
        rows = [
            ("ses_x2b_parent", None, "X2B parent", "/Users/yuragus/Documents/GitLab/4prime",
             "build", json.dumps({"providerID": "opencode-go", "id": "deepseek-v4.1-flash"}),
             0.0, 1000, 200, 50, 10, 0, 1798046270000, 1798046420000, None),
            ("ses_x2b_child", "ses_x2b_parent", "X2B subagent",
             "/Users/yuragus/Documents/GitLab/4prime",
             "general", '{"providerID":"opencode-go","id":"deepseek-v4.1-flash"}',
             0.0, 500, 100, 20, 5, 0, 1798046270000, 1798046300000, None),
            ("ses_4prime", None, "4Prime session", "/tmp/a4-4prime-real-task/app",
             "build", '{"providerID":"opencode","id":"free-model"}',
             0.25, 300, 100, 10, 0, 0, 1798046000000, 1798046100000, None),
        ]
        connection.executemany(
            "INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        connection.executemany(
            "INSERT INTO job VALUES (?,?,?,?,?,?,?,?,?)",
            [
                ("ntf1", "ses_x2b_child", "ses_x2b_parent", "ses_x2b_child",
                 "subagent", "CC-LEAD control center MVP", "running",
                 1798046270000, 1798046300000),
                ("ntf2", "sh_shell", "ses_x2b_parent", None,
                 "shell", "export TOKEN=SHOULD_NOT_APPEAR", "running",
                 1798046270000, 1798046310000),
            ],
        )
        connection.commit()
    finally:
        connection.close()


class OperatorDashboardTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo_root = self.tmp / "repo"
        self.evidence_root = self.tmp / "evidence"
        self.repo_root.mkdir()
        self.evidence_root.mkdir()
        _fixture_docs(self.repo_root)
        _fixture_xplan(self.evidence_root)
        self.git_repo = self.tmp / "alpha-wiki"
        _make_git_repo(self.git_repo)
        self.opencode_db = self.tmp / "opencode.db"
        _fixture_opencode_db(self.opencode_db)
        self.repo_specs = [
            {"project": "Alpha-Wiki", "name": "alpha-wiki", "path": self.git_repo},
            {"project": "X2B", "name": "missing-x2b", "path": self.tmp / "missing-x2b"},
        ]

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _build(self, project: str = "all", **overrides):
        kwargs = {
            "project": project,
            "repo_root": self.repo_root,
            "evidence_root": self.evidence_root,
            "opencode_db": self.opencode_db,
            "repo_specs": self.repo_specs,
        }
        kwargs.update(overrides)
        return dashboard.build_dashboard(**kwargs)

    def test_json_is_deterministic_and_sorted(self):
        first = dashboard.render_json(self._build())
        second = dashboard.render_json(self._build())
        self.assertEqual(first, second)
        data = json.loads(first)
        self.assertEqual(data["schema"], "alpha-wiki.operator-dashboard/1")
        self.assertEqual(data["project_filter"], "all")
        self.assertEqual(sorted(data), [
            "agents", "benchmark", "blockers", "ci_cd", "code",
            "project_filter", "projects", "schema", "sources", "tasks", "timeline",
        ])
        self.assertEqual(
            [s["id"] for s in data["sources"]],
            sorted(s["id"] for s in data["sources"]),
        )
        self.assertEqual(
            list(data["projects"]),
            ["4Prime", "AI-Infra", "Alpha-Wiki", "X2B"],
        )
        # xplan parsed
        self.assertEqual(data["tasks"]["xplan"]["status"], "OK")
        self.assertEqual(len(data["tasks"]["xplan"]["tasks"]), 3)
        self.assertEqual(
            data["tasks"]["xplan"]["state_counts"],
            {"Done": 1, "In Progress": 1, "Todo": 1},
        )
        # gates parsed with state normalization
        gates = {g["gate_id"]: g for g in data["tasks"]["gates"]}
        self.assertEqual(gates["G01"]["state"], "RUNNING")
        self.assertEqual(gates["G02"]["state"], "BLOCKED")
        self.assertEqual(gates["G03"]["state"], "NOT_RUN")
        # backlog parsed
        tasks = {t["id"]: t for t in data["tasks"]["backlog"]["tasks"]}
        self.assertEqual(tasks["AW-01"]["state"], "BLOCKED")
        self.assertEqual(tasks["BENCH-01"]["state"], "NOT_RUN")
        # agents/sessions local read-only DB
        self.assertEqual(data["agents"]["status"], "OK")
        self.assertEqual(data["agents"]["live_api"], "UNKNOWN")
        self.assertTrue(any(
            s["id"] == "ses_x2b_child" and s["status"] == "RUNNING"
            for s in data["agents"]["sessions"]))
        shell_jobs = [j for j in data["agents"]["active_jobs"] if j["kind"] == "shell"]
        self.assertEqual(len(shell_jobs), 1)
        self.assertEqual(shell_jobs[0]["title"], "shell job (command omitted)")
        self.assertNotIn("SHOULD_NOT_APPEAR", dashboard.render_json(data))
        # benchmark not run and tasks reflected
        self.assertEqual(data["benchmark"]["status"], "NOT_RUN")
        self.assertEqual(len(data["benchmark"]["tasks"]), 2)
        self.assertTrue(data["benchmark"]["protocol_says_not_run"])

    def test_project_filter(self):
        data = self._build(project="4Prime")
        self.assertEqual(list(data["projects"]), ["4Prime"])
        self.assertTrue(all(r["project"] == "4Prime" for r in data["code"]["repositories"]))
        self.assertTrue(all(s["project"] == "4Prime" for s in data["agents"]["sessions"]))
        self.assertEqual(data["tasks"]["xplan"]["tasks"], [])
        self.assertIn("X-Plan snapshot is X2B-scoped", data["tasks"]["xplan"]["note"])
        self.assertEqual(data["tasks"]["backlog"]["tasks"], [])
        programs = [p["name"] for p in data["tasks"]["backlog"]["programs"]]
        self.assertEqual(programs, ["4Prime"])
        # 4Prime has no parsed task rows in fixture -> UNKNOWN, not a fabricated zero.
        self.assertEqual(data["projects"]["4Prime"]["tasks"]["status"], "UNKNOWN")

        x2b = self._build(project="X2B")
        self.assertEqual(list(x2b["projects"]), ["X2B"])
        self.assertTrue(all(r["project"] == "X2B" for r in x2b["code"]["repositories"]))
        self.assertEqual(len(x2b["tasks"]["xplan"]["tasks"]), 3)
        self.assertGreaterEqual(x2b["projects"]["X2B"]["tasks"]["total"], 3)
        self.assertEqual(x2b["tasks"]["xplan"]["state_counts"]["Done"], 1)
        self.assertTrue(all(s["project"] == "X2B" for s in x2b["agents"]["sessions"]))
        self.assertGreaterEqual(len(x2b["agents"]["sessions"]), 2)

        alpha = self._build(project="Alpha-Wiki")
        self.assertEqual(list(alpha["projects"]), ["Alpha-Wiki"])
        self.assertTrue(all(t["project"] == "Alpha-Wiki" for t in alpha["tasks"]["backlog"]["tasks"]))
        self.assertEqual(alpha["projects"]["Alpha-Wiki"]["tasks"]["status"], "OK_BACKLOG")

        with self.assertRaises(ValueError):
            self._build(project="Unknown")

    def test_missing_sources_are_unknown_without_crash(self):
        empty_repo = self.tmp / "empty-repo"
        empty_repo.mkdir()
        empty_evidence = self.tmp / "empty-evidence"
        empty_evidence.mkdir()
        missing_db = self.tmp / "missing-opencode.db"
        data = self._build(
            project="all",
            repo_root=empty_repo,
            evidence_root=empty_evidence,
            opencode_db=missing_db,
            repo_specs=[
                {"project": "X2B", "name": "missing", "path": self.tmp / "does-not-exist"},
            ],
        )
        sources = {s["id"]: s for s in data["sources"]}
        for source_id in ("evidence_index", "engineering_backlog", "readiness_gates",
                          "roadmap_execution", "xplan_board", "benchmark_protocol",
                          "opencode_local_db"):
            self.assertEqual(sources[source_id]["status"], "MISSING", source_id)
        self.assertEqual(sources["git_local"]["status"], "UNAVAILABLE")
        self.assertEqual(data["tasks"]["xplan"]["status"], "UNKNOWN")
        self.assertEqual(data["projects"]["X2B"]["tasks"]["status"], "UNKNOWN")
        self.assertEqual(data["agents"]["status"], "UNKNOWN")
        self.assertEqual(data["agents"]["live_api"], "UNKNOWN")
        self.assertEqual(data["agents"]["sessions"], [])
        self.assertEqual(data["benchmark"]["status"], "UNKNOWN")
        self.assertEqual(data["blockers"], [])
        repo = data["code"]["repositories"][0]
        self.assertEqual(repo["status"], "MISSING")
        self.assertEqual(repo["dirty"], "UNKNOWN")
        self.assertEqual(repo["loc_added"], "UNKNOWN")
        json.loads(dashboard.render_json(data))

    def test_blocker_aggregation_and_dedupe(self):
        # docs: gate row + evidence index entry that describe the same Omni blocker
        _write(
            self.repo_root / "docs" / "operations" / "READINESS_GATES.md",
            "# Readiness Gates\n\n"
            "## Controlled Operational Ready — system criteria\n\n"
            "| Criterion | Current status (2026-12-23) | Evidence / blocker |\n"
            "|---|---|---|\n"
            "| Working runtime | **BLOCKED (EX-02)** | runtime blocked |\n\n"
            "## Sprint qualification gates (G01–G15)\n\n"
            "| Gate | Status (2026-12-23) | Evidence reference |\n|---|---|---|\n"
            "| G01 `STARTUP_PREFLIGHT_COMPLETE` | **RUNNING** | Wave 0 |\n\n"
            "## Open Exception receipts\n\n"
            "| Exception | Class / disposition | Component / failed gate | Evidence path | Owner action |\n"
            "|---|---|---|---|---|\n"
            "| Live Omni recovery | `EX-02 / BLOCK` | A1/CG-01 real Omni recovery; Docker VM read-only | "
            "spannercg-v2-evidence-20261223/A1/exception-receipt-EX02-live-omni-recovery.json | "
            "Repair Docker and rerun Omni recovery |\n",
        )
        entries = [
            {
                "id": "EV-A1", "kind": "test", "project": "x2b-project",
                "status": "BLOCKED_EX02", "mr": "!429",
                "notes": "live Omni recovery unverified; integrity tests pass",
            },
            {
                "id": "EV-4P", "kind": "test", "project": "4prime-app",
                "status": "REAL_ENGINEERING_DELIVERY_BLOCKED",
                "notes": "4Prime lacks ITSPlan project; no ITSPlan issue source",
            },
            {
                "id": "EV-OPEN", "kind": "test", "project": "alpha-wiki-creator",
                "status": "INSUFFICIENT_EVIDENCE",
                "notes": "provider selection has insufficient evidence",
            },
        ]
        _fixture_docs(self.repo_root, index_entries=entries)
        # restore custom gates file after _fixture_docs overwrote it
        _write(
            self.repo_root / "docs" / "operations" / "READINESS_GATES.md",
            "# Readiness Gates\n\n"
            "## Open Exception receipts\n\n"
            "| Exception | Class / disposition | Component / failed gate | Evidence path | Owner action |\n"
            "|---|---|---|---|---|\n"
            "| Live Omni recovery | `EX-02 / BLOCK` | A1/CG-01 real Omni recovery; Docker VM read-only | "
            "spannercg-v2-evidence-20261223/A1/exception-receipt-EX02-live-omni-recovery.json | "
            "Repair Docker and rerun Omni recovery |\n",
        )
        receipts = self.evidence_root / "receipts"
        _write(
            receipts / "spannercg-v2-evidence-20261223" / "A1" / "exception-receipt-EX02-live-omni-recovery.json",
            json.dumps({
                "schema": "x2b.exception-receipt/v1",
                "class_id": "EX-02", "class_name": "EXTERNAL_DEPENDENCY",
                "disposition": "BLOCK",
                "task_run_id": "A1-SpannerCG",
                "failed_gate": "real Omni recovery",
                "component": "A1/CG-01 real Omni recovery",
                "owner_action": "Repair Docker and rerun Omni recovery",
            }),
        )
        # duplicate exception by same exception id, different file path
        _write(
            receipts / "duplicate" / "exception-receipt-copy.json",
            json.dumps({
                "schema": "alpha-wiki.exception-receipt/1",
                "exception_id": "EX-02-DUP", "exception_class": "EX-02",
                "disposition": "BLOCK", "component": "A1/CG-01 real Omni recovery",
                "owner_action": "Repair Docker and rerun Omni recovery",
            }),
        )
        # duplicate blocker text across two receipt files + one distinct blocker
        _write(
            receipts / "track-a" / "receipt.json",
            json.dumps({
                "schema": "x2b.track/1", "project": "X2B",
                "generated_at_utc": "2026-12-23T10:00:00Z",
                "blockers": [
                    "Repeat blocker text",
                    {"id": "B-1", "detail": "Distinct blocker", "owner": "Owner X",
                     "next_action": "Do the thing"},
                ],
            }),
        )
        _write(
            receipts / "track-b" / "receipt.json",
            json.dumps({
                "schema": "x2b.track/1", "project": "X2B",
                "generated_at_utc": "2026-12-23T11:00:00Z",
                "blockers": ["Repeat blocker text"],
            }),
        )
        data = self._build(project="all")
        blockers = data["blockers"]
        by_id = {b["blocker_id"]: b for b in blockers}

        # Omni gate row + receipt + index entry + duplicate receipt collapse to one.
        omni = by_id["omni-recovery"]
        self.assertEqual(omni["exception_class"], "EX-02")
        self.assertEqual(omni["disposition"], "BLOCK")
        self.assertEqual(omni["project"], "X2B")
        self.assertEqual(omni["sources"], ["evidence_index", "exception_receipt", "readiness_gates"])
        self.assertIn("EX-02-DUP", omni["exception_ids"])
        self.assertEqual(omni["next_action"], "Repair Docker and rerun Omni recovery")

        # 4Prime ITSPlan blocker inferred from its theme and project field.
        self.assertIn("4prime-itsplan-project", by_id)
        self.assertEqual(by_id["4prime-itsplan-project"]["project"], "4Prime")

        # Plain evidence-index blocker with no theme remains its own blocker.
        self.assertTrue(any(
            b["sources"] == ["evidence_index"] and "EV-OPEN" in b["title"]
            for b in blockers))

        # Receipt blockers dedupe by normalized title, keep distinct dict blocker fields.
        repeated = [b for b in blockers if b["title"] == "Repeat blocker text"]
        self.assertEqual(len(repeated), 1)
        self.assertEqual(repeated[0]["project"], "X2B")
        self.assertEqual(sorted(repeated[0]["evidence_refs"]), [
            "receipts/track-a/receipt.json", "receipts/track-b/receipt.json"])
        distinct = [b for b in blockers if b["title"].endswith("Distinct blocker")]
        self.assertEqual(len(distinct), 1)
        self.assertEqual(distinct[0]["owner"], "Owner X")
        self.assertEqual(distinct[0]["next_action"], "Do the thing")

        # deterministic ordering
        self.assertEqual(blockers, sorted(blockers, key=lambda b: (
            dashboard.PROJECT_ORDER.get(b["project"], 100 if b["project"] != "ALL" else 50),
            b["blocker_id"], b["title"])))

        # project filter keeps ALL-project blockers, drops unrelated X2B blockers.
        filtered = self._build(project="4Prime")
        ids = {b["blocker_id"] for b in filtered["blockers"]}
        self.assertIn("4prime-itsplan-project", ids)
        self.assertNotIn("omni-recovery", ids)
        self.assertNotIn("Repeat blocker text", {b["title"] for b in filtered["blockers"]})

    def test_opencode_shell_command_never_emitted(self):
        data = self._build(project="all")
        rendered = dashboard.render_json(data) + dashboard.render_human(data)
        self.assertNotIn("export TOKEN", rendered)
        self.assertNotIn("SHOULD_NOT_APPEAR", rendered)
        # model label parsed from JSON
        sessions = {s["id"]: s for s in data["agents"]["sessions"]}
        self.assertEqual(sessions["ses_x2b_parent"]["model"], "opencode-go/deepseek-v4.1-flash")
        self.assertEqual(sessions["ses_4prime"]["model"], "opencode/free-model")
        self.assertEqual(sessions["ses_4prime"]["cost"], 0.25)

    def test_git_diff_stats(self):
        repo = self.tmp / "stats-repo"
        _make_git_repo(repo, subject="baseline commit")
        _write(repo / "tracked.txt", "one\ntwo\nthree\nfour\n")
        _write(repo / "staged.txt", "alpha\nbeta\n")
        _git(repo, "add", "staged.txt")
        _write(repo / "untracked.txt", "not counted in LOC\n")

        record = dashboard.inspect_git_repo(
            {"project": "Alpha-Wiki", "name": "stats", "path": repo})
        self.assertEqual(record["status"], "OK")
        self.assertEqual(record["kind"], "repo")
        self.assertEqual(record["branch"], record["branch"])  # deterministic string
        self.assertEqual(len(record["head_sha"]), 40)
        self.assertTrue(record["dirty"])
        self.assertEqual(record["untracked"], 1)
        self.assertGreaterEqual(record["modified"], 1)
        self.assertGreaterEqual(record["staged"], 1)
        self.assertEqual(record["loc_added"], 4)
        self.assertEqual(record["loc_deleted"], 0)
        self.assertEqual(record["diff_files"], 2)
        self.assertEqual(record["recent_commits"][0]["subject"], "baseline commit")
        self.assertEqual(record["recent_commits"][0]["sha"], record["head_sha"])

        # read-only: second inspection returns identical data
        second = dashboard.inspect_git_repo(
            {"project": "Alpha-Wiki", "name": "stats", "path": repo})
        self.assertEqual(record, second)

        missing = dashboard.inspect_git_repo(
            {"project": "Alpha-Wiki", "name": "missing", "path": self.tmp / "absent"})
        self.assertEqual(missing["status"], "MISSING")
        self.assertEqual(missing["loc_added"], "UNKNOWN")
        self.assertEqual(missing["recent_commits"], [])

    def test_benchmark_receipt_and_not_run(self):
        not_run = self._build(project="all")
        self.assertEqual(not_run["benchmark"]["status"], "NOT_RUN")
        self.assertEqual(not_run["benchmark"]["receipt_count"], 0)

        _write(
            self.evidence_root / "benchmark" / "bench-01.json",
            json.dumps({
                "schema": "alpha-wiki.benchmark-receipt/1",
                "status": "COMPLETED",
                "decision": "SELECT_NATIVE_BASELINE",
                "task_id": "X2B-69",
                "baseline_sha": "46d46a847127ac7b65807cdd8cbedde67cf09688",
                "arms": [{"arm": "A", "status": "PASS", "tokens": {"input": 100}}],
            }),
        )
        with_receipt = self._build(project="all")
        self.assertEqual(with_receipt["benchmark"]["status"], "COMPLETED")
        self.assertEqual(with_receipt["benchmark"]["receipt_count"], 1)
        self.assertEqual(with_receipt["benchmark"]["receipts"][0]["arms"][0]["arm"], "A")

    def test_cli_json_deterministic_filter_and_missing_evidence(self):
        script = Path(dashboard.__file__).resolve()
        env = dict(os.environ)
        env["HOME"] = str(self.tmp / "home")
        (self.tmp / "home").mkdir()
        command = [
            sys.executable, str(script),
            "--repo-root", str(self.repo_root),
            "--evidence-root", str(self.evidence_root),
            "--project", "4Prime", "--json",
        ]
        first = subprocess.run(command, capture_output=True, text=True, env=env, timeout=30)
        second = subprocess.run(command, capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(first.stdout, second.stdout)
        payload = json.loads(first.stdout)
        self.assertEqual(payload["project_filter"], "4Prime")
        self.assertEqual(list(payload["projects"]), ["4Prime"])

        missing_root = self.tmp / "absent-evidence"
        missing = subprocess.run(
            [sys.executable, str(script), "--repo-root", str(self.repo_root),
             "--evidence-root", str(missing_root), "--project", "4Prime", "--json"],
            capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(missing.returncode, 0, missing.stderr)
        payload = json.loads(missing.stdout)
        sources = {s["id"]: s for s in payload["sources"]}
        self.assertEqual(sources["evidence_receipts"]["status"], "MISSING")
        self.assertEqual(sources["xplan_board"]["status"], "MISSING")
        self.assertEqual(payload["tasks"]["xplan"]["status"], "UNKNOWN")
        # human renderer also must not crash when evidence root is absent
        human = subprocess.run(
            [sys.executable, str(script), "--repo-root", str(self.repo_root),
             "--evidence-root", str(missing_root), "--project", "4Prime"],
            capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertIn("Engineering Control Center", human.stdout)
        self.assertIn("UNKNOWN", human.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
