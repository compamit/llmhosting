import asyncio
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import PurePath
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Request
from neo4j.exceptions import ServiceUnavailable, SessionExpired, TransientError
from pydantic import BaseModel, Field
from sqlalchemy import text
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.responses import Response, StreamingResponse

from app.api.auth import ACCESS_COOKIE
from app.core.security import Forbidden, Role, Unauthenticated, WorkspaceNotFound, active_user, read_token
from app.evidence import EXTENSIONS
from app.evidence.jobs import TERMINAL_STATES, link_evidence, queue_job, queue_public_evidence
from app.evidence.decision_cards import build_decision_cards, pillar_gaps
from app.evidence.graph_store import EnterpriseSizingGraph
from app.evidence.knowledge import advance_evidence
from app.evidence.ssrf_guard import public_url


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
async def upload(workspace_id: UUID, request: Request, version_id: UUID | None = None):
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
    stored = False
    try:
        async with state.db.begin() as db:
            user_id = await authorize(request, db, workspace_id, Role.contributor)
            await db.execute(text("SELECT id FROM workspaces WHERE id = :id FOR UPDATE"), {"id": workspace_id})
            await authorize(request, db, workspace_id, Role.contributor)
            await state.storage.put(workspace_id, artifact_id, data)
            stored = True
            await db.execute(
                text("""INSERT INTO evidence_artifacts
                            (id, workspace_id, source_kind, file_name, mime_type,
                             storage_uri, sha256_checksum, uploaded_by)
                        VALUES (:id, :workspace, 'upload', :filename, :mime, :uri, :sha, :user_id)"""),
                {"id": artifact_id, "workspace": workspace_id, "filename": filename, "mime": mime,
                 "uri": f"{workspace_id}/{artifact_id}", "sha": hashlib.sha256(data).hexdigest(),
                 "user_id": user_id},
            )
            version_id = await draft_evidence_target(db, workspace_id, version_id)
            await link_evidence(db, workspace_id, version_id, artifact_id)
            job_id = await queue_job(db, workspace_id, version_id, user_id, "artifact_extraction", artifact_id=artifact_id)
    except Exception:
        if stored:
            await state.storage.remove(workspace_id, artifact_id)
        raise
    return {"artifact_id": artifact_id, "job_id": job_id, "status": "queued"}


async def draft_evidence_target(db, workspace_id, version_id):
    row = (await db.execute(text("""
        SELECT v.id, EXISTS (SELECT 1 FROM approval_events a WHERE a.version_id = v.id) AS approved
        FROM assessment_versions v WHERE v.workspace_id = :ws AND
          (CAST(:ver AS uuid) IS NULL OR v.id = :ver)
        ORDER BY v.created_at DESC, v.id DESC LIMIT 1
    """), {"ws": workspace_id, "ver": version_id})).one_or_none()
    if row is None:
        raise HTTPException(404, "Assessment version not found")
    if row.approved:
        raise HTTPException(409, "Fork the approved scenario before adding evidence")
    return row.id


class WebsiteEvidence(BaseModel):
    url: str = Field(max_length=2048)


async def review_snapshot(db, workspace_id, version_id):
    row = (await db.execute(text("""
        SELECT v.dag_state, v.evidence_revision AS revision, s.graph,
          (SELECT count(*) FROM version_evidence ve JOIN evidence_references r
             ON r.artifact_id = ve.artifact_id AND r.workspace_id = ve.workspace_id
           WHERE ve.workspace_id = v.workspace_id AND ve.version_id = v.id) AS raw_count
        FROM assessment_versions v LEFT JOIN okf_snapshots s ON s.workspace_id = v.workspace_id
          AND s.version_id = v.id AND s.revision = v.evidence_revision
        WHERE v.id = :ver AND v.workspace_id = :ws
    """), {"ws": workspace_id, "ver": version_id})).one_or_none()
    if not row:
        raise HTTPException(404, "Assessment version not found")
    return row


