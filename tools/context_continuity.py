#!/usr/bin/env python3
"""Deterministic context continuity: checkpoints, handoffs, Git deltas and resume.

AD-04/AD-05 V4 continuity model. Pure stdlib and Git commands only (no network,
no factory/governance imports, no writes performed by the library). Every
receipt is deterministic JSON with exact pinned SHAs and a SHA-256 digest; no
timestamps, scores or rankings are invented. Missing data stays explicit
UNKNOWN/NOT_RUN.

Model
-----
* Binding (``alphadev.agent-context-binding/1``) is produced by the Factory
  governance context resolver. Continuity validates it structurally and against
  the pinned repository.
* Checkpoint (``alphadev.context-checkpoint/1``) freezes the binding revisions
  (prompt, project standard, canon refs, OpenAPI/event contracts, SQL schema,
  architecture policy, coverage policy, acceptance criteria/tests, gate).
* Handoff (``alphadev.context-handoff/1``) transfers the checkpoint revisions
  and acceptance gate to another agent without allowing gate upgrades.
* Git delta detection (``alphadev.context-delta/1``) classifies API/OpenAPI/event
  contracts, YAML canons, SQL migrations/functions, domain invariants,
  architecture rules, AGENTS.md, coverage policy, acceptance tests, prompt
  registry, contracts and Alpha-Wiki context changes, and invalidates stale
  context.
* Resume (``alphadev.context-resume/1``) preserves the exact contract revision
  across compaction when revisions match, marks stale consumers and requires
  explicit reconciliation (``alphadev.context-reconciliation/1``) before writes
  or integration. Session restart/compaction can never pass a pending acceptance
  gate; acceptance must be recorded explicitly with evidence and exact SHA.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

BINDING_SCHEMA = "alphadev.agent-context-binding/1"
CHECKPOINT_SCHEMA = "alphadev.context-checkpoint/1"
HANDOFF_SCHEMA = "alphadev.context-handoff/1"
DELTA_SCHEMA = "alphadev.context-delta/1"
VALIDATION_RECEIPT_SCHEMA = "alphadev.context-validation-receipt/1"
RESUME_SCHEMA = "alphadev.context-resume/1"
RECONCILIATION_SCHEMA = "alphadev.context-reconciliation/1"
PROPAGATION_SCHEMA = "alphadev.context-propagation/1"

SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SHA64_RE = re.compile(r"^[0-9a-f]{64}$")
SOURCE_REF_RE = re.compile(
    r"^(?:UNKNOWN|[A-Za-z0-9_./-]+(?:::[A-Z_][A-Z0-9_]*)?@[0-9a-f]{40}(?:#sha256:[0-9a-f]{64})?)$"
)
GATE_STATUSES = ("PENDING", "PASSED", "FAILED", "NOT_REQUIRED")

MAX_TEXT = 4000
MAX_REFS = 200

_SECRET_PATTERNS = (
    re.compile(r"(?i)(?:api[_-]?key|access[_-]?token|token|secret|password|passwd|"
               r"private[_-]?key)\s*[:=]\s*\S+"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{8,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]+\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"(?i)\bBearer\s+\S+"),
    re.compile(r"(?i)\bBasic\s+[A-Za-z0-9+/=]{8,}"),
    re.compile(r"://[^/\s:@]+:[^/\s@]+@"),
)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class ContextContinuityError(ValueError):
    """Invalid binding, checkpoint, handoff, delta or resume input."""


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _sanitize_text(value: Any, limit: int = MAX_TEXT) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL_RE.sub("", text)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    if len(text) > limit:
        marker = "\n...[truncated]"
        text = text[: max(0, limit - len(marker))] + marker
    return text


def _single_line(value: Any, limit: int = 300) -> str:
    return " ".join(_sanitize_text(value, limit).split())


def _sanitize_value(value: Any, *, depth: int = 0) -> Any:
    if depth > 6:
        return "[TRUNCATED]"
    if isinstance(value, Mapping):
        return {
            _single_line(key, 100) or "key": _sanitize_value(item, depth=depth + 1)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(item, depth=depth + 1) for item in list(value)[:MAX_REFS]]
    if isinstance(value, str):
        return _sanitize_text(value, 500)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _sanitize_text(value, 500)


def _contains_secret(value: Any) -> bool:
    if isinstance(value, str):
        return any(pattern.search(value) for pattern in _SECRET_PATTERNS)
    if isinstance(value, Mapping):
        return any(_contains_secret(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_secret(item) for item in value)
    return False


def _seal(doc: Mapping[str, Any]) -> dict[str, Any]:
    body = {key: value for key, value in doc.items() if key != "digest"}
    sealed = dict(body)
    sealed["digest"] = _sha256_text(_canonical_json(body))
    return sealed


def _seal_problems(doc: Any, label: str) -> list[str]:
    if not isinstance(doc, Mapping):
        return [f"{label} must be an object"]
    digest = doc.get("digest")
    if not isinstance(digest, str) or not SHA64_RE.fullmatch(digest):
        return [f"{label}.digest must be 64-hex"]
    body = {key: value for key, value in doc.items() if key != "digest"}
    expected = _sha256_text(_canonical_json(body))
    if digest != expected:
        return [f"{label}.digest mismatch (expected {expected})"]
    return []


def _git_env() -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", ""),
        "LANG": "C",
        "LC_ALL": "C",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
    }


def _git(repo: Path | str, args: list[str], *, binary: bool = False) -> tuple[int, Any, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            env=_git_env(),
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, (b"" if binary else ""), f"{type(exc).__name__}: {exc}"
    stderr = proc.stderr.decode("utf-8", "replace").strip()
    if binary:
        return proc.returncode, proc.stdout, stderr
    return proc.returncode, proc.stdout.decode("utf-8", "replace"), stderr


def _commit_exists(repo: Path | str, sha: str) -> bool:
    if not SHA40_RE.fullmatch(sha):
        return False
    code, _, _ = _git(repo, ["cat-file", "-e", f"{sha}^{{commit}}"])
    return code == 0


def _resolve_head(repo: Path | str) -> str | None:
    code, out, _ = _git(repo, ["rev-parse", "--verify", "HEAD^{commit}"])
    sha = out.strip()
    return sha if code == 0 and SHA40_RE.fullmatch(sha) else None


def _read_blob(repo: Path | str, sha: str, path: str, *,
               max_bytes: int = 2 * 1024 * 1024) -> tuple[bytes | None, str | None, str | None]:
    if not SHA40_RE.fullmatch(sha):
        return None, None, "invalid SHA"
    code, size_out, _ = _git(repo, ["cat-file", "-s", f"{sha}:{path}"])
    if code != 0:
        return None, None, "missing at pinned SHA"
    try:
        size = int(str(size_out).strip())
    except ValueError:
        return None, None, "unreadable size"
    if size > max_bytes:
        return None, None, "size limit exceeded"
    code, raw, err = _git(repo, ["cat-file", "blob", f"{sha}:{path}"], binary=True)
    if code != 0:
        return None, None, err or "git cat-file failed"
    return raw, _sha256_bytes(raw), None


def _repo_label(repo: Path | str) -> str:
    try:
        return str(Path(repo).expanduser().resolve())
    except (OSError, RuntimeError):
        return str(repo)


def _ref_view(ref: Any, *, limit: int = 500) -> dict[str, Any] | None:
    if not isinstance(ref, Mapping):
        return None
    result = {
        "id": _single_line(ref.get("id"), 300),
        "kind": _single_line(ref.get("kind"), 100),
        "path": _single_line(ref.get("path"), 400) if ref.get("path") is not None else None,
        "sha256": ref.get("sha256") if isinstance(ref.get("sha256"), str) and SHA64_RE.fullmatch(ref["sha256"]) else None,
        "version": _single_line(ref.get("version"), 200) if ref.get("version") is not None else None,
        "source_ref": ref.get("source_ref") if isinstance(ref.get("source_ref"), str) else "UNKNOWN",
        "status": _single_line(ref.get("status"), 40) or "UNKNOWN",
        "freshness": _single_line(ref.get("freshness"), 40) or "UNKNOWN",
        "authoritative": bool(ref.get("authoritative")),
        "detail": _single_line(ref.get("detail"), min(limit, 500)) if ref.get("detail") else None,
    }
    return result


def _refs_view(refs: Any) -> list[dict[str, Any]]:
    if not isinstance(refs, list):
        return []
    return [view for view in (_ref_view(ref) for ref in refs[:MAX_REFS]) if view is not None]


def _block_view(block: Any) -> dict[str, Any]:
    if not isinstance(block, Mapping):
        return {"status": "UNKNOWN", "revision": None, "files": [], "detail": "missing block"}
    return {
        "status": _single_line(block.get("status"), 40) or "UNKNOWN",
        "revision": block.get("revision") if isinstance(block.get("revision"), str) and SHA64_RE.fullmatch(block["revision"]) else None,
        "files": _refs_view(block.get("files")),
        "detail": _single_line(block.get("detail"), 500) if block.get("detail") else None,
    }


def _contract_block_view(block: Any) -> dict[str, Any]:
    if not isinstance(block, Mapping):
        return {"status": "UNKNOWN", "revision": None, "openapi": [], "events": [], "detail": "missing block"}
    return {
        "status": _single_line(block.get("status"), 40) or "UNKNOWN",
        "revision": block.get("revision") if isinstance(block.get("revision"), str) and SHA64_RE.fullmatch(block["revision"]) else None,
        "openapi": _refs_view(block.get("openapi")),
        "events": _refs_view(block.get("events")),
        "detail": _single_line(block.get("detail"), 500) if block.get("detail") else None,
    }


def snapshot_revisions(binding: Mapping[str, Any]) -> dict[str, Any]:
    """Extract the deterministic revision snapshot preserved across continuity."""
    prompt = binding.get("prompt_bundle") if isinstance(binding.get("prompt_bundle"), Mapping) else {}
    profile = binding.get("project_profile") if isinstance(binding.get("project_profile"), Mapping) else {}
    auth = binding.get("authorization") if isinstance(binding.get("authorization"), Mapping) else {}
    violations = []
    for violation in binding.get("unresolved_governance_violations") or []:
        if isinstance(violation, Mapping):
            violations.append({
                "id": _single_line(violation.get("id"), 300),
                "kind": _single_line(violation.get("kind"), 100),
                "path": _single_line(violation.get("path"), 400) if violation.get("path") is not None else None,
                "source_ref": violation.get("source_ref") if isinstance(violation.get("source_ref"), str) else "UNKNOWN",
                "status": _single_line(violation.get("status"), 40) or "UNKNOWN",
                "detail": _single_line(violation.get("detail"), 500) if violation.get("detail") else None,
            })
    violations.sort(key=lambda item: (item["id"], item["source_ref"]))
    canon = _refs_view(binding.get("canon_refs"))
    canon.sort(key=lambda item: (item["path"] or "", item["id"], item["sha256"] or ""))
    project_standard = _block_view(binding.get("project_standard"))
    project_standard["files"].sort(key=lambda item: (item["path"] or "", item["id"]))
    prompt_bundle = {
        "status": _single_line(prompt.get("status"), 40) or "UNKNOWN",
        "stage": _single_line(prompt.get("stage"), 40) or _single_line(binding.get("prompt_stage"), 40),
        "version": prompt.get("version") if isinstance(prompt.get("version"), int) else None,
        "registry": _ref_view(prompt.get("registry")),
        "primary": _ref_view(prompt.get("primary")),
        "supports": sorted(
            [view for view in (_ref_view(ref) for ref in (prompt.get("supports") or [])) if view],
            key=lambda item: (item["path"] or "", item["id"]),
        ),
        "detail": _single_line(prompt.get("detail"), 500) if prompt.get("detail") else None,
    }
    contracts = _contract_block_view(binding.get("contract_revisions"))
    contracts["openapi"].sort(key=lambda item: (item["path"] or "", item["sha256"] or ""))
    contracts["events"].sort(key=lambda item: (item["path"] or "", item["sha256"] or ""))
    sql = _block_view(binding.get("sql_schema_revision"))
    sql["files"].sort(key=lambda item: (item["path"] or "", item["sha256"] or ""))
    architecture = _block_view(binding.get("architecture_profile_revision"))
    architecture["files"].sort(key=lambda item: (item["path"] or "", item["sha256"] or ""))
    coverage = _block_view(binding.get("coverage_policy_revision"))
    coverage["files"].sort(key=lambda item: (item["path"] or "", item["sha256"] or ""))
    return {
        "prompt_stage": _single_line(binding.get("prompt_stage"), 40) or "implement",
        "prompt_bundle": prompt_bundle,
        "project_standard": project_standard,
        "project_profile": {
            "profile_id": _single_line(profile.get("profile_id"), 200) or "default",
            "version": _single_line(profile.get("version"), 100) if profile.get("version") is not None else None,
            "path": _single_line(profile.get("path"), 400) if profile.get("path") is not None else None,
            "sha256": profile.get("sha256") if isinstance(profile.get("sha256"), str) and SHA64_RE.fullmatch(profile["sha256"]) else None,
            "status": _single_line(profile.get("status"), 40) or "UNKNOWN",
            "source": _single_line(profile.get("source"), 40) or "UNKNOWN",
            "attributes": _sanitize_value(profile.get("attributes") or {}),
        },
        "canon_refs": canon,
        "contract_revisions": contracts,
        "sql_schema_revision": sql,
        "architecture_profile_revision": architecture,
        "coverage_policy_revision": coverage,
        "required_tests": sorted(
            _single_line(item, 1000) for item in (binding.get("required_tests") or []) if str(item).strip()
        ),
        "acceptance_criteria": sorted(
            _single_line(item, 2000) for item in (binding.get("acceptance_criteria") or []) if str(item).strip()
        ),
        "acceptance_criteria_status": _single_line(binding.get("acceptance_criteria_status"), 40) or "UNKNOWN",
        "authorization": {
            "status": _single_line(auth.get("status"), 40) or "UNKNOWN",
            "approved_by": _single_line(auth.get("approved_by"), 200) if auth.get("approved_by") else None,
            "source": _single_line(auth.get("source"), 100) if auth.get("source") else None,
            "scope": _single_line(auth.get("scope"), 300) if auth.get("scope") else None,
        },
        "unresolved_governance_violations": violations,
    }


def _revisions_digest(revisions: Mapping[str, Any]) -> str:
    return _sha256_text(_canonical_json(revisions))


def _binding_shape_problems(binding: Any) -> list[str]:
    problems: list[str] = []
    if not isinstance(binding, Mapping):
        return ["binding must be an object"]
    if binding.get("schema") != BINDING_SCHEMA:
        problems.append(f"schema must be {BINDING_SCHEMA}")
    required = {
        "schema", "version", "binding_id", "generated_at", "agent_id", "role_id",
        "team_id", "task_id", "run_id", "session_id", "parent_session_id",
        "identity_status", "identity_source", "repo", "base_sha", "candidate_sha",
        "project_profile", "prompt_stage", "prompt_bundle", "project_standard",
        "canon_refs", "contract_revisions", "sql_schema_revision",
        "architecture_profile_revision", "coverage_policy_revision",
        "required_tests", "acceptance_criteria", "acceptance_criteria_status",
        "authorization", "checkpoint_handoff_ref", "unresolved_governance_violations",
        "alpha_wiki_context", "repo_state", "freshness", "verification", "sources",
    }
    missing = sorted(required - set(binding))
    if missing:
        problems.append("missing keys: " + ", ".join(missing))
        return problems
    if not isinstance(binding.get("binding_id"), str) or not re.fullmatch(r"acb-[0-9a-f]{16}", binding["binding_id"]):
        problems.append("binding_id must match acb-<16hex>")
    else:
        body = {key: value for key, value in binding.items() if key != "binding_id"}
        expected_id = "acb-" + _sha256_text(_canonical_json(body))[:16]
        if binding["binding_id"] != expected_id:
            problems.append(f"binding_id mismatch (expected {expected_id})")
    if not isinstance(binding.get("base_sha"), str) or not SHA40_RE.fullmatch(binding["base_sha"]):
        problems.append("base_sha must be 40-hex")
    candidate = binding.get("candidate_sha")
    if candidate is not None and (not isinstance(candidate, str) or not SHA40_RE.fullmatch(candidate)):
        problems.append("candidate_sha must be null or 40-hex")
    if binding.get("prompt_stage") not in (
            "startup", "plan", "implement", "review", "test", "release", "handoff", "recover"):
        problems.append("prompt_stage invalid")
    wiki = binding.get("alpha_wiki_context")
    if not isinstance(wiki, Mapping):
        problems.append("alpha_wiki_context missing")
    else:
        if wiki.get("authority") != "HISTORICAL_NON_AUTHORITATIVE":
            problems.append("alpha_wiki_context.authority must be HISTORICAL_NON_AUTHORITATIVE")
        if wiki.get("freshness") not in {"STALE", "NOT_RUN"}:
            problems.append("alpha_wiki_context.freshness must be STALE or NOT_RUN")
        for ref in wiki.get("files") or []:
            if isinstance(ref, Mapping) and ref.get("status") == "RESOLVED":
                if ref.get("authoritative") is not False or ref.get("freshness") != "STALE":
                    problems.append("resolved wiki context must be STALE/non-authoritative")
                if not isinstance(ref.get("source_ref"), str) or not SOURCE_REF_RE.fullmatch(ref["source_ref"]):
                    problems.append("wiki source_ref invalid")
    freshness = binding.get("freshness")
    if not isinstance(freshness, Mapping) or freshness.get("policy") != "current_git_canon_authoritative":
        problems.append("freshness.policy must be current_git_canon_authoritative")
    verification = binding.get("verification")
    if not isinstance(verification, Mapping) or verification.get("status") not in {
            "PASS", "FAIL", "PARTIAL", "UNKNOWN", "NOT_RUN"}:
        problems.append("verification.status invalid")
    if not isinstance(binding.get("sources"), list):
        problems.append("sources must be a list")
    else:
        for index, source in enumerate(binding["sources"]):
            if not isinstance(source, Mapping):
                problems.append(f"sources[{index}] must be an object")
                continue
            ref = source.get("git_ref")
            if not isinstance(ref, str) or not SOURCE_REF_RE.fullmatch(ref):
                problems.append(f"sources[{index}].git_ref invalid")
            if source.get("freshness") == "CURRENT" and source.get("authoritative") is not True:
                problems.append(f"sources[{index}] current source must be authoritative")
    if not isinstance(binding.get("canon_refs"), list):
        problems.append("canon_refs must be a list")
    if not isinstance(binding.get("contract_revisions"), Mapping) or not isinstance(
            binding["contract_revisions"].get("openapi"), list) or not isinstance(
            binding["contract_revisions"].get("events"), list):
        problems.append("contract_revisions shape invalid")
    for block_name in ("project_standard", "sql_schema_revision",
                       "architecture_profile_revision", "coverage_policy_revision"):
        block = binding.get(block_name)
        if not isinstance(block, Mapping) or not isinstance(block.get("files"), list):
            problems.append(f"{block_name} shape invalid")
    if not isinstance(binding.get("acceptance_criteria"), list):
        problems.append("acceptance_criteria must be a list")
    if not isinstance(binding.get("required_tests"), list):
        problems.append("required_tests must be a list")
    if _contains_secret(binding):
        problems.append("binding contains credential-shaped content")
    return problems


def _verify_binding_sources(binding: Mapping[str, Any], repo: Path | str) -> list[str]:
    issues: list[str] = []
    base_sha = binding.get("base_sha")
    if not _commit_exists(repo, str(base_sha)):
        issues.append(f"base_sha {base_sha} not present in repository")
    for index, source in enumerate(binding.get("sources") or []):
        if not isinstance(source, Mapping):
            continue
        if source.get("git_sha") != base_sha or source.get("source_type") != "git":
            continue
        path = source.get("path")
        sha = source.get("sha256")
        if not isinstance(path, str) or not isinstance(sha, str):
            continue
        # Prompt code-owned selector hashes are extracted-constant hashes, not blob hashes.
        if source.get("role") == "prompt_source" and path.endswith(".py"):
            continue
        _, actual, error = _read_blob(repo, str(base_sha), path)
        if actual is None:
            issues.append(f"sources[{index}] {path}: {error}")
        elif actual != sha:
            issues.append(f"sources[{index}] {path}: sha256 mismatch at {base_sha}")
    return issues


def validate_binding(binding: Any, *, repo: Path | str | None = None) -> dict[str, Any]:
    """Validate one context binding; returns a deterministic PASS/FAIL receipt."""
    checks: list[dict[str, Any]] = []
    issues: list[str] = []

    def add(check_id: str, status: str, detail: str | None = None) -> None:
        checks.append({"id": check_id, "status": status, "detail": _single_line(detail, 500) if detail else None})
        if status == "FAIL":
            issues.append(f"{check_id}: {detail}" if detail else check_id)

    shape = _binding_shape_problems(binding)
    add("shape", "PASS" if not shape else "FAIL", "; ".join(shape[:5]) if shape else None)
    if isinstance(binding, Mapping):
        binding_id = binding.get("binding_id")
        base_sha = binding.get("base_sha")
        wiki = binding.get("alpha_wiki_context") if isinstance(binding.get("alpha_wiki_context"), Mapping) else {}
        add("wiki_historical_non_authoritative",
            "PASS" if wiki.get("authority") == "HISTORICAL_NON_AUTHORITATIVE"
            and wiki.get("freshness") in {"STALE", "NOT_RUN"} else "FAIL",
            "wiki context must be historical/stale and non-authoritative")
        add("canon_authoritative",
            "PASS" if isinstance(binding.get("freshness"), Mapping)
            and binding["freshness"].get("policy") == "current_git_canon_authoritative" else "FAIL",
            "current Git canon must remain authoritative")
        add("no_secrets", "PASS" if not _contains_secret(binding) else "FAIL",
            None if not _contains_secret(binding) else "credential-shaped content detected")
        if repo is not None:
            repo_issues = _verify_binding_sources(binding, repo) if not shape else []
            add("pinned_git_sources", "PASS" if not repo_issues else "FAIL",
                "; ".join(repo_issues[:5]) if repo_issues else f"verified against {base_sha}")
        else:
            add("pinned_git_sources", "NOT_RUN", "repo not supplied to validator")
    else:
        binding_id = None
        base_sha = None
    receipt = {
        "schema": VALIDATION_RECEIPT_SCHEMA,
        "kind": "binding",
        "target_id": binding_id if isinstance(binding_id, str) else None,
        "base_sha": base_sha if isinstance(base_sha, str) else None,
        "status": "PASS" if not issues else "FAIL",
        "checks": checks,
        "issues": issues,
    }
    return _seal(receipt)


def _normalize_acceptance_gate(gate: Any, *, criteria: Sequence[str] | None = None) -> dict[str, Any]:
    base_criteria = [_single_line(item, 2000) for item in (criteria or []) if str(item).strip()]
    if gate is None:
        required = bool(base_criteria)
        return {
            "required": required,
            "status": "PENDING" if required else "NOT_REQUIRED",
            "criteria": base_criteria,
            "evidence_refs": [],
            "accepted_by": None,
            "accepted_sha": None,
        }
    if not isinstance(gate, Mapping):
        raise ContextContinuityError("acceptance_gate must be an object")
    status = str(gate.get("status") or "").upper()
    if status not in GATE_STATUSES:
        raise ContextContinuityError(f"acceptance_gate.status must be one of {GATE_STATUSES}")
    gate_criteria = gate.get("criteria")
    if gate_criteria is None:
        gate_criteria = base_criteria
    if not isinstance(gate_criteria, list):
        raise ContextContinuityError("acceptance_gate.criteria must be a list")
    criteria_clean = [_single_line(item, 2000) for item in gate_criteria if isinstance(item, str) and item.strip()]
    required = bool(gate.get("required", bool(criteria_clean)))
    evidence = gate.get("evidence_refs") or []
    if not isinstance(evidence, list):
        raise ContextContinuityError("acceptance_gate.evidence_refs must be a list")
    evidence_clean = [_single_line(item, 300) for item in evidence if isinstance(item, str) and item.strip()]
    accepted_by = gate.get("accepted_by")
    accepted_by_clean = _single_line(accepted_by, 200) if accepted_by and str(accepted_by).strip() else None
    accepted_sha = gate.get("accepted_sha")
    if accepted_sha is not None and (not isinstance(accepted_sha, str) or not SHA40_RE.fullmatch(accepted_sha)):
        raise ContextContinuityError("acceptance_gate.accepted_sha must be null or 40-hex")
    if status == "PASSED":
        if not accepted_by_clean or not evidence_clean or not accepted_sha:
            raise ContextContinuityError(
                "PASSED acceptance gate requires accepted_by, evidence_refs and accepted_sha")
    if not required and status == "PENDING":
        status = "NOT_REQUIRED"
    return {
        "required": required,
        "status": status,
        "criteria": criteria_clean,
        "evidence_refs": evidence_clean,
        "accepted_by": accepted_by_clean,
        "accepted_sha": accepted_sha,
    }


def create_checkpoint(binding: Mapping[str, Any], *, checkpoint_id: str | None = None,
                      note: str = "", evidence_refs: Iterable[str] | None = None,
                      acceptance_gate: Mapping[str, Any] | None = None,
                      open_violations: Iterable[Any] | None = None) -> dict[str, Any]:
    """Create a deterministic checkpoint bound to the exact binding revisions."""
    problems = _binding_shape_problems(binding)
    if problems:
        raise ContextContinuityError("invalid binding: " + "; ".join(problems[:5]))
    identity = {
        "agent_id": binding.get("agent_id"),
        "role_id": binding.get("role_id"),
        "team_id": binding.get("team_id"),
        "task_id": binding.get("task_id"),
        "run_id": binding.get("run_id"),
        "session_id": binding.get("session_id"),
        "parent_session_id": binding.get("parent_session_id"),
    }
    revisions = snapshot_revisions(binding)
    criteria = revisions["acceptance_criteria"]
    normalized_gate = _normalize_acceptance_gate(acceptance_gate, criteria=criteria)
    binding_digest = _sha256_text(_canonical_json(binding))
    if open_violations is None:
        violations = revisions["unresolved_governance_violations"]
    else:
        violations = []
        for index, item in enumerate(list(open_violations)[:MAX_REFS]):
            if isinstance(item, Mapping):
                violations.append(_sanitize_value(item))
            else:
                violations.append({"id": f"open_violation:{index}", "detail": _single_line(item, 500)})
    clean_refs = [_single_line(ref, 300) for ref in (evidence_refs or []) if str(ref).strip()][:MAX_REFS]
    body: dict[str, Any] = {
        "schema": CHECKPOINT_SCHEMA,
        "checkpoint_id": _single_line(checkpoint_id, 200) if checkpoint_id else "",
        **identity,
        "repo": _single_line(binding.get("repo"), 400),
        "base_sha": binding.get("base_sha"),
        "candidate_sha": binding.get("candidate_sha"),
        "binding_id": binding.get("binding_id"),
        "binding_digest": binding_digest,
        "revisions": revisions,
        "revisions_digest": _revisions_digest(revisions),
        "acceptance_gate": normalized_gate,
        "unresolved_governance_violations": violations,
        "evidence_refs": clean_refs,
        "note": _sanitize_text(note, MAX_TEXT),
    }
    if not body["checkpoint_id"]:
        body["checkpoint_id"] = "cp-" + _sha256_text(_canonical_json(body))[:16]
    return _seal(body)


def _checkpoint_shape_problems(checkpoint: Any) -> list[str]:
    problems: list[str] = []
    if not isinstance(checkpoint, Mapping):
        return ["checkpoint must be an object"]
    if checkpoint.get("schema") != CHECKPOINT_SCHEMA:
        problems.append(f"schema must be {CHECKPOINT_SCHEMA}")
    if not isinstance(checkpoint.get("checkpoint_id"), str) or not re.fullmatch(r"cp-[0-9a-f]{16}", checkpoint["checkpoint_id"]):
        problems.append("checkpoint_id must match cp-<16hex>")
    required = {
        "schema", "checkpoint_id", "agent_id", "role_id", "team_id", "task_id",
        "run_id", "session_id", "parent_session_id", "repo", "base_sha",
        "candidate_sha", "binding_id", "binding_digest", "revisions",
        "revisions_digest", "acceptance_gate", "unresolved_governance_violations",
        "evidence_refs", "note", "digest",
    }
    missing = sorted(required - set(checkpoint))
    if missing:
        problems.append("missing keys: " + ", ".join(missing))
        return problems
    if not isinstance(checkpoint.get("base_sha"), str) or not SHA40_RE.fullmatch(checkpoint["base_sha"]):
        problems.append("base_sha must be 40-hex")
    candidate = checkpoint.get("candidate_sha")
    if candidate is not None and (not isinstance(candidate, str) or not SHA40_RE.fullmatch(candidate)):
        problems.append("candidate_sha invalid")
    revisions = checkpoint.get("revisions")
    if not isinstance(revisions, Mapping):
        problems.append("revisions must be an object")
    elif checkpoint.get("revisions_digest") != _revisions_digest(revisions):
        problems.append("revisions_digest mismatch")
    try:
        gate = _normalize_acceptance_gate(checkpoint.get("acceptance_gate"),
                                          criteria=(revisions or {}).get("acceptance_criteria"))
        if checkpoint.get("acceptance_gate") != gate:
            problems.append("acceptance_gate shape/normalization mismatch")
    except ContextContinuityError as exc:
        problems.append(str(exc))
    if not isinstance(checkpoint.get("unresolved_governance_violations"), list):
        problems.append("unresolved_governance_violations must be a list")
    if not isinstance(checkpoint.get("evidence_refs"), list):
        problems.append("evidence_refs must be a list")
    if _contains_secret(checkpoint):
        problems.append("checkpoint contains credential-shaped content")
    return problems


def _revision_refs(revisions: Mapping[str, Any]) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    for block_name in ("project_standard", "sql_schema_revision",
                       "architecture_profile_revision", "coverage_policy_revision"):
        block = revisions.get(block_name)
        if isinstance(block, Mapping):
            refs.extend(ref for ref in block.get("files") or [] if isinstance(ref, Mapping))
    contracts = revisions.get("contract_revisions")
    if isinstance(contracts, Mapping):
        refs.extend(ref for ref in contracts.get("openapi") or [] if isinstance(ref, Mapping))
        refs.extend(ref for ref in contracts.get("events") or [] if isinstance(ref, Mapping))
    refs.extend(ref for ref in revisions.get("canon_refs") or [] if isinstance(ref, Mapping))
    prompt = revisions.get("prompt_bundle")
    if isinstance(prompt, Mapping):
        for key in ("registry", "primary"):
            ref = prompt.get(key)
            if isinstance(ref, Mapping):
                refs.append(ref)
        refs.extend(ref for ref in prompt.get("supports") or [] if isinstance(ref, Mapping))
    return refs


def _verify_revision_refs(revisions: Mapping[str, Any], repo: Path | str,
                          base_sha: str) -> list[str]:
    issues: list[str] = []
    for ref in _revision_refs(revisions):
        source_ref = ref.get("source_ref")
        sha = ref.get("sha256")
        path = ref.get("path")
        kind = ref.get("kind")
        if ref.get("status") != "RESOLVED" or not isinstance(source_ref, str):
            continue
        if not isinstance(path, str) or not isinstance(sha, str):
            continue
        if not source_ref.startswith(path):
            issues.append(f"{path}: source_ref path mismatch")
            continue
        if not source_ref.endswith(f"#sha256:{sha}") and f"@sha256:{sha}" not in source_ref:
            issues.append(f"{path}: source_ref hash mismatch")
            continue
        ref_sha = None
        if "@" in source_ref:
            ref_sha = source_ref.rsplit("@", 1)[1].split("#", 1)[0]
        if ref_sha and SHA40_RE.fullmatch(ref_sha) and ref_sha != base_sha:
            continue  # e.g. plugin-root pinned prompt registry
        if kind == "prompt_source" and path.endswith(".py"):
            continue
        _, actual, error = _read_blob(repo, base_sha, path)
        if actual is None:
            issues.append(f"{path}: {error}")
        elif actual != sha:
            issues.append(f"{path}: sha256 mismatch at {base_sha}")
    return issues


def validate_checkpoint(checkpoint: Any, *, binding: Mapping[str, Any] | None = None,
                        repo: Path | str | None = None) -> dict[str, Any]:
    """Validate one checkpoint (digest, revisions and pinned Git sources)."""
    checks: list[dict[str, Any]] = []
    issues: list[str] = []

    def add(check_id: str, status: str, detail: str | None = None) -> None:
        checks.append({"id": check_id, "status": status, "detail": _single_line(detail, 500) if detail else None})
        if status == "FAIL":
            issues.append(f"{check_id}: {detail}" if detail else check_id)

    seal_problems = _seal_problems(checkpoint, "checkpoint")
    add("digest", "PASS" if not seal_problems else "FAIL", "; ".join(seal_problems) if seal_problems else None)
    shape = _checkpoint_shape_problems(checkpoint)
    add("shape", "PASS" if not shape else "FAIL", "; ".join(shape[:5]) if shape else None)
    if isinstance(checkpoint, Mapping) and not shape:
        if binding is not None:
            binding_problems = _binding_shape_problems(binding)
            add("binding_structure", "PASS" if not binding_problems else "FAIL",
                "; ".join(binding_problems[:5]) if binding_problems else None)
            if not binding_problems:
                same_revisions = _canonical_json(snapshot_revisions(binding)) == _canonical_json(checkpoint["revisions"])
                add("binding_revisions_match", "PASS" if same_revisions else "FAIL",
                    None if same_revisions else "checkpoint revisions differ from supplied binding")
                same_binding = checkpoint.get("binding_id") == binding.get("binding_id")
                add("binding_id_match", "PASS" if same_binding else "FAIL",
                    None if same_binding else "checkpoint was created from a different binding")
        if repo is not None:
            base_sha = str(checkpoint.get("base_sha"))
            if not _commit_exists(repo, base_sha):
                add("pinned_git_sources", "FAIL", f"base_sha {base_sha} not present in repository")
            else:
                ref_issues = _verify_revision_refs(checkpoint.get("revisions") or {}, repo, base_sha)
                add("pinned_git_sources", "PASS" if not ref_issues else "FAIL",
                    "; ".join(ref_issues[:5]) if ref_issues else f"verified against {base_sha}")
        else:
            add("pinned_git_sources", "NOT_RUN", "repo not supplied to validator")
    receipt = {
        "schema": VALIDATION_RECEIPT_SCHEMA,
        "kind": "checkpoint",
        "target_id": checkpoint.get("checkpoint_id") if isinstance(checkpoint, Mapping) else None,
        "base_sha": checkpoint.get("base_sha") if isinstance(checkpoint, Mapping) else None,
        "status": "PASS" if not issues else "FAIL",
        "checks": checks,
        "issues": issues,
    }
    return _seal(receipt)


def _checkpoint_from_source(source: Mapping[str, Any]) -> dict[str, Any]:
    schema = source.get("schema")
    if schema == CHECKPOINT_SCHEMA:
        problems = _checkpoint_shape_problems(source)
        seal = _seal_problems(source, "checkpoint")
        if problems or seal:
            raise ContextContinuityError("invalid checkpoint: " + "; ".join((problems + seal)[:5]))
        return dict(source)
    if schema == BINDING_SCHEMA:
        return create_checkpoint(source)
    raise ContextContinuityError("source must be a context checkpoint or binding")


def create_handoff(source: Mapping[str, Any], *, to_agent: str,
                   from_agent: str | None = None, summary: str = "",
                   next_action: str, evidence_refs: Iterable[str] | None = None) -> dict[str, Any]:
    """Create a deterministic handoff preserving checkpoint revisions and gate."""
    if not isinstance(source, Mapping):
        raise ContextContinuityError("source must be a checkpoint or binding object")
    checkpoint = _checkpoint_from_source(source)
    target = _single_line(to_agent, 200)
    if not target:
        raise ContextContinuityError("to_agent is required")
    action = _single_line(next_action, 2000)
    if not action:
        raise ContextContinuityError("next_action is required")
    origin = _single_line(from_agent, 200) if from_agent and str(from_agent).strip() else checkpoint["agent_id"]
    refs = [_single_line(ref, 300) for ref in (evidence_refs or []) if str(ref).strip()][:MAX_REFS]
    body: dict[str, Any] = {
        "schema": HANDOFF_SCHEMA,
        "handoff_id": "",
        "task_id": checkpoint["task_id"],
        "from_agent": origin,
        "to_agent": target,
        "checkpoint_id": checkpoint["checkpoint_id"],
        "checkpoint_digest": checkpoint["digest"],
        "binding_id": checkpoint["binding_id"],
        "binding_digest": checkpoint["binding_digest"],
        "agent_id": checkpoint["agent_id"],
        "role_id": checkpoint["role_id"],
        "team_id": checkpoint["team_id"],
        "run_id": checkpoint["run_id"],
        "session_id": checkpoint["session_id"],
        "parent_session_id": checkpoint["parent_session_id"],
        "repo": checkpoint["repo"],
        "base_sha": checkpoint["base_sha"],
        "candidate_sha": checkpoint["candidate_sha"],
        "revisions": checkpoint["revisions"],
        "revisions_digest": checkpoint["revisions_digest"],
        "acceptance_gate": checkpoint["acceptance_gate"],
        "unresolved_governance_violations": checkpoint["unresolved_governance_violations"],
        "summary": _sanitize_text(summary, MAX_TEXT),
        "next_action": action,
        "evidence_refs": refs,
    }
    body["handoff_id"] = "ho-" + _sha256_text(_canonical_json(body))[:16]
    return _seal(body)


def _handoff_shape_problems(handoff: Any) -> list[str]:
    problems: list[str] = []
    if not isinstance(handoff, Mapping):
        return ["handoff must be an object"]
    if handoff.get("schema") != HANDOFF_SCHEMA:
        problems.append(f"schema must be {HANDOFF_SCHEMA}")
    required = {
        "schema", "handoff_id", "task_id", "from_agent", "to_agent",
        "checkpoint_id", "checkpoint_digest", "binding_id", "binding_digest",
        "agent_id", "role_id", "team_id", "run_id", "session_id",
        "parent_session_id", "repo", "base_sha", "candidate_sha", "revisions",
        "revisions_digest", "acceptance_gate", "unresolved_governance_violations",
        "summary", "next_action", "evidence_refs", "digest",
    }
    missing = sorted(required - set(handoff))
    if missing:
        problems.append("missing keys: " + ", ".join(missing))
        return problems
    if not isinstance(handoff.get("handoff_id"), str) or not re.fullmatch(r"ho-[0-9a-f]{16}", handoff["handoff_id"]):
        problems.append("handoff_id must match ho-<16hex>")
    if not isinstance(handoff.get("base_sha"), str) or not SHA40_RE.fullmatch(handoff["base_sha"]):
        problems.append("base_sha must be 40-hex")
    revisions = handoff.get("revisions")
    if not isinstance(revisions, Mapping):
        problems.append("revisions must be an object")
    elif handoff.get("revisions_digest") != _revisions_digest(revisions):
        problems.append("revisions_digest mismatch")
    try:
        gate = _normalize_acceptance_gate(handoff.get("acceptance_gate"),
                                          criteria=(revisions or {}).get("acceptance_criteria"))
        if handoff.get("acceptance_gate") != gate:
            problems.append("acceptance_gate shape/normalization mismatch")
    except ContextContinuityError as exc:
        problems.append(str(exc))
    if not _single_line(handoff.get("next_action"), 2000):
        problems.append("next_action must be non-empty")
    if _contains_secret(handoff):
        problems.append("handoff contains credential-shaped content")
    return problems


def validate_handoff(handoff: Any, *, checkpoint: Mapping[str, Any] | None = None,
                     repo: Path | str | None = None) -> dict[str, Any]:
    """Validate one handoff and optionally bind it to its source checkpoint."""
    checks: list[dict[str, Any]] = []
    issues: list[str] = []

    def add(check_id: str, status: str, detail: str | None = None) -> None:
        checks.append({"id": check_id, "status": status, "detail": _single_line(detail, 500) if detail else None})
        if status == "FAIL":
            issues.append(f"{check_id}: {detail}" if detail else check_id)

    seal_problems = _seal_problems(handoff, "handoff")
    add("digest", "PASS" if not seal_problems else "FAIL", "; ".join(seal_problems) if seal_problems else None)
    shape = _handoff_shape_problems(handoff)
    add("shape", "PASS" if not shape else "FAIL", "; ".join(shape[:5]) if shape else None)
    if isinstance(handoff, Mapping) and not shape:
        if checkpoint is not None:
            cp_problems = _checkpoint_shape_problems(checkpoint)
            add("checkpoint_structure", "PASS" if not cp_problems else "FAIL",
                "; ".join(cp_problems[:5]) if cp_problems else None)
            if not cp_problems:
                ref_ok = (
                    handoff.get("checkpoint_id") == checkpoint.get("checkpoint_id")
                    and handoff.get("checkpoint_digest") == checkpoint.get("digest")
                )
                add("checkpoint_reference", "PASS" if ref_ok else "FAIL",
                    None if ref_ok else "handoff checkpoint id/digest mismatch")
                revisions_ok = (
                    handoff.get("revisions_digest") == checkpoint.get("revisions_digest")
                    and _canonical_json(handoff.get("revisions")) == _canonical_json(checkpoint.get("revisions"))
                )
                add("revisions_preserved", "PASS" if revisions_ok else "FAIL",
                    None if revisions_ok else "handoff revisions differ from checkpoint")
                gate_ok = _canonical_json(handoff.get("acceptance_gate")) == _canonical_json(checkpoint.get("acceptance_gate"))
                add("acceptance_gate_preserved", "PASS" if gate_ok else "FAIL",
                    None if gate_ok else "handoff may not alter acceptance gate")
        if repo is not None:
            base_sha = str(handoff.get("base_sha"))
            if not _commit_exists(repo, base_sha):
                add("pinned_git_sources", "FAIL", f"base_sha {base_sha} not present in repository")
            else:
                ref_issues = _verify_revision_refs(handoff.get("revisions") or {}, repo, base_sha)
                add("pinned_git_sources", "PASS" if not ref_issues else "FAIL",
                    "; ".join(ref_issues[:5]) if ref_issues else f"verified against {base_sha}")
        else:
            add("pinned_git_sources", "NOT_RUN", "repo not supplied to validator")
    receipt = {
        "schema": VALIDATION_RECEIPT_SCHEMA,
        "kind": "handoff",
        "target_id": handoff.get("handoff_id") if isinstance(handoff, Mapping) else None,
        "base_sha": handoff.get("base_sha") if isinstance(handoff, Mapping) else None,
        "status": "PASS" if not issues else "FAIL",
        "checks": checks,
        "issues": issues,
    }
    return _seal(receipt)


# --- Git delta classification -------------------------------------------------

IMPACT = {
    "openapi": {
        "invalidates": ["contract_revisions.openapi", "canon_refs"],
        "checks": ["consumer_compatibility_check"],
        "scope": "contract_consumers",
    },
    "event_contracts": {
        "invalidates": ["contract_revisions.events", "canon_refs"],
        "checks": ["consumer_compatibility_check"],
        "scope": "contract_consumers",
    },
    "sql": {
        "invalidates": ["sql_schema_revision"],
        "checks": ["sql_dependency_check"],
        "scope": "sql_dependents",
    },
    "domain_invariants": {
        "invalidates": ["canon_refs", "acceptance_criteria"],
        "checks": ["domain_invariant_check"],
        "scope": "domain_dependents",
    },
    "architecture_rules": {
        "invalidates": ["architecture_profile_revision", "canon_refs"],
        "checks": ["architecture_dependency_check"],
        "scope": "all_agents",
    },
    "agents_standard": {
        "invalidates": ["project_standard", "canon_refs"],
        "checks": ["context_reload"],
        "scope": "all_agents",
    },
    "yaml_canon": {
        "invalidates": ["canon_refs", "project_standard"],
        "checks": ["context_reload"],
        "scope": "all_agents",
    },
    "coverage_policy": {
        "invalidates": ["coverage_policy_revision"],
        "checks": ["coverage_policy_reload"],
        "scope": "all_agents",
    },
    "contracts": {
        "invalidates": ["contract_revisions", "canon_refs"],
        "checks": ["contract_compatibility_check"],
        "scope": "all_agents",
    },
    "prompt_registry": {
        "invalidates": ["prompt_bundle"],
        "checks": ["prompt_bundle_reload"],
        "scope": "all_agents",
    },
    "acceptance_tests": {
        "invalidates": ["acceptance_criteria", "required_tests"],
        "checks": ["acceptance_recheck"],
        "scope": "all_agents",
    },
    "canon_docs": {
        "invalidates": ["canon_refs"],
        "checks": ["context_reload"],
        "scope": "all_agents",
    },
    "wiki_context": {
        "invalidates": ["alpha_wiki_context"],
        "checks": ["wiki_context_refresh"],
        "scope": "none",
    },
}
RELEVANT_CATEGORIES = tuple(IMPACT)
GLOBAL_CATEGORIES = frozenset(
    {"architecture_rules", "agents_standard", "yaml_canon", "coverage_policy",
     "contracts", "prompt_registry", "acceptance_tests", "canon_docs"}
)
SCOPE_PRIORITY = ("all_agents", "contract_consumers", "sql_dependents", "domain_dependents", "none")


def classify_path(path: str) -> tuple[str, ...]:
    """Classify one repository-relative changed path into context categories."""
    lower = path.replace("\\", "/").lower()
    base = lower.rsplit("/", 1)[-1]
    parts = lower.split("/")
    categories: set[str] = set()
    if base == "agents.md":
        categories.add("agents_standard")
    if lower.endswith((".yaml", ".yml")):
        categories.add("yaml_canon")
    if lower == "references/prompts/registry.json" or lower.startswith("references/prompts/"):
        categories.add("prompt_registry")
    if "openapi" in lower or "swagger" in base or lower.startswith("openapi/"):
        if lower.endswith((".json", ".yaml", ".yml")):
            categories.add("openapi")
    if ("asyncapi" in lower or "/events/" in lower or lower.startswith("events/")
            or re.search(r"(^|[/_.-])events?([/_.-]|$)", lower)
            or base.endswith(".event.json") or base.startswith("event.")):
        if lower.endswith((".json", ".yaml", ".yml")):
            categories.add("event_contracts")
    if lower.endswith(".sql") or "/migrations/" in lower or "migration" in base:
        categories.add("sql")
    if any(part in {"domain", "domains", "invariants"} for part in parts) or "invariant" in lower:
        categories.add("domain_invariants")
    if (lower.startswith(("architecture/", "docs/architecture/"))
            or "architecture" in base
            or base in {"module-boundaries.json", "dependency-baseline.json"}):
        categories.add("architecture_rules")
    if (base.startswith("coverage-policy") or "coverage_policy" in lower
            or "coverage-policy" in lower or lower.startswith("coverage/")
            or base in {"codecov.yml", "codecov.yaml", ".codecov.yml"}
            or lower.startswith(".github/codecov")
            or (base == "pyproject.toml")):
        categories.add("coverage_policy")
    if lower.startswith("contracts/") or base.endswith(".schema.json"):
        categories.add("contracts")
    if (lower.startswith(("tests/", "test/")) or "/tests/" in lower or "/test/" in lower
            or base.startswith("test_") or base.endswith(("_test.py", "_test.ts", "_test.js"))
            or "acceptance" in lower):
        categories.add("acceptance_tests")
    if lower.startswith(("wiki/", "raw/")) or "/wiki/" in lower:
        categories.add("wiki_context")
    if lower.startswith("docs/") and base.endswith(".md"):
        categories.add("canon_docs")
    if not categories:
        categories.add("other")
    return tuple(sorted(categories))


def _validate_sha(repo: Path | str, sha: str, label: str) -> str:
    if not isinstance(sha, str) or not SHA40_RE.fullmatch(sha):
        raise ContextContinuityError(f"{label} must be a 40-hex commit SHA")
    if not _commit_exists(repo, sha):
        raise ContextContinuityError(f"{label} {sha} not present in repository")
    return sha


def detect_delta(repo: Path | str, old_sha: str, new_sha: str) -> dict[str, Any]:
    """Classify relevant Git changes between two exact commits and invalidate context."""
    repo_path = Path(repo).expanduser()
    if not repo_path.exists():
        raise ContextContinuityError(f"repository path does not exist: {repo}")
    old = _validate_sha(repo_path, old_sha, "old_sha")
    new = _validate_sha(repo_path, new_sha, "new_sha")
    changes: list[dict[str, Any]] = []
    if old != new:
        code, out, err = _git(repo_path, ["diff", "--name-status", "--no-renames", old, new])
        if code != 0:
            raise ContextContinuityError(f"git diff failed: {err[:300]}")
        for line in out.splitlines():
            if not line.strip():
                continue
            status, _, path = line.partition("\t")
            if not path:
                parts = line.split(None, 1)
                if len(parts) != 2:
                    continue
                status, path = parts
            cats = classify_path(path)
            changes.append({
                "path": path,
                "status": status[:1] or "M",
                "categories": list(cats),
            })
    changes.sort(key=lambda item: (item["path"], item["status"]))
    category_paths: dict[str, list[str]] = {}
    for change in changes:
        for category in change["categories"]:
            category_paths.setdefault(category, []).append(change["path"])
    relevant = sorted(cat for cat in category_paths if cat in IMPACT)
    invalidates: set[str] = set()
    required_checks: set[str] = set()
    scopes: list[str] = []
    for category in relevant:
        impact = IMPACT[category]
        invalidates.update(impact["invalidates"])
        required_checks.update(impact["checks"])
        scopes.append(impact["scope"])
    scope = next((item for item in SCOPE_PRIORITY if item in scopes), "none")
    requires_reconciliation = bool(relevant)
    body = {
        "schema": DELTA_SCHEMA,
        "repo": _repo_label(repo_path),
        "old_sha": old,
        "new_sha": new,
        "status": "STALE" if requires_reconciliation else "CURRENT",
        "changes": changes,
        "categories": relevant,
        "category_paths": {key: sorted(value) for key, value in sorted(category_paths.items())},
        "invalidates": sorted(invalidates),
        "required_checks": sorted(required_checks),
        "requires_reconciliation": requires_reconciliation,
        "affected_scope": scope,
    }
    return _seal(body)


# --- Revision comparison / resume --------------------------------------------

_COMPONENT_IMPACT = {
    "contract_revisions": {
        "invalidates": ["contract_revisions", "canon_refs"],
        "checks": ["consumer_compatibility_check"],
    },
    "sql_schema_revision": {
        "invalidates": ["sql_schema_revision"],
        "checks": ["sql_dependency_check"],
    },
    "architecture_profile_revision": {
        "invalidates": ["architecture_profile_revision", "canon_refs"],
        "checks": ["architecture_dependency_check"],
    },
    "coverage_policy_revision": {
        "invalidates": ["coverage_policy_revision"],
        "checks": ["coverage_policy_reload"],
    },
    "prompt_bundle": {
        "invalidates": ["prompt_bundle"],
        "checks": ["prompt_bundle_reload"],
    },
    "project_standard": {
        "invalidates": ["project_standard", "canon_refs"],
        "checks": ["context_reload"],
    },
    "canon_refs": {
        "invalidates": ["canon_refs"],
        "checks": ["context_reload"],
    },
    "acceptance_criteria": {
        "invalidates": ["acceptance_criteria", "required_tests"],
        "checks": ["acceptance_recheck"],
    },
    "authorization": {
        "invalidates": ["authorization"],
        "checks": ["authorization_recheck"],
    },
}


def _revision_category_for_path(path: str | None, fallback: str) -> str:
    if isinstance(path, str) and path:
        cats = [cat for cat in classify_path(path) if cat in IMPACT and cat != "other"]
        if cats:
            for preferred in ("openapi", "event_contracts", "sql", "architecture_rules",
                              "coverage_policy", "prompt_registry", "agents_standard",
                              "yaml_canon", "acceptance_tests", "domain_invariants",
                              "contracts", "canon_docs", "wiki_context"):
                if preferred in cats:
                    return preferred
    return fallback


def _comparable_ref(ref: Any) -> Any:
    if not isinstance(ref, Mapping):
        return None
    return {
        "id": ref.get("id"),
        "kind": ref.get("kind"),
        "path": ref.get("path"),
        "sha256": ref.get("sha256"),
        "version": ref.get("version"),
        "status": ref.get("status"),
    }


def _comparable_refs(refs: Any) -> list[Any]:
    items = [_comparable_ref(ref) for ref in (refs or []) if isinstance(ref, Mapping)]
    return sorted(items, key=lambda item: (
        str(item.get("path") or ""), str(item.get("id") or ""),
        str(item.get("sha256") or "")))


def _comparable_block(block: Any, *, contract: bool = False) -> Any:
    if not isinstance(block, Mapping):
        return None
    if contract:
        return {
            "status": block.get("status"),
            "revision": block.get("revision"),
            "openapi": _comparable_refs(block.get("openapi")),
            "events": _comparable_refs(block.get("events")),
        }
    return {
        "status": block.get("status"),
        "revision": block.get("revision"),
        "files": _comparable_refs(block.get("files")),
    }


def _comparable_prompt_bundle(bundle: Any) -> Any:
    if not isinstance(bundle, Mapping):
        return None
    return {
        "status": bundle.get("status"),
        "stage": bundle.get("stage"),
        "version": bundle.get("version"),
        "registry": _comparable_ref(bundle.get("registry")),
        "primary": _comparable_ref(bundle.get("primary")),
        "supports": _comparable_refs(bundle.get("supports")),
    }


def _comparable_revisions(revisions: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "prompt_stage": revisions.get("prompt_stage"),
        "prompt_bundle": _comparable_prompt_bundle(revisions.get("prompt_bundle")),
        "project_standard": _comparable_block(revisions.get("project_standard")),
        "project_profile": revisions.get("project_profile"),
        "canon_refs": _comparable_refs(revisions.get("canon_refs")),
        "contract_revisions": _comparable_block(revisions.get("contract_revisions"), contract=True),
        "sql_schema_revision": _comparable_block(revisions.get("sql_schema_revision")),
        "architecture_profile_revision": _comparable_block(revisions.get("architecture_profile_revision")),
        "coverage_policy_revision": _comparable_block(revisions.get("coverage_policy_revision")),
        "required_tests": revisions.get("required_tests"),
        "acceptance_criteria": revisions.get("acceptance_criteria"),
        "acceptance_criteria_status": revisions.get("acceptance_criteria_status"),
        "authorization": revisions.get("authorization"),
        "unresolved_governance_violations": revisions.get("unresolved_governance_violations"),
    }


def _revision_changes(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[dict[str, Any]]:
    old_cmp = _comparable_revisions(old)
    new_cmp = _comparable_revisions(new)
    changes: list[dict[str, Any]] = []
    for component, impact in _COMPONENT_IMPACT.items():
        # Special-case acceptance criteria/tests as one combined component.
        if component == "acceptance_criteria":
            old_value = {
                "acceptance_criteria": old_cmp.get("acceptance_criteria"),
                "required_tests": old_cmp.get("required_tests"),
            }
            new_value = {
                "acceptance_criteria": new_cmp.get("acceptance_criteria"),
                "required_tests": new_cmp.get("required_tests"),
            }
        else:
            old_value = old_cmp.get(component)
            new_value = new_cmp.get(component)
        if _canonical_json(old_value) == _canonical_json(new_value):
            continue
        categories: set[str] = set()
        if component == "contract_revisions":
            old_c = old_value if isinstance(old_value, Mapping) else {}
            new_c = new_value if isinstance(new_value, Mapping) else {}
            if _canonical_json(old_c.get("openapi")) != _canonical_json(new_c.get("openapi")):
                categories.add("openapi")
            if _canonical_json(old_c.get("events")) != _canonical_json(new_c.get("events")):
                categories.add("event_contracts")
            if not categories:
                categories.add("contracts")
        elif component in {"sql_schema_revision", "architecture_profile_revision",
                           "coverage_policy_revision", "project_standard", "prompt_bundle"}:
            fallback = {
                "sql_schema_revision": "sql",
                "architecture_profile_revision": "architecture_rules",
                "coverage_policy_revision": "coverage_policy",
                "project_standard": "agents_standard",
                "prompt_bundle": "prompt_registry",
            }[component]
            component_refs = _revision_refs({component: old.get(component)}) + _revision_refs(
                {component: new.get(component)})
            old_refs = {ref.get("path"): ref.get("sha256") for ref in _revision_refs(
                {component: old.get(component)}) if isinstance(ref, Mapping)}
            new_refs = {ref.get("path"): ref.get("sha256") for ref in _revision_refs(
                {component: new.get(component)}) if isinstance(ref, Mapping)}
            for path in set(old_refs) | set(new_refs):
                if old_refs.get(path) != new_refs.get(path):
                    categories.add(_revision_category_for_path(path, fallback))
            if not categories:
                for ref in component_refs:
                    categories.add(_revision_category_for_path(ref.get("path"), fallback))
            if not categories:
                categories.add(fallback)
        elif component == "canon_refs":
            old_by = {(ref.get("path"), ref.get("kind")): ref.get("sha256") for ref in (old_value or [])}
            new_by = {(ref.get("path"), ref.get("kind")): ref.get("sha256") for ref in (new_value or [])}
            for key in set(old_by) | set(new_by):
                if old_by.get(key) != new_by.get(key):
                    categories.add(_revision_category_for_path(key[0], "canon_docs"))
            if not categories:
                categories.add("canon_docs")
        elif component == "authorization":
            categories.update(())  # authorization change invalidates auth; no canon category
        else:
            categories.add("acceptance_tests")
        invalidates = set(impact["invalidates"])
        if component == "contract_revisions":
            old_c = old_value if isinstance(old_value, Mapping) else {}
            new_c = new_value if isinstance(new_value, Mapping) else {}
            if "openapi" in categories:
                invalidates.add("contract_revisions.openapi")
            if "event_contracts" in categories:
                invalidates.add("contract_revisions.events")
        changes.append({
            "component": component,
            "categories": sorted(categories),
            "invalidates": sorted(invalidates),
            "required_checks": list(impact["checks"]),
        })
    return changes


def _gate_copy(gate: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "required": bool(gate.get("required")),
        "status": gate.get("status"),
        "criteria": list(gate.get("criteria") or []),
        "evidence_refs": list(gate.get("evidence_refs") or []),
        "accepted_by": gate.get("accepted_by"),
        "accepted_sha": gate.get("accepted_sha"),
    }


def record_acceptance(checkpoint: Mapping[str, Any], *, accepted_by: str,
                      evidence_refs: Iterable[str], git_sha: str) -> dict[str, Any]:
    """Record explicit acceptance evidence on a checkpoint (never via resume)."""
    problems = _checkpoint_shape_problems(checkpoint)
    if problems:
        raise ContextContinuityError("invalid checkpoint: " + "; ".join(problems[:5]))
    gate = _gate_copy(checkpoint["acceptance_gate"])
    if gate["status"] == "NOT_REQUIRED" or not gate["required"]:
        raise ContextContinuityError("checkpoint has no required acceptance gate")
    approver = _single_line(accepted_by, 200)
    refs = [_single_line(ref, 300) for ref in evidence_refs if str(ref).strip()]
    if not approver or not refs:
        raise ContextContinuityError("accepted_by and evidence_refs are required to record acceptance")
    if not isinstance(git_sha, str) or not SHA40_RE.fullmatch(git_sha):
        raise ContextContinuityError("git_sha must be exact 40-hex candidate SHA")
    expected_sha = checkpoint.get("candidate_sha") or checkpoint.get("base_sha")
    if git_sha != expected_sha:
        raise ContextContinuityError(
            f"acceptance git_sha {git_sha} does not match checkpoint candidate/base {expected_sha}")
    updated_gate = {
        **gate,
        "status": "PASSED",
        "evidence_refs": refs,
        "accepted_by": approver,
        "accepted_sha": git_sha,
    }
    body = {key: value for key, value in checkpoint.items() if key != "digest"}
    body["acceptance_gate"] = updated_gate
    body["checkpoint_id"] = ""
    body["checkpoint_id"] = "cp-" + _sha256_text(_canonical_json(body))[:16]
    return _seal(body)


def _extract_source(source: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(source, Mapping):
        raise ContextContinuityError("source must be a checkpoint or handoff object")
    schema = source.get("schema")
    if schema == CHECKPOINT_SCHEMA:
        return {
            "kind": "checkpoint",
            "schema": schema,
            "id": source.get("checkpoint_id"),
            "digest": source.get("digest"),
            "revisions": source.get("revisions"),
            "revisions_digest": source.get("revisions_digest"),
            "gate": source.get("acceptance_gate"),
            "base_sha": source.get("base_sha"),
            "candidate_sha": source.get("candidate_sha"),
            "repo": source.get("repo"),
            "agent_id": source.get("agent_id"),
            "role_id": source.get("role_id"),
            "team_id": source.get("team_id"),
            "task_id": source.get("task_id"),
            "run_id": source.get("run_id"),
            "session_id": source.get("session_id"),
            "parent_session_id": source.get("parent_session_id"),
            "binding_id": source.get("binding_id"),
            "binding_digest": source.get("binding_digest"),
            "checkpoint_id": source.get("checkpoint_id"),
            "handoff_id": None,
            "violations": source.get("unresolved_governance_violations") or [],
        }
    if schema == HANDOFF_SCHEMA:
        return {
            "kind": "handoff",
            "schema": schema,
            "id": source.get("handoff_id"),
            "digest": source.get("digest"),
            "revisions": source.get("revisions"),
            "revisions_digest": source.get("revisions_digest"),
            "gate": source.get("acceptance_gate"),
            "base_sha": source.get("base_sha"),
            "candidate_sha": source.get("candidate_sha"),
            "repo": source.get("repo"),
            "agent_id": source.get("agent_id"),
            "role_id": source.get("role_id"),
            "team_id": source.get("team_id"),
            "task_id": source.get("task_id"),
            "run_id": source.get("run_id"),
            "session_id": source.get("session_id"),
            "parent_session_id": source.get("parent_session_id"),
            "binding_id": source.get("binding_id"),
            "binding_digest": source.get("binding_digest"),
            "checkpoint_id": source.get("checkpoint_id"),
            "handoff_id": source.get("handoff_id"),
            "violations": source.get("unresolved_governance_violations") or [],
        }
    raise ContextContinuityError("source must be a context checkpoint or handoff object")


def _source_shape_problems(source: Mapping[str, Any]) -> list[str]:
    schema = source.get("schema")
    if schema == CHECKPOINT_SCHEMA:
        return _checkpoint_shape_problems(source)
    if schema == HANDOFF_SCHEMA:
        return _handoff_shape_problems(source)
    return ["source schema must be context-checkpoint/1 or context-handoff/1"]


def _resume_receipt(body: Mapping[str, Any]) -> dict[str, Any]:
    return _seal(body)


def resume(source: Mapping[str, Any], *, repo: Path | str | None = None,
           head_sha: str | None = None, binding: Mapping[str, Any] | None = None,
           intent: str = "continue", compaction: bool = False,
           new_session_id: str | None = None,
           reconciliation: Mapping[str, Any] | None = None,
           acceptance_override: Any = None) -> dict[str, Any]:
    """Validate/resume context across compaction with delta/reconciliation gates."""
    try:
        src = _extract_source(source)
    except ContextContinuityError as exc:
        return _resume_receipt({
            "schema": RESUME_SCHEMA,
            "status": "FAIL",
            "decision": "BLOCK",
            "blocked": True,
            "context_status": "UNKNOWN",
            "reason_code": "INVALID_SOURCE",
            "issues": [str(exc)],
            "source": None,
            "repo": None,
            "target_sha": None,
            "intent": _single_line(intent, 40) or "continue",
            "categories": [],
            "invalidated": [],
            "required_checks": [],
            "reconciliation_required": False,
            "reconciled": False,
            "effective_revisions": None,
            "effective_revisions_digest": None,
            "acceptance_gate": None,
            "blockers": [],
            "checks": [],
        })
    intent = _single_line(intent, 40) or "continue"
    issues: list[str] = []
    seal_problems = _seal_problems(source, src["kind"])
    shape_problems = _source_shape_problems(source)
    if seal_problems or shape_problems:
        return _resume_receipt({
            "schema": RESUME_SCHEMA,
            "status": "FAIL",
            "decision": "BLOCK",
            "blocked": True,
            "context_status": "UNKNOWN",
            "reason_code": "INVALID_SOURCE",
            "issues": [*seal_problems, *shape_problems][:20],
            "source": {"kind": src["kind"], "id": src["id"], "digest": src["digest"], "schema": src["schema"]},
            "repo": _single_line(src["repo"], 400),
            "target_sha": None,
            "intent": intent,
            "categories": [],
            "invalidated": [],
            "required_checks": [],
            "reconciliation_required": False,
            "reconciled": False,
            "effective_revisions": None,
            "effective_revisions_digest": None,
            "acceptance_gate": None,
            "blockers": [],
            "checks": [],
        })
    revisions = src["revisions"]
    gate_before = _gate_copy(src["gate"])
    previous_session = src["session_id"]
    current_session = _single_line(new_session_id, 200) if new_session_id else previous_session
    compaction_requested = bool(compaction) or (new_session_id is not None and new_session_id != previous_session)

    target_sha: str | None = None
    if head_sha is not None:
        if not isinstance(head_sha, str) or not SHA40_RE.fullmatch(head_sha):
            issues.append("head_sha must be 40-hex")
        else:
            target_sha = head_sha
    if binding is not None:
        binding_problems = _binding_shape_problems(binding)
        if binding_problems:
            issues.extend(f"binding: {problem}" for problem in binding_problems[:10])
        else:
            binding_target = binding.get("candidate_sha") or binding.get("base_sha")
            if target_sha is None:
                target_sha = binding_target
            elif target_sha not in {binding_target, binding.get("base_sha")}:
                issues.append(
                    f"binding does not pin target SHA {target_sha} (base={binding.get('base_sha')}, "
                    f"candidate={binding.get('candidate_sha')})")
    if target_sha is None and repo is not None:
        repo_path_tmp = Path(repo).expanduser()
        if repo_path_tmp.exists():
            target_sha = _resolve_head(repo_path_tmp)
    if target_sha is None:
        target_sha = src["candidate_sha"] or src["base_sha"]
    if not isinstance(target_sha, str) or not SHA40_RE.fullmatch(target_sha):
        issues.append("cannot determine target SHA (provide head_sha or repo/binding)")

    delta: dict[str, Any] | None = None
    revision_changes: list[dict[str, Any]] = []
    categories: set[str] = set()
    invalidated: set[str] = set()
    required_checks: set[str] = set()
    repo_used: Path | None = None
    if repo is not None:
        candidate_repo = Path(repo).expanduser()
        if candidate_repo.exists():
            repo_used = candidate_repo
        else:
            issues.append(f"repository path does not exist: {repo}")

    if target_sha and SHA40_RE.fullmatch(target_sha):
        if repo_used is not None:
            if not _commit_exists(repo_used, target_sha):
                issues.append(f"target SHA {target_sha} not present in repository")
            elif not _commit_exists(repo_used, str(src["base_sha"])):
                issues.append(f"checkpoint base SHA {src['base_sha']} not present in repository")
            elif target_sha != src["base_sha"]:
                try:
                    delta = detect_delta(repo_used, str(src["base_sha"]), target_sha)
                except ContextContinuityError as exc:
                    issues.append(f"delta detection failed: {exc}")
                if delta is not None:
                    categories.update(delta["categories"])
                    invalidated.update(delta["invalidates"])
                    required_checks.update(delta["required_checks"])
        if isinstance(binding, Mapping) and not _binding_shape_problems(binding):
            new_revisions = snapshot_revisions(binding)
            revision_changes = _revision_changes(revisions, new_revisions)
            for change in revision_changes:
                categories.update(change["categories"])
                invalidated.update(change["invalidates"])
                required_checks.update(change["required_checks"])
            # Also run repo delta from source base to binding target if available.
            if repo_used is not None:
                binding_target = binding.get("candidate_sha") or binding.get("base_sha")
                if (isinstance(binding_target, str) and SHA40_RE.fullmatch(binding_target)
                        and binding_target not in {src["base_sha"], target_sha}
                        and _commit_exists(repo_used, str(binding_target))):
                    try:
                        extra_delta = detect_delta(repo_used, str(src["base_sha"]), binding_target)
                        categories.update(extra_delta["categories"])
                        invalidated.update(extra_delta["invalidates"])
                        required_checks.update(extra_delta["required_checks"])
                    except ContextContinuityError:
                        pass

    stale = bool(categories or invalidated or revision_changes)
    reconciled = False
    reconciliation_checked = False
    reconciliation_issues: list[str] = []
    effective_revisions = revisions
    effective_revisions_digest = src["revisions_digest"]
    if reconciliation is not None:
        reconciliation_checked = True
        rec = reconciliation
        rec_problems = _seal_problems(rec, "reconciliation")
        if isinstance(rec, Mapping):
            if rec.get("schema") != RECONCILIATION_SCHEMA:
                rec_problems.append(f"reconciliation schema must be {RECONCILIATION_SCHEMA}")
            if rec.get("status") != "RECONCILED":
                rec_problems.append("reconciliation status must be RECONCILED")
            if rec.get("source_kind") != src["kind"] or rec.get("source_id") != src["id"] \
                    or rec.get("source_digest") != src["digest"]:
                rec_problems.append("reconciliation does not reference this checkpoint/handoff")
            if not isinstance(binding, Mapping) or _binding_shape_problems(binding):
                rec_problems.append("reconciliation requires a valid new binding")
            else:
                if rec.get("new_binding_id") != binding.get("binding_id"):
                    rec_problems.append("reconciliation binding_id mismatch")
                new_digest = _sha256_text(_canonical_json(binding))
                if rec.get("new_binding_digest") != new_digest:
                    rec_problems.append("reconciliation binding_digest mismatch")
                new_revisions = snapshot_revisions(binding)
                if rec.get("new_revisions_digest") != _revisions_digest(new_revisions):
                    rec_problems.append("reconciliation revisions mismatch")
                binding_target = binding.get("candidate_sha") or binding.get("base_sha")
                if target_sha and binding_target not in {target_sha, binding.get("base_sha")}:
                    rec_problems.append("reconciliation binding does not pin target SHA")
        else:
            rec_problems.append("reconciliation must be an object")
        if rec_problems:
            reconciliation_issues.extend(rec_problems)
        else:
            effective_revisions = snapshot_revisions(binding)
            effective_revisions_digest = _revisions_digest(effective_revisions)
            reconciled = True
            stale = False

    blockers: list[dict[str, str]] = []
    # Acceptance gate checks: session restart/compaction can never pass a pending gate.
    override_status: str | None = None
    if acceptance_override is not None:
        if isinstance(acceptance_override, Mapping):
            override_status = str(acceptance_override.get("status") or "").upper()
        else:
            override_status = str(acceptance_override).strip().upper()
        alias = {"PASS": "PASSED", "PASSED": "PASSED", "ACCEPT": "PASSED",
                 "ACCEPTED": "PASSED", "APPROVE": "PASSED", "APPROVED": "PASSED",
                 "FAIL": "FAILED", "FAILED": "FAILED", "PENDING": "PENDING"}
        override_status = alias.get(override_status, override_status)
    bypass_attempt = bool(override_status and override_status != gate_before["status"])
    if compaction_requested and override_status == "PASSED" and gate_before["status"] != "PASSED":
        bypass_attempt = True
    if bypass_attempt:
        blockers.append({
            "code": "ACCEPTANCE_GATE_BYPASS_BLOCKED",
            "detail": "session restart/compaction or resume may not change the acceptance gate "
                      "status; record acceptance explicitly with evidence and exact SHA",
        })
    accepting_intent = intent in {"accept", "complete", "close", "integrate"}
    if gate_before["required"] and gate_before["status"] != "PASSED":
        if intent in {"accept", "complete", "close"}:
            blockers.append({
                "code": "ACCEPTANCE_GATE_PENDING",
                "detail": "acceptance gate is pending; restart/compaction does not satisfy it",
            })
    if gate_before["status"] == "PASSED" and gate_before.get("accepted_sha"):
        if accepting_intent and gate_before["accepted_sha"] != target_sha:
            blockers.append({
                "code": "ACCEPTANCE_GATE_STALE_SHA",
                "detail": f"acceptance was recorded for {gate_before['accepted_sha']}, "
                          f"not target {target_sha}",
            })
    if gate_before["required"] and gate_before["status"] != "PASSED" and intent == "integrate":
        blockers.append({
            "code": "ACCEPTANCE_GATE_PENDING",
            "detail": "integration cannot bypass a pending acceptance gate",
        })
    if stale and not reconciled:
        if intent in {"write", "integrate", "accept", "complete", "close", "deliver"}:
            blockers.append({
                "code": "RECONCILIATION_REQUIRED",
                "detail": "context is stale against current canon; reconcile before writes/integration",
            })
    if reconciliation_issues:
        blockers.append({
            "code": "RECONCILIATION_INVALID",
            "detail": "; ".join(reconciliation_issues[:5]),
        })
    if issues:
        blockers.append({
            "code": "RESUME_INPUT_INVALID",
            "detail": "; ".join(issues[:5]),
        })

    checks: list[dict[str, Any]] = []
    checks.append({
        "id": "source_digest",
        "status": "PASS",
        "detail": f"{src['kind']} {src['id']} digest verified",
    })
    checks.append({
        "id": "revision_continuity",
        "status": "PASS" if not stale or reconciled else "FAIL",
        "detail": "revisions match current canon" if not stale else (
            "reconciled with new binding" if reconciled else
            "context stale: " + ", ".join(sorted(invalidated)[:10])),
    })
    checks.append({
        "id": "acceptance_gate",
        "status": "FAIL" if any(b["code"].startswith("ACCEPTANCE_") for b in blockers) else "PASS",
        "detail": f"gate={gate_before['status']} accepted_sha={gate_before.get('accepted_sha')}",
    })
    checks.append({
        "id": "compaction_session",
        "status": "PASS",
        "detail": f"previous={previous_session} current={current_session} compaction={compaction_requested}",
    })

    if any(blocker["code"] == "RESUME_INPUT_INVALID" for blocker in blockers):
        context_status = "STALE" if stale else ("CURRENT" if not issues else "UNKNOWN")
    elif stale:
        context_status = "STALE"
    else:
        context_status = "CURRENT"

    if any(blocker["code"] == "RESUME_INPUT_INVALID" for blocker in blockers):
        status = "FAIL"
        decision = "BLOCK"
    elif blockers:
        status = "BLOCKED"
        decision = "BLOCK"
    elif stale:
        status = "RECONCILE_REQUIRED"
        decision = "RECONCILE"
    else:
        status = "PASS"
        decision = "RESUME"

    reason_code = blockers[0]["code"] if blockers else (
        "RECONCILE_REQUIRED" if stale else "RESUME_OK")
    delta_summary = None
    if delta is not None:
        delta_summary = {
            "old_sha": delta["old_sha"],
            "new_sha": delta["new_sha"],
            "status": delta["status"],
            "categories": delta["categories"],
            "invalidates": delta["invalidates"],
            "required_checks": delta["required_checks"],
            "requires_reconciliation": delta["requires_reconciliation"],
            "affected_scope": delta["affected_scope"],
            "changes_count": len(delta["changes"]),
            "digest": delta["digest"],
        }
    body: dict[str, Any] = {
        "schema": RESUME_SCHEMA,
        "status": status,
        "decision": decision,
        "blocked": bool(blockers),
        "context_status": context_status,
        "reason_code": reason_code,
        "issues": issues,
        "blockers": blockers,
        "checks": checks,
        "source": {
            "kind": src["kind"],
            "id": src["id"],
            "digest": src["digest"],
            "schema": src["schema"],
            "checkpoint_id": src["checkpoint_id"],
            "handoff_id": src["handoff_id"],
        },
        "identity": {
            "agent_id": src["agent_id"],
            "role_id": src["role_id"],
            "team_id": src["team_id"],
            "task_id": src["task_id"],
            "run_id": src["run_id"],
            "session_id": src["session_id"],
            "parent_session_id": src["parent_session_id"],
            "effective_session_id": current_session,
            "compaction": compaction_requested,
        },
        "repo": _single_line(src["repo"], 400),
        "base_sha": src["base_sha"],
        "candidate_sha": src["candidate_sha"],
        "target_sha": target_sha,
        "intent": intent,
        "categories": sorted(categories),
        "invalidated": sorted(invalidated),
        "required_checks": sorted(required_checks),
        "revision_changes": revision_changes,
        "delta": delta_summary,
        "reconciliation_required": bool(stale and not reconciled),
        "reconciled": reconciled,
        "reconciliation_checked": reconciliation_checked,
        "effective_revisions": effective_revisions,
        "effective_revisions_digest": effective_revisions_digest,
        "preserved_revisions_digest": src["revisions_digest"],
        "acceptance_gate": gate_before,
        "acceptance_gate_effective_status": gate_before["status"],
        "bypass_attempt": bypass_attempt,
        "compaction": compaction_requested,
        "binding_id": binding.get("binding_id") if isinstance(binding, Mapping) else None,
        "binding_digest": _sha256_text(_canonical_json(binding)) if isinstance(binding, Mapping) else None,
        "unresolved_governance_violations": src["violations"],
    }
    return _resume_receipt(body)


def reconcile(source: Mapping[str, Any], new_binding: Mapping[str, Any], *,
              repo: Path | str | None = None, head_sha: str | None = None) -> dict[str, Any]:
    """Explicitly reconcile context to a new binding pinned at the new target SHA."""
    checks: list[dict[str, Any]] = []
    issues: list[str] = []

    def add(check_id: str, status: str, detail: str | None = None) -> None:
        checks.append({"id": check_id, "status": status, "detail": _single_line(detail, 500) if detail else None})
        if status == "FAIL":
            issues.append(f"{check_id}: {detail}" if detail else check_id)

    try:
        src = _extract_source(source)
    except ContextContinuityError as exc:
        raise ContextContinuityError(str(exc)) from exc
    seal_problems = _seal_problems(source, src["kind"]) + _source_shape_problems(source)
    add("source_valid", "PASS" if not seal_problems else "FAIL",
        "; ".join(seal_problems[:5]) if seal_problems else None)
    binding_problems = _binding_shape_problems(new_binding)
    add("binding_valid", "PASS" if not binding_problems else "FAIL",
        "; ".join(binding_problems[:5]) if binding_problems else None)
    target_sha = head_sha
    if target_sha is None and isinstance(new_binding, Mapping):
        target_sha = new_binding.get("candidate_sha") or new_binding.get("base_sha")
    if target_sha is not None and (not isinstance(target_sha, str) or not SHA40_RE.fullmatch(target_sha)):
        add("target_sha", "FAIL", "target SHA must be 40-hex")
    else:
        add("target_sha", "PASS" if target_sha else "UNKNOWN", target_sha)
    if not binding_problems and isinstance(new_binding, Mapping):
        binding_target = new_binding.get("candidate_sha") or new_binding.get("base_sha")
        binding_pinned = (target_sha is None or target_sha in {binding_target, new_binding.get("base_sha")})
        add("binding_pins_target", "PASS" if binding_pinned else "FAIL",
            None if binding_pinned else f"binding {binding_target} does not pin target {target_sha}")
        if repo is not None and not binding_problems:
            validation = validate_binding(new_binding, repo=repo)
            add("binding_git_validation", validation["status"],
                "; ".join(validation.get("issues") or [])[:400] if validation.get("issues") else None)
            if target_sha and _commit_exists(repo, str(target_sha)):
                try:
                    delta = detect_delta(repo, str(src["base_sha"]), str(target_sha))
                    add("delta_detected", "PASS",
                        "categories=" + ",".join(delta["categories"]) if delta["categories"] else "no relevant canon deltas")
                except ContextContinuityError as exc:
                    add("delta_detected", "FAIL", str(exc))
            elif target_sha:
                add("delta_detected", "FAIL", f"target SHA {target_sha} not present in repository")
    is_reconciled = not issues
    receipt = {
        "schema": RECONCILIATION_SCHEMA,
        "status": "RECONCILED" if is_reconciled else "FAIL",
        "source_kind": src["kind"],
        "source_id": src["id"],
        "source_digest": src["digest"],
        "repo": _single_line(src["repo"], 400),
        "previous_base_sha": src["base_sha"],
        "target_sha": target_sha,
        "new_binding_id": new_binding.get("binding_id") if isinstance(new_binding, Mapping) else None,
        "new_binding_digest": _sha256_text(_canonical_json(new_binding)) if isinstance(new_binding, Mapping) else None,
        "previous_revisions_digest": src["revisions_digest"],
        "new_revisions_digest": _revisions_digest(snapshot_revisions(new_binding))
        if isinstance(new_binding, Mapping) and not binding_problems else None,
        "checks": checks,
        "issues": issues,
    }
    return _seal(receipt)


def affected_bindings(delta: Mapping[str, Any], bindings: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Propagate one delta to affected bindings/checkpoints/handoffs deterministically."""
    if not isinstance(delta, Mapping) or delta.get("schema") != DELTA_SCHEMA:
        raise ContextContinuityError("delta must be an alphadev.context-delta/1 object")
    if not isinstance(bindings, Sequence) or isinstance(bindings, (str, bytes)):
        raise ContextContinuityError("bindings must be a list of binding/checkpoint/handoff objects")
    delta_repo = str(delta.get("repo") or "")
    delta_repo_resolved = None
    if delta_repo:
        try:
            delta_repo_resolved = str(Path(delta_repo).expanduser().resolve())
        except (OSError, RuntimeError):
            delta_repo_resolved = delta_repo
    categories = list(delta.get("categories") or [])
    global_change = any(category in GLOBAL_CATEGORIES for category in categories)
    changed_paths: set[str] = set()
    for change in delta.get("changes") or []:
        if isinstance(change, Mapping) and isinstance(change.get("path"), str):
            if any(cat in IMPACT for cat in change.get("categories") or []):
                changed_paths.add(change["path"])
    affected: list[dict[str, Any]] = []
    unaffected = 0
    for item in bindings:
        if not isinstance(item, Mapping):
            unaffected += 1
            continue
        schema = item.get("schema")
        if schema == BINDING_SCHEMA:
            problems = _binding_shape_problems(item)
            if problems:
                unaffected += 1
                continue
            revisions = snapshot_revisions(item)
            repo = item.get("repo")
            identity = {key: item.get(key) for key in (
                "agent_id", "role_id", "team_id", "task_id", "run_id", "session_id")}
            source_kind, source_id, source_digest, binding_id = (
                "binding", item.get("binding_id"), None, item.get("binding_id"))
        elif schema == CHECKPOINT_SCHEMA:
            if _checkpoint_shape_problems(item):
                unaffected += 1
                continue
            revisions = item.get("revisions") or {}
            repo = item.get("repo")
            identity = {key: item.get(key) for key in (
                "agent_id", "role_id", "team_id", "task_id", "run_id", "session_id")}
            source_kind = "checkpoint"
            source_id = item.get("checkpoint_id")
            source_digest = item.get("digest")
            binding_id = item.get("binding_id")
        elif schema == HANDOFF_SCHEMA:
            if _handoff_shape_problems(item):
                unaffected += 1
                continue
            revisions = item.get("revisions") or {}
            repo = item.get("repo")
            identity = {key: item.get(key) for key in (
                "agent_id", "role_id", "team_id", "task_id", "run_id", "session_id")}
            source_kind = "handoff"
            source_id = item.get("handoff_id")
            source_digest = item.get("digest")
            binding_id = item.get("binding_id")
        else:
            unaffected += 1
            continue
        item_repo = str(repo or "")
        if delta_repo and item_repo:
            item_resolved = item_repo
            try:
                item_resolved = str(Path(item_repo).expanduser().resolve())
            except (OSError, RuntimeError):
                item_resolved = item_repo
            if item_resolved != delta_repo_resolved and item_repo != delta_repo:
                unaffected += 1
                continue
        referenced_paths = {
            ref.get("path") for ref in _revision_refs(revisions)
            if isinstance(ref.get("path"), str)
        }
        matched_paths = sorted(referenced_paths & changed_paths)
        reasons: list[str] = []
        if global_change:
            reasons.append("global_canon_change:" + ",".join(
                cat for cat in categories if cat in GLOBAL_CATEGORIES))
        if matched_paths:
            reasons.append("references_changed_path:" + ",".join(matched_paths[:10]))
        if not reasons:
            # SQL/API changes with no explicit path reference: treat all same-repo
            # contexts as potentially affected so dependency checks are not skipped.
            if any(cat in {"openapi", "event_contracts", "sql", "domain_invariants",
                           "contracts"} for cat in categories):
                reasons.append("potential_dependent_for:" + ",".join(
                    cat for cat in categories if cat in {
                        "openapi", "event_contracts", "sql", "domain_invariants", "contracts"}))
        if not reasons:
            unaffected += 1
            continue
        checks = list(delta.get("required_checks") or [])
        # Filter checks to the categories this change actually carries when not global.
        if not global_change and categories:
            relevant_checks: set[str] = set()
            for category in categories:
                if category in IMPACT:
                    relevant_checks.update(IMPACT[category]["checks"])
            checks = [check for check in checks if check in relevant_checks] or checks
        affected.append({
            "agent_id": identity.get("agent_id"),
            "role_id": identity.get("role_id"),
            "team_id": identity.get("team_id"),
            "task_id": identity.get("task_id"),
            "run_id": identity.get("run_id"),
            "session_id": identity.get("session_id"),
            "source_kind": source_kind,
            "source_id": source_id,
            "source_digest": source_digest,
            "binding_id": binding_id,
            "reasons": sorted(reasons),
            "invalidated": list(delta.get("invalidates") or []),
            "required_checks": checks,
            "action": "reconcile_context_before_write_or_integration",
        })
    affected.sort(key=lambda entry: (
        str(entry.get("task_id") or ""), str(entry.get("agent_id") or ""),
        str(entry.get("source_id") or "")))
    agent_ids = sorted({str(entry["agent_id"]) for entry in affected if entry.get("agent_id")})
    receipt = {
        "schema": PROPAGATION_SCHEMA,
        "status": "PROPAGATED" if affected else "NO_AFFECTED_AGENTS",
        "repo": delta.get("repo"),
        "old_sha": delta.get("old_sha"),
        "new_sha": delta.get("new_sha"),
        "delta_digest": delta.get("digest"),
        "categories": categories,
        "scope": delta.get("affected_scope"),
        "affected_agents": agent_ids,
        "affected": affected,
        "unaffected_count": unaffected,
        "invalidated": list(delta.get("invalidates") or []),
        "required_checks": list(delta.get("required_checks") or []),
    }
    return _seal(receipt)


