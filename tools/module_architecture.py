"""AlphaDev module architecture inventory, boundary policy, and dependency ratchet.

This module is deterministic, read-only, and stdlib-only. It builds a Python AST
import graph for the configured scope roots, classifies modules into bounded
contexts using ``architecture/module-boundaries.json``, measures cycles and
external dependencies, evaluates dependency policy, and enforces a checked-in
baseline so existing debt is visible while new unauthorized dependencies fail.

It does not create repositories, split packages, call the network, read
credentials, or claim a SOLID/architecture compliance percentage. A ``check``
PASS means only that the current graph introduces no new violation key beyond
the pinned baseline and that the enforcement policy digest still matches.

Importable API:
    load_policy, policy_digest, build_graph, evaluate_policy,
    build_baseline_document, compare_to_baseline, inventory_repository,
    check_repository, write_baseline, main

CLI:
    python3 -m tools.module_architecture inventory --json
    python3 -m tools.module_architecture check --json
    python3 -m tools.module_architecture baseline --json
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

SCHEMA_RECEIPT = "alphadev.module-architecture-receipt/v1"
SCHEMA_BASELINE = "alphadev.module-architecture-baseline/v1"
SCHEMA_POLICY = "alphadev.module-architecture-policy/v1"
TOOL_NAME = "tools.module_architecture"
TOOL_VERSION = "1.0.0"
DEFAULT_POLICY = "architecture/module-boundaries.json"
DEFAULT_BASELINE = "architecture/dependency-baseline.json"
IGNORED_DIR_PARTS = {".git", "__pycache__", ".venv", "node_modules", ".pytest_cache"}


class ModuleArchitectureError(RuntimeError):
    """Raised for invalid policy, missing files, or unreadable Python sources."""


@dataclass(frozen=True)
class ImportOccurrence:
    path: str
    line: int
    kind: str
    raw_module: str
    level: int
    imported_name: str | None
    lazy: bool
    type_checking: bool


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def display_path(path: str | Path, root: Path) -> str:
    """Return a repo-relative path when possible; never leak an absolute path."""
    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(root.resolve()).as_posix()
    except ValueError:
        return resolved.name


def load_policy(path: str | Path) -> dict[str, Any]:
    policy_path = Path(path)
    try:
        policy = json.loads(policy_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ModuleArchitectureError(f"policy not found: {policy_path}") from exc
    except (OSError, ValueError) as exc:
        raise ModuleArchitectureError(f"invalid policy JSON: {policy_path}: {exc}") from exc
    if not isinstance(policy, dict):
        raise ModuleArchitectureError("policy must be a JSON object")
    if policy.get("schema") != SCHEMA_POLICY:
        raise ModuleArchitectureError(
            f"unsupported policy schema: {policy.get('schema')!r} (expected {SCHEMA_POLICY!r})"
        )
    roots = policy.get("scope_roots")
    if not isinstance(roots, list) or not roots or not all(isinstance(item, str) and item for item in roots):
        raise ModuleArchitectureError("policy.scope_roots must be a non-empty list of paths")
    contexts = policy.get("bounded_contexts")
    if not isinstance(contexts, list) or not contexts:
        raise ModuleArchitectureError("policy.bounded_contexts must be a non-empty list")
    ids: list[str] = []
    for context in contexts:
        if not isinstance(context, dict):
            raise ModuleArchitectureError("bounded context must be an object")
        context_id = context.get("id")
        if not isinstance(context_id, str) or not context_id:
            raise ModuleArchitectureError("bounded context requires an id")
        if context_id in ids:
            raise ModuleArchitectureError(f"duplicate bounded context id: {context_id}")
        ids.append(context_id)
        if not isinstance(context.get("layer"), int):
            raise ModuleArchitectureError(f"bounded context {context_id} requires integer layer")
        allowed = context.get("allowed_dependencies", [])
        if not isinstance(allowed, list):
            raise ModuleArchitectureError(f"bounded context {context_id} allowed_dependencies must be a list")
    known = set(ids)
    for context in contexts:
        for dependency in context.get("allowed_dependencies", []):
            if dependency not in known:
                raise ModuleArchitectureError(
                    f"bounded context {context['id']} allows unknown dependency {dependency!r}"
                )
    if not isinstance(policy.get("rules"), dict):
        raise ModuleArchitectureError("policy.rules must be an object")
    return policy


def enforcement_view(policy: Mapping[str, Any]) -> dict[str, Any]:
    """Return the enforcement-relevant subset covered by the policy digest."""
    bounded: list[dict[str, Any]] = []
    for context in policy.get("bounded_contexts", []):
        bounded.append(
            {
                "id": context.get("id"),
                "layer": context.get("layer"),
                "allowed_dependencies": sorted(context.get("allowed_dependencies", [])),
                "owned_module_patterns": list(context.get("owned_module_patterns", [])),
            }
        )
    bounded.sort(key=lambda item: str(item["id"]))
    rules = policy.get("rules", {})
    enforcement_rules = {
        "cycles": rules.get("cycles", {}),
        "forbidden_dependency_prefixes": rules.get("forbidden_dependency_prefixes", []),
    }
    return {
        "schema": policy.get("schema"),
        "scope_roots": list(policy.get("scope_roots", [])),
        "bounded_contexts": bounded,
        "rules": enforcement_rules,
    }


def policy_digest(policy: Mapping[str, Any]) -> str:
    return _sha256_text(canonical_json(enforcement_view(policy)))


def _run_git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def git_metadata(root: Path) -> dict[str, Any]:
    head = _run_git(root, "rev-parse", "HEAD")
    if head.returncode != 0:
        return {
            "git_available": False,
            "commit_sha": "UNKNOWN",
            "branch": "UNKNOWN",
            "dirty": None,
            "dirty_entry_count": None,
        }
    branch_result = _run_git(root, "symbolic-ref", "--short", "-q", "HEAD")
    branch = branch_result.stdout.strip() if branch_result.returncode == 0 else "HEAD"
    status = _run_git(root, "status", "--porcelain=v1", "--untracked-files=all")
    entries = [line for line in status.stdout.splitlines() if line.strip()]
    return {
        "git_available": True,
        "commit_sha": head.stdout.strip(),
        "branch": branch or "HEAD",
        "dirty": bool(entries),
        "dirty_entry_count": len(entries),
    }


def _module_identity(root: Path, path: Path, scope_base: Path) -> tuple[str, bool]:
    if (scope_base / "__init__.py").exists():
        parts = list(scope_base.relative_to(root).parts) + list(path.relative_to(scope_base).parts)
    else:
        parts = list(path.relative_to(scope_base).parts)
    is_package = parts[-1] == "__init__.py"
    if is_package:
        parts = parts[:-1]
    else:
        parts[-1] = Path(parts[-1]).stem
    if not parts:
        raise ModuleArchitectureError(f"cannot derive module name for {path}")
    return ".".join(parts), is_package


def _iter_scope_files(root: Path, scope: str) -> list[Path]:
    base = root / scope
    if not base.exists():
        return []
    if base.is_file():
        candidates = [base]
    else:
        candidates = sorted(base.rglob("*.py"))
    return [
        path
        for path in candidates
        if path.is_file() and not any(part in IGNORED_DIR_PARTS for part in path.relative_to(root).parts)
    ]


def _iter_group_files(root: Path, paths: Sequence[str]) -> list[Path]:
    files: list[Path] = []
    for raw in paths:
        target = root / raw
        if target.is_file():
            files.append(target)
        elif target.is_dir():
            for path in sorted(target.rglob("*")):
                if path.is_file() and not any(part in IGNORED_DIR_PARTS for part in path.relative_to(root).parts):
                    files.append(path)
    # De-duplicate while keeping deterministic order.
    seen: set[Path] = set()
    unique: list[Path] = []
    for path in files:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(path)
    return sorted(unique, key=lambda item: item.relative_to(root).as_posix())


def collect_path_groups(root: Path, policy: Mapping[str, Any]) -> list[dict[str, Any]]:
    groups: list[dict[str, Any]] = []
    for entry in policy.get("inventory_groups", []):
        if not isinstance(entry, dict):
            continue
        paths = entry.get("paths")
        if paths is None and isinstance(entry.get("path"), str):
            paths = [entry["path"]]
        if not isinstance(paths, list) or not all(isinstance(item, str) for item in paths):
            continue
        files = _iter_group_files(root, paths)
        total_bytes = 0
        python_files = 0
        for path in files:
            try:
                total_bytes += path.stat().st_size
            except OSError:
                pass
            if path.suffix == ".py":
                python_files += 1
        groups.append(
            {
                "id": entry.get("id", paths[0]),
                "paths": list(paths),
                "present": any((root / item).exists() for item in paths),
                "files": len(files),
                "python_files": python_files,
                "bytes": total_bytes,
            }
        )
    return groups


def _parent_map(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    parents: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    return parents


def _has_ancestor(
    node: ast.AST,
    parents: Mapping[ast.AST, ast.AST],
    types: tuple[type[ast.AST], ...],
) -> bool:
    current = node
    while current in parents:
        current = parents[current]
        if isinstance(current, types):
            return True
    return False


def _is_type_checking_if(node: ast.If) -> bool:
    test = node.test
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    if isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING":
        return True
    return False


def _in_type_checking(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> bool:
    current = node
    while current in parents:
        current = parents[current]
        if isinstance(current, ast.If) and _is_type_checking_if(current):
            return True
    return False


def _is_main_guard(test: ast.expr) -> bool:
    if not isinstance(test, ast.Compare) or len(test.ops) != 1 or len(test.comparators) != 1:
        return False
    if not isinstance(test.ops[0], ast.Eq):
        return False
    left, right = test.left, test.comparators[0]
    def is_name(node: ast.expr) -> bool:
        return isinstance(node, ast.Name) and node.id == "__name__"
    def is_main(node: ast.expr) -> bool:
        return isinstance(node, ast.Constant) and node.value == "__main__"
    return (is_name(left) and is_main(right)) or (is_name(right) and is_main(left))


def collect_imports(path_rel: str, tree: ast.AST) -> list[ImportOccurrence]:
    parents = _parent_map(tree)
    occurrences: list[ImportOccurrence] = []
    for node in ast.walk(tree):
        lazy = _has_ancestor(node, parents, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        type_checking = _in_type_checking(node, parents)
        if isinstance(node, ast.Import):
            for alias in node.names:
                occurrences.append(
                    ImportOccurrence(
                        path=path_rel,
                        line=node.lineno,
                        kind="import",
                        raw_module=alias.name,
                        level=0,
                        imported_name=None,
                        lazy=lazy,
                        type_checking=type_checking,
                    )
                )
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                occurrences.append(
                    ImportOccurrence(
                        path=path_rel,
                        line=node.lineno,
                        kind="from",
                        raw_module=node.module or "",
                        level=node.level or 0,
                        imported_name=alias.name,
                        lazy=lazy,
                        type_checking=type_checking,
                    )
                )
    return occurrences


def _entrypoint_reasons(path: Path, tree: ast.AST) -> list[str]:
    reasons: list[str] = []
    if path.name == "__main__.py":
        reasons.append("__main__ module")
    for node in tree.body:
        if isinstance(node, ast.If) and _is_main_guard(node.test):
            reasons.append('if __name__ == "__main__"')
            break
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for decorator in node.decorator_list:
                if isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute):
                    if decorator.func.attr in {"command", "group"}:
                        reasons.append("click command/group")
                        break
    return sorted(set(reasons))


def _resolve_relative_base(current_module: str, is_package: bool, level: int, module: str) -> str:
    parts = current_module.split(".")
    base_parts = parts if is_package else parts[:-1]
    if level > 1:
        drop = level - 1
        base_parts = base_parts[:-drop] if len(base_parts) >= drop else []
    prefix = ".".join(base_parts)
    if module:
        return f"{prefix}.{module}" if prefix else module
    return prefix


def resolve_occurrence(
    current_module: str,
    is_package: bool,
    occurrence: ImportOccurrence,
    internal_modules: set[str],
    internal_top_packages: set[str],
) -> tuple[str, str]:
    """Return (resolution, kind) where kind is internal|third_party|stdlib|unresolved_internal."""
    if occurrence.level:
        base = _resolve_relative_base(
            current_module, is_package, occurrence.level, occurrence.raw_module
        )
    else:
        base = occurrence.raw_module

    if occurrence.kind == "import":
        full = occurrence.raw_module
        if full in internal_modules:
            return full, "internal"
        parts = full.split(".")
        for index in range(len(parts) - 1, 0, -1):
            candidate = ".".join(parts[:index])
            if candidate in internal_modules:
                return candidate, "internal"
        top = parts[0] if parts else full
        if top in internal_top_packages:
            return full, "unresolved_internal"
        return top, "third_party" if top not in sys.stdlib_module_names else "stdlib"

    imported = occurrence.imported_name or ""
    if occurrence.level:
        candidate = f"{base}.{imported}" if base and imported else (base or imported)
    else:
        candidate = f"{base}.{imported}" if base and imported else (base or imported)
    if candidate in internal_modules:
        return candidate, "internal"
    if imported == "*" and base in internal_modules:
        return base, "internal"
    if base in internal_modules:
        return base, "internal"
    for index in range(len(base.split(".")) - 1, 0, -1):
        candidate_prefix = ".".join(base.split(".")[:index])
        if candidate_prefix in internal_modules:
            return candidate_prefix, "internal"
    top = base.split(".")[0] if base else imported.split(".")[0]
    if top in internal_top_packages:
        return base or imported, "unresolved_internal"
    return top, "third_party" if top not in sys.stdlib_module_names else "stdlib"


def _classify(module: str, policy: Mapping[str, Any]) -> tuple[str | None, str | None, list[str]]:
    matches: list[str] = []
    for context in policy.get("bounded_contexts", []):
        for pattern in context.get("owned_module_patterns", []):
            if not isinstance(pattern, str) or not pattern:
                continue
            if pattern.endswith("*"):
                prefix = pattern[:-1]
                matched = module == prefix.rstrip(".") or module.startswith(prefix)
            else:
                matched = module == pattern
            if matched:
                matches.append(str(context["id"]))
                break
    if len(matches) == 1:
        return matches[0], None, matches
    if not matches:
        return None, "UNMAPPED_MODULE", matches
    return None, "AMBIGUOUS_MODULE_OWNERSHIP", matches


def build_graph(root: str | Path, policy: Mapping[str, Any]) -> dict[str, Any]:
    """Build the measured AST import graph and repository inventory."""
    repo_root = Path(root).resolve()
    if not repo_root.is_dir():
        raise ModuleArchitectureError(f"repository root is not a directory: {repo_root}")

    discovered: list[tuple[Path, str, bool, str, ast.AST]] = []
    seen_modules: dict[str, Path] = {}
    for scope in policy.get("scope_roots", []):
        scope_base = repo_root / scope
        for path in _iter_scope_files(repo_root, scope):
            try:
                source = path.read_text(encoding="utf-8")
                tree = ast.parse(source, filename=path.relative_to(repo_root).as_posix())
            except (OSError, UnicodeDecodeError, SyntaxError) as exc:
                raise ModuleArchitectureError(f"cannot parse {path}: {exc}") from exc
            module, is_package = _module_identity(repo_root, path, scope_base)
            if module in seen_modules:
                raise ModuleArchitectureError(
                    f"duplicate module name {module!r}: {seen_modules[module]} and {path}"
                )
            seen_modules[module] = path
            discovered.append((path, module, is_package, source, tree))

    internal_modules = set(seen_modules)
    internal_top_packages = {
        module.split(".")[0]
        for module, path in seen_modules.items()
        if (repo_root / path.parent / "__init__.py").exists() or "." not in module
    }
    # Include top-level package roots even when only submodules were discovered.
    for module in internal_modules:
        internal_top_packages.add(module.split(".")[0])

    modules: dict[str, dict[str, Any]] = {}
    edges_map: dict[tuple[str, str], dict[str, Any]] = {}
    external_occurrences: dict[str, set[tuple[str, str, int, str]]] = defaultdict(set)
    external_importers: dict[str, set[str]] = defaultdict(set)
    stdlib_names: set[str] = set()
    unresolved: list[dict[str, Any]] = []

    for path, module, is_package, source, tree in discovered:
        path_rel = path.relative_to(repo_root).as_posix()
        lines = len(source.splitlines())
        size_bytes = len(source.encode("utf-8"))
        context, context_issue, context_candidates = _classify(module, policy)
        reasons = _entrypoint_reasons(path, tree)
        occurrences = collect_imports(path_rel, tree)
        internal_targets: set[str] = set()
        external_targets: set[str] = set()
        stdlib_targets: set[str] = set()
        internal_locations: list[dict[str, Any]] = []
        for occurrence in occurrences:
            resolution, kind = resolve_occurrence(
                module, is_package, occurrence, internal_modules, internal_top_packages
            )
            if kind == "internal":
                if resolution == module:
                    continue
                internal_targets.add(resolution)
                if resolution not in internal_modules:
                    continue
                edge = edges_map.setdefault(
                    (module, resolution),
                    {
                        "source": module,
                        "target": resolution,
                        "locations": [],
                    },
                )
                location = {
                    "path": occurrence.path,
                    "line": occurrence.line,
                    "import": (
                        occurrence.raw_module
                        if occurrence.kind == "import"
                        else ".".join(
                            part
                            for part in (
                                "." * occurrence.level + occurrence.raw_module,
                                occurrence.imported_name or "",
                            )
                            if part
                        )
                    ),
                    "lazy": occurrence.lazy,
                    "type_checking": occurrence.type_checking,
                }
                if location not in edges_map[(module, resolution)]["locations"]:
                    edges_map[(module, resolution)]["locations"].append(location)
            elif kind == "unresolved_internal":
                unresolved.append(
                    {
                        "path": occurrence.path,
                        "line": occurrence.line,
                        "module": module,
                        "import": resolution,
                    }
                )
            elif kind == "third_party":
                external_targets.add(resolution)
                external_occurrences[resolution].add(
                    (module, occurrence.path, occurrence.line, resolution)
                )
                external_importers[resolution].add(module)
            elif kind == "stdlib":
                stdlib_targets.add(resolution)
                stdlib_names.add(resolution)

        modules[module] = {
            "module": module,
            "path": path_rel,
            "context": context,
            "context_issue": context_issue,
            "context_candidates": sorted(context_candidates),
            "is_package": is_package,
            "lines": lines,
            "bytes": size_bytes,
            "entrypoint": bool(reasons),
            "entrypoint_reasons": reasons,
            "internal_imports": sorted(internal_targets),
            "external_imports": sorted(external_targets),
            "stdlib_imports": sorted(stdlib_targets),
            "lazy_internal_import_count": sum(
                1
                for edge in edges_map.values()
                if edge["source"] == module
                for location in edge["locations"]
                if location["path"] == path_rel and location["lazy"]
            ),
        }

    internal_edges: list[dict[str, Any]] = []
    imported_by: dict[str, set[str]] = defaultdict(set)
    for (source, target), edge in sorted(edges_map.items()):
        source_context = modules[source]["context"]
        target_context = modules[target]["context"]
        locations = sorted(
            edge["locations"],
            key=lambda item: (item["path"], item["line"], item["import"], item["lazy"]),
        )
        internal_edges.append(
            {
                "source": source,
                "target": target,
                "source_context": source_context,
                "target_context": target_context,
                "locations": locations,
                "occurrence_count": len(locations),
                "lazy": any(item["lazy"] for item in locations),
            }
        )
        imported_by[target].add(source)
    for module_name, record in modules.items():
        record["imported_by"] = sorted(imported_by.get(module_name, set()))
        record["internal_import_count"] = len(record["internal_imports"])
        record["imported_by_count"] = len(record["imported_by"])

    external_dependencies: list[dict[str, Any]] = []
    for name in sorted(external_occurrences):
        occurrence_count = len(external_occurrences[name])
        external_dependencies.append(
            {
                "name": name,
                "kind": "third_party",
                "import_occurrences": occurrence_count,
                "importers": sorted(external_importers[name]),
            }
        )

    packages = [
        {
            "module": record["module"],
            "path": record["path"],
            "context": record["context"],
        }
        for record in sorted(modules.values(), key=lambda item: item["module"])
        if record["is_package"]
    ]
    entrypoints = [
        {
            "module": record["module"],
            "path": record["path"],
            "context": record["context"],
            "reasons": record["entrypoint_reasons"],
        }
        for record in sorted(modules.values(), key=lambda item: item["module"])
        if record["entrypoint"]
    ]

    context_summaries: list[dict[str, Any]] = []
    for context in policy.get("bounded_contexts", []):
        context_id = str(context["id"])
        context_modules = [record for record in modules.values() if record["context"] == context_id]
        context_summaries.append(
            {
                "id": context_id,
                "name": context.get("name", context_id),
                "target_repo": context.get("target_repo"),
                "layer": context.get("layer"),
                "presence": context.get("presence"),
                "status": context.get("status"),
                "module_count": len(context_modules),
                "file_count": len(context_modules),
                "lines": sum(int(record["lines"]) for record in context_modules),
                "entrypoint_count": sum(1 for record in context_modules if record["entrypoint"]),
                "module_names": sorted(record["module"] for record in context_modules),
            }
        )

    all_modules = sorted(modules.values(), key=lambda item: item["module"])
    return {
        "repository": git_metadata(repo_root),
        "root": repo_root,
        "modules": all_modules,
        "packages": packages,
        "entrypoints": entrypoints,
        "internal_edges": internal_edges,
        "external_dependencies": external_dependencies,
        "stdlib_dependencies": sorted(stdlib_names),
        "unresolved_internal_imports": sorted(
            unresolved, key=lambda item: (item["path"], item["line"], item["import"])
        ),
        "bounded_contexts": context_summaries,
        "path_groups": collect_path_groups(repo_root, policy),
        "scope_roots": list(policy.get("scope_roots", [])),
        "summary": {
            "scope_roots": list(policy.get("scope_roots", [])),
            "file_count": len(all_modules),
            "module_count": len(all_modules),
            "package_count": len(packages),
            "entrypoint_count": len(entrypoints),
            "module_edge_count": len(internal_edges),
            "internal_import_occurrences": sum(int(edge["occurrence_count"]) for edge in internal_edges),
            "external_dependency_count": len(external_dependencies),
            "external_import_occurrences": sum(
                int(item["import_occurrences"]) for item in external_dependencies
            ),
            "stdlib_dependency_count": len(stdlib_names),
            "unresolved_internal_import_count": len(unresolved),
            "total_lines": sum(int(record["lines"]) for record in all_modules),
        },
    }


def _tarjan_scc(nodes: Iterable[str], adjacency: Mapping[str, Iterable[str]]) -> list[list[str]]:
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    components: list[list[str]] = []

    def strongconnect(node: str) -> None:
        nonlocal index_counter
        indices[node] = index_counter
        lowlink[node] = index_counter
        index_counter += 1
        stack.append(node)
        on_stack.add(node)
        for neighbour in sorted(adjacency.get(node, ())):
            if neighbour not in indices:
                strongconnect(neighbour)
                lowlink[node] = min(lowlink[node], lowlink[neighbour])
            elif neighbour in on_stack:
                lowlink[node] = min(lowlink[node], indices[neighbour])
        if lowlink[node] == indices[node]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == node:
                    break
            if len(component) > 1:
                components.append(sorted(component))

    all_nodes = sorted(set(nodes) | {target for values in adjacency.values() for target in values})
    for node in all_nodes:
        if node not in indices:
            strongconnect(node)
    return sorted(components)


def evaluate_policy(graph: Mapping[str, Any], policy: Mapping[str, Any]) -> dict[str, Any]:
    contexts = {str(item["id"]): item for item in policy.get("bounded_contexts", [])}
    allowed = {
        context_id: set(context.get("allowed_dependencies", []))
        for context_id, context in contexts.items()
    }
    layers = {context_id: int(context.get("layer", 0)) for context_id, context in contexts.items()}
    rules = policy.get("rules", {})
    violations: list[dict[str, Any]] = []

    for record in graph.get("modules", []):
        issue = record.get("context_issue")
        if issue:
            candidates = record.get("context_candidates", [])
            detail = (
                f"{record['module']} is not mapped to any bounded context"
                if issue == "UNMAPPED_MODULE"
                else f"{record['module']} matches multiple bounded contexts: {', '.join(candidates)}"
            )
            violations.append(
                {
                    "key": f"module|{record['module']}|{issue}",
                    "kind": "module",
                    "rule_ids": [issue],
                    "module": record["module"],
                    "path": record["path"],
                    "context_candidates": candidates,
                    "detail": detail,
                }
            )
    for unresolved in graph.get("unresolved_internal_imports", []):
        violations.append(
            {
                "key": (
                    f"unresolved|{unresolved['module']}->{unresolved['import']}|"
                    "UNRESOLVED_INTERNAL_IMPORT"
                ),
                "kind": "module",
                "rule_ids": ["UNRESOLVED_INTERNAL_IMPORT"],
                "module": unresolved["module"],
                "path": unresolved["path"],
                "detail": (
                    f"internal import {unresolved['import']} in {unresolved['path']}:"
                    f"{unresolved['line']} does not resolve to a scanned module"
                ),
            }
        )

    explicit_rules = rules.get("forbidden_dependency_prefixes", [])
    for edge in graph.get("internal_edges", []):
        source = edge["source"]
        target = edge["target"]
        source_context = edge.get("source_context")
        target_context = edge.get("target_context")
        if source_context is None or target_context is None:
            continue
        reasons: set[str] = set()
        if source_context != target_context and target_context not in allowed.get(source_context, set()):
            reasons.add("FORBIDDEN_CROSS_CONTEXT")
        if layers.get(target_context, 0) > layers.get(source_context, 0):
            reasons.add("LAYER_VIOLATION")
        if isinstance(explicit_rules, list):
            for rule in explicit_rules:
                if not isinstance(rule, dict):
                    continue
                sources = rule.get("source_contexts", [])
                if "*" not in sources and source_context not in sources:
                    continue
                for prefix in rule.get("target_prefixes", []):
                    if target == prefix or target.startswith(prefix + "."):
                        reasons.add(str(rule.get("rule_id", "FORBIDDEN_DEPENDENCY_PREFIX")))
                        break
        if reasons:
            rule_ids = sorted(reasons)
            detail_parts = []
            if "FORBIDDEN_CROSS_CONTEXT" in rule_ids:
                detail_parts.append(
                    f"{source_context} may not depend on {target_context}"
                )
            if "LAYER_VIOLATION" in rule_ids:
                detail_parts.append(
                    f"layer {layers.get(source_context)} may not import higher layer {layers.get(target_context)}"
                )
            other = [rule_id for rule_id in rule_ids if rule_id not in {"FORBIDDEN_CROSS_CONTEXT", "LAYER_VIOLATION"}]
            if other:
                detail_parts.append(f"explicit rules: {', '.join(other)}")
            violations.append(
                {
                    "key": f"edge|{source}->{target}|{','.join(rule_ids)}",
                    "kind": "edge",
                    "rule_ids": rule_ids,
                    "source": source,
                    "target": target,
                    "source_context": source_context,
                    "target_context": target_context,
                    "locations": edge.get("locations", []),
                    "detail": "; ".join(detail_parts),
                }
            )

    cycle_rules = rules.get("cycles", {}) if isinstance(rules.get("cycles"), dict) else {}
    module_cycles: list[dict[str, Any]] = []
    context_cycles: list[dict[str, Any]] = []
    if cycle_rules.get("module_import_cycles", True):
        adjacency: dict[str, set[str]] = {}
        for edge in graph.get("internal_edges", []):
            adjacency.setdefault(edge["source"], set()).add(edge["target"])
        modules_by_name = {record["module"]: record for record in graph.get("modules", [])}
        for component in _tarjan_scc(modules_by_name, adjacency):
            contexts_in_cycle = sorted(
                {
                    str(modules_by_name[module]["context"])
                    for module in component
                    if modules_by_name.get(module, {}).get("context")
                }
            )
            cycle = {
                "modules": component,
                "contexts": contexts_in_cycle,
                "cross_context": len(contexts_in_cycle) > 1,
            }
            module_cycles.append(cycle)
            violations.append(
                {
                    "key": "cycle:module|" + ",".join(component),
                    "kind": "cycle",
                    "scope": "module",
                    "rule_ids": ["MODULE_CYCLE"],
                    "modules": component,
                    "contexts": contexts_in_cycle,
                    "cross_context": len(contexts_in_cycle) > 1,
                    "detail": "directed module import cycle: " + " -> ".join(component),
                }
            )
    if cycle_rules.get("context_dependency_cycles", True):
        context_adjacency: dict[str, set[str]] = {context_id: set() for context_id in contexts}
        for edge in graph.get("internal_edges", []):
            source_context = edge.get("source_context")
            target_context = edge.get("target_context")
            if source_context and target_context and source_context != target_context:
                context_adjacency.setdefault(source_context, set()).add(target_context)
        for component in _tarjan_scc(contexts.keys(), context_adjacency):
            cycle = {"contexts": component}
            context_cycles.append(cycle)
            violations.append(
                {
                    "key": "cycle:context|" + ",".join(component),
                    "kind": "cycle",
                    "scope": "context",
                    "rule_ids": ["CONTEXT_CYCLE"],
                    "contexts": component,
                    "detail": "directed bounded-context dependency cycle: " + " <-> ".join(component),
                }
            )

    violations.sort(key=lambda item: str(item["key"]))
    return {
        "violations": violations,
        "cycles": {
            "module": module_cycles,
            "context": context_cycles,
        },
        "module_cycle_count": len(module_cycles),
        "context_cycle_count": len(context_cycles),
        "violation_count": len(violations),
    }


def _violation_keys(violations: Sequence[Mapping[str, Any]]) -> list[str]:
    return sorted(str(item["key"]) for item in violations if isinstance(item, Mapping) and item.get("key"))


def compare_to_baseline(
    violations: Sequence[Mapping[str, Any]],
    baseline: Mapping[str, Any] | None,
    policy: Mapping[str, Any],
    *,
    ignore_policy_digest: bool = False,
) -> dict[str, Any]:
    current_by_key = {str(item["key"]): dict(item) for item in violations}
    digest = policy_digest(policy)
    if baseline is None:
        return {
            "baseline_present": False,
            "baseline_schema": None,
            "baseline_policy_digest_sha256": None,
            "current_policy_digest_sha256": digest,
            "policy_digest_match": False,
            "ignore_policy_digest": ignore_policy_digest,
            "baseline_violation_count": 0,
            "current_violation_count": len(current_by_key),
            "unchanged_violation_count": 0,
            "new_violation_count": len(current_by_key),
            "resolved_violation_count": 0,
            "new_violation_keys": sorted(current_by_key),
            "resolved_violation_keys": [],
            "new_violations": [current_by_key[key] for key in sorted(current_by_key)],
            "resolved_violations": [],
            "ratchet_ok": False,
            "reason": "baseline_missing",
        }
    baseline_entries = [
        dict(item)
        for item in baseline.get("baseline_violations", [])
        if isinstance(item, Mapping) and item.get("key")
    ]
    baseline_by_key = {str(item["key"]): item for item in baseline_entries}
    new_keys = sorted(set(current_by_key) - set(baseline_by_key))
    resolved_keys = sorted(set(baseline_by_key) - set(current_by_key))
    unchanged_keys = sorted(set(current_by_key) & set(baseline_by_key))
    digest_match = baseline.get("policy_digest_sha256") == digest
    ratchet_ok = len(new_keys) == 0 and (digest_match or ignore_policy_digest)
    reason = "ok"
    if len(new_keys) > 0:
        reason = "new_violations"
    elif not digest_match and not ignore_policy_digest:
        reason = "policy_digest_mismatch"
    return {
        "baseline_present": True,
        "baseline_schema": baseline.get("schema"),
        "baseline_policy_digest_sha256": baseline.get("policy_digest_sha256"),
        "current_policy_digest_sha256": digest,
        "policy_digest_match": digest_match,
        "ignore_policy_digest": ignore_policy_digest,
        "baseline_violation_count": len(baseline_by_key),
        "current_violation_count": len(current_by_key),
        "unchanged_violation_count": len(unchanged_keys),
        "new_violation_count": len(new_keys),
        "resolved_violation_count": len(resolved_keys),
        "new_violation_keys": new_keys,
        "resolved_violation_keys": resolved_keys,
        "new_violations": [current_by_key[key] for key in new_keys],
        "resolved_violations": [baseline_by_key[key] for key in resolved_keys],
        "ratchet_ok": ratchet_ok,
        "reason": reason,
    }


def _inventory_snapshot(graph: Mapping[str, Any], evaluation: Mapping[str, Any]) -> dict[str, Any]:
    summary = dict(graph.get("summary", {}))
    modules_by_context: Counter[str] = Counter()
    lines_by_context: Counter[str] = Counter()
    for record in graph.get("modules", []):
        context_id = record.get("context") or "unmapped"
        modules_by_context[context_id] += 1
        lines_by_context[context_id] += int(record.get("lines", 0))
    return {
        **summary,
        "module_cycle_count": evaluation.get("module_cycle_count", 0),
        "context_cycle_count": evaluation.get("context_cycle_count", 0),
        "violation_count": evaluation.get("violation_count", 0),
        "modules_by_context": dict(sorted(modules_by_context.items())),
        "lines_by_context": dict(sorted(lines_by_context.items())),
        "path_groups": list(graph.get("path_groups", [])),
    }


def _baseline_entry(violation: Mapping[str, Any]) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "key": violation["key"],
        "kind": violation["kind"],
        "rule_ids": list(violation.get("rule_ids", [])),
    }
    for field in (
        "source",
        "target",
        "source_context",
        "target_context",
        "locations",
        "scope",
        "modules",
        "contexts",
        "cross_context",
        "module",
        "path",
        "context_candidates",
        "detail",
    ):
        if field in violation:
            entry[field] = violation[field]
    return entry


def build_baseline_document(
    graph: Mapping[str, Any],
    evaluation: Mapping[str, Any],
    policy: Mapping[str, Any],
    policy_path: str,
    observed_at: str | None = None,
) -> dict[str, Any]:
    observed = observed_at or utc_now()
    repository = graph.get("repository", {})
    return {
        "schema": SCHEMA_BASELINE,
        "status": "MEASURED",
        "generated_by": TOOL_NAME,
        "generated_at": observed,
        "generated_commit_sha": repository.get("commit_sha", "UNKNOWN"),
        "policy_path": policy_path,
        "policy_schema": policy.get("schema"),
        "policy_digest_sha256": policy_digest(policy),
        "scope_roots": list(policy.get("scope_roots", [])),
        "inventory_snapshot": _inventory_snapshot(graph, evaluation),
        "baseline_violations": [
            _baseline_entry(violation)
            for violation in sorted(evaluation.get("violations", []), key=lambda item: item["key"])
        ],
        "notes": [
            "Existing violations are recorded debt for the ratchet; they are not accepted architecture.",
            "Ratchet keys are stable violation keys; line numbers and paths may move without re-baselining.",
            "Refresh this baseline only when deliberately accepting/reducing debt or changing the enforcement policy digest.",
            "check PASS means no new violation keys beyond this baseline; it is not an architecture compliance score.",
        ],
    }


def _checks_for_inventory(graph: Mapping[str, Any], evaluation: Mapping[str, Any]) -> list[dict[str, Any]]:
    unmapped = [
        item
        for item in evaluation.get("violations", [])
        if item.get("kind") == "module"
        and any(
            rule_id in {"UNMAPPED_MODULE", "AMBIGUOUS_MODULE_OWNERSHIP"}
            for rule_id in item.get("rule_ids", [])
        )
    ]
    unresolved = graph.get("unresolved_internal_imports", [])
    return [
        {
            "id": "module_graph_parsed",
            "status": "PASS",
            "detail": f"{graph['summary']['module_count']} modules scanned; {graph['summary']['module_edge_count']} internal edges",
        },
        {
            "id": "module_ownership",
            "status": "PASS" if not unmapped else "FAIL",
            "detail": "all modules map to one bounded context" if not unmapped else f"{len(unmapped)} unmapped/ambiguous modules",
        },
        {
            "id": "internal_imports_resolved",
            "status": "PASS" if not unresolved else "FAIL",
            "detail": "all internal imports resolve" if not unresolved else f"{len(unresolved)} unresolved internal imports",
        },
    ]


def _checks_for_check(
    graph: Mapping[str, Any],
    evaluation: Mapping[str, Any],
    comparison: Mapping[str, Any],
) -> list[dict[str, Any]]:
    checks = _checks_for_inventory(graph, evaluation)
    new_violations = comparison.get("new_violation_keys", [])
    checks.extend(
        [
            {
                "id": "baseline_present",
                "status": "PASS" if comparison.get("baseline_present") else "FAIL",
                "detail": "baseline loaded" if comparison.get("baseline_present") else "baseline missing",
            },
            {
                "id": "policy_digest_matches_baseline",
                "status": "PASS" if comparison.get("policy_digest_match") or comparison.get("ignore_policy_digest") else "FAIL",
                "detail": (
                    "enforcement policy digest matches baseline"
                    if comparison.get("policy_digest_match")
                    else f"baseline={comparison.get('baseline_policy_digest_sha256')} current={comparison.get('current_policy_digest_sha256')}"
                ),
            },
            {
                "id": "dependency_ratchet",
                "status": "PASS" if not new_violations else "FAIL",
                "detail": (
                    f"no new violations; {comparison.get('unchanged_violation_count', 0)} baselined debt items, "
                    f"{comparison.get('resolved_violation_count', 0)} resolved"
                    if not new_violations
                    else f"{len(new_violations)} new violation keys: {', '.join(new_violations)}"
                ),
            },
        ]
    )
    return checks


def _claims() -> dict[str, Any]:
    return {
        "architecture_compliance_claimed": False,
        "solid_compliance_percentage": None,
        "claim_scope": "dependency-policy-ratchet-only",
        "note": "No fabricated SOLID percentage; check PASS is not an architecture or production acceptance verdict.",
    }


def _receipt(
    *,
    command: str,
    status: str,
    observed_at: str,
    graph: Mapping[str, Any],
    policy: Mapping[str, Any],
    policy_path: str,
    evaluation: Mapping[str, Any],
    checks: Sequence[Mapping[str, Any]],
    baseline_comparison: Mapping[str, Any] | None = None,
    baseline_output: str | None = None,
    extra_summary: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    repository = dict(graph.get("repository", {}))
    repository.pop("root", None)
    summary = dict(graph.get("summary", {}))
    summary.update(
        {
            "module_cycle_count": evaluation.get("module_cycle_count", 0),
            "context_cycle_count": evaluation.get("context_cycle_count", 0),
            "violation_count": evaluation.get("violation_count", 0),
        }
    )
    if baseline_comparison is not None:
        summary.update(
            {
                "baseline_violation_count": baseline_comparison.get("baseline_violation_count", 0),
                "new_violation_count": baseline_comparison.get("new_violation_count", 0),
                "resolved_violation_count": baseline_comparison.get("resolved_violation_count", 0),
                "unchanged_violation_count": baseline_comparison.get("unchanged_violation_count", 0),
            }
        )
    if extra_summary:
        summary.update(extra_summary)
    receipt: dict[str, Any] = {
        "schema": SCHEMA_RECEIPT,
        "tool": {"name": TOOL_NAME, "version": TOOL_VERSION, "stdlib_only": True},
        "command": command,
        "status": status,
        "status_scope": "dependency-policy-ratchet-only",
        "observed_at": observed_at,
        "repository": {
            "commit_sha": repository.get("commit_sha", "UNKNOWN"),
            "branch": repository.get("branch", "UNKNOWN"),
            "dirty": repository.get("dirty"),
            "dirty_entry_count": repository.get("dirty_entry_count"),
            "git_available": repository.get("git_available", False),
        },
        "policy": {
            "path": policy_path,
            "schema": policy.get("schema"),
            "policy_id": policy.get("policy_id"),
            "digest_sha256": policy_digest(policy),
            "scope_roots": list(policy.get("scope_roots", [])),
            "bounded_context_count": len(policy.get("bounded_contexts", [])),
        },
        "summary": summary,
        "bounded_contexts": list(graph.get("bounded_contexts", [])),
        "modules": list(graph.get("modules", [])),
        "packages": list(graph.get("packages", [])),
        "entrypoints": list(graph.get("entrypoints", [])),
        "internal_edges": list(graph.get("internal_edges", [])),
        "external_dependencies": list(graph.get("external_dependencies", [])),
        "stdlib_dependencies": list(graph.get("stdlib_dependencies", [])),
        "unresolved_internal_imports": list(graph.get("unresolved_internal_imports", [])),
        "cycles": evaluation.get("cycles", {}),
        "violations": list(evaluation.get("violations", [])),
        "baseline_comparison": dict(baseline_comparison) if baseline_comparison is not None else None,
        "repository_inventory": list(graph.get("path_groups", [])),
        "checks": list(checks),
        "claims": _claims(),
        "baseline_output": baseline_output,
    }
    return receipt


def inventory_repository(
    root: str | Path,
    policy: Mapping[str, Any] | str | Path,
    *,
    policy_path: str | None = None,
    observed_at: str | None = None,
) -> dict[str, Any]:
    repo_root = Path(root).resolve()
    if isinstance(policy, (str, Path)):
        policy_file = Path(policy)
        loaded_policy = load_policy(policy_file)
        policy_display = policy_path or display_path(policy_file, repo_root)
    else:
        loaded_policy = policy
        policy_display = policy_path or DEFAULT_POLICY
    observed = observed_at or utc_now()
    graph = build_graph(repo_root, loaded_policy)
    evaluation = evaluate_policy(graph, loaded_policy)
    receipt = _receipt(
        command="inventory",
        status="INVENTORY",
        observed_at=observed,
        graph=graph,
        policy=loaded_policy,
        policy_path=policy_display,
        evaluation=evaluation,
        checks=_checks_for_inventory(graph, evaluation),
    )
    return receipt


def check_repository(
    root: str | Path,
    policy: Mapping[str, Any] | str | Path,
    baseline: Mapping[str, Any] | str | Path | None,
    *,
    policy_path: str | None = None,
    baseline_path: str | None = None,
    observed_at: str | None = None,
    ignore_policy_digest: bool = False,
) -> dict[str, Any]:
    repo_root = Path(root).resolve()
    if isinstance(policy, (str, Path)):
        policy_file = Path(policy)
        loaded_policy = load_policy(policy_file)
        policy_display = policy_path or display_path(policy_file, repo_root)
    else:
        loaded_policy = policy
        policy_display = policy_path or DEFAULT_POLICY
    baseline_display = baseline_path or DEFAULT_BASELINE
    loaded_baseline: Mapping[str, Any] | None = None
    if isinstance(baseline, (str, Path)):
        baseline_file = Path(baseline)
        baseline_display = baseline_path or display_path(baseline_file, repo_root)
        try:
            loaded_baseline = json.loads(baseline_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            loaded_baseline = None
        except (OSError, ValueError) as exc:
            raise ModuleArchitectureError(f"invalid baseline JSON: {baseline_file}: {exc}") from exc
        if loaded_baseline is not None and (
            not isinstance(loaded_baseline, dict) or loaded_baseline.get("schema") != SCHEMA_BASELINE
        ):
            raise ModuleArchitectureError(f"unsupported baseline schema in {baseline_file}")
    elif isinstance(baseline, Mapping):
        loaded_baseline = baseline
    observed = observed_at or utc_now()
    graph = build_graph(repo_root, loaded_policy)
    evaluation = evaluate_policy(graph, loaded_policy)
    comparison = compare_to_baseline(
        evaluation["violations"],
        loaded_baseline,
        loaded_policy,
        ignore_policy_digest=ignore_policy_digest,
    )
    checks = _checks_for_check(graph, evaluation, comparison)
    status = "PASS" if comparison.get("ratchet_ok") and not any(
        check["status"] == "FAIL" for check in checks if check["id"] in {"module_ownership", "internal_imports_resolved"}
    ) else "FAIL"
    receipt = _receipt(
        command="check",
        status=status,
        observed_at=observed,
        graph=graph,
        policy=loaded_policy,
        policy_path=policy_display,
        evaluation=evaluation,
        checks=checks,
        baseline_comparison=comparison,
    )
    receipt["baseline_comparison"]["baseline_path"] = baseline_display
    return receipt


def write_baseline(
    root: str | Path,
    policy: Mapping[str, Any] | str | Path,
    output: str | Path = DEFAULT_BASELINE,
    *,
    policy_path: str | None = None,
    observed_at: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    repo_root = Path(root).resolve()
    if isinstance(policy, (str, Path)):
        policy_file = Path(policy)
        loaded_policy = load_policy(policy_file)
        policy_display = policy_path or display_path(policy_file, repo_root)
    else:
        loaded_policy = policy
        policy_display = policy_path or DEFAULT_POLICY
    observed = observed_at or utc_now()
    graph = build_graph(repo_root, loaded_policy)
    evaluation = evaluate_policy(graph, loaded_policy)
    baseline_document = build_baseline_document(
        graph, evaluation, loaded_policy, policy_display, observed_at=observed
    )
    output_path = Path(output)
    if not output_path.is_absolute():
        output_path = repo_root / output_path
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(baseline_document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    output_display = display_path(output_path, repo_root)
    comparison = {
        "baseline_present": True,
        "baseline_schema": SCHEMA_BASELINE,
        "baseline_policy_digest_sha256": policy_digest(loaded_policy),
        "current_policy_digest_sha256": policy_digest(loaded_policy),
        "policy_digest_match": True,
        "ignore_policy_digest": False,
        "baseline_violation_count": len(baseline_document["baseline_violations"]),
        "current_violation_count": len(evaluation["violations"]),
        "unchanged_violation_count": len(evaluation["violations"]),
        "new_violation_count": 0,
        "resolved_violation_count": 0,
        "new_violation_keys": [],
        "resolved_violation_keys": [],
        "new_violations": [],
        "resolved_violations": [],
        "ratchet_ok": True,
        "reason": "baseline_written",
    }
    checks = [
        {
            "id": "baseline_written",
            "status": "PASS",
            "detail": f"wrote {output_display} with {len(baseline_document['baseline_violations'])} violations",
        },
        *_checks_for_inventory(graph, evaluation),
    ]
    receipt = _receipt(
        command="baseline",
        status="BASELINE_WRITTEN",
        observed_at=observed,
        graph=graph,
        policy=loaded_policy,
        policy_path=policy_display,
        evaluation=evaluation,
        checks=checks,
        baseline_comparison=comparison,
        baseline_output=output_display,
    )
    return receipt, baseline_document


def _summary_text(receipt: Mapping[str, Any]) -> str:
    summary = receipt.get("summary", {})
    lines = [
        f"{receipt.get('schema')} status={receipt.get('status')} command={receipt.get('command')}",
        f"observed_at={receipt.get('observed_at')} commit={receipt.get('repository', {}).get('commit_sha')} dirty={receipt.get('repository', {}).get('dirty')}",
        (
            "modules={module_count} packages={package_count} entrypoints={entrypoint_count} "
            "edges={module_edge_count} external_deps={external_dependency_count} "
            "violations={violation_count} module_cycles={module_cycle_count} context_cycles={context_cycle_count}"
        ).format(**summary),
    ]
    comparison = receipt.get("baseline_comparison")
    if isinstance(comparison, Mapping):
        lines.append(
            "baseline_violations={baseline_violation_count} new={new_violation_count} "
            "resolved={resolved_violation_count} ratchet_ok={ratchet_ok}".format(**comparison)
        )
    for check in receipt.get("checks", []):
        if isinstance(check, Mapping):
            lines.append(f"check {check.get('id')}: {check.get('status')} - {check.get('detail')}")
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 -m tools.module_architecture")
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_common(subparser: argparse.ArgumentParser) -> None:
        subparser.add_argument("--root", default=".", help="repository root (default: .)")
        subparser.add_argument("--policy", default=DEFAULT_POLICY, help="boundary policy JSON path")
        subparser.add_argument("--observed-at", default=None, help="UTC timestamp override (tests/evidence)")
        subparser.add_argument("--json", action="store_true", help="print machine-readable JSON receipt")

    inventory = subparsers.add_parser("inventory", help="emit measured module/dependency graph receipt")
    add_common(inventory)
    inventory.add_argument("--receipt-out", default=None, help="also write receipt JSON to this path")

    check = subparsers.add_parser("check", help="evaluate policy and ratchet against dependency baseline")
    add_common(check)
    check.add_argument("--baseline", default=DEFAULT_BASELINE, help="dependency baseline JSON path")
    check.add_argument("--ignore-policy-digest", action="store_true", help="do not fail on policy digest drift")
    check.add_argument("--receipt-out", default=None, help="also write receipt JSON to this path")

    baseline = subparsers.add_parser("baseline", help="measure and write dependency baseline JSON")
    add_common(baseline)
    baseline.add_argument("--output", default=DEFAULT_BASELINE, help="baseline output path")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        root = Path(args.root).resolve()
        if args.command == "inventory":
            receipt = inventory_repository(
                root,
                args.policy,
                observed_at=args.observed_at,
            )
            if args.receipt_out:
                output = Path(args.receipt_out)
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            print(json.dumps(receipt, indent=2, sort_keys=True) if args.json else _summary_text(receipt))
            return 0
        if args.command == "check":
            receipt = check_repository(
                root,
                args.policy,
                args.baseline,
                observed_at=args.observed_at,
                ignore_policy_digest=args.ignore_policy_digest,
            )
            if args.receipt_out:
                output = Path(args.receipt_out)
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            print(json.dumps(receipt, indent=2, sort_keys=True) if args.json else _summary_text(receipt))
            return 0 if receipt.get("status") == "PASS" else 1
        if args.command == "baseline":
            receipt, _baseline = write_baseline(
                root,
                args.policy,
                args.output,
                observed_at=args.observed_at,
            )
            print(json.dumps(receipt, indent=2, sort_keys=True) if args.json else _summary_text(receipt))
            return 0
    except ModuleArchitectureError as exc:
        if getattr(args, "json", False):
            print(json.dumps({"schema": SCHEMA_RECEIPT, "status": "ERROR", "error": str(exc)}, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