@router.get("/workspaces/{workspace_id}/versions/{version_id}/evidence/review")
async def evidence_review(workspace_id: UUID, version_id: UUID, request: Request):
    from app.assessment.proposals import artifact_citations

    async with request.app.state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.reader)
        row = await review_snapshot(db, workspace_id, version_id)
        if row.graph is None:
            return {"revision": row.revision, "raw_count": row.raw_count, "ready": False,
                    "cards": [], "pillar_gaps": [], "nodes": [], "edges": [], "sources": {}}
        graph = EnterpriseSizingGraph.model_validate(row.graph)
        cards = build_decision_cards(graph, row.dag_state)
        reviews = row.dag_state.get("step2", {}).get("confirmed_cards", {})
        for card in cards:
            card["confirmed"] = reviews.get(card["id"], {}).get("revision") == row.revision
        preferred = {"Enterprise", "ServiceEngagement", "VolumetricMetric", "SystemOfRecord", "ComplianceRegime",
                     "AgenticWorkflow", "ServiceObjective", "CommercialScope", "DomainAsset", "Workload", "TimeBasis"}
        connected = {node_id for edge in graph.edges if edge.kind in {"HAS_OBSERVATION", "SUGGESTED_OBSERVATION", "USES_TIME_BASIS", "GOVERNED_BY"}
                     for node_id in (edge.source, edge.target)}
        selected = [node for node in graph.nodes if node.kind in preferred and node.status != "missing_volumetric"]
        nodes = sorted(selected, key=lambda node: (node.kind not in {"Enterprise", "Workload", "TimeBasis"},
                                                   node.id not in connected, node.id))[:100]
        ids = {node.id for node in nodes}
        references = {ref for card in cards for ref in card["source_ref_ids"]}
        references.update(str(ref) for node in nodes for ref in node.source_ref_ids[:8])
        sources = await artifact_citations(db, workspace_id, version_id, references)
        for node in graph.nodes:
            if cells := node.attributes.get("cells"):
                for reference in node.source_ref_ids:
                    if citation := sources.get(str(reference)):
                        citation["locator"] = {**citation["locator"], "cell": ", ".join(cells)}
        return {"revision": row.revision, "raw_count": row.raw_count, "ready": True, "cards": cards,
                "pillar_gaps": pillar_gaps(cards, graph),
                "nodes": [{"id": node.id, "title": node.title, "kind": node.kind, "status": node.status,
                           "source_ref_ids": [str(ref) for ref in node.source_ref_ids[:8]]} for node in nodes],
                "edges": [edge for edge in graph.edges if edge.source in ids and edge.target in ids],
                "graph_node_count": len(selected), "sources": sources}


@router.get("/workspaces/{workspace_id}/versions/{version_id}/knowledge-graph")
async def knowledge_graph(workspace_id: UUID, version_id: UUID, request: Request):
    async with request.app.state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.reader)
        row = await review_snapshot(db, workspace_id, version_id)
    try:
        projection = await request.app.state.graph_store.get_sizing_subgraph(workspace_id, version_id)
    except (ServiceUnavailable, SessionExpired, TransientError):
        projection = None
    if projection and projection.revision == row.revision:
        return projection
    return row.graph


class ConfirmCards(BaseModel):
    expected_revision: int = Field(ge=1)


@router.post("/workspaces/{workspace_id}/versions/{version_id}/evidence/confirm-batch")
async def confirm_batch(workspace_id: UUID, version_id: UUID, payload: ConfirmCards, request: Request):
    from app.assessment.proposals import artifact_citations

    async with request.app.state.db.begin() as db:
        await authorize(request, db, workspace_id, Role.contributor)
        await db.execute(text("SELECT id FROM workspaces WHERE id = :id FOR UPDATE"), {"id": workspace_id})
        user = await authorize(request, db, workspace_id, Role.contributor)
        await draft_evidence_target(db, workspace_id, version_id)
        row = await review_snapshot(db, workspace_id, version_id)
        if row.graph is None or row.revision != payload.expected_revision:
            raise HTTPException(409, "Evidence changed. Refresh the decision cards before confirming.")
        cards = build_decision_cards(EnterpriseSizingGraph.model_validate(row.graph), row.dag_state)
        sources = await artifact_citations(db, workspace_id, version_id, {
            ref for card in cards if card["eligible"] for ref in card["source_ref_ids"]
        })
        reviews = row.dag_state.setdefault("step2", {}).setdefault("confirmed_cards", {})
        confirmed = []
        timestamp = datetime.now(timezone.utc).isoformat()
        for card in cards:
            if (card["eligible"] and any(ref in sources for ref in card["source_ref_ids"])
                    and reviews.get(card["id"], {}).get("revision") != row.revision):
                reviews[card["id"]] = {"revision": row.revision, "confirmed_by": str(user), "confirmed_at": timestamp,
                                      "source_ref_ids": card["source_ref_ids"]}
                confirmed.append(card["id"])
        if confirmed:
            await db.execute(text("UPDATE assessment_versions SET dag_state = CAST(:state AS jsonb) WHERE id = :ver AND workspace_id = :ws"),
                             {"state": json.dumps(row.dag_state), "ws": workspace_id, "ver": version_id})
        return {"confirmed": confirmed}


