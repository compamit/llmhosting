import asyncio
import hashlib
import json
import re
from pathlib import PurePath
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Request
from sqlalchemy import text
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.responses import Response, StreamingResponse

from app.api.auth import ACCESS_COOKIE
from app.core.security import Forbidden, Role, Unauthenticated, WorkspaceNotFound, active_user, read_token
from app.evidence import EXTENSIONS
from app.evidence.jobs import TERMINAL_STATES, queue_extraction


router = APIRouter(prefix="/api/v1", tags=["evidence"])
MAX_UPLOAD_BYTES = 20 * 1024**2


async def authorize(request: Request, db, workspace: UUID, role: Role) -> UUID:
    claims = read_token(request.app.state.settings, request.cookies.get(ACCESS_COOKIE), "access")
    user = await active_user(db, claims)
    try:
        await request.app.state.policy.require(db, user, workspace, role)
    except WorkspaceNotFound:
        raise HTTPException(404, "Workspace not found") from None
    except Forbidden:
        raise HTTPException(403, "Insufficient workspace role") from None
    return user


async def upload_stream(request: Request):
    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > MAX_UPLOAD_BYTES + 16_384:
            raise MultiPartException("Upload exceeds the size limit")
        yield chunk


@router.post("/workspaces/{workspace_id}/artifacts", status_code=202)
async def upload(workspace_id: UUID, request: Request):
    state = request.app.state
    async with state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.contributor)
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "multipart/form-data":
        raise HTTPException(415, "A multipart file upload is required")
    parser = MultiPartParser(request.headers, upload_stream(request), max_files=1, max_fields=0)
    try:
        form = await parser.parse()
    except MultiPartException as error:
        code = 413 if error.message == "Upload exceeds the size limit" else 400
        raise HTTPException(code, error.message) from None
    try:
        item = form.get("file")
        if not isinstance(item, UploadFile) or not item.filename:
            raise HTTPException(400, "A file field is required")
        filename = PurePath(item.filename.replace("\\", "/")).name
        suffix = PurePath(filename).suffix.lower()
        if suffix not in EXTENSIONS or len(filename) > 255 or any(ord(char) < 32 for char in filename):
            raise HTTPException(415, "Unsupported evidence filename or extension")
        data = await item.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "Upload exceeds the size limit")
        if not data:
            raise HTTPException(400, "Evidence file is empty")
        mime = (item.content_type or "application/octet-stream")[:128]
    finally:
        await form.close()

    artifact_id = uuid4()
    await state.storage.put(workspace_id, artifact_id, data)
    try:
        async with state.db.begin() as db:
            user_id = await authorize(request, db, workspace_id, Role.contributor)
            await db.execute(
                text("""INSERT INTO evidence_artifacts
                            (id, workspace_id, source_kind, file_name, mime_type,
                             storage_uri, sha256_checksum, uploaded_by)
                        VALUES (:id, :workspace, 'upload', :filename, :mime, :uri, :sha, :user_id)"""),
                {"id": artifact_id, "workspace": workspace_id, "filename": filename, "mime": mime,
                 "uri": f"{workspace_id}/{artifact_id}", "sha": hashlib.sha256(data).hexdigest(),
                 "user_id": user_id},
            )
            job_id = await queue_extraction(db, workspace_id, artifact_id, user_id)
    except Exception:
        await state.storage.remove(workspace_id, artifact_id)
        raise
    return {"artifact_id": artifact_id, "job_id": job_id, "status": "queued"}


@router.get("/workspaces/{workspace_id}/artifacts")
async def list_artifacts(workspace_id: UUID, request: Request, offset: int = 0):
    if offset < 0:
        raise HTTPException(422, "Offset must be nonnegative")
    async with request.app.state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.reader)
        rows = await db.execute(
            text("""SELECT a.id, a.file_name, a.mime_type, a.sha256_checksum, a.processing_status,
                           a.created_at, latest.id AS job_id
                    FROM evidence_artifacts a
                    LEFT JOIN LATERAL (
                        SELECT j.id FROM job_runs j WHERE j.workspace_id = a.workspace_id
                          AND j.artifact_id = a.id ORDER BY j.created_at DESC, j.id DESC LIMIT 1
                    ) latest ON true
                    WHERE a.workspace_id = :workspace
                    ORDER BY a.created_at DESC, a.id LIMIT 100 OFFSET :offset"""),
            {"workspace": workspace_id, "offset": offset},
        )
        return [dict(row) for row in rows.mappings()]


