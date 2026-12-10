import json
from datetime import datetime, timezone
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Request
from neo4j.exceptions import ServiceUnavailable, SessionExpired, TransientError
from sqlalchemy import text
from starlette.responses import Response
from starlette.concurrency import run_in_threadpool

from app.api.evidence import authorize
from app.assessment.engine import calculate, qualify
from app.assessment.exports import FORMATS, render
from app.assessment.models import ApprovalInput, AssessmentInput, BenchmarkImport, PriceImport, SaveAssessment
from app.assessment.pricing import AzurePriceRequest, fetch_azure_price
from app.assessment.proposals import collect_proposal
from app.core.security import Role
from app.evidence.graph_store import EnterpriseSizingGraph
from app.evidence.knowledge import recommendation


router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}", tags=["assessment"])


async def get_version(db, workspace_id, version_id):
    row = (await db.execute(
        text("""SELECT v.id, v.version_label, v.dag_state, v.evidence_revision, v.graph_sync_revision,
                       (SELECT jsonb_build_object(
                           'id', a.id, 'created_at', a.created_at, 'decision', a.decision,
                           'benchmark_id', a.benchmark_id, 'price_snapshot_id', a.price_snapshot_id,
                           'owner_team', a.operational_owner_team, 'owner_user_id', a.operational_owner_user_id,
                           'checklist', a.readiness_checklist)
                        FROM approval_events a WHERE a.version_id = v.id
                        ORDER BY a.created_at DESC, a.id DESC LIMIT 1) AS approval
                FROM assessment_versions v WHERE v.workspace_id = :wid AND v.id = :vid"""),
        {"wid": workspace_id, "vid": version_id},
    )).one_or_none()
    if row is None:
        raise HTTPException(404, "Assessment version not found")
    return row


async def lock_workspace(db, workspace_id):
    await db.execute(text("SELECT id FROM workspaces WHERE id = :id FOR UPDATE"), {"id": workspace_id})


def plan_for(row):
    plan = row.dag_state.get("plan")
    if not plan:
        raise HTTPException(409, "Save workload and sizing assumptions first")
    return plan


def view(row):
    return {"version_id": row.id, "label": row.version_label, "plan": row.dag_state.get("plan"),
            "approval": row.approval}


@router.get("/versions/{version_id}/assessment")
async def get_assessment(workspace_id: UUID, version_id: UUID, request: Request):
    async with request.app.state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.reader)
        return view(await get_version(db, workspace_id, version_id))


@router.get("/versions/{version_id}/workload-proposal")
async def workload_proposal(workspace_id: UUID, version_id: UUID, request: Request):
    async with request.app.state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.reader)
        row = await get_version(db, workspace_id, version_id)
        proposal = await collect_proposal(db, workspace_id, row.dag_state, row.id)
    if row.evidence_revision > 0:
        graph = None
        if row.graph_sync_revision == row.evidence_revision:
            try:
                graph = await request.app.state.graph_store.get_sizing_subgraph(workspace_id, row.id)
            except (ServiceUnavailable, SessionExpired, TransientError):
                pass
        if graph is None or graph.revision != row.evidence_revision:
            async with request.app.state.db.connect() as db:
                await authorize(request, db, workspace_id, Role.reader)
                payload = await db.scalar(text("""
                    SELECT s.graph FROM okf_snapshots s JOIN assessment_versions v
                      ON v.workspace_id = s.workspace_id AND v.id = s.version_id
                    WHERE s.workspace_id = :ws AND s.version_id = :ver AND s.revision = :revision
                      AND v.evidence_revision = s.revision
                """), {"ws": workspace_id, "ver": row.id, "revision": row.evidence_revision})
            if payload is not None:
                graph = EnterpriseSizingGraph.model_validate(payload)
        if graph and graph.revision == row.evidence_revision:
            snapshot = row.dag_state.get("step3", {}).get("graph_recommendation", {})
            _, graph_proposal = recommendation(graph, row.dag_state, snapshot.get("source_review_limited", False))
            proposal["graph_recommendation"] = graph_proposal
    return proposal


