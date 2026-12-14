from uuid import uuid5

from sqlalchemy import text

from app.assessment.proposals import artifact_citations, candidates
from app.evidence.okf_compiler import allowed_hosting_regions, hosting_rule, identity


async def hosting_policy(db, workspace_id, row, mode, region):
    snapshot = (await db.execute(text("""
        SELECT revision, graph FROM okf_snapshots
        WHERE workspace_id = :workspace AND version_id = :version AND revision <= :revision
        ORDER BY revision DESC LIMIT 1
    """), {"workspace": workspace_id, "version": row.id, "revision": row.evidence_revision})).one_or_none()
    rules = {}
    region_rules = {}
    graph = snapshot.graph if snapshot else {"nodes": [], "edges": []}
    governed = {edge["target"] for edge in graph["edges"] if edge["kind"] == "GOVERNED_BY"}
    for node in graph["nodes"]:
        rule = node["attributes"].get("hosting_constraint")
        # Previously compiled snapshots stored both restrictions under self_hosted_only.
        if rule == "self_hosted_only" and node["id"] not in governed:
            rule = hosting_rule("Hosting policy", node["title"]) or rule
        if rule in {"self_hosted_only", "on_premises_only"} and node["source_ref_ids"]:
            rules.setdefault(rule, set()).update(node["source_ref_ids"])
        if allowed := node["attributes"].get("allowed_hosting_regions"):
            region_rules.setdefault(tuple(allowed), set()).update(node["source_ref_ids"])
    brief = str(row.dag_state.get("step1", {}).get("desired_solution", {}).get("value", ""))
    brief_id = str(uuid5(row.id, "solution-brief"))
    brief_quotes = {}
    for label, value in candidates(brief):
        if rule := hosting_rule(label, value):
            brief_quotes[rule] = f"{label}: {value}"
            rules.setdefault(rule, set()).add(brief_id)
        if allowed := allowed_hosting_regions(label, value):
            brief_quotes[allowed] = f"{label}: {value}"
            region_rules.setdefault(allowed, set()).add(brief_id)
    citations = await artifact_citations(db, workspace_id, row.id,
                                        {ref for refs in [*rules.values(), *region_rules.values()] for ref in refs})
    violations = []
    policy_sources = []
    local = identity(region) in {"on premises", "on prem", "on site", "private data center", "private datacenter"}
    def sources_for(key, refs):
        sources = [citations[ref] for ref in sorted(refs) if ref in citations]
        if brief_id in refs and key in brief_quotes:
            sources.append({"file_name": "Solution brief", "locator": {"section": "Desired solution"},
                            "excerpt": brief_quotes[key], "kind": "brief"})
        policy_sources.extend(sources)
        return sources

    for rule, refs in sorted(rules.items()):
        sources = sources_for(rule, refs)
        if mode != "self_hosted" or (rule == "on_premises_only" and not local):
            message = ("Evidence requires self-managed infrastructure in an on-premises or private data center."
                       if rule == "on_premises_only" else "Evidence requires self-hosted inference.")
            violations.append({"rule": rule, "message": message, "sources": sources})
    selected = identity(region).replace(" ", "")
    for allowed, refs in sorted(region_rules.items()):
        sources = sources_for(allowed, refs)
        if selected not in allowed:
            violations.append({"rule": "allowed_regions", "message": "The selected region falls outside the cited hosting allow-list.",
                               "sources": sources})
    return {"violations": violations, "sources": policy_sources,
            "pending": row.evidence_revision > (snapshot.revision if snapshot else 0)}
