-- AlphaDev module schemas (AD-01-DATA-BOUNDARIES).
-- Schemas are owned by the migration/admin principal; runtime module roles
-- receive only USAGE plus explicit table/view/function grants after migrations.
CREATE SCHEMA core;
CREATE SCHEMA governance;
CREATE SCHEMA factory;
CREATE SCHEMA context;
CREATE SCHEMA knowledge;
CREATE SCHEMA quality;
CREATE SCHEMA analytics;
CREATE SCHEMA integrations;

REVOKE ALL ON SCHEMA public FROM PUBLIC;
