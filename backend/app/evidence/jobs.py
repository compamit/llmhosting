import json
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


TERMINAL_STATES = {"succeeded", "failed"}


async def record_event(db: AsyncConnection, job_id: UUID, kind: str, payload: dict) -> None:
    await db.execute(
        text("""WITH advanced AS (
                    UPDATE job_runs SET last_event_cursor = last_event_cursor + 1
                    WHERE id = :job RETURNING last_event_cursor
                )
                INSERT INTO job_events (job_id, cursor, event_type, payload)
                SELECT :job, last_event_cursor, :kind, CAST(:payload AS jsonb) FROM advanced"""),
        {"job": job_id, "kind": kind, "payload": json.dumps(payload)},
    )


async def queue_job(db: AsyncConnection, workspace: UUID, version_id: UUID, user_id: UUID,
                    kind: str, *, artifact_id: UUID | None = None, revision: int | None = None) -> UUID:
    job_id = await db.scalar(
        text("""INSERT INTO job_runs (workspace_id, version_id, artifact_id, job_type, created_by, base_revision)
                VALUES (:workspace, :version, :artifact, :kind, :user_id, :revision) RETURNING id"""),
        {"workspace": workspace, "version": version_id, "artifact": artifact_id,
         "user_id": user_id, "kind": kind, "revision": revision},
    )
    await record_event(db, job_id, "progress", {"status": "queued", "progress": 0})
    return job_id


async def queue_public_evidence(db, workspace_id, version_id, user_id, url):
    active = (await db.execute(text("""
        SELECT a.id AS artifact_id, j.id AS job_id
        FROM version_evidence ve JOIN evidence_artifacts a
          ON a.workspace_id = ve.workspace_id AND a.id = ve.artifact_id
        JOIN job_runs j ON j.workspace_id = a.workspace_id AND j.artifact_id = a.id
        WHERE ve.workspace_id = :ws AND ve.version_id = :ver AND a.source_url = :url
          AND j.job_type = 'public_enrichment' AND j.status IN ('queued', 'running', 'retrying')
        ORDER BY j.created_at DESC, j.id LIMIT 1
    """), {"ws": workspace_id, "ver": version_id, "url": url})).one_or_none()
    if active is not None:
        return active.artifact_id, active.job_id
    artifact = await db.scalar(text("""
        INSERT INTO evidence_artifacts (workspace_id, source_kind, file_name, mime_type, storage_uri, source_url, uploaded_by)
        VALUES (:ws, 'public_url', :name, 'text/plain', '', :url, :user) RETURNING id
    """), {"ws": workspace_id, "name": url[:255], "url": url, "user": user_id})
    await link_evidence(db, workspace_id, version_id, artifact)
    job = await queue_job(db, workspace_id, version_id, user_id, "public_enrichment", artifact_id=artifact)
    return artifact, job


async def link_evidence(db, workspace_id, version_id, artifact_id):
    await db.execute(text("""
        INSERT INTO version_evidence (workspace_id, version_id, artifact_id) VALUES (:ws, :ver, :artifact)
    """), {"ws": workspace_id, "ver": version_id, "artifact": artifact_id})