@router.post("/workspaces/{workspace_id}/versions/{version_id}/public-evidence", status_code=202)
async def add_public_evidence(workspace_id: UUID, version_id: UUID, payload: WebsiteEvidence, request: Request):
    async with request.app.state.db.begin() as db:
        user = await authorize(request, db, workspace_id, Role.contributor)
        await db.execute(text("SELECT id FROM workspaces WHERE id = :id FOR UPDATE"), {"id": workspace_id})
        await authorize(request, db, workspace_id, Role.contributor)
        await draft_evidence_target(db, workspace_id, version_id)
        try:
            url = public_url(payload.url.strip()).geturl()
        except ValueError as exc:
            raise HTTPException(422, "Enter a valid public HTTP or HTTPS website") from exc
        artifact, job = await queue_public_evidence(db, workspace_id, version_id, user, url)
    return {"artifact_id": artifact, "job_id": job, "status": "queued"}


@router.post("/workspaces/{workspace_id}/versions/{version_id}/knowledge-refresh", status_code=202)
async def refresh_knowledge(workspace_id: UUID, version_id: UUID, request: Request):
    async with request.app.state.db.begin() as db:
        user = await authorize(request, db, workspace_id, Role.contributor)
        await db.execute(text("SELECT id FROM workspaces WHERE id = :id FOR UPDATE"), {"id": workspace_id})
        await authorize(request, db, workspace_id, Role.contributor)
        await draft_evidence_target(db, workspace_id, version_id)
        await advance_evidence(db, workspace_id, version_id, user)
    return {"status": "queued"}


@router.get("/workspaces/{workspace_id}/versions/{version_id}/okf-bundle")
async def download_okf_bundle(workspace_id: UUID, version_id: UUID, request: Request):
    async with request.app.state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.reader)
        storage_id = await db.scalar(text("""
            SELECT s.storage_id FROM assessment_versions v JOIN okf_snapshots s
              ON s.workspace_id = v.workspace_id AND s.version_id = v.id AND s.revision = v.evidence_revision
            WHERE v.workspace_id = :ws AND v.id = :ver
        """), {"ws": workspace_id, "ver": version_id})
    if storage_id is None:
        raise HTTPException(404, "No current OKF bundle for this scenario")
    data = await request.app.state.storage.read(workspace_id, storage_id)
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": 'attachment; filename="enterprise-knowledge-okf.zip"',
    })


@router.get("/workspaces/{workspace_id}/versions/{version_id}/knowledge")
async def knowledge_status(workspace_id: UUID, version_id: UUID, request: Request):
    async with request.app.state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.reader)
        row = (await db.execute(text("""
            SELECT v.evidence_revision, v.graph_sync_revision,
                   v.dag_state->'step2'->'knowledge' AS knowledge,
                   v.dag_state->'enterprise_profile' AS profile,
                   latest.id AS job_id, latest.status, latest.job_type
            FROM assessment_versions v LEFT JOIN LATERAL (
              SELECT id, status, job_type FROM job_runs WHERE workspace_id = v.workspace_id
                AND version_id = v.id AND base_revision = v.evidence_revision
                AND job_type IN ('okf_synthesis', 'graph_projection')
              ORDER BY created_at DESC, id DESC LIMIT 1
            ) latest ON TRUE WHERE v.workspace_id = :ws AND v.id = :ver
        """), {"ws": workspace_id, "ver": version_id})).mappings().one_or_none()
        if row is None:
            raise HTTPException(404, "Assessment version not found")
        result = dict(row)
        if (result["knowledge"] or {}).get("revision") != result["evidence_revision"]:
            result.update(knowledge=None, profile=None)
    result["graph_backend"] = request.app.state.settings.graph_backend
    result["graph_healthy"] = await request.app.state.graph_store.healthy()
    return result


