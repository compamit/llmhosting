from collections import defaultdict

from app.evidence.graph_store import EnterpriseSizingGraph


CARD_PILLARS = {
    "identity": "boundaries", "industry": "boundaries", "operating_geographies": "boundaries",
    "ComplianceRegime": "boundaries", "residency": "boundaries",
    "ServiceEngagement": "workloads", "AgenticWorkflow": "workloads", "tokens": "workloads",
    "monthly_tickets": "demand", "ticket_split": "demand", "headcount": "demand", "work_units": "demand",
    "ServiceObjective": "service_objectives", "SystemOfRecord": "technology", "tech_stack_signals": "technology",
    "CommercialScope": "commercial",
}
PILLAR_REVIEW = {
    "boundaries": "Confirm the organization, processing regions, and applicable data rules.",
    "workloads": "Confirm which user tasks and modalities the system will handle.",
    "demand": "Provide measured volumes and their time windows for the workflows in scope.",
    "service_objectives": "Confirm the operating window, latency objectives, and failure tolerance.",
    "technology": "Confirm the systems of record, data sources, and approved infrastructure.",
    "commercial": "Confirm adoption, licensing restrictions, and budget assumptions.",
}


def pillar_gaps(cards, graph: EnterpriseSizingGraph) -> list[dict]:
    supported = {card["pillar"] for card in cards if card["source_ref_ids"]}
    scopes = {node.attributes.get("scope") for node in graph.nodes if node.source_ref_ids}
    priors = {}
    if scopes & {"app_support", "infra_support", "customer_copilot"}:
        priors["service_objectives"] = "Model interactive burst traffic and validate failure tolerance with representative support requests."
    if scopes & {"modernization", "release_management"}:
        priors["workloads"] = "Evaluate separate interactive and asynchronous workloads for implementation and validation."
    return [
        {"pillar": pillar, "request": request, "planning_assumption": priors.get(pillar),
         "confidence_score": 60 if pillar in priors else None}
        for pillar, request in PILLAR_REVIEW.items() if pillar not in supported
    ]


def build_decision_cards(graph: EnterpriseSizingGraph, state: dict) -> list[dict]:
    """Group related graph facts and keep evidence requests visible."""
    cards = []
    grouped = defaultdict(list)
    for node in graph.nodes:
        grouped[node.attributes.get("profile_field") or node.attributes.get("path") or node.kind].append(node)

    def card(key, title, nodes=(), *, request=None, value=None, eligible=False):
        citations = list(dict.fromkeys(str(ref) for node in nodes for ref in node.source_ref_ids))
        if request or value or nodes:
            score = 0 if request else 95 if eligible and citations else 80 if citations else 60
            cards.append({"id": key, "title": title, "value": value or ", ".join(dict.fromkeys(node.title for node in nodes)),
                          "request": request, "source_ref_ids": citations, "eligible": score >= 85,
                          "pillar": CARD_PILLARS[key], "confidence_score": score,
                          "status": "needs_input" if request else "evidence_backed" if citations else "inferred"})

    context = state.get("enterprise_context", {})
    organization = grouped["organization_name"]
    card("identity", "Enterprise identity", organization, value=context.get("organization_name"))
    for key, title in (("industry", "Industry and customer scope"), ("ServiceEngagement", "Service engagement"),
                       ("AgenticWorkflow", "Proposed workflows"), ("operating_geographies", "Operating regions"),
                       ("SystemOfRecord", "Systems of record"), ("tech_stack_signals", "Technology stack"),
                       ("ComplianceRegime", "Regulatory and placement evidence")):
        nodes = grouped[key]
        if key == "industry":
            nodes = [*nodes, *grouped["sub_industry"], *grouped["what_they_serve"]]
        card(key, title, nodes)

    bands = grouped["expected.monthly_ticket_volume"]
    if bands:
        bounds = {(node.attributes["range_low"], node.attributes["range_high"]) for node in bands}
        display = ", ".join(f"{lower:,}–{upper:,} tickets/month" for lower, upper in sorted(bounds))
        card("monthly_tickets", "Monthly ticket volume", bands, value=display, eligible=len(bounds) == 1,
             request="Choose the ticket band that matches this scenario." if len(bounds) > 1 else None)
    else:
        totals = grouped["expected.monthly_intake_volume"]
        counts = {node.attributes["value"] for node in totals if "value" in node.attributes}
        if counts:
            card("monthly_tickets", "Monthly ticket volume", totals,
                 value=", ".join(f"{value:,}" for value in sorted(counts)) + " tickets/month",
                 eligible=len(counts) == 1)

    split = [*grouped["expected.monthly_incident_volume"], *grouped["expected.monthly_service_request_volume"]]
    if split:
        value = ", ".join(dict.fromkeys(f"{node.title}: {node.attributes['range_low']:,}–"
                                        f"{node.attributes['range_high']:,}/month" for node in split))
        card("ticket_split", "Incident and service request volumes", split, value=value)

    support = [node for node in grouped["expected.active_users"] if node.status != "missing_volumetric"]
    if support:
        card("headcount", "Active user count", support,
             value=", ".join(f"{value:,}" for value in sorted({node.attributes["value"] for node in support})),
             eligible=len({node.attributes["value"] for node in support}) == 1)
    else:
        card("headcount", "Support headcount", request="How many support agents use this workflow during the measured window?")
    if not state.get("plan", {}).get("inputs", {}).get("data_policy_confirmed"):
        card("residency", "Permitted processing region",
             request="Confirm where the data may be processed before choosing a deployment.")
    if any(node.status == "missing_volumetric" for field in ("user_tokens", "generation_tokens")
           for node in grouped[f"expected.{field}"]):
        card("tokens", "Typical request and response size", request="Use representative requests and responses to confirm token sizes.")
    observations = [node for path, nodes in grouped.items() if path.startswith("demand.") for node in nodes
                    if node.attributes.get("unit") != "tickets/month" or not bands]
    if observations:
        bounds = defaultdict(set)
        for node in observations:
            bounds[node.attributes["unit"]].update([node.attributes["range_low"], node.attributes["range_high"]])
        quantities = ", ".join(f"{min(values):,}–{max(values):,} {unit}" if len(values) > 1 else f"{min(values):,} {unit}"
                               for unit, values in sorted(bounds.items()))
        card("work_units", "Measured business workload", observations, value=quantities)
    card("ServiceObjective", "Service objectives and resilience", grouped["ServiceObjective"],
         request=None if grouped["ServiceObjective"] else "Confirm the service window and failure tolerance.")
    card("CommercialScope", "Commercial and rollout scope", grouped["CommercialScope"],
         request=None if grouped["CommercialScope"] else "Confirm adoption and commercial assumptions before comparing costs.")
    priority = {"headcount": 0, "residency": 0, "tokens": 1, "monthly_tickets": 0,
                "work_units": 0, "ServiceObjective": 0, "CommercialScope": 0}
    # Keep a representative for every pillar, then add the highest-value evidence.
    ordered = sorted(cards, key=lambda item: (priority.get(item["id"], 1), item["status"] == "needs_input"))
    first = {}
    for item in ordered:
        first.setdefault(item["pillar"], item)
    return [*first.values(), *[item for item in ordered if first[item["pillar"]] is not item]][:12]
