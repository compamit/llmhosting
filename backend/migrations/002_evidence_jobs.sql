BEGIN;

ALTER TABLE job_runs ADD COLUMN artifact_id UUID;
ALTER TABLE job_runs ADD COLUMN lease_until TIMESTAMPTZ;
ALTER TABLE evidence_references ADD COLUMN source_order INTEGER;
ALTER TABLE job_runs ADD FOREIGN KEY (workspace_id, artifact_id)
    REFERENCES evidence_artifacts (workspace_id, id) ON DELETE CASCADE;

CREATE UNIQUE INDEX one_active_extraction_per_artifact
    ON job_runs (artifact_id)
    WHERE job_type = 'artifact_extraction' AND status IN ('queued', 'running', 'retrying');

CREATE TABLE job_events (
    job_id UUID NOT NULL REFERENCES job_runs (id) ON DELETE CASCADE,
    cursor BIGINT NOT NULL CHECK (cursor > 0),
    event_type TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (job_id, cursor)
);

COMMIT;
