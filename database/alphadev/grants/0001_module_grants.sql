-- AlphaDev least-privilege grants (AD-01-DATA-BOUNDARIES).
-- Applied after roles, schemas and all module migrations.
-- Rules: runtime module roles never receive cross-module DML; analytics reads
-- source modules only through module-owned v_analytics_* views; PUBLIC gets nothing.

REVOKE ALL ON SCHEMA core FROM PUBLIC;
REVOKE ALL ON SCHEMA governance FROM PUBLIC;
REVOKE ALL ON SCHEMA factory FROM PUBLIC;
REVOKE ALL ON SCHEMA context FROM PUBLIC;
REVOKE ALL ON SCHEMA knowledge FROM PUBLIC;
REVOKE ALL ON SCHEMA quality FROM PUBLIC;
REVOKE ALL ON SCHEMA analytics FROM PUBLIC;
REVOKE ALL ON SCHEMA integrations FROM PUBLIC;

REVOKE ALL ON ALL TABLES IN SCHEMA core FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA governance FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA factory FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA context FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA knowledge FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA quality FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA analytics FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA integrations FROM PUBLIC;

REVOKE ALL ON FUNCTION quality.assert_acceptance_integrity() FROM PUBLIC;
REVOKE ALL ON FUNCTION analytics.refresh_project_metrics(text) FROM PUBLIC;

-- Schema usage: own module role plus read-only analytics where views are exposed.
GRANT USAGE ON SCHEMA core TO alphadev_core;
GRANT USAGE ON SCHEMA governance TO alphadev_governance;
GRANT USAGE ON SCHEMA factory TO alphadev_factory;
GRANT USAGE ON SCHEMA context TO alphadev_context;
GRANT USAGE ON SCHEMA knowledge TO alphadev_knowledge;
GRANT USAGE ON SCHEMA quality TO alphadev_quality;
GRANT USAGE ON SCHEMA analytics TO alphadev_analytics;
GRANT USAGE ON SCHEMA integrations TO alphadev_integrations;

GRANT USAGE ON SCHEMA core TO alphadev_analytics;
GRANT USAGE ON SCHEMA governance TO alphadev_analytics;
GRANT USAGE ON SCHEMA factory TO alphadev_analytics;
GRANT USAGE ON SCHEMA context TO alphadev_analytics;
GRANT USAGE ON SCHEMA knowledge TO alphadev_analytics;
GRANT USAGE ON SCHEMA quality TO alphadev_analytics;
GRANT USAGE ON SCHEMA integrations TO alphadev_analytics;

-- core
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE core.projects TO alphadev_core;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE core.repositories TO alphadev_core;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE core.external_task_refs TO alphadev_core;
GRANT SELECT ON TABLE core.v_analytics_projects TO alphadev_core;
GRANT SELECT ON TABLE core.v_analytics_task_refs TO alphadev_core;
GRANT SELECT ON TABLE core.v_analytics_projects TO alphadev_analytics;
GRANT SELECT ON TABLE core.v_analytics_task_refs TO alphadev_analytics;

-- governance
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE governance.canons TO alphadev_governance;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE governance.contracts TO alphadev_governance;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE governance.contract_revisions TO alphadev_governance;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE governance.consumers TO alphadev_governance;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE governance.checks TO alphadev_governance;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE governance.exceptions TO alphadev_governance;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE governance.evidence_refs TO alphadev_governance;
GRANT SELECT ON TABLE governance.v_analytics_canons TO alphadev_governance;
GRANT SELECT ON TABLE governance.v_analytics_evidence_refs TO alphadev_governance;
GRANT SELECT ON TABLE governance.v_analytics_canons TO alphadev_analytics;
GRANT SELECT ON TABLE governance.v_analytics_evidence_refs TO alphadev_analytics;

-- factory
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE factory.model_profiles TO alphadev_factory;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE factory.roles TO alphadev_factory;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE factory.agents TO alphadev_factory;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE factory.teams TO alphadev_factory;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE factory.team_members TO alphadev_factory;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE factory.runs TO alphadev_factory;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE factory.sessions TO alphadev_factory;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE factory.acceptance_refs TO alphadev_factory;
GRANT SELECT ON TABLE factory.v_analytics_agents TO alphadev_factory;
GRANT SELECT ON TABLE factory.v_analytics_runs TO alphadev_factory;
GRANT SELECT ON TABLE factory.v_analytics_sessions TO alphadev_factory;
GRANT SELECT ON TABLE factory.v_analytics_agents TO alphadev_analytics;
GRANT SELECT ON TABLE factory.v_analytics_runs TO alphadev_analytics;
GRANT SELECT ON TABLE factory.v_analytics_sessions TO alphadev_analytics;

-- context
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE context.checkpoints TO alphadev_context;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE context.context_snapshots TO alphadev_context;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE context.git_cursors TO alphadev_context;
GRANT SELECT ON TABLE context.v_analytics_checkpoints TO alphadev_context;
GRANT SELECT ON TABLE context.v_analytics_snapshots TO alphadev_context;
GRANT SELECT ON TABLE context.v_analytics_checkpoints TO alphadev_analytics;
GRANT SELECT ON TABLE context.v_analytics_snapshots TO alphadev_analytics;

-- knowledge
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE knowledge.documents TO alphadev_knowledge;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE knowledge.revisions TO alphadev_knowledge;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE knowledge.provenance TO alphadev_knowledge;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE knowledge.known_errors TO alphadev_knowledge;
GRANT SELECT ON TABLE knowledge.v_analytics_documents TO alphadev_knowledge;
GRANT SELECT ON TABLE knowledge.v_analytics_known_errors TO alphadev_knowledge;
GRANT SELECT ON TABLE knowledge.v_analytics_documents TO alphadev_analytics;
GRANT SELECT ON TABLE knowledge.v_analytics_known_errors TO alphadev_analytics;

-- quality
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE quality.quality_receipts TO alphadev_quality;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE quality.metric_results TO alphadev_quality;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE quality.critical_gate_results TO alphadev_quality;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE quality.test_runs TO alphadev_quality;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE quality.coverage_reports TO alphadev_quality;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE quality.acceptance_evidence TO alphadev_quality;
GRANT SELECT ON TABLE quality.v_analytics_receipts TO alphadev_quality;
GRANT SELECT ON TABLE quality.v_analytics_test_runs TO alphadev_quality;
GRANT SELECT ON TABLE quality.v_analytics_receipts TO alphadev_analytics;
GRANT SELECT ON TABLE quality.v_analytics_test_runs TO alphadev_analytics;
GRANT EXECUTE ON FUNCTION quality.assert_acceptance_integrity() TO alphadev_quality;

-- analytics (read-model projections owned by the analytics module)
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE analytics.projection_state TO alphadev_analytics;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE analytics.project_metrics TO alphadev_analytics;
GRANT SELECT ON TABLE analytics.v_project_metric_consistency TO alphadev_analytics;
GRANT EXECUTE ON FUNCTION analytics.refresh_project_metrics(text) TO alphadev_analytics;

-- integrations
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE integrations.external_bindings TO alphadev_integrations;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE integrations.webhook_events TO alphadev_integrations;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE integrations.ingestion_events TO alphadev_integrations;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE integrations.ingestion_cursors TO alphadev_integrations;
GRANT SELECT ON TABLE integrations.v_analytics_cursor_health TO alphadev_integrations;
GRANT SELECT ON TABLE integrations.v_analytics_cursor_health TO alphadev_analytics;
