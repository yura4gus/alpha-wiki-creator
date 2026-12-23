"""Fixture: module cycle member (imports document_maintenance)."""

from tools import document_maintenance


def governed() -> str:
    return document_maintenance.governance_plan()
