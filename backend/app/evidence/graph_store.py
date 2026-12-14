"""Version-scoped graph projections. API callers must authorize the workspace first."""

import json
import math
import re
from collections import defaultdict
from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, Field, FiniteFloat, JsonValue, model_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings


class GraphNode(BaseModel):
    id: str = Field(min_length=1, max_length=160)
    kind: str = Field(min_length=1, max_length=80)
    title: str = Field(min_length=1, max_length=500)
    description: str = Field(default="", max_length=12_000)
    source_ref_ids: list[UUID] = Field(default_factory=list, max_length=256)
    status: Literal["extracted", "inferred", "missing_volumetric", "confirmed", "user_overridden"] = "extracted"
    attributes: dict[str, JsonValue] = Field(default_factory=dict)
    embedding: list[FiniteFloat] | None = Field(default=None, min_length=1, max_length=4096)


class GraphEdge(BaseModel):
    source: str
    target: str
    kind: str = Field(min_length=1, max_length=80)
    source_ref_ids: list[UUID] = Field(default_factory=list, max_length=256)


class EnterpriseSizingGraph(BaseModel):
    revision: int = Field(ge=1)
    nodes: list[GraphNode] = Field(max_length=2000)
    edges: list[GraphEdge] = Field(max_length=8000)

    @model_validator(mode="after")
    def validate_links(self):
        node_ids = {node.id for node in self.nodes}
        if len(node_ids) != len(self.nodes):
            raise ValueError("Graph node IDs must be unique")
        links = {(edge.source, edge.target, edge.kind) for edge in self.edges}
        if len(links) != len(self.edges):
            raise ValueError("Graph edges must be unique")
        if any(edge.source not in node_ids or edge.target not in node_ids for edge in self.edges):
            raise ValueError("All graph edge endpoints must belong to this snapshot")
        return self


class GraphGap(BaseModel):
    node_id: str
    title: str
    source_ref_ids: list[UUID]


class CitedContext(BaseModel):
    node_id: str
    title: str
    description: str
    source_ref_ids: list[UUID]
    hops: int


class GraphStoreProvider(Protocol):
    async def remove_workspace(self, workspace_id: UUID) -> None: ...
    async def sync_public_catalog(self, entries: list[dict]) -> None: ...
    async def healthy(self) -> bool: ...
    async def upsert_okf_bundle(self, workspace_id: UUID, version_id: UUID, okf_bundle: EnterpriseSizingGraph) -> bool: ...
    async def get_sizing_subgraph(self, workspace_id: UUID, version_id: UUID) -> EnterpriseSizingGraph | None: ...
    async def get_missing_volumetric_gaps(self, workspace_id: UUID, version_id: UUID) -> list[GraphGap]: ...
    async def hybrid_retrieve(self, workspace_id: UUID, version_id: UUID, query: str, top_k: int = 8, *,
                              query_embedding: list[float] | None = None) -> list[CitedContext]: ...
    async def close(self) -> None: ...


def words(value: str) -> set[str]:
    return set(re.findall(r"\w+", value.casefold()))


def cosine(first: list[float] | None, second: list[float] | None) -> float:
    if not first or not second or len(first) != len(second):
        return 0.0
    a, b = math.hypot(*first), math.hypot(*second)
    if not a or not b or not math.isfinite(a) or not math.isfinite(b):
        return 0.0
    return max(0.0, math.fsum(x / a * (y / b) for x, y in zip(first, second)))


