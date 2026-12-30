"""Regression guard: JSON Schema changes under $defs must not fail open."""
from __future__ import annotations

from tools import canon_registry as cr


def test_required_field_added_inside_defs_is_breaking() -> None:
    baseline = {
        "type": "object",
        "$defs": {
            "Task": {
                "type": "object",
                "properties": {"a": {"type": "string"}},
                "required": ["a"],
            }
        },
    }
    target = {
        "type": "object",
        "$defs": {
            "Task": {
                "type": "object",
                "properties": {"a": {"type": "string"}, "b": {"type": "string"}},
                "required": ["a", "b"],
            }
        },
    }
    receipt = cr.diff_event_schemas(baseline, target, kind="json_schema")
    assert receipt["status"] == "FAIL"
    assert receipt["diff"]["breaking"] is True
    assert any(c["code"] == "EVENT_REQUIRED_PROPERTY_ADDED" for c in receipt["diff"]["changes"])


def test_definition_removed_is_breaking_and_optional_addition_is_compatible() -> None:
    baseline = {
        "type": "object",
        "$defs": {"Task": {"type": "object", "properties": {"a": {"type": "string"}}}},
    }
    removed = cr.diff_event_schemas(baseline, {"type": "object", "$defs": {}}, kind="json_schema")
    assert removed["status"] == "FAIL"
    assert any(c["code"] == "EVENT_SCHEMA_DEFINITION_REMOVED" for c in removed["diff"]["changes"])

    target = {
        "type": "object",
        "$defs": {
            "Task": {"type": "object", "properties": {"a": {"type": "string"}, "b": {"type": "string"}}}
        },
    }
    additive = cr.diff_event_schemas(baseline, target, kind="json_schema")
    assert additive["status"] == "PASS"
    assert additive["diff"]["breaking"] is False
    assert any(c["code"] == "EVENT_OPTIONAL_PROPERTY_ADDED" for c in additive["diff"]["changes"])
