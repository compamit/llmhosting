BEGIN;

ALTER TABLE assessment_versions ADD COLUMN IF NOT EXISTS evidence_revision bigint NOT NULL DEFAULT 0;
ALTER TABLE job_runs ADD COLUMN IF NOT EXISTS base_revision bigint;
ALTER TABLE evidence_artifacts ADD COLUMN IF NOT EXISTS source_url text;
ALTER TABLE kg_edges ADD COLUMN IF NOT EXISTS source_ref_ids jsonb NOT NULL DEFAULT '[]'::jsonb;

CREATE TABLE IF NOT EXISTS version_evidence (
    workspace_id uuid NOT NULL,
    version_id uuid NOT NULL,
    artifact_id uuid NOT NULL,
    PRIMARY KEY (version_id, artifact_id),
    FOREIGN KEY (workspace_id, version_id) REFERENCES assessment_versions (workspace_id, id) ON DELETE CASCADE,
    FOREIGN KEY (workspace_id, artifact_id) REFERENCES evidence_artifacts (workspace_id, id) ON DELETE CASCADE
);

-- Preserve visibility for evidence ingested before uploads could target a scenario.
INSERT INTO version_evidence (workspace_id, version_id, artifact_id)
SELECT v.workspace_id, v.id, a.id
FROM assessment_versions v JOIN evidence_artifacts a ON a.workspace_id = v.workspace_id
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS okf_snapshots (
    workspace_id uuid NOT NULL,
    version_id uuid NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    storage_id uuid NOT NULL,
    graph jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (version_id, revision),
    FOREIGN KEY (workspace_id, version_id) REFERENCES assessment_versions (workspace_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS knowledge_jobs_ready ON job_runs (created_at, id)
    WHERE job_type IN ('public_enrichment', 'okf_synthesis', 'graph_projection') AND status IN ('queued', 'retrying', 'running');

COMMIT;
