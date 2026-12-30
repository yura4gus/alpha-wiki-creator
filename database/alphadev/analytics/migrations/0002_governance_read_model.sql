-- analytics: governance telemetry read-model persistence support.
-- Reuses analytics.projection_state (one deterministic projector row whose
-- source_status JSONB holds the normalized alphadev.governance-telemetry/1
-- read model plus provenance) and analytics.project_metrics (per-project
-- governance summary metrics). Adds supporting indexes for dashboard reads.

CREATE INDEX projection_state_status_updated_idx
    ON analytics.projection_state (status, updated_at);

CREATE INDEX project_metrics_metric_status_idx
    ON analytics.project_metrics (metric_id, status);