@router.get("/workspaces/{workspace_id}/artifacts")
async def list_artifacts(workspace_id: UUID, request: Request, offset: int = 0, version_id: UUID | None = None):
    if offset < 0:
        raise HTTPException(422, "Offset must be nonnegative")
    async with request.app.state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.reader)
        rows = await db.execute(
            text("""SELECT a.id, a.file_name, a.mime_type, a.sha256_checksum, a.processing_status,
                           a.created_at, latest.id AS job_id, completion.payload->'triage' AS triage
                    FROM evidence_artifacts a
                    LEFT JOIN LATERAL (
                        SELECT j.id FROM job_runs j WHERE j.workspace_id = a.workspace_id
                          AND j.artifact_id = a.id ORDER BY j.created_at DESC, j.id DESC LIMIT 1
                    ) latest ON true
                    LEFT JOIN LATERAL (
                        SELECT e.payload FROM job_events e WHERE e.job_id = latest.id
                        AND e.event_type = 'completed' ORDER BY e.cursor DESC LIMIT 1
                    ) completion ON true
                    WHERE a.workspace_id = :workspace AND (CAST(:version AS uuid) IS NULL OR EXISTS (
                      SELECT 1 FROM version_evidence ve WHERE ve.workspace_id = a.workspace_id
                        AND ve.artifact_id = a.id AND ve.version_id = :version))
                    ORDER BY a.created_at DESC, a.id LIMIT 100 OFFSET :offset"""),
            {"workspace": workspace_id, "offset": offset, "version": version_id},
        )
        return [dict(row) for row in rows.mappings()]


@router.get("/workspaces/{workspace_id}/artifacts/{artifact_id}/references")
async def references(workspace_id: UUID, artifact_id: UUID, request: Request, offset: int = 0, q: str = "",
                     reference_id: UUID | None = None):
    if offset < 0:
        raise HTTPException(422, "Offset must be nonnegative")
    async with request.app.state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.reader)
        rows = await db.execute(
            text("""SELECT id, locator, extracted_quote, extracted_claim
                    FROM evidence_references WHERE workspace_id = :workspace AND artifact_id = :artifact
                      AND (CAST(:reference AS uuid) IS NULL OR id = :reference)
                      AND (CAST(:query AS text) = '' OR strpos(lower(coalesce(extracted_quote, '')), lower(:query)) > 0)
                    ORDER BY source_order NULLS LAST, created_at, id LIMIT 100 OFFSET :offset"""),
            {"workspace": workspace_id, "artifact": artifact_id, "offset": offset, "query": q[:200], "reference": reference_id},
        )
        return [dict(row) for row in rows.mappings()]


@router.get("/workspaces/{workspace_id}/artifacts/{artifact_id}/content")
async def download(workspace_id: UUID, artifact_id: UUID, request: Request):
    state = request.app.state
    async with state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.reader)
        artifact = (await db.execute(
            text("""SELECT file_name, source_kind, processing_status FROM evidence_artifacts
                    WHERE workspace_id = :workspace AND id = :artifact"""),
            {"workspace": workspace_id, "artifact": artifact_id},
        )).one_or_none()
        if artifact is None:
            raise HTTPException(404, "Artifact not found")
        filename = artifact.file_name
        if artifact.source_kind == "public_url":
            if artifact.processing_status != "succeeded":
                raise HTTPException(404, "Artifact content not found")
            lines = await db.scalars(text("""
                SELECT extracted_quote FROM evidence_references WHERE workspace_id = :ws AND artifact_id = :artifact
                ORDER BY source_order, id
            """), {"ws": workspace_id, "artifact": artifact_id})
            content = "\n".join(line for line in lines if line).encode("utf-8")
            filename = "website-evidence.txt"
        else:
            try:
                content = await state.storage.read(workspace_id, artifact_id)
            except FileNotFoundError:
                raise HTTPException(404, "Artifact content not found") from None
    return Response(content, media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename, safe='')}",
        "X-Content-Type-Options": "nosniff",
    })


@router.get("/workspaces/{workspace_id}/artifacts/{artifact_id}/references/{reference_id}/preview")
async def image_preview(workspace_id: UUID, artifact_id: UUID, reference_id: UUID, request: Request):
    state = request.app.state
    async with state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.reader)
        preview = await db.scalar(text("""
            SELECT extracted_claim->>'preview_id' FROM evidence_references
            WHERE workspace_id = :ws AND artifact_id = :artifact AND id = :reference
        """), {"ws": workspace_id, "artifact": artifact_id, "reference": reference_id})
        if preview is None:
            raise HTTPException(404, "Image preview not found")
    try:
        data = await state.storage.read(workspace_id, UUID(preview))
    except FileNotFoundError:
        raise HTTPException(404, "Image preview not found") from None
    return Response(data, media_type="image/png", headers={"X-Content-Type-Options": "nosniff"})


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
