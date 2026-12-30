"""Fixture: standalone clean module within its bounded context."""

from tools._models import Page


def parse(page: Page) -> str:
    return page.slug
