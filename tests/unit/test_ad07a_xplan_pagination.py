"""AD-07A X-Plan pagination/completeness regression coverage (read-only).

Validates the sanitized X2B snapshot recorded 2026-12-30 and its normalized
projection through ``tools.xplan_reconcile.normalize_snapshot``:

* snapshot identity, zero writes and column map;
* issue count, unique IDs/identifiers and state counts;
* pagination evidence (default limit=50 misses 14; limit=500 and the documented
  cursor scan of 25 per page return the same 64 unique issues as the board);
* X2B-69 remains GATE_PENDING because board Done is not acceptance.

No network access and no X-Plan writes occur in these tests.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path

from tools.xplan_reconcile import normalize_snapshot

ROOT = Path(__file__).resolve().parents[2]
CLOSURE = ROOT / "docs" / "operations" / "evidence" / "v8-closure-20261230"
SNAPSHOT_PATH = CLOSURE / "xplan-x2b-snapshot-20261230.json"
RECONCILIATION_PATH = CLOSURE / "xplan-x2b-reconciliation-20261230.json"
BINDING_PATH = CLOSURE / "xplan-x2b-69-binding-20261230.json"

EXPECTED_COLUMNS = [
    {"id": 6, "name": "Backlog", "stateType": "backlog"},
    {"id": 7, "name": "Todo", "stateType": "unstarted"},
    {"id": 8, "name": "In Progress", "stateType": "started"},
    {"id": 9, "name": "Done", "stateType": "completed"},
]
EXPECTED_STATE_COUNTS = {"Backlog": 5, "Todo": 8, "In Progress": 13, "Done": 38}


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _snapshot() -> dict:
    return _load(SNAPSHOT_PATH)


def _ordered_for_cursor_scan(issues: list[dict]) -> list[dict]:
    """Documented full scan uses ``sort=created`` ascending with ``startingAfter``."""
    return sorted(issues, key=lambda issue: (issue["createdAt"], issue["id"]))


def test_snapshot_identity_and_zero_writes():
    doc = _snapshot()

    assert doc["schema"] == "alphadev.v8-xplan-x2b-snapshot/1"
    assert doc["api_version"] == "2.2.0"
    assert doc["board_rev"] == "1580"
    assert doc["observed_at"] == "2026-12-30T14:30:13Z"
    assert doc["project"] == {
        "id": 2,
        "key": "X2B",
        "name": "X2B \u2014 LIVE_SUBSET",
        "ref": "ratexai.X2B",
        "teamRef": "ratexai",
        "workspaceSlug": "yura",
    }
    assert doc["writes_attempted"] == 0
    assert doc["writes_performed"] == 0


def test_columns_map_and_issue_column_consistency():
    doc = _snapshot()
    columns = doc["columns"]

    assert columns == EXPECTED_COLUMNS
    by_id = {column["id"]: column for column in columns}
    assert sorted(by_id) == [6, 7, 8, 9]
    assert not any(column["name"].lower() == "canceled" for column in columns)

    for issue in doc["issues"]:
        column = by_id[issue["columnId"]]
        assert issue["column_name"] == column["name"]
        assert issue["column_state_type"] == column["stateType"]
        assert issue["column"] == {"name": column["name"], "stateType": column["stateType"]}


def test_issue_count_unique_ids_and_identifier_integrity():
    doc = _snapshot()
    issues = doc["issues"]

    assert doc["issue_count"] == len(issues) == 64
    ids = [issue["id"] for issue in issues]
    identifiers = [issue["identifier"] for issue in issues]
    titles = [issue["title"] for issue in issues]
    assert len(set(ids)) == 64
    assert len(set(identifiers)) == 64
    assert len(set(titles)) == 64
    assert all(isinstance(issue_id, int) and not isinstance(issue_id, bool) for issue_id in ids)
    assert all(identifier.startswith("X2B-") for identifier in identifiers)
    assert all(issue["archived"] is False for issue in issues)
    assert all(issue["parentId"] is None for issue in issues)

    for issue in issues:
        assert int(issue["identifier"].split("-", 1)[1]) == issue["sequenceNumber"]
        assert (issue["completedAt"] is not None) == (issue["column_state_type"] == "completed")


def test_state_counts_match_rows_and_normalized_board_status():
    doc = _snapshot()
    issues = doc["issues"]

    assert doc["state_counts"] == EXPECTED_STATE_COUNTS
    assert Counter(issue["column_name"] for issue in issues) == Counter(EXPECTED_STATE_COUNTS)
    assert sum(EXPECTED_STATE_COUNTS.values()) == len(issues) == 64

    normalized = normalize_snapshot(doc)
    assert normalized["columns"] == {
        "BACKLOG": 6,
        "TODO": 7,
        "IN_PROGRESS": 8,
        "DONE": 9,
    }
    assert Counter(issue["board_status"] for issue in normalized["issues"]) == Counter(
        {
            "BACKLOG": 5,
            "TODO": 8,
            "IN_PROGRESS": 13,
            "DONE": 38,
        }
    )


def test_pagination_fields_are_internally_consistent():
    doc = _snapshot()
    pagination = doc["pagination"]
    total = doc["issue_count"]

    assert pagination["documented"] == {
        "limit": "1-500, default 50",
        "startingAfter": "last issue id from previous page; use sort=created for full scan",
    }
    assert pagination["board_endpoint_issues"] == total == 64
    assert pagination["limit_500_returned"] == total
    assert pagination["limit_500_matches_board"] is True
    assert pagination["cursor_scan_limit_25_pages"] == math.ceil(total / 25) == 3
    assert pagination["cursor_scan_returned"] == total
    assert pagination["cursor_scan_matches_board"] is True
    assert pagination["default_limit_50_returned"] == 50
    assert pagination["default_missing_count"] == total - 50 == 14
    assert pagination["unique_ids"] == total
    assert pagination["duplicates"] == []
    assert pagination["verified_complete"] is True


def test_simulated_cursor_scan_reconstructs_complete_board():
    doc = _snapshot()
    issues = _ordered_for_cursor_scan(doc["issues"])
    pages = [issues[index:index + 25] for index in range(0, len(issues), 25)]

    assert [len(page) for page in pages] == [25, 25, 14]
    assert len(pages) == doc["pagination"]["cursor_scan_limit_25_pages"]
    scanned = [issue for page in pages for issue in page]
    scanned_ids = [issue["id"] for issue in scanned]
    assert len(scanned_ids) == len(set(scanned_ids)) == doc["pagination"]["cursor_scan_returned"] == 64
    assert set(scanned_ids) == {issue["id"] for issue in doc["issues"]}
    assert doc["pagination"]["cursor_scan_matches_board"] is True


def test_default_page_size_omits_only_the_14_tail_issues():
    doc = _snapshot()
    issues = _ordered_for_cursor_scan(doc["issues"])
    default_page = issues[: doc["pagination"]["default_limit_50_returned"]]
    omitted = issues[len(default_page):]

    assert len(default_page) == 50
    assert len(omitted) == doc["pagination"]["default_missing_count"] == 14
    assert not set(issue["id"] for issue in default_page) & set(issue["id"] for issue in omitted)
    assert doc["pagination"]["limit_500_returned"] == doc["issue_count"]
    assert doc["pagination"]["limit_500_matches_board"] is True


def test_normalized_snapshot_preserves_all_issues_and_columns():
    doc = _snapshot()
    normalized = normalize_snapshot(doc)
    normalized_issues = normalized["issues"]

    assert len(normalized_issues) == 64
    assert [issue["issue_id"] for issue in normalized_issues] == [issue["id"] for issue in doc["issues"]]
    assert [issue["identifier"] for issue in normalized_issues] == [
        issue["identifier"] for issue in doc["issues"]
    ]
    assert len({issue["identifier"] for issue in normalized_issues}) == 64
    assert all(issue["board_status"] != "UNKNOWN" for issue in normalized_issues)
    assert all(issue["column_id"] in {6, 7, 8, 9} for issue in normalized_issues)
    assert all(issue["project_ref"] == "ratexai.X2B" for issue in normalized_issues)
    assert all(issue["archived"] is False for issue in normalized_issues)
    assert sum(1 for issue in normalized_issues if issue["board_done"]) == 38
    assert normalized["project"] == {
        "id": 2,
        "ref": "ratexai.X2B",
        "key": "X2B",
        "name": "X2B \u2014 LIVE_SUBSET",
    }


def test_x2b_69_card_preserved_and_reconciliation_remains_gate_pending():
    doc = _snapshot()
    card = doc["x2b_69"]
    issue = next(item for item in doc["issues"] if item["identifier"] == "X2B-69")

    assert card == issue
    assert card["id"] == 637
    assert card["columnId"] == 9
    assert card["column_name"] == "Done"
    assert card["completedAt"] == "2026-12-25T14:05:31.584Z"
    assert card["hasAssignee"] is False

    binding = _load(BINDING_PATH)
    assert len(binding["bindings"]) == 1
    native = binding["bindings"][0]["native"]
    assert native == {
        "column_id": 9,
        "identifier": "X2B-69",
        "issue_id": 637,
        "updated_at": "2026-12-25T14:09:45.748Z",
    }
    assert binding["bindings"][0]["alphadev"]["task_id"] == "x2b-69"

    receipt = _load(RECONCILIATION_PATH)
    assert receipt["summary"]["decision_counts"]["GATE_PENDING"] == 1
    assert receipt["summary"]["planned_write_count"] == 0
    assert receipt["writes_performed"] is False
    assert receipt["live_calls_performed"] is False
    assert receipt["network_used"] is False
    assert len(receipt["items"]) == 1
    item = receipt["items"][0]
    assert item["native"]["identifier"] == "X2B-69"
    assert item["decision"] == "GATE_PENDING"
    assert item["acceptance"]["status"] == "NOT_ACCEPTED"
    assert item["acceptance"]["verdict"] is None
    assert item["acceptance"]["accepted_by"] is None
    assert item["acceptance"]["accepted_at"] is None
    assert item["acceptance"]["git_sha"] is None
    assert item["board_done_without_acceptance"] is True
    assert item["planned_write"] is None
