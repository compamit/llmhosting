import asyncio
import hashlib
import json
from pathlib import PurePath

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.core.security import Forbidden, Role, WorkspaceNotFound, WorkspacePolicy
from app.core.storage import create_storage
from app.evidence.extract import extract
from app.evidence.jobs import record_event


async def take_job(engine):
    async with engine.begin() as db:
        row = (await db.execute(text("""
            SELECT j.id, j.workspace_id, j.artifact_id, j.created_by, j.attempt_count, j.max_attempts,
                   a.file_name, a.sha256_checksum
            FROM job_runs j JOIN evidence_artifacts a
                ON a.workspace_id = j.workspace_id AND a.id = j.artifact_id
            WHERE j.job_type = 'artifact_extraction'
              AND (j.status IN ('queued', 'retrying')
                   OR (j.status = 'running' AND j.lease_until <= now()))
            ORDER BY j.created_at, j.id FOR UPDATE OF j SKIP LOCKED LIMIT 1
            """))).one_or_none()
        if row is None:
            return None
        if row.attempt_count >= row.max_attempts:
            await record_failure(db, row, "WORKER_LEASE_EXPIRED", retry=False)
            return None
        await db.execute(
            text("""UPDATE job_runs SET status = 'running', attempt_count = attempt_count + 1,
                       progress_pct = 15, started_at = COALESCE(started_at, now()),
                       lease_until = now() + interval '5 minutes'
                    WHERE id = :job"""),
            {"job": row.id},
        )
        await set_artifact_status(db, row, "running")
        await record_event(db, row.id, "progress", {"status": "running", "progress": 15})
        return row


async def set_artifact_status(db, job, status):
    await db.execute(
        text("UPDATE evidence_artifacts SET processing_status = :status WHERE workspace_id = :wid AND id = :aid"),
        {"status": status, "wid": job.workspace_id, "aid": job.artifact_id},
    )


async def record_failure(db, job, error, *, retry):
    status = "retrying" if retry else "failed"
    await db.execute(
        text("""UPDATE job_runs SET status = :status, lease_until = NULL,
                   finished_at = CASE WHEN :terminal THEN now() ELSE NULL END,
                   error_detail = jsonb_build_object('code', CAST(:error AS text))
                WHERE id = :job"""),
        {"status": status, "terminal": not retry, "error": error, "job": job.id},
    )
    await set_artifact_status(db, job, status)
    await record_event(db, job.id, "progress" if retry else "error", {"status": status, "code": error})


async def process_one(engine, storage, policy=None) -> bool:
    policy = policy or WorkspacePolicy()
    job = await take_job(engine)
    if job is None:
        return False
    error = None
    retryable = False
    try:
        async with engine.connect() as db:
            await policy.require(db, job.created_by, job.workspace_id, Role.contributor)
        data = await storage.read(job.workspace_id, job.artifact_id)
        if hashlib.sha256(data).hexdigest() != job.sha256_checksum:
            error = "STORAGE_CHECKSUM_MISMATCH"
        else:
            extracted = await asyncio.to_thread(extract, PurePath(job.file_name).suffix.lower(), data)
    except (Forbidden, WorkspaceNotFound):
        error = "WORKSPACE_ACCESS_REVOKED"
    except OSError:
        error, retryable = "EVIDENCE_READ_FAILED", True
    except Exception:
        error = "EXTRACTION_FAILED"

    async with engine.begin() as db:
        owner = await db.scalar(
            text("""SELECT id FROM job_runs WHERE id = :job AND status = 'running'
                      AND attempt_count = :attempt AND lease_until > now() FOR UPDATE"""),
            {"job": job.id, "attempt": job.attempt_count + 1},
        )
        if owner is None:
            return True
        if error is None:
            try:
                await policy.require(db, job.created_by, job.workspace_id, Role.contributor)
            except (Forbidden, WorkspaceNotFound):
                error = "WORKSPACE_ACCESS_REVOKED"
        if error is not None:
            retry = retryable and job.attempt_count + 1 < job.max_attempts
            await record_failure(db, job, error, retry=retry)
            return True
        if extracted:
            await db.execute(
                text("""INSERT INTO evidence_references
                            (workspace_id, artifact_id, source_order, locator, extracted_quote, extracted_claim)
                        VALUES (:wid, :aid, :ordinal, CAST(:locator AS jsonb), :quote, CAST(:claim AS jsonb))"""),
                [{"wid": job.workspace_id, "aid": job.artifact_id, "ordinal": ordinal,
                  "locator": json.dumps(item.locator), "quote": item.quote,
                  "claim": json.dumps(item.claim, default=str)}
                 for ordinal, item in enumerate(extracted, 1)],
            )
        await db.execute(
            text("""UPDATE job_runs SET status = 'succeeded', progress_pct = 100,
                       finished_at = now(), lease_until = NULL, error_detail = NULL WHERE id = :job"""),
            {"job": job.id},
        )
        await set_artifact_status(db, job, "succeeded")
        await record_event(db, job.id, "completed", {"status": "succeeded", "reference_count": len(extracted)})
    return True


async def run_worker():
    config = Settings()
    storage = create_storage(config)
    engine = create_async_engine(
        config.database_url.get_secret_value(), pool_pre_ping=True, hide_parameters=True,
    )
    try:
        while True:
            if not await process_one(engine, storage):
                await asyncio.sleep(1)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run_worker())