async def evidence_links(db, workspace_id, row, payload):
    # Re-evaluate the selected IDs inside the version update. The client cannot supply its own citation.
    existing = row.dag_state.get("plan", {}).get("workload_evidence", {})
    links = {}
    cases = {item.name: item.model_dump() for item in payload.inputs.cases}
    for path, previous in existing.items():
        scenario, field = path.split(".", 1)
        effective = cases[scenario][field]
        links[path] = {**previous, "value": effective,
                       "status": "accepted" if effective == previous["suggested_value"] else "overridden"}
    if not payload.selected_proposals:
        return links
    proposal = await collect_proposal(db, workspace_id, row.dag_state, row.id)
    choices = {option["id"]: (field, option)
               for field in proposal["fields"] for option in field["options"]}
    paths = set()
    for identifier in payload.selected_proposals:
        if identifier not in choices:
            raise HTTPException(409, "Workload evidence changed. Refresh proposals before saving.")
        field, option = choices[identifier]
        path = field["path"]
        if path in paths:
            raise HTTPException(422, "Select one source value per scenario field")
        paths.add(path)
        scenario, key = path.split(".", 1)
        effective = cases[scenario][key]
        links[path] = {
            "label": field["label"], "units": field["units"], "sources": option["sources"],
            "suggested_value": option["value"], "value": effective,
            "status": "accepted" if effective == option["value"] else "overridden",
        }
    return links


@router.post("/versions/{version_id}/assessment")
async def save_assessment(workspace_id: UUID, version_id: UUID, request: Request, payload: SaveAssessment):
    try:
        result = calculate(payload.inputs)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    async with request.app.state.db.begin() as db:
        await authorize(request, db, workspace_id, Role.contributor)
        await lock_workspace(db, workspace_id)
        await authorize(request, db, workspace_id, Role.contributor)
        row = await get_version(db, workspace_id, version_id)
        if row.approval is not None:
            raise HTTPException(409, "Fork the approved scenario before editing it")
        if row.dag_state.get("plan", {}).get("revision", 0) != payload.expected_revision:
            raise HTTPException(409, "The assessment changed. Reload before saving.")
        links = await evidence_links(db, workspace_id, row, payload)
        plan = {"inputs": payload.inputs.model_dump(), "result": result, "revision": payload.expected_revision + 1,
                "workload_evidence": links}
        row.dag_state["plan"] = plan
        await db.execute(
            text("""UPDATE assessment_versions SET dag_state = CAST(:state AS jsonb),
                       current_step = GREATEST(current_step, 6)
                    WHERE id = :id"""),
            {"state": json.dumps(row.dag_state), "id": version_id},
        )
        await db.execute(text("UPDATE workspaces SET updated_at = now() WHERE id = :id"), {"id": workspace_id})
        return view(row)


@router.get("/benchmarks")
async def list_benchmarks(workspace_id: UUID, request: Request):
    async with request.app.state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.reader)
        records = await db.execute(
            text("""SELECT id, metrics FROM benchmark_imports WHERE workspace_id = :id
                    ORDER BY created_at DESC, id DESC LIMIT 100"""), {"id": workspace_id},
        )
        return [{"id": item.id, **item.metrics} for item in records]


@router.post("/benchmarks", status_code=201)
async def import_benchmark(workspace_id: UUID, request: Request, payload: BenchmarkImport):
    async with request.app.state.db.begin() as db:
        actor = await authorize(request, db, workspace_id, Role.contributor)
        record = await db.scalar(
            text("""INSERT INTO benchmark_imports (workspace_id, model_id, runtime_stack, hardware_sku, metrics, imported_by)
                    VALUES (:wid, :model, :runtime, :sku, CAST(:metrics AS jsonb), :actor) RETURNING id"""),
            {"wid": workspace_id, "model": payload.model_id, "runtime": payload.runtime, "sku": payload.sku,
             "metrics": payload.model_dump_json(), "actor": actor},
        )
        return {"id": record}


