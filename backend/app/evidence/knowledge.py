import hashlib
import json
from collections import defaultdict
from uuid import uuid5

from sqlalchemy import text

from app.evidence.graph_store import EnterpriseSizingGraph
from app.evidence.decision_cards import build_decision_cards
from app.evidence.jobs import queue_job
from app.evidence.okf_compiler import Source, compile_graph, render_okf
from app.assessment.proposals import METRICS, candidates, workbook_driver_candidates


async def advance_evidence(db, workspace_id, version_id, user_id):
    revision = await db.scalar(text("""
        UPDATE assessment_versions v SET evidence_revision = evidence_revision + 1
        WHERE v.workspace_id = :ws AND v.id = :ver AND NOT EXISTS
          (SELECT 1 FROM approval_events a WHERE a.version_id = v.id)
        RETURNING evidence_revision
    """), {"ws": workspace_id, "ver": version_id})
    if revision is not None:
        await queue_job(db, workspace_id, version_id, user_id, "okf_synthesis", revision=revision)


async def prepare_synthesis(engine, job, settings):
    async with engine.connect() as db:
        state = await db.scalar(text("""
            SELECT dag_state FROM assessment_versions WHERE workspace_id = :ws AND id = :ver AND evidence_revision = :revision
        """), {"ws": job.workspace_id, "ver": job.version_id, "revision": job.base_revision})
        rows = (await db.execute(text("""
            SELECT r.id, r.artifact_id, a.file_name, r.locator, COALESCE(r.extracted_quote, '') AS quote,
                   r.extracted_claim->'value' AS value, r.extracted_claim->'context' AS context,
                   r.extracted_claim->>'triage' AS triage, r.extracted_claim->'interpretation' AS interpretation,
                   COALESCE(r.extracted_claim->'tabular_metrics', '[]'::jsonb) AS metrics,
                   v.dag_state->'step2'->'reviews'->(r.id::text) AS review
            FROM version_evidence ve JOIN evidence_artifacts a
              ON a.workspace_id = ve.workspace_id AND a.id = ve.artifact_id
            JOIN evidence_references r ON r.workspace_id = a.workspace_id AND r.artifact_id = a.id
            JOIN assessment_versions v ON v.workspace_id = ve.workspace_id AND v.id = ve.version_id
            WHERE ve.workspace_id = :ws AND ve.version_id = :ver AND v.evidence_revision = :revision
              AND a.processing_status = 'succeeded'
              AND (length(r.extracted_quote) > 0 OR r.extracted_claim ? 'interpretation')
              AND r.extracted_claim->>'kind' <> 'cover_metadata'
            ORDER BY a.created_at, a.id, r.source_order NULLS LAST, r.id
        """), {"ws": job.workspace_id, "ver": job.version_id, "revision": job.base_revision})).mappings().all()
        profiles = {}
        if settings and settings.knowledge_llm_enabled and settings.knowledge_llm_model:
            for row in (await db.execute(text("""
                SELECT a.id, a.tabular_profile FROM version_evidence ve JOIN evidence_artifacts a
                  ON a.workspace_id = ve.workspace_id AND a.id = ve.artifact_id
                WHERE ve.workspace_id = :ws AND ve.version_id = :ver AND a.processing_status = 'succeeded'
                AND jsonb_array_length(a.tabular_profile) > 0 ORDER BY a.id
            """), {"ws": job.workspace_id, "ver": job.version_id})).mappings():
                # Original rows carry the primary citations. Limit supplementary statistics in the prompt.
                profiles[row["id"]] = [{
                    **{key: sheet[key] for key in ("sheet", "page", "slide", "table", "block", "header_row",
                                                   "last_row", "row_count") if key in sheet},
                    "headers": [str(value)[:120] for value in sheet["headers"][:40]],
                    "numeric_columns": sheet["numeric_columns"][:40],
                } for sheet in row["tabular_profile"]]
    sources = []
    if state:
        intake = state.get("step1", {}).get("desired_solution", {}).get("value", "")
        fields = state.get("enterprise_context", {})
        brief = "\n".join([str(intake), *[f"{name.replace('_', ' ')}: {value}" for name, value in fields.items()]])[:12_000]
        if brief.strip():
            sources.append(Source(id=uuid5(job.version_id, "solution-brief"), artifact_id=job.version_id,
                                  file_name="Solution brief", locator={"section": "Desired solution"},
                                  quote=brief, value=brief, source_kind="brief", reviewed=True))
    for row in rows:
        source = Source.model_validate(row)
        review = row["review"] or {}
        if review.get("status") == "user_overridden":
            override = review.get("value")
            original = list(candidates(source.value))
            if isinstance(override, str) and not list(candidates(override)) and len(original) == 1:
                override = [original[0][0], override]
            source = source.model_copy(update={"value": override, "reviewed": True})
        sources.append(source)
    graph = await compile_graph(job.base_revision, sources, settings, profiles)
    return graph, render_okf(graph, sources), len(graph.nodes) >= 1600


