-- Synthetic invalid grant: analytics must not write source module tables.
GRANT SELECT, UPDATE ON TABLE factory.runs TO alphadev_analytics;