@router.get("/price-snapshots")
async def list_prices(workspace_id: UUID, request: Request):
    async with request.app.state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.reader)
        records = await db.execute(
            text("""SELECT id, pricing_items, fetched_at FROM price_snapshots WHERE workspace_id = :id
                    ORDER BY fetched_at DESC, id DESC LIMIT 100"""), {"id": workspace_id},
        )
        return [{"id": item.id, "fetched_at": item.fetched_at, **item.pricing_items} for item in records]


@router.post("/price-snapshots", status_code=201)
async def import_price(workspace_id: UUID, request: Request, payload: PriceImport):
    if payload.expires_at.tzinfo is None or payload.expires_at <= datetime.now(timezone.utc):
        raise HTTPException(422, "Enter a future price expiration with a time zone")
    if payload.gpu_usd_per_hour is None and (
        payload.input_usd_per_million is None or payload.output_usd_per_million is None
    ):
        raise HTTPException(422, "Provide GPU-hour pricing or both token prices")
    async with request.app.state.db.begin() as db:
        await authorize(request, db, workspace_id, Role.contributor)
        record = await db.scalar(
            text("""INSERT INTO price_snapshots (workspace_id, provider, region, pricing_items, expires_at)
                    VALUES (:wid, :provider, :region, CAST(:items AS jsonb), :expires) RETURNING id"""),
            {"wid": workspace_id, "provider": payload.provider, "region": payload.region,
             "items": payload.model_dump_json(), "expires": payload.expires_at},
        )
        return {"id": record}


@router.post("/price-snapshots/azure-retail", status_code=201)
async def import_azure_price(workspace_id: UUID, request: Request, payload: AzurePriceRequest):
    async with request.app.state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.contributor)
    try:
        price = await fetch_azure_price(payload)
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise HTTPException(502, "Azure Retail Prices returned no usable price for this exact meter") from None
    return await import_price(workspace_id, request, price)


async def evaluate(db, workspace_id, row, benchmark_id, price_snapshot_id, owner_id, team):
    plan = plan_for(row)
    if plan.get("stale"):
        raise HTTPException(409, "Evidence or intake changed. Recalculate before validating this scenario.")
    config = AssessmentInput.model_validate(plan["inputs"])
    benchmark_record = await db.scalar(
        text("SELECT metrics FROM benchmark_imports WHERE workspace_id = :wid AND id = :id"),
        {"wid": workspace_id, "id": benchmark_id},
    ) if benchmark_id else None
    price_record = (await db.execute(
        text("SELECT pricing_items, expires_at FROM price_snapshots WHERE workspace_id = :wid AND id = :id"),
        {"wid": workspace_id, "id": price_snapshot_id},
    )).one_or_none() if price_snapshot_id else None
    owner = await db.scalar(
        text("""SELECT EXISTS (SELECT 1 FROM workspace_members m JOIN users u ON u.id = m.user_id AND u.is_active
                WHERE m.workspace_id = :wid AND m.user_id = :id)"""),
        {"wid": workspace_id, "id": owner_id},
    ) if owner_id and team and team.strip() else False
    benchmark = BenchmarkImport.model_validate(benchmark_record) if benchmark_record else None
    price = PriceImport.model_validate({**price_record.pricing_items, "expires_at": price_record.expires_at}) \
        if price_record and price_record.expires_at else None
    readiness = qualify(config, plan["result"], benchmark, price, owner)
    return {
        **readiness, "revision": plan["revision"],
        "priced_result": calculate(config, price) if readiness["gates"]["current_price"] else None,
        "measurements": [item.model_dump() for item in benchmark.measurements] if benchmark else [],
    }