@router.get("/workspaces/{workspace_id}/artifacts/{artifact_id}/references")
async def references(workspace_id: UUID, artifact_id: UUID, request: Request, offset: int = 0, q: str = ""):
    if offset < 0:
        raise HTTPException(422, "Offset must be nonnegative")
    async with request.app.state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.reader)
        rows = await db.execute(
            text("""SELECT id, locator, extracted_quote, extracted_claim
                    FROM evidence_references WHERE workspace_id = :workspace AND artifact_id = :artifact
                      AND (CAST(:query AS text) = '' OR strpos(lower(coalesce(extracted_quote, '')), lower(:query)) > 0)
                    ORDER BY source_order NULLS LAST, created_at, id LIMIT 100 OFFSET :offset"""),
            {"workspace": workspace_id, "artifact": artifact_id, "offset": offset, "query": q[:200]},
        )
        return [dict(row) for row in rows.mappings()]


@router.get("/workspaces/{workspace_id}/artifacts/{artifact_id}/content")
async def download(workspace_id: UUID, artifact_id: UUID, request: Request):
    state = request.app.state
    async with state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.reader)
        filename = await db.scalar(
            text("SELECT file_name FROM evidence_artifacts WHERE workspace_id = :workspace AND id = :artifact"),
            {"workspace": workspace_id, "artifact": artifact_id},
        )
        if filename is None:
            raise HTTPException(404, "Artifact not found")
    try:
        content = await state.storage.read(workspace_id, artifact_id)
    except FileNotFoundError:
        raise HTTPException(404, "Artifact content not found") from None
    return Response(content, media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename, safe='')}",
        "X-Content-Type-Options": "nosniff",
    })


@router.get("/jobs/{job_id}/events")
async def job_events(job_id: UUID, request: Request, last_event_id: str | None = Header(None)):
    state = request.app.state
    if last_event_id is not None and not re.fullmatch(r"[0-9]{1,18}", last_event_id):
        raise HTTPException(400, "Invalid Last-Event-ID")
    cursor = int(last_event_id or 0)
    async with state.db.connect() as db:
        claims = read_token(state.settings, request.cookies.get(ACCESS_COOKIE), "access")
        user_id = await active_user(db, claims)
        workspace = await db.scalar(
            text("""SELECT j.workspace_id FROM job_runs j
                    JOIN workspace_members m ON m.workspace_id = j.workspace_id
                    WHERE j.id = :job AND m.user_id = :user_id"""),
            {"job": job_id, "user_id": user_id},
        )
        if workspace is None:
            raise HTTPException(404, "Job not found")

    async def stream():
        nonlocal cursor
        for _ in range(20):
            if await request.is_disconnected():
                return
            try:
                async with state.db.connect() as db:
                    await authorize(request, db, workspace, Role.reader)
                    status = await db.scalar(text("SELECT status FROM job_runs WHERE id = :job"), {"job": job_id})
                    result = await db.execute(
                        text("""SELECT cursor, event_type, payload FROM job_events
                                WHERE job_id = :job AND cursor > :cursor ORDER BY cursor LIMIT 100"""),
                        {"job": job_id, "cursor": cursor},
                    )
                    events = result.all()
            except (HTTPException, Unauthenticated):
                return
            for event in events:
                cursor = event.cursor
                yield f"id: {cursor}\nevent: {event.event_type}\ndata: {json.dumps(event.payload)}\n\n"
            if (status in TERMINAL_STATES and len(events) < 100) or status is None:
                return
            if not events:
                yield ": keep-alive\n\n"
                await asyncio.sleep(1)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})
