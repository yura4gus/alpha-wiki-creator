"""Shared markdown/document primitives and derived graph builders.

This module is the low-level document contract used by both the canonical
document governance tooling (engineering_governance) and the Alpha-Wiki
knowledge engine (alpha_wiki_knowledge). It contains only deterministic
markdown/frontmatter parsing, typed document models, and derived graph/context
builders; it must not import higher-level runtime contexts.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

import yaml


class LintSeverity(str, Enum):
    ERROR = "error"      # blocks
    WARNING = "warning"  # warning
    OK = "ok"            # ok


@dataclass
class Page:
    slug: str
    title: str
    path: str  # absolute filesystem path (e.g. "/tmp/sample-wiki/wiki/modules/auth.md")
    frontmatter: dict[str, Any] = field(default_factory=dict)
    body: str = ""
    forward_links: list[str] = field(default_factory=list)


@dataclass
class Edge:
    source: str   # page slug
    target: str   # page slug
    relation: str # e.g. "depends_on", "provides", "supersedes"

    def to_jsonl(self) -> str:
        return json.dumps({"source": self.source, "target": self.target, "relation": self.relation})


@dataclass
class LintFinding:
    check: str
    severity: LintSeverity
    file: str
    line: int
    message: str
    fix_available: bool = False
    suggested_fix: str | None = None


WIKILINK_RE = re.compile(r"\[\[([^\]\|]+)(?:\|[^\]]*)?\]\]")
FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)


def parse_page(path: Path) -> Page:
    """Parse a markdown page with frontmatter.

    Extracts YAML frontmatter, body content, and forward wikilinks.
    Wikilinks are extracted from both body and frontmatter (recursively).
    """
    text = path.read_text()
    fm: dict = {}
    body = text
    m = FRONTMATTER_RE.match(text)
    if m:
        fm = yaml.safe_load(m.group(1)) or {}
        body = text[m.end():]
    slug = fm.get("slug") or path.stem
    title = fm.get("title") or slug
    forward = sorted(set(extract_wikilinks(body) + _wikilinks_from_frontmatter(fm)))
    return Page(
        slug=slug,
        title=title,
        path=str(path),
        frontmatter=fm,
        body=body,
        forward_links=forward,
    )


def extract_wikilinks(text: str) -> list[str]:
    """Extract wikilink targets from text.

    Finds all [[target]] and [[target|alias]] patterns,
    returning the target (not the alias).
    """
    return WIKILINK_RE.findall(text)


def _wikilinks_from_frontmatter(fm: dict) -> list[str]:
    """Recursively extract wikilinks from frontmatter dict."""
    out: list[str] = []

    def visit(v):
        if isinstance(v, str):
            out.extend(WIKILINK_RE.findall(v))
        elif isinstance(v, list):
            for x in v:
                visit(x)
        elif isinstance(v, dict):
            for x in v.values():
                visit(x)

    visit(fm)
    return out


def scan_wiki(wiki_dir: Path) -> list[Page]:
    """Scan a wiki directory and parse all markdown pages.

    Excludes generated/system material:
    - graph/, render/, outputs/
    - dot-prefixed directories such as .obsidian/
    - index.md and log.md files
    """
    return [
        parse_page(p)
        for p in sorted(wiki_dir.rglob("*.md"))
        if _is_wiki_page(p, wiki_dir)
    ]


def is_navigation_page(page: Page) -> bool:
    """Folder catalogs stay searchable/linkable without becoming entities."""
    return Path(page.path).name == "_index.md"


def navigation_paths(wiki_dir: Path, pages: list[Page]) -> dict[str, str]:
    """Resolve vault-relative catalog paths without collapsing duplicate filenames."""
    paths: dict[str, str] = {}
    for page in pages:
        if is_navigation_page(page):
            relative = Path(page.path).relative_to(wiki_dir)
            paths[relative.as_posix()] = page.slug
            paths[relative.with_suffix("").as_posix()] = page.slug
    return paths


def _is_wiki_page(path: Path, wiki_dir: Path) -> bool:
    rel = path.relative_to(wiki_dir)
    if path.name in ("index.md", "log.md"):
        return False
    excluded_dirs = {"graph", "render", "outputs"}
    return not any(part in excluded_dirs or part.startswith(".") for part in rel.parts[:-1])


# Frontmatter keys that produce typed edges (relation = key name)
EDGE_KEYS = {
    "depends_on", "dependents", "affects", "implements", "consumes",
    "service", "consumers", "supersedes", "superseded_by", "supports",
    "extends", "tested_by", "contradicts", "inspired_by", "addresses_gap",
    "derived_from", "invalidates", "target_module", "defined_in",
    "belongs_to", "owned_by", "distilled_from", "tracks_metric", "persona",
    "source", "sources",
}

SERVICE_DIRS = {"services", "repos", "repositories", "systems", "bounded-contexts", "applications"}
MODULE_DIRS = {"components", "core", "ports", "domains", "adapters", "infrastructure"}
FEATURE_DIRS = {"features", "flows", "use-cases", "application"}
DOCUMENT_DIRS = {
    "decisions", "specs", "concepts", "apis", "entities", "papers", "summaries",
    "topics", "claims", "experiments", "ideas", "foundations", "metrics", "security",
}
CLUSTER_RELATION_KEYS = {
    "belongs_to", "owned_by", "affects", "implements", "service", "target_module",
    "defined_in", "depends_on",
}
FEATURE_CLUSTER_KEYS = {"implements", "target_module", "belongs_to", "affects", "service"}
MODULE_OWNER_KEYS = {"belongs_to", "owned_by", "service", "defined_in"}


def coerce_targets(value) -> list[str]:
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return []
        return [s for s in WIKILINK_RE.findall(stripped)] or ([stripped] if not stripped.startswith("[") else [])
    if isinstance(value, list):
        out: list[str] = []
        for v in value:
            out.extend(coerce_targets(v))
        return out
    return []


_coerce_targets = coerce_targets


def collect_edges(wiki_dir: Path) -> list[Edge]:
    """Derive current typed edges without writing generated artifacts."""
    edges: list[Edge] = []
    pages = scan_wiki(wiki_dir)
    paths = navigation_paths(wiki_dir, pages)
    for page in pages:
        for key, value in page.frontmatter.items():
            if key not in EDGE_KEYS:
                continue
            for target in coerce_targets(value):
                edges.append(Edge(source=page.slug, target=paths.get(target, target), relation=key))
    return edges


def rebuild_edges(wiki_dir: Path) -> list[Edge]:
    edges = collect_edges(wiki_dir)
    out_path = wiki_dir / "graph" / "edges.jsonl"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(e.to_jsonl() for e in edges) + ("\n" if edges else ""))
    return edges


def page_role(wiki_dir: Path, page: Page) -> str:
    """Return graph role for lint/status cluster checks."""
    rel = Path(page.path).relative_to(wiki_dir)
    dirs = set(rel.parts[:-1])
    first = rel.parts[0] if len(rel.parts) > 1 else ""
    if "contracts" in dirs:
        return "contract"
    if first in SERVICE_DIRS:
        return "service"
    if first == "modules":
        return "module-root"
    if first in MODULE_DIRS:
        return "module"
    if first in FEATURE_DIRS:
        return "feature"
    if first in DOCUMENT_DIRS:
        return "document"
    return "other"


def cluster_relation_targets(page: Page, keys: set[str] | None = None) -> list[str]:
    """Return explicit cluster/ownership targets from frontmatter."""
    selected = keys or CLUSTER_RELATION_KEYS
    targets: list[str] = []
    for key in selected:
        if key not in page.frontmatter:
            continue
        targets.extend(coerce_targets(page.frontmatter[key]))
    return sorted(set(targets))


def cluster_gaps(wiki_dir: Path, page: Page) -> list[str]:
    """Return semantic cluster gaps for a page."""
    if is_navigation_page(page):
        return []
    role = page_role(wiki_dir, page)
    gaps: list[str] = []
    if role == "document" and not cluster_relation_targets(page):
        gaps.append("document has no cluster owner/link; add belongs_to, affects, implements, service, target_module, or defined_in")
    if role == "feature" and not cluster_relation_targets(page, FEATURE_CLUSTER_KEYS):
        gaps.append("feature/flow has no implementation or owner link; add implements, target_module, belongs_to, affects, or service")
    if role == "module" and not cluster_relation_targets(page, MODULE_OWNER_KEYS):
        gaps.append("module/domain/component has no service/repo owner; add belongs_to, owned_by, service, or defined_in")
    if role == "contract":
        if not cluster_relation_targets(page, {"service"}):
            gaps.append("contract has no service owner")
        if not cluster_relation_targets(page, {"consumers"}):
            gaps.append("contract has no consumers")
    return gaps


def read_edges(path: Path) -> list[Edge]:
    if not path.exists():
        return []
    return [Edge(**json.loads(line)) for line in path.read_text().splitlines() if line.strip()]


REVERSE_OF = {
    "depends_on": "dependents",
    "dependents": "depends_on",
    "supersedes": "superseded_by",
    "superseded_by": "supersedes",
    "service": "_provides",  # special: writes section, not frontmatter
    "consumes": "consumers",
    "consumers": "consumes",
    "implements": "_specs",  # special: writes section
    "affects": "decisions",
    "decisions": "affects",
}


def _reverse_of(relation: str) -> str | None:
    return REVERSE_OF.get(relation)


# Context brief and open questions builders

CONTEXT_BRIEF_LIMIT = 8000


def rebuild_context_brief(wiki_dir: Path) -> Path:
    """Build a brief summary of the wiki, including recent log and active pages."""
    pages = scan_wiki(wiki_dir)
    active_claims = [p for p in pages if p.frontmatter.get("status") in ("active", "stable", "accepted")]
    log_path = wiki_dir / "log.md"
    recent_log = ""
    if log_path.exists():
        recent_log = "\n".join(recent_log_entries(log_path.read_text(), 5))
    open_q = collect_open_questions(pages)

    parts = [
        "# Context brief (auto-generated)\n",
        f"## Recent log\n{recent_log}\n",
        f"## Active pages ({len(active_claims)})\n" +
        "\n".join(f"- [[{p.slug}]] — {p.title}" for p in active_claims[:50]),
        f"## Open questions\n{open_q}",
    ]
    out_text = "\n\n".join(parts)
    if len(out_text) > CONTEXT_BRIEF_LIMIT:
        out_text = out_text[:CONTEXT_BRIEF_LIMIT - 100] + "\n\n... (truncated)\n"
    out_path = wiki_dir / "graph" / "context_brief.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(out_text)
    return out_path


def recent_log_entries(text: str, limit: int = 10) -> list[str]:
    """Handle both historical prepended logs and current appended records."""
    entries = [(match.group(1), index, line) for index, line in enumerate(text.splitlines())
               if (match := re.match(r"^## \[(\d{4}-\d{2}-\d{2})\]", line))]
    return [line for _, _, line in sorted(entries, reverse=True)[:limit]]


def rebuild_open_questions(wiki_dir: Path) -> Path:
    """Extract all open questions from the wiki and write to a dedicated file."""
    pages = scan_wiki(wiki_dir)
    text = "# Open questions (auto-generated)\n\n" + collect_open_questions(pages)
    out_path = wiki_dir / "graph" / "open_questions.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text)
    return out_path


OPEN_Q_SECTION_RE = re.compile(r"^## Open questions\s*\n(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)


def collect_open_questions(pages: list[Page]) -> str:
    """Extract all open questions from page bodies and frontmatter."""
    lines: list[str] = []
    for p in pages:
        m = OPEN_Q_SECTION_RE.search(p.body)
        if m:
            for line in m.group(1).splitlines():
                line = line.strip()
                if line.startswith("- ") and len(line) > 2:
                    lines.append(f"- ({p.slug}) {line[2:]}")
        if "open_question" in p.frontmatter:
            v = p.frontmatter["open_question"]
            for q in (v if isinstance(v, list) else [v]):
                lines.append(f"- ({p.slug}) {q}")
    return "\n".join(lines) if lines else "_(none)_\n"


# Engine refresh port: Alpha-Wiki may register its module (allowed direction
# wiki -> governance) so runtime overrides remain effective; governance uses
# the shared implementation when no provider is registered.
_refresh_provider: Any | None = None


def register_document_refresh_provider(provider: Any | None) -> None:
    global _refresh_provider
    _refresh_provider = provider


def refresh_document_graph(wiki_dir: Path) -> None:
    provider = _refresh_provider
    if provider is not None:
        edges = getattr(provider, "rebuild_edges", rebuild_edges)
        brief = getattr(provider, "rebuild_context_brief", rebuild_context_brief)
        questions = getattr(provider, "rebuild_open_questions", rebuild_open_questions)
    else:
        edges, brief, questions = rebuild_edges, rebuild_context_brief, rebuild_open_questions
    edges(wiki_dir)
    brief(wiki_dir)
    questions(wiki_dir)
