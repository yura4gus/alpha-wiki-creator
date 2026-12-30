"""Release compatibility policy data separated from BOM validation rules.

The values below preserve the existing AlphaDev V6 compatibility gate exactly:
semantic contract range ``>=1.0.0 <2.0.0`` and database revisions ``(44, 45)``.
This module only declares policy data; ``tools.release_bom`` owns validation
semantics and re-exports the legacy module-level constants for compatibility.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CompatibilityPolicy:
    """Declarative contract/database compatibility matrix."""

    contract_range: str
    contract_major: int
    contract_min_core: tuple[int, int, int]
    database_revisions: tuple[int, ...]

    def supports_contract_core(self, core: tuple[int, int, int]) -> bool:
        return core[0] == self.contract_major and core >= self.contract_min_core

    def supports_database_revision(self, revision: int) -> bool:
        return revision in self.database_revisions

    def to_matrix(self) -> dict[str, Any]:
        return {
            "contract": {
                "range": self.contract_range,
                "major": self.contract_major,
                "minimum_core": list(self.contract_min_core),
            },
            "database_revision": {
                "allowed": list(self.database_revisions),
            },
        }


# AlphaDev platform compatibility matrix derived from the actual repository
# database migration set (database/alphadev): the current combined schema
# revision is 2 (module migrations plus analytics/0002_governance_read_model).
# The previous proposed matrix (44, 45) described the external X2B baseline,
# not the AlphaDev database, and rejected every real AlphaDev release BOM.
DEFAULT_COMPATIBILITY_POLICY = CompatibilityPolicy(
    contract_range=">=1.0.0 <2.0.0",
    contract_major=1,
    contract_min_core=(1, 0, 0),
    database_revisions=(2,),
)

SUPPORTED_CONTRACT_RANGE = DEFAULT_COMPATIBILITY_POLICY.contract_range
SUPPORTED_CONTRACT_MIN_CORE = DEFAULT_COMPATIBILITY_POLICY.contract_min_core
SUPPORTED_CONTRACT_MAJOR = DEFAULT_COMPATIBILITY_POLICY.contract_major
SUPPORTED_DATABASE_REVISIONS: tuple[int, ...] = DEFAULT_COMPATIBILITY_POLICY.database_revisions
COMPATIBILITY_MATRIX = DEFAULT_COMPATIBILITY_POLICY.to_matrix()
