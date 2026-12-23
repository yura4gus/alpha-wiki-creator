-- Synthetic invalid write: core module writing governance table.
INSERT INTO governance.canons (canon_id) VALUES ('synthetic-cross-schema');
