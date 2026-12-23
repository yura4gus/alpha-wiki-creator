# AD-08-ARCH-QA test fixtures

Sanitized synthetic fixtures for the independent architecture qualification
harness (`tools/architecture_qualification.py`) and its unit tests.

- `evidence_target.txt` — fixed local file used to verify evidence digests.
- `evidence_valid.json` — valid exact-SHA, fresh, digest-verified component evidence manifest.
- `evidence_missing.json` — manifest referencing a missing file (must be rejected).
- `evidence_stale.json` — manifest with stale timestamps (must be rejected).
- `evidence_wrong_sha.json` — manifest/evidence bound to a different source SHA (must be rejected).
- `evidence_pipeline_only_claim.json` — pipeline/test-count-only platform PASS claim (must be rejected).
- `evidence_docs_folder_claim.json` — docs/folder-name/repository-count architecture PASS claim (must be rejected).
- `release_bom_invalid.json` — invalid draft/test BOM (invalid SHA and unpinned dependency; must be rejected).

These are test fixtures only; they are not real project evidence, coverage, architecture
compliance or platform qualification.
