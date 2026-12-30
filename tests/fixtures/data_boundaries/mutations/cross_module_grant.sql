-- Synthetic invalid grant: governance role must never write core tables.
GRANT INSERT ON TABLE core.projects TO alphadev_governance;
