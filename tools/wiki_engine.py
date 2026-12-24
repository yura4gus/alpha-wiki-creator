"""Wiki engine parsing helpers and mutation/CLI surface.

Pure parsing, graph derivation and context-brief primitives live in the shared
``tools.document_primitives`` module (engineering_governance); this module keeps
the Alpha-Wiki mutation helpers, CLI and re-exports for existing callers.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
import yaml

from tools._models import Page, Edge
from tools.document_primitives import (
    CLUSTER_RELATION_KEYS,
    CONTEXT_BRIEF_LIMIT,
    DOCUMENT_DIRS,
    EDGE_KEYS,
    FEATURE_CLUSTER_KEYS,
    FEATURE_DIRS,
    FRONTMATTER_RE,
    MODULE_DIRS,
    MODULE_OWNER_KEYS,
    OPEN_Q_SECTION_RE,
    REVERSE_OF,
    SERVICE_DIRS,
    WIKILINK_RE,
    _coerce_targets,
    _is_wiki_page,
    _reverse_of,
    _wikilinks_from_frontmatter,
    cluster_gaps,
    cluster_relation_targets,
    coerce_targets,
    collect_edges,
    collect_open_questions,
    extract_wikilinks,
    is_navigation_page,
    navigation_paths,
    page_role,
    parse_page,
    read_edges,
    rebuild_context_brief,
    rebuild_edges,
    rebuild_open_questions,
    recent_log_entries,
    register_document_refresh_provider,
    scan_wiki,
)

class WikiRefreshProvider:
    """Explicit refresh-provider facade for the Alpha-Wiki module surface.

    The facade resolves the current module attributes on every call so existing
    monkeypatching of ``tools.wiki_engine.rebuild_*`` keeps working while the
    provider passed to the governance refresh port is an explicit object.
    """

    def __init__(self, module_name: str = __name__) -> None:
        self._module_name = module_name

    def _module(self):
        return sys.modules[self._module_name]

    def rebuild_edges(self, wiki_dir: Path):
        return self._module().rebuild_edges(wiki_dir)

    def rebuild_context_brief(self, wiki_dir: Path):
        return self._module().rebuild_context_brief(wiki_dir)

    def rebuild_open_questions(self, wiki_dir: Path):
        return self._module().rebuild_open_questions(wiki_dir)


# Alpha-Wiki registers its explicit provider facade (wiki -> governance).
WIKI_REFRESH_PROVIDER = WikiRefreshProvider(__name__)
register_document_refresh_provider(WIKI_REFRESH_PROVIDER)


def _find_page(wiki_dir: Path, slug: str) -> Path | None:
    for p in wiki_dir.rglob("*.md"):
        if "graph" in p.parts:
            continue
        page = parse_page(p)
        if page.slug == slug:
            return p
    return None


def _add_to_frontmatter_list(page_path: Path, key: str, value: str) -> None:
    text = page_path.read_text()
    m = FRONTMATTER_RE.match(text)
    if not m:
        # No frontmatter — add minimal
        new = f"---\n{key}:\n  - {value}\n---\n" + text
        page_path.write_text(new)
        return
    fm = yaml.safe_load(m.group(1)) or {}
    existing = fm.get(key, [])
    if isinstance(existing, str):
        existing = [existing]
    if value not in existing:
        existing.append(value)
    fm[key] = existing
    new_fm = yaml.safe_dump(fm, sort_keys=False).rstrip()
    page_path.write_text(f"---\n{new_fm}\n---\n" + text[m.end():])


def _create_stub(wiki_dir: Path, slug: str) -> None:
    stub_dir = wiki_dir / "_stubs"
    stub_dir.mkdir(parents=True, exist_ok=True)
    stub_path = stub_dir / f"{slug}.md"
    stub_path.write_text(f"---\ntitle: {slug}\nslug: {slug}\nstatus: stub\n---\n# {slug}\nTODO: fill via /wiki-ingest\n")


def add_edge(wiki_dir: Path, source: str, target: str, relation: str, bidirectional: bool = False) -> None:
    """Adds a forward link to source's frontmatter; if bidirectional, also writes reverse on target."""
    src_page = _find_page(wiki_dir, source)
    if src_page is None:
        raise FileNotFoundError(f"page not found: {source}")
    _add_to_frontmatter_list(src_page, relation, f"[[{target}]]")
    if bidirectional:
        reverse_relation = _reverse_of(relation)
        if reverse_relation is None:
            return
        tgt_page = _find_page(wiki_dir, target)
        if tgt_page is None:
            _create_stub(wiki_dir, target)
            tgt_page = _find_page(wiki_dir, target)
        _add_to_frontmatter_list(tgt_page, reverse_relation, f"[[{source}]]")


# CLI entry point

import click


@click.group()
def cli():
    """alpha-wiki deterministic engine."""


@cli.command("rebuild-graph")
@click.option("--wiki-dir", type=click.Path(path_type=Path, exists=True, file_okay=False), required=True)
def cli_rebuild_graph(wiki_dir: Path):
    """Refresh the derived graph after a source write, serializing Claude hooks."""
    import fcntl

    graph = wiki_dir / "graph"
    graph.mkdir(parents=True, exist_ok=True)
    with (graph / ".rebuild.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rebuild_edges(wiki_dir)
        rebuild_context_brief(wiki_dir)
        rebuild_open_questions(wiki_dir)


@cli.command("rebuild-edges")
@click.option("--wiki-dir", type=click.Path(path_type=Path, exists=True), required=True)
def cli_rebuild_edges(wiki_dir: Path):
    edges = rebuild_edges(wiki_dir)
    click.echo(f"wrote {len(edges)} edges to {wiki_dir / 'graph' / 'edges.jsonl'}")


@cli.command("rebuild-context-brief")
@click.option("--wiki-dir", type=click.Path(path_type=Path, exists=True), required=True)
def cli_rebuild_context_brief(wiki_dir: Path):
    out = rebuild_context_brief(wiki_dir)
    click.echo(f"wrote {out}")


@cli.command("rebuild-open-questions")
@click.option("--wiki-dir", type=click.Path(path_type=Path, exists=True), required=True)
def cli_rebuild_open_questions(wiki_dir: Path):
    out = rebuild_open_questions(wiki_dir)
    click.echo(f"wrote {out}")


@cli.command("add-edge")
@click.option("--wiki-dir", type=click.Path(path_type=Path, exists=True), required=True)
@click.option("--source", required=True)
@click.option("--target", required=True)
@click.option("--relation", required=True)
@click.option("--bidirectional", is_flag=True)
def cli_add_edge(wiki_dir: Path, source: str, target: str, relation: str, bidirectional: bool):
    add_edge(wiki_dir, source, target, relation, bidirectional)
    click.echo(f"added {relation}: {source} → {target}")


if __name__ == "__main__":
    cli()
