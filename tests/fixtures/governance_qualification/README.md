# AD-08-QA V4 qualification fixtures

All files under `tests/fixtures/governance_qualification/**` are synthetic,
owned by the independent AD-08-QA V4 harness/tests, and are **not real project
evidence, coverage, quality results or acceptance**.

- `evidence_target.txt` / `evidence_*.json`: independent evidence-verifier
  controls (valid exact-SHA fresh component manifest, missing path, stale time,
  wrong SHA, tampered digest, pipeline-only platform PASS claim, docs/folder/
  repo-count architecture PASS claim, missing evidence reference).
- `mutations/cross_module_grant.sql`: negative SQL grant fixture copied into a
  temporary database tree to prove `tools.data_boundaries` rejects an
  unauthorized cross-module write grant.
- `mutations/writable_xplan_state.sql`: marker fixture; tests mutate a temporary
  copy of `database/alphadev/ownership.json` + `core/migrations/0001_init.sql`
  to add a writable X-Plan task-state column and prove rejection.

The harness copies other existing repository fixtures under
`tests/fixtures/{canon_registry,project_standard,data_boundaries,database_governance,architecture_governance,module_architecture,solid_governance,coverage_governance,context_continuity,release_bom,console_ui,ci_governance}/**`
into disposable temporary directories and never edits them.
