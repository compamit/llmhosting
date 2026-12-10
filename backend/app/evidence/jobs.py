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


async def queue_extraction(db: AsyncConnection, workspace, artifact_id: UUID, user_id: UUID) -> UUID:
    job_id = await db.scalar(
        text("""INSERT INTO job_runs (workspace_id, artifact_id, job_type, created_by)
                VALUES (:workspace, :artifact, 'artifact_extraction', :user_id) RETURNING id"""),
        {"workspace": workspace, "artifact": artifact_id, "user_id": user_id},
    )
    await record_event(db, job_id, "progress", {"status": "queued", "progress": 0})
    return job_id
