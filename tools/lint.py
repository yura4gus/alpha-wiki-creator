"""Wiki structural lint. Pure Python, no LLM.

The deterministic checks live in the shared governance validation module
(``tools.document_validation``) so canonical document maintenance and Alpha-Wiki
lint share one implementation. This module keeps the CLI, safe-fix writer and
backward-compatible re-exports.
"""
from __future__ import annotations

from pathlib import Path

import click

from tools._models import LintFinding, LintSeverity
from tools.document_validation import (
    _load_config,
    check_agentops_state,
    check_broken_wikilinks,
    check_cluster_links,
    check_dependency_rules,
    check_duplicate_slugs,
    check_missing_reverse_links,
    check_orphans,
    check_required_frontmatter,
    run_all_checks,
)
from tools.document_primitives import REVERSE_OF


def apply_fixes(findings: list[LintFinding], wiki_dir: Path) -> int:
    """Applies safe fixes; returns count of fixes applied."""
    from tools.wiki_engine import add_edge

    fixed = 0
    for f in findings:
        if not f.fix_available:
            continue
        if f.check == "missing-reverse-link":
            # Parse: "<tgt-slug>.<reverse> missing reverse for <src-slug>.<key>"
            try:
                tgt_part, _, src_part = f.message.replace("missing reverse for ", "").partition(" ")
                tgt_slug, _, _ = tgt_part.partition(".")
                src_slug, _, key = src_part.partition(".")
                add_edge(wiki_dir, source=tgt_slug, target=src_slug,
                         relation=_lookup_reverse(key), bidirectional=False)
                fixed += 1
            except Exception:
                continue
    return fixed


def _lookup_reverse(key: str) -> str:
    return REVERSE_OF.get(key, key)


@click.command()
@click.option("--wiki-dir", type=click.Path(path_type=Path, exists=True), required=True)
@click.option("--fix", is_flag=True, help="Apply safe fixes in place.")
@click.option("--suggest", is_flag=True, help="Print suggestions but don't write.")
@click.option("--dry-run", is_flag=True, help="Run checks, exit nonzero if any errors found.")
@click.option("--config", type=click.Path(path_type=Path, exists=True),
              help="Path to alpha-wiki config (preset+overlay merged) for schema.")
def cli(wiki_dir: Path, fix: bool, suggest: bool, dry_run: bool, config: Path | None):
    schema, dir_to_type, dep_rules = _load_config(config)
    findings = run_all_checks(wiki_dir, schema, dir_to_type, dep_rules)
    errors = [f for f in findings if f.severity == LintSeverity.ERROR]
    warnings = [f for f in findings if f.severity == LintSeverity.WARNING]

    if fix:
        n = apply_fixes(findings, wiki_dir)
        click.echo(f"applied {n} fix(es); re-running checks...")
        findings = run_all_checks(wiki_dir, schema, dir_to_type, dep_rules)
        errors = [f for f in findings if f.severity == LintSeverity.ERROR]
        warnings = [f for f in findings if f.severity == LintSeverity.WARNING]

    for f in findings:
        icon = "ERROR" if f.severity == LintSeverity.ERROR else "WARN"
        click.echo(f"{icon} [{f.check}] {f.file}: {f.message}")
        if suggest and f.suggested_fix:
            click.echo(f"   -> {f.suggested_fix}")

    click.echo(f"\nsummary: {len(errors)} error(s), {len(warnings)} warning(s)")
    if errors:
        raise SystemExit(1)
    if dry_run and warnings:
        raise SystemExit(2)


if __name__ == "__main__":
    cli()