def recommendation(graph, state, limited):
    profile = defaultdict(list)
    service_scopes = set()
    by_path = defaultdict(set)
    gaps = []
    refs = set()
    route_signals = []
    ticket_bands = []
    band_cells = {}
    measured_work = []
    for node in graph.nodes:
        field = node.attributes.get("profile_field")
        if field:
            profile[field].append({"value": node.title, "source_ref_ids": [str(ref) for ref in node.source_ref_ids]})
        if scope := node.attributes.get("scope"):
            service_scopes.add(scope)
            profile["service_scopes"].append({"value": scope, "source_ref_ids": [str(ref) for ref in node.source_ref_ids]})
            refs.update(str(ref) for ref in node.source_ref_ids)
        if path := node.attributes.get("path"):
            if path.startswith("demand."):
                measured_work.append({"label": node.title, **node.attributes,
                                      "source_ref_ids": [str(ref) for ref in node.source_ref_ids]})
            if path == "expected.monthly_ticket_volume" and node.status != "missing_volumetric":
                ticket_bands.append((node.attributes["range_low"], node.attributes["range_high"]))
                band_cells.update({str(ref): node.attributes["cells"] for ref in node.source_ref_ids})
            if node.status == "missing_volumetric":
                gaps.append(path)
            elif isinstance(node.attributes.get("value"), (int, float)):
                by_path[path].add(node.attributes["value"])
        if node.attributes.get("hosting_constraint") in {"self_hosted_only", "on_premises_only"}:
            route_signals.extend(str(ref) for ref in node.source_ref_ids)
    ranges = {key: {"range_low": min(values), "range_high": max(values), "basis": "cited evidence"}
              for key, values in by_path.items()}
    if ticket_bands:
        lower = min(pair[0] for pair in ticket_bands)
        upper = max(pair[1] for pair in ticket_bands)
        refs.update(band_cells)
        for field, divisor, unit, basis in (
            ("monthly_ticket_volume", 1, "tickets/month", "Workbook monthly ticket band"),
            ("tickets_per_workday", 22, "tickets/working day", "Monthly tickets ÷ 22 working days"),
            ("tickets_per_working_hour", 22 * 8, "tickets/working hour", "Monthly tickets ÷ 176 hours (22 days × 8 hours)"),
            ("tickets_per_working_second", 22 * 8 * 3600, "tickets/working second",
             "Monthly tickets ÷ 633,600 working seconds (22 days × 8 hours)"),
        ):
            ranges[f"expected.{field}"] = {
                "range_low": lower if divisor == 1 else lower / divisor,
                "range_high": upper if divisor == 1 else upper / divisor, "unit": unit, "basis": basis,
                "source_cells": band_cells,
            }
    inferred = defaultdict(list)
    for fields, primary, context in workbook_driver_candidates(graph.model_dump(mode="json")):
        for alias, value in fields.items():
            if alias == "turns per user" and by_path.get("expected.active_users") not in (None, {fields["active users"]}):
                continue
            inferred[f"expected.{METRICS[alias].field}"].append(value)
        refs.update([*primary, *context])
    for path, values in inferred.items():
        if path not in ranges:
            ranges[path] = {"range_low": min(values), "range_high": max(values),
                            "basis": "workbook evidence and planning assumptions"}
            if path in gaps:
                gaps.remove(path)
    inputs = state.get("plan", {}).get("inputs", {}).get("cases", [])
    cases = {item["name"]: item for item in inputs}
    for path in gaps:
        field = path.split(".", 1)[1]
        endpoints = [cases.get(name, {}).get(field) for name in ("low", "peak")]
        numeric = [value for value in endpoints if isinstance(value, (int, float))]
        if ticket_bands and field in {"active_users", "turns_per_user"}:
            numeric = []
        ranges[path] = {
            "range_low": min(numeric) if len(numeric) == 2 else None,
            "range_high": max(numeric) if len(numeric) == 2 else None,
            "basis": "saved planning assumptions" if len(numeric) == 2 else "unconfirmed",
        }
    stack = None
    if service_scopes & {"modernization", "release_management"}:
        stack = "Code-capable model for implementation and validation, with a reasoning model evaluated for planning"
    elif service_scopes:
        stack = "Retrieval and tool-capable primary model, with a larger escalation model evaluated against workload quality"
    return dict(profile), {
        "revision": graph.revision, "status": "inferred", "service_scopes": sorted(service_scopes),
        "model_stack": stack, "hosting_track": "self_hosted" if route_signals else None,
        "preferred_tier": "reasoning" if service_scopes & {"modernization", "release_management"} else
                          "small" if service_scopes and service_scopes <= {"app_support", "infra_support"} else
                          "general" if service_scopes else None,
        "source_ref_ids": sorted(refs.union(route_signals)), "missing_metrics": sorted(gaps),
        "ranges": ranges, "measured_work": measured_work[:60], "source_review_limited": limited,
    }


