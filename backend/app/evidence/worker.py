import asyncio
import hashlib
import json
from pathlib import PurePath
from uuid import uuid5

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.core.security import Forbidden, Role, WorkspaceNotFound, WorkspacePolicy
from app.core.storage import create_storage
from app.evidence.crawler import crawl_site
from app.evidence.extract import extract, profile_tables, structural_scope
from app.evidence.graph_store import create_graph_store
from app.evidence.jobs import record_event
from app.evidence.knowledge import advance_evidence, prepare_synthesis, project_graph, publish_synthesis


async def take_job(engine, *, knowledge):
    async with engine.begin() as db:
        row = (await db.execute(text("""
            SELECT j.id, j.workspace_id, j.version_id, j.artifact_id, j.created_by, j.attempt_count,
                   j.max_attempts, j.job_type, j.base_revision, a.file_name, a.sha256_checksum, a.source_url
            FROM job_runs j LEFT JOIN evidence_artifacts a
                ON a.workspace_id = j.workspace_id AND a.id = j.artifact_id
            JOIN workspaces w ON w.id = j.workspace_id
            WHERE NOT w.deletion_pending
              AND ((j.job_type = 'artifact_extraction' AND a.id IS NOT NULL)
                   OR (:knowledge AND (j.job_type IN ('okf_synthesis', 'graph_projection')
                       OR (j.job_type = 'public_enrichment' AND a.source_url IS NOT NULL))))
              AND (j.status IN ('queued', 'retrying')
                   OR (j.status = 'running' AND j.lease_until <= now()))
            ORDER BY (j.job_type IN ('okf_synthesis', 'graph_projection')), j.created_at, j.id
            FOR UPDATE OF j SKIP LOCKED LIMIT 1
            """), {"knowledge": knowledge})).one_or_none()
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


