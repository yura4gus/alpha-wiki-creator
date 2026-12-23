-- Synthetic invalid grant: analytics may only read module-owned views.
GRANT SELECT ON TABLE factory.runs TO alphadev_analytics;