class GraphQueries:
    async def remove_workspace(self, workspace_id: UUID) -> None:
        # PostgreSQL graph rows are removed with the assessment versions.
        return None

    async def sync_public_catalog(self, entries: list[dict]) -> None:
        pass
    async def healthy(self) -> bool:
        return True
    async def get_sizing_subgraph(self, workspace_id: UUID, version_id: UUID) -> EnterpriseSizingGraph | None:
        raise NotImplementedError

    async def get_missing_volumetric_gaps(self, workspace_id: UUID, version_id: UUID) -> list[GraphGap]:
        graph = await self.get_sizing_subgraph(workspace_id, version_id)
        return [
            GraphGap(node_id=node.id, title=node.title, source_ref_ids=node.source_ref_ids)
            for node in (graph.nodes if graph else []) if node.status == "missing_volumetric"
        ]

    async def hybrid_retrieve(self, workspace_id: UUID, version_id: UUID, query: str, top_k: int = 8, *,
                              query_embedding: list[float] | None = None) -> list[CitedContext]:
        if not 1 <= top_k <= 100 or len(query) > 4000 or len(query_embedding or []) > 4096:
            raise ValueError("Graph retrieval exceeds query limits")
        tokens = words(query)
        graph = await self.get_sizing_subgraph(workspace_id, version_id)
        if graph is None or not (tokens or query_embedding):
            return []
        by_id = {node.id: node for node in graph.nodes}
        neighbors: dict[str, set[str]] = defaultdict(set)
        for edge in graph.edges:
            neighbors[edge.source].add(edge.target)
            neighbors[edge.target].add(edge.source)
        seeds = []
        for node in graph.nodes:
            matched = len(tokens & words(f"{node.title} {node.description}"))
            score = matched / max(len(tokens), 1) + cosine(node.embedding, query_embedding)
            if score:
                seeds.append((score, node.id))
        ranked: dict[str, tuple[float, int]] = {}
        for score, root in sorted(seeds, key=lambda item: (-item[0], item[1]))[:top_k]:
            frontier, seen = {root}, set()
            for hop in range(3):
                seen.update(frontier)
                for node_id in frontier:
                    rank = (score / (1 + hop), -hop)
                    ranked[node_id] = max(rank, ranked.get(node_id, rank))
                frontier = {node_id for near in frontier for node_id in neighbors[near]} - seen
        results = sorted(ranked.items(), key=lambda item: (-item[1][0], -item[1][1], item[0]))
        return [
            CitedContext(node_id=node.id, title=node.title, description=node.description,
                         source_ref_ids=node.source_ref_ids, hops=-rank[1])
            for key, rank in results if (node := by_id[key]).source_ref_ids
        ][:top_k]

    async def close(self) -> None:
        pass


class PostgresGraphStore(GraphQueries):
    def __init__(self, engine: AsyncEngine):
        self.engine = engine

    async def upsert_okf_bundle(self, workspace_id: UUID, version_id: UUID, okf_bundle: EnterpriseSizingGraph) -> bool:
        params = {"ws": workspace_id, "ver": version_id, "revision": okf_bundle.revision}
        async with self.engine.begin() as db:
            accepted = await db.scalar(text("""
                INSERT INTO kg_snapshots (workspace_id, version_id, revision) VALUES (:ws, :ver, :revision)
                ON CONFLICT (workspace_id, version_id) DO UPDATE SET revision = excluded.revision
                WHERE kg_snapshots.revision < excluded.revision RETURNING revision
            """), params)
            if accepted is None:
                return False
            await db.execute(text("DELETE FROM kg_nodes WHERE workspace_id = :ws AND version_id = :ver"), params)
            if okf_bundle.nodes:
                await db.execute(text("""
                    INSERT INTO kg_nodes (workspace_id, version_id, node_id, payload)
                    VALUES (:ws, :ver, :node_id, CAST(:payload AS jsonb))
                """), [{**params, "node_id": node.id, "payload": node.model_dump_json()} for node in okf_bundle.nodes])
            if okf_bundle.edges:
                await db.execute(text("""
                    INSERT INTO kg_edges (workspace_id, version_id, source_id, target_id, kind, source_ref_ids)
                    VALUES (:ws, :ver, :source, :target, :kind, CAST(:citations AS jsonb))
                """), [{**params, **edge.model_dump(), "citations": json.dumps([str(ref) for ref in edge.source_ref_ids])}
                       for edge in okf_bundle.edges])
        return True

    async def get_sizing_subgraph(self, workspace_id: UUID, version_id: UUID) -> EnterpriseSizingGraph | None:
        async with self.engine.connect() as db:
            row = (await db.execute(text("""
                SELECT revision,
                  COALESCE((SELECT jsonb_agg(n.payload ORDER BY n.node_id) FROM kg_nodes n
                    WHERE n.workspace_id = s.workspace_id AND n.version_id = s.version_id), '[]') AS nodes,
                  COALESCE((SELECT jsonb_agg(jsonb_build_object('source', e.source_id, 'target', e.target_id,
                    'kind', e.kind, 'source_ref_ids', e.source_ref_ids) ORDER BY e.source_id, e.target_id, e.kind) FROM kg_edges e
                    WHERE e.workspace_id = s.workspace_id AND e.version_id = s.version_id), '[]') AS edges
                FROM kg_snapshots s WHERE s.workspace_id = :ws AND s.version_id = :ver
            """), {"ws": workspace_id, "ver": version_id})).mappings().one_or_none()
        return EnterpriseSizingGraph.model_validate(row) if row is not None else None