async def process_one(engine, storage, policy=None, *, graph_store=None, settings=None) -> bool:
    policy = policy or WorkspacePolicy()
    job = await take_job(engine, knowledge=graph_store is not None)
    if job is None:
        return False
    error = None
    retryable = False
    profiles = []
    extracted = []
    prepared = None
    try:
        async with engine.connect() as db:
            await policy.require(db, job.created_by, job.workspace_id, Role.contributor)
        if job.job_type == "artifact_extraction":
            data = await storage.read(job.workspace_id, job.artifact_id)
            if hashlib.sha256(data).hexdigest() != job.sha256_checksum:
                error = "STORAGE_CHECKSUM_MISMATCH"
            else:
                suffix = PurePath(job.file_name).suffix.lower()
                extracted = await asyncio.to_thread(extract, suffix, data, settings)
                profiles = await asyncio.to_thread(profile_tables, extracted)
        elif job.job_type == "public_enrichment":
            async with asyncio.timeout(150):
                extracted = await crawl_site(job.source_url)
        elif job.job_type == "okf_synthesis":
            async with asyncio.timeout(240):
                prepared = await prepare_synthesis(engine, job, settings)
    except (Forbidden, WorkspaceNotFound):
        error = "WORKSPACE_ACCESS_REVOKED"
    except (OSError, httpx.TransportError, TimeoutError):
        error, retryable = "EVIDENCE_READ_FAILED", True
    except httpx.HTTPStatusError as exc:
        error, retryable = "SYNTHESIS_PROVIDER_FAILED", exc.response.status_code in {429, 500, 502, 503, 504}
    except Exception:
        error = "EXTRACTION_FAILED"

    async with engine.begin() as db:
        workspace = await db.scalar(text("""
            SELECT id FROM workspaces WHERE id = :id AND NOT deletion_pending FOR UPDATE
        """), {"id": job.workspace_id})
        if workspace is None:
            return True
        owner = await db.scalar(
            text("""SELECT id FROM job_runs WHERE id = :job AND status = 'running'
                      AND attempt_count = :attempt AND lease_until > now() FOR UPDATE"""),
            {"job": job.id, "attempt": job.attempt_count + 1},
        )
        if owner is None:
            return True
        if job.version_id is not None:
            version = (await db.execute(text("""
                SELECT v.evidence_revision, v.dag_state, EXISTS
                  (SELECT 1 FROM approval_events a WHERE a.version_id = v.id) AS approved
                FROM assessment_versions v WHERE v.workspace_id = :ws AND v.id = :ver
                FOR NO KEY UPDATE
            """), {"ws": job.workspace_id, "ver": job.version_id})).one_or_none()
        else:
            version = None
        if error is None:
            try:
                await policy.require(db, job.created_by, job.workspace_id, Role.contributor)
            except (Forbidden, WorkspaceNotFound):
                error = "WORKSPACE_ACCESS_REVOKED"
        if error is not None:
            retry = retryable and job.attempt_count + 1 < job.max_attempts
            await record_failure(db, job, error, retry=retry)
            return True
        if job.artifact_id is not None and version is not None and version.approved:
            await record_failure(db, job, "SCENARIO_APPROVED", retry=False)
            return True
        elif job.base_revision is not None and (
            version is None or version.evidence_revision != job.base_revision
            or (version.approved and job.job_type == "okf_synthesis")
        ):
            await complete_job(db, job, {"outcome": "superseded"})
            return True
        if job.job_type in {"okf_synthesis", "graph_projection"}:
            try:
                async with db.begin_nested():
                    if job.job_type == "okf_synthesis":
                        await publish_synthesis(db, storage, job, version, prepared)
                    else:
                        async with asyncio.timeout(45):
                            await project_graph(db, graph_store, job)
            except Exception:
                await record_failure(db, job, "KNOWLEDGE_PUBLISH_FAILED",
                                     retry=job.attempt_count + 1 < job.max_attempts)
                return True
            await complete_job(db, job, {"revision": job.base_revision})
            return True
        if extracted:
            values = []
            preview_id = None
            for ordinal, item in enumerate(extracted, 1):
                kind = item.claim["kind"]
                if kind != "ocr_text":
                    preview_id = None
                if item.preview:
                    preview_id = uuid5(job.artifact_id, f"preview:{hashlib.sha256(item.preview).hexdigest()}")
                    try:
                        await storage.put(job.workspace_id, preview_id, item.preview)
                    except FileExistsError:
                        pass
                    except OSError:
                        await record_failure(db, job, "VISUAL_PREVIEW_WRITE_FAILED",
                                             retry=job.attempt_count + 1 < job.max_attempts)
                        return True
                claim = {**item.claim, "preview_id": str(preview_id)} if preview_id else item.claim
                values.append({"wid": job.workspace_id, "aid": job.artifact_id, "ordinal": ordinal,
                               "locator": json.dumps(item.locator), "quote": item.quote,
                               "claim": json.dumps(claim, default=str)})
            await db.execute(
                text("""INSERT INTO evidence_references
                            (workspace_id, artifact_id, source_order, locator, extracted_quote, extracted_claim)
                        VALUES (:wid, :aid, :ordinal, CAST(:locator AS jsonb), :quote, CAST(:claim AS jsonb))"""),
                values,
            )
        await db.execute(
            text("""UPDATE evidence_artifacts SET processing_status = 'succeeded',
                    tabular_profile = CAST(:profile AS jsonb) WHERE workspace_id = :wid AND id = :aid"""),
            {"profile": json.dumps(profiles, default=str), "wid": job.workspace_id, "aid": job.artifact_id},
        )
        if version is not None and not version.approved:
            await advance_evidence(db, job.workspace_id, job.version_id, job.created_by)
        units = {structural_scope(item.locator): item.claim["triage"] for item in extracted if "triage" in item.claim}
        await complete_job(db, job, {"reference_count": len(extracted), "triage": {
            "classified_units": len(units), "table_blocks": len(profiles),
            "high_signal_units": sum(value not in {"COVER_OR_TOC", "LEGAL_BOILERPLATE"} for value in units.values()),
            "cover_units_skipped": sum(value == "COVER_OR_TOC" for value in units.values()),
        }})
    return True


async def complete_job(db, job, details):
    await db.execute(
        text("""UPDATE job_runs SET status = 'succeeded', progress_pct = 100,
                   finished_at = now(), lease_until = NULL, error_detail = NULL WHERE id = :job"""),
        {"job": job.id},
    )
    await record_event(db, job.id, "completed", {"status": "succeeded", **details})


async def run_worker():
    config = Settings()
    storage = create_storage(config)
    engine = create_async_engine(
        config.database_url.get_secret_value(), pool_pre_ping=True, hide_parameters=True,
    )
    try:
        graph_store = await create_graph_store(config, engine)
        try:
            while True:
                if not await process_one(engine, storage, graph_store=graph_store, settings=config):
                    await asyncio.sleep(1)
        finally:
            await graph_store.close()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run_worker())
