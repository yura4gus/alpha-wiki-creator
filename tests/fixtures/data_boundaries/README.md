# AD-01-DATA-BOUNDARIES test fixtures

Synthetic SQL/JSON mutation fixtures used by `tests/unit/test_data_boundaries.py`. They contain no secrets, customer data, credentials, or live system identifiers. Tests copy the real `database/alphadev` tree into an isolated temp repository, apply one fixture mutation, and assert the validator/replay rejects or cleans up as expected.

- `mutations/cross_module_grant.sql` — cross-module INSERT grant.
- `mutations/analytics_factory_write_grant.sql` — analytics role receiving UPDATE on factory.
- `mutations/analytics_base_read_grant.sql` — analytics role SELECT on a base table.
- `mutations/public_grant.sql` — PUBLIC grant.
- `mutations/unqualified_ddl.sql` — unqualified CREATE TABLE.
- `mutations/cross_schema_write.sql` — migration write targeting another module schema.
- `mutations/duplicate_prefix_0001_dup.sql` — duplicate migration prefix content.
- `mutations/unlisted_migration_0002_extra.sql` — migration file not declared in ownership.
- `mutations/replay_failure.sql` — runtime error used to prove disposable cluster cleanup on failure.
- `invalid/ownership_minimal_incomplete.json` — schema-invalid ownership document.