def propagate_delta(repo: Path | str, old_sha: str, new_sha: str,
                    bindings: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Detect a delta and propagate it to affected bindings in one call."""
    delta = detect_delta(repo, old_sha, new_sha)
    receipt = affected_bindings(delta, bindings)
    receipt = dict(receipt)
    receipt.pop("digest", None)
    receipt["delta"] = {
        "schema": delta["schema"],
        "old_sha": delta["old_sha"],
        "new_sha": delta["new_sha"],
        "categories": delta["categories"],
        "requires_reconciliation": delta["requires_reconciliation"],
        "digest": delta["digest"],
    }
    return _seal(receipt)


# --- Optional CLI -------------------------------------------------------------

def _load_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="context_continuity",
        description="Deterministic context checkpoints, handoffs, Git deltas and resume receipts.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    cp = sub.add_parser("checkpoint", help="Create a context checkpoint from a binding JSON.")
    cp.add_argument("--binding", required=True)
    cp.add_argument("--note", default="")
    cp.add_argument("--out")

    ho = sub.add_parser("handoff", help="Create a context handoff from a checkpoint/binding JSON.")
    ho.add_argument("--source", required=True)
    ho.add_argument("--from-agent", dest="from_agent")
    ho.add_argument("--to-agent", required=True)
    ho.add_argument("--summary", default="")
    ho.add_argument("--next-action", required=True)
    ho.add_argument("--out")

    val = sub.add_parser("validate", help="Validate a binding, checkpoint or handoff JSON.")
    val.add_argument("kind", choices=["binding", "checkpoint", "handoff"])
    val.add_argument("--file", required=True)
    val.add_argument("--repo")
    val.add_argument("--binding")

    delta = sub.add_parser("delta", help="Classify relevant Git deltas between two commits.")
    delta.add_argument("--repo", required=True)
    delta.add_argument("--old", required=True)
    delta.add_argument("--new", required=True)

    rec = sub.add_parser("reconcile", help="Reconcile a checkpoint/handoff to a new binding.")
    rec.add_argument("--source", required=True)
    rec.add_argument("--binding", required=True)
    rec.add_argument("--repo")
    rec.add_argument("--head-sha")

    res = sub.add_parser("resume", help="Resume context with delta/reconciliation/acceptance gates.")
    res.add_argument("--source", required=True)
    res.add_argument("--repo")
    res.add_argument("--head-sha")
    res.add_argument("--binding")
    res.add_argument("--intent", default="continue")
    res.add_argument("--compaction", action="store_true")
    res.add_argument("--new-session-id")
    res.add_argument("--reconciliation")
    res.add_argument("--acceptance-override")

    prop = sub.add_parser("propagate", help="Propagate a Git delta to a list of bindings/checkpoints.")
    prop.add_argument("--repo", required=True)
    prop.add_argument("--old", required=True)
    prop.add_argument("--new", required=True)
    prop.add_argument("--bindings", required=True, help="JSON list of bindings/checkpoints/handoffs")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "checkpoint":
            payload = create_checkpoint(_load_json(args.binding), note=args.note)
        elif args.command == "handoff":
            payload = create_handoff(
                _load_json(args.source), to_agent=args.to_agent, from_agent=args.from_agent,
                summary=args.summary, next_action=args.next_action)
        elif args.command == "validate":
            doc = _load_json(args.file)
            if args.kind == "binding":
                payload = validate_binding(doc, repo=args.repo)
            elif args.kind == "checkpoint":
                payload = validate_checkpoint(
                    doc, binding=_load_json(args.binding) if args.binding else None, repo=args.repo)
            else:
                payload = validate_handoff(
                    doc, checkpoint=_load_json(args.binding) if args.binding else None, repo=args.repo)
        elif args.command == "delta":
            payload = detect_delta(args.repo, args.old, args.new)
        elif args.command == "reconcile":
            payload = reconcile(
                _load_json(args.source), _load_json(args.binding), repo=args.repo,
                head_sha=args.head_sha)
        elif args.command == "resume":
            payload = resume(
                _load_json(args.source), repo=args.repo, head_sha=args.head_sha,
                binding=_load_json(args.binding) if args.binding else None,
                intent=args.intent, compaction=args.compaction,
                new_session_id=args.new_session_id,
                reconciliation=_load_json(args.reconciliation) if args.reconciliation else None,
                acceptance_override=args.acceptance_override)
        else:
            payload = propagate_delta(
                args.repo, args.old, args.new, _load_json(args.bindings))
        text = json.dumps(payload, indent=2, sort_keys=True)
        if getattr(args, "out", None):
            Path(args.out).write_text(text + "\n", encoding="utf-8")
        else:
            print(text)
        status = payload.get("status")
        return 0 if status in {
            "PASS", "CURRENT", "RECONCILED", "PROPAGATED", "NO_AFFECTED_AGENTS",
        } else 1
    except (ContextContinuityError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
