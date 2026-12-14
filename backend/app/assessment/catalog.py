from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from sqlalchemy import text

from app.api.evidence import authorize
from app.core.security import Role


router = APIRouter(prefix="/api/v1/catalog", tags=["model catalog"])
Deployment = Literal["managed_api", "managed_endpoint", "self_hosted"]


async def catalog_rows(db, mode=None, region=None, min_context=1, query=""):
    rows = (await db.execute(text("""
        SELECT m.id AS model_id, m.publisher, m.tier, m.license, m.context_tokens, m.parameters_b, m.source_url,
               m.weight_access, m.commercial_terms, m.active_params_b, m.attention_layers, m.kv_heads,
               m.head_dimension, m.attention_type, m.d_kv_latent, m.d_rope, m.architecture_source, m.serving_role, s.lifecycle,
               s.id AS sku, s.provider, s.deployment_mode, s.region, s.billing_model,
               s.usd_input_per_million, s.usd_output_per_million, s.observed_on, s.price_source,
               s.processing_tier, s.usd_cache_read_per_million, s.usd_cache_write_per_million
        FROM model_catalog m JOIN provider_skus s ON s.model_id = m.id
        WHERE (CAST(:mode AS text) IS NULL OR s.deployment_mode = :mode)
          AND (CAST(:region AS text) IS NULL OR lower(s.region) = lower(:region))
          AND m.context_tokens >= :context
          AND strpos(lower(m.id || ' ' || m.publisher || ' ' || s.provider || ' ' || m.license), lower(:query)) > 0
        ORDER BY m.publisher, m.id, s.id
    """), {"mode": mode, "region": region, "context": min_context, "query": query})).mappings()
    return [{
        **row, "bf16_weight_gib": round(float(row["parameters_b"]) * 2 * 10**9 / 1024**3, 2)
        if row["parameters_b"] is not None else None,
    } for row in rows]


async def sync_catalog(db, graph_store):
    entries = await catalog_rows(db)
    await graph_store.sync_public_catalog(entries)
    return len(entries)


@router.get("/models")
async def list_models(request: Request, deployment_mode: Deployment | None = None,
                      mode: Deployment | None = None, region: str | None = Query(None, max_length=80), min_context: int = Query(1, ge=1),
                      q: str = Query("", max_length=100)):
    async with request.app.state.db.connect() as db:
        return await catalog_rows(db, deployment_mode or mode, region, min_context, q)


@router.get("/accelerators")
async def accelerators(request: Request):
    async with request.app.state.db.connect() as db:
        return [dict(row) for row in (await db.execute(text("""
            SELECT id, memory_gib, source_url FROM accelerator_catalog ORDER BY memory_gib, id
        """))).mappings()]


class SyncRequest(BaseModel):
    workspace_id: UUID


@router.get("/accelerator-skus")
async def accelerator_skus(request: Request):
    async with request.app.state.db.connect() as db:
        return [dict(row) for row in (await db.execute(text("""
            SELECT s.*, a.memory_gib FROM accelerator_sku_catalog s
            JOIN accelerator_catalog a ON s.accelerator_id = a.id ORDER BY s.provider, s.id
        """))).mappings()]


@router.post("/sync")
async def refresh_catalog(request: Request, payload: SyncRequest):
    async with request.app.state.db.connect() as db:
        await authorize(request, db, payload.workspace_id, Role.admin)
        count = await sync_catalog(db, request.app.state.graph_store)
    return {"records": count, "graph_backend": request.app.state.settings.graph_backend}
