"""Fixture: module cycle member (imports document_worker)."""

from tools import document_worker


def governance_plan() -> str:
    return "plan"


def check() -> str:
    return document_worker.governed()
