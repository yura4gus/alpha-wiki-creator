-- Synthetic negative fixture (owned by AD-08-QA V4 tests): governance role must never write core tables.
GRANT INSERT ON TABLE core.projects TO alphadev_governance;
