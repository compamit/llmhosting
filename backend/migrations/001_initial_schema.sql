BEGIN;

-- 1. Users & Identity (Extensible to Enterprise OIDC/SAML SSO)
CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    username VARCHAR(64) UNIQUE NOT NULL,
    email VARCHAR(255) UNIQUE NOT NULL,
    password_hash TEXT, -- Argon2id hash; nullable when federated via SSO/OIDC
    auth_provider VARCHAR(32) NOT NULL DEFAULT 'local', -- local | oidc | saml
    external_subject_id VARCHAR(255),
    full_name VARCHAR(120),
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 2. Workspaces (Minimal Intake: only desired_solution is required)
CREATE TABLE workspaces (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(150) NOT NULL, -- Auto-generated if omitted; editable anytime
    name_is_auto_generated BOOLEAN NOT NULL DEFAULT TRUE,
    desired_solution TEXT NOT NULL, -- Only mandatory assessment input
    org_name VARCHAR(150),
    website_url TEXT,
    industry VARCHAR(100),
    sub_industry VARCHAR(100),
    domain_value_stream VARCHAR(150),
    geographies JSONB NOT NULL DEFAULT '[]',
    cloud_preference VARCHAR(64) DEFAULT 'agnostic',
    created_by UUID REFERENCES users(id),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- 3. Workspace RBAC (Consistent Enforcement Across API, Storage, Workers & Exports)
CREATE TYPE workspace_role AS ENUM ('admin', 'contributor', 'reader');

CREATE TABLE workspace_members (
    workspace_id UUID REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id UUID REFERENCES users(id) ON DELETE CASCADE,
    role workspace_role NOT NULL DEFAULT 'reader',
    added_by UUID REFERENCES users(id),
    added_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (workspace_id, user_id)
);

-- 4. Evidence Artifacts (Uploaded Files & Sanitized Public URLs)
CREATE TABLE evidence_artifacts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID REFERENCES workspaces(id) ON DELETE CASCADE,
    source_kind VARCHAR(32) NOT NULL, -- upload | public_url | public_enrichment
    file_name VARCHAR(255) NOT NULL,
    mime_type VARCHAR(128),
    storage_backend VARCHAR(32) NOT NULL DEFAULT 'local', -- local | s3 | azure_blob
    storage_uri TEXT NOT NULL,
    sha256_checksum VARCHAR(64),
    processing_status VARCHAR(32) DEFAULT 'queued',
    uploaded_by UUID REFERENCES users(id),
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 5. Independently Identifiable Evidence References (Fine-Grained Citations)
CREATE TABLE evidence_references (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID REFERENCES workspaces(id) ON DELETE CASCADE,
    artifact_id UUID REFERENCES evidence_artifacts(id) ON DELETE CASCADE,
    locator JSONB NOT NULL, -- e.g., {"page": 4, "table": "T2", "row": 12} or {"url": "...", "section": "..."}
    extracted_quote TEXT,
    extracted_claim JSONB NOT NULL, -- Structured claim + units + confidence
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 6. Versioned Assessment Snapshots
CREATE TABLE assessment_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID REFERENCES workspaces(id) ON DELETE CASCADE,
    version_label VARCHAR(32) NOT NULL, -- e.g., v1.0, v1.1
    parent_version_id UUID REFERENCES assessment_versions(id),
    current_step INT NOT NULL DEFAULT 1,
    dag_state JSONB NOT NULL, -- Steps 1-8 state using MaterialValue envelopes
    created_by UUID REFERENCES users(id),
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 7. Explicit User Overrides & Audit Trail
CREATE TABLE parameter_overrides (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID REFERENCES workspaces(id) ON DELETE CASCADE,
    version_id UUID REFERENCES assessment_versions(id) ON DELETE CASCADE,
    field_path VARCHAR(255) NOT NULL, -- JSONPath e.g., "step3.workflows[0].peak_concurrency"
    previous_value JSONB,
    new_value JSONB NOT NULL,
    units VARCHAR(32),
    rationale TEXT,
    overridden_by UUID REFERENCES users(id),
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 8. Persistent, Retryable Background Jobs
CREATE TABLE job_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID REFERENCES workspaces(id) ON DELETE CASCADE,
    version_id UUID REFERENCES assessment_versions(id) ON DELETE SET NULL,
    job_type VARCHAR(64) NOT NULL, -- public_enrichment | artifact_extraction | workload_calc | infra_sizing
    status VARCHAR(32) NOT NULL DEFAULT 'queued', -- queued | running | retrying | succeeded | failed
    attempt_count INT NOT NULL DEFAULT 0,
    max_attempts INT NOT NULL DEFAULT 3,
    progress_pct INT NOT NULL DEFAULT 0,
    last_event_cursor BIGINT DEFAULT 0,
    error_detail JSONB,
    created_by UUID REFERENCES users(id),
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 9. Benchmark Imports (Required for Production Readiness Gate 1)
CREATE TABLE benchmark_imports (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID REFERENCES workspaces(id) ON DELETE CASCADE,
    model_id VARCHAR(150) NOT NULL,
    runtime_stack VARCHAR(100) NOT NULL, -- e.g., vLLM 0.6.4 FP8, Azure PTU
    hardware_sku VARCHAR(100) NOT NULL,  -- e.g., 2x H100-80GB PCIe
    metrics JSONB NOT NULL, -- p50/p95/p99 TTFT, TPOT, max_concurrency, sustainable_tps
    source_artifact_id UUID REFERENCES evidence_artifacts(id),
    imported_by UUID REFERENCES users(id),
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 10. Point-in-Time Price Snapshots (Required for Production Readiness Gate 3)
CREATE TABLE price_snapshots (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID REFERENCES workspaces(id) ON DELETE CASCADE,
    provider VARCHAR(64) NOT NULL, -- aws | azure | gcp | openai | anthropic | custom
    region VARCHAR(64) NOT NULL,
    pricing_items JSONB NOT NULL, -- Exact SKUs, hourly GPU rates, PTU/token rates, currency
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ
);

-- 11. Immutable Production Approval Events
CREATE TABLE approval_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id UUID REFERENCES workspaces(id) ON DELETE CASCADE,
    version_id UUID NOT NULL REFERENCES assessment_versions(id),
    benchmark_id UUID NOT NULL REFERENCES benchmark_imports(id),
    price_snapshot_id UUID NOT NULL REFERENCES price_snapshots(id),
    operational_owner_user_id UUID NOT NULL REFERENCES users(id),
    operational_owner_team VARCHAR(120) NOT NULL,
    readiness_checklist JSONB NOT NULL,
    decision VARCHAR(32) NOT NULL DEFAULT 'approved', -- approved | rejected | revoked
    notes TEXT,
    approved_by UUID NOT NULL REFERENCES users(id),
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Composite ownership keys prevent relationships across workspace boundaries.
ALTER TABLE evidence_artifacts ADD UNIQUE (workspace_id, id);
ALTER TABLE assessment_versions ADD UNIQUE (workspace_id, id), ADD UNIQUE (workspace_id, version_label),
    ADD CHECK (current_step BETWEEN 1 AND 8),
    ADD FOREIGN KEY (workspace_id, parent_version_id) REFERENCES assessment_versions (workspace_id, id);
ALTER TABLE evidence_references
    ADD FOREIGN KEY (workspace_id, artifact_id) REFERENCES evidence_artifacts (workspace_id, id) ON DELETE CASCADE;
ALTER TABLE parameter_overrides
    ADD FOREIGN KEY (workspace_id, version_id) REFERENCES assessment_versions (workspace_id, id) ON DELETE CASCADE;
ALTER TABLE job_runs
    ADD FOREIGN KEY (workspace_id, version_id) REFERENCES assessment_versions (workspace_id, id)
        ON DELETE SET NULL (version_id),
    ADD CHECK (progress_pct BETWEEN 0 AND 100),
    ADD CHECK (attempt_count >= 0 AND max_attempts > 0 AND last_event_cursor >= 0);
ALTER TABLE benchmark_imports ADD UNIQUE (workspace_id, id),
    ADD FOREIGN KEY (workspace_id, source_artifact_id) REFERENCES evidence_artifacts (workspace_id, id);
ALTER TABLE price_snapshots ADD UNIQUE (workspace_id, id),
    ADD CHECK (expires_at IS NULL OR expires_at > fetched_at);
ALTER TABLE approval_events
    ADD FOREIGN KEY (workspace_id, version_id) REFERENCES assessment_versions (workspace_id, id),
    ADD FOREIGN KEY (workspace_id, benchmark_id) REFERENCES benchmark_imports (workspace_id, id),
    ADD FOREIGN KEY (workspace_id, price_snapshot_id) REFERENCES price_snapshots (workspace_id, id),
    ADD CHECK (decision IN ('approved', 'rejected', 'revoked'));

-- Workspace ownership must be present even when an optional association is absent.
ALTER TABLE evidence_artifacts ALTER COLUMN workspace_id SET NOT NULL;
ALTER TABLE evidence_references ALTER COLUMN workspace_id SET NOT NULL,
    ALTER COLUMN artifact_id SET NOT NULL;
ALTER TABLE assessment_versions ALTER COLUMN workspace_id SET NOT NULL;
ALTER TABLE parameter_overrides ALTER COLUMN workspace_id SET NOT NULL,
    ALTER COLUMN version_id SET NOT NULL;
ALTER TABLE job_runs ALTER COLUMN workspace_id SET NOT NULL;
ALTER TABLE benchmark_imports ALTER COLUMN workspace_id SET NOT NULL;
ALTER TABLE price_snapshots ALTER COLUMN workspace_id SET NOT NULL;
ALTER TABLE approval_events ALTER COLUMN workspace_id SET NOT NULL;

CREATE INDEX workspace_members_by_user ON workspace_members (user_id, workspace_id);
CREATE INDEX evidence_references_by_artifact ON evidence_references (workspace_id, artifact_id);
CREATE INDEX job_runs_by_workspace ON job_runs (workspace_id, status, created_at);
CREATE INDEX assessment_versions_by_workspace ON assessment_versions (workspace_id, created_at DESC, id DESC);

-- Server-side session state supports refresh rotation and immediate logout.
CREATE TABLE auth_sessions (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    refresh_token_id UUID NOT NULL UNIQUE,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE FUNCTION reject_approval_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'production approval events are append-only';
END;
$$;

CREATE TRIGGER approval_events_append_only
    BEFORE UPDATE OR DELETE OR TRUNCATE ON approval_events
    FOR EACH STATEMENT EXECUTE FUNCTION reject_approval_mutation();

COMMIT;