@router.get("/versions/{version_id}/readiness")
async def readiness(workspace_id: UUID, version_id: UUID, request: Request,
                    benchmark_id: UUID | None = None, price_snapshot_id: UUID | None = None,
                    owner_id: UUID | None = None, owner_team: str = ""):
    async with request.app.state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.reader)
        row = await get_version(db, workspace_id, version_id)
        return await evaluate(db, workspace_id, row, benchmark_id, price_snapshot_id, owner_id, owner_team)


@router.get("/members")
async def members(workspace_id: UUID, request: Request):
    async with request.app.state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.reader)
        result = await db.execute(
            text("""SELECT u.id, u.username, m.role FROM workspace_members m JOIN users u ON u.id = m.user_id
                    WHERE m.workspace_id = :wid AND u.is_active ORDER BY u.username"""), {"wid": workspace_id},
        )
        return [dict(row) for row in result.mappings()]


@router.post("/versions/{version_id}/approval", status_code=201)
async def approve(workspace_id: UUID, version_id: UUID, request: Request, payload: ApprovalInput):
    async with request.app.state.db.begin() as db:
        await authorize(request, db, workspace_id, Role.admin)
        await lock_workspace(db, workspace_id)
        actor = await authorize(request, db, workspace_id, Role.admin)
        row = await get_version(db, workspace_id, version_id)
        if row.approval is not None:
            raise HTTPException(409, "This scenario already has a recorded approval")
        outcome = await evaluate(db, workspace_id, row, payload.benchmark_id, payload.price_snapshot_id,
                                 payload.operational_owner_user_id, payload.operational_owner_team)
        if outcome["revision"] != payload.assessment_revision:
            raise HTTPException(409, "Assessment revision changed. Reload before approving.")
        if not outcome["ready"]:
            raise HTTPException(422, {"message": "Approval is blocked", "gates": outcome["gates"]})
        record = await db.scalar(
            text("""INSERT INTO approval_events (workspace_id, version_id, benchmark_id, price_snapshot_id,
                            operational_owner_user_id, operational_owner_team, readiness_checklist, approved_by, notes)
                    SELECT :wid, :vid, :benchmark, p.id, :owner, :team, CAST(:checklist AS jsonb), :actor, :notes
                    FROM price_snapshots p WHERE p.workspace_id = :wid AND p.id = :price
                      AND p.expires_at > clock_timestamp()
                    RETURNING id"""),
            {"wid": workspace_id, "vid": version_id, "benchmark": payload.benchmark_id,
             "price": payload.price_snapshot_id, "owner": payload.operational_owner_user_id,
             "team": payload.operational_owner_team, "checklist": json.dumps(outcome), "actor": actor,
             "notes": payload.notes},
        )
        if record is None:
            raise HTTPException(422, "Price snapshot expired before approval")
        return {"id": record, "status": "approved"}


def cell(value):
    return "Unavailable" if value is None else str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").replace("\r", " ").replace("<", "&lt;").replace(">", "&gt;")


