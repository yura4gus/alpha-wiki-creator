"""Fixture: lower-layer wiki module imports higher-layer platform composition."""

from scripts.bootstrap import bootstrap


def parse() -> str:
    return bootstrap()
