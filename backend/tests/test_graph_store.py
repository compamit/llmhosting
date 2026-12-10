import os
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.evidence.graph_store import (
    EnterpriseSizingGraph, GraphEdge, GraphNode, Neo4jGraphStore, PostgresGraphStore,
)


@pytest.mark.parametrize("backend", ["postgres", "neo4j"])
@pytest.mark.asyncio
async def test_graph_namespace_revision_and_cited_expansion(backend):
    url = os.getenv("TEST_DATABASE_URL")
    neo4j_uri = os.getenv("TEST_NEO4J_URI")
    if not url or (backend == "neo4j" and not neo4j_uri):
        pytest.skip(f"Disposable {backend} test environment not configured")
    engine = create_async_engine(url, hide_parameters=True)
    workspace, other, baseline, fork = (uuid4() for _ in range(4))
    async with engine.begin() as db:
        await db.execute(text("INSERT INTO workspaces (id, name, desired_solution) VALUES (:id, 'graph', 'assess')"),
                         [{"id": workspace}, {"id": other}])
        await db.execute(text("""
            INSERT INTO assessment_versions (id, workspace_id, version_label, dag_state)
            VALUES (:id, :ws, :label, '{}'::jsonb)
        """), [{"id": baseline, "ws": workspace, "label": "v1.0"}, {"id": fork, "ws": workspace, "label": "v1.1"}])
    if backend == "neo4j":
        store = Neo4jGraphStore(Settings(_env_file=None, database_url=url, jwt_secret="0" * 32,
                                         graph_backend="neo4j", neo4j_uri=neo4j_uri,
                                         neo4j_password=os.environ["NEO4J_PASSWORD"]), engine)
        await store.initialize()
    else:
        store = PostgresGraphStore(engine)
    first_ref, second_ref = uuid4(), uuid4()
    graph = EnterpriseSizingGraph(
        revision=1,
        nodes=[
            GraphNode(id="support", title="Application support", kind="ServiceEngagement",
                      source_ref_ids=[first_ref], embedding=[1, 0]),
            GraphNode(id="metric", title="Monthly ticket volume", kind="VolumetricMetric",
                      source_ref_ids=[second_ref], status="missing_volumetric"),
        ],
        edges=[GraphEdge(source="support", target="metric", kind="MEASURED_BY")],
    )
    try:
        assert await store.upsert_okf_bundle(workspace, baseline, graph)
        assert not await store.upsert_okf_bundle(workspace, baseline, graph)
        assert await store.get_sizing_subgraph(other, baseline) is None
        assert await store.get_sizing_subgraph(workspace, fork) is None
        assert [gap.node_id for gap in await store.get_missing_volumetric_gaps(workspace, baseline)] == ["metric"]
        context = await store.hybrid_retrieve(workspace, baseline, "", query_embedding=[1, 0])
        assert [(item.node_id, item.hops, item.source_ref_ids) for item in context] == [
            ("support", 0, [first_ref]), ("metric", 1, [second_ref]),
        ]
        assert await store.upsert_okf_bundle(workspace, fork, graph)
        assert await store.upsert_okf_bundle(workspace, baseline, EnterpriseSizingGraph(revision=2, nodes=[], edges=[]))
        assert not await store.upsert_okf_bundle(workspace, baseline, graph)
        remaining = await store.get_sizing_subgraph(workspace, fork)
        assert remaining and len(remaining.nodes) == 2
        assert await store.hybrid_retrieve(workspace, baseline, "support") == []
    finally:
        await store.close()
        await engine.dispose()