async def publish_synthesis(db, storage, job, version, prepared):
    graph, data, limited = prepared
    storage_id = uuid5(job.version_id, hashlib.sha256(data).hexdigest())
    try:
        await storage.put(job.workspace_id, storage_id, data)
    except FileExistsError:
        if await storage.read(job.workspace_id, storage_id) != data:
            raise RuntimeError("OKF immutable snapshot content mismatch")
    params = {"ws": job.workspace_id, "ver": job.version_id, "revision": graph.revision,
              "storage": storage_id, "graph": graph.model_dump_json()}
    inserted = await db.scalar(text("""
        INSERT INTO okf_snapshots (workspace_id, version_id, revision, storage_id, graph)
        VALUES (:ws, :ver, :revision, :storage, CAST(:graph AS jsonb))
        ON CONFLICT DO NOTHING RETURNING revision
    """), params)
    if inserted is None:
        return
    state = version.dag_state
    profile, suggested = recommendation(graph, state, limited)
    for field, value in state.get("enterprise_context", {}).items():
        profile[field] = [{"value": value, "status": "user_overridden", "source_ref_ids": [
            str(uuid5(job.version_id, "solution-brief")),
        ]}]
    state["enterprise_profile"] = profile
    state.setdefault("step2", {})["knowledge"] = {"revision": graph.revision, "concept_count": len(graph.nodes),
                                                 "decision_cards": build_decision_cards(graph, state)}
    state.setdefault("step3", {})["graph_recommendation"] = suggested
    await db.execute(text("""
        UPDATE assessment_versions SET okf_bundle_uri = :uri, dag_state = CAST(:state AS jsonb)
        WHERE workspace_id = :ws AND id = :ver
    """), {**params, "uri": f"{job.workspace_id}/{storage_id}", "state": json.dumps(state)})
    await db.execute(text("""
        UPDATE workspaces SET enterprise_profile = CAST(:profile AS jsonb)
        WHERE id = :ws AND EXISTS (
            SELECT 1 FROM assessment_versions WHERE workspace_id = :ws AND id = :ver AND parent_version_id IS NULL
        )
    """), {**params, "profile": json.dumps(profile)})
    await queue_job(db, job.workspace_id, job.version_id, job.created_by, "graph_projection", revision=graph.revision)


async def project_graph(db, store, job):
    params = {"ws": job.workspace_id, "ver": job.version_id, "revision": job.base_revision}
    payload = await db.scalar(text("""
        SELECT graph FROM okf_snapshots WHERE workspace_id = :ws AND version_id = :ver AND revision = :revision
    """), params)
    if payload is None:
        return
    graph = EnterpriseSizingGraph.model_validate(payload)
    accepted = await store.upsert_okf_bundle(job.workspace_id, job.version_id, graph)
    if not accepted:
        existing = await store.get_sizing_subgraph(job.workspace_id, job.version_id)
        if existing is None or existing.revision != job.base_revision:
            raise RuntimeError("Graph projection did not accept this revision")
    await db.execute(text("""
        UPDATE assessment_versions SET graph_sync_revision = :revision
        WHERE workspace_id = :ws AND id = :ver AND evidence_revision = :revision
    """), params)
