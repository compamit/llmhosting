BEGIN;

ALTER TABLE workspaces ADD COLUMN deletion_pending boolean NOT NULL DEFAULT false;

-- Approval history is immutable for a live workspace. Its rows are removed
-- only by the foreign-key cascade from deleting the parent workspace.
CREATE OR REPLACE FUNCTION reject_approval_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF NOT EXISTS (SELECT 1 FROM workspaces WHERE id = OLD.workspace_id) THEN
            RETURN OLD;
        END IF;
    END IF;
    RAISE EXCEPTION 'production approval events are append-only';
END;
$$;

DROP TRIGGER approval_events_append_only ON approval_events;
CREATE TRIGGER approval_events_append_only
    BEFORE UPDATE OR DELETE ON approval_events
    FOR EACH ROW EXECUTE FUNCTION reject_approval_mutation();
CREATE TRIGGER approval_events_no_truncate
    BEFORE TRUNCATE ON approval_events
    FOR EACH STATEMENT EXECUTE FUNCTION reject_approval_mutation();

COMMIT;
