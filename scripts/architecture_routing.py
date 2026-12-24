#!/usr/bin/env python3
"""Minimal adaptive routing over existing Alpha-Wiki capabilities.

FAST  = native search / known files, zero graph calls.
SMART = Alpha-Wiki + OpenFlowKit receipt + direct SCIP lookup.
DEEP  = SMART + requirements/ADRs/dependencies + optional SpannerCG provider
        only when explicitly needed and available.

The router only reads existing sources and receipts. It does not create a
second architecture model, diagram, database, or memory system.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

try:  # pragma: no cover - exercised through both package and script imports
    from scripts import scip_lookup
except ImportError:  # pragma: no cover
    import scip_lookup  # type: ignore[no-redef]

SCHEMA = "alpha-wiki.adaptive-route/v1"
MODES = ("FAST", "SMART", "DEEP")
MODE_POLICY: dict[str, dict[str, Any]] = {
    "FAST": {
        "tools": ["native-search", "known-files"],
        "graph_call_budget": 0,
        "alpha_wiki": False,
        "openflowkit": False,
        "scip": False,
        "spannercg": "never",
    },
    "SMART": {
        "tools": ["alpha-wiki", "openflowkit", "scip"],
        "graph_call_budget": 0,
        "alpha_wiki": True,
        "openflowkit": True,
        "scip": True,
        "spannercg": "never",
    },
    "DEEP": {
        "tools": ["alpha-wiki", "requirements", "adr", "openflowkit", "scip",
                  "dependencies", "spannercg(optional-if-needed)"],
        "graph_call_budget": 4,
        "alpha_wiki": True,
        "openflowkit": True,
        "scip": True,
        "spannercg": "optional-if-needed",
    },
}
DEEP_TERMS = (
    "requirement", "requirements", "adr", "dependency", "dependencies",
    "impact analysis", "ledger", "custody", "signer", "kms", "hmac",
    "webhook", "totp", "migration", "migrations", "release gate",
    "contract", "architecture", "critical", "call chain", "trace flow",
)
SMART_TERMS = (
    "unknown entrypoint", "find references", "references", "callers",
    "callees", "related tests", "symbol", "navigation", "module dependency",
    "impact", "where is", "locate implementation",
)
SAFE_REF_PROVENANCE = {"native-search", "known-files", "alpha-wiki",
                       "openflowkit", "scip", "requirements", "adr",
                       "dependencies", "spannercg"}


class RouteError(ValueError):
    """Invalid route input."""


def choose_mode(task: dict[str, Any]) -> str:
    if not isinstance(task, dict):
        raise RouteError("task must be an object")
    explicit = task.get("mode")
    if explicit is not None:
        mode = str(explicit).upper()
        if mode not in MODES:
            raise RouteError(f"unknown mode {explicit!r}; expected FAST, SMART or DEEP")
        return mode
    text = " ".join(
        str(task.get(key, "")) for key in ("title", "query", "symbol", "description")
    ).lower()
    flags = any(bool(task.get(flag)) for flag in (
        "critical", "needs_spannercg", "needs_dependencies", "needs_graph",
        "requires_requirements", "requires_adr", "requires_dependencies",
    ))
    if flags or any(term in text for term in DEEP_TERMS):
        return "DEEP"
    files = task.get("files") or []
    if (files and not task.get("unknown_entrypoint")
            and not any(term in text for term in SMART_TERMS)):
        return "FAST"
    if not text and not files:
        return "FAST"
    if task.get("files") and task.get("local_edit"):
        return "FAST"
    return "SMART"


def plan_route(task: dict[str, Any], *, provider_available: bool | None = None) -> dict[str, Any]:
    mode = choose_mode(task)
    policy = MODE_POLICY[mode]
    needs_provider = mode == "DEEP" and bool(
        task.get("needs_spannercg") or task.get("needs_graph") or task.get("graph_query")
    )
    tools = list(policy["tools"])
    optional_provider = None
    if mode == "DEEP":
        optional_provider = {
            "name": "spannercg",
            "required": False,
            "needed": needs_provider,
            "available": None if provider_available is None else bool(provider_available),
            "policy": "only when explicitly needed and available; never mandatory",
        }
        if not needs_provider:
            tools = [tool for tool in tools if not tool.startswith("spannercg")]
        elif provider_available is False:
            tools = [tool for tool in tools if not tool.startswith("spannercg")]
    provider_available = provider_available if mode == "DEEP" else False
    budget = 0
    if mode == "DEEP" and needs_provider and provider_available is not False:
        budget = policy["graph_call_budget"]
    return {
        "mode": mode,
        "tools": tools,
        "graph_call_budget": budget,
        "optional_provider": optional_provider,
    }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _contained_path(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not relative:
        raise RouteError("source path must be a non-empty string")
    candidate = (root / relative).resolve()
    root_resolved = root.resolve()
    if not candidate.is_relative_to(root_resolved):
        raise RouteError(f"path escapes repository root: {relative!r}")
    return candidate


def _source_ref(path: str, *, provenance: str, source_sha: str,
                line: int | None = None, symbol: str | None = None,
                sha256: str | None = None, **extra: Any) -> dict[str, Any]:
    if provenance not in SAFE_REF_PROVENANCE:
        raise RouteError(f"unsupported provenance {provenance!r}")
    ref: dict[str, Any] = {
        "path": path,
        "provenance": provenance,
        "source_sha": source_sha,
    }
    if line is not None:
        ref["line"] = line
    if symbol is not None:
        ref["symbol"] = symbol
    if sha256 is not None:
        ref["sha256"] = sha256
    ref.update(extra)
    return ref


def _append_unique(receipt: dict[str, Any], ref: dict[str, Any]) -> None:
    if ref.get("source_sha") != receipt["source_sha"]:
        raise RouteError("reference source_sha does not match route source_sha")
    if ref.get("provenance") not in SAFE_REF_PROVENANCE:
        raise RouteError("reference lacks supported provenance")
    key = (ref.get("path"), ref.get("line"), ref.get("symbol"),
           ref.get("provenance"), ref.get("source_sha"))
    seen = receipt.setdefault("_seen", set())
    if key not in seen:
        seen.add(key)
        receipt["references"].append(ref)


def _native_search(task: dict[str, Any], *, source_sha: str,
                   repo_root: Path | None) -> dict[str, Any]:
    files = task.get("files") or []
    if isinstance(files, str):
        files = [files]
    query = str(task.get("query") or "").strip()
    refs: list[dict[str, Any]] = []
    errors: list[str] = []
    if repo_root is None:
        for value in files:
            if scip_lookup.is_canonical_path(str(value)):
                refs.append(_source_ref(str(value), provenance="known-files",
                                        source_sha=source_sha, kind="known-file"))
        return {"refs": refs, "errors": errors, "queries": [query] if query else []}
    root = Path(repo_root)
    for value in files:
        try:
            relative = str(value)
            path = _contained_path(root, relative)
            if not path.is_file():
                errors.append(f"known-file-missing:{relative}")
                continue
            matches: list[int] = []
            if query:
                try:
                    text = path.read_text(errors="replace")
                except OSError:
                    text = ""
                for number, line in enumerate(text.splitlines(), 1):
                    if query in line:
                        matches.append(number)
                        if len(matches) >= 20:
                            break
            digest = _sha256_file(path)
            if matches:
                for line in matches:
                    refs.append(_source_ref(relative, provenance="native-search",
                                            source_sha=source_sha, line=line,
                                            sha256=digest, query=query))
            else:
                refs.append(_source_ref(relative, provenance="known-files",
                                        source_sha=source_sha, sha256=digest,
                                        kind="known-file"))
        except (OSError, RouteError) as exc:
            errors.append(f"unsafe-or-unreadable:{value}:{type(exc).__name__}")
    if not files and query:
        # Bounded native literal search over source-like files; never calls a graph.
        skipped = {".git", "node_modules", ".venv", "__pycache__", "dist", "build"}
        count = 0
        for path in sorted(root.rglob("*")):
            if count >= 300:
                break
            if not path.is_file() or any(part in skipped for part in path.parts):
                continue
            if path.stat().st_size > 1_000_000:
                continue
            count += 1
            try:
                lines = path.read_text(errors="replace").splitlines()
            except OSError:
                continue
            for number, line in enumerate(lines, 1):
                if query in line:
                    relative = path.relative_to(root).as_posix()
                    refs.append(_source_ref(relative, provenance="native-search",
                                            source_sha=source_sha, line=number,
                                            sha256=_sha256_file(path), query=query))
                    break
    return {"refs": refs, "errors": errors, "queries": [query] if query else []}


def _read_context(alpha_wiki_root: Path | None, *, source_sha: str) -> tuple[list[dict[str, Any]], list[str]]:
    refs: list[dict[str, Any]] = []
    fallbacks: list[str] = []
    if alpha_wiki_root is None:
        fallbacks.append("alpha-wiki:not-configured")
        return refs, fallbacks
    root = Path(alpha_wiki_root)
    for relative in ("wiki/graph/context_brief.md", "AGENTS.md"):
        path = root / relative
        if path.is_file():
            refs.append(_source_ref(relative, provenance="alpha-wiki",
                                    source_sha=source_sha,
                                    sha256=_sha256_file(path), kind="context"))
    if not refs:
        fallbacks.append("alpha-wiki:context-not-found")
    return refs, fallbacks


def _read_openflowkit(report_path: Path | None, *, source_sha: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None, list[str]]:
    if report_path is None:
        return None, None, ["openflowkit:receipt-not-configured"]
    path = Path(report_path)
    try:
        doc = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        return None, None, [f"openflowkit:receipt-unreadable:{type(exc).__name__}"]
    if doc.get("kind") not in {"repo-observed", "repo-drift"}:
        return None, None, ["openflowkit:not-a-repo-scoped-receipt"]
    if doc.get("result") not in {"PASS", "DRIFT", "UNKNOWN"}:
        return None, None, ["openflowkit:unknown-result"]
    report_sha = (doc.get("source") or {}).get("sha")
    if report_sha != source_sha:
        return None, None, ["openflowkit:stale-source-sha"]
    metadata = {
        "path": str(path),
        "sha256": _sha256_file(path),
        "result": doc["result"],
        "kind": doc["kind"],
        "source_sha": source_sha,
        "model_sha256": doc.get("model_sha256", ""),
        "provenance": "openflowkit",
    }
    ref = _source_ref(str(path), provenance="openflowkit", source_sha=source_sha,
                      sha256=metadata["sha256"], kind="receipt",
                      result=doc["result"])
    return metadata, ref, []


def _flatten_scip_result(lookup_result: dict[str, Any]) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    for block in lookup_result.get("symbols", []):
        for key in ("definitions", "references", "imports"):
            refs.extend(block.get(key, []))
        for implementation in block.get("implementations", []):
            refs.extend(implementation.get("definitions", []))
    refs.extend(lookup_result.get("anchors", []))
    for navigation in lookup_result.get("navigations", []):
        if navigation.get("from"):
            refs.append(navigation["from"])
        refs.extend(navigation.get("definitions", []))
    return refs


def _scip_evidence(task: dict[str, Any], *, source_sha: str,
                   scip_index: Any) -> tuple[dict[str, Any] | None, list[dict[str, Any]], list[str]]:
    if scip_index is None:
        return None, [], ["scip:unavailable"]
    query = task.get("scip_query") or {}
    symbol = query.get("symbol", task.get("symbol"))
    path = query.get("path", task.get("file"))
    line = query.get("line", task.get("line"))
    try:
        if symbol is not None:
            result = scip_index.lookup(source_sha=source_sha, symbol=str(symbol))
        elif path is not None and line is not None:
            result = scip_index.lookup(source_sha=source_sha, path=str(path), line=int(line))
        elif path is not None:
            result = scip_index.lookup(source_sha=source_sha, path=str(path))
        else:
            return None, [], ["scip:no-query"]
    except (scip_lookup.ScipError, ValueError, TypeError) as exc:
        return None, [], [f"scip:lookup-failed:{type(exc).__name__}"]
    refs = _flatten_scip_result(result)
    summary = {
        "found": bool(result.get("found")),
        "symbols": len(result.get("symbols", [])),
        "reference_count": len(refs),
        "provenance": "scip",
        "source_sha": source_sha,
        "artifact_sha256": (result.get("artifact") or {}).get("sha256", ""),
        "limitations": result.get("limitations", {}),
    }
    return summary, refs, []


def _read_requirement_paths(task: dict[str, Any], *, root: Path | None,
                            source_sha: str) -> tuple[list[dict[str, Any]], list[str]]:
    refs: list[dict[str, Any]] = []
    fallbacks: list[str] = []
    specs: list[tuple[str, str]] = []
    for value in task.get("requirements", []) or []:
        specs.append(("requirements", str(value)))
    for value in task.get("adrs", []) or task.get("adr", []) or []:
        specs.append(("adr", str(value)))
    if not specs:
        return refs, ["requirements:not-provided"]
    if root is None:
        return refs, ["requirements:root-not-provided"]
    for provenance, relative in specs:
        try:
            path = _contained_path(root, relative)
            if not path.is_file():
                fallbacks.append(f"{provenance}:missing:{relative}")
                continue
            refs.append(_source_ref(relative, provenance=provenance,
                                    source_sha=source_sha,
                                    sha256=_sha256_file(path), kind=provenance))
        except RouteError:
            fallbacks.append(f"{provenance}:unsafe-path:{relative}")
    return refs, fallbacks


def _provider_exception(source_sha: str, *, reason: str,
                        task_id: str = "A2") -> dict[str, Any]:
    return {
        "exception_id": "EX-05",
        "exception_name": "OPTIONAL_PROVIDER_UNAVAILABLE",
        "exception_class": "EX-05 OPTIONAL_PROVIDER_UNAVAILABLE",
        "task_id": task_id,
        "run_id": "adaptive-route",
        "component": "native-openflowkit-scip-route",
        "exact_sha": source_sha,
        "failed_gate": "optional_spannercg",
        "root_cause": reason,
        "evidence_reference": "SCIP/native references continue without the optional provider",
        "impact": "none on mandatory SCIP or native-search guarantees",
        "retry_eligibility": "RETRY when the optional provider is configured and available",
        "fallback": "scip-and-native-search",
        "owner_action": "none required before A5 provider selection",
        "resolution_criteria": "optional provider responds with bound references or stays optional",
        "expiration_review_point": "A5 provider selection",
        "disposition": "FALLBACK",
    }


def _optional_spannercg(task: dict[str, Any], *, source_sha: str,
                        provider: Any, query: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    info: dict[str, Any] = {
        "name": "spannercg",
        "required": False,
        "status": "NOT_NEEDED",
        "calls": 0,
    }
    if not (task.get("needs_spannercg") or task.get("needs_graph") or task.get("graph_query")):
        return info, [], []
    if provider is None:
        info.update({"status": "UNAVAILABLE", "reason": "not-configured"})
        return info, [], ["spannercg:unavailable:not-configured"]
    try:
        available = getattr(provider, "available", True)
        available = available() if callable(available) else bool(available)
    except Exception as exc:  # optional provider failure must never break work
        info.update({"status": "UNAVAILABLE", "reason": f"availability-error:{type(exc).__name__}"})
        return info, [], ["spannercg:unavailable:availability-error"]
    if not available:
        info.update({"status": "UNAVAILABLE", "reason": "reported-unavailable"})
        return info, [], ["spannercg:unavailable:reported-unavailable"]
    info["calls"] = 1
    try:
        result = provider.query(query, source_sha=source_sha)
    except Exception as exc:  # sanitize: type only, never exception text/secrets
        info.update({"status": "ERROR_FALLBACK", "reason": f"query-error:{type(exc).__name__}"})
        return info, [], ["spannercg:query-failed"]
    if not isinstance(result, dict):
        info.update({"status": "ERROR_FALLBACK", "reason": "invalid-response"})
        return info, [], ["spannercg:invalid-response"]
    refs = result.get("references", [])
    if not isinstance(refs, list):
        info.update({"status": "ERROR_FALLBACK", "reason": "invalid-references"})
        return info, [], ["spannercg:invalid-references"]
    bound: list[dict[str, Any]] = []
    for ref in refs:
        if not isinstance(ref, dict):
            info.update({"status": "ERROR_FALLBACK", "reason": "invalid-reference"})
            return info, [], ["spannercg:invalid-reference"]
        if ref.get("source_sha") != source_sha or ref.get("provenance") not in {None, "spannercg"}:
            info.update({"status": "ERROR_FALLBACK", "reason": "unbound-reference"})
            return info, [], ["spannercg:unbound-reference"]
        bound.append({
            **ref,
            "provenance": "spannercg",
            "source_sha": source_sha,
            "provider": "spannercg",
        })
    info.update({"status": "USED", "reason": "ok",
                 "result": {k: v for k, v in result.items() if k != "references"}})
    return info, bound, []


def _receipt(task: dict[str, Any], *, source_sha: str, mode: str) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "mode": mode,
        "source_sha": source_sha,
        "provenance": "adaptive-route",
        "tools_used": [],
        "graph_calls": 0,
        "graph_call_budget": 0,
        "references": [],
        "dependencies": [],
        "context": {},
        "provider": None,
        "fallbacks": [],
        "status": "PASS",
        "new_architecture_map": False,
        "new_memory_system": False,
        "task_id": str(task.get("task_id", "A2")),
        "_seen": set(),
    }


def execute_route(task: dict[str, Any], *, source_sha: str,
                  repo_root: Path | None = None,
                  scip_index: Any = None,
                  alpha_wiki_root: Path | None = None,
                  openflowkit_report: Path | None = None,
                  provider: Any = None) -> dict[str, Any]:
    source_sha = scip_lookup.validate_source_sha(source_sha)
    if not isinstance(task, dict):
        raise RouteError("task must be an object")
    mode = choose_mode(task)
    receipt = _receipt(task, source_sha=source_sha, mode=mode)
    policy = MODE_POLICY[mode]
    receipt["graph_call_budget"] = policy["graph_call_budget"]
    fallbacks: list[str] = receipt["fallbacks"]

    if mode == "FAST":
        # Native search only: never inspect provider, SCIP or OpenFlowKit reports.
        native = _native_search(task, source_sha=source_sha, repo_root=repo_root)
        receipt["tools_used"] = ["native-search", "known-files"]
        for ref in native["refs"]:
            _append_unique(receipt, ref)
        fallbacks.extend(native["errors"])
        receipt["context"]["native"] = {"queries": native["queries"],
                                        "errors": native["errors"]}
        receipt["status"] = "PASS" if refs_or_ok(receipt, native) else "PARTIAL"
    elif mode in {"SMART", "DEEP"}:
        receipt["tools_used"] = ["alpha-wiki", "openflowkit", "scip"]
        context_refs, context_fallbacks = _read_context(alpha_wiki_root, source_sha=source_sha)
        fallbacks.extend(context_fallbacks)
        for ref in context_refs:
            _append_unique(receipt, ref)
        receipt["context"]["alpha_wiki"] = {"sources": context_refs,
                                            "fallbacks": context_fallbacks}
        ok_meta, ok_ref, ok_fallbacks = _read_openflowkit(openflowkit_report, source_sha=source_sha)
        fallbacks.extend(ok_fallbacks)
        if ok_meta is not None:
            receipt["context"]["openflowkit"] = ok_meta
            _append_unique(receipt, ok_ref)
        else:
            receipt["context"]["openflowkit"] = {"available": False,
                                                  "fallbacks": ok_fallbacks}
        scip_summary, scip_refs, scip_fallbacks = _scip_evidence(
            task, source_sha=source_sha, scip_index=scip_index)
        fallbacks.extend(scip_fallbacks)
        receipt["context"]["scip"] = scip_summary or {"available": False,
                                                       "fallbacks": scip_fallbacks}
        for ref in scip_refs:
            _append_unique(receipt, ref)
        if scip_summary and scip_summary.get("found"):
            # Dependencies are SCIP relationships/imports, not a claimed call graph.
            query = task.get("scip_query") or {}
            symbol = query.get("symbol", task.get("symbol"))
            if symbol is not None:
                blocks = scip_index.lookup(source_sha=source_sha,
                                           symbol=str(symbol)).get("symbols", [])
                receipt["dependencies"] = [
                    {"symbol": block.get("symbol"),
                     "relationships": block.get("relationships", []),
                     "imports": block.get("imports", []),
                     "provenance": "scip",
                     "source_sha": source_sha}
                    for block in blocks
                ]
        if mode == "DEEP":
            req_refs, req_fallbacks = _read_requirement_paths(
                task, root=repo_root or alpha_wiki_root, source_sha=source_sha)
            fallbacks.extend(req_fallbacks)
            for ref in req_refs:
                _append_unique(receipt, ref)
            receipt["context"]["requirements"] = {
                "sources": req_refs,
                "fallbacks": req_fallbacks,
            }
            if "requirements" not in receipt["tools_used"]:
                receipt["tools_used"].extend(["requirements", "adr", "dependencies"])
            provider_info, provider_refs, provider_fallbacks = _optional_spannercg(
                task, source_sha=source_sha, provider=provider,
                query=str(task.get("graph_query") or task.get("query") or task.get("symbol") or ""))
            if provider_info.get("status") == "USED":
                receipt["provider"] = provider_info
                receipt["tools_used"].append("spannercg")
                for ref in provider_refs:
                    _append_unique(receipt, ref)
                receipt["graph_calls"] = provider_info.get("calls", 0)
            elif provider_info.get("status") in {"UNAVAILABLE", "ERROR_FALLBACK"}:
                provider_info["exception"] = _provider_exception(
                    source_sha, reason=str(provider_info.get("reason", "unavailable")),
                    task_id=str(task.get("task_id", "A2")))
                receipt["provider"] = provider_info
                fallbacks.extend(provider_fallbacks)
            else:
                receipt["provider"] = provider_info
                fallbacks.extend(provider_fallbacks)
        if not receipt["references"]:
            receipt["status"] = "PARTIAL"
        elif any(fb.startswith(("scip:", "alpha-wiki:", "openflowkit:")) for fb in fallbacks):
            receipt["status"] = "PARTIAL"
        else:
            receipt["status"] = "PASS"
    receipt.pop("_seen", None)
    return receipt


def refs_or_ok(receipt: dict[str, Any], native: dict[str, Any]) -> bool:
    if receipt["references"]:
        return True
    # A FAST query with explicitly known files still succeeds when files exist
    # even if the optional query string has no line hits.
    return not native["errors"] and bool(native["refs"])


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capabilities", action="store_true",
                        help="print existing capability inventory")
    parser.add_argument("--mode", choices=["auto", "fast", "smart", "deep"], default="auto")
    parser.add_argument("--query", default="")
    parser.add_argument("--symbol")
    parser.add_argument("--files", nargs="*")
    parser.add_argument("--source-sha")
    parser.add_argument("--repo-root", type=Path)
    parser.add_argument("--scip", type=Path)
    parser.add_argument("--alpha-wiki-root", type=Path)
    parser.add_argument("--openflowkit-report", type=Path)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.capabilities:
        print(json.dumps(scip_lookup.capabilities_inventory(), indent=2))
        return 0
    if not args.source_sha:
        print("source SHA binding is required: pass --source-sha", file=sys.stderr)
        return 2
    task: dict[str, Any] = {"query": args.query}
    if args.mode != "auto":
        task["mode"] = args.mode
    if args.symbol:
        task["symbol"] = args.symbol
    if args.files:
        task["files"] = args.files
    try:
        index = None
        if args.scip:
            index, _, _ = scip_lookup.load_scip(args.scip, source_sha=args.source_sha)
        receipt = execute_route(
            task, source_sha=args.source_sha, repo_root=args.repo_root,
            scip_index=index, alpha_wiki_root=args.alpha_wiki_root,
            openflowkit_report=args.openflowkit_report)
        print(json.dumps(receipt, indent=2))
        return 0 if receipt["status"] in {"PASS", "PARTIAL"} else 1
    except (scip_lookup.ScipError, RouteError, OSError, ValueError) as exc:
        print(json.dumps({
            "schema": SCHEMA,
            "status": "UNKNOWN",
            "error": str(exc),
        }, indent=2), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
