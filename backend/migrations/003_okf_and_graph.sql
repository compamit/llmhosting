BEGIN;

ALTER TABLE workspaces ADD COLUMN IF NOT EXISTS enterprise_profile jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE evidence_artifacts ADD COLUMN IF NOT EXISTS tabular_profile jsonb NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE assessment_versions
    ADD COLUMN IF NOT EXISTS okf_bundle_uri text,
    ADD COLUMN IF NOT EXISTS graph_sync_revision bigint NOT NULL DEFAULT 0 CHECK (graph_sync_revision >= 0);

CREATE TABLE IF NOT EXISTS kg_snapshots (
    workspace_id uuid NOT NULL,
    version_id uuid NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    PRIMARY KEY (workspace_id, version_id),
    FOREIGN KEY (workspace_id, version_id) REFERENCES assessment_versions (workspace_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS kg_nodes (
    workspace_id uuid NOT NULL,
    version_id uuid NOT NULL,
    node_id text NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (workspace_id, version_id, node_id),
    FOREIGN KEY (workspace_id, version_id) REFERENCES kg_snapshots (workspace_id, version_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS kg_edges (
    workspace_id uuid NOT NULL,
    version_id uuid NOT NULL,
    source_id text NOT NULL,
    target_id text NOT NULL,
    kind text NOT NULL,
    PRIMARY KEY (workspace_id, version_id, source_id, target_id, kind),
    FOREIGN KEY (workspace_id, version_id, source_id) REFERENCES kg_nodes (workspace_id, version_id, node_id) ON DELETE CASCADE,
    FOREIGN KEY (workspace_id, version_id, target_id) REFERENCES kg_nodes (workspace_id, version_id, node_id) ON DELETE CASCADE
);

COMMIT;
