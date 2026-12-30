#!/usr/bin/env python3
"""Evidence-bound tool/service decision register validation (V7-A02).

Stdlib-only contract and consistency validator for ``contracts/tool-decision.schema.json``
(``alphadev.tool-decision/1``) and ``governance/tool-decisions.json``.

It stays deliberately small:

* validates the JSON Schema subset used by the contract;
* enforces decision rules (exact enum, mandatory controls cannot be REMOVE/OPTIONAL,
  OPTIMIZE needs measured/partial overhead evidence, no decision without rationale/evidence);
* verifies that repository and raw benchmark evidence references exist;
* cross-checks the register's X2B-69 benchmark numbers, deltas and setup overhead against the
  raw benchmark files (or a test fixture root with the same layout);
* emits deterministic JSON summaries/validation receipts.

It is not a new acceptance framework and does not edit any file.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Iterable

SCHEMA_ID = "alphadev.tool-decision/1"
DECISIONS = ("KEEP", "OPTIONAL", "OPTIMIZE", "CONSOLIDATE", "REMOVE")
CATEGORIES = (
    "optional_intelligence",
    "core_execution",
    "context_knowledge",
    "observability",
    "integration",
    "ux",
    "mandatory_control",
)
SUMMARY_SCHEMA = "alphadev.tool-decision-summary/1"
VALIDATION_SCHEMA = "alphadev.tool-decision-validation/1"
DEFAULT_REGISTER = Path("governance") / "tool-decisions.json"
DEFAULT_SCHEMA = Path("contracts") / "tool-decision.schema.json"
PLACEHOLDER_RATIONALES = {"", "todo", "tbd", "n/a", "none", "pending", "unknown"}


class ToolDecisionError(ValueError):
    """Input, schema or contract loading error."""


def _load_json(path: Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ToolDecisionError(f"cannot read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ToolDecisionError(f"invalid JSON in {path}: {exc}") from exc


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _error(code: str, path: str, message: str) -> dict[str, str]:
    return {"code": code, "path": path, "message": message}


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _matches_type(value: Any, kind: str) -> bool:
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    if kind == "string":
        return isinstance(value, str)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return _is_number(value)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "null":
        return value is None
    return False


def _resolve_ref(ref: str, root: dict[str, Any]) -> dict[str, Any]:
    if not ref.startswith("#/$defs/"):
        raise ToolDecisionError(f"only local #/$defs refs are supported: {ref}")
    name = ref[len("#/$defs/"):]
    defs = root.get("$defs", {})
    if name not in defs:
        raise ToolDecisionError(f"unresolved schema $ref: {ref}")
    return defs[name]


def validate_schema_instance(instance: Any, schema: Any, root: dict[str, Any] | None = None,
                             path: str = "$") -> list[dict[str, str]]:
    """Validate the small JSON Schema subset used by the tool-decision contract."""
    root = schema if root is None else root
    errors: list[dict[str, str]] = []
    if not isinstance(schema, dict):
        return [_error("SCHEMA_INVALID", path, "schema node must be an object")]
    if "$ref" in schema:
        try:
            target = _resolve_ref(schema["$ref"], root)
        except ToolDecisionError as exc:
            return [_error("SCHEMA_INVALID", path, str(exc))]
        return validate_schema_instance(instance, target, root, path)
    if "const" in schema and instance != schema["const"]:
        errors.append(_error("SCHEMA_CONST", path, f"expected const {schema['const']!r}, got {instance!r}"))
        return errors
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(_error("SCHEMA_ENUM", path, f"{instance!r} not in {schema['enum']!r}"))
    if "anyOf" in schema:
        matches = [not validate_schema_instance(instance, option, root, path) for option in schema["anyOf"]]
        if not any(matches):
            errors.append(_error("SCHEMA_ANYOF", path, "value does not match any allowed schema"))
    if "oneOf" in schema:
        matches = sum(1 for option in schema["oneOf"]
                      if not validate_schema_instance(instance, option, root, path))
        if matches != 1:
            errors.append(_error("SCHEMA_ONEOF", path, f"expected exactly one match, got {matches}"))
    expected_type = schema.get("type")
    if expected_type is not None:
        kinds = expected_type if isinstance(expected_type, list) else [expected_type]
        if not any(_matches_type(instance, kind) for kind in kinds):
            errors.append(_error("SCHEMA_TYPE", path,
                                 f"expected type {kinds}, got {type(instance).__name__}"))
    if isinstance(instance, str):
        if "pattern" in schema and re.search(schema["pattern"], instance) is None:
            errors.append(_error("SCHEMA_PATTERN", path,
                                 f"value {instance!r} does not match {schema['pattern']!r}"))
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(_error("SCHEMA_MIN_LENGTH", path,
                                 f"length {len(instance)} < {schema['minLength']}"))
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append(_error("SCHEMA_MAX_LENGTH", path,
                                 f"length {len(instance)} > {schema['maxLength']}"))
    if _is_number(instance):
        if "minimum" in schema and float(instance) < float(schema["minimum"]):
            errors.append(_error("SCHEMA_MINIMUM", path,
                                 f"value {instance} < {schema['minimum']}"))
        if "maximum" in schema and float(instance) > float(schema["maximum"]):
            errors.append(_error("SCHEMA_MAXIMUM", path,
                                 f"value {instance} > {schema['maximum']}"))
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(_error("SCHEMA_MIN_ITEMS", path,
                                 f"items {len(instance)} < {schema['minItems']}"))
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errors.append(_error("SCHEMA_MAX_ITEMS", path,
                                 f"items {len(instance)} > {schema['maxItems']}"))
        if schema.get("uniqueItems"):
            rendered = [json.dumps(item, sort_keys=True) for item in instance]
            if len(rendered) != len(set(rendered)):
                errors.append(_error("SCHEMA_UNIQUE_ITEMS", path, "items are not unique"))
        if "items" in schema:
            for index, item in enumerate(instance):
                errors.extend(validate_schema_instance(item, schema["items"], root, f"{path}[{index}]"))
    if isinstance(instance, dict):
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(_error("SCHEMA_REQUIRED", path, f"missing required key {key!r}"))
        properties = schema.get("properties", {})
        additional = schema.get("additionalProperties", True)
        for key, value in instance.items():
            if key in properties:
                errors.extend(validate_schema_instance(value, properties[key], root, f"{path}.{key}"))
            elif additional is False:
                errors.append(_error("SCHEMA_ADDITIONAL_PROPERTY", path,
                                     f"unexpected property {key!r}"))
            elif isinstance(additional, dict):
                errors.extend(validate_schema_instance(value, additional, root, f"{path}.{key}"))
    return errors


def compute_summary(register: dict[str, Any]) -> dict[str, Any]:
    entries = register.get("entries", []) if isinstance(register, dict) else []
    by_decision = {decision: 0 for decision in DECISIONS}
    by_category = {category: 0 for category in CATEGORIES}
    mandatory_decisions = {decision: 0 for decision in DECISIONS}
    mandatory_count = 0
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        decision = entry.get("decision")
        category = entry.get("category")
        if decision in by_decision:
            by_decision[decision] += 1
        if category in by_category:
            by_category[category] += 1
        if entry.get("mandatory") is True:
            mandatory_count += 1
            if decision in mandatory_decisions:
                mandatory_decisions[decision] += 1
    return {
        "total_entries": len(entries),
        "by_decision": by_decision,
        "by_category": by_category,
        "mandatory_controls": mandatory_count,
        "mandatory_decisions": mandatory_decisions,
    }


def summarize(register: dict[str, Any]) -> dict[str, Any]:
    entries = register.get("entries", []) if isinstance(register, dict) else []
    compact = [
        {
            "tool_id": entry.get("tool_id"),
            "category": entry.get("category"),
            "mandatory": entry.get("mandatory"),
            "decision": entry.get("decision"),
        }
        for entry in entries if isinstance(entry, dict)
    ]
    compact.sort(key=lambda row: str(row.get("tool_id", "")))
    return {
        "schema": SUMMARY_SCHEMA,
        "summary": compute_summary(register),
        "entries": compact,
    }


def _safe_relative(value: Any) -> bool:
    if not isinstance(value, str) or not value or value.startswith(("/", "~", "\\")):
        return False
    if re.match(r"^[A-Za-z]:", value):
        return False
    return ".." not in Path(value).parts and "\x00" not in value


def _iter_refs(entry: dict[str, Any]) -> Iterable[tuple[str, dict[str, Any]]]:
    for field in ("benchmark_evidence_refs", "capability_quality_evidence_refs"):
        refs = entry.get(field)
        if isinstance(refs, list):
            for index, ref in enumerate(refs):
                if isinstance(ref, dict):
                    yield f"{field}[{index}]", ref
    cost = entry.get("cost_overhead_evidence")
    if isinstance(cost, dict) and isinstance(cost.get("refs"), list):
        for index, ref in enumerate(cost["refs"]):
            if isinstance(ref, dict):
                yield f"cost_overhead_evidence.refs[{index}]", ref


def _check_evidence_refs(register: dict[str, Any], repo_root: Path, benchmark_root: Path | None,
                         errors: list[dict[str, str]]) -> None:
    entries = register.get("entries", [])
    if not isinstance(entries, list):
        return
    for entry_index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        base = f"$.entries[{entry_index}]"
        for ref_field, ref in _iter_refs(entry):
            path_value = ref.get("path")
            kind = ref.get("kind")
            if not _safe_relative(path_value):
                errors.append(_error("EVIDENCE_REF_UNSAFE_PATH", f"{base}.{ref_field}",
                                     f"unsafe or non-relative evidence path: {path_value!r}"))
                continue
            if kind == "repo":
                target = repo_root / path_value
            elif kind == "benchmark_raw":
                if benchmark_root is None:
                    errors.append(_error("BENCHMARK_ROOT_MISSING", f"{base}.{ref_field}",
                                         "benchmark root is unavailable for benchmark_raw evidence"))
                    continue
                target = benchmark_root / path_value
            else:
                errors.append(_error("EVIDENCE_REF_KIND", f"{base}.{ref_field}",
                                     f"unsupported evidence kind {kind!r}"))
                continue
            if not target.is_file():
                errors.append(_error("EVIDENCE_REF_MISSING", f"{base}.{ref_field}",
                                     f"evidence file not found: {target}"))


def _close(left: Any, right: Any, tolerance: float = 1e-6) -> bool:
    if not (_is_number(left) and _is_number(right)):
        return False
    return abs(float(left) - float(right)) <= tolerance


def _read_log_value(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    values: dict[str, str] = {}
    for key, value in re.findall(r"(?:^|\s)([A-Za-z0-9_.-]+)=([^\s]+)", text):
        values.setdefault(key, value)
    return values


def _check_raw_benchmark(register: dict[str, Any], benchmark_root: Path,
                         errors: list[dict[str, str]]) -> None:
    basis = register.get("benchmark_basis")
    if not isinstance(basis, dict):
        errors.append(_error("BENCHMARK_BASIS_MISSING", "$.benchmark_basis", "benchmark_basis must be an object"))
        return

    def add(code: str, path: str, message: str) -> None:
        errors.append(_error(code, path, message))

    comparison_path = benchmark_root / "BENCH-06" / "comparison.json"
    if not comparison_path.is_file():
        add("RAW_BENCHMARK_MISSING", "$.benchmark_basis", f"missing {comparison_path}")
        return
    try:
        comparison = _load_json(comparison_path)
    except ToolDecisionError as exc:
        add("RAW_BENCHMARK_INVALID", "$.benchmark_basis", str(exc))
        return
    if not isinstance(comparison, dict) or not isinstance(comparison.get("arms"), list):
        add("RAW_BENCHMARK_INVALID", "$.benchmark_basis", "comparison.json missing arms")
        return
    comp_arms = {arm.get("arm"): arm for arm in comparison["arms"] if isinstance(arm, dict)}
    if basis.get("benchmark_id") != comparison.get("benchmark_id"):
        add("RAW_BENCHMARK_MISMATCH", "$.benchmark_basis.benchmark_id",
            f"expected {comparison.get('benchmark_id')!r}")
    if basis.get("task_id") != (comparison.get("task") or {}).get("issue"):
        add("RAW_BENCHMARK_MISMATCH", "$.benchmark_basis.task_id",
            f"expected {(comparison.get('task') or {}).get('issue')!r}")
    if basis.get("baseline_sha") != (comparison.get("task") or {}).get("baseline_sha"):
        add("RAW_BENCHMARK_MISMATCH", "$.benchmark_basis.baseline_sha", "baseline SHA differs from raw comparison")
    if basis.get("model") != comparison.get("model"):
        add("RAW_BENCHMARK_MISMATCH", "$.benchmark_basis.model", "model differs from raw comparison")

    session_files = {
        "arm-a": "evidence/session-arm-a.json",
        "arm-b": "evidence/session-arm-b.json",
        "arm-c": "evidence/session-arm-c.json",
    }
    oracle_files = {
        "arm-a": "evidence/oracle-arm-a.json",
        "arm-b": "evidence/oracle-arm-b.json",
        "arm-c": "evidence/oracle-arm-c.json",
    }
    sessions: dict[str, dict[str, Any]] = {}
    oracles: dict[str, dict[str, Any]] = {}
    for arm_name in ("arm-a", "arm-b", "arm-c"):
        session_path = benchmark_root / session_files[arm_name]
        oracle_path = benchmark_root / oracle_files[arm_name]
        if not session_path.is_file():
            add("RAW_EVIDENCE_MISSING", "$.benchmark_basis", f"missing {session_path}")
        else:
            try:
                sessions[arm_name] = _load_json(session_path)
            except ToolDecisionError as exc:
                add("RAW_EVIDENCE_INVALID", "$.benchmark_basis", str(exc))
        if not oracle_path.is_file():
            add("RAW_EVIDENCE_MISSING", "$.benchmark_basis", f"missing {oracle_path}")
        else:
            try:
                oracles[arm_name] = _load_json(oracle_path)
            except ToolDecisionError as exc:
                add("RAW_EVIDENCE_INVALID", "$.benchmark_basis", str(exc))

    arms = basis.get("arms")
    if not isinstance(arms, dict):
        add("BENCHMARK_BASIS_MISSING", "$.benchmark_basis.arms", "arms must be an object")
        return
    stored_cost_total = 0
    for arm_name in ("arm-a", "arm-b", "arm-c"):
        recorded = arms.get(arm_name)
        raw = comp_arms.get(arm_name)
        session = sessions.get(arm_name)
        oracle = oracles.get(arm_name)
        prefix = f"$.benchmark_basis.arms.{arm_name}"
        if not isinstance(recorded, dict) or not isinstance(raw, dict):
            add("RAW_BENCHMARK_MISMATCH", prefix, f"missing arm {arm_name} in register/raw comparison")
            continue
        if not isinstance(session, dict) or not isinstance(oracle, dict):
            continue
        info = session.get("info") if isinstance(session.get("info"), dict) else {}
        tokens = info.get("tokens") if isinstance(info.get("tokens"), dict) else {}
        raw_tokens = raw.get("tokens") if isinstance(raw.get("tokens"), dict) else {}
        checks = [
            ("session_id", recorded.get("session_id"), info.get("id")),
            ("candidate_sha", recorded.get("candidate_sha"), raw.get("candidate_sha")),
            ("blind_label", recorded.get("blind_label"), raw.get("blind_label")),
            ("wall_seconds", recorded.get("wall_seconds"), raw.get("wall_seconds")),
            ("time_to_first_edit_seconds", recorded.get("time_to_first_edit_seconds"),
             raw.get("time_to_first_edit_seconds")),
            ("uncached_input_tokens", recorded.get("uncached_input_tokens"), tokens.get("input")),
            ("output_tokens", recorded.get("output_tokens"), tokens.get("output")),
            ("reasoning_tokens", recorded.get("reasoning_tokens"), tokens.get("reasoning")),
            ("cache_read_tokens", recorded.get("cache_read_tokens"),
             (tokens.get("cache") or {}).get("read") if isinstance(tokens.get("cache"), dict) else None),
            ("tool_calls", recorded.get("tool_calls"), raw.get("tool_calls")),
            ("files_changed", recorded.get("files_changed"), raw.get("files_changed")),
            ("loc_added", recorded.get("loc_added"), raw.get("loc_added")),
            ("loc_deleted", recorded.get("loc_deleted"), raw.get("loc_deleted")),
            ("oracle_status", recorded.get("oracle_status"), oracle.get("status")),
            ("oracle_passed", recorded.get("oracle_passed"), oracle.get("mandatory_passed")),
            ("oracle_total", recorded.get("oracle_total"), oracle.get("mandatory_checks")),
            ("blind_verdict", recorded.get("blind_verdict"),
             (raw.get("blind_review") or {}).get("verdict") if isinstance(raw.get("blind_review"), dict) else None),
            ("blind_rank", recorded.get("blind_rank"),
             (raw.get("blind_review") or {}).get("rank") if isinstance(raw.get("blind_review"), dict) else None),
            ("setup_seconds", recorded.get("setup_seconds"),
             (raw.get("setup") or {}).get("setup_seconds") if isinstance(raw.get("setup"), dict) else None),
            ("provider_cost_stored", recorded.get("provider_cost_stored"), info.get("cost")),
        ]
        for field, reg_value, raw_value in checks:
            if _is_number(reg_value) or _is_number(raw_value):
                if not _close(reg_value, raw_value):
                    add("RAW_BENCHMARK_MISMATCH", f"{prefix}.{field}",
                        f"register value {reg_value!r} != raw {raw_value!r}")
            elif reg_value != raw_value:
                add("RAW_BENCHMARK_MISMATCH", f"{prefix}.{field}",
                    f"register value {reg_value!r} != raw {raw_value!r}")
        raw_combined = raw_tokens.get("total_combined_input_output_reasoning")
        session_combined = (tokens.get("input") or 0) + (tokens.get("output") or 0) + (tokens.get("reasoning") or 0)
        if not _close(recorded.get("combined_tokens"), session_combined):
            add("RAW_BENCHMARK_MISMATCH", f"{prefix}.combined_tokens",
                f"register value {recorded.get('combined_tokens')!r} != session sum {session_combined}")
        if not _close(recorded.get("combined_tokens"), raw_combined):
            add("RAW_BENCHMARK_MISMATCH", f"{prefix}.combined_tokens",
                f"register value {recorded.get('combined_tokens')!r} != comparison {raw_combined!r}")
        for raw_key, reg_key in (("uncached_input", "uncached_input_tokens"),
                                 ("output", "output_tokens"),
                                 ("reasoning", "reasoning_tokens")):
            if not _close(recorded.get(reg_key), raw_tokens.get(raw_key)):
                add("RAW_BENCHMARK_MISMATCH", f"{prefix}.{reg_key}",
                    f"comparison token value {raw_tokens.get(raw_key)!r} differs")
        if not _close(recorded.get("cache_read_tokens"), raw_tokens.get("cache_read")):
            add("RAW_BENCHMARK_MISMATCH", f"{prefix}.cache_read_tokens",
                "comparison cache_read differs")
        if recorded.get("provider_cost_status") != "UNKNOWN" or basis.get("provider_cost_status") != "UNKNOWN":
            add("PROVIDER_COST_OVERCLAIM", prefix,
                "provider billing is not reported; provider cost status must remain UNKNOWN")
        failed_checks = oracle.get("checks")
        if isinstance(failed_checks, list):
            raw_failed = sorted(
                check.get("id") for check in failed_checks
                if isinstance(check, dict) and check.get("ok") is False
            )
            if "oracle_failed_checks" in recorded:
                if sorted(recorded.get("oracle_failed_checks") or []) != raw_failed:
                    add("RAW_BENCHMARK_MISMATCH", f"{prefix}.oracle_failed_checks",
                        f"register failed checks {recorded.get('oracle_failed_checks')!r} != raw {raw_failed!r}")
        if "extra_first_fetch_seconds" in (raw.get("setup") or {}):
            if not _close(recorded.get("setup_first_fetch_seconds"),
                          (raw.get("setup") or {}).get("extra_first_fetch_seconds")):
                add("RAW_BENCHMARK_MISMATCH", f"{prefix}.setup_first_fetch_seconds",
                    "first fetch setup differs from raw comparison")
        stored_cost_total += float(recorded.get("provider_cost_stored") or 0)
        if not _close(basis.get("provider_cost_stored"), 0):
            add("PROVIDER_COST_OVERCLAIM", "$.benchmark_basis.provider_cost_stored",
                "stored provider cost must be recorded as 0 metadata, not as a price")
    if not _close(stored_cost_total, 0):
        add("PROVIDER_COST_OVERCLAIM", "$.benchmark_basis.provider_cost_stored",
            "raw stored provider cost is 0; actual billing remains UNKNOWN")

    # Setup overhead raw logs/artifacts (shared setup is separate from arm execution wall time).
    setup = basis.get("setup_overhead") if isinstance(basis.get("setup_overhead"), dict) else {}
    setup_b = setup.get("arm-b") if isinstance(setup.get("arm-b"), dict) else {}
    setup_c = setup.get("arm-c") if isinstance(setup.get("arm-c"), dict) else {}
    try:
        pilot_log = _read_log_value(benchmark_root / "evidence" / "openflowkit-pilot.log")
        version_log = _read_log_value(benchmark_root / "evidence" / "openflowkit-version.log")
        scip_log = _read_log_value(benchmark_root / "evidence" / "scip-python-index.log")
        ofk_report = _load_json(benchmark_root / "contexts" / "arm-b" / "openflowkit" / "report.json")
        scip_verify = _load_json(benchmark_root / "evidence" / "scip-verify.json")
        scip_manifest = _load_json(benchmark_root / "contexts" / "arm-c" / "scip" / "manifest.json")
    except (OSError, ToolDecisionError) as exc:
        add("RAW_SETUP_EVIDENCE_INVALID", "$.benchmark_basis.setup_overhead", str(exc))
    else:
        def log_number(values: dict[str, str], key: str) -> float | None:
            try:
                return float(values.get(key, "nan"))
            except ValueError:
                return None

        pilot_seconds = log_number(pilot_log, "elapsed_s")
        fetch_seconds = log_number(version_log, "elapsed_s")
        scip_seconds = log_number(scip_log, "elapsed_s")
        for field, reg_value, raw_value in (
            ("openflowkit_setup_seconds", setup_b.get("openflowkit_setup_seconds"), pilot_seconds),
            ("first_fetch_seconds", setup_b.get("first_fetch_seconds"), fetch_seconds),
            ("scip_index_seconds", setup_c.get("scip_index_seconds"), scip_seconds),
        ):
            if not _close(reg_value, raw_value):
                add("RAW_SETUP_MISMATCH", f"$.benchmark_basis.setup_overhead.{field}",
                    f"register {reg_value!r} != raw log {raw_value!r}")
        if setup_b.get("openflowkit_result") != ofk_report.get("result"):
            add("RAW_SETUP_MISMATCH", "$.benchmark_basis.setup_overhead.arm-b.openflowkit_result",
                f"register {setup_b.get('openflowkit_result')!r} != raw {ofk_report.get('result')!r}")
        drift = ofk_report.get("drift") if isinstance(ofk_report.get("drift"), dict) else {}
        if setup_b.get("drift_units_total") != drift.get("units"):
            add("RAW_SETUP_MISMATCH", "$.benchmark_basis.setup_overhead.arm-b.drift_units_total",
                "drift units differ from raw OpenFlowKit report")
        if setup_b.get("drift_units_checked") != drift.get("checked"):
            add("RAW_SETUP_MISMATCH", "$.benchmark_basis.setup_overhead.arm-b.drift_units_checked",
                "checked drift units differ from raw OpenFlowKit report")
        if setup_b.get("drift_missing_units") != len(drift.get("missing") or []):
            add("RAW_SETUP_MISMATCH", "$.benchmark_basis.setup_overhead.arm-b.drift_missing_units",
                "missing drift units differ from raw OpenFlowKit report")
        if setup_c.get("qualification_decision") != scip_verify.get("decision"):
            add("RAW_SETUP_MISMATCH", "$.benchmark_basis.setup_overhead.arm-c.qualification_decision",
                "SCIP qualification decision differs from raw verify evidence")
        documents = (((scip_manifest.get("artifact_metadata") or {}).get("documents"))
                     if isinstance(scip_manifest.get("artifact_metadata"), dict) else None)
        if setup_c.get("scip_documents") != documents:
            add("RAW_SETUP_MISMATCH", "$.benchmark_basis.setup_overhead.arm-c.scip_documents",
                f"SCIP documents {setup_c.get('scip_documents')!r} != raw {documents!r}")

        if setup_b.get("setup_total_seconds") is not None and pilot_seconds is not None and fetch_seconds is not None:
            expected_total = round(pilot_seconds + fetch_seconds, 3)
            if not _close(setup_b.get("setup_total_seconds"), expected_total, 0.0005):
                add("RAW_SETUP_MISMATCH", "$.benchmark_basis.setup_overhead.arm-b.setup_total_seconds",
                    f"expected {expected_total}, got {setup_b.get('setup_total_seconds')!r}")

    # Deltas and amortized setup overhead recomputed from raw arm facts.
    raw_arms = comp_arms
    if all(isinstance(raw_arms.get(name), dict) for name in ("arm-a", "arm-b", "arm-c")):
        base = raw_arms["arm-a"]
        base_wall = float(base["wall_seconds"])
        computed_deltas: dict[str, dict[str, float]] = {}
        for arm_name in ("arm-a", "arm-b", "arm-c"):
            raw = raw_arms[arm_name]
            computed_deltas[arm_name] = {
                "wall_seconds": round((float(raw["wall_seconds"]) - base_wall) / base_wall * 100.0, 1),
                "uncached_input": round((float(raw["tokens"]["uncached_input"]) - float(base["tokens"]["uncached_input"]))
                                        / float(base["tokens"]["uncached_input"]) * 100.0, 1),
                "combined_tokens": round((float(raw["tokens"]["total_combined_input_output_reasoning"])
                                          - float(base["tokens"]["total_combined_input_output_reasoning"]))
                                         / float(base["tokens"]["total_combined_input_output_reasoning"]) * 100.0, 1),
                "tool_calls": round((float(raw["tool_calls"]) - float(base["tool_calls"]))
                                    / float(base["tool_calls"]) * 100.0, 1),
            }
        recorded_deltas = basis.get("computed_deltas_vs_arm_a_pct")
        if not isinstance(recorded_deltas, dict):
            add("BENCHMARK_BASIS_MISSING", "$.benchmark_basis.computed_deltas_vs_arm_a_pct",
                "missing computed deltas")
        else:
            for arm_name, expected in computed_deltas.items():
                rec = recorded_deltas.get(arm_name)
                if not isinstance(rec, dict):
                    add("BENCHMARK_BASIS_MISSING", f"$.benchmark_basis.computed_deltas_vs_arm_a_pct.{arm_name}",
                        "missing arm delta")
                    continue
                for field, expected_value in expected.items():
                    if not _close(rec.get(field), expected_value, 0.0001):
                        add("RAW_BENCHMARK_MISMATCH",
                            f"$.benchmark_basis.computed_deltas_vs_arm_a_pct.{arm_name}.{field}",
                            f"register {rec.get(field)!r} != computed {expected_value}")
        amortized = ((basis.get("setup_overhead") or {}).get("amortized_if_charged_to_single_task")
                     if isinstance(basis.get("setup_overhead"), dict) else None)
        if isinstance(amortized, dict):
            raw_setup = {"arm-a": 0.0}
            setup_obj = basis.get("setup_overhead") if isinstance(basis.get("setup_overhead"), dict) else {}
            if isinstance(setup_obj.get("arm-b"), dict):
                raw_setup["arm-b"] = float(setup_obj["arm-b"].get("setup_total_seconds") or 0.0)
            if isinstance(setup_obj.get("arm-c"), dict):
                raw_setup["arm-c"] = float(setup_obj["arm-c"].get("scip_index_seconds") or 0.0)
            for arm_name in ("arm-a", "arm-b", "arm-c"):
                rec = amortized.get(arm_name)
                raw = raw_arms[arm_name]
                session_wall = float(raw["wall_seconds"])
                setup_seconds = raw_setup[arm_name]
                total_wall = round(session_wall + setup_seconds, 3)
                total_pct = round((total_wall - base_wall) / base_wall * 100.0, 1)
                setup_pct = round(setup_seconds / base_wall * 100.0, 1)
                if not isinstance(rec, dict):
                    add("BENCHMARK_BASIS_MISSING",
                        f"$.benchmark_basis.setup_overhead.amortized_if_charged_to_single_task.{arm_name}",
                        "missing amortized arm facts")
                    continue
                for field, expected_value, tol in (
                    ("session_wall_seconds", session_wall, 0.0005),
                    ("setup_total_seconds", setup_seconds, 0.0005),
                    ("total_wall_seconds", total_wall, 0.0005),
                    ("total_wall_pct_vs_arm_a", total_pct, 0.0001),
                    ("setup_pct_of_arm_a_wall", setup_pct, 0.0001),
                ):
                    if not _close(rec.get(field), expected_value, tol):
                        add("RAW_BENCHMARK_MISMATCH",
                            f"$.benchmark_basis.setup_overhead.amortized_if_charged_to_single_task.{arm_name}.{field}",
                            f"register {rec.get(field)!r} != computed {expected_value!r}")
        else:
            add("BENCHMARK_BASIS_MISSING",
                "$.benchmark_basis.setup_overhead.amortized_if_charged_to_single_task",
                "missing amortized setup facts")

    # Oracle/blind review summary and label mapping against raw comparison.
    expected_oracle = {}
    for arm_name in ("arm-a", "arm-b", "arm-c"):
        oracle = oracles.get(arm_name)
        if isinstance(oracle, dict):
            status = oracle.get("status")
            passed = oracle.get("mandatory_passed")
            total = oracle.get("mandatory_checks")
            failed = sorted(
                check.get("id") for check in oracle.get("checks", [])
                if isinstance(check, dict) and check.get("ok") is False
            )
            if status == "PASS":
                expected_oracle[arm_name] = f"PASS {passed}/{total}"
            else:
                expected_oracle[arm_name] = f"FAIL {passed}/{total} ({', '.join(failed)})"
    recorded_oracle = basis.get("oracle_summary") if isinstance(basis.get("oracle_summary"), dict) else {}
    for arm_name in ("arm-a", "arm-b", "arm-c"):
        if arm_name in expected_oracle and recorded_oracle.get(arm_name) != expected_oracle[arm_name]:
            add("RAW_ORACLE_MISMATCH", f"$.benchmark_basis.oracle_summary.{arm_name}",
                f"register {recorded_oracle.get(arm_name)!r} != raw {expected_oracle[arm_name]!r}")

    blind = comparison.get("blind_review") if isinstance(comparison.get("blind_review"), dict) else {}
    expected_blind: dict[str, str] = {}
    for label in ("c1", "c2", "c3"):
        item = blind.get(label)
        if isinstance(item, dict):
            expected_blind[label] = (
                f"{item.get('arm')} {item.get('verdict')} rank {item.get('rank')} ({item.get('notes')})"
            )
    recorded_blind = basis.get("blind_review_summary") if isinstance(basis.get("blind_review_summary"), dict) else {}
    for label, expected_value in expected_blind.items():
        if recorded_blind.get(label) != expected_value:
            add("RAW_BLIND_REVIEW_MISMATCH", f"$.benchmark_basis.blind_review_summary.{label}",
                f"register {recorded_blind.get(label)!r} != raw {expected_value!r}")
    expected_mapping = {arm.get("blind_label"): name for name, arm in raw_arms.items()} if all(
        isinstance(raw_arms.get(name), dict) for name in ("arm-a", "arm-b", "arm-c")
    ) else {}
    if basis.get("blind_label_mapping") != expected_mapping:
        add("RAW_BLIND_REVIEW_MISMATCH", "$.benchmark_basis.blind_label_mapping",
            f"expected {expected_mapping!r}")

    arm_d_status = benchmark_root / "contexts" / "arm-d" / "STATUS.md"
    if arm_d_status.is_file():
        if "BLOCKED" not in arm_d_status.read_text(encoding="utf-8", errors="replace"):
            add("RAW_ARM_D_MISMATCH", "$.benchmark_basis.arm_d", "arm-d status file does not record BLOCKED")
    else:
        add("RAW_EVIDENCE_MISSING", "$.benchmark_basis.arm_d", f"missing {arm_d_status}")


def validate_register(register: Any, schema: Any, *, repo_root: Path,
                      benchmark_root: Path | None = None) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    if not isinstance(register, dict):
        errors.append(_error("REGISTER_INVALID", "$", "register must be a JSON object"))
        report = {
            "schema": VALIDATION_SCHEMA,
            "status": "FAIL",
            "valid": False,
            "errors": errors,
            "warnings": warnings,
            "summary": None,
        }
        return report
    errors.extend(validate_schema_instance(register, schema))
    if register.get("schema") != SCHEMA_ID:
        errors.append(_error("SCHEMA_ID_MISMATCH", "$.schema", f"expected {SCHEMA_ID!r}"))
    if register.get("decision_enum") != list(DECISIONS):
        errors.append(_error("DECISION_ENUM_MISMATCH", "$.decision_enum",
                             f"decision_enum must be {list(DECISIONS)!r}"))
    entries = register.get("entries")
    if isinstance(entries, list):
        seen_ids: set[str] = set()
        for index, entry in enumerate(entries):
            base = f"$.entries[{index}]"
            if not isinstance(entry, dict):
                continue
            tool_id = entry.get("tool_id")
            if isinstance(tool_id, str):
                if tool_id in seen_ids:
                    errors.append(_error("DUPLICATE_TOOL_ID", f"{base}.tool_id",
                                         f"duplicate tool_id {tool_id!r}"))
                seen_ids.add(tool_id)
            mandatory = entry.get("mandatory")
            decision = entry.get("decision")
            category = entry.get("category")
            rationale = entry.get("rationale") if isinstance(entry.get("rationale"), str) else ""
            conditions = entry.get("conditions") if isinstance(entry.get("conditions"), list) else []
            if mandatory is True and decision in ("REMOVE", "OPTIONAL"):
                errors.append(_error("MANDATORY_DECISION_FORBIDDEN", f"{base}.decision",
                                     f"mandatory control cannot be {decision!r}; evaluate on correctness/overhead"))
            if rationale.strip().lower() in PLACEHOLDER_RATIONALES or len(rationale.strip()) < 20:
                errors.append(_error("RATIONALE_INSUFFICIENT", f"{base}.rationale",
                                     "decision needs a non-placeholder rationale"))
            benchmark_refs = entry.get("benchmark_evidence_refs") if isinstance(
                entry.get("benchmark_evidence_refs"), list) else []
            capability_refs = entry.get("capability_quality_evidence_refs") if isinstance(
                entry.get("capability_quality_evidence_refs"), list) else []
            if not benchmark_refs and not capability_refs:
                errors.append(_error("DECISION_WITHOUT_EVIDENCE", base,
                                     "decision requires benchmark or capability/quality evidence refs"))
            if decision in ("OPTIONAL", "CONSOLIDATE") and not conditions:
                errors.append(_error("CONDITIONS_REQUIRED", f"{base}.conditions",
                                     f"{decision} decision requires explicit applicability conditions"))
            if decision == "OPTIMIZE":
                cost = entry.get("cost_overhead_evidence")
                cost_status = cost.get("status") if isinstance(cost, dict) else None
                cost_refs = cost.get("refs") if isinstance(cost, dict) and isinstance(cost.get("refs"), list) else []
                if cost_status not in ("MEASURED", "PARTIAL") or not cost_refs:
                    errors.append(_error("OPTIMIZE_WITHOUT_OVERHEAD_EVIDENCE", f"{base}.cost_overhead_evidence",
                                         "OPTIMIZE requires MEASURED/PARTIAL overhead evidence and refs"))
            if decision == "REMOVE" and len(rationale.strip()) < 40:
                errors.append(_error("REMOVE_RATIONALE_INSUFFICIENT", f"{base}.rationale",
                                     "REMOVE requires explicit no-required-function/no-benefit rationale"))
            cost = entry.get("cost_overhead_evidence")
            if isinstance(cost, dict):
                if cost.get("provider_cost_status") == "UNKNOWN" and cost.get("provider_cost_usd") is not None:
                    errors.append(_error("UNKNOWN_COST_MUST_BE_NULL", f"{base}.cost_overhead_evidence.provider_cost_usd",
                                         "UNKNOWN provider cost must be null, not 0 or a guessed value"))
                if cost.get("provider_cost_status") == "REPORTED" and not _is_number(cost.get("provider_cost_usd")):
                    errors.append(_error("REPORTED_COST_REQUIRED", f"{base}.cost_overhead_evidence.provider_cost_usd",
                                         "REPORTED cost needs a numeric value"))
        expected_summary = compute_summary(register)
        if register.get("summary") != expected_summary:
            errors.append(_error("SUMMARY_MISMATCH", "$.summary",
                                 "stored summary must equal computed decision/category counts"))
    else:
        errors.append(_error("ENTRIES_MISSING", "$.entries", "entries must be an array"))

    # Evidence existence.
    benchmark_root = benchmark_root or _benchmark_root_from_register(register)
    _check_evidence_refs(register, Path(repo_root), benchmark_root, errors)
    if isinstance(entries, list):
        # Some entries have no benchmark refs; that is valid only when explicitly documented.
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict):
                continue
            base = f"$.entries[{index}]"
            if not entry.get("benchmark_evidence_refs"):
                limitations = " ".join(entry.get("limitations") or []).lower()
                if "benchmark" not in limitations and "not exercised" not in limitations \
                        and "not run" not in limitations and "not in x2b-69" not in limitations \
                        and "not benchmarked" not in limitations:
                    warnings.append(_error("NO_BENCHMARK_REF_DOCUMENTED", base,
                                           "entry without benchmark refs should state benchmark absence in limitations"))
            if entry.get("mandatory") is True and entry.get("category") != "mandatory_control" \
                    and entry.get("mandatory") is True:
                # Mandatory controls may live in integration (X-Plan authority); no warning needed.
                pass
            if entry.get("category") == "mandatory_control" and entry.get("mandatory") is not True:
                errors.append(_error("MANDATORY_CATEGORY_MISMATCH", f"{base}.mandatory",
                                     "mandatory_control category requires mandatory=true"))
            if entry.get("mandatory") is True and entry.get("decision") not in ("KEEP", "OPTIMIZE", "CONSOLIDATE"):
                errors.append(_error("MANDATORY_DECISION_FORBIDDEN", f"{base}.decision",
                                     "mandatory control decision must preserve required function"))
    if isinstance(register.get("claim_boundaries"), list):
        joined = " ".join(str(item) for item in register["claim_boundaries"]).lower()
        if "n=1" not in joined and "single" not in joined and "screening" not in joined:
            warnings.append(_error("PROTOCOL_LIMIT_MISSING", "$.claim_boundaries",
                                   "claim boundaries should state n=1/screening limitation"))

    # Raw benchmark cross-check; deterministic errors if missing.
    if benchmark_root is None:
        errors.append(_error("BENCHMARK_ROOT_MISSING", "$.benchmark_basis.raw_evidence_root",
                             "no benchmark root supplied or recorded"))
    else:
        _check_raw_benchmark(register, Path(benchmark_root), errors)

    status = "PASS" if not errors else "FAIL"
    return {
        "schema": VALIDATION_SCHEMA,
        "status": status,
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "summary": compute_summary(register) if isinstance(register, dict) else None,
    }


def _benchmark_root_from_register(register: Any) -> Path | None:
    if not isinstance(register, dict):
        return None
    basis = register.get("benchmark_basis")
    if not isinstance(basis, dict):
        return None
    raw_root = basis.get("raw_evidence_root")
    return Path(raw_root) if isinstance(raw_root, str) and raw_root else None


def validate_files(register_path: Path, schema_path: Path, *, repo_root: Path,
                   benchmark_root: Path | None = None) -> dict[str, Any]:
    register = _load_json(register_path)
    schema = _load_json(schema_path)
    if not isinstance(schema, dict) or schema.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
        raise ToolDecisionError(f"schema must be draft 2020-12 JSON Schema: {schema_path}")
    return validate_register(register, schema, repo_root=repo_root, benchmark_root=benchmark_root)


def _cmd_validate(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve()
    register_path = Path(args.register)
    if not register_path.is_absolute():
        register_path = repo_root / register_path
    schema_path = Path(args.schema)
    if not schema_path.is_absolute():
        schema_path = repo_root / schema_path
    benchmark_root = Path(args.benchmark_root).resolve() if args.benchmark_root else None
    try:
        report = validate_files(register_path, schema_path, repo_root=repo_root,
                                benchmark_root=benchmark_root)
    except ToolDecisionError as exc:
        report = {
            "schema": VALIDATION_SCHEMA,
            "status": "FAIL",
            "valid": False,
            "errors": [_error("INPUT_ERROR", "$", str(exc))],
            "warnings": [],
            "summary": None,
        }
        print(_canonical_json(report) if args.json else f"FAIL INPUT_ERROR {exc}")
        return 2
    if args.json:
        print(_canonical_json(report), end="")
    else:
        print(f"{report['status']} errors={len(report['errors'])} warnings={len(report['warnings'])}")
        for item in report["errors"]:
            print(f"ERROR {item['code']} {item['path']}: {item['message']}")
        for item in report["warnings"]:
            print(f"WARN {item['code']} {item['path']}: {item['message']}")
        if report.get("summary"):
            print(_canonical_json(report["summary"]), end="")
    return 0 if report["valid"] else 1


def _cmd_summarize(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve()
    register_path = Path(args.register)
    if not register_path.is_absolute():
        register_path = repo_root / register_path
    try:
        register = _load_json(register_path)
    except ToolDecisionError as exc:
        print(_canonical_json({
            "schema": SUMMARY_SCHEMA,
            "status": "FAIL",
            "errors": [_error("INPUT_ERROR", "$", str(exc))],
        }))
        return 2
    output = summarize(register)
    print(_canonical_json(output), end="")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    validate = sub.add_parser("validate", help="validate register, rules, evidence refs and raw benchmark facts")
    validate.add_argument("--register", default=str(DEFAULT_REGISTER))
    validate.add_argument("--schema", default=str(DEFAULT_SCHEMA))
    validate.add_argument("--repo-root", default=".")
    validate.add_argument("--benchmark-root", default=None,
                          help="override raw benchmark evidence root (defaults to register raw_evidence_root)")
    validate.add_argument("--json", action="store_true", help="emit deterministic JSON receipt")
    validate.set_defaults(handler=_cmd_validate)
    summary = sub.add_parser("summarize", help="emit deterministic decision summary")
    summary.add_argument("--register", default=str(DEFAULT_REGISTER))
    summary.add_argument("--repo-root", default=".")
    summary.add_argument("--json", action="store_true", help="emit deterministic JSON summary (default)")
    summary.set_defaults(handler=_cmd_summarize)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