def report(row, preliminary_priced_result=None) -> list[str]:
    plan = plan_for(row)
    inputs, result = plan["inputs"], preliminary_priced_result or plan["result"]
    approval = row.approval
    if approval and approval["decision"] == "approved":
        result = approval["checklist"]["priced_result"]
        status = f"Approved · event {approval['id']} · owner {cell(approval['owner_team'])}"
    else:
        status = "Preliminary · verify SLOs, failure capacity, price evidence, and operational ownership"
        if plan.get("stale"):
            status += " · intake or evidence changed; recalculate before using this estimate"
    lines = [
        f"## {row.version_label} · revision {plan['revision']}", "", status, "",
        f"**Workload:** {cell(inputs['task'])}",
        f"**Deployment:** {cell(inputs['mode'])} · {cell(inputs['model_id'])} · {cell(inputs['sku'])} · {cell(inputs['region'])}",
        "", "| Demand case | Burst calls/s | In flight | Context tokens | Monthly USD | USD/successful task |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for case in result["cases"]:
        lines.append("| " + " | ".join(cell(value) for value in (
            case["name"], round(case["burst_calls_per_second"], 3), case["burst_in_flight"],
            case["context_tokens"], case["monthly_usd"], case["cost_per_successful_task"],
        )) + " |")
    sizing = result["sizing"]
    lines += ["", "### Capacity and supporting components", "",
              f"- Planned replicas or API planning units: {sizing['planned_replicas']}",
              f"- GPUs per replica: {sizing['gpus_per_replica']}; total GPUs: {sizing['total_gpus']}"]
    lines += [f"- {cell(item['name'])}: {item['quantity']} {cell(item['unit'])} × USD {item['monthly_usd']}/month"
              for item in result["components"]]
    lines += ["", "### Operations and assumptions", "",
              "- Re-evaluate after workload, runtime, or price changes. Validate burst and failure capacity at the selected SLOs.",
              f"- Price basis: {result['price_basis']}"]
    if approval and approval["decision"] == "approved":
        lines += [f"- Benchmark record: {approval['benchmark_id']}",
                  f"- Price snapshot: {approval['price_snapshot_id']}"]
    lines += [f"- {item}" for item in result["assumptions"]]
    if plan.get("workload_evidence"):
        lines += ["", "### Workload evidence", ""]
        for path, material in sorted(plan["workload_evidence"].items()):
            citations = ", ".join(
                f"{cell(source['file_name'])} ({cell(source['locator'])})" for source in material["sources"]
            )
            lines += [f"- {cell(path)}: {cell(material['value'])} {cell(material['units'])} "
                      f"({material['status']}). Source: {citations}."]
    return lines


@router.get("/versions/{version_id}/export")
async def export(workspace_id: UUID, version_id: UUID, request: Request, compare_to: UUID | None = None,
                 format: str = "md", price_snapshot_id: UUID | None = None):
    if format not in FORMATS:
        raise HTTPException(422, "Supported export formats: md, pdf, docx")
    async with request.app.state.db.connect() as db:
        await authorize(request, db, workspace_id, Role.reader)
        version = await get_version(db, workspace_id, version_id)
        other = await get_version(db, workspace_id, compare_to) if compare_to else None
        priced = None
        if price_snapshot_id is not None and version.approval is None:
            outcome = await evaluate(db, workspace_id, version, None, price_snapshot_id, None, None)
            priced = outcome["priced_result"]
            if priced is None:
                raise HTTPException(409, "The selected price snapshot is expired or incompatible")
        title = "Enterprise LLM assessment comparison" if other else "Enterprise LLM assessment"
        content = [f"# {title}", "", *report(version, priced)]
        if priced:
            content += [f"- Preliminary price snapshot: {price_snapshot_id}"]
        if other:
            primary = (priced or plan_for(version)["result"])["cases"][1]["monthly_usd"]
            baseline = plan_for(other)["result"]["cases"][1]["monthly_usd"]
            approval_a = version.approval or {}
            approval_b = other.approval or {}
            if approval_a.get("decision") == "approved":
                primary = approval_a["checklist"]["priced_result"]["cases"][1]["monthly_usd"]
            if approval_b.get("decision") == "approved":
                baseline = approval_b["checklist"]["priced_result"]["cases"][1]["monthly_usd"]
            delta = round(primary - baseline, 2) if primary is not None and baseline is not None else None
            content.extend(["", *report(other), "", f"**Expected monthly cost difference (first − second):** {cell(delta)} USD"])
    content_bytes = await run_in_threadpool(render, content, format)
    return Response(content_bytes, media_type=FORMATS[format],
                    headers={"Content-Disposition": f"attachment; filename=assessment.{format}"})
