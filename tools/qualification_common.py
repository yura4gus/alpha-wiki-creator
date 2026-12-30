"""Shared stdlib-only helpers for qualification harnesses and receipt tools.

Small deterministic building blocks used by the governance/architecture
qualification harnesses, evidence-manifest verification, and receipt/artifact
tools. This module owns no policy and performs no network or external writes.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Mapping, Sequence

PIPELINE_ONLY_BASIS = {"pipeline", "ci_pipeline", "test_counts"}
NON_INDEPENDENT_BASIS = {"docs", "folder_names", "repo_count"}
INDEPENDENT_VERIFICATIONS = {
    "independent_local_tool",
    "independent_runtime_probe",
    "independent_acceptance",
}


class QualificationInputError(Exception):
    """Deterministic input/precondition error (CLI exit 2)."""


# ---------------------------------------------------------------------------
# Time, hashing and canonical JSON
# ---------------------------------------------------------------------------


def utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def valid_utc(value: Any) -> bool:
    if not isinstance(value, str) or not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", value):
        return False
    try:
        _dt.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def parse_utc(value: str) -> _dt.datetime:
    return _dt.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=_dt.timezone.utc)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: Path, chunk_size: int = 65536) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json(value: Any, *, ensure_ascii: bool = True, allow_nan: bool = True) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=ensure_ascii,
        allow_nan=allow_nan,
    )


def canonical_json_bytes(value: Any, *, ensure_ascii: bool = False) -> bytes:
    return canonical_json(value, ensure_ascii=ensure_ascii).encode("utf-8")


def canonical_json_sha256(value: Any, *, ensure_ascii: bool = False) -> str:
    return sha256_bytes(canonical_json_bytes(value, ensure_ascii=ensure_ascii))


# ---------------------------------------------------------------------------
# JSON schema subset validation
# ---------------------------------------------------------------------------


def load_json_schema(root: Path, schema_file: str) -> dict[str, Any] | None:
    path = root / schema_file
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def json_equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return set(left) == set(right) and all(json_equal(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(json_equal(a, b) for a, b in zip(left, right))
    return left == right


def type_ok(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "null":
        return value is None
    return False


def resolve_ref(root_schema: Mapping[str, Any], ref: str) -> Mapping[str, Any]:
    if not ref.startswith("#/"):
        raise ValueError(f"unsupported non-local $ref: {ref}")
    current: Any = root_schema
    for raw_part in ref[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if not isinstance(current, Mapping) or part not in current:
            raise ValueError(f"unresolvable $ref: {ref}")
        current = current[part]
    if not isinstance(current, Mapping):
        raise ValueError(f"$ref does not resolve to a schema object: {ref}")
    return current


def validate_against_schema(
    instance: Any,
    schema_root: Mapping[str, Any],
    node: Mapping[str, Any] | None = None,
    path: str = "$",
) -> list[str]:
    """Deterministic stdlib validator for the JSON-Schema subset used here."""
    if node is None:
        node = schema_root
    errors: list[str] = []
    if "$ref" in node:
        try:
            target = resolve_ref(schema_root, str(node["$ref"]))
        except ValueError as exc:
            return [f"{path}: {exc}"]
        return validate_against_schema(instance, schema_root, target, path)

    if "oneOf" in node:
        matches = 0
        branch_errors: list[list[str]] = []
        for sub in node["oneOf"]:
            sub_errors = validate_against_schema(instance, schema_root, sub, path)
            if not sub_errors:
                matches += 1
            branch_errors.append(sub_errors)
        if matches != 1:
            errors.append(f"{path}: oneOf matched {matches} branches (expected 1)")
            for idx, sub_errors in enumerate(branch_errors):
                if sub_errors and matches == 0:
                    errors.append(f"{path}: oneOf[{idx}]: {sub_errors[0]}")
        return errors

    if "allOf" in node:
        for sub in node["allOf"]:
            errors.extend(validate_against_schema(instance, schema_root, sub, path))

    if "const" in node and not json_equal(instance, node["const"]):
        errors.append(f"{path}: expected const {node['const']!r}, got {instance!r}")

    if "enum" in node and not any(json_equal(instance, item) for item in node["enum"]):
        errors.append(f"{path}: value {instance!r} not in enum {node['enum']!r}")

    if "type" in node:
        expected = node["type"]
        expected_types = [expected] if isinstance(expected, str) else list(expected)
        if not any(type_ok(instance, item) for item in expected_types):
            errors.append(f"{path}: expected type {expected_types}, got {type(instance).__name__}")
            return errors

    if isinstance(instance, str):
        if "minLength" in node and len(instance) < int(node["minLength"]):
            errors.append(f"{path}: string shorter than minLength {node['minLength']}")
        if "maxLength" in node and len(instance) > int(node["maxLength"]):
            errors.append(f"{path}: string longer than maxLength {node['maxLength']}")
        if "pattern" in node:
            try:
                if re.search(str(node["pattern"]), instance) is None:
                    errors.append(f"{path}: string does not match pattern {node['pattern']!r}")
            except re.error as exc:
                errors.append(f"{path}: invalid schema pattern: {exc}")

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in node and instance < node["minimum"]:
            errors.append(f"{path}: value below minimum {node['minimum']}")
        if "maximum" in node and instance > node["maximum"]:
            errors.append(f"{path}: value above maximum {node['maximum']}")
        if "exclusiveMinimum" in node and instance <= node["exclusiveMinimum"]:
            errors.append(f"{path}: value must be > {node['exclusiveMinimum']}")

    if isinstance(instance, list):
        if "minItems" in node and len(instance) < int(node["minItems"]):
            errors.append(f"{path}: array has fewer than {node['minItems']} items")
        if "maxItems" in node and len(instance) > int(node["maxItems"]):
            errors.append(f"{path}: array has more than {node['maxItems']} items")
        if "items" in node:
            for idx, item in enumerate(instance):
                errors.extend(
                    validate_against_schema(item, schema_root, node["items"], f"{path}[{idx}]")
                )

    if isinstance(instance, dict):
        for key in node.get("required", []):
            if key not in instance:
                errors.append(f"{path}: missing required key {key!r}")
        props = node.get("properties", {})
        additional = node.get("additionalProperties", True)
        for key, value in instance.items():
            if key in props:
                errors.extend(
                    validate_against_schema(value, schema_root, props[key], f"{path}.{key}")
                )
            elif additional is False:
                errors.append(f"{path}: additional property {key!r} is not allowed")
            elif isinstance(additional, Mapping):
                errors.extend(
                    validate_against_schema(value, schema_root, additional, f"{path}.{key}")
                )
    return errors


# ---------------------------------------------------------------------------
# Subprocess/git helpers (offline, deterministic environment)
# ---------------------------------------------------------------------------


def clean_env(*, strip_secrets: bool = False) -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "PYTHONDONTWRITEBYTECODE": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
            "TZ": "UTC",
        }
    )
    if strip_secrets:
        # Never allow canary-like environment secrets to leak through commands.
        for key in list(env):
            if re.search(r"(?i)(secret|token|password|api[_-]?key|credential)", key):
                env.pop(key, None)
    return env


def run_command(
    args: Sequence[str],
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    timeout: int = 300,
    strip_secrets: bool = False,
) -> subprocess.CompletedProcess[str]:
    clean = None if env else clean_env(strip_secrets=strip_secrets)
    try:
        return subprocess.run(
            list(args),
            cwd=str(cwd) if cwd else None,
            env=dict(env) if env else clean,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(
            list(args), 124, str(exc.stdout or ""), f"timeout after {timeout}s"
        )
    except OSError as exc:
        return subprocess.CompletedProcess(list(args), 127, "", str(exc))


def git(
    root: Path,
    *args: str,
    env: Mapping[str, str] | None = None,
    strip_secrets: bool = False,
) -> subprocess.CompletedProcess[str]:
    selected_env = env or clean_env(strip_secrets=strip_secrets)
    return run_command(["git", "-C", str(root), *args], env=selected_env)


def git_output(root: Path, *args: str, strip_secrets: bool = False) -> str:
    proc = git(root, *args, strip_secrets=strip_secrets)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def git_commit_exists(
    root: Path,
    sha: str,
    *,
    validate_sha: bool = False,
    strip_secrets: bool = False,
) -> bool:
    if validate_sha and not bool(re.match(r"^[0-9a-f]{40}$", sha)):
        return False
    proc = git(root, "cat-file", "-e", f"{sha}^{{commit}}", strip_secrets=strip_secrets)
    return proc.returncode == 0


def git_is_ancestor(
    root: Path,
    sha: str,
    ref: str = "HEAD",
    *,
    validate_sha: bool = False,
    strip_secrets: bool = False,
) -> bool:
    if not git_commit_exists(
        root, sha, validate_sha=validate_sha, strip_secrets=strip_secrets
    ):
        return False
    proc = git(root, "merge-base", "--is-ancestor", sha, ref, strip_secrets=strip_secrets)
    return proc.returncode == 0


def display_arg(value: Any) -> str:
    import shlex

    text = str(value)
    if re.fullmatch(r"[A-Za-z0-9_./:=,@+%-]+", text):
        return text
    return shlex.quote(text)


def display_command(module: str, args: Sequence[Any], interpreter: str = "python3") -> str:
    return " ".join([interpreter, "-m", module, *(display_arg(a) for a in args)])


def is_under(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def walk_keys(value: Any, bad_keys: set[str]) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in bad_keys:
                found.add(str(key))
            found |= walk_keys(item, bad_keys)
    elif isinstance(value, list):
        for item in value:
            found |= walk_keys(item, bad_keys)
    return found


# ---------------------------------------------------------------------------
# Evidence manifest evaluation (shared by qualification harnesses)
# ---------------------------------------------------------------------------


def evaluate_evidence_manifest(
    manifest: Mapping[str, Any],
    *,
    schema: Mapping[str, Any] | None,
    root: Path,
    observed_at: str,
    max_age_hours: float,
    expected_source_sha: str,
    manifest_sha256: str,
    manifest_label: str,
    task_id: str,
    schema_verification: str,
    require_digest: bool = True,
) -> tuple[dict[str, Any], int]:
    """Validate an evidence manifest against exact-SHA/freshness/claims rules."""
    if schema is None:
        raise QualificationInputError("contract schema unavailable for manifest validation")
    schema_errors = validate_against_schema(manifest, schema)
    if schema_errors:
        raise QualificationInputError(
            "evidence manifest schema validation failed: " + "; ".join(schema_errors[:5])
        )
    findings: list[dict[str, Any]] = []

    def finding(
        code: str,
        message: str,
        *,
        claim_id: str | None = None,
        evidence_id: str | None = None,
    ) -> None:
        item: dict[str, Any] = {"code": code, "severity": "error", "message": message}
        if claim_id is not None:
            item["claim_id"] = claim_id
        if evidence_id is not None:
            item["evidence_id"] = evidence_id
        findings.append(item)

    verify_time = parse_utc(observed_at)
    max_age = _dt.timedelta(hours=max_age_hours)
    manifest_sha = str(manifest.get("source_sha", ""))
    if manifest_sha != expected_source_sha:
        finding(
            "WRONG_SOURCE_SHA",
            f"manifest source_sha {manifest_sha} does not match expected exact SHA {expected_source_sha}",
        )
    manifest_time = parse_utc(str(manifest.get("observed_at", "")))
    if manifest_time > verify_time:
        finding("FUTURE_EVIDENCE", "manifest observed_at is later than verification time")
    elif verify_time - manifest_time > max_age:
        finding(
            "STALE_EVIDENCE",
            f"manifest observed_at {manifest.get('observed_at')} is older than {max_age_hours}h",
        )

    evidence_items = list(manifest.get("evidence", []))
    evidence_by_id: dict[str, Mapping[str, Any]] = {}
    for item in evidence_items:
        ev_id = str(item.get("id", ""))
        if ev_id in evidence_by_id:
            finding("DUPLICATE_EVIDENCE_ID", f"duplicate evidence id {ev_id}", evidence_id=ev_id)
        evidence_by_id[ev_id] = item
        rel_path = str(item.get("path", ""))
        if not re.match(r"^[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$", rel_path) or ".." in Path(rel_path).parts:
            finding("UNSAFE_EVIDENCE_PATH", f"unsafe evidence path {rel_path!r}", evidence_id=ev_id)
            continue
        target = root / rel_path
        if not target.is_file():
            finding("MISSING_EVIDENCE", f"evidence file does not exist: {rel_path}", evidence_id=ev_id)
        elif require_digest:
            actual_digest = sha256_file(target)
            if actual_digest != item.get("sha256"):
                finding(
                    "EVIDENCE_DIGEST_MISMATCH",
                    f"evidence digest mismatch for {rel_path}: expected {item.get('sha256')} actual {actual_digest}",
                    evidence_id=ev_id,
                )
        if item.get("source_sha") != expected_source_sha:
            finding(
                "EVIDENCE_WRONG_SHA",
                f"evidence {ev_id} source_sha {item.get('source_sha')} does not match expected exact SHA {expected_source_sha}",
                evidence_id=ev_id,
            )
        item_time = parse_utc(str(item.get("observed_at", "")))
        if item_time > verify_time:
            finding(
                "EVIDENCE_FUTURE",
                f"evidence {ev_id} observed_at is later than verification time",
                evidence_id=ev_id,
            )
        elif verify_time - item_time > max_age:
            finding(
                "EVIDENCE_STALE",
                f"evidence {ev_id} observed_at {item.get('observed_at')} is older than {max_age_hours}h",
                evidence_id=ev_id,
            )

    claims = list(manifest.get("claims", []))
    for claim in claims:
        claim_id = str(claim.get("id", ""))
        verdict = str(claim.get("claimed_verdict", "UNKNOWN"))
        scope = str(claim.get("scope", "component"))
        basis = {str(x) for x in claim.get("basis", [])}
        mode = str(claim.get("mode", "independent"))
        ev_ids = [str(x) for x in claim.get("evidence_ids", [])]
        referenced: list[Mapping[str, Any]] = []
        for ev_id in ev_ids:
            if ev_id not in evidence_by_id:
                finding(
                    "MISSING_EVIDENCE_REF",
                    f"claim references unknown evidence id {ev_id}",
                    claim_id=claim_id,
                )
            else:
                referenced.append(evidence_by_id[ev_id])
        if verdict != "PASS":
            continue

        pipeline_only_basis = bool(basis) and basis <= (PIPELINE_ONLY_BASIS | NON_INDEPENDENT_BASIS) and not (
            basis & {"local_tool_run", "exact_sha_evidence", "independent_acceptance", "runtime_probe", "native_artifacts", "independent_review"}
        )
        evidence_verifications = {str(item.get("verification")) for item in referenced}
        if (
            mode == "pipeline_only"
            or (bool(basis) and basis <= PIPELINE_ONLY_BASIS)
            or (bool(evidence_verifications) and evidence_verifications <= {"pipeline_only"})
        ):
            finding(
                "PIPELINE_ONLY_CLAIM",
                f"claim {claim_id} uses pipeline-only/test-count-only basis for {scope} PASS; rejected",
                claim_id=claim_id,
            )
        if (
            mode in ("docs_only", "folder_only", "assumed")
            or (pipeline_only_basis and bool(basis & NON_INDEPENDENT_BASIS))
        ):
            finding(
                "NON_INDEPENDENT_CLAIM",
                f"claim {claim_id} relies on docs/folder/repo-count/assumed basis for {scope} PASS; rejected",
                claim_id=claim_id,
            )
        if not ev_ids:
            finding(
                "UNQUALIFIED_CLAIM_BASIS",
                f"claim {claim_id} claims PASS with no supporting evidence",
                claim_id=claim_id,
            )
        for item in referenced:
            ev_id = str(item.get("id", ""))
            if item.get("status") != "PASS":
                finding(
                    "NON_PASS_EVIDENCE",
                    f"claim {claim_id} references non-PASS evidence {ev_id} status={item.get('status')}",
                    claim_id=claim_id,
                    evidence_id=ev_id,
                )
            if not bool(item.get("independent")):
                finding(
                    "NON_INDEPENDENT_EVIDENCE",
                    f"claim {claim_id} references non-independent evidence {ev_id}",
                    claim_id=claim_id,
                    evidence_id=ev_id,
                )
        if scope != "component":
            has_independent_acceptance_evidence = any(
                item.get("verification") == "independent_acceptance"
                and item.get("status") == "PASS"
                and bool(item.get("independent"))
                for item in referenced
            )
            if not (
                "independent_acceptance" in basis
                and "exact_sha_evidence" in basis
                and has_independent_acceptance_evidence
            ):
                finding(
                    "UNQUALIFIED_CLAIM_BASIS",
                    f"claim {claim_id} claims {scope} PASS without independent_acceptance and exact_sha_evidence support",
                    claim_id=claim_id,
                )
        else:
            has_independent_local = any(
                bool(item.get("independent"))
                and item.get("status") == "PASS"
                and item.get("verification") in INDEPENDENT_VERIFICATIONS
                for item in referenced
            )
            if not ("exact_sha_evidence" in basis and has_independent_local):
                finding(
                    "UNQUALIFIED_CLAIM_BASIS",
                    f"claim {claim_id} component PASS lacks exact_sha_evidence or independent local evidence",
                    claim_id=claim_id,
                )

    findings.sort(key=lambda f: (f["code"], f.get("claim_id", ""), f.get("evidence_id", ""), f["message"]))
    accepted = not any(f["severity"] == "error" for f in findings)
    receipt = {
        "schema": schema_verification,
        "record_type": "evidence_verification_receipt",
        "task_id": task_id,
        "observed_at": observed_at,
        "expected_source_sha": expected_source_sha,
        "max_age_hours": float(max_age_hours),
        "manifest_label": manifest_label,
        "manifest_sha256": manifest_sha256,
        "manifest_source_sha": manifest_sha,
        "manifest_observed_at": str(manifest.get("observed_at", "")),
        "status": "ACCEPTED" if accepted else "REJECTED",
        "accepted": accepted,
        "verdict": "EVIDENCE_VALID" if accepted else "EVIDENCE_REJECTED",
        "findings": findings,
        "summary": {
            "findings_count": len(findings),
            "error_count": sum(1 for f in findings if f["severity"] == "error"),
            "evidence_checked": len(evidence_items),
            "claims_checked": len(claims),
        },
    }
    return receipt, 0 if accepted else 1
