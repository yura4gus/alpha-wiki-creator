-- Synthetic invalid grant: PUBLIC must never receive table access.
GRANT SELECT ON TABLE core.projects TO PUBLIC;
