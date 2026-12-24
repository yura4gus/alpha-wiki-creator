"""Compatibility re-export of shared document model primitives.

The models moved to ``tools.document_primitives`` so canonical document
governance and Alpha-Wiki share one definition. Existing imports from
``tools._models`` remain valid.
"""
from __future__ import annotations

from tools.document_primitives import Edge, LintFinding, LintSeverity, Page

__all__ = ["Edge", "LintFinding", "LintSeverity", "Page"]