class Neo4jGraphStore(GraphQueries):
    async def remove_workspace(self, workspace_id: UUID) -> None:
        await self.driver.execute_query("""
            MATCH (n {workspace_id:$ws})
            WHERE n:OKFSnapshot OR n:OKFConcept
            DETACH DELETE n
        """, ws=str(workspace_id), database_=self.database)

    def __init__(self, settings: Settings, engine: AsyncEngine):
        from neo4j import AsyncGraphDatabase

        self.engine = engine
        password = settings.neo4j_password
        if password is None:
            raise ValueError("Neo4j authentication requires a password")
        self.driver = AsyncGraphDatabase.driver(settings.neo4j_uri,
                                               auth=(settings.neo4j_user, password.get_secret_value()))
        self.database = settings.neo4j_database

    async def scope_exists(self, workspace_id: UUID, version_id: UUID) -> bool:
        async with self.engine.connect() as db:
            return bool(await db.scalar(text("""
                SELECT EXISTS (SELECT 1 FROM assessment_versions WHERE workspace_id = :ws AND id = :ver)
            """), {"ws": workspace_id, "ver": version_id}))

    async def initialize(self) -> None:
        for label, properties in (
            ("OKFSnapshot", "n.workspace_id, n.version_id"),
            ("OKFConcept", "n.workspace_id, n.version_id, n.node_id"),
        ):
            await self.driver.execute_query(
                f"CREATE CONSTRAINT {label}_namespace IF NOT EXISTS FOR (n:{label}) REQUIRE ({properties}) IS UNIQUE",
                database_=self.database,
            )

    async def healthy(self) -> bool:
        import asyncio
        from neo4j.exceptions import Neo4jError, DriverError

        try:
            async with asyncio.timeout(3):
                await self.driver.verify_connectivity()
        except (DriverError, Neo4jError, OSError, TimeoutError):
            return False
        return True

    async def sync_public_catalog(self, entries: list[dict]) -> None:
        await self.driver.execute_query("""
            CREATE CONSTRAINT public_model_sku IF NOT EXISTS FOR (n:PublicModelSKU) REQUIRE n.sku IS UNIQUE
        """, database_=self.database)
        await self.driver.execute_query("""
            UNWIND $catalog AS item
            MERGE (n:PublicModelSKU {sku:item.sku})
            SET n.model_id = item.model, n.mode = item.mode, n.payload = item.payload
        """, catalog=[{"sku": item["sku"], "model": item["model_id"], "mode": item["deployment_mode"],
                      "payload": json.dumps(item, default=str)} for item in entries], database_=self.database)

    async def upsert_okf_bundle(self, workspace_id: UUID, version_id: UUID, okf_bundle: EnterpriseSizingGraph) -> bool:
        if not await self.scope_exists(workspace_id, version_id):
            return False
        params = {"ws": str(workspace_id), "ver": str(version_id), "revision": okf_bundle.revision}

        async def write(tx):
            cursor = await tx.run("""
                MERGE (s:OKFSnapshot {workspace_id:$ws, version_id:$ver})
                SET s.write_lock = coalesce(s.write_lock, 0) + 1
                WITH s WHERE coalesce(s.revision, 0) < $revision
                SET s.revision = $revision RETURN s.revision AS revision
            """, params)
            if await cursor.single() is None:
                return False
            await (await tx.run("""
                MATCH (n:OKFConcept {workspace_id:$ws, version_id:$ver}) DETACH DELETE n
            """, params)).consume()
            await (await tx.run("""
                UNWIND $nodes AS item
                MERGE (n:OKFConcept {workspace_id:$ws, version_id:$ver, node_id:item.id})
                SET n.payload = item.payload, n.terms = item.terms, n.embedding = item.embedding,
                    n.cited = item.cited
            """, {**params, "nodes": [{
                "id": node.id, "payload": node.model_dump_json(),
                "terms": sorted(words(f"{node.title} {node.description}")),
                "embedding": node.embedding if node.embedding and any(node.embedding) else None,
                "cited": bool(node.source_ref_ids),
            } for node in okf_bundle.nodes]})).consume()
            await (await tx.run("""
                UNWIND $edges AS item
                MATCH (a:OKFConcept {workspace_id:$ws, version_id:$ver, node_id:item.source}),
                      (b:OKFConcept {workspace_id:$ws, version_id:$ver, node_id:item.target})
                MERGE (a)-[r:OKF_LINK {kind:item.kind}]->(b)
                SET r.source_ref_ids = item.source_ref_ids
            """,
                {**params, "edges": [edge.model_dump(mode="json") for edge in okf_bundle.edges]})).consume()
            return True

        async with self.driver.session(database=self.database,
                                       bookmark_manager=self.driver.execute_query_bookmark_manager) as session:
            return await session.execute_write(write)

    async def get_sizing_subgraph(self, workspace_id: UUID, version_id: UUID) -> EnterpriseSizingGraph | None:
        if not await self.scope_exists(workspace_id, version_id):
            return None
        records, _, _ = await self.driver.execute_query("""
            MATCH (s:OKFSnapshot {workspace_id:$ws, version_id:$ver})
            CALL () {
                MATCH (n:OKFConcept {workspace_id:$ws, version_id:$ver})
                WITH n ORDER BY n.node_id RETURN collect(n.payload) AS nodes
            }
            CALL () {
                MATCH (a:OKFConcept {workspace_id:$ws, version_id:$ver})-[r:OKF_LINK]->
                      (b:OKFConcept {workspace_id:$ws, version_id:$ver})
                WITH a, r, b ORDER BY a.node_id, b.node_id, r.kind
                RETURN collect({source:a.node_id, target:b.node_id, kind:r.kind,
                  source_ref_ids: coalesce(r.source_ref_ids, [])}) AS edges
            }
            RETURN s.revision AS revision, nodes, edges
        """, ws=str(workspace_id), ver=str(version_id), database_=self.database, routing_="r")
        if not records:
            return None
        row = records[0]
        return EnterpriseSizingGraph(revision=row["revision"], nodes=[json.loads(item) for item in row["nodes"]],
                                     edges=row["edges"])

    async def hybrid_retrieve(self, workspace_id: UUID, version_id: UUID, query: str, top_k: int = 8, *,
                              query_embedding: list[float] | None = None) -> list[CitedContext]:
        if not 1 <= top_k <= 100 or len(query) > 4000 or len(query_embedding or []) > 4096:
            raise ValueError("Graph retrieval exceeds query limits")
        if not await self.scope_exists(workspace_id, version_id):
            return []
        terms = sorted(words(query))
        vector = query_embedding if query_embedding and any(query_embedding) and all(map(math.isfinite, query_embedding)) else []
        records, _, _ = await self.driver.execute_query("""
            MATCH (seed:OKFConcept {workspace_id:$ws, version_id:$ver})
            WITH seed, toFloat(size([term IN $terms WHERE term IN coalesce(seed.terms, [])])) / CASE
                WHEN size($terms) = 0 THEN 1 ELSE size($terms) END AS lexical,
                CASE WHEN size($embedding) > 0 AND size(seed.embedding) = size($embedding)
                    THEN vector.similarity.cosine(seed.embedding, $embedding) * 2 - 1 ELSE 0 END AS similarity
            WITH seed, lexical + CASE WHEN similarity > 0 THEN similarity ELSE 0 END AS score
            WHERE score > 0
            ORDER BY score DESC, seed.node_id LIMIT $limit
            MATCH path = (seed)-[:OKF_LINK*0..2]-(neighbor:OKFConcept {workspace_id:$ws, version_id:$ver})
            WHERE neighbor.cited AND all(n IN nodes(path) WHERE n.workspace_id = $ws AND n.version_id = $ver)
            WITH neighbor, min(length(path)) AS hops, seed, score
            WITH neighbor, hops, score / toFloat(hops + 1) AS rank
            ORDER BY rank DESC, hops ASC, neighbor.node_id
            WITH neighbor, head(collect([rank, hops])) AS best
            RETURN neighbor.payload AS payload, best[1] AS hops, best[0] AS rank, neighbor.node_id AS id
            ORDER BY rank DESC, hops ASC, id LIMIT $limit
        """, ws=str(workspace_id), ver=str(version_id), terms=terms, embedding=vector, limit=top_k,
            database_=self.database, routing_="r")
        return [
            CitedContext(node_id=node.id, title=node.title, description=node.description,
                         source_ref_ids=node.source_ref_ids, hops=int(record["hops"]))
            for record in records if (node := GraphNode.model_validate_json(record["payload"]))
        ]

    async def close(self) -> None:
        await self.driver.close()


async def create_graph_store(settings: Settings, engine: AsyncEngine) -> GraphStoreProvider:
    if settings.graph_backend == "postgres":
        return PostgresGraphStore(engine)
    store = Neo4jGraphStore(settings, engine)
    try:
        await store.initialize()
    except BaseException:
        await store.close()
        raise
    return store
