"""Fixture: governance module imports Alpha-Wiki knowledge (forbidden cross-context)."""

from tools.wiki_engine import parse


def check() -> str:
    return parse()
